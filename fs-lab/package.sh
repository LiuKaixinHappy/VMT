#!/usr/bin/env bash
# Produce a local, self-contained archive from a finished LAB/results.
set -euo pipefail
cfg="$(cd "$(dirname "$0")" && pwd -P)"
lab="$(cd "${1:?LAB}" && pwd -P)"
dest="${2:?new archive path}"
[[ "$dest" == /* ]] || dest="$PWD/$dest"
[[ ! -e "$dest" ]] || { echo "Use a new output zip" >&2; exit 1; }
tmp="$(mktemp -d "$lab/kit.XXXXXXXX")"
trap 'rm -rf "$tmp"' EXIT
kit="$tmp/VMT-FS-ARM64"
mkdir -p "$kit/lab/linux-6.12" "$kit/lab/results"
export COPYFILE_DISABLE=1
python3 -B "$cfg/suite.py" "$lab" --verify-only
python3 -B "$cfg/suite.py" "$lab" --verify-only --out longcpu --mode cpu --scale 3
python3 -B "$cfg/report.py" "$lab/results" "$kit/report.html" --extra "$lab/longcpu"
(cd "$cfg/.."; git ls-files -z fs-lab core/base-source.sha256 core/gem5-v25.1.0.1-base.patch scripts/prepare-source.sh | tar --null -T - -cf -) | (cd "$kit"; tar -xf -)
cp "$cfg/replay.sh" "$kit/"
cp "$lab"/{gem5.opt,init.cpio,boot.arm64} "$kit/lab/"
cp "$lab/linux-6.12"/{vmlinux,.config} "$kit/lab/linux-6.12/"
for sub in results longcpu; do
    mkdir -p "$kit/lab/$sub"
    cp "$lab/$sub"/{results.csv,results.json,experiment.json} "$kit/lab/$sub/"
    for v in B0 V2 V4 V8 V16 K2 K4 K8 K16; do
        mkdir "$kit/lab/$sub/$v"
        cp "$lab/$sub/$v"/{run.log,system.terminal,times.jsonl,stats.txt,config.json,system.dtb} "$kit/lab/$sub/$v/"
    done
done
cd "$kit"
python3 -B fs-lab/report.py lab/results checked.html --extra lab/longcpu
cmp checked.html report.html
rm checked.html
python3 - <<'PY'
from pathlib import Path
from hashlib import sha256
files=sorted(p for p in Path('.').rglob('*') if p.is_file())
with open('SHA256SUMS','w') as f:
    for p in files:
        print(sha256(p.read_bytes()).hexdigest(),str(p),sep='  ',file=f)
PY
cd "$tmp"
zip -q -r "$dest" VMT-FS-ARM64
unzip -tq "$dest"
