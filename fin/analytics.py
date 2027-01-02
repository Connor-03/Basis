"""Builds the whole portfolio picture from stored rows, cached prices and live quotes.

Returns are time-weighted (deposits and withdrawals do not count as gains). The VOO / QQQM comparison puts every
deposit and withdrawal into the benchmark on the same day, dividends reinvested, so both sides had the same money at
the same times. All the formulas the grades use are listed in GRADE_RULES and shown in the app.
"""
import json
import math
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache

from . import fx, market, snaptrade
from .m2 import M2
from .engine import Replay, closes
from .util import SHELTERED
from .imports import account_events, crypto_sources

BENCH = ['VOO', 'QQQM']
EXTRA = ['^IRX', 'BTC-USD']
TRADING_DAYS = 252

GRADE_RULES = {
    'performance': 'Yearly return minus VOO over the same dates: A at +5 points or better, B 0 to +5, C -5 to 0, '
                   'D -10 to -5, F below -10.',
    'm2': 'Yearly return minus the yearly growth of the M2 money supply over the same dates: A at +10 points or better, '
          'B +5 to +10, C 0 to +5, D -5 to 0, F below -5. Under M2 loses to new money even when the number is positive.',
    'risk_adjusted': 'Sharpe ratio (yearly return above T-bills divided by yearly volatility): A 1.5+, B 1.0 to 1.5, '
                     'C 0.5 to 1.0, D 0 to 0.5, F below 0.',
    'diversification': 'Effective number of holdings (1 / sum of squared weights) and the largest sector: A 20+ '
                       'holdings and no sector over 35%, B 12+ and 50%, C 8+ and 60%, D 4+, F fewer.',
    'margin': 'How far the whole portfolio can fall before a margin call: A no margin or 50%+, B 35 to 50%, '
              'C 25 to 35%, D 15 to 25%, F under 15%.',
    'costs': 'Margin interest and fees over the last 12 months as a share of account value: A under 0.5%, '
             'B 0.5 to 1.5%, C 1.5 to 3%, D 3 to 5%, F over 5%.',
}

LEV_RE = re.compile(r'\b([23])x\b|\bultra(pro)?\b|leverag', re.I)
INCOME_RE = re.compile(r'income|weeklypay|yieldmax|premium|option income|covered call|high income|buywrite', re.I)
PREF_RE = re.compile(r'preferred|perpetual', re.I)


def _f(x):
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else x


class Prices:
    """Daily closes from the cache. px() gives the price actually traded that day (split factors undone)."""

    def __init__(self, db, symbols):
        self.bars, self.splits = {}, defaultdict(list)
        self.load(db, symbols)
        for r in db.q('SELECT symbol, d, ratio FROM splits ORDER BY d'):
            self.splits[r['symbol']].append((r['d'], r['ratio']))
        self.trade_px = defaultdict(list)
        self.statement_px = defaultdict(list)
        self.split_list = {k: list(v) for k, v in self.splits.items()}
        self.live, self.live_day = {}, None

    def load(self, db, symbols):
        """Read the daily bars of symbols not loaded yet (one query per hundred symbols)."""
        syms = sorted(set(s for s in symbols if s and s not in self.bars))
        for i in range(0, len(syms), 100):
            part = syms[i:i + 100]
            got = defaultdict(lambda: ([], [], []))
            for sym, d, close, adj in db.tuples(f"SELECT symbol, d, close, adj FROM prices WHERE symbol IN ({','.join('?' * len(part))}) ORDER BY symbol, d", part):
                b = got[sym]
                b[0].append(d)
                b[1].append(close)
                b[2].append(adj)
            self.bars.update(got)

    def set_live(self, prices, day):
        """Today's moves (shares from the broker's counts before the rows arrive) are valued at live prices."""
        self.live, self.live_day = {k: v for k, v in prices.items() if v}, day

    def add_trade_prices(self, events):
        for e in events:
            if e.get('kind') == 'trade' and e.get('price'):
                self.trade_px[e['symbol']].append((e['date'], e['price']))
            elif e.get('sub') == 'snapshot' and e.get('symbol') and e.get('price') is not None:
                self.statement_px[e['symbol']].append((e['date'], e['price']))
        for series in (self.trade_px, self.statement_px):
            for rows in series.values():
                rows.sort()

    def statement(self, s, d):
        # Use only when there is no market close, live quote or more recent fill.
        rows = self.statement_px.get(s)
        if not rows or rows[0][0] > d or (self.live_day and d >= self.live_day and s in self.live):
            return None
        bars = self.bars.get(s)
        if bars and bars[0] and bars[0][0] <= d:
            return None
        day, price = rows[bisect_right(rows, (d, math.inf)) - 1]
        trades = self.trade_px.get(s)
        if trades:
            i = bisect_right(trades, (d, math.inf)) - 1
            if i >= 0 and trades[i][0] >= day:
                return None
        return day, price * self._factor(s, d) / self._factor(s, day)

    def _factor(self, s, d):
        f = 1.0
        for sd, r in self.splits.get(s, ()):
            if sd > d and r:
                f *= r
        return f

    def px(self, s, d):
        if self.live_day and d >= self.live_day and s in self.live:
            return self.live[s]
        b = self.bars.get(s)
        if b:
            i = bisect_right(b[0], d) - 1
            if i >= 0:
                return b[1][i] * self._factor(s, d)
        if s.endswith('=X'):
            return None                      # never convert earlier cash at a later rate
        fallback = self.statement(s, d)
        if fallback:
            return fallback[1]
        t = self.trade_px.get(s)
        if t:
            i = bisect_right([x[0] for x in t], d) - 1
            day, price = t[max(0, i)]
            return price * (self._factor(s, d) / self._factor(s, day))   # a fill from before a split, in today's shares
        if b and b[0]:
            return b[1][0] * self._factor(s, d)
        return None

    def on(self, s, d):
        """The price on d, or None when the symbol had no price yet by then (listed later)."""
        fallback = self.statement(s, d)
        if fallback:
            return fallback[1]
        b = self.bars.get(s)
        if b and b[0]:
            return self.px(s, d) if b[0][0] <= d else None
        t = self.trade_px.get(s)
        return self.px(s, d) if t and t[0][0] <= d else None

    def adj(self, s, d):
        b = self.bars.get(s)
        if not b:
            return None
        i = bisect_right(b[0], d) - 1
        return b[2][i] if i >= 0 else None

    def dates(self, s, start, end):
        b = self.bars.get(s)
        if not b:
            return []
        i = bisect_right(b[0], start) - 1
        return [d for d in b[0][max(i, 0):] if start <= d <= end]

    def returns(self, s, start):
        """Daily returns by date. A move across a missed session is not one day's return, so it is left out."""
        b = self.bars.get(s)
        if not b:
            return {}
        out, prev, last = {}, None, None
        for d, a in zip(b[0], b[2]):
            if d >= start and prev and not skipped(last, d):
                out[d] = a / prev - 1
            prev, last = a, d
        return out


# ---- gaps in the prices (fin/advice.py uses these too) --------------------------------------------------------------
@lru_cache(maxsize=30000)
def skipped(a, b):
    """Whether a trading session lies between two dates, so the move from one to the other is not one day's."""
    a, b = date.fromisoformat(a), date.fromisoformat(b)
    return any(market.trading_day(a + timedelta(days=i)) for i in range(1, (b - a).days))


def gap_returns(px, dates):
    """(moves, daily). moves[i] is the move into day i since the last price there was, None on a day without one: a
    missing price is not a 0% day, and the next one carries the whole move. daily[i] says it is one session's move, the
    only kind that counts in volatility, Sharpe, Sortino, beta, and best and worst days."""
    moves, daily, last = [None] * len(px), [False] * len(px), None
    for i, v in enumerate(px):
        if not v:
            continue
        if last is not None:
            moves[i] = v / px[last] - 1
            daily[i] = last == i - 1 and market.trading_day(date.fromisoformat(dates[i])) and not skipped(dates[last], dates[i])
        last = i
    return moves, daily


def gap_money(px, flow, i0, i1):
    """Whether money moved on a day without a price between i0 and i1: what it bought is unknown, so the comparison
    is incomplete. Money that came in on the last day has earned nothing yet either way."""
    return not px[i0] or any(not px[i] and abs(flow[i] or 0.0) > 0.005 for i in range(i0 + 1, i1))


def beta_of(pairs):
    """Beta of the first of each pair of daily returns against the second."""
    mx, my = _mean([p[1] for p in pairs]), _mean([p[0] for p in pairs])
    var = sum((p[1] - mx) ** 2 for p in pairs)
    return sum((p[0] - my) * (p[1] - mx) for p in pairs) / var if var else None


# ---- helpers -------------------------------------------------------------------------------------------------------
def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _std(xs):
    if len(xs) < 2:
        return None
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _grade(v, cuts, reverse=False):
    if v is None:
        return None
    letters = 'ABCDF'
    for i, c in enumerate(cuts):
        if (v <= c) if reverse else (v >= c):
            return letters[i]
    return 'F'


def xirr(flows):
    """flows: [(iso_date, amount)] from the investor's side (deposits negative, final value positive)."""
    if not flows or not any(a > 0 for _, a in flows) or not any(a < 0 for _, a in flows):
        return None
    t0 = date.fromisoformat(min(d for d, _ in flows))
    pts = [((date.fromisoformat(d) - t0).days / 365.0, a) for d, a in flows]
    f = lambda r: sum(a / (1 + r) ** t for t, a in pts)
    lo, hi = -0.99, 10.0
    flo, fhi = f(lo), f(hi)
    if flo * fhi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        fm = f(mid)
        if abs(fm) < 1e-7:
            break
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return mid


def classify(sym, q, prof, name):
    """Asset class from the quote type and the fund's own name (no hand-made lists)."""
    t = (q or {}).get('quoteType') or (prof or {}).get('type') or ''
    nm = name or (q or {}).get('longName') or (q or {}).get('shortName') or ''
    if t == 'CRYPTOCURRENCY':
        return 'Crypto'
    if PREF_RE.search(nm):
        return 'Preferred stock'
    if t == 'ETF' or t == 'MUTUALFUND':
        if LEV_RE.search(nm):
            return 'Leveraged ETF'
        if INCOME_RE.search(nm):
            return 'Option income ETF'
        return 'ETF'
    return 'Stock'


# The "By type" groups. Coins split into Bitcoin and the rest. Stocks and funds join them when they are built around
# holding the coins: funds named for a coin, companies whose own description says they hold it as a treasury, and the
# well-known ones listed here (so they are right before a description has been fetched). Any symbol can be moved or kept
# out by hand in Settings (setting type_groups: {SYMBOL: group, or 'none' to keep it out}).
BITCOIN, CRYPTO = 'Bitcoin & Equivalents', 'Crypto & Equivalents'
BTC_KNOWN = {'MSTR', 'STRK', 'STRF', 'STRD', 'STRC', 'ASST', 'SATA', 'XXI', 'CEP', 'SMLR', 'NAKA', 'BRR', 'MTPLF', 'KULR',
             'IBIT', 'FBTC', 'GBTC', 'BITB', 'ARKB', 'BTC', 'HODL', 'BRRR', 'EZBC', 'BTCO', 'BTCW', 'BITO'}
CRYPTO_KNOWN = {'BMNR', 'SBET', 'BTBT', 'ETHZ', 'ETHM', 'ETHA', 'FETH', 'ETHE', 'ETH', 'ETHV', 'ETHW', 'UPXI', 'DFDV',
                'FWDI', 'BSOL', 'GSOL'}
BTC_FUND_RE = re.compile(r'\bbitcoin\b', re.I)
CRYPTO_FUND_RE = re.compile(r'\bether(eum)?\b|\bsolana\b|\bxrp\b|\bcrypto', re.I)
# a company's own description: holding the coin is the business, not a mention in passing (miners stay stocks)
TREASURY_RE = re.compile(r'(bitcoin|btc|ether(?:eum)?|eth|solana|sol|digital asset|crypto(?:currency)?)[ -]treasury|'
                         r'treasury (?:company|strategy|reserve)[^.]{0,80}(bitcoin|ether(?:eum)?|solana|digital asset)|'
                         r'(?:acquir|accumulat|hold)\w*[^.]{0,40}(bitcoin|ether(?:eum)?|solana)[^.]{0,40}'
                         r'(?:treasury|reserve|balance sheet)|'
                         r'accumulating (bitcoin|ether(?:eum)?|solana)|'
                         r'acquiring,? (?:and )?holding[^.;]{0,30}(bitcoin|ether(?:eum)?|solana|digital assets)', re.I)
TYPE_GROUPS_DEFAULT = {}


def type_groups(db):
    g = db.setting('type_groups', None)
    return TYPE_GROUPS_DEFAULT if g is None else g


def auto_group(sym, cls, name, prof=None):
    """(group or None, why) without the hand-made overrides."""
    if cls == 'Crypto':
        return (BITCOIN if sym.split('-')[0] == 'BTC' else CRYPTO), 'coin'
    if sym in BTC_KNOWN:
        return BITCOIN, 'known'
    if sym in CRYPTO_KNOWN:
        return CRYPTO, 'known'
    if cls.endswith('ETF'):
        if BTC_FUND_RE.search(name or ''):
            return BITCOIN, 'fund name'
        if CRYPTO_FUND_RE.search(name or ''):
            return CRYPTO, 'fund name'
    m = TREASURY_RE.search((prof or {}).get('summary') or '')
    if m:
        coin = next((g for g in m.groups() if g), '').lower()
        return (BITCOIN if coin in ('bitcoin', 'btc') else CRYPTO), 'its description'
    return None, None


def type_group(sym, cls, name, groups, prof=None):
    if sym in groups:
        return cls if groups[sym] in ('none', '', None) else groups[sym]
    return auto_group(sym, cls, name, prof)[0] or cls


def leverage(name):
    m = re.search(r'\b([23])x\b', name or '', re.I)
    return int(m.group(1)) if m else (2 if LEV_RE.search(name or '') else 1)


