"""Offline checks of the options rules agreed on Dec 21 and 22, 2026: lots by account, prices and fills, the bitcoin ladder, the
target pick, the overnight estimate. Contracts and amounts here are made up. tools/smoke.py calls run(ok)."""
import os
import sys
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

MON = datetime(2026, 12, 7, 10, 0)            # a Monday morning; that week's Friday is the 11th
FRI = date(2026, 12, 11)


def epoch(d):
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


class Yahoo:
    """Chains by expiry: {symbol: {date: {'calls': [...], 'puts': [...]}}}, all with the market open."""

    def __init__(self, chains, px, state='REGULAR'):
        self.c, self.px, self.state = chains, px, state

    def options(self, sym, exp=None):
        days = self.c[sym]
        d = min(days) if exp is None else next(x for x in days if epoch(x) == exp)
        side = lambda k: [dict(o) for o in days[d].get(k) or ()]
        return {'expirations': [epoch(x) for x in sorted(days)], 'expiration': epoch(d), 'calls': side('calls'), 'puts': side('puts'),
                'quote': {'regularMarketPrice': self.px[sym], 'marketState': self.state, 'regularMarketTime': time.time() - 60}}

    def _get(self, url):
        return {}


class Prices:
    def __init__(self, bars=None):
        self.bars = bars or {}


def opt(strike, bid, ask, iv=0.4, oi=500):
    return {'strike': strike, 'bid': bid, 'ask': ask, 'impliedVolatility': iv, 'lastPrice': bid, 'openInterest': oi, 'contractSymbol': f'X{strike}'}


def book(sym, px, held, opts=(), **more):
    """A model with one stock. held: [(account id, shares, average cost)]; opts: [(account id, strike, expiry, contracts)]."""
    accounts = [{'id': i, 'name': f'Account {i}', 'kind': 'ira', 'cash': 0.0, 'is_margin': False, 'options':
                 [{'status': 'open', 'qty': -n, 'right': r, 'strike': k, 'expiry': e, 'underlying': sym, 'key': f'{sym}{k}{e}'}
                  for j, r, k, e, n in opts if j == i]} for i, _, _ in held]
    qty = sum(q for _, q, _ in held)
    return {'today': '2026-12-07', 'accounts': accounts, 'margin': [], 'positions': [
        {'symbol': sym, 'class': 'Stock', 'qty': qty, 'value': qty * px, 'price': px, 'avg_cost': held[0][2],
         'accounts': [{'id': i, 'name': f'Account {i}', 'qty': q, 'avg_cost': c} for i, q, c in held]}], **more}


@contextmanager
def at(now, fri=FRI):
    """The options modules' clock, stopped at a New York time. fri: the week's expiry (None: the calendar's own)."""
    from fin import options
    old, stop = (options.eastern_now, options.target_friday), lambda: now.replace(tzinfo=timezone(timedelta(hours=-5)))
    options.eastern_now = stop
    if fri:
        options.target_friday = lambda n=None: fri
    try:
        yield
    finally:
        options.eastern_now, options.target_friday = old


