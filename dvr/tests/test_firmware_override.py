import importlib.util,hashlib,json,shutil,struct,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
prepare=load('override_prepare',ROOT/'source/provision/prepare.py');browser=load('override_browser',ROOT/'source/frontend/browser.py')
def digest(data):return hashlib.sha256(data).hexdigest()
class FirmwareOverrideTests(unittest.TestCase):
 def test_newest_numeric_browser_selected(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'bin').mkdir()
   for name in ('chrome.202504071556','chrome.202610221200','chrome.not-a-version','chrome.9'):(p/'bin'/name).touch()
   self.assertEqual(browser.select(p).name,'chrome.202610221200')
 def test_strict_rejects_mismatch_but_explicit_override_accepts_existing_file(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'manifest').write_text('a'*64+'  lib.so\n');(p/'lib.so').write_bytes(b'new target')
   with self.assertRaisesRegex(ValueError,'differs'):prepare.fingerprint_files(p/'manifest',p)
   self.assertEqual(prepare.fingerprint_files(p/'manifest',p,True)[0][0],p/'lib.so')
 def test_override_never_accepts_a_missing_dependency(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'manifest').write_text('a'*64+'  missing\n')
   with self.assertRaisesRegex(ValueError,'missing'):prepare.fingerprint_files(p/'manifest',p,True)
 def test_package_checksum_cannot_be_overridden(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'payload').write_bytes(b'changed');(p/'SHA256SUMS').write_text('a'*64+'  payload\n')
   with self.assertRaisesRegex(ValueError,'Package checksum'):prepare.verify_package(p)
 def test_copy_readback_stays_enforced(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'source').write_bytes(b'good')
   def bad(source,dest):Path(dest).write_bytes(b'corrupt')
   with patch.object(prepare.shutil,'copyfile',bad):
    with self.assertRaisesRegex(ValueError,'copy verification'):prepare.copy_verified([(p/'source','dest')],p/'out')
 def fixture(self,p):
  project=p/'project';(project/'dependencies').mkdir(parents=True);(project/'source/frontend').mkdir(parents=True);shutil.copy2(ROOT/'source/frontend/browser.py',project/'source/frontend/browser.py')
  vendor=p/'vendor';(vendor/'opt/chromium/bin/irkeymap').mkdir(parents=True);(vendor/'opt/chromium/bin/irkeymap/remote.xml').write_text('<map/>');(vendor/'lib').mkdir();(vendor/'lib/target').write_bytes(b'updated');(vendor/'opt/chromium/bin/chrome.202612010000').write_bytes(b'new browser');fonts=p/'fonts';fonts.mkdir();(fonts/'font.ttf').write_bytes(b'new font');(p/'nexus.ko').write_bytes(b'new module')
  (project/'dependencies/vendor-files.sha256').write_text(digest(b'old')+'  lib/target\n');(project/'dependencies/browser-files.sha256').write_text(digest(b'old browser')+'  bin/chrome.202504071556\n');(project/'dependencies/catalog.json').write_text(json.dumps({'downloads':{'fonts':[{'name':'font.ttf','sha256':digest(b'old font')}]},'target_firmware':{'module_sha256':digest(b'old module')}}));return vendor,fonts
 def test_relaxed_dependencies_keep_the_actual_new_browser_filename(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);vendor,fonts=self.fixture(p);files,browsers,catalog=prepare.dependencies(p,vendor,fonts,p/'nexus.ko',True)
   self.assertEqual(browsers[0][1],'bin/chrome.202612010000')
 def test_strict_dependencies_do_not_silently_accept_updates(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);vendor,fonts=self.fixture(p)
   with self.assertRaisesRegex(ValueError,'differs'):prepare.dependencies(p,vendor,fonts,p/'nexus.ko')
