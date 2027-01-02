"""Capture a stopped, single-threaded, AArch64 pytest child in an isolated sandbox."""
import socket,time
import hashlib, json, os, shlex,  struct, subprocess, sys, tempfile
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_MEM_UNMAPPED
from unicorn.arm64_const import (UC_ARM64_REG_PC,UC_ARM64_REG_NZCV,
    UC_ARM64_REG_SP,UC_ARM64_REG_TPIDR_EL0)
import unicorn.arm64_const as arm

N=20_000_000
U64=2**64-1
REG=[getattr(arm,'UC_ARM64_REG_X'+str(i)) for i in range(31)]+[
     UC_ARM64_REG_SP, UC_ARM64_REG_PC, UC_ARM64_REG_NZCV, UC_ARM64_REG_TPIDR_EL0]
NAME=[f"x{i}" for i in range(31)]+['sp','pc','nzcv','tpidr_el0']
def command(sock,cmd):
    body=cmd.encode()
    sock.sendall(b'$'+body+b'#'+f'{sum(body)%256:02x}'.encode())
    assert sock.recv(1)==b'+'
    assert sock.recv(1)==b'$'
    buf=b''
    while b'#' not in buf:
        data=sock.recv(8192)
        if not data:raise EOFError('QEMU closed')
        buf+=data
    payload,check=buf.split(b'#',1)
    while len(check)<2:check+=sock.recv(2-len(check))
    assert sum(payload)%256==int(check,16)
    sock.sendall(b'+')
    return payload.decode()

def play(state,pages,read=None,fp=None,trace=None):
    uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
    uc.ctl_set_cpu_model(arm.UC_CPU_ARM64_A72)
    for reg,val in zip(REG,state):uc.reg_write(reg,val)
    if fp:
        for j in range(32):
            uc.reg_write(arm.UC_ARM64_REG_Q0+j,int.from_bytes(fp[j*16:j*16+16],'little'))
        uc.reg_write(arm.UC_ARM64_REG_FPSR,int.from_bytes(fp[512:516],'little'))
        uc.reg_write(arm.UC_ARM64_REG_FPCR,int.from_bytes(fp[516:520],'little'))
    def fault(cpu,access,addr,size,value,opaque):
        page=addr&~4095

        if page not in pages:
            if read is None:return False
            pages[page]=read(page)
        cpu.mem_map(page,4096)
        cpu.mem_write(page,pages[page])
        return True
    uc.hook_add(UC_HOOK_MEM_UNMAPPED,fault)
    if trace is not None:
        import ctypes as ct
        import unicorn
        lib=ct.CDLL(str(Path(unicorn.__file__).parent/'lib/libunicorn.so.2'))
        step=ct.CDLL('/lab/path.so')
        acc=(ct.c_uint64*3)(0,14695981039346656037,0)
        hook=ct.c_size_t()
        err=lib.uc_hook_add(uc._uch,ct.byref(hook),unicorn.UC_HOOK_CODE,step.step,acc,
                            ct.c_uint64(1),ct.c_uint64(0))
        if err:raise RuntimeError('path hook installation failed')
    try:uc.emu_start(state[32],0,count=N)
    except Exception as e:
        pc=uc.reg_read(UC_ARM64_REG_PC)
        print('fault',e,hex(pc),uc.mem_read(pc-4,8).hex() if (pc&~4095) in pages else 'unmapped' ,len(pages),flush=True)
        raise
    if trace is not None:
        if acc[0]!=N:raise RuntimeError('incorrect instruction count')
        trace.update(instructions=acc[0],path=hex(acc[1]),last_pc=hex(acc[2]))
    sig=hashlib.sha256()
    for reg in REG:sig.update(struct.pack('<Q',uc.reg_read(reg)&U64))
    for page in sorted(pages):sig.update(uc.mem_read(page,4096))
    return uc.reg_read(UC_ARM64_REG_PC),sig.hexdigest()

