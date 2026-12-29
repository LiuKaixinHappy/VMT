#!/usr/bin/env bash
# Verifiable reconstruction of the gem5 tree including the host optimization flags.
set -euo pipefail
src="${1:?Usage: prepare-source.sh PATH_TO_GEM5_TAR_GZ EMPTY_DEST [vmt|base]}"
dest="${2:?New source directory required}"
kind="${3:-vmt}"
project="$(cd "$(dirname "$0")/.." && pwd -P)"
case "$kind" in
    vmt) checks=source.sha256 ;;
    base) checks=base-source.sha256 ;;
    *) echo "Expected vmt or base" >&2;exit 1 ;;
esac
if command -v sha256sum >/dev/null;then
    checkhash=(sha256sum -c)
else
    checkhash=(shasum -a 256 -c)
fi
printf '86bf3123e68c953db3d5358017e1649419a2c02944cf8b4c390911c06aa119b9  %s\n' "$src" | "${checkhash[@]}" -
mkdir -p "$dest"
tree="$dest/gem5-25.1.0.1"
[[ ! -e "$tree" ]] || { echo "Please use a fresh destination" >&2;exit 1; }
COPYFILE_DISABLE=1 tar xzf "$src" -C "$dest"
cd "$tree"
patch -s -p1 <"$project/core/gem5-v25.1.0.1-$kind.patch"
"${checkhash[@]}" "$project/core/$checks"
if [[ "$kind" == vmt ]]; then
    python3 - <<'PY'
from pathlib import Path
p = Path("src/SConscript")
src = p.read_text()
if src.count("['-O0', '-g0']") != 1:
    raise ValueError("unexpected optimization flags")
p.write_text(src.replace("['-O0', '-g0']", "['-O2', '-g0']"))
PY
    "${checkhash[@]}" "$project/core/optimized-source.sha256"
    for src in src/cpu/o3/vmt{,_rms}.{cc,hh} src/cpu/o3/vmt_roi.cc src/arch/arm/{se_asid_timing,ksim_restore}.hh; do
        cmp "$project/core/$src" "$src"
    done
fi
