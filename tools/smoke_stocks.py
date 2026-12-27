"""Offline checks for the stock parts: the Glory Days trading line, stock grades,
the doom-era value, advice wording and gaps, and the Stock Finder's currencies. tools/smoke.py calls run(ok)."""
import json
import os
import random
import sys
import tempfile
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fin import advice, analytics, market    # noqa: E402


def near(a, b, tol=1e-6):
    return a is not None and b is not None and abs(a - b) <= tol


def _tax(ok):
    """New Jersey and a loss carried in."""
    from fin import tax
    s = {'filing': 'single', 'state': 'nj', 'wages': 100000.0, 'dependents': 0, **{k: 0.0 for k in ('state_rate', 'se_profit', 'other_income', 'carry_lt', 'itemized', 'trad_ira', 'roth_ira', 'se_plan', 'charity')},
         'workplace_plan': False, 'dependent': False, 'student': False}
    g = {'st': 30000.0, 'lt': 0.0, **{k: 0.0 for k in ('interest', 'ordinary_div', 'qualified', 'margin_interest', 'foreign_tax')}}
    nj = lambda carry, st=30000.0: tax._return(2026, {**s, 'carry_st': carry}, {**g, 'st': st})[1]                       # noqa: E731
    ok(round(nj(0)) == round(nj(30000)) == 6091 and nj(0, -9000.0) == nj(0, 0.0), f'New Jersey: a $30,000 gain is taxed ${nj(30000):,.0f} whatever the federal loss carried in, and a net loss takes nothing off wages')
    ok(tax._return(2026, {**s, 'carry_st': 30000.0}, g)[0]['total'] < tax._return(2026, {**s, 'carry_st': 0.0}, g)[0]['total'], 'and the federal return still uses it')


def _glory(ok):
    from fin import analytics as an

    class P:
        high, now = {'IBIT': 50.0, 'VOO': 100.0}, {'IBIT': 40.0, 'VOO': 80.0}

        def on(self, s, d):
            return self.high.get(s) if d <= '2026-01-02' else self.now.get(s)
        px = on

        def _factor(self, s, d):
            return 1.0
    dates = ['2026-01-02', '2026-01-05', '2026-01-06']
    call = lambda carry: ('IBIT 2027-06-18 C 48', 'IBIT', 'C', 48.0, '2027-06-18', 1.0, carry)      # $200 in the money at $50
    # the best day: $1,000 of VOO and a call marked $500. Nothing traded since
    a = lambda gflows=(), last=None: {'dates': dates, 'value': [1500.0, 1200.0, 1100.0], 'account': 'A', '_gflows': list(gflows),      # noqa: E731
                                      '_glory': [({'VOO': 10.0}, 0.0, 0.0, (call(500.0),)), ({'VOO': 10.0}, 0.0, 0.0, (call(400.0),)),
                                                 last or ({'VOO': 10.0}, 0.0, 0.0, (call(300.0),))]}
    hist = {'dates': dates, 'value': [1500.0, 1200.0, 1100.0], 'flow': [0.0] * 3}

    def summary(acct):
        g = an._glory(hist, [acct], P())
        s = an._glory_summary(g, [], P(), hist, dates[-1])
        return g, s, near(s['trading'], sum(x for x in g['effect'] if x is not None)) and near(s['trading'], g['line'][-1] - g['line'][0]) and \
            near(s['high'] + s['time_value'] + s['money_in'] + s['trading'], s['now'])
    g, s, same = summary(a())
    ok(near(s['trading'], 0) and near(s['time_value'], -300) and same,
       f"Glory Days: a call marked $500 with $200 in the money on the best day, nothing traded since: ${s['trading']:.0f} of trading, not -$300")
    # $500 put in and a VOO share sold for $160: the parts still add up to the line
    g, s, same = summary(a([('2026-01-05', None, None, 500.0, 'deposit')], ({'VOO': 9.0}, 660.0, 0.0, (call(300.0),))))
    ok(near(s['money_in'], 500) and near(s['trading'], 660 - 100 - 500) and same, 'Glory Days: the trading figure is the sum of the daily changes and the climb of the line')


