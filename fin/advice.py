"""Basis Advising: common-sense reads of your own numbers. Not financial advice. Nothing here knows your
goals, your taxes or your life; every take is arithmetic on what Basis already has, said plainly.

The scorecard sets your results against the same money in VOO (the S&P 500), QQQM (the Nasdaq-100) and an M2 fund
(the pace the dollar supply grows: keeping up with it only keeps your slice of all dollars the same). Your return is
time-weighted (deposits are not gains); the dollars are the same money at the start plus each day's money in, grown
at the other's daily pace instead of yours (fin/week.py same_money).

Each take has a tone ('good', 'watch', 'act' or 'info'), a title, a sentence in percentages (amounts go in its facts,
so hiding amounts hides them) and, where it helps, a page to open. Bitcoin mixes put a share of your portfolio in
Bitcoin from the start of your history, rebalanced at each month's start.
"""
import math
from datetime import date, timedelta

from .week import same_money

PERIODS = (('1y', 'Last 12 months', 365), ('3y', 'Last 3 years', 1095), ('all', 'All your history', None))
BTC_MIXES = (0.0, 0.05, 0.10, 0.20)
TONES = ('act', 'watch', 'good', 'info')


def _start(dates, days, today):
    if days is None:
        return 0
    cut = (date.fromisoformat(today) - timedelta(days=days)).isoformat()
    return next((i for i, d in enumerate(dates) if d >= cut), 0)


def _mon(d):
    return date.fromisoformat(d).strftime('%b %Y') if d else ''


def _rets(px):
    return [None] + [(px[i] / px[i - 1] - 1) if px[i] and px[i - 1] else 0.0 for i in range(1, len(px))]


def _years(dates, i0, i1):
    return max((date.fromisoformat(dates[i1]) - date.fromisoformat(dates[i0])).days / 365.25, 1 / 365.25)


def _annual(ret, yrs):
    return (1 + ret) ** (1 / yrs) - 1 if yrs >= 1 and ret > -1 else ret


def _drawdown(index):
    peak, worst = None, 0.0
    for v in index:
        if v is None:
            continue
        peak = v if peak is None or v > peak else peak
        worst = min(worst, v / peak - 1)
    return worst


def scorecard(m):
    """Each period: your return and gain, and the same money in VOO, QQQM and an M2 fund."""
    h, p = m['history'], m.get('performance') or {}
    dates, value, flow = h['dates'], h['value'], h['flow']
    idx = p.get('index') or []
    if len(idx) != len(dates) or len(dates) < 3:
        return []
    bench = {k: _rets(v['px']) for k, v in (p.get('bench') or {}).items() if v and len(v.get('px') or []) == len(dates)}
    out = []
    for key, label, days in PERIODS:
        i0, i1 = _start(dates, days, m['today']), len(dates) - 1
        if key != 'all' and (date.fromisoformat(m['today']) - date.fromisoformat(dates[0])).days < days * 0.9:
            continue                                          # not that much history
        yrs = _years(dates, i0, i1)
        ret = idx[i1] / idx[i0] - 1 if idx[i0] else None
        gain = sum(value[i] - value[i - 1] - flow[i] for i in range(i0 + 1, i1 + 1))
        row = {'key': key, 'label': label if key != 'all' else f'Since {dates[0][:4]}', 'from': dates[i0], 'years': yrs,
               'you': {'ret': ret, 'annual': _annual(ret, yrs) if ret is not None else None, 'gain': round(gain, 2),
                       'start': round(value[i0], 2), 'put_in': round(sum(flow[i0 + 1:i1 + 1]), 2)}}
        for k, r in bench.items():
            px = p['bench'][k]['px']
            b_ret = px[i1] / px[i0] - 1 if px[i0] else None
            g = same_money(value, flow, r, i0, i1)
            row[k] = {'ret': b_ret, 'annual': _annual(b_ret, yrs) if b_ret is not None else None, 'gain': round(g, 2), 'beat': round(gain - g, 2)}
        out.append(row)
    return out


