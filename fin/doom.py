"""Doom score: how hard fear is pressing on prices, 0 to 100, scored the same way for every trading day since 2010 so
today can be lined up against past bottoms (April 8, 2025 and others).

Fourteen readings in four groups. Each becomes 0-100, where 100 is the most fear: readings already on a 0-100
fear/greed scale are flipped (100 - score); the rest are ranked against every earlier trading day of their own history
since January 2, 1990 (a VIX higher than on 95% of those days scores 95), once there are 252 of them. No day is scored
with anything that came after it, so a past score never changes, and a closed cycle keeps the class it was stored with
(_keep). The panel that lines today up with past bottoms ranks them all against one fixed set instead, 2010 to the end
of last year; it never sets a cycle or an era.
- Fear (40%): CNN Fear & Greed; VIX; VIX against the 3-month VIX (above 1 means protection for the next month costs
  more than for the next three, which happens in panics); put/call ratio and junk bond spread (both from CNN's feed).
- Price damage (30%): S&P 500 and Nasdaq-100 drop from their 52-week highs; S&P 500 against its 200-day average;
  S&P 500 one-month return.
- Valuation (15%): S&P 500 and Nasdaq-100 P/E against their own 10-year median. The daily P/E is the newest reading
  known by that day's close, moved with the index since the price it was made on (_pe_ratio), so it is an estimate; the
  median is over the 120 finished months before.
- Crypto (15%): Crypto Fear & Greed from alternative.me and from CoinMarketCap, and Bitcoin's drop from its 52-week
  high.
A group with nothing on a day (CNN's feed starts in 2021) is left out that day and the others are reweighted.

Beside it stands Buyability (buyability()): how far the S&P 500 is under its 52-week closing high, 0 to 100, with no
fear in it. Doom ranks how unusual today is; Buyability says how big the fall really is.

Sources, no keys: Yahoo daily bars (^VIX, ^VIX3M, ^GSPC, ^NDX since 2009, BTC-USD since September 2014), CoinMetrics
for Bitcoin from July 2010 to there, CNN's Fear & Greed data feed
(since January 2021; it answers 418 to a bare user agent), alternative.me (since 2018), CoinMarketCap's fear and greed
(since mid-2023, the feed its own site draws from), and the valuation table
(multpl.com S&P 500 P/E, worldperatio.com Nasdaq-100 P/E, both monthly).
"""
import bisect
import json
import time
import urllib.parse
import urllib.request
from collections import deque
from datetime import date, datetime, timedelta, timezone

from . import market, valuation
from .intraday import _et

YAHOO = {'vix': '^VIX', 'vix3m': '^VIX3M', 'spx': '^GSPC', 'ndx': '^NDX', 'btc': 'BTC-USD'}
SPTR = '^SP500TR'                                           # the S&P 500 with dividends, daily closes only
CNN = 'https://production.dataviz.cnn.io/index/fearandgreed/graphdata/{}'
CNN_UA = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) '
                        'Chrome/124.0 Safari/537.36', 'Accept': '*/*', 'Referer': 'https://edition.cnn.com/',
          'Origin': 'https://edition.cnn.com'}
CRYPTO_FG = 'https://api.alternative.me/fng/?limit={}&format=json'
CMC_FG = 'https://api.coinmarketcap.com/data-api/v3/fear-greed/chart?start={}&end={}'
SCORE_FROM = '2010-01-01'                                   # the first day shown
RANK_FROM, RANK_MIN = '1990-01-02', 252                     # a reading is ranked against its earlier days since, once it has this many
# the scoring a stored cycle was judged with: 1 ranked every day against all days since 2010, later ones too; 2 ranked it
# against earlier days, but dated each month's P/E to the 1st, took 100 earlier days and had Bitcoin from 2014; 3 is the above
SCORING = 3
REBUILT = 3                                                 # cycles stored under a scoring before this one are worked out again, once (_keep)
# the older closes (refresh_old): the ranking is whole once each of these starts by its date
COINMETRICS = ('https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc&frequency=1d&page_size=10000'
               '&metrics=PriceUSD&start_time=2010-07-18&end_time={}')
BTC_FROM = '2014-09-17'                                      # Yahoo's first Bitcoin close
OLD_BY = {'spx': '1986-01-01', 'ndx': '1986-06-01', 'vix': '1990-02-01', 'vix3m': '2007-01-01', 'btc': '2010-08-01'}

