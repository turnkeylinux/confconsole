"""Backup setup navigation and recovery."""
import subprocess
import json
import io
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import confconsole


class BackupSetupTests(unittest.TestCase):
    def setUp(self):
        self.ui = confconsole.TurnkeyConsole.__new__(confconsole.TurnkeyConsole)
        self.ui.console = Mock()

    def setup_decision(self, issues=(), plan="free", existing=False, status=None):
        decision = {"status": status or ("action_required" if issues else "ready"),
                    "plan": plan, "existing_backup": existing,
                    "issues": [{"code": code, "action_url": url} for code, url in issues]}
        return subprocess.CompletedProcess([], 0, json.dumps(decision), '')

    def link(self, device="a" * 32):
        return patch('confconsole.local_hub_status',
                     return_value={"connection_status": "linked", "device_id": device})

    def test_multiple_hub_steps_recheck_without_upload_or_repeating_completed_steps(self):
        aws = ("aws_required", "/amazon/account/register/?next=backup")
        quota = ("plan_limit", "/billing/")
        self.ui.backup_progress = Mock(side_effect=[
            self.setup_decision([quota, aws]), self.setup_decision([aws]), self.setup_decision(),
        ])
        self.ui.console.yesno.side_effect = ['ok', 'ok']
        self.ui.run_backup = Mock()
        with self.link():
            self.assertEqual('usage', self.ui.backup_setup())
        first, second = [call.args[0] for call in self.ui.console.yesno.call_args_list]
        self.assertIn("one backup is in use", first)
        self.assertIn("Connect an AWS account", first)
        self.assertIn("https://hub.turnkeylinux.org/billing/", first)
        self.assertNotIn("https://hub.turnkeylinux.org/amazon/", first)
        self.assertNotIn("one backup is in use", second)
        self.assertIn("Free plan includes one server backup", second)
        self.assertIn("https://hub.turnkeylinux.org/amazon/account/register/?next=backup", second)
        self.ui.run_backup.assert_not_called()

    def test_disabled_backup_links_to_server_settings_and_back_does_not_retry(self):
        target = '/account/connections/#server-' + 'a' * 32
        self.ui.backup_progress = Mock(return_value=self.setup_decision([("access_required", target)]))
        self.ui.console.yesno.return_value = 'cancel'
        with self.link():
            self.ui.backup_setup()
        self.ui.backup_progress.assert_called_once()
        self.assertIn('https://hub.turnkeylinux.org' + target, self.ui.console.yesno.call_args.args[0])

    def test_advanced_backup_shows_disabled_access_guidance_before_restore_menu(self):
        ui = self.ui
        ui._backup_connect = Mock(return_value=True)
        ui._backup_status = Mock(return_value=(0, 'Backup ID #1'))
        ui.backup_progress = Mock(return_value=self.setup_decision([('access_required', '/s/4')]))
        ui.console.yesno.return_value = 'cancel'
        ui.console.menu.side_effect = [('ok', 'Restore'), ('cancel', '')]
        ui._backup_restore = Mock()
        with self.link():
            self.assertEqual('advanced', ui._adv_backup())
        first_dialog = ui.console.method_calls[0]
        self.assertEqual('yesno', first_dialog[0])
        self.assertIn('https://hub.turnkeylinux.org/s/4', first_dialog.args[0])
        self.assertTrue(first_dialog.args[0].endswith('Afterwards return here and choose Continue.'))
        self.assertEqual('Back', first_dialog.kwargs['cancel_label'])
        ui._backup_restore.assert_called_once_with()
        ui.backup_progress.assert_called_once()

    def test_advanced_backup_continue_checks_again_and_offers_first_backup(self):
        ui = self.ui
        ui._backup_connect = Mock(return_value=True)
        ui._backup_status = Mock(return_value=(11, 'Uninitialized'))
        ui.backup_progress = Mock(side_effect=[
            self.setup_decision([('access_required', '/s/4')]), self.setup_decision(),
        ])
        ui.console.yesno.return_value = 'ok'
        ui.console.menu.return_value = ('cancel', '')
        ui.backup_create = Mock()
        with self.link():
            self.assertEqual('advanced', ui._adv_backup())
        self.assertEqual(2, ui.backup_progress.call_count)
        self.assertEqual('Continue', ui.console.yesno.call_args.kwargs['ok_label'])
        self.assertIn(('Backup', 'Create first backup'), ui.console.menu.call_args.args[2])
        ui.backup_create.assert_not_called()

    def test_paid_setup_explains_coverage_before_requesting_aws(self):
        self.ui.backup_progress = Mock(return_value=self.setup_decision(
            [("aws_required", "/amazon/account/register/?next=backup")], plan="paid"))
        self.ui.console.yesno.return_value = 'cancel'
        with self.link():
            self.ui.backup_setup()
        self.assertIn("Hub plan already includes backups", self.ui.console.yesno.call_args.args[0])

    def test_old_hub_allows_explicit_first_attempt_without_claiming_ready(self):
        self.ui.backup_progress = Mock(return_value=self.setup_decision(status="unavailable"))
        self.ui.console.menu.return_value = ('ok', 'Try backup')
        self.ui._backup_status = Mock(return_value=(11, 'Uninitialized'))
        self.ui.backup_create = Mock(return_value='usage')
        with self.link():
            self.assertEqual('usage', self.ui.backup_setup())
        self.ui.backup_create.assert_called_once_with(first_backup=True)
        self.assertIn("Could not check", self.ui.console.menu.call_args.args[1])
        self.assertTrue(self.ui.console.menu.call_args.kwargs["pad"])

    def test_cancelled_readiness_is_cached_and_ready_success_redraws_both_screens(self):
        self.ui.backup_progress = Mock(side_effect=[KeyboardInterrupt, self.setup_decision()])
        self.ui._backup_status = Mock(return_value=(10, 'Ready for first backup'))
        self.ui.run_backup = Mock(return_value=(0, 'Backup succeeded'))
        state = {"connection_status": "linked", "device_id": "a" * 32}
        self.assertEqual("Set up backups", self.ui.backup_controls(state)[2])
        self.assertEqual("Set up backups", self.ui.backup_controls(state)[2])
        self.ui.backup_progress.assert_called_once()
        self.ui.check_backup_readiness(state["device_id"], retry=True)
        self.assertEqual("Create first backup", self.ui.backup_controls(state)[2])
        with self.link():
            self.assertEqual('usage', self.ui.backup_from_menu())
        self.assertEqual("Create backup", self.ui.backup_controls(state)[2])
        self.assertEqual(2, self.ui.backup_progress.call_count)
        self.ui.console.msgbox.assert_called_once()
        self.assertIn("first backup is complete", self.ui.console.msgbox.call_args.args[1])

    def test_link_change_prevents_using_previous_ready_action(self):
        self.ui.backup_progress = Mock(return_value=self.setup_decision())
        self.ui.check_backup_readiness('a' * 32)
        self.ui.run_backup = Mock()
        with self.link('b' * 32):
            self.ui.backup_from_menu()
        self.ui.run_backup.assert_not_called()
        self.assertEqual('Backup connection changed', self.ui.console.msgbox.call_args.args[0])

    def test_failed_backup_offers_output_in_console(self):
        self.ui.run_backup = Mock(return_value=(1, 'error: sample failure'))
        self.ui.console.yesno.return_value = 'ok'
        self.ui.backup_create()
        self.ui.run_backup.assert_called_once_with()
        self.assertEqual(self.ui.console.yesno.call_args.kwargs['ok_label'], 'View output')
        self.ui.console.scrollbox.assert_called_once_with('Backup output (use arrows to scroll)', 'error: sample failure')

    def test_plan_limit_explains_hub_recovery_and_allows_back(self):
        self.ui.run_backup = Mock(return_value=(12, 'Plan limit details'))
        self.ui.console.yesno.return_value = 'cancel'
        self.ui.backup_create()
        text = self.ui.console.yesno.call_args.args[0]
        self.assertIn("one backup is already in use", text)
        self.assertIn('https://hub.turnkeylinux.org/billing/', text)
        self.assertEqual(self.ui.console.yesno.call_args.kwargs['ok_label'], 'Retry backup')
        self.assertEqual(self.ui.console.yesno.call_args.kwargs['cancel_label'], 'Back')
        self.assertNotIn('extra_label', self.ui.console.yesno.call_args.kwargs)
        self.ui.console.scrollbox.assert_not_called()

    def test_plan_limit_retry_can_complete_backup(self):
        self.ui.run_backup = Mock(side_effect=[(12, 'Plan limit details'), (0, 'Success')])
        self.ui.console.yesno.return_value = 'ok'
        self.assertEqual(self.ui.backup_create(), 'usage')
        self.assertEqual(self.ui.run_backup.call_count, 2)
        self.assertEqual(self.ui.console.msgbox.call_args.args[0], 'Backup complete')

    def test_unstructured_text_does_not_claim_a_plan_limit(self):
        self.ui.run_backup = Mock(return_value=(1, 'Backup plan record limit reached'))
        self.ui.console.yesno.return_value = 'cancel'
        self.assertEqual(self.ui.backup_create(), 'usage')
        self.assertEqual(self.ui.console.yesno.call_args.kwargs['title'], 'Backup could not finish')

    def test_failure_without_output_is_explained(self):
        self.ui.run_backup = Mock(return_value=(1, ''))
        self.ui.backup_create()
        self.assertIn('No output was available', self.ui.console.msgbox.call_args.args[1])

    @patch('confconsole.subprocess.Popen')
    def test_progress_updates_while_command_runs(self, popen):
        process = popen.return_value.__enter__.return_value
        process.returncode = 0
        process.communicate.side_effect = [subprocess.TimeoutExpired('tklbam-init', 1), ('', '')]
        result = self.ui.backup_progress(['tklbam-init'], 'Setting up backups', 'Preparing the backup profile.')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.ui.console.progress.call_count, 2)
        self.assertNotEqual(self.ui.console.progress.call_args_list[0], self.ui.console.progress.call_args_list[1])

    @patch('confconsole.subprocess.Popen')
    def test_interrupt_stops_the_running_command(self, popen):
        process = popen.return_value.__enter__.return_value
        process.communicate.side_effect = [KeyboardInterrupt, ('', '')]
        with self.assertRaises(KeyboardInterrupt):
            self.ui.backup_progress(['tklbam-init'], 'Setting up backups', 'Preparing.')
        process.terminate.assert_called_once_with()

    def test_clear_screen_resets_the_terminal(self):
        output = io.StringIO()
        with patch('confconsole.sys.stdout', output), patch.object(output, 'isatty', return_value=True):
            confconsole.Console.__new__(confconsole.Console).clear_screen()
        self.assertEqual(output.getvalue(), '\x1b[2J\x1b[H')

    def test_backup_output_is_live_and_available_for_review(self):
        with tempfile.TemporaryDirectory() as directory:
            command = Path(directory) / 'tklbam-backup'
            command.write_text('#!/bin/sh\n[ -t 1 ] || exit 90\nprintf "working\\n"\nprintf "error: sample failure\\n" >&2\nexit 42\n')
            command.chmod(0o755)
            output = types.SimpleNamespace(buffer=io.BytesIO())
            with patch.dict(os.environ, {'PATH': directory + os.pathsep + os.environ.get('PATH', '')}), \
                 patch('confconsole.sys.stdout', output):
                status, recorded = self.ui.run_backup()
            self.assertEqual(status, 42)
            self.assertIn('working', output.buffer.getvalue().decode())
            self.assertIn('error: sample failure', output.buffer.getvalue().decode())
            self.assertIn('error: sample failure', recorded)

    @patch('confconsole.os.read', side_effect=KeyboardInterrupt)
    @patch('confconsole.subprocess.Popen')
    def test_interrupt_stops_the_backup(self, popen, _read):
        process = popen.return_value
        process.poll.return_value = None
        with self.assertRaises(KeyboardInterrupt):
            self.ui.run_backup()
        process.terminate.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=5)


