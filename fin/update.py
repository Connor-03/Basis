"""Updates for the installed desktop program, from the project's GitHub releases.

Checking is a setting the user can turn off (Data and Settings, About); with it off nothing here touches the network.
A release carries two files this module uses: basis-<version>-app.zip (the program's files, with a MANIFEST.json
listing each file and its SHA-256) and SHA256SUMS.txt.

Applying an update:
1. download the zip and check it against SHA256SUMS.txt, then check every file inside against the manifest;
2. copy the current program files aside (the same snapshot the Customize chat uses, so the update can be undone);
3. any file the user changed since it was installed is also copied to kept/<snapshot id>/ inside the program folder,
   where they (and the Customize chat) can read it and bring the change back;
4. put the new files in place and restart. If the program does not come back, the launcher restores the snapshot.

Portfolio data stays separate. The updater saves its status in the data folder.

Basis Premium goes through the same steps. It comes from the maker's own server once a code is saved (fin/premium.py),
and Premium looks there for its updates instead of on GitHub. switch= moves between the two without losing anything.
"""
import hashlib
import io
import json
import os
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request
import zipfile

from . import edition, paths, premium, release, restore

TESTING = bool(os.environ.get('BASIS_TEST'))                 # tests point this at a local stand-in for GitHub
API = (TESTING and os.environ.get('BASIS_UPDATE_API')) or f'https://api.github.com/repos/{paths.REPO}/releases/latest'
PAGE = f'https://github.com/{paths.REPO}/releases'
ALLOWED_HOSTS = ('github.com', 'api.github.com', 'objects.githubusercontent.com', 'release-assets.githubusercontent.com')
TOP = ('fin/', 'web/', 'agent/', 'docs/')                 # folders an update may write into
TOP_FILES = ('server.py', 'basis.pyw', 'VERSION', 'README.md', 'LICENSE', 'CHANGELOG.md', 'MANIFEST.json',
             'AGENTS.md', 'CLAUDE.md')
MAX_BYTES = 60_000_000
EVERY = 12 * 3600

_lock = threading.Lock()
_state = {'latest': None, 'notes': '', 'url': PAGE, 'asset': None, 'sums': None, 'sha': None, 'checked': 0, 'error': None, 'failed': False,
          'busy': False, 'step': ''}


def supported():
    """Only an installed desktop copy updates itself; a source checkout or a server copy is updated by hand."""
    return (paths.MODE == 'desktop' and os.path.exists(paths.MANIFEST)
            and (not os.environ.get('FIN_SERVICE') or os.environ.get('FIN_LAUNCHED') == '1'))


def _ver(v):
    return tuple(int(x) for x in re.findall(r'\d+', str(v or ''))[:3]) or (0,)


def _get(url, limit=MAX_BYTES, hosts=ALLOWED_HOSTS):
    req = urllib.request.Request(url, headers={'User-Agent': f'Basis/{paths.version()}', 'Accept': 'application/vnd.github+json'})
    with urllib.request.urlopen(req, timeout=45) as r:
        end = urllib.parse.urlparse(r.geturl())
        host = end.hostname or ''
        if not (TESTING and host == '127.0.0.1') and (end.scheme != 'https' or host not in hosts):
            raise ValueError(f'The download was sent to an address this program does not trust ({host}).')
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError('The download is larger than an update should be.')
    return data


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _file_sha(path):
    with open(path, 'rb') as f:
        return _sha(f.read())


