"""Offline tests for the fear side: a margin account in a fall, Doom, Euphoria and Buyability.
Every price, holding and amount here is made up. Run from tools/smoke.py."""
import json
import os
import random
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


def _db():
    from fin.db import DB
    return DB(os.path.join(tempfile.mkdtemp(prefix='basis-fear-'), 't.db'))


def _weekdays(start, n):
    d, out = date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _market(db, days, seed=3):
    """A made-up S&P 500, Nasdaq-100, VIX and 3-month VIX."""
    rnd, spx, ndx, vix = random.Random(seed), 1000.0, 1500.0, 18.0
    rows = []
    for d in days:
        r = rnd.gauss(0.0004, 0.011)
        spx, ndx, vix = spx * (1 + r), ndx * (1 + 1.2 * r + rnd.gauss(0, 0.004)), max(9.0, vix + 0.08 * (18 - vix) - 180 * r + rnd.gauss(0, 0.4))
        rows += [('spx', d, spx), ('ndx', d, ndx), ('vix', d, vix), ('vix3m', d, 0.6 * vix + 8 + rnd.gauss(0, 0.3))]
    db.many('INSERT OR REPLACE INTO macro_daily(series, d, value) VALUES(?,?,?)', rows)
    return [r[2] for r in rows if r[0] == 'spx']


def _put(k, s, qty=-1):
    return {'status': 'open', 'qty': qty, 'right': 'P', 'strike': k, 'underlying': 'AAA', 'underlying_price': s, 'value': 0.0}


def _call(value):
    return {'status': 'open', 'qty': 1, 'right': 'C', 'strike': 50.0, 'underlying': 'AAA', 'underlying_price': 50.0, 'value': value}


def reconcile(ok):
    """A margin account in a fall (analytics._margin): cash, a loan, sold puts and bought calls."""
    from fin import analytics

    def acct(stock, cash, options=()):
        ov = sum(o['value'] for o in options)
        return {'id': 1, 'name': 'Margin', 'positions': {'AAA': {'symbol': 'AAA', 'name': 'AAA', 'class': 'Stock', 'price': 50.0, 'value': stock}}, 'options': [{**o, 'key': f"{o['right']}{i}"} for i, o in enumerate(options)],
                'long_value': stock, 'options_value': ov, 'cash': cash, 'equity': stock + cash + ov, 'cash_confirmed': True}
    puts = {**_put(50.0, 50.0, -5), 'value': -500.0}
    mg = analytics._margin(acct(20000.0, 30000.0, [puts]), {})
    ok(mg['excess'] == 19500.0 and mg['drop_to_call'] is None and mg['stress'][0]['excess'] == 18000.0, f"$20,000 of stock, $30,000 of cash and five sold puts: no call, and $18,000 of buffer after a 10% fall ({mg['stress'][0]['excess']:.0f})")
    mg = analytics._margin(acct(100000.0, -40000.0), {})
    ok(abs(mg['drop_to_call'] - 35 / 75) < 1e-9 and [round(x['excess']) for x in mg['stress']] == [27500, 20000, 12500, 5000], 'with a loan alone the call stays where it was, a 46.7% fall')
    ok(analytics._margin(acct(1000.0, -900.0), {})['drop_to_call'] == 0.0 and analytics._margin(acct(1000.0, 0.0), {})['drop_to_call'] is None, 'already under maintenance is 0, no loan is no call')
    mg = analytics._margin(acct(100000.0, -40000.0, [{'status': 'open', 'qty': -5, 'right': 'C', 'strike': 55.0, 'underlying': 'AAA', 'underlying_price': 50.0, 'value': -3000.0}]), {})
    ok(abs(mg['drop_to_call'] - 32 / 75) < 1e-9, 'calls sold take their value off the equity, and off the fall')
    # the buffer, the call and each row of the "If the market falls" table, to the cent, with and without options
    call, both = {**_call(900.0)}, []
    want = {(1, 0): (None, 44845.67, 17500.0, 41595.67, 57345.67), (1, 1): (0.5952513846, 19345.67, 42500.0, 16095.67, 54345.67),
            (1, 2): (None, 44845.67, 18400.0, 41595.67, 57345.67), (1, 3): (0.5952513846, 19345.67, 43400.0, 16095.67, 54345.67),
            (-1, 0): (0.6201332308, 20154.33, 17500.0, 16904.33, 32654.33), (-1, 1): (0.0, -5345.67, 42500.0, -8595.67, 29654.33),
            (-1, 2): (0.6201332308, 20154.33, 18400.0, 16904.33, 32654.33), (-1, 3): (0.0, -5345.67, 43400.0, -8595.67, 29654.33)}
    for (way, k), (fall, excess, need, ex10, eq10) in want.items():
        opts = ((), (puts,), (call,), (puts, call))[k]
        mg = analytics._margin(acct(50000.0, 12345.67 * way, opts), {'AAA': 35})
        x = mg['stress']
        step = 5000.0 + (2500.0 if puts in opts else 0.0)               # what each further 10% takes: the stock, and the sold puts
        both.append((mg['drop_to_call'] is None if fall is None else abs(mg['drop_to_call'] - fall) < 1e-9) and abs(mg['excess'] - excess) < 0.01 and abs(mg['requirement'] - need) < 0.01
                    and all(abs(x[i]['excess'] - (ex10 - 3250.0 * i)) < 0.01 and abs(x[i]['equity'] - (eq10 - step * i)) < 0.01
                            and abs(x[i]['equity'] - x[i]['requirement'] - x[i]['excess']) < 0.01 for i in range(4)))
    ok(all(both) and len(both) == 8, f'the buffer, the fall to a margin call and the table at 10% to 40% down, on eight accounts ({sum(both)} right)')


