"""Full-system AArch64 snapshot batches, using the Linux scheduler and real O3 retirement."""
import argparse, csv, gzip, hashlib, json, re, struct, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
FS=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(FS.parent/'runner'),str(FS)]
import ksim
from rms_events import rms_events
from live import attach_live, verify_live, TOOLS, CHANNELS
from workloads import load_suite, check_elf, require
from initramfs import pack
from suite import validate, VARIANTS, digest

def manifest(root,n,insts=None,end_pc=None,end_hits=None,start=False):
    plan,_=load_suite(root,n,pattern_limit=16)
    require(plan,"no workload batches")
    if not (root/'ksim.json').exists() and insts is None and end_pc is None:
        require(not end_hits,'--end-hits requires --end-pc')
        for batch in plan.values():
            for job in batch:
                job['ksim']=ksim.prepare(Path(job['elf']),dict(start_at_entry=start,end_marker=True))
    else:
        ksim.configure(root,plan,insts,end_pc,end_hits,start)
    paths={}
    if (root/'paths.json').is_file():
        paths=json.loads((root/'paths.json').read_text())
    elif (root/'evidence.json').is_file() and 'top16' in plan:
        rows=json.loads((root/'evidence.json').read_text())
        paths={r['instance']+'.elf':r['path'] for r in rows}
    if paths:
        require(n==len(paths), 'pass a worker count matching the independent path manifest')
    for batch in plan.values():
        for row in batch:
            if paths:
                row['expected_path']=int(paths[Path(row['elf']).name],0)
            require(Path(row['cwd'])==root, 'FS snapshot replay requires default cwd')
    return plan

def attach_dialogue(root,batch):
    items=json.loads((root/'dialogue.json').read_text())
    require(len(items)==len(batch) and set(items)=={Path(r['elf']).name for r in batch},
            'need exactly one dialogue per distinct task')
    for r in batch:
        name=Path(r['elf']).name
        spec=items[name]
        raw=(root/(name+'.ipc')).read_bytes()
        require('expected_path' in r and 0<len(raw)<=2*1024**2 and
                hashlib.sha256(raw).hexdigest()==spec['sha256'],'invalid dialogue for '+name)
        off=calls=0
        while off<len(raw):
            require(off+8<=len(raw),'short IPC header')
            a,b=struct.unpack_from('<II',raw,off)
            off+=8+a+b
            calls+=1
            require(0<min(a,b) and max(a,b)<=65536 and off<=len(raw),'invalid IPC length')
        require(calls==spec['calls']==len(spec['indices']) and len(raw)-8*calls==spec['payload'],
                'invalid IPC totals')
        r['dialogue']=spec
        r['ipc']=raw

