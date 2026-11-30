"""The tax center: this year's federal and state tax on your investing, worked out live from the activity your brokers
report, plus every move that would make it smaller.

What it counts, in taxable accounts only (IRAs, Roth and HSA accounts are left out):
- Sales of stocks, funds and coins: each lot's gain, short-term (held a year or less) or long-term, first in first out
  as the engine sells them. Sales whose cost is unknown are listed, not counted.
- Options: a sold contract that expired or was bought back is a short-term gain or loss; a bought one is short or long by
  how long it was held. Premium on an assigned contract is already in the shares' cost or sale (the engine moves it),
  so it is not counted twice. Index options (SPX, XSP, NDX, XND, RUT, VIX and their weeklies) are Section 1256
  contracts: 60% long-term, 40% short-term.
- Wash sales: a loss sale with the same stock bought within 30 days before or after (in any account, a put assigned
  to you included) is held back while the replacement shares are still held; bought in an IRA, it is lost. Coins are
  property, not stock or securities, so the rule does not reach them (bills to change that have not passed as of 2026).
- Dividends: qualified (taxed like long-term gains) unless the payer is a REIT, a bond, money market or option-income
  fund, or the shares were held 60 days or less; your own overrides win. Return of capital is not income. Interest,
  payments in lieu of dividends, stock lending and broker bonuses are ordinary income.

The return: wages, business profit and other income from the settings plus all of the above; self-employment tax with
half of it deducted, the QBI deduction on business profit, traditional IRA and SEP or solo 401(k) contributions; the
standard deduction or itemized deductions (margin interest counted as investment interest, with the Form 4952 election
when it lowers the bill), and from 2026 up to $1,000 ($2,000 joint) of cash gifts to charity without itemizing; the
capital loss limit ($3,000, $1,500 filing separately) with last year's carryover; the 0%, 15% and 20% capital gains
rates stacked on top of ordinary income; the 3.8% Net Investment Income Tax; the foreign tax credit and the Saver's
Credit. Tax on your investing is the whole bill minus the bill on everything else alone.

The plan (moves): every way Basis can see to pay less, each priced by running the return again with it in place.
- Losses: lots under their cost (only the lots at a loss, so the broker has to be told which), coins first (they can be
  bought straight back), then holdings with no wash sale risk, then the rest, with a running total that shows where this
  year's savings stop and the rest only carries forward. Shares that hold a loss this year's wash sales held back free it
  when every share is sold.
- Gains at 0%: long-term gains that fit in the 0% band are taken for nothing and bought straight back at the higher cost.
- Waiting for long-term, a traditional IRA, the Saver's Credit, a SEP IRA or solo 401(k), IRA money over the limit, where
  to sell options, index options in place of ETF options, the trader election, and the January estimate.

Federal figures: Rev. Proc. 2024-40 (2025) and Rev. Proc. 2025-32 (2026); standard deductions as amended by the One Big
Beautiful Bill Act (IRS IR-2025-103); NIIT thresholds from the IRS NIIT page; the loss limit from IRS Topic 409.
Retirement figures: IRS Notice 2024-80 (2025) and Notice 2025-67 (2026). Social Security wage bases from the SSA.
States: New Jersey's rate schedules (NJ-1040, 2020 and after) and exemptions (GIT overview); Alabama's rates and
exemptions (revenue.alabama.gov) and its standard deduction chart (2025 Form 40 booklet, used for 2026 until a newer
one is out); any other state as a flat rate you enter. An estimate, not tax advice: your 1099s are the record.
"""
import json
from collections import defaultdict
from datetime import date, timedelta

FILINGS = ('single', 'mfj', 'mfs', 'hoh')
SHELTERED = ('roth', 'traditional', 'hsa', 'ira')            # account kinds that are not taxed year by year
INDEX_1256 = {'SPX', 'SPXW', 'XSP', 'NDX', 'NDXP', 'XND', 'RUT', 'RUTW', 'VIX', 'VIXW', 'OEX', 'XEO', 'DJX'}
ETF_OPTIONS = {'QQQ': 'NDX or XND', 'SPY': 'SPX or XSP', 'IWM': 'RUT', 'DIA': 'DJX'}   # the index option that does the same job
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
ADDL_MEDICARE_AT = {'single': 200000, 'mfj': 250000, 'mfs': 125000, 'hoh': 200000}
LOSS_LIMIT = {'single': 3000, 'mfj': 3000, 'mfs': 1500, 'hoh': 3000}
DEP_STD = (1350, 450)                  # a dependent's standard deduction: the greater of $1,350 or earned income plus $450
FTC_SIMPLE = {'single': 300, 'mfj': 600, 'mfs': 300, 'hoh': 300}   # foreign tax a 1099 reports, up to this, needs no Form 1116

# IRA, plan and Saver's Credit limits; ira_phase: the deduction's phase-out for someone covered by a plan at work;
# savers: the AGI tops of the 50%, 20% and 10% credit; qbi: (threshold, phase-in range)
LIMITS = {
    2025: {'ira': 7000, 'deferral': 23500, 'dc': 70000, 'wage_base': 176100,
           'ira_phase': {'single': (79000, 89000), 'hoh': (79000, 89000), 'mfj': (126000, 146000), 'mfs': (0, 10000)},
           'roth_phase': {'single': (150000, 165000), 'hoh': (150000, 165000), 'mfj': (236000, 246000), 'mfs': (0, 10000)},
           'savers': {'single': (23750, 25500, 39500), 'mfs': (23750, 25500, 39500), 'hoh': (35625, 38250, 59250), 'mfj': (47500, 51000, 79000)},
           'qbi': {'mfj': (394600, 100000), 'other': (197300, 50000)}},
    2026: {'ira': 7500, 'deferral': 24500, 'dc': 72000, 'wage_base': 184500,
           'ira_phase': {'single': (81000, 91000), 'hoh': (81000, 91000), 'mfj': (129000, 149000), 'mfs': (0, 10000)},
           'roth_phase': {'single': (153000, 168000), 'hoh': (153000, 168000), 'mfj': (242000, 252000), 'mfs': (0, 10000)},
           'savers': {'single': (24250, 26250, 40250), 'mfs': (24250, 26250, 40250), 'hoh': (36375, 39375, 60375), 'mfj': (48500, 52500, 80500)},
           'qbi': {'mfj': (403500, 150000), 'mfs': (201775, 75000), 'other': (201750, 75000)}},
}

