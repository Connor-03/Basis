"""The tax center: this year's federal and state tax on your investing, worked out live from the activity your brokers
report, plus what selling now would add or save.

What it counts, in taxable accounts only (IRAs, Roth and HSA accounts are left out):
- Sales of stocks, funds and coins: each lot's gain, short-term (held a year or less) or long-term, first in first out
  as the engine sells them. Sales whose cost is unknown are listed, not counted.
- Options: a sold contract that expired or was bought back is a short-term gain or loss; a bought one is short or long by
  how long it was held. Premium on an assigned contract is already in the shares' cost or sale (the engine moves it),
  so it is not counted twice. Index options (SPX, XSP, NDX, RUT, VIX and their weeklies) are Section 1256 contracts:
  60% long-term, 40% short-term.
- Wash sales: a loss sale with the same stock bought within 30 days before or after (in any account, a put assigned
  to you included) is held back while the replacement shares are still held; bought in an IRA, it is lost.
- Dividends: qualified (taxed like long-term gains) unless the payer is a REIT, a bond, money market or option-income
  fund, or the shares were held 60 days or less; your own overrides win. Return of capital is not income. Interest,
  payments in lieu of dividends, stock lending and broker bonuses are ordinary income.

The return: your other income (wages and the rest, from the settings) plus all of the above, the standard deduction
(or your itemized total), the capital loss limit ($3,000, $1,500 filing separately) with last year's carryover, the 0%,
15% and 20% capital gains rates stacked on top of ordinary income, and the 3.8% Net Investment Income Tax. Tax on your
investing is the whole bill minus the bill on your other income alone.

Federal figures: Rev. Proc. 2024-40 (2025) and Rev. Proc. 2025-32 (2026); standard deductions as amended by the One Big
Beautiful Bill Act (IRS IR-2025-103); NIIT thresholds from the IRS NIIT page; the loss limit from IRS Topic 409.
States: New Jersey's rate schedules (NJ-1040, 2020 and after) and exemptions (GIT overview); Alabama's rates and
exemptions (revenue.alabama.gov) and its standard deduction chart (2025 Form 40 booklet, used for 2026 until a newer
one is out); any other state as a flat rate you enter. An estimate, not tax advice: your 1099s are the record.
"""
import json
from collections import defaultdict
from datetime import date, timedelta

FILINGS = ('single', 'mfj', 'mfs', 'hoh')
SHELTERED = ('roth', 'traditional', 'hsa', 'ira')            # account kinds that are not taxed year by year
INDEX_1256 = {'SPX', 'SPXW', 'XSP', 'NDX', 'NDXP', 'RUT', 'RUTW', 'VIX', 'VIXW', 'OEX', 'XEO', 'DJX'}
ORDINARY_SUBS = ('interest', 'dividend_in_lieu', 'stock_lending', 'bonus')
WASH_DAYS = 30

# (top of the bracket, rate); None is the top bracket
FED = {
    2025: {'brackets': {'single': [11925, 48475, 103350, 197300, 250525, 626350], 'mfj': [23850, 96950, 206700, 394600, 501050, 751600],
                        'mfs': [11925, 48475, 103350, 197300, 250525, 375800], 'hoh': [17000, 64850, 103350, 197300, 250500, 626350]},
           'cg': {'single': (48350, 533400), 'mfj': (96700, 600050), 'mfs': (48350, 300000), 'hoh': (64750, 566700)},
           'std': {'single': 15750, 'mfj': 31500, 'mfs': 15750, 'hoh': 23625}},
    2026: {'brackets': {'single': [12400, 50400, 105700, 201775, 256225, 640600], 'mfj': [24800, 100800, 211400, 403550, 512450, 768700],
                        'mfs': [12400, 50400, 105700, 201775, 256225, 384350], 'hoh': [17700, 67450, 105700, 201750, 256200, 640600]},
           'cg': {'single': (49450, 545500), 'mfj': (98900, 613700), 'mfs': (49450, 306850), 'hoh': (66200, 579600)},
           'std': {'single': 16100, 'mfj': 32200, 'mfs': 16100, 'hoh': 24150}},
}
RATES = [0.10, 0.12, 0.22, 0.24, 0.32, 0.35, 0.37]
NIIT_RATE = 0.038
NIIT_AT = {'single': 200000, 'mfj': 250000, 'mfs': 125000, 'hoh': 200000}
LOSS_LIMIT = {'single': 3000, 'mfj': 3000, 'mfs': 1500, 'hoh': 3000}

