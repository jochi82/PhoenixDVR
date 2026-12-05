"""phoenix-network: settings validation, static addresses through the DHCP event scripts,
custom DNS, boot start-up and the Wi-Fi daemon's use of the same settings."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SBIN = ROOT/'source/boot/rootfs/usr/local/sbin'


def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, str(SBIN/filename))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


net = load('phoenix_network', 'phoenix-network')


class Result:
    def __init__(self, returncode=0, stdout=''):
        self.returncode, self.stdout = returncode, stdout


class ValidationTests(unittest.TestCase):
    def test_defaults_are_dhcp(self):
        self.assertEqual(net.valid_settings({}), {'version': 1, 'ethernet': {'mode': 'dhcp', 'dns': []},
                                                  'wifi': {'mode': 'dhcp', 'dns': []}})

    def test_static_is_normalised_and_dns_defaults_to_gateway(self):
        value = net.valid_interface({'mode': 'static', 'address': '192.168.1.50', 'netmask': '255.255.255.0',
                                     'gateway': '192.168.1.1'})
        self.assertEqual(value, {'mode': 'static', 'address': '192.168.1.50', 'netmask': '255.255.255.0', 'prefix': 24,
                                 'gateway': '192.168.1.1', 'dns': ['192.168.1.1']})
        value = net.valid_interface({'mode': 'static', 'address': '10.1.2.3', 'prefix': 16, 'gateway': '10.1.0.1',
                                     'dns': '1.1.1.1, 8.8.8.8'})
        self.assertEqual((value['netmask'], value['dns']), ('255.255.0.0', ['1.1.1.1', '8.8.8.8']))

    def test_bad_values_are_rejected_with_readable_messages(self):
        base = {'mode': 'static', 'address': '192.168.1.50', 'netmask': '255.255.255.0', 'gateway': '192.168.1.1'}
        cases = [({'address': '192.168.1.256'}, 'four numbers'),
                 ({'address': '192.168.1.0'}, 'cannot be used'),
                 ({'address': '192.168.1.255'}, 'cannot be used'),
                 ({'netmask': '255.0.255.0'}, 'not valid'),
                 ({'netmask': '255.255.255.255'}, 'between'),
                 ({'gateway': '10.0.0.1'}, 'same network'),
                 ({'gateway': '192.168.1.50'}, 'same network'),
                 ({'dns': ['1.1.1.1', '8.8.8.8', '9.9.9.9', '8.8.4.4']}, 'Up to 3'),
                 ({'dns': ['127.0.0.1']}, 'cannot be used'),
                 ({'mode': 'manual'}, 'automatic')]
        for change, message in cases:
            with self.subTest(change=change):
                with self.assertRaisesRegex(ValueError, message):
                    net.valid_interface(dict(base, **change))

    def test_both_static_must_not_clash(self):
        eth = {'mode': 'static', 'address': '192.168.1.50', 'netmask': '255.255.255.0', 'gateway': '192.168.1.1'}
        with self.assertRaisesRegex(ValueError, 'different IP'):
            net.valid_settings({'ethernet': eth, 'wifi': eth})
        with self.assertRaisesRegex(ValueError, 'same gateway'):
            net.valid_settings({'ethernet': eth, 'wifi': dict(eth, address='192.168.1.51', gateway='192.168.1.2')})

    def test_save_and_load_round_trip_and_bad_file_means_dhcp(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'settings/network.json'
            saved = net.save_settings({'wifi': {'mode': 'static', 'address': '198.51.100.20', 'netmask': '255.255.255.0',
                                                'gateway': '198.51.100.1'}}, path)
            self.assertEqual(net.load_settings(path), saved)
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)
            path.write_text('{broken')
            self.assertEqual(net.load_settings(path)['wifi']['mode'], 'dhcp')

    def test_custom_dns_only_for_dhcp(self):
        settings = net.valid_settings({'ethernet': {'mode': 'dhcp', 'dns': ['1.1.1.1', '9.9.9.9']},
                                       'wifi': {'mode': 'static', 'address': '198.51.100.20', 'netmask': '255.255.255.0',
                                                'gateway': '198.51.100.1'}})
        self.assertEqual(net.custom_dns('ethernet', settings), '1.1.1.1 9.9.9.9')
        self.assertEqual(net.custom_dns('wifi', settings), '')


class ApplyTests(unittest.TestCase):
    def test_static_ethernet_runs_the_event_script_as_a_lease(self):
        calls = []

        def run(args, **kwargs):
            calls.append((args, kwargs.get('env')))
            return Result()
        settings = net.valid_settings({'ethernet': {'mode': 'static', 'address': '192.168.1.50', 'netmask': '255.255.255.0',
                                                    'gateway': '192.168.1.1', 'dns': ['1.1.1.1']}})
        with patch('builtins.print'):
            self.assertEqual(net.ethernet_start(settings, run=run, popen=None), 0)
        args, env = calls[-1]
        self.assertEqual(args, [net.ETH_DHCP_SCRIPT, 'bound'])
        self.assertEqual((env['interface'], env['ip'], env['subnet'], env['mask'], env['router'], env['dns'],
                          env['broadcast']),
                         ('eth0', '192.168.1.50', '255.255.255.0', '24', '192.168.1.1', '1.1.1.1', '192.168.1.255'))
        self.assertEqual(calls[0][0], ['ip', 'addr', 'flush', 'dev', 'eth0'])

    def test_dhcp_ethernet_starts_the_background_client(self):
        started = []
        with tempfile.TemporaryDirectory() as d, patch.object(net, 'ETH_LOG', Path(d)/'udhcpc.log'),                 patch('builtins.print'):
            net.ethernet_start(net.valid_settings({}), run=None, popen=lambda args, **k: started.append(args))
        self.assertEqual(started[0][:4], ['udhcpc', '-i', 'eth0', '-s'])
        self.assertIn(str(net.ETH_PIDFILE), started[0])

    def test_cli_set_rejects_with_message(self):
        with tempfile.TemporaryDirectory() as d, patch.object(net, 'SETTINGS', Path(d)/'network.json'), \
                patch('sys.stdin') as stdin, patch('builtins.print') as out:
            stdin.read.return_value = json.dumps({'ethernet': {'mode': 'static', 'address': 'x'}})
            self.assertEqual(net.main(['phoenix-network', 'set']), 1)
            self.assertIn('four numbers', out.call_args[0][0])
            stdin.read.return_value = json.dumps({'ethernet': {'mode': 'dhcp', 'dns': ['1.1.1.1']}})
            self.assertEqual(net.main(['phoenix-network', 'set']), 0)
            self.assertEqual(json.loads((Path(d)/'network.json').read_text())['ethernet']['dns'], ['1.1.1.1'])


class ScriptTests(unittest.TestCase):
    def test_scripts_parse_and_use_the_tool(self):
        for name in ('network-start', 'phoenix-dhcp-event', 'phoenix-wifi-dhcp'):
            self.assertEqual(subprocess.run(['sh', '-n', str(SBIN/name)]).returncode, 0, name)
        self.assertIn('phoenix-network ethernet-start', (SBIN/'network-start').read_text())
        self.assertIn('phoenix-network dns ethernet', (SBIN/'phoenix-dhcp-event').read_text())
        self.assertIn('phoenix-network dns wifi', (SBIN/'phoenix-wifi-dhcp').read_text())

    def test_display_starts_before_the_network(self):
        start = (SBIN/'network-start').read_text()
        self.assertLess(start.index('nexus-display-autostart'), start.index('persistent-settings'))
        self.assertLess(start.index('nexus-display-autostart'), start.index('ethernet-start'))
        self.assertNotIn('sleep 15', (SBIN/'nexus-display-start').read_text())
        self.assertNotIn('tvheadend-status', (SBIN/'ui-autostart').read_text())

    def test_wifi_daemon_uses_a_static_address(self):
        wifi = load('phoenix_wifi_net', 'phoenix-wifi')
        calls = []
        radio = wifi.Radio(run=lambda args, **k: calls.append((args, k.get('env'))) or Result(),
                           popen=lambda *a, **k: self.fail('no DHCP client for a static address'))
        static = net.valid_interface({'mode': 'static', 'address': '198.51.100.20', 'netmask': '255.255.255.0',
                                      'gateway': '198.51.100.1'}, 'wifi')
        with patch.object(wifi, 'network_settings', lambda name: static):
            radio.start_dhcp()
        self.assertEqual(calls[0][0], [wifi.DHCP_SCRIPT, 'bound'])
        self.assertEqual((calls[0][1]['interface'], calls[0][1]['ip']), ('wlan0', '198.51.100.20'))


if __name__ == '__main__':
    unittest.main()
