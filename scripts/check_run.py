#!/usr/bin/env python3
"""Read back raw statistics, scalar checks, per-process exits, summary and speedups."""
from __future__ import annotations
import argparse
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT / "runner"))
from validate import audit, matched
from workloads import require


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def check(out, reference=False):
    observed = json.loads((out/"results.json").read_text())
    meta, results = observed["settings"], observed["results"]
    sizes = meta["sizes"]
    require(not rows(out/"errors.csv"), "failed runs are present")
    summary = rows(out/"summary.csv")
    data = rows(out/"pairs.csv")
    runs, jobs = rows(out/"runs.csv"), rows(out/"processes.csv")
    require(len(summary)==len(results)>0 and len(data)==len(results)*len(sizes), "table sizes")
    require(len(runs)==len(results)*(1+2*len(sizes)), "simulation count")
    require(len(jobs)==len(results)*(2+2*sum(sizes)), "process count")
    found = {}
    for result, item in zip(results,summary):
        name = result["workload"]
        require(item["workload"] == name and item["status"] == "OK", name)
        folder = out / result["raw"]
        require(folder.resolve().is_relative_to(out.resolve()), "invalid raw path")
        tasks = json.loads((folder/"workload.json").read_text())["jobs"]
        for tag, run in result["runs"].items():
            dest = folder/tag
            require(dest.resolve().is_relative_to(folder.resolve()), "invalid tag")
            batch = json.loads((dest/"batch.json").read_text())
            require(batch == tasks[:run["n"]], (name,tag,"batch order"))
            require(run == audit(dest,batch,run["mode"]), (name,tag,"raw data mismatch"))
            subset = [p for p in jobs if (p["tag"],p["workload"])==(tag,name)]
            require(len(subset)==run["n"],(name,tag,"bad job count"))
            for saved, raw in zip(subset,run["processes"]):
                for field,value in raw.items():
                    require(saved[field]==("" if value is None else str(value)),(name,tag,field))
            actual = [p for p in runs if (p["tag"],p["workload"])==(tag,name)]
            require(len(actual)==1,(name,tag,"missing run"))
            for field in ("cycles","ticks","insts","switches"):
                require(int(actual[0][field])==run[field],(name,tag,field))
            found[name+str(run["n"]),run["mode"]] = run
        require(int(item["smt2_cycles"])==result["runs"]["smt2"]["cycles"], (name,"SMT2"))
        for n in sizes:
            a,b = (result["runs"][mode+str(n)] for mode in ("fifo","vmt"))
            matched(a,b)
            p = [r for r in data if r["workload"]==name and int(r["n"])==n]
            require(len(p)==1 and p[0]["status"]=="OK", (name,n,"pair missing"))
            f,v = a["cycles"],b["cycles"]
            expected = dict(fifo_cycles=f, vmt_cycles=v, speedup=round(f/v,9),
                            throughput_gain_pct=round((f-v)*100/v,6),
                            time_saved_pct=round((f-v)*100/f,6),switches=b["switches"])
            for k,val in expected.items():
                require(abs(float(p[0][k])-val)<1e-7 and abs(float(item[f"{k}_{n}"])-val)<1e-7,
                        (name,n,k,val))
            require(int(p[0]["saved_cycles"])==f-v,(name,n,"saved cycles"))
    if reference:
        require({r['workload'] for r in results}==
                {'mem','large','cpu','sym','mix','bigmix','lookup','biglookup'}, "use bundled workloads")
        count=0
        for known in rows(ROOT/"reference/spreadL2.csv"):
            if int(known['n']) not in [2,*sizes]:
                continue
            run=found[known["key"],known["mode"]]
            for field in ("cycles","ticks","insts","switches"):
                require(run[field]==int(known[field]),(known["key"],known["mode"],field))
            count+=1
        print(f"{count} historical rows match cycles, ticks, committed instructions and swaps.")
    print(f"OK: {len(runs)} simulations, {len(jobs)} processes, {len(data)} matched comparisons.")


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    p.add_argument("--reference",action="store_true",help="also compare the bundled synthetic suite with the original experiments")
    opt=p.parse_args()
    check(opt.directory,opt.reference)
