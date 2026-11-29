from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch, mock_open

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ifutil  # noqa: E402


class NetworkApplyTests(unittest.TestCase):
    def test_pve_static_preserves_interface_dns_for_later_opt_out(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'interfaces'
            config.write_text('# UNCONFIGURED INTERFACES\nauto eth0\niface eth0 inet static\n'
                              '    address 192.0.2.10\n    netmask 255.255.255.0\n'
                              '    dns-nameservers 192.0.2.54\n')
            with patch.object(ifutil.NetworkInterfaces, 'CONF_FILE', str(config)), \
                 patch.object(ifutil, 'pve_managed_resolver', return_value=True), \
                 patch.object(ifutil, 'ifdown'), patch.object(ifutil, 'ifup'), \
                 patch.object(ifutil, 'sleep'), \
                 patch.object(ifutil, 'InterfaceInfo', return_value=SimpleNamespace(address='192.0.2.12')):
                self.assertIsNone(ifutil.set_static('eth0', '192.0.2.12', '255.255.255.0', '', []))
            self.assertIn('dns-nameservers 192.0.2.54', config.read_text())

    def test_pve_accepts_equivalent_ipv6_resolver(self):
        with patch.object(ifutil, 'pve_managed_resolver', return_value=True), \
             patch.object(ifutil, '_parse_resolv', return_value=['2001:db8:0:0::53']), \
             patch.object(ifutil, 'NetworkInterfaces') as interfaces, \
             patch.object(ifutil, 'ifdown'), patch.object(ifutil, 'ifup'), \
             patch.object(ifutil, 'sleep'), \
             patch.object(ifutil, 'InterfaceInfo', return_value=SimpleNamespace(address='192.0.2.12')):
            self.assertIsNone(ifutil.set_static('eth0', '192.0.2.12', '255.255.255.0', '', ['2001:db8::53']))
            self.assertTrue(interfaces.return_value.set_static.call_args.kwargs['preserve_dns'])
    def test_pve_marker_identifies_managed_regular_file(self):
        data = '# --- BEGIN PVE ---\nnameserver 192.0.2.53\n# --- END PVE ---\n'
        with patch.object(ifutil.os.path, 'islink', return_value=False), \
             patch.object(ifutil, 'exists', return_value=False), \
             patch('builtins.open', mock_open(read_data=data)):
            self.assertTrue(ifutil.pve_managed_resolver())

    def test_pve_ignore_preserves_guest_ownership(self):
        with patch.object(ifutil.os.path, 'islink', return_value=False), \
             patch.object(ifutil, 'exists', return_value=True):
            self.assertFalse(ifutil.pve_managed_resolver())

    def test_pve_dns_conflict_stops_before_network_change(self):
        with patch.object(ifutil, 'pve_managed_resolver', return_value=True), \
             patch.object(ifutil, '_parse_resolv', return_value=['192.0.2.53']), \
             patch.object(ifutil, 'ifdown') as down:
            result = ifutil.set_static('eth0', '192.0.2.12', '255.255.255.0',
                                       '192.0.2.1', ['192.0.2.54'])
        self.assertIn('DNS is managed by Proxmox', result)
        down.assert_not_called()

    def test_checked_force_reports_process_failure(self):
        failure = subprocess.CompletedProcess([], 1, '', 'resolver update failed')
        with patch.object(ifutil.subprocess, 'run', return_value=failure) as run:
            with self.assertLogs('ifutil', level='ERROR'):
                with self.assertRaisesRegex(ifutil.BadIfConfigError, 'resolver update failed'):
                    ifutil.ifup('eth0', force=True, check=True)
        self.assertEqual(run.call_args.args[0], ['/usr/sbin/ifup', '--force', 'eth0'])

    def test_recovery_force_keeps_existing_error_handling(self):
        failure = subprocess.CompletedProcess([], 1, '', 'recovery error')
        with patch.object(ifutil.subprocess, 'run', return_value=failure):
            self.assertEqual(ifutil.ifup('eth0', force=True), 'recovery error')

    def test_clear_accepts_successful_ifdown_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'interfaces'
            config.write_text('# UNCONFIGURED INTERFACES\nauto eth0\niface eth0 inet dhcp\n')
            result = subprocess.CompletedProcess([], 0, '', 'sending signal ALRM\nwaiting for pid to exit\n')
            with patch.object(ifutil.NetworkInterfaces, 'CONF_FILE', str(config)), \
                 patch.object(ifutil.subprocess, 'run', return_value=result), \
                 patch.object(ifutil.subprocess, 'check_output') as flush, \
                 patch.object(ifutil, 'ifup') as up:
                self.assertIsNone(ifutil.unconfigure_if('eth0'))
            self.assertIn('iface eth0 inet manual', config.read_text())
            flush.assert_called_once_with(['/usr/sbin/ip', 'addr', 'flush', 'dev', 'eth0'])
            up.assert_called_once_with('eth0')

    def test_clear_stops_on_failed_ifdown(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'interfaces'
            original = '# UNCONFIGURED INTERFACES\nauto eth0\niface eth0 inet dhcp\n'
            config.write_text(original)
            result = subprocess.CompletedProcess([], 1, '', 'ifdown failed')
            with patch.object(ifutil.NetworkInterfaces, 'CONF_FILE', str(config)), \
                 patch.object(ifutil.subprocess, 'run', return_value=result), \
                 patch.object(ifutil.subprocess, 'check_output') as flush, \
                 patch.object(ifutil, 'ifup') as up, \
                 self.assertLogs('ifutil', level='ERROR'):
                with self.assertRaisesRegex(ifutil.BadIfConfigError, 'ifdown failed'):
                    ifutil.unconfigure_if('eth0')
            self.assertEqual(original, config.read_text())
            flush.assert_not_called()
            up.assert_not_called()

    def test_static_apply_cannot_succeed_on_an_address_after_ifup_failure(self):
        interfaces = Mock()
        failure = subprocess.CompletedProcess([], 1, '', 'resolver update failed')
        with patch.object(ifutil, 'ifdown'), \
             patch.object(ifutil, 'pve_managed_resolver', return_value=False), \
             patch.object(ifutil, 'NetworkInterfaces', return_value=interfaces), \
             patch.object(ifutil, 'sleep'), \
             patch.object(ifutil.subprocess, 'run', return_value=failure), \
             patch.object(ifutil, 'InterfaceInfo', return_value=SimpleNamespace(address='192.0.2.12')) as info:
            with self.assertLogs('ifutil', level='ERROR'):
                error = ifutil.set_static('eth0', '192.0.2.12', '255.255.255.0',
                                          '192.0.2.1', ['2001:db8::53'])
        self.assertIn('resolver update failed', error)
        info.assert_not_called()

    def test_successful_static_apply_still_checks_assigned_address(self):
        interfaces = Mock()
        success = subprocess.CompletedProcess([], 0, '', '')
        with patch.object(ifutil, 'ifdown'), \
             patch.object(ifutil, 'pve_managed_resolver', return_value=False), \
             patch.object(ifutil, 'NetworkInterfaces', return_value=interfaces), \
             patch.object(ifutil, 'sleep'), \
             patch.object(ifutil.subprocess, 'run', return_value=success), \
             patch.object(ifutil, 'InterfaceInfo', return_value=SimpleNamespace(address='192.0.2.12')):
            error = ifutil.set_static('eth0', '192.0.2.12', '255.255.255.0',
                                     '192.0.2.1', ['2001:db8::53'])
        self.assertIsNone(error)


if __name__ == '__main__':
    unittest.main()
