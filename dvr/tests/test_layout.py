import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('layout', ROOT/'tools/render-device-config.py')
layout = importlib.util.module_from_spec(spec); spec.loader.exec_module(layout)


class LayoutTests(unittest.TestCase):
    def test_clean_layout_uses_probed_identity_and_matching_markers(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(layout, 'ZoneInfo'):
            output = Path(directory)/'install'
            layout.render(output, 'SAMPLE DISK', 9000000, 8990000, 'phoenix-test', 'eu', 'Europe/Paris')
            selector = (output/'hdd/alpine-system/boot/selector.sh').read_text()
            self.assertIn('9000000', selector); self.assertNotIn('@DISK_SECTORS@', selector)
            self.assertNotIn('1953525168', selector)
            self.assertIn('DISK_MODEL=SAMPLEDISK', (output/'rootfs/etc/phoenix/disk.conf').read_text())
            self.assertEqual((output/'hdd/alpine-system/data/phoenix/band-plan').read_text(), 'eu\n')
            self.assertEqual((output/'hdd/alpine-system/data/nexus-loader-test-v1/runtime-id.txt').read_text(),
                             'NEXUS_RUNTIME_V1\n')

    def test_invalid_disk_sizes_do_not_create_a_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)/'install'
            with self.assertRaises(ValueError):
                layout.render(output, 'DISK', 100, 101, 'phoenix', 'au', 'UTC')
            self.assertFalse(output.exists())