def lots(ok):
    from fin import options as o
    b = book('XYZ', 50.0, [(1, 60, 40.0), (2, 60, 45.0)])
    ok(sum(a['free'] for a in o.allocate(b, 'XYZ')) == 0, 'lots by account: 60 shares in one and 60 in another carry no call')
    b = book('XYZ', 50.0, [(1, 100, 40.0), (2, 100, 45.0)], [(1, 'C', 55.0, '2026-12-11', 1)])
    got = {a['id']: a['free'] for a in o.allocate(b, 'XYZ')}
    ok(got == {1: 0, 2: 1}, f'lots by account: 100 and 100 with a call open in the first leaves one, in the second (got {got})')
    b = book('XYZ', 50.0, [(1, 300, 40.0), (2, 200, 45.0)], [(1, 'C', 55.0, '2026-12-11', 1)])
    got = {a['id']: a['free'] for a in o.allocate(b, 'XYZ', {'max_contracts': 3, 'keep_uncovered': 100})}
    ok(got == {1: 2, 2: 0}, f'lots by account: a limit of 3 with one open leaves 2, and the second account keeps the 100 back (got {got})')
    b = book('XYZ', 50.0, [(1, 160, 40.0), (2, 140, 45.0)])
    free = lambda b, **rule: {a['id']: a['free'] for a in o.allocate(b, 'XYZ', rule)}
    ok(free(b, keep_uncovered=100) == {1: 1, 2: 1} and free(b, keep_uncovered=101) == {1: 1, 2: 0} and free(b, keep_uncovered=100, max_contracts=1) == {1: 1, 2: 0},
       f"lots by account: 160 and 140 with 100 kept back is two calls, one with 101 or a limit of one (got {free(b, keep_uncovered=100)})")
    b = book('XYZ', 50.0, [(1, 200, None), (2, 160, 45.0), (3, 100, 40.0)])
    ok(free(b, max_contracts=2) == {1: 2, 2: 0, 3: 0} and free(b, max_contracts=2, calls_above_basis=True) == {1: 0, 2: 1, 3: 1},
       'lots by account: with calls only over your cost, a limit goes to the accounts that can use it, the lowest cost first')
    b = book('XYZ', 50.0, [(1, 100, 40.0), (2, 250, 45.0)], [(1, 'C', 55.0, '2026-12-11', 1)])
    got = {a['id']: (a['free'], a['lots']) for a in o.allocate(b, 'XYZ', {'keep_uncovered': 50})}
    ok(got == {1: (0, 1), 2: (2, 2)}, f'lots by account: a lot under an open call counts again once the call is gone (got {got})')
    m = {'accounts': [{'id': 1, 'name': 'Margin', 'kind': 'margin', 'cash': 50000.0, 'is_margin': True, 'options': []}], 'margin': []}
    ok(o.put_room(m)[0]['free'] == 0, 'a margin account whose buffer is not known gets no put')
    m['margin'] = [{'account': 'Margin', 'excess': 8000.0}]
    ok(o.put_room(m, 2000.0)[0]['free'] == 6000.0, 'a margin account secures a put from its buffer over the alert line')
    m['accounts'][0].update(is_margin=False, cash=9000.0, options=[{'status': 'open', 'qty': -1, 'right': 'P', 'strike': 50.0}])
    ok(o.put_room(m)[0]['free'] == 4000.0, 'a cash account from its cash less what its open puts hold')


def prices(ok):
    from fin import options as o
    p = lambda c, buy=False, live=True: o._price_of({**c, '_live': live, '_atm': 0.4}, 100.0, 'C', 7 / 365, 0.04, buy)[:2]
    ok(p(opt(105, 1.0, 1.2)) == (1.0, 'bid') and p(opt(105, 1.0, 1.2), True) == (1.2, 'ask'), 'prices: a sale counts the bid, a purchase the ask')
    ok(p(opt(105, 1.3, 1.2)) == (0.0, 'No usable quote') and p(opt(105, 0, 1.2))[0] == 0 and p(opt(105, 1.0, 0), True)[0] == 0,
       'prices: a bid over the ask is no usable quote, and a side nobody is on is no price')
    ok(p(opt(105, 0, 0))[0] == 0 and p(opt(105, 0, 0), live=False)[1] == 'estimate', 'prices: no quotes in the session is no price; with the market closed it is an estimate')
    ok(o.limit_to_try(opt(105, 1.0, 1.2)) == 1.1 and o.limit_to_try(opt(105, 0.03, 0.40)) is None, 'prices: the middle of a tight market is only a limit to try')


