#!/usr/bin/python3 -I
"""Privileged operations for the AiO Debian GUI software manager."""

import fcntl
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

SOURCES = Path('/etc/apt/sources.list.d')
KEY_DIRS = (Path('/etc/apt/keyrings'), Path('/usr/share/keyrings'))
PACKAGE = re.compile(r'[a-z0-9][a-z0-9+.-]*(?::[a-z0-9][a-z0-9-]*)?')
TOKEN = re.compile(r'[A-Za-z0-9][A-Za-z0-9+._-]*')
APT_SOURCE = re.compile(r'[A-Za-z0-9_.-]+\.(?:list|sources)(?:\.disabled)?')
MANAGED = re.compile(r'ayusos-manager-[a-f0-9]{16}\.sources(?:\.disabled)?')
MAX_QUEUE = 100


def source_contents(uri, suite, components, key):
    parsed = urlsplit(uri)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment
            or any(ord(char) <= 32 or ord(char) == 127 for char in uri)):
        raise ValueError('Introduce una URL HTTPS sin credenciales ni espacios.')
    if not TOKEN.fullmatch(suite) or suite.endswith('/') or not components.split():
        raise ValueError('Indica la distribución y al menos un componente.')
    if not all(TOKEN.fullmatch(item) for item in components.split()):
        raise ValueError('Los componentes contienen caracteres no válidos.')
    key_path = Path(key).resolve(strict=True)
    if (key_path.parent not in KEY_DIRS or key_path.suffix not in ('.asc', '.gpg')
            or not key_path.is_file() or not TOKEN.fullmatch(key_path.name)):
        raise ValueError('Selecciona una clave .asc o .gpg de un directorio de llaves de APT.')
    return (f'Types: deb\nURIs: {uri}\nSuites: {suite}\n'
            f'Components: {" ".join(components.split())}\nSigned-By: {key_path}\n')


def write_source(uri, suite, components, key):
    contents = source_contents(uri, suite, components, key)
    name = hashlib.sha256(contents.encode()).hexdigest()[:16]
    path = SOURCES / f'ayusos-manager-{name}.sources'
    if path.with_suffix('.sources.disabled').exists():
        raise ValueError('Este repositorio ya existe y está desactivado.')
    with tempfile.NamedTemporaryFile(mode='w', dir=SOURCES, delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            temp.write(contents)
            temp.flush()
            temp_path.chmod(0o644)
            os.link(temp_path, path)
        finally:
            temp_path.unlink()


FLATPAKREF_MAX = 65536
APP_ID = re.compile(r'[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_][A-Za-z0-9_-]*){2,}')


def parse_flatpakref(data):
    """Valida un .flatpakref: aplicación (no runtime), Name válido y URL HTTPS."""
    if len(data) > FLATPAKREF_MAX:
        raise ValueError('El archivo .flatpakref es demasiado grande.')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError('El archivo .flatpakref no es texto UTF-8.') from exc
    fields, group = {}, None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            group = line[1:-1]
            continue
        key, separator, value = line.partition('=')
        if group == 'Flatpak Ref' and separator:
            fields[key.strip()] = value.strip()
    if group is None or not fields:
        raise ValueError('No es un archivo .flatpakref válido.')
    if fields.get('IsRuntime', 'false').lower() == 'true':
        raise ValueError('El archivo describe un runtime, no una aplicación.')
    if not APP_ID.fullmatch(fields.get('Name', '')) or len(fields['Name']) > 255:
        raise ValueError('El identificador de la aplicación no es válido.')
    for key in ('Url', 'RuntimeRepo'):
        if key == 'RuntimeRepo' and key not in fields:
            continue
        url = urlsplit(fields.get(key, ''))
        if url.scheme != 'https' or not url.hostname or url.username or url.password:
            raise ValueError(f'{key} debe ser una dirección HTTPS.')
    branch = fields.get('Branch', '')
    if branch and not re.fullmatch(r'[A-Za-z0-9_.-]+', branch):
        raise ValueError('La rama del archivo .flatpakref no es válida.')
    return {key: fields[key] for key in ('Title', 'Name', 'Branch', 'Url', 'RuntimeRepo')
            if fields.get(key)}


def system_flatpak_args(values):
    # Reconstruir únicamente las operaciones que ofrece el gestor.
    identifier = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/-]*')

    def valid(operands):
        return (len(operands) <= MAX_QUEUE
                and all(identifier.fullmatch(item) and '..' not in item
                        for item in operands))

    if values == ['update', '-y']:
        return ['/usr/bin/flatpak', '--system', *values]
    # La cola permite aplicar varios paquetes en una sola operación.
    for prefix in (['update', '-y', '--'], ['uninstall', '-y', '--']):
        if values[:len(prefix)] == prefix:
            operands = values[len(prefix):]
            if operands and valid(operands):
                return ['/usr/bin/flatpak', '--system', *values]
    if values[:3] == ['install', '-y', '--']:
        operands = values[3:]
        # El primer operando es el remoto y el resto, referencias de aplicaciones.
        if len(operands) >= 2 and valid(operands):
            return ['/usr/bin/flatpak', '--system', *values]
    for prefix, count in (
        (['remote-delete', '--'], 1), (['remote-modify', '--enable', '--'], 1),
        (['remote-modify', '--disable', '--'], 1),
        (['remote-add', '--if-not-exists', '--'], 2),
    ):
        if values[:len(prefix)] != prefix or len(values) != len(prefix) + count:
            continue
        operands = values[len(prefix):]
        if prefix[0] == 'remote-add':
            url = urlsplit(operands[-1])
            if url.scheme != 'https' or not url.hostname or url.username or url.password:
                break
            operands = operands[:-1]
        if valid(operands):
            return ['/usr/bin/flatpak', '--system', *values]
    raise ValueError('Operación Flatpak del sistema no válida.')


