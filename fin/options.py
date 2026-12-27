"""The weekly options menu: covered calls on 100-share lots and cash-secured puts at support, Monday-for-Friday by
default, plus 30-45 day calls and collars for the biggest holdings. Built from Yahoo's live chains (bid/ask/IV) and
the console's own positions, cost basis and price history. No AI: every pick follows the rules below, and the rules
are the owner's own (editable in Settings).

Premiums: 'bid' = what a buyer offers now (a sale counts nothing better), 'ask' = what a purchase costs. When the two are
close, their middle is a limit to try, never a price counted on. With the market closed and no quotes at all: 'estimate' =
Black-Scholes from the chain's IV, 'last' = the last trade. The time left in every one of these prices and deltas runs from
now to the close on the day the contract expires (years_left).
"""
import calendar
import math
import time
from datetime import datetime, timedelta, timezone

from .intraday import et_offset
from .market import close_minute, close_time, eastern, eastern_now, trading_day, week_end

MAX_DELTA = 0.30                                    # the highest delta of a pick for the weekly target
MIN_SALE = 0.05                                     # and the least it pays a share
OVER = 1.002                                        # and how far over the price its strike has to be
NO_QUOTE = 'No usable quote'
NO_COST = 'Your rule keeps its calls at or over your cost, and that cost isn\u2019t known'
SAME_DAY_LEFT = 150                                 # new same-day calls stop this many minutes before the close

DEFAULT_RULES = {
    'target_low': 1.0, 'target_high': 1.5,          # % return on collateral per week
    'watch': [],                                    # tickers you do not hold but want on the menu (Settings)
    'macro_dates': [],                              # FOMC / CPI / jobs days you add, YYYY-MM-DD
    'symbols': {},                                  # per-stock rules, e.g. {'MSTR': {'no_puts': True, 'note': '...'}}
}


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _unix(t):
    """Unix seconds of an Eastern wall-clock time."""
    naive = calendar.timegm(t.timetuple())
    return naive - et_offset(naive + 5 * 3600)


def sessions_left(now, exp):
    """Trading sessions from now (Eastern wall-clock time) to the close on exp, a day that closes early counting as a whole
    one, and never under a twentieth."""
    m = now.hour * 60 + now.minute + now.second / 60
    gone = min(max((m - 570) / (close_minute(now) - 570), 0.0), 1.0) if trading_day(now.date()) else 0.0
    return max(sum(trading_day(now.date() + timedelta(days=i)) for i in range((exp - now.date()).days + 1)) - gone, 0.05)


def years_left(exp, now):
    """The time left on a contract that expires on exp, in years of 365 days: from now (Eastern wall-clock time) to that
    day's close, and 0 from then on. now can be a day: the time it is, when that is today, else its close. The one clock
    for every price and delta read from an implied volatility."""
    if not isinstance(now, datetime):
        t = eastern_now().replace(tzinfo=None)
        now = t if t.date() == now else close_time(now)
    return max(_unix(close_time(exp)) - _unix(now), 0) / (365 * 86400)


def too_late(exp, now):
    """Whether a new call expiring on exp is past its cut-off: on that day from 1:30 PM Eastern, 10:30 AM when the market
    closes early. One rule for the menu and the bitcoin ladder."""
    return exp == now.date() and now.hour * 60 + now.minute >= close_minute(exp) - SAME_DAY_LEFT


def bs(s, k, t, iv, r, right):
    """Black-Scholes price and delta (delta as a positive number for both calls and puts). With no time left, what the
    contract finishes in the money and a delta of 1 or 0."""
    if s and k and t <= 0:
        worth = max(s - k if right == 'C' else k - s, 0.0)
        return worth, float(worth > 0)
    if not (s and k and iv and iv > 0):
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
    """(premium, kind, delta, iv, bid, ask). A sale needs a real bid and counts it; a purchase needs a real ask. A bid
    over the ask is no usable quote, and a contract with no time left is never one to sell. With no quotes at all while the market is closed it is estimated from the
    chain's at-the-money volatility: a far strike that seldom trades carries an implied volatility in the hundreds
    of percent, which would price it at dollars when it is worth pennies. iv is the chain's own; vol_of() is the one
    the delta and the estimate use."""
    bid, ask, last = opt.get('bid') or 0, opt.get('ask') or 0, opt.get('lastPrice') or 0
    iv = opt.get('impliedVolatility') or 0
    est, delta = bs(s, opt['strike'], tyrs, vol_of(opt), r, right)
    if tyrs <= 0 and not buy:
        return 0.0, 'expired', delta, iv, bid, ask
    if bid > ask > 0:
        return 0.0, NO_QUOTE, delta, iv, bid, ask
    if buy and ask > 0:
        return ask, 'ask', delta, iv, bid, ask
    if not buy and bid > 0:
        return bid, 'bid', delta, iv, bid, ask
    if bid > 0 or ask > 0 or opt.get('_live'):
        return 0.0, 'no ask' if buy else 'no bid', delta, iv, bid, ask
    if est is not None:
        return est, 'estimate', delta, iv, bid, ask
    return last, 'last', delta, iv, bid, ask


