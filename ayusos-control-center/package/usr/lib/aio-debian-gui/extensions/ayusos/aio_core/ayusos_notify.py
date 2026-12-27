"""Aviso de actualización del sistema en la sesión GNOME instalada.

Consulta únicamente los índices APT ya actualizados por APT (sin elevar
privilegios, refrescar por separado ni instalar nada en segundo plano).
La acción del aviso abre el mismo actualizador seguro que el Centro de
Control: revalida en el momento del clic y conserva su simulación,
autorización, bloqueo y confirmación de instantánea.
"""
from dataclasses import dataclass
from functools import cmp_to_key
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from . import ayusos_update, ayusos_archive

APP_ID = "org.ayusos.UpdateNotifier"
NOTICE_ID = "ayusos-system-update"
REMIND_SECONDS = 24 * 60 * 60
SNOOZE_SECONDS = 6 * 60 * 60
UPDATE_EXEC = Path("/usr/lib/ayusos/actualizar-terminal")


@dataclass(frozen=True)
class Candidate:
    current: str
    version: str


def installed_session():
    # A notification is never useful on the installation medium (nor as root).
    try:
        return (os.geteuid() != 0 and ayusos_update.AYUSOS_RELEASE_PATH.is_file()
                and not Path("/run/live/medium").is_dir()
                and "boot=live" not in Path("/proc/cmdline").read_text().split())
    except OSError:
        return False


def query_candidate():
    """Return a trusted APT candidate, respect holds/pinning, or raise on error."""
    if not installed_session():
        return None
    if not (ayusos_update.AYUSOS_REPO_SOURCES.is_file() and ayusos_update.AYUSOS_KEYRING.is_file()):
        raise RuntimeError("No está disponible el canal firmado de AyusOS.")
    import apt
    import apt_pkg

    with ayusos_update.AYUSOS_REPO_SOURCES.open() as stream:
        entries = [dict(entry) for entry in apt_pkg.TagFile(stream)]
    if (len(entries) != 1
            or entries[0].get("Signed-By") != str(ayusos_update.AYUSOS_KEYRING)
            or entries[0].get("URIs") != ayusos_archive.NEW_URI
            or entries[0].get("Types") != "deb"
            or entries[0].get("Suites") != "./"
            or entries[0].get("Enabled", "yes").lower() != "yes"
            or any(name.lower() in ("trusted", "allow-insecure", "allow-downgrade-to-insecure")
                   for name in entries[0])):
        raise RuntimeError("Configuración del canal APT de AyusOS no válida.")
    cache = apt.Cache()
    pkg = cache["ayusos-release"]
    if pkg.installed is None:
        return None
    # The distribution deliberately pins its release to -1. Normal APT
    # upgrades must not install it. Like check_updates(), enumerate versions.
    trusted = []
    for version in pkg.versions:
        origins = [origin for origin in version.origins if origin.archive != "now"]
        if not origins or not all(o.trusted and o.origin == "AyusOS" for o in origins):
            continue
        urls = list(version.uris)
        if urls and all(url.startswith(ayusos_archive.NEW_URI) for url in urls):
            trusted.append(version.version)
    if not trusted:
        raise RuntimeError("No hay versiones verificadas del canal oficial de AyusOS.")
    latest = max(trusted, key=cmp_to_key(apt_pkg.version_compare))
    if apt_pkg.version_compare(latest, pkg.installed.version) <= 0:
        return None
    status = subprocess.run(
        ["/usr/bin/dpkg-query", "-W", "-f=${db:Status-Want}", "ayusos-release"],
        capture_output=True, text=True, timeout=10,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
    )
    if status.returncode or status.stdout.strip() not in ("install", "hold"):
        raise RuntimeError("No se pudo consultar la retención del paquete.")
    if status.stdout.strip() == "hold":
        return None
    return Candidate(pkg.installed.version, latest)


def state_path():
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return root / "ayusos" / "update-notifier.json"


def load_state(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict) and isinstance(value.get("version"), str) and isinstance(value.get("until"), (int, float)):
            return value
    except (OSError, ValueError):
        pass
    return {}


