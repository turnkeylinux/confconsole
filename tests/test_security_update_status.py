"""Security status shows the latest verified successful update."""
from datetime import datetime, timedelta, timezone
import json
import subprocess
import unittest
from unittest.mock import patch

import confconsole


class SecurityUpdateStatusTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.earlier = (self.now - timedelta(hours=1)).isoformat()
        self.later = self.now.isoformat()

    def show(self, daily, **fields):
        fields.update(schema_version=1, daily=daily)
        result = subprocess.CompletedProcess([], 0, json.dumps(fields), '')
        with patch('confconsole.os.path.isfile', return_value=True), \
             patch('confconsole.subprocess.run', return_value=result):
            return confconsole.security_updates_status()

    def expected(self, stamp):
        local = datetime.fromisoformat(stamp).astimezone()
        today = datetime.now().astimezone().date()
        return 'Last successful ' + (local.strftime('today %H:%M') if local.date() == today else local.strftime('%Y-%m-%d %H:%M'))

    def test_later_manual_success_wins_over_successful_daily(self):
        daily = dict(result='success', last_attempt=self.earlier, last_success=self.earlier)
        self.assertEqual(self.show(daily, source='manual', result='success',
                                   last_attempt=self.later, last_success=self.later), self.expected(self.later))

    def test_later_daily_success_wins_over_manual(self):
        daily = dict(result='success', last_attempt=self.later, last_success=self.later)
        self.assertEqual(self.show(daily, source='manual', result='success',
                                   last_attempt=self.earlier, last_success=self.earlier), self.expected(self.later))

    def test_failed_daily_does_not_erase_previous_success(self):
        for outcome in ('failed', 'interrupted', 'running', 'unknown'):
            with self.subTest(outcome=outcome):
                daily = dict(result=outcome, last_attempt=self.later, last_success=self.earlier)
                self.assertEqual(self.show(daily), self.expected(self.earlier))

    def test_failed_manual_does_not_erase_previous_success(self):
        daily = dict(result='unknown', last_attempt=None, last_success=None)
        for outcome in ('failed', 'interrupted', 'running', 'unknown'):
            with self.subTest(outcome=outcome):
                self.assertEqual(self.show(daily, source='manual', result=outcome,
                                           last_attempt=self.later, last_success=self.earlier), self.expected(self.earlier))

    def test_manual_success_after_daily_failure_is_shown(self):
        daily = dict(result='failed', last_attempt=self.earlier, last_success=None)
        self.assertEqual(self.show(daily, source='manual', result='success',
                                   last_attempt=self.later, last_success=self.later), self.expected(self.later))

    def test_overlapping_manual_completion_is_not_lost_to_daily_result(self):
        manual_start = (self.now - timedelta(hours=2)).isoformat()
        for daily_result in ('failed', 'success'):
            with self.subTest(daily_result=daily_result):
                daily = dict(result=daily_result, last_attempt=self.earlier,
                             last_success=self.earlier if daily_result == 'success' else None)
                manual = dict(result='success', last_attempt=manual_start, last_success=self.later)
                self.assertEqual(self.show(daily, source='daily', result=daily_result,
                                           last_attempt=self.earlier, last_success=daily['last_success'],
                                           manual=manual), self.expected(self.later))

    def test_missing_or_invalid_manual_record_is_backward_compatible(self):
        daily = dict(result='success', last_attempt=self.earlier, last_success=self.earlier)
        self.assertEqual(self.show(daily), self.expected(self.earlier))
        for manual in (None, [], {'result': 'success', 'last_attempt': self.later, 'last_success': 'invalid'},
                       {'result': 'unknown', 'last_attempt': self.later, 'last_success': self.later},
                       {'result': 'failed', 'last_attempt': self.later, 'last_success': self.later}):
            with self.subTest(manual=manual):
                self.assertEqual(self.show(daily, manual=manual), self.expected(self.earlier))

    def test_first_run_skip_and_no_success_failures_remain_actionable(self):
        daily = {'result': 'unknown', 'last_attempt': None, 'last_success': None}
        self.assertEqual(self.show(daily, source='setup', result='skipped'), 'Skipped during setup')
        self.assertEqual(self.show(daily, source='manual', result='failed', last_attempt=self.later), 'Manual update failed')
        self.assertEqual(self.show(daily, source='manual', result='running'), 'Update in progress')
        self.assertEqual(self.show({'result': 'failed', 'last_success': None}), 'Daily update failed')

    def test_overdue_and_reboot_indicators(self):
        stamp = (self.now - timedelta(hours=49)).isoformat()
        daily = dict(result='success', last_attempt=stamp, last_success=stamp)
        self.assertTrue(self.show(daily).startswith('Overdue; last successful '))
        self.assertTrue(self.show(daily, reboot_required=True).endswith(', reboot needed'))

    def test_invalid_success_values_are_not_used(self):
        future = (self.now + timedelta(days=1)).isoformat()
        for stamp in ('invalid', future, '2023-01-02T12:00:00', None):
            with self.subTest(stamp=stamp):
                daily = dict(result='success', last_attempt=self.later, last_success=stamp)
                self.assertEqual(self.show(daily), 'Status unavailable')
        self.assertEqual(self.show(dict(result='success', last_attempt=self.later, last_success=self.earlier)),
                         'Status unavailable')

    def test_malformed_candidate_does_not_hide_other_valid_success(self):
        daily = dict(result='success', last_attempt=self.earlier, last_success=self.earlier)
        self.assertEqual(self.show(daily, source='manual', result='success',
                                   last_attempt=self.later, last_success='invalid'), self.expected(self.earlier))

    def test_invalid_or_missing_daily_is_unknown(self):
        for daily in (None, {}, {'result': 'unknown'}, {'result': 'future'}):
            self.assertEqual(self.show(daily), 'Status unavailable')
        with patch('confconsole.os.path.isfile', return_value=False):
            self.assertEqual(confconsole.security_updates_status(), 'Status unavailable')
        with patch('confconsole.os.path.isfile', return_value=True), \
             patch('confconsole.subprocess.run', side_effect=subprocess.TimeoutExpired('helper', 3)):
            self.assertEqual(confconsole.security_updates_status(), 'Status unavailable')

    def test_security_updates_are_separate_and_last(self):
        text = confconsole.hub_service_lines(
            {'connection_status': 'disconnected'}, 'Backups: Ready to set up',
            security_updates='Last successful today 19:22')
        self.assertTrue(text.endswith('  Backups:         Ready to set up\n\n'
                                      'Security updates:  Last successful today 19:22'))


if __name__ == '__main__':
    unittest.main()
