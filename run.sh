#!/usr/bin/env bash
# Bash 3.2+ on macOS, Linux or WSL. All workloads execute inside the simulator.
set -euo pipefail
usage() {
    cat <<'USAGE'
Usage: ./run.sh WORKLOAD_DIR [4|8|4,8|4 8] [--roi]
       ./run.sh DIR --sandbox        # solo, RR, transfer ablation and modeled P99/SLO
       ./run.sh workloads            # bundled suite, both batch sizes
       ./run.sh /path/to/my-elfs 4   # SMT2 reference + FIFO4 + VMT4
       ./run.sh workloads 4 8        # both matched comparisons
       ./run.sh tests/roi 4 8 --roi  # 0xff410110 to 0xff400110, no exit required
       ./run.sh DIR 4 8 --ksim --insts N   # retire N instructions per process after START
       ./run.sh DIR 4 8 --ksim --start-at-entry --insts N  # unmarked, include first instruction
       ./run.sh DIR 4 8 --ksim --end-pc PC [--end-hits K]  # inclusive, default K=1
       ./run.sh tests/ksim 4 8 --ksim      # per-ELF ksim.json
--ksim runs startup code until 0xff410110 commits. Use a known boundary or ksim.json.
Only select --start-at-entry when the first ordinary instruction is measured work.
Inspect a file or folder with python3 scripts/inspect_ksim.py PATH.
--roi=reset-dump reverses the two markers. Default without --roi: Linux exit(0).
4 and 8 count logical processes on one two-slot ARM O3 core.
Input: batches.json or a directory of static Linux AArch64 ELF programs.
Outputs: summary.csv, pairs.csv, runs.csv, processes.csv, report.html and raw/.
VMT_OUTPUT_DIR sets the results parent. VMT_WORKERS defaults to 2.
USAGE
}
fail() { printf 'run.sh: %s\n' "$*" >&2; exit 2; }
if [[ $# -eq 0 || "$1" == -h || "$1" == --help ]]; then usage; exit 0; fi
roi="${VMT_ROI:-0}"
positional=()
ksim=0
sandbox=0
suite=""
slice_args=()
while [[ $# -gt 0 ]]; do
    arg="$1"
    shift
    case "$arg" in
        --roi|--roi=dump-reset) roi=1 ;;
        --roi=reset-dump) roi=reset-dump ;;
        --roi=*) fail "Expected --roi or --roi=reset-dump" ;;
        --sandbox) sandbox=1 ;;
        --reproduce|--order) suite="$arg" ;;
        --ksim) ksim=1 ;;
        --start-at-entry) slice_args+=("$arg") ;;
        --insts|--end-pc|--end-hits)
            [[ $# -gt 0 ]] || fail "Missing value for $arg"
            slice_args+=("$arg" "$1")
            shift ;;
        --insts=*|--end-pc=*|--end-hits=*) slice_args+=("$arg") ;;
        --*) fail "Unknown option $arg. See ./run.sh --help." ;;
        *) positional+=("$arg") ;;
    esac
done
if [[ "$ksim" == 1 ]]; then
    [[ "$roi" != reset-dump ]] || fail "--ksim uses dump as START"
    roi=1
elif [[ ${#slice_args[@]} -gt 0 ]]; then
    fail "Use --ksim with --insts, --end-pc or --start-at-entry"
fi
case "$roi" in
    0) start=0 ;;
    1|dump-reset) start=0xff410110 ;;
    reset-dump) start=0xff400110 ;;
    *) fail "VMT_ROI must be 0, 1, dump-reset or reset-dump" ;;
esac
[[ ${#positional[@]} -gt 0 ]] || fail "Specify a workload directory"
set -- "${positional[@]}"
[[ -d "$1" ]] || fail "workload directory not found: $1"
root="$(cd "$(dirname "$0")" && pwd -P)"
inputs="$(cd -- "$1" && pwd -P)"
shift
case "$*" in
    ''|'4 8'|'8 4'|'4,8'|'8,4'|both) sizes=4,8 ;;
    4|8) sizes="$1" ;;
    *) fail "expected 4, 8, or 4,8. See ./run.sh --help." ;;
esac
workers="${VMT_WORKERS:-2}"
ticks="${VMT_MAX_TICKS:-50000000000}"
timeout_s="${VMT_TIMEOUT:-3600}"
[[ "$workers" =~ ^[1-9][0-9]?$ ]] || fail "VMT_WORKERS must be 1 to 99"
[[ "$ticks" =~ ^[1-9][0-9]*$ && "$timeout_s" =~ ^[1-9][0-9]*$ ]] || fail "VMT_MAX_TICKS and VMT_TIMEOUT must be positive integers"
outbase="${VMT_OUTPUT_DIR:-$root/results}"
mkdir -p -- "$outbase"
outbase="$(cd -- "$outbase" && pwd -P)"
make_output() {
    out="$(mktemp -d "$outbase/$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")"
    printf 'Results: %s\n' "$out"
}
options=(--sizes "$sizes" --workers "$workers" --max-ticks "$ticks" --timeout "$timeout_s")
if [[ "$sandbox" == 1 ]]; then options+=(--sandbox); fi
extra_mounts=()
if [[ -n "$suite" ]]; then
    [[ "$sandbox" == 1 && "$inputs" == "$root/workloads" && "$sizes" == 4,8 && "$start" == 0 ]] ||
        fail "Use bash sandbox.command $suite with the built-in exit workloads."
    options+=("$suite")
    if [[ "$suite" == --reproduce ]]; then
        extra_mounts=(-v "$root/reference:/project/reference:ro"
                      -v "$root/scripts/check_run.py:/project/scripts/check_run.py:ro")
    fi
fi
if [[ "$start" != 0 ]]; then
    options+=(--roi-start "$start")
fi
if [[ "$ksim" == 1 ]]; then
    options+=(--ksim)
    if [[ ${#slice_args[@]} -gt 0 ]]; then options+=("${slice_args[@]}"); fi
fi
finish() {
    local status=$? page="$out/report.html"
    if [[ -f "$page" ]]; then
        printf '\nReport: %s\n' "$page"
        if [[ "${VMT_OPEN:-0}" == 1 ]]; then
            if [[ "$(uname -s)" == Darwin ]]; then
                open "$page" || true
            elif [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] && command -v xdg-open >/dev/null; then
                xdg-open "$page" >/dev/null 2>&1 || true
            fi
        fi
    fi
    return "$status"
}
if [[ -n "${VMT_GEM5:-}" ]]; then
    [[ -f "$VMT_GEM5" && -x "$VMT_GEM5" ]] || fail 'VMT_GEM5 must point to a patched executable'
    command -v python3 >/dev/null || fail 'native mode needs Python 3.9+'
    make_output
    trap finish EXIT
    python3 -B "$root/runner/run.py" --inputs "$inputs" --output "$out" \
        --gem5 "$VMT_GEM5" "${options[@]}"
    exit 0
fi
source "$root/scripts/docker-runtime.sh"
# Only runtime, configuration, input and this run's output are visible to the job.
make_output
trap finish EXIT
docker run ${target[@]+"${target[@]}"} "${startup[@]}" -v "$root/runner:/project/runner:ro" \
    ${extra_mounts[@]+"${extra_mounts[@]}"} \
    -v "$root/experiment.py:/project/experiment.py:ro" -v "$root/runtime:/project/runtime:ro" \
    -v "$inputs:/project/workloads:ro" -v "$out:/out:rw" -w /project \
    "$image" python3 -B runner/run.py --inputs /project/workloads --output /out \
    "${engine[@]}" "${options[@]}"
