#!/usr/bin/env python3
"""Small deterministic newc archive. No root or host device nodes needed."""
import argparse
from pathlib import Path

def pack(program, busybox=None, agent_source=None, extra=None):
    if program[:6] != b'\x7fELF\x02\x01' or program[18:20] != b'\xb7\x00':
        raise ValueError("expected an AArch64 ELF64 /init")
    out = bytearray()
    def add(name,mode=0,data=b'',major=0,minor=0):
        path = name.encode() + b'\0'
        fields = (len(out)+1,mode,0,0,1,0,len(data),0,0,major,minor,len(path),0)
        out.extend(('070701'+''.join(f'{n:08x}' for n in fields)).encode()+path)
        out.extend(b'\0'*(-len(out)%4))
        out.extend(data)
        out.extend(b'\0'*(-len(out)%4))
    for directory in ('dev','proc','sys','tmp','bin','repo'):
        add(directory,0o40755)
    add('dev/console',0o20600,major=5,minor=1)
    add('dev/null',0o20666,major=1,minor=3)
    if extra is not None:
        if any(name.startswith('lib/') for name in extra):
            add('lib',0o40755)
        for name,data in extra.items():
            add(name,0o100755 if name.startswith(('bin/','lib/')) else 0o100444,data)
    elif busybox[18:20] != b'\xb7\x00':
        raise ValueError("busybox must be Arm64")
    else:
        add('bin/busybox',0o100755,busybox)
        add('repo/agent.c',0o100644,agent_source)
    add('init',0o100755,program)
    add('TRAILER!!!')
    out.extend(b'\0'*(-len(out)%512))
    return out

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('program',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--busybox',required=True,type=Path)
    parser.add_argument('--source',type=Path,default=Path(__file__).parent/'workloads/agent.c')
    a=parser.parse_args()
    a.output.write_bytes(pack(a.program.read_bytes(),a.busybox.read_bytes(),a.source.read_bytes()))
