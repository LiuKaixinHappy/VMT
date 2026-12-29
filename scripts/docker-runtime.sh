#!/usr/bin/env bash
# Shared by run.sh and reproduce.command. Set root, inputs and outbase first.
command -v docker >/dev/null || fail "Install Docker with Linux containers, or use VMT_GEM5 on Linux. See README.md."
host="$(docker info --format '{{.Architecture}}' 2>/dev/null)" || fail "Start your Docker daemon or Docker Desktop first."
for d in "$root" "$inputs" "$outbase"; do
    [[ "$d" != *:* ]] || fail "Docker bind paths cannot contain a colon: $d"
done
# Native Docker builds are useful on Linux hosts without ARM64 binfmt support.
exact="sha256:57cd7c3a7a273101a6485ba99423ee568157882804b1124b4dd04266317710de"
release="python@$exact"
native="${VMT_NATIVE_IMAGE:-}"
if [[ -z "$native" && -z "${VMT_IMAGE:-}" && "$host" != arm64 && "$host" != aarch64 ]]; then
    # The original native image used the same tag before ROI support.
    # Only auto-select a compatible image for marked slices.
    capability=vmt.roi-capable
    if [[ "${ksim:-0}" == 1 ]]; then capability=vmt.ksim-launcher; fi
    if docker image inspect arm-o3-vmt:25.1.0.1 >/dev/null 2>&1 &&
            [[ "${start:-0}" == 0 || "$(docker image inspect --format "{{index .Config.Labels \"$capability\"}}" arm-o3-vmt:25.1.0.1 2>/dev/null || true)" == vmt ]]; then
        native=arm-o3-vmt:25.1.0.1
    elif ! docker run --rm --network=none --platform linux/arm64 "$release" \
        python3 -c 'import platform; assert platform.machine() in ("arm64","aarch64")' >/dev/null 2>&1; then
        echo "No ARM64 runtime available. Building a host-native gem5 image for simulated ARM O3. This one-time build can take hours." >&2
        "$root/build.sh" vmt
        native=arm-o3-vmt:25.1.0.1
    fi
fi
if [[ -n "$native" ]]; then
    image="$native"
    target=()
    engine=(--gem5 /usr/local/bin/gem5.opt)
else
    # A locally cached, matching image is usable without a registry.
    image="${VMT_IMAGE:-}"
    if [[ -z "$image" && "$(docker image inspect --format '{{.Architecture}}' "$exact" 2>/dev/null || true)" == arm64 ]]; then
        image="$exact"
    elif [[ -z "$image" ]]; then
        image="$release"
    fi
    if [[ "$(docker image inspect --format '{{.Architecture}}' "$image" 2>/dev/null || true)" != arm64 ]]; then
        docker pull --platform linux/arm64 "$image" || fail "Could not pull the ARM64 runtime. Set VMT_IMAGE to your local Linux ARM64 Python 3.12 image. See README.md."
    fi
    target=(--platform linux/arm64)
    engine=(--runtime /project/runtime/gem5.arm64.opt.gz)
fi
printf 'Runtime: %s (host %s), simulated CPU: single ArmO3CPU, 2 slots\n' "$image" "$host"
startup=(--rm --network=none --read-only --cap-drop=ALL
    --security-opt=no-new-privileges --ulimit core=0 --user "$(id -u):$(id -g)"
    --tmpfs /tmp:rw,exec,nosuid,nodev,mode=1777,size=512m
    -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUNBUFFERED=1 -e HOME=/tmp -e TMPDIR=/tmp)