def doom_small(ok):
    from fin import doom
    ok(doom._median([1, 2, 3, 4]) == 2.5 and doom._median([3, 1, 2]) == 2, 'the median of an even count is the mean of the middle two')
    # P/E: a month's reading counts from the next month on, on the price it was made from
    def month(k, v, at=None):
        return {'key': k, 'value': v, 'at': at, 'price': None, 'price_at': None}

    def live(t, v, price=None):
        at = int(datetime.fromisoformat(t + ':00+00:00').timestamp())
        return {'key': t, 'value': v, 'at': at, 'price': price, 'price_at': at}
    hist = [month(f'{y}-{m:02d}', float(k + 1)) for k, (y, m) in enumerate((y, m) for y in (2020, 2021) for m in range(1, 13))]
    days, px = ['2021-12-01', '2021-12-15', '2021-12-31', '2022-01-03', '2022-01-04'], [100.0, 110.0, 120.0, 132.0, 60.0]
    pe, ratio = doom._pe_ratio(days, px, hist)
    ok([round(x, 6) for x in pe[3:]] == [26.4, 12.0], f"December's P/E of 24 stands on December's last close, from January on ({pe[3]:.1f})")
    ok(pe[0] == 23.0 and ratio[:3] == [None] * 3 and abs(ratio[3] - 26.4 / 12.5) < 1e-9, 'and is not known in December; 24 finished months from 1 to 24 have a median of 12.5')
    ok(abs(doom._pe_ratio(days, px, hist, average=True)[0][3] - 24 * 132 / 110) < 1e-9, "the S&P 500's stands on the month's average close")
    late = int(datetime(2022, 1, 3, 23, 0, tzinfo=timezone.utc).timestamp())
    ok([round(x, 6) for x in doom._pe_ratio(days, px, hist[:-1] + [month('2021-12', 24.0, late)])[0][3:]] == [23.0, 12.0], 'a month read late counts from the day after it was read')
    seen = hist + [live('2022-01-03T16:00', 40.0, 130.0), live('2022-01-03T22:00', 50.0, 132.0)]
    pe, ratio = doom._pe_ratio(days, px, seen)
    ok(abs(pe[3] - 40 * 132 / 130) < 1e-9 and abs(pe[4] - 50 * 60 / 132) < 1e-9, 'a live reading counts that day when read before the close, else the next, on the price of its moment')
    ok(abs(pe[4] / ratio[4] - 12.5) < 1e-9 and doom._pe_ratio(days, px, seen)[0][:3] == doom._pe_ratio(days, px, hist)[0][:3], 'a reading in the running month never enters the median, nor any day before it')
    gap = hist[:-1] + [live('2021-12-15T22:00', 90.0, 110.0)]
    ok(abs(doom._pe_ratio(days, px, gap)[1][3] * 12.5 - 90 * 132 / 110) < 1e-9, "a finished month without a reading of its own counts with its last live one")


