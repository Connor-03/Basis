"""Bollinger bands: the 20-day average of closes with a band two standard deviations above and below it.

The idea: when a stock that has already had a run jumps above its upper band, it tends to snap back, so buy a put; when
one that has already fallen drops below its lower band, buy a call. Not when the stock has been going sideways and
jumps out of a quiet stretch (the bands squeezed together): that is a breakout, not the trade. For selling, a stock
stretched above its upper band is the time for a closer covered call, and one below its lower band for a closer
cash-secured put.

test() checks all of that against the daily closes since 2009 of the stocks you hold. A setup is a stock's first close
outside a band. A bought option is priced with Black-Scholes at 1.1 times the larger of the stock's 20 and 60-day
volatility (implied volatility usually runs over what the stock really does), with a 30-day expiry at the money, paying
3% over that price and selling 3% under it; it is sold at the first close back at the middle band, or after 10 trading
days. A sold weekly option is priced the same way at a strike of a given delta and held 5 trading days. A run is a
move of at least one standard deviation (of the stock's own 20-day move) over the 20 days before the setup; quiet means
the bands were in their narrowest fifth of the last 120 days the day before.
"""
import math
import statistics
from datetime import date, timedelta

N, K = 20, 2.0
RUN = 1.0                               # a run: the 20 days before moved this many of the stock's own 20-day sigmas
QUIET, QUIET_DAYS = 0.2, 120            # quiet: band width in its narrowest fifth of the last 120 days
HOLD, EXPIRY = 10, 30                   # trading days held at most; days to expiry of the option bought
IV_OVER = 1.1                           # options are priced at this times the stock's recent volatility
SPREAD = 0.03                           # paid over the price buying, given up selling
DELTAS = (0.40, 0.28)                   # weekly strikes tested for selling
CAP = 4.0                               # one trade counts at most +400% in an average
START = 220                             # bars before the first reading (200-day average, 120 days of band widths)


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(s, k, t, iv, right, r=0.04):
    if t <= 1e-6:
        return max(s - k, 0.0) if right == 'C' else max(k - s, 0.0)
    d1 = (math.log(s / k) + (r + iv * iv / 2) * t) / (iv * math.sqrt(t))
    d2 = d1 - iv * math.sqrt(t)
    if right == 'C':
        return s * _ncdf(d1) - k * math.exp(-r * t) * _ncdf(d2)
    return k * math.exp(-r * t) * _ncdf(-d2) - s * _ncdf(-d1)


def strike_at(s, t, iv, right, delta, r=0.04):
    """The strike with this delta (a positive number for puts too)."""
    z = statistics.NormalDist().inv_cdf(delta if right == 'C' else 1 - delta)
    return s * math.exp((r + iv * iv / 2) * t - z * iv * math.sqrt(t))


def calc(closes, n=N, k=K):
    """The middle band (n-day average) and the upper and lower bands, None for the first n-1 days."""
    mid, up, lo = [None] * len(closes), [None] * len(closes), [None] * len(closes)
    for i in range(n - 1, len(closes)):
        w = closes[i - n + 1:i + 1]
        m = sum(w) / n
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / n)
        mid[i], up[i], lo[i] = m, m + k * sd, m - k * sd
    return mid, up, lo


def _logret(adj):
    return [0.0] + [math.log(adj[i] / adj[i - 1]) if adj[i - 1] > 0 and adj[i] > 0 else 0.0 for i in range(1, len(adj))]


def _vol(lr, i, n):
    """Daily volatility over the n days to i."""
    w = lr[max(i - n + 1, 1):i + 1]
    return math.sqrt(sum(x * x for x in w) / len(w)) if w else 0.0


def _side(px, up, lo, i):
    if up[i] is None:
        return None
    return 'above' if px[i] > up[i] else 'below' if px[i] < lo[i] else None


def kind(side, prior, quiet):
    """'run' (the trade: it had already moved that way), 'quiet' (out of a sideways squeeze: not the trade), 'plain'."""
    if not side:
        return None
    move = prior if side == 'above' else -prior
    if quiet and abs(prior) < 0.75:
        return 'quiet'
    return 'run' if move >= RUN and not quiet else 'plain'


