"""Offline regressions for the second money review. Run python3 tools/smoke_again.py."""
import csv
import io
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
work = tempfile.TemporaryDirectory()
home = Path(work.name)
os.environ.update(BASIS_TEST='1', FIN_MODE='server', FIN_DATA=str(home),
                  FIN_BACKUPS=str(home / 'backups'), FIN_LOGS=str(home / 'logs'), FIN_CONFIG=str(home / 'config.json'))
(home / 'config.json').write_text(json.dumps(dict(port=8440, hosts=[], binds=[])))


def offline(*args, **kwargs):
    raise AssertionError('Unexpected network call')


socket.getaddrinfo = socket.create_connection = socket.socket.connect = offline
from fin import analytics as an, bitcoin, db as database, imports, market, reconcile, robinhood
from fin import snaptrade as sn, sync, tax
import server as s

D = '2026-12-24'
A, B, C = '2026-12-21', '2026-12-22', '2026-12-23'


def unix_et(et):
    from datetime import timezone
    from fin.intraday import et_offset
    utc = et.replace(tzinfo=timezone.utc).timestamp()
    return int(utc - et_offset(utc))


def row(day, code, q='', px='', amt=None, s='ABC', desc='', settle=None):
    if amt is None:
        amt = q * px * (-1 if code in ('Buy', 'BTO', 'BTC') else 1) * (100 if code in ('BTO', 'BTC', 'STO', 'STC') else 1)
    return [day, day, settle or day, s, desc or s, code, q, px, amt]


def upload(db, rows, aid=1):
    buf = io.StringIO()
    csv.writer(buf).writerows([robinhood.FIELDS] + rows[::-1])
    return imports.import_file(db, aid, 'activity.csv', buf.getvalue().encode())


def bar(db, sym, days, px):
    prices = px if isinstance(px, (list, tuple)) else [px] * len(days)
    db.many('INSERT OR REPLACE INTO prices VALUES(?,?,?,?)', [(sym, d, p, p) for d, p in zip(days, prices)])


def quote(px, prev=None, **kw):
    return dict(regularMarketPrice=px, regularMarketPreviousClose=prev, **kw)


def build(db, day=D, px=None, prev=None, quotes=None, **kw):
    qs = dict(quotes or {})
    if px is not None:
        qs['ABC'] = quote(px, prev)
    return an.build(db, qs, today=day, **kw)


def opening(db, day, qty, cost, sym='ABC', aid=1):
    db.x('INSERT INTO opening(account_id,symbol,qty,cost,as_of) VALUES(?,?,?,?,?)', (aid, sym, qty, cost, day))


def act(day, key='buy', q=10, px=100, side='BUY', sym='ABC', **kw):
    return dict(id=key, trade_date=day, type=side, symbol=sym, units=q, price=px,
                amount=q * px * (-1 if side == 'BUY' else 1), **kw)


def move(db, day, src, dest):
    db.x("INSERT INTO moves(d,kind,title,data) VALUES(?,'transfer','Move',?)", (day, json.dumps({'from': src, 'to': dest})))


def put(q=-1, sym='ABC'):
    return dict(instrument=dict(kind='option', underlying=sym, option_type='PUT', strike_price=100,
                                expiration_date='2027-03-19', multiplier=100), units=q, price=10, cost_basis=10)


class Feed:
    def __init__(self):
        self.c = {}
        self.acct = dict(id='1', institution_name='Robinhood', display_name='A1', name='A1',
                         net_value=dict(amount=10000, currency='USD'), connection_id='first')
        self.bal = [dict(currency='USD', cash=11000)]
        self.pos = [put()]
        self.acts = [dict(id='deposit', trade_date=A, type='DEPOSIT', amount=10000)]

    def ensure_user(self):
        pass

    def connections(self):
        return []

    def delete_connection(self, key):
        pass

    def accounts(self):
        return [self.acct]

    def balances(self, key):
        return self.bal

    def positions(self, key):
        return self.pos

    def activities(self, key, start, end):
        return [a for a in self.acts if start <= a['trade_date'] <= end]

    def sync(self, db):
        with patch.object(sn, 'Client', return_value=self), patch.object(sn, 'save'), \
                patch.object(market, 'today', return_value=date.fromisoformat(D)):
            return sn.sync(db)


