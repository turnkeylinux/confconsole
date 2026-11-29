"""System management commands backed by existing system tools."""
from argparse import ArgumentTypeError
import json
from pathlib import Path
import os
import stat
import tempfile
import termios
import subprocess
import importlib.util
import re
from urllib.parse import urlsplit, urlunsplit
from management_registry import Command, Result
import management_status

LOCALE_FILE = Path('/etc/default/locale')
LOCALE_GEN = Path('/etc/locale.gen')
LOCALE_SUPPORTED = Path('/usr/share/i18n/SUPPORTED')
KEYBOARD_FILE = Path('/etc/default/keyboard')
TIMEZONE_FILE = Path('/etc/timezone')
LOCALTIME_FILE = Path('/etc/localtime')
ZONEINFO = Path('/usr/share/zoneinfo')
HOSTNAME_FILE = Path('/etc/hostname')
HOSTS_FILE = Path('/etc/hosts')
POSTFIX_FILE = Path('/etc/postfix/main.cf')
INTERFACES_FILE = Path('/etc/network/interfaces')
SECURITY_CONTACT_HELPER = '/usr/lib/inithooks/bin/secalerts.sh'
APT_TOKENS = re.compile(
    r'(?P<comment>/\*.*?\*/|//[^\n]*|\#[^\n]*)'
    r'|(?P<proxy>\bAcquire::http::Proxy\s+"(?P<value>(?:\\.|[^"\\])*)"\s*;)'
    r'|(?P<string>"(?:\\.|[^"\\])*")', re.IGNORECASE | re.DOTALL)


def _proxy_matches(text):
    return [match.group('value') for match in APT_TOKENS.finditer(text)
            if match.lastgroup == 'proxy']



def _yes(p):
    p.add_argument('--yes', action='store_true', help='Confirm the operation')


def _confirm(args, context, message):
    if args.yes or context.confirmed:
        return True
    if not context.interactive:
        return False
    print(message + ' [y/N] ', end='', file=context.stderr, flush=True)
    return context.stdin.readline().strip().lower() in ('y', 'yes')


def _run(command, message):
    def run(args, context):
        if not _confirm(args, context, message):
            return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
        try:
            result = subprocess.run(command, stdout=context.stderr, stderr=context.stderr, check=False)
        except FileNotFoundError:
            return Result('unavailable', message=command[0] + ' is not installed.', exit_code=3)
        return (Result('ok', message='Operation completed.') if result.returncode == 0
                else Result('error', message=f'Operation failed with exit code {result.returncode}.', exit_code=1))
    return run


def _auto_path():
    return Path.home() / '.bashrc.d/confconsole-auto'


def _auto_show(args, ctx):
    path = _auto_path()
    if not path.is_file():
        return Result('unavailable', message='Confconsole autostart file is missing.', exit_code=3)
    return Result('ok', data={'enabled': (path.stat().st_mode & 0o111) == 0o111})


def _auto_args(parser):
    parser.add_argument('state', choices=['enable', 'disable'])


def _auto_set(args, ctx):
    path = _auto_path()
    if not path.is_file():
        return Result('unavailable', message='Confconsole autostart file is missing.', exit_code=3)
    mode = stat.S_IMODE(path.stat().st_mode)
    new_mode = mode | 0o111 if args.state == 'enable' else mode & ~0o111
    if mode == new_mode:
        return Result('ok', message='Confconsole autostart already configured.')
    os.chmod(path, new_mode)
    return Result('ok', message='Confconsole autostart updated.')



