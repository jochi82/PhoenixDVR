import hashlib
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SBIN = ROOT/'source/boot/rootfs/usr/local/sbin'
loader = importlib.machinery.SourceFileLoader('phoenix_wifi', str(SBIN/'phoenix-wifi'))
spec = importlib.util.spec_from_loader(loader.name, loader)
wifi = importlib.util.module_from_spec(spec)
loader.exec_module(wifi)


class Recorder:
    """Stands in for subprocess.run; answers wl/ip queries."""

    def __init__(self, answers=None):
        self.calls, self.answers = [], answers or {}

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        key = ' '.join(argv[3:]) if argv and argv[0].endswith('/wl') else ' '.join(argv)
        return SimpleNamespace(returncode=0, stdout=self.answers.get(key, ''), stderr='')

    def wl_calls(self):
        return [c[3:] for c in self.calls if c[0].endswith('/wl')]


class SettingsTests(unittest.TestCase):
    def test_validation(self):
        ok = wifi.valid_settings({'ssid': 'Home', 'psk': 'secret-passphrase'})
        self.assertEqual((ok['security'], ok['cipher'], ok['enabled']), ('wpa2', 'aes', True))
        self.assertEqual(wifi.valid_settings({'ssid': 'Cafe', 'security': 'open', 'psk': 'x'})['psk'], '')
        self.assertTrue(wifi.valid_settings({'ssid': 'H', 'psk': 'a' * 64}))
        for bad in ({'ssid': '', 'psk': '12345678'}, {'ssid': 'x' * 33, 'psk': '12345678'},
                    {'ssid': 'Home', 'psk': 'short'}, {'ssid': 'Home', 'psk': 'x' * 64},
                    {'ssid': 'Ho\nme', 'psk': '12345678'}, {'ssid': 'Home', 'psk': '1234\n5678'},
                    {'ssid': 'Home', 'psk': '12345678', 'security': 'wep'}, 'nope'):
            with self.assertRaises(ValueError):
                wifi.valid_settings(bad)

    def test_save_is_private_and_load_round_trips(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'settings/wifi.json'
            wifi.save_settings({'ssid': 'Home', 'psk': 'secret-passphrase'}, path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(wifi.load_settings(path)['ssid'], 'Home')
            path.write_text('{broken')
            self.assertIsNone(wifi.load_settings(path))

    def test_stock_settings_file(self):
        text = 'ssid=My Network\r\npasswd=pa ss=word1\r\nauthmode=WPA2-PSK\r\nencrypttype=AES\r\nprim_channel=36\r\n'
        s = wifi.parse_stock_settings(text)
        self.assertEqual((s['ssid'], s['psk'], s['security'], s['cipher'], s['source']),
                         ('My Network', 'pa ss=word1', 'wpa2', 'aes', 'stock'))
        self.assertEqual(wifi.parse_stock_settings('ssid=Old\npasswd=12345678\nauthmode=WPA-PSK\nencrypttype=TKIP\n')
                         ['security'], 'wpa')
        self.assertEqual(wifi.parse_stock_settings('ssid=Open\nauthmode=OPEN\n')['security'], 'open')
        for bad in ('passwd=12345678\n', 'ssid=W\npasswd=12345\nauthmode=WEP\n'):
            with self.assertRaises(ValueError):
                wifi.parse_stock_settings(bad)

    def test_stock_settings_mounted_read_only_and_unmounted(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if argv[0] == 'mount':
                Path(argv[-1], wifi.STOCK_SETTINGS_NAME).write_text('ssid=Home\npasswd=12345678\n')
            return SimpleNamespace(returncode=0)
        self.assertEqual(wifi.read_stock_settings('/dev/test', run=run)['ssid'], 'Home')
        self.assertEqual(calls[0][:5], ['mount', '-t', 'ext4', '-o', 'ro,noload'])
        self.assertEqual(calls[-1][0], 'umount')


class FilesTests(unittest.TestCase):
    def test_prepare_copies_only_verified_files(self):
        with tempfile.TemporaryDirectory() as d:
            capture, target = Path(d)/'capture', Path(d)/'opt/wifi'
            capture.mkdir()
            files = {}
            for name in ('wl_pcie.ko', 'wl', 'nvram_iton.txt', 'nvram_wnc.txt'):
                data = name.encode() * 3
                (capture/name).write_bytes(data)
                files[name] = hashlib.sha256(data).hexdigest()
            (capture/'nvram_wnc.txt').write_bytes(b'tampered')
            with patch.dict(wifi.STOCK_FILES, files, clear=True):
                self.assertEqual(wifi.prepare_files(capture, target), ['nvram_wnc.txt'])
                self.assertTrue(stat.S_IMODE((target/'wl').stat().st_mode) & 0o100)
                self.assertFalse((target/'nvram_wnc.txt').exists())
                (capture/'wl').unlink()                       # already in place: not needed again
                self.assertEqual(wifi.prepare_files(capture, target), ['nvram_wnc.txt'])

    def test_hardware_detection_and_vendor(self):
        with tempfile.TemporaryDirectory() as d:
            dev = Path(d)/'0000:01:00.0'; dev.mkdir()
            (dev/'vendor').write_text('0x14e4\n'); (dev/'device').write_text('0x43a0\n')
            self.assertTrue(wifi.hardware_present(Path(d)))
            (dev/'device').write_text('0x7439\n')
            self.assertFalse(wifi.hardware_present(Path(d)))
            nvram = Path(d)/'nvram'
            nvram.write_bytes(b'\0RUNLEVEL=1\0WIFI_VENDOR=WNC\0')
            self.assertEqual(wifi.wifi_vendor(nvram), 'wnc')
            nvram.write_bytes(b'WIFI_VENDOR=ITON')
            self.assertEqual(wifi.wifi_vendor(nvram), 'iton')
            self.assertEqual(wifi.wifi_vendor(Path(d)/'missing'), 'iton')


class RadioTests(unittest.TestCase):
    def test_station_sequence_and_wpa2_join(self):
        run = Recorder({'rdvar macaddr': 'BC:14:EF:E4:85:21\n'})
        radio = wifi.Radio(run=run, wl='/opt/wifi/wl')
        settings = wifi.valid_settings({'ssid': 'Home Net', 'psk': 'pa$$ word;rm -rf'})
        radio.configure(settings)
        radio.join(settings)
        self.assertIn(['ip', 'link', 'set', 'wlan0', 'address', 'bc:14:ef:e4:85:21'], run.calls)
        wl = run.wl_calls()
        self.assertEqual(wl[:5], [['rdvar', 'macaddr'], ['spect', '0'], ['mpc', '0'], ['country', 'AU'], ['up']])
        self.assertEqual(wl[5:11], [['down'], ['apsta', '0'], ['ap', '0'], ['txchain', '7'], ['rxchain', '7'], ['up']])
        self.assertEqual(wl[11:], [['sup_wpa', '1'], ['wsec', '4'], ['set_pmk', 'pa$$ word;rm -rf'],
                                   ['join', 'Home Net', 'amode', 'wpa2psk']])
        self.assertTrue(all(c[:3] == ['/opt/wifi/wl', '-i', 'wlan0'] for c in run.calls if c[0].endswith('/wl')))

    def test_open_join_and_association(self):
        run = Recorder({'bssid': '00:00:00:00:00:00\n'})
        radio = wifi.Radio(run=run, wl='/opt/wifi/wl')
        radio.join(wifi.valid_settings({'ssid': 'Cafe', 'security': 'open'}))
        self.assertEqual(run.wl_calls(), [['sup_wpa', '0'], ['wsec', '0'], ['join', 'Cafe']])
        self.assertFalse(radio.associated())
        run.answers['bssid'] = 'C4:3D:C7:12:34:56\n'
        self.assertTrue(radio.associated())
        run.answers['rssi'] = '-61\n'
        self.assertEqual(radio.rssi(), -61)


class EthernetFirstTests(unittest.TestCase):
    def run_with(self, routes):
        return Recorder({'ip route show default': routes})

    def test_unplugged_cable_hands_default_route_to_wifi(self):
        run = self.run_with('default via 192.168.1.1 dev eth0  metric 202\ndefault via 198.51.100.1 dev wlan0  metric 600\n')
        with patch.object(wifi, 'use_wifi_dns') as dns:
            self.assertEqual(wifi.ethernet_first(run, eth_carrier=False), 'wifi')
        self.assertIn(['ip', 'route', 'del', 'default', 'dev', 'eth0'], run.calls)
        dns.assert_called_once()
        run = self.run_with('default via 192.168.1.1 dev eth0  metric 202\n')
        self.assertIsNone(wifi.ethernet_first(run, eth_carrier=True))

    def test_cable_back_renews_ethernet_lease(self):
        run = self.run_with('default via 198.51.100.1 dev wlan0  metric 600\n')
        with patch.object(wifi.Path, 'read_text', return_value='4242\n'), patch.object(wifi.os, 'kill') as kill:
            self.assertEqual(wifi.ethernet_first(run, eth_carrier=True), 'ethernet')
        kill.assert_called_once_with(4242, wifi.signal.SIGUSR1)


class CommandTests(unittest.TestCase):
    def test_set_from_installer_and_status_never_shows_password(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'wifi.json'
            out = io.StringIO()
            with patch.object(wifi, 'SETTINGS', path), patch.object(wifi, 'STATUS', Path(d)/'status.json'), \
                    patch('sys.stdin', io.StringIO(json.dumps({'ssid': 'Home', 'psk': 'secret-passphrase'}))), \
                    patch('sys.stdout', out), patch.object(wifi, 'hardware_present', return_value=True):
                self.assertEqual(wifi.main(['phoenix-wifi', 'set']), 0)
                self.assertEqual(wifi.load_settings(path)['source'], 'installer')
                self.assertEqual(wifi.main(['phoenix-wifi', 'disable']), 0)
                self.assertFalse(wifi.load_settings(path)['enabled'])
                self.assertEqual(wifi.main(['phoenix-wifi', 'status']), 0)
            self.assertNotIn('secret-passphrase', out.getvalue())
            status = json.loads(out.getvalue().strip().splitlines()[-1])
            self.assertEqual((status['state'], status['ssid'], status['enabled']), ('off', 'Home', False))

    def test_bad_input_is_reported_not_raised(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d, patch.object(wifi, 'SETTINGS', Path(d)/'wifi.json'), \
                patch('sys.stdin', io.StringIO('{"ssid": "Home", "psk": "short"}')), patch('sys.stdout', out):
            self.assertEqual(wifi.main(['phoenix-wifi', 'set']), 1)
        self.assertIn('8 to 63', out.getvalue())


class ScriptTests(unittest.TestCase):
    def test_dhcp_script_uses_wifi_metric_and_never_replaces_ethernet_dns(self):
        code = (SBIN/'phoenix-wifi-dhcp').read_text()
        self.assertIn('metric 600', code)
        self.assertIn("grep -q 'dev eth0'", code)
        self.assertEqual(subprocess.run(['sh', '-n', str(SBIN/'phoenix-wifi-dhcp')]).returncode, 0)

    def test_boot_and_shutdown_order(self):
        start = (SBIN/'network-start').read_text()
        self.assertLess(start.index('nexus-display-autostart'), start.index('phoenix-wifi daemon'))
        stop = (SBIN/'data-stop').read_text()
        self.assertLess(stop.index('phoenix-wifi stop'), stop.index('nexus-display-stop'))
        init = (ROOT/'source/boot/hdd/alpine-init').read_text()
        self.assertLess(init.index('stock-wifi'), init.rindex('switch_root'))


if __name__ == '__main__':
    unittest.main()
