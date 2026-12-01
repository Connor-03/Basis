"""Trades members of Congress report, for the stock analysis and the Doom dashboard.

Members of the House and Senate must report each trade by them, their spouse or their children within 45 days of the
trade (the STOCK Act). A report gives the day, buy or sell, and the amount as a range ($1,001 to $15,000, ..., $1M to
$5M); some, like Paul Pelosi's, also give the share count. The House Clerk and the Senate publish them as filings.

Source: Capitol Trades (capitoltrades.com), which reads those filings and adds the closing price that day and an
estimated share count: its site's own data feed, no key. Every trade it lists is kept here (table congress_trades),
fetched once in full and then every few hours from the newest reports back to the first one already known.

When Capitol Trades fails (an error, a timeout, or an answer in a shape this does not know), the same background
refresh reads the official filings instead, at most every 6 hours (fin/congress_filings.py): the House Clerk's reports
and the Senate's eFD reports filed this year (and last year too in January and February). Reports filed on paper are
scanned images: they are skipped and counted in the log. These rows carry negative ids and no price; on the stock and
member pages a price is filled in from the daily closes Basis already keeps for that stock, with the share count
estimated from the middle of the range, as Capitol Trades does. No trade is counted twice: a trade already kept from
another filing (the same member, stock, day, buy or sell, and range: a report filed twice, or amended) is not added,
and once Capitol Trades answers again, a row read from a filing goes when Capitol Trades lists that filing or that same
trade. Tests (BASIS_TEST) never read the filings.

Each trade is sorted into a kind: buy, sell, exercise (call options turned into shares: the cost was paid when the
options were bought, so the strike is not a price paid), gift (shares given to a charity or a trust: not a sale),
exchange (a merger or spin-off) or other. Option trades keep their contracts, strike and expiry from the description.

A trade's dollars: the share count times the price that day when the report gives the shares, else the middle of the
reported range. A member's return on a buy is the price now against the price that day, whether or not they still
hold it; Basis sets it against VOO over the same days.
"""
import bisect
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

from . import congress_filings

API = 'https://bff.capitoltrades.com/trades'
UA = {'User-Agent': 'Mozilla/5.0'}
PAGE = 100
TEST_PAGES = 3 if os.environ.get('BASIS_TEST') else None      # tests read a few pages, not the whole history
OFFICIAL_EVERY = 6 * 3600                        # the official filings, at most this often while Capitol Trades fails
MIN_NET = 15000          # a member counts as buying or selling a stock past this, net (or always, if you follow them)
# who you follow until you change it (the Follow button on a member): Nancy Pelosi, and the members Unusual Whales'
# yearly Congress trading reports found with the highest returns. 2024 (Fortune, Jan 8 2025): David Rouzer, best of
# all, and Ron Wyden. 2025 (Benzinga, Jan 16 2026, the top 10): Warren Davidson, Donald Norcross, Terri Sewell, Bryan
# Steil, Alex Padilla, Nick LaLota, Rick Scott, Michael Guest, Tom McClintock, Dwight Evans. Bioguide IDs, checked
# against the congress-legislators list.
DEFAULT_FOLLOW = ['P000197', 'R000603', 'W000779', 'D000626', 'N000188', 'S001185', 'S001213', 'P000145', 'L000598',
                  'S001217', 'G000591', 'M001177', 'E000296']
RANGES = [(1001, 15000), (15001, 50000), (50001, 100000), (100001, 250000), (250001, 500000), (500001, 1000000),
          (1000001, 5000000), (5000001, 25000000), (25000001, 50000000), (50000001, None)]
OPTION_RE = re.compile(r'([\d,]+)\s+(call|put)\s+options?\s+with\s+a\s+strike\s+price\s+of\s+\$([\d,.]+)\s+and\s+an\s+'
                       r'expiration\s+date\s+of\s+(\d{1,2})/(\d{1,2})/(\d{2,4})', re.I)
LOCK = threading.Lock()


def init(db):
    db.x('CREATE TABLE IF NOT EXISTS congress_trades(tx_id INTEGER PRIMARY KEY, pol_id TEXT, name TEXT, party TEXT, '
         'chamber TEXT, state TEXT, ticker TEXT, issuer TEXT, asset TEXT, tx_type TEXT, kind TEXT, tx_date TEXT, '
         'pub_date TEXT, price REAL, size REAL, exact INTEGER, value REAL, owner TEXT, comment TEXT, url TEXT, opt TEXT)')
    db.x('CREATE INDEX IF NOT EXISTS congress_ticker ON congress_trades(ticker, tx_date)')
    db.x('CREATE INDEX IF NOT EXISTS congress_pol ON congress_trades(pol_id, tx_date)')


