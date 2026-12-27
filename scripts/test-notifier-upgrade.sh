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
# Exercise the real publisher with a throwaway key and a private copy of
# the pinned repository. The deployment branch and credentials are absent.
export GNUPGHOME="$tmp/keys"
mkdir -m700 "$GNUPGHOME"
mkdir -p "$tmp/src/scripts" "$tmp/src/package/usr/share/keyrings"
cp scripts/{guard-apt-version.sh,publish-apt-repo.sh,site-index.html} "$tmp/src/scripts/"
cp -a "$site/pool" "$site/dists" "$tmp/src/"
gpg --batch --pinentry-mode loopback --passphrase '' --quick-gen-key 'Lab <aio@example.invalid>' ed25519 sign 1d
key="$tmp/src/package/usr/share/keyrings/aio-debian-gui.gpg"
gpg --batch --export >"$key"
publisher="$tmp/src/scripts/publish-apt-repo.sh"
before=$(sha256sum "$tmp/src/dists/stable/InRelease")
reject bash "$publisher" "$tmp/aio-debian-gui_2.0.1_all.deb" "$tmp/src" "" ayusos-control-center/dist/ayusos-control-center_2.0.1_all.deb
test "$before" = "$(sha256sum "$tmp/src/dists/stable/InRelease")"
test ! -e "$tmp/src/pool/main/a/aio-debian-gui/aio-debian-gui_2.0.1_all.deb"
KEEP_VERSIONS=50 bash "$publisher" "$next" "$tmp/src" "" "$companion"
d="$tmp/src/dists/stable"
gpgv --keyring "$key" "$d/InRelease"
gpgv --keyring "$key" "$d/Release.gpg" "$d/Release"
test -s "$d/main/dep11/Components-all.yml.gz"
grep -Fx 'Version: 1:2.0.2' "$d/main/binary-all/Packages"
grep -Fx 'Version: 2.0.2' "$d/main/binary-all/Packages"
cmp "$core" "$tmp/src/${core#"$site"/}"
cmp "$ext" "$tmp/src/${ext#"$site"/}"
echo NEXT_PUBLISHER_LAB_PASS