class MainScreenTests(unittest.TestCase):
    def setUp(self):
        status = patch('confconsole.security_updates_status', return_value='Checked today')
        status.start()
        self.addCleanup(status.stop)

    def run_screen(self, choice, advanced_enabled=True, backup_state=11, existing_backup=False):
        ui = confconsole.TurnkeyConsole.__new__(confconsole.TurnkeyConsole)
        ui.advanced_enabled = advanced_enabled
        ui.console = Mock()
        ui.console.actionbox.return_value = choice
        ui.console.msgbox.return_value = choice
        ui._get_filtered_ifnames = Mock(return_value=['eth0'])
        ui._get_default_nic = Mock(return_value='eth0')
        ui._get_public_ipaddr = Mock(return_value='192.0.2.1')
        ui.appname = 'Test'
        ui._backup_status = Mock(return_value=(backup_state, 'Backups: Backup ID #4, Updated Wed 2026-12-02 05:53'))
        ui.check_backup_readiness = Mock(return_value={
            "status": "ready" if backup_state == 10 or existing_backup else "action_required",
            "existing_backup": existing_backup, "plan": "free", "issues": [],
        })
        with patch('confconsole.local_hub_status', return_value={'connection_status': 'linked'}), \
             patch('confconsole.notification_recipient', return_value='Security contact: admin@example.net'), \
             patch.object(confconsole.ifutil, 'get_ipv6conf', return_value=(None, None)), \
             patch.object(confconsole.netinfo, 'get_hostname', return_value='test'):
            result = ui.usage()
        return ui, result

    def test_admin_email_precedes_service_and_backup_information(self):
        ui, _ = self.run_screen('ok')
        text = ui.console.actionbox.call_args.args[1]
        self.assertIn('Security contact:  admin@example.net\nEmail delivery:', text)
        self.assertLess(text.index('Security contact:'), text.index('Backups:'))
        self.assertTrue(text.endswith('  Backups:         Setup needs attention\n\n'
                                      'Security updates:  Checked today'))

    def test_uninitialized_backups_offer_setup_first(self):
        ui, result = self.run_screen('ok')
        self.assertEqual(result, 'backup_setup')
        self.assertIn('Backups:         Setup needs attention', ui.console.actionbox.call_args.args[1])
        self.assertEqual(ui.console.actionbox.call_args.args[2:], ('Set up backups', 'Advanced Menu'))

    def test_secondary_action_opens_advanced_menu(self):
        for backup_state in (10, 11):
            with self.subTest(backup_state=backup_state):
                _, result = self.run_screen('cancel', backup_state=backup_state)
                self.assertEqual(result, 'advanced')

    def test_first_backup_action_is_first(self):
        ui, result = self.run_screen('ok', backup_state=10)
        self.assertEqual(result, 'backup_from_menu')
        self.assertIn('Backups:         Ready for first backup', ui.console.actionbox.call_args.args[1])
        self.assertEqual(ui.console.actionbox.call_args.args[2:], ('Create first backup', 'Advanced Menu'))

    def test_completed_backup_shows_details_and_advanced_menu(self):
        ui, result = self.run_screen('ok', backup_state=0, existing_backup=True)
        self.assertEqual(result, 'advanced')
        ui.console.actionbox.assert_not_called()
        text = ui.console.msgbox.call_args.args[1]
        self.assertIn('Backup ID #4', text)
        self.assertIn('Updated Wed 2026-12-02 05:53', text)
        self.assertEqual(ui.console.msgbox.call_args.kwargs['button_label'], 'Advanced Menu')

    def test_failed_update_offers_install_before_advanced_on_standard_screen(self):
        terminal = os.terminal_size((80, 24))
        with patch('confconsole.security_updates_status', return_value='Daily update failed'), \
             patch('confconsole.get_terminal_size', return_value=terminal):
            ui, result = self.run_screen('ok')
        self.assertEqual(result, 'install_security_updates')
        self.assertEqual(ui.console.actionbox.call_args.args[2:],
                         ('Install security updates', 'Advanced Menu'))
        self.assertIn('Security updates:  Daily update failed', ui.console.actionbox.call_args.args[1])

    def test_failed_update_buttons_fit_on_narrow_screen(self):
        terminal = os.terminal_size((50, 24))
        with patch('confconsole.security_updates_status', return_value='Daily update failed'), \
             patch('confconsole.get_terminal_size', return_value=terminal):
            ui, result = self.run_screen('ok')
        self.assertEqual(result, 'install_security_updates')
        self.assertEqual(ui.console.actionbox.call_args.args[2:], ('Install updates', 'Advanced Menu'))

    def test_failed_update_keeps_all_three_actions_on_wide_screen(self):
        terminal = os.terminal_size((100, 30))
        with patch('confconsole.security_updates_status', return_value='Daily update failed'), \
             patch('confconsole.get_terminal_size', return_value=terminal):
            ui, result = self.run_screen('ok')
        self.assertEqual(result, 'install_security_updates')
        self.assertEqual(ui.console.actionbox.call_args.args[2:], ('Install security updates', 'Advanced Menu'))
        self.assertEqual(ui.console.actionbox.call_args.kwargs['extra_label'], 'Set up backups')

    def test_skipped_update_takes_priority_over_backups(self):
        for columns in (80, 100):
            with self.subTest(columns=columns), \
                 patch('confconsole.security_updates_status', return_value='Skipped during setup'), \
                 patch('confconsole.get_terminal_size', return_value=os.terminal_size((columns, 30))):
                ui, result = self.run_screen('ok')
                self.assertEqual(result, 'install_security_updates')
                self.assertEqual(ui.console.actionbox.call_args.args[2], 'Install security updates')
                if columns == 100:
                    self.assertEqual(ui.console.actionbox.call_args.kwargs['extra_label'], 'Set up backups')

    def test_skipped_update_keeps_backup_action_available_on_wide_screen(self):
        with patch('confconsole.security_updates_status', return_value='Skipped during setup'), \
             patch('confconsole.get_terminal_size', return_value=os.terminal_size((100, 30))):
            _, result = self.run_screen('extra')
        self.assertEqual(result, 'backup_setup')

    def test_install_runs_shared_terminal_flow_and_returns_to_usage(self):
        ui = confconsole.TurnkeyConsole.__new__(confconsole.TurnkeyConsole)
        with patch('confconsole.run_security_updates') as run:
            self.assertEqual(ui.install_security_updates(), 'usage')
        run.assert_called_once_with()

    def test_usage_only_secondary_action_quits(self):
        ui, result = self.run_screen('cancel', advanced_enabled=False)
        self.assertEqual(result, 'quit')
        self.assertEqual(ui.console.actionbox.call_args.args[2:], ('Set up backups', 'Quit'))


