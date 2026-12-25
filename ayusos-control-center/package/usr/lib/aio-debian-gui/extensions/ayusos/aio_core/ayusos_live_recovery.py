"""Read-only discovery and explicitly targeted Btrfs recovery from AyusOS Live."""
import contextlib
import fcntl
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

from aio_core.constants import comando_host

UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
SNAPSHOT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}")
DEVNO = re.compile(r"[0-9]+:[0-9]+")
DEVICE_TYPES = {"disk", "part", "crypt", "lvm"}
MAX_TARGETS = 32
MAX_SNAPSHOTS = 512


def is_live_session(cmdline="/proc/cmdline"):
    try:
        return "boot=live" in Path(cmdline).read_text(encoding="utf-8").split()
    except OSError:
        return False


def _run(*args, timeout=30):
    proc = subprocess.run(comando_host(*args), capture_output=True, text=True,
                          timeout=timeout, stdin=subprocess.DEVNULL,
                          env={**os.environ, "LC_ALL": "C"})
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout).strip() or f"Error: {args[0]}")
    return proc.stdout


@contextlib.contextmanager
def _exclusive():
    # The lock is in the Live system, never on a candidate disk.
    fd = os.open("/run/lock/ayusos-recovery-live.lock",
                 os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode) or os.fstat(fd).st_uid != 0:
            raise RuntimeError("Bloqueo de recuperación no válido.")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Hay otra operación de recuperación en curso.") from exc
        yield
    finally:
        os.close(fd)


def _clean_text(value, limit=200):
    return "".join(c for c in str(value or "") if c.isprintable())[:limit]


def _devices():
    """Enumerate local Btrfs block nodes; ambiguous or mounted targets are rejected."""
    out = _run("lsblk", "--json", "--list", "--paths", "--bytes",
               "--output", "PATH,TYPE,FSTYPE,UUID,RO,MOUNTPOINTS,MAJ:MIN,SIZE,LABEL")
    raw = json.loads(out).get("blockdevices")
    if not isinstance(raw, list):
        raise RuntimeError("No se pudo identificar la lista de discos.")
    result, errors = [], []
    uuids = {}
    for item in raw:
        if not isinstance(item, dict) or item.get("fstype") != "btrfs":
            continue
        uuid = str(item.get("uuid") or "").lower()
        if UUID.fullmatch(uuid):
            uuids[uuid] = uuids.get(uuid, 0) + 1
    for item in raw:
        if not isinstance(item, dict) or item.get("fstype") != "btrfs":
            continue
        uuid = str(item.get("uuid") or "").lower()
        path = str(item.get("path") or "")
        if item.get("type") not in DEVICE_TYPES or not UUID.fullmatch(uuid):
            continue
        if uuids[uuid] != 1:
            errors.append(f"{uuid}: UUID repetido o Btrfs multidispositivo; no se selecciona automáticamente.")
            continue
        if item.get("ro") not in (False, 0, "0"):
            errors.append(f"{uuid}: dispositivo protegido contra escritura.")
            continue
        mounts = item.get("mountpoints")
        if not isinstance(mounts, list) or any(m is not None and m != "" for m in mounts):
            errors.append(f"{uuid}: dispositivo montado; desmóntalo antes de recuperarlo.")
            continue
        devno = str(item.get("maj:min") or "")
        if not path.startswith("/dev/") or not DEVNO.fullmatch(devno):
            errors.append(f"{uuid}: ruta de dispositivo no válida.")
            continue
        try:
            resolved = Path(path).resolve(strict=True)
            st = resolved.stat()
            actual = f"{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}"
            if not resolved.is_relative_to("/dev") or not stat.S_ISBLK(st.st_mode) or actual != devno:
                raise ValueError("identidad de dispositivo cambiada")
        except (OSError, ValueError):
            errors.append(f"{uuid}: dispositivo desconectado o identidad cambiada.")
            continue
        result.append({"uuid": uuid, "path": str(resolved), "devno": devno,
                       "label": _clean_text(item.get("label")), "size": int(item.get("size") or 0)})
    if len(result) > MAX_TARGETS:
        raise RuntimeError("Demasiados dispositivos; desconecta los discos que no necesites.")
    return result, errors


@contextlib.contextmanager
def _read_only_top(device):
    # No journal replay or filesystem writes during discovery. This process
    # never executes files from the inspected filesystem.
    tmp = tempfile.mkdtemp(prefix="ayusos-recovery-", dir="/run")
    try:
        _run("mount", "-t", "btrfs", "-o",
             "ro,nologreplay,subvolid=5,nodev,nosuid,noexec", "--", device["path"], tmp)
    except Exception:
        os.rmdir(tmp)
        raise
    try:
        out = _run("btrfs", "filesystem", "show", "--raw", tmp)
        if not re.search(r"\bTotal devices\s+1\b", out):
            raise RuntimeError("Btrfs multidispositivo no admitido por esta recuperación automática.")
        yield Path(tmp)
    finally:
        # Never recursively remove a mount directory, including on failure.
        _run("umount", "--", tmp)
        os.rmdir(tmp)


