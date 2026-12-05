import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT/relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


imports = load('runtime_inputs', 'tools/import-runtime.py')
package = load('runtime_package', 'tools/package-clean-boot.py')
source = load('source_package', 'tools/package-source.py')


def tar_bytes(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
        for name, raw in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(raw)
            archive.addfile(item, io.BytesIO(raw))
    return buffer.getvalue()


def fixture(root):
    base = tar_bytes({'etc/shadow': b'root:!:0:0:99999:7:::\n',
                      'usr/bin/python3': b'python', 'usr/bin/tvheadend': b'tvh',
                      'usr/sbin/dropbear': b'ssh'})
    icons, logo = b'icons', b'logo'
    runtime = tar_bytes({'runtime/payload/channel-icons.tar.gz': icons,
                         'runtime/payload/apps.tar.gz': tar_bytes({'data/native-frontend/phoenix.png': logo})})
    assets = {'usb-payload/phoenix/base-rootfs.tar.gz': base,
              'usb-payload/phoenix/clean-boot-package.tar.gz': runtime}
    archive = root/'installer.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        for name, raw in assets.items():
            z.writestr(name, raw)
    receipt = {'installer_assets_sha256': {n: imports.digest(b) for n, b in assets.items()},
               'runtime_files_sha256': {n: imports.digest(b) for n, b in
                   {'base-rootfs.tar.gz': base, 'channel-icons.tar.gz': icons, 'phoenix.png': logo}.items()}}
    return archive, receipt


class DistributionTests(unittest.TestCase):
    def test_import_verifies_and_extracts_only_selected_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive, receipt = fixture(root)
            imports.import_assets(archive, root/'inputs', receipt)
            self.assertEqual({p.name for p in (root/'inputs').iterdir()}, set(receipt['runtime_files_sha256']))
            for name, expected in receipt['runtime_files_sha256'].items():
                self.assertEqual(package.sha(root/'inputs'/name), expected)

    def test_corrupt_import_does_not_leave_a_partial_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive, receipt = fixture(root)
            receipt['installer_assets_sha256']['usb-payload/phoenix/base-rootfs.tar.gz'] = '0'*64
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                imports.import_assets(archive, root/'inputs', receipt)
            self.assertFalse((root/'inputs').exists())

    def test_source_export_is_reproducible_and_excludes_inputs_and_notes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'source').mkdir()
            (root/'source/start').write_text('#!/bin/sh\nexit 0\n')
            (root/'BUILDING.md').write_text('Build instructions\n')
            (root/'LOCAL-NOTES.md').write_text('private notes')
            (root/'inputs').mkdir()
            (root/'inputs/runtime.img').write_bytes(b'private runtime')
            source.create(root, root/'first.zip')
            source.create(root, root/'second.zip')
            self.assertEqual((root/'first.zip').read_bytes(), (root/'second.zip').read_bytes())
            with zipfile.ZipFile(root/'first.zip') as z:
                self.assertEqual(set(z.namelist()), {'source/start', 'BUILDING.md', 'SHA256SUMS'})

    def test_runtime_assembly_and_manifest_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive, receipt = fixture(root)
            imports.import_assets(archive, root/'inputs', receipt)
            (root/'INPUTS.json').write_text(json.dumps(receipt))
            # A minimal project fixture isolates package assembly from native compilation.
            for path in [*package.FRONTEND, 'unused']:
                p = root/'source/frontend'/path
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('source\n')
            required = ['source/tuner-manager/'+n for n in package.MANAGER]
            required += ['source/provision/persistence.py', 'source/provision/update.py', 'source/provision/update-public-key.json', 'source/provision/prepare.py', 'source/provision/activate.py',
                         'source/tvheadend/setup.py',
                         'tools/render-device-config.py', 'dependencies/catalog.json',
                         'dependencies/vendor-files.sha256', 'dependencies/browser-files.sha256',
                         'dependencies/channel-icons.tsv', 'source/boot/rootfs/etc/inittab']
            for name in required:
                p = root/name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('fixture\n')
            dist = root/'native'
            dist.mkdir()
            for name in package.BINARIES:
                (dist/name).write_bytes(b'native-output-fixture')
            outputs = {n: package.sha(dist/n) for n in package.BINARIES}
            lock = {'inputs': {'source/frontend/browser.py': package.sha(root/'source/frontend/browser.py')}, 'outputs': outputs}
            (dist/'native-source-lock.json').write_text(json.dumps(lock))
            (dist/'verification.json').write_text(json.dumps([{'file': n, 'sha256': h, 'release_metadata_verified': True} for n, h in outputs.items()]))
            with patch.object(package, 'ROOT', root):
                bundle = package.assemble(root/'inputs/base-rootfs.tar.gz', dist, root/'output', root/'inputs/channel-icons.tar.gz', root/'inputs/phoenix.png')
            with tarfile.open(bundle, 'r:gz') as t:
                names = t.getnames()
                self.assertNotIn('output/project/source/frontend/unused', names)
                self.assertTrue(all(m.uid == 0 and m.gid == 0 and m.mtime == 0 for m in t.getmembers()))
                manifest = t.extractfile('output/SHA256SUMS').read()
                self.assertNotIn(b'\r', manifest)
                for line in manifest.decode('ascii').splitlines():
                    expected, name = line.split('  ', 1)
                    self.assertEqual(hashlib.sha256(t.extractfile('output/'+name).read()).hexdigest(), expected)
            (root/'source/frontend/browser.py').write_text('modified source')
            with patch.object(package, 'ROOT', root), self.assertRaisesRegex(ValueError, 'Source differs'):
                package.assemble(root/'inputs/base-rootfs.tar.gz', dist, root/'refused', root/'inputs/channel-icons.tar.gz', root/'inputs/phoenix.png')
            self.assertFalse((root/'refused').exists())
