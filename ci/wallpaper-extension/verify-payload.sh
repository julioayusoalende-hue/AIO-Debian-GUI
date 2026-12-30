#!/bin/bash
# Read-only verification of the signed production predecessor; no publication.
set -euo pipefail
candidate=$(realpath "$1")
root=$(realpath "$(dirname "$0")/../..")
base=https://julioayusoalende-hue.github.io/AIO-Debian-GUI
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
curl -fsSL --retry 3 "$base/dists/stable/InRelease" -o "$work/InRelease"
curl -fsSL --retry 3 "$base/dists/stable/main/binary-all/Packages" -o "$work/Packages"
gpgv --keyring "$root/package/usr/share/keyrings/aio-debian-gui.gpg" "$work/InRelease"
sha=$(sha256sum "$work/Packages" |cut -d' ' -f1)
size=$(stat -c %s "$work/Packages")
grep -Eq "^ $sha +$size main/binary-all/Packages$" "$work/InRelease"
python3 - "$work/Packages" <<'PY'
import sys
records=[dict(s.split(': ',1) for s in b.splitlines() if ': ' in s) for b in open(sys.argv[1]).read().split('\n\n')]
for package,version,sha in [('aio-debian-gui','1:2.0.0','a1c108d0afdcd9505fcbeed9db0ee079ebc58ad890ecaf23376ef1ee609a8c13'),('ayusos-control-center','2.0.2','e2508075c30e4b26850ee24e3314d55028fb945d5b24bbd3165dab8fdb04ef46')]:
    row,=[r for r in records if r.get('Package')==package and r.get('Version')==version]
    assert row['SHA256']==sha,row
print('SIGNED_PRODUCTION_PREDECESSOR_AND_CORE_VERIFIED_PASS')
PY
curl -fsSL --retry 3 "$base/pool/main/a/ayusos-control-center/ayusos-control-center_2.0.2_all.deb" -o "$work/old.deb"
echo "e2508075c30e4b26850ee24e3314d55028fb945d5b24bbd3165dab8fdb04ef46  $work/old.deb"|sha256sum -c
[[ $(dpkg-deb -f "$candidate" Package) = ayusos-control-center && $(dpkg-deb -f "$candidate" Version) = 2.0.3 ]]
dpkg-deb -x "$work/old.deb" "$work/old"; dpkg-deb -x "$candidate" "$work/new"
dpkg-deb -e "$work/old.deb" "$work/old-control"; dpkg-deb -e "$candidate" "$work/new-control"
python3 - "$work" <<'PY'
from pathlib import Path
import hashlib,sys
root=Path(sys.argv[1]); old=root/'old'; new=root/'new'
def inventory(folder):
    return {str(p.relative_to(folder)): (p.readlink().as_posix() if p.is_symlink() else hashlib.sha256(p.read_bytes()).hexdigest(),p.lstat().st_mode) for p in folder.rglob('*') if p.is_file() or p.is_symlink()}
a,b=inventory(old),inventory(new)
assert set(a)<=set(b)
assert set(b)-set(a)=={'usr/share/backgrounds/ayusos/rolling-quietud-de-jade-claro.png','usr/share/backgrounds/ayusos/rolling-quietud-de-jade-oscuro.png'}
assert {p for p in a if a[p]!=b[p]}=={'usr/lib/aio-debian-gui/extensions/ayusos/aio_core/ayusos_branding.py','usr/share/gnome-background-properties/ayusos-rolling.xml'}
a,b=inventory(root/'old-control'),inventory(root/'new-control')
assert set(a)==set(b) and {p for p in a if a[p]!=b[p]}=={'control'}
assert (root/'old-control/control').read_text().replace('Version: 2.0.2','Version: 2.0.3')==(root/'new-control/control').read_text()
print('EXTENSION_ONLY_EXACT_PAYLOAD_DEFAULT_AND_HOOKS_UNCHANGED_PASS')
PY