# ---- main ----------------------------------------------------------------------------------------------------------
def build(db, quotes, today=None, pending=True, hidden=False):
    """The whole model. pending=False leaves out the share counts the broker shows that the activity rows do not
    explain yet (_pending): the first matching with a broker compares against the rows alone. Accounts turned off in
    Settings are left out as if they did not exist; hidden=True keeps them (matching with the broker needs every one)."""
    today = today or market.today().isoformat()
    accounts = db.q('SELECT * FROM accounts' + ('' if hidden else ' WHERE NOT hidden') + ' ORDER BY sort, id')
    for a in accounts:
        a['_balances'] = db.q('SELECT d, kind, value, note FROM balances WHERE account_id=? AND d<=? ORDER BY d, id', (a['id'], today))
        sa = db.q('SELECT meta FROM snap_accounts WHERE account_id=?', (a['id'],))
        a['_linked'] = bool(sa)
        nets = [json.loads(x['meta'] or '{}').get('net_value') for x in sa]

        def dollars(values):
            pairs = [(v, c) for v, c in values if v is not None]
            rates = {c: fx.rate_now(db, c) for c in {c for _, c in pairs}}
            total, missing = fx.in_dollars(pairs, rates)
            return total if pairs and not missing else None

        a['_broker_value'] = dollars(fx.money(n) for n in nets)
        snap = snaptrade.latest_snapshot(db, a['id']) if sa else None
        bal = json.loads((snap or {}).get('balances') or '[]')
        a['_snapbal'] = {'at': snap['at'], **{
            k: dollars(fx.money(b.get(k), b.get('currency')) for b in bal)
            for k in ('cash', 'buying_power')}} if bal else None
    profiles = {r['symbol']: json.loads(r['profile']) for r in db.q('SELECT symbol, profile FROM symbols WHERE profile IS NOT NULL')}
    maint_over = db.setting('maintenance_by_account', {}) or {}
    groups = type_groups(db)
    margin_rates = db.setting('margin_rates', {}) or {}

    per, notes = [], []
    funding = crypto_sources(db)
    questions = db.setting('rename_questions', []) or []
    active_questions = []
    for a in db.q('SELECT id, name FROM accounts'):
        if snaptrade.has_positions(db, a['id']) and snaptrade.has_broker_history(db, a['id']):
            notes.append(f"{a['name']} (account {a['id']}) has positions statements and broker history. "
                         "Shares may be counted twice. Review the imports in Settings before relying on totals.")
    all_syms = set(BENCH + EXTRA)
    for a in accounts:
        all_syms.update(r['symbol'] for r in db.q('SELECT symbol FROM opening WHERE account_id=?', (a['id'],)))
        evs, basis_snap = account_events(db, a['id'])
        if a['id'] in funding and funding[a['id']] is None and any(e['kind'] == 'trade' and e['date'] <= today for e in evs):
            notes.append(f"{a['name']} (account {a['id']}) has no selected Robinhood funding account. "
                         "No transfer was inferred. Check the taxable accounts in Settings.")
        evs = [e for e in evs if e['date'] <= today]
        for e in evs:
            if e.get('code') == 'INVALID':
                notes.append(f"{a['name']} (account {a['id']}), {e['date']}, import {e['import_id']}. {e['desc']}")
        all_syms |= {e['symbol'] for e in evs if e.get('symbol') and e['kind'] in ('trade', 'transfer_sec', 'split', 'split_units')}
        all_syms |= {e['option']['underlying'] for e in evs if e.get('option')}
        per.append((a, evs, basis_snap))
    manual = db.q('SELECT * FROM manual ORDER BY id')
    all_syms |= {m['symbol'] for m in manual if m.get('symbol')}
    curs = {e['currency'] for _, evs, _ in per for e in evs if e.get('currency')}
    all_syms |= {fx.pair(c) for c in curs}
    prices = Prices(db, all_syms)
    for a, evs, _ in per:
        _in_dollars(evs, prices)
        for e in evs:
            if e.get('sub') == 'return_of_capital' and not e.get('ex_date'):
                ex = db.tuples('SELECT DISTINCT ex FROM divs WHERE symbol=? AND pay=? AND ex<=?',
                               (e['symbol'], e.get('pay_date') or e['date'], e['date']))
                if len(ex) == 1:
                    e['ex_date'] = ex[0][0]
        for pair, day in sorted({(e['missing_fx'], e['date']) for e in evs if e.get('missing_fx')}):
            notes.append(f"{a['name']} (account {a['id']}) has no {pair} rate for {day}. "
                         "Amounts needing that rate are excluded from dollar totals.")
        prices.add_trade_prices(evs)
        evs[:] = [e for e in evs if e['kind'] != 'snapshot_price']
    # Future split announcements must not change current share counts.
    for sym, rows in prices.splits.items():
        prices.split_list[sym] = prices.splits[sym] = [(d, r) for d, r in rows if d <= today]
    # A missing refresh can leave an old trade in the cache even after a newer
    # daily close has arrived. Do not let it override the close on a rebuild.
    quotes = dict(quotes)
    for sym, q in quotes.items():
        bars = prices.bars.get(sym)
        at = live_price(q, est=False)['at'] or q.get('fetched_at')
        if not bars or not at:
            continue
        i = bisect_right(bars[0], today) - 1
        if i >= 0 and bars[0][i] > market.eastern(at).date().isoformat():
            quotes[sym] = {**q, 'regularMarketPrice': bars[1][i] * prices._factor(sym, bars[0][i]),
                           'regularMarketPreviousClose': None, 'regularMarketChangePercent': None,
                           'preMarketPrice': None, 'postMarketPrice': None, 'est': None,
                           'stale': True, 'price_date': bars[0][i]}
    prices.set_live({sym: live_price(q)['live'] for sym, q in quotes.items()}, today)

    # pass 1: replay each account, then add the share counts the broker shows now that the activity rows lack
    ctx = []
    for a, evs, basis_snap in per:
        basis = dict(basis_snap)
        for b in db.q('SELECT symbol, d, cost FROM basis WHERE account_id=?', (a['id'],)):
            basis[(b['symbol'], b['d'])] = b['cost']
        opening = db.q('SELECT symbol, qty, cost, as_of AS date FROM opening WHERE account_id=? '
                       'AND (as_of IS NULL OR as_of<=?)', (a['id'], today))
        rp = _replay_reconciled(db, a, evs, opening, basis, prices, quotes, today)
        unresolved = set()
        for q in questions:
            if q['account_id'] == a['id'] and a['_linked'] and rp.held(q['old']) > 0:
                reported, _ = snaptrade.broker_positions(db, a['id'])
                if reported is not None and (q['old'] in reported or q['new'] not in reported
                                             or reported[q['new']]['qty'] <= rp.held(q['new']) + 1e-6):
                    continue
                active_questions.append(q)
                unresolved.update((q['old'], q['new']))
                notes.append(f"{a['name']} (account {a['id']}). Did {q['old']} become {q['new']}? "
                             "Check the broker statement. Neither symbol has been adjusted for this difference.")
        pend, pbasis = _pending(db, a, rp, prices, quotes, today, unresolved) if pending else ([], {})
        if pend:
            prices.load(db, {e['symbol'] for e in pend})       # their price history too, for charts and correlations
            evs = evs + pend
            basis.update(pbasis)
            all_syms |= {e['symbol'] for e in pend}
            rp = _replay_reconciled(db, a, evs, opening, basis, prices, quotes, today)
        ctx.append({'a': a, 'evs': evs, 'basis': basis, 'opening': opening, 'rp': rp, 'pending': pend})
    # pass 2: transfers between your own accounts (logged under Moves): carry lots across, count what is in transit
    transit, transit_hist = _transfers(db, ctx, prices, quotes, today)

    out_accounts, hist_by_acct = [], []
    combined = {}
    first_date = None
    for c in ctx:
        a, evs, opening, rp = c['a'], c['evs'], c['opening'], c['rp']
        acct = _account_now(a, rp, evs, prices, quotes, profiles, maint_over.get(str(a['id']), {}),
                            today, opening, margin_rates)
        acct['pending'] = [{'symbol': e['symbol'], 'qty': e['qty']} for e in c['pending'] if e['kind'] == 'transfer_sec']
        acct['pending_options'] = [{'key': e['option']['key'], 'qty': e['qty'] * (1 if e['side'] == 'buy' else -1)}
                                   for e in c['pending'] if e['kind'] in ('option_trade', 'option_close')]
        out_accounts.append(acct)
        h = _history(a, rp, evs, prices, opening, today, acct)
        h['account_id'] = a['id']
        hist_by_acct.append(h)
        # an account that reads zero after having money in it (moved out or closed) drops off the dashboard
        if h['value'] and abs(acct['equity']) < 1 and not acct['positions'] and not acct['options'] and \
                not acct.get('value_note') and max(abs(v) for v in h['value']) >= 1:
            last = max((i for i, v in enumerate(h['value']) if abs(v) >= 1), default=None)
            acct['closed'] = True
            acct['closed_on'] = h['dates'][last + 1] if last is not None and last + 1 < len(h['dates']) else today
        if h['dates']:
            first_date = min(first_date or h['dates'][0], h['dates'][0])
        for sym, pos in acct['positions'].items():
            c = combined.setdefault(sym, {'symbol': sym, 'qty': 0.0, 'value': 0.0, 'cost': 0.0, 'cost_complete': True,
                                          'day_change': 0.0, 'accounts': [], 'name': pos['name'], 'class': pos['class'],
                                          'type': type_group(sym, pos['class'], pos['name'], groups, profiles.get(sym)),
                                          'price': pos['price'], 'change_pct': pos['change_pct'], 'sector': pos['sector'],
                                          'income': 0.0, 'income_ttm': 0.0, 'first': pos['first'], 'lots': [],
                                          'earnings': pos.get('earnings'), 'ext_pct': pos['ext_pct'], 'last_trade': pos['last_trade'],
                                          'est': pos['est'], 'est_move': 0.0, 'stale': pos['stale'],
                                          'quote_at': pos['quote_at'], 'price_date': pos['price_date'],
                                          'price_source': pos.get('price_source')})
            c['qty'] += pos['qty']
            c['value'] += pos['value'] or 0
            c['day_change'] += pos['day_change'] or 0
            c['est_move'] += pos['est_move'] or 0
            if pos['cost'] is None:
                c['cost_complete'] = False
            c['cost'] += pos['cost_known'] or 0
            c['accounts'].append({'account': a['name'], 'id': a['id'], 'qty': pos['qty'], 'value': pos['value'],
                                  'avg_cost': pos['cost'] / pos['qty'] if pos['cost'] is not None and pos['qty'] else None})
            c['lots'].extend({**l, 'account': a['name'], 'account_id': a['id']} for l in pos['lots'])
            c['first'] = min(filter(None, [c['first'], pos['first']]), default=None)

    # manual assets (crypto held elsewhere, cash, anything else)
    unpriced = {s for s, p in combined.items() if p['qty'] and p['price'] is None}
    manual_rows, manual_total = [], 0.0
    for m in manual:
        v = m['value']
        q = quotes.get(m['symbol']) if m.get('symbol') else None
        if m.get('symbol') and m.get('qty') is not None:
            p = (q or {}).get('regularMarketPrice') or prices.px(m['symbol'], today)
            if p is None and m['qty']:
                unpriced.add(m['symbol'])
            v = (p or 0) * m['qty']
        v = v or 0
        sign = -1 if m['liability'] else 1
        manual_total += sign * v
        manual_rows.append({**m, 'value_now': v, 'price': (q or {}).get('regularMarketPrice'),
                            'change_pct': (q or {}).get('regularMarketChangePercent')})

    if unpriced:
        notes.append("Totals are incomplete. No price for " + ', '.join(sorted(unpriced)) + ".")
    for sym, pos in sorted(combined.items()):
        if pos.get('price_source') == 'statement':
            notes.append(f"{sym} uses the statement price from {pos['price_date']}. No market quote is available.")
    if transit_hist:
        hist_by_acct.append(transit_hist)
    hist = _combine(hist_by_acct, prices)
    btc_syms = {sym for sym, c in combined.items() if c['type'] == BITCOIN} | BTC_KNOWN | {sym for sym, g in groups.items() if g == BITCOIN}
    is_btc = lambda sym: sym in btc_syms or sym.startswith('BTC-')
    btc_held = _held_by_day(hist['dates'], hist_by_acct, prices, is_btc)
    btc_opts = _opts_by_day(hist['dates'], hist_by_acct, prices, is_btc)
    btc_deals = _coin_deals([c['rp'] for c in ctx], [a['name'] for a in out_accounts], is_btc, prices, hist['dates'],
                           [a['id'] for a in out_accounts])
    glory = _glory(hist, hist_by_acct, prices)
    if glory:
        hist['glory'], hist['glory_effect'] = glory['line'], glory['effect']
    m2 = M2(db)
    perf = _performance(hist, prices, today, m2)
    positions = sorted(combined.values(), key=lambda p: -(p['value'] or 0))
    invested = sum(p['value'] for p in positions)
    for p in positions:
        p['weight'] = p['value'] / invested if invested else 0
        p['gain'] = p['value'] - p['cost'] if p['cost_complete'] and p['price'] is not None else None
        p['gain_pct'] = p['gain'] / p['cost'] if p['gain'] is not None and p['cost'] else None
        p['avg_cost'] = p['cost'] / p['qty'] if p['cost_complete'] and p['qty'] else None
    # distance from the all-time high, at the live price; a high made today (or after hours) counts at once
    try:
        highs = {r['symbol']: r for r in db.q('SELECT symbol, high, d FROM ath WHERE high IS NOT NULL')}
    except Exception:
        highs = {}
    for p in positions:
        a = highs.get(p['symbol'])
        if not a or not p['price']:
            continue
        high, d = a['high'], a['d']
        for cand in ((quotes.get(p['symbol']) or {}).get('regularMarketDayHigh'), p['last_trade'] or p['price']):
            if cand and cand > high:
                high, d = cand, today
        p['ath'], p['ath_date'], p['from_ath'] = high, d, p['price'] / high - 1
    selling = db.setting('sells_options')                    # the owner's switch: off until it is turned on
    income = _income(db, out_accounts, positions, today, bool(selling), ctx)
    for p in positions:
        inc = income['by_symbol'].get(p['symbol']) or {}
        p['income'] = inc.get('annual') or 0
        p['income_ttm'] = inc.get('ttm') or 0
        p['yield'] = p['income'] / p['value'] if p['value'] else None
    if m2.ready:
        # each holding against M2 since it was bought: what its cost would be if it had only kept up with the money supply
        lv_now = m2.level(today)
        for p in positions:
            lots = [l for l in p['lots'] if l.get('cost') and l.get('date')]
            if p['cost_complete'] and lots and p['value']:
                kept = sum(l['cost'] * lv_now / m2.level(l['date']) for l in lots)
                p['m2_cost'] = kept
                p['vs_m2'] = p['value'] / kept - 1 if kept > 0 else None
    divers = _diversification(positions, profiles, prices, today)
    for acct in out_accounts:
        mg = acct.get('margin')
        if not mg:
            continue
        # a broker's crypto account carries no margin, so it is shown, not counted:
        # selling it pays down the loan, which adds its full value to the buffer
        crypto = [x for x, a in zip(out_accounts, accounts) if a['broker'] == acct['broker'] and a['kind'] == 'crypto']
        if crypto:
            mg['crypto'] = sum(x['equity'] for x in crypto)
            mg['crypto_label'] = ', '.join(x['name'] for x in crypto)
    margin = [acct['margin'] for acct in out_accounts if acct.get('margin')]
    for mg in margin:
        if m2.ready and mg.get('rate'):
            mg['m2_yoy'] = m2.yoy
            mg['vs_m2'] = mg['rate'] - m2.yoy            # negative: the loan costs less than money is being created
    # leverage: what the margin accounts hold for each dollar of your own money in them. Retirement accounts are left
    # out (they are not collateral and cannot be borrowed against); a second figure covers every non-retirement account
    lev = None
    m_eq = sum(mg['equity'] for mg in margin)
    m_debt = sum(mg['debt'] for mg in margin)
    if margin and m_eq > 0:
        tax = [(x, a) for x, a in zip(out_accounts, accounts) if a['kind'] not in SHELTERED]
        t_eq = sum(x['equity'] for x, _ in tax)
        t_debt = sum(max(-x['cash'], 0.0) for x, _ in tax)
        lev = {'margin': (m_eq + m_debt) / m_eq, 'equity': m_eq, 'debt': m_debt, 'held': m_eq + m_debt,
               'accounts': [mg['account'] for mg in margin], 'account_ids': [mg['account_id'] for mg in margin],
               'taxable': (t_eq + t_debt) / t_eq if t_eq > 0 else None, 'taxable_equity': t_eq}

    transit_value = sum(t['value'] for t in transit)
    total_accounts = sum(acct['equity'] for acct in out_accounts) + transit_value
    net_worth = total_accounts + manual_total
    loan_now = sum(max(-acct['cash'], 0.0) for acct in out_accounts)
    day_change = sum(acct['day_change'] for acct in out_accounts) + sum(
        (-1 if m['liability'] else 1) * m['value_now'] * m['change_pct'] / (100 + m['change_pct'])
        for m in manual_rows if m.get('change_pct') not in (None, -100))
    costs = _costs(out_accounts, today)
    ext_move = sum(acct.get('ext_change') or 0 for acct in out_accounts)
    ext_at = max((acct.get('ext_at') or 0 for acct in out_accounts), default=0)
    ext_kind = next((acct['ext_kind'] for acct in sorted(out_accounts, key=lambda x: -(x.get('ext_at') or 0)) if acct.get('ext_kind')), None)
    extended = {'move': ext_move, 'session': ext_kind, 'at': ext_at, 'net_worth': net_worth} if ext_kind and abs(ext_move) >= 0.5 else None
    est_at = max((acct.get('est_at') or 0 for acct in out_accounts), default=0)
    estimated = {'move': sum(acct.get('est_change') or 0 for acct in out_accounts), 'at': est_at} if est_at else None
    grades = _grades(perf, divers, margin, costs, total_accounts)
    gaps = [{'account': acct['name'], 'account_id': acct['id'], **acct['gaps']} for acct in out_accounts]
    options = _options_summary(out_accounts, today)
    shares = [{'symbol': p['symbol'], 'qty': p['qty'], 'name': p['name']} for p in positions]

    return {
        'as_of': datetime.now().isoformat(timespec='seconds'), 'today': today,
        'net_worth': net_worth, 'day_change': day_change, 'accounts_total': total_accounts,
        'assets': net_worth + loan_now, 'loan': loan_now,
        'glory': _glory_summary(glory, positions, prices, hist, today,
                                [o for a in out_accounts for o in a.get('options') or () if o['qty'] > 0 and o['status'] == 'open']),
        'm2': m2.info(), 'leverage': lev,
        'type_auto': sorted(({'symbol': p['symbol'], 'group': g, 'why': w} for p in positions
                             for g, w in [auto_group(p['symbol'], p['class'], p['name'], profiles.get(p['symbol']))]
                             if g and w != 'coin'), key=lambda r: r['symbol']),
        'manual_total': manual_total, 'invested': invested, 'unpriced': sorted(unpriced), 'notes': notes,
        'rename_questions': active_questions, 'symbol_aliases': db.setting('symbol_aliases', {}) or {},
        'accounts': [{k: v for k, v in acct.items() if k not in ('positions', 'replay')} for acct in out_accounts],
        'positions': positions, 'manual': manual_rows, 'history': hist, 'performance': perf, 'income': income,
        'diversification': divers, 'margin': margin, 'grades': grades, 'grade_rules': GRADE_RULES,
        'sells_options': bool(selling), 'sells_options_set': selling is not None,
        'gaps': gaps, 'options': options, 'costs': costs, 'share_counts': shares, 'extended': extended, 'estimated': estimated, 'transit': transit,
        'symbols_needed': sorted(s for s in all_syms if s),
        'opening_count': sum(len(db.q('SELECT id FROM opening WHERE account_id=?', (a['id'],))) for a in accounts),
        'hidden_accounts': [] if hidden else db.q('SELECT id, name FROM accounts WHERE hidden ORDER BY sort, id'),
        'btc_held': btc_held, 'btc_deals': btc_deals, 'btc_opts': btc_opts,
    }


