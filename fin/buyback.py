"""Getting shares back after a covered call takes them.

When a short call is assigned, the shares go at its strike. The app asks once whether the owner wants them back. If
they do, that stock gets a plan: each week's options menu pitches cash-secured puts on it, so the premium keeps coming
in until a put is assigned (the price closed under its strike) and the shares are back. Each plan has its own strike
setting:

- 'below' (the default): strikes at or under the price the shares went for (the lowest strike when several calls
  were assigned at once), so the shares come back cheaper than they left.
- 'any': back in no matter what. Strikes up to today's price.
- 'max': strikes up to a price the owner sets, which may be above today's price.

A call that finished in the money but that the broker has not reported as assigned yet counts too (marked probable),
so the question can come before the weekend's sync. Answers and plans live in the setting 'buyback'. Whether the shares
are back is read from the trades every time, never stored.
"""
from datetime import date, timedelta

ASK_DAYS = 14                 # a call-away this recent is asked about, once
LIST_DAYS = 90                # and is listed on the Options page for this long
DONE_DAYS = 30                # a finished plan shows its result this long
MODES = ('below', 'any', 'max')
EPS = 1e-6


def _und(s):
    return (s or '').rstrip('0123456789')        # adjusted contracts after a split (BYND1) belong to BYND


def _strike(key):
    try:
        return float(key.rsplit(' ', 1)[1])
    except (ValueError, IndexError):
        return None


def state(db):
    s = db.setting('buyback', {}) or {}
    return {'asked': dict(s.get('asked') or {}), 'plans': dict(s.get('plans') or {})}


def _save(db, s):
    db.set_setting('buyback', s)


def events(model):
    """Every call-away in the model, one per account, stock and day, newest first."""
    out = {}

    def add(a, sym, d, key, n, premium, probable):
        k = f"{a['id']}:{sym}:{d}"
        e = out.get(k)
        if e is None:
            e = out[k] = {'key': k, 'symbol': sym, 'account': a['name'], 'account_id': a['id'], 'date': d,
                          'contracts': 0.0, 'strikes': [], 'premium': 0.0, 'probable': True, 'sold': 0.0}
        e['contracts'] += n
        e['premium'] += premium
        st = _strike(key)
        if st is not None:
            e['sold'] += st * n
            if st not in e['strikes']:
                e['strikes'].append(st)
        e['probable'] = e['probable'] and probable

    for a in model['accounts']:
        for r in a.get('opt_realized') or ():
            if r.get('short') and r.get('right') == 'C' and ('assign' in r['how'] or r['how'] == 'exercised'):
                add(a, _und(r['underlying']), r['date'], r['key'], r['qty'] or 0, r.get('premium') or 0, False)
        for o in a.get('options') or ():
            if o['qty'] < 0 and o['right'] == 'C' and o.get('status') == 'probably assigned':
                add(a, _und(o['underlying']), o['expiry'], o['key'], -o['qty'], -(o['cost'] or 0), True)
    res = []
    for e in out.values():
        e['strikes'].sort()
        e['strike'] = e['strikes'][0] if e['strikes'] else None
        e['avg_strike'] = round(e.pop('sold') / e['contracts'], 4) if e['contracts'] and e['strikes'] else e['strike']
        e['shares'] = e['contracts'] * 100
        e['premium'] = round(e['premium'], 2)
        res.append(e)
    res.sort(key=lambda e: (e['date'], e['symbol']), reverse=True)
    return res


def _buys(model, sym, since, acct_id):
    """Shares of sym put to you, or bought 100 or more at a time, after a call-away on day `since` in account acct_id:
    any later day in any account, and the same day in that account after the shares were sold. Smaller buys are
    regular buying, not the lots coming back."""
    out = []
    for a in model['accounts']:
        gone = a['id'] != acct_id
        for t in a.get('trades') or ():
            if t['symbol'] != sym:
                continue
            if t['date'] == since and a['id'] == acct_id and t['side'] == 'sell' and t.get('sub') == 'assignment':
                gone = True                      # the call-away itself: buys after it count
                continue
            if t['side'] != 'buy' or t['date'] < since or (t['date'] == since and not gone):
                continue
            if t.get('sub') != 'assignment' and (t['qty'] or 0) < 100 - EPS:
                continue
            out.append({'d': t['date'], 'qty': t['qty'] or 0, 'price': t.get('price'), 'put': t.get('sub') == 'assignment'})
    out.sort(key=lambda x: x['d'])
    return out


