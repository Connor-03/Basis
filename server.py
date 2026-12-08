#!/usr/bin/env python3
"""Basis: a portfolio dashboard. Python standard library + SQLite, nothing to install.

Two ways to run (fin/paths.py): the desktop program, started by basis.pyw, listens on this computer only; a server
copy has a config.json beside this file naming the addresses to listen on and is kept running by cron. Web files in
web/ are read from disk on every request; Python changes need a restart.
"""
import json
import os
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from fin import paths  # noqa: E402

paths.ensure()
from fin import advice, agent, analytics, bands, bitcoin, briefing, buyback, congress, crystal, dip, doom, estimate, euphoria, goal, imports, intraday, m2, macro, market, moves, options, phone, push, qr, reconcile, region, sellfirst, servermode, snaptrade, stock, sync, tax, theta, update, valuation, warchest, week, wheel  # noqa: E402
from fin.db import DB  # noqa: E402

DESKTOP = paths.MODE == 'desktop'
SERVICE = bool(os.environ.get('FIN_SERVICE'))             # a home server's service (packaging/linux/install.sh): always on


def _config():
    if not DESKTOP:
        with open(paths.CONFIG_PATH, encoding='utf-8') as f:
            return json.load(f)
    port = int(sys.argv[sys.argv.index('--port') + 1]) if '--port' in sys.argv else 8440
    return {'port': port, 'binds': ['127.0.0.1'], 'hosts': [f'127.0.0.1:{port}', f'localhost:{port}']}


CONFIG = _config()
DATA = paths.DATA
WEB = os.path.join(HERE, 'web')
db = DB(os.path.join(DATA, 'finance.db'))
agent.SETTINGS = lambda: db.setting('agent', {}) or {}
agent.PORT[0] = CONFIG['port']
MENU = options.Menu(sync.YH, db)
push.init(db)
db.x('CREATE TABLE IF NOT EXISTS daily(d TEXT PRIMARY KEY, net_worth REAL, accounts_total REAL, invested REAL, '
     'day_change REAL, data TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP)')
db.x('CREATE TABLE IF NOT EXISTS live_points(ts REAL PRIMARY KEY, value REAL NOT NULL, session TEXT)')
if 'loan' not in {r['name'] for r in db.q('PRAGMA table_info(live_points)')}:
    db.x('ALTER TABLE live_points ADD COLUMN loan REAL')     # the margin loan at that moment, for the Assets chart
ALERT_DEFAULTS = {'monday_menu': True, 'margin': True, 'margin_threshold': 2000, 'big_move_pct': 5.0, 'doom': True, 'called_away': True,
                  'weekly': True, 'news': True, 'bands': True, 'roll': True, 'computer': True, 'btc_calls': True, 'calls_today': True,
                  'open_orders': True, 'open_orders_hour': 22.0}
STATE = {'started': time.time(), 'data_v': 1, 'quote_v': 0, 'model': None, 'model_key': None, 'model_at': 0, 'menu': None, 'menu_at': 0,
         'sync': {}, 'errors': [], 'seen': time.time()}
JOB = {'running': False, 'step': '', 'error': None, 'done': False, 'waiting': False, 'skip': False}       # the first sync after linking a brokerage
LOCK = threading.Lock()
MAX_UPLOAD = 25 * 1024 * 1024


def log(*a):
    print(datetime.now().strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)


# pages anyone can take out of the menu (Data and settings, Features); the rest have a switch of their own or are core
MENU_PAGES = ('advice', 'market', 'briefing', 'tax', 'assets', 'doom', 'euphoria', 'stock', 'week')


def bump():
    STATE['data_v'] += 1
    STATE['menu'] = None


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
        estimate.refresh_models(db, sync.YH, held, log=log)
        if estimate.session() != 'regular':
            estimate.refresh_bars(sync.YH, log=log)
    estimate.compute(db, sync.cached_quotes(db), held)


def model(force=False, stale_ok=False):
    """The model for the current data and prices. stale_ok: while the background loop is rebuilding it (after new
    prices), return the last one at once instead of waiting, so a page never waits on a rebuild it did not ask for."""
    if not force and STATE['model'] is not None and STATE['model_key'] == (STATE['data_v'], STATE['quote_v']):
        return STATE['model']
    if stale_ok and not force and STATE['model'] is not None:
        if not LOCK.acquire(blocking=False):
            return STATE['model']
        LOCK.release()
    with LOCK:
        key = (STATE['data_v'], STATE['quote_v'])
        if not force and STATE['model'] is not None and STATE['model_key'] == key:
            return STATE['model']
        m = analytics.build(db, quotes_now())
        m['sync'] = STATE['sync']
        m['estimate'] = estimate.summary(m)
        m['trades_options'] = bool(db.setting('trades_options', False))
        m['crystal_on'] = bool(db.setting('crystal_on', False))
        m['bitcoin_on'] = bool(db.setting('bitcoin_on', False))
        m['congress_on'] = bool(db.setting('congress_on', True))
        m['menu_hidden'] = [x for x in db.setting('menu_hidden', []) or [] if x in MENU_PAGES]
        m['country'], m['country_how'] = region.country(db)
        m['desktop_alerts'] = push.desktop_on(db)
        m['margin_on'], m['margin_how'] = margin_state(m)
        if not m['margin_on']:
            m['margin_off'] = m['margin']                    # kept for Data and settings; every page and alert sees none
            m['margin'], m['leverage'] = [], None
            if m.get('grades'):                                # and the report card goes on without its margin grade
                m['grades'] = analytics.regrade({k: v for k, v in m['grades']['items'].items() if k != 'margin'})
        m['nfa_advising'] = bool(db.setting('nfa_advising', False))
        m['premium_goal'] = goal.summary(m, db.setting('option_rules', {}) or {})
        STATE['model'], STATE['model_key'], STATE['model_at'] = m, key, time.time()
        return m


def menu(force=False):
    age = time.time() - STATE['menu_at']
    session = market.session_now()
    max_age = 600 if session == 'regular' else 3600
    if not force and STATE['menu'] is not None and age < max_age:
        return STATE['menu']
    m = model()
    rules = dict(db.setting('option_rules', {}) or {})
    auto = db.setting('macro_auto', []) or []
    rules['macro_dates'] = sorted(set(rules.get('macro_dates') or []) | {x['d'] for x in auto})
    rules['macro_labels'] = {x['d']: x['label'] for x in auto}
    rules['margin_floor'] = float({**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})}['margin_threshold'])   # puts keep the buffer over it
    watch = rules.get('watch') or options.DEFAULT_RULES['watch']
    q = quotes_now()
    back = buyback.active(db, m, m['today'], price_now) if m.get('sells_options') else []
    prices = analytics.Prices(db, set(watch) | {p['symbol'] for p in m['positions']} | {b['symbol'] for b in back})
    v = STATE.get('menu_v', 0)
    syms = set(watch) | {p['symbol'] for p in m['positions'] if p['class'] != 'Crypto' and not p['symbol'].endswith('-USD')}
    built = MENU.build(m, q, prices, rules, back, bands=band_readings(syms, prices), band_test=band_test())
    try:
        btc_on = m.get('bitcoin_on')
        spot = btc_spot() if btc_on and market.session_now() != 'regular' else None
        built['plan'] = goal.plan(MENU, built, m, q, rules, m['premium_goal'], prices, calib=goal.calibration(db), spot=spot)
        if btc_on:
            btc_ladders(built['plan'])
        goal.remember(db, built['plan'])
        built['plan']['record'] = goal.record(db)
    except Exception as e:
        log('call plan:', e)
        traceback.print_exc()
    if STATE.get('menu_v', 0) == v:                  # not when a buy-back answer came in while the chains were read
        STATE['menu'], STATE['menu_at'] = built, time.time()
    return built


def btc_spot():
    """Spot bitcoin funds at Bitcoin's price now, for orders left overnight (fin/goal.py): {symbol: (price, bitcoin a
    share)}. Bitcoin trades all night, so this is closer to the open than the fund's last trade. The overnight estimate
    (fin/estimate.py) when the fund has one, so the orders and the pages use one price."""
    try:
        d = bitcoin_state(lite=True)
    except Exception as e:
        log('bitcoin spot:', e)
        return {}
    btc = d.get('btc')
    return {r['symbol']: (r['price'] if r.get('est') and r.get('price') else btc * r['bps'], r['bps'])
            for r in d.get('rows') or () if r['symbol'] in bitcoin.SPOT and r.get('bps') and btc}


def btc_ladders(plan):
    """Bitcoin funds with calls every weekday (IBIT): the Bitcoin tab's ladder of strikes in place of one strike in the
    calls due today, so the two pages say the same, and the week's pace with it."""
    try:
        calls = {c['symbol']: c for c in bitcoin_state().get('calls') or () if c.get('picks') and c.get('daily')}
    except Exception as e:
        log('bitcoin ladders:', e)
        return
    for row in plan.get('due') or ():
        c = calls.get(row['symbol'])
        if not c or c['expiry'] != row['expiry'] or row.get('open'):
            continue
        legs = [{'strike': x['strike'], 'n': x['n'], 'premium': x['premium'], 'delta': x.get('delta')} for x in c['picks']]
        credit = round(sum(x['premium'] * 100 * x['n'] for x in legs), 2)
        plan['today_credit'] = round(plan['today_credit'] + credit - (row.get('credit') or 0), 2)
        plan['pace'] = round(plan['pace'] + credit - (row.get('credit') or 0), 2)
        row.update(ladder=legs, credit=credit, contracts=sum(x['n'] for x in legs))
    plan['on_pace'] = bool(plan['goal']) and plan['pace'] >= plan['goal']


def price_now(sym):
    """Today's price of any symbol: the holding's live price, else the quote, else the last daily close."""
    m = STATE['model']
    p = next((x['price'] for x in (m or {}).get('positions') or () if x['symbol'] == sym and x.get('price')), None)
    if p:
        return p
    q = (quotes_now().get(sym) or {}).get('regularMarketPrice')
    if q:
        return q
    r = db.one('SELECT close FROM prices WHERE symbol=? ORDER BY d DESC LIMIT 1', (sym,))
    return r['close'] if r else None


def buyback_state(m):
    """The Options page's Getting shares back card: plans, recent call-aways and the ones still to ask about."""
    if not m.get('sells_options'):
        return {'on': False, 'plans': [], 'recent': [], 'pending': []}
    today = m['today']
    return {'on': True, 'plans': buyback.plans(db, m, today, price_now), 'recent': buyback.recent(db, m, today, price_now),
            'pending': buyback.pending(db, m, today, price_now), 'record': buyback.record(db, m), 'itm': buyback.itm_calls(db, m, today, every=True),
            'ask_days': buyback.ASK_DAYS, 'list_days': buyback.LIST_DAYS, 'wash_days': buyback.WASH}