def _replay_reconciled(db, a, evs, opening, basis, prices, quotes, today):
    """Replay, then line the account up with balances you confirmed. Robinhood's export leaves out Robinhood Crypto
    and Spending, so money can leave without a row; each confirmed balance adds the difference as an outside transfer
    on that date (it is a flow, so it never counts as a gain or loss)."""
    extra = []
    for b in db_balances(a):
        rp = Replay(a['name'], opening, 0.0, basis, prices.px).run(evs + extra, prices.split_list)
        snap = None
        for s in rp.snapshots:
            if s[0] <= b['d']:
                snap = s
        if snap is None:
            hold, cash, oc = {o['symbol']: o['qty'] for o in opening}, 0.0, 0.0
        else:
            hold, cash, oc = snap[1], snap[2], snap[3]
        if b['kind'] == 'cash':
            diff = b['value'] - cash
        else:
            if b['d'] >= today:
                lmv = sum(q * ((quotes.get(s) or {}).get('regularMarketPrice') or prices.px(s, today) or 0)
                          for s, q in hold.items())
            else:
                lmv = sum(q * (prices.px(s, b['d']) or 0) for s, q in hold.items())
            diff = b['value'] - (lmv + cash + oc)
        if abs(diff) >= 0.01:
            extra.append({'date': b['d'], 'settle': b['d'], 'code': 'BAL', 'symbol': '', 'qty': None, 'price': None,
                          'amount': diff, 'kind': 'flow', 'sub': 'reconcile', 'pos': 0, 'import_id': 10 ** 9,
                          'desc': f"Balance check: {b['kind']} confirmed at ${b['value']:,.2f}. "
                                  f"Difference moved in or out outside the export (crypto, Spending). {b['note'] or ''}".strip()})
    return Replay(a['name'], opening, 0.0, basis, prices.px).run(evs + extra, prices.split_list)


def _pending(db, a, rp, prices, quotes, today, unresolved=()):
    """Share counts the broker shows now that the activity rows (a day late through SnapTrade) do not have yet: today's
    trades, transfers and crypto deposits. Added as shares moved in or out today, so values, the margin estimate and
    the holdings are right the same hour (the broker's cash is already current); the rows replace them once they land.
    Left out: a split the broker has not applied yet, dust under $1, and a broker list that looks incomplete."""
    if not a.get('_linked'):
        return [], {}
    snap = snaptrade.latest_snapshot(db, a['id'])
    if not snap or (datetime.now() - datetime.fromisoformat(snap['at'])).total_seconds() > 12 * 3600:
        return [], {}
    theirs, _ = snaptrade.broker_positions(db, a['id'])
    if theirs is None:
        return [], {}
    held = rp.holdings()
    ours = {s: h['qty'] for s, h in held.items()}
    cutoff = (date.fromisoformat(today) - timedelta(days=14)).isoformat()
    rows = []
    for sym in sorted(set(ours) | set(theirs)):
        if sym in unresolved:
            continue
        oq, tq = ours.get(sym, 0.0), (theirs.get(sym) or {}).get('qty') or 0.0
        diff = tq - oq
        if abs(diff) <= 1e-6:
            continue
        # a recent split the broker has not applied yet (a broker can list the old count for a day or two)
        if any(d >= cutoff and r and tq and abs(tq * r - oq) <= 0.01 * max(oq, 1e-9)
               for d, r in prices.split_list.get(sym, ())):
            continue
        px = live_price(quotes.get(sym) or {})['live'] or prices.px(sym, today)
        if px is not None and abs(diff) * px < 1.0:
            continue
        rows.append((sym, diff, oq, (theirs.get(sym) or {}).get('avg_cost')))
    gone = [r for r in rows if r[1] < 0]
    if len(gone) > max(5, 0.3 * len(ours)):
        # many holdings missing at once: trust it only when the broker says the account is empty (moved out or closed)
        net = a.get('_broker_value')
        long_value = sum(q * (prices.px(s, today) or 0) for s, q in ours.items())
        if theirs or net is None or net > max(50.0, 0.2 * long_value):
            return _pending_options(db, a, rp, today), {}
    evs, basis = [], {}
    for sym, diff, oq, avg in rows:
        evs.append({'date': today, 'settle': today, 'code': 'PENDING', 'symbol': sym, 'qty': diff, 'price': None,
                    'amount': 0.0, 'kind': 'transfer_sec', 'sub': 'pending', 'name': '', 'pos': 0, 'import_id': 10 ** 9 + 1,
                    'desc': "From the broker's positions; the activity row arrives about a day later"})
        if diff > 0 and oq <= 1e-9 and avg:
            basis[(sym, today)] = avg * diff
    return evs + _pending_options(db, a, rp, today), basis


def _pending_options(db, a, rp, today):
    """Reflect unreported opens at the broker's cost. With confirmed cash, remove closed contracts
    from the FIFO lots without realizing a result until the broker supplies the actual fill."""
    theirs = snaptrade.broker_options(db, a['id'])
    if theirs is None:
        return []
    ours = {}
    for o in rp.open_options():
        if o['expiry'] >= today:
            ours[(o['underlying'], o['expiry'], o['right'], o['strike'])] = o
    loading = a.get('_linked') and snaptrade.still_loading(db, a['id'])
    mine = {(t['option']['underlying'], t['option']['expiry'], t['option']['right'], t['option']['strike']): t
            for t in theirs.values() if t['option']['expiry'] >= today}
    out = []
    for k in sorted(set(ours) | set(mine)):
        o, t = ours.get(k), mine.get(k)
        oq, tq = (o or {}).get('qty') or 0.0, (t or {}).get('qty') or 0.0
        diff = tq - oq
        if abs(diff) < 1e-6:
            continue
        opt = dict(t['option'] if t else {kk: o[kk] for kk in ('underlying', 'expiry', 'right', 'strike', 'key')})
        if o:
            opt['key'] = o['key']                       # keep the replay's name for the contract (a renamed ticker)
        if o and (oq * tq <= 0 or abs(tq) < abs(oq)):
            if not tq and loading:
                continue                       # missing history cannot establish a close
            # Confirmed cash already includes the proceeds. Do not invent a sale
            # price, premium or tax result while waiting for the actual fill.
            if (a.get('_snapbal') or {}).get('cash') is not None:
                out.append({'date': today, 'code': 'PENDING', 'symbol': opt['underlying'], 'qty': min(abs(diff), abs(oq)),
                            'amount': 0, 'kind': 'option_close', 'option': opt, 'side': 'buy' if diff > 0 else 'sell',
                            'sub': 'pending', 'pos': 1, 'import_id': 10 ** 9 + 1})
                if oq * tq < 0:                # a change of side closes the old leg and opens the new one
                    o, oq, diff = None, 0, tq
            if o:
                continue
        opening = (diff > 0 and oq >= -1e-9) or (diff < 0 and oq <= 1e-9)
        px, avg = (t or {}).get('price'), abs((t or {}).get('avg_cost') or 0)
        per = None
        if opening and avg:
            # the broker's average covers the whole position: what is new is the total less what the rows already have
            per = (avg * 100 * abs(tq) - abs((o or {}).get('cost') or 0)) / (100 * abs(diff))
            if per <= 0:
                per = None
        per = per if per is not None else px
        if per is None:
            if not opening or (a.get('_snapbal') or {}).get('cash') is None:
                continue
            # A reported short put still reserves its strike when the broker omitted its premium.
            per = 0.0
        side = 'buy' if diff > 0 else 'sell'
        code = ('BTO' if side == 'buy' else 'STO') if opening else ('BTC' if side == 'buy' else 'STC')
        out.append({'date': today, 'settle': today, 'ts': today, 'code': code, 'symbol': opt['underlying'], 'qty': abs(diff),
                    'price': per, 'amount': (-1 if side == 'buy' else 1) * per * 100 * abs(diff), 'kind': 'option_trade',
                    'option': opt, 'side': side, 'sub': 'pending', 'name': '', 'pos': 0, 'import_id': 10 ** 9 + 1,
                    'desc': "From the broker's positions; the activity row arrives about a day later"})
    return out


