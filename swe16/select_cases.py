"""Extract standalone pytest actions, ranked by assistant rounds."""
import hashlib,json,re,sys,shlex
import duckdb
from pathlib import Path
W=Path(sys.argv[1]).resolve()
data=W/'verified.parquet'
if hashlib.sha256(data.read_bytes()).hexdigest()!='a45b1fe4e2f0c8390b2b2938ac83e92ed5979000856808f3679c07812e9e6dcd':
    raise ValueError('verified.parquet version mismatch')
meta={i:(r,c) for i,r,c in duckdb.query("select instance_id, repo, base_commit from read_parquet(?)",params=[str(data)]).fetchall()}
src=next(W.glob('verified_*'))
sha=lambda b: hashlib.sha256(b).hexdigest()
cases=[]
for path in sorted(src.glob('*/*.traj.json')):
    raw=path.read_bytes()
    t=json.loads(raw)
    name=t['instance_id']
    repo,commit=meta[name]
    messages=t['messages']
    count=sum(m['role']=='assistant' for m in messages)
    seen=set()
    for i,m in enumerate(messages):
        if m['role']!='assistant':continue
        b=re.search(r'```bash\s*\n([\s\S]*?)\n```',m['content'])
        if not b:continue
        cmd=b[1].strip()
        if not re.fullmatch(r'(?:python3? -m )?pytest [\w /.:=\-]+',cmd):continue
        argv=shlex.split(cmd)
        options=argv[1:] if argv[0]=='pytest' else argv[3:]
        files=[arg.split('::')[0].removeprefix('./') for arg in options if not arg.startswith('-')]
        if len(files)!=1 or not re.fullmatch(r'[a-zA-Z0-9_./-]+\.py',files[0]):continue
        filename=files[0]
        if '/' not in filename or '..' in filename or filename.startswith('/') or filename in seen:continue
        if any(not re.fullmatch(r'-(?:[vqsxr]+|-tb=(?:short|long|line|no)|-disable-warnings|-maxfail=1)',opt)
               for opt in options if opt.startswith('-')):continue
        seen.add(filename)
        cases.append(dict(instance=name,repo=repo,base_commit=commit,command=cmd,
                     rounds=count,message_index=i,trajectory_sha256=sha(raw),filename=filename))
cases.sort(key=lambda r:(-r['rounds'],r['instance'],r['message_index']))
print('candidates',len(cases),len({r['instance'] for r in cases}),flush=True)
(W/'eligible.json').write_text(json.dumps(cases,indent=2))
selection=json.loads(Path(__file__).with_name('selection.json').read_text())
for row in selection:
    expected=cases[int(Path(row['file']).stem)]
    if any(row[k]!=v for k,v in expected.items()):raise ValueError(row['instance'])
print('verified selected actions, order, trajectory hashes and base commits')