def theta_state():
    """Time decay on every contract sold and still open (fin/theta.py): how much of its time value has paid out, and its
    time value from the sale to expiry for the chart. Worked out again every 3 minutes in the session."""
    m = model(stale_ok=True)
    keep = 180 if market.session_now() == 'regular' else 1800
    hit = STATE.get('theta')
    if hit and hit[1] is m and time.time() - hit[0] < keep:
        return hit[2]
    q = quotes_now()
    r = ((q.get('^IRX') or {}).get('regularMarketPrice') or 4.0) / 100
    if not hasattr(MENU, 'bars'):
        MENU.bars = theta.Bars(sync.YH)
    shorts = [(a, o) for a in m['accounts'] for o in a.get('options') or () if o['qty'] < 0 and o.get('status') == 'open']
    prices = analytics.Prices(db, {o['underlying'] for _, o in shorts}) if shorts else None
    rows = []
    for a, o in shorts:
        sym = o['underlying']
        s = price_now(sym) or o.get('underlying_price')
        mark = theta.mid(q.get(o.get('occ')) or {})
        mark = mark if mark is not None else o.get('mark')
        try:
            first = min(lot['date'] for lot in theta.lots_of(o))
            bars = MENU.bars.get(sym, theta.unix(datetime.fromisoformat(first + 'T09:00')))
            t = theta.track(o, s, mark, bars, r=r, daily=lambda d, sym=sym: prices.px(sym, d))
        except Exception as e:
            log('theta:', sym, e)
            t = None
        if t:
            rows.append({**t, 'account_id': a['id'], 'account': a['name']})
    out = {'rows': rows, 'at': datetime.now().isoformat(timespec='seconds')}
    STATE['theta'] = (time.time(), m, out)
    return out


def roll_state(m):
    """Rolls for the covered calls in the money (fin/options.py Menu.rolls), for the roll-window alert: kept 5 minutes."""
    hit = STATE.get('rolls')
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    rules = {**(db.setting('option_rules', {}) or {})}
    out = MENU.rolls(m, quotes_now(), rules)
    STATE['rolls'] = (time.time(), out)
    return out


# ---- Basis on a phone (fin/phone.py) and keeping it on (fin/servermode.py) ------------------------------------------
PHONE_HOSTS = set()                                       # the Tailscale address the phone uses, answered like our own


def phone_hosts():
    PHONE_HOSTS.clear()
    PHONE_HOSTS.update(phone.hosts(db))


def phone_start():
    """At start: pick up (or point again) the Tailscale address, so a phone can open this copy."""
    try:
        phone.refresh(db, CONFIG['port'])
    except Exception as e:
        log('phone:', e)
    phone_hosts()


def keep_on():
    """Basis stays running after its window closes: Server Mode on, or a home server's service."""
    return SERVICE or servermode.on(db)


def phone_state(local):
    """The phone setup's view: Tailscale here and the phones on the account, the address, what the phone has done."""
    s = phone.saved(db)
    st = phone.status() if local or SERVICE else {}
    subs = [{'id': r['id'], 'label': r['label'], 'ok': bool(r['last_ok']) or not r['last_error']} for r in db.q('SELECT id, label, last_ok, last_error FROM push_subs')]
    served = [{'host': h, 'port': p} for h, p, lp in phone.served() if lp == CONFIG['port']] if (local or SERVICE) and st.get('installed') else []
    return {'platform': phone.platform(), 'local': local, 'service': SERVICE, 'tailscale': st, 'links': phone.LINKS,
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
    if act == 'serve':
        r = phone.serve(CONFIG['port'])
        if r.get('host'):
            phone.remember(db, r)
            phone_hosts()
            db.log(f"Phone address set: {r['url']}")
        return r
    if act == 'forget':
        phone.forget(db)
        phone_hosts()
        db.log('Phone address removed')
        return {'ok': True}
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
    if not {**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})}.get('computer', True):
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
        if now - (STATE.get('alive_at') or 0) >= 60:
            db.set_setting('alive', now)
            STATE['alive_at'] = now
        last = now
        time.sleep(30)


def roll_alert(r):
    """The alert for a covered call whose roll window just opened: what to roll into and the price to name."""
    tm, tg, n = r['timing'], r['pick'], r['qty']
    p0, best, end = tm['points'][0], tm['points'][tm['rec']], tm['points'][tm['end']]
    o = tm.get('order') or {}
    body = (f"{(p0.get('harvested') or 0) * 100:.0f}% of its time decay is in. Roll to the {int(tg['expiry'][5:7])}/{int(tg['expiry'][8:])} "
            f"${tg['strike']:g} call")
    if o:
        body += f": choose {'Credit' if o['side'] == 'credit' else 'Debit'} and name ${o['limit']:.2f} a share"
    body += f", by {end['label']} at the latest."
    if tm['rec'] and tm.get('rec_limit') is not None:
        body += f" Best {best['label']}: about ${tm['rec_limit']:.2f} if the price holds."
    return {'title': f"Time to roll {r['symbol']} {r['strike']:g} call", 'body': body, 'url': '/options', 'tag': 'roll'}


def wheel_trades():
    """Wheel trades from the current model (fin/wheel.py), rebuilt when the model is."""
    m = model(stale_ok=True)
    if STATE.get('wheel_for') is not m:
        STATE['wheel'], STATE['wheel_for'] = wheel.build(db, m), m
    return STATE['wheel']


# ---- Bollinger bands (fin/bands.py) --------------------------------------------------------------------------------
def band_universe(m):
    """The holdings the bands cover: stocks and funds, no coins. symbol -> is a fund."""
    return {p['symbol']: p['class'] != 'Stock' for p in m['positions'] if p['class'] != 'Crypto' and not p['symbol'].endswith('-USD')}


def band_test(wait=False):
    """What each band setup has done on the stocks you hold (fin/bands.py test, daily closes since 2009). Worked out
    again in its own thread once a week, or when a holding with history is new to it; wait: the first one now."""
    t = db.setting('bands_test')
    if STATE.get('bands_running'):
        th = STATE.get('bands_thread')
        if wait and t is None and th:
            th.join(120)
            return db.setting('bands_test')
        return t
    m = model(stale_ok=True)
    have = {r['symbol'] for r in db.q('SELECT DISTINCT symbol FROM stock_daily')}
    new = (set(band_universe(m)) & have) - set((t or {}).get('syms') or [])
    if t and time.time() - (t.get('built') or 0) < 7 * 86400 and not new:
        return t
    STATE['bands_running'] = True

    def run():
        try:
            series = {}
            for sym, fund in band_universe(m).items():
                d, c, a = stock.daily(db, sym)
                if len(d) > bands.START + 30:
                    series[sym] = (d, c, a, fund)
            out = bands.test(series, m['today'])
            out['built'], out['syms'] = time.time(), sorted(series)
            db.set_setting('bands_test', out)
            STATE['trades'] = None
        except Exception as e:
            log('band test:', e)
        finally:
            STATE['bands_running'] = False
    if t is None and wait:
        run()
        return db.setting('bands_test')
    STATE['bands_thread'] = threading.Thread(target=run, daemon=True)
    STATE['bands_thread'].start()
    return t


def band_readings(syms, prices=None):
    """Where each stock sits in its bands now: daily closes with the last regular-session price as its day's bar."""
    prices = prices or analytics.Prices(db, syms)
    q = sync.cached_quotes(db)
    out = {}
    for sym in syms:
        b = prices.bars.get(sym)
        if not b or not b[0]:
            continue
        qq = q.get(sym) or {}
        live, day = qq.get('regularMarketPrice'), None
        if live and qq.get('regularMarketTime'):
            day = datetime.fromtimestamp(qq['regularMarketTime'], timezone.utc).date().isoformat()     # a session time is the same day in UTC
        try:
            r = bands.reading(b[0], b[1], b[2], live, day)
        except Exception as e:
            log(f'bands {sym}:', e)
            continue
        if r:
            out[sym] = r
    return out


def trade_state(force=False):
    """The Options tab's Trading page: holdings outside their bands now, each with how its kind of setup tested and a contract
    to buy; the holdings closest to a band; and the test. Cached 10 minutes in the session, an hour otherwise."""
    m = model(stale_ok=True)
    if not m.get('trades_options'):
        return {'on': False}
    t = band_test(wait=True)
    cached = STATE.get('trades')
    max_age = 600 if market.session_now() == 'regular' else 3600
    if cached and not force and time.time() - cached['at'] < max_age:
        return cached['d']
    uni = band_universe(m)
    pos = {p['symbol']: p for p in m['positions']}
    reads = band_readings(set(uni))
    r = ((quotes_now().get('^IRX') or {}).get('regularMarketPrice') or 4.0) / 100
    setups, near = [], []
    for sym, rd in reads.items():
        cls = 'fund' if uni[sym] else 'stock'
        p = pos.get(sym) or {}
        base = {'symbol': sym, 'name': p.get('name'), 'class': cls, 'weight': p.get('weight'),
                **{k: rd[k] for k in ('price', 'mid', 'up', 'lo', 'pb', 'side', 'kind', 'days_out', 'quiet', 'uptrend', 'sma200', 'vol', 'live')}}
        if not rd['side']:
            if rd['pb'] >= 0.9 or rd['pb'] <= 0.1:
                near.append(base)
            continue
        right = 'P' if rd['side'] == 'above' else 'C'
        bt = ((t or {}).get('buy') or {}).get(cls) or {}
        st = (bt.get('puts' if right == 'P' else 'calls') or {})
        item = {**base, 'right': right, 'tested': st.get(rd['kind']), 'tested_all': st.get('all'), 'any_move': bt.get('move'),
                'good': bands.good(st.get(rd['kind'])), 'record': (((t or {}).get('per') or {}).get(sym) or {}).get(rd['side']) or [],
                'chart': rd['chart'], 'contract': None}
        try:
            item['contract'] = MENU.trade(sym, right, rd['price'], rd['mid'], r)
        except Exception as e:
            item['contract_error'] = str(e)[:80]
        c = item['contract']
        if c:
            c['iv_ratio'] = c['iv'] / rd['vol'] if rd['vol'] else None
        setups.append(item)
    setups.sort(key=lambda x: (not x['good'], -((x['tested'] or {}).get('avg') or -9), -(x['weight'] or 0)))
    near.sort(key=lambda x: -abs(x['pb'] - 0.5))
    out = {'on': True, 'at': datetime.now().isoformat(timespec='seconds'), 'market': market.session_now(), 'setups': setups,
           'near': near[:8], 'covered': len(reads), 'test': {k: v for k, v in (t or {}).items() if k != 'per'} if t else None,
           'testing': bool(STATE.get('bands_running')), 'sells_options': bool(m.get('sells_options')),
           'rules': {'hold': bands.HOLD, 'expiry': bands.EXPIRY, 'run': bands.RUN, 'iv_over': bands.IV_OVER, 'spread': bands.SPREAD,
                     'cap': bands.CAP, 'delta': options.BAND_DELTA}}
    STATE['trades'] = {'at': time.time(), 'd': out}
    return out


# ---- Basis Advising (fin/advice.py) ---------------------------------------------------------------------------------
def advice_state(force=False):
    """The Basis Advising reads: the scorecard, each account against VOO, the takes and Bitcoin tried on your history.
    Worked out again when the data or prices change, at most every 5 minutes."""
    m = model(stale_ok=True)
    if not m.get('nfa_advising'):
        return {'on': False}
    key = (STATE['data_v'], STATE['quote_v'])
    c = STATE.get('advice')
    if c and not force and (c['key'] == key or time.time() - c['at'] < 300):
        return c['d']
    dates = m['history']['dates']
    px = analytics.Prices(db, ['BTC-USD'])
    btc = [px.on('BTC-USD', d) for d in dates]
    ctx = {}
    try:
        ctx['grades'] = {r['symbol']: r['grade'] for r in stocks_state()['rows'] if r.get('grade')}
    except Exception as e:
        log('advice: grades', e)
    try:
        ch = warchest.summary(db, m, doom.compute(db), personal_series(m)) if m.get('margin') else None
        if ch:
            ctx['line'], ctx['crashes'] = ch.get('line'), [r for r in ch.get('crashes') or () if r.get('spx') is not None]
    except Exception as e:
        log('advice: liquidation line', e)
    try:
        ctx['cash_held'] = {a['name']: a['held'] for a in options.put_room(m)}
    except Exception as e:
        log('advice: puts', e)
    d = advice.build(m, btc, ctx)
    d.update({'on': True, 'at': datetime.now().isoformat(timespec='seconds'), 'dates': dates})
    STATE['advice'] = {'key': key, 'at': time.time(), 'd': d}
    return d


