"""Offline checks for a company's own figures from the SEC (fin/filings.py) and the earnings history the grades use.
tools/smoke.py calls run(ok)."""
import os
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fin import filings, stock    # noqa: E402


def near(a, b, tol=1e-6):
    return a is not None and b is not None and abs(a - b) <= tol


def _row(s, e, v, filed, form='10-Q', accn='a'):
    return {**({'start': s} if s else {}), 'end': e, 'val': v, 'filed': filed, 'form': form, 'accn': accn}


def _company(years=4, q0=100.0, step=5.0, net=10.0, shares=50.0, **more):
    """A company with a calendar year whose 10-Qs give three, six and nine months, and whose 10-K gives only the year. Its
    newest quarter ended about two months ago."""
    t = date.today() - timedelta(days=60)
    y1 = t.year if t.month > 3 else t.year - 1
    last_q = max(q for q in range(1, 5) if (y1, q * 3) <= (t.year, t.month)) if y1 == t.year else 4
    ends = {1: '03-31', 2: '06-30', 3: '09-30', 4: '12-31'}
    rev, inc, sh, lv, n = [], [], [], {}, 0
    for y in range(y1 - years, y1 + 1):
        ytd_r = ytd_n = 0.0
        for q in range(1, 5):
            if y == y1 and q > last_q:
                break
            r, e = q0 + step * n, f'{y}-{ends[q]}'
            ytd_r += r
            ytd_n += net
            filed = (date.fromisoformat(e) + timedelta(days=35)).isoformat()
            form = '10-K' if q == 4 else '10-Q'
            rev.append(_row(f'{y}-01-01', e, ytd_r, filed, form))
            inc.append(_row(f'{y}-01-01', e, ytd_n, filed, form))
            sh.append(_row(f'{y}-01-01' if q in (1, 4) else f'{y}-{["", "", "04", "07"][q]}-01', e, shares, filed, form))
            lv[e] = filed
            n += 1
    m = lambda rows: {'units': {'USD': rows}}
    level = lambda v: m([_row(None, e, v, f) for e, f in lv.items()])
    tags = {'Revenues': m(rev), 'NetIncomeLoss': m(inc), 'WeightedAverageNumberOfDilutedSharesOutstanding': {'units': {'shares': sh}},
            'StockholdersEquity': level(400.0), 'Assets': level(900.0), 'CashAndCashEquivalentsAtCarryingValue': level(120.0)}
    for k, share in more.items():                            # other lines, as a share of revenue
        tags[k] = m([{**r, 'val': r['val'] * share} for r in rev])
    return {'facts': {'us-gaap': tags, 'dei': {}}}