def _inside(root, *parts, directory=False):
    """Reject symlinks in each component and only inspect the mounted tree."""
    current = root
    for index, part in enumerate(parts):
        if part in {"", ".", ".."} or "/" in part:
            raise ValueError("Ruta de snapshot no válida.")
        current = current / part
        try:
            st = current.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(st.st_mode):
            raise ValueError("Enlace no admitido en la instalación o snapshot.")
        if index != len(parts)-1 and not stat.S_ISDIR(st.st_mode):
            raise ValueError("Ruta de snapshot no válida.")
    if directory and not stat.S_ISDIR(st.st_mode):
        return None
    if not directory and not stat.S_ISREG(st.st_mode):
        return None
    return current


def _read(path, limit=65536):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as file:
        st = os.fstat(file.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            raise ValueError("Metadatos de recuperación no válidos.")
        data = file.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Metadatos de recuperación demasiado grandes.")
    return data.decode("utf-8")


def _ayusos(root, *parts):
    marker = _inside(root, *parts, "etc", "ayusos-release")
    if marker is None:
        return False
    data = _read(marker)
    return bool(re.search(r'^NAME="?AyusOS Linux"?$', data, re.M)
                and re.search(r'^AYUSOS_VERSION="?[^"\n]+"?$', data, re.M))


def _scan_device(device):
    """Return only root-only Btrfs snapshots belonging to this exact AyusOS FS."""
    rows, skipped = [], 0
    with _read_only_top(device) as top:
        if not _ayusos(top, "@"):
            return rows, skipped, False
        snapshots = _inside(top, "timeshift-btrfs", "snapshots", directory=True)
        if snapshots is None:
            return rows, skipped, True
        names = []
        for child in snapshots.iterdir():
            if SNAPSHOT.fullmatch(child.name):
                names.append(child.name)
            if len(names) > MAX_SNAPSHOTS:
                raise RuntimeError("Demasiadas instantáneas; usa Timeshift manualmente.")
        for name in sorted(names, reverse=True):
            try:
                base = ("timeshift-btrfs", "snapshots", name)
                info = _inside(top, *base, "info.json")
                snap_root = _inside(top, *base, "@", directory=True)
                # The automatic path must never roll personal files back.
                if _inside(top, *base, "@home", directory=True) is not None:
                    skipped += 1
                    continue
                if info is None or snap_root is None or not _ayusos(top, *base, "@"):
                    skipped += 1
                    continue
                metadata = json.loads(_read(info))
                if (metadata.get("type") != "btrfs"
                        or str(metadata.get("sys-uuid", "")).lower() != device["uuid"]):
                    skipped += 1
                    continue
                rows.append({"id": name, "date": name.replace("_", " "),
                             "tags": _clean_text(metadata.get("tags"), 40),
                             "comment": _clean_text(metadata.get("comments")),
                             "device_uuid": device["uuid"], "device": device["path"],
                             "device_label": device["label"], "device_size": device["size"]})
            except (OSError, ValueError, TypeError, AttributeError):
                skipped += 1
    return rows, skipped, True


def list_live_snapshots():
    if not is_live_session():
        raise RuntimeError("Esta operación sólo se admite desde la sesión Live.")
    with _exclusive():
        devices, errors = _devices()
        rows = []
        targets = 0
        for device in devices:
            try:
                found, skipped, recognized = _scan_device(device)
                targets += int(recognized)
                rows.extend(found)
                if skipped:
                    errors.append(f"{device['uuid']}: {skipped} instantáneas incompatibles o con datos personales excluidas.")
            except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
                errors.append(f"{device['uuid']}: {_clean_text(exc, 350)}")
        if not rows:
            message = "No se encontraron instantáneas Btrfs compatibles de AyusOS en discos desmontados."
            if not devices and not errors:
                message = "No se detectó ningún disco Btrfs compatible."
        else:
            message = f"Se encontraron {len(rows)} instantáneas en {targets} instalaciones de AyusOS."
        if errors:
            message += "\n" + "\n".join(errors)
        return {"success": bool(rows) or not errors, "snapshots": rows,
                "live_recovery": True, "message": message}


def restore_live_snapshot(snapshot_id, device_uuid):
    """Restore only the explicitly selected root-only snapshot to its own disk."""
    if not is_live_session():
        return False, "La restauración Live requiere arrancar desde el USB."
    if not SNAPSHOT.fullmatch(snapshot_id or "") or not UUID.fullmatch(device_uuid or ""):
        return False, "Identificador de instantánea o disco no válido."
    uuid = device_uuid.lower()
    with _exclusive():
        devices, errors = _devices()
        candidates = [d for d in devices if d["uuid"] == uuid]
        if len(candidates) != 1:
            return False, "No se encuentra el disco seleccionado, está montado o su UUID es ambiguo."
        device = candidates[0]
        rows, _, recognized = _scan_device(device)
        if not recognized or not any(row["id"] == snapshot_id for row in rows):
            return False, "La instantánea seleccionada ya no está disponible o no es compatible."
        # Re-read identity after unmount, before handing off to Timeshift.
        latest, _ = _devices()
        if [d for d in latest if d["uuid"] == uuid] != [device]:
            return False, "El disco seleccionado ha cambiado. Actualiza la lista."
        try:
            output = _run("timeshift", "--restore", "--snapshot", snapshot_id,
                          "--btrfs", "--snapshot-device", uuid,
                          "--target-device", uuid, "--skip-grub", "--scripted", "--yes",
                          timeout=600)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        return True, output.strip() or "Instantánea restaurada en el disco seleccionado."
