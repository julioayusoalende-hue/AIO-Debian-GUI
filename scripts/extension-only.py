"""Prepare a fresh, unsigned tree for this ONE reviewed extension. No signing or push."""
import gzip
import hashlib
import lzma
from pathlib import Path
import shutil
import subprocess
import sys
from email.parser import BytesParser
from datetime import datetime, timezone
from email.utils import format_datetime

BASE = '138f9b9e636fa9d9e12e42571c09328a9b8e0c80'
FPR = '04A52381A2035D5B9524CA6AE0E64B8EE0F9000C'
SHA = '4bf0e348091da00e4bb860520a3bf28a70507737fbda92deab6028286d9550a7'
CORE = 'a1c108d0afdcd9505fcbeed9db0ee079ebc58ad890ecaf23376ef1ee609a8c13'
KEY = Path(__file__).resolve().parents[1] / 'package/usr/share/keyrings/aio-debian-gui.gpg'
NAME = 'ayusos-control-center'
TARGET = 'pool/main/a/' + NAME + '/' + NAME + '_2.0.3_all.deb'
BIN = 'main/binary-all/Packages'
DEP = 'main/dep11/Components-all.yml'
FILES = [BIN, BIN+'.gz', BIN+'.xz', DEP, DEP+'.gz']


def require(ok, reason):
    if not ok:
        raise SystemExit(reason)


def run(*cmd, **kwargs):
    return subprocess.check_output(cmd, **kwargs)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(dist, key, fingerprint):
    for signature, inputs in [('InRelease', []), ('Release.gpg', [dist/'Release'])]:
        status = run('gpgv', '--keyring', key.resolve(), '--status-fd', '1',
                     dist/signature, *inputs)
        valid = [line.split() for line in status.decode().splitlines()
                 if line.startswith('[GNUPG:] VALIDSIG ')]
        require(len(valid) == 1 and valid[0][-1] == fingerprint, 'wrong signer')
    clear = run('gpgv', '--keyring', key.resolve(), '--output', '-', dist/'InRelease')
    require(clear == (dist/'Release').read_bytes(), 'split metadata')
    release = BytesParser().parsebytes(clear)
    require(release['Origin'] == 'aio-debian-gui' and release['Suite'] == 'stable'
            and release['Codename'] == 'stable', 'wrong channel')
    records = [line.split() for line in release['SHA256'].splitlines() if line.strip()]
    require(sorted(row[2] for row in records) == sorted(FILES), 'unexpected indices')
    for sha, size, name in records:
        p = dist/name
        require(digest(p) == sha and p.stat().st_size == int(size), 'index mismatch: '+name)
    for decoder, suffix in [(gzip, '.gz'), (lzma, '.xz')]:
        require(decoder.decompress((dist/(BIN+suffix)).read_bytes()) ==
                (dist/BIN).read_bytes(), 'compression mismatch')
    require(gzip.decompress((dist/(DEP+'.gz')).read_bytes()) ==
            (dist/DEP).read_bytes(), 'catalog mismatch')


def prepare(site, deb, out):
    require(run('git', '-C', site, 'rev-parse', 'HEAD').decode().strip() == BASE, 'base moved')
    require(not run('git', '-C', site, 'status', '--porcelain', '--ignored'), 'dirty base')
    require(not any(p.is_symlink() for p in site.rglob('*')), 'unexpected link')
    require(KEY.read_bytes() == (site/'aio-debian-gui.gpg').read_bytes(), 'key mismatch')
    dist = site/'dists/stable'
    verify(dist, KEY, FPR)
    old = (dist/BIN).read_bytes().strip().split(b'\n\n')
    fields = [BytesParser().parsebytes(s) for s in old]
    require([(r['Package'], r['Version']) for r in fields] ==
            [('aio-debian-gui', '1:2.0.0'), (NAME, '2.0.2')], 'unexpected package set')
    require(fields[0]['SHA256'] == CORE, 'wrong core')
    require(fields[1]['SHA256'] == 'e2508075c30e4b26850ee24e3314d55028fb945d5b24bbd3165dab8fdb04ef46', 'wrong previous extension')
    for row in fields:
        require(digest(site/row['Filename']) == row['SHA256'], 'old package mismatch')
    require(deb.name == Path(TARGET).name and digest(deb) == SHA, 'artifact mismatch')
    pool = site/'pool/main'
    for prev in pool.rglob('*.deb'):
        package = run('dpkg-deb', '-f', prev, 'Package').strip().decode()
        require(package in ('aio-debian-gui', NAME), 'unexpected package in stable pool')
        if package == NAME:
            version = run('dpkg-deb', '-f', prev, 'Version').strip().decode()
            require(subprocess.call(['dpkg', '--compare-versions', version, 'lt', '2.0.3']) == 0,
                    'version already present or newer')
    require(not (site/TARGET).exists() and not out.exists(), 'destination exists')
    shutil.copytree(site, out, ignore=shutil.ignore_patterns('.git'))
    target = out/TARGET
    shutil.copyfile(deb, target)
    require(digest(target) == SHA, 'copy mismatch')
    scan = run('dpkg-scanpackages', '--arch', 'all', 'pool/main', '/dev/null', cwd=out)
    rows = scan.strip().split(b'\n\n')
    require(len(rows) == 2, 'unexpected pool')
    ext = BytesParser().parsebytes(rows[1])
    require(ext['Package'] == NAME and ext['Version'] == '2.0.3' and ext['Architecture'] == 'all'
            and ext['SHA256'] == SHA and ext['Filename'] == TARGET
            and ext['Depends'].startswith('aio-debian-gui (>= 1:2.0.0),'), 'invalid candidate')
    dest = out/'dists/stable'
    for sig in ('InRelease', 'Release.gpg'):
        (dest/sig).unlink()
    data = old[0] + b'\n\n' + rows[1] + b'\n\n'
    (dest/BIN).write_bytes(data)
    (dest/(BIN+'.gz')).write_bytes(gzip.compress(data, mtime=0))
    (dest/(BIN+'.xz')).write_bytes(lzma.compress(data, preset=9 | lzma.PRESET_EXTREME))
    header = (dist/'Release').read_text().split('MD5Sum:')[0].splitlines()
    with (dest/'Release').open('w') as release:
        for line in header:
            if line.startswith('Date:'):
                line = 'Date: ' + format_datetime(datetime.now(timezone.utc), usegmt=True)
            print(line, file=release)
        for algo, label in [('md5','MD5Sum'), ('sha256','SHA256')]:
            print(label+':', file=release)
            for name in FILES:
                content = (dest/name).read_bytes()
                checksum = hashlib.new(algo, content).hexdigest()
                print(f' {checksum} {len(content):16} {name}', file=release)
    print('PREPARED_UNSIGNED', BASE, SHA, CORE)


if __name__ == '__main__':
    if sys.argv[1:] and sys.argv[1] == '--verify-official':
        verify(Path(sys.argv[2])/'dists/stable', KEY, FPR)
    else:
        prepare(*map(Path, sys.argv[1:]))
