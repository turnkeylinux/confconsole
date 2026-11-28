"""Noninteractive TKLBAM management actions."""
import fcntl
import os
from pathlib import Path
import re
import secrets
import select
from urllib.parse import urlsplit
import stat
import subprocess
import termios

from management_registry import Command, Result
from management_system import _confirm, _yes
import management_hub

REPORTS = Path('/etc/tklbam/email-success')
ROLLBACK = Path('/var/backups/tklbam-rollback')
LIST_FORMAT = '%id\t%skpp\t%created\t%updated\t%size\t%label'


def _error(message, code=1):
    return Result('error', message=message, exit_code=code)


def _safe_progress(line, secret):
    """Return only recognized TKLBAM/duplicity progress without backend values.

    Backend output may contain target URLs, keys or file paths. Preserve known
    fixed messages and numeric statistics; omit arbitrary text rather than
    guessing which values are confidential.
    """
    line = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', line).strip()
    fixed = {
        'Implicit --resume: Detected a rerun of an aborted backup session',
        'You can disable this with the --disable-resume option',
        'Simulating a full backup with temporary local storage.',
        'Executing Duplicity to backup system changes to encrypted, incremental archives',
        'Backup Statistics', 'Incorrect passphrase',
        "We're done. You may want to reboot now to reload all service configurations.",
    }
    cleaned = line.strip('-[] ')
    if cleaned in fixed:
        safe = cleaned
    elif re.fullmatch(r'(?:ElapsedTime|SourceFiles|SourceFileSize|NewFiles|NewFileSize|DeletedFiles|ChangedFiles|ChangedFileSize|ChangedDeltaSize|DeltaEntries|RawDeltaSize|TotalDestinationSizeChange|Errors)\s+[0-9.]+(?:\s+\([0-9. ]+(?:seconds|bytes|MB|GB|KB)\))?', cleaned):
        safe = cleaned
    elif re.fullmatch(r'(?:Processed|Uploading|Downloading)\s+[0-9]+(?:\s+(?:of|/)\s*[0-9]+)?(?:\s+(?:files?|bytes?|blocks?))?(?:\s*\([0-9.]+%\))?', cleaned, re.I):
        safe = cleaned
    elif cleaned.startswith('Restoring system from backup extract at '):
        safe = 'Restoring system from backup extract.'
    elif cleaned.startswith('Executing Duplicity to download '):
        safe = 'Executing Duplicity to download backup.'
    elif cleaned.startswith('Executing Duplicity to backup '):
        safe = 'Executing Duplicity to create backup.'
    else:
        return None
    return safe.replace(secret, '[redacted]') if secret else safe


def _execute(command, ctx, secret=None):
    """Stream recognized progress to stderr and keep arbitrary backend data private."""
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE if secret is not None else subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
                                   env={**os.environ, 'PYTHONUNBUFFERED': '1'})
    except FileNotFoundError:
        return None, Result('unavailable', message=f'{command[0]} is not installed.', exit_code=3)
    except OSError:
        return None, _error('The operation could not start. Check permissions and retry.')
    try:
        if secret is not None:
            try:
                process.stdin.write((secret + '\n').encode())
                process.stdin.close()
            except BrokenPipeError:
                pass
        print('Operation started; this may take several minutes.', file=ctx.stderr, flush=True)
        pending = bytearray()
        discarded = False
        omitted = False
        while True:
            ready, _, _ = select.select([process.stdout], [], [], 10)
            if not ready:
                print('Operation is still running.', file=ctx.stderr, flush=True)
                continue
            chunk = os.read(process.stdout.fileno(), 4096)
            if not chunk:
                break
            for byte in chunk:
                if byte in (10, 13):
                    if pending and not discarded:
                        line = pending.decode('utf-8', errors='replace')
                        safe = _safe_progress(line, secret)
                        if safe:
                            print(safe, file=ctx.stderr, flush=True)
                        else:
                            omitted = True
                    pending.clear()
                    discarded = False
                elif len(pending) < 8192 and not discarded:
                    pending.append(byte)
                else:
                    pending.clear()
                    discarded = True
                    omitted = True
        if pending and not discarded:
            safe = _safe_progress(pending.decode('utf-8', errors='replace'), secret)
            if safe:
                print(safe, file=ctx.stderr, flush=True)
            else:
                omitted = True
        if omitted:
            print('Additional backend output was omitted to protect credentials.', file=ctx.stderr, flush=True)
        return process.wait(), None
    except BaseException:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        raise
    finally:
        process.stdout.close()


