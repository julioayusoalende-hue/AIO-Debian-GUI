#!/bin/bash
set -Eeuo pipefail
mode=$1
test "$mode" = uefi
test "$(id -un)" = ayuslab
test "$(systemd-detect-virt)" = kvm || test "$(systemd-detect-virt)" = qemu
test -d /sys/firmware/efi
! grep -qw boot=live /proc/cmdline
test ! -d /run/live/medium
[[ "$XDG_CURRENT_DESKTOP" == *GNOME* ]]
base=http://10.0.2.2:8765
logfile=$(mktemp)
exec 3>&1
exec >"$logfile" 2>&1
root() { printf '%s\n' ayuslab2026 | sudo -S -- "$@"; }
finish() {
 rc=$?;trap - EXIT
 if test -f /tmp/aio-gallery.log; then cat /tmp/aio-gallery.log; fi
 echo "AYUS_TEST_EXIT=$rc"
 curl -fsS --retry 3 -X POST --data-binary @"$logfile" "$base/wallpaper/$rc" || true
 echo "AYUS_TEST_EXIT=$rc" >&3
 exit "$rc"
}
trap finish EXIT
set -x
test "$(dpkg-query -W -f='${Version}' ayusos-release)" = 2.0.1
test "$(dpkg-query -W -f='${Version}' ayusos-branding)" = 2.0.1
test "$(dpkg-query -W -f='${Version}' aio-debian-gui)" = 1:2.0.0
test "$(dpkg-query -W -f='${Version}' ayusos-control-center)" = 2.0.0
# Reproduce an existing configured installation, not first-login onboarding.
# These markers are only fixture state in the throwaway KVM guest; the package
# does not alter them, and ordinary users must complete their own onboarding.
root install -d -m 0755 /var/lib/ayusos
root sh -c 'printf "%s\n" "$1" > /var/lib/ayusos/onboarding-uid' sh "$(id -u)"
root touch /var/lib/ayusos/onboarding-done
root systemctl stop ayusos-onboarding.service ayusos-aio-inicial.service
PYTHONPATH=/usr/lib/aio-debian-gui/extensions:/usr/lib/aio-debian-gui /usr/bin/python3 - <<'FIXTURE'
from ayusos.aio_core.ayusos_config import mark_onboarding_done,is_onboarding_completed
assert mark_onboarding_done("2.0.1")
assert is_onboarding_completed()
print("EXISTING_CONFIGURED_USER_FIXTURE")
FIXTURE
# Bring the exact ISO to the current signed APT extension, not the OS.
root apt-get -o Dir::Etc::sourcelist=/etc/apt/sources.list.d/aio-debian-gui.sources -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0 update
apt-cache policy aio-debian-gui ayusos-control-center
root apt-get -s --no-remove install ayusos-control-center=2.0.2 | tee /tmp/predecessor-plan
grep -F 'Inst ayusos-control-center [2.0.0]' /tmp/predecessor-plan
test "$(grep -c '^Inst ' /tmp/predecessor-plan)" = 1
! grep -q '^Remv ' /tmp/predecessor-plan
root env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l apt-get -y --no-remove install ayusos-control-center=2.0.2
test "$(dpkg-query -W -f='${Version}' ayusos-control-center)" = 2.0.2
# Read the actual session's effective schema defaults before and after the
# extension upgrade, independently of the explicit user's chosen pair.
python3 - <<'DEFAULTS' >/tmp/default-background.before
from gi.repository import Gio
s=Gio.Settings.new('org.gnome.desktop.background')
for key in ('picture-uri','picture-uri-dark','picture-options'):
    print(key,repr(s.get_default_value(key).unpack()))
DEFAULTS
# Test-only fixture: challenge preservation by explicitly selecting an old pair.
gsettings set org.gnome.desktop.background picture-uri 'file:///usr/share/backgrounds/ayusos/ayusos-pliegues-claro.jpg'
gsettings set org.gnome.desktop.background picture-uri-dark 'file:///usr/share/backgrounds/ayusos/ayusos-pliegues-oscuro.jpg'
gsettings set org.gnome.desktop.interface color-scheme prefer-dark
dconf dump /org/gnome/desktop/background/ > /tmp/old-background.dconf
dconf dump /org/gnome/desktop/interface/ > /tmp/old-interface.dconf
cp /usr/share/gnome-background-properties/ayusos-rolling.xml /tmp/old-rolling.xml
find /usr/share/backgrounds/ayusos /usr/share/gnome-background-properties -type f ! -path /usr/share/gnome-background-properties/ayusos-rolling.xml -print0 | sort -z | xargs -0 sha256sum >/tmp/old-background.sha
test -s /tmp/old-background.sha
curl -fsS "$base/wallpaper-deb" -o /tmp/ayusos-control-center_2.0.3_all.deb
curl -fsS "$base/manifest.json" -o /tmp/rolling-originals.json
curl -fsS "$base/wallpaper-ui.py" -o /tmp/wallpaper-ui.py
test "$(dpkg-deb -f /tmp/ayusos-control-center_2.0.3_all.deb Version)" = 2.0.3
root apt-get -s --no-remove install /tmp/ayusos-control-center_2.0.3_all.deb | tee /tmp/plan
grep -F 'Inst ayusos-control-center [2.0.2]' /tmp/plan
test "$(grep -c '^Inst ' /tmp/plan)" = 1
! grep -q '^Remv ' /tmp/plan
root env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l apt-get -y --no-remove install /tmp/ayusos-control-center_2.0.3_all.deb
test "$(dpkg-query -W -f='${Version}' ayusos-release)" = 2.0.1
test "$(dpkg-query -W -f='${Version}' ayusos-branding)" = 2.0.1
test "$(dpkg-query -W -f='${Version}' aio-debian-gui)" = 1:2.0.0
test "$(dpkg-query -W -f='${Version}' ayusos-control-center)" = 2.0.3
grep -Fx 'AYUSOS_VERSION="2.0.1"' /etc/os-release
systemctl cat ayusos-release-refresh.timer
systemctl --user cat ayusos-update-notifier.timer
sha256sum -c /tmp/old-background.sha
python3 - <<'DEFAULTS' > /tmp/default-background.after
from gi.repository import Gio
s=Gio.Settings.new('org.gnome.desktop.background')
for key in ('picture-uri','picture-uri-dark','picture-options'):
    print(key,repr(s.get_default_value(key).unpack()))
