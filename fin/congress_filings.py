"""Trades members of Congress report, read from the official filings: the fallback when Capitol Trades fails.

House: the Clerk's yearly index (financial-pdfs/<year>FD.zip) lists every filing; type P is a periodic transaction
report, with the member's name, state and district, the day it was filed and its document number. Each report filed
online is a PDF (ptr-pdfs/<year>/<doc>.pdf) whose table this reads with fin/pdftext.py. Reports filed on paper are
scanned images with no text: they are skipped, counted, and not downloaded again.

Senate: the eFD search (efdsearch.senate.gov). Searching means agreeing to its terms first (a form with a CSRF token),
then asking /search/report/data/ for periodic transaction reports by senators. A report filed online is a web page
with a table of trades; one filed on paper is a set of images: skipped and counted.

Members: the official names are matched to Bioguide IDs (the IDs Capitol Trades uses), party and state with the
congress-legislators data (members now in office), by state and district for the House and by name for the Senate,
then against the members Capitol Trades already gave. A filer matched to nobody is skipped and named in the log.

Each trade comes out in the shape of a Capitol Trades item, so fin/congress.py stores it the same way. A report gives
no price, so there is none here; the share count only when the description gives it ("Purchased 10,000 shares").
"""
import hashlib
import html
import http.cookiejar
import io
import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from html.parser import HTMLParser

from . import pdftext

HOUSE = 'https://disclosures-clerk.house.gov/public_disc'
SENATE = 'https://efdsearch.senate.gov'
LEGISLATORS = ['https://unitedstates.github.io/congress-legislators/legislators-current.json',
               'https://raw.githubusercontent.com/unitedstates/congress-legislators/gh-pages/legislators-current.json',
               'https://theunitedstates.io/congress-legislators/legislators-current.json']
UA = {'User-Agent': 'Mozilla/5.0'}
HOUSE_PAUSE, SENATE_PAUSE = 0.3, 1.0                 # seconds between requests, to go easy on both sites
HOUSE_ASSETS = {'ST': 'stock', 'OP': 'stock-options', 'PS': 'non-public-stock', 'CS': 'corporate-bond', 'EF': 'etf',
                'MF': 'mutual-fund', 'GS': 'government-security', 'CT': 'cryptocurrency', 'RE': 'reit'}
HOUSE_OWNERS = {'SP': 'spouse', 'JT': 'joint', 'DC': 'child'}        # blank: Capitol Trades calls it not-disclosed
HOUSE_LABELS = {'SO': 'Subholding Of', 'D': 'Description', 'C': 'Comments', 'L': 'Location'}
LABEL_RE = re.compile(r'^([A-Z])[a-z]*(?:\s+([A-Z])[a-z]*)?\s*:\s*(.*)$')
DATE_RE = re.compile(r'^(\d{1,2})/(\d{1,2})/(\d{4})$')
TICKER_RE = re.compile(r'^[A-Z][A-Z0-9]{0,5}(?:[.\-/][A-Z0-9]{1,2})?$')
SHARES_RE = re.compile(r'\b(?:purchased|bought|sold|purchase of|sale of)\s+([\d,]+(?:\.\d+)?)\s+shares\b', re.I)
_SKIPWORDS = {'jr', 'sr', 'ii', 'iii', 'iv', 'hon', 'mr', 'mrs', 'ms', 'dr', 'md'}


def _get(url, opener=None, data=None, headers=None, timeout=60):
    req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
    for wait in (3, 10, 0):                           # a slow handshake now and then: try three times
        try:
            return (opener.open if opener else urllib.request.urlopen)(req, timeout=timeout).read()
        except OSError:
            if not wait:
                raise
            time.sleep(wait)


def _iso(s):
    m = DATE_RE.match((s or '').strip())
    if not m:
        return None
    try:
        return datetime(int(m.group(3)), int(m.group(1)), int(m.group(2))).date().isoformat()
    except ValueError:
        return None


def _words(s):
    s = unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().lower()
    return [w for w in re.split(r'[^a-z]+', s) if w and w not in _SKIPWORDS]


