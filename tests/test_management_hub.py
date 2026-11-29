import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import management_hub as hub
from management_registry import Context, Registry


class HubCommandsTest(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        hub.register(self.registry)
        self.ctx = Context(io.StringIO(), io.StringIO(), io.StringIO())

    def dispatch(self, *words):
        return self.registry.dispatch(list(words), self.ctx)

    def test_start_resume_pending_only_exposes_public_fields(self):
        raw = {'status': 'pending', 'user_code': 'ABCD-1234',
               'verification_uri': 'https://hub.turnkeylinux.org/connect',
               'expires_in': 600, 'interval': 5, 'device_code': 'secret-device',
               'control_secret': 'secret-control'}
        with patch.object(hub, '_call', return_value=(raw, None)) as call:
            result = self.dispatch('hub', 'connect')
        call.assert_called_once_with(['connect', '--pending'])
        self.assertEqual(('pending', 2), (result.status, result.exit_code))
        self.assertEqual(result.data['code'], 'ABCD-1234')
        self.assertNotIn('secret', str(result))

    def test_connect_does_not_replace_a_linked_server_without_reconnect(self):
        with patch.object(hub, '_call', side_effect=[({'status': 'idle'}, None),
                ({'connection_status': 'linked'}, None)]) as call:
            result = self.dispatch('hub', 'connect')
        self.assertEqual('ok', result.status)
        self.assertEqual(2, call.call_count)
        self.assertIn('already connected', result.message)

    def test_unlinked_connect_starts_new_request(self):
        pending = {'status': 'pending', 'user_code': 'ABCD-1234',
                   'verification_uri': 'https://hub.turnkeylinux.org/connect'}
        with patch.object(hub, '_call', side_effect=[({'status': 'idle'}, None),
                ({'connection_status': 'disconnected'}, None), (pending, None)]) as call:
            self.assertEqual('pending', self.dispatch('hub', 'connect').status)
        self.assertEqual(['connect', '--start', '--resume'], call.call_args.args[0])

    def test_connected_but_provisioning_is_pending(self):
        with patch.object(hub, '_call', return_value=({'connection_status': 'linked', 'setup_pending': True}, None)):
            result = self.dispatch('hub', 'poll')
        self.assertEqual(('pending', 2), (result.status, result.exit_code))
        self.assertTrue(result.data['setup_pending'])

    def test_pending_rejects_foreign_origin_and_missing_code(self):
        for raw in ({'status': 'pending', 'user_code': 'ABCD-1234', 'verification_uri': 'https://evil.test/connect'},
                    {'status': 'pending', 'verification_uri': 'https://hub.turnkeylinux.org/connect'}):
            with self.subTest(raw=raw), patch.object(hub, '_call', return_value=(raw, None)):
                self.assertEqual('error', self.dispatch('hub', 'pending').status)

    def test_reconnect_requires_confirmation(self):
        with patch.object(hub, '_call') as call:
            self.assertEqual('error', self.dispatch('hub', 'reconnect').status)
            call.assert_not_called()
            call.return_value = ({'user_code': 'ABCD-1234', 'verification_uri': 'https://hub.turnkeylinux.org/connect'}, None)
            self.assertEqual('pending', self.dispatch('hub', 'reconnect', '--yes').status)
            call.assert_called_once_with(['connect', '--start'])

    def test_poll_checks_current_request_without_reading_stdin(self):
        self.ctx.stdin = Mock()
        with patch.object(hub, '_call', return_value=({'status': 'pending'}, None)) as call:
            result = self.dispatch('hub', 'poll')
        call.assert_called_once_with(['connect', '--poll', '--background'])
        self.ctx.stdin.readline.assert_not_called()
        self.assertEqual('', self.ctx.stderr.getvalue())
        self.assertEqual(('pending', 2), (result.status, result.exit_code))
        self.assertIn('then run hub poll.', result.message)

    def test_explicit_stdin_guard_handles_replaced_denied_expired(self):
        for state in ('pending', 'expired', 'denied', 'replaced'):
            self.ctx.stdin = io.StringIO('ABCD-1234\n')
            with self.subTest(state=state), patch.object(hub, '_call', return_value=({'status': state}, None)) as call:
                result = self.dispatch('hub', 'poll', '--code-stdin')
                self.assertEqual('pending' if state == 'pending' else 'error', result.status)
                self.assertNotIn('ABCD-1234', str(call.call_args.args[0]))
                self.assertEqual('ABCD-1234\n', call.call_args.args[1])

    def test_poll_argument_needs_no_stdin_and_conflicts_with_stdin_option(self):
        self.ctx.stdin = io.StringIO('UNUSED\n')
        with patch.object(hub, '_call', return_value=({'status': 'pending'}, None)) as call:
            self.assertEqual('pending', self.dispatch('hub', 'poll', 'ABCD-1234').status)
            self.assertIn('[CODE]', self.dispatch('hub', 'poll', '?').message)
            self.assertIn('--code-stdin', self.dispatch('hub', 'poll', '?').message)
            self.assertEqual('error', self.dispatch('hub', 'poll', 'ABCD-1234', '--code-stdin').status)
        self.assertEqual(0, self.ctx.stdin.tell())
        call.assert_called_once_with(['connect', '--poll', '--background', '--expected-code-stdin'], 'ABCD-1234\n')

    def test_explicit_code_input_leaves_terminal_echo_on(self):
        import os, pty, termios
        master, slave = pty.openpty()
        class Input:
            def isatty(self): return True
            def fileno(self): return slave
            def readline(self, limit):
                self.echo_during_read = termios.tcgetattr(slave)[3] & termios.ECHO
                raise KeyboardInterrupt
        incoming = Input()
        class Output(io.StringIO):
            def write(self, value):
                if value.startswith('Connection code:'):
                    self.echo_at_prompt = termios.tcgetattr(slave)[3] & termios.ECHO
                return super().write(value)
        output = Output()
        context = Context(incoming, io.StringIO(), output)
        original = termios.tcgetattr(slave)
        try:
            with self.assertRaises(KeyboardInterrupt):
                hub._read_code(context)
            self.assertTrue(incoming.echo_during_read)
            self.assertTrue(output.echo_at_prompt)
            self.assertEqual(original, termios.tcgetattr(slave))
        finally:
            os.close(master)
            os.close(slave)

    def test_invalid_poll_input_never_calls_helper(self):
        self.ctx.stdin = io.StringIO('secret-invalid\n')
        with patch.object(hub, '_call') as call:
            result = self.dispatch('hub', 'poll', '--code-stdin')
        call.assert_not_called()
        self.assertEqual(2, result.exit_code)
        self.assertNotIn('secret-invalid', str(result))

    def test_linked_poll_and_use_hub_do_not_echo_secrets(self):
        with patch.object(hub, '_call', return_value=({'connection_status': 'linked', 'control_secret': 'secret'}, None)):
            result = self.dispatch('hub', 'poll')
        self.assertEqual('linked', result.data['state'])
        self.assertNotIn('secret', str(result))
        with patch.object(hub, '_call', return_value=({'status': 'ready', 'mode': 'hub', 'password': 'secret'}, None)):
            self.assertNotIn('secret', str(self.dispatch('hub', 'email', 'use-hub')))

    def test_refresh_and_dns_use_whitelisted_service_snapshot(self):
        raw = {'status': 'ready', 'connection_status': 'linked', 'domain': 'app.example.org',
               'password': 'secret', 'services': {'dns': {'status': 'active', 'password': 'secret'}}}
        with patch.object(hub, '_call', return_value=(raw, None)) as call, \
                patch.object(hub.management_status, '_dns_hostname', return_value='app.tklapp.com'):
            result = self.dispatch('hub', 'status', '--refresh')
            self.assertEqual(result.data['source'], 'refreshed')
            self.assertNotIn('secret', str(result))
            call.assert_called_once_with(['status'])
            self.assertEqual('app.tklapp.com', self.dispatch('hub', 'dns', 'status').data['hostname'])

    def test_status_distinguishes_revoked_expired_and_pending(self):
        for phase, status in [('revoked', 'error'), ('expired', 'error'), ('suspended', 'error'),
                              ('connecting', 'pending'), ('ready', 'ok')]:
            raw = {'status': phase, 'connection_status': 'disconnected', 'message': 'secret'}
            with self.subTest(phase=phase), patch.object(hub, '_call', return_value=(raw, None)):
                result = self.dispatch('hub', 'status')
            self.assertEqual(status, result.status)
            self.assertNotIn('secret', str(result))

    def test_use_hub_reports_pending_disabled_and_invalid_states(self):
        for raw, expected in [({'status': 'pending', 'mode': 'hub'}, 'pending'),
                              ({'status': 'ready', 'mode': 'hub', 'services': {'mail': {'enabled': False}}}, 'unavailable'),
                              ({'status': 'unknown'}, 'error')]:
            with self.subTest(raw=raw), patch.object(hub, '_call', return_value=(raw, None)):
                self.assertEqual(expected, self.dispatch('hub', 'email', 'use-hub').status)

    def test_test_email_validates_and_checks_queue_outcome(self):
        with patch.object(hub, '_call', return_value=({'status': 'queued'}, None)) as call:
            self.assertEqual('error', self.dispatch('hub', 'email', 'test', 'bad').status)
            call.assert_not_called()
            self.assertEqual('ok', self.dispatch('hub', 'email', 'test', 'a@example.org').status)
            call.assert_called_once_with(['test', '--recipient', 'a@example.org'])
        with patch.object(hub, '_call', return_value=({'status': 'pending'}, None)):
            self.assertEqual('error', self.dispatch('hub', 'email', 'test', 'a@example.org').status)

    def test_interrupt_returns_recoverable_error(self):
        with patch.object(hub, '_call', side_effect=KeyboardInterrupt):
            result = self.dispatch('hub', 'connect')
        self.assertEqual(('error', 130), (result.status, result.exit_code))

    def test_pending_command_in_both_entry_modes(self):
        import turnkey
        public = {'status': 'pending', 'user_code': 'ABCD-1234',
                  'verification_uri': 'https://hub.turnkeylinux.org/connect'}
        for interactive in (False, True):
            output = io.StringIO(); error = io.StringIO(); stream = io.StringIO()
            stream.isatty = lambda: interactive
            with self.subTest(interactive=interactive), patch.object(hub, '_call', return_value=(public, None)), \
                    patch.object(turnkey, 'load_extensions'), patch('sys.stdin', stream), \
                    patch('sys.stdout', output), patch('sys.stderr', error), \
                    patch('builtins.input', side_effect=['--json hub pending', 'exit']):
                code = turnkey.main([] if interactive else ['--json', 'hub', 'pending'])
            self.assertEqual(0 if interactive else 2, code)
            self.assertEqual('pending', json.loads(output.getvalue())['status'])

    def test_helper_error_or_bad_output_never_echoes_raw_secrets(self):
        for completed in (SimpleNamespace(returncode=1, stdout='{"status":"error","message":"secret"}'),
                          SimpleNamespace(returncode=0, stdout='secret-invalid-json')):
            with patch.object(hub.subprocess, 'run', return_value=completed):
                raw, error = hub._call(['status'])
            self.assertIsNone(raw)
            self.assertNotIn('secret', str(error))


if __name__ == '__main__':
    unittest.main()