def _transfers(db, ctx, prices, quotes, today):
    """Transfers between your own accounts, logged under Moves (from, to, start date). Shares and cash that left the
    first account count as in transit until they show up in the second, so net worth does not dip while the transfer
    is under way, and shares that arrive keep the buy dates and cost they had. Anything still missing 20 days after it
    left is treated as gone. Returns (summaries, a history series for the in-transit amount)."""
    try:
        moves = db.q("SELECT * FROM moves WHERE kind='transfer' ORDER BY d, id")
    except Exception:
        return [], None
    by_id = {c['a']['id']: c for c in ctx}
    out, series = [], defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])  # date -> [value, flow, shares held, day-before shares]
    tr_hold, tr_cash, tr_flows = defaultdict(lambda: defaultdict(float)), defaultdict(float), []   # for Glory Days Worth

    def px_now(sym):
        return live_price(quotes.get(sym) or {})['live'] or prices.px(sym, today)

    # Each source has a window ending at its next distinct move date. Several destinations
    # on the same date share that window, so allocate the outgoing rows just once.
    windows, groups, used = defaultdict(list), defaultdict(list), set()
    for m in moves:
        t = json.loads(m['data'] or '{}')
        src, dest = t.get('from'), t.get('to')
        if src not in by_id or dest not in by_id or m['d'] > today:
            continue
        m['src'], m['dest'] = src, dest
        if not groups[src, m['d']]:
            windows[src].append(m['d'])
        groups[src, m['d']].append(m)

    def receipts(dest, early):
        for index, tr in enumerate(by_id[dest]['rp'].trades):
            if (tr['side'] == 'in' and tr['sub'] in ('acat_in', 'transfer', 'pending', 'snapshot')
                    and tr['date'] >= early and (dest, index) not in used):
                yield index, tr

    def deposits(dest, start):
        for index, f in enumerate(by_id[dest]['rp'].flows):
            key = (dest, 'cash', index)
            if (key not in used and f['date'] >= start and not f.get('symbol') and f['amount'] > 0.5
                    and f['sub'] != 'crypto_funding'):
                yield key, f

    def take_lots(pool, need):
        lots = []
        while need > 1e-9 and pool:
            lot = pool[0]
            q = min(need, lot['qty'])
            part = None if lot['cost'] is None else lot['cost'] * q / lot['qty']
            lots.append(dict(lot, qty=q, cost=part))
            lot['qty'] -= q
            if part is not None:
                lot['cost'] -= part
            need -= q
            if lot['qty'] <= 1e-9:
                pool.pop(0)
        return lots, need

    def assign(group, rp, start, early, end):
        shares = [dict(x, lots=[dict(l) for l in x['lots']]) for x in rp.moved_out
                  if start <= x['date'] < end and x['sub'] in ('acat_out', 'transfer', 'pending', 'snapshot')]
        cash = sorted((f['date'], -f['amount']) for f in rp.flows
                      if start <= f['date'] < end and not f.get('symbol') and f['amount'] < -0.5
                      and f['sub'] in ('bank', 'transfer', 'acat_cash', 'reconcile', 'snapshot'))
        for item in group:
            item['deps'], item['cash'] = [], []
        if len(group) > 1:
            # Prefer a whole matching departure even if the moves were entered in reverse order.
            # If one outbound row covers several receipts, split its FIFO lots at each receipt.
            seen = set()
            for item in group:
                dest = item['dest']
                for index, tr in receipts(dest, early):
                    if (dest, index) in seen:
                        continue
                    seen.add((dest, index))
                    need = tr['qty']
                    matches = [x for x in shares if x['symbol'] == tr['symbol'] and x['qty'] > 1e-9]
                    matches.sort(key=lambda x: abs(x['qty'] - need) > 1e-9)
                    for x in matches:
                        take = min(x['qty'], need)
                        lots, _ = take_lots(x['lots'], take)
                        item['deps'].append(dict(x, qty=take, lots=lots))
                        x['qty'] -= take
                        need -= take
                        if need <= 1e-9:
                            break
                for key, f in deposits(dest, start):
                    if key in seen:
                        continue
                    for i, (d, amt) in enumerate(cash):
                        if f['date'] >= d and abs(f['amount'] - amt) <= max(1.0, .01 * amt):
                            item['cash'].append(cash.pop(i))
                            seen.add(key)
                            break
            # Some brokers combine two cash transfers into one debit. Only split it if the
            # unmatched transfer credits account for every cent, with each receipt used once.
            if len(cash) == 1:
                d, total = cash[0]
                credits = {}
                for item in group:
                    for key, f in deposits(item['dest'], d):
                        if key not in seen and f['sub'] in ('acat_cash', 'transfer'):
                            credits.setdefault(key, (item, f['amount']))
                if len(credits) > 1 and abs(sum(v for _, v in credits.values()) - total) < .005:
                    cash.clear()
                    for item, amount in credits.values():
                        item['cash'].append((d, amount))
        # No receipt yet. Keep an unmatched departure in transit just once.
        for x in shares:
            if x['qty'] > 1e-9:
                owner = next((item for item in group if not item['deps']), group[0])
                owner['deps'].append(x)
        for f in cash:
            owner = next((item for item in group if not item['cash']), group[0])
            owner['cash'].append(f)

    for m in moves:
        if 'src' not in m:
            continue
        t = json.loads(m['data'] or '{}')
        src, dest, start = m['src'], m['dest'], m['d']
        A, B = by_id[src], by_id[dest]
        early = (date.fromisoformat(start) - timedelta(days=3)).isoformat()
        if 'deps' not in m:
            i = bisect_right(windows[src], start)
            end = windows[src][i] if i < len(windows[src]) else '9999'
            assign(groups[src, start], A['rp'], start, early, end)
        deps, cash_out = m['deps'], m['cash']
        # shares that arrived in the second account, matched to what left (the leftover fraction may come as cash)
        pool = defaultdict(list)
        left_q = defaultdict(float)
        for x in deps:
            pool[x['symbol']].extend(dict(l) for l in x['lots'])
            left_q[x['symbol']] += x['qty']
        arrivals = []
        for index, tr in receipts(dest, early):
            sym = tr['symbol']
            if left_q.get(sym, 0) <= 1e-9:
                continue
            take = min(tr['qty'], left_q[sym])
            left_q[sym] -= take
            arrivals.append((tr['date'], sym, take, tr['sub']))
            lots, need = take_lots(pool[sym], take)
            # A later sale may determine the tax treatment of a dividend in an earlier account.
            for lot in lots:
                lot['route'] = [*lot.get('route', ()), (src, tr['date'])]
            extra = tr['qty'] - take + need
            if extra > 1e-9:
                lots.append({'date': tr['date'], 'qty': extra, 'cost': None})
            # Multiple receipts can share a day. The replay's trade order is stable
            # even for derived transfers without a raw row ID.
            B['basis'][(sym, tr['date'], index)] = lots
            used.add((t['to'], index))
        if arrivals:
            # The next move may send these same lots on, even back to their original account.
            B['rp'] = _replay_reconciled(db, B['a'], B['evs'], B['opening'], B['basis'], prices, quotes, today)
        cash_in, waiting = [], list(cash_out)
        for receipt, f in deposits(dest, start):
            for i, (d, amt) in enumerate(waiting):
                if abs(f['amount'] - amt) <= max(1.0, 0.01 * amt) and f['date'] >= d:
                    cash_in.append((f['date'], f['amount']))
                    used.add(receipt)
                    waiting.pop(i)
                    break
        # in transit, day by day: (left so far - arrived so far) at that day's price, plus cash on the way; a move on
        # a weekend counts on the next trading day
        days = prices.dates('VOO', start, today)
        if not days or days[-1] != today:
            days.append(today)
        slot = lambda d: days[min(bisect_left(days, d), len(days) - 1)]
        moves_on = defaultdict(list)                              # day -> [(symbol or '', qty or amount, sign)]
        for x in deps:
            moves_on[slot(x['date'])].append((x['symbol'], x['qty'], 1, x['date'], x['sub']))
        for ad, sym, q, sub in arrivals:
            moves_on[slot(ad)].append((sym, q, -1, ad, sub))
        for cd, amt in cash_out:
            moves_on[slot(cd)].append(('', amt, 1, cd, ''))
        for cd, amt in cash_in:
            moves_on[slot(cd)].append(('', amt, -1, cd, ''))
        give_up = (date.fromisoformat(min((x['date'] for x in deps), default=start)) + timedelta(days=20)).isoformat()
        waiting_q, cash_waiting, value_now, last_arrival = defaultdict(float), 0.0, 0.0, None
        prev_waiting = {}
        for d in days:
            flow, sent = 0.0, 0.0
            for sym, q, sign, when, sub in moves_on.get(d, ()):
                if sym:
                    waiting_q[sym] += sign * q
                    flow += sign * q * (prices.px(sym, when) or 0)
                    if sub != 'pending':        # mirrors the accounts: a pending leg stands in for a trade
                        sent += sign * q * (prices.px(sym, d) or 0)
                    tr_flows.append((d, sym, sign * q, sign * q * (prices.px(sym, when) or 0), sub))
                else:
                    cash_waiting += sign * q
                    flow += sign * q
                    tr_flows.append((d, None, None, sign * q, 'transfer'))
                if sign < 0:
                    last_arrival = when
            live = d == today
            val = sum(max(q, 0) * ((px_now(sym) if live else prices.px(sym, d)) or 0) for sym, q in waiting_q.items())
            val += max(cash_waiting, 0)
            if d >= give_up and val > 0.005:
                flow -= val                                       # still missing after 20 days: treated as gone
                tr_flows.append((d, None, None, -val, 'gone'))
                val, cash_waiting = 0.0, 0.0
                waiting_q.clear()
            series[d][0] += val
            series[d][1] += flow
            pxd = lambda sym: (px_now(sym) if live else prices.px(sym, d)) or 0
            series[d][2] += sum(max(q, 0) * pxd(sym) for sym, q in waiting_q.items())
            series[d][3] += sum(max(q, 0) * pxd(sym) for sym, q in prev_waiting.items()) + sent
            prev_waiting = dict(waiting_q)
            for sym, q in waiting_q.items():
                if q > 1e-9:
                    tr_hold[d][sym] += q
            tr_cash[d] += max(cash_waiting, 0)
            if live:
                value_now = val
        names = {c['a']['id']: c['a']['name'] for c in ctx}
        left_value = sum(x['qty'] * (px_now(x['symbol']) or 0) for x in deps) + sum(a2 for _, a2 in cash_out)
        status = 'waiting' if not deps and not cash_out else 'in transit' if value_now > 0.5 else \
            'gone' if today >= give_up and not arrivals and not cash_in else 'arrived'
        cash_wait = max(cash_waiting, 0)
        # Unsold replacement shares still count for wash sales while on the way.
        pending_lots = [dict(lot, symbol=sym) for sym, lots in pool.items()
                        if waiting_q.get(sym, 0) > 1e-9 and today < give_up for lot in lots]
        out.append({'move_id': m['id'], 'pending_lots': pending_lots, 'from': t['from'], 'to': t['to'], 'from_name': names.get(t['from']),
                    'to_name': names.get(t['to']), 'start': start, 'expected': t.get('expected'), 'value': value_now, 'status': status,
                    'left_value': left_value, 'symbols_left': len({x['symbol'] for x in deps}),
                    'symbols_waiting': sum(1 for q in waiting_q.values() if q > 1e-9),
                    'cash_waiting': cash_wait, 'arrived_on': last_arrival if status == 'arrived' else None})
    if not series:
        return out, None
    ds = sorted(series)
    return out, {'dates': ds, 'value': [series[d][0] for d in ds], 'flow': [series[d][1] for d in ds],
                 'loan': [0.0] * len(ds), 'held': [series[d][2] for d in ds], 'held_prev': [series[d][3] for d in ds],
                 'account': 'In transit', '_glory': [(dict(tr_hold[d]), tr_cash[d], 0.0) for d in ds], '_gflows': tr_flows}


def _account_now(a, rp, evs, prices, quotes, profiles, maint_over, today, opening, margin_rates=None):
    rp_hold = rp.holdings()
    positions = {}
    day_change, lmv, ext_change, ext_at, ext_kind, est_change, est_at = 0.0, 0.0, 0.0, 0, None, 0.0, 0
    # A sale keeps the day's gain up to its fill, including when the last share
    # went. A purchase earns only the move from its fill to the regular price.
    today_trades = defaultdict(list)
    for tr in rp.trades:
        if tr['date'] == today and tr['side'] in ('buy', 'sell'):
            today_trades[tr['symbol']].append(tr)

    def trade_move(sym, qty, reg, prev, new_day):
        trades = today_trades.get(sym, ())
        if not trades or any(t.get('missing_fx') for t in trades):
            return 0.0
        q = quotes.get(sym) or {}
        at = q.get('regularMarketTime')
        quoted = market.eastern(at).date().isoformat() if at else q.get('price_date')
        if quoted and quoted < today:
            # Yesterday's quote calls the day before yesterday its previous close.
            prev = reg
        if not prev or (quoted and quoted < today):
            bars = prices.bars.get(sym)
            i = bisect_left(bars[0], today) - 1 if bars else -1
            if i >= 0 and (not prev or not quoted or bars[0][i] >= quoted):
                prev = bars[1][i] * prices._factor(sym, today)
        bought = sum(t['qty'] for t in trades if t['side'] == 'buy')
        sold = sum(t['qty'] for t in trades if t['side'] == 'sell')
        start = max(qty - bought + sold, 0)
        if new_day and not quoted:
            prev = reg
        if (start and not prev) or (qty and not reg):
            return 0.0
        return qty * (reg or 0) - start * (prev or 0) + sum(t['amount'] for t in trades)

    for sym in today_trades.keys() - rp_hold.keys():
        lp = live_price(quotes.get(sym) or {})
        day_change += trade_move(sym, 0, lp['regular'], lp['prev'], lp['new_day'])
    for sym, h in rp_hold.items():
        q = quotes.get(sym) or {}
        lp = live_price(q)
        regular = lp['regular'] or prices.px(sym, today)
        price = lp['live'] or regular
        real = lp['real'] or regular                   # the newest real trade; price is an estimate when lp['est']
        prev = lp['prev']
        pending_in = sum(t['qty'] for t in rp.trades if t['symbol'] == sym and t['date'] == today
                         and t['side'] == 'in' and t['sub'] == 'pending')
        held = max(h['qty'] - pending_in, 0)
        if sym in today_trades:
            dc = trade_move(sym, held, regular, prev, lp['new_day'])
        else:
            dc = (regular - prev) * held if regular is not None and prev and not lp['new_day'] else 0.0
        ext = (real - regular) * h['qty'] if (lp['kind'] and regular) else 0.0
        em = (price - real) * h['qty'] if lp['est'] else 0.0
        val = (price or 0) * h['qty']
        prof = profiles.get(sym) or {}
        name = h['name'] or q.get('longName') or q.get('shortName') or prof.get('name') or ''
        cls = classify(sym, q, prof, name)
        ets = q.get('earningsTimestamp')
        positions[sym] = {'symbol': sym, 'qty': h['qty'], 'price': price, 'regular_price': regular, 'prev_close': prev,
                          'earnings': market.eastern(ets).date().isoformat() if ets else None,
                          'change_pct': q.get('regularMarketChangePercent') if not lp['new_day'] else 0.0,
                          'ext_change': ext, 'ext_pct': ((real / regular - 1) * 100) if (lp['kind'] and regular) else None,
                          'last_trade': real, 'est_move': em,
                          'est': {'pct': lp['est']['pct'], 'last': real, 'last_at': lp['at'], 'at': lp['est']['at'],
                                  'factors': lp['est']['factors'], 'close': lp['est'].get('close'),
                                  'px': lp['est'].get('px'), **{k: lp['est'].get(k) for k in ('div', 'ex', 'ex_bare')}} if lp['est'] else None,
                          'value': val, 'day_change': dc,
                          'cost': h['cost'], 'cost_known': h['cost_known'], 'avg_cost': h['avg_cost'],
                          'first': h['first'], 'name': name, 'class': cls,
                          'sector': prof.get('sector_name') or (cls if cls in ('Crypto',) else None),
                          'lots': h['lots'], 'stale': not q or bool(q.get('stale')),
                          'quote_at': lp['at'] or q.get('fetched_at'), 'price_date': q.get('price_date')}
        statement = prices.statement(sym, today)
        if statement and not lp['live']:
            positions[sym].update(price_source='statement', price_date=statement[0], stale=True, quote_at=None,
                                  last_trade=None, change_pct=None, day_change=0.0)
            dc = 0.0
        day_change += dc
        ext_change += ext
        est_change += em
        if lp['est']:
            est_at = max(est_at, lp['est']['at'])
        lmv += val
        if lp['kind'] and lp['at'] and lp['at'] > ext_at:
            ext_at, ext_kind = lp['at'], lp['kind']
    # A fill at the strike also removes the option's signed value at yesterday's close.
    for r in rp.opt_realized:
        if not r.get('to_basis') or r['date'] != today or r['opened'] >= today:
            continue
        q = quotes.get(_occ(r)) or {}
        mark, at = q.get('regularMarketPrice'), q.get('regularMarketTime')
        prev = q.get('regularMarketPreviousClose')
        if at and market.eastern(at).date().isoformat() < today:
            prev = mark
        elif prev is None and mark is not None and q.get('regularMarketChange') is not None:
            prev = mark - q['regularMarketChange']
        day_change += r['pnl'] if prev is None else prev * r['qty'] * (100 if r['short'] else -100)
    # open options: expire the ones past their date that the files have not closed yet
    opts, opt_value, opt_day = [], 0.0, 0.0
    for o in rp.open_options():
        occ = _occ(o)
        q = quotes.get(occ) or {}
        mark = q.get('regularMarketPrice')
        expired = o['expiry'] < today
        und_px = (quotes.get(o['underlying']) or {}).get('regularMarketPrice') or prices.px(o['underlying'], today)
        status = 'open'
        if expired:
            at_exp = prices.px(o['underlying'], o['expiry'])
            itm = at_exp is not None and ((o['right'] == 'C' and at_exp > o['strike']) or (o['right'] == 'P' and at_exp < o['strike']))
            status = 'probably assigned' if itm else 'expired'
            mark = 0.0
        value = (mark if mark is not None else (o['cost'] / (o['qty'] * 100) if o['qty'] else 0)) * o['qty'] * 100
        stale = mark is None or bool(q.get('stale'))
        if not stale and not expired and q.get('regularMarketChange') is not None:
            opt_day += q['regularMarketChange'] * o['qty'] * 100
        opt_value += value
        opts.append({**o, 'occ': occ, 'mark': mark, 'value': value, 'status': status, 'underlying_price': und_px,
                     'pnl': None if o.get('missing_fx') else value - o['cost'], 'quoted': mark is not None and not expired,
                     'quote_at': option_quote_at(q), 'stale': stale})
    cash = rp.cash
    equity = lmv + opt_value + cash
    acct = {
        'id': a['id'], 'name': a['name'], 'broker': a['broker'], 'kind': a['kind'], 'is_margin': bool(a['margin']),
        'cash': cash, 'cash_confirmed': bool(db_balances(a)), 'balances': db_balances(a), 'broker_balance': a.get('_snapbal'),
        'long_value': lmv, 'options_value': opt_value, 'equity': equity, 'day_change': day_change + opt_day,
        'ext_change': ext_change, 'ext_at': ext_at or None, 'ext_kind': ext_kind, 'est_change': est_change, 'est_at': est_at or None,
        'positions': positions, 'options': opts, 'gaps': _priced_gaps(rp.gap_list(), prices, today), 'replay': rp,
        'linked': bool(a.get('_broker_value') is not None or a.get('_linked')),
        'share_splits': dict(rp._ratios),
        'income_rows': rp.income, 'expense_rows': rp.expenses, 'flow_rows': rp.flows, 'realized': rp.realized,
        'opt_realized': rp.opt_realized, 'opt_cash': rp.opt_cash, 'trades': rp.trades,
        'first_date': min([e['date'] for e in evs] + [o['date'] for o in opening if o.get('date')], default=None), 'last_date': max((e['date'] for e in evs), default=None),
        'rows': len(evs), 'has_opening': bool(opening),
    }
    if not evs and not opening and a.get('_broker_value'):
        # linked, but the broker shares only a total (Fidelity Crypto)
        acct['equity'] = acct['cash'] = a['_broker_value']
        acct['value_note'] = 'Total from SnapTrade; the broker does not share the holdings.'
    acct['margin'] = _margin(acct, maint_over, a.get('maint_scale'), a.get('maint_note')) if a['margin'] else None
    if acct['margin']:
        mg = acct['margin']
        rates = margin_rates or {}
        tiers = rates.get(f"account:{a['id']}", rates.get(a['broker']))
        if tiers == 'cleared':
            tiers = None
        mg['free'] = (tiers or {}).get('free', 0)
        mg['rate_implied'] = _margin_rate(rp, mg['free'])
        if tiers:
            # the broker's own schedule: one rate on the whole loan, set by the loan's size; the first part is free
            debt = mg['debt']
            rate = next((r for above, r in sorted(tiers['tiers'], reverse=True) if debt > above), tiers['tiers'][-1][1])
            mg['rate'], mg['rate_source'] = rate, tiers.get('note', 'broker schedule')
            mg['interest_year'] = -rate * max(debt - mg['free'], 0)
            nxt = [(above, r) for above, r in tiers['tiers'] if above and debt > above]
            mg['rate_change_at'] = max(a2 for a2, _ in nxt) if nxt else None
            if mg['rate_change_at']:
                below = [r for above, r in sorted(tiers['tiers'], reverse=True) if above < mg['rate_change_at']]
                mg['rate_below'] = below[0] if below else None
        else:
            r = mg['rate_implied']
            mg['rate'], mg['rate_source'] = r, 'implied by the last interest charge'
            mg['interest_year'] = -(r * mg['debt']) if r else None
    return acct


