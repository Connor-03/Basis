"""Keep original statements in the owner's data folder. Never replace a different file."""
import hashlib
import os
import sqlite3
import threading
from pathlib import Path

from . import paths

LOCK = threading.RLock()


def _folder():
    directory = Path(paths.DATA) / 'uploads'
    if directory.is_symlink():
        raise OSError('The statement folder must be a real directory.')
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory


def store(name, data):
    """Return the path and whether we created it. Reuse only an identical file."""
    if not name or Path(name).name != name or not name.lower().endswith('.csv'):
        raise ValueError('Invalid statement file name.')
    directory = _folder()
    target = directory / name
    suffix = hashlib.sha256(data).hexdigest()
    i = 0
    while True:
        try:
            fd = os.open(target, os.O_CREAT | os.O_WRONLY | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)
        except FileExistsError:
            if not target.is_symlink() and target.is_file() and target.read_bytes() == data:
                return str(target), False
            i += 1
            target = directory / f'{suffix}-{i}.csv'
            continue
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return str(target), True


def migrate(app=None):
    """Run before starting Basis or removing an old installation.

    Copy first, commit any matching database references, then remove that original.
    An interrupted run can resume safely, including after a name collision.
    """
    old = Path(app or paths.APP) / 'data' / 'uploads'
    if not old.exists():
        return
    if old.is_symlink() or old.parent.is_symlink():
        raise OSError('The old statement folder is a link. Move the statements by hand.')
    if old.samefile(_folder()):
        return
    database = Path(paths.DATA) / 'finance.db'
    with LOCK:
        conn = sqlite3.connect(database, timeout=30) if database.is_file() else None
        try:
            has_imports = conn and conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='imports'").fetchone()
            for source in old.iterdir():
                if source.is_symlink() or not source.is_file() or source.suffix.lower() != '.csv':
                    raise OSError('Unrecognized files in the old uploads folder. Keep this folder until you check them.')
                content = source.read_bytes()
                dest, _ = store(source.name, content)
                if Path(dest).read_bytes() != content:
                    raise OSError('Could not verify the saved statement.')
                if has_imports:
                    with conn:
                        conn.execute('UPDATE imports SET stored=? WHERE stored=?', (dest, str(source)))
                if source.read_bytes() != content:
                    raise OSError('A statement changed during the move. Please retry.')
                source.unlink()
        finally:
            if conn:
                conn.close()
    try:
        old.rmdir()
    except OSError:
        pass