# ---- background market data ----------------------------------------------------------------------------------------
def margin_state(m):
    """(on, how) for margin: your choice in Data and settings, else on when an account is a margin account (SnapTrade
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
    rules = db.setting('option_rules', {}) or {}
    watch = list(dict.fromkeys((rules.get('watch') or options.DEFAULT_RULES['watch']) + doom_watch()))
    held = [p['symbol'] for p in m['positions']] + [x['symbol'] for x in m['manual'] if x.get('symbol')]
    occ = [o['occ'] for o in m['options']['open'] if o.get('status') == 'open']
    back = buyback.symbols(db, m, m['today']) if m.get('sells_options') else []
    return m, sorted(set(m['symbols_needed']) | set(watch) | set(back)), held + watch + back + occ + analytics.BENCH + analytics.EXTRA + ['^TNX'] + list(estimate.FACTORS)


def doom_watch():
    """Tickers added on the Doom dashboard (the options watch list is analyzed too)."""
    return db.setting('doom_watch', []) or []


def dip_symbols(m):
    rules = db.setting('option_rules', {}) or {}
    watch = list(dict.fromkeys((rules.get('watch') or options.DEFAULT_RULES['watch']) + doom_watch()))
    out = []
    for p in m['positions']:
        if p['class'] == 'Crypto' or p['symbol'].endswith('-USD'):
            continue
        out.append((p['symbol'], 'stock' if p['class'] == 'Stock' else 'fund'))
    held = {x for x, _ in out}
    out += [(w, 'stock') for w in watch if w not in held]
    return out, watch


def start_dip_refresh(m, kinds=None):
    syms, _ = dip_symbols(m)
    def run():
        n = dip.refresh(db, sync.YH, syms, kinds=kinds, log=log)
        if n:
            STATE['dip'] = None
    threading.Thread(target=run, daemon=True).start()


# ---- stock analysis (fin/stock.py) --------------------------------------------------------------------------------
SYM_OK = lambda s: bool(s) and len(s) <= 12 and all(ch.isalnum() or ch in '.-^=' for ch in s)


def stock_symbols(m):
    """The stocks the graded list covers: your holdings, the Doom watch list and the ones you looked up lately."""
    out = {}
    for p in m['positions']:
        if SYM_OK(p['symbol']):
            out.setdefault(p['symbol'], 'held')
    for s in doom_watch():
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
    mg = (m.get('margin') or [None])[0] or {}
    index_pe = {}
    try:
        for key in ('sp500_pe', 'ndx_pe'):
            r = db.one('SELECT d, value FROM valuation WHERE series=? ORDER BY d DESC LIMIT 1', (key,))
            if r:
                index_pe[key] = r['value']
    except Exception:
        pass                                             # no valuation table yet
    return {'today': date.today().isoformat(), 'doom': STATE.get('doom'), 'euphoria': STATE.get('euphoria'), 'quotes': q,
            'voo': stock.Series(vd, vc, va, voo_now) if vd else None, 'spx': ([r[0] for r in spx], [r[1] for r in spx]),
            'm2': m2.M2(db), 'positions': {p['symbol']: p for p in m['positions']}, 'index_pe': index_pe,
            'rates': {r['symbol']: r['pct'] for r in mg.get('rows', []) if r.get('pct') is not None},
            'base_rate': 0.25 * (mg.get('scale') or 1) if mg else None, 'follow': congress.followed(db),
            'congress': bool(m.get('congress_on', True))}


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
    if ctx.get('base_rate') is not None:
        mine = ctx['rates'].get(sym)
        rate = {'rate': mine if mine is not None else (1.0 if (price or 0) < 3 else min(1.0, ctx['base_rate'])), 'yours': mine is not None}
    return stock.analyze(db, sym, {**ctx, 'price': price, 'quote': q, 'position': pos, 'margin_rate': rate})


def stock_state(sym):
    """One symbol's full analysis, fetching from Yahoo whatever is stale first."""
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
    stock.refresh(db, sync.YH, 'VOO', log=log, news=False)
    a = stock_one(sym, stock_ctx())
    if a.get('empty'):
        return {'error': f'Yahoo has no current price for {sym}.'}
    if sym not in {p['symbol'] for p in model()['positions']}:
        recent = [sym] + [s for s in db.setting('stock_recent', []) or [] if s != sym]
        db.set_setting('stock_recent', recent[:12])
    a['in_watch'] = sym in doom_watch()
    # what the option contracts members bought are worth now
    today = date.today().isoformat()
    sm = a.get('smart') or {}
    occs = {congress.occ(t) for t in sm.get('trades') or [] if t.get('opt') and t['opt']['expiry'] >= today} - {None}
    if occs:
        try:
            oq = sync.YH.quotes(sorted(occs))
        except Exception as e:
            log('congress options', e)
            oq = {}
        for t in sm.get('trades') or []:
            q = oq.get(congress.occ(t) or '')
            if q:
                t['opt_now'] = q.get('regularMarketPrice')
        for m in sm.get('members') or []:
            for o in m['options']:
                q = oq.get(congress.occ({'ticker': sym, 'opt': o}) or '')
                if q:
                    o['now'] = q.get('regularMarketPrice')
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


def congress_member(pid):
    """Every trade one member of Congress reported, with the price now, the return since and VOO over the same days."""
    if not pid or len(pid) > 12 or not pid.isalnum():
        raise ValueError('member')
    trades = congress.for_member(db, pid)
    if not trades:
        return {'error': 'No trades for that member.'}
    today = date.today().isoformat()
    ctx = stock_ctx()
    q = dict(ctx['quotes'])
    need = sorted({t['ticker'] for t in trades if t['ticker']} - set(q))
    occs = sorted({congress.occ(t) for t in trades if t.get('opt') and t['opt']['expiry'] >= today} - {None})
    for i in range(0, len(need + occs), 40):
        try:
            q.update(sync.YH.quotes((need + occs)[i:i + 40]))
        except Exception as e:
            log('congress quotes', e)
    voo = ctx['voo']
    for t in trades:
        lq = q.get(t['ticker']) if t['ticker'] else None
        now = analytics.live_price(lq, est=False)['live'] if lq else None
        t['now'] = now
        if t.get('opt'):
            oq = q.get(congress.occ(t) or '')
            t['opt_now'] = oq.get('regularMarketPrice') if oq else None
        elif now and t.get('price') and t['kind'] in ('buy', 'sell'):
            t['since'] = now / t['price'] - 1
            t['voo'] = voo.ret(t['tx_date']) if voo else None
            if t['kind'] == 'buy' and t.get('size'):
                t['gain'] = t['size'] * (now - t['price'])
    buys = [t for t in trades if t['kind'] == 'buy' and not t.get('opt') and t.get('since') is not None and t.get('dollars')]
    w = sum(t['dollars'] for t in buys)
    vb = [t for t in buys if t.get('voo') is not None]
    vw = sum(t['dollars'] for t in vb)
    first = trades[-1]
    summary = {'count': len(trades), 'first': min(t['tx_date'] for t in trades if t['tx_date']), 'last': trades[0]['tx_date'],
               'stocks': len({t['ticker'] for t in trades if t['ticker']}),
               'bought': sum(t['dollars'] or 0 for t in trades if t['kind'] == 'buy'),
               'sold': sum(t['dollars'] or 0 for t in trades if t['kind'] == 'sell'),
               'buys': len(buys), 'wins': sum(1 for t in buys if t['since'] > 0),
               'ret': sum(t['dollars'] * t['since'] for t in buys) / w if w else None,
               'ret_same': sum(t['dollars'] * t['since'] for t in vb) / vw if vw else None,
               'voo': sum(t['dollars'] * t['voo'] for t in vb) / vw if vw else None,
               'gain': sum(t.get('gain') or 0 for t in buys)}
    return {'member': {k: first[k] for k in ('pol_id', 'name', 'party', 'chamber', 'state')}, 'followed': pid in congress.followed(db),
            'trades': trades, 'summary': summary, 'state': congress.state(db)}


def congress_lately():
    if not db.setting('congress_on', True):
        return {'off': True}
    d = congress.lately(db, date.today().isoformat(), 90, congress.followed(db))
    d['state'] = congress.state(db)
    d['follow'] = congress.followed(db)
    return d


def start_congress_refresh():
    def run():
        if congress.refresh(db, log=log):
            STATE['stocks'] = STATE['dip'] = None
    threading.Thread(target=run, daemon=True).start()


CRYSTAL = os.path.join(DATA, 'crystal')


def start_crystal_refresh():
    """Crystal Ball's data (fin/crystal.py) in its own thread. config.json can name a Bitcoin node and a mempool API:
    {"crystal": {"node": ["bitcoin-cli", "-datadir=..."], "mempool": "http://127.0.0.1:8999"}}."""
    if STATE.get('crystal_running'):
        return
    STATE['crystal_running'] = True
    cfg = CONFIG.get('crystal') or {}

    def run():
        try:
            crystal.refresh(CRYSTAL, log=log, yahoo=sync.YH, node=cfg.get('node') or None,
                            mempool=cfg.get('mempool') or 'https://mempool.space')
            STATE['crystal'] = crystal.eras(crystal.analyze(CRYSTAL), CRYSTAL)
        except Exception as e:
            log('crystal:', e)
        finally:
            STATE['crystal_running'] = False
    threading.Thread(target=run, daemon=True).start()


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
    cfg = {**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})}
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


def sell_first(qs):
    """What to sell first on the Margin page (fin/sellfirst.py): the sales that bring a margin account to a goal."""
    m = model(stale_ok=True)
    if not m['margin']:
        return {'none': True}
    acct = qs.get('account')
    mg = next((x for x in m['margin'] if str(next((a['id'] for a in m['accounts'] if a['name'] == x['account']), '')) == acct), m['margin'][0])
    key = (STATE['data_v'], STATE['quote_v'])
    c = STATE.get('sell_ctx')
    if not c or c['key'] != key:
        try:
            taxer, wash = tax.pricer(db, m) if m.get('country') == 'US' else (None, set())     # US federal tax only
        except Exception as e:
            log('sell first: tax', e)
            taxer, wash = None, set()
        try:
            grades = {r['symbol']: r['grade'] for r in stocks_state()['rows'] if r.get('grade')}
        except Exception as e:
            log('sell first: grades', e)
            grades = {}
        c = STATE['sell_ctx'] = {'key': key, 'taxer': taxer, 'wash': wash, 'grades': grades}
    out = sellfirst.plan(m, mg, qs.get('goal') or 'drop', qs.get('target'), c['grades'], c['taxer'], c['wash'], m['today'])
    out['accounts'] = [{'id': next((a['id'] for a in m['accounts'] if a['name'] == x['account']), None), 'name': x['account']} for x in m['margin']]
    out['alert_line'] = float({**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})}['margin_threshold'])
    return out


def week_state(mon=None):
    """The Weekly review (fin/week.py) for the week starting mon (a Monday), by default the newest that has ended."""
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


