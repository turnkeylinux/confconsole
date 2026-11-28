"""Scripted installation from a live TurnKey environment."""
from pathlib import Path
import json
import os
import re
import subprocess

from management_registry import Command, Result
from management_system import _confirm, _yes

CMDLINE = Path('/proc/cmdline')
INSTALLER = Path('/usr/bin/tkl-installer')


def _args(p):
    p.add_argument('--disk', required=True, help='Target whole disk, for example /dev/sda')
    p.add_argument('--scheme', required=True, choices=['guided', 'guided-lvm', 'manual'])
    p.add_argument('--squashfs', required=True, help='Root filesystem squashfs path')
    boot = p.add_mutually_exclusive_group()
    boot.add_argument('--separate-boot', action='store_true')
    boot.add_argument('--no-separate-boot', action='store_true')
    lvm = p.add_mutually_exclusive_group()
    lvm.add_argument('--manual-lvm', action='store_true')
    lvm.add_argument('--no-manual-lvm', action='store_true')
    for name in ('efi', 'boot', 'swap', 'pv', 'lv-root', 'lv-swap'):
        p.add_argument('--manual-' + name + '-mb', type=int, metavar='MiB')
    p.add_argument('--force-wipe', action='store_true', help='Explicitly authorize wiping existing disk data')
    p.add_argument('--dry-run', action='store_true', help='Simulate destructive steps')
    _yes(p)


def _install(args, ctx):
    try:
        if 'boot=live' not in CMDLINE.read_text().split():
            return Result('unavailable', message='Installation is available from live media only.', exit_code=3)
    except OSError:
        return Result('unavailable', message='Cannot determine whether this is live media.', exit_code=3)
    executable = str(INSTALLER)
    if not os.access(executable, os.X_OK):
        return Result('unavailable', message='The supported scripted tkl-installer is unavailable on this live media.', exit_code=3)
    try:
        capability = subprocess.run([executable, '--management-capabilities'], stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, timeout=5, check=False)
        payload = json.loads(capability.stdout)
        if capability.returncode or not isinstance(payload, dict) or type(payload.get('unattended')) is not int or payload['unattended'] != 1:
            raise ValueError
    except (OSError, ValueError, subprocess.SubprocessError):
        return Result('unavailable', message='Update tkl-installer for supported unattended installation.', exit_code=3)
    if not re.fullmatch(r'/dev/[A-Za-z0-9._/+\-]+', args.disk) or '..' in args.disk.split('/'):
        return Result('error', message='Specify a valid target disk under /dev.', exit_code=2)
    for name in ('efi', 'boot', 'swap', 'pv', 'lv_root', 'lv_swap'):
        value = getattr(args, 'manual_' + name + '_mb')
        if value is not None and value < 0:
            return Result('error', message='Partition sizes must not be negative.', exit_code=2)
    if not args.dry_run:
        warning = ' Force-wipe is enabled and existing disk data will be erased.' if args.force_wipe else ' Existing data may be lost.'
        if not _confirm(args, ctx, f'Install to disk {args.disk}?{warning}'):
            return Result('error', message='Operation cancelled or requires --yes.', exit_code=2)
    command = [executable, '--unattended', '--disk', args.disk, '--scheme', args.scheme]
    for option in ('squashfs',):
        value = getattr(args, option)
        if value:
            command.extend(['--' + option, value])
    for option in ('separate_boot', 'no_separate_boot', 'manual_lvm', 'no_manual_lvm', 'force_wipe', 'dry_run'):
        if getattr(args, option):
            command.append('--' + option.replace('_', '-'))
    for name in ('efi', 'boot', 'swap', 'pv', 'lv_root', 'lv_swap'):
        value = getattr(args, 'manual_' + name + '_mb')
        if value is not None:
            command.extend(['--manual-' + name.replace('_', '-') + '-mb', str(value)])
    try:
        print('Installation simulation started; progress appears below.' if args.dry_run else
              'Installation started; progress appears below.', file=ctx.stderr, flush=True)
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=ctx.stderr, stderr=ctx.stderr, check=False)
    except FileNotFoundError:
        return Result('unavailable', message='The scripted installer is unavailable.', exit_code=3)
    except OSError:
        return Result('error', message='Installation could not start.', exit_code=1)
    if result.returncode:
        return Result('error', message=f'Installation failed with exit code {result.returncode}. Check the installer output.', exit_code=1)
    return Result('ok', message='Installation simulation completed.' if args.dry_run else 'Installation completed.')


def register(registry):
    registry.register(Command(('system', 'install'), 'Install this server from live media', _install, _args, requires_root=True))
