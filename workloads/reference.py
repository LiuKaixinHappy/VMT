"""Independent expected outputs and workload integrity checks, Python 3.9+."""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess
import struct

HERE=Path(__file__).resolve().parent
MASK=0xffffffff

def rotate(x,n):
    x &= MASK
    return ((x << n) & MASK) | (x >> (32-n))

def expected(kind, i):
    seed=(0x6d2b79f5 ^ (0x9e3779b9 * (i+1)) ^ (ord(kind)<<24)) & MASK
    if kind in ('M','L'):
        count=2048 if kind=='M' else 8192
        # Compute addresses and payloads algebraically without an array.
        cursor=0
        total=seed
        visited=set()
        for step in range(2*count):
            if step < count:
                visited.add(cursor)
            key=(cursor*0x7feb352d & MASK)^seed
            cursor=(109*cursor + 17 + 12*i) % count
            total=((rotate(total,5)^key)+cursor+step)&MASK
        if len(visited)!=count or cursor!=0:
            raise ValueError("broken pointer cycle")
        value=total^seed
    elif kind == 'S':
        # Direct dictionary lookup. C traverses linked lists and table buckets.
        symbols={k: ((k*0x7feb352d)&MASK)^seed for k in range(1024)}
        value=0
        for q in range(768):
            k=(233*q+17*i)%1024 + (1024 if q%4==3 else 0)
            value=rotate(value,9)^symbols.get(k,MASK)^q
        value ^= seed
    elif kind == 'C':
        a,b,c,d=seed, MASK-seed, seed+1, seed-1
        for step in range(4096):
            a=rotate(a+step,5)^0x468ace13
            b=(rotate(b^step,13)+0x1234567)&MASK
            c=((c+step)*0x7feb352d)&MASK
            d=rotate(d,17)^((step+0xff51afd7)&MASK)
        value=((a+b)^(c+d)^seed)&MASK
    else:
        raise ValueError(kind)
    return f"{kind}{i} {value:08x}"

def elf_bytes(path,kind):
    """Require a static Linux-targeting AArch64 executable and private test area."""
    blob=path.read_bytes()
    if blob[:6]!=b"\x7fELF\x02\x01" or struct.unpack_from("<HH",blob,16)!=(2,183):
        raise ValueError(f"{path}: expected a little-endian AArch64 ET_EXEC")
    phoff=struct.unpack_from("<Q",blob,32)[0]
    stride,count=struct.unpack_from("<HH",blob,54)
    segments=[struct.unpack_from("<IIQQQQQQ",blob,phoff+i*stride) for i in range(count)]
    if any(seg[0] in (2,3) for seg in segments):
        raise ValueError(f"{path}: dynamic linking or interpreter is not allowed")
    need=64*{"M":2048,"L":8192,"C":1,"S":1057}[kind]
    data=[seg for seg in segments if seg[0]==1 and seg[3]==0x40000000]
    if len(data)!=1 or data[0][1]!=6 or data[0][5]!=0 or data[0][6]!=need:
        raise ValueError(f"{path}: data mapping has wrong permissions, size or address")
    return blob


def manifest(native=False,symbols=False):
    jobs={}
    for kind in ("S" if symbols else "MCL"):
        for i in range(8):
            key=f"{kind}{i}"
            path=HERE/'bin'/key
            want=expected(kind,i)
            blob=elf_bytes(path,kind)
            if native:
                got=subprocess.check_output([str(path)],timeout=5)
                if got!=(want+"\n").encode():
                    raise ValueError((key,want,got))
            jobs[key]=dict(elf=f"workloads/bin/{key}",pid=101+i,expected=want,
                           sha256=hashlib.sha256(blob).hexdigest())
    cases={f"{name}{n}":[f"{pattern[i%len(pattern)]}{i}" for i in range(n)]
           for n in (2,4,8) for name,pattern in (("mem","M"),("cpu","C"),("mix","MC"),("large","L"))}
    if symbols:
        cases={f"sym{n}":[f"S{i}" for i in range(n)] for n in (2,4,8)}
    return dict(jobs=jobs,cases=cases)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--native",action="store_true",help="run Linux AArch64 binaries")
    p.add_argument("--generate",action="store_true",help="write a fresh manifest")
    a=p.parse_args()
    for name in ("manifest.json", "symbols.json"):
        path=HERE/name
        data=manifest(a.native,name=="symbols.json")
        if a.generate:
            temp=path.with_suffix(".tmp")
            temp.write_text(json.dumps(data,indent=2)+"\n")
            temp.replace(path)
        elif json.loads(path.read_text())!=data:
            raise ValueError(f"{name} mismatch. Inspect task.c, bin/ and reference.py.")
        for k,v in data["jobs"].items():
            print(v["expected"])
        print(f'OK: {len(data["jobs"])} binaries, {len(data["cases"])} cases, native={a.native}')
