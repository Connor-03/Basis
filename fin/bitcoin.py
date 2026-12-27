"""Bitcoin, all of it (the Bitcoin tab, /bitcoin, switched on in Data and Settings): the sats held as coins, in spot
bitcoin funds and through bitcoin treasury companies; the stack over time; and covered calls on the bitcoin you hold in
shares, shortest expiry first (IBIT has calls expiring every weekday, so most mornings that is the same day).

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
  Calculated: bitcoin, shares, debt, preferred and cash all from its own SEC filing, on one date, where the filing has
  them. Else an estimate: the bitcoin it holds (CoinGecko's public treasury list) less its debt and preferred, less cash
  (Yahoo's latest quarterly balance sheet, in bitcoin at today's price), over its shares (Yahoo's market value over
  price, which counts every class of share), and the page says how old the debts are. Cash over the debt is not bitcoin
  and adds none. Debt, preferred and cash have to come from the same balance sheet, in US dollars; with one missing, a
  known financing since, or share classes that can't be added up, the net is unknown and the holding isn't counted. A
  share count that disagrees with the market's gets a warning beside the figure. An unknown holding still falls with Bitcoin in the margin estimate, and its shares can still carry calls.
Preferred stock (STRC and the like) pays a set dividend and owns no slice of the bitcoin; futures and leveraged funds
follow the price with no set bitcoin per share. Both are listed, not counted.

Options you bought on these (calls on IBIT, MSTR, Strive and the like) are counted apart, as temporary sats: the bitcoin
in a contract's 100 shares times its delta, how much it moves with the stock now (from the volatility its own price
implies), until it expires. 'Up to' is all 100 shares' bitcoin, what a call that ends in the money comes to. One on a
stock whose bitcoin per share isn't known is listed as not counted.
"""
import bisect
import html
import json
import math
import re
import statistics
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import fx, options as optlib
from .analytics import BITCOIN, BTC_KNOWN, type_groups
from .engine import closes as option_closes
from .market import close_time, eastern, eastern_now, trading_day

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
MIN_PREMIUM = 0.05             # a call paying under 5 cents a share isn't worth the cap on the shares
TOP_DELTA = 0.30               # the highest delta of a covered call offered
STRETCH_DELTA = 0.40           # ...up to 0.40 when that leaves fewer strikes than lots to sell

VERIFIED_TTL = {'MSTR': 600, 'XXI': 6 * 3600, 'IBIT': 6 * 3600}    # how often each source is read again
STALE = 4 * DAY                # a published figure older than this falls back to the calculated one
STRATEGY_URL = 'https://api.strategy.com/btc/bitcoinKpis'
ISHARES_URL = {'IBIT': 'https://www.ishares.com/us/products/333011/ishares-bitcoin-trust-etf'}
XXI_URL = 'https://twentyonecapital.com/'
GECKO_URL = 'https://api.coingecko.com/api/v3/companies/public_treasury/bitcoin'

_RATIO = {}                    # symbol -> (at, bitcoin per share, readings)
_VER = {}                      # symbol -> (read at, published figures or None)
_BTC_DAILY = [0, {}]           # (fetched at, {date: Bitcoin's close})
_BARS = {}                     # symbol -> (at, {unix: close})


def _http(url, timeout=40, raw=False):
    r = urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=timeout)
    b = r.read()
    return b.decode('utf-8', 'replace') if raw else json.loads(b)


def _yahoo_symbol(s):
    s = (s or '').strip()
    return s[:-3] if s.endswith('.US') else s


def _fit(xs, ys):
    """Least squares y = a + b x: (a, b, r2), or None."""
    pts = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pts)
    if n < 2:
        return None
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    syy = sum((p[1] - my) ** 2 for p in pts)
    if sxx <= 0:
        return None
    b = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx
    return my - b * mx, b, (b * b * sxx / syy if syy > 0 else 1.0)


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
            g = _http(GECKO_URL)
            lst = {_yahoo_symbol(c['symbol']): {'name': c.get('name'), 'btc': c['total_holdings']}
                   for c in g.get('companies') or [] if c.get('symbol') and c.get('total_holdings')}
            if lst:
                t = {'at': time.time(), 'list': lst}
                db.set_setting('btc_treasury', t)
        except Exception:
            pass                                            # keep yesterday's list
    return t.get('list') or {}


CLAIMS = {'quarterlyTotalDebt': 'debt', 'quarterlyPreferredStock': 'preferred', 'quarterlyCashAndCashEquivalents': 'cash'}


def claims(db, yahoo, sym):
    """What a company owes ahead of its common shares, from its latest quarterly balance sheet: {'debt', 'preferred',
    'cash', 'as_of', 'currency', 'missing'}, all from that one date, kept a day. missing lists the figures it doesn't
    have: a reported zero is a figure, no figure is not zero. None when Yahoo has no balance sheet for it."""
    keep = db.setting('btc_claims', {}) or {}
    c = keep.get(sym)
    if c and 'missing' not in c:                            # read before figures had to share a date
        c = None
    if c and time.time() - (c.get('at') or 0) < DAY:
        return c if c.get('as_of') else None
    try:
        d = yahoo._get(f'https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{urllib.parse.quote(sym)}'
                       f'?symbol={urllib.parse.quote(sym)}&type={",".join(CLAIMS)}&period1={int(time.time()) - 400 * DAY}&period2={int(time.time())}')
        out = {'at': time.time(), **read_claims((d.get('timeseries') or {}).get('result') or ())}
    except Exception:
        return c if c and c.get('as_of') else None
    keep[sym] = out
    db.set_setting('btc_claims', keep)
    return out if out.get('as_of') else None


def read_claims(result):
    """The latest balance sheet in Yahoo's rows, one date only (see claims)."""
    by = {}                                                  # date -> {figure: (amount, currency)}
    for r in result:
        t = ((r.get('meta') or {}).get('type') or [None])[0]
        for v in r.get(t) or ():
            amount = ((v or {}).get('reportedValue') or {}).get('raw')
            if t in CLAIMS and amount is not None:
                by.setdefault(v['asOfDate'], {})[CLAIMS[t]] = (amount, fx.code(v.get('currencyCode')))
    if not by:
        return {'missing': list(CLAIMS.values())}
    day = max(by)
    got, curs = by[day], {c for _, c in by[day].values()}
    return {'as_of': day, 'currency': curs.pop() if len(curs) == 1 else 'mixed', 'missing': [k for k in CLAIMS.values() if k not in got],
            **{k: v for k, (v, _) in got.items()}}


SHARES_DIFFER = 0.05           # the filing's share count and the market's this far apart: a warning beside the figure, never a verdict


def _net_unknown(cl):
    """Why a company's bitcoin after its debt and preferred stock can't be worked out, or None when it can. No preferred
    stock figure stays unknown even when total equity and common equity are the same: preferred that can be redeemed sits
    outside equity. Only a filing that says there is none makes it zero (_from_filing)."""
    if not cl:
        return 'no balance sheet to read its debt and preferred stock from'
    if cl['missing']:
        names = {'debt': 'debt', 'preferred': 'preferred stock', 'cash': 'cash'}
        return f"no {' or '.join(names[k] for k in cl['missing'])} figure in the {cl['as_of']} balance sheet"
    if cl['currency'] != 'USD':
        return f"its {cl['as_of']} balance sheet is not in US dollars"
    return None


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
    k = _http(STRATEGY_URL, timeout=15)['results']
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
    t = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', _http(XXI_URL, timeout=20, raw=True))))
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
    t = html.unescape(_http(url, timeout=25, raw=True))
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


def _from_filing(cl, filing):
    """A Yahoo balance sheet with the one thing only the company's filing can settle: that it has no preferred stock."""
    if cl and filing and filing.get('preferred_none') and cl['missing'] == ['preferred'] and cl.get('as_of') == filing.get('as_of'):
        return {**cl, 'missing': [], 'preferred': 0}
    return cl


