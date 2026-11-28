import io
import json
import os
from pathlib import Path
import stat
import tempfile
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
        self.assertIn('Show network', self.registry.dispatch(['network', 'show', '?'], self.ctx).message)
        self.assertEqual(self.registry.complete(['net']), ['network'])
        self.assertEqual(self.registry.complete(['network', 's']), ['show'])
        self.assertNotEqual(self.registry.dispatch(['missing'], self.ctx).exit_code, 0)
        self.assertNotEqual(self.registry.dispatch(['network', 'show', '--bad'], self.ctx).exit_code, 0)
        self.assertEqual(self.registry.dispatch(['network', 'show'], self.ctx).data, {'name': 'test'})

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
        with patch.object(turnkey, 'load_extensions'), patch('sys.stdout', out):
            self.assertEqual(turnkey.main(['--json', 'status']), 0)
        self.assertEqual(json.loads(out.getvalue())['status'], 'ok')
        out = io.StringIO()
        with patch.object(turnkey, 'load_extensions'), patch('sys.stdout', out), patch('sys.stdin', io.StringIO()):
            self.assertEqual(turnkey.main([]), 0)
        self.assertIn('status', out.getvalue())

    def test_interactive_uses_same_dispatch(self):
        out = io.StringIO(); err = io.StringIO()
        stdin = io.StringIO(); stdin.isatty = lambda: True
        with patch.object(turnkey, 'load_extensions'), patch('sys.stdout', out), patch('sys.stderr', err), \
             patch('sys.stdin', stdin), patch('builtins.input', side_effect=['status', 'help', 'exit']):
            self.assertEqual(turnkey.main([]), 0)
        self.assertIn('Server status', out.getvalue())
        self.assertIn('Commands:', out.getvalue())


if __name__ == '__main__': unittest.main()