NJ = {'a': [(20000, .014), (35000, .0175), (40000, .035), (75000, .05525), (500000, .0637), (1000000, .0897), (None, .1075)],
      'b': [(20000, .014), (50000, .0175), (70000, .0245), (80000, .035), (150000, .05525), (500000, .0637), (1000000, .0897), (None, .1075)]}
AL = {'a': [(500, .02), (3000, .04), (None, .05)], 'b': [(1000, .02), (6000, .04), (None, .05)]}
STATES = {'none': 'No state income tax', 'nj': 'New Jersey', 'al': 'Alabama', 'flat': 'Another state (flat rate)'}

YEARLY = ('wages', 'se_profit', 'other_income', 'fed_paid', 'state_paid', 'itemized', 'charity', 'trad_ira', 'roth_ira', 'se_plan',
          'carry_st', 'carry_lt', 'last_tax', 'last_agi')             # dollar amounts kept per year
FLAGS = ('workplace_plan', 'dependent', 'student')


def _newest(table, year):
    known = sorted(table)
    return max([y for y in known if y <= year] or known[:1])


def year_table(year):
    """The newest table at or before the year (a year not published yet uses the last one)."""
    y = _newest(FED, year)
    return FED[y], y


def limits(year):
    return LIMITS[_newest(LIMITS, year)]


def _law(v):
    """A dollar amount set by law: the word joiner keeps hide-amounts from dotting it out."""
    return f'$⁠{v:,.0f}'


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


def se_tax(year, se, wages, filing):
    """Self-employment tax on net profit se (Social Security up to the wage base, less wages already taxed, and
    Medicare), and the 0.9% Additional Medicare Tax on wages and self-employment earnings over the threshold."""
    L = limits(year)
    earn = max(0.0, se) * 0.9235
    if earn < 400:
        earn = 0.0
    tax = 0.124 * min(earn, max(0.0, L['wage_base'] - wages)) + 0.029 * earn
    at = ADDL_MEDICARE_AT[filing]
    addl = 0.009 * (max(0.0, wages - at) + max(0.0, earn - max(0.0, at - wages)))
    return tax, addl


def plan_room(year, net):
    """The most a SEP IRA and a solo 401(k) take on net self-employment earnings (profit less half the SE tax): a SEP
    25% of pay after the contribution, which is 20% of net; a solo 401(k) the yearly deferral plus that 20%."""
    L = limits(year)
    net = max(0.0, net)
    return {'sep': min(0.2 * net, L['dc']), 'solo': min(L['dc'], net, min(L['deferral'], net) + 0.2 * net)}


def federal(year, filing, ordinary, st, lt, qd, nii_base=0.0, itemized=0.0, x=None):
    """One return. ordinary: wages, business profit, interest, ordinary dividends and other income; st/lt: net short and
    long-term gains after last year's carryover; qd: qualified dividends; nii_base: the interest and dividends in it (for
    the NIIT); x: the rest (wages and se, the parts of ordinary that are pay; trad, roth and plan contributions; workplace,
    dependent and student; charity; inv_interest and inv_base, margin interest and the interest and ordinary dividends it
    can be set against; foreign tax). With margin interest to deduct, the Form 4952 election is made when it helps."""
    x = x or {}
    f = _fed(year, filing, ordinary, st, lt, qd, nii_base, itemized, x, 0.0)
    need = (x.get('inv_interest') or 0.0) - f['inv_income']
    if need > 0.5 and f['elect_room'] > 0:
        e = _fed(year, filing, ordinary, st, lt, qd, nii_base, itemized, x, need)
        if e['total'] < f['total'] - 0.005:
            return {**e, 'elect_saves': f['total'] - e['total']}
    return f


