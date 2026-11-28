"""Minimal metadata-driven static backend command; fixture only."""
import subprocess
from pathlib import Path
from management_registry import Command, Result

BACKEND = '/usr/local/bin/wireguard-addclient'
# The shared generic handler below is still needed by the Python registry.
COMMANDS = [
    (('vpn', 'helper', 'usage'), 'Show the WireGuard helper usage', ('--help',)),
]


def register(registry):
    for path, description, arguments in COMMANDS:
        def handler(args, context, arguments=arguments):
            if not Path(BACKEND).is_file():
                return Result('unavailable', message='WireGuard helper unavailable.', exit_code=3)
            try:
                result = subprocess.run([BACKEND, *arguments], capture_output=True,
                                        text=True, check=False)
            except OSError:
                return Result('error', message='Could not start WireGuard helper.', exit_code=1)
            if result.returncode:
                return Result('error', message='WireGuard helper failed.', exit_code=1)
            return Result('ok', {'usage': result.stdout.strip()})
        registry.register(Command(path, description, handler))
