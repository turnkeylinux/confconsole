"""Illustrative WireGuard extension; this file is a test fixture."""
import ipaddress
import re
import subprocess
from pathlib import Path
from management_registry import Command, Result

BACKEND = '/usr/local/bin/wireguard-addclient'

def configure(parser):
    parser.add_argument('name')
    parser.add_argument('--allowed-ips')

def run(args, context):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', args.name):
        return Result('error', message='Invalid client name.', exit_code=2)
    if args.allowed_ips:
        try:
            for item in args.allowed_ips.split(','):
                ipaddress.ip_network(item.strip(), strict=False)
        except ValueError:
            return Result('error', message='Invalid traffic CIDR.', exit_code=2)
    if not Path(BACKEND).is_file():
        return Result('unavailable', message='WireGuard client helper is unavailable.', exit_code=3)
    command = [BACKEND, args.name]
    if args.allowed_ips:
        command.append(args.allowed_ips)
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError:
        return Result('error', message='Could not start WireGuard client helper.', exit_code=1)
    if result.returncode:
        return Result('error', message='WireGuard client creation failed.', exit_code=1)
    # Backend ignores some wg exit codes: do not assert the peer is active.
    return Result('ok', {'client': args.name}, 'Client configuration generated; peer activation is unverified.')

def register(registry):
    registry.register(Command(('vpn', 'client', 'add'), 'Create a WireGuard client', run, configure))