def _fed(year, filing, ordinary, st, lt, qd, nii_base, itemized, x, elect):
    t, _ = year_table(year)
    L = limits(year)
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

    # self-employment: the tax, half of it off income, then a SEP or solo 401(k) and a traditional IRA
    wages, se = x.get('wages') or 0.0, x.get('se') or 0.0
    se_t, addl = se_tax(year, se, wages, filing)
    half = se_t / 2
    net_se = max(0.0, se - half)
    plan = min(max(0.0, x.get('plan') or 0.0), plan_room(year, net_se)['solo'])
    earned = max(0.0, wages + net_se - plan)
    magi = ordinary + ord_gain + pref + qd - deduct - half - plan
    ira_cap = min(L['ira'], earned)
    trad_in = min(max(0.0, x.get('trad') or 0.0), ira_cap)
    roth_in = min(max(0.0, x.get('roth') or 0.0), max(0.0, ira_cap - trad_in))
    ira = trad_in
    if x.get('workplace') and ira:
        lo, hi = L['ira_phase'][filing]
        ira *= max(0.0, min(1.0, (hi - magi) / (hi - lo)))
    agi = magi - ira

    # deductions: the standard one (limited for a dependent) or itemized, whichever is more
    std = t['std'][filing]
    if x.get('dependent'):
        std = min(std, max(DEP_STD[0], wages + net_se + DEP_STD[1]))
    inv_income = (x.get('inv_base') or 0.0) + ord_gain        # interest, ordinary dividends and the net short-term gain
    elect_room = pref + qd
    elect = min(elect, elect_room)
    inv_int = x.get('inv_interest') or 0.0
    inv_ded = min(inv_int, inv_income + elect)
    charity = max(0.0, x.get('charity') or 0.0)
    item = (itemized or 0.0) + inv_ded + (max(0.0, charity - 0.005 * agi) if year >= 2026 else charity)
    char_std = min(charity, 2000.0 if filing == 'mfj' else 1000.0) if year >= 2026 else 0.0
    if item > std + char_std:
        deduction, used, char_std = item, True, 0.0
    else:
        deduction, used, inv_ded, elect = std + char_std, False, 0.0, 0.0
    pre = max(0.0, agi - deduction)
    pref0 = pref + qd - elect

    # the QBI deduction on business profit: 20%, at least $400 from 2026, phased out past the threshold (Basis assumes no
    # employees' wages or property to keep it, as for a one-person business), never over 20% of taxable income less gains
    qbi_inc = max(0.0, se - half - plan)
    q = 0.2 * qbi_inc
    if year >= 2026 and qbi_inc >= 1000:
        q = max(q, 400.0)
    th, rng = L['qbi'].get(filing) or L['qbi']['other']
    if pre > th:
        q *= max(0.0, 1 - (pre - th) / rng)
    q = min(q, 0.2 * max(0.0, pre - pref0))
    taxable = max(0.0, pre - q)

    pref_all = min(pref0, taxable)
    ord_taxable = taxable - pref_all
    ord_tax, ord_rate = _sched(ord_taxable, _fed_brackets(t, filing))
    zero, fifteen = t['cg'][filing]
    at0 = min(pref_all, max(0.0, zero - ord_taxable))
    at15 = min(pref_all - at0, max(0.0, fifteen - ord_taxable - at0))
    at20 = pref_all - at0 - at15
    cg_tax = 0.15 * at15 + 0.20 * at20
    cg_rate = 0.20 if at20 > 0 else 0.15 if at15 > 0 or ord_taxable >= zero else 0.0
    income_tax = ord_tax + cg_tax

    # credits: foreign tax, then the Saver's Credit on up to $2,000 a person put in an IRA (not for a student or a dependent)
    ftc = min(x.get('foreign') or 0.0, income_tax)
    savers, savers_rate = 0.0, 0.0
    put_in = min(trad_in + roth_in, 2000.0 * (2 if filing == 'mfj' else 1))
    if not x.get('dependent') and not x.get('student'):
        a, b, c = L['savers'][filing]
        savers_rate = .5 if agi <= a else .2 if agi <= b else .1 if agi <= c else 0.0
        savers = min(savers_rate * put_in, max(0.0, income_tax - ftc))
    nii = max(0.0, nii_base + ord_gain + pref - deduct - inv_ded)
    niit = NIIT_RATE * max(0.0, min(nii, agi - NIIT_AT[filing]))
    total = income_tax - ftc - savers + niit + se_t + addl
    return {'agi': agi, 'magi': magi, 'deduction': deduction, 'standard': std, 'itemized': used, 'itemized_total': item, 'taxable': taxable,
            'ordinary_taxable': ord_taxable, 'preferred': pref_all, 'ordinary_tax': ord_tax, 'cg_tax': cg_tax,
            'cg_bands': {'0': at0, '15': at15, '20': at20}, 'niit': niit, 'nii': nii, 'total': total, 'income_tax': income_tax,
            'ordinary_rate': ord_rate, 'cg_rate': cg_rate, 'niit_on': niit > 0, 'loss_deduction': deduct,
            'carry_st': st_loss - use_st, 'carry_lt': lt_loss - use_lt, 'net_gain': ord_gain + pref - deduct,
            'se_tax': se_t, 'addl_medicare': addl, 'half_se': half, 'plan': plan, 'ira': ira, 'ira_in': trad_in, 'roth_in': roth_in,
            'earned': earned, 'qbi': q, 'inv_income': inv_income, 'inv_interest': inv_ded, 'inv_carry': max(0.0, inv_int - inv_ded) if used else 0.0,
            'elect': elect, 'elect_room': elect_room, 'elect_saves': 0.0, 'charity_std': char_std, 'ftc': ftc,
            'savers': savers, 'savers_rate': savers_rate}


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


def _coin(sym, kind):
    """A coin held as itself (not a fund that holds coins): property, outside the wash sale rule."""
    return kind == 'crypto' or (sym or '').endswith('-USD')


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
            if t['side'] == 'buy' and (t['qty'] or 0) > 0 and not _coin(t['symbol'], kinds[a['id']]):
                buys.append({'date': t['date'], 'symbol': t['symbol'], 'account': a['name'], 'account_id': a['id'], 'left': t['qty'],
                             'kind': kinds[a['id']], 'put': t.get('sub') == 'assignment'})
    buys.sort(key=lambda b: b['date'])
    washes = []
    for s in sorted((x for x in sales if x['gain'] < -0.005 and not _coin(x['symbol'], kinds[x['account_id']])), key=lambda x: x['date']):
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
    waiting = defaultdict(lambda: {'st': 0.0, 'lt': 0.0})          # held back in shares still held: free when they are sold
    for w in washes:
        if w['still_held'] and w['held_back'] - w['lost'] > 0.005:
            waiting[w['symbol']]['lt' if w['long'] else 'st'] += w['held_back'] - w['lost']

    # ---- options ----
    st_opt = lt_opt = st_1256 = lt_1256 = 0.0
    etf_opt = defaultdict(float)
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
            if und in ETF_OPTIONS and term == 'short':
                etf_opt[und] += pnl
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

    # how much trading the taxable accounts did (coins aside): the trader election needs it to be a business
    stock_trades = [t for a in accts if (a.get('kind') or 'taxable') != 'crypto' for t in a.get('trades') or () if t['date'].startswith(y)]
    opt_trades = [r for a in accts for r in a.get('opt_realized') or () if r['date'].startswith(y)]
    return {
        'st_stock': st_stock, 'lt_stock': lt_stock, 'st_options': st_opt, 'lt_options': lt_opt, 'st_1256': st_1256, 'lt_1256': lt_1256,
        'cash_in_lieu': cil, 'wash_st': wash_st, 'wash_lt': wash_lt,
        'st': st_stock + st_opt + st_1256 + cil + wash_st, 'lt': lt_stock + lt_opt + lt_1256 + wash_lt,
        'qualified': qualified, 'ordinary_div': ordinary_div, 'exempt': exempt, 'interest': interest, 'roc': roc,
        'margin_interest': margin_int, 'foreign_tax': foreign,
        'washes': sorted(washes, key=lambda w: w['date'], reverse=True), 'unknown': unknown, 'options': opt_rows,
        'waiting': {k: {x: round(v, 2) for x, v in d.items()} for k, d in waiting.items()},
        'etf_options': {k: round(v, 2) for k, v in etf_opt.items()},
        'trading': {'trades': len(stock_trades) + len(opt_trades), 'days': len({t['date'] for t in stock_trades} | {r['date'] for r in opt_trades})},
        'dividends': sorted(({'symbol': k, **{x: round(v, 2) if isinstance(v, float) else v for x, v in d.items()}} for k, d in divs.items()),
                            key=lambda x: -x['amount']),
        'by_symbol': sorted(({'symbol': k, **{x: round(v, 2) if isinstance(v, float) else v for x, v in d.items()}} for k, d in by_sym.items()),
                            key=lambda x: -abs(x['st'] + x['lt'] + x['options'])),
        'sales': len(sales),
    }