NJ = {'a': [(20000, .014), (35000, .0175), (40000, .035), (75000, .05525), (500000, .0637), (1000000, .0897), (None, .1075)],
      'b': [(20000, .014), (50000, .0175), (70000, .0245), (80000, .035), (150000, .05525), (500000, .0637), (1000000, .0897), (None, .1075)]}
AL = {'a': [(500, .02), (3000, .04), (None, .05)], 'b': [(1000, .02), (6000, .04), (None, .05)]}
STATES = {'none': 'No state income tax', 'nj': 'New Jersey', 'al': 'Alabama', 'flat': 'Another state (flat rate)'}


def year_table(year):
    """The newest table at or before the year (a year not published yet uses the last one)."""
    known = sorted(FED)
    return FED[max([y for y in known if y <= year] or known[:1])], max([y for y in known if y <= year] or known[:1])


def _sched(x, brackets):
    """Tax on x from [(top, rate), ...]; also the rate of its last dollar."""
    tax, lo, rate = 0.0, 0.0, brackets[0][1]
    for top, rate in brackets:
        hi = x if top is None else min(x, top)
        if hi > lo:
            tax += (hi - lo) * rate
        if top is None or x <= top:
            break
        lo = top
    return tax, rate


def _fed_brackets(t, filing):
    tops = t['brackets'][filing]
    return list(zip(tops + [None], RATES))


def federal(year, filing, ordinary, st, lt, qd, nii_base=0.0, itemized=0.0):
    """One return. ordinary: wages, interest, ordinary dividends and other income; st/lt: net short and long-term gains
    after last year's carryover; qd: qualified dividends; nii_base: the interest and dividends in it (for the NIIT)."""
    t, _ = year_table(year)
    if st >= 0 and lt >= 0:
        ord_gain, pref, st_loss, lt_loss = st, lt, 0.0, 0.0
    elif st < 0 and lt < 0:
        ord_gain, pref, st_loss, lt_loss = 0.0, 0.0, -st, -lt
    elif st < 0:
        net = st + lt
        ord_gain, pref, st_loss, lt_loss = 0.0, max(net, 0.0), max(-net, 0.0), 0.0
    else:
        net = st + lt
        ord_gain, pref, st_loss, lt_loss = max(net, 0.0), 0.0, 0.0, max(-net, 0.0)
    limit = LOSS_LIMIT[filing]
    use_st = min(st_loss, limit)
    use_lt = min(lt_loss, limit - use_st)
    deduct = use_st + use_lt
    agi = ordinary + ord_gain + pref + qd - deduct
    std = t['std'][filing]
    deduction = max(std, itemized or 0.0)
    taxable = max(0.0, agi - deduction)
    pref_all = min(pref + qd, taxable)
    ord_taxable = taxable - pref_all
    ord_tax, ord_rate = _sched(ord_taxable, _fed_brackets(t, filing))
    zero, fifteen = t['cg'][filing]
    at0 = min(pref_all, max(0.0, zero - ord_taxable))
    at15 = min(pref_all - at0, max(0.0, fifteen - ord_taxable - at0))
    at20 = pref_all - at0 - at15
    cg_tax = 0.15 * at15 + 0.20 * at20
    cg_rate = 0.20 if at20 > 0 else 0.15 if at15 > 0 or ord_taxable >= zero else 0.0
    nii = max(0.0, nii_base + ord_gain + pref - deduct)
    niit = NIIT_RATE * max(0.0, min(nii, agi - NIIT_AT[filing]))
    return {'agi': agi, 'deduction': deduction, 'standard': std, 'itemized': bool(itemized and itemized > std), 'taxable': taxable,
            'ordinary_taxable': ord_taxable, 'preferred': pref_all, 'ordinary_tax': ord_tax, 'cg_tax': cg_tax,
            'cg_bands': {'0': at0, '15': at15, '20': at20}, 'niit': niit, 'nii': nii, 'total': ord_tax + cg_tax + niit,
            'ordinary_rate': ord_rate, 'cg_rate': cg_rate, 'niit_on': niit > 0, 'loss_deduction': deduct,
            'carry_st': st_loss - use_st, 'carry_lt': lt_loss - use_lt, 'net_gain': ord_gain + pref - deduct}


