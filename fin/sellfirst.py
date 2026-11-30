"""What to sell first: the sales that bring a margin account to a goal, in the order that costs you the least.

The goal is one of: a fall the account can take before a margin call (everything falling together), a cushion over
maintenance, a leverage, or an amount of cash raised. Selling a holding pays down the loan by what it brings in, so the
equity stays the same while the maintenance falls by the holding's rate: a sale frees rate x value of cushion.

Order: the weakest-graded holdings first (F, D, then C and the ungraded, then B, then A, from the Stock analysis
grades), and within a grade the sale that costs the least tax this year for each dollar of cushion it frees, then the
highest maintenance rate. Each sale is priced on top of the ones before it by working the year's return again
(fin/tax.py), so a loss that takes a gain's tax away shows as the saving it is. Lots are taken losses first, then
long-term gains, then short-term gains, smallest gain first: tell the broker which lots, or it sells the oldest.
Shares under covered calls are left out (selling them would leave the call naked).
"""
import math
from datetime import date

GOALS = ('drop', 'cushion', 'leverage', 'cash')
DEFAULTS = {'drop': 25.0, 'cushion': 5000.0, 'leverage': 1.5, 'cash': 5000.0}
GRADE_TIER = {'F': 0, 'D': 1, 'C': 2, None: 2, 'B': 3, 'A': 4}
WASH_DAYS = 30


def _lots(p, acct_name, today):
    """This account's lots of a holding, in the order to sell them: losses (largest per share first), then long-term
    gains, then short-term gains (smallest per share first). A lot with no known cost goes last, gain unknown."""
    px = p.get('price') or 0
    t = date.fromisoformat(today)
    out = []
    for l in p.get('lots') or ():
        if l.get('account') != acct_name or (l.get('qty') or 0) <= 1e-9:
            continue
        held = (t - date.fromisoformat(l['date'])).days if l.get('date') else 0
        per = (px - l['cost'] / l['qty']) if l.get('cost') is not None else None
        out.append({'date': l.get('date'), 'qty': l['qty'], 'per': per, 'term': 'lt' if held > 365 else 'st'})

    def key(l):
        if l['per'] is None:
            return (3, 0)
        if l['per'] < 0:
            return (0, l['per'])
        return (1 if l['term'] == 'lt' else 2, l['per'])
    return sorted(out, key=key)


def _take(lots, shares):
    """Walk the lots for this many shares: the short- and long-term gain and the lots used."""
    st = lt = 0.0
    used, left, unknown = [], shares, False
    for l in lots:
        if left <= 1e-9:
            break
        q = min(l['qty'], left)
        left -= q
        if l['per'] is None:
            unknown = True
            used.append({'date': l['date'], 'shares': q, 'gain': None, 'term': l['term']})
            continue
        g = q * l['per']
        if l['term'] == 'lt':
            lt += g
        else:
            st += g
        used.append({'date': l['date'], 'shares': q, 'gain': round(g, 2), 'term': l['term']})
    return st, lt, used, unknown


def _need(goal, target, s):
    """Dollars of a holding at maintenance rate p still to sell, as a function of p (None: already there)."""
    if goal == 'cash':
        left = target - s['sold']
        return (lambda p: left) if left > 0.005 else None
    if goal == 'leverage':
        left = s['lmv'] - target * s['equity']
        return (lambda p: left) if left > 0.005 else None
    if goal == 'cushion':
        left = target - (s['equity'] - s['req'] - s['puts'])
        return (lambda p: left / p if p > 0 else math.inf) if left > 0.005 else None
    # drop: the fall the account takes before a call, 1 - (debt + puts) / (holdings - maintenance), raised to target
    keep = 1 - target
    top = s['debt'] + s['puts'] - keep * (s['lmv'] - s['req'])
    return (lambda p: top / (1 - keep * (1 - p))) if top > 0.005 else None


def measure(s):
    lmv, req, debt, puts, eq = s['lmv'], s['req'], s['debt'], s['puts'], s['equity']
    room = lmv - req
    drop = 1 - (debt + puts) / room if room > 0 else None
    return {'cushion': eq - req - puts, 'leverage': lmv / eq if eq > 0 else None, 'drop': max(drop, 0.0) if drop is not None else None,
            'debt': max(debt, 0.0), 'cash': max(-debt, 0.0), 'holdings': lmv}


