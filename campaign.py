#!/usr/bin/env python3
"""Run or audit a deterministic workload matrix. Requires Python 3.9+."""
import argparse, csv, hashlib, json, os, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)
JOBS, CASES = {}, {}
for manifest in ("manifest.json", "symbols.json"):
    data = json.loads((HERE/"workloads"/manifest).read_text())
    JOBS.update(data["jobs"])
    CASES.update(data["cases"])
REF = json.loads((HERE/"workloads/reference_runs.json").read_text())
for count in (4,8):
    CASES[f"lookup{count}"] = [f"{'MS'[k%2]}{k}" for k in range(count)]
    CASES[f"bigmix{count}"] = [f"{'LC'[k%2]}{k}" for k in range(count)]
    CASES[f"biglookup{count}"] = [f"{'LS'[k%2]}{k}" for k in range(count)]
    CASES[f"mixedrev{count}"] = list(reversed(CASES[f"mix{count}"]))
    CASES[f"memback{count}"] = list(reversed(CASES[f"mem{count}"]))
    CASES[f"symback{count}"] = list(reversed(CASES[f"sym{count}"]))

BASE = Path(os.environ.get("GEM5_BASE", "/usr/local/bin/base.opt"))
VMT = Path(os.environ.get("GEM5_VMT","/usr/local/bin/gem5.opt"))
DEFAULT = dict(miss=17,switch=8,asid=2,tlb="tagged",latency=50,l2=0,dtlb=64,walk=40,rms="fixed",lanes=2)

def case(key,mode,variant="main",**kw):
    opts = dict(DEFAULT,**kw)
    return dict(key=key,mode=mode,variant=variant,jobs=CASES[key],**opts)