def al_standard(filing, agi):
    """Alabama's standard deduction chart (2025 Form 40 booklet): full up to an AGI, then down a step per band."""
    start, top, step, floor, band = {'mfj': (26000, 8500, 175, 5000, 500), 'mfs': (13000, 4250, 88, 2500, 250),
                                     'hoh': (26000, 5200, 135, 2500, 500)}.get(filing, (26000, 3000, 25, 2500, 500))
    if agi < start:
        return top
    return max(floor, top - (int((agi - start) // band) + 1) * step)


def state(code, filing, other, interest, divs, net_gain, fed_tax, s):
    """State tax on a year with other income `other`, interest, all dividends and the federal net capital gain (after
    the loss limit). Returns (tax, details)."""
    if code == 'nj':
        # New Jersey taxes gains in their own category, short and long alike; Basis counts a net loss there as zero
        gains = max(net_gain, 0.0)
        ex = 1000 * (2 if filing == 'mfj' else 1) + 1500 * int(s.get('dependents') or 0)
        taxable = max(0.0, other + interest + divs + gains - ex)
        tax, rate = _sched(taxable, NJ['b' if filing in ('mfj', 'hoh') else 'a'])
        return tax, {'taxable': taxable, 'exemptions': ex, 'rate': rate}
    if code == 'al':
        agi = other + interest + divs + net_gain
        std = al_standard(filing, agi)
        ex = 3000 if filing in ('mfj', 'hoh') else 1500
        taxable = max(0.0, agi - std - ex - fed_tax)
        tax, rate = _sched(taxable, AL['b' if filing == 'mfj' else 'a'])
        return tax, {'taxable': taxable, 'standard': std, 'exemptions': ex, 'federal_deduction': fed_tax, 'rate': rate}
    if code == 'flat':
        rate = float(s.get('state_rate') or 0) / 100.0
        base = max(0.0, other + interest + divs + net_gain)
        return base * rate, {'taxable': base, 'rate': rate}
    return 0.0, {'rate': 0.0}


# ---- what the year holds -------------------------------------------------------------------------------------------
def _taxed(a):
    return (a.get('kind') or 'taxable') not in SHELTERED


def _und(s):
    return (s or '').rstrip('0123456789')


def _held_on(acct, sym, d, qty_now):
    """Shares of sym the account held at the end of day d, worked back from today's count through its trades."""
    q = qty_now
    for t in acct.get('trades') or ():
        if t['symbol'] == sym and t['date'] > d:
            if t['side'] in ('buy', 'in'):
                q -= t['qty'] or 0
            elif t['side'] in ('sell', 'out'):
                q += t['qty'] or 0
    return max(q, 0.0)


def _dividend_kind(sym, prof, over):
    """('qualified' | 'ordinary' | 'exempt', why) from the payer's profile and your overrides."""
    if sym in (over.get('ordinary') or ()):
        return 'ordinary', 'you marked it ordinary'
    if sym in (over.get('qualified') or ()):
        return 'qualified', 'you marked it qualified'
    p = prof or {}
    cat, ind, name = (p.get('category') or ''), (p.get('industry') or ''), (p.get('name') or '')
    if 'Muni' in cat:
        return 'exempt', 'a municipal bond fund: federally tax-exempt'
    if 'REIT' in ind:
        return 'ordinary', 'a REIT: its dividends are mostly ordinary'
    if any(k in cat for k in ('Bond', 'Money Market', 'Ultrashort', 'Derivative Income', 'Treasury', 'Government')) or \
            (p.get('bond_position') or 0) >= 0.5 or (p.get('cash_position') or 0) >= 0.5:
        return 'ordinary', 'a bond, cash or option-income fund: its payouts are ordinary'
    if any(k in name.lower() for k in ('yieldmax', 'option income', 'covered call', 'premium income', 'weeklypay', 'buywrite', 'buy-write')):
        return 'ordinary', 'an option-income fund: its payouts are ordinary'
    return 'qualified', None


def gather(db, model, year, settings, today):
    """Everything the year's return needs from the accounts, plus the details shown on the page."""
    y = str(year)
    accts = [a for a in model['accounts'] if _taxed(a)]
    kinds = {a['id']: (a.get('kind') or 'taxable') for a in model['accounts']}
    syms = set()
    for a in accts:
        for r in a.get('income_rows') or ():
            if r.get('symbol'):
                syms.add(r['symbol'])
    prof = {r['symbol']: {'name': r['name'], **{k: v for k, v in json.loads(r['profile'] or '{}').items() if v is not None}} for r in db.q(
        'SELECT symbol, name, profile FROM symbols WHERE symbol IN (%s)' % ','.join('?' * len(syms)), list(syms))} if syms else {}
    held_now = defaultdict(float)
    for p in model['positions']:
        for x in p['accounts']:
            held_now[(x['id'], p['symbol'])] += x['qty']

    # ---- sales and wash sales ----
    sales, unknown = [], []
    for a in accts:
        for r in a.get('realized') or ():
            if not r['date'].startswith(y):
                continue
            row = {'date': r['date'], 'symbol': r['symbol'], 'account': a['name'], 'account_id': a['id'], 'qty': r['qty'],
                   'proceeds': r['proceeds'], 'cost': r['cost'], 'gain': r['gain'], 'long': bool(r.get('long_term')),
                   'acquired': r.get('acquired')}
            (sales if r['gain'] is not None else unknown).append(row)
    buys = []
    for a in model['accounts']:
        for t in a.get('trades') or ():
            if t['side'] == 'buy' and (t['qty'] or 0) > 0:
                buys.append({'date': t['date'], 'symbol': t['symbol'], 'account': a['name'], 'account_id': a['id'], 'left': t['qty'],
                             'kind': kinds[a['id']], 'put': t.get('sub') == 'assignment'})
    buys.sort(key=lambda b: b['date'])
    washes = []
    for s in sorted((x for x in sales if x['gain'] < -0.005), key=lambda x: x['date']):
        d = date.fromisoformat(s['date'])
        lo, hi = (d - timedelta(days=WASH_DAYS)).isoformat(), (d + timedelta(days=WASH_DAYS)).isoformat()
        need, got, lost_q, by = s['qty'], 0.0, 0.0, []
        for b in buys:
            if b['symbol'] != s['symbol'] or not lo <= b['date'] <= hi or b['left'] <= 1e-9 or need <= 1e-9:
                continue
            if b['account_id'] == s['account_id'] and b['date'] == s['acquired']:
                continue                                       # the lot that was sold, not a replacement
            n = min(need, b['left'])
            b['left'] -= n
            need -= n
            got += n
            if b['kind'] in SHELTERED:
                lost_q += n
            by.append(f"{b['date']} in {b['account']}" + (' (put assigned)' if b['put'] else ''))
        if got <= 1e-9:
            continue
        frac = got / s['qty']
        amount = -s['gain'] * frac
        lost = -s['gain'] * (lost_q / s['qty'])
        # the replacement shares still held in a taxable account: the loss waits in their cost (sold since, it came back)
        still = any(q > 1e-9 for (aid, sym), q in held_now.items() if sym == s['symbol'] and kinds.get(aid) not in SHELTERED)
        held_back = lost + ((amount - lost) if still else 0.0)
        washes.append({'date': s['date'], 'symbol': s['symbol'], 'account': s['account'], 'loss': round(-s['gain'], 2), 'shares': round(s['qty'], 6),
                       'replaced': round(got, 6), 'amount': round(amount, 2), 'lost': round(lost, 2), 'held_back': round(held_back, 2),
                       'long': s['long'], 'by': by[:4], 'still_held': still})

    st_stock = sum(s['gain'] for s in sales if not s['long'])
    lt_stock = sum(s['gain'] for s in sales if s['long'])
    wash_st = sum(w['held_back'] for w in washes if not w['long'])
    wash_lt = sum(w['held_back'] for w in washes if w['long'])

    # ---- options ----
    st_opt = lt_opt = st_1256 = lt_1256 = 0.0
    opt_rows = []
    for a in accts:
        for r in a.get('opt_realized') or ():
            if not r['date'].startswith(y) or r.get('to_basis'):
                continue
            und = _und(r['underlying'])
            pnl = r['pnl'] or 0.0
            if und in INDEX_1256:
                st_1256 += 0.4 * pnl
                lt_1256 += 0.6 * pnl
                term = '1256'
            elif r.get('short'):
                st_opt += pnl
                term = 'short'
            else:
                opened = r.get('opened')
                long = bool(opened and (date.fromisoformat(r['date']) - date.fromisoformat(opened)).days > 365)
                if long:
                    lt_opt += pnl
                else:
                    st_opt += pnl
                term = 'long' if long else 'short'
            opt_rows.append({'date': r['date'], 'symbol': und, 'contract': r['key'], 'how': r['how'], 'pnl': round(pnl, 2), 'term': term,
                             'sold': bool(r.get('short'))})

    # ---- dividends, interest, other income ----
    divs = defaultdict(lambda: {'amount': 0.0, 'qualified': 0.0, 'ordinary': 0.0, 'exempt': 0.0, 'kind': None, 'why': None})
    interest = other_inc = roc = cil = foreign = margin_int = 0.0
    over = settings.get('dividends') or {}
    for a in accts:
        for r in a.get('income_rows') or ():
            if not r['date'].startswith(y):
                continue
            amt = r['amount'] or 0.0
            sub = r['sub']
            if sub == 'dividend' and r.get('symbol'):
                sym = r['symbol']
                kind, why = _dividend_kind(sym, prof.get(sym), over)
                dv = divs[sym]
                dv['amount'] += amt
                if kind == 'qualified':
                    # the 60-day holding rule, from the shares held 61 days before the payment against those on the day
                    on = _held_on(a, sym, r['date'], held_now.get((a['id'], sym), 0.0))
                    before = _held_on(a, sym, (date.fromisoformat(r['date']) - timedelta(days=61)).isoformat(), held_now.get((a['id'], sym), 0.0))
                    part = min(1.0, before / on) if on > 1e-9 else 1.0
                    dv['qualified'] += amt * part
                    dv['ordinary'] += amt * (1 - part)
                    if part < 0.999:
                        why = 'part held 60 days or less'
                else:
                    dv[kind] += amt
                dv['kind'], dv['why'] = kind, why or dv['why']
            elif sub == 'dividend':
                other_inc += amt
            elif sub in ORDINARY_SUBS:
                if sub == 'interest':
                    interest += amt
                else:
                    other_inc += amt
            elif sub == 'return_of_capital':
                roc += amt
            elif sub == 'cash_in_lieu':
                cil += amt
        for r in a.get('expense_rows') or ():
            if r['date'].startswith(y):
                if r['sub'] == 'margin_interest':
                    margin_int += -(r['amount'] or 0)
                elif r['sub'] == 'tax_withheld':
                    foreign += -(r['amount'] or 0)
    qualified = sum(v['qualified'] for v in divs.values())
    ordinary_div = sum(v['ordinary'] for v in divs.values()) + other_inc
    exempt = sum(v['exempt'] for v in divs.values())

    by_sym = defaultdict(lambda: {'st': 0.0, 'lt': 0.0, 'options': 0.0, 'wash': 0.0, 'sales': 0})
    for s in sales:
        b = by_sym[s['symbol']]
        b['lt' if s['long'] else 'st'] += s['gain']
        b['sales'] += 1
    for o in opt_rows:
        by_sym[o['symbol']]['options'] += o['pnl']
    for w in washes:
        by_sym[w['symbol']]['wash'] += w['held_back']
    return {
        'st_stock': st_stock, 'lt_stock': lt_stock, 'st_options': st_opt, 'lt_options': lt_opt, 'st_1256': st_1256, 'lt_1256': lt_1256,
        'cash_in_lieu': cil, 'wash_st': wash_st, 'wash_lt': wash_lt,
        'st': st_stock + st_opt + st_1256 + cil + wash_st, 'lt': lt_stock + lt_opt + lt_1256 + wash_lt,
        'qualified': qualified, 'ordinary_div': ordinary_div, 'exempt': exempt, 'interest': interest, 'roc': roc,
        'margin_interest': margin_int, 'foreign_tax': foreign,
        'washes': sorted(washes, key=lambda w: w['date'], reverse=True), 'unknown': unknown, 'options': opt_rows,
        'dividends': sorted(({'symbol': k, **{x: round(v, 2) if isinstance(v, float) else v for x, v in d.items()}} for k, d in divs.items()),
                            key=lambda x: -x['amount']),
        'by_symbol': sorted(({'symbol': k, **{x: round(v, 2) if isinstance(v, float) else v for x, v in d.items()}} for k, d in by_sym.items()),
                            key=lambda x: -abs(x['st'] + x['lt'] + x['options'])),
        'sales': len(sales),
    }


# ---- the return and what moves it --------------------------------------------------------------------------------
def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def settings_for(db, year):
    s = db.setting('tax', {}) or {}
    y = str(year)
    per = lambda k: _num((s.get(k) or {}).get(y))
    return {'filing': s.get('filing') if s.get('filing') in FILINGS else 'single', 'state': s.get('state') if s.get('state') in STATES else 'none',
            'state_rate': _num(s.get('state_rate')), 'dependents': int(_num(s.get('dependents'))), 'dividends': s.get('dividends') or {},
            'other_income': per('other_income'), 'fed_paid': per('fed_paid'), 'state_paid': per('state_paid'), 'itemized': per('itemized'),
            'carry_st': per('carry_st'), 'carry_lt': per('carry_lt'), 'last_tax': per('last_tax'), 'last_agi': per('last_agi')}


def _return(year, s, g, extra_st=0.0, extra_lt=0.0, investing=True):
    """Federal and state for the year; investing=False leaves every investment item out (your other income alone)."""
    st = (g['st'] + extra_st - s['carry_st']) if investing else 0.0
    lt = (g['lt'] + extra_lt - s['carry_lt']) if investing else 0.0
    interest = g['interest'] if investing else 0.0
    odiv = g['ordinary_div'] if investing else 0.0
    qd = g['qualified'] if investing else 0.0
    f = federal(year, s['filing'], s['other_income'] + interest + odiv, st, lt, qd, nii_base=interest + odiv + qd, itemized=s['itemized'])
    st_tax, sd = state(s['state'], s['filing'], s['other_income'], interest, odiv + qd, f['net_gain'], f['total'], s)
    return f, st_tax, sd


def build(db, model, today=None, year=None):
    today = today or model.get('today') or date.today().isoformat()
    year = int(year or today[:4])
    s = settings_for(db, year)
    g = gather(db, model, year, s, today)
    f, st_tax, sd = _return(year, s, g)
    f0, st0, _ = _return(year, s, g, investing=False)
    total = f['total'] + st_tax
    investing = total - f0['total'] - st0
    _, table_year = year_table(year)

    # payments and the safe harbor for estimated tax
    paid = s['fed_paid']
    need = 0.9 * f['total']
    if s['last_tax'] > 0:
        hi = s['last_agi'] > (75000 if s['filing'] == 'mfs' else 150000)
        need = min(need, s['last_tax'] * (1.1 if hi else 1.0))
    owe = f['total'] - paid
    safe = {'required': round(need, 2), 'paid': round(paid, 2), 'short': round(max(0.0, need - paid), 2),
            'under_1000': owe < 1000, 'uses_last_year': s['last_tax'] > 0}

    # live: what selling now would do, lot by lot (taxable accounts only)
    kinds = {a['name']: (a.get('kind') or 'taxable') for a in model['accounts']}
    t = date.fromisoformat(today)
    recent_buys = defaultdict(list)
    for a in model['accounts']:
        for tr in a.get('trades') or ():
            if tr['side'] == 'buy' and tr['date'] >= (t - timedelta(days=WASH_DAYS)).isoformat():
                recent_buys[tr['symbol']].append({'date': tr['date'], 'account': a['name']})
    open_puts = defaultdict(list)
    for a in model['accounts']:
        for o in a.get('options') or ():
            if o['qty'] < 0 and o['right'] == 'P' and o.get('status') == 'open':
                open_puts[_und(o['underlying'])].append(o['key'])
    groups = defaultdict(lambda: {'qty': 0.0, 'cost': 0.0, 'value': 0.0, 'gain': 0.0, 'lots': 0})
    soon = []
    unreal = {'st': 0.0, 'lt': 0.0}
    for p in model['positions']:
        px = p.get('price')
        if not px:
            continue
        for lot in p.get('lots') or ():
            if kinds.get(lot.get('account')) in SHELTERED or lot.get('cost') is None or lot['qty'] <= 1e-9:
                continue
            gain = lot['qty'] * px - lot['cost']
            held = (t - date.fromisoformat(lot['date'])).days if lot.get('date') else 0
            long = held > 365
            unreal['lt' if long else 'st'] += gain
            k = (p['symbol'], lot['account'], 'lt' if long else 'st')
            gr = groups[k]
            gr['qty'] += lot['qty']
            gr['cost'] += lot['cost']
            gr['value'] += lot['qty'] * px
            gr['gain'] += gain
            gr['lots'] += 1
            if not long and gain > 0 and lot.get('date'):
                turns = date.fromisoformat(lot['date']) + timedelta(days=366)
                if (turns - t).days <= 60:
                    soon.append({'symbol': p['symbol'], 'account': lot['account'], 'qty': lot['qty'], 'gain': round(gain, 2), 'acquired': lot['date'],
                                 'turns': turns.isoformat(), 'days': (turns - t).days})

    def delta(st=0.0, lt=0.0):
        f2, s2, _ = _return(year, s, g, st, lt)
        return (f2['total'] + s2) - total

    harvest = []
    for (sym, acct, term), gr in groups.items():
        if gr['gain'] > -50:
            continue
        saves = -delta(st=gr['gain']) if term == 'st' else -delta(lt=gr['gain'])
        harvest.append({'symbol': sym, 'account': acct, 'term': term, 'qty': round(gr['qty'], 6), 'loss': round(-gr['gain'], 2),
                        'value': round(gr['value'], 2), 'saves': round(saves, 2), 'bought': sorted(recent_buys.get(sym, []), key=lambda x: x['date'])[-2:],
                        'open_put': bool(open_puts.get(sym)),
                        'rebuy_after': (t + timedelta(days=WASH_DAYS + 1)).isoformat()})
    harvest.sort(key=lambda x: -x['saves'])
    for x in soon:
        x['tax_now'] = round(delta(st=x['gain']), 2)
        x['tax_then'] = round(delta(lt=x['gain']), 2)
        x['saves'] = round(x['tax_now'] - x['tax_then'], 2)
    soon.sort(key=lambda x: -x['saves'])
    sell_all = round(delta(st=unreal['st'], lt=unreal['lt']), 2)

    notes = []
    if table_year != year:
        notes.append(f'{year} federal tables are not published yet: the {table_year} brackets are used.')
    if s['state'] == 'al' and year > 2025:
        notes.append("Alabama's standard deduction is from its 2025 Form 40 booklet until a newer one is out.")
    if g['unknown']:
        notes.append(f"{len(g['unknown'])} sales have no known cost (proceeds ${sum(u['proceeds'] for u in g['unknown']):,.0f}) and are left out: "
                     'add the cost on the Activity page or check your 1099-B.')
    if g['margin_interest'] > 0:
        notes.append(f"Margin interest paid this year: ${g['margin_interest']:,.0f}. It is deductible as investment interest only if you itemize "
                     '(Form 4952), up to your net investment income.')
    if g['foreign_tax'] > 0:
        notes.append(f"Tax withheld on dividends: ${g['foreign_tax']:,.0f}. Foreign tax withheld can usually be taken as a credit; it is not counted here.")
    if g['exempt'] > 0:
        notes.append(f"Municipal bond fund dividends of ${g['exempt']:,.0f} are left out of federal tax.")
    return {
        'year': year, 'years': sorted({int(today[:4]), int(today[:4]) - 1}, reverse=True), 'as_of': today, 'table_year': table_year,
        'settings': s, 'states': STATES, 'income': g, 'federal': f, 'state_tax': st_tax, 'state': {**sd, 'code': s['state'], 'name': STATES[s['state']]},
        'total': total, 'investing': investing, 'without': {'federal': f0['total'], 'state': st0},
        'owe': {'federal': round(f['total'] - s['fed_paid'], 2), 'state': round(st_tax - s['state_paid'], 2)}, 'safe_harbor': safe,
        'harvest': harvest[:25], 'soon_long': soon[:20], 'unrealized': {k: round(v, 2) for k, v in unreal.items()}, 'sell_all': sell_all,
        'carry_next': {'st': round(f['carry_st'], 2), 'lt': round(f['carry_lt'], 2)}, 'notes': notes,
    }


def save(db, b):
    """Settings from the page: filing, state, rate and dependents for every year; the dollar amounts per year."""
    s = db.setting('tax', {}) or {}
    if b.get('filing') in FILINGS:
        s['filing'] = b['filing']
    if b.get('state') in STATES:
        s['state'] = b['state']
    for k in ('state_rate', 'dependents'):
        if k in b:
            s[k] = _num(b[k])
    y = str(int(b.get('year') or date.today().year))
    for k in ('other_income', 'fed_paid', 'state_paid', 'itemized', 'carry_st', 'carry_lt', 'last_tax', 'last_agi'):
        if k in b:
            s.setdefault(k, {})[y] = _num(b[k])
    if 'dividend' in b:                              # {symbol, kind: 'qualified' | 'ordinary' | None}
        sym, kind = str(b['dividend'].get('symbol') or '').upper(), b['dividend'].get('kind')
        d = s.setdefault('dividends', {})
        for k in ('qualified', 'ordinary'):
            d[k] = [x for x in d.get(k, []) if x != sym]
        if kind in ('qualified', 'ordinary'):
            d[kind].append(sym)
    db.set_setting('tax', s)
    return s