def progress(model, plan):
    """How far a plan has come: shares back, the puts sold on the stock since, and the result once it is done."""
    sym, since, want = plan['symbol'], plan['called'], plan['shares']
    back, cost, done_on, via_put = 0.0, 0.0, None, 0.0
    for b in _buys(model, sym, since, plan.get('account_id')):
        n = min(b['qty'], want - back)
        if n <= EPS:
            break
        back += n
        cost += n * (b['price'] or 0)
        via_put += n if b['put'] else 0
        if back >= want - EPS:
            done_on = b['d']
    closed, opened = [], []
    for a in model['accounts']:
        for r in a.get('opt_realized') or ():
            if r.get('short') and r.get('right') == 'P' and _und(r['underlying']) == sym and (r.get('opened') or r['date']) >= since:
                closed.append({'d': r['date'], 'contract': r['key'], 'qty': r['qty'], 'how': r['how'], 'amount': round(r['pnl'], 2)})
        for o in a.get('options') or ():
            if o['qty'] < 0 and o['right'] == 'P' and _und(o['underlying']) == sym and o.get('status') == 'open':
                opened.append({'contract': o['key'], 'strike': o['strike'], 'expiry': o['expiry'], 'qty': -o['qty'],
                               'premium': round(-(o['cost'] or 0), 2), 'pnl': round(o['pnl'], 2) if o.get('quoted') else None})
    kept = sum(r['amount'] for r in closed)
    collected = kept + sum(o['premium'] for o in opened)
    status = 'back' if back >= want - EPS else 'part' if back > EPS else 'waiting'
    avg = cost / back if back > EPS else None
    res = {'back': back, 'avg_back': avg, 'via_put': via_put, 'done_on': done_on, 'status': status,
           'puts_closed': closed, 'puts_open': opened, 'kept': round(kept, 2), 'collected': round(collected, 2),
           'open_contracts': sum(o['qty'] for o in opened)}
    sold = plan.get('avg_strike') or plan.get('strike')
    if avg is not None and sold is not None:
        res['per_share'] = round(sold - avg, 4)                           # how much lower the shares came back
        res['round_trip'] = round(res['per_share'] * back + kept, 2)      # that, plus the put premium kept
    return res


def _cap(plan):
    """The highest strike the plan pitches; None means today's price."""
    if plan['mode'] == 'max' and plan.get('max'):
        return float(plan['max'])
    if plan['mode'] == 'any':
        return None
    return plan.get('strike')


def plans(db, model, today, price=None):
    """Every plan with its progress, today's price and what the menu should pitch; finished ones drop off after
    DONE_DAYS."""
    out = []
    cut = (date.fromisoformat(today) - timedelta(days=DONE_DAYS)).isoformat()
    for sym, p in sorted(state(db)['plans'].items()):
        pr = progress(model, p)
        if pr['status'] == 'back' and pr['done_on'] and pr['done_on'] < cut:
            continue
        px = price(sym) if price else None
        left = max(0.0, p['shares'] - pr['back'])
        out.append({**p, **pr, 'price': px, 'cap': _cap(p), 'left': left,
                    'to_sell': max(0, int(round(left / 100)) - int(pr['open_contracts']))})
    return out


def active(db, model, today, price=None):
    """The plans the menu pitches puts for this week."""
    return [p for p in plans(db, model, today, price) if p['status'] != 'back']