GROUPS = [('fear', 'Fear', 0.40), ('damage', 'Price damage', 0.30), ('value', 'Valuation', 0.15), ('crypto', 'Crypto', 0.15)]
# key, group, name, how it scores ('flip' = 100 - value, 'high' = higher is more fear, 'low' = lower is more fear), unit
COMPONENTS = [
    ('fg', 'fear', 'CNN Fear & Greed', 'flip', 'index'),
    ('vix', 'fear', 'VIX (expected S&P 500 swings)', 'high', 'level'),
    ('vix_ratio', 'fear', 'VIX vs 3-month VIX', 'high', 'ratio'),
    ('pc', 'fear', 'Put/call ratio (5-day)', 'high', 'ratio'),
    ('junk', 'fear', 'Junk bond spread', 'high', 'pctpt'),
    ('spx_dd', 'damage', 'S&P 500 from 52-week high', 'low', 'pct'),
    ('ndx_dd', 'damage', 'Nasdaq-100 from 52-week high', 'low', 'pct'),
    ('spx_200', 'damage', 'S&P 500 vs 200-day average', 'low', 'pct'),
    ('spx_1m', 'damage', 'S&P 500 one-month return', 'low', 'pct'),
    ('spx_pe', 'value', 'S&P 500 P/E vs its 10-year median', 'low', 'pe'),
    ('ndx_pe', 'value', 'Nasdaq-100 P/E vs its 10-year median', 'low', 'pe'),
    ('cfg', 'crypto', 'Crypto Fear & Greed (alternative.me)', 'flip', 'index'),
    ('cmc_fg', 'crypto', 'Crypto Fear & Greed (CoinMarketCap)', 'flip', 'index'),
    ('btc_dd', 'crypto', 'Bitcoin from 52-week high', 'low', 'pct'),
]
# recent bottoms to compare against (dates checked against the price data and the news of each day)
MARKS = [
    {'key': 'tariff', 'label': 'Tariff bottom', 'from': '2025-04-08', 'to': '2025-04-08',
     'note': 'Lowest close after the April 2 "Liberation Day" tariffs, 19% under the S&P 500\'s high; the 90-day pause came the next day.'},
    {'key': 'btc', 'label': 'Bitcoin crash low', 'from': '2026-02-05', 'to': '2026-02-05',
     'note': 'Bitcoin closed at $62,700, down 30% in a week from $89,200 on January 28.'},
    {'key': 'iran', 'label': 'Iran war oil shock', 'from': '2026-03-30', 'to': '2026-03-30',
     'note': 'The war began with US and Israeli strikes on February 28; on March 30 it widened, US crude closed above $100 for '
             'the first time since, and the S&P 500 and Nasdaq-100 made their lowest closes of 2026.'},
]
# names for the fearful stretches since 2010, matched by the date the score peaked
EVENTS = [
    ('2010-05-01', '2010-07-10', 'Flash Crash, Greek debt crisis'),
    ('2010-11-05', '2010-11-30', 'Irish bailout'),
    ('2011-03-01', '2011-03-25', 'Japan earthquake'),
    ('2011-07-25', '2011-10-10', 'US credit downgrade'),
    ('2012-05-01', '2012-06-30', 'Euro debt crisis'),
    ('2012-11-01', '2012-12-31', 'Fiscal cliff'),
    ('2013-05-20', '2013-07-10', 'Taper tantrum'),
    ('2013-09-25', '2013-10-17', 'Government shutdown, debt ceiling'),
    ('2014-01-20', '2014-02-10', 'Emerging markets selloff'),
    ('2014-10-01', '2014-10-31', 'Growth scare, Ebola fears'),
    ('2014-12-01', '2014-12-20', 'Oil crash, ruble crisis'),
    ('2015-08-10', '2015-09-30', 'China devaluation crash'),
    ('2016-01-01', '2016-02-29', 'Oil crash, China slowdown'),
    ('2016-06-23', '2016-07-08', 'Brexit vote'),
    ('2018-02-01', '2018-02-28', 'Volmageddon (VIX spike)'),
    ('2018-10-01', '2018-12-31', 'Fed hikes and trade war (Christmas Eve low)'),
    ('2019-05-01', '2019-06-10', 'Trade war escalation'),
    ('2019-08-01', '2019-08-31', 'Trade war, yield curve inversion'),
    ('2020-02-20', '2020-04-30', 'COVID crash'),
    ('2022-01-01', '2022-03-31', 'Fed hikes begin, Russia invades Ukraine'),
    ('2022-04-01', '2022-10-31', '2022 inflation bear market'),
    ('2023-03-08', '2023-03-31', 'Regional bank failures (SVB)'),
    ('2023-09-20', '2023-10-31', 'Bond yields hit 5%'),
    ('2024-07-25', '2024-08-15', 'Yen carry trade unwind'),
    ('2025-02-20', '2025-04-30', 'Tariff crash'),
    ('2026-01-26', '2026-02-27', 'Bitcoin crash'),
    ('2026-02-28', '2026-04-30', 'Iran war oil shock'),
]


def event_name(d):
    return next((name for lo, hi, name in EVENTS if lo <= d <= hi), None) if d else None


BANDS = [(80, 'Panic'), (60, 'Very fearful'), (40, 'Fearful'), (20, 'Uneasy'), (0, 'Calm')]


def label(score):
    return next(name for lo, name in BANDS if score >= lo) if score is not None else None


def show(score):
    """A score as a whole number, except one just under 80: 79.8 stays 79.8, since 80 would read as an era."""
    return f'{int(score * 10) / 10:.1f}' if 79.5 <= score < 80 else f'{score:.0f}'


# ---- data ---------------------------------------------------------------------------------------------------------
def _store(db, series, rows):
    db.many('INSERT OR REPLACE INTO macro_daily(series, d, value) VALUES(?,?,?)',
            [(series, d, v) for d, v in rows if v is not None])


def _last(db, series):
    r = db.one('SELECT MAX(d) AS d FROM macro_daily WHERE series=?', (series,))
    return r['d'] if r else None


def early_bitcoin(before):
    """Bitcoin's daily closes (UTC) from July 18, 2010 to the day before `before`, from CoinMetrics: [(day, price)]."""
    d = json.loads(urllib.request.urlopen(urllib.request.Request(COINMETRICS.format(before), headers={'User-Agent': 'Mozilla/5.0'}), timeout=60).read())
    return sorted((r['time'][:10], float(r['PriceUSD'])) for r in d.get('data') or [] if r.get('PriceUSD') and r['time'][:10] < before)


def refresh_old(db, yahoo, log=print):
    """The S&P 500, Nasdaq-100, VIX and 3-month VIX before 2009 (2009 on is kept by refresh), and Bitcoin from July 2010
    to where Yahoo's prices start, each fetched once. The Doom and Euphoria scores rank every day against the days before
    it, back to 1990."""
    for key, sym in (('spx_old', '^GSPC'), ('ndx_old', '^NDX'), ('vix_old', '^VIX'), ('vix3m_old', '^VIX3M')):
        if db.one('SELECT d FROM macro_daily WHERE series=? LIMIT 1', (key,)):
            continue
        try:
            bars = yahoo.history(sym, '1985-01-01')['bars']
            db.many('INSERT OR REPLACE INTO macro_daily(series, d, value) VALUES(?,?,?)',
                    [(key, d, c) for d, c, _ in bars if d < '2009-01-02' and c])
        except Exception as e:
            log(f'doom older {sym}: {e}')
    if not db.one("SELECT d FROM macro_daily WHERE series='btc_old' LIMIT 1"):
        try:
            db.many('INSERT OR REPLACE INTO macro_daily(series, d, value) VALUES(?,?,?)', [('btc_old', d, p) for d, p in early_bitcoin(BTC_FROM)])
        except Exception as e:
            log(f'doom older Bitcoin: {e}')


