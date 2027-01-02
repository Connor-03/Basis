#!/usr/bin/env python3
"""Basis is a portfolio dashboard built with Python and SQLite.

Both modes listen on this computer only. The owner can enable phone access through Tailscale.
A server copy keeps its configured port and existing data folders. Python changes need a restart.
"""
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import webbrowser
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from fin import paths, restore  # noqa: E402

paths.ensure()
from fin import advice, agent, analytics, bitcoin, briefing, doom, estimate, euphoria, filings, finder, imports, intraday, m2, macro, market, moves, options, phone, push, qr, reconcile, region, servermode, snaptrade, stock, sync, tax, update, valuation, week  # noqa: E402
from fin import edition, fx, release, util
from fin.db import DB  # noqa: E402

DESKTOP = paths.MODE == 'desktop'
SERVICE = bool(os.environ.get('FIN_SERVICE'))             # a home server's service (packaging/linux/install.sh): always on


def _config():
    # Keep old configuration files and their port, but never expose a raw network listener.
    cfg = {}
    if not DESKTOP:
        with open(paths.CONFIG_PATH, encoding='utf-8') as f:
            cfg = json.load(f)
    port = int(sys.argv[sys.argv.index('--port') + 1]) if DESKTOP and '--port' in sys.argv else int(cfg.get('port', 8440))
    return {**cfg, 'port': port, 'binds': ['127.0.0.1'], 'hosts': [f'127.0.0.1:{port}', f'localhost:{port}']}


CONFIG = _config()
DATA = paths.DATA
WEB = os.path.join(HERE, 'web')
db = DB(os.path.join(DATA, 'finance.db'))
agent.SETTINGS = lambda: db.setting('agent', {}) or {}
agent.PORT[0] = CONFIG['port']
MENU = options.Menu(sync.YH, db)
push.init(db)
finder.setup(db)
db.x('CREATE TABLE IF NOT EXISTS daily(d TEXT PRIMARY KEY, net_worth REAL, accounts_total REAL, invested REAL, '
     'day_change REAL, data TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP)')
db.x('CREATE TABLE IF NOT EXISTS live_points(ts REAL PRIMARY KEY, value REAL NOT NULL, session TEXT)')
if 'loan' not in {r['name'] for r in db.q('PRAGMA table_info(live_points)')}:
    db.x('ALTER TABLE live_points ADD COLUMN loan REAL')     # the margin loan at that moment, for the Assets chart
ALERT_DEFAULTS = {'monday_menu': True, 'margin': True, 'margin_threshold': 2000, 'big_move_pct': 5.0, 'doom': True,
                  'weekly': True, 'news': True, 'computer': True, 'btc_calls': True}
STATE = {'started': time.time(), 'data_v': 1, 'quote_v': 0, 'model': None, 'model_key': None, 'model_at': 0, 'menu': None, 'menu_at': 0,
         'sync': {}, 'errors': [], 'seen': time.time()}
JOB = {'running': False, 'step': '', 'error': None, 'done': False, 'waiting': False, 'skip': False}       # the first sync after linking a brokerage
LOCK = threading.Lock()
MENU_LOCK = threading.Lock()
MAX_UPLOAD = 25 * 1024 * 1024


def log(*a):
    print(datetime.now().strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)


# pages anyone can take out of the menu (Data and Settings, Features); the rest have a switch of their own or are core
MENU_PAGES = ('advice', 'market', 'briefing', 'tax', 'assets', 'doom', 'euphoria', 'stock', 'finder', 'week')


def bump(edit=False):
    """The data changed. edit: by hand, on a page, so no page may be shown the model from before it."""
    with MENU_LOCK:
        STATE['data_v'] += 1
        STATE['menu_v'] = STATE.get('menu_v', 0) + 1
        STATE['menu'] = None
        if edit:
            STATE['edit_v'] = STATE['data_v']


def quotes_now():
    """The stored quotes, with the estimates (fin/estimate.py) on the holdings that have one while prices are paused."""
    q = sync.cached_quotes(db)
    for sym, e in estimate.CURRENT['quotes'].items():
        if sym in q:
            q[sym] = {**q[sym], 'est': e}
    return q


def estimate_now(m=None):
    """Work the estimates out again from the stored quotes (after each quote refresh, and when the switch moves)."""
    m = m or model()
    held = [p['symbol'] for p in m['positions']] + [x['symbol'] for x in m['manual'] if x.get('symbol')]
    held = [s for s in dict.fromkeys(held) if not s.endswith('-USD')]
    if estimate.enabled(db):
        estimate.refresh_models(db, sync.YH, held, log=log, linked=[p['symbol'] for p in m['positions'] if p.get('type') == bitcoin.BITCOIN])
        if estimate.session() != 'regular':
            estimate.refresh_bars(sync.YH, log=log)
    q = sync.cached_quotes(db)
    estimate.compute(db, q, held)
    estimate.keep(db, q, held)


def model(force=False, stale_ok=False):
    """The model for the current data and prices. stale_ok: while the background loop is rebuilding it (after new
    prices), return the last one at once instead of waiting, so a page never waits on a rebuild it did not ask for.
    Never one from before the last edit made on a page: an account just switched off would still be in it."""
    today = market.today().isoformat()
    if not force and STATE['model'] is not None and STATE['model_key'] == (STATE['data_v'], STATE['quote_v'], today):
        return STATE['model']
    if stale_ok and not force and STATE['model'] is not None and STATE['model_key'][0] >= STATE.get('edit_v', 0):
        if not LOCK.acquire(blocking=False):
            return STATE['model']
        LOCK.release()
    with LOCK:
        key = (STATE['data_v'], STATE['quote_v'], today)
        if not force and STATE['model'] is not None and STATE['model_key'] == key:
            return STATE['model']
        m = analytics.build(db, quotes_now())
        m['sync'] = STATE['sync']
        m['estimate'] = estimate.summary(m)
        m['bitcoin_on'] = bool(db.setting('bitcoin_on', False))
        m['menu_hidden'] = [x for x in db.setting('menu_hidden', []) or [] if x in MENU_PAGES]
        m['country'], m['country_how'] = region.country(db)
        m['desktop_alerts'] = push.desktop_on(db)
        m['margin_on'], m['margin_how'] = margin_state(m)
        if not m['margin_on']:
            m['margin_off'] = m['margin']                    # kept for Data and Settings; every page and alert sees none
            m['margin'], m['leverage'] = [], None
            if m.get('grades'):                                # and the report card goes on without its margin grade
                m['grades'] = analytics.regrade({k: v for k, v in m['grades']['items'].items() if k != 'margin'})
        m['nfa_advising'] = bool(db.setting('nfa_advising', False))
        STATE['model'], STATE['model_key'], STATE['model_at'] = m, key, time.time()
        return m


SYMBOL_FIELDS = {'keep_uncovered', 'max_contracts', 'calls_above_basis', 'no_puts', 'long_dated', 'note'}


def alert_settings():
    saved = db.setting('alerts', {}) or {}
    return {k: saved.get(k, v) for k, v in ALERT_DEFAULTS.items()}


def option_rules():
    saved = db.setting('option_rules', {}) or {}
    rules = {k: saved.get(k, v) for k, v in options.DEFAULT_RULES.items()}
    symbols = rules.get('symbols') or {}
    rules['symbols'] = {sym: {k: v for k, v in row.items() if k in SYMBOL_FIELDS}
                        for sym, row in symbols.items() if isinstance(row, dict) and SYMBOL_FIELDS.intersection(row)}
    return rules


def save_symbol_rules(old, rows):
    # Removing a stock in the editor clears only the fields shown there.
    if not isinstance(rows, dict) or any(not isinstance(v, dict) for v in rows.values()):
        raise ValueError('Give each stock a set of rules.')
    keep = {}
    for sym, row in (old or {}).items():
        extra = {k: v for k, v in row.items() if k not in SYMBOL_FIELDS} if isinstance(row, dict) else row
        if extra or not isinstance(row, dict):
            keep[sym] = extra
    for sym, row in rows.items():
        sym = sym.upper()
        if sym in keep and not isinstance(keep[sym], dict):
            raise ValueError('This stock has settings from a different version.')
        visible = {k: v for k, v in row.items() if k in SYMBOL_FIELDS}
        if visible:
            keep.setdefault(sym, {}).update(visible)
    return keep


def menu(force=False):
    age = time.time() - STATE['menu_at']
    session = market.session_now()
    max_age = 600 if session == 'regular' else 3600
    with MENU_LOCK:
        if not force and STATE['menu'] is not None and age < max_age:
            return STATE['menu']
        # Take the generation before reading the portfolio. Chain requests can take minutes.
        v = STATE['menu_v'] = STATE.get('menu_v', 0) + 1
    m = model()
    rules = option_rules()
    auto = db.setting('macro_auto', []) or []
    rules['macro_dates'] = sorted(set(rules.get('macro_dates') or []) | {x['d'] for x in auto})
    rules['macro_labels'] = {x['d']: x['label'] for x in auto}
    rules['margin_floor'] = float(alert_settings()['margin_threshold'])   # puts keep the buffer over it
    watch = rules.get('watch') or options.DEFAULT_RULES['watch']
    q = quotes_now()
    prices = analytics.Prices(db, set(watch) | {p['symbol'] for p in m['positions']})
    built = MENU.build(m, q, prices, rules)
    with MENU_LOCK:
        if v == STATE['menu_v']:
            STATE['menu'], STATE['menu_at'] = built, time.time()
    return built


# ---- Basis on a phone (fin/phone.py) and keeping it on (fin/servermode.py) ------------------------------------------
def phone_start():
    try:
        phone.refresh(db, CONFIG['port'])
    except Exception as e:
        log('phone:', e)


def keep_on():
    """Basis stays running after its window closes: Server Mode on, or a home server's service."""
    return SERVICE or servermode.on(db)


def phone_state(local):
    """The phone setup's view: Tailscale here and the phones on the account, the address, what the phone has done."""
    s = phone.saved(db)
    if not local:
        return {'local': False, 'service': SERVICE, 'platform': phone.platform(), 'address': s.get('url')}
    st = phone.status()
    subs = [{'id': r['id'], 'label': r['label'], 'ok': bool(r['last_ok']) or not r['last_error']} for r in db.q('SELECT id, label, last_ok, last_error FROM push_subs')]
    served = [{'host': h, 'port': p} for h, p, lp in phone.served() if lp == CONFIG['port']] if st.get('installed') else []
    return {'allow_changes': s.get('allow_changes') is True,
            'cleanup': not s and bool((db.setting('phone', {}) or {}).get('port')),
            'platform': phone.platform(), 'local': local, 'service': SERVICE, 'tailscale': st, 'links': phone.LINKS,
            'address': s.get('url'), 'host': s.get('host'), 'served': served, 'seen': s.get('seen') or {},
            'alerts': [x for x in subs if x['label'] in ('iPhone', 'iPad', 'Android')],
            'servermode': servermode.status(db) if local and servermode.supported() else {'supported': False}}


def phone_action(b, ua, local):
    act = b.get('action')
    if act == 'seen':                                     # the page, opened on the phone at its address
        phone.seen(db, ua, bool(b.get('home_screen')))
        return {'ok': True}
    if not local:
        raise ValueError('That only works on the computer Basis runs on.')
    if act == 'allow_changes':
        return phone.allow_changes(db, b.get('on'))
    if act == 'serve':
        with phone.LOCK:
            r = phone.serve(CONFIG['port'])
            if r.get('host'):
                phone.remember(db, r)
        if r.get('host'):
            db.log(f"Phone address set: {r['url']}")
        return r
    if act == 'forget':
        phone.forget(db, CONFIG['port'])
        message = 'Phone access is off. Alerts have been removed from all connected phones.'
        db.log('Phone address removed', message)
        return {'ok': True, 'message': message}
    if act == 'open':                                      # a Tailscale page in the computer's own browser
        return open_link(b.get('url'))
    raise ValueError('unknown action')


def _when(t):
    d = datetime.fromtimestamp(t)
    return f"{d.strftime('%a')} {(d.hour + 11) % 12 + 1}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'}"


def _span(sec):
    h = sec / 3600
    return f'{sec / 60:.0f} minutes' if h < 1 else f'{h:.1f} hours' if h < 24 else f'{h / 24:.1f} days'


def computer_alert(title, body):
    """To the phone only: the computer is going (or was) away, so the desktop window can't show it."""
    if not alert_settings().get('computer', True):
        return 0
    try:
        return push.deliver(db, {'title': title, 'body': body, 'url': '/', 'tag': 'computer'}, log=log)
    except Exception as e:
        log('computer alert:', e)
        return 0


COMPUTER = {
    'shutdown': ('This computer is shutting down', 'Basis on your phone can’t load until the computer is back on and someone signs in. Basis tells you when it’s back.'),
    'signout': ('You signed out of Windows', 'Basis stopped with it. Sign back in to start it again.'),
    'sleep': ('This computer is going to sleep', 'Basis on your phone can’t load until it wakes up.'),
    'battery': ('This computer is unplugged', 'It’s running on battery, and Server Mode only keeps it awake while plugged in.'),
}


def computer_event(kind):
    """Windows told basis.pyw it is shutting down, signing out, going to sleep or running on battery."""
    if kind not in COMPUTER and kind not in ('power', 'wake'):
        raise ValueError('unknown event')
    if kind in ('shutdown', 'signout', 'sleep'):
        db.set_setting('stopped', {'why': kind, 'at': time.time()})
    if kind in COMPUTER and keep_on() and (kind != 'battery' or servermode.on(db)):
        title, body = COMPUTER[kind]
        return {'sent': computer_alert(title, body)}
    return {'sent': 0}


def service_stop():
    """A home server's service was told to stop (by systemd: the server shutting down, or someone stopping it)."""
    import subprocess as sp
    try:
        going = sp.run(['systemctl', 'is-system-running'], capture_output=True, text=True, timeout=3).stdout.strip() == 'stopping'
    except Exception:
        going = False
    db.set_setting('stopped', {'why': 'shutdown' if going else 'stop', 'at': time.time()})
    computer_alert('This server is shutting down' if going else 'Basis stopped',
                   'Basis on your phone can’t load until it’s back. Basis tells you when it is.' if going
                   else 'Its service was stopped on the server. Start it again with: systemctl --user start basis')
    sys.exit(0)


def clock_watch():
    """Every 30 seconds: note that Basis is up (the setting 'alive'), and notice a jump in the clock (the computer
    slept). When Basis starts after a long gap that nobody chose (Quit Basis), or wakes, the phone hears it's back."""
    prev = db.setting('alive')
    stop = db.setting('stopped') or {}
    last = time.time()
    time.sleep(20)                                        # the network first
    if prev and keep_on() and time.time() - prev > 600 and not (stop.get('why') == 'quit' and stop.get('at', 0) >= prev - 120):
        why = {'shutdown': ' (the computer shut down)', 'sleep': ' (the computer slept)', 'signout': ' (you signed out)',
               'stop': ' (the service was stopped)'}.get(stop.get('why')) if stop.get('at', 0) >= prev - 120 else ''
        computer_alert('Basis is back on', f"It was off from {_when(prev)} to {_when(time.time())}, about {_span(time.time() - prev)}{why or ''}.")
    while True:
        now = time.time()
        if now - last > 180 and keep_on():
            computer_alert('Basis is back on', f"This computer was asleep from {_when(last)} to {_when(now)}, about {_span(now - last)}.")
        if now - (STATE.get('finder_kick') or 0) >= 1800:
            STATE['finder_kick'] = now
            start_finder_refresh()                        # once used: prices daily, figures as they age
        if now - (STATE.get('alive_at') or 0) >= 60:
            db.set_setting('alive', now)
            STATE['alive_at'] = now
        last = now
        time.sleep(30)


