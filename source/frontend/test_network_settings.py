"""Settings > Network configuration pages: overview, DHCP/static per interface, typing
addresses with the number keys, save and apply."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_frontend  # noqa: F401  (registers the controller module as 'frontend')
import frontend
from network_settings import NetworkSettings, ip_text


class FakeTool:
    def __init__(self, settings_file):
        self.settings_file, self.calls = settings_file, []

    def __call__(self, *args, data=None, timeout=20):
        self.calls.append((args, data))
        if args[0] == 'status':
            return {'dns': ['192.168.1.1'],
                    'ethernet': {'mode': 'dhcp', 'link': True, 'address': '192.168.1.100', 'prefix': 24,
                                 'gateway': '192.168.1.1'},
                    'wifi': {'mode': 'dhcp', 'link': False, 'address': '', 'prefix': 0, 'gateway': ''}}
        if args[0] == 'set':
            value = json.loads(data)
            eth = value.get('ethernet', {})
            if eth.get('mode') == 'static' and eth.get('gateway') == '10.0.0.1':
                return {'ok': False, 'message': 'Gateway must be another address on the same network as 192.168.1.50'}
            self.settings_file.write_text(json.dumps(value))
            return {'ok': True, 'settings': value}
        return {'ok': True}


class NetworkPageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name)/'network.json'
        self.tool = FakeTool(self.file)
        self.applied = []
        self.menu = frontend.Menu(None)
        self.menu.network_settings = NetworkSettings(self.tool, lambda name: self.applied.append(name) or True,
                                                     self.file)
        self.menu.wifi_settings.hardware = lambda: True
        self.menu.wifi_settings.state = lambda: {'configured': True, 'enabled': True, 'ssid': 'Home', 'state': 'connected',
                                                 'ip': '', 'rssi': None, 'message': ''}

    def keys(self, *cmds):
        for c in cmds:
            self.menu.command(c)

    def open_network(self):
        self.menu.selection = 4
        self.keys('OK')                                  # Home -> Settings
        self.assertEqual(self.menu.items[2], ('Network configuration', 'network'))
        self.menu.selection = 2
        self.keys('OK')
        self.assertEqual(self.menu.page, 'network')

    def test_settings_lists_network_configuration_instead_of_wifi(self):
        self.menu.selection = 4
        self.keys('OK')
        labels = [x[1] for x in self.menu.items]
        self.assertIn('network', labels)
        self.assertNotIn('wifi', labels)

    def test_overview_shows_ethernet_wifi_and_dns(self):
        self.open_network()
        rows = [x[0] for x in self.menu.items]
        self.assertEqual(rows[0], 'Ethernet: 192.168.1.100 (automatic)')
        self.assertEqual(rows[1], 'Wi-Fi network: Home')
        self.assertEqual(rows[2], 'Wi-Fi address: Not connected (automatic)')
        self.assertIn('192.168.1.1', self.menu.message)
        self.menu.selection = 1
        self.keys('OK')
        self.assertEqual(self.menu.page, 'wifi')        # the old Wi-Fi page, one level down
        self.keys('BACK')
        self.assertEqual(self.menu.page, 'network')

    def test_static_ethernet_prefilled_typed_saved_and_applied(self):
        self.open_network()
        self.keys('OK')                                  # Ethernet
        self.assertEqual(self.menu.page, 'net-iface')
        self.assertEqual(self.menu.items[0][0], 'Addressing: Automatic (DHCP)')
        self.keys('OK')                                  # -> static, from the current lease
        rows = [x[0] for x in self.menu.items]
        self.assertEqual(rows[:4], ['Addressing: Manual (static)', 'IP address: 192.168.1.100',
                                    'Subnet mask: 255.255.255.0', 'Gateway: 192.168.1.1'])
        self.keys('DOWN', 'OK')                          # edit the IP address
        self.assertEqual(self.menu.page, 'net-edit')
        self.assertEqual(self.menu.items[0][0], '192.168.1.100')
        self.keys('LEFT', 'LEFT', 'LEFT', 'D5', 'D0')
        self.assertEqual(self.menu.items[0][0], '192.168.1.50_')
        self.keys('OK')
        self.assertEqual(self.menu.page, 'net-iface')
        self.assertEqual(self.menu.items[1][0], 'IP address: 192.168.1.50')
        self.assertIn('Not saved yet', self.menu.message)
        self.menu.selection = len(self.menu.items) - 1
        self.keys('OK')                                  # Save and apply
        saved = json.loads(self.file.read_text())
        self.assertEqual(saved['ethernet']['address'], '192.168.1.50')
        self.assertEqual(saved['ethernet']['mode'], 'static')
        self.assertEqual(self.applied, ['ethernet'])
        self.assertIn('reconnect at the new address', self.menu.message)

    def test_rejected_settings_are_explained_and_not_applied(self):
        self.open_network()
        self.keys('OK', 'OK')                            # Ethernet, static
        self.keys('DOWN', 'DOWN', 'DOWN', 'OK')          # Gateway
        self.keys('LEFT', 'LEFT', 'LEFT', 'LEFT', 'LEFT', 'LEFT', 'LEFT', 'LEFT', 'LEFT', 'LEFT', 'LEFT')
        self.keys('D1', 'D0', 'RIGHT', 'D0', 'RIGHT', 'D0', 'RIGHT', 'D1', 'OK')
        self.assertEqual(self.menu.items[3][0], 'Gateway: 10.0.0.1')
        self.menu.selection = len(self.menu.items) - 1
        self.keys('OK')
        self.assertIn('same network', self.menu.message)
        self.assertEqual(self.applied, [])

    def test_editor_cancel_and_incomplete_address(self):
        self.open_network()
        self.keys('OK', 'OK', 'DOWN', 'OK')
        self.keys('LEFT', 'LEFT', 'LEFT', 'LEFT', 'OK')   # '192.168.1' is incomplete
        self.assertEqual(self.menu.page, 'net-edit')
        self.assertIn('all four parts', self.menu.message)
        self.keys('BACK')
        self.assertEqual(self.menu.page, 'net-iface')
        self.assertEqual(self.menu.items[1][0], 'IP address: 192.168.1.100')   # unchanged

    def test_custom_dns_with_dhcp_and_empty_means_automatic(self):
        self.open_network()
        self.keys('OK')                                  # Ethernet (DHCP)
        self.menu.selection = 1                          # DNS server 1
        self.assertEqual(self.menu.items[1][0], 'DNS server 1: Automatic')
        self.keys('OK', 'D1', 'RIGHT', 'D1', 'RIGHT', 'D1', 'RIGHT', 'D1', 'OK')
        self.assertEqual(self.menu.items[1][0], 'DNS server 1: 1.1.1.1')
        self.menu.selection = len(self.menu.items) - 1
        self.keys('OK')
        self.assertEqual(json.loads(self.file.read_text())['ethernet'], {'mode': 'dhcp', 'dns': ['1.1.1.1']})

    def test_three_digit_parts_move_on_and_stay_in_range(self):
        self.assertEqual(ip_text([]), '_')
        page = NetworkSettings(self.tool, lambda n: True, self.file)
        page.draft = {'name': 'ethernet', 'value': {'mode': 'static'}, 'changed': False}
        page.editing = {'field': 'address', 'parts': []}
        self.menu.page = 'net-edit'
        for key in ('D1', 'D9', 'D2', 'D1', 'D6', 'D8'):
            page.edit_key(self.menu, key)
        self.assertEqual(page.editing['parts'], ['192', '168', ''])
        for key in ('D2', 'D5', 'D9'):
            page.edit_key(self.menu, key)
        self.assertEqual(page.editing['parts'], ['192', '168', '25'])   # 259 is out of range
        self.assertIn('0 to 255', self.menu.message)


if __name__ == '__main__':
    unittest.main()
