"""Build a signed, code-only update from an assembled Phoenix runtime."""
import argparse
import base64
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('updater', ROOT/'source/provision/update.py')
updater = importlib.util.module_from_spec(spec); spec.loader.exec_module(updater)


def build(runtime, signing_key, output, public_key=None):
    output = Path(output)
    if output.exists(): raise ValueError('Update output already exists')
    files, modes = {}, {}
    with tarfile.open(runtime) as archive:
        members = {m.name: m for m in archive if m.isfile()}
        app = next(m for name, m in members.items() if name.endswith('/payload/apps.tar.gz'))
        with tarfile.open(fileobj=io.BytesIO(archive.extractfile(app).read())) as apps:
            for member in apps:
                name = member.name.removeprefix('./')
                if member.isfile() and updater.allowed(name):
                    files[name] = apps.extractfile(member).read(); modes[name] = 0o755 if name.endswith(('.py', '.sh', '.so')) or name.endswith(('/mkindex', '/tuner-manager', '/phoenix-player', '/wifi-dma')) else 0o644
        for name, member in members.items():
            marker = '/project/source/boot/'
            if marker in name:
                target = name.split(marker, 1)[1]
                if target == 'hdd/alpine-init': target = 'boot/alpine-init'
                if updater.allowed(target):
                    files[target] = archive.extractfile(member).read(); modes[target] = 0o755
    version = files['data/native-frontend/version.txt'].decode().strip()
    manifest = {'format': 1, 'version': version, 'kernel': '4.1.20-1.9', 'alpine': '3.24.3',
                'settings_migration': 'none', 'files': {name: {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'mode': modes[name]} for name, data in sorted(files.items())}}
    storage_files={'rootfs/usr/local/lib/phoenix_storage.py','rootfs/etc/phoenix/storage-resolve.sh',
                   'rootfs/usr/local/sbin/recording-disk','boot/alpine-init'}
    if storage_files<=files.keys():manifest['storage_policy']='identity-v1'
    raw = (json.dumps(manifest, sort_keys=True, separators=(',', ':'))+'\n').encode()
    key_path = public_key or ROOT/'source/provision/update-public-key.json'
    contents = {'manifest.json': raw, **{'files/'+name: data for name, data in files.items()}}
    if signing_key:
        key = json.loads(Path(signing_key).read_text())
        n, d = (int.from_bytes(base64.b64decode(key[name], validate=True), 'big') for name in ('n', 'd'))
        size = (n.bit_length()+7)//8
        info = bytes.fromhex('3031300d060960864801650304020105000420')+hashlib.sha256(raw).digest()
        encoded = b'\x00\x01'+b'\xff'*(size-len(info)-3)+b'\x00'+info
        signature = pow(int.from_bytes(encoded, 'big'), d, n).to_bytes(size, 'big')
        updater.verify_signature(raw, signature, json.loads(Path(key_path).read_text()))
        contents['signature.bin'] = signature
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('wb') as stream, gzip.GzipFile(fileobj=stream, mode='wb', filename='', mtime=0) as zipped, tarfile.open(fileobj=zipped, mode='w', format=tarfile.GNU_FORMAT) as archive:
        for name, data in sorted(contents.items()):
            member = tarfile.TarInfo(name); member.size = len(data); member.mode = 0o644
            archive.addfile(member, io.BytesIO(data))
    updater.package(output, key=key_path, allow_unsigned=not signing_key)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    Path(str(output)+'.sha256').write_bytes((digest+'  '+output.name+'\n').encode('ascii'))
    return {'version': version, 'files': len(files), 'sha256': digest, 'contains_credentials': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--signing-key', type=Path)
    mode.add_argument('--unsigned', action='store_true', help='Build an explicitly unsigned package requiring user approval')
    parser.add_argument('--public-key', type=Path, help='Public key matching a custom publisher signing key')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.runtime, args.signing_key, args.output, args.public_key), indent=2))
