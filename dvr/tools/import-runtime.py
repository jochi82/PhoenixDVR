"""Import verified public runtime dependencies from an installer archive."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def import_assets(archive, output, receipt):
    output = Path(output)
    if output.exists():
        raise ValueError('Input directory already exists; select a new output')
    with zipfile.ZipFile(archive) as source:
        selected = {}
        for relative, expected in receipt['installer_assets_sha256'].items():
            matches = [m for m in source.infolist()
                       if m.filename == relative or m.filename.endswith('/'+relative)]
            if len(matches) != 1:
                raise ValueError('Missing or ambiguous runtime asset: '+relative)
            raw = source.read(matches[0])
            if digest(raw) != expected:
                raise ValueError('Runtime asset hash mismatch: '+relative)
            selected[Path(relative).name] = raw
    files = {'base-rootfs.tar.gz': selected['base-rootfs.tar.gz']}
    with tarfile.open(fileobj=io.BytesIO(selected['clean-boot-package.tar.gz']), mode='r:gz') as runtime:
        for name in ('payload/channel-icons.tar.gz', 'payload/apps.tar.gz'):
            matches = [m for m in runtime.getmembers() if m.isfile() and m.name.endswith('/'+name)]
            if len(matches) != 1:
                raise ValueError('Missing or ambiguous package asset: '+name)
            raw = runtime.extractfile(matches[0]).read()
            if name.endswith('channel-icons.tar.gz'):
                files['channel-icons.tar.gz'] = raw
            else:
                with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as apps:
                    matches = [m for m in apps.getmembers() if m.isfile() and m.name.lstrip('./') == 'data/native-frontend/phoenix.png']
                    if len(matches) != 1:
                        raise ValueError('Missing or ambiguous application logo')
                    files['phoenix.png'] = apps.extractfile(matches[0]).read()
    for name, expected in receipt['runtime_files_sha256'].items():
        if digest(files[name]) != expected:
            raise ValueError('Runtime dependency hash mismatch: '+name)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='runtime-import-', dir=output.parent) as folder:
        stage = Path(folder)/'runtime'
        stage.mkdir()
        for name, raw in files.items():
            (stage/name).write_bytes(raw)
        stage.rename(output)
    return {'assets_imported': len(files), 'hashes_verified': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=Path('inputs/runtime'))
    args = parser.parse_args()
    resolve = lambda p: p if p.is_absolute() else ROOT/p
    receipt = json.loads((ROOT/'INPUTS.json').read_text())
    print(json.dumps(import_assets(resolve(args.archive), resolve(args.output), receipt), indent=2))