def range_of(value):
    """The reported range a midpoint stands for, as (low, high)."""
    for lo, hi in RANGES:
        if value is not None and (hi is None or value <= hi) and value >= lo - 1:
            return lo, hi
    return None, None


def _ticker(t):
    for raw in ((t.get('asset') or {}).get('assetTicker'), (t.get('issuer') or {}).get('issuerTicker')):
        if raw and ':' in raw:
            return raw.split(':')[0].replace('/', '-').upper()
    raw = (t.get('asset') or {}).get('assetTicker') or ''
    m = re.match(r'^([A-Z.]{1,6})\s+US\s', raw)                   # an option written as "GOOGL US 01/16/26 C150"
    return m.group(1).replace('.', '-') if m else None


def _kind(t):
    c, typ = (t.get('comment') or '').lower(), t.get('txType')
    if 'exercised' in c or 'exercise of' in c:
        return 'exercise'
    if any(w in c for w in ('contribution of', 'gift', 'donat')):
        return 'gift'
    if typ in ('buy', 'sell', 'exchange'):
        return typ
    return 'other'


def _option(comment):
    m = OPTION_RE.search(comment or '')
    if not m:
        return None
    y = int(m.group(6))
    y += 2000 if y < 100 else 0
    return {'contracts': int(m.group(1).replace(',', '')), 'right': 'C' if m.group(2).lower() == 'call' else 'P',
            'strike': float(m.group(3).replace(',', '')), 'expiry': date(y, int(m.group(4)), int(m.group(5))).isoformat()}


def _row(t):
    p = t.get('politician') or {}
    name = ' '.join(x for x in ((p.get('nickname') or p.get('firstName')), p.get('lastName')) if x)
    asset = (t.get('asset') or {}).get('assetType')
    opt = _option(t.get('comment')) if asset == 'stock-options' else None
    exact = t.get('sizeRangeLow') is None and t.get('size') is not None
    return (t['_txId'], t.get('_politicianId'), name, p.get('party'), t.get('chamber') or p.get('chamber'), (p.get('_stateId') or '').upper(),
            _ticker(t), (t.get('issuer') or {}).get('issuerName'), asset, t.get('txType'), _kind(t), t.get('txDate'),
            (t.get('pubDate') or '')[:10], t.get('price'), t.get('size'), 1 if exact else 0, t.get('value'), t.get('owner'),
            (t.get('comment') or '')[:600], t.get('filingURL'), json.dumps(opt) if opt else None)


def _page(n):
    url = f'{API}?pageSize={PAGE}&page={n}'
    for wait in (3, 10, 0):                            # a slow handshake now and then: try a page three times
        try:
            d = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40).read())
            items = d.get('data') if isinstance(d, dict) else None
            total = ((d.get('meta') or {}).get('paging') or {}).get('totalPages') if isinstance(d, dict) else None
            usable = [t for t in items if isinstance(t, dict) and t.get('_txId') and t.get('_politicianId') and t.get('txDate')] \
                if isinstance(items, list) else []
            if not isinstance(total, int) or not isinstance(items, list) or (items and not usable) or (n == 1 and not items):
                raise ValueError(f'Capitol Trades page {n} is not in the shape expected')
            return usable, total
        except (OSError, ValueError):
            if not wait:
                raise
            time.sleep(wait)


def _store(db, items):
    _put(db, [_row(t) for t in items if t.get('_txId')])


def _put(db, rows):
    db.many('INSERT OR REPLACE INTO congress_trades VALUES(' + ','.join('?' * 21) + ')', rows)


def _same(pol_id, ticker, day, side, value):
    """What makes two rows one trade: the member, the stock, the day, buy or sell, and the range (None without a
    ticker: a bond or a private holding is only matched by its filing)."""
    return (pol_id, ticker, day, side, value) if ticker else None


def _unseen(db):
    """A filter for rows read from official filings: it drops a trade already kept from another filing (a report filed
    twice, or amended), and counts what it drops in .dropped."""
    taken = {}
    for r in db.q('SELECT pol_id, ticker, tx_date, tx_type, value, url FROM congress_trades WHERE ticker IS NOT NULL'):
        taken.setdefault(_same(r['pol_id'], r['ticker'], r['tx_date'], r['tx_type'], r['value']), congress_filings.filing(r['url']))

    def keep(items):
        out = []
        for t in items:
            r = _row(t)
            k, f = _same(r[1], r[6], r[11], r[9], r[16]), congress_filings.filing(r[19])
            if k and taken.get(k, f) != f:
                keep.dropped += 1
                continue
            if k:
                taken.setdefault(k, f)
            out.append(r)
        return out
    keep.dropped = 0
    return keep


