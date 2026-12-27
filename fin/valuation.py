"""Is the market expensive? Price/earnings of the S&P 500 and the Nasdaq-100 over time, judged against their own
history, plus the Shiller P/E and the earnings yield against the 10-year Treasury.

Sources (refreshed daily, no keys):
- S&P 500 P/E (trailing twelve-month reported earnings, monthly since 1871) and Shiller P/E (CAPE, ten-year average
  real earnings) from multpl.com, whose tables come from S&P and Robert Shiller's data.
- Nasdaq-100 P/E (from the QQQ fund, monthly since 1990) from worldperatio.com.
- 10-year Treasury yield (^TNX) from Yahoo.

Verdict, the same bands worldperatio uses: within 1 standard deviation of the typical level = fair; 1 to 2 above =
overvalued; more than 2 above = strongly overvalued; and the same below for undervalued. The typical level is the
median and the spread is 1.4826 x the median absolute deviation (equal to the mean and standard deviation for normal
data), because trailing P/E jumps when earnings collapse (S&P 500: 123 in May 2009) and one such stretch would drag
a plain average around for twenty years.

Two tables. valuation is what the sites show now, for the Market page: they revise it, and they rewrite the running
month's row every day under the date of the 1st. pe_obs is what was read and when, for the Doom and Euphoria scores
(observations()): a finished month's reading, or the reading a site showed at one moment with the index's price then. A
row there is never changed, so a past score isn't either.
"""
import math
import re
import time
import urllib.request
from datetime import date, datetime, timezone

from . import market

UA = {'User-Agent': 'Mozilla/5.0'}
SERIES = {
    'sp500_pe': {'name': 'S&P 500 P/E', 'short': 'S&P 500', 'source': 'multpl.com (S&P, Shiller data)',
                 'url': 'https://www.multpl.com/s-p-500-pe-ratio/table/by-month'},
    'ndx_pe': {'name': 'Nasdaq-100 P/E', 'short': 'Nasdaq-100', 'source': 'worldperatio.com (QQQ)',
               'url': 'https://worldperatio.com/index/nasdaq-100/'},
    'cape': {'name': 'Shiller P/E (CAPE)', 'short': 'Shiller CAPE', 'source': 'multpl.com (Robert Shiller)',
             'url': 'https://www.multpl.com/shiller-pe/table/by-month'},
}
WINDOWS = (10, 20, 0)          # years; 0 = all history
INDEX = {'sp500_pe': '^GSPC', 'ndx_pe': '^NDX'}      # the P/Es the scores read, and the index each one moves with


def _get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40).read().decode('utf-8', 'replace')


def _multpl(url):
    html = _get(url)
    out = []
    for d, v in re.findall(r'<td>([A-Z][a-z]{2} \d{1,2}, \d{4})</td>\s*<td>\s*(?:&#x2002;|<abbr[^>]*>[^<]*</abbr>)?\s*([\d.]+)', html):
        out.append((datetime.strptime(d, '%b %d, %Y').date().isoformat(), float(v)))
    return sorted(out)


def _worldperatio(url):
    html = _get(url)
    m = re.search(r'detailPE_data\s*=\s*\[(.*?)\];', html, re.S)
    if not m:
        return []
    out = []
    for y, mo, d, v in re.findall(r'Date\.UTC\((\d{4}),\s*(\d{1,2}),\s*(\d{1,2})\)\s*,\s*([\d.]+)', m.group(1)):
        out.append((date(int(y), int(mo) + 1, int(d)).isoformat(), float(v)))   # JavaScript months start at 0
    cur = re.search(r'Current P/E \(\s*([\d.]+)\s*\)', re.sub(r'<[^>]+>', ' ', html))
    if cur and out:
        out.append((market.today().isoformat(), float(cur.group(1))))
    return sorted(dict(out).items())


def _note(db, key, rows, at, quote=None, history=False):
    """Add one visit's P/Es to pe_obs. rows: [(day, value)] as the site dates them, with the reading it shows now last.
    A month goes in once, under its month, when the site shows a later one (until then its row can still move); `at` is
    when it was read, or None for the months that were already history the first time (history). The reading shown now
    goes in with its moment and the index's price then (quote); one that repeats the last says nothing new, so it is left
    out and the older price stays its base."""
    month = max((d[:7] for d, _ in rows if d[8:] == '01'), default='')
    db.many('INSERT OR IGNORE INTO pe_obs(series, key, value, at) VALUES(?,?,?,?)',
            [(key, d[:7], v, None if history else at) for d, v in rows if d[8:] == '01' and d[:7] < month])
    if history:
        return
    v = rows[-1][1]
    last = db.one('SELECT value FROM pe_obs WHERE series=? AND price_at IS NOT NULL ORDER BY at DESC LIMIT 1', (key,))
    if not last or last['value'] != v:
        q = quote or {}
        db.x('INSERT OR IGNORE INTO pe_obs(series, key, value, at, price, price_at) VALUES(?,?,?,?,?,?)',
             (key, datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), v, at, q.get('regularMarketPrice'), q.get('regularMarketTime') or at))


