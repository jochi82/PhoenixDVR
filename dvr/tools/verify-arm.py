from pathlib import Path
import struct, re, json, hashlib, argparse

parser=argparse.ArgumentParser(description='Validate our ARM binaries against harvested vendor library exports')
parser.add_argument('--vendor-runtime',type=Path,required=True)
parser.add_argument('--dist',type=Path,required=True)
parser.add_argument('--report',type=Path)
parser.add_argument('--files', nargs='+',
                    choices=('mkindex','phoenix-player','player-controls.so','player-status.so','player-livefile.so','tuner-manager','wifi-dma'),
                    default=('mkindex','phoenix-player','player-controls.so','player-status.so','player-livefile.so','tuner-manager','wifi-dma'),
                    help='Verify selected components; by default verify the complete native bundle')
args=parser.parse_args()
if not __debug__: raise SystemExit("Run verification without Python optimization")

def elf(path):
    data=path.read_bytes()
    h=struct.unpack_from('<16sHHIIIIIHHHHHH',data)
    assert h[0][:6]==b'\x7fELF\x01\x01', path
    assert h[2]==40 and h[7]&0x400, ('not ARM hard-float',path,hex(h[7]))
    sections=[struct.unpack_from('<IIIIIIIIII',data,h[6]+i*h[11]) for i in range(h[12])]
    exports=set(); imports=set(); needed=[]; interpreter=None; dynamic={}
    def string(table,offset):
        return table[offset:table.index(b'\0',offset)].decode()
    for section in sections:
        if section[1] in (11,6):
            strings=sections[section[6]]
            table=data[strings[4]:strings[4]+strings[5]]
            if section[1]==11:
                for at in range(section[4],section[4]+section[5],section[9]):
                    name,value,size,info,other,index=struct.unpack_from('<IIIBBH',data,at)
                    if name and info>>4 in (1,2):
                        (exports if index else imports).add(string(table,name))
            else:
                for at in range(section[4],section[4]+section[5],section[9]):
                    tag,value=struct.unpack_from('<II',data,at)
                    dynamic[tag]=value
                    if tag==1:needed.append(string(table,value))
    for i in range(h[10]):
        ph=struct.unpack_from('<IIIIIIII',data,h[5]+i*h[9])
        if ph[0]==3:interpreter=data[ph[1]:ph[1]+ph[4]].rstrip(b'\0').decode()
    # This loader walks the complete REL range across PLT relocations. A gap
    # containing ARM unwind data is interpreted as relocations and crashes.
    if dynamic.get(18, 0) and dynamic.get(2, 0):
        assert dynamic.get(20)==17, ('Unexpected PLT relocation format',path)
        assert dynamic[17]+dynamic[18]==dynamic[23], ('Nonadjacent ARM relocation tables',path)
    versions=sorted({tuple(map(int,x)) for x in re.findall(rb'GLIBC_(\d+)\.(\d+)',data)})
    return dict(exports=exports,imports=imports,needed=needed,interpreter=interpreter,versions=versions)

exports=set()
for p in (args.vendor_runtime/'opt/playback-test/lib').iterdir():
    if not p.is_file() or '.so' not in p.name: continue
    exports |= elf(p)['exports']
results=[]
for name in args.files:
    p=args.dist/name
    item=elf(p)
    data=p.read_bytes()
    h=struct.unpack_from('<16sHHIIIIIHHHHHH',data)
    sections=[struct.unpack_from('<IIIIIIIIII',data,h[6]+i*h[11]) for i in range(h[12])]
    names=sections[h[13]]
    table=data[names[4]:names[4]+names[5]]
    for section in sections:
        section_name=table[section[0]:].split(b'\0',1)[0]
        assert not section_name.startswith((b'.debug',b'.zdebug',b'.stab',b'.gnu_debug')), ('Debug section',p,section_name)
        assert section_name!=b'.comment', ('Toolchain .comment section',p)
    for pattern in (rb'(?i)\b[A-Z]:[\\/]',rb'/(?:home|Users)/[A-Za-z0-9_.-]+/',rb'\\\\[A-Za-z0-9_.-]+\\[A-Za-z0-9_.-]+'):
        assert not re.search(pattern,data), ('Local build path',p)
    assert not [v for v in item['versions'] if v>(2,18)], (p,item['versions'])
    assert not [n for n in item['imports'] if n.startswith('__isoc23') or (n.startswith('__') and n.endswith('64'))],p
    if p.suffix=='.so':assert item['needed']==[], (p,item['needed'])
    else:
        assert item['interpreter'] in (None, '/lib/ld-linux-armhf.so.3'), (p,item['interpreter'])
        assert 'libnexus.so' in item['needed'] and 'libc.so.6' in item['needed'], item['needed']
        # Both indexer call sites invoke the vendor loader explicitly.
    unresolved=item['imports']-exports
    assert not unresolved, (p,sorted(unresolved))
    results.append({'file':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),
                    'bytes':p.stat().st_size,'machine':'ARM','abi':'hard-float',
                    'interpreter':item['interpreter'],'needed':item['needed'],
                    'glibc_versions':item['versions'],'imports_satisfied_by_vendor_libraries':True,
                    'release_metadata_verified':True})
if args.report: args.report.write_text(json.dumps(results,indent=2)+'\n',encoding='utf-8',newline='\n')
print('Verified ARM ABI, ELF dependencies, vendor-exported imports and glibc symbol versions for',len(results),'binaries')
