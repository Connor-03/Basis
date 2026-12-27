"""Stock Finder: every company listed on a US exchange (Nasdaq, NYSE, NYSE American, NYSE Arca, Cboe) worth $100
million or more, about 4,500 of them, sorted the way you choose and narrowed to the kinds of companies you know.

Data, all free from Yahoo with no key, read in the background only once the finder has been opened:
- Prices, market value, P/E, the 52-week range and the 50- and 200-day averages for every stock, from Yahoo's stock
  screener, one sector at a time (about 20 requests). Again when a day old.
- Company numbers (sales, debt, cash, margins, growth, free cash flow, industry, what the company does) from Yahoo's
  quote summary, one stock a second: yours first, then the categories you picked, then the biggest. Each is kept
  FACTS_DAYS days, so the whole list fills in over an hour or so and then stays fresh a little at a time.
- Weekly: Altman Z-scores and years of dividend raises (Yahoo's screener can filter on them but not send them, so
  Basis asks for the companies past each line), the S&P 500, MidCap 400 and SmallCap 600 lists and the S&P 500
  Dividend Aristocrats from Wikipedia, and the Nasdaq-100 from Nasdaq.

Currencies: the price and the market value are in dollars, but a company reports in its own currency (Toyota in yen), so
its sales, EBITDA, cash flow, debt and cash are turned into dollars at the latest rate (fin/fx.py) before anything is
divided by them. With the currency or the rate unknown, those ratios are unknown.
"""
import html
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from . import fx, market

HERE = os.path.dirname(os.path.abspath(__file__))
MIN_CAP = 1e8
EXCHANGES = ('NMS', 'NGM', 'NCM', 'NYQ', 'ASE', 'PCX', 'BTS')
SECTORS = ('Technology', 'Communication Services', 'Consumer Cyclical', 'Consumer Defensive', 'Healthcare',
           'Financial Services', 'Industrials', 'Energy', 'Utilities', 'Real Estate', 'Basic Materials')
PRICE_HOURS = 20
FACTS_DAYS = 5
LIST_DAYS = 7
FACT_PAUSE = 1.0
MODULES = 'summaryDetail,defaultKeyStatistics,financialData,assetProfile,earningsTrend,insiderTransactions'
FACTS_V = 4                     # facts kept from an older read without the fields below are read again
PRICES_V = 2                    # and quotes from before the currency a company reports in was kept
MONEY = ('revenue', 'ebitda', 'fcf', 'ocf', 'debt', 'cash')         # in the company's own currency
SCREENER = 'https://query2.finance.yahoo.com/v1/finance/screener?crumb={}&lang=en-US&region=US&formatted=false'
WIKI = {'sp500': 'https://en.wikipedia.org/wiki/List_of_S%26P_500_companies',
        'sp400': 'https://en.wikipedia.org/wiki/List_of_S%26P_400_companies',
        'sp600': 'https://en.wikipedia.org/wiki/List_of_S%26P_600_companies',
        'aristocrats': 'https://en.wikipedia.org/wiki/S%26P_500_Dividend_Aristocrats'}
NDX = 'https://api.nasdaq.com/api/quote/list-type/nasdaq100'
Z_FIELD = 'altmanzscoreusingtheaveragestockinformationforaperiod.lasttwelvemonths'
DIV_FIELD = 'consecutive_years_of_dividend_growth_count'
SETS = {'z_distress': (Z_FIELD, 'lt', 1.8),
        'div5': (DIV_FIELD, 'gte', 5), 'div10': (DIV_FIELD, 'gte', 10), 'div25': (DIV_FIELD, 'gte', 25)}
FIN_NA = ('Banks', 'Insurance', 'Credit Services', 'Mortgage Finance', 'Financial Conglomerates')   # debt is their business
LENSES = ('dip', 'growth', 'dividends', 'value', 'momentum', 'big', 'mine')
INSIDER_DAYS = 180              # insiders' open-market buys counted over the last 6 months
PEER_MIN = 8                    # an industry with fewer stocks priced to sales is judged by its sector
PEER_BAR = 0.8                  # cheap for its industry: price to sales under 80% of the industry's median
FEAR_HIGH = 60                  # the Doom Dashboard at Very fearful or worse puts Buy the dip first
DOOM_HOURS = 24                 # a stock's doom-era value is kept this long
EXTRAS_MAX = 30                 # at most this many stocks' doom-era values read per request


