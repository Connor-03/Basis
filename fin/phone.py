"""Set up a phone through Tailscale Serve. Access depends on the owner's Tailscale rules.
Only follow an address saved by the local setup page or the Linux installer. The phone can
report its first visit and Home Screen use without changing the address or its permissions.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import threading

LOCK = threading.RLock()

WIN = sys.platform == 'win32'
NO_WINDOW = 0x08000000                       # CREATE_NO_WINDOW: no console flashing up on Windows
LINKS = {
    'windows': 'https://tailscale.com/download/windows',
    'mac': 'https://tailscale.com/download/mac',
    'linux': 'https://tailscale.com/download/linux',
    'iphone': 'https://apps.apple.com/app/tailscale/id1470499037',
    'android': 'https://play.google.com/store/apps/details?id=com.tailscale.ipn',
}
PORTS = (443, 8443, 8444)                    # https ports to try, in order, when another site already has the first


def platform():
    return 'windows' if WIN else 'mac' if sys.platform == 'darwin' else 'linux'


def cli():
    """The tailscale command, or None when Tailscale isn't installed."""
    if os.environ.get('BASIS_TAILSCALE'):                 # tests use a stand-in
        return os.environ['BASIS_TAILSCALE']
    if WIN:
        for root in (os.environ.get('ProgramFiles'), os.environ.get('ProgramW6432'), os.environ.get('ProgramFiles(x86)')):
            p = os.path.join(root, 'Tailscale', 'tailscale.exe') if root else None
            if p and os.path.isfile(p):
                return p
    elif sys.platform == 'darwin':
        for p in ('/Applications/Tailscale.app/Contents/MacOS/Tailscale', '/opt/homebrew/bin/tailscale', '/usr/local/bin/tailscale'):
            if os.path.isfile(p):
                return p
    return shutil.which('tailscale')


def _text(b):
    return b.decode('utf-8', 'replace') if isinstance(b, bytes) else (b or '')


def run(args, timeout=10):
    """(exit code or None, everything it printed). None when it timed out or could not start."""
    exe = cli()
    if not exe:
        return None, 'Tailscale is not installed'
    cmd = [sys.executable, exe, *args] if exe.endswith('.py') else [exe, *args]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                           **({'creationflags': NO_WINDOW} if WIN else {}))
        return r.returncode, _text(r.stdout) + _text(r.stderr)
    except subprocess.TimeoutExpired as e:
        return None, _text(e.stdout) + _text(e.stderr)
    except OSError as e:
        return None, str(e)


def status():
    """Tailscale on this computer: installed, signed in and running, this computer's https name, and the phones on the
    same account."""
    if not cli():
        return {'installed': False, 'running': False}
    code, out = run(['status', '--json'], 8)
    try:
        d = json.loads(out[out.index('{'):])
    except ValueError:
        return {'installed': True, 'running': False, 'state': 'unknown', 'error': out.strip()[:200]}
    me = d.get('Self') or {}
    phones = []
    for p in (d.get('Peer') or {}).values():
        if p.get('UserID') is not None and p['UserID'] != me.get('UserID'):
            continue
        kind = (p.get('OS') or '').lower()
        if kind in ('ios', 'android'):
            phones.append({'name': p.get('HostName') or '', 'os': 'iPhone' if kind == 'ios' else 'Android', 'online': bool(p.get('Online'))})
    phones.sort(key=lambda p: (not p['online'], p['name']))
    state = d.get('BackendState') or ''
    return {'installed': True, 'running': state == 'Running', 'state': state, 'name': (me.get('DNSName') or '').rstrip('.'),
            'computer': me.get('HostName') or '', 'phones': phones, 'login': d.get('AuthURL') or None,
            'account': ((d.get('User') or {}).get(str(me.get('UserID'))) or {}).get('LoginName')}


def _web():
    """Keep every handler, including ones for other sites. Unknown state must never mean a free port."""
    code, out = run(['serve', 'status', '--json'], 8)
    if code != 0:
        raise ValueError('Cannot check Tailscale addresses. Check Tailscale and try again.')
    try:
        if out.strip() == 'null':
            return {}
        state = json.loads(out[out.index('{'):])
        web = dict(state.get('Web') or {})
        # A TCP forward, shared port or public Funnel belongs to someone else.
        # Keep these ports occupied even when there is no web handler.
        for port, rule in (state.get('TCP') or {}).items():
            if not rule.get('HTTPS') or not any(hp.endswith(':' + str(port)) for hp in web):
                web['reserved:' + str(port)] = {}
        for hp, public in (state.get('AllowFunnel') or {}).items():
            if public:
                web[hp] = {}
        return web
    except (ValueError, TypeError, AttributeError):
        raise ValueError('Cannot read the Tailscale address list.') from None


def _target(site):
    handlers = site.get('Handlers') or {}
    if set(handlers) != {'/'}:
        return None
    m = re.fullmatch(r'http://(?:127\.0\.0\.1|localhost):(\d+)/?', handlers['/'].get('Proxy') or '')
    return int(m[1]) if m else None


def _sites(web, port):
    return [(hp.rpartition(':')[0].lower(), _target(site)) for hp, site in web.items()
            if hp.rpartition(':')[2] == str(port)]


def served():
    try:
        web = _web()
        return [(hp.rpartition(':')[0].lower(), int(hp.rpartition(':')[2]), _target(site))
                for hp, site in web.items() if _target(site)]
    except ValueError:
        return []


