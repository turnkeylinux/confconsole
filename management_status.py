"""Read-only server status command."""
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
from string import Template
from urllib.parse import urlsplit, urlunsplit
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



HUB_HELPER = '/usr/lib/inithooks/bin/turnkey-hub'
HUB_DNS_DIR = Path('/var/lib/hubdns')
CONFIG_DIR = Path('/etc/confconsole')
APPNAME = Path('/etc/appname')
ALIASES = Path('/etc/aliases')
FORWARD_DISABLED = Path('/var/lib/turnkey-onboarding/root-forward-disabled')
ONBOARDING_STATE = Path('/var/lib/turnkey-onboarding/state.json')


def _app_name(hostname):
    try:
        return APPNAME.read_text(encoding='utf-8').rstrip()
    except FileNotFoundError:
        return 'TurnKey Linux ' + hostname.upper()
    except (OSError, UnicodeError):
        return None


def _network_snapshot():
    """Obtain all addresses in one local, bounded query; never run public IP hooks."""
    try:
        default_nic = None
        config_path = CONFIG_DIR / 'confconsole.conf'
        try:
            for line in config_path.read_text(encoding='utf-8').splitlines():
                parts = line.strip().split(maxsplit=1)
                if len(parts) == 2 and parts[0] == 'default_nic':
                    default_nic = parts[1]
        except FileNotFoundError:
            pass
        result = subprocess.run(['ip', '-j', 'address', 'show'], capture_output=True,
                                text=True, timeout=5, check=True)
        entries = json.loads(result.stdout)
        if not isinstance(entries, list):
            raise ValueError('unexpected interface data')
        candidates = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get('ifname'), str):
                continue
            name = entry['ifname']
            v4, v6 = [], []
            for address in entry.get('addr_info', []):
                if not isinstance(address, dict) or address.get('scope') != 'global':
                    continue
                try:
                    ip = ipaddress.ip_address(address.get('local', ''))
                    prefix = address.get('prefixlen')
                    if not isinstance(prefix, int) or not 0 <= prefix <= ip.max_prefixlen:
                        continue
                except ValueError:
                    continue
                if ip.version == 4 and not ip.is_link_local:
                    v4.append({'address': str(ip), 'prefix': prefix})
                elif ip.version == 6:
                    v6.append({'address': str(ip), 'prefix': prefix})
            if v4 or v6:
                candidates.append({'interface': name, 'ipv4': v4, 'ipv6': v6})
        candidates.sort(key=lambda entry: entry['interface'])
        chosen = next((entry for entry in candidates if entry['interface'] == default_nic), None)
        if chosen is None:
            for family in ('-4', '-6'):
                try:
                    result = subprocess.run(['ip', '-json', family, 'route', 'show', 'default'],
                                            capture_output=True, text=True, timeout=2, check=True)
                    routes = json.loads(result.stdout)
                    if not isinstance(routes, list):
                        continue
                    routes = [route for route in routes if isinstance(route, dict)]
                    routes.sort(key=lambda route: route.get('metric', 0)
                                if isinstance(route.get('metric', 0), int) else 0)
                    for route in routes:
                        if route.get('type') in ('unreachable', 'blackhole', 'prohibit', 'throw'):
                            continue
                        device = route.get('dev')
                        chosen = next((entry for entry in candidates
                                       if isinstance(device, str) and entry['interface'] == device), None)
                        if chosen:
                            break
                    if chosen:
                        break
                except (OSError, subprocess.SubprocessError, ValueError, TypeError):
                    continue
        if chosen is None:
            chosen = next((entry for entry in candidates if not entry['interface'].startswith(
                ('lo', 'tap', 'br', 'natbr', 'tun', 'vmnet', 'veth', 'wmaster'))), None)
        if chosen is None:
            return {'state': 'unavailable', 'message': 'No configured network interface'}
        return dict(chosen, state='ok', address_source='local')
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError, UnicodeError):
        return {'state': 'unavailable', 'message': 'Local interface status unavailable'}


