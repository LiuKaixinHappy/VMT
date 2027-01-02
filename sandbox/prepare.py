"""Build heterogeneous compute windows and fixed, non-executable trace payloads."""
import hashlib,json,sys
from pathlib import Path
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent/'swe16'))
from prefix import make
from dialogue import extract

def prepare(full,src,dest):
    dest.mkdir(parents=True,exist_ok=False)
    regs=json.loads((full/'ksim.json').read_text())['slices']
    evidence={r['instance']:r for r in json.loads((full/'evidence.json').read_text())}
    jobs=json.loads((here.parent/'swe16/selection.json').read_text())
    configs,checks,paths,dialogues={},{},{},{}
    for i,r in enumerate(jobs):
        name=r['instance']+'.elf'
        source=(src/'cases'/r['file']).read_bytes()
        if hashlib.sha256(source).hexdigest()!=r['source_sha256']:raise ValueError(name)
        # Rounded, bounded file-size proxy. Not measured execution times.
        count=min(4000000,max(250000,((len(source)+16383)//16384)*250000))
        item=dict(evidence[r['instance']],ksim=regs[name])
        config,path=make(full/name,dest,count,item)
        configs[name]=config
        checks[name]=dict(expected_insts=count,sha256=hashlib.sha256((dest/name).read_bytes()).hexdigest())
        paths[name]=hex(path)
        data,indices=extract(r,src)
        (dest/(name+'.ipc')).write_bytes(data)
        (dest/(name+'.py')).write_bytes(source)
        dialogues[name]=dict(sha256=hashlib.sha256(data).hexdigest(),calls=len(indices),
                             payload=len(data)-8*len(indices),indices=indices)
    for file,obj in [('ksim',dict(slices=configs)),('batches',dict(workloads={'sandbox':list(configs)},checks=checks)),('paths',paths),('dialogue',dialogues)]:
        (dest/(file+'.json')).write_text(json.dumps(obj,indent=2)+'\n')
    print('instructions',sum(c['expected_insts'] for c in checks.values()))
if __name__=='__main__': prepare(*map(Path,sys.argv[1:]))
