"""Time decay on the contracts you sold, and when to roll a covered call in the money.

An option's price is its intrinsic value (for a call, how far the share price is over the strike; for a put, how far
under) plus time value, which falls to nothing by expiry. Selling a contract sells that time value, and it pays out as
it decays.

The clock runs only while the market is open (9:30 AM to 4 PM Eastern on trading days): a session counts as one day,
and a year as 252 of them. Weekly options price almost no decay over a weekend, so calendar days would draw two days
of decay between Friday's close and Monday's open that never come.

Decay so far: the share price at every 5-minute bar from the sale to now (Yahoo), with the volatility moving from the
one the sale price implies to the one today's price implies; at each step, the time value the contract lost with the
share price held where it was. That is the time decay paid out so far, apart from what moves in the share price did to
time value (a stock running up to the strike adds time value that was never in the sale). Harvested is the decay so far
over that plus the time value left, which is all still to decay.

Rolling a covered call at the same strike pays the later call's time value less this call's: the intrinsic value is in
both and cancels. This call's time value falls faster than the later one's as expiry nears, so the credit grows while
you wait, until the two fall at the same pace. Basis projects both at today's share price and volatility through the
days left and picks the first time the credit is within 2 cents a share (or a tenth of what waiting adds) of its top.
How easily the two contracts trade sets the room around it (LIQ): a thin market opens the window sooner and ends it
earlier, so there is time to work the order, and every roll comes with a price to name.
"""
import calendar
import functools
import math
import time
from datetime import date, datetime, timedelta, timezone

from .intraday import _et, et_offset
from .market import eastern_now, market_holidays
from .options import bs

OPEN, CLOSE = 9 * 60 + 30, 16 * 60          # the regular session, minutes after midnight Eastern
YEAR = 252                                  # sessions in a year
NEAR = 0.02                                 # a roll time this close to the best credit (dollars a share) is as good
BARS_TTL = 300


@functools.lru_cache(maxsize=16)
def _holidays(year):
    return frozenset(market_holidays(year))


def trading_day(d):
    return d.weekday() < 5 and d not in _holidays(d.year)


def _frac(t):
    """The share of t's session already gone (t: Eastern wall-clock time)."""
    m = t.hour * 60 + t.minute + t.second / 60
    return min(max((m - OPEN) / (CLOSE - OPEN), 0.0), 1.0)


class Clock:
    """Sessions since a starting day: at(t) for any Eastern time from a to b."""

    def __init__(self, a, b):
        self.cum, n, d = {}, 0.0, a
        while d <= b + timedelta(days=1):
            self.cum[d] = n
            n += trading_day(d)
            d += timedelta(days=1)
        self.lo, self.hi = a, b + timedelta(days=1)

    def at(self, t):
        d = t.date()
        if d < self.lo:
            return 0.0
        if d > self.hi:
            return self.cum[self.hi]
        return self.cum[d] + (_frac(t) if trading_day(d) else 0.0)

    def close(self, d):
        return self.at(datetime(d.year, d.month, d.day, 16))


def unix(t):
    """Unix seconds of an Eastern wall-clock time."""
    naive = calendar.timegm(t.timetuple())
    return naive - et_offset(naive + 5 * 3600)


def intrinsic(s, k, right):
    return max(s - k, 0.0) if right == 'C' else max(k - s, 0.0)


def price(s, k, sessions, iv, right, r=0.04):
    """Black-Scholes on the session clock; at or past expiry, the intrinsic value."""
    if sessions <= 1e-6 or not iv:
        return intrinsic(s, k, right)
    return bs(s, k, sessions / YEAR, iv, r, right)[0]


def implied(px, s, k, sessions, right, r=0.04):
    """The volatility that prices a contract at px (None when px holds no time value to read one from)."""
    if not (px and s and k) or sessions <= 1e-6 or px <= intrinsic(s, k, right) + 0.003:
        return None
    lo, hi = 0.01, 8.0
    if price(s, k, sessions, hi, right, r) < px:
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        if price(s, k, sessions, mid, right, r) < px:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def mid(q):
    """A contract's price now from its quote: the bid/ask middle when both are there, else the last trade."""
    q = q or {}
    b, a = q.get('bid') or 0, q.get('ask') or 0
    if b > 0 and a > 0 and a >= b:
        return (a + b) / 2
    return q.get('regularMarketPrice') or q.get('lastPrice')