def clocks(ok):
    """One time left for every price: now to the close on the expiry day."""
    from fin import options as o
    eve = date(2026, 12, 24)                                                        # closes at 1 PM
    hours = lambda *a: o.years_left(eve, datetime(2026, 12, 24, *a)) * 8760
    ok(abs(hours(11, 0) - 2) < 1e-9 and abs(hours(12, 59) - 1 / 60) < 1e-9 and hours(13, 0) == hours(15, 0) == 0 and
       abs(o.years_left(FRI, datetime(2026, 12, 10, 15, 0)) * 365 - 25 / 24) < 1e-9, 'time left: to the minute, to an early close too, and nothing after it')
    ok(o.bs(103.0, 100.0, 0, 0.4, 0.04, 'C') == (3.0, 1.0) and o.bs(99.0, 100.0, 0, 0.4, 0.04, 'C') == (0.0, 0.0) and
       o._price_of({**opt(100, 3.0, 3.2), '_live': True, '_atm': 0.4}, 103.0, 'C', 0, 0.04)[:2] == (0.0, 'expired'),
       'time left: a contract at its close is worth what it finishes in the money, and is never offered for sale')
    d = o.bs(100.0, 101.0, o.years_left(FRI, datetime(2026, 12, 11, 15, 0)), 0.5, 0.04, 'C')[1]
    ok(0.02 < d < 0.04, f'time left: an hour before expiry a $101 call on a $100 stock reads about 0.03 delta, not 0.34 (got {d:.2f})')
    y = lambda *a: o.sessions_left(datetime(*a), FRI)
    ok(y(2026, 12, 11, 9, 30) == 1 and y(2026, 12, 10, 9, 30) == 2 and y(2026, 12, 7, 8, 0) == 5 and abs(y(2026, 12, 10, 12, 45) - 1.5) < 1e-9 and y(2026, 12, 11, 16, 0) == 0.05,
       'time left: sessions to the close on expiry, less what is gone of the day')


def cutoffs(ok):
    """New calls stop on their expiry day at 1:30 PM, 10:30 AM on an early close."""
    from fin import options as o
    eve = date(2026, 12, 24)
    ok([o.too_late(d, datetime(d.year, d.month, d.day, h, m)) for d, h, m in ((FRI, 13, 29), (FRI, 13, 30), (eve, 10, 29), (eve, 10, 30))] == [False, True] * 2
       and not o.too_late(FRI, datetime(2026, 12, 10, 15, 0)), 'cut-off: 1:30 PM on the expiry day, 10:30 AM on an early close, none the day before')
    q = {'VOO': {'marketState': 'REGULAR'}, 'XYZ': {'regularMarketPrice': 100.0, 'marketState': 'REGULAR'}}
    flat = {'XYZ': ([f'd{i}' for i in range(250)], [100.0 + (i % 2) for i in range(250)], [100.0 + (i % 2) for i in range(250)])}
    sides = lambda *ks: [opt(k, b, b + 0.02, 0.5) for k, b in ks]
    calls, puts = sides((100.5, 0.6), (101, 0.4), (101.5, 0.3), (102, 0.25)), sides((98.5, 0.3), (99, 0.45), (99.5, 0.6))
    days = lambda exp, now: {'XYZ': {exp: {'calls': calls, 'puts': puts}, now.date() + timedelta(days=5): {'calls': []}}}

    def look(now, exp):
        """(the menu's calls, the reasons for skips)."""
        with at(now, None):
            menu, m = o.Menu(Yahoo(days(exp, now), {'XYZ': 100.0}), None), book('XYZ', 100.0, [(1, 100, 101.8)], sells_options=True)
            m['accounts'][0]['cash'] = 50000.0
            mn = menu.build(m, q, Prices(flat), {'watch': ['XYZ']})
        return [r['strike'] for r in mn['calls']], [x['reason'] for x in mn['skips'] if x['side'] == 'call']
    for exp, open_, shut, said in ((FRI, (13, 29), (13, 30), '1:30 PM'), (eve, (10, 29), (10, 30), '10:30 AM')):
        a, b = (look(datetime(exp.year, exp.month, exp.day, *t), exp) for t in (open_, shut))
        ok(a[0] and not b[0] and any(said in r for r in b[1]), f'cut-off: the menu offers no new call expiring that day from {said} (got {a[0]}, {b[0]}, {b[1]})')