def buying(ok):
    from fin import doom

    def at(price, total=50.0, live=None, high=100.0, n=300):
        c = {'days': _weekdays('2025-01-06', n), 'spx': [90.0] * (n - 60) + [high] + [80.0] * 58 + [price], 'total': [total] * n}
        return doom.buyability(c, live)
    b = at(88.0)
    ok(abs(b['score'] - 30) < 1e-9 and b['band'] == 'Correction' and abs(b['fall'] - 0.12) < 1e-12, f"88 under a high of 100 is 30, a correction ({b['score']:.1f})")
    ok(at(100.0)['score'] == 0 and at(100.0)['band'] == 'At the highs' and at(105.0)['score'] == 0, 'at the high it is 0')
    ok(at(58.0)['score'] == 100 and at(58.0)['band'] == 'Severe crash', '58 under a high of 100 is 100')
    ok(abs(at(88.0, 82.0)['score'] - 30) < 1e-9 and at(88.0, 82.0)['fear'] and not at(88.0, 79.96)['fear'], 'Doom at 82 leaves it at 30, and only adds that fear is high too')
    t = at(77.0)['odds']['text']
    ok('after 7 of 11 falls of 20% or more' in t and 'On any day, 79% of the time.' in t and '11.0%' in t and 'small sample' not in t, 'a 23% fall reads 7 of 11')
    ok('6 of 7 falls of 30%' in at(65.0)['odds']['text'] and at(65.0)['odds']['text'].endswith('Very small sample.'), 'under ten events it says so')
    ok(at(90.01)['odds'] is None and at(90.0)['odds']['fall'] == 0.10 and at(90.0)['band'] == 'Correction' and at(90.01)['band'] == 'Small pullback',
       'the odds and the band start at a 10% fall, unrounded')
    ok([at(p)['band'] for p in (80.0, 70.0, 60.0)] == ['Bear market', 'Deep bear market', 'Severe crash'], 'each band starts on its line')
    b = at(93.7)
    ok(at(97.01)['band'] == 'At the highs' and at(97.0)['band'] == 'Small pullback' and abs(b['score'] - 15.75) < 1e-9
       and b['do'] == 'Dip buying can start. A little extra is enough.' and [st['now'] for st in b['steps']] == [False, True, False, False, False, False]
       and abs(b['steps'][2]['price'] - 90) < 1e-9 and (b['steps'][2]['up'], b['steps'][2]['n']) == (21, 27) and 'up' not in b['steps'][1],
       'each step says how hard to buy, where the next one starts and what followed falls that size')
    ok(b['steps'][3]['note'] == 'Higher a year later in 7 of 11 cases, compared with 79% of ordinary days. The typical further fall was 11%.' and sum('note' in st for st in b['steps']) == 1,
       "the 20% step spells out its own odds, under any day's")
    ok(not any(w in st['do'].lower() for st in b['steps'] for w in ('borrow', 'loan', 'margin')), 'no step says to borrow')
    ok(at(88.0, n=251) is None and doom.buyability(None) is None, 'under 252 closes it is not shown')
    last = _weekdays('2025-01-06', 301)
    ok(abs(at(88.0, live=(last[299], 80.0))['fall'] - 0.20) < 1e-12 and abs(at(88.0, live=(last[300], 70.0))['fall'] - 0.30) < 1e-12, 'a live price takes the place of the close')
    c = {'days': _weekdays('2025-01-06', 300), 'spx': [100.0] * 48 + [90.0] * 252, 'total': [50.0] * 300}
    ok(doom.buyability(c)['fall'] == 0 and abs(doom.buyability({**c, 'spx': [100.0] * 49 + [90.0] * 251})['fall'] - 0.1) < 1e-12, 'the high is over 252 closes, today included')


def _full(db, last='2014-06-30'):
    """A made-up history for every reading, from 1985 on, with the closes before 2009 in their own series."""
    n = (date.fromisoformat(last) - date(1985, 1, 2)).days * 5 // 7 + 1
    days = [d for d in _weekdays('1985-01-02', n) if d <= last]
    _market(db, days, seed=11)
    db.x("DELETE FROM macro_daily WHERE series='vix' AND d<'1990-01-02'")
    db.x("DELETE FROM macro_daily WHERE series='vix3m' AND d<'2006-07-17'")
    db.x("UPDATE macro_daily SET series=series || '_old' WHERE d<'2009-01-02'")
    rnd, rows, b = random.Random(5), [], 100.0
    for k, d in enumerate(days):
        if d >= '2009-01-02':
            b *= 1 + rnd.gauss(0.001, 0.03)
            rows += [('btc' if d >= '2013-06-03' else 'btc_old', d, b), ('fg', d, rnd.uniform(20, 80)), ('pc', d, rnd.gauss(0.7, 0.05)), ('junk', d, rnd.gauss(1.5, 0.2)),
                     ('cfg', d, rnd.uniform(10, 90)), ('cmc_fg', d, rnd.uniform(10, 90))]
    db.many('INSERT INTO macro_daily(series, d, value) VALUES(?,?,?)', rows)
    db.x('CREATE TABLE valuation(series TEXT NOT NULL, d TEXT NOT NULL, value REAL NOT NULL, PRIMARY KEY(series, d)) WITHOUT ROWID')
    db.many('INSERT INTO valuation(series, d, value) VALUES(?,?,?)',
            [(s, f'{y}-{m:02d}-01', rnd.gauss(18, 2)) for s in ('sp500_pe', 'ndx_pe') for y in range(1985, 2015) for m in range(1, 13) if f'{y}-{m:02d}-01' <= last])
    return days


