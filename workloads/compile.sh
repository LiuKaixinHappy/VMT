#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p bin
if (( $#==0 )); then set -- M C S L; fi
for kind in "$@"; do
  for slot in {0..7}; do
    elf="bin/$kind$slot"
    gcc "-DKIND='$kind'" "-DSLOT=$slot" -O2 -march=armv8-a -ffreestanding -nostdlib \
      -fno-stack-protector -fno-pie -no-pie -static -s -fno-asynchronous-unwind-tables \
      -Wl,--section-start=.bss=0x40000000,-z,max-page-size=4096,--build-id=none \
      -o "$elf" task.c
    readelf -WS "$elf" | grep -Eq '\.bss +NOBITS +0000000040000000'
    "$elf"
  done
done