def _through(day):
    """What a figure worked out from an older balance sheet can't show."""
    d = date.fromisoformat(day)
    return f'Financing figures through {d:%b} {d.day}, {d.year}. Later borrowing or share issues may change this estimate.'


def _shares_warn(filing, market, uses):
    """A warning when the filing's share count and the market's (its value over its price) disagree, or None. The gap can be
    shares issued or bought back since, a class one of them leaves out, or bad data: it can't tell which."""
    gap = market / filing['shares'] - 1
    if abs(gap) < SHARES_DIFFER:
        return None
    return (f"The market's share count is {abs(gap) * 100:.0f}% {'higher' if gap > 0 else 'lower'} than the one in its {filing['as_of']} filing: "
            f"shares issued or bought back since, a share class one of them leaves out, or a bad count. This figure uses the {uses}'s.")


def company(db, yahoo, sym, q, tre, btc, filing=None):
    """A treasury company's bitcoin per common share once its debt and preferred stock are paid (cash counting toward
    them, never adding bitcoin), the same before them, its shares, mNAV (what the company is valued at, debt and
    preferred included, over its bitcoin), and whether those are its own published figures. When what it owes isn't all
    known, 'net_unknown' says why and bps, owed and mnav are None. None when there is nothing to divide by.

    filing: the company's own SEC filing, every figure on its reporting date and in US dollars: {'held': bitcoin,
    'shares': common shares that own the bitcoin, in today's share terms (a split since then already in), or None when it
    has several classes that can't be added up, 'debt', 'preferred' (redeemable preferred outside equity counted too),
    'cash', 'as_of': 'YYYY-MM-DD', 'preferred_none': True when it says there is no preferred stock, 'later': a material
    financing known since then that these figures leave out, in words that finish "since its 2026-09-30 figures, ..."}.
    Any other figure it does not have is None or left out.

    In order: the company's published figures; the filing's, when it has them all, on its one date ('through'); an
    estimate from CoinGecko's bitcoin, today's shares and the last balance sheet, which says how old the debts are; and
    unknown when the shares that own the bitcoin can't be told. A share count that disagrees with the market's is a
    warning ('warn') beside the figure."""
    pub = published(db, sym)
    px = _price(q)
    if pub:
        held, shares, owed = pub['held'], pub['shares'], max(pub['owed'], 0.0)
        mnav = pub.get('mnav') or ((shares * px + owed) / (held * btc) if px else None)
        out = {'bps': max(held - owed / btc, 0.0) / shares, 'bps_gross': pub.get('bps_gross') or held / shares, 'held': held,
               'shares': shares, 'owed': owed, 'mnav': mnav, 'verified': True, 'source': {k: v for k, v in pub.items() if k not in ('held', 'shares', 'owed')}}
        log_figures(db, sym, out)
        return out
    cap, f = (q or {}).get('marketCap'), filing or {}
    pref = 0 if f.get('preferred_none') else f.get('preferred')
    whole = f.get('as_of') and f.get('held') and f.get('shares') and None not in (f.get('debt'), pref, f.get('cash'))
    if not (px and cap and (whole or sym in tre)):
        return None
    usd = fx.code(q.get('currency')) == 'USD'
    if whole:
        shares, held, as_of = f['shares'], f['held'], f['as_of']
        cl = {'debt': f['debt'], 'preferred': pref, 'cash': f['cash'], 'as_of': as_of, 'currency': 'USD', 'missing': []}
        why = None
        source = {'by': 'Filing', 'what': f'its own {as_of} filing: bitcoin, shares, debt, preferred stock and cash on one date'}
    else:
        shares, held, cl = cap / px, tre[sym]['btc'], _from_filing(claims(db, yahoo, sym), f)
        why, as_of = _net_unknown(cl), (cl or {}).get('as_of')
        if 'shares' in f and f['shares'] is None:
            shares, why = None, f"its {f.get('as_of')} filing lists several share classes that can't be added up, so what one share owns can't be told"
        source = {'by': 'Basis', 'what': f"CoinGecko's treasury list (undated), the {as_of} balance sheet and Yahoo's share count"}
    if f.get('later') and not why:                          # money raised since that nobody has put into the figures yet
        why = f"since its {f.get('as_of') or as_of} figures, {f['later']}"
    out = {'bps': None, 'bps_gross': held / shares if shares else None, 'held': held, 'shares': shares, 'owed': None, 'mnav': None, 'verified': False,
           'claims': cl, 'net_unknown': why}
    if why:
        return out
    owed = max(cl['debt'] + cl['preferred'] - cl['cash'], 0.0)
    out.update(bps=max(held - owed / btc, 0.0) / shares, owed=owed, mnav=(cap + owed) / (held * btc) if usd else None,
               source=source, through=as_of, note=_through(as_of), warn=_shares_warn(f, cap / px, 'filing' if whole else 'market') if f.get('shares') else None)
    log_figures(db, sym, out)
    return out


# ---- each company's figures as they change: a buy or sale of bitcoin, new shares (dilution) or a change in what it owes
# ahead of its shares, kept so the stack can show what moved a share's bitcoin besides Bitcoin's price ------------------
_FIG_LAST = {}
OURS = ('Basis', 'Filing')     # figures Basis worked out: from public lists and Yahoo, or from the company's own SEC filing


def _fig_table(db):
    db.x('CREATE TABLE IF NOT EXISTS btc_figures (sym TEXT, ts INTEGER, held REAL, shares REAL, owed REAL, by TEXT, info TEXT, '
         'PRIMARY KEY (sym, ts))')


def log_figures(db, sym, co, now=None):
    """Keep a company's bitcoin, shares and what it owes ahead of them (debt and preferred, less cash) each time they
    change, by source: its own published figures, or the ones Basis worked out (OURS) when it publishes none Basis reads. A change is
    half a bitcoin, a thousandth of a percent of the shares (a quarter percent for Yahoo's count, which wobbles) or a
    million dollars owed. Figures whose amount owed isn't known are not kept."""
    by = (co.get('source') or {}).get('by') or 'Basis'
    key = (sym, by)
    last = _FIG_LAST.get(key)
    if last is None:
        _fig_table(db)
        r = db.one('SELECT held, shares, owed FROM btc_figures WHERE sym = ? AND by = ? ORDER BY ts DESC LIMIT 1', (sym, by))
        last = _FIG_LAST[key] = (r['held'], r['shares'], max(r['owed'], 0.0)) if r else ()
    if co.get('owed') is None:
        return
    h, sh, o = float(co['held']), float(co['shares']), max(float(co['owed']), 0.0)
    if not (h > 0 and sh > 0):
        return
    if last:
        h0, s0, o0 = last
        if not (abs(h - h0) >= 0.5 or abs(sh / s0 - 1) >= (1e-5 if co.get('verified') else 2.5e-3) or abs(o - o0) >= max(1e6, abs(o0) * 1e-4)):
            return
    src = co.get('source') or {}
    info = {k: src[k] for k in ('held_as_of', 'shares_as_of') if src.get(k)}
    _fig_table(db)
    db.x('INSERT OR REPLACE INTO btc_figures (sym, ts, held, shares, owed, by, info) VALUES (?, ?, ?, ?, ?, ?, ?)',
         (sym, int(now or time.time()), h, sh, o, by, json.dumps(info) if info else None))
    _FIG_LAST[key] = (h, sh, o)


def figures(db):
    """Every company's logged figures, oldest first: {symbol: [{'ts', 'day' (local date), 'held', 'shares', 'owed', 'by',
    'info'}]}. More cash than debt counts as nothing owed, in the rows logged before that rule too."""
    _fig_table(db)
    out = defaultdict(list)
    for r in db.q('SELECT sym, ts, held, shares, owed, by, info FROM btc_figures ORDER BY ts'):
        out[r['sym']].append({'ts': r['ts'], 'day': eastern(r['ts']).date().isoformat(), 'held': r['held'],
                              'shares': r['shares'], 'owed': max(r['owed'], 0.0), 'by': r['by'], 'info': json.loads(r['info']) if r['info'] else None})
    return out


