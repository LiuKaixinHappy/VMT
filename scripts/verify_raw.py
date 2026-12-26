#!/usr/bin/env python3
"""Audit the raw gem5 runs without modifying them. Compare every saved CSV field."""
import csv
import json
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from pathlib import Path
from compare import COUNTS, DATA, load, audit_all, compare, require

sys.path.insert(0,str(DATA.parent))
import campaign as c

def negative_checks(root):
    # Deliberately damage disposable copies. The published runs stay read-only.
    r=next(x for x in c.plan("layout") if c.name(x)=="mem4-spread-vmt")
    d=root/c.name(r)
    c.validate(d,r)
    def changed_counter(key):
        def mutate(s):
            pat=r"(?m)^(system\.cpu\."+re.escape(key)+r"\s+)(\d+)"
            result,n=re.subn(pat,lambda m:m[1]+str(int(m[2])+1),s)
            require(n==1,("counter not found",key))
            return result
        return mutate
    def alias(s):
        pa=re.search(r"LAB_MAP tid=0 pid=101 va=0x40000000 pa=(0x[0-9a-f]+)",s)[1]
        return re.sub(r"(LAB_MAP tid=1 pid=102 va=0x40000000 pa=)0x[0-9a-f]+",lambda m:m[1]+pa,s)
    def wrong_issue_width(s):
        a=json.loads(s)
        a["system"]["cpu"]["issueWidth"]=16
        return json.dumps(a)
    checks=[
        ("M1.txt",lambda s:"incorrect output\n","mismatch"),
        ("config.json",wrong_issue_width,"budgets"),
        ("log",alias,"VA mappings"),
        ("stats.txt",changed_counter("vmt.wakeups"),"request matching"),
        ("stats.txt",changed_counter("vmt.maxResident"),"slot limit"),
        ("stats.txt",changed_counter("vmt.runningSlotCycles"),"slot accounting"),
        ("stats.txt",changed_counter("vmtRms.checked"),"register readback"),
        ("stats.txt",changed_counter("vmtRms.handoffWords"),"handoff"),
    ]
    with TemporaryDirectory() as workspace:
        t=Path(workspace)/"test"
        shutil.copytree(d,t)
        for name,fn,reason in checks:
            p=t/name
            original=p.read_text()
            p.write_text(fn(original))
            try:
                c.validate(t,r)
            except ValueError as e:
                require(reason in str(e),("wrong rejection reason",reason,str(e)))
            else:
                raise ValueError("validation incorrectly passed: "+reason)
            finally:
                p.write_text(original)
    print(f"All {len(checks)} deliberately corrupted copies were rejected for the expected reason.")

def verify(root):
    rows=load([DATA/(s+".csv") for s in COUNTS],True)
    from processes import check as process_check
    process_check(rows,root)
    audit_all(rows)
    with (DATA/"comparison.csv").open(newline="") as f:
        stored=list(csv.DictReader(f))
    require(stored==[{k:str(v) for k,v in r.items()} for r in compare(rows,True)],"comparison table mismatch")
    binaries={}
    for suite,count in COUNTS.items():
        targets=list(c.plan(suite))
        require(len(targets)==count,suite)
        for r in targets:
            label=c.name(r)
            d=root/label
            meta=json.loads((d/"spec.json").read_text())
            binary=meta["command"][0]
            require(binary.startswith("/lab/binaries/") and ".." not in binary,("binary path",label))
            if binary not in binaries:
                binaries[binary]=c.file_sha(root.parent.parent/binary[len("/lab/"):])
            require(meta["binary"]==binaries[binary],("binary hash",label))
            result=c.run_one(root,r,False,True,None)
            cached=json.loads((d/"done.json").read_text())
            require(result==cached,("saved result differs from raw data",label))
            archived=rows[r["key"],r["variant"],r["mode"]]
            now={k:str(v) for k,v in result.items()}
            require(now==archived,(label,{k:(archived.get(k),v) for k,v in now.items()
                                             if archived.get(k)!=v}))
        print(f"Verified {suite} against {count} raw directories.")
    for k,h in binaries.items():
        print(h,k)
    negative_checks(root)

def verify_repeats(root):
    from compare_builds import check
    with (DATA/"crossbuild.csv").open(newline="") as stream:
        saved=list(csv.DictReader(stream))
    groups=list(dict.fromkeys(r["rerun"] for r in saved))
    for g in groups:
        require(Path(g).name==g and g not in ("","..","final"),"invalid rerun folder")
    records=check(root,[root.parent/g for g in groups],None,True,True)
    require(saved==[{k:str(v) for k,v in row.items()} for row in records],
            "independent rerun manifest differs from raw data")
    print("Every independent result agrees with both its raw data and crossbuild.csv.")

if __name__=="__main__":
    root=Path(sys.argv[1]).resolve()
    verify(root)
    if "--repeats" in sys.argv[2:]:
        verify_repeats(root)