def chain_live(ch):
    """The chain was read in the last 20 minutes with the market open, and its share price is not an old one."""
    now, at = time.time(), ((ch or {}).get('quote') or {}).get('regularMarketTime')
    return bool(ch and ch.get('live')) and now - ch['at'] < 1200 and (not at or now - at < 1800)


def limit_to_try(opt):
    """The middle of a tight bid and ask, a limit to start from (None when the spread is wide or a side is missing)."""
    bid, ask = opt.get('bid') or 0, opt.get('ask') or 0
    mid = (bid + ask) / 2
    return round(mid, 4) if 0 < bid <= ask and ask - bid <= max(0.10, 0.25 * mid) else None


def target_pick(rows, floor):
    """The call to sell: of the strikes with a known delta of at most MAX_DELTA whose bid pays the floor, the highest one.
    rows: {strike, delta, bid}. None when nothing does."""
    return max((x for x in rows if x.get('delta') is not None and x['delta'] <= MAX_DELTA and (x['bid'] or 0) >= floor - 1e-9), key=lambda x: x['strike'], default=None)



def pays_floor(low, s, sessions):
    """The least a call has to pay a share: the weekly target (low, a fraction) on the share price for the sessions it
    is open, and 5 cents."""
    return max(MIN_SALE, low * s * sessions / 5)


def nothing_pays(rules, cost=None):
    return f"Nothing pays {rules['target_low']:g}% a week at {MAX_DELTA:.2f} delta or less." + (f" Your rule keeps strikes at or over your {_px(cost, 2)} cost." if cost is not None else '')


def iv_text(opt):
    """'IV 62%', with the volatility the delta was worked out at when the contract's own is out of line."""
    iv, use = opt.get('impliedVolatility') or 0, vol_of(opt)
    if not iv:
        return []
    return [f"IV {iv * 100:.0f}%" + (f", {use * 100:.0f}% used" if use and abs(use - iv) >= 0.005 else '')]


def allocate(model, sym, rule=None):
    """The calls each account can carry on a stock, for the menu and the bitcoin ladder. Lots never cross
    accounts: 60 shares in one and 60 in another cover nothing. Shares kept uncovered are counted over all the accounts
    (160 and 140 with 100 kept back is two calls, 60 and 40 left bare), and a contract limit counts every call open on the
    stock. When those leave fewer calls than there are lots, the account with the most bare shares gets them first; with
    calls only over your cost, the lowest cost does, and one whose cost isn't known comes last.
    One row an account: its shares and average cost, the expiry of each call open in it (open), the calls it can sell now
    (free), and how many it could carry with none open (lots)."""
    rule = rule or {}
    pos = next((p for p in model['positions'] if p['symbol'] == sym), None) or {}
    accts = {a['id']: a for a in model['accounts'] if a.get('kind') != 'crypto'}
    rows = []
    for x in pos.get('accounts') or ():
        a = accts.get(x['id'])
        if not a:
            continue
        open_ = []
        for o in a.get('options') or ():
            if o.get('status') == 'open' and o['qty'] < 0 and o['right'] == 'C' and o.get('underlying') == sym:
                open_ += [o['expiry']] * int(round(-o['qty']))
        rows.append({'id': a['id'], 'name': a['name'], 'qty': x['qty'], 'open': sorted(open_),
                     'cost': x['avg_cost'] if 'avg_cost' in x else pos.get('avg_cost')})
    whole = lambda q: int(q / 100 + 1e-9)
    keep, cap, above = rule.get('keep_uncovered') or 0, rule.get('max_contracts'), bool(rule.get('calls_above_basis'))

    def most(bare, taken):
        """How many more calls the stock can carry: the lots in its bare shares, those left after the ones kept, the limit."""
        n = min(sum(whole(b) for b in bare), whole(max(sum(bare) - keep, 0.0)))
        return n if cap is None else min(n, max(0, int(cap) - taken))
    bare = {r['id']: max(r['qty'] - 100 * len(r['open']), 0.0) for r in rows}
    left = most(bare.values(), sum(len(r['open']) for r in rows))
    for r in sorted(rows, key=lambda r: ((r['cost'] is None, r['cost'] or 0) if above else (), -bare[r['id']])):
        r['free'] = min(whole(bare[r['id']]), left)
        left -= r['free']
    # with none open: the ones it can sell now and the lots under its open calls, as far as the rules allow that many
    left = max(most([r['qty'] for r in rows], 0) - sum(r['free'] for r in rows), 0)
    for r in rows:
        under = min(len(r['open']), whole(r['qty']) - r['free'], left)
        r['lots'] = r['free'] + under
        left -= under
    return sorted(rows, key=lambda r: (-r['free'], -r['qty']))