def plan(which):
    if which=="custom":
        keys=os.environ.get("VMT_JOBS","").replace(" ","").split(",")
        if not 2<=len(keys)<=8 or any(k not in JOBS for k in keys):
            raise ValueError("Choose 2-8 synthetic jobs, e.g. M0,S1,C2,L3")
        if len({JOBS[k]["pid"] for k in keys})!=len(keys):
            raise ValueError("Each job must use a different final digit (PID)")
        key=f"custom{len(keys)}"
        CASES[key]=keys
        size=int(os.environ.get("VMT_L2_KIB",256))
        labels={0:"spread",256:"spreadL2",1024:"spreadBig"}
        if size not in labels:
            raise ValueError("VMT_L2_KIB must be 0, 256, or 1024")
        for mode in ("fifo","vmt"):
            yield case(key,mode,labels[size],switch=0,rms="cache",l2=size,miss=32 if size else 17)
    elif which=="demo":
        # Report headline comparisons, plus the aligned vs spread layout test.
        for key in ("large8","large4","mem4","mem8","cpu8","sym8","bigmix8","mix8"):
            for mode in ("fifo","vmt"):
                yield case(key,mode,"spreadL2",switch=0,rms="cache",l2=256,miss=32)
        for mode in ("fifo","vmt"):
            yield case("mem8",mode,"spread",switch=0,rms="cache")
        yield case("mem8","vmt","aligned",switch=0,rms="cache")
    elif which=="test":
        for mode in ["smt","fifo","vmt"]:
            yield case("mem2", mode, "noTLB",tlb="off")
        for key in ["cpu4","mem4","sym4","mix4","mem8"]:
            for mode in ["fifo","vmt"]:
                yield case(key,mode,"noTLB",tlb="off")
    elif which=="smoke":
        for key in ["mem4","sym4","mix4","cpu4"]:
            for mode in ["fifo","vmt"]:
                yield case(key,mode)
    elif which=="main":
        for n in (4,8):
            for typ in ("mem","sym","mix","cpu","lookup"):
                for mode in ["fifo","vmt"]:
                    yield case(typ+str(n),mode)
    elif which=="checks":
        for key in ("cpu2","mem2","sym2","mix2"):
            for mode in ("stock","smt","fifo","vmt"):
                yield case(key,mode,"noTLB",tlb="off")
            for mode in ("smt","fifo","vmt"):
                yield case(key,mode)
        for n in (4,8):
            for typ in ("mixedrev","memback","symback"):
                for mode in ("fifo","vmt"):
                    yield case(typ+str(n),mode)
    elif which=="sensitivity":
        for key in ("mem4","sym4","mem8","sym8"):
            for var, opts in [
                ("noTLB",dict(tlb="off")),("flush",dict(tlb="flush")),
                ("L2",dict(l2=256,miss=32)),("short",dict(latency=25)),
                ("long",dict(latency=100)),("smallTLB",dict(dtlb=16))]:
                for mode in ("fifo","vmt"):
                    yield case(key,mode,var,**opts)
            for var, opts in [("cost0",dict(switch=0,asid=0)),
                              ("cost22",dict(switch=20)),
                              ("cost52",dict(switch=50)),
                              ("age32",dict(miss=32)),
                              ("age60",dict(miss=60))]:
                yield case(key,"vmt",var,**opts)
    elif which=="wide":
        for n in (4,8):
            for typ in ("mem","sym","cpu","mix"):
                yield case(typ+str(n),"smt","wide")
    elif which=="rms":
        for n in (4,8):
            for typ in ("mem","sym","mix","cpu","lookup"):
                for mode in ("fifo","vmt"):
                    yield case(typ+str(n),mode,"cache",switch=0,rms="cache")
                yield case(typ+str(n),"vmt","lanes",switch=0,rms="lanes")
    elif which=="rmschecks":
        for key in ("mem4","mem8","sym4","sym8"):
            for var, opts in [("cacheL2",dict(l2=256,miss=32)),("cacheFlush",dict(tlb="flush")),
                              ("cacheSlow",dict(latency=100))]:
                for mode in ("fifo","vmt"):
                    yield case(key,mode,var,**opts,switch=0,rms="cache")
    elif which=="layout":
        # Same workloads, same two slots. Page offsets and only the named
        # environment variable differ between aligned and spread.
        for n in (8,4):
            for typ in ("mem","sym","mix","lookup","cpu"):
                for mode in ("fifo","vmt"):
                    yield case(typ+str(n),mode,"spread",switch=0,rms="cache")
                if typ in ("mem","sym") or n==8:
                    yield case(typ+str(n),"vmt","aligned",switch=0,rms="cache")
        for typ in ("mem","sym"):
            for n in (8,4):
                for var,opts in [("spreadL2",dict(l2=256,miss=32)),
                                 ("spreadFlush",dict(tlb="flush")),
                                 ("spreadSlow",dict(latency=100)),
                                 ("spreadShort",dict(latency=25)),
                                 ("spreadBig",dict(l2=1024,miss=32))]:
                    for mode in ("fifo","vmt"):
                        yield case(typ+str(n),mode,var,**opts,switch=0,rms="cache")
    elif which=="study":
        # Separate the effect of changing L2 capacity from changing the
        # threshold. Charge another 12 cycles as an explicit sensitivity.
        for n in (4,8):
            for typ in ("mem","sym"):
                for var, opts in [
                    ("spreadLate",dict(miss=32)),
                    ("spreadL2Early",dict(miss=17,l2=256)),
                    ("spreadCost12",dict(switch=12)),
                    ("spreadTLBoff",dict(tlb="off")),
                ]:
                    for mode in ("fifo","vmt"):
                        yield case(typ+str(n),mode,var,rms="cache",**dict({"switch":0},**opts))
            for typ in ("memback","symback","mixedrev"):
                for mode in ("fifo","vmt"):
                    yield case(typ+str(n),mode,"spread",switch=0,rms="cache")
        for key in ("mem2","sym2","cpu2","mix2"):
            for mode in ("fifo","vmt"):
                yield case(key,mode,"spread",switch=0,rms="cache")
    elif which=="capacity":
        for n in (2,4,8):
            for var,opts in [("spreadL2",dict(l2=256,miss=32)),
                             ("spreadBig",dict(l2=1024,miss=32)),
                             ("spread",dict())]:
                for mode in ("fifo","vmt"):
                    yield case(f"large{n}",mode,var,switch=0,rms="cache",**opts)
    elif which=="isolation":
        # All programs ignore argv. Varying its length changes the initial
        # stack/argument state without altering the test computation.
        for n in (4,8):
            for typ in ("mem","sym","cpu","mix","lookup"):
                for mode in ("fifo","vmt"):
                    yield case(typ+str(n),mode,"spreadArgv",switch=0,rms="cache")
    elif which=="translation":
        # Vary translation policy or the ASID handoff cost one at a time.
        for n in (4,8):
            for var,opts in [("spreadL2NoTLB",dict(tlb="off")),
                             ("spreadL2Flush",dict(tlb="flush")),
                             ("spreadL2Asid12",dict(asid=12))]:
                for mode in ("fifo","vmt"):
                    yield case(f"large{n}",mode,var,l2=256,miss=32,switch=0,rms="cache",**opts)
    elif which=="mixedl2":
        # Complete the common L2 setting for heterogeneous and compute-only
        # batches, then compare all two-process controls to the un-gated O3.
        for n in (4,8):
            for typ in ("bigmix","biglookup","cpu","mix","lookup"):
                for mode in ("fifo","vmt"):
                    yield case(typ+str(n),mode,"spreadL2",l2=256,miss=32,switch=0,rms="cache")
        for key in ("mem2","cpu2","sym2","mix2","large2"):
            # large2 FIFO/VMT are already present in capacity.
            for mode in (("smt",) if key=="large2" else ("smt","fifo","vmt")):
                yield case(key,mode,"spreadL2",l2=256,miss=32,switch=0,rms="cache")
    elif which=="full":
        for s in ("rms","main","checks","rmschecks","wide","sensitivity"):
            yield from plan(s)
    else:
        raise ValueError(which)

