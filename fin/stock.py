"""Stock Analysis: any stock, fund or coin, read with the yardsticks the rest of Basis uses. Everything comes from Yahoo
and the SEC (no keys) and from the Doom and Euphoria cycles this app already keeps (fin/doom.py, fin/euphoria.py).

For one symbol:
- Performance against VOO and against the M2 money supply, from 1 month to 10 years, dividends included (Yahoo's
  adjusted closes). A year or more is shown per year.
- Valuation: forward P/E (price over next fiscal year's expected earnings), trailing P/E, PEG, price/sales,
  EV/EBITDA, price/free cash flow, and the P/E now against its own last three years.
- Every era of doom since 2010 (a doom cycle that peaked at 80 or higher): how far it fell, from its highest close
  in the three months before the cycle began up to the doom peak (its high before the era), to its lowest close
  before the cycle ended; its P/E (price/sales without earnings) at that low; and its highest close inside the euphoria
  cycles (euphoria score 70 or higher, finished ones only) that began after that low and before the next era of doom,
  against that low and against its high before the era. Until the next era of doom begins that climb isn't over, so it is
  shown and not counted.
- Every euphoria cycle: its highest close in the cycle, its P/E there, and how far it fell after.
- Earnings and sales "of the time": the last twelve-month figure anyone could have known by then. For a company that files
  with the SEC, as first reported, from the day it was filed, back to about 2009 and in today's shares. For the rest,
  Yahoo's few years, taken as known REPORT_LAG days after the period ends (an estimate). These rebuilt P/Es describe the
  past; they are not a tested record.

Its recent high, measured the way an era measures it: its highest close since three months before the doom cycle
that is on began (the last three months when none is on).
Doom-era value (past crash prices), what it would cost if it fell the way it has in eras of doom: the average of the
methods with enough eras behind them, (a) its recent high less its median fall in past eras (3 eras or more) and (b) its
median P/E at past era lows times its earnings now (2 or more; price/sales and its sales now when it has no earnings). A
method with fewer is shown with its count and left out; with none there is no value. While an era of doom is on, the
lower of that value and its lowest close since its high is shown beside it, and never graded.
Euphoria target (past euphoric peaks), what it would cost in the next euphoric market: the same average of (a) its recent
high moved by its median peak in the euphoria after each past era, against its high before that era, and (b) its median
P/E at its highs in finished euphoria cycles times its earnings now (price/sales and sales now without earnings).
Earnings now on both sides: the P/Es of the past are on reported earnings, so they are not put on analysts' forward
estimates.
A P/E over 300 or a price/sales over 100 (almost no earnings or sales at the time) is left out of the medians, and the
reading is not used at all when a third or more of its values are that high (a company valued on something else).

Grades A to F as on the Analysis page; GRADES has every cut, and the overall grade is their average when at least
MIN_CHECKS of the ten can be graded. With fewer there is no letter anywhere: the evidence is too thin.

Data kept: Yahoo quoteSummary (kind 'stock', 12 hours), fundamentals timeseries (kind 'fin', 6 days) and news (kind
'news', 2 hours) in the fundamentals table; daily closes since mid-2009 in stock_daily (new bars every 6 hours, all of
it again weekly or after a split or dividend, since those change the adjusted closes).
"""
import bisect
import math
import re
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone

from . import filings, fx, market
from .db import _cached, _put

MODULES = ('price,summaryDetail,defaultKeyStatistics,financialData,earningsTrend,earningsHistory,recommendationTrend,'
           'upgradeDowngradeHistory,calendarEvents,assetProfile,majorHoldersBreakdown,fundProfile,insiderTransactions')
SERIES = ('TotalRevenue', 'OperatingRevenue', 'GrossProfit', 'OperatingExpense', 'OperatingIncome', 'PretaxIncome', 'TaxProvision', 'NetIncome',
          'DilutedEPS', 'FreeCashFlow', 'OperatingCashFlow', 'CapitalExpenditure', 'StockBasedCompensation', 'ReconciledDepreciation', 'InterestExpense',
          'NetInterestIncome', 'RepurchaseOfCapitalStock', 'CashDividendsPaid', 'DilutedAverageShares', 'OrdinarySharesNumber', 'TotalDebt',
          'CurrentDebt', 'CashAndCashEquivalents', 'CashCashEquivalentsAndShortTermInvestments', 'Inventory', 'AccountsReceivable', 'CurrentAssets',
          'CurrentLiabilities', 'TotalAssets', 'StockholdersEquity', 'PreferredStock', 'TangibleBookValue', 'InvestedCapital')
FIN_V = 2                       # raise it when SERIES changes: what is kept is then read again at once
HISTORY_FROM = '2009-06-01'
AGES = {'stock': 12 * 3600, 'fin': 6 * 86400, 'news': 2 * 3600}
PERIODS = [('1m', '1 month', 30), ('3m', '3 months', 91), ('6m', '6 months', 182), ('ytd', 'This year', None),
           ('1y', '1 year', 365), ('3y', '3 years', 1095), ('5y', '5 years', 1826), ('10y', '10 years', 3652)]
AGREE = 0.35            # a history of earnings or sales is used only if its newest point is this close to Yahoo's own
MAX_PE, MAX_PS = 300, 100
REPORT_LAG = 40         # days after a period ends before its figures count as known (an estimate)
METHOD_MIN = {'fall': 3, 'over': 3, 'pe': 2, 'ps': 2}       # eras behind a method before it counts
MIN_CHECKS = 5          # of the ten checks below, before there is an overall grade

# key, label, rule (shown in the app), cuts for A, B, C, D (F past the last), lower is better
GRADES = [
    ('vs_voo', 'Return vs VOO', 'Yearly return minus VOO\'s over the last 3 years (since it listed if that is 1 to 3 '
     'years): A at +5 points or better, B 0 to +5, C -5 to 0, D -10 to -5, F below -10.', [0.05, 0, -0.05, -0.10], False),
    ('vs_m2', 'Return vs M2', 'Yearly return minus the yearly growth of the M2 money supply over the same years: A at '
     '+10 points or better, B +5 to +10, C 0 to +5, D -5 to 0, F below -5. Under M2 loses to new money.',
     [0.10, 0.05, 0, -0.05], False),
    ('fpe', 'Forward P/E', 'Price over next fiscal year\'s expected earnings: A under 15, B 15 to 20, C 20 to 28, '
     'D 28 to 40, F over 40 or no expected profit.', [15, 20, 28, 40], True),
    ('peg', 'Growth for the price', 'Forward P/E over next year\'s expected earnings growth in percent (growth capped '
     'at 50%): A under 0.75, B 0.75 to 1.25, C 1.25 to 2, D 2 to 3, F over 3. Growth of 2% or less fails.', [0.75, 1.25, 2, 3], True),
    ('own', 'Value vs its past', 'P/E now (price/sales without earnings) against its median of the last 3 years: '
     'A 30% or more under, B 10 to 30% under, C within 10%, D 10 to 30% over, F 30% or more over.',
     [-0.30, -0.10, 0.10, 0.30], True),
    ('doom', 'Doom-era value', 'Price against its doom-era value: A at or under it, B up to 15% over, C 15 to 30%, '
     'D 30 to 50%, F more than 50% over.', [0, 0.15, 0.30, 0.50], True),
    ('euphoria', 'Euphoria upside', 'Room to its euphoria target: A 100% or more, B 50 to 100%, C 25 to 50%, '
     'D 0 to 25%, F already above it.', [1.0, 0.5, 0.25, 0], False),
    ('growth', 'Growth', 'Next fiscal year\'s expected earnings growth (sales growth when this year\'s earnings are known and '
     'not positive): A 30% or more, B 15 to 30%, C 5 to 15%, D 0 to 5%, F shrinking.', [0.30, 0.15, 0.05, 0], False),
    ('analysts', 'Analysts', 'Mean analyst rating from 1 (strong buy) to 5 (sell), 3 or more analysts: A 1.5 or '
     'better, B to 2.0, C to 2.5, D to 3.0, F worse.', [1.5, 2.0, 2.5, 3.0], True),
    ('insiders', 'Insiders', 'The company\'s own insiders buying shares on the open market in the last 6 months: B. Only graded '
     'when they did.', [2, 1, 0, -1], False),
]
INSIDER_DAYS = 180
POINTS = {'A': 4, 'B': 3, 'C': 2, 'D': 1, 'F': 0}