# ---- Basis Advising (fin/advice.py) ---------------------------------------------------------------------------------
def advice_state(force=False):
    """The Basis Advising reads: the scorecard, each account against VOO, the takes and Bitcoin tried on your history.
    Worked out again when the data or prices change, at most every 5 minutes."""
    version = STATE['data_v']
    m = model(stale_ok=True)
    if not m.get('nfa_advising'):
        return {'on': False}
    key = (version, m['today'], STATE['quote_v'])
    c = STATE.get('advice')
    if c and not force and c['key'][:2] == key[:2] and (c['key'] == key or time.time() - c['at'] < 300):
        return c['d']
    dates = m['history']['dates']
    px = analytics.Prices(db, ['BTC-USD'])
    bars = px.bars.get('BTC-USD')
    closes = dict(zip(bars[0], bars[1])) if bars else {}
    btc = [closes.get(d) for d in dates]
    ctx = {}
    try:
        ctx['grades'] = {r['symbol']: r['grade'] for r in stocks_state()['rows'] if r.get('grade')}
    except Exception as e:
        log('advice: grades', e)
    try:
        ctx['cash_held'] = {a['id']: a['held'] for a in options.put_room(m)}
    except Exception as e:
        log('advice: puts', e)
    d = advice.build(m, btc, ctx)
    d.update({'on': True, 'at': datetime.now().isoformat(timespec='seconds'), 'dates': dates})
    STATE['advice'] = {'key': key, 'at': time.time(), 'd': d}
    return d


# ---- background market data ----------------------------------------------------------------------------------------
def margin_state(m):
    """(on, how) for margin: your choice in Data and Settings, else on when an account is a margin account (SnapTrade
    says so, or you marked it) or owes a loan. Off, Basis leaves the loan, leverage, buffer and margin call math out of
    view, the way it does for someone with only cash accounts."""
    picked = db.setting('margin_on')
    if picked in (True, False):
        return picked, 'picked'
    found = [mg['account'] for mg in m['margin']]
    found += [a['name'] for a in m['accounts'] if (a.get('cash') or 0) < -1 and a['name'] not in found]
    return bool(found), ('found: ' + ', '.join(found)) if found else 'none'


def needed_symbols():
    m = model()
    rules = option_rules()
    watch = list(dict.fromkeys((rules.get('watch') or options.DEFAULT_RULES['watch']) + watch_list()))
    held = [p['symbol'] for p in m['positions']] + [x['symbol'] for x in m['manual'] if x.get('symbol')]
    live = [o for o in m['options']['open'] if o.get('status') == 'open']
    occ = [o['occ'] for o in live]
    und = [o['underlying'] for o in live]                 # a contract's stock even when you hold no shares (Glory Days)
    return m, sorted(set(m['symbols_needed']) | set(watch)), list(dict.fromkeys(held + und + watch + occ + analytics.BENCH + analytics.EXTRA + ['^TNX'] + list(estimate.FACTORS)))


def watch_list():
    """Tickers added on a stock's page: graded in the background with your holdings (the setting keeps its first name)."""
    return db.setting('doom_watch', []) or []



# ---- stock analysis (fin/stock.py) --------------------------------------------------------------------------------
SYM_OK = lambda s: bool(s) and len(s) <= 12 and all(ch.isalnum() or ch in '.-^=' for ch in s)


def stock_symbols(m):
    """The stocks the graded list covers: your holdings, your watch list and the ones you looked up lately."""
    out = {}
    for p in m['positions']:
        if SYM_OK(p['symbol']):
            out.setdefault(p['symbol'], 'held')
    for s in watch_list():
        out.setdefault(s, 'watch')
    for s in db.setting('stock_recent', []) or []:
        out.setdefault(s, 'recent')
    return list(out.items())


def stock_ctx(m=None):
    """What every analysis shares: the Doom and Euphoria cycles, VOO, the S&P 500, M2, quotes and your positions."""
    m = m or model()
    if not STATE.get('doom'):
        try:
            build_doom()
        except Exception as e:
            log('doom summary:', e)
    q = quotes_now()
    vd, vc, va = stock.daily(db, 'VOO')
    voo_now = analytics.live_price(q['VOO'], est=False)['live'] if q.get('VOO') else None
    spx = db.tuples("SELECT d, value FROM macro_daily WHERE series='spx' ORDER BY d")
    margins = [(mg, {r['symbol']: r for r in mg['rows'] if r.get('pct') is not None}) for mg in m.get('margin') or ()]
    index_pe = {}
    try:
        for key in ('sp500_pe', 'ndx_pe'):
            r = db.one('SELECT d, value FROM valuation WHERE series=? ORDER BY d DESC LIMIT 1', (key,))
            if r:
                index_pe[key] = r['value']
    except Exception:
        pass                                             # no valuation table yet
    return {'today': market.today().isoformat(), 'doom': STATE.get('doom'), 'euphoria': STATE.get('euphoria'), 'quotes': q,
            'voo': stock.Series(vd, vc, va, voo_now) if vd else None, 'spx': ([r[0] for r in spx], [r[1] for r in spx]),
            'm2': m2.M2(db), 'positions': {p['symbol']: p for p in m['positions']}, 'index_pe': index_pe,
            'margins': margins, 'maintenance': db.setting('maintenance_by_account', {}) or {}}


def stock_quote(sym, ctx):
    q = ctx['quotes'].get(sym)
    if q:
        return q
    at, q = STATE.setdefault('stock_q', {}).get(sym, (0, None))
    if time.time() - at > 60:
        try:
            q = sync.YH.quotes([sym]).get(sym)
        except Exception as e:
            log('stock quote', sym, e)
        STATE['stock_q'][sym] = (time.time(), q)
    return q


def stock_one(sym, ctx, quote=True):
    q = stock_quote(sym, ctx) if quote else ctx['quotes'].get(sym)
    price = analytics.live_price(q, est=False)['live'] if q else None
    p = ctx['positions'].get(sym)
    pos = {k: p.get(k) for k in ('qty', 'value', 'avg_cost', 'gain', 'gain_pct', 'weight', 'vs_m2', 'class')} if p else None
    rate = None
    if ctx.get('margins'):
        rows = []
        for mg, rates in ctx['margins']:
            if sym in rates:
                pct, why = rates[sym]['pct'], rates[sym]['why']
            else:
                holding = {'symbol': sym, 'price': price, 'class': 'Stock', 'name': '', **(p or {})}
                over = (ctx.get('maintenance') or {}).get(str(mg['account_id']), {})
                pct, why = analytics._maint_pct(holding, over, mg.get('scale'))
            rows.append({'account': mg['account'], 'account_id': mg['account_id'], 'rate': pct, 'why': why})
        strict = max(r['rate'] for r in rows)
        rate = {'rate': strict, 'yours': any(r['rate'] == strict and r['why'] == 'your rate' for r in rows), 'rows': rows}
    return stock.analyze(db, sym, {**ctx, 'price': price, 'quote': q, 'position': pos, 'margin_rate': rate})


def stock_state(sym):
    """One symbol's full analysis, fetching from Yahoo and the SEC whatever is stale first."""
    sym = (sym or '').strip().upper()
    if not SYM_OK(sym):
        raise ValueError('symbol')
    tries = [sym] + ([sym + '-USD'] if '-' not in sym and '^' not in sym and len(sym) <= 5 else [])
    for cand in tries:
        stock.refresh(db, sync.YH, cand, log=log)
        if db.one('SELECT d FROM stock_daily WHERE symbol=? LIMIT 1', (cand,)):
            sym = cand
            break
    else:
        return {'error': f'Yahoo has no prices for {sym}. Check the ticker.'}
    # its filings, beside the rest: a first read takes a few seconds, and the page asks again when it takes longer
    th = threading.Thread(target=lambda: stock.refresh_filings(db, sym, log), daemon=True)
    th.start()
    stock.refresh(db, sync.YH, 'VOO', log=log, news=False)
    ctx = stock_ctx()
    th.join(12)
    a = stock_one(sym, ctx)
    if a.get('empty'):
        return {'error': f'Yahoo has no current price for {sym}.'}
    a['filings_wait'] = th.is_alive()
    if sym not in {p['symbol'] for p in model()['positions']}:
        recent = [sym] + [s for s in db.setting('stock_recent', []) or [] if s != sym]
        db.set_setting('stock_recent', recent[:12])
    a['in_watch'] = sym in watch_list()
    a['grade_rules'] = [{'key': k, 'label': lb, 'rule': r} for k, lb, r, _, _ in stock.GRADES]
    STATE['stocks'] = None
    return a


def stocks_state():
    """Every stock in the graded list, from what is already fetched (the rest is fetched in the background)."""
    m = model()
    c = STATE.get('stocks')
    if c and c['data_v'] == STATE['data_v'] and time.time() - c['at'] < 120:
        return c['d']
    syms = stock_symbols(m)
    if not STATE.get('stock_running'):
        start_stock_refresh(m)
    ctx = stock_ctx(m)
    rows, waiting = [], []
    for sym, src in syms:
        if not stock.fetched(db, sym):
            waiting.append(sym)
            continue
        try:
            a = stock_one(sym, ctx, quote=False)
        except Exception as e:
            log('stock', sym, e)
            continue
        if not a.get('empty'):
            rows.append({**stock.brief(a), 'source': src})
    d = {'rows': rows, 'waiting': waiting, 'loading': bool(STATE.get('stock_running')),
         'grade_rules': [{'key': k, 'label': lb, 'rule': r} for k, lb, r, _, _ in stock.GRADES]}
    STATE['stocks'] = {'data_v': STATE['data_v'], 'at': time.time(), 'd': d}
    return d


BRIEFING = os.path.join(DATA, 'briefing')
briefing.IMG_DIR = BRIEFING


def start_briefing_refresh():
    """The Briefing's news (fin/briefing.py) in its own thread."""
    if STATE.get('briefing_running'):
        return
    STATE['briefing_running'] = True
    STATE['briefing_at'] = time.time()

    def run():
        try:
            briefing.refresh(db, model(stale_ok=True), sync.YH, log=log)
        except Exception as e:
            log('briefing:', e)
        finally:
            STATE['briefing_running'] = False
        try:
            news_alerts()
        except Exception as e:
            log('news alerts:', e)
    threading.Thread(target=run, daemon=True).start()


