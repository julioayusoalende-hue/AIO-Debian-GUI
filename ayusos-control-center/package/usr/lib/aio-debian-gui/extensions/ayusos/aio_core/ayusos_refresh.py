"""Refresh only the official AyusOS APT list, with no install operation.

This uses APT's normal signatures and list lock, and the same maintenance
lock as AiO. The independent small refresh covers systems without apt-daily
list updates enabled; it does not change APT periodic settings or remove
other repositories' lists. No user-supplied arguments are accepted.
"""
import fcntl
import os
from pathlib import Path
import stat
import subprocess
import sys

from . import ayusos_archive

SOURCE = Path("/etc/apt/sources.list.d/ayusos.sources")
KEYRING = Path(ayusos_archive.KEYRING)
LOCK_DIR = Path("/run/aio-debian-gui")
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}


def source_is_official(source=SOURCE, keyring=KEYRING):
    import apt_pkg

    for p in (source, keyring):
        try:
            info = p.lstat()
        except OSError:
            return False
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            return False
    try:
        with source.open() as stream:
            entries = [dict(entry) for entry in apt_pkg.TagFile(stream)]
    except (OSError, ValueError, SystemError):
        return False
    if len(entries) != 1:
        return False
    fields = entries[0]
    return (fields.get("Types") == "deb"
            and fields.get("URIs") == ayusos_archive.NEW_URI
            and fields.get("Suites") == "./"
            and fields.get("Signed-By") == str(keyring)
            and fields.get("Enabled", "yes").lower() == "yes"
            and not any(k.lower() in ("trusted", "allow-insecure", "allow-downgrade-to-insecure") for k in fields))


def command():
    return [
        "/usr/bin/apt-get",
        "-o", "Dir::Etc::sourcelist=" + str(SOURCE),
        "-o", "Dir::Etc::sourceparts=-",
        "-o", "APT::Get::List-Cleanup=false",
        "-o", "APT::Update::Error-Mode=any",
        "-o", "Acquire::AllowInsecureRepositories=false",
        "-o", "Acquire::AllowDowngradeToInsecureRepositories=false",
        "-o", "APT::Get::AllowUnauthenticated=false",
        "-o", "Acquire::Retries=2",
        "-o", "Acquire::https::Timeout=30",
        "update",
    ]


def main():
    if os.geteuid() != 0 or len(sys.argv) != 1:
        return 2
    if (not Path("/etc/ayusos-release").is_file()
            or Path("/run/live/medium").is_dir()
            or "boot=live" in Path("/proc/cmdline").read_text().split()):
        return 0
    if not source_is_official():
        print("No se comprueba: el canal oficial de AyusOS no está configurado.")
        return 0
    LOCK_DIR.mkdir(mode=0o755, exist_ok=True)
    directory = os.open(LOCK_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise RuntimeError("Directorio de bloqueo inseguro.")
        fd = os.open("maintenance.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(fd, "r+") as lock:
        info = os.fstat(lock.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077 or info.st_nlink != 1:
            raise RuntimeError("Bloqueo de mantenimiento inseguro.")
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Hay otra operación de mantenimiento; se volverá a comprobar.")
            return 0
        # The normal apt list lock also protects against concurrent apt-daily.
        result = subprocess.run(command(), check=False, env=ENV, timeout=180)
        if result.returncode == 0:
            # APT may have triggered the directory watch before committing its lists.
            Path("/run/ayusos-release-refreshed").write_text("ok\n", encoding="ascii")
        return result.returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"No se pudo comprobar el canal de AyusOS: {exc}")
        raise SystemExit(1)