DEFAULTS
cmp /tmp/default-background.before /tmp/default-background.after
echo DEBIAN_DEFAULT_BACKGROUND_PRESERVED_PASS
dconf dump /org/gnome/desktop/background/ | cmp /tmp/old-background.dconf -
dconf dump /org/gnome/desktop/interface/ >/tmp/new-interface.dconf
diff -u /tmp/old-interface.dconf /tmp/new-interface.dconf || true
# GNOME may populate additional session keys after login; compare only
# pre-existing explicit settings and separately require the chosen color scheme.
python3 - <<'PY2'
from pathlib import Path
import configparser
def read(name):
    p=configparser.ConfigParser(interpolation=None);p.optionxform=str;p.read(name)
    return {(section,k):v for section in p.sections() for k,v in p[section].items()}
old=read("/tmp/old-interface.dconf");new=read("/tmp/new-interface.dconf")
assert all(new.get(k)==v for k,v in old.items()),(old,new)
print("PREEXISTING_INTERFACE_KEYS_PRESERVED")
PY2
test "$(gsettings get org.gnome.desktop.interface color-scheme)" = "'prefer-dark'"
cmp /etc/libreoffice/registry/main.xcd /usr/lib/libreoffice/share/.registry/main.xcd
root dpkg --audit
python3 - <<'PY'
import json,hashlib
from pathlib import Path
import xml.etree.ElementTree as ET
records={x["name"]:x for x in json.load(open("/tmp/rolling-originals.json"))["files"]}
seen=[]
old=ET.parse('/tmp/old-rolling.xml').getroot().findall('wallpaper')
new=ET.parse('/usr/share/gnome-background-properties/ayusos-rolling.xml').getroot().findall("wallpaper")
assert len(old)==5 and len(new)==6
assert [(x.attrib,[(c.tag,c.text,c.attrib) for c in x]) for x in old]==[(x.attrib,[(c.tag,c.text,c.attrib) for c in x]) for x in new[:5]]
from gi.repository import GdkPixbuf
for w in new:
    for attr in ('filename','filename-dark'):
        p=Path(w.findtext(attr));data=p.read_bytes()
        spec=records[p.name.removeprefix('rolling-')]
        assert hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest()==spec["git_blob"]
        assert len(data)==spec['size']
        if 'sha256' in spec:assert hashlib.sha256(data).hexdigest()==spec['sha256']
        pixbuf=GdkPixbuf.Pixbuf.new_from_file(str(p))
        assert [pixbuf.get_width(),pixbuf.get_height()]==spec.get('resolution',[2560,1440])
        seen.append(p.name)
assert len(set(seen))==12
print("ACTUAL_EXTENSION_203_ORIGINAL_SIX_PAIRS_AND_PRESERVED_PREFERENCES_PASS")
PY
# Enable accessibility only in the throwaway test user. Existing runtime if available.
if ! python3 -c 'import gi; gi.require_version("Atspi","2.0"); from gi.repository import Atspi'; then
    root apt-get -y --no-remove install gir1.2-atspi-2.0 python3-gi
fi
if gsettings list-keys org.gnome.desktop.interface | grep -Fxq toolkit-accessibility; then
    gsettings set org.gnome.desktop.interface toolkit-accessibility true
fi
NO_AT_BRIDGE=0 GTK_MODULES=atk-bridge GTK_A11Y=atspi /usr/bin/aio-debian-gui >/tmp/aio-gallery.log 2>&1 &
app_pid=$!
sleep 15
cat /tmp/aio-gallery.log
kill -0 "$app_pid"
ps -u "$(id -un)" -o pid,comm,args | grep -E "aio-debian-gui|at-spi" || true
# Signal the host to click the actual visibly rendered tab using QMP OCR.
printf 'AiO gallery app alive, ready for physical tab click.\n' | curl -fsS -X POST --data-binary @- "$base/gallery-ready/0"
ready=0
for _ in $(seq 1 150); do
    if curl -fsS "$base/gallery-clicked" >/dev/null 2>&1; then ready=1; break; fi
    sleep 2
done
test "$ready" = 1
python3 /tmp/wallpaper-ui.py
cat /tmp/aio-gallery.log
echo REAL_GNOME_WALLPAPERS_UPGRADE_PASS