def past_only(ok):
    """Doom and Euphoria rank each day only against the days before it, and closed cycles stay as stored."""
    from fin import doom, euphoria
    r = doom._ranked([5.0] * 100 + [None] + [5.0] * 152 + [5.0, 6.0, None, 4.0], 'high', 0)
    ok(r[252] is None and r[253] == 0.0 and r[254] == 100.0 and r[255] is None and r[256] == 0.0, 'a reading is ranked once it has 252 earlier ones, ties count as not beaten')
    r = doom._ranked([5.0] * 252 + [5.0, 4.0, 6.0], 'low', 0)
    ok(r[251] is None and r[252] == 0.0 and r[253] == 100.0 and r[254] == 0.0, 'the same for readings where low means fear')
    ok([doom.show(x) for x in (79.8, 79.97, 80.0, 61.3, 79.4)] == ['79.8', '79.9', '80', '61', '79'], '79.8 is shown as 79.8, never as 80')
    ok(doom.label(79.96) == 'Very fearful', 'thresholds use the unrounded score')
    db = _db()
    days = _full(db)
    c = doom.compute(db)
    u = euphoria.compute(db, c)
    ok(c['whole'] and c['days'][0] < '1986' and c['days'][c['first']] == '2010-01-01', 'the closes from before 2009 are part of the ranking, the display starts in 2010')
    i = c['first'] + 500
    ref = [v for v in c['raw']['vix'][c['i0']:i] if v is not None]
    ok(abs(c['scores']['vix'][i] - 100 * sum(v < c['raw']['vix'][i] for v in ref) / len(ref)) < 1e-9 and len(ref) > 5000, 'a day is ranked against every earlier day since 1990, and only those')
    btc = next(k for k, v in enumerate(c['scores']['btc_dd']) if v is not None)
    ok(c['btc'][0][0] == '2009-01-02' and sum(v is not None for v in c['raw']['btc_dd'][:btc]) == 252, "Bitcoin's earlier closes are part of its history, and it joins after 252 days of its fall from the high")
    ok(c['scores']['fg'][i] == 100 - c['raw']['fg'][i] and u['scores']['fg'][i] == u['raw']['fg'][i], 'readings already 0 to 100 stay as they are')
    for j in (i, len(days) - 1):
        d = days[j]
        px = {k: v for k, v in (('spx', c['spx'][j]), ('ndx', c['ndx'][j]), ('vix', c['raw']['vix'][j]))}
        ok(abs(doom._scorer(c, j)(px) - c['total'][j]) < 1e-9, f'the live reading at the close is the score of that day ({d})')
    full = doom._cycles(c)
    ok(len(full) > 5 and any(x['era'] for x in full), f"the made-up history has cycles and eras ({len(full)}, {sum(x['era'] for x in full)})")
    # cut at a month end or inside a month: nothing before it changes
    cut = _db()
    _full(cut)
    for d in ('2013-10-31', '2012-05-16', '2011-08-31'):
        for t in ('macro_daily', 'valuation'):
            cut.x(f'DELETE FROM {t} WHERE d>?', (d,))
        cut.x('DROP TABLE IF EXISTS pe_obs')
        k = doom.compute(cut)
        n = len(k['days'])
        ku = euphoria.compute(cut, k)
        a = doom._scan(k['total'], k['first'], doom.CYCLE_START, doom.CALM, doom.CALM_DAYS, doom.ERA)
        b = doom._scan(c['total'][:n], c['first'], doom.CYCLE_START, doom.CALM, doom.CALM_DAYS, doom.ERA)
        ok(k['total'] == c['total'][:n] and ku['total'] == u['total'][:n] and a == b, f'cut at {d}, every earlier score and cycle is the same')
    # the comparison panel
    at, dates = doom._panel(doom.COMPONENTS, doom.GROUPS, c)
    lo = [v for d, v in zip(c['days'], c['raw']['vix']) if '2010-01-01' <= d < '2014']
    ok(dates == {'from': '2010-01-01', 'to': '2013-12-31'} and abs(doom._refs(doom.COMPONENTS, c['raw'], c['first'], c['first'] + len(lo))['vix'][0] - min(lo)) < 1e-9
       and at(len(days) - 1) is not None, 'the panel uses one fixed set, 2010 to the end of last year, and says so')
    # storing
    rules = (doom.CYCLE_START, doom.CALM, doom.CALM_DAYS, doom.ERA)
    first = doom.summary(db)
    kept = db.q("SELECT * FROM score_cycles WHERE kind='doom' ORDER BY start")
    closed = [x for x in full if x['end'] and x['end'] < days[-1]]
    ok(first['moved'] and [(k['start'], k['peak_date'], k['ended'], bool(k['era']), k['version']) for k in kept] == [(x['start'], x['peak_date'], x['end'], x['era'], 3) for x in closed],
       'the first time, every closed cycle is stored with its class and scoring version')
    ok(not doom.summary(db)['moved'], 'that happens once')
    era = next(x for x in closed if x['era'])
    db.x("UPDATE macro_daily SET value=value*0.5 WHERE series='vix' AND d BETWEEN ? AND ?", (era['start'], era['end']))      # later data says otherwise
    fresh, again = doom._cycles(doom.compute(db)), doom.summary(db)['cycle']
    now = next(x for x in again['eras'] if x['start'] == era['start'])
    ok((now['peak'], now['peak_date'], now['version']) == (era['peak'], era['peak_date'], 3) and not any(x['start'] == era['start'] and x['peak'] == era['peak'] for x in fresh),
       'a stored era keeps its class, peak and version when the data under it changes')
    n = len(c['days'])
    tot = [50.0] * (n - 30) + [70.0] + [40.0] * 29
    db2 = _db()
    a, _ = doom._keep(db2, 'doom', c['days'][:n - 19], tot[:n - 19], c['first'], rules, True)
    ok('end' in a[-1] and not db2.q('SELECT * FROM score_cycles'), 'a cycle that ends today is not stored yet: the reading can still move')
    doom._keep(db2, 'doom', c['days'][:n - 18], tot[:n - 18], c['first'], rules, False)
    ok(not db2.q('SELECT * FROM score_cycles'), 'nothing is stored while the history is still loading')
    doom._keep(db2, 'doom', c['days'][:n - 18], tot[:n - 18], c['first'], rules, True)
    ok(len(db2.q('SELECT * FROM score_cycles')) == 1, 'the day after, it is')
    was = doom.SCORING
    try:
        doom.SCORING = 4
        a, moved = doom._keep(db2, 'doom', c['days'], tot[:n - 15] + [70.0] + [40.0] * 14, c['first'], rules, True)
    finally:
        doom.SCORING = was
    ok([x['version'] for x in a] == [3, 4] and not moved, 'a later scoring marks new cycles, and leaves the stored one alone')
    # the one rebuild: cycles stored under the scoring with the misdated P/Es
    db2.x("DELETE FROM score_cycles WHERE version=4")
    db2.x('UPDATE score_cycles SET version=2, peak=99, era=1')
    a, moved = doom._keep(db2, 'doom', c['days'][:n - 18], tot[:n - 18], c['first'], rules, False)
    ok(a[0]['score'] == 99 and not moved and db2.one('SELECT version FROM score_cycles')['version'] == 2, 'while the history is loading, cycles from the scoring before stay')
    a, moved = doom._keep(db2, 'doom', c['days'][:n - 18], tot[:n - 18], c['first'], rules, True)
    ok(moved and [(x['score'], x['version']) for x in a] == [(70.0, 3)] and db2.q('SELECT peak, version FROM score_cycles_was') == [{'peak': 99.0, 'version': 2}], 'then they are worked out again, and the old ones kept aside')
    ok(not doom._keep(db2, 'doom', c['days'][:n - 18], tot[:n - 18], c['first'], rules, True)[1] and len(db2.q('SELECT * FROM score_cycles_was')) == 1, 'that happens once')
    e = euphoria.summary(db)
    ok(e['panel']['to'] == '2013-12-31' and all(r['version'] == 3 for r in db.q("SELECT version FROM score_cycles WHERE kind='euphoria'")), 'Euphoria is ranked and stored the same way')
    # highs inside a day from the scoring before
    cur = doom._cycles(doom.compute(db))[-1]
    db.x('CREATE TABLE doom_hilo(d TEXT PRIMARY KEY, hi REAL, hi_at INTEGER, lo REAL, lo_at INTEGER, src TEXT)')
    db.x("INSERT INTO doom_hilo VALUES(?, 99.0, NULL, 50.0, NULL, 'seen')", (cur['peak_date'],))
    x = (doom.summary(db)['cycle']['current'] or [y for y in doom.summary(db)['cycle']['eras'] + doom.summary(db)['cycle']['scares']][-1])
    s = doom.summary(db)['cycle']
    hit = [y for y in [s['current']] + s['eras'] + s['scares'] if y and y.get('before')]
    ok(x is not None and len(hit) == 1 and hit[0]['before']['high'] == 99.0 and hit[0].get('high') != 99.0, 'a high read on the scoring before is kept apart from the new ones')


