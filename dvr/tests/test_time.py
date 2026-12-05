import importlib.machinery
import importlib.util
from pathlib import Path
import tempfile
import io
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('phoenix_time', str(ROOT/'source/boot/rootfs/usr/local/sbin/phoenix-time'))
spec = importlib.util.spec_from_loader(loader.name, loader)
clock = importlib.util.module_from_spec(spec)
loader.exec_module(clock)


def tdt():
    # 2026-01-01 12:34:56 UTC, MJD 61041.
    section = b'\x70\x70\x05'+(61041).to_bytes(2, 'big')+b'\x12\x34\x56'
    return b'\x47\x40\x14\x10\x00'+section+b'\xff'*175


class ClockTests(unittest.TestCase):
    def setUp(self):
        constant = patch.object(clock.time, 'CLOCK_REALTIME', 0, create=True)
        constant.start()
        self.addCleanup(constant.stop)

    def test_tdt_utc_and_corrupt_packets(self):
        packet = tdt()
        self.assertEqual(clock.decode_tdt(packet), clock.MIN_TIME+45296)
        for offset, value in ((0, 0), (1, 0xc0), (2, 18), (3, 0x90),
                              (4, 255), (7, 6), (10, 0x2a), (11, 0x60)):
            bad = bytearray(packet); bad[offset] = value
            self.assertIsNone(clock.decode_tdt(bad), (offset, value))
        self.assertIsNone(clock.decode_tdt(packet[:100]))

    def test_adaptation_field(self):
        packet = bytearray(tdt())
        packet[3] = 0x30
        packet[4:] = b'\x01\x00'+packet[4:-2]
        self.assertEqual(clock.decode_tdt(packet), clock.MIN_TIME+45296)

    def test_server_configuration(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(clock, 'SETTINGS', Path(directory)):
            self.assertEqual(clock.servers(), ['pool.ntp.org'])
            path = Path(directory)/'ntp-servers'
            path.write_text('# Local servers\n192.168.1.1\nrouter.local # router\n-p evil\n')
            self.assertEqual(clock.servers(), ['192.168.1.1', 'router.local'])
            path.write_text('')
            self.assertEqual(clock.servers(), [])

    def test_broadcast_reads_local_mux_and_closes_stream(self):
        playlist = io.BytesIO(b'#EXTM3U\nhttp://example.invalid/mux/1/7\nhttp://127.0.0.1:9990/mux/191625000/7\n')
        stream = io.BytesIO(tdt()*7)
        with patch.object(clock, 'OPENER') as opener, patch.object(clock.STOP.__class__, 'exists', return_value=False):
            opener.open.side_effect = [playlist, stream]
            self.assertEqual(clock.broadcast(), clock.MIN_TIME+45296)
            self.assertEqual(opener.open.call_count, 2)
            self.assertEqual(opener.open.call_args.args[0], 'http://127.0.0.1:9990/mux/191625000/7')
        self.assertTrue(stream.closed)

    def test_ntp_success_does_not_open_tuner(self):
        with patch.object(clock, 'STOP') as stop, patch.object(clock, 'servers', return_value=['router']), \
                patch.object(clock, 'run', return_value=True) as run, patch.object(clock, 'broadcast') as broadcast, \
                patch.object(clock.time, 'time', return_value=clock.MIN_TIME+10), \
                patch.object(clock, 'status') as status, patch.object(clock, 'save') as save:
            stop.exists.side_effect = [False, False, False, True]
            clock.daemon()
            run.assert_called_once_with(['/bin/busybox', 'ntpd', '-n', '-q', '-p', 'router'], timeout=20)
            broadcast.assert_not_called()
            status.assert_called_once_with('NTP')
            save.assert_called_once()

    def test_restore_saved_floor_after_unavailable_rtc(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(clock, 'SETTINGS', Path(directory)), \
                patch.object(clock, 'run', return_value=False) as run, \
                patch.object(clock, 'status'), patch.object(clock.time, 'time', return_value=10), \
                patch.object(clock.time, 'clock_settime', create=True) as settime:
            (Path(directory)/'last-time').write_text(str(clock.MIN_TIME+100))
            clock.restore()
            run.assert_called_once_with(['/bin/busybox', 'hwclock', '-s', '-u'])
            settime.assert_called_once_with(clock.time.CLOCK_REALTIME, clock.MIN_TIME+100)

    def test_save_rejects_unset_clock_and_writes_rtc_when_valid(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(clock, 'SETTINGS', Path(directory)), \
                patch.object(clock, 'run', return_value=True) as run:
            with patch.object(clock.time, 'time', return_value=10):
                clock.save()
            self.assertFalse((Path(directory)/'last-time').exists())
            with patch.object(clock.time, 'time', return_value=clock.MIN_TIME+100):
                clock.save()
            self.assertEqual((Path(directory)/'last-time').read_text(), str(clock.MIN_TIME+100)+'\n')
            run.assert_called_once_with(['/bin/busybox', 'hwclock', '-w', '-u'])

    def test_ntp_failure_uses_broadcast_and_saves(self):
        with patch.object(clock, 'STOP') as stop, patch.object(clock, 'servers', return_value=['router']), \
                patch.object(clock, 'run', return_value=False), patch.object(clock, 'broadcast', return_value=clock.MIN_TIME+10), \
                patch.object(clock.time, 'clock_settime', create=True) as settime, \
                patch.object(clock, 'status') as status, patch.object(clock, 'save') as save:
            stop.exists.side_effect = [False, False, False, True]
            clock.daemon()
            settime.assert_called_once_with(clock.time.CLOCK_REALTIME, clock.MIN_TIME+10)
            status.assert_called_once_with('BROADCAST')
            save.assert_called_once()


if __name__ == '__main__':
    unittest.main()