def target_picks(ok):
    from fin import options as o
    rows = [{'strike': 105.0, 'bid': 1.6, 'delta': 0.29}, {'strike': 110.0, 'bid': 1.2, 'delta': 0.2}, {'strike': 115.0, 'bid': 0.5, 'delta': 0.1}, {'strike': 100.5, 'bid': 3.0, 'delta': 0.45}]
    ok(o.target_pick(rows, 1.0) == rows[1] and o.target_pick(rows, 1.5) == rows[0] and o.target_pick(rows[3:], 1.0) is None and o.nothing_pays({'target_low': 1.0}) == 'Nothing pays 1% a week at 0.30 delta or less.',
       'target pick: the highest strike paying the target, never over 0.30 delta')
    # through the menu, account by account
    chain = {'XYZ': {FRI: {'calls': [opt(k, b, b + 0.05) for k, b in ((101, 2.0), (103, 1.3), (104, 1.05), (105, 0.8), (108, 0.2))]}}}
    q = {'VOO': {'marketState': 'REGULAR'}, 'XYZ': {'regularMarketPrice': 100.0, 'marketState': 'REGULAR'}}
    flat = {'XYZ': ([f'd{i}' for i in range(250)], [100.0 + (i % 2) for i in range(250)], [100.0 + (i % 2) for i in range(250)])}
    with at(MON):
        menu = o.Menu(Yahoo(chain, {'XYZ': 100.0}), None)
        mn = menu.build(book('XYZ', 100.0, [(1, 100, 60.0), (2, 100, 104.5)]), q, Prices(flat), {})
        got = {(r['account_id'], r['strike'], r['premium']) for r in mn['calls'] if r['target']}
        ok(got == {(1, 104, 1.05), (2, 104, 1.05)}, f"target pick: each account's call at the bid, the highest strike paying $1 (got {got})")
        # the $105 call covers the second account's cost but pays 80 cents, under the $1 target
        lose = next(r for r in mn['calls'] if r['account_id'] == 2 and r['strike'] == 104)
        ok(lose['loss'] == 0 and o.assigned_loss(110.0, 105.0, 1.0, 2) == 800.0 and o.assigned_loss(None, 105.0, 1.0, 2) == 0,
           'the loss if assigned is after the premium, for every contract')
        mn = menu.build(book('XYZ', 100.0, [(1, 100, 60.0), (2, 100, 104.5), (3, 100, None)]), q, Prices(flat), {'symbols': {'XYZ': {'calls_above_basis': True}}})
        got = {(r['account_id'], r['strike']) for r in mn['calls']}
        ok(got == {(1, 104), (2, 105), (1, 101)} and any('isn\u2019t known' in x['reason'] for x in mn['skips']),
           f"calls only above your cost: a strike under it is never offered, and an unknown cost is skipped (got {got})")


def ladder(ok):
    from fin import bitcoin as bc, options as o
    x = lambda *ds: [{'strike': 60.0 - 20 * d, 'delta': d} for d in ds]
    got = lambda rows, n: [(r['delta'], r['n']) for r in bc._ladder(rows, n)]
    ok(got(x(.41, .55), 2) == [], 'ladder: nothing at 0.40 delta or less, so the next expiry')
    ok(got(x(.12, .34, .28, .39), 3) == [(.12, 1), (.28, 1), (.34, 1)], f"ladder: .12, .28 and .34 for three lots (got {got(x(.12, .34, .28, .39), 3)})")
    ok(got(x(.2), 7) == [(.2, 7)] and got(x(.1, .2, .3), 5) == [(.1, 3), (.2, 1), (.3, 1)], 'ladder: seven lots and one strike is 7 on it; extra lots go on the safest')
    ok([d for d, _ in got(x(.06, .1, .18, .25, .3), 3)] == [.06, .18, .3],
       'ladder: more strikes than lots are spread evenly by delta')
    soon, later = date(2026, 12, 7), date(2026, 12, 9)
    chain = {'IBIT': {soon: {'calls': [opt(50.15, 0.6, 0.62, 0.6), opt(51, 0.03, 0.09, 0.6)]},
                      later: {'calls': [opt(k, b, b + 0.02, 0.6) for k, b in ((52, 0.45), (53, 0.25), (54, 0.12), (54, 0.12))]}}}
    q = {'IBIT': {'regularMarketPrice': 50.0, 'marketState': 'REGULAR', 'regularMarketTime': time.time()}}
    m = book('IBIT', 50.0, [(1, 200, 60.0), (2, 100, None)], sells_options=True)
    m['positions'][0]['class'] = 'ETF'
    menu = o.Menu(Yahoo(chain, {'IBIT': 50.0}), None)
    with at(MON):
        out = {c['account_id']: c for c in bc.calls(m, q, menu, {'target_low': 0.3}, {'IBIT': 0.00057}, 90000.0, now=MON)}
        one = out[1]
        ok(one['expiry'] == '2026-12-09' and [p['strike'] for p in one['picks']] == [54, 52] and one['contracts'] == 2 and not one['stale'],
           f"ladder: a 3 cent bid is out and 0.40 delta is the limit, so the next expiry, one entry a strike (got {one['expiry']}, {[(p['strike'], p['n']) for p in one['picks']]})")
        ok(one['picks'][0]['loss'] == round(100 * (60 - 54 - 0.12), 2) and 'Loss if assigned at this premium' in bc.calls_alert(one)['body'] and out[2]['picks'][0]['loss'] == 0,
           'ladder: a strike under your cost shows the loss if assigned, after the premium')
        rule = {'target_low': 0.3, 'symbols': {'IBIT': {'calls_above_basis': True}}}
        out = {c['account_id']: c for c in bc.calls(m, q, menu, rule, {'IBIT': 0.00057}, 90000.0, now=MON)}
        ok('error' in out[1] and 'isn\u2019t known' in out[2]['error'], 'ladder: calls only above your cost, and an unknown cost is skipped')
        for c in menu.cache.values():
            c[1]['at'] -= 3600
        ok(bc.calls(m, q, menu, {'target_low': 0.3}, {'IBIT': 0.00057}, 90000.0, now=MON)[0]['stale'], 'ladder: an hour-old chain is marked, not shown as live')


