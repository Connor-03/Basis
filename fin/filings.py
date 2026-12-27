"""A company's own figures from the SEC, for what the rest of Basis needs from them: twelve months' earnings and sales a
share as they were first reported (a stock's past P/Es, fin/stock.py), and a bitcoin company's coins, debts and shares on
one date (fin/bitcoin.py). Free and without a key:

- company_tickers.json          a ticker's company number (kept a week)
- submissions/CIK.json          every filing it made, newest first: whether there is a new one
- companyfacts/CIK.json         every figure tagged in its 10-Qs and 10-Ks since about 2009, with the day it was filed

Quarters. A filing gives three, six, nine and twelve month figures, so a quarter that isn't given on its own (the fourth
always) is the longer figure less the one before it.

The SEC refuses clients that call themselves a browser and allows ten requests a second; this asks for at most four.

Kept in the fundamentals table, kind 'sec': looked at again after 6 hours (30 minutes when it failed), read again when
there is a new filing."""
import gzip
import json
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta

from .db import _cached, _put

UA = {'User-Agent': 'finance-app/1.0', 'Accept-Encoding': 'gzip'}
VERSION = 5                     # raise it when what is kept changes shape
AGE = 6 * 3600
_lock, _last, _quiet = threading.Lock(), [0.0], [0.0]       # when it last asked, and until when it asks nothing
quiet = threading.local()                                   # .on in a background thread: twice a second, so a page you open goes first

USD, SHARES = 'USD', 'shares'
# name: (tags in order, unit, 'flow' over a period or 'level' on a day, take the largest of the tags for the newest period)
CONCEPTS = {
    'revenue': (('Revenues', 'RevenueFromContractWithCustomerExcludingAssessedTax', 'RevenuesNetOfInterestExpense',
                 'RevenueFromContractWithCustomerIncludingAssessedTax', 'SalesRevenueNet', 'RegulatedAndUnregulatedOperatingRevenue',
                 'SalesRevenueGoodsNet'), USD, 'flow', True),
    'net': (('NetIncomeLoss', 'ProfitLoss', 'NetIncomeLossAvailableToCommonStockholdersBasic'), USD, 'flow', False),
    'net_common': (('NetIncomeLossAvailableToCommonStockholdersBasic',), USD, 'flow', False),
    'shares_diluted': (('WeightedAverageNumberOfDilutedSharesOutstanding', 'WeightedAverageNumberOfShareOutstandingBasicAndDiluted',
                        'WeightedAverageNumberOfSharesOutstandingBasic'), SHARES, 'average', False),
    'preferred_dividends': (('PreferredStockDividendsIncomeStatementImpact', 'DividendsPreferredStock',
                             'PaymentsOfDividendsPreferredStockAndPreferenceStock'), USD, 'flow', False),
    'preferred_paid': (('PaymentsOfDividendsPreferredStockAndPreferenceStock', 'PaymentsOfDividendsPreferredStock'), USD, 'flow', False),
    'cash': (('CashAndCashEquivalentsAtCarryingValue', 'CashAndDueFromBanks',
              'CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents'), USD, 'level', False),
    'assets': (('Assets',), USD, 'level', False),
    'liabilities': (('Liabilities',), USD, 'level', False),
    'equity': (('StockholdersEquity', 'StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest'), USD, 'level', False),
    'debt_long': (('LongTermDebtNoncurrent', 'LongTermDebtAndCapitalLeaseObligations', 'LongTermDebt'), USD, 'level', False),
    'debt_current': (('LongTermDebtCurrent', 'DebtCurrent', 'LongTermDebtAndCapitalLeaseObligationsCurrent'), USD, 'level', False),
    'convert_long': (('ConvertibleDebtNoncurrent', 'ConvertibleLongTermNotesPayable', 'ConvertibleNotesPayableNoncurrent'), USD, 'level', False),
    'convert_current': (('ConvertibleDebtCurrent', 'ConvertibleNotesPayableCurrent'), USD, 'level', False),
    'credit_long': (('LongTermLineOfCredit',), USD, 'level', False),
    'credit_current': (('LinesOfCreditCurrent',), USD, 'level', False),
    'preferred': (('PreferredStockValue', 'PreferredStockValueOutstanding'), USD, 'level', False),
    'preferred_mezzanine': (('TemporaryEquityCarryingAmountAttributableToParent', 'TemporaryEquityCarryingAmountIncludingPortionAttributableToNoncontrollingInterests'),
                            USD, 'level', False),
    'preferred_shares': (('PreferredStockSharesOutstanding', 'TemporaryEquitySharesOutstanding'), SHARES, 'level', False),
    'shares_out': (('CommonStockSharesOutstanding',), SHARES, 'level', False),
}