def assigned_loss(cost, strike, bid, n):
    """What n calls under the shares' cost lose if they are assigned, after the premium."""
    return 100 * n * max(cost - strike - (bid or 0), 0) if cost is not None else 0.0


def put_room(model, floor=0.0):
    """What each account has free to secure a short put. The broker sets aside the strike times 100 until the put ends
    (Robinhood: enough money "to buy the underlying stock at the contract's strike price").
    - A cash account or IRA: its cash, less the cash already holding open puts.
    - A margin account: its margin buffer (what it holds over maintenance), less `floor` (the margin alert line), since
      Basis's margin estimate already counts each open put at its full strike. A margin loan doesn't stop a put there:
      the buffer is the limit.
    A margin account whose buffer isn't known gets no put. Either way the buying power from the last sync caps it. Crypto
    accounts can't sell options."""
    excess = {}
    for mg in model.get('margin') or ():
        aid = mg.get('account_id')
        if aid is None:
            ids = [a['id'] for a in model['accounts'] if a['name'] == mg['account']]
            if len(ids) != 1:
                continue
            aid = ids[0]
        excess[aid] = mg['excess']
    out = []
    for a in model['accounts']:
        if a.get('kind') == 'crypto':
            continue
        held = sum(o['strike'] * 100 * -o['qty'] for o in a.get('options') or ()
                   if o['qty'] < 0 and o['right'] == 'P' and o.get('status') == 'open')
        bb = a.get('broker_balance') or {}
        cash = bb['cash'] if bb.get('cash') is not None else a['cash']
        ex = excess.get(a['id']) if a.get('is_margin') else None
        unknown = bool(a.get('is_margin')) and ex is None and model.get('margin_on', True)      # margin off: its cash alone
        free = 0.0 if unknown else (ex - floor) if ex is not None else cash - held
        if bb.get('buying_power') is not None:
            free = min(free, bb['buying_power'])
        out.append({'id': a['id'], 'name': a['name'], 'kind': a.get('kind'), 'margin': bool(a.get('is_margin')),
                    'cash': round(cash, 2), 'held': round(held, 2), 'buffer': ex, 'floor': floor if ex is not None else None,
                    'free': round(max(free, 0.0), 2), 'from': 'broker' if bb else 'history'})
    return out