def live_price(q, est=True):
    """The newest price: after-hours or pre-market when it is newer than the regular session's, then an estimate made
    from that same trade while stock prices are paused (fin/estimate.py; est=False leaves it out). 'real' is the
    newest real trade, 'est' the estimate when there is one."""
    reg, rt = q.get('regularMarketPrice'), q.get('regularMarketTime') or 0
    live, kind, at = reg, None, rt
    if q.get('postMarketPrice') and (q.get('postMarketTime') or 0) > at:
        live, kind, at = q['postMarketPrice'], 'post', q.get('postMarketTime')
    if q.get('preMarketPrice') and (q.get('preMarketTime') or 0) > at:
        live, kind, at = q['preMarketPrice'], 'pre', q.get('preMarketTime')
    # a pre-market trade on a later day than the last session starts a new "today"
    new_day = bool(kind == 'pre' and rt and market.eastern(at).date() > market.eastern(rt).date())
    out = {'live': live, 'regular': reg, 'prev': q.get('regularMarketPreviousClose'), 'kind': kind, 'at': at, 'new_day': new_day,
           'real': live, 'est': None}
    e = q.get('est') if est else None
    if e and e.get('price') and e.get('base_at') == at:      # made from this trade: a newer trade makes it void
        out.update(live=e['price'], est=e)
    return out


def _in_dollars(evs, prices):
    """Events a broker reported in another currency (fin/fx.py), in US dollars at that day's rate. An event from before
    Basis has a rate keeps its share count, with unknown price, cash amount and cost."""
    for e in evs:
        cur = e.get('currency')
        if not cur:
            continue
        r = prices.px(fx.pair(cur), e['date'])
        if not r or r < 0:
            if e.get('amount') or e.get('price'):
                e['missing_fx'] = fx.pair(cur)
                e['amount'] = e['price'] = None
            continue
        r *= fx.unit(cur)[1]
        for k in ('amount', 'price'):
            if e.get(k):
                e[k] *= r


def _priced_gaps(g, prices, today):
    """Shares the history cannot explain, with today's value; under $5 is rounding dust (crypto, fractions)."""
    for x in g['shares']:
        x['value'] = (prices.px(x['symbol'], today) or 0) * x['qty']
    g['shares'] = [x for x in g['shares'] if x['value'] >= 5]
    return g


def db_balances(a):
    return a.get('_balances') or []


def option_quote_at(q):
    """When an option's quote is from. A bid and ask are as fresh as the download. The last trade of a quiet contract
    can be hours old, so its time counts only when there is nothing newer."""
    if (q.get('ask') or 0) >= (q.get('bid') or 0) > 0 and q.get('fetched_at'):
        return q['fetched_at']
    return q.get('regularMarketTime') or q.get('fetched_at')


def _occ(o):
    y, m, d = o['expiry'].split('-')
    return f"{o['underlying']}{y[2:]}{m}{d}{o['right']}{int(round(o['strike'] * 1000)):08d}"


def _maint_pct(p, over, scale=None):
    if p['symbol'] in over:
        return float(over[p['symbol']]) / 100.0, 'your rate'
    if (p['price'] or 0) < 3:
        return 1.0, 'under $3'
    lev = leverage(p['name']) if p['class'] == 'Leveraged ETF' else 1
    base, why = (min(1.0, 0.25 * lev), f'{lev}x fund') if lev > 1 else (0.25, 'base 25%')
    if scale:
        return min(1.0, base * scale), why + f' x{scale:.2f}'
    return base, why


def _falls(rows, options, excess, equity):
    """A margin account with every stock falling by the same share: the fall that uses up its buffer (0 when it is gone
    already, None when no fall does) and the account 10% to 40% down. Options you bought are taken to lose all their
    value, and puts you sold lose what the fall adds to their worth at expiry. Neither moves the buffer: an option you
    bought needs exactly its own value, and the strike set aside for a put already covers all that put can lose."""
    stocks = [r for r in rows if r['pct'] is not None and r['why'] != 'long option' and (r['value'] or 0) > 0]
    live = [o for o in options if o['status'] == 'open']
    bought = sum(max(o.get('value') or 0.0, 0.0) for o in live if o['qty'] > 0)
    sold = [(-o['qty'] * (o.get('multiplier') or 100), o['strike'], o.get('underlying_price') or o['strike'],
             abs(o.get('value') or 0)) for o in live if o['qty'] < 0 and o['right'] == 'P']

    held = sum(r['value'] * r['pct'] for r in stocks)
    value = sum(r['value'] for r in stocks)

    def scenario(d):
        # The put's current mark is already in equity. Its value cannot exceed the strike.
        loss = sum(min(max(0, n * k - mark), n * (max(k - s * (1 - d), 0) - max(k - s, 0)))
                   for n, k, s, mark in sold)
        left, spare = equity - value * d - loss - bought, excess - (value - held) * d
        return {'drop': d, 'equity': left, 'requirement': left - spare, 'excess': spare}

    def buffer(d):
        return scenario(d)['excess']

    if excess < -0.005:
        call = 0.0
    elif buffer(1.0) >= -0.005:
        call = None
    elif buffer(0.0) <= 0:
        call = 0.0
    else:
        lo, call = 0.0, 1.0
        for _ in range(50):
            mid = (lo + call) / 2
            lo, call = (mid, call) if buffer(mid) > 0 else (lo, mid)
    return call, [scenario(d) for d in (0.10, 0.20, 0.30, 0.40)]


def _margin(acct, over, scale=None, scale_note=''):
    rows, req, puts = [], 0.0, 0.0
    for p in acct['positions'].values():
        m, why = _maint_pct(p, over, scale)
        rows.append({'symbol': p['symbol'], 'value': p['value'], 'pct': m, 'why': why, 'req': m * p['value']})
        req += m * p['value']
    for o in acct['options']:
        if o['status'] != 'open':
            continue
        if o['qty'] > 0:
            rows.append({'symbol': o['key'], 'value': o['value'], 'pct': 1.0, 'why': 'long option', 'req': o['value']})
            req += o['value']
        elif o['right'] == 'P':
            hold = o['strike'] * 100 * -o['qty']
            puts += hold
            rows.append({'symbol': o['key'], 'value': o['value'], 'pct': None, 'why': 'short put held as cash',
                         'req': hold, 'collateral': hold})
    # Keep the full conservative strike reserve. When cash covers every put,
    # cap its charge against equity at the cash left after marking those puts.
    # Otherwise the mark alone can put a fully secured account into a call.
    if 0 < puts <= acct['cash']:
        net = max(0, acct['cash'] + sum(r['value'] or 0 for r in rows if r['pct'] is None))
        if net < puts:
            for row in rows:
                if row['pct'] is None:
                    row['req'] *= net / puts
            puts = net
    lmv = acct['long_value'] + max(acct['options_value'], 0)
    debt = max(-acct['cash'], 0.0)
    equity = acct['equity']
    excess = equity - req - puts
    avg_m = (req / lmv) if lmv else 0
    drop, stress = _falls(rows, acct['options'], excess, equity)
    for r in rows:
        v, m = r['value'] or 0, r['pct']
        r['solo_drop'] = (excess / (v * (1 - m))) if v > 0 and m is not None and m < 1 else None
    rows.sort(key=lambda r: -(r['req'] or 0))
    return {'account': acct['name'], 'account_id': acct['id'], 'debt': debt, 'equity': equity, 'long_value': lmv, 'requirement': req + puts,
            'excess': excess, 'cushion': excess / lmv if lmv else None, 'drop_to_call': drop, 'avg_maint': avg_m,
            'leverage': lmv / equity if equity > 0 else None, 'rows': rows, 'stress': stress,
            'cash_confirmed': acct['cash_confirmed'], 'scale': scale, 'scale_note': scale_note,
            'note': 'Estimate, at live prices. The broker\'s own rate for the holdings you entered, about 25% for the rest'
                    + (' (calibrated to the buffer your broker showed)' if scale else '') + ', more for leveraged funds and stocks under $3.'}


def _margin_rate(rp, free=0):
    """Yearly margin rate implied by the last interest charge and the average loan in the 30 days before it."""
    charges = [e for e in rp.expenses if e['sub'] == 'margin_interest' and e['amount'] < 0]
    if not charges or not rp.snapshots:
        return None
    last = max(charges, key=lambda e: e['date'])
    end = date.fromisoformat(last['date'])
    debts, si, cash = [], 0, 0.0
    snaps = rp.snapshots
    d = end - timedelta(days=31)
    while si < len(snaps) and snaps[si][0] <= d.isoformat():
        cash = snaps[si][2]
        si += 1
    while d < end:
        while si < len(snaps) and snaps[si][0] <= d.isoformat():
            cash = snaps[si][2]
            si += 1
        debts.append(max(-cash - free, 0.0))           # some brokers charge nothing on the first part of a loan
        d += timedelta(days=1)
    avg = sum(debts) / len(debts) if debts else 0
    rate = (-last['amount'] * 12 / avg) if avg > 1000 else None
    return rate if rate and 0.01 < rate < 0.2 else None


def _history(a, rp, evs, prices, opening, today, acct):
    """Daily value of one account from its first event to today."""
    snaps = rp.snapshots
    if not snaps and not opening:
        if acct.get('value_note') and acct['equity']:
            # the broker shares only a total (Fidelity Crypto): held flat from the day it was linked, arriving as money in
            days = prices.dates('VOO', (a.get('created') or today)[:10], today)
            if not days or days[-1] != today:
                days.append(today)
            v = acct['equity']
            return {'dates': days, 'value': [v] * len(days), 'flow': [v] + [0.0] * (len(days) - 1),
                    'loan': [0.0] * len(days), 'account': a['name'], '_gflows': [(days[0], None, None, v, 'total')]}
        return {'dates': [], 'value': [], 'flow': [], 'loan': []}
    start = snaps[0][0] if snaps else today
    if opening:
        start = min(start, min((o['date'] or start) for o in opening))
    days = prices.dates('VOO', start, today)
    if not days or days[-1] != today:
        days.append(today)
    days = [d for d in days if d >= start]
    vals, flows, loans, held, held_prev = [], [], [], [], []
    glory = []                       # (holdings, cash, other) per day, priced once the high is known (_glory)
    # shares and coins sent in or out (not today's pending ones, which stand in for trades until the rows arrive): they
    # count as if they were there the day before, so they don't move the asset units
    moved = sorted((f['date'], f['symbol'], f['qty']) for f in rp.flows if f.get('symbol') and f.get('qty') and f['sub'] != 'pending')
    gflows = [(f['date'], f.get('symbol'), f.get('qty'), f['amount'], f['sub']) for f in rp.flows]
    mi = 0
    prev_hold, prev_d = None, None
    si, cur = 0, None
    open_hold = defaultdict(float)
    for o in opening:
        open_hold[o['symbol']] += o['qty']
    # The first future snapshot can already include a deposit.
    cur = (start, dict(open_hold), 0.0, 0.0, 0.0, ())
    for d in days:
        f = 0.0
        while si < len(snaps) and snaps[si][0] <= d:
            cur = snaps[si]
            f += snaps[si][4]
            si += 1
        hold, cash, oc, longs = cur[1], cur[2], cur[3], cur[5]
        hv = sum(q * (prices.px(s, d) or 0) for s, q in hold.items())
        # long contracts go to Glory Days on their own (at their worth back at the high-day price), so they come out of
        # the rest: at cost on past days, at today's value today
        if d == today:
            v = acct['equity']
            loans.append(max(-acct['cash'], 0.0))
            lo = tuple((o['key'], o['underlying'], o['right'], o['strike'], o['expiry'], o['qty'], o['value'] or 0.0)
                       for o in acct.get('options') or () if o['qty'] > 0 and o['status'] == 'open')
            glory.append((hold, acct['cash'], v - hv - acct['cash'] - sum(x[6] for x in lo), lo))
        else:
            v = hv + cash + oc
            loans.append(max(-cash, 0.0))
            glory.append((hold, cash, oc - sum(x[6] for x in longs), longs))
        # holdings at that day's prices, and the day before's holdings at that day's prices (in that day's share terms
        # after any split): the gap between the two is what was bought or sold, which drives the asset units
        held.append(hv)
        sent = 0.0
        while mi < len(moved) and moved[mi][0] <= d:
            sent += moved[mi][2] * (prices.px(moved[mi][1], d) or 0)
            mi += 1
        held_prev.append(sum(q * prices._factor(s, prev_d) / (prices._factor(s, d) or 1) * (prices.px(s, d) or 0)
                             for s, q in prev_hold.items()) + sent if prev_hold else 0.0)
        prev_hold, prev_d = hold, d
        if not vals and open_hold:
            # holdings already there on the first day arrive from outside the tracked accounts: a flow, not a gain
            f += sum(q * (prices.px(s, d) or 0) for s, q in open_hold.items())
            gflows += [(d, s, q, q * (prices.px(s, d) or 0), 'opening') for s, q in open_hold.items()]
        vals.append(v)
        flows.append(f)
    return {'dates': days, 'value': vals, 'flow': flows, 'loan': loans, 'held': held, 'held_prev': held_prev,
            'account': a['name'], '_glory': glory, '_gflows': gflows}


def _held_by_day(dates, hists, prices, keep):
    """Shares and coins of the symbols selected by `keep`, held across all accounts each day, in today's share terms (after
    every split since): {symbol: [[date, qty], ...]}, a row each time the count changes. For the Bitcoin page's stack."""
    per = defaultdict(lambda: defaultdict(float))
    for h in hists:
        gd = h.get('_glory')
        if not gd:
            continue
        for d, (hold, *_) in zip(h['dates'], gd):
            for sym, q in hold.items():
                if q and keep(sym):
                    per[sym][d] += q * prices._factor(sym, d)
    out = {}
    for sym, by in per.items():
        rows, last = [], 0.0
        for d in dates:
            q = round(by.get(d, 0.0), 8)
            if q != last:
                rows.append([d, q])
                last = q
        if rows:
            out[sym] = rows
    return out


