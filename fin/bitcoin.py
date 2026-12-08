"""Bitcoin, all of it (the Bitcoin tab, /bitcoin, switched on in Data and settings): the sats held as coins, in spot
bitcoin funds and through bitcoin treasury companies; the stack over time; what it comes to at the next top the
Crystal Ball sees (fin/crystal.py); a buying guide; and covered calls on the bitcoin you hold in shares, shortest
expiry first (IBIT has calls expiring every weekday, so most mornings that is the same day).

Bitcoin per share, each marked Verified (the issuer's or the company's own published figure) or Calculated:
- coins: one bitcoin is 100,000,000 sats;
- spot funds: Verified where the issuer publishes it (iShares for IBIT: the fund's NAV over the bitcoin price it was
  struck at, each trading day). Otherwise measured, not looked up: every 5 minutes over the last 5 trading days, the
  fund's price over Bitcoin's at the same moment; the middle of those few hundred readings lands within about 0.1% of
  what the fund holds per share (IBIT measured this way comes within 0.01% of iShares' figure). Measured again every
  6 hours;
- treasury companies count the bitcoin a common share owns after the company's debt and preferred stock, which are
  paid first (cash counts toward paying them). Verified from the company where it publishes its figures (Strategy's
  live dashboard for MSTR; Twenty One's site for XXI, whose Class B shares carry no claim on the bitcoin). Otherwise
  Calculated: the bitcoin it holds (CoinGecko's public treasury list) less its debt and preferred, less cash (Yahoo's
  latest quarterly balance sheet, in bitcoin at today's price), over its shares (Yahoo's market value over price,
  which counts every class of share).
Preferred stock (STRC and the like) pays a set dividend and owns no slice of the bitcoin; futures and leveraged funds
follow the price with no set bitcoin per share. Both are listed, not counted.
"""
import bisect
import html
import json
import math
import re
import statistics
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone

from . import crystal as crystallib
from . import options as optlib
from .analytics import BITCOIN, BTC_KNOWN, type_groups
from .market import eastern_now

COIN = 100_000_000
SPOT = {'IBIT': 'iShares', 'FBTC': 'Fidelity', 'GBTC': 'Grayscale', 'BTC': 'Grayscale', 'BITB': 'Bitwise',
        'ARKB': 'ARK 21Shares', 'HODL': 'VanEck', 'BRRR': 'CoinShares', 'EZBC': 'Franklin Templeton',
        'BTCO': 'Invesco Galaxy', 'BTCW': 'WisdomTree'}
PREFERRED = {'STRK', 'STRF', 'STRD', 'STRC', 'STRE', 'SATA'}
NOT_SPOT = re.compile(r'strategy|futures|\d(\.\d+)?x\b|leverag|ultra|short|inverse|income|option|covered|buffer|premium|'
                      r'yield|target|daily', re.I)
RATIO_TTL = 6 * 3600
DAY = 86400
WORLD = 8.2e9                  # people on Earth, about (UN, 2026): an even share of 21 million bitcoin each
RARE_WEEKS = 0.02             # buy the most when under 98% of weekly closes since 2014 sat higher over the 200-week average
MIN_PREMIUM = 0.05             # a call paying under 5 cents a share isn't worth the cap on the shares
TOP_DELTA = 0.30               # the riskiest covered call offered: about a 30% chance of the shares being called
STRETCH_DELTA = 0.40           # ...up to 40% when that leaves fewer strikes than lots to sell
SAME_DAY_CUTOFF = 13 * 60 + 30  # sell same-day calls until 1:30 PM ET (2.5 hours of trading left), after that the next

VERIFIED_TTL = {'MSTR': 600, 'XXI': 6 * 3600, 'IBIT': 6 * 3600}    # how often each source is read again
STALE = 4 * DAY                # a published figure older than this falls back to the calculated one
STRATEGY_URL = 'https://api.strategy.com/btc/bitcoinKpis'
ISHARES_URL = {'IBIT': 'https://www.ishares.com/us/products/333011/ishares-bitcoin-trust-etf'}
XXI_URL = 'https://twentyonecapital.com/'

_RATIO = {}                    # symbol -> (at, bitcoin per share, readings)
_VER = {}                      # symbol -> (read at, published figures or None)
_BTC_DAILY = [0, {}]           # (fetched at, {date: Bitcoin's close})
_BARS = {}                     # symbol -> (at, {unix: close})


def _bars(yahoo, sym):
    """Regular-session 5-minute closes for the last 5 trading days: {unix: close}. Bitcoin's run around the clock."""
    hit = _BARS.get(sym)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    d = yahoo._get(f'https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=5d&interval=5m'
                   f'&includePrePost=false')
    res = ((d.get('chart') or {}).get('result') or [None])[0] or {}
    q = ((res.get('indicators') or {}).get('quote') or [{}])[0]
    out = {t: c for t, c in zip(res.get('timestamp') or [], q.get('close') or []) if c}
    _BARS[sym] = (time.time(), out)
    return out


def fund_bps(db, yahoo, sym):
    """(bitcoin per share, readings, measured at) for a spot fund; None when there are no prices to measure it with."""
    hit = _RATIO.get(sym)
    if hit and time.time() - hit[0] < RATIO_TTL:
        return hit
    saved = (db.setting('btc_per_share', {}) or {}).get(sym)
    try:
        btc, f = _bars(yahoo, 'BTC-USD'), _bars(yahoo, sym)
        rs = [f[t] / btc[t] for t in f if t in btc and btc[t] > 0]
    except Exception:
        rs = []
    if len(rs) >= 20:
        hit = (time.time(), statistics.median(rs), len(rs))
        keep = db.setting('btc_per_share', {}) or {}
        keep[sym] = {'bps': hit[1], 'n': hit[2], 'at': hit[0]}
        db.set_setting('btc_per_share', keep)
    elif saved:
        hit = (saved['at'], saved['bps'], saved['n'])        # last good reading, when Yahoo has nothing to measure with
    else:
        return None
    _RATIO[sym] = hit
    return hit


def fund_figure(db, yahoo, sym):
    """A spot fund's bitcoin per share: the issuer's figure where Basis reads one, else measured."""
    pub = published(db, sym)
    if pub:
        return pub['bps']
    fb = fund_bps(db, yahoo, sym)
    return fb[1] if fb else None


def treasury(db, force=False):
    """{symbol: {'name', 'btc'}} from CoinGecko's public treasury list, fetched once a day."""
    t = db.setting('btc_treasury', {}) or {}
    if force or not t.get('list') or time.time() - (t.get('at') or 0) > DAY:
        try:
            g = crystallib._http(crystallib.GECKO_URL)
            lst = {crystallib._yahoo_symbol(c['symbol']): {'name': c.get('name'), 'btc': c['total_holdings']}
                   for c in g.get('companies') or [] if c.get('symbol') and c.get('total_holdings')}
            if lst:
                t = {'at': time.time(), 'list': lst}
                db.set_setting('btc_treasury', t)
        except Exception:
            pass                                            # keep yesterday's list
    return t.get('list') or {}


