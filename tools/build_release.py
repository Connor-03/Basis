"""Builds what a release ships, into dist/:

    basis-<version>-app.zip    the program's files with MANIFEST.json (what the in-app updater downloads)
    Basis-Linux.tar.gz         Basis for home servers: basis/install.sh (packaging/linux) and the same files in basis/app
    SHA256SUMS.txt             checksums of everything in dist/
    stage/app/                 the same files laid out for the installer (packaging/windows/basis.iss)
    stage/python/              with --python: the Windows embeddable Python the installer bundles

    python tools/build_release.py [--python 3.12.10]

Only files that are tracked here go in: the program itself, never data, backups, logs or a local config.
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
from pathlib import Path
import sys
import tarfile
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from fin import release

DIST = os.path.join(ROOT, 'dist')
TOP = ['server.py', 'basis.pyw', 'VERSION', 'README.md', 'LICENSE', 'CHANGELOG.md']
NOTES = ['AGENTS.md', 'CLAUDE.md']                   # shipped when a version has them
FOLDERS = {'fin': ('.py', '.json'), 'agent': ('.md',), 'docs': ('.md',),
           'web': ('.js', '.css', '.html', '.svg', '.png', '.ico', '.webmanifest', '.woff2', '.txt')}


INSTALLER = 'packaging/linux/install.sh'
PYTHON_SHA256 = {'3.12.10': '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'}


def tracked():
    """Use the index in a checkout, or the release inventory when Git is unavailable."""
    try:
        output = subprocess.check_output(['git', '-C', ROOT, 'ls-files', '--cached', '-z', '--', '.'],
                                         stderr=subprocess.PIPE)
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        if isinstance(exc, subprocess.CalledProcessError) and (Path(ROOT) / '.git').exists():
            raise RuntimeError('Git could not list the files in this checkout.') from exc
        try:
            manifest = json.loads((Path(ROOT) / 'MANIFEST.json').read_text(encoding='utf-8'))
            if not isinstance(manifest['files'], dict):
                raise ValueError('files')
            names = set(manifest['files'])
            if manifest.get('linux_installer'):
                names.add(INSTALLER)
            return names
        except (OSError, ValueError, KeyError, TypeError) as err:
            raise RuntimeError('Building Basis needs a Git checkout or the shipped MANIFEST.json.') from err
    return {os.fsdecode(name) for name in output.split(b'\0') if name}


def regular(rel):
    if not rel or '\\' in rel or ':' in rel or any(p in ('', '.', '..') for p in rel.split('/')):
        return False
    p = Path(ROOT).resolve() / rel
    return p.is_file() and p.resolve() == p


def files(names=None):
    out = []
    for rel in sorted(tracked() if names is None else names):
        parts = rel.split('/')
        if rel not in TOP + NOTES and not (len(parts) > 1 and rel.endswith(FOLDERS.get(parts[0], ()))
                                   and not {'__pycache__', 'img'}.intersection(parts)):
            continue
        if regular(rel):
            out.append(rel)
    return out


def sha(data):
    return hashlib.sha256(data).hexdigest()


def runtime(version):
    expected = PYTHON_SHA256.get(version)
    if not expected:
        raise ValueError(f'No Python checksum for version {version}.')
    url = f'https://www.python.org/ftp/python/{version}/python-{version}-embed-amd64.zip'
    raw = urllib.request.urlopen(url, timeout=120).read()
    if sha(raw) != expected:
        raise ValueError('Python runtime checksum mismatch.')
    return raw


def main():
    if '--python' in sys.argv:
        pv = sys.argv[sys.argv.index('--python') + 1]
        raw = runtime(pv)
    names = tracked()
    payload = files(names)
    missing = (set(TOP) | {'web/fonts/OFL.txt'}) - set(payload)
    if missing:
        raise RuntimeError('Missing release files: ' + ', '.join(sorted(missing)))
    include_linux = INSTALLER in names and regular(INSTALLER)
    with open(os.path.join(ROOT, 'VERSION'), encoding='utf-8') as f:
        version = f.read().strip()
    manifest = {'version': version, 'files': {}}
    blobs = {}
    for rel in payload:
        with open(os.path.join(ROOT, rel), 'rb') as f:
            data = f.read()
        if rel.endswith(('.py', '.pyw', '.js', '.css', '.html', '.md', '.svg', '.webmanifest', '.txt')) or rel in ('VERSION', 'LICENSE'):
            data = data.replace(b'\r\n', b'\n')              # the same bytes whichever system built it
        blobs[rel] = data
        manifest['files'][rel] = sha(data)
    if include_linux:
        manifest['linux_installer'] = INSTALLER
    release.require_files(blobs)
    shutil.rmtree(DIST, ignore_errors=True)
    stage = os.path.join(DIST, 'stage', 'app')
    os.makedirs(stage)
    blobs['MANIFEST.json'] = json.dumps(manifest, indent=1, sort_keys=True).encode()
    name = f'basis-{version}-app.zip'
    with zipfile.ZipFile(os.path.join(DIST, name), 'w', zipfile.ZIP_DEFLATED) as z:
        for rel, data in sorted(blobs.items()):
            info = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
            dst = os.path.join(stage, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, 'wb') as f:
                f.write(data)
    if include_linux:
        linux(blobs)
    else:
        print('Linux archive skipped because the installer is missing from the file list.')
    if '--python' in sys.argv:
        pdir = os.path.join(DIST, 'stage', 'python')
        zipfile.ZipFile(io.BytesIO(raw)).extractall(pdir)
        print('python', pv, len(os.listdir(pdir)), 'files, sha256', sha(raw))
    print(name, len(manifest['files']), 'files')
    return version


def linux(blobs):
    """The home server download: install.sh beside the program in app/, owned by nobody in particular."""
    def add(tar, name, data, mode):
        info = tarfile.TarInfo('basis/' + name)
        info.size, info.mode, info.mtime, info.uname, info.gname = len(data), mode, 1767225600, '', ''
        tar.addfile(info, io.BytesIO(data))
    with open(os.path.join(ROOT, 'packaging', 'linux', 'install.sh'), 'rb') as f:
        script = f.read().replace(b'\r\n', b'\n')
    with tarfile.open(os.path.join(DIST, 'Basis-Linux.tar.gz'), 'w:gz', format=tarfile.PAX_FORMAT) as tar:
        add(tar, 'install.sh', script, 0o755)
        for rel, data in sorted(blobs.items()):
            add(tar, 'app/' + rel, data, 0o644)


def sums():
    lines = []
    for n in sorted(os.listdir(DIST)):
        p = os.path.join(DIST, n)
        if os.path.isfile(p) and n != 'SHA256SUMS.txt':
            with open(p, 'rb') as f:
                lines.append(f'{sha(f.read())}  {n}')
    with open(os.path.join(DIST, 'SHA256SUMS.txt'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines) + '\n')
    print('\n'.join(lines))


if __name__ == '__main__':
    if '--sums' in sys.argv:
        sums()
    else:
        main()
        sums()
