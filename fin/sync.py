"""Keeps the price cache current: daily history (with splits and dividends), live quotes, sector profiles and
declared dividends. Called by the server's background thread; safe to run by hand: python3 -m fin.sync"""
import json
import time
from datetime import date, datetime, timedelta

from . import fx, market

YH = market.Yahoo()


def _today():
    return market.today().isoformat()


def one_split(db):
    """When Yahoo moves a split to a later day, the day it gave before goes: kept, the shares would split twice."""
    db.x('DELETE FROM splits WHERE EXISTS (SELECT 1 FROM splits b WHERE b.symbol = splits.symbol AND b.d > splits.d '
         'AND ABS(b.ratio - splits.ratio) < 1e-9 AND julianday(b.d) - julianday(splits.d) <= ?)', (market.SAME_SPLIT,))


def split_gap(db, sym, quote):
    """Compare two prices for the same close. A change in today's price is irrelevant."""
    if not isinstance(quote, dict) or fx.foreign(quote.get('currency')):
        return None
    prev, at = fx.amount(quote.get('regularMarketPreviousClose')), fx.amount(quote.get('regularMarketTime'))
    if not prev or prev <= 0:
        return None
    try:
        day = market.eastern(at).date().isoformat() if at else _today()
    except (OSError, ValueError, OverflowError):
        return None
    bar = db.one('SELECT d, close FROM prices WHERE symbol=? AND d<? ORDER BY d DESC LIMIT 1', (sym, day))
    if not bar or not bar['close'] or abs(prev - bar['close']) < .30 * bar['close']:
        return None
    adjusted = bar['close']
    for ratio, in db.tuples('SELECT ratio FROM splits WHERE symbol=? AND d>? AND d<=?', (sym, bar['d'], day)):
        adjusted /= ratio or 1
    return dict(bar, day=day, prev=prev) if abs(prev - adjusted) > .01 * adjusted else None


def _missing_split(db, sym, history):
    """Do not erase the evidence by accepting restated closes before the split arrives."""
    row = db.one('SELECT data FROM quotes WHERE symbol=?', (sym,))
    if not row:
        return False
    try:
        bar = split_gap(db, sym, json.loads(row['data']))
    except (TypeError, ValueError):
        return False
    if not bar or any(bar['d'] < d <= bar['day'] for d, _ in history['splits']):
        return False
    prev = bar['prev']
    return any(d == bar['d'] and abs(close - prev) <= .01 * prev for d, close, _ in history['bars'])


def history(db, symbols, start, force=False, log=print, progress=None):
    """Fetch or extend daily bars. Re-reads the last 10 days each time so late corrections land, and the whole history
    when those days came back on another scale (see _moved). progress(i, n) is called before each symbol."""
    done = 0
    one_split(db)
    symbols = list(symbols)
    for i, s in enumerate(symbols):
        if progress:
            progress(i + 1, len(symbols))
        row = db.one('SELECT history_at, history_from, failed, currency, whole_at FROM symbols WHERE symbol=?', (s,))
        if row and not force:
            if row['history_at'] and row['history_at'][:10] == _today() and (row['history_from'] or '9') <= start:
                continue
            if row['failed'] and row['failed'] >= 3 and row['history_at'] and row['history_at'][:10] >= \
                    (market.today() - timedelta(days=7)).isoformat():
                continue
        last = db.one('SELECT MAX(d) AS d, MIN(d) AS f FROM prices WHERE symbol=?', (s,))
        whole = min(start, (row or {}).get('history_from') or start)
        frm = start
        if last and last['d'] and last['f'] and last['f'] <= start:
            frm = (date.fromisoformat(last['d']) - timedelta(days=10)).isoformat()
            if not (row or {}).get('whole_at'):
                frm = whole                                    # once for prices kept before Basis looked for a new scale
        try:
            h = _bars(db, s, frm)
            if frm > whole and _moved(db, s, h['bars'], last['d']):
                frm = whole
                h = _bars(db, s, frm)
        except Exception as e:
            db.x('INSERT INTO symbols(symbol, failed, history_at) VALUES(?,1,?) ON CONFLICT(symbol) DO UPDATE SET '
                 'failed=COALESCE(failed,0)+1, history_at=excluded.history_at', (s, market.eastern_now().isoformat()))
            log(f'history {s}: {e}')
            continue
        # A forced read can finish while the scheduled one is still fetching the old scale.
        with db.tx() as conn:
            latest = db.one('SELECT whole_at, history_at FROM symbols WHERE symbol=?', (s,)) or {}
            if any(latest.get(k) != (row or {}).get(k) for k in ('whole_at', 'history_at')):
                continue
            if _missing_split(db, s, h):
                log(f'history {s}: waiting for the split before replacing prior closes')
                continue
            conn.executemany('INSERT OR REPLACE INTO prices(symbol, d, close, adj) VALUES(?,?,?,?)',
                             [(s, d, c, a) for d, c, a in h['bars']])
            if h['splits']:
                conn.executemany('INSERT OR REPLACE INTO splits(symbol, d, ratio) VALUES(?,?,?)', [(s, d, r) for d, r in h['splits']])
                one_split(db)
            if h['divs']:
                conn.executemany("INSERT OR REPLACE INTO divs(symbol, ex, amount, pay, source) VALUES(?,?,?,NULL,'yahoo')",
                        [(s, d, a) for d, a in h['divs']])
            hf = min(start, (row or {}).get('history_from') or start) if h['bars'] else (row or {}).get('history_from')
            now = market.eastern_now().isoformat()
            db.x('INSERT INTO symbols(symbol, name, type, history_at, history_from, failed, currency, whole_at) VALUES(?,?,?,?,?,0,?,?) '
                 'ON CONFLICT(symbol) DO UPDATE SET name=COALESCE(excluded.name, name), type=COALESCE(excluded.type, type), '
                 'history_at=excluded.history_at, history_from=excluded.history_from, failed=0, currency=COALESCE(excluded.currency, currency), '
                 'whole_at=COALESCE(excluded.whole_at, whole_at)',
                 (s, h.get('name'), h.get('type'), now, hf, h.get('currency'), now if h['bars'] and frm <= whole else None))
        done += 1
    return done