def refresh(db, log=print):
    """New reports first, back to the first trade already kept; the full history once, a little at a time (it resumes
    where it stopped). Returns the number of pages read. When Capitol Trades fails, the official filings instead
    (official()), and the number of reports read from them."""
    if not LOCK.acquire(blocking=False):
        return 0
    try:
        init(db)
        try:
            n = _capitol(db)
        except Exception as e:
            log('congress: Capitol Trades failed:', str(e)[:160])
            try:
                return official(db, log)
            except Exception as e2:
                log('congress: official filings:', str(e2)[:160])
                return 0
        try:
            _drop_covered(db, log)
        except Exception as e:
            log('congress:', str(e)[:160])
        return n
    finally:
        LOCK.release()


def _capitol(db):
    """Capitol Trades' newest pages, and its full history once. Raises when it fails."""
    st = db.setting('congress_sync', {}) or {}
    known = {r['tx_id'] for r in db.q('SELECT tx_id FROM congress_trades')}
    n = 0
    for page in range(1, 60 if st.get('full') else 1):   # the newest reports, until a page brings nothing new
        items, total = _page(page)
        n += 1
        _store(db, items)
        if not items or all(t.get('_txId') in known for t in items) or page >= total:
            break
        time.sleep(0.5)
    if not st.get('full'):                            # the whole history, once (about 360 pages)
        page = st.get('page') or 1
        while True:
            items, total = _page(page)
            n += 1
            _store(db, items)
            st['page'] = page + 1
            db.set_setting('congress_sync', st)
            if not items or page >= total or (TEST_PAGES and page >= TEST_PAGES):
                st['full'] = True
                break
            page += 1
            time.sleep(0.5)
    st['at'] = datetime.now().isoformat(timespec='seconds')
    db.set_setting('congress_sync', st)
    return n


def official(db, log=print, force=False):
    """Trades from the official House and Senate filings not already kept (fin/congress_filings.py), at most every
    OFFICIAL_EVERY seconds unless forced, never under BASIS_TEST. Returns the number of reports read."""
    init(db)
    if os.environ.get('BASIS_TEST'):
        log('congress: official filings are not read in tests')
        return 0
    st = db.setting('congress_official', {}) or {}
    if not force and time.time() - (st.get('ts') or 0) < OFFICIAL_EVERY:
        return 0
    st['ts'] = time.time()
    db.set_setting('congress_official', st)
    today = date.today()
    years = [today.year - 1, today.year] if today.month <= 2 else [today.year]
    have = {congress_filings.filing(r['url']) for r in db.q('SELECT DISTINCT url FROM congress_trades')} - {None}
    known = db.q('SELECT pol_id, name, party, chamber, state FROM congress_trades WHERE tx_id > 0 GROUP BY pol_id')
    log(f"congress: reading the official House and Senate filings for {', '.join(map(str, years))}")
    unseen = _unseen(db)
    _, rep = congress_filings.read(years, have, st.get('scanned') or [], known, log, keep=lambda got: _put(db, unseen(got)))
    h, s = rep['house'], rep['senate']
    who = [f'{k} ({v} reports)' if v > 1 else k for k, v in rep['unmatched'].items()]
    st.update(scanned=rep['skip'], at=datetime.now().isoformat(timespec='seconds'), house=h, senate=s, unmatched=who[:40])
    db.set_setting('congress_official', st)
    parts = [f"House {h['reports']} reports read ({h['trades']} trades), {h['scanned']} scanned skipped, {h['unread']} unreadable",
             f"Senate {s['reports']} reports read ({s['trades']} trades), {s['scanned']} on paper skipped, {s['unread']} unreadable"]
    if unseen.dropped:
        parts.append(f'{unseen.dropped} trades left out as already kept from another filing')
    if who:
        parts.append('not matched to a member: ' + ', '.join(who[:8]) + (f' and {len(who) - 8} more' if len(who) > 8 else ''))
    if rep['errors']:
        parts.append(f"{len(rep['errors'])} failed, the first: {rep['errors'][0]}")
    log('congress: official filings: ' + '; '.join(parts))
    return h['reports'] + s['reports']


