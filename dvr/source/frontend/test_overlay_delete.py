"""Menu over live TV (Menu/Guide while watching), the red button deleting a recording, and
standby ending the live pause buffer."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import test_frontend  # noqa: F401  (registers the controller module as 'frontend')
from test_frontend import RECORDING
from test_remote_keys import KeyAPI, NINE, SEVEN
import html_frontend as hf


class DeleteAPI(KeyAPI):
    def __init__(self):
        super().__init__()
        self.finished = [{'uuid': RECORDING, 'start': 1, 'disp_title': 'Recording', 'filename': ''}]

    def rows(self, path, **kwargs):
        if path == 'dvr/entry/grid_finished':
            return list(self.finished)
        return super().rows(path, **kwargs)

    def call(self, path, params, post=False):
        if path == 'dvr/entry/remove':
            self.calls.append((path, params, post))
            self.finished = [r for r in self.finished if r['uuid'] != params['uuid']]
            return {}
        return super().call(path, params, post)


class Base(unittest.TestCase):
    def setUp(self):
        for target in ('frontend.when', 'html_frontend.clock'):
            p = patch(target, lambda *a: 'MON 10 12:00')
            p.start(); self.addCleanup(p.stop)
        self.api = DeleteAPI()
        self.c = hf.Controller(hf.native.Menu(self.api, 'c' * 32))
        self.c.led = lambda name, state: None
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.c.standby_file = self.tmp / 'standby'
        self.c.positions_file = self.tmp / 'positions.json'
        p = patch('builtins.print'); p.start(); self.addCleanup(p.stop)

    def cmd(self, *cmds):
        view = None
        for c in cmds:
            view = self.c.command(self.c.revision, c)
        return view

    def watch_live(self, source='tuner', mode='relay'):
        self.cmd('OK', 'OK')                         # Home -> Live TV -> first channel
        self.assertIsNotNone(self.c.pending)
        self.c.live_source, self.c.live_mode = source, mode


class OverlayTests(Base):
    def test_menu_key_draws_menu_over_live_tv_and_hides_again(self):
        self.watch_live()
        view = self.c.menu_key()
        self.assertTrue(view['playback'])
        self.assertTrue(view['overlay'])
        self.assertEqual(view['page'], 'live')
        self.assertFalse(self.c.interrupt.is_set())   # live TV keeps playing
        self.assertNotEqual(view['status'], 'Starting playback...')
        view = self.c.menu_key()
        self.assertNotIn('overlay', view)
        self.assertTrue(view['playback'])

    def test_menu_navigation_and_back_from_home_over_live_tv(self):
        self.watch_live()
        self.c.menu_key()
        view = self.cmd('BACK')
        self.assertEqual(view['page'], 'home')
        self.assertTrue(view['overlay'])
        view = self.cmd('BACK')
        self.assertNotIn('overlay', view)              # just the picture again
        self.assertFalse(self.c.interrupt.is_set())

    def test_choosing_another_channel_over_live_tv_changes_channel(self):
        self.watch_live()
        self.assertEqual(self.c.playing['channel'], NINE)
        self.c.menu_key()
        view = self.cmd('DOWN', 'OK')
        self.assertNotIn('overlay', view)
        self.assertTrue(self.c.interrupt.is_set())
        self.c.finish_playback()
        self.assertEqual(self.c.playing['channel'], SEVEN)
        self.assertFalse(self.c.overlay)

    def test_choosing_the_same_channel_just_hides_the_menu(self):
        self.watch_live()
        self.c.menu_key()
        view = self.cmd('OK')
        self.assertNotIn('overlay', view)
        self.assertFalse(self.c.interrupt.is_set())

    def test_playing_a_recording_from_the_menu_ends_live_tv(self):
        self.watch_live()
        self.c.menu_key()
        self.cmd('BACK', 'DOWN', 'DOWN', 'OK')         # Home -> Recordings
        self.assertEqual(self.c.menu.page, 'recordings')
        self.cmd('OK')
        self.assertTrue(self.c.interrupt.is_set())
        self.c.finish_playback()
        self.assertEqual(self.c.pending[0], '/dvrfile/' + RECORDING)
        self.assertEqual(hf.PLAYER_EXTRA_ENV.get('PLAYER_FINISH_AT_END'), '1')
        hf.PLAYER_EXTRA_ENV.clear()

    def test_guide_key_over_live_tuner_keeps_playing(self):
        self.watch_live()
        view = self.c.guide_key()
        self.assertEqual(view['page'], 'guide')
        self.assertTrue(view['overlay'])
        self.assertFalse(self.c.interrupt.is_set())

    def test_on_the_pause_buffer_menu_returns_to_live_first(self):
        self.watch_live(mode='buffer')
        view = self.c.menu_key()
        self.assertTrue(view['overlay'])
        self.assertTrue(self.c.live_return.is_set())

    def test_live_pause_ignored_while_menu_is_up(self):
        self.watch_live()
        self.c.menu_key()
        self.assertFalse(self.c.live_pause())

    def test_recording_playback_menu_key_ends_playback(self):
        self.cmd('DOWN', 'DOWN', 'OK', 'OK')           # Home -> Recordings -> play
        self.assertIsNotNone(self.c.pending)
        view = self.c.menu_key()
        self.assertNotIn('overlay', view)
        self.assertTrue(self.c.interrupt.is_set())

    def test_menu_key_without_playback_goes_home(self):
        self.cmd('DOWN', 'DOWN', 'OK')
        view = self.c.menu_key()
        self.assertEqual(view['page'], 'home')
        self.assertFalse(view['playback'])

    def test_end_of_live_tv_leaves_an_opaque_menu(self):
        self.watch_live()
        self.c.menu_key()
        self.c.finish_playback()
        view = self.c.view()
        self.assertFalse(view['playback'])
        self.assertNotIn('overlay', view)

    def test_standby_hides_the_menu_over_live_tv(self):
        self.watch_live()
        self.c.menu_key()
        view = self.c.power()
        self.assertTrue(view['standby'])
        self.assertFalse(self.c.overlay)

    def test_http_route(self):
        self.assertTrue(hasattr(self.c, 'menu_key') and hasattr(self.c, 'delete_key'))


class DeleteTests(Base):
    def open_recordings(self):
        return self.cmd('DOWN', 'DOWN', 'OK')

    def test_red_button_asks_then_cancel_keeps_recording(self):
        self.open_recordings()
        view = self.c.delete_key(self.c.revision)
        self.assertEqual(view['page'], 'delete-recording')
        self.assertEqual(view['rows'], ['Cancel', 'Delete recording'])
        self.assertIn('cannot be undone', view['status'])
        view = self.cmd('OK')
        self.assertEqual(view['page'], 'recordings')
        self.assertFalse(any(c[0] == 'dvr/entry/remove' for c in self.api.calls))

    def test_confirm_deletes_and_forgets_position(self):
        self.open_recordings()
        hf.save_positions({RECORDING: {'pos': 60000, 'at': 1}}, self.c.positions_file)
        self.c.delete_key(self.c.revision)
        view = self.cmd('DOWN', 'OK')
        self.assertIn(('dvr/entry/remove', {'uuid': RECORDING}, True), self.api.calls)
        self.assertEqual(view['page'], 'recordings')
        self.assertEqual(view['status'], 'Recording deleted')
        self.assertEqual(view['rows'], [])
        self.assertEqual(hf.load_positions(self.c.positions_file), {})

    def test_recording_in_progress_is_stopped_then_removed(self):
        self.api.finished = []
        self.api.existing = [{'uuid': RECORDING, 'start': 1, 'disp_title': 'Live one', 'sched_status': 'recording'}]
        self.open_recordings()
        view = self.c.delete_key(self.c.revision)
        self.assertIn('still in progress', view['status'])
        self.cmd('DOWN', 'OK')
        paths = [c[0] for c in self.api.calls]
        self.assertLess(paths.index('dvr/entry/stop'), paths.index('dvr/entry/remove'))

    def test_red_button_elsewhere_or_stale_does_nothing(self):
        view = self.c.delete_key(self.c.revision)
        self.assertEqual(view['page'], 'home')
        self.open_recordings()
        view = self.c.delete_key(self.c.revision - 1)
        self.assertEqual(view['page'], 'recordings')

    def test_failed_delete_is_reported(self):
        self.open_recordings()
        self.c.delete_key(self.c.revision)
        with patch.object(self.api, 'call', side_effect=OSError('down')):
            view = self.cmd('DOWN', 'OK')
        self.assertEqual(view['status'], 'Could not delete the recording')


class StandbyBufferTests(Base):
    def test_standby_stops_live_tv_and_its_pause_buffer(self):
        """Power key (screen off): the live session ends, which stops the buffer writer,
        its indexer and the live tuner stream, and deletes the buffer files."""
        stopped = []

        class Shift:
            def start(self, stream, stop):
                return None      # buffer not ready: live plays through the relay

            def stop(self):
                stopped.append('buffer')

        stop = threading.Event()

        class Player:
            returncode = 0

            def poll(self):
                return None

        runner = hf.Runner(self.c, lambda: None, lambda *a: Player(), stop, {},
                           stop_player=lambda p: stopped.append('player'), overlay=True)
        runner.timeshift = Shift()
        self.watch_live()
        threading.Timer(0.3, self.c.power).start()
        with patch.object(hf, 'tuning', lambda name, default: 'http'):
            runner.play('/stream/channel/' + NINE + '?profile=pass', False)
        self.assertIn('buffer', stopped)
        self.assertTrue(self.c.standby)
        self.assertIsNone(self.c.pending)
        # Nothing starts again while in standby.
        self.cmd('OK')
        self.assertIsNone(self.c.pending)


class BootSplashTests(unittest.TestCase):
    def test_start_up_screen_until_tvheadend_runs(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            status, uptime, display = d/'tvh', d/'uptime', d/'display'
            uptime.write_text('42.0 10.0')
            args = dict(status=status, uptime=uptime, display=display)
            self.assertEqual(hf.boot_splash(**args), '')            # not on the DVR
            display.write_text('SERVER_RUNNING')
            self.assertEqual(hf.boot_splash(**args), 'Starting TV services...')
            status.write_text('START_RETRY')
            self.assertTrue(hf.boot_splash(**args))
            status.write_text('RUNNING')
            self.assertEqual(hf.boot_splash(**args), '')
            status.write_text('START_FAILED')
            self.assertEqual(hf.boot_splash(**args), '')            # the home notice explains
            status.unlink(); uptime.write_text('900.0 1.0')
            self.assertEqual(hf.boot_splash(**args), '')            # never stuck on it


if __name__ == '__main__':
    unittest.main()