def _raw(x):
    return x.get('raw') if isinstance(x, dict) else x


def init(db):
    db.x('CREATE TABLE IF NOT EXISTS stock_daily(symbol TEXT NOT NULL, d TEXT NOT NULL, close REAL NOT NULL, adj REAL, '
         'PRIMARY KEY(symbol, d)) WITHOUT ROWID')


# ---- fetching -------------------------------------------------------------------------------------------------
def _summary(yahoo, sym):
    d = yahoo._with_crumb(f'https://query2.finance.yahoo.com/v10/finance/quoteSummary/{urllib.parse.quote(sym)}?modules={MODULES}')
    r = ((d.get('quoteSummary') or {}).get('result') or [None])[0]
    if not r:
        return None
    pr, sd, ks, fd, ap, fp = (r.get(k) or {} for k in ('price', 'summaryDetail', 'defaultKeyStatistics', 'financialData',
                                                         'assetProfile', 'fundProfile'))
    g = lambda mod, k: _raw(mod.get(k))
    trend = {}
    for t in (r.get('earningsTrend') or {}).get('trend') or []:
        ee, re_, et, rv = (t.get(k) or {} for k in ('earningsEstimate', 'revenueEstimate', 'epsTrend', 'epsRevisions'))
        trend[t.get('period')] = {'end': t.get('endDate'), 'growth': _raw(t.get('growth')),
                                  'eps': _raw(ee.get('avg')), 'eps_low': _raw(ee.get('low')), 'eps_high': _raw(ee.get('high')),
                                  'eps_n': _raw(ee.get('numberOfAnalysts')), 'eps_year_ago': _raw(ee.get('yearAgoEps')),
                                  'rev': _raw(re_.get('avg')), 'rev_growth': _raw(re_.get('growth')), 'rev_low': _raw(re_.get('low')),
                                  'rev_high': _raw(re_.get('high')), 'rev_n': _raw(re_.get('numberOfAnalysts')),
                                  'rev_cur': re_.get('revenueCurrency'), 'eps_cur': ee.get('earningsCurrency'),
                                  'eps_90d': _raw(et.get('90daysAgo')), 'eps_30d': _raw(et.get('30daysAgo')),
                                  'up_30d': _raw(rv.get('upLast30days')), 'down_30d': _raw(rv.get('downLast30days'))}
    surprises = []
    for e in (r.get('earningsHistory') or {}).get('history') or []:
        q = _raw(e.get('quarter'))
        surprises.append({'quarter': datetime.fromtimestamp(q, timezone.utc).date().isoformat() if q else None,
                          'actual': _raw(e.get('epsActual')), 'estimate': _raw(e.get('epsEstimate')),
                          'surprise': _raw(e.get('surprisePercent'))})
    rec = {t.get('period'): {k: t.get(k) or 0 for k in ('strongBuy', 'buy', 'hold', 'sell', 'strongSell')}
           for t in (r.get('recommendationTrend') or {}).get('trend') or []}
    cutoff, ups, downs, grades = time.time() - 90 * 86400, 0, 0, []
    for u in (r.get('upgradeDowngradeHistory') or {}).get('history') or []:
        when = u.get('epochGradeDate') or 0
        if when >= cutoff:
            ups += u.get('action') == 'up'
            downs += u.get('action') == 'down'
        if len(grades) < 8:
            grades.append({'d': datetime.fromtimestamp(when, timezone.utc).date().isoformat() if when else None, 'firm': u.get('firm'),
                           'action': u.get('action'), 'from': u.get('fromGrade'), 'to': u.get('toGrade')})
    insiders = []
    for t in (r.get('insiderTransactions') or {}).get('transactions') or []:
        when, text = _raw(t.get('startDate')), t.get('transactionText') or ''
        if not when:
            continue
        m = re.search(r'at price ([\d,.]+) per share', text)
        insiders.append({'d': datetime.fromtimestamp(when, timezone.utc).date().isoformat(), 'name': (t.get('filerName') or '').title(),
                         'role': t.get('filerRelation'), 'text': text[:120], 'shares': _raw(t.get('shares')), 'value': _raw(t.get('value')),
                         'price': float(m.group(1).replace(',', '')) if m else None, 'own': t.get('ownership'),
                         'kind': 'buy' if text.startswith(('Purchase', 'Buy')) else 'sell' if text.startswith('Sale') else 'other'})
    cal = (r.get('calendarEvents') or {})
    ed = [_raw(x) for x in (cal.get('earnings') or {}).get('earningsDate') or [] if _raw(x)]
    mh = r.get('majorHoldersBreakdown') or {}
    return {
        'name': pr.get('longName') or pr.get('shortName'), 'short_name': pr.get('shortName'), 'type': pr.get('quoteType'),
        'exchange': pr.get('exchangeName'), 'currency': pr.get('currency'), 'fin_currency': fd.get('financialCurrency'), 'price': g(pr, 'regularMarketPrice'),
        'market_cap': g(pr, 'marketCap') or g(sd, 'marketCap'), 'sector': ap.get('sectorDisp') or ap.get('sector'),
        'industry': ap.get('industryDisp') or ap.get('industry'), 'country': ap.get('country'),
        'employees': ap.get('fullTimeEmployees'), 'website': ap.get('website'),
        'summary': (ap.get('longBusinessSummary') or '')[:1600], 'category': fp.get('categoryName'), 'family': fp.get('family'),
        'expense_ratio': g(fp.get('feesExpensesInvestment') or {}, 'annualReportExpenseRatio'),
        'pe': g(sd, 'trailingPE'), 'fpe': g(sd, 'forwardPE') or g(ks, 'forwardPE'), 'peg': g(ks, 'pegRatio'),
        'ps': g(sd, 'priceToSalesTrailing12Months'), 'pb': g(ks, 'priceToBook'), 'ev': g(ks, 'enterpriseValue'),
        'ev_ebitda': g(ks, 'enterpriseToEbitda'), 'ev_rev': g(ks, 'enterpriseToRevenue'),
        'eps': g(ks, 'trailingEps'), 'feps': g(ks, 'forwardEps'), 'beta': g(sd, 'beta') or g(ks, 'beta'),
        'div_yield': g(sd, 'dividendYield'), 'payout': g(sd, 'payoutRatio'), 'high52': g(sd, 'fiftyTwoWeekHigh'),
        'low52': g(sd, 'fiftyTwoWeekLow'), 'ath': g(sd, 'allTimeHigh'), 'ma50': g(sd, 'fiftyDayAverage'),
        'ma200': g(sd, 'twoHundredDayAverage'), 'shares': g(ks, 'sharesOutstanding'),
        'short_float': g(ks, 'shortPercentOfFloat'), 'short_shares': g(ks, 'sharesShort'),
        'short_prior': g(ks, 'sharesShortPriorMonth'), 'insiders': g(mh, 'insidersPercentHeld') or g(ks, 'heldPercentInsiders'),
        'institutions': g(mh, 'institutionsPercentHeld') or g(ks, 'heldPercentInstitutions'),
        'target': g(fd, 'targetMeanPrice'), 'target_median': g(fd, 'targetMedianPrice'), 'target_high': g(fd, 'targetHighPrice'),
        'target_low': g(fd, 'targetLowPrice'), 'rec_mean': g(fd, 'recommendationMean'), 'rec_key': fd.get('recommendationKey'),
        'analysts': g(fd, 'numberOfAnalystOpinions'), 'cash': g(fd, 'totalCash'), 'debt': g(fd, 'totalDebt'),
        'revenue': g(fd, 'totalRevenue'), 'rps': g(fd, 'revenuePerShare'), 'debt_equity': g(fd, 'debtToEquity'),
        'current_ratio': g(fd, 'currentRatio'), 'roe': g(fd, 'returnOnEquity'), 'gross_margin': g(fd, 'grossMargins'),
        'op_margin': g(fd, 'operatingMargins'), 'net_margin': g(fd, 'profitMargins'), 'fcf': g(fd, 'freeCashflow'),
        'ocf': g(fd, 'operatingCashflow'), 'rev_growth': g(fd, 'revenueGrowth'), 'earn_growth': g(fd, 'earningsGrowth'),
        'trend': trend, 'surprises': surprises, 'rec': rec, 'insider_trades': insiders[:60], 'ups_90d': ups, 'downs_90d': downs, 'grades': grades,
        'earnings_date': market.eastern(ed[0]).date().isoformat() if ed else None,
        'earnings_estimated': bool((cal.get('earnings') or {}).get('isEarningsDateEstimate')),
        'fiscal_year_end': g(ks, 'lastFiscalYearEnd'), 'last_split': ks.get('lastSplitFactor'),
    }


