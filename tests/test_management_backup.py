import argparse
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import management_backup as backup
import turnkey
from management_registry import Context, Registry


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        backup.register(self.registry)
        self.ctx = Context(io.StringIO(), io.StringIO(), io.StringIO())

    def call(self, *args):
        return self.registry.dispatch(list(args), self.ctx)

    def test_one_shot_and_console_use_the_same_backup_registry(self):
        fake = subprocess.CompletedProcess([], 10, stdout='', stderr='')
        output = io.StringIO()
        with patch.object(turnkey, 'load_extensions'), patch.object(backup.subprocess, 'run', return_value=fake), \
             patch('sys.stdout', output), patch('sys.stderr', io.StringIO()):
            self.assertEqual(turnkey.main(['--json', 'backup', 'status']), 0)
        self.assertEqual(json.loads(output.getvalue())['data']['state'], 'ready_for_first_backup')
        output = io.StringIO(); source = io.StringIO(); source.isatty = lambda: True
        with patch.object(turnkey, 'load_extensions'), patch.object(backup.subprocess, 'run', return_value=fake), \
             patch('sys.stdout', output), patch('sys.stderr', io.StringIO()), patch('sys.stdin', source), \
             patch('builtins.input', side_effect=['--json backup status', 'exit']):
            self.assertEqual(turnkey.main([]), 0)
        self.assertEqual(json.loads(output.getvalue())['data']['state'], 'ready_for_first_backup')

    def test_status_exit_codes(self):
        for code, state, exit_code in [(0, 'ready', 0), (10, 'ready_for_first_backup', 0), (11, 'setup_required', 2)]:
            with self.subTest(code=code), patch.object(backup.subprocess, 'run', return_value=subprocess.CompletedProcess([], code, stdout='ok', stderr='')):
                result = self.call('backup', 'status')
                self.assertEqual((result.data['state'], result.exit_code), (state, exit_code))

    def test_setup_requires_hub_and_does_not_start_init(self):
        with patch.object(backup.management_hub, '_call', return_value=({'connection_status': 'disconnected'}, None)), patch.object(backup.subprocess, 'run') as run:
            result = self.call('backup', 'setup')
        self.assertEqual(result.status, 'pending')
        self.assertIn('hub connect', result.message)
        run.assert_not_called()

    def test_setup_action_url_is_same_origin_and_does_not_echo_secrets(self):
        fallback = 'https://hub.turnkeylinux.org/backup/'
        good = 'https://hub.turnkeylinux.org/backup/settings/'
        with patch.object(backup.management_hub, '_call', return_value=({'connection_status': 'linked'}, None)):
            for error, expected in [
                ('Finish migrating your backup account\n' + good, good),
                ('connect your AWS account\nhttps://hub.turnkeylinux.org.evil.test/token', fallback),
                ('connect your AWS account\nhttps://hub.turnkeylinux.org/backup/?token=secret', fallback),
                ('connect your AWS account\nhttps://user@hub.turnkeylinux.org/backup/', fallback),
                ('connect your AWS account\nhttps://hub.turnkeylinux.org/%0aevil', fallback),
            ]:
                with self.subTest(error=error), patch.object(backup.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, stdout='', stderr=error)):
                    result = self.call('backup', 'setup')
                    self.assertEqual(result.status, 'pending')
                    self.assertIn(expected, result.message)
                    self.assertNotIn('secret', result.message)

    def test_setup_known_pending_and_generic_failure(self):
        with patch.object(backup.management_hub, '_call', return_value=({'connection_status': 'linked'}, None)), patch.object(backup.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, stdout='', stderr='Enable backups for this server')) as run:
            result = self.call('backup', 'setup')
        self.assertEqual(result.status, 'pending')
        self.assertEqual(run.call_args.kwargs['stdin'], subprocess.DEVNULL)

    def test_list_filters_incomplete_backups(self):
        text = '12\tYes\t2025\t2026\t42\tGood\n13\tNo\ta\tb\t0\tIncomplete\ninvalid\n'
        with patch.object(backup.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, stdout=text, stderr='')) as run:
            result = self.call('backup', 'list')
        self.assertEqual(result.data['backups'][0]['id'], '12')
        self.assertTrue(result.data['backups'][0]['passphrase_required'])
        self.assertEqual(len(result.data['backups']), 1)
        self.assertEqual(run.call_args.args[0][1], backup.LIST_FORMAT)

    def test_restore_requires_confirmation_and_numeric_id(self):
        with patch.object(backup, '_execute') as execute:
            self.assertEqual(self.call('backup', 'restore', 'foo', '--yes').exit_code, 2)
            self.assertEqual(self.call('backup', 'restore', '10').exit_code, 2)
            execute.assert_not_called()

    def test_restore_secret_stdin_and_exit_codes(self):
        self.ctx.stdin = io.StringIO('private-secret\n')
        with patch.object(backup, '_execute', return_value=(11, None)) as execute:
            result = self.call('backup', 'restore', '42', '--yes', '--passphrase-stdin')
        self.assertIn('Incorrect', result.message)
        self.assertEqual(execute.call_args.args[0], ['tklbam-restore', '--noninteractive', '42'])
        self.assertEqual(execute.call_args.args[2], 'private-secret')
        self.assertNotIn('private-secret', result.message)
        with patch.object(backup, '_execute', return_value=(10, None)):
            self.assertIn('compatible', self.call('backup', 'restore', '42', '--yes').message)

    def test_secrets_with_edge_whitespace_are_rejected_before_backend(self):
        for value in [' trailing \n', ' leading\n', 'trailing \n', '\n']:
            with self.subTest(value=value), patch.object(backup, '_execute') as execute:
                self.ctx.stdin = io.StringIO(value)
                self.assertEqual(self.call('backup', 'passphrase', 'set').exit_code, 2)
                execute.assert_not_called()

    def test_generated_delivery_is_private_and_precedes_backend(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'secret'
            def backend(command, ctx, secret):
                self.assertEqual(target.read_text(), secret + '\n')
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
                return 0, None
            with patch.object(backup, '_execute', side_effect=backend):
                result = self.call('backup', 'passphrase', 'set', '--generate', '--output-file', str(target))
            self.assertEqual(result.status, 'ok')
            self.assertNotIn(target.read_text().strip(), result.message)
            with patch.object(backup, '_execute') as execute:
                result = self.call('backup', 'passphrase', 'set', '--generate', '--output-file', str(target))
            self.assertEqual(result.exit_code, 2)
            execute.assert_not_called()

    def test_generated_file_is_readable_under_restrictive_umask(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'secret'
            old = os.umask(0o777)
            try:
                with patch.object(backup, '_execute', return_value=(0, None)):
                    result = self.call('backup', 'passphrase', 'set', '--generate', '--output-file', str(target))
            finally:
                os.umask(old)
            self.assertEqual(result.status, 'ok')
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

    def test_output_descriptor_protection(self):
        with patch.object(backup, '_execute') as execute:
            result = self.call('backup', 'passphrase', 'set', '--generate', '--output-fd', '1')
            self.assertEqual(result.exit_code, 2)
            execute.assert_not_called()
        with tempfile.NamedTemporaryFile(mode='w+') as dest, patch.object(backup, '_execute', return_value=(0, None)):
            os.fchmod(dest.fileno(), 0o600)
            self.assertEqual(self.call('backup', 'passphrase', 'set', '--generate', '--output-fd', str(dest.fileno())).status, 'ok')
            dest.seek(0)
            self.assertTrue(dest.read().strip())

    def test_nonempty_offset_and_append_descriptors_never_change_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'secret'
            path.write_text('preserve-existing')
            path.chmod(0o600)
            with path.open('r+') as dest, patch.object(backup, '_execute') as execute:
                self.assertEqual(self.call('backup', 'passphrase', 'set', '--generate', '--output-fd', str(dest.fileno())).exit_code, 2)
                execute.assert_not_called()
            self.assertEqual(path.read_text(), 'preserve-existing')
            path.write_text('')
            with path.open('r+') as dest, patch.object(backup, '_execute') as execute:
                dest.seek(4)
                self.assertEqual(self.call('backup', 'passphrase', 'set', '--generate', '--output-fd', str(dest.fileno())).exit_code, 2)
                execute.assert_not_called()
            with path.open('a') as dest, patch.object(backup, '_execute') as execute:
                self.assertEqual(self.call('backup', 'passphrase', 'set', '--generate', '--output-fd', str(dest.fileno())).exit_code, 2)
                execute.assert_not_called()

    def test_tty_echo_disabled_before_prompt_and_restored_on_interrupt(self):
        import pty
        import termios
        master, slave = pty.openpty()
        class InterruptedInput:
            def isatty(self): return True
            def fileno(self): return slave
            def readline(self, limit): raise KeyboardInterrupt
        class Prompt(io.StringIO):
            def write(self, value):
                if value.startswith('Backup passphrase'):
                    self.echo_during_prompt = termios.tcgetattr(slave)[3] & termios.ECHO
                return super().write(value)
        prompt = Prompt()
        original = termios.tcgetattr(slave)
        ctx = Context(InterruptedInput(), io.StringIO(), prompt, interactive=True)
        try:
            with self.assertRaises(KeyboardInterrupt):
                backup._read_secret(ctx, 'Backup passphrase: ')
            self.assertFalse(prompt.echo_during_prompt)
            self.assertEqual(original, termios.tcgetattr(slave))
        finally:
            os.close(master)
            os.close(slave)

    def test_failed_destination_never_changes_passphrase(self):
        with patch.object(backup.os, 'fsync', side_effect=OSError('full')), tempfile.NamedTemporaryFile(mode='w+') as dest, patch.object(backup, '_execute') as execute:
            os.fchmod(dest.fileno(), 0o600)
            self.assertEqual(self.call('backup', 'passphrase', 'set', '--generate', '--output-fd', str(dest.fileno())).exit_code, 2)
            execute.assert_not_called()

    def test_reports_enable_and_disable(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(backup, 'REPORTS', Path(directory) / 'success'):
            self.assertEqual(self.call('backup', 'reports', 'set', 'enable').exit_code, 2)
            self.assertEqual(self.call('backup', 'reports', 'set', 'enable', '--yes').status, 'ok')
            self.assertTrue(self.call('backup', 'reports', 'show').data['enabled'])
            self.assertEqual(self.call('backup', 'reports', 'set', 'disable').status, 'ok')
            self.assertFalse(self.call('backup', 'reports', 'show').data['enabled'])

    def test_rollback_confirmation_and_backend_failure(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(backup, 'ROLLBACK', Path(directory)):
            with patch.object(backup, '_execute', return_value=(1, None)) as execute:
                self.assertEqual(self.call('backup', 'rollback').exit_code, 2)
                self.assertEqual(self.call('backup', 'rollback', '--yes').exit_code, 1)
                self.assertEqual(execute.call_args.args[0], ['tklbam-restore-rollback', '--force'])

    def test_actual_subprocess_receives_secret_on_stdin_without_output_leak(self):
        code = ("import sys; value = sys.stdin.readline(); "
                "print(value); print(value, file=sys.stderr); "
                "sys.exit(11 if value == 'private-secret\\n' else 1)")
        rc, error = backup._execute([sys.executable, '-c', code], self.ctx, 'private-secret')
        self.assertIsNone(error)
        self.assertEqual(rc, 11)
        self.assertNotIn('private-secret', self.ctx.stdout.getvalue() + self.ctx.stderr.getvalue())

    def test_backend_streams_known_progress_and_omits_credentials(self):
        code = ("import os,sys,time; "
                "os.write(1,b'Backup Statistics\\nNewFiles 12\\n'); "
                "os.write(1,b'Processed 2 of 3 files\\n'); "
                "os.write(2,b'error: token=secret-value\\n'); "
                "os.write(1,b'Executing Duplicity to download s3://secret-value to /tmp/path\\n'); "
                "sys.exit(1)")
        rc, error = backup._execute([sys.executable, '-c', code], self.ctx, 'secret-value')
        self.assertIsNone(error)
        self.assertEqual(rc, 1)
        text = self.ctx.stderr.getvalue()
        self.assertIn('Backup Statistics', text)
        self.assertIn('NewFiles 12', text)
        self.assertIn('Processed 2 of 3 files', text)
        self.assertIn('Executing Duplicity to download backup.', text)
        self.assertIn('omitted', text)
        self.assertNotIn('secret-value', text)
        self.assertEqual(self.ctx.stdout.getvalue(), '')

    def test_create_plan_limit(self):
        with patch.object(backup, '_execute', return_value=(12, None)):
            self.assertIn('plan limit', self.call('backup', 'create').message)


if __name__ == '__main__':
    unittest.main()
