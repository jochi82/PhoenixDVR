import hashlib
import importlib.util
from pathlib import Path
import tarfile
import tempfile
import unittest
import zipfile
ROOT=Path(__file__).resolve().parents[1]
s=importlib.util.spec_from_file_location('icon_download',ROOT/'tools/download-channel-icons.py');icons=importlib.util.module_from_spec(s);s.loader.exec_module(icons)

class IconDependencyTests(unittest.TestCase):
    def test_only_public_colour_assets_and_license_are_packaged_reproducibly(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);source=d/'upstream.zip'
            with zipfile.ZipFile(source,'w') as a:
                a.writestr('repo/colour/abc tv.png',b'png');a.writestr('repo/LICENSE',b'license')
                a.writestr('repo/black/abc tv.png',b'other');a.writestr('repo/colour/../../escape.png',b'bad')
            digest=hashlib.sha256(source.read_bytes()).hexdigest()
            icons.build_archive(source,d/'first.tar.gz',digest);icons.build_archive(source,d/'second.tar.gz',digest)
            self.assertEqual((d/'first.tar.gz').read_bytes(),(d/'second.tar.gz').read_bytes())
            with tarfile.open(d/'first.tar.gz') as a:
                self.assertEqual(set(a.getnames()),{'australian-tv-network-logo-icons-master/colour/abc tv.png','australian-tv-network-logo-icons-master/LICENSE'})
    def test_checksum_failure_preserves_the_existing_payload(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);source=d/'bad.zip';source.write_bytes(b'bad');out=d/'icons.tar.gz';out.write_bytes(b'previous')
            with self.assertRaisesRegex(ValueError,'checksum'):icons.build_archive(source,out,'0'*64)
            self.assertEqual(out.read_bytes(),b'previous')

if __name__=='__main__':unittest.main()