def roth_seen(model, year):
    """Money deposited from a bank or brokerage into Roth accounts during the year: contributions, most likely (one made
    before April 15 may be for the year before)."""
    y = str(year)
    return round(sum(r['amount'] for a in model['accounts'] if (a.get('kind') or '') == 'roth' for r in a.get('flow_rows') or ()
                     if r.get('sub') == 'bank' and (r.get('amount') or 0) > 0 and r['date'].startswith(y)), 2)


# ---- the return and what moves it --------------------------------------------------------------------------------
def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def settings_for(db, year):
    s = db.setting('tax', {}) or {}
    y = str(year)
    out = {'filing': s.get('filing') if s.get('filing') in FILINGS else 'single', 'state': s.get('state') if s.get('state') in STATES else 'none',
           'state_rate': _num(s.get('state_rate')), 'dependents': int(_num(s.get('dependents'))), 'dividends': s.get('dividends') or {}}
    for k in YEARLY:
        out[k] = _num((s.get(k) or {}).get(y))
    for k in FLAGS:
        out[k] = bool(s.get(k))
    out['has'] = {k: y in (s.get(k) or {}) for k in YEARLY}
    out['saved'] = any(out['has'].values())
    return out


def _return(year, s, g, extra_st=0.0, extra_lt=0.0, investing=True, more=None):
    """Federal and state for the year; investing=False leaves every investment item out (your other income alone).
    more: odiv (ordinary dividends added or taken away), trad, roth and plan (contributions added)."""
    more = more or {}
    st = (g['st'] + extra_st - s['carry_st']) if investing else 0.0
    lt = (g['lt'] + extra_lt - s['carry_lt']) if investing else 0.0
    interest = g['interest'] if investing else 0.0
    odiv = (g['ordinary_div'] + more.get('odiv', 0.0)) if investing else 0.0
    qd = g['qualified'] if investing else 0.0
    other = s['wages'] + s['se_profit'] + s['other_income']
    x = {'wages': s['wages'], 'se': s['se_profit'], 'trad': s['trad_ira'] + more.get('trad', 0.0), 'roth': s['roth_ira'] + more.get('roth', 0.0),
         'plan': s['se_plan'] + more.get('plan', 0.0), 'workplace': s['workplace_plan'], 'dependent': s['dependent'], 'student': s['student'],
         'charity': s['charity'], 'inv_interest': g['margin_interest'] if investing else 0.0, 'inv_base': interest + odiv,
         'foreign': g['foreign_tax'] if investing else 0.0}
    f = federal(year, s['filing'], other + interest + odiv, st, lt, qd, nii_base=interest + odiv + qd, itemized=s['itemized'], x=x)
    st_tax, sd = state(s['state'], s['filing'], other, interest, odiv + qd, f['net_gain'], f['total'] - f['se_tax'] - f['addl_medicare'], s)
    return f, st_tax, sd


def pricer(db, model, today=None):
    """This year's federal and state tax with extra short- and long-term gains: a function (st, lt) -> dollars, for
    pricing sales the way the plan prices its moves (fin/sellfirst.py). Also the symbols a loss sold now would be a
    wash sale on (bought in the last 30 days, or with a short put open), coins left out."""
    today = today or model.get('today') or date.today().isoformat()
    year = int(today[:4])
    s = settings_for(db, year)
    if not s['has']['roth_ira']:
        s['roth_ira'] = roth_seen(model, year)
    g = gather(db, model, year, s, today)

    def total(st=0.0, lt=0.0):
        f, st_tax, _ = _return(year, s, g, st, lt)
        return f['total'] + st_tax
    hv = _holdings(model, today)
    wash = {sym for sym in set(hv['recent']) | set(hv['open_puts']) if not sym.endswith('-USD')}
    return total, wash


def build(db, model, today=None, year=None):
    today = today or model.get('today') or date.today().isoformat()
    year = int(year or today[:4])
    s = settings_for(db, year)
    seen = roth_seen(model, year)
    if not s['has']['roth_ira']:
        s['roth_ira'] = seen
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

    live = _holdings(model, today)
    plan = _plan(year, today, s, g, f, total, live, safe, model)

    notes = []
    if table_year != year:
        notes.append(f'{year} federal tables are not published yet: the {table_year} brackets are used.')
    if s['state'] == 'al' and year > 2025:
        notes.append("Alabama's standard deduction is from its 2025 Form 40 booklet until a newer one is out.")
    if g['unknown']:
        notes.append(f"{len(g['unknown'])} sales have no known cost (proceeds ${sum(u['proceeds'] for u in g['unknown']):,.0f}) and are left out: "
                     'add the cost on the Activity page or check your 1099-B.')
    if g['margin_interest'] > 0:
        if f['itemized'] and f['inv_interest'] > 0:
            notes.append(f"Margin interest of ${f['inv_interest']:,.0f} is deducted as investment interest (Form 4952)"
                         + (f", with ${f['elect']:,.0f} of qualified dividends and long-term gains taxed as ordinary income so more of it counts "
                            f"(the Form 4952 election), which lowers the bill by ${f['elect_saves']:,.0f}" if f['elect'] > 0 else '')
                         + (f". The other ${f['inv_carry']:,.0f} carries to next year." if f['inv_carry'] > 0.5 else '.'))
        else:
            notes.append(f"Margin interest paid this year: ${g['margin_interest']:,.0f}. It counts only when you itemize, and here itemizing "
                         'comes to less than the standard deduction. Add your other itemized deductions in the settings if you have them.')
    if g['foreign_tax'] > 0:
        notes.append(f"Foreign tax withheld on dividends (${g['foreign_tax']:,.0f}) is taken as a credit."
                     + (f" Over {_law(FTC_SIMPLE[s['filing']])} it needs Form 1116, which can allow less." if g['foreign_tax'] > FTC_SIMPLE[s['filing']] else ''))
    if g['exempt'] > 0:
        notes.append(f"Municipal bond fund dividends of ${g['exempt']:,.0f} are left out of federal tax.")
    if s['se_profit'] > 0 and f['taxable'] > (limits(year)['qbi'].get(s['filing']) or limits(year)['qbi']['other'])[0]:
        notes.append('Your income is past the QBI threshold: Basis phases the deduction out as for a business with no employees or '
                     'property. A business that pays wages or owns equipment can keep more of it.')
    if s['dependent']:
        notes.append(f"Claimed as a dependent and under 19 (or under 24 and a full-time student): investment income over {_law(2 * DEP_STD[0])} "
                     "can be taxed at your parents' rate (the kiddie tax, Form 8615). Basis doesn't work that out.")
    if s['state'] != 'none' and (f['ira'] > 0 or f['plan'] > 0):
        notes.append('State tax here does not take off IRA or business retirement plan contributions.')
    if any(_coin(r['symbol'], '') and r['st'] + r['lt'] < 0 for r in g['by_symbol']):
        notes.append('Coins sold at a loss count even when bought straight back: the wash sale rule covers stock and securities, not coins.')
    return {
        'year': year, 'years': sorted({int(today[:4]), int(today[:4]) - 1}, reverse=True), 'as_of': today, 'table_year': table_year,
        'settings': s, 'roth_seen': seen, 'limits': {'ira': limits(year)['ira']}, 'states': STATES, 'income': g, 'federal': f, 'state_tax': st_tax,
        'state': {**sd, 'code': s['state'], 'name': STATES[s['state']]},
        'total': total, 'investing': investing, 'without': {'federal': f0['total'], 'state': st0},
        'owe': {'federal': round(f['total'] - s['fed_paid'], 2), 'state': round(st_tax - s['state_paid'], 2)}, 'safe_harbor': safe,
        'plan': plan, 'harvest': plan['losses'], 'soon_long': plan['soon'], 'unrealized': live['unrealized'], 'sell_all': plan['sell_all'],
        'carry_next': {'st': round(f['carry_st'], 2), 'lt': round(f['carry_lt'], 2)}, 'notes': notes,
    }