def pending(db, model, today, price=None):
    """Call-aways to ask about now: recent, not answered, and not already bought back."""
    from .wheel import sells_options
    if not sells_options(db, model['accounts'], today)[0]:
        return []
    asked = state(db)['asked']
    cut = (date.fromisoformat(today) - timedelta(days=ASK_DAYS)).isoformat()
    out = []
    for e in events(model):
        if e['date'] < cut:
            break
        if e['key'] in asked:
            continue
        back = sum(b['qty'] for b in _buys(model, e['symbol'], e['date'], e['account_id']))
        if back >= e['shares'] - EPS:
            continue
        out.append({**e, 'price': price(e['symbol']) if price else None})
    return out


def recent(db, model, today, price=None):
    """Call-aways of the last LIST_DAYS that no running plan covers, with the answer given (if any)."""
    s = state(db)
    cut = (date.fromisoformat(today) - timedelta(days=LIST_DAYS)).isoformat()
    covered = {k for p in s['plans'].values() for k in p.get('events') or ()}
    out = []
    for e in events(model):
        if e['date'] < cut:
            break
        if e['key'] in covered:
            continue
        out.append({**e, 'answer': s['asked'].get(e['key']), 'price': price(e['symbol']) if price else None})
    return out


def answer(db, model, key, yes, today, mode=None, cap=None):
    """Record the answer to a call-away. Yes starts a plan for the stock, or adds the shares to a running one."""
    s = state(db)
    e = next((x for x in events(model) if x['key'] == key), None)
    if e is None:
        raise ValueError('that call-away is not in your history')
    s['asked'][key] = 'yes' if yes else 'no'
    if yes:
        sym = e['symbol']
        p = s['plans'].get(sym)
        if p and progress(model, p)['status'] != 'back':
            if key not in p['events']:
                p['events'].append(key)
                p['avg_strike'] = round(((p.get('avg_strike') or p['strike']) * p['contracts'] + e['avg_strike'] * e['contracts'])
                                        / (p['contracts'] + e['contracts']), 4)
                p['shares'] += e['shares']
                p['contracts'] += e['contracts']
                p['premium'] = round(p.get('premium', 0) + e['premium'], 2)
                p['strikes'] = sorted(set(p.get('strikes', []) + e['strikes']))
                p['strike'] = p['strikes'][0] if p['strikes'] else p.get('strike')
                p['called'] = min(p['called'], e['date'])
        else:
            p = s['plans'][sym] = {'symbol': sym, 'account': e['account'], 'account_id': e['account_id'], 'called': e['date'],
                                   'strike': e['strike'], 'strikes': e['strikes'], 'avg_strike': e['avg_strike'],
                                   'shares': e['shares'], 'contracts': e['contracts'],
                                   'premium': e['premium'], 'mode': 'below', 'max': None, 'started': today, 'events': [key]}
        if mode:
            _set_mode(p, mode, cap)
    _save(db, s)
    return s['plans'].get(e['symbol']) if yes else None


def _set_mode(p, mode, cap):
    if mode not in MODES:
        raise ValueError('mode must be one of ' + ', '.join(MODES))
    if mode == 'max':
        try:
            cap = float(cap)
        except (TypeError, ValueError):
            raise ValueError('enter the highest strike you want')
        if not cap > 0:
            raise ValueError('enter the highest strike you want')
        p['max'] = round(cap, 2)
    p['mode'] = mode


def set_mode(db, sym, mode, cap=None):
    s = state(db)
    p = s['plans'].get(sym)
    if not p:
        raise ValueError(f'no plan for {sym}')
    _set_mode(p, mode, cap)
    _save(db, s)
    return p


def stop(db, sym):
    """End a plan (or clear a finished one). The call-aways it covered stay answered."""
    s = state(db)
    p = s['plans'].pop(sym, None)
    _save(db, s)
    return bool(p)


def symbols(db, model, today):
    """Stocks that need quotes for this: running plans and recent call-aways."""
    cut = (date.fromisoformat(today) - timedelta(days=LIST_DAYS)).isoformat()
    return sorted(set(state(db)['plans']) | {e['symbol'] for e in events(model) if e['date'] >= cut})
