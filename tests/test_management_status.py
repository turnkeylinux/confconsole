"""Read-only, secret-safe status snapshots for both CLI modes."""
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import management_status as status
import management_registry as registry


class StatusTests(unittest.TestCase):
    def setUp(self):
        root = patch.object(status.os, 'geteuid', return_value=0)
        root.start()
        self.addCleanup(root.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.paths = {
            'CONFIG_DIR': self.root,
            'APPNAME': self.root / 'appname',
            'ALIASES': self.root / 'aliases',
            'FORWARD_DISABLED': self.root / 'forward-disabled',
            'ONBOARDING_STATE': self.root / 'onboarding.json',
            'HUB_DNS_DIR': self.root / 'dns',
        }
        for name, value in self.paths.items():
            patcher = patch.object(status, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.paths['HUB_DNS_DIR'].mkdir()
        self.paths['APPNAME'].write_text('Example App\n')
        self.paths['ALIASES'].write_text('root: ops@example.net\n')
        self.services = self.root / 'services.txt'
        self.services.write_text('Web: https://$ipaddr\nSSH: root@$ipaddr\nApp: $appname\n')
        self.device = 'a' * 32
        self.ip_data = [
            {'ifname': 'lo', 'addr_info': [{'local': '127.0.0.1', 'scope': 'host', 'prefixlen': 8}]},
            {'ifname': 'eth1', 'addr_info': [{'local': '2001:db8::1', 'scope': 'global', 'prefixlen': 64}]},
            {'ifname': 'eth0', 'addr_info': [{'local': '192.0.2.10', 'scope': 'global', 'prefixlen': 24}]},
        ]
        self.hub = {'connection_status': 'linked', 'device_id': self.device,
                    'mode': 'hub', 'status': 'ready', 'mail_preference': 'hub',
                    'control_secret': 'should-never-appear',
                    'services': {'mail': {'enabled': True, 'status': 'active', 'secret': 'password-secret'},
                                 'dns': {'enabled': True, 'status': 'active'},
                                 'backup': {'status': 'active'}}}
        dns = self.paths['HUB_DNS_DIR']
        (dns / 'sub_apikey').write_text('hubdns2.' + self.device + '.' + 'X' * 43)
        (dns / 'fqdn').write_text('sample.tklapp.com\n')
        self.calls = []
        self.routes = {'-4': [], '-6': []}

    def run_command(self, command, **kwargs):
        self.calls.append((command, kwargs))
        if command == ['ip', '-j', 'address', 'show']:
            return subprocess.CompletedProcess(command, 0, json.dumps(self.ip_data), '')
        if command[:2] == ['ip', '-json']:
            route = self.routes[command[2]]
            if isinstance(route, Exception):
                raise route
            return subprocess.CompletedProcess(command, 0, json.dumps(route), '')
        if command == [status.HUB_HELPER, 'status', '--local', '--read-only', '--json']:
            return subprocess.CompletedProcess(command, 0, json.dumps(self.hub), '')
        self.fail('unexpected command: ' + repr(command))

    def snapshot(self, default='eth1'):
        ctx = registry.Context(io.StringIO(), io.StringIO(), io.StringIO())
        (self.root / 'confconsole.conf').write_text('default_nic ' + default + '\npublicip_cmd UNSAFE\n')
        with patch.object(status.subprocess, 'run', side_effect=self.run_command), \
             patch.object(status.socket, 'gethostname', return_value='testhost'), \
             patch.object(status, '_probe', side_effect=[{'state': 'ok', 'output': 'backup ok'},
                     {'state': 'ok', 'output': json.dumps({'schema_version': 1, 'result': 'success', 'daily': {'result': 'success'}})}]):
            return status.status(None, ctx)

    def test_snapshot_is_local_redacted_and_selected(self):
        result = self.snapshot()
        self.assertEqual(result.status, 'ok')
        data = result.data
        self.assertEqual(data['app_name'], 'Example App')
        self.assertEqual(data['hostname'], 'testhost')
        self.assertEqual(data['network']['interface'], 'eth1')
        self.assertEqual(data['network']['ipv6'], [{'address': '2001:db8::1', 'prefix': 64}])
        self.assertIn('IPv6 Web:  https://[2001:db8::1]', data['services']['display'])
        self.assertIn('App: Example App', data['services']['display'])
        self.assertEqual(data['hub']['connection'], 'linked')
        self.assertEqual(data['hub']['dns']['hostname'], 'sample.tklapp.com')
        self.assertEqual(data['hub']['email']['service_status'], 'active')
        self.assertEqual(data['security_contact'], {'state': 'enabled', 'address': 'ops@example.net'})
        output = json.dumps(data)
        for secret in ('should-never-appear', 'password-secret', 'hubdns2.', 'X' * 43):
            self.assertNotIn(secret, output)
        self.assertEqual([call[0][0] for call in self.calls], ['ip', status.HUB_HELPER])
        for _, kwargs in self.calls:
            self.assertEqual(kwargs['timeout'], 5)

    def test_default_missing_falls_back_and_service_credentials_redacted(self):
        self.services.write_text('Web: https://user:pass@$ipaddr/path?token=secret&tab=ok\n')
        result = self.snapshot('eth9')
        self.assertEqual(result.data['network']['interface'], 'eth0')
        text = result.data['services']['display']
        self.assertIn('192.0.2.10', text)
        self.assertNotIn('user:pass', text)
        self.assertNotIn('secret', text)
        self.assertNotIn('tab=ok', text)

    def test_route_selection_and_fallback(self):
        self.ip_data.extend([
            {'ifname': 'docker0', 'addr_info': [{'local': '172.17.0.1', 'scope': 'global', 'prefixlen': 16}]},
            {'ifname': 'br0', 'addr_info': [{'local': '10.0.0.1', 'scope': 'global', 'prefixlen': 24}]},
        ])
        cases = [
            ('missing', {'-4': [{'dev': 'eth0'}]}, 'eth0'),
            ('docker0', {'-4': [{'dev': 'eth0'}]}, 'docker0'),
            ('missing', {'-4': [{'dev': 'br0'}]}, 'br0'),
            ('missing', {'-4': [{'dev': 'docker0', 'metric': 100}, {'dev': 'eth0', 'metric': 10}]}, 'eth0'),
            ('missing', {'-4': [{'dev': 'missing'}]}, 'docker0'),
            ('missing', {'-6': [{'dev': 'eth1'}]}, 'eth1'),
            ('missing', {'-4': [{'dev': 'br0', 'type': 'blackhole'}]}, 'docker0'),
            ('missing', {'-4': FileNotFoundError(), '-6': subprocess.TimeoutExpired('ip', 2)}, 'docker0'),
            ('missing', {'-4': {'bad': 'route'}, '-6': [None, {'dev': []}]}, 'docker0'),
        ]
        for configured, routes, expected in cases:
            with self.subTest(configured=configured, routes=routes):
                self.routes = {'-4': [], '-6': [], **routes}
                self.assertEqual(self.snapshot(configured).data['network']['interface'], expected)

    def test_disabled_security_contact_and_dns_device_mismatch(self):
        self.paths['FORWARD_DISABLED'].touch()
        self.paths['ONBOARDING_STATE'].write_text('{"notification_choice":"ops@example.net"}')
        (self.paths['HUB_DNS_DIR'] / 'sub_apikey').write_text('hubdns2.' + 'b' * 32 + '.' + 'X' * 43)
        data = self.snapshot().data
        self.assertEqual(data['security_contact'], {'state': 'disabled', 'address': 'ops@example.net'})
        self.assertIsNone(data['hub']['dns']['hostname'])

    def test_disconnected_and_unavailable_sources(self):
        self.ip_data = []
        self.hub = {'connection_status': 'disconnected'}
        result = self.snapshot()
        data = result.data
        self.assertEqual(result.status, 'unavailable')
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(data['network']['state'], 'unavailable')
        self.assertEqual(data['services']['state'], 'unavailable')
        self.assertEqual(data['hub']['connection'], 'disconnected')
        with patch.object(status.subprocess, 'run', side_effect=subprocess.TimeoutExpired('helper', 5)):
            self.assertEqual(status._local_hub()['state'], 'unavailable')
            self.assertEqual(status._network_snapshot()['state'], 'unavailable')

    def test_local_hub_rejects_bad_status_without_echo(self):
        for payload in ('not-json', '{"connection_status":"unknown","secret":"sensitive"}'):
            with patch.object(status.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, payload, '')):
                value = status._local_hub()
            self.assertEqual(value['state'], 'unavailable')
            self.assertNotIn('sensitive', json.dumps(value))

    def test_status_in_one_shot_and_console_json(self):
        import turnkey
        for interactive in (False, True):
            out = io.StringIO()
            err = io.StringIO()
            stdin = io.StringIO()
            stdin.isatty = lambda: interactive
            (self.root / 'confconsole.conf').write_text('default_nic eth0\n')
            with self.subTest(interactive=interactive), \
                 patch.object(status.subprocess, 'run', side_effect=self.run_command), \
                 patch.object(status, '_probe', side_effect=[{'state': 'ok'},
                    {'state': 'ok', 'output': json.dumps({'schema_version': 1, 'result': 'success', 'daily': {'result': 'success'}})}]), \
                 patch.object(turnkey, 'load_extensions'), patch('sys.stdout', out), \
                 patch('sys.stderr', err), patch('sys.stdin', stdin), \
                 patch('builtins.input', side_effect=['--json status', 'exit']):
                self.assertEqual(turnkey.main([] if interactive else ['--json', 'status']), 0)
            envelope = json.loads(out.getvalue())
            self.assertEqual(envelope['status'], 'ok')
            self.assertEqual(envelope['data']['app_name'], 'Example App')
            self.assertEqual(envelope['data']['network']['interface'], 'eth0')
            self.assertNotIn('should-never-appear', out.getvalue())

    def test_unavailable_hub_and_required_sources_affect_aggregate(self):
        self.hub = {'connection_status': 'unknown'}
        result = self.snapshot()
        self.assertEqual(result.data['hub']['state'], 'unavailable')
        self.assertEqual((result.status, result.exit_code), ('unavailable', 3))
        self.hub = {'connection_status': 'disconnected'}
        self.services.unlink()
        result = self.snapshot()
        self.assertEqual(result.data['services']['state'], 'unavailable')
        self.assertEqual((result.status, result.exit_code), ('unavailable', 3))

    def test_disconnected_hub_and_unset_contact_are_valid_states(self):
        self.hub = {'connection_status': 'disconnected'}
        self.paths['ALIASES'].unlink()
        result = self.snapshot()
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.data['hub']['connection'], 'disconnected')
        self.assertEqual(result.data['security_contact']['state'], 'unset')

    def test_service_urls_keep_ssh_username_and_hide_all_query_values(self):
        self.services.write_text('SVN: svn+ssh://vcs@$ipaddr/repo\n'
                                 'API: https://$ipaddr/api?access_token=one&API-KEY=two&foo=three#sensitive\n')
        text = self.snapshot('eth0').data['services']['display']
        self.assertIn('svn+ssh://vcs@192.0.2.10/repo', text)
        for secret in ('one', 'two', 'three', 'sensitive'):
            self.assertNotIn(secret, text)

    def test_custom_alias_command_is_never_output(self):
        self.paths['ALIASES'].write_text('root: ops@example.net, |/bin/handler --token topsecret\n')
        result = self.snapshot()
        self.assertEqual(result.data['security_contact']['state'], 'custom')
        text = json.dumps(result.data['security_contact'])
        self.assertIn('ops@example.net', text)
        self.assertNotIn('topsecret', text)
        self.assertNotIn('handler', text)
        self.paths['ALIASES'].write_text('root: |secret@example.net\n')
        contact = self.snapshot().data['security_contact']
        self.assertEqual(contact, {'state': 'custom', 'address': None})
        self.assertNotIn('secret', json.dumps(contact))

    def test_email_and_dns_attention_follow_service_status(self):
        for value in ('revoked', 'unavailable', 'error'):
            self.hub['services']['mail']['status'] = value
            self.hub['services']['dns']['status'] = value
            result = self.snapshot()
            self.assertTrue(result.data['hub']['email']['needs_attention'])
            self.assertTrue(result.data['hub']['dns']['needs_attention'])

    def test_hub_connecting_is_pending_and_malformed_status_not_echoed(self):
        self.hub = {'connection_status': 'disconnected', 'status': 'connecting'}
        result = self.snapshot()
        self.assertEqual((result.status, result.exit_code), ('pending', 2))
        self.assertEqual(result.data['hub']['state'], 'pending')
        self.assertEqual(result.data['hub']['connection'], 'disconnected')
        self.assertEqual(result.data['hub']['phase'], 'connecting')
        for bad in ({'secret': 'hidden'}, 'hidden', [], 3):
            with self.subTest(bad=bad):
                self.hub['status'] = bad
                result = self.snapshot()
                self.assertEqual(result.data['hub']['state'], 'unavailable')
                self.assertEqual((result.status, result.exit_code), ('unavailable', 3))
                self.assertNotIn('hidden', json.dumps(result.data['hub']))

    def test_hub_connecting_is_visible_in_both_cli_modes(self):
        import turnkey
        self.hub = {'connection_status': 'disconnected', 'status': 'connecting'}
        (self.root / 'confconsole.conf').write_text('default_nic eth0\n')
        for interactive, structured in ((False, False), (False, True), (True, True)):
            with self.subTest(interactive=interactive, structured=structured):
                out = io.StringIO()
                stdin = io.StringIO()
                stdin.isatty = lambda: interactive
                with patch.object(status.subprocess, 'run', side_effect=self.run_command), \
                     patch.object(status, '_probe', side_effect=[{'state': 'ok'},
                        {'state': 'ok', 'output': json.dumps({'schema_version': 1, 'result': 'success', 'daily': {'result': 'success'}})}]), \
                     patch.object(turnkey, 'load_extensions'), patch('sys.stdout', out), \
                     patch('sys.stdin', stdin), patch('sys.stderr', io.StringIO()), \
                     patch('builtins.input', side_effect=['--json status', 'exit']):
                    rc = turnkey.main([] if interactive else (['--json', 'status'] if structured else ['status']))
                self.assertEqual(rc, 0 if interactive else 2)
                self.assertIn('connecting', out.getvalue())
                if structured:
                    self.assertEqual(json.loads(out.getvalue())['status'], 'pending')

    def test_failure_and_redaction_both_output_modes(self):
        import turnkey
        self.hub = {'connection_status': 'unknown'}
        self.services.write_text('SVN: svn+ssh://vcs@$ipaddr/repo\nAPI: https://$ipaddr/?api-key=secret\n')
        self.paths['ALIASES'].write_text('root: ops@example.net, |/bin/handler secret\n')
        for structured in (False, True):
            with self.subTest(structured=structured):
                out = io.StringIO()
                with patch.object(status.subprocess, 'run', side_effect=self.run_command), \
                     patch.object(status, '_probe', side_effect=[{'state': 'ok'},
                        {'state': 'ok', 'output': json.dumps({'schema_version': 1, 'result': 'success', 'daily': {'result': 'success'}})}]), \
                     patch.object(turnkey, 'load_extensions'), patch('sys.stdout', out):
                    rc = turnkey.main(['--json', 'status'] if structured else ['status'])
                self.assertEqual(rc, 3)
                self.assertNotIn('secret', out.getvalue())
                self.assertIn('svn+ssh://vcs@', out.getvalue())
                if structured:
                    self.assertEqual(json.loads(out.getvalue())['status'], 'unavailable')

    def test_security_contact_missing_or_invalid(self):
        self.paths['ALIASES'].unlink()
        self.assertEqual(status._security_contact(), {'state': 'unset', 'address': None})
        self.paths['FORWARD_DISABLED'].touch()
        self.paths['ONBOARDING_STATE'].write_text('{invalid')
        self.assertEqual(status._security_contact(), {'state': 'disabled', 'address': None})


if __name__ == '__main__':
    unittest.main()
