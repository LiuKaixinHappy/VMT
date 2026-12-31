#!/usr/bin/env bash
# Run on an ARM64 Mac or Linux ARM64. All sources and build outputs live under LAB.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd -P)"
root="$(cd "$here/.." && pwd -P)"
lab="${1:?Specify an empty directory on a case-sensitive volume}"
mkdir -p "$lab"
lab="$(cd "$lab" && pwd -P)"
if [[ -e "$lab/gem5-25.1.0.1" || -e "$lab/linux-6.12" ]]; then
    echo "Use a fresh directory. Existing source trees will not be overwritten." >&2
    exit 1
fi
image="${LAB_IMAGE:-arm64-fs-lab:6.12}"
if command -v sha256sum >/dev/null; then verify=(sha256sum -c); else verify=(shasum -a 256 -c); fi
source_file(){
    local name="$1" url="$2" hash="$3"
    if [[ ! -f "$lab/$name" ]]; then
        curl --proto '=https' -fLsS --retry 3 -o "$lab/$name" "$url"
    fi
    (cd "$lab"; printf '%s  %s\n' "$hash" "$name" | "${verify[@]}" -)
}
source_file gem5.tar.gz https://codeload.github.com/gem5/gem5/tar.gz/refs/tags/v25.1.0.1 86bf3123e68c953db3d5358017e1649419a2c02944cf8b4c390911c06aa119b9
source_file linux-6.12.tar.xz https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.12.tar.xz b1a2562be56e42afb3f8489d4c2a7ac472ac23098f1ef1c1e40da601f54625eb
source_file busybox.deb https://deb.debian.org/debian/pool/main/b/busybox/busybox-static_1.37.0-6+b9_arm64.deb c833be48abfa16bc19c4966ec93e289ff1ce5d2f1476cad3a57bd105378cd15c
docker build --platform linux/arm64 -t "$image" - < "$here/Dockerfile"
docker run --rm --network none --platform linux/arm64 -v "$lab:/lab" -v "$root:/project:ro" \
  -w /lab -e JOBS="${JOBS:-4}" "$image" bash -ec '
    bash /project/scripts/prepare-source.sh /lab/gem5.tar.gz /lab base
    tar -xf linux-6.12.tar.xz
    cfg=/project/fs-lab
    g=/lab/gem5-25.1.0.1
    python3 -B "$cfg/vmt/apply.py" --gem5 "$g" --linux /lab/linux-6.12
    python3 -B "$cfg/kcc/apply.py" "$g"
    make -C "$g/system/arm/bootloader/arm64" CROSS_COMPILE= BUILDDIR=/lab /lab/boot.arm64
    (cd linux-6.12 && bash "$cfg/linux-build.sh")
    if [ ! -e /lab/init.cpio ]; then
        mkdir -p /lab/work
        cp "$cfg/workloads/agent.c" "$cfg/workloads/build.sh" /lab/work/
        (cd /lab/work && CC=musl-gcc bash build.sh)
        dpkg-deb -x /lab/busybox.deb /lab/bb
        python3 -B "$cfg/initramfs.py" /lab/work/build/agent-lab /lab/init.cpio --busybox "/lab/bb/usr/bin/busybox"
    fi
    cd "$g"
    sed -i "704s/-O0/-O2/" src/SConscript
    CC=clang-19 CXX=clang++-19 scons -j"$JOBS" build/ARMLAB/gem5.opt \
      --linker=lld --without-tcmalloc --no-compress-debug PYTHON_CONFIG=/usr/local/bin/python3-config
    cp build/ARMLAB/gem5.opt /lab/gem5.opt
  '
echo "FS tools built. Runtime image $image"
