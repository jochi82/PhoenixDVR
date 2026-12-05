import hashlib
import json
import importlib.util
import tempfile
import unittest
import zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('release_export',ROOT/'tools/package-source.py')
export=importlib.util.module_from_spec(spec);spec.loader.exec_module(export)
class ReleaseMetadataTests(unittest.TestCase):
 def test_license_required_and_exported(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)/'project';root.mkdir();(root/'PROJECT.json').write_text('{}')
   for data in (None,b''):
    if data is not None:(root/'LICENSE').write_bytes(data)
    with self.assertRaisesRegex(ValueError,'LICENSE'):export.entries(root)
   (root/'LICENSE').write_bytes(b'Fixture license')
   output=Path(d)/'source.zip';export.create(root,output)
   with zipfile.ZipFile(output) as z:self.assertEqual(z.read('LICENSE'),b'Fixture license')

 def test_export_pins_final_installer_without_mutating_input_receipt(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory)/'project';root.mkdir();installer=Path(directory)/'installer.zip'
   names=['base-rootfs.tar.gz', 'clean-boot-package.tar.gz', 'check-busybox', 'check-ld-musl-armhf.so.1'];receipt={'baseline_files_sha256':{'usb-payload/phoenix/'+n:'0'*64 for n in names}}
   original=json.dumps(receipt).encode();(root/'BASELINE.json').write_bytes(original)
   with zipfile.ZipFile(installer,'w') as z:
    for n in names:z.writestr('usb-payload/phoenix/'+n,('final '+n).encode())
   with self.assertRaisesRegex(ValueError,'companion installer'):export.create(root,Path(directory)/'unbound.zip')
   self.assertFalse((Path(directory)/'unbound.zip').exists())
   output=Path(directory)/'source.zip';export.create(root,output,installer=installer)
   self.assertEqual((root/'BASELINE.json').read_bytes(),original)
   with zipfile.ZipFile(output) as z:
    pinned=json.loads(z.read('BASELINE.json'))['baseline_files_sha256']
    for n in names:self.assertEqual(pinned['usb-payload/phoenix/'+n],hashlib.sha256(('final '+n).encode()).hexdigest())
    for line in z.read('SHA256SUMS').decode().splitlines():
     digest,name=line.split(None,1);self.assertEqual(digest,hashlib.sha256(z.read(name)).hexdigest())
   with zipfile.ZipFile(installer,'w') as z:z.writestr('unrelated',b'no assets')
   with self.assertRaisesRegex(ValueError,'Missing or duplicate'):export.create(root,Path(directory)/'missing.zip',installer=installer)

if __name__=='__main__':unittest.main()