def backfill(ok):
    from fin import doom
    asked = []

    class Yahoo:
        def history(self, sym, start):
            asked.append((sym, start))
            return {'bars': [('1985-01-02', 10.0, 10.0), ('2008-12-31', 11.0, 11.0), ('2009-01-02', 12.0, 12.0)]}
    import io
    import urllib.request
    real, db, urls = urllib.request.urlopen, _db(), []

    def coin(req, timeout=0):
        urls.append(req.full_url)
        return io.BytesIO(json.dumps({'data': [{'time': d + 'T00:00:00.000000000Z', 'PriceUSD': p} for d, p in (('2010-07-18', '0.08'), ('2014-09-16', '464.0'), ('2014-09-17', '456.0'))]}).encode())
    urllib.request.urlopen = coin
    try:
        doom.refresh_old(db, Yahoo())
        doom.refresh_old(db, Yahoo())
    finally:
        urllib.request.urlopen = real
    ok(len(urls) == 1 and 'end_time=2014-09-17' in urls[0] and db.q("SELECT d, value FROM macro_daily WHERE series='btc_old' ORDER BY d") == [{'d': '2010-07-18', 'value': 0.08}, {'d': '2014-09-16', 'value': 464.0}],
       "Bitcoin's closes from July 2010 are read once, up to Yahoo's first")
    ok([a[0] for a in asked] == ['^GSPC', '^NDX', '^VIX', '^VIX3M'], 'the closes from before 2009 are fetched once each')
    ok(db.q("SELECT d, value FROM macro_daily WHERE series='vix_old' ORDER BY d") == [{'d': '1985-01-02', 'value': 10.0}, {'d': '2008-12-31', 'value': 11.0}], 'and stop where the kept history starts')
    db = _db()

    def closed(*a, **k):
        raise OSError('no network in tests')
    urllib.request.urlopen = closed
    try:
        asked.clear()
        doom.refresh(db, Yahoo(), log=lambda *a: None)
        ok(db.setting('doom_fresh') is None, 'a refresh with a source missing does not make the day final')
    finally:
        urllib.request.urlopen = real
    ok(('^SP500TR', '2009-01-01') in asked and db.one("SELECT value FROM macro_daily WHERE series='sptr' AND d='2009-01-02'")['value'] == 12.0, 'the S&P 500 with dividends comes in with the other closes')
    db = _db()
    _market(db, _weekdays('2009-01-02', 900))
    c = doom.compute(db)
    ok(not c['whole'] and c['total'][-1] is not None and doom.summary(db)['moved'] is False and not db.q('SELECT * FROM score_cycles'), 'without them there is a score to show, and nothing is stored')