def _drop_covered(db, log=print):
    """Rows read from official filings that Capitol Trades now has too: those whose filing it lists, and those it has
    as the same trade (_same) from another filing. Capitol Trades' rows win."""
    if not db.one('SELECT tx_id FROM congress_trades WHERE tx_id < 0 LIMIT 1'):
        return 0
    ct = db.q('SELECT pol_id, ticker, tx_date, tx_type, value, url FROM congress_trades WHERE tx_id > 0')
    files = {congress_filings.filing(r['url']) for r in ct} - {None}
    trades = {_same(r['pol_id'], r['ticker'], r['tx_date'], r['tx_type'], r['value']) for r in ct} - {None}
    gone = [(r['tx_id'],) for r in db.q('SELECT tx_id, pol_id, ticker, tx_date, tx_type, value, url FROM congress_trades WHERE tx_id < 0')
            if congress_filings.filing(r['url']) in files or _same(r['pol_id'], r['ticker'], r['tx_date'], r['tx_type'], r['value']) in trades]
    if gone:
        db.many('DELETE FROM congress_trades WHERE tx_id=?', gone)
        log(f'congress: {len(gone)} trades read from official filings replaced by Capitol Trades')
    return len(gone)


def state(db):
    st = db.setting('congress_sync', {}) or {}
    try:
        n = db.one('SELECT COUNT(*) AS n, MAX(pub_date) AS last, SUM(tx_id < 0) AS official FROM congress_trades')
    except Exception:
        n = None
    return {'trades': (n or {}).get('n') or 0, 'last': (n or {}).get('last'), 'full': bool(st.get('full')), 'at': st.get('at'),
            'official': (n or {}).get('official') or 0}


def followed(db):
    v = db.setting('congress_follow')
    return DEFAULT_FOLLOW if v is None else v


# ---- reading it ---------------------------------------------------------------------------------------------------
def _trade(r):
    out = dict(r)
    out['opt'] = json.loads(r['opt']) if r.get('opt') else None
    out['exact'] = bool(r.get('exact')) and not out['opt'] and bool(r.get('price'))      # an option's size is contracts
    out['dollars'] = r['size'] * r['price'] if out['exact'] and r.get('size') and r.get('price') else r.get('value')
    lo, hi = range_of(r.get('value'))
    out['range'] = [lo, hi]
    return out


def _fill(db, rows):
    """A price for rows read from official filings (they have none): the stock's close that day, or the last one in
    the week before, from the daily closes Basis already keeps (stock_daily); the share count, when the report did
    not give it, estimated from the middle of the range as Capitol Trades does. Nothing is fetched."""
    need = {}
    for r in rows:
        if r['tx_id'] < 0 and r.get('price') is None and r.get('ticker') and r.get('tx_date') and r.get('asset') == 'stock':
            need.setdefault(r['ticker'], []).append(r)
    for sym, rs in need.items():
        try:
            bars = db.tuples('SELECT d, close FROM stock_daily WHERE symbol=? ORDER BY d', (sym,))
        except Exception:
            return rows                                   # no daily closes kept yet
        days = [b[0] for b in bars]
        for r in rs:
            k = bisect.bisect_right(days, r['tx_date']) - 1
            if k >= 0 and bars[k][1] and (date.fromisoformat(r['tx_date']) - date.fromisoformat(days[k])).days <= 7:
                r['price'] = bars[k][1]
                if not r.get('size') and r.get('value'):
                    r['size'] = float(round(r['value'] / r['price']))
    return rows


def for_symbol(db, sym):
    init(db)
    return [_trade(r) for r in _fill(db, db.q('SELECT * FROM congress_trades WHERE ticker=? ORDER BY tx_date DESC, tx_id DESC', (sym,)))]


def for_member(db, pol_id):
    init(db)
    return [_trade(r) for r in _fill(db, db.q('SELECT * FROM congress_trades WHERE pol_id=? ORDER BY tx_date DESC, tx_id DESC', (pol_id,)))]


