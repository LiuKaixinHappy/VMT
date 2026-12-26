#!/usr/bin/env python3
"""Export one row per submitted process. Preserve queue order, PID and time."""
import argparse
import csv
from decimal import Decimal
import json
from pathlib import Path
import re
from compare import COUNTS, DATA, load, require

WORK=DATA.parent/"workloads"
JOBS={}
for filename in ("manifest.json","symbols.json"):
    JOBS.update(json.loads((WORK/filename).read_text())["jobs"])
REF=json.loads((WORK/"reference_runs.json").read_text())
pattern=re.compile(r"^system\.cpu\.vmt\.(activeByThread|swapsByThread|wakeByThread)::(\d+)\s+(\d+)",re.M)

def counters(path,n):
    values=pattern.findall((path/"stats.txt").read_text())
    table={(k,int(i)):int(val) for k,i,val in values}
    require(len(table)==len(values)==3*n,("process counters",path))
    return [(table["activeByThread",i],table["swapsByThread",i],table["wakeByThread",i])
            for i in range(n)]

def records(rows,root=None,existing=None):
    result=[]
    for (key,variant,mode),r in rows.items():
        tag="-".join((key,variant,mode))
        n=int(r["n"])
        scheduled=mode in ("fifo","vmt")
        if scheduled and root:
            counts=counters(root/tag,n)
        elif scheduled:
            counts=[tuple(int(existing[tag,i][col]) for col in ("running_slot_cycles","swaps","wakeups"))
                    for i in range(n)]
        else:
            counts=[("","","")]*n
        if scheduled:
            require([sum(x) for x in zip(*counts)]==[int(r[k]) for k in
                    ("runningSlotCycles","switches","wakeups")],("slot or switch totals",tag))
        jobs=r["jobs"].split(",")
        pa=r["pa"].split(",")
        times=r["exit_us"].split(",")
        require(n==len(jobs)==len(times)==len(set(pa))==len(pa),tag)
        for i,(job,addr,us,(cycles,swaps,wakes)) in enumerate(zip(jobs,pa,times,counts)):
            tick=Decimal(us)*1000000
            require(swaps==wakes and tick==int(tick) and 0<tick<=int(r["ticks"]),(tag,i))
            if scheduled:
                require(cycles>0 and swaps>=0,(tag,i,"invalid per-process counters"))
            result.append(dict(run=tag,key=key,variant=variant,mode=mode,tid=i,job=job,
                pid=JOBS[job]["pid"],va="0x40000000",pa=addr,insts=REF[job]["insts"],
                exit_tick=int(tick),exit_us=us,running_slot_cycles=cycles,
                swaps=swaps,wakeups=wakes,stdout=JOBS[job]["expected"]))
    return result

def check(rows,root=None):
    with (DATA/"processes.csv").open(newline="") as f:
        saved=list(csv.DictReader(f))
    existing={(r["run"],int(r["tid"])):r for r in saved}
    output=records(rows,root,existing)
    require(saved==[{k:str(v) for k,v in a.items()} for a in output],"per-process table mismatch")
    print(f"Verified {len(output)} per-process records and their slot totals.")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("csv",type=Path,nargs="*")
    p.add_argument("--root",type=Path,required=True,help="directory with raw gem5 runs")
    p.add_argument("--out",type=Path,default=DATA/"processes.csv")
    args=p.parse_args()
    data=records(load(args.csv or [DATA/(s+".csv") for s in COUNTS]),args.root)
    with args.out.open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)
    print(f"{args.out}: {len(data)} process completions")