def _bars(db, s, frm):
    """A symbol's daily history from Yahoo, in US dollars."""
    h = YH.history(s, frm)
    cur = fx.code(h.get('currency'), None)
    h['currency'] = cur
    if fx.foreign(cur):
        _to_dollars(db, h, cur, frm)
    return h


def _moved(db, s, bars, last):
    """Did Yahoo put the stock's past on another scale? After a split it restates every close before it, and after a
    dividend every adjusted close, so days kept from earlier no longer fit the new ones. The oldest day in both tells;
    the last kept day is left out, since it may have been read before that day's close."""
    for d, close, adj in bars:
        was = db.one('SELECT close, adj FROM prices WHERE symbol=? AND d=? AND d<?', (s, d, last))
        if was and was['close'] and was['adj']:
            return abs(close / was['close'] - 1) > 1e-3 or abs(adj / was['adj'] - 1) > 2e-5
    return False


def _to_dollars(db, h, cur, frm):
    """Turn a history quoted in another currency into US dollars at each day's rate (fin/fx.py), in place. The daily
    rates are kept under their own symbol (CADUSD=X) for trades and cash in that currency."""
    from bisect import bisect_right
    sym = fx.pair(cur)
    r = YH.history(sym, (date.fromisoformat(frm) - timedelta(days=10)).isoformat())
    if not r['bars']:
        raise ValueError(f'no {sym} rates to turn {cur} into dollars')
    db.many('INSERT OR REPLACE INTO prices(symbol, d, close, adj) VALUES(?,?,?,?)', [(sym, d, c, c) for d, c, _ in r['bars']])
    db.x("INSERT INTO symbols(symbol, name, type, history_at, history_from, failed, currency) VALUES(?,?,'CURRENCY',?,?,0,'USD') "
         'ON CONFLICT(symbol) DO NOTHING', (sym, sym, datetime.now().isoformat(), r['bars'][0][0]))
    days, rates = [d for d, _, _ in r['bars']], [c for _, c, _ in r['bars']]
    scale = fx.unit(cur)[1]

    def at(d):
        i = bisect_right(days, d) - 1
        return rates[i] * scale if i >= 0 else None
    h['bars'] = [(d, c * rate, a * rate) for d, c, a in h['bars'] if (rate := at(d))]
    h['divs'] = [(d, a * rate) for d, a in h['divs'] if (rate := at(d))]


