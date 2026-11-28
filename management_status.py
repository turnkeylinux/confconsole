"""Read-only server status command."""
import json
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
    probe = data['security_updates']
    if probe['state'] == 'ok':
        try:
            value = json.loads(probe.pop('output'))
            if not isinstance(value, dict) or value.get('schema_version') != 1:
                raise ValueError('invalid security status schema')
            daily = value.get('daily')
            valid = ('success', 'running', 'failed', 'interrupted', 'unknown', 'skipped')
            if (value.get('result') not in valid or not isinstance(daily, dict)
                    or daily.get('result') not in valid):
                raise ValueError('invalid daily security update status')
            probe['data'] = value
            outcomes = (value['result'], daily['result'])
            probe['state'] = ('error' if any(x in ('failed', 'interrupted') for x in outcomes) else
                              'pending' if 'running' in outcomes else
                              'unavailable' if any(x in ('unknown', 'skipped') for x in outcomes) else 'ok')
        except (ValueError, TypeError) as exc:
            probe.update(state='error', message=str(exc))
    states = [data['backup']['state'], probe['state']]
    state = ('error' if 'error' in states else 'unavailable' if 'unavailable' in states
             else 'pending' if 'pending' in states else 'ok')
    exit_code = {'ok': 0, 'pending': 2, 'unavailable': 3, 'error': 1}[state]
    return Result(state, data=data, message='Server status', exit_code=exit_code)


def register(registry):
    registry.register(Command(('status',), 'Show server status', status))
