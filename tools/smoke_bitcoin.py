"""Offline tests for the Bitcoin side: the margin-call distance, a company's bitcoin after its debts, and the M2 label. smoke.py calls run(ok)."""
import math
import os
import shutil
import tempfile
from datetime import date, datetime, timedelta


def margin(ok):
    from fin import bitcoin as bt
    # an account's id is its name in small letters unless one is given
    acct = lambda name, excess, rows, scale=None, debt=1.0, aid=None: {'account': name, 'account_id': aid or name.lower(), 'excess': excess, 'debt': debt, 'scale': scale,
                                                                       'rows': [{'symbol': s, 'value': v, 'pct': m, 'why': ''} for s, v, m in rows]}
    pos = lambda sym, **by: {'symbol': sym, 'accounts': [{'account': a, 'id': a.lower(), 'qty': 100, 'value': v} for a, v in by.items()]}
    two = {'margin': [acct('A', 50.0, [('IBIT', 100.0, 0.30)]), acct('B', 10.0, [('IBIT', 50.0, 0.30)])], 'positions': [pos('IBIT', A=100.0, B=50.0)], 'accounts': []}
    r = bt._margin_fall(two, [('IBIT', 'fund')], {}, {'IBIT': 30}, 50000.0)
    by = {a['account']: a['drop'] for a in r['by_account']}
    ok(abs(by['A'] - 0.714) < 5e-4 and abs(by['B'] - 0.286) < 5e-4 and r['call']['account'] == 'B' and abs(r['call']['drop'] - 0.286) < 5e-4,
       f"each margin account on its own: A calls at 71.4%, B at 28.6%, and B is the one shown ({by})")
    ok(abs(bt._call_drop(49.9, [(100.0, 0.5, 3.0)]) - 49.9 / 150) < 1e-6 and bt._call_drop(50.01, [(100.0, 0.5, 3.0)]) is None,
       'a company with beta 3 loses 100% of its value at a 50% fall, not 150%')
    ok(bt._call_drop(0.0, [(100.0, 0.3, 1.0)]) == 0.0 and bt._call_drop(-5.0, []) == 0.0 and bt._call_drop(71.0, [(100.0, 0.3, 1.0)]) is None,
       'no cushion is a distance of zero, and one that outlasts Bitcoin at zero is no breach')
    co = {'margin': [acct('A', 30.0, [('ACME', 100.0, 0.25), ('NEWCO', 20.0, 0.25)])], 'positions': [pos('ACME', A=100.0), pos('NEWCO', A=20.0)],
          'accounts': [{'id': 'a', 'name': 'A', 'options': [{'status': 'open', 'qty': -2, 'underlying': 'ACME', 'right': 'P', 'strike': 5.0}, {'status': 'closed', 'qty': 1, 'underlying': 'ACME'}]}]}
    r = bt._margin_fall(co, [('ACME', 'company'), ('NEWCO', None)], {'ACME': {'beta': 1.2, 'weeks': 52}}, {'ACME': 25}, 50000.0, {'ACME'})
    ok(abs(r['call']['drop'] - 30 / (75 * 1.2 + 15 * 1.5)) < 1e-6 and abs(r['stress']['drop'] - 30 / (75 * 2 + 15 * 2)) < 1e-6 and r['assumed'] == ['NEWCO']
       and r['unknown'] == ['NEWCO'] and r['options'] == [{'account': 'A', 'account_id': 'a', 'n': 2}],
       'a holding with no bitcoin per share falls too, at 1.5 until its beta is known and at least 2 under stress; options and unknown rates are flagged')
    flat = {'margin': [acct('A', 70.0, [('IBIT', 100.0, 0.30)], debt=0.0)], 'positions': [pos('IBIT', A=100.0)], 'accounts': []}
    ok(bt._margin_fall(flat, [('IBIT', 'fund')], {}, {'IBIT': 30}, 50000.0)['call']['drop'] is None, 'an account with no loan never reaches a margin call')

    # one account with a loan beside a second one, whose numbers and contracts change
    def beside(second, account, at=None):
        m = {'margin': [acct('Main', 4500.0, [('IBIT', 10000.0, 0.25)], debt=3000.0), second], 'positions': [pos('IBIT', Main=10000.0, **(at or {}))],
             'accounts': [{'id': 'main', 'name': 'Main', 'cash': -3000.0, 'options': []}, {'id': 'second', 'name': 'Second', 'options': [], 'cash': 0.0, **account}]}
        return bt._margin_fall(m, [('IBIT', 'fund')], {}, {'IBIT': 25}, 50000.0, {'IBIT'})
    opt = lambda qty, right, strike=40.0: {'status': 'open', 'qty': qty, 'right': right, 'strike': strike, 'underlying': 'IBIT'}
    clear = {'empty': beside(acct('Second', 0.0, [], debt=0.0), {}),
             'nearly empty': beside(acct('Second', 0.004, [], debt=0.0), {}),
             'only calls it paid for': beside(acct('Second', 0.0, [('IBIT C', 500.0, 1.0)], debt=0.0), {'options': [opt(1, 'C')]}),
             'only shares at 100% maintenance': beside(acct('Second', 0.0, [('IBIT', 900.0, 1.0)], debt=0.0), {}, {'Second': 900.0}),
             'a put its cash covers': beside(acct('Second', 60.0, [('IBIT P', -40.0, None)], debt=0.0), {'options': [opt(-1, 'P')], 'cash': 4100.0}),
             'puts its cash just covers, moved against it': beside(acct('Second', -900.0, [('IBIT P', -900.0, None)], debt=0.0), {'options': [opt(-2, 'P'), opt(-1, 'P', 20.0)], 'cash': 10000.0}),
             'a call its shares cover': beside(acct('Second', 0.0, [('IBIT', 900.0, 1.0)], debt=0.0), {'options': [opt(-1, 'C')]}, {'Second': 900.0})}
    ok(all(abs(r['call']['drop'] - 0.6) < 1e-6 and r['call']['account'] == r['stress']['account'] == 'Main' for r in clear.values()),
       f"an account that owes nothing is never the closest margin call: 60% in the one with the loan, not 0% ({ {k: round(r['call']['drop'], 3) for k, r in clear.items()} })")
    ok([(k, r['odd']) for k, r in clear.items() if r['odd']] == [('puts its cash just covers, moved against it', [{'account': 'Second', 'account_id': 'second', 'short': 900.0}])],
       'one that still reads under its requirement is noted apart from the distance')
    owing = {'puts a dollar past its cash': beside(acct('Second', 0.0, [('IBIT P', -900.0, None)], debt=0.0), {'options': [opt(-2, 'P'), opt(-1, 'P', 20.0)], 'cash': 9999.0}),
             'puts its cash covers, with a loan': beside(acct('Second', -5.0, [('IBIT P', -40.0, None)], debt=50.0), {'options': [opt(-1, 'P')], 'cash': -50.0}),
             'puts its cash covers, and a call past its shares': beside(acct('Second', 0.0, [('IBIT P', -40.0, None)], debt=0.0), {'options': [opt(-1, 'P'), opt(-1, 'C')], 'cash': 4100.0}),
             'a put past its cash': beside(acct('Second', 0.0, [('IBIT P', -40.0, None)], debt=0.0), {'options': [opt(-1, 'P')], 'cash': 1000.0}),
             'a call past its shares': beside(acct('Second', 0.0, [], debt=0.0), {'options': [opt(-1, 'C')], 'cash': 50.0}),
             'shares sold short': beside(acct('Second', 0.0, [('IBIT', -500.0, 0.3)], debt=0.0), {'cash': 500.0})}
    ok(all(r['call']['drop'] == 0.0 and r['call']['account'] == 'Second' for r in owing.values()), 'one that owes something its cash and shares do not cover still counts')
    same = {'margin': [acct('Individual', 50.0, [('IBIT', 100.0, 0.30)], aid=1), acct('Individual', 400.0, [('IBIT', 1000.0, 0.30)], aid=2)], 'accounts': [],
            'positions': [{'symbol': 'IBIT', 'accounts': [{'account': 'Individual', 'id': i, 'qty': 1, 'value': v} for i, v in ((1, 100.0), (2, 1000.0))]}]}
    r = bt._margin_fall(same, [('IBIT', 'fund')], {}, {'IBIT': 30}, 50000.0)
    ok([a['value'] for a in r['by_account']] == [100.0, 1000.0] and abs(r['call']['drop'] - 400 / 700) < 1e-6, f"two accounts with one name keep their own holdings ({r['call']['drop']:.3f})")
    days = [(date(2026, 1, 2) + timedelta(days=7 * i)).isoformat() for i in range(30)]
    b = {d: 50000 * math.exp(0.05 * math.sin(i * 1.3)) for i, d in enumerate(days)}
    s = {d: 100 * (v / 50000) ** 1.8 for d, v in b.items()}
    ok(abs(bt.weekly_beta(s, b)[0] - 1.8) < 1e-9 and bt.weekly_beta({d: s[d] for d in days[:20]}, b) == (None, 19), "a stock's weekly beta to Bitcoin, unknown under 20 weeks")


