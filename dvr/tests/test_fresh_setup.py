import importlib.util,json,shutil,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
p=load('fresh_persistence',ROOT/'source/provision/persistence.py')
f=load('persistence_fixtures',ROOT/'tests/test_persistence.py')
a=load('activation_fixtures',ROOT/'tests/test_activation.py')
def seed(data):
 f.write(data/'native-frontend/config.json',{'username':'fresh','password':'new','dvr_config_uuid':'default'})
 f.write(data/'tvheadend/config/config',{})
 f.write(data/'tvheadend/config/profile/pass',{'class':'profile-mpegts','name':'pass'})
 f.write(data/'tvheadend/config/dvr/config/default',{'name':'','storage':''})
 (data/'tvheadend/config/accesscontrol').mkdir(parents=True,exist_ok=True)
 (data/'phoenix').mkdir(parents=True,exist_ok=True);(data/'phoenix/firstboot-pending').touch()
def fixture(root):
 disk,data=f.PersistenceTests().fixture(root);store=p.initialize(data,disk)
 f.write(store/'tvheadend/config/dvr/log/recording',{'stop':1,'channel':'old-channel','channelname':'Kept channel','files':[{'filename':str(store/'recordings/keep.ts')}],'removal':1})
 new=root/'new/data';seed(new);backup=disk/'phoenix-settings-backups/test'
 return disk,store,new,backup
class FreshSetupTests(unittest.TestCase):
 def test_fresh_setup_archives_preferences_and_retains_media_and_catalogue(self):
  with tempfile.TemporaryDirectory() as d:
   disk,store,new,backup=fixture(Path(d));media=store/'recordings/keep.ts';inode=media.stat().st_ino
   self.assertEqual(p.fresh_setup(new,disk,backup),1)
   self.assertEqual(media.stat().st_ino,inode);self.assertEqual(media.read_bytes(),b'recorded data')
   self.assertEqual(json.loads((store/'settings/frontend.json').read_text())['username'],'fresh')
   self.assertTrue((store/'settings/firstboot-pending').exists());self.assertFalse((store/'settings/setup-accepted').exists())
   self.assertFalse((store/'settings/tuning/muxes.txt').exists());self.assertTrue((backup/'settings/setup-accepted').exists())
   self.assertFalse((store/'tvheadend/config/channel').exists());self.assertTrue((backup/'tvheadend-config/channel/config/channel').exists())
   value=json.loads((store/'tvheadend/config/dvr/log/recording').read_text());self.assertEqual(value['channel'],'');self.assertEqual(value['config_name'],'default');self.assertEqual(value['removal'],2147483647)
 def test_rollback_restores_all_original_shared_state(self):
  with tempfile.TemporaryDirectory() as d:
   disk,store,new,backup=fixture(Path(d));before=f.snapshot(store);p.fresh_setup(new,disk,backup);p.restore_setup(disk,backup)
   self.assertEqual(f.snapshot(store),before);self.assertTrue((backup/'failed-new-settings').exists())
 def test_initialization_error_restores_archived_settings(self):
  with tempfile.TemporaryDirectory() as d:
   disk,store,new,backup=fixture(Path(d));before=f.snapshot(store)
   with patch.object(p,'initialize',side_effect=OSError('init failed')):
    with self.assertRaisesRegex(OSError,'init failed'):p.fresh_setup(new,disk,backup)
   self.assertEqual(f.snapshot(store),before)
 def test_existing_backup_is_rejected_without_changing_state(self):
  with tempfile.TemporaryDirectory() as d:
   disk,store,new,backup=fixture(Path(d));before=f.snapshot(store);backup.mkdir(parents=True)
   with self.assertRaisesRegex(ValueError,'already exists'):p.fresh_setup(new,disk,backup)
   self.assertEqual(f.snapshot(store),before)
 def test_late_activation_failure_restores_original_core_and_shared_settings(self):
  with tempfile.TemporaryDirectory() as d:
   disk,candidate,system=a.ActivationTests().fixture(d);seed(system/'data');before=f.snapshot(disk/'phoenix-pvr');original=Path.write_text
   def write(path,*args,**kw):
    if path==candidate/'activation.json':raise OSError('journal failed')
    return original(path,*args,**kw)
   act=a.activate
   with patch.object(act,'DISK',disk),patch.object(act,'verify',return_value=(system,{'package_id':'test','fresh_setup':True})),patch.object(act,'check_recordings'),patch.object(act.os,'geteuid',return_value=0,create=True),patch.object(act.os,'sync',create=True),patch.object(act.os,'chdir'),patch.object(act.subprocess,'run'),patch.object(Path,'write_text',write),patch('sys.argv',['activate.py','--candidate',str(candidate),'--apply']):
    with self.assertRaisesRegex(OSError,'journal failed'):act.main()
   self.assertEqual((disk/'alpine-system/data/version').read_text(),'old');self.assertEqual(f.snapshot(disk/'phoenix-pvr'),before)