def plan(model, mg, goal='drop', target=None, grades=None, taxer=None, wash=None, today=None, step_cap=60):
    """mg: the account's margin estimate (fin/analytics.py _margin). grades: symbol -> 'A'..'F'. taxer(st, lt): this
    year's tax with extra gains (fin/tax.py pricer), or None. wash: symbols a loss would be a wash sale on now."""
    if goal not in GOALS:
        raise ValueError('goal')
    target = float(DEFAULTS[goal] if target in (None, '') else target)
    if goal == 'drop':
        target = target / 100 if target > 1 else target
        if not 0 < target < 1:
            raise ValueError('target')
    elif target < 0 or (goal == 'leverage' and target < 1):
        raise ValueError('target')
    today = today or model.get('today') or date.today().isoformat()
    grades, wash = grades or {}, wash or set()
    acct = next((a for a in model['accounts'] if a['name'] == mg['account']), None)
    if not acct:
        raise ValueError('account')
    rates = {r['symbol']: r['pct'] for r in mg['rows'] if r.get('pct') is not None}
    puts = sum(r['req'] for r in mg['rows'] if r.get('pct') is None)
    covered = {}
    for o in acct.get('options') or ():
        if o.get('status') == 'open' and o['right'] == 'C' and o['qty'] < 0:
            covered[o['underlying']] = covered.get(o['underlying'], 0) + 100 * -o['qty']

    cands = []
    for p in model['positions']:
        here = next((x for x in p.get('accounts') or () if x['id'] == acct['id']), None)
        if not here or here['qty'] <= 1e-9 or not p.get('price'):
            continue
        sym = p['symbol']
        cov = min(covered.get(sym, 0), here['qty'])
        sellable = here['qty'] - cov
        lots = _lots(p, acct['name'], today)
        if sellable * p['price'] < 1:                   # nothing left to sell, or a sliver worth under a dollar
            continue
        cands.append({'symbol': sym, 'name': p.get('name'), 'price': p['price'], 'left': sellable, 'covered': cov,
                      'rate': rates.get(sym, 0.25), 'grade': grades.get(sym), 'lots': lots,
                      'wash': sym in wash and not sym.endswith('-USD')})

    s = {'lmv': mg['long_value'], 'req': mg['requirement'] - puts, 'puts': puts, 'debt': mg['debt'] if mg['debt'] > 0 else -(mg['equity'] - mg['long_value']),
         'equity': mg['equity'], 'sold': 0.0, 'st': 0.0, 'lt': 0.0}
    before = measure(s)
    base_tax = taxer(0.0, 0.0) if taxer else None
    steps = []

    def priced(c, need, base):
        shares = min(c['left'], max(need / c['price'], 0))
        if shares < c['left'] and c['left'] - shares > 1e-6:
            shares = min(c['left'], math.ceil(shares - 1e-9) if c['left'] >= 1 else shares)
        st, lt, used, unknown = _take(c['lots'], shares)
        if c['wash']:                                   # a loss inside the wash window waits in the new shares
            st, lt = max(st, 0.0), max(lt, 0.0)
        tax = (taxer(s['st'] + st, s['lt'] + lt) - base) if taxer else 0.0
        value = shares * c['price']
        return {'shares': shares, 'value': value, 'st': st, 'lt': lt, 'used': used, 'unknown': unknown, 'tax': tax,
                'frees': value * c['rate']}

    while len(steps) < step_cap:
        need = _need(goal, target, s)
        if need is None:
            break
        best, base = None, (taxer(s['st'], s['lt']) if taxer else 0.0)
        for c in cands:
            if c['left'] <= 1e-9:
                continue
            q = priced(c, need(c['rate']), base)
            if q['value'] <= 0:
                continue
            key = (GRADE_TIER.get(c['grade'], 2), q['tax'] / q['frees'] if q['frees'] > 0 else math.inf, -c['rate'])
            if best is None or key < best[0]:
                best = (key, c, q)
        if not best:
            break
        _, c, q = best
        c['left'] -= q['shares']
        s['lmv'] -= q['value']
        s['debt'] -= q['value']
        s['req'] -= q['frees']
        s['sold'] += q['value']
        s['st'] += q['st']
        s['lt'] += q['lt']
        after = measure(s)
        steps.append({'symbol': c['symbol'], 'name': c['name'], 'grade': c['grade'], 'rate': c['rate'], 'price': c['price'],
                      'shares': round(q['shares'], 6), 'all': c['left'] <= 1e-6, 'value': round(q['value'], 2), 'frees': round(q['frees'], 2),
                      'gain_st': round(q['st'], 2), 'gain_lt': round(q['lt'], 2), 'tax': round(q['tax'], 2) if taxer else None,
                      'lots': q['used'], 'cost_unknown': q['unknown'], 'wash': c['wash'], 'covered': c['covered'],
                      'after': {k: (round(v, 4) if isinstance(v, float) else v) for k, v in after.items()}})

    after = measure(s)
    rate = mg.get('rate') or 0
    paid_down = min(s['sold'], max(mg['debt'], 0.0))
    rest = sorted((c for c in cands if c['left'] > 1e-9), key=lambda c: (GRADE_TIER.get(c['grade'], 2), -c['rate']))
    return {'account': mg['account'], 'goal': goal, 'target': target, 'met': _need(goal, target, s) is None,
            'before': before, 'after': after, 'steps': steps, 'sold': round(s['sold'], 2),
            'tax': round(taxer(s['st'], s['lt']) - base_tax, 2) if taxer else None, 'gain_st': round(s['st'], 2), 'gain_lt': round(s['lt'], 2),
            'interest_saved': round(rate * paid_down, 2), 'rate': rate,
            'left_out': [{'symbol': c['symbol'], 'shares': c['covered']} for c in cands if c['covered']],
            'next': [{'symbol': c['symbol'], 'grade': c['grade'], 'rate': c['rate']} for c in rest[:5]],
            'graded': bool(grades)}
