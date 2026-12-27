"""Estimated stock prices while stock prices are paused: from 8 PM to 4 AM Eastern, on weekends and market holidays,
and for a holding that has not traded for a while before or after the session.

Each holding gets a small model from the last year: its daily return (close to close) against the move of S&P 500,
Nasdaq-100 or Russell 2000 futures over the same 4 PM to 4 PM days, whichever fits it best, plus Bitcoin or Ether when
the stock moves with crypto as well (Bitcoin treasury companies, miners, crypto funds). An estimate is the last real
trade moved by those since that trade: price x exp(sum of beta x log of each move). Futures trade from Sunday 6 PM to
Friday 5 PM Eastern with a break from 5 to 6 PM each day, and Yahoo shows them 10 minutes late; Bitcoin and Ether trade
all the time, so on a weekend only the crypto part moves. When no index futures can be read, a holding with an
established Bitcoin link is modeled on Bitcoin alone.

A spot bitcoin fund (the ones listed in fin/bitcoin.py, like IBIT) starts from its 4 PM close instead of its last
trade: it trades at what its coins are worth, and a thin after-hours trade can sit off that (the open comes back to the
coins). Over 40 opens it put FBTC within 0.12% of its opening price on average, against 0.20% from the last trade.

A cash dividend with a known amount comes off once, when the last trade was from before its ex-date and the next open is
on or after it: the shares open without it. Not while they still trade after hours the evening before, and never from a
trade that is already ex-dividend. When only the date is known, the estimate says so.

An estimate never replaces a real trade: a holding's newest real price wins as soon as it comes in. Estimates live in
memory (CURRENT), made again after each quote refresh; the server lays them over the stored quotes. The ones at 8 PM and
9 AM are kept beside the open they were for (keep, setting est_log), so they can be judged later.
"""
import bisect
import math
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone

from . import intraday, market

FACTORS = {'ES=F': 'S&P 500 futures', 'NQ=F': 'Nasdaq-100 futures', 'RTY=F': 'Russell 2000 futures',
           'BTC-USD': 'Bitcoin', 'ETH-USD': 'Ether'}
EQUITY, CRYPTO = ('ES=F', 'NQ=F', 'RTY=F'), ('BTC-USD', 'ETH-USD')
STALE = 30 * 60          # outside the regular session, a holding whose last trade is older than this gets an estimate
MIN_DAYS = 60            # days of prices a holding needs for a model
CRYPTO_GAIN = 0.03       # Bitcoin or Ether joins a model when it explains this much more of the daily moves
BETA_RANGE = (-2.0, 6.0)
VERSION = 2              # of the models' rules: ones made by earlier rules are made again
KEEP = 120               # days of estimates kept beside their opens
CURRENT = {'quotes': {}, 'meta': None}
_BARS = {'at': 0.0, 'bars': {}}          # each factor's 5-minute closes over the last 5 trading days


def enabled(db):
    v = db.setting('estimates')
    return True if v is None else bool(v)


def _chart(yahoo, sym, rng, interval):
    """[(bar start unix seconds, close)] from Yahoo's chart API."""
    d = yahoo._get(f'https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range={rng}&interval={interval}')
    r = ((d.get('chart') or {}).get('result') or [None])[0] or {}
    ts = r.get('timestamp') or []
    cl = (((r.get('indicators') or {}).get('quote') or [{}])[0]).get('close') or []
    return [(t, c) for t, c in zip(ts, cl) if c]


# ---- the models ---------------------------------------------------------------------------------------------------
def _at_4pm(bars):
    """{ET date: price at 4 PM ET} from hourly bars: the close of the last bar that started by 3 PM (it ends by 4)."""
    out = {}
    for t, c in bars:
        e = intraday._et(t)
        if e.hour <= 15:
            out[e.date().isoformat()] = c
    return out


def _fit(y, xs):
    """Least squares of y on one or two columns, with an intercept: (betas, r squared), or None."""
    n = len(y)
    my = sum(y) / n
    yc = [v - my for v in y]
    syy = sum(v * v for v in yc)
    cols = [[v - sum(x) / n for v in x] for x in xs]
    if syy <= 0:
        return None
    if len(cols) == 1:
        a = cols[0]
        saa, say = sum(v * v for v in a), sum(p * q for p, q in zip(a, yc))
        if saa <= 0:
            return None
        b = say / saa
        return [b], b * say / syy
    a, c = cols
    saa, scc, sac = sum(v * v for v in a), sum(v * v for v in c), sum(p * q for p, q in zip(a, c))
    say, scy = sum(p * q for p, q in zip(a, yc)), sum(p * q for p, q in zip(c, yc))
    det = saa * scc - sac * sac
    if det <= 1e-18:
        return None
    b1, b2 = (say * scc - scy * sac) / det, (scy * saa - say * sac) / det
    return [b1, b2], (b1 * say + b2 * scy) / syy


