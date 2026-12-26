#!/usr/bin/env python3
"""Build matched comparisons using validated CSVs. Times are simulated µs.

Use --audit on the published dataset. Pass one CSV, e.g. demo.csv, for
an independent rerun. No external Python packages are required.
"""
import argparse
import csv
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
COUNTS = {"full":190,"layout":67,"study":52,"capacity":18,"isolation":20,"translation":12,"mixedl2":33}

def require(ok, detail):
    if not ok:
        raise ValueError(detail)

def load(paths, audit=False):
    rows={}
    for path in paths:
        with path.open(newline="") as f:
            records=list(csv.DictReader(f))
        if audit:
            require(len(records)==COUNTS[path.stem],(path,len(records)))
        for r in records:
            label=(r["key"],r["variant"],r["mode"])
            require(label not in rows,("duplicate",label))
            rows[label]=r
    return rows

def same(a,b,cols):
    for field in cols:
        require(a[field]==b[field],(a["key"],a["variant"],b["variant"],a["mode"],b["mode"],
                                     field,a[field],b[field]))

def audit_all(rows):
    require(len(rows)==sum(COUNTS.values()),"incomplete matrix")
    scheduled=[r for r in rows.values() if r["mode"] in ("fifo","vmt")]
    require(len({r["regFree"] for r in scheduled})==1 and scheduled[0]["regFree"],"rename budgets")
    # Both directions of this check matter. Unrestricted two-thread O3
    # must match the old binary, and enabling VMT without a queued task
    # must match the exact same release with VMT disabled.
    neutral=("ticks","cycles","insts","exit_us","pa","dcMiss","bytesRead","bytesWritten")
    for key in ("mem2","cpu2","sym2","mix2"):
        for var,modes in (("noTLB",("stock","smt","fifo","vmt")),("main",("smt","fifo","vmt"))):
            for mode in modes[1:]:
                same(rows[key,var,modes[0]],rows[key,var,mode],neutral)
        for mode in ("fifo","vmt"):
            same(rows[key,"main","smt"],rows[key,"spread",mode],neutral)
    for key in ("mem2","cpu2","sym2","mix2","large2"):
        for mode in ("fifo","vmt"):
            same(rows[key,"spreadL2","smt"],rows[key,"spreadL2",mode],
                 neutral+("l2Access","l2Miss","itlbAccess","dtlbAccess","walks"))
    # Repeating the aligned condition in the layout run isolates the
    # page offsets from compiler, command-line and instrumentation changes.
    for (key,var,mode),r in rows.items():
        if var=="aligned":
            same(r,rows[key,"cache","vmt"],[k for k in r if k!="variant"])
        if var=="spread" and mode=="fifo" and (key,"cache","fifo") in rows:
            same(r,rows[key,"cache","fifo"],[k for k in r if k!="variant"])
        if var=="spreadArgv":
            same(r,rows[key,"spread",mode],("jobs","insts","n","regFree"))
            require(int(r["initialVariants"])>0,("no difference in starting registers",key))
            if mode=="vmt":
                require(int(r["legacyDifferent"])>0,("insensitive stack probe",key))
        if var in ("spreadL2Asid12","spreadL2Flush") and mode=="fifo":
            same(r,rows[key,"spreadL2","fifo"],neutral)
        if int(r["n"])==2 and mode in ("vmt","fifo"):
            require(int(r["switches"])==0,("unexpected swap",key,var))
        if mode=="vmt" and key.startswith("large") and int(r["n"])>2 and int(r["l2"])<=256:
            require(int(r["switches"])>0,("expected long-latency swaps",key,var))
    print(f'{len(rows)} simulations, {sum(int(r["n"]) for r in rows.values())} process completions')
    for group,cols in (("peaks","maxRunning maxResident maxROB maxIQ maxLQ maxSQ"),
                       ("sums","switches wakeups switchIns packets responses checked untrackedDests recoveredDirty handoffChecks handoffWords additionalRestores legacyDifferent")):
        op=max if group=="peaks" else sum
        print(group,{k:op(int(r[k]) for r in scheduled) for k in cols.split()})
    print("All no-candidate, rename, resource and layout controls passed.")