def _opts_by_day(dates, hists, prices, keep):
    """Contracts you bought on the stocks selected by `keep`, held across all accounts each day, for the Bitcoin stack's sats
    through options: {key: {'underlying', 'right', 'strike', 'expiry', 'held': [[date, contracts], ...] (a row each time
    the count changes), 'px': [[date, the stock's close], ...] (each day one was held)}}."""
    per, info = defaultdict(lambda: defaultdict(float)), {}
    for h in hists:
        gd = h.get('_glory')
        if not gd:
            continue
        for d, (hold, cash, other, *more) in zip(h['dates'], gd):
            for key, und, right, strike, exp, q, carry in (more[0] if more else ()):
                if q > 0 and d <= exp and keep(und):
                    per[key][d] += q
                    info[key] = {'underlying': und, 'right': right, 'strike': strike, 'expiry': exp}
    out = {}
    for key, by in per.items():
        rows, last, px = [], 0.0, []
        for d in dates:
            q = round(by.get(d, 0.0), 8)
            if q != last:
                rows.append([d, q])
                last = q
            if q > 0:
                px.append([d, prices.px(info[key]['underlying'], d)])
        if rows:
            out[key] = {**info[key], 'held': rows, 'px': px}
    return out


def _coin_deals(rps, names, keep, prices, dates, ids=None):
    """What changed the count of the symbols selected by `keep`, account by account, for the Bitcoin stack's hover box:
    {symbol: {day: [deal, ...]}} on the history's days (a weekend change counts on the next one), quantities in today's
    share terms. A deal's kind: 'buy' / 'sell' (the day's total in that account), 'in' / 'out' (a transfer; 'note' is a
    wallet's label for it), 'move' (out of one of your accounts and into another within three days: 'from', 'to', 'qty'
    sent and 'got', what arrived), 'broker' (today's count from the broker's positions, the trade record not in yet)
    and 'fix' (a count correction)."""
    legs = []
    for aid, name, rp in zip(ids if ids is not None else names, names, rps):
        for t in rp.trades if rp else ():
            sym = t['symbol']
            if not sym or not keep(sym) or not t['qty']:
                continue
            q = t['qty'] * prices._factor(sym, t['date']) * (1 if t['side'] in ('buy', 'in') else -1)
            sub = t.get('sub')
            kind = ('buy' if q > 0 else 'sell') if t['side'] in ('buy', 'sell') else 'broker' if sub == 'pending' else \
                'fix' if sub in ('adjust', 'snapshot', 'reconcile', 'reorg') else 'in' if q > 0 else 'out'
            legs.append({'date': t['date'], 'sym': sym, 'account': name, 'account_id': aid, 'qty': q, 'kind': kind, 'note': t.get('note') or ''})
    # a transfer out of one account and into another, 0 to 3 days later, with 70% to 101% of it arriving (network and
    # withdrawal fees; a broker can round a deposit up), is one move between your own accounts: nearest pairs first
    pairs = []
    for i, a in enumerate(legs):
        if a['kind'] != 'in':
            continue
        for j, b in enumerate(legs):
            if b['kind'] != 'out' or b['sym'] != a['sym'] or b['account_id'] == a['account_id']:
                continue
            gap = (date.fromisoformat(a['date']) - date.fromisoformat(b['date'])).days
            if 0 <= gap <= 3 and 0.7 <= a['qty'] / -b['qty'] <= 1.01:
                pairs.append((gap, abs(a['qty'] + b['qty']) / -b['qty'], i, j))
    slot = lambda d: dates[min(bisect_left(dates, d), len(dates) - 1)] if dates else d
    out, paired, merged = defaultdict(lambda: defaultdict(list)), set(), set()
    for _, _, i, j in sorted(pairs):
        if i in paired or j in paired:
            continue
        paired |= {i, j}
        a, b = legs[i], legs[j]
        if slot(a['date']) == slot(b['date']):            # one row on that day (several between the same two: added up)
            merged |= {i, j}
            day = out[a['sym']][slot(a['date'])]
            same = next((x for x in day if x['kind'] == 'move' and (x['from_id'], x['to_id']) == (b['account_id'], a['account_id'])), None)
            if same:
                same['qty'] -= b['qty']
                same['got'] += a['qty']
            else:
                day.append({'kind': 'move', 'from': b['account'], 'to': a['account'], 'qty': -b['qty'], 'got': a['qty'],
                            'from_id': b['account_id'], 'to_id': a['account_id'],
                            'account_ids': [b['account_id'], a['account_id']], 'note': a['note'] or b['note']})
        else:                                             # left one day, arrived on another: each side names the other
            b['to'], a['from'] = a['account'], b['account']
            b['to_id'], a['from_id'] = a['account_id'], b['account_id']
    # the rest, added up per account, kind and label on each day
    sums = {}
    for k, l in enumerate(legs):
        if k in merged:
            continue
        key = (l['sym'], slot(l['date']), l['account_id'], l['kind'], l['note'], l.get('from_id'), l.get('to_id'))
        if key in sums:
            sums[key]['qty'] += l['qty']
        else:
            sums[key] = {k: v for k, v in l.items() if k not in ('sym', 'date')}
    for (sym, d, *_), x in sums.items():
        out[sym][d].append(x)
    return {s: dict(v) for s, v in out.items()}


def _intrinsic(right, strike, s):
    return max(s - strike, 0.0) if right == 'C' else max(strike - s, 0.0)


def _glory(hist, hists, prices):
    """Glory Days Net Worth: each day's holdings at the prices they traded for on the day of the net worth high, plus that
    day's cash, loan and options. Price moves leave it alone; buying adds the gain the new shares would make on the way
    back to the high-day price, selling takes it away. A holding with no price on that day (listed since) counts at the
    day's own price, and accounts that share only a total (and cash in transit) count at their value.

    Long contracts (calls and puts you bought) count at what they would be worth on their last day with their stock
    back at its high-day price: what is in the money then. Buying one adds that less what it cost; one that runs out
    takes its part away. Contracts you sold count at their cost (or today's value), as before.

    Money and shares added or taken out count as if they were there on the day of the high (shares at the high-day
    price), so from the high on the line moves only with buying and selling, dividends, interest and option marks.
    Today's pending moves stand in for trades and count at the live price they were valued at."""
    dates, value = hist['dates'], hist['value']
    if not dates:
        return None
    k = max(range(len(dates)), key=lambda i: value[i])
    hd, n = dates[k], len(dates)
    star = {}

    def pstar(sym):
        if sym not in star:
            star[sym] = prices.on(sym, hd)
        return star[sym]

    def at_star(sym, q, d):
        p = pstar(sym)
        return None if p is None else q * p * prices._factor(sym, d) / (prices._factor(sym, hd) or 1)
    idx = {d: i for i, d in enumerate(dates)}
    held_star, cash_t, other_t, gflow = [0.0] * n, [0.0] * n, [0.0] * n, [0.0] * n
    at_high, opts_high = defaultdict(float), {}
    for h in hists:
        if not h['dates']:
            continue
        gd, hi, last, memo = h.get('_glory'), {d: i for i, d in enumerate(h['dates'])}, None, {}
        for d in dates:
            i = idx[d]
            if d in hi:
                j = hi[d]
                if gd:
                    hold, cash, other, *more = gd[j]
                    longs = more[0] if more else ()
                    if id(hold) not in memo:
                        # holdings only change between snapshots: price the ones with a high-day price once (in this
                        # day's share terms, after any split since), keep the rest to price day by day
                        sv, rest = 0.0, []
                        for sym, q in hold.items():
                            v = at_star(sym, q, d)
                            if v is None:
                                rest.append((sym, q))
                            else:
                                sv += v
                        memo[id(hold)] = (sv, rest)
                    sv, rest = memo[id(hold)]
                    for key, und, right, strike, exp, q, carry in longs:
                        u = at_star(und, 1.0, d)
                        sv += carry if u is None else q * 100 * _intrinsic(right, strike, u)
                    last = (sv, cash, other + sum(q * (prices.px(sym, d) or 0) for sym, q in rest))
                else:
                    last = (0.0, 0.0, h['value'][j])
            if last is not None and d >= h['dates'][0]:
                held_star[i] += last[0]
                cash_t[i] += last[1]
                other_t[i] += last[2]
        if gd and hd in hi:
            for sym, q in gd[hi[hd]][0].items():
                at_high[sym] += q
            for key, und, right, strike, exp, q, carry in (gd[hi[hd]][3] if len(gd[hi[hd]]) > 3 else ()):
                o = opts_high.setdefault(key, {'key': key, 'underlying': und, 'right': right, 'strike': strike, 'expiry': exp, 'qty': 0.0})
                o['qty'] += q
        # money and shares in or out on each day (a weekend move counts on the next trading day)
        for fd, sym, q, amt, sub in h.get('_gflows') or ():
            i = bisect_left(dates, fd)
            if i <= k or i >= n:
                continue
            v = at_star(sym, q, fd) if sym and q and sub != 'pending' else None
            gflow[i] += amt if v is None else v
        h.pop('_glory', None)
        h.pop('_gflows', None)
    raw = [a + b + c for a, b, c in zip(held_star, cash_t, other_t)]
    # from the high on: each day's change less the money and shares that came in or went out
    effect = [None] * n
    for i in range(k + 1, n):
        effect[i] = raw[i] - raw[i - 1] - gflow[i]
    line, run = [None] * n, raw[n - 1]
    for i in range(n - 1, k - 1, -1):
        line[i] = run
        if i > k:
            run -= effect[i]
    return {'date': hd, 'index': k, 'high': value[k], 'raw': raw, 'line': line, 'effect': effect, 'gflow': gflow,
            'held': held_star, 'at_high': dict(at_high), 'opts_high': opts_high, 'star': star}


def _glory_summary(g, positions, prices, hist, today, options=()):
    """The Glory Days numbers and the per-holding table, in today's share terms. options: today's open long contracts
    (one row per contract and account); each gets a row at its worth back at the high-day price, and calls_by lists that
    worth by the day they run out: it counts only if prices get back by then."""
    if not g:
        return None
    hd, k, end = g['date'], g['index'], len(g['raw']) - 1
    rows, syms = [], set(g['at_high']) | {p['symbol'] for p in positions if p['qty']}
    now = {p['symbol']: p for p in positions}
    for sym in syms:
        p = now.get(sym) or {}
        q_now = p.get('qty') or 0.0
        f = prices._factor(sym, hd) or 1
        q_high = g['at_high'].get(sym, 0.0) * f / (prices._factor(sym, today) or 1)
        raw = g['star'].get(sym, prices.on(sym, hd))
        star = raw * (prices._factor(sym, today) or 1) / f if raw else None
        price = p.get('price') or prices.px(sym, today)
        if abs(q_now) < 1e-9 and abs(q_high) < 1e-9:
            continue
        rows.append({'symbol': sym, 'name': p.get('name'), 'qty': q_now, 'qty_high': q_high, 'star': star, 'price': price,
                     'worth': q_now * star if star else None, 'change': (q_now - q_high) * star if star else None,
                     'upside': q_now * (star - price) if star and price else None})
    # long contracts: now (across accounts) and on the high day
    held_opts = {}
    for o in options:
        x = held_opts.setdefault(o['key'], {'key': o['key'], 'underlying': o['underlying'], 'right': o['right'],
                                            'strike': o['strike'], 'expiry': o['expiry'], 'qty': 0.0, 'value': 0.0})
        x['qty'] += o['qty']
        x['value'] += o['value'] or 0.0
    by = {}
    for key in set(held_opts) | set(g.get('opts_high') or {}):
        o = held_opts.get(key) or {**g['opts_high'][key], 'qty': 0.0, 'value': 0.0}
        und, qh = o['underlying'], (g.get('opts_high') or {}).get(key, {}).get('qty', 0.0)
        raw = g['star'].get(und, prices.on(und, hd))
        star = raw * (prices._factor(und, today) or 1) / (prices._factor(und, hd) or 1) if raw else None
        per = 100 * _intrinsic(o['right'], o['strike'], star) if star else None
        p = now.get(und) or {}
        worth = o['qty'] * per if per is not None else None
        rows.append({'symbol': und, 'name': p.get('name'), 'qty': o['qty'], 'qty_high': qh, 'star': star,
                     'price': p.get('price') or prices.px(und, today), 'worth': worth,
                     'change': (o['qty'] - qh) * per if per is not None else None,
                     'upside': worth - o['value'] if worth is not None and o['qty'] else None, 'value': o['value'],
                     'option': {'key': key, 'right': o['right'], 'strike': o['strike'], 'expiry': o['expiry']}})
        if o['qty'] > 0:
            b = by.setdefault(o['expiry'], {'expiry': o['expiry'], 'worth': 0.0, 'value': 0.0, 'symbols': []})
            b['worth'] += worth if worth is not None else o['value']
            b['value'] += o['value']
            if und not in b['symbols']:
                b['symbols'].append(und)
    rows.sort(key=lambda r: -(r['worth'] if r['worth'] is not None else r.get('value') or (r['qty'] * (r['price'] or 0))))
    money_in = sum(g['gflow'][k + 1:end + 1])
    calls_by = sorted(by.values(), key=lambda b: b['expiry'])
    return {'date': hd, 'high': g['high'], 'now': g['raw'][end], 'net_worth': hist['value'][end], 'start': g['line'][k],
            'money_in': money_in, 'time_value': g['raw'][k] - g['high'],
            # against the line's own start, not the real high: that one still had the time value of the options you held
            'trading': g['raw'][end] - g['raw'][k] - money_in,
            'missing': sorted({r['symbol'] for r in rows if r['star'] is None and r['qty']}), 'rows': rows,
            'calls_by': calls_by, 'calls_worth': sum(b['worth'] for b in calls_by)}


def _opening_cash(rp, evs):
    return rp.cash - sum(e['amount'] or 0 for e in evs if e['kind'] not in ('transfer_sec', 'split', 'option_ca', 'split_units', 'ysplit'))


def _combine(hists, prices):
    dates = sorted({d for h in hists for d in h['dates']})
    if not dates:
        return {'dates': [], 'value': [], 'flow': [], 'loan': [], 'assets': [], 'net_invested': [], 'accounts': []}
    idx = {d: i for i, d in enumerate(dates)}
    value, flow, loan = [0.0] * len(dates), [0.0] * len(dates), [0.0] * len(dates)
    held, held_prev = [0.0] * len(dates), [0.0] * len(dates)
    per = []
    for h in hists:
        if not h['dates']:
            continue
        series, fser = [None] * len(dates), [0.0] * len(dates)
        last = last_loan = None
        hi = {d: i for i, d in enumerate(h['dates'])}
        for d in dates:
            i = idx[d]
            if d in hi:
                last = h['value'][hi[d]]
                last_loan = (h.get('loan') or [0.0] * len(h['dates']))[hi[d]]
                flow[i] += h['flow'][hi[d]]
                fser[i] = h['flow'][hi[d]]
                if h.get('held'):
                    held[i] += h['held'][hi[d]]
                    held_prev[i] += h['held_prev'][hi[d]]
            if last is not None and d >= h['dates'][0]:
                value[i] += last
                loan[i] += last_loan or 0.0
                series[i] = last
        per.append({'account': h['account'], 'account_id': h.get('account_id'), 'value': series, 'flow': fser})
    net, run = [], 0.0
    for i, d in enumerate(dates):
        if i == 0:
            run = value[0] - flow[0] + flow[0]      # money present on day one counts as invested
        else:
            run += flow[i]
        net.append(run)
    # assets: everything owned at market value before the margin loan (net worth + loan); a sale that pays down the
    # loan lowers both by the same amount
    # asset units: as if your holdings were a fund you own units of. The unit price follows the holdings' price moves
    # (yesterday's shares at today's prices); buying adds units, selling or sending out removes them
    units, unit_px = [], 1.0
    for i in range(len(dates)):
        if i and held[i - 1] >= 1 and held_prev[i] > 0:
            unit_px *= held_prev[i] / held[i - 1]
        units.append(held[i] / unit_px)
    return {'dates': dates, 'value': value, 'flow': flow, 'loan': loan, 'assets': [v + l for v, l in zip(value, loan)],
            'units': units, 'net_invested': net, 'accounts': per}


