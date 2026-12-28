#!/usr/bin/env bash
# Regenerate the two small ELF fixtures with an AArch64 Linux GNU compiler.
set -euo pipefail
cd "$(dirname "$0")"
compiler="${CC:-aarch64-linux-gnu-gcc}"
flags=(-static -nostdlib -no-pie -Wl,--build-id=none,-e,_start)
"$compiler" "${flags[@]}" slice.S -o compute.elf
"$compiler" "${flags[@]}" -DCHASE slice.S -o chase.elf
