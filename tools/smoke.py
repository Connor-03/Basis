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
PY = os.path.abspath(sys.argv[sys.argv.index('--python') + 1]) if '--python' in sys.argv else sys.executable
WIN = sys.platform == 'win32'
MOCK, GH, APP = 8461, 8462, 8463
RELEASE = {}                                      # what the stand-in GitHub serves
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
    quotes['FND'] = {'regularMarketPrice': 40.0, 'regularMarketTime': t0, 'postMarketPrice': 37.0, 'postMarketTime': t1}
    db.s['est_models']['models']['FND'] = {'factors': [['ES=F', 0.0], ['BTC-USD', 1.0]], 'r2': 0.999}
    estimate.session = lambda et=None: 'closed'
    try:
        e = estimate.compute(db, quotes, ['FND'])['quotes'].get('FND')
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
                      'current': {'start': '2026-11-02', 'peak_date': '2026-11-20', 'peak': 81, 'end': None}}}
    eu = {'cycle': {'past': [{'start': '2020-11-27', 'peak_date': '2021-02-10', 'end': '2021-04-16', 'peak': 80, 'era': True, 'name': 'Vaccine rally'}]}}
    a = stock.analyze(db, 'TST', {'today': '2026-11-24', 'price': 88.0, 'doom': doom, 'euphoria': eu, 'voo': stock.Series(vd, vc, va)})
    era, now = a['doom_eras'][0], a['doom_eras'][-1]
    ok(abs(era['fall'] + 0.40) < 1e-9 and abs(era['over'] - 0.30) < 1e-9, f"an era's fall and the euphoria peak after it are read ({era['fall']:.2f}, {era['over']:.2f})")
    ok(now['open'] and abs(now['fall'] + 0.20) < 1e-9, 'the doom cycle that is on is measured the same way')
    r = a['range']
    ok(abs(r['doom_value'] - 66) < 1e-6 and abs(r['target'] - 143) < 1e-6 and not r['doom_solid'],
       f"doom-era value and euphoria target follow from them ({r['doom_value']:.2f}, {r['target']:.2f}; one era is thin)")
    ok(stock._usable([20, 400, 30, 25], 300) == [20, 30, 25] and stock._usable([20, 400, 30], 300) == [], 'extreme P/Es are left out, and so is a reading that is often extreme')
    shutil.rmtree(tmp, ignore_errors=True)


def congress_math():
    """Congress trades, offline: a report is read into a trade (shares, option terms, kind), and a stock's members and
    net buying come out of the trades."""
    from fin import congress
    t = {'_txId': 1, '_politicianId': 'X000001', 'txDate': '2026-07-24', 'pubDate': '2026-08-24T10:00:00Z', 'txType': 'buy',
         'price': None, 'size': 100, 'sizeRangeLow': None, 'value': 3000000, 'owner': 'spouse', 'chamber': 'house',
         'comment': 'Description: Purchased 100 call options with a strike price of $100 and an expiration date of 6/17/27.',
         'asset': {'assetType': 'stock-options', 'assetTicker': None}, 'issuer': {'issuerTicker': 'ABC:US', 'issuerName': 'Abc Corp'},
         'politician': {'firstName': 'Pat', 'lastName': 'Doe', 'party': 'democrat', '_stateId': 'ca'}}
    r = congress._row(t)
    opt = json.loads(r[20])
    ok(r[6] == 'ABC' and r[10] == 'buy' and opt == {'contracts': 100, 'right': 'C', 'strike': 100.0, 'expiry': '2027-06-17'},
       'a reported option trade is read (ticker, strike, expiry)')
    ok(congress._kind({'txType': 'buy', 'comment': 'Exercised 50 call options purchased 1/14/25'}) == 'exercise'
       and congress._kind({'txType': 'sell', 'comment': 'Contribution of 7,704 shares to a Donor-Advised Fund'}) == 'gift',
       'exercised calls and gifts are not counted as buys and sales')
    ok(congress.occ({'ticker': 'ABC', 'opt': opt}) == 'ABC270617C00100000' and congress.range_of(3000000) == (1000001, 5000000),
       'its contract symbol and reported range are worked out')
    mk = lambda i, who, kind, d, size, price, exact=True: congress._trade({
        'tx_id': i, 'pol_id': who, 'name': who, 'party': 'democrat', 'chamber': 'house', 'state': 'CA', 'ticker': 'ABC', 'issuer': 'Abc',
        'asset': 'stock', 'tx_type': kind, 'kind': kind, 'tx_date': d, 'pub_date': d, 'price': price, 'size': size, 'exact': exact,
        'value': 8000, 'owner': 'spouse', 'comment': '', 'url': '', 'opt': None})
    trades = [mk(1, 'A', 'buy', '2026-07-24', 10000, 184.89), mk(2, 'A', 'buy', '2026-07-28', 5000, 166.84),
              mk(3, 'B', 'sell', '2026-09-01', 100, 200.0), mk(4, 'B', 'buy', '2025-01-01', 50, 50.0, False),
              mk(5, 'C', 'sell', '2026-10-01', 50, 100.0, False)]
    m = {x['id']: x for x in congress.members(trades)}
    want = (10000 * 184.89 + 5000 * 166.84) / 15000
    ok(abs(m['A']['avg_buy'] - want) < 1e-9 and m['A']['buy_shares'] == 15000 and m['B']['sell_n'] == 1,
       f"a member's shares and average price are added up ({m['A']['avg_buy']:.2f})")
    rc = congress.recent(trades, '2026-11-25', 180)
    ok(rc['buyers'] == ['A'] and rc['sellers'] == ['B'] and abs(rc['net'] - (10000 * 184.89 + 5000 * 166.84 - 20000)) < 1e-6,
       'net buying in the last 6 months counts the dollars each way, leaving out a member under $15,000')
    ok(congress.recent(trades, '2026-11-25', 180, ['C'])['sellers'] == ['B', 'C'], 'unless you follow them')


def _pdf(pieces):
    """A one-page PDF with Helvetica strings at (x, y), its content inflated with zlib: a stand-in for an e-filed
    House report."""
    import zlib
    esc = lambda t: t.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
    body = zlib.compress(('BT /F1 9 Tf\n' + '\n'.join(f'1 0 0 1 {x} {y} Tm ({esc(t)}) Tj' for x, y, t in pieces) + '\nET').encode('latin-1'))
    objs = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
            b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
            b'<< /Length %d /Filter /FlateDecode >>\nstream\n' % len(body) + body + b'\nendstream']
    return b'%PDF-1.4\n' + b''.join(b'%d 0 obj\n' % i + o + b'\nendobj\n' for i, o in enumerate(objs, 1)) + b'trailer << /Root 1 0 R >>\n%%EOF\n'


