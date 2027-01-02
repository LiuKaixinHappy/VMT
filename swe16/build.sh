#!/usr/bin/env bash
# Build local-only snapshots. Never mount a host directory into the test container.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd -P)
mkdir -p "${1:?provide output workspace}"
dest=$(cd "$1" && pwd -P)
[[ ! -e "$dest/top16" && ! -e "$dest/complete" ]] || { echo 'Use a new output workspace' >&2; exit 2; }
image=${SWE16_IMAGE:-swe16-builder:3.12}
if ! docker image inspect "$image" >/dev/null 2>&1; then
  docker build --platform linux/arm64 -t "$image" - < "$here/../fs-lab/Dockerfile"
fi
python3 -B "$here/fetch.py" "$dest"
python3 -m pip download --disable-pip-version-check --no-deps --require-hashes \
  --dest "$dest/wheels" --platform manylinux2014_aarch64 --python-version 3.12 \
  --only-binary=:all: --abi abi3 -r "$here/requirements.txt"
c=$(docker run --platform linux/arm64 --network none --pids-limit 96 --ulimit core=0 -d "$image" sleep 10800)
trap 'docker rm -f "$c" >/dev/null' EXIT
docker cp "$dest/wheels" "$c:/deps"
docker cp "$dest/qemu.deb" "$c:/tmp/"
docker exec "$c" mkdir -p /lab /cases
for f in gate.S path.c sitecustomize.py capture.py collect.py recheck.py pack.py requirements.txt; do
  docker cp "$here/$f" "$c:/lab/"
done
for f in "$dest"/cases/*.json "$dest"/cases/*.py; do docker cp "$f" "$c:/cases/"; done
docker exec "$c" bash -euc '
  dpkg-deb --fsys-tarfile /tmp/qemu.deb | tar -x -C / ./usr/bin/qemu-aarch64
  pip install --disable-pip-version-check --no-index --require-hashes --find-links /deps -r /lab/requirements.txt
  gcc -shared -fPIC /lab/gate.S -o /lab/gate.so
  gcc -O3 -shared -fPIC /lab/path.c -o /lab/path.so
  python /lab/collect.py
  python /lab/recheck.py /complete'
docker cp "$c:/complete" "$dest/"
python3 -B "$here/pack.py" "$dest/complete" "$dest/top16"
python3 -B "$here/verify.py" "$dest/top16"