def claims(db, yahoo, sym):
    """What a company owes ahead of its common shares, from its latest quarterly balance sheet: {'debt', 'preferred',
    'cash', 'as_of'}, kept a day. None when Yahoo has no balance sheet for it."""
    keep = db.setting('btc_claims', {}) or {}
    c = keep.get(sym)
    if c and time.time() - (c.get('at') or 0) < DAY:
        return c if c.get('as_of') else None
    types = ['quarterlyTotalDebt', 'quarterlyPreferredStock', 'quarterlyCashAndCashEquivalents']
    out = {'at': time.time()}
    try:
        d = yahoo._get(f'https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{urllib.parse.quote(sym)}'
                       f'?symbol={urllib.parse.quote(sym)}&type={",".join(types)}&period1={int(time.time()) - 400 * DAY}&period2={int(time.time())}')
        for r in (d.get('timeseries') or {}).get('result') or ():
            t = ((r.get('meta') or {}).get('type') or [None])[0]
            vals = [v for v in r.get(t) or () if v and v.get('reportedValue')]
            if vals:
                key = {'quarterlyTotalDebt': 'debt', 'quarterlyPreferredStock': 'preferred', 'quarterlyCashAndCashEquivalents': 'cash'}[t]
                out[key] = vals[-1]['reportedValue']['raw']
                out['as_of'] = max(out.get('as_of') or '', vals[-1]['asOfDate'])
    except Exception:
        return c if c and c.get('as_of') else None
    keep[sym] = out
    db.set_setting('btc_claims', keep)
    return out if out.get('as_of') else None


# ---- published figures (Verified) ------------------------------------------------------------------------------------
def published(db, sym):
    """The issuer's or company's own figures for a symbol, or None when it publishes none Basis reads (or the last good
    reading is older than STALE). Kept in the setting 'btc_verified', so a source that is down for a while falls back
    to its last reading."""
    read = READERS.get(sym)
    if not read:
        return None
    hit = _VER.get(sym)
    if hit and time.time() - hit[0] < VERIFIED_TTL.get(sym, 6 * 3600):
        return hit[1]
    keep = db.setting('btc_verified', {}) or {}
    try:
        got = read()
    except Exception:
        got = None
    if got:
        got['at'] = time.time()
        keep[sym] = got
        db.set_setting('btc_verified', keep)
    else:
        got = keep.get(sym)
        if got and time.time() - (got.get('at') or 0) > STALE:
            got = None
    _VER[sym] = (time.time(), got)
    return got


def _num(v):
    return float(str(v).replace(',', '').replace('$', ''))


def _read_strategy():
    """MSTR from Strategy's dashboard data (what strategy.com shows, updated through the day). Its net sats per share
    count the bitcoin plus its dollar reserve, less debt and preferred, over the shares left once the convertible notes
    count as debt; kept here as what it owes in dollars and those shares, so the figure follows Bitcoin's price."""
    k = crystallib._http(STRATEGY_URL, timeout=15)['results']
    held, px = _num(k['btcHoldings']), float(k['ufPrice'])
    net_bps, reserve = float(k['netSatsPerShare']) / COIN, float(k['netBtcReserve'])
    if not (held > 0 and px > 0 and net_bps > 0 and reserve > 0):
        return None
    return {'by': 'Strategy', 'what': 'live figures', 'held': held, 'owed': held * px - reserve, 'shares': reserve / px / net_bps,
            'bps_gross': float(k['satsPerShare']) / COIN, 'mnav': float(k['mNav']) if k.get('mNav') else None,
            'as_of': (k.get('msTimestamp') or 0) / 1000 or None, 'url': 'https://www.strategy.com'}


def _read_xxi():
    """XXI from Twenty One's own site: bitcoin as last reported, Class A shares (Class B shares vote but own none of
    the bitcoin), convertible notes and cash."""
    t = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', crystallib._http(XXI_URL, timeout=20, raw=True))))
    shares = re.search(r'([\d,]{9,}) Class A shares at ([A-Z][a-z]+ \d{1,2}, \d{4})', t)
    held = re.search(r'([\d,.]+) BTC reported at ([A-Z][a-z]+ \d{1,2}, \d{4})', t)
    usd = lambda label: re.search(label + r' \$ ?([\d.]+) ?([MB])', t)
    debt, cash = usd('Convertible notes, principal'), usd('Cash and cash equivalents')
    if not (shares and held and debt and cash):
        return None
    amt = lambda m: float(m.group(1)) * (1e9 if m.group(2) == 'B' else 1e6)
    return {'by': 'Twenty One', 'what': 'reported figures', 'held': _num(held.group(1)), 'owed': amt(debt) - amt(cash),
            'shares': _num(shares.group(1)), 'held_as_of': _iso(held.group(2)), 'shares_as_of': _iso(shares.group(2)),
            'url': XXI_URL}


def _iso(text):
    """'September 30, 2026' or 'Dec 02, 2026' as 2026-09-30."""
    for f in ('%B %d, %Y', '%b %d, %Y'):
        try:
            return datetime.strptime(text, f).date().isoformat()
        except ValueError:
            pass
    return None


def _read_ishares(url):
    """A spot fund from its iShares page: its NAV per share over the benchmark bitcoin price it was struck at (the
    bitcoin each share owns, after the fee accrued so far), else the creation basket's bitcoin over its 40,000 shares."""
    t = html.unescape(crystallib._http(url, timeout=25, raw=True))
    dec = json.JSONDecoder()

    def fact(name):
        i = 0
        while True:
            i = t.find(f'"{name}":{{', i + 1)
            if i < 0:
                return {}
            obj = dec.raw_decode(t, i + len(name) + 3)[0]
            if obj.get('value') is not None or obj.get('formattedValue'):
                return obj

    nav, lvl, basket = fact('navAmount'), fact('levelAmount'), fact('basketAmt')
    if nav.get('value') and lvl.get('value') and nav.get('asOfDate') == lvl.get('asOfDate'):
        d = str(nav['asOfDate'])
        return {'by': 'iShares', 'what': 'NAV over its bitcoin price', 'bps': nav['value'] / lvl['value'],
                'as_of_date': f'{d[:4]}-{d[4:6]}-{d[6:]}', 'url': url}
    if basket.get('formattedValue'):
        return {'by': 'iShares', 'what': 'creation basket', 'bps': _num(basket['formattedValue']) / 40000,
                'as_of_date': _iso(basket.get('formattedAsOfDate') or ''), 'url': url}
    return None


READERS = {'MSTR': _read_strategy, 'XXI': _read_xxi, **{s: (lambda u=u: _read_ishares(u)) for s, u in ISHARES_URL.items()}}