def serve(local, port=None, previous=None):
    """Publish only on a free port or update our own previously saved single-site rule."""
    st = status()
    if not st.get('running'):
        return {'error': 'Tailscale is not signed in on this computer yet.'}
    name = (st.get('name') or '').lower()
    if not name:
        return {'error': 'Turn on MagicDNS in Tailscale so this computer has a name.'}
    try:
        web = _web()
    except ValueError as e:
        return {'error': str(e)}
    if port is None:
        port = next((p for p in PORTS if _sites(web, p) == [(name, local)]), None)
        port = port or next((p for p in PORTS if not _sites(web, p)), None)
    if port is None:
        return {'error': 'Tailscale already serves other sites on this computer at 443, 8443 and 8444.'}
    current = _sites(web, port)
    if current != [(name, local)]:
        if current and (not previous or current != [(name, previous)]):
            return {'error': 'Another site uses that Tailscale port. Its settings have been left alone.'}
        code, out = run(['serve', '--bg', f'--https={port}', f'http://127.0.0.1:{local}'], 25)
        link = re.search(r'https://login\.tailscale\.com/\S+', out)
        if code != 0 or link:
            if link:
                return {'enable': link.group(0).rstrip('.,')}
            return {'error': (out.strip() or 'Tailscale did not answer.')[:300]}
        if (name, port, local) not in served():
            return {'error': 'Tailscale did not confirm the address. Try again.'}
    return {**address(name, port), 'local_port': local}


def address(host, port):
    host = host.lower()
    return {'host': host, 'port': port, 'url': f'https://{host}/' if port == 443 else f'https://{host}:{port}/'}


def unserve(port):
    code, out = run(['serve', f'--https={port}', 'off'], 15)
    return code == 0


# ---- the saved address -----------------------------------------------------------------------------------------------
def saved(db):
    s = db.setting('phone', {}) or {}
    return {} if s.get('disabled') or db.setting('phone_disabled', False) else s


def hosts(db):
    s = saved(db)
    if not s.get('host'):
        return set()
    return {s['host'], f"{s['host']}:{s.get('port') or 443}"}


def remember(db, addr):
    with LOCK:
        s = saved(db)
        if (s.get('host'), s.get('port')) != (addr['host'], addr['port']):
            s = {}
        s.update(addr)
        s.setdefault('at', time.strftime('%Y-%m-%dT%H:%M:%S'))
        with db.lock:
            db.set_setting('phone', s)
            db.set_setting('phone_disabled', False)
        return s


def allow_changes(db, enabled):
    with LOCK:
        s = saved(db)
        if not s.get('host') or type(enabled) is not bool:
            raise ValueError('Set up a phone address first and choose On or Off.')
        db.set_setting('phone', {**s, 'allow_changes': enabled})
        return {'allow_changes': enabled}


def forget(db, local=None):
    """Revoke immediately. Keep enough information to retry cleanup after a CLI failure."""
    with LOCK:
        # Stop new subscriptions and revoke old ones before contacting Tailscale.
        with db.lock:
            if db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='push_subs'"):
                db.x('DELETE FROM push_subs')
            db.set_setting('phone_disabled', True)
            s = db.setting('phone', {}) or {}
            port, host = s.get('port'), s.get('host')
            target = s.get('local_port') or local
            db.set_setting('phone', {'disabled': True, 'host': host, 'port': port, 'local_port': target})
        if port and host and target:
            try:
                sites = _sites(_web(), port)
                if sites == [(host, target)]:
                    if not unserve(port) or (host, target) in _sites(_web(), port):
                        raise ValueError('Tailscale still has the address. Try removing it again.')
                elif sites:
                    raise ValueError('The Tailscale rule changed. Check it in Tailscale.')
            except (OSError, ValueError) as exc:
                raise ValueError(f'Phone access is off. Alerts have been removed from all connected phones. {exc}') from exc
        db.set_setting('phone', {'disabled': True})


def refresh(db, local, heal=True):
    """Only follow a saved address. Never adopt an unrelated Serve rule on startup."""
    with LOCK:
        s = saved(db)
        if not s.get('host') or not cli():
            return s
        old = s.get('local_port')
        target = next((lp for h, p, lp in served() if h == s['host'] and p == s.get('port')), None)
        if target == local and old != local:
            return remember(db, {**s, 'local_port': local})
        if heal and old and target == old and old != local:
            r = serve(local, s['port'], previous=old)
            if r.get('host'):
                return remember(db, r)
        return s


def seen(db, ua, home_screen):
    with LOCK:
        if saved(db).get('host'):
            return _record_seen(db, ua, home_screen)


def _record_seen(db, ua, home_screen):
    """The phone opened Basis at its address (home_screen: from the Home Screen icon, not a browser tab)."""
    s = saved(db)
    kind = 'iPhone' if re.search(r'iPhone|iPad', ua or '') else 'Android' if 'Android' in (ua or '') else None
    if not kind:
        return s
    now = time.strftime('%Y-%m-%dT%H:%M:%S')
    s.setdefault('seen', {})
    s['seen'] = {**s['seen'], 'browser': s['seen'].get('browser') or now, 'device': kind}
    if home_screen:
        s['seen']['home'] = s['seen'].get('home') or now
    db.set_setting('phone', s)
    return s
