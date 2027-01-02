#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
docker run --rm --network none -v "$PWD/fs-lab:/cfg" -w /cfg vmt-arm:25 gcc -static -no-pie -DTOOL_DIALOGUE -O2 -fno-stack-protector -Wl,-Ttext-segment=0x5000000000 -o runtime/tool-init -s slices/init.c
(cd fs-lab/runtime; shasum -a 256 boot.arm64 gem5.opt.gz vmlinux.gz slice-init tool-init >SHA256SUMS)
