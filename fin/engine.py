"""Replays one account's events into holdings, cost basis, cash, options, income and cash flows.

Cost basis is FIFO by lot (Robinhood's default for realized gains). Options are tracked per contract with the net cash
paid to open (positive for long, negative for short, so a short call sold for $117.95 has cost -117.95). In the daily
history an open option is carried at that cost, which means selling premium shows no gain until the contract closes or
expires; today's view marks open contracts at live quotes instead.

Anything the files cannot explain (shares sold that were never bought, contracts closed that were never opened) is
collected in result['gaps'] so the app can ask for an older export or an opening position instead of guessing.
"""
from collections import defaultdict
from datetime import date

EPS = 1e-6
WALLET_EPS = 1e-10  # one satoshi is 1e-8 BTC. Keep the usual tolerance for brokerage positions.


def anniversary(bought):
    try:
        return bought.replace(year=bought.year + 1)
    except ValueError:                                      # February 29
        return date(bought.year + 1, 2, 28)


def _sort_key(ev):
    # oldest first; inside a day the export lists newest first, so a larger file position is earlier
    # The stock leg consumes the premium. Untimed assignment notices follow that leg in either CSV order.
    notice = not ev.get('ts') and ev['kind'] == 'option_close' and ev.get('sub') in ('assigned', 'exercised')
    return (ev['date'], ev.get('import_id', 0), notice, -ev.get('pos', 0))


def _capital_returns(events):
    """Net corrections before reducing basis. The owner at the start of the ex-date gets the payment."""
    payments = defaultdict(list)
    for e in sorted((e for e in events if e.get('sub') == 'return_of_capital' and e['kind'] == 'income'), key=_sort_key):
        amount = e.get('amount') or 0
        rows = payments[e['symbol']]
        if amount > 0:
            rows.append(dict(e, kind='roc_basis', paid=e['date'], date=e.get('ex_date') or e.get('record_date') or e['date'],
                             import_id=-.5))                 # after a market split, before trades
        elif amount < 0:
            # Some reversals give only the symbol and the amount. Prefer an exact payment, most recent first.
            candidates = [r for r in reversed(rows) if r['amount'] > 0 and
                          all(not e.get(k) or r.get(k) == e[k] for k in ('record_date', 'pay_date'))]
            for r in sorted(candidates, key=lambda r: abs(r['amount'] + amount) > .005):
                take = min(-amount, r['amount'])
                r['amount'] -= take
                amount += take
                if amount >= -EPS:
                    break
    return [r for rows in payments.values() for r in rows if r['amount'] > EPS]


def closes(rows):
    """An account's closed options with the lots of one close put together again: taxes need the lots, a count of trades
    or a win rate doesn't."""
    out, at = [], {}
    for r in rows or ():
        k = r.get('close')
        if k is None or k not in at:
            at[k] = len(out)
            out.append(dict(r))
            continue
        x = out[at[k]]
        for f in ('qty', 'pnl', 'premium'):
            x[f] = (x[f] or 0) + (r[f] or 0)
        x['opened'] = min(x['opened'], r['opened'])
    return out