def _redact_services(text):
    """Hide credentials and URL parameters while preserving useful SSH users."""
    def clean(match):
        value = match.group()
        try:
            parts = urlsplit(value)
            host = parts.netloc
            if '@' in host:
                credentials, host = host.rsplit('@', 1)
                is_ssh_user = (parts.scheme.lower() in ('ssh', 'svn+ssh') and
                               re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*\$?', credentials))
                host = (credentials if is_ssh_user else '[redacted]') + '@' + host
            return urlunsplit((parts.scheme, host, parts.path,
                               '[redacted]' if parts.query else '',
                               '[redacted]' if parts.fragment else ''))
        except ValueError:
            return '[redacted URL]'
    return re.sub(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s<>\"']+", clean, text)


def _services(appname, hostname, network):
    if network.get('state') != 'ok':
        return {'state': 'unavailable', 'message': 'Service addresses need a configured interface'}
    address = network['ipv4'][0]['address'] if network['ipv4'] else None
    try:
        template = (CONFIG_DIR / 'services.txt').read_text(encoding='utf-8').rstrip()
        # Preserve IPv6-only templates without substituting a false IPv4/public address.
        text = Template(template).safe_substitute(appname=appname or '', hostname=hostname.upper(),
                                                  ipaddr=address or '[IPv4 unavailable]')
        if network['ipv6']:
            ipv6 = network['ipv6'][0]['address']
            if template.startswith('Web'):
                text += f'\nIPv6 Web:  https://[{ipv6}]'
            text += f'\nIPv6 SSH:  root@{ipv6}'
        return {'state': 'ok', 'address_source': 'local', 'display': _redact_services(text)}
    except (OSError, UnicodeError, ValueError):
        return {'state': 'unavailable', 'message': 'Service information unavailable'}



def _valid_contact(value):
    # A leading pipe, slash or colon is an aliases command/include, not a contact.
    return (isinstance(value, str) and not value.startswith(('|', '/', ':'))
            and len(value) <= 254
            and re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+", value) is not None)

def _security_contact():
    if FORWARD_DISABLED.exists():
        try:
            choice = json.loads(ONBOARDING_STATE.read_text(encoding='utf-8')).get('notification_choice', '')
            if _valid_contact(choice):
                return {'state': 'disabled', 'address': choice}
        except (OSError, UnicodeError, ValueError, TypeError, AttributeError):
            pass
        return {'state': 'disabled', 'address': None}
    try:
        for line in ALIASES.read_text(encoding='utf-8').splitlines():
            match = re.match(r'^\s*root\s*:\s*([^#\n]+)', line, re.I)
            if match:
                recipients = [part.strip() for part in match.group(1).split(',')]
                valid = [value for value in recipients if _valid_contact(value)]
                if len(valid) == len(recipients) and valid:
                    return {'state': 'enabled', 'address': ', '.join(valid)}
                if valid or any(value.startswith(('|', '/', ':')) or '|' in value for value in recipients):
                    return {'state': 'custom', 'address': ', '.join(valid) if valid else None}
                break
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError):
        return {'state': 'unavailable', 'address': None}
    return {'state': 'unset', 'address': None}


def _dns_hostname(device_id):
    if not isinstance(device_id, str) or not re.fullmatch(r'[0-9a-f]{32}', device_id):
        return None
    try:
        from contextlib import ExitStack
        with ExitStack() as stack:
            try:
                lock = stack.enter_context((HUB_DNS_DIR / 'assignment_lock').open('rb'))
            except FileNotFoundError:
                pass
            else:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            key = (HUB_DNS_DIR / 'sub_apikey').read_text(encoding='ascii').strip()
            if not re.fullmatch(rf'hubdns2\.{device_id}\.[A-Za-z0-9_-]{{43}}', key):
                return None
            name = (HUB_DNS_DIR / 'fqdn').read_text(encoding='ascii').strip().rstrip('.')
            if len(name) <= 253 and re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+tklapp\.com', name):
                return name
    except (OSError, UnicodeError):
        pass
    return None


def _local_hub():
    """Return whitelisted local state only; no refresh, recovery or raw secrets."""
    if os.geteuid() != 0:
        return {'state': 'unavailable', 'message': 'Administrator privileges required. Run sudo turnkey status.'}
    try:
        result = subprocess.run([HUB_HELPER, 'status', '--local', '--read-only', '--json'],
                                capture_output=True, text=True, timeout=5, check=False)
        if result.returncode:
            return {'state': 'unavailable', 'message': 'Local Hub status unavailable'}
        raw = json.loads(result.stdout)
        if not isinstance(raw, dict) or raw.get('connection_status') not in ('linked', 'disconnected'):
            raise ValueError('invalid status')
        reported = raw.get('status')
        valid_statuses = ('ready', 'pending', 'linked', 'connecting', 'disconnected', 'error', 'unavailable')
        if reported is not None and (not isinstance(reported, str) or reported not in valid_statuses):
            raise ValueError('invalid status')
        connecting = raw['connection_status'] == 'disconnected' and reported == 'connecting'
        services = raw.get('services') if isinstance(raw.get('services'), dict) else {}
        mail = services.get('mail') if isinstance(services.get('mail'), dict) else {}
        dns = services.get('dns') if isinstance(services.get('dns'), dict) else {}
        backup = services.get('backup') if isinstance(services.get('backup'), dict) else {}
        def enum(value, values):
            return value if isinstance(value, str) and value in values else None
        device = raw.get('device_id') or services.get('device_id')
        return {'state': 'pending' if connecting else 'ok', 'source': 'local',
                'connection': raw['connection_status'], 'phase': 'connecting' if connecting else None,
                'setup_pending': raw.get('setup_pending') is True,
                'email': {'preference': enum(raw.get('mail_preference'), ('hub', 'manual')),
                          'mode': enum(raw.get('mode'), ('hub', 'custom', 'none')),
                          'status': enum(raw.get('status'), ('ready', 'pending', 'connecting', 'error', 'unavailable')),
                          'enabled': mail.get('enabled') if type(mail.get('enabled')) is bool else None,
                          'service_status': enum(mail.get('status'), ('active', 'pending_verification', 'secret_required', 'revoked', 'unavailable', 'error')),
                          'needs_attention': bool(mail.get('error')) or mail.get('status') in ('revoked', 'unavailable', 'error')},
                'dns': {'enabled': dns.get('enabled') if type(dns.get('enabled')) is bool else None,
                        'status': enum(dns.get('status'), ('active', 'revoked', 'unavailable', 'error')),
                        'needs_attention': bool(dns.get('error')) or dns.get('status') in ('revoked', 'unavailable', 'error'),
                        'hostname': _dns_hostname(device) if raw['connection_status'] == 'linked' else None},
                'backup': {'service_status': enum(backup.get('status'), ('disabled', 'setup_required', 'migration_required', 'unavailable', 'revoked', 'error', 'active'))}}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return {'state': 'unavailable', 'message': 'Local Hub status unavailable'}

def status(args, context):
    hostname = socket.gethostname()
    network = _network_snapshot()
    appname = _app_name(hostname)
    data = {'hostname': hostname, 'app_name': appname, 'network': network,
            'services': _services(appname, hostname, network),
            'hub': _local_hub(), 'security_contact': _security_contact(),
            'backup': (_probe(['/usr/bin/tklbam-status', '--short'], pending_codes=(10, 11))
                       if os.geteuid() == 0 else
                       {'state': 'unavailable', 'message': 'Administrator privileges required. Run sudo turnkey status.'}),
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
    # Disconnected Hub, unset contact and missing appname (fallback) are valid;
    # failed required data sources must not be presented as an overall success.
    states = [data['backup']['state'], probe['state'], data['network']['state'],
              data['services']['state'], data['hub']['state']]
    if data['security_contact']['state'] == 'unavailable' or appname is None:
        states.append('unavailable')
    state = ('error' if 'error' in states else 'unavailable' if 'unavailable' in states
             else 'pending' if 'pending' in states else 'ok')
    exit_code = {'ok': 0, 'pending': 2, 'unavailable': 3, 'error': 1}[state]
    return Result(state, data=data, message='Server status', exit_code=exit_code)


def register(registry):
    registry.register(Command(('status',), 'Show server status', status))