def congress_filings_math():
    """The official filings, offline: a House report's table is read out of a PDF (a scanned one is told apart), a
    Senate report's table out of its page, names are matched to members, and the rows land in the shape Capitol
    Trades' do. Rows read from a filing give way once Capitol Trades lists that filing, and a failing Capitol Trades
    turns to the filings, which tests never read."""
    import tempfile
    from fin import congress, congress_filings as cf, db as fdb, pdftext
    ok(pdftext.rc4(b'Key', b'Plaintext').hex() == 'bbf316e8d940af0ad3', 'RC4 (locked House PDFs) matches the known test vector')
    head = [(25, 700, 'ID'), (65, 700, 'Owner'), (104, 700, 'Asset'), (262, 700, 'Transaction'), (326, 700, 'Date'),
            (383, 700, 'Notification'), (447, 700, 'Amount'), (525, 700, 'Cap.'), (262, 690, 'Type'), (383, 690, 'Date'), (525, 690, 'Gains >')]
    row = lambda y, owner, asset, typ, d, amt: ([(65, y, owner)] if owner else []) + [(104, y, asset), (262, y, typ), (326, y, d), (383, y, d), (447, y, amt)]
    pdf = _pdf([(485, 760, 'Filing ID #20099999')] + head
               + row(670, 'SP', 'Bloom Energy Corporation Class A', 'P', '07/24/2026', '$1,000,001 -')
               + [(104, 660, 'Common Stock (BE) [ST]'), (447, 660, '$5,000,000'), (104, 650, 'F'), (131, 650, 'S'), (154, 650, ': New'),
                  (104, 640, 'D'), (152, 640, ': Purchased'), (210, 640, '10,000'), (245, 640, 'shares.')]
               + row(620, 'SP', 'Bloom Energy Corporation Class A', 'P', '07/24/2026', '$500,001 - $1,000,000')
               + [(104, 610, 'Common Stock (BE) [OP]'),
                  (104, 600, 'D'), (152, 600, ': Purchased 100 call options with a strike price of $100 and an expiration date of 6/17/27.')]
               + row(580, '', 'US Treasury Bill [GS]', 'S (partial)', '08/03/2026', '$1,001 - $15,000')
               + [(104, 570, 'S'), (131, 570, 'O'), (154, 570, ': Brokerage > IRA'),
                  (25, 550, '* For the complete list of asset type abbreviations, please visit the Clerk.'),
                  (43, 530, 'D: Independent professionally managed account.')])
    txs = cf.house_trades(pdftext.pages(pdf))
    ok(len(txs or []) == 3 and txs[0]['asset'] == 'Bloom Energy Corporation Class A Common Stock (BE) [ST]' and txs[0]['amount'] == '$1,000,001 - $5,000,000'
       and txs[2]['type'] == 'S (partial)', f"a House report's trades are read from the PDF, wrapped lines joined ({len(txs or [])} trades)")
    scanned = _pdf([]).replace(b'/Font << /F1 4 0 R >>', b'/XObject << /Im0 4 0 R >>')
    ok(cf.house_trades(pdftext.pages(scanned)) is None, 'a scanned report (no text) is told apart')
    m = {'id': 'X000001', 'name': 'Pat Doe', 'party': 'democrat', 'state': 'CA'}
    f = {'url': f'{cf.HOUSE}/ptr-pdfs/2026/20099999.pdf', 'filed': '2026-08-20'}
    rows = [congress._row(cf.house_item(m, f, tx, i)) for i, tx in enumerate(txs or [])]
    if len(rows) == 3:
        a, b, c = rows
        ok(a[0] < 0 and a[0] == congress._row(cf.house_item(m, f, txs[0], 0))[0] and len({r[0] for r in rows}) == 3,
           'each row gets a negative id that stays the same for the same row of the same filing')
        ok(a[1:12] == ('X000001', 'Pat Doe', 'democrat', 'house', 'CA', 'BE', 'Bloom Energy Corporation Class A Common Stock', 'stock', 'buy', 'buy', '2026-07-24')
           and a[12:18] == ('2026-08-20', None, 10000.0, 1, 3000000, 'spouse'),
           'a House stock buy: ticker, day, the middle of the range, and the shares the description gives')
        ok(json.loads(b[20] or 'null') == {'contracts': 100, 'right': 'C', 'strike': 100.0, 'expiry': '2027-06-17'} and b[8] == 'stock-options',
           'a House option buy keeps its contracts, strike and expiry')
        ok(c[6] is None and c[10] == 'sell' and c[16] == 8000 and c[17] == 'not-disclosed' and c[18] == 'Subholding Of: Brokerage > IRA',
           'a partial sale with no ticker and no owner code, and nothing after the table is taken in')
    page = '''<table><thead><tr><th>#</th><th>Transaction Date</th></tr></thead><tbody>
      <tr><td>1</td><td> 11/05/2026 </td><td>Self</td><td><a href="https://finance.yahoo.com/quote/NVDA">NVDA</a></td>
        <td> NVIDIA Corporation - Common Stock </td><td>Stock</td><td>Purchase</td><td>$1,001 - $15,000</td><td>--</td></tr>
      <tr><td>2</td><td>08/20/2026</td><td>Joint</td><td>--</td><td> Williams Companies, Inc. (WMB)
        <div class="text-muted">Option Type: Call <br/><em>Strike price:</em> $75.00 <br> <em>Expires:</em> 2026-08-21</div></td>
        <td>Stock Option</td><td>Sale (Partial)</td><td>Over $50,000,000</td><td>Notified Sept 1</td></tr></tbody></table>'''
    st = cf.senate_trades(page)
    sf = {'url': f'{cf.SENATE}/search/view/ptr/99dc7269-2f99-4c8b-8d0c-a3a91328af84/', 'filed': '2026-11-25'}
    sr = [congress._row(cf.senate_item(m, sf, tx, i)) for i, tx in enumerate(st)]
    ok(len(sr) == 2 and sr[0][6] == 'NVDA' and sr[0][9] == 'buy' and sr[0][11] == '2026-11-05' and sr[0][16] == 8000 and sr[0][17] == 'self'
       and sr[1][8] == 'stock-options' and sr[1][9] == 'sell' and sr[1][16] == 50000001 and congress.range_of(sr[1][16]) == (50000001, None)
       and sr[1][18] == 'Option Type: Call Strike price: $75.00 Expires: 2026-08-21 Notified Sept 1',
       "a Senate report's trades are read from its page (ticker, side, range, owner, the option's note)")
    pool = [{'id': 'H1', 'name': 'Ann Lee', 'party': 'democrat', 'chamber': 'house', 'state': 'CA', 'district': 11, 'last': ['lee'], 'first': {'ann'}},
            {'id': 'H2', 'name': 'Bo Lee', 'party': 'republican', 'chamber': 'house', 'state': 'TX', 'district': 3, 'last': ['lee'], 'first': {'bo'}},
            {'id': 'S1', 'name': 'Rick Scott', 'party': 'republican', 'chamber': 'senate', 'state': 'FL', 'district': None, 'last': ['scott'], 'first': {'rick'}},
            {'id': 'S2', 'name': 'Tim Scott', 'party': 'republican', 'chamber': 'senate', 'state': 'SC', 'district': None, 'last': ['scott'], 'first': {'tim'}}]
    ok((cf.match(pool, 'house', 'Lee', 'Ann M.', 'CA', 11) or {}).get('id') == 'H1' and cf.match(pool, 'house', 'Lee', 'Ann', 'NY', 4) is None
       and (cf.match(pool, 'senate', 'Scott', 'Tim') or {}).get('id') == 'S2' and cf.match(pool, 'senate', 'Scott', '') is None,
       'official names are matched to members by state and district or by name, never across states or on a guess')
    # in a throwaway database: Capitol Trades' rows win over rows from the same filing; prices come from closes kept
    folder = tempfile.mkdtemp(prefix='basis-congress-')
    d = fdb.DB(os.path.join(folder, 'test.db'))
    congress.init(d)
    official = [cf.house_item(m, f, tx, i) for i, tx in enumerate(txs or [])]
    g = {'url': f'{cf.HOUSE}/ptr-pdfs/2026/20088888.pdf', 'filed': '2026-08-21'}           # the same report filed again
    again = [cf.house_item(m, g, tx, i) for i, tx in enumerate(txs or [])]
    congress._store(d, official)
    unseen = congress._unseen(d)
    kept = unseen(again + official[:1])
    ok(len(again) == 3 and unseen.dropped == 2 and [r[0] for r in kept] == [again[2]['_txId'], official[0]['_txId']],
       'a trade already kept from another filing is not added again (one with no ticker is matched by its filing only)')
    congress._put(d, kept)
    d.x('CREATE TABLE IF NOT EXISTS stock_daily(symbol TEXT NOT NULL, d TEXT NOT NULL, close REAL NOT NULL, adj REAL, PRIMARY KEY(symbol, d))')
    d.x("INSERT INTO stock_daily VALUES('BE', '2026-07-23', 25.0, 25.0)")
    bt = {t['tx_id']: t for t in congress.for_symbol(d, 'BE')}
    first = bt.get(rows[0][0]) if rows else None
    ok(bool(first) and first['price'] == 25.0 and first['exact'] and first['dollars'] == 250000.0 and len(bt) == 2,
       'a row read from a filing gets the last close kept before its day, and its shares are worth that')
    ct = {'_txId': 77, '_politicianId': 'X000001', 'txDate': '2026-07-24', 'txType': 'buy', 'price': 26.0, 'size': 10000, 'sizeRangeLow': None,
          'value': 3000000, 'chamber': 'house', 'filingURL': f['url'], 'asset': {'assetType': 'stock', 'assetTicker': 'BE:US'},
          'issuer': {'issuerName': 'Bloom Energy Corp', 'issuerTicker': 'BE:US'}, 'politician': {'firstName': 'Pat', 'lastName': 'Doe', 'party': 'democrat', '_stateId': 'ca'}}
    late = cf.house_item(m, {'url': f'{cf.HOUSE}/ptr-pdfs/2026/20077777.pdf', 'filed': '2026-08-22'}, (txs or [{}])[0], 0) if txs else None
    if late:                                         # a filing Capitol Trades skips, with a trade it has from another one
        congress._put(d, [congress._row(late)])
    congress._store(d, [ct])
    said = []
    gone = congress._drop_covered(d, log=lambda *a: said.append(' '.join(map(str, a))))
    left = [r['tx_id'] for r in d.q('SELECT tx_id FROM congress_trades ORDER BY tx_id')]
    ok(gone == 4 and len(left) == 2 and 77 in left and again and again[2]['_txId'] in left and congress.state(d)['official'] == 1,
       f'once Capitol Trades lists a filing or the same trade, those rows give way to its own ({gone} replaced, {len(left)} left)')
    real_page, real_official, before = congress._page, congress.official, os.environ.get('BASIS_TEST')
    try:
        def broken(n):
            raise ValueError('not the shape expected')
        congress._page, congress.official = broken, lambda db, log=print, force=False: 5
        ok(congress.refresh(d, log=lambda *a: said.append(' '.join(map(str, a)))) == 5 and any('Capitol Trades failed' in s for s in said),
           'a failing Capitol Trades turns the refresh to the official filings, and says so')
        congress.official = real_official
        os.environ['BASIS_TEST'] = '1'
        ok(congress.official(d, log=lambda *a: said.append(' '.join(map(str, a))), force=True) == 0 and 'not read in tests' in said[-1],
           'tests never read the official filings')
    finally:
        congress._page, congress.official = real_page, real_official
        if before is None:
            os.environ.pop('BASIS_TEST', None)
        else:
            os.environ['BASIS_TEST'] = before
        d.c.close()
        shutil.rmtree(folder, ignore_errors=True)