def company(ok):
    from fin import bitcoin as bt
    row = lambda kind, *vals: {'meta': {'type': [kind]}, kind: [{'asOfDate': d, 'currencyCode': cur, 'reportedValue': {'raw': v}} for d, v, cur in vals]}
    debt, pref, cash = 'quarterlyTotalDebt', 'quarterlyPreferredStock', 'quarterlyCashAndCashEquivalents'
    whole = bt.read_claims([row(debt, ('2026-06-30', 9, 'USD'), ('2026-09-30', 1, 'USD')), row(pref, ('2026-09-30', 0, 'USD')), row(cash, ('2026-09-30', 3, 'USD'))])
    gap = bt.read_claims([row(debt, ('2026-09-30', 1, 'USD')), row(pref, ('2026-06-30', 0, 'USD')), row(cash, ('2026-09-30', 3, 'USD'))])
    yen = bt.read_claims([row(k, ('2026-09-30', 1, 'JPY')) for k in (debt, pref, cash)])
    ok(bt._net_unknown(whole) is None and whole['debt'] == 1 and 'no preferred stock figure' in bt._net_unknown(gap) and bt._net_unknown(yen) and bt._net_unknown(None),
       'a reported zero is a figure; one missing on that date, another currency or no balance sheet leaves the net unknown')
    keep = bt.published, bt.claims, bt.log_figures
    try:
        bt.log_figures = lambda *a, **k: None
        bt.published = lambda db, sym: None
        q, tre = {'regularMarketPrice': 10.0, 'marketCap': 10000.0}, {'ACME': {'name': 'Acme', 'btc': 100.0}}
        bt.claims = lambda db, y, sym: whole
        c = bt.company(None, None, 'ACME', q, tre, 50.0)
        ok(c['owed'] == 0 and c['bps'] == c['bps_gross'] == 0.1, 'debt 1, preferred 0, cash 3: nothing owed, and no bitcoin added')
        bt.claims = lambda db, y, sym: gap
        c = bt.company(None, None, 'ACME', q, tre, 50.0)
        ok(c['bps'] is None and c['owed'] is None and c['mnav'] is None and c['bps_gross'] == 0.1, 'with a figure missing the net is unknown, not the gross')
        # the balance sheet is from Sep 30: 100 coins and nothing owed then, 50 more bought since with money from new preferred stock
        clean = {**whole, 'debt': 0, 'cash': 0}
        bt.claims = lambda db, y, sym: clean
        later, day = {'ACME': {'name': 'Acme', 'btc': 150.0}}, 'Financing figures through Sep 30, 2026. Later borrowing or share issues may change this estimate.'
        c = bt.company(None, None, 'ACME', q, later, 50.0)
        ok(c['bps'] == 0.15 and c['through'] == '2026-09-30' and c['note'] == day and not c['verified'], f"today's coins on last quarter's debts say how old the debts are ({c.get('note')})")
        filing = {'held': 100.0, 'shares': 1000.0, 'debt': 0, 'preferred': None, 'cash': 0, 'as_of': '2026-09-30', 'preferred_none': True}
        c = bt.company(None, None, 'ACME', q, later, 50.0, filing)
        ok(c['held'] == 100.0 and c['bps'] == 0.1 and c['source']['by'] == 'Filing' and c['note'] == day, "the company's own filing puts coins, shares and debts on one date")
        ok(bt.company(None, None, 'ACME', q, {}, 50.0, filing)['bps'] == 0.1, 'and needs no public list')
        c = bt.company(None, None, 'ACME', q, later, 50.0, {**filing, 'later': 'it sold $2,500 of preferred stock'})
        ok(c['bps'] is None and c['net_unknown'] == 'since its 2026-09-30 figures, it sold $2,500 of preferred stock', f"a known financing since then leaves the net unknown ({c['net_unknown']})")
        c = bt.company(None, None, 'ACME', q, later, 50.0, {**filing, 'preferred': 1000.0, 'preferred_none': False})
        ok(c['owed'] == 1000.0 and c['bps'] == 0.08, 'redeemable preferred outside equity comes ahead of the shares')
        c = bt.company(None, None, 'ACME', q, later, 50.0, {**filing, 'shares': 700.0})
        ok(c['bps'] == 100 / 700 and c['through'] == '2026-09-30' and "share count is 43% higher than the one in its 2026-09-30 filing" in c['warn'] and c['warn'].endswith("uses the filing's."),
           f"a share count the market disagrees with keeps the filing's figure and its date, with a warning ({c.get('warn')})")
        ok(bt.company(None, None, 'ACME', q, later, 50.0, {**filing, 'shares': 980.0})['warn'] is None and bt.company(None, None, 'ACME', q, later, 50.0, {**filing, 'shares': 100.0})['bps'] == 1.0,
           'a small gap is no warning, and no gap by itself makes the net unknown')
        c = bt.company(None, None, 'ACME', q, later, 50.0, {**filing, 'shares': 700.0, 'held': None})
        ok(c['bps'] == 0.15 and c['source']['by'] == 'Basis' and c['warn'].endswith("uses the market's."), "an estimate with today's shares carries the warning too")
        c = bt.company(None, None, 'ACME', q, later, 50.0, {**filing, 'shares': None})
        ok(c['bps'] is None and c['bps_gross'] is None and 'several share classes' in c['net_unknown'], f"share classes that can't be added up leave the net unknown ({c['net_unknown']})")
        c = bt.company(None, None, 'ACME', q, later, 50.0)
        ok(c['bps'] == 0.15 and c['warn'] is None, 'without a filing it stays a labelled estimate')
        c = bt.company(None, None, 'ACME', q, later, 50.0, {**filing, 'cash': None})
        ok(c['held'] == 150.0 and c['source']['by'] == 'Basis', 'a filing with a gap is not mixed in')
        # Yahoo leaves preferred out: equal total and common equity prove nothing, only the filing does
        bt.claims = lambda db, y, sym: {**{k: v for k, v in clean.items() if k != 'preferred'}, 'missing': ['preferred'], 'equity': 5, 'common_equity': 5}
        none = {'preferred_none': True, 'as_of': '2026-09-30'}
        ok(bt.company(None, None, 'ACME', q, tre, 50.0)['bps'] is None and bt.company(None, None, 'ACME', q, tre, 50.0, none)['bps'] == 0.1
           and bt.company(None, None, 'ACME', q, tre, 50.0, {**none, 'as_of': '2026-06-30'})['bps'] is None, 'no preferred stock counts as none only when the filing of that date says so')
        bt.published = lambda db, sym: {'by': 'Acme', 'held': 100.0, 'shares': 1000.0, 'owed': -500.0}
        ok(bt.company(None, None, 'ACME', q, tre, 50.0)['owed'] == 0, "the company's own figures follow the same rule")
    finally:
        bt.published, bt.claims, bt.log_figures = keep
    debtor = {'symbol': 'ACME', 'kind': 'company', 'qty': 10.0, 'held': 100.0, 'shares': 1000.0, 'owed': 2000.0, 'sats': 10 * (100 - 2000 / 50) / 1000 * bt.COIN}
    fund = {'symbol': 'IBIT', 'kind': 'fund', 'qty': 100.0, 'sats': 0.05 * bt.COIN}
    ok(bt._co_bps(debtor, 25.0) < bt._co_bps(debtor, 50.0) and bt._co_bps({**debtor, 'owed': -500.0}, 25.0) == 0.1, 'Bitcoin halves: an indebted company owns fewer sats a share')
    one = lambda exp: [{'key': 'IBIT ' + exp, 'underlying': 'IBIT', 'right': 'C', 'strike': 40.0, 'expiry': exp, 'qty': 1.0, 'value': 60.0, 'mark': 0.6, 'underlying_price': 40.0}]
    qq = lambda s: {'regularMarketPrice': 40.0}
    am, pm = (bt.option_sats(one('2026-12-15'), qq, {'IBIT': 0.0005}, '2026-12-15', now=datetime(2026, 12, 15, h)) for h in (10, 15))
    ok(am and pm and am['rows'][0]['iv'] < pm['rows'][0]['iv'] and bt.option_sats(one('2026-12-15'), qq, {'IBIT': 0.0005}, '2026-12-15', now=datetime(2026, 12, 15, 16, 1)) is None,
       'on the last day the time left is a part of a day, and after the close the contract is out')


