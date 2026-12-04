"""Weekly review: how a week went against the S&P 500, the Nasdaq-100 and M2, which holdings moved it, what came in
and went out, the margin cushion and the loan from start to end, and the week's top stories.

A week runs Monday to Friday and starts from the last close before its Monday. The gain is the change in net worth
less money put in or taken out; the return chains each day's. A holding's part is its value at the end, less its value
at the start, plus what selling it brought in, less what buying it cost, plus its dividends: shares sent in or out
count at that day's price. What is left (options, interest, cash and rounding) is one line of its own.

The cushion at the start is worked out the way the Margin page works it out now: the account's value then, less each
holding's maintenance at today's rates, less the puts that were open then.

The same money somewhere else: your net worth at the start, and each day's money put in, grown at VOO's, QQQM's or M2's
daily pace instead of yours. M2 is the dollars in checking, savings and money market accounts; when it grows, each
dollar is a smaller slice of all dollars, so what an M2 fund would have made is what your money needed just to keep its
share. What you made over that is your real gain.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta

BENCH = (('VOO', 'S&P 500'), ('QQQM', 'Nasdaq-100'))
SIGN = {'buy': 1, 'in': 1, 'sell': -1, 'out': -1}
DIVS = ('dividend', 'dividend_in_lieu')
INTEREST_IN = ('interest', 'stock_lending', 'bonus')
KEEP = 26                                         # weeks offered


def monday(d):
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return d - timedelta(days=d.weekday())


def weeks(dates, today):
    """Mondays of the weeks with a close in them, newest first; the default is the newest week that has ended (on a
    weekend, the one just ended)."""
    t = date.fromisoformat(today)
    ms = sorted({monday(d) for d in dates if d <= today and date.fromisoformat(d).weekday() < 5}, reverse=True)
    ms = [m for m in ms if dates and m.isoformat() > dates[0]][:KEEP]
    done = [m for m in ms if m + timedelta(days=4) < t or t.weekday() >= 5]
    return [m.isoformat() for m in ms], (done[0] if done else (ms[0] if ms else None))


def same_money(value, flow, rets, i0, i1):
    """The gain the money had at i0, and each day's money in after it, would have made at these daily returns (rets[i]:
    the return from day i-1 to day i). Money that comes in on a day starts earning the next one, as in your own."""
    v, put = value[i0], 0.0
    for i in range(i0 + 1, i1 + 1):
        v = v * (1 + (rets[i] or 0.0)) + flow[i]
        put += flow[i]
    return v - value[i0] - put


def _key_parts(key):
    """'ABC 2026-01-16 P 50' -> (right, strike)."""
    p = (key or '').split()
    try:
        return p[2], float(p[3])
    except (IndexError, ValueError):
        return None, None


def review(m, prices, mon, today, live=None, m2_yoy=None, stories=None):
    """m: the model (fin/analytics.py build); prices: analytics.Prices with the symbols loaded; mon: the week's Monday."""
    live = live or {}
    h = m['history']
    dates, value, flow, loan = h['dates'], h['value'], h['flow'], h['loan']
    mon_d = date.fromisoformat(mon)
    fri = (mon_d + timedelta(days=4)).isoformat()
    i_s = max((i for i, d in enumerate(dates) if d < mon), default=None)
    i_e = max((i for i, d in enumerate(dates) if d <= fri and d <= today), default=None)
    if i_s is None or i_e is None or i_e <= i_s:
        return {'week': mon, 'empty': True}
    s, e = dates[i_s], dates[i_e]
    current = e == today

    days, gain, growth = [], 0.0, 1.0
    for i in range(i_s + 1, i_e + 1):
        g = value[i] - value[i - 1] - flow[i]
        r = g / value[i - 1] if value[i - 1] > 0 else 0.0
        gain += g
        growth *= 1 + r
        days.append({'d': dates[i], 'gain': round(g, 2), 'ret': r})
    ret = growth - 1

    def px_end(sym):
        return live.get(sym) if current and live.get(sym) else prices.px(sym, e)
    bench = []
    for sym, label in BENCH:
        a, b = prices.px(sym, s), px_end(sym)
        if a and b:
            pts = {i: (px_end(sym) if i == i_e else prices.px(sym, dates[i])) for i in range(i_s, i_e + 1)}
            rets = {i: (pts[i] / pts[i - 1] - 1) if pts[i] and pts[i - 1] else 0.0 for i in range(i_s + 1, i_e + 1)}
            g = same_money(value, flow, rets, i_s, i_e)
            bench.append({'symbol': sym, 'label': label, 'ret': b / a - 1, 'gain': round(g, 2), 'beat': round(gain - g, 2)})
    span = (date.fromisoformat(e) - date.fromisoformat(s)).days
    m2 = ((1 + m2_yoy) ** (span / 365) - 1) if m2_yoy is not None else None
    m2_gain = None
    if m2_yoy is not None:
        rets = {i: (1 + m2_yoy) ** ((date.fromisoformat(dates[i]) - date.fromisoformat(dates[i - 1])).days / 365) - 1 for i in range(i_s + 1, i_e + 1)}
        m2_gain = round(same_money(value, flow, rets, i_s, i_e), 2)

    # ---- each holding's part ----
    now_qty = defaultdict(float)
    now_val = defaultdict(float)
    names = {}
    for p in m['positions']:
        names[p['symbol']] = p.get('name')
        for x in p.get('accounts') or ():
            now_qty[(x['id'], p['symbol'])] += x['qty']
            now_val[(x['id'], p['symbol'])] += x.get('value') or 0.0

    def qty_at(acct_trades, aid, sym, d):
        q = now_qty.get((aid, sym), 0.0)
        for t in acct_trades.get(sym, ()):
            if t['date'] > d:
                q -= SIGN.get(t['side'], 0) * t['qty'] * prices._factor(sym, t['date'])
        f = prices._factor(sym, d)
        return q / f if f else q

    part = defaultdict(float)
    money = {'premium': 0.0, 'dividends': 0.0, 'interest_in': 0.0, 'margin_interest': 0.0, 'bought': 0.0, 'sold': 0.0}
    for a in m['accounts']:
        aid = a['id']
        by_sym = defaultdict(list)
        for t in a.get('trades') or ():
            by_sym[t['symbol']].append(t)
        syms = {sym for (i, sym) in now_qty if i == aid} | {t['symbol'] for t in a.get('trades') or () if s < t['date'] <= e}
        for sym in syms:
            q_s = qty_at(by_sym, aid, sym, s)
            v_s = q_s * (prices.px(sym, s) or 0.0)
            if current:
                v_e = now_val.get((aid, sym), 0.0)
            else:
                v_e = qty_at(by_sym, aid, sym, e) * (prices.px(sym, e) or 0.0)
            net = 0.0
            for t in by_sym.get(sym, ()):
                if not s < t['date'] <= e:
                    continue
                if t['side'] in ('buy', 'sell'):
                    net += t['amount']
                    if t['side'] == 'buy':
                        money['bought'] -= t['amount']
                    else:
                        money['sold'] += t['amount']
                else:
                    net -= SIGN.get(t['side'], 0) * t['qty'] * (prices.px(sym, t['date']) or t.get('price') or 0.0)
            part[sym] += v_e - v_s + net
        for r in a.get('income_rows') or ():
            if s < r['date'] <= e:
                if r.get('sub') in DIVS:
                    money['dividends'] += r['amount']
                    if r.get('symbol'):
                        part[r['symbol']] += r['amount']
                elif r.get('sub') in INTEREST_IN:
                    money['interest_in'] += r['amount']
        for r in a.get('expense_rows') or ():
            if s < r['date'] <= e and r.get('sub') == 'margin_interest':
                money['margin_interest'] += r['amount']
        for r in a.get('opt_cash') or ():                 # selling contracts, less buying them back (fin/goal.py)
            if s < r['date'] <= e:
                money['premium'] += r['amount']

    movers = []
    for sym, v in part.items():
        if abs(v) >= 1:
            a, b = prices.px(sym, s), px_end(sym)
            movers.append({'symbol': sym, 'name': names.get(sym), 'gain': round(v, 2), 'move': (b / a - 1) if a and b else None})
    movers.sort(key=lambda x: -x['gain'])
    rest = gain - sum(x['gain'] for x in movers)

    # ---- the margin accounts: cushion and loan at the start and the end ----
    margin = []
    per = {x['account']: x['value'] for x in h.get('accounts') or ()}
    for mg in m['margin']:
        acct = next((a for a in m['accounts'] if a['name'] == mg['account']), None)
        series = per.get(mg['account'])
        if not acct or not series or series[i_s] is None:
            continue
        rates = {r['symbol']: r['pct'] for r in mg['rows'] if r.get('pct') is not None}
        closed = {r['key']: r['date'] for r in acct.get('opt_realized') or ()}

        def cushion_at(i, d):
            req = sum(rates.get(sym, 0.25) * q * (prices.px(sym, d) or 0.0)
                      for sym, q in _held(acct, prices, now_qty, d).items() if q > 1e-9)
            puts = 0.0
            for o in acct.get('options') or ():
                right, strike = _key_parts(o.get('key'))
                if right != 'P' or o['qty'] >= 0 or not o.get('opened') or o['opened'] > d:
                    continue
                end = None if o.get('status') == 'open' else closed.get(o['key'], o.get('expiry'))
                if end is None or end > d:
                    puts += (strike or o.get('strike') or 0.0) * 100 * -o['qty']
            return series[i] - req - puts
        try:
            start = cushion_at(i_s, s)
            end = mg['excess'] if current else cushion_at(i_e, e)
        except Exception:
            continue
        margin.append({'account': mg['account'], 'cushion_start': round(start, 2), 'cushion_end': round(end, 2)})

    def lev(i):
        return (value[i] + loan[i]) / value[i] if value[i] > 0 else None

    return {'week': mon, 'start': s, 'end': e, 'friday': fri, 'current': current, 'days': days,
            'gain': round(gain, 2), 'ret': ret, 'bench': bench, 'm2': m2, 'm2_gain': m2_gain,
            'value_start': round(value[i_s], 2), 'value_end': round(value[i_e], 2),
            'net_in': round(sum(flow[i_s + 1:i_e + 1]), 2),
            'movers': movers, 'rest': round(rest, 2), 'money': {k: round(v, 2) for k, v in money.items()},
            'loan_start': round(loan[i_s], 2), 'loan_end': round(loan[i_e], 2), 'leverage_start': lev(i_s), 'leverage_end': lev(i_e),
            'margin': margin, 'stories': stories or []}


