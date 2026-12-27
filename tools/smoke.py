"""End-to-end check of the desktop program, on Windows or Linux, with no real accounts.

It builds the release files, runs the launcher from a copy of them against a stand-in SnapTrade (tools/mock_snaptrade.py)
and a stand-in for GitHub's release page, and walks through what a new user does: save a key, link a brokerage, first
sync. Then it installs an update, and an update that is broken on purpose to see the old version come back.

    python tools/smoke.py [--python PATH_TO_PYTHON] [--stage BUILT_APP_FOLDER] [--keep]
"""
import hashlib
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from fin import p256, premium  # noqa: E402
PY = os.path.abspath(sys.argv[sys.argv.index('--python') + 1]) if '--python' in sys.argv else sys.executable
WIN = sys.platform == 'win32'
MOCK, GH, APP = (int(os.environ.get('BASIS_TEST_PORT') or 8461) + n for n in range(3))
RELEASE = {}                                      # what the stand-in GitHub serves
SIGNER = 0x1234567890abcdef                        # a made-up signing key for the stand-in Premium server
FAILS = []


def ok(cond, what):
    print(('ok   ' if cond else 'FAIL ') + what, flush=True)
    if not cond:
        FAILS.append(what)


def call(path, body=None, host=None, plain=False, timeout=30):
    """(status, json) from the program. plain=True leaves out the header every write needs."""
    headers = {'Host': host or f'127.0.0.1:{APP}'}
    if not plain:
        headers.update({'X-Requested-With': 'finance', 'Origin': f"http://{host or f'127.0.0.1:{APP}'}"})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(f'http://127.0.0.1:{APP}{path}', data=data, headers=headers, method='POST' if data is not None else 'GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw[:1] in (b'{', b'[') else raw)
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, (json.loads(raw) if raw[:1] == b'{' else raw)
    except Exception as e:
        return 0, {'error': str(e)}


def wait(fn, seconds, what):
    end = time.time() + seconds
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.5)
    ok(False, f'waited {seconds}s for: {what}')
    return None


class GitHub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = RELEASE.get(self.path)
        self.send_response(200 if body is not None else 404)
        self.send_header('Content-Length', str(len(body or b'')))
        self.end_headers()
        self.wfile.write(body or b'')


def publish(app, version, change):
    """Put a made-up release on the stand-in GitHub: the installed files with `change` applied."""
    with open(os.path.join(app, 'MANIFEST.json'), encoding='utf-8') as f:
        names = [n for n in json.load(f)['files'] if n != 'MANIFEST.json']
    files = {}
    for rel in names:
        with open(os.path.join(app, rel), 'rb') as f:
            files[rel] = f.read()
    files['VERSION'] = (version + '\n').encode()
    change(files)
    publish_files(files, version)


def publish_files(files, version):
    manifest = {'version': version, 'files': {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.writestr(k, v)
        z.writestr('MANIFEST.json', json.dumps(manifest))
    blob, name = buf.getvalue(), f'basis-{version}-app.zip'
    base = f'http://127.0.0.1:{GH}'
    RELEASE.clear()
    RELEASE.update({'/' + name: blob, '/SHA256SUMS.txt': f'{hashlib.sha256(blob).hexdigest()}  {name}\n'.encode(),
                    '/latest': json.dumps({'tag_name': 'v' + version, 'body': f'Test release {version}.', 'html_url': base,
                                           'assets': [{'name': name, 'browser_download_url': f'{base}/{name}'},
                                                      {'name': 'SHA256SUMS.txt', 'browser_download_url': f'{base}/SHA256SUMS.txt'}]}).encode()})


def premium_answer(code, version, blob, signer=None, name=None):
    """What the maker's server says for one code: signed, under the SHA-256 of the code. The download goes beside it."""
    file = f'{"0a" * 20}/basis-premium-{version}.zip'
    body = json.dumps({'id': name or premium.name_of(code), 'version': version, 'file': file, 'sha256': hashlib.sha256(blob).hexdigest(), 'notes': 'Test'})
    r, s = p256.sign(signer or SIGNER, body.encode())
    RELEASE.update({f'/premium/{premium.name_of(code)}.json': json.dumps({'body': body, 'sig': (r.to_bytes(32, 'big') + s.to_bytes(32, 'big')).hex()}).encode(),
                    '/premium/' + file: blob})


def start_free(app):
    """The update checks start on GitHub's side, whichever Basis was built; upgrade() then moves between the two."""
    line = b"NAME = 'free'\n"
    with open(os.path.join(app, 'fin', 'edition.py'), 'wb') as f:
        f.write(line)
    path = os.path.join(app, 'MANIFEST.json')
    with open(path, encoding='utf-8') as f:
        manifest = json.load(f)
    manifest['files']['fin/edition.py'] = hashlib.sha256(line).hexdigest()
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(manifest, f)


def upgrade(app):
    """Settings, Upgrade: a code opens Premium, updates then come from there, and free Basis comes back."""
    good, other = 'BASIS-ABCD-EFGH-JKMN-PQRS', 'BASIS-0000-1111-2222-3333'
    cur = call('/api/status')[1]['version']

    def build(version, edition, extra):
        publish(app, version, lambda files: files.update({'fin/edition.py': f"NAME = '{edition}'\n".encode(), **extra}))
        return RELEASE[f'/basis-{version}-app.zip']

    def switch(to, version):
        before = call('/api/status')[1].get('started')
        r = call('/api/update', {'action': 'apply', 'to': to} if to else {'action': 'apply'})
        if r[0] != 200:
            return None
        return wait(lambda: (lambda d: d if d.get('app') == 'basis' and d.get('started') != before and d.get('version') == version else None)(call('/api/status')[1]), 180, 'the program to come back')

    blob = build(cur, 'premium', {'web/extra.js': b'// only in Premium\n', 'AGENTS.md': b'x\n'})
    RELEASE.clear()
    code, u = call('/api/update')
    ok(u['premium'] == {'edition': 'free', 'code': None, 'off': False}, 'Premium starts closed, with no code')
    ok(call('/api/update', {'action': 'apply', 'to': 'premium'})[0] == 400, 'without a code there is no Premium')
    ok(call('/api/update', {'action': 'code', 'code': 'hello'})[0] == 400, 'something that is not a code is refused')
    ok(call('/api/update', {'action': 'code', 'code': good})[0] == 400, 'a code nobody was given is refused')
    premium_answer(good, cur, blob, signer=SIGNER + 1)
    ok(call('/api/update', {'action': 'code', 'code': good})[0] == 400, 'an answer signed by someone else is refused')
    premium_answer(good, cur, blob, name=premium.name_of(other))
    ok(call('/api/update', {'action': 'code', 'code': good})[0] == 400, "another code's answer is refused")
    ok(call('/api/update')[1]['premium']['code'] is None, 'and none of them was kept')
    premium_answer(good, cur, blob)
    code, u = call('/api/update', {'action': 'code', 'code': good.lower().replace('-', ' ')})
    ok(code == 200 and u['premium']['code'] == 'BASIS-...-PQRS' and good not in json.dumps(u), 'a good code is kept, however it was typed, and not shown again')
    RELEASE['/premium/' + '0a' * 20 + f'/basis-premium-{cur}.zip'] = blob[:-1] + b'?'
    call('/api/update', {'action': 'apply', 'to': 'premium'})
    r = wait(lambda: (lambda d: d if d.get('error') and not d['busy'] else None)(call('/api/update')[1]), 30, 'the damaged download to be refused')
    ok(bool(r) and 'checksum' in r['error'] and not os.path.exists(os.path.join(app, 'web', 'extra.js')), f"a damaged download is not installed ({r and r['error']})")
    premium_answer(good, cur, blob)
    ok(bool(switch('premium', cur)), 'Premium goes in and the program restarts')
    code, u = call('/api/update')
    ok(u['premium']['edition'] == 'premium' and u['last'].get('switched') == 'premium' and os.path.exists(os.path.join(app, 'web', 'extra.js')), 'it is Premium now, with its own files')
    code, m = call('/api/model', timeout=90)
    ok(code == 200 and m['app']['edition'] == 'premium' and len(m['positions']) >= 14, 'the data is untouched')
    newer = '9.9.20'
    free_new = build(newer, 'free', {})
    premium_answer(good, cur, blob)
    ok(call('/api/update', {'action': 'check'})[1]['available'] is False, 'Premium does not look at the free releases')
    premium_answer(good, newer, free_new)
    call('/api/update', {'action': 'check'})
    call('/api/update', {'action': 'apply'})
    r = wait(lambda: (lambda d: d if d.get('error') and not d['busy'] else None)(call('/api/update')[1]), 30, 'the wrong edition to be refused')
    ok(bool(r) and 'other Basis' in r['error'], 'a free build is not taken for a Premium one')
    premium_answer(good, newer, build(newer, 'premium', {'web/extra.js': b'// newer\n'}))
    ok(call('/api/update', {'action': 'check'})[1]['available'] and bool(switch(None, newer)), 'a Premium update comes from the same place')
    del RELEASE[f'/premium/{premium.name_of(good)}.json']
    code, u = call('/api/update', {'action': 'check'})
    ok(code == 200 and u['premium']['off'] and not u['available'] and u['premium']['edition'] == 'premium', 'a code turned off stops the updates, Premium stays')
    build(cur, 'free', {})
    call('/api/update', {'action': 'apply', 'to': 'free'})
    r = wait(lambda: (lambda d: d if d.get('error') and not d['busy'] else None)(call('/api/update')[1]), 30, 'the older free version to be refused')
    ok(bool(r) and 'not out yet' in r['error'], 'going back never means an older version')
    build(newer, 'free', {})
    with open(os.path.join(app, 'MANIFEST.json'), encoding='utf-8') as f:
        ok('web/extra.js' in json.load(f)['files'], 'the file list knows what Premium brought')
    z = zipfile.ZipFile(io.BytesIO(RELEASE[f'/basis-{newer}-app.zip']))
    names = {n: z.read(n) for n in z.namelist() if n not in ('MANIFEST.json', 'web/extra.js', 'AGENTS.md')}
    publish_files(names, newer)
    ok(bool(switch('free', newer)), 'free Basis goes back in')
    code, u = call('/api/update')
    ok(u['premium']['edition'] == 'free' and u['premium']['code'] == 'BASIS-...-PQRS' and not os.path.exists(os.path.join(app, 'web', 'extra.js'))
       and not os.path.exists(os.path.join(app, 'AGENTS.md')), "Premium's files are gone and the code is still there")
    code, m = call('/api/model', timeout=90)
    ok(code == 200 and len(m['positions']) >= 14, 'the data is still untouched')


def estimates():
    """The overnight estimate's math, offline: a known model comes back out of the fit, and a futures and Bitcoin
    move since the last trade moves the price by it."""
    import math
    import random
    from fin import estimate

    class FakeDB:
        def __init__(self, settings):
            self.s = settings

        def setting(self, k, default=None):
            return self.s.get(k, default)

        def q(self, sql, args=()):
            return []                                     # no dividends

    rnd = random.Random(7)
    es = [rnd.gauss(0, 0.01) for _ in range(250)]
    btc = [rnd.gauss(0, 0.03) for _ in range(250)]
    y = [0.7 * a + 1.4 * b + rnd.gauss(0, 0.005) for a, b in zip(es, btc)]
    betas, r2 = estimate._fit(y, [es, btc])
    ok(abs(betas[0] - 0.7) < 0.1 and abs(betas[1] - 1.4) < 0.05 and r2 > 0.9, f'the estimate model is fit ({betas[0]:.2f}, {betas[1]:.2f})')
    t0 = time.time() - 6 * 3600                          # the stock last traded six hours ago
    estimate._BARS.update(at=time.time(), bars={'ES=F': [(t0 - 600, 5000.0)], 'BTC-USD': [(t0 - 600, 60000.0)]})
    quotes = {'XYZ': {'regularMarketPrice': 100.0, 'regularMarketTime': t0, 'regularMarketPreviousClose': 99.0},
              'ES=F': {'regularMarketPrice': 5050.0, 'regularMarketTime': time.time() - 60},
              'BTC-USD': {'regularMarketPrice': 57000.0, 'regularMarketTime': time.time() - 30}}
    db = FakeDB({'est_models': {'models': {'XYZ': {'factors': [['ES=F', 0.7], ['BTC-USD', 1.4]], 'r2': 0.9}}}})
    real = estimate.session
    estimate.session = lambda et=None: 'closed'
    try:
        e = estimate.compute(db, quotes, ['XYZ'])['quotes'].get('XYZ')
    finally:
        estimate.session = real
    want = 100 * math.exp(0.7 * math.log(1.01) + 1.4 * math.log(0.95))
    ok(bool(e) and abs(e['price'] - want) < 1e-6, f"a paused price is estimated from futures and Bitcoin ({e and round(e['price'], 2)})")
    from fin.analytics import live_price
    lp = live_price({**quotes['XYZ'], 'est': e})
    ok(lp['est'] and lp['live'] == e['price'] and lp['real'] == 100.0, 'the model uses it, and keeps the last trade')
    lp = live_price({**quotes['XYZ'], 'postMarketPrice': 101.0, 'postMarketTime': t0 + 60, 'est': e})
    ok(not lp['est'] and lp['live'] == 101.0, 'a newer real trade replaces it')
    # a spot fund starts from its 4 PM close, not a thin after-hours trade under it
    t1 = t0 + 3600
    estimate._BARS['bars']['BTC-USD'] = [(t0 - 600, 60000.0), (t1 - 600, 58000.0)]
    quotes['IBIT'] = {'regularMarketPrice': 40.0, 'regularMarketTime': t0, 'postMarketPrice': 37.0, 'postMarketTime': t1}
    db.s['est_models']['models']['IBIT'] = {'factors': [['ES=F', 0.0], ['BTC-USD', 1.0]], 'r2': 0.999}
    estimate.session = lambda et=None: 'closed'
    try:
        e = estimate.compute(db, quotes, ['IBIT'])['quotes'].get('IBIT')
    finally:
        estimate.session = real
    ok(bool(e) and abs(e['price'] - 40 * 57000 / 60000) < 1e-6 and e['close'] == 40.0 and e['base'] == 37.0,
       f"a spot fund is estimated from its close and Bitcoin since ({e and round(e['price'], 2)})")
    estimate.CURRENT.update(quotes={}, meta=None)


def stocks():
    """The stock analysis's math, offline: a made-up stock that fell 40% in one era of doom and peaked 30% over its old
    high in the euphoria after it gets the doom-era value and euphoria target those imply."""
    from datetime import date, timedelta
    from fin import db as dbm, stock
    tmp = tempfile.mkdtemp(prefix='basis-stock-')
    db = dbm.DB(os.path.join(tmp, 'finance.db'))
    stock.init(db)
    path = [('2015-01-01', 100), ('2020-02-20', 100), ('2020-03-16', 60), ('2020-06-30', 100), ('2021-02-10', 130),
            ('2021-06-30', 110), ('2026-10-20', 110), ('2026-11-20', 88), ('2026-11-24', 88)]
    pts = [(date.fromisoformat(d), v) for d, v in path]
    rows, d = [], pts[0][0]
    while d <= pts[-1][0]:
        if d.weekday() < 5:
            i = max(k for k in range(len(pts)) if pts[k][0] <= d)
            (a, va), (b, vb) = pts[i], pts[min(i + 1, len(pts) - 1)]
            v = va if b == a else va + (vb - va) * (d - a).days / (b - a).days
            rows += [('TST', d.isoformat(), v, v), ('VOO', d.isoformat(), 100 * 1.0004 ** len(rows), 100 * 1.0004 ** len(rows))]
        d += timedelta(days=1)
    db.many('INSERT INTO stock_daily(symbol, d, close, adj) VALUES(?,?,?,?)', rows)
    vd, vc, va = stock.daily(db, 'VOO')
    doom = {'cycle': {'eras': [{'start': '2020-02-24', 'peak_date': '2020-03-16', 'end': '2020-08-07', 'peak': 94, 'name': 'COVID crash'}],
                      'current': {'start': '2026-11-02', 'peak_date': '2026-11-20', 'peak': 81, 'end': None, 'era': True}}}
    eu = {'cycle': {'past': [{'start': '2020-11-27', 'peak_date': '2021-02-10', 'end': '2021-04-16', 'peak': 80, 'era': True, 'name': 'Vaccine rally'}]}}
    a = stock.analyze(db, 'TST', {'today': '2026-11-24', 'price': 88.0, 'doom': doom, 'euphoria': eu, 'voo': stock.Series(vd, vc, va)})
    era, now = a['doom_eras'][0], a['doom_eras'][-1]
    ok(abs(era['fall'] + 0.40) < 1e-9 and abs(era['over'] - 0.30) < 1e-9, f"an era's fall and the euphoria peak after it are read ({era['fall']:.2f}, {era['over']:.2f})")
    ok(now['open'] and abs(now['fall'] + 0.20) < 1e-9, 'the doom cycle that is on is measured the same way')
    r = a['range']
    dm, tm = r['doom_methods'][0], r['target_methods'][0]
    ok(abs(dm['value'] - 66) < 1e-6 and abs(tm['value'] - 143) < 1e-6 and r['doom_value'] is None and r['target'] is None and not r['doom_solid'],
       f"each reading follows from them ({dm['value']:.2f}, {tm['value']:.2f}); one era is too few for a value")
    ok(stock._usable([20, 400, 30, 25], 300) == [20, 30, 25] and stock._usable([20, 400, 30], 300) == [], 'extreme P/Es are left out, and so is a reading that is often extreme')
    # closes kept by 1.0.8, which did not note a stock's splits, are read again at once: past earnings need them
    class Y:
        n = 0

        def history(self, s, start):
            self.n += 1
            return {'bars': [('2026-11-20', 10.0, 10.0)], 'splits': [('2024-06-10', 10.0)], 'divs': [], 'type': 'EQUITY', 'name': s}
    y = Y()
    stock._put(db, 'OLD', 'daily', {'last': '2026-11-20', 'full': time.time(), 'events': '', 'type': 'EQUITY', 'name': 'Old'})
    stock._daily(db, y, 'OLD')
    stock._daily(db, y, 'OLD')
    ok(y.n == 1 and stock._cached(db, 'OLD', 'daily')[0]['splits'] == [['2024-06-10', 10.0]], 'after an update from 1.0.8 a stock\'s splits are read at once, one time')
    shutil.rmtree(tmp, ignore_errors=True)


def split_math():
    """One split, two dates: Yahoo first dates it the day before the stock trades at the new price, or lists both days."""
    from fin import db as dbm, market, sync
    tmp = tempfile.mkdtemp(prefix='basis-split-')
    db = dbm.DB(os.path.join(tmp, 'finance.db'))
    kept = lambda s: db.tuples('SELECT d, ratio FROM splits WHERE symbol=? ORDER BY d', (s,))                    # noqa: E731
    ok(market.once([('2023-10-13', 0.1), ('2023-10-16', 0.1)]) == [('2023-10-16', 0.1)], 'a split listed on two days counts once, on the later one')
    two = [('2026-01-05', 2.0), ('2026-01-08', 3.0), ('2026-02-05', 2.0)]
    ok(market.once(two) == two, 'splits of another ratio, or weeks apart, are each their own')

    class Moved:
        day = '2026-11-19'

        def history(self, s, start):
            return {'bars': [('2026-11-20', 10.0, 10.0)], 'splits': [(self.day, 8.0)] if self.day else [], 'divs': [], 'type': 'EQUITY', 'name': s, 'currency': 'USD'}
    was, sync.YH = sync.YH, Moved()
    try:
        db.many('INSERT INTO splits(symbol, d, ratio) VALUES(?,?,?)', [('OLD', '2023-10-13', 0.1), ('OLD', '2023-10-16', 0.1), ('OLD', '2025-10-16', 0.1)])
        sync.history(db, ['MOVE'], '2026-11-01', force=True, log=lambda *a: None)
        first = kept('MOVE')
        Moved.day = '2026-11-20'
        sync.history(db, ['MOVE'], '2026-11-01', force=True, log=lambda *a: None)
        ok(first == [('2026-11-19', 8.0)] and kept('MOVE') == [('2026-11-20', 8.0)], 'a split Yahoo moves to a later day replaces the one kept before')
        Moved.day = None
        sync.history(db, ['MOVE'], '2026-11-01', force=True, log=lambda *a: None)
        ok(kept('MOVE') == [('2026-11-20', 8.0)], 'and stays when an answer leaves it out')
        ok(kept('OLD') == [('2023-10-16', 0.1), ('2025-10-16', 0.1)], 'doubles kept from before are cleaned up')
        # Yahoo restates the days before a split, and the adjusted closes before a dividend: Basis reads them all again
        days = [f'2026-11-{d:02d}' for d in range(2, 29)]

        class Scale:
            close, adj, asked, upto = 1.0, 1.0, [], 20

            def history(self, s, start):
                self.asked.append(start)
                return {'bars': [(d, 100.0 * self.close, 100.0 * self.close * (self.adj if d < '2026-11-21' else 1)) for d in days[:self.upto] if d >= start],
                        'splits': [], 'divs': [], 'type': 'EQUITY', 'name': s, 'currency': 'USD'}
        y = sync.YH = Scale()
        read = lambda **kw: ([setattr(Scale, k, v) for k, v in kw.items()], Scale.asked.clear(),                     # noqa: E731
                             sync.history(db, ['SCALE'], '2026-11-02', force=True, log=lambda *a: None), list(y.asked))[-1]
        row = lambda d: db.tuples("SELECT close, adj FROM prices WHERE symbol='SCALE' AND d=?", (d,))[0]             # noqa: E731
        ok(read() == ['2026-11-02'] and read(upto=22) == ['2026-11-11'], 'prices that still fit are read for the last 10 days only')
        ok(read(upto=24, adj=0.99) == ['2026-11-13', '2026-11-02'] and row('2026-11-03') == (100.0, 99.0) and row('2026-11-23') == (100.0, 100.0),
           'after a dividend the whole history is read again, so a return over it counts the dividend')
        ok(read(upto=26, close=0.1) == ['2026-11-15', '2026-11-02'] and abs(row('2026-11-03')[0] - 10.0) < 1e-9, 'after a split too, so no old price stays on the old scale')
        ok(read() == ['2026-11-17'], 'and then only the last days again')
        db.x("UPDATE symbols SET whole_at=NULL WHERE symbol='SCALE'")
        ok(read() == ['2026-11-02'] and read() == ['2026-11-17'], 'prices from an older version are read whole once')
    finally:
        sync.YH = was
    shutil.rmtree(tmp, ignore_errors=True)


def wallet_math():
    """A Bitcoin wallet's transactions (Sparrow's CSV): read, and lined up with withdrawals from another account."""
    from types import SimpleNamespace
    from fin import analytics, imports
    csv_ = (b'Date (UTC),Label,Value,Balance,Fee,Value (USD),Txid\n'
            b'2026-01-05 21:00:00,From the exchange,399000,399000,,,aa\n2026-01-06 10:00:00,Bought elsewhere,200000,599000,,,bb\n'
            b'2026-02-02 17:00:00,Back,-599000,0,1000,,cc\n\n# Historical USD values are approximate.\n')
    rows = imports.parse_wallet(csv_)
    ok(imports.sniff(csv_) == 'wallet' and [r['sats'] for r in rows] == [399000, 200000, -599000] and rows[2]['fee'] == 1000,
       'a Sparrow wallet export is recognized and read, footer left out')
    ev = imports._wallet_event(rows[1])
    ok(ev['kind'] == 'transfer_sec' and ev['symbol'] == 'BTC-USD' and abs(ev['qty'] - 0.002) < 1e-12 and ev['note'] == 'Bought elsewhere',
       'each transaction is coins moved in or out, with its label')
    t = lambda d, side, q, note=None: {'date': d, 'symbol': 'BTC-USD', 'side': side, 'qty': q, 'sub': 'transfer', 'note': note}
    broker = SimpleNamespace(trades=[t('2026-01-05', 'out', 0.004), t('2026-02-02', 'in', 0.00598)])
    wallet = SimpleNamespace(trades=[t('2026-01-05', 'in', 0.00399, 'From the exchange'), t('2026-01-06', 'in', 0.002, 'Bought elsewhere'),
                                     t('2026-02-02', 'out', 0.00599, 'Back')])
    px = SimpleNamespace(_factor=lambda sym, d: 1.0)
    deals = analytics._coin_deals([broker, wallet], ['Broker', 'Vault'], lambda s: True, px,
                                  ['2026-01-05', '2026-01-06', '2026-02-02'])['BTC-USD']
    m1, r, m2 = deals['2026-01-05'][0], deals['2026-01-06'][0], deals['2026-02-02'][0]
    ok(m1['kind'] == 'move' and (m1['from'], m1['to']) == ('Broker', 'Vault') and abs(m1['got'] - 0.00399) < 1e-12
       and r['kind'] == 'in' and r['note'] == 'Bought elsewhere' and m2['kind'] == 'move' and (m2['from'], m2['to']) == ('Vault', 'Broker'),
       'a withdrawal and the wallet deposit it became are one move, both ways; coins from elsewhere are received')


def finder_math():
    """Stock Finder: picks, modes and lenses over a few stocks (no network)."""
    from fin import finder as fd
    rows = [
        {'sym': 'A', 'cats': ['ai', 'owned'], 'eps': 3.0, 'feps': 3.0, 'known': True, 'ps': 1.5, 'cap': 9e9, 'lot': 5000, 'off_high': -0.3, 'vol': 1e6},
        {'sym': 'B', 'cats': ['bitcoin'], 'eps': -1.0, 'known': True, 'ps': 0.8, 'cap': 5e9, 'lot': 900, 'off_high': -0.5, 'vol': 2e6},
        {'sym': 'C', 'cats': ['ai', 'bitcoin'], 'eps': 2.0, 'feps': 2.0, 'known': True, 'ps': 1.1, 'cap': 1e9, 'lot': 20000, 'off_high': -0.25, 'vol': 3e6},
        {'sym': 'D', 'cats': ['oil'], 'eps': 5.0, 'feps': 5.0, 'known': True, 'ps': 0.5, 'cap': 2e10, 'lot': 7000, 'off_high': -0.05, 'vol': 5e6},
    ]
    syms = lambda r: [x['sym'] for x in r['rows']]
    ok(syms(fd.query(rows, ['ai', 'bitcoin'], 'only', 'big')) == ['A', 'B', 'C'], 'any of the picks, the biggest first')
    ok(syms(fd.query(rows, ['ai', 'bitcoin'], 'all', 'big')) == ['C'], 'all of the picks: only a stock in both')
    ok(syms(fd.query(rows, ['bitcoin'], 'favor', 'big')) == ['B', 'C', 'D', 'A'], 'favor: the picks first, the rest after')
    ok(syms(fd.query(rows, [], 'only', 'dip')) == ['A', 'C'], 'buy the dip: profitable companies 20% or more off their high, deepest first')
    ok(syms(fd.query(rows, [], 'only', 'big', own='hide')) == ['D', 'B', 'C'], 'what you own can be left out')


def finder_extras_math():
    """Stock Finder extras: cheap for its industry, the next earnings day, your own lens, who's buying, the market
    against GDP (no network: fixed rows)."""
    from datetime import date as _d, datetime as _dt, timezone as _tz
    from fin import finder as fd
    soft = [{'sym': f'W{i}', 'industry': 'Software', 'sector': 'Technology', 'ps': 8.0 + i, 'cats': []} for i in range(8)]
    steel = [{'sym': f'T{i}', 'industry': 'Steel', 'sector': 'Basic Materials', 'ps': 0.5 + i * 0.1, 'cats': []} for i in range(3)]
    cheap = {'sym': 'CHEAP', 'industry': 'Software', 'sector': 'Technology', 'ps': 5.0, 'cats': []}
    rows = soft + steel + [cheap]
    fd.peers(rows)
    ok(abs(cheap['ps_peer'] - 11.0) < 1e-9 and cheap['ps_rel'] < fd.PEER_BAR and 'cheapind' in cheap['cats'] and 'cheapind' not in soft[7]['cats'],
       'cheap for its industry: 5 times sales is under 80% of software\'s median of 11')
    ok(steel[0]['ps_peer'] == fd._median([r['ps'] for r in rows]), 'an industry with fewer than 8 stocks priced to sales falls back to everyone (its sector is thin too)')
    ts = lambda iso: _dt(*map(int, iso.split('-')), 13, tzinfo=_tz.utc).timestamp()
    today = _d(2026, 12, 10)
    ok(fd.next_earnings({'earnings': ts('2026-10-30'), 'earn_next': ts('2027-01-29'), 'earn_est': True}, today) == ('2027-01-29', True)
       and fd.next_earnings({'earnings': ts('2026-12-17'), 'earn_next': ts('2027-03-01')}, today) == ('2026-12-17', False)
       and fd.next_earnings({'earnings': ts('2026-10-30')}, today) == (None, False),
       'the next earnings day is the first one still to come, marked when it is Yahoo\'s estimate')
    base = lambda sym, **kw: {'sym': sym, 'cats': [], 'known': True, **kw}
    pool = [base('SOON', next_earn='2026-12-20', ps=1.0), base('LATER', next_earn='2027-02-10', ps=1.0), base('NONE', ps=1.0)]
    got = [r['sym'] for r in fd.query(pool, [], 'only', 'big', earn_days=30, today=today)['rows']]
    ok(sorted(got) == ['LATER', 'NONE'], 'Earnings: a stock reporting within the days picked is left out, one with no date stays')
    mine = fd.clean_mine({'limits': {'ps_max': 4, 'div_min': 0.03, 'bogus': 1, 'fpe_max': 'x'}, 'sort': 'div'})
    ok(mine == {'limits': {'ps_max': 4.0, 'div_min': 0.03}, 'sort': 'div'}, 'your own lens keeps only known limits with numbers')
    pool = [base('A', ps=3.0, div=0.05), base('B', ps=3.5, div=0.04), base('C', ps=6.0, div=0.08), base('D', ps=2.0, div=None), base('E', ps=1.0, div=0.02)]
    got = [r['sym'] for r in fd.query(pool, [], 'only', 'mine', mine=mine)['rows']]
    ok(got == ['A', 'B'], 'your own lens: past every limit (a missing dividend fails one), sorted your way, highest dividend first')
    us = [{'sym': 'GOOGL', 'long': 'Alphabet Inc.', 'country': 'United States', 'cap': 3e12}, {'sym': 'GOOG', 'long': 'Alphabet Inc.', 'country': 'United States', 'cap': 3e12},
          {'sym': 'X', 'long': 'X Corp', 'country': 'United States', 'cap': 1e12}, {'sym': 'TSM', 'long': 'Taiwan Semi', 'country': 'Taiwan', 'cap': 2e12}]
    g = fd.market_to_gdp(us, {'value': 2e12, 'q': '2026-07-01'})
    ok(g['cap'] == 4e12 and g['ratio'] == 2.0 and g['companies'] == 2 and fd.market_to_gdp(us, {}) is None,
       'market to GDP: US companies only, a company with two share classes counted once')
    part = us + [{'sym': 'NEW', 'long': 'Not read yet', 'cap': 6e11}]
    ok(fd.market_to_gdp(part, {'value': 2e12}) and fd.market_to_gdp(part + [{'sym': 'NEW2', 'long': 'Nor this', 'cap': 1e12}], {'value': 2e12}) is None,
       'and there is no answer while the country of over a tenth of the market is still to be read')
    now = _dt(2026, 12, 10, tzinfo=_tz.utc).timestamp()
    tx = [{'startDate': {'raw': now - 10 * 86400}, 'transactionText': 'Purchase at price 12.50 per share.', 'value': {'raw': 50000}},
          {'startDate': {'raw': now - 20 * 86400}, 'transactionText': 'Sale at price 14.00 per share.', 'value': {'raw': 90000}},
          {'startDate': {'raw': now - 30 * 86400}, 'transactionText': 'Stock Award(Grant) at price 0.00 per share.'},
          {'startDate': {'raw': now - 400 * 86400}, 'transactionText': 'Purchase at price 9.00 per share.', 'value': {'raw': 10000}}]
    ins = fd.insider_buys(tx, now)
    ok(ins['ins_buys'] == 1 and ins['ins_value'] == 50000 and ins['ins_last'] == '2026-11-30',
       'insiders bought: open-market purchases in the last 6 months only (sales, grants and older buys left out)')
    sl = fd.slim({'sym': 'Q', 'ps': 3.0, 'about': 'Long text'})
    ok(sl['ps'] == 3.0 and 'about' not in sl, 'the page gets only the figures it shows')


def core_cash():
    """Fidelity's core money market fund is in its SnapTrade cash balance already: never counted twice."""
    from fin.snaptrade import with_core
    ok(with_core(85.48, 85.48) == 85.48 and with_core(100.0, 85.48) == 100.0, 'a balance that includes the core fund is not added to again')
    ok(with_core(0.0, 85.48) == 85.48, 'a balance that leaves the core fund out gets it added')


def glory_options_math():
    """Glory Days: a call you bought counts at its worth on its last day with its stock back at the high-day price, and
    the broker's list of contracts fills in the ones the activity rows don't have yet."""
    from fin import analytics as an

    class P:
        star, now = {'IBIT': 50.0, 'QQQ': 30.0}, {'IBIT': 40.0, 'QQQ': 8.0}
        splits = {}

        def on(self, s, d):
            return self.star.get(s) if d <= '2026-01-02' else self.now.get(s)

        def px(self, s, d):
            return self.on(s, d)

        def _factor(self, s, d):
            return 1.0
    dates = ['2026-01-02', '2026-01-05', '2026-01-06']
    call = ('IBIT 2027-06-18 C 30', 'IBIT', 'C', 30.0, '2027-06-18', 1.0)
    put = ('QQQ 2027-09-17 P 40', 'QQQ', 'P', 40.0, '2027-09-17', 1.0)
    # the high day: 10 IBIT and $100. Then the shares are sold at $40 for a call that cost $100 (and later a put for $50)
    acct = {'dates': dates, 'value': [600.0, 500.0, 480.0], 'account': 'A', '_gflows': [],
            '_glory': [({'IBIT': 10.0}, 100.0, 0.0, ()), ({}, 400.0, 0.0, (call + (100.0,),)),
                       ({}, 350.0, 0.0, (call + (80.0,), put + (50.0,)))]}
    transit = {'dates': dates, 'value': [0.0, 0.0, 0.0], 'account': 'In transit', '_gflows': [],
               '_glory': [({}, 0.0, 0.0)] * 3}             # the older three-part days still work
    hist = {'dates': dates, 'value': [600.0, 500.0, 480.0], 'flow': [0.0, 0.0, 0.0]}
    g = an._glory(hist, [acct, transit], P())
    ok(g and abs(g['raw'][1] - (400 + 100 * (50 - 30))) < 1e-6,
       f"a call counts at what it would be worth with its stock back at the high-day price ({g and g['raw'][1]})")
    ok(abs(g['raw'][2] - (350 + 2000 + 100 * (40 - 30))) < 1e-6 and abs(g['effect'][1] - (2400 - 600)) < 1e-6,
       'a put counts at what it would be in the money then, and buying the call adds its worth less its cost')
    opts = [{'key': call[0], 'underlying': 'IBIT', 'right': 'C', 'strike': 30.0, 'expiry': call[4], 'qty': 1.0, 'value': 80.0},
            {'key': put[0], 'underlying': 'QQQ', 'right': 'P', 'strike': 40.0, 'expiry': put[4], 'qty': 1.0, 'value': 50.0}]
    sm = an._glory_summary(g, [], P(), hist, dates[-1], opts)
    ok([(b['expiry'], round(b['worth'])) for b in sm['calls_by']] == [('2027-06-18', 2000), ('2027-09-17', 1000)] and round(sm['calls_worth']) == 3000,
       'what the contracts add, by the day each expires')
    row = next(r for r in sm['rows'] if r.get('option', {}).get('key') == call[0])
    ok(round(row['worth']) == 2000 and round(row['upside']) == 1920 and row['qty_high'] == 0, 'the call has its own row: worth back at the high, and what that adds')

    class Rp:
        def open_options(self):
            return [{'key': 'SPY 2027-03-19 C 600', 'underlying': 'SPY', 'expiry': '2027-03-19', 'right': 'C', 'strike': 600.0,
                     'qty': 5.0, 'cost': 1800.0}]

    def opt(sym, exp, right, strike, units, price, avg):
        return {'instrument': {'kind': 'option', 'option_type': 'CALL' if right == 'C' else 'PUT', 'strike_price': str(strike),
                               'expiration_date': exp, 'multiplier': '100', 'underlying': {'symbol': sym}},
                'units': str(units), 'price': str(price), 'cost_basis': str(avg)}
    snap = [opt('SPY', '2027-03-19', 'C', 600, 7, 1.78, (1800 + 2 * 183) / 700), opt('ACME', '2028-01-21', 'C', 8, 1, 3.4, 3.65),
            opt('XYZ', '2026-12-18', 'C', 65, -2, 0.03, 0.02), opt('OLD', '2025-01-17', 'C', 5, 1, 0.0, 1.0)]

    class D:
        def one(self, q, args=()):
            return {'options': json.dumps(snap)}
        def tuples(self, q, args=()):
            return []
    evs = {e['option']['key']: e for e in an._pending_options(D(), {'id': 1}, Rp(), '2026-12-01')}
    ok(sorted(evs) == ['ACME 2028-01-21 C 8', 'SPY 2027-03-19 C 600', 'XYZ 2026-12-18 C 65'], f'the contracts the rows lack, none expired ({sorted(evs)})')
    ib, asst, intc = evs['SPY 2027-03-19 C 600'], evs['ACME 2028-01-21 C 8'], evs['XYZ 2026-12-18 C 65']
    ok(ib['qty'] == 2 and ib['code'] == 'BTO' and abs(ib['amount'] + 366) < 0.01, f"two more calls at what they cost beyond the five the rows have ({ib['amount']:.2f})")
    ok(asst['side'] == 'buy' and abs(asst['amount'] + 365) < 0.01 and intc['code'] == 'STO' and abs(intc['amount'] - 4) < 0.01,
       'a new call bought and a new call sold, at the broker\'s cost')


def btc_options_math():
    """The Bitcoin tab: calls you bought on bitcoin funds and companies count as temporary sats (bitcoin in 100 shares
    times delta) in the stack's total, each day and each reading, and their parts add up."""
    import tempfile as tf
    from datetime import date, datetime, timezone
    from fin import bitcoin as bt
    from fin import options as optlib
    from fin.db import DB
    longs = [{'key': 'IBIT 2027-06-18 C 40', 'underlying': 'IBIT', 'right': 'C', 'strike': 40.0, 'expiry': '2027-06-18', 'qty': 3.0,
              'value': 3 * 100 * 4.0, 'mark': 4.0, 'underlying_price': 38.0},
             {'key': 'IBIT 2027-06-18 C 40', 'underlying': 'IBIT', 'right': 'C', 'strike': 40.0, 'expiry': '2027-06-18', 'qty': 2.0,
              'value': 2 * 100 * 4.0, 'mark': 4.0, 'underlying_price': 38.0},
             {'key': 'NVDA 2027-06-18 C 200', 'underlying': 'NVDA', 'right': 'C', 'strike': 200.0, 'expiry': '2027-06-18', 'qty': 1.0,
              'value': 900.0, 'mark': 9.0, 'underlying_price': 180.0}]
    bps = 0.0005
    o = bt.option_sats(longs, lambda s: {'regularMarketPrice': 38.0} if s == 'IBIT' else {}, {'IBIT': bps}, '2026-12-01')
    r = o and o['rows'][0]
    ok(o and len(o['rows']) == 1 and r['qty'] == 5, 'contracts on a bitcoin fund are counted, one row across accounts; a stock with no bitcoin is not')
    t = (date(2027, 6, 18) - date(2026, 12, 1)).days / 365
    back = r and optlib.bs(38.0, 40.0, t, r['iv'], 0.04, 'C')[0]
    ok(r and abs(back - 4.0) < 0.01 and 0.3 < r['delta'] < 0.8, f"the volatility its price implies prices it back (delta {r and round(r['delta'], 3)})")
    ok(r and abs(r['sats'] - 5 * 100 * bps * 1e8 * r['delta']) < 1 and abs(o['full'] - 5 * 100 * bps * 1e8) < 1,
       'sats now: the bitcoin in its shares times its delta; up to: all of it')
    held = {r['key']: {'underlying': 'IBIT', 'right': 'C', 'strike': 40.0, 'expiry': '2027-06-18', 'held': [['2026-11-27', 5.0]],
                       'px': [['2026-11-27', 30.0], ['2026-11-30', 38.0], ['2026-12-01', 38.0]]}}
    days = ['2026-11-26', '2026-11-27', '2026-11-30', '2026-12-01']
    key = r['key']
    x = bt._opt_days(held, days, {'IBIT': bps}, o, {}, [None] * 4)[key]
    ok(x['q'] == [0, 5, 5, 5] and 0 < x['one'][1] < x['one'][2] and abs(5 * x['one'][-1] - o['sats']) < 1e-6,
       'each day of a call: none before the first, more as the stock climbs, today as now')
    row = {'symbol': 'IBIT', 'kind': 'fund', 'qty': 100.0, 'bps': bps, 'sats': 100 * bps * bt.COIN, 'acct_qty': {'A': 100.0}}
    m = {'btc_held': {'IBIT': [['2026-11-26', 100.0]]}, 'btc_opts': held, 'history': {'dates': days}}
    st = bt._stack(m, {'IBIT': bps}, [row], row['sats'], opt=o)
    ok(st['sats'][0] == round(row['sats']) and abs(st['sats'][-1] - row['sats'] - o['sats']) <= 1 and st['opt'][0] == 0 and abs(st['opt'][-1] - o['sats']) <= 1
       and all(abs(sum(v[i] for v in st['by'].values()) - st['sats'][i]) <= 2 for i in range(4)), 'the stack is shares and calls together, and its holdings add up to it')
    ok(all(abs(st['sats'][i] - st['sats'][i - 1] - st['from_trades'][i] - st['from_shares'][i]) <= 3 for i in (1, 2, 3))
       and st['trades'][-1] == st['sats'][-1] and [(e['date'], e['symbol'], e['qty']) for e in st['events']][-1] == ('2026-11-27', key, 5),
       'a day\'s change splits into buying the calls and their delta moving')
    sold = bt._stack({**m, 'btc_opts': {key: {**held[key], 'held': [['2026-11-27', 5.0], ['2026-12-01', 0.0]]}}}, {'IBIT': bps}, [row], row['sats'])
    ok(sold['sats'][-1] == round(row['sats']) and sold['from_shares'][-1] == 0 and sold['events'][-1]['qty'] == -5 and sold['opt'][2] > 0,
       'calls sold come off the stack as a sale')
    db = DB(os.path.join(tf.mkdtemp(prefix='basis-stack-'), 's.db'))
    state = {'btc': 76000.0, 'sats': row['sats'], 'rows': [row], 'opt': o}
    bt.record_stack(db, state)
    by = json.dumps({'IBIT': [100.0, bps, {'A': 100.0}]})
    t1, t0 = int(time.time()) - 600, int(datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc).timestamp())
    db.x('INSERT INTO btc_stack VALUES (?,?,?)', (t1, row['sats'], '{"btc":76000,"by":%s,"opt":%d}' % (by, o['sats'] / 2)))
    db.x('INSERT INTO btc_stack VALUES (?,?,?)', (t0, row['sats'], '{"btc":76000,"by":%s}' % by))
    pts = bt.stack_points(db, 0, lambda: st)
    ok(len(pts) == 3 and all(abs(p[1] - sum(q[0] * q[1] for q in p[3].values()) * bt.COIN) <= 2 and p[3][key][0] == 5 for p in pts)
       and abs(pts[2][1] - row['sats'] - o['sats']) <= 1 and abs(pts[1][4] - o['sats'] / 2) <= 1 and abs(pts[0][4] - st['opt'][2]) <= 1,
       'every reading is the whole stack, the ones from before contracts were kept too')
    ok(bt._day_opts(st, int(datetime(2026, 11, 27, 15, 0, tzinfo=timezone.utc).timestamp())) == {}, 'before the close of the day a call was bought, none')


def figures_math():
    """A treasury company's own figures changing: logged once per change, and split into the bitcoin it bought, its new
    shares and what it owes, which with Bitcoin's price add up to the day's move in a holding's sats."""
    import tempfile as tf
    from fin import bitcoin
    from fin.db import DB
    db = DB(os.path.join(tf.mkdtemp(prefix='basis-figs-'), 'f.db'))
    bitcoin._FIG_LAST.clear()
    co = lambda h, s, o: {'held': h, 'shares': s, 'owed': o, 'verified': True, 'source': {'by': 'Acme'}}
    bitcoin.log_figures(db, 'ACME', co(1000.0, 1e6, 20e6), now=1_000)
    bitcoin.log_figures(db, 'ACME', co(1000.0, 1e6 * (1 + 1e-9), 20e6), now=2_000)      # float noise: no change
    bitcoin.log_figures(db, 'ACME', co(1010.0, 1.02e6, 18e6), now=3_000)
    fl = bitcoin.figures(db)['ACME']
    ok([f['ts'] for f in fl] == [1_000, 3_000], 'a company\'s figures are kept once per real change')
    q, p0, p1 = 50.0, 40_000.0, 44_000.0
    b0, b1 = bitcoin._co_bps(fl[0], p0), bitcoin._co_bps(fl[1], p1)
    parts = bitcoin._fig_parts(fl[0], fl[1], q, p1)
    price = q * (bitcoin._co_bps(fl[0], p1) - b0) * bitcoin.COIN
    whole = q * (b1 - b0) * bitcoin.COIN
    ok(parts['btc'] == 10 and parts['shares'] == 20_000 and parts['usd'] == -2_000_000 and parts['diluted'] < 0 < parts['bought']
       and abs(price + parts['bought'] + parts['diluted'] + parts['owed_sats'] - whole) <= 2,
       'bought, new shares and what it owes, with the price, add up to the move in sats')
    model = {'btc_held': {'ACME': [['2026-01-01', q]]}, 'history': {'dates': ['2026-01-01', '2026-01-02']}}
    fl[0]['day'], fl[1]['day'] = '2025-12-31', '2026-01-02'
    row = {'symbol': 'ACME', 'kind': 'company', 'held': 1010.0, 'shares': 1.02e6, 'owed': 18e6, 'source': {'by': 'Acme'}, 'sats': q * b1 * bitcoin.COIN}
    st = bitcoin._stack(model, {'ACME': b1}, [row], row['sats'], {'2026-01-01': p0, '2026-01-02': p1}, p1, {'ACME': fl})
    ev = st['co_events']
    ok(len(ev) == 1 and ev[0]['date'] == '2026-01-02' and ev[0]['bought'] == parts['bought'] and st['btc'] == [p0, p1]
       and abs(st['by']['ACME'][0] - q * b0 * bitcoin.COIN) <= 1,
       'the stack uses each day\'s figures and shows the day they changed')


def fx_region_math():
    """Other currencies and countries, offline: trades and cash in Canadian dollars become US dollars at that day's
    rate, pence count a hundredth of a pound, and a Canadian brokerage, account type or currency makes the country
    Canada until you pick one."""
    import tempfile
    from fin import analytics, fx, region, snaptrade
    from fin.db import DB
    ok(fx.unit('GBp') == ('GBP', 0.01) and fx.pair('CAD') == 'CADUSD=X' and not fx.foreign(None) and fx.foreign('CAD'),
       'currency codes and their rate symbols')
    tot, miss = fx.in_dollars([(100, 'USD'), (100, 'CAD'), (5, 'EUR')], {'CAD': 0.7})
    ok(abs(tot - 170) < 1e-9 and miss == {'EUR'}, 'cash in two currencies adds up in dollars, one without a rate is named')
    ev = snaptrade.normalize({'type': 'BUY', 'trade_date': '2026-11-02', 'symbol': {'symbol': 'SHOP.TO'}, 'units': 2,
                              'price': 200.0, 'amount': -400.0, 'currency': {'code': 'CAD'}})
    ok(ev and ev.get('currency') == 'CAD', 'a SnapTrade trade in Canadian dollars says so')

    class P:
        def px(self, s, d):
            return {'2026-11-02': 0.70, '2026-11-03': 0.72}.get(d) if s == 'CADUSD=X' else None
    evs = [dict(ev), {'date': '2026-11-03', 'amount': 50.0, 'kind': 'income', 'currency': 'CAD'}, {'date': '2026-11-03', 'amount': 9.0, 'kind': 'income'}]
    analytics._in_dollars(evs, P())
    ok(abs(evs[0]['amount'] + 280) < 1e-9 and abs(evs[0]['price'] - 140) < 1e-9 and abs(evs[1]['amount'] - 36) < 1e-9 and evs[2]['amount'] == 9.0,
       "each event at its own day's rate, dollar events untouched")
    db = DB(os.path.join(tempfile.mkdtemp(prefix='basis-region-'), 'r.db'))
    ok(region.country(db) == ('US', 'default'), 'no accounts: the United States')
    db.x("INSERT INTO snap_accounts(snap_id, institution, name, meta) VALUES('a', 'Robinhood', 'Individual', '{}')")
    ok(region.detect(db)[0] == 'US', 'a US brokerage stays the United States')
    db.x("INSERT INTO snap_accounts(snap_id, institution, name, meta) VALUES('b', 'Questrade', 'Margin', '{}')")
    ok(region.detect(db) == ('CA', 'Questrade'), 'a Canadian brokerage makes it Canada')
    db.x("DELETE FROM snap_accounts WHERE snap_id='b'")
    db.x("""INSERT INTO snap_accounts(snap_id, institution, name, meta) VALUES('c', 'Interactive Brokers', 'Main', '{"type": "TFSA"}')""")
    ok(region.detect(db) == ('CA', 'Interactive Brokers TFSA'), 'a TFSA makes it Canada')
    db.set_setting('country', 'other')
    ok(region.country(db) == ('other', 'picked'), 'your own pick wins')


def desk_notes_math():
    """Desktop notifications, offline: with them on, an alert goes into the window's queue once per key; off, and with
    no phone, nothing is kept."""
    import tempfile
    from fin import push
    from fin.db import DB
    db = DB(os.path.join(tempfile.mkdtemp(prefix='basis-notes-'), 'n.db'))
    push.init(db)
    ok(push.once(db, 'move:x', {'title': 'T', 'body': 'B'}) == 0 and not push.desk_since(db, 0)[0], 'off: no alert is kept')
    db.set_setting('desktop_alerts', True)
    ok(push.once(db, 'move:y', {'title': 'T', 'body': 'B', 'url': '/'}) == 1 and push.once(db, 'move:y', {'title': 'T'}) == 0,
       'on: an alert is queued once per key')
    notes, last = push.desk_since(db, 0)
    ok(len(notes) == 1 and notes[0]['title'] == 'T' and push.desk_since(db, last)[0] == [], 'the window reads what is new since its last look')


def calendar_math():
    """Holiday weeks and early closes, offline (fin/market.py): the weekly menu aims at the week's last session, and an
    early close is one full session that ends at 1 PM."""
    from datetime import date, datetime
    from fin import options
    from fin.market import close_time, session_at
    tf = options.target_friday
    ok(tf(datetime(2026, 12, 21, 11, 0)) == date(2026, 12, 24) and tf(datetime(2026, 12, 24, 13, 1)) == date(2026, 12, 31)
       and tf(datetime(2026, 12, 24, 12, 59)) == date(2026, 12, 24) and tf(datetime(2026, 12, 31, 16, 0)) == date(2027, 1, 8),
       'with Friday a holiday the menu is for Thursday, and after that close for next week')
    ok(tf(datetime(2026, 12, 9, 11, 0)) == date(2026, 12, 11) and tf(datetime(2026, 12, 11, 16, 0)) == date(2026, 12, 18)
       and tf(datetime(2026, 12, 12, 9, 0)) == date(2026, 12, 18) and tf(datetime(2027, 3, 22, 10, 0)) == date(2027, 3, 25),
       'in an ordinary week it is Friday, from Friday\u2019s close the next one')
    left = options.sessions_left
    ok(abs(left(datetime(2026, 12, 23, 16, 0), date(2026, 12, 24)) - 1) < 1e-9 and abs(left(datetime(2026, 12, 24, 11, 15), date(2026, 12, 24)) - 0.5) < 1e-9
       and abs(left(datetime(2026, 12, 24, 13, 0), date(2026, 12, 28)) - 1) < 1e-9 and left(datetime(2026, 12, 24, 15, 0), date(2026, 12, 24)) == 0.05,
       'an early close counts as one full session, and a weekend and a holiday as none')
    ok(session_at(datetime(2026, 12, 24, 13, 0)) == 'post' and session_at(datetime(2026, 12, 23, 13, 0)) == 'regular'
       and close_time(date(2026, 12, 23)) == datetime(2026, 12, 23, 16, 0),
       'the session ends at 1 PM that day')


def phone_math():
    """Basis on a phone, offline: the plain-Python push crypto against the published test vectors and a push a phone
    can open; QR codes; the phone setup against the stand-in Tailscale (tools/mock_tailscale.py); Server Mode's
    administrator script."""
    import tempfile
    from fin import db as fdb, p256, phone, push, qr, servermode
    d = 0xC9AFA9D845BA75166B5C215767B1D6934E50C3DB36E89B127B8A622B120F6721
    r, s = p256.sign(d, b'sample')
    ok((r, s) == (0xEFD48B2AACB6A8FD1140DD9CD45E81D69D2C877B56AAF991C34D0EA84EAF3716, 0xF7CB1C942D657C41D436C7A1B6E29F65F3E900DBB9AFF4064DC4AB2F843ACDA8)
       and p256.verify(p256.mul(d), b'sample', r, s) and not p256.verify(p256.mul(d), b'samples', r, s),
       'ECDSA P-256 signs the RFC 6979 test message exactly, and checks it')
    k, iv = bytes.fromhex('feffe9928665731c6d6a8f9467308308'), bytes.fromhex('cafebabefacedbaddecaf888')
    pt = bytes.fromhex('d9313225f88406e5a55909c5aff5269a86a7a9531534f7da2e4c303d8a318a721c3c0c95956809532fcf0e2449a6b525b16aedf5aa0de657ba637b39')
    out = p256.aes_gcm(k, iv, pt, bytes.fromhex('feedfacedeadbeeffeedfacedeadbeefabaddad2'))
    ok(out[-16:].hex() == '5bc94fbc3221a5db94fae95ae7121a47' and out[:4].hex() == '42831ec2', 'AES-128-GCM matches the published test case')
    dd = p256.new_key()[0]
    ok(p256.from_pem(p256.to_pem(dd)) == dd, 'a key survives its PEM file')
    # a push sealed without the cryptography package, opened the way a phone does
    folder = tempfile.mkdtemp(prefix='basis-phone-')
    was = (push.LIB, push.KEY_PATH, push._key)
    push.LIB, push.KEY_PATH, push._key = False, os.path.join(folder, 'vapid.json'), None
    try:
        ua_d, ua_pub = p256.new_key()
        auth = os.urandom(16)
        body = push.encrypt(b'{"title":"Hi"}', push.b64u(p256.encode(ua_pub)), push.b64u(auth))
        salt, n = body[:16], body[20]
        as_pub, ct = body[21:21 + n], body[21 + n:]
        ikm = p256.hkdf(auth, p256.ecdh(ua_d, p256.decode(as_pub)), b'WebPush: info\x00' + p256.encode(ua_pub) + as_pub, 32)
        cek, nonce = p256.hkdf(salt, ikm, b'Content-Encoding: aes128gcm\x00', 16), p256.hkdf(salt, ikm, b'Content-Encoding: nonce\x00', 12)
        ok(p256.aes_gcm(cek, nonce, b'{"title":"Hi"}\x02') == ct, 'a push sealed in plain Python opens on the phone side')
        tok = push.vapid_header('https://web.push.apple.com/x').split('t=')[1].split(',')[0]
        sig = push.unb64u(tok.rsplit('.', 1)[1])
        ok(p256.verify(p256.decode(push.unb64u(push.public_key())), tok.rsplit('.', 1)[0].encode(), int.from_bytes(sig[:32], 'big'), int.from_bytes(sig[32:], 'big')),
           "its VAPID token is signed with the program's own key")
    finally:
        push.LIB, push.KEY_PATH, push._key = was
    m = qr.matrix('https://test-pc.tail1234.ts.net/')
    ok(len(m) == 29 and all(len(row) == 29 for row in m) and qr.svg('x').startswith('<svg'), 'a QR code for the address (version 3, 29 squares a side)')
    # the phone setup against the stand-in Tailscale
    state = os.path.join(folder, 'ts.json')
    os.environ.update(BASIS_TAILSCALE=os.path.join(ROOT, 'tools', 'mock_tailscale.py'), BASIS_TAILSCALE_STATE=state)
    try:
        with open(state, 'w') as f:
            json.dump({}, f)
        st = phone.status()
        ok(st['installed'] and not st['running'] and st['login'], 'Tailscale found, not signed in, with its sign-in link')
        ok('error' in phone.serve(8440), 'no address before signing in')
        with open(state, 'w') as f:
            json.dump({'running': True, 'phones': [['iphone', 'iOS', True], ['old-pixel', 'android', False]]}, f)
        st = phone.status()
        ok(st['running'] and [p['os'] for p in st['phones']] == ['iPhone', 'Android'] and st['phones'][0]['online'], 'signed in; the iPhone is online, the Android not')
        ok(phone.serve(8440).get('enable', '').startswith('https://login.tailscale.com/'), "serving not switched on yet: Tailscale's link to switch it on")
        with open(state, 'w') as f:
            json.dump({'running': True, 'serve_enabled': True, 'served': {'443': 9999}}, f)
        r = phone.serve(8440)
        ok(r.get('url') == 'https://test-pc.tail1234.ts.net:8443/' and ('test-pc.tail1234.ts.net', 8443, 8440) in phone.served(),
           'another site already has 443, so Basis gets 8443')
        dbx = fdb.DB(os.path.join(folder, 'p.db'))
        phone.remember(dbx, r)
        ok(phone.hosts(dbx) == {'test-pc.tail1234.ts.net', 'test-pc.tail1234.ts.net:8443'}, 'its host names are answered')
        ok(phone.refresh(dbx, 8441)['port'] == 8443 and ('test-pc.tail1234.ts.net', 8443, 8441) in phone.served(),
           'Basis came up on another port: the address is pointed at it again')
        phone.seen(dbx, 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)', True)
        sn = phone.saved(dbx)['seen']
        ok(sn['device'] == 'iPhone' and sn['home'] and sn['browser'], 'the phone opening it from its Home Screen is noted')
    finally:
        os.environ.pop('BASIS_TAILSCALE', None)
        os.environ.pop('BASIS_TAILSCALE_STATE', None)
    sc = servermode.script({'sleep': 0, 'hibernate': 0, 'lid': 0}, 1)
    ok('STANDBYIDLE 0' in sc and 'LIDACTION 0' in sc and 'NoAutoRebootWithLoggedOnUsers /t REG_DWORD /d 1' in sc and '/setactive SCHEME_CURRENT' in sc,
       "Server Mode's administrator script: never sleep or hibernate, lid does nothing, no update restarts")
    back = servermode.script({'sleep': 1800, 'hibernate': None, 'lid': 1}, None)
    ok('STANDBYIDLE 1800' in back and 'HIBERNATEIDLE' not in back and 'reg.exe" delete' in back and '$LASTEXITCODE' in back, 'turning it off puts back only what it read before')
    shutil.rmtree(folder, ignore_errors=True)


def tax_math():
    """The tax center, offline: a made-up year with every kind of item, checked against the return worked by hand."""
    import tempfile
    from fin import db as fdb, tax
    ok(round(tax.federal(2026, 'single', 50000, 0, 30000, 0)['total'], 2) == 5987.5,
       '2026 single: $50,000 of wages and $30,000 long-term: $3,820 ordinary tax plus 15% on what passes the 0% band')
    f = tax.federal(2026, 'single', 50000, -10000, 2000, 0)
    ok(f['loss_deduction'] == 3000 and f['carry_st'] == 5000 and f['agi'] == 47000, 'a net loss: $3,000 deducted, the rest carried')
    ok(round(tax.federal(2026, 'mfj', 300000, 50000, 100000, 20000, nii_base=20000)['niit'], 2) == 6460, 'the 3.8% NIIT on investment income over the threshold')
    ok(tax.state('nj', 'single', 60000, 0, 0, 0, 0, {})[0] == 1767.25 and tax.al_standard('mfs', 17500) == 2578,
       "New Jersey's schedule and Alabama's standard deduction chart")
    folder = tempfile.mkdtemp(prefix='basis-tax-')
    d = fdb.DB(os.path.join(folder, 't.db'))
    d.x("INSERT INTO symbols(symbol, name) VALUES('INCM', 'YieldMax Something Option Income Strategy ETF')")
    d.set_setting('tax', {'filing': 'single', 'state': 'none', 'other_income': {'2026': 100000}})
    sale = lambda dt, sym, q, g, long=False, acq='2026-01-02': {'date': dt, 'symbol': sym, 'qty': q, 'proceeds': 0, 'cost': 0 if g is not None else None,
                                                               'gain': g, 'long_term': long, 'acquired': acq}
    brk = {'id': 1, 'name': 'Brokerage', 'kind': 'taxable', 'options': [],
           'realized': [sale('2026-03-01', 'AAA', 10, 1000), sale('2026-04-01', 'BBB', 10, 2000, True), sale('2026-06-10', 'CCC', 100, -500, acq='2026-01-05'),
                        sale('2026-07-01', 'DDD', 5, -300), sale('2026-07-02', 'EEE', 1, None)],
           'trades': [{'date': '2026-01-05', 'symbol': 'CCC', 'side': 'buy', 'qty': 100}, {'date': '2026-06-20', 'symbol': 'CCC', 'side': 'buy', 'qty': 100}],
           'opt_realized': [{'date': '2026-05-01', 'key': 'AAA 2026-05-01 P 10', 'underlying': 'AAA', 'qty': 1, 'pnl': 200, 'how': 'expired', 'short': True, 'right': 'P'},
                            {'date': '2026-03-10', 'key': 'BBB 2026-03-20 C 50', 'underlying': 'BBB', 'qty': 1, 'pnl': -100, 'how': 'sold', 'short': False, 'right': 'C', 'opened': '2025-02-01'},
                            {'date': '2026-05-15', 'key': 'SPX 2026-05-15 P 5000', 'underlying': 'SPX', 'qty': 1, 'pnl': 1000, 'how': 'expired', 'short': True, 'right': 'P'},
                            {'date': '2026-05-20', 'key': 'AAA 2026-05-20 P 9', 'underlying': 'AAA', 'qty': 1, 'pnl': 300, 'how': 'assignment (in stock basis)', 'short': True, 'right': 'P', 'to_basis': True}],
           'income_rows': [{'date': '2026-03-15', 'symbol': 'VOOX', 'amount': 100, 'sub': 'dividend'}, {'date': '2026-03-15', 'symbol': 'INCM', 'amount': 50, 'sub': 'dividend'},
                           {'date': '2026-04-01', 'symbol': None, 'amount': 40, 'sub': 'interest'}, {'date': '2026-04-01', 'symbol': 'VOOX', 'amount': 30, 'sub': 'return_of_capital'}],
           'expense_rows': [{'date': '2026-04-01', 'amount': -20, 'sub': 'margin_interest'}]}
    roth = {'id': 2, 'name': 'Roth', 'kind': 'roth', 'options': [], 'trades': [], 'opt_realized': [], 'income_rows': [], 'expense_rows': [],
            'realized': [sale('2026-03-01', 'ZZZ', 10, 5000)]}
    model = {'today': '2026-07-10', 'accounts': [brk, roth], 'positions': [
        {'symbol': 'CCC', 'price': 10, 'accounts': [{'id': 1, 'qty': 100}], 'lots': [{'date': '2026-06-20', 'qty': 100, 'cost': 1500, 'account': 'Brokerage'}]},
        {'symbol': 'VOOX', 'price': 50, 'accounts': [{'id': 1, 'qty': 10}], 'lots': [{'date': '2025-01-01', 'qty': 10, 'cost': 300, 'account': 'Brokerage'}]},
        {'symbol': 'INCM', 'price': 10, 'accounts': [{'id': 1, 'qty': 10}], 'lots': [{'date': '2025-01-01', 'qty': 10, 'cost': 100, 'account': 'Brokerage'}]}]}
    t = tax.build(d, model)
    g = t['income']
    ok(abs(g['st'] - 1300) < 1e-6 and abs(g['lt'] - 2500) < 1e-6,
       f"short-term $1,300 and long-term $2,500: stock sales, the sold put, SPX 40/60, the long call held over a year, the IRA and the assigned put left out ({g['st']:.0f}, {g['lt']:.0f})")
    ok(len(g['washes']) == 1 and g['washes'][0]['held_back'] == 500 and len(g['unknown']) == 1,
       "the CCC loss is a wash sale (bought again 10 days later, still held), the buy that made the lot isn't; a sale with no cost is listed, not counted")
    ok(g['qualified'] == 100 and g['ordinary_div'] == 50 and g['interest'] == 40, 'qualified, ordinary (an option-income fund) and interest; return of capital is not income')
    ok(abs(t['investing'] - 695.8) < 0.01, f"with $100,000 of wages, the investing adds ${t['investing']:,.2f} (worked by hand: $695.80)")
    h = t['harvest'][0] if t['harvest'] else {}
    ok(h.get('symbol') == 'CCC' and h.get('every') and h.get('loss') == 1000 and h.get('freed') == 500 and not h.get('bought'),
       'selling every CCC share frees the $500 its wash sale held back, and the lot is not its own wash sale')

    # the new parts of the return, each worked by hand
    f = tax.federal(2026, 'single', 50000, 0, 0, 0, x={'se': 50000})
    ok(round(f['se_tax'], 2) == 7064.77 and round(f['qbi'], 2) == 6073.52 and round(f['total'], 2) == 9732.07,
       '$50,000 of business profit: SE tax $7,064.77, half off income, QBI held to 20% of taxable income, $9,732.07 in all')
    f = tax.federal(2026, 'single', 20000, 0, 0, 0, x={'wages': 20000, 'roth': 2000})
    ok(f['savers_rate'] == 0.5 and f['savers'] == 390 and f['total'] == 0, "the Saver's Credit at 50%, cut to the $390 of tax owed")
    ok(tax.federal(2026, 'single', 86000, 0, 0, 0, x={'wages': 86000, 'trad': 7500, 'workplace': True})['ira'] == 3750,
       'covered by a plan at work, half the IRA deduction is left halfway through the phase-out')
    ok(tax.federal(2026, 'single', 40000, 0, 0, 0, x={'wages': 40000, 'charity': 1500})['deduction'] == 17100
       and tax.federal(2026, 'single', 3000, 0, 0, 0, x={'wages': 3000, 'dependent': True})['standard'] == 3450,
       'charity without itemizing ($1,000 of it), and a dependent\'s standard deduction (wages plus $450)')
    f = tax.federal(2026, 'single', 151000, 0, 0, 10000, nii_base=11000, itemized=20000, x={'wages': 150000, 'inv_interest': 8000, 'inv_base': 1000})
    ok(f['elect'] == 7000 and f['inv_interest'] == 8000 and round(f['elect_saves'], 2) == 1050,
       'margin interest over investment income: the Form 4952 election is made because it saves $1,050')

    # coins: no wash sales, first in the losses and bought straight back; the running total adds up
    coin = {'id': 3, 'name': 'Coins', 'kind': 'crypto', 'options': [], 'income_rows': [], 'expense_rows': [], 'opt_realized': [],
            'realized': [sale('2026-06-01', 'ETH-USD', 1, -400, acq='2026-02-01')],
            'trades': [{'date': '2026-02-01', 'symbol': 'ETH-USD', 'side': 'buy', 'qty': 1}, {'date': '2026-06-02', 'symbol': 'ETH-USD', 'side': 'buy', 'qty': 1}]}
    model['accounts'].append(coin)
    model['positions'].append({'symbol': 'ETH-USD', 'price': 2000, 'accounts': [{'id': 3, 'qty': 1}], 'lots': [{'date': '2026-06-02', 'qty': 1, 'cost': 2600, 'account': 'Coins'}]})
    t = tax.build(d, model)
    ok(not any(w['symbol'] == 'ETH-USD' for w in t['income']['washes']) and abs(t['income']['st'] - 900) < 1e-6,
       'a coin sold at a loss and bought back the next day: no wash sale, the $400 loss counts')
    h = t['harvest'][0]
    ok(h['symbol'] == 'ETH-USD' and h['coin'] and h['rebuy'] == '2026-07-10', 'the coin at a loss comes first, to buy straight back')
    lm = next(x for x in t['plan']['moves'] if x['key'] == 'losses')
    ok(abs(sum(r['saves'] for r in lm['rows']) - lm['rows'][-1]['running']) < 0.05 and abs(lm['saves'] - lm['rows'][lm['enough'] - 1]['running']) < 0.05,
       'the running total adds up, and the move saves what the rows up to enough save')
    d.set_setting('tax', {'filing': 'single', 'state': 'none', 'wages': {'2026': 20000}})
    mv = {x['key']: x for x in tax.build(d, model)['plan']['moves']}
    ok(mv.get('zero', {}).get('amount') == 200 and mv['zero']['cost_now'] == 0 and mv.get('ira', {}).get('saves', 0) > 0 and mv.get('savers', {}).get('saves', 0) > 0,
       "$20,000 of wages: the $200 long-term gain fits in the 0% band, and a traditional IRA and the Saver's Credit both save")
    shutil.rmtree(folder, ignore_errors=True)


def briefing_math():
    """The Briefing's ranking, offline: what a headline is, who it is about, and the order (the bigger holding wins an
    even match; three stories on the day's move are one)."""
    import tempfile
    from fin import db as fdb, briefing as bf
    ok(bf.significance('Intel beats estimates as data center sales jump')[0] == 'Earnings'
       and bf.significance('Micron: 3.9x Earnings Is Insane', None, 'Seeking Alpha')[1] < 0.3
       and bf.significance('INTC SHAREHOLDER NOTICE: Investors with Substantial Losses Have Opportunity to Lead Class Action')[0] == 'Law firm ad'
       and bf.significance('Vanguard Group Inc. raises its stake in Intel Corporation')[0] == 'Fund filing',
       'an earnings beat is earnings; an opinion piece, a law-firm ad and a fund filing are not news')
    nm = bf.names([{'symbol': 'INTC', 'name': 'Intel Corporation'}, {'symbol': 'MSTR', 'name': 'Strategy Inc.'}])
    ok(bf._mentions('Intel shares jump on foundry deal', nm['INTC']) and not bf._mentions('Artificial intelligence spending soars', nm['INTC'])
       and not bf._mentions('A strategy for the holidays', nm['MSTR']) and bf._mentions('MicroStrategy buys more bitcoin', nm['MSTR'])
       and bf._mentions('Strategy (MSTR) adds bitcoin', nm['MSTR']), 'a headline names a holding by its ticker or its name, never by a common word')
    ok(bf._lines('By Jane Doe Nov 30 (Reuters) - Intel on Monday named a new chief financial officer, the company said in a statement.')
       .startswith('Intel on Monday') and bf._public('Buys Back $227 Million') == 'Buys Back $\u2060227 Million',
       "the wire's byline comes off the opening lines, and a headline's dollar figures stay visible with amounts hidden")
    folder = tempfile.mkdtemp(prefix='basis-brief-')
    d = fdb.DB(os.path.join(folder, 'b.db'))
    bf.init(d)
    now = time.time()

    def story(i, title, about, src='Reuters', hours=3, market=0):
        d.x('INSERT INTO news(id, url, title, source, at, excerpt, image, tickers, about, market, done, seen) VALUES(?,?,?,?,?,?,?,?,?,?,1,?)',
            (f'{i:020x}', f'https://example.com/{i}', title, src, now - hours * 3600, 'An opening paragraph long enough to say what happened in the story.',
             'https://example.com/p.jpg', '[]', json.dumps(about), market, now))
    story(1, 'Applied Digital beats estimates as revenue jumps', ['APLD'])
    story(2, 'Intel beats estimates as foundry revenue jumps', ['INTC'])
    story(3, 'Is Intel stock a buy now? 3 reasons to own it forever', ['INTC'], src='Motley Fool')
    story(4, 'Stocks rise as tech rallies, S&P 500 closes higher', [], market=1)
    story(5, 'Wall Street climbs as chip stocks rebound; Nasdaq gains', [], src='CNBC', market=1)
    story(6, 'Dow, S&P 500 and Nasdaq edge higher in a quiet session', [], src='MarketWatch', market=1)
    model = {'positions': [{'symbol': 'INTC', 'name': 'Intel Corporation', 'value': 50000, 'type': 'Stock'},
                           {'symbol': 'APLD', 'name': 'Applied Digital', 'value': 2000, 'type': 'Stock'},
                           {'symbol': 'VOO', 'name': 'Vanguard S&P 500 ETF', 'value': 30000, 'type': 'ETF'}]}
    b = bf.build(d, model, {})
    order = [x['symbol'] + ':' + x['label'] for x in b['positions']]
    ok(order == ['INTC:Earnings', 'APLD:Earnings'], f'two earnings reports: Intel, the bigger holding, first; the opinion piece is left out ({order})')
    ok(len(b['market']) == 1 and len(b['market'][0]['also']) == 2, "three stories on the day's move are one market story, the other outlets listed")
    shutil.rmtree(folder, ignore_errors=True)


def week_math():
    """The weekly review, offline: a deposit is not a gain, the week's return chains the days, and the holdings plus the
    rest add up to the change in net worth."""
    from fin import week as wk

    class Px:
        bars = {'XYZ': {'2026-11-20': 100, '2026-11-23': 110, '2026-11-24': 105, '2026-11-25': 105, '2026-11-27': 120, '2026-11-30': 120},
                'VOO': {'2026-11-20': 500, '2026-11-27': 510}, 'QQQM': {'2026-11-20': 200, '2026-11-27': 210}}

        def px(self, s, d):
            b = self.bars.get(s, {})
            ks = [k for k in sorted(b) if k <= d]
            return b[ks[-1]] if ks else None

        def _factor(self, s, d):
            return 1.0
    dates = ['2026-11-20', '2026-11-23', '2026-11-24', '2026-11-25', '2026-11-27', '2026-11-30']
    value = [1000, 1100, 1575, 1585, 1810, 1810]
    m = {'today': '2026-11-30', 'margin': [],
         'history': {'dates': dates, 'value': value, 'flow': [0, 0, 525, 0, 0, 0], 'loan': [0] * 6, 'accounts': [{'account': 'A', 'value': value}]},
         'positions': [{'symbol': 'XYZ', 'name': 'X', 'accounts': [{'id': 1, 'qty': 15, 'value': 1800}]}],
         'accounts': [{'id': 1, 'name': 'A', 'options': [], 'expense_rows': [],
                       'trades': [{'date': '2026-11-24', 'symbol': 'XYZ', 'side': 'buy', 'qty': 5, 'price': 105, 'amount': -525}],
                       'income_rows': [{'date': '2026-11-25', 'symbol': 'XYZ', 'sub': 'dividend', 'amount': 10}]}]}
    weeks, dflt = wk.weeks(dates, '2026-11-30')
    ok(weeks[:2] == ['2026-11-30', '2026-11-23'] and str(dflt) == '2026-11-23', 'on a Monday the review opens on the week just ended')
    d = wk.review(m, Px(), '2026-11-23', '2026-11-30', m2_yoy=0.06)
    ret = 1.1 * (1 - 50 / 1100) * (1 + 10 / 1575) * (1 + 225 / 1585) - 1
    ok(abs(d['gain'] - 285) < 0.01 and abs(d['ret'] - ret) < 1e-9 and d['net_in'] == 525,
       f"the $525 put in is not a gain: $285 made, {d['ret'] * 100:.2f}% chained")
    ok(len(d['movers']) == 1 and abs(d['movers'][0]['gain'] - 285) < 0.01 and abs(d['rest']) < 0.01 and d['money']['dividends'] == 10
       and d['money']['bought'] == 525 and abs(d['bench'][0]['ret'] - 0.02) < 1e-9,
       'the holding (bought more, paid a dividend) is the whole gain, and the S&P 500 is read over the same closes')

    voo = d['bench'][0]
    ok(abs(voo['gain'] - (1000 + 525) * 0.02) < 1e-6 and abs(voo['beat'] - (d['gain'] - voo['gain'])) < 1e-6,
       'the same money in VOO grows what you had and the deposit at its pace: what you made against it')
    ok(d['m2_gain'] is None or d['m2_gain'] >= 0, 'an M2 fund keeps up with the dollar supply')

def advice_math():
    """Basis Advising, offline: the scorecard's dollars are the same money grown another way, each take has a tone and
    numbers behind it, and a trailing, leveraged, concentrated portfolio is told so."""
    from fin import advice as ad
    dates = [f'2025-{mo:02d}-{d:02d}' for mo in range(1, 13) for d in (5, 15, 25)] + ['2026-01-05', '2026-01-15']
    n = len(dates)
    voo = [100 * (1.004 ** i) for i in range(n)]
    you = [100 * (0.997 ** i) for i in range(n)]
    value = [1000 * (0.997 ** i) for i in range(n)]
    m = {'today': dates[-1], 'net_worth': value[-1], 'margin': [], 'leverage': {}, 'm2': {'yoy': 0.05}, 'accounts': [], 'income': {}, 'costs': {},
         'history': {'dates': dates, 'value': value, 'flow': [0.0] * n, 'loan': [0.0] * n,
                     'accounts': [{'account': 'A', 'value': value, 'flow': [0.0] * n}]},
         'performance': {'index': [v / 100 for v in you], 'stats': {'max_dd': -0.1}, 'bench': {'VOO': {'px': voo, 'stats': {'max_dd': -0.05}},
                         'M2': {'px': [100 * (1.0015 ** i) for i in range(n)]}}},
         'positions': [{'symbol': 'BIG', 'value': 700, 'class': 'Stock'}, {'symbol': 'SML', 'value': 300, 'class': 'Stock'}],
         'diversification': {'top5': 1.0, 'count': 2, 'effective_n': 1.7}}
    sc = ad.scorecard(m)
    yr = sc[0]
    ok(yr['key'] == '1y' and yr['VOO']['ret'] > 0 > yr['you']['ret'] and abs(yr['VOO']['beat'] - (yr['you']['gain'] - yr['VOO']['gain'])) < 1e-6,
       'the scorecard sets your year against the same money in VOO')
    tk = ad.takes(m, {'score': sc})
    keys = {x['key']: x for x in tk}
    ok(keys.get('market', {}).get('tone') == 'act' and keys.get('m2', {}).get('tone') == 'act' and 'concentration' in keys,
       f"trailing the index and M2, and one big holding, are called out ({', '.join(keys)})")
    ok(all(x['tone'] in ad.TONES and x['text'] and '$' not in x['text'] for x in tk), 'every take has a tone and keeps amounts out of its sentence')
    ok(tk[0]['tone'] == 'act' and ad.verdict(tk).startswith(str(sum(1 for x in tk if x['tone'] == 'act'))), 'the most pressing come first, and the read counts them')
    btc = [None] * 3 + [50000 * (1.002 ** i) for i in range(n - 3)]
    ok(ad.btc_mixes(m, btc) == [], 'Bitcoin mixes wait for a year of prices')


def left_over(path):
    """What an older version leaves in a data folder: switches, pages taken out of the menu, alert choices, rules and rows
    of parts this one doesn't have."""
    db = sqlite3.connect(path, timeout=30)
    for k, v in {'older_on': True, 'bitcoin_on': True, 'sells_options': True, 'another_tab_on': True,
                 'menu_hidden': ['old-page', 'old-tab', 'doom', 'another'], 'doom_watch': ['COST'],
                 'older_notes': {'ABC': {'old': 12.5}},
                 'option_rules': {'target_low': 1.0, 'target_high': 1.5, 'watch': ['COST'], 'other_limit': 100.0,
                                  'symbols': {'COST': {'another': True, 'no_puts': True}}},
                 'alerts': {'another': True, 'older_hour': 21.0, 'weekly': False},
                 'finder_used': True, 'finder_prefs': {'cats': ['another', 'sp500'], 'lens': 'another', 'cols': ['another'], 'psmode': 'x'},
                 'finder_mine': {'limits': {'another_min': 3.5, 'pe_max': 20}, 'sort': 'another'}}.items():
        db.execute('INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)', (k, json.dumps(v)))
    db.execute('CREATE TABLE IF NOT EXISTS older_rows(id INTEGER PRIMARY KEY, name TEXT)')
    db.execute("INSERT OR REPLACE INTO older_rows VALUES(1, 'Sample')")
    db.execute('CREATE TABLE IF NOT EXISTS another_table(id INTEGER PRIMARY KEY, data TEXT)')
    db.execute("INSERT OR REPLACE INTO another_table VALUES(1, '{}')")
    db.commit()
    db.close()


def left_over_checks(path):
    """The version that starts on it: every page answers, nothing complains and nothing of it is deleted."""
    bad = []
    for p in ('/api/model', '/api/options', '/api/bitcoin', '/api/advice', '/api/tax', '/api/activity', '/api/briefing', '/api/week', '/api/week-peek', '/api/market', '/api/doom', '/api/euphoria',
              '/api/stocks', '/api/stock?s=VOO', '/api/finder', '/api/finder?lens=another&cats=another', '/api/finder/compare?syms=VOO,COST', '/api/finder/extras?doom=', '/api/moves', '/api/setup', '/api/push',
              '/api/notes', '/api/snaptrade', '/api/update', '/api/whatsnew', '/api/agent', '/api/phone', '/api/intraday?range=1d', '/api/first-run'):
        code, d = call(p, timeout=240)
        if code != 200 or isinstance(d, dict) and str(d.get('error') or '').startswith(('no such', "name '", 'Key')):
            bad.append((p, code, str(d)[:120]))
    ok(not bad, f'with an older version\'s switches, alerts, rules and rows left over, every page answers {bad or ""}')
    m = call('/api/model', timeout=120)[1]
    ok(m['bitcoin_on'] is True and m['sells_options'] is True and m['menu_hidden'] == ['doom'], 'the Bitcoin tab stays on for someone who had it on, and only the pages there are stay hidden')
    d = call('/api/finder', timeout=60)[1]
    ok(d['lens'] == 'big' and d['mine'] == {'limits': {'pe_max': 20.0}, 'sort': 'cap'}, 'a way to sort that is gone falls back to the usual one')
    code, saved = call('/api/alerts', {'weekly': True})
    ok(code == 200 and saved['weekly'] and 'older_hour' not in saved, 'only current alert choices are shown')
    rules = call('/api/setup')[1]['option_rules']
    ok('other_limit' not in rules and rules['symbols']['COST'] == {'no_puts': True}, 'only current rules are shown')
    pages = []
    for p in ('/old-page', '/old-tab', '/another-page', '/positions', '/bitcoin'):
        with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{APP}{p}', headers={'Host': f'127.0.0.1:{APP}'}), timeout=30) as r:
            pages.append((r.status, urllib.parse.urlparse(r.geturl()).path))
    ok(pages == [(200, '/')] * 3 + [(200, '/positions'), (200, '/bitcoin')], f'the address of a page that is gone opens the dashboard ({pages})')
    ok(call('/api/nothing')[0] == 404 and call('/static/nothing.js')[0] == 404, 'an unknown data address or file is still not found')
    ok(call('/api/status')[1].get('errors') == [], 'and the background work has no errors')
    db = sqlite3.connect(path, timeout=30)
    kept = [db.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('older_rows', 'another_table')] + [db.execute("SELECT COUNT(*) FROM settings WHERE key IN ('older_on', 'older_notes', 'another_tab_on')").fetchone()[0]]
    db.close()
    ok(kept == [1, 1, 3], 'old rows and settings are kept')


def main():
    estimates()
    stocks()
    split_math()
    wallet_math()
    figures_math()
    core_cash()
    finder_math()
    finder_extras_math()
    glory_options_math()
    btc_options_math()
    fx_region_math()
    desk_notes_math()
    calendar_math()
    phone_math()
    tax_math()
    briefing_math()
    week_math()
    advice_math()
    for area in ('fear', 'bitcoin', 'options', 'stocks', 'report'):              # tools/smoke_<area>.py
        if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), f'smoke_{area}.py')):
            __import__(f'smoke_{area}').run(ok)
    stage = os.path.abspath(sys.argv[sys.argv.index('--stage') + 1]) if '--stage' in sys.argv else None
    if not stage:                                       # no built files handed over: build them now
        from tools import build_release
        build_release.main()
        stage = os.path.join(ROOT, 'dist', 'stage', 'app')
    tmp = tempfile.mkdtemp(prefix='basis-smoke-')
    app = os.path.join(tmp, 'app')
    shutil.copytree(stage, app)
    start_free(app)
    ts_state = os.path.join(tmp, 'tailscale.json')
    env = dict(os.environ, FIN_MODE='desktop', FIN_DATA=os.path.join(tmp, 'data'), FIN_BACKUPS=os.path.join(tmp, 'backups'),
               BASIS_TAILSCALE=os.path.join(ROOT, 'tools', 'mock_tailscale.py'), BASIS_TAILSCALE_STATE=ts_state,
               FIN_LOGS=os.path.join(tmp, 'logs'), SNAPTRADE_BASE=f'http://127.0.0.1:{MOCK}', BASIS_TEST='1',
               BASIS_UPDATE_API=f'http://127.0.0.1:{GH}/latest', BASIS_PREMIUM_BASE=f'http://127.0.0.1:{GH}/premium/',
               BASIS_PREMIUM_KEY=p256.encode(p256.mul(SIGNER)).hex())
    env.pop('FIN_CONFIG', None)
    print('python:', PY, '| folder:', tmp, flush=True)
    mock = subprocess.Popen([PY, '-B', '-X', 'utf8', os.path.join(ROOT, 'tools', 'mock_snaptrade.py'), '--port', str(MOCK)], stdout=subprocess.DEVNULL)
    gh = ThreadingHTTPServer(('127.0.0.1', GH), GitHub)
    threading.Thread(target=gh.serve_forever, daemon=True).start()
    # the server tests before used this port: wait until the program would see it free (a plain bind, as basis.pyw's
    # free_port does, so connections still closing count as busy for up to a minute), or it picks another port
    for _ in range(150):
        try:
            with socket.socket() as probe:
                probe.bind(('127.0.0.1', APP))
            break
        except OSError:
            time.sleep(0.5)
    launcher = subprocess.Popen([PY, '-B', '-X', 'utf8', os.path.join(app, 'basis.pyw'), '--no-window', '--port', str(APP)], env=env, cwd=tmp)
    try:
        st = wait(lambda: call('/api/status')[1].get('app') == 'basis' and call('/api/status')[1], 120, 'the program to start')
        ok(bool(st), f"started, version {st and st.get('version')}")
        if not st:
            return
        ok(st.get('keep_on') is False, 'without Server Mode, closing the window would stop Basis')
        if WIN:                                          # the hidden window that hears shutdown, sleep and power changes
            seen = wait(lambda: 'watching for shutdown' in open(os.path.join(tmp, 'logs', 'basis.log'), encoding='utf-8', errors='replace').read(), 20, 'the shutdown watcher')
            ok(bool(seen), 'the launcher listens for Windows shutting down, sleeping and changing power')
        # what any page on the internet could try
        ok(call('/api/model', host='evil.example')[0] == 421, 'a request under another host name is refused')
        ok(call('/api/snaptrade/keys', {'client_id': 'x', 'consumer_key': 'y'}, plain=True)[0] == 403, 'a write without the app header is refused')
        code, page = call('/')
        ok(code == 200 and b'Basis' in page, 'the page loads')
        for p in ('/static/app.js', '/static/app.css', '/static/icon.svg', '/recover'):
            ok(call(p)[0] == 200, f'{p} loads')
        code, fr = call('/api/first-run')
        ok(code == 200 and fr['mode'] == 'desktop' and not fr['ready'] and not fr['has_keys'], 'a new install starts at the welcome page')
        code, m = call('/api/model')
        ok(code == 200 and m['app']['ready'] is False and m['positions'] == [], 'the model builds with no accounts')
        # the key
        secret_key = 'smoke-consumer-key-9876'
        ok(call('/api/snaptrade/keys', {'client_id': 'SMOKE', 'consumer_key': secret_key})[0] == 200, 'the key is saved')
        with open(os.path.join(tmp, 'data', 'snaptrade.json'), encoding='utf-8') as f:
            stored = f.read()
        if WIN:
            ok(secret_key not in stored and 'dpapi:' in stored, 'the key on disk is encrypted for this Windows account')
        else:
            ok(secret_key in stored, 'the key file is written (owner only)')
        ok(secret_key not in json.dumps(call('/api/first-run')[1]) and secret_key not in json.dumps(call('/api/snaptrade')[1]), 'the key never goes back to the page')
        # link a brokerage and sync
        code, link = call('/api/snaptrade/connect', {})
        ok(code == 200 and '/portal' in link.get('url', ''), 'a connection link is made')
        urllib.request.urlopen(f'http://127.0.0.1:{MOCK}/portal/done', timeout=10).read()
        fr = wait(lambda: (call('/api/first-run')[1].get('connections') or None) and call('/api/first-run')[1], 40, 'the link to be noticed')
        ok(bool(fr) and fr['connections'][0]['broker'] == 'Demo Brokerage', 'the linked brokerage is noticed')
        ok(call('/api/first-run', {'action': 'sync'})[0] == 200, 'the first sync starts')
        fr = wait(lambda: (lambda d: d if not d['job']['running'] and (d['job']['done'] or d['job']['error']) else None)(call('/api/first-run')[1]), 420, 'the first sync to finish')
        if not (fr and fr['job']['done']):               # where it stands, and what the program says
            print('job:', call('/api/first-run')[1].get('job'))
            with open(os.path.join(tmp, 'logs', 'server.log'), encoding='utf-8', errors='replace') as f:
                print(f.read()[-6000:])
        ok(bool(fr) and fr['job']['done'] and fr['ready'], f"the first sync finishes ({fr and fr['job'].get('error')})")
        code, m = call('/api/model', timeout=90)
        ok(code == 200 and len(m['accounts']) == 3 and len(m['positions']) >= 14, f"3 accounts and {len(m.get('positions', []))} holdings are read")
        ok(m['net_worth'] > 40000 and m['app']['ready'], f"net worth is computed ({round(m['net_worth'])})")
        mg = (m.get('margin') or [{}])[0]
        ok(12000 < mg.get('debt', 0) < 16000, f"the margin loan is read ({round(mg.get('debt', 0))})")
        ok(all(not a['gaps']['shares'] for a in m['accounts']), 'share counts match the broker')
        types = {p.get('type') for p in m['positions']}
        ok('Bitcoin & Equivalents' in types and 'Crypto & Equivalents' in types, 'Bitcoin and crypto are grouped on their own')
        for p in ('/api/setup', '/api/snaptrade', '/api/agent', '/api/update', '/api/doom?brief=1', '/api/euphoria?brief=1', '/api/doom', '/api/activity', '/api/stocks', '/api/tax', '/api/briefing', '/api/briefing?s=VOO'):
            ok(call(p, timeout=120)[0] == 200, f'{p} answers')
        code, wkp = call('/api/week', timeout=120)
        ok(code == 200 and wkp.get('weeks') and 'ret' in wkp, 'the weekly review answers')
        mm = call('/api/model', timeout=90)[1]
        ok(mm['margin_on'] and mm['margin_how'].startswith('found: ') and mm['margin'], f"margin is on by itself for an account that borrows ({mm['margin_how']})")
        ok(call('/api/margin-on', {'on': False}, timeout=120)[1].get('on') is False, 'margin is switched off')
        mm = call('/api/model', timeout=90)[1]
        ok(mm['margin'] == [] and mm['leverage'] is None and 'margin' not in mm['grades']['items'],
           'off, no page sees a margin account, leverage or a margin grade')
        ok(call('/api/margin-on', {'on': None}, timeout=120)[1].get('on') is True, 'back to reading it from the accounts')
        ok(call('/api/advice', timeout=60)[1].get('on') is False, 'Basis Advising reads start off')
        ok(call('/api/nfa-advising', {'on': True})[0] == 200, 'Basis Advising reads are switched on')
        code, adv = call('/api/advice', timeout=180)
        ok(code == 200 and adv.get('on') and isinstance(adv.get('takes'), list) and adv.get('verdict'), f"Basis Advising answers ({len(adv.get('takes') or [])} takes: {adv.get('verdict')})")
        call('/api/nfa-advising', {'on': False})
        # the Bitcoin tab: off by default, nothing read; on, the page answers (lite: no option chains)
        ok(call('/api/bitcoin')[1] == {'on': False} and not call('/api/model', timeout=90)[1].get('bitcoin_on'), 'the Bitcoin tab starts off and reads nothing')
        ok(call('/api/bitcoin-on', {'on': True})[0] == 200 and call('/api/model', timeout=90)[1].get('bitcoin_on') is True, 'the Bitcoin tab is switched on')
        code, btp = call('/api/bitcoin?lite=1', timeout=180)
        ok(code == 200 and btp.get('on') is not False and (isinstance(btp.get('rows'), list) or btp.get('error')),
           f"the Bitcoin page answers ({len(btp.get('rows') or [])} holdings{', ' + btp['error'] if btp.get('error') else ''})")
        ok(call('/api/bitcoin-on', {'on': False})[0] == 200 and call('/api/bitcoin')[1] == {'on': False}, 'and is switched off again')
        # pages taken out of the menu: only the ones that may be
        ok(call('/api/menu-pages', {'hidden': ['doom', 'settings', 'nope']})[1].get('hidden') == ['doom']
           and call('/api/model', timeout=90)[1].get('menu_hidden') == ['doom'], 'a page comes out of the menu, core pages stay')
        call('/api/menu-pages', {'hidden': []})
        code, pk = call('/api/week-peek', timeout=60)
        ok(code == 200 and 'show' in pk, 'the week just ended answers for Home')
        if pk.get('show'):
            call('/api/week-seen', {'week': pk['week']})
            ok(call('/api/week-peek', timeout=60)[1].get('show') is False, 'and is gone once seen')
        # Basis on a phone, through the stand-in Tailscale: the address, Basis answering at it, what only this computer may do
        code, ph = call('/api/phone', timeout=60)
        ok(code == 200 and ph['local'] and ph['tailscale'].get('installed') and not ph['tailscale'].get('running'), 'the phone setup finds Tailscale, not signed in yet')
        with open(ts_state, 'w') as f:
            json.dump({'running': True, 'serve_enabled': True, 'phones': [['iphone', 'iOS', True]]}, f)
        r = call('/api/phone', {'action': 'serve'}, timeout=60)[1]
        ok(r.get('url') == 'https://test-pc.tail1234.ts.net/', f"Basis gets its private address ({r.get('url') or r.get('error')})")
        ph_host = 'test-pc.tail1234.ts.net'
        ok(call('/api/status', host=ph_host)[0] == 200 and call('/api/model', host=ph_host, timeout=90)[0] == 200, 'Basis answers at its Tailscale address')
        ok(call('/api/quit', {}, host=ph_host)[0] == 403 and call('/api/servermode', {'on': True}, host=ph_host)[0] == 403,
           'a phone cannot quit Basis or change Server Mode')
        ok(call('/api/computer', {'event': 'shutdown'})[1] == {'sent': 0}, 'a shutdown is noted (no phone to tell here)')
        code, svg = call('/api/qr?d=' + urllib.parse.quote('https://test-pc.tail1234.ts.net/'))
        ok(code == 200 and isinstance(svg, bytes) and svg.startswith(b'<svg'), 'the QR code for the address is drawn')
        code, smd = call('/api/servermode', timeout=60)
        ok(code == 200 and smd.get('supported') is WIN and (not WIN or isinstance(smd.get('sleep'), int)),
           f"Server Mode reads this computer's power settings ({smd.get('sleep')} seconds to sleep)" if WIN else 'Server Mode is for Windows only')
        code, st = call('/api/stock?s=VOO', timeout=120)
        ok(code == 200 and st.get('symbol') == 'VOO' and st.get('performance'), 'a stock analysis is pulled from Yahoo')
        wr = wait(lambda: call('/api/model', timeout=90)[1].get('wealth_rank'), 60, 'the wealth rank')
        ok(bool(wr) and wr['readings'][-1]['percentile'] == 62, 'the wealth rank is read from SnapTrade')
        # an account switched off is left out of everything, and comes back whole when switched on
        cr = next(a for a in m['accounts'] if 'Crypto' in a['name'])
        ok(call('/api/account/hide', {'id': cr['id'], 'hidden': True})[0] == 200, 'an account is switched off')
        code, m2 = call('/api/model', timeout=90)
        held = {x['id'] for p in m2.get('positions', []) for x in p['accounts']}
        ok(code == 200 and len(m2['accounts']) == 2 and [a['id'] for a in m2['hidden_accounts']] == [cr['id']] and cr['id'] not in held,
           f"it is left out of the accounts and holdings ({code}, {len(m2.get('accounts') or [])} accounts, {len(m2.get('hidden_accounts') or [])} hidden, {'still' if cr['id'] in held else 'not'} in holdings)")
        acts = call('/api/activity?limit=3000')[1]['rows']
        ok(bool(acts) and all(r['account'] != cr['name'] for r in acts), 'and out of the activity list')
        ok(not call('/api/snaptrade')[1]['diffs'], 'the broker check shows no differences for it')
        ok(call('/api/account/hide', {'id': cr['id'], 'hidden': False})[0] == 200, 'it is switched back on')
        code, m3 = call('/api/model', timeout=90)
        ok(code == 200 and len(m3['accounts']) == 3 and len(m3['positions']) == len(m['positions']) and not m3['hidden_accounts'],
           'every account and holding is back')
        # selling options starts off; on adds the weekly menu and projected premium, and it switches back
        ok(not m3['sells_options'] and not m3['income']['next12']['options_pace'], 'selling options starts off, with no premium projected')
        ok(call('/api/sells-options', {'on': True})[0] == 200 and call('/api/model', timeout=90)[1]['sells_options'], 'selling options switches on')
        t0 = time.time()
        off = call('/api/sells-options', {'on': False}, timeout=90)
        mo = call('/api/model', timeout=90)
        ok(off[0] == 200 and mo[0] == 200 and not mo[1].get('sells_options'),
           f"and back off ({off[0]}, model {mo[0]} says {mo[1].get('sells_options') if isinstance(mo[1], dict) else '?'}, {time.time() - t0:.1f}s)")
        # an update, with a file the user changed
        with open(os.path.join(app, 'README.md'), 'a', encoding='utf-8') as f:
            f.write('\nmy own note\n')
        publish(app, '9.9.9', lambda files: files.update({'web/app.css': files['web/app.css'] + b'\n/* 9.9.9 */\n'}))
        code, u = call('/api/update', {'action': 'check'})
        ok(code == 200 and u['available'] and u['latest'] == '9.9.9', 'a newer version is found')
        ok(u['customized'] == ['README.md'], 'the file the user changed is listed')
        left_over(os.path.join(tmp, 'data', 'finance.db'))
        before = call('/api/status')[1].get('started')
        ok(call('/api/update', {'action': 'apply'})[0] == 200, 'the update starts')
        # a new process on 9.9.9: the old one reads the new VERSION file in the moment before it exits
        st = wait(lambda: (lambda d: d if d.get('version') == '9.9.9' and d.get('started') != before else None)(call('/api/status')[1]), 180, 'the program to come back on 9.9.9')
        ok(bool(st), 'the update is installed and the program restarted')
        code, u = call('/api/update')
        last = u.get('last') or {}
        ok(last.get('to') == '9.9.9' and last.get('replaced') == ['README.md'], 'the update is recorded')
        ok(bool(last.get('kept')) and os.path.exists(os.path.join(app, last['kept'], 'README.md')), 'the changed file was kept aside')
        with open(os.path.join(app, 'web', 'app.css'), 'rb') as f:
            ok(b'/* 9.9.9 */' in f.read(), 'the new files are in place')
        code, m = call('/api/model', timeout=90)
        ok(code == 200 and len(m['positions']) >= 14, 'the data is untouched by the update')
        left_over_checks(os.path.join(tmp, 'data', 'finance.db'))
        # an update that cannot start: the old version must come back
        publish(app, '9.9.10', lambda files: files.update({'server.py': b'raise SystemExit(3)\n'}))
        call('/api/update', {'action': 'check'})
        before = call('/api/status')[1].get('started')
        ok(call('/api/update', {'action': 'apply'})[0] == 200, 'a broken update starts')
        time.sleep(4)
        st = wait(lambda: (lambda d: d if d.get('app') == 'basis' and d.get('started') != before else None)(call('/api/status')[1]), 240, 'the program to come back after the broken update')
        ok(bool(st) and st.get('version') == '9.9.9', f"the broken update is undone (running {st and st.get('version')})")
        with open(os.path.join(app, 'server.py'), 'rb') as f:
            ok(len(f.read()) > 1000, 'server.py is the working one again')
        upgrade(app)
        log_path = os.path.join(tmp, 'logs', 'server.log')
        with open(log_path, encoding='utf-8', errors='replace') as f:
            log_text = f.read()
        ok('Traceback' not in log_text.replace('SystemExit', ''), 'no errors in the server log')
        if 'Traceback' in log_text:
            print(log_text[-3000:])
        call('/api/quit', {})
        ok(wait(lambda: launcher.poll() is not None, 40, 'the launcher to stop') is not None, 'quitting stops everything')
    finally:
        for p in (launcher, mock):
            if p.poll() is None:
                p.kill()
        gh.shutdown()
        if '--keep' not in sys.argv and not FAILS:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print('kept', tmp)
    print(f'\n{len(FAILS)} failed' if FAILS else '\nall passed')
    sys.exit(1 if FAILS else 0)


if __name__ == '__main__':
    main()
