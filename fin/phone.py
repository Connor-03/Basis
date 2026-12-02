"""Basis on a phone. A phone can't run Basis; it opens the copy running on a computer or home server, saved to its Home
Screen like an app. The two reach each other through Tailscale, a free app that links one person's own devices
privately (nothing passes through Basis's maker), and Tailscale's own https address (`tailscale serve`) gives the phone
the secure page that Home Screen apps and their alerts need. Only devices signed in to the same Tailscale account can
open it.

What this file does:
- finds the Tailscale command on Windows, macOS or Linux and reads `tailscale status --json`: is it signed in, this
  computer's name, which phones are on the same account and online;
- points Tailscale's https address at Basis (`tailscale serve --bg --https=443 http://127.0.0.1:<port>`), and hands
  back Tailscale's own link when serving still has to be switched on for the account;
- remembers that address in the setting 'phone', so the server answers requests for it (server.py allowed_hosts),
  and picks it up by itself when `tailscale serve` already points at Basis (the home server installer sets it up);
- records the phone's first visits, so the setup can tick off each step.

The setup itself is the page's (app.js phoneSetup); the computer's side of keeping Basis on is fin/servermode.py.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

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
        kind = (p.get('OS') or '').lower()
        if kind in ('ios', 'android'):
            phones.append({'name': p.get('HostName') or '', 'os': 'iPhone' if kind == 'ios' else 'Android', 'online': bool(p.get('Online'))})
    phones.sort(key=lambda p: (not p['online'], p['name']))
    state = d.get('BackendState') or ''
    return {'installed': True, 'running': state == 'Running', 'state': state, 'name': (me.get('DNSName') or '').rstrip('.'),
            'computer': me.get('HostName') or '', 'phones': phones, 'login': d.get('AuthURL') or None,
            'account': ((d.get('User') or {}).get(str(me.get('UserID'))) or {}).get('LoginName')}


def served():
    """What `tailscale serve` sends where: [(host, https port, local port)] for each address that proxies to this
    computer."""
    code, out = run(['serve', 'status', '--json'], 8)
    try:
        d = json.loads(out[out.index('{'):])
    except ValueError:
        return []
    found = []
    for hostport, web in (d.get('Web') or {}).items():
        host, _, port = hostport.rpartition(':')
        for h in (web.get('Handlers') or {}).values():
            m = re.match(r'^https?://(?:127\.0\.0\.1|localhost):(\d+)/?$', h.get('Proxy') or '')
            if m:
                found.append((host.lower(), int(port or 443), int(m.group(1))))
    return found


def _taken(port, local):
    """Another site already has this https port."""
    return any(p == port and lp != local for _, p, lp in served())


def serve(local, port=None):
    """Give Basis (on local port `local`) this computer's Tailscale https address, on https port `port` (else the first
    free one). Returns {'url', 'host', 'port'} when it worked, {'enable': link} when serving has to be switched on for
    the account first, or {'error': text}."""
    st = status()
    if not st.get('running'):
        return {'error': 'Tailscale is not signed in on this computer yet.'}
    port = port or next((p for p in PORTS if not _taken(p, local)), None)
    if port is None:
        return {'error': 'Tailscale already serves other sites on this computer at 443, 8443 and 8444.'}
    code, out = run(['serve', '--bg', f'--https={port}', f'http://127.0.0.1:{local}'], 25)
    link = re.search(r'https://login\.tailscale\.com/\S+', out)
    if code != 0 or link:
        if link:
            return {'enable': link.group(0).rstrip('.,')}
        return {'error': (out.strip() or 'Tailscale did not answer.')[:300]}
    name = st.get('name')
    if not name:
        return {'error': 'Tailscale did not give this computer a name. Turn on MagicDNS in the Tailscale admin console.'}
    return address(name, port)


def address(host, port):
    host = host.lower()
    return {'host': host, 'port': port, 'url': f'https://{host}/' if port == 443 else f'https://{host}:{port}/'}


def unserve(port):
    code, out = run(['serve', f'--https={port}', 'off'], 15)
    return code == 0


# ---- the saved address -----------------------------------------------------------------------------------------------
def saved(db):
    return db.setting('phone', {}) or {}


def hosts(db):
    """Host headers the phone sends: the Tailscale name, with its port when it isn't 443."""
    s = saved(db)
    if not s.get('host'):
        return set()
    return {s['host'], f"{s['host']}:{s.get('port') or 443}"}


def remember(db, addr):
    s = {**saved(db), **addr}
    s.setdefault('at', time.strftime('%Y-%m-%dT%H:%M:%S'))
    db.set_setting('phone', s)
    return s


def forget(db):
    """Stop: take Basis off its Tailscale address and drop the saved one."""
    s = saved(db)
    if s.get('port'):
        unserve(s['port'])
    db.set_setting('phone', {})


def refresh(db, local, heal=True):
    """At start: pick up a `tailscale serve` that already points at Basis, and when Basis came up on another port
    than the saved address points at, point it here again."""
    if not cli():
        return saved(db)
    mine = [(h, p) for h, p, lp in served() if lp == local]
    s = saved(db)
    if mine:
        host, port = next(((h, p) for h, p in mine if h == s.get('host')), mine[0])
        if s.get('host') != host or s.get('port') != port:
            s = remember(db, address(host, port))
    elif s.get('host') and heal:
        old = [(h, p) for h, p, lp in served() if h == s['host'] and p == s.get('port')]
        if old:                                          # it points at the port Basis had before: the same address, here
            r = serve(local, s['port'])
            if r.get('host'):
                s = remember(db, r)
    return s


def seen(db, ua, home_screen):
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
