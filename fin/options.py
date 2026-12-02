"""The weekly options menu: covered calls on 100-share lots and cash-secured puts at support, Monday-for-Friday by
default, plus 30-45 day calls and collars for the biggest holdings. Built from Yahoo's live chains (bid/ask/IV) and
the console's own positions, cost basis and price history. No AI: every pick follows the rules below, and the rules
are the owner's own (editable in Settings).

Premiums: 'quote' = bid/ask mid, 'last' = last trade (market closed), 'estimate' = Black-Scholes from the chain's IV.
"""
import math
import time
from datetime import date, datetime, timedelta, timezone

from . import bands as bandlib
from .market import eastern_now

BAND_DELTA = 0.40                                   # the closer strike offered when a stock is outside its bands
LADDER_DAYS = 120                                   # rolls are priced up to four months past the call's expiry
LADDER_MAX = 10                                     # at most this many expiries

DEFAULT_RULES = {
    'target_low': 1.0, 'target_high': 1.5,          # % return on collateral per week
    'watch': [],                                    # tickers you do not hold but want on the menu (Settings)
    'macro_dates': [],                              # FOMC / CPI / jobs days you add, YYYY-MM-DD
    'symbols': {},                                  # per-stock rules, e.g. {'MSTR': {'no_puts': True, 'note': '...'}}
}


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(s, k, t, iv, r, right):
    """Black-Scholes price and delta (delta as a positive number for both calls and puts)."""
    if not (s and k and t > 0 and iv and iv > 0):
        return None, None
    d1 = (math.log(s / k) + (r + iv * iv / 2) * t) / (iv * math.sqrt(t))
    d2 = d1 - iv * math.sqrt(t)
    if right == 'C':
        return s * _ncdf(d1) - k * math.exp(-r * t) * _ncdf(d2), _ncdf(d1)
    return k * math.exp(-r * t) * _ncdf(-d2) - s * _ncdf(-d1), _ncdf(-d1)


def _px(v, dp=None):
    """A public price in a reason (a strike, a support level): the word joiner after the $ keeps hidden amounts from
    dotting it out."""
    return '$\u2060' + (f'{v:,.{dp}f}' if dp is not None else f'{v:g}')


def vol_of(opt):
    """The volatility to price a contract with: its own implied volatility, held to 1.3 times the chain's at-the-money
    volatility (None when there is nothing sane to use)."""
    iv = opt.get('impliedVolatility') or 0
    atm = opt.get('_atm')
    use = iv if iv > 0.05 else atm
    if atm and use:
        use = min(use, atm * 1.3)
    elif use and use >= 3:
        use = None                         # no sane volatility near the money to check it against
    return use if use and use > 0.05 else None


def _price_of(opt, s, right, tyrs, r, buy=False):
    """(premium, kind, delta, iv, bid, ask). Selling, a contract is worth the middle of bid and ask when the
    spread is tight, its bid when the spread is wide, and nothing when nobody bids; buying, the middle or the
    ask. With no quotes at all (market closed) it is estimated from the chain's at-the-money volatility: a far
    strike that seldom trades carries an implied volatility in the hundreds of percent, which would price it
    at dollars when it is worth pennies."""
    bid, ask, last = opt.get('bid') or 0, opt.get('ask') or 0, opt.get('lastPrice') or 0
    iv = opt.get('impliedVolatility') or 0
    est, delta = bs(s, opt['strike'], tyrs, vol_of(opt), r, right)
    if bid > 0 and ask > 0:
        mid = (bid + ask) / 2
        if ask - bid <= max(0.10, 0.25 * mid):
            return mid, 'quote', delta, iv, bid, ask
        return (ask, 'ask', delta, iv, bid, ask) if buy else (bid, 'bid', delta, iv, bid, ask)
    if ask > 0:
        return (ask, 'ask', delta, iv, bid, ask) if buy else (0.0, 'no bid', delta, iv, bid, ask)
    if est is not None:
        return est, 'estimate', delta, iv, bid, ask
    return last, 'last', delta, iv, bid, ask


def _band(bd):
    """Where a stock sits in its bands, for a menu row."""
    return {k: bd[k] for k in ('side', 'kind', 'mid', 'up', 'lo', 'pb', 'uptrend', 'days_out')}


def put_room(model, floor=0.0):
    """What each account has free to secure a short put. The broker sets aside the strike times 100 until the put ends
    (Robinhood: enough money "to buy the underlying stock at the contract's strike price").
    - A cash account or IRA: its cash, less the cash already holding open puts.
    - A margin account: its margin buffer (what it holds over maintenance), less `floor` (the margin alert line), since
      Basis's margin estimate already counts each open put at its full strike. A margin loan doesn't stop a put there:
      the buffer is the limit.
    Either way the buying power from the last sync caps it. Crypto accounts can't sell options."""
    excess = {mg['account']: mg['excess'] for mg in model.get('margin') or ()}
    out = []
    for a in model['accounts']:
        if a.get('kind') == 'crypto':
            continue
        held = sum(o['strike'] * 100 * -o['qty'] for o in a.get('options') or ()
                   if o['qty'] < 0 and o['right'] == 'P' and o.get('status') == 'open')
        bb = a.get('broker_balance') or {}
        cash = bb['cash'] if bb.get('cash') is not None else a['cash']
        ex = excess.get(a['name']) if a.get('is_margin') else None
        free = (ex - floor) if ex is not None else cash - held
        if bb.get('buying_power') is not None:
            free = min(free, bb['buying_power'])
        out.append({'id': a['id'], 'name': a['name'], 'kind': a.get('kind'), 'margin': bool(a.get('is_margin')),
                    'cash': round(cash, 2), 'held': round(held, 2), 'buffer': ex, 'floor': floor if ex is not None else None,
                    'free': round(max(free, 0.0), 2), 'from': 'broker' if bb else 'history'})
    return out


def target_friday(now=None):
    """Monday to Thursday: this Friday. Friday after the close and weekends: next Friday."""
    n = now or eastern_now()
    wd = n.weekday()
    days = (4 - wd) % 7
    if wd == 4 and n.hour * 60 + n.minute >= 960:
        days = 7
    if wd >= 5:
        days = (4 - wd) % 7
    return (n.date() + timedelta(days=days))


