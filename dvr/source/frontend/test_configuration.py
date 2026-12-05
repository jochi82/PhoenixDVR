import datetime as dt
import os
import unittest
from unittest.mock import patch
import test_frontend

native = test_frontend.controller


class ConfigurationTests(unittest.TestCase):
    def test_timezone_is_selected_by_installation_not_reference_city(self):
        with patch.dict(os.environ, {'PHOENIX_TIMEZONE': 'Europe/Paris'}), \
             patch('zoneinfo.ZoneInfo', return_value=dt.timezone(dt.timedelta(hours=1))) as zone:
            self.assertEqual(native.when(0), 'Thu 01 01:00')
            zone.assert_called_once_with('Europe/Paris')

    def test_live_tuning_preserves_eight_mhz_discovered_bandwidth(self):
        import test_html_frontend
        hf = test_html_frontend.hf
        class API:
            def rows(self, path):
                return {
                    'mpegts/mux/grid': [{'uuid': 'mux', 'iptv_url': 'http://127.0.0.1:9990/mux/610166000/8'}],
                    'mpegts/service/grid': [{'uuid': 'service', 'multiplex_uuid': 'mux', 'sid': 42}],
                    'channel/grid': [{'uuid': 'a'*32, 'services': ['service']}]
                }[path]
        hf._TUNER_MAP.update(at=0, map={})
        self.addCleanup(lambda: hf._TUNER_MAP.update(at=0, map={}))
        self.assertEqual(hf.live_tuner_url(API(), '/stream/channel/' + 'a'*32),
                         'http://127.0.0.1:9990/live/610166000/42/8')