def filing(url):
    """What identifies a filing in its link: the House document number or the Senate report id."""
    m = re.search(r'ptr-pdfs/\d{4}/(\d+)\.pdf', url or '') or re.search(r'/view/(?:ptr|paper)/([0-9a-fA-F-]{20,})', url or '')
    return m.group(1).lower() if m else None


def tx_id(chamber, doc, idx):
    """A negative id that stays the same for the same row of the same filing (Capitol Trades' ids are positive)."""
    return -(int.from_bytes(hashlib.sha256(f'{chamber}|{doc}|{idx}'.encode()).digest()[:6], 'big') + 1)


def amount(s):
    """'$1,001 - $15,000' -> (1001, 15000, 8000); 'Over $50,000,000' -> (50000001, None, 50000001). The middle
    is rounded down, as Capitol Trades gives it."""
    nums = [int(x.replace(',', '')) for x in re.findall(r'\$\s*([\d,]+)', s or '') if x.replace(',', '')]
    if not nums:
        return None
    if re.search(r'\bover\b', s, re.I):
        return nums[0] + 1, None, nums[0] + 1
    lo, hi = nums[0], nums[1] if len(nums) > 1 else nums[0]
    return lo, hi, (lo + hi) // 2


def _ticker(s):
    t = (s or '').strip().upper().replace('/', '-').replace('.', '-')
    return t if t and TICKER_RE.match(t) else None


# ---- members -------------------------------------------------------------------------------------------------------
def people(known=(), since=None):
    """Members now in office, then the members Capitol Trades already gave (`known`: dicts of pol_id, name, party,
    chamber, state), as records to match names against. A member gets a record for each seat held since `since` (an
    ISO date), so a report filed from the House by someone now in the Senate still finds them."""
    out, err = [], None
    for url in LEGISLATORS:
        try:
            data = json.loads(_get(url))
            break
        except (OSError, ValueError) as e:
            err, data = e, None
    for p in data or []:
        terms, n = p.get('terms') or [{}], p.get('name') or {}
        seats = []
        for t in reversed([t for t in terms if since and (t.get('end') or '9999') >= since] or terms[-1:]):
            if (t.get('type'), t.get('state'), t.get('district')) not in [(x.get('type'), x.get('state'), x.get('district')) for x in seats]:
                seats.append(t)
        for t in seats:
            party = {'Democrat': 'democrat', 'Republican': 'republican'}.get(t.get('party'), 'other')
            out.append({'id': (p.get('id') or {}).get('bioguide'), 'name': f"{n.get('nickname') or n.get('first') or ''} {n.get('last') or ''}".strip(),
                        'party': party, 'chamber': 'senate' if t.get('type') == 'sen' else 'house', 'state': t.get('state'),
                        'district': t.get('district'), 'last': _words(n.get('last')),
                        'first': set(_words(n.get('first')) + _words(n.get('nickname')) + _words(n.get('middle')))})
    kept = {k['pol_id']: k for k in known if k.get('pol_id')}
    for p in out:                                     # the name and party as Capitol Trades gives them, where it has them
        k = kept.get(p['id'])
        if k:
            p['name'], p['party'] = k.get('name') or p['name'], k.get('party') or p['party']
    seen = {p['id'] for p in out}
    for k in known:
        if k.get('pol_id') and k['pol_id'] not in seen:
            w = _words(k.get('name'))
            out.append({'id': k['pol_id'], 'name': k.get('name'), 'party': k.get('party'), 'chamber': k.get('chamber'),
                        'state': (k.get('state') or '').upper(), 'district': None, 'last': w, 'first': set(w[:-1]), 'loose': True})
    return out, (None if data else err)


def match(pool, chamber, last, first, state=None, district=None):
    """The one member these official names stand for, or None."""
    lw, fw = _words(last), _words(first)
    if not lw:
        return None

    def same_last(p):
        return set(lw) <= set(p['last']) if p.get('loose') else (p['last'] == lw or set(lw) <= set(p['last']) or set(p['last']) <= set(lw))
    pool = [p for p in pool if p['chamber'] == chamber and p['id'] and same_last(p)]
    if state and district is not None:
        c = [p for p in pool if p['state'] == state and p['district'] == district]
        if len(c) == 1:
            return c[0]
    if state:
        pool = [p for p in pool if p['state'] == state]
    strict = [p for p in pool if not p.get('loose')]
    pool = strict or pool
    if len({p['id'] for p in pool}) > 1 and fw:
        pool = [p for p in pool if fw[0] in p['first']] or [p for p in pool if any(f[0] == fw[0][0] for f in p['first'])]
    return pool[0] if len({p['id'] for p in pool}) == 1 else None


