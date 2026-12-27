"""SnapTrade (free Personal plan): read-only links to your brokerages through each broker's own login.

The Personal key (client id + consumer key from the SnapTrade dashboard) lives in snaptrade.json in the data folder
(owner only; on Windows the consumer key is also encrypted for the Windows account) and never goes back to the page. A Personal key needs no SnapTrade user: requests carry only clientId and timestamp. Every
request is signed: HMAC-SHA256 with the consumer key over the JSON {content, path, query} (keys sorted, no spaces;
path without the query, query exactly as sent, content null without a body), base64, in the Signature header.
Verified against SnapTrade's SDK source and docs (request-signatures, personal-vs-commercial) on 2026-11-19.
Limits: 250 requests a minute, maybe 10 a minute per account; activities refresh once a day, balances and positions
are live (poll at most every 10 minutes).

sync() pulls accounts, balances, positions, option positions and activities:
- activities become rows in raw_rows (fingerprint 'snap:<id>'), normalized by normalize() below. For an account that
  also has uploaded CSV history, the CSV wins up to its last date and SnapTrade fills in after it.
- balances become a confirmed cash balance for the day, so cash lines up with the broker on every sync.
- positions are kept as a snapshot and compared with the console's own share counts (Settings shows differences).
"""
import base64
import hashlib
import hmac
import json
import re
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta

from . import fx, market, paths, secret

BASE = os.environ.get('SNAPTRADE_BASE', 'https://api.snaptrade.com')
PREFIX = ''
DATA = paths.DATA
CONF = os.path.join(DATA, 'snaptrade.json')


class SnapError(Exception):
    pass


def load():
    try:
        with open(CONF, encoding='utf-8') as f:
            conf = json.load(f)
        if conf.get('consumer_key'):
            conf['consumer_key'] = secret.reveal(conf['consumer_key'])
        return conf
    except (OSError, ValueError):
        return {}