class Money(unittest.TestCase):
    def fresh(self, n=1, margin=0):
        imports._NORM.clear()
        db = database.DB(str(home / f'{time.time_ns()}.db'))
        self.addCleanup(db.c.close)
        old, s.db = s.db, db
        self.addCleanup(setattr, s, 'db', old)
        s.bump(True)
        for i in range(1, n + 1):
            db.x("INSERT INTO accounts(id,name,broker,margin) VALUES(?,?,'robinhood',?)", (i, f'A{i}', margin))
        return db

    def test_a_account_rates(self):
        db = self.fresh(2, 1)
        db.set_setting('margin_rates', {'robinhood': {'tiers': [[0, .08]]}})
        s.post_action('/api/margin-rate', dict(account_id=1, rate=5))
        self.assertEqual([a['rate'] for a in build(db)['margin']], [.05, .08])
        s.post_action('/api/margin-rate', dict(account_id=1, rate=''))
        self.assertEqual([a['rate'] for a in build(db)['margin']], [None, .08])
        self.assertIn('account:1', db.setting('margin_rates'))

    def test_b_unpriced(self):
        db = self.fresh()
        opening(db, A, 10, 100)
        db.x("INSERT INTO manual(label,symbol,qty) VALUES('Other','DEF',5)")
        m = build(db)
        p = m['positions'][0]
        self.assertEqual((p['gain'], p['gain_pct'], p['day_change'], m['net_worth']), (None, None, 0, 0))
        self.assertEqual(m['unpriced'], ['ABC', 'DEF'])

    def test_c_stale_options(self):
        db = self.fresh()
        upload(db, [row(A, 'BTO', 1, 5, desc='ABC 01/15/2027 Call $100.00')])
        q = {'ABC270115C00100000': quote(6, 5, regularMarketChange=1, stale=True)}
        m = build(db, quotes=q)
        self.assertEqual(m['day_change'], 0)
        self.assertTrue(m['options']['open'][0]['stale'])
        self.assertTrue(build(db)['options']['open'][0]['stale'])
        q['ABC270115C00100000']['stale'] = False
        self.assertEqual(build(db, quotes=q)['day_change'], 100)

    def test_d_strictest_maintenance(self):
        db = self.fresh(2, 1)
        for i in (1, 2):
            opening(db, A, 10, 100, aid=i)
        s.stock.init(db)
        db.x('UPDATE accounts SET maint_scale=2 WHERE id=2')
        with patch.object(s, 'quotes_now', return_value={'ABC': quote(10), 'DEF': quote(50)}), patch.dict(s.STATE, doom={'ok': True}), \
                patch.object(s.stock, 'analyze', side_effect=lambda db, sym, ctx: ctx['margin_rate']):
            def rate():
                return s.stock_one('ABC', s.stock_ctx(build(db, D, 10)))
            r = rate()
            self.assertEqual((r['rate'], r['yours']), (.5, False))
            self.assertEqual([x['account_id'] for x in r['rows']], [1, 2])
            db.set_setting('maintenance_by_account', {'1': {'ABC': 75}})
            self.assertEqual((rate()['rate'], rate()['yours']), (.75, True))
            db.set_setting('maintenance_by_account', {'2': {'DEF': 80}})
            other = s.stock_one('DEF', s.stock_ctx(build(db, D, 10, quotes={'DEF': quote(50)})))
            self.assertEqual((other['rate'], other['yours']), (.8, True))
            db.x('UPDATE accounts SET margin=0')
            self.assertIsNone(rate())

    def test_i_manual_debt(self):
        db = self.fresh()
        db.x("INSERT INTO manual(label,symbol,qty,liability) VALUES('Debt','ABC',10,1)")
        m = build(db, quotes={'ABC': quote(110, 100, regularMarketChangePercent=10)})
        self.assertEqual((m['net_worth'], m['day_change']), (-1100, -100))

    def test_k_bitcoin_gap(self):
        db = self.fresh()
        bar(db, 'BTC-USD', [A, C], [100, 120])
        m = dict(history=dict(dates=[A, B, C]), today=C, nfa_advising=True, accounts=[])
        with patch.object(s, 'model', return_value=m), patch.object(s, 'stocks_state', return_value={'rows': []}), \
                patch.object(s.advice, 'build', side_effect=lambda m, btc, ctx: {'btc': btc}):
            self.assertEqual(s.advice_state(force=True)['btc'], [100, None, 120])

    def test_l_free_loan(self):
        db = self.fresh(margin=1)
        db.set_setting('margin_rates', {'robinhood': {'tiers': [[0, .08]], 'free': 1000}})
        upload(db, [row(A, 'MINT', amt=-50, s='')])
        n = build(db)['income']['next12']
        self.assertEqual((n['interest_ttm'], n['interest']), (-50, 0))
        db.x("INSERT INTO accounts(id,name,broker,margin) VALUES(2,'Other','broker',1)")
        upload(db, [row(A, 'MINT', amt=-20, s='')], 2)
        n = build(db)['income']['next12']
        self.assertEqual((n['interest_ttm'], n['interest']), (-70, -20))

    def assert_put(self, db):
        m = build(db, D, 90, 90, {'ABC270319P00100000': quote(10, 10)})
        self.assertEqual((m['net_worth'], m['margin'][0]['requirement'], m['margin'][0]['excess']), (10000, 10000, 0))

    def test_01_empty_positions(self):
        db, f = self.fresh(margin=1), Feed()
        self.assertEqual(f.sync(db)['completed'], ['1'])
        f.pos = []
        self.assertTrue(f.sync(db)['errors'])
        self.assert_put(db)
        f.bal[0]['cash'] = 10000
        self.assertEqual(f.sync(db)['completed'], ['1'])
        self.assertFalse(build(db)['options']['open'])
        f.pos = [put()]
        f.sync(db)
        f.pos = []
        del f.acct['net_value']
        self.assertEqual(f.sync(db)['completed'], ['1'])

    def test_02_loading_put(self):
        db, f = self.fresh(margin=1), Feed()
        f.acct['sync_status'] = {'transactions': {'initial_sync_completed': False}}
        self.assertTrue(f.sync(db)['loading'])
        self.assert_put(db)
        f.pos[0].pop('price')
        f.pos[0].pop('cost_basis')
        self.assertTrue(f.sync(db)['loading'])
        self.assert_put(db)

    def test_standard_contract_size(self):
        db, feed = self.fresh(margin=1), Feed()
        instrument = feed.pos[0]['instrument']
        instrument.pop('multiplier')
        self.assertEqual(feed.sync(db)['completed'], ['1'])
        self.assert_put(db)
        instrument['multiplier'] = None
        self.assertEqual(feed.sync(db)['completed'], ['1'])
        self.assert_put(db)
        for size in (0, 10, 'bad'):
            instrument['multiplier'] = size
            self.assertTrue(feed.sync(db)['errors'])
            self.assert_put(db)

    def test_old_balance_replaced(self):
        db, feed = self.fresh(), Feed()
        for note in ('SnapTrade sync', 'SnapTrade sync note', 'manual'):
            db.x("INSERT INTO balances(account_id,d,kind,value,note) VALUES(1,?,'cash',100,?)", (A, note))
        db.x("INSERT INTO snap_accounts(snap_id,account_id) VALUES('1',1)")
        self.assertEqual(feed.sync(db)['completed'], ['1'])
        self.assertEqual(db.tuples('SELECT note, snap_id FROM balances ORDER BY id'),
                         [('SnapTrade sync note', None), ('manual', None), ('SnapTrade sync', '1')])

    def test_03_closed_contract(self):
        db, f = self.fresh(margin=1), Feed()
        f.pos.append(put(0, 'DEF'))
        self.assertEqual(f.sync(db)['completed'], ['1'])
        self.assert_put(db)
        f.pos[1]['units'] = None
        self.assertTrue(f.sync(db)['errors'])
        f.pos[1]['units'] = 1
        f.pos[1]['instrument']['multiplier'] = 'unknown'
        self.assertTrue(f.sync(db)['errors'])
        f.pos[1]['instrument'].update(multiplier=100, expiration_date='2027-13-15')
        self.assertTrue(f.sync(db)['errors'])
        self.assert_put(db)

    def test_05_reload(self):
        db, f = self.fresh(), Feed()
        f.pos = []
        f.bal[0]['cash'] = 10000
        f.sync(db)
        f.acct['sync_status'] = {'transactions': {'initial_sync_completed': False}}
        self.assertTrue(f.sync(db)['loading'])
        db.c.close()
        db = database.DB(db.path)
        self.addCleanup(db.c.close)
        self.assertTrue(sn.still_loading(db, 1))
        f.acts += [act('2026-11-02', px=10), act('2026-11-05', 'sell', side='SELL')]
        f.acct['sync_status']['transactions']['initial_sync_completed'] = True
        f.bal[0]['cash'] = f.acct['net_value']['amount'] = 10900
        self.assertEqual(f.sync(db)['new_rows'], 2)
        self.assertFalse(sn.still_loading(db, 1))
        self.assertEqual(f.sync(db)['new_rows'], 0)
        self.assertEqual(tax.build(db, build(db))['income']['st'], 900)

    def test_09_empty_balances(self):
        db, f = self.fresh(), Feed()
        f.sync(db)
        before = db.q('SELECT * FROM snap_snapshots')
        f.bal = []
        self.assertTrue(f.sync(db)['errors'])
        self.assertEqual(db.q('SELECT * FROM snap_snapshots'), before)
        other = self.fresh()
        f.pos, f.acts = [], []
        for _ in range(2):
            self.assertEqual(f.sync(other)['completed'], ['1'])
            self.assertEqual(build(other)['net_worth'], 10000)

    def test_07_duplicate_undo(self):
        db, f = self.fresh(), Feed()
        f.pos, f.bal = [], []
        f.acts += [act(B), dict(id='int', type='INTEREST', trade_date=C, amount=10)]
        f.sync(db)
        rows = [row(A, 'ACH', amt=10000, s=''), row(B, 'Buy', 10, 100), row(C, 'INT', amt=10, s='')]
        original, duplicate = upload(db, rows), upload(db, rows)
        self.assertEqual(duplicate['added'], 0)
        imports.undo_import(db, original['import_id'])
        m = build(db, D, 100, pending=False)
        self.assertEqual((m['invested'], m['accounts'][0]['cash']), (1000, 9010))

    def test_08_statement_spans(self):
        db, f = self.fresh(), Feed()
        f.bal, f.pos = [], []
        f.acts += [act(B, 'first', 6), act(B, 'second', 4), act(B, 'extra', 2)]
        f.sync(db)
        buy = row(B, 'Buy', 10, 100)
        upload(db, [row(A, 'ACH', amt=10000, s=''), buy])
        upload(db, [buy, row(C, 'INT', amt=10, s='')])
        m = build(db, D, 100, pending=False)
        self.assertEqual((m['invested'], m['accounts'][0]['cash']), (1000, 9010))

    def test_08_boundary_fills(self):
        db, f = self.fresh(), Feed()
        f.pos, f.bal = [], []
        f.acts = [act(B, 'first', 6, 99), act(B, 'second', 4, 101.5), act(B, 'extra', 2), act(B, 'other', 10, sym='DEF')]
        f.sync(db)
        upload(db, [row(B, 'Buy', 10, 100)])
        m = build(db, D, 100, pending=False)
        self.assertEqual({p['symbol']: p['qty'] for p in m['positions']}, {'ABC': 12, 'DEF': 10})
        # A different order of the same size at a different price must survive.
        db = self.fresh()
        f.acts = [act(B, 'one', 6, 90), act(B, 'two', 4, 90)]
        f.sync(db)
        upload(db, [row(B, 'Buy', 10, 100)])
        self.assertEqual(build(db, D, 100, pending=False)['positions'][0]['qty'], 20)

    def test_04_link_ownership(self):
        db, f = self.fresh(2), Feed()
        db.x("UPDATE accounts SET kind='roth' WHERE id=2")
        f.pos = []
        f.acts += [act(B, px=10), act(C, 'sell', side='SELL')]
        f.bal[0]['cash'] = f.acct['net_value']['amount'] = 10900
        f.sync(db)
        with patch.object(sn, 'Client', return_value=f):
            s.post_action('/api/snaptrade/disconnect', dict(authorization_id='first'))
        # Reproduce a link already mapped to the wrong account before stricter automatic selection.
        db.x("INSERT INTO snap_accounts(snap_id,account_id,meta) VALUES('22',1,'{}')")
        f.acct.update(id='22', connection_id='second', type='Roth IRA')
        f.acts = [dict(id='new', type='DEPOSIT', trade_date=D, amount=1000)]
        f.bal[0]['cash'] = f.acct['net_value']['amount'] = 1000
        f.sync(db)
        result = s.post_action('/api/snaptrade/map', dict(snap_id='22', account_id=2))
        self.assertEqual(tax.build(db, build(db))['income']['st'], 900)
        self.assertEqual(db.tuples('SELECT value, account_id FROM balances ORDER BY id'), [(10900, 1), (1000, 2)])
        self.assertEqual(db.tuples('SELECT account_id FROM snap_snapshots ORDER BY id'), [(1,), (2,)])
        self.assertEqual(db.tuples('SELECT account_id FROM imports ORDER BY id'), [(1,), (2,)])
        self.assertIn('activities', result['message'])

    def test_11_edited_opening(self):
        db, f = self.fresh(2), Feed()
        db.x("INSERT INTO snap_accounts(snap_id,account_id,meta) VALUES('1',1,'{}')")
        f.pos = [dict(instrument=dict(kind='equity', symbol=sym), units=10, cost_basis=100) for sym in ('ABC', 'DEF')]
        f.sync(db)
        reconcile.setup(db, lambda: build(db, pending=False), lambda aid: sn.broker_positions(db, aid))
        old = db.one("SELECT * FROM opening WHERE symbol='ABC'")
        s.post_action('/api/opening', dict(old, cost=2400, qty=20))
        result = s.post_action('/api/snaptrade/map', dict(snap_id='1', account_id=2))
        self.assertEqual(db.tuples('SELECT symbol,account_id,qty,cost FROM opening ORDER BY symbol'),
                         [('ABC', 1, 20, 2400), ('DEF', 2, 10, 1000)])
        self.assertIn('ABC', result['message'])

    def test_06_legacy_heal(self):
        db, f = self.fresh(), Feed()
        f.bal[0]['cash'] = 8000
        f.pos = [dict(instrument=dict(kind='equity', symbol=sym), units=10, cost_basis=100) for sym in ('ABC', 'DEF')]
        f.sync(db)
        with patch.object(market, 'today', return_value=date.fromisoformat(D)):
            def replay():
                return build(db, D, 100, quotes={'DEF': quote(100)}, pending=False)

            def positions(aid):
                return sn.broker_positions(db, aid)
            reconcile.setup(db, replay, positions)
            syms = db.setting('snap_setup')['1']['syms']
            for x in syms.values():
                x.pop('saved')
            db.set_setting('snap_setup', {'1': dict(day=D, syms=syms)})
            db.x("UPDATE opening SET cost=1010 WHERE symbol='DEF'")
            for _ in range(2):
                db.c.close()
                db = database.DB(db.path)
                self.addCleanup(db.c.close)
            f.acts += [act(B), act(B, 'second', sym='DEF')]
            f.sync(db)
            reconcile.heal(db, replay, positions, log=lambda *a: None)
            self.assertEqual(db.tuples('SELECT symbol,cost FROM opening'), [('DEF', 1010)])
            self.assertEqual(next(p['qty'] for p in replay()['positions'] if p['symbol'] == 'ABC'), 10)
            plain = self.fresh()
            plain.c.close()
            before = Path(plain.path).read_bytes()
            database.DB(plain.path).c.close()
            self.assertEqual(Path(plain.path).read_bytes(), before)

    def test_10_split_before_live(self):
        db = self.fresh()
        db.x('CREATE TABLE live_points(ts REAL PRIMARY KEY, value REAL, session TEXT, loan REAL)')
        upload(db, [row(A, 'ACH', amt=1000, s=''), row(A, 'Buy', 10, 100)])
        bar(db, 'ABC', [A, B], 100)
        m = build(db, B)
        et = datetime(2026, 12, 23, 11)
        q = {'ABC': quote(50, 50, regularMarketTime=unix_et(et))}
        h = dict(bars=[(d, 50, 50) for d in (A, B, C)], splits=[(C, 2)], divs=[], currency='USD')
        with patch.object(market, 'eastern_now', return_value=et), patch.object(s, 'estimate_now'), \
                patch.object(sync.YH, 'quotes', return_value=q), patch.object(s, 'log'), \
                patch.object(sync.YH, 'history', side_effect=[ValueError('try later'), dict(h, splits=[]), h]) as fetch:
            s._refresh_quotes(m, ['ABC'])
            self.assertEqual(db.q('SELECT * FROM live_points'), [])
            self.assertEqual(fetch.call_count, 1)
            s._refresh_quotes(m, ['ABC'])
            self.assertEqual(db.q('SELECT * FROM live_points'), [])
            self.assertEqual(db.one('SELECT close FROM prices WHERE symbol=? AND d=?', ('ABC', B))['close'], 100)
            s._refresh_quotes(m, ['ABC'])
            self.assertEqual(db.tuples('SELECT value FROM live_points'), [(1000,)])
            self.assertEqual(fetch.call_count, 3)
            q['ABC']['regularMarketPrice'] = 25
            s._refresh_quotes(m, ['ABC'])
            self.assertEqual(fetch.call_count, 3)
            self.assertEqual(db.tuples('SELECT value FROM live_points ORDER BY ts'), [(1000,), (500,)])

    def test_14_assignment(self):
        db = self.fresh(margin=1)
        desc = 'ABC 12/24/2026 Put $100.00'
        upload(db, [row(A, 'ACH', amt=10000, s=''), row(B, 'STO', 1, 7, desc=desc),
                    row(D, 'Buy', 100, 100, desc='Option Assigned'), row(D, 'OASGN', 1, amt='', desc=desc)])
        bar(db, 'ABC', [A, B, C, D], 90)
        q = {'ABC261224P00100000': quote(10, 10, regularMarketChange=0)}
        m = build(db, D, 90, 90, q)
        self.assertEqual(m['net_worth'], build(db, C, 90, 90, q)['net_worth'])
        self.assertEqual(m['day_change'], 0)
        self.assertEqual(build(db, D, 92, 90, q)['day_change'], 200)

    def test_15_yesterday_quote(self):
        db = self.fresh()
        upload(db, [row(A, 'Buy', 10, 80), row(D, 'Sell', 10, 100)])
        bar(db, 'ABC', [A, B, C], [80, 80, 100])
        q = {'ABC': quote(100, 80, regularMarketTime=unix_et(datetime(2026, 12, 23, 16)))}
        self.assertEqual(build(db, quotes=q)['day_change'], 0)
        q['ABC']['stale'] = True
        self.assertEqual(build(db, quotes=q)['day_change'], 0)

    def test_16_ex_date_basis(self):
        db = self.fresh()
        desc = f'R/D {C} P/D {D} - 100 shares at 2.00'
        upload(db, [row(A, 'Buy', 100, 100), row(C, 'Sell', 100, 100, settle=D),
                    row(C, 'Buy', 100, 100, settle=D), row(D, 'ROC', amt=200, desc=desc)])
        m = build(db, D, 100)
        self.assertEqual(m['positions'][0]['cost'], 10000)
        self.assertEqual(m['accounts'][0]['realized'][0]['gain'], 200)
        # A known ex-date can precede the record date.
        db = self.fresh()
        db.x("INSERT INTO divs VALUES('ABC',?,2,?,'nasdaq')", (B, D))
        upload(db, [row(A, 'Buy', 100, 100), row(B, 'Sell', 100, 100, settle=C),
                    row(B, 'Buy', 100, 100, settle=C), row(D, 'ROC', amt=200, desc=desc)])
        m = build(db, D, 100)
        self.assertEqual((m['positions'][0]['cost'], m['accounts'][0]['realized'][0]['gain']), (10000, 200))

    def test_17_roc_reversal(self):
        db = self.fresh()
        upload(db, [row(A, 'Buy', 100, 100), row(B, 'ROC', amt=200), row(C, 'ROC', amt=-150)])
        self.assertEqual(build(db, D, 100)['positions'][0]['cost'], 9950)
        upload(db, [row(D, 'ROC', amt=-50)])
        m = build(db, D, 100)
        self.assertEqual((m['positions'][0]['cost'], m['accounts'][0]['cash']), (10000, -10000))
        db = self.fresh()
        desc = f'R/D {B} P/D {C} - 100 shares at 2.00'
        upload(db, [row(A, 'Buy', 100, 1), row(C, 'ROC', amt=200, desc=desc), row(D, 'ROC', amt=-200, desc=desc)])
        m = build(db, D, 100)
        self.assertEqual(m['positions'][0]['cost'], 100)
        self.assertEqual(m['accounts'][0]['realized'], [])
        self.assertEqual(m['accounts'][0]['gaps']['shares'], [])

    def test_12_hypothetical_wash(self):
        for replacement in (100, 40):
            db = self.fresh(2)
            db.x("UPDATE accounts SET kind='roth' WHERE id=2")
            tax.save(db, dict(year=2026, wages=100000))
            upload(db, [row('2026-01-05', 'Buy', 100, 20), row(A, 'Sell', 100, 10), row(B, 'Buy', 100, 10)])
            upload(db, [row(C, 'Buy', replacement, 10)], 2)
            before = tax.build(db, build(db, D, 10))
            upload(db, [row(D, 'Sell', 100, 10)])
            after = tax.build(db, build(db, D, 10))
            change = round(after['total'] - before['total'], 2)
            self.assertEqual(change, 0 if replacement == 100 else -132)
            self.assertEqual(before['sell_all'], change)
            self.assertEqual(before['harvest'][0]['saves'], -change)
            self.assertEqual(before['harvest'][0]['disallowed'], replacement * 10)

    def test_tax_account_ids(self):
        db = self.fresh()
        upload(db, [row(A, 'Buy', 10, 100)])
        m = build(db, D, 100)
        unused = []
        tax.gather(db, m, 2026, {}, D, spare=unused)
        self.assertEqual(tax._wash_inputs(D, unused)['ABC'][0]['account_id'], 1)

    def test_13_replacement_in_transit(self):
        db = self.fresh(2)
        upload(db, [row('2026-01-05', 'Buy', 110, 20), row('2026-05-05', 'Sell', 100, 10)])
        upload(db, [row('2026-05-06', 'Buy', 100, 10), row('2026-05-12', 'ACATO', 100, amt='')], 2)
        move(db, '2026-05-12', 2, 1)
        bar(db, 'ABC', ['2026-05-06'], 10)
        for n in (0, 60, 40):
            if n:
                upload(db, [row('2026-05-13', 'ACATI', n, amt='')])
            t = tax.build(db, build(db, '2026-05-14', 10))
            self.assertEqual(t['income']['st'], 0)
            self.assertEqual(t['income']['waiting']['ABC']['st'], 1000)

    def test_20_chain_and_return(self):
        for chain in ([1, 2, 3], [1, 2, 3, 4], [1, 2, 1], [1, 2, 1, 2]):
            db = self.fresh(max(chain))
            upload(db, [row('2024-01-02', 'Buy', 10, 100)])
            for i, (src, dest) in enumerate(zip(chain, chain[1:])):
                day = [A, B, C][i]
                upload(db, [row(day, 'ACATO', 10, amt='')], src)
                upload(db, [row(day, 'ACATI', 10, amt='')], dest)
                move(db, day, src, dest)
            upload(db, [row(D, 'Sell', 10, 200)], chain[-1])
            m = build(db, D, 200)
            sale = m['accounts'][chain[-1] - 1]['realized'][0]
            self.assertEqual((sale['cost'], sale['acquired'], sale['buy_id']), (1000, '2024-01-02', 1))
            self.assertEqual(tax.build(db, m)['income']['lt'], 1000)
            self.assertTrue(all(x['status'] == 'arrived' for x in m['transit']))

    def test_18_missing_fx(self):
        db, f = self.fresh(), Feed()
        f.bal, f.pos = [], []
        f.acts = [act(A, currency='CAD'), dict(id='cash', type='DEPOSIT', trade_date=A, amount=2000, currency='CAD')]
        f.sync(db)
        bar(db, 'CADUSD=X', [B, C], .75)
        m = build(db, D, 75, pending=False)
        p = m['positions'][0]
        self.assertEqual((p['qty'], p['avg_cost'], p['gain'], m['accounts'][0]['cash']), (10, None, None, 0))
        self.assertIn('CADUSD=X', ' '.join(m['notes']))
        self.assertIn(A, ' '.join(m['notes']))
        self.assertIsNone(s.activity({})['rows'][0]['amount'])
        f.acts.append(act(B, 'sold', side='SELL', currency='CAD'))
        f.sync(db)
        t = tax.build(db, build(db, D, 75, pending=False))
        self.assertEqual((t['income']['st'], len(t['income']['unknown'])), (0, 1))
        bar(db, 'CADUSD=X', [A], .70)
        m = build(db, D, 75, pending=False)
        self.assertEqual((m['notes'], tax.build(db, m)['income']['st']), ([], 50))

    def test_19_unpaid_dividends(self):
        db = self.fresh(2)
        db.x("UPDATE accounts SET name='Same'")
        db.x("INSERT INTO divs VALUES('ABC',?,2,?,'nasdaq')", (B, D))
        for aid in (1, 2):
            upload(db, [row(A, 'Buy', 100, 100), row(B, 'Sell', 100, 100, settle=C)], aid)
        desc = f'R/D {B} P/D {D} - 100 shares at 2.00'
        upload(db, [row(D, 'CDIV', amt=200, desc=desc), row(D, 'CDIV', amt=25)], 1)
        upload(db, [row(D, 'CDIV', amt=90, desc=desc), row(D, 'CDIV', amt=200, desc=desc.replace(B, A))], 2)
        income = build(db, D, 100)['income']
        self.assertEqual(income['received_ytd'], 515)
        self.assertEqual((income['next30'], income['calendar'][0]['amount']), (110, 110))
        upload(db, [row(D, 'CDIV', amt=110, desc=desc)], 2)
        income = build(db, D, 100)['income']
        self.assertEqual((income['next30_count'], income['upcoming']), (0, []))

    def test_g_stack_visibility(self):
        db = self.fresh(2)
        db.x('CREATE TABLE live_points(ts REAL PRIMARY KEY, value REAL, session TEXT, loan REAL)')
        db.set_setting('bitcoin_on', True)
        for i in (1, 2):
            opening(db, A, i, i * 30000, 'BTC-USD', i)
        q = {'BTC-USD': quote(50000, quoteType='CRYPTOCURRENCY'), 'IBIT': quote(30)}
        with patch.object(market, 'eastern_now', return_value=datetime(2026, 12, 24, 11)), \
                patch.object(s, 'quotes_now', return_value=q), \
                patch.object(bitcoin, 'treasury', return_value={}), patch.object(bitcoin, 'fund_figure', return_value=.0006):
            s.bitcoin_state(lite=True)
            self.assertEqual(bitcoin.stack_points(db)[-1][1], 300000000)
            for i, hidden, sats in [(2, True, 100000000), (1, True, 0), (2, False, 200000000)]:
                s.post_action('/api/account/hide', dict(id=i, hidden=hidden))
                self.assertEqual([p[1] for p in bitcoin.stack_points(db)], [sats])
                self.assertEqual(s.bitcoin_state(lite=True)['sats'], sats)
            self.assertEqual(len(db.q('SELECT * FROM btc_stack')), 4)
            s.post_action('/api/account/hide', dict(id=2, hidden=False))
            self.assertEqual(len(db.q('SELECT * FROM btc_stack')), 4)

    def test_h_stack_account_ids(self):
        db = self.fresh(2)
        db.x("UPDATE accounts SET name='Twin'")
        for i in (1, 2):
            opening(db, A, i, i * 30000, 'BTC-USD', i)
        db.x("INSERT INTO manual(label,symbol,qty) VALUES('Wallet','BTC-USD',.25)")
        q = {'BTC-USD': quote(50000, quoteType='CRYPTOCURRENCY'), 'IBIT': quote(30)}
        with patch.object(bitcoin, 'treasury', return_value={}), patch.object(bitcoin, 'fund_figure', return_value=.0006):
            d = bitcoin.state(db, None, build(db, quotes=q), q, None, {}, lite=True)
        r = next(x for x in d['rows'] if x.get('acct_qty'))
        self.assertEqual(r['acct_qty'], {'1': 1, '2': 2})
        self.assertEqual(sorted(r['account_ids']), [1, 2])
        bitcoin.record_stack(db, d)
        old = {'by': {'BTC-USD': [1, 1, {'Twin': 1}]}, 'opts': {}}
        db.x('INSERT INTO btc_stack VALUES(?,?,?)', (int(time.time()) - 1000, 100000000, json.dumps(old)))
        pts = bitcoin.stack_points(db)
        self.assertEqual(pts[0][3], old['by'])
        self.assertEqual(pts[1][3]['BTC-USD'], [3.25, 1, {'1': 1, '2': 2}])

    def test_bitcoin_deal_ids(self):
        db = self.fresh(2)
        db.x("UPDATE accounts SET name='Twin'")
        for i in (1, 2):
            upload(db, [row(A, 'Buy', i, 30, s='IBIT')], i)
        upload(db, [row(B, 'ACATO', 1, amt='', s='IBIT')])
        upload(db, [row(B, 'ACATI', 1, amt='', s='IBIT')], 2)
        bar(db, 'VOO', [A, B, C, D], 500)
        bar(db, 'IBIT', [A, B, C, D], 30)
        deals = build(db, quotes={'IBIT': quote(30)})['btc_deals']['IBIT']
        self.assertEqual(len(deals[A]), 2)
        self.assertEqual(sorted((r['account_id'], r['qty']) for r in deals[A]), [(1, 1), (2, 2)])
        self.assertEqual(deals[B][0]['kind'], 'move')
        self.assertEqual(deals[B][0]['account_ids'], [1, 2])

    def test_12_same_day_lots(self):
        db = self.fresh()
        tax.save(db, dict(year=2026, wages=100000))
        # Two distinct purchases on one day. Harvest only the more expensive shares.
        upload(db, [row(A, 'Buy', 100, 20), row(A, 'Buy', 100, 8)])
        before = tax.build(db, build(db, D, 10))
        self.assertEqual(before['harvest'][0]['saves'], 0)
        self.assertEqual(before['harvest'][0]['disallowed'], 1000)
        upload(db, [row(D, 'Sell', 100, 10)])
        after = tax.build(db, build(db, D, 10))
        self.assertEqual(after['total'], before['total'])
        # The lower-risk sale goes first. With two recent purchases the larger loss
        # goes first, and the second sale frees the loss deferred by the first.
        for first, order, deferred in [('2026-01-05', [2, 1], 0), (A, [1, 2], 1000)]:
            db = self.fresh(2)
            tax.save(db, dict(year=2026, wages=100000))
            upload(db, [row(first, 'Buy', 100, 20)])
            upload(db, [row(B, 'Buy', 100, 12)], 2)
            before = tax.build(db, build(db, D, 10))
            self.assertEqual([r['account_id'] for r in before['harvest']], order)
            self.assertEqual([r['disallowed'] for r in before['harvest']], [deferred, 0])
            self.assertEqual(before['harvest'][1]['freed'], deferred)
            for aid in order:
                upload(db, [row(D, 'Sell', 100, 10)], aid)
            after = tax.build(db, build(db, D, 10))
            self.assertEqual(before['sell_all'], round(after['total'] - before['total'], 2))
            self.assertEqual(before['sell_all'], -264)

    def test_batch_01_phone(self):
        for fail in (False, True):
            db = self.fresh()
            s.push.init(db)
            s.phone.remember(db, s.phone.address('test.example', 443))
            for i in (1, 2):
                db.x("INSERT INTO push_subs(endpoint,p256dh,auth) VALUES(?,'key','auth')", (str(i),))
            seen = []
            def cleanup(port):
                seen.append(len(s.push.public_subs(db)))
                if fail:
                    raise OSError('unavailable')
                return True
            rule = {'test.example:443': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:8440'}}}}
            with patch.object(s.phone, 'unserve', side_effect=cleanup), patch.object(s.phone, '_web', side_effect=[rule, {}]), \
                    patch.object(s.push, 'send_one', return_value=(200, None)) as send:
                if fail:
                    with self.assertRaisesRegex(ValueError, 'all connected phones'):
                        s.phone_action({'action': 'forget'}, '', True)
                else:
                    result = s.phone_action({'action': 'forget'}, '', True)
                    self.assertIn('all connected phones', result['message'])
                self.assertEqual(seen, [0])
                self.assertTrue(db.setting('phone_disabled'))
                self.assertFalse(s.phone.hosts(db))
                self.assertEqual(s.push.deliver(db, {'body': 'private'}), 0)
                send.assert_not_called()
        db = self.fresh()
        s.push.init(db)
        for endpoint in ('first', 'second'):
            db.x("INSERT INTO push_subs(endpoint,p256dh,auth) VALUES(?,'key','auth')", (endpoint,))
        def in_flight(sub, payload):
            s.phone.forget(db)
            return 200, None
        with patch.object(s.push, 'send_one', side_effect=in_flight) as send:
            self.assertEqual(s.push.deliver(db, {'body': 'test'}), 1)
            self.assertEqual(send.call_count, 1)
            self.assertFalse(s.push.public_subs(db))

    def test_batch_02_link(self):
        db, f = self.fresh(), Feed()
        db.x("UPDATE accounts SET broker='vanguard', kind='roth', name='Individual'")
        f.acct.update(institution_name='Fidelity', display_name='Individual')
        f.acts += [act(B, px=60), act(C, 'sell', side='SELL')]
        f.pos = []
        f.bal[0]['cash'] = f.acct['net_value']['amount'] = 10400
        self.assertEqual(f.sync(db)['completed'], ['1'])
        self.assertEqual(tax.build(db, build(db))['income']['st'], 400)
        self.assertEqual(sn.map_account(db, f.acct, 'Fidelity'), 2)
        for table, insert in [
                ('opening', "INSERT INTO opening(account_id,symbol,qty) VALUES(1,'ABC',1)"),
                ('balances', "INSERT INTO balances(account_id,d,kind,value) VALUES(1,'2026-01-01','cash',0)"),
                ('adjustments', "INSERT INTO adjustments(account_id,d,symbol,qty) VALUES(1,'2026-01-01','ABC',1)"),
                ('imports', "INSERT INTO imports(account_id) VALUES(1)"),
                ('snap_snapshots', "INSERT INTO snap_snapshots(account_id,at) VALUES(1,'2026-01-01')"),
                ('hidden', 'UPDATE accounts SET hidden=1')]:
            db = self.fresh()
            db.x(insert)
            self.assertEqual(sn.map_account(db, Feed().acct, 'Robinhood'), 2, table)
        self.assertEqual(sn.map_account(self.fresh(2), Feed().acct, 'Robinhood'), 3)
        self.assertEqual(sn.map_account(self.fresh(), Feed().acct, 'Robinhood'), 1)

    def test_batch_13_duplicate_positions(self):
        db, f = self.fresh(), Feed()
        f.pos = [dict(instrument=dict(kind='equity', symbol='ABC'), units=n, price=100, cost_basis=c)
                 for n, c in ((6, 80), (4, 105))]
        f.bal[0]['cash'] = 0
        f.acts = []
        f.acct['net_value']['amount'] = 1000
        f.sync(db)
        self.assertEqual(sn.broker_positions(db, 1)[0]['ABC'], {'qty': 10, 'avg_cost': 90})
        self.assertEqual(build(db, D, 100)['net_worth'], 1000)
        f.pos[0].pop('cost_basis')
        f.sync(db)
        self.assertIsNone(sn.broker_positions(db, 1)[0]['ABC']['avg_cost'])

    def test_batch_04_invalid_statement(self):
        db = self.fresh()
        desc = 'ABC 2/30/2026 Put $100.00'
        bad = row(A, 'STO', 1, 2, desc=desc)
        for item in (bad, row(A, 'Buy', 10, 100, amt=''), row(A, 'Sell', '', 100, amt=1000)):
            with self.assertRaisesRegex(ValueError, 'line 3'):
                upload(db, [item, row(B, 'Buy', 1, 100)])
            self.assertFalse(db.q('SELECT * FROM imports'))
        upload(db, [row(A, 'Buy', 10, 100)])
        db.x("INSERT INTO raw_rows(account_id,import_id,pos,fp,occ,activity_date,data) VALUES(1,1,1,'bad',1,?,?)",
             (A, json.dumps(dict(zip(robinhood.FIELDS, map(str, bad))))))
        m = build(db, D, 100)
        self.assertEqual(m['positions'][0]['qty'], 10)
        self.assertFalse(m['options']['open'])
        self.assertIn(desc, ' '.join(m['notes']))
        self.assertIn(desc, next(r for r in s.activity({})['rows'] if r['code'] == 'INVALID')['desc'])
        bad_contract = act(C, 'broken', 1, 2, 'SELL', option_symbol=dict(underlying_symbol='ABC',
                           option_type='PUT', expiration_date='2027-02-30', strike_price=100))
        db.x("INSERT INTO raw_rows(account_id,import_id,pos,fp,occ,activity_date,data) "
             "VALUES(1,2,2,'snap:broken',1,?,?)", (C, json.dumps(bad_contract)))
        m = build(db, D, 100)
        self.assertIn('ABC 2027-02-30', ' '.join(m['notes']))
        self.assertFalse(m['options']['open'])

    def post_statement(self, data):
        h = object.__new__(s.H)
        h.path = '/api/import?account=1'
        from email.message import Message
        h.client_address = ('127.0.0.1', 12345)
        h.headers = Message()
        h.headers['Host'] = 'localhost'
        h.headers['Content-Length'] = str(len(data))
        h.headers['X-Requested-With'] = 'finance'
        h.rfile = io.BytesIO(data)
        replies = []
        h._send = lambda code, body: replies.append((code, body))
        with patch.dict(s.CONFIG, hosts=['localhost']):
            h.do_POST()
        return replies[0]

    def test_batch_csv_size(self):
        db = self.fresh()
        data = b'Symbol,Quantity,Description\nABC,2,' + b'x' * (csv.field_size_limit() + 1)
        status, msg = self.post_statement(data)
        self.assertEqual(status, 400)
        self.assertRegex(msg['error'], 'field.*too large')
        self.assertFalse(db.q('SELECT * FROM imports'))

    def test_batch_statement_path(self):
        db = self.fresh()
        imports.import_file(db, 1, r'C:\Private\portfolio.csv', b'Symbol,Quantity\nABC,2\n')
        private = db.one('SELECT stored FROM imports')['stored']
        self.assertTrue(Path(private).is_file())
        shown = s.setup_data()
        self.assertNotIn('stored', shown['imports'][0])
        self.assertEqual(shown['imports'][0]['filename'], 'portfolio.csv')
        self.assertNotIn(private, str(shown))
        self.assertNotIn('Private', str(shown))
        db.x('UPDATE imports SET filename=?', ('/Private/legacy.csv',))
        db.log('import', {'file': r'C:\Private\legacy.csv'})
        shown = s.setup_data()
        self.assertEqual(shown['imports'][0]['filename'], 'legacy.csv')
        self.assertNotIn('Private', str(shown))
        with patch.object(imports.uploads, 'store', side_effect=OSError(private)):
            status, msg = self.post_statement(b'Symbol,Quantity\nABC,2\n')
            self.assertEqual(status, 500)
            self.assertNotIn(private, str(msg))

    def test_batch_11_assignment_order(self):
        desc = 'ABC 12/24/2026 Put $100.00'
        pair = [row(D, 'Buy', 100, 100, desc='Option Assigned'), row(D, 'OASGN', 1, amt='', desc=desc)]
        for legs in (pair, pair[::-1]):
            db = self.fresh()
            upload(db, [row(A, 'STO', 1, 2, desc=desc)] + legs)
            m = build(db, D, 100)
            self.assertEqual(m['positions'][0]['cost'], 9800)
            self.assertEqual(tax.build(db, m)['income']['st'], 0)
            self.assertFalse(m['options']['open'])

    def test_batch_08_wallet(self):
        for start, spent in [(1000000, 750000), (155, 100), (2, 1), (1, 1)]:
            for reverse in (False, True):
                db = self.fresh()
                lines = [f'{A} 08:00:00,receive,{start},{start},,first',
                         f'{A} 16:00:00,send,-{spent},{start-spent},0,last']
                data = 'Date (UTC),Label,Value,Balance,Fee,Txid\n' + '\n'.join(lines[::-1] if reverse else lines)
                imports.import_file(db, 1, 'wallet.csv', data.encode())
                bar(db, 'VOO', [A, B, C, D], 500)
                bar(db, 'BTC-USD', [A, B, C, D], 100000)
                m = build(db, quotes={'BTC-USD': quote(100000)})
                sats = start - spent
                self.assertAlmostEqual(m['net_worth'], sats / 1000)
                self.assertAlmostEqual(m['history']['value'][0], sats / 1000)
                if sats:
                    self.assertEqual(round(m['positions'][0]['qty'] * 1e8), sats)
                    self.assertTrue(m['positions'][0]['lots'][0]['wallet'])
                else:
                    self.assertEqual(m['positions'], [])
        db = self.fresh()
        # A wallet import in one account must not change BTC tolerances in a broker account.
        db.x("INSERT INTO accounts(id,name,broker,kind) VALUES(2,'Wallet','other','crypto')")
        data = b'Date (UTC),Label,Value,Balance,Fee,Txid\n2026-12-21 16:00:00,receive,1,1,,sat\n'
        imports.import_file(db, 2, 'wallet.csv', data)
        opening(db, A, .00000055, 0, 'BTC-USD')
        pos = build(db, quotes={'BTC-USD': quote(100000)})['positions'][0]
        self.assertEqual(pos['qty'], 1e-8)
        self.assertEqual([a['id'] for a in pos['accounts']], [2])
        db.x('UPDATE accounts SET hidden=1 WHERE id=2')
        self.assertEqual(build(db, quotes={'BTC-USD': quote(100000)})['positions'], [])

    def test_batch_12_partial_option(self):
        for premium in (2, 5):
            db, f = self.fresh(), Feed()
            o = dict(underlying_symbol='ABC', option_type='PUT', strike_price=100, expiration_date='2027-03-19')
            for day, px in [(A, 2), (B, premium)]:
                sale = act(day, day, 1, px, 'SELL', option_type='SELL_TO_OPEN', option_symbol=o)
                sale['amount'] = px * 100
                f.acts.append(sale)
            f.bal[0]['cash'] = 10100 + premium * 100
            f.pos[0].update(price=3, cost_basis=premium)
            self.assertFalse(f.sync(db)['errors'])
            qs = {'ABC270319P00100000': quote(3, 3)}
            m = build(db, D, 100, 100, qs)
            self.assertEqual(m['accounts'][0]['opt_realized'], [])
            self.assertEqual(tax.build(db, m)['income']['st'], 0)
            p = m['options']['open'][0]
            self.assertEqual((p['qty'], p['cost'], p['opened']), (-1, -premium * 100, B))
            close = act(C, 'close', 1, 1, 'BUY', option_type='BUY_TO_CLOSE', option_symbol=o)
            close['amount'] = -100
            f.acts.append(close)
            self.assertFalse(f.sync(db)['errors'])
            m = build(db, D, 100, 100, qs)
            self.assertEqual(tax.build(db, m)['income']['st'], 100)
            self.assertEqual(m['options']['open'][0]['cost'], -premium * 100)

    def test_batch_19_small_returns(self):
        from fin import advice
        db = self.fresh()
        dates = ['2026-12-17', '2026-12-18', A, B, C, D]
        upload(db, [row(dates[0], 'ACH', amt=40, s=''), row(dates[0], 'Buy', 1, 40)])
        bar(db, 'ABC', dates, [40, 40, 44, 48, 56, 60])
        bar(db, 'VOO', dates, 500)
        p = build(db, D, 60)['performance']
        self.assertEqual((p['net_in'], p['gain'], p['twr']), (40, 20, .5))
        days = [(date.fromisoformat(D) - timedelta(days=i)).isoformat() for i in range(22, -1, -1)]
        hist = dict(dates=days, value=[.60, 1] + [1.5] * 21, flow=[.60, .40] + [0] * 21)
        bar(db, 'VOO', days, 500)
        perf = an._performance(hist, an.Prices(db, ['VOO']), D)
        self.assertEqual((perf['start'], perf['twr']), (days[1], .5))
        hist['accounts'] = [dict(account='Little', value=hist['value'], flow=hist['flow'])]
        r = advice.accounts(dict(history=hist, performance=perf, today=D))[0]
        self.assertEqual((r['from'], r['ret'], r['gain']), (days[1], .5, .5))

    def test_option_quote_time(self):
        db = self.fresh()
        upload(db, [row(A, 'BTO', 1, 5, desc='ABC 01/15/2027 Call $100.00')])
        now = unix_et(datetime(2026, 12, 24, 11, 45))
        for bid, ask, fresh in [(6, 8, True), (7, 7, True), (0, 8, False), (8, 6, False), (6, None, False)]:
            with self.subTest(bid=bid, ask=ask):
                q = quote(6, bid=bid, ask=ask, regularMarketTime=now - 9000, regularMarketChange=1, fetched_at=now)
                m = build(db, quotes={'ABC270115C00100000': q})
                o = m['options']['open'][0]
                self.assertEqual(o['quote_at'], now if fresh else now - 9000)
                self.assertEqual(o['mark'], 6)  # valued at the last trade
                self.assertFalse(o['stale'])
                self.assertEqual(m['day_change'], 100)
                row_out = bitcoin.option_sats([o], lambda sym: quote(100), {'ABC': .001}, D)['rows'][0]
                self.assertEqual((row_out['quote_at'], row_out['stale']), (o['quote_at'], False))

    def test_cached_option_on_bitcoin_page(self):
        db = self.fresh()
        upload(db, [row(A, 'STO', 1, 5, s='IBIT', desc='IBIT 01/15/2027 Call $100.00')])
        occ = 'IBIT270115C00100000'
        at = unix_et(datetime(2026, 12, 24, 11))
        prices = {occ: quote(3, 4, regularMarketTime=at - 7200, bid=3.5, ask=4.5)}
        for missing in (False, True):
            with patch.object(sync.YH, 'quotes', return_value={} if missing else prices), \
                    patch.object(sync.time, 'time', return_value=at + int(missing) * 60):
                sync.quotes(db, [occ])
            m = build(db, quotes=sync.cached_quotes(db))
            o = bitcoin.option_income(m, {'IBIT'}, {}, 50000)['open'][0]
            self.assertEqual((o['mark'], o['quote_at'], o['stale']), (3, at, missing))
            self.assertEqual(o['pnl'], None if missing else 200)

    def test_batch_05_emptied_account(self):
        from fin import advice
        # An account emptied to a dollar must not show wild returns from cents.
        days = [(date.fromisoformat(D) - timedelta(days=i)).isoformat() for i in range(24, -1, -1)]
        hist = dict(dates=days, value=[10000] * 4 + [9000] + [1, 2, 1, 2] * 5, flow=[0] * 5 + [-8999] + [0] * 19)
        db = self.fresh()
        bar(db, 'VOO', days, 500)
        perf = an._performance(hist, an.Prices(db, ['VOO']), D)
        hist['accounts'] = [dict(account='Emptied', value=hist['value'], flow=hist['flow'])]
        r = advice.accounts(dict(history=hist, performance=perf, today=D))[0]
        self.assertAlmostEqual(r['ret'], -.1)
        self.assertAlmostEqual(perf['twr'], -.1)
        self.assertEqual((an.return_floors([60]), an.return_floors([None, 1e6])), ((6.0, 1.5), (200.0, 50.0)))

    def test_batch_05_mixed_positions(self):
        db, f = self.fresh(2), Feed()
        data = b'Symbol,Quantity,Cost,Value\nABC,10,1000,1250\n'
        with patch.object(market, 'today', return_value=date.fromisoformat(A)):
            imports.import_file(db, 2, 'positions.csv', data)
        self.assertEqual(f.sync(db)['completed'], ['1'])
        self.assertEqual(db.tuples('SELECT account_id FROM snap_accounts'), [(1,)])
        with self.assertRaisesRegex(ValueError, 'separate account'):
            imports.import_file(db, 1, 'positions.csv', data)
        with self.assertRaisesRegex(ValueError, 'separate account'):
            s.post_action('/api/snaptrade/map', dict(snap_id='1', account_id=2))
        self.assertEqual(db.tuples('SELECT account_id FROM snap_accounts'), [(1,)])
        self.assertFalse(db.q("SELECT 1 FROM imports WHERE account_id=1 AND broker='positions'"))
        # Simulate an old installation with a link on a positions account.
        db.x('UPDATE snap_accounts SET account_id=2')
        old = {t: db.q('SELECT * FROM ' + t) for t in ('imports', 'raw_rows', 'balances', 'snap_accounts', 'snap_snapshots')}
        self.assertIn('account 2', ' '.join(f.sync(db)['errors']))
        with self.assertRaisesRegex(ValueError, 'separate account'):
            sn.remap(db, '1', 1)
        self.assertIn('A2 (account 2)', ' '.join(build(db, D, 125)['notes']))
        for t in old:
            self.assertEqual(db.q('SELECT * FROM ' + t), old[t])
        self.assertEqual(sn.map_account(db, dict(f.acct, id='fresh'), 'Robinhood'), 3)

    def test_batch_09_statement_price(self):
        db = self.fresh()
        def statement(day, value):
            data = f'Symbol,Quantity,Cost,Current Value\nABC,1,50,70\nABC,2,100,{value}\nCASH,,,42\n'
            with patch.object(market, 'today', return_value=date.fromisoformat(day)):
                imports.import_file(db, 1, 'positions.csv', data.encode())
        statement(A, 140)
        statement(C, 170)
        m = build(db, B)
        p = m['positions'][0]
        self.assertEqual((m['net_worth'], p['gain']), (252, 60))
        self.assertEqual((p['price'], p['price_source'], p['price_date']), (70, 'statement', A))
        self.assertTrue(p['stale'])
        self.assertIsNone(p['quote_at'])
        self.assertIsNone(p['last_trade'])
        db.x("CREATE TABLE live_points(ts REAL PRIMARY KEY,value REAL,session TEXT,loan REAL)")
        with patch.object(s, 'model', return_value=m), patch.object(s, 'log') as logged:
            s.record_live('regular')
            self.assertFalse(db.q('SELECT * FROM live_points'))
            logged.assert_not_called()
        m = build(db, D)
        self.assertEqual((m['net_worth'], m['positions'][0]['price_date']), (282, C))
        self.assertEqual(len(m['accounts'][0]['trades']), 1)
        self.assertEqual(build(db, D, 90)['net_worth'], 312)
        bar(db, 'ABC', [D], 85)
        self.assertEqual(build(db, D)['net_worth'], 297)
        db = self.fresh()
        statement(A, '')
        m = build(db, D)
        self.assertIsNone(m['positions'][0]['gain'])
        self.assertIn('incomplete', ' '.join(m['notes']))

    def test_batch_10_crypto_source(self):
        db = self.fresh(3)
        db.x("UPDATE accounts SET kind='crypto' WHERE id=3")
        for aid in (1, 2):
            upload(db, [row(A, 'ACH', amt=750, s='')], aid)
        purchase = act(B, 'crypto', 1, 100, sym='BTC-USD')
        db.x("INSERT INTO raw_rows(account_id,import_id,pos,fp,occ,activity_date,data) VALUES(3,3,1,'snap:buy',1,?,?)",
             (B, json.dumps(purchase)))
        def balances():
            m = build(db, quotes={'BTC-USD': quote(100)})
            return m['net_worth'], {a['id']: a['cash'] for a in m['accounts']}
        self.assertEqual(balances(), (1500, {1: 750, 2: 750, 3: -100}))
        self.assertIn('funding account', ' '.join(build(db)['notes']))
        self.assertEqual(s.setup_data()['crypto_sources'], {3: None})
        with self.assertRaises(ValueError):
            s.post_action('/api/crypto-source', dict(crypto=3, source=3))
        s.post_action('/api/crypto-source', dict(crypto=3, source=2))
        self.assertEqual(balances(), (1500, {1: 750, 2: 650, 3: 0}))
        s.post_action('/api/crypto-source', dict(crypto=3, source=None))
        self.assertEqual(balances(), (1500, {1: 750, 2: 750, 3: -100}))
        db.x('UPDATE accounts SET hidden=1 WHERE id=2')
        self.assertEqual(balances(), (750, {1: 650, 3: 0}))
        db.x('UPDATE accounts SET hidden=1 WHERE id=3')
        self.assertEqual(balances(), (750, {1: 750}))
        # With one brokerage keep both original ledgers, including fees and the distinct CSV behavior.
        for feed, net, cash in [(True, 760.16, 710.16), (False, 800.21, 750.21)]:
            db = self.fresh(2)
            db.x("UPDATE accounts SET kind='crypto' WHERE id=2")
            upload(db, [row(A, 'ACH', amt=750.21, s='')])
            if feed:
                for a in [act(B, 'in', 1, 100.05, sym='BTC-USD', fee=.02),
                          act(C, 'out', .5, 120.10, 'SELL', sym='BTC-USD', fee=.03)]:
                    db.x("INSERT INTO raw_rows(account_id,import_id,pos,fp,occ,activity_date,data) "
                         "VALUES(2,2,1,?,1,?,?)", ('snap:' + a['id'], a['trade_date'], json.dumps(a)))
            else:
                upload(db, [row(B, 'Buy', 1, 100.05, s='BTC-USD'), row(C, 'Sell', .5, 120.10, s='BTC-USD')], 2)
            value, by_id = balances()
            self.assertEqual((round(value, 2), round(by_id[1], 2), by_id[2]), (net, cash, 0))

    def test_batch_03_ticker_review(self):
        for case in ('outage', 'unread', 'failed', 'own price', 'other broker', 'two matches', 'verified'):
            db = self.fresh(2)
            db.set_setting('symbol_aliases', {'CEP': 'XXI'})
            upload(db, [row(A, 'Buy', 10, 100, s='OLD')])
            reports = {1: {'NEW': dict(qty=10, avg_cost=100)}}
            if case == 'other broker':
                reports[2] = {'OLD': dict(qty=10, avg_cost=100)}
                db.x('UPDATE accounts SET hidden=1 WHERE id=2')
            if case == 'two matches':
                reports[1]['THIRD'] = dict(qty=10, avg_cost=None)
            for aid, reported in reports.items():
                db.x('INSERT INTO snap_accounts(snap_id,account_id) VALUES(?,?)', (str(aid), aid))
                pos = [dict(instrument=dict(kind='equity', symbol=sym), units=10) for sym in reported]
                db.x('INSERT INTO snap_snapshots(account_id,at,positions) VALUES(?,?,?)',
                     (aid, datetime.now().isoformat(), json.dumps(pos)))
            if case != 'outage':
                bar(db, 'NEW', [C], 25)
            if case != 'unread':
                db.x("INSERT INTO symbols(symbol,history_at,failed) VALUES('OLD',?,?)", (C, int(case == 'failed')))
            if case == 'own price':
                bar(db, 'OLD', [C], 100)
            reconcile.setup(db, lambda: build(db, D, pending=False, hidden=True),
                            lambda aid: sn.broker_positions(db, aid), only={1})
            m = build(db, D)
            aliases = db.setting('symbol_aliases')
            self.assertEqual(aliases['CEP'], 'XXI')
            if case == 'verified':
                self.assertEqual(aliases['OLD'], 'NEW')
                self.assertEqual(m['positions'][0]['symbol'], 'NEW')
                self.assertFalse(m['rename_questions'])
            else:
                self.assertNotIn('OLD', aliases, case)
                self.assertEqual([p['symbol'] for p in m['positions']], ['OLD'], case)
                self.assertIn('Did OLD become NEW?', ' '.join(m['notes']))
                self.assertFalse(db.q('SELECT 1 FROM opening'))
                self.assertFalse(db.q('SELECT 1 FROM adjustments'))

    def test_runtime_digest(self):
        import build_release as builder
        data = b'example runtime'
        with patch.object(builder.urllib.request, 'urlopen') as get, patch.object(builder.zipfile, 'ZipFile') as archive:
            with self.assertRaises(ValueError):
                builder.runtime('unknown')
            get.assert_not_called()
            get.return_value.read.return_value = data
            with patch.dict(builder.PYTHON_SHA256, {'3.12.10': '0' * 64}), \
                    patch.object(sys, 'argv', ['build_release.py', '--python', '3.12.10']), \
                    self.assertRaisesRegex(ValueError, 'checksum'):
                builder.main()
            archive.assert_not_called()
            with patch.dict(builder.PYTHON_SHA256, {'3.12.10': builder.sha(data)}):
                self.assertEqual(builder.runtime('3.12.10'), data)

    def test_batch_15_incomplete_release(self):
        import zipfile
        from unittest.mock import Mock
        u = s.update
        version = '99.0.0'

        def attempt(files):
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w') as z:
                for name, content in files.items():
                    z.writestr(name, content)
                z.writestr('MANIFEST.json', json.dumps(dict(version=version,
                           files={k: u._sha(v) for k, v in files.items()})))
            raw = data.getvalue()
            sums = f'{u._sha(raw)}  basis-{version}-app.zip'.encode()
            with patch.dict(u._state, latest=version, asset='asset', sums='sums', busy=False), \
                    patch.object(u, 'supported', return_value=True), patch.object(u.paths, 'version', return_value='1'), \
                    patch.object(u.edition, 'NAME', 'free'), patch.object(u, '_get', side_effect=[raw, sums]), patch.object(u, '_install') as install, \
                    patch.object(u.threading, 'Thread', side_effect=lambda target, **kw: Mock(start=target)):
                u.apply(Mock(), Mock())
                return install.called, u._state['error']

        files = {name: b'present' for name in ('server.py', 'basis.pyw', 'fin/update.py', 'fin/release.py',
                                                'fin/edition.py', 'web/index.html', 'web/app.css', 'web/menu.js')}
        files['VERSION'] = version.encode()
        self.assertFalse(attempt(files)[0])
        from fin import release
        import build_release as builder
        files.update({name: b'present' for name in release.DASHBOARD})
        self.assertEqual(attempt(files), (True, None))
        for name in release.DASHBOARD:
            partial = files.copy()
            del partial[name]
            called, error = attempt(partial)
            self.assertFalse(called)
            self.assertIn(name, error)
        self.assertFalse(attempt({**files, 'web/app.js': b' \n'})[0])
        with tempfile.TemporaryDirectory(dir=home) as td:
            root = Path(td)
            for name, content in files.items():
                path = root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(content)
            release.check_dashboard(root)
            (root / 'web/menu.js').unlink()
            for name in [*builder.TOP, 'web/fonts/OFL.txt']:
                if not (root / name).exists():
                    (root / name).write_bytes(b'present')
            names = set(files) | set(builder.TOP) | {'web/fonts/OFL.txt'}
            with patch.object(builder, 'tracked', return_value=names), patch.object(sys, 'argv', ['build_release.py']), \
                    patch.object(builder, 'ROOT', td), patch.object(builder, 'DIST', str(root / 'dist')), \
                    patch.object(builder, 'linux') as linux, self.assertRaisesRegex(ValueError, 'web/menu.js'):
                builder.main()
            linux.assert_not_called()
            with patch.multiple(s, DESKTOP=True, HERE=td), \
                    patch.object(s.paths, 'MANIFEST', str(root / 'VERSION')), patch.object(s.threading, 'Thread'), \
                    patch.object(s, 'ThreadingHTTPServer', side_effect=AssertionError('Started before validation')), \
                    patch.object(s.time, 'sleep', side_effect=AssertionError('Reached the main loop')), \
                    self.assertRaisesRegex(ValueError, 'web/menu.js'):
                s.main()

    def test_batch_06_split_moves(self):
        for second, order, single in [(C, (2, 3), False), (B, (2, 3), False), (B, (3, 2), False), (B, (2, 3), True)]:
            db = self.fresh(3)
            outgoing = [row(B, 'ACATO', 10, amt='')] if single else [
                row(B, 'ACATO', 4, amt=''), row(second, 'ACATO', 6, amt='')]
            cash = [row(B, 'ACATO', amt=-500, s='')] if single else [
                row(B, 'ACATO', amt=-200, s=''), row(second, 'ACATO', amt=-300, s='')]
            upload(db, [row(A, 'ACH', amt=1500, s=''), row(A, 'Buy', 4, 70), row(A, 'Buy', 6, 120)] +
                   outgoing + cash)
            for aid in order:
                n = 4 if aid == 2 else 6
                upload(db, [row(D, 'ACATI', n, amt=''), row(D, 'ACATI', amt=n * 50, s='')], aid)
                move(db, B if aid == 2 else second, 1, aid)
            bar(db, 'VOO', [A, B, C, D], 500)
            bar(db, 'ABC', [A, B, C, D], 100)
            m = build(db, D, 100)
            self.assertEqual(m['net_worth'], 1500)
            self.assertEqual(m['history']['value'], [1500] * 4)
            self.assertEqual({x['to']: x['left_value'] for x in m['transit']}, {2: 600, 3: 900})
            self.assertTrue(all(x['status'] == 'arrived' for x in m['transit']))
            self.assertEqual({l['account_id']: l['cost'] for l in m['positions'][0]['lots']}, {2: 280, 3: 720})
            for aid, n in [(2, 4), (3, 6)]:
                upload(db, [row(D, 'Sell', n, 125)], aid)
            self.assertEqual(tax.build(db, build(db, D, 125))['income']['st'], 250)
        # A duplicate Move record cannot count the same unreceived shares or cash twice.
        db = self.fresh(2)
        upload(db, [row(A, 'ACH', amt=1100, s=''), row(A, 'Buy', 10, 100),
                    row(B, 'ACATO', 10, amt=''), row(B, 'ACATO', amt=-100, s='')])
        move(db, B, 1, 2)
        move(db, B, 1, 2)
        self.assertEqual(build(db, D, 100)['net_worth'], 1100)
        upload(db, [row(C, 'ACATI', 10, amt=''), row(C, 'ACATI', amt=100, s='')], 2)
        m = build(db, D, 100)
        self.assertEqual(m['net_worth'], 1100)
        self.assertEqual(sum(x['left_value'] for x in m['transit']), 1100)

    def test_batch_18_qualified_dividends(self):
        buy, ex, pay = '2026-03-02', '2026-03-04', '2026-03-18'
        def later(n):
            return (date.fromisoformat(buy) + timedelta(days=n)).isoformat()

        def portfolio(sale=None, preferred=False, dated=True):
            db = self.fresh()
            if preferred:
                db.x("INSERT INTO symbols(symbol,name,type) VALUES('ABC','ABC Series A Preferred Stock','EQUITY')")
            if dated:
                db.x("INSERT INTO divs VALUES('ABC',?,1,?,'nasdaq')", (ex, pay))
            trades = [row(buy, 'Buy', 100, 10), row(pay, 'CDIV', amt=100)]
            if sale:
                trades.append(row(sale, 'Sell', 100, 10))
            upload(db, trades)
            return db

        def income(db, day=D):
            return tax.build(db, build(db, day, 10))['income']

        db = portfolio('2026-03-05')
        self.assertEqual(income(db)['ordinary_div'], 100)
        tax.save(db, dict(year=2026, dividend=dict(symbol='ABC', kind='qualified')))
        self.assertEqual(income(db)['qualified'], 100)
        self.assertIn('you marked', income(db)['dividends'][0]['why'])
        db = portfolio()
        on_way = income(db, pay)['dividends'][0]
        self.assertEqual((on_way['pending'], on_way['qualified']), (100, 100))
        self.assertIn('on the way', on_way['why'])
        self.assertEqual(income(db)['qualified'], 100)
        self.assertEqual(income(db)['dividends'][0]['pending'], 0)
        tax.save(db, dict(year=2026, dividend=dict(symbol='ABC', kind='ordinary')))
        self.assertEqual(income(db)['ordinary_div'], 100)
        for limit in (60, 90):
            for n in (limit, limit + 1):
                g = income(portfolio(later(n), preferred=limit == 90))
                self.assertEqual((g['qualified'], g['ordinary_div']), (100, 0) if n > limit else (0, 100))
        # Yahoo's ex-date without a payment date: one near the payment is this one, two cannot be told apart.
        for dates, known in [((ex,), True), ((ex, '2026-02-05'), False), (('2025-12-04',), False)]:
            db = portfolio('2026-03-05', dated=False)
            for d in dates:
                db.x("INSERT INTO divs VALUES('ABC',?,1,NULL,'yahoo')", (d,))
            g = income(db)
            self.assertEqual('Ex-date unknown' in g['dividends'][0]['why'], not known)
            if known:
                self.assertEqual(g['ordinary_div'], 100)
        for sold, old in [(None, 0), ('2026-03-05', 100)]:
            g = income(portfolio(sold, dated=False))
            self.assertEqual(g['qualified'], old)
            self.assertIn('Ex-date unknown', g['dividends'][0]['why'])
        db = self.fresh()
        db.x("INSERT INTO divs VALUES('ABC',?,1,?,'nasdaq')", (ex, pay))
        # Only shares held going into the ex-date earned this dividend. A later split doubles remaining units.
        upload(db, [row('2025-08-01', 'Buy', 30, 10), row(buy, 'Buy', 70, 10),
                    row(ex, 'Sell', 50, 10), row(ex, 'Buy', 100, 10),
                    row(pay, 'CDIV', amt=100, desc=f'R/D {ex} P/D {pay} - 100 shares at 1.00')])
        db.x("INSERT INTO splits VALUES('ABC','2026-03-20',2)")
        g = income(db, pay)['dividends'][0]
        self.assertEqual((g['qualified'], g['ordinary'], g['pending']), (80, 20, 50))
        self.assertEqual(g['kind'], 'mixed')
        g = income(db)['dividends'][0]
        self.assertEqual((g['qualified'], g['ordinary'], g['pending']), (80, 20, 0))
        db = self.fresh(2)
        db.x("UPDATE accounts SET name='Twin'")
        db.x("INSERT INTO divs VALUES('ABC',?,1,?,'nasdaq')", (ex, pay))
        upload(db, [row(buy, 'Buy', 100, 10), row('2026-03-05', 'ACATO', 100, amt=''), row(pay, 'CDIV', amt=100)])
        upload(db, [row('2026-03-06', 'ACATI', 100, amt=''), row('2026-03-09', 'Sell', 60, 10)], 2)
        move(db, '2026-03-05', 1, 2)
        g = income(db)
        self.assertEqual((g['qualified'], g['ordinary_div']), (40, 60))


if __name__ == '__main__':
    try:
        unittest.main(verbosity=2)
    finally:
        s.db.c.close()
        work.cleanup()