# ---- fetching ---------------------------------------------------------------------------------------------------------
class Busy(OSError):
    """The SEC wants fewer questions for a while."""


def _get(url, limit=40_000_000):
    """A page from the SEC, at most four a second. Raises on an HTTP error. When the SEC says it was asked too often, nothing
    more is asked for eleven minutes: asking during its ten-minute block makes the block longer."""
    if not url.startswith(('https://www.sec.gov/', 'https://data.sec.gov/')):
        raise ValueError('not an SEC address')
    if time.time() < _quiet[0]:
        raise Busy('the SEC asked for a pause')
    gap = 0.5 if getattr(quiet, 'on', False) else 0.25
    while True:
        with _lock:
            wait = gap - (time.time() - _last[0])
            if wait <= 0:
                _last[0] = time.time()
                break
        time.sleep(wait)
    for last in (False, True):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                raw = r.read(limit)
            break
        except urllib.error.HTTPError as e:
            if e.code == 429:
                _quiet[0] = time.time() + 660
                raise Busy('the SEC asked for a pause')
            raise
        except OSError:                                      # a dropped connection: once more
            if last:
                raise
    return gzip.decompress(raw) if raw[:2] == b'\x1f\x8b' else raw


def cik_of(db, sym):
    """The SEC's number for a ticker, or None. The whole list is kept a week."""
    keep = db.setting('sec_ciks', {}) or {}
    if time.time() - (keep.get('at') or 0) > 7 * 86400:
        try:
            rows = json.loads(_get('https://www.sec.gov/files/company_tickers.json')).values()
            keep = {'at': time.time(), 'by': {r['ticker'].upper(): r['cik_str'] for r in reversed(list(rows))}}
            db.set_setting('sec_ciks', keep)
        except Exception:
            if not keep.get('by'):
                raise
    return (keep.get('by') or {}).get(sym.upper().replace('.', '-'))


# ---- the tagged figures -------------------------------------------------------------------------------------------------
def _days(a, b):
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def _periods(rows, first=False):
    """A tag's rows as {(start or None, end): (value, day filed)}: the latest filing's value, or with first the one it
    gave the first time, which is what anyone could have known then."""
    out = {}
    for r in sorted(rows, key=lambda r: r.get('filed') or ''):
        if r.get('val') is None or not r.get('end') or not str(r.get('form', '')).startswith(('10-', '8-K', '20-F', '40-F', '6-K')):
            continue
        k = (r.get('start'), r['end'])
        if not first or k not in out:
            out[k] = (r['val'], r.get('filed') or '')
    return out


def _quarters(per, average=False):
    """Single quarters {end: (value, filed)} and fiscal years {end: (value, filed)} from a flow's periods. average: the
    figure is an average over the period (share counts), so one can't be taken from another."""
    q, y = {}, {}
    long_ = []
    for (s, e), (v, known) in per.items():
        if not s:
            continue
        n = _days(s, e) + 1
        if 70 <= n <= 125:
            q[e] = (v, known)
        elif n > 125:
            long_.append((s, e, v, known))
            if 345 <= n <= 380:
                y[e] = (v, known)
    if average:
        return q, y
    for s, e, v, known in sorted(long_, key=lambda x: x[1]):
        if e in q:
            continue
        before = [(e2, v2, k2) for (s2, e2), (v2, k2) in per.items() if s2 == s and 70 <= _days(e2, e) <= 125]
        if before:
            _, v2, k2 = max(before)
            q[e] = (v - v2, max(known, k2))
        elif e in y:                                         # three quarters given on their own, and the year
            three = [q[x][0] for x in q if s < x < e and _days(x, e) >= 70]
            if len(three) == 3:
                q[e] = (v - sum(three), known)
    return q, y