def compare(rows,strict=False):
    result=[]
    for (k,v,m),r in rows.items():
        if m!="vmt":
            continue
        base_variant={"aligned":"spread","lanes":"cache"}.get(v,v)
        if v.startswith(("age","cost")):
            base_variant="main"
        base=rows.get((k,base_variant,"fifo"))
        if base is None:
            require(not strict,("missing baseline",k,v))
            continue
        same(base,r,("jobs","n","insts","pa","regFree","latency","l2","tlb","dtlb","walk"))
        if v==base_variant:
            same(base,r,("miss","switch","asid","rms","lanes"))
        a,b=int(base["ticks"]),int(r["ticks"])
        speed=a/b
        stays=list(zip(r["jobs"].split(","),map(float,base["exit_us"].split(",")),
                       map(float,r["exit_us"].split(","))))
        require(len(stays)==int(r["n"]) and max(t[1] for t in stays)==a/1e6 and
                max(t[2] for t in stays)==b/1e6,("exit times",k,v))
        worst=max(stays,key=lambda x:x[2]/x[1])
        swaps=int(r["switches"])
        result.append(dict(key=k,variant=v,fifo_variant=base_variant,n=r["n"],
            l2_KiB=r["l2"],mem_ns=r["latency"],trigger_cycles=r["miss"],tlb=r["tlb"],
            fifo_us=a/1e6,vmt_us=b/1e6,speedup=round(speed,7),
            throughput_pct=round(100*(speed-1),4),time_saved_pct=round(100*(1-1/speed),4),
            fifo_mean_us=base["mean_us"],vmt_mean_us=r["mean_us"],
            mean_time_saved_pct=round(100*(1-float(r["mean_us"])/float(base["mean_us"])),4),
            first_fifo_us=min(t[1] for t in stays),first_vmt_us=min(t[2] for t in stays),
            earlier=sum(t[2]<t[1] for t in stays),latest_relative_job=worst[0],
            max_exit_time_ratio=round(worst[2]/worst[1],5),
            fifo_ipc=round(float(base["ipc"]),6),vmt_ipc=round(float(r["ipc"]),6),
            fifo_l1_miss=base["dcMiss"],vmt_l1_miss=r["dcMiss"],
            fifo_l2_miss=base["l2Miss"],vmt_l2_miss=r["l2Miss"],
            fifo_mem_read=base["bytesRead"],vmt_mem_read=r["bytesRead"],
            fifo_mem_write=base["bytesWritten"],vmt_mem_write=r["bytesWritten"],
            fifo_walks=base["walks"],vmt_walks=r["walks"],switches=swaps,
            rms_packets=r["packets"],rms_slot_cycles=r["slotCycles"],
            rms_cycles_per_swap=round(int(r["slotCycles"])/swaps,4) if swaps else "",
            rms_slot_pct=round(50*int(r["slotCycles"])/int(r["cycles"]),4),
            squashed_entries_per_swap=round(int(r["squashedROB"])/swaps,4) if swaps else ""))
    return result

def main():
    p=argparse.ArgumentParser()
    p.add_argument("csv",type=Path,nargs="*")
    p.add_argument("--out",type=Path,help="save all matched pairs")
    p.add_argument("--audit",action="store_true",help="check the complete release")
    p.add_argument("--all",action="store_true",help="also print sensitivity variants")
    a=p.parse_args()
    rows=load(a.csv or [DATA/(x+".csv") for x in COUNTS],a.audit)
    if a.audit:
        audit_all(rows)
    pairs=compare(rows,a.audit)
    if a.out and pairs:
        with a.out.open("w",newline="") as f:
            out=csv.DictWriter(f,fieldnames=list(pairs[0]))
            out.writeheader()
            out.writerows(pairs)
    print("Case      Setup            FIFO µs     VMT µs   Speed  Throughput  Time saved   Swaps")
    for x in pairs:
        if a.all or a.csv or (x["variant"] in ("spread","spreadL2") and int(x["n"])>2):
            print(f'{x["key"]:9s} {x["variant"]:15s} {x["fifo_us"]:9.3f} {x["vmt_us"]:10.3f}'
                  f' {x["speedup"]:6.3f}x {x["throughput_pct"]:+9.2f}% {x["time_saved_pct"]:+10.2f}% {x["switches"]:7d}')

if __name__=="__main__":
    main()