def _clip(b):
    return min(max(b, BETA_RANGE[0]), BETA_RANGE[1])


def _clipped(y, xs):
    """_fit with its betas held to BETA_RANGE, and the r squared those betas have, or None."""
    got = _fit(y, xs)
    if not got:
        return None
    betas = [_clip(b) for b in got[0]]
    if betas == got[0]:
        return got
    off = [v - sum(b * x[i] for b, x in zip(betas, xs)) for i, v in enumerate(y)]
    mo, my = sum(off) / len(off), sum(y) / len(y)
    return betas, 1 - sum((v - mo) ** 2 for v in off) / sum((v - my) ** 2 for v in y)


def _model(closes, f4, linked=False):
    """closes: [(date, price)] of a holding. Its best stock-index factor, plus Bitcoin or Ether when that adds enough.
    Each factor is fit on the days it has prices for, so a gap in one that isn't used costs nothing. With no index
    futures at all, Bitcoin alone, for a holding with an established link to it (linked)."""
    moves = [(d0, d1, math.log(p1 / p0)) for (d0, p0), (d1, p1) in zip(closes, closes[1:]) if p0 and p1]

    def fit(*fs):
        """(betas, r squared, days) on the days every one of these factors has prices."""
        rows = [(m, [math.log(f4[f][d1] / f4[f][d0]) for f in fs]) for d0, d1, m in moves
                if all((f4.get(f) or {}).get(d0) and f4[f].get(d1) for f in fs)]
        got = _clipped([m for m, _ in rows], [[x[i] for _, x in rows] for i in range(len(fs))]) if len(rows) >= MIN_DAYS else None
        return got and (*got, rows)
    one = {f: fit(f) for f in FACTORS}
    eq = max((f for f in EQUITY if one[f]), key=lambda f: one[f][1], default=None)
    cr = max((f for f in CRYPTO if one[f]), key=lambda f: one[f][1], default=None)
    if not eq:
        b = one['BTC-USD']
        if not linked or not b or b[0][0] <= 0:
            return None
        factors, r2, days = [('BTC-USD', b[0][0])], b[1], len(b[2])
    else:
        factors, r2, days = [(eq, one[eq][0][0])], one[eq][1], len(one[eq][2])
        two = fit(eq, cr) if cr else None
        alone = _clipped([m for m, _ in two[2]], [[x[0] for _, x in two[2]]]) if two else None      # the index alone, on the same days
        if two and alone and two[1] - alone[1] >= CRYPTO_GAIN and two[0][1] > 0:
            factors, r2, days = [(eq, two[0][0]), (cr, two[0][1])], two[1], len(two[2])
    return {'factors': [[f, round(b, 4)] for f, b in factors], 'r2': round(r2, 3), 'days': days}


def refresh_models(db, yahoo, symbols, log=print, linked=()):
    """A model for every holding, made once a day (and for a new holding, or a factor that could not be read, within the
    hour). linked: the holdings with an established Bitcoin link (Bitcoin & Equivalents); one whose last model moved with
    Bitcoin counts too."""
    saved = db.setting('est_models', {}) or {}
    today = market.today().isoformat()
    have = saved.get('models') or {}
    missing = [s for s in symbols if s not in have and s not in (saved.get('none') or [])]
    if saved.get('as_of') == today and saved.get('v') == VERSION and (not (missing or saved.get('short')) or time.time() - (saved.get('tried') or 0) < 3600):
        return
    f4, short = {}, []
    for f in FACTORS:
        try:
            f4[f] = _at_4pm(_chart(yahoo, f, '1y', '1h'))
        except Exception as e:
            log(f'estimate models {f}:', e)
        if not f4.get(f):
            short.append(f)
    if len(short) == len(FACTORS):
        db.set_setting('est_models', {**saved, 'tried': time.time()})
        return
    linked = set(linked) | {s for s, m in have.items() if any(f == 'BTC-USD' for f, _ in m['factors'])}
    no_index = all(f in short for f in EQUITY)
    start = (market.today() - timedelta(days=380)).isoformat()
    models, none = {}, []
    for sym in symbols:
        closes = [(r['d'], r['adj'] or r['close']) for r in db.q('SELECT d, close, adj FROM prices WHERE symbol=? AND d>=? ORDER BY d', (sym, start))]
        mdl = _model(closes, f4, sym in linked) if len(closes) > MIN_DAYS else None
        mdl = mdl or (have.get(sym) if no_index else None)          # no index futures today: the last model stands
        if mdl:
            models[sym] = mdl
        else:
            none.append(sym)
    db.set_setting('est_models', {'v': VERSION, 'as_of': today, 'tried': time.time(), 'short': short, 'models': models, 'none': none})


