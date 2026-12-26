"""Check relationships between validated experiments beyond per-run assertions."""
import csv,sys
from pathlib import Path
p=Path(sys.argv[1])
data=list(csv.DictReader(p.open()))
rows={(r['key'],r['variant'],r['mode']):r for r in data}
def require(flag,msg):
    if not flag: raise ValueError(msg)
require(len(rows)==len(data),'nonunique experiments')
jobs=sum(int(r['n']) for r in data)
print(f"{len(rows)} runs, {jobs} independent process completions")
for name in 'mem2 cpu2 sym2 mix2'.split():
    for var,modes in [('noTLB',('stock','smt','fifo','vmt')),('main',('smt','fifo','vmt'))]:
        checks=[rows[name,var,m] for m in modes]
        for field in ('ticks','insts','exit_us','pa','dcMiss'):
            vals=[r[field] for r in checks]
            require(len(set(vals))==1,(name,var,modes,field,vals))
        print('Neutral',name,var,checks[0]['us'],'us')
for (k,v,m),r in rows.items():
    if m!='vmt': continue
    b=rows[k,v,'fifo'] if (k,v,'fifo') in rows else rows[k,'main','fifo']
    for col in ('jobs','n','insts','pa','regFree','latency','l2','tlb','dtlb','walk'):
        require(r[col]==b[col],(k,v,col,r[col],b[col]))
    if v=='cache':
        print(f"{k:10} {float(b['ticks'])/float(r['ticks']):.4f}x  {r['switches']} swaps, {r['packets']} RMS requests")
    if k.startswith('mem') and int(r['n'])>2:
        require(int(r['switches'])>0,('no swap',k,v))
    if 'flush' in v.lower():
        require(int(r['invalidations'])==int(r['switches']),'missing invalidations')
scheduled=[r for r in data if r['mode'] in ['vmt','fifo']]
require(len(set(r['regFree'] for r in scheduled))==1 and scheduled[0]['regFree'],'rename budgets')
print('Register headroom:',scheduled[0]['regFree'])
print('Peak: ',{c:max(int(r[c]) for r in scheduled) for c in ('maxRunning','maxResident','maxROB','maxIQ','maxLQ','maxSQ')})
print('Sums across all runs:',{c:sum(int(r[c]) for r in scheduled) for c in ('switches','wakeups','switchIns','packets','responses','checked','untrackedDests','recoveredDirty')})
