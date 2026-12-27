"""Compare the console's share counts with a brokerage's own (from SnapTrade or typed in) and fix differences.

More shares at the broker than the files explain = shares bought before the oldest file: added as an opening holding
(with the broker's average cost when it gives one). Fewer = a sale or transfer the files miss: recorded as shares moved
out on that day at market value, so it never shows up as a gain or loss.

The broker's count is live but SnapTrade delivers trades a day or two late, so a trade made just before an account's
first matching is in the broker's count without its row. heal() takes those shares back off the matching once the row
lands (setting 'snap_setup' keeps what each first matching saw and added, for a week).
"""
import json
from datetime import date, timedelta

from . import market


def diffs(ours, theirs, tol=1e-4):
    """ours/theirs: {symbol: qty} (theirs may carry {'qty', 'avg_cost'}). Returns rows that differ."""
    out = []
    for sym in sorted(set(ours) | set(theirs)):
        t = theirs.get(sym)
        tq = (t.get('qty') if isinstance(t, dict) else t) or 0.0
        oq = ours.get(sym, 0.0)
        if abs(tq - oq) > tol:
            out.append({'symbol': sym, 'ours': oq, 'theirs': tq, 'diff': tq - oq,
                        'avg_cost': t.get('avg_cost') if isinstance(t, dict) else None})
    return out


def _factor(db, sym, start, end):
    factor = 1.0
    for sp in db.q('SELECT ratio FROM splits WHERE symbol=? AND d>? AND d<=?', (sym, start, end)):
        factor *= sp['ratio'] or 1
    return factor


def apply(db, account_id, row, source, d=None):
    d = d or market.today().isoformat()
    diff = row['diff']
    if diff > 0:
        first = db.one('SELECT MIN(activity_date) AS d FROM raw_rows WHERE account_id=?', (account_id,))['d']
        as_of = (date.fromisoformat(first) - timedelta(days=1)).isoformat() if first else d
        cost = round(row['avg_cost'] * diff, 2) if row.get('avg_cost') else None
        qty = diff / _factor(db, row['symbol'], as_of, d)
        rid = db.x('INSERT INTO opening(account_id, symbol, qty, cost, as_of, note) VALUES(?,?,?,?,?,?)',
                   (account_id, row['symbol'], qty, cost, as_of, f'+{diff:g} to match {source} on {d}'))
        kind = 'opening'
    else:
        rid = db.x('INSERT INTO adjustments(account_id, d, symbol, qty, note) VALUES(?,?,?,?,?)',
                   (account_id, d, row['symbol'], diff, f'{diff:g} to match {source} on {d}'))
        kind = 'adjustments'
    db.log('reconcile', {'account': account_id, **row, 'source': source})
    return kind, rid