# ---- the House -----------------------------------------------------------------------------------------------------
def house_index(year):
    """Every periodic transaction report filed in a year: doc, names, state, district, filed, url."""
    z = zipfile.ZipFile(io.BytesIO(_get(f'{HOUSE}/financial-pdfs/{year}FD.zip')))
    name = next(n for n in z.namelist() if n.lower().endswith('.xml'))
    out = []
    for m in ET.fromstring(z.read(name)):
        f = {c.tag: (c.text or '').strip() for c in m}
        if f.get('FilingType') != 'P' or not f.get('DocID', '').isdigit():
            continue
        sd = f.get('StateDst') or ''
        out.append({'doc': f['DocID'], 'last': f.get('Last'), 'first': f.get('First'), 'state': sd[:2] or None,
                    'district': int(sd[2:]) if sd[2:].isdigit() else None, 'filed': _iso(f.get('FilingDate')),
                    'url': f'{HOUSE}/ptr-pdfs/{f.get("Year") or year}/{f["DocID"]}.pdf'})
    return out


def house_trades(pages):
    """The trades in an e-filed House report, from pdftext.pages(): a list of dicts with owner, asset, type, date,
    amount and the labelled lines under each (Subholding Of, Description, Comments). Returns None when the file has
    no text at all (a scanned report)."""
    if not any(pages):
        return None
    cols, out, cur, done = None, [], None, False
    head = lambda cs: {'Owner', 'Asset', 'Amount'} <= {t for _, t in cs}
    for page in pages:
        wait = any(head(pdftext.cells(line)) for line in page)    # a page with the header: its lines above it are not trades
        for line in page:
            cs = pdftext.cells(line)
            words = {t for _, t in cs}
            if head(cs):                                       # the table's header, on every page
                x = {t: x for x, t in cs}
                cols = [(x.get('ID', 0) - 3, 'id'), (x['Owner'] - 3, 'owner'), (x['Asset'] - 3, 'asset'),
                        (x.get('Transaction', x['Asset'] + 150) - 3, 'type'), (x.get('Date', 0) - 3, 'date'),
                        (x.get('Notification', 0) - 3, 'notified'), (x['Amount'] - 3, 'amount'), (x.get('Cap.', 1e9) - 3, 'gains')]
                cols = sorted(c for c in cols if c[0] > -3 or c[1] == 'id')
                done = wait = False
                continue
            if not cols or done or wait:
                continue
            if cs and cs[0][1].startswith('*'):              # the note under the table: the trades end here
                done = True
                continue
            if words <= {'Type', 'Date', 'Gains >', '$200?'}:
                continue
            by = {}
            for piece in line:
                name = 'id'
                for x, n in cols:
                    if piece[0] >= x:
                        name = n
                by.setdefault(name, []).append(piece)
            text = {k: ' '.join(t for _, t in pdftext.cells(v)) for k, v in by.items()}
            if DATE_RE.match(text.get('date', '').split(' ')[0]):
                cur = {'owner': text.get('owner', ''), 'asset': text.get('asset', ''), 'type': text.get('type', ''),
                       'date': text['date'].split(' ')[0], 'notified': text.get('notified', ''), 'amount': text.get('amount', ''),
                       'labels': [], 'id': text.get('id', '')}
                out.append(cur)
                continue
            if cur is None:
                continue
            if any(k in by for k in ('id', 'owner')):         # something left of the asset column: not part of a trade
                done = True
                continue
            whole = ' '.join(t for _, t in cs)                 # a description is spread across the columns
            m = LABEL_RE.match(whole) if 'asset' in by else None
            if m:                                              # "D: ...", "S O: ..." (small capitals carry no text)
                cur['labels'].append([m.group(1) + (m.group(2) or ''), m.group(3)])
            elif cur['labels']:                                # a long description goes on to the next line
                cur['labels'][-1][1] += ' ' + whole
            else:                                              # the asset name, type or amount wrapped
                for k in ('asset', 'type', 'amount'):
                    if text.get(k):
                        cur[k] = (cur[k] + ' ' + text[k]).strip()
    return out


