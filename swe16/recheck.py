"""Independently reload the ELF PT_LOADs and compare 20M-step execution to capture."""
import json,sys
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from capture import play,NAME
from pack import checked
def verify(p):
    r=json.loads(p.read_text())
    pages=checked(r,p.with_suffix('.elf').read_bytes())
    regs=r['ksim']['registers'].copy()
    regs['pc']=int(r['start_pc'],16)
    trace={}
    end,sig=play([regs[k] for k in NAME],pages,trace=trace)
    if (hex(end),sig)!=(r['end_pc_exclusive'],r['end_state_sha256']):raise RuntimeError(p)
    r.update(trace)
    p.write_text(json.dumps(r,indent=2)+'\n')
    print('PASS',r['instance'],len(pages),sig,trace,flush=True)
if __name__=='__main__':
    paths=sorted(Path(sys.argv[1]).glob('*.json'))
    if not paths:raise ValueError('no captures')
    with ProcessPoolExecutor(4) as pool:list(pool.map(verify,paths))