class BackupSummaryTests(unittest.TestCase):
    def test_current_run_statistics_are_shown_while_output_stays_live(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'backup.log'
            log.write_text('---[ Backup Statistics ]---\nNewFiles 999\n---\n')
            def run():
                with log.open('a') as stream:
                    stream.write('---[ Backup Statistics ]---\nElapsedTime 8.00 (8 seconds)\n'
                                 'NewFiles 3\nChangedFiles 2\nDeletedFiles 1\n'
                                 'TotalDestinationSizeChange 1024 (1 KB)\nErrors 0\n---\n')
                return 0, 'Backup succeeded'
            ui = confconsole.TurnkeyConsole.__new__(confconsole.TurnkeyConsole)
            ui.console = Mock()
            with patch.object(confconsole, 'BACKUP_LOG', str(log)), patch.object(ui, 'run_backup', side_effect=run) as command:
                self.assertEqual(ui.backup_create(), 'usage')
            command.assert_called_once_with()
            message = ui.console.msgbox.call_args.args[1]
            self.assertIn('Duration: 8 seconds', message)
            self.assertIn('Data uploaded: 1 KB', message)
            self.assertIn('New files: 3', message)
            self.assertNotIn('999', message)

    def test_missing_or_replaced_log_does_not_show_old_statistics(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'backup.log'
            log.write_text('---[ Backup Statistics ]---\nNewFiles 999\n---\n')
            with patch.object(confconsole, 'BACKUP_LOG', str(log)):
                position = confconsole.backup_log_position()
                self.assertEqual(confconsole.backup_summary(position), '')
                log.rename(log.with_suffix('.old'))
                log.write_text('---[ Backup Statistics ]---\nNewFiles 1\n---\n')
                self.assertEqual(confconsole.backup_summary(position), '')


if __name__ == '__main__':
    unittest.main()
