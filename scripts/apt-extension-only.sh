#!/bin/bash
set -Eeuo pipefail
test -f /.dockerenv
export DEBIAN_FRONTEND=noninteractive LC_ALL=C
apt-get update -qq
apt-get -y --no-install-recommends install /repo/pool/main/a/aio-debian-gui/aio-debian-gui_2.0.0_all.deb /repo/pool/main/a/ayusos-control-center/ayusos-control-center_2.0.1_all.deb >/tmp/setup.log || { tail -40 /tmp/setup.log; exit 1; }
dpkg-query -W aio-debian-gui ayusos-control-center
mkdir /mirror
cp -r /repo/dists /mirror/
ln -s /repo/pool /mirror/pool
echo 'deb [signed-by=/lab.gpg] file:/mirror stable main' >/tmp/lab.list
opts=(-o Dir::Etc::sourcelist=/tmp/lab.list -o Dir::Etc::sourceparts=- -o APT::Update::Error-Mode=any)
d=/mirror/dists/stable
reject(){
    mkdir -p "/tmp/$1/partial"
    if apt-get "${opts[@]}" -o Dir::State::lists="/tmp/$1" update >"/tmp/$1.log" 2>&1; then exit 1; fi
    tail -7 "/tmp/$1.log"
    grep -Ei 'signature|Hash Sum mismatch|unexpected size|clearsigned|invalid|OpenPGP' "/tmp/$1.log"
    echo "$1 REJECTED"
}
sed -i 's/^Origin: .*/Origin: changed/' "$d/InRelease"
reject signature
cp /repo/dists/stable/InRelease "$d/"
for f in "$d"/main/binary-all/Packages*; do printf changed >>"$f"; done
reject index
cp /repo/dists/stable/main/binary-all/* "$d/main/binary-all/"
apt-get "${opts[@]}" update
apt-cache "${opts[@]}" policy aio-debian-gui ayusos-control-center
apt-get "${opts[@]}" -s upgrade | tee /tmp/plan
test "$(awk '/^Inst /{print $2}' /tmp/plan)" = ayusos-control-center
grep -F 'Inst ayusos-control-center [2.0.1] (2.0.2 ' /tmp/plan
apt-get "${opts[@]}" -y --only-upgrade install ayusos-control-center
test "$(dpkg-query -W -f='${Version}' aio-debian-gui)" = 1:2.0.0
test "$(dpkg-query -W -f='${Version}' ayusos-control-center)" = 2.0.2
echo APT_ONLY_EXTENSION_PASS