def refresh(db, yahoo, log=print):
    """Bring every series up to date (only the last few weeks once the history is stored). When every source answered, the
    time is kept (doom_fresh): what makes the day's closing score final (final_day)."""
    began, missed = int(time.time()), []
    db.x('CREATE TABLE IF NOT EXISTS macro_daily(series TEXT NOT NULL, d TEXT NOT NULL, value REAL NOT NULL, '
         'PRIMARY KEY(series, d)) WITHOUT ROWID')
    n = 0
    for key, sym in {**YAHOO, 'sptr': SPTR}.items():
        last = _last(db, key)
        start = (date.fromisoformat(last) - timedelta(days=14)).isoformat() if last else '2009-01-01'
        try:
            bars = yahoo.history(sym, start)['bars']
            _store(db, key, [(d, c) for d, c, _ in bars])
            n += len(bars)
        except Exception as e:
            log(f'doom {sym}: {e}')
            missed.append(sym)
    last = _last(db, 'fg')
    start = (date.fromisoformat(last) - timedelta(days=21)).isoformat() if last else '2021-01-04'
    try:
        d = json.loads(urllib.request.urlopen(urllib.request.Request(CNN.format(start), headers=CNN_UA), timeout=30).read())
        for series, key in (('fg', 'fear_and_greed_historical'), ('pc', 'put_call_options'), ('junk', 'junk_bond_demand')):
            pts = (d.get(key) or {}).get('data') or []
            _store(db, series, [(datetime.fromtimestamp(p['x'] / 1000, timezone.utc).date().isoformat(), p.get('y')) for p in pts])
            n += len(pts)
        now = d.get('fear_and_greed') or {}
        if now.get('score') is not None and now.get('timestamp'):
            _store(db, 'fg', [(now['timestamp'][:10], now['score'])])
    except Exception as e:
        log(f'doom cnn: {e}')
        missed.append('cnn')
    try:
        limit = 0 if not _last(db, 'cfg') else 30
        d = json.loads(urllib.request.urlopen(urllib.request.Request(CRYPTO_FG.format(limit), headers={'User-Agent': 'Mozilla/5.0'}),
                                              timeout=30).read())
        pts = d.get('data') or []
        _store(db, 'cfg', [(datetime.fromtimestamp(int(p['timestamp']), timezone.utc).date().isoformat(), float(p['value'])) for p in pts])
        n += len(pts)
    except Exception as e:
        log(f'doom crypto fear: {e}')
        missed.append('crypto')
    try:
        last = _last(db, 'cmc_fg')
        start = datetime(2023, 1, 1, tzinfo=timezone.utc) if not last else datetime.fromisoformat(last).replace(tzinfo=timezone.utc) - timedelta(days=5)
        d = json.loads(urllib.request.urlopen(urllib.request.Request(CMC_FG.format(int(start.timestamp()), int(time.time())),
                                                                     headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'}), timeout=30).read())
        pts = sorted(((d.get('data') or {}).get('dataList')) or [], key=lambda p: int(p['timestamp']))
        _store(db, 'cmc_fg', [(datetime.fromtimestamp(int(p['timestamp']), timezone.utc).date().isoformat(), float(p['score']))
                              for p in pts if p.get('score') is not None])
        n += len(pts)
    except Exception as e:
        log(f'doom cmc fear: {e}')
        missed.append('cmc')
    if not missed:
        db.set_setting('doom_fresh', began)
    return n


FINAL = 20 * 60 + 5                                         # 8:05 PM Eastern: Bitcoin's day and CNN's readings are over by then


def final_day(db, days):
    """The last day whose closing score is final: today once every source was read after FINAL, else the session before it
    (a day with a later session behind it no longer moves)."""
    at = db.setting('doom_fresh')
    if at:
        t = _et(at)
        if (t.date().isoformat(), t.hour * 60 + t.minute) >= (days[-1], FINAL):
            return days[-1]
    return days[-2]


# ---- scoring ------------------------------------------------------------------------------------------------------
def _rolling_max(vals, window):
    out, dq = [], deque()
    for i, v in enumerate(vals):
        while dq and vals[dq[-1]] <= v:
            dq.pop()
        dq.append(i)
        while dq[0] <= i - window:
            dq.popleft()
        out.append(vals[dq[0]])
    return out


def _asof(series_dict):
    """Look up the latest value on or before a date."""
    ds = sorted(series_dict)
    vs = [series_dict[d] for d in ds]

    def f(d, max_age=7):
        i = bisect.bisect_right(ds, d) - 1
        if i < 0 or (date.fromisoformat(d) - date.fromisoformat(ds[i])).days > max_age:
            return None
        return vs[i]
    return f


def _known(at):
    """The first day whose closing score may use something read at this moment: that day before its close, else the next."""
    t = _et(at)
    d = t.date()
    return (d if t.hour * 60 + t.minute < market.close_minute(d) else d + timedelta(days=1)).isoformat()


def _pe_ratio(days, idx, obs, average=False):
    """Daily P/E estimate against its 10-year median, from the kept readings (valuation.observations): (pe, ratio).
    A month's reading holds what the index did in that month: the Nasdaq-100's is on the month's last close, the S&P 500's
    on its average close (average). So it counts from the first session after the month, and from the day it was read when
    that is later. A reading taken live counts from its own moment, on the price of that moment. The estimate for a day
    is the newest reading known by its close, times that day's price over the reading's own.
    The median is over the 120 finished months before, each month's own reading, or the last live one when the month has
    none; a reading in the running month never enters it."""
    closes, at = {}, _asof({d: p for d, p in zip(days, idx) if p})
    for d, p in zip(days, idx):
        if p:
            closes.setdefault(d[:7], []).append(p)
    reads = []                                              # (known from, day it stands for, its month, a month's own reading?, value, price it is on)
    for o in obs or ():
        if o['price_at'] is None:
            m, ps = o['key'], closes.get(o['key'])
            after = f'{int(m[:4]) + int(m[5:]) // 12}-{int(m[5:]) % 12 + 1:02d}-01'
            reads.append((max(after, _known(o['at'])) if o['at'] else after, m + ('-15' if average else '-31'), m, True, o['value'],
                          (sum(ps) / len(ps) if average else ps[-1]) if ps else None))
        else:
            d = _et(o['price_at']).date().isoformat()
            reads.append((_known(o['at']), d, d[:7], False, o['value'], o['price'] or at(d)))
    reads.sort(key=lambda r: r[:2])
    pe, ratio, best, final, k, med, last = [], [], None, {}, 0, None, None
    for d, p in zip(days, idx):
        while k < len(reads) and reads[k][0] <= d:
            _, on, m, own, v, base = r = reads[k]
            k += 1
            if best is None or on >= best[1]:
                best = r
            if own or m not in final or not final[m][0]:
                final[m] = (own, v)
        if not best or not p:
            pe.append(None)
            ratio.append(None)
            continue
        if (d[:7], k) != last:
            last, lo = (d[:7], k), f'{int(d[:4]) - 10}{d[4:7]}'
            window = [v for m, (_, v) in final.items() if lo <= m < d[:7]]
            med = _median(window) if len(window) >= 24 else None
        pe.append(best[4] * p / best[5] if best[5] else best[4])
        ratio.append(pe[-1] / med if med else None)
    return pe, ratio


def _rank(ref, v, how):
    n = len(ref)
    return 100.0 * (bisect.bisect_left(ref, v) if how == 'high' else n - bisect.bisect_right(ref, v)) / n


def _ranked(vals, how, i0):
    """Each day's 0-100 rank among the strictly earlier days from i0 on, once there are RANK_MIN of them."""
    ref, out = [], [None] * len(vals)
    for i in range(i0, len(vals)):
        v = vals[i]
        if v is None:
            continue
        if len(ref) >= RANK_MIN:
            out[i] = _rank(ref, v, how)
        bisect.insort(ref, v)
    return out


def _refs(comps, raw, a, b):
    """Each ranked reading's values on days a to b (b left out), sorted, where there are enough of them."""
    out = {}
    for key, _, _, how, _ in comps:
        ref = sorted(v for v in raw[key][a:b] if v is not None) if how in ('high', 'low') else []
        if len(ref) >= RANK_MIN:
            out[key] = ref
    return out


def _blend(comps, groups, refs, r):
    """The 0-100 total for one set of raw values, each ranked reading against its set in refs."""
    acc = wsum = 0.0
    for g, _, w in groups:
        xs = []
        for key, kg, _, how, _ in comps:
            v = r.get(key)
            if kg != g or v is None:
                continue
            if how in ('flip', 'direct'):
                xs.append(100 - v if how == 'flip' else v)
            elif key in refs:
                xs.append(_rank(refs[key], v, how))
        if xs:
            acc += w * sum(xs) / len(xs)
            wsum += w
    return acc / wsum if wsum else None


def _panel(comps, groups, c):
    """The comparison panel: a function day index -> score against one fixed set, 2010 to the end of last year, and that
    set's dates. For lining days up side by side only."""
    days, a = c['days'], c['first']
    b = bisect.bisect_left(days, days[-1][:4] + '-01-01')
    if b - a < RANK_MIN:
        return (lambda i: None), None
    refs = _refs(comps, c['raw'], a, b)
    return (lambda i: _blend(comps, groups, refs, {k: c['raw'][k][i] for k, *_ in comps})), {'from': days[a], 'to': f'{int(days[-1][:4]) - 1}-12-31'}


def compute(db):
    """Every series aligned on S&P 500 trading days, each component's 0-100 score, the groups and the total."""
    by = {}
    for r in db.q('SELECT series, d, value FROM macro_daily ORDER BY series, d'):
        by.setdefault(r['series'], {})[r['d']] = r['value']
    whole = True
    for k, d0 in OLD_BY.items():                            # the older closes, where they are in
        old = by.pop(k + '_old', None) or {}
        whole = whole and bool(old) and min(old) < d0
        by[k] = {**old, **(by.get(k) or {})}
    spx_d = by.get('spx') or {}
    days = sorted(spx_d)
    if len(days) < 300:
        return None
    spx = [spx_d[d] for d in days]
    ndx_at, vix_at, v3_at = _asof(by.get('ndx', {})), _asof(by.get('vix', {})), _asof(by.get('vix3m', {}))
    ndx = [ndx_at(d) for d in days]
    raw = {k: [None] * len(days) for k, *_ in COMPONENTS}
    hi = _rolling_max(spx, 252)
    ndx_f = [v if v is not None else 0 for v in ndx]
    nhi = _rolling_max(ndx_f, 252)
    run = 0.0
    for i, d in enumerate(days):
        run += spx[i]
        if i >= 200:
            run -= spx[i - 200]
        if i >= 251:
            raw['spx_dd'][i] = spx[i] / hi[i] - 1
            if ndx[i]:
                raw['ndx_dd'][i] = ndx[i] / nhi[i] - 1
        if i >= 199:
            raw['spx_200'][i] = spx[i] / (run / 200) - 1
        if i >= 21:
            raw['spx_1m'][i] = spx[i] / spx[i - 21] - 1
        v, v3 = vix_at(d), v3_at(d)
        raw['vix'][i] = v
        raw['vix_ratio'][i] = v / v3 if v and v3 else None
    for k in ('fg', 'pc', 'junk', 'cfg', 'cmc_fg'):
        f = _asof(by.get(k, {}))
        raw[k] = [f(d, max_age=5) for d in days]
    # Bitcoin trades every day: its 52-week high comes from its own calendar
    btc = by.get('btc') or {}
    bd = sorted(btc)
    bhi = dict(zip(bd, _rolling_max([btc[d] for d in bd], 365)))
    bat = _asof({d: btc[d] / bhi[d] - 1 for i, d in enumerate(bd) if i >= 364})
    raw['btc_dd'] = [bat(d, max_age=4) for d in days]
    obs, pe = valuation.observations(db), {}
    pe['spx'], raw['spx_pe'] = _pe_ratio(days, spx, obs['sp500_pe'], average=True)
    pe['ndx'], raw['ndx_pe'] = _pe_ratio(days, [x or 0 for x in ndx], obs['ndx_pe'])

    first, i0 = bisect.bisect_left(days, SCORE_FROM), bisect.bisect_left(days, RANK_FROM)
    scores = {}
    for key, grp, name, how, unit in COMPONENTS:
        vals = raw[key]
        scores[key] = [100 - v if v is not None else None for v in vals] if how == 'flip' else _ranked(vals, how, i0)
    group_scores = {g: [] for g, _, _ in GROUPS}
    total = []
    for i in range(len(days)):
        acc = wsum = 0.0
        for g, _, w in GROUPS:
            xs = [scores[k][i] for k, kg, *_ in COMPONENTS if kg == g and scores[k][i] is not None]
            s = sum(xs) / len(xs) if xs else None
            group_scores[g].append(s)
            if s is not None:
                acc += w * s
                wsum += w
        total.append(acc / wsum if wsum else None)
    return {'days': days, 'spx': spx, 'ndx': ndx, 'raw': raw, 'scores': scores, 'groups': group_scores, 'total': total,
            'tr': [(by.get('sptr') or {}).get(d) for d in days], 'pe': pe, 'first': first, 'i0': i0, 'btc': (bd, [btc[d] for d in bd]),
            # everything a stored cycle or a stored high needs is in: the old closes and at least some of every reading
            'whole': whole and all(any(v is not None for v in raw[k]) for k, *_ in COMPONENTS)}


def _snapshot(c, i, panel=None):
    return {'panel': panel(i) if panel else None, 'date': c['days'][i], 'score': c['total'][i], 'label': label(c['total'][i]),
            'groups': {g: c['groups'][g][i] for g, _, _ in GROUPS},
            'components': {k: {'raw': c['raw'][k][i], 'score': c['scores'][k][i]} for k, *_ in COMPONENTS},
            'pe': {'spx': c['pe']['spx'][i], 'ndx': c['pe']['ndx'][i]}}


# ---- highest and lowest reading inside each day -------------------------------------------------------------------
# The score above is one reading a day, from closing prices. Inside a day it moves with the S&P 500, the Nasdaq-100,
# the VIX, the 3-month VIX and Bitcoin, so each day also keeps its highest and lowest reading, rebuilt from 5-minute
# prices of those five (regular session; Yahoo keeps about a month of them). CNN's readings and the crypto fear index
# have no intraday history, so they count at the day's own value. A reading the app itself made live also counts, and
# so does one entered by hand (`seen`, for a reading the owner saw on the page before these were kept). src says which:
# 'prices' (rebuilt from 5-minute prices), 'live' (the app's own reading at a refresh) or 'seen'.
def _year_high(spx, i):
    """The highest of the 251 closes before day i: with day i's own price, the 52-week closing high."""
    return max(spx[i - 251:i]) if i >= 251 else None


def _scorer(c, i):
    """A function px -> score for trading day i with live prices swapped in: px has any of spx, ndx, vix, vix3m, btc."""
    days, spx, ndx, raw = c['days'], c['spx'], c['ndx'], c['raw']
    base = {k: raw[k][i] for k, *_ in COMPONENTS}
    refs = _refs(COMPONENTS, raw, c['i0'], i)               # the days before this one, the same set all day long
    hi = _year_high(spx, i)
    run = sum(spx[i - 199:i]) if i >= 199 else None
    nprev = [v for v in ndx[max(0, i - 251):i] if v]
    v3_close = raw['vix'][i] / raw['vix_ratio'][i] if raw['vix'][i] and raw['vix_ratio'][i] else None
    bd, bv = c['btc']
    d0 = (date.fromisoformat(days[i]) - timedelta(days=364)).isoformat()
    lo_i, hi_i = bisect.bisect_left(bd, d0), bisect.bisect_left(bd, days[i])
    bhi = max(bv[lo_i:hi_i]) if hi_i - lo_i >= 300 else None

    def f(px):
        r = dict(base)
        s = px.get('spx')
        if s:
            if hi is not None:
                r['spx_dd'] = s / max(hi, s) - 1
            if run is not None:
                r['spx_200'] = s / ((run + s) / 200) - 1
            if i >= 21:
                r['spx_1m'] = s / spx[i - 21] - 1
            if base['spx_pe'] is not None and spx[i]:
                r['spx_pe'] = base['spx_pe'] * s / spx[i]
        n = px.get('ndx')
        if n and ndx[i]:
            if len(nprev) >= 200:
                r['ndx_dd'] = n / max(max(nprev), n) - 1
            if base['ndx_pe'] is not None:
                r['ndx_pe'] = base['ndx_pe'] * n / ndx[i]
        v, v3 = px.get('vix'), px.get('vix3m') or v3_close
        if v:
            r['vix'] = v
            if v3:
                r['vix_ratio'] = v / v3
        b = px.get('btc')
        if b and bhi:
            r['btc_dd'] = b / max(bhi, b) - 1
        return _blend(COMPONENTS, GROUPS, refs, r)
    return f


def _bars(yahoo, sym):
    """A month of 5-minute closes: [(unix time, close)]."""
    d = yahoo._get(f'https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=1mo&interval=5m&includePrePost=false')
    r = ((d.get('chart') or {}).get('result') or [None])[0] or {}
    cl = (((r.get('indicators') or {}).get('quote') or [{}])[0]).get('close') or []
    return [(t, v) for t, v in zip(r.get('timestamp') or [], cl) if v is not None]


def refresh_hilo(db, yahoo, c=None, log=print):
    """Store each day's highest and lowest reading for the days Yahoo still has 5-minute prices for. Days already
    stored and over are left alone; today is redone each time, and never lowered below what was already seen."""
    _hilo_table(db)
    c = c or compute(db)
    if not c or not c['whole']:                             # stored days are never redone, so not before the scores are whole
        return 0
    days = c['days']
    have = _hilo(db)
    today = days[-1]
    try:
        bars = {k: _bars(yahoo, sym) for k, sym in YAHOO.items()}
    except Exception as e:
        log(f'doom intraday: {e}')
        return 0
    if not bars.get('spx'):
        return 0
    others = {k: ([t for t, _ in v], [x for _, x in v]) for k, v in bars.items() if k != 'spx'}
    by_day = {}
    for t, v in bars['spx']:
        by_day.setdefault(_et(t).date().isoformat(), []).append((t, v))
    n = 0
    for d, pts in sorted(by_day.items()):
        if d not in days or (d in have and d != today):
            continue
        i = days.index(d)
        f = _scorer(c, i)
        path = []
        for t, v in pts:
            px = {'spx': v}
            for k, (ts, vs) in others.items():
                j = bisect.bisect_right(ts, t) - 1
                if j >= 0 and t - ts[j] <= 3600:               # the latest price within the hour before
                    px[k] = vs[j]
            s = f(px)
            if s is not None:
                path.append((s, t, 'prices'))
        if c['total'][i] is not None:                           # the day's own reading (the close, or right now)
            path.append((c['total'][i], int(time.time()) if d == today else pts[-1][0], 'live' if d == today else 'prices'))
        if not path:
            continue
        hi, lo = max(path), min(path)
        old = have.get(d)
        if old and old['hi'] >= hi[0]:
            hi = (old['hi'], old['hi_at'], old['src'])
        if old and old['lo'] <= lo[0]:
            lo = (old['lo'], old['lo_at'])
        db.x('INSERT OR REPLACE INTO doom_hilo3(d, hi, hi_at, lo, lo_at, src) VALUES(?,?,?,?,?,?)', (d, hi[0], hi[1], lo[0], lo[1], hi[2]))
        n += 1
    return n


# doom_hilo3 holds readings on the scoring above; doom_hilo keeps the ones made on the first scoring, as they were read (the
# second one's, doom_hilo2, were only kept for days and are not shown)
def _hilo_table(db):
    db.x('CREATE TABLE IF NOT EXISTS doom_hilo3(d TEXT PRIMARY KEY, hi REAL NOT NULL, hi_at INTEGER, lo REAL NOT NULL, '
         "lo_at INTEGER, src TEXT NOT NULL DEFAULT 'prices')")


def _hilo(db, table='doom_hilo3'):
    try:
        return {r['d']: dict(r) for r in db.q(f'SELECT d, hi, hi_at, lo, lo_at, src FROM {table}')}
    except Exception:
        return {}


def seen(db, d, score):
    """Record a reading the owner saw on the page on day d (kept only if it is the highest for that day)."""
    _hilo_table(db)
    old = _hilo(db).get(d)
    if old and old['hi'] >= score:
        return False
    lo = old or {'lo': score, 'lo_at': None}
    db.x('INSERT OR REPLACE INTO doom_hilo3(d, hi, hi_at, lo, lo_at, src) VALUES(?,?,?,?,?,?)', (d, float(score), None, lo['lo'], lo['lo_at'], 'seen'))
    return True


def _first_reached(c, level, gap=40):
    """The days the score first reached `level` after at least `gap` trading days below it."""
    out, below = [], gap
    for i in range(c['first'], len(c['days'])):
        s = c['total'][i]
        if s is None:
            continue
        if s >= level and below >= gap:
            out.append(i)
        below = 0 if s >= level else below + 1
    return out


# What the S&P 500 did after a day: bought at the next close, the deepest fall in six months from closes, returns after
# three months and a year with dividends (the S&P 500 total return index).
Q, HALF, YEAR, FEW = 63, 126, 252, 10


def _fall(c, i):
    e = c['spx'][i + 1:i + 2 + HALF]
    return min(e) / e[0] - 1


def _ret(c, i, h):
    a, b = (c['tr'][i + 1], c['tr'][i + 1 + h]) if i + 1 + h < len(c['tr']) else (None, None)
    return b / a - 1 if a and b else None


def _apart(ix, h):
    """The first of these days, and each later one once the window of the last one kept (h sessions) has ended."""
    out = []
    for i in ix:
        if not out or i - out[-1] >= h:
            out.append(i)
    return out


def _after(c, ix, apart=True):
    """What followed these days, with overlapping windows left out for each length of time (apart). Under ten events
    only the counts: the medians stay None."""
    n = len(c['days'])
    sets = {h: [i for i in ix if i + 1 + h < n and (h == HALF or _ret(c, i, h) is not None)] for h in (Q, HALF, YEAR)}
    if apart:
        sets = {h: _apart(v, h) for h, v in sets.items()}
    fell = [_fall(c, i) for i in sets[HALF]]
    r3, r12 = ([_ret(c, i, h) for i in sets[h]] for h in (Q, YEAR))
    worst = min(range(len(fell)), key=lambda k: fell[k]) if fell else None
    med = lambda xs: _median(xs) if len(xs) >= FEW else None
    return {'n_6m': len(fell), 'fell5': sum(x <= -0.05 for x in fell), 'fell10': sum(x <= -0.10 for x in fell), 'median_fall': med(fell),
            'worst_fall': fell[worst] if fell else None, 'worst_date': c['days'][sets[HALF][worst]] if fell else None,
            'n_3m': len(r3), 'median_3m': med(r3), 'n_12m': len(r12), 'up_12m': sum(x > 0 for x in r12), 'median_12m': med(r12)}, sets


def _any_day(c):
    """The same for every day in the same period: what the odds are to be read against."""
    return _after(c, range(c['first'], len(c['days'])), apart=False)[0]


def _episodes(c, level, name=event_name):
    """Each time the score first reached `level`: how far the S&P 500 fell in the next six months, how high the score
    went, and the returns after. `counted` says which of them the odds count (the others overlap an earlier one)."""
    days, tot = c['days'], c['total']
    ix, out = _first_reached(c, level), []
    sets = _after(c, ix)[1]
    for i in ix:
        end = min(len(days) - 1, i + 1 + HALF)
        peak_i = max(range(i, end + 1), key=lambda j: tot[j] or 0)
        e = {'date': days[i], 'score': tot[i], 'peak_score': tot[peak_i], 'peak_date': days[peak_i], 'complete': i + 1 + HALF < len(days),
             'name': name(days[peak_i]) or name(days[i]), 'further_drop': None, 'low_date': None, 'days_to_low': None,
             'fwd': {str(h): _ret(c, i, h) for h in (Q, YEAR)}, 'counted': {str(h): i in sets[h] for h in (Q, HALF, YEAR)}}
        if i + 1 < len(days):
            low = min(range(i + 1, end + 1), key=lambda j: c['spx'][j])
            e.update({'further_drop': _fall(c, i), 'low_date': days[low], 'days_to_low': low - i - 1})
        out.append(e)
    return out


def _peaks(c, min_score=70, sep=120):
    """The most fearful days since 2010: local highs of the score at least `sep` trading days apart."""
    tot, days = c['total'], c['days']
    idx = sorted((i for i in range(c['first'], len(days)) if tot[i] is not None and tot[i] >= min_score), key=lambda i: -tot[i])
    keep = []
    for i in idx:
        if all(abs(i - j) >= sep for j in keep):
            keep.append(i)
    keep = [i for i in keep if i < len(days) - 20]          # the last four weeks cannot be called a peak yet
    out = []
    for i in sorted(keep):
        fwd = {str(n): (c['spx'][i + n] / c['spx'][i] - 1) if i + n < len(days) else None for n in (63, 252)}
        out.append({'date': days[i], 'score': tot[i], 'label': label(tot[i]), 'fwd': fwd, 'name': event_name(days[i])})
    return out


# doom cycles: one starts when the score reaches CYCLE_START, its peak is the highest score until it ends, and it ends
# after CALM_DAYS trading days in a row under CALM. A cycle that peaked at ERA or higher is an era of doom.
CYCLE_START, CALM, CALM_DAYS, ERA = 65, 45, 10, 80


def _scan(tot, first, start, calm, calm_days, era):
    """The cycles in a run of scores from day `first` on, by those rules: start, peak and end as day indexes."""
    out, cur, k = [], None, 0
    for i in range(first, len(tot)):
        s = tot[i]
        if s is None:
            continue
        if cur is None:
            if s >= start:
                cur, k = {'start': i, 'peak': i}, 0
            continue
        if s > tot[cur['peak']]:
            cur['peak'] = i
        k = k + 1 if s < calm else 0
        if k >= calm_days:
            cur['end'] = i
            out.append(cur)
            cur = None
    if cur:
        cur['calm'] = k
        out.append(cur)
    for x in out:
        x.update(score=tot[x['peak']], era=tot[x['peak']] >= era, version=SCORING)
    return out


def _keep(db, kind, days, tot, first, rules, whole):
    """The cycles of one score ('doom' or 'euphoria'), the closed ones as they were stored: once a cycle is over its
    dates, peak, class and scoring version stay, whatever later data or a later scoring would say. The scan goes on
    from the last stored one. A cycle is stored once a trading day has followed its last one (until then the reading
    can still move) and only when every reading and its history is in (`whole`). The one exception is REBUILT: cycles
    stored under a scoring before it were judged on misdated P/Es and too short a history, so they move to
    score_cycles_was, once, and all are worked out again. Returns (cycles, first time, or worked out again?)."""
    db.x('CREATE TABLE IF NOT EXISTS score_cycles(kind TEXT NOT NULL, start TEXT NOT NULL, peak_date TEXT NOT NULL, peak REAL NOT NULL, '
         'ended TEXT NOT NULL, era INTEGER NOT NULL, version INTEGER NOT NULL, stored TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(kind, start))')

    if whole and db.one('SELECT 1 AS x FROM score_cycles WHERE kind=? AND version<?', (kind, REBUILT)):
        db.x('CREATE TABLE IF NOT EXISTS score_cycles_was AS SELECT * FROM score_cycles WHERE 0')
        with db.tx() as t:
            t.execute('INSERT INTO score_cycles_was SELECT * FROM score_cycles WHERE kind=?', (kind,))
            t.execute('DELETE FROM score_cycles WHERE kind=?', (kind,))

    def at(d):
        return min(bisect.bisect_left(days, d), len(days) - 1)
    out = [{'start': at(r['start']), 'peak': at(r['peak_date']), 'end': at(r['ended']), 'score': r['peak'], 'era': bool(r['era']),
            'version': r['version']} for r in db.q('SELECT * FROM score_cycles WHERE kind=? ORDER BY start', (kind,))]
    had = len(out)
    out += _scan(tot, out[-1]['end'] + 1 if had else first, *rules)
    new = [x for x in out[had:] if whole and x.get('end') is not None and x['end'] < len(days) - 1]
    db.many('INSERT OR IGNORE INTO score_cycles(kind, start, peak_date, peak, ended, era, version) VALUES(?,?,?,?,?,?,?)',
            [(kind, days[x['start']], days[x['peak']], x['score'], days[x['end']], int(x['era']), x['version']) for x in new])
    return out, bool(new) and not had


def _cycles(c, raw=None):
    days, tot, spx = c['days'], c['total'], c['spx']
    n = len(days)
    out = []
    for x in raw if raw is not None else _scan(tot, c['first'], CYCLE_START, CALM, CALM_DAYS, ERA):
        st, pk, end = x['start'], x['peak'], x.get('end')
        last = end if end is not None else n - 1
        low = min(range(st, last + 1), key=lambda j: spx[j])
        fwd = {str(k): (spx[pk + k] / spx[pk] - 1) if pk + k < n else None for k in (63, 252)}
        cy = {'start': days[st], 'peak_date': days[pk], 'peak': x['score'], 'end': days[end] if end is not None else None,
              'name': event_name(days[pk]), 'era': x['era'], 'version': x['version'], 'days_to_peak': pk - st, 'length': last - st,
              'spx_low_date': days[low], 'spx_drop': spx[low] / spx[st] - 1, 'low_vs_peak_days': low - pk,
              'spx_from_peak': fwd, 'path': [round(tot[j], 1) if tot[j] is not None else None for j in range(st, min(last, st + 160) + 1)]}
        if end is None:
            now, since = tot[n - 1], n - 1 - pk
            if since <= 2:
                phase = 'Rising'
            elif now < CALM:
                phase = 'Calming'
            elif tot[pk] - now >= 10:
                phase = 'Easing'
            else:
                phase = 'Peaking'
            cy.update({'open': True, 'phase': phase, 'now': now, 'days_since_peak': since, 'calm_days': x.get('calm', 0),
                       'spx_from_start': spx[n - 1] / spx[st] - 1})
        out.append(cy)
    return out


def news(db, cyc, today):
    """The notifications due for the cycles in a summary: [(key, {'title', 'body'})], for push.once. Only a final closing
    score counts (final_day): a reading during the day can cross a line and close back under it. A cycle gets one of each,
    also when its first day moves later: a start or an end already told since the cycle before it ended is the same one."""
    if not cyc.get('final'):
        return []

    def told(what, after):
        return db.one('SELECT key FROM push_sent WHERE key LIKE ? AND key>?', (f'doom-{what}:%', f'doom-{what}:{after}'))
    out, cur, final = [], cyc.get('current'), cyc['final']
    done = sorted((cyc.get('eras') or []) + (cyc.get('scares') or []), key=lambda x: x['end'])
    last, before = done[-1] if done else None, done[-2]['end'] if len(done) > 1 else ''
    if cur and cur['start'] <= final and not told('start', last['end'] if last else ''):
        out.append((f"doom-start:{cur['start']}", {'title': f"Doom cycle started: score {show(cur['path'][0])}", 'body': 'The Doom Dashboard follows it day by day against the past ones.'}))
    if last and (today - timedelta(days=4)).isoformat() <= last['end'] <= final and not told('end', before):
        out.append((f"doom-end:{last['start']}", {'title': f"Doom cycle ended (peak {show(last.get('high') or last['peak'])} on {(last.get('high_date') or last['peak_date'])[5:].replace('-', '/')})",
                                                  'body': 'Ten trading days in a row under 45. It is now in the list of past cycles.'}))
    return out


# ---- Buyability: how big the fall is -------------------------------------------------------------------------------
# 2.5 points for each 1% the S&P 500 is under its 52-week closing high, so 40% is 100. Doom never enters the number.
# The steps, from nothing special to a once-in-a-generation-sized fall: (fall reached, name, what to do).
BUY_STEPS = [
    (0.0, 'At the highs', 'Nothing special. Keep buying as usual.'),
    (0.03, 'Small pullback', 'Dip buying can start. A little extra is enough.'),
    (0.10, 'Correction', 'A meaningful dip. Buy with extra money in stages.'),
    (0.20, 'Bear market', 'A real sale. Consider putting more extra money to work, still in stages.'),
    (0.30, 'Deep bear market', 'A rare buying opportunity. Consider using a substantial share of your extra money.'),
    (0.40, 'Severe crash', 'A once-in-a-generation-sized fall. Consider putting your remaining extra money to work. Prices can still fall much further.')]
# What followed the first day each fall was reached, worked out once on December 21, 2026 from S&P 500 closes since
# 1960: bought at the next close, dividends in, at least a year apart, the further fall over the next six months.
# fall reached: (higher a year later, of, typical year, typical further fall)
BUY_ODDS = {0.10: (21, 27, 0.150, 0.060), 0.20: (7, 11, 0.222, 0.110), 0.30: (6, 7, 0.222, 0.055), 0.40: (2, 2, 0.283, 0.146)}
BUY_ANY = (0.79, 0.136)                                     # any day: higher a year later, typical year
BUY_FROM, BUY_AT, FEAR_TOO = '1960', '2026-12-21', 80
BUY_NOTE = 0.20                                             # the step whose own odds are spelled out beside it: they are under any day's


def buyability(c, live=None):
    """How far the S&P 500 is under its 52-week closing high, as a score, the step it is on (how hard to buy) and what such falls led to. live:
    (day, price) in market hours, else the last close is used. None without a price or with under 252 closes."""
    days, spx = (c or {}).get('days') or [], (c or {}).get('spx') or []
    if len(spx) < 252 or not spx[-1]:
        return None
    day, price, i = days[-1], spx[-1], len(spx) - 1
    if live and live[1] and live[0] >= day:
        i += live[0] > day                                  # a new day: every stored close is an earlier one
        day, price = live
    high = max(price, _year_high(spx, i))
    fall = (high - price) / high                            # never rounded before it is compared
    reached = max((t for t in BUY_ODDS if fall >= t), default=None)
    odds = None
    if reached is not None:
        up, n, typical, further = BUY_ODDS[reached]
        odds = {'fall': reached, 'up': up, 'n': n, 'typical': typical, 'further': further, 'any_up': BUY_ANY[0], 'any_typical': BUY_ANY[1],
                'since': BUY_FROM, 'worked_out': BUY_AT,
                'text': f"Since {BUY_FROM}, the S&P 500 was higher a year later after {up} of {n} falls of {reached * 100:.0f}% or more. "
                        f"On any day, {BUY_ANY[0] * 100:.0f}% of the time. Typical further fall in the next six months: {further * 100:.1f}%."
                        + (' Very small sample.' if n < 10 else '')}
    score = (c.get('total') or [None])[-1]
    k = max(i for i, st in enumerate(BUY_STEPS) if fall >= st[0])
    up, n, _, further = BUY_ODDS[BUY_NOTE]
    note = f'Higher a year later in {up} of {n} cases, compared with {BUY_ANY[0] * 100:.0f}% of ordinary days. The typical further fall was {further * 100:g}%.'
    steps = [{'fall': t, 'name': nm, 'do': do, 'price': high * (1 - t), 'now': i == k,
              **(dict(zip(('up', 'n', 'typical', 'further'), BUY_ODDS[t])) if t in BUY_ODDS else {}), **({'note': note} if t == BUY_NOTE else {})} for i, (t, nm, do) in enumerate(BUY_STEPS)]
    return {'date': day, 'price': price, 'high': high, 'fall': fall, 'score': min(100.0, 250 * fall),
            'band': steps[k]['name'], 'do': steps[k]['do'], 'steps': steps, 'any_up': BUY_ANY[0], 'since': BUY_FROM, 'fear': score is not None and score >= FEAR_TOO, 'odds': odds}


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    return (xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2) if xs else None


def summary(db, personal=None, live=None):
    """Everything the page shows. personal: {'dates': [...], 'index': [...]} (the time-weighted index) for the
    'your portfolio from its high' row, which is context only and not part of the score. live: the S&P 500's
    (day, price) in market hours, for Buyability."""
    c = compute(db)
    if not c:
        return None
    n = len(c['days'])
    now_i = max(i for i in range(n) if c['total'][i] is not None)
    panel, panel_set = _panel(COMPONENTS, GROUPS, c)
    now = _snapshot(c, now_i, panel)
    marks = []
    for mk in MARKS:
        rng = [i for i in range(n) if mk['from'] <= c['days'][i] <= mk['to'] and c['total'][i] is not None]
        if not rng:
            continue
        i = max(rng, key=lambda j: c['total'][j])
        marks.append({**_snapshot(c, i, panel), 'key': mk['key'], 'name': mk['label'], 'note': mk.get('note')})
    # your time-weighted portfolio against its own running high, on each of those days
    if personal and personal.get('dates'):
        pd_, pi = personal['dates'], personal['index']
        run, dd = None, {}
        for d, v in zip(pd_, pi):
            if v is None:
                continue
            run = v if run is None else max(run, v)
            dd[d] = v / run - 1
        at = _asof(dd)
        for snap in [now] + marks:
            snap['you_dd'] = at(snap['date'], max_age=5)
    level = int(now['score'])                            # the last whole number the score has reached
    eps = _episodes(c, level)
    base = {'level': level, 'count': len(eps), **_after(c, _first_reached(c, level))[0], 'any': _any_day(c)}
    if not base['n_6m']:
        base = None
    start = max(c['first'], 0)
    raw, moved = _keep(db, 'doom', c['days'], c['total'], c['first'], (CYCLE_START, CALM, CALM_DAYS, ERA), c['whole'])
    cyc = _cycles(c, raw)
    cur = cyc[-1] if cyc and cyc[-1].get('open') else None
    # the highest reading inside a day (see refresh_hilo); cycles and eras are still judged on closing readings
    hl, before = _hilo(db), _hilo(db, 'doom_hilo')
    t = hl.get(now['date'])
    if t:
        now.update({'high': max(t['hi'], now['score']), 'high_at': t['hi_at'], 'low': min(t['lo'], now['score']), 'low_at': t['lo_at']})
    for x in cyc[-6:]:
        in_cycle = [(v['hi'], d, v['hi_at'] or 0, v['src']) for d, v in hl.items() if x['start'] <= d <= (x['end'] or '9999')]
        top = max(in_cycle) if in_cycle else None
        if top and top[0] > x['peak'] + 1e-9:
            x.update({'high': top[0], 'high_date': top[1], 'high_at': top[2] or None, 'high_src': top[3]})
        was = max(((v['hi'], d, v['src']) for d, v in before.items() if x['start'] <= d <= (x['end'] or '9999')), default=None)
        if was:                                             # the highest reading on the scoring before this one, as it was read
            x['before'] = {'high': was[0], 'date': was[1], 'src': was[2]}
    eras = [x for x in cyc if x['era'] and not x.get('open')]
    cycle = {'rules': {'start': CYCLE_START, 'calm': CALM, 'calm_days': CALM_DAYS, 'era': ERA}, 'current': cur, 'final': final_day(db, c['days']),
             'eras': eras, 'scares': [x for x in cyc if not x['era'] and not x.get('open')],
             'era_stats': {'median_peak': _median([x['peak'] for x in eras]), 'median_days_to_peak': _median([x['days_to_peak'] for x in eras]),
                           'median_low_vs_peak': _median([x['low_vs_peak_days'] for x in eras]),
                           'median_drop': _median([x['spx_drop'] for x in eras]), 'count': len(eras)} if eras else None}
    return {'now': now, 'buyability': buyability(c, live), 'marks': marks, 'panel': panel_set, 'level': level, 'moved': moved, 'episodes': eps, 'base': base, 'peaks': _peaks(c, min_score=80), 'cycle': cycle,
            'history': {'dates': c['days'][start:], 'score': [round(x, 3) if x is not None else None for x in c['total'][start:]],
                        'spx': [round(x, 2) for x in c['spx'][start:]]},
            'groups': [{'key': g, 'name': nm, 'weight': w} for g, nm, w in GROUPS],
            'components': [{'key': k, 'group': g, 'name': nm, 'how': how, 'unit': u} for k, g, nm, how, u in COMPONENTS],
            'bands': [{'from': lo, 'name': nm} for lo, nm in BANDS]}