def _fin(yahoo, sym, old=None):
    """The reported figures, a series at a time, laid over what was kept: Yahoo drops whole series now and then (sales and
    earnings a share in December 2026), and an empty answer never replaces a figure."""
    types = ','.join(p + s for p in ('annual', 'quarterly') for s in SERIES)
    d = yahoo._get(f'https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{urllib.parse.quote(sym)}'
                   f'?type={types}&period1={int(time.time()) - 6 * 366 * 86400}&period2={int(time.time())}')
    out = {}
    for res in (d.get('timeseries') or {}).get('result') or []:
        typ = ((res.get('meta') or {}).get('type') or [None])[0]
        vals = [(v['asOfDate'], v['reportedValue']['raw']) for v in res.get(typ) or [] if v and v.get('reportedValue')]
        if vals:
            out[typ] = sorted(vals)
            out['currency'] = next((v['currencyCode'] for v in reversed(res[typ]) if v and v.get('currencyCode')), None) or out.get('currency')
    if not out:
        return old
    for p in ('annual', 'quarterly'):                        # total revenue under its other name
        if not out.get(p + 'TotalRevenue') and out.get(p + 'OperatingRevenue'):
            out[p + 'TotalRevenue'] = out[p + 'OperatingRevenue']
    for k, vals in (old or {}).items():
        if isinstance(vals, list) and (old.get('currency') or out.get('currency')) == out.get('currency'):
            out[k] = sorted({**{d: v for d, v in vals}, **{d: v for d, v in out.get(k) or []}}.items())
    return {**out, 'v': FIN_V}


def _news(yahoo, sym):
    d = yahoo._get(f'https://query1.finance.yahoo.com/v1/finance/search?q={urllib.parse.quote(sym)}&quotesCount=0&newsCount=12')
    out = []
    for n in d.get('news') or []:
        if n.get('title') and str(n.get('link', '')).startswith('https://'):
            out.append({'title': n['title'][:240], 'publisher': (n.get('publisher') or '')[:80], 'link': n['link'],
                        'at': n.get('providerPublishTime'), 'related': (n.get('relatedTickers') or [])[:8]})
    return out


def _daily(db, yahoo, sym, log=print):
    """Daily closes since mid-2009 into stock_daily. Returns True when new bars came in."""
    meta, at = _cached(db, sym, 'daily')
    meta = meta or {}
    old = bool(meta.get('last')) and 'splits' not in meta          # kept by a version that did not note the splits: read now
    if at and not old and (datetime.now() - datetime.fromisoformat(at)).total_seconds() < 6 * 3600:
        return False
    full = old or not meta.get('last') or time.time() - (meta.get('full') or 0) > 7 * 86400
    start = HISTORY_FROM if full else (date.fromisoformat(meta['last']) - timedelta(days=10)).isoformat()
    try:
        h = yahoo.history(sym, start)
    except Exception as e:
        log(f'stock daily {sym}: {str(e)[:120]}')
        _put(db, sym, 'daily', meta)                     # try again in 6 hours
        return False
    events = max([d for d, _ in h['splits']] + [d for d, _ in h['divs']], default='')
    if not full and events > (meta.get('events') or ''):
        full = True                                      # a split or dividend changes every adjusted close before it
        try:
            h = yahoo.history(sym, HISTORY_FROM)
        except Exception as e:
            log(f'stock daily {sym}: {str(e)[:120]}')
            _put(db, sym, 'daily', meta)
            return False
        events = max([d for d, _ in h['splits']] + [d for d, _ in h['divs']], default='')
    rows = [(sym, d, c, a) for d, c, a in h['bars'] if c]
    with db.tx() as c:
        if full:
            c.execute('DELETE FROM stock_daily WHERE symbol=?', (sym,))
        c.executemany('INSERT OR REPLACE INTO stock_daily(symbol, d, close, adj) VALUES(?,?,?,?)', rows)
    last = rows[-1][1] if rows else meta.get('last')
    _put(db, sym, 'daily', {**meta, 'last': last, 'full': time.time() if full else meta.get('full'),
                            'events': max(events, meta.get('events') or ''), 'splits': h['splits'] if full else meta['splits'], 'type': h.get('type') or meta.get('type'),
                            'name': h.get('name') or meta.get('name')})
    return bool(rows)


