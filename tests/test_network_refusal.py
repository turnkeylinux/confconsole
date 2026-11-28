"""Refusing unmanaged configuration must leave the live interface alone."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ifutil


class UnmanagedNetworkTests(unittest.TestCase):
    def test_refusal_leaves_network_and_file_untouched(self):
        original = 'auto eth0\niface eth0 inet dhcp\n'
        for operation in ('static', 'dhcp', 'clear'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                config = Path(directory) / 'interfaces'
                config.write_text(original)
                with patch.object(ifutil.NetworkInterfaces, 'CONF_FILE', str(config)), \
                     patch.object(ifutil, 'ifdown') as down, \
                     patch.object(ifutil, 'ifup') as up, \
                     patch.object(ifutil.subprocess, 'run') as run, \
                     patch.object(ifutil.subprocess, 'check_output') as check:
                    if operation == 'clear':
                        with self.assertRaises(ifutil.ManuallyConfiguredError):
                            ifutil.unconfigure_if('eth0', force=True)
                    elif operation == 'static':
                        self.assertIn('refusing to write', ifutil.set_static(
                            'eth0', '192.0.2.3', '255.255.255.0', '', []))
                    else:
                        self.assertIn('refusing to write', ifutil.set_dhcp('eth0'))
                    down.assert_not_called()
                    up.assert_not_called()
                    run.assert_not_called()
                    check.assert_not_called()
                    self.assertEqual(original, config.read_text())

    def test_unsupported_interface_is_rejected_before_ifdown(self):
        for operation in ('static', 'dhcp', 'clear'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                config = Path(directory) / 'interfaces'
                original = ifutil.NetworkInterfaces.HEADER_UNCONFIGURED + '\n'
                config.write_text(original)
                with patch.object(ifutil.NetworkInterfaces, 'CONF_FILE', str(config)), \
                     patch.object(ifutil, 'ifdown') as down:
                    if operation == 'clear':
                        with self.assertRaises(ifutil.InterfaceNotFoundError):
                            ifutil.unconfigure_if('br-missing')
                    elif operation == 'dhcp':
                        self.assertIn('no existing config', ifutil.set_dhcp('br-missing'))
                    else:
                        self.assertIn('no existing config', ifutil.set_static(
                            'br-missing', '192.0.2.3', '255.255.255.0', '', []))
                    down.assert_not_called()
                    self.assertEqual(original, config.read_text())


class PartialNetworkTests(unittest.TestCase):
    def test_missing_resolver_returns_unknown_dns_only_when_requested(self):
        from types import SimpleNamespace
        net = SimpleNamespace(address='192.0.2.3', netmask='255.255.255.0',
                              get_gateway=lambda error: '192.0.2.1')
        with patch.object(ifutil, 'InterfaceInfo', return_value=net), \
             patch.object(ifutil, 'get_nameservers', side_effect=FileNotFoundError('resolv.conf')):
            self.assertEqual(('192.0.2.3', '255.255.255.0', '192.0.2.1', None),
                             ifutil.get_ipconf('eth0', True, partial=True))
            with self.assertRaises(FileNotFoundError):
                ifutil.get_ipconf('eth0', True)

    def test_show_survives_route_and_resolver_failures_together(self):
        import io
        import netinfo
        import management_network
        from management_registry import Context
        from types import SimpleNamespace
        net = SimpleNamespace(address='192.0.2.3', netmask='255.255.255.0')
        net.get_gateway = lambda error: (_ for _ in ()).throw(netinfo.NetInfoError('route failed')) if error else None
        with patch.object(ifutil, 'InterfaceInfo', return_value=net), \
             patch.object(ifutil, 'get_nameservers', side_effect=FileNotFoundError('resolv.conf')), \
             patch.object(ifutil, 'get_ipv6conf', return_value=(None, None)), \
             patch.object(ifutil, 'get_ifmethod', return_value='dhcp'), \
             patch.object(management_network, '_configuration', return_value=SimpleNamespace(networking=True)), \
             patch.object(management_network, '_interface', return_value='eth0'):
            result = management_network._show(SimpleNamespace(interface='eth0'), Context(io.StringIO(), io.StringIO(), io.StringIO()))
        self.assertEqual('192.0.2.3', result.data['address'])
        self.assertIsNone(result.data['dns'])
        self.assertFalse(result.data['gateway_available'])
