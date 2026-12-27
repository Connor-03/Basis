"""Uploads: Robinhood activity exports (full transaction history), positions snapshots from any brokerage
(Fidelity, Schwab and others: a CSV with a symbol column and a quantity column) and a Bitcoin wallet's transactions
(Sparrow's CSV export of a wallet's transactions).

Re-uploading overlapping files is safe: a row that is already stored is skipped, identified by its content hash and how
many identical rows precede it in the file. Each upload can be undone, which deletes only the rows it added.
"""
import csv
import hashlib
import io
import json
import os
import re
from datetime import date, datetime

from . import market, robinhood, snaptrade, uploads
from .util import money, num, mdy


def sniff(data):
    text = data.decode('utf-8-sig', 'replace')
    first = next(csv.reader(io.StringIO(text, newline='')), [])
    if robinhood.detect(first):
        return 'robinhood'
    if _wallet_header(first):
        return 'wallet'
    if _positions_header(text) is not None:
        return 'positions'
    return None


def statement_name(filename):
    """Older uploads may include the path from the computer that sent the file."""
    return os.path.basename((filename or '').replace('\\', '/')) or 'upload.csv'


def import_file(db, account_id, filename, data):
    if not db.one('SELECT 1 FROM accounts WHERE id=?', (account_id,)):
        raise ValueError('Choose an existing account.')
    try:
        name = statement_name(filename)
        return _import_file(db, account_id, name, data)
    except csv.Error as e:
        if 'field larger' in str(e).lower():
            raise ValueError('A field in this CSV is too large. Check for missing quotation marks or export it again.') from e
        raise ValueError('Check the CSV layout or quoting.') from e


def _import_file(db, account_id, filename, data):
    kind = sniff(data)
    if kind is None:
        raise ValueError('This file is not a format the console knows yet: a Robinhood account activity CSV, a '
                         'positions CSV with Symbol and Quantity columns, or a Sparrow wallet\'s transactions.')
    if kind == 'robinhood':
        rows = robinhood.read(data)
        if not rows:
            raise ValueError('No activity rows in this file.')
        for row in rows:
            try:
                robinhood.normalize(row)
            except ValueError as e:
                raise ValueError(f"Check line {row['_line']}. {e}") from e
        importer = _import_rh
    elif kind == 'wallet':
        rows = parse_wallet(data)
        if not rows:
            raise ValueError('No confirmed transactions in this file.')
        importer = _import_wallet
    else:
        rows = parse_positions(data)
        if not rows[0]:
            raise ValueError('No positions found in this file.')
        importer = _import_positions
    sha = hashlib.sha256(data).hexdigest()
    with uploads.LOCK:
        stored, created = uploads.store(f'{market.today().isoformat()}-{sha[:12]}.csv', data)
        try:
            with db.tx():
                if not db.one('SELECT 1 FROM accounts WHERE id=?', (account_id,)):
                    raise ValueError('Choose an existing account.')
                if kind == 'positions' and snaptrade.has_broker_history(db, account_id):
                    raise ValueError(snaptrade.POSITIONS_MESSAGE)
                return importer(db, account_id, filename, rows, sha, stored)
        except BaseException:
            if created and not db.one('SELECT 1 FROM imports WHERE stored=?', (stored,)):
                os.remove(stored)
            raise


def _import_rh(db, account_id, filename, rows, sha, stored):
    dates = [mdy(r['Activity Date']) for r in rows]
    c = db.c
    cur = c.execute('INSERT INTO imports(account_id, filename, broker, rows_total, rows_added, first_date, last_date, '
                    'sha256, stored) VALUES(?,?,?,?,?,?,?,?,?)',
                    (account_id, filename, 'robinhood', len(rows), 0, min(dates), max(dates), sha, stored))
    imp = cur.lastrowid
    added = 0
    for i, r in enumerate(rows):
        payload = {k: r[k] for k in robinhood.FIELDS}
        cur = c.execute('INSERT OR IGNORE INTO raw_rows(account_id, import_id, pos, fp, occ, activity_date, data) '
                        'VALUES(?,?,?,?,?,?,?)', (account_id, imp, i, r['fp'], r['occ'], dates[i], json.dumps(payload)))
        added += cur.rowcount
    c.execute('UPDATE imports SET rows_added=? WHERE id=?', (added, imp))
    unknown = sorted({r['Trans Code'] for r in rows if r['Trans Code'] and
                      (robinhood.normalize(r) or {}).get('kind') == 'other'})
    db.log('import', {'import': imp, 'file': filename, 'rows': len(rows), 'added': added})
    return {'import_id': imp, 'kind': 'Robinhood activity', 'rows': len(rows), 'added': added,
            'skipped': len(rows) - added, 'first': min(dates), 'last': max(dates), 'unknown_codes': unknown}


