#!/usr/bin/env bash
# Double-click on macOS, or use ./sandbox.command DIR [4|8] [--roi|--ksim].
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd -P)"
if [[ "${1:-}" == --help || "${1:-}" == -h ]]; then
    cat <<'USAGE'
Usage: bash sandbox.command [WORKLOAD_DIR [4|8|4,8]] [--roi|--ksim]
  bash sandbox.command                 # inputs/ or the full reproduction
  bash sandbox.command --reproduce     # both reference suites and validation
  bash sandbox.command workloads       # eight standard workloads only
  bash sandbox.command --order         # four queue orders only
  bash sandbox.command tests/ksim 4    # ksim.json is detected automatically
Put static Linux AArch64 executables in inputs/. Optional workload-local
files: batches.json, ksim.json and sandbox.json. See README.md.
The offline HTML opens on desktop. Set VMT_OPEN=0 to print the path only.

USAGE
    exec bash "$root/run.sh" --help
fi
if [[ "${1:-}" == --reproduce || "${1:-}" == --order ]]; then
    [[ $# -eq 1 ]] || { echo "Use $1 alone. See --help." >&2; exit 2; }
    set -- "$root/workloads" "$1"
elif [[ $# -eq 0 || "$1" == --* ]]; then
    input="$root/inputs"
    if [[ ! -d "$input" || -z "$(find "$input" -type f ! -name '.*' ! -name 'README.txt' -print -quit)" ]]; then
        input="$root/workloads"
        if [[ $# -eq 0 ]]; then set -- --reproduce; fi
        echo "No custom input. Using the bundled workloads."
    fi
    set -- "$input" "$@"
fi
export VMT_OPEN="${VMT_OPEN:-1}"
exec bash "$root/run.sh" --sandbox "$@"
