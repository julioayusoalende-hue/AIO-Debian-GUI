#!/bin/bash
set -Eeuo pipefail
[[ $GITHUB_REF == refs/heads/ci/extension-wallpapers-202-lab && $GITHUB_ACTIONS == true ]]
export LC_ALL=C
base=779de62f17f8bc9089ca8a83ffee1534473c83c9
deb=candidate/ayusos-control-center_2.0.2_all.deb
mkdir evidence
export GNUPGHOME
GNUPGHOME=$(mktemp -d)
trap 'gpgconf --kill gpg-agent' EXIT
(cd site; find pool dists/stable/main/dep11 apt-testing -type f -print0 | sort -z | xargs -0 sha256sum) >evidence/history.sha256
python3 scripts/extension-only.py site "$deb" stage
(cd stage; sha256sum -c ../evidence/history.sha256)
diff -qr --exclude=.git site stage >evidence/delta || test "$?" = 1
cat evidence/delta
python3 - <<'PY'
from pathlib import Path
paths=lambda d: {str(p.relative_to(d)):p for p in Path(d).rglob('*') if p.is_file() and '.git' not in p.parts}
a,b=paths("site"),paths("stage")
delta={n for n in a.keys()|b.keys() if n not in a or n not in b or a[n].read_bytes()!=b[n].read_bytes()}
assert delta=={"pool/main/a/ayusos-control-center/ayusos-control-center_2.0.2_all.deb"}|{"dists/stable/"+n for n in ["Release","InRelease","Release.gpg","main/binary-all/Packages","main/binary-all/Packages.gz","main/binary-all/Packages.xz"]},delta
PY
gpg --batch --pinentry-mode loopback --passphrase '' --quick-gen-key 'Offline APT test <test@example.invalid>' ed25519 sign 1d
key=$(gpg --batch --with-colons --list-keys | awk -F: '$1=="fpr" {print $10;exit}')
gpg --export "$key" >evidence/lab.gpg
d=stage/dists/stable
gpg --batch -u "$key" --clearsign -o "$d/InRelease" "$d/Release"
gpg --batch -u "$key" --armor --detach-sign -o "$d/Release.gpg" "$d/Release"
if python3 scripts/extension-only.py --verify-official stage; then exit 1; fi
echo WRONG_SIGNER_REJECTED
cp -a "$d" evidence/
mkdir bad
cp "$deb" bad/
printf corrupt >>bad/"${deb##*/}"
test "$(dpkg-deb -f bad/*.deb Version)" = 2.0.2
if python3 scripts/extension-only.py site bad/*.deb rejected; then exit 1; fi
test ! -e rejected
echo DIFFERENT_BYTES_SAME_VERSION_REJECTED
sha256sum "$deb" stage/pool/main/a/aio-debian-gui/aio-debian-gui_2.0.0_all.deb >evidence/packages.sha256
docker run --rm -v "$PWD/stage:/repo:ro" -v "$PWD/evidence/lab.gpg:/lab.gpg:ro" -v "$PWD/scripts:/lab:ro" debian:trixie bash /lab/apt-extension-only.sh | tee evidence/apt.log
test "$(git -C site rev-parse HEAD)" = "$base"
test -z "$(git -C site status --porcelain)"
echo EXTENSION_ONLY_PASS
