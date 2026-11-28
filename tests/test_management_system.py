import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import management_system as system
from management_registry import Context, Registry


class SystemTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        system.register(self.registry)
        self.context = Context(io.StringIO(), io.StringIO(), io.StringIO())

    def test_power_requires_confirmation(self):
        with patch.object(system.subprocess, 'run') as run:
            result = self.registry.dispatch(['system', 'shutdown'], self.context)
            self.assertNotEqual(result.exit_code, 0)
            run.assert_not_called()
            run.return_value.returncode = 0
            result = self.registry.dispatch(['system', 'shutdown', '--yes'], self.context)
            self.assertEqual(result.exit_code, 0)
            self.assertEqual(run.call_args.args[0], ['shutdown', '-h', 'now'])

    def test_autostart_disable_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'auto'
            path.write_text('x')
            path.chmod(0o755)
            with patch.object(system, '_auto_path', return_value=path):
                for _ in range(2):
                    self.assertEqual(0, self.registry.dispatch(['console', 'autostart', 'set', 'disable'], self.context).exit_code)
                self.assertFalse(path.stat().st_mode & 0o111)

    def test_failed_update_is_error(self):
        with patch.object(system.subprocess, 'run') as run:
            run.return_value.returncode = 4
            self.assertEqual(1, self.registry.dispatch(['updates', 'install', '--yes'], self.context).exit_code)

    def test_proxy_secret_is_read_from_stdin_and_redacted(self):
        from unittest.mock import Mock
        plugin = Mock()
        plugin.get_proxy.return_value = 'http://user:secret@proxy.example:8080'
        self.context.stdin = io.StringIO('http://user:secret@proxy.example:8080\n')
        with patch.object(system, '_plugin', return_value=plugin):
            result = self.registry.dispatch(['network', 'proxy', 'set'], self.context)
            self.assertEqual(0, result.exit_code)
            self.assertNotIn('secret', str(result))
            plugin.set_proxy.assert_called_once_with('http://user:secret@proxy.example:8080')
            shown = self.registry.dispatch(['network', 'proxy', 'show'], self.context)
            self.assertEqual('http://proxy.example:8080', shown.data['url'])
            self.assertNotIn('secret', str(shown))

    def test_strategy_rejects_unknown_existing_state(self):
        from unittest.mock import Mock
        plugin = Mock()
        plugin.check_paths.return_value = (1, ['unexpected link'])
        with patch.object(system, '_plugin', return_value=plugin):
            result = self.registry.dispatch(['updates', 'strategy', 'set', 'default', '--yes'], self.context)
            self.assertEqual(1, result.exit_code)
            plugin.change_link.assert_not_called()

    def test_invalid_timezone_is_rejected(self):
        result = self.registry.dispatch(['system', 'timezone', 'set', '../../etc/passwd', '--yes'], self.context)
        self.assertEqual(2, result.exit_code)

    def test_keyboard_failure_is_reported(self):
        with patch.object(system.subprocess, 'run') as run:
            run.return_value.returncode = 1
            result = self.registry.dispatch(['system', 'keyboard', 'set', 'us', '--yes'], self.context)
            self.assertEqual(1, result.exit_code)
            self.assertEqual(1, run.call_count)

    def test_invalid_hostname_never_calls_hostname(self):
        with patch.object(system.subprocess, 'run') as run:
            result = self.registry.dispatch(['system', 'hostname', 'set', 'bad/name', '--yes'], self.context)
            self.assertEqual(2, result.exit_code)
            run.assert_not_called()