def kind_of(p, tre):
    """('coin' | 'fund' | 'company', None) for bitcoin that counts, (None, why) for one that doesn't."""
    sym, cls, name = p['symbol'], p.get('class') or '', p.get('name') or ''
    if cls == 'Crypto':
        return ('coin', None) if is_coin(sym) else (None, 'another coin')
    if sym in PREFERRED or re.search(r'preferred', name, re.I):
        return None, 'Preferred stock: a set dividend, paid ahead of common stock. It owns no slice of the bitcoin.'
    fund = cls.endswith('ETF') or cls == 'Fund'
    if fund and (sym in SPOT or re.search(r'\bbitcoin\b', name, re.I) and not NOT_SPOT.search(name)):
        return 'fund', None
    if sym in tre:
        return 'company', None
    if fund:
        return None, 'Futures, leveraged or income fund: it follows the price with no set bitcoin per share.'
    return None, 'Not on the public list of bitcoin treasury companies, so its bitcoin per share is unknown.'


def is_coin(sym):
    """Bitcoin itself (BTC-USD): not the Grayscale fund whose ticker is BTC."""
    return sym.startswith('BTC-')


def _price(q):
    return (q or {}).get('regularMarketPrice')


def company(db, yahoo, sym, q, tre, btc):
    """A treasury company's bitcoin per common share once its debt and preferred stock are paid (cash counting toward
    them), the same before them, its shares, mNAV (what the company is valued at, debt and preferred included, over
    its bitcoin), and whether those are its own published figures. None when there is nothing to divide by."""
    pub = published(db, sym)
    px = _price(q)
    if pub:
        held, shares, owed = pub['held'], pub['shares'], pub['owed']
        mnav = pub.get('mnav') or ((shares * px + owed) / (held * btc) if px else None)
        return {'bps': max(held - owed / btc, 0.0) / shares, 'bps_gross': pub.get('bps_gross') or held / shares, 'held': held,
                'shares': shares, 'owed': owed, 'mnav': mnav, 'verified': True, 'source': {k: v for k, v in pub.items() if k not in ('held', 'shares', 'owed')}}
    cap = (q or {}).get('marketCap')
    if not (px and cap and sym in tre):
        return None
    shares, held = cap / px, tre[sym]['btc']
    cl = claims(db, yahoo, sym)
    owed = (cl.get('debt') or 0) + (cl.get('preferred') or 0) - (cl.get('cash') or 0) if cl else 0.0
    what = (f"CoinGecko's treasury list, the {cl['as_of']} balance sheet and Yahoo's share count" if cl
            else "CoinGecko's treasury list and Yahoo's share count, before any debt (no balance sheet)")
    return {'bps': max(held - owed / btc, 0.0) / shares, 'bps_gross': held / shares, 'held': held, 'shares': shares, 'owed': owed,
            'mnav': (cap + owed) / (held * btc), 'verified': False, 'claims': cl, 'source': {'by': 'Basis', 'what': what}}


def _held_value_share(q, tre, sym, btc):
    """The bitcoin's share of a company's market value, for a company that holds a little on the side."""
    px, cap = _price(q), (q or {}).get('marketCap')
    if not (px and cap and sym in tre and btc):
        return None
    return tre[sym]['btc'] * btc / cap, tre[sym]['btc'] / (cap / px)


# ---- the reading ------------------------------------------------------------------------------------------------------
def pace(cr):
    """The buying guide, from where the Crystal Ball puts Bitcoin: (key, label, times your usual, why)."""
    if not cr:
        return None
    p, real = cr['price'], cr.get('realized')
    top, bot, fair = cr.get('top') or {}, cr.get('bottom') or {}, cr.get('fair') or {}
    zone = (cr.get('zone') or {}).get('key')
    w = cr.get('weeks200') or {}
    under = w.get('now') is not None and w['now'] < 0
    rare = under and w.get('share') is not None and w['share'] <= RARE_WEEKS
    if zone == 'top' or top.get('lo') and p >= top['lo']:
        return {'key': 'stop', 'label': 'Stop buying', 'mult': 0,
                'why': 'Bitcoin is inside the range the Crystal Ball gives for the next top. Past tops came here; selling some into strength beats adding.'}
    if fair.get('hi') and p >= fair['hi']:
        return {'key': 'light', 'label': 'Buy light', 'mult': 0.5,
                'why': f"Bitcoin is over the high end of what the takes say it's worth now ({_usd(fair['hi'])}): half your usual."}
    if real and p <= real or bot.get('mid') and p <= bot['mid'] or rare:
        return {'key': 'max', 'label': 'Buy the most', 'mult': 3,
                'why': ('Bitcoin is under its realized price (what every coin last moved at), where every past bottom traded.'
                        if real and p <= real else _weeks_why(w) if rare
                        else f"Bitcoin is under the crowd's bottom ({_usd(bot['mid'])}).") + ' Three times your usual.'}
    if under:
        return {'key': 'heavy', 'label': 'Buy heavy', 'mult': 2,
                'why': f"Bitcoin is {-w['now'] * 100:.0f}% under its 200-week average ({_usd(w['w200'])}), where most past bottoms sat. Twice your usual."}
    if zone == 'bottom' or fair.get('lo') and p <= fair['lo']:
        near = f" and {(p / real - 1) * 100:.0f}% over its realized price ({_usd(real)})" if real and p / real < 1.25 else ''
        return {'key': 'heavy', 'label': 'Buy heavy', 'mult': 2,
                'why': f"Bitcoin is in the bottom zone{near}. Twice your usual; three times once it closes under the realized price."}
    return {'key': 'steady', 'label': 'Keep buying', 'mult': 1,
            'why': 'Between the bottom and fair value: your usual amount.'}


def _weeks_why(w):
    """How rare today's gap under the 200-week average is, among every weekly close since 2014."""
    when = f", all between {_month(w['lower_from'])} and {_month(w['lower_to'])}" if w.get('lower') and w.get('lower_from') != w.get('lower_to') else ''
    lower = f"only {w['lower']} of {w['weeks']} weekly closes since 2014 were lower{when}" if w.get('lower') else f"no weekly close since 2014 was lower"
    return f"Bitcoin is {-w['now'] * 100:.0f}% under its 200-week average ({_usd(w['w200'])}): {lower}."


def _month(iso):
    return datetime.strptime(iso, '%Y-%m-%d').strftime('%b %Y')


def _usd(v):
    return '$⁠' + (f'{v / 1e9:,.1f}B' if v >= 1e9 else f'{v / 1e6:,.1f}M' if v >= 1e6 else f'{v / 1000:,.1f}K' if v >= 10000 else f'{v:,.0f}')