def crystal_state():
    """The Crystal Ball's reading, once the switch is on (Data and settings). Off, nothing is fetched."""
    if not db.setting('crystal_on', False):
        return {'on': False}
    d = STATE.get('crystal')
    if d is None and os.path.exists(os.path.join(CRYSTAL, 'cm.json')):
        try:
            d = STATE['crystal'] = crystal.eras(crystal.analyze(CRYSTAL), CRYSTAL)
        except Exception as e:
            log('crystal:', e)
    if d is None:
        if not os.environ.get('BASIS_TEST'):
            start_crystal_refresh()
        return {'on': True, 'waiting': True}
    return {**d, 'on': True}


def bitcoin_state(force=False, lite=False):
    """The Bitcoin page (fin/bitcoin.py), kept a minute: sats held, the stack, the Crystal Ball's top and bottom in your
    sats, a buying guide, and covered calls on the bitcoin held in shares. Refresh reads the published figures again.
    Only while the Bitcoin tab is switched on (setting bitcoin_on)."""
    if not db.setting('bitcoin_on', False):
        return {'on': False}
    hit = STATE.get('bitcoin') or (STATE.get('bitcoin_lite') if lite else None)
    if hit and not force and time.time() - hit[0] < 60 and hit[1] == STATE['data_v']:
        return hit[2]
    m = model()
    rules = dict(db.setting('option_rules', {}) or {})
    line = float({**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})}['margin_threshold'])
    if force:
        MENU.cache.clear()
        bitcoin.forget()
    d = bitcoin.state(db, sync.YH, m, quotes_now(), crystal_state(), MENU, rules, line, lite=lite)
    try:
        bitcoin.record_stack(db, d)                  # a reading of the stack for the page's day and week views
    except Exception as e:
        log('stack reading:', e)
    if lite:
        STATE['bitcoin_lite'] = (time.time(), STATE['data_v'], d)
        return d
    d['btc_calls_alert'] = {**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})}.get('btc_calls', True)
    STATE['bitcoin'] = (time.time(), STATE['data_v'], d)
    return d


def start_stock_refresh(m):
    syms = ['VOO'] + [s for s, _ in stock_symbols(m)]
    if STATE.get('stock_running'):
        return
    STATE['stock_running'] = True

    def run():
        try:
            n = 0
            for s in syms:
                try:
                    if stock.refresh(db, sync.YH, s, log=log, news=False):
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


def worker():
    last_hist = last_prof = last_div = last_q = 0
    last_backup = None
    time.sleep(2)
    while True:
        try:
            session = market.session_now()
            now = time.time()
            m, all_syms, live = needed_symbols()
            first = min((a['first_date'] for a in m['accounts'] if a.get('first_date')), default=date.today().isoformat())
            start = (date.fromisoformat(first) - timedelta(days=45)).isoformat()
            et = market.eastern_now()
            held_now = {p['symbol'] for p in m['positions']}
            if not JOB['running'] and held_now - STATE.get('held_seen', set()):
                last_hist = last_prof = last_div = 0             # a new holding: its history, sector and dividends now
                STATE['held_seen'] = held_now
            if not JOB['running'] and start < STATE.get('hist_start', start):
                last_hist = 0                                    # the history reaches further back now: its prices too
            if now - last_hist > 6 * 3600 or (et.hour == 16 and et.minute >= 30 and now - last_hist > 1800):
                n = sync.history(db, all_syms, start, log=log)
                last_hist = now
                STATE['hist_start'] = start
                STATE['sync']['history'] = datetime.now().isoformat(timespec='seconds')
                if n:
                    bump()
            interval = {'regular': 30, 'pre': 60, 'post': 60}.get(session, 60 if estimate.enabled(db) else 300)
            if now - last_q > interval:
                q = sync.quotes(db, live)
                last_q = now
                try:
                    estimate_now(m)
                except Exception as e:
                    log('estimate:', e)
                STATE['quote_v'] += 1
                STATE['sync']['quotes'] = datetime.now().isoformat(timespec='seconds')
                STATE['sync']['session'] = session
                STATE['sync']['quote_count'] = len(q)
                record_live(session)
            if now - last_prof > 12 * 3600:
                if sync.profiles(db, [s for s in all_syms if s in set(live)], log=log):
                    bump()
                last_prof = now
            if now - last_div > 6 * 3600:
                held = [p['symbol'] for p in m['positions']]
                if sync.dividends(db, held, log=log):
                    bump()
                last_div = now
                STATE['sync']['dividends'] = datetime.now().isoformat(timespec='seconds')
                if sync.ath(db, held, log=log):
                    bump()
            # intraday charts: 1D every 2 minutes in the session (5 in pre/after hours), 1W every 15
            for rng, every in (('1d', {'regular': 120, 'pre': 300, 'post': 300}.get(session, 1800)),
                               ('5d', 900 if session != 'closed' else 3600)):
                if now - STATE.get('intra_at_' + rng, 0) > every:
                    STATE['intra_at_' + rng] = now
                    build_intraday(rng)
            st = snaptrade.public_state()
            loading = any(snaptrade.still_loading(db, r['account_id']) for r in db.q('SELECT DISTINCT account_id FROM snap_accounts WHERE account_id IS NOT NULL'))
            if st['registered'] and not JOB['running'] and db.one('SELECT snap_id FROM snap_accounts LIMIT 1') and \
                    now - STATE.get('snap_at', 0) > (300 if loading else 3600 if session == 'regular' else 6 * 3600):
                STATE['snap_at'] = now
                try:
                    res = snaptrade.sync(db, log=log)
                    if res['new_rows'] or res['accounts']:
                        bump()
                    after_sync(res)
                except Exception as e:
                    log('snaptrade sync:', e)
            update.check(db.setting('update', {}) or {})
            if st['registered'] and now - STATE.get('rank_at', 0) > 12 * 3600 and db.one('SELECT snap_id FROM snap_accounts LIMIT 1'):
                STATE['rank_at'] = now
                try:
                    wealth_rank()
                except Exception as e:
                    STATE['rank_at'] = now - 11 * 3600         # try again in an hour
                    log('wealth rank:', e)
            if now - STATE.get('val_at', 0) > 20 * 3600 or (et.hour == 17 and now - STATE.get('val_at', 0) > 3 * 3600):
                STATE['val_at'] = now
                try:
                    valuation.refresh(db, log=log)
                    STATE['market'] = None
                except Exception as e:
                    log('valuation:', e)
            # doom dashboard data (fundamentals daily, earnings history weekly, crowd mood every 6 hours) in its own thread
            if now - STATE.get('dip_at', 0) > 1800:
                STATE['dip_at'] = now
                start_dip_refresh(m)
            # trades Congress reported (Capitol Trades): the full history once (resumed every 10 minutes until it is all
            # in), then new reports every 6 hours
            if now - STATE.get('congress_at', 0) > (6 * 3600 if congress.state(db)['full'] else 600) and db.setting('congress_on', True):
                STATE['congress_at'] = now
                start_congress_refresh()
            # the Bitcoin page's stack: a reading every few minutes, so its day and week views move as holdings and a
            # company's bitcoin per share do
            if now - STATE.get('btcstack_at', 0) > bitcoin.STACK_EVERY and db.setting('bitcoin_on', False):
                STATE['btcstack_at'] = now
                try:
                    bitcoin_state(lite=True)
                except Exception as e:
                    log('stack reading:', e)
            # Crystal Ball: once it has been opened, its data every hour (each source only when it is due)
            if now - STATE.get('crystal_at', 0) > 3600 and os.path.exists(os.path.join(CRYSTAL, 'cm.json')) and db.setting('crystal_on', False):
                STATE['crystal_at'] = now
                start_crystal_refresh()
            # Briefing: once it has been opened, the news every 3 hours (a pull also starts when the page is opened an hour on)
            last_brief = max(STATE.get('briefing_at', 0), (db.setting('briefing', {}) or {}).get('at') or 0)
            every = briefing.EVERY
            if et.weekday() < 5 and 6 <= et.hour < 20 and {**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})}.get('news') \
                    and db.one('SELECT id FROM push_subs LIMIT 1'):
                every = 3600                                    # news alerts go out within the hour on weekdays
            if db.setting('briefing') and now - last_brief > every:
                start_briefing_refresh()
            # stock analysis: holdings, watch list and recent look-ups (each part only when it is stale) in its own thread
            if now - STATE.get('stock_at', 0) > 3600:
                STATE['stock_at'] = now
                start_stock_refresh(m)
            # doom score: every 10 minutes in the session (CNN and the indexes move), every 3 hours otherwise; each
            # refresh also keeps the day's highest and lowest reading
            if now - STATE.get('doom_at', 0) > (600 if session == 'regular' else 3 * 3600):
                STATE['doom_at'] = now
                try:
                    doom.refresh(db, sync.YH, log=log)
                    doom.refresh_hilo(db, sync.YH, log=log)
                    warchest.refresh_old(db, sync.YH, log=log)
                    build_doom()
                except Exception as e:
                    log('doom:', e)
            alerts(m, session, et)
            if now - STATE.get('m2_at', 0) > 86400:
                try:
                    m2.refresh(db)
                    bump()
                except Exception as e:
                    log('M2:', e)
                STATE['m2_at'] = now
            if now - STATE.get('macro_at', 0) > 7 * 86400 or not db.setting('macro_auto'):
                try:
                    db.set_setting('macro_auto', macro.fomc_dates())
                except Exception as e:
                    log('fomc calendar:', e)
                STATE['macro_at'] = now
            today = date.today().isoformat()
            if last_backup != today:
                backup(today)
                last_backup = today
        except Exception as e:
            log('worker:', e)
            traceback.print_exc()
            STATE['errors'] = (STATE['errors'] + [f"{datetime.now():%H:%M} {e}"])[-10:]
        time.sleep(10)


def menu_body(mn):
    """The options menu in one line: shares to get back, the puts and calls that pass your rules, what to wait out."""
    puts = [f"{r['symbol']} {r['strike']:g}P {r['return_pct'] * 100:.1f}%" for r in mn['puts'] if r.get('meets_target')][:3]
    calls = [f"{r['symbol']} {r['strike']:g}C {r['return_pct'] * 100:.1f}%" for r in mn['calls'] if r.get('pick') == 'target'][:3]
    waits = sorted({x['symbol'] for x in mn['skips'] if 'wait' in x['reason'].lower()})
    back = [f"{s} {v['rows'][0]['strike']:g}P" for s, v in (mn.get('buyback') or {}).items() if v['rows']]
    return '; '.join(filter(None, [('To get back: ' + ', '.join(back)) if back else '', ('Puts: ' + ', '.join(puts)) if puts else '', ('Calls: ' + ', '.join(calls)) if calls else '',
                                   ('Wait: ' + ', '.join(waits[:5])) if waits else '', ' '.join(mn['notes'][:1]) if mn['macro'] else '',
                                   f"Goal: ${(mn.get('plan') or {})['goal']:,.0f} of premium this week" + (', what your margin loan costs' if mn['plan'].get('source') != 'set' else '') if (mn.get('plan') or {}).get('goal') else '']))