# ---- the estimates ------------------------------------------------------------------------------------------------
def refresh_bars(yahoo, log=print):
    """Each factor's 5-minute closes, for its price at the moment of a holding's last trade."""
    if time.time() - _BARS['at'] < 300:
        return
    for f in FACTORS:
        try:
            _BARS['bars'][f] = _chart(yahoo, f, '5d', '5m')
        except Exception as e:
            log(f'estimate bars {f}:', e)
    _BARS['at'] = time.time()


def _price_at(f, t):
    """A factor's price at unix time t: the close of the last 5-minute bar that ended by then."""
    bars = _BARS['bars'].get(f) or []
    i = bisect.bisect_right([b[0] for b in bars], t - 300) - 1
    return bars[i][1] if i >= 0 else None


def session(et=None):
    """The clock's session, with market holidays counted as closed."""
    et = et or market.eastern_now()
    return market.session_at(et) if market.trading_day(et.date()) else 'closed'


def _next_open(et):
    """The day of the next regular open, from an Eastern time outside the session."""
    d = et.date() if et.hour * 60 + et.minute < 570 else et.date() + timedelta(days=1)
    while not market.trading_day(d):
        d += timedelta(days=1)
    return d


def _confirmed(db, day):
    """The cash dividends with a known amount and an ex-date from ten days before day on: {symbol: {ex: amount}}. Nasdaq's
    row for one stands in for Yahoo's (the same payment, up to 4 days apart)."""
    out, preferred = {}, {}
    since = (day - timedelta(days=10)).isoformat()
    rows = db.q('SELECT symbol, ex, amount, source FROM divs WHERE ex >= ?', (since,))
    for r in sorted(rows, key=lambda r: r['source'] != 'nasdaq'):
        got = out.setdefault(r['symbol'], {})
        known = preferred.setdefault(r['symbol'], [])
        day_ex = date.fromisoformat(r['ex'])
        if not r['amount']:
            continue
        if r['source'] == 'nasdaq':
            known.append(day_ex)
        elif any(abs((day_ex - x).days) <= 4 for x in known):
            continue
        got[r['ex']] = r['amount']
    return out


def _going_ex(divs, q, at, opens):
    """(dollars a share, ex-date, an ex-date whose amount isn't known) for what a price last traded at `at` (unix) loses to
    dividends by the open on `opens`."""
    since = intraday._et(at).date().isoformat()
    due = {ex: v for ex, v in (divs or {}).items() if since < ex <= opens.isoformat()}
    x = q.get('exDividendDate')
    x = datetime.fromtimestamp(x, timezone.utc).date() if x else None
    bare = x and since < x.isoformat() <= opens.isoformat() and all(abs((x - date.fromisoformat(d)).days) > 4 for d in divs or ())
    return sum(due.values()), max(due, default=None), x.isoformat() if bare else None


def compute(db, quotes, holdings):
    """Estimates for the holdings whose last trade is old while stock prices are paused. Sets and returns CURRENT."""
    from .analytics import live_price
    if not enabled(db):
        CURRENT.update(quotes={}, meta=None)
        return CURRENT
    now, sess = time.time(), session()
    models = (db.setting('est_models', {}) or {}).get('models') or {}
    fnow = {f: (q['regularMarketPrice'], q['regularMarketTime']) for f in FACTORS
            for q in [quotes.get(f) or {}] if q.get('regularMarketPrice') and q.get('regularMarketTime')}
    est = {}
    if sess != 'regular':
        opens = _next_open(market.eastern_now())
        divs = _confirmed(db, opens)
        for sym in holdings:
            mdl, q = models.get(sym), quotes.get(sym)
            if not mdl or not q:
                continue
            lp = live_price(q, est=False)
            base, at = lp['live'], lp['at']
            if not base or not at or now - at < STALE:
                continue
            fund = _fund(sym) and q.get('regularMarketPrice') and q.get('regularMarketTime')
            start, t0 = (q['regularMarketPrice'], q['regularMarketTime']) if fund else (base, at)
            move, used, when, px = 0.0, [], 0, {}
            for f, beta in mdl['factors']:
                if f not in fnow or fnow[f][1] <= t0:            # nothing new since the trade (futures closed)
                    continue
                f0 = _price_at(f, t0)
                if not f0:
                    continue
                move += beta * math.log(fnow[f][0] / f0)
                used.append([f, beta])
                when = max(when, fnow[f][1])
                px[f] = fnow[f][0]
            off, ex, bare = _going_ex(divs.get(sym), q, t0, opens) if sess != 'post' else (0.0, None, None)
            price = start * math.exp(move) - off
            if used and abs(price / base - 1) > 1e-5:
                est[sym] = {'price': price, 'base': base, 'base_at': at, 'at': when, 'pct': price / base - 1,
                            'factors': used, 'r2': mdl['r2'], 'close': start if fund else None, 'px': px,
                            'div': off or None, 'ex': ex, 'ex_bare': bare}
    # what the factors did since the last close, for the page
    close_at = _last_close()
    facs = []
    for f, name in FACTORS.items():
        if f not in fnow:
            continue
        f0 = _price_at(f, close_at) if close_at else None
        facs.append({'symbol': f, 'name': name, 'price': fnow[f][0], 'at': fnow[f][1],
                     'move': fnow[f][0] / f0 - 1 if f0 else None, 'live': now - fnow[f][1] < 30 * 60})
    CURRENT.update(quotes=est, meta={'session': sess, 'factors': facs, 'since': close_at,
                                     'futures_open': any(x['live'] for x in facs if x['symbol'] in EQUITY)})
    return CURRENT