def setup(db, build, broker_positions, log=print, only=None):
    """First reconciliation after linking a broker. build() returns a fresh model; broker_positions(account_id)
    returns {symbol: {'qty', 'avg_cost'}}. Steps, each followed by a rebuild:
    1. renamed tickers: check price history and other accounts before storing a unique match globally.
       Leave uncertain pairs alone for the owner to review;
    2. shares sold before the broker's history shows them bought become opening holdings (cost unknown);
    3. what still differs from the broker: more at the broker = opening holding at the broker's cost, fewer = moved out
       today (or on the last day the symbol traded, if it stopped trading).
    only: a set of account ids to do this for (accounts linked just now), so an account that was reconciled before
    is never run through it again. Returns a list of what changed."""
    from datetime import date as _date
    changes = []
    linked = [r['account_id'] for r in db.q('SELECT DISTINCT account_id FROM snap_accounts WHERE account_id IS NOT NULL')
              if only is None or r['account_id'] in only]

    def ours_for(m, aid):
        out = {}
        for p in m['positions']:
            q = sum(x['qty'] for x in p['accounts'] if x['id'] == aid)
            if q:
                out[p['symbol']] = q
        return out

    m = build()
    aliases = db.setting('symbol_aliases', {}) or {}
    questions = [q for q in db.setting('rename_questions', []) if q['account_id'] not in linked]
    reports = {aid: broker_positions(aid)[0] for aid, in db.tuples(
        'SELECT DISTINCT account_id FROM snap_accounts WHERE account_id IS NOT NULL')}
    blocked = set()
    candidates = []
    for aid in linked:
        if not reports[aid]:
            continue
        rows = diffs(ours_for(m, aid), reports[aid], tol=1e-3)
        for g in rows:
            if g['theirs'] or g['ours'] <= 0 or g['symbol'] in aliases:
                continue
            for r in rows:
                if r['diff'] > 0 and abs(r['diff'] - g['ours']) < 1e-3:
                    candidates.append((aid, g['symbol'], r['symbol']))

    def can_rename(aid, old, new):
        # A failed request also stamps history_at. Absence of a price during an outage proves nothing.
        read = db.one('SELECT history_at, failed FROM symbols WHERE symbol=?', (old,))
        if not read or not read['history_at'] or read['failed']:
            return False
        if db.one('SELECT 1 FROM prices WHERE symbol=? AND close>0 LIMIT 1', (old,)):
            return False
        quote = db.one('SELECT data FROM quotes WHERE symbol=?', (old,))
        if quote and any(json.loads(quote['data'] or '{}').get(k) for k in
                         ('regularMarketPrice', 'preMarketPrice', 'postMarketPrice')):
            return False
        if db.one('SELECT 1 FROM symbols WHERE symbol=? AND failed>0', (new,)):
            return False
        if not db.one('SELECT 1 FROM prices WHERE symbol=? AND close>0 AND d<=? LIMIT 1', (new, m['today'])):
            return False
        if any(rows is None or old in rows for other, rows in reports.items() if other != aid):
            return False
        if new in aliases or old in aliases.values():
            return False
        return not any((a == old and b != new) or (a != old and b == new) or b == old or a == new
                       for _, a, b in candidates)

    for aid, old, new in candidates:
        if can_rename(aid, old, new):
            if old not in aliases:
                aliases[old] = new
                changes.append(f"{old} is now {new} (renamed)")
        else:
            questions.append(dict(account_id=aid, old=old, new=new))
            blocked.update(((aid, old), (aid, new)))
    if aliases != db.setting('symbol_aliases', {}):
        db.set_setting('symbol_aliases', aliases)
    if questions != db.setting('rename_questions', []):
        db.set_setting('rename_questions', questions)

    m = build()
    inferred = {}
    for acct in m['accounts']:
        if acct['id'] not in linked:
            continue
        first = db.one('SELECT MIN(activity_date) AS d FROM raw_rows WHERE account_id=?', (acct['id'],))['d']
        as_of = (_date.fromisoformat(first) - timedelta(days=1)).isoformat() if first else None
        for g in acct['gaps']['shares']:
            if (acct['id'], g['symbol']) in blocked:
                continue
            # the gap is counted in today's share units; undo splits between the opening date and today
            factor = 1.0
            for sp in db.q('SELECT ratio FROM splits WHERE symbol=? AND d>?', (g['symbol'], as_of or '0000')):
                factor *= sp['ratio'] or 1.0
            rid = db.x('INSERT INTO opening(account_id, symbol, qty, cost, as_of, note) VALUES(?,?,?,?,?,?)',
                       (acct['id'], g['symbol'], round(g['qty'] / factor, 8), None, as_of,
                        f"inferred: sold before any buy in the history (first {g['first']})"))
            inferred.setdefault(acct['id'], []).append(db.one('SELECT * FROM opening WHERE id=?', (rid,)))
            changes.append(f"{acct['name']}: {g['symbol']} +{g['qty']:g} held before the history starts")

    m = build()
    seen = db.setting('snap_setup', {}) or {}
    for aid in linked:
        theirs, at = broker_positions(aid)
        if not theirs:
            continue
        rows = diffs(ours_for(m, aid), theirs, tol=1e-4)
        name = next((a['name'] for a in m['accounts'] if a['id'] == aid), aid)
        ent = seen[str(aid)] = {'day': market.today().isoformat(), 'syms': {}, 'inferred': inferred.get(aid, []),
                                'through': db.one('SELECT MAX(id) AS n FROM raw_rows WHERE account_id=?', (aid,))['n'] or 0}
        links = db.q('SELECT snap_id FROM snap_accounts WHERE account_id=?', (aid,))
        if len(links) == 1:
            ent['snap_id'] = links[0]['snap_id']
        for r in rows:
            if (aid, r['symbol']) in blocked:
                continue
            d = None
            if r['diff'] < 0:
                last = db.one('SELECT MAX(d) AS d FROM prices WHERE symbol=?', (r['symbol'],))['d']
                if last and last < (market.today() - timedelta(days=7)).isoformat():
                    d = last
            kind, rid = apply(db, aid, r, 'the broker (SnapTrade)', d)
            saved = db.one(f'SELECT * FROM {kind} WHERE id=?', (rid,))
            ent['syms'][r['symbol']] = {'ours': r['ours'], 'theirs': r['theirs'], 'auto': r['diff'],
                                        'table': kind, 'id': rid, 'saved': saved}
            changes.append(f"{name}: {r['symbol']} {r['diff']:+g} to match the broker")
    db.set_setting('snap_setup', seen)
    return changes


