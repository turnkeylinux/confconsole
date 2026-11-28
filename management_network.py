"""Local network configuration commands using Confconsole's ifutil backend."""
import ipaddress
from pathlib import Path
import re

from management_registry import Command, Result

CONFIG = Path('/etc/confconsole/confconsole.conf')
INTERFACES = Path('/sys/class/net')


def _configuration():
    # Do not let an invoking user's current directory select root configuration.
    import conf
    c = conf.Conf.__new__(conf.Conf)
    c.default_nic = c.publicip_cmd = None
    c.networking = c.copy_paste = True
    c.conf_file = str(CONFIG)
    c._load_conf()
    return c


def _names():
    config = _configuration()
    default = config.default_nic
    names = {p.name for p in INTERFACES.iterdir()
             if not p.name.startswith(('lo', 'tap', 'br', 'natbr', 'tun', 'vmnet', 'veth', 'wmaster'))}
    if default and default.startswith('br') and (INTERFACES / default).exists():
        names.add(default)
        bridge_members = INTERFACES / default / 'brif'
        if bridge_members.is_dir():
            names.difference_update(p.name for p in bridge_members.iterdir())
    return sorted(names)


def _interface(name):
    if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,15}', name) or not (INTERFACES / name).exists():
        raise ValueError('Network interface not found')
    return name


def _confirm(args, ctx, action):
    if args.yes or ctx.confirmed:
        return True
    if not ctx.interactive:
        return False
    print(action + ' may interrupt network access. Continue? [y/N] ', end='', file=ctx.stderr, flush=True)
    return ctx.stdin.readline().strip().lower() in ('y', 'yes')


def _name(p):
    p.add_argument('interface')


def _change(p):
    _name(p)
    p.add_argument('--yes', action='store_true', help='Confirm the network change')


def _static(p):
    _change(p)
    p.add_argument('--address', required=True)
    p.add_argument('--netmask', required=True)
    p.add_argument('--gateway', default='')
    p.add_argument('--dns', action='append', default=[])


def _list(args, ctx):
    if not _configuration().networking:
        return Result('unavailable', message='Network configuration is disabled on this server.', exit_code=3)
    return Result('ok', data={'interfaces': _names()})


def _show(args, ctx):
    import ifutil
    if not _configuration().networking:
        return Result('unavailable', message='Network configuration is disabled on this server.', exit_code=3)
    name = _interface(args.interface)
    addr, mask, gateway, dns = ifutil.get_ipconf(name, True)
    ipv6, prefix = ifutil.get_ipv6conf(name)
    return Result('ok', data={'interface': name, 'address': addr, 'netmask': mask,
                              'gateway': gateway, 'dns': dns, 'ipv6': ipv6,
                              'ipv6_prefix': prefix, 'method': ifutil.get_ifmethod(name)})


def _apply(method):
    def execute(args, ctx):
        import ifutil
        if not _configuration().networking:
            return Result('unavailable', message='Network configuration is disabled on this server.', exit_code=3)
        name = _interface(args.interface)
        values = ()
        if method == 'static':
            try:
                network = ipaddress.IPv4Network(f'{args.address}/{args.netmask}', strict=False)
                ipaddress.IPv4Address(args.address)
                if args.gateway and ipaddress.IPv4Address(args.gateway) not in network:
                    raise ValueError('Gateway is outside the interface network')
                addresses = [str(ipaddress.ip_address(dns)) for dns in args.dns]
                if len(addresses) != len(set(addresses)):
                    raise ValueError('Duplicate DNS servers')
            except ValueError as exc:
                return Result('error', message=str(exc), exit_code=2)
            values = (args.address, args.netmask, args.gateway, addresses)
        current_method = ifutil.get_ifmethod(name)
        if (method == 'dhcp' and current_method == 'dhcp') or (method == 'clear' and current_method == 'manual'):
            return Result('ok', message='Network configuration already selected.')
        if method == 'static' and current_method == 'static':
            current_addr, current_mask, current_gateway, current_dns = ifutil.get_ipconf(name, True)
            if (current_addr, current_mask, current_gateway or '', current_dns) == values:
                return Result('ok', message='Network configuration already selected.')
        if not _confirm(args, ctx, f'Changing {name}'):
            return Result('error', message='Network change cancelled or requires --yes.', exit_code=2)
        fn = {'dhcp': ifutil.set_dhcp, 'static': ifutil.set_static, 'clear': ifutil.unconfigure_if}[method]
        error = fn(name, *values)
        return Result('error', message=str(error), exit_code=1) if error else Result('ok', message='Network configuration applied.')
    return execute


def _default(args, ctx):
    config = _configuration()
    if not config.networking:
        return Result('unavailable', message='Network configuration is disabled on this server.', exit_code=3)
    name = _interface(args.interface)
    if name == config.default_nic:
        return Result('ok', message='Displayed interface already selected.')
    import ifutil
    if name not in _names() or ifutil.get_ipconf(name)[0] is None:
        return Result('error', message='Select a configured interface.', exit_code=2)
    if not _confirm(args, ctx, f'Changing displayed interface to {name}'):
        return Result('error', message='Change cancelled or requires --yes.', exit_code=2)
    config.set_default_nic(name)
    return Result('ok', message='Displayed interface updated.')


def register(registry):
    registry.register(Command(('network', 'interface', 'list'), 'List network interfaces', _list))
    registry.register(Command(('network', 'interface', 'show'), 'Show interface configuration', _show, _name))
    for method in ('dhcp', 'static', 'clear'):
        registry.register(Command(('network', 'interface', method), 'Apply ' + method + ' configuration', _apply(method), _static if method == 'static' else _change))
    registry.register(Command(('network', 'interface', 'default'), 'Choose displayed interface', _default, _change))
