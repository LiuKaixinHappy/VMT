"""Recompute a short initial working set and gem5-compatible path digest from the full capture."""
from pathlib import Path
import json,struct,hashlib,sys
from capture import REG,NAME,UC_MODE_ARM,UC_ARCH_ARM64,UC_HOOK_MEM_UNMAPPED,Uc,arm
from pack import checked
from unicorn import UC_HOOK_CODE
def make(src,dest,count,info):
    pages=checked(info,src.read_bytes())
    uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
    uc.ctl_set_cpu_model(arm.UC_CPU_ARM64_A72)
    regs=info['ksim']['registers'].copy()
    regs['pc']=int(info['start_pc'],16)
    for reg,name in zip(REG,NAME):uc.reg_write(reg,regs[name])
    touched={}
    def fault(cpu,access,addr,size,value,opaque):
        page=addr&~4095
        touched[page]=pages[page]
        cpu.mem_map(page,4096)
        cpu.mem_write(page,pages[page])
        return True
    path=14695981039346656037
    retired=0
    def code(uc,addr,size,user):
        nonlocal path,retired
        path=((path^addr)*1099511628211)&((1<<64)-1)
        retired+=1
    uc.hook_add(UC_HOOK_MEM_UNMAPPED,fault)
    uc.hook_add(UC_HOOK_CODE,code)
    uc.emu_start(regs['pc'],0,count=count)
    assert count==retired
    print(src.name,len(touched),count,path)
    chunks=[]
    for page,b in sorted(touched.items()):
        if not chunks or chunks[-1][0]+len(chunks[-1][1])!=page:
            chunks.append((page,bytearray()))
        chunks[-1][1].extend(b)
    n=len(chunks)
    elf=bytearray(struct.pack('<16sHHIQQQIHHHHHH',b'\x7fELF\2\1\1',2,183,1,regs['pc'],64,0,0,64,56,n,0,0,0))
    offset=(64+n*56+4095)&~4095
    for page,b in chunks:
        elf.extend(struct.pack('<IIQQQQQQ',1,7,offset,page,page,len(b),len(b),4096))
        offset+=len(b)
    elf.extend(bytes(-len(elf)%4096))
    for _,b in chunks:elf.extend(b)
    assert len(elf)==offset
    (dest/src.name).write_bytes(elf)
    return dict(info['ksim'],instructions=count),path

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('dest',type=Path)
    p.add_argument('--insts',type=int,default=50000)
    a=p.parse_args()
    if not 0<a.insts<20_000_000:
        p.error('choose a positive prefix shorter than 20M')
    src=a.source
    a.dest.mkdir(exist_ok=False,parents=True)
    full=json.loads((src/'ksim.json').read_text())['slices']
    configs={}
    checks={}
    paths={}
    for row in json.loads((src/'evidence.json').read_text()):
        name=row['instance']+'.elf'
        config,digest=make(src/name,a.dest,a.insts,dict(row,ksim=full[name]))
        configs[name]=config
        checks[name]=dict(expected_insts=a.insts,sha256=hashlib.sha256((a.dest/name).read_bytes()).hexdigest())
        paths[name]=hex(digest)
    for file,data in [('ksim',dict(slices=configs)),('batches',dict(workloads={'prefix16':list(configs)},checks=checks)),('paths',paths)]:
        (a.dest/(file+'.json')).write_text(json.dumps(data,indent=2)+'\n')
