#!/usr/bin/env python3
"""Render our clean-install layout from probed device values; never access disks."""
import argparse
from pathlib import Path
import re
import shlex
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]


def boot_template(token=None):
    text = (ROOT/'source/boot/hdd/boot.txt').read_text()
    if token is None: return text
    if not re.fullmatch('[0-9a-f]{32}', token): raise ValueError('Invalid storage token')
    # Keep the kernel command comfortably below ARM's 1024-byte command-line
    # limit. The full identity resolver lives in the copied RAM selector.
    prefix=text.split(' -c "',1)[0]+' -c "'
    script=('shopt -s execfail; b=/bin/busybox; $b sleep 8; '
            '$b mount -t devtmpfs devtmpfs /dev; $b mkdir -p /h; f=; n=0; '
            'while [ x$f = x ]; do n=$((n+1)); [ $n -lt 30 ] || exec /bin/bash -i; '
            'for d in /dev/sd[a-z]1; do $b mount -t xfs -o ro,norecovery $d /h 2>/dev/null || continue; '
            'if [ x$($b cat /h/alpine-system/storage-token.txt 2>/dev/null) = x'+token+' ]; then '
            '[ x$f = x ] || exec /bin/bash -i; f=$d; fi; $b umount /h || exec /bin/bash -i; done; '
            '[ x$f != x ] || $b sleep 1; done; '
            '$b mount -t xfs -o ro,norecovery $f /h && '
            '$b cp /h/alpine-system/boot/selector.sh /hdd-selector && '
            '$b cmp /h/alpine-system/boot/selector.sh /hdd-selector && '
            '$b umount /h && $b umount /dev && exec /bin/bash /hdd-selector; '
            'echo HDD_BOOT_STOPPED; exec /bin/bash -i')
    result=prefix+script+'"\'\n'
    if len(result)>1000:raise ValueError('Storage boot command exceeds its length budget')
    return result


def render(output, model, disk_sectors, part_sectors, hostname, band_plan, timezone, storage=None):
    if not 0 < part_sectors <= disk_sectors:
        raise ValueError('Invalid probed disk/partition sizes')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,62}', hostname):
        raise ValueError('Invalid hostname')
    if band_plan not in ('au', 'eu'):
        raise ValueError('Unsupported band plan')
    if not model.strip():
        raise ValueError('Missing probed disk model')
    ZoneInfo(timezone)
    model = ''.join(model.split())
    policy = 'DISK_MODEL=%s\nDISK_SECTORS=%d\nPART_SECTORS=%d\n' % (shlex.quote(model), disk_sectors, part_sectors)
    if storage is not None:
        if storage['model'] != model or storage['sectors'] != disk_sectors or storage['partition'] != part_sectors:
            raise ValueError('Storage identity and probed layout differ')
        for key in ('uuid', 'token'):
            if not re.fullmatch('[0-9a-f]{32}', storage[key]): raise ValueError('Invalid storage '+key)
        if storage['transport'] not in ('sata','usb'): raise ValueError('Invalid storage transport')
        for key, name in (('uuid','DISK_UUID'),('token','DISK_TOKEN'),('serial','DISK_SERIAL'),('transport','DISK_TRANSPORT')):
            policy += name+'='+shlex.quote(storage[key])+'\n'
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    data = 'hdd/alpine-system/data/'
    files = {
        'rootfs/etc/hostname': hostname+'\n',
        'rootfs/etc/phoenix/disk.conf': policy,
        'rootfs/etc/phoenix/storage-resolve.sh': (ROOT/'source/boot/rootfs/etc/phoenix/storage-resolve.sh').read_text(),
        'hdd/alpine-system/storage-id.txt': 'ALPINE_HDD_SYSTEM_V1\n',
        'hdd/phoenix-pvr/storage-id.txt': 'ALPINE_RECORDING_DISK_V1\n',
        data+'persistence-test.txt': 'ALPINE_PERSISTENCE_V1\n',
        data+'nexus-loader-test-v1/runtime-id.txt': 'NEXUS_RUNTIME_V1\n',
        data+'phoenix/band-plan': band_plan+'\n',
        data+'phoenix/timezone': timezone+'\n',
        data+'phoenix/firstboot-pending': '',
        data+'nexus-tuner-manager/enable-autostart': '',
        data+'native-frontend/enable-html-autostart': '',
    }
    selector = (ROOT/'source/boot/hdd/selector.sh.in').read_text()
    selector = selector.replace('@DISK_SECTORS@', str(disk_sectors)).replace('@PART_SECTORS@', str(part_sectors))
    selector = selector.replace('@STORAGE_POLICY@', policy).replace('@STORAGE_RESOLVER@', (ROOT/'source/boot/rootfs/etc/phoenix/storage-resolve.sh').read_text())
    files['hdd/alpine-system/boot/selector.sh'] = selector
    for name in ('boot.txt', 'alpine-init'):
        files['hdd/alpine-system/boot/'+name] = (ROOT/'source/boot/hdd'/name).read_text()
    if storage is not None:
        files['hdd/alpine-system/storage-token.txt'] = storage['token']+'\n'
        files['hdd/alpine-system/boot/boot.txt'] = boot_template(storage['token'])
    for name in ('boot-policy', 'storage-policy'):
        files['rootfs/etc/'+name] = (ROOT/'source/boot/rootfs/etc'/name).read_text()
    for relative, text in files.items():
        path = output/relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')
    return len(files)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--disk-model', required=True)
    parser.add_argument('--disk-sectors', type=int, required=True)
    parser.add_argument('--part-sectors', type=int, required=True)
    parser.add_argument('--hostname', default='phoenix')
    parser.add_argument('--band-plan', choices=('au', 'eu'), required=True)
    parser.add_argument('--timezone', required=True)
    args = parser.parse_args()
    print('DEVICE_LAYOUT_RENDERED', render(args.output, args.disk_model, args.disk_sectors,
          args.part_sectors, args.hostname, args.band_plan, args.timezone))