def house_item(member, f, tx, idx):
    """One House trade in the shape of a Capitol Trades item."""
    a = re.sub(r'\s+', ' ', tx['asset']).strip()
    code = re.search(r'\[([A-Z0-9]{2})\]\s*$', a)
    a = a[:code.start()].strip() if code else a
    tk = re.search(r'\(([^()]{1,12})\)\s*$', a)
    ticker = _ticker(tk.group(1)) if tk else None
    name = (a[:tk.start()] if tk and ticker else a).strip(' -')
    kind = HOUSE_ASSETS.get(code.group(1) if code else '', 'other')
    labels = {k: re.sub(r'\s+', ' ', v).strip() for k, v in tx['labels']}
    comment = ' '.join(f'{HOUSE_LABELS[k]}: {labels[k]}' for k in ('SO', 'D', 'C', 'L') if labels.get(k))
    typ = tx['type'].strip().upper()
    side = 'buy' if typ.startswith('P') else 'sell' if typ.startswith('S') else 'exchange' if typ.startswith('E') else typ.lower() or None
    return _item('house', member, f, idx, tx['date'], side, kind, ticker, name, tx['amount'],
                 HOUSE_OWNERS.get(tx['owner'].strip().upper(), 'not-disclosed'), comment, labels.get('D', ''))