def members(trades, follow=()):
    """One row per member from a stock's trades: what they bought and sold, at what average price, and when."""
    by = {}
    for t in trades:
        m = by.setdefault(t['pol_id'], {'id': t['pol_id'], 'name': t['name'], 'party': t['party'], 'chamber': t['chamber'],
                                        'state': t['state'], 'followed': t['pol_id'] in follow, 'first': t['tx_date'], 'last': t['tx_date'],
                                        'buy_shares': 0.0, 'buy_dollars': 0.0, 'buy_n': 0, 'sell_shares': 0.0, 'sell_dollars': 0.0,
                                        'sell_n': 0, 'options': [], 'other_n': 0, 'exact': True})
        m['first'], m['last'] = min(m['first'], t['tx_date']), max(m['last'], t['tx_date'])
        if t['opt']:
            m['options'].append({**t['opt'], 'kind': t['kind'], 'tx_date': t['tx_date'], 'range': t['range']})
        elif t['kind'] in ('buy', 'sell') and t.get('size'):
            k = t['kind']
            m[k + '_shares'] += t['size']
            m[k + '_dollars'] += t['dollars'] or 0
            m[k + '_n'] += 1
            m['exact'] = m['exact'] and t['exact']
        else:
            m['other_n'] += 1
    for m in by.values():
        m['avg_buy'] = m['buy_dollars'] / m['buy_shares'] if m['buy_shares'] else None
        m['avg_sell'] = m['sell_dollars'] / m['sell_shares'] if m['sell_shares'] else None
    return sorted(by.values(), key=lambda m: m['last'], reverse=True)


def recent(trades, today, days=180, follow=()):
    """Net buying in the last `days` (by trade date): dollars, and members buying or selling on balance. Members whose
    net is under MIN_NET either way are left out (some family accounts trade a few thousand dollars of everything),
    unless you follow them."""
    since = (date.fromisoformat(today) - timedelta(days=days)).isoformat()
    net = {}
    for t in trades:
        if t['tx_date'] and t['tx_date'] >= since and t['kind'] in ('buy', 'sell') and t['dollars']:
            sign = 1 if t['kind'] == 'buy' else -1
            if t['opt'] and t['opt']['right'] == 'P':
                sign = -sign                              # a put bought is a bet on a fall
            net[t['pol_id']] = net.get(t['pol_id'], 0.0) + sign * t['dollars']
    net = {k: v for k, v in net.items() if abs(v) >= MIN_NET or k in follow}
    return {'since': since, 'net': sum(net.values()), 'buyers': [k for k, v in net.items() if v > 0],
            'sellers': [k for k, v in net.items() if v < 0], 'trades': sum(1 for t in trades if t['tx_date'] and t['tx_date'] >= since)}


def lately(db, today, days=90, follow=()):
    """The stocks members bought most on balance in the last `days`, and the newest trades of members you follow."""
    init(db)
    since = (date.fromisoformat(today) - timedelta(days=days)).isoformat()
    rows = [_trade(r) for r in db.q("SELECT * FROM congress_trades WHERE tx_date>=? AND ticker IS NOT NULL AND kind IN ('buy','sell')", (since,))]
    by = {}
    for t in rows:
        s = by.setdefault(t['ticker'], {'symbol': t['ticker'], 'issuer': t['issuer'], 'per': {}, 'names': {}, 'last': t['tx_date']})
        sign = 1 if t['kind'] == 'buy' else -1
        if t['opt'] and t['opt']['right'] == 'P':
            sign = -sign
        s['per'][t['pol_id']] = s['per'].get(t['pol_id'], 0.0) + sign * (t['dollars'] or 0)
        s['names'][t['pol_id']] = t['name']
        s['last'] = max(s['last'], t['tx_date'])
    out = []
    for s in by.values():
        per = {k: v for k, v in s['per'].items() if abs(v) >= MIN_NET or k in follow}
        buyers = [k for k, v in per.items() if v > 0]
        net = sum(per.values())
        if net > 0 and buyers:
            out.append({'symbol': s['symbol'], 'issuer': s['issuer'], 'net': net, 'last': s['last'], 'buyers': len(buyers),
                        'sellers': sum(1 for v in per.values() if v < 0), 'followed': any(k in follow for k in buyers),
                        'buyer_names': [s['names'][k] for k in sorted(buyers, key=lambda k: -per[k])][:4]})
    top = sorted(out, key=lambda s: (-s['followed'], -s['buyers'], -s['net']))[:15]
    fol = []
    if follow:
        q = ','.join('?' * len(follow))
        fol = [_trade(r) for r in db.q(f'SELECT * FROM congress_trades WHERE pol_id IN ({q}) ORDER BY tx_date DESC, tx_id DESC LIMIT 12', tuple(follow))]
    return {'days': days, 'since': since, 'top': top, 'followed': fol}


def occ(t):
    """The Yahoo symbol of an option trade's contract (BE270617C00100000), for its price now."""
    o = t.get('opt')
    if not o or not t.get('ticker'):
        return None
    return f"{t['ticker'].replace('-', '')}{o['expiry'][2:4]}{o['expiry'][5:7]}{o['expiry'][8:10]}{o['right']}{int(round(o['strike'] * 1000)):08d}"