def save_state(path, version, until):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".update-notifier-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"version": version, "until": until}, stream)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class UpdateNotifier(Gio.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.set_inactivity_timeout(1000)

    def do_startup(self):
        Gio.Application.do_startup(self)
        for name, callback in (("install", self.install), ("later", self.later)):
            action = Gio.SimpleAction.new(name, GLib.VariantType.new("s"))
            action.connect("activate", callback)
            self.add_action(action)

    def do_activate(self):
        self.check()

    def candidate(self):
        try:
            return True, query_candidate()
        except (OSError, KeyError, ValueError, RuntimeError, ImportError, SystemError, subprocess.SubprocessError) as exc:
            logging.warning("No se pudo consultar AyusOS: %s", exc)
            return False, None

    def check(self, force=False):
        if not installed_session():
            return
        ok, candidate = self.candidate()
        if not ok:
            # Una consulta incompleta no equivale a «actualizado».
            return
        path = state_path()
        if candidate is None:
            self.withdraw_notification(NOTICE_ID)
            path.unlink(missing_ok=True)
            return
        now = time.time()
        state = load_state(path)
        # Gracefully recover after a clock correction or corrupt local state.
        if (not force and state.get("version") == candidate.version
                and now < state.get("until", 0) <= now + REMIND_SECONDS):
            return
        notice = Gio.Notification.new("Actualización de AyusOS disponible")
        notice.set_body(f"AyusOS {candidate.version} está disponible. "
                        f"Tienes la versión {candidate.current}.")
        notice.set_icon(Gio.ThemedIcon.new("ayusos-control-center"))
        notice.set_priority(Gio.NotificationPriority.HIGH)
        target = GLib.Variant("s", candidate.version)
        install_action = Gio.Action.print_detailed_name("app.install", target)
        later_action = Gio.Action.print_detailed_name("app.later", target)
        notice.add_button("Instalar actualización", install_action)
        notice.add_button("Más tarde", later_action)
        notice.set_default_action(install_action)
        self.send_notification(NOTICE_ID, notice)
        save_state(path, candidate.version, now + REMIND_SECONDS)

    def install(self, _action, parameter):
        ok, candidate = self.candidate()
        if not ok:
            self.message("No se ha podido comprobar la actualización", "Inténtalo cuando vuelva a estar disponible el canal APT.")
            return
        if candidate is None:
            self.withdraw_notification(NOTICE_ID)
            state_path().unlink(missing_ok=True)
            return
        if candidate.version != parameter.get_string():
            self.check(force=True)
            return
        # The old candidate may be superseded after the click: the normal
        # updater refreshes indices and displays the actual plan for review.
        # It requires the user to confirm; this process is never privileged.
        if not UPDATE_EXEC.is_file():
            self.message("No se ha podido abrir el actualizador", "Comprueba la instalación de AyusOS.")
            return
        try:
            subprocess.Popen(["/usr/bin/gnome-terminal", "--title", "Actualizar AyusOS", "--", str(UPDATE_EXEC)], start_new_session=True)
        except OSError as exc:
            logging.warning("No se pudo abrir el actualizador: %s", exc)
            self.message("No se ha podido abrir el actualizador", "Puedes abrir Actualizar AyusOS desde el menú.")
            return
        self.withdraw_notification(NOTICE_ID)
        # Do not mark as installed: if cancelled or failed, remind later.
        save_state(state_path(), candidate.version, time.time() + SNOOZE_SECONDS)

    def later(self, _action, parameter):
        ok, candidate = self.candidate()
        if ok and candidate is not None and candidate.version == parameter.get_string():
            save_state(state_path(), candidate.version, time.time() + SNOOZE_SECONDS)
            self.withdraw_notification(NOTICE_ID)
        elif ok and candidate is None:
            self.withdraw_notification(NOTICE_ID)
        elif ok:
            self.check(force=True)

    def message(self, title, body):
        notice = Gio.Notification.new(title)
        notice.set_body(body)
        self.send_notification("ayusos-update-result", notice)


if __name__ == "__main__":
    if not installed_session():
        raise SystemExit(0)
    raise SystemExit(UpdateNotifier().run(sys.argv))