def check(pred,detail):
    if not pred:
        raise ValueError(str(detail))

def file_sha(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()

def verify_engine(root, meta, cache):
    """Check the simulator identity against the manifest captured at launch."""
    binary=meta["command"][0]
    manifest=root/"binaries.json"
    if manifest not in cache:
        records=json.loads(manifest.read_text())
        check(isinstance(records,dict) and records and
              all(re.fullmatch("[0-9a-f]{64}",value) for value in records.values()),
              ("invalid binary manifest",manifest))
        cache[manifest]=records
    check(cache[manifest].get(binary)==meta["binary"],("simulator hash",binary))

def name(row):
    return '-'.join(row[k] for k in ("key","variant","mode"))

def cli(row):
    mode=row["mode"]
    binary=BASE if mode=="stock" else VMT
    flags=["experiment.py",",".join(row["jobs"]),"--mode","smt" if mode=="stock" else mode]
    for k in DEFAULT:
        flags.extend(["--"+k,str(row[k])])
    if row["variant"]=="spreadArgv":
        flags.append("--distinct-argv")
    return str(binary),flags

def validate(d,r):
    cfg=json.loads((d/"config.json").read_text())["system"]
    cpu=cfg["cpu"]
    selected=r["jobs"]
    n=len(selected)
    mode=r["mode"]
    scheduled=mode in ("fifo","vmt")
    log=(d/"log").read_text()
    stats={v[0]:v[1] for line in (d/"stats.txt").read_text().splitlines() if len(v:=line.split())>=2}
    def val(s): return int(stats[s])
    def metric(k,where="system.cpu.vmt."): return int(stats.get(where+k,0))
    check("exiting with last active thread context 0" in log,"abnormal exit")
    check(cfg["clk_domain"]["clock"]==[500] and cfg["cache_line_size"]==64 and
          cfg["mem"]["type"]=="SimpleMemory","timing configuration")
    check(cpu["numThreads"]==n and cpu["type"]=="BaseO3CPU" and len(cpu["isa"])==n,"configuration")
    check(all(a["type"]=="ArmISA" for a in cpu["isa"]),"ISA")
    check(cpu.get("vmtSlots",0)==(2 if scheduled else 0),"physical slots")
    check(cpu["numROBEntries"]==192 and cpu["instQueues"][0]["numEntries"]==64 and
          cpu["LQEntries"]==cpu["SQEntries"]==32 and cpu["issueWidth"]==cpu["commitWidth"]==8,"budgets")
    check(cfg["dcache"]["size"]==32768 and cfg["mem"]["latency"]==1000*r["latency"],"memory model")
    check(all(cfg[c]["size"]==32768 and cfg[c]["assoc"]==8 for c in ("icache","dcache")),"L1")
    check(cpu["smtNumFetchingThreads"]==1 and cpu["smtFetchPolicy"]==cpu["smtCommitPolicy"]=="RoundRobin" and
          cpu["instQueues"][0]["smtIQPolicy"]==cpu["smtROBPolicy"]==cpu["smtLSQPolicy"]=="Partitioned","SMT policy")
    check(len(cpu["instQueues"])==1 and all(cpu[k+"Width"]==8 for k in
          ("fetch","decode","rename","dispatch","issue","commit")),"pipeline widths")
    check(cfg.get("l2",{}).get("size",0)==1024*r["l2"],"L2 size")
    check(cpu["mmu"].get("seAsidTiming",False)==(r["tlb"]!="off"),"TLB model")
    check(cpu["mmu"].get("seFlushOnSwap",False)==(r["tlb"]=="flush"),"TLB switch")
    if r["tlb"]!="off":
        check([cpu["mmu"]["se"+k] for k in ("ITlbSize","DTlbSize","L2TlbSize","L2Cycles","WalkCycles","Walkers")]==
              [32,r["dtlb"],512,6,r["walk"],4],"TLB parameters")
    maps=set(re.findall(r"LAB_MAP tid=(\d+) pid=(\d+) va=0x40000000 pa=(0x[0-9a-f]+)",log))
    check(len(maps)==len({pa for _,_,pa in maps})==n,("VA mappings",maps))
    insts,exitAt,phys=[],[],[]
    for tid,key in enumerate(selected):
        job=JOBS[key]
        check(cpu["workload"][tid]["pid"]==job["pid"],("PID",key))
        check(cpu["workload"][tid]["executable"]=="/project/"+job["elf"],("ELF",key))
        expected_argv=["/project/"+job["elf"]]+(["x"*(48*(tid+1))] if r["variant"]=="spreadArgv" else [])
        check(cpu["workload"][tid]["cmd"]==expected_argv,("argv",key))
        pa=[addr for t,pid,addr in maps if int(t)==tid and int(pid)==job["pid"]]
        check(len(pa)==1,("address space",tid,key,pa))
        phys.extend(pa)
        check((d/(key+".txt")).read_text()==job["expected"]+"\n",("mismatch",key))
        e=re.findall(r"(\d+): system.cpu: T"+str(tid)+r" : syscall Calling exit\(0\)",log)
        check(len(e)==1,("exit",tid,key,e))
        exitAt.append(int(e[0]))
        inst=val(f"system.cpu.commitStats{tid}.numInsts")
        check(inst==REF[key]["insts"],("commit count",tid,key,inst,REF[key]["insts"]))
        insts.append(inst)
    ticks=val("simTicks")
    cycles=val("system.cpu.numCycles")
    check(val("simFreq")==10**12 and ticks==max(exitAt),"unexpected end")
    vkeys="switches wakeups switchIns exitRefills noReady blockedCycles switchSlotCycles drainSlotCycles runningSlotCycles emptySlotCycles maxRunning maxResident maxROB maxIQ maxLQ maxSQ squashedROB requestAge wakeLatency".split()
    counters={k:metric(k) for k in vkeys}
    tlb={k:metric(k,"system.cpu.mmu.seTlb.") for k in "itlbAccess dtlbAccess itlbMiss dtlbMiss stlbHit walks coalesced invalidations staleReturns queuedTicks".split()}
    rms={k:metric(k,"system.cpu.vmtRms.") for k in "saves restores saveBytes restoreBytes nominalCycles slotCycles packets responses checked retries untrackedDests recoveredDirty initialVariants additionalRestores legacyDifferent handoffChecks handoffWords".split()}
    regFree=""
    if scheduled:
        check(cpu["vmtMissCycles"]==(0 if mode=="fifo" else r["miss"]),"trigger")
        check(cpu["vmtSwitchCycles"]==r["switch"] and cpu["vmtAsidCycles"]==r["asid"],"cost")
        matches=re.findall(r"VMT_REG_FREE (.+)",log)
        check(len(set(matches))==1,"no register accounting")
        regFree=matches[0]
        check(0<metric("maxRunning")<=2 and 0<metric("maxResident")<=2,("slot limit",counters))
        for k,lim in (("maxROB",192),("maxIQ",64),("maxLQ",32),("maxSQ",32)):
            check(metric(k)<=lim,(k,metric(k)))
        check(metric("switches")==metric("wakeups")==metric("switchIns"),("request matching",counters))
        check(metric("exitRefills")==n-2,("exit refill count",counters))
        check(metric("switchSlotCycles")==metric("switches")*(r["switch"]+r["asid"]),"state transfer accounting")
        for k in range(n):
            check(metric(f"swapsByThread::{k}")==metric(f"wakeByThread::{k}"),("wake by thread",k))
        check(metric("runningSlotCycles")+metric("switchSlotCycles")+metric("drainSlotCycles")+
              metric("emptySlotCycles")+rms["slotCycles"]==2*cycles,("slot accounting",counters,cycles,rms))
        check(rms["saves"]*8==rms["saveBytes"] and rms["restores"]*8==rms["restoreBytes"],"RMS bytes")
        if r["rms"]!="fixed":
            check(cpu["vmtRmsLanes"]==r["lanes"] and cpu["vmtRmsTiming"]==(r["rms"]=="cache"),"RMS configuration")
            check(rms["slotCycles"]>=rms["nominalCycles"],("transfer duration",rms))
            if metric("switches"): check(rms["slotCycles"]>0,"missing register transfer")
        if r["rms"]=="lanes":
            check(not rms["packets"] and rms["slotCycles"]==rms["nominalCycles"],("lanes",rms))
        if r["rms"]=="cache":
            check("VMT_RMS_MASK" in log,"need release build with full scalar audit")
            check(rms["handoffChecks"]==metric("switches") and rms["handoffWords"]==48*rms["handoffChecks"],("handoff",rms))
            check(rms["legacyDifferent"]<=rms["additionalRestores"]<=rms["restores"],("restore masks",rms))
            check(rms["untrackedDests"]==0,("unmodeled destinations",rms))
            if r["variant"]=="spreadArgv":
                check(rms["initialVariants"]>0,("initial state probe ineffective",rms))
            check(rms["packets"]==rms["responses"]==rms["saves"]+rms["restores"],("cache packets",rms))
            check(rms["checked"]==rms["restores"],("register readback",rms))
            frames=set(re.findall(r"VMT_RMS tid=(\d+) pa=(0x[0-9a-f]+) scalarWords=",log))
            if r["variant"].startswith("spread") or r["variant"]=="aligned":
                stride=7 if r["variant"].startswith("spread") else 0
                traced=set(re.findall(r"VMT_RMS tid=(\d+) pa=(0x[0-9a-f]+) scalarWords=(\d+) page=(0x[0-9a-f]+) strideLines=(\d+) lineBytes=(\d+) offset=(\d+)",log))
                check(len(traced)==n,"layout diagnostic missing")
                pages=set()
                for tid,pa,words,page,step,ls,off in traced:
                    base=int(page,16)
                    check(base%4096==0 and int(off)==int(tid)*stride*64 and int(step)==stride and int(ls)==64,"layout")
                    check(int(pa,16)==base+int(off) and int(off)+8*int(words)<=4096,"frame out of page")
                    pages.add(base)
                check(len(pages)==n and pages.isdisjoint({int(pp,16) for pp in phys}),"reserved page overlap")
            check(len(frames)==len({pp for _,pp in frames})==n,"RMS page identity")
            check({pp for _,pp in frames}.isdisjoint(phys),"overlapping RMS page")
        if mode=="fifo" or n==2: check(metric("switches")==0,"unexpected switch")
        check(tlb["invalidations"]==(metric("switches") if r["tlb"]=="flush" else 0),"flushes")
    if r["tlb"]!="off":
        check(tlb["itlbAccess"]>0 and tlb["dtlbAccess"]>0 and tlb["walks"]>=n,"missing TLB events")
    # gem5 suppresses zero write stats if no dirty line reaches SimpleMemory.
    mem={k:metric(k+"::total","system.mem.") for k in ("bytesRead","bytesWritten","numReads","numWrites")}
    check(mem["numReads"]>0 and mem["numReads"]*64==mem["bytesRead"] and
          mem["numWrites"]*64==mem["bytesWritten"],("memory line accounting",mem))
    l2={k:val("system.l2."+k+"::total") if r["l2"] else "" for k in ("overallMisses","overallAccesses")}
    return {**r,"jobs":",".join(selected),"n":n,"ticks":ticks,"us":ticks/1e6,"cycles":cycles,
            "insts":sum(insts),"ipc":sum(insts)/cycles,"exit_us":",".join(str(t/1e6) for t in exitAt),
            "mean_us":sum(exitAt)/n/1e6,"pa":",".join(phys),"regFree":regFree,
            "dcMiss":val("system.dcache.overallMisses::total"),**counters,**tlb,**rms,**mem,
            "l2Miss":l2["overallMisses"],"l2Access":l2["overallAccesses"]}

def run_one(root,r,repeat,verify,hashes):
    d=root/name(r)
    binary,flags=cli(r)
    if not verify and (repeat or not (d/"done.json").exists()):
        d.mkdir(parents=True,exist_ok=True)
        (d/"done.json").unlink(missing_ok=True)
        for job in r["jobs"]:
            (d/(job+".txt")).unlink(missing_ok=True)
        cmd=[binary,"--debug-flags=SyscallBase","-d",str(d)]+flags
        env=dict(os.environ,VMT_RMS_STRIDE_LINES="7" if r["variant"].startswith("spread") else "0")
        data=dict(strideLines=int(env["VMT_RMS_STRIDE_LINES"]),spec=r,binary=hashes[binary],config=hashes["experiment.py"],command=cmd)
        (d/"spec.json").write_text(json.dumps(data,indent=2)+"\n")
        t0=time.monotonic()
        with (d/"log").open("w") as f:
            sub=subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=1800 if r["key"].startswith("large") else 600)
        check(sub.returncode==0,(name(r),sub.returncode,(d/"log").read_text()[-1200:]))
        print(f"{name(r)} finished in {time.monotonic()-t0:.1f}s",flush=True)
    spec=json.loads((d/"spec.json").read_text())
    check(spec["spec"]==r,"parameter drift")
    check(spec.get("strideLines",0)==(7 if r["variant"].startswith("spread") else 0),"stride drift")
    check(spec["config"]==file_sha("experiment.py") and spec["command"][4:]==flags,"configuration drift")
    if not verify:
        check(spec["binary"]==hashes[binary] and spec["config"]==hashes["experiment.py"],"stale run, choose a fresh directory")
    result=validate(d,r)
    if not verify: (d/"done.json").write_text(json.dumps(result,indent=2)+"\n")
    return result

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--suite",default="demo",choices="test demo custom smoke main checks sensitivity wide rms rmschecks layout full study capacity isolation translation mixedl2".split())
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--only",help="regex matching case-variant-mode")
    p.add_argument("--verify",action="store_true",help="validate raw results without running gem5")
    p.add_argument("--repeat",action="store_true",help="rerun into the selected output directory")
    p.add_argument("--workers",type=int,default=2)
    a=p.parse_args()
    selected=[row for row in plan(a.suite) if not a.only or re.search(a.only,name(row))]
    check(selected,"empty matrix")
    for task in JOBS:
        check(file_sha(JOBS[task]["elf"])==JOBS[task]["sha256"]==REF[task]["sha256"],task)
    a.out.mkdir(exist_ok=True,parents=True)
    hashes={} if a.verify else {p:file_sha(p) for p in {"experiment.py"}|{cli(r)[0] for r in selected}}
    rows,failures=[],[]
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        pending={ex.submit(run_one,a.out,r,a.repeat,a.verify,hashes):r for r in selected}
        for f in as_completed(pending):
            label=name(pending[f])
            try:
                v=f.result()
                rows.append(v)
                print(f"PASS {label:26} {v['us']:10.4f} us   swaps={v['switches']:6} walks={v['walks']}",flush=True)
            except Exception as e:
                failures.append(label)
                print(f"FAIL {label} {e!r}",file=sys.stderr,flush=True)
    if failures: raise SystemExit("Failed: "+", ".join(failures))
    free={row["regFree"] for row in rows if row["regFree"]}
    check(len(free)<=1,("unmatched free register budgets",free))
    rows.sort(key=name)
    with (a.out/(a.suite+("-subset" if a.only else "")+".csv")).open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"Validated {len(rows)} runs. Free register counts: {free}")
if __name__=="__main__": main()