def setup(db):
    db.x('CREATE TABLE IF NOT EXISTS finder_stocks(sym TEXT PRIMARY KEY, data TEXT NOT NULL)')
    db.x('CREATE TABLE IF NOT EXISTS finder_extra(kind TEXT NOT NULL, sym TEXT NOT NULL, at REAL NOT NULL, data TEXT, '
         'PRIMARY KEY(kind, sym)) WITHOUT ROWID')
    db.x('CREATE TABLE IF NOT EXISTS finder_facts(sym TEXT PRIMARY KEY, at REAL NOT NULL, data TEXT)')


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _age_hours(iso):
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds() / 3600
    except (TypeError, ValueError):
        return 1e9


# ---- reading Yahoo, Wikipedia and Nasdaq

def _screen(yahoo, ops, size=250, offset=0, sort='intradaymarketcap'):
    body = json.dumps({'size': size, 'offset': offset, 'sortField': sort, 'sortType': 'DESC', 'quoteType': 'EQUITY',
                       'query': {'operator': 'AND', 'operands': ops}, 'userId': '', 'userIdType': 'guid'}).encode()
    for attempt in range(3):
        try:
            with yahoo.lock:
                wait = 0.25 - (time.time() - yahoo.last)
                if wait > 0:
                    time.sleep(wait)
                yahoo.last = time.time()
            c = yahoo._crumb(force=attempt == 1)
            req = urllib.request.Request(SCREENER.format(urllib.parse.quote(c)), data=body,
                                         headers={'User-Agent': 'Mozilla/5.0', 'Content-Type': 'application/json'})
            d = json.loads(yahoo.op.open(req, timeout=60).read())
            return ((d.get('finance') or {}).get('result') or [{}])[0]
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403) or attempt == 2:
                raise
        except (TimeoutError, urllib.error.URLError):
            if attempt == 2:
                raise
            time.sleep(5)


def _base(extra=()):
    return [{'operator': 'eq', 'operands': ['region', 'us']},
            {'operator': 'or', 'operands': [{'operator': 'eq', 'operands': ['exchange', x]} for x in EXCHANGES]},
            {'operator': 'gte', 'operands': ['intradaymarketcap', MIN_CAP]}, *extra]


def _all(yahoo, ops):
    """Every quote a screen matches, 250 at a time."""
    out, offset = [], 0
    while True:
        r = _screen(yahoo, ops, offset=offset)
        qs = r.get('quotes') or []
        out += qs
        offset += len(qs)
        if not qs or offset >= (r.get('total') or 0) or offset >= 10000:
            return out


def insider_buys(transactions, now, days=None):
    """Open-market purchases by the company's own insiders in the last INSIDER_DAYS: how many, their dollars and the
    latest day. Grants, option exercises and sales are left out."""
    since = now - (days or INSIDER_DAYS) * 86400
    n, dollars, last = 0, 0.0, None
    for t in transactions:
        when, text = _raw(t.get('startDate')), t.get('transactionText') or ''
        if not when or when < since or not text.startswith(('Purchase', 'Buy')):
            continue
        n += 1
        dollars += _raw(t.get('value')) or 0
        last = max(last or 0, when)
    return {'ins_buys': n, 'ins_value': dollars or None,
            'ins_last': datetime.fromtimestamp(last, timezone.utc).date().isoformat() if last else None}


def _rating(s):
    m = re.match(r'\s*([\d.]+)', str(s or ''))
    return float(m.group(1)) if m else None


def _quote(q, sector):
    g = q.get
    return {'sym': g('symbol'), 'name': g('displayName') or g('shortName') or g('longName'), 'long': g('longName'),
            'sector': sector, 'exch': g('fullExchangeName') or g('exchange'), 'price': g('regularMarketPrice'),
            'chg': g('regularMarketChangePercent'), 'cap': g('marketCap'), 'pe': g('trailingPE'), 'fpe': g('forwardPE'),
            'pb': g('priceToBook'), 'eps': g('epsTrailingTwelveMonths'), 'feps': g('epsForward'),
            'div': (g('dividendYield') or 0) / 100 if g('dividendYield') else None, 'high52': g('fiftyTwoWeekHigh'),
            'low52': g('fiftyTwoWeekLow'), 'chg52': (g('fiftyTwoWeekChangePercent') or 0) / 100 if g('fiftyTwoWeekChangePercent') is not None else None,
            'ma50': g('fiftyDayAverage'), 'ma200': g('twoHundredDayAverage'), 'vol': g('averageDailyVolume3Month'),
            'analyst': _rating(g('averageAnalystRating')), 'earnings': g('earningsTimestamp'),
            'earn_next': g('earningsTimestampStart'), 'earn_est': bool(g('isEarningsDateEstimate')),
            'since': g('firstTradeDateMilliseconds'), 'cur': g('financialCurrency')}


