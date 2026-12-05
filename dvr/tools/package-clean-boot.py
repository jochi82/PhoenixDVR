"""Assemble the Phoenix runtime from verified inputs and native release outputs."""
import argparse
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import tarfile

ROOT = Path(__file__).resolve().parents[1]
BINARIES = ('mkindex', 'phoenix-player', 'player-controls.so', 'player-status.so', 'player-livefile.so', 'tuner-manager', 'wifi-dma')
FRONTEND = ('browser.py', 'initial_setup.py', 'frontend.py', 'html_frontend.py', 'epg_settings.py', 'wifi_settings.py', 'network_settings.py', 'xmltv.py', 'version.txt', 'guide.py', 'guide.js', 'guide.css', 'menu.html', 'control.sh', 'html-control.sh')
NATIVE_DIRS = {'tuner-manager': 'tuner-manager/', 'wifi-dma': 'wifi/'}
MANAGER = ('autostart.sh', 'control.sh', 'launch.sh', 'sweep.py', 'capacity.py')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def pack(output, files):
    with Path(output).open('wb') as raw, gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=0) as zipped, tarfile.open(fileobj=zipped, mode='w', format=tarfile.GNU_FORMAT) as archive:
        for name, source in sorted(files):
            data = Path(source).read_bytes()
            item = tarfile.TarInfo(name)
            item.size = len(data)
            item.mode = 0o755 if name.endswith(('.sh', '.py')) or Path(name).name in BINARIES else 0o644
            item.uid = item.gid = 0
            item.uname = item.gname = 'root'
            item.mtime = 0
            archive.addfile(item, io.BytesIO(data))


def assemble(rootfs, dist, output, icons, logo, installer_package=None):
    rootfs, dist, output, icons, logo = map(Path, (rootfs, dist, output, icons, logo))
    bundle = output.with_suffix('.tar.gz')
    if output.exists() or bundle.exists():
        raise ValueError('Package output must not already exist')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', output.name):
        raise ValueError('Invalid runtime package name')
    inputs = json.loads((ROOT/'INPUTS.json').read_text())['runtime_files_sha256']
    for name, path in (('base-rootfs.tar.gz', rootfs), ('channel-icons.tar.gz', icons), ('phoenix.png', logo)):
        if sha(path) != inputs[name]:
            raise ValueError('Runtime dependency hash mismatch: '+name)
    lock = json.loads((dist/'native-source-lock.json').read_text())
    for relative, expected in lock['inputs'].items():
        if sha(ROOT/relative) != expected:
            raise ValueError('Source differs from native build: '+relative)
    verified = {row['file']: row for row in json.loads((dist/'verification.json').read_text())}
    for name in BINARIES:
        digest = sha(dist/name)
        if lock['outputs'].get(name) != digest or verified.get(name, {}).get('sha256') != digest:
            raise ValueError('Native build receipt mismatch: '+name)
        if not verified[name].get('release_metadata_verified'):
            raise ValueError('Native release metadata check missing: '+name)
    with tarfile.open(rootfs, 'r:gz') as archive:
        # Alpine ships usr/bin/python3 as a symlink to the versioned interpreter.
        members = {m.name.removeprefix('./'): m for m in archive if m.isfile() or m.issym()}
        if not members.get('etc/shadow') or not members['etc/shadow'].isfile():
            raise ValueError('Incomplete base rootfs: etc/shadow')
        for required in ('usr/bin/python3', 'usr/bin/tvheadend', 'usr/sbin/dropbear', 'etc/shadow'):
            if required not in members:
                raise ValueError('Incomplete base rootfs: '+required)
        if any('dropbear_' in n and n.endswith('_host_key') for n in members) or 'root/.ssh/authorized_keys' in members:
            raise ValueError('Private identity in base rootfs')
        shadow = archive.extractfile(members['etc/shadow']).read().decode()
        if not any(line.startswith('root:!:') for line in shadow.splitlines()):
            raise ValueError('Distributed root account is not locked')
    output.mkdir(parents=True)
    (output/'payload').mkdir()
    shutil.copyfile(rootfs, output/'payload/base-rootfs.tar.gz')
    shutil.copyfile(icons, output/'payload/channel-icons.tar.gz')
    apps = [(ROOT/'source/frontend'/n, 'data/native-frontend/'+n) for n in FRONTEND]
    apps += [(logo, 'data/native-frontend/phoenix.png')]
    apps += [(ROOT/'source/tuner-manager'/n, 'data/nexus-tuner-manager/'+n) for n in MANAGER]
    apps += [(ROOT/'source/provision/persistence.py', 'data/phoenix/persistence.py'),
             (ROOT/'source/provision/update.py', 'data/phoenix/update.py'),
             (ROOT/'source/provision/update-public-key.json', 'data/phoenix/update-public-key.json'),
             (ROOT/'source/tvheadend/setup.py', 'data/phoenix/tvheadend/setup.py'),
             (ROOT/'dependencies/channel-icons.tsv', 'data/phoenix/tvheadend/channel-icons.tsv')]
    for name in BINARIES:
        apps.append((dist/name, 'data/nexus-loader-test-v1/opt/'+NATIVE_DIRS.get(name, 'frontend/')+name))
    pack(output/'payload/apps.tar.gz', [(name, path) for path, name in apps])
    required = ['tools/render-device-config.py', 'source/frontend/browser.py', 'source/provision/persistence.py',
                'source/tvheadend/setup.py',
                'dependencies/catalog.json', 'dependencies/browser-files.sha256', 'dependencies/vendor-files.sha256']
    required += [p.relative_to(ROOT).as_posix() for p in (ROOT/'source/boot').rglob('*') if p.is_file()]
    for relative in sorted(required):
        destination = output/'project'/relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT/relative, destination)
    for name in ('prepare.py', 'activate.py'):
        shutil.copyfile(ROOT/'source/provision'/name, output/name)
    manifest = {'format': 1, 'id': output.name, 'rootfs_sha256': sha(rootfs),
                'native': {n: sha(dist/n) for n in BINARIES}}
    (output/'MANIFEST.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8', newline='\n')
    files = sorted(p for p in output.rglob('*') if p.is_file())
    (output/'SHA256SUMS').write_bytes(''.join(sha(p)+'  '+p.relative_to(output).as_posix()+'\n' for p in files).encode('ascii'))
    pack(bundle, [(output.name+'/'+p.relative_to(output).as_posix(), p) for p in output.rglob('*') if p.is_file()])
    Path(str(bundle)+'.sha256').write_bytes((sha(bundle)+'  '+bundle.name+'\n').encode('ascii'))
    if installer_package:
        # USB installer form: the base image is a separate payload file, so the package
        # omits it; SHA256SUMS still lists it and the installer checks it beside the package.
        installer_package = Path(installer_package)
        pack(installer_package, [(output.name+'/'+p.relative_to(output).as_posix(), p) for p in output.rglob('*')
                                 if p.is_file() and p.relative_to(output).as_posix() != 'payload/base-rootfs.tar.gz'])
        Path(str(installer_package)+'.sha256').write_bytes((sha(installer_package)+'  '+installer_package.name+'\n').encode('ascii'))
    return bundle


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('rootfs', 'dist', 'output', 'icons', 'logo'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--installer-package', type=Path, help='Also write the USB installer form without the base image')
    args = parser.parse_args()
    print('RUNTIME_PACKAGE_CREATED', assemble(args.rootfs, args.dist, args.output, args.icons, args.logo, args.installer_package))
