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
