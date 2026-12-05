"""Resume positions, paused-scrub/volume status fields and volume key settings."""
import unittest
from unittest.mock import patch

import test_html_frontend as base
from test_frontend import RECORDING

hf = base.hf


class Fixture(base.Base):
    """Temporary recordings/index folders, as IndexedPlaybackTests (without its tests)."""

    def setUp(self):
        base.Base.setUp(self)
        import os, shutil, tempfile, time
        from pathlib import Path
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.rec, self.idx = self.tmp/'recordings', self.tmp/'index'
        self.rec.mkdir(); self.idx.mkdir()
        for name, value in (('RECORDINGS', self.rec), ('INDEX_DIR', self.idx)):
            p = patch.object(hf, name, value); p.start(); self.addCleanup(p.stop)
        self.ts = self.rec/'Show One.ts'
        self.ts.write_bytes(b'G' * (2 << 20))
        old = time.time() - 3600
        os.utime(self.ts, (old, old))


class ResumeTests(Fixture):
    def setUp(self):
        Fixture.setUp(self)
        self.c.positions_file = self.tmp/'positions.json'
        self.status = self.tmp/'player-status'
        p = patch.object(hf, 'PLAYER_STATUS', self.status); p.start(); self.addCleanup(p.stop)
        p = patch.object(hf, 'read_player_status',
                         lambda path=None, max_age=5, real=hf.read_player_status: real(self.status, max_age))
        p.start(); self.addCleanup(p.stop)
        (self.idx/hf.nav_name(self.ts)).write_bytes(b'x')
        self.api.rows_override = None
        self.c.menu.enter('recordings')
        item = self.c.menu.items[0][1]
        item['filename'] = str(self.ts)
        item['stop'] = item['start'] + 3600
        hf.PLAYER_EXTRA_ENV.clear()
        self.addCleanup(hf.PLAYER_EXTRA_ENV.clear)

    def play_to(self, pos_ms):
        """Start playback from the recordings page, report a position, finish."""
        with patch('builtins.print'):
            self.cmd('OK')
            self.assertIsNotNone(self.c.take_playback())
            self.status.write_text(f'POS={pos_ms} STATE=1 RATE=1000 BYTES=1 TICK=1 SCRUB=-1 VOL=-1 MUTE=0 VTICK=0\n')
            self.c.view()
            self.c.finish_playback()

    def test_no_saved_position_plays_directly(self):
        with patch('builtins.print'):
            self.cmd('OK')
        self.assertIsNotNone(self.c.take_playback())
        self.assertNotIn('PLAYER_START_MS', hf.PLAYER_EXTRA_ENV)
        self.assertEqual(hf.PLAYER_EXTRA_ENV['PLAYER_DURATION_MS'], '3600000')
        self.assertEqual(hf.PLAYER_EXTRA_ENV['PLAYER_FINISH_AT_END'], '1')   # recordings end at their end

    def test_position_saved_and_resume_offered(self):
        self.play_to(1234567)
        self.assertEqual(hf.load_positions(self.c.positions_file)[RECORDING]['pos'], 1234567)
        self.assertEqual(hf.PLAYER_EXTRA_ENV, {})
        with patch('builtins.print'):
            view = self.cmd('OK')
        self.assertIsNone(self.c.take_playback())
        self.assertEqual(view['page'], 'resume')
        self.assertEqual(view['rows'], ['Resume from 0:20:34', 'Start from beginning'])
        with patch('builtins.print'):
            view = self.cmd('OK')
        stream, active, local = self.c.take_playback()
        self.assertEqual(stream, '/dvrfile/' + RECORDING)
        self.assertFalse(active)
        self.assertIsNotNone(local)
        self.assertEqual(view['page'], 'recordings')
        self.assertEqual(hf.PLAYER_EXTRA_ENV['PLAYER_START_MS'], '1234567')

    def test_start_from_beginning_and_back(self):
        self.play_to(600000)
        with patch('builtins.print'):
            self.cmd('OK')
            self.assertEqual(self.cmd('BACK')['page'], 'recordings')
            self.assertIsNone(self.c.take_playback())
            self.cmd('OK'); self.cmd('DOWN'); self.cmd('OK')
        self.assertIsNotNone(self.c.take_playback())
        self.assertNotIn('PLAYER_START_MS', hf.PLAYER_EXTRA_ENV)

    def test_near_start_or_end_clears_position(self):
        self.play_to(600000)
        with patch('builtins.print'):
            self.cmd('OK'); self.cmd('OK')
            self.status.write_text('POS=3590000 STATE=1 RATE=1000\n')   # watched to the end
            self.c.finish_playback()
        self.assertEqual(hf.load_positions(self.c.positions_file), {})
        self.play_to(10000)                                               # just a peek
        self.assertEqual(hf.load_positions(self.c.positions_file), {})

    def test_unindexed_recording_not_saved(self):
        (self.idx/hf.nav_name(self.ts)).unlink()
        self.play_to(600000)
        self.assertFalse(self.c.positions_file.exists())

    def test_positions_file_is_validated_and_bounded(self):
        self.c.positions_file.write_text('{"../x": {"pos": 1}, "%s": {"pos": "1"}}' % RECORDING)
        self.assertEqual(hf.load_positions(self.c.positions_file), {})
        self.c.positions_file.write_text('not json')
        self.assertEqual(hf.load_positions(self.c.positions_file), {})
        data = {('%032x' % i): {'pos': 40000, 'at': i} for i in range(hf.POSITIONS_KEEP + 5)}
        hf.save_positions(data, self.c.positions_file)
        kept = hf.load_positions(self.c.positions_file)
        self.assertEqual(len(kept), hf.POSITIONS_KEEP)
        self.assertNotIn('%032x' % 0, kept)


