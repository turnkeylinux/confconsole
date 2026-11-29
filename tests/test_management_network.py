"""Network commands validate before touching the ifutil backend."""
import io
import types
import unittest
from unittest.mock import Mock, patch

import management_network as network
from management_registry import Context, Registry


class NetworkCommandTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        network.register(self.registry)
        self.context = Context(io.StringIO(), io.StringIO(), io.StringIO())
        self.backend = types.SimpleNamespace(set_dhcp=Mock(return_value=None),
                                             get_ifmethod=Mock(return_value=None),
                                             pve_managed_resolver=Mock(return_value=False),
                                             set_static=Mock(return_value=None),
                                             unconfigure_if=Mock(return_value=None))
        self.modules = patch.dict('sys.modules', {'ifutil': self.backend})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.config = patch.object(network, '_configuration', return_value=types.SimpleNamespace(networking=True))
        self.config.start()
        self.addCleanup(self.config.stop)
        self.name = patch.object(network, '_interface', side_effect=lambda name: name)
        self.name.start()
        self.addCleanup(self.name.stop)

    def run_command(self, *args):
        return self.registry.dispatch(['network', 'interface', *args], self.context)

    def test_show_returns_partial_configuration_when_gateway_lookup_fails(self):
        import netinfo
        self.backend.get_ipconf = Mock(side_effect=[netinfo.NetInfoError('route failed'),
                                                   ('192.0.2.3', '255.255.255.0', None, ['192.0.2.53'])])
        self.backend.get_ipv6conf = Mock(return_value=('2001:db8::1', 64))
        result = self.run_command('show', 'eth0')
        self.assertEqual('ok', result.status)
        self.assertEqual('192.0.2.3', result.data['address'])
        self.assertEqual(['192.0.2.53'], result.data['dns'])
        self.assertIsNone(result.data['gateway'])
        self.assertFalse(result.data['gateway_available'])
        self.backend.get_ipconf.assert_any_call('eth0', False, partial=True)

    def test_show_reports_unavailable_dns(self):
        self.backend.get_ipconf = Mock(return_value=('192.0.2.3', '255.255.255.0', '192.0.2.1', None))
        self.backend.get_ipv6conf = Mock(return_value=(None, None))
        result = self.run_command('show', 'eth0')
        self.assertEqual('ok', result.status)
        self.assertIsNone(result.data['dns'])
        self.assertEqual('192.0.2.1', result.data['gateway'])
        self.backend.get_ipconf.assert_called_once_with('eth0', True, partial=True)

    def test_dhcp_requires_explicit_confirmation(self):
        result = self.run_command('dhcp', 'eth0')
        self.assertNotEqual(0, result.exit_code)
        self.backend.set_dhcp.assert_not_called()
        self.assertEqual(0, self.run_command('dhcp', 'eth0', '--yes').exit_code)
        self.backend.set_dhcp.assert_called_once_with('eth0')

    def test_invalid_static_and_dns_are_rejected_before_backend(self):
        for extra in [('--netmask', '255.0.255.0'), ('--netmask', '255.255.255.0', '--gateway', '10.0.0.1'),
                      ('--netmask', '255.255.255.0', '--dns', '::1', '--dns', '::1')]:
            result = self.run_command('static', 'eth0', '--address', '192.0.2.1', *extra, '--yes')
            self.assertNotEqual(0, result.exit_code)
        self.backend.set_static.assert_not_called()

    def test_static_forwards_ipv6_dns_and_reports_failure(self):
        self.backend.set_static.return_value = 'apply failed'
        result = self.run_command('static', 'eth0', '--address', '192.0.2.1', '--netmask', '255.255.255.0',
                                  '--dns', '2001:db8::1', '--yes')
        self.assertEqual(1, result.exit_code)
        self.backend.set_static.assert_called_once_with('eth0', '192.0.2.1', '255.255.255.0', '', ['2001:db8::1'])

    def test_pve_equivalent_ipv6_dns_is_a_noop(self):
        self.backend.get_ifmethod.return_value = 'static'
        self.backend.pve_managed_resolver.return_value = True
        self.backend.get_ipconf = Mock(return_value=('192.0.2.1', '255.255.255.0', '', ['2001:db8:0:0::53']))
        result = self.run_command('static', 'eth0', '--address', '192.0.2.1', '--netmask', '255.255.255.0',
                                  '--dns', '2001:db8::53', '--yes')
        self.assertEqual(0, result.exit_code)
        self.backend.set_static.assert_not_called()

    def test_retry_dhcp_after_failed_apply_even_if_configured(self):
        self.backend.get_ifmethod.return_value = 'dhcp'
        self.backend.set_dhcp.side_effect = ['DHCP failed', None]
        first = self.run_command('dhcp', 'eth0', '--yes')
        second = self.run_command('dhcp', 'eth0', '--yes')
        self.assertEqual(1, first.exit_code)
        self.assertEqual(0, second.exit_code)
        self.assertEqual(2, self.backend.set_dhcp.call_count)

    def test_clear_manual_interface_still_invokes_backend(self):
        self.backend.get_ifmethod.return_value = 'manual'
        result = self.run_command('clear', 'eth0', '--yes')
        self.assertEqual(0, result.exit_code)
        self.backend.unconfigure_if.assert_called_once_with('eth0')

    def test_disabled_network_is_unavailable(self):
        with patch.object(network, '_configuration', return_value=types.SimpleNamespace(networking=False)):
            result = self.run_command('clear', 'eth0', '--yes')
        self.assertEqual('unavailable', result.status)
        self.backend.unconfigure_if.assert_not_called()

    def test_console_confirmation(self):
        self.context.interactive = True
        self.context.stdin = io.StringIO('yes\n')
        self.assertEqual(0, self.run_command('clear', 'eth0').exit_code)
        self.backend.unconfigure_if.assert_called_once_with('eth0')