def refresh_prices(db, yahoo, log=print):
    """Every stock's quote, one sector at a time (the screens split the market with none left over)."""
    rows = {}
    for s in SECTORS:
        for q in _all(yahoo, _base([{'operator': 'eq', 'operands': ['sector', s]}])):
            if q.get('symbol') and q.get('regularMarketPrice') and q.get('quoteType') == 'EQUITY':
                rows[q['symbol']] = _quote(q, s)
    if len(rows) < 1000:                                  # a partial answer never replaces a full list
        raise RuntimeError(f'only {len(rows)} stocks came back')
    with db.tx() as c:
        c.execute('DELETE FROM finder_stocks')
        c.executemany('INSERT INTO finder_stocks(sym, data) VALUES(?,?)', [(sym, json.dumps(r)) for sym, r in rows.items()])
    fx.fetch_now(yahoo, db, [r['cur'] for r in rows.values() if r['cur']])        # the rates their figures are turned into dollars at
    st = db.setting('finder', {}) or {}
    db.set_setting('finder', {**st, 'prices_at': _now(), 'prices_v': PRICES_V, 'count': len(rows)})
    log(f'stock finder: {len(rows)} stocks')
    return len(rows)


def _get(url, headers=None):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; Basis personal finance app)', **(headers or {})})
    return urllib.request.urlopen(req, timeout=40).read().decode('utf-8', 'replace')


def wiki_list(url):
    """The symbols in a Wikipedia list's table of members (id="constituents")."""
    s = _get(url)
    m = re.search(r'<table[^>]*id="constituents"[^>]*>(.*?)</table>', s, re.S)
    out = []
    for r in re.findall(r'<tr[^>]*>(.*?)</tr>', m.group(1) if m else '', re.S)[1:]:
        for c in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', r, re.S):
            t = html.unescape(re.sub(r'<[^>]+>', '', c)).strip()
            if re.fullmatch(r'[A-Z]{1,5}(?:[.\-][A-Z])?', t):
                out.append(t.replace('.', '-'))
                break
    return out


def refresh_lists(db, yahoo, log=print):
    """The weekly lists: Altman Z and dividend-raise lines from Yahoo's screener, index members."""
    sets = {}
    for name, (field, op, v) in SETS.items():
        try:
            sets[name] = sorted({q['symbol'] for q in _all(yahoo, _base([{'operator': op, 'operands': [field, v]}])) if q.get('symbol')})
        except Exception as e:
            log('stock finder list', name, e)
    for name, url in WIKI.items():
        try:
            got = wiki_list(url)
            if len(got) >= 50:
                sets[name] = got
        except Exception as e:
            log('stock finder list', name, e)
    try:
        d = json.loads(_get(NDX, {'Accept': 'application/json, text/plain, */*', 'Origin': 'https://www.nasdaq.com',
                                  'Referer': 'https://www.nasdaq.com/'}))
        got = [r['symbol'].replace('.', '-') for r in ((d.get('data') or {}).get('data') or {}).get('rows') or [] if r.get('symbol')]
        if len(got) >= 90:
            sets['ndx'] = got
    except Exception as e:
        log('stock finder list ndx', e)
    old = (db.setting('finder_lists', {}) or {}).get('sets', {})
    db.set_setting('finder_lists', {'at': _now(), 'sets': {**old, **sets}})     # a list that failed keeps last week's


def _raw(v):
    return v.get('raw') if isinstance(v, dict) else v