def odds(ok):
    """What followed a reading: bought at the next close, with dividends, no overlapping windows, any day beside it."""
    from fin import doom, euphoria
    n = 2000
    days = _weekdays('2010-01-01', n)
    spx, tr = [100.0] * n, [100.0 * 1.0001 ** i for i in range(n)]
    tot = [50.0] * n
    for i in (100, 160, 300, 1000, 1500, 1990):             # first reaches of 70; 160 overlaps 100's six months, 300 its year
        tot[i] = 72.0
    spx[100], spx[101], spx[150] = 200.0, 100.0, 89.0        # the signal's own close must not count: from the next one it is an 11% fall
    spx[1127], spx[1128] = 95.0, 50.0                        # 1000: entry 1001, its window ends on 1127
    c = {'days': days, 'spx': spx, 'tr': tr, 'total': tot, 'first': 0}
    ix = doom._first_reached(c, 70)
    ok(ix == [100, 160, 300, 1000, 1500, 1990], 'a new time counts only after 40 days below the level')
    ok(doom._apart([100, 160, 226, 352], 126) == [100, 226, 352], 'an entry inside the last one\'s window is skipped, one on its last day is not')
    a, sets = doom._after(c, ix)
    ok(sets[126] == [100, 300, 1000, 1500] and sets[252] == [100, 1000, 1500] and sets[63] == [100, 300, 1000, 1500], 'each length of time keeps its own entries, and only finished ones')
    ok((a['fell10'], a['n_6m'], a['fell5']) == (1, 4, 2) and abs(a['worst_fall'] + 0.11) < 1e-9 and a['worst_date'] == days[100], 'falls count from the next close, 126 sessions on (1 of 4)')
    ok((a['up_12m'], a['n_12m']) == (3, 3) and abs(doom._ret(c, 1000, 252) - (1.0001 ** 252 - 1)) < 1e-12, 'returns are with dividends: up while the index itself is flat')
    ok(a['median_fall'] is None and a['median_12m'] is None, 'under ten events only the counts')
    any_ = doom._any_day(c)
    brute = [min(spx[i + 1:i + 128]) / spx[i + 1] - 1 for i in range(n - 127)]
    ok(any_['n_6m'] == len(brute) and any_['fell10'] == sum(x <= -0.1 for x in brute) and any_['median_fall'] is not None, 'any day is the same measure over every day')
    no = doom._after({**c, 'tr': [None] * n}, ix)[0]
    ok(no['n_12m'] == 0 and no['median_12m'] is None and no['n_6m'] == 4, 'without the index with dividends the returns are not available, never a price return in their place')
    e = doom._episodes(c, 70)
    ok(e[1]['counted'] == {'63': False, '126': False, '252': False} and e[0]['counted']['252'] and abs(e[0]['further_drop'] + 0.11) < 1e-9 and e[0]['days_to_low'] == 49, 'the list keeps the ones left out, and marks them')
    ok(e[-1]['fwd'] == {'63': None, '252': None} and not e[-1]['complete'], 'one still running has no result yet')
    tot[-1] = 72.0
    ok(doom._episodes({**c, 'total': tot[:-1] + [72.0], 'first': 1995}, 70)[-1]['further_drop'] is None, 'one reached today has no next close yet')
    ok(doom.SPTR == '^SP500TR' and 'sptr' not in doom.YAHOO, 'the index with dividends has daily closes only')
    db = _db()
    _full(db)
    db.x("INSERT INTO macro_daily(series, d, value) SELECT 'sptr', d, value * 2 FROM macro_daily WHERE series='spx'")
    d, u = doom.summary(db), euphoria.summary(db)
    ok(all(k in d['base'] for k in ('level', 'fell10', 'n_6m', 'up_12m', 'n_12m', 'any')) and d['base']['any']['n_12m'] > 500, 'the Doom page gets the counts and the same for any day')
    ok(u['any'] == d['base']['any'] and [x['level'] for x in u['levels'] if x['level'] in (60, 70, 80)] and all(x['n_6m'] <= x['count'] for x in u['levels']), 'so does the Euphoria page')


