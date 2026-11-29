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

    def test_security_contact_accepts_arguments_and_stdin_and_preserves_forwarding(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state, aliases, disabled = (root / name for name in ('state', 'aliases', 'disabled'))
            status = system.management_status

            def configure(argv, **kwargs):
                self.assertEqual(system.SECURITY_CONTACT_HELPER, argv[0])
                self.assertTrue(kwargs['check'])
                address = argv[1]
                state.write_text(json.dumps({'notification_choice': address}))
                if not disabled.exists():
                    aliases.write_text('root: ' + address + '\n')

            with patch.multiple(status, ONBOARDING_STATE=state, ALIASES=aliases, FORWARD_DISABLED=disabled), \
                 patch.object(system.subprocess, 'run', side_effect=configure) as run:
                command = ['system', 'security-contact', 'set']
                self.assertEqual(2, self.registry.dispatch([*command, 'first@example.org'], self.context).exit_code)
                run.assert_not_called()
                self.assertEqual(0, self.registry.dispatch([*command, 'first@example.org', '--yes'], self.context).exit_code)
                show = ['system', 'security-contact', 'show']
                self.assertEqual({'state': 'enabled', 'address': 'first@example.org'},
                                 self.registry.dispatch(show, self.context).data)
                self.assertEqual(0, self.registry.dispatch([*command, 'first@example.org'], self.context).exit_code)
                run.assert_called_once()
                disabled.touch()
                aliases.write_text('root: root\n')
                self.context.stdin = io.StringIO('second@example.org\n')
                self.assertEqual(0, self.registry.dispatch([*command, '--yes'], self.context).exit_code)
                self.assertEqual({'state': 'disabled', 'address': 'second@example.org'},
                                 self.registry.dispatch(show, self.context).data)
                self.assertEqual('root: root\n', aliases.read_text())

    def test_security_contact_refuses_custom_root_alias_without_calling_helper(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            aliases = root / 'aliases'
            status = system.management_status
            with patch.multiple(status, ONBOARDING_STATE=root / 'state', ALIASES=aliases,
                                FORWARD_DISABLED=root / 'disabled'), patch.object(system.subprocess, 'run') as run:
                for alias in ('root: |/usr/bin/filter\n', 'root: a@example.org, b@example.org\n',
                              'root: a@example.org,\n b@example.org\n'):
                    with self.subTest(alias=alias):
                        aliases.write_text(alias)
                        result = self.registry.dispatch(
                            ['system', 'security-contact', 'set', 'admin@example.org', '--yes'], self.context)
                        self.assertEqual(3, result.exit_code)
                        self.assertIn('custom root alias', result.message)
                        self.assertEqual(alias, aliases.read_text())
                run.assert_not_called()

    def test_proxy_secret_is_read_from_stdin_and_redacted(self):
        from unittest.mock import Mock
        plugin = Mock()
        plugin.get_proxy.return_value = 'http://user:secret@proxy.example:8080'
        plugin.CONF = '/nonexistent/apt-proxy'
        self.context.stdin = io.StringIO('http://user:secret@proxy.example:8080\n')
        with patch.object(system, '_plugin', return_value=plugin), patch.object(system, '_write_proxy') as write:
            result = self.registry.dispatch(['network', 'proxy', 'set'], self.context)
            self.assertEqual(0, result.exit_code)
            self.assertNotIn('secret', str(result))
            write.assert_called_once_with('http://user:secret@proxy.example:8080')
            shown = self.registry.dispatch(['network', 'proxy', 'show'], self.context)
            self.assertEqual('http://proxy.example:8080', shown.data['url'])
            self.assertNotIn('secret', str(shown))

    def test_proxy_argument_accepts_only_urls_without_credentials(self):
        from types import SimpleNamespace
        self.context.stdin = io.StringIO('unused\n')
        with patch.object(system, '_plugin', return_value=SimpleNamespace(CONF='/nonexistent/apt-proxy')), \
             patch.object(system, '_write_proxy') as write:
            result = self.registry.dispatch(['network', 'proxy', 'set', 'https://proxy.example:8080'], self.context)
            self.assertEqual(0, result.exit_code)
            write.assert_called_once_with('https://proxy.example:8080')
            result = self.registry.dispatch(['network', 'proxy', 'set', 'http://user:secret@proxy.example'], self.context)
            self.assertEqual(2, result.exit_code)
            self.assertIn('standard input', result.message)
            self.assertNotIn('user:secret', result.message)
            write.assert_called_once()
            self.assertIn('[URL]', self.registry.dispatch(['network', 'proxy', 'set', '?'], self.context).message)
        self.assertEqual(0, self.context.stdin.tell())

    def test_proxy_show_uses_last_same_line_assignment_without_disclosing_credentials(self):
        import json
        import turnkey
        plugin = system._plugin('Proxy_Settings/apt.py')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'proxy'
            path.write_text('Acquire::http::Proxy ""; Acquire::http::Proxy '
                            '"http://alice:EXAMPLE_SECRET@second.example";\n')
            with patch.object(plugin, 'CONF', str(path)), patch.object(system, '_plugin', return_value=plugin), \
                 patch.object(turnkey, 'load_extensions'):
                for structured in (False, True):
                    with self.subTest(structured=structured):
                        output, error = io.StringIO(), io.StringIO()
                        argv = (['--json'] if structured else []) + ['network', 'proxy', 'show']
                        with patch('sys.stdout', output), patch('sys.stderr', error):
                            self.assertEqual(0, turnkey.main(argv))
                        self.assertNotIn('alice', output.getvalue() + error.getvalue())
                        self.assertNotIn('EXAMPLE_SECRET', output.getvalue() + error.getvalue())
                        data = json.loads(output.getvalue())
                        self.assertEqual('http://second.example',
                                         data['data']['url'] if structured else data['url'])

    def test_proxy_show_rejects_malformed_values_without_disclosing_credentials(self):
        from types import SimpleNamespace
        for value in ('alice:EXAMPLE_SECRET@second.example',
                      'http://alice:EXAMPLE_SECRET@second.example bad'):
            with self.subTest(value=value):
                plugin = SimpleNamespace(CONF='/nonexistent/apt-proxy', get_proxy=lambda: value)
                with patch.object(system, '_plugin', return_value=plugin):
                    result = self.registry.dispatch(['network', 'proxy', 'show'], self.context)
                self.assertEqual(1, result.exit_code)
                self.assertNotIn('EXAMPLE_SECRET', str(result))

    def test_proxy_show_redacts_credentials_for_other_proxy_schemes(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'proxy'
            path.write_text('Acquire::http::Proxy "socks5h://user:secret@127.0.0.1:9050";\n')
            plugin = SimpleNamespace(CONF=str(path), get_proxy=lambda: '')
            with patch.object(system, '_plugin', return_value=plugin):
                result = self.registry.dispatch(['network', 'proxy', 'show'], self.context)
            self.assertEqual(0, result.exit_code)
            self.assertEqual('socks5h://127.0.0.1:9050', result.data['url'])
            self.assertNotIn('secret', str(result))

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
            self.assertEqual(3, result.exit_code)
            self.assertEqual(2, run.call_count)

    def test_hostname_help_is_a_valid_positional_value(self):
        result = self.registry.dispatch(['system', 'hostname', 'set', 'help'], self.context)
        self.assertEqual(2, result.exit_code)
        self.assertIn('requires --yes', result.message)

    def test_invalid_hostname_never_calls_hostname(self):
        with patch.object(system.subprocess, 'run') as run:
            result = self.registry.dispatch(['system', 'hostname', 'set', 'bad/name', '--yes'], self.context)
            self.assertEqual(2, result.exit_code)
            run.assert_not_called()

    def test_proxy_file_is_private_and_preserves_other_apt_directives(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'proxy'
            path.write_text('Acquire::Retries "3";\nAcquire::http::Proxy "http://old";\n')
            path.chmod(0o644)
            with patch.object(system, '_plugin', return_value=SimpleNamespace(CONF=str(path))):
                system._write_proxy('http://user:secret@proxy.example:8080')
            self.assertEqual(0o600, path.stat().st_mode & 0o777)
            self.assertIn('Acquire::Retries "3";', path.read_text())
            self.assertIn('user:secret@proxy.example:8080', path.read_text())

    def test_proxy_set_skips_normalized_private_file(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'proxy'
            path.write_text('Acquire::http::Proxy "http://same";\n')
            path.chmod(0o600)
            self.context.stdin = io.StringIO('http://same\n')
            with patch.object(system, '_plugin', return_value=SimpleNamespace(CONF=str(path))), \
                 patch.object(system, '_write_proxy') as write:
                result = self.registry.dispatch(['network', 'proxy', 'set'], self.context)
                self.assertEqual(0, result.exit_code)
                write.assert_not_called()
                path.chmod(0o644)
                self.context.stdin = io.StringIO('http://same\n')
                self.assertEqual(0, self.registry.dispatch(['network', 'proxy', 'set'], self.context).exit_code)
                write.assert_called_once_with('http://same')

    def test_duplicate_proxy_settings_are_normalized_for_apt(self):
        import subprocess
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'proxy'
            path.write_text('Acquire::Retries "3";\nAcquire::http::Proxy "http://first";\n'
                            '  Acquire::http::Proxy "http://last";\n')
            plugin = SimpleNamespace(CONF=str(path), get_proxy=lambda: 'http://last')
            with patch.object(system, '_plugin', return_value=plugin):
                self.context.stdin = io.StringIO('http://new\n')
                self.assertEqual(0, self.registry.dispatch(['network', 'proxy', 'set'], self.context).exit_code)
                output = subprocess.check_output(['apt-config', '-c', str(path), 'dump'], text=True)
                self.assertIn('Acquire::http::Proxy "http://new";', output)
                self.assertIn('Acquire::Retries "3";', output)
                self.assertEqual(1, path.read_text().count('Acquire::http::Proxy'))
                self.assertEqual(0, self.registry.dispatch(['network', 'proxy', 'clear', '--yes'], self.context).exit_code)
                output = subprocess.check_output(['apt-config', '-c', str(path), 'dump'], text=True)
                self.assertIn('Acquire::http::Proxy "";', output)
                self.assertIn('Acquire::Retries "3";', output)

    def test_clear_same_line_proxy_assignments_preserves_other_directives(self):
        import subprocess
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'proxy'
            path.write_text('Acquire::http::Proxy ""; Acquire::http::Proxy "http://last"; '
                            'Acquire::Retries "3"; // Acquire::http::Proxy "http://comment";\n')
            plugin = SimpleNamespace(CONF=str(path), get_proxy=lambda: '')
            with patch.object(system, '_plugin', return_value=plugin):
                result = self.registry.dispatch(['network', 'proxy', 'clear', '--yes'], self.context)
            self.assertEqual(0, result.exit_code)
            output = subprocess.check_output(['apt-config', '-c', str(path), 'dump'], text=True)
            self.assertIn('Acquire::http::Proxy "";', output)
            self.assertIn('Acquire::Retries "3";', output)
            self.assertIn('// Acquire::http::Proxy "http://comment";', path.read_text())
            self.assertEqual([''], system._proxy_matches(path.read_text()))

    def test_proxy_tty_input_does_not_echo(self):
        import os, pty, select, time
        pid, fd = pty.fork()
        if pid == 0:
            import sys
            ctx = Context(sys.stdin, sys.stdout, sys.stderr)
            original = system.termios.tcsetattr
            def delayed_tcsetattr(fd, when, attrs):
                # Give the parent time to respond if the prompt is printed early.
                if not attrs[3] & system.termios.ECHO:
                    time.sleep(0.3)
                return original(fd, when, attrs)
            system.termios.tcsetattr = delayed_tcsetattr
            try:
                value = system._read_proxy(ctx)
                print('received' if value == 'http://u:secret@example.org' else 'bad', flush=True)
                os._exit(0)
            except Exception:
                os._exit(1)
        transcript = b''
        try:
            deadline = time.monotonic() + 5
            while b'APT proxy URL:' not in transcript and time.monotonic() < deadline:
                if select.select([fd], [], [], 0.2)[0]:
                    transcript += os.read(fd, 4096)
            self.assertIn(b'APT proxy URL:', transcript)
            os.write(fd, b'http://u:secret@example.org\n')
            while time.monotonic() < deadline:
                if select.select([fd], [], [], 0.2)[0]:
                    try:
                        transcript += os.read(fd, 4096)
                    except OSError:
                        break
                done, status = os.waitpid(pid, os.WNOHANG)
                if done:
                    self.assertEqual(0, os.waitstatus_to_exitcode(status))
                    pid = 0
                    break
            self.assertIn(b'received', transcript)
            self.assertNotIn(b'secret', transcript)
        finally:
            if pid:
                os.kill(pid, 9)
                os.waitpid(pid, 0)
            os.close(fd)

    def test_hostname_appends_missing_mapping_and_reports_restart_failure(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            host = base / 'hostname'; hosts = base / 'hosts'; postfix = base / 'postfix'; interfaces = base / 'interfaces'
            host.write_text('old\n')
            hosts.write_text('127.0.0.1 localhost\n')
            postfix.write_text('myhostname\t= old\n')
            interfaces.write_text('  hostname old\n')
            with patch.object(system, 'HOSTNAME_FILE', host), patch.object(system, 'HOSTS_FILE', hosts), \
                 patch.object(system, 'POSTFIX_FILE', postfix), patch.object(system, 'INTERFACES_FILE', interfaces), \
                 patch('socket.gethostname', return_value='old'), \
                 patch.object(system.subprocess, 'run', side_effect=[SimpleNamespace(returncode=0), SimpleNamespace(returncode=1)]):
                result = self.registry.dispatch(['system', 'hostname', 'set', 'test.example', '--restart-network', '--yes'], self.context)
            self.assertEqual(1, result.exit_code)
            self.assertIn('127.0.1.1 test test.example', hosts.read_text())
            self.assertIn('myhostname = test.example', postfix.read_text())
            self.assertIn('  hostname test.example', interfaces.read_text())

    def test_timezone_uses_localtime_and_repairs_legacy_file(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory); zones = base / 'zones'; zones.mkdir(); (zones / 'UTC').write_bytes(b'TZifdata')
            path = base / 'timezone'; path.write_text('old\n')
            localtime = base / 'localtime'; localtime.write_text('old')
            with patch.object(system, 'ZONEINFO', zones), patch.object(system, 'TIMEZONE_FILE', path), \
                 patch.object(system, 'LOCALTIME_FILE', localtime):
                self.assertEqual(0, self.registry.dispatch(['system', 'timezone', 'set', 'UTC', '--yes'], self.context).exit_code)
                self.assertEqual('UTC', self.registry.dispatch(['system', 'timezone', 'show'], self.context).data['timezone'])
                self.assertEqual('UTC\n', path.read_text())
                self.assertEqual(zones / 'UTC', localtime.resolve())
                path.write_text('old\n')
                with patch.object(Path, 'write_text', side_effect=PermissionError('denied')):
                    partial = self.registry.dispatch(['system', 'timezone', 'set', 'UTC', '--yes'], self.context)
                self.assertEqual(1, partial.exit_code)
                self.assertEqual({'timezone': 'UTC'}, partial.data)
                self.assertIn('selected time zone is active', partial.message)
                self.assertEqual(zones / 'UTC', localtime.resolve())
                path.write_text('wrong\n')
                self.assertEqual(0, self.registry.dispatch(['system', 'timezone', 'set', 'UTC', '--yes'], self.context).exit_code)
                self.assertEqual('UTC\n', path.read_text())
                localtime.unlink(); localtime.write_bytes(b'TZifdata')
                self.assertEqual('UTC', self.registry.dispatch(['system', 'timezone', 'show'], self.context).data['timezone'])
                (zones / 'zone.tab').write_text('not a zone')
                for invalid in ('zone.tab', str(zones / 'UTC')):
                    self.assertEqual(2, self.registry.dispatch(['system', 'timezone', 'set', invalid, '--yes'], self.context).exit_code)
                with patch.object(system.os, 'replace', side_effect=OSError('failed')):
                    localtime.unlink()
                    self.assertEqual(1, self.registry.dispatch(['system', 'timezone', 'set', 'UTC', '--yes'], self.context).exit_code)

    def test_locale_enables_requested_locale_and_preserves_existing(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory); supported = base / 'SUPPORTED'; gen = base / 'locale.gen'; config = base / 'locale'
            supported.write_text('en_GB.UTF-8 UTF-8\n')
            gen.write_text('en_US.UTF-8 UTF-8\n# en_GB.UTF-8 UTF-8\n')
            config.write_text('LANG=en_US.UTF-8\n')
            with patch.object(system, 'LOCALE_SUPPORTED', supported), patch.object(system, 'LOCALE_GEN', gen), \
                 patch.object(system, 'LOCALE_FILE', config), \
                 patch.object(system.subprocess, 'run', side_effect=[SimpleNamespace(returncode=0, stdout='C\n'),
                     SimpleNamespace(returncode=0), SimpleNamespace(returncode=1)]) as run:
                result = self.registry.dispatch(['system', 'locale', 'set', 'en_GB.utf8', '--yes'], self.context)
            self.assertEqual(1, result.exit_code)
            self.assertIn('remains enabled', result.message)
            self.assertEqual(['locale-gen', '--keep-existing'], run.call_args_list[1].args[0])
            self.assertEqual('en_US.UTF-8 UTF-8\nen_GB.UTF-8 UTF-8\n', gen.read_text())

    def test_apt_reads_private_proxy_configuration(self):
        import shutil
        from types import SimpleNamespace
        if not shutil.which('apt-config'):
            self.skipTest('apt-config unavailable')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'proxy'
            with patch.object(system, '_plugin', return_value=SimpleNamespace(CONF=str(path))):
                system._write_proxy('http://user:secret@proxy.example:8080')
            output = system.subprocess.run(['apt-config', '-c', str(path), 'dump'], capture_output=True, text=True, check=True).stdout
            self.assertIn('proxy.example:8080', output)
            self.assertEqual(0o600, path.stat().st_mode & 0o777)

    def test_keyboard_install_requires_explicit_opt_in(self):
        from types import SimpleNamespace
        def run(cmd, **kwargs):
            if cmd[0] == 'dpkg-query':
                return SimpleNamespace(returncode=1, stdout='')
            self.fail('No installation should run')
        with patch.object(system, '_keyboard_values', return_value=None), patch.object(system.subprocess, 'run', side_effect=run):
            result = self.registry.dispatch(['system', 'keyboard', 'set', 'us', '--yes'], self.context)
        self.assertEqual(3, result.exit_code)
        self.assertIn('--install-missing', result.message)

    def test_keyboard_success_checks_resultant_configuration(self):
        from types import SimpleNamespace
        def run(cmd, **kwargs):
            return SimpleNamespace(returncode=0, stdout='installed' if cmd[0] == 'dpkg-query' else '')
        with tempfile.TemporaryDirectory() as directory:
            keyboard = Path(directory) / 'keyboard'; keyboard.write_text('XKBLAYOUT="de"\nXKBVARIANT=""\n')
            with patch.object(system, 'KEYBOARD_FILE', keyboard), patch.object(system, '_valid_keyboard', return_value=True), patch.object(system.subprocess, 'run', side_effect=run):
                result = self.registry.dispatch(['system', 'keyboard', 'set', 'us', '--variant', 'intl', '--yes'], self.context)
            self.assertIn('XKBVARIANT="intl"', keyboard.read_text())
        self.assertEqual(0, result.exit_code)

    def test_keyboard_rejects_backend_success_without_applied_layout(self):
        from types import SimpleNamespace
        def run(cmd, **kwargs):
            return SimpleNamespace(returncode=0, stdout='installed' if cmd[0] == 'dpkg-query' else '')
        with tempfile.TemporaryDirectory() as directory:
            keyboard = Path(directory) / 'keyboard'; keyboard.write_text('XKBLAYOUT="de"\n')
            with patch.object(system, 'KEYBOARD_FILE', keyboard), patch.object(system, '_keyboard_values', return_value={'XKBLAYOUT': 'de'}), \
                 patch.object(system, '_valid_keyboard', return_value=True), patch.object(system.subprocess, 'run', side_effect=run):
                result = self.registry.dispatch(['system', 'keyboard', 'set', 'us', '--yes'], self.context)
        self.assertEqual(1, result.exit_code)

    def test_rootmail_custom_alias_and_success_through_cli(self):
        import sys, types
        from unittest.mock import Mock
        rootmail = Mock()
        rootmail.status.return_value = {'state': 'custom'}
        with patch.dict(sys.modules, {'libinithooks': types.SimpleNamespace(rootmail=rootmail)}):
            self.assertEqual(3, self.registry.dispatch(['system', 'mail-forwarding', 'set', 'enable', '--yes'], self.context).exit_code)
            rootmail.set_forwarding.assert_not_called()
            rootmail.status.return_value = {'state': 'disabled', 'address': 'admin@example.org'}
            self.assertEqual(0, self.registry.dispatch(['system', 'mail-forwarding', 'set', 'enable', '--yes'], self.context).exit_code)
            rootmail.set_forwarding.assert_called_once_with(True)

    def test_proxy_tty_restores_echo_on_interrupted_input(self):
        import os, pty, termios
        master, slave = pty.openpty()
        class InterruptedInput:
            def isatty(self):
                return True
            def fileno(self):
                return slave
            def readline(self, limit):
                self.echo_during_read = termios.tcgetattr(slave)[3] & termios.ECHO
                raise KeyboardInterrupt
        incoming = InterruptedInput()
        context = Context(incoming, io.StringIO(), io.StringIO())
        original = termios.tcgetattr(slave)
        try:
            with self.assertRaises(KeyboardInterrupt):
                system._read_proxy(context)
            self.assertFalse(incoming.echo_during_read)
            self.assertEqual(original, termios.tcgetattr(slave))
        finally:
            os.close(master)
            os.close(slave)
