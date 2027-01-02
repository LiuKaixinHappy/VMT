"""Download and hash-check the selected public trajectories and test files."""
import concurrent.futures as cf
import hashlib,json,re,subprocess,sys,tarfile
from pathlib import Path
here=Path(__file__).resolve().parent
root=Path(sys.argv[1]).resolve()
cases=root/'cases'
cases.mkdir(exist_ok=True)
def get(path,sha,*urls):
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest()==sha:return
    tmp=path.with_suffix(path.suffix+'.partial')
    for url in urls:
        if subprocess.run(['curl','--http1.1','-fLsS','--connect-timeout','8','--max-time',('900' if path.name=='qemu.deb' else '150' if len(urls)==1 else '22'),'--retry','1',url,'-o',str(tmp)]).returncode:continue
        if hashlib.sha256(tmp.read_bytes()).hexdigest()==sha:
            tmp.replace(path)
            return
    raise RuntimeError(f'cannot fetch verified {path}')
def materialize(r):
    file=cases/r['file']
    rel=f"{r['repo']}/{r['base_commit']}/{r['filename']}"
    via=f"{r['repo']}@{r['base_commit']}/{r['filename']}"
    get(file,r['source_sha256'],f'https://raw.githubusercontent.com/{rel}',f'https://cdn.jsdelivr.net/gh/{via}')
    task=r['instance']
    trace=root/(task+'.traj.json')
    if hashlib.sha256(trace.read_bytes()).hexdigest()!=r['trajectory_sha256']: raise ValueError(task)
    msg=json.loads(trace.read_text())['messages'][r['message_index']]
    action=re.search(r'```bash\s*\n([\s\S]*?)\n```',msg['content'])
    if msg['role']!='assistant' or not action or action[1].strip()!=r['command']:
        raise ValueError('trace command mismatch: '+task)
    file.with_suffix('.json').write_text(json.dumps(r,indent=2)+'\n')
records=json.loads((here/'selection.json').read_text())
archive=root/'source.tgz'
submission='verified_20250802_mini-v1.0.0_qwen3-coder-480b-a35b-instruct'
commit='d92db6145a0ced5303bb4fe4478fe8466cd1d0d0'
get(archive,'388515e4503488d6a27afa1c534dc113bc419ec02eca915f618aa5d1b3e29b0b',
    f'https://codeload.github.com/SWE-bench-submissions/{submission}/tar.gz/{commit}')
with tarfile.open(archive,'r:gz') as tf:
    for r in records:
        task=r['instance']
        name=task+'.traj.json'
        (root/name).write_bytes(tf.extractfile(f'{submission}-{commit}/{task}/{name}').read())
with cf.ThreadPoolExecutor(6) as pool:list(pool.map(materialize,records))
get(root/'qemu.deb','c73711af02b97cd5e2667e735d9c06890c57165517110ca4e646c95a7083158d',
    'https://deb.debian.org/debian/pool/main/q/qemu/qemu-user_10.0.13+ds-0+deb13u1_arm64.deb',
    'https://mirrors.tuna.tsinghua.edu.cn/debian/pool/main/q/qemu/qemu-user_10.0.13%2Bds-0%2Bdeb13u1_arm64.deb')