def _fund(sym):
    """A spot bitcoin fund, by its place on the list: a close fit alone doesn't make one."""
    from .bitcoin import SPOT
    return sym in SPOT


def keep(db, quotes, holdings, et=None):
    """Keep each holding's price as Basis showed it at 8 PM the night before a market day and at 9 AM that morning, and
    what it opened at: {day: {symbol: {'pm', 'am', 'open', 'real': the ones that were a trade, not an estimate}}}. An
    estimate made later in the 8 or 9 o'clock window takes the place of a trade."""
    from .analytics import live_price
    et = et or market.eastern_now()
    mins, day = et.hour * 60 + et.minute, et.date()
    slot = 'pm' if 20 * 60 <= mins < 21 * 60 else 'am' if 9 * 60 <= mins < 9 * 60 + 30 else 'open' if mins >= 9 * 60 + 35 else None
    if slot == 'pm':
        day += timedelta(days=1)
    if not slot or not market.trading_day(day) or not enabled(db):
        return
    log, d, changed = db.setting('est_log', {}) or {}, day.isoformat(), False
    if slot == 'open' and d not in log:
        return
    rows = log.setdefault(d, {})
    for sym in holdings:
        q, r = quotes.get(sym) or {}, rows.get(sym) or {}
        if slot == 'open':
            on = q.get('regularMarketTime') and intraday._et(q['regularMarketTime']).date() == day
            if not r or 'open' in r or not on or not q.get('regularMarketOpen'):
                continue
            r['open'] = round(q['regularMarketOpen'], 4)
        else:
            est = CURRENT['quotes'].get(sym)
            p = live_price({**q, 'est': est}) if est else live_price(q)
            real = p['est'] is None
            if not p['live'] or slot in r and (real or slot not in r.get('real', ())):
                continue
            r[slot] = round(p['live'], 4)
            r['real'] = [x for x in r.get('real', ()) if x != slot] + ([slot] if real else [])
        rows[sym], changed = r, True
    if changed:
        for k in sorted(log)[:-KEEP]:
            del log[k]
        db.set_setting('est_log', log)


def _last_close():
    """Unix time of the last regular close (4 PM Eastern on the last trading day, 1 PM on early closes)."""
    et = market.eastern_now()
    d = et.date() if et.hour * 60 + et.minute >= market.close_minute(et) else et.date() - timedelta(days=1)
    while not market.trading_day(d):
        d -= timedelta(days=1)
    t = market.close_time(d).replace(tzinfo=timezone.utc).timestamp()
    return t - intraday.et_offset(t)


def summary(m):
    """The estimate as the page shows it: how much of the stock value is estimated and what moved it."""
    meta = CURRENT.get('meta')
    e = m.get('estimated')
    if not meta or not e:
        return None
    stocks = [p for p in m['positions'] if not p['symbol'].endswith('-USD') and (p['value'] or 0) > 0]
    est = [p for p in stocks if p.get('est')]
    if not est:
        return None
    sv = sum(p['value'] for p in stocks)
    share = sum(p['value'] for p in est) / sv if sv else 0
    used = {f for p in est for f, _ in p['est']['factors']}
    # partial: holdings worth more than 2% of the stocks are live, or nothing moves them (futures closed, no model)
    return {'kind': 'estimate' if share >= 0.98 else 'partial', 'move': e['move'], 'at': e['at'],
            'n': len(est), 'of': len(stocks), 'share': share,
            'factors': [x for x in meta['factors'] if x['symbol'] in used], 'since': meta['since'],
            'futures_open': meta['futures_open'], 'session': meta['session']}
