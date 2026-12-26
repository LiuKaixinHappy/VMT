#!/usr/bin/env python3
"""Create a self-contained, offline experiment viewer from one or more suites."""
import argparse
import json
from pathlib import Path
from compare import DATA, COUNTS, load, compare

def build(sources,output):
    rows=load(sources)
    metrics=compare(rows)
    items=[]
    for pair in metrics:
        k=pair["key"]
        a=rows[k,pair["fifo_variant"],"fifo"]
        b=rows[k,pair["variant"],"vmt"]
        pair.update(jobs=a["jobs"].split(","),a=list(map(float,a["exit_us"].split(","))),
                    b=list(map(float,b["exit_us"].split(","))),rms=b["rms"],asid=b["asid"],
                    extra=b["switch"],checks=b.get("handoffWords",""),nominal=b["nominalCycles"],
                    additional=b.get("additionalRestores",""), legacy=b.get("legacyDifferent",""))
        items.append(pair)
    if not items:
        raise SystemExit("Select at least one complete FIFO + VMT pair.")
    template=Path(__file__).with_name("results-template.html").read_text()
    payload=json.dumps(items,ensure_ascii=False,separators=(",",":")).replace("<",r"\u003c")
    assert template.count("%%PAIR_DATA%%")==1
    output.write_text(template.replace("%%PAIR_DATA%%",payload))
    print(f"{output}: {len(items)} matched comparisons")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("csv",nargs="*",type=Path)
    p.add_argument("--out",type=Path,default=DATA.parent/"RESULTS.html")
    a=p.parse_args()
    build(a.csv or [DATA/(s+".csv") for s in COUNTS],a.out)
