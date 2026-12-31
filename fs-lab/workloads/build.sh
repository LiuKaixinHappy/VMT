#!/usr/bin/env bash
# Build an AArch64 Linux static executable. No tools are installed on the host.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
out=build/agent-lab
flags=(-O2 -std=c11 -Wall -Wextra -Werror -march=armv8-a -mno-outline-atomics
       -fno-stack-protector -fno-pie -fno-asynchronous-unwind-tables)
if [[ "$(uname -s)" == Linux ]]; then
    cc="${CC:-aarch64-linux-gnu-gcc}"
    if [[ -z "${CC:-}" && "$(uname -m)" == aarch64 ]]; then cc=cc; fi
    "$cc" "${flags[@]}" -no-pie -static -s -Wl,--build-id=none -o "$out" agent.c
else
    cc="${CC:-clang}"
    lld="${LLD:-ld.lld}"
    if ! command -v "$lld" >/dev/null && [[ -z "${LLD:-}" ]]; then
        for candidate in /opt/homebrew/share/android-commandlinetools/ndk/*/toolchains/llvm/prebuilt/darwin-*/bin/ld.lld /opt/homebrew/opt/lld/bin/ld.lld; do
            if [[ -x "$candidate" ]]; then lld="$candidate"; fi
        done
    fi
    command -v "$lld" >/dev/null || { echo 'Set LLD to a compatible ld.lld path.' >&2; exit 2; }
    pkg=musl-dev_1.2.5-3.1~deb13u1_arm64.deb
    digest=384ea029e3694baac696d3993d93246f9a4b3741c493697e1ceb7256d8820748
    if [[ ! -f build/musl.deb ]]; then
        curl --proto '=https' -fsSL --retry 2 --max-time 180 \
          "https://deb.debian.org/debian/pool/main/m/musl/$pkg" -o build/musl.partial
        mv build/musl.partial build/musl.deb
    fi
    printf '%s  build/musl.deb\n' "$digest" | shasum -a 256 -c -
    mkdir -p build/sdk
    bsdtar -xOf build/musl.deb data.tar.xz | bsdtar -xJf - -C build/sdk
    sdk="$PWD/build/sdk/usr"
    lib="$sdk/lib/aarch64-linux-musl"
    "$cc" -target aarch64-linux-musl "${flags[@]}" -nostdinc \
      -isystem "$sdk/include/aarch64-linux-musl" \
      -isystem "$("$cc" -print-resource-dir)/include" -c agent.c -o build/agent.o
    builtins="${BUILTINS:-}"
    if [[ -z "$builtins" ]]; then
        for libpath in /opt/homebrew/share/android-commandlinetools/ndk/*/toolchains/llvm/prebuilt/darwin-*/lib/clang/*/lib/linux/libclang_rt.builtins-aarch64-android.a; do
            if [[ -f "$libpath" ]]; then builtins=$libpath; fi
        done
    fi
    [[ -f "$builtins" ]] || { echo 'Set BUILTINS to Linux arm64 compiler-rt builtins.' >&2; exit 2; }
    "$lld" -m aarch64elf -static -s --build-id=none -z max-page-size=65536 \
      -o "$out" "$lib/crt1.o" "$lib/crti.o" build/agent.o "$lib/libc.a" "$builtins" "$lib/crtn.o"
fi
file "$out"
