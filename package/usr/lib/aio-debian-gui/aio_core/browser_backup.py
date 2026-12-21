"""Encrypted, selective browser backups; no cookies, sessions or login keyrings."""
import fcntl
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
import zipfile
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import browser_secrets

LIMIT = 256 * 1024 * 1024
FIREFOX = {"bookmarks": ("places.sqlite", "favicons.sqlite"),
           "passwords": ("logins.json", "key4.db")}
CHROMIUM = {"bookmarks": ("Bookmarks", "Bookmarks.bak"),
            "passwords": ("Login Data", "Login Data For Account")}
SQLITE_FILES = {*FIREFOX["bookmarks"], "key4.db", *CHROMIUM["passwords"]}
SQLITE_SIDECARS = ("-wal", "-shm", "-journal")
APPLICATIONS = {"chrome": "chrome", "chromium": "chromium", "brave": "brave"}
LABELS = {"chrome": "Google Chrome", "chromium": "Chromium", "brave": "Brave", "firefox": "Firefox"}


@dataclass(frozen=True)
class Profile:
    browser: str
    root: Path
    path: Path
    label: str


def safe(path):
    path = Path(path).absolute()
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError("No se admiten enlaces simbólicos en los archivos del navegador.")
    return path


def discover(home=None, config=None):
    home = Path(home or Path.home())
    config = Path(config or os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    roots = [
        ("chrome", config / "google-chrome", ""),
        ("chromium", config / "chromium", ""),
        ("brave", config / "BraveSoftware/Brave-Browser", ""),
        ("firefox", home / ".mozilla/firefox", ""),
        ("firefox", home / "snap/firefox/common/.mozilla/firefox", "Snap"),
        ("chromium", home / "snap/chromium/common/chromium", "Snap"),
        ("chrome", home / ".var/app/com.google.Chrome/config/google-chrome", "Flatpak"),
        ("chromium", home / ".var/app/org.chromium.Chromium/config/chromium", "Flatpak"),
        ("brave", home / ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser", "Flatpak"),
        ("firefox", home / ".var/app/org.mozilla.firefox/.mozilla/firefox", "Flatpak"),
    ]
    result = []
    for browser, root, kind in roots:
        try:
            safe(root)
            children = sorted(root.iterdir()) if root.is_dir() else []
            for path in children:
                if path.is_symlink() or not path.is_dir():
                    continue
                if browser == "firefox":
                    found = (path / "prefs.js").is_file() or (path / "places.sqlite").is_file()
                else:
                    found = path.name == "Default" or path.name.startswith("Profile ")
                if found:
                    result.append(Profile(browser, root, path,
                                          f"{LABELS[browser]} · {path.name}" + (f" ({kind})" if kind else "")))
        except (OSError, ValueError):
            continue
    return result


def fields(profile, components):
    if (not components or any(not isinstance(item, str) or item not in ("bookmarks", "passwords") for item in components)
            or len(set(components)) != len(components)):
        raise ValueError("Selecciona marcadores, contraseñas o ambos.")
    mapping = FIREFOX if profile.browser == "firefox" else CHROMIUM
    return {name for item in components for name in mapping[item]}


def ensure_closed(profile):
    safe(profile.path)
    # Chromium's singleton lock is a symlink; do not follow it or copy it.
    singleton = profile.root / "SingletonLock"
    if singleton.exists() or singleton.is_symlink():
        raise ValueError("Cierra completamente el navegador antes de copiar o restaurar su perfil.")
    names = ({"firefox", "firefox-bin", "firefox-esr", "firefox-esr-bin"} if profile.browser == "firefox" else
             {"chrome", "chromium", "chromium-browse", "brave", "brave-browser"})
    for process in Path("/proc").glob("[0-9]*/comm"):
        try:
            if process.stat().st_uid == os.getuid() and process.read_text().strip() in names:
                raise ValueError("Cierra completamente el navegador antes de copiar o restaurar su perfil.")
        except (OSError, UnicodeError):
            continue
    lock = profile.path / ".parentlock"
    if lock.exists():
        descriptor = os.open(safe(lock), os.O_RDWR | os.O_NOFOLLOW)
        try:
            fcntl.lockf(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Cierra Firefox antes de copiar o restaurar su perfil.") from exc
        finally:
            os.close(descriptor)


def bounded_read(path, limit=LIMIT):
    path = safe(path)
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("El perfil contiene un archivo no válido.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("La copia del navegador supera el tamaño permitido.")
    return data


def sqlite_sidecars(path):
    return [sidecar for suffix in SQLITE_SIDECARS
            if (sidecar := safe(path.with_name(path.name + suffix))).exists()]


def snapshot_sqlite(path, sidecars, limit):
    # SQLite can recover the copy without writing to the original browser profile.
    # The shared-memory index is transient and SQLite rebuilds it from the WAL.
    with tempfile.TemporaryDirectory(prefix="aio-browser-sqlite-") as directory:
        staged = Path(directory) / path.name
        remaining = limit
        for source in (path, *sidecars):
            if source.name == path.name + "-shm":
                continue
            remaining -= (staged.parent / source.name).write_bytes(bounded_read(source, remaining))
        deadline = time.monotonic() + 5
        try:
            with closing(sqlite3.connect(staged, timeout=1)) as source, \
                 closing(sqlite3.connect(":memory:")) as target:
                source.execute("PRAGMA trusted_schema=OFF")
                page_size = source.execute("PRAGMA page_size").fetchone()[0]

                def check_size(_status, _remaining, total):
                    if page_size * total > limit:
                        raise ValueError("La copia del navegador supera el tamaño permitido.")
                    if time.monotonic() > deadline:
                        raise ValueError("La base de datos del navegador tardó demasiado en copiarse.")

                source.backup(target, pages=128, progress=check_size)
                return target.serialize()
        except sqlite3.Error as exc:
            raise ValueError(f"No se pudo leer la base de datos del navegador «{path.name}».") from exc


def snapshot(profile, components):
    ensure_closed(profile)
    result = {}
    remaining = LIMIT
    for name in sorted(fields(profile, components)):
        path = safe(profile.path / name)
        if path.exists():
            sidecars = sqlite_sidecars(path) if name in SQLITE_FILES else []
            data = snapshot_sqlite(path, sidecars, remaining) if sidecars else bounded_read(path, remaining)
            result[name] = data
            remaining -= len(data)
    if profile.browser == "firefox" and "passwords" in components:
        if "logins.json" in result and "key4.db" not in result:
            raise ValueError("Falta la clave de Firefox (key4.db); no se pueden copiar las contraseñas.")
    return result


def has_passwords(files):
    for name in CHROMIUM["passwords"]:
        data = files.get(name)
        if data:
            if len(data) < 100 or data[:16] != b"SQLite format 3\x00":
                raise ValueError("La base de datos de contraseñas no es válida.")
            # A closed, checkpointed WAL database can be examined in memory by
            # disabling its WAL header. The saved database itself is unchanged.
            with closing(sqlite3.connect(":memory:")) as connection:
                connection.deserialize(data[:18] + b"\x01\x01" + data[20:])
                connection.execute("PRAGMA trusted_schema=OFF")
                connection.execute("PRAGMA query_only=ON")
                if connection.execute("SELECT 1 FROM logins WHERE length(password_value) > 0 LIMIT 1").fetchone():
                    return True
    return False


def transform(data, password, decrypt=False):
    if (not isinstance(password, str) or len(password) < 8 or "\n" in password or "\0" in password
            or len(password.encode("utf-8")) > 4095):
        raise ValueError("Usa una contraseña de copia de al menos 8 caracteres, sin saltos de línea.")
    if not shutil.which("gpg"):
        raise ValueError("Instala gnupg para cifrar o abrir las copias del navegador.")
    reader, writer = os.pipe()
    try:
        os.write(writer, password.encode("utf-8") + b"\n")
        os.close(writer)
        writer = None
        args = ["gpg", "--no-options", "--batch", "--yes", "--no-symkey-cache",
                "--pinentry-mode", "loopback", "--passphrase-fd", str(reader),
                "--max-output", str(LIMIT + 65536), "--output", "-"]
        args += ["--decrypt"] if decrypt else ["--symmetric", "--cipher-algo", "AES256", "--compress-algo", "none"]
        result = subprocess.run(args, input=data, pass_fds=(reader,), capture_output=True, timeout=180)
    finally:
        os.close(reader)
        if writer is not None:
            os.close(writer)
    if result.returncode:
        raise ValueError("No se pudo abrir la copia: contraseña incorrecta o archivo dañado." if decrypt
                         else "No se pudo cifrar la copia del navegador.")
    if len(result.stdout) > LIMIT + 65536:
        raise ValueError("La copia supera el tamaño permitido.")
    return result.stdout


def save(path, meta, files, password):
    validate(meta, files)
    path = safe(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.BytesIO() as buffer:
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(meta))
            for name, data in sorted(files.items()):
                archive.writestr("files/" + name, data)
        encrypted = transform(buffer.getvalue(), password)
    descriptor, name = tempfile.mkstemp(prefix=".aio-browser-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encrypted)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def validate(meta, files):
    if (not isinstance(meta, dict) or meta.get("format") != "aio-browser-1"
            or meta.get("browser") not in LABELS or not isinstance(meta.get("components"), list)):
        raise ValueError("Formato de copia del navegador no válido.")
    profile = Profile(meta["browser"], Path("/"), Path("/"), "")
    allowed = fields(profile, meta["components"])
    if (not isinstance(files, dict) or set(files) - allowed
            or any(not isinstance(data, bytes) for data in files.values())
            or sum(map(len, files.values())) > LIMIT):
        raise ValueError("La copia contiene archivos inesperados o supera el tamaño permitido.")
    keys = meta.get("keys", [])
    if profile.browser == "firefox":
        if keys or ("logins.json" in files and "key4.db" not in files):
            raise ValueError("La copia de las claves de Firefox no es válida.")
    else:
        browser_secrets.validate(keys, APPLICATIONS[profile.browser])
        if "passwords" not in meta["components"] and keys:
            raise ValueError("La copia incluye claves sin contraseñas.")
    if not isinstance(meta.get("os_crypt", {}), dict):
        raise ValueError("La configuración de cifrado del navegador no es válida.")
    if len(json.dumps(meta).encode("utf-8")) > 65536:
        raise ValueError("Los metadatos de la copia superan el tamaño permitido.")


def read(path, password):
    source = safe(path)
    if source.stat().st_size > LIMIT + 65536:
        raise ValueError("La copia supera el tamaño permitido.")
    with io.BytesIO(transform(bounded_read(source, LIMIT + 65536), password, decrypt=True)) as buffer:
        with zipfile.ZipFile(buffer) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if (len(entries) > 10 or len(set(names)) != len(names)
                    or sum(entry.file_size for entry in entries) > LIMIT + 65536
                    or archive.getinfo("manifest.json").file_size > 65536):
                raise ValueError("La copia contiene archivos duplicados o supera el tamaño permitido.")
            meta = json.loads(archive.read("manifest.json"))
            files = {}
            for entry in entries:
                if entry.filename == "manifest.json":
                    continue
                if (not entry.filename.startswith("files/") or entry.is_dir()
                        or stat.S_ISLNK(entry.external_attr >> 16)):
                    raise ValueError("La copia contiene una entrada no válida.")
                files[entry.filename[6:]] = archive.read(entry)
    validate(meta, files)
    return meta, files


def os_crypt(profile):
    path = safe(profile.root / "Local State")
    if not path.exists():
        return {}
    data = json.loads(bounded_read(path))
    result = data.get("os_crypt", {})
    if not isinstance(result, dict):
        raise ValueError("La configuración de cifrado del navegador no es válida.")
    return result


def capture(profile, components, secrets_factory=browser_secrets.SecretService):
    files = snapshot(profile, components)
    meta = {"format": "aio-browser-1", "browser": profile.browser,
            "profile": profile.path.name, "components": list(components), "keys": []}
    if profile.browser != "firefox" and "passwords" in components:
        with secrets_factory() as service:
            meta["keys"] = service.export(APPLICATIONS[profile.browser])
        meta["os_crypt"] = os_crypt(profile)
        if has_passwords(files) and not meta["keys"]:
            raise ValueError("No se encontró la clave del navegador en Secret Service. Desbloquea su llavero. "
                             "Los llaveros KWallet sin Secret Service no son compatibles; puedes copiar solo los marcadores.")
    validate(meta, files)
    return meta, files


@contextmanager
def operation_lock(profile):
    # One operation per browser user-data root, shared by all its profiles.
    safe(profile.root)
    descriptor = os.open(profile.root / ".aio-browser-backup.lock",
                         os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def backup(profile, components, path, password, secrets_factory=browser_secrets.SecretService):
    with operation_lock(profile):
        meta, files = capture(profile, components, secrets_factory)
        if not files:
            raise ValueError("El perfil no contiene los datos seleccionados.")
        save(path, meta, files, password)
    return path


def write_file(path, data):
    path = safe(path)
    descriptor, name = tempfile.mkstemp(prefix=".aio-browser-restore-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def check_other_profiles(profile, incoming, existing, changing_state=False):
    if incoming == existing and not changing_state:
        return
    candidates = {item.path for item in discover() if item.browser == profile.browser}
    candidates.update(profile.root.iterdir())
    for child in candidates:
        if child == profile.path or child.is_symlink() or not child.is_dir():
            continue
        if child.name == "Default" or child.name.startswith("Profile "):
            if any((child / name).exists() for name in CHROMIUM["passwords"]):
                raise ValueError("La clave del navegador es compartida por otros perfiles. "
                                 "Restaurar esta clave podría impedirles leer sus contraseñas. "
                                 "Usa una instalación sin otros perfiles o restaura solo los marcadores.")


def settle_restore_databases(profile, names):
    # SQLite must finish the previous transactions before the main file is replaced.
    # Changing the journal mode also lets SQLite remove its own WAL and shared index.
    for name in sorted(names & SQLITE_FILES):
        path = safe(profile.path / name)
        if not sqlite_sidecars(path):
            continue
        error = f"No se pudo preparar «{name}» para restaurarla. Se conserva la copia de recuperación."
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=1)) as connection:
                connection.execute("PRAGMA trusted_schema=OFF")
                mode = connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
        except sqlite3.Error as exc:
            raise ValueError(error) from exc
        remaining = sqlite_sidecars(path)
        if mode != "delete" or any(
            not stat.S_ISREG(info.st_mode) or info.st_size
            for info in (sidecar.stat() for sidecar in remaining)
        ):
            raise ValueError(error)
        # A database already in DELETE mode can retain empty files from an earlier run.
        for sidecar in remaining:
            sidecar.unlink()


def restore(profile, meta, files, components, password, recovery_dir,
            secrets_factory=browser_secrets.SecretService):
    validate(meta, files)
    if meta["browser"] != profile.browser or not set(components) <= set(meta["components"]):
        raise ValueError("La copia no corresponde al navegador o a los datos seleccionados.")
    wanted = fields(profile, components)
    files = {name: data for name, data in files.items() if name in wanted}
    with operation_lock(profile):
        before_meta, before = capture(profile, components, secrets_factory)
        keys = meta.get("keys", []) if "passwords" in components else []
        application = APPLICATIONS.get(profile.browser)
        if application and "passwords" in components:
            if has_passwords(files) and not keys:
                raise ValueError("La copia no incluye la clave necesaria para recuperar las contraseñas.")
            check_other_profiles(profile, keys, before_meta["keys"],
                                 meta.get("os_crypt", {}) != before_meta.get("os_crypt", {}))
        recovery = Path(recovery_dir) / ("navegador-anterior-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".gpg")
        save(recovery, before_meta, before, password)
        local_state = safe(profile.root / "Local State") if application and "passwords" in components else None
        local_before = bounded_read(local_state) if local_state and local_state.exists() else None
        new_state = None
        if local_state:
            state = json.loads(local_before) if local_before else {}
            if not isinstance(state, dict):
                raise ValueError("Local State no es válido.")
            if meta.get("os_crypt"):
                state["os_crypt"] = meta["os_crypt"]
            else:
                state.pop("os_crypt", None)
            new_state = json.dumps(state).encode("utf-8")
        ensure_closed(profile)
        settle_restore_databases(profile, wanted)
        ensure_closed(profile)
        changed, touched_keys = [], False
        try:
            if application and keys:
                touched_keys = True
                with secrets_factory() as service:
                    service.import_keys(application, keys)
                    incoming_attrs = [item["attributes"] for item in keys]
                    obsolete = [item for item in before_meta["keys"] if item["attributes"] not in incoming_attrs]
                    if obsolete:
                        service.remove_keys(application, obsolete)
            for name in sorted(wanted):
                target = safe(profile.path / name)
                changed.append(name)
                if name in files:
                    write_file(target, files[name])
                else:
                    target.unlink(missing_ok=True)
            if local_state:
                write_file(local_state, new_state)
        except Exception as exc:
            failed = False
            for name in reversed(changed):
                try:
                    target = safe(profile.path / name)
                    if name in before:
                        write_file(target, before[name])
                    else:
                        target.unlink(missing_ok=True)
                except OSError:
                    failed = True
            try:
                if local_state:
                    if local_before is not None:
                        write_file(local_state, local_before)
                    else:
                        local_state.unlink(missing_ok=True)
                if touched_keys:
                    with secrets_factory() as service:
                        old_attrs = [item["attributes"] for item in before_meta["keys"]]
                        service.remove_keys(application, [item for item in keys if item["attributes"] not in old_attrs])
                        if before_meta["keys"]:
                            service.import_keys(application, before_meta["keys"])
            except Exception:
                failed = True
            if failed:
                raise RuntimeError(f"No se pudo completar la reversión. Copia de recuperación: {recovery}") from exc
            raise RuntimeError(f"Restauración cancelada; se recuperó el estado anterior. Copia: {recovery}") from exc
    return recovery
