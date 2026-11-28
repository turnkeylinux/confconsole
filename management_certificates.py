"""Manage the shared TurnKey HTTPS certificate without dialog screens."""
import importlib.util
import re
import shutil
import subprocess
import termios
from pathlib import Path
from urllib.parse import urlsplit
import requests
import yaml
from management_registry import Command, Result
from management_system import _confirm, _yes

DIRECTORY = 'https://acme-v02.api.letsencrypt.org/directory'
PLUGIN = Path(__file__).resolve().parent / 'plugins.d' / 'Lets_Encrypt'
MAX_CREDENTIALS = 65536


def _module(name):
    spec = importlib.util.spec_from_file_location('management_certificate_' + name, PLUGIN / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _terms_url():
    try:
        response = requests.get(DIRECTORY, timeout=(5, 15))
        response.raise_for_status()
        url = response.json()['meta']['termsOfService']
        parsed = urlsplit(url)
        if (not isinstance(url, str) or parsed.scheme != 'https' or not parsed.hostname
                or parsed.username or parsed.password or any(c.isspace() for c in url)):
            raise ValueError
        return url
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        return None


def _terms(args, ctx):
    url = _terms_url()
    if url is None:
        return Result('unavailable', message='Could not retrieve the current ACME terms. Check network and retry.', exit_code=3)
    return Result('ok', data={'terms_url': url}, message='Read the terms before requesting a certificate.')


def _status(args, ctx):
    try:
        raw = _module('certificate_service').status()
        # Expose the certificate state, never stored provider credential files.
        keys = ('available', 'configured_domains', 'domains', 'expires', 'managed',
                'renewal_enabled', 'challenge', 'provider', 'dns_setup_needed', 'staging')
        return Result('ok', data={k: raw.get(k) for k in keys})
    except PermissionError:
        return Result('error', message='Administrator privileges required. Run sudo turnkey certificate status.', exit_code=1)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return Result('error', message='Certificate status could not be read.', exit_code=1)


def _renewal_show(args, ctx):
    try:
        return Result('ok', data={'enabled': _module('certificate_service').renewal_enabled()})
    except OSError:
        return Result('error', message='Certificate renewal status could not be read.', exit_code=1)


def _renewal_args(parser):
    parser.add_argument('state', choices=('enable', 'disable'))
    _yes(parser)


def _renewal_set(args, ctx):
    service = _module('certificate_service')
    if not _confirm(args, ctx, 'Change automatic certificate renewal?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    try:
        service.set_renewal(args.state == 'enable', browser=False)
    except (service.CertificateError, OSError, ValueError):
        return Result('error', message='Certificate renewal could not be changed. Check the certificate and retry.', exit_code=1)
    return Result('ok', message='Certificate renewal updated.')


def _issue_args(parser):
    parser.add_argument('domains', nargs='+', help='One to five domains')
    parser.add_argument('--challenge', choices=('http-01', 'dns-01'), required=True)
    parser.add_argument('--provider', default='', help='Lexicon provider for DNS validation')
    parser.add_argument('--alias', default=None, help='Certificate alias; default preserves the configured alias')
    parser.add_argument('--credentials-stdin', action='store_true', help='Read DNS provider YAML from protected standard input')
    parser.add_argument('--terms-url', required=True, help='Current URL returned by certificate terms')
    parser.add_argument('--accept-terms', action='store_true', help='Accept the supplied current terms')
    parser.add_argument('--install-dns-tools', action='store_true', help='Allow installing missing DNS validation tools')
    _yes(parser)


def _read_credentials(ctx):
    if not ctx.stdin.isatty():
        value = ctx.stdin.read(MAX_CREDENTIALS + 1)
    else:
        fd = ctx.stdin.fileno()
        original = termios.tcgetattr(fd)
        hidden = original[:]
        hidden[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSANOW, hidden)
        try:
            print('DNS provider credentials (single-line JSON or YAML): ', end='', file=ctx.stderr, flush=True)
            value = ctx.stdin.readline(MAX_CREDENTIALS + 1)
        finally:
            termios.tcsetattr(fd, termios.TCSANOW, original)
            print(file=ctx.stderr)
    if len(value) > MAX_CREDENTIALS or not value.strip() or '\x00' in value:
        raise ValueError
    # JSON is also YAML; a one-line JSON mapping works from the console.
    loaded = yaml.safe_load(value)
    node = yaml.compose(value)
    if not isinstance(loaded, dict) or not node or any(not isinstance(k, str) for k in loaded):
        raise ValueError
    keys = [key.value for key, _ in node.value]
    if len(keys) != len(set(keys)) or any(isinstance(v, str) and v.startswith('YOUR_') for v in loaded.values()):
        raise ValueError
    return value if value.endswith('\n') else value + '\n'


def _issue(args, ctx):
    service = _module('certificate_service')
    current_terms = _terms_url()
    if current_terms is None:
        return Result('unavailable', message='Could not retrieve the current ACME terms. Check network and retry.', exit_code=3)
    if not args.accept_terms or args.terms_url != current_terms:
        return Result('error', data={'terms_url': current_terms}, message='Read and accept the current terms returned by certificate terms.', exit_code=2)
    if args.challenge == 'dns-01' and not service.PROVIDER.fullmatch(args.provider):
        return Result('error', message='Choose a valid DNS provider.', exit_code=2)
    if args.challenge == 'http-01' and (args.provider or args.credentials_stdin):
        return Result('error', message='DNS provider settings require dns-01.', exit_code=2)
    try:
        domains = service.validate_domains(args.domains, args.challenge)
    except (service.CertificateError, ValueError, TypeError):
        return Result('error', message='Check the domain names and challenge.', exit_code=2)
    if not service.ready():
        return Result('unavailable', message='Install dehydrated and authbind to request a certificate.', exit_code=3)
    need_lexicon = args.challenge == 'dns-01' and not service.LEXICON.is_file()
    need_dnsutils = args.challenge == 'dns-01' and args.provider == 'auto' and not shutil.which('nslookup')
    if (need_lexicon or need_dnsutils) and not args.install_dns_tools:
        return Result('unavailable', message='DNS validation needs additional tools. Retry with --install-dns-tools to install them.', exit_code=3)
    if not _confirm(args, ctx, 'Replace certificate settings and request a certificate?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    try:
        credentials = _read_credentials(ctx) if args.credentials_stdin else None
    except (OSError, ValueError, termios.error, yaml.YAMLError):
        return Result('error', message='Could not read valid DNS provider credentials securely.', exit_code=2)
    if need_dnsutils:
        dns = _module('dns_01')
        try:
            code, _ = dns.apt_install(['dnsutils'])
        except OSError:
            code = 1
        if code:
            return Result('error', message='Could not install DNS tools.', exit_code=1)
    try:
        if args.alias is None:
            _, names = service.existing_configuration()
            directives = service.directives(names)
            alias = directives[0].partition('>')[2].strip() if directives else ''
        else:
            alias = args.alias
        service.issue({'domains': domains, 'challenge': args.challenge, 'provider': args.provider,
                       'accept_terms': True}, terminal_credentials=credentials, alias=alias,
                      browser=False)
    except (service.CertificateError, OSError, ValueError, subprocess.SubprocessError):
        # Provider content and backend errors may contain credentials.
        return Result('error', message='Certificate setup failed. Check the domain and DNS provider, then retry.', exit_code=1)
    return Result('ok', message='The TurnKey certificate is ready.')


def _providers(args, ctx):
    service = _module('certificate_service')
    if not service.LEXICON.is_file() or not shutil.which('turnkey-lexicon'):
        return Result('unavailable', message='Install DNS validation tools with certificate dns install --yes, then retry.', exit_code=3)
    try:
        from contextlib import redirect_stdout
        with redirect_stdout(ctx.stderr):
            choices, error = _module('dns_01').get_providers()
        if error or not choices:
            raise ValueError
        names = [name for name, _ in choices if isinstance(name, str) and service.PROVIDER.fullmatch(name)]
        if not names:
            raise ValueError
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return Result('error', message='Could not obtain the DNS provider list. Check Lexicon and retry.', exit_code=1)
    return Result('ok', data={'providers': names})


def _provider_arg(parser):
    parser.add_argument('provider', help='Lexicon provider from certificate dns providers')


def _provider_fields(args, ctx):
    service = _module('certificate_service')
    if not service.PROVIDER.fullmatch(args.provider):
        return Result('error', message='Choose a valid DNS provider.', exit_code=2)
    # Only packaged examples are read. The operator configuration under
    # /etc/dehydrated may contain credentials and must never be displayed.
    template = args.provider if args.provider in ('cloudflare', 'route53') else 'example'
    path = service.SHARE / ('lexicon-confconsole-provider_' + template + '.yml')
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return Result('unavailable', message='The DNS provider example is missing or unreadable.', exit_code=3)
    keys = list(dict.fromkeys(re.findall(r'^#([a-z][a-z0-9_]*)\s*:', text, re.M)))
    if not keys:
        return Result('unavailable', message='The DNS provider example contains no fields.', exit_code=3)
    # Derive names only. Example and administrator-provided values are never
    # returned; clients supply their own values via protected standard input.
    required = {
        'cloudflare': {'auth_username', 'auth_token', 'zone_id'},
        'route53': {'auth_access_key', 'auth_access_secret', 'auth_username', 'auth_token', 'zone_id', 'private_zone'},
    }
    if template in required and not required[template].issubset(keys):
        return Result('unavailable', message='The DNS provider example is incomplete.', exit_code=3)
    fields = [{'name': key, 'secret': key in ('auth_token', 'auth_access_secret')} for key in keys]
    data = {'provider': args.provider, 'example': template, 'fields': fields,
            'reference': 'https://dns-lexicon.github.io/dns-lexicon/configuration_reference.html#' + args.provider}
    if template == 'cloudflare':
        data['methods'] = [
            {'name': 'Global API key', 'fields': ['auth_username', 'auth_token']},
            {'name': 'API token', 'fields': ['auth_token'], 'optional': ['zone_id']},
        ]
    elif template == 'route53':
        data['methods'] = [
            {'name': 'Access key', 'fields': ['auth_access_key', 'auth_access_secret'],
             'optional': ['zone_id', 'private_zone']},
            {'name': 'Username and token', 'fields': ['auth_username', 'auth_token'],
             'optional': ['zone_id', 'private_zone']},
            {'name': 'AWS credentials chain', 'fields': [], 'optional': ['zone_id', 'private_zone']},
        ]
    else:
        data['fields'] = []
        data['example_fields'] = [field['name'] for field in fields]
        data['provider_verified'] = False
    return Result('ok', data=data, message=('Consult the provider reference for its actual field names.'
                                            if template == 'example' else
                                            'Supply the chosen method as YAML through protected standard input.'))


def _install_dns(args, ctx):
    service = _module('certificate_service')
    if service.LEXICON.is_file() and shutil.which('turnkey-lexicon'):
        return Result('ok', message='DNS validation tools are already installed.')
    if not _confirm(args, ctx, 'Install DNS validation tools using APT and pip?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    try:
        installed = _module('dns_01').install_lexicon()
    except (OSError, subprocess.SubprocessError):
        installed = False
    if not installed:
        return Result('error', message='Could not install DNS validation tools. Check internet access and disk space.', exit_code=1)
    return Result('ok', message='DNS validation tools installed.')


def _interruptible(handler):
    def run(args, context):
        try:
            return handler(args, context)
        except KeyboardInterrupt:
            return Result('error', message='Operation interrupted. Check its status before retrying.', exit_code=130)
    return run


def register(registry):
    registry.register(Command(('certificate', 'dns', 'fields'), 'Show DNS provider credential fields', _interruptible(_provider_fields), _provider_arg))
    registry.register(Command(('certificate', 'dns', 'providers'), 'List available DNS providers', _interruptible(_providers)))
    registry.register(Command(('certificate', 'dns', 'install'), 'Install DNS validation tools', _interruptible(_install_dns), _yes, requires_root=True))
    registry.register(Command(('certificate', 'terms'), 'Show current certificate terms', _interruptible(_terms)))
    registry.register(Command(('certificate', 'status'), 'Show certificate status', _interruptible(_status)))
    registry.register(Command(('certificate', 'issue'), 'Request a certificate', _interruptible(_issue), _issue_args, requires_root=True))
    registry.register(Command(('certificate', 'renewal', 'show'), 'Show automatic renewal', _interruptible(_renewal_show)))
    registry.register(Command(('certificate', 'renewal', 'set'), 'Change automatic renewal', _interruptible(_renewal_set), _renewal_args, requires_root=True))