def installed():
    """The manifest of what was installed: {'version', 'files': {path: sha256}}."""
    try:
        with open(paths.MANIFEST, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {'version': paths.version(), 'files': {}}


def customized():
    """Shipped files the user (or the Customize chat) has changed since they were installed."""
    out = []
    for rel, sha in sorted(installed().get('files', {}).items()):
        if not _safe(rel):
            raise ValueError('The installed file list is damaged.')
        p = restore.target(rel)
        if rel != 'MANIFEST.json' and p.is_file() and _file_sha(p) != sha:
            out.append(rel)
    return out


def busy():
    with _lock:
        return _state['busy']


def _find(name):
    """The newest release of one edition: {'latest', 'notes', 'url', 'asset', 'sums' or 'sha'}."""
    if name == 'premium':
        return {'url': PAGE, 'sums': None, **premium.find(_get)}
    rel = json.loads(_get(API, 2_000_000))
    tag = str(rel.get('tag_name') or '').lstrip('v')
    assets = {a.get('name'): a.get('browser_download_url') for a in rel.get('assets') or []}
    return {'latest': tag or None, 'notes': str(rel.get('body') or '')[:4000], 'url': rel.get('html_url') or PAGE,
            'asset': assets.get(f'basis-{tag}-app.zip'), 'sums': assets.get('SHA256SUMS.txt'), 'sha': None}


def unlock(typed):
    """A code typed on the Upgrade page: kept when it opens Premium."""
    if not supported():
        raise ValueError('Basis Premium needs the installed program. This copy runs from its source.')
    found = premium.unlock(typed, _get)
    if edition.NAME == 'premium':
        with _lock:
            _state.update({**found, 'url': PAGE, 'sums': None, 'error': None, 'checked': time.time()})
    return found


def check(settings, force=False):
    """Look for a newer release (at most every 12 hours unless forced). Does nothing when checking is off."""
    if not supported() or not (settings.get('check', True) or force):
        return
    with _lock:
        if _state['busy'] or (not force and time.time() - _state['checked'] < EVERY):
            return
        _state['checked'] = time.time()
    try:
        found = _find(edition.NAME)
        with _lock:                                           # a background look never hides why an update just failed
            _state.update({**found, 'error': _state['error'] if _state['failed'] and not force else None})
            _state['failed'] = _state['failed'] and not force
        if edition.NAME == 'premium' and premium.state()['off']:
            premium.remember(premium.code())
    except premium.Off:                                       # the code was turned off: Premium stays, without updates
        premium.remember(premium.code(), off=True)
        with _lock:
            _state.update({'latest': None, 'asset': None, 'error': 'This code was turned off, so there are no more updates for it.'})
    except Exception as e:                                     # offline, rate limited, no release yet
        with _lock:
            if force or not _state['failed']:
                _state.update({'error': str(e)[:200], 'failed': False})


def notes_for(version):
    """The CHANGELOG.md section for a version: what the pop-up shows after an update."""
    try:
        with open(os.path.join(paths.APP, 'CHANGELOG.md'), encoding='utf-8') as f:
            text = f.read()
    except OSError:
        return ''
    start = text.find(f'## {version}\n')
    return text[start:].split('\n', 1)[1].split('\n## ', 1)[0].strip()[:4000] if start >= 0 else ''


def state(settings):
    cur = paths.version()
    with _lock:
        s = dict(_state)
    newer = bool(s['latest']) and _ver(s['latest']) > _ver(cur)
    last = _last()
    return {'supported': supported(), 'mode': paths.MODE, 'current': cur, 'latest': s['latest'], 'available': newer and bool(s['asset']),
            'installer_only': newer and not s['asset'], 'premium': premium.state(), 'notes': s['notes'] if newer else '', 'url': s['url'],
            'check': bool(settings.get('check', True)), 'checked': s['checked'], 'error': s['error'], 'busy': s['busy'],
            'step': s['step'], 'customized': customized() if supported() and newer else [], 'last': last,
            'popup_closed': settings.get('popup_closed'), 'current_notes': notes_for(cur) if last and not last.get('seen') else ''}


def _last_path():
    return os.path.join(paths.DATA, 'update.json')


def _last():
    """The last update applied here, for the note the page shows afterwards."""
    try:
        with open(_last_path(), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def dismiss():
    last = _last()
    if last:
        last['seen'] = True
        with open(_last_path(), 'w', encoding='utf-8') as f:
            json.dump(last, f)
    return {'ok': True}


def _safe(name):
    """A path inside the zip is taken only if it stays inside the program folder and in a place updates own."""
    if not name or name.startswith(('/', '\\')) or '..' in name.replace('\\', '/').split('/') or ':' in name or '\\' in name:
        return False
    return (name in TOP_FILES or name.startswith(TOP)) and all(
        part not in ('', '.') and not part.endswith((' ', '.')) for part in name.split('/'))


def apply(snapshot, restart, switch=None):
    """Download, check and install the newest release, or with switch ('free' or 'premium') the other edition at this
    version or a newer one. snapshot() copies the current files aside and returns its id;
    restart(id) restarts the program, restoring that snapshot if it does not come back. Runs in its own thread."""
    with _lock:
        if _state['busy']:
            raise ValueError('An update is already running.')
        if not supported():
            raise ValueError('This copy does not update itself.')
        if switch and (switch not in ('free', 'premium') or switch == edition.NAME):
            raise ValueError('This copy is already that Basis.')
        if switch == 'premium' and not premium.code():
            raise ValueError('Enter your code first.')
        found = {k: _state[k] for k in ('latest', 'asset', 'sums', 'sha')}
        if not switch and (not found['asset'] or not (found['sums'] or found['sha']) or _ver(found['latest']) <= _ver(paths.version())):
            raise ValueError('There is no newer version to install.')
        _state.update({'busy': True, 'step': 'Downloading', 'error': None, 'failed': False})

    def work():
        try:
            name = switch or edition.NAME
            get = _find(switch) if switch else found
            latest, asset = get['latest'], get['asset']
            if switch and (not asset or _ver(latest) < _ver(paths.version())):
                raise ValueError(f'{"Basis Premium" if name == "premium" else "Free Basis"} {paths.version()} is not out yet. Try again later.')
            blob = _get(asset, hosts=(premium.HOST,) if name == 'premium' else ALLOWED_HOSTS)
            want = get.get('sha')
            if not want:
                listed = {}
                for line in _get(get['sums'], 200_000).decode('utf-8', 'replace').splitlines():
                    parts = line.split()
                    if len(parts) >= 2:
                        listed[parts[-1].lstrip('*')] = parts[0].lower()
                want = listed.get(f'basis-{latest}-app.zip')
            if not want or _sha(blob) != want:
                raise ValueError('The download does not match its published checksum, so it was not installed.')
            _state['step'] = 'Checking the files'
            z = zipfile.ZipFile(io.BytesIO(blob))
            new = json.loads(z.read('MANIFEST.json').decode('utf-8'))
            if _ver(new.get('version')) != _ver(latest):
                raise ValueError('The download is not the version it says it is.')
            files = {}
            names = {'manifest.json'}
            for rel, sha in new['files'].items():
                if rel.casefold() in names:
                    raise ValueError('Two update files have the same name.')
                names.add(rel.casefold())
                if not _safe(rel):
                    raise ValueError(f'The update names a file outside the program ({rel}), so it was not installed.')
                data = z.read(rel)
                if _sha(data) != sha:
                    raise ValueError(f'{rel} in the download does not match its checksum, so nothing was installed.')
                files[rel] = data
            release.require_files(files)
            if files['VERSION'].decode().strip() != latest:
                raise ValueError('The download is missing part of the program or has the wrong version.')
            is_premium = b"NAME = 'premium'" in files.get('fin/edition.py', b'')
            if is_premium != (name == 'premium'):
                raise ValueError('The download is the other Basis, so it was not installed.')
            _install(files, z.read('MANIFEST.json'), latest, snapshot, restart, switched=name if switch else None)
        except Exception as e:
            _state.update({'error': str(e)[:300], 'failed': True})
        finally:
            _state['busy'] = False

    threading.Thread(target=work, daemon=True).start()
    return {'ok': True}


def _install(files, manifest, latest, snapshot, restart, switched=None):
    old = installed()
    if not old.get('files'):
        raise ValueError('The installed file list is missing. Please run the installer again.')
    mine = customized()
    for rel in files:
        dst = restore.target(rel)
        if rel not in old['files'] and dst.exists() and dst.read_bytes() != files[rel]:
            mine.append(rel)
    removed = [rel for rel in old['files'] if rel != 'MANIFEST.json' and rel not in files and rel not in mine]
    targets = [*files, *removed, 'MANIFEST.json']
    if len({rel.casefold() for rel in targets}) != len(targets):
        raise ValueError('The update contains conflicting file names.')
    for rel in targets:
        if not _safe(rel):
            raise ValueError('Unexpected name in the program file list.')
        restore.target(rel)
    _state['step'] = 'Saving the current version'
    snap = snapshot()
    restore.prepare(snap, targets)
    kept = ''
    if mine:
        kept = f'kept/{snap}'
        os.makedirs(os.path.join(paths.APP, kept), exist_ok=False)
        for rel in mine:
            dst = os.path.join(paths.APP, kept, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(restore.target(rel), dst)
    note = {'from': old.get('version') or paths.version(), 'to': latest, 'snap': snap, 'kept': kept,
            'replaced': mine, 'at': time.time(), 'seen': False, 'switched': switched}
    changed = []
    _state['step'] = 'Installing'
    try:
        for rel, data in files.items():
            dst = restore.target(rel)
            if dst.exists() and dst.read_bytes() == data:
                continue
            restore.write(dst, data, dst.stat().st_mode & 0o777 if dst.exists() else 0o644)
            changed.append(rel)
        for rel in removed:
            dst = restore.target(rel)
            if dst.exists():
                dst.unlink()
                changed.append(rel)
        restore.write(paths.MANIFEST, manifest, 0o644)
        changed.append('MANIFEST.json')
        restore.write(_last_path(), json.dumps(note).encode())
        changed.append('')
        _state['step'] = 'Restarting'
        restart(snap)
    except Exception:
        _state['step'] = 'Restoring the previous version'
        restore.rollback(snap, changed)
        raise
