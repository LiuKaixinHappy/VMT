#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
dest=$(cd "${1:?input bundle}" && pwd -P)
docker run --rm --network=none --platform linux/arm64 -v "$root/fs-lab:/cfg:ro" -v "$root/sandbox:/source:ro" -v "$dest:/batch:ro" "${SWE16_IMAGE:-vmt-arm:25}" bash -euc '
mkdir -p /j/{bin,lib,tmp,repo,dev}
cp /batch/tools/{busybox,git,tcc} /j/bin/
cp /batch/tools/*.so* /j/lib/
cp /batch/tools/{test*.py,path.c} /j/repo/
touch /j/dev/null
sed "s/^int main(/int snapshot_main(/" /cfg/slices/init.c >/tmp/native_init.c
gcc -static -no-pie -O2 -fno-stack-protector -I/tmp -I/cfg/slices -o /j/native /source/native.c
python3 - <<PY
import os,shutil,json
os.sched_setaffinity(0,{min(os.sched_getaffinity(0))})
jobs=json.load(open("/batch/batches.json"))["workloads"]["sandbox"]
for i,job in enumerate(jobs):shutil.copyfile("/batch/"+job+".ipc","/j/ipc"+str(i))
os.execvp("timeout",["timeout","60","chroot","/j","/native"])
PY
' | python3 -B -c '
from pathlib import Path
import json,sys
root=Path(sys.argv[1])
lines=sys.stdin.read().splitlines()
jobs=json.loads((root/"batches.json").read_text())["workloads"]["sandbox"]
spec=json.loads((root/"dialogue.json").read_text())
expected=(root/"tools/reference").read_text().splitlines()
if lines[::2]!=expected or len(lines)!=2*len(jobs):raise ValueError(lines)
for i,job in enumerate(jobs):
    tag,slot,calls,payload=lines[2*i+1].split()
    if (tag,int(slot),int(calls),int(payload))!=("TOOL_DONE",i,spec[job]["calls"],spec[job]["payload"]):raise ValueError(job)
print("PASS native",len(jobs),"tools",sum(x["calls"] for x in spec.values()),"recorded exchanges")
' "$dest"