def _original(db, aid, sym, day, x, logged, first):
    """Reconstruct the old setup row from its log before trusting it with a future correction."""
    qty, diff = x['auto'], x['theirs'] - x['ours']
    table, source = x['table'], 'the broker (SnapTrade)'
    if not qty or table != ('opening' if diff > 0 else 'adjustments') or not diff:
        return None
    row = db.one(f'SELECT * FROM {table} WHERE id=? AND account_id=?', (x['id'], aid))
    if not row or row['symbol'] != sym or row['qty'] != qty:
        return None
    match = logged.get((aid, sym))
    if not match or match.get('source') != source or match.get('diff') != diff or any(
            match.get(k) != x[k] for k in ('ours', 'theirs')):
        return None
    if table == 'opening':
        avg = match.get('avg_cost')
        cost = round(avg * diff, 2) if avg else None
        if cost is not None and qty != diff:
            cost *= qty / diff
        before = (date.fromisoformat(first) - timedelta(days=1)).isoformat() if first else day
        if row['cost'] != cost or row['as_of'] != before:
            return None
    elif row['d'] != day:
        return None
    return row if row['note'] == f'{diff:+g} to match {source} on {day}' else None


def migrate_setup(db, seen):
    """Before the next import, mark the activity already present for a still-active legacy match."""
    cutoff = (market.today() - timedelta(days=7)).isoformat()
    old = {k: v for k, v in seen.items() if v.get('day', '') >= cutoff and v.get('syms') and 'through' not in v}
    if not old:
        return
    logged = {}
    for detail, in db.tuples("SELECT detail FROM log WHERE what='reconcile' ORDER BY id"):
        try:
            r = json.loads(detail)
            logged[r['account'], r['symbol']] = r
        except (TypeError, KeyError, ValueError):
            continue
    for key, entry in old.items():
        aid = int(key)
        first, last = db.tuples('SELECT MIN(activity_date), MAX(id) FROM raw_rows WHERE account_id=?', (aid,))[0]
        entry['through'] = last or 0
        for sym, x in entry['syms'].items():
            if not x.get('auto'):
                continue
            try:
                row = _original(db, aid, sym, entry['day'], x, logged, first)
            except (TypeError, ValueError, KeyError, OverflowError):
                row = None
            if row:
                x['saved'] = row
                x['initial_auto'] = x['auto']          # earlier corrections preceded this activity cutoff
            else:
                db.log('unverified broker match', {'account': aid, 'symbol': sym})
    db.set_setting('snap_setup', seen)


