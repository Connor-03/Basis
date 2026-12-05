"""The weekly premium goal: sell at least as much option premium each week as the margin loan costs, and the rhythm of
covered calls that earns it.

The goal for a week is what the loan costs a week, the larger of:
- today's loan at its rate (the Margin page's yearly interest, over 52);
- the average week of the last three months of interest charges (each month's charge times 12, over 52).
An amount you set (Options rules, 'weekly_goal') takes their place. With no loan and nothing set there is no goal.

A week's premium runs Monday to Sunday: what selling calls and puts brought in, less what buying any back cost (a roll
counts as its net credit). It comes from each sale and buy-back as the broker reports it (fin/engine.py opt_cash), so a
call sold in the morning that expired that afternoon counts.

The rhythm: a holding with only Friday weeklies sells its calls on the first trading day of the week, for that week's
expiry. A holding with more expiries a week sells a call whenever a lot of 100 shares has none open, at the nearest
expiry: that afternoon's when one expires that day (until 1:30 PM Eastern; after that the sale waits for the next
morning). So a fund with calls every weekday sells each morning for that afternoon, and a stock with Monday, Wednesday
and Friday expiries sells Monday (for that afternoon), Tuesday (for Wednesday) and Thursday (for Friday). When nothing at
that expiry is worth selling (with calls only at or over your cost, say, after the shares fell under it), the sale moves
to the next expiry within a week that pays, and the shares stay covered until then.

Strikes are priced at the bid and ask while the market is open. Outside it, Yahoo's chains carry no quotes and no
usable implied volatility, so a sale is estimated from the stock's last 20 daily moves instead (taking half a day's
swings to happen in the hours the market is open), and the morning alert waits for live quotes.

Orders for the open: while the market is closed, each call due at the next open comes with limit orders to leave
overnight (brokers like Robinhood hold an order placed after hours until the open). The share price at the open is estimated from
the newest price there is (a pre-market trade, Basis's overnight estimate, or Bitcoin's price for a spot bitcoin fund),
and the contract's volatility from its own last trades, each priced against the share price when it was made. Those
trades price the whole 24 hours to expiry; prices move faster while the market is open, so a contract that expires the
same day is priced at SESSION times that (learned from the mornings since: see check()). What is left of the night can
move the open about NIGHT times as fast as the session. A limit is what the call is worth if the stock opens FILL_SD of
those overnight moves under the estimate, so it fills unless the open is worse than that (about 2 times in 3 on price
alone); at a higher open it fills at the market price, above the limit. Several lots are laddered: from the highest
strike worth selling down to the pick, safest first, each paying at least three quarters of the goal's share. Each morning after the open Basis reads the real prices and keeps
a record: whether each limit would have filled, how far the open came from the estimate, and the session volatility.

Each sale due today gets a strike: the highest one that pays at least your weekly target return (target_low) for the
trading time it is open, at least 5 cents, and its share of what is left of the week's goal, with at most a 30% chance
of being called (delta). When nothing that safe pays the goal's share, it is the highest strike that pays the target,
marked short of the goal. Weekly holdings take the Monday menu's pick, so the two never differ. The rest of the week's
sales are priced from each holding's next one by the square root of the trading time each is open (time value grows
about that way), so the week's pace is an estimate at today's prices.
"""
import math
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import options as optlib
from . import theta
from .market import eastern_now
from .theta import Clock, trading_day

WEEKS = 13                                  # weeks of premium on the chart, this one included
CHARGE_MONTHS = 3                           # months of interest charges averaged
MIN_PREMIUM = 0.05                          # a call paying under 5 cents a share isn't worth the cap on the shares
TOP_DELTA = 0.30                            # at most about a 30% chance of the shares being called
INTRADAY = 0.5                              # share of a day's price swings that happen while the market is open
SAME_DAY_CUTOFF = 13 * 60 + 30              # same-day calls until 1:30 PM Eastern
SELL_AT = 9 * 60 + 45                       # a day's sale is priced from 9:45 AM Eastern
SESSION = 1.2                               # a same-day contract's volatility while the market is open, against its 24 hours
NIGHT = 0.5                                 # the rest of the night moves the open about this fast as the session
FILL_SD = 0.5                               # a limit fills unless the open is this many overnight moves under the estimate
OPEN = 9 * 60 + 30
DAY = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


def monday(d):
    return d - timedelta(days=d.weekday())


def _day(d):
    return date.fromisoformat(d) if isinstance(d, str) else d


