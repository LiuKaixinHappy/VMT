#!/usr/bin/env bash
# Optional reproduction of the historical experiments, including ablations.
set -euo pipefail
fail() { printf 'reproduce.command: %s\n' "$*" >&2; exit 2; }
root="$(cd "$(dirname "$0")" && pwd -P)"
inputs="$root/workloads"
outbase="${VMT_OUTPUT_DIR:-$root/results}"
mkdir -p -- "$outbase"
outbase="$(cd -- "$outbase" && pwd -P)"
suite="${1:-demo}"
[[ $# -le 2 ]] || fail 'Usage: ./reproduce.command [SUITE] [CASE_REGEX]'
[[ "$suite" != all || $# == 1 ]] || fail 'Select a single suite when filtering.'
source "$root/scripts/docker-runtime.sh"
extra=()
if [[ -n "${GEM5_BASE:-}" ]]; then
    [[ -x "$GEM5_BASE" && -f "$GEM5_BASE" ]] || fail "missing GEM5_BASE executable"
    extra+=(-v "$(cd "$(dirname "$GEM5_BASE")" && pwd -P)/$(basename "$GEM5_BASE"):/baseline/base.opt:ro" -e GEM5_BASE=/baseline/base.opt)
elif [[ "$suite" == full || "$suite" == checks || "$suite" == all ]] && \
        docker image inspect arm-o3-base:25.1.0.1 >/dev/null 2>&1; then
    temp="$(mktemp -d "${TMPDIR:-/tmp}/vmt-stock.XXXXXX")"
    id="$(docker create arm-o3-base:25.1.0.1)"
    trap 'docker rm "$id" >/dev/null; rm -rf -- "$temp"' EXIT
    docker cp "$id:/usr/local/bin/gem5.opt" "$temp/base.opt"
    extra+=(-v "$temp:/baseline:ro" -e GEM5_BASE=/baseline/base.opt)
fi
out="$(mktemp -d "$outbase/replay-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")"
printf 'Results: %s\n' "$out"
docker run ${target[@]+"${target[@]}"} "${startup[@]}" ${extra[@]+"${extra[@]}"} \
    -v "$root/runner:/project/runner:ro" -v "$root/runtime:/project/runtime:ro" \
    -v "$root/scripts:/project/scripts:ro" -v "$root/campaign.py:/project/campaign.py:ro" \
    -v "$root/experiment.py:/project/experiment.py:ro" -v "$inputs:/project/workloads:ro" \
    -v "$out:/out:rw" -w /project -e "VMT_L2_KIB=${VMT_L2_KIB:-256}" \
    "$image" python3 -B runner/replay.py "${engine[@]}" --suite "$suite" \
        --selection="${2:-}" --workers "${VMT_WORKERS:-2}"