def _crystal(cs):
    """The parts of the Crystal Ball's reading this page uses, or None while it is off or still reading."""
    if not cs or not cs.get('questions'):
        return None
    q = cs['questions']
    crowd = lambda k: {x: (q[k].get('crowd') or {}).get(x) for x in ('mid', 'lo', 'hi')} if q.get(k) and q[k].get('crowd') else {}
    wtd = lambda k: {x: (q[k].get('weighted') or {}).get(x) for x in ('mid', 'lo', 'hi')} if q.get(k) and q[k].get('weighted') else {}
    n = cs.get('now') or {}
    return {'price': cs['price'], 'as_of': cs.get('as_of'), 'zone': cs.get('phase'), 'realized': n.get('realized'),
            'balanced': n.get('balanced'), 'power': n.get('power'), 'w200': n.get('w200'), 'cvdd': n.get('cvdd'),
            'low': n.get('low_price'), 'low_date': n.get('low'), 'bottom_set': n.get('bottom_set'),
            'top_prev': n.get('top_price'), 'top_prev_date': n.get('top'),
            'top': crowd('top_price'), 'top_w': wtd('top_price'), 'top_date': crowd('top_date'),
            'bottom': crowd('bottom_price'), 'bottom_w': wtd('bottom_price'), 'bottom_date': crowd('bottom_date'),
            'fair': crowd('fair'), 'weeks200': {k: v for k, v in (cs.get('weeks200') or {}).items() if k not in ('series', 'under')} or None,
            'betas': {c['symbol']: c.get('beta') for c in ((cs.get('treasury') or {}).get('companies') or ()) if c.get('beta')}}


def _levels(cr, btc, bps_ref):
    """Prices worth a standing buy order: the Crystal Ball's levels under today's price, in Bitcoin and in the fund."""
    if not cr:
        return []
    cands = [('Realized price', cr.get('realized'), 'What every coin last moved at. Every past bottom closed under it.'),
             ('Crowd bottom', (cr.get('bottom') or {}).get('mid'), 'The middle of every take on where this bottom is.'),
             ('Weighted bottom', (cr.get('bottom_w') or {}).get('mid'), 'The takes again, weighted by how close each came on past cycles.'),
             ('Low end of the bottom range', (cr.get('bottom') or {}).get('lo'), 'The low end of where the takes put the bottom.'),
             ('Balanced price', cr.get('balanced'), 'Where the deepest bottoms (2015, 2018) found their floor.')]
    out = []
    for label, v, why in cands:
        if v and v < btc * 0.999 and all(abs(v / o['btc'] - 1) > 0.01 for o in out):
            out.append({'label': label, 'btc': v, 'fund': v * bps_ref if bps_ref else None, 'below': v / btc - 1, 'why': why})
    return sorted(out, key=lambda o: -o['btc'])


def _expiry_close(d):
    return datetime(d.year, d.month, d.day, 16, 0)