def heal(db, build, broker_positions, log=print, days=7):
    """For a week after an account's first matching: when the rows of trades from before it land, take the same
    shares back off what the matching added (the broker's count already had them). build() returns a model without
    the broker's not-yet-delivered trades. Returns a list of what changed."""
    cutoff = (market.today() - timedelta(days=days)).isoformat()
    with db.tx():
        seen = db.setting('snap_setup', {}) or {}
        live = {k: v for k, v in seen.items() if v.get('day', '') >= cutoff and v.get('syms')}
        if not live:
            return []
        return _heal(db, build(), broker_positions, log, seen, live)


def _heal(db, m, broker_positions, log, seen, live):
    from .imports import account_events
    changes = []
    for key, ent in live.items():
        aid = int(key)
        if ent.get('snap_id') and not db.one('SELECT 1 FROM snap_accounts WHERE account_id=? AND snap_id=?',
                                             (aid, ent['snap_id'])):
            continue
        theirs, _ = broker_positions(aid)
        if not theirs:
            continue
        ours = {}
        for p in m['positions']:
            q = sum(x['qty'] for x in p['accounts'] if x['id'] == aid)
            if q:
                ours[p['symbol']] = q
        # A position change without an activity row is often a new trade. Only reverse
        # a setup entry against newly imported broker activity from the original period.
        if 'through' not in ent:
            continue
        late_rows = {}
        for e in account_events(db, aid)[0]:
            if (e.get('row_id', 0) <= ent['through'] or e.get('import_id') != 0 or e['date'] > ent['day']
                    or e.get('code') == 'WALLET'
                    or e['kind'] not in ('trade', 'transfer_sec')):
                continue
            q = (e['qty'] or 0) * (-1 if e.get('side') == 'sell' else 1)
            key_side = (e['symbol'], q > 0)
            late_rows[key_side] = late_rows.get(key_side, 0) + q * _factor(db, e['symbol'], e['date'], ent['day'])
        for sym, x in ent['syms'].items():
            if abs(x['auto']) < 1e-9 or db.one('SELECT d FROM splits WHERE symbol=? AND d>=?', (sym, ent['day'])):
                continue                                  # nothing left to take back, or share units changed since
            now_theirs = (theirs.get(sym) or {}).get('qty') or 0.0
            late = (ours.get(sym, 0.0) - x['auto'] - x['ours']) - (now_theirs - x['theirs'])
            evidence = late_rows.get((sym, x['auto'] > 0), 0)
            if abs(late) < 1e-6 or late * evidence <= 0:
                continue
            original = x.get('initial_auto', x['theirs'] - x['ours'])
            left = evidence - (original - x['auto'])
            if late * left <= 0:
                continue
            new = x['auto'] - (late if abs(late) <= abs(left) else left)
            new = min(x['auto'], max(0.0, new)) if x['auto'] > 0 else max(x['auto'], min(0.0, new))
            if abs(new - x['auto']) < 1e-9:
                continue
            table = x['table']
            if table not in ('opening', 'adjustments'):
                continue
            saved = db.one(f'SELECT * FROM {table} WHERE id=? AND account_id=?', (x['id'], aid))
            if not saved or saved != x.get('saved'):
                continue                                      # edited by hand since setup
            if abs(new) < 1e-9:
                db.x(f'DELETE FROM {table} WHERE id=?', (x['id'],))
            elif table == 'opening':
                fraction = new / x['auto']
                db.x('UPDATE opening SET qty=qty*?, cost=cost*? WHERE id=?', (fraction, fraction, x['id']))
            else:
                db.x('UPDATE adjustments SET qty=? WHERE id=?', (new, x['id']))
            x['saved'] = db.one(f'SELECT * FROM {table} WHERE id=?', (x['id'],))
            changes.append(f"account {aid}: {sym} matching {x['auto']:+g} -> {new:+g} (its trade rows arrived)")
            x['auto'] = new
    if changes:
        db.set_setting('snap_setup', seen)
        db.log('reconcile heal', changes)
        log('share matching healed:', '; '.join(changes))
    return changes

