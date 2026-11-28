"""Illustrative MySQL remote SSL extension; this file is a test fixture."""
import os
import subprocess
from pathlib import Path
from management_registry import Command, Result

BACKEND = '/usr/local/bin/turnkey-mysql-ssl'
CONFIG = '/etc/mysql/mariadb.conf.d/50-server.cnf'

def configure(parser):
    parser.add_argument('action', choices=['status', 'enable', 'disable'])

def run(args, context):
    if not Path(BACKEND).is_file() or not os.access(CONFIG, os.R_OK):
        return Result('unavailable', message='MySQL SSL helper or readable configuration unavailable.', exit_code=3)
    if args.action != 'status' and not (args.yes or context.confirmed):
        return Result('error', message='Explicit confirmation required.', exit_code=2)
    try:
        result = subprocess.run([BACKEND, args.action], capture_output=True, text=True, check=False)
    except OSError:
        return Result('error', message='Could not start MySQL SSL helper.', exit_code=1)
    if args.action == 'status' and result.returncode in (0, 10):
        expected = 'True' if result.returncode == 0 else 'False'
        if result.stdout.strip() != expected:
            return Result('error', message='Unexpected MySQL SSL status.', exit_code=1)
        return Result('ok', {'enabled': result.returncode == 0})
    if result.returncode:
        return Result('error', message='MySQL SSL operation failed.', exit_code=1)
    return Result('ok', {'action': args.action})

def register(registry):
    def options(parser):
        configure(parser)
        parser.add_argument('--yes', action='store_true')
    registry.register(Command(('mysql', 'remote-ssl'), 'Manage MySQL remote SSL', run, options))
