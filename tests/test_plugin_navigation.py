"""Navigation of empty, single-item, and multi-item plugin directories."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plugin
import confconsole


class NavigationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.console = Mock()

    def script(self, directory, name, body='def run():\n    pass\n'):
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (name + '.py')
        path.write_text(body)
        path.chmod(0o755)
        return path

    def manager(self):
        result = plugin.PluginManager(str(self.root), {})
        result.updateGlobals({'console': self.console})
        return result

    def test_single_plugin_opens_directly_and_returns_to_advanced(self):
        directory = self.root / 'Hub_services'
        path = self.script(directory, 'hub_services')
        (directory / 'helper.sh').write_text('helper')
        m = self.manager()
        self.assertEqual(m.path_map[str(directory)].run(), str(path))
        self.console.menu.assert_not_called()
        self.assertEqual(m.path_map[str(path)].run(), 'advanced')

    def test_shared_console_skips_single_option_menu(self):
        console = confconsole.Console.__new__(confconsole.Console)
        console._wrapper = Mock()
        self.assertEqual(console.menu('Choose', 'Choose one', [('only', 'The only action')]), ('ok', 'only'))
        console._wrapper.assert_not_called()

    def test_hub_advanced_entry_tracks_local_connection_without_network(self):
        directory = self.root / 'Hub_services'
        self.script(directory, 'hub_services')
        manager = self.manager()
        with patch.object(confconsole, 'Console', return_value=self.console), \
             patch.object(confconsole, 'PLUGIN_PATH', str(self.root)), \
             patch.object(confconsole, 'HUB_SERVICES_PLUGIN', str(directory / 'hub_services.py')), \
             patch.object(confconsole, 'NETWORKING_PLUGINS', {}), \
             patch.object(confconsole.conf, 'Conf', return_value=Mock(networking=False)), \
             patch.object(confconsole, 'remote_hub_status') as remote:
            ui = confconsole.TurnkeyConsole(manager, plugin.EventManager())
            ui._get_filtered_ifnames = Mock(return_value=['eth0'])
            with patch.object(confconsole, 'local_hub_status', return_value={'connection_status': 'disconnected'}):
                menu, mapping = ui._get_advmenu()
                self.assertIn(('Connect to Hub', 'Get free DNS and email delivery'), menu)
                labels = [label for label, _ in menu]
                self.assertEqual(labels.index('Connect to Hub') + 1, labels.index('Backup'))
                self.assertNotIn('Hub services', [label for label, _ in menu])
                self.console.menu.return_value = ('ok', 'Connect to Hub')
                self.assertEqual(ui.advanced(), 'connect_hub')
                with patch.object(confconsole.subprocess, 'run', return_value=Mock(returncode=0)) as connect:
                    self.assertEqual(ui.connect_hub(), 'usage')
                    connect.assert_called_once_with(['/usr/lib/inithooks/bin/hubservices.py', '--relink'])
            with patch.object(confconsole, 'local_hub_status', return_value={'connection_status': 'linked'}):
                menu, mapping = ui._get_advmenu()
                labels = [label for label, _ in menu]
                self.assertLess(labels.index('Backup'), labels.index('Hub services'))
                self.assertIn('Hub services', [label for label, _ in menu])
                self.assertIn('Hub services', mapping)
                self.assertNotIn('Connect to Hub', [label for label, _ in menu])
            device = 'a' * 32
            ui._hub_status_device = device
            ui._hub_status_snapshot = {'device_id': device, 'connection_status': 'disconnected', 'reason': 'revoked'}
            with patch.object(confconsole, 'local_hub_status', return_value={'connection_status': 'linked', 'device_id': device}):
                menu, _ = ui._get_advmenu()
                labels = [label for label, _ in menu]
                self.assertEqual(labels.index('Connect to Hub') + 1, labels.index('Backup'))
                self.assertIn('Connect to Hub', [label for label, _ in menu])
                self.assertNotIn('Hub services', [label for label, _ in menu])
            with patch.object(confconsole, 'local_hub_status', return_value={'connection_status': 'linked', 'device_id': 'b' * 32}):
                menu, _ = ui._get_advmenu()
                labels = [label for label, _ in menu]
                self.assertLess(labels.index('Backup'), labels.index('Hub services'))
                self.assertIn('Hub services', [label for label, _ in menu])
            with patch.object(confconsole, 'local_hub_status', return_value={}):
                menu, mapping = ui._get_advmenu()
                self.assertIn(('Hub connection', 'Check Hub connection'), menu)
                self.assertIn('Hub connection', mapping)
                self.assertNotIn('Connect to Hub', [label for label, _ in menu])
            remote.assert_not_called()

    def test_nested_collapsed_directories_return_to_visible_menu(self):
        visible = self.root / 'Visible'
        path = self.script(visible / 'Only' / 'Nested', 'action')
        self.script(visible, 'other')
        m = self.manager()
        self.assertEqual(m.path_map[str(visible / 'Only')].run(), str(visible / 'Only' / 'Nested'))
        self.assertEqual(m.path_map[str(visible / 'Only' / 'Nested')].run(), str(path))
        self.assertEqual(m.path_map[str(path)].run(), str(visible))
        self.console.menu.return_value = ('cancel', '')
        self.assertEqual(m.path_map[str(visible)].run(), 'advanced')
        self.assertEqual(len(self.console.menu.call_args.args[2]), 2)

    def test_empty_directory_shows_message_then_returns(self):
        directory = self.root / 'Empty'
        directory.mkdir()
        m = self.manager()
        self.assertEqual(m.path_map[str(directory)].run(), 'advanced')
        self.console.msgbox.assert_called_once()
        self.console.menu.assert_not_called()

    def test_non_selectable_python_file_does_not_count(self):
        directory = self.root / 'Section'
        path = self.script(directory, 'action')
        self.script(directory, 'helper', 'value = 1\n')
        m = self.manager()
        self.assertEqual(m.path_map[str(directory)].run(), str(path))
        self.assertEqual(m.path_map[str(path)].run(), 'advanced')

    def test_networking_groups_certificate_with_ip_and_proxy(self):
        lets_encrypt = self.root / 'Lets_Encrypt'
        proxy = self.root / 'Proxy_Settings'
        self.script(lets_encrypt, 'get_certificate')
        self.script(lets_encrypt, 'cert_auto_renew')
        proxy_action = self.script(proxy, 'apt')
        networking_plugins = {
            'Free HTTPS certificate': (str(lets_encrypt), 'Set up HTTPS and renewal'),
            'Proxy settings': (str(proxy), 'Configure the APT proxy'),
        }
        manager = self.manager()

        with patch.object(confconsole, 'Console', return_value=self.console), \
             patch.object(confconsole, 'PLUGIN_PATH', str(self.root)), \
             patch.object(confconsole, 'NETWORKING_PLUGINS', networking_plugins), \
             patch.object(confconsole.conf, 'Conf', return_value=Mock(networking=True)):
            ui = confconsole.TurnkeyConsole(manager, plugin.EventManager())
            menu, _ = ui._get_advmenu()
            self.assertIn(('Networking', 'IP settings, encryption, and proxy'), menu)
            self.assertNotIn("Free HTTPS certificate", [label for label, _ in menu])
            self.assertEqual([label for label, _ in ui._get_networking_menu()],
                             ['Network adapters', "Free HTTPS certificate", 'Proxy settings'])
            self.console.menu.return_value = (ui.OK, "Free HTTPS certificate")
            self.assertEqual(ui._adv_networking(), str(lets_encrypt))
            self.console.menu.return_value = (ui.CANCEL, '')
            self.assertEqual(manager.path_map[str(lets_encrypt)].run(), '_adv_networking')
            self.assertEqual(self.console.menu.call_args.args[0], "Free HTTPS certificate")
            self.assertEqual(manager.path_map[str(proxy_action)].run(), '_adv_networking')

if __name__ == '__main__':
    unittest.main()
