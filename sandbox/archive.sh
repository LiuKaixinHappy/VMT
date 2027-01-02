#!/usr/bin/env bash
# Preserve test results without copying ELF pages, registers or trace bodies.
set -euo pipefail
src="${1:?simulation output}"
dest="${2:?report directory}"
mkdir -p "$dest"
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
./run-fs.sh --verify "$src"
export COPYFILE_DISABLE=1
(cd "$src"; tar -cf - experiment.json S001/*/{config.json,run.log,system.terminal,stats.txt,times.jsonl,input.sha256}) | tar -C "$t" -xf -
python3 - "$t" <<'PY'
import sys,json
from pathlib import Path
p=Path(sys.argv[1])/'experiment.json'
d=json.loads(p.read_text())
for j in d['cases']['S001']['jobs']:
    j['ksim'].pop('regs',None)
d['registers_omitted']=True
p.write_text(json.dumps(d,indent=2)+'\n')
PY
./run-fs.sh --verify "$t"
cmp "$src/results.csv" "$t/results.csv"
cmp "$src/processes.csv" "$t/processes.csv"
cp "$t"/{report.html,experiment.json,processes.csv,results.csv} "$dest"
tar -czf "$dest/raw.tar.gz" -C "$t" experiment.json S001
