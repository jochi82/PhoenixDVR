#!/usr/bin/env python3
"""Acquire the pinned public minirootfs; APK dependencies are installed by the ARM builder."""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.request


def download(url, expected, output):
    output = Path(output)
    if output.exists() and hashlib.sha256(output.read_bytes()).hexdigest() == expected:
        return output
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_suffix(output.suffix+'.partial')
    try:
        h = hashlib.sha256()
        with urllib.request.urlopen(url, timeout=60) as source, partial.open('wb') as target:
            for block in iter(lambda: source.read(1048576), b''):
                target.write(block); h.update(block)
        if h.hexdigest() != expected:
            raise ValueError('Downloaded input checksum mismatch')
        partial.replace(output)
        return output
    finally:
        partial.unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    entry = json.loads((root/'dependencies/catalog.json').read_text())['downloads']['alpine']
    path = args.output/('alpine-minirootfs-%s-armv7.tar.gz' % entry['version'])
    print('PUBLIC_INPUT_VERIFIED', download(entry['url'], entry['sha256'], path))