class StatusAndVolumeTests(Fixture):
    def test_status_fields(self):
        path = self.tmp/'player-status'
        path.write_text('POS=61000 STATE=2 RATE=0 BYTES=5 TICK=9 SCRUB=91000 VOL=12 MUTE=1 VTICK=3\n')
        self.assertEqual(hf.read_player_status(path), {'pos': 61000, 'state': 2, 'rate': 0, 'scrub': 91000,
                                                       'vol': 12, 'mute': 1, 'vtick': 3})

    def test_volume_keys_file(self):
        path = self.tmp/'volume-keys'
        self.assertEqual(hf.volume_keys(path), '')
        path.write_text('11ee4664,12ed4664,13ec4664\n')
        self.assertEqual(hf.volume_keys(path), '11ee4664,12ed4664,13ec4664')
        path.write_text('11ee4664,12ed4664,13ec4664; rm -rf /')
        self.assertEqual(hf.volume_keys(path), '')

    def test_player_env(self):
        seen = {}

        def fake_popen(args, **kw):
            seen.update(kw['env']); return None
        with patch.object(hf, 'VOLUME_KEYS', self.tmp/'volume-keys'), \
                patch.object(hf.subprocess, 'Popen', fake_popen), \
                patch.dict(hf.PLAYER_EXTRA_ENV, {'PLAYER_START_MS': '5000'}, clear=True):
            (self.tmp/'volume-keys').write_text('1,2,3')
            hf.player_launcher('/media/recordings/a.ts', False, '/media/index/a.nav')
        self.assertEqual(seen['PLAYER_VOLUME_KEYS'], '1,2,3')
        self.assertEqual(seen['PLAYER_START_MS'], '5000')

    def test_own_player_is_used_without_preloads_and_vendor_play_stays_selectable(self):
        import os
        calls = []

        def fake_popen(args, **kw):
            calls.append((args, kw['env'])); return None
        root = self.tmp/'root'
        (root/'opt/frontend').mkdir(parents=True)
        (root/'opt/frontend/phoenix-player').write_bytes(b'')
        base_dir = self.tmp/'base'
        base_dir.mkdir()
        with patch.object(hf, 'ROOT', root), patch.object(hf, 'BASE', base_dir), \
                patch.object(hf.subprocess, 'Popen', fake_popen), patch.dict(hf.PLAYER_EXTRA_ENV, {}, clear=True), \
                patch.dict(os.environ, {'LD_PRELOAD': '/x.so'}):
            hf.player_launcher('/media/recordings/a.ts', False, '/media/index/a.nav')
            (base_dir/'player').write_text('vendor\n')
            hf.player_launcher('/media/recordings/a.ts', False, '/media/index/a.nav')
        own, vendor = calls
        self.assertIn('/opt/frontend/phoenix-player', own[0])
        self.assertEqual(own[0][-2:], ['/media/recordings/a.ts', '/media/index/a.nav'])
        self.assertNotIn('LD_PRELOAD', own[1])
        self.assertIn('/opt/playback-test/play', vendor[0])
        self.assertIn('player-controls.so', vendor[1]['LD_PRELOAD'])


if __name__ == '__main__':
    unittest.main()
