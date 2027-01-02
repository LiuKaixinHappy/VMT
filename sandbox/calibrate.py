"""Select whole tool conversations on training data. Keep an unseen fifth for validation."""
from pathlib import Path
from corpus import collect,profile,subset
from collections import Counter
import hashlib,json,math,random,struct,shutil,sys

def distance(a,b):
    return sum(abs(a['categories'].get(k,0)/a['actions']-b['categories'].get(k,0)/b['actions'])
               for k in set(a['categories'])|set(b['categories']))/2

def select(tasks):
    # Stable hash split independent of the task outcome, project and performance.
    order=sorted(tasks,key=lambda x:hashlib.sha256(x.encode()).digest())
    train={k:tasks[k] for k in order[100:]}
    test={k:tasks[k] for k in order[:100]}
    target=profile(train)
    projects=target['projects']
    slots={k:v*16//len(train) for k,v in projects.items()}
    for k in sorted(slots,key=lambda x:-(projects[x]*16%len(train)))[:16-sum(slots.values())]:
        slots[k]+=1
    groups={k:[x for x in train if x.rsplit('-',1)[0]==k and train[x]] for k in slots}
    rng=random.Random(761)
    best=float('inf')
    for _ in range(1600):
        names=[x for k,n in slots.items() for x in rng.sample(groups[k],n)]
        chosen={k:train[k] for k in names}
        p=profile(chosen)
        score=distance(p,target)+0.2*abs(p['actions']/(target['actions']*16/len(train))-1)
        for k in ('turns','responseBytes','commandBytes'):
            score+=sum(abs(math.log(x/y)) for x,y in zip(p[k],target[k]))/14
        if score<best:
            best=score
            result=chosen
    return result,train,test

def main(src,base,dest):
    tasks=collect(src/'source.tgz')
    chosen,train,test=select(tasks)
    tasks16=subset(tasks,base)
    summary={k:profile(t) for k,t in [('all',tasks),('training',train),('heldout',test),('original',tasks16),('balanced',chosen)]}
    print(summary['balanced'])
    for key in ['original','balanced']:
        print(key,distance(summary[key],summary['heldout']))
    shutil.copytree(base,dest)
    inputs=json.loads((dest/'batches.json').read_text())['workloads']['sandbox']
    records={}
    for slot,(name,actions) in zip(inputs,chosen.items()):
        data=b''.join(struct.pack('<II',len(a),len(b))+a+b for _,_,a,b in actions)
        if len(data)>2*1024**2:raise ValueError(name)
        (dest/(slot+'.ipc')).write_bytes(data)
        records[slot]=dict(trace=name,indices=[r[0] for r in actions],calls=len(actions),
                           payload=len(data)-8*len(actions),sha256=hashlib.sha256(data).hexdigest())
    (dest/'dialogue.json').write_text(json.dumps(records,indent=2)+'\n')
    (dest/'profiles.json').write_text(json.dumps(summary,indent=2)+'\n')
if __name__=='__main__':main(*map(Path,sys.argv[1:]))
