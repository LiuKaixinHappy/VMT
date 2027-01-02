#!/usr/bin/env python3
"""Execute the nine FS variants or validate their existing evidence in place."""
import argparse
import csv
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import re

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE/'workloads'))
from validate import parse_log, MODES
VARIANTS = ('B0', 'V2','V4','V8','V16','K2','K4','K8','K16')
VSTATS = ('registrations osSwitches osBlocked osPreempted osTickSwitches requests '
          'accepted rejected switches retained evictions residentSwitches noPeer '
          'responses nominatedSwitches ageCycles responseCycles').split()
KSTATS = ('kccSaveStarts kccSaveComplete kccRestoreReads kccLookups kccHits '
          'kccForwarded kccReadConflicts kccWriteDrops kccInvalidations '
          'kccReplacements kccServiceCycles').split()


def check(cond, msg):
    if not cond:
        raise ValueError(str(msg))


def digest(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for block in iter(lambda:f.read(1<<20),b''):
            h.update(block)
    return h.hexdigest()


def validate(folder, variant, mode, workers, scale, *, slice_observation=None):
    raw = (folder/'run.log').read_text(errors='replace')
    check('FS_COMPLETE' in raw and 'switching cpus' in raw, 'incomplete FS run')
    cfg = json.loads((folder/'config.json').read_text())
    s=cfg['system']
    cpu=s['o3']
    d=s['dcache']
    check(cfg['full_system'] and cpu['type']=='BaseO3CPU' and cpu['numThreads']==1
          and s['clk_domain']['clock']==[500] and s['cache_line_size']==64
          and cpu['isa'][0]['type']=='ArmISA', 'expected 2 GHz Arm O3 FS SMT1')
    check((cpu['fsVmtContexts'],d['kccEntries'])==
          (int(variant[1:]) if variant[0]=='V' else 0,
           int(variant[1:]) if variant[0]=='K' else 0),'mismatched variant')
    check(cpu['fsVmtThreshold']==32 and cpu['fsVmtCooldown']==4096 and
          d['kccLatency']==1 and not d['kccObserveOnly'],'timing settings changed')
    check([s[x]['size'] for x in ('icache','dcache','l2')]==[32768,32768,262144],
          'cache size mismatch')
    for cache,latency,count in [('icache',2,16),('dcache',2,16),('l2',8,32)]:
        c=s[cache]
        check((c['assoc'],c['tag_latency'],c['data_latency'],c['response_latency'],
               c['mshrs'],c['write_buffers'])==(8,latency,latency,2 if cache=='l2' else 1,count,16),
              'cache timing or capacity mismatch')
    check(all(cpu[k+'Width']==8 for k in ('fetch','decode','rename','dispatch','issue','wb','commit'))
          and (cpu['numROBEntries'],cpu['LQEntries'],cpu['SQEntries'])==(192,32,32)
          and cpu['branchPred']['conditionalBranchPred']['type']=='TournamentBP','O3 mismatch')
    check(s['mem']['type']=='SimpleMemory' and s['mem']['latency']==50000 and
          s['mem']['range']=='2147483648:2684354560' and float(s['mem']['bandwidth'])==37,
          'memory mismatch')
    if mode=='slice':
        check(slice_observation is not None,'missing validated snapshot record')
        guest=[slice_observation]
    else:
        guest = parse_log((folder/'system.terminal').read_text(errors='replace'),
                      mode=mode,workers=workers,scale=scale,guest=True,require_registration=True)
    times=[json.loads(t) for t in (folder/'times.jsonl').read_text().splitlines()]
    check(len(times)==len(guest),'ROI count mismatch')
    stops=re.findall(r'^FS_STOP (\S+) (\d+) m5_exit instruction encountered 0$',raw,re.M)
    wanted=[(stage+'-'+t['name'],str(t[key])) for t in times for stage,key in
            [('begin','begin'),('end','end')]]
    check(len(stops)==len(wanted)+2 and stops[0][0]=='boot' and stops[-1][0]=='done'
          and stops[1:-1]==wanted,'unexpected exit markers')
    dumps=re.findall(r'Begin Simulation Statistics(.*?)End Simulation Statistics',
                     (folder/'stats.txt').read_text(),re.S)
    # SIGUSR1 may add a non-resetting snapshot inside a long ROI.
    # Keep only exact marker boundaries. simTicks below also detects any reset.
    wanted_ticks=[t['end'] for t in times]
    final_ticks=[int(re.search(r'^finalTick\s+(\d+)\s',d,re.M)[1]) for d in dumps]
    check(final_ticks==sorted(final_ticks),'unordered stats dumps')
    dumps=[d for d,end in zip(dumps,final_ticks) if end in wanted_ticks]
    check(len(dumps)==len(guest),'missing or duplicate ROI dump')
    rows=[]
    for obs,t,stat in zip(guest,times,dumps):
        check(obs['name']==t['name'] and t['variant']==variant,'ROI order mismatch')
        fields={m[0]:int(m[1]) for m in re.findall(r'^([\w.:]+)\s+([0-9]+)\s',stat,re.M)}
        check(fields['simTicks']==t['cycles']*500==t['end']-t['begin']
              and fields['finalTick']==t['end'] and t['cycles']>0,'invalid tick window')
        for prefix,keys in [('system.o3.fsVmt.',VSTATS),('system.dcache.',KSTATS)]:
            t.update({k:fields[prefix+k] for k in keys})
        t['committed']=fields['system.o3.commitStats0.numInsts']
        t['o3cycles']=fields['system.o3.numCycles']
        if mode=='slice':
            t.update(l1dDemandMisses=fields['system.dcache.demandMisses::total'],
                     l2DemandMisses=fields['system.l2.demandMisses::total'],
                     dtlbMisses=fields['system.o3.mmu.dtb.misses'])
        check(t['committed']>0 and t['osSwitches']>0,'missing O3 instructions or scheduler markers')
        check(t['requests']==t['accepted']+t['rejected'] and
              t['accepted']==t['switches']+t['retained'] and
              t['nominatedSwitches']<=t['residentSwitches']<=t['switches']<=t['osSwitches'],
              'inconsistent VMT events')
        if variant[0]!='V': check(t['requests']==0,'unexpected VMT request')
        if variant[0]=='K':
            check(t['kccSaveStarts']>0 and t['kccRestoreReads']>0,'KCC instruction not recognized')
        else:
            check(not t['kccForwarded'] and not t['kccSaveStarts'],'unexpected KCC event')
        check(t['kccForwarded']<=t['kccHits']<=t['kccRestoreReads'],'invalid KCC statistics')
        t.update({k:v for k,v in obs.items() if not k.startswith('worker_')})
        rows.append(t)
    return rows


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('lab',type=Path)
    ap.add_argument('--image',default='vmt-arm:25')
    ap.add_argument('--sim',default='gem5.opt')
    ap.add_argument('--out',default='results')
    ap.add_argument('--workers',type=int,default=16)
    ap.add_argument('--scale',type=int,default=1)
    ap.add_argument('--mode',choices=['all','smoke',*MODES],default='all')
    ap.add_argument('--jobs',type=int,default=3)
    ap.add_argument('--variants',choices=VARIANTS,nargs='+',default=list(VARIANTS))
    ap.add_argument('--verify-only',action='store_true')
    args=ap.parse_args()
    root=args.lab.resolve(strict=True)
    check(re.fullmatch(r'[A-Za-z0-9_-]+',args.out),'use one output directory name')
    out=root/args.out
    out.mkdir(exist_ok=True)
    check(len(set(args.variants))==len(args.variants),'duplicate variant')
    if not args.verify_only:
        keys=[args.sim,'boot.arm64','linux-6.12/vmlinux','init.cpio']
        meta={key:digest(root/key) for key in keys}
        meta.update(workers=args.workers,scale=args.scale,mode=args.mode,
                    boot=digest(HERE/'boot.py'),command=digest(HERE/'one.sh'))
        manifest=out/'experiment.json'
        if manifest.exists():
            check(json.loads(manifest.read_text())==meta,'inputs changed. use a new --out')
        else:
            check(not list(out.iterdir()),'results without manifest')
            manifest.write_text(json.dumps(meta,indent=2)+'\n')
    def one(variant):
        folder=out/variant
        if not args.verify_only and not (folder/'run.log').exists():
            cmd=['docker','run','--rm','--network=none','--ulimit','core=0',
                 '-v',f'{root}:/lab','-v',f'{HERE}:/cfg:ro','-w','/lab',
                 '-e','SIM=/lab/'+args.sim,args.image,'bash','/cfg/one.sh',
                 variant,args.mode,str(args.workers),str(args.scale),'/lab/'+args.out+'/'+variant]
            print('START',variant,flush=True)
            subprocess.run(cmd,check=True)
        rows=validate(folder,variant,args.mode,args.workers,args.scale)
        print('PASS',variant,[(r['name'],r['cycles'],r['osSwitches']) for r in rows],flush=True)
        return rows
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows=[r for group in pool.map(one,args.variants) for r in group]
    if 'B0' in args.variants:
        base={r['name']:r for r in rows if r['variant']=='B0'}
        for r in rows:
            b=base[r['name']]
            check(r['checksum']==b['checksum'] and r['units']==b['units'],'work differs')
            r['speedup']=b['cycles']/r['cycles']
    stem='results' if set(args.variants)==set(VARIANTS) else 'partial-'+'-'.join(args.variants)
    if args.mode=='all' and stem=='results':
        for v in args.variants:
            if v.startswith('V'):check(any(x['requests'] for x in rows if x['variant']==v),v+' inactive')
    (out/(stem+'.json')).write_text(json.dumps(rows,indent=2)+'\n')
    with (out/(stem+'.csv')).open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)

if __name__=='__main__':
    main()
