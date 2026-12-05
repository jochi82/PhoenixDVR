#!/usr/bin/env python3
"""Download the pinned public artwork dependency and build a small colour-only tar."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request
import zipfile
ROOT=Path(__file__).resolve().parents[1]


def build_archive(archive,output,expected):
    archive=Path(archive);output=Path(output)
    if hashlib.sha256(archive.read_bytes()).hexdigest()!=expected:
        raise ValueError('Icon archive checksum mismatch')
    buffer=io.BytesIO()
    with zipfile.ZipFile(archive) as source,tarfile.open(fileobj=buffer,mode='w',format=tarfile.GNU_FORMAT) as dest:
        for member in sorted(source.infolist(),key=lambda m:m.filename):
            parts=Path(member.filename).parts
            relative=Path(*parts[1:])
            if member.is_dir() or '..' in parts:continue
            if relative.as_posix()!='LICENSE' and not (len(relative.parts)==2 and relative.parts[0]=='colour' and relative.suffix.lower()=='.png'):continue
            data=source.read(member);item=tarfile.TarInfo('australian-tv-network-logo-icons-master/'+relative.as_posix())
            item.size=len(data);item.mode=0o644;dest.addfile(item,io.BytesIO(data))
    output.parent.mkdir(parents=True,exist_ok=True)
    temporary=output.with_suffix('.partial')
    with temporary.open('wb') as raw,gzip.GzipFile(filename='',fileobj=raw,mode='wb',mtime=0) as dest:dest.write(buffer.getvalue())
    temporary.replace(output)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('--cache',type=Path,required=True);a=p.parse_args()
    lock=json.loads((ROOT/'dependencies/catalog.json').read_text())['downloads']['channel_icons']
    a.cache.mkdir(parents=True,exist_ok=True);archive=a.cache/'channel-icons-upstream.zip'
    if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest()!=lock['sha256']:
        request=urllib.request.Request(lock['url'],headers={'User-Agent':'Phoenix-build'})
        with urllib.request.urlopen(request,timeout=60) as response:archive.write_bytes(response.read())
    build_archive(archive,a.output,lock['sha256']);print('CHANNEL_ICON_DEPENDENCY_READY',a.output)

if __name__=='__main__':main()