def accounts(m, days=365):
    """Each account over the last year (or since it opened): its time-weighted return against VOO over the same days."""
    h, p = m['history'], m.get('performance') or {}
    dates = h['dates']
    voo = (p.get('bench') or {}).get('VOO') or {}
    px = voo.get('px') or []
    if len(px) != len(dates):
        return []
    i_cut = _start(dates, days, m['today'])
    out = []
    for a in h.get('accounts') or ():
        vals, fl = a['value'], a.get('flow') or [0.0] * len(dates)
        i0 = next((i for i in range(i_cut, len(dates)) if vals[i] is not None and vals[i] > 200), None)
        if i0 is None or len(dates) - 1 - i0 < 20 or a['account'] == 'In transit':
            continue
        g, gain, i1 = 1.0, 0.0, len(dates) - 1
        for i in range(i0 + 1, i1 + 1):
            prev = vals[i - 1] or 0.0
            cur = vals[i] if vals[i] is not None else prev
            d = cur - prev - fl[i]
            gain += d
            if prev > 50:
                r = d / prev
                g *= 1 + (r if -0.9 < r < 3 else 0.0)
        b = px[i1] / px[i0] - 1 if px[i0] else None
        vb = same_money([v or 0.0 for v in vals], fl, _rets(px), i0, i1)
        out.append({'account': a['account'], 'from': dates[i0], 'full_year': i0 == i_cut, 'ret': g - 1, 'voo': b,
                    'gain': round(gain, 2), 'voo_gain': round(vb, 2), 'beat': round(gain - vb, 2), 'value': round(vals[i1] or 0.0, 2)})
    return sorted(out, key=lambda x: -x['value'])


def btc_mixes(m, btc_px):
    """Your portfolio with a share moved into Bitcoin from the start of your history, rebalanced each month: the
    yearly return and the worst fall, for each share in BTC_MIXES."""
    dates, idx = m['history']['dates'], (m.get('performance') or {}).get('index') or []
    if len(idx) != len(dates) or len(btc_px) != len(dates):
        return []
    i0 = next((i for i, v in enumerate(btc_px) if v), None)
    if i0 is None or len(dates) - i0 < 250:
        return []
    you, btc = _rets(idx), _rets(btc_px)
    yrs = _years(dates, i0, len(dates) - 1)
    out = []
    for w in BTC_MIXES:
        a, b, series = 1.0 - w, w, [1.0]
        for i in range(i0 + 1, len(dates)):
            if dates[i][:7] != dates[i - 1][:7]:             # rebalance at a new month
                t = a + b
                a, b = t * (1 - w), t * w
            a *= 1 + (you[i] or 0.0)
            b *= 1 + (btc[i] or 0.0)
            series.append(a + b)
        ret = series[-1] - 1
        out.append({'share': w, 'ret': ret, 'annual': _annual(ret, yrs), 'worst': _drawdown(series)})
    return {'from': dates[i0], 'years': yrs, 'rows': out}