def refresh(db, yahoo, sym, log=print, news=True):
    """Fetch whatever is stale for one symbol from Yahoo. Returns True when something new came in."""
    init(db)
    new = _daily(db, yahoo, sym, log)
    now = datetime.now()
    for kind, age in AGES.items():
        if kind == 'news' and not news:
            continue
        old, at = _cached(db, sym, kind)
        shape = kind == 'stock' and old and 'fin_currency' not in old or kind == 'fin' and (old or {}).get('v') != FIN_V
        if at and (now - datetime.fromisoformat(at)).total_seconds() < age and not shape:
            continue
        try:
            data = (_summary(yahoo, sym) if kind == 'stock' else _fin(yahoo, sym, old) if kind == 'fin' else _news(yahoo, sym)) or old
        except Exception as e:
            log(f'stock {kind} {sym}: {str(e)[:120]}')
            data = old                                   # keep what we had; try again after the usual wait
        _put(db, sym, kind, data)
        new = True
    # a company that reports in another currency: the rate, before any of its figures meets the price
    s = _cached(db, sym, 'stock')[0] or {}
    curs = [s.get('fin_currency'), s.get('currency')]
    curs.extend(t.get(k) for t in (s.get('trend') or {}).values() for k in ('rev_cur', 'eps_cur'))
    curs = {fx.code(c) for c in curs if c and fx.foreign(c) and not fx.rate_on(db, c, back=1)}
    if curs:
        fx.fetch_now(yahoo, db, curs)
    return new


def refresh_filings(db, sym, log=print):
    """The company's own filings (fin/filings.py), for a stock only: a fund's or a coin's are of no use here."""
    if '-USD' in sym or '^' in sym or '=' in sym or ((_cached(db, sym, 'stock')[0] or {}).get('type') or 'EQUITY') != 'EQUITY':
        return None
    return filings.state(db, sym, log)


def fetched(db, sym):
    _, at = _cached(db, sym, 'daily')
    return at is not None


def daily(db, sym):
    rows = db.tuples('SELECT d, close, adj FROM stock_daily WHERE symbol=? ORDER BY d', (sym,))
    return [r[0] for r in rows], [r[1] for r in rows], [r[2] or r[1] for r in rows]


# ---- earnings and sales of the time ---------------------------------------------------------------------------
def _ttm(fin, name):
    """Twelve-month totals over time: each fiscal year at its end, and each run of four quarters at its last."""
    pts = dict(fin.get('annual' + name) or [])
    q = fin.get('quarterly' + name) or []
    for i in range(3, len(q)):
        if (date.fromisoformat(q[i][0]) - date.fromisoformat(q[i - 3][0])).days <= 300:
            pts[q[i][0]] = sum(v for _, v in q[i - 3:i + 1])
    return sorted(pts.items())


def _levels(fin, name):
    pts = dict(fin.get('annual' + name) or [])
    pts.update(dict(fin.get('quarterly' + name) or []))
    return sorted(pts.items())


class Line:
    """A reported figure on any day: the last one known by then, `lag` days after its period ended, or from the day it was
    filed when points are (period end, value, day filed). Nothing before the first is known, and nothing in between is
    guessed."""

    def __init__(self, points, lag=REPORT_LAG):
        points = [x for x in points if x[1] is not None]
        self.ends = [x[0] for x in points]
        self.p = [(date.fromisoformat(x[0]).toordinal(), x[1]) for x in points]
        self.t = [date.fromisoformat(x[2]).toordinal() if len(x) > 2 else t + lag for x, (t, _) in zip(points, self.p)]
        self.filed = bool(points) and len(points[0]) > 2
        for i in range(1, len(self.t)):                      # a late filing can't be known before the one that followed it
            self.t[i] = max(self.t[i], self.t[i - 1])

    def quarterly(self, since):
        """Whether every quarter since a day has its own twelve-month figure, so that a comparison over time is fair."""
        near = [e for e in self.ends if e >= since]
        return len(near) >= 10 and all((date.fromisoformat(b) - date.fromisoformat(a)).days <= 130 for a, b in zip(near, near[1:]))

    def __bool__(self):
        return bool(self.p)

    def at(self, d):
        i = bisect.bisect_right(self.t, date.fromisoformat(d).toordinal()) - 1
        return self.p[i][1] if i >= 0 else None

    def last(self):
        return self.p[-1][1] if self.p else None


def _agrees(a, b):
    return a is not None and b is not None and a * b > 0 and abs(a / b - 1) <= AGREE


def _per_share(fin, summ, sec=None, splits=(), foreign=False):
    """(earnings per share line, sales per share line), each kept only when its newest point agrees with Yahoo's. From the
    SEC's filings when they are current, on the days they were filed; else from Yahoo's few years."""
    if foreign:                                              # figures in another currency, for another number of shares
        return Line([]), Line([])
    own = filings.history(sec, splits)
    if own and own[-1][0] >= (market.today() - timedelta(days=230)).isoformat():
        e, r = own[-1][2], own[-1][3]
        eps = Line([(d, v, k) for d, k, v, _ in own]) if summ.get('eps') is None or _agrees(e, summ['eps']) else None
        rps = Line([(d, v, k) for d, k, _, v in own]) if r and (summ.get('rps') is None or _agrees(r, summ['rps'])) else None
        if eps and rps:
            return eps, rps
        if eps or rps:
            a, b = _per_share(fin, summ)
            return eps or a, rps or b
    eps = _ttm(fin, 'DilutedEPS')
    if eps and summ.get('eps') is not None and not _agrees(eps[-1][1], summ['eps']):
        eps = []
    rev, shares = _ttm(fin, 'TotalRevenue'), Line(_levels(fin, 'DilutedAverageShares'), lag=0)      # the same report's share count
    rps = []
    for d, v in rev:
        s = shares.at(d)
        if s and s > 0:
            rps.append((d, v / s))
    sh = [v for _, v in _levels(fin, 'DilutedAverageShares')]
    jumpy = any(b / a > 5 or b / a < 0.2 for a, b in zip(sh, sh[1:]) if a and b)    # Yahoo mixing split-adjusted counts
    if jumpy or (rps and summ.get('rps') is not None and not _agrees(rps[-1][1], summ['rps'])):
        rps = []
    return Line(eps), Line(rps)


# ---- helpers ------------------------------------------------------------------------------------------------------
def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    n = len(xs)
    return (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2) if n else None


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _usable(xs, cap):
    """P/E or price/sales readings for a median: none when a third or more are over the cap, else those under it."""
    xs = [x for x in xs if x]
    big = sum(1 for x in xs if x > cap)
    return [] if big * 3 >= len(xs) else [x for x in xs if x <= cap]


def _shift(d, days):
    return (date.fromisoformat(d) + timedelta(days=days)).isoformat()


def _grade(v, cuts, lower):
    if v is None:
        return None
    for i, c in enumerate(cuts):
        if (v <= c) if lower else (v >= c):
            return 'ABCD'[i]
    return 'F'


def _per_year(r, days):
    return (1 + r) ** (365.25 / days) - 1 if r is not None and r > -1 and days >= 365 else r