def return_floors(values):
    """(start, day): the balance an account needs before its return counts, and before one day's move does. An account
    emptied down to a dollar would otherwise show wild percentages. Both shrink with a small account, down to $1."""
    top = max((v for v in values if v is not None), default=0)
    return max(1.0, min(200.0, 0.1 * top)), max(1.0, min(50.0, 0.025 * top))


def _performance(hist, prices, today, m2=None):
    dates, value, flow = hist['dates'], hist['value'], hist['flow']
    if len(dates) < 3:
        return {'ready': False}
    # time-weighted daily returns; skip days when the account was empty
    index, idx_series, odd, empty = 1.0, [1.0], [], set()
    floor = return_floors(value)[1]
    for i in range(1, len(dates)):
        prev = value[i - 1]
        if prev >= floor:
            r = (value[i] - flow[i]) / prev - 1
            if r < -0.9 or r > 3:
                odd.append(dates[i])                      # a jump in the data, not a market move: held flat and named
                r = 0.0
        else:
            empty.add(dates[i])
            r = 0.0
        index *= 1 + r
        idx_series.append(index)
    first_val_i = next((i for i, v in enumerate(value) if v >= floor), 0)
    t0, n = dates[first_val_i], len(dates)
    years = max((date.fromisoformat(dates[-1]) - date.fromisoformat(t0)).days / 365.25, 1 / 365)

    def dailies(px, leave=()):
        """{day: return} for the days since the start whose move is one session's."""
        moves, daily = gap_returns(px, dates)
        return {dates[i]: moves[i] for i in range(first_val_i + 1, n) if daily[i] and dates[i] not in leave}
    mine = dailies(idx_series, empty | set(odd))

    def stats_of(rets, days, px):
        """The risk figures over these matched days; the drop from a high over the closes both sides have."""
        return _risk_stats([rets[d] for d in days], prices, days, [(d, v) for d, v in zip(dates, px) if v and d >= t0])

    # benchmarks: same deposits and withdrawals, same days
    bench, stats, vb = {}, None, {}
    for b in BENCH:
        there = set((prices.bars.get(b) or ((),))[0])
        px = [prices.adj(b, d) for d in dates]
        known = [p if d in there else None for p, d in zip(px, dates)]
        broke = gap_money(known, flow, first_val_i, n - 1)
        shares, series = 0.0, []
        for i in range(n):
            if broke or px[i] is None:
                series.append(None)
                continue
            shares += (value[i] if i == first_val_i else flow[i] if i > first_val_i else 0) / px[i]
            series.append(shares * px[i])
        tw = px[-1] / px[first_val_i] if known[first_val_i] else None
        rs = dailies(known)
        days = [d for d in dates if d in rs and d in mine]
        both = [v if k else None for v, k in zip(idx_series, known)]
        if b == 'VOO':
            stats, vb = stats_of(mine, days, both), rs
        bench[b] = {'value': series, 'final': series[-1] if series else None, 'twr': tw - 1 if tw else None, 'px': px,
                    'annual': None if not tw else (tw ** (1 / years) - 1) if years >= 1 else tw - 1,
                    'missing': [d for d, k in zip(dates, known) if not k], 'incomplete': broke, 'stats': stats_of(rs, days, known)}
    if m2 is not None and m2.ready:
        # M2 as a benchmark: the same deposits growing with the money supply, and its level for percent charts
        lv = [m2.level(d) for d in dates]
        units, series = 0.0, []
        for i, d in enumerate(dates):
            add = (value[i] if i == first_val_i else 0) + (flow[i] if i > first_val_i else 0)
            units += (add if i >= first_val_i else 0) / lv[i]
            series.append(units * lv[i])
        tw = lv[-1] / lv[first_val_i]
        bench['M2'] = {'value': series, 'final': series[-1], 'twr': tw - 1, 'px': lv,
                       'annual': (tw ** (1 / years) - 1) if years >= 1 else tw - 1, 'stats': None}
    twr = idx_series[-1] - 1
    pairs = [(mine[d], vb[d]) for d in mine if d in vb]
    beta = corr = alpha = None
    if len(pairs) > 20:
        mx, my_ = _mean([p[1] for p in pairs]), _mean([p[0] for p in pairs])
        beta, corr = beta_of(pairs), _corr(pairs)
        if beta is not None:
            alpha = (my_ - beta * mx) * TRADING_DAYS
    final = value[-1]
    invested_flows = [(dates[first_val_i], -value[first_val_i])] + \
                     [(d, -f) for d, f in zip(dates[first_val_i + 1:], flow[first_val_i + 1:]) if f] + [(dates[-1], final)]
    irr = xirr(invested_flows)
    net_in = value[first_val_i] + sum(flow[first_val_i + 1:])
    note = 'Returns are time-weighted from the first day the files show money in the account. ' \
           'Open options are carried at their cost until they close, and at live prices today.'
    if odd:
        dates_to_show = (date.fromisoformat(d) for d in odd[:3])
        said = ', '.join(f'{d:%b} {d.day}, {d.year}' for d in dates_to_show) + (' and more' if len(odd) > 3 else '')
        note += f" {len(odd)} day{'s' if len(odd) > 1 else ''} jumped more than prices do ({said}): held flat, left out of the daily figures, and worth checking in Activity."
    return {
        'ready': True, 'start': t0, 'end': dates[-1], 'years': years, 'twr': twr,
        'annual': (idx_series[-1] ** (1 / years) - 1) if years >= 1 else twr, 'irr': irr,
        'index': idx_series, 'net_in': net_in, 'final': final, 'gain': final - net_in, 'odd': odd,
        'stats': stats, 'beta': beta, 'correlation': corr, 'alpha': alpha, 'bench': bench, 'note': note,
    }


def _risk_stats(rets, prices, rdates, levels):
    """rets: one-session returns on rdates. levels: [(day, level)], which may bridge gaps, for the drop from a high."""
    if len(rets) < 20:
        return {'sharpe': None, 'sortino': None, 'vol': None, 'max_dd': None, 'days': len(rets)}
    rf = []
    for d in rdates:
        y = prices.px('^IRX', d)
        rf.append((4.0 if y is None else y) / 100 / TRADING_DAYS)
    ex = [r - f for r, f in zip(rets, rf)]
    sd = _std(rets)
    down = [min(x, 0) for x in ex]
    dd = math.sqrt(sum(x * x for x in down) / len(down)) if down else None
    peak, mdd, trough_d, peak_d, cur_peak_d = 0.0, 0.0, None, None, None
    for d, v in levels:
        if v > peak:
            peak, cur_peak_d = v, d
        dd_now = v / peak - 1
        if dd_now < mdd:
            mdd, trough_d, peak_d = dd_now, d, cur_peak_d
    return {'sharpe': (_mean(ex) / sd * math.sqrt(TRADING_DAYS)) if sd else None,
            'sortino': (_mean(ex) / dd * math.sqrt(TRADING_DAYS)) if dd else None,
            'vol': sd * math.sqrt(TRADING_DAYS) if sd else None, 'max_dd': mdd, 'dd_peak': peak_d,
            'dd_trough': trough_d, 'days': len(rets), 'best_day': max(rets), 'worst_day': min(rets),
            'rf': _mean(rf) * TRADING_DAYS if rf else None}


def _entitlements(ctx):
    histories = []
    for c in ctx:
        rp = c['rp']
        histories.append((c['a']['id'], rp, [s[0] for s in rp.snapshots], c['opening']))

    def shares(sym, ex):
        by_account = {}
        for aid, rp, days, opening in histories:
            i = bisect_left(days, ex) - 1
            qty = rp.snapshots[i][1].get(sym, 0) if i >= 0 else sum(
                o['qty'] for o in opening if o['symbol'] == sym and (o.get('date') or '') < ex)
            for d, ratio in rp._ratios.get(sym, ()):
                if d == ex:
                    qty *= ratio
            if qty > 0:
                by_account[aid] = qty
        return by_account

    return shares