def bitcoin_page(ok):
    """The whole page's figures from made-up holdings: one company it can net, one it cannot."""
    from fin import bitcoin as bt
    from fin.analytics import BITCOIN
    from fin.db import DB
    folder = tempfile.mkdtemp(prefix='basis-btc-')
    db = DB(os.path.join(folder, 's.db'))
    days = [(date.today() - timedelta(days=i)).isoformat() for i in range(400, -1, -1)]
    path = {d: 50000 * math.exp(0.1 * math.sin(i / 9)) for i, d in enumerate(days)}

    class Px:
        asked = []

        def quotes(self, syms):
            return {}

        def history(self, sym, start):
            Px.asked.append(sym)
            return {'bars': [(d, path[d] if sym == 'BTC-USD' else (path[d] / 50000) ** 1.4 * 10, 0) for d in days]}
    keep = bt.treasury, bt.published, bt.claims, bt.fund_bps
    daily = list(bt._BTC_DAILY)
    whole = {'as_of': '2026-09-30', 'currency': 'USD', 'missing': [], 'debt': 2e6, 'preferred': 0, 'cash': 1e6}
    try:
        bt._BTC_DAILY[:] = [0, {}]
        bt._BETA_TRY.clear()
        bt._FIG_LAST.clear()
        bt.treasury = lambda db, force=False: {s: {'name': s, 'btc': 100.0} for s in ('ACME', 'GAPCO')}
        bt.published = lambda db, sym: {'by': 'iShares', 'what': 'NAV over its bitcoin price', 'bps': 0.0005} if sym == 'IBIT' else None
        bt.claims = lambda db, y, sym: whole if sym == 'ACME' else {'as_of': '2026-09-30', 'currency': 'USD', 'missing': ['preferred'], 'debt': 1, 'cash': 1}
        bt.fund_bps = lambda db, y, sym: None
        P = lambda sym, qty, px, cls: {'symbol': sym, 'name': sym, 'type': BITCOIN, 'class': cls, 'qty': qty, 'price': px, 'value': qty * px, 'cost': None,
                                       'accounts': [{'account': 'M', 'id': 1, 'qty': qty, 'value': qty * px}]}
        pos = [P('IBIT', 100.0, 25.0, 'ETF'), P('ACME', 100.0, 10.0, 'Stock'), P('GAPCO', 50.0, 10.0, 'Stock')]
        m = {'positions': pos, 'accounts': [{'id': 1, 'name': 'M', 'options': []}], 'manual': [], 'today': date.today().isoformat(),
             'margin': [{'account': 'M', 'account_id': 1, 'debt': 1.0, 'excess': 900.0, 'scale': None, 'rows': [{'symbol': p['symbol'], 'value': p['value'], 'pct': 0.25, 'why': 'base 25%'} for p in pos]}]}
        quotes = {'BTC-USD': {'regularMarketPrice': 50000.0}, **{s: {'regularMarketPrice': 10.0, 'marketCap': 1e7} for s in ('ACME', 'GAPCO')}}
        d = bt.state(db, Px(), m, quotes, None, {}, lite=True)
        left = {r['symbol']: r['why'] for r in d['left_out']}
        ok([r['symbol'] for r in d['rows']] and 'GAPCO' not in [r['symbol'] for r in d['rows']] and left.get('GAPCO', '').startswith('Net unknown: no preferred stock figure'),
           f"a company missing a figure is listed as Net unknown, not counted ({left.get('GAPCO')})")
        g = d['margin']
        want = 900 / (0.75 * (2500 + 1.4 * 1500))
        ok(abs(g['call']['drop'] - want) < 1e-3 and g['stress']['drop'] < g['call']['drop'] and g['unknown'] == ['ACME', 'GAPCO', 'IBIT'] and not g['assumed'],
           f"but it still falls with Bitcoin in the margin account, by its own beta ({g['call']['drop']:.3f})")
        n = len(Px.asked)
        bt.state(db, Px(), m, quotes, None, {}, lite=True)
        ok(len(Px.asked) == n, 'betas are kept a day')
        exp = (date.today() + timedelta(days=30)).isoformat()
        buy = lambda und, k2, qty: {'key': f'{und} {exp} C {k2}', 'underlying': und, 'right': 'C', 'strike': k2, 'expiry': exp, 'qty': qty, 'value': 100.0 * qty, 'mark': 1.0,
                                    'status': 'open', 'underlying_price': 10.0}
        bought = {'open': [buy('ACME', 10.0, 1.0), buy('GAPCO', 12.0, 2.0), buy('GAPCO', 12.0, 1.0), buy('SHOPCO', 10.0, 1.0)]}
        bt.treasury = lambda db, force=False: {s: {'name': s, 'btc': 100.0} for s in ('ACME', 'GAPCO', 'SHOPCO')}
        quotes['SHOPCO'] = {'regularMarketPrice': 10.0, 'marketCap': 1e9}            # a big company with a little bitcoin on the side
        gap = bt.claims(None, None, 'GAPCO')
        bt.claims = lambda db, y, sym: gap if sym == 'GAPCO' else whole
        d = bt.state(db, Px(), {**m, 'options': bought}, quotes, None, {}, lite=True)
        rows, gone = [r['underlying'] for r in d['opt']['rows']], [r for r in d['left_out'] if r.get('option')]
        ok(rows == ['ACME'] and [(r['symbol'], r['strike'], r['qty']) for r in gone] == [('GAPCO', 12.0, 3.0)] and gone[0]['why'].startswith('Net unknown: no preferred stock figure'),
           f"calls you bought on a company it can't net are listed as not counted ({gone}); calls on a company that isn't a bitcoin one are not bitcoin ({rows})")
        d = bt.state(db, Px(), {**m, 'options': bought}, quotes, None, {}, lite=True, filing_of=lambda s: {'preferred_none': True, 'as_of': '2026-09-30'} if s == 'GAPCO' else None)
        ok('GAPCO' in [r['symbol'] for r in d['rows']] and not [r for r in d['left_out'] if r.get('option')] and any(r.get('note') for r in d['rows'] if r['symbol'] == 'GAPCO'),
           'its filing settles it: the shares and the calls count, with the date its figures go through')
        d = bt.state(db, Px(), {**m, 'options': bought}, quotes, None, {}, lite=True, filing_of=lambda s: {'shares': None, 'as_of': '2026-09-30'} if s == 'GAPCO' else None)
        gone = [r['why'] for r in d['left_out'] if r['symbol'] == 'GAPCO']
        ok(len(gone) == 2 and all('several share classes' in w and 'Before those' not in w for w in gone), f"a company with classes that can't be added up is listed with no sats a share ({gone[0]})")
        seen, real = [], (bt.calls, bt.option_income)
        try:
            bt.calls = lambda model, quotes, menu, rules, bps_of, btc, syms=None: seen.append((sorted(syms), 'GAPCO' in bps_of)) or []
            bt.option_income = lambda *a: {}
            bt.state(db, Px(), {**m, 'sells_options': True}, quotes, None, {})
        finally:
            bt.calls, bt.option_income = real
        ok(seen == [(['ACME', 'GAPCO', 'IBIT'], False)], f'every bitcoin fund and company you hold gets a call ladder, its net known or not ({seen})')
    finally:
        bt.treasury, bt.published, bt.claims, bt.fund_bps = keep
        bt._BTC_DAILY[:] = daily
        bt._BETA_TRY.clear()
        bt._FIG_LAST.clear()
        shutil.rmtree(folder, ignore_errors=True)


