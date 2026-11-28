import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import management_certificates as cert
from management_registry import Context, Registry


class CertificateCommandsTest(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        cert.register(self.registry)
        self.ctx = Context(io.StringIO(), io.StringIO(), io.StringIO())
        self.url = 'https://letsencrypt.org/documents/terms.pdf'
        self.service = Mock()
        self.service.CertificateError = type('CertificateError', (Exception,), {})
        self.service.PROVIDER = __import__('re').compile(r'[a-z][a-z0-9_]{0,40}\Z')
        self.service.SHARE = Path(__file__).resolve().parent.parent / "share" / "letsencrypt"
        self.service.LEXICON = Mock()
        self.service.LEXICON.is_file.return_value = True
        self.service.ready.return_value = True
        self.service.validate_domains.side_effect = lambda domains, challenge: domains
        self.service.existing_configuration.return_value = ('', 'old.example > saved-alias\n')
        self.service.directives.return_value = ['old.example > saved-alias']

    def dispatch(self, *words):
        return self.registry.dispatch(list(words), self.ctx)

    def issue(self, *extra):
        return self.dispatch('certificate', 'issue', 'example.org', '--challenge', 'http-01',
                             '--terms-url', self.url, '--accept-terms', '--yes', *extra)

    def test_terms_checked_with_verified_bounded_request(self):
        response = Mock()
        response.json.return_value = {'meta': {'termsOfService': self.url}}
        with patch.object(cert.requests, 'get', return_value=response) as get:
            result = self.dispatch('certificate', 'terms')
        self.assertEqual(self.url, result.data['terms_url'])
        get.assert_called_once_with(cert.DIRECTORY, timeout=(5, 15))
        response.raise_for_status.assert_called_once_with()
        for bad in ('http://example.org/terms', 'https://example.org/bad\npath', None):
            response.json.return_value = {'meta': {'termsOfService': bad}}
            with patch.object(cert.requests, 'get', return_value=response):
                self.assertEqual('unavailable', self.dispatch('certificate', 'terms').status)

    def test_interrupted_request_reports_recoverable_error(self):
        with patch.object(cert, '_terms_url', side_effect=KeyboardInterrupt):
            result = self.dispatch('certificate', 'terms')
        self.assertEqual(('error', 130), (result.status, result.exit_code))

    def test_terms_discovery_in_both_entry_modes(self):
        import json
        import turnkey
        for interactive in (False, True):
            output = io.StringIO(); error = io.StringIO(); stream = io.StringIO()
            stream.isatty = lambda: interactive
            with self.subTest(interactive=interactive), patch.object(cert, '_terms_url', return_value=self.url), \
                    patch.object(turnkey, 'load_extensions'), patch('sys.stdin', stream), \
                    patch('sys.stdout', output), patch('sys.stderr', error), \
                    patch('builtins.input', side_effect=['--json certificate terms', 'exit']):
                code = turnkey.main([] if interactive else ['--json', 'certificate', 'terms'])
            self.assertEqual(0, code)
            self.assertEqual(self.url, json.loads(output.getvalue())['data']['terms_url'])

    def test_http_issue_validates_terms_and_preserves_configured_alias(self):
        with patch.object(cert, '_terms_url', return_value=self.url), patch.object(cert, '_module', return_value=self.service):
            self.assertEqual('ok', self.issue().status)
        self.service.issue.assert_called_once_with(
            {'domains': ['example.org'], 'challenge': 'http-01', 'provider': '', 'accept_terms': True},
            terminal_credentials=None, alias='saved-alias', browser=False)

    def test_wrong_terms_and_no_confirmation_do_not_mutate(self):
        with patch.object(cert, '_terms_url', return_value=self.url), patch.object(cert, '_module', return_value=self.service):
            wrong = self.dispatch('certificate', 'issue', 'example.org', '--challenge', 'http-01',
                                  '--terms-url', 'https://old.test', '--accept-terms', '--yes')
            self.assertEqual('error', wrong.status)
            missing = self.dispatch('certificate', 'issue', 'example.org', '--challenge', 'http-01',
                                    '--terms-url', self.url, '--accept-terms')
            self.assertEqual('error', missing.status)
        self.service.issue.assert_not_called()

    def test_dns_arbitrary_provider_receives_stdin_not_argv_and_no_secret_output(self):
        secret = '{"auth_token": "private-credential"}'
        self.ctx.stdin = io.StringIO(secret)
        with patch.object(cert, '_terms_url', return_value=self.url), patch.object(cert, '_module', return_value=self.service):
            result = self.dispatch('certificate', 'issue', '*.example.org', '--challenge', 'dns-01',
                                   '--provider', 'digitalocean', '--credentials-stdin', '--terms-url', self.url,
                                   '--accept-terms', '--yes')
        self.assertEqual('ok', result.status)
        self.assertEqual(secret + '\n', self.service.issue.call_args.kwargs['terminal_credentials'])
        self.assertFalse(self.service.issue.call_args.kwargs['browser'])
        self.assertNotIn('private-credential', str(result) + self.ctx.stdout.getvalue() + self.ctx.stderr.getvalue())

    def test_missing_dns_tools_requires_explicit_consent(self):
        self.service.LEXICON.is_file.return_value = False
        with patch.object(cert, '_terms_url', return_value=self.url), patch.object(cert, '_module', return_value=self.service):
            args = ['certificate', 'issue', 'example.org', '--challenge', 'dns-01', '--provider', 'cloudflare',
                    '--terms-url', self.url, '--accept-terms', '--yes']
            self.assertEqual('unavailable', self.dispatch(*args).status)
            self.service.issue.assert_not_called()
            self.assertEqual('ok', self.dispatch(*args, '--install-dns-tools').status)
            self.service.issue.assert_called_once()

    def test_invalid_credentials_and_backend_errors_are_redacted(self):
        for value in ('[1, 2]', '', '{invalid', 'token: one\ntoken: two', 'token: YOUR_SECRET'):
            self.ctx.stdin = io.StringIO(value)
            with patch.object(cert, '_terms_url', return_value=self.url), patch.object(cert, '_module', return_value=self.service):
                result = self.dispatch('certificate', 'issue', 'example.org', '--challenge', 'dns-01', '--provider', 'cloudflare',
                                       '--terms-url', self.url, '--accept-terms', '--yes', '--credentials-stdin')
            self.assertEqual('error', result.status)
        self.service.issue.assert_not_called()
        self.service.issue.side_effect = self.service.CertificateError('private-secret')
        with patch.object(cert, '_terms_url', return_value=self.url), patch.object(cert, '_module', return_value=self.service):
            result = self.issue()
        self.assertEqual('error', result.status)
        self.assertNotIn('private-secret', str(result))

    def test_credentials_prompt_disables_echo_before_prompt_and_restores_on_interrupt(self):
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
                if value.startswith("DNS provider credentials"):
                    self.echo_at_prompt = termios.tcgetattr(slave)[3] & termios.ECHO
                return super().write(value)
        output = Output()
        context = Context(incoming, io.StringIO(), output)
        original = termios.tcgetattr(slave)
        try:
            with self.assertRaises(KeyboardInterrupt):
                cert._read_credentials(context)
            self.assertFalse(incoming.echo_during_read)
            self.assertFalse(output.echo_at_prompt)
            self.assertEqual(original, termios.tcgetattr(slave))
        finally:
            os.close(master)
            os.close(slave)

    def test_packaged_cloudflare_and_route53_fields_describe_methods(self):
        cases = {'cloudflare': {'auth_username', 'auth_token', 'zone_id'},
                 'route53': {'auth_access_key', 'auth_access_secret', 'auth_username', 'auth_token', 'zone_id', 'private_zone'}}
        with patch.object(cert, '_module', return_value=self.service):
            for provider, expected in cases.items():
                with self.subTest(provider=provider):
                    result = self.dispatch('certificate', 'dns', 'fields', provider)
                    self.assertEqual('ok', result.status)
                    self.assertEqual(expected, {f['name'] for f in result.data['fields']})
                    self.assertTrue(result.data['methods'])
                    self.assertNotIn('YOUR_', str(result))
                    self.assertTrue(next(f['secret'] for f in result.data['fields'] if f['name'] == 'auth_token'))

    def test_generic_provider_fields_are_labelled_examples_and_do_not_read_stored_credentials(self):
        import tempfile
        from unittest.mock import call
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            share = root / 'share'; share.mkdir()
            (share / 'lexicon-confconsole-provider_example.yml').write_text('#config_key_1: TEMPLATE_SECRET\n#config_key_2: ANOTHER_SECRET\n')
            stored = root / 'etc'; stored.mkdir()
            (stored / 'lexicon_custom.yml').write_text('auth_token: STORED_SECRET\n')
            self.service.SHARE = share
            with patch.object(cert, '_module', return_value=self.service) as load:
                result = self.dispatch('certificate', 'dns', 'fields', 'custom')
            self.assertEqual('ok', result.status)
            self.assertFalse(result.data['provider_verified'])
            self.assertEqual([], result.data['fields'])
            self.assertEqual(['config_key_1', 'config_key_2'], result.data['example_fields'])
            for secret in ('TEMPLATE_SECRET', 'ANOTHER_SECRET', 'STORED_SECRET'):
                self.assertNotIn(secret, str(result))
            load.assert_has_calls([call('certificate_service')])

    def test_missing_or_invalid_provider_and_missing_incomplete_template(self):
        import tempfile
        with patch.object(cert, '_module', return_value=self.service):
            self.assertEqual('error', self.dispatch('certificate', 'dns', 'fields').status)
            self.assertEqual('error', self.dispatch('certificate', 'dns', 'fields', '../secret').status)
            with tempfile.TemporaryDirectory() as directory:
                self.service.SHARE = Path(directory)
                self.assertEqual('unavailable', self.dispatch('certificate', 'dns', 'fields', 'cloudflare').status)
                (self.service.SHARE / 'lexicon-confconsole-provider_cloudflare.yml').write_text('#auth_token: PRIVATE\n')
                self.assertEqual('unavailable', self.dispatch('certificate', 'dns', 'fields', 'cloudflare').status)

    def test_fields_are_discoverable_in_both_entry_modes(self):
        import json
        import turnkey
        for interactive in (False, True):
            output = io.StringIO(); error = io.StringIO(); stream = io.StringIO()
            stream.isatty = lambda: interactive
            with self.subTest(interactive=interactive), patch.object(cert, '_module', return_value=self.service), \
                    patch.object(turnkey, 'load_extensions'), patch('sys.stdin', stream), \
                    patch('sys.stdout', output), patch('sys.stderr', error), \
                    patch('builtins.input', side_effect=['--json certificate dns fields cloudflare', 'exit']):
                code = turnkey.main([] if interactive else ['--json', 'certificate', 'dns', 'fields', 'cloudflare'])
            self.assertEqual(0, code)
            self.assertEqual('cloudflare', json.loads(output.getvalue())['data']['provider'])

    def test_dns_install_requires_confirmation_and_provider_list(self):
        dns = Mock()
        dns.install_lexicon.return_value = True
        dns.get_providers.return_value = ([('auto', 'auto'), ('digitalocean', 'provider')], None)
        self.service.LEXICON.is_file.return_value = False
        def load(name): return self.service if name == 'certificate_service' else dns
        with patch.object(cert, '_module', side_effect=load), patch.object(cert.shutil, 'which', return_value='/usr/bin/turnkey-lexicon'):
            self.assertEqual('unavailable', self.dispatch('certificate', 'dns', 'providers').status)
            self.assertEqual('error', self.dispatch('certificate', 'dns', 'install').status)
            dns.install_lexicon.assert_not_called()
            self.assertEqual('ok', self.dispatch('certificate', 'dns', 'install', '--yes').status)
            self.service.LEXICON.is_file.return_value = True
            self.assertEqual(['auto', 'digitalocean'], self.dispatch('certificate', 'dns', 'providers').data['providers'])

    def test_renewal_uses_terminal_parity_and_confirmation(self):
        with patch.object(cert, '_module', return_value=self.service):
            self.assertEqual('error', self.dispatch('certificate', 'renewal', 'set', 'enable').status)
            self.service.set_renewal.assert_not_called()
            self.assertEqual('ok', self.dispatch('certificate', 'renewal', 'set', 'enable', '--yes').status)
        self.service.set_renewal.assert_called_once_with(True, browser=False)


if __name__ == '__main__':
    unittest.main()
