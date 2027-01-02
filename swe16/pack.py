"""Build a run-fs.sh input directory from the 16 highest-ranked successful captures."""
import argparse,hashlib,json,re,shutil,struct
from pathlib import Path

def digest(b):
    return hashlib.sha256(b).hexdigest()

def checked(info,data):
    if digest(data)!=info['elf_sha256']:raise ValueError('ELF hash mismatch')
    if info['ksim']['instructions']!=20_000_000:raise ValueError('short capture')
    patterns=[rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',
              rb'gh[pousr]_[a-zA-Z0-9]{30,}',rb'github_pat_[a-zA-Z0-9_]{32,}',
              rb'AKIA[0-9A-Z]{16}',rb'/Users/[a-zA-Z0-9._-]{1,50}/',rb'/Volumes/ORICO/',
              rb'(?i)(?:GITHUB_TOKEN|DOCKER_AUTH_CONFIG|GH_TOKEN|AWS_SECRET_ACCESS_KEY|SUDO_USER|SUDO_COMMAND|OPENAI_API_KEY|HTTP_PROXY|HTTPS_PROXY)=\S{3}',
              rb'(?i)authorization: (?:bearer|basic) [a-zA-Z0-9]{12,}',
              rb'(?i)"auth"\s*:\s*"[a-z0-9/+]{12,}']
    for pat in patterns:
        if re.search(pat,data):raise ValueError('credential/host marker '+repr(pat))
    pc,off=struct.unpack_from('<QQ',data,24)
    size,n=struct.unpack_from('<HH',data,54)
    assert size==56 and pc==int(info['start_pc'],16)
    pages={}
    for i in range(n):
        typ,flags,offset,addr,_,length,memsz,_=struct.unpack_from('<IIQQQQQQ',data,off+i*size)
        assert typ==1 and flags==7 and length==memsz and not (offset|addr|length)&4095
        assert offset+length<=len(data) and addr+length<=2**48
        for j in range(0,length,4096):
            assert addr+j not in pages
            pages[addr+j]=data[offset+j:offset+j+4096]
    assert len(pages)==info['pages'] and (pc&~4095) in pages
    return pages

def pack(src,dest):
    rows=sorted((json.loads(p.read_text()) for p in src.glob('*.json')),key=lambda r:r['file'])[:16]
    if len(set(r['instance'] for r in rows))!=16:raise ValueError('need 16 distinct captures')
    dest.mkdir(parents=True,exist_ok=False)
    files={}
    info=[]
    for i,r in enumerate(rows,1):
        name=r['instance']+'.elf'
        data=(src/name).read_bytes()
        checked(r,data)
        (dest/name).write_bytes(data)
        files[name]=r.pop('ksim')
        r['ksim_sha256']=digest(json.dumps(files[name],sort_keys=True).encode())
        info.append(dict(rank=i,**r))
    def write(name,obj):(dest/name).write_text(json.dumps(obj,indent=2,ensure_ascii=False)+'\n')
    write('ksim.json',{'slices':files})
    write('batches.json',{'workloads':{'top16':list(files)},
           'checks':{k:dict(expected_insts=20_000_000,sha256=r['elf_sha256']) for k,r in zip(files,info)}})
    write('evidence.json',info)
    print('validated',len(rows),'ELFs,',sum(r['pages'] for r in rows),'pages')
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('src',type=Path)
    p.add_argument('dest',type=Path)
    a=p.parse_args()
    pack(a.src,a.dest)
