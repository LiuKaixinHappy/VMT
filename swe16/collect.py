"""Run the same original pytest command for one file at a time per trajectory."""
import concurrent.futures as cf
import itertools,json,subprocess,sys
from pathlib import Path
cases=Path('/cases')
out=Path('/complete')
out.mkdir(exist_ok=True)
items=[(p,json.loads(p.read_text())) for p in sorted(cases.glob('*.json'))]
def capture(group):
    for path,info in group:
        target=out/(info['instance']+'.json')
        if target.exists():return True
        try:
            run=subprocess.run([sys.executable,'/lab/capture.py',str(path),str(out)],
               stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=150)
        except subprocess.TimeoutExpired:
            print('timeout',path,flush=True)
            continue
        print(run.stdout.strip(),flush=True)
        if run.returncode==0:return True
    return False
groups=[list(g) for _,g in itertools.groupby(items,key=lambda x:x[1]['instance'])]
good=0
for j in range(0,len(groups),4):
    with cf.ThreadPoolExecutor(4) as ex:good+=sum(ex.map(capture,groups[j:j+4]))
    if good>=16:break
if good<16:raise RuntimeError('insufficient real captures')
