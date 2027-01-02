#!/usr/bin/env bash
set -euo pipefail
dest="${1:?path to package cache}"
mkdir -p "$dest"
while read -r _ path; do
    read -r _ sha
    pkg="$dest/${path##*/}"
    if [[ ! -f "$pkg" ]]; then
        curl --retry 2 --max-time 300 -fsSL "https://deb.debian.org/debian/$path" -o "$pkg.partial"
        mv "$pkg.partial" "$pkg"
    fi
    echo "$sha  $pkg" | shasum -a 256 -c -
done < "$(dirname "$0")/packages.lock"