def overnight(ok):
    import math
    import random
    from fin import estimate as e
    rnd, day = random.Random(5), date(2026, 1, 1)
    days = [(day + timedelta(days=i)).isoformat() for i in range(201)]

    def walk(sd):
        out, p = {}, 100.0
        for d in days:
            p *= math.exp(rnd.gauss(0, sd))
            out[d] = p
        return out
    f4 = {'ES=F': walk(0.01), 'NQ=F': walk(0.012), 'RTY=F': walk(0.013), 'BTC-USD': walk(0.03), 'ETH-USD': walk(0.04)}
    px = [(d, 50 * (f4['ES=F'][d] / 100) * (f4['BTC-USD'][d] / 100) ** 1.5) for d in days]
    full = e._model(px, f4)
    gap = e._model(px, {**f4, 'RTY=F': {}, 'ETH-USD': {}})
    ok(dict(gap['factors']) == dict(full['factors']) and {f for f, _ in gap['factors']} == {'ES=F', 'BTC-USD'} and gap['days'] == 200,
       f"overnight: a factor with no prices that isn't used costs a model nothing (got {gap['factors']})")
    no = {'BTC-USD': f4['BTC-USD']}
    ok(e._model(px, no) is None and [f for f, _ in e._model(px, no, True)['factors']] == ['BTC-USD'] and e._model(px[:40], no, True) is None,
       'overnight: with no index futures, Bitcoin alone is used only for a holding linked to it, with 60 days or more')
    wild = [(d, 50 * (f4['ES=F'][d] / 100) ** 9) for d in days]
    held = e._model(wild, {'ES=F': f4['ES=F']})
    ok(held['factors'] == [['ES=F', 6.0]] and 0.85 < held['r2'] < 0.93, f"overnight: how well a model fits is read after its betas are held to their limits (got {held['r2']})")
    ok(e._fund('IBIT') and not e._fund('MSTR'), 'overnight: only a listed spot bitcoin fund starts from its regular close')

    class DB:
        s = {}
        setting = lambda self, k, d=None: self.s.get(k, d)
        set_setting = lambda self, k, v: self.s.__setitem__(k, v)
    db, t = DB(), lambda *a: datetime(*a, tzinfo=timezone(timedelta(hours=-5)))
    q = {'XYZ': {'regularMarketPrice': 100.0, 'regularMarketTime': t(2026, 12, 4, 16, 0).timestamp()}}
    old = dict(e.CURRENT)
    try:
        e.CURRENT.update(quotes={})
        e.keep(db, q, ['XYZ'], t(2026, 12, 4, 20, 5))                         # Friday: tomorrow is no market day
        none = dict(db.s)
        e.keep(db, q, ['XYZ'], t(2026, 12, 6, 20, 1))
        e.CURRENT.update(quotes={'XYZ': {'price': 101.0, 'base_at': q['XYZ']['regularMarketTime']}})
        e.keep(db, q, ['XYZ'], t(2026, 12, 6, 20, 31))
        e.CURRENT.update(quotes={'XYZ': {'price': 102.0, 'base_at': q['XYZ']['regularMarketTime']}})
        e.keep(db, q, ['XYZ'], t(2026, 12, 6, 20, 40))
        e.keep(db, q, ['XYZ'], t(2026, 12, 7, 9, 0))
        e.keep(db, q, ['XYZ'], t(2026, 12, 7, 9, 40))                          # its quote is still Friday's
        q['XYZ'].update(regularMarketTime=t(2026, 12, 7, 9, 41).timestamp(), regularMarketOpen=101.7)
        e.keep(db, q, ['XYZ'], t(2026, 12, 7, 9, 42))
    finally:
        e.CURRENT.update(old)
    ok(not none and db.s['est_log'] == {'2026-12-07': {'XYZ': {'pm': 101.0, 'am': 102.0, 'open': 101.7, 'real': []}}},
       f"overnight: the 8 PM and 9 AM estimates are kept beside the open (got {db.s['est_log']})")


