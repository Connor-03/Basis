"""Crystal Ball: where Bitcoin is in its four-year cycle, read from its own history.

Every rule is a take: one guess at one of five questions (where the bottom is, when it comes, when the next top comes,
how high it goes, what Bitcoin is worth now). The crowd's answer is the median of the takes, the way Galton's 1906
county-fair crowd guessed an ox's weight within 1% by the median of 787 guesses. Each take is also replayed on the past
cycles with only the data that existed then, so its record sits beside its guess. A new rule is one function with the
@take decorator; the page picks it up with its record.

Rules read the last three cycles (tops 2013, 2017, 2021, 2025). A cycle top is the highest close in the two years after
a halving; its bottom is the lowest close between that top and the next halving.

Moving averages are weekly, the way charts draw them: the 50, 100 and 200-week averages are means of that many weekly
closes (Monday to Sunday, UTC), with the week in progress at today's price. weeks200 lines price up against its
200-week average at every weekly close since May 2014: how many closed lower than today, when, and the deepest (the
week of Nov 20, 2022, 32% under it, after FTX).

Data, all free and keyless:
- CoinMetrics community: daily price, market cap, MVRV (realized price = market cap / MVRV / supply), supply,
  issuance in dollars, hash rate and active addresses, from 2010-07-18.
- Coin days destroyed: ChainExposed's daily series (2010 to Jan 2026, kept once) and bitcoin-data.com's last four
  years (refreshed twice a day, 15 requests a day allowed). Transferred price = sum of (coin days destroyed x price)
  / (days since 2010-07-18 x supply); terminal price = 21 x transferred; balanced = realized - transferred;
  CVDD = the same sum / (days x 6,000,000).
- Difficulty at every retarget from a Bitcoin node (bitcoin-cli), else derived from the hash rate. Block height and
  the next retarget from a mempool API (a local mempool backend or mempool.space).
- Crypto fear and greed from CoinMarketCap (the no-key feed its own site draws from, since mid-2023) and alternative.me
  (since 2018): a reading against each index's history, and daily series for the chart. Neither feeds a forecast.
- Spot price from Coinbase, and its hourly candles (each hour's lowest and highest trade) for the eras' true lows and
  highs. Treasury companies: holdings from CoinGecko, prices from Yahoo.

refresh() fetches into a folder; analyze() reads only that folder. eras() then follows the bottom and top eras: each
era is the model's price and date window, locked the first time price enters it, and its lowest (or highest)
reading from daily closes and the spot quotes seen on each run. It keeps what it saw in the folder, with the day the
bottom era's window was locked ('set'), so the call can be checked against what happened.
"""
import json
import math
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

UA = {'User-Agent': 'Mozilla/5.0'}
GENESIS = date(2009, 1, 3)
FIRST = date(2010, 7, 18)                      # first daily price; also the start of "market age"
HALVINGS = ['2012-11-28', '2016-07-09', '2020-05-11', '2024-04-20']     # add each halving's date (UTC) when it happens
EPOCH = 210000
TOP_WINDOW = 730                               # a cycle's top is the highest close in the two years after its halving
LAST = 3                                       # rules read the last three cycles
CM = ('https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc&frequency=1d&page_size=10000'
      '&metrics=PriceUSD,CapMrktCurUSD,CapMVRVCur,SplyCur,IssTotUSD,HashRate,AdrActCnt')
CM_KEYS = ('PriceUSD', 'CapMrktCurUSD', 'CapMVRVCur', 'SplyCur', 'IssTotUSD', 'HashRate', 'AdrActCnt')
CE_URL = 'https://chainexposed.com/BDD.html'
BG_URL = 'https://bitcoin-data.com/v1/cdd'
SPOT_URL = 'https://api.coinbase.com/v2/prices/BTC-USD/spot'
CANDLES_URL = 'https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=3600&start={}&end={}'
CANDLE_DAYS = 400                    # hourly candles kept: each hour's lowest and highest trade on Coinbase
# crypto fear and greed, 0 (extreme fear) to 100 (extreme greed): CoinMarketCap's (the no-key feed its own site draws
# from, since mid-2023) and alternative.me's (since 2018)
FNG_CMC_URL = 'https://api.coinmarketcap.com/data-api/v3/fear-greed/chart?start={}&end={}'
FNG_ALT_URL = 'https://api.alternative.me/fng/?limit=0&format=json'
FNG = {'cmc': 'CoinMarketCap', 'alt': 'alternative.me'}
GECKO_URL = 'https://api.coingecko.com/api/v3/companies/public_treasury/bitcoin'
AGES = {'cm': 6 * 3600, 'bg': 12 * 3600, 'ce': 30 * 86400, 'chain': 900, 'diff': 6 * 3600, 'gecko': 86400,
        'tquotes': 3600, 'tweeks': 86400}
TREASURY_MAX = 14
TREASURY_POOL = 30                             # the largest holders looked at
TREASURY_MNAV = (0.3, 3.0)                     # kept when their Bitcoin is at least a third of the market cap (under 0.3
                                               # the listing does not match the holdings yet, as with a SPAC before its merger)
# Blockchaincenter's Bitcoin Rainbow Chart: line k = 10^(a ln(days since 2012-01-01 + c) - 19.463); each line is the
# middle of a band, the band edges are the geometric means of neighbouring lines. Top band first.
RAINBOW = [(2.9, 1400), (2.886, 1375), (2.872, 1350), (2.859, 1320), (2.8445, 1293), (2.8295, 1275), (2.815, 1250),
           (2.801, 1225), (2.788, 1200), (2.775, 1175)]
RAINBOW_NAMES = ['Maximum Bubble Territory', 'Sell. Seriously, SELL!', 'FOMO intensifies', 'Is this a bubble?', 'HODL!',
                 'Still cheap', 'Accumulate', 'BUY!', 'Basically a Fire Sale', 'Bitcoin is dead']
RAINBOW_ZERO = date(2012, 1, 1)
QUESTIONS = {
    'bottom_price': {'label': 'Where the bottom is', 'kind': 'usd'},
    'bottom_date': {'label': 'When the bottom comes', 'kind': 'date'},
    'top_date': {'label': 'When the next top comes', 'kind': 'date'},
    'top_price': {'label': 'How high the next top goes', 'kind': 'usd'},
    'fair': {'label': 'What Bitcoin is worth now', 'kind': 'usd'},
}
FAMILIES = {'cycle': 'Cycle timing', 'price': 'Price history', 'onchain': 'On-chain', 'mining': 'Mining',
            'network': 'Network', 'calendar': 'Calendar coincidence', 'model': 'Published model'}


# ---- fetching --------------------------------------------------------------------------------------------------------
def _http(url, timeout=40, raw=False):
    r = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout)
    b = r.read()
    return b.decode('utf-8', 'replace') if raw else json.loads(b)


def _path(folder, name):
    return os.path.join(folder, name + '.json')


