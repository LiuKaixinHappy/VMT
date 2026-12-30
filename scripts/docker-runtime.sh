#!/usr/bin/env bash
# Shared by run.sh and reproduce.command. Set root, inputs and outbase first.
command -v docker >/dev/null || fail "Install Docker with Linux containers, or use VMT_GEM5 on Linux. See README.md."
host="$(docker info --format '{{.Architecture}}' 2>/dev/null)" || fail "Start your Docker daemon or Docker Desktop first."
for d in "$root" "$inputs" "$outbase"; do
    [[ "$d" != *:* ]] || fail "Docker bind paths cannot contain a colon: $d"
done
# Both executables simulate AArch64. Choose the host process ABI from the
# Docker server, which may be different from the client running this script.
if [[ -n "${VMT_NATIVE_IMAGE:-}" ]]; then
    image="$VMT_NATIVE_IMAGE"
    target=()
    engine=(--gem5 /usr/local/bin/gem5.opt)
else
    platform="${VMT_RUNTIME_ARCH:-$host}"
    # Before dual-architecture support VMT_IMAGE was always an ARM64 image.
    if [[ -n "${VMT_IMAGE:-}" && -z "${VMT_RUNTIME_ARCH:-}" ]]; then
        platform="$(docker image inspect --format '{{.Architecture}}' "$VMT_IMAGE" 2>/dev/null || echo arm64)"
    fi
    case "$platform" in
        aarch64|arm64)
            arch=arm64
            # Official Python 3.12 slim, Debian trixie.
            exact="sha256:57cd7c3a7a273101a6485ba99423ee568157882804b1124b4dd04266317710de"
            ;;
        x86_64|amd64)
            arch=amd64
            # Official Python 3.13 slim-trixie, Linux AMD64 manifest.
            exact="sha256:493c6c74ffc9a9c235ac232846b1fef2820e08dcdf3ac3218b31a9ca074ff66d"
            ;;
        *) fail "Unsupported Docker platform: $platform. Use VMT_NATIVE_IMAGE for a custom build." ;;
    esac
    [[ -r "$root/runtime/gem5.$arch.opt.gz" ]] || fail "Missing runtime/gem5.$arch.opt.gz. Check your Git checkout."
    target=(--platform "linux/$arch")
    engine=(--runtime "/project/runtime/gem5.$arch.opt.gz")
    # Prefer cached images. Both public registries must serve the identical
    # pinned manifest, including when Docker Hub is unreachable.
    images=("python@$exact" "mirror.gcr.io/library/python@$exact")
    if [[ -n "${VMT_IMAGE:-}" ]]; then images=("$VMT_IMAGE"); fi
    image=""
    for ref in "${images[@]}"; do
        if [[ "$(docker image inspect --format '{{.Architecture}}' "$ref" 2>/dev/null || true)" == "$arch" ]]; then
            image="$ref"
            break
        fi
    done
    if [[ -z "$image" && -z "${VMT_IMAGE:-}" &&
          "$(docker image inspect --format '{{.Architecture}}' "$exact" 2>/dev/null || true)" == "$arch" ]]; then
        image="$exact"
    fi
    if [[ -z "$image" ]]; then
        for ref in "${images[@]}"; do
            if docker pull "${target[@]}" "$ref"; then image="$ref"; break; fi
        done
    fi
    [[ -n "$image" ]] || fail "Cannot pull the Linux/$arch runtime. Check Docker networking or set VMT_IMAGE. See docs/sandbox.md."
fi
printf 'Runtime: %s (host %s), simulated CPU: single ArmO3CPU, 2 slots\n' "$image" "$host"
startup=(--rm --network=none --read-only --cap-drop=ALL
    --security-opt=no-new-privileges --ulimit core=0 --user "$(id -u):$(id -g)"
    --tmpfs /tmp:rw,exec,nosuid,nodev,mode=1777,size=512m
    -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUNBUFFERED=1 -e HOME=/tmp -e TMPDIR=/tmp)
