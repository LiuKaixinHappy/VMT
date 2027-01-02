#!/bin/sh
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for cookie in 17 43; do
    "${CROSS_COMPILE-aarch64-linux-gnu-}as" --defsym COOKIE="$cookie" precision.S -o "$tmp/test.o"
    "${CROSS_COMPILE-aarch64-linux-gnu-}ld" --build-id=none -T ../ksim/slice.ld "$tmp/test.o" -o "$cookie.elf"
done