def kept_pe(ok):
    """The P/E feeds rewrite the running month and revise old ones; what a past day was scored on never moves."""
    from fin import doom, valuation
    db = _db()
    days = _full(db, '2014-02-14')
    db.x('DROP TABLE valuation')
    rnd = random.Random(8)
    old = {s: [(f'{y}-{m:02d}-01', round(rnd.gauss(18, 2), 2)) for y in range(1985, 2014) for m in range(1, 13)] for s in valuation.INDEX}
    real, clock, now = (valuation._multpl, valuation._worldperatio), valuation.time.time, [0]

    class Yahoo:
        def quotes(self, syms):
            return {s: {'regularMarketPrice': db.one('SELECT value FROM macro_daily WHERE series=? AND d=?', ({'^GSPC': 'spx', '^NDX': 'ndx'}[s], day))['value'], 'regularMarketTime': now[0]} for s in syms}

    def feed(url):
        s = 'ndx_pe' if 'worldperatio' in url else 'sp500_pe'
        cur = round(18 + 3 * rnd.random(), 2)
        return [(d, round(v + shift, 2)) for d, v in old[s]] + [(m, cur) for m in ('2014-01-01', '2014-02-01') if m <= day] + [(day, cur)]
    was, moved, shift = {}, 0, 0.0
    try:
        valuation._multpl = valuation._worldperatio = feed
        valuation.time.time = lambda: now[0]
        for k, day in enumerate(d for d in days if d >= '2014-01-02'):
            now[0] = int(datetime.fromisoformat(day + 'T22:00:00+00:00').timestamp())       # 5 PM Eastern, after the close
            shift = 0.5 * (k > 3)                                                           # and the site revises its whole history
            valuation.refresh(db, Yahoo(), log=lambda *a: None)
            c = doom.compute(db)
            i = c['days'].index(day)
            if was:
                moved += any(abs(c['total'][j] - v) > 1e-9 for j, v in was.items())
            was = {j: c['total'][j] for j in range(c['first'], i + 1)}
    finally:
        valuation._multpl, valuation._worldperatio = real
        valuation.time.time = clock
    ok(len(was) > 1000 and moved == 0, f'read once a day for six weeks, with the running month rewritten and old months revised, no past score moved ({moved} days did)')
    jan = db.q("SELECT series, value, at FROM pe_obs WHERE key='2014-01'")
    ok(len(jan) == 2 and all(r['at'] and datetime.fromtimestamp(r['at'], timezone.utc).date().isoformat() == '2014-02-03' for r in jan) and not db.q("SELECT 1 FROM pe_obs WHERE key='2014-02'"),
       'a month is kept once the site shows the next one, with the moment it was read')
    n = db.one('SELECT COUNT(*) AS n FROM pe_obs')['n']
    valuation._note(db, 'ndx_pe', [('2014-02-01', 9.0), ('2014-02-15', db.one("SELECT value FROM pe_obs WHERE series='ndx_pe' AND price_at IS NOT NULL ORDER BY at DESC LIMIT 1")['value'])], now[0] + 86400, {'regularMarketPrice': 1.0})
    ok(db.one('SELECT COUNT(*) AS n FROM pe_obs')['n'] == n, 'a reading that repeats the last one keeps its older price')
    # taking over the rows kept before
    db = _db()
    db.x('CREATE TABLE valuation(series TEXT NOT NULL, d TEXT NOT NULL, value REAL NOT NULL, PRIMARY KEY(series, d)) WITHOUT ROWID')
    db.many('INSERT INTO valuation VALUES(?,?,?)', [('ndx_pe', d, v) for d, v in (('2026-10-01', 26.0), ('2026-11-01', 28.0), ('2026-11-20', 27.0), ('2026-11-21', 27.0), ('2026-12-01', 25.0), ('2026-12-04', 24.0))])
    obs = valuation.observations(db)['ndx_pe']
    ok([(o['key'], o['value'], o['at'] is None) for o in obs] == [('2026-10', 26.0, True), ('2026-11', 28.0, True), ('2026-11-20T22:00:00Z', 27.0, False), ('2026-12-04T22:00:00Z', 24.0, False)],
       'rows from before are taken over once: finished months as history, dated ones as read that evening, the running month not at all')


