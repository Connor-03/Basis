"""Offline money regressions. Run python3 tools/smoke_money.py from the source tree.

Only temporary SQLite databases, made-up portfolios and local feed stand-ins.
The HTTP handlers are called directly. No listener or background loop is started.
"""
import json
import os
import socket
import sqlite3
import sys
import tempfile
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
folder = tempfile.TemporaryDirectory()
home = folder.name
os.environ.update(BASIS_TEST='1', FIN_DATA=home, FIN_MODE='server', FIN_PREVIEW='1',
                  FIN_BACKUPS=home + '/backups', FIN_LOGS=home + '/logs', FIN_CONFIG=home + '/config.json')
Path(os.environ['FIN_CONFIG']).write_text(json.dumps(dict(port=8440, binds=[], hosts=[])))


def offline(*args, **kw):
    raise AssertionError('The money tests must stay offline.')


socket.getaddrinfo = socket.create_connection = offline
from fin import analytics as an, db, engine, fx, imports, intraday, market, options, reconcile, robinhood, snaptrade, sync, tax
import server as s

s.PREVIEW = False
today = market.today().isoformat()
connections = [s.db]
tests = []


def test(fn):
    tests.append(fn)
    return fn


def ok(cond, what):
    if not cond:
        raise AssertionError(what)
    print('ok   ' + what)