def _facts(ok):
    raw = _company()
    f = filings.read_facts(raw)
    q = f['q']['revenue']
    ok(all(near(b - a, 5) for a, b in zip(list(q.values()), list(q.values())[1:])) and len(q) >= 16,
       f'filings: quarters come out of three, six, nine and twelve month figures, the fourth included ({len(q)} quarters)')
    # a later filing restates a quarter: the page uses the new figure, the history the one first given
    rows = raw['facts']['us-gaap']['NetIncomeLoss']['units']['USD']
    old = next(r for r in rows if r['end'].endswith('03-31') and r['end'] < f'{date.today().year - 1}')
    rows.append({**old, 'val': 25.0, 'filed': (date.fromisoformat(old['filed']) + timedelta(days=365)).isoformat()})
    g = filings.read_facts(raw)
    ok(g['q']['net'][old['end']] == 25.0 and g['first']['net']['q'][old['end']][0] == 10.0, 'filings: a restated quarter shows as restated, and the history keeps what was first reported')
    h = filings.history({'facts': f})
    e, known, eps, rps = h[-1]
    ok(near(eps, 40 / 50) and known == (date.fromisoformat(e) + timedelta(days=35)).isoformat() and rps > eps, f'filings: twelve months of earnings a share, known from the day they were filed (${eps:.2f})')
    # a 10-for-1 split after the last filing: every past figure is in today's shares
    s = filings.history({'facts': f}, [((date.today() - timedelta(days=5)).isoformat(), 10.0)])
    ok(near(s[0][2], h[0][2] / 10) and near(s[-1][2], eps / 10), 'filings: a split after a filing puts its earnings a share into today’s shares')
    mid = h[len(h) // 2][1]
    s = filings.history({'facts': f}, [(mid, 10.0)])
    ok(len(s) >= 2 and near(s[-1][2], eps), 'filings: figures filed after a split are left as they are')
    # days are kept: nothing is known before it was filed
    ln = stock.Line([(a, c, b) for a, b, c, _ in h])
    day = date.fromisoformat(h[-1][1])
    ok(ln.at(day.isoformat()) == h[-1][2] and ln.at((day - timedelta(days=1)).isoformat()) == h[-2][2] and ln.quarterly((date.today() - timedelta(days=3 * 366)).isoformat()),
       'filings: the P/E of a day uses the figure filed by that day')
    ok(not stock.Line([(f'{y}-12-31', 1.0) for y in range(2020, 2026)]).quarterly('2022-01-01'), 'stock grades: yearly figures alone are not graded against their own past')


def _coins(ok):
    raw = _company()
    g = raw['facts']['us-gaap']
    e = max(r['end'] for r in g['Assets']['units']['USD'])
    one = lambda v, unit='USD': {'units': {unit: [_row(None, e, v, e)]}}
    g.update(CryptoAssetNumberOfUnits=one(500, 'Bitcoin'), PreferredStockValue=one(0), Liabilities=one(500.0), ConvertibleLongTermNotesPayable=one(80.0),
             CommonStockSharesOutstanding=one(50.0, 'shares'))
    t = filings.treasury({'facts': filings.read_facts(raw)})
    ok(t == {'held': 500, 'shares': 50.0, 'debt': 80.0, 'preferred': 0, 'cash': 120.0, 'as_of': e, 'preferred_none': True}, 'bitcoin companies: coins, shares, debt and cash come from one filing, on one date')
    g['Liabilities'] = one(300.0)                            # 900 of assets, 300 owed, 400 of equity: 200 sits in between
    ok(filings.treasury({'facts': filings.read_facts(raw)})['preferred_none'] is False, 'bitcoin companies: preferred stock under a name of its own is not read as none')
    ok(filings.treasury({'facts': filings.read_facts(raw)}, [(date.today().isoformat(), 10.0)])['shares'] == 500.0, 'bitcoin companies: a split since the filing is in the share count')
    ok(filings.treasury({'facts': filings.read_facts(_company())}) is None, 'bitcoin companies: a company that names no coins has none')


def _kept(ok):
    """A blank answer from Yahoo never replaces a figure."""
    class Y:
        def __init__(self, res):
            self.res = res

        def _get(self, url):
            return {'timeseries': {'result': [{'meta': {'type': [k]}, k: [{'asOfDate': d, 'reportedValue': {'raw': v}, 'currencyCode': 'USD'} for d, v in vs]} for k, vs in self.res.items()]}}
    old = {'quarterlyDilutedEPS': [['2031-03-31', 1.0], ['2031-06-30', 1.1]], 'quarterlyNetIncome': [['2031-06-30', 9.0]], 'currency': 'USD'}
    new = stock._fin(Y({'quarterlyDilutedEPS': [], 'quarterlyNetIncome': [('2031-09-30', 12.0)], 'quarterlyOperatingRevenue': [('2031-09-30', 80.0)]}), 'ACME', old)
    ok([v for _, v in new['quarterlyDilutedEPS']] == [1.0, 1.1] and [v for _, v in new['quarterlyNetIncome']] == [9.0, 12.0] and new['quarterlyTotalRevenue'] == [('2031-09-30', 80.0)],
       'stock data: a series Yahoo stops sending is kept, new quarters are added, and sales come under their other name')
    ok(stock._fin(Y({}), 'ACME', old) == old, 'stock data: an empty answer changes nothing')
    s = stock._in_price_currency({'market_cap': 1000.0, 'revenue': 3000.0, 'fcf': 300.0, 'cash': 600.0, 'debt': 0.0, 'ps': .33, 'pb': 2}, .1, 10.0)
    ok(near(s['ps'], 1000 / 300) and near(s['fcf'], 30) and s['pb'] is None and near(s['ev'], 940), 'foreign companies: figures are converted before they meet a dollar price')
    s = stock._in_price_currency({'market_cap': 1000.0, 'revenue': 3000.0, 'fcf': 300.0}, None, 10.0)
    ok(s['ps'] is None and s['fcf'] is None, 'foreign companies: without a rate there is no ratio')


def run(ok):
    for part in (_facts, _coins, _kept):
        try:
            part(ok)
        except Exception as e:
            import traceback
            ok(False, f'{part.__name__}: {type(e).__name__} {e} ' + traceback.format_exc().strip().splitlines()[-3].strip())


if __name__ == '__main__':
    bad = []

    def say(cond, what):
        print(('ok   ' if cond else 'FAIL ') + what)
        if not cond:
            bad.append(what)
    run(say)
    print(f'{len(bad)} failed')
    sys.exit(bool(bad))