def _facts(px, adj, lr, mid, up, lo, i):
    vol = _vol(lr, i, 60)
    prior = math.log(adj[i - 1] / adj[i - 21]) / (vol * math.sqrt(20)) if vol > 0 and adj[i - 21] > 0 else 0.0
    widths = sorted((up[j] - lo[j]) / mid[j] for j in range(max(i - QUIET_DAYS, N - 1), i) if mid[j])
    quiet = bool(widths) and (up[i - 1] - lo[i - 1]) / mid[i - 1] <= widths[int(len(widths) * QUIET)]
    return vol, prior, quiet


def _sim(px, adj, mid, i, right, iv, hold=HOLD):
    """A bought at-the-money option: (result on what was paid, back at the middle band?)."""
    s0 = adj[i]
    p0 = bs(s0, s0, EXPIRY / 365, iv, right) * (1 + SPREAD)
    if p0 <= 0:
        return None
    for j in range(i + 1, min(i + hold + 1, len(px))):
        back = px[j] <= mid[j] if right == 'P' else px[j] >= mid[j]
        if back or j == i + hold:
            p1 = bs(adj[j], s0, max(EXPIRY - (j - i) * 1.45, 0) / 365, iv, right) * (1 - SPREAD)
            return p1 / p0 - 1, back
    return None


def _sell(adj, i, right, delta, iv):
    """A sold weekly option: (assigned?, result per dollar of stock)."""
    t = 7 / 365
    k = strike_at(adj[i], t, iv, right, delta)
    prem = bs(adj[i], k, t, iv, right)
    e = adj[i + 5]
    lost = max(e - k, 0.0) if right == 'C' else max(k - e, 0.0)
    return lost > 0, (prem - lost) / adj[i]


def scan(sym, dates, px, adj, every=4):
    """Every first close outside a band (with what followed), and a sample of other weeks for selling."""
    n = len(px)
    out, sells, base = [], [], []
    if n < START + 25:
        return out, sells, base
    mid, up, lo = calc(px)
    lr = _logret(adj)
    for i in range(START, n - HOLD - 1):
        side = _side(px, up, lo, i)
        first = side and _side(px, up, lo, i - 1) != side
        normal = not side and i % every == 0
        if not first and not side and not normal:
            continue
        vol, prior, quiet = _facts(px, adj, lr, mid, up, lo, i)
        if vol <= 0.003:
            continue
        iv = max(vol, _vol(lr, i, 20)) * math.sqrt(252) * IV_OVER
        s200 = sum(px[i - 199:i + 1]) / 200
        # selling: every day outside counts (a week starts any day), other weeks sampled
        grp = None
        if side == 'above':
            grp = 'above_run' if kind(side, prior, quiet) == 'run' else 'above'
        elif side == 'below':
            grp = 'below_up' if px[i] > s200 else 'below_down'
        elif normal:
            grp = 'normal'
        if normal:
            base.append(adj[i + HOLD] / adj[i] - 1)
        if grp:
            for right in ('C', 'P'):
                for dl in DELTAS:
                    a, r = _sell(adj, i, right, dl, iv)
                    sells.append((grp, right, dl, a, r))
        if first:
            right = 'P' if side == 'above' else 'C'
            back10 = next((j - i for j in range(i + 1, i + HOLD + 1)
                           if (px[j] <= mid[j] if side == 'above' else px[j] >= mid[j])), None)
            sim = _sim(px, adj, mid, i, right, iv)
            if sim:
                move = adj[i + HOLD] / adj[i] - 1
                out.append({'sym': sym, 'd': dates[i], 'side': side, 'kind': kind(side, prior, quiet), 'back': back10 is not None,
                            'move': move, 'opt': sim[0]})
    return out, sells, base


def _stats(rows):
    if not rows:
        return {'n': 0}
    res = [min(r['opt'], CAP) for r in rows]
    return {'n': len(rows), 'back': sum(r['back'] for r in rows) / len(rows), 'move': statistics.fmean(r['move'] for r in rows),
            'avg': statistics.fmean(res), 'median': statistics.median(res), 'won': sum(x > 0 for x in res) / len(res)}


