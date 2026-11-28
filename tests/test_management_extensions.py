"""Exercise fixture-only extension prototypes against representative backends."""
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

import management_registry as mr
import turnkey

FIXTURES = Path(__file__).parent / 'fixtures' / 'management_extensions'


def load_prototype(name):
    path = FIXTURES / 'modules' / (name + '.py')
    spec = importlib.util.spec_from_file_location('prototype_' + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PrototypeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.modules = {name: load_prototype(name) for name in ('wireguard', 'mysql', 'gameserver', 'metadata')}
        self.modules['wireguard'].BACKEND = str(FIXTURES / 'backends' / 'wireguard-addclient')
        self.modules['metadata'].BACKEND = str(FIXTURES / 'backends' / 'wireguard-addclient')
        self.modules['mysql'].BACKEND = str(FIXTURES / 'backends' / 'turnkey-mysql-ssl')
        self.modules['mysql'].CONFIG = str(self.root / 'mysql.conf')
        Path(self.modules['mysql'].CONFIG).write_text('# fixture\n')
        game = self.modules['gameserver']
        game.BACKEND = str(FIXTURES / 'backends' / 'gameserver-init')
        game.CATALOG = self.root / 'catalog'
        game.CONFIG = self.root / 'gameserver'
        game.MARKER = self.root / 'installation.done'
        entry = game.CATALOG / 'ts3' / 'game_properties.sh'
        entry.parent.mkdir(parents=True)
        entry.write_text('GAME="ts3"\n')
        self.env = patch.dict(os.environ, {'FIXTURE_ROOT': str(self.root)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def load(self, registry, _directory):
        for module in self.modules.values():
            module.register(registry)

    def call(self, args, interactive=False):
        output, error = io.StringIO(), io.StringIO()
        stdin = io.StringIO()
        stdin.isatty = lambda: interactive
        with patch.object(turnkey, 'load_extensions', self.load), patch('sys.stdin', stdin), \
             patch('sys.stdout', output), patch('sys.stderr', error):
            if interactive:
                from shlex import join
                with patch('builtins.input', side_effect=['--json ' + join(args), 'exit']):
                    code = turnkey.main([])
            else:
                code = turnkey.main(['--json', *args])
        return code, json.loads(output.getvalue()), error.getvalue()

    def test_static_metadata_command_uses_common_handler_in_both_modes(self):
        for interactive in (False, True):
            _, result, _ = self.call(['vpn', 'helper', 'usage'], interactive)
            self.assertEqual(result['status'], 'ok')
            self.assertIn('client_name [allowed_ips]', result['data']['usage'])

    def test_wireguard_both_modes_and_cidr(self):
        for interactive in (False, True):
            code, result, error = self.call(['vpn', 'client', 'add', 'alice', '--allowed-ips', '10.0.0.0/8'], interactive)
            self.assertEqual(code, 0)
            self.assertEqual(result['status'], 'ok')
            self.assertEqual((self.root / 'wireguard-call').read_text(), 'alice\n10.0.0.0/8')
            self.assertIn('unverified', result['message'])
            self.assertNotIn('FIXTURE_PRIVATE_KEY', json.dumps(result) + error)
        self.call(['vpn', 'client', 'add', 'bob'])
        self.assertEqual((self.root / 'wireguard-call').read_text(), 'bob\n0.0.0.0/0')

    def test_wireguard_rejects_traversal_invalid_cidr_and_redacts_backend(self):
        for name in ('../root', '/etc/passwd', 'bad/name', ''):
            self.assertEqual(self.call(['vpn', 'client', 'add', name])[1]['status'], 'error')
        self.assertEqual(self.call(['vpn', 'client', 'add', 'good', '--allowed-ips', 'bad'])[1]['status'], 'error')
        self.assertFalse((self.root / 'wireguard-call').exists())
        (self.root / 'wireguard-fail').touch()
        _, result, error = self.call(['vpn', 'client', 'add', 'good'])
        self.assertEqual(result['status'], 'error')
        self.assertNotIn('sensitive backend failure', json.dumps(result) + error)
        self.modules['wireguard'].BACKEND = '/missing/wireguard-addclient'
        self.assertEqual(self.call(['vpn', 'client', 'add', 'good'])[1]['status'], 'unavailable')

    def test_mysql_status_change_missing_config_and_failure(self):
        for interactive in (False, True):
            _, result, _ = self.call(['mysql', 'remote-ssl', 'status'], interactive)
            self.assertEqual(result['data'], {'enabled': False})
            (self.root / 'mysql-enabled').touch()
            self.assertEqual(self.call(['mysql', 'remote-ssl', 'status'], interactive)[1]['data'], {'enabled': True})
            (self.root / 'mysql-enabled').unlink()
            self.assertEqual(self.call(['mysql', 'remote-ssl', 'enable'], interactive)[1]['status'], 'error')
            self.assertEqual(self.call(['mysql', 'remote-ssl', 'enable', '--yes'], interactive)[1]['status'], 'ok')
            self.assertEqual((self.root / 'mysql-call').read_text(), 'enable')
            self.assertEqual(self.call(['mysql', 'remote-ssl', 'disable', '--yes'], interactive)[1]['status'], 'ok')
            self.assertEqual((self.root / 'mysql-call').read_text(), 'disable')
        (self.root / 'mysql-fail').touch()
        self.assertEqual(self.call(['mysql', 'remote-ssl', 'status'])[1]['status'], 'error')
        Path(self.modules['mysql'].CONFIG).unlink()
        self.assertEqual(self.call(['mysql', 'remote-ssl', 'status'])[1]['status'], 'unavailable')

    def test_game_selection_marker_exit_and_existing_game(self):
        for interactive in (False, True):
            for file in ('gameserver', 'installation.done', 'game-call'):
                (self.root / file).unlink(missing_ok=True)
            self.assertEqual(self.call(['game', 'install', '../ts3', '--yes'], interactive)[1]['status'], 'error')
            self.assertEqual(self.call(['game', 'install', 'missing', '--yes'], interactive)[1]['status'], 'unavailable')
            self.assertEqual(self.call(['game', 'install', 'ts3'], interactive)[1]['status'], 'error')
            _, result, _ = self.call(['game', 'install', 'ts3', '--yes'], interactive)
            self.assertEqual(result['status'], 'ok')
            self.assertEqual((self.root / 'game-call').read_text(), 'ts3')
            self.assertTrue((self.root / 'installation.done').is_file())
            self.assertTrue(self.call(['game', 'install', 'ts3', '--yes'], interactive)[1]['data']['already_installed'])
            (self.root / 'gameserver').write_text('GAME="different"\n')
            self.assertEqual(self.call(['game', 'install', 'ts3', '--yes'], interactive)[1]['status'], 'error')
        (self.root / 'installation.done').unlink()
        (self.root / 'gameserver').unlink()
        (self.root / 'game-fail-service').touch()
        self.assertEqual(self.call(['game', 'install', 'ts3', '--yes'])[1]['status'], 'error')
        self.assertTrue((self.root / 'installation.done').exists(), 'marker precedes service failure')
        self.assertEqual(self.call(['game', 'install', 'ts3', '--yes'])[1]['status'], 'error',
                         'existing marker does not hide a repeated service failure')

    def test_game_fixture_zero_without_game_is_not_install(self):
        import subprocess
        env = dict(os.environ)
        env.pop('GAME', None)
        result = subprocess.run([str(FIXTURES / 'backends' / 'gameserver-init')], env=env)
        self.assertEqual(result.returncode, 0)
        self.assertFalse((self.root / 'installation.done').exists())

    def test_no_prototypes_in_installed_source_globs(self):
        manifest = (Path(__file__).parent.parent / 'debian' / 'confconsole.install').read_text()
        self.assertNotIn('tests/', manifest)
        self.assertFalse(any((Path(__file__).parent.parent / name).exists() for name in
                             ('wireguard.py', 'mysql.py', 'gameserver.py')))


@unittest.skipUnless(os.geteuid() == 0, 'requires root-owned test directory')
class TrustTests(unittest.TestCase):
    def test_unprivileged_substitution_is_denied_and_never_executed(self):
        # /run is root-owned and traversable, unlike /root or world-writable /tmp.
        with tempfile.TemporaryDirectory(dir='/run') as temp:
            parent = Path(temp)
            parent.chmod(0o755)
            trusted, control = parent / 'trusted', parent / 'control'
            trusted.mkdir(mode=0o755)
            control.mkdir(mode=0o777)
            control.chmod(0o777)  # counteract umask for a positive control
            module = trusted / 'wireguard.py'
            shutil.copy2(FIXTURES / 'modules' / 'wireguard.py', module)
            module.chmod(0o644)
            control_module = control / 'wireguard.py'
            control_module.write_text('original')
            control_module.chmod(0o666)
            attacker_code = "open(%r, 'w').write('executed')\ndef register(registry): pass\n" % str(control / 'executed')
            read_fd, write_fd = os.pipe()
            pid = os.fork()
            if pid == 0:
                try:
                    os.close(read_fd)
                    os.setgroups([])
                    os.setgid(65534)
                    os.setuid(65534)
                    outcomes = {}
                    def attempt(name, action):
                        try:
                            action()
                        except PermissionError:
                            outcomes[name] = 'denied'
                        except OSError as exc:
                            outcomes[name] = 'error:' + str(exc.errno)
                        else:
                            outcomes[name] = 'allowed'
                    attempt('overwrite', lambda: module.write_text(attacker_code))
                    attempt('create', lambda: (trusted / 'evil.py').write_text(attacker_code))
                    staged = control / 'staged.py'
                    staged.write_text(attacker_code)
                    attempt('replace', lambda: os.replace(staged, module))
                    attempt('control_overwrite', lambda: control_module.write_text(attacker_code))
                    attempt('control_create', lambda: (control / 'new.py').write_text(attacker_code))
                    staged2 = control / 'staged2.py'
                    staged2.write_text(attacker_code)
                    attempt('control_replace', lambda: os.replace(staged2, control_module))
                    os.write(write_fd, json.dumps(outcomes).encode())
                finally:
                    os._exit(0)
            os.close(write_fd)
            outcome = json.loads(os.read(read_fd, 4096))
            os.close(read_fd)
            _, child_status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(child_status), 0)
            self.assertEqual(outcome, {'overwrite': 'denied', 'create': 'denied',
                                      'replace': 'denied', 'control_overwrite': 'allowed',
                                      'control_create': 'allowed', 'control_replace': 'allowed'})
            registry = mr.Registry()
            mr.load_extensions(registry, trusted)
            self.assertIn(('vpn', 'client', 'add'), registry.commands)
            self.assertFalse((control / 'executed').exists())
            with self.assertRaises(PermissionError):
                mr.load_extensions(mr.Registry(), control)
            self.assertFalse((control / 'executed').exists())
            with self.assertRaises(ValueError):
                mr.load_extensions(registry, trusted)
            os.chown(module, 65534, 65534)
            with self.assertRaises(PermissionError):
                mr.load_extensions(mr.Registry(), trusted)
            os.chown(module, 0, 0)
            module.chmod(0o666)
            with self.assertRaises(PermissionError):
                mr.load_extensions(mr.Registry(), trusted)
            module.unlink()
            module.symlink_to('/etc/passwd')
            with self.assertRaises(OSError):
                mr.load_extensions(mr.Registry(), trusted)
            module.unlink()
            trusted.chmod(0o777)
            with self.assertRaises(PermissionError):
                mr.load_extensions(mr.Registry(), trusted)
            trusted.chmod(0o755)


@unittest.skipUnless(os.environ.get('TURNKEY_APP_SOURCES'), 'set TURNKEY_APP_SOURCES for source contract checks')
class SourceContractTests(unittest.TestCase):
    """Lock the fixture assumptions to the inspected app backend sources."""
    def test_wireguard_mysql_and_game_contracts(self):
        import hashlib
        base = Path(os.environ['TURNKEY_APP_SOURCES'])
        paths = {
            'wireguard': ('wireguard/overlay/usr/local/bin/wireguard-addclient', 'a9b35318d0918ca6cdc54c7cf85ae3f8a124ba3ebc846671ed6374cd452e97cf'),
            'mysql': ('mysql/overlay/usr/local/bin/turnkey-mysql-ssl', 'ed36fa407db7b43ce78c56941bea0928d4c43692a71aa260e3c99afd61da8877'),
            'game': ('gameserver/overlay/usr/local/bin/gameserver-init', '57e69d751f7d1159bffdd8bae3ab3a69d9dfd09a1bcbcfa60f71d29bf55bc2e7'),
        }
        sources = {}
        for name, (path, digest) in paths.items():
            data = (base / path).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest, name + ' backend changed; reassess fixture contract')
            sources[name] = data.decode()
        self.assertIn("parser.add_argument('client_name'", sources['wireguard'])
        self.assertIn("default='0.0.0.0/0'", sources['wireguard'])
        self.assertIn("client_conf = f'/etc/wireguard/clients/{client_name}.conf'", sources['wireguard'])
        self.assertIn('echo 10', sources['mysql'])
        self.assertIn('echo "False"', sources['mysql'])
        self.assertIn('if [ -n "$GAME" ]', sources['game'])
        self.assertIn('skipping install.', sources['game'])
        self.assertLess(sources['game'].index('touch "/etc/gameserver/installation.done"'), sources['game'].index('systemctl enable gameserver'))


if __name__ == '__main__':
    unittest.main()
