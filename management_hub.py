"""Management commands for the existing Hub service helper."""
from argparse import ArgumentTypeError
import json
import re
import subprocess
from management_registry import Command, Result
from management_system import _confirm, _yes
import management_status

HELPER = '/usr/lib/inithooks/bin/turnkey-hub'
_CODE = re.compile(r'[A-Z0-9]{4}-[A-Z0-9]{4}\Z')


def _call(arguments, payload=None):
    try:
        result = subprocess.run([HELPER, *arguments, '--json'], input=payload,
                                capture_output=True, text=True, timeout=5 if "--local" in arguments else 90, check=False)
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            raise ValueError
    except FileNotFoundError:
        return None, Result('unavailable', message='Install or update inithooks to manage the Hub.', exit_code=3)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, Result('error', message='The Hub operation could not finish. Check the connection and retry.', exit_code=1)
    if result.returncode or data.get('status') == 'error':
        # Never echo helper output: failures may include server-supplied data.
        return None, Result('error', message='The Hub operation failed. Check the connection and retry.', exit_code=1)
    return data, None


def _pair_result(raw):
    status = raw.get('status')
    if status == 'replaced':
        return Result('error', data={'state': status}, message='The connection request was replaced. Use hub pending to see the current request.', exit_code=1)
    if status == 'denied':
        return Result('error', data={'state': status}, message='The Hub denied the connection request. Use hub reconnect to start again.', exit_code=1)
    if status == 'expired':
        return Result('error', data={'state': status}, message='The connection request expired or is no longer pending. Use hub status to check the connection.', exit_code=1)
    if status == 'idle':
        return Result('ok', data={'state': 'idle'}, message='No connection request is pending.')
    if raw.get('connection_status') == 'linked':
        pending = raw.get('setup_pending') is True
        return Result('pending' if pending else 'ok', data={'state': 'linked', 'setup_pending': pending},
                      message='Hub connected. Service setup may continue in the background.' if pending else 'Hub connected.',
                      exit_code=2 if pending else 0)
    if status == 'pending':
        data = {'state': 'pending'}
        if 'user_code' in raw or 'verification_uri' in raw:
            from urllib.parse import urlsplit
            code, uri = raw.get('user_code'), raw.get('verification_uri')
            try:
                parsed = urlsplit(uri)
                if not isinstance(code, str) or not _CODE.fullmatch(code) or parsed.scheme != 'https' or parsed.netloc != 'hub.turnkeylinux.org' or parsed.query or parsed.fragment or any(c.isspace() for c in uri):
                    raise ValueError
            except (ValueError, TypeError):
                return Result('error', message='The Hub returned an invalid connection request.', exit_code=1)
            data.update(code=code, verification_uri=uri)
        for field in ('expires_in', 'interval'):
            value = raw.get(field)
            if type(value) is int and 0 <= value <= 3600:
                data[field] = value
        return Result('pending', data=data, message='Approve the request in the Hub, then run hub poll.', exit_code=2)
    return Result('error', message='The Hub returned an invalid connection status.', exit_code=1)


def _start(args, ctx):
    pending, error = _call(['connect', '--pending'])
    if error:
        return error
    if pending.get('status') == 'pending':
        return _pair_result(pending)
    if pending.get('status') != 'idle':
        return Result('error', message='The Hub returned an invalid connection status.', exit_code=1)
    local, error = _call(['status', '--local', '--read-only'])
    if error:
        return error
    if local.get('connection_status') == 'linked':
        return Result('ok', data={'state': 'linked'}, message='Hub is already connected. Use hub reconnect to connect again.')
    if local.get('connection_status') != 'disconnected':
        return Result('error', message='The Hub returned an invalid connection status.', exit_code=1)
    raw, error = _call(['connect', '--start', '--resume'])
    return error or _pair_result(raw)


def _reconnect(args, ctx):
    if not _confirm(args, ctx, 'Start a new Hub connection?'):
        return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    raw, error = _call(['connect', '--start'])
    # start without --resume returns public fields without a status.
    if raw is not None and 'user_code' in raw and 'status' not in raw:
        raw['status'] = 'pending'
    return error or _pair_result(raw)


def _pending(args, ctx):
    raw, error = _call(['connect', '--pending'])
    return error or _pair_result(raw)


def _read_code(ctx):
    terminal = ctx.stdin.isatty()
    if terminal:
        print('Connection code: ', end='', file=ctx.stderr, flush=True)
    try:
        return ctx.stdin.readline(65).strip()
    except KeyboardInterrupt:
        if terminal:
            print(file=ctx.stderr)
        raise


def _poll(args, ctx):
    arguments = ['connect', '--poll', '--background']
    code = args.code
    if args.code_stdin:
        try:
            code = _read_code(ctx)
        except (OSError, ValueError):
            return Result('error', message='Cannot read the connection code.', exit_code=1)
        if not _CODE.fullmatch(code):
            return Result('error', message='Supply a connection code in the form XXXX-XXXX.', exit_code=2)
    if code is None:
        raw, error = _call(arguments)
    else:
        raw, error = _call([*arguments, '--expected-code-stdin'], code + '\n')
    return error or _pair_result(raw)