# ---- positions snapshots -------------------------------------------------------------------------------------------
_SYM = ('symbol', 'ticker', 'symbol/cusip')
_QTY = ('quantity', 'qty', 'shares', 'qty (quantity)', 'units')
_COST_TOTAL = ('cost basis total', 'cost basis', 'total cost', 'cost', 'cost basis ($)')
_COST_AVG = ('average cost basis', 'average cost', 'avg cost', 'cost/share', 'unit cost')
_VALUE = ('current value', 'market value', 'mkt val (market value)', 'value')


def _norm(h):
    return re.sub(r'\s+', ' ', (h or '').strip().lower())


def _positions_header(text):
    for i, row in enumerate(csv.reader(io.StringIO(text, newline=''))):
        if i > 15:
            break
        names = [_norm(c) for c in row]
        if any(n in _SYM for n in names) and any(n in _QTY for n in names):
            return i, names
    return None


def _col(names, options):
    for o in options:
        if o in names:
            return names.index(o)
    return None


def parse_positions(data):
    text = data.decode('utf-8-sig', 'replace')
    found = _positions_header(text)
    if not found:
        raise ValueError('no Symbol and Quantity columns found')
    hi, names = found
    cs, cq = _col(names, _SYM), _col(names, _QTY)
    ct, ca, cv = _col(names, _COST_TOTAL), _col(names, _COST_AVG), _col(names, _VALUE)
    out, cash = [], 0.0
    for i, row in enumerate(csv.reader(io.StringIO(text, newline=''))):
        if i <= hi or len(row) <= max(cs, cq):
            continue
        sym = (row[cs] or '').strip().upper().replace('**', '')
        label = ' '.join(row).lower()
        if not sym or sym.startswith('ACCOUNT TOTAL') or sym in ('TOTAL', 'POSITIONS TOTAL'):
            continue
        if len(row) > len(names) and any(x.strip() for x in row[len(names):]):
            raise ValueError(f'Unexpected columns on row {i + 1}.')
        val = money(row[cv]) if cv is not None and cv < len(row) else None
        if 'cash' in sym.lower() or sym in ('SPAXX', 'FDRXX', 'FZFXX', 'CORE', 'PENDING ACTIVITY') or 'money market' in label:
            if val is not None:
                cash += val
            continue
        q = num(row[cq])
        if not q or not re.match(r'^[A-Z][A-Z0-9.\-/ ]{0,20}$', sym):
            continue
        cost = money(row[ct]) if ct is not None and ct < len(row) else None
        if cost is None and ca is not None and ca < len(row):
            avg = money(row[ca])
            cost = avg * q if avg is not None else None
        out.append({'symbol': sym.replace(' ', '').replace('/', '-'), 'qty': q, 'cost': cost, 'value': val})
    return out, cash


def _import_positions(db, account_id, filename, parsed, sha, stored):
    rows, cash = parsed
    today = market.today().isoformat()
    payload = json.dumps({'positions': rows, 'cash': cash}, allow_nan=False)
    c = db.c
    cur = c.execute('INSERT INTO imports(account_id, filename, broker, rows_total, rows_added, first_date, last_date, '
                    'sha256, stored) VALUES(?,?,?,?,?,?,?,?,?)',
                    (account_id, filename, 'positions', len(rows), len(rows), today, today, sha, stored))
    imp = cur.lastrowid
    c.execute('INSERT INTO raw_rows(account_id, import_id, pos, fp, occ, activity_date, data) '
              'VALUES(?,?,?,?,?,?,?)', (account_id, imp, 0, 'snapshot:' + today, imp, today, payload))
    db.log('import', {'import': imp, 'file': filename, 'positions': len(rows)})
    return {'import_id': imp, 'kind': 'Positions snapshot', 'rows': len(rows), 'added': len(rows), 'skipped': 0,
            'first': today, 'last': today, 'cash': cash, 'unknown_codes': []}


