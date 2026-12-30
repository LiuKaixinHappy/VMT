#!/usr/bin/env bash
# Optional host-native rebuild, independent of the precompiled Linux/ARM64 runtime.
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd -P)"
kind="${1:-vmt}"
case "$kind" in vmt|base) ;; *) echo "Usage: ./build.sh [vmt|base]" >&2;exit 2;; esac
context="$(mktemp -d "${TMPDIR:-/tmp}/vmt-build.XXXXXXXX")"
trap 'rm -rf -- "$context"' EXIT
if [[ -n "${GEM5_ARCHIVE:-}" ]]; then
    cp "$GEM5_ARCHIVE" "$context/gem5.tar.gz"
else
    curl -fLSs --proto '=https' --proto-redir '=https' --retry 3 \
        https://codeload.github.com/gem5/gem5/tar.gz/refs/tags/v25.1.0.1 -o "$context/gem5.tar.gz"
fi
cp -R "$root/core" "$context/core"
mkdir -p "$context/scripts"
cp "$root/scripts/prepare-source.sh" "$context/scripts/"
cp "$root/Dockerfile.build" "$context/Dockerfile"
docker build --label "vmt.sandbox=$kind" --label "vmt.roi-capable=$kind" --label "vmt.ksim-capable=$kind" --label "vmt.ksim-launcher=$kind" \
    --build-arg "JOBS=${JOBS:-2}" --build-arg "KIND=$kind" \
    --build-arg "PY_IMAGE=${VMT_BUILD_BASE:-python@sha256:57cd7c3a7a273101a6485ba99423ee568157882804b1124b4dd04266317710de}" \
    -t "arm-o3-$kind:25.1.0.1" "$context"
printf 'Created local image arm-o3-%s:25.1.0.1\n' "$kind"