def dump(sock,info,folder):
    def send(c):return command(sock,c)
    send('qSupported:qXfer:features:read+')
    send('qXfer:features:read:target.xml:0,fff')
    result=send('c')
    assert result.startswith(('T05','S05')),result
    regs=bytes.fromhex(send('g'))
    vals=list(struct.unpack_from('<33QI',regs))
    vals.append(vals[9])
    vals[32]+=4
    vals[33]&=0xf0000000
    fp=b''.join(bytes.fromhex(send('p%x'%i)) for i in range(34,68))
    assert len(fp)==520,len(fp)
    pages={}
    def read(page):
        b=bytes.fromhex(send(f'm{page:x},800')+send(f'm{page+2048:x},800'))
        assert len(b)==4096
        return b
    assert read(vals[32]&~4095)[vals[32]%4096:][:4]==bytes.fromhex('c0035fd6')
    end,sig=play(vals,pages,read,fp)
    assert play(vals,pages)==(end,sig),'requires initial SIMD state'
    print('validated',info['instance'],len(pages),hex(end),sig,flush=True)
    info.update(end_pc_exclusive=hex(end),end_state_sha256=sig,pages=len(pages))
    chunks=[]
    for page,b in sorted(pages.items()):
        if not chunks or chunks[-1][0]+len(chunks[-1][1])!=page:
            chunks.append((page,bytearray()))
        chunks[-1][1].extend(b)
    n=len(chunks)
    elf=bytearray(struct.pack('<16sHHIQQQIHHHHHH',b'\x7fELF\2\1\1',2,183,1,vals[32],64,0,0,64,56,n,0,0,0))
    offset=(64+n*56+4095)&~4095
    for page,b in chunks:
        elf.extend(struct.pack('<IIQQQQQQ',1,7,offset,page,page,len(b),len(b),4096))
        offset+=len(b)
    elf.extend(bytes(-len(elf)%4096))
    for _,b in chunks:elf.extend(b)
    assert len(elf)==offset
    out=folder/(info['instance']+'.elf')
    out.write_bytes(elf)
    d=dict(zip(NAME,vals))
    d.pop('pc')
    info.update(elf_sha256=hashlib.sha256(elf).hexdigest(),start_pc=hex(vals[32]),
                ksim=dict(instructions=N,start_at_entry=True,registers=d))
    out.with_suffix('.json').write_text(json.dumps(info,indent=2)+'\n')

def capture(record,folder):
    info=json.loads(record.read_text())
    data=record.with_suffix('.py').read_bytes()
    assert hashlib.sha256(data).hexdigest()==info['source_sha256']
    print('capture',record,info['command'],flush=True)
    with tempfile.TemporaryDirectory() as root:
        target=Path(root,info['filename'])
        assert target.resolve().is_relative_to(root)
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
        env=dict(PATH='/usr/local/bin:/usr/bin:/bin',HOME=root,PYTHONPATH='/lab',
                 PYTHONHASHSEED='42',PYTHONMALLOC='malloc',PYTHONDONTWRITEBYTECODE='1',
                 MALLOC_TOP_PAD_='67108864',MALLOC_MMAP_THRESHOLD_='67108864',
                 PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',SWE16_TARGET=str(target),LC_ALL='C.UTF-8')
        args=shlex.split(info['command'])
        assert args[0]=='pytest' or args[:3] in (['python','-m','pytest'],['python3','-m','pytest'])
        with socket.socket() as probe:
            probe.bind(('127.0.0.1',0))
            port=probe.getsockname()[1]
        original=args[0]
        if original=='pytest':
            args=['python','/usr/local/bin/pytest',*args[1:]]
        args=['/usr/bin/qemu-aarch64','-cpu','cortex-a72','-g',str(port),
              '-0',args[0],'/usr/local/bin/'+args[0],*args[1:]]
        with subprocess.Popen(args,cwd=root,env=env,stdout=subprocess.DEVNULL) as child:
            try:
                for _ in range(100):
                    try:
                        sock=socket.create_connection(('127.0.0.1',port),5)
                        break
                    except ConnectionRefusedError:time.sleep(.03)
                else:raise TimeoutError('QEMU did not start')
                with sock:
                    sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                    sock.settimeout(60)
                    dump(sock,info,folder)
            finally:child.kill()
if __name__=='__main__':
    capture(Path(sys.argv[1]),Path(sys.argv[2]))