class Series:
    """Daily closes with a price for now: returns between any day and now, adjusted for dividends."""

    def __init__(self, ds, cs, adj, now_price=None):
        self.ds, self.cs, self.adj = ds, cs, adj
        self.now = now_price or (cs[-1] if cs else None)

    def i_at(self, d):
        """The last bar on or before d (None before the first bar, unless within 5 days of it)."""
        i = bisect.bisect_right(self.ds, d) - 1
        if i < 0:
            return 0 if self.ds and (date.fromisoformat(self.ds[0]) - date.fromisoformat(d)).days <= 5 else None
        return i

    def ret(self, d):
        i = self.i_at(d)
        if i is None or not self.now or not self.adj[i]:
            return None
        return self.now / self.cs[-1] * self.adj[-1] / self.adj[i] - 1


def _rate(db, cur, to):
    """Units of the price's currency for one of the currency a company reports in, None when unknown."""
    a, b = fx.rate_on(db, cur), fx.rate_on(db, to)
    return a / b if a and b else None


def _in_price_currency(summ, to, price):
    """Yahoo's figures for a company that reports in another currency, made comparable with its price. Yahoo's own ratios
    for these mix the two currencies, so they are worked out again from the market value, or dropped."""
    cap = summ.get('market_cap')
    s = {**summ, **{k: summ[k] * to if to and summ.get(k) is not None else None for k in ('cash', 'debt', 'revenue', 'fcf', 'ocf')}}
    s['ps'] = cap / s['revenue'] if cap and s['revenue'] else None
    s['rps'] = s['revenue'] / (cap / price) if s['revenue'] and cap and price else None
    s['ev'] = cap + (s['debt'] or 0) - (s['cash'] or 0) if cap and s['cash'] is not None else None
    s['ev_rev'] = s['ev'] / s['revenue'] if s['ev'] and s['revenue'] else None
    s['pb'] = s['ev_ebitda'] = None
    return s