def takes(m, ctx):
    """The takes, most pressing first. ctx: grades {symbol: letter}, line (the Doom dashboard's liquidation line),
    crashes (past S&P 500 falls), btc (btc_mixes), score (scorecard), cash_held {account: cash holding open puts}."""
    out = []
    score = {r['key']: r for r in ctx.get('score') or ()}
    p = m.get('performance') or {}
    st = p.get('stats') or {}
    vst = (((p.get('bench') or {}).get('VOO') or {}).get('stats') or {})

    def add(key, tone, title, text, facts=(), link=None):
        out.append({'key': key, 'tone': tone, 'title': title, 'text': text, 'facts': [list(f) for f in facts if f], 'link': link})

    # ---- against the market ----
    yr = score.get('1y') or score.get('all')
    if yr and yr.get('VOO') and yr['you']['ret'] is not None and yr['VOO']['ret'] is not None:
        you, voo = yr['you'], yr['VOO']
        span = 'over the last 12 months' if yr['key'] == '1y' else f"since {yr['from'][:4]}"
        if you['ret'] >= voo['ret']:
            add('market', 'good', 'Ahead of the S&P 500',
                f"You made {you['ret'] * 100:+.1f}% {span}, against {voo['ret'] * 100:+.1f}% for VOO. Stock picking is paying for itself so far.",
                [('Same money in VOO', voo['gain'], 'money'), ('You', you['gain'], 'money'), ('You made more by', voo['beat'], 'smoney')], {'href': '#vs', 'text': 'You against VOO and QQQM'})
        else:
            add('market', 'act', 'Behind the S&P 500',
                f"You made {you['ret'] * 100:+.1f}% {span}, against {voo['ret'] * 100:+.1f}% for VOO. Common sense: if picking keeps trailing the index, "
                "the index is the easy way to stop trailing it, for new money at least.",
                [('Same money in VOO', voo['gain'], 'money'), ('You', you['gain'], 'money'), ('VOO would have made more by', -voo['beat'], 'money')], {'href': '#vs', 'text': 'You against VOO and QQQM'})
    # ---- the risk taken for it ----
    if st.get('max_dd') is not None and vst.get('max_dd') is not None and st['max_dd'] < vst['max_dd'] * 1.5 and st['max_dd'] < -0.15:
        add('risk', 'watch', 'A much bumpier ride than the index',
            f"Your worst fall was {st['max_dd'] * 100:.0f}% ({_mon(st.get('dd_peak'))} to {_mon(st.get('dd_trough'))}), against {vst['max_dd'] * 100:.0f}% for VOO "
            f"over the same years. Return per unit of risk (Sharpe) is {st.get('sharpe', 0):.2f} for you and {vst.get('sharpe', 0):.2f} for VOO. "
            "A bigger fall needs a bigger gain to get back: down 50% takes +100%.",
            [('Your worst fall', st['max_dd'], 'pct'), ('VOO worst fall', vst['max_dd'], 'pct')], {'href': '#vs', 'text': 'Risk against VOO and QQQM'})
    # ---- the dollar ----
    m2 = m.get('m2') or {}
    if yr and yr.get('M2') and yr['you']['ret'] is not None and yr['M2']['ret'] is not None:
        you, mm = yr['you'], yr['M2']
        if you['ret'] >= mm['ret']:
            add('m2', 'good', 'Ahead of the money printer',
                f"M2 grew {mm['ret'] * 100:.1f}% over the same time: each dollar became that much smaller a slice of all dollars. You grew faster, so your slice got bigger.",
                [('Needed just to keep up', mm['gain'], 'money'), ('Real gain after M2', mm['beat'], 'smoney')])
        else:
            add('m2', 'act', 'Losing ground to the money printer',
                f"M2 grew {mm['ret'] * 100:.1f}% and you {you['ret'] * 100:+.1f}%: your share of all dollars shrank. Cash and bonds that pay under M2 do this quietly.",
                [('Needed just to keep up', mm['gain'], 'money'), ('Short of M2 by', -mm['beat'], 'money')])
    # ---- leverage ----
    lev = (m.get('leverage') or {}).get('margin')
    line = ctx.get('line')
    if lev and lev > 1.05 and m.get('margin'):
        mg = m['margin'][0]
        call = (line or {}).get('call')
        deeper = [c for c in ctx.get('crashes') or () if call is not None and -c['spx'] > call]
        n = len(ctx.get('crashes') or ())
        tone = 'act' if lev >= 2 or (call is not None and call < 0.2) else 'watch' if lev >= 1.4 else 'info'
        text = f"Your margin account holds {lev:.2f}x your own money in it, so every move is {lev:.2f}x bigger, both ways."
        if call is not None:
            text += f" A margin call comes if the S&P 500 falls about {call * 100:.0f}% from here (your holdings move more than it does)"
            text += f"; {len(deeper)} of the {n} big falls since 1987 went deeper than that." if n else '.'
        if mg.get('rate') and m2.get('yoy') is not None:
            text += f" The loan costs {mg['rate'] * 100:.1f}% a year, " + ('under' if mg['rate'] < m2['yoy'] else 'over') + f" M2's {m2['yoy'] * 100:.1f}%."
        add('leverage', tone, 'Leverage' if tone != 'act' else 'A lot of leverage', text,
            [('Margin loan', mg.get('debt'), 'money'), ('Cushion over maintenance', mg.get('excess'), 'money'),
             ('S&P 500 fall to a call', call, 'pct') if call is not None else None], {'href': '/risk', 'text': 'What to sell first'})
        out[-1]['facts'] = [f for f in out[-1]['facts'] if f]
    # ---- one name ----
    pos = sorted((x for x in m['positions'] if x['value'] > 0), key=lambda x: -x['value'])
    held = sum(x['value'] for x in pos) or 1
    nw = m.get('net_worth') or 0
    if pos:
        top = pos[0]
        w = top['value'] / held
        if w >= 0.15 and top.get('class') != 'ETF':
            hit = top['value'] * 0.5 / nw if nw > 0 else None
            add('concentration', 'act' if w >= 0.3 else 'watch', f"{top['symbol']} is a big bet",
                f"{top['symbol']} is {w * 100:.0f}% of what you own." + (f" If it halved, you would lose {hit * 100:.0f}% of your net worth" + (", more than half, because of the loan" if hit > 0.5 else '') + '.' if hit else '')
                + " Common sense: no single stock should be able to undo years of saving.",
                [('Share of holdings', w, 'pct'), ('If it halved', -top['value'] * 0.5, 'money')], {'href': f"/stock?s={top['symbol']}", 'text': f"{top['symbol']} analysis"})
    div = m.get('diversification') or {}
    if div.get('top5') and div['top5'] >= 0.6:
        add('top5', 'watch', 'Five names carry the portfolio',
            f"Your 5 biggest holdings are {div['top5'] * 100:.0f}% of it, and it behaves like about {div.get('effective_n', 0):.0f} equal holdings, not {div.get('count', 0)}.",
            [('Top 5', div['top5'], 'pct'), ('Holdings', div.get('count'), 'count')], {'href': '#holdmix', 'text': 'Sectors and types'})
    sec = max(div.get('sectors') or [], key=lambda x: x['weight'], default=None)
    if sec and sec['weight'] >= 0.5:
        add('sector', 'watch', f"Mostly {sec['name']}",
            f"{sec['name']} is {sec['weight'] * 100:.0f}% of what you hold. When it has a bad year, so do you.",
            [('Share', sec['weight'], 'pct')], {'href': '/positions', 'text': 'Positions'})
    # ---- Bitcoin ----
    btc = ctx.get('btc') or {}
    rows = {r['share']: r for r in btc.get('rows') or ()}
    bw = ((div.get('links') or {}).get('bitcoin') or {}).get('weight') or 0.0
    if rows.get(0.0) and rows.get(0.10):
        a, b = rows[0.0], rows[0.10]
        since = btc['from'][:4]
        diff = (b['annual'] - a['annual']) * 100
        text = (f"Since {since}, moving 10% of your portfolio into Bitcoin (rebalanced monthly) would have made {b['annual'] * 100:+.1f}% a year instead of "
                f"{a['annual'] * 100:+.1f}% ({diff:+.1f} points), with a worst fall of {b['worst'] * 100:.0f}% instead of {a['worst'] * 100:.0f}%.")
        if bw >= 0.2:
            add('bitcoin', 'watch', 'Already a big Bitcoin bet',
                f"About {bw * 100:.0f}% of what you hold moves with Bitcoin ({', '.join(s['symbol'] for s in ((div.get('links') or {}).get('bitcoin') or {}).get('symbols') or ())}). " + text,
                [('Moves with Bitcoin', bw, 'pct')], {'href': '#explore', 'text': 'Try other mixes'})
        else:
            add('bitcoin', 'info', 'Bitcoin, tried on your own history' if bw < 0.02 else 'A little Bitcoin',
                (f"About {bw * 100:.0f}% of what you hold moves with Bitcoin. " if bw >= 0.02 else 'You hold almost no Bitcoin. ') + text,
                [('Moves with Bitcoin', bw, 'pct')], {'href': '#explore', 'text': 'Try other mixes'})
    # ---- weak names ----
    grades = ctx.get('grades') or {}
    weak = [x for x in pos if grades.get(x['symbol']) in ('D', 'F')]
    ww = sum(x['value'] for x in weak) / held
    if weak and ww >= 0.05:
        add('grades', 'watch', 'Weak grades in the mix',
            f"{len(weak)} holding{'s' if len(weak) > 1 else ''} graded D or F in Stock analysis make{'' if len(weak) > 1 else 's'} up {ww * 100:.0f}% of what you own: "
            + ', '.join(x['symbol'] for x in weak[:6]) + ('...' if len(weak) > 6 else '') + ". Worth a fresh look at why you hold each one.",
            [('Share in D and F', ww, 'pct')], {'href': '/stock', 'text': 'Stock analysis'})
    # ---- cash sitting while a loan runs ----
    debt = sum(max(mg.get('debt') or 0.0, 0.0) for mg in m.get('margin') or ())
    held_by_puts = ctx.get('cash_held') or {}
    idle = [(a['name'], (a.get('cash') or 0.0) - held_by_puts.get(a['name'], 0.0)) for a in m['accounts']
            if not a.get('is_margin') and a.get('kind') == 'taxable']
    idle = [(n, c) for n, c in idle if c >= 500]
    if debt > 500 and idle:
        rate = (m['margin'][0].get('rate') or 0.0) if m.get('margin') else 0.0
        add('idle', 'watch', 'Cash sitting while a loan costs interest',
            f"{', '.join(n for n, _ in idle)} {'has' if len(idle) == 1 else 'have'} cash not holding a put while the margin loan costs {rate * 100:.1f}% a year. "
            "Paying down the loan with it saves that interest for sure, which few investments can promise.",
            [('Idle cash', sum(c for _, c in idle), 'money'), ('Margin loan', debt, 'money')])
    # ---- costs ----
    costs = (m.get('costs') or {}).get('ttm') or {}
    divs = (m.get('income') or {}).get('annual') or 0.0
    mi = costs.get('margin_interest') or 0.0
    if mi > 100:
        add('costs', 'watch' if mi > divs else 'info', 'Margin interest against dividends',
            'Over the last 12 months margin interest cost ' + ('more than' if mi > divs else 'less than') + " a year of your dividends pays.",
            [('Margin interest, 12 months', -mi, 'money'), ('Dividends, a year', divs, 'money')], {'href': '/income', 'text': 'Income'})
    order = {t: i for i, t in enumerate(TONES)}
    return sorted(out, key=lambda x: order[x['tone']])


def verdict(tk):
    n = {t: sum(1 for x in tk if x['tone'] == t) for t in TONES}
    if not tk:
        return 'Not enough history yet for a read.'
    parts = []
    if n['act']:
        parts.append(f"{n['act']} thing{'s' if n['act'] > 1 else ''} worth acting on")
    if n['watch']:
        parts.append(f"{n['watch']} to watch")
    if n['good']:
        parts.append(f"{n['good']} going well")
    return (parts[0][0].upper() + parts[0][1:] + (', ' + ', '.join(parts[1:]) if len(parts) > 1 else '') + '.') if parts else 'Nothing stands out.'


def build(m, btc_px, ctx):
    score = scorecard(m)
    btc = btc_mixes(m, btc_px)
    tk = takes(m, {**ctx, 'score': score, 'btc': btc})
    return {'scorecard': score, 'accounts': accounts(m), 'bitcoin': btc, 'takes': tk, 'verdict': verdict(tk),
            'btc_px': [round(x, 2) if x else None for x in btc_px], 'm2_yoy': (m.get('m2') or {}).get('yoy')}
