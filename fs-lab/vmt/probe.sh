#!/bin/sh
# Run in the same ARM Linux environment as gem5.
set -eu
if [ "$#" -ne 3 ]; then
    echo 'usage: probe.sh PATH_TO_GEM5 PATH_TO_BOOT_ARM64 OUTPUT_DIRECTORY' >&2
    exit 2
fi
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$3"
"${CC:-gcc}" -nostdlib -static -no-pie -Wl,-Ttext=0x80080000 -Wl,--build-id=none \
    -o "$3/probe" "$here/probe.S"
for variant in B0 V2 V4 V8 V16; do
    "$1" --outdir="$3/$variant" "$here/../boot.py" --kernel "$3/probe" \
        --bootloader "$2" --variant "$variant" --mode probe --max-ticks 50000000
    python3 - "$3/$variant/stats.txt" "$variant" <<'PY'
import sys
from pathlib import Path
stats = {}
for line in Path(sys.argv[1]).read_text().splitlines():
    if line.startswith("system.o3.fsVmt."):
        name, value, *_ = line.split()
        stats.setdefault(name.split(".")[-1], int(value))
expected = int(sys.argv[2] != "B0")
for key, value in dict(registrations=2, requests=expected, accepted=expected,
                       responses=expected, retained=expected, switches=0,
                       rejected=0, ageCycles=32*expected).items():
    if stats.get(key) != value:
        raise SystemExit(f"{key}: expected {value}, got {stats.get(key)}")
if expected and stats["responseCycles"] <= stats["ageCycles"]:
    raise SystemExit("expected a response after the trap")
print("VMT_PROBE_PASS", sys.argv[2], stats)
PY
done