def alerts(m, session, et):
    """Phone notifications. Each one is sent at most once per key (day or week), and only to devices that turned
    them on in Settings."""
    cfg = {**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})}
    today = et.date().isoformat()
    q = quotes_now()
    regular = session == 'regular' and (q.get('VOO') or {}).get('marketState') == 'REGULAR'
    # daily record after the close
    if et.weekday() < 5 and et.hour * 60 + et.minute >= 16 * 60 + 10 and not db.one('SELECT d FROM daily WHERE d=?', (today,)):
        last_bar = db.one("SELECT MAX(d) AS d FROM prices WHERE symbol='VOO'")['d']
        if last_bar == today:
            db.x('INSERT OR REPLACE INTO daily(d, net_worth, accounts_total, invested, day_change, data) VALUES(?,?,?,?,?,?)',
                 (today, m['net_worth'], m['accounts_total'], m['invested'], m['day_change'],
                  json.dumps({a['name']: round(a['equity'], 2) for a in m['accounts']})))
    def sent(k):
        return db.one('SELECT key FROM push_sent WHERE key=?', (k,))
    # limit orders to leave overnight for the next open (fin/goal.py), at the hour picked in Settings
    if cfg.get('open_orders', True) and m.get('sells_options') and not regular:
        day, at = goal.night_due(et.replace(tzinfo=None), float(cfg.get('open_orders_hour', 22)))
        key = 'openorders:' + day.isoformat()
        if at <= et.replace(tzinfo=None) and not sent(key):
            try:
                pl = menu(force=True).get('plan') or {'due': [], 'live': True}
                note = goal.night_alert(pl)
                if note:
                    push.once(db, key, note, log=log)
                    goal.remember(db, pl, alerted=True)
                else:
                    db.x('INSERT OR IGNORE INTO push_sent(key) VALUES(?)', (key,))
            except Exception as e:
                log('open orders:', e)
    if not regular:
        return
    minutes = et.hour * 60 + et.minute
    # a few minutes after the open: how last night's orders did against the real opening prices
    night = (db.setting('open_orders', {}) or {}).get(today)
    if minutes >= 9 * 60 + 35 and night and not night.get('checked'):
        try:
            goal.check(db, sync.YH, today, final=minutes >= 10 * 60 + 30)
        except Exception as e:
            log('open orders check:', e)
    # Monday (or the first trading day of the week) after 9:45: the options menu
    week = '%d-W%02d' % et.isocalendar()[:2]
    if et.weekday() <= 1 and minutes >= 9 * 60 + 45:
        want_menu = cfg['monday_menu'] and m.get('sells_options') and not sent('menu:' + week)
        want_week = cfg.get('weekly', True) and not sent('week:' + week)
        mn = menu(force=True) if want_menu else None
        body = menu_body(mn) if mn else ''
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
                    text += f" Options for Friday {mn['expiry'][5:].replace('-', '/')}: {body or 'nothing passes your rules this week.'}"
                    db.x('INSERT OR IGNORE INTO push_sent(key) VALUES(?)', ('menu:' + week,))
                push.once(db, 'week:' + week, {'title': f"Last week: {last['ret'] * 100:+.1f}%", 'body': text, 'url': '/week', 'tag': 'week'}, log=log)
                want_menu = False
        if want_menu and mn:
            push.once(db, 'menu:' + week, {'title': f"Options for Friday {mn['expiry'][5:].replace('-', '/')}",
                                            'body': body or 'Nothing passes your rules this week.', 'url': '/options', 'tag': 'menu'}, log=log)
    # covered calls on a bitcoin fund with calls expiring every weekday (IBIT): each trading morning from 9:45, the
    # ladder for the day (fin/bitcoin.py calls_alert)
    if cfg.get('btc_calls', True) and m.get('sells_options') and m.get('bitcoin_on') and minutes >= 9 * 60 + 45 and not sent('btccalls:' + today):
        try:
            daily = [c for c in bitcoin_state().get('calls') or () if c.get('daily') and (c.get('expiries') or [''])[0] == today]
            g = m.get('premium_goal') or {}
            for c in daily:
                if c.get('picks'):
                    note = bitcoin.calls_alert(c)
                    if night:
                        note['body'] = 'If last night\u2019s orders filled, those are done. ' + note['body']
                    if g.get('goal'):
                        note['body'] += f" This week ${g['so_far']:,.0f} of your ${g['goal']:,.0f} premium goal."
                    push.once(db, f"btccalls:{today}:{c['symbol']}", note, log=log)
            if daily or minutes >= 11 * 60:
                db.x('INSERT OR IGNORE INTO push_sent(key) VALUES(?)', ('btccalls:' + today,))
        except Exception as e:
            log('bitcoin call alerts:', e)
    # covered calls due today on each holding's rhythm (fin/goal.py): each trading morning from 9:45, with the week
    # against the premium goal
    if cfg.get('calls_today', True) and m.get('sells_options') and minutes >= 9 * 60 + 45 and not sent('calls:' + today):
        try:
            pl = menu(force=True).get('plan')
            skip = set()
            if cfg['monday_menu']:
                skip |= {x['symbol'] for x in pl['due'] if x.get('from_menu')}       # already on the Monday menu's alert
            if cfg.get('btc_calls', True) and m.get('bitcoin_on'):
                skip |= {c['symbol'] for c in bitcoin_state().get('calls') or () if c.get('daily')}   # their own ladder alert
            note = goal.alert(pl, skip, night=bool(night))
            if note:
                push.once(db, 'calls:' + today, note, log=log)
            else:
                db.x('INSERT OR IGNORE INTO push_sent(key) VALUES(?)', ('calls:' + today,))
        except Exception as e:
            log('call alerts:', e)
            if minutes >= 11 * 60:
                db.x('INSERT OR IGNORE INTO push_sent(key) VALUES(?)', ('calls:' + today,))
    # shares called away: ask whether to get them back (the Options page and a pop-up in the app ask too)
    if cfg.get('called_away', True) and m.get('sells_options'):
        for c in buyback.itm_calls(db, m, today):
            n = int(round(c['qty']))
            push.once(db, 'itm:' + c['key'], {
                'title': f"{c['symbol']} {c['strike']:g} call is in the money",
                'body': f"It expires {c['expiry'][5:].replace('-', '/')}. If {c['symbol']} closes over ${c['strike']:g}, your {n * 100} shares go. Want to keep them? Basis has rolls ready.",
                'url': '/options', 'tag': 'itm'}, log=log)
        # the roll window: a covered call in the money has most of its time value paid out, and rolling it now pays
        # about what waiting would (fin/theta.py)
        itm = [o for a in m['accounts'] for o in a.get('options') or () if o['qty'] < 0 and o['right'] == 'C' and o.get('status') == 'open'
               and (o.get('underlying_price') or 0) > o['strike']]
        if cfg.get('roll', True) and itm:
            try:
                keep = buyback.state(db)['keep']
                for r in roll_state(m):
                    tm, k = r.get('timing'), f"{r['account_id']}:{r['key']}"
                    if not tm or tm.get('open') != 0 or not r.get('pick') or keep.get(k) == 'let':
                        continue
                    push.once(db, 'roll:' + k, roll_alert(r), log=log)
            except Exception as e:
                log('roll alerts:', e)
        for e in buyback.pending(db, m, today):
            n = int(round(e['contracts']))
            push.once(db, 'called:' + e['key'], {
                'title': f"{e['symbol']} shares {'probably ' if e['probable'] else ''}called away at ${e['strike']:g}",
                'body': f"{n * 100} shares {'probably ' if e['probable'] else ''}went for ${e['strike']:g} on {e['date'][5:].replace('-', '/')}. Want them back? Basis can pitch puts until they are.",
                'url': '/options', 'tag': 'called'}, log=log)
    for mg in m['margin']:
        if cfg['margin'] and mg['debt'] > 0 and mg['excess'] < cfg['margin_threshold']:
            level = 'below' if mg['excess'] < 0 else 'thin'
            push.once(db, f'margin:{today}:{level}', {
                'title': 'Margin: below maintenance (estimate)' if level == 'below' else 'Margin cushion is thin',
                'body': f"{mg['account']}: cushion about ${mg['excess']:,.0f}. Check your broker's margin screen.",
                'url': '/risk', 'tag': 'margin'}, log=log)
    # doom cycles: when one starts (the Doom dashboard turns on) and when one ends
    cyc = ((STATE.get('doom') or {}).get('cycle') or {})
    if cfg.get('doom', True):
        cur = cyc.get('current')
        if cur:
            push.once(db, f"doom-start:{cur['start']}", {'title': f"Doom cycle started: score {cur['now']:.0f}",
                      'body': 'The Doom dashboard is analyzing your stocks for dip buys.', 'url': '/doom', 'tag': 'doom'}, log=log)
        done = (cyc.get('eras') or []) + (cyc.get('scares') or [])
        last = max(done, key=lambda x: x['end']) if done else None
        if last and last['end'] >= (et.date() - timedelta(days=4)).isoformat():
            push.once(db, f"doom-end:{last['start']}", {'title': f"Doom cycle ended (peak {last.get('high') or last['peak']:.0f} on {(last.get('high_date') or last['peak_date'])[5:].replace('-', '/')})",
                      'body': 'Ten trading days in a row under 45. It is now in the list of past cycles.', 'url': '/doom', 'tag': 'doom'}, log=log)
    # Bollinger band setups that tested well, from 3:30 (Eastern): the close decides a setup, so near it
    if cfg.get('bands', True) and m.get('trades_options') and minutes >= 15 * 60 + 30:
        try:
            ts = trade_state()
        except Exception as e:
            log('band alerts:', e)
            ts = {}
        n = sum(1 for _ in db.q("SELECT key FROM push_sent WHERE key LIKE ?", (f'band:{today}:%',)))
        for x in ts.get('setups') or ():
            if n >= 3:
                break
            if not x['good'] or sent(f"band:{today}:{x['symbol']}:{x['side']}"):
                continue
            st = x['tested']
            what = 'calls' if x['right'] == 'C' else 'puts'
            push.once(db, f"band:{today}:{x['symbol']}:{x['side']}", {
                'title': f"{x['symbol']} is {x['side']} its {'upper' if x['side'] == 'above' else 'lower'} band",
                'body': f"Bought {what} on setups like this made {st['avg'] * 100:+.0f}% a trade on average in testing, and {st['won'] * 100:.0f}% made money. "
                        f"Basis has a contract to look at.", 'url': '/trade', 'tag': 'band'}, log=log)
            n += 1
    base = m['net_worth'] - m['day_change']
    if base > 0 and abs(m['day_change']) / base * 100 >= cfg['big_move_pct']:
        push.once(db, f'move:{today}', {'title': f"Portfolio {'down' if m['day_change'] < 0 else 'up'} {abs(m['day_change']) / base * 100:.1f}% today",
                                         'body': f"${m['day_change']:+,.0f}. Net worth ${m['net_worth']:,.0f}.", 'url': '/', 'tag': 'move'}, log=log)


