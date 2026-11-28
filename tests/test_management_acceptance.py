"""CLI acceptance at real handlers, with only system boundaries replaced.

These tests do not change the machine or establish installed-system acceptance.
"""
import io
import json
import os
from pathlib import Path
import shlex
import tempfile
import types
import unittest
from unittest.mock import patch

import management_certificates as certificates
import management_network as network
import management_system as system
import turnkey


class TerminalInput(io.StringIO):
    def isatty(self):
        return True


class CommandJourneyTests(unittest.TestCase):
    def run_command(self, words, console, responses=""):
        out, err = io.StringIO(), io.StringIO()
        if console:
            stdin = TerminalInput('--json ' + shlex.join(words) + '\n' + responses + 'exit\n')
            argv = []
        else:
            stdin = io.StringIO('')
            argv = ['--json', *words]
        with patch.object(turnkey, 'load_extensions'), patch('sys.stdin', stdin), \
             patch('sys.stdout', out), patch('sys.stderr', err):
            exit_code = turnkey.main(argv)
        self.last_stderr = err.getvalue()
        lines = out.getvalue().splitlines()
        self.assertEqual(1, len(lines), (out.getvalue(), err.getvalue()))
        result = json.loads(lines[0])
        if not console:
            self.assertEqual(result['exit_code'], exit_code)
        else:
            self.assertEqual(0, exit_code)
        return result

    def test_network_list_show_and_display_interface(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            interfaces = root / 'net'
            (interfaces / 'eth0').mkdir(parents=True)
            (interfaces / 'eth1').mkdir()
            (interfaces / 'lo').mkdir()
            config = root / 'confconsole.conf'
            config.write_text('# retain\ndefault_nic eth0\nnetworking true\n')
            backend = types.SimpleNamespace(
                get_ipconf=lambda name, *args, **kwargs: ('192.0.2.8', '255.255.255.0', '192.0.2.1', ['2001:db8::1']),
                get_ipv6conf=lambda name: ('2001:db8::8', '64'),
                get_ifmethod=lambda name: 'dhcp')
            with patch.object(network, 'INTERFACES', interfaces), patch.object(network, 'CONFIG', config), \
                 patch.dict('sys.modules', {'ifutil': backend}):
                for console in (False, True):
                    with self.subTest(console=console):
                        config.write_text('# retain\ndefault_nic eth0\nnetworking true\n')
                        result = self.run_command(['network', 'interface', 'list'], console)
                        self.assertEqual(['eth0', 'eth1'], result['data']['interfaces'])
                        result = self.run_command(['network', 'interface', 'show', 'eth1'], console)
                        self.assertEqual('ok', result['status'])
                        self.assertEqual('192.0.2.8', result['data']['address'])
                        self.assertEqual(['2001:db8::1'], result['data']['dns'])
                        self.assertEqual('2001:db8::8', result['data']['ipv6'])
                        result = self.run_command(['network', 'interface', 'default', 'eth1', '--yes'], console)
                        self.assertEqual('ok', result['status'])
                        self.assertIn('default_nic eth1\n', config.read_text())
                        self.assertIn('# retain\n', config.read_text())
                        missing = self.run_command(['network', 'interface', 'show', 'missing'], console)
                        self.assertNotEqual(0, missing['exit_code'])
                        self.assertEqual('error', missing['status'])

    def test_power_confirmation_success_and_failure(self):
        for action, option in [('reboot', '-r'), ('shutdown', '-h')]:
            for console in (False, True):
                with self.subTest(action=action, console=console), patch.object(system.subprocess, 'run') as run:
                    run.return_value.returncode = 0
                    result = self.run_command(['system', action, '--yes'], console)
                    self.assertEqual('ok', result['status'])
                    self.assertEqual(['shutdown', option, 'now'], run.call_args.args[0])
                    run.return_value.returncode = 8
                    result = self.run_command(['system', action, '--yes'], console)
                    self.assertEqual('error', result['status'])
                    self.assertEqual(1, result['exit_code'])
                    run.reset_mock()
                    if not console:
                        result = self.run_command(['system', action], console)
                        self.assertEqual('error', result['status'])
                        run.assert_not_called()

    def test_console_power_confirmation_can_cancel_or_proceed(self):
        for action, option in [('reboot', '-r'), ('shutdown', '-h')]:
            with self.subTest(action=action), patch.object(system.subprocess, 'run') as run:
                run.return_value.returncode = 0
                cancelled = self.run_command(['system', action], True, 'n\n')
                self.assertEqual('error', cancelled['status'])
                self.assertIn('[y/N]', self.last_stderr)
                run.assert_not_called()
                accepted = self.run_command(['system', action], True, 'yes\n')
                self.assertEqual('ok', accepted['status'])
                self.assertIn('[y/N]', self.last_stderr)
                run.assert_called_once()
                self.assertEqual(['shutdown', option, 'now'], run.call_args.args[0])

    def test_proxy_clear_preserves_unrelated_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'proxy'
            plugin = system._plugin('Proxy_Settings/apt.py')
            plugin.CONF = str(path)
            with patch.object(system, '_plugin', return_value=plugin):
                for console in (False, True):
                    with self.subTest(console=console):
                        path.write_text('Acquire::Retries "3";\nAcquire::http::Proxy "http://user:secret@proxy.example:8080";\n')
                        result = self.run_command(['network', 'proxy', 'clear', '--yes'], console)
                        self.assertEqual('ok', result['status'])
                        self.assertNotIn('secret', str(result))
                        self.assertNotIn('secret', self.last_stderr)
                        self.assertEqual('', plugin.get_proxy())
                        self.assertIn('Acquire::Retries "3";', path.read_text())
                        self.assertNotIn('secret', path.read_text())
                        self.assertEqual(0o600, path.stat().st_mode & 0o777)

    def test_locale_success_and_failed_command(self):
        from types import SimpleNamespace
        for console in (False, True):
            with self.subTest(console=console), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                config = base / 'locale'; config.write_text('LANG=C\n')
                generated = base / 'locale.gen'; generated.write_text('en_GB.UTF-8 UTF-8\n# en_US.UTF-8 UTF-8\n')
                supported = base / 'SUPPORTED'; supported.write_text('en_US.UTF-8 UTF-8\nen_GB.UTF-8 UTF-8\n')
                with patch.object(system, 'LOCALE_FILE', config), patch.object(system, 'LOCALE_GEN', generated), \
                     patch.object(system, 'LOCALE_SUPPORTED', supported), patch.object(system.subprocess, 'run') as run:
                    run.side_effect = [SimpleNamespace(returncode=0, stdout='C\n'),
                                       SimpleNamespace(returncode=0), SimpleNamespace(returncode=0)]
                    result = self.run_command(['system', 'locale', 'set', 'en_US.UTF-8', '--yes'], console)
                    self.assertEqual('ok', result['status'])
                    self.assertEqual([['locale', '-a'], ['locale-gen', '--keep-existing'],
                                      ['update-locale', 'LANG=en_US.UTF-8', 'LANGUAGE=en_US.UTF-8', 'LC_ALL=en_US.UTF-8']],
                                     [call.args[0] for call in run.call_args_list])
                    self.assertEqual('en_GB.UTF-8 UTF-8\nen_US.UTF-8 UTF-8\n', generated.read_text())
                    run.reset_mock()
                    run.side_effect = [SimpleNamespace(returncode=0, stdout='C\n'), SimpleNamespace(returncode=1)]
                    result = self.run_command(['system', 'locale', 'set', 'en_US.UTF-8', '--yes'], console)
                    self.assertEqual('error', result['status'])
                    self.assertIn('remains enabled', result['message'])
                    self.assertEqual([['locale', '-a'], ['locale-gen', '--keep-existing']], [call.args[0] for call in run.call_args_list])

    def test_update_strategy_changes_real_fixture_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            available = root / 'action-available.d'; available.mkdir()
            active = root / 'action.d'; active.mkdir()
            default = available / '5-install.default'; default.write_text('default')
            alternate = available / '5-install.alt'; alternate.write_text('alternate')
            link = active / '5-install'
            plugin = system._plugin('System_Settings/Security_updates/Secupdates_adv_conf.py')
            plugin.CONF_DEFAULT, plugin.CONF_ALT, plugin.FILE_PATH = str(default), str(alternate), str(link)
            with patch.object(system, '_plugin', return_value=plugin):
                for console in (False, True):
                    with self.subTest(console=console):
                        if link.is_symlink():
                            link.unlink()
                        link.symlink_to(default)
                        result = self.run_command(['updates', 'strategy', 'set', 'alternate', '--yes'], console)
                        self.assertEqual('ok', result['status'])
                        self.assertEqual(str(alternate), os.readlink(link))
                        shown = self.run_command(['updates', 'strategy', 'show'], console)
                        self.assertEqual('alternate', shown['data']['strategy'])
                        link.unlink()
                        link.write_text('unexpected regular file')
                        result = self.run_command(['updates', 'strategy', 'set', 'default', '--yes'], console)
                        self.assertEqual('error', result['status'])
                        self.assertEqual('unexpected regular file', link.read_text())
                        link.unlink()

    def test_certificate_status_filters_credential_fields(self):
        expected = {'available': True, 'domains': ['example.org'], 'renewal_enabled': True,
                    'auth_token': 'never-print-this', 'provider_credentials': {'password': 'never-print-this'}}
        service = types.SimpleNamespace(status=lambda: expected)
        for console in (False, True):
            with self.subTest(console=console), patch.object(certificates, '_module', return_value=service):
                result = self.run_command(['certificate', 'status'], console)
                self.assertEqual('ok', result['status'])
                self.assertEqual(['example.org'], result['data']['domains'])
                self.assertTrue(result['data']['renewal_enabled'])
                self.assertNotIn('never-print-this', str(result))
                self.assertNotIn('never-print-this', self.last_stderr)
                service.status = lambda: (_ for _ in ()).throw(OSError('secret'))
                failure = self.run_command(['certificate', 'status'], console)
                self.assertEqual('error', failure['status'])
                self.assertNotIn('secret', str(failure))
                self.assertNotIn('secret', self.last_stderr)
                service.status = lambda: expected


if __name__ == '__main__':
    unittest.main()