# ---- the plan: every move, priced by working the return again --------------------------------------------------
def _holdings(model, today):
    """Taxable lots at today's prices: lots at a loss grouped to sell, long-term lots at a gain, every lot of a symbol,
    and the wash sale traps around each symbol."""
    kinds = {a['name']: (a.get('kind') or 'taxable') for a in model['accounts']}
    kind_id = {a['id']: (a.get('kind') or 'taxable') for a in model['accounts']}
    t = date.fromisoformat(today)
    since = (t - timedelta(days=WASH_DAYS)).isoformat()
    recent = defaultdict(list)
    for a in model['accounts']:
        for tr in a.get('trades') or ():
            if tr['side'] == 'buy' and tr['date'] >= since:
                recent[tr['symbol']].append({'date': tr['date'], 'account': a['name'], 'ira': (a.get('kind') or 'taxable') in SHELTERED})
    open_puts = defaultdict(list)
    for a in model['accounts']:
        for o in a.get('options') or ():
            if o['qty'] < 0 and o['right'] == 'P' and o.get('status') == 'open':
                open_puts[_und(o['underlying'])].append(o['key'])
    in_ira = {p['symbol'] for p in model['positions'] for x in p['accounts'] if kind_id.get(x['id']) in SHELTERED and x['qty'] > 1e-9}
    losers = defaultdict(lambda: {'qty': 0.0, 'cost': 0.0, 'value': 0.0, 'gain': 0.0, 'lots': []})
    every = defaultdict(lambda: {'st': 0.0, 'lt': 0.0, 'qty': 0.0, 'value': 0.0, 'accounts': set(), 'coin': False})
    winners, soon = [], []
    unreal = {'st': 0.0, 'lt': 0.0}
    for p in model['positions']:
        px = p.get('price')
        if not px:
            continue
        for lot in p.get('lots') or ():
            kind = kinds.get(lot.get('account'))
            if kind in SHELTERED or lot.get('cost') is None or lot['qty'] <= 1e-9:
                continue
            gain = lot['qty'] * px - lot['cost']
            held = (t - date.fromisoformat(lot['date'])).days if lot.get('date') else 0
            term = 'lt' if held > 365 else 'st'
            coin = _coin(p['symbol'], kind)
            unreal[term] += gain
            ev = every[p['symbol']]
            ev[term] += gain
            ev['qty'] += lot['qty']
            ev['value'] += lot['qty'] * px
            ev['accounts'].add(lot['account'])
            ev['coin'] = coin
            if gain < 0:
                gr = losers[(p['symbol'], lot['account'], term)]
                gr['qty'] += lot['qty']
                gr['cost'] += lot['cost']
                gr['value'] += lot['qty'] * px
                gr['gain'] += gain
                gr['coin'] = coin
                if lot.get('date'):
                    gr['lots'].append(lot['date'])
            elif term == 'lt' and gain > 0:
                winners.append({'symbol': p['symbol'], 'account': lot['account'], 'acquired': lot.get('date'), 'qty': lot['qty'], 'value': lot['qty'] * px,
                                'gain': gain, 'price': px, 'coin': coin})
            if term == 'st' and gain > 0 and lot.get('date'):
                turns = date.fromisoformat(lot['date']) + timedelta(days=366)
                if (turns - t).days <= 60:
                    soon.append({'symbol': p['symbol'], 'account': lot['account'], 'qty': lot['qty'], 'gain': round(gain, 2), 'acquired': lot['date'],
                                 'turns': turns.isoformat(), 'days': (turns - t).days})
    return {'losers': losers, 'every': every, 'winners': winners, 'soon': soon, 'unrealized': {k: round(v, 2) for k, v in unreal.items()},
            'recent': recent, 'open_puts': open_puts, 'in_ira': in_ira}