def _status_snapshot(refresh=False):
    arguments = ['status'] if refresh else ['status', '--local', '--read-only']
    raw, error = _call(arguments)
    if error:
        return error
    connection = raw.get('connection_status')
    phase = raw.get('status')
    phases = ('ready', 'pending', 'linked', 'connecting', 'disconnected', 'error',
              'unavailable', 'revoked', 'suspended', 'expired')
    if connection not in ('linked', 'disconnected') or phase not in phases:
        return Result('error', message='The Hub returned an invalid service status.', exit_code=1)
    services = raw.get('services') if isinstance(raw.get('services'), dict) else {}
    data = {'source': 'refreshed' if refresh else 'local', 'connection': connection, 'phase': phase,
            'setup_pending': raw.get('setup_pending') is True}
    for field, valid in (('mode', ('hub', 'custom', 'none')), ('mail_preference', ('hub', 'manual'))):
        value = raw.get(field)
        data[field] = value if isinstance(value, str) and value in valid else None
    for field in ('domain', 'host'):
        value = raw.get(field)
        if isinstance(value, str) and len(value) <= 253 and re.fullmatch(r'[A-Za-z0-9.-]+', value):
            data[field] = value
    sender = raw.get('sender')
    if isinstance(sender, str) and len(sender) <= 254 and re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', sender):
        data['sender'] = sender
    for name in ('mail', 'dns', 'backup'):
        entry = services.get(name) if isinstance(services.get(name), dict) else {}
        state = entry.get('status')
        allowed = ('active', 'disabled', 'setup_required', 'migration_required', 'pending_verification',
                   'secret_required', 'revoked', 'unavailable', 'error')
        data[name] = {'enabled': entry.get('enabled') if type(entry.get('enabled')) is bool else None,
                      'status': state if isinstance(state, str) and state in allowed else None,
                      'needs_attention': bool(entry.get('error')) or state in ('revoked', 'unavailable', 'error')}
    if connection == 'linked':
        device = raw.get('device_id') or services.get('device_id')
        data['dns']['hostname'] = management_status._dns_hostname(device)
    if phase in ('error', 'revoked', 'suspended', 'expired'):
        return Result('error', data=data, message='Hub service needs attention. Check the Hub and retry.', exit_code=1)
    if phase == 'unavailable':
        return Result('unavailable', data=data, message='Hub service is unavailable.', exit_code=3)
    if phase in ('pending', 'connecting') or data['setup_pending']:
        return Result('pending', data=data, message='Hub setup is pending.', exit_code=2)
    return Result('ok', data=data)


def _status(args, ctx):
    return _status_snapshot(args.refresh)


def _use_hub(args, ctx):
    raw, error = _call(['use-hub'])
    if error:
        return error
    mail = raw.get('services', {}).get('mail', {}) if isinstance(raw.get('services'), dict) else {}
    if isinstance(mail, dict) and mail.get('enabled') is False:
        return Result('unavailable', message='Hub email is disabled. Enable it in Hub settings.', exit_code=3)
    state = raw.get('status')
    if state == 'ready' and raw.get('mode') == 'hub':
        return Result('ok', message='Hub email is configured. Send a test email to check delivery.')
    if state in ('pending', 'linked', 'connecting') or raw.get('setup_pending') is True:
        return Result('pending', message='Hub email setup is pending. Run hub status to check progress.', exit_code=2)
    return Result('error', message='Hub email setup did not finish. Run hub status and retry.', exit_code=1)


def _test(args, ctx):
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', args.recipient) or len(args.recipient) > 254:
        return Result('error', message='Enter a valid recipient email address.', exit_code=2)
    raw, error = _call(['test', '--recipient', args.recipient])
    if error:
        return error
    if raw.get('status') != 'queued':
        return Result('error', message='The test email was not accepted by the local queue.', exit_code=1)
    return Result('ok', message='Test email accepted by the local queue. Check the recipient inbox.')


def _refresh_arg(parser):
    parser.add_argument('--refresh', action='store_true', help='Refresh service state from the Hub')


def _poll_arg(parser):
    def connection_code(value):
        if not _CODE.fullmatch(value):
            raise ArgumentTypeError('Use a connection code in the form XXXX-XXXX.')
        return value

    expected = parser.add_mutually_exclusive_group()
    expected.add_argument('code', nargs='?', metavar='CODE', type=connection_code,
                          help='Check that the current request still has this code')
    expected.add_argument('--code-stdin', action='store_true',
                          help='Read the expected connection code from standard input')


def _recipient_arg(parser):
    parser.add_argument('recipient', help='Test email recipient')


def _dns(args, ctx):
    result = _status_snapshot()
    if result.data is not None:
        result.data = result.data.get('dns')
    return result


def _interruptible(handler):
    def run(args, context):
        try:
            return handler(args, context)
        except KeyboardInterrupt:
            return Result('error', message='Operation interrupted. Check its status before retrying.', exit_code=130)
    return run


def register(registry):
    registry.register(Command(('hub', 'connect'), 'Start or resume a Hub connection', _interruptible(_start), requires_root=True))
    registry.register(Command(('hub', 'reconnect'), 'Start a new Hub connection', _interruptible(_reconnect), _yes, requires_root=True))
    registry.register(Command(('hub', 'pending'), 'Show the pending connection request', _interruptible(_pending), requires_root=True))
    registry.register(Command(('hub', 'poll'), 'Check approval of the current connection request', _interruptible(_poll), _poll_arg, requires_root=True))
    registry.register(Command(('hub', 'status'), 'Show Hub connection and service state', _interruptible(_status), _refresh_arg, requires_root=True))
    registry.register(Command(('hub', 'email', 'use-hub'), 'Select Hub email delivery', _interruptible(_use_hub), requires_root=True))
    registry.register(Command(('hub', 'email', 'test'), 'Send a test email', _interruptible(_test), _recipient_arg, requires_root=True))
    registry.register(Command(('hub', 'dns', 'status'), 'Show Hub DNS status', _interruptible(_dns), requires_root=True))