def crystal_math():
    """Crystal Ball, offline: a made-up Bitcoin with a four-year wave on a power law. The cycles are found in the
    windows after each halving, every question gets a crowd, and the takes are replayed on past cycles."""
    import math
    import tempfile
    from datetime import date, timedelta
    from fin import crystal
    ok(crystal._carry([0.56, 0.69, 0.75])[1] == 'drift' and crystal._carry([1.08, 1.01, 1.05]) == (1.05, 'median'),
       'a reading that moved the same way every cycle follows its drift, otherwise its median')
    ok(crystal.elections(2026, 2026, midterm=True) == [date(2026, 11, 3)] and crystal.elections(2028, 2028) == [date(2028, 11, 7)],
       'US election days come out right')
    folder = tempfile.mkdtemp(prefix='basis-crystal-')
    start, today = date(2010, 7, 18), date.today() - timedelta(days=1)
    peak0 = date(2013, 12, 4)
    cm, prices = {}, []
    for i in range((today - start).days + 1):
        d = start + timedelta(days=i)
        g = (d - date(2009, 1, 3)).days
        p = 10 ** (-16.3 + 5.63 * math.log10(g)) * math.exp(1.1 * math.cos(2 * math.pi * (d - peak0).days / 1440) + 0.03 * math.sin(i * 1.7))
        prices.append(p)
        real = sum(prices[-400:]) / len(prices[-400:])
        sup = 21e6 * (1 - 0.5 ** (g / 1461 / 4))
        cm[d.isoformat()] = [p, p * sup, p / real, sup, 900 * p / 2 ** (g // 1461), 10 ** (2 + g / 700), 5e5]
    crystal._save(folder, 'cm', cm)
    crystal._save(folder, 'cdd_ce', {d: 5e6 for d in cm})
    a = crystal.analyze(folder)
    tops = [c['top'] for c in a['cycles']]
    inside = all(0 <= (date.fromisoformat(c['top']) - date.fromisoformat(c['halving'])).days <= 730 and c['bottom'] > c['top'] for c in a['cycles'])
    ok(len(tops) == 4 and inside, f'a cycle top in the two years after each halving, its bottom after it ({tops})')
    crowds = {q: (Q['crowd'] or {}).get('mid') for q, Q in a['questions'].items()}
    ok(all(crowds.values()), f'every question has a crowd ({crowds})')
    ok(any(t['record'] for t in a['questions']['bottom_price']['takes']) and a['questions']['top_date']['record'],
       'takes are replayed on past cycles')
    ok(a['questions']['top_date']['crowd']['mid'] > a['as_of'], 'the next top is ahead')
    w = a['weeks200']
    sundays = [d for d in sorted(cm) if date.fromisoformat(d).weekday() == 6 and d < a['as_of']]
    last = sundays[-1]
    avg = sum(cm[d][0] for d in sundays[-200:]) / 200
    ok(w and w['since'] == sundays[199] and w['weeks'] == len(sundays) - 199 and abs(w['series'][-2][1] - (cm[last][0] / avg - 1)) < 1e-3
       and w['lower'] == sum(1 for r in w['series'][:-1] if r[1] < w['now']),
       'the 200-week average is the mean of 200 weekly closes, and today is ranked against every weekly close')
    # eras: a window the price sits in is entered, and its low is the lowest reading inside it
    a['now'].update(top='2025-10-06', bottom_set=False)
    a['questions']['bottom_price']['crowd'] = {'lo': 1.0, 'mid': 2.0, 'hi': 1e9}
    a['questions']['bottom_date']['crowd'] = {'lo': '2025-10-07', 'mid': '2025-12-01', 'hi': '2026-03-01'}
    crystal.eras(a, folder)
    e = a['bottom_era']
    inside = [v[0] for d, v in cm.items() if '2025-10-07' <= d <= '2026-03-01' and d <= a['cm_last']]
    ok(e and e['entered'] and e['low']['price'] == min(inside) and os.path.exists(os.path.join(folder, 'bottom-era.json')),
       'the bottom era is entered and keeps its lowest reading')
    ok('top_era' in a and isinstance(a['past_top_eras'], list), 'the top era is followed')
    shutil.rmtree(folder, ignore_errors=True)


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


def buyback_math():
    """Covered calls, offline: a call-away is asked about once, a yes starts a plan, puts sold since count toward it, puts
    assigned and 100-share buys bring the shares back; a call-away at a loss opens a wash sale window. The menu pitches
    only puts one account's free cash secures (never with a margin loan), never above the price the shares went for or
    today's price, and rolls a call in the money for a credit."""
    import tempfile
    from datetime import date, datetime, timedelta, timezone
    from fin import buyback, db as fdb, options
    folder = tempfile.mkdtemp(prefix='basis-buyback-')
    d = fdb.DB(os.path.join(folder, 'b.db'))
    d.set_setting('sells_options', True)
    call_row = lambda k: {'date': '2026-11-20', 'key': f'ABC 2026-11-20 C {k}', 'underlying': 'ABC', 'qty': 1.0, 'pnl': 120.0,
                          'premium': 120.0, 'how': 'assignment (in stock basis)', 'known': True, 'short': True, 'right': 'C'}
    acct = {'id': 1, 'name': 'Brokerage', 'kind': 'taxable', 'options': [], 'opt_realized': [call_row(50), call_row(52)],
            'trades': [{'date': '2026-11-20', 'symbol': 'ABC', 'side': 'sell', 'qty': 100, 'price': k, 'amount': 100 * k, 'sub': 'assignment'} for k in (50, 52)],
            'realized': [{'date': '2026-11-20', 'symbol': 'ABC', 'qty': 100, 'proceeds': 100 * k + 120, 'cost': 5600, 'gain': 100 * k + 120 - 5600} for k in (50, 52)]}
    model = {'accounts': [acct]}
    pend = buyback.pending(d, model, '2026-11-25')
    ok(len(pend) == 1 and pend[0]['contracts'] == 2 and pend[0]['strike'] == 50 and pend[0]['avg_strike'] == 51,
       'two calls assigned the same day are one call-away: 200 shares, lowest strike $50, average $51')
    ok(pend[0]['loss'] == 760 and pend[0]['wash_until'] == '2026-12-20', 'sold at a $760 loss, so a wash sale window runs to 12/20')
    ok(not buyback.pending(d, model, '2026-12-31'), 'an old call-away is not asked about')
    buyback.answer(d, model, pend[0]['key'], True, '2026-11-25')
    plan = buyback.active(d, model, '2026-11-25')[0]
    ok(not buyback.pending(d, model, '2026-11-25') and plan['mode'] == 'below' and plan['cap'] == 50 and plan['to_sell'] == 2,
       'a yes is asked once and starts a plan: puts at or under $50, two to sell')
    acct['options'].append({'key': 'ABC 2026-11-27 P 48', 'underlying': 'ABC', 'right': 'P', 'strike': 48.0, 'expiry': '2026-11-27',
                            'qty': -1.0, 'cost': -90.0, 'pnl': 40.0, 'quoted': True, 'status': 'open'})
    ok(buyback.active(d, model, '2026-11-25')[0]['to_sell'] == 1, 'an open put on it counts toward the plan')
    acct['options'].clear()
    acct['opt_realized'].append({'date': '2026-11-27', 'key': 'ABC 2026-11-27 P 48', 'underlying': 'ABC', 'qty': 1.0, 'pnl': 90.0,
                                 'premium': 90.0, 'how': 'assignment (in stock basis)', 'known': True, 'short': True, 'right': 'P', 'opened': '2026-11-23'})
    acct['trades'] += [{'date': '2026-11-27', 'symbol': 'ABC', 'side': 'buy', 'qty': 100, 'price': 48, 'amount': -4800, 'sub': 'assignment'},
                       {'date': '2026-12-01', 'symbol': 'ABC', 'side': 'buy', 'qty': 10, 'price': 47, 'amount': -470, 'sub': None}]
    p = buyback.plans(d, model, '2026-12-02')[0]
    ok(p['status'] == 'part' and p['back'] == 100 and p['via_put'] == 100 and p['kept'] == 90 and p['washed'],
       'an assigned put brings 100 back (inside the wash window); a 10-share buy does not count')
    acct['trades'].append({'date': '2026-12-04', 'symbol': 'ABC', 'side': 'buy', 'qty': 100, 'price': 47, 'amount': -4700, 'sub': None})
    p = buyback.plans(d, model, '2026-12-05')[0]
    ok(p['status'] == 'back' and p['avg_back'] == 47.5 and p['round_trip'] == 790 and not buyback.active(d, model, '2026-12-05'),
       f"a 100-share buy finishes it: back at $47.50 against $51, {p['round_trip']:+.0f} with the put premium")
    buyback.stop(d, model, 'ABC')
    ok(not buyback.plans(d, model, '2026-12-05') and buyback.record(d, model)[0]['round_trip'] == 790,
       'clearing a finished plan takes it off the page and keeps it in the record')

    # a call that finished in the money, then the broker's report a day later: one call-away; let go: not asked
    acct2 = {'id': 2, 'name': 'Other', 'kind': 'taxable', 'opt_realized': [], 'trades': [], 'realized': [],
             'options': [{'key': 'XYZ 2026-11-27 C 30', 'underlying': 'XYZ', 'right': 'C', 'strike': 30.0, 'expiry': '2026-11-27',
                          'qty': -1.0, 'cost': -50.0, 'status': 'probably assigned'}]}
    m2 = {'accounts': [acct2]}
    ok([e['probable'] for e in buyback.pending(d, m2, '2026-11-28')] == [True], 'a call that finished in the money is asked about as probable')
    acct2['opt_realized'].append({'date': '2026-11-30', 'key': 'XYZ 2026-11-27 C 30', 'underlying': 'XYZ', 'qty': 1.0, 'pnl': 50.0, 'premium': 50.0,
                                  'how': 'assignment (in stock basis)', 'known': True, 'short': True, 'right': 'C'})
    ev = buyback.events(m2)
    ok(len(ev) == 1 and not ev[0]['probable'], "the broker's report three days later is the same call-away, not a second one")
    buyback.keep_answer(d, '2:XYZ 2026-11-27 C 30', False)
    ok(not buyback.pending(d, m2, '2026-11-30'), 'letting the shares go before expiry means no question after')
    acct2['options'] = [{'key': 'XYZ 2026-12-04 C 30', 'underlying': 'XYZ', 'right': 'C', 'strike': 30.0, 'expiry': '2026-12-04',
                         'qty': -1.0, 'cost': -60.0, 'status': 'open', 'underlying_price': 33.0}]
    ok([c['symbol'] for c in buyback.itm_calls(d, m2, '2026-12-03')] == ['XYZ'] and not buyback.itm_calls(d, m2, '2026-11-30'),
       'a covered call in the money asks whether to keep the shares in its last two days')
    buyback.keep_answer(d, '2:XYZ 2026-12-04 C 30', True)
    ok(not buyback.itm_calls(d, m2, '2026-12-03') and buyback.itm_calls(d, m2, '2026-12-03', every=True)[0]['answer'] == 'keep',
       'keeping the shares is remembered: not asked again')
    acct2['options'] = [{'key': 'XYZ 2026-12-11 C 30', 'underlying': 'XYZ', 'right': 'C', 'strike': 30.0, 'expiry': '2026-12-11',
                         'qty': -1.0, 'cost': -70.0, 'status': 'open', 'underlying_price': 33.0}]
    c = buyback.itm_calls(d, m2, '2026-12-10', every=True)
    ok(not buyback.itm_calls(d, m2, '2026-12-10') and c[0]['answer'] == 'keep' and c[0]['carried'],
       'and carries to the call it was rolled into')
    acct2['options'][0]['key'] = 'XYZ 2027-05-07 C 30'
    acct2['options'][0]['expiry'] = '2027-05-07'
    ok([x['symbol'] for x in buyback.itm_calls(d, m2, '2027-05-06')] == ['XYZ'], 'but not to a call sold months later')

    # the menu: puts sized to free cash, never with margin; a put after the wash window; rolls for a call in the money
    fri = options.target_friday()
    exps = [fri + timedelta(days=7 * i) for i in range(0, 9)]
    stamp = lambda x: int(datetime(x.year, x.month, x.day, tzinfo=timezone.utc).timestamp())

    class Chains:
        def options(self, sym, exp=None):
            e = exp or stamp(fri)
            wk = max(1, (datetime.fromtimestamp(e, timezone.utc).date() - fri).days // 7 + 1)
            puts = [{'strike': float(k), 'bid': (0.4 + (k - 45) * 0.3) * wk, 'ask': (0.5 + (k - 45) * 0.3) * wk, 'impliedVolatility': 0.5,
                     'openInterest': 500, 'contractSymbol': f'{sym}P{k}'} for k in range(45, 56)]
            calls = [{'strike': float(k), 'bid': max(0.05, 53 - k) + 0.6 * wk, 'ask': max(0.05, 53 - k) + 0.7 * wk, 'impliedVolatility': 0.5,
                      'openInterest': 500, 'contractSymbol': f'{sym}C{k}'} for k in range(45, 60)]
            return {'expirations': [stamp(x) for x in exps], 'expiration': e, 'calls': calls, 'puts': puts}

    class Bars:
        bars = {}
    menu = options.Menu(Chains(), d)
    cash = lambda c, margin=False: {'positions': [], 'options': {'open': []}, 'margin': [],
                                    'accounts': [{'id': 1, 'name': 'Brokerage', 'kind': 'taxable', 'is_margin': margin, 'cash': c, 'options': []}]}
    plan = {'symbol': 'ABC', 'mode': 'below', 'cap': 50.0, 'strike': 50.0, 'to_sell': 2, 'puts_open': [], 'price': None, 'account_id': 1}
    rows = lambda model, px, pl: menu.build(model, {'ABC': {'regularMarketPrice': px}}, Bars(), {'watch': ['ABC']}, [pl])['buyback']['ABC']
    r1, r2, r3 = rows(cash(20000), 53, plan)['rows'][0], rows(cash(20000), 48.6, plan)['rows'][0], rows(cash(20000), 53, {**plan, 'mode': 'any', 'cap': None})['rows'][0]
    ok(r1['strike'] == 50 and r1['contracts'] == 2 and r2['strike'] == 48 and r3['strike'] == 53,
       'the menu pitches the highest strike allowed: $50 at a $53 price, $48 at $48.60, $53 with any strike')
    ok(rows(cash(7000), 53, plan)['rows'][0]['contracts'] == 1, 'with cash for one contract, it pitches one')
    mg = lambda excess: {**cash(-3000, True), 'margin': [{'account': 'Brokerage', 'excess': excess, 'equity': 0, 'requirement': 0, 'rows': [], 'cash_confirmed': True}]}
    rule = {'watch': ['ABC'], 'margin_floor': 2000}
    on_margin = lambda excess: menu.build(mg(excess), {'ABC': {'regularMarketPrice': 53}}, Bars(), rule, [plan])['buyback']['ABC']
    ok([r['contracts'] for r in on_margin(8000)['rows']][:1] == [1] and not on_margin(6000)['rows'] and 'room' in on_margin(6000)['note'],
       'a margin account secures a put from its buffer over the alert line: $8,000 holds one $50 put, $6,000 none')
    wash = rows(cash(20000), 53, {**plan, 'loss': 760.0, 'wash_until': (fri + timedelta(days=10)).isoformat()})['rows']
    ok(any(r['pick'] == 'after_wash' and r['expiry'] > (fri + timedelta(days=10)).isoformat() for r in wash),
       'inside a wash sale window it also offers a put that expires after it')
    class NoBid(Chains):
        def options(self, sym, exp=None):
            ch = super().options(sym, exp)
            for o in ch['puts']:
                if o['strike'] == 50:
                    o['bid'], o['ask'], o['impliedVolatility'] = 0.0, 0.9, 4.5      # an ask, nobody bidding, a wild IV
                if o['strike'] == 49:
                    o['bid'], o['ask'] = 0.10, 0.60                              # a wide spread
            return ch
    nb = options.Menu(NoBid(), d).build(cash(20000), {'ABC': {'regularMarketPrice': 53}}, Bars(), {'watch': ['ABC']}, [plan])['buyback']['ABC']['rows'][0]
    ok(nb['strike'] == 49 and nb['premium_kind'] == 'bid' and abs(nb['premium'] - 0.10) < 1e-9,
       'a contract nobody bids on is never pitched; a wide spread counts the bid, not the middle')
    built = menu.build(cash(20000), {'ABC': {'regularMarketPrice': 53}}, Bars(), {'watch': ['ABC']}, [plan])
    ok(not any(x['symbol'] == 'ABC' for x in built['puts'] + built['skips']), 'and keeps it out of the regular put list')
    itm = cash(0)
    itm['accounts'][0]['options'] = [{'key': 'ABC C 50', 'underlying': 'ABC', 'right': 'C', 'strike': 50.0, 'expiry': fri.isoformat(),
                                      'qty': -1.0, 'cost': -80.0, 'status': 'open', 'underlying_price': 53.0}]
    rl = menu.build(itm, {'ABC': {'regularMarketPrice': 53}}, Bars(), {}, [])['rolls']
    up = next((c for c in rl[0]['choices'] if c['kind'] == 'up'), None) if rl else None
    ok(up and up['net'] >= 0 and up['strike'] > 50 and up['expiry'] > fri.isoformat(),
       f"a covered call in the money gets a roll up and out for a credit ({up and up['strike']} call {up and up['expiry']})")
    ok(rl[0]['verdict'] == 'next' and rl[0]['pick']['expiry'] == (fri + timedelta(days=7)).isoformat() and rl[0]['pick']['strike'] == 50
       and len(rl[0]['ladder']) == 8 and rl[0].get('timing') and rl[0]['pick']['order']['side'] == 'credit' and rl[0]['pick']['order']['limit'] > 0,
       f"next week at the same strike meets a 1% weekly target ({rl[0]['pick']['yield_wk'] * 100:.1f}%), with a time to roll")
    hi = menu.rolls(itm, {'ABC': {'regularMarketPrice': 53}}, {'target_low': 2.0})[0]
    ok(hi['verdict'] == 'thin' and hi['pick'], 'no roll meets a 2% weekly target: it says so and names the one that pays the most a week')
    shutil.rmtree(folder, ignore_errors=True)

def theta_math():
    """Time decay and roll timing, offline (fin/theta.py): the session clock skips nights and weekends; with the share
    price flat, what has decayed is the time value sold less the time value left; a call near the strike pays the most to
    roll at the end of its life, one deep in the money pays the most now; the roll ladder picks the nearest expiry that
    meets the weekly target and says when none does."""
    from datetime import datetime, timedelta
    from fin import theta
    c = theta.Clock(datetime(2026, 11, 30).date(), datetime(2026, 12, 11).date())
    fri, mon = datetime(2026, 12, 4, 16, 0), datetime(2026, 12, 7, 9, 30)
    ok(abs(c.at(mon) - c.at(fri)) < 1e-9 and abs(c.at(datetime(2026, 12, 7, 12, 45)) - c.at(mon) - 0.5) < 1e-9,
       'the clock stands still from Friday close to Monday open, and half a session is half a day')
    iv = theta.implied(theta.price(100, 105, 4, 0.6, 'C'), 100, 105, 4, 'C')
    ok(iv and abs(iv - 0.6) < 1e-4, 'the volatility read back from a price is the one that made it')
    # a 105 call sold Monday at the open with the price flat at 100 all week, looked at Wednesday at the close
    sold = datetime(2026, 11, 30, 9, 30)
    end = c.close(datetime(2026, 12, 4).date())
    p0 = theta.price(100, 105, end - c.at(sold), 0.6, 'C')
    now = datetime(2026, 12, 2, 16, 0)
    mark = theta.price(100, 105, end - c.at(now), 0.6, 'C')
    bars = []
    t = sold
    while t < now:
        if t.weekday() < 5 and 570 <= t.hour * 60 + t.minute < 960:
            bars.append((theta.unix(t), 100.0, 100.0))
        t += timedelta(minutes=5)
    o = {'key': 'X 2026-12-04 C 105', 'underlying': 'X', 'right': 'C', 'strike': 105.0, 'expiry': '2026-12-04', 'qty': -1.0,
         'cost': -p0 * 100, 'lots': [{'date': '2026-11-30', 'ts': '2026-11-30T14:30:00Z', 'qty': 1.0, 'amount': p0 * 100}]}
    tr = theta.track(o, 100.0, mark, bars, now=now)
    want = (p0 - mark) / p0
    ok(tr and abs(tr['decayed'] - (p0 - mark)) < 0.002 and abs(tr['harvested'] - want) < 0.005,
       f"price flat: {tr and tr['harvested'] * 100:.0f}% of the time decay in, the time value sold less what is left ({want * 100:.0f}%)")
    ok(tr['history'][0][1] == round(p0, 4) and abs(tr['ahead'][-1][1]) < 1e-9, 'the chart starts at the sale and reaches nothing by expiry')
    # rolling a call just in the money two days out into next week: best at the end; deep in the money: now
    s = 106.0
    old = {'strike': 105.0, 'expiry': '2026-12-04', 'mid': theta.price(s, 105, 2, 0.6, 'C')}
    new = {'strike': 105.0, 'expiry': '2026-12-11', 'mid': theta.price(s, 105, 7, 0.6, 'C')}
    tm = theta.timing(old, new, s, new['mid'] - old['mid'] - 0.03, now=now)
    ok(tm and tm['rec'] == len(tm['points']) - 1 and tm['points'][tm['rec']]['label'] == 'Friday 3:30 PM' and tm['gain'] > 0.3,
       f"near the strike the credit grows to Friday: +{tm and tm['gain']:.2f} a share by 3:30 PM")
    ok(abs(tm['points'][0]['credit'] - (new['mid'] - old['mid'] - 0.03)) < 1e-9 and tm.get('up5') is not None and tm.get('down5') is None,
       'it starts from what the roll pays now, and says a 5% drop leaves nothing to roll')
    deep = {'strike': 80.0, 'expiry': '2026-12-04', 'mid': 26.0}
    later = {'strike': 80.0, 'expiry': '2026-12-11', 'mid': theta.price(s, 80, 7, 0.6, 'C')}
    tm2 = theta.timing(deep, later, s, later['mid'] - 26.0, now=now)
    ok(tm2 and tm2['rec'] == 0, 'deep in the money with no time value left: roll now')
    # the price to name, and the room a thin market gets
    easy = theta.roll_price({'bid': 1.00, 'ask': 1.04, 'openInterest': 900}, {'bid': 1.50, 'ask': 1.54, 'openInterest': 400})
    ok(easy['tier'] == 'liquid' and easy['side'] == 'credit' and easy['limit'] == 0.49 and abs(easy['last'] - 0.46) < 1e-9,
       'an easy roll: Credit $0.49 (a fifth of the way from the $0.50 middle to the $0.46 natural price), walked no lower than $0.46')
    thin = theta.roll_price({'bid': 0.80, 'ask': 1.10, 'openInterest': 8}, {'bid': 0.90, 'ask': 1.40, 'openInterest': 15})
    ok(thin['tier'] == 'thin' and thin['side'] == 'credit' and thin['limit'] == 0.01 and thin['step'] == 0.05,
       'a thin roll starts halfway from the $0.20 middle to the $0.20 debit natural: about even, so the smallest credit, in 5-cent steps')
    ok(theta.deadline(datetime(2026, 12, 4).date(), now, 'thin') == datetime(2026, 12, 3, 15, 30)
       and theta.deadline(datetime(2026, 12, 4).date(), now, 'fair') == datetime(2026, 12, 4, 14, 0)
       and theta.deadline(datetime(2026, 12, 4).date(), datetime(2026, 12, 4, 13, 0), 'thin') == datetime(2026, 12, 4, 15, 30),
       'a thin market ends the window the day before expiry, a fair one at 2 PM on the day, and on the day itself whatever is left')


def goal_math():
    """The weekly premium goal, offline (fin/goal.py): the goal is the larger of today's loan and the last three months
    of charges; a week's premium is sales less buy-backs, Monday to Sunday; the rhythm follows each expiry calendar."""
    from datetime import date, timedelta
    from fin import goal
    model = {'today': '2026-12-04', 'margin': [{'interest_year': -5200.0, 'rate': 0.05}],
             'costs': {'margin_interest_by_month': [{'month': '2026-09', 'amount': 130.0}, {'month': '2026-10', 'amount': 130.0},
                                                    {'month': '2026-11', 'amount': 130.0}, {'month': '2026-12', 'amount': 999.0}]},
             'accounts': [{'name': 'A', 'opt_cash': [
                 {'date': '2026-11-30', 'amount': 40.0, 'underlying': 'XYZ', 'right': 'C', 'key': 'k1', 'qty': 1, 'how': 'sold'},
                 {'date': '2026-12-02', 'amount': -15.0, 'underlying': 'XYZ', 'right': 'C', 'key': 'k1', 'qty': 1, 'how': 'bought back'},
                 {'date': '2026-12-02', 'amount': 25.0, 'underlying': 'XYZ', 'right': 'P', 'key': 'k2', 'qty': 1, 'how': 'sold'},
                 {'date': '2026-11-29', 'amount': 500.0, 'underlying': 'XYZ', 'right': 'C', 'key': 'k0', 'qty': 1, 'how': 'sold'}]}]}
    g = goal.summary(model)
    ok(g['loan_week'] == 100.0 and g['charges_week'] == 30.0 and g['goal'] == 100.0 and g['source'] == 'loan',
       f"goal: today's loan $100 a week over charges $30 a week (got {g['goal']}, {g['source']})")
    ok(g['so_far'] == 50.0 and g['weeks'][-1]['calls'] == 25.0 and g['weeks'][-2]['premium'] == 500.0 and g['left'] == 50.0,
       f"goal: this week is sales less buy-backs from Monday, Sunday's sale in the week before (got {g['so_far']})")
    ok(goal.summary(model, {'weekly_goal': 60})['goal'] == 60.0, 'goal: an amount you set takes the place of the interest')
    mon = date(2026, 12, 7)
    days = [mon + timedelta(days=i) for i in range(5)]
    daily = goal._walk(days, mon, days[-1], False)
    mwf = goal._walk([days[0], days[2], days[4]], mon, days[-1], False)
    wk = goal._walk([days[4]], mon, days[-1], True)
    ok(daily == [(d, d) for d in days], 'rhythm: calls every weekday sell each morning for that afternoon')
    ok(mwf == [(days[0], days[0]), (days[1], days[2]), (days[3], days[4])], 'rhythm: Mon/Wed/Fri expiries sell Monday, Tuesday for Wednesday, Thursday for Friday')
    ok(wk == [(mon, days[4])] and goal._walk([days[4]], days[1], days[-1], True) == [], 'rhythm: Friday weeklies sell Monday only')
    late = goal._walk(days, days[1], days[1], False, today=days[1], now_min=14 * 60)
    ok(late == [], 'rhythm: after 1:30 PM a same-day call waits for the next morning')
    ok(goal.rhythm_text(mwf, False) == 'Monday for that afternoon, Tuesday for Wednesday, Thursday for Friday'
       and goal.rhythm_text(daily, False) == 'Every weekday, for that afternoon', 'rhythm: in words')
    v = goal.realized_vol([100 * (1.01 if i % 2 else 1) for i in range(30)])
    ok(v and 0.1 < v < 0.3, f'goal: volatility from daily closes ({v})')
    # orders for the open: the night alert's timing, and limits under what the calls are worth
    from datetime import datetime
    ok(goal.night_due(datetime(2026, 12, 3, 23, 0), 22) == (date(2026, 12, 4), datetime(2026, 12, 3, 22, 0))
       and goal.night_due(datetime(2026, 12, 4, 10, 0), 22) == (date(2026, 12, 7), datetime(2026, 12, 6, 22, 0))
       and goal.night_due(datetime(2026, 12, 4, 10, 0), 6) == (date(2026, 12, 7), datetime(2026, 12, 7, 6, 0)),
       'open orders: the alert goes out the evening before the next market day, or that morning')

    class Y:
        def _get(self, url):
            return {}

    class M:
        y = Y()
    chain = {'calls': [{'strike': k, 'contractSymbol': f'X{k}'} for k in (28.5, 29.0, 29.5, 30.0, 30.5, 31.0, 32.0)]}
    fri = date(2026, 12, 4)
    od = goal._open(M(), 'X', chain, 28.8, fri, fri, datetime(2026, 12, 4, 4, 30), 3, {'target': 0.0014, 'goal': 0.11}, {}, None, 0.04, vol=1.2)
    legs = od and od['orders']
    ok(od and sum(x['n'] for x in legs) == 3 and all(x['limit'] < x['fair'] for x in legs) and od['s_low'] < 28.8
       and od['pick']['delta'] <= goal.TOP_DELTA and legs[0]['strike'] > legs[-1]['strike'] and od['iv_from'] == 'recent moves'
       and abs(od['iv'] - 1.2 * goal.SESSION) < 1e-6,
       f"open orders: a ladder of 3, safest first, each limit under its value at a flat open (got {[(x['strike'], x['n'], x['limit'], x['fair']) for x in legs or ()]})")
    pl = {'due': [{'symbol': 'X', 'expiry': '2026-12-04', 'same_day': True, 'open': od}], 'live': False, 'is_today': True,
          'day': '2026-12-04', 'goal': 79.0, 'so_far': 46.0}
    note = goal.night_alert(pl)
    ok(note and note['title'] == 'Orders for Friday\u2019s open' and 'X calls for today: ' in note['body'] and f"at ${legs[-1]['limit']:.2f}" in note['body'],
       f"open orders: the night alert ({note and note['body'][:90]})")

    class DB:
        def __init__(self):
            self.s = {}

        def setting(self, k, d=None):
            return self.s.get(k, d)

        def set_setting(self, k, v):
            self.s[k] = v

    class YO:
        def options(self, sym, epoch):
            return {'quote': {'regularMarketPrice': 28.9}, 'calls': [{'strike': 30.0, 'bid': 0.06, 'ask': 0.08}, {'strike': 29.5, 'bid': 0.11, 'ask': 0.13}]}
    class YN:
        def options(self, sym, epoch):
            return {'quote': {'regularMarketPrice': 28.9}, 'calls': [{'strike': 30.0, 'bid': 0, 'ask': 0}, {'strike': 29.5, 'bid': 0, 'ask': 0}]}
    db = DB()
    goal.remember(db, pl)
    ok(goal.check(db, YN(), '2026-12-04') is None and not db.s['open_orders']['2026-12-04'].get('checked'),
       'open orders: no bids yet just after the open is not a miss: it is tried again')
    e = goal.check(db, YO(), '2026-12-04')
    r = goal.record(db)
    filled = [o['filled'] for o in e['rows'][0]['orders']]
    ok(filled == [True, False] and r['mornings'] == 1 and r['orders'] == 2 and r['filled'] == 1 and e['checked'] and goal.check(db, YO(), '2026-12-04') is None,
       f'open orders: the morning check marks which limits the opening bid reached, once (got {filled}, {r})')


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
    ok('STANDBYIDLE 1800' in back and 'HIBERNATEIDLE' not in back and 'reg delete' in back, 'turning it off puts back only what it read before')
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


def sellfirst_math():
    """What to sell first, offline: the weakest grade goes first, a sale frees its maintenance rate of cushion, the last
    sale is only what the goal needs, a fall-it-can-take goal lands on it, covered shares stay, a wash sale saves nothing."""
    from fin import sellfirst as sf
    model = {'today': '2026-11-30', 'accounts': [{'id': 1, 'name': 'M', 'options': [{'status': 'open', 'right': 'C', 'qty': -1, 'underlying': 'AAA'}]}],
             'positions': [
                 {'symbol': 'AAA', 'name': 'A', 'price': 100, 'accounts': [{'id': 1, 'qty': 200}], 'lots': [{'account': 'M', 'qty': 200, 'cost': 10000, 'date': '2026-01-02'}]},
                 {'symbol': 'BBB', 'name': 'B', 'price': 50, 'accounts': [{'id': 1, 'qty': 100}], 'lots': [{'account': 'M', 'qty': 100, 'cost': 8000, 'date': '2026-02-01'}]},
                 {'symbol': 'CCC', 'name': 'C', 'price': 10, 'accounts': [{'id': 1, 'qty': 1000}], 'lots': [{'account': 'M', 'qty': 1000, 'cost': 10000, 'date': '2024-01-01'}]}]}
    mg = {'account': 'M', 'long_value': 35000, 'debt': 20000, 'equity': 15000, 'requirement': 9500, 'excess': 5500, 'rate': 0.05,
          'rows': [{'symbol': 'AAA', 'pct': 0.25, 'req': 5000}, {'symbol': 'BBB', 'pct': 0.4, 'req': 2000}, {'symbol': 'CCC', 'pct': 0.25, 'req': 2500}]}
    grades = {'AAA': 'A', 'BBB': 'F', 'CCC': 'C'}
    taxer = lambda st, lt: 0.2 * st + 0.1 * lt          # noqa: E731
    r = sf.plan(model, mg, 'cushion', 6500, grades, taxer, set())
    st = r['steps']
    ok(r['met'] and len(st) == 1 and st[0]['symbol'] == 'BBB' and st[0]['shares'] == 50 and abs(st[0]['frees'] - 1000) < 0.01
       and abs(r['after']['cushion'] - 6500) < 0.01 and abs(st[0]['tax'] + 300) < 0.01,
       'a $1,000 cushion: 50 shares of the F stock at 40% maintenance, and its loss takes $300 off the tax')
    r = sf.plan(model, mg, 'drop', 50, grades, taxer, set())
    ok([x['symbol'] for x in r['steps']] == ['BBB', 'CCC'] and r['steps'][1]['shares'] == 600 and abs(r['after']['drop'] - 0.5) < 1e-6
       and r['left_out'] == [{'symbol': 'AAA', 'shares': 100}],
       f"to take a 50% fall: all the F stock, then 600 shares of the C stock lands on it; the 100 covered shares stay ({[(x['symbol'], x['shares']) for x in r['steps']]})")
    r = sf.plan(model, mg, 'cushion', 6500, grades, taxer, {'BBB'})
    ok(r['steps'][0]['wash'] and abs(r['steps'][0]['tax']) < 0.01, 'a loss inside the wash sale window saves nothing this year')
    r = sf.plan(model, mg, 'leverage', 2.0, grades, taxer, set())
    ok(r['met'] and len(r['steps']) == 1 and abs(r['after']['leverage'] - 2.0) < 1e-6, 'leverage down to 2x: $5,000 of holdings sold')
    ok(sf.plan(model, mg, 'cushion', 5000, grades, taxer, set())['steps'] == [], 'a goal already met sells nothing')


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

def bands_math():
    """Bollinger bands, offline: the bands are the 20-day average plus and minus two standard deviations, a jump after
    a run is told apart from one out of a quiet stretch, today's price counts as today's close, and the test adds up."""
    import math
    import random
    from fin import bands as bd
    px = [100 + (i % 5) for i in range(40)]
    mid, up, lo = bd.calc(px)
    w = px[-20:]
    m = sum(w) / 20
    sd = math.sqrt(sum((x - m) ** 2 for x in w) / 20)
    ok(mid[18] is None and abs(mid[-1] - m) < 1e-9 and abs(up[-1] - m - 2 * sd) < 1e-9 and abs(lo[-1] - m + 2 * sd) < 1e-9,
       'the bands are the 20-day average and two standard deviations each way')
    k = bd.strike_at(100, 30 / 365, 0.5, 'C', 0.40)
    ok(abs(bd._ncdf((math.log(100 / k) + (0.04 + 0.125) * 30 / 365) / (0.5 * math.sqrt(30 / 365))) - 0.40) < 1e-6, 'a strike is placed at the delta asked for')
    ok(bd.kind('above', 1.4, False) == 'run' and bd.kind('above', 0.2, True) == 'quiet' and bd.kind('below', -1.2, False) == 'run'
       and bd.kind('below', 1.2, False) == 'plain' and bd.kind(None, 2, False) is None, 'a run, a quiet stretch and neither are told apart')
    random.seed(7)
    dates, closes = [], []
    d, p = __import__('datetime').date(2024, 1, 1), 50.0
    for i in range(400):
        while d.weekday() >= 5:
            d += __import__('datetime').timedelta(days=1)
        p *= math.exp(random.gauss(0.0004, 0.02))
        dates.append(d.isoformat())
        closes.append(p)
        d += __import__('datetime').timedelta(days=1)
    r = bd.reading(dates, closes, closes)
    hi = bd.reading(dates, closes, closes, live=r['up'] * 1.1, today='2030-01-02')
    ok(r and hi and hi['side'] == 'above' and hi['days_out'] >= 1 and hi['chart']['dates'][-1] == '2030-01-02' and hi['live'],
       "today's price past the upper band reads as above it, as today's bar")
    same = bd.reading(dates, closes, closes, live=closes[-1], today=dates[-1])
    ok(same['chart']['dates'][-1] == dates[-1] and len(same['chart']['dates']) == len(r['chart']['dates']), "a price for the last bar's own day replaces that bar")
    t = bd.test({'AAA': (dates, closes, closes, False), 'FFF': (dates, closes, closes, True)}, '2030-01-02')
    st = t['buy']['stock']['calls']
    ok(t['setups'] > 0 and st['all']['n'] == sum(st[x]['n'] for x in ('run', 'quiet', 'plain')) and set(t['sell']) == {'stock', 'fund'},
       f"the test counts each setup once by kind ({t['setups']} setups)")
    ok(bd.good({'n': 60, 'avg': 0.02, 'won': 0.5}) and not bd.good({'n': 60, 'avg': -0.01, 'won': 0.6}) and not bd.good({'n': 20, 'avg': 0.3, 'won': 0.7}),
       'tested well needs money made on average, 45% winners and 50 trades')
    ok(str(bd.trading_days('2026-12-04', 10)) == '2026-12-18', 'ten trading days on from a Friday is two Fridays later')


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


def main():
    estimates()
    stocks()
    congress_math()
    congress_filings_math()
    crystal_math()
    fx_region_math()
    desk_notes_math()
    buyback_math()
    theta_math()
    goal_math()
    phone_math()
    tax_math()
    briefing_math()
    sellfirst_math()
    week_math()
    bands_math()
    advice_math()
    stage = os.path.abspath(sys.argv[sys.argv.index('--stage') + 1]) if '--stage' in sys.argv else None
    if not stage:                                       # no built files handed over: build them now
        from tools import build_release
        build_release.main()
        stage = os.path.join(ROOT, 'dist', 'stage', 'app')
    tmp = tempfile.mkdtemp(prefix='basis-smoke-')
    app = os.path.join(tmp, 'app')
    shutil.copytree(stage, app)
    ts_state = os.path.join(tmp, 'tailscale.json')
    env = dict(os.environ, FIN_MODE='desktop', FIN_DATA=os.path.join(tmp, 'data'), FIN_BACKUPS=os.path.join(tmp, 'backups'),
               BASIS_TAILSCALE=os.path.join(ROOT, 'tools', 'mock_tailscale.py'), BASIS_TAILSCALE_STATE=ts_state,
               FIN_LOGS=os.path.join(tmp, 'logs'), SNAPTRADE_BASE=f'http://127.0.0.1:{MOCK}', BASIS_TEST='1',
               BASIS_UPDATE_API=f'http://127.0.0.1:{GH}/latest')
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
        ok(bool(fr) and fr['job']['done'] and fr['ready'], f"the first sync finishes ({fr and fr['job'].get('error')})")
        code, m = call('/api/model', timeout=90)
        ok(code == 200 and len(m['accounts']) == 3 and len(m['positions']) >= 14, f"3 accounts and {len(m.get('positions', []))} holdings are read")
        ok(m['net_worth'] > 40000 and m['app']['ready'], f"net worth is computed ({round(m['net_worth'])})")
        mg = (m.get('margin') or [{}])[0]
        ok(12000 < mg.get('debt', 0) < 16000, f"the margin loan is read ({round(mg.get('debt', 0))})")
        ok(all(not a['gaps']['shares'] for a in m['accounts']), 'share counts match the broker')
        types = {p.get('type') for p in m['positions']}
        ok('Bitcoin & Equivalents' in types and 'Crypto & Equivalents' in types, 'Bitcoin and crypto are grouped on their own')
        for p in ('/api/setup', '/api/snaptrade', '/api/agent', '/api/update', '/api/doom?brief=1', '/api/euphoria?brief=1', '/api/dip', '/api/activity', '/api/stocks', '/api/buyback', '/api/tax', '/api/briefing', '/api/briefing?s=VOO'):
            ok(call(p, timeout=120)[0] == 200, f'{p} answers')
        code, sfp = call('/api/sellfirst?goal=drop&target=30', timeout=120)
        ok(code == 200 and sfp.get('before') and isinstance(sfp.get('steps'), list), f"what to sell first answers ({len(sfp.get('steps') or [])} sales)")
        code, wkp = call('/api/week', timeout=120)
        ok(code == 200 and wkp.get('weeks') and 'ret' in wkp, 'the weekly review answers')
        mm = call('/api/model', timeout=90)[1]
        ok(mm['margin_on'] and mm['margin_how'].startswith('found: ') and mm['margin'], f"margin is on by itself for an account that borrows ({mm['margin_how']})")
        ok(call('/api/margin-on', {'on': False}, timeout=120)[1].get('on') is False, 'margin is switched off')
        mm = call('/api/model', timeout=90)[1]
        ok(mm['margin'] == [] and mm['leverage'] is None and 'margin' not in mm['grades']['items'] and call('/api/sellfirst', timeout=60)[1].get('none'),
           'off, no page sees a margin account, leverage, a margin grade or What to sell first')
        ok(call('/api/margin-on', {'on': None}, timeout=120)[1].get('on') is True, 'back to reading it from the accounts')
        ok(call('/api/crystal')[1] == {'on': False}, 'the Crystal Ball starts off and fetches nothing')
        ok(call('/api/crystal-on', {'on': True})[0] == 200 and call('/api/crystal')[1].get('on') is True, 'the Crystal Ball is switched on')
        ok(call('/api/trades', timeout=60)[1].get('on') is False, 'trading options starts off, with no Option trades page')
        ok(call('/api/trades-options', {'on': True})[0] == 200, 'trading options is switched on')
        code, trp = call('/api/trades', timeout=180)
        ok(code == 200 and trp.get('on') and isinstance(trp.get('setups'), list) and trp.get('test') is not None,
           f"the Option trades page answers ({len(trp.get('setups') or [])} setups, {trp.get('covered')} holdings with bands)")
        call('/api/trades-options', {'on': False})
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
        # Congress's trades: on by default; off, nothing is downloaded or shown and the grade is the insiders alone
        ok(call('/api/model', timeout=90)[1].get('congress_on') is True, 'Congress trades start on')
        ok(call('/api/congress-on', {'on': False})[0] == 200 and call('/api/congress', timeout=60)[1] == {'off': True}, 'Congress trades are switched off')
        ok(call('/api/stocks', timeout=120)[0] == 200, 'the graded list answers without them')
        call('/api/congress-on', {'on': True})
        # pages taken out of the menu: only the ones that may be
        ok(call('/api/menu-pages', {'hidden': ['doom', 'settings', 'nope']})[1].get('hidden') == ['doom']
           and call('/api/model', timeout=90)[1].get('menu_hidden') == ['doom'], 'a page comes out of the menu, core pages stay')
        call('/api/menu-pages', {'hidden': []})
        code, pk = call('/api/week-peek', timeout=60)
        ok(code == 200 and 'show' in pk, 'the week just ended answers for Home')
        if pk.get('show'):
            call('/api/week-seen', {'week': pk['week']})
            ok(call('/api/week-peek', timeout=60)[1].get('show') is False, 'and is gone once seen')
        ok(call('/api/congress', timeout=60)[0] == 200, '/api/congress answers')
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
           'it is left out of the accounts and holdings')
        acts = call('/api/activity?limit=3000')[1]['rows']
        ok(bool(acts) and all(r['account'] != cr['name'] for r in acts), 'and out of the activity list')
        ok(not call('/api/snaptrade')[1]['diffs'], 'the broker check shows no differences for it')
        ok(call('/api/account/hide', {'id': cr['id'], 'hidden': False})[0] == 200, 'it is switched back on')
        code, m3 = call('/api/model', timeout=90)
        ok(code == 200 and len(m3['accounts']) == 3 and len(m3['positions']) == len(m['positions']) and not m3['hidden_accounts'],
           'every account and holding is back')
        # selling options starts off; on adds the weekly menu, wheel trades and projected premium, and it switches back
        ok(not m3['sells_options'] and not m3['income']['next12']['options_pace'], 'selling options starts off, with no premium projected')
        code, w = call('/api/wheel', timeout=90)
        ok(code == 200 and isinstance(w.get('trades'), list) and 'closed' in w, f"wheel trades are worked out ({len(w.get('trades') or [])})")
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
