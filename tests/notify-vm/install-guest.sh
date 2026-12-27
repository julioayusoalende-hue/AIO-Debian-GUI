#!/bin/bash
set -Eeuo pipefail
export LC_ALL=C.UTF-8
mode=$1
phase=$2
case "$phase" in notifier-ready|notifier-candidate|notifier-remind|notifier-cancel|notifier-done) ;; *) exit 2 ;; esac
test "$(id -un)" = ayuslab
systemd-detect-virt --vm
! grep -qw boot=live /proc/cmdline
base=http://10.0.2.2:8765
logfile=$(mktemp)
exec 3>&1
exec >"$logfile" 2>&1
root() { printf '%s\n' ayuslab2026 | sudo -S -- "$@"; }
finish() {
  rc=$?
  trap - EXIT
  echo "AYUS_TEST_EXIT=$rc"
  curl -fsS --retry 3 -X POST --data-binary @"$logfile" "$base/$phase/$rc" || true
  echo "AYUS_TEST_EXIT=$rc" >&3
  exit "$rc"
}
trap finish EXIT
set -x
case "$phase" in
 notifier-remind|notifier-cancel)
    test "$(dpkg-query -W -f='${Version}' ayusos-release)" = 2.0
    # Simulate expiry without touching the system clock or dispatching an action.
    python3 - <<'PY'
from pathlib import Path
import json,time
p=Path.home()/".local/state/ayusos/update-notifier.json"
d=json.loads(p.read_text())
assert d["version"]=="2.0.1" and 5*3600 < d["until"]-time.time() <= 6*3600, d
d["until"]=time.time()-5
p.write_text(json.dumps(d))
PY
    systemctl --user start ayusos-update-notifier.service
    echo SNOOZE_VERIFIED ;;
 notifier-ready)
    sha256sum /etc/apt/preferences.d/ayusos-release >"$HOME/pin.sha"
    test "$(dpkg-query -W -f='${Version}' ayusos-release)" = 2.0
    test "$(dpkg-query -W -f='${Version}' ayusos-control-center)" = 2.0.0
    curl -fsS "$base/extension.deb" -o /tmp/extension.deb
    root dpkg -i /tmp/extension.deb
    test "$(dpkg-query -W -f='${Version}' ayusos-control-center)" = 2.0.1
    test "$(dpkg-query -W -f='${Version}' ayusos-release)" = 2.0
    root systemctl is-enabled ayusos-release-refresh.timer
    echo CANDIDATE_EXTENSION_INSTALLED ;;
 notifier-candidate)
    test "$(dpkg-query -W -f='${Version}' ayusos-release)" = 2.0
    systemctl --user is-active graphical-session.target
    systemctl --user is-active ayusos-update-notifier.timer
    systemctl --user is-active ayusos-update-notifier.path
    root systemctl is-active ayusos-release-refresh.timer
    root systemctl start ayusos-release-refresh.service
    apt-cache policy ayusos-release | tee /tmp/release-policy
    grep -Eq 'Candidate: \(none\)$' /tmp/release-policy
    grep -Eq '2\.0\.1 +(-1)$' /tmp/release-policy
    sha256sum -c "$HOME/pin.sha"
    python3 - <<'PY'
import apt
for v in apt.Cache()['ayusos-release'].versions:
    print(v.version, v.uris, [(o.origin,o.trusted,o.archive) for o in v.origins])
PY
    root flock /run/aio-debian-gui/maintenance.lock /usr/bin/python3 -I /usr/lib/aio-debian-gui/extensions/ayusos/aio-run ayusos_refresh | grep -F 'otra operación'
    for i in {1..30}; do
        if test -f "$HOME/.local/state/ayusos/update-notifier.json"; then break; fi
        sleep 1
    done
    ls -l /usr/lib/ayusos/
    journalctl --user -b -u ayusos-update-notifier.service --no-pager | tail -35
    state="$HOME/.local/state/ayusos/update-notifier.json"
    test -f /run/ayusos-release-refreshed
    test -x /usr/lib/ayusos/actualizar-terminal
    ls -l /usr/lib/ayusos/
    if [[ ! -f "$state" ]]; then systemctl --user start ayusos-update-notifier.service; journalctl --user -b -u ayusos-update-notifier.service --no-pager | tail -15; exit 1; fi
    sha256sum "$state" >/tmp/notice.sha
    systemctl --user start ayusos-update-notifier.service
    sha256sum -c /tmp/notice.sha
    python3 -c 'import json,pathlib; assert json.loads((pathlib.Path.home()/".local/state/ayusos/update-notifier.json").read_text())["version"]=="2.0.1"'
    test "$(dpkg-query -W -f='${Version}' ayusos-release)" = 2.0
    echo CHECK_ONLY_SIGNED_NOTIFICATION_SENT ;;
 notifier-done)
    sha256sum -c "$HOME/pin.sha"
    test "$(dpkg-query -W -f='${Version}' ayusos-release)" = 2.0.1
    grep -Fxq 'AYUSOS_VERSION="2.0.1"' /etc/ayusos-release
    root cmp /etc/libreoffice/registry/main.xcd /usr/lib/libreoffice/share/.registry/main.xcd
    test "$(dpkg-query -W -f='${Version}' ayusos-control-center)" = 2.0.1
    root dpkg --audit
    echo ACTUAL_APT_UPDATE_FROM_NOTIFICATION_VERIFIED ;;
esac
