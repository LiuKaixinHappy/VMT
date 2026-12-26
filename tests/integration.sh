#!/usr/bin/env bash
# Run the real simulator, then recompute the summaries from the raw statistics.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd -P)"
cd "$root"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/vmt-test.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
mkdir -p "$scratch/ELF 测试" "$scratch/ELF 测试/more"
cp workloads/bin/C0 "$scratch/ELF 测试/more/compute"
cp workloads/bin/M1 "$scratch/ELF 测试/probe.elf"
export VMT_OUTPUT_DIR="$scratch/out"
if ./run.sh "$scratch/ELF 测试" 3 >/dev/null 2>&1; then
    echo "Invalid batch size was not rejected." >&2
    exit 1
fi
./run.sh "$scratch/ELF 测试" 4 8
python3 -B scripts/check_run.py "$scratch"/out/*
python3 -B - "$scratch"/out/* <<'PY'
import csv
import json
import sys
from pathlib import Path
out = Path(sys.argv[1])
with (out/"summary.csv").open(encoding="utf-8-sig") as stream:
    records = list(csv.DictReader(stream))
assert [r["workload"] for r in records] == ["more/compute", "probe.elf"]
assert all(r["status"] == "OK" and r["speedup_4"] and r["speedup_8"] for r in records)
assert len(list((out/"raw").glob("*/*/stats.txt"))) == 10
assert json.loads((out/"settings.json").read_text())["sizes"] == [4, 8]
PY
VMT_OUTPUT_DIR="$scratch/io" ./run.sh tests/io 4,8
python3 -B scripts/check_run.py "$scratch"/io/*
if VMT_OUTPUT_DIR="$scratch/limit" VMT_MAX_TICKS=1 ./run.sh "$scratch/ELF 测试/more" 4 \
        >"$scratch/limit.log" 2>&1; then
    echo "A truncated run unexpectedly passed." >&2
    exit 1
fi
python3 -B - "$scratch"/limit/* <<'PY'
import csv
import sys
from pathlib import Path
out = Path(sys.argv[1])
with (out/"summary.csv").open(encoding="utf-8-sig") as stream:
    row, = csv.DictReader(stream)
assert row["status"] == "ERROR" and not row["speedup_4"] and not row["throughput_gain_pct_4"]
assert "未通过" in (out/"report.html").read_text()
PY
echo "Integration checks passed."