def read_facts(facts):
    """The figures kept, from the SEC's companyfacts: {'q': {name: {end: value}}, 'y': {...}, 'level': {...}, 'first':
    {name: {'q' and 'y': {end: [value, day filed]}}} (as first reported, for what was known when), 'btc': {day: coins},
    'cover': the share count on the newest filing's first page}. Quarters back to about 2009."""
    gaap = (facts.get('facts') or {}).get('us-gaap') or {}
    out = {'q': {}, 'y': {}, 'level': {}, 'first': {}}
    for name, (tags, unit, kind, largest) in CONCEPTS.items():
        got = []
        for tag in tags:
            rows = ((gaap.get(tag) or {}).get('units') or {}).get(unit)
            if not rows:
                continue
            per = _periods(rows)
            if kind == 'level':
                lv = {e: v for (s, e), v in per.items() if not s}
                if lv:
                    got.append((tag, lv, {}))
            else:
                q, y = _quarters(per, kind == 'average')
                if q or y:
                    got.append((tag, q, y))
        if not got:
            continue
        newest = max(max(q or y) for _, q, y in got)
        now = [g for g in got if max(g[1] or g[2]) == newest]
        lead = max(now, key=lambda g: abs((g[1] or g[2])[newest][0])) if largest else now[0]
        order = [lead] + [g for g in got if g is not lead]
        for key, i in (('level', 1),) if kind == 'level' else (('q', 1), ('y', 2)):
            merged = {}
            for g in order:                                  # older periods may only be under an older tag
                for e, x in g[i].items():
                    merged.setdefault(e, x[0])
            if merged:
                out[key][name] = {e: merged[e] for e in sorted(merged)[-(48 if key != 'y' else 16):]}
        if name in ('revenue', 'net', 'net_common', 'shares_diluted'):
            first = {'q': {}, 'y': {}}
            for tag, _, _ in order:
                q, y = _quarters(_periods(((gaap.get(tag) or {}).get('units') or {}).get(unit) or (), True), kind == 'average')
                for k, d in (('q', q), ('y', y)):
                    for e, x in d.items():
                        first[k].setdefault(e, list(x))
            out['first'][name] = {k: {e: d[e] for e in sorted(d)} for k, d in first.items()}
    # bitcoin it holds, in coins (tagged since 2025 when the coins are named)
    for unit, rows in ((gaap.get('CryptoAssetNumberOfUnits') or {}).get('units') or {}).items():
        if re.search(r'bitcoin|btc', unit, re.I):
            out['btc'] = {e: v[0] for (s, e), v in sorted(_periods(rows).items(), key=lambda x: x[0][1]) if not s}
    dei = ((facts.get('facts') or {}).get('dei') or {}).get('EntityCommonStockSharesOutstanding') or {}
    rows = (dei.get('units') or {}).get('shares') or []
    if rows:
        last = max(rows, key=lambda r: (r.get('filed') or '', r['end']))
        # a company with several classes reports one line each, which the SEC's file can't tell apart
        same = {r['val'] for r in rows if r.get('accn') == last.get('accn')}
        out['cover'] = {'shares': last['val'], 'as_of': last['end'], 'form': last.get('form'), 'classes': len(same)}
    return out


def reports(sec, splits=()):
    """Each period's twelve months as they were first reported, oldest first: {end, known (the day anyone could know it), net
    (income for common stock), revenue, shares (average diluted shares of those quarters, or the year's own average at a year
    end, in today's shares: splits is [(day, shares for one)])}. Before filings were tagged a period first shows up a year
    late, as the comparison in the next one: nothing is counted as known later than 100 days after it ended."""
    f = (sec or {}).get('facts') or {}
    first = f.get('first') or {}
    net = first.get('net_common') if (first.get('net_common') or {}).get('q') and max(first['net_common']['q']) >= max((first.get('net') or {}).get('q') or {'': 0}) else first.get('net')
    rev, sh = first.get('revenue') or {}, first.get('shares_diluted') or {}
    if not net or not sh:
        return []

    def today(v, filed):
        for d, r in splits:
            if d > filed and r:
                v *= r
        return v
    # a company that stopped tagging income for common stock keeps its older quarters under net income
    nq, ny = ({**((first.get('net') or {}).get(k) or {}), **(net.get(k) or {})} for k in ('q', 'y'))
    rq, ry, sq, sy = rev.get('q') or {}, rev.get('y') or {}, sh.get('q') or {}, sh.get('y') or {}
    ends, out = sorted(nq), []
    for i, e in enumerate(ends):
        four = ends[max(0, i - 3):i + 1]
        run = len(four) == 4 and _days(four[0], e) <= 300
        if not run and e not in ny:
            continue
        n = sum(nq[x][0] for x in four) if run else ny[e][0]
        known = max(nq[x][1] for x in four) if run else ny[e][1]
        shares = [today(*sy[e])] if e in sy else [today(*sq[x]) for x in four if x in sq]
        if not shares or min(shares) <= 0:
            continue
        r = sum(rq[x][0] for x in four) if run and all(x in rq for x in four) else ry[e][0] if e in ry else None
        out.append({'end': e, 'known': min(known, (date.fromisoformat(e) + timedelta(days=100)).isoformat()), 'net': n,
                    'shares': sum(shares) / len(shares), 'revenue': r})
    # a share count typed in thousands, or a split nobody told us about: keep the run that leads up to today
    for i in range(len(out) - 1, 0, -1):
        if not 0.2 < out[i - 1]['shares'] / out[i]['shares'] < 5:
            return out[i:]
    return out


def history(sec, splits=()):
    """Twelve months' earnings and sales a share as they were first reported: [(period end, day anyone could know it,
    earnings a share, sales a share)], oldest first (see reports)."""
    return [(r['end'], r['known'], r['net'] / r['shares'], r['revenue'] / r['shares'] if r['revenue'] is not None else None) for r in reports(sec, splits)]