def _income(db, accounts, positions, today, selling=True, ctx=None):
    """Received income from the statements, and the coming 12 months projected from each holding's own payments.
    Options income is what selling contracts brought in (covered calls, cash-secured puts); contracts bought and sold
    again are trading, like stock sales, and stay out. selling=False (the switch in Settings is off) projects none."""
    t = date.fromisoformat(today)
    received = defaultdict(lambda: defaultdict(float))
    rows = []
    for a in accounts:
        for r in a['income_rows']:
            if r['date'] > today:
                continue
            m = r['date'][:7]
            received[m][r['sub']] += r['amount']
            rows.append({**r, 'account': a['name'], 'account_id': a.get('id')})
        for r in a['opt_realized']:
            if r['date'] > today:
                continue
            if r.get('short'):
                received[r['date'][:7]]['options'] += r['pnl']
        for r in a['expense_rows']:
            if r['date'] > today:
                continue
            received[r['date'][:7]][r['sub']] += r['amount']
    months = sorted(received)
    by_month = [{'month': m, **{k: round(v, 2) for k, v in received[m].items()}} for m in months]

    by_symbol, upcoming, calendar = {}, [], defaultdict(float)
    year_out = (t + timedelta(days=365)).isoformat()
    entitled = _entitlements(ctx) if ctx else None
    # A payment can arrive in pieces. Never use one account's receipt to cancel another's.
    paid = defaultdict(float)
    for r in rows:
        if r['sub'] in ('dividend', 'dividend_in_lieu', 'return_of_capital'):
            paid[r['account_id'], r['symbol'], r.get('pay_date') or r['date'], r.get('record_date')] += r['amount']
    current = {p['symbol']: p for p in positions}
    if entitled:
        for r in db.q('SELECT DISTINCT symbol FROM divs WHERE ex<=? AND pay>=?', (today, today)):
            current.setdefault(r['symbol'], None)
    for sym, p in current.items():
        hist = db.q("SELECT ex, amount, pay, source FROM divs WHERE symbol=? ORDER BY ex", (sym,))
        if not hist:
            continue
        # prefer Nasdaq rows (they carry pay dates); a Yahoo row within 4 days of one is the same payment
        merged = []
        for h in sorted(hist, key=lambda h: (h['source'] != 'nasdaq', h['ex'])):
            if any(h['source'] != m['source'] and abs((date.fromisoformat(h['ex']) - date.fromisoformat(m['ex'])).days) <= 4
                   for m in merged):
                continue
            merged.append(h)
        merged.sort(key=lambda h: h['ex'])
        past = [h for h in merged if h['ex'] <= today]
        future = [h for h in merged if h['ex'] > today]
        yr_ago = (t - timedelta(days=365)).isoformat()
        ttm_rows = [h for h in past if h['ex'] > yr_ago]
        if not ttm_rows and not future:
            continue
        # how often it pays, from the typical gap between recent payments, snapped to a normal schedule
        recent_ex = [date.fromisoformat(h['ex']) for h in past[-14:]]
        gaps = sorted((b2 - a2).days for a2, b2 in zip(recent_ex, recent_ex[1:]))
        g = gaps[len(gaps) // 2] if gaps else None
        freq = 0 if not ttm_rows else 1 if g is None else 252 if g <= 4 else 52 if g <= 10 else 12 if g <= 45 else \
            4 if g <= 135 else 2 if g <= 270 else 1
        n = len(ttm_rows)
        k = max(1, min(n, round(freq / 4))) if n else 0
        recent = ttm_rows[-k:] if k else []
        rate = (sum(h['amount'] for h in recent) / len(recent)) if recent else 0
        annual_ps = rate * freq
        ttm_ps = sum(h['amount'] for h in ttm_rows)
        # dividend growth: last 12 months against the 12 months ending three years ago, capped to -10%..+15% a year
        old_lo, old_hi = (t - timedelta(days=365 * 4)).isoformat(), (t - timedelta(days=365 * 3)).isoformat()
        old_sum = sum(h['amount'] for h in past if old_lo < h['ex'] <= old_hi)
        ttm_sum = sum(h['amount'] for h in ttm_rows)
        growth = max(-0.10, min(0.15, (ttm_sum / old_sum) ** (1 / 3) - 1)) if old_sum > 0 and ttm_sum > 0 else 0.0
        lags = [(date.fromisoformat(h['pay']) - date.fromisoformat(h['ex'])).days for h in merged if h.get('pay')]
        lag = sorted(lags)[len(lags) // 2] if lags else 3
        qty = p['qty'] if p else 0
        if p:
            by_symbol[sym] = {'symbol': sym, 'qty': qty, 'per_share_annual': annual_ps, 'annual': annual_ps * qty,
                              'ttm_per_share': ttm_ps, 'ttm': ttm_ps * qty, 'payments_per_year': round(freq, 1),
                              'last_ex': past[-1]['ex'] if past else None, 'last_amount': past[-1]['amount'] if past else None,
                              'yield': (annual_ps / p['price']) if p['price'] else None, 'growth': growth}
        # declared payments first, then projected ones on the same rhythm
        for h in merged:
            pay = h.get('pay') or (date.fromisoformat(h['ex']) + timedelta(days=lag)).isoformat()
            if pay < today:
                continue
            amount = h['amount'] * qty
            if entitled and h['ex'] <= today:
                amount = 0.0
                for aid, shares in entitled(sym, h['ex']).items():
                    due = h['amount'] * shares
                    for rd in (h['ex'], None):
                        key = aid, sym, pay, rd
                        used = min(due, max(0, paid[key]))
                        due -= used
                        paid[key] -= used
                    amount += due
            if amount <= 1e-9:
                continue
            upcoming.append({'symbol': sym, 'ex': h['ex'], 'pay': pay, 'per_share': h['amount'],
                             'amount': amount, 'declared': True})
            if pay <= year_out:
                calendar[pay[:7]] += amount
        if qty and freq and past:
            step = 365.0 / freq
            last_ex = date.fromisoformat((future[-1] if future else past[-1])['ex'])
            i = 1
            while True:
                ex = last_ex + timedelta(days=round(step * i))
                if ex.isoformat() > year_out:
                    break
                pay = ex + timedelta(days=lag)
                i += 1
                if pay < t or pay.isoformat() > year_out or ex <= t:
                    continue
                calendar[pay.isoformat()[:7]] += rate * qty
                if (ex - t).days <= 60:
                    upcoming.append({'symbol': sym, 'ex': ex.isoformat(), 'pay': pay.isoformat(), 'per_share': rate,
                                     'amount': rate * qty, 'declared': False})
    upcoming.sort(key=lambda u: u['pay'])
    cal_months = []
    for i in range(12):
        m = (t.replace(day=1) + timedelta(days=32 * i)).replace(day=1).isoformat()[:7]
        cal_months.append({'month': m, 'amount': round(calendar.get(m, 0.0), 2)})
    annual = sum(v['annual'] for v in by_symbol.values())
    ttm_recv = sum(r['amount'] for r in rows if (t - timedelta(days=365)).isoformat() < r['date'] <= today
                   and r['sub'] in ('dividend', 'dividend_in_lieu', 'return_of_capital'))
    # income by calendar year: what came in, then the next years projected from today's holdings
    yr_ago = (t - timedelta(days=365)).isoformat()
    years = defaultdict(lambda: {'dividends': 0.0, 'options': 0.0, 'interest': 0.0, 'other': 0.0})
    opt_ttm = int_ttm = int_year = 0.0
    for a in accounts:
        past_interest = 0.0
        for r in a['income_rows']:
            if r['date'] > today:
                continue
            key = 'dividends' if r['sub'] in ('dividend', 'dividend_in_lieu', 'return_of_capital', 'cash_in_lieu') else 'other'
            years[r['date'][:4]][key] += r['amount']
        for r in a['opt_realized']:
            if r['date'] > today:
                continue
            if not r.get('short'):
                continue
            years[r['date'][:4]]['options'] += r['pnl']
            if r['date'] > yr_ago:
                opt_ttm += r['pnl']
        for r in a['expense_rows']:
            if r['date'] > today:
                continue
            if r['sub'] == 'margin_interest':
                years[r['date'][:4]]['interest'] += r['amount']
                if r['date'] > yr_ago:
                    past_interest += r['amount']
        int_ttm += past_interest
        # A free loan has a known cost of zero. Fall back only for accounts without an estimate.
        forecast = (a.get('margin') or {}).get('interest_year')
        int_year += past_interest if forecast is None else forecast
    opt_ttm_seen = opt_ttm
    if not selling:
        opt_ttm = 0.0
    growth_w = (sum(v['annual'] * v['growth'] for v in by_symbol.values()) / annual) if annual else 0.0
    by_year = []
    for y in sorted(years):
        v = years[y]
        by_year.append({'year': int(y), 'kind': 'actual' if int(y) < t.year else 'so far', **{k: round(x, 2) for k, x in v.items()},
                        'net': round(sum(v.values()), 2)})
    days_left = (date(t.year, 12, 31) - t).days / 365.0
    cur = next((b for b in by_year if b['year'] == t.year), None)
    if cur is not None:
        cur['rest_dividends'] = round(annual * days_left, 2)
        cur['rest_options'] = round(opt_ttm * days_left, 2)
        cur['rest_interest'] = round(int_year * days_left, 2)
    for i in range(1, 5):
        d = sum(v['annual'] * (1 + v['growth']) ** i for v in by_symbol.values())
        by_year.append({'year': t.year + i, 'kind': 'projected', 'dividends': round(d, 2), 'options': round(opt_ttm, 2),
                        'interest': round(int_year, 2), 'other': 0.0, 'net': round(d + opt_ttm + int_year, 2)})
    rates = [a['margin']['rate'] for a in accounts if a.get('margin') and a['margin'].get('rate')]
    next12 = {'dividends': annual, 'options_pace': opt_ttm, 'interest': int_year, 'interest_ttm': int_ttm,
              'net': annual + opt_ttm + int_year, 'dividend_growth': growth_w, 'margin_rate': rates[0] if rates else None,
              'selling': selling, 'options_ttm': opt_ttm_seen}
    end30 = (t + timedelta(days=30)).isoformat()
    ytd = sum(r['amount'] for r in rows if today[:4] <= r['date'] <= today and
              r['sub'] in ('dividend', 'dividend_in_lieu', 'return_of_capital'))
    next30 = [r for r in upcoming if today <= r['pay'] < end30]
    recent = sum(r['amount'] for r in rows if (t - timedelta(days=30)).isoformat() < r['date'] <= today and
                 r['sub'] in ('dividend', 'dividend_in_lieu', 'return_of_capital'))
    return {'received_ytd': round(ytd, 2), 'received_30d': round(recent, 2),
            'next30': round(sum(r['amount'] for r in next30), 2), 'next30_count': len(next30),
            'annual': annual, 'monthly': annual / 12, 'by_symbol': by_symbol, 'upcoming': upcoming[:60],
            'by_year': by_year, 'next12': next12,
            'calendar': cal_months, 'received_by_month': by_month, 'received_rows': sorted(rows, key=lambda r: r['date'], reverse=True)[:300],
            'received_ttm': ttm_recv,
            'note': 'Projection: each holding\'s latest payments times how often it pays, on the shares you hold now. '
                    'Declared payments use their real dates. Option-income funds change their payouts often.'}


def _diversification(positions, profiles, prices, today):
    tot = sum(p['value'] for p in positions if p['value'] > 0)
    if not tot:
        return {'ready': False}
    w = {p['symbol']: p['value'] / tot for p in positions if p['value'] > 0}
    hhi = sum(x * x for x in w.values())
    by_class, by_sector = defaultdict(float), defaultdict(float)
    for p in positions:
        if p['value'] <= 0:
            continue
        wt = w[p['symbol']]
        by_class[p.get('type') or p['class']] += wt
        prof = profiles.get(p['symbol']) or {}
        sw = prof.get('sector_weights') or {}
        if p.get('type') in (BITCOIN, CRYPTO):
            by_sector[p['type']] += wt          # Bitcoin and crypto count as sectors of their own (MSTR leaves Technology)
        elif sw and sum(sw.values()) > 0.2:
            s = sum(sw.values())
            for k, v in sw.items():
                by_sector[_sector_name(k)] += wt * v / s
        elif prof.get('sector_name'):
            by_sector[prof['sector_name']] += wt
        else:
            by_sector['Not classified'] += wt
    # correlation over the last 6 months of daily returns
    start = (date.fromisoformat(today) - timedelta(days=183)).isoformat()
    top = [p['symbol'] for p in positions if p['value'] > 0][:40]
    rets = {s: prices.returns(s, start) for s in top}
    days = sorted(set().union(*[set(r) for r in rets.values()])) if rets else []
    vecs = {s: [rets[s].get(d) for d in days] for s in top}
    num, den, vol = 0.0, 0.0, {}
    for s in top:
        xs = [x for x in vecs[s] if x is not None]
        vol[s] = _std(xs) if len(xs) > 30 else None
    pairs = []
    for i, a in enumerate(top):
        for b in top[i + 1:]:
            xy = [(x, y) for x, y in zip(vecs[a], vecs[b]) if x is not None and y is not None]
            if len(xy) < 30:
                continue
            c = _corr(xy)
            if c is None:
                continue
            ww = w[a] * w[b]
            num += ww * c
            den += ww
            pairs.append((a, b, c))
    avg_corr = num / den if den else None
    # how much of the portfolio moves with bitcoin and with the Nasdaq-100 (correlation over 0.6)
    links = {}
    for ref, label in (('BTC-USD', 'bitcoin'), ('QQQM', 'Nasdaq-100')):
        rr = prices.returns(ref, start)
        movers, wsum = [], 0.0
        for s in top:
            xy = [(rets[s][d], rr[d]) for d in rets[s] if d in rr]
            c = _corr(xy) if len(xy) > 30 else None
            if c is not None and c >= 0.6 and s != ref:
                movers.append({'symbol': s, 'corr': c, 'weight': w[s]})
                wsum += w[s]
        movers.sort(key=lambda m: -m['weight'])
        links[label] = {'weight': wsum, 'symbols': movers}
    # portfolio volatility vs the average of its parts (diversification ratio)
    port = []
    for k, d in enumerate(days):
        tot_w, r = 0.0, 0.0
        for s in top:
            x = vecs[s][k]
            if x is not None:
                r += w[s] * x
                tot_w += w[s]
        if tot_w > 0.5:
            port.append(r / tot_w)
    sp = _std(port)
    wv = sum(w[s] * vol[s] for s in top if vol.get(s)) / (sum(w[s] for s in top if vol.get(s)) or 1)
    sectors = sorted(({'name': k, 'weight': v} for k, v in by_sector.items()), key=lambda x: -x['weight'])
    classes = sorted(({'name': k, 'weight': v} for k, v in by_class.items()), key=lambda x: -x['weight'])
    pairs.sort(key=lambda p: -p[2])
    return {'ready': True, 'effective_n': 1 / hhi if hhi else None, 'hhi': hhi, 'count': len(w),
            'top1': max(w.values()), 'top5': sum(sorted(w.values(), reverse=True)[:5]),
            'top10': sum(sorted(w.values(), reverse=True)[:10]),
            'sectors': sectors, 'classes': classes, 'avg_corr': avg_corr,
            'div_ratio': (wv / sp) if sp else None, 'links': links,
            'most_alike': [{'a': a, 'b': b, 'corr': c} for a, b, c in pairs[:6]]}


_SECTOR_NAMES = {'realestate': 'Real Estate', 'consumer_cyclical': 'Consumer Cyclical', 'basic_materials': 'Basic Materials',
                 'consumer_defensive': 'Consumer Defensive', 'technology': 'Technology',
                 'communication_services': 'Communication Services', 'financial_services': 'Financial Services',
                 'utilities': 'Utilities', 'industrials': 'Industrials', 'energy': 'Energy', 'healthcare': 'Healthcare'}


def _sector_name(k):
    return _SECTOR_NAMES.get(k, k.replace('_', ' ').title())


def _corr(xy):
    n = len(xy)
    if n < 3:
        return None
    mx = sum(x for x, _ in xy) / n
    my = sum(y for _, y in xy) / n
    sxy = sum((x - mx) * (y - my) for x, y in xy)
    sxx = sum((x - mx) ** 2 for x, _ in xy)
    syy = sum((y - my) ** 2 for _, y in xy)
    return sxy / math.sqrt(sxx * syy) if sxx and syy else None


def _costs(accounts, today):
    t = date.fromisoformat(today)
    yr = (t - timedelta(days=365)).isoformat()
    by_month = defaultdict(float)
    tot = defaultdict(float)
    for a in accounts:
        for r in a['expense_rows']:
            if r['date'] > yr:
                tot[r['sub']] += -r['amount']
            if r['sub'] == 'margin_interest':
                by_month[r['date'][:7]] += -r['amount']
    return {'ttm': dict(tot), 'ttm_total': sum(tot.values()),
            'margin_interest_by_month': [{'month': m, 'amount': round(v, 2)} for m, v in sorted(by_month.items())]}


def _grades(perf, divers, margin, costs, value):
    g = {}
    if perf.get('ready') and (perf['bench'].get('VOO') or {}).get('annual') is not None:
        diff = perf['annual'] - perf['bench']['VOO']['annual']
        d0 = date.fromisoformat(perf['start'])
        since = f"{d0.month}/{d0.day}/{d0:%y}"
        # yearly once there is a year; before that, so far
        per, since = (' a year', f'since {since}') if perf['years'] >= 1 else ('', f'so far, since {since}')
        g['performance'] = {'grade': _grade(diff, [0.05, 0, -0.05, -0.10]), 'value': diff,
                            'label': 'Return vs VOO', 'text': f"{diff * 100:+.1f} points{per} vs VOO {since}"}
        if perf['bench'].get('M2'):
            d2 = perf['annual'] - perf['bench']['M2']['annual']
            g['m2'] = {'grade': _grade(d2, [0.10, 0.05, 0, -0.05]), 'value': d2, 'label': 'Return vs M2',
                       'text': f"{d2 * 100:+.1f} points{per} vs M2 {since}"}
        s = perf['stats'].get('sharpe')
        g['risk_adjusted'] = {'grade': _grade(s, [1.5, 1.0, 0.5, 0]), 'value': s, 'label': 'Risk-adjusted',
                              'text': f"Sharpe {s:.2f}" if s is not None else 'Needs 20+ days'}
    if divers.get('ready'):
        n, top = divers['effective_n'] or 0, divers['sectors'][0]['weight'] if divers['sectors'] else 1
        grade = 'F'
        for letter, nn, cap in (('A', 20, .35), ('B', 12, .50), ('C', 8, .60)):
            if n >= nn and top <= cap:
                grade = letter
                break
        else:
            grade = 'D' if n >= 4 else 'F'
        g['diversification'] = {'grade': grade, 'value': n, 'label': 'Diversification',
                                'text': f"{n:.1f} effective holdings, {divers['sectors'][0]['name']} {top * 100:.0f}%"}
    if margin:
        worst = min((m['drop_to_call'] for m in margin if m['drop_to_call'] is not None), default=None)
        any_debt = any(m['debt'] > 0 for m in margin)
        if not any_debt:
            g['margin'] = {'grade': 'A', 'value': None, 'label': 'Margin risk', 'text': 'No margin loan'}
        elif worst is not None:
            below = any(m['excess'] < 0 for m in margin)
            g['margin'] = {'grade': _grade(worst, [0.5, 0.35, 0.25, 0.15]), 'value': worst, 'label': 'Margin risk',
                           'text': 'Below maintenance now (estimate)' if below else f"Call after a {worst * 100:.0f}% drop"}
    if value > 0:
        c = costs['ttm_total'] / value
        g['costs'] = {'grade': _grade(c, [0.005, 0.015, 0.03, 0.05], reverse=True), 'value': c, 'label': 'Cost drag',
                      'text': f"{c * 100:.1f}% of value in interest and fees"}
    return regrade(g)


def regrade(g):
    """The overall grade (and GPA) of a set of report card items."""
    pts = {'A': 4, 'B': 3, 'C': 2, 'D': 1, 'F': 0}
    gs = [pts[x['grade']] for x in g.values() if x.get('grade')]
    overall = None
    if gs:
        avg = sum(gs) / len(gs)
        overall = 'ABCDF'[min(4, max(0, round(4 - avg)))]
    return {'items': g, 'overall': overall, 'gpa': (sum(gs) / len(gs)) if gs else None}


def _options_summary(accounts, today):
    t = date.fromisoformat(today)
    yr_ago = (t - timedelta(days=365)).isoformat()
    rows = [r for a in accounts for r in closes(a['opt_realized'])]
    by_month = defaultdict(lambda: {'premium': 0.0, 'pnl': 0.0, 'n': 0, 'sold': 0.0, 'bought': 0.0})
    wins = sum(1 for r in rows if r['pnl'] > 0)
    by_und = defaultdict(lambda: {'pnl': 0.0, 'sold': 0.0, 'bought': 0.0, 'n': 0.0})
    kinds = {k: {'pnl': 0.0, 'n': 0.0} for k in ('calls', 'puts', 'bought')}
    outcomes = {k: {'pnl': 0.0, 'n': 0.0} for k in ('expired', 'bought back', 'assigned')}
    for r in rows:
        right = r.get('right') or (r['key'].split(' ')[2] if r['key'].count(' ') >= 3 else '')
        side = 'sold' if r.get('short') else 'bought'
        m = by_month[r['date'][:7]]
        m['pnl'] += r['pnl']
        m['n'] += 1
        m[side] += r['pnl']
        u = by_und[r['underlying'].rstrip('0123456789') or r['underlying']]
        u['pnl'] += r['pnl']
        u[side] += r['pnl']
        u['n'] += r['qty'] or 0
        k = kinds['bought' if not r.get('short') else 'calls' if right == 'C' else 'puts']
        k['pnl'] += r['pnl']
        k['n'] += r['qty'] or 0
        if r.get('short'):
            how = 'assigned' if 'assign' in r['how'] or r['how'] == 'exercised' else \
                'expired' if r['how'] == 'expired' else 'bought back'
            outcomes[how]['pnl'] += r['pnl']
            outcomes[how]['n'] += r['qty'] or 0
    short = [r for r in rows if r.get('short')]
    long_ = [r for r in rows if not r.get('short')]
    open_ = [{**o, 'account_id': a['id']} for a in accounts for o in a['options']]
    return {'realized': sum(r['pnl'] for r in rows), 'count': len(rows), 'win_rate': wins / len(rows) if rows else None,
            'short_pnl': sum(r['pnl'] for r in short), 'long_pnl': sum(r['pnl'] for r in long_),
            'short_count': len(short), 'long_count': len(long_),
            'short_win_rate': sum(1 for r in short if r['pnl'] > 0) / len(short) if short else None,
            'short_ttm': sum(r['pnl'] for r in short if r['date'] > yr_ago),
            'short_ttm_n': sum(r['qty'] or 0 for r in short if r['date'] > yr_ago),
            'kinds': kinds, 'outcomes': outcomes,
            'by_month': [{'month': k, **v} for k, v in sorted(by_month.items())],
            'by_underlying': sorted(({'symbol': k, **v} for k, v in by_und.items()), key=lambda x: -x['pnl']),
            'open': open_}