# ---- the Senate ----------------------------------------------------------------------------------------------------
class _Table(HTMLParser):
    """The rows in the table bodies of an eFD report page; in each cell, its own text and the note under it (the grey
    lines: company, description, option terms) apart."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.row, self.cell, self.note, self.depth, self.body = [], None, None, None, 0, False

    def handle_starttag(self, tag, attrs):
        if tag == 'tbody':
            self.body = True
        elif tag == 'tr' and self.body:
            self.row = []
        elif tag == 'td' and self.row is not None:
            self.cell, self.note = [], None
        elif tag == 'div' and self.cell is not None:
            if 'text-muted' in (dict(attrs).get('class') or ''):
                self.note = self.note if self.note is not None else []
                self.depth += 1
            (self.note if self.note is not None else self.cell).append(' ')
        elif tag == 'br' and self.cell is not None:
            (self.note if self.note is not None and self.depth else self.cell).append(' ')

    def handle_endtag(self, tag):
        if tag == 'div' and self.depth:
            self.depth -= 1
            self.note.append(' ')
        elif tag == 'td' and self.cell is not None:
            clean = lambda xs: re.sub(r'\s+', ' ', ''.join(xs or [])).strip()
            self.row.append((clean(self.cell), clean(self.note)))
            self.cell = self.note = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == 'tbody':
            self.body = False

    def handle_data(self, data):
        if self.cell is not None:
            (self.note if self.depth else self.cell).append(data)


def senate_trades(page):
    """The trades on an eFD report page: date, owner, ticker, asset, note, asset type, type, amount, comment."""
    p = _Table()
    p.feed(page)
    out = []
    for r in p.rows:
        if len(r) < 9 or not _iso(r[1][0]):
            continue
        c = [x[0] for x in r]
        out.append({'date': c[1], 'owner': c[2], 'ticker': c[3], 'asset': c[4], 'note': r[4][1], 'asset_type': c[5],
                    'type': c[6], 'amount': c[7], 'comment': '' if c[8] in ('--', '') else c[8]})
    return out


def senate_item(member, f, tx, idx):
    """One Senate trade in the shape of a Capitol Trades item."""
    at = tx['asset_type'].strip().lower()
    kind = 'stock-options' if at == 'stock option' else re.sub(r'[^a-z]+', '-', at).strip('-') or 'other'
    typ = tx['type'].lower()
    side = 'buy' if typ.startswith('purchase') else 'sell' if typ.startswith('sale') else 'exchange' if typ.startswith('exchange') else typ or None
    owner = tx['owner'].strip().lower()
    owner = 'child' if 'child' in owner else owner if owner in ('self', 'spouse', 'joint') else 'not-disclosed'
    comment = ' '.join(x for x in (tx['note'], tx['comment']) if x)
    ticker = _ticker(tx['ticker']) if tx['ticker'] != '--' else None
    tk = re.search(r'\(([^()]{1,12})\)\s*$', tx['asset']) if not ticker and kind == 'stock' else None
    ticker = ticker or (_ticker(tk.group(1)) if tk else None)            # a ticker written into the name: "Electronic Arts Inc. (EA)"
    return _item('senate', member, f, idx, tx['date'], side, kind, ticker, tx['asset'], tx['amount'], owner, comment, comment)


class Senate:
    """A session on the eFD search, with its terms agreed to."""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        page = _get(f'{SENATE}/search/home/', self.op).decode('utf-8', 'replace')
        m = re.search(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"', page)
        if not m:
            raise ValueError('eFD: no agreement form')
        body = urllib.parse.urlencode({'prohibition_agreement': '1', 'csrfmiddlewaretoken': m.group(1)}).encode()
        _get(f'{SENATE}/search/home/', self.op, body, {'Referer': f'{SENATE}/search/home/'})

    def token(self):
        return next((c.value for c in self.jar if c.name == 'csrftoken'), '')

    def reports(self, since):
        """Periodic transaction reports by senators filed since a date: first, last, name, url, paper, filed."""
        out, start = [], 0
        while True:
            body = urllib.parse.urlencode({'start': start, 'length': 100, 'report_types': '[11]', 'filer_types': '[1]',
                                           'submitted_start_date': since + ' 00:00:00', 'submitted_end_date': '',
                                           'candidate_state': '', 'senator_state': '', 'office_id': '', 'first_name': '',
                                           'last_name': '', 'csrfmiddlewaretoken': self.token()}).encode()
            d = json.loads(_get(f'{SENATE}/search/report/data/', self.op, body,
                                {'Referer': f'{SENATE}/search/', 'X-CSRFToken': self.token()}))
            rows = d.get('data')
            if not isinstance(rows, list):
                raise ValueError('eFD: unexpected answer')
            for r in rows:
                m = re.search(r'href="([^"]+)"', r[3] if len(r) > 4 else '')
                if not m:
                    continue
                name = html.unescape(r[2] or '')
                last, _, first = name.partition(',')
                first = re.sub(r'\(.*?\)', '', first).strip() if first else r[0]
                last = last.strip() if first and ',' in name else r[1]
                out.append({'first': first, 'last': last, 'url': urllib.parse.urljoin(SENATE, m.group(1)),
                            'paper': '/paper/' in m.group(1), 'filed': _iso(r[4])})
            start += len(rows)
            if not rows or start >= (d.get('recordsTotal') or 0):
                return out
            time.sleep(SENATE_PAUSE)

    def page(self, url):
        return _get(url, self.op, headers={'Referer': f'{SENATE}/search/'}).decode('utf-8', 'replace')


# ---- both, into items ----------------------------------------------------------------------------------------------
def _item(chamber, member, f, idx, day, side, kind, ticker, name, amt, owner, comment, desc):
    day = _iso(day)
    rng = amount(amt)
    if not day or not rng:
        return None
    shares = SHARES_RE.search(desc or '') if kind == 'stock' else None
    tk = f'{ticker}:US' if ticker else None
    return {'_txId': tx_id(chamber, filing(f['url']), idx), '_politicianId': member['id'], 'chamber': chamber,
            'politician': {'firstName': member['name'], 'lastName': None, 'party': member['party'],
                           '_stateId': (member['state'] or '').lower(), 'chamber': chamber},
            'txDate': day, 'pubDate': f.get('filed') or '', 'txType': side, 'price': None,
            'size': float(shares.group(1).replace(',', '')) if shares else None, 'sizeRangeLow': None if shares else rng[0],
            'value': rng[2], 'owner': owner, 'comment': comment[:600], 'filingURL': f['url'],
            'asset': {'assetType': kind, 'assetTicker': tk}, 'issuer': {'issuerName': name, 'issuerTicker': tk}}


def read(years, have=(), skip=(), known=(), log=print, keep=None):
    """Trades from every report filed in `years` whose filing is not in `have` (already kept) or `skip` (found to be
    scanned before). `keep`, when given, gets each report's trades as soon as they are read. Returns (items, report):
    report counts what was read and skipped, per chamber, and the filers matched to no member (name: reports)."""
    pool, err = people(known, f'{min(years)}-01-01')
    if err:
        log('congress: congress-legislators data unreachable, matching names to members already kept:', str(err)[:120])
    items, rep = [], {'house': {'reports': 0, 'trades': 0, 'scanned': 0, 'unread': 0, 'failed': 0},
                      'senate': {'reports': 0, 'trades': 0, 'scanned': 0, 'unread': 0, 'failed': 0},
                      'unmatched': {}, 'skip': [], 'errors': []}
    have, skip = set(have), set(skip)
    # the House
    try:
        filings = [f for y in years for f in house_index(y)]
    except (OSError, ValueError, KeyError, StopIteration, zipfile.BadZipFile, ET.ParseError) as e:
        filings = []
        rep['skip'] = sorted(skip)                           # keep what was found scanned before
        rep['errors'].append(f'House index: {str(e)[:120]}')
    new = [f for f in filings if filing(f['url']) not in have and filing(f['url']) not in skip]
    if filings:
        log(f'congress: {len(filings)} House reports filed, {len(new)} not kept yet')
    for f in filings:
        key = filing(f['url'])
        if key in have:
            continue
        if key in skip:
            rep['house']['scanned'] += 1
            rep['skip'].append(key)
            continue
        m = match(pool, 'house', f['last'], f['first'], f['state'], f['district'])
        if not m:
            who = f"{f['first']} {f['last']} ({f['state']}{'' if f['district'] is None else f['district']})"
            rep['unmatched'][who] = rep['unmatched'].get(who, 0) + 1
            continue
        try:
            time.sleep(HOUSE_PAUSE)
            txs = house_trades(pdftext.pages(_get(f['url'])))
        except OSError as e:
            rep['house']['failed'] += 1
            rep['errors'].append(f"{f['url']}: {str(e)[:80]}")
            continue
        except Exception:                                    # a PDF this reader cannot follow
            txs = []
        if txs is None:
            rep['house']['scanned'] += 1
            rep['skip'].append(key)
            continue
        got = [x for x in (house_item(m, f, tx, i) for i, tx in enumerate(txs)) if x]
        if not got:
            rep['house']['unread'] += 1
            continue
        rep['house']['reports'] += 1
        rep['house']['trades'] += len(got)
        items += got
        if keep:
            keep(got)
    # the Senate
    try:
        s = Senate()
        time.sleep(SENATE_PAUSE)
        reports = s.reports(f'01/01/{min(years)}')
        log(f"congress: {len(reports)} Senate reports filed, {sum(1 for f in reports if filing(f['url']) not in have)} not kept yet")
    except (OSError, ValueError, KeyError, IndexError) as e:
        s, reports = None, []
        rep['errors'].append(f'Senate search: {str(e)[:120]}')
    for f in reports:
        key = filing(f['url'])
        if key in have:
            continue
        if f['paper']:
            rep['senate']['scanned'] += 1
            continue
        m = match(pool, 'senate', f['last'], f['first'])
        if not m:
            who = f"{f['first']} {f['last']} (Senate)"
            rep['unmatched'][who] = rep['unmatched'].get(who, 0) + 1
            continue
        try:
            time.sleep(SENATE_PAUSE)
            txs = senate_trades(s.page(f['url']))
        except OSError as e:
            rep['senate']['failed'] += 1
            rep['errors'].append(f"{f['url']}: {str(e)[:80]}")
            continue
        except Exception:                                    # a page this reader cannot follow
            txs = []
        got = [x for x in (senate_item(m, f, tx, i) for i, tx in enumerate(txs)) if x]
        if not got:
            rep['senate']['unread'] += 1
            continue
        rep['senate']['reports'] += 1
        rep['senate']['trades'] += len(got)
        items += got
        if keep:
            keep(got)
    return items, rep