def _held(acct, prices, now_qty, d):
    """Shares of each holding in one account at the close of day d."""
    out = {}
    by_sym = defaultdict(list)
    for t in acct.get('trades') or ():
        by_sym[t['symbol']].append(t)
    syms = {sym for (i, sym) in now_qty if i == acct['id']} | set(by_sym)
    for sym in syms:
        q = now_qty.get((acct['id'], sym), 0.0)
        for t in by_sym.get(sym, ()):
            if t['date'] > d:
                q -= SIGN.get(t['side'], 0) * t['qty'] * prices._factor(sym, t['date'])
        f = prices._factor(sym, d)
        q = q / f if f else q
        if abs(q) > 1e-9:
            out[sym] = q
    return out


def top_stories(rows, mon, fri, n=3):
    """The week's biggest stories on your holdings from the Briefing's ranked list: significance squared times the
    holding's share to the 0.7 (no fading inside the week), one per holding."""
    lo = datetime.fromisoformat(mon + 'T00:00:00-05:00').timestamp()
    hi = datetime.fromisoformat(fri + 'T23:59:59-05:00').timestamp() + 2 * 86400     # the weekend after counts
    pick, seen = [], set()
    for x in sorted((r for r in rows if lo <= r['at'] <= hi), key=lambda r: -(r['significance'] ** 2) * max(r.get('share') or 0.0005, 0.0005) ** 0.7):
        if x['symbol'] in seen:
            continue
        seen.add(x['symbol'])
        pick.append(x)
        if len(pick) >= n:
            break
    return pick