def _plugin(relative):
    target = Path(__file__).resolve().parent / 'plugins.d' / relative
    spec = importlib.util.spec_from_file_location('management_system_plugin', target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _proxy_show(args, ctx):
    try:
        plugin = _plugin('Proxy_Settings/apt.py')
        target = Path(plugin.CONF)
        matches = _proxy_matches(target.read_text()) if target.is_file() else []
        proxy = matches[-1] if matches else plugin.get_proxy()
    except PermissionError:
        return Result('error', message='Administrator privileges required. Run sudo turnkey network proxy show.', exit_code=1)
    except OSError:
        return Result('error', message='Could not read APT proxy configuration.', exit_code=1)
    if not proxy:
        return Result('ok', data={'configured': False})
    try:
        value = urlsplit(proxy)
        if (len(proxy) > 4096 or re.search(r'[\x00-\x20"\\]', proxy)
                or not value.scheme or not value.netloc or not value.hostname
                or value.port == 0):
            raise ValueError()
        host = value.hostname
        if ':' in host:
            host = '[' + host + ']'
        port = ':' + str(value.port) if value.port else ''
        # Never expose URL credentials, query or fragment.
        safe = urlunsplit((value.scheme, host + port, value.path, '', ''))
    except ValueError:
        return Result('error', message='Stored proxy URL is invalid.', exit_code=1)
    return Result('ok', data={'configured': True, 'url': safe})


def _read_proxy(ctx):
    if not ctx.stdin.isatty():
        return ctx.stdin.readline(4097).rstrip('\n')
    try:
        fd = ctx.stdin.fileno()
        original = termios.tcgetattr(fd)
        hidden = original[:]
        hidden[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSANOW, hidden)
    except (AttributeError, OSError, termios.error):
        raise ValueError('Cannot securely read proxy URL from terminal.')
    try:
        print('APT proxy URL: ', end='', file=ctx.stderr, flush=True)
        return ctx.stdin.readline(4097).rstrip('\n')
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, original)
        print(file=ctx.stderr)


def _write_proxy(proxy):
    module = _plugin('Proxy_Settings/apt.py')
    target = Path(module.CONF)
    if target.is_symlink():
        raise OSError('Proxy configuration is a symlink')
    text = target.read_text() if target.exists() else ''
    line = 'Acquire::http::Proxy "' + proxy + '";'
    # APT accepts repeated assignments and uses the last value. Remove every
    # assignment in this file before appending the desired effective value.
    text = APT_TOKENS.sub(lambda match: '' if match.lastgroup == 'proxy' else match.group(), text)
    text += ('\n' if text and not text.endswith('\n') else '') + line + '\n'
    fd, filename = tempfile.mkstemp(prefix='.turnkey-proxy-', dir=target.parent, text=True)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as output:
            fd = -1
            output.write(text)
        os.replace(filename, target)
    finally:
        if fd != -1:
            os.close(fd)
        if os.path.exists(filename):
            os.unlink(filename)


def _parse_proxy_url(proxy):
    parsed = urlsplit(proxy)
    if (not proxy or len(proxy) > 4096 or re.search(r'[\x00-\x20"\\]', proxy)
            or parsed.scheme not in ('http', 'https') or not parsed.hostname
            or parsed.query or parsed.fragment or parsed.port == 0):
        raise ValueError()
    return parsed


def _proxy_set(args, ctx):
    try:
        proxy = args.url if args.url is not None else _read_proxy(ctx)
        parsed = _parse_proxy_url(proxy)
    except ValueError:
        return Result('error', message='Invalid proxy URL or secure input unavailable.', exit_code=2)
    if args.url is not None and '@' in parsed.netloc:
        return Result('error', message='Run network proxy set without a URL to supply proxy credentials through standard input.', exit_code=2)
    try:
        target = Path(_plugin('Proxy_Settings/apt.py').CONF)
        if target.is_file() and not target.is_symlink():
            matches = _proxy_matches(target.read_text())
            if (matches == [proxy] and stat.S_IMODE(target.stat().st_mode) & 0o077 == 0):
                return Result('ok', message='APT proxy already configured.')
        _write_proxy(proxy)
    except OSError:
        return Result('error', message='Could not write APT proxy configuration.', exit_code=1)
    return Result('ok', message='APT proxy updated.')