# ---- the analysis ---------------------------------------------------------------------------------------------
def analyze(db, sym, ctx):
    """Everything the page shows for one symbol. ctx: today, price, quote, doom and euphoria summaries, VOO Series,
    S&P 500 (dates, values), M2 (fin.m2.M2), position and margin rate when held, index P/Es."""
    init(db)
    ds, cs, adj = daily(db, sym)
    summ = _cached(db, sym, 'stock')[0] or {}
    fin = _cached(db, sym, 'fin')[0] or {}
    meta = _cached(db, sym, 'daily')[0] or {}
    today = ctx.get('today') or market.today().isoformat()
    price = ctx.get('price') or summ.get('price') or (cs[-1] if cs else None)
    kind = (summ.get('type') or meta.get('type') or '').upper()
    kind = 'crypto' if kind == 'CRYPTOCURRENCY' or sym.endswith('-USD') else 'fund' if kind in ('ETF', 'MUTUALFUND') else 'stock'
    out = {'symbol': sym, 'name': summ.get('name') or meta.get('name') or sym, 'kind': kind, 'price': price,
           'first': ds[0] if ds else None, 'last_close': cs[-1] if cs else None, 'last_date': ds[-1] if ds else None,
           'summary': summ, 'news': _relevant(_cached(db, sym, 'news')[0] or [], sym, summ), 'position': ctx.get('position'),
           'margin_rate': ctx.get('margin_rate'), 'index_pe': ctx.get('index_pe')}
    if not ds or not price:
        out['empty'] = True
        return out
    st = Series(ds, cs, adj, price)
    # what it reports in, in the currency of its price; None when the rate isn't known, and then no ratio is made
    cur = summ.get('fin_currency') or fin.get('currency') or summ.get('currency')
    away = kind == 'stock' and fx.unit(cur)[0] != fx.unit(summ.get('currency'))[0]
    to = _rate(db, cur, summ.get('currency')) if away else 1.0
    if away:
        summ = out['summary'] = _in_price_currency(summ, to, price)
        fin = {k: [(d, v * to) for d, v in vs] if isinstance(vs, list) and not k.endswith(('Number', 'Shares')) else vs for k, vs in fin.items()} if to else {}
        out['converted'] = {'from': cur, 'rate': to}
    sec = filings.kept(db, sym) if kind == 'stock' else {}
    eps_line, rps_line = _per_share(fin, summ, sec if 'splits' in meta else None, meta.get('splits') or (), away) if kind == 'stock' else (Line([]), Line([]))
    eps_now = summ.get('eps') if summ.get('eps') is not None else eps_line.last()
    rps_now = summ.get('rps') if summ.get('rps') is not None else rps_line.last()

    def pe_at(d, px):
        e = eps_line.at(d)
        return px / e if e and e > 0 else None

    def ps_at(d, px):
        s = rps_line.at(d)
        return px / s if s and s > 0 else None

    # -- performance against VOO and M2
    voo, m2 = ctx.get('voo'), ctx.get('m2')
    m2_ok = m2 is not None and getattr(m2, 'ready', False)
    t = date.fromisoformat(today)
    rows = []
    starts = [(k, label, (t - timedelta(days=n)).isoformat() if n else f'{t.year - 1}-12-31') for k, label, n in PERIODS]
    doom_cur = ((ctx.get('doom') or {}).get('cycle') or {}).get('current')
    eu_cyc = (ctx.get('euphoria') or {}).get('cycle') or {}
    eu_all = list(eu_cyc.get('past') or []) + ([eu_cyc['current']] if eu_cyc.get('current') else [])
    if doom_cur:
        starts.append(('doom', 'Since this doom cycle began', doom_cur['start']))
    if eu_all:
        starts.append(('euphoria', 'Since the last euphoria peak', eu_all[-1]['peak_date']))
    for key, label, d0 in starts:
        if d0 < ds[0] and (date.fromisoformat(ds[0]) - date.fromisoformat(d0)).days > 5:
            continue
        days = (t - date.fromisoformat(d0)).days
        yearly = key in ('3y', '5y', '10y') or (key in ('doom', 'euphoria') and days >= 365)
        r = st.ret(d0)
        v = voo.ret(d0) if voo else None
        g = m2.growth(d0, today) if m2_ok else None
        if yearly:
            r, v, g = (_per_year(x, days) for x in (r, v, g))
        rows.append({'key': key, 'label': label, 'from': d0, 'days': days, 'per_year': yearly, 'stock': r, 'voo': v, 'm2': g,
                     'vs_voo': r - v if r is not None and v is not None else None,
                     'vs_m2': r - g if r is not None and g is not None else None})
    span = next((r for r in rows if r['key'] == '3y'), None)
    listed = (t - date.fromisoformat(ds[0])).days
    if not span and listed >= 365:
        r, v = st.ret(ds[0]), voo.ret(ds[0]) if voo else None
        g = m2.growth(ds[0], today) if m2_ok else None
        r, v, g = (_per_year(x, listed) for x in (r, v, g))
        span = {'key': 'listed', 'label': 'Since it listed', 'from': ds[0], 'days': listed, 'per_year': True, 'stock': r, 'voo': v,
                'm2': g, 'vs_voo': r - v if r is not None and v is not None else None, 'vs_m2': r - g if r is not None and g is not None else None}
        rows.append(span)
    out['performance'] = rows
    out['graded_span'] = span

    # -- eras of doom
    spx_d, spx_v = ctx.get('spx') or ([], [])
    doom_cyc = (ctx.get('doom') or {}).get('cycle') or {}
    eras = list(doom_cyc.get('eras') or [])
    if doom_cur:
        eras.append({**doom_cur, 'open': True})

    def window(d_lo, d_hi):
        return bisect.bisect_left(ds, d_lo), bisect.bisect_right(ds, d_hi)

    def spx_fall(d_lo, d_peak, d_end):
        a, b = bisect.bisect_left(spx_d, d_lo), bisect.bisect_right(spx_d, d_peak)
        e = bisect.bisect_right(spx_d, d_end)
        if b <= a:
            return None
        top = max(range(a, b), key=spx_v.__getitem__)
        low = min(range(top, max(e, top + 1)), key=spx_v.__getitem__)
        return spx_v[low] / spx_v[top] - 1

    doom_rows = []
    for k, e in enumerate(eras):
        d_lo, end = _shift(e['start'], -91), e.get('end') or today
        if ds[0] > _shift(e['start'], -60):
            continue                                     # not trading yet
        a, b = window(d_lo, e['peak_date'])
        z = bisect.bisect_right(ds, end)
        if b <= a:
            continue
        top = max(range(a, b), key=cs.__getitem__)
        low = min(range(top, max(z, top + 1)), key=cs.__getitem__)
        row = {'name': e.get('name') or 'Unnamed', 'start': e['start'], 'peak_date': e['peak_date'], 'end': e.get('end'),
               'peak': e.get('high') or e['peak'], 'open': bool(e.get('open')), 'top_date': ds[top], 'top': cs[top],
               'low_date': ds[low], 'low': cs[low], 'fall': cs[low] / cs[top] - 1, 'days': low - top,
               'spx_fall': spx_fall(d_lo, e['peak_date'], end), 'pe_low': pe_at(ds[low], cs[low]),
               'ps_low': ps_at(ds[low], cs[low]),
               'after_1y': cs[low + 252] / cs[low] - 1 if low + 252 < len(cs) else None}
        if not row['open']:
            # the climb out: its highest close inside the finished euphoria cycles that began after the low and before the
            # next era of doom. It is over once that era has begun; until then it is shown, not counted (climb_open)
            nxt = next((x['start'] for x in eras[k + 1:] if not x.get('open') or x.get('era')), None)
            cyc = [c for c in eu_all if c['start'] > ds[low] and c['start'] < (nxt or '9999') and c.get('end') and not c.get('open')]
            inside = [i for c in cyc for i in range(bisect.bisect_left(ds, c['start']), bisect.bisect_right(ds, c['end']))
                      if not nxt or ds[i] < nxt]
            if inside:
                hi = max(inside, key=cs.__getitem__)
                row.update({'climb': cs[hi] / cs[low] - 1, 'climb_date': ds[hi], 'climb_to': cs[hi], 'over': cs[hi] / cs[top] - 1,
                            'climb_open': nxt is None,
                            'climb_name': cyc[0].get('name') or next((c.get('name') for c in cyc if c.get('name')), None),
                            'climb_era': any(c.get('era') for c in cyc)})
        doom_rows.append(row)
    out['doom_eras'] = doom_rows

    # -- euphoria cycles
    eu_rows = []
    doom_closed = [e for e in eras if not e.get('open')]
    for c in eu_all:
        end = c.get('end') or today
        if ds[0] > _shift(c['start'], -30):
            continue
        a, b = window(c['start'], end)
        if b <= a:
            continue
        hi = max(range(a, b), key=cs.__getitem__)
        row = {'name': c.get('name') or 'Unnamed', 'start': c['start'], 'peak_date': c['peak_date'], 'end': c.get('end'),
               'peak': c['peak'], 'era': bool(c.get('era')), 'open': bool(c.get('open')), 'high_date': ds[hi], 'high': cs[hi],
               'pe_high': pe_at(ds[hi], cs[hi]), 'ps_high': ps_at(ds[hi], cs[hi]), 'vs_now': price / cs[hi] - 1}
        nd = next((e for e in eras if e['peak_date'] > ds[hi]), None)
        if nd:
            z = bisect.bisect_right(ds, nd.get('end') or today)
            low = min(range(hi, max(z, hi + 1)), key=cs.__getitem__)
            row.update({'fall_after': cs[low] / cs[hi] - 1, 'fall_date': ds[low], 'fall_name': nd.get('name'),
                        'fall_open': bool(nd.get('open'))})
        eu_rows.append(row)
    out['euphoria_cycles'] = eu_rows

    # -- doom-era value and euphoria target
    past = [r for r in doom_rows if not r['open']]
    hi52 = max(cs[-252:] + [price])
    a0 = bisect.bisect_left(ds, _shift(doom_cur['start'] if doom_cur else today, -91))
    recent = max(cs[a0:] + [price])                      # its high the way an era measures it (see the top)
    feps = summ.get('feps') or (summ.get('trend') or {}).get('+1y', {}).get('eps')        # the one behind Yahoo's forward P/E

    def method(how, xs, base, price_of):
        """One way to a price: its middle reading and the lowest and highest of them as prices, and whether enough eras
        are behind it to count."""
        ps = sorted(price_of(x) for x in xs)
        return {'how': how, 'value': price_of(_median(xs)), 'low': ps[0], 'high': ps[-1], 'median': _median(xs), 'n': len(xs),
                'base': base, 'ok': len(xs) >= METHOD_MIN[how]}

    def multiples(rows, pe_key, ps_key):
        pes, pss = _usable([r[pe_key] for r in rows], MAX_PE), _usable([r[ps_key] for r in rows], MAX_PS)
        if pes and eps_now and eps_now > 0:
            return [method('pe', pes, eps_now, lambda x: x * eps_now)]
        if pss and rps_now and rps_now > 0:
            return [method('ps', pss, rps_now, lambda x: x * rps_now)]
        return []
    falls = [r['fall'] for r in past]
    dv = ([method('fall', falls, recent, lambda x: recent * (1 + x))] if falls else []) + multiples(past, 'pe_low', 'ps_low')
    doom_value = _mean([x['value'] for x in dv if x['ok']])
    # an era of doom is on: a price it has already closed under is no guess at how low it goes. Shown, never graded
    era_on = doom_rows[-1] if doom_cur and doom_cur.get('era') and doom_rows and doom_rows[-1]['open'] else None
    done = [c for d, c in zip(ds, cs) if era_on and era_on['top_date'] <= d < today]
    era_low = min(doom_value, *done) if doom_value and done else None
    overs = [r['over'] for r in past if r.get('over') is not None and not r['climb_open']]
    et = ([method('over', overs, recent, lambda x: recent * (1 + x))] if overs else []) + \
        multiples([r for r in eu_rows if not r['open']], 'pe_high', 'ps_high')
    target = _mean([x['value'] for x in et if x['ok']])
    last_eu = next((r for r in reversed(eu_rows) if not r['open']), None)
    out['range'] = {'doom_value': doom_value, 'doom_methods': dv, 'target': target, 'target_methods': et, 'high52': hi52, 'recent_high': recent,
                    'recent_from': ds[a0] if a0 < len(ds) else today,
                    'doom_solid': doom_value is not None, 'target_solid': target is not None,
                    'era_low': era_low if era_low is not None and era_low < doom_value else None,
                    'vs_doom': price / doom_value - 1 if doom_value else None,
                    'upside': target / price - 1 if target else None,
                    'downside': doom_value / price - 1 if doom_value else None,
                    'last_euphoria_high': last_eu and {'value': last_eu['high'], 'date': last_eu['high_date'], 'name': last_eu['name']}}

    # -- valuation now, and against its own last 3 years
    pe_now = summ.get('pe') or (price / eps_now if eps_now and eps_now > 0 else None)
    fpe = summ.get('fpe') if summ.get('fpe') and summ['fpe'] > 0 else (price / feps if feps and feps > 0 else None)
    tr = summ.get('trend') or {}
    base_eps = (tr.get('0y') or {}).get('eps')
    g_next = (tr.get('+1y') or {}).get('growth') if base_eps and base_eps > 0 else None
    month_end = {}
    for d, c in zip(ds, cs):
        if d >= _shift(today, -3 * 366):
            month_end[d[:7]] = (d, c)
    hist_pe = [pe_at(d, c) for d, c in month_end.values()]
    hist_ps = [ps_at(d, c) for d, c in month_end.values()]
    own = None
    if pe_now and sum(1 for x in hist_pe if x) >= 12:
        own = {'how': 'pe', 'now': pe_now, 'median': _median(hist_pe), 'months': sum(1 for x in hist_pe if x)}
    elif kind == 'stock' and not pe_now and rps_now and sum(1 for x in hist_ps if x) >= 12:
        own = {'how': 'ps', 'now': price / rps_now, 'median': _median(hist_ps), 'months': sum(1 for x in hist_ps if x)}
    if own:
        own['vs'] = own['now'] / own['median'] - 1 if own['median'] else None
        # yearly figures lag a growing company, which then looks cheap against its past: graded on quarterly ones only
        own['graded'] = (eps_line if own['how'] == 'pe' else rps_line).quarterly(_shift(today, -3 * 366))
    fcf = summ.get('fcf')
    out['valuation'] = {'pe': pe_now, 'fpe': fpe, 'feps': feps, 'eps': eps_now, 'growth_next': g_next,
                        'peg': fpe / (min(g_next, 0.5) * 100) if fpe and g_next and g_next > 0.02 else None,
                        'ps': price / rps_now if rps_now and rps_now > 0 else summ.get('ps'), 'pb': summ.get('pb'),
                        'ev_ebitda': summ.get('ev_ebitda') if (summ.get('ev_ebitda') or 0) > 0 else None,
                        'p_fcf': summ['market_cap'] / fcf if fcf and fcf > 0 and summ.get('market_cap') else None,
                        'fcf_yield': fcf / summ['market_cap'] if fcf and summ.get('market_cap') else None, 'own': own,
                        'pe_history': [[d, round(p, 2) if p else None] for (d, _), p in zip(month_end.values(), hist_pe)]}

    # -- fundamentals by year (and the last twelve months)
    years = []
    rev = dict(fin.get('annualTotalRevenue') or [])
    for d in sorted(set(rev) | set(dict(fin.get('annualNetIncome') or []))):
        f = lambda name: dict(fin.get('annual' + name) or []).get(d)
        years.append({'d': d, 'revenue': f('TotalRevenue'), 'gross': f('GrossProfit'), 'operating': f('OperatingIncome'),
                      'net': f('NetIncome'), 'eps': f('DilutedEPS'), 'fcf': f('FreeCashFlow'), 'shares': f('DilutedAverageShares'),
                      'cash': f('CashAndCashEquivalents'), 'debt': f('TotalDebt')})
    for a, b in zip(years, years[1:]):
        b['rev_growth'] = b['revenue'] / a['revenue'] - 1 if a.get('revenue') and b.get('revenue') and a['revenue'] > 0 else None
    ttm = {}
    for key, name in (('revenue', 'TotalRevenue'), ('gross', 'GrossProfit'), ('operating', 'OperatingIncome'), ('net', 'NetIncome'),
                      ('eps', 'DilutedEPS'), ('fcf', 'FreeCashFlow')):
        q = fin.get('quarterly' + name) or []
        if len(q) >= 4 and (date.fromisoformat(q[-1][0]) - date.fromisoformat(q[-4][0])).days <= 300:
            ttm[key] = sum(v for _, v in q[-4:])
            ttm['d'] = q[-1][0]
    if ttm.get('d') and (not years or ttm['d'] > years[-1]['d']):
        for key, name in (('shares', 'DilutedAverageShares'), ('cash', 'CashAndCashEquivalents'), ('debt', 'TotalDebt')):
            q = fin.get('quarterly' + name) or []
            ttm[key] = q[-1][1] if q else None
        q = fin.get('quarterlyTotalRevenue') or []
        if len(q) >= 5 and q[-5][1]:
            ttm['rev_growth'] = q[-1][1] / q[-5][1] - 1           # the newest quarter against the same one a year earlier
        years.append({**ttm, 'ttm': True})
    out['years'] = years
    sh = fin.get('quarterlyOrdinarySharesNumber') or fin.get('annualOrdinarySharesNumber') or []
    out['dilution'] = {'from': sh[0][0], 'to': sh[-1][0], 'change': sh[-1][1] / sh[0][1] - 1} if len(sh) >= 2 and sh[0][1] else None

    # -- risk
    rets = [cs[i] / cs[i - 1] - 1 for i in range(max(1, len(cs) - 252), len(cs)) if cs[i - 1]]
    vol = (sum((x - sum(rets) / len(rets)) ** 2 for x in rets) / (len(rets) - 1)) ** 0.5 * math.sqrt(252) if len(rets) > 20 else None
    beta = None
    if spx_d:
        sp = dict(zip(spx_d, spx_v))
        ks = [i for i in range(max(1, len(ds) - 252), len(ds)) if ds[i] in sp and ds[i - 1] in sp]
        xs = [sp[ds[i]] / sp[ds[i - 1]] - 1 for i in ks]
        ys = [cs[i] / cs[i - 1] - 1 for i in ks]
        if len(xs) >= 120:
            mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
            var = sum((x - mx) ** 2 for x in xs)
            beta = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var if var else None
    peak, dd = cs[0], 0.0
    for c in cs:
        peak = max(peak, c)
        dd = min(dd, c / peak - 1)
    ath = max(max(cs), price)
    out['risk'] = {'vol': vol, 'beta': beta, 'beta_yahoo': summ.get('beta'), 'max_drawdown': dd, 'ath': ath,
                   'ath_date': ds[cs.index(max(cs))], 'from_ath': price / ath - 1, 'high52': hi52,
                   'low52': min(cs[-252:] + [price]), 'short_float': summ.get('short_float')}

    # -- analysts
    rec = summ.get('rec') or {}

    def buy_share(x):
        tot = sum((x or {}).values())
        return ((x or {}).get('strongBuy', 0) + (x or {}).get('buy', 0)) / tot if tot else None
    nxt = tr.get('+1y') or {}
    out['analysts'] = {'n': summ.get('analysts'), 'mean': summ.get('rec_mean'), 'key': summ.get('rec_key'),
                       'target': summ.get('target'), 'target_high': summ.get('target_high'), 'target_low': summ.get('target_low'),
                       'upside': summ['target'] / price - 1 if summ.get('target') else None,
                       'buy_share': buy_share(rec.get('0m')), 'buy_share_3m': buy_share(rec.get('-3m')),
                       'ups': summ.get('ups_90d'), 'downs': summ.get('downs_90d'), 'grades': summ.get('grades') or [],
                       'eps_revision': nxt['eps'] / nxt['eps_90d'] - 1 if nxt.get('eps') and nxt.get('eps_90d') and nxt['eps_90d'] > 0 else None,
                       'surprises': summ.get('surprises') or []}

    # -- insiders
    out['insiders'] = insiders(summ, today)

    # -- grades (a stock with no expected profit, or growth of 2% or less, gets an F without a number)
    rev_g = (tr.get('+1y') or {}).get('rev_growth')
    # sales stand in only for a company known to be losing money this year, not for one whose earnings aren't known
    growth = g_next if g_next is not None else (rev_g if kind == 'stock' and base_eps is not None and base_eps <= 0 else None)
    no_profit = kind == 'stock' and not fpe and feps is not None and feps <= 0
    vals = {'vs_voo': span and span['vs_voo'], 'vs_m2': span and span['vs_m2'], 'fpe': fpe, 'peg': out['valuation']['peg'],
            'own': own and own['graded'] and own.get('vs') or (0.0 if own and own['graded'] and own.get('vs') == 0 else None), 'doom': out['range']['vs_doom'] if out['range']['doom_solid'] else None,
            'euphoria': out['range']['upside'] if out['range']['target_solid'] else None, 'growth': growth,
            'analysts': summ.get('rec_mean') if (summ.get('analysts') or 0) >= 3 else None, 'insiders': 1 if out['insiders']['buys'] else None}
    fails = {'fpe': no_profit, 'peg': bool(fpe and g_next is not None and g_next <= 0.02)}
    grades = []
    for key, label, rule, cuts, lower in GRADES:
        v = vals.get(key)
        g = 'F' if fails.get(key) else _grade(v, cuts, lower)
        if g:
            grades.append({'key': key, 'label': label, 'grade': g, 'value': None if fails.get(key) else v, 'rule': rule,
                           'sales': key == 'growth' and g_next is None})
    pts = [POINTS[g['grade']] for g in grades]
    gpa = sum(pts) / len(pts) if pts else None
    out['grades'] = grades
    # the nearest letter, a tie going to the better one (3.5 is an A)
    thin = len(pts) < MIN_CHECKS
    out['overall'] = {'grade': None if thin else 'ABCDF'[min(4, max(0, math.ceil(3.5 - gpa - 1e-9)))], 'gpa': None if thin else gpa,
                      'count': len(pts), 'of': len(GRADES), 'thin': thin}

    # -- chart: daily for the last 400 bars, weekly before (wk marks the weekly ones, for even spacing over long
    # ranges); VOO and M2 on the same days
    keep = [i for i in range(len(ds)) if i >= len(ds) - 400 or i % 5 == 0]
    vi = [voo.i_at(ds[i]) if voo else None for i in keep]
    out['chart'] = {'dates': [ds[i] for i in keep], 'price': [round(cs[i], 4) for i in keep],
                    'wk': [1 if i % 5 == 0 or i == len(ds) - 1 else 0 for i in keep],
                    'total': [round(adj[i] / adj[keep[0]], 6) if adj[keep[0]] else None for i in keep],
                    'voo': [round(voo.adj[j] / voo.adj[vi[0]], 6) if voo and j is not None and vi[0] is not None else None for j in vi],
                    'm2': [round(m2.level(ds[i]) / m2.level(ds[keep[0]]), 6) for i in keep] if m2_ok else None,
                    'doom': [[r['start'], r['end'] or today] for r in doom_rows],
                    'euphoria': [[r['start'], r['end'] or today, r['era']] for r in eu_rows]}
    return out


