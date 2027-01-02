"""Offline check of the local snapshot directory, optionally compared with a gem5 run.log."""
from pathlib import Path
import hashlib,json,re,sys
from pack import checked
root=Path(sys.argv[1])
rows=json.loads((root/'evidence.json').read_text())
slices=json.loads((root/'ksim.json').read_text())['slices']
batch=json.loads((root/'batches.json').read_text())
locked=json.loads(Path(__file__).with_name('selection.json').read_text())
if len(rows)!=16 or batch['workloads']['top16']!=[x['instance']+'.elf' for x in locked]:
    raise ValueError('wrong batch')
for r,expected in zip(rows,locked):
    name=r['instance']+'.elf'
    if any(r[k]!=expected[k] for k in ('instance','trajectory_sha256','base_commit','source_sha256','command','message_index')):
        raise ValueError('source mismatch '+name)
    checked(dict(r,ksim=slices[name]),(root/name).read_bytes())
    digest=hashlib.sha256(json.dumps(slices[name],sort_keys=True).encode()).hexdigest()
    if r['ksim_sha256']!=digest or r['instructions']!=20_000_000:
        raise ValueError('register or instruction mismatch '+name)
    if batch['checks'][name]!={'expected_insts':20_000_000,'sha256':r['elf_sha256']}:
        raise ValueError('bad checks '+name)
print('verified 16 ELF snapshots and initial registers')
for log in map(Path,sys.argv[2:]):
    raw=log.read_text()
    done=set()
    for line in raw.splitlines():
        if not line.startswith('KSIM_RETIRE '):continue
        index,tid,pc,last,count,path,_,_=map(int,line.split()[1:])
        r=rows[index]
        if index in done or (pc,last,count,path)!=(int(r['start_pc'],16),int(r['last_pc'],16),
                    r['instructions'],int(r['path'],16)):raise ValueError('path mismatch '+r['instance'])
        done.add(index)
    if done!=set(range(16)) or 'FS_COMPLETE' not in raw:raise ValueError('incomplete FS result')
    print('all 16 paths match the independent Unicorn execution',log)