def trusted_archive(package, digest):
    """Match one SHA256 in one authenticated Packages index (never dpkg status)."""
    if not PACKAGE.fullmatch(package) or not re.fullmatch('[0-9a-f]{64}', digest):
        return False
    try:
        import apt_pkg
        apt_pkg.init()
        # Rechazar también las excepciones de autenticación globales.
        if any(apt_pkg.config.find_b(option, False) for option in (
                'APT::Get::AllowUnauthenticated',
                'Acquire::AllowInsecureRepositories',
                'Acquire::AllowWeakRepositories',
                'Acquire::AllowDowngradeToInsecureRepositories')):
            return False
        # APT also calls an index trusted when its source explicitly overrides
        # authentication. Require normal signature checking for the silent path.
        sources = Path(apt_pkg.config.find_dir('Dir::Etc::sourceparts'))
        paths = [*sources.glob('*.list'), *sources.glob('*.sources')]
        primary = Path(apt_pkg.config.find_file('Dir::Etc::sourcelist'))
        if primary.exists():
            paths.append(primary)
        for path in paths:
            # Tratar cualquier excepción explícita como no elegible para la
            # instalación silenciosa, incluso si un índice parece autenticado.
            options = r'(?:trusted|allow-insecure|allow-weak|allow-downgrade-to-insecure)'
            for line in path.read_text().splitlines():
                if line.lstrip().startswith('#'):
                    continue
                if path.suffix == '.sources':
                    override = re.match(r'\s*' + options + r'\s*:', line, re.I)
                else:
                    override = re.search(r'(?:^|[\s\[])' + options + r'\s*=',
                                         line.split('#', 1)[0], re.I)
                if override:
                    return False
        cache = apt_pkg.Cache(None)
        indexes = apt_pkg.SourceList()
        indexes.read_main_list()
        records = apt_pkg.PackageRecords(cache)
        for version in cache[package].version_list:
            for entry in version.file_list:
                index = indexes.find_index(entry[0])
                if (index and index.is_trusted and records.lookup(entry)
                        and records.sha256_hash == digest):
                    return True
    except (ImportError, KeyError, OSError, ValueError, SystemError, UnicodeError):
        pass
    return False


def apt_action(action):
    if action == 'install':
        return ['--no-remove', 'install']
    if action == 'upgrade':
        return ['--no-remove', 'install', '--only-upgrade']
    if action == 'remove':
        return ['remove']
    raise ValueError('Operación APT no válida.')


def apt_plan_digest(output):
    """Fingerprint of APT's dpkg actions, including pending configuration."""
    if not output.strip():
        raise ValueError('APT no devolvió una simulación válida.')
    changes = []
    for line in output.splitlines():
        if re.match(r'^(Inst|Conf|Remv|Purg)\b', line):
            if not re.match(r'^(Inst|Conf|Remv|Purg) [a-z0-9][a-z0-9+.:_-]*(?:\s|$)', line):
                raise ValueError('La simulación APT contiene una operación no válida.')
            changes.append(line.rstrip())
    if not changes and not re.search(
            r'(?m)^\s*(?:0 upgraded, 0 newly installed, 0 to remove\b|'
            r'Upgrading: 0, Installing: 0, Removing: 0\b)', output):
        raise ValueError('La simulación APT está incompleta.')
    return hashlib.sha256('\n'.join(changes).encode('utf-8')).hexdigest()


@contextmanager
def apt_transaction_lock(directory=Path('/run/aio-debian-gui')):
    """Share the maintenance lock with the system helper and scheduler."""
    directory.mkdir(mode=0o755, exist_ok=True)
    metadata = directory.lstat()
    if (not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != 0
            or metadata.st_mode & 0o022):
        raise ValueError('El directorio de bloqueo de AiO no es seguro.')
    fd = os.open(directory / 'maintenance.lock',
                 os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        metadata = os.fstat(fd)
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0
                or metadata.st_mode & 0o077):
            raise ValueError('El bloqueo de AiO no es seguro.')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('Ya hay otro mantenimiento de AiO en curso.') from exc
        yield
    finally:
        os.close(fd)


def checked_apt(apt, action, operands, expected, env):
    with apt_transaction_lock():
        return _checked_apt_locked(apt, action, operands, expected, env)