if __name__ == '__main__':
    unittest.main()

class NetworkBridgeTests(unittest.TestCase):
    def test_automatic_outward_bridge_is_listed_and_selectable(self):
        from pathlib import Path
        import tempfile
        config = types.SimpleNamespace(networking=True, default_nic=None, set_default_nic=Mock())
        backend = types.SimpleNamespace(get_ipconf=Mock(return_value=('192.0.2.1', None, None, [])))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'br0' / 'brif').mkdir(parents=True)
            (root / 'br0' / 'brif' / 'eth0').touch()
            for name in ('eth0', 'eth1', 'br-unused'):
                (root / name).mkdir()
            registry = Registry()
            network.register(registry)
            context = Context(io.StringIO(), io.StringIO(), io.StringIO())
            with patch.object(network, 'INTERFACES', root), patch.object(network, '_configuration', return_value=config), \
                 patch('management_status._network_snapshot', return_value={'interface': 'br0'}), \
                 patch.dict('sys.modules', {'ifutil': backend}):
                self.assertEqual(['br0', 'eth1'], registry.dispatch(['network', 'interface', 'list'], context).data['interfaces'])
                result = registry.dispatch(['network', 'interface', 'default', 'br0', '--yes'], context)
                self.assertEqual('ok', result.status)
                config.set_default_nic.assert_called_once_with('br0')
                self.assertEqual('error', registry.dispatch(['network', 'interface', 'default', 'br-unused', '--yes'], context).status)

    def test_default_selection_accepts_address_when_dns_is_unavailable(self):
        config = types.SimpleNamespace(networking=True, default_nic=None, set_default_nic=Mock())
        backend = types.SimpleNamespace(get_ipconf=Mock(return_value=('192.0.2.1', None, None, None)))
        context = Context(io.StringIO(), io.StringIO(), io.StringIO())
        with patch.object(network, '_configuration', return_value=config), \
             patch.object(network, '_interface', return_value='eth0'), \
             patch.object(network, '_names', return_value=['eth0']), \
             patch.dict('sys.modules', {'ifutil': backend}):
            result = network._default(types.SimpleNamespace(interface='eth0', yes=True), context)
        self.assertEqual('ok', result.status)
        backend.get_ipconf.assert_called_once_with('eth0', partial=True)
        config.set_default_nic.assert_called_once_with('eth0')

    def test_ipv6_only_bridge_can_be_selected_with_confirmation(self):
        from pathlib import Path
        import tempfile
        config = types.SimpleNamespace(networking=True, default_nic=None, set_default_nic=Mock())
        backend = types.SimpleNamespace(get_ipconf=Mock(return_value=(None, None, None, [])),
                                        get_ipv6conf=Mock(return_value=('2001:db8::1', 64)))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'br0').mkdir()
            registry = Registry()
            network.register(registry)
            context = Context(io.StringIO(), io.StringIO(), io.StringIO())
            with patch.object(network, 'INTERFACES', root), patch.object(network, '_configuration', return_value=config), \
                 patch('management_status._network_snapshot', return_value={'interface': 'br0'}), \
                 patch.dict('sys.modules', {'ifutil': backend}):
                self.assertEqual('error', registry.dispatch(['network', 'interface', 'default', 'br0'], context).status)
                config.set_default_nic.assert_not_called()
                self.assertEqual('ok', registry.dispatch(['network', 'interface', 'default', 'br0', '--yes'], context).status)
                config.set_default_nic.assert_called_once_with('br0')
                config.default_nic = 'br0'
                self.assertEqual('ok', registry.dispatch(['network', 'interface', 'default', 'br0'], context).status)
                config.set_default_nic.assert_called_once_with('br0')

    def test_stale_configured_interface_falls_back_to_outward_bridge(self):
        from pathlib import Path
        import tempfile
        config = types.SimpleNamespace(networking=True, default_nic='eth-missing', set_default_nic=Mock())
        backend = types.SimpleNamespace(get_ipconf=Mock(return_value=('192.0.2.1', None, None, [])))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'br0').mkdir()
            (root / 'br-unused').mkdir()
            registry = Registry()
            network.register(registry)
            context = Context(io.StringIO(), io.StringIO(), io.StringIO())
            with patch.object(network, 'INTERFACES', root), patch.object(network, '_configuration', return_value=config), \
                 patch('management_status._network_snapshot', return_value={'interface': 'br0'}), \
                 patch.dict('sys.modules', {'ifutil': backend}):
                self.assertEqual(['br0'], registry.dispatch(['network', 'interface', 'list'], context).data['interfaces'])
                self.assertEqual('ok', registry.dispatch(['network', 'interface', 'default', 'br0', '--yes'], context).status)
                config.set_default_nic.assert_called_once_with('br0')

    def test_no_bridges_skips_status_lookup(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'eth0').mkdir()
            with patch.object(network, 'INTERFACES', root), \
                 patch.object(network, '_configuration', return_value=types.SimpleNamespace(default_nic='eth0')), \
                 patch('management_status._network_snapshot') as snapshot:
                self.assertEqual(['eth0'], network._names())
                snapshot.assert_not_called()

    def test_explicit_working_interface_does_not_add_irrelevant_bridge(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'eth0').mkdir()
            (root / 'br0').mkdir()
            with patch.object(network, 'INTERFACES', root), \
                 patch.object(network, '_configuration', return_value=types.SimpleNamespace(default_nic='eth0')), \
                 patch('management_status._network_snapshot', return_value={'interface': 'eth0'}):
                self.assertEqual(['eth0'], network._names())

    def test_configured_bridge_includes_bridge_and_excludes_members(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'br0' / 'brif').mkdir(parents=True)
            (root / 'br0' / 'brif' / 'eth0').touch()
            (root / 'eth0').mkdir()
            (root / 'eth1').mkdir()
            with patch.object(network, 'INTERFACES', root), patch.object(network, '_configuration', return_value=types.SimpleNamespace(default_nic='br0')):
                self.assertEqual(['br0', 'eth1'], network._names())
