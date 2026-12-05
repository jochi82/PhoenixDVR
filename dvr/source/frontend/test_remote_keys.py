"""Remote keys while watching (CH+/-, numbers, Record, Info), the guide's Record key,
standby, front-panel LEDs."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import test_frontend  # noqa: F401  (registers the controller module as 'frontend')
from test_frontend import FakeAPI
import html_frontend as hf

NINE, TEN, SEVEN = '9' * 32, 'a' * 32, '7' * 32


class KeyAPI(FakeAPI):
    """Three channels (2, 7 and 20) and a programme on now on each."""

    def __init__(self):
        super().__init__()
        now = int(time.time())
        self.channels = [{'uuid': NINE, 'name': 'Nine', 'number': 2},
                         {'uuid': SEVEN, 'name': 'Seven', 'number': '7.0'},
                         {'uuid': TEN, 'name': 'Ten', 'number': 20, 'icon_public_url': 'imagecache/5'}]
        self.on_now = {uuid: [{'eventId': i * 10 + 1, 'channelUuid': uuid, 'start': now - 600, 'stop': now + 600,
                               'title': 'Now on ' + uuid[0]},
                              {'eventId': i * 10 + 2, 'channelUuid': uuid, 'start': now + 600, 'stop': now + 2400,
                               'title': 'Next on ' + uuid[0]}]
                       for i, uuid in enumerate((NINE, SEVEN, TEN), 1)}

    def rows(self, path, **kwargs):
        if path == 'channel/grid':
            return self.channels
        return super().rows(path, **kwargs)

    def call(self, path, params, post=False):
        self.calls.append((path, params, post))
        if path == 'epg/events/grid':
            return {'entries': self.on_now.get(params.get('channel'), [])}
        return {'uuid': 'b' * 32}


class Keys(unittest.TestCase):
    def setUp(self):
        for target in ('frontend.when', 'html_frontend.clock'):
            p = patch(target, lambda *a: 'MON 10 12:00')
            p.start(); self.addCleanup(p.stop)
        self.api = KeyAPI()
        self.c = hf.Controller(hf.native.Menu(self.api, 'c' * 32))
        self.leds = []
        self.c.led = lambda name, state: self.leds.append((name, state))
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.c.standby_file = Path(tmp.name) / 'standby'

    def watch(self, row=0):
        """Home -> Live TV -> channel row: live playback starts."""
        self.c.command(self.c.revision, 'OK')
        for _ in range(row):
            self.c.command(self.c.revision, 'DOWN')
        return self.c.command(self.c.revision, 'OK')

    def end_current(self):
        """What the runner does once the interrupted playback has stopped."""
        self.assertTrue(self.c.interrupt.is_set())
        self.c.finish_playback()

    def playing_channel(self):
        return self.c.playing['channel']

    def ch(self, *keys):
        """Press CH keys, then let the pause run out (as the timer would)."""
        for key in keys:
            self.c.live_key(key)
        self.assertFalse(self.c.interrupt.is_set())           # nothing tuned yet
        self.c._channel_due(force=True)

    def test_channel_up_and_down_wrap_and_stay_in_live_tv(self):
        view = self.watch()
        self.assertEqual(view['playing']['channel'], NINE)
        self.ch('CH_UP'); self.end_current()
        self.assertEqual(self.playing_channel(), SEVEN)
        self.assertTrue(self.c.view()['playback'])           # never back to the menu
        self.ch('CH_UP', 'CH_UP'); self.end_current()        # two steps, one tune
        self.assertEqual(self.playing_channel(), NINE)       # wraps past the last
        self.ch('CH_DOWN'); self.end_current()
        self.assertEqual(self.playing_channel(), TEN)
        self.assertFalse(self.c.interrupt.is_set())
        self.assertEqual(self.c.take_playback()[0], '/stream/channel/' + TEN + '?profile=pass')

    def test_channel_keys_show_the_pick_and_wait(self):
        self.watch()
        with patch.object(hf, 'CHANNEL_WAIT', 0.1):
            view = self.c.live_key('CH_UP')
            self.assertEqual(view['playing']['notice'], '7  Seven')
            view = self.c.live_key('CH_UP')
            self.assertEqual(view['playing']['notice'], '20  Ten')
            self.assertFalse(self.c.interrupt.is_set())
            deadline = time.time() + 2
            while not self.c.interrupt.is_set() and time.time() < deadline:
                time.sleep(0.02)
        self.end_current()
        self.assertEqual(self.playing_channel(), TEN)
        self.c.live_key('CH_UP'); self.c.live_key('CH_DOWN')  # back where it started: no retune
        self.c._channel_due(force=True)
        self.assertFalse(self.c.interrupt.is_set())

    def test_guide_key_opens_guide_from_menu_and_from_live_tv(self):
        self.c.command(self.c.revision, 'DOWN'); self.c.command(self.c.revision, 'DOWN')
        self.assertEqual(self.c.guide_key()['page'], 'guide')
        self.c.command(self.c.revision, 'BACK')
        self.assertEqual(self.c.menu.page, 'home')
        self.c.menu.selection = 0
        self.watch()
        self.c.guide_key()
        self.assertTrue(self.c.interrupt.is_set())
        self.c.finish_playback()
        view = self.c.view()
        self.assertFalse(view['playback']); self.assertEqual(view['page'], 'guide')
        self.assertIsNone(self.c.take_playback())

    def test_number_keys_change_channel_at_once_when_unambiguous(self):
        self.watch()
        self.c.live_key('D7'); self.end_current()            # no 70-79: no need to wait
        self.assertEqual(self.playing_channel(), SEVEN)
        self.c.live_key('D2')                                 # 2 or 20: waits
        self.assertFalse(self.c.interrupt.is_set())
        self.assertEqual(self.c.view()['playing']['digits'], '2')
        self.c.live_key('D0'); self.end_current()            # 20 is a whole number now
        self.assertEqual(self.playing_channel(), TEN)
        self.assertEqual(self.c.view()['playing']['digits'], '')

    def test_number_keys_wait_then_change_or_report_missing(self):
        self.watch(1)
        with patch.object(hf, 'DIGIT_WAIT', 0.05):
            self.c.live_key('D2')
            deadline = time.time() + 2
            while not self.c.interrupt.is_set() and time.time() < deadline:
                time.sleep(0.02)
        self.end_current()
        self.assertEqual(self.playing_channel(), NINE)
        self.c.live_key('D4')                                 # nothing starts with 4: says so at once
        self.assertFalse(self.c.interrupt.is_set())
        self.assertEqual(self.c.view()['playing']['notice'], 'No channel 4')

    def test_record_books_programme_on_now_once(self):
        self.watch()
        view = self.c.live_key('RECORD')
        bookings = [c for c in self.api.calls if c[0] == 'dvr/entry/create_by_event']
        self.assertEqual(len(bookings), 1)
        self.assertEqual(bookings[0][1]['event_id'], 11)
        self.assertEqual(view['playing']['notice'], 'Recording Now on 9')
        self.assertEqual(self.c.live_key('RECORD')['playing']['notice'], 'Already recording')
        self.assertEqual(len([c for c in self.api.calls if c[0] == 'dvr/entry/create_by_event']), 1)
        self.assertFalse(self.c.interrupt.is_set())           # recording never stops live TV

    def test_overlay_shows_channel_and_now_next(self):
        self.watch(2)
        self.c._load_programmes(TEN)
        p = self.c.view()['playing']
        self.assertEqual((p['number'], p['channel_name']), ('20', 'Ten'))
        self.assertEqual(p['now']['title'], 'Now on a')
        self.assertEqual(p['next']['title'], 'Next on a')
        seq = p['osd']
        self.assertGreater(self.c.live_key('INFO')['playing']['osd'], seq)

    def test_keys_ignored_for_recordings_and_unknown_keys_rejected(self):
        with self.assertRaises(ValueError):
            self.c.live_key('EJECT')
        self.assertFalse(self.c.live_key('CH_UP')['playback'])  # nothing playing: no effect
        self.c.pending = ('/dvrfile/' + 'b' * 32, False, None)
        self.c.playing = {'title': 'Recording', 'live': False}
        self.c.live_key('CH_UP'); self.c.live_key('D5'); self.c.live_key('RECORD')
        self.assertFalse(self.c.interrupt.is_set())
        self.assertFalse([c for c in self.api.calls if c[0] == 'dvr/entry/create_by_event'])

    def test_standby_stops_playback_blanks_and_wakes_to_menu(self):
        self.watch()
        view = self.c.power()
        self.assertTrue(view['standby'])
        self.assertTrue(self.c.interrupt.is_set())
        self.assertEqual(self.c.standby_file.read_text(), '1\n')
        self.c.finish_playback()
        view = self.c.view()
        self.assertFalse(view['playback']); self.assertEqual(view['status'], '1 of 3')
        self.assertIsNone(self.c.take_playback())
        before = self.c.menu.selection
        self.c.command(self.c.revision, 'DOWN')               # keys do nothing in standby
        self.assertEqual(self.c.menu.selection, before)
        view = self.c.power()
        self.assertNotIn('standby', view)
        self.assertFalse(self.c.standby_file.exists())
        for _ in range(20):
            if len(self.leds) >= 2:
                break
            time.sleep(0.01)
        self.assertEqual(self.leds, [('power', 'standby'), ('power', 'on')])

    def test_standby_cancels_a_pending_channel_change_and_survives_restart(self):
        self.watch()
        self.c.live_key('CH_UP'); self.c._channel_due(force=True)
        self.c.power()
        self.c.finish_playback()
        self.assertIsNone(self.c.take_playback())
        again = hf.Controller(hf.native.Menu(self.api, 'c' * 32))
        again.led = lambda name, state: self.leds.append(('restart', name, state))
        again.standby_file = self.c.standby_file
        again.restore_standby()
        self.assertTrue(again.view()['standby'])

    def test_settings_power_off_needs_confirmation(self):
        with patch.object(hf.native, 'system_power_off') as off:
            self.c.command(self.c.revision, 'UP')                 # Home: last row is Settings
            self.c.menu.selection = 4
            self.c.command(self.c.revision, 'OK')
            self.c.menu.selection = 4
            view = self.c.command(self.c.revision, 'OK')
            self.assertEqual(view['page'], 'power-off')
            self.assertEqual(view['rows'], ['Back', 'Power off now'])   # Back is first
            self.c.command(self.c.revision, 'OK')
            self.assertEqual(self.c.menu.page, 'settings')
            off.assert_not_called()
            self.c.menu.selection = 4
            self.c.command(self.c.revision, 'OK'); self.c.command(self.c.revision, 'DOWN')
            view = self.c.command(self.c.revision, 'OK')
            off.assert_called_once()
            self.assertIn('Powering off', view['status'])
            self.assertEqual(self.leds, [('recording', 'off'), ('internet', 'off'), ('power', 'off')])

    def test_settings_restart_needs_confirmation_and_ends_playback(self):
        with patch.object(hf.native, 'system_restart') as restart:
            self.c.command(self.c.revision, 'UP')
            self.c.menu.selection = 4
            self.c.command(self.c.revision, 'OK')                 # Settings
            self.assertEqual(self.c.menu.items[3], ('Restart', 'restart'))
            self.c.menu.selection = 3
            view = self.c.command(self.c.revision, 'OK')
            self.assertEqual(view['page'], 'restart')
            self.assertEqual(view['rows'], ['Back', 'Restart now'])
            self.c.command(self.c.revision, 'OK')                 # Back
            restart.assert_not_called()
            self.c.menu.selection = 3
            self.c.command(self.c.revision, 'OK'); self.c.command(self.c.revision, 'DOWN')
            view = self.c.command(self.c.revision, 'OK')
            restart.assert_called_once()
            self.assertIn('Restarting', view['status'])

    def test_guide_record_books_and_refreshes_badges(self):
        self.c.command(self.c.revision, 'DOWN'); self.c.command(self.c.revision, 'OK')   # guide
        self.c.guide.windows[0] = (time.time(), {})
        event = dict(self.api.on_now[SEVEN][1])
        with patch.object(self.c.guide, 'event', return_value=event):
            result = self.c.guide_record(self.c.revision, SEVEN, event['eventId'])
            self.assertEqual(result, {'ok': True, 'scheduled': True, 'message': 'Recording scheduled'})
            self.assertEqual(self.c.guide.windows, {})
            self.assertEqual(self.c.guide_record(self.c.revision, SEVEN, event['eventId'])['message'],
                             'Already scheduled')
            self.assertFalse(self.c.guide_record(self.c.revision - 1, SEVEN, event['eventId'])['ok'])

    def test_runner_ends_live_on_interrupt(self):
        stop = threading.Event()
        log = []

        class Player:
            returncode = None

            def poll(self):
                return None

        runner = hf.Runner(self.c, lambda: None, lambda *a: (log.append('play'), Player())[1], stop, {},
                           stop_player=lambda p: log.append('stopped'), overlay=True)
        self.watch()
        threading.Timer(0.3, self.c.interrupt.set).start()
        with patch.object(hf, 'tuning', lambda name, default: 'relay'):
            runner.play('http://x/stream', False)
        self.assertEqual(log[0], 'play')
        self.assertIn('stopped', log)

    def test_led_monitor_reports_changes_only(self):
        calls = []
        api = KeyAPI()
        api.existing = [{'sched_status': 'recording'}]
        routes = iter([True, True, False])
        mon = hf.LedMonitor(threading.Event(), api, lambda n, s: calls.append((n, s)), route=lambda: next(routes))
        mon.check(); mon.check()
        api.existing = []
        mon.check()
        self.assertEqual(calls, [('recording', 'on'), ('internet', 'on'), ('recording', 'off'), ('internet', 'off')])

    def test_default_route_parser(self):
        with tempfile.NamedTemporaryFile('w', delete=False) as f:
            f.write('Iface\tDestination\tGateway\tFlags\nwlan0\t00000000\t0104A8C0\t0003\n')
        self.addCleanup(Path(f.name).unlink)
        self.assertTrue(hf.default_route(f.name))
        self.assertFalse(hf.default_route('/nonexistent/route'))


if __name__ == '__main__':
    unittest.main()
