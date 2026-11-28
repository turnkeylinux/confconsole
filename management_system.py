"""System management commands backed by existing system tools."""
from pathlib import Path
import os
import stat
import subprocess
import importlib.util
import re
from urllib.parse import urlsplit, urlunsplit
from management_registry import Command, Result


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
    os.chmod(path, mode | 0o111 if args.state == 'enable' else mode & ~0o111)
    return Result('ok', message='Confconsole autostart updated.')



def _plugin(relative):
    target = Path(__file__).resolve().parent / 'plugins.d' / relative
    spec = importlib.util.spec_from_file_location('management_system_plugin', target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _proxy_show(args, ctx):
    proxy = _plugin('Proxy_Settings/apt.py').get_proxy()
    if not proxy:
        return Result('ok', data={'configured': False})
    try:
        value = urlsplit(proxy)
        host = value.hostname or ''
        if ':' in host:
            host = '[' + host + ']'
        port = ':' + str(value.port) if value.port else ''
        # Never expose URL credentials, query or fragment.
        safe = urlunsplit((value.scheme, host + port, value.path, '', ''))
    except ValueError:
        return Result('error', message='Stored proxy URL is invalid.', exit_code=1)
    return Result('ok', data={'configured': True, 'url': safe})


def _proxy_set(args, ctx):
    proxy = ctx.stdin.readline(4097).rstrip('\n')
    try:
        parsed = urlsplit(proxy)
        if (not proxy or len(proxy) > 4096 or re.search(r'[\x00-\x20"\\]', proxy)
                or parsed.scheme not in ('http', 'https') or not parsed.hostname
                or parsed.query or parsed.fragment or parsed.port == 0):
            raise ValueError()
        parsed.port
    except ValueError:
        return Result('error', message='Invalid proxy URL on standard input.', exit_code=2)
    _plugin('Proxy_Settings/apt.py').set_proxy(proxy)
    return Result('ok', message='APT proxy updated.')


def _proxy_clear(args, ctx):
    if not _confirm(args, ctx, 'Disable the APT proxy?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    _plugin('Proxy_Settings/apt.py').set_proxy('')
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
    path = Path('/etc/default/locale')
    if not path.is_file():
        return Result('unavailable', message='Locale configuration is unavailable.', exit_code=3)
    return Result('ok', data={'configuration': path.read_text()})


def _locale_set(args, ctx):
    locale = args.locale
    if not re.fullmatch(r'[A-Za-z0-9_.@-]{1,100}', locale):
        return Result('error', message='Invalid locale.', exit_code=2)
    if not _confirm(args, ctx, 'Change system locale?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    for command in (['locale-gen', locale], ['update-locale', f'LANG={locale}', f'LANGUAGE={locale}', f'LC_ALL={locale}'],
                    ['dpkg-reconfigure', '-f', 'noninteractive', 'locales']):
        process = subprocess.run(command, stdout=ctx.stderr, stderr=ctx.stderr, check=False)
        if process.returncode:
            return Result('error', message='Locale configuration failed at ' + command[0], exit_code=1)
    return Result('ok', message='Locale updated.')


def _locale_args(p):
    p.add_argument('locale')
    _yes(p)


def _timezone_show(args, ctx):
    try:
        value = Path('/etc/timezone').read_text().strip()
    except FileNotFoundError:
        return Result('unavailable', message='Time zone is unavailable.', exit_code=3)
    return Result('ok', data={'timezone': value})


def _timezone_set(args, ctx):
    name = args.timezone
    root = Path('/usr/share/zoneinfo').resolve()
    path = (root / name).resolve()
    if not name or path == root or not path.is_relative_to(root) or not path.is_file():
        return Result('error', message='Invalid time zone.', exit_code=2)
    if not _confirm(args, ctx, 'Change system time zone?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    Path('/etc/timezone').write_text(name + '\n')
    proc = subprocess.run(['dpkg-reconfigure', '-f', 'noninteractive', 'tzdata'], stdout=ctx.stderr, stderr=ctx.stderr, check=False)
    if proc.returncode:
        return Result('error', message='Time zone configuration failed; check /etc/timezone.', exit_code=1)
    return Result('ok', message='Time zone updated.')


def _timezone_args(p):
    p.add_argument('timezone')
    _yes(p)


def _mail_show(args, ctx):
    from libinithooks import rootmail
    return Result('ok', data=rootmail.status())


def _mail_set(args, ctx):
    from libinithooks import rootmail
    current = rootmail.status()
    if current['state'] in ('custom', 'missing_contact'):
        return Result('unavailable', message='Set a security contact or review the custom root alias before changing forwarding.', exit_code=3)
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
    path = Path('/etc/default/keyboard')
    if not path.is_file():
        return Result('unavailable', message='Keyboard configuration is unavailable.', exit_code=3)
    return Result('ok', data={'configuration': path.read_text()})


def _keyboard_args(p):
    p.add_argument('layout')
    p.add_argument('--variant', default='')
    _yes(p)


def _keyboard_set(args, ctx):
    if not re.fullmatch(r'[A-Za-z0-9_,+-]{1,64}', args.layout) or (args.variant and not re.fullmatch(r'[A-Za-z0-9_,+-]{1,64}', args.variant)):
        return Result('error', message='Invalid keyboard layout or variant.', exit_code=2)
    if not _confirm(args, ctx, 'Change keyboard configuration?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    content = ('keyboard-configuration keyboard-configuration/layoutcode string ' + args.layout + '\n' +
               'keyboard-configuration keyboard-configuration/variantcode string ' + args.variant + '\n')
    run = subprocess.run(['debconf-set-selections'], input=content, text=True, stdout=ctx.stderr, stderr=ctx.stderr, check=False)
    if run.returncode:
        return Result('error', message='Could not select keyboard settings.', exit_code=1)
    env = dict(os.environ, DEBIAN_FRONTEND='noninteractive')
    for command in (['dpkg-reconfigure', '-f', 'noninteractive', 'keyboard-configuration'],
                    ['udevadm', 'trigger', '--subsystem-match=input', '--action=change'],
                    ['service', 'keyboard-setup', 'restart']):
        run = subprocess.run(command, env=env, stdout=ctx.stderr, stderr=ctx.stderr, check=False)
        if run.returncode:
            return Result('error', message='Keyboard configuration failed at ' + command[0], exit_code=1)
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
    if not _confirm(args, ctx, 'Change hostname and related configuration?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    short = name.split('.')[0]
    hosts = Path('/etc/hosts')
    postfix = Path('/etc/postfix/main.cf')
    interfaces = Path('/etc/network/interfaces')
    try:
        hosts_text = hosts.read_text()
        postfix_text = postfix.read_text() if postfix.exists() else None
        interfaces_text = interfaces.read_text() if interfaces.exists() else None
        process = subprocess.run(['hostname', name], stdout=ctx.stderr, stderr=ctx.stderr, check=False)
        if process.returncode:
            return Result('error', message='Could not set the runtime hostname.', exit_code=1)
        Path('/etc/hostname').write_text(short + '\n')
        mapping = short if short == name else short + ' ' + name
        hosts.write_text(re.sub(r'^127\.0\.1\.1 .*', '127.0.1.1 ' + mapping, hosts_text, flags=re.M))
        if postfix_text is not None:
            postfix.write_text(re.sub(r'^myhostname\s*=.*', 'myhostname = ' + name, postfix_text, flags=re.M))
        if interfaces_text is not None:
            interfaces.write_text(re.sub(r'hostname .*', 'hostname ' + name, interfaces_text))
        if args.restart_network:
            for cmd in (['systemctl', 'restart', 'networking'], ['postfix', 'reload']):
                result = subprocess.run(cmd, stdout=ctx.stderr, stderr=ctx.stderr, check=False)
                if result.returncode:
                    return Result('error', message='Hostname files updated, but restart failed at ' + cmd[0], exit_code=1)
    except OSError:
        return Result('error', message='Hostname update failed; configuration may be partially changed.', exit_code=1)
    return Result('ok', message='Hostname updated.')

def register(registry):
    registry.register(Command(('updates', 'install'), 'Install security updates', _run(['/usr/sbin/turnkey-install-security-updates'], 'Install security updates now?'), _yes))
    registry.register(Command(('system', 'reboot'), 'Reboot this server', _run(['shutdown', '-r', 'now'], 'Reboot this server?'), _yes))
    registry.register(Command(('system', 'shutdown'), 'Shut down this server', _run(['shutdown', '-h', 'now'], 'Shut down this server?'), _yes))
    registry.register(Command(('console', 'autostart', 'show'), 'Show Confconsole autostart', _auto_show))
    registry.register(Command(('console', 'autostart', 'set'), 'Set Confconsole autostart', _auto_set, _auto_args))

    registry.register(Command(('network', 'proxy', 'show'), 'Show APT proxy', _proxy_show))
    registry.register(Command(('network', 'proxy', 'set'), 'Read an APT proxy URL from standard input', _proxy_set))
    registry.register(Command(('network', 'proxy', 'clear'), 'Disable APT proxy', _proxy_clear, _yes))
    registry.register(Command(('updates', 'strategy', 'show'), 'Show automatic update strategy', _strategy_show))
    registry.register(Command(('updates', 'strategy', 'set'), 'Set automatic update strategy', _strategy_set, _strategy_args))
    registry.register(Command(('system', 'locale', 'show'), 'Show system locale', _locale_show))
    registry.register(Command(('system', 'locale', 'set'), 'Set system locale', _locale_set, _locale_args))
    registry.register(Command(('system', 'timezone', 'show'), 'Show system time zone', _timezone_show))
    registry.register(Command(('system', 'timezone', 'set'), 'Set system time zone', _timezone_set, _timezone_args))
    registry.register(Command(('system', 'mail-forwarding', 'show'), 'Show system mail forwarding', _mail_show))
    registry.register(Command(('system', 'mail-forwarding', 'set'), 'Set system mail forwarding', _mail_set, _mail_args))
    registry.register(Command(('system', 'keyboard', 'show'), 'Show keyboard configuration', _keyboard_show))
    registry.register(Command(('system', 'keyboard', 'set'), 'Set keyboard layout', _keyboard_set, _keyboard_args))
    registry.register(Command(('system', 'hostname', 'show'), 'Show current hostname', _hostname_show))
    registry.register(Command(('system', 'hostname', 'set'), 'Set hostname', _hostname_set, _hostname_args))