def _stock(ok):
    from fin import db as dbm, stock
    db = dbm.DB(os.path.join(tempfile.mkdtemp(prefix='basis-stocks-'), 'finance.db'))
    stock.init(db)

    def walk(sym, path):
        """Daily closes on straight lines between the days given."""
        pts = [(date.fromisoformat(d), v) for d, v in path]
        rows, d, i = [], pts[0][0], 0
        while d <= pts[-1][0]:
            while i + 1 < len(pts) - 1 and pts[i + 1][0] <= d:
                i += 1
            if d.weekday() < 5:
                (a, va), (b, vb) = pts[i], pts[i + 1]
                v = va + (vb - va) * (d - a).days / (b - a).days
                rows.append((sym, d.isoformat(), v, v))
            d += timedelta(days=1)
        db.many('INSERT INTO stock_daily(symbol, d, close, adj) VALUES(?,?,?,?)', rows)
    # three eras: falls of 30, 40 and 50% from $100. Earnings are only on file for the last one
    walk('TST', [('2014-06-02', 100), ('2015-08-03', 100), ('2015-09-01', 70), ('2016-02-01', 100), ('2016-09-01', 140), ('2017-06-01', 100),
                 ('2018-10-01', 100), ('2018-12-03', 60), ('2019-04-01', 100), ('2019-08-01', 120), ('2019-11-01', 100),
                 ('2022-06-01', 100), ('2022-10-03', 50), ('2023-06-01', 100), ('2024-01-02', 200), ('2024-06-03', 100), ('2026-12-21', 100)])
    era = lambda a, pk, b, n: {'start': a, 'peak_date': pk, 'end': b, 'peak': 90, 'name': n, 'era': True}      # noqa: E731
    eras = [era('2015-08-17', '2015-09-01', '2015-10-01', 'One'), era('2018-10-15', '2018-12-03', '2019-01-15', 'Two'), era('2022-08-01', '2022-10-03', '2022-11-15', 'Three')]
    cyc = lambda a, b, n, **k: {'start': a, 'peak_date': b, 'end': b, 'peak': 82, 'era': True, 'name': n, **k}      # noqa: E731
    eu = [cyc('2016-07-01', '2016-09-01', 'E1'), cyc('2019-07-01', '2019-08-01', 'E2'), cyc('2023-11-01', '2024-01-02', 'E3')]
    q = lambda *ds: [[d, 1.0] for d in ds]                 # noqa: E731

    def put(sym, summ, fin):
        for kind, x in (('stock', summ), ('fin', fin)):
            stock._put(db, sym, kind, x)
    put('TST', {'type': 'EQUITY', 'eps': 4.0}, {'annualDilutedEPS': [['2021-12-31', 2.0], ['2022-12-31', 3.0], ['2025-12-31', 4.0]]})
    ctx = lambda cur=None, eu_cur=None: {'today': '2026-12-21', 'price': 100.0, 'doom': {'cycle': {'eras': eras, 'current': cur}},      # noqa: E731
                                         'euphoria': {'cycle': {'past': eu, 'current': eu_cur}}}
    a = stock.analyze(db, 'TST', ctx())
    r, m = a['range'], {x['how']: x for x in a['range']['doom_methods']}
    ok(near(r['doom_value'], 60, 0.01) and m['fall']['n'] == 3 and m['fall']['ok'] and m['pe']['n'] == 1 and not m['pe']['ok'],
       f"doom-era value: falls of 30, 40 and 50% from $100 and one P/E from one era: ${r['doom_value']:.2f}, the P/E left out")
    ok(near(m['fall']['low'], 50, 0.01) and near(m['fall']['high'], 70, 0.01), 'doom-era value: each reading shows its middle, lowest and highest')
    ok(near(a['doom_eras'][-1]['pe_low'], 50 / 2.0, 0.01), "a P/E of the time uses the last figure known by then, not the year's that wasn't out")
    line = stock.Line([('2022-12-31', 3.0), ('2023-12-31', 5.0)])
    ok(line.at('2023-02-08') is None and line.at('2023-02-09') == 3.0 and line.at('2024-02-08') == 3.0 and line.at('2024-02-09') == 5.0,
       'a reported figure counts from 40 days after its period, with nothing in between')
    # euphoria: the last era's climb has no next era of doom behind it yet, so two readings are left, too few
    t = {x['how']: x for x in r['target_methods']}
    ok(t['over']['n'] == 2 and not t['over']['ok'] and a['doom_eras'][-1]['climb_open'], 'euphoria target: a recovery with no next era of doom yet is left out')
    cur = {'start': '2026-10-05', 'peak_date': '2026-11-02', 'peak': 84, 'end': None, 'era': True}
    walk('ERA', [('2014-06-02', 100), ('2015-08-03', 100), ('2015-09-01', 70), ('2016-02-01', 100), ('2018-10-01', 100), ('2018-12-03', 60), ('2019-04-01', 100),
                 ('2022-06-01', 100), ('2022-10-03', 50), ('2023-06-01', 100), ('2024-01-02', 200), ('2024-06-03', 100), ('2026-10-12', 100), ('2026-11-30', 45), ('2026-12-21', 80)])
    b = stock.analyze(db, 'ERA', {**ctx(cur, {'start': '2026-12-01', 'peak_date': '2026-12-10', 'peak': 71, 'end': None, 'open': True}), 'price': 80.0})
    rb = b['range']
    ok(near(rb['doom_value'], 60, 0.01) and near(rb['era_low'], 45, 0.6) and near(rb['vs_doom'], 80 / 60 - 1, 0.01),
       f"in an open era the lower guess shows beside the value (${rb['era_low']:.2f} and ${rb['doom_value']:.2f}), and the grade keeps the value")
    ok({x['how']: x['n'] for x in rb['target_methods']}.get('over') == 3 and near(b['doom_eras'][-2]['over'], 1.0, 0.02) and r['era_low'] is None,
       'once the next era has begun, the climb before it counts')
    ok(near(a['doom_eras'][0]['over'], 0.40, 0.01) and a['doom_eras'][0]['climb_date'] == '2016-09-01', 'a climb is read inside the euphoria cycles after the low')
    # five of the ten checks, or no letter
    walk('FND', [('2023-01-02', 100), ('2026-12-21', 200)])
    walk('VOO', [('2023-01-02', 100), ('2026-12-21', 110)])
    vd, vc, va = stock.daily(db, 'VOO')
    voo = stock.Series(vd, vc, va)
    good = {'type': 'EQUITY', 'eps': 10.0, 'fpe': 10.0, 'feps': 20.0, 'rec_mean': 1.2, 'analysts': 9}

    def grade(summ):
        put('FND', summ, {})
        x = stock.analyze(db, 'FND', {**ctx(), 'price': 200.0, 'voo': voo})
        return x, stock.brief(x)
    x, br = grade({**good, 'trend': {'0y': {'eps': 5.0}, '+1y': {'eps': 20.0, 'growth': 0.4}}})
    ok(len(x['grades']) == 5 and all(g['grade'] == 'A' for g in x['grades']) and br['grade'] == 'A' and br['checks'] == 5, 'five checks, all A: an A')
    x, br = grade({**good, 'trend': {'0y': {}, '+1y': {'eps': 20.0, 'rev_growth': 0.4}}})
    ok(len(x['grades']) == 3 and br['grade'] is None and x['overall']['thin'] and br['gpa'] is None, "sales growth doesn't stand in when this year's earnings aren't known")
    x, br = grade({**good, 'fpe': None, 'feps': -1.0, 'trend': {'0y': {'eps': -2.0}, '+1y': {'eps': -1.0, 'rev_growth': 0.4}}})
    ok({g['key']: g['sales'] for g in x['grades']}.get('growth') is True, 'and does when they are known and not positive')
    x, br = grade({**good, 'analysts': 0, 'trend': {'0y': {'eps': 5.0}, '+1y': {'eps': 20.0, 'growth': 0.4}}})
    ok(len(x['grades']) == 4 and all(g['grade'] == 'A' for g in x['grades']) and x['overall']['grade'] is None and br['grade'] is None
       and (x['overall']['count'], x['overall']['of']) == (4, 10), 'four checks, all A: no letter, 4 of 10 checks')
    x, _ = grade({**good, 'trend': {'0y': {'eps': 5.0}, '+1y': {'eps': 5.1, 'growth': 0.02}}})
    rule = next(g for g in stock.GRADES if g[0] == 'peg')[2]
    ok({g['key']: g['grade'] for g in x['grades']}['peg'] == 'F' and 'Growth of 2% or less fails.' in rule, 'growth of 2% or less fails the PEG check, and the rule says so')


