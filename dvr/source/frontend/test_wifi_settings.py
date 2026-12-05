import json
import tempfile
import unittest
from pathlib import Path

import test_frontend  # noqa: F401  (registers the controller module as 'frontend')
from frontend import Menu
from wifi_settings import WifiSettings


class WifiPageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        self.devices = d/'pci'; (self.devices/'0000:01:00.0').mkdir(parents=True)
        (self.devices/'0000:01:00.0/vendor').write_text('0x14e4\n')
        (self.devices/'0000:01:00.0/device').write_text('0x43a0\n')
        self.status, self.settings = d/'status.json', d/'wifi.json'
        self.calls = []

        def tool(*args, timeout=60):
            self.calls.append(args)
            if args[0] == 'import-stock':
                self.settings.write_text(json.dumps({'ssid': 'Home', 'psk': 'secret-passphrase', 'enabled': True}))
                return {'ok': True, 'ssid': 'Home'}
            return {'ok': True}
        self.page = WifiSettings(self.status, self.settings, self.devices, tool)
        self.menu = Menu(None)
        self.menu.wifi_settings = self.page
        self.menu.enter('settings')
        self.menu.enter('wifi')     # Settings > Network configuration > Wi-Fi network

    def rows(self):
        return [r[0] for r in self.menu.items]

    def test_not_set_up_then_import_old_firmware_network(self):
        self.assertEqual(self.menu.page, 'wifi')
        self.assertEqual(self.rows(), ['Status: Not set up', 'Use the Wi-Fi saved by the old firmware'])
        self.menu.selection = 1
        self.menu.command('OK')
        self.assertEqual(self.calls, [('import-stock',), ('restart',)])
        self.assertIn('Connecting to Home', self.menu.message)
        self.status.write_text(json.dumps({'state': 'connected', 'ip': '198.51.100.226', 'rssi': -61}))
        self.menu.refresh()
        self.assertEqual(self.rows()[:3], ['Network: Home', 'Status: Connected (198.51.100.226, signal -61 dBm)',
                                           'Turn Wi-Fi off'])
        self.assertNotIn('secret', ' '.join(self.rows()) + self.menu.message)

    def test_off_on_and_forget(self):
        self.settings.write_text(json.dumps({'ssid': 'Home', 'psk': 'secret-passphrase', 'enabled': False}))
        self.menu.refresh()
        self.assertEqual(self.rows()[2], 'Turn Wi-Fi on')
        self.menu.selection = 2; self.menu.command('OK')
        self.menu.selection = 4; self.menu.command('OK')
        self.assertEqual(self.calls, [('enable',), ('restart',), ('forget',)])

    def test_status_rows_do_nothing_and_back_returns(self):
        self.menu.selection = 0
        self.menu.command('OK')
        self.assertEqual(self.calls, [])
        self.menu.command('BACK')
        self.assertEqual(self.menu.page, 'settings')

    def test_box_without_wifi(self):
        (self.devices/'0000:01:00.0/device').write_text('0x7439\n')
        self.menu.refresh()
        self.assertEqual(self.rows(), ['This box has no Wi-Fi'])


if __name__ == '__main__':
    unittest.main()
