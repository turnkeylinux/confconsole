import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import management_installer as installer
from management_registry import Context, Registry


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        installer.register(self.registry)
        self.ctx = Context(io.StringIO(), io.StringIO(), io.StringIO())

    def call(self, *args):
        return self.registry.dispatch(['system', 'install', *args], self.ctx)

    def test_installer_path_matches_published_package(self):
        # tkl-installer 0.1.3 publishes this path; see the package service unit.
        self.assertEqual(installer.INSTALLER, Path('/usr/bin/tkl-installer'))

    def test_installed_system_and_missing_backend_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            cmdline = Path(directory) / 'cmdline'
            cmdline.write_text('quiet')
            with patch.object(installer, 'CMDLINE', cmdline):
                self.assertEqual(self.call('--disk', '/dev/sda', '--scheme', 'guided', '--squashfs', '/image', '--yes').status, 'unavailable')
                cmdline.write_text('boot=live')
                with patch.object(installer.os, 'access', return_value=False):
                    self.assertEqual(self.call('--disk', '/dev/sda', '--scheme', 'guided', '--squashfs', '/image', '--yes').status, 'unavailable')

    def test_unattended_command_requires_confirmation_and_explicit_wipe(self):
        with tempfile.TemporaryDirectory() as directory:
            cmdline = Path(directory) / 'cmdline'
            cmdline.write_text('boot=live')
            def run(command, **kwargs):
                return subprocess.CompletedProcess(command, 0, stdout='{"unattended": 1}' if '--management-capabilities' in command else '', stderr='')
            with patch.object(installer, 'CMDLINE', cmdline), patch.object(installer.os, 'access', return_value=True), patch.object(installer.subprocess, 'run', side_effect=run) as run_mock:
                args = ['--disk', '/dev/sda', '--scheme', 'guided', '--squashfs', '/image']
                self.assertEqual(self.call(*args).exit_code, 2)
                self.assertEqual(len(run_mock.call_args_list), 1)  # read-only capability check
                result = self.call(*args, '--yes')
                self.assertEqual(result.status, 'ok')
                command = run_mock.call_args.args[0]
                self.assertEqual(command[:2], ['/usr/bin/tkl-installer', '--unattended'])
                self.assertIn('--squashfs', command)
                self.assertNotIn('--force-wipe', command)
                self.assertNotIn('--yes', command)
                self.assertEqual(self.call(*args, '--force-wipe', '--yes').status, 'ok')
                self.assertIn('--force-wipe', run_mock.call_args.args[0])

    def test_dry_run_needs_no_confirmation_even_with_force_wipe(self):
        with tempfile.TemporaryDirectory() as directory:
            cmdline = Path(directory) / 'cmdline'
            cmdline.write_text('boot=live')
            def run(command, **kwargs):
                return subprocess.CompletedProcess(command, 0, stdout='{"unattended": 1}', stderr='')
            with patch.object(installer, 'CMDLINE', cmdline), patch.object(installer.os, 'access', return_value=True), patch.object(installer.subprocess, 'run', side_effect=run) as runner:
                result = self.call('--disk', '/dev/sda', '--scheme', 'guided', '--squashfs', '/image', '--force-wipe', '--dry-run')
            self.assertEqual(result.status, 'ok')
            self.assertIn('--dry-run', runner.call_args.args[0])
            self.assertIn('--force-wipe', runner.call_args.args[0])
            self.assertNotIn('erased', self.ctx.stderr.getvalue())
            self.assertNotIn('Continue?', self.ctx.stderr.getvalue())

    def test_interactive_wipe_confirmation_mentions_erasure(self):
        with tempfile.TemporaryDirectory() as directory:
            cmdline = Path(directory) / 'cmdline'
            cmdline.write_text('boot=live')
            self.ctx.interactive = True
            self.ctx.stdin = io.StringIO('no\n')
            def run(command, **kwargs):
                return subprocess.CompletedProcess(command, 0, stdout='{"unattended": 1}', stderr='')
            with patch.object(installer, 'CMDLINE', cmdline), patch.object(installer.os, 'access', return_value=True), patch.object(installer.subprocess, 'run', side_effect=run) as runner:
                result = self.call('--disk', '/dev/sda', '--scheme', 'guided', '--squashfs', '/image', '--force-wipe')
            self.assertEqual(result.exit_code, 2)
            self.assertIn('Force-wipe is enabled', self.ctx.stderr.getvalue())
            self.assertEqual(runner.call_count, 1)

    def test_old_or_malformed_installer_cannot_install(self):
        with tempfile.TemporaryDirectory() as directory:
            cmdline = Path(directory) / 'cmdline'
            cmdline.write_text('boot=live')
            for rc, output in ((2, ''), (0, '{}'), (0, '{bad'), (0, '{"unattended": true}'), (0, '{"unattended": 0}')):
                with self.subTest(output=output), patch.object(installer, 'CMDLINE', cmdline), patch.object(installer.os, 'access', return_value=True), patch.object(installer.subprocess, 'run', return_value=subprocess.CompletedProcess([], rc, stdout=output, stderr='')) as run:
                    result = self.call('--disk', '/dev/sda', '--scheme', 'guided', '--squashfs', '/image', '--yes')
                    self.assertEqual(result.status, 'unavailable')
                    self.assertEqual(run.call_count, 1)
                    self.assertEqual(run.call_args.args[0], ['/usr/bin/tkl-installer', '--management-capabilities'])

    def test_squashfs_required_before_probe(self):
        with patch.object(installer.subprocess, 'run') as run:
            self.assertEqual(self.call('--disk', '/dev/sda', '--scheme', 'guided', '--yes').exit_code, 2)
            run.assert_not_called()

    def test_manual_options_and_backend_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            cmdline = Path(directory) / 'cmdline'
            cmdline.write_text('boot=live')
            def run(command, **kwargs):
                return subprocess.CompletedProcess(command, 0 if '--management-capabilities' in command else 5,
                                                   stdout='{"unattended": 1}', stderr='')
            with patch.object(installer, 'CMDLINE', cmdline), patch.object(installer.os, 'access', return_value=True), patch.object(installer.subprocess, 'run', side_effect=run) as run_mock:
                result = self.call('--disk', '/dev/nvme0n1', '--scheme', 'manual', '--squashfs', '/image', '--manual-lvm', '--manual-lv-root-mb', '2048', '--yes')
                self.assertEqual(result.exit_code, 1)
                self.assertIn('--manual-lv-root-mb', run_mock.call_args.args[0])
                self.assertEqual(self.call('--disk', '../bad', '--scheme', 'guided', '--squashfs', '/image', '--yes').exit_code, 2)


if __name__ == '__main__':
    unittest.main()