def _sessions(start, n):
    d, out = date.fromisoformat(start), []
    while len(out) < n:
        if market.trading_day(d):
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class _Px:
    """Made-up closes: {symbol: {day: close}}, with the methods of analytics.Prices the figures use."""
    def __init__(self, bars):
        self.bars = {s: (sorted(b), [b[d] for d in sorted(b)], [b[d] for d in sorted(b)]) for s, b in bars.items()}
        self.live, self.live_day, self.splits, self.trade_px = {}, None, {}, {}
    adj, px, returns, _factor = analytics.Prices.adj, analytics.Prices.px, analytics.Prices.returns, analytics.Prices._factor


def _advice(ok):
    moves, daily = analytics.gap_returns([100, None, 110], ['2026-12-01', '2026-12-02', '2026-12-03'])
    ok(moves == [None, None, 110 / 100 - 1] and daily == [False] * 3, 'closes of 100, missing, 110: +10% in all, and no daily return, 0% or 10%, out of it')
    days = _sessions('2026-03-02', 160)
    rnd = random.Random(8)
    voo, you, v, y = {}, [], 500.0, 1000.0
    for i, d in enumerate(days):
        r = rnd.uniform(-0.01, 0.011) if i else 0.0
        v, y = v * (1 + r), y * (1 + 1.5 * r + (0.0005 if i else 0))
        voo[d] = v
        you.append(y)
    hole = days[80]

    def perf(flow=None, value=None, q=None, irx=None):
        px = _Px({'VOO': voo, 'QQQM': q or {d: x / 2 for d, x in voo.items() if d != hole}, '^IRX': {days[0]: 4.0 if irx is None else irx}})
        return analytics._performance({'dates': days, 'value': value or you, 'flow': flow or [0.0] * len(days)}, px, days[-1])
    p = perf()
    q = p['bench']['QQQM']
    ok(near(q['twr'], p['bench']['VOO']['twr'], 1e-9) and q['missing'] == [hole] and q['stats']['days'] == len(days) - 3
       and q['stats']['worst_day'] != 0 and not q['incomplete'] and near(q['final'], p['bench']['VOO']['final'], 0.01),
       'a day without a price: the total carries across it, and the day and the one after it are no daily returns')
    ok(near(p['beta'], 1.5, 0.01) and p['stats']['days'] == len(days) - 1, f"beta from matched days ({p['beta']:.2f})")
    fl = [0.0] * len(days)
    fl[80] = 100.0
    vals = [x + (100 if i >= 80 else 0) for i, x in enumerate(you)]
    q = perf(fl, vals)['bench']['QQQM']
    ok(q['incomplete'] and q['final'] is None and near(q['twr'], p['bench']['QQQM']['twr'], 1e-9), 'money that moved on that day makes the same-money figure incomplete, not a guess')
    fl = [0.0] * (len(days) - 1) + [100.0]
    q = perf(fl, you[:-1] + [you[-1] + 100], {d: x for d, x in voo.items() if d != days[-1]})['bench']['QQQM']
    ok(not q['incomplete'] and near(q['final'], q['value'][-2] + 100, 0.01), "money in today, before today's close is in, does not")
    jump = you[:60] + [x * 6 for x in you[60:]]
    j = perf(value=jump)
    ok(j['odd'] == [days[60]] and j['stats']['best_day'] < 0.05 and '1 day jumped more than prices do' in j['note'], 'a jump no price makes is named, not turned into a 0% day')
    ok(perf(irx=0.0)['stats']['rf'] == 0 and near(perf()['stats']['rf'], 0.04, 1e-9), 'a Treasury yield of zero is zero, not 4%')
    ok(_Px({'A': {'2026-12-01': 10, '2026-12-03': 11, '2026-12-04': 11.0, '2026-12-07': 12}}).returns('A', '2026-12-01').keys() == {'2026-12-04', '2026-12-07'},
       'a move across a missed session is no daily return; one across a weekend is')

    def model(n, perf_=None):
        pf = perf_ or perf()
        cut = lambda x: x[-n:]                                                                                 # noqa: E731
        return {'today': days[-1], 'positions': [], 'accounts': [], 'm2': {}, 'margin': [],
                'history': {'dates': cut(days), 'value': cut(you), 'flow': [0.0] * n, 'loan': [0.0] * n,
                            'accounts': [{'account': 'Test', 'value': cut(you), 'flow': [0.0] * n}]},
                'performance': {**pf, 'index': cut(pf['index']), 'bench': {k: {**b, 'px': cut(b['px'])} for k, b in pf['bench'].items()}}}

    def market_take(n):
        m = model(n)
        sc = advice.scorecard(m)
        return m, sc, next(t for t in advice.takes(m, {'score': sc}) if t['key'] == 'market')
    m, sc, t = market_take(121)
    pts = (sc[0]['you']['ret'] - sc[0]['VOO']['ret']) * 100
    ok(f'Ahead of VOO by {pts:.1f} points. Your market beta was 1.50 over the same period.' in t['text'] and 'Stock picking' not in t['text'],
       '120 matched days: "' + t['text'].split('for VOO. ')[1] + '"')
    ok('so far' in t['text'] and sc[0]['so_far'] and sc[0]['key'] == 'all' and near(sc[0]['you']['annual'], sc[0]['you']['ret'], 1e-12), 'under a year reads so far, and is not made yearly')
    _, _, t = market_take(120)
    ok('points.' in t['text'] and 'beta' not in t['text'], '119 matched days: no beta')
    a = advice.accounts(m)[0]
    ok(not a['full_year'] and near(a['ret'], sc[0]['you']['ret'], 1e-9) and near(a['beat'], sc[0]['VOO']['beat'], 0.01), "an account's year so far, against the same money in VOO")
    m['history']['accounts'][0]['value'] = [None if i == 50 else x for i, x in enumerate(m['history']['accounts'][0]['value'])]
    b = advice.accounts(m)[0]
    m['history']['accounts'][0]['flow'][50] = 25.0
    c = advice.accounts(m)[0]
    ok(near(b['ret'], a['ret'], 1e-9) and c['ret'] is None and c['beat'] is None, 'an account with a day missing: carried across, or incomplete when money moved that day')


