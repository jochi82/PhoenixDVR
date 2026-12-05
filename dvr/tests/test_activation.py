import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('activate_package',ROOT/'source/provision/activate.py')
activate=importlib.util.module_from_spec(spec);spec.loader.exec_module(activate)


class ActivationTests(unittest.TestCase):
    def fixture(self, directory):
        disk=Path(directory);candidate=disk/'candidates/test';system=candidate/'alpine-system'
        (disk/'alpine-system/data').mkdir(parents=True)
        (disk/'alpine-system/data/version').write_text('old')
        (system/'data').mkdir(parents=True);(system/'data/version').write_text('new')
        (disk/'phoenix-pvr').mkdir();(disk/'phoenix-pvr/storage-id.txt').write_bytes(b'ALPINE_RECORDING_DISK_V1\n')
        store=disk/'phoenix-pvr'
        (store/'settings').mkdir();(store/'settings/.initialized').write_text('ready')
        (store/'settings/frontend.json').write_text('{"username":"existing","password":"preserved"}')
        (store/'tvheadend/config').mkdir(parents=True)
        (store/'tvheadend/config/user-preferences').write_text('preserve these bytes')
        (disk/'network-icons/australian-tv-network-logo-icons-master/colour').mkdir(parents=True)
        return disk,candidate,system

    def invoke(self, disk, candidate, system):
        with patch.object(activate,'DISK',disk), \
             patch.object(activate,'verify',return_value=(system,{'package_id':'test'})), \
             patch.object(activate,'check_recordings'), \
             patch.object(activate.os,'geteuid',return_value=0,create=True), \
             patch.object(activate.os,'sync',create=True), patch.object(activate.os,'chdir'), \
             patch.object(activate.subprocess,'run') as run, \
             patch('sys.argv',['activate.py','--candidate',str(candidate),'--apply']):
            activate.main()
            return run.call_args_list

    def test_complete_cutover_retains_old_tree_and_recording_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            disk,candidate,system=self.fixture(directory)
            calls=self.invoke(disk,candidate,system)
            self.assertEqual((disk/'alpine-system/data/version').read_text(),'new')
            self.assertEqual((disk/'alpine-system.before-test/data/version').read_text(),'old')
            self.assertEqual((disk/'alpine-system.before-test/recording-storage-id.before').read_bytes(),b'ALPINE_RECORDING_DISK_V1\n')
            self.assertEqual((disk/'phoenix-pvr/storage-id.txt').read_text(),'ALPINE_RECORDING_DISK_V1\n')
            self.assertEqual((disk/'phoenix-pvr/tvheadend/config/user-preferences').read_text(),'preserve these bytes')
            self.assertEqual(json.loads((disk/'phoenix-pvr/settings/frontend.json').read_text())['password'],'preserved')
            self.assertEqual(calls[0].args[0],['/usr/local/sbin/data-stop'])
            self.assertEqual(calls[-1].args[0],['umount',str(disk)])

    def test_error_after_new_tree_and_marker_are_installed_restores_both(self):
        with tempfile.TemporaryDirectory() as directory:
            disk,candidate,system=self.fixture(directory)
            original=Path.write_text
            def write(path,*args,**kwargs):
                if path==candidate/'activation.json': raise OSError('simulated journal failure')
                return original(path,*args,**kwargs)
            with patch.object(Path,'write_text',write):
                with self.assertRaisesRegex(OSError,'journal failure'):
                    self.invoke(disk,candidate,system)
            self.assertEqual((disk/'alpine-system/data/version').read_text(),'old')
            self.assertEqual((system/'data/version').read_text(),'new')
            self.assertEqual((disk/'phoenix-pvr/storage-id.txt').read_bytes(),b'ALPINE_RECORDING_DISK_V1\n')

    def test_recording_guard_prevents_any_service_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            disk,candidate,system=self.fixture(directory)
            with patch.object(activate,'DISK',disk), \
                 patch.object(activate,'verify',return_value=(system,{'package_id':'test'})), \
                 patch.object(activate,'check_recordings',side_effect=ValueError('Recording active')), \
                 patch.object(activate.os,'geteuid',return_value=0,create=True), \
                 patch.object(activate.subprocess,'run') as run, \
                 patch('sys.argv',['activate.py','--candidate',str(candidate),'--apply']):
                with self.assertRaisesRegex(ValueError,'Recording active'): activate.main()
                run.assert_not_called()

    def test_unready_boot_manifest_is_rejected_before_hardware_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            disk,candidate,system=self.fixture(directory)
            (candidate/'candidate.json').write_text(json.dumps({'state':'ready','files':{}}))
            with patch.object(activate,'DISK',disk):
                with self.assertRaisesRegex(ValueError,'critical boot'):
                    activate.verify(candidate)
    def test_failed_first_namespace_transition_restores_original_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            disk,candidate,system=self.fixture(directory)
            module=activate.persistence_module();legacy=disk/module.LEGACY_STORE_NAME
            (disk/'phoenix-pvr').rename(legacy)
            original=Path.write_text
            def write(path,*args,**kw):
                if path==candidate/'activation.json':raise OSError('journal failure')
                return original(path,*args,**kw)
            with patch.object(Path,'write_text',write):
                with self.assertRaisesRegex(OSError,'journal failure'):self.invoke(disk,candidate,system)
            self.assertTrue(legacy.is_dir());self.assertFalse((disk/'phoenix-pvr').exists())
            self.assertEqual((disk/'alpine-system/data/version').read_text(),'old')
            self.assertEqual((legacy/'tvheadend/config/user-preferences').read_text(),'preserve these bytes')