def target_friday(now=None):
    """The last trading session of this week, when weekly options expire: Friday, or Thursday when Friday is a holiday.
    After its close, next week's."""
    n = now or eastern_now()
    end = week_end(n.date())
    if n.date() > end or n.date() == end and n.hour * 60 + n.minute >= close_minute(end):
        end = week_end(n.date() + timedelta(days=7 - n.weekday()))
    return end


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
        """Give each contract its side's at-the-money implied volatility (the median within 10% of the price) and whether
        the market was open when the chain was read."""
        q = (ch or {}).get('quote') or {}
        px, live = q.get('regularMarketPrice'), q.get('marketState') == 'REGULAR'
        if ch:
            ch['live'], ch['at'] = live, time.time()
        for side in ('calls', 'puts'):
            ivs = sorted(o['impliedVolatility'] for o in (ch or {}).get(side) or ()
                         if px and o.get('impliedVolatility') and 0.05 < o['impliedVolatility'] < 3 and abs(o['strike'] / px - 1) <= 0.10)
            for o in (ch or {}).get(side) or ():
                o['_atm'], o['_live'] = ivs[len(ivs) // 2] if ivs else None, live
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

    def build(self, model, quotes, prices, rules=None):
        rules = {**DEFAULT_RULES, **(rules or {})}
        sym_rules = {**DEFAULT_RULES['symbols'], **(rules.get('symbols') or {})}
        now = eastern_now().replace(tzinfo=None)
        today, fri = now.date(), target_friday(now)
        t_years = years_left(fri, now)
        r = ((quotes.get('^IRX') or {}).get('regularMarketPrice') or 4.0) / 100
        lo, hi = rules['target_low'] / 100, rules['target_high'] / 100
        state = (quotes.get('VOO') or {}).get('marketState') or 'CLOSED'
        macro = [d for d in rules.get('macro_dates') or [] if today.isoformat() <= d <= fri.isoformat()]

        positions = {p['symbol']: p for p in model['positions']}
        calls, puts, longs, skips, notes = [], [], [], [], []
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
            d = eastern(ts).date()
            return d if today <= d <= fri else None

        def price_of(opt, s, right, tyrs, buy=False):
            return _price_of(opt, s, right, tyrs, r, buy)

        def row(sym, right, opt, exp, s, prem, kind, delta, iv, collateral, contracts, reason, extra=None):
            ret = prem * 100 / collateral if collateral else None
            days = max((exp - today).days, 1)
            return {'symbol': sym, 'right': right, 'strike': opt['strike'], 'expiry': exp.isoformat(), 'premium': prem,
                    'premium_kind': kind, 'bid': opt.get('bid'), 'ask': opt.get('ask'), 'limit': limit_to_try(opt), 'delta': delta,
                    'iv': iv, 'vol': vol_of(opt),                           # the chain's own volatility, and the one used
                    'contracts': contracts, 'credit': prem * 100 * contracts, 'collateral': collateral * 1.0,
                    'return_pct': ret, 'week': (ret / max(days / 7.0, 1.0)) if ret is not None else None, 'distance': opt['strike'] / s - 1, 'reason': reason, 'price': s,
                    'oi': opt.get('openInterest'), 'contract': opt.get('contractSymbol'), **(extra or {})}

        # ---- covered calls: each account's own lots, since the cost of the shares differs by account ------------------
        sessions = sessions_left(now, fri)
        for sym, p in sorted(positions.items(), key=lambda kv: -kv[1]['value']):
            if p['qty'] < 100 or p['class'] == 'Crypto':
                continue
            rule = sym_rules.get(sym, {})
            held = allocate(model, sym, rule)
            able = [a for a in held if a['free'] > 0]
            skip = lambda reason, a=None, wait=False: skips.append({'symbol': sym, 'side': 'call', 'wait': wait,
                                                                    'reason': reason + (f" ({a['name']})" if a and len(able) > 1 else '')})
            if not able:
                skip('No account holds 100 shares of it' if all(a['qty'] < 100 for a in held) else 'All eligible shares already covered or held back')
                continue
            above = bool(rule.get('calls_above_basis'))
            for a in [a for a in able if above and a['cost'] is None]:
                skip(NO_COST, a)
            able = [a for a in able if not above or a['cost'] is not None]
            if not able:
                continue
            tch = tech(sym)
            s = (quotes.get(sym) or {}).get('regularMarketPrice') or (tch or {}).get('px')
            if not s:
                skip('No price for it yet')
                continue
            whose = lambda a: {'account': a['name'], 'account_id': a['id'], 'split': len(held) > 1, 'basis': a['cost']}
            try:
                ch = self._chain(sym, fri)
            except Exception as e:
                skip(f'Chain unavailable ({str(e)[:40]})')
                continue
            er = earnings_inside(sym)
            if not ch:
                skip(f'No {fri.month}/{fri.day} weekly expiry')
            elif too_late(fri, now):
                skip(f"Too late for a new call expiring today: they stop at {'10:30 AM' if close_minute(fri) < 960 else '1:30 PM'} Eastern")
            elif er:
                skip(f'Earnings {er.month}/{er.day} inside the contract: wait', wait=True)
            elif tch and tch['chg5'] <= -0.08:
                skip(f"Down {tch['chg5'] * -100:.0f}% in 5 days: wait for a rebound, don't sell the bounce for pennies", wait=True)
            else:
                priced = [(o, *price_of(o, s, 'C', t_years)) for o in ch['calls'] if o['strike'] > s * 0.995]
                priced = [x for x in priced if x[1] and x[1] >= 0.02]
                coll, floor = s * 100, pays_floor(lo, s, sessions)
                for a in able:
                    basis, free = a['cost'], a['free']
                    ok = [x for x in priced if not above or x[0]['strike'] >= basis]
                    picks = []
                    safe = next((x for x in ok if x[0]['strike'] >= basis), None) if basis is not None else None
                    if safe:
                        picks.append(('safe', safe))
                    tgt = target_pick([{'strike': x[0]['strike'], 'bid': x[1], 'delta': x[3], 'x': x} for x in ok if x[0]['strike'] > s * OVER], floor)
                    if tgt and (not safe or tgt['strike'] != safe[0]['strike']):
                        picks.append(('target', tgt['x']))
                    elif not tgt:
                        skip(nothing_pays(rules, basis if above else None), a)
                    for kind, (o, prem, pk, delta, iv, bid, ask) in picks:
                        why = [f"Delta {delta:.2f}"] if delta is not None and kind != 'safe' else []
                        if kind == 'safe':
                            why.append(f"at or above your ${basis:.2f} basis")
                        elif basis is not None and not safe:
                            why.append(f"nothing bid at or above your ${basis:.2f} basis")
                        if prem < floor - 1e-9:
                            why.append(f"under the {rules['target_low']:g}% target")
                        lose = assigned_loss(basis, o['strike'], prem, free)
                        if lose > 0:
                            why.append(f"Loss if assigned at this premium: ${lose:,.0f}")
                        if rule.get('note') and kind == 'safe':
                            why.append(rule['note'])
                        calls.append(row(sym, 'C', o, fri, s, prem, pk, delta, iv, coll, free, '; '.join(why),
                                         {'pick': kind, 'target': bool(tgt) and o['strike'] == tgt['strike'], 'loss': round(lose, 2), **whose(a)}))
            # longer calls and a collar for big holdings
            weight = p['value'] / stock_value
            if rule.get('long_dated') or weight >= 0.10:
                try:
                    exp = self._expiry_near(sym, 28, 50, today)
                    ch2 = self._chain(sym, exp) if exp else None
                except Exception:
                    ch2 = None
                for a in able if ch2 else ():
                    basis, n = a['cost'], a['free']
                    ty = years_left(exp, now)
                    pc = [(o, *price_of(o, s, 'C', ty)) for o in ch2['calls'] if o['strike'] > s and (not above or o['strike'] >= basis)]
                    pc = [x for x in pc if x[1] and x[1] >= 0.05]
                    chosen = []
                    if basis is not None:
                        b1 = next((x for x in pc if x[0]['strike'] >= basis), None)
                        if b1:
                            chosen.append(('at basis', b1))
                    far = min(pc, key=lambda x: abs((x[3] or 0) - 0.18), default=None)
                    if far and all(far[0]['strike'] != c[1][0]['strike'] for c in chosen):
                        chosen.append(('higher strike', far))
                    for label, (o, prem, pk, delta, iv, bid, ask) in chosen:
                        lose = assigned_loss(basis, o['strike'], prem, n)
                        longs.append(row(sym, 'C', o, exp, s, prem, pk, delta, iv, s * 100, n,
                                         f"{(exp - today).days}-day call, {label}; about {prem * 100 / (s * 100) / ((exp - today).days / 7) * 100:.2f}% a week"
                                         + (f"; Loss if assigned at this premium: ${lose:,.0f}" if lose > 0 else ''),
                                         {'strategy': 'call', 'days': (exp - today).days, 'loss': round(lose, 2), **whose(a)}))
                    # collar: sell ~0.25 delta call, buy ~0.20 delta put, same expiry
                    if weight >= 0.10:
                        pp = [(o, *price_of(o, s, 'P', ty, buy=True)) for o in ch2['puts'] if o['strike'] < s]
                        put = min((x for x in pp if x[1]), key=lambda x: abs((x[3] or 0) - 0.20), default=None)
                        cl = min(pc, key=lambda x: abs((x[3] or 0) - 0.25), default=None)
                        if put and cl:
                            net = cl[1] - put[1]
                            lose = assigned_loss(basis, cl[0]['strike'], net, n)
                            longs.append({'symbol': sym, 'strategy': 'collar', 'expiry': exp.isoformat(), 'days': (exp - today).days,
                                          'call_strike': cl[0]['strike'], 'put_strike': put[0]['strike'], 'call_premium': cl[1],
                                          'put_premium': put[1], 'net': net, 'contracts': n, 'credit': net * 100 * n,
                                          'premium_kind': 'quote' if cl[2] == 'bid' and put[2] == 'ask' else 'estimate',
                                          'floor': put[0]['strike'] / s - 1, 'cap': cl[0]['strike'] / s - 1, 'price': s, 'loss': round(lose, 2), **whose(a),
                                          'reason': f"{weight * 100:.0f}% of your stock value. Protects below ${put[0]['strike']:g} "
                                                    f"({(put[0]['strike'] / s - 1) * 100:.0f}%) and caps at ${cl[0]['strike']:g} for "
                                                    f"{'a credit' if net >= 0 else 'a cost'} of ${abs(net) * 100 * n:,.0f}"
                                                    + (f". Loss if assigned at this premium: ${lose:,.0f}" if lose > 0 else '')})

        # ---- cash to secure puts: each idea is checked against one account's free cash ------------------------
        room = put_room(model, rules.get('margin_floor') or 0.0)

        def fund(strike):
            """The account with the most free cash, when it secures one put at this strike, else None."""
            return max((a for a in room if a['free'] >= strike * 100), key=lambda x: x['free'], default=None)

        # ---- cash-secured puts at support -------------------------------------------------------------------
        watch = list(dict.fromkeys(rules.get('watch') or []))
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
            pp = [(o, *price_of(o, s, 'P', t_years)) for o in ch['puts'] if o['strike'] <= near[0] * 1.002]
            pp = [x for x in pp if x[1] and x[1] >= 0.02]
            if not pp:
                skips.append({'symbol': sym, 'side': 'put', 'reason': f"Nothing bid at or under the {near[1]} (${near[0]:.2f})"})
                continue
            hit = [x for x in pp if x[1] / x[0]['strike'] >= lo]
            o, prem, pk, delta, iv, bid, ask = max(hit or pp, key=lambda x: x[0]['strike'])
            acct = fund(o['strike'])
            if not acct:
                skips.append({'symbol': sym, 'side': 'put', 'reason': f"Not enough room to secure one: the {o['strike']:g} put needs ${o['strike'] * 100:,.0f}, "
                                                                      f"the most free in one account is ${max((a['free'] for a in room), default=0):,.0f}"})
                continue
            ret = prem / o['strike']
            why = [f"{near[1]} ${near[0]:.2f}" + (', dipped to it and held' if at_support else '')]
            if not hit:
                why.append(f"best at support is {ret * 100:.2f}%, under the {rules['target_low']:g}% target")
            why += iv_text(o)
            own = positions.get(sym)
            if own:
                why.append(f"you own {own['qty']:g}" + (f" @ ${own['avg_cost']:.2f}" if own.get('avg_cost') else ''))
            puts.append(row(sym, 'P', o, fri, s, prem, pk, delta, iv, o['strike'] * 100, 1, '; '.join(why),
                            {'setup': 'at support' if at_support else 'near support', 'support': near[0],
                             'support_name': near[1], 'meets_target': bool(hit), 'account': acct['name'], 'account_id': acct['id']}))
        puts.sort(key=lambda x: (x['setup'] != 'at support', not x['meets_target'], -(x['return_pct'] or 0)))

        # margin cushion and what a 10% move in that account's biggest holding does to it, at the account's own rates
        cushion = None
        if model.get('margin'):
            m = model['margin'][0]
            big = max((x for x in m['rows'] if x.get('pct') is not None and x.get('why') != 'long option'), key=lambda x: x['value'] or 0, default=None)
            move = (big['value'] or 0) * 0.10 * (1 - big['pct']) if big else None
            cushion = {'account_id': m.get('account_id'), 'account': m.get('account'), 'excess': m['excess'], 'equity': m['equity'], 'requirement': m['requirement'],
                       'symbol': big['symbol'] if big else None, 'ten_pct': move, 'confirmed': m['cash_confirmed']}
        if macro:
            labels = rules.get('macro_labels') or {}
            notes.append('News this week: ' + ', '.join(f"{labels.get(d, 'news')} {d[5:].replace('-', '/')}" for d in macro)
                         + '. Your rule says consider waiting.')
        if state not in ('REGULAR',):
            notes.append('Market is closed, so quotes are the last bid/ask or estimates from IV. Check the bid with your broker before selling.')
        return {'generated': datetime.now().isoformat(timespec='seconds'), 'expiry': fri.isoformat(), 'market': state,
                'target': [rules['target_low'], rules['target_high']], 'calls': calls, 'puts': puts, 'long': longs,
                'skips': skips, 'notes': notes, 'cushion': cushion, 'macro': macro, 'cash': room}
