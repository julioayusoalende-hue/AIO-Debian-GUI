"""Migrate the official AyusOS APT channel through the trusted AiO package.

This runs at package configuration, never at login. Keep the original keyring
path because the updater already installed on AyusOS validates that path.
"""
import os
import stat
import tempfile
from pathlib import Path

REPOSITORY = "https://raw.githubusercontent.com/julioayusoalende-hue/AyusOS-Linux/"
NEW_URI = REPOSITORY + "refs/heads/apt-stable-v3/"
KEYRING = "/usr/share/keyrings/ayusos-archive.gpg"
NEW_KEY = "/usr/share/keyrings/ayusos-archive-2026-v3.gpg"
KNOWN_URIS = {REPOSITORY + prefix + channel + "/"
              for prefix in ("", "refs/heads/")
              for channel in ("apt-stable", "apt-stable-v2", "apt-stable-v3")}


def checked(path, required=True, legacy=False):
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError("La migración no sigue enlaces simbólicos.")
    if not path.exists():
        if required:
            raise ValueError("Falta un archivo del canal oficial de AyusOS.")
        return False
    info = path.stat()
    # Archive-keyring 2.0 shipped the official source with mode 0664.
    # Accept only that historical mode with the installer's owner AND group;
    # repair it after validating the entire official source and all inputs.
    historical_mode = (legacy and stat.S_IMODE(info.st_mode) == 0o664
                       and info.st_gid == os.getegid())
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or (info.st_mode & 0o022 and not historical_mode) or info.st_size > 1024 * 1024):
        raise ValueError(f"Permisos o tamaño no válidos en el canal de AyusOS: {path}")
    return True


def write(path, contents, mode=0o644):
    checked(path, required=False)
    fd, pending = tempfile.mkstemp(prefix=".ayusos-archive-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(contents)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        os.replace(pending, path)
    finally:
        Path(pending).unlink(missing_ok=True)


def preserve(path, contents):
    backup = path.with_name(path.name + ".pre-v3")
    if not checked(backup, required=False):
        write(backup, contents, 0o600)


def migrate(root=Path("/")):
    identity = root / "etc/ayusos-release"
    if not checked(identity, required=False, legacy=True) or 'NAME="AyusOS Linux"' not in identity.read_text():
        return False
    source = root / "etc/apt/sources.list.d/ayusos.sources"
    if not checked(source, required=False, legacy=True):
        return False
    previous = source.read_bytes()
    fields = {}
    for line in previous.decode("utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, separator, value = line.partition(":")
        name = name.lower()
        if (not separator or name in fields or line[0].isspace()
                or name in ("trusted", "allow-insecure", "allow-downgrade-to-insecure")):
            raise ValueError("El canal personalizado no se migra automáticamente.")
        fields[name] = value.strip()
    if (fields.get("uris") not in KNOWN_URIS or fields.get("types") != "deb"
            or fields.get("suites") != "./" or fields.get("signed-by") != KEYRING
            or fields.get("components", "")):
        raise ValueError("El canal personalizado no se migra automáticamente.")
    path = root / KEYRING.lstrip("/")
    new_path = root / NEW_KEY.lstrip("/")
    checked(path, legacy=True)
    checked(new_path)
    old_key, new_key = path.read_bytes(), new_path.read_bytes()
    if not old_key or not new_key:
        raise ValueError("El llavero de AyusOS está vacío.")
    for legacy_path in (identity, source, path):
        if stat.S_IMODE(legacy_path.stat().st_mode) == 0o664:
            os.chmod(legacy_path, 0o644, follow_symlinks=False)
    # Concatenating exported OpenPGP public keys retains the former trust keys.
    # Never import or export private keys on the user's computer.
    if new_key not in old_key:
        preserve(path, old_key)
        write(path, old_key + new_key)
    if fields["uris"] == NEW_URI:
        return False
    preserve(source, previous)
    content = "Types: deb\nURIs: " + NEW_URI + "\nSuites: ./\nSigned-By: " + KEYRING + "\n"
    for name, value in fields.items():
        if name not in ("types", "uris", "suites", "signed-by", "components"):
            content += name + ": " + value + "\n"
    write(source, content.encode("utf-8"))
    return True


if __name__ == "__main__":
    if os.geteuid() != 0:
        raise SystemExit("La migración del canal requiere los permisos del instalador de paquetes.")
    try:
        if migrate():
            print("Canal oficial de AyusOS migrado a v3 mediante el paquete firmado de AiO.")
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