def fetch_facts(yahoo, sym):
    d = yahoo._with_crumb(f'https://query2.finance.yahoo.com/v10/finance/quoteSummary/{urllib.parse.quote(sym)}?modules={MODULES}')
    r = ((d.get('quoteSummary') or {}).get('result') or [None])[0]
    if not r:
        return None
    sd, ks, fd, ap = (r.get(k) or {} for k in ('summaryDetail', 'defaultKeyStatistics', 'financialData', 'assetProfile'))
    g = lambda mod, k: _raw(mod.get(k))
    tr = {t.get('period'): t for t in (r.get('earningsTrend') or {}).get('trend') or []}

    def est(period, part, key):
        return _raw(((tr.get(period) or {}).get(part) or {}).get(key))
    ins = insider_buys((r.get('insiderTransactions') or {}).get('transactions') or [], time.time())
    return {'v': FACTS_V, 'cur': fd.get('financialCurrency'),
            'roa': g(fd, 'returnOnAssets'), **ins,
            'growth_0y': _raw((tr.get('0y') or {}).get('growth')), 'growth_1y': _raw((tr.get('+1y') or {}).get('growth')),
            'rev_growth_1y': est('+1y', 'revenueEstimate', 'growth'), 'analysts': est('+1y', 'earningsEstimate', 'numberOfAnalysts'),
            'revenue': g(fd, 'totalRevenue'), 'rev_growth': g(fd, 'revenueGrowth'), 'earn_growth': g(fd, 'earningsGrowth'),
            'gross_margin': g(fd, 'grossMargins'), 'op_margin': g(fd, 'operatingMargins'), 'net_margin': g(fd, 'profitMargins'),
            'roe': g(fd, 'returnOnEquity'), 'debt': g(fd, 'totalDebt'), 'cash': g(fd, 'totalCash'),
            'de': g(fd, 'debtToEquity'), 'cr': g(fd, 'currentRatio'), 'fcf': g(fd, 'freeCashflow'), 'ocf': g(fd, 'operatingCashflow'),
            'ebitda': g(fd, 'ebitda'), 'payout': g(sd, 'payoutRatio'), 'beta': g(sd, 'beta'), 'short': g(ks, 'shortPercentOfFloat'),
            'insiders': g(ks, 'heldPercentInsiders'), 'sector': ap.get('sectorDisp') or ap.get('sector'),
            'industry': ap.get('industryDisp') or ap.get('industry'), 'country': ap.get('country'),
            'about': (ap.get('longBusinessSummary') or '')[:600], 'employees': ap.get('fullTimeEmployees')}


def fresh_count(db):
    """Stocks with company figures read in the last FACTS_DAYS days by this version of the reader."""
    return db.one('SELECT COUNT(*) AS n FROM finder_facts WHERE at > ? AND data LIKE ?',
                  (time.time() - FACTS_DAYS * 86400, f'%"v": {FACTS_V}%'))['n']


def crawl(db, yahoo, order, log=print, keep_going=lambda: True, progress=None):
    """Company numbers for each symbol in order that has none fresher than FACTS_DAYS, one a second."""
    fresh = {r['sym'] for r in db.q('SELECT sym, data FROM finder_facts WHERE at > ?', (time.time() - FACTS_DAYS * 86400,))
             if r['data'] is None or f'"v": {FACTS_V}' in r['data']}
    todo = [s for s in dict.fromkeys(order) if s not in fresh]
    for i, sym in enumerate(todo):
        if not keep_going():
            return
        try:
            f = fetch_facts(yahoo, sym)
        except urllib.error.HTTPError as e:
            if e.code == 429:                             # Yahoo asks to slow down: stop for now, the next run goes on
                log('stock finder: Yahoo asked to slow down; stopping for now')
                return
            f = None
        except Exception as e:
            log('stock finder facts', sym, e)
            f = None
        db.x('INSERT OR REPLACE INTO finder_facts(sym, at, data) VALUES(?,?,?)', (sym, time.time(), json.dumps(f) if f else None))
        if progress:
            progress(i + 1, len(todo))
        time.sleep(FACT_PAUSE)


# ---- building the list

def themes():
    try:
        with open(os.path.join(HERE, 'finder_themes.json'), encoding='utf-8') as f:
            return json.load(f)['themes']
    except (OSError, ValueError, KeyError):
        return {}


def _theme_hit(t, r):
    if r['sym'] in t.get('syms', ()):
        return True
    ind = r.get('industry') or ''
    if ind and (ind in t.get('industries', ()) or (t.get('prefix') and ind.startswith(t['prefix']))):
        return True
    words = t.get('words')
    if words and r.get('about') and (not t.get('sectors') or r.get('sector') in t['sectors']):
        head = r['about'][:400].lower()
        return any(w in head for w in words)
    return False


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def in_dollars(r, rate):
    """Turn a company's own figures (MONEY) into dollars in place; without a rate they are unknown. Whether it has more
    cash than debt (more_cash) needs no rate: both are in the same currency."""
    debt, cash = _num(r.get('debt')), _num(r.get('cash'))
    r['more_cash'] = cash > debt if cash is not None and debt is not None else None
    if rate != 1.0:
        for k in MONEY:
            v = _num(r.get(k))
            r[k] = v * rate if v is not None and rate else None


