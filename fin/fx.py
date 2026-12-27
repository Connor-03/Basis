"""Money in other currencies, in US dollars.

Basis keeps every amount in US dollars: the benchmarks (VOO, QQQM, M2) are American, and one currency keeps every page
adding up. What arrives in another currency is turned into dollars where it comes in:
- daily prices of a stock listed elsewhere (Shopify on Toronto, SHOP.TO, is quoted in Canadian dollars) at each day's
  exchange rate, when its history is fetched (fin/sync.py);
- live quotes at the latest rate (fin/sync.py);
- trades, dividends and deposits a broker reports in another currency at that day's rate (fin/analytics.py);
- cash and buying power at the latest rate (fin/snaptrade.py, fin/analytics.py);
- a company's own sales, debt, cash and earnings, reported in its home currency while its shares trade in dollars, at the
  rate of the day it is valued (rate_on; fin/finder.py). With no currency or no rate known the figure is unknown.

Rates are Yahoo's: CADUSD=X is the price of one Canadian dollar in US dollars. Daily rates live in the prices table
under that symbol and the latest in the quotes table, like any other symbol. London quotes in pence (GBp) and
Johannesburg in cents (ZAc), so those count a hundredth of the currency.
"""
import json
import math
import time
from datetime import date, timedelta

from . import market

MINOR = {'GBp': ('GBP', 0.01), 'GBX': ('GBP', 0.01), 'ZAc': ('ZAR', 0.01), 'ZAC': ('ZAR', 0.01), 'ILA': ('ILS', 0.01)}
PRICE_FIELDS = ('regularMarketPrice', 'postMarketPrice', 'preMarketPrice', 'regularMarketPreviousClose', 'regularMarketChange',
                'regularMarketOpen', 'preMarketChange', 'postMarketChange', 'bid', 'ask',
                'fiftyTwoWeekHigh', 'fiftyTwoWeekLow', 'regularMarketDayHigh', 'regularMarketDayLow', 'marketCap')


def unit(cur):
    """(major currency, share of it one unit is): 'GBp' -> ('GBP', 0.01)."""
    cur = code(cur)
    return MINOR.get(cur, (cur.upper(), 1.0))


def foreign(cur):
    return unit(cur)[0] != 'USD'


def pair(cur):
    """Yahoo's symbol for the price of one unit of cur in US dollars."""
    return unit(cur)[0] + 'USD=X'


def code(x, default='USD'):
    """Currency codes may arrive as text or inside a broker or quote record."""
    while isinstance(x, dict):
        x = x.get('code') or x.get('currency') or x.get('currencyCode') or x.get('raw')
    s = x.strip() if isinstance(x, str) else ''
    return s if s in MINOR else s.upper() or default


def amount(v):
    """Read a plain number or a quoted amount. Leave missing figures unknown."""
    if isinstance(v, dict):
        v = v.get('amount', v.get('value', v.get('raw')))
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if math.isfinite(x) else None


def money(v, cur=None):
    return amount(v), code(v.get('currency') if isinstance(v, dict) else None, code(cur))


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


def rate_on(db, cur, day=None, back=7):
    """US dollars for one unit of cur on a day (today when none is given): the last daily close on or before it, or for today
    the newest quote. None when the currency isn't known, or Basis has no rate from the `back` days up to that day: a
    ratio that needs it is unknown, never a guess."""
    cur = code(cur, None)
    if not cur:
        return None
    if not foreign(cur):
        return 1.0
    sym, today, px = pair(cur), market.today().isoformat(), None
    day = day or today
    if day >= today:
        r = db.one('SELECT data, at FROM quotes WHERE symbol=?', (sym,))
        if r and (r['at'] or 0) > time.time() - back * 86400:
            px = (json.loads(r['data']) or {}).get('regularMarketPrice')
    if not px:
        since = (date.fromisoformat(day) - timedelta(days=back)).isoformat()
        r = db.one('SELECT close FROM prices WHERE symbol=? AND d<=? AND d>=? ORDER BY d DESC LIMIT 1', (sym, day, since))
        px = r['close'] if r else None
    return px * unit(cur)[1] if px else None


def fetch_now(yahoo, db, curs):
    """Quote the rates for these currencies into the quotes table (one call), and return {cur: rate}."""
    curs = sorted({code(c) for c in curs if foreign(c)})
    if not curs:
        return {}
    syms = sorted({pair(c) for c in curs})
    try:
        q = yahoo.quotes(syms)
        if q:
            db.many('INSERT OR REPLACE INTO quotes(symbol, data, at) VALUES(?,?,?)', [(s, json.dumps(v), time.time()) for s, v in q.items()])
    except Exception:
        pass
    return {c: rate_now(db, c) for c in curs}


def in_dollars(amounts, rates):
    """Sum [(amount, currency)] in US dollars; a currency without a rate is left out (and named in the second value)."""
    total, missing = 0.0, set()
    for v, cur in amounts:
        v, cur = money(v, cur)
        if not v:
            continue
        r = 1.0 if not foreign(cur) else rates.get(cur)
        if r is None:
            missing.add(cur)
            continue
        total += v * r
    return total, missing