def treasury(sec, splits=()):
    """A company's bitcoin and what it owes ahead of its shares, all on the date of its latest report (fin/bitcoin.py company):
    held, shares (in today's shares; None when it has several classes the SEC's file can't add up), debt, preferred
    (preferred that can be redeemed included), cash, as_of, and preferred_none when the report shows it has none.
    None when it doesn't tag its coins."""
    f = (sec or {}).get('facts') or {}
    units, lv = f.get('btc') or {}, f.get('level') or {}
    if not units:
        return None
    day = max(units)
    at = lambda k: (lv.get(k) or {}).get(day)
    parts = [at(k) for k in ('debt_long', 'debt_current', 'convert_long', 'convert_current', 'credit_long', 'credit_current')]
    long_ = at('debt_long') is not None and at('convert_long') is not None and at('debt_long') >= at('convert_long')      # one line inside the other
    debt = sum(x or 0 for i, x in enumerate(parts) if not (long_ and i == 2)) if any(x is not None for x in parts) else None
    shares, filed = at('shares_out'), (f.get('first', {}).get('shares_diluted', {}).get('q', {}).get(day) or [None, day])[1]
    for d, r in splits:
        if shares and d > filed and r:
            shares *= r
    pref = [x for x in (at('preferred'), at('preferred_mezzanine')) if x is not None]
    # none only when it reports zero, paid no preferred dividends in a year, and its balance sheet leaves nothing between
    # what it owes and its equity (where preferred that can be redeemed sits, sometimes under a name of its own)
    q = f.get('q') or {}
    paid = sum(abs(v) for k in ('preferred_paid', 'preferred_dividends') for e, v in (q.get(k) or {}).items() if 0 <= _days(e, day) <= 370)
    whole = [at(k) for k in ('assets', 'liabilities', 'equity')]
    none = bool(pref) and sum(pref) == 0 and not at('preferred_shares') and not paid and None not in whole and abs(whole[0] - whole[1] - whole[2]) <= .002 * whole[0]
    out = {'held': units[day], 'shares': shares, 'debt': debt, 'preferred': sum(pref) if pref else None, 'cash': at('cash'), 'as_of': day,
            'preferred_none': none}
    if shares is None and (f.get('cover') or {}).get('as_of', '') >= day:      # one count on the cover: no classes to add up, only no figure for the day
        del out['shares']
    return out


def fetch(db, sym, log=print):
    """Read a company's figures from the SEC again."""
    cik = cik_of(db, sym)
    if not cik:
        return {'v': VERSION, 'none': 'The SEC has no company under this ticker.'}
    out = {'v': VERSION, 'cik': cik, 'newest': _newest(cik), 'read': datetime.now().isoformat(timespec='seconds')}
    try:
        out['facts'] = read_facts(json.loads(_get(f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json', 90_000_000)))
    except (OSError, ValueError, KeyError, IndexError) as e:
        out['missed'] = True                                 # asked again sooner
        log(f'sec {sym} figures: {str(e)[:120]}')
    return out


def _newest(cik):
    """The number of the last filing a company made."""
    sub = json.loads(_get(f'https://data.sec.gov/submissions/CIK{cik:010d}.json'))
    return (((sub.get('filings') or {}).get('recent') or {}).get('accessionNumber') or [None])[0]


def kept(db, sym):
    """What is kept for a company, without asking the SEC; {} when nothing is, or it was kept in an older shape."""
    d = _cached(db, sym, 'sec')[0]
    return d if d and d.get('v') == VERSION else {}


def state(db, sym, log=print, force=False):
    """What is kept for a company, read again when it has filed something since. None when the SEC can't be reached and
    nothing is kept."""
    old, at = _cached(db, sym, 'sec')
    good = bool(old) and old.get('v') == VERSION
    age = 7 * 86400 if good and old.get('none') else 1800 if good and old.get('missed') else AGE
    if good and not force and (datetime.now() - datetime.fromisoformat(at)).total_seconds() < age:
        return old
    try:
        if good and not force and old.get('cik') and not old.get('missed'):
            if _newest(old['cik']) == old.get('newest') and old.get('read', '')[:10] >= (date.today() - timedelta(days=20)).isoformat():
                _put(db, sym, 'sec', old)                    # nothing new filed: good for another 6 hours
                return old
        new = fetch(db, sym, log)
    except Busy:
        return old if good else None
    except (OSError, ValueError, KeyError) as e:
        log(f'sec {sym}: {str(e)[:120]}')
        return old if good else None
    if good and new.get('missed') and 'facts' in old:         # it failed now but not before
        new['facts'] = old['facts']
    _put(db, sym, 'sec', new)
    return new
