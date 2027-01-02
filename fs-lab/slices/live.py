"""Match the live FS tool outputs to the native arm64 reference."""
import hashlib,json
from pathlib import Path
TOOLS=['sed','grep','git diff','tcc']
CHANNELS=['pipe','tcp','futex']
def attach_live(root,batch):
    tools=root/'tools'
    pinned=json.loads((Path(__file__).resolve().parents[2]/'swe16/selection.json').read_text())
    lines=(tools/'reference').read_text().splitlines()
    if len(lines)!=len(batch) or len(batch)!=len(pinned):
        raise ValueError('expected all 16 native tool reference records')
    files={}
    for file in ['bin/busybox','bin/git','bin/tcc','repo/path.c','lib/ld-linux-aarch64.so.1',
                 'lib/libm.so.6','lib/libpcre2-8.so.0','lib/libc.so.6','lib/libz.so.1']:
        files[file]=(tools/Path(file).name).read_bytes()
    for i,(job,line,task) in enumerate(zip(batch,lines,pinned)):
        name=f'test{i}.py'
        source=(tools/name).read_bytes()
        if (Path(job['elf']).name!=task['instance']+'.elf' or
            hashlib.sha256(source).hexdigest()!=task['source_sha256']):
            raise ValueError('wrong task or source '+name)
        tag,*rest=line.split()
        slot,kind,channel,size,n,digest=map(int,rest)
        if (tag!='TOOL_RESULT' or i!=slot or channel!=i%3 or not 0<=kind<len(TOOLS)
                or size!=len(source) or not 0<n<=65528):
            raise ValueError('invalid reference '+line)
        job['live']=[kind,channel,size,n,digest]
        files['repo/'+name]=source
    batch[0]['guest']=(tools/'init').read_bytes()
    batch[0]['assets']=files

def verify_live(records,jobs,info):
    for idx,*result in records:
        if result!=jobs[idx]['live']:
            raise ValueError(f'worker {idx} live output differs from native arm64: {result}')
        kind,channel,size,count,digest=result
        info[idx].update(tool=TOOLS[kind],channel=CHANNELS[channel],sourceBytes=size,
                         resultBytes=count,resultHash=hex(digest))