def _load(folder, name, default=None):
    try:
        with open(_path(folder, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(folder, name, obj):
    tmp = _path(folder, name) + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(obj, f, separators=(',', ':'))
    os.replace(tmp, _path(folder, name))


def _due(meta, key, force=False):
    return force or time.time() - (meta.get(key) or 0) >= AGES[key]


def _fetch_cm(folder, log):
    have = _load(folder, 'cm', {}) or {}
    start = (date.fromisoformat(max(have)) - timedelta(days=10)).isoformat() if have else '2010-07-01'
    url = CM + '&start_time=' + start
    while url:
        d = _http(url, timeout=90)
        for r in d.get('data') or []:
            vals = [float(r[k]) if r.get(k) not in (None, '') else None for k in CM_KEYS]
            if vals[0]:
                have[r['time'][:10]] = vals
        url = d.get('next_page_url')
    _save(folder, 'cm', have)
    log(f'crystal: CoinMetrics {len(have)} days to {max(have)}')


def _fetch_ce(folder, log):
    """ChainExposed's coin days destroyed (their 'BDD Supply Adjusted' line, which reproduces the terminal price that
    Into The Cryptoverse shows). Kept once; refetched monthly in case it starts updating again."""
    h = _http(CE_URL, timeout=90, raw=True)
    names = re.findall(r"name:\s*['\"]([^'\"]*)", h)
    xs = re.findall(r'x:\s*(\[[^\]]*\])', h)
    ys = re.findall(r'y:\s*(\[[^\]]*\])', h)
    i = names.index('BDD Supply Adjusted')
    x = json.loads(xs[i])
    y = json.loads(ys[i].replace('NaN', 'null'))
    out = {d: float(v) for d, v in zip(x, y) if v not in (None, 'NaN')}
    if len(out) > 4000:
        _save(folder, 'cdd_ce', out)
        log(f'crystal: ChainExposed {len(out)} days to {max(out)}')


def _fetch_bg(folder, log):
    have = _load(folder, 'cdd_bg', {}) or {}
    for r in _http(BG_URL):
        if r.get('cdd') is not None:
            have[r['d']] = float(r['cdd'])
    _save(folder, 'cdd_bg', have)
    log(f'crystal: bitcoin-data.com {len(have)} days to {max(have)}')


def _cli(cmd, *args):
    return subprocess.run(list(cmd) + ['-rpcclienttimeout=20'] + [str(a) for a in args], capture_output=True,
                          text=True, timeout=40, check=True).stdout.strip()


def _fetch_diff(folder, log, node):
    """Difficulty at every retarget (every 2016 blocks) from the node: [[height, unix time, difficulty]]."""
    have = _load(folder, 'diff', []) or []
    done = {r[0] for r in have}
    tip = int(_cli(node, 'getblockcount'))
    for h in range(0, tip + 1, 2016):
        if h in done:
            continue
        hdr = json.loads(_cli(node, 'getblockheader', _cli(node, 'getblockhash', h)))
        have.append([h, hdr['time'], hdr['difficulty']])
    have.sort()
    _save(folder, 'diff', have)
    log(f'crystal: difficulty at {len(have)} retargets')


def _fetch_chain(folder, log, mempool, node):
    out = {'at': time.time()}
    if node:
        out['height'] = int(_cli(node, 'getblockcount'))
    try:
        adj = _http(mempool.rstrip('/') + '/api/v1/difficulty-adjustment', timeout=20)
        out.update(change=adj.get('difficultyChange'), retarget_at=(adj.get('estimatedRetargetDate') or 0) / 1000,
                   retarget_height=adj.get('nextRetargetHeight'), remaining=adj.get('remainingBlocks'),
                   avg_block=(adj.get('timeAvg') or 0) / 1000, previous_change=adj.get('previousRetarget'))
        out.setdefault('height', (adj.get('nextRetargetHeight') or 0) - (adj.get('remainingBlocks') or 0))
    except Exception as e:
        log('crystal: mempool', e)
    if out.get('height'):
        _save(folder, 'chain', out)


def _fetch_spot(folder):
    d = _http(SPOT_URL, timeout=15)
    _save(folder, 'spot', {'price': float(d['data']['amount']), 'at': time.time()})


def _fetch_fng(folder):
    """Both crypto fear and greed indexes, every day of their history (one request each), and each one's latest
    reading with its time."""
    out = _load(folder, 'fng', {}) or {}
    start = int(datetime(2023, 1, 1, tzinfo=timezone.utc).timestamp())
    try:
        rows = ((_http(FNG_CMC_URL.format(start, int(time.time())), timeout=20).get('data') or {}).get('dataList')) or []
        rows = [(int(r['timestamp']), float(r['score'])) for r in rows if r.get('score') is not None]
        if rows:
            out['cmc'] = {datetime.fromtimestamp(t, timezone.utc).date().isoformat(): v for t, v in sorted(rows)}
            out['cmc_now'] = list(max(rows))
    except Exception:
        pass
    try:
        rows = [(int(r['timestamp']), float(r['value'])) for r in _http(FNG_ALT_URL, timeout=20).get('data') or []]
        if rows:
            out['alt'] = {datetime.fromtimestamp(t, timezone.utc).date().isoformat(): v for t, v in sorted(rows)}
            out['alt_now'] = list(max(rows))
    except Exception:
        pass
    _save(folder, 'fng', out)


def _sentiment(folder):
    """Each index now, against every day of its own history: the lowest and highest readings, and how many days were
    lower."""
    f = _load(folder, 'fng', {}) or {}
    out = {}
    for key, name in FNG.items():
        hist, now = f.get(key) or {}, f.get(key + '_now')
        if not hist or not now:
            continue
        vals = sorted(hist.values())
        lo = min(hist.items(), key=lambda kv: (kv[1], kv[0]))
        hi = max(hist.items(), key=lambda kv: (kv[1], kv[0]))
        out[key] = {'name': name, 'now': now[1], 'at': datetime.fromtimestamp(now[0], timezone.utc).isoformat()[:19],
                    'since': min(hist), 'days': len(vals), 'lower': sum(1 for v in vals if v < now[1]),
                    'low': {'date': lo[0], 'v': lo[1]}, 'high': {'date': hi[0], 'v': hi[1]},
                    'record': now[1] <= vals[0]}
    return out


def _fetch_candles(folder):
    """Coinbase's hourly candles, each hour's lowest and highest trade: the eras' true lows and highs, so a dip between
    two runs is never missed. 300 hours a request (Coinbase's most), from the last hour kept (read again, since it was
    still forming); the first run fills CANDLE_DAYS."""
    kept = _load(folder, 'candles', {}) or {}
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(days=CANDLE_DAYS)
    if kept:
        start = max(start, datetime.strptime(max(kept), '%Y-%m-%dT%H').replace(tzinfo=timezone.utc) - timedelta(hours=1))
    while start <= now:
        end = min(start + timedelta(hours=299), now)
        for row in _http(CANDLES_URL.format(start.strftime('%Y-%m-%dT%H:%M:%SZ'), end.strftime('%Y-%m-%dT%H:%M:%SZ')), timeout=20):
            if row[0] <= now.timestamp():          # Coinbase pads a range that runs past now with flat future candles
                kept[datetime.fromtimestamp(row[0], timezone.utc).strftime('%Y-%m-%dT%H')] = [float(row[1]), float(row[2])]
        start = end + timedelta(hours=1)
    cut, top = (now - timedelta(days=CANDLE_DAYS)).strftime('%Y-%m-%dT%H'), now.strftime('%Y-%m-%dT%H')
    _save(folder, 'candles', {k: v for k, v in sorted(kept.items()) if cut <= k <= top})


def _yahoo_symbol(s):
    s = (s or '').strip()
    return s[:-3] if s.endswith('.US') else s


def _fetch_treasury(folder, log, yahoo, meta, force):
    tr = _load(folder, 'treasury', {}) or {}
    if _due(meta, 'gecko', force) or not tr.get('companies'):
        g = _http(GECKO_URL)
        tr['companies'] = [{'name': c.get('name'), 'symbol': _yahoo_symbol(c.get('symbol')),
                            'btc': c.get('total_holdings'), 'country': c.get('country')}
                           for c in g.get('companies') or [] if c.get('total_holdings') and c.get('symbol')]
        tr['gecko_at'] = time.time()
        meta['gecko'] = time.time()
    cos = sorted(tr['companies'], key=lambda c: -(c['btc'] or 0))[:TREASURY_POOL]
    if _due(meta, 'tquotes', force) or not tr.get('quotes'):
        syms = [c['symbol'] for c in cos]
        q = yahoo.quotes(syms)
        curs = {v.get('currency') for v in q.values() if v.get('currency') and v.get('currency') not in ('USD',)}
        fx = yahoo.quotes([x + '=X' for x in {c.upper() for c in curs}]) if curs else {}
        tr['quotes'] = {s: {k: v.get(k) for k in ('regularMarketPrice', 'marketCap', 'currency', 'shortName', 'longName')}
                        for s, v in q.items() if v.get('regularMarketPrice')}
        tr['fx'] = {k[:-2]: v.get('regularMarketPrice') for k, v in fx.items() if v.get('regularMarketPrice')}
        meta['tquotes'] = time.time()
    if _due(meta, 'tweeks', force) or not tr.get('weeks'):
        weeks = {}
        start = (date.today() - timedelta(days=400)).isoformat()
        for s in ['BTC-USD'] + [c['symbol'] for c in cos if c['symbol'] in (tr.get('quotes') or {})]:
            try:
                bars = yahoo.history(s, start)['bars']
            except Exception as e:
                log(f'crystal: weekly {s}', e)
                continue
            fri = {}
            for d, c, a in bars:                       # the last close of each ISO week
                y, w, _ = date.fromisoformat(d).isocalendar()
                fri[f'{y}-{w:02d}'] = c
            weeks[s] = fri
        tr['weeks'] = weeks
        meta['tweeks'] = time.time()
    _save(folder, 'treasury', tr)


def refresh(folder, log=print, yahoo=None, node=None, mempool='https://mempool.space', force=False):
    """Fetch whatever is due. node: the bitcoin-cli command as a list (optional). yahoo: fin.market.Yahoo (optional,
    for the treasury companies). Each source fails on its own; the analysis uses what is on disk."""
    os.makedirs(folder, exist_ok=True)
    meta = _load(folder, 'meta', {}) or {}
    steps = [('cm', lambda: _fetch_cm(folder, log)), ('bg', lambda: _fetch_bg(folder, log)),
             ('ce', lambda: _fetch_ce(folder, log)), ('chain', lambda: _fetch_chain(folder, log, mempool, node))]
    if node:
        steps.append(('diff', lambda: _fetch_diff(folder, log, node)))
    for key, fn in steps:
        missing = key in ('cm', 'ce', 'bg') and not os.path.exists(_path(folder, {'cm': 'cm', 'ce': 'cdd_ce', 'bg': 'cdd_bg'}[key]))
        if not (missing or _due(meta, key, force)):
            continue
        try:
            fn()
            meta[key] = time.time()
        except Exception as e:
            log(f'crystal: {key}', e)
            meta[key] = time.time() - AGES[key] + min(AGES[key], 1800)    # try again in half an hour
    try:
        _fetch_spot(folder)
    except Exception as e:
        log('crystal: spot', e)
    try:
        _fetch_candles(folder)
    except Exception as e:
        log('crystal: candles', e)
    try:
        _fetch_fng(folder)
    except Exception as e:
        log('crystal: fear and greed', e)
    if yahoo:
        try:
            _fetch_treasury(folder, log, yahoo, meta, force)
        except Exception as e:
            log('crystal: treasury', e)
    _save(folder, 'meta', meta)


# ---- small math ------------------------------------------------------------------------------------------------------
def _median(v):
    v = sorted(x for x in v if x is not None)
    if not v:
        return None
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def _quantile(v, q):
    v = sorted(x for x in v if x is not None)
    if not v:
        return None
    pos = (len(v) - 1) * q
    lo = int(pos)
    return v[lo] + (v[min(lo + 1, len(v) - 1)] - v[lo]) * (pos - lo)


def _fit(xs, ys):
    """Least squares y = a + b x: (a, b, r2), or None."""
    pts = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pts)
    if n < 2:
        return None
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    syy = sum((p[1] - my) ** 2 for p in pts)
    if sxx <= 0:
        return None
    b = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx
    return my - b * mx, b, (b * b * sxx / syy if syy > 0 else 1.0)


def _trend_next(v):
    """The next value of a short series on its straight-line trend."""
    f = _fit(list(range(len(v))), v)
    return f[0] + f[1] * len(v) if f else None


def _sig(x, n=5):
    return None if x is None else float(f'{x:.{n}g}')


def _ord(d):
    return d.toordinal() if isinstance(d, date) else date.fromisoformat(d).toordinal()


def _iso(o):
    return date.fromordinal(int(round(o))).isoformat()


def elections(year0, year1, midterm=False):
    """US federal election days: the Tuesday after the first Monday of November, presidential years or midterms."""
    out = []
    for y in range(year0, year1 + 1):
        if (y % 4 == 0) != (not midterm) or y % 2:
            continue
        d = date(y, 11, 1)
        d += timedelta(days=(0 - d.weekday()) % 7)        # first Monday
        out.append(d + timedelta(days=1))
    return out


def rainbow_lines(d):
    n = (d - RAINBOW_ZERO).days if isinstance(d, date) else d
    return [10 ** (a * math.log(n + c) - 19.463) for a, c in RAINBOW]


def rainbow_band(d, price):
    L = rainbow_lines(d)
    for k in range(len(L) - 1):
        if price > math.sqrt(L[k] * L[k + 1]):
            return k
    return len(L) - 1


# ---- the series ------------------------------------------------------------------------------------------------------
class Series:
    """Every daily series from 2010-07-18 to today. Index i is a day; everything at i uses only days up to i."""

    def __init__(self, folder):
        cm = _load(folder, 'cm', {}) or {}
        if not cm:
            raise RuntimeError('no price history yet')
        ce = _load(folder, 'cdd_ce', {}) or {}
        bg = _load(folder, 'cdd_bg', {}) or {}
        spot = _load(folder, 'spot', {}) or {}
        days = sorted(d for d in cm if d >= FIRST.isoformat())
        first, last = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
        today = datetime.now(timezone.utc).date()
        self.spot = spot.get('price') if spot and time.time() - (spot.get('at') or 0) < 6 * 3600 else None
        self.spot_at = spot.get('at')
        n = (max(last, today if self.spot else last) - first).days + 1
        self.n, self.first = n, first
        self.dates = [(first + timedelta(days=i)).isoformat() for i in range(n)]
        cols = {k: [None] * n for k in CM_KEYS}
        for i, d in enumerate(self.dates):
            v = cm.get(d)
            for j, k in enumerate(CM_KEYS):
                cols[k][i] = v[j] if v else None
        for k in CM_KEYS:                                       # carry the last known value over a missing day
            a = cols[k]
            for i in range(1, n):
                if a[i] is None:
                    a[i] = a[i - 1]
        self.cm_last = days[-1]
        p = cols['PriceUSD']
        if self.spot:
            p[n - 1] = self.spot
        self.p, self.supply, self.mvrv_cm = p, cols['SplyCur'], cols['CapMVRVCur']
        self.mcap = [pi * s if pi and s else None for pi, s in zip(p, self.supply)]
        self.realized = [mc / mv / s if mc and mv and s else None
                         for mc, mv, s in zip(cols['CapMrktCurUSD'], cols['CapMVRVCur'], self.supply)]
        self.mvrv = [pi / r if pi and r else None for pi, r in zip(p, self.realized)]
        self.iss, self.hash, self.adr = cols['IssTotUSD'], cols['HashRate'], cols['AdrActCnt']
        # coin days destroyed: bitcoin-data.com where it has the day, ChainExposed before
        self.cdd = [bg.get(d, ce.get(d)) for d in self.dates]
        self.cdd_to = max([d for d in self.dates if d in bg or d in ce] or [None])
        cum, tr, cv = 0.0, [None] * n, [None] * n
        for i in range(n):
            if self.cdd[i] is not None and p[i] and self.dates[i] <= (self.cdd_to or ''):
                cum += self.cdd[i] * p[i]
            if self.supply[i] and self.dates[i] <= (self.cdd_to or ''):
                tr[i] = cum / ((i + 1) * self.supply[i])
                cv[i] = cum / ((i + 1) * 6e6)
        for i in range(1, n):                                    # hold the last value past the data's end
            if tr[i] is None:
                tr[i], cv[i] = tr[i - 1], cv[i - 1]
        self.transferred, self.cvdd = tr, cv
        self.terminal = [21 * t if t else None for t in tr]
        self.balanced = [r - t if r and t else None for r, t in zip(self.realized, tr)]
        self.w50, self.w100, self.w200 = (self._wma(p, w) for w in (50, 100, 200))
        self.d200 = self._ma(p, 200)
        self.d111 = self._ma(p, 111)
        self.d350 = self._ma(p, 350)
        self.mayer = [pi / m if pi and m else None for pi, m in zip(p, self.d200)]
        iss365 = self._ma(self.iss, 365)
        self.puell = [x / m if x and m else None for x, m in zip(self.iss, iss365)]
        self.iss365 = iss365
        cum, th = 0.0, [None] * n
        for i in range(n):
            cum += self.iss[i] or 0
            th[i] = cum / self.supply[i] if self.supply[i] else None
        self.thermo = th                                         # issuance-only thermocap, per coin
        s1 = s2 = 0.0
        z = [None] * n
        for i in range(n):
            mc = self.mcap[i]
            if mc:
                s1 += mc
                s2 += mc * mc
            sd = math.sqrt(max(s2 / (i + 1) - (s1 / (i + 1)) ** 2, 0)) if i > 60 else 0
            z[i] = (mc - self.realized[i] * self.supply[i]) / sd if sd and mc and self.realized[i] else None
        self.z = z
        self.h30 = self._ma(self.hash, 30)
        self.h60 = self._ma(self.hash, 60)
        self.adr30 = self._ma(self.adr, 30)
        self.days = [(first - GENESIS).days + i for i in range(n)]
        self.idx = {d: i for i, d in enumerate(self.dates)}
        self.sf = [None] * n                                     # stock to flow: supply / last year's new coins
        for i in range(365, n):
            if self.supply[i] and self.supply[i - 365] and self.supply[i] > self.supply[i - 365]:
                self.sf[i] = self.supply[i] / (self.supply[i] - self.supply[i - 365])
        self.diff = self._difficulty(_load(folder, 'diff', []) or [])
        # prefix sums for the power law fit as of any day: x = log10(days since genesis), y = log10(price)
        self._pl = self._prefix([math.log10(d) for d in self.days], [math.log10(x) if x else None for x in p])
        self._hl = self._prefix([math.log10(h) if h else None for h in self.h30], [math.log10(x) if x else None for x in p])
        self._dl = self._prefix([math.log10(x) if x else None for x in self.diff], [math.log10(x) if x else None for x in p])
        self._ml = self._prefix([math.log10(a * a) if a else None for a in self.adr30],
                                [math.log10(m) if m else None for m in self.mcap])
        self.halvings = [self.idx[h] for h in HALVINGS if h in self.idx]

    def _wma(self, p, k):
        """The k-week average each day, the way charts draw it: the mean of the last k weekly closes (weeks run Monday to
        Sunday, UTC), the week in progress closing at that day's price."""
        out, closes, pre = [None] * self.n, [], [0.0]           # pre: running sum of completed weekly closes
        for i in range(self.n):
            x = p[i]
            if x is not None and len(closes) + 1 >= k:
                out[i] = (pre[-1] - pre[len(closes) + 1 - k] + x) / k
            if date.fromisoformat(self.dates[i]).weekday() == 6 and x is not None:     # Sunday closes the week
                closes.append(x)
                pre.append(pre[-1] + x)
        return out

    @staticmethod
    def _ma(a, k):
        out, s, c = [None] * len(a), 0.0, 0
        q = []
        for i, x in enumerate(a):
            q.append(x)
            if x is not None:
                s += x
                c += 1
            if len(q) > k:
                old = q.pop(0)
                if old is not None:
                    s -= old
                    c -= 1
            if len(q) == k and c >= k * 0.9:
                out[i] = s / c
        return out

    def _difficulty(self, rows):
        """Daily difficulty: from the node's retargets when there are any, else from the 14-day hash rate
        (difficulty = hash rate x 600 / 2^32)."""
        n = self.n
        if len(rows) > 100:
            out, j = [None] * n, 0
            times = [(datetime.fromtimestamp(t, timezone.utc).date().isoformat(), d) for _, t, d in rows]
            cur = None
            for i, d in enumerate(self.dates):
                while j < len(times) and times[j][0] <= d:
                    cur = times[j][1]
                    j += 1
                out[i] = cur
            self.diff_source = 'node'
            return out
        h14 = self._ma(self.hash, 14)
        self.diff_source = 'hash rate'
        return [h * 1e12 * 600 / 2 ** 32 if h else None for h in h14]

    @staticmethod
    def _prefix(xs, ys):
        acc, out = [0.0] * 5, []
        for x, y in zip(xs, ys):
            if x is not None and y is not None:
                acc = [acc[0] + 1, acc[1] + x, acc[2] + y, acc[3] + x * x, acc[4] + x * y]
            out.append(tuple(acc))
        return out

    @staticmethod
    def _fit_prefix(pre, i, start=0):
        a = pre[i]
        b = pre[start - 1] if start > 0 else (0.0,) * 5
        n, sx, sy, sxx, sxy = (a[k] - b[k] for k in range(5))
        if n < 30:
            return None
        den = n * sxx - sx * sx
        if den <= 0:
            return None
        slope = (n * sxy - sx * sy) / den
        return (sy - slope * sx) / n, slope

    def power(self, i):
        """The power law fitted on every close up to day i: (a, b) with log10 price = a + b log10(days since genesis)."""
        return self._fit_prefix(self._pl, i)

    def power_at(self, fit, d):
        days = (date.fromordinal(d) - GENESIS).days if isinstance(d, int) else (d - GENESIS).days
        return 10 ** (fit[0] + fit[1] * math.log10(days))

    def hash_fit(self, i):
        return self._fit_prefix(self._hl, i)

    def diff_fit(self, i):
        return self._fit_prefix(self._dl, i)

    def metcalfe_fit(self, i):
        return self._fit_prefix(self._ml, i)

    def ordinal(self, i):
        return (self.first + timedelta(days=i)).toordinal()

    def at_ordinal(self, o):
        return o - self.first.toordinal()


# ---- the cycles ------------------------------------------------------------------------------------------------------
class Cycles:
    """Tops, bottoms and when each became known."""

    def __init__(self, s):
        self.s = s
        n, p = s.n, s.p
        self.tops, self.bottoms, self.top_known, self.bottom_known = [], [], [], []
        hal = s.halvings
        for k, h in enumerate(hal):
            end = min(n, h + TOP_WINDOW + 1)
            t = max(range(h, end), key=lambda i: p[i])
            # a top is known once its two-year window is over or once the price has fallen 50% from it
            fell = next((i for i in range(t, n) if p[i] <= p[t] * 0.5), None)
            known = min([x for x in (h + TOP_WINDOW if h + TOP_WINDOW < n else None, fell) if x is not None], default=None)
            if known is None:
                break
            nxt = hal[k + 1] if k + 1 < len(hal) else n
            b = min(range(t, min(nxt, n)), key=lambda i: p[i])
            # a bottom is known once the price has doubled from it or the next halving has come
            dbl = next((i for i in range(b, n) if p[i] >= p[b] * 2), None)
            bk = min([x for x in (dbl, nxt if nxt < n else None) if x is not None], default=None)
            self.tops.append(t)
            self.top_known.append(known)
            self.bottoms.append(b)
            self.bottom_known.append(bk)

    def complete(self, k):
        """Cycles whose top and bottom were both known by day k."""
        return [j for j in range(len(self.tops)) if self.bottom_known[j] is not None and self.bottom_known[j] <= k]


def next_halving(s, chain, k):
    """(ordinal date, estimated) of the first halving after day k."""
    for h in s.halvings:
        if h > k:
            return s.ordinal(h), False
    height = (chain or {}).get('height')
    last = s.halvings[-1]
    if height:
        nxt = (height // EPOCH + 1) * EPOCH
        per = ((chain.get('at') or time.time()) - datetime.fromisoformat(HALVINGS[-1]).replace(tzinfo=timezone.utc).timestamp()) / max(1, height - EPOCH * len(HALVINGS))
        t = (chain.get('at') or time.time()) + (nxt - height) * per
        return datetime.fromtimestamp(t, timezone.utc).date().toordinal(), True
    return s.ordinal(last) + 1461, True


# ---- the takes -------------------------------------------------------------------------------------------------------
TAKES = []


def take(q, key, family, name, how, when=None):
    """Register a rule. fn(c) returns {'v': value, 'why': short text} or None when it has nothing to say yet.
    Dates are ordinals. when(cyc, j) can give the day to replay it on for past cycle j (defaults by question)."""
    def deco(fn):
        TAKES.append({'q': q, 'key': key, 'family': family, 'name': name, 'how': how, 'fn': fn, 'when': when})
        return fn
    return deco


class Ctx:
    """What a take can see on day k: the series up to k, the cycles known by k, the crowd's dates."""

    def __init__(self, s, cyc, chain, k):
        self.s, self.cyc, self.k = s, cyc, k
        self.past = cyc.complete(k)[-LAST:]
        known = [j for j in range(len(cyc.tops)) if cyc.top_known[j] <= k]
        self.top = cyc.tops[known[-1]] if known else None
        self.prev_top = cyc.tops[known[-2]] if len(known) > 1 else None
        self.cycle = known[-1] if known else None
        if self.top is not None and self.cycle not in cyc.complete(k):
            self.low = min(range(self.top, k + 1), key=lambda i: s.p[i])
            self.bottom_set = False
        elif self.top is not None:
            self.low = cyc.bottoms[self.cycle]
            self.bottom_set = True
        else:
            self.low, self.bottom_set = None, False
        self.halving, self.halving_est = next_halving(s, chain, k)
        self.guess = {}

    def at_past(self, series, which):
        """The series' value at each past cycle's top or bottom."""
        idx = [self.cyc.tops[j] if which == 'top' else self.cyc.bottoms[j] for j in self.past]
        return [series[i] for i in idx]

    def ratio_at(self, series, which):
        """Price / series at the past cycles' tops or bottoms."""
        idx = [self.cyc.tops[j] if which == 'top' else self.cyc.bottoms[j] for j in self.past]
        return [self.s.p[i] / series[i] for i in idx if series[i]]

    def days(self, a_list, b_list):
        return [b - a for a, b in zip(a_list, b_list)]

    def gaps(self, what):
        """Day counts between cycle events over the past cycles (and from the last known top for top to top)."""
        c, s = self.cyc, self.s
        js = self.past
        if what == 'top_bottom':
            return [c.bottoms[j] - c.tops[j] for j in js]
        if what == 'bottom_top':
            return [c.tops[j + 1] - c.bottoms[j] for j in js if j + 1 < len(c.tops) and c.top_known[j + 1] <= self.k]
        if what == 'top_top':
            known = [j for j in range(len(c.tops)) if c.top_known[j] <= self.k]
            return [c.tops[b] - c.tops[a] for a, b in zip(known, known[1:])][-LAST:]
        if what == 'bottom_halving':
            return [s.halvings[j + 1] - c.bottoms[j] for j in js if j + 1 < len(s.halvings)]
        if what == 'halving_top':
            known = [j for j in range(len(c.tops)) if c.top_known[j] <= self.k]
            return [c.tops[j] - s.halvings[j] for j in known][-LAST:]
        return []


# -- when the bottom comes
@take('bottom_date', 'top_bottom', 'cycle', 'Top to bottom', 'The last top plus the median days from top to bottom.')
def _t_top_bottom(c):
    g = c.gaps('top_bottom')
    if c.top is None or len(g) < 1:
        return None
    return {'v': c.s.ordinal(c.top) + _median(g), 'why': f'{_median(g):.0f} days after the top (past: {", ".join(str(x) for x in g)})'}


@take('bottom_date', 'bottom_halving', 'cycle', 'Bottom before the halving',
      'The next halving minus the median days from a bottom to the halving after it.')
def _t_bottom_halving(c):
    g = c.gaps('bottom_halving')
    if not g:
        return None
    return {'v': c.halving - _median(g), 'why': f'{_median(g):.0f} days before the halving (past: {", ".join(str(x) for x in g)})'}


@take('bottom_date', 'midterm', 'calendar', 'Midterm election',
      'Bottoms came 1 to 71 days after a US midterm election: the median gap after the next midterm.')
def _t_midterm(c):
    mids = elections(2010, 2034, midterm=True)
    gaps = []
    for j in c.past:
        b = date.fromisoformat(c.s.dates[c.cyc.bottoms[j]])
        m = max((x for x in mids if x <= b), default=None)
        if m:
            gaps.append((b - m).days)
    if not gaps or c.top is None:
        return None
    t = date.fromisoformat(c.s.dates[c.top])
    m = min((x for x in mids if x > t), default=None)
    if not m:
        return None
    return {'v': m.toordinal() + _median(gaps), 'why': f'{_median(gaps):.0f} days after the {m.year} midterm (past: {", ".join(str(x) for x in gaps)})'}


# -- when the next top comes
@take('top_date', 'top_top', 'cycle', 'Top to top', 'The last top plus the median days between tops (about 1,425).')
def _t_top_top(c):
    g = c.gaps('top_top')
    if c.top is None or not g:
        return None
    return {'v': c.s.ordinal(c.top) + _median(g), 'why': f'{_median(g):.0f} days after the last top (past: {", ".join(f"{x:,}" for x in g)})'}


@take('top_date', 'bottom_top', 'cycle', 'Bottom to top',
      "The bottom (the crowd's date until one is set) plus the median days from bottom to top.")
def _t_bottom_top(c):
    g = c.gaps('bottom_top')
    if not g:
        return None
    if c.bottom_set:
        b, note = c.s.ordinal(c.low), 'the bottom'
    elif c.guess.get('bottom_date'):
        b, note = c.guess['bottom_date'], "the crowd's bottom"
    else:
        return None
    return {'v': b + _median(g), 'why': f'{_median(g):,.0f} days after {note} (past: {", ".join(f"{x:,}" for x in g)})'}


@take('top_date', 'halving_top', 'cycle', 'Halving to top', 'The next halving plus the median days from a halving to its top.')
def _t_halving_top(c):
    g = c.gaps('halving_top')
    if not g:
        return None
    return {'v': c.halving + _median(g), 'why': f'{_median(g):.0f} days after the halving (past: {", ".join(str(x) for x in g)})'}


@take('top_date', 'election', 'calendar', 'Year after a presidential election',
      'Every top came in the year after a US presidential election (2013, 2017, 2021, 2025): the median day of that year.')
def _t_election(c):
    pres = elections(2008, 2036)
    doy = []
    known = [j for j in range(len(c.cyc.tops)) if c.cyc.top_known[j] <= c.k][-LAST:]
    for j in known:
        t = date.fromisoformat(c.s.dates[c.cyc.tops[j]])
        if any(e.year == t.year - 1 for e in pres):
            doy.append((t - date(t.year, 1, 1)).days)
    if not doy or c.top is None:
        return None
    y = date.fromisoformat(c.s.dates[c.top]).year
    nxt = min(e.year + 1 for e in pres if e.year + 1 > y)
    return {'v': date(nxt, 1, 1).toordinal() + _median(doy), 'why': f'day {_median(doy):.0f} of {nxt}'}


def _first_new_high(s, cyc, j_top, k):
    """The first close above the previous top after that top's bottom, by day k (or None)."""
    if j_top < 1:
        return None
    prev, start = cyc.tops[j_top - 1], cyc.bottoms[j_top - 1]
    return next((i for i in range(start, min(k, s.n - 1) + 1) if s.p[i] > s.p[prev]), None)


@take('top_date', 'new_high', 'cycle', 'A year after the first new high',
      'Once Bitcoin closes above the last top, past tops followed in a median of about 300 days.',
      when=lambda cyc, s, j: _first_new_high(s, cyc, j, s.n - 1))
def _t_new_high(c):
    cyc, s = c.cyc, c.s
    leads = []
    for j in c.past:
        if j + 1 < len(cyc.tops) and cyc.top_known[j + 1] <= c.k:
            f = _first_new_high(s, cyc, j + 1, c.k)
            if f is not None:
                leads.append(cyc.tops[j + 1] - f)
    if not leads or c.low is None:
        return None
    first = next((i for i in range(c.low, c.k + 1) if s.p[i] > s.p[c.top]), None)
    if first is None:
        return None
    return {'v': s.ordinal(first) + _median(leads), 'why': f'{_median(leads):.0f} days after the first close above the last top, on {s.dates[first]}'}


# -- where the bottom is
def _carry(v, log=True):
    """A reading's next value from its past cycles: when it moved the same way at every cycle, the last reading plus
    half its last step (in log terms for multiples), otherwise its median. Returns (value, 'drift' | 'median')."""
    v = [x for x in v if x is not None]
    if not v:
        return None, None
    if len(v) >= 2:
        steps = [b - a for a, b in zip(v, v[1:])]
        if all(x > 0 for x in steps) or all(x < 0 for x in steps):
            if log and v[-1] > 0 and v[-2] > 0:
                return math.exp(math.log(v[-1]) * 1.5 - math.log(v[-2]) * 0.5), 'drift'
            return v[-1] + 0.5 * steps[-1], 'drift'
    return _median(v), 'median'


def _said(v, mode, fmt='{:.2f}'):
    return (fmt.format(v) + (' (on its drift)' if mode == 'drift' else ' (median)')) if v is not None else ''


def _ratio_take(c, series, name):
    r, mode = _carry(c.ratio_at(series, 'bottom'))
    if r is None or not series[c.k]:
        return None
    return {'v': series[c.k] * r, 'why': f'{_said(r, mode)} x {name} ${series[c.k]:,.0f}'}


@take('bottom_price', 'realized', 'onchain', 'Realized price',
      'Every bottom closed under the realized price (the average price each coin last moved at). '
      'Price over realized price at bottoms: 0.56, 0.69, 0.75.')
def _b_realized(c):
    return _ratio_take(c, c.s.realized, 'realized price')


@take('bottom_price', 'balanced', 'onchain', 'Balanced price',
      'Bottoms landed within 1% to 8% of the balanced price (realized minus transferred price).')
def _b_balanced(c):
    return _ratio_take(c, c.s.balanced, 'balanced price')


@take('bottom_price', 'cvdd', 'onchain', 'CVDD', 'Cumulative value days destroyed over market age, against the price at past bottoms.')
def _b_cvdd(c):
    return _ratio_take(c, c.s.cvdd, 'CVDD')


@take('bottom_price', 'mvrv_z', 'onchain', 'MVRV Z-score',
      'The price at which the MVRV Z-score (market cap minus realized cap, over its history) is back at its bottom reading.')
def _b_z(c):
    zs, mode = _carry(c.at_past(c.s.z, 'bottom'), log=False)
    s, k = c.s, c.k
    if zs is None or not s.z[k] or not s.realized[k]:
        return None
    sd = (s.mcap[k] - s.realized[k] * s.supply[k]) / s.z[k]
    p = (s.realized[k] * s.supply[k] + zs * sd) / s.supply[k]
    return {'v': p, 'why': f'Z of {_said(zs, mode)}, now {s.z[k]:.2f}'} if p > 0 else None


@take('bottom_price', 'w200', 'price', '200-week average', 'Bottoms sat near the 200-week moving average.')
def _b_w200(c):
    return _ratio_take(c, c.s.w200, 'the 200-week average')


@take('bottom_price', 'mayer', 'price', 'Mayer multiple', 'Price over its 200-day average at past bottoms: 0.40, 0.51, 0.67.')
def _b_mayer(c):
    return _ratio_take(c, c.s.d200, 'the 200-day average')


@take('bottom_price', 'fall', 'cycle', 'The fall from the top', 'Falls from the top: 84%, 84%, 77%.')
def _b_fall(c):
    f, mode = _carry([c.s.p[c.cyc.bottoms[j]] / c.s.p[c.cyc.tops[j]] for j in c.past])
    if f is None or c.top is None:
        return None
    return {'v': c.s.p[c.top] * f, 'why': f'{1 - f:.0%} under ${c.s.p[c.top]:,.0f}' + (' (on its drift)' if mode == 'drift' else ' (median)')}


@take('bottom_price', 'prev_top', 'cycle', 'Under the top before',
      'The last bottom fell 20% under the top of the cycle before it: the same ratio to the last cycle\'s top.')
def _b_prev_top(c):
    if c.prev_top is None or not c.past:
        return None
    j = c.past[-1]
    if j < 1:
        return None
    r = c.s.p[c.cyc.bottoms[j]] / c.s.p[c.cyc.tops[j - 1]]
    return {'v': c.s.p[c.prev_top] * r, 'why': f'{r:.2f} x the previous top ${c.s.p[c.prev_top]:,.0f}'}


@take('bottom_price', 'halving_price', 'cycle', 'Over the halving before',
      'Each bottom sat a shrinking multiple above the price on the halving before it: 15x, 4.9x, 1.8x.')
def _b_halving_price(c):
    if c.top is None or not c.past:
        return None
    r, mode = _carry([c.s.p[c.cyc.bottoms[j]] / c.s.p[c.s.halvings[j]] for j in c.past])
    h = c.s.p[c.s.halvings[c.cycle]]
    return {'v': h * r, 'why': f'{_said(r, mode)} x ${h:,.0f} on the {c.s.dates[c.s.halvings[c.cycle]][:4]} halving'}


@take('bottom_price', 'analog', 'cycle', 'Same point in past cycles',
      'How much further each past cycle fell from this many days after its top.')
def _b_analog(c):
    if c.top is None or c.bottom_set:
        return None
    d = c.k - c.top
    rest = []
    for j in c.past:
        i = c.cyc.tops[j] + d
        end = c.s.halvings[j + 1] if j + 1 < len(c.s.halvings) else c.s.n
        if i < end:
            rest.append(min(c.s.p[i:end]) / c.s.p[i])
    if not rest:
        return None
    r, mode = _carry(rest)
    return {'v': c.s.p[c.k] * r, 'why': f'{1 - r:.0%} further, from day {d} after the top ({", ".join(f"{1 - x:.0%}" for x in rest)})'}


@take('bottom_price', 'power_floor', 'price', 'Power law floor',
      'A power law line drawn through the past bottoms, read on the crowd\'s bottom date.')
def _b_power_floor(c):
    pts = [(math.log10(c.s.days[c.cyc.bottoms[j]]), math.log10(c.s.p[c.cyc.bottoms[j]])) for j in c.past]
    f = _fit([x for x, _ in pts], [y for _, y in pts])
    o = c.guess.get('bottom_date')
    if not f or not o:
        return None
    d = (date.fromordinal(int(o)) - GENESIS).days
    return {'v': 10 ** (f[0] + f[1] * math.log10(d)), 'why': f'the bottoms line on {_iso(o)}'}


@take('bottom_price', 'power_low', 'price', 'Power law fit',
      'The power law fitted on every close, against its reading at past bottoms, on the crowd\'s bottom date.')
def _b_power_low(c):
    fit = c.s.power(c.k)
    o = c.guess.get('bottom_date')
    if not fit or not o:
        return None
    r, mode = _carry([c.s.p[c.cyc.bottoms[j]] / c.s.power_at(fit, c.s.ordinal(c.cyc.bottoms[j])) for j in c.past])
    if r is None:
        return None
    return {'v': c.s.power_at(fit, int(o)) * r, 'why': f'{_said(r, mode)} x the fit on {_iso(o)}'}


@take('bottom_price', 'rainbow', 'price', 'Rainbow chart',
      'The Rainbow chart band past bottoms sat in (BUY!, Fire Sale, Bitcoin is dead), read on the crowd\'s bottom date.')
def _b_rainbow(c):
    bands = [rainbow_band(date.fromisoformat(c.s.dates[c.cyc.bottoms[j]]), c.s.p[c.cyc.bottoms[j]]) for j in c.past]
    o = c.guess.get('bottom_date')
    b, mode = _carry(bands, log=False)
    if b is None or not o:
        return None
    b = max(0, min(len(RAINBOW) - 1, int(round(b))))
    return {'v': rainbow_lines(date.fromordinal(int(o)))[b], 'why': f'the middle of "{RAINBOW_NAMES[b]}" on {_iso(o)}'}


@take('bottom_price', 'thermocap', 'mining', 'Thermocap',
      'Everything ever paid to miners in new coins, per coin, against the price at past bottoms.')
def _b_thermo(c):
    r, mode = _carry(c.ratio_at(c.s.thermo, 'bottom'))
    if r is None or not c.s.thermo[c.k]:
        return None
    return {'v': c.s.thermo[c.k] * r, 'why': f'{_said(r, mode, "{:.1f}")} x ${c.s.thermo[c.k]:,.0f} paid per coin'}


@take('bottom_price', 'puell', 'mining', 'Puell multiple',
      "The price at which a day's new coins are worth as little, against the last year's average, as at past bottoms.")
def _b_puell(c):
    r, mode = _carry(c.at_past(c.s.puell, 'bottom'))
    s, k = c.s, c.k
    if r is None or not s.iss[k] or not s.iss365[k] or not s.p[k]:
        return None
    coins = s.iss[k] / s.p[k]
    return {'v': r * s.iss365[k] / coins, 'why': f'Puell {_said(r, mode)}, now {s.puell[k]:.2f}'}


@take('bottom_price', 'difficulty', 'mining', 'Difficulty regression',
      'Price fitted to mining difficulty over its history (what the network costs to run), against its reading at past bottoms.')
def _b_difficulty(c):
    fit = c.s.diff_fit(c.k)
    if not fit or not c.s.diff[c.k]:
        return None
    line = lambda i: 10 ** (fit[0] + fit[1] * math.log10(c.s.diff[i])) if c.s.diff[i] else None
    r, mode = _carry([c.s.p[c.cyc.bottoms[j]] / line(c.cyc.bottoms[j]) for j in c.past if line(c.cyc.bottoms[j])])
    if r is None:
        return None
    return {'v': line(c.k) * r, 'why': f'{_said(r, mode)} x the difficulty line ${line(c.k):,.0f}'}


def _hashprice(s, i):
    """Dollars of new coins a day per petahash of the 30-day hash rate."""
    return s.iss[i] / (s.h30[i] / 1e3) if s.iss[i] and s.h30[i] else None


@take('bottom_price', 'hashprice', 'mining', 'Miner squeeze',
      "Hash price (a day's new coins per petahash) against its median over the year before: the price that squeezes "
      "miners as hard as the 2018 and 2022 bottoms did (2015 came as ASICs took over, so it is left out).")
def _b_hashprice(c):
    s, k = c.s, c.k
    def rel(i):
        w = [x for x in (_hashprice(s, t) for t in range(max(0, i - 365), i, 7)) if x]
        return _hashprice(s, i) / _median(w) if w and _hashprice(s, i) else None
    r, mode = _carry([rel(c.cyc.bottoms[j]) for j in c.past if s.dates[c.cyc.bottoms[j]] >= '2016'])
    now = rel(k)
    if r is None or not now:
        return None
    return {'v': s.p[k] * r / now, 'why': f'hash price at {_said(r, mode)} of its median over the year before, now {now:.2f}'}


# -- when the bottom comes, once the price is under the realized price
def _first_under_realized(s, top, k):
    return next((i for i in range(top, k + 1) if s.realized[i] and s.p[i] < s.realized[i]), None)


@take('bottom_date', 'under_realized', 'onchain', 'After the first close under realized price',
      'Past bottoms came a median of about 150 days after the first close under the realized price.',
      when=lambda cyc, s, j: _first_under_realized(s, cyc.tops[j], cyc.bottoms[j]))
def _t_under_realized(c):
    if c.top is None or c.bottom_set:
        return None
    lags = []
    for j in c.past:
        f = _first_under_realized(c.s, c.cyc.tops[j], c.cyc.bottoms[j])
        if f is not None:
            lags.append(c.cyc.bottoms[j] - f)
    f = _first_under_realized(c.s, c.top, c.k)
    if not lags or f is None:
        return None
    return {'v': c.s.ordinal(f) + _median(lags), 'why': f'{_median(lags):.0f} days after {c.s.dates[f]} (past: {", ".join(str(x) for x in lags)})'}


# -- how high the next top goes
def _grow(series, k, ahead):
    """A slow series carried forward at its growth over the last four years."""
    if k < 1461 or not series[k] or not series[k - 1461]:
        return None
    return series[k] * math.exp(math.log(series[k] / series[k - 1461]) / 1461 * ahead)


@take('top_price', 'gain_halves', 'cycle', 'Gains halve each cycle',
      'Each top has gained about half as much (in log terms) over the top before: 17x, 3.4x, 1.9x.')
def _p_gain(c):
    known = [j for j in range(len(c.cyc.tops)) if c.cyc.top_known[j] <= c.k][-LAST - 1:]
    g = [math.log(c.s.p[c.cyc.tops[b]] / c.s.p[c.cyc.tops[a]]) for a, b in zip(known, known[1:])]
    if len(g) < 2 or c.top is None:
        return None
    ratio = _median([b / a for a, b in zip(g, g[1:]) if a > 0])
    nx = g[-1] * ratio
    return {'v': c.s.p[c.top] * math.exp(nx), 'why': f'{math.exp(nx):.2f}x the last top ${c.s.p[c.top]:,.0f}'}


@take('top_price', 'bottom_multiple', 'cycle', 'Bottom to top, shrinking',
      'The climb from bottom to top has shrunk each cycle (112x, 21x, 7.9x): the next climb on that pattern, from the bottom.')
def _p_bottom_multiple(c):
    m = [math.log(c.s.p[c.cyc.tops[j + 1]] / c.s.p[c.cyc.bottoms[j]]) for j in c.past
         if j + 1 < len(c.cyc.tops) and c.cyc.top_known[j + 1] <= c.k]
    if len(m) < 2:
        return None
    nx = m[-1] * _median([b / a for a, b in zip(m, m[1:]) if a > 0])
    base = c.s.p[c.low] if c.bottom_set else c.guess.get('bottom_price')
    if not base:
        return None
    return {'v': base * math.exp(nx), 'why': f'{math.exp(nx):.1f}x the bottom ${base:,.0f}'}


@take('top_price', 'power_ceiling', 'price', 'Power law ceiling',
      'A power law line drawn through the past tops, read on the crowd\'s top date.')
def _p_power_ceiling(c):
    known = [j for j in range(len(c.cyc.tops)) if c.cyc.top_known[j] <= c.k][-LAST:]
    pts = [(math.log10(c.s.days[c.cyc.tops[j]]), math.log10(c.s.p[c.cyc.tops[j]])) for j in known]
    f = _fit([x for x, _ in pts], [y for _, y in pts])
    o = c.guess.get('top_date')
    if not f or not o or len(pts) < 2:
        return None
    d = (date.fromordinal(int(o)) - GENESIS).days
    return {'v': 10 ** (f[0] + f[1] * math.log10(d)), 'why': f'the tops line on {_iso(o)}'}


def _top_ratio(c, series, name, fmt='{:.2f}', carry=True):
    """A slow series at the crowd's top date (carried at its four-year growth) times its reading at past tops."""
    o = c.guess.get('top_date')
    known = [j for j in range(len(c.cyc.tops)) if c.cyc.top_known[j] <= c.k][-LAST:]
    r, mode = _carry([c.s.p[c.cyc.tops[j]] / series[c.cyc.tops[j]] for j in known if series[c.cyc.tops[j]]])
    if r is None or not o:
        return None
    base = _grow(series, c.k, int(o) - c.s.ordinal(c.k)) if carry else series[c.k]
    if not base:
        return None
    return {'v': base * r, 'why': f'{_said(r, mode, fmt)} x {name} of ${base:,.0f} on {_iso(o)}'}


@take('top_price', 'power_high', 'price', 'Power law fit', "The power law fit against its reading at past tops, on the crowd's top date.")
def _p_power_high(c):
    fit = c.s.power(c.k)
    o = c.guess.get('top_date')
    known = [j for j in range(len(c.cyc.tops)) if c.cyc.top_known[j] <= c.k][-LAST:]
    if not fit or not o:
        return None
    r, mode = _carry([c.s.p[c.cyc.tops[j]] / c.s.power_at(fit, c.s.ordinal(c.cyc.tops[j])) for j in known])
    return {'v': c.s.power_at(fit, int(o)) * r, 'why': f'{_said(r, mode)} x the fit on {_iso(o)}'} if r else None


@take('top_price', 'rainbow_top', 'price', 'Rainbow chart', "The Rainbow band of past tops, read on the crowd's top date.")
def _p_rainbow(c):
    o = c.guess.get('top_date')
    known = [j for j in range(len(c.cyc.tops)) if c.cyc.top_known[j] <= c.k][-LAST:]
    b, mode = _carry([rainbow_band(date.fromisoformat(c.s.dates[c.cyc.tops[j]]), c.s.p[c.cyc.tops[j]]) for j in known], log=False)
    if b is None or not o:
        return None
    b = max(0, min(len(RAINBOW) - 1, int(round(b))))
    return {'v': rainbow_lines(date.fromordinal(int(o)))[b], 'why': f'the middle of "{RAINBOW_NAMES[b]}" on {_iso(o)}'}


@take('top_price', 'terminal', 'onchain', 'Terminal price',
      'The terminal price carried forward at its four-year growth, against its reading at past tops (0.81, 1.10, 0.67, 0.44).')
def _p_terminal(c):
    return _top_ratio(c, c.s.terminal, 'a terminal price')


@take('top_price', 'mvrv_top', 'onchain', 'Realized price at tops',
      'Price over realized price at tops has fallen each cycle (4.4, 2.9, 2.3), times the realized price carried forward.')
def _p_mvrv(c):
    return _top_ratio(c, c.s.realized, 'a realized price')


@take('top_price', 'w200_top', 'price', '200-week average at tops',
      'The 200-week average carried forward, times the price over it at past tops.')
def _p_w200(c):
    return _top_ratio(c, c.s.w200, 'a 200-week average')


@take('top_price', 'thermo_top', 'mining', 'Thermocap at tops',
      'What miners have been paid per coin, carried forward, times the price over it at past tops.')
def _p_thermo(c):
    return _top_ratio(c, c.s.thermo, 'miner pay per coin', '{:.1f}')


# -- what it is worth now
@take('fair', 'power', 'price', 'Power law', 'The power law fitted on every daily close since 2010.')
def _f_power(c):
    fit = c.s.power(c.k)
    return {'v': c.s.power_at(fit, c.s.ordinal(c.k)), 'why': f'price = 10^{fit[0]:.2f} x days^{fit[1]:.2f}'} if fit else None


@take('fair', 'rainbow_mid', 'price', 'Rainbow chart', 'The middle of the "HODL!" band, the middle of the Rainbow chart.')
def _f_rainbow(c):
    return {'v': rainbow_lines(date.fromisoformat(c.s.dates[c.k]))[4], 'why': 'the middle band'}


@take('fair', 'realized_typ', 'onchain', 'Realized price, typical premium',
      'Realized price times the median MVRV over the last three cycles.')
def _f_realized(c):
    s, k = c.s, c.k
    m = [x for x in s.mvrv[max(0, k - 4383):k + 1] if x]
    if not m or not s.realized[k]:
        return None
    return {'v': s.realized[k] * _median(m), 'why': f'{_median(m):.2f} x realized price'}


@take('fair', 'w200_typ', 'price', '200-week average, typical premium', 'The 200-week average times its median premium over the last three cycles.')
def _f_w200(c):
    s, k = c.s, c.k
    m = [p / w for p, w in zip(s.p[max(0, k - 4383):k + 1], s.w200[max(0, k - 4383):k + 1]) if p and w]
    if not m or not s.w200[k]:
        return None
    return {'v': s.w200[k] * _median(m), 'why': f'{_median(m):.2f} x the 200-week average'}


@take('fair', 'hash_fit', 'mining', 'Hash rate value', 'Price fitted to the 30-day hash rate over the whole history.')
def _f_hash(c):
    fit = c.s.hash_fit(c.k)
    h = c.s.h30[c.k]
    return {'v': 10 ** (fit[0] + fit[1] * math.log10(h)), 'why': f'price grows with hash rate^{fit[1]:.2f}'} if fit and h else None


@take('fair', 'difficulty_fit', 'mining', 'Difficulty regression', 'Price fitted to mining difficulty over the whole history.')
def _f_diff(c):
    fit = c.s.diff_fit(c.k)
    d = c.s.diff[c.k]
    return {'v': 10 ** (fit[0] + fit[1] * math.log10(d)), 'why': f'price grows with difficulty^{fit[1]:.2f}'} if fit and d else None


@take('fair', 'thermo_typ', 'mining', 'Thermocap, typical multiple', 'Paid to miners per coin, times its median multiple over the last three cycles.')
def _f_thermo(c):
    s, k = c.s, c.k
    m = [p / t for p, t in zip(s.p[max(0, k - 4383):k + 1], s.thermo[max(0, k - 4383):k + 1]) if p and t]
    return {'v': s.thermo[k] * _median(m), 'why': f'{_median(m):.1f} x paid per coin'} if m and s.thermo[k] else None


@take('fair', 'metcalfe_fit', 'network', "Metcalfe's law", 'Market cap fitted to active addresses squared over the whole history.')
def _f_metcalfe(c):
    fit = c.s.metcalfe_fit(c.k)
    a = c.s.adr30[c.k]
    return {'v': 10 ** (fit[0] + fit[1] * math.log10(a * a)) / c.s.supply[c.k], 'why': f'value grows with users^{2 * fit[1]:.2f}'} if fit and a else None


@take('fair', 'hashprice_typ', 'mining', 'Hash price, typical',
      'The price at which a day of mining pays its median of the last four years per petahash.')
def _f_hashprice(c):
    s, k = c.s, c.k
    w = [x for x in (_hashprice(s, t) for t in range(max(0, k - 1461), k, 7)) if x]
    hp = _hashprice(s, k)
    return {'v': s.p[k] * _median(w) / hp, 'why': f'hash price ${hp:,.0f} vs a median ${_median(w):,.0f} per PH a day'} if w and hp else None


@take('fair', 's2f', 'model', 'Stock to flow (PlanB, 2019)',
      'ln(market value) = 3.3 ln(stock to flow) + 14.6, fitted in 2019. It has run far above the price since 2021.')
def _f_s2f(c):
    sf = c.s.sf[c.k]
    return {'v': math.exp(14.6 + 3.3 * math.log(sf)) / c.s.supply[c.k], 'why': f'stock to flow {sf:.0f}'} if sf else None


# ---- running the crowd -----------------------------------------------------------------------------------------------
ORDER = ['bottom_date', 'top_date', 'bottom_price', 'top_price', 'fair']


def _crowd(vals):
    v = [x for x in vals if x is not None]
    if not v:
        return None
    return {'mid': _median(v), 'lo': _quantile(v, 0.25) if len(v) >= 4 else min(v),
            'hi': _quantile(v, 0.75) if len(v) >= 4 else max(v), 'n': len(v)}


def run(s, cyc, chain, k, only=None):
    """Every take as of day k: {question: [(take, result)]} plus the crowd per question."""
    c = Ctx(s, cyc, chain, k)
    out = {}
    for q in ORDER:
        rows = []
        for t in TAKES:
            if t['q'] != q or (only and t['key'] not in only.get(q, ())):
                continue
            try:
                r = t['fn'](c)
            except (ZeroDivisionError, ValueError, TypeError, IndexError):
                r = None
            rows.append((t, r))
        out[q] = rows
        cr = _crowd([r['v'] for _, r in rows if r])
        if cr:
            c.guess[q] = cr['mid']
    return out, c


def _replay_day(q, cyc, s, j):
    """The day a take on question q is replayed for past cycle j, and the answer it should have given."""
    if q == 'bottom_price':
        return cyc.bottoms[j], s.p[cyc.bottoms[j]]
    if q == 'bottom_date':
        return cyc.top_known[j], s.ordinal(cyc.bottoms[j])
    if q in ('top_date', 'top_price'):
        if j < 1 or cyc.bottom_known[j - 1] is None:
            return None, None
        return cyc.bottom_known[j - 1], (s.ordinal(cyc.tops[j]) if q == 'top_date' else s.p[cyc.tops[j]])
    return None, None


def _err(q, guess, actual):
    return (guess - actual) if QUESTIONS[q]['kind'] == 'date' else (guess / actual - 1)


def _miss(q, errs):
    """A take's typical miss: years off for dates, log distance for prices."""
    if QUESTIONS[q]['kind'] == 'date':
        return sum(abs(e) for e in errs) / len(errs) / 365
    return sum(abs(math.log(1 + e)) for e in errs) / len(errs)


def weights(q, records, keys):
    """A weight per take from its record: 1 / (0.05 + typical miss). Untested takes get the median weight."""
    w = {key: 1 / (0.05 + _miss(q, [r['err'] for r in records[key]])) for key in keys if records.get(key)}
    rest = _median(list(w.values())) or 1.0
    return {key: w.get(key, rest) for key in keys}


def _wcrowd(pairs):
    """Weighted median and quartiles of [(value, weight)]."""
    pairs = sorted((v, w) for v, w in pairs if v is not None and w)
    if not pairs:
        return None
    tot = sum(w for _, w in pairs)
    def q(f):
        acc = 0.0
        for v, w in pairs:
            acc += w
            if acc >= tot * f - 1e-12:
                return v
        return pairs[-1][0]
    return {'mid': q(0.5), 'lo': q(0.25), 'hi': q(0.75), 'n': len(pairs)}


def backtest(s, cyc, chain):
    """Each take replayed on the cycles before this one, seeing only what was known then. Cycles need an earlier
    complete cycle to learn from, so the 2017 and 2021 cycles are tested (2013's has none). The weighted crowd of a
    cycle uses only the records of the cycles before it."""
    rec = {}                                     # (q, key) -> [{cycle, guess, actual, err}]
    crowd = {}                                   # q -> [{cycle, guess, actual, err}]
    seen = {}                                    # q -> {cycle: (actual, [(key, guess)])}
    for j in range(len(cyc.tops)):
        if cyc.bottom_known[j] is None:
            continue
        for q in ('bottom_date', 'top_date', 'bottom_price', 'top_price'):
            day, actual = _replay_day(q, cyc, s, j)
            if day is None or day >= s.n:
                continue
            res, c = run(s, cyc, chain, day)
            if not c.past and q != 'top_date':
                continue
            year = s.dates[cyc.tops[j] if q.startswith('top') else cyc.bottoms[j]][:4]
            for t, r in res[q]:
                if t['when']:
                    d2 = t['when'](cyc, s, j)
                    if d2 is None:
                        continue
                    r2, c2 = run(s, cyc, chain, d2)
                    r = next((x for tt, x in r2[q] if tt['key'] == t['key']), None)
                if not r:
                    continue
                rec.setdefault((q, t['key']), []).append({'cycle': year, 'guess': r['v'], 'actual': actual,
                                                          'err': _err(q, r['v'], actual)})
                seen.setdefault(q, {}).setdefault(year, (actual, []))[1].append((t['key'], r['v']))
            cr = c.guess.get(q)
            if cr:
                crowd.setdefault(q, []).append({'cycle': year, 'guess': cr, 'actual': actual, 'err': _err(q, cr, actual)})
    wcrowd = {}
    for q, years in seen.items():
        for year in sorted(years):
            actual, guesses = years[year]
            before = {key: [r for r in rs if r['cycle'] < year] for (qq, key), rs in rec.items() if qq == q}
            w = weights(q, before, [key for key, _ in guesses])
            cr = _wcrowd([(v, w[key]) for key, v in guesses])
            if cr:
                wcrowd.setdefault(q, []).append({'cycle': year, 'guess': cr['mid'], 'actual': actual,
                                                 'err': _err(q, cr['mid'], actual)})
    return rec, crowd, wcrowd


# ---- signals, checkpoints, mining, treasury ----------------------------------------------------------------------------
def _signals(s, cyc, k, which):
    """The readings that marked past bottoms (or tops), at each of them and now."""
    js = [j for j in range(len(cyc.tops)) if cyc.bottom_known[j] is not None][-LAST:] if which == 'bottom' else \
        [j for j in range(len(cyc.tops)) if cyc.top_known[j] <= k][-LAST:]
    idx = [cyc.bottoms[j] if which == 'bottom' else cyc.tops[j] for j in js]
    fit = s.power(k)
    pl = lambda i: s.p[i] / s.power_at(fit, s.ordinal(i)) if fit else None
    rb = lambda i: rainbow_band(date.fromisoformat(s.dates[i]), s.p[i])
    pi = lambda i: (s.d111[i] / (2 * s.d350[i])) if s.d111[i] and s.d350[i] else None
    hr = lambda i: (s.h30[i] / s.h60[i]) if s.h30[i] and s.h60[i] else None
    rows = [
        ('mvrv', 'Price / realized price', lambda i: s.mvrv[i], 'x'),
        ('z', 'MVRV Z-score', lambda i: s.z[i], 'n'),
        ('w200', 'Price / 200-week average', lambda i: s.p[i] / s.w200[i] if s.w200[i] else None, 'x'),
        ('mayer', 'Mayer multiple (price / 200-day)', lambda i: s.mayer[i], 'x'),
        ('puell', 'Puell multiple', lambda i: s.puell[i], 'x'),
        ('power', 'Price / power law fit', pl, 'x'),
        ('rainbow', 'Rainbow band', rb, 'band'),
        ('balanced', 'Price / balanced price', lambda i: s.p[i] / s.balanced[i] if s.balanced[i] else None, 'x'),
        ('cvdd', 'Price / CVDD', lambda i: s.p[i] / s.cvdd[i] if s.cvdd[i] else None, 'x'),
        ('terminal', 'Price / terminal price', lambda i: s.p[i] / s.terminal[i] if s.terminal[i] else None, 'x'),
        ('hash', 'Hash rate 30-day / 60-day', hr, 'x'),
    ]
    if which == 'top':
        rows.append(('pi', 'Pi cycle (111-day / 2 x 350-day)', pi, 'x'))
    out = []
    for key, label, fn, unit in rows:
        then = [fn(i) for i in idx]
        now = fn(k)
        v = [x for x in then if x is not None]
        if not v or now is None:
            continue
        if unit == 'band':
            met = now >= min(v) if which == 'bottom' else now <= max(v)
        else:
            met = now <= max(v) if which == 'bottom' else now >= min(v)
        out.append({'key': key, 'label': label, 'unit': unit, 'then': [_sig(x, 3) for x in then], 'now': _sig(now, 3), 'met': met})
    return {'cycles': [s.dates[i] for i in idx], 'rows': out}


WEEK_EVENTS = [('2022-11-06', '2023-01-15', 'after FTX'), ('2020-03-08', '2020-03-22', 'the COVID crash')]


def _weeks_200(s, k):
    """Price against its 200-week average at every weekly close since the first full average (May 2014), and where
    today stands among them: how many closed lower, when, and the deepest. The week in progress counts at today's
    price and is left out of the comparison."""
    rows = []
    for i in range(k + 1):
        if s.w200[i] and s.p[i] and (date.fromisoformat(s.dates[i]).weekday() == 6 or i == k):
            rows.append((s.dates[i], s.p[i] / s.w200[i] - 1, s.p[i], s.w200[i]))
    if not rows:
        return None
    done, now = rows[:-1], rows[-1]                          # today is the week in progress, even on a Sunday
    lower = [r for r in done if r[1] < now[1]]
    low = min(done, key=lambda r: r[1]) if done else None
    runs, cur = [], None                                     # stretches of weekly closes under the average
    for r in done + [now]:
        if r[1] < 0:
            cur = cur or {'start': r[0], 'weeks': 0, 'low': r[1], 'low_date': r[0]}
            cur['end'], cur['weeks'] = r[0], cur['weeks'] + 1
            if r[1] < cur['low']:
                cur['low'], cur['low_date'] = r[1], r[0]
        elif cur:
            runs.append(cur)
            cur = None
    if cur:
        runs.append(cur)
    tag = lambda d: next((t for a, b, t in WEEK_EVENTS if a <= d <= b), None)
    return {'now': _sig(now[1], 4), 'w200': _sig(now[3], 6), 'w100': _sig(s.w100[k], 6), 'w50': _sig(s.w50[k], 6),
            'weeks': len(done), 'since': done[0][0] if done else None, 'lower': len(lower),
            'share': len(lower) / len(done) if done else None,
            'lower_from': lower[0][0] if lower else None, 'lower_to': lower[-1][0] if lower else None,
            'lower_event': tag(lower[0][0]) if lower and tag(lower[0][0]) == tag(lower[-1][0]) else None,
            'lowest': {'date': low[0], 'gap': _sig(low[1], 4), 'price': _sig(low[2], 6), 'event': tag(low[0])} if low else None,
            'under': [{**r, 'low': _sig(r['low'], 4), 'event': tag(r['low_date'])} for r in runs],
            'series': [[r[0], _sig(r[1], 4), _sig(r[2], 6), _sig(r[3], 6)] for r in rows]}


def _mining(s, chain, k):
    """How hash rate and difficulty scale with price, and what the price says the hash rate will do."""
    lp = [math.log(x) if x else None for x in s.p]
    lh = [math.log(x) if x else None for x in s.h30]
    start = s.idx.get('2016-01-01', 0)
    best = None
    for L in range(0, 361, 10):                    # 90-day price change now vs 90-day hash rate change L days later
        xs, ys = [], []
        for t in range(start + 90, k - L + 1, 7):
            if lp[t] and lp[t - 90] and lh[t + L] and lh[t + L - 90]:
                xs.append(lp[t] - lp[t - 90])
                ys.append(lh[t + L] - lh[t + L - 90])
        f = _fit(xs, ys)
        if f and len(xs) > 50:
            r = math.sqrt(f[2]) * (1 if f[1] > 0 else -1)
            if not best or r > best['r']:
                best = {'lag': L, 'r': r, 'a': f[0], 'b': f[1], 'n': len(xs)}
    out = {'lag': best}
    if best and lp[k] and lp[k - 90]:
        x = lp[k] - lp[k - 90]
        out['predict'] = {'price_90d': math.exp(x) - 1, 'hash_change': math.exp(best['a'] + best['b'] * x) - 1,
                          'by': _iso(s.ordinal(k) + best['lag'])}
    four = s.idx.get((date.fromisoformat(s.dates[k]) - timedelta(days=1461)).isoformat(), 0)
    for key, series in (('hash', s.h30), ('diff', s.diff)):
        xs = [math.log10(p) for p, h in zip(s.p[four:k + 1], series[four:k + 1]) if p and h]
        ys = [math.log10(h) for p, h in zip(s.p[four:k + 1], series[four:k + 1]) if p and h]
        f = _fit(xs, ys)
        fa = _fit([math.log10(p) for p, h in zip(s.p[:k + 1], series[:k + 1]) if p and h],
                  [math.log10(h) for p, h in zip(s.p[:k + 1], series[:k + 1]) if p and h])
        out[key + '_elasticity'] = {'four_years': _sig(f[1], 3) if f else None, 'all': _sig(fa[1], 3) if fa else None,
                                    'r2': _sig(f[2], 3) if f else None}
    hf = s.hash_fit(k)
    if hf and s.h30[k]:
        out['hash_value'] = 10 ** (hf[0] + hf[1] * math.log10(s.h30[k]))
        out['hash_exponent'] = hf[1]
    df = s.diff_fit(k)
    if df and s.diff[k]:
        out['diff_value'] = 10 ** (df[0] + df[1] * math.log10(s.diff[k]))
        out['diff_exponent'] = df[1]
    # hash price: dollars of new coins per day per petahash
    hp = [s.iss[i] / (s.h30[i] / 1e3) if s.iss[i] and s.h30[i] else None for i in range(s.n)]
    last4 = [x for x in hp[four:k + 1] if x]
    out['hashprice'] = {'now': hp[k], 'low4': min(last4) if last4 else None, 'median4': _median(last4)}
    # hash ribbons: the 30-day average under the 60-day is a miner capitulation; crossing back up ends it
    caps, inside, startc = [], False, None
    for i in range(s.n):
        a, b = s.h30[i], s.h60[i]
        if not a or not b:
            continue
        if a < b and not inside:
            inside, startc = True, i
        elif a >= b and inside:
            inside = False
            caps.append([s.dates[startc], s.dates[i]])
    out['ribbon'] = {'capitulating': inside, 'since': s.dates[startc] if inside else None, 'recent': caps[-8:]}
    out['retarget'] = {k2: chain.get(k2) for k2 in ('change', 'retarget_at', 'retarget_height', 'remaining', 'avg_block',
                                                     'previous_change', 'height')} if chain else None
    out['diff_source'] = s.diff_source
    out['hash_now'] = s.h30[k]
    out['diff_now'] = s.diff[k]
    return out


def _checkpoints(s, cyc, c, crowd):
    """The current cycle against the past ones, event by event."""
    k, out = c.k, []
    if c.top is None:
        return out
    g = c.gaps('top_top')
    prev = [t for t in cyc.tops if t < c.top]
    if prev and len(g) > 1:
        lag = c.top - prev[-1]
        rng = g[:-1] if g[-1] == lag else g
        out.append({'key': 'top', 'label': 'Top, about 1,400 days after the last', 'date': s.dates[c.top],
                    'from': _iso(s.ordinal(prev[-1]) + min(rng)), 'to': _iso(s.ordinal(prev[-1]) + max(rng)),
                    'status': 'on' if min(rng) - 15 <= lag <= max(rng) + 15 else 'off',
                    'note': f'{lag:,} days after the {s.dates[prev[-1]][:4]} top (past: {", ".join(f"{x:,}" for x in rng)})'})
    tb = c.gaps('top_bottom')
    if tb:
        lo, hi = s.ordinal(c.top) + min(tb), s.ordinal(c.top) + max(tb)
        low_o = s.ordinal(c.low)
        if c.bottom_set:
            st = 'on' if lo - 30 <= low_o <= hi + 30 else ('early' if low_o < lo else 'late')
        else:
            st = 'due' if s.ordinal(k) < lo else ('open' if s.ordinal(k) <= hi else 'open-late')
        out.append({'key': 'bottom', 'label': f'Bottom, {min(tb)} to {max(tb)} days after the top', 'from': _iso(lo), 'to': _iso(hi),
                    'date': s.dates[c.low], 'price': s.p[c.low], 'status': st, 'set': c.bottom_set,
                    'note': f'lowest close so far ${s.p[c.low]:,.0f} on {s.dates[c.low]}, {c.low - c.top} days after the top'})
    below = any(s.p[i] < s.realized[i] for i in range(c.top, k + 1) if s.realized[i])
    out.append({'key': 'realized', 'label': 'A close under the realized price, as at every past bottom',
                'status': 'on' if below else 'waiting', 'price': s.realized[k],
                'note': 'reached' if below else f'not yet: realized price ${s.realized[k]:,.0f} is {s.p[k] / s.realized[k] - 1:.0%} under the price'})
    bh = c.gaps('bottom_halving')
    if bh:
        b_o = s.ordinal(c.low) if c.bottom_set else (crowd.get('bottom_date') or {}).get('mid')
        if b_o:
            out.append({'key': 'halving', 'label': f'Halving, {min(bh)} to {max(bh)} days after the bottom', 'date': _iso(c.halving),
                        'from': _iso(b_o + min(bh)), 'to': _iso(b_o + max(bh)), 'est': c.halving_est,
                        'status': 'waiting' if c.halving > s.ordinal(k) else ('on' if b_o + min(bh) - 30 <= c.halving <= b_o + max(bh) + 30 else 'off'),
                        'note': f'block {EPOCH * (len(s.halvings) + 1):,}, about {_iso(c.halving)}'})
    td = (crowd.get('top_date') or {}).get('mid')
    leads = []
    for j in c.past:
        if j + 1 < len(cyc.tops) and cyc.top_known[j + 1] <= k:
            f = _first_new_high(s, cyc, j + 1, k)
            if f is not None:
                leads.append(cyc.tops[j + 1] - f)
    if td and leads:
        first = next((i for i in range(c.low, k + 1) if s.p[i] > s.p[c.top]), None)
        lo, hi = td - max(leads), td - min(leads)
        out.append({'key': 'new_high', 'label': 'A new all-time high, about a year before the top', 'from': _iso(lo), 'to': _iso(hi),
                    'date': s.dates[first] if first is not None else None,
                    'status': ('on' if first is not None and lo - 60 <= s.ordinal(first) <= hi + 60 else 'off') if first is not None else 'waiting',
                    'note': f'a close above ${s.p[c.top]:,.0f} ({", ".join(str(x) for x in leads)} days before past tops)'})
    tt = crowd.get('top_date')
    if tt:
        out.append({'key': 'next_top', 'label': 'Next top', 'from': _iso(tt['lo']), 'to': _iso(tt['hi']), 'date': _iso(tt['mid']),
                    'status': 'waiting', 'note': f"the crowd's date from {tt['n']} takes"})
    return out


def _phase(s, c, crowd, bsig):
    k = c.k
    if c.top is None:
        return {'key': 'unknown', 'label': 'Not enough history'}
    days = k - c.top
    bd = crowd.get('bottom_date')
    td = crowd.get('top_date')
    met = sum(1 for r in bsig['rows'] if r['met'])
    if not c.bottom_set:
        lo = bd['lo'] if bd else None
        if lo and s.ordinal(k) < lo - 60 and met < len(bsig['rows']) / 2:
            return {'key': 'bear', 'label': 'Bear market', 'days': days}
        return {'key': 'bottom', 'label': 'Bottom zone', 'days': days}
    if s.ordinal(k) < c.halving - 180:
        return {'key': 'recovery', 'label': 'Recovery', 'days': days}
    if s.ordinal(k) <= c.halving + 180:
        return {'key': 'halving', 'label': 'Halving year', 'days': days}
    if td and s.ordinal(k) >= td['lo'] - 60:
        return {'key': 'top', 'label': 'Top zone', 'days': days}
    return {'key': 'bull', 'label': 'Bull market', 'days': days}


def _treasury(folder, s, k, levels):
    tr = _load(folder, 'treasury', {}) or {}
    q, fx, weeks = tr.get('quotes') or {}, tr.get('fx') or {}, tr.get('weeks') or {}
    btc = s.p[k]
    bw = weeks.get('BTC-USD') or {}
    out = []
    for co in sorted(tr.get('companies') or [], key=lambda x: -(x['btc'] or 0)):
        qq = q.get(co['symbol'])
        if not qq or not qq.get('regularMarketPrice'):
            continue
        cur = (qq.get('currency') or 'USD')
        rate = 1.0
        if cur != 'USD':
            base = cur.upper()
            r = fx.get(base)
            if not r:
                continue
            rate = (100.0 if cur == 'GBp' else 1.0) * r
        mcap = (qq.get('marketCap') or 0) / rate
        mnav = mcap / (co['btc'] * btc) if mcap and co['btc'] else None
        if mnav is None or not TREASURY_MNAV[0] <= mnav <= TREASURY_MNAV[1]:
            continue
        shares = (qq.get('marketCap') or 0) / qq['regularMarketPrice']
        sw = weeks.get(co['symbol']) or {}
        wk = sorted(set(sw) & set(bw))[-53:]
        xs = [math.log(bw[b] / bw[a]) for a, b in zip(wk, wk[1:]) if bw[a] and bw[b] and sw[a] and sw[b]]
        ys = [math.log(sw[b] / sw[a]) for a, b in zip(wk, wk[1:]) if bw[a] and bw[b] and sw[a] and sw[b]]
        f = _fit(xs, ys) if len(xs) >= 20 else None
        row = {'name': co['name'], 'symbol': co['symbol'], 'btc': co['btc'], 'price': qq['regularMarketPrice'], 'currency': cur,
               'mcap': mcap or None, 'mnav': mnav, 'btc_ps': co['btc'] / shares if shares else None, 'fx': rate,
               'beta': _sig(f[1], 3) if f else None, 'r2': _sig(f[2], 2) if f else None, 'weeks': len(xs)}
        out.append(row)
        if len(out) >= TREASURY_MAX:
            break
    return {'btc': btc, 'companies': out, 'levels': levels, 'at': tr.get('gecko_at')}


# ---- the analysis ------------------------------------------------------------------------------------------------------
def _series_out(s, folder=None):
    keep = {'p': s.p, 'realized': s.realized, 'terminal': s.terminal, 'balanced': s.balanced, 'cvdd': s.cvdd,
            'w200': s.w200, 'w100': s.w100, 'w50': s.w50, 'mvrv': s.mvrv, 'z': s.z, 'puell': s.puell, 'mayer': s.mayer, 'hash': s.h30,
            'diff': s.diff, 'thermo': s.thermo}
    out = {k: [_sig(x, 5) for x in v] for k, v in keep.items()}
    fng = (_load(folder, 'fng', {}) or {}) if folder else {}
    for key in FNG:                                  # each fear and greed index on the same days (none before it began)
        hist = fng.get(key) or {}
        if hist:
            out[key + '_fg'] = [hist.get(d) for d in s.dates]
            now = fng.get(key + '_now')
            if now and out[key + '_fg'] and s.dates[-1] >= datetime.fromtimestamp(now[0], timezone.utc).date().isoformat():
                out[key + '_fg'][-1] = now[1]
    return out


def analyze(folder):
    s = Series(folder)
    cyc = Cycles(s)
    chain = _load(folder, 'chain', {}) or {}
    k = s.n - 1
    res, c = run(s, cyc, chain, k)
    rec, crowd_rec, wcrowd_rec = backtest(s, cyc, chain)
    questions = {}
    crowd = {}
    for q in ORDER:
        dated = QUESTIONS[q]['kind'] == 'date'
        val = (lambda v: _iso(v) if v is not None else None) if dated else (lambda v: _sig(v, 6))
        err = (lambda e: int(round(e))) if dated else (lambda e: _sig(e, 3))
        rows = []
        for t, r in res[q]:
            hist = rec.get((q, t['key'])) or []
            rows.append({'key': t['key'], 'name': t['name'], 'family': t['family'], 'how': t['how'],
                         'v': r['v'] if r else None, 'why': r['why'] if r else None,
                         'record': [{'cycle': h['cycle'], 'guess': val(h['guess']), 'err': err(h['err'])} for h in hist]})
        cr = _crowd([r['v'] for r in rows if r['v'] is not None])
        crowd[q] = cr
        w = weights(q, {t['key']: rec.get((q, t['key'])) or [] for t, _ in res[q]}, [r['key'] for r in rows])
        live = [r for r in rows if r['v'] is not None]
        wsum = sum(w[r['key']] for r in live) or 1
        for r in rows:
            r['weight'] = _sig(w[r['key']] / wsum, 3) if r['v'] is not None else None
        wc = _wcrowd([(r['v'], w[r['key']]) for r in live])
        fam = {}
        for r in rows:
            if r['v'] is not None:
                fam.setdefault(r['family'], []).append(r['v'])
        for r in rows:
            r['v'] = val(r['v']) if r['v'] is not None else None
        questions[q] = {'label': QUESTIONS[q]['label'], 'kind': QUESTIONS[q]['kind'],
                        'crowd': {**cr, 'mid': val(cr['mid']), 'lo': val(cr['lo']), 'hi': val(cr['hi'])} if cr else None,
                        'weighted': {**wc, 'mid': val(wc['mid']), 'lo': val(wc['lo']), 'hi': val(wc['hi'])} if wc else None,
                        'weighted_record': [{'cycle': h['cycle'], 'guess': val(h['guess']), 'err': err(h['err'])}
                                            for h in wcrowd_rec.get(q, [])],
                        'families': {f: val(_median(v)) for f, v in fam.items()}, 'takes': rows,
                        'record': [{'cycle': h['cycle'], 'guess': val(h['guess']), 'err': err(h['err'])}
                                   for h in crowd_rec.get(q, [])]}
    if c.bottom_set:
        questions['bottom_price']['answer'] = s.p[c.low]
        questions['bottom_date']['answer'] = s.dates[c.low]
    bsig = _signals(s, cyc, k, 'bottom')
    tsig = _signals(s, cyc, k, 'top')
    phase = _phase(s, c, crowd, bsig)
    fit = s.power(k)
    lows = [s.p[c.low]] if c.low is not None else []
    levels = {'now': s.p[k], 'bottom': (crowd.get('bottom_price') or {}).get('mid'), 'top': (crowd.get('top_price') or {}).get('mid'),
              'realized': s.realized[k], 'fair': (crowd.get('fair') or {}).get('mid')}
    cycles = []
    for j in range(len(cyc.tops)):
        cycles.append({'top': s.dates[cyc.tops[j]], 'top_price': s.p[cyc.tops[j]], 'top_i': cyc.tops[j],
                       'bottom': s.dates[cyc.bottoms[j]], 'bottom_price': s.p[cyc.bottoms[j]], 'bottom_i': cyc.bottoms[j],
                       'bottom_set': cyc.bottom_known[j] is not None and cyc.bottom_known[j] <= k,
                       'halving': HALVINGS[j], 'halving_i': s.halvings[j]})
    return {
        'version': 1,
        'built': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'as_of': s.dates[k], 'price': s.p[k], 'spot': bool(s.spot), 'spot_at': s.spot_at, 'cm_last': s.cm_last,
        'cdd_to': s.cdd_to, 'start': s.dates[0], 'genesis': GENESIS.isoformat(),
        'phase': phase,
        'now': {'top': s.dates[c.top] if c.top is not None else None, 'top_price': s.p[c.top] if c.top is not None else None,
                'days_since_top': k - c.top if c.top is not None else None,
                'from_top': s.p[k] / s.p[c.top] - 1 if c.top is not None else None,
                'low': s.dates[c.low] if c.low is not None else None, 'low_price': s.p[c.low] if c.low is not None else None,
                'bottom_set': c.bottom_set, 'realized': s.realized[k], 'mvrv': s.mvrv[k], 'terminal': s.terminal[k],
                'balanced': s.balanced[k], 'cvdd': s.cvdd[k], 'w200': s.w200[k], 'd200': s.d200[k], 'z': s.z[k],
                'puell': s.puell[k], 'mayer': s.mayer[k], 'power': s.power_at(fit, s.ordinal(k)) if fit else None,
                'rainbow': rainbow_band(date.fromisoformat(s.dates[k]), s.p[k]),
                'halving': _iso(c.halving), 'halving_est': c.halving_est, 'height': chain.get('height'),
                'next_halving_height': ((chain.get('height') or 0) // EPOCH + 1) * EPOCH if chain.get('height') else None},
        'questions': questions,
        'checkpoints': _checkpoints(s, cyc, c, crowd),
        'signals': {'bottom': bsig, 'top': tsig},
        'mining': _mining(s, chain, k),
        'weeks200': _weeks_200(s, k),
        'cycles': cycles,
        'halvings': HALVINGS,
        'power': {'a': fit[0], 'b': fit[1]} if fit else None,
        'rainbow': {'lines': RAINBOW, 'names': RAINBOW_NAMES, 'zero': RAINBOW_ZERO.isoformat(), 'k': -19.463},
        'elections': [d.isoformat() for d in elections(2012, 2032)],
        'midterms': [d.isoformat() for d in elections(2014, 2030, midterm=True)],
        'families': FAMILIES,
        'series': _series_out(s, folder),
        'sentiment': _sentiment(folder),
        'treasury': _treasury(folder, s, k, levels),
    }


# ---- bottom and top eras: windows the price is tracked through once it enters them ----
def _era_track(window, samples, as_of, side='bottom'):
    """Replay quotes and closes in timestamp order, including late-arriving closes. Daily closes and spot quotes decide
    when price enters and leaves the window; a trade (an hourly candle's low or high) only counts toward the era's low
    or high, so one quick dip through the floor does not end the era. The best daily close is kept too ('close')."""
    better = (lambda a, b: a > b) if side == 'top' else (lambda a, b: a < b)
    entered = exited = extreme = provisional = close = None
    expiry = (date.fromisoformat(window['end']) + timedelta(days=1)).isoformat() + 'T00:00:00'
    for at, price, source in sorted(samples):
        day = at[:10]
        if day > as_of or day < window['start'] or not price or not math.isfinite(price) or price <= 0:
            continue
        reading = {'date': day, 'price': price, 'source': source, 'at': at}
        inside = day <= window['end'] and window['lo'] <= price <= window['hi']
        if source == 'trade':
            if entered is not None:
                if exited is None and (extreme is None or better(price, extreme['price'])):
                    extreme = reading
                elif exited is not None and better(price, provisional['price']):
                    provisional = reading
            continue
        if entered is not None and source == 'close' and (close is None or better(price, close['price'])):
            close = reading
        if entered is None:
            if not inside:
                continue
            entered = at
            if source == 'close':
                close = reading
        if exited is None:
            if inside:
                if extreme is None or better(price, extreme['price']):
                    extreme = reading
                continue
            exited, provisional = min(at, expiry), extreme
        if better(price, provisional['price']):
            provisional = reading
    if entered and not exited and as_of > window['end']:
        exited = expiry
        provisional = extreme
    return {'window': window, 'entered': entered, 'exited': exited,
            ('high' if side == 'top' else 'low'): extreme, side: provisional, 'close': close}


def _era_scan(data, saved, closes, window, first, cutoff, side):
    if data['spot'] and data.get('spot_at'):
        at = datetime.fromtimestamp(data['spot_at'], timezone.utc).isoformat(timespec='microseconds')[:26]
        if first <= at[:10] < cutoff:
            saved['quotes'][at] = data['price']
    samples = [(day + 'T23:59:59.999999', row[0], 'close') for day, row in closes.items()
               if first <= day < cutoff and day <= data['cm_last']]
    samples.extend((at, price, 'spot') for at, price in saved['quotes'].items() if first <= at[:10] < cutoff)
    k = 1 if side == 'top' else 0                  # an hour's highest trade for a top, its lowest for a bottom
    samples.extend((hour + ':59:59.999998', row[k], 'trade') for hour, row in (data.get('_candles') or {}).items() if first <= hour[:10] < cutoff)
    return _era_track(window, samples, data['as_of'], side)


def _bottom_era(data, folder, closes):
    peak = data['now']['top']
    if not peak:
        return None
    saved = _load(folder, 'bottom-era', {}) or {}
    if saved.get('peak') != peak:
        saved = {'peak': peak, 'quotes': {}}
    window = saved.get('window')
    if not window:
        price = data['questions']['bottom_price']['crowd']
        dates = data['questions']['bottom_date']['crowd']
        if not price or not dates or data['now']['bottom_set']:
            return None
        window = dict(start=dates['lo'], end=dates['hi'], lo=price['lo'], hi=price['hi'])
    next_halving = next((h for h in data['halvings'] if h > peak), '9999-12-31')
    result = _era_scan(data, saved, closes, window, max(peak, window['start']), next_halving, 'bottom')
    if result['entered']:
        saved['window'] = window            # new hourly estimates cannot move an era price has already entered
        if 'set' not in saved:              # the day the window was locked and the price then: the call, for the record
            saved['set'], saved['set_price'] = data['as_of'][:10], data['price']
    result['set'], result['set_price'] = saved.get('set'), saved.get('set_price')
    _save(folder, 'bottom-era', saved)
    return result


def _top_eras(data, folder, closes):
    """Each following top, tracked across its halving and the forecast rollover."""
    records = _load(folder, 'top-eras', {}) or {}
    peak = data['now']['top']
    # a revised peak date within the same halving cycle still forecasts the same next top
    key = next((c['halving'] for c in data['cycles'] if c['top'] == peak), peak)
    price = data['questions']['top_price']['crowd']
    dates = data['questions']['top_date']['crowd']
    if key and price and dates:
        current = records.setdefault(key, {'quotes': {}})
        if not current.get('locked'):
            current['window'] = dict(start=dates['lo'], end=dates['hi'], lo=price['lo'], hi=price['hi'])
    active, history = None, []
    for cycle, record in sorted(records.items()):
        window = record['window']
        # follow highs through the forecast peak's own cycle, its recovery after the halving between included;
        # the record freezes at the halving after it
        cutoff = next((h for h in data['halvings'] if h > window['end']), '9999-12-31')
        result = _era_scan(data, record, closes, window, window['start'], cutoff, 'top')
        if result['entered']:
            record['locked'] = True
        if cycle == key:
            active = result
        elif result['entered']:
            history.append(result)
    _save(folder, 'top-eras', records)
    return active, history


def eras(data, folder):
    """Add bottom_era, top_era and past_top_eras to analyze()'s result. Run it once per refresh, after analyze(): each run
    records the spot quote it sees."""
    closes = _load(folder, 'cm', {}) or {}
    data['_candles'] = _load(folder, 'candles', {}) or {}
    data['bottom_era'] = _bottom_era(data, folder, closes)
    data['top_era'], data['past_top_eras'] = _top_eras(data, folder, closes)
    data.pop('_candles')
    return data
