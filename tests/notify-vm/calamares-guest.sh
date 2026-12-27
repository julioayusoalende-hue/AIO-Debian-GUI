#!/bin/bash
# Test only inside a throwaway VM booted from the unmodified candidate ISO.
set -euo pipefail
export LC_ALL=C.UTF-8
mode=$1
case "$mode" in bios|uefi) ;; *) exit 2 ;; esac
base=http://10.0.2.2:8765
logfile=$(mktemp)
exec 3>&1
exec >"$logfile" 2>&1
finish() {
  rc=$?
  trap - EXIT
  echo "AYUS_TEST_EXIT=$rc"
  curl -fsS --retry 3 -X POST --data-binary @"$logfile" "$base/result/$rc" || true
  echo "AYUS_TEST_EXIT=$rc" >&3
  exit "$rc"
}
trap finish EXIT
set -x
test "$(systemd-detect-virt)" = kvm || test "$(systemd-detect-virt)" = qemu
grep -qw boot=live /proc/cmdline
# Extract the exact extension in a disposable directory, never install in Live.
live=$(mktemp -d)
curl -fsS "$base/extension.deb" -o "$live/extension.deb"
dpkg-deb -x "$live/extension.deb" "$live/pkg"
ln -s /usr/lib/aio-debian-gui/aio_core "$live/pkg/usr/lib/aio-debian-gui/aio_core"
XDG_STATE_HOME="$live/state" python3 -I "$live/pkg/usr/lib/aio-debian-gui/extensions/ayusos/aio-run" ayusos_notify
test ! -e "$live/state/ayusos/update-notifier.json"
echo LIVE_NOTIFIER_SKIPPED
if [[ "$mode" == uefi ]]; then test -d /sys/firmware/efi; else test ! -d /sys/firmware/efi; fi
grep -Fx 'AYUSOS_VERSION="2.0"' /etc/os-release
for pair in 'ayusos-release 2.0' 'ayusos-branding 2.0' 'aio-debian-gui 1:2.0.0' 'ayusos-control-center 2.0.0'; do
  read -r p version <<< "$pair"
  test "$(dpkg-query -W -f='${Version}' "$p")" = "$version"
done
test "$(dpkg-query -W -f='${db:Status-Status}' "linux-image-$(uname -r)")" = installed
echo "ACTUAL_KERNEL=$(uname -r)"
test "$XDG_CURRENT_DESKTOP" = GNOME || [[ "$XDG_CURRENT_DESKTOP" == *GNOME* ]]
gnome-shell --version
test -x /usr/local/libexec/ayusos-instalar
test -x /usr/lib/aio-debian-gui/extensions/ayusos/ayusos-recovery
grep -Fx 'URIs: https://raw.githubusercontent.com/julioayusoalende-hue/AyusOS-Linux/refs/heads/apt-stable-v3/' /etc/apt/sources.list.d/ayusos.sources
grep -Fx 'Signed-By: /usr/share/keyrings/ayusos-archive.gpg' /etc/apt/sources.list.d/ayusos.sources
curl -fsSL --retry 3 https://raw.githubusercontent.com/julioayusoalende-hue/AyusOS-Linux/refs/heads/apt-stable-v3/InRelease -o /tmp/ayus-v3-InRelease
gpgv --keyring /usr/share/keyrings/ayusos-archive.gpg /tmp/ayus-v3-InRelease
# No package changes in this live check. Verify the signed source through APT.
sudo -n apt-get -o Acquire::Retries=10 -o Acquire::https::Timeout=30 -o Dir::Etc::sourcelist=/etc/apt/sources.list.d/ayusos.sources -o Dir::Etc::sourceparts=- -o APT::Update::Error-Mode=any update
dpkg --audit
echo "REAL_DEBIAN20_LIVE_PASS:$mode"
nohup env -u LC_ALL LANG=es_ES.UTF-8 /usr/local/libexec/ayusos-instalar </dev/null >/tmp/calamares-lab.log 2>&1 &

# Save only logs from this disposable installer VM to its loopback host.
# This provides actual failure details even if UI automation times out.
nohup bash -c 'for i in $(seq 1 240); do
  { tail -c 1000000 /tmp/calamares-lab.log 2>/dev/null || true
    for log in /var/log/Calamares.log /var/log/calamares.log /root/.cache/calamares/session.log; do
      sudo -n tail -c 500000 "$log" 2>/dev/null || true
    done
  } | curl -fsS --max-time 4 -X POST --data-binary @- http://10.0.2.2:8765/diagnostic/0 >/dev/null 2>&1 || true
  sleep 5
done' </dev/null >/dev/null 2>&1 &