# ---- a Bitcoin wallet's transactions --------------------------------------------------------------------------------
# Sparrow's CSV export of a wallet's transactions: Date (UTC), Label, Value (sats; a send's includes its fee), Balance, Fee,
# Value (USD), Txid. Each transaction is coins moved in or out of the wallet; one that matches a withdrawal from (or a
# deposit to) another of your accounts within three days counts as a move between them (analytics._coin_deals).
_WALLET_COLS = ('date (utc)', 'label', 'value', 'balance', 'fee')


def _wallet_header(first):
    names = [_norm(c) for c in first]
    return tuple(names[:5]) == _WALLET_COLS and 'txid' in names


def parse_wallet(data):
    """[{'date', 'time', 'label', 'sats', 'fee', 'txid'}], oldest first; unconfirmed transactions (no date) are left
    out until they confirm."""
    text = data.decode('utf-8-sig', 'replace')
    rows = list(csv.reader(io.StringIO(text, newline='')))
    names = [_norm(c) for c in rows[0]]
    col = {n: names.index(n) for n in (*_WALLET_COLS, 'txid')}
    out = []
    for r in rows[1:]:
        if not r or not r[0].strip() or r[0].lstrip().startswith('#'):
            continue
        if len(r) < len(names) or not r[col['txid']].strip():
            raise ValueError('Incomplete wallet transaction.')
        when = datetime.strptime(r[col['date (utc)']].strip(), '%Y-%m-%d %H:%M:%S')
        value, fee = r[col['value']].strip(), r[col['fee']].strip()
        if not re.fullmatch(r'[+-]?[0-9]+', value) or fee and not fee.isdecimal():
            raise ValueError('Invalid wallet amount or fee.')
        sats = int(value)
        out.append({'date': when.date().isoformat(), 'time': when.isoformat() + 'Z', 'label': r[col['label']].strip()[:80],
                    'sats': sats, 'fee': int(fee) if fee else None, 'txid': r[col['txid']].strip()})
    out.sort(key=lambda x: x['time'])
    return out


def _import_wallet(db, account_id, filename, rows, sha, stored):
    c = db.c
    cur = c.execute('INSERT INTO imports(account_id, filename, broker, rows_total, rows_added, first_date, last_date, '
                    'sha256, stored) VALUES(?,?,?,?,?,?,?,?,?)',
                    (account_id, filename, 'wallet', len(rows), 0, rows[0]['date'], rows[-1]['date'], sha, stored))
    imp = cur.lastrowid
    added = 0
    for i, r in enumerate(rows):
        cur = c.execute('INSERT OR IGNORE INTO raw_rows(account_id, import_id, pos, fp, occ, activity_date, data) '
                        'VALUES(?,?,?,?,?,?,?)', (account_id, imp, i, f"wallet:{r['txid']}:{r['sats']}", 1, r['date'], json.dumps(r)))
        added += cur.rowcount
    c.execute('UPDATE imports SET rows_added=? WHERE id=?', (added, imp))
    db.log('import', {'import': imp, 'file': filename, 'rows': len(rows), 'added': added})
    return {'import_id': imp, 'kind': 'Bitcoin wallet', 'rows': len(rows), 'added': added, 'skipped': len(rows) - added,
            'first': rows[0]['date'], 'last': rows[-1]['date'], 'unknown_codes': []}


def _wallet_event(r):
    q, label = r['sats'] / 1e8, r.get('label') or ''
    return {'date': r['date'], 'settle': r['date'], 'code': 'WALLET', 'symbol': 'BTC-USD', 'qty': q, 'price': None,
            'amount': 0.0, 'kind': 'transfer_sec', 'sub': 'transfer', 'name': 'Bitcoin', 'note': label, 'ts': r['time'],
            'desc': (('From ' if q > 0 else 'To ') + label) if label else ('Received' if q > 0 else 'Sent')}


def undo_import(db, import_id):
    imp = db.one('SELECT * FROM imports WHERE id=?', (import_id,))
    if not imp or imp['undone']:
        raise ValueError('nothing to undo')
    with db.tx() as c:
        n = c.execute('DELETE FROM raw_rows WHERE import_id=?', (import_id,)).rowcount
        c.execute('UPDATE imports SET undone=1 WHERE id=?', (import_id,))
        db.log('undo import', {'import': import_id, 'rows': n})
    return n