def dip_state():
    """The Doom dashboard: the cycle, the activation state and every stock's dip analysis (cached 5 minutes)."""
    m = model()
    key = (STATE['data_v'], STATE['quote_v'])
    cached = STATE.get('dip')
    if cached and cached['key'] == key and time.time() - cached['at'] < 300:
        return cached['d']
    if not STATE.get('doom'):
        try:
            build_doom()
        except Exception as e:
            log('doom summary:', e)
    d = STATE.get('doom') or {}
    cyc = (d.get('cycle') or {})
    cur = cyc.get('current')
    _, watch = dip_symbols(m)
    spx = [(r['d'], r['value']) for r in db.q("SELECT d, value FROM macro_daily WHERE series='spx' AND d>=? ORDER BY d",
                                               ((date.today() - timedelta(days=400)).isoformat(),))]
    rows = dip.analyze(db, m, quotes_now(), watch, spx)
    try:
        ctx = stock_ctx(m)
        for r in rows:
            if stock.fetched(db, r['symbol']):
                buy, sell = stock.smart_note(stock.smart(db, r['symbol'], stock._cached(db, r['symbol'], 'stock')[0] or {},
                                                         ctx['today'], ctx['follow'], with_congress=ctx['congress']))
                if buy:
                    r['reasons'].insert(0, buy)
                if sell:
                    r['flags'].append(sell)
    except Exception as e:
        log('dip smart money:', e)
    try:
        chest = warchest.summary(db, m, doom.compute(db), personal_series(m))
    except Exception as e:
        log('war chest:', e)
        traceback.print_exc()
        chest = None
    mg = (m.get('margin') or [None])[0] or {}
    fresh = db.one("SELECT MAX(at) AS at FROM fundamentals WHERE kind='summary'") if rows else None
    out = {'active': bool(cur), 'score': (d.get('now') or {}).get('score'), 'label': (d.get('now') or {}).get('label'),
           'cycle': cyc, 'rows': rows, 'watch': watch, 'doom_watch': doom_watch(),
           'margin': {'buffer': mg.get('excess'), 'debt': mg.get('debt'), 'crypto': mg.get('crypto')} if mg else None,
           'updated': (fresh or {}).get('at'), 'weights': dip.WEIGHTS, 'warchest': chest}
    STATE['dip'] = {'key': key, 'at': time.time(), 'd': out}
    return out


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
    STATE['doom'] = doom.summary(db, personal)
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
        ser = intraday.series(m, bars, rng)
        if ser:
            STATE.setdefault('intra', {})[rng] = ser
    except Exception as e:
        log('intraday', rng, e)


def record_live(session):
    """One point per quote refresh for the Live chart (net worth is already at the newest price)."""
    try:
        m = model()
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
    if not os.path.exists(dst):
        with db.lock:
            db.c.execute(f"VACUUM INTO '{dst}'")
        os.chmod(dst, 0o600)
    for f in sorted(x for x in os.listdir(d) if x.startswith('finance-'))[:-14]:
        os.remove(os.path.join(d, f))


# ---- first run, updates, restart -----------------------------------------------------------------------------------
def _mdy(d):
    return f'{d.month}/{d.day}/{d.year}'


def setup_done():
    """A desktop copy is ready once a brokerage is linked and its first sync has run. A server copy always is."""
    return not DESKTOP or bool((db.setting('first_run', {}) or {}).get('done'))


def reconcile_new():
    """Line up share counts with the broker for accounts linked since the last time (fin/reconcile.py setup). Each
    account goes through this once: after that, a difference is a trade still on its way and shows in Settings."""
    done = db.setting('snap_reconciled', None)
    rows = db.q('SELECT snap_id, account_id FROM snap_accounts WHERE account_id IS NOT NULL')
    if done is None and not DESKTOP:
        done = [r['snap_id'] for r in rows]             # a copy set up before this existed: all were done by hand
        db.set_setting('snap_reconciled', done)
    new = [r for r in rows if r['snap_id'] not in set(done or []) and not snaptrade.still_loading(db, r['account_id'])]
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
    if res.get('rechecked') and DESKTOP:
        rematch([r['account_id'] for r in db.q('SELECT DISTINCT account_id FROM snap_accounts WHERE account_id IS NOT NULL')])
    else:
        rematch(res.get('refilled'))
    reconcile_new()
    try:
        if reconcile.heal(db, build_unmatched, lambda aid: snaptrade.broker_positions(db, aid), log=log):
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
        db.x("DELETE FROM opening WHERE account_id=? AND (note LIKE '%to match the broker (SnapTrade)%' OR note LIKE 'inferred: sold before any buy%')", (aid,))
        db.x("DELETE FROM adjustments WHERE account_id=? AND note LIKE '%to match the broker (SnapTrade)%'", (aid,))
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
    JOB.update(running=True, error=None, done=False, step='Reading your accounts from SnapTrade')

    def work():
        try:
            res = snaptrade.sync(db, log=log)
            if not res['accounts']:
                raise ValueError('SnapTrade has no accounts to show yet. A broker can take a few minutes after it is linked. Try again shortly.')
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
                res = snaptrade.sync(db, log=log)
            JOB['waiting'] = False
            STATE['snap_at'] = time.time()
            bump()
            JOB['step'] = 'Downloading price history for your holdings'
            m, all_syms, live = needed_symbols()
            first = min((a['first_date'] for a in m['accounts'] if a.get('first_date')), default=date.today().isoformat())
            sync.history(db, all_syms, (date.fromisoformat(first) - timedelta(days=45)).isoformat(), log=log,
                         progress=lambda i, n: JOB.update(step=f'Downloading price history for your holdings ({i} of {n})'))
            bump()
            JOB['step'] = 'Matching share counts with your broker'
            after_sync(res)
            JOB['step'] = 'Reading sectors, dividends and highs for your holdings'
            m, all_syms, live = needed_symbols()
            first = min((a['first_date'] for a in m['accounts'] if a.get('first_date')), default=first)
            sync.history(db, all_syms, (date.fromisoformat(first) - timedelta(days=45)).isoformat(), log=log)
            held = [p['symbol'] for p in m['positions']]
            sync.profiles(db, [x for x in all_syms if x in set(live)], log=log)
            sync.dividends(db, held, log=log)
            sync.ath(db, held, log=log)
            STATE['held_seen'] = set(held)
            JOB['step'] = 'Getting live prices'
            sync.quotes(db, live)
            STATE['quote_v'] += 1
            STATE['sync']['quotes'] = datetime.now().isoformat(timespec='seconds')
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


def first_run_state():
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
            'connections': conns, 'error': err, 'job': dict(JOB), 'agent': agent.info(), 'agent_step': cur.get('agent_step', ''),
            'accounts': db.one('SELECT COUNT(*) AS n FROM snap_accounts')['n'],
            'folder': paths.APP, 'data_folder': os.path.dirname(paths.DATA) if DESKTOP else ''}


OPEN_HOSTS = ('snaptrade.com', 'github.com', 'claude.ai', 'claude.com', 'anthropic.com', 'connoraherne.com', 'tailscale.com')


def open_link(url):
    """Open a web address in the computer's own browser (the app's window is not where you sign in to a broker).
    Only https addresses of the few sites this program sends people to."""
    u = urllib.parse.urlparse(str(url or ''))
    host = (u.hostname or '').lower()
    testing = bool(os.environ.get('BASIS_TEST')) and host == '127.0.0.1'      # the stand-in SnapTrade used by tests
    if not testing and (u.scheme != 'https' or not any(host == h or host.endswith('.' + h) for h in OPEN_HOSTS)):
        raise ValueError('That address is not one this program opens.')
    if DESKTOP and not os.environ.get('BASIS_TEST'):
        threading.Thread(target=webbrowser.open, args=(u.geturl(),), daemon=True).start()
        return {'opened': True}
    return {'opened': False, 'url': u.geturl()}


def restart(snap=''):
    """Desktop: ask the launcher (basis.pyw) for a restart by leaving a note and exiting with code 75. If the program
    does not come back, the launcher restores snapshot `snap`."""
    STATE['restarting'] = True                           # nothing else may start in the moment before the exit
    with open(os.path.join(DATA, 'restart.json'), 'w', encoding='utf-8') as f:
        json.dump({'snap': snap or '', 'at': time.time()}, f)
    threading.Timer(0.6, lambda: os._exit(75)).start()


if DESKTOP:
    agent.RESTART[0] = restart


# ---- HTTP ----------------------------------------------------------------------------------------------------------
TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
         '.svg': 'image/svg+xml', '.png': 'image/png', '.webmanifest': 'application/manifest+json',
         '.woff2': 'font/woff2', '.json': 'application/json'}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self' wss://ws-feed.exchange.coinbase.com; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")   # the Crystal Ball's live price


class H(BaseHTTPRequestHandler):
    server_version = 'finance'
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _host_ok(self):
        host = (self.headers.get('Host') or '').lower()
        return host in CONFIG['hosts'] or host in PHONE_HOSTS

    def _local(self):
        """Asked on the computer Basis runs on, not from a phone through Tailscale (which also arrives from 127.0.0.1)."""
        return (self.headers.get('Host') or '').lower() in CONFIG['hosts']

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
        if n > limit:
            raise ValueError('too large')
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
        if p != '/api/status':
            STATE['seen'] = time.time()                 # the launcher reads this to tell an open window from a closed one
        try:
            if p == '/' or p in ('/positions', '/income', '/analysis', '/risk', '/options', '/activity', '/settings', '/market', '/doom', '/euphoria', '/assets', '/customize', '/stock', '/crystal', '/tax', '/briefing', '/week', '/trade', '/advice', '/bitcoin'):
                return self._file('index.html')
            if p == '/recover':
                return self._file('recover.html')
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
                return self._send(200, slim(m))
            if p == '/api/options':
                return self._send(200, menu(force=qs.get('refresh') == '1'))
            if p == '/api/wheel':
                return self._send(200, wheel_trades())
            if p == '/api/theta':
                return self._send(200, theta_state())
            if p == '/api/phone':
                return self._send(200, phone_state(self._local()))
            if p == '/api/servermode':
                return self._send(200, servermode.status(db))
            if p == '/api/qr':
                text = (qs.get('d') or '')[:400]
                if not text:
                    return self._err(400, 'nothing to draw')
                return self._send(200, qr.svg(text), 'image/svg+xml', {'Cache-Control': 'private, max-age=3600'})
            if p == '/api/buyback':
                return self._send(200, buyback_state(model(stale_ok=True)))
            if p == '/api/btc-stack':
                return self._send(200, {'points': bitcoin.stack_points(db, float(qs.get('since') or 0))})
            if p == '/api/briefing':
                return self._send(200, briefing_state((qs.get('s') or '').upper()[:20] or None))
            if p == '/api/week-peek':
                return self._send(200, week_peek())
            if p == '/api/week':
                return self._send(200, week_state(qs.get('week')))
            if p == '/api/sellfirst':
                return self._send(200, sell_first(qs))
            if p == '/api/advice':
                return self._send(200, advice_state(force=qs.get('refresh') == '1'))
            if p == '/api/trades':
                return self._send(200, trade_state(force=qs.get('refresh') == '1'))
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
                return self._send(200, first_run_state())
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
                                        'alerts': {**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})}})
            if p == '/api/push':
                if not push.AVAILABLE:
                    return self._send(200, {'available': False})
                return self._send(200, {'available': True, 'public_key': push.public_key(), 'devices': push.public_subs(db),
                                        'alerts': {**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})},
                                        'macro': [x for x in (db.setting('macro_auto', []) or []) if x['d'] >= date.today().isoformat()][:8]})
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
            if p == '/api/dip':
                return self._send(200, dip_state())
            if p == '/api/stock':
                return self._send(200, stock_state(qs.get('s')))
            if p == '/api/crystal':
                return self._send(200, crystal_state())
            if p == '/api/bitcoin':
                qs = (self.path.split('?', 1) + [''])[1]
                return self._send(200, bitcoin_state(force='refresh=1' in qs, lite='lite=1' in qs))
            if p == '/api/stocks':
                return self._send(200, stocks_state())
            if p == '/api/congress':
                return self._send(200, congress_lately())
            if p == '/api/congress/member':
                return self._send(200, congress_member(qs.get('id', '')))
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
            return self._err(404, 'not found')
        except ValueError as e:
            return self._err(400, str(e))
        except Exception as e:
            traceback.print_exc()
            return self._err(500, str(e)[:300])

    def do_POST(self):
        if not self._host_ok():
            return self._err(421, 'unknown host')
        if not self._write_ok():
            return self._err(403, 'forbidden')
        u = urllib.parse.urlparse(self.path)
        qs = dict(urllib.parse.parse_qsl(u.query))
        p = u.path
        STATE['seen'] = time.time()
        try:
            if p == '/api/import':
                data = self._body(MAX_UPLOAD)
                acct = int(qs.get('account') or 0)
                if not db.one('SELECT id FROM accounts WHERE id=?', (acct,)):
                    return self._err(400, 'pick an account')
                name = urllib.parse.unquote(self.headers.get('X-Filename') or 'upload.csv')[:200]
                res = imports.import_file(db, acct, name, data)
                bump()
                return self._send(200, res)
            body = self._json(48_000_000 if p == '/api/agent' else 1_000_000)      # a chat message can carry images
            if p in ('/api/servermode', '/api/computer', '/api/quit') and not self._local():
                return self._err(403, 'That only works on the computer Basis runs on.')
            if p == '/api/phone':
                return self._send(200, phone_action(body, self.headers.get('User-Agent') or '', self._local()))
            res = post_action(p, body)
            if p != '/api/agent':
                bump()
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
    today = date.today().isoformat()
    out['macro'] = [x for x in (db.setting('macro_auto', []) or []) if x['d'] >= today and x['label'] == 'FOMC decision'][:3]
    ph = phone.saved(db)
    out['app'] = {'mode': paths.MODE, 'version': paths.version(), 'ready': setup_done(),
                  'alerts': push.AVAILABLE and (not DESKTOP or bool(ph.get('host'))), 'phone_url': CONFIG.get('phone_url'),
                  'estimates': estimate.enabled(db), 'platform': phone.platform(), 'service': SERVICE,
                  'servermode': servermode.supported(), 'phone': ph.get('url')}
    # accounts SnapTrade is still gathering history for: their holdings show from today until it is done
    out['snap_loading'] = [r['name'] for r in db.q('SELECT name, id FROM accounts WHERE NOT hidden AND id IN (SELECT account_id FROM snap_accounts)')
                           if snaptrade.still_loading(db, r['id'])]
    out['called_away'] = buyback.pending(db, m, m['today'], price_now) if m.get('sells_options') else []
    out['calls_itm'] = buyback.itm_calls(db, m, m['today']) if m.get('sells_options') else []
    wr = db.setting('wealth_rank', {}) or {}
    if wr.get('readings'):
        out['wealth_rank'] = {'readings': [{'as_of': d, **v} for d, v in sorted(wr['readings'].items())], 'checked': wr.get('checked')}

    return out