def observations(db):
    """Every kept P/E the scores read: {series: [{key, value, at, price, price_at}]}. The first time, the rows from before
    pe_obs are taken over: finished months as history, and each reading dated to a day as read after that day's close
    (its hour was not kept)."""
    db.x('CREATE TABLE IF NOT EXISTS pe_obs(series TEXT NOT NULL, key TEXT NOT NULL, value REAL NOT NULL, at INTEGER, price REAL, '
         'price_at INTEGER, PRIMARY KEY(series, key)) WITHOUT ROWID')
    out = {}
    for key in INDEX:
        obs = db.q('SELECT key, value, at, price, price_at FROM pe_obs WHERE series=? ORDER BY key', (key,))
        if not obs and db.one("SELECT 1 AS x FROM sqlite_master WHERE name='valuation'"):
            rows = [(r['d'], r['value']) for r in db.q('SELECT d, value FROM valuation WHERE series=? ORDER BY d', (key,))]
            if rows:
                _note(db, key, rows, None, history=True)
                for d, v in rows:
                    if d[8:] != '01':
                        _note(db, key, [(d, v)], int(datetime.fromisoformat(d + 'T22:00:00+00:00').timestamp()))
                obs = db.q('SELECT key, value, at, price, price_at FROM pe_obs WHERE series=? ORDER BY key', (key,))
        out[key] = obs
    return out


def refresh(db, yahoo=None, log=print):
    db.x('CREATE TABLE IF NOT EXISTS valuation(series TEXT NOT NULL, d TEXT NOT NULL, value REAL NOT NULL, '
         'PRIMARY KEY(series, d)) WITHOUT ROWID')
    had, quotes = observations(db), {}
    try:
        quotes = yahoo.quotes(list(INDEX.values())) if yahoo else {}
    except Exception as e:                               # its close that day stands in for the price
        log(f'valuation index prices: {e}')
    n = 0
    for key, meta in SERIES.items():
        try:
            rows = _worldperatio(meta['url']) if 'worldperatio' in meta['url'] else _multpl(meta['url'])
        except Exception as e:
            log(f'valuation {key}: {e}')
            continue
        if len(rows) < 24:
            log(f'valuation {key}: only {len(rows)} rows, kept the old data')
            continue
        # one point per month for history, plus the newest reading
        db.many('INSERT OR REPLACE INTO valuation(series, d, value) VALUES(?,?,?)', [(key, d, v) for d, v in rows])
        if key in INDEX:
            if not had[key]:
                _note(db, key, rows, None, history=True)
            _note(db, key, rows, int(time.time()), quotes.get(INDEX[key]))
        n += len(rows)
    return n


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2) if n else None


def _stats(vals):
    """Robust center and spread: median and 1.4826 x median absolute deviation."""
    if len(vals) < 12:
        return None, None
    med = _median(vals)
    mad = _median([abs(v - med) for v in vals])
    return med, 1.4826 * mad if mad else None


def verdict(z):
    if z is None:
        return 'Not enough history'
    if z > 2:
        return 'Strongly overvalued'
    if z > 1:
        return 'Overvalued'
    if z >= -1:
        return 'Fair value'
    if z >= -2:
        return 'Undervalued'
    return 'Strongly undervalued'


def summary(db, quotes=None):
    try:
        rows = db.q('SELECT series, d, value FROM valuation ORDER BY series, d')
    except Exception:
        rows = []
    by = {}
    for r in rows:
        by.setdefault(r['series'], []).append((r['d'], r['value']))
    out = {'series': {}, 'sources': {k: v['source'] for k, v in SERIES.items()}}
    today = market.today()
    for key, pts in by.items():
        meta = SERIES.get(key, {'name': key, 'short': key})
        monthly = {}
        for d, v in pts:
            monthly[d[:7]] = (d, v)                   # latest reading in each month
        hist = [monthly[k] for k in sorted(monthly)]
        cur_d, cur = pts[-1]
        windows = {}
        for yrs in WINDOWS:
            start = f'{today.year - yrs}-{today.month:02d}' if yrs else '0000'
            vals = [v for d, v in hist if d[:7] >= start and d != cur_d]
            mean, sd = _stats(vals)
            z = (cur - mean) / sd if sd else None
            pct = sum(1 for v in vals if v < cur) / len(vals) if vals else None
            windows[str(yrs or 'all')] = {'years': yrs, 'mean': mean, 'sd': sd, 'z': z, 'percentile': pct,
                                          'verdict': verdict(z), 'from': next((d for d, _ in hist if d[:7] >= start), None),
                                          'months': len(vals)}
        out['series'][key] = {'name': meta['name'], 'short': meta['short'], 'current': cur, 'date': cur_d,
                              'history': hist, 'windows': windows, 'first': hist[0][0] if hist else None}
    # earnings yield vs the 10-year Treasury
    tnx = ((quotes or {}).get('^TNX') or {}).get('regularMarketPrice')
    sp = out['series'].get('sp500_pe')
    if sp and tnx:
        ey = 100.0 / sp['current']
        out['yield_gap'] = {'earnings_yield': ey, 'treasury': tnx, 'gap': ey - tnx}
    # the headline: average of all three readings against their own last 20 years
    zs = [out['series'][k]['windows']['20']['z'] for k in ('sp500_pe', 'ndx_pe', 'cape')
          if k in out['series'] and out['series'][k]['windows']['20']['z'] is not None]
    z = sum(zs) / len(zs) if zs else None
    lean = None
    if z is not None and -1 <= z <= 1:
        lean = 'leaning expensive' if z > 0.5 else 'leaning cheap' if z < -0.5 else None
    out['overall'] = {'z': z, 'verdict': verdict(z) if zs else None, 'lean': lean, 'count': len(zs)}
    return out