class Replay:
    def __init__(self, account, opening=None, opening_cash=0.0, basis=None, price_on=None):
        """opening: list of {symbol, qty, cost (or None), date}; basis: {(symbol, date): cost_total} for transfers in,
        or a list of lots [{date, qty, cost}] carried from the account they left (original buy dates and cost);
        price_on(symbol, iso_date) -> close or None, used to value transfers in."""
        self.account = account
        self.price_on = price_on or (lambda s, d: None)
        self.basis = basis or {}
        self.lots = defaultdict(list)          # symbol -> [ {date, qty, cost, known, src} ]
        self.names = {}
        self.opts = {}                         # key -> {opt, qty, cost, opened}
        self.cash = float(opening_cash or 0)
        self.realized = []                     # stock sales
        self.opt_realized = []                 # option closes
        self.opt_cash = []                     # money from selling contracts and buying them back (fin/week.py)
        self.income = []                       # dividends, interest, lending, bonus
        self.expenses = []                     # margin interest, fees
        self.flows = []                        # money and securities in/out of the account
        self.trades = []                       # every buy/sell for the statement log per symbol
        self.moved_out = []                    # shares transferred out, with the lots they took (date, qty, cost)
        self.gaps = {'shares': defaultdict(lambda: {'qty': 0.0, 'first': None, 'evidence': []}),
                     'options': [], 'unknown_codes': defaultdict(int), 'basis_estimated': []}
        self.snapshots = []                    # (date, holdings{sym: qty}, cash, option_cost, flow, long contracts)
        self._day_flow = 0.0
        self._assigned = {}
        self._opening_lots = [(o['symbol'], float(o['qty'])) for o in opening or [] if o.get('qty')]
        self._opening_rows = [o for o in opening or [] if o.get('qty')]
        for o in opening or []:
            if o.get('qty'):
                self.lots[o['symbol']].append({'date': o.get('date'), 'qty': float(o['qty']),
                                               'cost': None if o.get('cost') is None else float(o['cost']),
                                               'known': o.get('cost') is not None, 'src': 'opening'})

    # ---- stocks -------------------------------------------------------------------------------------------------
    @staticmethod
    def _quantity_eps(lots):
        return WALLET_EPS if any(l.get('wallet') for l in lots) else EPS

    def held(self, sym):
        return sum(l['qty'] for l in self.lots.get(sym, ()))

    def _add_lot(self, sym, d, qty, cost, known=True, src='buy', buy_id=None, route=(), wallet=False):
        lot = {'date': d, 'qty': qty, 'cost': cost, 'known': known, 'src': src, 'buy_id': buy_id}
        if wallet:
            lot['wallet'] = True
        if route:
            lot['route'] = route
        self.lots[sym].append(lot)

    def _remove(self, sym, d, qty, proceeds, kind, wallet=False):
        """FIFO out. Returns (cost_removed, known, short_by)."""
        lots, left, cost, known, gains = self.lots[sym], qty, 0.0, True, []
        eps = WALLET_EPS if wallet else EPS
        while left > eps and lots:
            lot = lots[0]
            take = min(left, lot['qty'])
            part = (lot['cost'] or 0) * take / lot['qty'] if lot['qty'] else 0
            priced = lot['cost'] is not None and lot['known']
            known = known and priced
            gains.append((lot['date'], take, part, priced, lot.get('buy_id'), lot.get('route', ())))
            lot['qty'] -= take
            if lot['cost'] is not None:
                lot['cost'] -= part
            cost += part
            left -= take
            if lot.get('wallet'):
                lot['qty'] = round(lot['qty'], 8)
            if lot['qty'] <= (WALLET_EPS if lot.get('wallet') else EPS):
                lots.pop(0)
        self._last_out = gains
        if kind == 'sale':
            for ld, q, c, k, buy_id, route in gains:
                share = proceeds * q / qty if proceeds is not None and qty else None
                long_term = bool(ld and d and date.fromisoformat(d) > anniversary(date.fromisoformat(ld)))
                self.realized.append({'date': d, 'symbol': sym, 'qty': q, 'proceeds': share, 'cost': c if k else None,
                                      'gain': share - c if k and share is not None else None, 'long_term': long_term, 'acquired': ld,
                                      'buy_id': buy_id, 'sale_index': len(self.trades)})
                if route:
                    self.realized[-1]['route'] = route
            if left > EPS:
                share = proceeds * left / qty if proceeds is not None and qty else None
                self.realized.append({'date': d, 'symbol': sym, 'qty': left, 'proceeds': share, 'cost': None,
                                      'gain': None, 'long_term': None, 'acquired': None})
        return cost, known, max(left, 0.0)

    def _gap(self, sym, d, qty, why):
        g = self.gaps['shares'][sym]
        qty = round(qty, 4)
        g['qty'] = max(g['qty'], qty) if why == 'dividend' else g['qty'] + qty
        g['first'] = min(g['first'] or d, d)
        if len(g['evidence']) < 6:
            g['evidence'].append({'date': d, 'qty': round(qty, 6), 'why': why})

    # ---- options ------------------------------------------------------------------------------------------------
    def _opt_trade(self, ev, record=True):
        opt, n, amt = ev['option'], ev['qty'] or 0, ev['amount'] or 0.0
        signed = n if ev['side'] == 'buy' else -n
        pos = self.opts.get(opt['key'])
        if n <= EPS:
            return
        if record and not ev.get('missing_fx') and (signed < 0 and (pos is None or pos['qty'] < EPS) or
                       signed > 0 and (pos and pos['qty'] < -EPS or ev['code'] == 'BTC')):
            self.opt_cash.append({'date': ev['date'], 'amount': amt, 'underlying': opt['underlying'], 'right': opt['right'],
                                  'key': opt['key'], 'qty': n, 'how': 'sold' if signed < 0 else 'bought back'})
        if pos is None or abs(pos['qty']) < EPS or (pos['qty'] > 0) == (signed > 0):
            if pos is None or abs(pos['qty']) < EPS:
                pos = self.opts[opt['key']] = {'opt': opt, 'qty': 0.0, 'cost': 0.0, 'opened': ev['date']}
            if ev['code'] in ('BTC', 'STC'):
                # closing something the files never opened
                self.gaps['options'].append({'date': ev['date'], 'contract': opt['key'], 'code': ev['code'], 'qty': n,
                                             'amount': amt})
                self.opt_realized.append({'date': ev['date'], 'key': opt['key'], 'underlying': opt['underlying'],
                                          'qty': n, 'pnl': amt, 'premium': amt if amt > 0 else 0,
                                          'how': 'closed (opened before your files)', 'known': False, 'short': ev['code'] == 'BTC'})
                if abs(pos['qty']) < EPS:
                    del self.opts[opt['key']]
                return
            pos['qty'] += signed
            pos['cost'] += -amt
            pos.setdefault('lots', []).append({'date': ev['date'], 'ts': ev.get('ts'), 'qty': n, 'amount': abs(amt), 'cost': -amt})
            if ev.get('missing_fx'):
                pos['lots'][-1]['missing_fx'] = ev['missing_fx']
            return
        closed = min(n, abs(pos['qty']))
        proceeds = None if ev.get('missing_fx') else amt * closed / n
        self._opt_close(opt['key'], closed, proceeds, ev['date'], 'bought back' if ev['side'] == 'buy' else 'sold')
        if n - closed > EPS:
            # A fill can cross zero. An explicit close beyond the lots on file
            # is instead reported as missing its opening trade.
            rest = dict(ev, qty=n - closed, amount=amt * (n - closed) / n)
            self._opt_trade(rest, record=False)

    def _assignment_premium(self, e):
        """Find the contract behind an assignment/exercise trade, close it into the stock, return its signed cost."""
        sym, px, n = e['symbol'], e['price'], (e['qty'] or 0) / 100.0
        rights = ('P', 'C') if e['side'] == 'buy' else ('C', 'P')     # (short leg, long leg)
        best = None
        for key, p in self.opts.items():
            o = p['opt']
            if o['underlying'].rstrip('0123456789') != sym or px is None or abs(o['strike'] - px) > 0.005:
                continue
            want = rights[0] if p['qty'] < 0 else rights[1]
            if o['right'] != want or e.get('assigned_key') and key != e['assigned_key']:
                continue
            if best is None or o['expiry'] < best[1]['opt']['expiry']:
                best = (key, p)
        if not best:
            return 0.0
        key, p = best
        take = min(n, abs(p['qty']))
        part = self._option_lots(key, take, 0.0, e['date'], e['sub'] + ' (in stock basis)', True)
        self._assigned[key] = self._assigned.get(key, 0) + take
        return part

    def _opt_close(self, key, n, amt, d, how):
        if how in ('assigned', 'exercised') and self._assigned.get(key, 0) > EPS:
            used = min(n, self._assigned[key])
            self._assigned[key] -= used
            n -= used
            if n <= EPS:
                return
        pos = self.opts.get(key)
        if not pos or abs(pos['qty']) < EPS:
            if how not in ('bought back', 'sold', 'pending'):
                self.gaps['options'].append({'date': d, 'contract': key, 'code': how, 'qty': n, 'amount': amt})
            return
        self._option_lots(key, min(n, abs(pos['qty'])), amt, d, how)

    def _option_lots(self, key, n, amount, d, how, to_basis=False):
        """Close FIFO. Cash for a fill is split across lots by contract count.
        Assignment and exercise pass the same signed cost into the stock."""
        pos = self.opts[key]
        short = pos['qty'] < 0
        left, cost, start = n, 0.0, len(self.opt_realized)
        while left > EPS and pos['lots']:
            lot = pos['lots'][0]
            q = min(left, lot['qty'])
            part = lot['cost'] * q / lot['qty']
            row = {'date': d, 'key': key, 'underlying': pos['opt']['underlying'], 'qty': q,
                   'pnl': (amount * q / n - part) if amount is not None and not lot.get('missing_fx') else 0.0,
                   'premium': -part if short else 0, 'how': how, 'known': amount is not None and not lot.get('missing_fx'),
                   'short': short, 'opened': lot['date'], 'right': pos['opt']['right'], 'close': start}      # one close, one number
            if to_basis:
                row.update(to_basis=True, strike=pos['opt']['strike'], expiry=pos['opt']['expiry'])
            if how != 'pending':
                self.opt_realized.append(row)
            left -= q
            cost += part
            lot['qty'] -= q
            lot['cost'] -= part
            lot['amount'] = abs(lot['cost'])
            if lot['qty'] < EPS:
                pos['lots'].pop(0)
        pos['cost'] -= cost
        pos['qty'] += n if short else -n
        if pos['lots']:
            pos['opened'] = pos['lots'][0]['date']
        else:
            del self.opts[key]
        return cost

    def option_cost(self):
        return sum(p['cost'] for p in self.opts.values())

    # ---- replay -------------------------------------------------------------------------------------------------
    def run(self, events, splits=None):
        events = [e for e in events if e and e.get('date')]
        if splits:
            # Yahoo's split history, applied where the broker did not report the split itself (Robinhood through
            # SnapTrade reports none; Robinhood CSVs and Fidelity do)
            explicit = defaultdict(list)
            for e in events:
                if e['kind'] in ('split', 'split_units'):
                    explicit[e['symbol']].append(date.fromisoformat(e['date']))
            syms = {e['symbol'] for e in events if e.get('symbol') and e['kind'] in ('trade', 'transfer_sec')}
            syms |= {o['symbol'] for o in self._opening_rows}
            first = min([e['date'] for e in events] + [o['date'] for o in self._opening_rows if o.get('date')], default=None)
            for sym in syms:
                for d, ratio in splits.get(sym, ()):
                    if not first or d < first or not ratio or ratio == 1:
                        continue
                    if any(abs((x - date.fromisoformat(d)).days) <= 7 for x in explicit.get(sym, ())):
                        continue
                    events.append({'date': d, 'settle': d, 'code': 'YSPLIT', 'symbol': sym, 'qty': ratio, 'price': None,
                                   'amount': 0.0, 'desc': f'Split {ratio:g} for 1 (from market data)', 'kind': 'ysplit',
                                   'sub': 'split', 'pos': 10 ** 9, 'import_id': -1})
        # Reduce only the basis of shares entitled to a return of capital.
        # A sale between record and payment must carry the lower cost. Cash
        # still arrives on the original event, never on the extra basis row.
        events += _capital_returns(events)
        events = sorted(events, key=_sort_key)
        splits = defaultdict(dict)        # (date, sym) -> {'removed': q, 'added': q}
        for e in events:
            if e['kind'] == 'split':
                splits[(e['date'], e['symbol'])]['removed' if e.get('removed') else 'added'] = e['qty'] or 0
        self._ratios = defaultdict(list)
        self._ca, self._ca_done = defaultdict(list), set()
        for e in events:
            if e['kind'] == 'option_ca':
                self._ca[e['date']].append(e)
        div_checks = []
        day = None
        for e in events:
            if day is not None and e['date'] != day:
                self._snapshot(day)
            day = e['date']
            self._apply(e, splits, div_checks)
        if day is not None:
            self._snapshot(day)
        self._dividend_evidence(events, div_checks)
        return self

    def _snapshot(self, d):
        hold = {}
        for s, lots in self.lots.items():
            q = sum(l['qty'] for l in lots)
            if abs(q) > self._quantity_eps(lots):
                hold[s] = round(q, 8)
        # long contracts too, for Glory Days (each one's worth back at the high-day price of its stock)
        longs = tuple((k, p['opt']['underlying'], p['opt']['right'], p['opt']['strike'], p['opt']['expiry'], p['qty'], p['cost'])
                      for k, p in self.opts.items() if p['qty'] > EPS)
        self.snapshots.append((d, hold, self.cash, self.option_cost(), self._day_flow, longs))
        self._day_flow = 0.0

    def _flow(self, d, amount, sub, desc, symbol=None, qty=None):
        self.flows.append({'date': d, 'amount': amount, 'sub': sub, 'desc': desc, 'symbol': symbol, 'qty': qty})
        self._day_flow += amount

    def _apply(self, e, splits, div_checks):
        k, d, sym, amt = e['kind'], e['date'], e['symbol'], e['amount'] or 0.0
        if k == 'roc_basis':
            self._return_capital(sym, e['paid'], amt, e.get('div_shares'))
            if sym and e.get('div_shares') and (e.get('record_date') or e.get('ex_date')):
                div_checks.append(e)
            return
        if k not in ('transfer_sec', 'split', 'option_ca', 'split_units', 'ysplit'):
            self.cash += amt
        if e.get('name') and sym:
            self.names.setdefault(sym, e['name'])

        if k == 'trade':
            q = e['qty'] or 0
            self.trades.append({'date': d, 'symbol': sym, 'side': e['side'], 'qty': q, 'price': e['price'],
                                'amount': amt, 'sub': e['sub'], 'row_id': e.get('row_id')})
            if e.get('missing_fx'):
                self.trades[-1]['missing_fx'] = e['missing_fx']
            start = len(self.opt_realized)
            adj = self._assignment_premium(e) if e['sub'] in ('assignment', 'exercise') else 0.0
            known = not e.get('missing_fx') and all(r['known'] for r in self.opt_realized[start:])
            if e['side'] == 'buy':
                # an assigned short put lowers the basis of the shares it delivered (a long call's cost raises it)
                self._add_lot(sym, d, q, -amt + adj if known else None, known, e['sub'], e.get('row_id'))
            else:
                # an assigned short call adds its premium to the sale (a long put's cost reduces it)
                _, _, short = self._remove(sym, d, q, amt - adj if known else None, 'sale')
                if short > EPS:
                    self._gap(sym, d, short, 'sold')
        elif k == 'option_trade':
            self._opt_trade(e)
        elif k == 'option_close':
            self._opt_close(e['option']['key'], e['qty'] or 0, 0.0, d, e['sub'])
        elif k == 'option_ca':
            # adjusted contracts after a split (BYND -> BYND1). Which row is the old contract depends on long/short,
            # so the old one is whichever key is currently open; the rest of the day's rows are the new contracts.
            if d not in self._ca_done:
                self._ca_done.add(d)
                group = self._ca.get(d, [])
                olds = [g for g in group if g['option']['key'] in self.opts]
                news = [g for g in group if g['option']['key'] not in self.opts]
                for o in olds:
                    oo = o['option']
                    match = next((n for n in news if (n['option']['expiry'], n['option']['right'], n['option']['strike'])
                                  == (oo['expiry'], oo['right'], oo['strike'])), news[0] if news else None)
                    if match:
                        news.remove(match)
                        pos = self.opts.pop(oo['key'])
                        pos['opt'] = match['option']
                        self.opts[match['option']['key']] = pos
        elif k == 'split':
            sp = splits.get((d, sym), {})
            if not e.get('removed') and sp.get('removed'):
                ratio = sp['added'] / sp['removed']
                self._ratios[sym].append((d, ratio))
                for lot in self.lots.get(sym, ()):
                    lot['qty'] *= ratio
        elif k == 'ysplit':
            self._ratios[sym].append((d, e['qty']))
            for lot in self.lots.get(sym, ()):
                if lot['src'] != 'opening' or not lot['date'] or lot['date'] < d:
                    lot['qty'] *= e['qty']
            g = self.gaps['shares'].get(sym)
            if g and g['qty']:
                g['qty'] *= e['qty']
        elif k == 'split_units':
            held = self.held(sym)
            if held > EPS:
                ratio = (held + (e['qty'] or 0)) / held
                self._ratios[sym].append((d, ratio))
                for lot in self.lots.get(sym, ()):
                    lot['qty'] *= ratio
            elif (e['qty'] or 0) > 0:
                self._add_lot(sym, d, e['qty'], 0.0, True, 'split')
        elif k == 'transfer_sec':
            wallet = e.get('code') == 'WALLET'
            q = e['qty'] or 0
            px = self.price_on(sym, d)
            if q > 0:
                given = self.basis.get((sym, d, len(self.trades)), self.basis.get((sym, d)))
                if isinstance(given, list):
                    # lots carried from another of your accounts: keep their buy dates and cost
                    for lot in given:
                        self._add_lot(sym, lot['date'] or d, lot['qty'], lot['cost'], lot['cost'] is not None,
                                      e['sub'], lot.get('buy_id'), lot.get('route'), wallet=wallet)
                else:
                    cost = given if given is not None else (px * q if px else None)
                    self._add_lot(sym, d, q, cost, given is not None, e['sub'], wallet=wallet)
                    if given is None and e['sub'] != 'pending':
                        self.gaps['basis_estimated'].append({'symbol': sym, 'date': d, 'qty': q, 'price': px})
            else:
                self._remove(sym, d, -q, 0, 'transfer', wallet=wallet)
                self.moved_out.append({'date': d, 'symbol': sym, 'qty': -q, 'sub': e['sub'],
                                       'lots': [{'date': ld, 'qty': lq, 'cost': lc if k else None, 'buy_id': bid, 'route': route}
                                                for ld, lq, lc, k, bid, route in self._last_out]})
            self.trades.append({'date': d, 'symbol': sym, 'side': 'in' if q > 0 else 'out', 'qty': abs(q),
                                'price': px, 'amount': 0.0, 'sub': e['sub'], 'note': e.get('note')})
            self._flow(d, (px or 0) * q, e['sub'], e['desc'], sym, q)
        elif k == 'income':
            self.income.append({'date': d, 'symbol': sym, 'amount': amt, 'sub': e['sub'],
                                'pay_date': e.get('pay_date'), 'record_date': e.get('record_date'),
                                'ex_date': e.get('ex_date'),
                                'shares': e.get('div_shares'), 'rate': e.get('div_rate')})
            if e.get('record_date') and sym and e.get('sub') != 'return_of_capital':
                div_checks.append(e)
        elif k == 'expense':
            self.expenses.append({'date': d, 'amount': amt, 'sub': e['sub'], 'desc': e['desc']})
        elif k == 'flow':
            self._flow(d, amt, e['sub'], e['desc'])
        else:
            if e.get('code'):
                self.gaps['unknown_codes'][e['code']] += 1

    def _return_capital(self, sym, paid, amount, shares):
        held = self.held(sym)
        if held <= EPS:
            return
        # Missing shares cannot give the known ones a larger distribution.
        per = amount / max(held, shares or 0)
        for lot in self.lots[sym]:
            if not lot['known'] or lot['cost'] is None:
                continue
            cost = lot['cost'] - per * lot['qty']
            lot['cost'] = max(0.0, cost)
            if cost < -1e-8:
                acquired = lot['date']
                long = bool(acquired and date.fromisoformat(paid) > anniversary(date.fromisoformat(acquired)))
                self.realized.append({'date': paid, 'symbol': sym, 'qty': lot['qty'], 'proceeds': -cost,
                                      'cost': 0.0, 'gain': -cost, 'long_term': long, 'acquired': acquired,
                                      'roc_excess': True})

    def _dividend_evidence(self, events, div_checks):
        """A dividend row says how many shares were held on the record date. If that is more than the files can
        account for, the difference was held before the first file starts."""
        by = defaultdict(float)
        for e in div_checks:
            ex = e['kind'] == 'roc_basis'
            by[(e['symbol'], e['date'] if ex else e['record_date'], ex)] += e.get('div_shares') or 0
        if not by:
            return
        trades = sorted((e for e in events if e['kind'] in ('trade', 'transfer_sec')), key=_sort_key)
        for (sym, rd, ex), shares in sorted(by.items(), key=lambda x: x[0][1]):
            def current(q, when):
                for sd, ratio in self._ratios.get(sym, ()):
                    if sd > when and ratio:
                        q *= ratio
                return q
            held = sum(current(o['qty'], o.get('date') or '') for o in self._opening_rows
                       if o['symbol'] == sym and (o.get('date') or '') <= rd)
            for e in trades:
                late = e['date'] >= rd if ex else (e.get('settle') or e['date']) > rd
                if e['symbol'] != sym or late:
                    continue
                q = current(e['qty'] or 0, e['date'])
                held += q if (e['kind'] == 'transfer_sec' or e.get('side') == 'buy') else -q
            g = self.gaps['shares'].get(sym)
            already = g['qty'] if g else 0
            missing = current(shares, rd) - held
            if missing > already + 1e-4 and missing > 1e-4:
                self._gap(sym, rd, missing, 'dividend')

    # ---- outputs ------------------------------------------------------------------------------------------------
    def holdings(self):
        out = {}
        for sym, lots in self.lots.items():
            q = sum(l['qty'] for l in lots)
            eps = self._quantity_eps(lots)
            if q <= eps:
                continue
            known = [l for l in lots if l['cost'] is not None]
            kq = sum(l['qty'] for l in known)
            cost = sum(l['cost'] for l in known)
            out[sym] = {'symbol': sym, 'qty': q, 'cost': cost if kq >= q - eps else None,
                        'cost_known_qty': kq, 'cost_known': cost, 'avg_cost': cost / kq if kq > eps else None,
                        'first': min((l['date'] for l in lots if l['date']), default=None),
                        'lots': [dict(l) for l in lots], 'name': self.names.get(sym, '')}
        return out

    def open_options(self):
        return [{'key': k, **p['opt'], 'qty': p['qty'], 'cost': p['cost'], 'opened': p['opened'], 'lots': p.get('lots') or [],
                 'missing_fx': next((l['missing_fx'] for l in p.get('lots', ()) if l.get('missing_fx')), None)}
                for k, p in self.opts.items()]

    def gap_list(self):
        sh = [{'symbol': s, **g} for s, g in self.gaps['shares'].items() if g['qty'] > 1e-4]
        sh.sort(key=lambda g: g['first'] or '')
        return {'shares': sh, 'options': self.gaps['options'], 'unknown_codes': dict(self.gaps['unknown_codes']),
                'basis_estimated': self.gaps['basis_estimated']}