def told(ok):
    """Doom notifications wait for a final closing score, and come once a cycle."""
    from fin import doom, push
    db = _db()
    push.init(db) if hasattr(push, 'init') else None
    db.x('CREATE TABLE IF NOT EXISTS push_sent(key TEXT PRIMARY KEY, at TEXT DEFAULT CURRENT_TIMESTAMP)')
    days = ['2026-06-03', '2026-06-04', '2026-06-05']

    def at(day, hhmm):                                      # Eastern, summer time
        db.set_setting('doom_fresh', int(datetime.fromisoformat(f'{day}T{hhmm}:00-04:00').timestamp()))
        return doom.final_day(db, days)
    ok(at('2026-06-05', '11:00') == '2026-06-04' and at('2026-06-05', '16:30') == '2026-06-04' and at('2026-06-05', '20:06') == '2026-06-05' and at('2026-06-06', '09:00') == '2026-06-05',
       'a day is final once every source was read that evening')
    today = date(2026, 6, 5)

    def cyc(start=None, final='2026-06-04', done=()):
        return {'current': start and {'start': start, 'path': [66.2, 71.0], 'now': 71.0}, 'final': final, 'eras': [], 'scares': [{'start': s, 'end': e, 'peak': 70.0, 'peak_date': s} for s, e in done]}
    past = [('2026-01-05', '2026-02-20')]
    ok(doom.news(db, cyc('2026-06-05', done=past), today) == [], '66 at 11:00 tells nobody')
    ok(doom.news(db, cyc(None, '2026-06-05', done=past), today) == [], 'and 63 at the close leaves nothing to take back')
    out = doom.news(db, cyc('2026-06-05', '2026-06-05', done=past), today)
    ok([k for k, _ in out] == ['doom-start:2026-06-05'] and out[0][1]['title'].endswith('score 66'), 'a final 66 is told, with the closing score that started it')
    db.x("INSERT INTO push_sent(key) VALUES('doom-start:2026-06-05')")
    ok(doom.news(db, cyc('2026-06-05', '2026-06-08', done=past), date(2026, 6, 8)) == [] and doom.news(db, cyc('2026-06-08', '2026-06-08', done=past), date(2026, 6, 8)) == [],
       'once, also when a later refresh moves its first day')
    over = past + [('2026-06-05', '2026-07-10')]
    ok(doom.news(db, cyc(None, '2026-07-09', done=over), date(2026, 7, 10)) == [] and [k for k, _ in doom.news(db, cyc(None, '2026-07-10', done=over), date(2026, 7, 10))] == ['doom-end:2026-06-05'], 'the end waits for a final close too')
    db.x("INSERT INTO push_sent(key) VALUES('doom-end:2026-06-05')")
    ok(doom.news(db, cyc(None, '2026-07-13', done=past + [('2026-06-08', '2026-07-13')]), date(2026, 7, 13)) == [], 'and comes once')
    ok([k for k, _ in doom.news(db, cyc('2026-08-03', '2026-08-03', done=over), date(2026, 8, 3))] == ['doom-start:2026-08-03'], 'the next cycle is told again')
    ok(doom.news(db, {}, today) == [], 'no summary yet, nothing to tell')


def run(ok):
    reconcile(ok)
    kept_pe(ok)
    told(ok)
    doom_small(ok)
    buying(ok)
    past_only(ok)
    backfill(ok)
    odds(ok)


if __name__ == '__main__':
    FAILS = []

    def _ok(cond, msg):
        print('ok  ' if cond else 'FAIL', msg)
        if not cond:
            FAILS.append(msg)
    run(_ok)
    print(len(FAILS), 'failed')
    sys.exit(1 if FAILS else 0)
