#!/usr/bin/env python3
"""Record source/native-output coupling after ARM verification succeeds."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
INPUTS=('source/tuner-manager/manager.c','source/tuner-manager/live.h','source/tuner-manager/psi.h',
        'source/player/mkindex.c','source/player/phoenix-player.c','source/player/nexus-abi.h','source/player/player-controls.c','source/player/player-status.c',
        'source/player/player-livefile.c','build/arm-relocations.ld',
        'source/player/build-mkindex.sh','source/tuner-manager/build.sh','build/build-arm.sh',
        'source/wifi/wifi-dma.c','source/wifi/build.sh')


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def record(dist, output):
    verified=json.loads((dist/'verification.json').read_text())
    files={row['file']:row['sha256'] for row in verified}
    if len(files)!=7 or any(digest(dist/name)!=sha for name,sha in files.items()):
        raise ValueError('Native verification report does not match dist')
    data={'inputs':{name:digest(ROOT/name) for name in INPUTS},'outputs':files}
    output.write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8',newline='\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();record(args.dist,args.output)
