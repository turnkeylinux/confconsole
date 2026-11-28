"""Choose a reachable default interface for the main services screen."""
import json
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import confconsole


class DefaultRouteTests(unittest.TestCase):
    def select(self, *, configured=None, interfaces=('docker0', 'eth0'),
               addresses=None, routes=None, ipv6=None):
        addresses = addresses or {'docker0': '172.17.0.1', 'eth0': '10.77.20.142'}
        routes = routes or {'-4': [], '-6': []}
        ipv6 = ipv6 or {}

        def run(command, **_kwargs):
            result = routes.get(command[2], [])
            if isinstance(result, Exception):
                raise result
            return subprocess.CompletedProcess(command, 0, json.dumps(result), '')

        with patch.object(confconsole.conf, 'Conf', return_value=SimpleNamespace(default_nic=configured)), \
             patch.object(confconsole.netinfo, 'get_ifnames', return_value=list(interfaces)), \
             patch.object(confconsole.ifutil, 'get_ipconf', side_effect=lambda name: (addresses.get(name), None, None, [])), \
             patch.object(confconsole.ifutil, 'get_ipv6conf', side_effect=lambda name: (ipv6.get(name), '64' if name in ipv6 else None)), \
             patch.object(confconsole.subprocess, 'run', side_effect=run):
            return confconsole.TurnkeyConsole._get_default_nic()

    def test_prefers_default_route_over_docker_bridge(self):
        self.assertEqual(self.select(routes={'-4': [{'dev': 'eth0'}]}), 'eth0')

    def test_explicit_interface_wins_over_route(self):
        self.assertEqual(self.select(configured='docker0', routes={'-4': [{'dev': 'eth0'}]}), 'docker0')

    def test_outward_bridge_is_eligible(self):
        self.assertEqual(self.select(interfaces=('br0',), addresses={'br0': '10.0.0.5'},
                                     routes={'-4': [{'dev': 'br0'}]}), 'br0')

    def test_lowest_metric_usable_route_wins(self):
        routes = {'-4': [{'dev': 'docker0', 'metric': 100}, {'dev': 'eth0', 'metric': 10}]}
        self.assertEqual(self.select(routes=routes), 'eth0')

    def test_route_without_usable_address_falls_back(self):
        self.assertEqual(self.select(routes={'-4': [{'dev': 'missing'}]}), 'docker0')

    def test_missing_route_command_falls_back(self):
        self.assertEqual(self.select(routes={'-4': FileNotFoundError(), '-6': FileNotFoundError()}), 'docker0')

    def test_ipv6_only_default_route_is_considered(self):
        self.assertEqual(self.select(interfaces=('eth0',), addresses={'eth0': None},
                                     ipv6={'eth0': '2001:db8::10'},
                                     routes={'-6': [{'dev': 'eth0'}]}), 'eth0')

    def test_ipv6_default_route_beats_ipv4_docker_bridge(self):
        addresses = {'docker0': '172.17.0.1', 'eth0': None}
        self.assertEqual(self.select(addresses=addresses, ipv6={'eth0': '2001:db8::10'},
                                     routes={'-4': [], '-6': [{'dev': 'eth0'}]}), 'eth0')
        text = self.screen_text(['docker0', 'eth0'], addresses, 'eth0',
                                ipv6={'eth0': '2001:db8::10'})
        self.assertIn('https://[2001:db8::10]', text)
        self.assertNotIn('172.17.0.1', text)

    def screen_text(self, interfaces, addresses, route, public_ip=None, ipv6=None):
        ui = confconsole.TurnkeyConsole.__new__(confconsole.TurnkeyConsole)
        ui.advanced_enabled = True
        ui.appname = 'ownCloud'
        ui.console = Mock()
        ui.console.actionbox.return_value = 'cancel'
        ui._get_public_ipaddr = Mock(return_value=public_ip)
        ui.main_hub_state = Mock(return_value={'connection_status': 'disconnected'})
        ui.main_dns_hostname = Mock(return_value='')

        def run(command, **_kwargs):
            has_route = command[0] == 'ip' and (command[2] != '-4' or addresses.get(route))
            output = json.dumps([{'dev': route}] if has_route else []) if command[0] == 'ip' else ''
            return subprocess.CompletedProcess(command, 0, output, '')

        with patch.object(confconsole.conf, 'Conf', return_value=SimpleNamespace(default_nic=None)), \
             patch.object(confconsole.netinfo, 'get_ifnames', return_value=interfaces), \
             patch.object(confconsole.netinfo, 'get_hostname', return_value='owncloud'), \
             patch.object(confconsole.ifutil, 'get_ipconf', side_effect=lambda name: (addresses.get(name), None, None, [])), \
             patch.object(confconsole.ifutil, 'get_ipv6conf', side_effect=lambda name: (ipv6.get(name), '64') if ipv6 and name in ipv6 else (None, None)), \
             patch.object(confconsole.subprocess, 'run', side_effect=run), \
             patch.object(confconsole, 'security_updates_status', return_value='Checked today'), \
             patch.object(confconsole, 'notification_recipient', return_value=''):
            ui.usage()
        return ui.console.actionbox.call_args.args[1]

    def test_services_screen_advertises_route_address(self):
        text = self.screen_text(['docker0', 'eth0'],
                                {'docker0': '172.17.0.1', 'eth0': '10.77.20.142'}, 'eth0')
        self.assertIn('https://10.77.20.142', text)
        self.assertNotIn('172.17.0.1', text)

    def test_services_screen_accepts_outward_bridge_as_only_interface(self):
        text = self.screen_text(['br0'], {'br0': '10.0.0.5'}, 'br0')
        self.assertIn('https://10.0.0.5', text)

    def test_services_screen_keeps_public_address_override(self):
        text = self.screen_text(['eth0'], {'eth0': '10.0.0.5'}, 'eth0', '198.51.100.7')
        self.assertIn('https://198.51.100.7', text)

    def test_services_screen_exposes_ipv6_address_on_ipv6_only_interface(self):
        text = self.screen_text(['eth0'], {'eth0': None}, 'eth0',
                                ipv6={'eth0': '2001:db8::10'})
        self.assertIn('IPv6 Web:  https://[2001:db8::10]', text)


if __name__ == '__main__':
    unittest.main()