def test(series, today=None):
    """series: {symbol: (dates, closes, adjusted closes, is_fund)}. What each setup has done on these stocks."""
    events, sells, base = [], [], {'stock': [], 'fund': []}
    first, last = None, None
    for sym, (dates, px, adj, fund) in series.items():
        ev, sl, bs_ = scan(sym, dates, px, adj)
        base['fund' if fund else 'stock'] += bs_
        for e in ev:
            e['fund'] = fund
        events += ev
        sells += [('fund' if fund else 'stock',) + x for x in sl]
        if len(dates) > START:
            first = min(first or dates[START], dates[START])
            last = max(last or dates[-1], dates[-1])
    buy = {}
    for cls, fund in (('stock', False), ('fund', True)):
        for side, right in (('below', 'calls'), ('above', 'puts')):
            rs = [e for e in events if e['fund'] == fund and e['side'] == side]
            buy.setdefault(cls, {})[right] = {'all': _stats(rs), **{k: _stats([e for e in rs if e['kind'] == k]) for k in ('run', 'quiet', 'plain')}}
        buy[cls]['move'] = statistics.fmean(base[cls]) if base[cls] else None       # any 10 trading days
    sell = {}
    for cls, grp, right, dl, a, r in sells:
        x = sell.setdefault(cls, {}).setdefault(right, {}).setdefault(grp, {}).setdefault(f'{dl:.2f}', [0, 0, 0.0])
        x[0] += 1
        x[1] += a
        x[2] += r
    for cls in sell.values():
        for right in cls.values():
            for grp in right.values():
                for dl, (n, a, r) in grp.items():
                    grp[dl] = {'n': n, 'assigned': a / n, 'earned': r / n * 100}       # earned: per $100 of stock a week
    # each stock's own last five setups each way, for the record (a stock's past setups did not predict its next ones)
    per = {}
    for e in sorted(events, key=lambda e: e['d']):
        lst = per.setdefault(e['sym'], {}).setdefault(e['side'], [])
        lst.append({'d': e['d'], 'kind': e['kind'], 'back': e['back'], 'move': round(e['move'], 4), 'opt': round(e['opt'], 3)})
        del lst[:-5]
    return {'at': today or date.today().isoformat(), 'symbols': len(series), 'from': first, 'to': last, 'setups': len(events),
            'buy': buy, 'sell': sell, 'per': per}


def good(st):
    """A setup worth buying an option on: it made money on average in the test, at least 45% of trades made money,
    and there were at least 50 of them."""
    return bool(st) and st.get('n', 0) >= 50 and st['avg'] > 0 and st['won'] >= 0.45


def reading(dates, closes, adj, live=None, today=None, keep=90):
    """Where a stock sits in its bands now. live: today's price (replaces today's bar or is added after the last)."""
    dates, closes, adj = list(dates), list(closes), list(adj)
    if live and today:
        if dates and dates[-1] == today:
            adj[-1] = adj[-1] * live / closes[-1] if closes[-1] else live
            closes[-1] = live
        elif not dates or dates[-1] < today:
            adj.append(adj[-1] * live / closes[-1] if closes and closes[-1] else live)
            closes.append(live)
            dates.append(today)
    n = len(closes)
    if n < START:
        return None
    mid, up, lo = calc(closes)
    lr = _logret(adj)
    i = n - 1
    side = _side(closes, up, lo, i)
    vol, prior, quiet = _facts(closes, adj, lr, mid, up, lo, i)
    out_days = 0
    while side and i - out_days >= 0 and _side(closes, up, lo, i - out_days) == side:
        out_days += 1
    s200 = sum(closes[-200:]) / 200
    w = up[i] - lo[i]
    c0 = max(n - keep, 0)
    return {'price': closes[i], 'mid': mid[i], 'up': up[i], 'lo': lo[i], 'pb': (closes[i] - lo[i]) / w if w else 0.5,
            'width': w / mid[i] if mid[i] else None, 'quiet': quiet, 'prior': prior, 'side': side, 'kind': kind(side, prior, quiet),
            'days_out': out_days, 'sma200': s200, 'uptrend': closes[i] > s200,
            'vol': max(vol, _vol(lr, i, 20)) * math.sqrt(252), 'live': bool(live and today and dates[-1] == today),
            'chart': {'dates': dates[c0:], 'close': [round(x, 4) for x in closes[c0:]],
                      'mid': [round(x, 4) if x is not None else None for x in mid[c0:]],
                      'up': [round(x, 4) if x is not None else None for x in up[c0:]],
                      'lo': [round(x, 4) if x is not None else None for x in lo[c0:]]}}


def trading_days(start, n):
    """The date n weekdays after start (holidays not skipped)."""
    d = date.fromisoformat(start) if isinstance(start, str) else start
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d