class Bars:
    """Regular-session 5-minute share prices from Yahoo (hourly for a sale over 55 days back), kept a few minutes."""

    def __init__(self, yahoo):
        self.y = yahoo
        self.cache = {}

    def get(self, sym, start_unix):
        hit = self.cache.get(sym)
        if hit and hit[1] <= start_unix and time.time() - hit[0] < BARS_TTL:
            return hit[2]
        p1 = int(start_unix) - 3600
        iv = '5m' if time.time() - p1 < 55 * 86400 else '60m'
        try:
            d = self.y._get(f'https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1={p1}&period2={int(time.time()) + 60}'
                            f'&interval={iv}&includePrePost=false')
            res = ((d.get('chart') or {}).get('result') or [None])[0] or {}
            q = ((res.get('indicators') or {}).get('quote') or [{}])[0]
            pts = [(t, o, c) for t, o, c in zip(res.get('timestamp') or [], q.get('open') or [], q.get('close') or []) if c is not None]
        except Exception:
            pts = []
        self.cache[sym] = (time.time(), p1, pts)
        return pts


def _price_at(bars, ts):
    """The share price at a moment, from the 5-minute bar it falls in (between its open and close)."""
    if not bars:
        return None
    best = None
    for t, o, c in bars:
        if t > ts:
            break
        best = (t, o, c)
    if best is None:
        return bars[0][1] or bars[0][2]
    t, o, c = best
    nxt = next((b[0] for b in bars if b[0] > t), t + 300)
    w = min(max((ts - t) / max(nxt - t, 1), 0.0), 1.0)
    return (o if o is not None else c) * (1 - w) + c * w


def lots_of(o):
    """The sales still open in a contract, oldest first: each {ts, qty, premium (a share)}. Partly bought back, the
    newest sales are the ones left."""
    n, out = abs(o.get('qty') or 0), []
    for lot in reversed(o.get('lots') or ()):
        if n <= 1e-6:
            break
        q = min(lot['qty'], n)
        if lot['qty'] > 0:
            out.append({'ts': lot.get('ts'), 'date': lot['date'], 'qty': q, 'premium': lot['amount'] / (lot['qty'] * 100)})
        n -= q
    if not out and o.get('cost') and o.get('qty'):
        out = [{'ts': None, 'date': o.get('opened'), 'qty': abs(o['qty']), 'premium': abs(o['cost']) / (abs(o['qty']) * 100)}]
    return list(reversed(out))


def _when(lot):
    """A sale's Eastern time, and whether it is only the day (an uploaded file has no time: midday is used)."""
    ts = lot.get('ts')
    if ts and 'T' in str(ts):
        try:
            u = datetime.fromisoformat(str(ts).replace('Z', '+00:00')).timestamp()
            return _et(u), False
        except ValueError:
            pass
    d = date.fromisoformat(str(lot['date'])[:10])
    return datetime(d.year, d.month, d.day, 12, 45), True


