#!/usr/bin/env bash
# Run inside the Linux ARM64 container. /lab holds artifacts, /cfg holds this directory.
set -euo pipefail
variant="${1:?variant}"
mode="${2:-all}"
workers="${3:-16}"
scale="${4:-1}"
out="${5:-/lab/results/$variant}"
sim="${SIM:-/lab/gem5.opt}"
kernel="${KERNEL:-/lab/linux-6.12/vmlinux}"
initrd="${INITRD:-/lab/init.cpio}"
mkdir -p "$out"
if [[ -e "$out/run.log" ]]; then
  echo "Output already exists: $out" >&2
  exit 2
fi
if [[ "${VMT_FS_DIALOGUE:-0}" == 1 ]]; then
  sha256sum "$initrd" | cut -d' ' -f1 > "$out/input.sha256"
fi
read -r pc offset < <(python3 -B -c 'import sys;sys.path.insert(0,"/cfg/kcc");import kernel_pc;r=kernel_pc.kernel_pc(sys.argv[1]);print(hex(r["kccSwitchPc"]),r["kccFirstSaveOffset"])' "$kernel")
if [[ -n "${VMT_TLB_INDEX:-}" ]]; then
    export VMT_SAVE_PC=$((pc+offset))
fi
exec "$sim" -d "$out" /cfg/boot.py --kernel "$kernel" --initrd "$initrd" \
    --bootloader /lab/boot.arm64 --variant "$variant" --switch-pc "$pc" \
    --save-offset "$offset" --require-registration --mode "$mode" \
    --workers "$workers" --scale "$scale" > "$out/run.log" 2>&1
