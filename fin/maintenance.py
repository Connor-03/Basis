"""Local installer operations. The owner runs these with the program stopped."""
import os
import sys
import subprocess
import time
import signal
from pathlib import Path

from . import paths, phone, servermode, uploads
from .db import DB


def prepare_uninstall(db, port=None, remove_phone=True, app=None):
    """Preserve statements and restore Windows settings before the installer removes any files."""
    uploads.migrate(app)
    state = servermode.state(db)
    if servermode.supported() and (state.get('on') or state.get('pending') or state.get('saved')):
        result = servermode.turn_off(db)
        if result.get('declined'):
            raise ValueError('Windows needs permission to restore Server Mode settings.')
    if remove_phone and (db.setting('phone', {}) or {}).get('host'):
        try:
            phone.forget(db, port)
        except (OSError, ValueError) as e:
            # The saved address is already disabled even if the CLI has gone away.
            message = f'Check Tailscale Serve before reusing the local port. {e}'
            if sys.stderr is not None:
                print(message, file=sys.stderr)
            db.log('uninstall', message)
    return servermode.state(db).get('warning')


def main(args):
    if args[0] == 'cron':
        update_cron(args[1], args[2] if len(args) > 2 else '')
        return
    if args[0] == 'stop':
        stop_linux(args[1])
        return
    paths.ensure()
    if args[0] == 'migrate':
        uploads.migrate(args[1])
        return
    database = Path(paths.DATA) / 'finance.db'
    installed = args[2] if len(args) > 2 else paths.APP
    if args[0] == 'uninstall' and not database.exists():
        uploads.migrate(installed)
        return
    db = DB(str(database))
    try:
        if args[0] == 'uninstall':
            port = int(args[1]) if len(args) > 1 else 8440
            return prepare_uninstall(db, port, not os.environ.get('BASIS_NO_TAILSCALE'), installed)
        elif args[0] == 'phone':
            result = phone.serve(int(args[1]))
            if result.get('host'):
                phone.remember(db, result)
                print(result['url'])
            elif result.get('enable'):
                print('Visit ' + result['enable'] + ' to enable Serve, then run setup again.', file=sys.stderr)
            else:
                print(result.get('error') or 'No phone address yet.', file=sys.stderr)
        else:
            raise ValueError('Unknown installer action.')
    finally:
        db.c.close()


def update_cron(app, line=''):
    """Retain other jobs verbatim. An empty replacement is valid even for the only job."""
    result = subprocess.run(['crontab', '-l'], env={**os.environ, 'LC_ALL': 'C'}, capture_output=True)
    if result.returncode and not (result.returncode == 1 and result.stderr.lower().startswith(b'no crontab for ')):
        raise OSError('Could not read the existing crontab. No jobs were changed.')
    old = result.stdout
    prefix = os.fsencode(f'@reboot cd "{app}" && ')
    new = b''.join(row for row in old.splitlines(keepends=True)
                   if not (row.startswith(prefix) and row.rstrip().endswith(b'# basis')))
    if line:
        if new and not new.endswith(b'\n'):
            new += b'\n'
        new += os.fsencode(line) + b'\n'
    if old != new:
        subprocess.run(['crontab', '-'], input=new, check=True)


def stop_linux(app):
    """Stop this installation's launcher before its server. Older copies only have a server."""
    for program in ('basis.pyw', 'server.py'):
        target = os.fsencode(os.path.join(app, program))

        def matches(p):
            try:
                args = (p / 'cmdline').read_bytes().split(b'\0')
                return p.stat().st_uid == os.getuid() and target in args[1:] and b'--port' in args
            except OSError:
                return False

        processes = [p for p in Path('/proc').glob('[0-9]*') if matches(p)]
        for p in processes:
            if matches(p):
                try:
                    os.kill(int(p.name), signal.SIGTERM)
                except ProcessLookupError:
                    pass
        for _ in range(200):
            if not any(matches(p) for p in processes):
                break
            time.sleep(0.1)
        else:
            raise OSError('Basis is still running. Stop it before changing the program files.')