def track(o, s_now, mark, bars, now=None, r=0.04, daily=None):
    """How much of a sold contract's time value has paid out. o: an open contract (qty < 0) with its lots; s_now: the
    share price now; mark: the contract's price now (a share); bars: (unix, open, close) share prices since the sale.
    daily(d) gives a day's close when the bars don't reach back. None when it can't be read."""
    if not (o.get('qty', 0) < 0 and s_now and mark is not None):
        return None
    k, right = o['strike'], o['right']
    exp = date.fromisoformat(o['expiry'])
    now = now or eastern_now().replace(tzinfo=None)
    lots = lots_of(o)
    if not lots:
        return None
    sold = [(lot, *_when(lot)) for lot in lots]
    clock = Clock(min(t.date() for _, t, _ in sold), max(exp, now.date()))
    end = clock.close(exp)
    tn = clock.at(now)
    left_now = max(end - tn, 0.0)
    iv_now = implied(mark, s_now, k, left_now, right, r)
    tv_now = max(mark - intrinsic(s_now, k, right), 0.0)
    out = {'key': o['key'], 'symbol': o['underlying'], 'right': right, 'strike': k, 'expiry': o['expiry'], 'qty': abs(o['qty']),
           'price': s_now, 'mark': mark, 'tv_now': tv_now, 'iv_now': iv_now, 'sessions_left': left_now, 'approx': False}
    total_q = sum(lot['qty'] for lot, _, _ in sold)
    decay = tv_sold = prem = 0.0
    paths = []
    for lot, t0, approx in sold:
        u0 = unix(t0)
        s0 = _price_at(bars, u0) if bars and bars[0][0] <= u0 + 900 else None
        if s0 is None and daily:
            s0, approx = daily(t0.date().isoformat()), True
        s0 = s0 or s_now
        out['approx'] |= approx
        c0 = clock.at(t0)
        iv0 = implied(lot['premium'], s0, k, end - c0, right, r)
        a, b = iv0 or iv_now, iv_now or iv0
        tv0 = max(lot['premium'] - intrinsic(s0, k, right), 0.0)
        w = lot['qty'] / total_q
        tv_sold += tv0 * w
        prem += lot['premium'] * w
        if not a:
            continue
        pts = [(u0, s0)] + [(t, op if op is not None else c) for t, op, c in bars if u0 < t < unix(now)] + [(unix(now), s_now)]
        span = max(tn - c0, 1e-9)
        lost, path = 0.0, []
        for (ua, sa), (ub, _) in zip(pts, pts[1:]):
            ca, cb = clock.at(_et(ua)), clock.at(_et(ub))
            if cb <= ca:
                continue
            iv = a + (b - a) * min((ca - c0) / span, 1.0)
            pa = price(sa, k, end - ca, iv, right, r)
            lost += pa - price(sa, k, end - cb, iv, right, r)
            path.append((ua, pa - intrinsic(sa, k, right)))
        path.append((unix(now), tv_now))
        decay += lost * w
        paths.append((w, path))
        out['sold_at'] = out.get('sold_at') or t0.isoformat(timespec='minutes')
        out['price_at_sale'] = out.get('price_at_sale') or s0
    out.update(premium=prem, tv_sold=tv_sold, sales=len(sold), decayed=decay if paths else None,
               harvested=(decay / (decay + tv_now)) if paths and decay + tv_now > 1e-9 else None)
    # the chart, on the session clock (x: sessions since the day of the first sale, so nights and weekends take no room):
    # time value from the sale (the first sale's path, thinned to about 160 points), then on to expiry at today's price
    # and volatility
    out['clock_from'], out['x_now'], out['x_end'] = clock.lo.isoformat(), tn, end
    out['days'] = [[clock.cum[d], d.isoformat()] for d in sorted(clock.cum) if clock.lo <= d <= exp and trading_day(d)]
    if paths:
        hist = paths[0][1]
        step = max(1, len(hist) // 160)
        keep = hist[::step] + (hist[-1:] if (len(hist) - 1) % step else [])
        out['history'] = [[round(clock.at(_et(u)), 4), round(v, 4)] for u, v in keep]
    out['ahead'] = [[round(clock.at(t), 4), round(price(s_now, k, max(end - clock.at(t), 0.0), iv_now or 0.0, right, r) - intrinsic(s_now, k, right), 4)]
                    for t in grid(now, exp, 30)]
    return out


def grid(now, exp, minutes):
    """Eastern times from now to expiry's close, every few minutes of the sessions left (now first)."""
    out, d = [now], now.date()
    while d <= exp:
        if trading_day(d):
            m = OPEN
            while m <= CLOSE:
                t = datetime(d.year, d.month, d.day, m // 60, m % 60)
                if t > now:
                    out.append(t)
                m += minutes
        d += timedelta(days=1)
    return out


def _clock_text(t):
    return f"{(t.hour + 11) % 12 + 1}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def _label(t, now):
    """A decision time as words: 'now', '2:00 PM today', 'Friday 2:00 PM' (with the date when it is a week or more off)."""
    if t == now:
        return 'now'
    if t.date() == now.date():
        return f'{_clock_text(t)} today'
    day = t.strftime('%A') if (t.date() - now.date()).days < 6 else f"{t.strftime('%a')} {t.month}/{t.day}"
    return f'{day} {_clock_text(t)}'


# How much room a roll gets by how easily its two contracts trade: the roll window opens once this much of the time
# decay is in, ends by the first of these times still ahead (days before expiry, Eastern time), and is at least this
# many session hours long, so a thin market leaves time to work the order; the price to name starts this far from the
# middle toward the natural price.
LIQ = {
    'liquid': {'harvest': 0.80, 'ends': [(0, 15, 30)], 'hours': 1.5, 'give': 0.20},
    'fair': {'harvest': 0.70, 'ends': [(0, 14, 0), (0, 15, 30)], 'hours': 3.0, 'give': 0.35},
    'thin': {'harvest': 0.55, 'ends': [(1, 15, 30), (0, 12, 0), (0, 15, 30)], 'hours': 6.5, 'give': 0.50},
}


def roll_price(old, new):
    """What to name for a roll (buy old back and sell new in one order), a share, and how easily the two trade. old/new:
    {bid, ask, mid (used when there is no two-sided quote), openInterest}. The price starts between the middle (both at
    the middle of bid and ask) and the natural price (selling at the bid, buying at the ask), further toward natural the
    thinner the market, and walks toward natural in steps until it fills. net: what it pays, + a credit, - a debit."""
    def leg(q):
        b, a = q.get('bid') or 0, q.get('ask') or 0
        if b > 0 and a >= b:
            return (a + b) / 2, b, a
        return q.get('mid'), None, None
    m0, b0, a0 = leg(old)
    m1, b1, a1 = leg(new)
    if m0 is None or m1 is None:
        return None
    quoted = b0 is not None and b1 is not None
    oi = min(old.get('openInterest') or 0, new.get('openInterest') or 0)
    mid = m1 - m0
    if quoted:
        spread, nat = (a0 - b0) + (a1 - b1), b1 - a0
        tier = ('liquid' if spread <= max(0.10, 0.04 * m1) and oi >= 100 else
                'thin' if spread > max(0.30, 0.12 * m1) or oi < 20 else 'fair')
        px = mid - LIQ[tier]['give'] * (mid - nat)
    else:                                               # market closed: no spreads to read, the open interest still says something
        spread, nat, tier, px = None, None, 'fair' if oi >= 100 else 'thin', mid
    step = 0.01 if not quoted or spread <= 0.10 else 0.02 if spread <= 0.30 else 0.05
    px = round(px, 6)
    if px > -0.005:                                     # about even: the smallest credit a broker takes
        limit = max(math.floor(px * 100 + 1e-6) / 100, 0.01)
        out = {'side': 'credit', 'limit': limit, 'net': limit, 'last': min(max(nat, 0.01), limit) if quoted else None}
    else:
        limit = math.ceil(-px * 100 - 1e-6) / 100
        out = {'side': 'debit', 'limit': limit, 'net': -limit, 'last': max(-nat, limit) if quoted else None}
    out.update(tier=tier, spread=spread, mid=mid, natural=nat, step=step, quoted=quoted, oi=oi)
    return out


def deadline(exp, now, tier):
    """The last time to roll a call expiring on exp, for how easily it trades (None when every one has passed)."""
    for back, hh, mm in LIQ[tier]['ends']:
        d = exp
        while back:
            d -= timedelta(days=1)
            back -= trading_day(d)
        t = datetime(d.year, d.month, d.day, hh, mm)
        if t > now:
            return t
    return None


def timing(old, new, s, credit_now, now=None, r=0.04, exdiv=None, dividend=None, origin=None, end=None):
    """When rolling old (the call you sold) into new pays the most, at today's share price s. old/new: {strike, expiry, mid,
    iv?}; credit_now: what the roll pays now at the price to name (a share). Decision times run every half hour of the
    sessions left, up to end (deadline()). Each gets the projected credit: the middle-price credit, less the same gap
    to the middle the price has now. origin: the day the chart's session clock starts (track's clock_from)."""
    now = now or eastern_now().replace(tzinfo=None)
    e1, e2 = date.fromisoformat(old['expiry']), date.fromisoformat(new['expiry'])
    clock = Clock(min(origin or now.date(), now.date()), e2)
    end1, end2 = clock.close(e1), clock.close(e2)
    tn = clock.at(now)
    iv1 = old.get('iv') or implied(old['mid'], s, old['strike'], end1 - tn, 'C', r)
    iv2 = new.get('iv') or implied(new['mid'], s, new['strike'], end2 - tn, 'C', r)
    if not iv2:
        return None
    iv1 = iv1 or 0.0                                     # no time value left in this call to read one from: it stays at none
    cost = credit_now - (new['mid'] - old['mid'])        # the price named sits this far from the middle, at any time
    end = end or datetime(e1.year, e1.month, e1.day, 15, 30)
    if exdiv and dividend:
        # a call whose time value is under the dividend is often exercised the day before it goes ex: roll before then
        x = date.fromisoformat(exdiv)
        if now.date() < x <= e1:
            end = min(end, datetime(x.year, x.month, x.day, 15, 30) - timedelta(days=1))
    times = [now] + [t for t in grid(now, e1, 30) if (t.hour, t.minute) >= (10, 0) and (t.hour, t.minute) <= (15, 45) and t <= end]

    def at(t, px):
        c = clock.at(t)
        return price(px, new['strike'], end2 - c, iv2, 'C', r) - price(px, old['strike'], end1 - c, iv1, 'C', r) + cost

    def tv_old(t):
        return price(s, old['strike'], end1 - clock.at(t), iv1, 'C', r) - intrinsic(s, old['strike'], 'C')

    pts = [{'at': unix(t), 'x': round(clock.at(t), 4), 'label': _label(t, now), 'credit': at(t, s), 'tv_old': tv_old(t)} for t in times]
    pts[0]['credit'] = credit_now
    top = max(p['credit'] for p in pts)
    gain = top - credit_now
    i = next(i for i, p in enumerate(pts) if p['credit'] >= top - max(NEAR, 0.1 * gain))
    rec = pts[i]
    t_rec = times[i]
    out = {'points': pts, 'rec': i, 'best': max(range(len(pts)), key=lambda j: pts[j]['credit']), 'gain': rec['credit'] - credit_now,
           'iv_old': iv1, 'iv_new': iv2, 'end': len(pts) - 1}
    if i:
        out['up5'], out['down5'] = at(t_rec, s * 1.05), (at(t_rec, s * 0.95) if s * 0.95 > old['strike'] else None)
    return out