def _fig_parts(f0, f1, q, p1):
    """What a company's new figures did to q shares' sats at Bitcoin price p1, in three parts that add up to it with the
    price held still: the bitcoin it bought or sold, its new shares (dilution, or fewer shares), and the change in what it
    owes ahead of its shares (debt and preferred, less cash), each in sats; and the changes themselves."""
    h0, s0, o0, h1, s1, o1 = f0['held'], f0['shares'], f0['owed'], f1['held'], f1['shares'], f1['owed']
    k, net1 = q * COIN, h1 - o1 / p1
    return {'bought': round(k * (h1 - h0) / s0), 'owed_sats': round(-k * (o1 - o0) / p1 / s0), 'diluted': round(k * (net1 / s1 - net1 / s0)),
            'btc': round(h1 - h0, 4), 'shares': round(s1 - s0), 'shares_pct': s1 / s0 - 1, 'usd': round(o1 - o0),
            'info': f1.get('info') if (f1.get('info') or {}) != (f0.get('info') or {}) else None}


def _held_value_share(q, tre, sym, btc):
    """The bitcoin's share of a company's market value, for a company that holds a little on the side."""
    px, cap = _price(q), (q or {}).get('marketCap')
    if not (px and cap and sym in tre and btc):
        return None
    return tre[sym]['btc'] * btc / cap, tre[sym]['btc'] / (cap / px)


def _usd(v):
    return '$⁠' + (f'{v / 1e9:,.1f}B' if v >= 1e9 else f'{v / 1e6:,.1f}M' if v >= 1e6 else f'{v / 1000:,.1f}K' if v >= 10000 else f'{v:,.0f}')


def calls(model, quotes, menu, rules, bps_of, btc_price, syms=None, now=None):
    """Covered calls on the bitcoin held in shares, a ladder for each account that has lots free (fin/options.py
    allocate), at the shortest expiry with a strike that qualifies: a real bid of at least 5 cents and the weekly target
    scaled to the days, with a delta of at most TOP_DELTA (STRETCH_DELTA when that leaves fewer strikes than lots). syms:
    the bitcoin funds and companies to look at, whether or not their bitcoin per share is known (those in bps_of when
    None): a ladder only needs shares."""
    now = now or eastern_now().replace(tzinfo=None)
    today = now.date()
    syms = set(bps_of) if syms is None else syms
    lo = (rules.get('target_low') or optlib.DEFAULT_RULES['target_low']) / 100
    sym_rules = rules.get('symbols') or {}
    r = ((quotes.get('^IRX') or {}).get('regularMarketPrice') or 4.0) / 100
    out = []
    for p in model['positions']:
        sym = p['symbol']
        bps = bps_of.get(sym)
        if sym not in syms or p.get('class') == 'Crypto' or p['qty'] < 100:
            continue
        rule = sym_rules.get(sym, {})
        above = bool(rule.get('calls_above_basis'))
        accts = [a for a in optlib.allocate(model, sym, rule) if a['free'] > 0]
        if not accts:
            continue
        try:
            exps = menu._expiries(sym)
        except Exception as e:
            out.append({'symbol': sym, 'error': f'No option chain ({str(e)[:60]})'})
            continue
        daily = len([d for d in exps if today <= d <= today + timedelta(days=7)]) >= 5     # calls expiring every weekday
        exps = [d for d in exps if d > today or d == today and trading_day(today) and not optlib.too_late(d, now)]
        q = quotes.get(sym) or {}
        live = (q.get('marketState') or '') == 'REGULAR'
        split = len(p.get('accounts') or ()) > 1
        for a in accts:
            cost, free = a['cost'], a['free']
            who = {'symbol': sym, 'account': a['name'] if split else None, 'account_id': a['id']}
            if above and cost is None:
                out.append({**who, 'error': optlib.NO_COST + '.'})
                continue
            pick = None
            for exp in exps[:4]:                                   # the shortest expiry with something worth selling
                ch = menu._chain(sym, exp)
                if not ch:
                    continue
                s_last = _price(q) or ch['quote'].get('regularMarketPrice')
                if live:
                    s = s_last
                elif sym in SPOT and btc_price and bps:
                    # a closed fund at Bitcoin's price now: it opens about there (the overnight estimate when there is one, so
                    # the page shows one price for it)
                    s = p['price'] if p.get('est') and p.get('price') else btc_price * bps
                else:
                    s = p.get('price') or s_last         # a company doesn't follow Bitcoin one for one
                t = optlib.years_left(exp, now)            # Bitcoin moves on weekends too
                days = max((exp - today).days, 1)
                need = lo * days / 7
                stale = live and not optlib.chain_live(ch)         # an old quote in the session: not a live price
                rows, seen = [], set()
                for o in ch['calls']:
                    if o['strike'] <= s * 1.002 or above and o['strike'] < cost or o['strike'] in seen:
                        continue
                    prem, kind, delta, iv, bid, ask = optlib._price_of(o, s, 'C', t, r)
                    if not 0 < bid <= ask:
                        continue
                    seen.add(o['strike'])
                    vol = optlib.vol_of(o)
                    rows.append({'strike': o['strike'], 'premium': bid, 'kind': kind, 'bid': bid, 'ask': ask, 'delta': delta,
                                 'iv': iv, 'vol': vol, 'vol_est': bool(vol) and abs(vol - iv) >= 0.005,
                                 'oi': o.get('openInterest'), 'volume': o.get('volume'), 'yield': bid / s,
                                 'week': bid / s / days * 7, 'btc_at': o['strike'] / bps if sym in SPOT and bps else None,
                                 'away': o['strike'] / s - 1, 'worth': bid >= max(MIN_PREMIUM, s * need) - 1e-9,
                                 'contract': o.get('contractSymbol'), 'sell': None if stale else _sell_price(bid, ask)})
                ladder = _ladder([x for x in rows if x['worth'] and x['delta'] is not None], free)
                if not ladder:
                    continue
                for x in ladder:
                    x['loss'] = round(optlib.assigned_loss(cost, x['strike'], x['bid'], x['n']), 2)
                pick = {**who, 'expiry': exp.isoformat(), 'days': days, 'same_day': exp == today, 'price': s,
                        'price_last': s_last, 'live': live, 'stale': stale, 'from_btc': bool(not live and sym in SPOT and bps), 'basis_floor': cost if above else None,
                        'contracts': free, 'need': need, 'target_low': lo * 100,
                        'picks': ladder, 'chain': [x for x in rows if x['away'] <= 0.15][:24],
                        'expiries': [d.isoformat() for d in exps[:6]], 'daily': daily}
                break
            if pick:
                out.append(pick)
            else:
                floor = f" at or over your ${cost:,.2f} cost" if above else ''
                out.append({**who, 'error': f'Nothing{floor} in the next 4 expiries pays enough at {STRETCH_DELTA:.2f} delta or less to be worth the cap on the shares.'})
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
    lose = sum(x.get('loss') or 0 for x in legs)
    if lose > 0:
        body += f" Loss if assigned at this premium: ${lose:,.0f}."
    where = f" in {c['account']}" if c.get('account') else ''
    return {'title': f"{c['symbol']} calls for {day}{where}", 'body': body, 'url': '/bitcoin', 'tag': 'btccalls' + (f":{c['account_id']}" if where else '')}


def forget():
    """Read the published figures again on the next look (the page's Refresh)."""
    _VER.clear()


