#!/bin/bash
set -euo pipefail
site=${1:?clon de referencia}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
core="$site/pool/main/a/aio-debian-gui/aio-debian-gui_2.0.0_all.deb"
pool="$site/pool/main/a/ayusos-control-center"
ext="$pool/ayusos-control-center_2.0.1_all.deb"
echo "a1c108d0afdcd9505fcbeed9db0ee079ebc58ad890ecaf23376ef1ee609a8c13  $core" | sha256sum -c
echo "6250b6f4abd1ca710f16d5613a9b72a73a181114ed9bd1d13898b3fff9d78b24  $ext" | sha256sum -c
guard=scripts/guard-apt-version.sh
bash "$guard" "$site" "$core" "$ext"
reject() {
    if "$@"; then echo "Se admitió una operación prohibida" >&2; exit 1; fi
}
reject bash "$guard" "$site" "$core" "$pool/ayusos-control-center_2.0.0_all.deb"
for original in "$ext" "$core"; do
    cp "$original" "$tmp/"
    printf changed >>"$tmp/${original##*/}"
    reject bash "$guard" "$site" "$tmp/${original##*/}"
done
reject bash ayusos-control-center/build-deb.sh --aio-release-version 1:2.0.0
# The published extension used the commit time of ad6284c.
SOURCE_DATE_EPOCH=1798342610 bash ayusos-control-center/build-deb.sh
cmp "$ext" "ayusos-control-center/dist/${ext##*/}"
echo EXACT_EXTENSION_REPRODUCED
# Exercise future metadata in temporary fixtures only.
dpkg-deb -R "$core" "$tmp/core"
for v in 2.0.1 2.0.2~testing.123.1 2.0.2; do
    sed -i "s/^Version: .*/Version: 1:$v/" "$tmp/core/DEBIAN/control"
    next="$tmp/aio-debian-gui_${v}_all.deb"
    dpkg-deb --root-owner-group -b "$tmp/core" "$next"
    bash ayusos-control-center/build-deb.sh --aio-release-version "1:$v"
    companion="ayusos-control-center/dist/ayusos-control-center_${v}_all.deb"
    [[ $(dpkg-deb -f "$companion" Depends) == "aio-debian-gui (>= 1:$v),"* ]]
    if [[ $v == 2.0.1 ]]; then
        reject bash "$guard" "$site" "$next" "$companion"
    else
        bash "$guard" "$site" "$next" "$companion"
    fi
done
test -z "$(git -C "$site" status --porcelain)"
echo VERSION_GUARD_PASS
