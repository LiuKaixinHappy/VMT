#!/usr/bin/env bash
# GNU AArch64 binutils. .saved is deliberately outside the load segment.
set -euo pipefail
cd "$(dirname "$0")"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
prefix="${CROSS_COMPILE-aarch64-linux-gnu-}"
build_slice() {
    name="$1"
    shift
    "${prefix}as" "$@" slice.S -o "$tmp/slice.o"
    "${prefix}ld" --build-id=none -z max-page-size=65536 -T slice.ld "$tmp/slice.o" -o "$name.elf"
}
build_slice count
cp count.elf pc.elf
build_slice chase --defsym CHASE=1
build_slice saved --defsym RECOVER=1