def calls(model, quotes, menu, rules, bps_of, btc_price, now=None):
    """Covered calls on the bitcoin held in shares, shortest expiry first: one contract per strike, as many strikes as
    there are 100-share lots not already covered, safest first. The safest is the highest strike that is still worth
    selling (at least the weekly target, scaled to the days, and 5 cents); the riskiest is the closest strike at or
    under a 30% chance of being called (delta); the rest are spread evenly between."""
    now = now or eastern_now().replace(tzinfo=None)
    today = now.date()
    lo = (rules.get('target_low') or optlib.DEFAULT_RULES['target_low']) / 100
    sym_rules = rules.get('symbols') or {}
    r = ((quotes.get('^IRX') or {}).get('regularMarketPrice') or 4.0) / 100
    out = []
    for p in model['positions']:
        sym = p['symbol']
        bps = bps_of.get(sym)
        if not bps or p.get('class') == 'Crypto' or p['qty'] < 100:
            continue
        rule = sym_rules.get(sym, {})
        accts = {a['id']: a for a in model['accounts'] if a.get('kind') != 'crypto'}
        free = 0
        for a in p['accounts']:
            if a['id'] not in accts:
                continue
            short = sum(int(-o['qty']) for o in accts[a['id']].get('options') or ()
                        if o.get('status') == 'open' and o['qty'] < 0 and o['right'] == 'C' and o.get('underlying') == sym)
            free += max(int(a['qty'] // 100) - short, 0)
        free -= int((rule.get('keep_uncovered') or 0) // 100)
        if rule.get('max_contracts') is not None:
            free = min(free, rule['max_contracts'])
        if free <= 0:
            continue
        try:
            exps = menu._expiries(sym)
        except Exception as e:
            out.append({'symbol': sym, 'error': f'No option chain ({str(e)[:60]})'})
            continue
        daily = len([d for d in exps if today <= d <= today + timedelta(days=7)]) >= 5     # calls expiring every weekday
        mins = now.hour * 60 + now.minute
        exps = [d for d in exps if d > today or d == today and now.weekday() < 5 and mins < SAME_DAY_CUTOFF]
        pick = None
        for exp in exps[:4]:                                   # the shortest expiry with something worth selling
            ch = menu._chain(sym, exp)
            if not ch:
                continue
            q = quotes.get(sym) or {}
            live = (q.get('marketState') or '') == 'REGULAR'
            s_last = _price(q) or ch['quote'].get('regularMarketPrice')
            if live:
                s = s_last
            elif sym in SPOT and btc_price:
                # a closed fund at Bitcoin's price now: it opens about there (the overnight estimate when there is one, so
                # the page shows one price for it)
                s = p['price'] if p.get('est') and p.get('price') else btc_price * bps
            else:
                s = p.get('price') or s_last         # a company doesn't follow Bitcoin one for one
            basis = p.get('avg_cost') if rule.get('calls_above_basis') else None
            t = max((_expiry_close(exp) - now).total_seconds(), 3600) / (365 * DAY)   # Bitcoin moves on weekends too
            days = max((exp - today).days, 1)
            need = lo * days / 7
            rows = []
            for o in ch['calls']:
                if o['strike'] <= s * 1.002 or basis and o['strike'] < basis:
                    continue
                prem, kind, delta, iv, bid, ask = optlib._price_of(o, s, 'C', t, r)
                if not bid or not prem:
                    continue
                y = prem / s
                rows.append({'strike': o['strike'], 'premium': prem, 'kind': kind, 'bid': bid, 'ask': ask, 'delta': delta,
                             'iv': iv, 'oi': o.get('openInterest'), 'volume': o.get('volume'), 'yield': y,
                             'week': y / days * 7, 'btc_at': o['strike'] / bps if sym in SPOT else None,
                             'away': o['strike'] / s - 1, 'worth': y >= need and prem >= MIN_PREMIUM,
                             'contract': o.get('contractSymbol'), 'sell': _sell_price(bid, ask)})
            worth = [x for x in rows if x['worth'] and x['delta'] is not None]
            if not worth:
                continue
            ladder = _ladder(worth, min(free, 6))
            pick = {'symbol': sym, 'expiry': exp.isoformat(), 'days': days, 'same_day': exp == today, 'price': s,
                    'price_last': s_last, 'live': live, 'from_btc': not live and sym in SPOT, 'basis_floor': basis, 'contracts': free, 'need': need, 'target_low': lo * 100,
                    'picks': ladder, 'chain': [x for x in rows if x['away'] <= 0.15][:24],
                    'expiries': [d.isoformat() for d in exps[:6]], 'daily': daily}
            break
        if pick:
            out.append(pick)
        else:
            floor = f" at or over your ${p['avg_cost']:,.2f} cost" if rule.get('calls_above_basis') and p.get('avg_cost') else ''
            out.append({'symbol': sym, 'error': f'Nothing{floor} in the next 4 expiries pays enough to be worth the cap on the shares.'})
    return out


def calls_alert(c):
    """The morning alert for a fund with calls expiring every weekday: the ladder for the shortest expiry worth
    selling, safest first, with the price to start each sell at."""
    legs = [x for x in c['picks'] if x.get('sell')]
    n = sum(x['n'] for x in legs)
    day = 'today' if c['same_day'] else f"{int(c['expiry'][5:7])}/{int(c['expiry'][8:])}"
    strike = lambda v: f'{v:.2f}'.removesuffix('.00')
    text = ', '.join((f"{x['n']}x " if x['n'] > 1 else '') + f"${strike(x['strike'])} at ${x['sell']['start']:.2f}" for x in legs)
    body = ('' if c['same_day'] else 'Nothing expiring today pays enough. ') + \
        f"Safest first: {text}. Start there and come down a cent at a time to the bid. About ${sum(x['n'] * x['sell']['start'] * 100 for x in legs):,.0f} for all {n}."
    return {'title': f"{c['symbol']} calls for {day}", 'body': body, 'url': '/bitcoin', 'tag': 'btccalls'}


def forget():
    """Read the published figures again on the next look (the page's Refresh)."""
    _VER.clear()


def _ladder(worth, n):
    """n calls, one per lot, safest first: from the highest strike worth selling down to the closest one at or under
    TOP_DELTA, evenly apart in delta. With fewer strikes than lots in that range, the next closer strikes up to
    STRETCH_DELTA join it; with fewer still, the safest takes the extra contracts."""
    rows = sorted(worth, key=lambda x: -x['strike'])                    # safest first
    pool = [x for x in rows if x['delta'] <= TOP_DELTA] or rows[:1]
    for x in rows[len(pool):]:
        if len(pool) >= n or x['delta'] > STRETCH_DELTA:
            break
        pool.append(x)
    if n == 1:
        out = [{**pool[0], 'n': 1}]
    elif len(pool) <= n:
        out = [{**x, 'n': 1} for x in pool]
    else:
        lo, hi = pool[0]['delta'], pool[-1]['delta']
        out, used = [], set()
        for i in range(n):
            w = lo + (hi - lo) * i / (n - 1)
            c = min((x for x in pool if x['strike'] not in used), key=lambda x: abs(x['delta'] - w))
            out.append({**c, 'n': 1})
            used.add(c['strike'])
        out.sort(key=lambda x: -x['strike'])
    out[0]['n'] += n - sum(x['n'] for x in out)
    return out


def _sell_price(bid, ask):
    """A sell limit: start at the middle (rounded up a cent when it falls between), walk down a cent at a time, no
    lower than the bid."""
    if not bid or not ask or ask < bid:
        return None
    mid = (bid + ask) / 2
    start = math.ceil(mid * 100 - 1e-9) / 100
    return {'start': round(min(start, ask), 2), 'last': round(bid, 2), 'step': 0.01}


def state(db, yahoo, model, quotes, crystal_state, menu, rules, alert_line=0.0, lite=False):
    """The Bitcoin page. lite leaves out the option chains and the option income (the Crystal Ball page only needs the
    sats and what they cost)."""
    tre = treasury(db)
    btcq = quotes.get('BTC-USD') or {}
    if not _price(btcq):
        try:
            btcq = yahoo.quotes(['BTC-USD']).get('BTC-USD') or {}
        except Exception:
            btcq = {}
    btc = _price(btcq)
    if not btc:
        return {'error': "No Bitcoin price yet. Try again in a minute."}
    cr = _crystal(crystal_state)
    margin_rows = {}
    for mg in model.get('margin') or ():
        for r in mg['rows']:
            margin_rows.setdefault(r['symbol'], r['pct'])
    over = db.setting('maintenance', {}) or {}

    rows, left, also = [], [], []
    bps_of, extra_q = {}, {}
    want = [p for p in model['positions']]
    held_syms = set(model.get('btc_held') or {})
    missing = [s for s in held_syms | {'IBIT'} if s not in quotes and not is_coin(s)]
    if missing:
        try:
            extra_q = yahoo.quotes(missing)
        except Exception:
            extra_q = {}
    qq = lambda s: quotes.get(s) or extra_q.get(s) or {}
    for p in want:
        kind, why = kind_of(p, tre)
        sym = p['symbol']
        if p.get('type') != BITCOIN and kind != 'company':
            continue
        if p.get('type') != BITCOIN:                            # a company holding a little bitcoin on the side
            hv = _held_value_share(qq(sym), tre, sym, btc)
            if hv and hv[0] < 1 / 3:
                also.append({'symbol': sym, 'name': p['name'], 'sats': p['qty'] * hv[1] * COIN, 'share': hv[0],
                             'btc': tre[sym]['btc']})
            continue
        row = {'symbol': sym, 'name': p['name'], 'kind': kind, 'qty': p['qty'], 'value': p['value'], 'price': p.get('price'),
               'est': p.get('est'), 'accounts': [a['account'] for a in p['accounts']], 'maint': margin_rows.get(sym),
               'cost': p['cost'] if p.get('cost_complete') and p.get('cost') else None}
        if kind == 'coin':
            row.update(bps=1.0, how='a coin', sats=p['qty'] * COIN, verified=True,
                       source={'by': 'your broker', 'what': 'coins held'})
        elif kind == 'fund':
            pub = published(db, sym)
            fb = fund_bps(db, yahoo, sym)
            if pub:
                row.update(bps=pub['bps'], how=f"{pub['by']}, {pub['what']}", verified=True, source=pub,
                           measured=fb[1] if fb else None, sats=p['qty'] * pub['bps'] * COIN, issuer=SPOT.get(sym))
            elif fb:
                row.update(bps=fb[1], how=f"measured from {fb[2]:,} readings of its price against Bitcoin's", measured_at=fb[0],
                           verified=False, source={'by': 'Basis', 'what': f"measured from {fb[2]:,} readings of its price against Bitcoin's", 'as_of': fb[0]},
                           sats=p['qty'] * fb[1] * COIN, issuer=SPOT.get(sym))
            else:
                left.append({**row, 'why': 'No prices yet to measure its bitcoin per share.'})
                continue
        elif kind == 'company':
            co = company(db, yahoo, sym, qq(sym), tre, btc)
            if not co:
                left.append({**row, 'why': 'No market value from Yahoo yet to divide its bitcoin by.'})
                continue
            row.update(bps=co['bps'], bps_gross=co['bps_gross'], shares=co['shares'], mnav=co['mnav'], held=co['held'], owed=co['owed'],
                       claims=co.get('claims'), verified=co['verified'], source=co['source'],
                       how=f"{co['held']:,.0f} BTC, less {_usd(co['owed'])} owed first, over {co['shares'] / 1e6:,.0f}M shares" if co['owed'] > 0
                       else f"{co['held']:,.0f} BTC over {co['shares'] / 1e6:,.0f}M shares",
                       sats=p['qty'] * co['bps'] * COIN, sats_gross=p['qty'] * co['bps_gross'] * COIN,
                       beta=(cr or {}).get('betas', {}).get(sym))
        else:
            left.append({**row, 'why': why})
            continue
        bps_of[sym] = row['bps']
        rows.append(row)
    for m in model.get('manual') or ():
        if is_coin(m.get('symbol') or '') and m.get('qty') and not m.get('liability'):
            rows.append({'symbol': 'BTC-USD', 'name': m.get('name') or 'Bitcoin', 'kind': 'coin', 'qty': m['qty'],
                         'value': m.get('value_now'), 'price': btc, 'accounts': ['Entered by hand'], 'bps': 1.0,
                         'how': 'a coin', 'sats': m['qty'] * COIN, 'verified': None, 'source': {'by': 'you', 'what': 'entered by hand'},
                         'cost': m.get('cost') or None})
    for r in rows:
        r['btc_value'] = r['sats'] / COIN * btc
        r['premium'] = r['value'] / r['btc_value'] - 1 if r.get('value') and r['btc_value'] and r['kind'] == 'company' else None
    for r in rows:
        r['paid'] = r['cost'] / (r['sats'] / COIN) if r.get('cost') and r['sats'] else None
    rows.sort(key=lambda r: -r['sats'])
    total = sum(r['sats'] for r in rows)
    gross = sum(r.get('sats_gross') or r['sats'] for r in rows)
    by_kind = {k: sum(r['sats'] for r in rows if r['kind'] == k) for k in ('coin', 'fund', 'company')}

    # IBIT stands in for "a spot fund" in the levels and the wrappers even when you don't hold it
    ref = next((r['symbol'] for r in rows if r['kind'] == 'fund'), 'IBIT')
    if ref not in bps_of:
        v = fund_figure(db, yahoo, ref)
        if v:
            bps_of[ref] = v
    for sym in held_syms - set(bps_of):
        if is_coin(sym):
            continue
        if sym in SPOT:
            v = fund_figure(db, yahoo, sym)
            if v:
                bps_of[sym] = v
        elif sym in tre or sym in READERS:
            co = company(db, yahoo, sym, qq(sym), tre, btc)
            if co:
                bps_of[sym] = co['bps']
    stack = _stack(model, bps_of, rows, total, None if lite else _btc_daily(yahoo), btc)

    out = {'at': time.time(), 'btc': btc, 'btc_change': btcq.get('regularMarketChangePercent'),
           'rows': rows, 'left_out': left, 'also': also, 'sats': total, 'sats_gross': gross if gross > total else None,
           'sats_verified': sum(r['sats'] for r in rows if r.get('verified')),
           'by_kind': by_kind, 'value': sum(r['btc_value'] for r in rows), 'market_value': sum(r.get('value') or 0 for r in rows),
           'even_share': 21e6 / WORLD * COIN, 'stack': stack, 'crystal': cr, 'crystal_on': bool(crystal_state and crystal_state.get('on')),
           'ref': ref, 'ref_bps': bps_of.get(ref)}
    out['cost'] = average_cost(rows, btc)
    out['pace'] = pace(cr)
    out['levels'] = _levels(cr, btc, bps_of.get(ref))
    out['wrappers'] = _wrappers(rows, ref, bps_of, qq, btc, over, margin_rows)
    out['margin'] = _margin_room(model, rows, ref, bps_of, over, margin_rows, btc, alert_line, cr)
    out['projection'] = _projection(cr, total, btc) if cr else None
    btc_syms = {p['symbol'] for p in model['positions'] if p.get('type') == BITCOIN} | BTC_KNOWN | held_syms | \
        {s for s, g in type_groups(db).items() if g == BITCOIN}
    if lite:
        return out
    try:
        out['income'] = option_income(model, btc_syms, _btc_daily(yahoo), btc)
    except Exception as e:
        out['income'] = {'error': f'Option income unavailable ({str(e)[:80]})'}
    try:
        out['calls'] = calls(model, quotes, menu, rules, bps_of, btc) if model.get('sells_options') else []
    except Exception as e:
        out['calls'] = [{'symbol': '', 'error': f'Option chains unavailable ({str(e)[:80]})'}]
    return out


def average_cost(rows, btc):
    """What you paid for each bitcoin you hold now: every holding's cost over its bitcoin today. A fund's bitcoin per
    share barely moves (its fee takes a sliver a day); a company's is what a share owns after its debt and preferred
    stock, which moves with Bitcoin's price, so a company's cost per bitcoin moves a little with it. Holdings whose
    cost isn't known are left out, and 'share' says how much of the stack the average covers."""
    known = [r for r in rows if r.get('paid')]
    held = sum(r['sats'] for r in known) / COIN
    if not held:
        return None
    cost = sum(r['cost'] for r in known)
    total = sum(r['sats'] for r in rows) / COIN
    return {'avg': cost / held, 'btc': held, 'cost': cost, 'share': held / total if total else None, 'gain': held * btc / cost - 1,
            'by': [{'symbol': r['symbol'], 'kind': r['kind'], 'paid': r['paid'], 'btc': r['sats'] / COIN} for r in known]}


def _co_bps(r, btc):
    """A company's bitcoin per share at a Bitcoin price, from today's balance sheet: its debt and preferred are in
    dollars, so as Bitcoin falls they claim more of its bitcoin."""
    held, shares = r.get('held'), r.get('shares')
    if not (held and shares and btc):
        return None
    return max(held - (r.get('owed') or 0.0) / btc, 0.0) / shares


def _stack(model, bps_of, rows, total, closes=None, btc=None):
    """Sats held each day, two ways. 'sats': each day's shares and coins at that day's bitcoin per share: a fund's is
    today's (it only shrinks by its fee), a company's is today's moved by that day's Bitcoin close (its debt and preferred
    are in dollars; today's balance sheet, so share issuance before now is not in it). 'trades': at today's bitcoin per
    share, so only buying and selling moves it. 'by' is each holding's sats, 'events' each day a holding's count changed
    and what that added, and 'from_trades' / 'from_shares' split each day's change between buying and selling and a
    share's bitcoin moving."""
    held = model.get('btc_held') or {}
    dates = (model.get('history') or {}).get('dates') or []
    if not dates:
        return None
    byrow = {r['symbol']: r for r in rows}
    per = []
    for sym, chg in held.items():
        now_bps = 1.0 if is_coin(sym) else bps_of.get(sym)
        if not now_bps:
            continue
        r = byrow.get(sym) or {}
        base = _co_bps(r, btc) if r.get('kind') == 'company' and closes else None
        per.append({'sym': sym, 'chg': chg, 'bps': now_bps, 'base': base, 'row': r, 'i': 0, 'q': 0.0})
    sats, trades, from_t, from_s, events = [], [], [], [], []
    by = {p['sym']: [] for p in per}
    last_close, prev = None, None
    for d in dates:
        last_close = (closes or {}).get(d) or last_close
        tot = tr = ft = 0.0
        for p in per:
            q0 = p['q']
            while p['i'] < len(p['chg']) and p['chg'][p['i']][0] <= d:
                p['q'] = p['chg'][p['i']][1]
                p['i'] += 1
            bps = p['bps']
            if p['base'] and last_close:
                now = _co_bps(p['row'], last_close)
                bps = p['bps'] * now / p['base'] if now is not None and p['base'] > 0 else bps
            v = p['q'] * bps * COIN
            by[p['sym']].append(round(v))
            tot += v
            tr += p['q'] * p['bps'] * COIN
            if p['q'] != q0:
                add = (p['q'] - q0) * bps * COIN
                ft += add
                events.append({'date': d, 'symbol': p['sym'], 'qty': round(p['q'] - q0, 6), 'sats': round(add)})
        from_t.append(round(ft))
        from_s.append(round(tot - (prev if prev is not None else tot) - ft))
        prev = tot
        sats.append(tot)
        trades.append(tr)
    if sats:                                                 # today: with shares the broker shows that activity hasn't yet
        from_s[-1] += round(total - sats[-1])
        sats[-1] = total
    first = next((i for i, v in enumerate(sats) if v > 0), None)
    if first is None:
        return None
    return {'dates': dates[first:], 'sats': [round(v) for v in sats[first:]], 'trades': [round(v) for v in trades[first:]],
            'by': {k: v[first:] for k, v in by.items() if any(v[first:])}, 'from_trades': from_t[first:], 'from_shares': from_s[first:],
            'events': [e for e in events if e['date'] >= dates[first]]}


# ---- the stack as it moves: a reading every few minutes (server.py's worker), for the page's day and week views ----
STACK_EVERY = 240                     # seconds between readings
STACK_KEEP = 120 * 86400              # readings kept


def record_stack(db, d):
    """Keep this reading of the stack: the total, Bitcoin's price, and each holding's count and bitcoin per share."""
    if not d or not d.get('rows'):
        return
    db.x('CREATE TABLE IF NOT EXISTS btc_stack (ts INTEGER PRIMARY KEY, sats REAL, data TEXT)')
    now = int(time.time())
    last = db.one('SELECT ts FROM btc_stack ORDER BY ts DESC LIMIT 1')
    if last and now - last['ts'] < STACK_EVERY:
        return
    by = {r['symbol']: [round(r['qty'] or 0.0, 8), r['bps'] if r['kind'] != 'coin' else 1.0] for r in d['rows'] if r.get('qty')}
    db.x('INSERT OR REPLACE INTO btc_stack (ts, sats, data) VALUES (?, ?, ?)',
         (now, d['sats'], json.dumps({'btc': d.get('btc'), 'by': by}, separators=(',', ':'))))
    db.x('DELETE FROM btc_stack WHERE ts < ?', (now - STACK_KEEP,))


def stack_points(db, since=0):
    """The readings since `since` (unix seconds): [[ts, sats, btc, {symbol: [qty, bitcoin per share]}], ...]."""
    db.x('CREATE TABLE IF NOT EXISTS btc_stack (ts INTEGER PRIMARY KEY, sats REAL, data TEXT)')
    out = []
    for r in db.q('SELECT ts, sats, data FROM btc_stack WHERE ts > ? ORDER BY ts', (int(since),)):
        x = json.loads(r['data'])
        out.append([r['ts'], round(r['sats']), x.get('btc'), x.get('by') or {}])
    return out


def _wrappers(rows, ref, bps_of, qq, btc, over, margin_rows):
    """Ways to add bitcoin side by side: what a bitcoin costs through each (against Bitcoin's own price), the margin it
    takes (maintenance), and how many sats each $1 of that maintenance holds."""
    syms = [ref] + [r['symbol'] for r in rows if r['kind'] in ('fund', 'company') and r['symbol'] != ref]
    seen, out = set(), []
    byrow = {r['symbol']: r for r in rows}
    for sym in syms:
        if sym in seen or sym not in bps_of:
            continue
        seen.add(sym)
        q = qq(sym)
        r = byrow.get(sym) or {}
        px = r.get('price') or _price(q)
        if not px:
            continue
        trading = (q.get('marketState') or '') == 'REGULAR'
        m = (float(over[sym]) / 100) if sym in over else margin_rows.get(sym)
        per_btc = px / bps_of[sym]
        sats_per_usd = bps_of[sym] / px * COIN
        kind = r.get('kind') or ('company' if sym not in SPOT else 'fund')
        out.append({'symbol': sym, 'kind': kind, 'price': px, 'per_btc': per_btc,
                    'vs_spot': per_btc / btc - 1 if kind == 'company' or trading else None,
                    'maint': m, 'maint_known': sym in over, 'sats_per_usd': sats_per_usd,
                    'sats_per_maint': sats_per_usd / m if m else None, 'beta': r.get('beta'),
                    'mnav': r.get('mnav'), 'verified': r.get('verified'), 'held': sym in byrow})
    out.append({'symbol': 'BTC-USD', 'kind': 'coin', 'price': btc, 'per_btc': btc, 'vs_spot': 0.0, 'maint': None,
                'sats_per_usd': COIN / btc, 'sats_per_maint': None, 'held': 'BTC-USD' in byrow})
    return out


def _margin_room(model, rows, ref, bps_of, over, margin_rows, btc, alert_line, cr):
    """For the margin account holding the most bitcoin: how much more of the reference fund fits before the margin
    alert line, and how far Bitcoin alone can fall (everything else held still) before a margin call, now and after
    that buy. Companies fall by their beta to Bitcoin (1.5 when unknown)."""
    margins = {mg['account']: mg for mg in model.get('margin') or ()}
    uniq = list({r['symbol']: r for r in reversed(rows)}.values())
    best, best_v = None, 0.0
    for name, mg in margins.items():
        v = sum(a['value'] or 0 for r in uniq for a in _acct_rows(model, r['symbol']) if a['account'] == name)
        if v > best_v:
            best, best_v = mg, v
    if not best:
        return None
    exposure = 0.0                                             # equity lost per 1.0 of Bitcoin's fall
    for r in uniq:
        for a in _acct_rows(model, r['symbol']):
            if a['account'] != best['account']:
                continue
            beta = 1.0 if r['kind'] in ('coin', 'fund') else (r.get('beta') or 1.5)
            m = margin_rows.get(r['symbol']) or 0.25
            exposure += (a['value'] or 0) * beta * (1 - m)
    excess = best['excess']
    m_ref = (float(over[ref]) / 100) if ref in over else margin_rows.get(ref) or 0.25
    room = max(excess - alert_line, 0.0) / m_ref if m_ref else 0.0
    drop_now = excess / exposure if exposure > 0 else None
    out = {'account': best['account'], 'excess': excess, 'alert_line': alert_line, 'ref': ref, 'ref_maint': m_ref,
           'room': room, 'room_sats': room / btc * COIN, 'drop_now': drop_now, 'btc_at_call': btc * (1 - drop_now) if drop_now is not None and drop_now < 1 else None}
    # buying half the room on margin: the loan grows, so does what a fall takes
    half = room / 2
    if half > 0:
        ex2 = excess - half * m_ref
        e2 = exposure + half * (1 - m_ref)
        out['half'] = {'amount': half, 'drop': ex2 / e2 if e2 > 0 else None}
    lows = [(cr or {}).get('bottom', {}).get('mid'), (cr or {}).get('bottom_w', {}).get('mid')]
    out['crowd_bottom_fall'] = [1 - v / btc for v in lows if v]
    return out


def _acct_rows(model, sym):
    p = next((x for x in model['positions'] if x['symbol'] == sym), None)
    return (p or {}).get('accounts') or []


def _projection(cr, sats, btc):
    """What the sats come to at the Crystal Ball's next top and bottom (no buying or selling between)."""
    top, td = cr.get('top') or {}, cr.get('top_date') or {}
    if not top.get('mid'):
        return None
    btc_held = sats / COIN
    yrs = (date.fromisoformat(td['mid']) - date.today()).days / 365.25 if td.get('mid') else None
    out = {'top': {k: btc_held * v for k, v in top.items() if v},
           'top_price': top, 'top_w': cr.get('top_w'), 'top_date': td, 'years': yrs, 'times': top['mid'] / btc,
           'yearly': (top['mid'] / btc) ** (1 / yrs) - 1 if yrs and yrs > 0.2 else None, 'now': btc_held * btc}
    b = cr.get('bottom') or {}
    if b.get('mid') and not cr.get('bottom_set'):
        out['bottom'] = {'price': b['mid'], 'value': btc_held * b['mid'], 'fall': b['mid'] / btc - 1,
                         'w_price': (cr.get('bottom_w') or {}).get('mid'), 'date': cr.get('bottom_date')}
    prev = cr.get('top_prev')
    if prev:
        out['last_top'] = {'price': prev, 'date': cr.get('top_prev_date'), 'value': btc_held * prev}
    return out


def _btc_daily(yahoo):
    """Bitcoin's daily close since 2021, kept 12 hours: what a dollar of premium bought in sats the day it was earned."""
    if time.time() - _BTC_DAILY[0] > 12 * 3600 or not _BTC_DAILY[1]:
        try:
            bars = yahoo.history('BTC-USD', '2021-01-01')['bars']
            _BTC_DAILY[:] = [time.time(), {d: c for d, c, _ in bars if c}]
        except Exception:
            _BTC_DAILY[0] = time.time() - 11 * 3600          # try again in an hour
    return _BTC_DAILY[1]


def _und(s):
    return (s or '').rstrip('0123456789') or s


def option_income(model, syms, closes, btc):
    """Calls and puts sold on bitcoin funds and companies, closed and open: what they kept, by stock and by month, and
    in sats at Bitcoin's close the day each one ended. These are in the Options totals too; this is the bitcoin part.
    Bought options are trades, not income, and are left out here as on the Income page."""
    today = date.today()
    yr_ago, ytd = (today - timedelta(days=365)).isoformat(), f'{today.year}-01-01'
    days = sorted(closes)

    def close_on(d):
        if d in closes:
            return closes[d]
        i = bisect.bisect_right(days, d) - 1
        return closes[days[i]] if i >= 0 else None

    rows = [r for a in model['accounts'] for r in a.get('opt_realized') or () if r.get('short') and _und(r['underlying']) in syms]
    longs = [r for a in model['accounts'] for r in a.get('opt_realized') or () if not r.get('short') and _und(r['underlying']) in syms]
    by_sym, by_month = {}, {}
    total = {'pnl': 0.0, 'ttm': 0.0, 'ytd': 0.0, 'sats': 0.0, 'n': 0.0, 'won': 0, 'rows': 0, 'calls': 0.0, 'puts': 0.0}
    for r in rows:
        sym = _und(r['underlying'])
        px = close_on(r['date'])
        sat = r['pnl'] / px * COIN if px else 0.0
        right = r.get('right') or (r['key'].split(' ')[2] if r['key'].count(' ') >= 3 else '')
        b = by_sym.setdefault(sym, {'symbol': sym, 'pnl': 0.0, 'ttm': 0.0, 'ytd': 0.0, 'sats': 0.0, 'n': 0.0, 'won': 0, 'rows': 0,
                                    'first': r['date'], 'last': r['date']})
        for t in (b, total):
            t['pnl'] += r['pnl']
            t['sats'] += sat
            t['n'] += r['qty'] or 0
            t['rows'] += 1
            t['won'] += r['pnl'] > 0
            if r['date'] > yr_ago:
                t['ttm'] += r['pnl']
            if r['date'] >= ytd:
                t['ytd'] += r['pnl']
        total['calls' if right == 'C' else 'puts'] += r['pnl']
        b['first'], b['last'] = min(b['first'], r['date']), max(b['last'], r['date'])
        mo = by_month.setdefault(r['date'][:7], {'month': r['date'][:7], 'pnl': 0.0, 'sats': 0.0})
        mo['pnl'] += r['pnl']
        mo['sats'] += sat
    for t in [total, *by_sym.values()]:
        t['win_rate'] = t['won'] / t['rows'] if t['rows'] else None
    opened = []
    for a in model['accounts']:
        for o in a.get('options') or ():
            if o.get('status') == 'open' and o['qty'] < 0 and _und(o['underlying']) in syms:
                got = -(o.get('cost') or 0)
                opened.append({'key': o['key'], 'symbol': _und(o['underlying']), 'right': o['right'], 'strike': o['strike'],
                               'expiry': o['expiry'], 'qty': -o['qty'], 'received': got, 'value': o.get('value'),
                               'pnl': o.get('pnl') if o.get('quoted') else None, 'account': a['name'],
                               'sats': got / btc * COIN if btc else None})
    opened.sort(key=lambda x: (x['expiry'], x['symbol']))
    all_ttm = (model.get('options') or {}).get('short_ttm')
    return {'total': total, 'by_symbol': sorted(by_sym.values(), key=lambda x: -x['pnl']),
            'months': sorted(by_month.values(), key=lambda x: x['month']), 'open': opened,
            'open_received': sum(x['received'] for x in opened), 'share_ttm': total['ttm'] / all_ttm if all_ttm and all_ttm > 0 else None,
            'all_ttm': all_ttm, 'bought': {'pnl': sum(r['pnl'] for r in longs), 'n': len(longs)}, 'since': min((r['date'] for r in rows), default=None)}