def _plan(year, today, s, g, f, total, live, safe, model):
    L = limits(year)
    t = date.fromisoformat(today)
    dec31, jan15, apr15, oct15 = f'{year}-12-31', f'{year + 1}-01-15', f'{year + 1}-04-15', f'{year + 1}-10-15'
    this_year = today <= dec31
    has_ira = any((a.get('kind') or '') in SHELTERED for a in model['accounts'])

    def bill(st=0.0, lt=0.0, **more):
        f2, s2, _ = _return(year, s, g, st, lt, more=more)
        return f2['total'] + s2, f2

    def fed_only(st=0.0, lt=0.0):
        f2 = _return(year, s, g, st, lt)[0]
        return f2['total'], f2['carry_st'] + f2['carry_lt']

    moves = []

    # ---- losses: what to sell, in the order to sell it, with the running total ----
    cands = []
    for (sym, acct, term), gr in live['losers'].items():
        if gr['gain'] > -50:
            continue
        cands.append({'symbol': sym, 'accounts': [acct], 'term': term, 'qty': gr['qty'], 'value': gr['value'], 'st': gr['gain'] if term == 'st' else 0.0,
                      'lt': gr['gain'] if term == 'lt' else 0.0, 'lots': sorted(gr['lots']), 'coin': gr['coin'], 'every': False, 'freed': 0.0})
    for sym, w in (g.get('waiting') or {}).items():
        ev = live['every'].get(sym)
        if not ev or ev['coin']:
            continue
        st_all, lt_all = ev['st'] - w['st'], ev['lt'] - w['lt']
        mine = sum(c['st'] + c['lt'] for c in cands if c['symbol'] == sym)
        if st_all + lt_all < min(-50.0, mine - 1.0):
            cands = [c for c in cands if c['symbol'] != sym]
            cands.append({'symbol': sym, 'accounts': sorted(ev['accounts']), 'term': 'every', 'qty': ev['qty'], 'value': ev['value'], 'st': st_all, 'lt': lt_all,
                          'lots': [], 'coin': False, 'every': True, 'freed': w['st'] + w['lt']})
    for c in cands:
        sym = c['symbol']
        if c['coin']:
            c.update(bought=[], open_put=False, in_ira=False, tier=0, rebuy=today)
            continue
        own = {(a, d) for a in c['accounts'] for d in c['lots']}
        bought = [b for b in live['recent'].get(sym, []) if (b['account'], b['date']) not in own and not (c['every'] and not b['ira'])]
        c.update(bought=sorted(bought, key=lambda b: b['date'])[-3:], open_put=bool(live['open_puts'].get(sym)), in_ira=sym in live['in_ira'],
                 rebuy=(t + timedelta(days=WASH_DAYS + 1)).isoformat())
        c['tier'] = 2 if c['bought'] or c['open_put'] else 1
    cands.sort(key=lambda c: (c['tier'], c['st'] + c['lt']))
    run_st = run_lt = 0.0
    prev = total
    for c in cands:
        run_st += c['st']
        run_lt += c['lt']
        now, f2 = bill(run_st, run_lt)
        c['saves'] = round(prev - now, 2)
        c['running'] = round(total - now, 2)
        c['loss'] = round(-(c['st'] + c['lt']), 2)
        prev = now
    enough = -1
    for i, c in enumerate(cands):
        if c['saves'] >= max(1.0, 0.002 * c['loss']):
            enough = i
    for i, c in enumerate(cands):
        c['carry'] = i > enough
        for k in ('qty', 'value', 'st', 'lt', 'freed'):
            c[k] = round(c[k], 6 if k == 'qty' else 2)
    use = cands[:enough + 1]
    loss_st, loss_lt = sum(c['st'] for c in use), sum(c['lt'] for c in use)
    saved_losses = round(total - bill(loss_st, loss_lt)[0], 2) if use else 0.0
    carry_all = 0.0
    if cands:
        fa = bill(run_st, run_lt)[1]
        carry_all = round(fa['carry_st'] + fa['carry_lt'] - f['carry_st'] - f['carry_lt'], 2)
    if cands and this_year:
        moves.append({'key': 'losses', 'title': 'Take losses before the year ends', 'by': dec31, 'saves': saved_losses, 'kind': 'now',
                      'do': ((f"Sell the holding at the top of this list: its loss" if len(use) == 1 else f"Sell the {len(use)} holdings at the top of this list: their losses")
                             + (' wipes' if len(use) == 1 else ' wipe') + " out this year's gains and" + (' takes' if len(use) == 1 else ' take') + f" up to {_law(LOSS_LIMIT[s['filing']])} off your other income. " if use else
                             (f"This year's gains are already wiped out and the {_law(LOSS_LIMIT[s['filing']])} against other income is used, " if f['carry_st'] + f['carry_lt'] > 0
                              else 'At the income in your settings these losses save nothing this year, ')
                             + 'so they would carry into next year and wipe out gains then. ')
                            + (f"Losses past that carry into next year ({money_text(carry_all)} if you sold them all). " if carry_all > 0.5 and use else '')
                            + 'Tell your broker which lots to sell (the ones listed): it sells the oldest first unless you choose. '
                            + 'Coins can be bought straight back; a stock or fund needs 31 days, in every account, or the loss waits.',
                      'rows': cands[:60], 'enough': enough + 1})

    # ---- gains at 0%: fill the 0% band with long-term gains and buy straight back ----
    gains = sorted(live['winners'], key=lambda w: -(w['gain'] / w['value']) if w['value'] else 0)
    avail = sum(w['gain'] for w in gains)

    def room_at(est, elt):
        # free means no federal tax and no loss carryover used up (a loss carried forward would save tax later)
        base, carry = fed_only(est, elt)

        def free(x):
            tx, cx = fed_only(est, elt + x)
            return tx - base <= max(1.0, 0.002 * x) and cx >= carry - 1.0
        if free(avail):
            return avail
        lo, hi = 0.0, avail
        for _ in range(40):
            mid = (lo + hi) / 2
            if free(mid):
                lo = mid
            else:
                hi = mid
        return lo

    if this_year and s['saved'] and avail >= 100:
        room, at_st, at_lt, trade_off = room_at(loss_st, loss_lt), loss_st, loss_lt, None
        net = g['st'] + g['lt'] - s['carry_st'] - s['carry_lt']
        if room < 500 and net + loss_st + loss_lt < 0:
            # the losses past this year's gains would only be eaten by these gains: stop the losses at the gains instead
            k_st = k_lt = 0.0
            for c in use:
                if net + k_st + k_lt + c['st'] + c['lt'] < 0:
                    break
                k_st += c['st']
                k_lt += c['lt']
            r0 = room_at(k_st, k_lt)
            if r0 > room + 500:
                trade_off = round(bill(k_st, k_lt)[0] - bill(loss_st, loss_lt)[0], 2)
                room, at_st, at_lt = r0, k_st, k_lt
        if room >= 100:
            take, left = [], room
            for w in gains:
                if left <= 1:
                    break
                part = min(1.0, left / w['gain'])
                take.append({'symbol': w['symbol'], 'account': w['account'], 'acquired': w['acquired'], 'qty': round(w['qty'] * part, 6),
                             'value': round(w['value'] * part, 2), 'gain': round(w['gain'] * part, 2), 'coin': w['coin'], 'all': part > 0.999})
                left -= w['gain'] * part
            taken = sum(x['gain'] for x in take)
            before = bill(at_st, at_lt)
            after = bill(at_st, at_lt + taken)
            cost_now = round(after[0] - before[0], 2)
            moves.append({'key': 'zero', 'title': 'Take gains at 0%', 'by': dec31, 'later': round(0.15 * taken, 2), 'cost_now': cost_now, 'kind': 'now',
                          'amount': round(taken, 2), 'trade_off': trade_off, 'rows': take,
                          'do': f"Your income leaves room for {money_text(taken)} of long-term gains taxed at 0% this year. Sell these lots and buy them "
                                'straight back: the gain is taxed at nothing and the new, higher cost means a later sale owes less (the wash sale rule only '
                                'stops losses). '
                                + (f"It does cost {money_text(cost_now)} in {STATES[s['state']]} tax now. " if cost_now > 0.5 and s['state'] != 'none' else '')
                                + (f"To make room, stop the losses above once they match your gains: the last of them would have saved "
                                   f"{money_text(trade_off)} now. " if trade_off else '')
                                + 'A higher income can change things tied to it, like financial aid or health insurance credits.'})

    # ---- waiting for long-term ----
    soon = live['soon']
    for x in soon:
        x['tax_now'] = round(bill(st=x['gain'])[0] - total, 2)
        x['tax_then'] = round(bill(lt=x['gain'])[0] - total, 2)
        x['saves'] = round(x['tax_now'] - x['tax_then'], 2)
    soon.sort(key=lambda x: -x['saves'])
    soon = [x for x in soon if x['saves'] >= 1]
    if soon:
        moves.append({'key': 'wait', 'title': 'Wait for long-term before selling', 'by': min(x['turns'] for x in soon), 'saves': round(sum(x['saves'] for x in soon), 2),
                      'kind': 'if', 'rows': soon[:20],
                      'do': 'These gains turn long-term within 60 days. If you plan to sell, selling after the date shown taxes the gain at the long-term rate.'})

    # ---- retirement money: a traditional IRA, the Saver's Credit, a plan for business profit ----
    earned = f['earned']
    if s['saved'] and earned > 0 and today <= apr15:
        room = max(0.0, min(L['ira'], earned) - f['ira_in'] - f['roth_in'])
        if room >= 50:
            cut = round(total - bill(trad=room)[0], 2)
            if cut >= 1:
                rate = round(f['ordinary_rate'] * 100)
                moves.append({'key': 'ira', 'title': 'Put money in a traditional IRA', 'by': apr15, 'saves': cut, 'kind': 'now', 'amount': round(room, 2),
                              'do': f"You can still put {money_text(room)} in an IRA for {year}. In a traditional IRA it comes off this year's income "
                                    "and is taxed when you take it out in retirement."
                                    + (f" With your top rate at {rate}%, a Roth usually comes out ahead: no deduction now, nothing owed on it ever again."
                                       if rate <= 12 else '')
                                    + (' Covered by a plan at work, the deduction shrinks as income rises.' if s['workplace_plan'] else '')})
            if not s['dependent'] and not s['student']:
                per = 2000.0 * (2 if s['filing'] == 'mfj' else 1)
                more_in = min(room, max(0.0, per - f['ira_in'] - f['roth_in']))
                if more_in >= 50:
                    credit = round(total - bill(roth=more_in)[0], 2)
                    if credit >= 1:
                        f3 = bill(roth=more_in)[1]
                        moves.append({'key': 'savers', 'title': "Claim the Saver's Credit", 'by': apr15, 'saves': credit, 'kind': 'now', 'amount': round(more_in, 2),
                                      'do': f"Your income qualifies for a {round(f3['savers_rate'] * 100)}% credit on up to {_law(2000)} a person put in an IRA, "
                                            f"Roth included. {money_text(more_in)} more by April 15 takes {money_text(credit)} off the bill. "
                                            'You must be 18 or older, not a full-time student and not claimed as a dependent.'})
    if s['saved'] and s['se_profit'] > 0 and today <= oct15:
        pr = plan_room(year, s['se_profit'] - f['half_se'])
        left_sep, left_solo = max(0.0, pr['sep'] - f['plan']), max(0.0, pr['solo'] - f['plan'])
        if left_solo >= 100:
            cut_sep = round(total - bill(plan=left_sep)[0], 2) if left_sep >= 100 else 0.0
            cut_solo = round(total - bill(plan=left_solo)[0], 2)
            moves.append({'key': 'plan', 'title': 'Retirement plan for your business', 'by': dec31 if this_year else apr15, 'saves': max(cut_sep, cut_solo),
                          'kind': 'now', 'sep': {'amount': round(left_sep, 2), 'saves': cut_sep}, 'solo': {'amount': round(left_solo, 2), 'saves': cut_solo},
                          'do': f"Business profit can go into a solo 401(k), up to {money_text(left_solo)} more (saves {money_text(cut_solo)}), or a SEP IRA, up to "
                                f"{money_text(left_sep)} more (saves {money_text(cut_sep)}). A solo 401(k) has to exist by December 31 to take your own "
                                'deferrals, unless it is the first plan for a business with no employees: that one can be set up until the April 15 deadline. '
                                'A SEP IRA can be opened and funded until your filing deadline, extensions included. A 401(k) at a job shares the '
                                f"{_law(L['deferral'])} deferral limit."})

    # ---- IRA money past what the law allows: 6% a year until it comes out ----
    if s['saved'] and today <= oct15:
        put = s['trad_ira'] + s['roth_ira']
        cap = min(L['ira'], f['earned'])
        lo, hi = L['roth_phase'][s['filing']]
        roth_cap = L['ira'] * max(0.0, min(1.0, (hi - (f['agi'] + f['ira'])) / (hi - lo)))
        over = max(0.0, put - cap, s['roth_ira'] - max(0.0, min(roth_cap, cap - s['trad_ira'])))
        if over >= 1:
            why = ('your earned income (wages and business profit) is lower than what went in' if f['earned'] < min(put, L['ira'])
                   else f"the {year} limit is {_law(L['ira'])}" if put > L['ira'] else 'your income is over the Roth limit')
            moves.append({'key': 'excess', 'title': 'Take out the extra IRA money', 'by': apr15, 'saves': round(0.06 * over, 2), 'kind': 'now', 'amount': round(over, 2),
                          'do': f"{money_text(over)} more went into IRAs for {year} than you can put in: {why}. Take the extra out, with what it earned, "
                                'before your filing deadline; left in, it is taxed 6% every year. Basis reads deposits into Roth accounts as contributions: '
                                'correct the amount in the settings if some were for last year.'})

    # ---- habits for next year: where options are sold, index options in place of ETF options ----
    if has_ira and g['st_options'] > 100:
        odiv = sum(d['ordinary'] for d in g['dividends'])
        cost_opt = round(total - bill(st=-g['st_options'])[0], 2)
        cost_both = round(total - bill(st=-g['st_options'], odiv=-odiv)[0], 2) if odiv > 1 else cost_opt
        if cost_both >= 25:
            moves.append({'key': 'where', 'title': 'Sell options in your Roth first', 'kind': 'habit', 'cost': cost_both,
                          'do': f"Option profits in taxable accounts cost {money_text(cost_opt)} in tax this year"
                                + (f", and ordinary dividends (income funds, REITs, short holds) {money_text(cost_both - cost_opt)} more" if cost_both - cost_opt >= 1 else '')
                                + '. In a Roth they would owe nothing. When there is room, sell options and hold income funds there first, and keep stocks '
                                  'that might be sold at a loss in taxable accounts, where a loss counts.'})
    etf = {k: v for k, v in g['etf_options'].items() if v > 0}
    if etf:
        p = sum(etf.values())
        cut = round(total - bill(st=-0.6 * p, lt=0.6 * p)[0], 2)
        if cut >= 25:
            names = ', '.join(f'{k} ({ETF_OPTIONS[k]})' for k in sorted(etf))
            moves.append({'key': 'index', 'title': 'Index options in place of ETF options', 'kind': 'habit', 'saves': cut,
                          'do': f"Your {', '.join(sorted(etf))} options made {money_text(p)} this year, all short-term. The same trades on index options ({names}) are "
                                f"taxed 60% long-term however long they are held: {money_text(cut)} less this year. Index options settle in cash, can't be "
                                'assigned early, and are counted at their year-end price, open or not.'})

    # ---- the trader election, for a lot of trading ----
    waiting = sum(w['st'] + w['lt'] for w in (g.get('waiting') or {}).values())
    tr = g['trading']
    if this_year and (tr['trades'] >= 500 or waiting >= 1000):
        moves.append({'key': 'trader', 'title': 'Look at trader tax status', 'by': apr15, 'kind': 'info',
                      'do': f"You made {tr['trades']:,} trades on {tr['days']} days in taxable accounts this year"
                            + (f", and wash sales are holding back {money_text(waiting)}" if waiting >= 1 else '') + '. '
                            'If trading is your business (frequent, regular and all year long), the mark-to-market election ends wash sales and the '
                            f"{_law(3000)} loss limit: gains and losses become ordinary, and holdings are counted at their year-end price. For {year + 1} it has "
                            f"to be made by April 15, {year + 1}, and it is hard to undo: have a tax professional look first."})

    # ---- the January estimate ----
    if safe['short'] > 0 and not safe['under_1000'] and today <= jan15:
        moves.append({'key': 'estimate', 'title': 'Pay the fourth-quarter estimate', 'by': jan15, 'kind': 'now', 'amount': safe['short'],
                      'do': f"About {money_text(safe['short'])} more by January 15 avoids an underpayment penalty. Withholding from a paycheck counts as paid "
                            'evenly through the year, so a bigger December withholding fixes earlier quarters too.'})

    order = {'now': 0, 'if': 1, 'habit': 2, 'info': 3}
    moves.sort(key=lambda m: (order[m['kind']], -((m.get('saves') or 0) + (m.get('later') or 0) + (m.get('cost') or 0))))

    # everything that counts this year, together: the losses, the IRA (or the credit) and the business plan
    together = {}
    for m in moves:
        if m['key'] == 'ira':
            together['trad'] = m['amount']
        elif m['key'] == 'savers' and 'trad' not in together:
            together['roth'] = m['amount']
        elif m['key'] == 'plan':
            together['plan'] = m['solo']['amount'] if m['solo']['saves'] >= m['sep']['saves'] else m['sep']['amount']
    combined = round(total - bill(loss_st if this_year else 0.0, loss_lt if this_year else 0.0, **together)[0], 2)
    sell_all = round(bill(st=live['unrealized']['st'], lt=live['unrealized']['lt'])[0] - total, 2)
    return {'moves': moves, 'combined': combined, 'losses': cands[:60], 'enough': enough + 1, 'soon': soon[:20], 'sell_all': sell_all,
            'carry_all': carry_all, 'open': this_year or today <= oct15}


def money_text(v):
    return f'${v:,.0f}'


def save(db, b):
    """Settings from the page: filing, state, rate, dependents and the yes-or-no questions for every year; the dollar
    amounts per year."""
    s = db.setting('tax', {}) or {}
    if b.get('filing') in FILINGS:
        s['filing'] = b['filing']
    if b.get('state') in STATES:
        s['state'] = b['state']
    for k in ('state_rate', 'dependents'):
        if k in b:
            s[k] = _num(b[k])
    for k in FLAGS:
        if k in b:
            s[k] = b[k] in (True, 1, '1', 'true', 'on', 'yes')
    y = str(int(b.get('year') or date.today().year))
    for k in YEARLY:
        if k in b:
            if k == 'roth_ira' and b[k] in ('', None):
                (s.get(k) or {}).pop(y, None)            # blank: back to what Basis sees deposited
                continue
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
