import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('persistent_state',ROOT/'source/provision/persistence.py')
p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)

def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value))

def snapshot(root):
    return {x.relative_to(root).as_posix():x.read_bytes() for x in root.rglob('*') if x.is_file()}

class PersistenceTests(unittest.TestCase):
    def fixture(self,root):
        disk=root/'disk';disk.mkdir();data=root/'core/data';data.mkdir(parents=True)
        old=disk/p.LEGACY_STORE_NAME;(old/'recordings').mkdir(parents=True)
        (old/'storage-id.txt').write_text(p.MARKER);(old/'recordings/keep.ts').write_bytes(b'recorded data')
        config=data/'tvheadend/config';(config/'accesscontrol').mkdir(parents=True)
        write(config/'config',{'server_name':'My server','language_ui':'en_GB'})
        write(config/'profile/pass',{'class':'profile-mpegts','name':'pass','shield':True})
        write(config/'profile/htsp',{'class':'profile-htsp','name':'htsp','shield':True})
        write(config/'profile/mkv',{'class':'profile-matroska','name':'matroska','shield':True})
        write(config/'profile/webtv',{'class':'profile-transcode','name':'webtv','shield':True})
        write(config/'dvr/config/default',{'name':'','profile':'mkv','storage':str(old/'recordings'),'retention-days':365,'custom':'keep'})
        write(config/'dvr/log/recording',{'filename':str(old/'recordings/keep.ts'),'state':'completed'})
        write(config/'accesscontrol/user',{'username':'my-user','profiles':['mkv','htsp'],'profile':['mkv','htsp'],'admin':True})
        write(config/'channel/config/channel',{'name':'My chosen channel','number':21})
        write(data/'native-frontend/config.json',{'username':'existing','password':'secret','dvr_config_uuid':'default'})
        (data/'phoenix').mkdir();(data/'phoenix/setup-accepted').touch();(data/'phoenix/timezone').write_text('Europe/London')
        (data/'nexus-loader-test-v1/opt/tuner-manager').mkdir(parents=True)
        (data/'nexus-loader-test-v1/opt/tuner-manager/muxes.txt').write_text('177500000 7 VHF 6')
        icons=disk/'network-icons'/p.LOGO_FOLDER/'colour';icons.mkdir(parents=True);(icons/'abc tv.png').write_bytes(b'logo')
        return disk,data

    def test_migration_preserves_recordings_preferences_and_schedules(self):
        with tempfile.TemporaryDirectory() as d:
            disk,data=self.fixture(Path(d));store=p.initialize(data,disk)
            self.assertFalse((disk/p.LEGACY_STORE_NAME).exists())
            self.assertEqual((store/'recordings/keep.ts').read_bytes(),b'recorded data')
            config=store/'tvheadend/config'
            self.assertEqual({v.name for v in (config/'profile').iterdir()},{'pass','htsp'})
            cfg=json.loads((config/'config').read_text());self.assertEqual(cfg['server_name'],'My server');self.assertEqual(cfg['chiconscheme'],1)
            dvr=json.loads((config/'dvr/config/default').read_text());self.assertEqual(dvr['retention-days'],365);self.assertEqual(dvr['custom'],'keep')
            self.assertEqual(dvr['profile'],'pass');self.assertEqual(dvr['storage'],str(store/'recordings'))
            self.assertEqual(json.loads((config/'dvr/log/recording').read_text())['filename'],str(store/'recordings/keep.ts'))
            self.assertEqual(json.loads((config/'accesscontrol/user').read_text())['profiles'],['pass','htsp'])
            self.assertEqual(json.loads((config/'accesscontrol/user').read_text())['profile'],['pass','htsp'])
            self.assertEqual(json.loads((config/'channel/config/channel').read_text())['name'],'My chosen channel')
            self.assertTrue((store/'settings/setup-accepted').exists());self.assertFalse((store/'settings/firstboot-pending').exists())
            self.assertEqual(json.loads((config/'profiles').read_text()),{})
            self.assertEqual(json.loads((config/'transcoder/profiles').read_text()),{})

    def test_core_upgrade_cannot_replace_existing_user_settings_or_credentials(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);disk,data=self.fixture(root);store=p.initialize(data,disk)
            before=snapshot(store)
            new=root/'new-core/data';(new/'phoenix').mkdir(parents=True);(new/'phoenix/firstboot-pending').touch()
            write(new/'native-frontend/config.json',{'username':'factory','password':'different'})
            p.initialize(new,disk)
            self.assertEqual(snapshot(store),before)
            self.assertEqual((new/'nexus-loader-test-v1/opt/tuner-manager/muxes.txt').read_text(),'177500000 7 VHF 6')
            self.assertEqual(json.loads((store/'settings/frontend.json').read_text())['username'],'existing')

    def test_invalid_marker_does_not_move_existing_data(self):
        with tempfile.TemporaryDirectory() as d:
            disk,data=self.fixture(Path(d));old=disk/p.LEGACY_STORE_NAME;(old/'storage-id.txt').write_text('wrong')
            with self.assertRaisesRegex(ValueError,'identity differs'):p.initialize(data,disk)
            self.assertTrue(old.exists());self.assertFalse((disk/p.STORE_NAME).exists())

    def test_ambiguous_two_store_layout_is_not_merged_or_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            disk,data=self.fixture(Path(d));(disk/p.STORE_NAME).mkdir()
            with self.assertRaisesRegex(ValueError,'Both storage'):p.initialize(data,disk)
            self.assertTrue((disk/p.LEGACY_STORE_NAME/'recordings/keep.ts').exists())

    def test_missing_approval_does_not_restore_a_stale_chroot_approval(self):
        with tempfile.TemporaryDirectory() as d:
            disk,data=self.fixture(Path(d));store=p.initialize(data,disk)
            runtime=data/'nexus-loader-test-v1/opt/tuner-manager'
            (runtime/'muxes.txt.ready').write_text('stale')
            p.initialize(data,disk)
            self.assertFalse((runtime/'muxes.txt.ready').exists())

    def test_fresh_install_gets_factory_state_and_creates_recordings_directory(self):
        with tempfile.TemporaryDirectory() as d:
            disk,data=self.fixture(Path(d));(data/'phoenix/setup-accepted').unlink();(data/'phoenix/firstboot-pending').touch()
            store=p.initialize(data,disk)
            self.assertTrue((store/'recordings').is_dir());self.assertTrue((store/'settings/firstboot-pending').exists())

    def test_ssh_starts_even_when_persistent_initialization_fails(self):
        code=(ROOT/'source/boot/rootfs/usr/local/sbin/network-start').read_text()
        self.assertLess(code.index('/usr/sbin/dropbear'),code.index('[ "$persistent_ready" = 1 ]'))

    def test_supported_custom_profile_and_unrelated_cache_preferences_survive(self):
        with tempfile.TemporaryDirectory() as d:
            disk,data=self.fixture(Path(d));config=data/'tvheadend/config'
            write(config/'profile/custom',{'class':'profile-mpegts','name':'my-pass'})
            write(config/'dvr/config/default',{'name':'','profile':'custom','storage':str(disk/p.LEGACY_STORE_NAME/'recordings')})
            write(config/'imagecache/config',{'enabled':False,'ignore_sslcert':True,'ok_period':48})
            store=p.initialize(data,disk);saved=store/'tvheadend/config'
            self.assertEqual(json.loads((saved/'dvr/config/default').read_text())['profile'],'custom')
            cache=json.loads((saved/'imagecache/config').read_text());self.assertTrue(cache['enabled']);self.assertTrue(cache['ignore_sslcert']);self.assertEqual(cache['ok_period'],48)

if __name__=='__main__':unittest.main()