def dividends(ok):
    """A dividend going ex at the next open comes off an estimate, once."""
    from fin import estimate as e, market
    ny = lambda *a: datetime(*a, tzinfo=timezone(timedelta(hours=-5)))
    t = lambda *a: ny(*a).timestamp()

    class DB:
        rows = [{'symbol': 'DIVX', 'ex': '2026-12-08', 'amount': 1.0, 'source': 'yahoo'}, {'symbol': 'DIVX', 'ex': '2026-12-08', 'amount': 1.0, 'source': 'nasdaq'},
                {'symbol': 'LATER', 'ex': '2026-12-09', 'amount': 1.0, 'source': 'nasdaq'}]
        setting = lambda self, k, d=None: {'models': {s: {'factors': [['ES=F', 1.0]], 'r2': 0.9, 'days': 200} for s in ('DIVX', 'LATER', 'BARE')}} if k == 'est_models' else d
        q = lambda self, sql, a=(): [r for r in self.rows if r['ex'] >= a[0]]
    old = dict(e.CURRENT), dict(e._BARS), market.eastern_now, time.time

    def run(now, last):
        """The estimates at `now` for prices last traded at `last`."""
        market.eastern_now, time.time = lambda: now.replace(tzinfo=None), lambda: now.timestamp()
        q = {s: {'regularMarketPrice': 50.0, 'regularMarketTime': last, 'exDividendDate': epoch(date(2026, 12, 8))} for s in ('DIVX', 'LATER', 'BARE')}
        q['ES=F'] = {'regularMarketPrice': 6000.0, 'regularMarketTime': now.timestamp() - 60}
        e._BARS['bars'] = {'ES=F': [(last - 900, 5997.0)]}
        return dict(e.compute(DB(), q, ['DIVX', 'LATER', 'BARE'])['quotes'])
    try:
        close = t(2026, 12, 7, 16, 0)
        eve = run(ny(2026, 12, 7, 20, 30), close)
        early = run(ny(2026, 12, 7, 17, 30), close)
        morning_ = run(ny(2026, 12, 8, 6, 0), close)
        done = run(ny(2026, 12, 8, 6, 0), t(2026, 12, 8, 4, 30))
    finally:
        e.CURRENT.clear(), e._BARS.clear()
        e.CURRENT.update(old[0]), e._BARS.update(old[1])
        market.eastern_now, time.time = old[2:]
    up = 50 * 6000 / 5997
    px = lambda x, s='DIVX': round(x[s]['price'] - up, 6)
    ok(px(eve) == px(morning_) == -1 and px(eve, 'LATER') == 0 and eve['DIVX']['ex'] == '2026-12-08', f'overnight: a $1.00 dividend comes off the estimate for the open it goes ex at, once (got {px(eve)})')
    ok(px(done) == 0, 'overnight: a trade from the ex-date already has the dividend out')
    ok(px(early) == 0, 'overnight: after hours the evening before, shares still trade with it')
    ok(eve['BARE']['ex_bare'] == '2026-12-08' and px(eve, 'BARE') == 0, 'overnight: an ex-date with no known amount is flagged, not guessed')


def run(ok):
    lots(ok)
    prices(ok)
    clocks(ok)
    cutoffs(ok)
    target_picks(ok)
    ladder(ok)
    overnight(ok)
    dividends(ok)


if __name__ == '__main__':
    bad = []
    run(lambda cond, what: (print(('ok   ' if cond else 'FAIL ') + what), cond or bad.append(what)))
    print(len(bad), 'failed')
