#!/usr/bin/env bash
# Reuse the project's pinned Python ARM64 image. Extract tools into tmpfs only.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd -P)"
if [[ $# -eq 0 ]]; then set -- --slots 1 2 4 --synth; fi
for tool in docker curl; do
    command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 1; }
done
docker info >/dev/null
image=sha256:57cd7c3a7a273101a6485ba99423ee568157882804b1124b4dd04266317710de
if ! docker image inspect "$image" >/dev/null 2>&1; then
    image="python@$image"
    docker pull --platform linux/arm64 "$image"
fi
if command -v sha256sum >/dev/null; then
    verify=(sha256sum -c)
else
    verify=(shasum -a 256 -c)
fi
packages="$(mktemp -d "${TMPDIR:-/tmp}/arm64-context.XXXXXXXX")"
trap 'rm -rf "$packages"' EXIT
cache="${XDG_CACHE_HOME:-$HOME/.cache}"
if [[ "$(uname -s)" == Darwin && -z "${XDG_CACHE_HOME:-}" ]]; then cache="$HOME/Library/Caches"; fi
cache="$cache/vmt/arm64-context"
mkdir -p "$cache"
fetch_deb() {
    local path="$1" hash="$2" name="${1##*/}"
    if [[ -f "$cache/$name" ]]; then
        cp "$cache/$name" "$packages/$name"
        if (cd "$packages" && printf '%s  %s\n' "$hash" "$name" | "${verify[@]}" -); then
            return
        fi
        echo "Refreshing $name after checksum mismatch." >&2
    fi
    printf 'Downloading %s\n' "$name"
    curl -fsSL --proto '=https' --retry 2 --connect-timeout 20 --max-time 600 \
        "https://deb.debian.org/debian/pool/main/$path" -o "$packages/$name"
    (cd "$packages" && printf '%s  %s\n' "$hash" "$name" | "${verify[@]}" -)
    # Cache only verified archives. The container sees its own checked copies.
    cp "$packages/$name" "$cache/$name"
}
fetch_deb i/iverilog/iverilog_12.0-2+b2_arm64.deb b138de4f2e5ffc50dd598696124427a5313da503a03f8c761c29326868a974e7
for arg in "$@"; do
    if [[ "$arg" == --synth ]]; then
        fetch_deb y/yosys/yosys_0.52-2_arm64.deb 2f912fbf7e5caa82f999ccefece13596bfb194eed2a787e623557f0343827826
        fetch_deb libf/libffi/libffi8_3.4.8-2_arm64.deb d84a783b818f2386627604e64b793eb4ac5bb9ea1ba321a194a1c9c82fe09a01
        fetch_deb t/tcl8.6/libtcl8.6_8.6.16+dfsg-1_arm64.deb 7a9f7eda696d505657a6cf54550fe50d4684bd79dc888d6b72f486f8066a14f5
        break
    fi
done
docker run --rm --platform linux/arm64 --network=none --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --ulimit core=0 --user "$(id -u):$(id -g)" \
    --tmpfs /tmp:rw,exec,nosuid,nodev,mode=1777,size=256m -e HOME=/tmp \
    -v "$packages:/tools:ro" -v "$here:/src:ro" -w /src "$image" sh -ec '
        for pkg in /tools/*.deb; do dpkg-deb -x "$pkg" /tmp/rtl; done
        ln -s lib/aarch64-linux-gnu /tmp/rtl/usr/aarch64-linux-gnu
        export PATH=/tmp/rtl/usr/bin:$PATH LD_LIBRARY_PATH=/tmp/rtl/usr/lib/aarch64-linux-gnu
        exec python3 -B test_shadow.py "$@"
    ' verify "$@"
