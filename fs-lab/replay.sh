#!/usr/bin/env bash
# Run from the extracted evidence package on ARM64.
set -euo pipefail
cd "$(dirname "$0")"
if [ -d fs-lab ]; then cfg=fs-lab; else cfg=.; fi
lab="${LAB:-$PWD/lab}"
out="${OUT:-rerun_$(date +%Y%m%d_%H%M%S)}"
image="${LAB_IMAGE:-vmt-runtime:python3.12.13-arm64-57cd7c3a7a27}"
if ! docker image inspect "$image" >/dev/null 2>&1; then
    if [ -n "${LAB_IMAGE:-}" ]; then docker pull "$image"
    else
        image=python@sha256:57cd7c3a7a273101a6485ba99423ee568157882804b1124b4dd04266317710de
        docker pull --platform linux/arm64 "$image"
    fi
fi
chmod +x "$lab/gem5.opt"
python3 -B "$cfg/suite.py" "$lab" --image "$image" --out "$out" --jobs "${JOBS:-4}" --workers 16 --scale 1
python3 -B "$cfg/suite.py" "$lab" --image "$image" --out "${out}_long" --jobs "${JOBS:-4}" --workers 16 --mode cpu --scale 3
python3 -B "$cfg/report.py" "$lab/$out" "$lab/$out/report.html" --extra "$lab/${out}_long"
for pair in "results/$out" "longcpu/${out}_long"; do
if [[ -f "$lab/${pair%/*}/results.json" ]]; then
python3 - "$lab/${pair%/*}/results.json" "$lab/${pair#*/}/results.json" <<'PY'
import json,sys
a,b=[json.load(open(p)) for p in sys.argv[1:]]
assert [(x['variant'],x['name']) for x in a]==[(x['variant'],x['name']) for x in b]
delta=[(x['variant'],x['name'],x['cycles'],y['cycles'],x['osSwitches'],y['osSwitches']) for x,y in zip(a,b) if (x['cycles'],x['osSwitches'])!=(y['cycles'],y['osSwitches'])]
print("Compared cycles and switches, differing rows:",len(delta))
for row in delta: print(*row)
PY
fi
done
