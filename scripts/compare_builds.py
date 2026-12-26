#!/usr/bin/env python3
"""Compare separate gem5 runs field by field, excluding only host wall time.

Pass one canonical result directory, followed by one or more independent
rerun directories. For every matching run, recheck both sets of raw counters.
"""
import argparse
import csv
import json
from pathlib import Path
import sys
from compare import DATA, COUNTS, require
from processes import counters
sys.path.insert(0,str(DATA.parent))
import campaign as c

def check(ref,paths,output,independent,complete=False):
    specs={c.name(r):r for s in COUNTS for r in c.plan(s)}
    records=[]
    hashes={}
    for other in paths:
        require(other.resolve()!=ref.resolve(),"provide an independent rerun")
        for marker in sorted(other.glob("*/done.json")):
            tag=marker.parent.name
            if tag not in specs or not (ref/tag/"done.json").exists(): continue
            row=specs[tag]
            a,b=[c.run_one(d,row,False,True,None) for d in (ref,other)]
            sa,sb=[json.loads((d/tag/"spec.json").read_text()) for d in (ref,other)]
            for d,meta in ((ref,sa),(other,sb)):
                binary=Path(meta["command"][0])
                require(binary.parent==Path("/lab/binaries"),("binary path",binary))
                exe=d.parent.parent/"binaries"/binary.name
                if exe not in hashes:
                    hashes[exe]=c.file_sha(exe)
                require(hashes[exe]==meta["binary"],("hash",tag,exe))
                require(json.loads((d/tag/"done.json").read_text())==a,("record drift",tag,d))
            require(a==b,(tag,[(k,a[k],b[k]) for k in a if a[k]!=b[k]]))
            if row["mode"] in ("fifo","vmt"):
                require(counters(ref/tag,a["n"])==counters(other/tag,b["n"]),
                        ("per-process counter drift",tag))
            if independent and row["mode"]!="stock":
                require(sa["binary"]!=sb["binary"],("identical executable",tag))
            records.append(dict(run=tag,rerun=other.name,ticks=a["ticks"],cycles=a["cycles"],
                                jobs=a["n"],fields=len(a),canonical_sha256=sa["binary"],
                                rerun_sha256=sb["binary"],different_executable=int(sa["binary"]!=sb["binary"])))
    require(records,"no overlapping results found")
    if complete:
        require(len(records)==len(specs) and {r["run"] for r in records}==set(specs),
                "expected one independent rerun for each simulation")
    if output:
        with output.open("w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=list(records[0]))
            w.writeheader()
            w.writerows(records)
    print(len(records),"raw comparisons passed,",sum(r["different_executable"] for r in records),
          "with different binaries.")
    return records

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("canonical",type=Path)
    p.add_argument("rerun",type=Path,nargs="+")
    p.add_argument("--out",type=Path)
    p.add_argument("--different",action="store_true",help="require different VMT executable hashes")
    p.add_argument("--complete",action="store_true",help="require one rerun per published experiment")
    a=p.parse_args()
    check(a.canonical,a.rerun,a.out,a.different,a.complete)