def archive(batch,group=False):
    files,ids=dict(batch[0].get('assets',{})),{}
    if group: files["group"]=b"1"
    memory=0
    for i,row in enumerate(batch):
        if 'ipc' in row: files['ipc'+str(i)]=row['ipc']
        src=Path(row['elf'])
        require(not row['args'] and 'stdin' not in row and 'expected_stdout' not in row,
                "FS snapshots do not support args, stdin or stdout validation")
        if src not in ids:
            require(src.stat().st_size < 128*1024**2,'ELF exceeds initrd limit')
            ids[src]=len(ids)
            files['elf'+str(ids[src])]=src.read_bytes()
        cfg=row['ksim']
        _,loads=check_elf(src)
        segments=[]
        for seg in loads:
            if not seg['memsz']: continue
            segments.append([seg['vaddr'],seg['memsz'],seg['filesz'],seg['offset'],
                             7 if seg['executable'] else 3])
        maps=cfg['maps']
        for off,va,size in zip(maps[::3],maps[1::3],maps[2::3]):
            segments.append([va,size,size,off,7])
        memory+=sum((s[1]+s[0]%4096+4095)//4096*4096 for s in segments)
        require(memory+sum(map(len,files.values())) < 400*1024**2,
                'guest mappings plus initrd exceed safe 512 MiB guest budget, reduce --workers')
        regs=[0]*34
        mask=0
        for j,val in zip(cfg['regs'][::2],cfg['regs'][1::2]):
            mask |= 1<<j
            regs[j]=val
        fields=cfg['window']+[int(cfg['start_at_entry']),mask]+regs+[len(segments),ids[src]]+sum(segments,[])
        files['job'+str(i)]=struct.pack('<'+'Q'*len(fields),*fields)
    require(sum(map(len,files.values())) < 128*1024**2,'initrd too large for 512 MiB FS')
    program='tool-init' if 'ipc' in batch[0] else 'slice-init'
    return pack(batch[0].get('guest') or (FS/'runtime'/program).read_bytes(),extra=files)


def hardware_events(log,pids,variant):
    pending={}
    seen=set()
    selected=None
    swaps=0
    swaps_at={}
    returns_at={}
    latencies=[]
    remaining=[]
    interrupts={}
    parked={}
    yields=0
    parks=0
    irqs=0
    early=0
    for line in log.splitlines():
        if line.startswith('GROUP_YIELD '):
            a,_=map(int,line.split()[1:])
            require(a in pids and parked and variant.startswith('V'),'unexpected ownership conflict')
            yields+=1
            continue
        if line.startswith('GROUP_PARK '):
            a,b,_=map(int,line.split()[1:])
            require(a in interrupts and interrupts[a][0]==b and a not in parked,
                    'unexpected group park')
            parked[a]=(b,selected)
            selected=None
            parks+=1
            continue
        if line.startswith('GROUP_RESUME '):
            a,b=map(int,line.split()[1:])
            require(a in parked and parked[a][0]==b and selected is None,
                    'unexpected group resume')
            _,selected=parked.pop(a)
            continue
        if not line.startswith('HW_'):
            continue
        tag,*fields=line.split()
        values=list(map(int,fields))
        if tag in ('HW_IRQ','HW_ERET'):
            a,b,tick=values
            require({a,b}<=pids,'invalid IRQ identity')
            if tag=='HW_IRQ':
                require(a not in interrupts,'nested group interrupt')
                interrupts[a]=(b,tick)
                irqs+=1
            else:
                require(a not in parked and a in interrupts and interrupts[a][0]==b and
                        interrupts[a][1]<=tick,'invalid IRQ return')
                del interrupts[a]
            continue
        require(variant.startswith('V'),f'{variant}: unexpected hardware event')
        if tag=='HW_MISS':
            a,b,seq,start,notify,now=values
            require(start<=notify<=now and seq not in seen and selected is None,
                    'invalid LLC event')
            pending[seq]=(a,now)
            seen.add(seq)
            selected=(a,b,seq,now)
        elif tag=='HW_RETURN':
            a,seq,tick=values
            require(seq in pending and pending[seq][0]==a and pending[seq][1]<=tick,
                    'unexpected load response')
            returns_at[seq]=tick
            remaining.append(tick-pending[seq][1])
            del pending[seq]
        elif tag=='HW_SWAP':
            a,b,tick=values
            require(a!=b and {a,b}<=pids,'invalid hardware handoff')
            if selected:
                require(selected[:2]==(a,b) and tick>=selected[3],'wrong handoff target')
                swaps_at[selected[2]]=tick
                latencies.append(tick-selected[3])
                early+=selected[2] in pending
                selected=None
            swaps+=1
        else:
            raise ValueError('unknown hardware event '+tag)
    require(not parked and not interrupts and not pending and selected is None,'unpaired hardware events')
    def median_cycles(ticks):
        # 2 GHz O3 is checked by validate(). Use nearest rank.
        return sorted(ticks)[(len(ticks)-1)//2]/500 if ticks else 0
    return dict(hwSwaps=swaps,hwMisses=len(seen),hwReturns=len(seen),
                hwBeforeReturn=early,hwParks=parks,hwYields=yields,hwIrqs=irqs,hwSaveP50=median_cycles(latencies),
                hwRemainingP50=median_cycles(remaining),
                hwMarginP50=median_cycles([returns_at[i]-t for i,t in swaps_at.items()]))


def measured(folder,variant,jobs):
    terminal=(folder/'system.terminal').read_text(errors='replace')
    log=(folder/'run.log').read_text(errors='replace')
    n=len(jobs)
    require(f'SLICE_BOOT {n}\n' in terminal and 'SLICE_READY\n' in terminal and
            'SLICE_FAULT' not in terminal and 'AGENT_ERROR' not in terminal,
            f'{folder}: guest failed, inspect system.terminal')
    def records(text,tag,width):
        matches=re.findall('^'+tag+r' ([0-9 ]+)$',text,re.M)
        rows=[list(map(int,x.split())) for x in matches]
        require(len(rows)==n and all(len(x)==width for x in rows) and
                sorted(x[0] for x in rows)==list(range(n)), f'{folder}: invalid {tag} records')
        return sorted(rows)
    tasks=records(terminal,'SLICE_TASK',6)
    inside=log.split('FS_STOP begin-slice ')[-1].split('FS_STOP end-slice ')[0]
    retired=records(inside,'KSIM_RETIRE',8)
    require(len(set(x[1] for x in tasks))==n,'non-unique process IDs')
    info=[]
    for job,task,ret in zip(jobs,tasks,retired):
        idx,pid,start,begin,nv,ni=task
        _,tid,pc,last,count,path,seen,marker=ret
        cfg=job['ksim']
        entry,budget,end,hits,resume=cfg['window']
        expected=entry if cfg['start_at_entry'] else (resume or start+4)
        require(path==job.get('expected_path',path),
                f'{folder}: independent instruction path mismatch for worker {idx}')
        require(tid==pid and begin==pc==expected and count>0 and
                (start==0)==cfg['start_at_entry'] and
                (cfg['entry_word']!=ksim.DUMP or start==entry) and
                (not budget or count==budget) and (not end or (last==end and seen==hits)) and
                marker==int(not (budget or end)) and job.get('expected_insts',count)==count,
                f'{folder}: ROI mismatch for {job["label"]}, worker {idx}: {task} {ret}')
        info.append(dict(worker=idx,elf=job['label'],pid=pid,start=hex(start),first=hex(pc),
                         last=hex(last),insts=count,path=hex(path),voluntary=nv,involuntary=ni))
    if 'dialogue' in jobs[0]:
        for idx,calls,payload in records(terminal,'TOOL_DONE',3):
            spec=jobs[idx]['dialogue']
            require((calls,payload)==(spec['calls'],spec['payload']),'incomplete dialogue')
            info[idx].update(calls=calls,payload=payload,dialogueSha256=spec['sha256'])
    else:
        require('TOOL_DONE' not in terminal,'unexpected dialogue')
    ctxt=re.findall(r'^SLICE_DONE (\d+)$',terminal,re.M)
    require(len(ctxt)==1,'missing guest completion')
    signature=[[r[k] for k in ('worker','start','first','last','insts','path')] for r in info]
    if 'dialogue' in jobs[0]:
        signature.extend([[r['calls'],r['payload'],r['dialogueSha256']] for r in info])
    if 'live' in jobs[0]:
        actual=records(terminal,'TOOL_RESULT',6)
        verify_live(actual,jobs,info)
        signature.extend(actual)
    else:
        require('TOOL_RESULT' not in terminal,'unverified tool results')
    obs=dict(name='slice',workers=n,units=sum(x['insts'] for x in info),
             checksum=hashlib.sha256(json.dumps(signature).encode()).hexdigest(),
             voluntary=sum(x['voluntary'] for x in info),involuntary=sum(x['involuntary'] for x in info),
             ctxt=int(ctxt[0]))
    row,=validate(folder,variant,'slice',n,1,slice_observation=obs)
    row.update(hardware_events(inside,{t[1] for t in tasks},variant))
    if 'RMS_' in inside or 'mem=511M' in (folder/'config.json').read_text():
        row.update(rms_events(inside,{t[1] for t in tasks}))
        require(row['rmsStreams']==row['hwSwaps'], 'unmatched physical transfers')
    if 'dialogue' in jobs[0]:
        row.update(toolCalls=sum(r['calls'] for r in info),toolBytes=sum(r['payload'] for r in info))
    if 'live' in jobs[0]:
        row.update(liveCalls=len(info),sourceBytes=sum(r['sourceBytes'] for r in info),
                   liveBytes=sum(16+r['resultBytes'] for r in info))
    return row,info

def write_json(file,data):
    file.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')

def export(out,meta):
    if meta.get('index_study'):
        from index_study import evaluate
        return evaluate(out,meta,measured)
    if meta.get('wake_study'):
        from wake_study import evaluate
        return evaluate(out,meta,measured)
    if meta.get('fetch_study'):
        from fetch_study import evaluate
        return evaluate(out,meta,measured)
    if meta.get('study'):
        from policy_study import evaluate
        return evaluate(out,meta,measured)
    require(len(meta['cases'])==meta.get('planned',len(meta['cases'])), 'incomplete workload collection')
    rows,details=[],[]
    for key,item in meta['cases'].items():
        for v in VARIANTS:
            if 'dialogue' in item['jobs'][0]:
                require((out/key/v/'input.sha256').read_text().strip()==item['initrd'],
                        f'{key}/{v}: boot image differs from the shared image')
            row,proc=measured(out/key/v,v,item['jobs'])
            if meta.get('hw_group'):
                require(row['requests']==0,'unexpected scheduling trap in group')
            if meta.get('rms'):
                require('rmsStreams' in row, 'missing reserved memory')
            if meta.get('policy','round')!='round' and v.startswith('V'):
                from policy_study import counters
                trace=(out/key/v/'run.log').read_text()
                require('VMT_POLICY '+meta['policy']+'\n' in trace,'missing policy confirmation')
                counters(trace,meta['policy'])
            if v=='B0': base=row
            require(row['checksum']==base['checksum'],f'{key}/{v}: path differs from B0')
            row.update(name=key,speedup=base['cycles']/row['cycles'])
            rows.append(row)
            details.extend(dict(name=key,variant=v,**r) for r in proc)
    for name,records in [('results',rows),('processes',details)]:
        with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=list(records[0]),lineterminator='\n')
            w.writeheader()
            for record in records:
                w.writerow({k:"'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v
                            for k,v in record.items()})
    write_json(out/'results.json',rows)
    render(out,meta,rows)
    print('PASS',len(rows),'FS windows,',len(details),'processes.',out/'report.html')

def runtime(lab,wake=False):
    rt=FS/'runtime'
    for line in (rt/'SHA256SUMS').read_text().splitlines():
        sha,name=line.split()
        require(digest(rt/name)==sha,'runtime checksum failure: '+name)
    (lab/'linux-6.12').mkdir()
    for name in ('gem5.opt','linux-6.12/vmlinux'):
        artifact='vmlinux-wake.gz' if wake and name.endswith('vmlinux') else Path(name).name+'.gz'
        with gzip.open(rt/artifact) as src:
            (lab/name).write_bytes(src.read())
    (lab/'gem5.opt').chmod(0o755)
    (lab/'boot.arm64').write_bytes((rt/'boot.arm64').read_bytes())

def run(args):
    if args.wake_cost:args.wake_study=True
    if args.sandbox: args.dialogue=args.rms=True
    require(sum((args.research,args.control,args.transfer,args.fetch_study,args.wake_study,args.index_study))<=1,'choose one study mode')
    if args.index_study or args.wake_study or args.fetch_study or args.transfer or args.control or args.research:args.study=True
    if args.study or args.policy!='round':args.rms=True
    require(not args.study or args.policy=='round','--study covers every policy')
    if args.rms: args.hw_group=True
    if args.verify:
        out=args.verify.resolve(strict=True)
        return export(out,json.loads((out/'experiment.json').read_text()))
    require(args.max_ticks>0,'--max-ticks must be positive')
    require(args.inputs is not None and args.roi,'supply DIR --roi')
    require(2<=args.workers<=32 and args.workers%2==0 and args.jobs>0,
            'use an even --workers from 2 to 32, positive --jobs')
    plan=manifest(args.inputs.resolve(strict=True),args.workers,args.insts,args.end_pc,
                  args.end_hits,args.start_at_entry)
    require(args.dialogue or not (args.inputs/'dialogue.json').exists(),
            'input contains tool exchanges, include --dialogue --rms to time them')
    require(args.sandbox or not (args.inputs/'tools/reference').exists(),'use --sandbox to execute real tools')
    if args.only:
        require(all(k in plan for k in args.only),'unknown --only name. Choices: '+str(list(plan)))
        plan={k:plan[k] for k in args.only}
    parent=args.output.resolve()
    parent.mkdir(parents=True,exist_ok=True)
    out=Path(tempfile.mkdtemp(prefix='fs-',dir=parent))
    print('Results:',out,flush=True)
    image=args.image
    if not image:
        local='vmt-runtime:python3.12.13-arm64-57cd7c3a7a27'
        image=local if not subprocess.call(['docker','image','inspect',local],
              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) else 'python@sha256:57cd7c3a7a273101a6485ba99423ee568157882804b1124b4dd04266317710de'
    meta=dict(planned=len(plan),workers=args.workers,image=image,argv=sys.argv[1:],cases={},
              runtime=(FS/'runtime/SHA256SUMS').read_text())
    subprocess.run(['docker','run','--rm','--network=none','--platform','linux/arm64',image,
                    'python3','-c','import platform; assert platform.machine()=="aarch64"'],check=True)
    with tempfile.TemporaryDirectory(dir=out,prefix='runtime-') as tmp:
        lab=Path(tmp)
        runtime(lab,args.wake_study or args.index_study)
        meta['index_study']=args.index_study
        meta['wake_study']=args.wake_study
        meta['wake_cost']=args.wake_cost
        meta['fetch_study']=args.fetch_study
        meta['transfer']=args.transfer
        meta['control']=args.control
        meta['research']=args.research or args.control or args.transfer
        meta['study']=args.study
        meta['policy']=args.policy
        meta['rms']=args.rms
        meta['hw_group']=args.hw_group
        write_json(out/'experiment.json',meta)
        for index,(label,batch) in enumerate(plan.items(),1):
            key=f'S{index:03d}'
            folder=out/key
            folder.mkdir()
            if args.dialogue:
                require(args.rms,'use --rms for matched dialogue experiments')
                attach_dialogue(args.inputs,batch)
                label='pytest + tool IPC'
            if args.sandbox:
                attach_live(args.inputs,batch)
                label='SWE16 · pytest + live tools + IPC'
            cpio=archive(batch,args.hw_group)
            (lab/'init.cpio').write_bytes(cpio)
            jobs=[{k:r[k] for k in ('label','sha256','ksim','expected_insts','expected_path','dialogue','live') if k in r} for r in batch]
            meta['cases'][key]=dict(label=label,jobs=jobs,initrd=hashlib.sha256(cpio).hexdigest())
            write_json(out/'experiment.json',meta)
            print(key,label,flush=True)
            def simulate(pair):
                v,policy=pair
                path=folder/(v+'-'+policy if args.study else v)
                path.mkdir()
                cmd=['docker','run','--rm','--platform','linux/arm64','--network=none','--ulimit','core=0',
                     '-e','VMT_FS_KSIM=1','-e',f'SLICE_MAX_TICKS={args.max_ticks}','-v',f'{lab}:/lab:ro','-v',f'{FS}:/cfg:ro',
                     '-v',f'{path}:/out','-w','/lab',image,'bash','/cfg/one.sh',v,'slice',str(args.workers),'1','/out']
                label=policy
                if args.index_study:
                    wake,index=label.split('-')
                    cmd[2:2]=['-e','VMT_WAKE='+wake,'-e','VMT_TLB_INDEX='+index]
                    policy='pair' if v.startswith('V') else 'round'
                if args.wake_study:
                    from wake_study import decode
                    wake,policy=decode(v,policy)
                    cmd[2:2]=['-e','VMT_WAKE='+wake]
                if args.fetch_study:
                    if policy!='off': cmd[2:2]=['-e','VMT_FETCH_SLOTS='+policy]
                    policy='pair' if v.startswith('V') else 'round'
                if args.index_study or args.transfer or args.fetch_study or args.wake_study: cmd[2:2]=['-e','VMT_FS_WALK_GUARD=1']
                if args.rms: cmd[2:2]=['-e','VMT_FS_RMS=1']
                if args.hw_group: cmd[2:2]=['-e','VMT_FS_GROUP=1']
                if args.dialogue:
                    cmd[2:2]=['-e','VMT_FS_DIALOGUE=1']
                if v.startswith('V') and args.rms:
                    cmd[2:2]=['-e','VMT_FS_POLICY='+policy]
                print('START',key,v,label,flush=True)
                if subprocess.run(cmd).returncode:
                    raise RuntimeError(f'{key}/{v}: inspect {path}/run.log and system.terminal')
                row,_=measured(path,v,jobs)
                print('PASS',key,v,label,row['cycles'],'cycles,',row['osSwitches'],'switches',flush=True)
            with ThreadPoolExecutor(max_workers=args.jobs) as pool:
                if args.index_study:
                    from index_study import experiments
                    pairs=experiments()
                elif args.wake_study:
                    from wake_study import experiments
                    pairs=experiments(args.wake_cost)
                elif args.fetch_study:
                    from fetch_study import experiments
                    pairs=experiments()
                elif args.study:
                    from policy_study import experiments
                    pairs=experiments(args.research,args.control,args.transfer)
                else:
                    pairs=[(v,args.policy if v.startswith('V') else 'round') for v in VARIANTS]
                list(pool.map(simulate,pairs))
    export(out,meta)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('inputs',type=Path,nargs='?')
    p.add_argument('--verify',type=Path,help='recheck an existing output directory without Docker')
    p.add_argument('--study',action='store_true',help='run B0 plus round, pace, reuse and hybrid at V8 and V16')
    p.add_argument('--wake-cost',action='store_true',help='resident wake, isolated and with a load gate')
    p.add_argument('--index-study',action='store_true',help='matched L2 TLB indexing study with switch timing')
    p.add_argument('--wake-study',action='store_true',help='compare eligible wake hints with and without VMT residency')
    p.add_argument('--fetch-study',action='store_true',help='matched EEVDF and VMT instruction history study')
    p.add_argument('--transfer',action='store_true',help='compare Hybrid, pair, weave and woven at V8 and V16')
    p.add_argument('--control',action='store_true',help='compare inactive, predict and bounded at V8 and V16')
    p.add_argument('--research',action='store_true',help='compare Hybrid and four extensions at V8 and V16')
    p.add_argument('--policy',choices=('round','pace','reuse','hybrid','predict','tlb','regs','combined','inactive','bounded','pair','weave','woven'),default='round')
    p.add_argument('--rms',action='store_true',help='enable hardware group with physical register store and O3 injection')
    p.add_argument('--hw-group',action='store_true',help='trusted bounded EL0 snapshots only')
    p.add_argument('--sandbox',action='store_true',help='trusted ARM64 sandbox image with live tools, implies --dialogue --rms')
    p.add_argument('--dialogue',action='store_true',help='include recorded tool IPC in the timed region')
    p.add_argument('--roi',action='store_true')
    p.add_argument('--workers',type=int,default=16)
    p.add_argument('--only',action='append',help='workload name, repeatable')
    p.add_argument('--jobs',type=int,default=3)
    p.add_argument('--max-ticks',type=int,default=5000000000000,help='simulation tick limit per stage')
    p.add_argument('--output',type=Path,default=FS.parent/'results')
    p.add_argument('--image')
    p.add_argument('--start-at-entry',action='store_true')
    stop=p.add_mutually_exclusive_group()
    stop.add_argument('--insts',type=int)
    stop.add_argument('--end-pc')
    p.add_argument('--end-hits',type=int)
    run(p.parse_args())


def render(out,meta,rows):
    from html import escape
    import shlex
    cases=meta['cases']
    require(bool(cases),'empty experiment')
    template=(FS/'report.html.in').read_text()
    def replace_block(start,end,text):
        nonlocal template
        i=template.index(start)
        j=template.index(end,i)
        template=template[:i]+text+template[j:]
    # Reuse the FS report's layout, measurements, hardware description and
    # controls. Keep conclusions specific to the synthetic suite out of this report.
    replace_block('<h3 style="margin-top:24px">','<section id="events">','</section>\n')
    replace_block('<section id="extra"','<section id="design">','')
    replace_block('if(data.extended.length)','const views=', '')
    replace_block('const labels=', 'const cases=', 'const labels=data.labels;\n')
    replace_block("$('lead').textContent=", 'const views=', """
$('lead').textContent=data.meta.workers+' 个进程 · '+sc.length+' 批切片 · 每批独立启动 Linux。相对 EEVDF，周期最少的 VMT 配置耗时变化为 '+pct(1/V.speedup-1)+'，KCC 为 '+pct(1/K.speedup-1)+'。负值表示用时缩短。';
""")
    template=template.replace('Agent 沙箱，增加虚拟上下文能快多少？','切片重放 · EEVDF、VMT 与 KCC').replace(
        '八项','全部负载').replace('不含 grep 子进程','只覆盖起点放行后至结束处理的区间')
    if meta.get('hw_group'):
        template=template.replace('切片重放 · EEVDF、VMT 与 KCC','组内硬件调度 · EEVDF、VMT 与 KCC')
        replace_block('<article><h3>V ·','<article><h3>K ·',"""
<article><h3>V · 受限跨进程 VMT 原型</h3><p>EEVDF 决定谁进入执行窗口。窗口内由模拟硬件在就绪且驻留的独立地址空间间轮转。V4 含当前执行者，最多另有三个候选。所有配置都经相同入口恢复初始现场。</p></article>
""")
        replace_block('<div class="panel box"><h3>VMT','<div class="panel box"><h3>KCC',"""
<div class="panel box"><h3>进程 A 等待数据时，谁运行？</h3>
<ol><li>L2 读未命中按物理行匹配，标签延迟加三周期后通知。触发读到达 ROB 队首仍未完成时，轮转队列跳过未就绪、非驻留和已完成的进程。没有候选就继续等。</li>
<li>硬件撤销该读及更年轻指令。原请求继续。A 通过用户态保存序列写入自己的私有页，屏障后硬件切换 TTBR0 和 TTBR1，B 通过恢复序列加载现场。整个过程占用真实 O3 和缓存资源。</li>
<li>B 完成时先归还 Linux 所有者。已完成的进程以后被 EEVDF 选中时直接走结束处理。内核记账仍归原所有者。IRQ 时先恢复原任务页表，原任务直接返回时续跑。IRQ 触发调度时保留交接状态，等 Linux 再次选中原任务时恢复。被借用进程在原任务挂起期间获调度时，在入口调用 sched_yield 后重试。切片内发生同步异常则中止。</li></ol>
<p>限可信、无系统调用、固定 TLS 的短切片。尚无论文的受保护 RMS、按脏位选择寄存器、译码后注入、推测切换和重叠恢复。当前现场布局为 800 B，TLS 固定，使用用户态映射和屏障。速度仅代表此原型。</p></div>
""")
        replace_block("$('reading').innerHTML=", "$('scene').innerHTML=", """
$('reading').innerHTML='最快 VMT 配置 '+V.variant+' 触发 '+fmt(V.hwMisses)+' 次访存换出，含归还共 '+fmt(V.hwSwaps)+' 次硬件交接，专用调度异常 '+fmt(V.requests)+' 次。硬件交接和 Linux 切换分别计数。'+(V.hwSwaps?'':'该配置没有触发硬件交接。')+' '+K.variant+' 提前返回 '+fmt(K.kccForwarded)+' 个恢复读包。';
""")
        replace_block(" block(['requests'", " block(['kccSaveComplete'", """
 block(['committed','l1dDemandMisses','l2DemandMisses','dtlbMisses'],['总提交指令','L1D 需求未命中','L2 需求未命中','数据 TLB 未命中'],'计数包含内核、恢复和测量代码。每个进程的现场页偏移相同，16 份现场可能竞争 8 路 L1D 的同一缓存组。未命中数不能直接折算为停顿周期。')+
 block(['hwMisses','hwReturns','hwSwaps','hwBeforeReturn','hwIrqs','hwParks','hwYields','hwSaveP50','hwRemainingP50','hwMarginP50','requests','evictions'],['触发换出','原读返回','硬件交接','早于返回','组内 IRQ','挂起','冲突让出','交接 P50','原读 P50','剩余 P50','专用异常','驻留淘汰'],'触发换出只计成功选中候选的读。原读返回按触发请求序号配对。硬件交接包含完成后归还。早于返回指完成页表交接时触发读仍在途，不保证新进程已经执行有效指令。组内 IRQ 只计配对返回的中断。挂起计中断期间因 Linux 调度而暂停的次数。冲突让出是入口调用 sched_yield 的次数，计入总周期。前两项 P50 均从决定换出算起，分别到更换页表和原读返回，单位为周期。剩余 P50 按每次原读返回减交接时刻求中位数，负值表示交接前原读已经返回。交接 P50 未包含新进程恢复阶段。无样本显示 0。专用异常应为零。','V')+
""")
        template=template.replace("const get=(s,v)=>", """
if (sc.length>1) for(const v of vs)
  for(const key of ['hwSaveP50','hwRemainingP50','hwMarginP50']) all[v][key]='—';
const get=(s,v)=>""")
        template=template.replace("committed:['提交指令'", "hwSwaps:['硬件交接','含组内轮转和归还。'],committed:['提交指令'")
    if meta.get('rms'):
        template=template.replace('组内硬件调度 · EEVDF、VMT 与 KCC','物理现场区与硬件调度 · ARM O3')
        replace_block('<div class="panel box"><h3>进程 A','<div class="panel box"><h3>KCC',"""
<div class="panel box"><h3>一次跨进程交接</h3>
<ol><li>Linux 6.12 通过注册、唤醒和切换事件给出候选及调度额度。硬件在驻留且就绪的任务中轮转。L2 缺失通知按物理行匹配，延迟为标签查询加 3 周期。</li>
<li>撤销触发读和更年轻的指令，保留原访存请求。队首以外可向前检查最多 64 条 ROB 指令。旧指令继续执行，新的寄存器操作可推测进入流水线。更老的错误路径触发原生重命名回滚，取消尚未提交的交接。切换页表前禁止从新进程取指。</li>
<li>512 MiB 中 Linux 可用上限 511 MiB。最高 1 MiB 是物理 RMS，帧为 4 KiB，按进程错开缓存行。初始化在计时外。保存脏寄存器，恢复双方历史写入、脏位和初始值差异的并集。SP 总是恢复，TLS、FP 控制和页表由控制器处理。普通切换不执行用户态保存函数。</li>
<li>内部读写跳过指令缓存和 ISA 解码，经 O3 前端队列、重命名、ROB、IQ、LSQ 和数据缓存执行。新进程的无依赖指令可与恢复重叠。内部指令不计入切片工作量。</li>
<li>在 Linux update_curr 路径中，按载体和借用进程结算执行时间，更新实际执行者的虚拟运行时间和截止时间。组外调度仍由 EEVDF 决定。组内 IRQ 可挂起后恢复，已进入的内部操作批次会延后 IRQ。</li></ol>
<p>仅覆盖单 CPU、单公平队列、固定页表及 TLS、无系统调用的可信 AArch64 用户切片。没有跨核迁移、信号和通用缺页移交。这里的硬件为时序仿真模型，RMS 通过 Linux 内存上限与内部操作类型限制访问，未验证恶意内核或 DMA 隔离。</p></div>
""")
        template=template.replace(" block(['kccSaveComplete'", """
 block(['rmsStreams','rmsStores','rmsLoads','rmsReentries','rmsOverlaps','rmsPartial','rmsAborts','rmsBudget'],['交接批次','保存操作','恢复操作','重新进入','执行重叠','非队首提交','推测撤销','额度归还'],'保存和恢复按成功交接中的寄存器操作计数。重新进入为 Linux 重新调度后完整恢复，单独统计。执行重叠指最后一次恢复响应之前，IEW 已取出至少一条未标为撤销的新用户指令，允许随后被撤销。','V')+
 block(['rmsTicks','rmsCharged','rmsReceipts'],['借用时间 ps','内核转账 ns','确认次数'],'按任务对累计，Linux 以整数纳秒结算。每对不足 1 ns 的余数保留。复核会拒绝重复结算、超过借用额度或未结清整纳秒的结果。','V')+
 block(['kccSaveComplete'""")
        template=template.replace('每个进程的现场页偏移相同，16 份现场可能竞争 8 路 L1D 的同一缓存组。','物理现场按帧错开缓存行，仍与程序共享 L1D 和 L2。')
        template=template.replace('硬件交接包含完成后归还。','硬件交接包含完成和额度到期后的归还。')
        template=template.replace('交接 P50 未包含新进程恢复阶段。','交接 P50 截止到页表更换，未要求新进程完成恢复。')
        template=template.replace('VMT 最高 · ','VMT 最快 · ')
        template=template.replace(
            "hwSwaps:['硬件交接'", "rmsPartial:['非队首提交','推测交接最终生效的次数。'],rmsOverlaps:['执行重叠','新进程进入执行阶段早于最后一个恢复响应。'],rmsCharged:['已结算 ns','Linux 把借用时间转给实际执行者。'],hwSwaps:['硬件交接'")
        if any('expected_path' in j for c in cases.values() for j in c['jobs']):
            template=template.replace('每组运行相同的工作进程', '真实 pytest 单文件收集阶段。按每条切片的实际长度独立校验 Unicorn 提交路径。未覆盖完整任务。每组运行相同的工作进程')
    cmd=escape(shlex.join(['./run-fs.sh',*meta['argv']])).replace('@@DATA@@','&#64;&#64;DATA&#64;&#64;')
    names={'total':'全部合计'}
    index=''
    for key,case in cases.items():
        label=escape(case['label']).replace('@@DATA@@','&#64;&#64;DATA&#64;&#64;')
        names[key]=key+' · '+label
        b=next(r for r in rows if r['variant']=='B0' and r['name']==key)
        if meta.get('hw_group'):
            candidates=[r for r in rows if r['name']==key and r['variant'].startswith('V')]
            active=max(candidates,key=lambda r:r['hwSwaps'])
            note=(f"交接最多的 {active['variant']} 共交接 {active['hwSwaps']:,} 次，"
                  f"页表切换后至原读返回的中位间隔为 {active['hwMarginP50']:g} 周期。"
                  + ("恢复可与访存重叠，见执行重叠列。" if meta.get("rms") else "这段时间还需容纳恢复和重新取指。") if active['hwSwaps'] else
                  "本批未发生硬件交接，无法测量切换的净收益。")
            label+=f'<br><small>{note}</small>'
        index+=f'<tr><td>{key} · {label}</td><td>{b["units"]:,}</td><td>{b["osSwitches"]}</td><td>{b["osTickSwitches"]}</td></tr>'
    replace_block('<section id="work">','<details class="panel"><summary>查看 SHA-256',f"""
<section id="work"><h2><span class="idx">04</span>切片与计时边界</h2>
<p>每批 {meta['workers']} 个独立 Linux 进程。单文件会创建多个副本，混合队列按清单顺序循环。每批各配置单独启动，合计用周期之和求比。</p>
<div class="panel scroller"><table><thead><tr><th>负载</th><th>全批切片指令</th><th>B0 内核切换</th><th>B0 时钟触发</th></tr></thead><tbody>{index}</tbody></table></div>
<div class="panel box"><p>每个工作进程遇到实际执行的 0xff410110 后等待统一放行，显式入口模式从首条指令开始。终点为 0xff400110、指定用户指令数或第 K 次提交指定 PC。两个标记不计入切片指令。各进程的起止地址、指令数和路径摘要必须与 B0 匹配。</p>
<p>总周期覆盖父进程放行至全部工作进程停泊，包含屏障、信号返回、结束陷入、内核切换和等待。总提交指令包含这些额外路径。短窗口可能由测量开销主导。单次测量不代表统计显著性。用户态快照不会还原原机器的网络、文件描述符或完整调度历史。</p></div></section>
<section id="repeat"><h2><span class="idx">05</span>复测与数据核对</h2>
<p>在仓库根目录执行原命令。换机器时请替换输入和输出目录。</p><pre>{cmd}</pre>
<p>每行原始证据位于 S编号/配置名/。查看 <a href="processes.csv">processes.csv</a> 核对每个进程，<a href="results.csv">results.csv</a> 包含各批各组统计。原始日志可通过以下命令离线复核。</p>
<pre>./run-fs.sh --verify "/path/to/results/fs-xxxx"</pre>
""")
    if 'toolCalls' in rows[0]:
        template=template.replace('物理现场区与硬件调度 · ARM O3','SWE-bench · pytest 计算与工具通信')
        template=template.replace("+' 个进程 · '", "+' 个工作进程及等量工具进程 · '")
        panel=[]
        for key,case in cases.items():
            base=next(r for r in rows if r['variant']=='B0' and r['name']==key)
            if 'liveCalls' in base:
                panel.append(f"""<div class="panel box"><h3>{escape(key)} · 同一份镜像，九组校验通过</h3>
<p>全批执行 {base['units']:,} 条 pytest 计算指令，另有 {base['liveCalls']} 次真实工具调用。工作进程完成各自切片后发起请求，工具进程读取共 {base['sourceBytes']:,} 字节源码，在 tmpfs 上新建并编辑副本。八次 sed、四次 grep、两次 Git 差异检查和两次 TinyCC 编译均以独立子进程执行。返回内容和 ARM64 原生参考结果逐项比对长度和摘要。真实调用的请求及回包共 {base['liveBytes']:,} 字节。</p>
<p>随后重放 {base['toolCalls']:,} 轮记录的通信，共 {base['toolBytes']:,} 字节。通信走 Linux 管道、本机 TCP 或共享内存配合 futex。表内分别列出计算任务与通信轨迹，二者可来自不同项目。命令文本仅作为数据。未测外网、模型推理和物理磁盘等待。计时覆盖计算、工具执行与通信，VMT 只接管计算窗口，KCC 可作用于全程。</p>
<p>启动镜像 SHA-256</p><pre>{escape(case['initrd'])}</pre></div>""")
            else:
                panel.append(f"""<div class="panel box"><h3>{escape(key)} · 九组共用一份只读输入</h3>
<p>{len(case['jobs'])} 个工作进程执行共 {base['units']:,} 条 pytest 快照指令。每个进程完成计算后，向独立工具进程发送记录的命令，再阻塞读取记录的返回内容。全批共 {base['toolCalls']:,} 轮、双向 {base['toolBytes']:,} 字节。每组均已通过独立路径、通信轮次和字节校验。</p>
<p>包含 Linux 管道、调度、同步和收发校验。VMT 在计算窗口内工作，KCC 可覆盖整个计时区间。工具侧只重放通信，未执行命令或模拟模型推理、外网延迟。不同任务的计算和通信可交叠。</p>
<p>启动镜像 SHA-256</p><pre>{escape(case['initrd'])}</pre></div>""")
            cells=[]
            for job in case['jobs']:
                spec=job['dialogue']
                if 'live' in job:
                    kind,ch,size,count,digest=job['live']
                    extra=f"<td>{TOOLS[kind]}</td><td>{CHANNELS[ch]}</td><td>{escape(spec.get('trace',job['label'].removesuffix('.elf')))}</td>"
                    heads='<th>工具</th><th>通道</th><th>通信轨迹</th>'
                else:
                    extra=heads=''
                cells.append(f"<tr><td>{escape(job['label'])}</td><td>{job['expected_insts']:,}</td>{extra}"
                             f"<td>{spec['calls']:,}</td><td>{spec['payload']:,}</td></tr>")
            panel.append('<details class="panel"><summary>查看逐任务工作量</summary>'
                         '<div class="scroller"><table><thead><tr><th>任务</th><th>计算指令</th>'
                         +heads+'<th>重放轮次</th><th>重放字节</th></tr></thead><tbody>'
                         +''.join(cells)+'</tbody></table></div></details>')
        target='<div class="callout" id="reading"></div>'
        template=template.replace(target,target+''.join(panel))
        template=template.replace('负值表示用时缩短。','负值表示用时缩短。固定工作量包含计算和双向管道通信。')
        template=template.replace('每批 '+str(meta['workers'])+' 个独立 Linux 进程。单文件会创建多个副本，混合队列按清单顺序循环。','每个任务各有一对 Linux 工作进程与工具进程。')
    if 'liveCalls' in rows[0]:
        template=template.replace('SWE-bench · pytest 计算与工具通信','SWE-bench · 计算、工具执行与进程通信')
        template=template.replace('计算和双向管道通信','计算、工具子进程与三类进程通信')
    if meta.get('policy','round')!='round':
        from policy_study import NAMES
        title='VMT 调度策略为'+NAMES[meta['policy']]+'。'
        template=template.replace('<p id="lead"></p>','<p id="lead"></p><p>'+title+'</p>')
    data=dict(rows=rows,scenarios=list(cases),variants=VARIANTS,labels=names,meta=meta)
    payload=json.dumps(data,ensure_ascii=False).replace('<','\\u003c')
    (out/'report.html').write_text(template.replace('@@DATA@@',payload),encoding='utf8')

if __name__=='__main__':
    main()