def ladder(ok):
    """Covered calls on a company whose bitcoin per share is unknown, or none at all."""
    from fin import bitcoin as bt
    from fin import options as op
    now, exp = datetime(2026, 12, 14, 11, 0), date(2026, 12, 18)

    class Menu:
        def _expiries(self, sym):
            return [exp]

        def _chain(self, sym, e):
            c = [{'strike': k, 'bid': b, 'ask': b + 0.02, 'lastPrice': b, 'impliedVolatility': 0.6} for k, b in ((10.5, 0.15), (11.0, 0.08), (11.5, 0.06))]
            ch = op.Menu._mark({'calls': c, 'puts': [], 'quote': {'regularMarketPrice': 10.0, 'marketState': 'REGULAR'}})
            return ch
    m = {'positions': [{'symbol': 'GAPCO', 'class': 'Stock', 'qty': 200.0, 'price': 10.0, 'accounts': [{'account': 'M', 'id': 1, 'qty': 200.0, 'avg_cost': 9.0}]}],
         'accounts': [{'id': 1, 'name': 'M', 'kind': 'taxable', 'options': []}]}
    q = {'GAPCO': {'regularMarketPrice': 10.0, 'marketState': 'REGULAR'}}
    n = lambda bps, syms: [sum(p['n'] for p in c.get('picks') or ()) for c in bt.calls(m, q, Menu(), {'target_low': 0.3}, bps, 50000.0, syms, now=now)]
    ok(n({}, {'GAPCO'}) == n({'GAPCO': 0.0}, {'GAPCO'}) == n({'GAPCO': 0.0001}, {'GAPCO'}) == [2] and n({'GAPCO': 0.0001}, set()) == [],
       f"a call ladder needs shares, not a bitcoin per share ({n({}, {'GAPCO'})})")


def m2(ok):
    from fin.m2 import M2

    class Rows:
        def q(self, *a):
            return [{'month': f'{2025 + i // 12}-{i % 12 + 1:02d}', 'value': 100 * 1.01 ** i} for i in range(22)]
    d = M2(Rows()).info()
    ok(d['hypothetical'] is True and d['published_through'] == '2026-10' and d['estimated_from'] == '2026-10-16'
       and d['note'] == "Hypothetical M2 fund. Published through October 2026. Later values estimated at the previous year's growth rate. Historical figures include revisions.",
       'the M2 fund says it is hypothetical, what is published and what is estimated')


def run(ok):
    margin(ok)
    company(ok)
    bitcoin_page(ok)
    ladder(ok)
    m2(ok)