def build(db, held=()):
    """Every stock with its numbers worked out and its categories."""
    lists = (db.setting('finder_lists', {}) or {}).get('sets', {})
    sets = {k: set(v) for k, v in lists.items()}
    facts = {r['sym']: json.loads(r['data']) for r in db.q('SELECT sym, data FROM finder_facts WHERE data IS NOT NULL')}
    th = themes()
    held = set(held)
    today = market.today()
    out, rates = [], {}
    for row in db.q('SELECT data FROM finder_stocks'):
        r = json.loads(row['data'])
        if not isinstance(r.get('rating'), dict) and 'rating' in r:          # an older list kept the analysts' rating here
            r['analyst'] = r.pop('rating')
        f = facts.get(r['sym'])
        r['known'] = bool(f)
        if f:
            r.update({k: v for k, v in f.items() if v is not None and k != 'sector'})
            r['sector'] = f.get('sector') or r.get('sector')
            if 'cur' not in f and f.get('country') == 'United States':        # read before the currencies were kept
                r['cur'] = r.get('cur') or 'USD'
            r['cur'] = fx.code(r.get('cur'), None)
            if r['cur'] not in rates:
                rates[r.get('cur')] = fx.rate_on(db, r.get('cur'))
            in_dollars(r, rates[r.get('cur')])
        sym = r['sym']
        r['z_distress'] = sym in sets.get('z_distress', ())
        r['div_years'] = 25 if sym in sets.get('div25', ()) else \
            10 if sym in sets.get('div10', ()) else 5 if sym in sets.get('div5', ()) else 0
        cap, rev, price = _num(r.get('cap')), _num(r.get('revenue')), _num(r.get('price'))
        r['ps'] = cap / rev if cap and rev and rev > 0 else None
        debt, cash = _num(r.get('debt')), _num(r.get('cash'))
        ev = cap + debt - cash if cap and debt is not None and cash is not None else None
        r['ev_ebitda'] = ev / r['ebitda'] if ev and _num(r.get('ebitda')) and r['ebitda'] > 0 else None
        r['fcf_yield'] = r['fcf'] / ev if ev and ev > 0 and _num(r.get('fcf')) is not None else None
        r['off_high'] = price / r['high52'] - 1 if price and _num(r.get('high52')) else None
        r['lot'] = price * 100 if price else None
        cats = set()
        if sym in held:
            cats.add('owned')
        for k, t in th.items():
            if _theme_hit(t, r):
                cats.add(k)
        if r.get('sector'):
            cats.add('sector:' + r['sector'])
        for k in ('sp500', 'ndx', 'sp400', 'sp600', 'aristocrats'):
            if sym in sets.get(k, ()):
                cats.add(k)
        if (r.get('ins_buys') or 0) > 0:
            cats.add('insiders')
        r['next_earn'], r['earn_guess'] = next_earnings(r, today)
        if r['div_years'] >= 25:
            cats.add('div25')
        if r['div_years'] >= 10:
            cats.add('growers')
        div = _num(r.get('div')) or 0
        if div > 0:
            cats.add('dividend')
        if div >= 0.035 and r['div_years'] >= 5 and not r['z_distress'] and (_num(r.get('payout')) or 0) < 0.9:
            cats.add('yield')
        cap = cap or 0
        cats.add('mega' if cap >= 2e11 else 'large' if cap >= 1e10 else 'mid' if cap >= 2e9 else 'small' if cap >= 3e8 else 'micro')
        if (_num(r.get('rev_growth')) or 0) >= 0.20:
            cats.add('growth')
        if r['ps'] is not None and r['ps'] < 2 and (_num(r.get('pe')) or 99) < 15 and (_num(r.get('eps')) or 0) > 0:
            cats.add('value')
        if r.get('more_cash') and not (r.get('industry') or '').startswith(FIN_NA):
            cats.add('netcash')
        r['cats'] = sorted(cats)
        out.append(r)
    peers(out)
    return out


