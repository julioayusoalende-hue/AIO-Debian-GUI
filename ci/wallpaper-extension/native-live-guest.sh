#!/bin/bash
# Real GNOME Live overlay in disposable KVM, no disk installation.
set -Eeuo pipefail
test "$(id -u)" -ne 0
[[ $(systemd-detect-virt) == kvm || $(systemd-detect-virt) == qemu ]]
grep -qw boot=live /proc/cmdline
test -d /run/live/medium
[[ "$XDG_CURRENT_DESKTOP" == *GNOME* ]]
base=http://10.0.2.2:8765
logfile=$(mktemp); exec 3>&1; exec >"$logfile" 2>&1
finish() { rc=$?; trap - EXIT; echo "AYUS_TEST_EXIT=$rc"; curl -fsS --retry 3 -X POST --data-binary @"$logfile" "$base/native-result/$rc" || true; echo "AYUS_TEST_EXIT=$rc" >&3; exit "$rc"; }
trap finish EXIT
set -x
curl -fsS "$base/wallpaper-deb" -o /tmp/ayusos-control-center_2.0.3_all.deb
echo '4bf0e348091da00e4bb860520a3bf28a70507737fbda92deab6028286d9550a7  /tmp/ayusos-control-center_2.0.3_all.deb'|sha256sum -c
sudo -n apt-get -s --no-remove install /tmp/ayusos-control-center_2.0.3_all.deb | tee /tmp/native-plan
test "$(grep -c '^Inst ' /tmp/native-plan)" = 1
! grep -q '^Remv ' /tmp/native-plan
sudo -n env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l apt-get -y --no-remove install /tmp/ayusos-control-center_2.0.3_all.deb
test "$(dpkg-query -W -f='${Version}' ayusos-control-center)" = 2.0.3
if ! python3 -c 'import gi; gi.require_version("Atspi","2.0"); from gi.repository import Atspi'; then
    sudo -n apt-get -y --no-remove install gir1.2-atspi-2.0 python3-gi
fi
if gsettings list-keys org.gnome.desktop.interface|grep -Fxq toolkit-accessibility; then gsettings set org.gnome.desktop.interface toolkit-accessibility true; fi
curl -fsS "$base/native-ui.py" -o /tmp/native-ui.py
NO_AT_BRIDGE=0 GTK_A11Y=atspi python3 /tmp/native-ui.py