def _checked_apt_locked(apt, action, operands, expected, env):
    """Resimulate as root; refuse changes to the previously reviewed plan."""
    if not re.fullmatch(r'[a-f0-9]{64}', expected):
        raise ValueError('Revisa primero el plan de APT.')
    command = apt_action(action) + ['--', *operands]
    try:
        result = subprocess.run(['/usr/bin/apt-get', '-s', *command],
                            stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, encoding='utf-8', errors='replace',
                                env={**env, 'LC_ALL': 'C.UTF-8'}, timeout=90)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('La simulación APT ha superado el tiempo de espera.') from exc
    if result.returncode:
        raise ValueError('La simulación APT ha fallado: ' + (result.stderr or result.stdout))
    if action != 'remove' and re.search(r'(?m)^(Remv|Purg) ', result.stdout):
        raise ValueError('APT propone eliminar paquetes; operación bloqueada.')
    if apt_plan_digest(result.stdout) != expected:
        raise ValueError('El plan de APT ha cambiado. Revisa y confirma la nueva simulación.')
    return subprocess.call(apt + command, stdin=subprocess.DEVNULL, env=env)


def main(args):
    if os.geteuid() != 0:
        raise ValueError('Esta operación requiere permisos de administración.')
    if not args:
        raise ValueError('Operación de administración no válida.')
    command, *values = args
    # No trasladar variables de configuración APT de la sesión llamante.
    os.environ.pop('APT_CONFIG', None)
    env = {**os.environ, 'DEBIAN_FRONTEND': 'noninteractive'}
    apt = ['/usr/bin/apt-get', '-y', '-o', 'Dpkg::Options::=--force-confold',
           '-o', 'APT::Status-Fd=1']
    if command == 'install-flatpakref' and len(values) == 1 and re.fullmatch('[a-f0-9]{64}', values[0]):
        data = sys.stdin.buffer.read(FLATPAKREF_MAX + 1)
        if hashlib.sha256(data).hexdigest() != values[0]:
            raise ValueError('El archivo ha cambiado. Vuelve a abrirlo para revisar la instalación.')
        parse_flatpakref(data)
        with tempfile.TemporaryDirectory(dir='/var/tmp') as directory:
            ref = Path(directory) / 'app.flatpakref'
            ref.write_bytes(data)
            return subprocess.call(['/usr/bin/flatpak', '--system', 'install', '-y',
                                    '--noninteractive', '--from', str(ref)],
                                   stdin=subprocess.DEVNULL, env=env)
    if command == 'flatpak-system':
        return subprocess.call(system_flatpak_args(values), env=env)
    if ((command == 'install-local' and len(values) == 2)
            or (command == 'install-trusted-local' and len(values) == 3)) and re.fullmatch('[a-f0-9]{64}', values[0]):
        with tempfile.TemporaryDirectory(dir='/var/tmp') as directory:
            archive = Path(directory) / 'package.deb'
            checksum = hashlib.sha256()
            with archive.open('wb') as target:
                for block in iter(lambda: sys.stdin.buffer.read(1024 * 1024), b''):
                    target.write(block)
                    checksum.update(block)
            if checksum.hexdigest() != values[0]:
                raise ValueError('El archivo ha cambiado. Vuelve a abrirlo para revisar la instalación.')
            if command == 'install-trusted-local' and not trusted_archive(values[1], checksum.hexdigest()):
                raise ValueError('APT no acredita este archivo. Vuelve a abrirlo para autenticarte.')
            archive.chmod(0o644)
            Path(directory).chmod(0o711)
            return checked_apt(apt, 'install', [str(archive)], values[-1], env)
    if command == 'refresh' and not values:
        with apt_transaction_lock():
            return subprocess.call(apt + ['--error-on=any', 'update'], env=env)
    if (command in ('install', 'remove', 'upgrade') and 2 <= len(values) <= MAX_QUEUE + 1
            and all(PACKAGE.fullmatch(value) for value in values[1:])):
        return checked_apt(apt, command, values[1:], values[0], env)
    if command == 'add-source' and len(values) == 4:
        write_source(*values)
        return 0
    if command in ('enable', 'disable', 'delete') and len(values) == 1:
        name = values[0]
        if command == 'delete' and not MANAGED.fullmatch(name):
            raise ValueError('Solo se pueden quitar los archivos creados por el gestor.')
        if name in ('/etc/apt/sources.list', '/etc/apt/sources.list.disabled'):
            path = Path(name)
        elif APT_SOURCE.fullmatch(name):
            path = SOURCES / name
        else:
            raise ValueError('Nombre de archivo APT no válido.')
        if path.is_symlink() or not path.is_file():
            raise ValueError('El archivo del repositorio ya no está disponible.')
        if command == 'delete':
            path.unlink()
        elif command == 'disable' and path.suffix in ('.sources', '.list'):
            target = path.with_name(path.name + '.disabled')
            if target.exists():
                raise FileExistsError(target)
            path.rename(target)
        elif command == 'enable' and path.suffix == '.disabled':
            target = path.with_suffix('')
            if target.exists():
                raise FileExistsError(target)
            path.rename(target)
        else:
            raise ValueError('El repositorio ya está en ese estado.')
        return 0
    raise ValueError('Operación de administración no válida.')


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
