#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
dest=$(cd "${1:?snapshot dir}" && pwd -P)
cache="${2:?package cache}"
bash "$root/sandbox/packages.sh" "$cache"
cache=$(cd "$cache" && pwd -P)
python3 -B - "$dest" "$root" <<'PY'
import json,sys,hashlib,shutil
from pathlib import Path
d,r=map(Path,sys.argv[1:])
(d/'tools').mkdir(exist_ok=True)
for i,task in enumerate(json.loads((r/'swe16/selection.json').read_text())):
    src=d/(task['instance']+'.elf.py')
    assert hashlib.sha256(src.read_bytes()).hexdigest()==task['source_sha256']
    shutil.copyfile(src,d/'tools'/f'test{i}.py')
PY
docker run --rm --network=none --platform linux/arm64 -v "$root:/src:ro" -v "$cache:/pkgs:ro" -v "$dest/tools:/out" "${SWE16_IMAGE:-vmt-arm:25}" bash -euc '
mkdir -p /j/{tmp,lib,repo,bin,dev}
while read -r _ path;do read -r _ sha; dpkg-deb -x "/pkgs/${path##*/}" /d;done </src/sandbox/packages.lock
cp /d/usr/bin/{busybox,git,tcc} /j/bin/
cp -L /lib/aarch64-linux-gnu/{ld-linux-aarch64.so.1,libc.so.6,libm.so.6,libpcre2-8.so.0,libz.so.1} /j/lib/
cp /out/test*.py /j/repo/
gcc -E -P /src/swe16/path.c -o /j/repo/path.c
gcc -static -no-pie -DTOOL_DIALOGUE -DSANDBOX_TOOLS -O2 -fno-stack-protector -Wl,-Ttext-segment=0x5000000000 -o /j/init -s /src/fs-lab/slices/init.c
touch /j/dev/null
env -i PATH=/bin:/usr/bin:/usr/sbin chroot /j /init --reference >/out/reference
cp /j/{init,bin/*,lib/*,repo/path.c} /out/
cat /out/reference
'