class Menu:
    def __init__(self, yahoo, db):
        self.y = yahoo
        self.db = db
        self.cache = {}

    def _chain(self, sym, exp_date=None, max_age=600):
        key = (sym, exp_date)
        hit = self.cache.get(key)
        if hit and time.time() - hit[0] < max_age:
            return hit[1]
        base = self.cache.get((sym, None))
        if not base or time.time() - base[0] > max_age:
            base = (time.time(), self._mark(self.y.options(sym)))
            self.cache[(sym, None)] = base
        if exp_date is None:
            return base[1]
        exps = base[1]['expirations']
        want = int(datetime(exp_date.year, exp_date.month, exp_date.day, tzinfo=timezone.utc).timestamp())
        if want not in exps:
            return None
        ch = base[1] if base[1].get('expiration') == want else self._mark(self.y.options(sym, want))
        self.cache[key] = (time.time(), ch)
        return ch

    @staticmethod
    def _mark(ch):
        """Give each contract its side's at-the-money implied volatility: the median within 10% of the price."""
        px = ((ch or {}).get('quote') or {}).get('regularMarketPrice')
        for side in ('calls', 'puts'):
            ivs = sorted(o['impliedVolatility'] for o in (ch or {}).get(side) or ()
                         if px and o.get('impliedVolatility') and 0.05 < o['impliedVolatility'] < 3 and abs(o['strike'] / px - 1) <= 0.10)
            for o in (ch or {}).get(side) or ():
                o['_atm'] = ivs[len(ivs) // 2] if ivs else None
        return ch

    def _expiries(self, sym):
        return sorted(datetime.fromtimestamp(e, timezone.utc).date() for e in self._chain(sym)['expirations'])

    def _expiry_near(self, sym, lo_days, hi_days, today, after=None, aim=38):
        """The expiry nearest aim days out inside the window (Fridays first); with after, the first one past that day."""
        days = [d for d in self._expiries(sym) if lo_days <= (d - today).days <= hi_days]
        if after:
            return next((d for d in days if d > after), None)
        best = None
        for d in days:
            dd = (d - today).days
            if best is None or d.weekday() == 4 and best.weekday() != 4 or abs(dd - aim) < abs((best - today).days - aim):
                best = d
        return best

    def trade(self, sym, right, s, target, r=0.04, today=None, hold=bandlib.HOLD):
        """A contract to buy for a band trade: the expiry nearest 30 days out (21 to 45) with a strike near today's
        price, and that strike. What it would be worth if the stock gets back to the target (its middle band) in a week, and if the
        stock hasn't moved when the hold runs out. None when there is no chain or no price to buy at."""
        today = today or eastern_now().date()
        # a weekly can list only a few strikes: take the expiry nearest 30 days that has one within 2.5% of the price
        best = None
        for exp in sorted((d for d in self._expiries(sym) if 21 <= (d - today).days <= 45), key=lambda d: abs((d - today).days - bandlib.EXPIRY))[:4]:
            side = (self._chain(sym, exp) or {}).get('calls' if right == 'C' else 'puts') or ()
            if not side:
                continue
            o = min(side, key=lambda c: abs(c['strike'] - s))
            if best is None or abs(o['strike'] / s - 1) < abs(best[1]['strike'] / s - 1) - 1e-9:
                best = (exp, o)
            if abs(o['strike'] / s - 1) <= 0.025:
                break
        if not best:
            return None
        exp, o = best
        days = (exp - today).days
        prem, kind, delta, iv, bid, ask = _price_of(o, s, right, max(days, 0.5) / 365, r, buy=True)
        vol = vol_of(o)
        if not prem or prem <= 0 or not vol:
            return None
        stop = bandlib.trading_days(today, hold)
        at = lambda px, d: bs(px, o['strike'], max((exp - d).days, 0) / 365, vol, r, right)[0] or 0.0
        return {'contract': o.get('contractSymbol'), 'expiry': exp.isoformat(), 'days': days, 'strike': o['strike'], 'right': right,
                'premium': prem, 'premium_kind': kind, 'bid': bid, 'ask': ask, 'delta': delta, 'iv': vol, 'oi': o.get('openInterest'),
                'cost': prem * 100, 'stop': stop.isoformat(), 'target': target,
                'at_target': at(target, today + timedelta(days=7)) * 100, 'at_stop': at(s, stop) * 100,
                'spread': (ask - bid) / ((ask + bid) / 2) if bid and ask else None}

    def rolls(self, model, quotes, rules=None, now=None):
        """Covered calls in the money, each with what rolling it pays and when. Rolling buys the call back and sells a
        later one in the same order. The ladder prices every expiry up to four months past this one: the same strike
        (it keeps the shares for the most premium), the highest strike any later call pays a credit for (up and out),
        and the first strike over today's price. The pick is the nearest expiry whose same-strike credit pays at
        least the low end of the weekly target (as a share of the strike, for each week added); when none does, the
        one that pays the most a week. fin/theta.py tracks how much of this call's time value has paid out and works
        out when the pick pays the most."""
        from . import theta
        rules = {**DEFAULT_RULES, **(rules or {})}
        bar = rules['target_low'] / 100
        now = now or eastern_now().replace(tzinfo=None)
        today = now.date()
        r = ((quotes.get('^IRX') or {}).get('regularMarketPrice') or 4.0) / 100
        positions = {p['symbol']: p for p in model['positions']}
        if not hasattr(self, 'bars'):
            self.bars = theta.Bars(self.y)
        out = []
        for a in model['accounts']:
            for oc in a.get('options') or ():
                if not (oc['qty'] < 0 and oc['right'] == 'C' and oc.get('status') == 'open'):
                    continue
                sym = oc['underlying']
                q = quotes.get(sym) or {}
                s = q.get('regularMarketPrice') or oc.get('underlying_price')
                exp0 = date.fromisoformat(oc['expiry'])
                days = (exp0 - today).days
                if not s or s <= oc['strike'] or not 0 <= days <= 45:
                    continue
                n = int(round(-oc['qty']))
                k0 = oc['strike']
                basis = (positions.get(sym) or {}).get('avg_cost')
                item = {'key': oc['key'], 'symbol': sym, 'account': a['name'], 'account_id': a['id'], 'strike': k0,
                        'expiry': oc['expiry'], 'qty': n, 'days': days, 'price': s, 'itm': s - k0, 'bar': bar,
                        'sold_for': -(oc['cost'] or 0), 'choices': [], 'notes': [], 'close': None, 'ladder': []}
                out.append(item)
                try:
                    cur = self._chain(sym, exp0)
                except Exception as e:
                    item['notes'].append(f'Chain unavailable ({str(e)[:40]}).')
                    continue
                c0 = next((c for c in (cur or {}).get('calls') or () if abs(c['strike'] - k0) < 1e-6), None)
                t0 = max(days, 0.5) / 365.0
                mid0 = theta.mid(c0) if c0 else None
                if c0:
                    close, ck = _price_of(c0, s, 'C', t0, r, buy=True)[:2]
                    if ck == 'quote' and c0.get('ask'):
                        item['close_ask'] = c0['ask'] * 100 * n
                elif oc.get('mark'):
                    close, ck = oc['mark'], 'last'
                else:
                    close, ck = bs(s, k0, t0, 0.5, r, 'C')[0], 'estimate'
                if not close:
                    item['notes'].append('No price to buy it back with yet.')
                    continue
                mid0 = mid0 or close
                item['close'], item['close_kind'] = close * 100 * n, ck
                item['time_value'] = max(close - (s - k0), 0.0) * 100 * n
                try:
                    first = min(lot['date'] for lot in theta.lots_of(oc))
                    bars = self.bars.get(sym, theta.unix(datetime.fromisoformat(first + 'T09:00')))
                    item['theta'] = theta.track(oc, s, mid0, bars, now=now, r=r)
                except Exception as e:
                    item['theta'] = None
                    item['notes'].append(f'Time decay not tracked ({str(e)[:60]}).')

                er_q = q.get('earningsTimestamp')
                er_d = datetime.fromtimestamp(er_q, timezone.utc).date() if er_q else None

                q0 = {'bid': (c0 or {}).get('bid'), 'ask': (c0 or {}).get('ask'), 'mid': mid0, 'openInterest': (c0 or {}).get('openInterest')}

                def row(e2, c, prem, pk, delta, iv):
                    # what to name for it, and so what it pays: a share, + credit, - debit (theta.roll_price)
                    rp = theta.roll_price(q0, {**c, 'mid': theta.mid(c) or prem})
                    net = rp['net'] if rp else prem - close
                    weeks = max((e2 - exp0).days, 1) / 7
                    extra = []
                    if er_d and today <= er_d <= e2:
                        extra.append(f"earnings {er_d.month}/{er_d.day} before it expires")
                    if basis and c['strike'] < basis:
                        extra.append(f"still under your ${basis:,.2f} cost")
                    return {'strike': c['strike'], 'expiry': e2.isoformat(), 'days': (e2 - today).days, 'added': (e2 - exp0).days,
                            'premium': prem, 'premium_kind': pk, 'delta': delta, 'distance': c['strike'] / s - 1,
                            'net': net * 100 * n, 'net_each': net, 'per_week': net / weeks, 'yield_wk': net / weeks / c['strike'],
                            'contract': c.get('contractSymbol'), 'mid': theta.mid(c) or prem, 'extra': extra, 'order': rp}

                for e2 in [d for d in self._expiries(sym) if exp0 < d <= exp0 + timedelta(days=LADDER_DAYS)][:LADDER_MAX]:
                    try:
                        ch2 = self._chain(sym, e2)
                    except Exception:
                        continue
                    ty = max((e2 - today).days, 1) / 365.0
                    cands = []
                    for c in (ch2 or {}).get('calls') or ():
                        if c['strike'] < k0 - 1e-6:
                            continue
                        prem, pk, delta, iv = _price_of(c, s, 'C', ty, r)[:4]
                        if prem and prem >= 0.02:
                            cands.append(row(e2, c, prem, pk, delta, iv))
                    if not cands:
                        continue
                    same = next((x for x in cands if abs(x['strike'] - k0) < 1e-6), None)
                    up = max((x for x in cands if x['strike'] > k0 + 1e-6 and x['net'] >= 0), key=lambda x: x['strike'], default=None)
                    over = [x for x in cands if x['strike'] > s]
                    over = max((x for x in over if x['strike'] == min(y['strike'] for y in over)), key=lambda x: x['net']) if over else None
                    item['ladder'].append({'expiry': e2.isoformat(), 'days': (e2 - today).days, 'added': (e2 - exp0).days,
                                           'weeks': (e2 - exp0).days / 7, 'same': same, 'up': up, 'over': over,
                                           'earnings': bool(er_d and today <= er_d <= e2)})
                lad = item['ladder']
                if not lad:
                    item['notes'].append('No later expiries with prices to roll into.')
                    continue
                good = [x for x in lad if x['same'] and x['same']['yield_wk'] >= bar]
                paid = [x for x in lad if x['same'] and x['same']['net'] > 0]
                if good:
                    pk = good[0]
                    item['verdict'] = 'next' if pk is lad[0] else 'later'
                elif paid:
                    pk = max(paid, key=lambda x: x['same']['yield_wk'])
                    item['verdict'] = 'thin'
                else:
                    pk, item['verdict'] = None, 'debit'
                first = lad[0]
                item['next'] = {'expiry': first['expiry'], **(first['same'] or {})} if first['same'] else None
                up_at = next((x for x in lad if x['up'] and (not pk or x['expiry'] <= pk['expiry'])), None) or next((x for x in lad if x['up']), None)
                over_at = pk or first

                def choice(kind, x, why, pick=False):
                    item['choices'].append({**{k: v for k, v in x.items() if k not in ('mid', 'extra')}, 'kind': kind, 'pick': pick,
                                            'reason': '; '.join([why] + x['extra'])})
                if pk:
                    x = pk['same']
                    item['pick'] = {**{k: v for k, v in x.items() if k not in ('extra',)}, 'weeks': pk['weeks']}
                    choice('same', x, f"same strike, {x['added']} more days, {x['yield_wk'] * 100:.1f}% of the strike a week", True)
                if up_at:
                    x = up_at['up']
                    choice('up', x, f"up {_px(x['strike'] - k0, 2)} and out {x['added']} days for a credit")
                if over_at['over'] and (not up_at or up_at['up']['strike'] < over_at['over']['strike']):
                    x = over_at['over']
                    choice('over', x, f"over today’s price, {'for a credit' if x['net'] >= 0 else 'for the smallest debit'}")
                if not paid:
                    item['notes'].append('No roll pays a credit: buying the call back costs more than any later one pays.')
                exd = q.get('exDividendDate')
                exd = datetime.fromtimestamp(exd, timezone.utc).date() if exd else None
                div = (q.get('dividendRate') or q.get('trailingAnnualDividendRate') or 0) / 4
                if exd and today <= exd <= exp0 and item['time_value'] < 0.05 * 100 * n * s:
                    item['notes'].append(f"ex-dividend {exd.month}/{exd.day}: a call this far in the money is often exercised the day before")
                # when: the pick (or the next week at this strike when nothing is picked)
                tgt = item.get('pick') or (dict(first['same'], expiry=first['expiry']) if first['same'] else None)
                th = item.get('theta')
                tier = ((tgt or {}).get('order') or {}).get('tier') or 'thin'
                end = theta.deadline(exp0, now, tier)
                if tgt and not end:
                    item['notes'].append('Too late to roll it today: the market closes at 4:00 PM Eastern.')
                elif tgt:
                    try:
                        tm = theta.timing({'strike': k0, 'expiry': oc['expiry'], 'mid': mid0}, {'strike': tgt['strike'], 'expiry': tgt['expiry'], 'mid': tgt['mid']},
                                          s, tgt['net_each'], now=now, r=r, exdiv=exd.isoformat() if exd and div else None, dividend=div or None,
                                          origin=date.fromisoformat(th['clock_from']) if th else None, end=end)
                    except Exception as e:
                        tm = None
                        item['notes'].append(f'No timing ({str(e)[:60]}).')
                    if tm:
                        tm['target'] = {'strike': tgt['strike'], 'expiry': tgt['expiry']}
                        tm['tier'], tm['order'] = tier, tgt.get('order')
                        liq, pts = theta.LIQ[tier], tm['points']
                        # the window: open once enough of the time decay is in (less the thinner the market), and never
                        # later than leaves the market's hours to work the order before the end
                        latest = max((i for i, p in enumerate(pts) if p['x'] <= pts[-1]['x'] - liq['hours'] / 6.5 + 1e-9), default=0)
                        if th and th.get('decayed') is not None:
                            whole = th['decayed'] + th['tv_now']
                            for p in pts:
                                p['harvested'] = (whole - p['tv_old']) / whole if whole > 1e-9 else None
                            first = next((i for i, p in enumerate(pts) if (p['harvested'] or 0) >= liq['harvest']
                                          and p['credit'] >= pts[0]['credit'] - 1e-9), len(pts) - 1)
                        else:
                            first = tm['rec']
                        tm['open'] = min(first, latest, tm['rec'])
                        # the price to name at the best time: the same distance from the middle as now
                        if tm.get('order'):
                            o = tm['order']
                            tm['rec_limit'] = round(abs(o['net'] + pts[tm['rec']]['credit'] - pts[0]['credit']), 2)
                            tm['rec_side'] = 'credit' if o['net'] + pts[tm['rec']]['credit'] - pts[0]['credit'] >= 0 else 'debit'
                        item['timing'] = tm
        return out

    def build(self, model, quotes, prices, rules=None, buyback=None, bands=None, band_test=None):
        rules = {**DEFAULT_RULES, **(rules or {})}
        sym_rules = {**DEFAULT_RULES['symbols'], **(rules.get('symbols') or {})}
        today = eastern_now().date()
        fri = target_friday()
        t_years = max((fri - today).days, 0.5) / 365.0 + (6.5 / 24 / 365 if fri == today else 0)
        r = ((quotes.get('^IRX') or {}).get('regularMarketPrice') or 4.0) / 100
        lo, hi = rules['target_low'] / 100, rules['target_high'] / 100
        state = (quotes.get('VOO') or {}).get('marketState') or 'CLOSED'
        macro = [d for d in rules.get('macro_dates') or [] if today.isoformat() <= d <= fri.isoformat()]

        positions = {p['symbol']: p for p in model['positions']}
        open_short_calls = {}
        for o in model['options']['open']:
            if o.get('status') == 'open' and o['qty'] < 0 and o['right'] == 'C':
                open_short_calls[o['underlying']] = open_short_calls.get(o['underlying'], 0) + int(-o['qty'])
        calls, puts, longs, skips, notes, band_rows = [], [], [], [], [], []
        bands = bands or {}

        def tested(cls, right, grp):
            """'assigned 37% of the time in testing, 37% in other weeks' for a weekly at BAND_DELTA, or None."""
            st = (((band_test or {}).get('sell') or {}).get(cls) or {}).get(right) or {}
            a, b = (st.get(grp) or {}).get(f'{BAND_DELTA:.2f}'), (st.get('normal') or {}).get(f'{BAND_DELTA:.2f}')
            if not a or not b or a['n'] < 200:
                return None, None
            return a, b
        stock_value = sum(p['value'] for p in model['positions'] if p['class'] != 'Crypto') or 1

        def tech(sym):
            b = prices.bars.get(sym)
            if not b or len(b[1]) < 30:
                return None
            c = b[1]
            px = (quotes.get(sym) or {}).get('regularMarketPrice') or c[-1]
            sma = lambda n: sum(c[-n:]) / n if len(c) >= n else None
            # swing lows that formed before the last week, so a level is one the stock came back to, not today's low
            return {'px': px, 'chg5': px / c[-6] - 1 if len(c) > 6 else 0, 'hi20': max(c[-20:]),
                    'lo20': min(c[-30:-5]) if len(c) > 35 else min(c[:-5]),
                    'lo60': min(c[-65:-5]) if len(c) > 70 else min(c[:-5]),
                    'last3': min(c[-3:]), 'sma50': sma(50), 'sma200': sma(200)}

        def earnings_inside(sym):
            ts = (quotes.get(sym) or {}).get('earningsTimestamp')
            if not ts:
                return None
            d = datetime.fromtimestamp(ts, timezone.utc).date()
            return d if today <= d <= fri else None

        def price_of(opt, s, right, tyrs, buy=False):
            return _price_of(opt, s, right, tyrs, r, buy)

        def row(sym, right, opt, exp, s, prem, kind, delta, iv, collateral, contracts, reason, extra=None):
            ret = prem * 100 / collateral if collateral else None
            days = max((exp - today).days, 1)
            return {'symbol': sym, 'right': right, 'strike': opt['strike'], 'expiry': exp.isoformat(), 'premium': prem,
                    'premium_kind': kind, 'bid': opt.get('bid'), 'ask': opt.get('ask'), 'delta': delta, 'iv': iv,
                    'contracts': contracts, 'credit': prem * 100 * contracts, 'collateral': collateral * 1.0,
                    'return_pct': ret, 'week': (ret / max(days / 7.0, 1.0)) if ret is not None else None, 'distance': opt['strike'] / s - 1, 'reason': reason, 'price': s,
                    'oi': opt.get('openInterest'), 'contract': opt.get('contractSymbol'), **(extra or {})}

        # ---- covered calls ------------------------------------------------------------------------------------
        for sym, p in sorted(positions.items(), key=lambda kv: -kv[1]['value']):
            if p['qty'] < 100 or p['class'] == 'Crypto':
                continue
            rule = sym_rules.get(sym, {})
            free = int((p['qty'] - (rule.get('keep_uncovered') or 0)) // 100) - open_short_calls.get(sym, 0)
            if rule.get('max_contracts') is not None:
                free = min(free, rule['max_contracts'] - open_short_calls.get(sym, 0))
            if free <= 0:
                skips.append({'symbol': sym, 'side': 'call', 'reason': 'All eligible shares already covered or held back'})
                continue
            basis = p.get('avg_cost') or (p['cost'] / p['qty'] if p.get('cost') else None)
            tch = tech(sym)
            s = (quotes.get(sym) or {}).get('regularMarketPrice') or (tch or {}).get('px')
            try:
                ch = self._chain(sym, fri)
            except Exception as e:
                skips.append({'symbol': sym, 'side': 'call', 'reason': f'Chain unavailable ({str(e)[:40]})'})
                continue
            if not ch:
                skips.append({'symbol': sym, 'side': 'call', 'reason': f'No {fri.month}/{fri.day} weekly expiry'})
            else:
                er = earnings_inside(sym)
                if er:
                    skips.append({'symbol': sym, 'side': 'call', 'reason': f'Earnings {er.month}/{er.day} inside the contract: wait'})
                elif tch and tch['chg5'] <= -0.08:
                    skips.append({'symbol': sym, 'side': 'call',
                                  'reason': f"Down {tch['chg5'] * -100:.0f}% in 5 days: wait for a rebound, don't sell the bounce for pennies"})
                else:
                    opts = [o for o in ch['calls'] if o['strike'] > s * 0.995]
                    priced = [(o, *price_of(o, s, 'C', t_years)) for o in opts]
                    priced = [x for x in priced if x[1] and x[1] >= 0.02]
                    underwater = basis is not None and s < basis
                    coll = s * 100
                    picks = []
                    no_safe = False
                    if basis is not None:
                        safe = next((x for x in priced if x[0]['strike'] >= basis), None)
                        if safe:
                            picks.append(('safe', safe))
                        else:
                            no_safe = True                 # nothing at or over the cost pays anything this week
                    bd = bands.get(sym)
                    cls = 'stock' if p['class'] == 'Stock' else 'fund'
                    if not rule.get('calls_above_basis') or not underwater:
                        cands = [x for x in priced if (x[3] or 0) <= 0.35 and x[1] * 100 / coll >= lo
                                 and (not rule.get('calls_above_basis') or basis is None or x[0]['strike'] >= basis)]
                        tgt = max(cands, key=lambda x: x[0]['strike']) if cands else \
                            min(priced, key=lambda x: abs((x[3] or 0) - 0.28), default=None)
                        if tgt and (not picks or tgt[0]['strike'] != picks[0][1][0]['strike']):
                            picks.append(('target', tgt))
                    # stretched above the upper band (not out of a quiet stretch): a closer strike for more premium
                    if bd and bd['side'] == 'above' and bd['kind'] != 'quiet':
                        near = [x for x in priced if x[3] and (not rule.get('calls_above_basis') or basis is None or x[0]['strike'] >= basis)]
                        bx = min(near, key=lambda x: abs(x[3] - BAND_DELTA), default=None)
                        if bx and all(bx[0]['strike'] != k[1][0]['strike'] for k in picks):
                            picks.append(('bands', bx))
                    below = None
                    if bd and bd['side'] == 'below':
                        a, b = tested(cls, 'C', 'below_up' if bd['uptrend'] else 'below_down')
                        below = f"below its lower band: calls sold there were assigned {a['assigned'] * 100:.0f}% of the time in testing, {b['assigned'] * 100:.0f}% in other weeks" \
                            if a and a['assigned'] > b['assigned'] + 0.02 else None
                    for kind, (o, prem, pk, delta, iv, bid, ask) in picks:
                        ret = prem * 100 / coll
                        why = []
                        if kind == 'safe':
                            why.append(f"at or above your ${basis:.2f} basis")
                        elif kind == 'bands':
                            why.append(f"above its upper band ({_px(bd['up'], 2)})" + (' after a run' if bd['kind'] == 'run' else '') + f": a closer strike, {delta:.2f} delta, for more premium")
                            a, b = tested(cls, 'C', 'above_run' if bd['kind'] == 'run' else 'above')
                            if a:
                                why.append(f"{BAND_DELTA:.2f}-delta calls sold there were assigned {a['assigned'] * 100:.0f}% of the time in testing, {b['assigned'] * 100:.0f}% in other weeks")
                        else:
                            why.append(f"{delta:.2f} delta" if delta else 'nearest to 0.28 delta')
                            if no_safe:
                                why.append(f"nothing bid at or above your ${basis:.2f} basis")
                        if ret < lo:
                            why.append(f"under the {rules['target_low']:g}% target")
                        lock = (o['strike'] - basis) * 100 * free if basis is not None and o['strike'] < basis else None
                        if lock is not None:
                            why.append(f"locks in ${-lock:,.0f} loss if called")
                        if rule.get('note') and kind == 'safe':
                            why.append(rule['note'])
                        if below and kind != 'bands':
                            why.append(below)
                        (band_rows if kind == 'bands' else calls).append(row(sym, 'C', o, fri, s, prem, pk, delta, iv, coll, free, '; '.join(why),
                                         {'pick': kind, 'basis': basis, 'locked_loss': lock, 'iv_note': iv,
                                          'band': _band(bd) if kind == 'bands' else None}))
            # longer calls and a collar for big holdings
            weight = p['value'] / stock_value
            if rule.get('long_dated') or weight >= 0.10:
                try:
                    exp = self._expiry_near(sym, 28, 50, today)
                    ch2 = self._chain(sym, exp) if exp else None
                except Exception:
                    ch2 = None
                if ch2:
                    ty = max((exp - today).days, 1) / 365.0
                    pc = [(o, *price_of(o, s, 'C', ty)) for o in ch2['calls'] if o['strike'] > s]
                    pc = [x for x in pc if x[1] and x[1] >= 0.05]
                    chosen = []
                    if basis is not None:
                        b1 = next((x for x in pc if x[0]['strike'] >= basis), None)
                        if b1:
                            chosen.append(('at basis', b1))
                    far = min(pc, key=lambda x: abs((x[3] or 0) - 0.18), default=None)
                    if far and all(far[0]['strike'] != c[1][0]['strike'] for c in chosen) and \
                            (basis is None or far[0]['strike'] >= basis or not rule.get('calls_above_basis')):
                        chosen.append(('higher strike', far))
                    n = max(free, 1)
                    for label, (o, prem, pk, delta, iv, bid, ask) in chosen:
                        longs.append(row(sym, 'C', o, exp, s, prem, pk, delta, iv, s * 100, n,
                                         f"{(exp - today).days}-day call, {label}; about {prem * 100 / (s * 100) / ((exp - today).days / 7) * 100:.2f}% a week",
                                         {'strategy': 'call', 'days': (exp - today).days}))
                    # collar: sell ~0.25 delta call, buy ~0.20 delta put, same expiry
                    if weight >= 0.10:
                        pp = [(o, *price_of(o, s, 'P', ty, buy=True)) for o in ch2['puts'] if o['strike'] < s]
                        put = min(pp, key=lambda x: abs((x[3] or 0) - 0.20), default=None)
                        cl = min([x for x in pc if basis is None or x[0]['strike'] >= basis or not rule.get('calls_above_basis')],
                                 key=lambda x: abs((x[3] or 0) - 0.25), default=None)
                        if put and cl:
                            net = cl[1] - put[1]
                            longs.append({'symbol': sym, 'strategy': 'collar', 'expiry': exp.isoformat(), 'days': (exp - today).days,
                                          'call_strike': cl[0]['strike'], 'put_strike': put[0]['strike'], 'call_premium': cl[1],
                                          'put_premium': put[1], 'net': net, 'contracts': n, 'credit': net * 100 * n,
                                          'premium_kind': 'quote' if cl[2] in ('quote', 'bid') and put[2] in ('quote', 'ask') else 'estimate',
                                          'floor': put[0]['strike'] / s - 1, 'cap': cl[0]['strike'] / s - 1, 'price': s,
                                          'reason': f"{weight * 100:.0f}% of your stock value. Protects below ${put[0]['strike']:g} "
                                                    f"({(put[0]['strike'] / s - 1) * 100:.0f}%) and caps at ${cl[0]['strike']:g} for "
                                                    f"{'a credit' if net >= 0 else 'a cost'} of ${abs(net) * 100 * n:,.0f}"})

        # ---- cash to secure puts: each idea is checked against one account's free cash ------------------------
        room = put_room(model, rules.get('margin_floor') or 0.0)

        def fund(strike, want, prefer=None):
            """(account, contracts) for a put at this strike: the preferred account if it can secure one, else the one
            with the most free cash, cut to the contracts its cash secures. (None, 0) when no account can."""
            need = strike * 100
            ok = [a for a in room if a['free'] >= need]
            if not ok:
                return None, 0
            a = next((x for x in ok if x['id'] == prefer), None) or max(ok, key=lambda x: x['free'])
            return a, min(want, int(a['free'] // need))

        # ---- cash-secured puts at support -------------------------------------------------------------------
        back_syms = {p['symbol'] for p in buyback or ()}
        watch = [s for s in dict.fromkeys(rules.get('watch') or []) if s not in back_syms]      # those get their own puts below
        for sym in watch:
            rule = sym_rules.get(sym, {})
            if rule.get('no_puts'):
                skips.append({'symbol': sym, 'side': 'put', 'reason': 'Your rule: no puts' + (f" ({rule['note']})" if rule.get('note') else '')})
                continue
            tch = tech(sym)
            if not tch:
                skips.append({'symbol': sym, 'side': 'put', 'reason': 'Not enough price history yet'})
                continue
            s = tch['px']
            er = earnings_inside(sym)
            levels = [(tch['sma50'], '50-day average'), (tch['sma200'], '200-day average'), (tch['lo20'], 'swing low'),
                      (tch['lo60'], '60-day swing low')]
            below = sorted([(v, n) for v, n in levels if v and v <= s * 1.001], key=lambda x: -x[0])
            near = below[0] if below else None
            new_low = s < tch['lo60']
            dipped = s <= tch['hi20'] * 0.95
            if er:
                skips.append({'symbol': sym, 'side': 'put', 'reason': f'Earnings {er.month}/{er.day} inside the contract: wait'})
                continue
            if tch['chg5'] >= 0.10:
                skips.append({'symbol': sym, 'side': 'put', 'reason': f"Up {tch['chg5'] * 100:.0f}% in 5 days: wait for a pullback"})
                continue
            if new_low and not (tch['sma200'] and tch['sma200'] < s and tch['sma200'] >= s * 0.92):
                skips.append({'symbol': sym, 'side': 'put', 'reason': 'New 60-day low with no support close underneath: falling knife'})
                continue
            if not near:
                skips.append({'symbol': sym, 'side': 'put', 'reason': 'No support level below the price'})
                continue
            at_support = dipped and near[0] >= s * 0.96 and tch['last3'] >= near[0] * 0.99
            try:
                ch = self._chain(sym, fri)
            except Exception as e:
                skips.append({'symbol': sym, 'side': 'put', 'reason': f'Chain unavailable ({str(e)[:40]})'})
                continue
            if not ch:
                skips.append({'symbol': sym, 'side': 'put', 'reason': f'No {fri.month}/{fri.day} weekly expiry'})
                continue
            bd = bands.get(sym)
            if bd and bd['side'] == 'below':
                # below the lower band: a closer put while the stock is over its 200-day average, none in a downtrend
                a, b = tested('stock', 'P', 'below_up' if bd['uptrend'] else 'below_down')
                if not bd['uptrend']:
                    skips.append({'symbol': sym, 'side': 'band put', 'reason': 'Below its lower band in a downtrend (under its 200-day average): no closer put'
                                  + (f"; puts sold there earned {(1 - a['earned'] / b['earned']) * 100:.0f}% less than in other weeks in testing" if a and b['earned'] > 0 and a['earned'] < b['earned'] else '')})
                else:
                    bp = [(o, *price_of(o, s, 'P', t_years)) for o in ch['puts'] if o['strike'] < s]
                    bp = [x for x in bp if x[1] and x[1] >= 0.02 and x[3]]
                    bx = min(bp, key=lambda x: abs(x[3] - BAND_DELTA), default=None)
                    acct = fund(bx[0]['strike'], 1)[0] if bx else None
                    if bx and acct:
                        o, prem, pk, delta, iv, bid, ask = bx
                        why = [f"below its lower band ({_px(bd['lo'], 2)})" + (' after a drop' if bd['kind'] == 'run' else '')
                               + f", over its 200-day average ({_px(bd['sma200'], 2)}): a closer strike, {delta:.2f} delta, for more premium"]
                        if a:
                            why.append(f"{BAND_DELTA:.2f}-delta puts sold there were assigned {a['assigned'] * 100:.0f}% of the time in testing, {b['assigned'] * 100:.0f}% in other weeks")
                        if iv:
                            why.append(f"IV {iv * 100:.0f}%")
                        band_rows.append(row(sym, 'P', o, fri, s, prem, pk, delta, iv, o['strike'] * 100, 1, '; '.join(why),
                                             {'pick': 'bands', 'band': _band(bd), 'account': acct['name'], 'account_id': acct['id']}))
                    elif bx:
                        skips.append({'symbol': sym, 'side': 'band put', 'reason': f"Below its lower band, but no account has room to secure the {bx[0]['strike']:g} put"})
            pp = [(o, *price_of(o, s, 'P', t_years)) for o in ch['puts'] if o['strike'] <= near[0] * 1.002]
            pp = [x for x in pp if x[1] and x[1] >= 0.02]
            if not pp:
                skips.append({'symbol': sym, 'side': 'put', 'reason': f"Nothing bid at or under the {near[1]} (${near[0]:.2f})"})
                continue
            hit = [x for x in pp if x[1] / x[0]['strike'] >= lo]
            o, prem, pk, delta, iv, bid, ask = max(hit or pp, key=lambda x: x[0]['strike'])
            acct = fund(o['strike'], 1)[0]
            if not acct:
                skips.append({'symbol': sym, 'side': 'put', 'reason': f"Not enough room to secure one: the {o['strike']:g} put needs ${o['strike'] * 100:,.0f}, "
                                                                      f"the most free in one account is ${max((a['free'] for a in room), default=0):,.0f}"})
                continue
            ret = prem / o['strike']
            why = [f"{near[1]} ${near[0]:.2f}" + (', dipped to it and held' if at_support else '')]
            if not hit:
                why.append(f"best at support is {ret * 100:.2f}%, under the {rules['target_low']:g}% target")
            if iv:
                why.append(f"IV {iv * 100:.0f}%")
            own = positions.get(sym)
            if own:
                why.append(f"you own {own['qty']:g}" + (f" @ ${own['avg_cost']:.2f}" if own.get('avg_cost') else ''))
            puts.append(row(sym, 'P', o, fri, s, prem, pk, delta, iv, o['strike'] * 100, 1, '; '.join(why),
                            {'setup': 'at support' if at_support else 'near support', 'support': near[0],
                             'support_name': near[1], 'meets_target': bool(hit), 'account': acct['name'], 'account_id': acct['id']}))
        puts.sort(key=lambda x: (x['setup'] != 'at support', not x['meets_target'], -(x['return_pct'] or 0)))

        # ---- getting called-away shares back (fin/buyback.py) ----------------------------------------------------
        # A put here is meant to be assigned: the highest strike the plan allows pays the most and is the likeliest to
        # bring the shares back; a strike at support is a cheaper way in; a 30-45 day put pays while waiting when the
        # price is far above the plan's limit. Inside a wash sale window, a put that expires after it is offered too.
        back = {}
        for plan in buyback or ():
            sym = plan['symbol']
            out = back[sym] = {'rows': [], 'note': None, 'short': None}
            tch = tech(sym)
            s = (quotes.get(sym) or {}).get('regularMarketPrice') or (tch or {}).get('px') or plan.get('price')
            if not s:
                out['note'] = 'No price for it yet. The puts show once one comes in.'
                continue
            want = plan['to_sell']
            if want <= 0:
                held = ', '.join(f"{o['strike']:g} put {o['expiry'][5:].replace('-', '/')}" for o in plan['puts_open'])
                out['note'] = f"Your open puts cover it ({held}). Nothing more to sell until they finish."
                continue
            cap = plan['cap']
            top = s if cap is None else min(cap, s)           # never in the money: the premium would be mostly the gap
            sold = plan.get('strike')
            limit = None if cap is None else f"your {_px(cap)} limit" if plan['mode'] == 'max' else f"the {_px(cap)} the shares went for"
            wash = plan.get('wash_until') if plan.get('loss') and (plan.get('wash_until') or '') >= today.isoformat() else None
            er = earnings_inside(sym)
            flags = []
            if er:
                flags.append(f"earnings {er.month}/{er.day} before Friday: more premium, and a bigger gap either way")
            if tch and s < tch['lo60']:
                flags.append('at a new 60-day low')

            def pitch(o, prem, pk, delta, iv, bid, ask, exp, kind, why):
                acct, n = fund(o['strike'], want, plan.get('account_id'))
                if not n:
                    out['short'] = max(out['short'] or 0, o['strike'] * 100)
                    return
                q = []
                if bid and ask and (ask - bid) / ((ask + bid) / 2) > 0.25:
                    q.append('wide bid/ask, start near the middle')
                if (o.get('openInterest') or 0) < 10:
                    q.append('few contracts open')
                if n < want:
                    q.append(f"{n} of {want} contracts: that is what {acct['name']} has room to secure")
                if wash and exp.isoformat() <= wash:
                    q.append(f"assigned by {wash[5:].replace('-', '/')}, it makes the ${plan['loss']:,.0f} loss a wash sale")
                net = o['strike'] - prem
                out['rows'].append(row(sym, 'P', o, exp, s, prem, pk, delta, iv, o['strike'] * 100, n, '; '.join([why] + q + flags),
                                       {'pick': kind, 'net': net, 'vs_sold': net / sold - 1 if sold else None,
                                        'days': (exp - today).days if kind in ('longer', 'after_wash') else None,
                                        'account': acct['name'], 'account_id': acct['id'], 'quality': q}))

            def later_put(lo_days, hi_days, after=None):
                try:
                    exp = self._expiry_near(sym, lo_days, hi_days, today, after)
                    ch2 = self._chain(sym, exp) if exp else None
                except Exception:
                    return None, None
                if not ch2:
                    return None, None
                ty = max((exp - today).days, 1) / 365.0
                lp = [(o, *price_of(o, s, 'P', ty)) for o in ch2['puts'] if o['strike'] <= top * 1.0005]
                lp = [x for x in lp if x[1] and x[1] >= 0.05]
                return exp, max(lp, key=lambda x: x[0]['strike'], default=None)

            try:
                ch = self._chain(sym, fri)
            except Exception as e:
                out['note'] = f'Chain unavailable ({str(e)[:40]}).'
                continue
            weekly = None
            if ch:
                pp = [(o, *price_of(o, s, 'P', t_years)) for o in ch['puts'] if o['strike'] <= top * 1.0005]
                pp = [x for x in pp if x[1] and x[1] >= 0.02]
                if pp:
                    weekly = max(pp, key=lambda x: x[0]['strike'])
                    under = 1 - weekly[0]['strike'] / s
                    pitch(*weekly, fri, 'closest', 'the strike nearest today’s price' if limit is None
                          else f"the highest strike at or under {limit}" + (f", {under * 100:.1f}% under today’s price" if under > 0.005 else ''))
                    levels = [(v, nm) for v, nm in [((tch or {}).get('sma50'), '50-day average'), ((tch or {}).get('sma200'), '200-day average'),
                                                    ((tch or {}).get('lo20'), 'swing low'), ((tch or {}).get('lo60'), '60-day swing low')]
                              if v and v <= min(top, s) * 1.001]
                    if levels:
                        lv, nm = max(levels, key=lambda x: x[0])
                        sup = max((x for x in pp if x[0]['strike'] <= lv * 1.002), key=lambda x: x[0]['strike'], default=None)
                        if sup and sup[0]['strike'] < weekly[0]['strike']:
                            pitch(*sup, fri, 'support', f"at the {nm} ({_px(lv, 2)}): a cheaper way back in")
                else:
                    out['note'] = f"Nothing bid at or under {limit or 'today’s price'} for {fri.month}/{fri.day}."
            else:
                out['note'] = f'No {fri.month}/{fri.day} weekly expiry.'
            # when the weekly pays little (the price is well above the limit), a month out pays more while waiting
            if weekly is None or weekly[1] * 100 / (weekly[0]['strike'] * 100) < lo / 2:
                exp, o = later_put(28, 50)
                if o:
                    pitch(*o, exp, 'longer', f"{(exp - today).days} days: pays more while waiting for a pullback to {_px(o[0]['strike'])}")
            # a put that can only be assigned after the wash sale window closes
            if wash:
                exp, o = later_put(1, 75, after=date.fromisoformat(wash))
                if o and not any(r['expiry'] == exp.isoformat() and r['strike'] == o[0]['strike'] for r in out['rows']):
                    pitch(*o, exp, 'after_wash', f"expires {exp.month}/{exp.day}, after the wash sale window closes on {wash[5:].replace('-', '/')}")
            if out['rows']:
                out['note'] = None
            elif out['short']:
                best = max((a['free'] for a in room), default=0)
                out['note'] = (f"Not enough room to secure a put: one contract needs ${out['short']:,.0f} and the most any account "
                               f"has free is ${best:,.0f} (cash, or a margin buffer over your alert line).")

        rolls = self.rolls(model, quotes, rules)

        # margin cushion and what a 10% move in the biggest holding does to it
        cushion = None
        if model.get('margin'):
            m = model['margin'][0]
            big = max(model['positions'], key=lambda p: p['value'], default=None)
            mrow = next((x for x in m['rows'] if big and x['symbol'] == big['symbol']), None)
            move = big['value'] * 0.10 * (1 - (mrow['pct'] if mrow else 0.25)) if big else None
            cushion = {'excess': m['excess'], 'equity': m['equity'], 'requirement': m['requirement'],
                       'symbol': big['symbol'] if big else None, 'ten_pct': move, 'confirmed': m['cash_confirmed']}
        if macro:
            labels = rules.get('macro_labels') or {}
            notes.append('News this week: ' + ', '.join(f"{labels.get(d, 'news')} {d[5:].replace('-', '/')}" for d in macro)
                         + '. Your rule says consider waiting.')
        if state not in ('REGULAR',):
            notes.append('Market is closed, so quotes are the last bid/ask or estimates from IV. Check your broker\'s mid before selling.')
        return {'generated': datetime.now().isoformat(timespec='seconds'), 'expiry': fri.isoformat(), 'market': state,
                'target': [rules['target_low'], rules['target_high']], 'calls': calls, 'puts': puts, 'long': longs,
                'skips': skips, 'notes': notes, 'cushion': cushion, 'macro': macro, 'buyback': back, 'rolls': rolls, 'cash': room,
                'bands': band_rows}