def _ts(v):
    try:
        return datetime.fromisoformat(str(v).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return 0.0


def crypto_sources(db):
    """A visible Robinhood crypto account and the one taxable account funding it, if known."""
    rows = db.q("SELECT id, kind FROM accounts WHERE broker='robinhood' AND NOT hidden ORDER BY id")
    sources = [a['id'] for a in rows if a['kind'] == 'taxable']
    choices = db.setting('crypto_sources', {}) or {}
    result = {}
    for a in rows:
        if a['kind'] == 'crypto':
            source = sources[0] if len(sources) == 1 else choices.get(str(a['id']))
            result[a['id']] = source if source in sources else None
    return result


def choose_crypto_source(db, crypto, source):
    with db.tx():
        if crypto not in crypto_sources(db) or (source is not None and not db.one(
                "SELECT 1 FROM accounts WHERE id=? AND NOT hidden AND broker='robinhood' AND kind='taxable'", (source,))):
            raise ValueError('Choose a visible Robinhood crypto account and its taxable brokerage account.')
        choices = db.setting('crypto_sources', {}) or {}
        if source is None:
            choices.pop(str(crypto), None)
        else:
            choices[str(crypto)] = source
        db.set_setting('crypto_sources', choices)


def _fund_crypto(db, account_id, evs):
    """Infer a transfer only for an unambiguous or explicitly selected pair of accounts."""
    sources = crypto_sources(db)
    if sources.get(account_id) is not None:
        pairs = [(e, 1) for e in evs if e['kind'] == 'trade']
    else:
        pairs = []
        for crypto, source in sources.items():
            if source != account_id:
                continue
            count = db.one("SELECT COUNT(*) AS n FROM accounts WHERE broker='robinhood' "
                           "AND kind='taxable' AND NOT hidden")['n']
            if count == 1:
                # Preserve the existing single-brokerage ledger to the cent. Its brokerage-side
                # deduction comes from SnapTrade fills only, never from uploaded CSV rows.
                rows = db.q("SELECT id, fp, activity_date, data FROM raw_rows WHERE account_id=? AND fp LIKE 'snap:%'", (crypto,))
                trades = (_normalized(r) for r in rows)
            else:
                # An explicit choice funds the same activity that the crypto ledger replays.
                trades = account_events(db, crypto, fund=False)[0]
            pairs.extend((e, -1) for e in trades if e and e['kind'] == 'trade')
    for e, sign in pairs:
        amt = -(e['amount'] or 0) * sign             # a buy (negative amount) moves money into the crypto account
        evs.append({'date': e['date'], 'settle': e['date'], 'code': 'CRYPTOFUND', 'symbol': '', 'qty': None, 'price': None,
                       'amount': amt, 'currency': e.get('currency'), 'kind': 'flow', 'sub': 'crypto_funding', 'pos': -_ts(e.get('ts')) + 0.5, 'import_id': 0,
                       'desc': ('From brokerage cash for ' if sign > 0 else 'To Robinhood Crypto for ') + (e.get('symbol') or 'crypto')})


def _tag_assignments(evs):
    """SnapTrade does not mark the stock leg of an assignment. A buy or sell of 100 shares per contract at the strike on
    the assignment day (or the next) is that leg: tag it so the premium moves into the stock's basis, and run it first."""
    closes = [e for e in evs if e['kind'] == 'option_close' and e['sub'] in ('assigned', 'exercised') and e.get('ts')]
    for c in closes:
        o = c['option']
        d0 = date.fromisoformat(c['date'])
        for e in evs:
            if e['kind'] != 'trade' or e.get('sub') != 'trade' or not e.get('ts') or e['symbol'] != o['underlying'].rstrip('0123456789'):
                continue
            if abs((date.fromisoformat(e['date']) - d0).days) > 3 or e['price'] is None or abs(e['price'] - o['strike']) > 0.005:
                continue
            if abs((e['qty'] or 0) - 100 * (c['qty'] or 1)) > 1e-6:
                continue
            e['sub'] = 'assignment' if c['sub'] == 'assigned' else 'exercise'
            e['assigned_key'] = o['key']
            e['date'] = c['date']
            e['pos'] = c['pos'] + 1                         # just before the close row
            break


def normalize_row(fp, data):
    if fp.startswith('snap:'):
        return snaptrade.normalize(data)
    if fp.startswith('wallet:'):
        return _wallet_event(data)
    return robinhood.normalize(data)


_NORM = {}       # (row id, fingerprint) -> normalized event: stored rows never change, and the model is rebuilt often


def _normalized(r):
    key = (r['id'], r['fp'])
    if key not in _NORM:
        try:
            _NORM[key] = normalize_row(r['fp'], json.loads(r['data']))
        except ValueError as err:
            # An older import may have accepted a malformed amount. Flag the
            # row in the activity and gaps so the owner can replace that file.
            raw = json.loads(r['data']) if not isinstance(err, json.JSONDecodeError) else {}
            if r['fp'].startswith('wallet:') or (r['fp'].startswith('snap:') and not raw.get('option_symbol')):
                raise
            label = (raw.get('Description') or raw.get('Instrument') or raw.get('Trans Code')
                     or raw.get('description') or raw.get('type') or 'statement row')
            _NORM[key] = {'date': r['activity_date'], 'kind': 'other', 'sub': 'invalid',
                          'code': 'INVALID', 'desc': f"Skipped {label.splitlines()[0][:140]}. {err}",
                          'amount': 0, 'qty': None, 'price': None, 'symbol': ''}
    e = _NORM[key]
    if not e:
        return None
    e = dict(e)                                           # callers change events in place
    if e.get('option'):
        e['option'] = dict(e['option'])
    return e


def _unmatched_fills(extra, statement):
    # One order on the statement can have several separate fills at the broker.
    def group(e):
        return e['date'], e['symbol'], e['kind'], e.get('side'), (e.get('option') or {}).get('key')

    groups = {}
    for e in extra:
        if e['kind'] in ('trade', 'option_trade') and e.get('qty'):
            groups.setdefault(group(e), []).append(e)
    used = set()
    for c in statement:
        fills = groups.get(group(c))
        if not fills or len(fills) < 2 or not c.get('qty'):
            continue
        start, total = 0, 0.0
        for i, e in enumerate(fills):
            total += e['qty']
            while start < i and total > c['qty'] + 1e-6:
                total -= fills[start]['qty']
                start += 1
            if i > start and abs(total - c['qty']) < 1e-6:
                batch = fills[start:i + 1]
                amount = sum(x.get('amount') or 0 for x in batch)
                price = sum((x.get('price') or 0) * x['qty'] for x in batch) / total
                if (abs(amount - (c.get('amount') or 0)) > .10 and
                        not (price and c.get('price') and abs(price - c['price']) <= .02)):
                    continue
                used.update(x['row_id'] for x in batch)
                del fills[start:i + 1]
                break
    return [e for e in extra if e['row_id'] not in used]


def account_events(db, account_id, *, fund=True):
    """All stored rows of an account as engine events, plus snapshot-derived events for positions accounts."""
    evs, snaps = [], {}
    # A gap between exports is still broker history. A boundary day may be incomplete.
    # An upload of duplicates owns no history after the original is undone.
    files = db.tuples("SELECT i.first_date, i.last_date FROM imports i WHERE i.account_id=? "
                      "AND i.broker='robinhood' AND i.undone=0 AND i.first_date IS NOT NULL AND i.last_date IS NOT NULL "
                      "AND i.id IN (SELECT import_id FROM raw_rows WHERE account_id=?) ORDER BY i.first_date",
                      (account_id, account_id))
    spans = []
    for a, b in files:
        if spans and a <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], b))
        else:
            spans.append((a, b))
    edges = {d for span in spans for d in span}
    boundary = []
    for r in db.q('SELECT id, import_id, pos, fp, data, activity_date FROM raw_rows WHERE account_id=? '
                  'ORDER BY activity_date, import_id, pos', (account_id,)):
        if r['fp'].startswith('snapshot:'):
            snaps[r['activity_date']] = json.loads(r['data'])  # newest active import wins that day
            continue
        if r['fp'].startswith('snap:'):
            if any(a < r['activity_date'] < b for a, b in spans):
                continue
            if r['activity_date'] in edges:
                boundary.append(r)
                continue
        e = _normalized(r)
        if e:
            e['pos'], e['import_id'], e['row_id'] = r['pos'], r['import_id'], r['id']
            if r['fp'].startswith(('snap:', 'wallet:')):
                e['import_id'] = 0
                e['pos'] = -_ts(e.get('ts'))                  # time order across uploads on the same day
            evs.append(e)
    # boundary days: keep a SnapTrade row only when no CSV row on that day is the same trade or payment
    csv = [e for e in evs if e.get('import_id') and e.get('row_id') is not None]
    taken, extra = set(), []
    for r in boundary:
        e = _normalized(r)
        if not e:
            continue
        twin = None
        for i, c in enumerate(csv):
            if i in taken or c['date'] != e['date'] or (c.get('option') or {}).get('key') != (e.get('option') or {}).get('key'):
                continue
            same_kind = c['kind'] == e['kind'] and c.get('side') == e.get('side') and \
                (c.get('symbol') or '') == (e.get('symbol') or '')
            if same_kind and abs((c.get('qty') or 0) - (e.get('qty') or 0)) < 1e-6 and \
                    (abs((c['amount'] or 0) - (e['amount'] or 0)) <= 0.10 or
                     (c.get('price') and e.get('price') and abs(c['price'] - e['price']) <= 0.02)):
                twin = i
                break
        if twin is None:
            e['pos'], e['import_id'], e['row_id'] = -_ts(e.get('ts')), 0, r['id']
            extra.append(e)
        else:
            taken.add(twin)
    evs.extend(_unmatched_fills(extra, [c for i, c in enumerate(csv) if i not in taken]))
    if fund:
        _fund_crypto(db, account_id, evs)
    # renamed tickers (CEP became XXI): the old symbol's rows count as the new one, whose price history covers both
    aliases = db.setting('symbol_aliases', {}) or {}
    if aliases:
        for e in evs:
            if e.get('symbol') in aliases:
                e['symbol'] = aliases[e['symbol']]
            if e.get('option') and e['option']['underlying'] in aliases:
                e['option'] = dict(e['option'], underlying=aliases[e['option']['underlying']])
    _tag_assignments(evs)
    # share corrections (matching a brokerage's own count): moved in or out on that day at market value
    for a in db.q('SELECT * FROM adjustments WHERE account_id=?', (account_id,)):
        evs.append({'date': a['d'], 'settle': a['d'], 'code': 'ADJ', 'symbol': a['symbol'], 'qty': a['qty'], 'price': None,
                    'amount': 0.0, 'desc': a['note'] or 'share count correction', 'kind': 'transfer_sec', 'sub': 'adjust',
                    'name': '', 'pos': 0, 'import_id': 10 ** 9})
    basis = {}
    prev, prev_cash = {}, 0.0
    last = None
    for d, snap in sorted(snaps.items()):
        cur = {}
        for p in snap['positions']:
            item = cur.setdefault(p['symbol'], {'qty': 0, 'cost': 0, 'value': 0})
            item['value'] = item['value'] + p['value'] if item['value'] is not None and p.get('value') is not None else None
            item['qty'] += p['qty']
            item['cost'] = item['cost'] + p['cost'] if item['cost'] is not None and p.get('cost') is not None else None
        for sym in set(prev) | set(cur):
            old = prev.get(sym, {}).get('qty') or 0
            if old:
                for sp in db.q('SELECT ratio FROM splits WHERE symbol=? AND d>? AND d<=?', (sym, last, d)):
                    old *= sp['ratio'] or 1
            item = cur.get(sym, {})
            qty, value = item.get('qty') or 0, item.get('value')
            px = value / qty if qty and value is not None else None
            dq = qty - old
            if abs(dq) > 1e-9:
                evs.append({'date': d, 'settle': d, 'code': 'SNAP', 'symbol': sym, 'qty': dq, 'price': px,
                            'amount': 0.0, 'desc': 'positions snapshot', 'kind': 'transfer_sec', 'sub': 'snapshot',
                            'name': '', 'pos': 0, 'import_id': 0})
                c_new, c_old = cur.get(sym, {}).get('cost'), prev.get(sym, {}).get('cost') or 0
                if dq > 0 and c_new is not None:
                    basis[(sym, d)] = c_new - c_old if prev.get(sym) else c_new
            elif px is not None:
                # An unchanged share count updates the dated price without creating a transfer.
                evs.append({'date': d, 'settle': d, 'code': 'SNAP', 'symbol': sym, 'qty': 0, 'price': px,
                            'amount': 0.0, 'desc': 'statement price', 'kind': 'snapshot_price', 'sub': 'snapshot',
                            'pos': 0, 'import_id': 0})
        dc = (snap.get('cash') or 0) - prev_cash
        if abs(dc) > 0.005:
            evs.append({'date': d, 'settle': d, 'code': 'SNAP', 'symbol': '', 'qty': None, 'price': None, 'amount': dc,
                        'desc': 'cash in positions snapshot', 'kind': 'flow', 'sub': 'snapshot', 'pos': 0, 'import_id': 0})
        prev, prev_cash, last = cur, snap.get('cash') or 0, d
    return evs, basis
