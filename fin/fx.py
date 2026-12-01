"""Money in other currencies, in US dollars.

Basis keeps every amount in US dollars: the benchmarks (VOO, QQQM, M2) are American, and one currency keeps every page
adding up. What arrives in another currency is turned into dollars where it comes in:
- daily prices of a stock listed elsewhere (Shopify on Toronto, SHOP.TO, is quoted in Canadian dollars) at each day's
  exchange rate, when its history is fetched (fin/sync.py);
- live quotes at the latest rate (fin/sync.py);
- trades, dividends and deposits a broker reports in another currency at that day's rate (fin/analytics.py);
- cash and buying power at the latest rate (fin/snaptrade.py, fin/analytics.py, fin/warchest.py).

Rates are Yahoo's: CADUSD=X is the price of one Canadian dollar in US dollars. Daily rates live in the prices table
under that symbol and the latest in the quotes table, like any other symbol. London quotes in pence (GBp) and
Johannesburg in cents (ZAc), so those count a hundredth of the currency.
"""
import json

MINOR = {'GBp': ('GBP', 0.01), 'GBX': ('GBP', 0.01), 'ZAc': ('ZAR', 0.01), 'ZAC': ('ZAR', 0.01), 'ILA': ('ILS', 0.01)}
PRICE_FIELDS = ('regularMarketPrice', 'postMarketPrice', 'preMarketPrice', 'regularMarketPreviousClose', 'bid', 'ask',
                'fiftyTwoWeekHigh', 'fiftyTwoWeekLow', 'regularMarketDayHigh', 'regularMarketDayLow', 'marketCap')


def unit(cur):
    """(major currency, share of it one unit is): 'GBp' -> ('GBP', 0.01)."""
    if not cur:
        return 'USD', 1.0
    return MINOR.get(cur, (cur.upper(), 1.0))


def foreign(cur):
    return unit(cur)[0] != 'USD'


def pair(cur):
    """Yahoo's symbol for the price of one unit of cur in US dollars."""
    return unit(cur)[0] + 'USD=X'


def code(x):
    """A currency code from SnapTrade's {'code': 'CAD', ...}, a plain string, or nothing (US dollars)."""
    if isinstance(x, dict):
        x = x.get('code')
    return (x or 'USD').strip() or 'USD'


def rate_now(db, cur):
    """US dollars for one unit of cur, from the newest quote or else the last daily close; None if Basis has neither."""
    if not foreign(cur):
        return 1.0
    sym = pair(cur)
    r = db.one('SELECT data FROM quotes WHERE symbol=?', (sym,))
    px = (json.loads(r['data']) or {}).get('regularMarketPrice') if r else None
    if not px:
        r = db.one('SELECT close FROM prices WHERE symbol=? ORDER BY d DESC LIMIT 1', (sym,))
        px = r['close'] if r else None
    return px * unit(cur)[1] if px else None


def fetch_now(yahoo, db, curs):
    """Quote the rates for these currencies into the quotes table (one call), and return {cur: rate}."""
    curs = sorted({c for c in curs if foreign(c)})
    if not curs:
        return {}
    syms = sorted({pair(c) for c in curs})
    try:
        q = yahoo.quotes(syms)
        if q:
            import time
            db.many('INSERT OR REPLACE INTO quotes(symbol, data, at) VALUES(?,?,?)', [(s, json.dumps(v), time.time()) for s, v in q.items()])
    except Exception:
        pass
    return {c: rate_now(db, c) for c in curs}


def in_dollars(amounts, rates):
    """Sum [(amount, currency)] in US dollars; a currency without a rate is left out (and named in the second value)."""
    total, missing = 0.0, set()
    for v, cur in amounts:
        r = 1.0 if not foreign(cur) else rates.get(cur)
        if r is None:
            missing.add(cur)
            continue
        total += (v or 0.0) * r
    return total, missing
