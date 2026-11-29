import io
import json
import os
from pathlib import Path
import pty
import select
import signal
import stat
import sys
import tempfile
import termios
import time
import unittest
from unittest.mock import patch

import management_registry as mr
import turnkey


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = mr.Registry()
        self.registry.register(mr.Command(('network', 'show'), 'Show network',
            lambda args, context: mr.Result('ok', {'name': 'test'})))
        self.ctx = mr.Context(io.StringIO(), io.StringIO(), io.StringIO())

    def test_help_errors_and_completion(self):
        self.assertIn('network show', self.registry.dispatch(['help'], self.ctx).message)
        for token in ('--help', 'help', '?'):
            self.assertIn('Show network', self.registry.dispatch(['network', 'show', token], self.ctx).message)
        self.assertEqual(self.registry.complete(['net']), ['network'])
        self.assertEqual(self.registry.complete(['network', 's']), ['show'])
        self.assertNotEqual(self.registry.dispatch(['missing'], self.ctx).exit_code, 0)
        self.assertNotEqual(self.registry.dispatch(['network', 'show', '--bad'], self.ctx).exit_code, 0)
        self.assertEqual(self.registry.dispatch(['network', 'show'], self.ctx).data, {'name': 'test'})

    def test_positional_help_is_an_argument(self):
        def configure(parser):
            parser.add_argument('value')
        self.registry.register(mr.Command(('set',), 'Set value',
            lambda args, context: mr.Result('ok', data=args.value), configure))
        for value in ('help', '?'):
            self.assertEqual(value, self.registry.dispatch(['set', value], self.ctx).data)
        self.assertIn('usage:', self.registry.dispatch(['set', '--help'], self.ctx).message)
        self.assertEqual('--help', self.registry.dispatch(['set', '--', '--help'], self.ctx).data)

    def test_interrupt_returns_json_and_interactive_continues_after_cleanup(self):
        events = []
        def load(registry, directory):
            def handler(args, ctx):
                try:
                    raise KeyboardInterrupt()
                finally:
                    events.append('cleaned')
            registry.register(mr.Command(('interrupt',), 'interrupt', handler))
        out = io.StringIO()
        with patch.object(turnkey, 'load_extensions', load), patch('sys.stdout', out):
            self.assertEqual(130, turnkey.main(['--json', 'interrupt']))
        result = json.loads(out.getvalue())
        self.assertEqual(('error', 130), (result['status'], result['exit_code']))
        self.assertEqual(['cleaned'], events)
        out = io.StringIO(); stdin = io.StringIO(); stdin.isatty = lambda: True
        with patch.object(turnkey, 'load_extensions', load), patch('sys.stdout', out), \
             patch('sys.stdin', stdin), patch('builtins.input', side_effect=['interrupt', 'help', 'exit']):
            self.assertEqual(0, turnkey.main([]))
        self.assertEqual(['cleaned', 'cleaned'], events)
        self.assertIn('Command interrupted.', out.getvalue())
        self.assertIn('Commands:', out.getvalue())

    def test_collisions_and_availability(self):
        with self.assertRaises(ValueError):
            self.registry.register(mr.Command(('network',), 'collision', None))
        self.registry.register(mr.Command(('missing',), 'missing', None, available=lambda: 'not installed'))
        self.assertEqual(self.registry.dispatch(['missing'], self.ctx).status, 'unavailable')

    def test_trust_check(self):
        class Fake: st_uid = 0; st_mode = stat.S_IFREG | 0o644
        mr._check(Fake())
        Fake.st_uid = 1
        with self.assertRaises(PermissionError): mr._check(Fake())
        Fake.st_uid = 0; Fake.st_mode = stat.S_IFREG | 0o666
        with self.assertRaises(PermissionError): mr._check(Fake())

    def test_extension_discovery_and_symlink_rejection(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / 'ok.py').write_text('def register(registry):\n    pass\n')
            with patch.object(mr, '_check'):
                mr.load_extensions(self.registry, directory)
                (directory / 'bad.py').symlink_to(directory / 'ok.py')
                with self.assertRaises(OSError): mr.load_extensions(self.registry, directory)

    @unittest.skipUnless(os.geteuid() == 0, "requires root-owned test directory")
    def test_real_privileged_discovery_refuses_unsafe_paths(self):
        with tempfile.TemporaryDirectory(dir='/root') as temp:
            directory = Path(temp)
            module = directory / 'ok.py'
            module.write_text('def register(registry):\n    pass\n')
            mr.load_extensions(self.registry, directory)
            module.chmod(0o666)
            with self.assertRaises(PermissionError): mr.load_extensions(self.registry, directory)
            module.chmod(0o644)
            directory.chmod(0o777)
            with self.assertRaises(PermissionError): mr.load_extensions(self.registry, directory)
            directory.chmod(0o700)
            module.unlink()
            module.symlink_to('/etc/passwd')
            with self.assertRaises(OSError): mr.load_extensions(self.registry, directory)

    def test_backup_setup_state_is_pending(self):
        from types import SimpleNamespace
        import management_status
        with patch.object(management_status.shutil, 'which', return_value='/bin/test'), \
             patch.object(management_status.subprocess, 'run', return_value=SimpleNamespace(returncode=11, stdout='not initialized')):
            self.assertEqual(management_status._probe(['tklbam-status', '--short'], (10, 11))['state'], 'pending')

    def test_main_json_and_non_tty_help(self):
        out = io.StringIO()
        with patch.object(turnkey, 'load_extensions'), patch('sys.stdout', out), \
             patch.object(turnkey.management_status, 'status', return_value=mr.Result('ok')):
            self.assertEqual(turnkey.main(['--json', 'status']), 0)
        self.assertEqual(json.loads(out.getvalue())['status'], 'ok')
        out = io.StringIO()
        with patch.object(turnkey, 'load_extensions'), patch('sys.stdout', out), patch('sys.stdin', io.StringIO()):
            self.assertEqual(turnkey.main([]), 0)
        self.assertIn('status', out.getvalue())

    def test_reserved_roots(self):
        for name in ('help', '?', 'exit', 'quit'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.registry.register(mr.Command((name, 'foo'), 'reserved', None))
        for name in ('help', '?'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.registry.register(mr.Command(('nested', name), 'reserved', None))

    def test_nested_reserved_extension_rejected_in_both_modes(self):
        def load(registry, directory):
            registry.register(mr.Command(('nested', 'help'), 'unreachable', None))
        for interactive in (False, True):
            out = io.StringIO(); stdin = io.StringIO(); stdin.isatty = lambda: interactive
            with self.subTest(interactive=interactive), patch.object(turnkey, 'load_extensions', load), \
                 patch('sys.stdout', out), patch('sys.stdin', stdin):
                self.assertEqual(turnkey.main([]), 1)
            self.assertIn('invalid command path', out.getvalue())

    def test_extension_exception_is_json(self):
        for exc in (RuntimeError('failed'), ImportError('broken'), SystemExit('exit')):
            out = io.StringIO(); err = io.StringIO()
            with patch.object(turnkey, 'load_extensions', side_effect=exc), \
                 patch('sys.stdout', out), patch('sys.stderr', err):
                self.assertEqual(turnkey.main(['--json', 'status']), 1)
            self.assertEqual(json.loads(out.getvalue())['status'], 'error')

    def test_json_option_prefix_and_console(self):
        out = io.StringIO(); err = io.StringIO()
        def load(registry, directory):
            def configure(parser): parser.add_argument('value')
            def handler(args, ctx):
                print('noise')
                return mr.Result('ok', {'value': args.value})
            registry.register(mr.Command(('echo',), 'echo', handler, configure))
        with patch.object(turnkey, 'load_extensions', load), patch('sys.stdout', out), patch('sys.stderr', err):
            self.assertEqual(turnkey.main(['--json', 'echo', '--', '--json']), 0)
        self.assertEqual(json.loads(out.getvalue())['data']['value'], '--json')
        self.assertIn('noise', err.getvalue())
        out = io.StringIO(); err = io.StringIO(); stdin = io.StringIO(); stdin.isatty = lambda: True
        with patch.object(turnkey, 'load_extensions', load), patch('sys.stdout', out), \
             patch('sys.stderr', err), patch('sys.stdin', stdin), \
             patch('builtins.input', side_effect=['--json echo value', 'exit']):
            self.assertEqual(turnkey.main([]), 0)
        self.assertEqual(json.loads(out.getvalue())['data']['value'], 'value')
        self.assertIn('turnkey> ', err.getvalue())

    def test_json_excludes_extension_subprocess_stdout(self):
        import subprocess
        import sys
        script = """import os, sys, turnkey
from management_registry import Command, Result
def load(registry, directory):
    print('registration noise')
    def run(args, context):
        os.write(1, b'child output\\n')
        return Result('ok')
    registry.register(Command(('noisy',), 'noisy', run))
turnkey.load_extensions = load
sys.exit(turnkey.main(['--json', 'noisy']))
"""
        result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'ok')
        self.assertIn('registration noise', result.stderr)
        self.assertIn('child output', result.stderr)

    def test_status_health_and_failures(self):
        import management_status as status
        patchers = [patch.object(status, '_network_snapshot', return_value={'state': 'ok'}),
                    patch.object(status, '_services', return_value={'state': 'ok'}),
                    patch.object(status, '_local_hub', return_value={'state': 'ok'}),
                    patch.object(status, '_security_contact', return_value={'state': 'unset'}),
                    patch.object(status, '_app_name', return_value='Example')]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        for daily, expected in [('success', 'ok'), ('failed', 'error'),
                                ('running', 'pending'), ('unknown', 'unavailable')]:
            security = {'state': 'ok', 'output': json.dumps({'schema_version': 1, 'result': 'success', 'daily': {'result': daily}})}
            with patch.object(status, '_probe', side_effect=[{'state': 'ok'}, security]):
                result = status.status(None, self.ctx)
            self.assertEqual(result.status, expected)
            self.assertEqual(result.exit_code == 0, expected == 'ok')
        security = {'state': 'ok', 'output': json.dumps({'schema_version': 1, 'result': 'failed', 'daily': {'result': 'success'}})}
        with patch.object(status, '_probe', side_effect=[{'state': 'ok'}, security]):
            self.assertEqual(status.status(None, self.ctx).status, 'error')
        with patch.object(status, '_probe', side_effect=[{'state': 'error'}, {'state': 'ok', 'output': '{'}]):
            self.assertEqual(status.status(None, self.ctx).status, 'error')

    def test_extension_dataclass_import(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'example.py').write_text('from dataclasses import dataclass\n@dataclass\nclass T:\n    x: int\ndef register(registry):\n    pass\n')
            with patch.object(mr, '_check'):
                mr.load_extensions(self.registry, Path(temp))

    def test_interactive_uses_same_dispatch(self):
        out = io.StringIO(); err = io.StringIO()
        stdin = io.StringIO(); stdin.isatty = lambda: True
        with patch.object(turnkey, 'load_extensions'), patch('sys.stdout', out), patch('sys.stderr', err), \
             patch('sys.stdin', stdin), patch('builtins.input', side_effect=['status', 'help', 'exit']):
            self.assertEqual(turnkey.main([]), 0)
        self.assertIn('Server status', out.getvalue())
        self.assertIn('Commands:', out.getvalue())


class ConsoleTerminalTests(unittest.TestCase):
    def test_resize_redraws_prompt_and_preserves_line_editing(self):
        pid, terminal = pty.fork()
        if pid == 0:
            termios.tcsetwinsize(0, (24, 80))
            os.execve(sys.executable, [sys.executable, turnkey.__file__],
                      {**os.environ, 'TERM': 'xterm', 'INPUTRC': os.devnull})

        def read_until(expected):
            output = b''
            deadline = time.monotonic() + 5
            while expected not in output:
                if not select.select([terminal], [], [], max(0, deadline - time.monotonic()))[0]:
                    self.fail(f'Expected {expected!r} at the terminal, got {output!r}')
                output += os.read(terminal, 4096)

        try:
            read_until(b'turnkey> ')
            os.write(terminal, b'help networkx')
            read_until(b'help networkx')
            termios.tcsetwinsize(terminal, (24, 60))
            read_until(b'turnkey> help networkx')
            os.write(terminal, b'\x7f\r')
            read_until(b'network proxy')
        finally:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.close(terminal)
            os.waitpid(pid, 0)


if __name__ == '__main__': unittest.main()