# ---- the goal and the weeks so far -----------------------------------------------------------------------------------
def interest(model, today, rules=None):
    """What the loan costs a week: {'loan_week', 'charges_week', 'months', 'rate', 'goal', 'source'}."""
    t = _day(today)
    loan = sum(-(mg.get('interest_year') or 0.0) for mg in model.get('margin') or ())
    rates = [mg['rate'] for mg in model.get('margin') or () if mg.get('rate')]
    by_month = {r['month']: r['amount'] for r in (model.get('costs') or {}).get('margin_interest_by_month') or ()}
    months, ym = [], (t.year, t.month)
    for _ in range(CHARGE_MONTHS):
        ym = (ym[0] - 1, 12) if ym[1] == 1 else (ym[0], ym[1] - 1)
        key = '%d-%02d' % ym
        months.append({'month': key, 'amount': round(by_month.get(key, 0.0), 2)})
    charges = sum(x['amount'] for x in months) * 12 / 52 / CHARGE_MONTHS if model.get('margin') else 0.0
    out = {'loan_week': round(loan / 52, 2), 'charges_week': round(charges, 2), 'months': months[::-1],
           'rate': rates[0] if rates else None}
    set_to = (rules or {}).get('weekly_goal')
    if set_to:
        out['goal'], out['source'] = float(set_to), 'set'
    elif max(loan, charges * 52) > 0:
        out['goal'] = round(max(loan / 52, charges), 2)
        out['source'] = 'loan' if loan / 52 >= charges else 'charges'
    else:
        out['goal'], out['source'] = 0.0, None
    return out


def summary(model, rules=None, today=None):
    """The goal, this week's premium so far and the weeks before it."""
    t = _day(today or model['today'])
    out = interest(model, t, rules)
    first = monday(t) - timedelta(weeks=WEEKS - 1)
    weeks = {first + timedelta(weeks=i): {'premium': 0.0, 'calls': 0.0, 'puts': 0.0, 'sold': 0.0, 'bought': 0.0, 'n': 0.0}
             for i in range(WEEKS)}
    sales = []
    for a in model['accounts']:
        for r in a.get('opt_cash') or ():
            d = _day(r['date'])
            w = weeks.get(monday(d))
            if w is None:
                continue
            w['premium'] += r['amount']
            w['calls' if r['right'] == 'C' else 'puts'] += r['amount']
            w['sold' if r['how'] == 'sold' else 'bought'] += r['amount']
            if r['how'] == 'sold':
                w['n'] += r['qty'] or 0
            if monday(d) == monday(t):
                sales.append({'date': r['date'], 'symbol': r['underlying'].rstrip('0123456789') or r['underlying'],
                              'right': r['right'], 'key': r['key'], 'qty': r['qty'], 'amount': round(r['amount'], 2),
                              'how': r['how'], 'account': a['name']})
    rows = [{'monday': d.isoformat(), **{k: round(v, 2) for k, v in w.items()}} for d, w in sorted(weeks.items())]
    done = rows[:-1]
    g = out['goal']
    out.update({'week': rows[-1]['monday'], 'so_far': rows[-1]['premium'], 'left': round(max(g - rows[-1]['premium'], 0.0), 2),
                'weeks': rows, 'sales': sorted(sales, key=lambda x: x['date']),
                'hit': sum(1 for r in done if g and r['premium'] >= g), 'of': len(done),
                'avg_week': round(sum(r['premium'] for r in done) / len(done), 2) if done else None})
    return out


# ---- the rhythm ------------------------------------------------------------------------------------------------------
def _first_day(d):
    """The first trading day of d's week."""
    x = monday(d)
    while not trading_day(x) and x < monday(d) + timedelta(days=5):
        x += timedelta(days=1)
    return x


def _walk(exps, start, end, weekly, today=None, now_min=0):
    """One lot's sales from start through end: [(day, expiry)]. A weekly holding sells on the first trading day of
    the week; any other sells whenever its call is gone, at the nearest expiry."""
    out, d = [], start
    while d <= end:
        if not trading_day(d) or weekly and d != _first_day(d):
            d += timedelta(days=1)
            continue
        e = next((x for x in exps if x >= d), None)
        if e is None:
            break
        if e == d and d == today and now_min >= SAME_DAY_CUTOFF:
            d += timedelta(days=1)                       # too late for this afternoon's: tomorrow morning's instead
            continue
        out.append((d, e))
        d = e + timedelta(days=1)
    return out


def rhythm_text(pairs, weekly):
    if weekly:
        return 'Monday, for that week’s expiry' if not pairs else f"{DAY[pairs[0][0].weekday()]}, for {DAY[pairs[0][1].weekday()]}"
    if len(pairs) >= 5 and all(d == e for d, e in pairs):
        return 'Every weekday, for that afternoon'
    return ', '.join(f"{DAY[d.weekday()]} for {'that afternoon' if d == e else DAY[e.weekday()]}" for d, e in pairs)


