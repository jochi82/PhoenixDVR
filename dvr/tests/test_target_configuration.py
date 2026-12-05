import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('configuration_prepare', ROOT/'source/provision/prepare.py')
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


class ConfigurationPolicyTests(unittest.TestCase):
    def test_target_configuration_presence_and_copy_integrity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            relative = 'home/hybroad/share/.DTV_frontend_config.cfg'
            config = root/'target'/relative
            config.parent.mkdir(parents=True)
            config.write_bytes(b'unit-specific settings')
            manifest = root/'vendor-files.sha256'
            manifest.write_text('PRESENT  '+relative+'  Required target configuration\n')
            files = prepare.fingerprint_files(manifest, root/'target')
            prepare.copy_verified(files, root/'copy')
            self.assertEqual((root/'copy'/relative).read_bytes(), config.read_bytes())
            config.unlink()
            with self.assertRaisesRegex(ValueError, 'missing'):
                prepare.fingerprint_files(manifest, root/'target')

    def test_native_reference_hash_is_still_required(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'lib.so').write_bytes(b'unknown firmware')
            manifest = root/'vendor-files.sha256'
            manifest.write_text('0'*64+'  lib.so\n')
            with self.assertRaisesRegex(ValueError, 'differs'):
                prepare.fingerprint_files(manifest, root)