def activity(qs):
    acct = qs.get('account')
    sym = (qs.get('symbol') or '').upper()
    kind = qs.get('kind') or ''
    limit = min(int(qs.get('limit') or 400), 3000)
    sql = ('SELECT r.id, r.account_id, r.import_id, r.fp, r.data, r.activity_date, a.name AS account '
           'FROM raw_rows r JOIN accounts a ON a.id=r.account_id')
    where, args = ['NOT a.hidden'], []
    if acct:
        where.append('r.account_id=?')
        args.append(int(acct))
    rows = db.q(sql + (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY r.activity_date DESC, r.import_id, r.pos', args)
    # inside the dates an uploaded file covers, the file's rows are the record and SnapTrade's copies of the same
    # trades are left out, exactly as the numbers are worked out (fin/imports.py account_events)
    windows = {w['account_id']: (w['a'], w['b']) for w in db.q(
        "SELECT account_id, MIN(activity_date) AS a, MAX(activity_date) AS b FROM raw_rows WHERE fp NOT LIKE 'snap:%' "
        "AND fp NOT LIKE 'snapshot:%' GROUP BY account_id")}
    out = []
    for r in rows:
        win = windows.get(r['account_id'])
        if win and r['fp'].startswith('snap:') and win[0] < (r['activity_date'] or '') < win[1]:
            continue
        data = json.loads(r['data'])
        if 'positions' in data:
            e = {'date': r.get('activity_date') or '', 'kind': 'snapshot', 'sub': 'positions', 'symbol': '',
                 'desc': f"Positions snapshot ({len(data['positions'])} holdings)", 'amount': 0, 'code': 'SNAP'}
        else:
            e = imports.normalize_row(r['fp'], data)
            if not e:
                continue
        if sym and e.get('symbol') != sym and not (e.get('option') and e['option']['underlying'].rstrip('0123456789') == sym):
            continue
        if kind and e['kind'] != kind and not (kind == 'option' and e['kind'].startswith('option')):
            continue
        out.append({'id': r['id'], 'account': r['account'], 'import_id': r['import_id'], 'date': e['date'],
                    'kind': e['kind'], 'sub': e.get('sub'), 'code': e.get('code'), 'symbol': e.get('symbol'),
                    'qty': e.get('qty'), 'price': e.get('price'), 'amount': e.get('amount'), 'desc': e.get('desc'),
                    'option': e.get('option')})
        if len(out) >= limit:
            break
    return {'rows': out, 'total': len(out)}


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
    return {'accounts': db.q('SELECT * FROM accounts ORDER BY sort, id'),
            'imports': db.q('SELECT * FROM imports ORDER BY id DESC'),
            'opening': db.q('SELECT * FROM opening ORDER BY account_id, symbol'),
            'balances': db.q('SELECT * FROM balances ORDER BY account_id, d'),
            'manual': db.q('SELECT * FROM manual ORDER BY id'),
            'basis': db.q('SELECT * FROM basis ORDER BY account_id, symbol, d'),
            'maintenance': db.setting('maintenance', {}) or {},
            'type_groups': analytics.type_groups(db),
            'option_rules': {**options.DEFAULT_RULES, **(db.setting('option_rules', {}) or {})},
            'log': db.q('SELECT * FROM log ORDER BY id DESC LIMIT 50')}


def _num(v, allow_none=True):
    if v in (None, ''):
        if allow_none:
            return None
        raise ValueError('number required')
    return float(str(v).replace('$', '').replace(',', ''))


def _d(v):
    return date.fromisoformat(str(v)).isoformat()


def post_action(p, b):
    if p == '/api/import/undo':
        n = imports.undo_import(db, int(b['id']))
        return {'removed': n}
    if p == '/api/account':
        name = (b.get('name') or '').strip()[:60]
        if not name:
            raise ValueError('name required')
        kind = b.get('kind') if b.get('kind') in ('taxable', 'roth', 'traditional', 'hsa', 'crypto', 'other') else 'taxable'
        broker = (b.get('broker') or 'other').strip()[:30].lower()
        if b.get('id'):
            db.x('UPDATE accounts SET name=?, broker=?, kind=?, margin=? WHERE id=?',
                 (name, broker, kind, 1 if b.get('margin') else 0, int(b['id'])))
            return {'id': int(b['id'])}
        i = db.x('INSERT INTO accounts(name, broker, kind, margin, sort) VALUES(?,?,?,?,?)',
                 (name, broker, kind, 1 if b.get('margin') else 0, 10))
        db.log('account added', name)
        return {'id': i}
    if p == '/api/account/hide':
        aid = int(b['id'])
        acct = db.one('SELECT name FROM accounts WHERE id=?', (aid,))
        if not acct:
            raise ValueError('no such account')
        hide = bool(b.get('hidden'))
        db.x('UPDATE accounts SET hidden=? WHERE id=?', (1 if hide else 0, aid))
        db.log('account turned off' if hide else 'account turned on', acct['name'])
        if not hide:
            STATE['held_seen'] = set()          # its holdings may have gone without new prices: read them all again
        # the 1D and 1W charts are built from the holdings: build them again. The Live chart's points held the old
        # total, so it starts over rather than show a step that never happened
        STATE.pop('intra', None)
        STATE['intra_at_1d'] = STATE['intra_at_5d'] = 0
        db.x('DELETE FROM live_points')
        STATE['doom'] = STATE['euphoria'] = None    # their "your portfolio" rows come from the model: built again on the next visit
        return {'id': aid, 'hidden': hide}
    if p == '/api/account/delete':
        aid = int(b['id'])
        if db.one('SELECT id FROM raw_rows WHERE account_id=? LIMIT 1', (aid,)):
            raise ValueError('This account has imported rows. Undo its imports first.')
        db.x('DELETE FROM accounts WHERE id=?', (aid,))
        return {'ok': True}
    if p == '/api/balance':
        aid = int(b['account_id'])
        kind = 'equity' if b.get('kind') == 'equity' else 'cash'
        v = _num(b.get('value'), False)
        if b.get('margin_balance'):
            v = -abs(v)
            kind = 'cash'
        i = db.x('INSERT INTO balances(account_id, d, kind, value, note) VALUES(?,?,?,?,?)',
                 (aid, _d(b.get('d') or date.today().isoformat()), kind, v, (b.get('note') or '')[:200]))
        db.log('balance confirmed', {'account': aid, 'kind': kind, 'value': v})
        return {'id': i}
    if p == '/api/balance/delete':
        db.x('DELETE FROM balances WHERE id=?', (int(b['id']),))
        return {'ok': True}
    if p == '/api/maintenance':
        aid = int(b['account_id'])
        # the rates first, so a total entered with them calibrates only what is still without a rate
        overrides = db.setting('maintenance', {}) or {}
        for sym, pct in (b.get('overrides') or {}).items():
            sym = sym.strip().upper()
            if pct in (None, ''):
                overrides.pop(sym, None)
            else:
                overrides[sym] = max(0.0, min(100.0, float(pct)))
        db.set_setting('maintenance', overrides)
        bump()
        known = _num(b.get('requirement'))
        if known:
            m = model(force=True)
            mg = next((x for x in m['margin'] if x['account'] == db.one('SELECT name FROM accounts WHERE id=?', (aid,))['name']), None)
            acct = db.one('SELECT maint_scale FROM accounts WHERE id=?', (aid,))
            cur = acct['maint_scale'] or 1.0
            if mg and mg['requirement'] > 0:
                # only holdings without a rate of their own move with the scale
                fixed = sum(r['req'] for r in mg['rows'] if r['why'] in ('short put held as cash', 'your rate', 'long option'))
                free = mg['requirement'] - fixed
                scale = max(0.2, min(4.0, cur * (known - fixed) / free)) if free > 0 and known > fixed else cur
                db.x('UPDATE accounts SET maint_scale=?, maint_note=? WHERE id=?',
                     (round(scale, 4), f"Holdings with the broker's own rate use it; the rest are scaled so {_mdy(date.today())} matches the ${known:,.0f} maintenance you entered.", aid))
                bump()
        elif b.get('overrides'):
            # every holding has the broker's own rate now: nothing is left for an old calibration to stretch
            m = model(force=True)
            name = db.one('SELECT name FROM accounts WHERE id=?', (aid,))['name']
            mg = next((x for x in m['margin'] if x['account'] == name), None)
            if mg and not any(r['why'] not in ('short put held as cash', 'your rate', 'long option') for r in mg['rows']):
                db.x("UPDATE accounts SET maint_scale=NULL, maint_note='' WHERE id=?", (aid,))
                bump()
        return {'ok': True, 'rates': len(overrides)}
    if p == '/api/agent':
        cfg = db.setting('agent', {}) or {}
        new = dict(cfg)
        if b.get('model') in agent.MODELS:
            new['model'] = b['model']
        if b.get('effort') in agent.EFFORTS:
            new['effort'] = b['effort']
        for k in ('enabled', 'web', 'shell'):
            if k in b:
                new[k] = bool(b[k])
        if new != cfg:
            cfg = new
            db.set_setting('agent', cfg)
        act, chat = b.get('action'), b.get('chat') or None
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
    if p == '/api/dip/watch':
        sym = (b.get('symbol') or '').strip().upper()
        if not sym or len(sym) > 12 or not all(ch.isalnum() or ch in '.-' for ch in sym):
            raise ValueError('symbol')
        w = doom_watch()
        if b.get('remove'):
            w = [x for x in w if x != sym]
        elif sym not in w:
            w.append(sym)
        db.set_setting('doom_watch', w)
        STATE['dip'] = None
        if not b.get('remove'):
            def fetch():
                try:
                    first = (date.today() - timedelta(days=4 * 366)).isoformat()
                    sync.history(db, [sym], first, log=log)
                    sync.quotes(db, [sym])
                    STATE['quote_v'] += 1
                    dip.refresh(db, sync.YH, [(sym, 'stock')], log=log)
                except Exception as e:
                    log('dip watch', sym, e)
                STATE['dip'] = None
            threading.Thread(target=fetch, daemon=True).start()
        return {'watch': w}
    if p == '/api/congress/follow':
        pid = str(b.get('id') or '')
        if not pid or len(pid) > 12 or not pid.isalnum():
            raise ValueError('member')
        f = [x for x in congress.followed(db) if x != pid] + ([pid] if b.get('follow') else [])
        db.set_setting('congress_follow', f)
        STATE['stocks'] = STATE['dip'] = None
        return {'follow': f}
    if p == '/api/margin-rate':
        acct = db.one('SELECT broker FROM accounts WHERE id=?', (int(b['account_id']),))
        if not acct:
            raise ValueError('pick an account')
        rates = db.setting('margin_rates', {}) or {}
        if b.get('rate') in (None, ''):
            rates.pop(acct['broker'], None)               # back to the rate the interest charges imply
        else:
            rate = float(b['rate']) / 100
            if not 0 < rate < 0.3:
                raise ValueError('Enter the rate as a percent a year, for example 6.25.')
            rates[acct['broker']] = {'tiers': [[0, rate]], 'free': max(float(b.get('free') or 0), 0), 'note': 'the rate you entered'}
        db.set_setting('margin_rates', rates)
        return {'ok': True}
    if p == '/api/margin-nudge':
        # the broker shows a different buffer: move the rate of holdings without a rate of their own until the estimate matches
        aid = int(b['account_id'])
        target = _num(b.get('buffer'))
        if target is None:
            raise ValueError('buffer')
        m = model(force=True)
        name = db.one('SELECT name FROM accounts WHERE id=?', (aid,))['name']
        mg = next((x for x in m['margin'] if x['account'] == name), None)
        if not mg:
            raise ValueError('not a margin account')
        cur = db.one('SELECT maint_scale FROM accounts WHERE id=?', (aid,))['maint_scale'] or 1.0
        free = sum(r['req'] for r in mg['rows'] if r['why'] not in ('short put held as cash', 'your rate', 'long option'))
        want = free + (mg['excess'] - target)
        if free <= 0 or want <= 0:
            raise ValueError('That buffer cannot be reached by changing the estimated rates; check the loan first.')
        scale = max(0.2, min(4.0, cur * want / free))
        db.x('UPDATE accounts SET maint_scale=?, maint_note=? WHERE id=?',
             (round(scale, 4), f"Holdings with the broker's own rate use it; the rest are calibrated so the estimate matched the ${target:,.0f} buffer the broker showed on {_mdy(date.today())}.", aid))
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
        as_of = (date.fromisoformat(first) - timedelta(days=1)).isoformat() if first else date.today().isoformat()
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
        cur = {**ALERT_DEFAULTS, **(db.setting('alerts', {}) or {})}
        for k in ('monday_menu', 'margin', 'called_away', 'weekly', 'news', 'bands', 'roll', 'computer', 'btc_calls', 'calls_today', 'open_orders'):
            if k in b:
                cur[k] = bool(b[k])
        for k in ('margin_threshold', 'big_move_pct'):
            if k in b and b[k] not in (None, ''):
                cur[k] = float(b[k])
        if b.get('open_orders_hour') not in (None, ''):
            h = float(b['open_orders_hour'])
            if not (18 <= h < 24 or 0 <= h <= 9):
                raise ValueError('Pick a time from 6 PM to 9 AM (Eastern).')
            cur['open_orders_hour'] = h
        db.set_setting('alerts', cur)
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
    if p == '/api/open':
        return open_link(b.get('url'))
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
        elif act == 'apply':
            if STATE.get('restarting'):
                raise ValueError('Basis is restarting. Try again in a moment.')
            if agent._run['busy']:
                raise ValueError('Claude is working in the Customize chat. Wait for it to finish, then update.')
            return update.apply(agent.snapshot, restart)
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
            return {'url': snaptrade.Client().login_url(broker=(b.get('broker') or None))}
        except snaptrade.SnapError as e:
            raise ValueError(str(e))
    if p == '/api/snaptrade/sync':
        try:
            res = snaptrade.sync(db, log=log)
        except snaptrade.SnapError as e:
            raise ValueError(str(e))
        STATE['snap_at'] = time.time()
        if not JOB['running']:
            after_sync(res)
        done = set(db.setting('snap_reconciled', None) or [])
        if any(r['snap_id'] not in done for r in db.q('SELECT snap_id FROM snap_accounts WHERE account_id IS NOT NULL')):
            first_sync()                                  # a brokerage linked just now: fetch its history and match its counts
            res['first_sync'] = True
        return res
    if p == '/api/snaptrade/map':
        db.x('UPDATE snap_accounts SET account_id=? WHERE snap_id=?', (int(b['account_id']), b['snap_id']))
        return {'ok': True}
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
        n = 0
        for r in rows:
            if b.get('symbol') and r['symbol'] != b['symbol']:
                continue
            reconcile.apply(db, r['account_id'], r, 'SnapTrade')
            n += 1
        return {'changed': n}
    if p == '/api/reconcile':
        aid = int(b['account_id'])
        acct = db.one('SELECT name FROM accounts WHERE id=?', (aid,))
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
                cur[k] = float(b[k])
        if 'watch' in b:
            cur['watch'] = [s.strip().upper() for s in b['watch'] if s.strip()][:60]
        if 'macro_dates' in b:
            cur['macro_dates'] = sorted({_d(x) for x in b['macro_dates'] if x})
        if 'symbols' in b:
            cur['symbols'] = {k.upper(): v for k, v in b['symbols'].items()}
        if 'weekly_goal' in b:                             # none (or 0): what the margin loan costs a week
            v = float(b['weekly_goal'] or 0)
            if v < 0 or v > 1e7:
                raise ValueError('Pick a weekly goal from $0 up.')
            cur['weekly_goal'] = round(v, 2) or None
        db.set_setting('option_rules', cur)
        bump() if 'weekly_goal' in b else STATE.update(menu=None)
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
    if p == '/api/buyback':
        m = model(stale_ok=True)
        act, sym = b.get('action'), (b.get('symbol') or '').upper()
        if act == 'answer':
            plan = buyback.answer(db, m, b.get('key'), bool(b.get('yes')), m['today'], b.get('mode'), b.get('max'))
            db.log(f"call-away {b.get('key')}: " + ('wants the shares back' if b.get('yes') else 'let them go'))
        elif act == 'mode':
            plan = buyback.set_mode(db, sym, b.get('mode'), b.get('max'))
        elif act == 'stop':
            plan = None
            buyback.stop(db, m, sym)
            db.log(f'stopped getting {sym} shares back')
        elif act == 'keep':
            plan = None
            keep = b.get('keep')
            buyback.keep_answer(db, str(b.get('key') or ''), None if keep is None else bool(keep))
            db.log(f"call in the money {b.get('key')}: " + ('keep the shares' if keep else 'let them go' if keep is not None else 'asked again'))
        else:
            raise ValueError('unknown action')
        STATE['menu'], STATE['menu_v'] = None, STATE.get('menu_v', 0) + 1
        return {'ok': True, 'plan': plan}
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
        STATE['sell_ctx'] = STATE['dip'] = STATE['doom'] = STATE['euphoria'] = STATE['menu'] = STATE['advice'] = None   # pages built with or without margin
        bump()
        m = model(force=True)
        db.log('margin ' + ('on' if m['margin_on'] else 'off'), {'how': m['margin_how']})
        return {'on': m['margin_on'], 'how': m['margin_how']}
    if p == '/api/account/margin':
        db.x('UPDATE accounts SET margin=? WHERE id=?', (1 if b.get('margin') else 0, int(b['id'])))
        db.log('account margin', {'id': int(b['id']), 'margin': bool(b.get('margin'))})
        STATE['sell_ctx'] = STATE['dip'] = STATE['doom'] = STATE['euphoria'] = STATE['menu'] = STATE['advice'] = None
        bump()
        return {'ok': True}
    if p == '/api/country':
        c = b.get('country')
        if c in region.COUNTRIES:
            db.set_setting('country', c)
        else:
            db.x("DELETE FROM settings WHERE key='country'")       # back to reading it from the accounts
        STATE['sell_ctx'] = None
        bump()
        found = region.country(db)
        db.log('country set', {'country': found[0], 'how': found[1]})
        return {'country': found[0], 'how': found[1]}
    if p == '/api/crystal-on':
        on = bool(b.get('on'))
        db.set_setting('crystal_on', on)
        db.log('Crystal Ball turned ' + ('on' if on else 'off'))
        bump()
        if on and not os.environ.get('BASIS_TEST'):
            start_crystal_refresh()
        return {'on': on}
    if p == '/api/bitcoin-on':
        on = bool(b.get('on'))
        db.set_setting('bitcoin_on', on)
        db.log('Bitcoin tab turned ' + ('on' if on else 'off'))
        STATE['bitcoin'] = STATE['bitcoin_lite'] = None
        bump()
        return {'on': on}
    if p == '/api/congress-on':
        on = bool(b.get('on'))
        db.set_setting('congress_on', on)
        db.log('Congress trades turned ' + ('on' if on else 'off'))
        STATE['stocks'] = STATE['dip'] = None
        STATE['congress_at'] = 0                      # on again: catch up with the trades reported meanwhile
        bump()
        return {'on': on}
    if p == '/api/menu-pages':
        hide = [x for x in b.get('hidden') or [] if x in MENU_PAGES]
        db.set_setting('menu_hidden', hide)
        bump()
        return {'hidden': hide}
    if p == '/api/trades-options':
        on = bool(b.get('on'))
        db.set_setting('trades_options', on)
        db.log('trading options turned ' + ('on' if on else 'off'))
        STATE['trades'] = None
        bump()
        if on:
            band_test()
        return {'on': on}
    raise ValueError('unknown action')


def main():
    if not DESKTOP:
        reconcile_new()                                   # only marks what an older copy already had as done
    threading.Thread(target=worker, daemon=True).start()
    if DESKTOP:
        threading.Thread(target=phone_start, daemon=True).start()
    threading.Thread(target=clock_watch, daemon=True).start()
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
