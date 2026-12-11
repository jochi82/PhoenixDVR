import importlib.util
import tempfile
import shlex
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('layout', ROOT/'tools/render-device-config.py')
layout = importlib.util.module_from_spec(spec); spec.loader.exec_module(layout)


class LayoutTests(unittest.TestCase):
    def test_external_storage_boot_uses_token_and_preserves_geometry(self):
        storage=dict(model='USBDrive',sectors=9000000,partition=8990000,transport='usb',serial='serial',uuid='a'*32,token='b'*32,device='/dev/sdc1')
        with tempfile.TemporaryDirectory() as d,patch.object(layout,'ZoneInfo'):
            output=Path(d)/'install';layout.render(output,'USBDrive',9000000,8990000,'phoenix','au','UTC',storage=storage)
            policy=(output/'rootfs/etc/phoenix/disk.conf').read_text()
            self.assertIn('DISK_TRANSPORT=usb',policy);self.assertIn('DISK_UUID='+'a'*32,policy)
            selector=(output/'hdd/alpine-system/boot/selector.sh').read_text()
            self.assertIn('resolve_storage',selector);self.assertNotIn('@STORAGE_',selector)
            boot=(output/'hdd/alpine-system/boot/boot.txt').read_text()
            self.assertIn('storage-token.txt',boot);self.assertIn('ro,norecovery',boot);self.assertNotIn('/dev/sda1',boot)
            self.assertLess(len(boot),1000)
            bolt=shlex.split(boot);self.assertEqual(len(bolt),3)
            kernel=shlex.split(bolt[2]);self.assertEqual(kernel[-2],'-c');self.assertIn('for d in',kernel[-1])
            self.assertEqual((output/'hdd/alpine-system/storage-token.txt').read_text().strip(),'b'*32)
    def test_boot_token_rejects_shell_input(self):
        for token in ('','bad;reboot','a'*31,'a'*33):
            with self.assertRaisesRegex(ValueError,'token'):layout.boot_template(token)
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
