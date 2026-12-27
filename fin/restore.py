"""Undo an update using only files saved before installation, even if the new server cannot import."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from . import paths


def target(rel):
    root = Path(paths.APP).resolve()
    if not rel or '\\' in rel or ':' in rel or any(p in ('', '.', '..') or p.endswith((' ', '.')) for p in rel.split('/')):
        raise ValueError('Invalid program file name.')
    path = root / rel
    if path.resolve() != path or (path.exists() and not path.is_file()):
        raise ValueError(f'Cannot replace {rel} safely.')
    return path


def write(dst, data, mode=None):
    """Keep the old file intact until its replacement is complete."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if mode is not None:
                tmp.chmod(mode)
            os.replace(tmp, dst)
        finally:
            f.close()
            tmp.unlink(missing_ok=True)


def folder(sid):
    if not sid or not all(c.isdigit() or c == '-' for c in sid):
        raise ValueError('Invalid backup id.')
    return Path(paths.BACKUPS) / 'agent' / sid


def prepare(sid, names):
    """Save exactly what this update can change, including any local additions and the last update note."""
    base = folder(sid)
    base.mkdir(parents=True, exist_ok=True)
    before = {}
    for name in [*names, None]:
        src = target(name) if name else Path(paths.DATA) / 'update.json'
        key = name or ''
        if not src.exists():
            before[key] = None
            continue
        backup = base / 'previous' / (name or 'update.json')
        backup.parent.mkdir(parents=True, exist_ok=True)
        # Reuse a verified copy in the program snapshot when available.
        saved = base / name if name else None
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        if saved and saved.is_file() and hashlib.sha256(saved.read_bytes()).hexdigest() == digest:
            backup = saved
        else:
            shutil.copy2(src, backup)
            if hashlib.sha256(backup.read_bytes()).hexdigest() != digest:
                raise OSError(f'Could not back up {src.name}.')
        before[key] = [backup.relative_to(base).as_posix(), digest, src.stat().st_mode & 0o777]
    write(base / 'update-index.json', json.dumps(before).encode())


def rollback(sid, changed=None):
    """Restore only update targets. A failed write to one file must not prevent the other repairs."""
    base = folder(sid)
    index = base / 'update-index.json'
    if not index.is_file():
        return False
    before = json.loads(index.read_text(encoding='utf-8'))
    errors = []
    for key in reversed(list(before) if changed is None else changed):
        try:
            dst = target(key) if key else Path(paths.DATA) / 'update.json'
            old = before[key]
            if old is None:
                dst.unlink(missing_ok=True)
                continue
            rel, digest, mode = old
            data = (base / rel).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f'Damaged backup of {dst.name}')
            if not dst.exists() or dst.read_bytes() != data:
                write(dst, data, mode)
        except (OSError, ValueError) as e:
            errors.append(str(e))
    if errors:
        raise OSError(f'Could not finish restoring {sid}. ' + ' '.join(errors))
    return True