def next_earnings(r, today):
    """The next earnings day still to come (Yahoo's set date, else the start of its expected window) and whether it is
    Yahoo's estimate."""
    days = []
    for k, guess in (('earnings', False), ('earn_next', bool(r.get('earn_est')))):
        ts = _num(r.get(k))
        if ts:
            d = market.eastern(ts).date()
            if d >= today:
                days.append((d, guess))
    if not days:
        return None, False
    d, guess = min(days)
    return d.isoformat(), guess


def _median(xs):
    xs = sorted(xs)
    k = len(xs)
    return (xs[k // 2] if k % 2 else (xs[k // 2 - 1] + xs[k // 2]) / 2) if k else None


def peers(rows):
    """Price to sales against the stock's own industry: r['ps_peer'] is the industry's median (its sector's when the
    industry has fewer than PEER_MIN stocks priced to sales), r['ps_rel'] the stock's share of it. Cheap for its
    industry is under PEER_BAR of it."""
    ok = [r for r in rows if _num(r.get('ps')) and r['ps'] > 0]
    by_ind, by_sec = {}, {}
    for r in ok:
        by_ind.setdefault(r.get('industry') or '', []).append(r['ps'])
        by_sec.setdefault(r.get('sector') or '', []).append(r['ps'])
    whole = _median([r['ps'] for r in ok])
    for r in rows:
        ind, sec = by_ind.get(r.get('industry') or '', []), by_sec.get(r.get('sector') or '', [])
        med = _median(ind) if r.get('industry') and len(ind) >= PEER_MIN else _median(sec) if r.get('sector') and len(sec) >= 15 else whole
        ps = _num(r.get('ps'))
        r['ps_peer'] = med
        r['ps_rel'] = ps / med if ps and ps > 0 and med else None
        if r['ps_rel'] is not None and r['ps_rel'] < PEER_BAR:
            r['cats'] = sorted(set(r.get('cats') or ()) | {'cheapind'})
    return whole


# Your own lens: limits on these numbers (blank for none) and one way to sort. (key, label, field, 'min' or 'max',
# how the number is typed: 'pct' for a percent, 'bn' for billions of dollars, '' as is)
MINE_LIMITS = [
    ('ps_max', 'Price to sales at most', 'ps', 'max', ''),
    ('ps_rel_max', 'Price to sales vs its industry at most (1 is its median)', 'ps_rel', 'max', ''),
    ('fpe_max', 'Forward P/E at most', 'fpe', 'max', ''),
    ('pe_max', 'P/E at most', 'pe', 'max', ''),
    ('div_min', 'Dividend at least', 'div', 'min', 'pct'),
    ('growth_min', 'Sales growth at least', 'rev_growth', 'min', 'pct'),
    ('earn_growth_min', 'Earnings growth at least', 'earn_growth', 'min', 'pct'),
    ('roe_min', 'Return on equity at least', 'roe', 'min', 'pct'),
    ('margin_min', 'Profit margin at least', 'net_margin', 'min', 'pct'),
    ('chg52_min', 'Last year at least', 'chg52', 'min', 'pct'),
    ('off_high_min', 'Under its 52-week high by at least', 'under_high', 'min', 'pct'),
    ('cap_min', 'Market value at least', 'cap', 'min', 'bn'),
    ('cap_max', 'Market value at most', 'cap', 'max', 'bn'),
    ('lot_max', '100 shares cost at most', 'lot', 'max', ''),
]
MINE_SORTS = [('ps', 'Price to sales, lowest', 'ps', False),
              ('ps_rel', 'Price to sales against its industry, lowest', 'ps_rel', False), ('fpe', 'Forward P/E, lowest', 'fpe', False),
              ('div', 'Dividend, highest', 'div', True), ('growth', 'Sales growth, highest', 'rev_growth', True),
              ('chg52', 'Last year, best', 'chg52', True), ('under_high', 'Furthest under its high', 'under_high', True),
              ('cap', 'Market value, largest', 'cap', True),
              ('lot', '100 shares, cheapest', 'lot', False)]


def _mine_val(r, field):
    if field == 'under_high':
        v = _num(r.get('off_high'))
        return -v if v is not None else None
    if field in ('fpe', 'pe'):
        v = _num(r.get(field))
        return v if v is not None and v > 0 else None
    return _num(r.get(field))


def clean_mine(d):
    """Your own lens as saved: known limits with numbers, and a known sort."""
    d = d if isinstance(d, dict) else {}
    lim = {}
    for key, _, _, _, _ in MINE_LIMITS:
        v = (d.get('limits') or {}).get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            lim[key] = float(v)
    sort = d.get('sort') if any(d.get('sort') == k for k, _, _, _ in MINE_SORTS) else 'cap'
    return {'limits': lim, 'sort': sort}


def mine_ok(r, mine):
    """Past every limit of your own lens. A stock missing a number a limit needs is left out."""
    for key, _, field, way, _ in MINE_LIMITS:
        bar = ((mine or {}).get('limits') or {}).get(key)
        if bar is None:
            continue
        v = _mine_val(r, field)
        if v is None or (v < bar if way == 'min' else v > bar):
            return False
    return True


def _key(lens, r, mine=None):
    n = lambda v, d=0.0: v if _num(v) is not None else d
    if lens == 'mine':
        k = (mine or {}).get('sort')
        _, _, field, high = next((x for x in MINE_SORTS if x[0] == k), next(x for x in MINE_SORTS if x[0] == 'cap'))
        v = _mine_val(r, field)
        return (v is None, -(v or 0) if high else (v if v is not None else 0), -n(r.get('cap')))
    if lens == 'dip':
        return (n(r.get('off_high'), 0), -n(r.get('cap')))
    if lens == 'growth':
        return (-n(r.get('rev_growth'), -9), n(r.get('ps'), 99))
    if lens == 'dividends':
        return (-r['div_years'], -n(r.get('div')))
    if lens == 'value':
        return (n(r.get('ps'), 99), n(r.get('pe'), 99))
    if lens == 'momentum':
        return (-n(r.get('chg52'), -9),)
    return (-n(r.get('cap')),)


def _earns(r):
    """Makes money, and analysts expect it to next year: one good year from a one-time gain is not enough."""
    return (_num(r.get('eps')) or 0) > 0 and (_num(r.get('feps')) or 0) > 0


def _lens_ok(lens, r, budget, mine=None):
    if lens == 'mine':
        return mine_ok(r, mine)
    if lens == 'dip':                     # a profitable company well off its high
        return _earns(r) and (r.get('off_high') or 0) <= -0.20
    if lens == 'growth':
        return (_num(r.get('revenue')) or 0) > 0 and _num(r.get('rev_growth')) is not None
    if lens == 'dividends':
        return r['div_years'] >= 5 or (_num(r.get('div')) or 0) > 0
    if lens == 'value':
        return r['ps'] is not None and _earns(r)
    return True


def query(rows, cats=(), mode='only', lens='big', budget=None, own='show', text='', limit=100, earn_days=None,
          mine=None, today=None):
    """The stocks for the page: in the picked categories (any, all, or just first), past the lens's bar, sorted.
    earn_days leaves out stocks reporting earnings within that many days; mine is your own lens's limits and sort."""
    cats = [c for c in cats if c]
    text = (text or '').strip().lower()
    last = ((today or market.today()) + timedelta(days=int(earn_days))).isoformat() if earn_days else None
    pool = []
    for r in rows:
        held = 'owned' in r['cats']
        if (own == 'hide' and held) or (own == 'only' and not held):
            continue
        if budget and r.get('lot') and r['lot'] > budget:
            continue
        if last and r.get('next_earn') and r['next_earn'] <= last:
            continue
        if text and text not in r['sym'].lower() and text not in (r.get('name') or '').lower():
            continue
        hit = sum(1 for c in cats if c in r['cats'])
        if cats and not text:
            if mode == 'all' and hit < len(cats):
                continue
            if mode == 'only' and not hit:
                continue
        if not _lens_ok(lens, r, budget, mine) and not text:
            continue
        pool.append((hit, r))
    first = (lambda h: -h) if mode == 'favor' and cats else (lambda h: 0)
    pool.sort(key=lambda x: (first(x[0]), *_key(lens, x[1], mine)))
    return {'total': len(pool), 'rows': [r for _, r in pool[:limit]]}


def facets(rows):
    out = {}
    for r in rows:
        for c in r['cats']:
            out[c] = out.get(c, 0) + 1
    return out


SLIM = ('sym', 'name', 'sector', 'industry', 'price', 'chg', 'cap', 'pe', 'fpe', 'ps', 'rev_growth', 'earn_growth', 'roe',
        'net_margin', 'de', 'cr', 'div', 'div_years', 'off_high', 'chg52', 'lot', 'known',
        'ev_ebitda', 'fcf_yield', 'z_distress', 'cats', 'vol', 'analyst', 'earnings', 'debt', 'cash',
        'next_earn', 'earn_guess', 'ins_buys', 'ins_value', 'ins_last', 'ps_rel', 'ps_peer', 'roa', 'gross_margin',
        'op_margin', 'fcf', 'revenue', 'growth_0y', 'growth_1y', 'eps', 'feps', 'beta', 'short', 'payout', 'doom')


def slim(r):
    return {k: r.get(k) for k in SLIM}


# ---- doom-era values and the market against GDP -----------------------------------------------------------------------

def extras(db, kind, syms=None, hours=None):
    """Kept doom-era values ('doom'), fresh ones only: {sym: data or None}."""
    hours = hours or DOOM_HOURS
    rows = db.q('SELECT sym, data FROM finder_extra WHERE kind=? AND at > ?', (kind, time.time() - hours * 3600))
    out = {r['sym']: json.loads(r['data']) if r['data'] else None for r in rows}
    return {s: out[s] for s in syms if s in out} if syms is not None else out


def keep_extra(db, kind, sym, data):
    db.x('INSERT OR REPLACE INTO finder_extra(kind, sym, at, data) VALUES(?,?,?,?)', (kind, sym, time.time(), json.dumps(data) if data else None))


def doom_of(analysis):
    """A stock's doom-era value from its Stock analysis (fin/stock.py): the value, the price against it, and whether
    enough eras stand behind it to grade."""
    rg = (analysis or {}).get('range') or {}
    if not rg.get('doom_value'):
        return None
    return {'value': rg['doom_value'], 'vs': rg.get('vs_doom'), 'solid': bool(rg.get('doom_solid'))}


FRED_GDP = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=GDP'
BEA_GDP = 'https://apps.bea.gov/national/Release/TXT/NipaDataQ.txt'


def fetch_gdp():
    """US GDP, the latest quarter at a yearly rate, in dollars: FRED's GDP series, or the same number (A191RC, in
    millions) from the Bureau of Economic Analysis's own file when FRED does not answer."""
    try:
        with urllib.request.urlopen(urllib.request.Request(FRED_GDP, headers={'User-Agent': 'Mozilla/5.0'}), timeout=40) as f:
            lines = [ln.strip().split(',') for ln in f.read().decode('utf-8', 'replace').splitlines() if ln[:2].isdigit()]
        q, v = next((a, float(b)) for a, b in reversed(lines) if b and b != '.')
        return {'q': q, 'value': v * 1e9, 'source': 'FRED'}
    except Exception:
        pass
    last = None
    with urllib.request.urlopen(urllib.request.Request(BEA_GDP, headers={'User-Agent': 'Mozilla/5.0'}), timeout=120) as f:
        for raw in f:
            if raw.startswith(b'A191RC,'):
                code, per, val = raw.decode('utf-8', 'replace').strip().split(',', 2)
                last = (per, float(val.strip('"').replace(',', '')))
    if not last:
        raise RuntimeError('no GDP in the BEA file')
    y, qn = last[0].split('Q')
    return {'q': f'{y}-{(int(qn) - 1) * 3 + 1:02d}-01', 'value': last[1] * 1e6, 'source': 'BEA'}


def market_to_gdp(rows, gdp):
    """All the US companies here, added up, against GDP: the market-to-GDP ratio Buffett pointed to in 2001. A
    company listed more than once (share classes, preferreds) counts once, at its largest market value. Which country a
    company is in is read one stock at a time, so there is no answer until nine tenths of the market's value is known."""
    if not gdp or not gdp.get('value'):
        return None
    caps = [(r['cap'], bool(r.get('country'))) for r in rows if _num(r.get('cap'))]
    if sum(c for c, known in caps if known) < 0.9 * sum(c for c, _ in caps):
        return None
    by = {}
    for r in rows:
        if r.get('country') != 'United States' or not _num(r.get('cap')):
            continue
        k = (r.get('long') or r.get('name') or r['sym']).lower()
        by[k] = max(by.get(k, 0), r['cap'])
    total = sum(by.values())
    if not total:
        return None
    return {'ratio': total / gdp['value'], 'cap': total, 'gdp': gdp['value'], 'q': gdp.get('q'), 'companies': len(by),
            'source': gdp.get('source')}