def _ladder(worth, n):
    """n calls, one a strike where there are enough, safest first. Strikes up to TOP_DELTA come first; with fewer of
    those than lots, the highest strikes up to STRETCH_DELTA join them. More strikes than lots: spread evenly by delta.
    Fewer: the highest one takes the extra contracts. Empty when no strike is at or under STRETCH_DELTA."""
    rows = sorted((x for x in worth if x['delta'] <= STRETCH_DELTA), key=lambda x: -x['strike'])          # safest first
    pool = [x for x in rows if x['delta'] <= TOP_DELTA]
    pool += [x for x in rows if x['delta'] > TOP_DELTA][:max(n - len(pool), 0)]
    pool.sort(key=lambda x: -x['strike'])
    if not pool or n < 1:
        return []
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


def state(db, yahoo, model, quotes, menu, rules, lite=False, filing_of=None):
    """The Bitcoin page. lite leaves out the option chains and the option income (a reading of the stack only needs
    the sats). filing_of(symbol) gives a company's figures from its own SEC filing, or None (company)."""
    filing_of = filing_of or (lambda sym: None)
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
    rates = db.setting('maintenance_by_account', {}) or {}
    # Only show a combined rate when the accounts agree.
    observed, specified = defaultdict(set), defaultdict(set)
    for mg in model.get('margin') or ():
        for r in mg['rows']:
            observed[r['symbol']].add(r['pct'])
        for sym, pct in rates.get(str(mg['account_id']), {}).items():
            specified[sym].add(pct)
    margin_rows = {s: next(iter(vals)) for s, vals in observed.items() if len(vals) == 1}
    over = {s: next(iter(vals)) for s, vals in specified.items() if len(vals) == 1 and
            (s not in observed or observed[s] == {next(iter(vals)) / 100})}

    rows, left, also = [], [], []
    bps_of, extra_q = {}, {}
    want = [p for p in model['positions']]
    held_syms = set(model.get('btc_held') or {})
    btc_syms = {p['symbol'] for p in model['positions'] if p.get('type') == BITCOIN} | BTC_KNOWN | set(SPOT) | held_syms | \
        {s for s, g in type_groups(db).items() if g == BITCOIN}
    longs = [o for o in (model.get('options') or {}).get('open') or () if o.get('status') == 'open' and o['qty'] > 0]
    opt_unds = {o['underlying'] for o in longs} | {o['underlying'] for o in (model.get('btc_opts') or {}).values()}
    missing = [s for s in (held_syms | opt_unds | {'IBIT'}) if s not in quotes and not is_coin(s)]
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
               'account_ids': [a['id'] for a in p['accounts']],
               'account_id': p['accounts'][0]['id'] if len(p['accounts']) == 1 else None,
               'acct_qty': {str(a['id']): a['qty'] for a in p['accounts']},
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
            co = company(db, yahoo, sym, qq(sym), tre, btc, filing_of(sym))
            if not co:
                left.append({**row, 'why': 'No market value from Yahoo yet to divide its bitcoin by.'})
                continue
            if co['bps'] is None:                               # not counted as if it owed nothing
                left.append({**row, 'bps_gross': co['bps_gross'], 'net_unknown': True,
                             'why': f"Net unknown: {co['net_unknown']}." + (f" Before those, a share has {co['bps_gross'] * COIN:,.0f} sats." if co['bps_gross'] else '')})
                continue
            row.update(bps=co['bps'], bps_gross=co['bps_gross'], shares=co['shares'], mnav=co['mnav'], held=co['held'], owed=co['owed'],
                       claims=co.get('claims'), verified=co['verified'], source=co['source'], note=co.get('note'), warn=co.get('warn'),
                       how=f"{co['held']:,.0f} BTC, less {_usd(co['owed'])} owed first, over {co['shares'] / 1e6:,.0f}M shares" if co['owed'] > 0
                       else f"{co['held']:,.0f} BTC over {co['shares'] / 1e6:,.0f}M shares",
                       sats=p['qty'] * co['bps'] * COIN, sats_gross=p['qty'] * co['bps_gross'] * COIN)
        else:
            left.append({**row, 'why': why})
            continue
        bps_of[sym] = row['bps']
        rows.append(row)
    for m in model.get('manual') or ():
        if is_coin(m.get('symbol') or '') and m.get('qty') and not m.get('liability'):
            rows.append({'symbol': 'BTC-USD', 'name': m.get('name') or 'Bitcoin', 'kind': 'coin', 'qty': m['qty'],
                         'value': m.get('value_now'), 'price': btc, 'accounts': ['Entered by hand'], 'account_ids': [], 'bps': 1.0,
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

    # what falls with Bitcoin in the margin accounts: everything held of the bitcoin type, with or without a bitcoin per
    # share figure, and any other company whose bitcoin is a third of its value or more
    small = {a['symbol'] for a in also}
    falls = [(p['symbol'], kind_of(p, tre)[0]) for p in want if p.get('type') == BITCOIN
             or kind_of(p, tre)[0] == 'company' and p['symbol'] not in small and _held_value_share(qq(p['symbol']), tre, p['symbol'], btc)]
    beta_of = betas(db, yahoo, [s for s, kind in falls if kind not in ('coin', 'fund')]) if model.get('margin') else {}
    for r in rows:
        if r['kind'] == 'company':
            r['beta'] = (beta_of.get(r['symbol']) or {}).get('beta')

    # IBIT stands in for "a spot fund" in the wrappers even when you don't hold it
    ref = next((r['symbol'] for r in rows if r['kind'] == 'fund'), 'IBIT')
    if ref not in bps_of:
        v = fund_figure(db, yahoo, ref)
        if v:
            bps_of[ref] = v
    co_of = {r['symbol']: r for r in rows if r['kind'] == 'company'}
    # a contract counts on the same stocks the shares do: the bitcoin type, or bitcoin at a third of the company's value or more
    counts = lambda s: s in btc_syms or (_held_value_share(qq(s), tre, s, btc) or (0,))[0] >= 1 / 3
    longs = [o for o in longs if counts(o['underlying'])]
    no_net = {}                                             # why a stock's bitcoin per share isn't known
    for sym in (held_syms | {s for s in opt_unds if counts(s)}) - set(bps_of):
        if is_coin(sym):
            continue
        if sym in SPOT:
            v = fund_figure(db, yahoo, sym)
            if v:
                bps_of[sym] = v
        elif sym in tre or sym in READERS:
            co = company(db, yahoo, sym, qq(sym), tre, btc, filing_of(sym))
            if co and co['bps'] is not None:
                bps_of[sym] = co['bps']
                co_of[sym] = co
            elif co:
                no_net[sym] = f"Net unknown: {co['net_unknown']}."
    left += _uncounted(longs, bps_of, no_net)
    opt = option_sats(longs, qq, bps_of, model.get('today') or eastern_now().date().isoformat())
    stack = _stack(model, bps_of, rows, total, None if lite else _btc_daily(yahoo), btc, None if lite else figures(db), opt, co_of)

    out = {'at': time.time(), 'btc': btc, 'btc_change': btcq.get('regularMarketChangePercent'),
           'rows': rows, 'left_out': left, 'also': also, 'sats': total, 'total': total + (opt['sats'] if opt else 0.0), 'sats_gross': gross if gross > total else None,
           'sats_verified': sum(r['sats'] for r in rows if r.get('verified')),
           'by_kind': by_kind, 'value': sum(r['btc_value'] for r in rows), 'market_value': sum(r.get('value') or 0 for r in rows),
           'even_share': 21e6 / WORLD * COIN, 'stack': stack, 'opt': opt}
    out['cost'] = average_cost(rows, btc)
    out['wrappers'] = _wrappers(rows, ref, bps_of, qq, btc, over, margin_rows)
    out['margin'] = _margin_fall(model, falls, beta_of, rates, btc, btc_syms)
    if lite:
        return out
    try:
        out['income'] = option_income(model, btc_syms, _btc_daily(yahoo), btc)
    except Exception as e:
        out['income'] = {'error': f'Option income unavailable ({str(e)[:80]})'}
    try:
        shares_of = {p['symbol'] for p in want if p.get('type') == BITCOIN and kind_of(p, tre)[0] in ('fund', 'company')}
        out['calls'] = calls(model, quotes, menu, rules, bps_of, btc, shares_of) if model.get('sells_options') else []
    except Exception as e:
        out['calls'] = [{'symbol': '', 'error': f'Option chains unavailable ({str(e)[:80]})'}]
    return out


OPT_VOL = 0.6                  # for a contract whose price says nothing sane (at or under what it is in the money for)


def _implied(px, s, k, t, right, r=0.04):
    """The volatility a contract's price implies, or None."""
    inside = max(s - k, 0.0) if right == 'C' else max(k - s, 0.0)
    if not (px and s and k and t > 0) or px <= inside + 1e-4:
        return None
    lo, hi = 0.01, 8.0
    for _ in range(60):
        mid = (lo + hi) / 2
        v = optlib.bs(s, k, t, mid, r, right)[0]
        if v is None:
            return None
        lo, hi = (mid, hi) if v < px else (lo, mid)
    v = (lo + hi) / 2
    return v if 0.03 < v < 7.5 else None


def _delta(s, k, days, iv, right):
    """How much a contract moves with its stock (0 to 1), days (a part of one too) before it expires."""
    if not (s and k):
        return 0.0
    if days <= 0:
        return 1.0 if (s > k if right == 'C' else s < k) else 0.0
    return optlib.bs(s, k, days / 365, iv or OPT_VOL, 0.04, right)[1] or 0.0


def option_sats(longs, qq, bps_of, today, now=None):
    """Temporary sats: each contract you bought on a bitcoin fund or company (longs: the model's open options, one per
    contract and account), as the bitcoin in its 100 shares times its delta. A put's count is below zero. 'full' is a
    call's 100 shares' bitcoin, what it comes to if it ends in the money. The time left runs to the close on the day it
    expires, a part of a day too; after that it is out. now is Eastern time (today's close when today is another day).
    None with no such contracts."""
    if now is None:
        now = eastern_now().replace(tzinfo=None)
        if now.date().isoformat() != today:
            now = close_time(date.fromisoformat(today))
    agg = {}
    for o in longs:
        x = agg.setdefault(o['key'], {'key': o['key'], 'underlying': o['underlying'], 'right': o['right'], 'strike': o['strike'],
                                      'expiry': o['expiry'], 'qty': 0.0, 'value': 0.0, 'mark': o.get('mark'),
                                      'price': o.get('underlying_price'), 'account_ids': [],
                                      'quote_at': o.get('quote_at'), 'quoted': o.get('quoted', o.get('mark') is not None),
                                      'stale': bool(o.get('stale'))})
        if o.get('account_id') is not None and o['account_id'] not in x['account_ids']:
            x['account_ids'].append(o['account_id'])
        x['qty'] += o['qty']
        x['value'] += o.get('value') or 0.0
    rows = []
    for x in agg.values():
        bps = bps_of.get(x['underlying'])
        if not bps or x['qty'] <= 0:
            continue
        s = _price(qq(x['underlying'])) or x['price']
        days = (date.fromisoformat(x['expiry']) - date.fromisoformat(today)).days
        left = optlib.years_left(date.fromisoformat(x['expiry']), now) * 365
        if left <= 0:
            continue
        mark = x['mark'] if x['mark'] is not None else x['value'] / (x['qty'] * 100)
        iv = _implied(mark, s, x['strike'], left / 365, x['right'])
        dl = _delta(s, x['strike'], left, iv, x['right'])
        one = x['qty'] * 100 * bps * COIN
        rows.append({**x, 'price': s, 'mark': mark, 'days': days, 'iv': iv, 'delta': dl, 'bps': bps,
                     'sats': one * dl * (1 if x['right'] == 'C' else -1), 'full': one if x['right'] == 'C' else None})
    if not rows:
        return None
    rows.sort(key=lambda r: (r['expiry'], r['underlying'], r['strike']))
    by = {}
    for r in rows:
        b = by.setdefault(r['expiry'], {'expiry': r['expiry'], 'sats': 0.0, 'full': 0.0, 'symbols': []})
        b['sats'] += r['sats']
        b['full'] += r['full'] or 0.0
        if r['underlying'] not in b['symbols']:
            b['symbols'].append(r['underlying'])
    return {'rows': rows, 'sats': sum(r['sats'] for r in rows), 'full': sum(r['full'] or 0.0 for r in rows),
            'value': sum(r['value'] for r in rows), 'by_expiry': sorted(by.values(), key=lambda b: b['expiry'])}


def _uncounted(longs, bps_of, why):
    """The contracts you bought that can't be in the total, since what a share of their stock holds isn't known: listed
    under Not counted, one row a contract. why: {symbol: the reason}."""
    out = {}
    for o in longs:
        if bps_of.get(o['underlying']) or o['qty'] <= 0:
            continue
        none = 'What the company owes comes to more than its bitcoin, so a share owns none.' if o['underlying'] in bps_of else 'Its stock has no set bitcoin per share.'
        x = out.setdefault(o['key'], {'symbol': o['underlying'], 'option': True, 'right': o['right'], 'strike': o['strike'], 'expiry': o['expiry'],
                                      'qty': 0.0, 'why': why.get(o['underlying']) or none})
        x['qty'] += o['qty']
    return sorted(out.values(), key=lambda x: (x['expiry'], x['symbol'], x['strike']))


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
    held, shares, owed = r.get('held'), r.get('shares'), r.get('owed')
    if not (held and shares and btc) or owed is None:
        return None
    return max(held - max(owed, 0.0) / btc, 0.0) / shares


def _stack(model, bps_of, rows, total, closes=None, btc=None, figs=None, opt=None, co_of=None):
    """Sats held each day, two ways. 'sats': each day's shares and coins at that day's bitcoin per share: a fund's is
    today's (it only shrinks by its fee), a company's is its figures that day (figures(): the bitcoin, shares and what it
    owes as Basis read them, the first reading before Basis had any) at that day's Bitcoin close, since its debt and
    preferred are in dollars. 'trades': at today's bitcoin per share, so only buying and selling moves it. 'by' is each
    holding's sats, 'events' each day a holding's count changed and what that added, and 'from_trades' / 'from_shares'
    split each day's change between buying and selling and a share's bitcoin moving. An event's 'deals' are its buys,
    sales and moves account by account (model['btc_deals']), each with what it added in sats (a move: what was lost on
    the way). 'co_events' are the days a company's figures changed, with what each part of the change did to your sats
    (_fig_parts); the rest of a company's move that day is Bitcoin's price. 'btc' is each day's Bitcoin close.
    Contracts you bought on them (_opt_days) are in every one of these like a holding, under their own key: the total is
    all your bitcoin, held and temporary. 'opt' is the temporary part of each day's total (None when there never was
    one) and 'contracts' how many of each you had: {key: [[date, count], ...]}, a row each time it changed."""
    held, deals = model.get('btc_held') or {}, model.get('btc_deals') or {}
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
        fl = []
        if r.get('kind') == 'company' and closes and r.get('held') and r.get('shares'):
            src = (r.get('source') or {}).get('by') or 'Basis'
            fl = [f for f in (figs or {}).get(sym, ()) if f['by'] == src] or \
                [{'ts': 0, 'day': '', 'held': r['held'], 'shares': r['shares'], 'owed': r.get('owed') or 0.0, 'by': src, 'info': None}]
        per.append({'sym': sym, 'chg': chg, 'bps': now_bps, 'figs': fl, 'fi': 0, 'row': r, 'i': 0, 'q': 0.0})
    sats, trades, from_t, from_s, events, co_events, closes_out = [], [], [], [], [], [], []
    by = {p['sym']: [] for p in per}
    last_close, prev = None, None
    for n, d in enumerate(dates):
        last_close = (closes or {}).get(d) or last_close
        px = btc if n == len(dates) - 1 and btc else last_close      # today: by[-1] is set at the live price below
        closes_out.append(px)
        tot = tr = ft = 0.0
        for p in per:
            q0 = p['q']
            while p['i'] < len(p['chg']) and p['chg'][p['i']][0] <= d:
                p['q'] = p['chg'][p['i']][1]
                p['i'] += 1
            bps = p['bps']
            if p['figs'] and last_close:
                f0 = p['figs'][p['fi']]
                while p['fi'] + 1 < len(p['figs']) and p['figs'][p['fi'] + 1]['day'] <= d:
                    p['fi'] += 1
                f = p['figs'][p['fi']]
                bps = _co_bps(f, last_close)
                if f is not f0 and n and q0 > 0 and px:
                    co_events.append({'date': d, 'symbol': p['sym'], 'by': f['by'], 'name': f['by'] if f['by'] not in OURS else (p['row'].get('name') or p['sym']),
                                      'ts': f['ts'], **_fig_parts(f0, f, q0, px)})
                if bps is None:
                    bps = p['bps']
            v = p['q'] * bps * COIN
            by[p['sym']].append(round(v))
            tot += v
            tr += p['q'] * p['bps'] * COIN
            today_deals = deals.get(p['sym'], {}).get(d)
            if p['q'] != q0 or today_deals:
                add = (p['q'] - q0) * bps * COIN
                ft += add
                events.append({'date': d, 'symbol': p['sym'], 'qty': round(p['q'] - q0, 8), 'sats': round(add),
                               'deals': [dict(x, qty=round(x['qty'], 8), got=round(x['got'], 8) if 'got' in x else None,
                                              sats=round(((x['got'] - x['qty']) if x['kind'] == 'move' else x['qty']) * bps * COIN))
                                         for x in today_deals or ()]})
        from_t.append(round(ft))
        from_s.append(round(tot - (prev if prev is not None else tot) - ft))
        prev = tot
        sats.append(tot)
        trades.append(tr)
    if sats:                                                 # today: with shares the broker shows that activity hasn't yet
        from_s[-1] += round(total - sats[-1])
        sats[-1] = total
        now = defaultdict(float)                             # and each holding at its figure now, like the total
        for r in rows:
            now[r['symbol']] += r.get('sats') or 0.0
        for sym, v in by.items():
            if v and sym in now:
                v[-1] = round(now[sym])
    line, counts = [0.0] * len(dates), {}
    for key, o in _opt_days(model.get('btc_opts') or {}, dates, bps_of, opt, co_of or {}, closes_out).items():
        q0 = v0 = 0.0
        by[key], counts[key] = [], []
        for n, (q, one) in enumerate(zip(o['q'], o['one'])):
            v, add = q * one, (q - q0) * one
            by[key].append(round(v))
            line[n] += v
            sats[n] += v
            trades[n] += q * o['one'][-1]
            from_t[n] += round(add)
            from_s[n] += round(v - v0 - add)
            if q != q0:
                counts[key].append([dates[n], q])
                events.append({'date': dates[n], 'symbol': key, 'qty': round(q - q0, 8), 'sats': round(add), 'deals': []})
            q0, v0 = q, v
    events.sort(key=lambda e: e['date'])
    first = next((i for i, v in enumerate(sats) if v > 0), None)
    if first is None:
        return None
    return {'dates': dates[first:], 'sats': [round(v) for v in sats[first:]], 'trades': [round(v) for v in trades[first:]],
            'opt': [round(v) for v in line[first:]] if any(line[first:]) else None, 'contracts': counts,
            'by': {k: v[first:] for k, v in by.items() if any(v[first:])}, 'from_trades': from_t[first:], 'from_shares': from_s[first:],
            'events': [e for e in events if e['date'] >= dates[first]], 'co_events': [e for e in co_events if e['date'] > dates[first]],
            'btc': [round(v, 2) if v else None for v in closes_out[first:]]}


def _opt_days(held, dates, bps_of, opt, co_of, closes):
    """Contracts you bought on bitcoin funds and companies, each day: {key: {'q': how many, 'one': the sats one came to}}.
    One contract is the bitcoin in its 100 shares times its delta that day, from its stock's close, the days left and the
    volatility its price implies now (OPT_VOL for one already closed), a company's bitcoin per share at that day's
    Bitcoin close (a put's is below zero). With none held, 'one' stays at its last figure. held is model['btc_opts'];
    today's are option_sats' own, so a contract the broker shows before its trade is on record counts from today."""
    now = {r['key']: r for r in (opt or {}).get('rows') or ()}
    out = {}
    for key in list(held) + [k for k in now if k not in held]:
        o, r = held.get(key) or {**now[key], 'held': [], 'px': []}, now.get(key)
        bps_now = bps_of.get(o['underlying'])
        if not bps_now or not dates:
            continue
        pxs, steps, hi, q, one = dict(o['px']), o['held'], 0, 0.0, 0.0
        exp, co, sign = date.fromisoformat(o['expiry']), co_of.get(o['underlying']), 1 if o['right'] == 'C' else -1
        qs, ones = [], []
        for n, d in enumerate(dates):
            while hi < len(steps) and steps[hi][0] <= d:
                q = steps[hi][1]
                hi += 1
            if q > 0 and pxs.get(d):
                bps = (_co_bps(co, closes[n]) if co and closes[n] else None) or bps_now
                one = sign * 100 * bps * COIN * _delta(pxs[d], o['strike'], (exp - date.fromisoformat(d)).days, (r or {}).get('iv'), o['right'])
            qs.append(q)
            ones.append(one)
        qs[-1] = r['qty'] if r else 0.0
        if r:
            ones[-1] = r['sats'] / r['qty']
        if any(qs):
            out[key] = {'q': qs, 'one': ones}
    return out


# ---- the stack as it moves: a reading every few minutes (server.py's worker), for the page's day and week views ----
STACK_EVERY = 240                     # seconds between readings
STACK_KEEP = 120 * 86400              # readings kept


def start_stack(db):
    """Start a new line when the set of visible accounts changes. Keep the old readings until normal expiry."""
    db.x('CREATE TABLE IF NOT EXISTS btc_stack (ts INTEGER PRIMARY KEY, sats REAL, data TEXT)')
    last = db.one('SELECT ts FROM btc_stack ORDER BY ts DESC LIMIT 1')
    db.set_setting('btc_stack_start', max(int(time.time()), last['ts'] + 1 if last else 0))


def record_stack(db, d):
    """Keep this reading of the stack: the sats held, Bitcoin's price, each holding's count, bitcoin per share and count
    in each account, and each contract you bought: how many and the sats one comes to."""
    if not d or d.get('sats') is None or d.get('error') or not d.get('rows') and d.get('left_out'):
        return
    db.x('CREATE TABLE IF NOT EXISTS btc_stack (ts INTEGER PRIMARY KEY, sats REAL, data TEXT)')
    start = db.setting('btc_stack_start', 0)
    now = max(start, int(time.time()))
    last = db.one('SELECT ts FROM btc_stack WHERE ts>=? ORDER BY ts DESC LIMIT 1', (start,))
    if last and now - last['ts'] < STACK_EVERY:
        return
    # Coins entered by hand can have the same symbol as coins in one or more brokerage accounts.
    by = {}
    for r in d.get('rows') or ():
        if r.get('qty'):
            entry = by.setdefault(r['symbol'], [0.0, r['bps'] if r['kind'] != 'coin' else 1.0, {}])
            entry[0] = round(entry[0] + r['qty'], 8)
            for aid, qty in (r.get('acct_qty') or {}).items():
                entry[2][aid] = round(entry[2].get(aid, 0.0) + qty, 8)
    db.x('INSERT OR REPLACE INTO btc_stack (ts, sats, data) VALUES (?, ?, ?)',
         (now, d['sats'], json.dumps({'btc': d.get('btc'), 'by': by, 'opt': round((d.get('opt') or {}).get('sats') or 0),
                                      'opts': {r['key']: [r['qty'], round(r['sats'] / r['qty'], 2)] for r in (d.get('opt') or {}).get('rows') or ()}},
                                     separators=(',', ':'))))
    db.x('DELETE FROM btc_stack WHERE ts < ?', (now - STACK_KEEP,))


def stack_points(db, since=0, stack=None):
    """The readings since `since` (unix seconds): [[ts, sats, btc, {symbol: [qty, bitcoin per share, {account: qty}]},
    sats through contracts you bought], ...] (readings before Dec 2026 have no account counts). The sats are all your
    bitcoin, and a contract is in the map under its own key: [how many, the bitcoin one comes to]. The first readings with
    contracts had only their total, shared here the way the next reading has it; the ones before that (until Dec 16,
    2026) had none, so they take that day's from stack(), the daily history (_day_opts)."""
    db.x('CREATE TABLE IF NOT EXISTS btc_stack (ts INTEGER PRIMARY KEY, sats REAL, data TEXT)')
    out, later, daily = [], {}, None
    # New per-account counts use string IDs. Preserve the keys of older name-based readings.
    first = max(int(since) + 1, db.setting('btc_stack_start', 0))
    for r in reversed(db.q('SELECT ts, sats, data FROM btc_stack WHERE ts>=? ORDER BY ts', (first,))):
        x = json.loads(r['data'])
        opts, tot = x.get('opts'), x.get('opt')
        if opts is None and tot is None:
            if daily is None:
                daily = (stack() if stack else None) or {}
            opts = _day_opts(daily, r['ts'])
        elif opts is None:
            was = sum(q * one for q, one in later.values())
            opts = {k: [q, one * tot / was] for k, (q, one) in later.items()} if tot and was else {}
        if opts:
            later = opts
            tot = sum(q * one for q, one in opts.values())
        out.append([r['ts'], round(r['sats'] + (tot or 0)), x.get('btc'),
                    {**(x.get('by') or {}), **{k: [q, one / COIN] for k, (q, one) in opts.items()}}, round(tot or 0)])
    return out[::-1]


def _day_opts(stack, ts):
    """The contracts you had at a moment, from the daily history (_stack): {key: [how many, the sats one came to]}, at
    the last market close before it."""
    dates = stack.get('dates') or []
    et = eastern(ts)
    day = et.date()
    if et < close_time(day):
        day -= timedelta(days=1)
    while not trading_day(day):
        day -= timedelta(days=1)
    i = bisect.bisect_right(dates, day.isoformat()) - 1
    out = {}
    for key, steps in (stack.get('contracts') or {}).items():
        q = next((n for d, n in reversed(steps) if i >= 0 and d <= dates[i]), 0)
        if q and key in stack['by']:
            out[key] = [q, stack['by'][key][i] / q]
    return out


def stack_co_events(db, pts, since=0):
    """For the readings stack_points() gave: each time a company's figures changed between two readings, what each part
    did to your sats (_fig_parts), keyed by the reading after it ('at')."""
    if not pts:
        return []
    seq = list(pts)
    if since:
        r = db.one('SELECT ts, data FROM btc_stack WHERE ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT 1',
                   (db.setting('btc_stack_start', 0), int(since)))
        if r:
            x = json.loads(r['data'])
            seq.insert(0, [r['ts'], None, x.get('btc'), x.get('by') or {}])
    ts = [p[0] for p in seq]
    out, seen = [], {}
    for sym, fl in figures(db).items():
        for f0, f1 in zip(fl, fl[1:]):
            if f1['by'] != f0['by'] or not ts[0] < f1['ts'] <= ts[-1]:
                continue
            b = bisect.bisect_left(ts, f1['ts'])
            k = (sym, b)
            if k in seen:                                    # two changes between the same readings: one, start to end
                seen[k][1] = f1
            else:
                seen[k] = [f0, f1]
    for (sym, b), (f0, f1) in seen.items():
        q0, px = (seq[b - 1][3].get(sym) or [0])[0], seq[b][2]
        if q0 > 0 and px:
            out.append({'at': seq[b][0], 'symbol': sym, 'by': f1['by'], 'name': f1['by'] if f1['by'] not in OURS else sym, 'ts': f1['ts'],
                        **_fig_parts(f0, f1, q0, px)})
    return sorted(out, key=lambda e: e['at'])


def _wrappers(rows, ref, bps_of, qq, btc, over, margin_rows):
    """Ways to add bitcoin side by side: what a bitcoin costs through each (against Bitcoin's own price), the margin it
    takes (maintenance), and how many sats each $1 of that maintenance holds."""
    syms = [ref] + [r['symbol'] for r in rows if r['kind'] in ('fund', 'company') and r['symbol'] != ref]
    seen, out = set(), []
    byrow = {r['symbol']: r for r in rows}
    for sym in syms:
        if sym in seen or (bps_of.get(sym) or 0) <= 0:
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


_BETA_TRY = {}                 # symbol -> when its prices were last asked for


def betas(db, yahoo, syms):
    """How much each stock moves with Bitcoin: its weekly closes against Bitcoin's on the same days over the last 52
    weeks. {symbol: {'beta', 'weeks', 'at'}}, beta None with under 20 weeks to go by. Kept a day, for every company held."""
    keep, new = db.setting('btc_betas', {}) or {}, False
    for sym in syms:
        now = time.time()
        if now - (keep.get(sym) or {}).get('at', 0) < DAY or now - _BETA_TRY.get(sym, 0) < 3600:
            continue
        _BETA_TRY[sym] = now
        try:
            bars = yahoo.history(sym, (eastern_now().date() - timedelta(days=400)).isoformat())['bars']
        except Exception:
            continue                                        # keep the last one, and ask again in an hour
        beta, weeks = weekly_beta({b[0]: b[1] for b in bars}, _btc_daily(yahoo))
        if weeks:
            keep[sym], new = {'at': now, 'beta': beta, 'weeks': weeks}, True
    if new:
        db.set_setting('btc_betas', keep)
    return {s: keep[s] for s in syms if s in keep}


def weekly_beta(closes, btc_closes):
    """(beta, weeks): the slope of a stock's weekly moves on Bitcoin's over the same days, last 52 weeks; None under 20."""
    last = {}
    for d in sorted(closes):                                # the last close of each week that Bitcoin has one for too
        if closes[d] and btc_closes.get(d):
            last[date.fromisoformat(d).isocalendar()[:2]] = d
    ds = sorted(last.values())[-53:]
    pairs = list(zip(ds, ds[1:]))
    fit = _fit([math.log(btc_closes[b] / btc_closes[a]) for a, b in pairs], [math.log(closes[b] / closes[a]) for a, b in pairs])
    return (fit[1] if fit and len(pairs) >= 20 else None), len(pairs)


ASSUMED_BETA = 1.5             # for a company with under 20 weeks of prices
STRESS_BETA = 2.0              # what a company falls by at least in the stress estimate


def _call_drop(excess, holds):
    """How far Bitcoin can fall (0 to 1) before an account's cushion over maintenance is gone; None when even zero leaves
    some. holds: [(value, maintenance rate, beta)]; a holding never loses more than all of its value."""
    def left(d):
        return excess - sum(v * (1 - m) * min(b * d, 1.0) for v, m, b in holds)
    if left(0.0) <= 0:
        return 0.0
    if left(1.0) > -0.005:                                  # half a cent: an account with no loan ends at exactly zero
        return None
    lo, hi = 0.0, 1.0
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if left(mid) > 0 else (lo, mid)
    return lo


def _can_be_called(mg, a, have):
    """Whether a margin account owes anything a fall could leave short: a loan, shares sold short, puts sold past its cash
    (each one's strike, 100 shares a contract; the cash set aside for them counts), calls sold past its shares. An account
    with none of these can't have a margin call, however its cushion reads: buying the shares of a put it has the cash for
    takes no loan. a: the model's account; have: its shares, {symbol: count}."""
    if (mg.get('debt') or 0) > 0.005 or any((r['value'] or 0) < 0 and r['pct'] is not None for r in mg['rows']):
        return True
    sold = [o for o in a.get('options') or () if o.get('status') == 'open' and o['qty'] < 0]
    if sum(o['strike'] * 100 * -o['qty'] for o in sold if o.get('right') == 'P') > max(a.get('cash') or 0, 0) + 0.005:
        return True
    calls_on = defaultdict(float)
    for o in sold:
        if o.get('right') == 'C':
            calls_on[_und(o['underlying'])] += 100 * -o['qty']
    return any(n > have.get(s, 0) + 1e-6 for s, n in calls_on.items())


def _margin_fall(model, falls, beta_of, over, btc, btc_syms=()):
    """How far Bitcoin alone can fall (everything else held still) before a margin call, worked out for every margin
    account on its own (joined by its id: two can share a name); the smallest distance is shown with its account, and an
    account that owes nothing has none (_can_be_called); one of those whose cushion still reads under zero is in 'odd', a
    note apart from the distance. Two lines: companies falling by at least STRESS_BETA (the one
    shown first), and by their own weekly beta (ASSUMED_BETA when unknown); coins and spot funds fall as Bitcoin does.
    falls: [(symbol, kind)] of everything that moves with Bitcoin."""
    legacy = bool(over) and all(isinstance(v, (int, float)) for v in over.values())

    def warning(a):
        return {'account': a['account'], 'account_id': a['account_id']}

    held = {sym: {a['id']: a['value'] or 0 for a in _acct_rows(model, sym)} for sym, _ in falls}
    by_id = {a['id']: a for a in model.get('accounts') or ()}
    accts = []
    for mg in model.get('margin') or ():
        aid = mg['account_id']
        a = by_id.get(aid) or {}
        owes = _can_be_called(mg, a, {p['symbol']: x['qty'] for p in model['positions'] for x in p.get('accounts') or () if x['id'] == aid})
        n_opts = sum(abs(o['qty']) for o in a.get('options') or () if o.get('status') == 'open' and _und(o['underlying']) in btc_syms)
        rate = {r['symbol']: r['pct'] for r in mg['rows'] if r['pct'] is not None}
        base = min(1.0, 0.25 * (mg.get('scale') or 1.0))
        own_rates = over if legacy else over.get(str(aid), {})
        pct = lambda s: float(own_rates[s]) / 100 if s in own_rates else rate.get(s, base)
        mine = [(sym, kind, held[sym][aid]) for sym, kind in falls if held[sym].get(aid)]
        own, stress, assumed = [], [], []
        for sym, kind, v in mine:
            b = 1.0
            if kind not in ('coin', 'fund'):
                b = (beta_of.get(sym) or {}).get('beta')
                if b is None:
                    b = ASSUMED_BETA
                    assumed.append(sym)
                b = max(b, 0.0)
            own.append((v, pct(sym), b))
            stress.append((v, pct(sym), b if kind in ('coin', 'fund') else max(b, STRESS_BETA)))
        accts.append({'account': mg['account'], 'account_id': aid, 'excess': mg['excess'], 'value': sum(v for _, _, v in mine),
                      'drop': _call_drop(mg['excess'], own) if owes else None, 'stress': _call_drop(mg['excess'], stress) if owes else None,
                      'owes': owes, 'options': n_opts, 'assumed': assumed,
                      'unknown': [sym for sym, _, _ in mine if sym not in own_rates]})
    best = max(accts, key=lambda a: a['value'], default=None)
    if not best or best['value'] <= 0:
        return None

    def line(key):
        a = min((a for a in accts if a[key] is not None), key=lambda a: a[key], default=None)
        return ({'drop': a[key], 'account': a['account'], 'account_id': a['account_id'], 'btc': btc * (1 - a[key])}
                if a else {'drop': None, 'account': None, 'account_id': None, 'btc': None})
    return {'accounts': len(accts), 'call': line('drop'), 'stress': line('stress'),
           'by_account': [{k: a[k] for k in ('account', 'account_id', 'excess', 'value', 'drop', 'stress', 'owes')} for a in accts],
           'options': [{**warning(a), 'n': a['options']} for a in accts if a['options']],
           'odd': [{**warning(a), 'short': -a['excess']} for a in accts if not a['owes'] and a['excess'] < -0.005],
           'unknown': sorted({s for a in accts for s in a['unknown']}), 'assumed': sorted({s for a in accts for s in a['assumed']})}


def _acct_rows(model, sym):
    p = next((x for x in model['positions'] if x['symbol'] == sym), None)
    return (p or {}).get('accounts') or []


def _btc_daily(yahoo):
    """Bitcoin's daily close since 2021, kept an hour (the stack's last two days read it): what a dollar of premium
    bought in sats the day it was earned."""
    if time.time() - _BTC_DAILY[0] > 3600 or not _BTC_DAILY[1]:
        try:
            bars = yahoo.history('BTC-USD', '2021-01-01')['bars']
            _BTC_DAILY[:] = [time.time(), {d: c for d, c, _ in bars if c}]
        except Exception:
            _BTC_DAILY[0] = time.time() - 2700               # try again in 15 minutes
    return _BTC_DAILY[1]


def _und(s):
    return (s or '').rstrip('0123456789') or s


def option_income(model, syms, closes, btc):
    """Calls and puts sold on bitcoin funds and companies, closed and open: what they kept, by stock and by month, and
    in sats at Bitcoin's close the day each one ended. These are in the Options totals too; this is the bitcoin part.
    Bought options are trades, not income, and are left out here as on the Income page."""
    today = date.fromisoformat(model['today']) if model.get('today') else eastern_now().date()
    yr_ago, ytd = (today - timedelta(days=365)).isoformat(), f'{today.year}-01-01'
    days = sorted(closes)

    def close_on(d):
        if d in closes:
            return closes[d]
        i = bisect.bisect_right(days, d) - 1
        return closes[days[i]] if i >= 0 else None

    rows = [r for a in model['accounts'] for r in option_closes(a.get('opt_realized')) if r.get('short') and _und(r['underlying']) in syms]
    longs = [r for a in model['accounts'] for r in option_closes(a.get('opt_realized')) if not r.get('short') and _und(r['underlying']) in syms]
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
                               'expiry': o['expiry'], 'qty': -o['qty'], 'received': got, 'value': o.get('value'), 'mark': o.get('mark'),
                               'quote_at': o.get('quote_at'), 'quoted': o.get('quoted'), 'stale': bool(o.get('stale')),
                               'pnl': o.get('pnl') if o.get('quoted') and not o.get('stale') else None,
                               'account': a['name'], 'account_id': a.get('id'),
                               'sats': got / btc * COIN if btc else None})
    opened.sort(key=lambda x: (x['expiry'], x['symbol']))
    all_ttm = (model.get('options') or {}).get('short_ttm')
    return {'total': total, 'by_symbol': sorted(by_sym.values(), key=lambda x: -x['pnl']),
            'months': sorted(by_month.values(), key=lambda x: x['month']), 'open': opened,
            'open_received': sum(x['received'] for x in opened), 'share_ttm': total['ttm'] / all_ttm if all_ttm and all_ttm > 0 else None,
            'all_ttm': all_ttm, 'bought': {'pnl': sum(r['pnl'] for r in longs), 'n': len(longs)}, 'since': min((r['date'] for r in rows), default=None)}