def _relevant(news, sym, summ):
    """Yahoo's news for a ticker includes round-ups that only mention it: keep the stories about it (its ticker or
    name in the title, or it is the first ticker tagged) and short ones tagged with two tickers or fewer."""
    word = ((summ.get('short_name') or summ.get('name') or '').split() or [''])[0].strip(',.').lower()
    keys = {sym.split('-')[0].lower()} | ({word} if len(word) >= 3 and word not in ('the', 'first', 'american', 'global') else set())
    out = []
    for n in news:
        title = ' ' + ''.join(ch if ch.isalnum() else ' ' for ch in n['title'].lower()) + ' '
        rel = n.get('related') or []
        if any(f' {k} ' in title for k in keys) or (rel and rel[0] == sym) or len(rel) <= 2:
            out.append(n)
    return out[:8]


def insiders(summ, today):
    """Its insiders' open-market trades in the last 13 months, and what they bought and sold in the last six."""
    since = (date.fromisoformat(today) - timedelta(days=INSIDER_DAYS)).isoformat()
    rows = [x for x in summ.get('insider_trades') or [] if x['d'] >= (date.fromisoformat(today) - timedelta(days=400)).isoformat()]
    six = [x for x in rows if x['d'] >= since]
    buys, sells = [x for x in six if x['kind'] == 'buy'], [x for x in six if x['kind'] == 'sell']
    return {'rows': rows, 'buys': len(buys), 'buy_value': sum(x['value'] or 0 for x in buys), 'sells': len(sells),
            'sell_value': sum(x['value'] or 0 for x in sells), 'since': since}


def brief(a):
    """One row of the graded list."""
    rg, val, span = a.get('range') or {}, a.get('valuation') or {}, a.get('graded_span') or {}
    return {'symbol': a['symbol'], 'name': a['name'], 'kind': a['kind'], 'price': a['price'], 'grade': (a.get('overall') or {}).get('grade'),
            'gpa': (a.get('overall') or {}).get('gpa'), 'checks': (a.get('overall') or {}).get('count') or 0, 'checks_of': len(GRADES),
            'doom_value': rg.get('doom_value'), 'vs_doom': rg.get('vs_doom'),
            'target': rg.get('target'), 'upside': rg.get('upside'), 'fpe': val.get('fpe'), 'pe': val.get('pe'),
            'insider_buys': (a.get('insiders') or {}).get('buys'),
            'vs_voo': span.get('vs_voo'), 'vs_m2': span.get('vs_m2'), 'span': span.get('key'),
            'grades': {g['key']: g['grade'] for g in a.get('grades') or []}, 'position': a.get('position'),
            'from_ath': (a.get('risk') or {}).get('from_ath')}