def _proxy_arg(parser):
    def proxy_url(value):
        try:
            _parse_proxy_url(value)
        except ValueError:
            raise ArgumentTypeError('Enter an HTTP or HTTPS proxy URL.') from None
        return value

    parser.add_argument('url', nargs='?', metavar='URL', type=proxy_url,
                        help='Proxy URL without credentials (omit to read from protected standard input)')


def _proxy_clear(args, ctx):
    plugin = _plugin('Proxy_Settings/apt.py')
    target = Path(plugin.CONF)
    try:
        matches = _proxy_matches(target.read_text()) if target.is_file() else []
        current = matches[-1] if matches else plugin.get_proxy()
        if not current:
            if len(matches) > 1:
                _write_proxy('')
            return Result('ok', message='APT proxy already disabled.')
    except OSError:
        return Result('error', message='Could not read APT proxy configuration.', exit_code=1)
    if not _confirm(args, ctx, 'Disable the APT proxy?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    try:
        _write_proxy('')
    except OSError:
        return Result('error', message='Could not write APT proxy configuration.', exit_code=1)
    return Result('ok', message='APT proxy disabled.')


def _strategy_show(args, ctx):
    code, details = _plugin('System_Settings/Security_updates/Secupdates_adv_conf.py').check_paths()
    return Result('error' if code else 'ok', data=None if code else {'strategy': details[0]},
                  message='; '.join(details) if code else '', exit_code=1 if code else 0)


def _strategy_args(p):
    p.add_argument('strategy', choices=['default', 'alternate'])
    _yes(p)


def _strategy_set(args, ctx):
    module = _plugin('System_Settings/Security_updates/Secupdates_adv_conf.py')
    code, details = module.check_paths()
    if code:
        return Result('error', message='; '.join(details), exit_code=1)
    if details[0] == args.strategy:
        return Result('ok', message='Strategy already selected.')
    if not _confirm(args, ctx, 'Change the automatic security update strategy?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    module.change_link(module.CONF_DEFAULT if args.strategy == 'default' else module.CONF_ALT)
    return Result('ok', message='Security update strategy updated.')


def _locale_show(args, ctx):
    path = LOCALE_FILE
    if not path.is_file():
        return Result('unavailable', message='Locale configuration is unavailable.', exit_code=3)
    return Result('ok', data={'configuration': path.read_text()})


def _locale_key(value):
    return value.lower().replace('-', '').replace('_', '').replace('.', '')


def _locale_set(args, ctx):
    locale = args.locale
    if not re.fullmatch(r'[A-Za-z0-9_.@-]{1,100}', locale):
        return Result('error', message='Invalid locale.', exit_code=2)
    locale_enabled = False
    try:
        builtin_names = {'C': 'C', 'POSIX': 'POSIX', 'C.UTF-8': 'C.UTF-8', 'C.utf8': 'C.UTF-8'}
        builtin = locale in builtin_names
        supported = {} if builtin else dict(line.split(None, 1) for line in
                    LOCALE_SUPPORTED.read_text().splitlines() if line.strip() and not line.startswith('#'))
        if builtin:
            locale = builtin_names[locale]
        elif locale not in supported:
            # locale -a uses e.g. en_GB.utf8 for the table's en_GB.UTF-8.
            aliases = [name for name in supported if name.replace('UTF-8', 'utf8') == locale]
            if len(aliases) != 1:
                return Result('error', message='Locale is not supported.', exit_code=2)
            locale = aliases[0]
        entries = dict(re.findall(r'^(LANG|LANGUAGE|LC_ALL)=["\']?([^"\'\s]+)',
                                  LOCALE_FILE.read_text() if LOCALE_FILE.is_file() else '', re.M))
        gen_text = LOCALE_GEN.read_text() if not builtin and LOCALE_GEN.is_file() else ''
        pattern = re.compile(r'^[ \t]*#?[ \t]*' + re.escape(locale) + r'[ \t]+\S+[ \t]*$', re.M)
        enabled = builtin or bool(re.search(r'^[ \t]*' + re.escape(locale) + r'[ \t]+\S+[ \t]*$', gen_text, re.M))
        locale_enabled = not builtin and enabled
        installed = subprocess.run(['locale', '-a'], capture_output=True, text=True, check=False)
        if installed.returncode:
            return Result('error', message='Could not list installed locales.', exit_code=1)
        generated = _locale_key(locale) in {_locale_key(item) for item in installed.stdout.splitlines()}
        if enabled and generated and all(entries.get(key) == locale for key in ('LANG', 'LANGUAGE', 'LC_ALL')):
            return Result('ok', message='Locale already configured.')
        if not _confirm(args, ctx, 'Change system locale?'):
            return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
        if not enabled:
            line = locale + ' ' + supported[locale]
            gen_text = pattern.sub(lambda _: line, gen_text, count=1) if pattern.search(gen_text) else gen_text.rstrip('\n') + '\n' + line + '\n'
            LOCALE_GEN.write_text(gen_text)
            locale_enabled = True
        if not builtin and (not enabled or not generated):
            process = subprocess.run(['locale-gen', '--keep-existing'], stdout=ctx.stderr, stderr=ctx.stderr, check=False)
            if process.returncode:
                return Result('error', message='Locale generation failed. The locale remains enabled in /etc/locale.gen for retry.', exit_code=1)
        process = subprocess.run(['update-locale', f'LANG={locale}', f'LANGUAGE={locale}', f'LC_ALL={locale}'],
                                 stdout=ctx.stderr, stderr=ctx.stderr, check=False)
        if process.returncode:
            return Result('error', message='Locale configuration failed at update-locale.' +
                          (' The locale remains enabled in /etc/locale.gen for retry.' if locale_enabled else ''), exit_code=1)
    except (OSError, ValueError):
        return Result('error', message='Could not configure locale.' +
                      (' The locale remains enabled in /etc/locale.gen for retry.' if locale_enabled else ''), exit_code=1)
    return Result('ok', message='Locale updated.')


def _locale_args(p):
    p.add_argument('locale')
    _yes(p)


def _timezone_show(args, ctx):
    root = ZONEINFO.resolve()
    try:
        path = LOCALTIME_FILE.resolve(strict=True)
        value = str(path.relative_to(root))
    except (OSError, ValueError):
        try:
            value = TIMEZONE_FILE.read_text().strip()
            path = (root / value).resolve()
            if not value or Path(value).is_absolute() or not path.is_relative_to(root):
                raise ValueError()
            zone = path.read_bytes()
            if not zone.startswith(b'TZif') or zone != LOCALTIME_FILE.read_bytes():
                raise ValueError()
        except (OSError, ValueError):
            return Result('unavailable', message='Time zone is unavailable.', exit_code=3)
    return Result('ok', data={'timezone': value})


def _timezone_set(args, ctx):
    name = args.timezone
    root = ZONEINFO.resolve()
    path = (root / name).resolve()
    if not name or Path(name).is_absolute() or path == root or not path.is_relative_to(root) or not path.is_file():
        return Result('error', message='Invalid time zone.', exit_code=2)
    try:
        with path.open('rb') as zone:
            if zone.read(4) != b'TZif':
                return Result('error', message='Invalid time zone.', exit_code=2)
    except OSError:
        return Result('error', message='Invalid time zone.', exit_code=2)
    if (LOCALTIME_FILE.is_symlink() and LOCALTIME_FILE.resolve() == path
            and TIMEZONE_FILE.is_file() and TIMEZONE_FILE.read_text().strip() == name):
        return Result('ok', message='Time zone already configured.')
    if not _confirm(args, ctx, 'Change system time zone?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    filename = None
    try:
        fd, filename = tempfile.mkstemp(prefix='.turnkey-localtime-', dir=LOCALTIME_FILE.parent)
        os.close(fd)
        os.unlink(filename)
        os.symlink(str(root / name), filename)
        os.replace(filename, LOCALTIME_FILE)
    except OSError:
        return Result('error', message='Could not configure time zone.', exit_code=1)
    finally:
        if filename and os.path.lexists(filename):
            os.unlink(filename)
    try:
        TIMEZONE_FILE.write_text(name + '\n')
    except OSError:
        return Result('error', data={'timezone': name},
                      message='The selected time zone is active. Check permissions on /etc/timezone and retry.', exit_code=1)
    return Result('ok', message='Time zone updated.')


def _timezone_args(p):
    p.add_argument('timezone')
    _yes(p)


def _contact_address(value):
    if not management_status._valid_contact(value) or '.' not in value.rsplit('@', 1)[1]:
        raise ArgumentTypeError('Enter a valid email address.')
    return value


def _contact_args(parser):
    parser.add_argument('address', nargs='?', metavar='ADDRESS', type=_contact_address,
                        help='Security contact email address (default: read from standard input)')
    _yes(parser)


def _contact_show(args, ctx):
    contact = management_status._security_contact()
    if contact['state'] == 'unavailable':
        return Result('unavailable', message='Security contact is unavailable.', exit_code=3)
    return Result('ok', data=contact)


def _managed_root_alias(saved):
    """Read a root alias that the inithooks helper can safely replace."""
    try:
        lines = management_status.ALIASES.read_text().splitlines()
    except FileNotFoundError:
        return ''
    roots = [i for i, line in enumerate(lines) if re.match(r'^\s*root\s*:', line, re.I)]
    if not roots:
        return ''
    i = roots[0]
    if (len(roots) != 1 or not lines[i].startswith('root:') or
            (i + 1 < len(lines) and re.match(r'^[ \t]+[^#\s]', lines[i + 1]))):
        raise ValueError('custom root alias')
    alias = lines[i].partition(':')[2].partition('#')[0].strip()
    if alias not in ('', 'root') and (not management_status._valid_contact(alias) or
            (management_status._valid_contact(saved) and alias.lower() != saved.lower())):
        raise ValueError('custom root alias')
    return alias


def _contact_set(args, ctx):
    try:
        address = args.address
        if address is None:
            if ctx.stdin.isatty():
                print('Security contact email: ', end='', file=ctx.stderr, flush=True)
            line = ctx.stdin.readline(256)
            if len(line) > 255:
                raise ArgumentTypeError('Enter a valid email address.')
            address = _contact_address(line.strip())
    except ArgumentTypeError:
        return Result('error', message='Enter a valid email address as an argument or on standard input.', exit_code=2)
    except (OSError, ValueError):
        return Result('error', message='Could not read the security contact email.', exit_code=1)
    try:
        state = management_status.ONBOARDING_STATE
        try:
            saved = json.loads(state.read_text()).get('notification_choice')
        except FileNotFoundError:
            saved = None
        disabled = management_status.FORWARD_DISABLED.exists()
    except (AttributeError, OSError, ValueError):
        return Result('error', message='Could not read the existing security contact.', exit_code=1)
    try:
        alias = None if disabled else _managed_root_alias(saved)
    except ValueError:
        return Result('unavailable', message='Review the custom root alias in /etc/aliases before changing the security contact.', exit_code=3)
    except OSError:
        return Result('error', message='Could not read the root mail alias.', exit_code=1)
    contact = {'address': address, 'state': 'disabled' if disabled else 'enabled'}
    if saved == address and (disabled or alias == address):
        return Result('ok', data=contact, message='Security contact already configured.')
    if not _confirm(args, ctx, 'Change the security contact?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    try:
        subprocess.run([SECURITY_CONTACT_HELPER, address], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=45, check=True)
    except FileNotFoundError:
        return Result('unavailable', message='Install or update inithooks to set the security contact.', exit_code=3)
    except (OSError, subprocess.SubprocessError):
        return Result('error', message='Security contact setup could not finish. Run system security-contact show to check the saved address.', exit_code=1)
    return Result('ok', data=contact, message='Security contact updated.')


def _mail_show(args, ctx):
    from libinithooks import rootmail
    return Result('ok', data=rootmail.status())


def _mail_set(args, ctx):
    from libinithooks import rootmail
    current = rootmail.status()
    if current['state'] in ('custom', 'missing_contact'):
        return Result('unavailable', message='Use system security-contact set to choose an address or review the custom root alias.', exit_code=3)
    desired = args.state == 'enable'
    if (current['state'] == 'enabled') == desired:
        return Result('ok', message='Mail forwarding already configured.')
    if not _confirm(args, ctx, 'Change system mail forwarding?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    try:
        rootmail.set_forwarding(desired)
    except (OSError, ValueError, subprocess.SubprocessError):
        return Result('error', message='Could not change system mail forwarding. Check the local mail service.', exit_code=1)
    return Result('ok', message='System mail forwarding updated.')


def _mail_args(p):
    p.add_argument('state', choices=['enable', 'disable'])
    _yes(p)


def _keyboard_show(args, ctx):
    path = KEYBOARD_FILE
    if not path.is_file():
        return Result('unavailable', message='Keyboard configuration is unavailable.', exit_code=3)
    return Result('ok', data={'configuration': path.read_text()})


def _keyboard_args(p):
    p.add_argument('layout')
    p.add_argument('--variant', default='')
    p.add_argument('--install-missing', action='store_true', help='Allow installing required keyboard packages')
    _yes(p)


def _keyboard_values():
    path = KEYBOARD_FILE
    if not path.is_file():
        return None
    values = {}
    for line in path.read_text().splitlines():
        match = re.fullmatch(r'(XKBLAYOUT|XKBVARIANT)="([A-Za-z0-9_+,-]*)"', line.strip())
        if match:
            values[match.group(1)] = match.group(2)
    return values


def _valid_keyboard(layout, variant):
    section = ''
    layouts = set()
    variants = set()
    for line in Path('/usr/share/X11/xkb/rules/base.lst').read_text().splitlines():
        if line.startswith('! '):
            section = line[2:].strip()
        elif section == 'layout':
            parts = line.split()
            if parts:
                layouts.add(parts[0])
        elif section == 'variant':
            parts = line.split()
            if len(parts) >= 2 and parts[1].endswith(':'):
                variants.add((parts[1][:-1], parts[0]))
    return layout in layouts and (not variant or (layout, variant) in variants)


def _keyboard_set(args, ctx):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', args.layout) or (args.variant and not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', args.variant)):
        return Result('error', message='Invalid keyboard layout or variant.', exit_code=2)
    values = _keyboard_values()
    if values and values.get('XKBLAYOUT') == args.layout and values.get('XKBVARIANT', '') == args.variant:
        return Result('ok', message='Keyboard already configured.')
    missing = []
    for package in ('console-setup', 'keyboard-configuration'):
        probe = subprocess.run(['dpkg-query', '-W', '-f=${db:Status-Status}', package], capture_output=True, text=True, check=False)
        if probe.returncode or probe.stdout != 'installed':
            missing.append(package)
    if missing:
        if not args.install_missing:
            return Result('unavailable', message='Install required packages: ' + ', '.join(missing) + '; pass --install-missing to install.', exit_code=3)
        if not _confirm(args, ctx, 'Install ' + ', '.join(missing) + '?'):
            return Result('error', message='Installation cancelled or requires --yes.', exit_code=2)
        result = subprocess.run(['apt-get', '-y', 'install', *missing], stdout=ctx.stderr, stderr=ctx.stderr, check=False)
        if result.returncode:
            return Result('error', message='Keyboard package installation failed.', exit_code=1)
    try:
        if not _valid_keyboard(args.layout, args.variant):
            return Result('error', message='Unknown keyboard layout or variant.', exit_code=2)
    except OSError:
        return Result('unavailable', message='Keyboard layout database is unavailable.', exit_code=3)
    if not _confirm(args, ctx, 'Change keyboard configuration?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    keyboard = KEYBOARD_FILE
    try:
        old_config = keyboard.read_text()
        updated = old_config
        for key, value in (('XKBLAYOUT', args.layout), ('XKBVARIANT', args.variant)):
            updated, count = re.subn(r'^' + key + r'=.*$', key + '="' + value + '"', updated, count=1, flags=re.M)
            if not count:
                updated += ('\n' if updated and not updated.endswith('\n') else '') + key + '="' + value + '"\n'
        keyboard.write_text(updated)
    except OSError:
        return Result('error', message='Could not write keyboard configuration.', exit_code=1)
    env = dict(os.environ, DEBIAN_FRONTEND='noninteractive')
    for command in (['dpkg-reconfigure', '-f', 'noninteractive', 'keyboard-configuration'],
                    ['udevadm', 'trigger', '--subsystem-match=input', '--action=change'],
                    ['service', 'keyboard-setup', 'restart']):
        run = subprocess.run(command, env=env, stdout=ctx.stderr, stderr=ctx.stderr, check=False)
        if run.returncode:
            return Result('error', message='Keyboard configuration failed at ' + command[0], exit_code=1)
    values = _keyboard_values()
    if not values or values.get('XKBLAYOUT') != args.layout or values.get('XKBVARIANT', '') != args.variant:
        return Result('error', message='Keyboard tool did not apply the requested layout; inspect /etc/default/keyboard.', exit_code=1)
    return Result('ok', message='Keyboard updated.')


def _hostname_show(args, ctx):
    import socket
    return Result('ok', data={'hostname': socket.gethostname()})


def _hostname_args(p):
    p.add_argument('hostname')
    p.add_argument('--restart-network', action='store_true')
    _yes(p)


def _hostname_set(args, ctx):
    name = args.hostname
    if len(name) > 253 or any(not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', part) for part in name.split('.')):
        return Result('error', message='Invalid hostname.', exit_code=2)
    import socket
    short = name.split('.')[0]
    try:
        old_hostname = HOSTNAME_FILE.read_text()
        old_hosts = HOSTS_FILE.read_text()
        old_postfix = POSTFIX_FILE.read_text() if POSTFIX_FILE.exists() else None
        old_interfaces = INTERFACES_FILE.read_text() if INTERFACES_FILE.exists() else None
    except OSError:
        return Result('error', message='Could not read hostname configuration.', exit_code=1)
    mapping = short if short == name else short + ' ' + name
    hosts, count = re.subn(r'^127\.0\.1\.1(?:[ \t]+.*)?$', '127.0.1.1 ' + mapping, old_hosts, count=1, flags=re.M)
    if not count:
        hosts += ('\n' if hosts and not hosts.endswith('\n') else '') + '127.0.1.1 ' + mapping + '\n'
    postfix = old_postfix
    if postfix is not None:
        postfix, count = re.subn(r'^[ \t]*myhostname[ \t]*=.*$', 'myhostname = ' + name, postfix, count=1, flags=re.M)
        if not count:
            postfix += ('\n' if postfix and not postfix.endswith('\n') else '') + 'myhostname = ' + name + '\n'
    interfaces = (re.sub(r'^([ \t]*)hostname[ \t]+.*$', lambda m: m.group(1) + 'hostname ' + name,
                         old_interfaces, flags=re.M) if old_interfaces is not None else None)
    if (socket.gethostname() == name and old_hostname == short + '\n' and hosts == old_hosts
            and postfix == old_postfix and interfaces == old_interfaces and not args.restart_network):
        return Result('ok', message='Hostname already configured.')
    if not _confirm(args, ctx, 'Change hostname and related configuration?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    try:
        process = subprocess.run(['hostname', name], stdout=ctx.stderr, stderr=ctx.stderr, check=False)
        if process.returncode:
            return Result('error', message='Could not set the runtime hostname.', exit_code=1)
        HOSTNAME_FILE.write_text(short + '\n')
        HOSTS_FILE.write_text(hosts)
        if postfix is not None:
            POSTFIX_FILE.write_text(postfix)
        if interfaces is not None:
            INTERFACES_FILE.write_text(interfaces)
        if args.restart_network:
            for cmd in (['systemctl', 'restart', 'networking'], ['postfix', 'reload']):
                result = subprocess.run(cmd, stdout=ctx.stderr, stderr=ctx.stderr, check=False)
                if result.returncode:
                    return Result('error', message='Hostname files updated, but restart failed at ' + cmd[0], exit_code=1)
    except OSError:
        return Result('error', message='Hostname update failed; configuration may be partially changed.', exit_code=1)
    return Result('ok', message='Hostname updated.')

def register(registry):
    registry.register(Command(('updates', 'install'), 'Install security updates', _run(['/usr/sbin/turnkey-install-security-updates'], 'Install security updates now?'), _yes, requires_root=True))
    registry.register(Command(('system', 'reboot'), 'Reboot this server', _run(['shutdown', '-r', 'now'], 'Reboot this server?'), _yes, requires_root=True))
    registry.register(Command(('system', 'shutdown'), 'Shut down this server', _run(['shutdown', '-h', 'now'], 'Shut down this server?'), _yes, requires_root=True))
    registry.register(Command(('console', 'autostart', 'show'), 'Show Confconsole autostart', _auto_show))
    registry.register(Command(('console', 'autostart', 'set'), 'Set Confconsole autostart', _auto_set, _auto_args))

    registry.register(Command(('network', 'proxy', 'show'), 'Show APT proxy', _proxy_show))
    registry.register(Command(('network', 'proxy', 'set'), 'Set the APT proxy URL', _proxy_set, _proxy_arg, requires_root=True))
    registry.register(Command(('network', 'proxy', 'clear'), 'Disable APT proxy', _proxy_clear, _yes, requires_root=True))
    registry.register(Command(('updates', 'strategy', 'show'), 'Show automatic update strategy', _strategy_show))
    registry.register(Command(('updates', 'strategy', 'set'), 'Set automatic update strategy', _strategy_set, _strategy_args, requires_root=True))
    registry.register(Command(('system', 'locale', 'show'), 'Show system locale', _locale_show))
    registry.register(Command(('system', 'locale', 'set'), 'Set system locale', _locale_set, _locale_args, requires_root=True))
    registry.register(Command(('system', 'timezone', 'show'), 'Show system time zone', _timezone_show))
    registry.register(Command(('system', 'timezone', 'set'), 'Set system time zone', _timezone_set, _timezone_args, requires_root=True))
    registry.register(Command(('system', 'security-contact', 'show'), 'Show the security notification contact', _contact_show, requires_root=True))
    registry.register(Command(('system', 'security-contact', 'set'), 'Set the security notification contact', _contact_set, _contact_args, requires_root=True))
    registry.register(Command(('system', 'mail-forwarding', 'show'), 'Show system mail forwarding', _mail_show))
    registry.register(Command(('system', 'mail-forwarding', 'set'), 'Set system mail forwarding', _mail_set, _mail_args, requires_root=True))
    registry.register(Command(('system', 'keyboard', 'show'), 'Show keyboard configuration', _keyboard_show))
    registry.register(Command(('system', 'keyboard', 'set'), 'Set keyboard layout', _keyboard_set, _keyboard_args, requires_root=True))
    registry.register(Command(('system', 'hostname', 'show'), 'Show current hostname', _hostname_show))
    registry.register(Command(('system', 'hostname', 'set'), 'Set hostname', _hostname_set, _hostname_args, requires_root=True))