def _lots(model, sym, rule):
    """(lots of 100 shares that can carry a call, the expiry of each call open on them)."""
    pos = next((p for p in model['positions'] if p['symbol'] == sym), None)
    accts = {a['id']: a for a in model['accounts'] if a.get('kind') != 'crypto'}
    n, open_ = 0, []
    for x in (pos or {}).get('accounts') or ():
        a = accts.get(x['id'])
        if not a:
            continue
        n += int(x['qty'] // 100)
        for o in a.get('options') or ():
            if o.get('status') == 'open' and o['qty'] < 0 and o['right'] == 'C' and o.get('underlying') == sym:
                open_ += [_day(o['expiry'])] * int(round(-o['qty']))
    n -= int((rule.get('keep_uncovered') or 0) // 100)
    if rule.get('max_contracts') is not None:
        n = min(n, int(rule['max_contracts']))
    return max(n, 0), sorted(open_)[:max(n, 0)]


def _sessions(clock, a, e):
    """Trading sessions from a (Eastern wall-clock) to e's close."""
    return max(clock.close(e) - clock.at(a), 0.05)


def realized_vol(closes, n=20):
    """Yearly volatility from the last n daily closes."""
    c = [x for x in (closes or ())[-(n + 1):] if x]
    if len(c) < 10:
        return None
    rets = [math.log(b / a) for a, b in zip(c, c[1:])]
    mu = sum(rets) / len(rets)
    return math.sqrt(sum((x - mu) ** 2 for x in rets) / (len(rets) - 1) * 252)


def _pick(chain, s, now, exp, sess, need, rule, basis, r, live, vol=None):
    """The strike to sell (see the module docstring), or None."""
    t = max((datetime(exp.year, exp.month, exp.day, 16) - now).total_seconds(), 3600) / (365 * 86400)
    rows = []
    for o in chain.get('calls') or ():
        if o['strike'] <= s * 1.002 or rule.get('calls_above_basis') and basis and o['strike'] < basis:
            continue
        if live:
            prem, kind, delta, iv, bid, ask = optlib._price_of(o, s, 'C', t, r)
        elif vol:
            (prem, delta), kind, iv, bid, ask = optlib.bs(s, o['strike'], sess * INTRADAY / 252, vol, r, 'C'), 'estimate', vol, None, None
        else:
            continue
        if not prem or delta is None or delta > TOP_DELTA or live and not bid:
            continue
        rows.append({'strike': o['strike'], 'premium': round(prem, 4), 'kind': kind, 'delta': delta, 'bid': bid, 'ask': ask,
                     'contract': o.get('contractSymbol'), 'yield': prem / s})
    floor = max(need['target'] * s, MIN_PREMIUM)
    worth = [x for x in rows if x['premium'] >= floor]
    if not worth:
        return None
    on_goal = [x for x in worth if x['premium'] >= need['goal']]
    x = max(on_goal or worth, key=lambda x: x['strike'])
    return {**x, 'short_of_goal': not on_goal and need['goal'] > floor}


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def implied(px, s, k, years, r=0.04):
    """The volatility a call's price implies, or None."""
    if not (px and s and k and years > 0) or px <= max(s - k, 0.0) + 1e-4:
        return None
    lo, hi = 0.01, 8.0
    for _ in range(70):
        mid = (lo + hi) / 2
        v = optlib.bs(s, k, years, mid, r, 'C')[0]
        if v is None:
            return None
        lo, hi = (mid, hi) if v < px else (lo, mid)
    v = (lo + hi) / 2
    return v if 0.03 < v < 7.5 else None


_XBARS = {}


def _xbars(yahoo, sym, ttl=600):
    """Five-minute closes over the last few days, before and after hours too: [(unix, open, close)]."""
    hit = _XBARS.get(sym)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    try:
        d = yahoo._get(f'https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1={int(time.time()) - 5 * 86400}'
                       f'&period2={int(time.time()) + 60}&interval=5m&includePrePost=true')
        res = ((d.get('chart') or {}).get('result') or [None])[0] or {}
        q = ((res.get('indicators') or {}).get('quote') or [{}])[0]
        pts = [(t, o, c) for t, o, c in zip(res.get('timestamp') or [], q.get('open') or [], q.get('close') or []) if c is not None]
    except Exception:
        pts = []
    _XBARS[sym] = (time.time(), pts)
    return pts


def last_vol(yahoo, sym, chain, exp, s):
    """The volatility the contract's last trades imply, the median near the money: each trade priced against the share
    price when it was made. None with fewer than two trades in the last 30 hours."""
    close = theta.unix(datetime(exp.year, exp.month, exp.day, 16))
    bars, vols = None, []
    for o in chain.get('calls') or ():
        lt, px = o.get('lastTradeDate'), o.get('lastPrice')
        if not lt or not px or time.time() - lt > 30 * 3600 or abs(o['strike'] / s - 1) > 0.08:
            continue
        bars = bars if bars is not None else _xbars(yahoo, sym)
        at = theta._price_at(bars, lt)
        v = implied(px, at, o['strike'], max(close - lt, 600) / (365 * 86400)) if at else None
        if v:
            vols.append(v)
    vols.sort()
    return vols[len(vols) // 2] if len(vols) >= 2 else None


def _open(menu, sym, chain, s, exp, day0, now, n, need, rule, basis, r, strike=None, per_btc=None, factor=None, vol=None):
    """Limit orders to leave overnight for a call sold at the next open (see the module docstring), or None."""
    if not chain or not s:
        return None
    t_open = datetime(day0.year, day0.month, day0.day, OPEN // 60, OPEN % 60)
    yrs = (datetime(exp.year, exp.month, exp.day, 16) - t_open).total_seconds() / (365 * 86400)
    if yrs <= 0:
        return None
    base, src = last_vol(menu.y, sym, chain, exp, s), 'last trades'
    if not base:
        base, src = vol, 'recent moves'
    if not base:
        return None
    sessions = sum(trading_day(day0 + timedelta(days=i)) for i in range((exp - day0).days + 1))
    share = min(sessions * 6.5 / (yrs * 8760), 1.0)                 # the part of the contract's time the market is open
    f = factor or SESSION
    sig = base * (1 + (f - 1) * share)
    sd = NIGHT * sig * math.sqrt(max((t_open - now).total_seconds(), 0) / (365 * 86400))
    s_low = s * math.exp(-FILL_SD * sd)
    rows = []
    for o in chain.get('calls') or ():
        k = o['strike']
        if k <= s * 1.002 or rule.get('calls_above_basis') and basis and k < basis or strike is not None and abs(k - strike) > 1e-6:
            continue
        fair, delta = optlib.bs(s, k, yrs, sig, r, 'C')
        low = optlib.bs(s_low, k, yrs, sig, r, 'C')[0]
        if not fair or delta is None or low is None:
            continue
        d2 = (math.log(s / k) + (r - sig * sig / 2) * yrs) / (sig * math.sqrt(yrs))
        rows.append({'strike': k, 'fair': round(fair, 4), 'delta': delta, 'called': _ncdf(d2), 'contract': o.get('contractSymbol'),
                     'limit': max(math.floor(low * 100 + 1e-6) / 100, 0.01)})
    if strike is not None:
        if not rows:
            return None
        pick, legs, short = rows[0], [rows[0]] * n, False
    else:
        floor = max(need['target'] * s, MIN_PREMIUM)
        worth = [x for x in rows if x['fair'] >= floor and x['delta'] <= TOP_DELTA]
        if not worth:
            return None
        on_goal = [x for x in worth if x['fair'] >= need['goal']]
        pick = max(on_goal or worth, key=lambda x: x['strike'])
        short = not on_goal and need['goal'] > floor
        ladder = sorted((x for x in worth if x['strike'] >= pick['strike'] and x['fair'] >= 0.75 * need['goal']), key=lambda x: -x['strike'])
        ladder = ladder or [pick]                                       # safest first, each paying most of the goal's share
        legs = [ladder[math.ceil(i * (len(ladder) - 1) / (n - 1))] for i in range(n)] if n > 1 else [pick]
    orders = []
    for x in legs:
        if orders and orders[-1]['strike'] == x['strike']:
            orders[-1]['n'] += 1
        else:
            orders.append({**x, 'n': 1})
    credit = sum(x['fair'] * 100 * x['n'] for x in orders)
    return {'orders': orders, 'pick': pick, 'short_of_goal': short, 's': round(s, 4), 's_low': round(s_low, 4),
            'btc_low': round(s_low / per_btc) if per_btc else None, 'iv': round(sig, 4), 'iv_base': round(base, 4), 'iv_from': src,
            'factor': f, 'sd': round(sd, 4), 'fill': round(_ncdf(FILL_SD), 2), 'credit': round(credit, 2),
            'floor_credit': round(sum(x['limit'] * 100 * x['n'] for x in orders), 2), 'at': t_open.isoformat()}


def plan(menu, built, model, quotes, rules, goal, prices=None, now=None, spot=None, calib=None):
    """This week's covered calls: what is due today, each holding's rhythm, and the week's pace at today's prices."""
    now = (now or eastern_now()).replace(tzinfo=None)
    today = now.date()
    now_min = now.hour * 60 + now.minute
    day0 = today if trading_day(today) and now_min < 16 * 60 else today + timedelta(days=1)
    while not trading_day(day0):
        day0 += timedelta(days=1)
    mon, fri = monday(day0), monday(day0) + timedelta(days=4)
    sym_rules = rules.get('symbols') or {}
    lo = (rules.get('target_low') or optlib.DEFAULT_RULES['target_low']) / 100
    r = ((quotes.get('^IRX') or {}).get('regularMarketPrice') or 4.0) / 100
    live = ((quotes.get('VOO') or {}).get('marketState') or '') == 'REGULAR'
    so_far = goal['so_far'] if goal.get('week') == mon.isoformat() else 0.0
    sold_days = defaultdict(set)
    for x in goal.get('sales') or () if goal.get('week') == mon.isoformat() else ():
        if x['how'] == 'sold' and x['right'] == 'C':
            sold_days[x['symbol']].add(x['date'])
    menu_calls = {}
    for row in sorted(built.get('calls') or (), key=lambda x: x.get('pick') != 'target'):
        menu_calls.setdefault(row['symbol'], row)
    menu_skips = {x['symbol']: x['reason'] for x in built.get('skips') or () if x.get('side') == 'call'}
    menu_fri = built.get('expiry')

    holdings, errors = [], []
    for p in sorted(model['positions'], key=lambda p: -p['value']):
        sym = p['symbol']
        if p['qty'] < 100 or p['class'] == 'Crypto' or sym.endswith('-USD'):
            continue
        rule = sym_rules.get(sym) or {}
        lots, open_ = _lots(model, sym, rule)
        if lots <= 0:
            continue
        try:
            listed = menu._expiries(sym)
        except Exception as e:
            errors.append({'symbol': sym, 'reason': f'No option chain ({str(e)[:60]})'})
            continue
        soon = [d for d in listed if day0 <= d <= day0 + timedelta(days=7)]
        if not soon:
            continue
        pattern = {d.weekday() for d in soon}
        weekly = len([d for d in soon if d <= day0 + timedelta(days=6)]) <= 1
        past = [mon + timedelta(days=i) for i in range(5) if mon + timedelta(days=i) < day0 and (mon + timedelta(days=i)).weekday() in pattern]
        exps = sorted(set(past) | set(listed))
        ideal = _walk(exps, mon, fri, weekly)
        # what is left: each lot from the day its call is gone
        starts = [day0] * (lots - len(open_)) + [e + timedelta(days=1) for e in open_]
        sales = [s_ for st in starts for s_ in _walk(exps, st, fri, weekly, today, now_min)]
        holdings.append({'symbol': sym, 'p': p, 'rule': rule, 'lots': lots, 'open': len(open_), 'weekly': weekly,
                         'exps': exps, 'ideal': ideal, 'sales': sales})

    clock = Clock(today, max(max((s_[1] for h in holdings for s_ in h['sales']), default=fri), fri + timedelta(days=10)) + timedelta(days=1))
    start_of = lambda d: now if d == today and now_min > SELL_AT else datetime(d.year, d.month, d.day, SELL_AT // 60, SELL_AT % 60)
    left = max(goal.get('goal', 0.0) - so_far, 0.0)
    weight = sum(math.sqrt(_sessions(clock, start_of(d), e)) for h in holdings if not h['weekly'] for d, e in h['sales'])
    weekly_due = [h for h in holdings if h['weekly'] and any(d == day0 for d, _ in h['sales'])]
    # weekly holdings sell from the Monday menu: its credits come off what the rest must cover
    left_rest = max(left - sum((menu_calls.get(h['symbol']) or {}).get('credit') or 0 for h in weekly_due
                               if (menu_calls.get(h['symbol']) or {}).get('expiry') == menu_fri), 0.0)

    due, rhythm, rest, today_credit = [], [], 0.0, 0.0
    for h in holdings:
        sym, p = h['symbol'], h['p']
        today_sales = [(d, e) for d, e in h['sales'] if d == day0]
        n_today = len(today_sales)
        row = None
        ref = today_sales[0] if today_sales else (h['sales'][0] if h['sales'] else None)
        if ref:
            d, e = ref
            sess = _sessions(clock, start_of(d), e)
            q = quotes.get(sym) or {}
            s = (q.get('regularMarketPrice') if live else None) or p.get('price') or q.get('regularMarketPrice')
            er = q.get('earningsTimestamp')
            er = datetime.fromtimestamp(er, timezone.utc).date() if er and p.get('class') == 'Stock' else None
            row = {'symbol': sym, 'day': d.isoformat(), 'expiry': e.isoformat(), 'same_day': d == e, 'contracts': n_today or len([x for x in h['sales'] if x == ref]),
                   'sessions': round(sess, 2), 'price': s}
            goal_px = left_rest * math.sqrt(sess) / weight / 100 if weight and left_rest and not h['weekly'] else 0.0
            rv = realized_vol(((prices.bars.get(sym) if prices else None) or (None, None))[1])
            if h['weekly']:
                m = menu_calls.get(sym)
                if m and m.get('expiry') == e.isoformat():
                    row['pick'] = {'strike': m['strike'], 'premium': m['premium'], 'kind': m.get('premium_kind'), 'delta': m.get('delta'),
                                   'bid': m.get('bid'), 'ask': m.get('ask'), 'contract': m.get('contract'), 'yield': m['premium'] / s if s else None,
                                   'short_of_goal': False}
                    row['from_menu'] = True
                else:
                    row['skip'] = menu_skips.get(sym) or ('Nothing passes your rules for this expiry' if e.isoformat() == menu_fri else 'Not on this week\u2019s menu')
            elif er and d <= er <= e:
                row['skip'] = f'Earnings {er.month}/{er.day} inside the contract: wait'
            else:
                # the rhythm's expiry first; when nothing there is worth selling (at or over your cost, with that rule), the
                # next expiries within a week, the shares staying covered until the one that pays
                tried = [e] + [x for x in h['exps'] if e < x <= e + timedelta(days=7)][:3]
                found, chained = None, False
                for e2 in tried:
                    sess2 = _sessions(clock, start_of(d), e2)
                    need2 = {'target': lo * sess2 / 5, 'goal': goal_px * math.sqrt(sess2 / sess) if goal_px else 0.0}
                    try:
                        ch = menu._chain(sym, e2)
                    except Exception:
                        ch = None
                    if not ch or not s:
                        continue
                    chained = True
                    if not live and d == day0:
                        sp = (spot or {}).get(sym)
                        try:
                            od = _open(menu, sym, ch, sp[0] if sp else s, e2, day0, now, row['contracts'], need2, h['rule'], p.get('avg_cost'), r,
                                       per_btc=sp[1] if sp else None, factor=(calib or {}).get(sym), vol=rv)
                        except Exception:
                            od = None
                        if od:
                            pk0 = od['pick']
                            row.update(open=od, price=od['s'])
                            row['pick'] = {'strike': pk0['strike'], 'premium': od['credit'] / 100 / row['contracts'], 'kind': 'open', 'delta': pk0['delta'],
                                           'bid': None, 'ask': None, 'contract': pk0['contract'], 'yield': pk0['fair'] / od['s'], 'short_of_goal': od['short_of_goal']}
                            found = (e2, sess2, need2)
                            break
                    pk = _pick(ch, s, start_of(d), e2, sess2, need2, h['rule'], p.get('avg_cost'), r, live and d == today, rv)
                    if pk:
                        row['pick'] = pk
                        found = (e2, sess2, need2)
                        break
                if found:
                    e2, sess, need2 = found
                    row['need'] = round(need2['goal'], 4)
                    if e2 != e:
                        row.update(expiry=e2.isoformat(), same_day=False, moved_from=e.isoformat(), sessions=round(sess, 2),
                                   above_cost=bool(h['rule'].get('calls_above_basis')))
                elif not chained:
                    row['skip'] = f'No {e.month}/{e.day} expiry in the chain'
                else:
                    floor = f" at or over your ${p['avg_cost']:,.2f} cost" if h['rule'].get('calls_above_basis') and p.get('avg_cost') else ''
                    row['skip'] = f"Nothing{floor} in the next week of expiries pays your target with under a 30% chance of being called"
            # the market is closed and this sale comes at the next open: limit orders to leave overnight
            if row.get('from_menu') and not live and d == day0 and s:
                sp = (spot or {}).get(sym)
                try:
                    od = _open(menu, sym, menu._chain(sym, e), sp[0] if sp else s, e, day0, now, row['contracts'],
                               {'target': lo * sess / 5, 'goal': 0.0}, h['rule'], p.get('avg_cost'), r,
                               strike=row['pick']['strike'], per_btc=sp[1] if sp else None, factor=(calib or {}).get(sym), vol=rv)
                except Exception:
                    od = None
                if od:
                    pk0 = od['pick']
                    row.update(open=od, price=od['s'])
                    row['pick'] = {**row['pick'], 'premium': od['credit'] / 100 / row['contracts'], 'kind': 'open', 'delta': pk0['delta'],
                                   'bid': None, 'ask': None}
            pk = row.get('pick')
            if pk:
                row['credit'] = round(pk['premium'] * 100 * row['contracts'], 2)
                cover = date.fromisoformat(row['expiry']) if row.get('moved_from') else None
                for d2, e2 in h['sales']:
                    if today_sales and d2 == day0 or cover and d2 <= cover:
                        continue
                    rest += pk['premium'] * 100 * math.sqrt(_sessions(clock, start_of(d2), e2) / sess)
                if today_sales:
                    today_credit += row['credit']
        if today_sales and row:
            due.append(row)
        days = []
        for i in range(5):
            d = mon + timedelta(days=i)
            e = next((e for d2, e in h['ideal'] if d2 == d), None)
            days.append({'day': d.isoformat(), 'sell': e.isoformat() if e else None, 'sold': d.isoformat() in sold_days.get(sym, ()),
                         'trading': trading_day(d)})
        rhythm.append({'symbol': sym, 'lots': h['lots'], 'open': h['open'], 'weekly': h['weekly'], 'days': days,
                       'text': rhythm_text(h['ideal'], h['weekly']), 'next': row if row and not today_sales else None})
    rhythm.sort(key=lambda x: (x['weekly'], -x['lots'], x['symbol']))
    due.sort(key=lambda x: (x.get('pick') is None, -(x.get('credit') or 0)))
    g = goal.get('goal', 0.0)
    pace = so_far + today_credit + rest
    return {'day': day0.isoformat(), 'is_today': day0 == today, 'week': mon.isoformat(), 'goal': g, 'source': goal.get('source'), 'so_far': round(so_far, 2),
            'left': round(left, 2), 'due': due, 'rhythm': rhythm, 'errors': errors, 'today_credit': round(today_credit, 2),
            'rest': round(rest, 2), 'pace': round(pace, 2), 'on_pace': bool(g) and pace >= g, 'live': live,
            'sales_left': sum(len(h['sales']) for h in holdings)}


def alert(pl, skip=(), night=False):
    """The morning alert: each call due today with its strike and price, and the week against the goal. None when
    nothing is due. After a night with orders for the open, it says to skip what those already sold."""
    rows = [x for x in pl['due'] if x.get('pick') and x['symbol'] not in skip]
    if not rows or not pl['is_today']:
        return None
    strike = lambda v: f'{v:.2f}'.removesuffix('.00')
    parts = []
    for x in rows:
        pk, n = x['pick'], x['contracts']
        when = 'today' if x['same_day'] else f"{int(x['expiry'][5:7])}/{int(x['expiry'][8:])}"
        parts.append(f"{x['symbol']} {f'{n}x ' if n > 1 else ''}${strike(pk['strike'])} for {when} at about ${pk['premium']:.2f}")
    body = ('If last night\u2019s orders filled, those are done; ' if night else '') + '; '.join(parts) + '.'
    if pl['goal']:
        body += f" This week ${pl['so_far']:,.0f} of your ${pl['goal']:,.0f} goal"
        body += f", about ${pl['pace']:,.0f} at this pace." if pl['pace'] > pl['so_far'] else '.'
    return {'title': f"Calls to sell today: about ${sum(x.get('credit') or 0 for x in rows):,.0f}", 'body': body, 'url': '/options', 'tag': 'calls'}


# ---- the night's orders: the alert, and how they did at the open ------------------------------------------------------
KEEP = 60                                   # mornings kept in the record
LEARN = 15                                  # mornings a holding's session volatility is learned from


def _md(iso):
    return f"{int(iso[5:7])}/{int(iso[8:10])}"


def night_alert(pl, skip=()):
    """The night before a market day: the orders to leave for the open. None when nothing is due at it."""
    rows = [x for x in pl['due'] if x.get('open') and x['symbol'] not in skip]
    if not rows or pl['live']:
        return None
    strike = lambda v: f'{v:.2f}'.removesuffix('.00')
    parts = []
    for x in rows:
        o = x['open']
        legs = ', '.join(('%dx ' % y['n'] if y['n'] > 1 else '') + f"${strike(y['strike'])} at ${y['limit']:.2f}" for y in o['orders'])
        when = 'today' if x['same_day'] and pl['is_today'] else f"{DAY[date.fromisoformat(x['expiry']).weekday()][:3]} {_md(x['expiry'])}"
        low = f"${o['s_low']:.2f}" + (f" (bitcoin ${o['btc_low']:,.0f})" if o.get('btc_low') else '')
        why = (' (nothing sooner pays' + (' at or over your cost)' if x.get('above_cost') else ' enough)')) if x.get('moved_from') else ''
        parts.append(f"{x['symbol']} calls for {when}{why}: {legs}. Fills if it opens at {low} or higher; about ${o['credit']:,.0f} at a flat open")
    body = 'Sell to open, limit, good for the day. ' + '. '.join(parts) + '.'
    if pl['goal']:
        body += f" This week ${pl['so_far']:,.0f} of your ${pl['goal']:,.0f} goal."
    day = DAY[date.fromisoformat(pl['day']).weekday()]
    return {'title': f"Orders for {day}’s open", 'body': body, 'url': '/options', 'tag': 'openorders'}


def remember(db, pl, alerted=False):
    """Keep the orders for the next open, for the morning check: the ones the night alert sent once it has gone out,
    else the newest."""
    rows = [x for x in pl['due'] if x.get('open')]
    if pl['live'] or not rows:
        return
    log = db.setting('open_orders', {}) or {}
    old = log.get(pl['day']) or {}
    if old.get('checked') or old.get('alerted') and not alerted:
        return
    log[pl['day']] = {'made': datetime.now().isoformat(timespec='seconds'), 'alerted': alerted, 'rows': [
        {'symbol': x['symbol'], 'expiry': x['expiry'], 'same_day': x['same_day'],
         **{k: x['open'][k] for k in ('orders', 's', 's_low', 'iv', 'iv_base', 'factor', 'sd', 'credit')}} for x in rows]}
    for k in sorted(log)[:-KEEP]:
        del log[k]
    db.set_setting('open_orders', log)


def check(db, yahoo, day, final=False):
    """A few minutes after the open: the real share price and each contract's bid and ask, whether each limit would have
    filled, how far the open came from the estimate, and the session volatility the opening prices imply. Yahoo can show
    no bids at all for the first minutes: then nothing is kept and it is tried again, until `final`, when a contract with
    no quote is kept as unknown."""
    log = db.setting('open_orders', {}) or {}
    e = log.get(day)
    if not e or e.get('checked'):
        return None
    now, quoted, rows = time.time(), False, []
    for row in e['rows']:
        exp = date.fromisoformat(row['expiry'])
        try:
            ch = yahoo.options(row['symbol'], int(datetime(exp.year, exp.month, exp.day, tzinfo=timezone.utc).timestamp()))
        except Exception:
            continue
        s = (ch.get('quote') or {}).get('regularMarketPrice')
        by = {o['strike']: o for o in ch.get('calls') or ()}
        yrs = max(theta.unix(datetime(exp.year, exp.month, exp.day, 16)) - now, 600) / (365 * 86400)
        vols, seen = [], []
        for o in row['orders']:
            q = by.get(o['strike']) or {}
            bid, ask = q.get('bid') or 0, q.get('ask') or 0
            quoted = quoted or bool(bid or ask)
            seen.append({**o, 'open_bid': bid, 'open_ask': ask, 'filled': bool(bid >= o['limit'] - 1e-9) if bid or ask else None})
            v = implied((bid + ask) / 2, s, o['strike'], yrs) if bid and ask and s else None
            if v:
                vols.append(v)
        rows.append((row, seen, s, sorted(vols)[len(vols) // 2] if vols else None))
    if not quoted and not final:
        return None
    for row, seen, s, iv in rows:
        row['orders'], row['s_open'], row['iv_open'] = seen, s, iv
        if iv and row.get('iv_base') and row['same_day']:
            row['factor_seen'] = round(iv / row['iv_base'], 3)
    e['checked'] = datetime.now().isoformat(timespec='seconds')
    db.set_setting('open_orders', log)
    return e


def calibration(db):
    """Each holding's session volatility against its last trades', from the mornings checked (at least 3)."""
    seen = defaultdict(list)
    for day, e in sorted((db.setting('open_orders', {}) or {}).items()):
        for row in e.get('rows') or ():
            if row.get('factor_seen'):
                seen[row['symbol']].append(row['factor_seen'])
    return {sym: min(max(sorted(v[-LEARN:])[len(v[-LEARN:]) // 2], 0.8), 2.0) for sym, v in seen.items() if len(v) >= 3}


def record(db):
    """How the night's orders did: mornings checked, limits that would have filled, how far the open came from the
    estimate."""
    days = [(d, e) for d, e in sorted((db.setting('open_orders', {}) or {}).items()) if e.get('checked')]
    orders = [o for _, e in days for row in e['rows'] if row.get('s_open') for o in row['orders'] if o.get('filled') is not None]
    misses = [abs(row['s_open'] / row['s'] - 1) for _, e in days for row in e['rows'] if row.get('s_open') and row.get('s')]
    last = []
    for d, e in days[-10:][::-1]:
        for row in e['rows']:
            if row.get('s_open'):
                last.append({'day': d, 'symbol': row['symbol'], 's': row['s'], 's_open': row['s_open'], 's_low': row['s_low'],
                             'orders': [{k: o.get(k) for k in ('strike', 'n', 'limit', 'fair', 'open_bid', 'open_ask', 'filled')} for o in row['orders']]})
    return {'mornings': len(days), 'orders': len(orders), 'filled': sum(1 for o in orders if o.get('filled')),
            'miss': round(sum(misses) / len(misses), 4) if misses else None, 'last': last}


def night_due(et, hour):
    """(the next market day, the moment its night alert goes out): `hour` Eastern the evening before (18 to 23) or that
    morning (0 to 9)."""
    d = et.date() if et.hour * 60 + et.minute < OPEN else et.date() + timedelta(days=1)
    while not trading_day(d):
        d += timedelta(days=1)
    at_day = d - timedelta(days=1) if hour >= 12 else d
    return d, datetime(at_day.year, at_day.month, at_day.day, int(hour), int(round((hour % 1) * 60)))
