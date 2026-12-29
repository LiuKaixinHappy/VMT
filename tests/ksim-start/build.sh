#!/usr/bin/env bash
# The linker warning about .saved outside segments is intentional.
set -euo pipefail
cd "$(dirname "$0")"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
prefix="${CROSS_COMPILE-aarch64-linux-gnu-}"
build_variant() {
    local name="$1"
    shift
    "${prefix}as" "$@" start.S -o "$tmp/start.o"
    "${prefix}ld" --build-id=none -z max-page-size=65536 -T ../ksim/slice.ld "$tmp/start.o" -o "$name.elf"
}
build_variant launcher --defsym LAUNCHER=1
build_variant unmarked
build_variant direct --defsym DIRECT=1