def profiles(db, symbols, max_age_days=7, log=print):
    cutoff = (datetime.now() - timedelta(days=max_age_days)).isoformat()
    n = 0
    for s in symbols:
        if s.startswith('^') or s.endswith('-USD'):
            continue
        row = db.one('SELECT profile_at, profile FROM symbols WHERE symbol=?', (s,))
        # fresh enough, unless it predates the description field (used to spot Bitcoin and crypto treasury companies)
        if row and row['profile_at'] and row['profile_at'] > cutoff and '"summary"' in (row['profile'] or ''):
            continue
        try:
            p = YH.profile(s)
        except Exception as e:
            log(f'profile {s}: {e}')
            p = {'symbol': s, 'error': str(e)[:100]}
        db.x('INSERT INTO symbols(symbol, profile, profile_at) VALUES(?,?,?) ON CONFLICT(symbol) DO UPDATE SET '
             'profile=excluded.profile, profile_at=excluded.profile_at', (s, json.dumps(p), datetime.now().isoformat()))
        n += 1
    return n


def ath(db, symbols, max_age_hours=20, log=print):
    """All-time highs for held symbols, refreshed about once a day (a new high made today comes from the live quote)."""
    cutoff = (datetime.now() - timedelta(hours=max_age_hours)).isoformat()
    n = 0
    for s in symbols:
        if not s or s.startswith('^') or len(s) > 12:     # indexes and option contracts
            continue
        row = db.one('SELECT at FROM ath WHERE symbol=?', (s,))
        if row and row['at'] and row['at'] > cutoff:
            continue
        try:
            a = YH.ath(s) or {}
        except Exception as e:
            log(f'ath {s}: {e}')
            a = {}
        db.x('INSERT OR REPLACE INTO ath(symbol, high, d, at) VALUES(?,?,?,?)',
             (s, a.get('high'), a.get('d'), datetime.now().isoformat()))
        n += 1
    return n


def dividends(db, symbols, max_age_hours=20, log=print):
    cutoff = (datetime.now() - timedelta(hours=max_age_hours)).isoformat()
    n = down = 0
    for s in symbols:
        if s.startswith('^') or s.endswith('-USD'):
            continue
        row = db.one('SELECT divs_at, type FROM symbols WHERE symbol=?', (s,))
        if row and row['divs_at'] and row['divs_at'] > cutoff:
            continue
        rows = market.nasdaq_dividends(s, etf=(row or {}).get('type') == 'ETF')
        if rows is None:                                      # twice in a row: leave the rest for the next round
            down += 1
            if down > 1:
                log('dividends: Nasdaq does not answer, trying again later')
                break
            continue
        down = 0
        if rows:
            db.many("INSERT OR REPLACE INTO divs(symbol, ex, amount, pay, source) VALUES(?,?,?,?,'nasdaq')",
                    [(s, r['ex'], r['amount'], r['pay']) for r in rows if r['type'] in (None, 'Cash')])
        db.x('INSERT INTO symbols(symbol, divs_at) VALUES(?,?) ON CONFLICT(symbol) DO UPDATE SET divs_at=excluded.divs_at',
             (s, datetime.now().isoformat()))
        n += 1
        time.sleep(0.3)
    return n


def quotes(db, symbols):
    symbols = list(symbols)
    q = YH.quotes(symbols) or {}
    for v in q.values():
        if 'currency' in v:
            v['currency'] = fx.code(v['currency'], None)
    curs = {v['currency'] for v in q.values() if fx.foreign(v.get('currency'))}
    if curs:                                  # a stock listed elsewhere: its quote in US dollars at the latest rate
        rates = fx.fetch_now(YH, db, curs)
        for v in q.values():
            cur = v.get('currency')
            if fx.foreign(cur) and rates.get(cur):
                for k in fx.PRICE_FIELDS:
                    if isinstance(v.get(k), (int, float)):
                        v[k] = v[k] * rates[cur]
                v['native_currency'], v['currency'] = cur, 'USD'
    # Keep the last dollar price when a symbol or its exchange rate was missing.
    q = {s: v for s, v in q.items() if not fx.foreign(v.get('currency'))}
    for sym in set(symbols) - q.keys():
        row = db.one('SELECT data FROM quotes WHERE symbol=?', (sym,))
        if row:
            old = json.loads(row['data'])
            if not old.get('stale'):
                old['stale'] = True
                db.x('UPDATE quotes SET data=? WHERE symbol=? AND data=?', (json.dumps(old), sym, row['data']))
    now = time.time()
    if q:
        db.many('INSERT OR REPLACE INTO quotes(symbol, data, at) VALUES(?,?,?)',
                [(s, json.dumps(v), now) for s, v in q.items()])
    return q


def cached_quotes(db):
    # An older installation may have cached a foreign price when FX was unavailable.
    out = {}
    for row in db.q('SELECT symbol, data, at FROM quotes'):
        q = json.loads(row['data'])
        if not fx.foreign(q.get('currency')):
            out[row['symbol']] = dict(q, fetched_at=row['at'])
    return out