def _finder(ok):
    from fin import finder as fd
    from fin.db import DB
    # a company abroad: the price and market value in dollars, its own figures turned into dollars first
    from fin import fx
    db = DB(os.path.join(tempfile.mkdtemp(prefix='basis-stocks-'), 't.db'))
    fd.setup(db)
    import time
    db.x('INSERT INTO quotes(symbol, data, at) VALUES(?,?,?)', ('JPYUSD=X', json.dumps({'regularMarketPrice': 0.0062}), time.time()))
    db.x('INSERT INTO quotes(symbol, data, at) VALUES(?,?,?)', ('KRWUSD=X', json.dumps({'regularMarketPrice': 0.0007}), time.time() - 30 * 86400))
    db.many('INSERT INTO prices(symbol, d, close, adj) VALUES(?,?,?,?)', [('JPYUSD=X', '2025-03-03', 0.0066, 0.0066), ('JPYUSD=X', '2025-03-07', 0.0068, 0.0068), ('GBPUSD=X', '2025-03-07', 1.29, 1.29)])
    ok(fx.rate_on(db, 'JPY') == 0.0062 and fx.rate_on(db, 'JPY', '2025-03-05') == 0.0066 and near(fx.rate_on(db, 'GBp', '2025-03-10'), 0.0129) and fx.rate_on(db, 'USD', '1999-01-04') == 1.0,
       "exchange rates: today's quote, or the last close on or before the day")
    ok(fx.rate_on(db, 'JPY', '2025-04-30') is None and fx.rate_on(db, 'JPY', '2025-03-01') is None and fx.rate_on(db, 'KRW') is None and fx.rate_on(db, None) is None,
       'and nothing when the currency is not known or the only rate is a week old')
    co = lambda sym, cur, country, k, **f: (                                                                              # noqa: E731
        db.x('INSERT INTO finder_stocks(sym, data) VALUES(?,?)', (sym, json.dumps({'sym': sym, 'name': sym, 'sector': 'Industrials', 'price': 200.0, 'cap': 2.5e11, 'eps': 20.0, 'feps': 21.0, 'cur': cur}))),
        db.x('INSERT INTO finder_facts(sym, at, data) VALUES(?,?,?)', (sym, time.time(), json.dumps({'v': fd.FACTS_V, 'country': country, 'cur': cur, 'revenue': 3e11 * k, 'ebitda': 4e10 * k,
                                                                                                     'fcf': 1e10 * k, 'debt': 5e10 * k, 'cash': 6e10 * k, **f}))))
    co('HOME', 'USD', 'United States', 1)
    co('TOKYO', 'JPY', 'Japan', 1 / 0.0062)
    co('SEOUL', 'KRW', 'South Korea', 1 / 0.0007)
    co('BLANK', None, 'Bermuda', 1)
    co('OLDER', None, 'United States', 1)
    old = json.loads(db.one("SELECT data FROM finder_facts WHERE sym='OLDER'")['data'])
    db.x("UPDATE finder_facts SET data=? WHERE sym='OLDER'", (json.dumps({k: v for k, v in old.items() if k != 'cur'}),))
    r = {x['sym']: x for x in fd.build(db)}
    same = lambda a, b: all(near(r[a][k], r[b][k], 1e-9) for k in ('ps', 'ev_ebitda', 'fcf_yield')) and r[a]['cats'] == r[b]['cats']       # noqa: E731
    ok(near(r['HOME']['ps'], 250 / 300) and same('TOKYO', 'HOME') and near(r['TOKYO']['debt'], 5e10, 1), 'the same company reporting in yen has the same price to sales, EV/EBITDA, cash flow yield and categories')
    ok(r['SEOUL']['ps'] is None and r['SEOUL']['ev_ebitda'] is None and 'netcash' in r['SEOUL']['cats'],
       'with no rate those are unknown, and more cash than debt still shows')
    ok(r['BLANK']['ps'] is None and same('OLDER', 'HOME'), "a currency that isn't known: unknown; a US company read before Basis kept them: dollars")


def run(ok):
    from fin import finder as _f
    one_time = {'eps': 14.7, 'feps': -8.5, 'off_high': -0.85, 'ps': 0.5}
    ok(not _f._lens_ok('dip', one_time, None) and not _f._lens_ok('value', one_time, None) and _f._lens_ok('dip', {**one_time, 'feps': 1.0}, None),
       'a one-time gain does not make a company profitable')
    _tax(ok)
    _glory(ok)
    _stock(ok)
    _advice(ok)
    _finder(ok)
