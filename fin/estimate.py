"""Estimated stock prices while stock prices are paused: from 8 PM to 4 AM Eastern, on weekends and market holidays,
and for a holding that has not traded for a while before or after the session.

Each holding gets a small model from the last year: its daily return (close to close) against the move of S&P 500,
Nasdaq-100 or Russell 2000 futures over the same 4 PM to 4 PM days, whichever fits it best, plus Bitcoin or Ether when
the stock moves with crypto as well (Bitcoin treasury companies, miners, crypto funds). An estimate is the last real
trade moved by those since that trade: price x exp(sum of beta x log of each move). Futures trade from Sunday 6 PM to
Friday 5 PM Eastern with a break from 5 to 6 PM each day, and Yahoo shows them 10 minutes late; Bitcoin and Ether trade
all the time, so on a weekend only the crypto part moves.

A spot fund (Bitcoin or Ether that a coin explains almost entirely, like IBIT) starts from its 4 PM close instead of
its last trade: it trades at what its coins are worth, and a thin after-hours trade can sit off that (the open comes back
to the coins). Over 40 opens it put FBTC within 0.12% of its opening price on average, against 0.20% from the last trade.

An estimate never replaces a real trade: a holding's newest real price wins as soon as it comes in. Estimates live in
memory (CURRENT), made again after each quote refresh; the server lays them over the stored quotes.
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
FUND_R2 = 0.98           # a coin explains this much of a holding's daily moves: a spot fund (see above)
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


def _model(closes, f4):
    """closes: [(date, price)] of a holding. Its best stock-index factor, plus Bitcoin or Ether when that adds enough."""
    y, xs = [], {f: [] for f in FACTORS}
    for (d0, p0), (d1, p1) in zip(closes, closes[1:]):
        fx = {f: (f4[f].get(d0), f4[f].get(d1)) for f in FACTORS}
        if not (p0 and p1) or any(not (a and b) for a, b in fx.values()):
            continue
        y.append(math.log(p1 / p0))
        for f, (a, b) in fx.items():
            xs[f].append(math.log(b / a))
    if len(y) < MIN_DAYS:
        return None
    one = {f: _fit(y, [xs[f]]) for f in FACTORS}
    eq = max((f for f in EQUITY if one[f]), key=lambda f: one[f][1], default=None)
    cr = max((f for f in CRYPTO if one[f]), key=lambda f: one[f][1], default=None)
    if not eq:
        return None
    factors, r2 = [(eq, one[eq][0][0])], one[eq][1]
    two = _fit(y, [xs[eq], xs[cr]]) if cr else None
    if two and two[1] - r2 >= CRYPTO_GAIN and two[0][1] > 0:
        factors, r2 = [(eq, two[0][0]), (cr, two[0][1])], two[1]
    return {'factors': [[f, round(min(max(b, BETA_RANGE[0]), BETA_RANGE[1]), 4)] for f, b in factors],
            'r2': round(r2, 3), 'days': len(y)}


def refresh_models(db, yahoo, symbols, log=print):
    """A model for every holding, made once a day (and for a new holding within the hour)."""
    saved = db.setting('est_models', {}) or {}
    today = date.today().isoformat()
    have = saved.get('models') or {}
    missing = [s for s in symbols if s not in have and s not in (saved.get('none') or [])]
    if saved.get('as_of') == today and (not missing or time.time() - (saved.get('tried') or 0) < 3600):
        return
    try:
        f4 = {f: _at_4pm(_chart(yahoo, f, '1y', '1h')) for f in FACTORS}
    except Exception as e:
        log('estimate models:', e)
        db.set_setting('est_models', {**saved, 'tried': time.time()})
        return
    start = (date.today() - timedelta(days=380)).isoformat()
    models, none = {}, []
    for sym in symbols:
        closes = [(r['d'], r['adj'] or r['close']) for r in db.q('SELECT d, close, adj FROM prices WHERE symbol=? AND d>=? ORDER BY d', (sym, start))]
        mdl = _model(closes, f4) if len(closes) > MIN_DAYS else None
        if mdl:
            models[sym] = mdl
        else:
            none.append(sym)
    db.set_setting('est_models', {'as_of': today, 'tried': time.time(), 'models': models, 'none': none})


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
    if et.weekday() >= 5 or et.date() in market.market_holidays(et.year):
        return 'closed'
    return market.session_now()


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
        for sym in holdings:
            mdl, q = models.get(sym), quotes.get(sym)
            if not mdl or not q:
                continue
            lp = live_price(q, est=False)
            base, at = lp['live'], lp['at']
            if not base or not at or now - at < STALE:
                continue
            fund = _fund(mdl) and q.get('regularMarketPrice') and q.get('regularMarketTime')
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
            price = start * math.exp(move)
            if used and abs(price / base - 1) > 1e-5:
                est[sym] = {'price': price, 'base': base, 'base_at': at, 'at': when, 'pct': price / base - 1,
                            'factors': used, 'r2': mdl['r2'], 'close': start if fund else None, 'px': px}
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


def _fund(mdl):
    """A spot coin fund: Bitcoin or Ether explains nearly all of its daily moves."""
    return mdl['r2'] >= FUND_R2 and any(f in CRYPTO for f, _ in mdl['factors'])


def _last_close():
    """Unix time of the last regular close (4 PM Eastern on the last trading day)."""
    et = market.eastern_now()
    d = et.date() if et.hour * 60 + et.minute >= 960 else et.date() - timedelta(days=1)
    while d.weekday() >= 5 or d in market.market_holidays(d.year):
        d -= timedelta(days=1)
    t = datetime(d.year, d.month, d.day, 16, tzinfo=timezone.utc).timestamp()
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
