import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import capacity
import sweep


class ScanTests(unittest.TestCase):
    def test_band_plan_is_probed_and_offsets_and_bandwidth_are_preserved(self):
        calls = []
        def lock(frequency, bandwidth):
            calls.append((frequency, bandwidth))
            return frequency == 610166000 and bandwidth == 8
        found = sweep.sweep([('arbitrary transmitter', 610000000, 8)], (0, 166000, -166000),
                            lock=lock, log=lambda *_: None)
        self.assertEqual(found, [(610166000, 8, 'arbitrary transmitter')])
        self.assertEqual(calls, [(610000000, 8), (610166000, 8)])

    def test_failed_scan_does_not_destroy_a_previous_result(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'muxes.txt'
            path.write_text('previous scan\n')
            with self.assertRaises(ValueError):
                sweep.write_muxes([], path)
            self.assertEqual(path.read_text(), 'previous scan\n')
            ready = path.with_suffix('.txt.ready'); ready.write_text('previous approval')
            sweep.write_muxes([(610166000, 8, 'outside reference region')], path)
            self.assertEqual(capacity.load_muxes(path), [(610166000, 8)])
            self.assertFalse(ready.exists())

    def test_playlist_approval_requires_every_mux_and_matches_the_list(self):
        self.assertEqual(capacity.crc32_mpeg(b'123456789'), 0x0376e6e7)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'muxes.txt'
            path.write_text('610166000 8 outside reference region\n177500000 7 other\n')
            ready = path.with_suffix('.txt.ready')
            with patch.object(capacity, 'check_one', side_effect=[{}, ValueError('insufficient capacity')]):
                with self.assertRaises(ValueError): capacity.validate(path)
            self.assertFalse(ready.exists())
            with patch.object(capacity, 'check_one', return_value={}):
                capacity.validate(path)
            self.assertEqual(int(ready.read_text(), 16), capacity.crc32_mpeg(path.read_bytes()))

    def test_capacity_parser_preserves_bandwidth_and_rejects_empty_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'muxes.txt'
            path.write_text('# device scan\n610166000 8 test\n177500000 7 test\n')
            self.assertEqual(capacity.load_muxes(path), [(610166000, 8), (177500000, 7)])
            path.write_text('# no lock\n')
            with self.assertRaises(ValueError):
                capacity.load_muxes(path)

    def test_capacity_checks_status_while_the_stream_is_open(self):
        packet = bytes([0x47, 0, 0, 0x10]) + bytes(184)
        class Response(io.BytesIO):
            pass
        class Opener:
            def __init__(self):
                self.stream = Response(packet * 7)
                self.paths = []
                self.limit = 0
            def open(self, url, timeout):
                self.paths.append(url)
                if url.endswith('/status'):
                    self.assert_open = not self.stream.closed
                    return Response(json.dumps({'slots': [{'mode': 'mux', 'state': 'streaming',
                        'frequency': 610166000, 'bandwidth': 8, 'pid_limit': self.limit}]}).encode())
                return self.stream
        opener = Opener()
        with patch.object(capacity.time, 'monotonic', side_effect=[0, 0, 4]):
            result = capacity.check_one(610166000, 8, opener=opener)
        self.assertTrue(opener.assert_open)
        self.assertEqual(result['bandwidth'], 8)
        self.assertTrue(opener.paths[0].endswith('/mux/610166000/8'))
        opener = Opener(); opener.limit = 8
        with patch.object(capacity.time, 'monotonic', side_effect=[0, 0, 4]):
            with self.assertRaisesRegex(ValueError, 'PID capacity'):
                capacity.check_one(610166000, 8, opener=opener)

    def test_corrupt_or_partial_transport_is_rejected(self):
        for data in (b'', b'\x47', bytes(188), bytes([0x47, 0x80]) + bytes(186)):
            with self.assertRaises(ValueError):
                capacity.packet_counts(data)


if __name__ == '__main__':
    unittest.main()
