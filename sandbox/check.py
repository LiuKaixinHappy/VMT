"""Verify all trace payloads against the pinned corpus and reconstruct both images."""
import hashlib,json,struct,sys
from pathlib import Path
from corpus import collect,profile,subset
from calibrate import select
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'fs-lab/slices'))
from replay import manifest,attach_dialogue,attach_live,archive

def verify(root,tasks):
    batch,=manifest(root,16).values()
    attach_dialogue(root,batch)
    attach_live(root,batch)
    for job in batch:
        spec=job['dialogue']
        name=spec.get('trace',Path(job['elf']).stem)
        actions=[r for r in tasks[name] if r[0] in spec['indices']]
        if [a[0] for a in actions]!=spec['indices']:raise ValueError(name)
        expected=b''.join(struct.pack('<II',len(x),len(y))+x+y for _,_,x,y in actions)
        if job['ipc']!=expected:raise ValueError(name)
    return batch,hashlib.sha256(archive(batch,True)).hexdigest()

if __name__=='__main__':
    src,a,b=map(Path,sys.argv[1:])
    tasks=collect(src/'source.tgz')
    chosen,train,test=select(tasks)
    profiles=json.loads(Path(__file__).with_name('profiles.json').read_text())
    for name,t in [('all',tasks),('training',train),('heldout',test),('balanced',chosen),('original',subset(tasks,a))]:
        if profile(t)!=profiles[name]:raise ValueError(name)
    one,h=verify(a.resolve(),tasks)
    two,k=verify(b.resolve(),tasks)
    for x,y,trace in zip(one,two,chosen):
        if any(x[key]!=y[key] for key in ('ksim','expected_path','sha256','live')):raise ValueError(x['elf'])
        if y['dialogue']['trace']!=trace or y['dialogue']['indices']!=[r[0] for r in chosen[trace]]:
            raise ValueError(trace)
    if one[0]['guest']!=two[0]['guest'] or one[0]['assets']!=two[0]['assets']:raise ValueError('tool mismatch')
    print('matched compute and binaries, trace contents validated',h,k)