def save(conf):
    """Owner-only file; on Windows the consumer key is also encrypted for this Windows account (fin/secret.py)."""
    out = dict(conf)
    if out.get('consumer_key'):
        out['consumer_key'] = secret.protect(out['consumer_key'])
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    fd = os.open(CONF + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(out, f)
    os.replace(CONF + '.tmp', CONF)
    os.chmod(CONF, 0o600)


def public_state():
    c = load()
    return {'has_keys': bool(c.get('client_id') and c.get('consumer_key')), 'client_id': c.get('client_id'),
            'key_tail': (c.get('consumer_key') or '')[-4:], 'registered': bool(c.get('client_id') and c.get('consumer_key')),
            'last_sync': c.get('last_sync'), 'last_error': c.get('last_error')}


class Client:
    def __init__(self, conf=None):
        self.c = conf or load()
        if not (self.c.get('client_id') and self.c.get('consumer_key')):
            raise SnapError('Add your SnapTrade client id and consumer key first.')

    def _sign(self, path, query, body):
        content = json.loads(body) if body else None
        sig = json.dumps({'content': content, 'path': path, 'query': query}, separators=(',', ':'), sort_keys=True)
        mac = hmac.new(self.c['consumer_key'].encode(), sig.encode(), hashlib.sha256).digest()
        return base64.b64encode(mac).decode()

    def request(self, method, path, params=None, body=None, _retry=True):
        q = {'clientId': self.c['client_id'], 'timestamp': str(int(time.time()))}
        for k, v in (params or {}).items():
            if v is not None:
                q[k] = str(v)
        query = urllib.parse.urlencode(q)            # signed exactly as sent
        full = PREFIX + path
        data = json.dumps(body, separators=(',', ':')) if body else None
        headers = {'Signature': self._sign(full, query, data), 'Accept': 'application/json', 'User-Agent': 'basis'}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(BASE + full + '?' + query, data=data.encode() if data else None, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            if e.code == 429 and _retry:
                wait = min(70, int(e.headers.get('Retry-After') or e.headers.get('X-RateLimit-Account-Reset') or 30))
                time.sleep(max(wait, 1))
                return self.request(method, path, params, body, _retry=False)
            msg = e.read(500).decode('utf-8', 'replace')
            try:
                j = json.loads(msg)
                msg = j.get('detail') or j.get('message') or msg
            except ValueError:
                pass
            raise SnapError(f'SnapTrade {e.code}: {str(msg)[:300]}')
        except urllib.error.URLError as e:
            raise SnapError(f'SnapTrade unreachable: {e.reason}')

    # ---- connections ----------------------------------------------------------------------------------------------
    def ensure_user(self):
        """A Personal key has its user built in; nothing to register."""

    def login_url(self, broker=None, reconnect=None):
        body = {'connectionType': 'read', 'darkMode': True}
        if broker:
            body['broker'] = broker
            body['immediateRedirect'] = True
        if reconnect:
            body['reconnect'] = reconnect
        res = self.request('POST', '/snapTrade/login', body=body) or {}
        url = res.get('redirectURI')
        if not url:
            raise SnapError('SnapTrade did not return a connection link.')
        return url

    def connections(self):
        return self.request('GET', '/authorizations') or []

    def delete_connection(self, connection_id):
        return self.request('DELETE', f'/connection/{urllib.parse.quote(connection_id)}')

    def brokerages(self):
        return self.request('GET', '/brokerages') or []

    # ---- account data --------------------------------------------------------------------------------------------
    def accounts(self):
        res = self.request('GET', '/accounts/all') or {}
        return [a for a in (res.get('results') if isinstance(res, dict) else res) or [] if a.get('kind', 'investment') == 'investment']

    def balances(self, acct):
        rows = self.request('GET', f'/accounts/{acct}/balances')
        if not isinstance(rows, list) or any(not isinstance(b, dict) for b in rows):
            raise SnapError('The broker did not return a balance list.')
        return rows

    def positions(self, acct):
        """Stocks, funds, options and crypto in one list (instrument.kind tells them apart)."""
        res = self.request('GET', f'/accounts/{acct}/positions/all')
        rows = res.get('results') if isinstance(res, dict) else res
        # A missing feed cannot establish that all open positions were closed.
        if not isinstance(rows, list) or any(not isinstance(p, dict) for p in rows):
            raise SnapError('The broker did not return a positions list.')
        return rows

    def activities(self, acct, start, end):
        """All activities between two dates (trade_date, inclusive), following pagination."""
        out, offset = [], 0
        while True:
            res = self.request('GET', f'/accounts/{acct}/activities',
                               {'startDate': start, 'endDate': end, 'offset': offset, 'limit': 1000})
            rows = res.get('data') if isinstance(res, dict) else res
            if not isinstance(rows, list) or any(not isinstance(a, dict) or not a.get('id') for a in rows):
                raise SnapError('The broker did not return a complete activity list.')
            out += rows
            pag = res.get('pagination') if isinstance(res, dict) else None
            if not rows and pag and offset < (pag.get('total') or 0):
                raise SnapError('The broker stopped before the last activity.')
            if not pag or not rows or offset + len(rows) >= (pag.get('total') or 0):
                break
            offset += len(rows)
        return out


# ---- normalizing activities into engine events ---------------------------------------------------------------------
_f = fx.amount


def _d(v):
    return (v or '')[:10] or None


CASH_FUNDS = {'SPAXX', 'FDRXX', 'FZFXX', 'SPRXX', 'FCASH', 'SWVXX', 'SNVXX', 'VMFXX', 'SNSXX', 'FTEXX'}


def is_cash_fund(sym, desc=''):
    """Fidelity's core position and other money market sweeps count as cash, not a holding."""
    d = (desc or '').upper()
    return sym in CASH_FUNDS or 'CORE ACCOUNT' in d or 'MONEY MARKET' in d or 'CASH RESERVES' in d


def with_core(cash, core):
    """An account's cash with its core money market fund. Fidelity's balance through SnapTrade already counts the core
    fund (the two match to the cent), so it is added only when the balance is short of it: a broker whose balance
    leaves the fund out."""
    return cash if cash >= core - 0.01 else cash + core


def _sym(a):
    """Ticker as the console prices it (crypto becomes BTC-USD), plus the name."""
    s = a.get('symbol') or a.get('instrument') or {}
    if not isinstance(s, dict):
        return (str(s) or '').upper(), None
    inner = s.get('symbol')
    if isinstance(inner, dict):
        s, inner = inner, inner.get('symbol')
    sym = (inner or s.get('raw_symbol') or '').upper()
    kind = s.get('kind') or ((s.get('type') or {}).get('code') if isinstance(s.get('type'), dict) else s.get('type')) or ''
    if sym and str(kind).lower() in ('crypto', 'crypto_currency', 'cryptocurrency') and not sym.endswith('-USD'):
        sym += '-USD'
    return sym, s.get('description')


def _opt(a):
    o = a.get('option_symbol')
    if not isinstance(o, dict) or not o:
        return None
    und = o.get('underlying_symbol') or {}
    und = (und.get('symbol') if isinstance(und, dict) else und) or ''
    right = str(o.get('option_type') or '').upper()[:1]
    strike = _f(o.get('strike_price'))
    exp = str(o.get('expiration_date') or '')[:10]
    if not (isinstance(und, str) and und.strip() and right in ('C', 'P') and strike and strike > 0 and exp):
        raise ValueError('Incomplete broker option contract.')
    try:
        exp = date.fromisoformat(exp).isoformat()
    except ValueError as err:
        raise ValueError(f'Invalid expiry for {und} {exp} {right} {strike:g}.') from err
    return {'underlying': und.upper(), 'expiry': exp, 'right': right, 'strike': strike,
            'key': f'{und.upper()} {exp} {right} {strike:g}'}


TYPES = {
    'DIVIDEND': ('income', 'dividend'), 'STOCK_DIVIDEND': ('income', 'dividend'), 'INTEREST': ('income', 'interest'),
    'SUBSTITUTE_DIVIDEND': ('income', 'dividend_in_lieu'), 'RETURN_OF_CAPITAL': ('income', 'return_of_capital'),
    'FEE': ('expense', 'fee'), 'TAX': ('expense', 'tax_withheld'), 'CONTRIBUTION': ('flow', 'bank'),
    'DEPOSIT': ('flow', 'bank'), 'WITHDRAWAL': ('flow', 'bank'), 'TRANSFER': ('flow', 'transfer'),
}


def fill_date(a):
    """The day a trade happened. Some brokers stamp an order that waited (a limit order left open for days) with the
    day it was placed, not the day it filled. The settlement date still shows the truth: stocks and options settle one
    business day after the trade (two before May 28, 2024). When that points two or more business days past the
    stamped date, the trade is dated from its settlement. A single day's difference is left alone: holidays and
    after-hours trades explain those."""
    t, s = _d(a.get('trade_date')), _d(a.get('settlement_date'))
    if not t or not s or (a.get('type') or '').upper() not in ('BUY', 'SELL'):
        return t or s
    try:
        td, d = date.fromisoformat(t), date.fromisoformat(s)
    except ValueError:
        return t
    for _ in range(1 if s >= '2024-05-28' else 2):          # count exchange sessions
        d -= timedelta(days=1)
        while not market.trading_day(d):
            d -= timedelta(days=1)
    gap, x = 0, td
    while x < d and gap < 2:                                 # business days from the stamped date to that day
        x += timedelta(days=1)
        gap += market.trading_day(x)
    if gap < 2 and (d <= td or market.trading_day(td)):
        return t
    return d.isoformat()                                     # a stock order stamped on a closed day filled on a later one


def normalize(a):
    t = (a.get('type') or '').upper()
    d = fill_date(a)
    if not d:
        return None
    sym, name = _sym(a)
    desc = a.get('description') or t.title()
    units, price = _f(a.get('units')), _f(a.get('price'))
    fee = abs(_f(a.get('fee')) or 0.0)
    amount = (_f(a.get('amount')) or 0.0) - fee            # the cash that actually moved
    opt = _opt(a)
    ev = {'date': d, 'settle': _d(a.get('settlement_date')) or d, 'ts': a.get('trade_date') if _d(a.get('trade_date')) == d else d, 'code': t,
          'symbol': (opt or {}).get('underlying') or sym, 'qty': abs(units) if units is not None else None,
          'price': price, 'amount': amount, 'desc': desc, 'kind': 'other', 'sub': t.lower(), 'name': name or ''}
    reported = a.get('currency') or fx.money(a.get('price'))[1]
    _, cur = fx.money(a.get('amount'), reported)
    if fx.foreign(cur):
        ev['currency'] = cur
    if t in ('BUY', 'SELL', 'REI'):
        if opt:
            low = desc.lower()
            ot = (a.get('option_type') or '').upper()
            if 'to open' in low or ot.endswith('_TO_OPEN'):
                code = 'BTO' if t == 'BUY' else 'STO'
            elif 'to close' in low or ot.endswith('_TO_CLOSE'):
                code = 'BTC' if t == 'BUY' else 'STC'
            else:
                code = t
            ev.update(kind='option_trade', option=opt, side='buy' if t == 'BUY' else 'sell', code=code)
            return ev
        if is_cash_fund(sym, desc):
            return None                                       # sweep into or out of the core: cash either way
        ev.update(kind='trade', side='sell' if t == 'SELL' else 'buy', sub='drip' if t == 'REI' else 'trade')
        if not ev['amount'] and units and price:
            ev['amount'] = -(abs(units) * price) if ev['side'] == 'buy' else abs(units) * price
        return ev
    if t in ('OPTIONEXPIRATION', 'OPTIONASSIGNMENT', 'OPTIONEXERCISE') and opt:
        ev.update(kind='option_close', option=opt, sub={'OPTIONEXPIRATION': 'expired', 'OPTIONASSIGNMENT': 'assigned',
                                                        'OPTIONEXERCISE': 'exercised'}[t])
        return ev
    if t in ('EXTERNAL_ASSET_TRANSFER_IN', 'EXTERNAL_ASSET_TRANSFER_OUT'):
        q = abs(units or 0) * (1 if t.endswith('_IN') else -1)
        if sym and q:
            ev.update(kind='transfer_sec', qty=q, sub='acat_in' if q > 0 else 'acat_out')
        else:
            ev.update(kind='flow', sub='transfer')
        return ev
    if t in ('CONTRIBUTION', 'WITHDRAWAL') and sym and units:
        # coins or shares moved in or out (crypto deposits and withdrawals)
        ev.update(kind='transfer_sec', qty=abs(units) * (1 if t == 'CONTRIBUTION' else -1), amount=0.0, sub='transfer')
        return ev
    if t in ('TRANSFER', 'JOURNAL') and sym and units and not is_cash_fund(sym, desc):
        # shares moved between brokers (ACATS) or between accounts, reported as a plain transfer with units
        q = units
        if q > 0 and any(w in desc.lower() for w in ('deliver', 'transfer out', 'outgoing', 'sent to')):
            q = -q
        ev.update(kind='transfer_sec', qty=q, amount=0.0, sub='acat_in' if q > 0 else 'acat_out')
        return ev
    if t == 'SPLIT' and sym and units:
        ev.update(kind='split_units', qty=units, amount=0.0)  # shares added (or removed) by a split, cost unchanged
        return ev
    if t == 'ADJUSTMENT':
        if sym and units and units < 0:
            ev.update(kind='trade', side='sell', sub='reorg')  # merger or fractional payout: shares out for cash
            return ev
        if sym and units and units > 0:
            ev.update(kind='transfer_sec', qty=units, amount=0.0, sub='reorg')
            return ev
        ev.update(kind='income' if amount > 0 else 'expense', sub='cash_in_lieu' if amount > 0 else 'fee')
        return ev
    if t in TYPES:
        ev['kind'], ev['sub'] = TYPES[t]
        low = desc.lower()
        if t == 'FEE' and 'margin' in low:
            ev['sub'] = 'margin_interest'
        if t == 'INTEREST' and 'lending' in low:
            ev['sub'] = 'stock_lending'
        if t == 'DIVIDEND':
            ex = a.get('ex_dividend_date') or a.get('ex_date')
            if isinstance(ex, str):
                try:
                    ev['ex_date'] = date.fromisoformat(ex[:10]).isoformat()
                except ValueError:
                    pass
        if t == 'DIVIDEND' and is_cash_fund(sym, desc):
            ev['sub'] = 'interest'
        return ev
    ev['note'] = f'unrecognized SnapTrade type {t!r}'
    return ev


# ---- sync ----------------------------------------------------------------------------------------------------------
def _kind(acct):
    meta = acct.get('meta')
    tags = [acct.get('raw_type'), acct.get('type'), meta.get('type') if isinstance(meta, dict) else None,
            acct.get('display_name'), acct.get('name')]
    t = ' '.join(str(x) for x in tags if x).lower()
    if 'crypto' in t or 'digitalasset' in t or acct.get('raw_type') in ('CRYP', 'DIGITALASSET'):
        return 'crypto'
    if re.search(r'401[\s_(.-]*k', t):
        return '401k'
    if re.search(r'(?<![a-z])hsa(?![a-z])', t) or 'health savings' in t:
        return 'hsa'
    if 'roth' in t:
        return 'roth'
    if re.search(r'(?<![a-z])ira(?![a-z])|(?:trad|traditional|sep|simple)ira', t):
        return 'traditional'
    return 'retirement' if 'retirement' in t else 'taxable'


POSITIONS_MESSAGE = ('Use a separate account for positions statements. '
                     'A broker link already supplies holdings and trades.')


def has_positions(db, aid):
    return bool(db.one("SELECT 1 FROM raw_rows WHERE account_id=? AND fp LIKE 'snapshot:%' LIMIT 1", (aid,))
                or db.one("SELECT 1 FROM imports WHERE account_id=? AND broker='positions' AND NOT undone LIMIT 1", (aid,)))


def has_broker_history(db, aid):
    return bool(db.one('SELECT 1 FROM snap_accounts WHERE account_id=?', (aid,))
                or db.one("SELECT 1 FROM raw_rows WHERE account_id=? AND fp LIKE 'snap:%' LIMIT 1", (aid,))
                or db.one('SELECT 1 FROM snap_snapshots WHERE account_id=? LIMIT 1', (aid,)))


def map_account(db, sa, inst):
    """Keep existing links. A name alone never identifies an account."""
    row = db.one('SELECT account_id FROM snap_accounts WHERE snap_id=?', (sa['id'],))
    if row and row['account_id']:
        return row['account_id']
    kind = _kind(sa)
    broker = (inst or 'brokerage').lower().split()[0]
    eligible = [a['id'] for a in db.q('SELECT * FROM accounts WHERE broker=? AND kind=? AND NOT hidden', (broker, kind))
                if not db.has_records(a)]
    if len(eligible) == 1:
        return eligible[0]
    disp = (sa.get('display_name') or '').strip()
    full = disp if disp.lower().startswith((inst or '').lower()) else f"{inst} {disp}".strip()
    margin = 1 if (sa.get('cash_or_margin') or '').lower() == 'margin' else 0
    return db.add_account(full[:60], broker, kind, margin, 5)


_SYNC = threading.Lock()          # sync and remapping must agree about who owns every row


def _origins(db):
    # Add ownership on the first write. An older row with no link stays with its original account.
    for table in ('imports', 'snap_snapshots', 'balances'):
        if not _tagged(db, table):
            db.x(f'ALTER TABLE {table} ADD COLUMN snap_id TEXT')


def _tagged(db, table):
    return any(r[1] == 'snap_id' for r in db.tuples(f'PRAGMA table_info({table})'))


def latest_snapshot(db, aid):
    """A new link must not inherit the last holdings of a different known link."""
    where = ''
    if _tagged(db, 'snap_snapshots'):
        where = (' AND (snap_id IS NULL OR snap_id IN (SELECT snap_id FROM snap_accounts WHERE account_id=?)'
                 ' OR NOT EXISTS (SELECT 1 FROM snap_accounts WHERE account_id=?))')
    return db.one('SELECT * FROM snap_snapshots WHERE account_id=?' + where + ' ORDER BY id DESC LIMIT 1',
                  (aid, aid, aid) if where else (aid,))


def _move_matching(db, old, target, snap_id, left):
    seen = db.setting('snap_setup', {}) or {}
    entry = seen.get(str(old)) or {}
    if entry.get('snap_id') == snap_id:
        if str(target) in seen:
            raise ValueError('Both accounts have a broker match. Check the two histories before combining them.')
        entry = seen[str(target)] = seen.pop(str(old))

        def move(table, row):
            if table not in ('opening', 'adjustments') or not row or row.get('account_id') != old:
                return False
            if db.one(f'SELECT * FROM {table} WHERE id=?', (row['id'],)) != row:
                return False                         # an owner can edit a match and leave its note intact
            db.x(f'UPDATE {table} SET account_id=? WHERE id=?', (target, row['id']))
            row['account_id'] = target
            return True

        entry['inferred'] = [r for r in entry.get('inferred', []) if move('opening', r)]
        for sym, x in list(entry.get('syms', {}).items()):
            if not move(x.get('table'), x.get('saved')):
                del entry['syms'][sym]
        db.set_setting('snap_setup', seen)
    elif entry:
        left.append('earlier broker matching')
    for table in ('opening', 'adjustments'):
        for sym, rid in db.tuples(f'SELECT symbol, id FROM {table} WHERE account_id=?', (old,)):
            left.append(f'{sym} {table} #{rid}')


def remap(db, snap_id, target):
    """Move only records known to come from this link, even if another link used the account before."""
    with _SYNC, db.tx():
        link = db.one('SELECT account_id FROM snap_accounts WHERE snap_id=?', (snap_id,))
        if not link or not db.one('SELECT id FROM accounts WHERE id=?', (target,)):
            raise ValueError('Unknown link or account.')
        old, left = link['account_id'], []
        if old == target:
            return ''
        if has_positions(db, target) or (old is not None and has_positions(db, old)):
            raise ValueError(POSITIONS_MESSAGE)
        if db.one('SELECT 1 FROM snap_accounts WHERE snap_id<>? AND account_id IN (?,?)', (snap_id, old, target)):
            raise ValueError('Another link shares one of these accounts. Its history cannot be separated safely.')
        if old is not None:
            _origins(db)
            if db.one("SELECT 1 FROM raw_rows a JOIN raw_rows b ON a.fp=b.fp AND a.occ=b.occ "
                      "JOIN imports i ON i.id=a.import_id WHERE a.account_id=? AND b.account_id=? "
                      "AND i.snap_id=? AND a.fp LIKE 'snap:%' LIMIT 1", (old, target, snap_id)):
                raise ValueError('This brokerage history is already in both accounts. No records were moved.')
            db.x("UPDATE raw_rows SET account_id=? WHERE account_id=? AND fp LIKE 'snap:%' AND import_id IN "
                 "(SELECT id FROM imports WHERE account_id=? AND snap_id=?)", (target, old, old, snap_id))
            for table in ('imports', 'snap_snapshots', 'balances'):
                db.x(f'UPDATE {table} SET account_id=? WHERE account_id=? AND snap_id=?', (target, old, snap_id))
            for table, where, label in (('raw_rows', "fp LIKE 'snap:%'", 'broker activities'),
                                        ('imports', "broker='snaptrade'", 'broker imports'),
                                        ('snap_snapshots', '1', 'snapshots'),
                                        ('balances', "kind='cash' AND note='SnapTrade sync'", 'cash confirmations')):
                n = db.one(f'SELECT COUNT(*) AS n FROM {table} WHERE account_id=? AND {where}', (old,))['n']
                if n:
                    left.append(f'{n} {label}')
            _move_matching(db, old, target, snap_id, left)
        db.x('UPDATE snap_accounts SET account_id=? WHERE snap_id=?', (target, snap_id))
        msg = f"Kept on account {old} because ownership is different or uncertain: {', '.join(left)}." if left else ''
        db.log('broker account remapped', {'from': old, 'to': target, 'message': msg})
        return msg


HISTORY_CHECKED = 'snap_history_checked_2'      # _2 (1.0.3): read again after SnapTrade finished loading


def sync(db, log=print, days_back=None):
    """Read every linked account. Returns {'accounts', 'activities', 'new_rows', 'errors', 'refilled', 'loading',
    'rechecked', 'completed'}. Only successful reads count. The completed list leaves out pending history.
    The refilled list names the accounts whose older history was missing and has been read again; loading names
    the accounts SnapTrade is still gathering history for; rechecked is True after a full pass over every account."""
    with _SYNC:
        return _sync(db, log, days_back)


def _validate_read(bal, positions, activities):
    for rows in (bal, positions, activities):
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise SnapError('Incomplete account data. Kept the previous records.')
    for b in bal:
        if _f(b.get('cash')) is None or b.get('buying_power') is not None and _f(b['buying_power']) is None:
            raise SnapError('Incomplete balance. Kept the previous records.')
    for p in positions:
        instrument = p.get('instrument') or {}
        if instrument.get('kind') == 'cash':
            continue
        if _f(p.get('units')) is None:
            raise SnapError('Missing broker quantity.')
        if instrument.get('kind') == 'option':
            if _option_positions([p]) is None:
                raise SnapError('Incomplete option position or unsupported contract size.')
        elif not _sym(p)[0] and not p.get('cash_equivalent'):
            raise SnapError('Missing broker symbol.')
    for a in activities:
        if not a.get('id') or not a.get('type') or not (a.get('trade_date') or a.get('settlement_date')):
            raise SnapError('Incomplete broker activity.')
        for key in ('amount', 'price', 'units', 'fee'):
            if a.get(key) not in (None, '') and _f(a[key]) is None:
                raise SnapError('Invalid amount in broker activity.')
        date.fromisoformat(_d(a.get('trade_date') or a['settlement_date']))
        normalize(a)


def _loading(meta):
    return ((meta.get('sync_status') or {}).get('transactions') or {}).get('initial_sync_completed') is False


def _check_empty(db, aid, bal, positions, cash, net, rates):
    if bal and positions:
        return
    last = latest_snapshot(db, aid)
    if not last:
        return
    if not bal:
        if json.loads(last['balances'] or '[]'):
            raise SnapError('Missing balances. Kept the previous account data.')
        return
    # A total without a currency cannot contradict dollar cash. Some brokers only ever send a total.
    if isinstance(net, dict) and not fx.code(net.get('currency') or net.get('currencyCode') or net.get('code'), None):
        return
    amount, cur = fx.money(net)
    total, missing = fx.in_dollars([(amount, cur)], rates)
    if amount is None or missing or abs(total - cash) <= .01:
        return
    if any(_f(p.get('units')) for k in ('positions', 'options') for p in json.loads(last[k] or '[]')):
        raise SnapError('Empty positions disagree with the account total and cash. Kept the previous account data.')


def _sync(db, log, days_back):
    cl = Client()
    cl.ensure_user()
    conf = cl.c
    summary = {'accounts': 0, 'activities': 0, 'new_rows': 0, 'errors': [], 'refilled': [], 'loading': [], 'rechecked': False}
    today = market.today().isoformat()
    # SnapTrade lists activities newest first. Before 1.0.2 a first sync cut short could keep an account's newest rows
    # without the older ones, and every later sync only looked back a week from the newest row, so the gap stayed; and
    # before 1.0.3 a first sync could run while SnapTrade was still gathering a new connection's history. A desktop
    # copy reads every account's whole history once more to close any such gap.
    full = paths.MODE == 'desktop' and not db.setting(HISTORY_CHECKED)
    conns = {c.get('id'): c for c in cl.connections()}
    completed = []
    for sa in cl.accounts():
        conn = conns.get(sa.get('connection_id')) or {}
        inst = ((conn.get('brokerage') or {}).get('display_name') or (conn.get('brokerage') or {}).get('name')
                or sa.get('institution_name') or 'Brokerage')
        # Serialize the choice and reservation with uploads. Creating a fresh account runs its own transaction.
        with db.lock:
            aid = map_account(db, sa, inst)
            if has_positions(db, aid):
                # Keep an existing mixed account intact, including the previous link and sync metadata.
                name = db.one('SELECT name FROM accounts WHERE id=?', (aid,))
                summary['errors'].append(f"{(name or {}).get('name', inst)} (account {aid}). {POSITIONS_MESSAGE}")
                continue
            num = str(sa.get('masked_account_number') or '')
            # Keep the link visible for retry. A failed read must not replace
            # the last good net value or sync status with fresh account metadata.
            db.x('INSERT OR IGNORE INTO snap_accounts(snap_id, account_id, institution, name, number, kind, authorization_id, meta) '
                 "VALUES(?,?,?,?,?,?,?,'{}')",
                 (sa['id'], aid, inst, sa.get('display_name'), num[-8:], _kind(sa), sa.get('connection_id')))
            link = db.one('SELECT account_id, synced_at, meta FROM snap_accounts WHERE snap_id=?', (sa['id'],))
            if link['account_id'] is None:
                db.x('UPDATE snap_accounts SET account_id=? WHERE snap_id=?', (aid, sa['id']))
        # a connection made minutes ago: SnapTrade lists the holdings at once but gathers the history over a while
        loading = _loading(sa)
        try:
            previous = json.loads(link['meta'] or '{}')
            reloading = bool(link['synced_at'] and _loading(previous))
            if loading and link['synced_at']:
                # Keep the last good totals, but remember to fetch the entire history after a restart.
                previous['sync_status'] = sa['sync_status']
                db.x('UPDATE snap_accounts SET meta=? WHERE snap_id=?', (json.dumps(previous), sa['id']))
                summary['loading'].append(f"{inst} {sa.get('display_name') or sa.get('name') or ''}".strip())
                continue
            bal = cl.balances(sa['id'])
            allpos = cl.positions(sa['id'])
            # activities: from the newest stored SnapTrade row (minus a week) once a sync of this account has finished,
            # else from the start
            tagged = _tagged(db, 'imports')
            had = db.one("SELECT COUNT(*) AS n, MAX(r.activity_date) AS d FROM raw_rows r LEFT JOIN imports i ON i.id=r.import_id "
                         "WHERE r.account_id=? AND r.fp LIKE 'snap:%'" + (" AND (i.snap_id IS NULL OR i.snap_id=?)" if tagged else ''),
                         (aid, sa['id']) if tagged else (aid,))
            if had['d'] and link['synced_at'] and not (full or loading or reloading):
                start = (date.fromisoformat(had['d']) - timedelta(days=7)).isoformat()
            else:
                start = (market.today() - timedelta(days=days_back or 3650)).isoformat()
            acts = cl.activities(sa['id'], start, today)
            _validate_read(bal, allpos, acts)
            pos = [p for p in allpos if ((p.get('instrument') or {}).get('kind') or '') != 'option']
            opts = [p for p in allpos if ((p.get('instrument') or {}).get('kind') or '') == 'option']
            # cash in every currency the account holds, in US dollars at the latest rate
            cash_rows = [fx.money(b.get('cash'), b.get('currency')) for b in bal]
            curs = {c for _, c in cash_rows}
            curs.update(fx.money(b.get('buying_power'), b.get('currency'))[1] for b in bal)
            # Cash and closed contracts are not evidence that a positions response is complete.
            holdings = [p for p in allpos if _f(p.get('units')) and (p.get('instrument') or {}).get('kind') != 'cash'
                        and not p.get('cash_equivalent') and not is_cash_fund(*_sym(p))]
            if not holdings and sa.get('net_value') is not None:
                curs.add(fx.money(sa['net_value'])[1])
            rates = fx.fetch_now(_yahoo(), db, curs)
            cash, missing = fx.in_dollars(cash_rows, rates)
            if missing:
                raise SnapError(f"No exchange rate for {', '.join(sorted(missing))} cash. Kept the previous balance.")
            core = 0.0
            for p in pos:                                     # Fidelity's core money market is cash too
                ps, pdesc = _sym(p)
                if is_cash_fund(ps, pdesc) or p.get('cash_equivalent'):
                    core += (_f(p.get('units')) or 0) * (_f(p.get('price')) or 1.0)
            cash = with_core(cash, core)
            _check_empty(db, aid, bal, holdings, cash, sa.get('net_value'), rates)
            with db.tx() as c:
                stamp = datetime.now().isoformat(timespec='seconds')
                _origins(db)
                db.x('INSERT INTO snap_snapshots(account_id, at, positions, options, balances, snap_id) VALUES(?,?,?,?,?,?)',
                     (aid, stamp, json.dumps(pos), json.dumps(opts), json.dumps(bal), sa['id']))
                if bal:
                    # Older confirmations would count a late trade twice.
                    db.x("DELETE FROM balances WHERE account_id=? AND kind='cash' AND note='SnapTrade sync' AND (snap_id IS NULL OR snap_id=?)", (aid, sa['id']))
                    db.x("INSERT INTO balances(account_id, d, kind, value, note, snap_id) VALUES(?,?,?,?,?,?)",
                         (aid, today, 'cash', cash, 'SnapTrade sync', sa['id']))
                imp = db.x('INSERT INTO imports(account_id, filename, broker, rows_total, rows_added, first_date, last_date, snap_id) '
                           'VALUES(?,?,?,?,?,?,?,?)', (aid, 'SnapTrade sync', 'snaptrade', len(acts), 0, start, today, sa['id']))
                rows = [(aid, imp, i, 'snap:' + str(a['id']), 1, _d(a.get('trade_date')) or _d(a.get('settlement_date')) or today,
                         json.dumps({'_src': 'snaptrade', **a})) for i, a in enumerate(acts) if a.get('id')]
                added = c.executemany('INSERT OR IGNORE INTO raw_rows(account_id, import_id, pos, fp, occ, activity_date, data) '
                                      'VALUES(?,?,?,?,?,?,?)', rows).rowcount
                c.execute('UPDATE imports SET rows_added=? WHERE id=?', (added, imp))
                meta = {k: sa.get(k) for k in ('raw_type', 'cash_or_margin', 'status', 'sync_status', 'net_value', 'balance')}
                info = sa.get('meta')
                meta['type'] = (info.get('type') if isinstance(info, dict) else None) or sa.get('type')
                db.x('UPDATE snap_accounts SET synced_at=?, last_error=NULL, institution=?, name=?, number=?, '
                     'kind=?, authorization_id=?, meta=? WHERE snap_id=?',
                     (None if loading else stamp, inst, sa.get('display_name'), num[-8:], _kind(sa),
                      sa.get('connection_id'), json.dumps(meta, allow_nan=False), sa['id']))
            summary['activities'] += len(acts)
            summary['new_rows'] += added
            if (full or reloading) and had['n'] and added:
                summary['refilled'].append(aid)
            summary['accounts'] += 1
            if loading:
                summary['loading'].append(f"{inst} {sa.get('display_name') or sa.get('name') or ''}".strip())
            else:
                completed.append(sa['id'])
        except (SnapError, OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as e:
            summary['errors'].append(f"{sa.get('institution_name')} {sa.get('name')}: {e}")
            db.x('UPDATE snap_accounts SET last_error=? WHERE snap_id=?', (str(e)[:300], sa['id']))
    if full and completed and not summary['errors'] and not summary['loading']:
        db.set_setting(HISTORY_CHECKED, datetime.now().isoformat(timespec='seconds'))
        summary['rechecked'] = True
    if summary['accounts']:
        conf['last_sync'] = datetime.now().isoformat(timespec='seconds')
    conf['last_error'] = '; '.join(summary['errors'])[:300] or None
    save(conf)
    db.log('snaptrade sync', summary)
    summary['completed'] = completed
    return summary


def _yahoo():
    from .sync import YH
    return YH


def still_loading(db, account_id):
    """True while SnapTrade says it has not finished gathering this account's history."""
    for r in db.q('SELECT meta FROM snap_accounts WHERE account_id=?', (account_id,)):
        if _loading(json.loads(r['meta'] or '{}')):
            return True
    return False


def broker_positions(db, account_id):
    """{symbol: {'qty', 'avg_cost'}} from the latest SnapTrade snapshot of an account, or (None, None)."""
    snap = latest_snapshot(db, account_id)
    if not snap or not snap['positions']:
        return None, None
    positions = json.loads(snap['positions'])
    if not isinstance(positions, list) or any(not isinstance(p, dict) for p in positions):
        return None, None
    out = {}
    for p in positions:
        ins = p.get('instrument') or {}
        sym, desc = _sym(p)
        if ins.get('kind') in ('cash', 'option') or p.get('cash_equivalent') or is_cash_fund(sym, desc):
            continue
        u = _f(p.get('units'))
        if not sym or u is None:
            return None, None
        if u:
            item = out.setdefault(sym, {'qty': 0.0, 'cost': 0.0})
            item['qty'] += u
            avg = _f(p.get('cost_basis'))
            item['cost'] = item['cost'] + avg * u if avg is not None and item['cost'] is not None else None
    return {sym: {'qty': x['qty'], 'avg_cost': x['cost'] / x['qty'] if x['cost'] is not None else None}
            for sym, x in out.items() if x['qty']}, snap['at']


def broker_options(db, account_id):
    """{key: {'option', 'qty', 'price', 'avg_cost'}} for the contracts in the latest SnapTrade snapshot of an account
    (qty in contracts, short below zero; prices per share), or None when there is no snapshot."""
    snap = latest_snapshot(db, account_id)
    if not snap or not snap['options']:
        return None
    return _option_positions(json.loads(snap['options']))


def _option_positions(rows):
    if not isinstance(rows, list):
        return None
    out = {}
    for p in rows:
        if not isinstance(p, dict):
            return None
        u = _f(p.get('units'))
        if u == 0:                              # closed contracts can still appear in the feed
            continue
        ins = p.get('instrument') or {}
        if not isinstance(ins, dict) or not isinstance(ins.get('expiration_date'), str):
            return None
        und = ins.get('underlying') or {}
        und = ((und.get('symbol') or und.get('raw_symbol')) if isinstance(und, dict) else und) or ''
        if not isinstance(und, str) or not und.strip() or str(ins.get('option_type')).upper() not in ('C', 'P', 'CALL', 'PUT'):
            return None
        und, right = und.strip(), ins['option_type'].upper()[0]
        strike, exp = _f(ins.get('strike_price')), _d(ins.get('expiration_date'))
        if not (strike and strike > 0 and exp and u) or ins.get('multiplier') is not None and _f(ins['multiplier']) != 100:
            return None                              # cannot infer which positions are absent
        try:
            date.fromisoformat(exp)
        except ValueError:
            return None
        opt = {'underlying': und.upper(), 'expiry': exp, 'right': right, 'strike': strike,
               'key': f'{und.upper()} {exp} {right} {strike:g}'}
        row = out.setdefault(opt['key'], {'option': opt, 'qty': 0.0, 'price': _f(p.get('price')), 'avg_cost': _f(p.get('cost_basis'))})
        row['qty'] += u
    return out