def rejects(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


def day(n):
    return (market.today() + timedelta(days=n)).isoformat()


def fresh(broker="robinhood", kind='taxable', name='test'):
    imports._NORM.clear()
    d = db.DB(os.path.join(home, str(len(connections)) + '.db'))
    connections.append(d)
    s.db = d
    s.bump(True)
    acct(d, broker, kind, name)
    return d


def acct(d, broker="robinhood", kind='taxable', name='test'):
    return d.x("INSERT INTO accounts(name,broker,kind) VALUES(?,?,?)",(name,broker,kind))


def raw(d,dt,fp,data,aid=1,imp=1,pos=1):
    return d.x("INSERT INTO raw_rows(account_id,import_id,pos,fp,occ,activity_date,data) VALUES(?,?,?,?,?,?,?)",(aid,imp,pos,fp,1,dt,json.dumps(data)))


def act(d,dt,typ="BUY",sym="XYZ",q=10,px=100,amt=None,aid=1,**kw):
    if amt is None:
        amt = q * px * (-1 if typ == 'BUY' else 1)
    n=d.one("select count(*) n from raw_rows")['n']+1
    return raw(d,dt,'snap:'+str(n),dict(type=typ,symbol=sym,trade_date=dt,units=q,price=px,amount=amt,**kw),aid)


def bar(d,dt,sym="XYZ",px=100,adj=None):
    d.x("insert or replace into prices values(?,?,?,?)",(sym,dt,px,px if adj is None else adj))


def quote(d,sym="XYZ",px=100,**kw):
    d.x("insert or replace into quotes values(?,?,?)",(sym,json.dumps(dict(symbol=sym,regularMarketPrice=px,**kw)),time.time()))


def snapshot(d,dt,qty,cost=None,sym='XYZ',cash=0,aid=1):
    return raw(d,dt,'snapshot:'+dt,dict(positions=[dict(symbol=sym,qty=qty,cost=cost)],cash=cash),aid)


def rh(d,dt,code="Buy",sym="XYZ",q=10,px=100,amt=-1000,desc="Company",aid=1):
    data=dict(zip(robinhood.FIELDS,[dt,dt,dt,sym,desc,code,str(q),str(px),str(amt)]))
    n=d.one("select count(*) n from raw_rows")['n']+1
    return raw(d,dt,'csv'+str(n),data,aid,pos=n)


def run(d,aid=1):
    ev,basis=imports.account_events(d,aid)
    splits={}
    for row in d.q("select * from splits"):
        splits.setdefault(row['symbol'],[]).append((row['d'],row['ratio']))
    op=[dict(x,date=x['as_of']) for x in d.q('select * from opening where account_id=?',(aid,))]
    return engine.Replay({},op,basis=basis,price_on=lambda s,dt:100).run(ev,splits)


def model(d,**kw):
    return an.build(d,sync.cached_quotes(d),**kw)


def bench(d,*dates):
    for dt in dates:
        bar(d,dt,'VOO')
        bar(d,dt,'QQQM')


def broker(d,ps=(),ops=(),cash=0,aid=1):
    d.x('insert or replace into snap_accounts(snap_id,account_id) values(?,?)',(str(aid),aid))
    d.x("insert into snap_snapshots(account_id,at,positions,options,balances) values(?,?,?,?,?)",(aid,datetime.now().isoformat(),json.dumps(ps),json.dumps(ops),json.dumps([dict(cash=cash)])))
    d.x("insert into balances(account_id,d,kind,value,note) values(?,?,'cash',?,'SnapTrade sync')",(aid,today,cash))


def move(d,dt,a=1,b=2):
    d.x("insert into moves(d,title,kind,data) values(?, 'transfer', 'transfer',?)",(dt,json.dumps({'from':a,'to':b})))


def gather(d, year=2026):
    return tax.gather(d, model(d, today='2026-12-26'), year, {}, '2026-12-26')


@test
def account_delete():
    d = fresh()
    s.post_action('/api/balance', dict(account_id=1, value=50000))
    remove = lambda i: s.post_action('/api/account/delete', dict(id=i))
    ok(rejects(lambda: remove(1)) and model(d)['net_worth'] == 50000, 'keep an account with balances')
    d = fresh()
    remove(1)
    i = s.post_action('/api/account', dict(name='new'))['id']
    ok(i > 1 and model(d)['net_worth'] == 0, 'empty accounts can go without recycling their number')


@test
def backup():
    d = fresh()
    for i in range(100):
        d.log('backup test', 'a' * 10000)
    p = Path(s.paths.BACKUPS) / ('finance-' + today + '.db')
    d.c.set_progress_handler(lambda: 1, 500)
    try:
        s.backup(today)
    except sqlite3.Error:
        pass
    finally:
        d.c.set_progress_handler(None, 0)
    ok(not p.exists(), 'interrupted backup has no published name')
    p.touch()                                  # an old interruption left a zero-byte file
    s.backup(today)
    check = sqlite3.connect(p)
    try:
        ok(check.execute('SELECT COUNT(*) FROM accounts').fetchone()[0] == 1, 'backup retries after interruption')
    finally:
        check.close()


@test
def maintenance():
    d = fresh()
    acct(d)
    d.x('UPDATE accounts SET margin=1')
    d.x("DELETE FROM settings WHERE key='maintenance_by_account'")
    d.set_setting('maintenance', {'XYZ': 40})
    for aid in (1, 2):
        rh(d, day(-3), aid=aid)
    quote(d)
    def opened():
        s.db = db.DB(d.path)
        connections.append(s.db)
        s.bump(True)
        return s.setup_data().get('maintenance_by_account')
    ok(opened() == {'1': {'XYZ': 40}, '2': {'XYZ': 40}}, 'migrate global rates once per margin account')
    s.post_action('/api/maintenance', dict(account_id=2, overrides={'XYZ': 55}))
    ok(opened()['2']['XYZ'] == 55 and [x['requirement'] for x in model(d)['margin']] == [400, 550],
       'same stock has separate rates after restart')
    s.post_action('/api/maintenance', dict(account_id=1, overrides={'XYZ': None}))
    ok(opened()['1'] == {}, 'a cleared rate stays cleared')


@test
def liability():
    d = fresh()
    i = s.post_action('/api/manual', dict(label='Loan', liability=True, cost=123, value=500))['id']
    s.post_action('/api/manual', dict(id=i, label='Loan', value=450))
    row = d.one('SELECT * FROM manual')
    ok(row['cost'] == 123 and row['liability'] and model(d)['net_worth'] == -450, 'editing a loan preserves omitted fields')


@test
def match():
    d = fresh()
    acct(d)
    rows = [dict(account_id=i, symbol='XYZ', diff=5) for i in (1, 2)]
    with patch.object(s, 'snap_state', return_value=dict(suspicious=False, diffs=rows)):
        s.post_action('/api/snaptrade/match', dict(account_id=2, symbol='XYZ'))
        ok(d.tuples('SELECT account_id FROM opening') == [(2,)], 'match one symbol in one account only')
        ok(rejects(lambda: s.post_action('/api/snaptrade/match', dict(symbol='XYZ'))), 'reject an ambiguous match')


@test
def menu_edit():
    fresh()
    s.STATE['menu'] = dict(old=True)
    s.STATE['menu_at'] = time.time()
    s.bump(True)
    ok(s.STATE['menu'] is None, 'portfolio edits drop the cached menu')
    def build(*args, **kw):
        s.bump(True)
        s.STATE['menu'] = {'new': True}
        return {'old': True}
    with patch.object(s.MENU, 'build', build):
        s.menu(force=True)
        ok(s.STATE['menu'] == {'new': True}, 'a slow calculation cannot overwrite a new menu')


class Feed:
    c = {}
    qty = 10
    cash = 100

    def ensure_user(self):
        pass

    def connections(self):
        return []

    def accounts(self):
        return [dict(id='A',institution_name='Robinhood',display_name='Individual',raw_type='Individual',cash_or_margin='cash')]

    def balances(self, k):
        return [dict(currency='USD', cash=self.cash)]

    def positions(self,k):
        return [dict(instrument=dict(symbol='XYZ',kind='equity'),units=self.qty,price=100,cost_basis=100)]

    def activities(self, k, start, end):
        return [a for a in self.rows if start <= a['trade_date'] <= end]


feed = Feed()


def step(d):
    s.db = d
    with patch.object(snaptrade,'Client',return_value=feed),patch.object(snaptrade,'save',return_value=None),patch.object(fx,'fetch_now',return_value={'USD':1}):
        res = snaptrade.sync(d)
        s.bump(True)
        s.after_sync(res)
        return s.model(force=True)


@test
def remapping():
    d = fresh()
    quote(d)
    feed.qty, feed.cash = 10, 100
    feed.rows = [dict(id='buy1', type='BUY', trade_date=day(-8), symbol='XYZ', units=10, price=100, amount=-1000)]
    before = step(d)
    aid = acct(d, name='second')
    s.post_action('/api/snaptrade/map', dict(snap_id='A', account_id=aid))
    after = step(d)
    ok(before['net_worth'] == after['net_worth'] == 1100 and after['share_counts'][0]['qty'] == 10,
       'a remapped account keeps its value on the next sync')
    ok(all(d.tuples('SELECT DISTINCT account_id FROM ' + t) == [(aid,)]
           for t in ('imports', 'raw_rows', 'snap_snapshots', 'balances', 'snap_accounts')), 'move the complete broker history')
    d.x("CREATE TRIGGER stop_it BEFORE UPDATE ON snap_accounts BEGIN SELECT RAISE(ABORT,'stop'); END")
    try:
        s.post_action('/api/snaptrade/map', dict(snap_id='A', account_id=1))
    except sqlite3.Error:
        pass
    ok(d.tuples('SELECT account_id FROM raw_rows') == [(aid,)], 'an interrupted remap rolls back')


@test
def pending_sale():
    d = fresh()
    quote(d)
    d.set_setting('snap_reconciled', [])
    feed.qty, feed.cash = 100, 100
    feed.rows = [dict(id='old', type='DIVIDEND', trade_date=day(-23), symbol='ABC', units=0, price=0, amount=15)]
    step(d)
    feed.qty, feed.cash = 60, 4500
    step(d)
    ok(d.one('SELECT qty FROM opening')['qty'] == 100, 'pending sale leaves opening shares alone')
    feed.rows.append(dict(id='sell1', type='SELL', trade_date=today, symbol='XYZ', units=40, price=110, amount=4400))
    step(d)
    ok(model(d, pending=False)['share_counts'][0]['qty'] == 60, 'a delivered sale reduces shares once')
    feed.rows.append(dict(id='late', type='BUY', trade_date=day(-1), symbol='XYZ', units=30, price=100, amount=-3000))
    step(d)
    step(d)
    ok(d.one('SELECT qty FROM opening')['qty'] == 70, 'a genuine late purchase trims the inferred opening once')


@test
def transfer():
    d = fresh()
    acct(d, name='destination')
    rh(d, day(-6), 'ACH', '', 0, 0, 1000)
    rh(d, day(-5))
    rh(d, day(-3), 'ACATO', 'XYZ', 10, 0, 0)
    for q in (4, 6):
        rh(d, day(-2), 'ACATI', 'XYZ', q, 0, 0, aid=2)
    move(d, day(-3))
    quote(d)
    m = model(d)
    ok(m['net_worth'] == 1000 and m['positions'][0]['qty'] == 10 and m['positions'][0]['cost'] == 1000,
       'two receipts on one day share one transferred lot')


@test
def call_exit():
    d = fresh()
    rh(d, day(-2), 'ACH', '', 0, 0, 1000)
    rh(d, day(-1), 'BTO', 'XYZ', 1, 5, -500, 'XYZ 12/16/2033 Call $100.00')
    quote(d, 'XYZ331216C00100000', 6)
    broker(d, cash=1100)
    m = model(d)
    ok(m['net_worth'] == 1100 and not m['options']['open'] and not m['accounts'][0]['opt_realized'],
       'a closed option and its proceeds are never counted together')
    d.x('UPDATE snap_snapshots SET options=NULL')
    ok(model(d)['options']['open'], 'an absent feed does not close contracts')


def put(d):
    rh(d, day(-3), 'STO', 'XYZ', 1, 2, 200, 'XYZ 01/15/2033 Put $100.00')


@test
def same_names():
    d = fresh()
    acct(d)
    rh(d, day(-5), 'ACH', '', 0, 0, 10000)
    put(d)
    rh(d, day(-5), 'ACH', '', 0, 0, 500, aid=2)
    ok([r['free'] for r in options.put_room(model(d))] == [200, 500],
       'cash securing a put stays with its account')
    d = fresh()
    acct(d)
    d.x('UPDATE accounts SET margin=1')
    for aid, cash in [(1, 1000), (2, 20000)]:
        rh(d, day(-3), 'ACH', '', 0, 0, cash, aid=aid)
    ok([r['free'] for r in options.put_room(model(d))] == [1000, 20000], 'put room is per account')


@test
def covered():
    d = fresh()
    d.x('UPDATE accounts SET margin=1')
    rh(d, day(-5), 'ACH', '', 0, 0, 9800)
    put(d)
    m = model(d)
    mg = m['margin'][0]
    ok(mg['excess'] == 0 and mg['drop_to_call'] is None, 'fully secured put cannot create a margin call')


@test
def csv_gap():
    d = fresh()
    for dt in (day(-12), day(-4)):
        d.x("INSERT INTO imports(account_id,broker,first_date,last_date) VALUES(1,'robinhood',?,?)", (dt, dt))
    rh(d, day(-12), 'ACH', '', 0, 0, 2000)
    act(d, day(-7))
    rh(d, day(-4), 'INT', '', 0, 0, 2)
    ok(run(d).held('XYZ') == 10 and s.activity({'symbol': 'XYZ'})['total'] == 1,
       'disjoint CSVs preserve a broker fill between them in both the balance and activity')


@test
def identical():
    d = fresh()
    d.x("INSERT INTO imports(id,account_id,broker,first_date,last_date) VALUES(1,1,'robinhood',?,?)", (day(-3), day(-3)))
    rh(d, day(-3), 'ACH', '', 0, 0, 2000)
    act(d, day(-3))
    act(d, day(-3))
    ok(run(d).held('XYZ') == 20, 'two broker fills remain distinct on a CSV boundary')
    rh(d, day(-3))
    ok(run(d).held('XYZ') == 20 and s.activity({'symbol': 'XYZ'})['total'] == 2,
       'one CSV fill replaces only one broker fill')


@test
def undo():
    d = fresh()
    for q in (10, 20):
        imp = imports.import_file(d, 1, 'test.csv', f'Symbol,Quantity,Cost\nXYZ,{q},1000\n'.encode())
    ok(run(d).held('XYZ') == 20, 'latest active snapshot wins')
    imports.undo_import(d, imp['import_id'])
    ok(run(d).held('XYZ') == 10, 'undo restores the prior same-day snapshot')


@test
def split_snapshot():
    d = fresh()
    snapshot(d, day(-4), 10, 1000)
    d.x("INSERT INTO splits VALUES('XYZ',?,2)", (day(-3),))
    snapshot(d, day(-2), 20, 1000)
    quote(d, px=50)
    ok(model(d)['net_worth'] == 1000, 'split between position snapshots counts once')


@test
def split_fill_price():
    # no market price at all: the owner's own fill is the only price, from before the split
    d = fresh()
    rh(d, day(-9), 'ACH', '', 0, 0, 10000)
    rh(d, day(-8), q=100, px=100, amt=-10000)
    d.x("INSERT INTO splits VALUES('XYZ',?,10)", (day(-4),))
    p = an.Prices(d, ['XYZ'])
    p.add_trade_prices([dict(kind='trade', symbol='XYZ', date=day(-8), price=100)])
    ok(p.px('XYZ', day(-6)) == 100 and abs(p.px('XYZ', day(-1)) - 10) < 1e-9 and p.px('XYZ', day(-9)) == 100,
       'a fill from before a split is carried over in the new shares')
    ok(abs(model(d)['net_worth'] - 10000) < 0.01, 'a 10-for-1 split without market prices adds no money')


@test
def split_match():
    d = fresh()
    rh(d, day(-8), 'ACH', '', 0, 0, 2000)
    d.x("INSERT INTO splits VALUES('XYZ',?,2)", (day(-6),))
    reconcile.apply(d, 1, dict(diff=20, symbol='XYZ', avg_cost=50), 'broker')
    ok(run(d).held('XYZ') == 20, 'manual match stores the original share units')


@test
def opening():
    d = fresh()
    bar(d, day(-8))
    d.x("INSERT INTO opening(account_id,symbol,qty,cost,as_of) VALUES(1,'XYZ',10,1000,?)", (day(-8),))
    m = model(d)
    ok(m['net_worth'] == 1000 and m['history']['value'][-1] == 1000 and 'XYZ' in m['symbols_needed'],
       'opening shares alone have a history and use stored prices')


@test
def deposit():
    d = fresh()
    dates = ['2026-12-17', '2026-12-18', '2026-12-21', '2026-12-22']
    bench(d, *dates)
    for dt in dates:
        bar(d, dt)
    d.x("INSERT INTO opening(account_id,symbol,qty,cost,as_of) VALUES(1,'XYZ',10,1000,?)", (dates[0],))
    rh(d, dates[2], 'ACH', '', 0, 0, 500)
    rh(d, dates[3], 'Buy', 'XYZ', 5, 100, -500)
    m = model(d, today=dates[-1])
    ok(m['history']['value'] == [1000, 1000, 1500, 1500] and abs(m['performance']['twr']) < 1e-8,
       'no future deposits in opening cash')


@test
def bitcoin_debt():
    from fin import bitcoin as bt
    d = fresh()
    q = {'BTC-USD': {'regularMarketPrice': 50000}, 'IBIT': {'regularMarketPrice': 30},
         'TEST': {'regularMarketPrice': 10, 'marketCap': 10000000}}
    p = dict(symbol='TEST', name='Treasury', price=10, qty=100, value=1000, type=an.BITCOIN,
             accounts=[dict(account='test', id=1, qty=100, value=1000)], **{'class': 'Stock'})
    filing = dict(as_of='2026-09-30', held=100, shares=1000000, debt=6000000, preferred=0, cash=0)
    with patch.object(bt, 'treasury', return_value={'TEST': {'btc': 100}}), patch.object(bt, 'fund_figure', return_value=.0006):
        out = bt.state(d, None, {'positions': [p]}, q, None, {}, lite=True, filing_of=lambda sym: filing)
    ok(out['rows'] and not any(r['symbol'] == 'TEST' for r in out['wrappers']), 'no price per Bitcoin at zero net coins')


@test
def currencies():
    d = fresh()
    snapshot(d, day(-1), 10, 1000, 'XYZ.TO')
    bar(d, day(-1), 'XYZ.TO', 98)
    def feed(syms):
        return {'XYZ.TO': dict(currency='CAD', regularMarketPrice=140)} if 'XYZ.TO' in syms else {}
    with patch.object(sync.YH, 'quotes', side_effect=feed):
        sync.quotes(d, ['XYZ.TO'])
    ok(model(d)['net_worth'] == 980, 'a Canadian quote without a rate cannot replace the dollar close')
    quote(d, 'XYZ.TO', 140, currency='CAD')
    ok(model(d)['net_worth'] == 980, 'old local quotes are skipped on reopening')


@test
def foreign_chart():
    d = fresh()
    snapshot(d, day(-2), 10, 1000, 'XYZ.L')
    quote(d, 'XYZ.L', 1.25, native_currency='GBp')
    bar(d, day(-1), 'GBPUSD=X', 1.25)
    t = int(time.time())
    bars = {'VOO': dict(pts=[(t, 100)]), 'XYZ.L': dict(pts=[(t, 100)], currency='GBp')}
    m = model(d)
    ok(intraday.series(m, bars, '1d', d)['value'] == [12.5], '100 London pence a share is $12.50 for ten')
    d.x('DELETE FROM prices')
    ok(intraday.series(m, bars, '1d', d)['value'] == [12.5], 'missing chart rate carries the dollar price')


@test
def old_quote():
    d = fresh()
    snapshot(d, day(-2), 10, 1000)
    quote(d, px=100, regularMarketTime=1)
    bar(d, day(-1), px=120)
    with patch.object(sync.YH, 'quotes', return_value={'VOO': dict(regularMarketPrice=100)}):
        sync.quotes(d, ['XYZ', 'VOO'])
    m = model(d)
    p = m['positions'][0]
    ok(m['net_worth'] == 1200 and p['stale'] and p['quote_at'] == 1 and p['price_date'] == day(-1),
       'newer dollar close takes precedence over an omitted quote')


@test
def dividends():
    d = fresh()
    held = [dict(symbol='D' + str(i), qty=2, price=100) for i in range(65)]
    for p in held:
        d.x('INSERT INTO divs VALUES(?,?,1,?,"nasdaq")', (p['symbol'], '2026-11-12', '2026-11-20'))
    paid = [dict(date='2026-11-15', symbol='D0', sub='dividend', amount=1)] * 310
    a = dict(id=1, name='test', income_rows=paid + [dict(paid[0], date='2026-01-01', amount=25),
             dict(paid[0], date='2026-11-18', amount=90)], opt_realized=[], expense_rows=[])
    inc = an._income(d, [a], held, '2026-11-16')
    ok(len(inc['received_rows']) == 300 and inc['received_ytd'] == 335 and inc['received_30d'] == 310,
       'dividend totals precede the list cut and exclude future payments')
    ok(len(inc['upcoming']) == 60 and inc['next30'] == 130 and inc['next30_count'] == 65 and
       inc['upcoming'][0]['pay'] == '2026-11-20', 'all 65 payments count even after the ex-date')


@test
def day_trades():
    d = fresh()
    rh(d, day(-2), 'ACH', '', 0, 0, 1000)
    rh(d, day(-1))
    bar(d, day(-1))
    quote(d, px=120, regularMarketPreviousClose=100)
    rh(d, today, 'Sell', 'XYZ', 4, 110, 440)
    ok(model(d)['day_change'] == 160, 'four shares earned $10 and the other six earned $20')
    rh(d, today, 'Sell', 'XYZ', 6, 110, 660)
    ok(model(d)['day_change'] == 100, 'a completely sold position keeps the gain up to the fill')
    d.x('DELETE FROM quotes')
    ok(model(d)['day_change'] == 100, 'a closed position uses the last close without a live quote')
    d = fresh()
    rh(d, today, 'Buy', 'XYZ', 10, 105, -1050)
    quote(d, px=110, regularMarketPreviousClose=100)
    ok(model(d)['day_change'] == 50, 'new shares earn only the change since the purchase')


@test
def loss_carry():
    f = tax.federal(2026, 'single', 0, -10000, 0, 0)
    ok(f['carry_st'] == 10000 and f['loss_deduction'] == 3000, 'no taxable income leaves the full loss to carry')
    f = tax.federal(2026, 'single', 17600, -1000, -4000, 0)
    ok(f['carry_st'] == 0 and f['carry_lt'] == 3500, 'an absorbed $1500 uses the short loss first')


@test
def transfer_estimate():
    d = fresh()
    bar(d, '2026-01-05', px=70)
    rh(d, '2026-01-05', 'ACATI', 'XYZ', 10, '', 0)
    rh(d, '2026-01-06', 'Sell', 'XYZ', 10, 100, 1000)
    g = gather(d)
    ok(g['st'] == 0 and g['unknown'][0]['proceeds'] == 1000, 'a transfer price estimate is no tax basis')


@test
def missing_option():
    d = fresh()
    rh(d, '2026-03-02', 'STC', 'XYZ', 1, 25, 2500, 'XYZ 12/18/2026 Call $100.00')
    g = gather(d)
    ok(g['st'] == 0 and g['unknown'][0]['proceeds'] == 2500, 'a missing option opening leaves its gain unknown')


@test
def option_lots():
    d = fresh()
    desc = 'XYZ 12/18/2026 Call $100.00'
    rh(d, '2025-02-05', 'BTO', 'XYZ', 1, 1, -100, desc)
    rh(d, '2026-04-01', 'BTO', 'XYZ', 1, 5, -500, desc)
    rh(d, '2026-06-03', 'STC', 'XYZ', 1, 6, 600, desc)
    o = run(d).open_options()[0]
    ok(o['cost'] == 500 and len(o['lots']) == 1 and o['opened'] == '2026-04-01', 'the second option lot stays open')
    rh(d, '2026-07-01', 'STC', 'XYZ', 1, 7, 700, desc)
    g = gather(d)
    ok(g['lt'] == 500 and g['st'] == 200, 'each FIFO option close uses its own cost and holding period')
    d = fresh()
    rh(d, '2025-02-05', 'BTO', 'XYZ', 1, 1, -100, desc)
    rh(d, '2026-04-01', 'BTO', 'XYZ', 2, 5, -1000, desc)
    rh(d, '2026-06-03', 'STC', 'XYZ', 2, 6, 1200, desc)
    g = gather(d)
    ok(g['lt'] == 500 and g['st'] == 100 and run(d).option_cost() == 500, 'one fill spans two lots')
    combined = engine.closes(run(d).opt_realized)
    ok(model(d, today='2026-12-26')['options']['count'] == len(combined) == 1 and combined[0]['pnl'] == 600,
       'one close counts once while taxes use both lots')


@test
def taxable_account():
    d = fresh()
    acct(d, kind='roth')
    rh(d, '2026-01-05')
    quote(d, px=80)
    m = model(d, today='2026-12-26')
    ok(tax._holdings(m, m['today'])['unrealized']['st'] == -200,
       'an empty Roth with the same name cannot hide a taxable loss')


@test
def capital_return():
    d = fresh()
    rh(d, '2026-03-02')
    rh(d, '2026-04-10', 'ROC', 'XYZ', '', '', 200)
    rh(d, '2026-05-12', 'Sell', 'XYZ', 10, 100, 1000)
    g = gather(d)
    ok(g['roc'] == 200 and g['st'] == 200 and run(d).cash == 200,
       'a $200 capital return reduces cost without double counting cash')
    d = fresh()
    rh(d, '2025-01-01')
    rh(d, '2026-04-10', 'ROC', 'XYZ', '', '', 1200)
    ok(gather(d)['lt'] == 200 and run(d).holdings()['XYZ']['cost'] == 0,
       'return above cost is capital gain and never makes basis negative')


@test
def split_evidence():
    d = fresh()
    rh(d, '2026-01-05')
    d.x("INSERT INTO splits VALUES('XYZ','2026-02-02',2)")
    rh(d, '2026-03-10', 'CDIV', 'XYZ', '', '', 20, 'R/D 2026-03-06 P/D 2026-03-10 - 20 shares at 1.00')
    rp = run(d)
    ok(rp.income[0]['shares'] == 20 and not rp.gap_list()['shares'], 'a split creates no missing dividend shares')


@test
def fifo_assignment():
    d = fresh()
    desc = 'XYZ 12/18/2026 Put $100.00'
    rh(d, '2026-01-05', 'STO', 'XYZ', 1, 1, 100, desc)
    rh(d, '2026-01-06', 'STO', 'XYZ', 2, 4, 800, desc)
    rh(d, '2026-02-01', 'Buy', 'XYZ', 100, 100, -10000, 'Option Assigned')
    rp = run(d)
    ok(rp.holdings()['XYZ']['cost'] == 9900 and rp.option_cost() == -800 and gather(d)['st'] == 0,
       'assignment moves only the first lot premium to stock basis')


def replacement():
    d = fresh()
    rh(d, '2025-08-01')
    rh(d, '2025-12-15', 'Sell', 'XYZ', 10, 50, 500)
    rh(d, '2025-12-16', 'Buy', 'XYZ', 10, 50, -500)
    return d


@test
def wash_year():
    d = replacement()
    ok(gather(d, 2025)['st'] == 0, 'the replacement defers a December loss')
    rh(d, '2026-03-16', 'Sell', 'XYZ', 10, 60, 600)
    ok(gather(d, 2025)['st'] == 0 and gather(d)['st'] == -400,
       'a later sale uses the replacement basis without reopening last year')


@test
def wash_partial():
    d = replacement()
    rh(d, '2026-03-16', 'Sell', 'XYZ', 4, 60, 240)
    rh(d, '2026-05-01', 'Buy', 'XYZ', 10, 60, -600)
    quote(d, px=60)
    m = model(d, today='2026-12-26')
    g = tax.build(d, m)
    ok(g['income']['st'] == -160 and g['unrealized']['lt'] == -240 and g['income']['waiting']['XYZ']['st'] == 300,
       'only unsold replacements carry loss and the original holding period')


@test
def wash_chain():
    d = replacement()
    rh(d, '2026-03-16', 'Sell', 'XYZ', 10, 60, 600)
    rh(d, '2026-03-19', 'Buy', 'XYZ', 10, 60, -600)
    rh(d, '2026-10-01', 'Sell', 'XYZ', 10, 110, 1100)
    ok(gather(d)['st'] == 0 and gather(d)['lt'] == 100, 'a second wash carries cost and term through the chain')


@test
def wash_ira():
    d = fresh()
    acct(d, kind='roth')
    rh(d, '2025-06-01')
    rh(d, '2025-12-30', 'Sell', 'XYZ', 10, 50, 500)
    rh(d, '2026-01-02', 'Buy', 'XYZ', 5, 50, -250, aid=2)
    rh(d, '2026-01-02', 'Buy', 'XYZ', 5, 50, -250)
    rh(d, '2026-06-02', 'Sell', 'XYZ', 5, 60, 300)
    first = gather(d, 2025)
    ok(first['st'] == 0 and first['washes'][0]['lost'] == 250 and gather(d)['st'] == -200,
       'only taxable replacements release their share of a disallowed loss')


@test
def account_alerts():
    d = fresh()
    acct(d)
    d.x('UPDATE accounts SET margin=1')
    for i in (1, 2):
        rh(d, day(-3), aid=i)
    quote(d)
    m = model(d)
    d.set_setting('alerts', {k: False for k, v in s.ALERT_DEFAULTS.items() if isinstance(v, bool) and k != 'margin'})
    with patch.object(s, 'quotes_now', return_value={'VOO': {'marketState': 'REGULAR'}}), patch.object(s.push, 'once') as send:
        s.alerts(m, 'regular', datetime(2026, 12, 23, 12))
    actual = {(c.args[1], c.args[2].get('account_id'), c.args[2]['tag'])
              for c in send.call_args_list if c.args[1].startswith('margin:')}
    ok(actual == {(f'margin:2026-12-23:{i}:below', i, f'margin:{i}') for i in (1, 2)},
       'each margin account has its own notification key, id and tag')


@test
def bitcoin_warnings():
    from fin import bitcoin as bt
    put = dict(status='open', qty=-1, right='P', strike=40, underlying='IBIT')
    m = dict(accounts=[dict(id=1, name='A', cash=4000, options=[put]), dict(id=2, name='A', cash=-100, options=[])],
             positions=[dict(symbol='IBIT', accounts=[dict(id=i, qty=10, value=1000) for i in (1, 2)])],
             margin=[dict(account='A', account_id=1, rows=[], excess=-10, debt=0),
                     dict(account='A', account_id=2, rows=[], excess=300, debt=100)])
    r = bt._margin_fall(m, [('IBIT', 'fund')], {}, {'1': {'IBIT': 25}, '2': {'IBIT': 50}}, 50000, {'IBIT'})
    ok(r['options'][0]['account_id'] == r['odd'][0]['account_id'] == 1 and r['call']['account_id'] == 2
       and abs(r['call']['drop'] - .6) < 1e-8, 'Bitcoin warnings and rates belong to the right account')


@test
def edited_matching():
    d = fresh()
    quote(d)
    d.set_setting('snap_reconciled', [])
    feed.qty, feed.cash = 100, 100
    feed.rows = [dict(id='old', type='DIVIDEND', trade_date=day(-23), symbol='ABC', units=0, price=0, amount=15)]
    step(d)
    d.x("UPDATE opening SET cost=1200 WHERE account_id=1")
    row = d.one("SELECT * FROM opening WHERE account_id=1")
    s.after_sync(dict(refilled=[1], completed=['A']))
    ok(row and d.one('SELECT * FROM opening WHERE id=?', (row['id'],)) == row,
       'a full rematch preserves an opening with a manually corrected cost')


@test
def missing_positions():
    from types import SimpleNamespace
    for missing in (None, {}, {'results': None}):
        try:
            snaptrade.Client.positions(SimpleNamespace(request=lambda *args: missing), 'A')
        except snaptrade.SnapError:
            continue
        raise AssertionError('Incomplete broker feed accepted')
    ok(snaptrade.Client.positions(SimpleNamespace(request=lambda *args: {'results': []}), 'A') == [],
       'a missing broker response differs from a confirmed empty list')


@test
def ex_date():
    d = fresh()
    for sym in ('SOLD', 'NEW', 'KEPT'):
        d.x('INSERT INTO divs VALUES(?,?,1,?,"nasdaq")', (sym, '2026-11-12', '2026-11-20'))
    rh(d, '2026-11-10', sym='SOLD')
    rh(d, '2026-11-12', 'Sell', 'SOLD', 10, 100, 1000)
    rh(d, '2026-11-12', sym='NEW')
    rh(d, '2026-11-10', sym='KEPT')
    rh(d, '2026-11-13', 'Sell', 'KEPT', 6, 100, 600)
    inc = model(d, today='2026-11-16')['income']
    ok(inc['next30'] == 20 and {x['symbol'] for x in inc['upcoming']} == {'SOLD', 'KEPT'},
       'the ex-date fixes the payment even after a full sale, a partial sale or a new purchase')


@test
def harvest_accounts():
    d = fresh()
    acct(d)
    for aid in (1, 2):
        rh(d, '2026-02-10', aid=aid)
    quote(d, px=80)
    m = model(d, today='2026-12-26')
    rows = tax._holdings(m, m['today'])['losers']
    ok(len(rows) == 2 and all(r['gain'] == -200 for r in rows.values()),
       'two taxable accounts with the same name have separate loss lots')


@test
def duplicate_positions():
    d = fresh()
    imports.import_file(d, 1, 'lots.csv', b'Symbol,Quantity,Cost\nXYZ,20,1200\nXYZ,30,1300\n')
    h = run(d).holdings()['XYZ']
    ok(h['qty'] == 50 and h['cost'] == 2500, 'two lines of one symbol retain both quantities and costs')


@test
def daily_dividends():
    d = fresh()
    for n in range(10):
        dt = (date(2026, 11, 2) + timedelta(days=n + 2 * (n // 5))).isoformat()
        d.x('INSERT INTO divs VALUES("XYZ",?,1,?,"nasdaq")', (dt, dt))
    d.x('INSERT INTO divs VALUES("XYZ","2026-11-02",1,NULL,"yahoo")')
    inc = an._income(d, [], [dict(symbol='XYZ', qty=100, price=50)], '2026-11-16')
    ok(inc['by_symbol']['XYZ']['ttm'] == 1000 and inc['annual'] == 25200,
       'ten weekday payments survive deduplication against the second source')


@test
def account_kinds():
    d = fresh()
    for label, kind in [('Roth 401(k)', '401k'), ('Health Savings Account', 'hsa'), ('HSA', 'hsa'),
                        ('401K', '401k'), ('Traditional IRA', 'traditional')]:
        assert snaptrade._kind(dict(raw_type=label)) == kind
        aid = s.post_action('/api/account', dict(name=label, kind=kind))['id']
        s.post_action('/api/account', dict(id=aid, name='updated'))
        rh(d, '2026-05-04', 'INT', '', 0, 0, 150, aid=aid)
    rh(d, '2026-05-04', 'INT', '', 0, 0, 500)
    d.x("UPDATE accounts SET margin=1 WHERE id=1")
    m = model(d, today='2026-12-26')
    ok(gather(d)['interest'] == m['leverage']['taxable_equity'] == 500,
       'retirement and health savings accounts stay out of taxable income and equity')


@test
def stress():
    rows = [dict(value=10000, pct=.25, why='base')]
    opts = [dict(status='open', qty=-1, strike=100, underlying_price=100, right='P')]
    call, cases = an._falls(rows, opts, 3500, 16000)
    ok(abs(call - 3500 / 7500) < 1e-8 and abs(cases[1]['equity'] - 12000) < .001,
       'a put loss comes out of the equity, and the strike set aside already covers it')
    ok(all(abs(r['excess'] - (r['equity'] - r['requirement'])) < .001 for r in cases), 'buffer is equity less requirement in every fall')
    bought = [dict(status='open', qty=1, strike=90, underlying_price=100, right='C', value=1500)]
    a, b = an._falls(rows, [], 1500, 4000), an._falls(rows, bought, 1500, 5500)
    ok(abs(a[0] - .2) < 1e-8 and abs(b[0] - .2) < 1e-8 and all(abs(x['requirement'] - y['requirement']) < .001 for x, y in zip(a[1], b[1])),
       'an option you bought neither adds to the buffer nor takes from it')


@test
def empty_advice():
    d = fresh()
    d.set_setting('nfa_advising', True)
    with patch.object(s, 'stocks_state', return_value={'rows': []}):
        for hidden in (0, 1):
            d.x('UPDATE accounts SET hidden=?', (hidden,))
            s.bump(True)
            out = s.advice_state()
            assert out['on'] and not out['accounts'] and not out['scorecard']
    ok(True, 'Advising opens with empty or hidden accounts')


@test
def currency_records():
    from fin import region
    d = fresh()
    cad = {'code': 'cad'}
    bar(d, day(-1), 'CADUSD=X', .75)
    broker(d)
    d.x('UPDATE snap_accounts SET meta=?', (json.dumps({'net_value': {'currency': cad, 'amount': '1000'}}),))
    bal = [dict(cash={'currency': cad, 'amount': '300'}, buying_power='200', currency=cad)]
    d.x('UPDATE snap_snapshots SET balances=?', (json.dumps(bal),))
    bb = model(d)['accounts'][0]['broker_balance']
    ok(region.detect(d)[0] == 'CA' and bb['cash'] == 225 and bb['buying_power'] == 150,
       'currency records and numeric strings work in broker balances and country detection')
    with patch.object(sync.YH, 'quotes', side_effect=[{'X.TO': dict(currency=cad, regularMarketPrice=100)}, {}]):
        q = sync.quotes(d, ['X.TO'])
    ok(q['X.TO']['regularMarketPrice'] == 75 and fx.unit({'code': 'GBp'}) == ('GBP', .01),
       'structured quote currencies preserve minor units and use the dollar rate')


@test
def market_days():
    from fin import briefing, week
    from datetime import timezone
    assert market.session_at(datetime(2026, 12, 25, 12)) == 'closed'
    assert market.session_at(datetime(2025, 7, 3, 13)) == 'post'
    assert not market.trading_day(datetime(2025, 1, 9, 10))
    assert market.trading_day(date(2027, 12, 31))
    assert week.weeks(['2026-12-18', '2026-12-24'], '2026-12-25')[1] == date(2026, 12, 21)
    stamp = lambda *args: datetime(*args, tzinfo=timezone.utc).timestamp()
    assert briefing._eastern_day(stamp(2026, 12, 24, 18)) == '2026-12-28'
    assert briefing._eastern_day(stamp(2026, 7, 2, 20)) == '2026-07-06'
    assert market.eastern(stamp(2026, 7, 2, 4, 30)).hour == 0
    assert market.eastern(stamp(2026, 1, 2, 4, 30)).day == 1
    d = fresh()
    with patch.object(market, 'eastern_now', return_value=datetime(2026, 7, 2, 23)):
        assert s.model()['today'] == '2026-07-02'
    with patch.object(market, 'eastern_now', return_value=datetime(2026, 7, 3, 0)):
        assert s.model()['today'] == '2026-07-03'
    ok(True, 'holidays, shortened weeks, summer hours and Eastern midnight')


@test
def import_errors():
    d = fresh()
    assert imports.num('1e6') == 1000000 and imports.num('100S') == 100
    assert imports.money('($1,200.10)') == -1200.10 and imports.money('1.25E-3') == .00125
    for bad in ('5junk3', '1e999', 'NaN', '1,23', '1.2.3', '2-3'):
        assert rejects(lambda: imports.money(bad)) and rejects(lambda: imports.num(bad))
    assert rejects(lambda: s.post_action('/api/balance', dict(account_id=1, value='Infinity')))
    folder = Path(s.paths.DATA) / 'uploads'
    old = set(folder.glob('*'))
    samples = [b'Symbol,Quantity,Cost\nXYZ,12,400\n',
               b'Date (UTC),Label,Value,Balance,Fee,Txid\n2025-05-05 12:00:00,x,42,42,0,id1\n',
               (','.join(robinhood.FIELDS) + '\n05/05/2025,,,ABC,Test,Buy,3,1,-3\n').encode()]
    for sample, bad in zip(samples, [b'B,5junk3,300\n', b'2025-05-07 12:00:00,x,5junk3,42,0,id2\n',
                                     b'05/06/2025,,,ABC,Test,Buy,3,1,5junk3\n']):
        assert rejects(lambda: imports.import_file(d, 1, 'bad.csv', sample + bad))
        with patch.object(d, 'log', side_effect=ValueError('write failed')):
            assert rejects(lambda: imports.import_file(d, 1, 'test.csv', sample))
        assert not d.q('SELECT * FROM imports') and not d.q('SELECT * FROM raw_rows')
        assert set(folder.glob('*')) == old
    imports.import_file(d, 1, 'valid.csv', samples[0])
    path = Path(d.one('SELECT stored FROM imports')['stored'])
    with patch.object(d, 'log', side_effect=ValueError('write failed')):
        assert rejects(lambda: imports.import_file(d, 1, 'again.csv', samples[0]))
    ok(len(d.q('SELECT * FROM imports')) == 1 and path.read_bytes() == samples[0],
       'invalid amounts and late failures roll back each file and keep any earlier copy')


@test
def independent_jobs():
    from contextlib import ExitStack
    from threading import Event
    d = fresh()
    broker(d)
    entered, release = Event(), Event()

    def slow(*args, **kw):
        entered.set()
        release.wait(5)
        raise ValueError('feed unavailable')

    active = {}
    with ExitStack() as stack:
        def stub(obj, key, **opts):
            return stack.enter_context(patch.object(obj, key, **opts))
        stack.enter_context(patch.dict(s.STATE, errors=[], backup_day=None, snap_at=0))
        stub(s, 'log')
        stub(s, 'needed_symbols', return_value=({'accounts': [], 'positions': []}, [], []))
        for key in ('alerts', 'build_intraday', 'build_doom', 'wealth_rank', 'start_stock_refresh', 'after_sync'):
            stub(s, key)
        for key in ('refresh', 'refresh_old', 'refresh_hilo'):
            stub(s.doom, key)
        stub(s.macro, 'fomc_dates', return_value=[])
        stub(s.m2, 'refresh')
        stub(s.valuation, 'refresh')
        update = stub(s.update, 'check')
        backup = stub(s, 'backup')
        stub(snaptrade, 'public_state', return_value={'registered': True})
        read = stub(snaptrade, 'sync', return_value={'new_rows': 0, 'accounts': 1})
        history = stub(sync, 'history', side_effect=slow)
        stub(sync, 'quotes', side_effect=ValueError('no quotes'))
        jobs = [stub(sync, name, return_value=0) for name in ('profiles', 'dividends', 'ath')]
        try:
            s._background(active)
            assert entered.wait(2)
            for k, thread in active.items():
                if k != 'history':
                    thread.join(2)
            assert all(job.called for job in jobs + [update, backup, read])
            assert 'quotes' in ' '.join(s.STATE['errors'])
            s._background(active)
            assert history.call_count == 1
        finally:
            release.set()
            for thread in active.values():
                thread.join(5)
    ok(True, 'broker, backup, updates and other feeds continue during stalled history and failed quotes')


@test
def option_counts():
    from fin import bitcoin
    d = fresh()
    desc = 'IBIT 12/18/2026 Call $100.00'
    for dt, code, qty, price in [('2026-03-02', 'STO', 1, 1), ('2026-03-03', 'STO', 1, 4),
                                 ('2026-03-06', 'BTC', 2, 2)]:
        rh(d, dt, code, 'IBIT', qty, price, price * qty * (100 if code == 'STO' else -100), desc)
    m = model(d, today='2026-03-10')
    inc = bitcoin.option_income(m, {'IBIT'}, {'2026-03-06': 50000}, 50000)['total']
    ok(m['options']['count'] == inc['rows'] == 1 and inc['n'] == 2 and inc['pnl'] == 100
       and m['options']['win_rate'] == inc['win_rate'] == 1, 'two contracts in one close have one result')


@test
def dividend_dates():
    from fin import estimate
    d = fresh()
    rh(d, '2026-11-09')
    d.x("INSERT INTO splits VALUES('XYZ','2026-11-10',2)")
    for dt in ('2026-11-10', '2026-11-11'):
        d.x("INSERT INTO divs VALUES('XYZ',?,1,'2026-11-17','nasdaq')", (dt,))
    d.x("INSERT INTO divs VALUES('XYZ','2026-11-10',1,NULL,'yahoo')")
    rh(d, '2026-11-11', 'Sell', 'XYZ', 20, 50, 1000)
    inc = model(d, today='2026-11-12')['income']
    assert len(estimate._confirmed(d, date(2026, 11, 12))['XYZ']) == 2
    ok(inc['next30'] == 40 and inc['calendar'][0]['amount'] == 40 and inc['annual'] == 0,
       'a split and two nearby declarations survive a sale without projecting further payments')


@test
def broker_failure():
    from types import SimpleNamespace
    for fn, args in ((snaptrade.Client.balances, ('A',)), (snaptrade.Client.activities, ('A', today, today))):
        for result in (None, {}, {'data': None}):
            try:
                fn(SimpleNamespace(request=lambda *a: result), *args)
            except snaptrade.SnapError:
                continue
            raise AssertionError('Missing account feed accepted')
    d = fresh()
    quote(d)
    feed.qty, feed.cash, feed.rows = 1, 50, []
    step(d)
    before = d.q('SELECT * FROM balances')
    d.x("CREATE TRIGGER stop_sync BEFORE INSERT ON imports BEGIN SELECT RAISE(ABORT,'stop'); END")
    feed.cash = 2000
    try:
        step(d)
    except sqlite3.Error:
        pass
    ok(d.q('SELECT * FROM balances') == before and len(d.q('SELECT * FROM snap_snapshots')) == 1,
       'a failed account read leaves the last complete snapshot and balance together')


@test
def future_records():
    d = fresh()
    rh(d, '2026-01-05')
    rh(d, '2026-01-08', 'CDIV', 'XYZ', '', '', 30)
    d.x("INSERT INTO balances(account_id,d,kind,value) VALUES(1,'2026-01-09','cash',4000)")
    d.x("INSERT INTO splits VALUES('XYZ','2026-01-12',2)")
    bar(d, '2026-01-05')
    m = model(d, today='2026-01-07')
    ok(m['positions'][0]['qty'] == 10 and m['net_worth'] == 0 and not m['income']['received_rows'],
       'later dividends, balances and splits stay out of the earlier portfolio')
    bar(d, '2026-01-08', 'CADUSD=X', .75)
    px = an.Prices(d, ['CADUSD=X'])
    ok(px.px('CADUSD=X', '2026-01-07') is None, 'a later exchange rate cannot price an earlier day')


@test
def advice_accounts():
    from fin import advice
    d = fresh()
    acct(d)
    acct(d)
    for aid, value in [(1, 12000), (2, 10000), (3, 1000)]:
        rh(d, day(-5), 'ACH', '', 0, 0, value, aid=aid)
    put(d)
    d.x('UPDATE accounts SET margin=1 WHERE id=3')
    rh(d, day(-4), 'Buy', 'XYZ', 20, 100, -2000, aid=3)
    quote(d)
    m = model(d)
    takes = advice.takes(m, {'cash_held': {a['id']: a['held'] for a in options.put_room(m)}})
    idle = next(row for row in takes if row['key'] == 'idle')
    loan = next(row for row in takes if row['key'] == 'leverage')
    ok(idle['facts'][0][1] == 12200 and loan['account_id'] == 3, 'same-name accounts keep their own put cash and loan')


@test
def rematch_failure():
    d = fresh()
    d.set_setting('snap_reconciled', [])
    feed.qty, feed.cash = 100, 100
    feed.rows = [dict(id='old', type='DIVIDEND', trade_date=day(-23), symbol='ABC', units=0, price=0, amount=15)]
    quote(d)
    step(d)
    old = d.q('SELECT * FROM opening')
    seen = d.setting('snap_setup')
    with patch.object(reconcile, 'setup', side_effect=ValueError('unable to rebuild')):
        assert rejects(lambda: s.after_sync(dict(refilled=[1], completed=['A'])))
    ok(old and d.q('SELECT * FROM opening') == old and d.setting('snap_setup') == seen
       and d.setting('snap_reconciled') == ['A'], 'failed rematching preserves the earlier account match')


@test
def setup_without_prices():
    from contextlib import ExitStack
    from unittest.mock import Mock
    d = fresh()
    result = dict(loading=[], errors=[], completed=['A'], accounts=1)
    with ExitStack() as stack:
        stack.enter_context(patch.dict(s.JOB, running=False))
        stack.enter_context(patch.dict(s.STATE, errors=[]))
        stack.enter_context(patch.object(s, 'log'))
        stack.enter_context(patch.object(s.threading, 'Thread', side_effect=lambda target, **kw: Mock(start=target)))
        stack.enter_context(patch.object(snaptrade, 'sync', return_value=result))
        matched = stack.enter_context(patch.object(s, 'after_sync'))
        for name in ('history', 'quotes', 'profiles', 'ath'):
            stack.enter_context(patch.object(sync, name, side_effect=OSError('no prices')))
        paid = stack.enter_context(patch.object(sync, 'dividends', return_value=0))
        s.first_sync()
        ok(matched.called and paid.called and s.JOB['done'] and d.setting('first_run')['done'],
           'first account setup can finish when price feeds are down')


@test
def old_amount():
    d = fresh()
    rh(d, day(-1), q='5junk3')
    ok(not model(d)['positions'] and s.activity({})['rows'][0]['code'] == 'INVALID',
       'an unreadable old amount is flagged without making up shares or blocking the account')


if __name__ == '__main__':
    failed = []
    for fn in tests:
        try:
            fn()
        except Exception:
            failed.append(fn.__name__)
            traceback.print_exc()
            print('FAIL ' + fn.__name__)
    for d in connections:
        d.c.close()
    folder.cleanup()
    print(len(tests), 'groups checked. Failed', failed)
    sys.exit(bool(failed))
