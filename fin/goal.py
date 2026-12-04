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
and Friday expiries sells Monday (for that afternoon), Tuesday (for Wednesday) and Thursday (for Friday).

Strikes are priced at the bid and ask while the market is open. Outside it, Yahoo's chains carry no quotes and no
usable implied volatility, so a sale is estimated from the stock's last 20 daily moves instead (taking half a day's
swings to happen in the hours the market is open), and the morning alert waits for live quotes.

Each sale due today gets a strike: the highest one that pays at least your weekly target return (target_low) for the
trading time it is open, at least 5 cents, and its share of what is left of the week's goal, with at most a 30% chance
of being called (delta). When nothing that safe pays the goal's share, it is the highest strike that pays the target,
marked short of the goal. Weekly holdings take the Monday menu's pick, so the two never differ. The rest of the week's
sales are priced from each holding's next one by the square root of the trading time each is open (time value grows
about that way), so the week's pace is an estimate at today's prices.
"""
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import options as optlib
from .market import eastern_now
from .theta import Clock, trading_day

WEEKS = 13                                  # weeks of premium on the chart, this one included
CHARGE_MONTHS = 3                           # months of interest charges averaged
MIN_PREMIUM = 0.05                          # a call paying under 5 cents a share isn't worth the cap on the shares
TOP_DELTA = 0.30                            # at most about a 30% chance of the shares being called
INTRADAY = 0.5                              # share of a day's price swings that happen while the market is open
SAME_DAY_CUTOFF = 13 * 60 + 30              # same-day calls until 1:30 PM Eastern
SELL_AT = 9 * 60 + 45                       # a day's sale is priced from 9:45 AM Eastern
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


def plan(menu, built, model, quotes, rules, goal, prices=None, now=None):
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

    clock = Clock(today, max((s_[1] for h in holdings for s_ in h['sales']), default=fri) + timedelta(days=1))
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
                goal_px = left_rest * math.sqrt(sess) / weight / 100 if weight and left_rest else 0.0
                try:
                    ch = menu._chain(sym, e)
                except Exception:
                    ch = None
                if not ch:
                    row['skip'] = f'No {e.month}/{e.day} expiry in the chain'
                elif s:
                    bars = (prices.bars.get(sym) if prices else None) or (None, None)
                    pk = _pick(ch, s, start_of(d), e, sess, {'target': lo * sess / 5, 'goal': goal_px}, h['rule'], p.get('avg_cost'), r,
                               live and d == today, realized_vol(bars[1]))
                    if pk:
                        row['pick'], row['need'] = pk, round(goal_px, 4)
                    else:
                        floor = f" at or over your ${p['avg_cost']:,.2f} cost" if h['rule'].get('calls_above_basis') and p.get('avg_cost') else ''
                        row['skip'] = f"Nothing{floor} pays your target for that expiry with under a 30% chance of being called"
            pk = row.get('pick')
            if pk:
                row['credit'] = round(pk['premium'] * 100 * row['contracts'], 2)
                for d2, e2 in h['sales']:
                    if today_sales and d2 == day0:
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


def alert(pl, skip=()):
    """The morning alert: each call due today with its strike and price, and the week against the goal. None when
    nothing is due."""
    rows = [x for x in pl['due'] if x.get('pick') and x['symbol'] not in skip]
    if not rows or not pl['is_today']:
        return None
    strike = lambda v: f'{v:.2f}'.removesuffix('.00')
    parts = []
    for x in rows:
        pk, n = x['pick'], x['contracts']
        when = 'today' if x['same_day'] else f"{int(x['expiry'][5:7])}/{int(x['expiry'][8:])}"
        parts.append(f"{x['symbol']} {f'{n}x ' if n > 1 else ''}${strike(pk['strike'])} for {when} at about ${pk['premium']:.2f}")
    body = '; '.join(parts) + '.'
    if pl['goal']:
        body += f" This week ${pl['so_far']:,.0f} of your ${pl['goal']:,.0f} goal"
        body += f", about ${pl['pace']:,.0f} at this pace." if pl['pace'] > pl['so_far'] else '.'
    return {'title': f"Calls to sell today: about ${sum(x.get('credit') or 0 for x in rows):,.0f}", 'body': body, 'url': '/options', 'tag': 'calls'}
