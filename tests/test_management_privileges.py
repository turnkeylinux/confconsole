from dataclasses import replace
import io
import unittest
from unittest.mock import patch

import management_backup
import management_certificates
import management_hub
import management_installer
import management_network
import management_registry as registry
import management_system
import management_status


class UnreadableInput(io.StringIO):
    def readline(self, *args):
        raise AssertionError('privilege denial must precede input')


class PrivilegeTests(unittest.TestCase):
    def setUp(self):
        self.registry = registry.Registry()
        for module in (management_backup, management_certificates, management_hub,
                       management_installer, management_network, management_system):
            module.register(self.registry)
        self.ctx = registry.Context(UnreadableInput(), io.StringIO(), io.StringIO(), interactive=True)

    def test_system_changes_fail_before_handler_or_input(self):
        paths = [
            ['network', 'proxy', 'set'], ['system', 'shutdown', '--yes'],
            ['network', 'interface', 'dhcp', 'eth0', '--yes'],
            ['updates', 'install', '--yes'], ['backup', 'passphrase', 'set'],
            ['hub', 'poll'], ['hub', 'pending'], ['hub', 'status'], ['hub', 'status', '--refresh'],
            ['hub', 'dns', 'status'], ['backup', 'status'], ['backup', 'list'],
            ['certificate', 'dns', 'install', '--yes'],
            ['system', 'install', '--disk', '/dev/sda', '--scheme', 'guided', '--squashfs', '/image'],
        ]
        with patch.object(registry.os, 'geteuid', return_value=1000):
            for words in paths:
                with self.subTest(words=words):
                    path = next(path for path in self.registry.commands if tuple(words[:len(path)]) == path)
                    original = self.registry.commands[path]
                    def fail_handler(*args):
                        raise AssertionError('privilege denial must precede the handler')
                    self.registry.commands[path] = replace(original, handler=fail_handler)
                    result = self.registry.dispatch(words, self.ctx)
                    self.registry.commands[path] = original
                    self.assertEqual('error', result.status)
                    self.assertNotEqual(0, result.exit_code)
                    self.assertIn('sudo turnkey ', result.message)

    def test_help_read_only_and_extension_commands_remain_public(self):
        self.registry.register(registry.Command(('example',), 'Example',
                                                lambda args, ctx: registry.Result('ok')))
        with patch.object(registry.os, 'geteuid', return_value=1000):
            for words in (['help'], ['system', 'shutdown', '--help'],
                          ['example']):
                with self.subTest(words=words):
                    self.assertEqual('ok', self.registry.dispatch(words, self.ctx).status)

    def test_root_dispatches_handler(self):
        with patch.object(registry.os, 'geteuid', return_value=0), \
             patch.object(management_system.subprocess, 'run') as call:
            call.return_value.returncode = 0
            result = self.registry.dispatch(['system', 'shutdown', '--yes'], self.ctx)
            self.assertEqual('ok', result.status)
            call.assert_called_once()

    def test_unreadable_proxy_gets_actionable_error(self):
        with patch.object(management_system, '_plugin') as plugin:
            plugin.return_value.get_proxy.side_effect = PermissionError()
            result = self.registry.dispatch(['network', 'proxy', 'show'], self.ctx)
        self.assertEqual('error', result.status)
        self.assertIn('sudo turnkey network proxy show', result.message)

    def test_aggregate_status_does_not_probe_protected_helpers(self):
        with patch.object(registry.os, 'geteuid', return_value=1000), \
             patch.object(management_status, '_probe', return_value={'state': 'unavailable'}) as probe:
            result = management_status.status(None, self.ctx)
        for name in ('hub', 'backup'):
            self.assertEqual('unavailable', result.data[name]['state'])
            self.assertIn('sudo turnkey status', result.data[name]['message'])
        self.assertFalse(any('tklbam-status' in str(call) for call in probe.call_args_list))

    def test_certificate_status_requires_root_when_backend_denies_read(self):
        with patch.object(management_certificates, '_module') as module:
            module.return_value.status.side_effect = PermissionError()
            result = self.registry.dispatch(['certificate', 'status'], self.ctx)
        self.assertEqual('error', result.status)
        self.assertIn('sudo turnkey certificate status', result.message)

    def test_certificate_status_remains_available_when_backend_is_readable(self):
        with patch.object(registry.os, 'geteuid', return_value=1000), \
             patch.object(management_certificates, '_module') as module:
            module.return_value.status.return_value = {'available': True}
            result = self.registry.dispatch(['certificate', 'status'], self.ctx)
        self.assertEqual('ok', result.status)
        self.assertTrue(result.data['available'])

    def test_extensions_can_require_root_conditionally(self):
        def configure(parser):
            parser.add_argument('--write', action='store_true')
        self.registry.register(registry.Command(('conditional',), 'Example',
            lambda args, ctx: registry.Result('ok'), configure,
            requires_root=lambda args: args.write))
        with patch.object(registry.os, 'geteuid', return_value=1000):
            self.assertEqual('ok', self.registry.dispatch(['conditional'], self.ctx).status)
            result = self.registry.dispatch(['conditional', '--write'], self.ctx)
            self.assertEqual('error', result.status)
            self.assertIn('sudo turnkey conditional', result.message)