def _read_secret(ctx, prompt):
    if not ctx.stdin.isatty():
        value = ctx.stdin.readline(4097)
    else:
        fd = ctx.stdin.fileno()
        old = termios.tcgetattr(fd)
        hidden = old[:]
        hidden[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSANOW, hidden)
        try:
            print(prompt, end='', file=ctx.stderr, flush=True)
            value = ctx.stdin.readline(4097)
        finally:
            termios.tcsetattr(fd, termios.TCSANOW, old)
            print(file=ctx.stderr)
    if value.endswith('\n'):
        value = value[:-1]
    if not value or len(value) > 4095 or value != value.strip() or '\n' in value or '\r' in value:
        raise ValueError('Enter a nonempty passphrase without leading or trailing whitespace.')
    return value


def _status(args, ctx):
    try:
        p = subprocess.run(['tklbam-status', '--short'], capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        return Result('unavailable', message='Install TKLBAM to manage backups.', exit_code=3)
    except (OSError, subprocess.SubprocessError):
        return Result('unavailable', message='Backup status is unavailable.', exit_code=3)
    if p.returncode == 11:
        return Result('pending', data={'state': 'setup_required'}, message='Run backup setup.', exit_code=2)
    if p.returncode == 10:
        return Result('ok', data={'state': 'ready_for_first_backup'})
    if p.returncode == 0:
        return Result('ok', data={'state': 'ready', 'summary': p.stdout.strip()})
    return Result('unavailable', message='Backup status is unavailable.', exit_code=3)


def _setup_url(text, fallback):
    """Use an action URL only when it is a plain HTTPS URL on the Hub origin."""
    for candidate in re.findall(r'https://[^\s<>"\']+', text):
        candidate = candidate.rstrip('.,);')
        try:
            parsed = urlsplit(candidate)
            if (parsed.scheme == 'https' and parsed.netloc == 'hub.turnkeylinux.org'
                    and not parsed.query and not parsed.fragment and parsed.path.startswith('/')
                    and re.fullmatch(r'/[A-Za-z0-9_./~%-]*', parsed.path)
                    and not re.search(r'%(?:0[0-9a-f]|1[0-9a-f]|7f)', parsed.path, re.I)):
                return candidate
        except ValueError:
            continue
    return fallback


def _setup(args, ctx):
    data, error = management_hub._call(['status', '--local', '--read-only'])
    if error:
        return error
    if data.get('connection_status') == 'disconnected':
        return Result('pending', message='Connect to the Hub using hub connect, approve the request, then retry backup setup.', exit_code=2)
    if data.get('connection_status') != 'linked':
        return Result('unavailable', message='Hub connection status is unavailable.', exit_code=3)
    # Capture expected account-setup instructions without emitting arbitrary backend errors.
    try:
        print('Setting up backups; this may take several minutes.', file=ctx.stderr, flush=True)
        p = subprocess.run(['tklbam-init'], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    except FileNotFoundError:
        return Result('unavailable', message='Install TKLBAM to manage backups.', exit_code=3)
    except (OSError, subprocess.SubprocessError):
        return _error('Backup setup could not finish. Retry after checking the Hub connection.')
    if p.returncode == 0:
        return Result('ok', message='Backup setup is complete.')
    if 'Enable backups for this server' in p.stderr:
        url = _setup_url(p.stderr, 'https://hub.turnkeylinux.org/email/')
        return Result('pending', message='Enable backup access in the Hub, then retry backup setup: ' + url, exit_code=2)
    if 'connect your AWS account' in p.stderr or 'Finish migrating your backup account' in p.stderr:
        url = _setup_url(p.stderr, 'https://hub.turnkeylinux.org/backup/')
        return Result('pending', message='Complete backup storage setup or migration in the Hub, then retry: ' + url, exit_code=2)
    return _error('Backup setup failed. Check the Hub connection and retry.')


def _create(args, ctx):
    code, error = _execute(['tklbam-backup'], ctx)
    if error:
        return error
    if code == 0:
        return Result('ok', message='Backup completed.')
    if code == 12:
        return _error('The Hub backup plan limit was reached. Upgrade the plan and retry: https://hub.turnkeylinux.org/billing/')
    return _error(f'Backup failed with exit code {code}. Check the backup logs and retry.')


def _list(args, ctx):
    try:
        p = subprocess.run(['tklbam-list', LIST_FORMAT], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90)
    except FileNotFoundError:
        return Result('unavailable', message='Install TKLBAM to list backups.', exit_code=3)
    except (OSError, subprocess.SubprocessError):
        return _error('Could not list backups. Check the Hub connection and retry.')
    if p.returncode:
        return _error('Could not list backups. Check the Hub connection and retry.')
    backups = []
    for line in p.stdout.splitlines():
        fields = line.split('\t', 5)
        if len(fields) != 6 or not fields[0].isdigit() or not fields[4].isdigit() or int(fields[4]) == 0:
            continue
        backups.append(dict(zip(('id', 'passphrase_required', 'created', 'updated', 'size_bytes', 'label'),
                                (fields[0], fields[1] == 'Yes', fields[2], fields[3], int(fields[4]),
                                 ''.join(c for c in fields[5] if c.isprintable()).strip()))))
    return Result('ok', data={'backups': backups})


def _passphrase_args(p):
    p.add_argument('--generate', action='store_true', help='Generate a new passphrase')
    output = p.add_mutually_exclusive_group()
    output.add_argument('--output-file', help='Create a new private file for the generated passphrase')
    output.add_argument('--output-fd', type=int, help='Write the generated passphrase to an open private file descriptor')


def _protected_fd(fd):
    if fd < 3:
        raise ValueError('Use a private regular file descriptor greater than 2.')
    st = os.fstat(fd)
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077
            or st.st_nlink != 1 or not st.st_mode & stat.S_IRUSR
            or flags & os.O_ACCMODE == os.O_RDONLY or flags & os.O_APPEND
            or st.st_size != 0 or os.lseek(fd, 0, os.SEEK_CUR) != 0):
        raise ValueError('The destination must be a writable private file owned by the current user.')
    for std in (1, 2):
        try:
            other = os.fstat(std)
            if (other.st_dev, other.st_ino) == (st.st_dev, st.st_ino):
                raise ValueError('The destination must not be standard output or standard error.')
        except OSError:
            pass


def _deliver(value, args):
    owned = False
    if args.output_file:
        fd = os.open(args.output_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        owned = True
    elif args.output_fd is not None:
        fd = args.output_fd
    else:
        raise ValueError('Choose --output-file or --output-fd for the generated passphrase.')
    try:
        if owned:
            os.fchmod(fd, 0o600)
        _protected_fd(fd)
        data = (value + '\n').encode()
        while data:
            written = os.write(fd, data)
            if written <= 0:
                raise OSError('Unable to write passphrase')
            data = data[written:]
        os.fsync(fd)
    finally:
        if owned:
            os.close(fd)


def _passphrase(args, ctx):
    try:
        if args.generate:
            value = secrets.token_urlsafe(24)
            _deliver(value, args)
        else:
            if args.output_file or args.output_fd is not None:
                return _error('An output destination is only used with --generate.', 2)
            value = _read_secret(ctx, 'Backup passphrase: ')
            if ctx.stdin.isatty() and value != _read_secret(ctx, 'Confirm passphrase: '):
                return _error('Passphrases do not match.', 2)
    except (OSError, ValueError, termios.error):
        return _error('Could not read or deliver the passphrase securely. Use a private destination and retry.', 2)
    code, error = _execute(['tklbam-passphrase'], ctx, value)
    if error:
        return error
    if code:
        return _error('The passphrase was not saved. Check Hub access and retry.')
    return Result('ok', message='Passphrase saved. Keep it somewhere safe.')


def _reports_show(args, ctx):
    return Result('ok', data={'enabled': REPORTS.exists()})


def _reports_args(p):
    p.add_argument('state', choices=['enable', 'disable'])
    _yes(p)


def _reports_set(args, ctx):
    if (args.state == 'enable') == REPORTS.exists():
        return Result('ok', message='Backup reporting is already configured.')
    if args.state == 'enable' and not _confirm(args, ctx, 'Enable successful backup email reports?'):
        return _error('Operation cancelled or requires --yes.', 2)
    try:
        if args.state == 'enable':
            REPORTS.touch()
        else:
            REPORTS.unlink()
    except OSError:
        return _error('Could not change backup reporting.')
    return Result('ok', message='Backup reporting updated.')


def _restore_args(p):
    p.add_argument('backup_id', help='Completed backup ID')
    p.add_argument('--passphrase-stdin', action='store_true', help='Read the backup passphrase securely from standard input')
    _yes(p)


def _restore(args, ctx):
    if not re.fullmatch(r'[0-9]+', args.backup_id):
        return _error('Enter a numeric completed backup ID.', 2)
    if not _confirm(args, ctx, f'Restore backup {args.backup_id}? Files, packages and databases may be replaced.'):
        return _error('Operation cancelled or requires --yes.', 2)
    secret = None
    if args.passphrase_stdin:
        try:
            secret = _read_secret(ctx, 'Backup passphrase: ')
        except (OSError, ValueError, termios.error):
            return _error('Could not read the passphrase securely; avoid leading or trailing whitespace.', 2)
    code, error = _execute(['tklbam-restore', '--noninteractive', args.backup_id], ctx, secret)
    if error:
        return error
    if code == 11:
        return _error('Incorrect backup passphrase. Retry with the correct passphrase.')
    if code == 10:
        return _error('This backup requires a compatible server version.')
    return Result('ok', message='Restore completed.') if code == 0 else _error(f'Restore failed with exit code {code}. Review backup logs and retry.')


def _rollback(args, ctx):
    if not ROLLBACK.is_dir():
        return Result('unavailable', message='There is no restore to roll back.', exit_code=3)
    if not _confirm(args, ctx, 'Roll back the last restore? Changes since the restore may be lost.'):
        return _error('Operation cancelled or requires --yes.', 2)
    code, error = _execute(['tklbam-restore-rollback', '--force'], ctx)
    if error:
        return error
    return Result('ok', message='Restore rollback completed.') if code == 0 else _error(f'Rollback failed with exit code {code}. Check backup logs.')


def register(registry):
    registry.register(Command(('backup', 'status'), 'Show backup status', _status, requires_root=True))
    registry.register(Command(('backup', 'setup'), 'Set up Hub backups', _setup, requires_root=True))
    registry.register(Command(('backup', 'create'), 'Create a backup', _create, requires_root=True))
    registry.register(Command(('backup', 'list'), 'List completed backups', _list, requires_root=True))
    registry.register(Command(('backup', 'passphrase', 'set'), 'Set or generate a backup passphrase', _passphrase, _passphrase_args, requires_root=True))
    registry.register(Command(('backup', 'reports', 'show'), 'Show successful backup reporting', _reports_show))
    registry.register(Command(('backup', 'reports', 'set'), 'Change successful backup reporting', _reports_set, _reports_args, requires_root=True))
    registry.register(Command(('backup', 'restore'), 'Restore a backup', _restore, _restore_args, requires_root=True))
    registry.register(Command(('backup', 'rollback'), 'Roll back the last restore', _rollback, _yes, requires_root=True))
