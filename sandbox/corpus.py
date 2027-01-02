"""Describe a pinned SWE-bench run. Count one action per assistant/observation pair."""
import collections,hashlib,json,math,re,sys,tarfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
def category(command):
    # Skip leading CD and shell comments. Do not evaluate shell syntax.
    s=re.sub(r'(?m)^\s*#[^\n]*','',command).strip()
    s=re.sub(r'^(?:cd\s+[^;&\n]+(?:&&|;|\n)\s*)+', '', s).strip()
    patterns=[('test',r'(?:python[\d.]*\s+(?:-m\s+)?(?:[\w./-]*/)?(?:pytest|runtests\.py)|pytest|tox|py\.test)\b'),
              ('python',r'python[\d.]*\b'),('git',r'git\b'),
              ('search',r'(?:grep|rg|find|ag)\b'),
              ('view',r'(?:sed|head|tail|ls|cat|nl|wc|less|more|pwd)\b'),
              ('build',r'(?:go|make|cmake|gcc|clang|npm|tsc|cargo)\b')]
    for k,p in patterns:
        if re.match(p,s):return k
    return 'other'
def collect(archive):
    if hashlib.sha256(archive.read_bytes()).hexdigest()!='388515e4503488d6a27afa1c534dc113bc419ec02eca915f618aa5d1b3e29b0b':
        raise ValueError('archive mismatch')
    tasks={}
    with tarfile.open(archive) as tf:
        for f in tf:
            if not f.name.endswith('.traj.json'):continue
            task=Path(f.name).name[:-10]
            messages=json.load(tf.extractfile(f))['messages']
            actions=[]
            for i,(a,b) in enumerate(zip(messages,messages[1:])):
                if a['role']!='assistant' or b['role']!='user':continue
                m=re.search(r'```bash\s*\n([\s\S]*?)\n```',a['content'])
                if not m or not b['content'].startswith('<returncode>'):continue
                cmd,obs=m[1].encode(),b['content'].encode()
                if 0<min(len(cmd),len(obs)) and max(len(cmd),len(obs))<=65536:
                    actions.append((i,category(m[1]),cmd,obs))
            tasks[task]=actions
    if len(tasks)!=500:raise ValueError('expected 500 traces')
    return tasks
def profile(tasks):
    seq=[r for t in tasks.values() for r in t]
    def q(arr):
        a=sorted(arr)
        return [a[math.ceil(p*len(a))-1] for p in (.1,.5,.9)]
    return dict(tasks=len(tasks),actions=len(seq),projects=dict(collections.Counter(k.rsplit('-',1)[0] for k in tasks)),
                categories=dict(collections.Counter(r[1] for r in seq)),turns=q([len(v) for v in tasks.values()]),
                commandBytes=q([len(r[2]) for r in seq]),responseBytes=q([len(r[3]) for r in seq]))
def subset(tasks,root):
    selected=json.loads((root/'dialogue.json').read_text())
    return {k[:-4]:[r for r in tasks[k[:-4]] if r[0] in info['indices']] for k,info in selected.items()}
if __name__=='__main__':
    all_tasks=collect(Path(sys.argv[1]))
    print(json.dumps(dict(corpus=profile(all_tasks),selected=profile(subset(all_tasks,Path(sys.argv[2])))),indent=2))
