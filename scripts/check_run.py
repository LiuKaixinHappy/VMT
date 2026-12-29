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
from validate import ROI_WORDS, audit, matched
from workloads import require, resolve


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def check(out, reference=False):
    observed = json.loads((out/"results.json").read_text())
    meta, results = observed["settings"], observed["results"]
    sizes = meta["sizes"]
    roi_start = meta.get("roi_start", 0)
    ksim = meta.get("ksim", False)
    if ksim:
        require(roi_start == 0xff410110 and meta["roi_end"] is None and
                meta["measurement"] == "ksim_barrier_to_last_boundary" and not reference,
                "unexpected ksim settings")
    elif roi_start:
        require(roi_start in ROI_WORDS and meta["roi_end"] == ROI_WORDS[roi_start] and
                meta.get("measurement") == "roi_barrier_to_last_end", "unexpected ROI settings")
        require(not reference, "The historical reference only covers Linux exit workloads")
    require(json.loads((out/"settings.json").read_text()) == meta, "inconsistent run settings")
    require(sizes in ([4], [8], [4,8]) and meta["slots"] == meta["clock_ghz"] == 2, "wrong settings")
    require(len(set(r["workload"] for r in results)) == len(results), "duplicate workload")
    require(len(set(r["raw"] for r in results)) == len(results), "duplicate result directory")
    expected_tags = {"smt2":("smt",2)}
    expected_tags.update({mode+str(n):(mode,n) for n in sizes for mode in ("fifo","vmt")})
    release_inputs = resolve(ROOT/"workloads", max(sizes)) if reference else None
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
        require(not result["errors"] and set(result["runs"]) == set(expected_tags), (name,"run set"))
        folder = out / result["raw"]
        require(folder.resolve().is_relative_to(out.resolve()), "invalid raw path")
        plan = json.loads((folder/"workload.json").read_text())
        tasks = plan["jobs"]
        require(all(("ksim" in p) == ksim for p in tasks), (name,"inconsistent ksim state"))
        require(plan["workload"]==name and len(tasks)==max(sizes), (name,"workload manifest"))
        require(json.loads((folder/"result.json").read_text())==result, (name,"workload result"))
        if reference:
            require(name in release_inputs, (name,"unknown release workload"))
            for a,b in zip(tasks,release_inputs[name]):
                for key in ("label","sha256","args","expected_stdout","expected_insts"):
                    require(a[key]==b[key], (name,"unexpected reference input",key))
        for tag, run in result["runs"].items():
            dest = folder/tag
            require(dest.resolve().is_relative_to(folder.resolve())
                    and (run["mode"],run["n"])==expected_tags[tag], "invalid tag")
            batch = json.loads((dest/"batch.json").read_text())
            require(batch == tasks[:run["n"]], (name,tag,"batch order"))
            require(run == audit(dest,batch,run["mode"],roi_start), (name,tag,"raw data mismatch"))
            if roi_start:
                require(run["final_tick"] <= meta["max_ticks"], (name,tag,"tick budget exceeded"))
            require(json.loads((dest/"observed.json").read_text())==run, (name,tag,"observation"))
            subset = [p for p in jobs if (p["tag"],p["workload"])==(tag,name)]
            require(len(subset)==run["n"],(name,tag,"bad job count"))
            for saved, raw in zip(subset,run["processes"]):
                for field,value in raw.items():
                    require(saved[field]==("" if value is None else str(value)),(name,tag,field))
            actual = [p for p in runs if (p["tag"],p["workload"])==(tag,name)]
            require(len(actual)==1,(name,tag,"missing run"))
            for field, value in run.items():
                if field != "processes":
                    require(actual[0][field] == ("" if value is None else str(value)), (name,tag,field))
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
            if roi_start:
                require(int(p[0]["roi_insts"]) == int(item[f"roi_insts_{n}"]) == a["insts"] == b["insts"],
                        (name,n,"unequal ROI totals"))
    if reference:
        require({r['workload'] for r in results}==set(release_inputs), "use bundled workloads")
        seen=set()
        historical = rows(ROOT/"reference/spreadL2.csv")
        supplement = rows(ROOT/"reference/smt2-extra.csv")
        require(len(historical) == 37 and len(supplement) == 3, "incomplete reference tables")
        for known in historical + supplement:
            if int(known['n']) not in [2,*sizes]:
                continue
            tag=(known["key"],known["mode"])
            require(tag not in seen, ("duplicate historical record",tag))
            run=found[tag]
            require([Path(p["program"]).name for p in run["processes"]]==known["jobs"].split(","),
                    (tag,"historical process sequence"))
            for field in ("cycles","ticks","insts","switches"):
                require(run[field]==int(known[field]),(known["key"],known["mode"],field))
            seen.add(tag)
        count=len(seen)
        require(count == len(found) == 8 + len(sizes)*16, "incomplete reference coverage")
        print(f"{count - len(supplement)} historical rows and {len(supplement)} additional SMT2 rows "
              "match cycles, ticks, committed instructions and swaps.")
    print(f"OK: {len(runs)} simulations, {len(jobs)} processes, {len(data)} matched comparisons.")


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    p.add_argument("--reference",action="store_true",help="also compare the bundled synthetic suite with the original experiments")
    opt=p.parse_args()
    check(opt.directory,opt.reference)
