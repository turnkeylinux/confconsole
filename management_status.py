"""Read-only server status command."""
import shutil
import socket
import subprocess
from management_registry import Command, Result


def _probe(command, pending_codes=()):
    if not shutil.which(command[0]):
        return {'state': 'unavailable', 'message': command[0] + ' is not installed'}
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'state': 'error', 'message': str(exc)}
    return {'state': ('ok' if result.returncode == 0 else
                      'pending' if result.returncode in pending_codes else 'error'),
            'exit_code': result.returncode, 'output': result.stdout.strip()}


def status(args, context):
    data = {'hostname': socket.gethostname(),
            'backup': _probe(['/usr/bin/tklbam-status', '--short'], pending_codes=(10, 11)),
            'security_updates': _probe(['/usr/sbin/turnkey-security-updates-status', '--json'])}
    return Result('ok', data=data, message='Server status')


def register(registry):
    registry.register(Command(('status',), 'Show server status', status))