def briefing_built():
    """The ranked news (fin/briefing.py build), kept until a new pull, new data or five minutes on."""
    key = ((db.setting('briefing', {}) or {}).get('at'), STATE['data_v'], int(time.time() // 300))
    c = STATE.get('brief_built')
    if c and c[0] == key:
        return c[1]
    d = briefing.build(db, model(stale_ok=True), {})
    STATE['brief_built'] = (key, d)
    return d


def briefing_state(sym=None):
    """The Briefing page: the indexes (two minutes old at most) and the ranked news; a pull starts when the last is an
    hour old. sym: only the stories on one holding (the holding sheet and the stock page)."""
    if sym:
        d = briefing_built()
        return {'symbol': sym, 'stories': [x for x in d['positions'] if x['symbol'] == sym or sym in (x.get('others') or ())],
                'updated': d.get('updated')}
    q = STATE.get('brief_q')
    if not q or time.time() - q[0] > 120:
        try:
            q = STATE['brief_q'] = (time.time(), sync.YH.quotes([s for s, _ in briefing.INDEXES]))
        except Exception as e:
            log('briefing quotes:', e)
            q = q or (0, {})
    d = dict(briefing_built())
    d['indexes'] = briefing.indexes(q[1])
    if time.time() - (d.get('updated') or 0) > 3600:
        start_briefing_refresh()
    d['running'] = bool(STATE.get('briefing_running'))
    return d


NEWS_LABELS = {'Bankruptcy', 'Earnings', 'Guidance', 'Deal', 'Offering', 'Legal', 'Leadership', 'Short report', 'Downgrade', 'Upgrade',
               'Dividend', 'Split', 'Index', 'Layoffs', 'Bitcoin buy', 'Big move'}
NEWS_TOP, NEWS_SIG, NEWS_HOURS, NEWS_PER_DAY = 10, 0.9, 12, 3


def news_alerts():
    """A phone alert for real news on one of your 10 biggest holdings (an event, not a round-up), from the last 12
    hours: once per holding, kind of news and day, three a day at most. The first time, what is already out is only
    marked as seen, so turning alerts on doesn't set off a burst."""
    cfg = alert_settings()
    if not cfg.get('news') or not push.listening(db):
        return 0
    d = briefing_built()
    now = time.time()
    today = market.eastern_now().date().isoformat()
    st = db.setting('news_alerts', {}) or {}
    sent = st.get('n', 0) if st.get('day') == today else 0
    first = not db.one("SELECT key FROM push_sent WHERE key LIKE 'news:%' LIMIT 1")
    n = 0
    for x in d['positions']:
        if not first and sent + n >= NEWS_PER_DAY:
            break
        if x['rank'] > NEWS_TOP or x['significance'] < NEWS_SIG or x['label'] not in NEWS_LABELS or now - x['at'] > NEWS_HOURS * 3600:
            continue
        key = f"news:{briefing._eastern_day(x['at'])}:{x['symbol']}:{x['label']}"      # the story's own day: no repeat after midnight
        if first:
            db.x('INSERT OR IGNORE INTO push_sent(key) VALUES(?)', (key,))
            continue
        move = f" ({x['move'] * 100:+.1f}% that day)" if x.get('move') is not None and abs(x['move']) >= 0.01 else ''
        if push.once(db, key, {
                'title': f"{x['symbol']}: {x['label'].lower() if x['label'] != 'Big move' else 'big move'}{move}",
                'body': f"{x['title']} ({x['source']})", 'url': '/briefing?s=' + urllib.parse.quote(x['symbol']), 'tag': 'news:' + x['symbol']}, log=log):
            n += 1
    if n:
        db.set_setting('news_alerts', {'day': today, 'n': sent + n})
    return n


def week_state(mon=None):
    """The Weekly Review (fin/week.py) for the week starting mon (a Monday), by default the newest that has ended."""
    m = model(stale_ok=True)
    today = m['today']
    weeks, dflt = week.weeks(m['history']['dates'], today)
    if not weeks:
        return {'weeks': [], 'empty': True}
    mon = mon if mon in weeks else (dflt.isoformat() if hasattr(dflt, 'isoformat') else dflt) or weeks[0]
    key = STATE['data_v']
    c = STATE.get('week_px')
    if not c or c[0] != key:
        syms = {p['symbol'] for p in m['positions']} | {t['symbol'] for a in m['accounts'] for t in a.get('trades') or ()} | {s for s, _ in week.BENCH}
        c = STATE['week_px'] = (key, analytics.Prices(db, syms))
    q = quotes_now()
    live = {s: analytics.live_price(q[s], est=False)['live'] for s, _ in week.BENCH if q.get(s)}
    try:
        rows = briefing_built()['positions']
    except Exception as e:
        log('week stories:', e)
        rows = []
    fri = (date.fromisoformat(mon) + timedelta(days=4)).isoformat()
    d = week.review(m, c[1], mon, today, live, (m.get('m2') or {}).get('yoy'), week.top_stories(rows, mon, fri))
    d['weeks'] = weeks
    d['default'] = dflt.isoformat() if hasattr(dflt, 'isoformat') else dflt
    return d


def week_peek():
    """The week just ended, for a card on Home until it is opened or dismissed (setting week_seen)."""
    m = model(stale_ok=True)
    weeks, dflt = week.weeks(m['history']['dates'], m['today'])
    mon = dflt.isoformat() if hasattr(dflt, 'isoformat') else dflt
    if not mon or db.setting('week_seen') == mon:
        return {'show': False}
    d = week_state(mon)
    if d.get('empty') or d.get('current'):
        return {'show': False}
    return {'show': True, 'week': mon, 'end': d['end'], 'ret': d['ret'], 'gain': d['gain'], 'bench': d['bench'], 'm2': d['m2'],
            'm2_gain': d.get('m2_gain'), 'movers': [{'symbol': x['symbol']} for x in sorted(d['movers'], key=lambda x: -abs(x['gain']))[:3]]}


def week_line(d):
    """One line for the phone: the return against the S&P 500, the Nasdaq-100 and M2, and the holdings that moved it."""
    vs = ', '.join(f"{b['label']} {b['ret'] * 100:+.1f}%" for b in d['bench'])
    if d.get('m2') is not None:
        vs += f", M2 {d['m2'] * 100:+.1f}%"
    big = sorted(d['movers'], key=lambda x: -abs(x['gain']))[:3]
    return f"You {d['ret'] * 100:+.1f}% ({vs})." + (f" Moved it most: {', '.join(x['symbol'] for x in big)}." if big else '')


def start_finder_refresh(force=False):
    """The Stock Finder's data (fin/finder.py) in its own thread: every stock's quote when a day old, the weekly lists,
    then company numbers one stock a second, yours and your categories first. Only once the finder has been opened."""
    if os.environ.get('BASIS_TEST') or STATE.get('finder_running') or not db.setting('finder_used', False):
        return
    st = db.setting('finder', {}) or {}
    lists_at = (db.setting('finder_lists', {}) or {}).get('at')
    STATE['finder_running'] = True
    STATE['finder_progress'] = None

    def run():
        try:
            if force or finder._age_hours(st.get('prices_at')) > finder.PRICE_HOURS or st.get('prices_v') != finder.PRICES_V:
                STATE['finder_step'] = 'prices'
                finder.refresh_prices(db, sync.YH, log=log)
            if force or finder._age_hours(lists_at) > finder.LIST_DAYS * 24:
                STATE['finder_step'] = 'lists'
                finder.refresh_lists(db, sync.YH, log=log)
            if finder._age_hours((db.setting('finder_gdp', {}) or {}).get('at')) > 7 * 24:
                try:                                      # GDP for the market-to-GDP number, once a week
                    db.set_setting('finder_gdp', {**finder.fetch_gdp(), 'at': finder._now()})
                except Exception as e:
                    log('stock finder GDP:', e)
            STATE['finder_step'] = 'facts'
            STATE['finder_rows'] = None
            picks = set((db.setting('finder_prefs', {}) or {}).get('cats') or [])
            rows = finder.build(db, finder_held())
            rows.sort(key=lambda r: ('owned' not in r['cats'], not (picks & set(r['cats'])), -(r.get('cap') or 0)))

            def prog(i, n):
                STATE['finder_progress'] = (i, n)
            finder.crawl(db, sync.YH, [r['sym'] for r in rows], log=log, progress=prog)
        except Exception as e:
            log('stock finder:', e)
        finally:
            STATE['finder_running'] = False
            STATE['finder_step'] = None
            STATE['finder_rows'] = None
    threading.Thread(target=run, daemon=True).start()


def finder_held():
    try:
        return [p['symbol'] for p in model(stale_ok=True).get('positions') or [] if (p.get('qty') or 0) > 0]
    except Exception:
        return []


def finder_rows():
    """Every stock built (fin/finder.py build), kept until new data, or 30 seconds while numbers are coming in."""
    st = db.setting('finder', {}) or {}
    key = (st.get('prices_at'), (db.setting('finder_lists', {}) or {}).get('at'), STATE['data_v'],
           int(time.time() // 30) if STATE.get('finder_running') else 0)
    hit = STATE.get('finder_rows')
    if hit and hit[0] == key:
        return hit[1]
    rows = finder.build(db, finder_held())
    STATE['finder_rows'] = (key, rows)
    return rows


def finder_state(qs):
    """The Stock Finder page: the stocks for the picks in qs (or the saved ones), the counts per category, how
    expensive the market is, the Doom Dashboard's fear and how far the data has come."""
    if not db.setting('finder_used', False):
        db.set_setting('finder_used', True)
    start_finder_refresh()
    prefs = db.setting('finder_prefs', {}) or {}
    cats = [c for c in (qs['cats'] if 'cats' in qs else ','.join(prefs.get('cats') or [])).split(',') if c]
    lens = qs.get('lens') or prefs.get('lens') or 'big'
    lens = lens if lens in finder.LENSES else 'big'
    mode = qs.get('mode') or prefs.get('mode') or 'only'
    own = qs.get('own') or prefs.get('own') or 'show'
    try:
        earn = int(qs['earn']) if qs.get('earn') not in (None, '') else int(prefs.get('earn') or 0)
    except ValueError:
        earn = 0
    try:
        budget = float(qs['budget']) if qs.get('budget') else None
    except ValueError:
        budget = None
    rows = finder_rows()
    kinds = finder.facets(rows)
    if rows:                                              # a saved pick no stock is in any more is left out
        cats = [c for c in cats if c in kinds]
    dooms = finder.extras(db, 'doom')
    for r in rows:                                        # kept doom-era values, when fresh
        r['doom'] = dooms.get(r['sym'])
    mine = finder.clean_mine(db.setting('finder_mine', {}))
    res = finder.query(rows, cats, mode, lens, budget, own, qs.get('q', ''), min(400, int(qs.get('limit') or 100)),
                       earn_days=earn or None, mine=mine)
    st = db.setting('finder', {}) or {}
    facts = finder.fresh_count(db)
    try:
        val = valuation.summary(db)
        market_val = [{'key': k, 'name': v['name'], 'current': v['current'], 'verdict': (v['windows'].get('20') or {}).get('verdict')}
                      for k, v in val['series'].items() if k in ('sp500_pe', 'cape', 'ndx_pe')]
    except Exception:
        market_val = []
    gdp = finder.market_to_gdp(rows, db.setting('finder_gdp', {}) or {})
    fear = None
    try:
        if not STATE.get('doom'):
            build_doom()
        now = (STATE.get('doom') or {}).get('now') or {}
        if now.get('score') is not None:
            fear = {'score': now['score'], 'label': doom.label(now['score']), 'high': now['score'] >= finder.FEAR_HIGH}
    except Exception as e:
        log('stock finder doom:', e)
    return {'rows': [finder.slim(r) for r in res['rows']], 'total': res['total'], 'all': len(rows),
            'facets': kinds, 'themes': {k: {'label': t['label'], 'about': t.get('about')} for k, t in finder.themes().items()},
            'cats': cats, 'lens': lens, 'mode': mode, 'own': own, 'budget': budget,
            'earn': earn, 'cols': prefs.get('cols'), 'mine': mine,
            'mine_limits': [{'key': k, 'label': t, 'way': w, 'unit': u} for k, t, _, w, u in finder.MINE_LIMITS],
            'mine_sorts': [{'key': k, 'label': t} for k, t, _, _ in finder.MINE_SORTS],
            'peer_bar': finder.PEER_BAR, 'fear': fear, 'gdp': gdp,
            'market': market_val,
            'status': {'prices_at': st.get('prices_at'), 'lists_at': (db.setting('finder_lists', {}) or {}).get('at'),
                       'facts': facts, 'running': bool(STATE.get('finder_running')), 'step': STATE.get('finder_step'),
                       'progress': STATE.get('finder_progress')}}


def finder_extras(qs):
    """Doom-era values for the stocks on screen: what is kept now, and the rest read in the background (at most
    finder.EXTRAS_MAX a request, one reading at a time)."""
    syms = [x for x in (qs.get('doom') or '').upper().split(',') if SYM_OK(x)][:finder.EXTRAS_MAX]
    have = finder.extras(db, 'doom', syms)
    todo = [x for x in syms if x not in have]
    stuck = time.time() - (STATE.get('finder_extras_at') or 0) > 600       # a reading that hung never blocks the next
    if todo and (not STATE.get('finder_extras_running') or stuck):
        STATE['finder_extras_running'], STATE['finder_extras_at'] = True, time.time()

        def run():
            try:
                ctx = stock_ctx(model(stale_ok=True))
                for x in todo:
                    try:
                        stock.refresh(db, sync.YH, x, log=log, news=False)
                        stock.refresh_filings(db, x, log)
                        data = finder.doom_of(stock_one(x, ctx))
                    except Exception as e:
                        log('stock finder doom-era value', x, str(e)[:80])
                        data = None
                    finder.keep_extra(db, 'doom', x, data)
            finally:
                STATE['finder_extras_running'] = False
        threading.Thread(target=run, daemon=True).start()
    return {'doom': have, 'pending': bool(todo) or bool(STATE.get('finder_extras_running'))}


def finder_compare(qs):
    """2 to 4 stocks side by side, whatever the page's picks: every number."""
    syms = [x for x in (qs.get('syms') or '').upper().split(',') if SYM_OK(x)][:4]
    by = {r['sym']: r for r in finder_rows()}
    dooms = finder.extras(db, 'doom', syms)
    out = []
    for x in syms:
        r = by.get(x)
        if r:
            out.append({**finder.slim(r), 'doom': dooms.get(x)})
    return {'rows': out}


def filing_of(sym):
    """A bitcoin company's coins, debts and shares from its own SEC filing (fin/filings.py), when Basis has read it."""
    return filings.treasury(filings.kept(db, sym), db.tuples('SELECT d, ratio FROM splits WHERE symbol=? ORDER BY d', (sym,)))


def bitcoin_state(force=False, lite=False):
    """The Bitcoin page (fin/bitcoin.py), kept a minute: sats held, the stack, and covered
    calls on the bitcoin held in shares. Refresh reads the published figures again.
    Only while the Bitcoin tab is switched on (setting bitcoin_on)."""
    if not db.setting('bitcoin_on', False):
        return {'on': False}
    hit = STATE.get('bitcoin') or (STATE.get('bitcoin_lite') if lite else None)
    version = (STATE['data_v'], market.today(), market.session_now(), db.setting('btc_stack_start', 0))
    if hit and not force and time.time() - hit[0] < 60 and hit[1] == version:
        return hit[2]
    m = model()
    rules = option_rules()
    if force:
        MENU.cache.clear()
        bitcoin.forget()
    d = bitcoin.state(db, sync.YH, m, quotes_now(), MENU, rules, lite=lite, filing_of=filing_of)
    try:
        # An older request can finish after an account was hidden.
        with db.lock:
            if version[0] == STATE['data_v'] and version[-1] == db.setting('btc_stack_start', 0):
                bitcoin.record_stack(db, d)
    except Exception as e:
        log('stack reading:', e)
    if lite:
        STATE['bitcoin_lite'] = (time.time(), version, d)
        return d
    d['btc_calls_alert'] = alert_settings().get('btc_calls', True)
    STATE['bitcoin'] = (time.time(), version, d)
    return d


def start_stock_refresh(m):
    syms = ['VOO'] + [s for s, _ in stock_symbols(m)]
    if STATE.get('stock_running'):
        return
    STATE['stock_running'] = True

    def run():
        filings.quiet.on = True                          # a page you open goes first
        try:
            n = 0
            for s in syms:
                try:
                    new = stock.refresh(db, sync.YH, s, log=log, news=False)
                    stock.refresh_filings(db, s, log)
                    if new:
                        n += 1
                        if n % 10 == 0:
                            STATE['stocks'] = None       # the list fills in as it goes
                except Exception as e:
                    log('stock', s, e)
            if n:
                STATE['stocks'] = None
        finally:
            STATE['stock_running'] = False
    threading.Thread(target=run, daemon=True).start()


def _attempt(name, fn, *args, **kwargs):
    """An unavailable feed must not cancel unrelated work."""
    try:
        return fn(*args, **kwargs)
    except Exception as e:
        log(name, e)
        STATE['errors'].append(f"{datetime.now():%H:%M} {name}: {str(e)[:200]}")
        del STATE['errors'][:-10]
        return None


def _split_gaps(m, quotes):
    gaps = set()
    for p in m.get('positions') or ():
        sym = p['symbol']
        if p.get('qty') and not sym.endswith('-USD') and sync.split_gap(db, sym, quotes.get(sym) or {}):
            gaps.add(sym)
    return gaps


def _refresh_quotes(m, live, estimates=True):
    # Session follows the exchange clock even when the feed fails. Only
    # a real response earns a new timestamp and a Live chart reading.
    try:
        q = sync.quotes(db, live)
        if not q:
            raise ValueError('No quotes returned.')
        STATE['sync'].update(quotes=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                             quote_count=len(q), quotes_failed=False)
    except Exception:
        STATE['sync'].update(quote_count=0, quotes_failed=True)
        raise
    finally:
        STATE['sync']['session'] = market.session_now()
        STATE['quote_v'] += 1
    gaps = _split_gaps(m, sync.cached_quotes(db))
    if gaps:
        first = db.one(f"SELECT MIN(d) AS d FROM prices WHERE symbol IN ({','.join('?' * len(gaps))})", tuple(gaps))['d']
        if sync.history(db, sorted(gaps), first, force=True, log=log):
            bump()
        if _split_gaps(m, sync.cached_quotes(db)):
            return q                              # try again next refresh, never chart mixed units
    if estimates:
        _attempt('estimate', estimate_now, m)
        STATE['quote_v'] += 1
        record_live(market.session_now())
    return q


def _background(active):
    """Start due jobs independently. Only the scheduling thread touches active."""
    now, et = time.time(), market.eastern_now()
    session = market.session_at(et)
    today = et.date().isoformat()

    def start(name, fn, every=0):
        key = name + '_at'
        if name in active and active[name].is_alive():
            return
        if every and now - STATE.get(key, 0) < every:
            return
        STATE[key] = now
        active[name] = threading.Thread(target=lambda: _attempt(name, fn), daemon=True)
        active[name].start()

    def back_up():
        backup(today)
        STATE['backup_day'] = today

    def broker():
        if JOB['running'] or not snaptrade.public_state()['registered']:
            return
        ids = db.q('SELECT DISTINCT account_id FROM snap_accounts WHERE account_id IS NOT NULL')
        if not ids:
            return
        loading = any(snaptrade.still_loading(db, r['account_id']) for r in ids)
        interval = 300 if loading else 3600 if session == 'regular' else 6 * 3600
        if now - STATE.get('snap_at', 0) >= interval:
            STATE['snap_at'] = now
            res = snaptrade.sync(db, log=log)
            if res['new_rows'] or res['accounts']:
                bump()
            after_sync(res)

    def rank():
        if snaptrade.public_state()['registered'] and db.one('SELECT snap_id FROM snap_accounts LIMIT 1'):
            if now - STATE.get('rank_at', 0) >= 12 * 3600:
                STATE['rank_at'] = now - 11 * 3600
                wealth_rank()
                STATE['rank_at'] = now

    def values():
        valuation.refresh(db, sync.YH, log=log)
        STATE['market'] = None

    def money_supply():
        m2.refresh(db)
        bump()

    def news():
        saved = db.setting('briefing', {}) or {}
        every = briefing.EVERY
        if et.weekday() < 5 and 6 <= et.hour < 20 and alert_settings().get('news') and db.one('SELECT id FROM push_subs LIMIT 1'):
            every = 3600
        if saved and now - max(STATE.get('briefing_at', 0), saved.get('at') or 0) > every:
            start_briefing_refresh()

    def scores():
        for name in ('refresh', 'refresh_old', 'refresh_hilo'):
            _attempt('doom ' + name, getattr(doom, name), db, sync.YH, log=log)
        build_doom()

    if STATE.get('backup_day') != today:
        start('backup', back_up)
    start('broker', broker, 60)
    start('update', lambda: update.check(db.setting('update', {}) or {}), 60)
    start('wealth', rank, 60)
    start('m2', money_supply, 86400)
    start('macro', lambda: db.set_setting('macro_auto', macro.fomc_dates()), 7 * 86400 if db.setting('macro_auto') else 3600)
    start('val', values, (3 if et.hour == 17 else 20) * 3600)
    start('news', news, 60)
    if db.setting('bitcoin_on', False):
        start('btcstack', lambda: bitcoin_state(lite=True), bitcoin.STACK_EVERY)
    late = (et.hour * 60 + et.minute - doom.FINAL) * 60 if market.trading_day(et) else -1
    period = 600 if session == 'regular' else 3 * 3600
    start('doom', scores, min(period, late + 60) if late >= 0 else period)
    for rng, every in (('1d', {'regular': 120, 'pre': 300, 'post': 300}.get(session, 1800)),
                       ('5d', 900 if session != 'closed' else 3600)):
        start('intra_' + rng, lambda r=rng: build_intraday(r), every)

    m, syms, live = needed_symbols()
    start('alerts', lambda: alerts(m, session, et), 30)
    start('stock', lambda: start_stock_refresh(m), 3600)
    if JOB['running']:
        return
    first = min((a['first_date'] for a in m['accounts'] if a.get('first_date')), default=today)
    since = (date.fromisoformat(first) - timedelta(days=45)).isoformat()
    held = {p['symbol'] for p in m['positions']}
    if held - STATE.get('held_seen', set()):
        for key in ('history_at', 'profiles_at', 'dividends_at', 'ath_at'):
            STATE[key] = 0
    STATE['held_seen'] = held
    if since < STATE.get('hist_start', since):
        STATE['history_at'] = 0

    def refresh(name, fn, *args):
        if fn(db, *args, log=log):
            bump()
        STATE['sync'][name] = datetime.now().isoformat(timespec='seconds')

    def history():
        refresh('history', sync.history, syms, since)
        STATE['hist_start'] = since

    minutes = et.hour * 60 + et.minute - market.close_minute(et)
    start('history', history, 1800 if 30 <= minutes < 60 else 6 * 3600)
    interval = {'regular': 30, 'pre': 60, 'post': 60}.get(session, 60 if estimate.enabled(db) else 300)
    start('quotes', lambda: _refresh_quotes(m, live), interval)
    start('profiles', lambda: refresh('profiles', sync.profiles, sorted(set(syms).intersection(live))), 12 * 3600)
    start('dividends', lambda: refresh('dividends', sync.dividends, sorted(held)), 6 * 3600)
    start('ath', lambda: refresh('ath', sync.ath, sorted(held)), 6 * 3600)


def worker():
    active = {}
    time.sleep(2)
    while True:
        _attempt('worker', _background, active)
        time.sleep(10)


def menu_body(mn):
    """The options menu in one line: the puts and calls that pass your rules, what to wait out."""
    puts = [f"{r['symbol']} {r['strike']:g}P {r['return_pct'] * 100:.1f}%" for r in mn['puts'] if r.get('meets_target')][:3]
    calls = [f"{r['symbol']} {r['strike']:g}C {r['return_pct'] * 100:.1f}%{' in ' + r['account'] if r.get('split') else ''}" for r in mn['calls'] if r.get('target')][:3]
    waits = sorted({x['symbol'] for x in mn['skips'] if x.get('wait')})
    return '; '.join(filter(None, [('Puts: ' + ', '.join(puts)) if puts else '', ('Calls: ' + ', '.join(calls)) if calls else '',
                                   ('Wait: ' + ', '.join(waits[:5])) if waits else '', ' '.join(mn['notes'][:1]) if mn['macro'] else '']))


def alerts(m, session, et):
    """Phone notifications. Each one is sent at most once per key (day or week), and only to devices that turned
    them on in Settings."""
    cfg = alert_settings()
    today = et.date().isoformat()
    q = quotes_now()
    regular = session == market.session_at(et) == 'regular' and (q.get('VOO') or {}).get('marketState') == 'REGULAR'
    # daily record after the close
    if market.trading_day(et) and et.hour * 60 + et.minute >= market.close_minute(et) + 10 and not db.one('SELECT d FROM daily WHERE d=?', (today,)):
        last_bar = db.one("SELECT MAX(d) AS d FROM prices WHERE symbol='VOO'")['d']
        if last_bar == today:
            db.x('INSERT OR REPLACE INTO daily(d, net_worth, accounts_total, invested, day_change, data) VALUES(?,?,?,?,?,?)',
                 (today, m['net_worth'], m['accounts_total'], m['invested'], m['day_change'],
                  json.dumps({a['id']: round(a['equity'], 2) for a in m['accounts']})))
    def sent(k):
        return db.one('SELECT key FROM push_sent WHERE key=?', (k,))
    if not regular:
        return
    minutes = et.hour * 60 + et.minute
    for mg in m['margin']:
        if cfg['margin'] and mg['debt'] > 0 and mg['excess'] < cfg['margin_threshold']:
            level = 'below' if mg['excess'] < 0 else 'thin'
            push.once(db, f"margin:{today}:{mg['account_id']}:{level}", {
                'title': 'Margin: below maintenance (estimate)' if level == 'below' else 'Margin cushion is thin',
                'body': f"{mg['account']}: cushion about ${mg['excess']:,.0f}. Check your broker's margin screen.",
                'url': '/risk', 'account_id': mg['account_id'], 'tag': f"margin:{mg['account_id']}"}, log=log)
    # Monday (or the first trading day of the week) after 9:45: the options menu
    week = '%d-W%02d' % et.isocalendar()[:2]
    if et.weekday() <= 1 and minutes >= 9 * 60 + 45:
        want_menu = cfg['monday_menu'] and m.get('sells_options') and not sent('menu:' + week)
        want_week = cfg.get('weekly', True) and not sent('week:' + week)
        mn = _attempt('weekly menu', menu, force=True) if want_menu else None
        body = menu_body(mn) if mn else ''
        when = f"{date.fromisoformat(mn['expiry']):%A} {mn['expiry'][5:].replace('-', '/')}" if mn else ''    # Thursday when Friday is a holiday
        if want_week:
            # the week that just ended and the options menu in one alert
            try:
                last = week_state((et.date() - timedelta(days=et.weekday() + 7)).isoformat())
            except Exception as e:
                log('weekly review:', e)
                last = {'empty': True}
            if not last.get('empty'):
                text = week_line(last)
                if mn:
                    text += f" Options for {when}: {body or 'nothing passes your rules this week.'}"
                    db.x('INSERT OR IGNORE INTO push_sent(key) VALUES(?)', ('menu:' + week,))
                push.once(db, 'week:' + week, {'title': f"Last week: {last['ret'] * 100:+.1f}%", 'body': text, 'url': '/week', 'tag': 'week'}, log=log)
                want_menu = False
        if want_menu and mn:
            push.once(db, 'menu:' + week, {'title': f"Options for {when}",
                                            'body': body or 'Nothing passes your rules this week.', 'url': '/options', 'tag': 'menu'}, log=log)
    # covered calls on a bitcoin fund with calls expiring every weekday (IBIT): each trading morning from 9:45, the
    # ladder for the day (fin/bitcoin.py calls_alert)
    if cfg.get('btc_calls', True) and m.get('sells_options') and m.get('bitcoin_on') and minutes >= 9 * 60 + 45 and not sent('btccalls:' + today):
        try:
            daily = [c for c in bitcoin_state().get('calls') or () if c.get('daily') and (c.get('expiries') or [''])[0] == today]
            for c in daily:
                if c.get('picks') and not c.get('stale'):          # held while the chain is old
                    note = bitcoin.calls_alert(c)
                    push.once(db, f"btccalls:{today}:{c['symbol']}:{c['account_id']}", note, log=log)
            if daily and not any(c.get('stale') for c in daily) or minutes >= 11 * 60:
                db.x('INSERT OR IGNORE INTO push_sent(key) VALUES(?)', ('btccalls:' + today,))
        except Exception as e:
            log('bitcoin call alerts:', e)
    # doom cycles: when one starts (the Doom Dashboard turns on) and when one ends, from final closing scores only
    if cfg.get('doom', True):
        for key, note in doom.news(db, (STATE.get('doom') or {}).get('cycle') or {}, et.date()):
            push.once(db, key, {**note, 'url': '/doom', 'tag': 'doom'}, log=log)
    base = m['net_worth'] - m['day_change']
    if base > 0 and abs(m['day_change']) / base * 100 >= cfg['big_move_pct']:
        push.once(db, f'move:{today}', {'title': f"Portfolio {'down' if m['day_change'] < 0 else 'up'} {abs(m['day_change']) / base * 100:.1f}% today",
                                         'body': f"${m['day_change']:+,.0f}. Net worth ${m['net_worth']:,.0f}.", 'url': '/', 'tag': 'move'}, log=log)


def moves_state():
    """Moves you logged, with the picture at the time and how each has turned out since."""
    if not STATE.get('doom'):
        try:
            build_doom()
        except Exception as e:
            log('doom summary:', e)
    return moves.summary(db, model(), STATE.get('doom') or {}, quotes_now())


def personal_series(m):
    """Your time-weighted index and leverage by day, for the 'your portfolio' rows of the Doom and Euphoria pages."""
    perf, hist = m.get('performance') or {}, m.get('history') or {}
    if not perf.get('index') or len(perf['index']) != len(hist.get('dates') or []):
        return None
    lev = [((v + ln) / v) if v and v > 0 else None for v, ln in zip(hist['value'], hist['loan'])]
    return {'dates': hist['dates'], 'index': perf['index'], 'leverage': lev}


def build_doom():
    m = model()
    personal = personal_series(m)
    c = doom.compute(db)
    q = quotes_now().get('^GSPC') or {}
    et, live = market.eastern_now(), None                   # Buyability reads the live S&P 500 in market hours, else the close
    if market.session_at(et) == 'regular' and q.get('regularMarketPrice') and (q.get('regularMarketTime') or 0) > time.time() - 3600:
        live = (et.date().isoformat(), q['regularMarketPrice'])
    d = doom.summary(db, personal, live)
    if d and d['moved']:                                    # the past cycles were just stored for the first time, or worked out again: no alerts for them
        for x in d['cycle']['eras'] + d['cycle']['scares']:
            db.x('INSERT OR IGNORE INTO push_sent(key) VALUES(?)', (f"doom-end:{x['start']}",))
        if d['cycle']['current']:
            db.x('INSERT OR IGNORE INTO push_sent(key) VALUES(?)', (f"doom-start:{d['cycle']['current']['start']}",))
    STATE['doom'] = d                                       # after the marks: the alerts read this from another thread
    STATE['doom_built'] = time.time()
    try:
        STATE['euphoria'] = euphoria.summary(db, personal, c)
    except Exception as e:
        log('euphoria summary:', e)


def wealth_rank():
    """SnapTrade's own wealth rank (its 'AUM percentile', worked out once a month): every reading is kept."""
    r = snaptrade.Client().request('GET', '/aumPercentile')
    r = (r.get('data') if isinstance(r, dict) else None) or {}
    if r.get('percentile') is None or not r.get('as_of'):     # none yet: SnapTrade works it out on the 1st of each month
        return
    keep = db.setting('wealth_rank', {}) or {}
    keep.setdefault('readings', {})[r['as_of']] = {k: r.get(k) for k in ('percentile', 'bucket', 'cohort_size', 'cohort_member_count', 'currency')}
    keep['checked'] = datetime.now().isoformat(timespec='seconds')
    db.set_setting('wealth_rank', keep)
    bump()


def build_intraday(rng):
    try:
        m = model()
        syms = [p['symbol'] for p in m['positions']] + ['VOO', 'QQQM']
        bars = intraday.spark(sync.YH, syms, *intraday.RANGES[rng])
        ser = intraday.series(m, bars, rng, db)
        if ser:
            STATE.setdefault('intra', {})[rng] = ser
    except Exception as e:
        log('intraday', rng, e)


def record_live(session):
    """One point per quote refresh for the Live chart (net worth is already at the newest price)."""
    try:
        m = model()
        if any(p.get('price_source') == 'statement' for p in m.get('positions', ())):
            return  # A total that depends on a statement price is not a live reading.
        v = m['net_worth']                       # already at the newest price, after-hours and pre-market included
        sess = 'est' if m.get('estimate') else session      # a point that counts estimated prices
        db.x('INSERT OR REPLACE INTO live_points(ts, value, session, loan) VALUES(?,?,?,?)', (time.time(), v, sess, m.get('loan')))
        db.x('DELETE FROM live_points WHERE ts < ?', (time.time() - 4 * 86400,))
    except Exception as e:
        log('live point', e)


def backup(today):
    d = paths.BACKUPS
    os.makedirs(d, mode=0o700, exist_ok=True)
    dst = os.path.join(d, f'finance-{today}.db')
    def valid(path):
        if not os.path.isfile(path) or not os.path.getsize(path):
            return False
        try:
            c = sqlite3.connect(path)
            try:
                c.execute('SELECT id FROM accounts LIMIT 1')
                return c.execute('PRAGMA quick_check').fetchone() == ('ok',)
            finally:
                c.close()
        except sqlite3.Error:
            return False

    if valid(dst):
        return
    fd, tmp = tempfile.mkstemp(dir=d, prefix='.finance-')
    os.close(fd)
    try:
        with db.lock:
            db.c.execute('VACUUM INTO ?', (tmp,))
        if not valid(tmp):
            raise ValueError('The backup could not be verified.')
        if os.path.isfile(dst) and os.path.getsize(dst):
            # Keep an unreadable copy for recovery outside the daily backups.
            with tempfile.NamedTemporaryFile(dir=d, prefix=f'.unverified-{today}-', delete=False) as saved:
                with open(dst, 'rb') as old:
                    shutil.copyfileobj(old, saved)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    for f in sorted(x for x in os.listdir(d) if re.fullmatch(r'finance-\d{4}-\d\d-\d\d\.db', x))[:-14]:
        os.remove(os.path.join(d, f))


# ---- first run, updates, restart -----------------------------------------------------------------------------------
def _mdy(d):
    return f'{d.month}/{d.day}/{d.year}'


def setup_done():
    """A desktop copy is ready once a brokerage is linked and its first sync has run. A server copy always is."""
    return not DESKTOP or bool((db.setting('first_run', {}) or {}).get('done'))


def reconcile_new(completed=None):
    """Line up share counts with the broker for accounts linked since the last time (fin/reconcile.py setup). Each
    account goes through this once: after that, a difference is a trade still on its way and shows in Settings."""
    done = db.setting('snap_reconciled', None)
    rows = db.q('SELECT snap_id, account_id FROM snap_accounts WHERE account_id IS NOT NULL')
    if done is None and not DESKTOP:
        done = [r['snap_id'] for r in rows]             # a copy set up before this existed: all were done by hand
        db.set_setting('snap_reconciled', done)
    # An account listed by the broker can still have failed to return balances or activity.
    eligible = set(completed or ())
    new = [r for r in rows if r['snap_id'] in eligible and r['snap_id'] not in set(done or [])
           and not snaptrade.still_loading(db, r['account_id'])]
    if not new:
        return []
    changes = reconcile.setup(db, build_unmatched, lambda aid: snaptrade.broker_positions(db, aid), log=log,
                              only={r['account_id'] for r in new})
    db.set_setting('snap_reconciled', sorted(set(done or []) | {r['snap_id'] for r in new}))
    db.log('snaptrade first reconcile', {'accounts': len(new), 'changes': changes[:60]})
    bump()
    return changes


def build_unmatched():
    """The model from the activity rows alone, without the broker's share counts standing in for rows that have not
    arrived (analytics._pending): what matching with the broker compares against."""
    bump()
    return analytics.build(db, quotes_now(), pending=False, hidden=True)


def after_sync(res):
    """What every SnapTrade sync is followed by: history read again where it had a gap (match those accounts again),
    a full pass after an update (match every account again, on the whole history), the first matching for accounts
    linked since, and for a week after that, taking back what it added once late trade rows land."""
    completed = set(res.get('completed') or ())
    if not completed:
        return
    with db.tx():
        ready = {r['account_id'] for r in db.q('SELECT snap_id, account_id FROM snap_accounts')
                 if r['snap_id'] in completed and r['account_id'] is not None}
        if res.get('rechecked') and DESKTOP:
            rematch(ready)
        else:
            rematch(ready.intersection(res.get('refilled') or ()))
        reconcile_new(completed)
    try:
        if reconcile.heal(db, build_unmatched, lambda aid: snaptrade.broker_positions(db, aid) if aid in ready else (None, None), log=log):
            bump()
    except Exception as e:
        log('share matching heal:', e)


def rematch(accounts):
    """Accounts whose older history was missing and has just been read again (fin/snaptrade.py): their share counts
    were matched against part of the history, so that matching would now count shares twice. Undo it and let
    reconcile_new() run it again on the whole history."""
    if not accounts:
        return
    done = set(db.setting('snap_reconciled', None) or [])
    seen = db.setting('snap_setup', {}) or {}
    for aid in set(accounts):
        # Notes are editable. Only an unchanged row with a saved copy is
        # known to be ours. Leave older, unverifiable entries alone.
        entry = seen.get(str(aid), {})
        if entry.get('snap_id') and not db.one('SELECT 1 FROM snap_accounts WHERE account_id=? AND snap_id=?',
                                               (aid, entry['snap_id'])):
            continue
        saved = [('opening', row) for row in entry.get('inferred', [])]
        saved.extend((x.get('table'), x.get('saved')) for x in entry.get('syms', {}).values())
        for table, row in saved:
            if table not in ('opening', 'adjustments') or not row or row.get('account_id') != aid:
                continue
            if db.one(f'SELECT * FROM {table} WHERE id=?', (row['id'],)) == row:
                db.x(f'DELETE FROM {table} WHERE id=? AND account_id=?', (row['id'], aid))
        done -= {r['snap_id'] for r in db.q('SELECT snap_id FROM snap_accounts WHERE account_id=?', (aid,))}
        seen.pop(str(aid), None)
    db.set_setting('snap_reconciled', sorted(done))
    db.set_setting('snap_setup', seen)
    db.log('history refilled', {'accounts': sorted(set(accounts))})
    log('history refilled for accounts', sorted(set(accounts)), '- matching share counts again')
    bump()


def first_sync():
    """After a brokerage is linked: read it, fetch the price history its holdings need, match share counts."""
    if JOB['running']:
        return {'ok': True}
    JOB.update(running=True, error=None, done=False, read=0, step='Reading your accounts from SnapTrade')

    def read_accounts():
        result = snaptrade.sync(db, log=log)
        JOB['read'] = result['accounts']
        if not result['accounts'] and not result['loading']:
            if result['errors']:
                raise ValueError('No accounts could be read. Try again. ' + ' '.join(result['errors'])[:300])
            raise ValueError('SnapTrade has no accounts to show yet. A broker can take a few minutes after it is linked. Try again shortly.')
        return result

    def work():
        try:
            res = read_accounts()
            # a connection made minutes ago: SnapTrade lists the holdings at once but gathers the history over a while.
            # Matching share counts before it is done would count everything as held from the day it was linked.
            waited, JOB['skip'] = 0, False
            while res['loading'] and waited < 600 and not JOB['skip']:
                JOB.update(waiting=True, step=f"SnapTrade is still gathering your history from {', '.join(sorted(set(res['loading'])))}. "
                                              'Basis waits for it so your charts start on the right day. This can take a few minutes.')
                for _ in range(15):
                    if JOB['skip']:
                        break
                    time.sleep(1)
                waited += 15
                res = read_accounts()
            JOB['waiting'] = False
            STATE['snap_at'] = time.time()
            bump()
            JOB['step'] = 'Downloading price history for your holdings'
            m, all_syms, live = needed_symbols()
            first = min((a['first_date'] for a in m['accounts'] if a.get('first_date')), default=market.today().isoformat())
            _attempt('history', sync.history, db, all_syms, (date.fromisoformat(first) - timedelta(days=45)).isoformat(), log=log,
                         progress=lambda i, n: JOB.update(step=f'Downloading price history for your holdings ({i} of {n})'))
            bump()
            JOB['step'] = 'Matching share counts with your broker'
            after_sync(res)
            JOB['step'] = 'Reading sectors, dividends and highs for your holdings'
            m, all_syms, live = needed_symbols()
            first = min((a['first_date'] for a in m['accounts'] if a.get('first_date')), default=first)
            _attempt('history', sync.history, db, all_syms, (date.fromisoformat(first) - timedelta(days=45)).isoformat(), log=log)
            held = [p['symbol'] for p in m['positions']]
            _attempt('profiles', sync.profiles, db, [x for x in all_syms if x in set(live)], log=log)
            _attempt('dividends', sync.dividends, db, held, log=log)
            _attempt('ath', sync.ath, db, held, log=log)
            STATE['held_seen'] = set(held)
            JOB['step'] = 'Getting live prices'
            _attempt('quotes', _refresh_quotes, m, live, estimates=False)
            bump()
            cur = db.setting('first_run', {}) or {}
            if not cur.get('done'):
                db.set_setting('first_run', {**cur, 'done': True, 'at': datetime.now().isoformat(timespec='seconds')})
            JOB['done'] = True
            db.set_setting('whatsnew_seen', paths.version())      # a new install starts on this version: nothing is new yet
            if res['errors']:
                JOB['error'] = 'Some accounts could not be read: ' + '; '.join(res['errors'])[:300]
        except ValueError as e:
            log('first sync:', e)
            JOB['error'] = str(e)[:400]
        except Exception as e:
            log('first sync:', e)
            traceback.print_exc()
            JOB['error'] = f'Something went wrong while reading your accounts: {str(e)[:300]}. Press Try again: it picks up where it stopped.'
        finally:
            JOB['running'] = JOB['waiting'] = False
    threading.Thread(target=work, daemon=True).start()
    return {'ok': True}


_conn_cache = {'at': 0, 'rows': []}


def first_run_state(local=True, manage=True):
    """What the welcome page shows: is a key saved, is a brokerage linked, how the first sync is going, is Claude here."""
    st = snaptrade.public_state()
    conns, err = [], None
    if st['has_keys'] and not setup_done():
        if time.time() - _conn_cache['at'] > 6:              # the page asks every few seconds while it waits
            try:
                _conn_cache['rows'] = [{'id': c.get('id'), 'broker': ((c.get('brokerage') or {}).get('display_name') or (c.get('brokerage') or {}).get('name') or 'Brokerage'),
                                        'disabled': bool(c.get('disabled'))} for c in snaptrade.Client().connections()]
                _conn_cache['error'] = None
            except Exception as e:
                _conn_cache['error'] = str(e)[:300]
            _conn_cache['at'] = time.time()
        conns, err = _conn_cache['rows'], _conn_cache.get('error')
    cur = db.setting('first_run', {}) or {}
    return {'mode': paths.MODE, 'version': paths.version(), 'ready': setup_done(), 'has_keys': st['has_keys'], 'key_tail': st['key_tail'],
            'connections': conns, 'error': err, 'job': dict(JOB), 'agent': agent.info() if manage else {'available': False},
            'local': local, 'manage': manage, 'service': SERVICE, 'platform': phone.platform(),
            'agent_step': cur.get('agent_step', ''),
            'accounts': JOB.get('read', db.one('SELECT COUNT(*) AS n FROM snap_accounts WHERE synced_at IS NOT NULL AND last_error IS NULL')['n']),
            'folder': paths.APP if local else '', 'data_folder': os.path.dirname(paths.DATA) if local and DESKTOP else ''}


OPEN_HOSTS = ('snaptrade.com', 'github.com', 'claude.ai', 'claude.com', 'anthropic.com', 'connoraherne.com', 'tailscale.com')


def open_link(url, local=True):
    """Open a web address in the computer's own browser (the app's window is not where you sign in to a broker).
    Only https addresses of the few sites this program sends people to."""
    u = urllib.parse.urlparse(str(url or ''))
    host = (u.hostname or '').lower()
    testing = bool(os.environ.get('BASIS_TEST')) and host == '127.0.0.1'      # the stand-in SnapTrade used by tests
    if not testing and (u.scheme != 'https' or not any(host == h or host.endswith('.' + h) for h in OPEN_HOSTS)):
        raise ValueError('That address is not one this program opens.')
    if local and DESKTOP and not SERVICE and not os.environ.get('BASIS_TEST'):
        try:
            if webbrowser.open(u.geturl()):
                return {'opened': True}
        except (OSError, webbrowser.Error):
            pass
    return {'opened': False, 'url': u.geturl()}


def restart(snap=''):
    """Desktop: ask the launcher (basis.pyw) for a restart by leaving a note and exiting with code 75. If the program
    does not come back, the launcher restores snapshot `snap`."""
    if SERVICE and os.environ.get('FIN_LAUNCHED') != '1':
        raise ValueError('Run the Linux installer again to enable safe restarts.')
    restore.write(os.path.join(DATA, 'restart.json'), json.dumps({'snap': snap or '', 'at': time.time()}).encode())
    STATE['restarting'] = True
    try:
        threading.Timer(0.6, lambda: os._exit(75)).start()
    except Exception:
        STATE['restarting'] = False
        raise


if DESKTOP:
    agent.RESTART[0] = restart


# ---- HTTP ----------------------------------------------------------------------------------------------------------
TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
         '.svg': 'image/svg+xml', '.png': 'image/png', '.webmanifest': 'application/manifest+json',
         '.woff2': 'font/woff2', '.json': 'application/json'}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class H(BaseHTTPRequestHandler):
    server_version = 'finance'
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _local(self):
        # Tailscale Serve also connects over loopback. Only direct requests count as local.
        return (self.client_address[0] in ('127.0.0.1', '::1')
                and (self.headers.get('Host') or '').lower() in CONFIG['hosts']
                and not any(k.lower().startswith(('forwarded', 'x-forwarded-', 'tailscale-', 'x-real-ip'))
                            for k in self.headers))

    def _host_ok(self):
        if len(self.headers.get_all('Host', [])) != 1:
            return False
        return self._local() or self.headers['Host'].lower() in phone.hosts(db)

    def _manage(self):
        return self._local() or (self.headers['Host'].lower() in phone.hosts(db)
                                 and phone.saved(db).get('allow_changes') is True)

    def _permitted(self, path):
        if path == '/api/bye':
            return self._local() and self._write_ok()
        if path in ('/api/servermode', '/api/computer', '/api/quit'):
            return self._local()
        if path in ('/customize', '/recover', '/static/recover.js', '/static/recover.html',
                    '/api/update', '/api/agent') or path.startswith(('/api/agent/', '/api/update/')):
            return self._manage()
        return True

    def _send(self, code, body, ctype='application/json', extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, default=str, separators=(',', ':')).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        extra = dict(extra or {})
        self.send_header('Cache-Control', extra.pop('Cache-Control', 'no-store'))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', CSP)
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _err(self, code, msg):
        self._send(code, {'error': msg})

    def _body(self, limit=1_000_000):
        n = int(self.headers.get('Content-Length') or 0)
        if n < 0 or n > limit:
            self.close_connection = True
            raise ValueError('Invalid request size.')
        return self.rfile.read(n) if n else b''

    def _json(self, limit=1_000_000):
        b = self._body(limit)
        return json.loads(b) if b else {}

    def _write_ok(self):
        if self.headers.get('X-Requested-With') != 'finance':
            return False
        origin = self.headers.get('Origin')
        if origin:
            host = urllib.parse.urlparse(origin).netloc.lower()
            if host != (self.headers.get('Host') or '').lower():
                return False
        return True

    def do_GET(self):
        if not self._host_ok():
            return self._err(421, 'unknown host')
        u = urllib.parse.urlparse(self.path)
        qs = dict(urllib.parse.parse_qsl(u.query))
        p = u.path
        if not self._permitted(p):
            return self._err(403, 'Program controls are off for other devices.')
        if p != '/api/status':
            STATE['seen'] = time.time()                 # the launcher reads this to tell an open window from a closed one
        try:
            if p == '/' or p in ('/positions', '/income', '/analysis', '/risk', '/options', '/activity', '/settings', '/market', '/doom', '/euphoria', '/assets', '/customize', '/stock', '/tax', '/briefing', '/week', '/advice', '/bitcoin', '/finder'):
                return self._file('index.html')
            if p == '/recover':
                return self._file('recover.html')
            if p == '/api/agent/tools':
                return self._send(200, {'tools': agent.helpers.info(wait=True, fresh='fresh' in qs)})
            if p == '/api/agent':
                return self._send(200, agent.state(db.setting('agent', {}) or {}, qs.get('chat') or None,
                                                   int(qs.get('rev') or 0), qs.get('wait') == '1'))
            if p == '/api/agent/changes':
                return self._send(200, agent.recent_changes())
            if p == '/api/agent/diff':
                return self._send(200, agent.diff(qs.get('id') or ''))
            if p.startswith('/api/agent/file/'):
                path, ctype, ext = agent.file_path(p.rsplit('/', 1)[1])
                with open(path, 'rb') as f:
                    body = f.read()
                # only real images are shown in the page; anything else is handed over as a download
                extra = None if ctype.startswith('image/') else {'Content-Disposition': f'attachment; filename="attachment.{ext}"'}
                return self._send(200, body, ctype, extra)
            if p == '/static/recover.html':
                return self._err(404, 'not found')
            if p == '/sw.js':
                return self._file('sw.js', {'Service-Worker-Allowed': '/'})
            if p.startswith('/static/'):
                return self._file(p[len('/static/'):])
            if p == '/api/model':
                m = model(force=qs.get('force') == '1', stale_ok=True)
                result = slim(m)
                result['app'].update(local=self._local(), manage=self._manage(), servermode=self._local() and servermode.supported())
                return self._send(200, result)
            if p == '/api/options':
                return self._send(200, menu(force=qs.get('refresh') == '1'))
            if p == '/api/phone':
                return self._send(200, phone_state(self._local()))
            if p == '/api/servermode':
                return self._send(200, servermode.status(db))
            if p == '/api/qr':
                text = (qs.get('d') or '')[:400]
                if not text:
                    return self._err(400, 'nothing to draw')
                return self._send(200, qr.svg(text), 'image/svg+xml', {'Cache-Control': 'private, max-age=3600'})
            if p == '/api/btc-stack':
                since = float(qs.get('since') or 0)
                pts = bitcoin.stack_points(db, since, lambda: bitcoin_state(lite=True).get('stack'))
                return self._send(200, {'points': pts, 'co_events': bitcoin.stack_co_events(db, pts, since),
                                        'start': db.setting('btc_stack_start', 0)})
            if p == '/api/briefing':
                return self._send(200, briefing_state((qs.get('s') or '').upper()[:20] or None))
            if p == '/api/week-peek':
                return self._send(200, week_peek())
            if p == '/api/week':
                return self._send(200, week_state(qs.get('week')))
            if p == '/api/advice':
                return self._send(200, advice_state(force=qs.get('refresh') == '1'))
            if p == '/api/briefing/img':
                try:
                    body, ctype = briefing.image(db, BRIEFING, qs.get('id') or '')
                except Exception:
                    return self._err(404, 'no picture')
                return self._send(200, body, ctype, {'Cache-Control': 'private, max-age=604800'})
            if p == '/api/tax':
                y = qs.get('year')
                return self._send(200, tax.build(db, model(stale_ok=True), year=int(y) if y and y.isdigit() else None))
            if p == '/api/activity':
                return self._send(200, activity(qs))
            if p == '/api/symbol':
                return self._send(200, symbol_detail(qs.get('s', '').upper()))
            if p == '/api/setup':
                return self._send(200, setup_data())
            if p == '/api/first-run':
                return self._send(200, first_run_state(self._local(), self._manage()))
            if p == '/api/update':
                return self._send(200, update.state(db.setting('update', {}) or {}))
            if p == '/api/ping':
                return self._send(200, {'ok': True})
            if p == '/api/bye':                              # the page is closing (see basis.pyw)
                STATE['bye'] = STATE['seen'] = time.time()
                return self._send(200, {'ok': True})
            if p == '/api/whatsnew':
                return self._send(200, {'version': paths.version(), 'seen': db.setting('whatsnew_seen')})
            if p == '/api/notes':
                on = push.desktop_on(db)
                notes, last = push.desk_since(db, qs.get('after'))
                notes = notes if on else []
                return self._send(200, {'on': on, 'notes': notes, 'last': last,
                                        'alerts': alert_settings()})
            if p == '/api/push':
                if not push.AVAILABLE:
                    return self._send(200, {'available': False})
                return self._send(200, {'available': True, 'public_key': push.public_key(), 'devices': push.public_subs(db),
                                        'alerts': alert_settings(),
                                        'macro': [x for x in (db.setting('macro_auto', []) or []) if x['d'] >= market.today().isoformat()][:8]})
            if p == '/api/intraday':
                rng = qs.get('range', '1d')
                if rng == 'live':
                    now = time.time()
                    since = now - min(240.0, float(qs.get('minutes', 60))) * 60
                    rows = db.q('SELECT ts, value, session, loan FROM live_points WHERE ts>=? ORDER BY ts', (since,))
                    # carry the reading just before the window to its left edge (if it is recent), so the line spans the hour
                    before = db.one('SELECT ts, value, session, loan FROM live_points WHERE ts<? AND ts>=? ORDER BY ts DESC LIMIT 1',
                                    (since, since - 1800))
                    if before:
                        rows = [{'ts': since, 'value': before['value'], 'session': intraday.session_of(since), 'loan': before['loan']}] + rows
                    return self._send(200, {'range': 'live', 'ts': [r['ts'] for r in rows], 'value': [r['value'] for r in rows],
                                            'loan': [r['loan'] for r in rows],
                                            'session': [r['session'] for r in rows], 'domain': [since, now],
                                            'et_offset': intraday.et_offset(now),
                                            'labels': [intraday._et(r['ts']).strftime('%Y-%m-%d %H:%M:%S') for r in rows]})
                if rng not in intraday.RANGES:
                    return self._err(400, 'range')
                if rng not in STATE.get('intra', {}):
                    build_intraday(rng)
                return self._send(200, STATE.get('intra', {}).get(rng) or {'range': rng, 'ts': [], 'value': []})
            if p == '/api/market':
                if not STATE.get('market') or time.time() - STATE.get('market_at', 0) > 600:
                    STATE['market'] = valuation.summary(db, quotes_now())
                    STATE['market_at'] = time.time()
                return self._send(200, STATE['market'])
            if p == '/api/stock':
                return self._send(200, stock_state(qs.get('s')))
            if p == '/api/finder':
                return self._send(200, finder_state(qs))
            if p == '/api/finder/extras':
                return self._send(200, finder_extras(qs))
            if p == '/api/finder/compare':
                return self._send(200, finder_compare(qs))
            if p == '/api/bitcoin':
                qs = (self.path.split('?', 1) + [''])[1]
                return self._send(200, bitcoin_state(force='refresh=1' in qs, lite='lite=1' in qs))
            if p == '/api/stocks':
                return self._send(200, stocks_state())
            if p == '/api/moves':
                return self._send(200, moves_state())
            if p == '/api/doom':
                if not STATE.get('doom'):
                    try:
                        build_doom()
                    except Exception as e:
                        log('doom summary:', e)
                d = STATE.get('doom') or {'error': 'The doom score data is still loading.'}
                if qs.get('brief') and 'history' in d:
                    cyc = d.get('cycle') or {}
                    cur = cyc.get('current')
                    d = {k: v for k, v in d.items() if k not in ('history', 'episodes', 'peaks', 'cycle')}
                    d['cycle'] = {'rules': cyc.get('rules'), 'current': {k: v for k, v in cur.items() if k != 'path'} if cur else None}
                return self._send(200, d)
            if p == '/api/euphoria':
                if not STATE.get('euphoria'):
                    try:
                        build_doom()
                    except Exception as e:
                        log('euphoria summary:', e)
                d = STATE.get('euphoria') or {'error': 'The euphoria score data is still loading.'}
                if qs.get('brief') and 'history' in d:
                    cyc = d.get('cycle') or {}
                    cur = cyc.get('current')
                    d = {'now': d['now'], 'marks': d['marks'], 'groups': d['groups'], 'bands': d['bands'],
                         'cycle': {'rules': cyc.get('rules'), 'current': {k: v for k, v in cur.items() if k != 'path'} if cur else None}}
                return self._send(200, d)
            if p == '/api/snaptrade':
                return self._send(200, snap_state())
            if p == '/api/status':
                return self._send(200, {'app': 'basis', 'version': paths.version(), 'started': STATE['started'],
                                        'restarting': bool(STATE.get('restarting')), 'idle': round(time.time() - STATE['seen'], 1),
                                        'closed': STATE.get('bye', 0) >= STATE['seen'], 'keep_on': keep_on(),
                                        'sync': STATE['sync'], 'errors': STATE['errors'], 'session': market.session_now()})
            if not p.startswith('/api/') and '.' not in p:   # a page another version had: the dashboard
                return self._send(302, b'', 'text/plain', {'Location': '/'})
            return self._err(404, 'not found')
        except ValueError as e:
            return self._err(400, str(e))
        except Exception as e:
            traceback.print_exc()
            return self._err(500, str(e)[:300])

    def do_POST(self):
        if not self._host_ok():
            self.close_connection = True
            return self._err(421, 'unknown host')
        if not self._write_ok():
            self.close_connection = True
            return self._err(403, 'forbidden')
        u = urllib.parse.urlparse(self.path)
        qs = dict(urllib.parse.parse_qsl(u.query))
        p = u.path
        if not self._permitted(p):
            self.close_connection = True
            return self._err(403, 'That action is restricted on this device.')
        STATE['seen'] = time.time()
        try:
            if p == '/api/import':
                data = self._body(MAX_UPLOAD)
                acct = int(qs.get('account') or 0)
                if not db.one('SELECT id FROM accounts WHERE id=?', (acct,)):
                    return self._err(400, 'pick an account')
                name = imports.statement_name(urllib.parse.unquote(self.headers.get('X-Filename') or ''))[:200]
                try:
                    res = imports.import_file(db, acct, name, data)
                except OSError:
                    return self._err(500, 'Could not save the statement. Check the storage space and folder permissions.')
                bump(edit=True)
                return self._send(200, res)
            body = self._json(48_000_000 if p == '/api/agent' else 1_000_000)      # a chat message can carry images
            if p == '/api/open':
                return self._send(200, open_link(body.get('url'), local=self._local()))
            if p == '/api/phone' and body.get('action') != 'seen' and not self._local():
                return self._err(403, 'Only this computer can change phone access.')
            if p == '/api/phone':
                return self._send(200, phone_action(body, self.headers.get('User-Agent') or '', self._local()))
            res = post_action(p, body)
            if p != '/api/agent':
                bump(edit=True)
            return self._send(200, res)
        except ValueError as e:
            return self._err(400, str(e))
        except Exception as e:
            traceback.print_exc()
            return self._err(500, str(e)[:300])

    def _file(self, name, extra=None):
        path = os.path.realpath(os.path.join(WEB, name))
        if not path.startswith(os.path.realpath(WEB) + os.sep) or not os.path.isfile(path):
            return self._err(404, 'not found')
        ext = os.path.splitext(path)[1]
        with open(path, 'rb') as f:
            body = f.read()
        self._send(200, body, TYPES.get(ext, 'application/octet-stream'), extra)


def slim(m):
    """What the page needs: drop per-lot detail and long arrays from positions."""
    out = dict(m)
    out['positions'] = [{k: v for k, v in p.items() if k != 'lots'} for p in m['positions']]
    out['history'] = {**m['history'], 'accounts': [{k: v for k, v in a.items() if k != 'flow'} for a in m['history'].get('accounts') or ()]}
    today = market.today().isoformat()
    out['macro'] = [x for x in (db.setting('macro_auto', []) or []) if x['d'] >= today and x['label'] == 'FOMC decision'][:3]
    ph = phone.saved(db)
    out['app'] = {'mode': paths.MODE, 'version': paths.version(), 'ready': setup_done(),
                  'alerts': push.AVAILABLE and bool(ph.get('host')),
                  'estimates': estimate.enabled(db), 'platform': phone.platform(), 'service': SERVICE,
                  'servermode': servermode.supported(), 'phone': ph.get('url'), 'edition': edition.NAME}
    # accounts SnapTrade is still gathering history for: their holdings show from today until it is done
    out['snap_loading'] = [r['name'] for r in db.q('SELECT name, id FROM accounts WHERE NOT hidden AND id IN (SELECT account_id FROM snap_accounts)')
                           if snaptrade.still_loading(db, r['id'])]
    wr = db.setting('wealth_rank', {}) or {}
    if wr.get('readings'):
        out['wealth_rank'] = {'readings': [{'as_of': d, **v} for d, v in sorted(wr['readings'].items())], 'checked': wr.get('checked')}

    return out


def activity(qs):
    acct = qs.get('account')
    sym = (qs.get('symbol') or '').upper()
    kind = qs.get('kind') or ''
    limit = max(0, min(int(qs.get('limit') or 400), 3000))
    sql = ('SELECT r.id, r.account_id, r.import_id, r.fp, r.data, r.activity_date, a.name AS account '
           'FROM raw_rows r JOIN accounts a ON a.id=r.account_id')
    where, args = ['NOT a.hidden'], []
    if acct:
        where.append('r.account_id=?')
        args.append(int(acct))
    rows = db.q(sql + (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY r.activity_date DESC, r.import_id, r.pos', args)
    # Use the same coverage, boundary matches and assignment dates as the ledger.
    events = {}
    for aid in {r['account_id'] for r in rows}:
        events.update((e['row_id'], e) for e in imports.account_events(db, aid)[0] if e.get('row_id'))
    pairs = {fx.pair(e['currency']) for e in events.values() if e.get('currency')}
    if pairs:
        analytics._in_dollars(events.values(), analytics.Prices(db, pairs))
    out = []
    for r in rows:
        if r['fp'].startswith('snapshot:'):
            data = json.loads(r['data'])
            e = {'date': r.get('activity_date') or '', 'kind': 'snapshot', 'sub': 'positions', 'symbol': '',
                 'desc': f"Positions snapshot ({len(data['positions'])} holdings)", 'amount': 0, 'code': 'SNAP'}
        else:
            e = events.get(r['id'])
            if not e:
                continue
        if sym and e.get('symbol') != sym and not (e.get('option') and e['option']['underlying'].rstrip('0123456789') == sym):
            continue
        if kind and e['kind'] != kind and not (kind == 'option' and e['kind'].startswith('option')):
            continue
        out.append({'id': r['id'], 'account': r['account'], 'account_id': r['account_id'], 'import_id': r['import_id'], 'date': e['date'],
                    'kind': e['kind'], 'sub': e.get('sub'), 'code': e.get('code'), 'symbol': e.get('symbol'),
                    'qty': e.get('qty'), 'price': e.get('price'), 'amount': e.get('amount'), 'desc': e.get('desc'),
                    'option': e.get('option'), 'missing_fx': e.get('missing_fx')})
    out.sort(key=lambda r: r['date'], reverse=True)
    return {'rows': out[:limit], 'total': len(out)}


def symbol_detail(sym):
    if not sym:
        raise ValueError('symbol')
    m = model()
    bars = db.q('SELECT d, close FROM prices WHERE symbol=? ORDER BY d', (sym,))
    splits = db.q('SELECT d, ratio FROM splits WHERE symbol=?', (sym,))
    prof = db.one('SELECT profile, name, type FROM symbols WHERE symbol=?', (sym,))
    pos = next((p for p in m['positions'] if p['symbol'] == sym), None)
    acts = activity({'symbol': sym, 'limit': 500})['rows']
    inc = [r for r in m['income']['received_rows'] if r['symbol'] == sym]
    divs = db.q("SELECT ex, amount, pay, source FROM divs WHERE symbol=? ORDER BY ex DESC LIMIT 40", (sym,))
    return {'symbol': sym, 'bars': [[b['d'], b['close']] for b in bars], 'splits': splits,
            'profile': json.loads(prof['profile']) if prof and prof['profile'] else None,
            'position': pos, 'activity': acts, 'income': inc[:100], 'dividends': divs,
            'quote': quotes_now().get(sym), 'income_projection': m['income']['by_symbol'].get(sym)}


def snap_state():
    st = snaptrade.public_state()
    linked = db.q('SELECT s.snap_id, s.account_id, s.institution, s.name, s.number, s.kind, s.synced_at, s.last_error, s.authorization_id, '
                  'a.name AS console_name, a.hidden FROM snap_accounts s LEFT JOIN accounts a ON a.id=s.account_id ORDER BY s.institution')
    m = model()
    diffs = []
    for row in linked:
        if row['hidden']:
            continue                    # turned off: the model leaves it out, so there is nothing to compare
        theirs, at = snaptrade.broker_positions(db, row['account_id'])
        if theirs is None:
            continue
        ours = {}
        for pos in m['positions']:
            q = sum(x['qty'] for x in pos['accounts'] if x['id'] == row['account_id'])
            if q:
                ours[pos['symbol']] = q
        for d in reconcile.diffs(ours, theirs):
            diffs.append({**d, 'account_id': row['account_id'], 'account': row['console_name'], 'at': at})
    held = sum(1 for pos in m['positions'] if any(x['id'] in {r['account_id'] for r in linked} for x in pos['accounts']))
    suspicious = len(diffs) > max(5, 0.3 * held)
    return {**st, 'linked': linked, 'diffs': diffs, 'suspicious': suspicious}


def setup_data():
    statements = db.q('SELECT id, account_id, filename, broker, rows_total, rows_added, first_date, '
                      'last_date, sha256, undone, created FROM imports ORDER BY id DESC')
    for row in statements:
        row['filename'] = imports.statement_name(row['filename'])
    log = db.q('SELECT * FROM log ORDER BY id DESC LIMIT 50')
    for row in log:
        if row['what'] == 'import':
            try:
                detail = json.loads(row['detail'])
                if isinstance(detail, dict) and isinstance(detail.get('file'), str):
                    detail['file'] = imports.statement_name(detail['file'])
                    row['detail'] = json.dumps(detail)
            except (TypeError, ValueError):
                row['detail'] = ''
    return {'crypto_sources': imports.crypto_sources(db),
            'accounts': db.q('SELECT * FROM accounts ORDER BY sort, id'),
            'imports': statements,
            'opening': db.q('SELECT * FROM opening ORDER BY account_id, symbol'),
            'balances': db.q('SELECT * FROM balances ORDER BY account_id, d'),
            'manual': db.q('SELECT * FROM manual ORDER BY id'),
            'basis': db.q('SELECT * FROM basis ORDER BY account_id, symbol, d'),
            'maintenance': db.setting('maintenance', {}) or {},
            'maintenance_by_account': db.setting('maintenance_by_account', {}) or {},
            'type_groups': analytics.type_groups(db),
            'option_rules': option_rules(),
            'log': log}


def _num(v, allow_none=True):
    value = util.money(v)
    if value is None and (not allow_none or v not in (None, '')):
        raise ValueError('Number required.')
    return value


def _d(v):
    return date.fromisoformat(str(v)).isoformat()


PROGRAM_LOCK = threading.RLock()


def post_action(p, b):
    # An update and a Customize request must not both pass the busy checks before either starts.
    if p in ('/api/agent', '/api/update'):
        with PROGRAM_LOCK:
            return _post_action(p, b)
    return _post_action(p, b)


def _post_action(p, b):
    if p == '/api/crypto-source':
        imports.choose_crypto_source(db, int(b.get('crypto') or 0), int(b['source']) if b.get('source') else None)
        return {'ok': True}
    if p == '/api/import/undo':
        n = imports.undo_import(db, int(b['id']))
        return {'removed': n}
    if p == '/api/account':
        name = (b.get('name') or '').strip()[:60]
        if not name:
            raise ValueError('name required')
        current = db.one('SELECT * FROM accounts WHERE id=?', (int(b['id']),)) if b.get('id') else {}
        if current is None:
            raise ValueError('No such account.')
        kind = (b.get('kind') or current.get('kind') or 'taxable').strip().lower().replace('401(k)', '401k')
        if kind not in ('taxable', 'crypto', 'other', *util.SHELTERED) and kind != current.get('kind'):
            raise ValueError('Unknown account type.')
        broker = (b.get('broker') or current.get('broker') or 'other').strip()[:30].lower()
        if b.get('id'):
            db.x('UPDATE accounts SET name=?, broker=?, kind=?, margin=? WHERE id=?',
                 (name, broker, kind, int(bool(b.get('margin', current['margin']))), int(b['id'])))
            return {'id': int(b['id'])}
        i = db.add_account(name, broker, kind, int(bool(b.get('margin'))), 10)
        db.log('account added', name)
        return {'id': i}
    if p == '/api/account/hide':
        aid = int(b['id'])
        hide = bool(b.get('hidden'))
        with db.tx():
            acct = db.one('SELECT name, hidden FROM accounts WHERE id=?', (aid,))
            if not acct:
                raise ValueError('no such account')
            if bool(acct['hidden']) == hide:
                return {'id': aid, 'hidden': hide}
            db.x('UPDATE accounts SET hidden=? WHERE id=?', (int(hide), aid))
            bitcoin.start_stack(db)
            db.log('account turned off' if hide else 'account turned on', acct['name'])
        if not hide:
            STATE['held_seen'] = set()          # its holdings may have gone without new prices: read them all again
        # the 1D and 1W charts are built from the holdings: build them again. The Live chart's points held the old
        # total, so it starts over rather than show a step that never happened
        STATE.pop('intra', None)
        STATE['intra_at_1d'] = STATE['intra_at_5d'] = 0
        db.x('DELETE FROM live_points')
        STATE['doom'] = STATE['euphoria'] = None    # their "your portfolio" rows come from the model: built again on the next visit
        STATE['bitcoin'] = STATE['bitcoin_lite'] = None
        bump(edit=True)
        if db.setting('bitcoin_on', False):
            _attempt('stack', bitcoin_state, lite=True)
        return {'id': aid, 'hidden': hide}
    if p == '/api/account/delete':
        aid = int(b['id'])
        db.delete_account(aid)
        return {'ok': True}
    if p == '/api/balance':
        aid = int(b['account_id'])
        kind = 'equity' if b.get('kind') == 'equity' else 'cash'
        v = _num(b.get('value'), False)
        if b.get('margin_balance'):
            v = -abs(v)
            kind = 'cash'
        i = db.x('INSERT INTO balances(account_id, d, kind, value, note) VALUES(?,?,?,?,?)',
                 (aid, _d(b.get('d') or market.today().isoformat()), kind, v, (b.get('note') or '')[:200]))
        db.log('balance confirmed', {'account': aid, 'kind': kind, 'value': v})
        return {'id': i}
    if p == '/api/balance/delete':
        db.x('DELETE FROM balances WHERE id=?', (int(b['id']),))
        return {'ok': True}
    if p == '/api/maintenance':
        aid = int(b['account_id'])
        known = _num(b.get('requirement'))
        # the rates first, so a total entered with them calibrates only what is still without a rate
        with db.tx():
            if not db.one('SELECT id FROM accounts WHERE id=?', (aid,)):
                raise ValueError('Pick an account.')
            rates = db.setting('maintenance_by_account', {}) or {}
            overrides = rates.setdefault(str(aid), {})
            changes = b.get('rates', b.get('overrides')) or {}
            for sym, pct in changes.items():
                sym = sym.strip().upper()
                if pct in (None, ''):
                    overrides.pop(sym, None)
                else:
                    overrides[sym] = max(0.0, min(100.0, _num(pct, False)))
            db.set_setting('maintenance_by_account', rates)
        bump()
        if known:
            m = model(force=True)
            mg = next((x for x in m['margin'] if x['account_id'] == aid), None)
            acct = db.one('SELECT maint_scale FROM accounts WHERE id=?', (aid,))
            cur = acct['maint_scale'] or 1.0
            if mg and mg['requirement'] > 0:
                # only holdings without a rate of their own move with the scale
                fixed = sum(r['req'] for r in mg['rows'] if r['why'] in ('short put held as cash', 'your rate', 'long option'))
                free = mg['requirement'] - fixed
                scale = max(0.2, min(4.0, cur * (known - fixed) / free)) if free > 0 and known > fixed else cur
                db.x('UPDATE accounts SET maint_scale=?, maint_note=? WHERE id=?',
                     (round(scale, 4), f"Holdings with the broker's own rate use it; the rest are scaled so {_mdy(market.today())} matches the ${known:,.0f} maintenance you entered.", aid))
                bump()
        elif changes:
            # every holding has the broker's own rate now: nothing is left for an old calibration to stretch
            m = model(force=True)
            mg = next((x for x in m['margin'] if x['account_id'] == aid), None)
            if mg and not any(r['why'] not in ('short put held as cash', 'your rate', 'long option') for r in mg['rows']):
                db.x("UPDATE accounts SET maint_scale=NULL, maint_note='' WHERE id=?", (aid,))
                bump()
        return {'ok': True, 'rates': len(overrides)}
    if p == '/api/agent':
        if update.busy() or STATE.get('restarting'):
            raise ValueError('Wait for the update or restart to finish.')
        cfg = db.setting('agent', {}) or {}
        new = dict(cfg)
        if b.get('tool') in agent.helpers.TOOLS:
            new['tool'] = b['tool']
        if 'model' in b:                                      # each one has its own models
            tool = new.get('tool') if new.get('tool') in agent.helpers.TOOLS else agent.helpers.pick(new)
            if agent.helpers.known(tool, b['model']):
                if tool == 'claude':
                    new['model'] = b['model']
                else:
                    new['models'] = {**(new.get('models') or {}), tool: b['model']}
        if b.get('effort') in agent.EFFORTS:
            new['effort'] = b['effort']
        for k in ('enabled', 'web', 'shell'):
            if k in b:
                new[k] = bool(b[k])
        if new != cfg:
            cfg = new
            db.set_setting('agent', cfg)
        act, chat = b.get('action'), b.get('chat') or None
        if act in ('login', 'login-code', 'login-stop'):
            tool = b.get('which')
            if tool not in agent.helpers.TOOLS:
                raise ValueError('Pick one of the four.')
            if act == 'login':
                return agent.helpers.login(tool)
            if act == 'login-code':
                return agent.helpers.paste(tool, b.get('code'))
            agent.helpers.cancel(tool)
            return {'ok': True}
        if act == 'send':
            return agent.send(cfg, b.get('message'), b.get('files'), chat)
        if act == 'stop':
            return agent.stop()
        if act == 'retry':
            return agent.retry(cfg, chat)
        if act == 'unqueue':
            return agent.unqueue(chat, str(b.get('id') or ''))
        if act == 'rename':
            return agent.rename(chat, b.get('title'))
        if act == 'delete':
            return agent.delete_chat(chat)
        if act == 'undo':
            return agent.undo_change(str(b.get('id') or ''))
        if act == 'apply':
            return agent.apply(str(b.get('id') or ''))
        return {'ok': True}
    if p == '/api/type-groups':
        groups = {}
        for key, name in (('bitcoin', analytics.BITCOIN), ('crypto', analytics.CRYPTO), ('none', 'none')):
            for sym in str(b.get(key) or '').replace(' ', ',').split(','):
                sym = sym.strip().upper()
                if sym and len(sym) <= 12 and all(ch.isalnum() or ch in '.-' for ch in sym):
                    groups[sym] = name
        db.set_setting('type_groups', groups)
        return {'ok': True}
    if p == '/api/moves':
        if not STATE.get('doom'):
            try:
                build_doom()
            except Exception as e:
                log('doom summary:', e)
        return moves.save(db, model(), STATE.get('doom') or {}, quotes_now(), b)
    if p == '/api/watch':
        sym = (b.get('symbol') or '').strip().upper()
        if not sym or len(sym) > 12 or not all(ch.isalnum() or ch in '.-' for ch in sym):
            raise ValueError('symbol')
        w = watch_list()
        if b.get('remove'):
            w = [x for x in w if x != sym]
        elif sym not in w:
            w.append(sym)
        db.set_setting('doom_watch', w)
        STATE['stocks'] = None
        if not b.get('remove'):
            def fetch():
                try:
                    first = (market.today() - timedelta(days=4 * 366)).isoformat()
                    sync.history(db, [sym], first, log=log)
                    sync.quotes(db, [sym])
                    STATE['quote_v'] += 1
                    stock.refresh(db, sync.YH, sym, log=log, news=False)
                except Exception as e:
                    log('watch', sym, e)
                STATE['stocks'] = None
            threading.Thread(target=fetch, daemon=True).start()
        return {'watch': w}
    if p == '/api/margin-rate':
        aid = int(b['account_id'])
        if not db.one('SELECT 1 FROM accounts WHERE id=?', (aid,)):
            raise ValueError('pick an account')
        rates = db.setting('margin_rates', {}) or {}
        key = f'account:{aid}'
        if b.get('rate') in (None, ''):
            rates[key] = 'cleared'                       # ignore even a legacy broker schedule
        else:
            rate = _num(b['rate'], False) / 100
            if not 0 < rate < 0.3:
                raise ValueError('Enter the rate as a percent a year, for example 6.25.')
            rates[key] = {'tiers': [[0, rate]], 'free': max(_num(b.get('free') or 0, False), 0), 'note': 'the rate you entered'}
        db.set_setting('margin_rates', rates)
        return {'ok': True}
    if p == '/api/margin-nudge':
        # the broker shows a different buffer: move the rate of holdings without a rate of their own until the estimate matches
        aid = int(b['account_id'])
        target = _num(b.get('buffer'))
        if target is None:
            raise ValueError('buffer')
        m = model(force=True)
        mg = next((x for x in m['margin'] if x['account_id'] == aid), None)
        if not mg:
            raise ValueError('not a margin account')
        cur = db.one('SELECT maint_scale FROM accounts WHERE id=?', (aid,))['maint_scale'] or 1.0
        free = sum(r['req'] for r in mg['rows'] if r['why'] not in ('short put held as cash', 'your rate', 'long option'))
        want = free + (mg['excess'] - target)
        if free <= 0 or want <= 0:
            raise ValueError('That buffer cannot be reached by changing the estimated rates; check the loan first.')
        scale = max(0.2, min(4.0, cur * want / free))
        db.x('UPDATE accounts SET maint_scale=?, maint_note=? WHERE id=?',
             (round(scale, 4), f"Holdings with the broker's own rate use it; the rest are calibrated so the estimate matched the ${target:,.0f} buffer the broker showed on {_mdy(market.today())}.", aid))
        db.log('margin estimate nudged', {'account': aid, 'buffer': target, 'estimate_before': mg['excess'], 'old_scale': cur, 'new_scale': scale})
        bump()
        return {'ok': True, 'before': mg['excess'], 'scale': scale}
    if p == '/api/opening':
        aid = int(b['account_id'])
        sym = (b.get('symbol') or '').strip().upper()
        if not sym:
            raise ValueError('symbol required')
        qty = _num(b.get('qty'), False)
        if b.get('id'):
            db.x('UPDATE opening SET symbol=?, qty=?, cost=?, note=? WHERE id=?',
                 (sym, qty, _num(b.get('cost')), (b.get('note') or '')[:200], int(b['id'])))
            return {'id': int(b['id'])}
        first = db.one('SELECT MIN(activity_date) AS d FROM raw_rows WHERE account_id=?', (aid,))['d']
        as_of = (date.fromisoformat(first) - timedelta(days=1)).isoformat() if first else market.today().isoformat()
        i = db.x('INSERT INTO opening(account_id, symbol, qty, cost, as_of, note) VALUES(?,?,?,?,?,?)',
                 (aid, sym, qty, _num(b.get('cost')), as_of, (b.get('note') or 'added by hand')[:200]))
        return {'id': i}
    if p == '/api/opening/delete':
        db.x('DELETE FROM opening WHERE id=?', (int(b['id']),))
        return {'ok': True}
    if p == '/api/basis':
        db.x('INSERT OR REPLACE INTO basis(account_id, symbol, d, cost) VALUES(?,?,?,?)',
             (int(b['account_id']), b['symbol'].upper(), _d(b['d']), _num(b['cost'], False)))
        return {'ok': True}
    if p == '/api/manual':
        if b.get('id'):
            old = db.one('SELECT * FROM manual WHERE id=?', (int(b['id']),))
            if not old:
                raise ValueError('No such asset.')
            b = {**old, **b}
        label = (b.get('label') or '').strip()[:60]
        if not label:
            raise ValueError('label required')
        sym = (b.get('symbol') or '').strip().upper() or None
        vals = (label, b.get('kind') or 'other', sym, _num(b.get('qty')), _num(b.get('value')), _num(b.get('cost')),
                1 if b.get('liability') else 0, (b.get('note') or '')[:200])
        if b.get('id'):
            db.x('UPDATE manual SET label=?, kind=?, symbol=?, qty=?, value=?, cost=?, liability=?, note=?, '
                 'updated=CURRENT_TIMESTAMP WHERE id=?', vals + (int(b['id']),))
            return {'id': int(b['id'])}
        return {'id': db.x('INSERT INTO manual(label, kind, symbol, qty, value, cost, liability, note) '
                           'VALUES(?,?,?,?,?,?,?,?)', vals)}
    if p == '/api/manual/delete':
        db.x('DELETE FROM manual WHERE id=?', (int(b['id']),))
        return {'ok': True}
    if p == '/api/whatsnew':
        db.set_setting('whatsnew_seen', str(b.get('version') or paths.version()))
        return {'ok': True}
    if p == '/api/desktop-alerts':
        on = bool(b.get('on'))
        db.set_setting('desktop_alerts', on)
        db.log('desktop notifications turned ' + ('on' if on else 'off'))
        if b.get('test'):
            push.desk_add(db, {'title': 'Basis', 'body': 'Notifications are on. Basis shows its alerts here while it is open.', 'url': '/settings', 'tag': 'test'})
        bump()
        return {'on': on}
    if p == '/api/push/subscribe':
        return {'id': push.subscribe(db, b.get('subscription'), b.get('label'))}
    if p == '/api/push/remove':
        db.x('DELETE FROM push_subs WHERE id=?', (int(b['id']),))
        return {'ok': True}
    if p == '/api/push/test':
        n = push.deliver(db, {'title': 'Basis', 'body': 'Notifications work on this device.', 'url': '/settings', 'tag': 'test'},
                         only=int(b['id']) if b.get('id') else None, log=log)
        return {'sent': n}
    if p == '/api/alerts':
        cur = alert_settings()
        for k in ('monday_menu', 'margin', 'weekly', 'news', 'computer', 'btc_calls'):
            if k in b:
                cur[k] = bool(b[k])
        for k in ('margin_threshold', 'big_move_pct'):
            if k in b and b[k] not in (None, ''):
                cur[k] = _num(b[k], False)
        db.set_setting('alerts', {**(db.setting('alerts', {}) or {}), **cur})
        return cur
    if p == '/api/first-run':
        act = b.get('action')
        if act == 'sync':
            return first_sync()
        if act == 'skip-wait':                            # go on without waiting for SnapTrade to finish its history
            JOB['skip'] = True
            return {'ok': True}
        if act == 'agent':                                # 'skipped' or 'done': the optional Claude step was answered
            cur = db.setting('first_run', {}) or {}
            db.set_setting('first_run', {**cur, 'agent_step': str(b.get('value') or 'skipped')[:20]})
            return {'ok': True}
        raise ValueError('unknown action')
    if p == '/api/quit':
        if not DESKTOP:
            raise ValueError('Only the desktop program quits this way.')
        db.set_setting('stopped', {'why': 'quit', 'at': time.time()})
        threading.Timer(0.3, lambda: os._exit(0)).start()
        return {'ok': True}
    if p == '/api/servermode':
        r = servermode.turn_on(db) if b.get('on') else servermode.turn_off(db)
        db.log('Server Mode ' + ('declined at the Windows prompt' if r.get('declined') else 'turned ' + ('on' if b.get('on') else 'off')))
        return r
    if p == '/api/computer':
        return computer_event(str(b.get('event') or ''))
    if p == '/api/update':
        cfg = db.setting('update', {}) or {}
        if 'check' in b:
            cfg['check'] = bool(b['check'])
            db.set_setting('update', cfg)
        act = b.get('action')
        if act == 'check':
            update.check(cfg, force=True)
        elif act == 'code':                               # the Upgrade page: check a Premium code and keep it
            update.unlock(b.get('code'))
        elif act == 'apply':
            if STATE.get('restarting'):
                raise ValueError('Basis is restarting. Try again in a moment.')
            if agent._run['busy']:
                raise ValueError('Claude is working in the Customize chat. Wait for it to finish, then update.')
            return update.apply(agent.snapshot, restart, switch=b.get('to') or None)
        elif act == 'dismiss':
            update.dismiss()
        elif act == 'popup':                              # the pop-up for this version was closed: not again for it
            cfg['popup_closed'] = str(b.get('version') or '')[:20]
            db.set_setting('update', cfg)
        return update.state(cfg)
    if p == '/api/snaptrade/keys':
        conf = snaptrade.load()
        cid, key = (b.get('client_id') or '').strip(), (b.get('consumer_key') or '').strip()
        if not cid or not key:
            raise ValueError('Both the client id and the consumer key are needed.')
        if cid != conf.get('client_id'):
            conf = {}                                     # a different SnapTrade app: start a fresh user
        conf.update(client_id=cid, consumer_key=key)
        snaptrade.save(conf)
        db.log('snaptrade keys saved', {'client_id': cid})
        return snaptrade.public_state()
    if p == '/api/snaptrade/connect':
        try:
            url = snaptrade.Client().login_url(broker=(b.get('broker') or None))
            return open_link(url, local=False)
        except snaptrade.SnapError as e:
            raise ValueError(str(e))
    if p == '/api/snaptrade/sync':
        try:
            res = snaptrade.sync(db, log=log)
        except snaptrade.SnapError as e:
            raise ValueError(str(e))
        STATE['snap_at'] = time.time()
        done = set(db.setting('snap_reconciled', None) or [])
        if not JOB['running']:
            after_sync(res)
            if res.get('loading') or any(sid not in done for sid in res.get('completed', ())):
                first_sync()
                res['first_sync'] = True
        return res
    if p == '/api/snaptrade/map':
        message = snaptrade.remap(db, b['snap_id'], int(b['account_id']))
        return {'ok': True, 'message': message}
    if p == '/api/snaptrade/disconnect':
        try:
            snaptrade.Client().delete_connection(b['authorization_id'])
        except snaptrade.SnapError as e:
            raise ValueError(str(e))
        db.x('DELETE FROM snap_accounts WHERE authorization_id=?', (b['authorization_id'],))
        return {'ok': True}
    if p == '/api/snaptrade/match':
        state = snap_state()
        if state['suspicious']:
            raise ValueError('The broker list looks incomplete; sync again before matching.')
        rows = state['diffs']
        if 'symbol' in b or 'account_id' in b:
            sym = (b.get('symbol') or '').strip().upper()
            if not sym or not b.get('account_id'):
                raise ValueError('Match needs both an account and a symbol.')
            rows = [r for r in rows if r['account_id'] == int(b['account_id']) and r['symbol'] == sym]
        with db.tx():
            for r in rows:
                reconcile.apply(db, r['account_id'], r, 'SnapTrade')
        return {'changed': len(rows)}
    if p == '/api/reconcile':
        aid = int(b['account_id'])
        acct = db.one('SELECT name FROM accounts WHERE id=?', (aid,))
        if not acct:
            raise ValueError('No such account.')
        sym = (b.get('symbol') or '').strip().upper()
        theirs = _num(b.get('qty'), False)
        hidden = (db.one('SELECT hidden FROM accounts WHERE id=?', (aid,)) or {}).get('hidden')
        m = analytics.build(db, quotes_now(), hidden=True) if hidden else model(force=True)
        ours = 0.0
        for pos in m['positions']:
            if pos['symbol'] == sym:
                ours = sum(x['qty'] for x in pos['accounts'] if x['id'] == aid)
        rows = reconcile.diffs({sym: ours}, {sym: {'qty': theirs, 'avg_cost': _num(b.get('avg_cost'))}})
        for r in rows:
            reconcile.apply(db, aid, r, b.get('source') or 'your count')
        return {'changed': rows, 'account': acct['name'] if acct else None}
    if p == '/api/option-rules':
        cur = db.setting('option_rules', {}) or {}
        for k in ('target_low', 'target_high'):
            if k in b:
                cur[k] = _num(b[k], False)
        if 'watch' in b:
            cur['watch'] = [s.strip().upper() for s in b['watch'] if s.strip()][:60]
        if 'macro_dates' in b:
            cur['macro_dates'] = sorted({_d(x) for x in b['macro_dates'] if x})
        if 'symbols' in b:
            cur['symbols'] = save_symbol_rules(cur.get('symbols'), b['symbols'])
        db.set_setting('option_rules', cur)
        bump()
        return {'ok': True}
    if p == '/api/estimates':
        on = bool(b.get('on'))
        db.set_setting('estimates', on)
        db.log('price estimates turned ' + ('on' if on else 'off'))
        try:
            estimate_now()
        except Exception as e:
            log('estimate:', e)
        STATE['quote_v'] += 1
        return {'on': on}
    if p == '/api/tax':
        tax.save(db, b)
        return {'ok': True}
    if p == '/api/briefing':
        start_briefing_refresh()
        return {'ok': True, 'running': True}
    if p == '/api/sells-options':
        on = b.get('on')
        db.set_setting('sells_options', None if on is None else bool(on))
        db.log('selling options turned ' + ('on' if on else 'off'))
        bump()
        return {'on': on}
    if p == '/api/week-seen':
        w = str(b.get('week') or '')[:10]
        if len(w) == 10:
            db.set_setting('week_seen', w)
        return {'ok': True}
    if p == '/api/nfa-advising':
        on = bool(b.get('on'))
        db.set_setting('nfa_advising', on)
        db.log('Basis Advising reads turned ' + ('on' if on else 'off'))
        STATE['advice'] = None
        bump()
        return {'on': on}
    if p == '/api/margin-on':
        on = b.get('on')
        if on in (True, False):
            db.set_setting('margin_on', bool(on))
        else:
            db.x("DELETE FROM settings WHERE key='margin_on'")     # back to reading it from the accounts
        STATE['doom'] = STATE['euphoria'] = STATE['menu'] = STATE['advice'] = None   # pages built with or without margin
        bump()
        m = model(force=True)
        db.log('margin ' + ('on' if m['margin_on'] else 'off'), {'how': m['margin_how']})
        return {'on': m['margin_on'], 'how': m['margin_how']}
    if p == '/api/account/margin':
        db.x('UPDATE accounts SET margin=? WHERE id=?', (1 if b.get('margin') else 0, int(b['id'])))
        db.log('account margin', {'id': int(b['id']), 'margin': bool(b.get('margin'))})
        STATE['doom'] = STATE['euphoria'] = STATE['menu'] = STATE['advice'] = None
        bump()
        return {'ok': True}
    if p == '/api/country':
        c = b.get('country')
        if c in region.COUNTRIES:
            db.set_setting('country', c)
        else:
            db.x("DELETE FROM settings WHERE key='country'")       # back to reading it from the accounts
        bump()
        found = region.country(db)
        db.log('country set', {'country': found[0], 'how': found[1]})
        return {'country': found[0], 'how': found[1]}
    if p == '/api/bitcoin-on':
        on = bool(b.get('on'))
        db.set_setting('bitcoin_on', on)
        db.log('Bitcoin tab turned ' + ('on' if on else 'off'))
        STATE['bitcoin'] = STATE['bitcoin_lite'] = None
        bump()
        return {'on': on}
    if p == '/api/finder/prefs':
        keep = {k: b[k] for k in ('cats', 'lens', 'mode', 'own', 'cols', 'earn') if k in b}
        for k in ('cats', 'cols'):
            if k in keep:
                keep[k] = [str(c)[:40] for c in (keep[k] or []) if c][:40] if isinstance(keep[k], list) else None
        if 'earn' in keep:
            try:
                keep['earn'] = max(0, min(90, int(keep['earn'] or 0)))
            except (TypeError, ValueError):
                keep.pop('earn')
        db.set_setting('finder_prefs', {**(db.setting('finder_prefs', {}) or {}), **keep})
        return {'ok': True}
    if p == '/api/finder/mine':
        mine = finder.clean_mine(b)
        db.set_setting('finder_mine', mine)
        return mine
    if p == '/api/finder/refresh':
        start_finder_refresh(force=True)
        return {'running': bool(STATE.get('finder_running'))}
    if p == '/api/menu-pages':
        hide = [x for x in b.get('hidden') or [] if x in MENU_PAGES]
        older = [x for x in db.setting('menu_hidden', []) or [] if x not in MENU_PAGES]
        db.set_setting('menu_hidden', older + hide)
        bump()
        return {'hidden': hide}
    raise ValueError('unknown action')


def main():
    if DESKTOP and os.path.isfile(paths.MANIFEST):
        release.check_dashboard(HERE)
    try:
        imports.uploads.migrate()
    except (OSError, sqlite3.Error, ValueError) as e:
        log('Could not move all statements. Original files were kept. Retry before reinstalling:', e)
        STATE['errors'].append('Some old statements could not be moved. Check the old uploads folder before reinstalling.')
    if not DESKTOP:
        reconcile_new()                                   # only marks what an older copy already had as done
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=phone_start, daemon=True).start()
    threading.Thread(target=clock_watch, daemon=True).start()
    t = threading.Timer(90, start_finder_refresh)          # the Stock Finder's data, once it has been used
    t.daemon = True
    t.start()
    if SERVICE:
        import signal
        signal.signal(signal.SIGTERM, lambda *a: service_stop())
    servers = []
    for host in CONFIG['binds']:
        srv = ThreadingHTTPServer((host, CONFIG['port']), H)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        log(f'listening on {host}:{CONFIG["port"]}')
    while True:
        time.sleep(3600)


if __name__ == '__main__':
    main()
