'use strict';
(() => {
  // ---- helpers ------------------------------------------------------------------------------------------------
  const $ = (s, el = document) => el.querySelector(s);
  const SVGNS = 'http://www.w3.org/2000/svg';
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k === 'style') el.style.cssText = v;   // CSSOM, allowed by the strict CSP
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat()) {
      if (kid == null || kid === false) continue;
      el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }
  function s(tag, attrs) {
    const el = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v != null) el.setAttribute(k, v);
    return el;
  }
  // replaceChildren turns null into the text "null", so optional pieces go through this
  const fill = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k != null && k !== false));
  const isNum = (v) => typeof v === 'number' && isFinite(v);
  // Censor mode (the eye button): your dollar amounts and share counts read as dots; percentages, prices and ratios
  // stay. money() is for your amounts, price() for public prices. Text from the server is covered by scrubText below.
  let CENSOR = false;
  try { CENSOR = localStorage.getItem('basis.censor') === 'on'; } catch (e) { /* no storage */ }
  const HID = '\u2022\u2022\u2022';
  const dollars = (v, dp) => {
    const d = dp != null ? dp : Math.abs(v) >= 1000 ? 0 : 2;
    return (v < 0 ? '-$' : '$') + Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  };
  const money = (v, dp) => (!isNum(v) ? '-' : CENSOR ? (v < 0 ? '-$' : '$') + HID : dollars(v, dp));
  const smoney = (v, dp) => (!isNum(v) ? '-' : (v > 0 ? '+' : '') + money(v, dp));
  // a public price: never hidden (the word joiner after the $ keeps scrubText off it)
  const price = (v, dp) => (!isNum(v) ? '-' : CENSOR ? dollars(v, dp).replace('$', '$\u2060') : dollars(v, dp));
  // a dollar change with its percent; censored, the percent alone
  const chgText = (v, p, dp = 2, mdp = 0) => (CENSOR ? spct(p, dp) : `${smoney(v, mdp)} (${spct(p, dp)})`);
  const SCRUB = /\$\s?\d[\d,]*(\.\d+)?(\s?(k|K|M|million|billion|trillion)\b)?/g;
  // Server notes can include quantities, including phrases like "2 of 5 contracts".
  const COUNTS = /(^|[^\w$.\u2060])(?:\d[\d,]*(?:\.\d+)?\s+of\s+)?\d[\d,]*(?:\.\d+)?(?=\s+(?:shares?|contracts?|lots?|coins?|sats?|BTC|(?:weekly |monthly )?(?:calls?|puts?|options?))\b)/gi;
  const maskAmounts = (text) => text.replace(SCRUB, '$' + HID).replace(COUNTS, '$1' + HID);
  const isPublic = (n) => !!(n.parentElement && n.parentElement.closest('[data-public]'));
  // Native tooltips, help bubbles and screen readers use attributes, outside the text tree.
  const privateLabels = ['data-hint', 'title', 'aria-label', 'aria-valuetext', 'placeholder', 'alt'];
  const scrubLabels = (el) => {
    if (el.closest('[data-public]')) return;
    for (const k of privateLabels) {
      const text = el.getAttribute(k);
      if (!text) continue;
      const safe = maskAmounts(text);
      if (safe !== text) el.setAttribute(k, safe);
    }
  };
  const scrubNode = (node) => {
    const text = node.nodeValue;
    if (!text || isPublic(node)) return;
    const masked = maskAmounts(text);
    if (text !== masked) node.nodeValue = masked;
  };
  const scrubText = (root) => {
    if (root.closest('[data-public]')) return;
    scrubLabels(root);
    root.querySelectorAll('[title],[data-hint],[aria-label],[aria-valuetext],[placeholder],[alt]').forEach(scrubLabels);
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) scrubNode(n);
  };
  const pct = (v, dp = 1) => (!isNum(v) ? '-' : (v * 100).toFixed(dp) + '%');
  const spct = (v, dp = 1) => (!isNum(v) ? '-' : (v > 0 ? '+' : '') + (v * 100).toFixed(dp) + '%');
  const qty = (v) => (!isNum(v) ? '-' : CENSOR ? HID : Number.isInteger(Math.round(v * 1e4) / 1e4) ? Math.round(v).toLocaleString('en-US') : v.toLocaleString('en-US', { maximumFractionDigits: 4 }));
  const holdingQty = (sym, v) => sym === 'BTC-USD' && isNum(v) && !CENSOR
    ? v.toLocaleString('en-US', { maximumFractionDigits: 8 }) : qty(v);
  const tone = (v) => (!isNum(v) || Math.abs(v) < 1e-9 ? '' : v > 0 ? 'up' : 'down');
  const shortDate = (iso) => { if (!iso) return '-'; const [y, m, d] = iso.split('-'); return `${+m}/${+d}/${y.slice(2)}`; };
  const icon = (d) => { const v = s('svg', { viewBox: '0 0 24 24', class: 'icon', fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round' }); v.append(s('path', { d })); return v; };
  const WARN_ICON = 'M12 3l10 18H2L12 3zM12 10v5M12 18v.5';

  // a request slower than 0.7 s shows "Updating" in the top bar, so a wait never looks like a freeze (long polls and the
  // background status checks are left out)
  let busyN = 0;
  const busyEl = document.getElementById('busyInfo');
  async function api(path, opts = {}) {
    const o = { headers: { 'X-Requested-With': 'finance' }, ...opts };
    if (opts.json !== undefined) { o.method = 'POST'; o.body = JSON.stringify(opts.json); o.headers['Content-Type'] = 'application/json'; }
    const quiet = /wait=1|\/api\/(status|ping|first-run)/.test(path);
    let shown = false;
    const t = quiet ? null : setTimeout(() => { shown = true; busyN += 1; if (busyEl) busyEl.hidden = false; }, 700);
    try {
      const r = await fetch(path, o);
      const data = await r.json().catch(() => ({ error: 'bad response' }));
      if (!r.ok) throw new Error(data.error || r.statusText);
      return data;
    } finally {
      clearTimeout(t);
      if (shown) { busyN -= 1; if (busyEl && busyN <= 0) busyEl.hidden = true; }
    }
  }
  // a page-sized wait: what is happening, and after a while, why it is taking a moment
  function loadingView(text, slow) {
    const box = h('div', { class: 'loadview' }, h('div', { class: 'lbar' }, h('i')), h('div', { class: 'ltext', text: text || 'Loading' }), h('div', { class: 'lslow faint' }));
    setTimeout(() => { if (box.isConnected) box.lastChild.textContent = slow || 'Still working. This takes longest the first time after a start.'; }, 4000);
    return box;
  }

  // ---- state and routing --------------------------------------------------------------------------------------
  const ST = { model: null, page: 'home', range: '1Y', mode: 'value', sort: ['value', -1], filter: '', acct: null,
               actFilter: { kind: '', symbol: '', account: '' }, menu: null, setup: null };
  const PAGES = { '/': 'home', '/positions': 'positions', '/options': 'options', '/income': 'income', '/analysis': 'advice',
                  '/risk': 'risk', '/activity': 'activity', '/settings': 'settings', '/market': 'market', '/doom': 'doom', '/euphoria': 'euphoria', '/assets': 'assets', '/customize': 'customize', '/stock': 'stock', '/tax': 'tax', '/briefing': 'briefing', '/week': 'week', '/advice': 'advice', '/bitcoin': 'bitcoin', '/finder': 'finder' };
  const main = $('#main');

  // Which pages belong together, the side menu and the tabs on top: menu.js. These have an address of their own.
  const extras = {
    accounts: ['/settings?view=accounts', 'Accounts', 'assets'], import: ['/settings?view=data', 'Import & checks', 'activity'],
    layout: ['/settings?view=dashboard', 'Edit dashboard', 'home']
  };
  function destination(key) {
    const [url, label, source] = extras[key] || [];
    const a = $('#icons').content.querySelector('[data-page="' + (source || key) + '"]');
    return { href: url || a.getAttribute('href'), label: label || a.textContent, svg: a.querySelector('svg').cloneNode(true) };
  }
  function currentKey() {
    const params = new URLSearchParams(location.search);
    if (ST.page === 'settings') {
      const view = params.get('view');
      if (view === 'dashboard') return 'layout';
      if (view === 'data') return 'import';
      if (view === 'accounts') return 'accounts';
    }
    return ST.page;
  }
  function pageLink(key, cls, text) {
    const { href, label, svg } = destination(key);
    return h('a', { href, class: cls, 'aria-current': key === currentKey() ? 'page' : null }, svg, text || label);
  }
  let menu = null;                                   // made on the first draw, once its helpers exist
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); $('#searchBox').focus(); }
  });

  // Mark only entries pushed inside Basis. A deep link always has a safe way home.
  if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
  const here = () => location.pathname + location.search;
  function go(path, push = true) {
    if (!PAGES[path.split('?')[0]]) path = '/';           // a page another version had
    const previous = ST.page, panelChange = previous === 'home' && path.startsWith('/?panel=') && push;

    if (push && here() !== path) {
      const symbol = sheet.hidden ? null : sheet.dataset.symbol;
      history.replaceState({ ...history.state, y: window.scrollY, symbol }, '', here());
      history.pushState({ from: destination(currentKey()).label }, '', path);
    }
    closeSheet();
    ST.page = PAGES[path.split('?')[0]];
    render();
    main.focus({ preventScroll: true });
    const y = !push && history.state?.y || 0;
    if (!panelChange) window.scrollTo(0, y);
    if (y) {
      // Some charts and tables acquire their height after the route has rendered.
      const observer = new ResizeObserver(() => {
        if (!target.isConnected) return observer.disconnect();
        window.scrollTo(0, y);
        if (window.scrollY >= y - 1) observer.disconnect();
      });
      const target = main.firstElementChild;
      observer.observe(target);
      setTimeout(() => observer.disconnect(), 3500);
    }
    if (panelChange && $('.panel-bar')) {
      const bar = $('.panel-bar');
      requestAnimationFrame(() => {
        if (bar.isConnected) bar.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
      });
      $('a[aria-current]', bar)?.focus({ preventScroll: true });
      $('.panel-grid').classList.add('arrive');
    } else if (previous !== ST.page || push) main.firstElementChild.classList.add(push ? 'arrive' : 'returning');
  }
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[href^="/"]');
    if (a && !e.defaultPrevented && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && PAGES[a.pathname] !== undefined) {
      e.preventDefault(); go(a.pathname + a.search);
    }
  });
  window.addEventListener('popstate', () => {
    go(here(), false);
    const sym = history.state?.symbol;
    if (sym && ST.model && ST.model.positions.some((p) => p.symbol === sym)) openSymbol(sym);
  });
  function updateHeader(m) {
    menu = menu || window.basisMenu({ h, fill, $, icon, destination, inMenu });
    menu.draw(m, currentKey());
    document.title = destination(currentKey()).label + ' · Basis';
  }

  // Track the things that can change between syncs without treating each new quote as an edit.
  function portfolioKey(m) {
    return JSON.stringify([m.today, m.sync?.session, m.hidden_accounts, m.opening_count, m.margin_on, m.sells_options, m.bitcoin_on, m.country, m.nfa_advising,
      (m.accounts || []).map((a) => [a.id, a.name, a.kind, a.hidden, a.closed, a.is_margin, a.rows, a.cash]),
      (m.positions || []).map((p) => [p.symbol, p.qty, p.cost, (p.accounts || []).map((a) => [a.id, a.qty, a.avg_cost])]).sort(),
      (m.options?.open || []).map((o) => [o.account_id, o.key, o.qty, o.cost, o.status]).sort(),
      (m.manual || []).map((r) => [r.id, r.symbol, r.qty, r.value, r.cost, r.liability]),
      (m.margin || []).map((r) => [r.account_id, r.rate, r.free, r.rows?.map((p) => [p.symbol, p.pct, p.why]).sort()])]);
  }
  function dropPortfolio() {
    ST.portfolioGen = (ST.portfolioGen || 0) + 1;
    menuChanged();
    ST.advice = ST.peek = null;
    ST.btc = ST.stackPreview = ST.stackPts = ST.stackCo = ST.intra = null;
    clearInterval(ST.stackTimer);
    ST.market = ST.moves = ST.doomFull = ST.doomBrief = ST.euphFull = ST.euphBrief = null;
    ST.refreshMenu = ST.refreshAdvice = true;
  }
  let modelRequest = 0;
  async function load(force) {
    if (!force && ST.editLoad) return ST.editLoad;
    const id = ++modelRequest;
    if (force) dropPortfolio();
    try {
      const request = api('/api/model' + (force ? '?force=1' : ''));
      if (force) ST.editLoad = request.catch(() => null);
      const m = await request;
      if (id !== modelRequest) return;
      if (m.error) throw new Error(m.error);
      const key = portfolioKey(m);
      if (!force && ST.portfolioKey && key !== ST.portfolioKey) dropPortfolio();
      ST.portfolioKey = key;
      ST.model = m;
      ST.error = null;
      // opened on a phone at the Tailscale address: the phone setup ticks this off (fin/phone.py seen)
      if (!ST.seenSent && !/^(127\.0\.0\.1|localhost)$/.test(location.hostname) && (ST.model.app || {}).mode === 'desktop') {
        ST.seenSent = true;
        const home = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
        api('/api/phone', { json: { action: 'seen', home_screen: home } }).catch(() => null);
      }
    } catch (e) {
      if (id !== modelRequest) return;
      ST.error = e.message;
      if (force) ST.model = null;
    } finally {
      if (force && id === modelRequest) ST.editLoad = null;
    }
    syncInfo();
  }
  const noPrice = (p) => !isNum(p.price);
  function oldPrice(p) {
    const at = p.quote_at ?? p.regularMarketTime ?? p.fetched_at;
    const stamp = isNum(at) && at > 0
      ? new Date(at * 1000).toLocaleString('en-US', { timeZone: 'America/New_York', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) + ' ET'
      : p.price_date ? shortDate(p.price_date) : 'time unknown';
    return `Old quote, ${stamp}`;
  }
  const dayKnown = (p) => !p.stale && (p.other || !noPrice(p)) && isNum(p.change_pct);
  const dayNote = (p) => noPrice(p) ? 'No price' : p.stale ? oldPrice(p) : 'Change unknown';
  function priceNote(m) {
    const held = m.positions || [], options = (m.options?.open || []).filter((o) => o.status === 'open');
    const missing = new Set([...(m.unpriced || []), ...held.filter(noPrice).map((p) => p.symbol)]);
    const old = held.filter((p) => p.stale && !missing.has(p.symbol)).map((p) => p.symbol).sort();
    const marks = [...new Set(options.filter((o) => !pricedOption(o)).map((o) => o.underlying))];
    return [missing.size ? `Totals leave out ${[...missing].sort().join(', ')} (no price)` : '',
      old.length ? `Old prices for ${old.join(', ')}` : '',
      marks.length ? `Check option prices for ${marks.sort().join(', ')}` : ''].filter(Boolean).join(' · ');
  }
  // stock prices are live from Yahoo 4 AM to 8 PM Eastern on weekdays (fin/market.py session_now); outside that, or when
  // the last refresh is old, the top bar and the Live and 1D charts say so. While prices are paused, holdings are
  // estimated from futures, Bitcoin and Ether (fin/estimate.py): the same places say Estimate or Partial estimate.
  function priceFeed(m) {
    if (m?.unpriced?.length || m?.positions?.some(noPrice)) return { live: false, partial: true, text: 'Incomplete prices' };
    if (m?.positions?.some((p) => p.price_source === 'statement')) return { live: false, partial: true, text: 'Includes statement prices' };
    const sy = (m && m.sync) || {}, age = sy.quotes ? Date.now() - new Date(sy.quotes).getTime() : Infinity;
    const e = m && m.estimate;
    if (sy.quotes_failed && sy.session && sy.session !== 'closed') return { live: false, text: 'Prices delayed' };
    if (!sy.quotes_failed && e && age <= 6 * 60e3) return { live: false, est: true, text: e.kind === 'partial' ? 'Partial estimate' : 'Estimate' };
    if (!sy.session || sy.session === 'closed') return { live: false, text: 'Prices paused' };
    if (age > 6 * 60e3) return { live: false, text: 'Prices delayed' };
    if (priceNote(m)) return { live: false, text: 'Some prices missing or old' };
    return { live: true, text: '' };
  }
  function pausedNote(m, key) {
    const feed = priceFeed(m);
    if (feed.live) return null;
    if (feed.partial) return h('span', { class: 'paused inline', text: feed.text });
    const et = new Date(new Date().toLocaleString('en-US', { timeZone: 'America/New_York' })), wd = et.getDay();
    const weekend = wd === 6 || wd === 0 || (wd === 5 && et.getHours() >= 20);
    if (feed.est) {
      const e = m.estimate;
      return h('button', { type: 'button', class: 'paused est inline', 'data-help': 'Estimated prices', 'aria-expanded': 'false' }, h('i'),
        key === '1d' ? 'Ends at 8 PM ET; the estimate since is on Live'
          : e.kind === 'partial' ? `Partial estimate: ${e.n} of ${e.of} holdings` : `Estimate until ${weekend ? 'Monday ' : ''}4 AM ET`);
    }
    return h('button', { type: 'button', class: 'paused inline', 'data-help': 'Live prices', 'aria-expanded': 'false' }, h('i'),
      feed.text === 'Prices paused' ? `Not live until ${weekend ? 'Monday ' : ''}4 AM ET` : feed.text);
  }
  function syncInfo() {
    const m = ST.model; if (!m) return;
    const sy = m.sync || {};
    const t = sy.quotes ? new Date(sy.quotes).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : 'not yet';
    const feed = priceFeed(m);
    fill($('#syncInfo'), feed.live ? h('i', { class: sy.session || '' }) : null, h('b', { style: 'font-weight:500;color:var(--body)', text: { regular: 'Market open', pre: 'Pre-market', post: 'After hours', closed: 'Market closed' }[sy.session] || '' }),
      feed.live ? h('span', { text: `Prices ${t}` }) : h('button', { type: 'button', class: 'paused' + (feed.est ? ' est' : ''), 'data-help': feed.est ? 'Estimated prices' : 'Live prices', 'aria-expanded': 'false', 'aria-label': feed.text },
        h('i'), h('em', { class: 'pl', text: feed.text }), h('em', { class: 'ps', text: feed.est ? feed.text.replace(' estimate', '') : feed.text.replace('Prices ', '').replace(/^./, (c) => c.toUpperCase()) })));
    fill($('#searchList'), ...m.positions.map((p) => h('option', { value: p.symbol.replace('-USD', ''), label: p.name || '' })));
  }
  // top bar: jump to a symbol, hide the amounts
  $('#searchForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const box = $('#searchBox'), q = box.value.trim().toUpperCase();
    if (!q || !/^[A-Z0-9.^=-]{1,12}$/.test(q)) return;
    const held = ST.model && ST.model.positions.find((p) => p.symbol === q || p.symbol === q + '-USD');
    box.value = ''; box.blur();
    if (held) openSymbol(held.symbol); else go('/stock?s=' + encodeURIComponent(q));
  });
  const censorBtn = $('#censorBtn');
  const showCensor = () => { censorBtn.classList.toggle('on', CENSOR); censorBtn.setAttribute('aria-pressed', String(CENSOR)); censorBtn.title = CENSOR ? 'Show amounts and quantities' : 'Hide amounts and quantities'; };
  censorBtn.addEventListener('click', () => {
    CENSOR = !CENSOR;
    try { localStorage.setItem('basis.censor', CENSOR ? 'on' : 'off'); } catch (e) { /* no storage */ }
    showCensor(); qClose(); closeSheet();
    fill(sheet); fill(tip); fill(qtip);
    render();
    if (CENSOR) scrubText(document.body);
  });
  showCensor();
  // ---- desktop notifications: the open window shows Basis's alerts as system notifications (fin/push.py desk_notes).
  // The bell at the top turns them on and off; the first time, the browser asks whether to allow them.
  const bellBtn = $('#bellBtn');
  const NOTE_KEY = 'basis.noteLast';
  const canNotify = () => 'Notification' in window && window.isSecureContext;
  const notesOn = () => !!(ST.model && ST.model.desktop_alerts) && canNotify() && Notification.permission === 'granted';
  const noteLast = (v) => { try { if (v === undefined) return localStorage.getItem(NOTE_KEY); localStorage.setItem(NOTE_KEY, String(v)); } catch (e) { /* no storage */ } return null; };
  async function pollNotes() {
    if (!notesOn()) return;
    const after = noteLast();
    const d = await api('/api/notes?after=' + (after == null ? '' : after)).catch(() => null);
    if (!d) return;
    if (after != null) {
      for (const n of d.notes) {
        const note = new Notification(CENSOR ? 'Basis' : n.title, { body: CENSOR ? 'Open Basis to read this alert.' : n.body, tag: n.tag || undefined, icon: '/static/icon-192.png' });
        note.onclick = () => { window.focus(); if (n.url) go(n.url); note.close(); };
      }
    }
    noteLast(d.last);                            // a first look only notes where the list is, so nothing old pops up
  }
  async function setNotes(on) {
    if (on) {
      if (!canNotify()) { alert('Notifications need the Basis window (or an https address).'); return false; }
      if (Notification.permission === 'denied') { alert('Notifications are blocked for Basis. Allow them in the browser\u2019s site settings for this address, then try again.'); return false; }
      if (Notification.permission !== 'granted' && (await Notification.requestPermission()) !== 'granted') return false;
      const d = await api('/api/notes').catch(() => null);
      noteLast(d ? d.last : 0);
    }
    await api('/api/desktop-alerts', { json: { on, test: on } });
    await load(true); render();
    if (on) pollNotes();
    return true;
  }
  const showBell = () => {
    bellBtn.hidden = !canNotify() || !ST.model;
    const on = notesOn();
    bellBtn.classList.toggle('on', on); bellBtn.setAttribute('aria-pressed', String(on));
    bellBtn.title = on ? 'Notifications are on (click to turn off)' : 'Turn on notifications';
  };
  bellBtn.addEventListener('click', async () => { bellBtn.disabled = true; try { await setNotes(!notesOn()); } finally { bellBtn.disabled = false; showBell(); } });
  setInterval(pollNotes, 60000);

  // amounts inside text the server wrote (notes, reasons) are dotted out as they reach the page
  new MutationObserver((list) => {
    if (!CENSOR) return;
    for (const mu of list) {
      if (mu.type === 'attributes') scrubLabels(mu.target);
      else if (mu.type === 'characterData') scrubNode(mu.target);
      else for (const nd of mu.addedNodes) {
        if (nd.nodeType === 3) scrubNode(nd);
        else if (nd.nodeType === 1) scrubText(nd);
      }
    }
  }).observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: privateLabels });

  // which pages the menu lists: the ones behind a switch only while it is on, the rest unless taken out in Data and
  // settings (Dashboard, Pages in the menu)
  function inMenu(pg, m) {
    if (pg === 'customize' && !m?.app?.manage) return false;
    if (prefs.hidden?.includes(pg)) return false;
    if (pg === 'bitcoin') return !!(m && m.bitcoin_on);
    if (pg === 'risk' && m && !m.margin_on) return false;
    if (pg === 'tax' && m && m.country && m.country !== 'US') return false;
    return !(m && (m.menu_hidden || []).includes(pg));
  }

  function showPriceNote(page, m) {
    const note = priceNote(m), line = page.querySelector('.price-note');
    if (!note) line?.remove();
    else if (!line) page.prepend(h('div', { class: 'alert warnline price-note', role: 'status', text: note }));
    else if (line.textContent !== note) line.textContent = note;
  }
  function replaceFigure(current, next) {
    if (CENSOR) scrubText(next);
    if (current.isEqualNode(next)) return current;
    current.replaceWith(next);
    return next;
  }
  function render() {
    ST.paintGen = ST.portfolioGen;
    const m = ST.model;
    updateHeader(m);
    showBell();
    if (m && !ST.notesStarted) { ST.notesStarted = true; pollNotes(); }
    if (m) maybeWhatsNew();
    if (!m) {
      fill(main, ST.error
        ? h('div', { class: 'loadview' }, h('div', { class: 'ltext', text: 'Basis could not load your numbers' }), h('div', { class: 'lslow faint', text: ST.error }),
          h('button', { class: 'btn', style: 'margin-top:12px', type: 'button', text: 'Try again', onclick: () => { ST.error = null; render(); load(true).then(render); } }))
        : loadingView('Opening Basis', 'Working through your history. The first load after a start takes the longest; after that pages open at once.'));
      return;
    }
    const fn = { home, positions, options, income, risk, activity, settings, market, doom: doomPage, euphoria: euphoriaPage, assets: assetsPage, customize: customizePage, stock: stockPage, tax: taxPage, briefing: briefingPage, week: weekPage, advice: advicePage, bitcoin: bitcoinPage, finder: finderPage }[ST.page] || home;
    const page = h('div', { class: 'page' + (['market', 'analysis', 'income', 'options', 'tax', 'briefing', 'week', 'advice', 'bitcoin', 'risk'].includes(ST.page) ? ' mid-w' : '') });
    fill(main, page);
    desktopHooks();
    if (!m.app?.manage && ST.page === 'customize') {
      page.append(card('Customize', h('p', { text: 'Program controls are off for other devices. Open Basis on the computer running it to allow them.' })));
      return;
    }
    if (m.app && m.app.mode === 'desktop' && (!m.app.ready || ST.welcome) && ST.page !== 'customize') { welcomePage(page); return; }
    document.body.classList.remove('setup');
    fn(page, m);
    if (['home', 'positions', 'risk', 'options', 'assets', 'advice'].includes(ST.page)) showPriceNote(page, m);
  }

  // ---- charts -------------------------------------------------------------------------------------------------
  const tip = $('#tip');
  // rows are {label, value, color, cls}, or ready-made elements (a chart's own layout, cfg.tipBody)
  function showTip(x, y, title, rows) {
    fill(tip, h('div', { class: 't', text: title }), ...rows.map((r) => {
      if (r.nodeType) return r;
      const key = h('span'); if (r.color) { const i = h('i'); i.style.background = r.color; key.append(i); } key.append(r.label);
      return h('div', { class: 'r' }, key, h('b', { class: r.cls || '', text: r.value }));
    }));
    tip.hidden = false;
    tip.style.left = tip.style.top = '0px';      // measure at full width: placed near the right edge it would shrink and wrap
    const w = tip.offsetWidth, hh = tip.offsetHeight;
    tip.style.left = Math.min(window.innerWidth - w - 8, Math.max(8, x + 14)) + 'px';
    tip.style.top = Math.max(8, Math.min(window.innerHeight - hh - 8, y - hh - 12)) + 'px';
  }
  const hideTip = () => { tip.hidden = true; };

  function niceTicks(lo, hi, n = 4) {
    if (lo === hi) { lo -= 1; hi += 1; }
    const span = hi - lo, step0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(step0)));
    const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((k) => span / k <= n + 0.5) || mag * 10;
    const out = []; for (let v = Math.floor(lo / step) * step; v <= hi + step * 0.01; v += step) out.push(+v.toFixed(10));
    return out;
  }
  // ticks for a log axis: 1, 2, 5, 10... as many as fit; an even step when the range is narrow
  function logTicks(lo, hi) {
    const all = [];
    for (let k = Math.floor(Math.log10(lo)); k <= Math.ceil(Math.log10(hi)); k++) for (const m of [1, 2, 5]) { const v = +(m * Math.pow(10, k)).toPrecision(3); if (v >= lo && v <= hi) all.push(v); }
    const tens = all.filter((v) => Math.abs(Math.log10(v) - Math.round(Math.log10(v))) < 1e-9);
    return all.length > 7 && tens.length > 2 ? tens : all.length >= 3 ? all : niceTicks(lo, hi).filter((v) => v >= lo && v <= hi);
  }
  // fewest decimals that still tell neighbouring ticks apart
  const stepDec = (step) => { for (let d = 0; d < 4; d++) { const k = step * Math.pow(10, d); if (Math.abs(k - Math.round(k)) < 1e-6) return d; } return 4; };
  const axisMoney = (v, step, big) => {
    if (CENSOR) return '$' + HID;
    if (step == null) return Math.abs(v) >= 1000 ? (v < 0 ? '-$' : '$') + (Math.abs(v) / 1000).toFixed(Math.abs(v) >= 10000 ? 0 : 1) + 'k' : money(v, 0);
    if (step < 100 || big < 10000 || v === 0) return money(v, 0);
    return (v < 0 ? '-$' : '$') + (Math.abs(v) / 1000).toFixed(stepDec(step / 1000)) + 'k';
  };
  const axisPct = (v, step) => (v * 100).toFixed(stepDec(step * 100)) + '%';

  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const monthYear = (ym) => MON[+ym.slice(5, 7) - 1] + ' ' + ym.slice(0, 4);
  const CHAR_W = 6.8;                        // 11px IBM Plex Mono
  function weekOf(d) {                       // Monday of the date's week
    const t = new Date(d + 'T12:00:00Z'); t.setUTCDate(t.getUTCDate() - ((t.getUTCDay() + 6) % 7)); return t.toISOString().slice(0, 10);
  }
  // Date axis: ticks on the first point of each calendar period (day, week, month, quarter, year), the finest step whose
  // labels have room. January is labelled with its year.
  function dateTicks(dates, xpos) {
    const n = dates.length; if (n < 2) return [];
    const span = (new Date(dates[n - 1]) - new Date(dates[0])) / 864e5;
    const md = (d) => MON[+d.slice(5, 7) - 1] + ' ' + +d.slice(8, 10);
    const mo = (d) => (d.slice(5, 7) === '01' ? d.slice(0, 4) : MON[+d.slice(5, 7) - 1]);
    const cands = [
      span <= 16 && { key: (d) => d, keep: () => true, label: md },
      { key: weekOf, keep: () => true, label: md },
      { key: weekOf, keep: (d, k) => k % 2 === 0, label: md },
      ...[1, 2, 3, 6].map((e) => ({ key: (d) => d.slice(0, 7), keep: (d) => (+d.slice(5, 7) - 1) % e === 0, label: mo })),
      ...[1, 2, 5, 10, 25].map((e) => ({ key: (d) => d.slice(0, 4), keep: (d) => +d.slice(0, 4) % e === 0, label: (d) => d.slice(0, 4) })),
    ].filter(Boolean);
    let best = null;
    for (const c of cands) {
      const out = []; let prev = c.key(dates[0]), k = 0;
      for (let i = 1; i < n; i++) { const kk = c.key(dates[i]); if (kk !== prev) { if (c.keep(dates[i], k)) out.push([i, c.label(dates[i])]); k++; prev = kk; } }
      if (!out.length) continue;
      const need = Math.max(...out.map(([, l]) => l.length)) * CHAR_W + 18;
      let gap = Infinity; for (let j = 1; j < out.length; j++) gap = Math.min(gap, xpos(out[j][0]) - xpos(out[j - 1][0]));
      best = out;
      if (gap >= Math.max(need, 56)) return out;
    }
    return best || [];
  }
  // Clock axis (Eastern time): ticks on round minutes, the finest step with room. On the hour reads "7 PM", else "7:10".
  const clockLabel = (et) => { const d = new Date(et * 1000), hh = d.getUTCHours(), mm = d.getUTCMinutes(); return (hh % 12 || 12) + (mm ? ':' + String(mm).padStart(2, '0') : ' ' + (hh < 12 ? 'AM' : 'PM')); };
  function timeTicks(t0, t1, off, plotW, minStep = 1) {
    const span = Math.max(1, (t1 - t0) / 60);
    const steps = [1, 2, 5, 10, 15, 30, 60, 120, 180, 240, 360].filter((x) => x >= minStep);
    const step = (steps.find((x) => (x / span) * plotW >= 64) || steps[steps.length - 1]) * 60;
    const out = [];
    for (let t = Math.ceil((t0 + off) / step) * step - off; t <= t1 + 0.5; t += step) out.push([t, clockLabel(t + off)]);
    return out;
  }

  // charts that share a hover line: group -> id -> {svg, keys, tol, show(i), hide()}
  const SYNC = {};
  const nearestKey = (keys, k) => {
    if (!keys.length) return -1;
    let a = 0, b = keys.length - 1;
    while (b - a > 1) { const mid = (a + b) >> 1; if (keys[mid] < k) a = mid; else b = mid; }
    return Math.abs(keys[a] - k) <= Math.abs(keys[b] - k) ? a : b;
  };
  const dayKeys = (dates) => dates.map((d) => Date.parse(d + 'T12:00:00Z') / 86400000);
  function lineChart(el, cfg) {
    // cfg: {dates, series:[{name,color,values,dash,dot}], fmt, yfmt, height, marks:[{i, v, color, ring}], extraTip(i)}
    // (or tipBody(i): the whole hover box below the title, as elements)
    // cfg.sync {group, id, keys, tol, label(i) -> [name, value]}: hovering one chart of a group shows the same moment
    // (nearest key within tol) on the others, with their value in a tag at the top of the line
    // x axis: by default one step per point with calendar ticks from dates; or cfg.x (a number per point, e.g. unix
    // seconds) over cfg.xdomain [min, max] with cfg.xticks [[value, label]]; cfg.ticks [[index, label]] overrides.
    const W = Math.max(280, el.clientWidth || 600), H = cfg.height || 260, padR = 12, padT = 10, padB = 26;
    const n = cfg.dates.length;
    // censored: a chart of your dollars is drawn as percent change from the first point (same shape, no amounts); the
    // hover gives each line's own change since the start of the range
    if (CENSOR && String((cfg.fmt || money)(1234.5)).includes(HID)) {
      const base = cfg.series[0].values.find(isNum);
      if (isNum(base) && base > 1e-9) {
        const tr = (v) => (isNum(v) ? v / base - 1 : v), raw = cfg.series.map((sr) => sr.values);
        const own = raw.map((vals) => vals.find((v) => isNum(v) && Math.abs(v) > 1e-9));
        cfg = { ...cfg, series: cfg.series.map((sr) => ({ ...sr, values: sr.values.map(tr) })), yfmt: axisPct, zero: false,
          refs: (cfg.refs || []).map((r) => ({ ...r, y: tr(r.y) })), marks: (cfg.marks || []).map((mk) => ({ ...mk, v: tr(mk.v) })),
          markers: cfg.markers ? cfg.markers.map((mk) => ({ ...mk, value: tr(mk.value) })) : null,
          tipVal: (k, i) => (isNum(raw[k][i]) && own[k] ? spct(raw[k][i] / own[k] - 1, 1) : '-') };
      } else cfg = { ...cfg, yfmt: () => '' };
    }
    const all = cfg.series.flatMap((sr) => sr.values.filter(isNum));
    if (!n || !all.length) { fill(el, h('div', { class: 'faint', text: 'No data for this range yet.' })); return; }
    let lo = Math.min(...all, ...(cfg.refs || []).map((r) => r.y)), hi = Math.max(...all, ...(cfg.refs || []).map((r) => r.y));
    if (cfg.ymax && hi > cfg.ymax) hi = cfg.ymax;
    if (cfg.zero && lo > 0) lo = 0;
    if (cfg.yrange) [lo, hi] = cfg.yrange;
    // cfg.log: equal room for equal percentage moves (every value above zero)
    if (cfg.log) { const pad = Math.pow(hi / lo || 1, 0.05); lo /= pad; hi *= pad; }
    const ticks = cfg.log ? logTicks(lo, hi) : niceTicks(lo, hi);
    if (!cfg.log) { lo = Math.min(lo, ticks[0]); hi = Math.max(hi, ticks[ticks.length - 1]); }
    const ystep = ticks.length > 1 ? ticks[1] - ticks[0] : 1, ybig = Math.max(...ticks.map(Math.abs));
    const ylab = ticks.map((t) => (cfg.yfmt || axisMoney)(t, ystep, ybig));
    const padL = Math.max(40, Math.ceil(Math.max(...ylab.map((l) => l.length)) * CHAR_W) + 14);
    const xv = cfg.x || null, plotW = W - padL - padR;
    const [d0, d1] = cfg.xdomain || (xv ? [xv[0], xv[n - 1]] : [0, n - 1]);
    const xs = (v) => padL + (d1 === d0 ? 0 : ((v - d0) / (d1 - d0)) * plotW);
    const x = (i) => xs(xv ? xv[i] : i);
    // a bar strip under the plot (cfg.strip: {values, colors, height, fmt}), sharing the x axis like a volume pane
    const stripH = cfg.strip ? (cfg.strip.height || 56) : 0, stripGap = cfg.strip ? 12 : 0, plotB = H - padB - stripH - stripGap;
    const y = cfg.log ? (v) => padT + (1 - Math.log(v / lo) / Math.log(hi / lo)) * (plotB - padT) : (v) => padT + (1 - (v - lo) / (hi - lo || 1)) * (plotB - padT);
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': cfg.label || 'chart' });
    const g = s('g', { class: 'grid' }), ax = s('g', { class: 'axis' });
    for (const t of ticks) {
      g.append(s('line', { x1: padL, x2: W - padR, y1: y(t), y2: y(t) }));
      const tx = s('text', { x: padL - 8, y: y(t) + 4, 'text-anchor': 'end' }); tx.textContent = ylab[ticks.indexOf(t)]; ax.append(tx);
    }
    const xt = cfg.ticks ? cfg.ticks.map(([i, l]) => [x(i), l]) : cfg.xticks ? cfg.xticks.map(([v, l]) => [xs(v), l]) : dateTicks(cfg.dates, x).map(([i, l]) => [x(i), l]);
    const base = H - padB;
    ax.append(s('line', { class: 'base', x1: padL, x2: W - padR, y1: base, y2: base }));
    let right = -Infinity;                     // a label that would touch the one before it is left off (its tick stays)
    for (const [px, label] of xt) {
      if (px < padL - 0.5 || px > W - padR + 0.5) continue;
      ax.append(s('line', { class: 'tick', x1: px, x2: px, y1: base, y2: base + 4 }));
      const w = label.length * CHAR_W, anchor = px + w / 2 > W - 1 ? 'end' : px - w / 2 < 1 ? 'start' : 'middle';
      const tx0 = anchor === 'end' ? Math.min(px + 4, W - 1) : px, left = anchor === 'start' ? tx0 : anchor === 'end' ? tx0 - w : tx0 - w / 2;
      if (left < right + 8) continue;
      right = left + w;
      const tx = s('text', { x: tx0, y: H - 5, 'text-anchor': anchor }); tx.textContent = label; ax.append(tx);
    }
    svg.append(g, ax);
    for (const vb of cfg.vbands || []) {
      const x0 = vb.x0 != null ? xs(Math.max(d0, vb.x0)) : x(vb.i0), x1 = vb.x1 != null ? xs(Math.min(d1, vb.x1)) : x(vb.i1);
      svg.append(s('rect', { x: Math.min(x0, x1), y: padT, width: Math.max(1, Math.abs(x1 - x0)), height: plotB - padT, fill: vb.fill }));
    }
    for (const b of cfg.bands || []) {
      const y0 = y(Math.min(b.hi, hi)), y1 = y(Math.max(b.lo, lo));
      if (y1 > y0) svg.append(s('rect', { x: padL, y: y0, width: W - padL - padR, height: y1 - y0, fill: b.fill }));
    }
    for (const r of cfg.refs || []) {
      if (r.y < lo || r.y > hi) continue;
      svg.append(s('line', { x1: padL, x2: W - padR, y1: y(r.y), y2: y(r.y), stroke: r.color || 'var(--s-ref)', 'stroke-width': 1, 'stroke-dasharray': r.dash || '4 3' }));
    }
    if (lo < 0 && hi > 0) svg.append(s('line', { x1: padL, x2: W - padR, y1: y(0), y2: y(0), stroke: 'var(--dim)', 'stroke-width': 1 }));
    const clamp = (v) => (cfg.ymax ? Math.min(v, hi) : v);
    for (const sr of [...cfg.series].sort((a, b) => (b.dot || b.dash ? 1 : 0) - (a.dot || a.dash ? 1 : 0))) {
      let d = '', pen = false;
      sr.values.forEach((v, i) => { if (isNum(v)) { d += (pen ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(clamp(v)).toFixed(1); pen = true; } else pen = false; });
      if (cfg.sync?.id === 'networth' && sr === cfg.series[0] && !sr.gaps && d) {
        const start = sr.values.findIndex(isNum), end = sr.values.findLastIndex(isNum);
        const gradient = s('linearGradient', { id: 'worthWash', x1: 0, x2: 0, y1: 0, y2: 1 });
        gradient.append(s('stop', { offset: '0%', 'stop-color': sr.color, 'stop-opacity': 0.16 }),
          s('stop', { offset: '100%', 'stop-color': sr.color, 'stop-opacity': 0 }));
        svg.append(gradient, s('path', { d: d + 'L' + x(end) + ' ' + plotB + 'H' + x(start) + 'Z', fill: 'url(#worthWash)' }),
          s('circle', { cx: x(end), cy: y(sr.values[end]), r: 4, fill: sr.color, stroke: 'var(--panel)', 'stroke-width': 1.5 }));
      }
      svg.append(s('path', { d, fill: 'none', stroke: sr.color, 'stroke-width': sr.width || (sr.dash ? 1.5 : sr.dot ? 2 : 2.25), 'stroke-dasharray': sr.dash ? '4 3' : sr.dot ? '1 4' : null,
        'stroke-opacity': sr.opacity || (sr.dot ? 0.7 : null), 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
    }
    if (cfg.strip && cfg.strip.zero) {
      // bars up and down from a zero line (a day's change), the largest each way labeled
      const st = cfg.strip, top = plotB + stripGap, bot = H - padB - 1, fin = st.values.filter(isNum);
      if (fin.length) {
        const mx = Math.max(0, ...fin), mn = Math.min(0, ...fin), span = mx - mn || 1;
        const zy = (v) => top + ((mx - v) / span) * (bot - top), y0 = zy(0);
        const bw = Math.max(1, Math.min(14, (plotW / Math.max(n - 1, 1)) * 0.7));
        svg.append(s('line', { class: 'pane', x1: padL, x2: W - padR, y1: top - stripGap / 2, y2: top - stripGap / 2 }));
        svg.append(s('line', { class: 'pane', x1: padL, x2: W - padR, y1: y0, y2: y0 }));
        st.values.forEach((v, i) => {
          if (!isNum(v)) return;
          const x0 = Math.max(padL, x(i) - bw / 2), x1 = Math.min(W - padR, x(i) + bw / 2), yy = zy(v);
          svg.append(s('rect', { x: x0, y: Math.min(yy, y0), width: Math.max(1, x1 - x0), height: Math.max(1, Math.abs(y0 - yy)), fill: st.colors[i] }));
        });
        for (const [v, yy] of [[mx, zy(mx) + 9], [mn, zy(mn) - 1]]) {
          if (Math.abs(v) < 1e-9) continue;
          const tx = s('text', { x: padL - 8, y: Math.max(top + 9, Math.min(bot, yy)), 'text-anchor': 'end' }); tx.textContent = (st.fmt || String)(v); ax.append(tx);
        }
      }
    } else if (cfg.strip) {
      const st = cfg.strip, top = plotB + stripGap, bot = H - padB - 1, fin = st.values.filter(isNum);
      if (fin.length) {
        const smax = Math.max(...fin), smin = Math.min(...fin), span = smax - smin || Math.abs(smax) * 0.05 || 1;
        const floor = smin - span * 0.35;              // bars start below the lowest day so every bar shows; the range is labeled
        const sy = (v) => bot - ((v - floor) / (smax - floor || 1)) * (bot - top);
        const bw = Math.max(1, Math.min(14, (plotW / Math.max(n - 1, 1)) * 0.7));
        svg.append(s('line', { class: 'pane', x1: padL, x2: W - padR, y1: top - stripGap / 2, y2: top - stripGap / 2 }));
        st.values.forEach((v, i) => {
          if (!isNum(v)) return;
          const x0 = Math.max(padL, x(i) - bw / 2), x1 = Math.min(W - padR, x(i) + bw / 2), yy = sy(v);
          svg.append(s('rect', { x: x0, y: yy, width: Math.max(1, x1 - x0), height: Math.max(1, bot - yy), fill: st.colors[i] }));
        });
        // label the highest and lowest bars (the bars start below the lowest, so the base itself is not a value)
        for (const [v, yy] of sy(smin) - sy(smax) >= 14 ? [[smax, sy(smax) + 4], [smin, sy(smin) + 4]] : [[smax, sy(smax) + 4]]) {
          const tx = s('text', { x: padL - 8, y: Math.max(top + 9, yy), 'text-anchor': 'end' }); tx.textContent = (st.fmt || String)(v); ax.append(tx);
        }
      }
    }
    for (const mk of cfg.marks || []) {
      if (isNum(mk.v)) svg.append(s('circle', { cx: x(mk.i), cy: y(clamp(mk.v)), r: mk.r || 4, fill: mk.ring ? 'var(--panel)' : mk.color, stroke: mk.ring ? mk.color : 'var(--panel)', 'stroke-width': mk.ring ? 2.5 : 2 }));
    }
    const hair = s('line', { class: 'hair', y1: padT, y2: H - padB, visibility: 'hidden' });
    const dots = cfg.series.map((sr) => { const c = s('circle', { r: 4, fill: sr.color, stroke: 'var(--panel)', 'stroke-width': 2, visibility: 'hidden' }); return c; });
    const tag = s('g', { class: 'synctag', visibility: 'hidden' }), tagBg = s('rect', { rx: 5, height: 22 }), tagTx = s('text', {});
    tag.append(tagBg, tagTx);
    svg.append(hair, ...dots, tag);
    const hit = s('rect', { x: padL, y: 0, width: W - padL - padR, height: H, fill: 'transparent' });
    svg.append(hit);
    const point = (i) => {
      hair.setAttribute('x1', x(i)); hair.setAttribute('x2', x(i)); hair.setAttribute('visibility', 'visible');
      cfg.series.forEach((sr, k) => { const v = sr.values[i]; if (isNum(v)) { dots[k].setAttribute('cx', x(i)); dots[k].setAttribute('cy', y(clamp(v))); dots[k].setAttribute('visibility', 'visible'); } else dots[k].setAttribute('visibility', 'hidden'); });
    };
    const unpoint = () => { hair.setAttribute('visibility', 'hidden'); dots.forEach((d) => d.setAttribute('visibility', 'hidden')); tag.setAttribute('visibility', 'hidden'); };
    const syn = cfg.sync;
    const others = () => (syn ? Object.entries(SYNC[syn.group] || {}).filter(([id, o]) => id !== syn.id && o.svg.isConnected).map(([, o]) => o) : []);
    if (syn) (SYNC[syn.group] = SYNC[syn.group] || {})[syn.id] = { svg, keys: syn.keys, tol: syn.tol || 0.5, hide: unpoint, show: (i) => {
      point(i);
      const lab = syn.label ? syn.label(i) : null;
      if (!lab) return;
      tagTx.textContent = '';
      const a = s('tspan', { class: 'k' }); a.textContent = lab[0] + '  ';
      const b = s('tspan', {}); b.textContent = lab[1];
      tagTx.append(a, b);
      let tw = 0;
      try { tw = tagTx.getComputedTextLength(); } catch (e) { /* not rendered */ }
      const w = (tw || (lab[0].length + 2 + lab[1].length) * 7.2) + 18, hx = x(i);
      const tx = hx + 8 + w > W - padR ? hx - 8 - w : hx + 8;
      tagBg.setAttribute('x', tx); tagBg.setAttribute('y', padT); tagBg.setAttribute('width', w);
      tagTx.setAttribute('x', tx + 9); tagTx.setAttribute('y', padT + 15);
      tag.setAttribute('visibility', 'visible');
    } };
    const move = (ev) => {
      const r = svg.getBoundingClientRect(); const px = (ev.clientX - r.left) * (W / r.width);
      let i;
      if (xv) {
        const v = d0 + ((px - padL) / plotW) * (d1 - d0); let a = 0, b = n - 1;
        while (b - a > 1) { const mid = (a + b) >> 1; if (xv[mid] < v) a = mid; else b = mid; }
        i = Math.abs(xv[a] - v) <= Math.abs(xv[b] - v) ? a : b;
      } else i = Math.max(0, Math.min(n - 1, Math.round(((px - padL) / plotW) * (n - 1))));
      point(i);
      showTip(ev.clientX, ev.clientY, cfg.titleFmt ? cfg.titleFmt(cfg.dates[i], i) : shortDate(cfg.dates[i]), cfg.tipBody ? cfg.tipBody(i) :
        cfg.series.map((sr, k) => ({ sr, label: sr.name, color: sr.color, value: cfg.tipVal ? cfg.tipVal(k, i) : (cfg.fmt || money)(sr.values[i]) }))
          .filter((r) => !r.sr.gaps || isNum(r.sr.values[i])).map(({ sr, ...r }) => r).concat(cfg.extraTip ? cfg.extraTip(i) : []));
      if (syn) for (const o of others()) {
        const k = syn.keys[i], j = nearestKey(o.keys, k);
        if (j >= 0 && Math.abs(o.keys[j] - k) <= Math.max(o.tol, syn.tol || 0.5)) o.show(j); else o.hide();
      }
    };
    hit.addEventListener('pointermove', move);
    hit.addEventListener('pointerdown', move);
    hit.addEventListener('pointerleave', () => { hideTip(); unpoint(); others().forEach((o) => o.hide()); });
    fill(el, svg);
    if (cfg.markers) for (const mk of cfg.markers) {
      const i = cfg.dates.findIndex((d) => d >= mk.date); if (i < 0) continue;
      const c = s('circle', { cx: x(i), cy: y(mk.value), r: 5, fill: mk.color, stroke: 'var(--panel)', 'stroke-width': 2 });
      c.addEventListener('pointermove', (ev) => { ev.stopPropagation(); showTip(ev.clientX, ev.clientY, shortDate(mk.date), [{ label: mk.label, value: mk.text }]); });
      c.addEventListener('pointerleave', hideTip);
      svg.insertBefore(c, hit.nextSibling);
    }
  }

  function barChart(el, cfg) {
    // cfg: {labels, values, color | colorFn, fmt, height, tipTitle} or {months: ['YYYY-MM', ...]} for calendar labels
    const W = Math.max(280, el.clientWidth || 600), H = cfg.height || 200, padR = 8, padT = 10, padB = 24;
    if (cfg.months && cfg.months.length) {
      const src = cfg.months, at = new Map(src.map((ym, i) => [ym, i])), months = [];
      for (let y0 = +src[0].slice(0, 4), m0 = +src[0].slice(5, 7); ; m0++) {
        if (m0 > 12) { m0 = 1; y0++; }
        const ym = `${y0}-${String(m0).padStart(2, '0')}`; months.push(ym);
        if (ym >= src[src.length - 1]) break;
      }
      const orig = months.map((ym) => (at.has(ym) ? at.get(ym) : -1)), vals0 = cfg.values, color0 = cfg.colorFn, extra0 = cfg.extraTip;
      cfg = { ...cfg, months, values: orig.map((k) => (k >= 0 ? vals0[k] : 0)),
        colorFn: color0 ? (v, i) => color0(v, orig[i]) : null, extraTip: extra0 ? (i) => (orig[i] >= 0 ? extra0(orig[i]) : []) : null };
      cfg.labels = months.map((ym) => (ym.slice(5) === '01' ? ym.slice(0, 4) : MON[+ym.slice(5) - 1]));
      cfg.tipTitle = cfg.tipTitle ? ((tt) => (i) => (orig[i] >= 0 ? tt(orig[i]) : monthYear(months[i])))(cfg.tipTitle) : (i) => monthYear(months[i]);
    }
    const n = (cfg.labels || []).length;
    if (!n) { fill(el, h('div', { class: 'faint', text: 'Nothing yet.' })); return; }
    const vals = cfg.values.map((v) => (isNum(v) ? v : 0));
    let lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
    const ticks = niceTicks(lo, hi); lo = Math.min(lo, ticks[0]); hi = Math.max(hi, ticks[ticks.length - 1]);
    const ystep = ticks.length > 1 ? ticks[1] - ticks[0] : 1, ybig = Math.max(...ticks.map(Math.abs));
    const ylab = ticks.map((t) => { const l = (cfg.yfmt || axisMoney)(t, ystep, ybig); return l.includes(HID) ? '' : l; });
    const padL = Math.max(36, Math.ceil(Math.max(...ylab.map((l) => l.length)) * CHAR_W) + 14);
    const y = (v) => padT + (1 - (v - lo) / (hi - lo || 1)) * (H - padT - padB);
    const bw = (W - padL - padR) / n, gap = Math.min(6, Math.max(2, bw * 0.25));
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': cfg.label || 'bar chart' });
    const g = s('g', { class: 'grid' }), ax = s('g', { class: 'axis' });
    for (const t of ticks) {
      g.append(s('line', { x1: padL, x2: W - padR, y1: y(t), y2: y(t) }));
      const tx = s('text', { x: padL - 8, y: y(t) + 4, 'text-anchor': 'end' }); tx.textContent = ylab[ticks.indexOf(t)]; ax.append(tx);
    }
    // labels: months on a calendar step (every 1, 2, 3, 6 or 12 months, January as its year); otherwise every k-th bar
    const need = Math.max(...cfg.labels.map((l) => String(l).length)) * CHAR_W + 12;
    let show;
    if (cfg.months) {
      const e = [1, 2, 3, 6, 12].find((k) => bw * k >= need) || 12;
      show = (i) => (+cfg.months[i].slice(5) - 1) % e === 0;
    } else { const lstep = Math.max(1, Math.ceil(need / bw)); show = (i) => i % lstep === 0; }
    cfg.labels.forEach((l, i) => {
      if (!show(i)) return;
      const cx = padL + bw * i + bw / 2;
      ax.append(s('line', { class: 'tick', x1: cx, x2: cx, y1: H - padB, y2: H - padB + 4 }));
      const tx = s('text', { x: cx, y: H - 5, 'text-anchor': 'middle' }); tx.textContent = l; ax.append(tx);
    });
    svg.append(g, ax);
    vals.forEach((v, i) => {
      const x0 = padL + bw * i + gap / 2, w = Math.max(1, bw - gap), y0 = y(Math.max(v, 0)), y1 = y(Math.min(v, 0));
      const hgt = Math.max(v === 0 ? 0 : 1, y1 - y0), r = Math.min(4, w / 2, hgt);
      const color = cfg.colorFn ? cfg.colorFn(v, i) : cfg.color;
      // rounded on the data end only, square on the baseline
      const p = v >= 0
        ? `M${x0} ${y1}V${y0 + r}Q${x0} ${y0} ${x0 + r} ${y0}H${x0 + w - r}Q${x0 + w} ${y0} ${x0 + w} ${y0 + r}V${y1}Z`
        : `M${x0} ${y0}V${y1 - r}Q${x0} ${y1} ${x0 + r} ${y1}H${x0 + w - r}Q${x0 + w} ${y1} ${x0 + w} ${y1 - r}V${y0}Z`;
      const bar = s('path', { d: p, fill: color });
      const hitR = s('rect', { x: padL + bw * i, y: padT, width: bw, height: H - padT - padB, fill: 'transparent' });
      const on = (ev) => { bar.setAttribute('opacity', '0.8'); showTip(ev.clientX, ev.clientY, cfg.tipTitle ? cfg.tipTitle(i) : cfg.labels[i], [{ label: cfg.name || 'Value', value: (cfg.fmt || money)(cfg.values[i]), cls: cfg.toneTip ? tone(cfg.values[i]) : '' }].concat(cfg.extraTip ? cfg.extraTip(i) : [])); };
      hitR.addEventListener('pointermove', on); hitR.addEventListener('pointerdown', on);
      hitR.addEventListener('pointerleave', () => { bar.removeAttribute('opacity'); hideTip(); });
      svg.append(bar, hitR);
    });
    svg.append(s('line', { class: 'base', x1: padL, x2: W - padR, y1: y(0), y2: y(0) }));
    fill(el, svg);
  }

  // color: one color, or a function of the row (sector lists color each bar by its sector)
  function hbars(list, fmt = pct, color) {
    const max = Math.max(...list.map((x) => x.weight), 0.0001);
    return h('div', {}, list.map((x) => {
      const fill = h('div', { class: 'fill' }); fill.style.width = (x.weight / max) * 100 + '%';
      const c = typeof color === 'function' ? color(x) : color; if (c) fill.style.background = c;
      return h('div', { class: 'hbar' }, h('span', { class: 'n', text: x.name, title: x.name }), h('div', { class: 'track' }, fill), h('span', { class: 'v', text: fmt(x.weight) }));
    }));
  }

  // ---- tables ---------------------------------------------------------------------------------------------------
  // Every table sorts by any column. Click a heading once for highest first (newest first for dates, A to Z for words),
  // again for lowest first, and a third time for the table's own order. A column's sort(row) gives its value when the
  // cell text would not (statuses, mixed cells); otherwise the value is read from the cell, worked out with amounts
  // showing so hidden amounts still sort right. opts.pin(row) keeps section heads and totals where they are; the rows
  // between them sort among themselves. opts.limit shows that many rows (after sorting) with a button for the rest.
  // Positions and Glory Days keep their own sort in ST (opts.sortKey, opts.onSort).
  const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
  function sortVal(v) {
    if (v == null || v === '') return null;
    if (typeof v === 'number') return Number.isNaN(v) ? null : v;
    const t = (v.nodeType ? firstText(v) : String(v)).trim().replace(/−/g, '-');
    if (!t || t === '-') return null;
    let x = /^(\d{1,2})\/(\d{1,2})\/(\d{2}|\d{4})\b/.exec(t);
    if (x) return Date.UTC(x[3].length === 2 ? 2000 + +x[3] : +x[3], x[1] - 1, +x[2]);
    if (/^\d{4}-\d{2}-\d{2}T\d/.test(t)) return Date.parse(t);
    if ((x = /^(\d{4})-(\d{2})(?:-(\d{2}))?/.exec(t))) return Date.UTC(+x[1], x[2] - 1, x[3] ? +x[3] : 1);
    if ((x = /^([a-z]{3})[a-z]*\.? (?:(\d{1,2}), )?(\d{4})\b/i.exec(t)) && MONTHS.includes(x[1].toLowerCase())) return Date.UTC(+x[3], MONTHS.indexOf(x[1].toLowerCase()), x[2] ? +x[2] : 1);
    if ((x = /^([+-])?\$?(\d[\d,]*(?:\.\d+)?|\.\d+)/.exec(t))) return (x[1] === '-' ? -1 : 1) * parseFloat(x[2].replace(/,/g, ''));
    return t.toLowerCase();
  }
  // a cell that stacks two lines (a value over its date, a score over its day) sorts by its first line
  function firstText(el) {
    const sel = el.tagName === 'SELECT' ? el : el.querySelector ? el.querySelector('select') : null;
    if (sel) return sel.selectedIndex >= 0 ? sel.options[sel.selectedIndex].text : '';
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) if (n.nodeValue.trim()) return n.nodeValue;
    return '';
  }
  // the sort values of one column: numbers when most cells are numbers, or when the rest are a few stand-in words
  // ("unknown", "never", "not yet"), which then go last; else words
  function sortKeys(vals) {
    const nums = vals.filter((v) => typeof v === 'number').length, words = new Set(vals.filter((v) => typeof v === 'string'));
    const asNums = nums && (nums >= vals.length - nums - vals.filter((v) => v == null).length || words.size <= 3);
    return asNums ? vals.map((v) => (typeof v === 'number' ? v : null)) : vals.map((v) => (v == null ? null : String(v)));
  }
  function sortCmp(a, b, dir) {
    if (a == null || b == null) return a == null ? (b == null ? 0 : 1) : -1;              // blanks last either way
    return (typeof a === 'string' ? a.localeCompare(b, 'en', { numeric: true }) : a - b) * dir;
  }
  function sortHead(th, label, dir, onClick) {
    th.classList.add('sort');
    th.tabIndex = 0;
    th.setAttribute('aria-sort', dir ? (dir < 0 ? 'descending' : 'ascending') : 'none');
    th.textContent = label + (dir ? (dir < 0 ? ' ↓' : ' ↑') : '');
    if (dir) th.classList.add('on');
    th.addEventListener('click', onClick);
    th.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick(); } });
  }
  function table(cols, rows, opts = {}) {
    const own = !!opts.onSort, fixed = opts.sort === false, id = opts.id || ST.page + ':' + cols.map((c) => c.label).join('|');
    const items = rows.map((r, i) => {
      const tr = h('tr', { class: opts.onRow ? 'click' : '' }, cols.map((c) => {
        const v = c.get(r);
        const td = h('td', { class: [c.r ? 'r' : '', c.m ? 'hide-m' : '', c.cls ? c.cls(r) : ''].join(' ') });
        if (v != null && v.nodeType) td.append(v); else td.textContent = v == null ? '' : v;
        return td;
      }));
      if (opts.onRow) tr.addEventListener('click', () => opts.onRow(r));
      return { r, i, tr };
    });
    const keys = {};
    const keyOf = (k) => {
      if (!keys[k]) {
        const c = cols[k], was = CENSOR;
        CENSOR = false;                                        // sort on the real amounts, even while they are hidden
        try { keys[k] = sortKeys(rows.map((r) => sortVal(c.sort ? c.sort(r) : c.get(r)))); } finally { CENSOR = was; }
      }
      return keys[k];
    };
    const state = () => (own ? null : (ST.tsort || {})[id]);
    const tbody = h('tbody'), thead = h('tr'), wrap = h('div', { class: 'tablewrap' }, h('table', {}, h('thead', {}, thead), tbody));
    const opened = () => !opts.limit || !!(ST.tmore || {})[id];       // "Show all" stays open when the page refreshes
    const more = opts.limit && rows.length > opts.limit ? h('button', { class: 'btn small morerows', onclick: () => { ST.tmore = { ...(ST.tmore || {}), [id]: !opened() }; place(); } }) : null;
    function place() {
      const s = state();
      let list = items;
      if (s && cols[s[0]]) {
        const ks = keyOf(s[0]), cmp = (a, b) => sortCmp(ks[a.i], ks[b.i], s[1]);
        list = [];
        let seg = [];
        for (const it of items) {
          if (opts.pin && opts.pin(it.r)) { list.push(...seg.sort(cmp), it); seg = []; } else seg.push(it);
        }
        list.push(...seg.sort(cmp));
      }
      const all = opened();
      fill(tbody, (all ? list : list.slice(0, opts.limit)).map((it) => it.tr));
      if (more) more.textContent = all ? 'Show fewer' : `Show all ${rows.length}${opts.what ? ' ' + opts.what : ''}`;
      fill(thead, cols.map((c, k) => {
        const th = h('th', { class: [c.r ? 'r' : '', c.m ? 'hide-m' : ''].join(' ') });
        if (own) {
          if (!c.key) { th.textContent = c.label; return th; }
          sortHead(th, c.label, opts.sortKey === c.key ? opts.sortDir : 0, () => opts.onSort(c.key));
          return th;
        }
        if (fixed || !c.label || c.sort === false || rows.length < 2) { th.textContent = c.label; return th; }
        sortHead(th, c.label, s && s[0] === k ? s[1] : 0, () => {
          const ks = keyOf(k), first = ks.some((v) => typeof v === 'number') ? -1 : 1, cur = state();
          ST.tsort = { ...(ST.tsort || {}), [id]: !cur || cur[0] !== k ? [k, first, first] : cur[1] === cur[2] ? [k, -first, first] : null };
          place();
          const again = thead.children[k];
          if (again) again.focus({ preventScroll: true });
        });
        return th;
      }));
    }
    place();
    return more ? h('div', {}, wrap, more) : wrap;
  }

  // a table that came from Markdown (the Customize chat): sorted from the text in its cells
  function sortableMd(tbl) {
    const heads = [...tbl.querySelectorAll('thead th')], tbody = tbl.querySelector('tbody');
    const trs = [...tbody.children];
    if (trs.length < 2) return tbl;
    let s = null;
    const place = () => {
      let list = trs;
      if (s) {
        const ks = sortKeys(trs.map((tr) => sortVal(tr.children[s[0]] || null)));
        list = trs.map((tr, i) => [tr, ks[i]]).sort((a, b) => sortCmp(a[1], b[1], s[1])).map((x) => x[0]);
      }
      fill(tbody, list);
      heads.forEach((th, k) => {
        const dir = s && s[0] === k ? s[1] : 0, arrow = th.querySelector('.sarrow');
        th.classList.toggle('on', !!dir);
        th.setAttribute('aria-sort', dir ? (dir < 0 ? 'descending' : 'ascending') : 'none');
        if (arrow) arrow.remove();
        if (dir) th.append(h('span', { class: 'sarrow', text: dir < 0 ? ' ↓' : ' ↑' }));
      });
    };
    heads.forEach((th, k) => {
      th.classList.add('sort');
      th.tabIndex = 0;
      const go = () => {
        const ks = sortKeys(trs.map((tr) => sortVal(tr.children[k] || null)));
        const first = ks.some((v) => typeof v === 'number') ? -1 : 1;
        s = !s || s[0] !== k ? [k, first, first] : s[1] === s[2] ? [k, -first, first] : null;
        place();
      };
      th.addEventListener('click', go);
      th.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
    });
    place();
    return tbl;
  }

  function rangeSlice(dates, key) {
    if (!dates.length) return 0;
    const rk = key || ST.range;
    const last = dates[dates.length - 1], d = new Date(last + 'T12:00:00');
    const back = { '1M': 31, '3M': 92, '6M': 183, '1Y': 366, '3Y': 1096, '5Y': 1827 }[rk];
    let start = '';
    if (rk === 'YTD') start = last.slice(0, 4) + '-01-01';
    else if (back) { d.setDate(d.getDate() - back); start = d.toISOString().slice(0, 10); }
    else return 0;
    const i = dates.findIndex((x) => x >= start);
    return Math.max(0, i - (i > 0 ? 1 : 0));
  }

  function card(title, ...kids) { return h('div', { class: 'card' }, title ? ht(title) : null, ...kids); }
  function tile(label, value, cls, small) { return h('div', { class: 'card tile' }, h('div', { class: 'label', text: label }), h('div', { class: 'val ' + (cls || ''), text: value }), small ? h('div', { class: 'small', text: small }) : null); }

  // ---- pages --------------------------------------------------------------------------------------------------
  function portfolioNotes(m) {
    if (CENSOR && m.notes?.length) return ['Some account details need review. Show amounts to read the notices.'];
    return m.notes || [];
  }
  function alerts(m) {
    const out = [];
    for (const mg of m.margin || []) {
      if (mg.debt > 0 && (mg.excess < 0 || (mg.drop_to_call != null && mg.drop_to_call < 0.15))) {
        out.push(h('div', { class: 'alert ' + (mg.excess < 0 ? 'bad' : '') }, icon(WARN_ICON),
          h('div', {}, h('b', { text: mg.excess < 0 ? `Margin shortfall about ${money(-mg.excess, 0)}` : `Margin call after a ${pct(mg.drop_to_call, 0)} drop` }),
            ` on ${marginName(m, mg)} (estimate, buffer ${money(mg.excess, 0)}). `, h('a', { href: '/risk', text: 'Margin details' }))));
      }
    }
    for (const text of portfolioNotes(m)) out.push(h('div', { class: 'alert' }, icon(WARN_ICON), h('div', { text })));
    if ((m.snap_loading || []).length) out.push(h('div', { class: 'alert' }, icon(WARN_ICON), h('div', {}, h('b', { text: 'SnapTrade is still gathering your history' }),
      ` for ${m.snap_loading.join(', ')}. Until it is done those holdings show from today. Basis checks every few minutes and fills in the past by itself.`)));
    const gaps = (m.gaps || []).reduce((n, g) => n + (g.shares || []).length, 0);
    if (gaps) out.push(h('div', { class: 'alert' }, icon(WARN_ICON), h('div', {}, `${gaps} holding${gaps > 1 ? 's were' : ' was'} sold without a matching buy in the history. `, h('a', { href: '/settings?view=data', text: 'See data checks' }))));
    return out;
  }

  const CHART_RANGES = ['Live', '1D', '1W', '1M', '3M', 'YTD', '1Y', '3Y', '5Y', 'All'];
  const chartMode = () => (CENSOR ? 'return' : ST.mode);          // censored, the charts run in percent
  const hiddenBenchmarks = new Set();
  function perfChart(el, m, height) {
    const p = m.performance, hs = m.history;
    if (!p || !p.ready) {
      el.append(h('div', { class: 'empty-history' }, h('h2', { text: 'Track your performance' }),
        h('p', { class: 'dim', text: 'Your chart will appear when Basis has enough history.' }),
        h('div', { class: 'chips' }, pageLink('accounts', 'route', 'Manage accounts'), pageLink('import', 'route', 'Import a statement'))));
      return;
    }
    const controls = h('div', { class: 'head' },
      h('div', { class: 'chips' }, ['value', 'return'].map((k) => h('button', { class: 'chip' + (chartMode() === k ? ' on' : ''), disabled: CENSOR && k === 'value', title: CENSOR && k === 'value' ? 'Hidden while amounts are hidden' : null, text: k === 'value' ? 'Dollars' : 'Percent', onclick: () => { ST.mode = k; render(); } }))),
      h('div', { class: 'chips' }, CHART_RANGES.map((k) => h('button', { class: 'chip' + (ST.range === k ? ' on' : '') + (k === 'Live' ? ' live' : ''), text: k, onclick: () => { ST.range = k; render(); } }))));
    if (['Live', '1D', '1W'].includes(ST.range)) { intradayChart(el, m, controls, height); return; }
    const i0 = rangeSlice(hs.dates);
    const dates = hs.dates.slice(i0);
    let series, fmt, yfmt;
    if (chartMode() === 'value') {
      series = [
        { name: 'You', color: 'var(--s-you)', values: hs.value.slice(i0) },
        { name: 'VOO, same deposits', color: 'var(--s-voo)', values: (p.bench.VOO || {}).value.slice(i0), dot: true },
        { name: 'QQQM, same deposits', color: 'var(--s-qqqm)', values: (p.bench.QQQM || {}).value.slice(i0), dot: true },
        ...(p.bench.M2 ? [{ name: 'M2, same deposits', color: 'var(--s-m2)', values: p.bench.M2.value.slice(i0), width: 1.75 }] : []),
        { name: 'Money put in', color: 'var(--s-ref)', values: hs.net_invested.slice(i0), dash: true }];
      fmt = (v) => money(v, 0);
    } else {
      const base = (arr) => { const b = arr.find(isNum); return arr.map((v) => (isNum(v) && b ? v / b - 1 : null)); };
      const idx = p.index.slice(i0);
      series = [
        { name: 'You', color: 'var(--s-you)', values: base(idx) },
        { name: 'VOO', color: 'var(--s-voo)', values: base((p.bench.VOO || {}).px.slice(i0)), dot: true },
        { name: 'QQQM', color: 'var(--s-qqqm)', values: base((p.bench.QQQM || {}).px.slice(i0)), dot: true },
        ...(p.bench.M2 ? [{ name: 'M2 money supply', color: 'var(--s-m2)', values: base(p.bench.M2.px.slice(i0)), width: 1.75 }] : [])];
      fmt = (v) => spct(v, 1); yfmt = axisPct;
    }
    const legend = h('div', { class: 'legend comparisons' }, series.map((sr, index) => {
      const i = h('i', { class: sr.dash ? 'dash' : sr.dot ? 'dot' : '' }); i.style.background = sr.color;
      if (!index) return h('span', {}, i, sr.name);
      const off = hiddenBenchmarks.has(sr.color);
      return h('button', { class: 'lgbtn' + (off ? ' off' : ''), type: 'button', 'aria-pressed': String(!off),
        onclick: () => {
          if (off) hiddenBenchmarks.delete(sr.color); else hiddenBenchmarks.add(sr.color);
          render();
        } }, i, sr.name);
    }));
    series = series.filter((sr) => !hiddenBenchmarks.has(sr.color));
    const box = h('div', { class: 'chart' });
    el.append(controls, legend, box);
    requestAnimationFrame(() => lineChart(box, { dates, series, fmt, yfmt, height: height || 280, label: 'Portfolio value over time',
      sync: { group: 'home', id: 'networth', keys: dayKeys(dates), label: (i) => (chartMode() === 'value' ? ['Net worth', money(series[0].values[i], 0)] : ['You', fmt(series[0].values[i])]) } }));
  }

  const VERDICT_TONE = { 'Strongly overvalued': 'bad', Overvalued: 'bad', 'Fair value': '', Undervalued: 'good', 'Strongly undervalued': 'good' };
  // ---- dashboard pieces ---------------------------------------------------------------------------------------
  const tallCharts = () => window.innerWidth >= 1100;
  function panel(title, link, ...kids) {
    return h('div', { class: 'card panel' },
      h('div', { class: 'panel-head' }, ht(title), link ? h('a', { class: 'more', href: link[0], text: link[1] }) : null), ...kids);
  }
  // ---- "?" beside a section title: how that section works, on hover, keyboard focus or tap ---------------------------
  // Keyed by the section's title (card() and panel() add the icon on their own); a title that changes with the data
  // passes a fixed key to ht(). Each entry is a list of paragraphs.
  const HELP = {
    'Net worth': [
      'Everything in your linked accounts at live prices, cash included and any margin loan taken off, plus the other assets you added in Data and Settings. An account switched off there is left out.',
      'The returns are time-weighted: money you add or take out does not count as gain or loss, so they show how the holdings did. The comparison row shows how much more or less your portfolio grew relative to the selected benchmark over the same period. Choose VOO, QQQM, M2 money supply or Off in Dashboard settings.',
      'Gain is net worth minus the money you put in, less what you took out, since the first day the history shows money in an account.'],
    'Holdings map': [
      'Each box is a holding, sized by its value across all accounts. Color is today’s move, the total gain, or how far the price is under its all-time high, depending on the button. Small positions fold into one Other box.'],
    'Margin buffer': [
      'An estimate at live prices of the room before a margin call: what the margin account is worth after the loan, minus the maintenance the broker requires.',
      'Maintenance adds up each holding’s rate: the broker’s own rate where you entered one (Data and Settings, Margin rates per stock), 25% for the rest, 25% times the leverage for leveraged funds and 100% for stocks under $3. A short put holds its full strike as cash. If you lined the estimate up with your broker on the Margin page, the estimated rates are scaled to match.',
      'A call after a drop of: how far everything in the account would have to fall together for the buffer to reach zero. Your broker’s own number is the one that counts.'],
    'Accounts': [
      'Each account’s value: holdings at live prices plus cash, less any margin loan, with today’s change and the last 90 trading days. A transfer you logged between your own accounts shows as on the way until it lands, so net worth does not dip while it moves.',
      'An account switched off in Data and Settings is left out of every number in Basis, as if it did not exist. It keeps syncing, so switching it back on brings it back up to date.'],
    'Biggest moves today': ['The holdings with the largest dollar change today across all your accounts, at live prices.'],
    'Coming up': ['The next three weeks: dividend payments (marked estimate when the company has not declared one yet and the date comes from its past schedule), earnings dates, your options that expire, and Fed rate decisions.'],
    'Income': [
      'The next 12 months: dividends from the shares you hold at each holding’s current rate, option premium at the pace of the last 12 months, less margin interest on today’s loan at today’s rate.',
      'Years marked * are projected the same way, with each holding’s own dividend growth.'],
    'What you own': [
      'By type groups holdings by what they are. Bitcoin & Equivalents is Bitcoin, Bitcoin funds and companies that keep Bitcoin as their treasury; other coins and their equivalents are Crypto & Equivalents.',
      'Sectors look through funds to what they hold, so a Nasdaq-100 fund adds to Technology and the rest in its own weights. Moves with bitcoin is the share of your holdings whose price has moved closely with Bitcoin’s.'],
    'Options this week': ['Ideas for options expiring this Friday that pass your rules (Data and Settings, Options menu rules): covered calls on lots of 100 shares and cash-secured puts. Return is the premium over the money held, per week. Basis only suggests; nothing is traded.'],
    'Options menu': [
      'Every idea follows rules, not a model: covered calls on lots of 100 shares and cash-secured puts at support, Monday for Friday, plus longer calls and collars for your biggest holdings. Your rules (Data and Settings) set the weekly return target on the money held, per-stock limits like no puts or calls only above your cost, and news days to wait out.',
      'A stock is skipped when its shares are already covered, earnings land before expiry, it fell hard in the last 5 days (selling a call into the bounce pays pennies), or its option chain is not available.',
      'Lots are counted account by account, after the calls already open, and never across accounts. Shares you keep uncovered are counted over all your accounts together, and a contract limit counts every call open on the stock. A pick keeps its account, since your cost can differ between them. The target pick is the highest strike at 0.30 delta or less that pays your weekly target.',
      'Premiums count what you can get now: the bid for a contract you sell, the ask for one you buy. A bid over the ask is no usable quote. While the market is closed they are the last trade or an estimate from the chain’s implied volatility, as labeled. Limit to try is the middle of a tight bid and ask, a price to start an order from, not a price to count on.'],
    'Hedge a big holding (collar)': ['For a holding that is a large share of your stock: sell a call above the price and use the premium toward a put below it. The put protects you under its strike, the call caps the gain above its strike, and the two premiums offset each other.'],
    'Market valuation': [
      'The S&P 500 and Nasdaq-100 P/E and the Shiller P/E against their own last 20 years. The dot is where today sits: within one spread of the typical level is fair, one to two above is overvalued, more than two is strongly overvalued, and the same below for undervalued.',
      'The typical level is the median and the spread comes from the median distance from it, so one earnings collapse (the S&P 500 read 123 in May 2009) does not skew twenty years. Valuation says little about the next few months; it is a better guide to the next ten years.'],
    'Doom score': [
      'How hard fear is pressing on prices, 0 to 100, scored the same way for every trading day since 2010 so today can be lined up with past bottoms.',
      'Fourteen readings in four groups: Fear 40% (CNN Fear & Greed, the VIX, the VIX against its 3-month version, the put/call ratio, the junk bond spread), Price damage 30% (S&P 500 and Nasdaq-100 under their 52-week highs, the S&P 500 against its 200-day average and its one-month return), Valuation 15% (P/E against its own 10-year median) and Crypto 15% (Crypto Fear & Greed, Bitcoin under its 52-week high). Each reading is ranked against every earlier trading day since 1990, or since its own data starts, once there are 252 of them: a VIX higher than on 90% of those days scores 90. The P/E is an estimate: the newest reading known by that day’s close, moved with the index since. No day is scored with anything that came after it, and a cycle that has ended keeps its class.',
      'High Doom means fear is widespread. It has not reliably identified better buying days. See the historical odds. The Doom Dashboard has the cycle and which stocks look best. The score does not call the bottom: the low can still be weeks away.'],
    'Buyability': [
      'How big the S&P 500’s fall really is, 0 to 100: 2.5 points for each 1% it sits under its 52-week closing high. Each step says how hard to buy, from nothing special at the highs to a once-in-a-generation-sized fall at 40% down (100). The Doom score measures how unusual the fear is and can be high in a small fall; it does not enter this number.',
      'The odds are from the S&P 500 since 1960: the first day a fall that big was reached, bought at the next close, with dividends, counting falls at least a year apart, worked out once on December 21, 2026. In a long bear market the 52-week high rolls down, so the number can fall without prices coming back.',
      'It is for extra money only, never a reason to borrow. In tests, holding back regular buying to wait for a fall did no better than buying every week.'],
    'Today against past bottoms': ['Today’s score and its four groups next to the days the market bottomed in past panics. It shows which kind of fear today has, and how far it is from what those bottoms looked like. Bottoms came at different levels, so a match is not a signal on its own. These bars rank every day against one fixed set, the trading days of 2010 to the end of last year, so they line up side by side; cycles and eras never use it.'],
    'Doom score over time': ['The score every trading day since 2010. The shaded band is 80 and up, where past panics peaked; gold dots are the past bottoms used for comparison; the dashed line is today’s level. Hover for the S&P 500 that day.'],
    'Every reading, today against past bottoms': ['Each of the fourteen readings today and on each past bottom, with its 0 to 100 fear score, so you can see which part of today’s fear is high and which is not there yet. Your own portfolio’s fall from its high is shown for comparison and is not scored.'],
    'After the score first reached': [
      'Every time since 2010 the score first reached today’s level (a new time only after 40 trading days below it), and what the S&P 500 did from the next close: how much further it fell within six months, and where it was three months and a year later with dividends. When two of those windows overlap, only the first is counted.',
      'Read each count beside the one for any day since 2010: the S&P 500 is usually higher a year later whatever the score. Under ten cases the counts say little. Past results, not a promise.'],
    'Every panic since 2010': ['The most fearful day of each stretch at 80 or above, what was going on, and the S&P 500 three months and a year later.'],
    'M2 money supply: the bar to beat': [
      'M2 is cash, checking and savings deposits and money market funds: roughly the dollars in circulation. When it grows faster than your holdings, every dollar you hold is worth less, even if the number went up. Basis measures every return against it, and a loan that costs less than M2 grows is cheap money.',
      'Monthly Federal Reserve figures, spread over the days of each month; days after the last published month are estimated at the previous year’s growth rate. Nobody sells an M2 fund, so every comparison with one is hypothetical, and past figures include the Fed’s later revisions.'],
    'Stocks against bonds': ['The S&P 500 earnings yield (earnings over price, the P/E turned upside down) against the 10-year Treasury yield. When stocks earn less than a safe bond pays, buyers are paying up for growth; historically that has come before lower long-run returns more often than higher ones.'],
    'Against their own history': ['Each P/E over time against its own typical level (the median) and the bands one and two spreads either side. Trailing P/E jumps when earnings collapse, so the charts cap those spikes.'],
    'Doom cycle': [
      'A doom cycle starts the day the doom score closes at 65 or higher. Its peak is the highest close until it ends, and it ends after 10 trading days in a row under 45. A cycle that peaks at 80 or higher is an era of doom. Rising means a new high in the last 3 trading days, Easing 10 or more points under the peak.',
      'How to use it for buying: a cycle starting is the signal to get ready, not to spend everything. The S&P 500’s low has tended to come at or near the doom peak (the card gives the median gap for every era since 2010), and the peak is only known afterwards, so buying in steps from the start through the peak spreads the risk of being early.'],
    'This cycle against the last five eras': ['The doom score by trading day since each cycle started, for this cycle and the last five eras of doom. It shows whether this one is climbing faster or slower than past eras did, and how long they took to peak.'],
    'Eras of doom': [
      'Every cycle since 2010 that peaked at 80 or higher: days to peak, length, how far the S&P 500 fell from the start of the cycle to its low, how many days its low came before or after the doom peak, and the S&P 500 three months and a year after the doom peak.',
      'The last two columns are what buying at the doom peak would have earned.'],
    'Your moves': ['Decisions you log (a sale, a buy, a swap, a transfer between your accounts) with the market and your portfolio that day, and how each has worked out since at today’s prices. A sale is ahead when what you sold is worth less now than you got for it. It keeps your own calls honest.'],
    'Assets': [
      'What you own before the margin loan is taken off: net worth plus the loan. It shows how much is at work in the market.',
      'Live, 1D and 1W price the holdings you have now through the day. 1M and longer use each day’s own holdings, so a sale shows as a drop. Days the loan moved $500 or more are listed under the chart.',
      'Glory Days Net Worth is a net worth figure, with the loan already taken off: compare it with net worth, not with assets.'],
    'Glory Days Net Worth': [
      'Your net worth if every holding you have today went back to its price on the day of your highest net worth. Today’s cash, loan and options count as they are.',
      'Price moves do not change it; your trades do. Buying a holding that sits further under its high-day price raises it by the gain those shares would make on the way back; selling takes that away. Money added or taken out counts as if it were there on the high day.',
      'It shows whether your moves since the top set you up for a bigger recovery. It does not say prices will get back there.'],
    'Glory holdings': ['Every holding you have now, and every one sold since your high, at its price on the high day. To get back is how far the price must rise to return there; adds on the way back is what that rise would add for the shares you hold now.'],
    'Sectors (funds looked through)': ['Your holdings by sector, with each fund split into the sectors of what it holds. Bitcoin, crypto and the companies that hold them as a treasury are grouped on their own instead of under Technology or Financial Services.'],
    'What moves together': ['How closely your largest holdings’ daily returns moved together over the last 6 months, from -1 to 1. Two holdings near 1 rise and fall together, so owning both spreads risk less than it looks.'],
    'If the market falls': ['The margin account if every stock in it fell 10%, 20%, 30% and 40% together: what you would have after the loan, what maintenance would require, and the buffer left. Under zero is a margin call. Cash in the account counts. With options open, equity counts the ones you bought as worth nothing and the puts you sold at what the fall adds to them. The buffer already sets aside a bought option’s full value and a sold put’s full strike, so it does not take those losses off again.'],
    'What each holding needs': ['Each holding’s maintenance: its value times its rate (your broker’s where you entered one, 25% for the rest, more for leveraged funds and stocks under $3). Alone, a call after: how far that one holding would have to fall, everything else unchanged, to use the whole buffer.'],
    'Line up the estimate': ['Enter the buffer your broker shows and Basis scales the estimated rates (the holdings without a rate of their own) until its buffer matches. Holdings with your broker’s rate entered keep it.'],
    'Positions': ['Every holding across your accounts. Cost basis is first in, first out by lot, the way Robinhood counts realized gains; shares a broker never showed being bought use its average cost, or show as unknown. vs M2 sets the value against what the cost would be if it had only kept up with the money supply since each buy. From high is the distance under the all-time high at the live price.'],
    'Income by year': [
      'Dividends, option premium and margin interest for each year. Option income is what selling contracts brought in (covered calls and cash-secured puts). Contracts you bought and sold again are trading, like stock sales, so they are in the Options record instead.',
      'This year is what came in so far plus the rest of the year projected. Later years are projected from today\u2019s holdings with each one\u2019s own dividend growth, interest on today\u2019s loan, and premium at the last 12 months\u2019 pace while selling options is on (Data and Settings). With it off, no premium is projected.'],
    'Projected dividends by month': ['What today’s shares should pay in each of the next 12 months, from each holding’s dividend schedule at its current rate. Payments not declared yet are estimates.'],
    'Live prices': [
      'Basis gets stock prices from Yahoo Finance, live on weekdays from 4:00 AM to 8:00 PM Eastern: pre-market from 4:00, the regular session from 9:30 to 4:00, after hours until 8:00. Crypto is live around the clock.',
      'Outside that window stock prices stay at the last trade before 8:00 PM. Robinhood’s 24 Hour Market keeps trading overnight (Sunday 8 PM to Friday 8 PM Eastern), so your broker’s numbers can move while these stay put. The two line up again when pre-market opens at 4:00 AM. With Overnight estimates on (Data and Settings), Basis estimates the paused prices instead.'],
    'Estimated prices': [
      'While stock prices are paused, each holding is estimated from what still trades: S&P 500, Nasdaq-100 and Russell 2000 futures, Bitcoin and Ether. Basis measures how each holding moved with them over the last year (its daily moves against theirs) and picks the index that fits it best, adding Bitcoin or Ether when the stock moves with crypto too, as Bitcoin treasury companies and miners do. The estimate is the last real trade moved by what those did since. A spot bitcoin fund (IBIT, FBTC) starts from its 4 PM close instead, since it trades at what its bitcoin is worth and a thin after-hours trade can sit off that. When no index futures can be read, a holding with an established Bitcoin link is estimated from Bitcoin alone. A dividend that goes ex at the next open comes off the estimate once trading ends the evening before; when its amount isn\u2019t known yet, the estimate says so. While estimates show, the page reads them again every minute.',
      'Net worth, the margin buffer, the holdings and the Live chart use the estimate, marked as one, and a real price replaces it as soon as the holding trades again (pre-market from 4 AM). Partial estimate means some holdings are live or have nothing to move them: futures close from Friday 5 PM to Sunday 6 PM, so on a weekend only the crypto part moves. Futures show 10 minutes late. An estimate is a best guess; a stock’s own news (earnings, a filing) is not in it. Basis keeps the 8 PM and 9 AM prices beside each open, so the estimates can be judged later.'],
    'Your margin rate': ['The yearly rate on the loan. Basis works it out from the last interest charge and the average loan in the 30 days before it, or uses the rate you enter.'],
    Options: [
      'Everything about your options on one page. This week\u2019s menu is the contracts to sell by Friday that pass your rules, beside what you have open now and the stocks skipped this week. Below that is the record of every contract you have closed.',
      'Selling options is on (Data and Settings). Off, the page keeps your open contracts and the record, and option premium leaves your income projection.'],
    'Options, selling off': [
      'Every option contract in your linked accounts: the ones open now at today\u2019s quotes, and every one you have closed, by month, by kind and by stock.',
      'Selling options is off. If you sell covered calls or cash-secured puts, turn it on in Data and Settings (Features, Selling options). This page then adds a menu of contracts to sell each week, and the premium you collect joins your income projection.'],
    'Selling options': [
      'On, the Options page adds a weekly menu of covered calls and cash-secured puts built from your rules. The Monday menu alert starts, and the premium you collect is projected at the last 12 months\u2019 pace on the Income page. Off, all of that goes away. Contracts you already closed stay in the record either way.',
      'It starts off. Switching it never changes your data.'],
    'Open contracts': ['Each contract you hold now: when it expires, what you were paid to sell it (or paid to buy it), and its profit or loss if you closed it at today\u2019s quotes. The percent is how far the strike sits from the share price.'],
    'Skip this week': ['Stocks the menu left out this week and why: earnings before Friday, shares already covered, a sharp drop in the last 5 days, no support level under the price, a falling knife, a rule you set, or a call that expires today after the cut-off for new ones (1:30 PM Eastern, 10:30 AM when the market closes early).'],
    'Cash for puts': [
      'A short put needs the money to buy the shares if they are put to you: the broker sets aside the strike times 100 for each contract until the put expires or you close it.',
      'In a cash account or an IRA, that comes from cash: Basis counts the cash from the last sync, less the cash already holding your open puts. In a margin account it comes out of the margin buffer (what you hold over maintenance), the way the Margin page counts each open put at its full strike, and Basis keeps the buffer above your margin alert line (Data and Settings, under Notifications or Phone alerts) after the put. Either way it never goes past the buying power the broker reports.',
      'Every put in the menu is sized to what one account can secure, and stocks it can\u2019t are listed under Skip this week. Each idea is checked on its own: selling two of them uses the same room twice.'],
    'Wash sale': [
      'If you sell a stock at a loss and buy the same stock within 30 days before or after, the loss doesn\u2019t count this year: it\u2019s added to the cost of the new shares instead, so it lowers your tax when you sell those. It isn\u2019t lost, only put off.',
      'A put assigned to you counts as buying, and so can selling a put that is deep in the money (Basis never pitches those). It only matters for sales in a taxable account. Buying the shares back in an IRA within the window is worse: that loss is gone for good.',
      'Not tax advice: check with your tax software or a tax professional.'],
    'Taxes': [
      'This year\u2019s tax on your investing, worked out from what your brokers report and updated as they do. It counts taxable accounts only: IRAs, 401(k) plans and HSAs are left out. Sales use each lot\u2019s cost first in, first out, short-term when held a year or less. Options: a sold contract that expired or was bought back is a short-term gain or loss; premium on an assigned one is already in the shares\u2019 cost or sale. Index options (SPX, XSP, NDX, XND, RUT, VIX) are 60% long-term, 40% short-term. Coins are outside the wash sale rule.',
      'The return adds your wages, business profit and other income from the settings, with self-employment tax (half of it deducted) and the 20% business income deduction (QBI). It takes the standard deduction or your itemized total (margin interest counts there, as investment interest), and from 2026 up to $\u20601,000 of cash given to charity without itemizing ($\u20602,000 joint). It limits a net capital loss to $\u20603,000 a year ($\u20601,500 filing separately) and carries the rest, taxes long-term gains and qualified dividends at 0%, 15% or 20% on top of your ordinary income, adds the 3.8% Net Investment Income Tax over $\u2060200,000 ($\u2060250,000 joint), and takes off the foreign tax credit and the Saver\u2019s Credit. Your investing adds is the bill minus the bill on everything else alone.',
      'Federal figures are the IRS\u2019s own: Rev. Proc. 2024-40 and Notice 2024-80 for 2025, Rev. Proc. 2025-32 and Notice 2025-67 for 2026, with the changes made in 2025. New Jersey and Alabama use their own schedules; any other state is a flat rate you enter. Your 1099s are the record: this is an estimate, not tax advice.'],
    'Briefing': [
      'The week\u2019s news on the market and on what you own, pulled every few hours from free sources: Yahoo Finance, Google News, Nasdaq and Seeking Alpha for each of your holdings, and CNBC, the Wall Street Journal, MarketWatch, Investing.com, Nasdaq and Google News for the market. No keys and no account. Every story opens the publisher\u2019s own page.',
      'The market shows the biggest subject of the last three days (most often the day\u2019s move) and a second or third only when it comes close, so the same story is never there three times. Stories that say the same thing are one card, with the other outlets that ran it listed.'],
    'Latest on your positions': [
      'Ranked by significance and by the size of the holding. Significance is what happened (earnings, guidance, a deal, a lawsuit, an analyst\u2019s upgrade or downgrade, a big move) against round-ups, lists, fund filings and law-firm ads that only mention the stock, raised for the bigger outlets, for a story many outlets ran, and for the stock\u2019s move that day. It is squared, so a real event on a small holding beats filler on a big one; the holding\u2019s share of your portfolio counts to the 0.7 power, so on an even match the bigger holding wins by a long shot. Newer counts more, halving every two and a half days.',
      'Funds that hold the whole market are left out (their news is the market\u2019s). After two stories on one stock, the next ones move down the list, so one name doesn\u2019t fill the page; pick a stock above the list to see all of its stories.'],
    'Weekly Review': [
      'One week, Monday to Friday, from the close before its Monday. Your return chains each day\u2019s change in net worth after money put in or taken out, so a deposit isn\u2019t a gain; it is set against the S&P 500 (VOO) and the Nasdaq-100 (QQQM) over the same closes, and against M2 at its last 12 months\u2019 pace. With leverage, your weeks swing wider than either index both ways.',
      'On Monday at 9:45 (Eastern) the alert sums up the week just ended, with the options menu for Friday in the same message when you sell options.'],
    'What moved it': [
      'Each holding\u2019s part of the week: its value at the end, less its value at the start, plus what selling it brought in, less what buying it cost, plus its dividends. Shares sent in or out count at that day\u2019s price. Options, interest, cash and rounding are the last line.'],
    'Basis Advising': [
      'Your report card, your returns and risk against VOO, QQQM and M2, and what you hold, with (once you turn the reads on in Data and Settings) common-sense takes on the accounts you linked, said plainly: how they did against the same money in an index fund or a hypothetical M2 fund (and, with 120 or more matched days, your market beta over the same period), how much leverage and how big a single bet you carry, holdings Stock Analysis grades D or F, cash sitting while a loan costs interest, and what Bitcoin would have done in your mix.',
      'Basis doesn\u2019t know your goals, your job, your taxes or when you need the money, which is most of what a real adviser asks about. Treat a take as a second look, not an instruction. Worth acting on means the numbers are far from common sense (trailing the index, losing ground to M2, a margin call within an ordinary fall); Watch means worth a look; Going well means just that.'],
    'Same money, somewhere else': [
      'What your money would have made somewhere else: what you had at the start, and every dollar you put in after, grown at the S&P 500\u2019s (VOO), the Nasdaq-100\u2019s (QQQM) or M2\u2019s daily pace instead of your own. Your own return is time-weighted, so money put in is never counted as a gain. Under a year of history it says so far.',
      'A missing price is not a 0% day. The total carries across it to the next price, and volatility, Sharpe, Sortino, beta, and best and worst days use only back-to-back days both sides have. When money moved on a day without a price, that comparison reads Incomplete. A day that jumps more than prices do is held flat and named under the table.',
      'M2 is the dollars in checking, savings and money market accounts. When it grows, each dollar is a smaller slice of all dollars, so an M2 fund (hypothetical: there isn\u2019t one) would only keep your slice the same: what it makes is what your money needed just to keep up. Anything over it is a real gain; anything under it means your share of all money shrank, even when the number went up.'],
    'Try a different mix': [
      'Your whole portfolio as it really went (leverage included), with a share moved into Bitcoin, the S&P 500 (VOO), the Nasdaq-100 (QQQM) or cash, put back to those shares at the start of each month. The lines are your own money each way: what you had at the start and every deposit since.',
      'A year is the yearly return over the range; worst fall is the deepest drop from a high; swings is volatility, how much it moves in a typical year. Bitcoin prices start in 2021 in Basis, so a mix with Bitcoin starts there too. Past returns, not a forecast.'],
    'Ways to pay less': [
      'Every move Basis can see that would make your tax smaller, each priced by working your return again with it done, at your own rates. Moves marked this year have a deadline: sales have to trade by December 31, IRA money is due by the April filing deadline. Could save this year counts the losses, the IRA (or the Saver\u2019s Credit) and a business plan done together, so nothing is counted twice. Moves for next year show what this year cost done the other way.',
      'Every number depends on the settings: with no income entered, Basis assumes your investing is all the income you have.'],
    'Take losses': [
      'A holding worth less than it cost is a loss on paper. Sold, it offsets your gains, and up to $\u20603,000 of other income ($\u20601,500 married filing separately); what is left carries into next year. The list runs in the order to sell: coins first, then holdings with no wash sale risk, then the rest, biggest first, with a running total. Once this year\u2019s gains are wiped out and the $\u20603,000 is used, more losses save nothing this year and carry forward.',
      'Only the lots at a loss are listed, so tell your broker which lots to sell (specific lots); left alone it sells the oldest first. Buying the same stock or fund back within 30 days, in any account, makes it a wash sale and the loss waits; bought in an IRA, it is gone. Coins are not stock or securities, so the wash sale rule does not reach them: sell and buy back the same day. A holding marked every share also frees losses this year\u2019s wash sales held back in its cost, once every share is sold.'],
    'Gains at 0%': [
      'Long-term gains and qualified dividends are taxed at 0% while your taxable income stays under $\u206049,450 ($\u206098,900 joint) in 2026. If your income leaves room, sell long-term winners up to that room and buy them straight back: the gain is taxed at nothing, and the higher cost means less tax when you sell for real. The wash sale rule only stops losses, so buying back right away is fine.',
      'Basis takes the lots with the most gain for each dollar sold first, and stops before the gains would use up a loss you could carry forward. Your state may still tax the gain, and a higher income can change aid or credits tied to it.'],
    'Traditional IRA': [
      'Money put in a traditional IRA for a year, by the April filing deadline, comes off that year\u2019s income; it grows untaxed and is taxed as income when taken out in retirement. A Roth works the other way: no deduction now, nothing owed when it comes out. Both together are capped at $\u20607,500 for 2026 ($\u20607,000 for 2025), and never more than your wages and business profit.',
      'Covered by a retirement plan at work, the deduction shrinks between $\u206081,000 and $\u206091,000 of income in 2026 (single; $\u2060129,000 to $\u2060149,000 joint). With a low top rate today the Roth usually wins; with a high one, the traditional IRA.'],
    'Saver\u2019s Credit': ['A credit of 50%, 20% or 10% on up to $\u20602,000 a person put in an IRA (Roth included) or a 401(k), for incomes up to $\u206040,250 single, $\u206060,375 head of household or $\u206080,500 joint in 2026. It only cuts tax you owe, and it is not for anyone under 18, a full-time student or someone claimed as a dependent.'],
    'Business retirement plan': ['Self-employed profit can go into a retirement plan before tax. A SEP IRA takes up to 20% of net profit after half the self-employment tax, and can be opened and funded until your filing deadline, extensions included. A solo 401(k) takes the same 20% plus your own deferral of up to $\u206024,500 (2026), so it holds more at lower profits; it has to exist by December 31 for that year\u2019s deferrals, except a first plan for a business with no employees, which can be set up until the April deadline. Both top out at $\u206072,000 for 2026.'],
    'Extra IRA money': ['IRA contributions can\u2019t pass the year\u2019s limit, your wages and business profit, or for a Roth, the income limit ($\u2060153,000 to $\u2060168,000 single in 2026). Money over is taxed 6% for every year it stays in. Taken out with what it earned before the filing deadline (October with an extension), the 6% never applies.'],
    'Where to sell options': ['Gains in a Roth IRA are never taxed, so the trades that make the most short-term profit (selling options, high-yield and option-income funds) save the most there. Losses work the other way: in a Roth they don\u2019t count, so a stock that might be sold at a loss is better kept in a taxable account.'],
    'Index options': ['Options on a broad index (SPX, XSP, NDX, XND, RUT, VIX) are Section 1256 contracts: 60% of the gain or loss is long-term and 40% short-term, however long they were held. Options on ETFs like QQQ or SPY are taxed like stock options: short-term when held a year or less. Index options settle in cash (no shares change hands), are European style (no early assignment), and open ones are counted at their December 31 price.'],
    'Trader tax status': ['The tax law treats a trader, whose trading is a business (frequent, regular, all year, short holds), differently from an investor. A trader can deduct trading expenses and can elect mark-to-market (section 475(f)): every position counts as sold at its year-end price, gains and losses are ordinary, and the wash sale rule and the $\u20603,000 loss limit stop applying; long-term rates go too. The election for a year has to be made by the April 15 deadline of the year before, and undoing it later takes a filing too. Have a tax professional look first.'],
    'Wait for long-term': ['Shares held a year or less are taxed at your ordinary rate when sold; after a year and a day the gain is long-term, at 0%, 15% or 20%. These lots turn long-term within 60 days: selling after that date saves the difference shown.'],
    'Dividends, qualified or not': ['Qualified dividends use long-term capital gains rates. For eligible payers, each lot needs more than 60 days in the 121 days starting 60 days before the ex-date. The longer preferred stock rule uses more than 90 days in 181. The sale day counts and the purchase day does not. Open shares can still qualify. If the ex-date is unknown, the previous estimate stays in place. Check your 1099-DIV and mark a stock here to override.'],
    'Paying during the year': ['The yearly federal payment target usually starts at 90% of this year’s tax. Last year’s tax may give a lower target. Estimated payments also have due dates through the year. A late payment can leave a penalty for an earlier period.'],
    'Closed contracts by month': ['Profit or loss of every contract that closed in each month, by the day it closed: expired, bought back, sold or assigned. Hover a bar for the selling and buying parts.'],
    'How sold contracts ended': ['Every contract you sold, by how it ended. Expired worthless kept the whole premium. Bought back is the premium less what closing it cost. Assigned is the premium only.'],
    'By kind': ['Calls sold are covered calls, puts sold are cash-secured puts, and bought is every contract you bought and later sold, let expire or exercised.'],
    'Options by stock': ['Closed contracts for each stock: what selling made, what buying made, and the two together. Click a row for the stock.'],
    'Options sold': ['Premium from contracts you sold, by the month each one closed: the whole premium when it expired, less the cost when you bought it back. Contracts you bought are left out.'],
    'Euphoria score': [
      'The mirror of the Doom score: how much greed is pushing prices up, 0 to 100, scored the same way for every trading day since 2010. Greed 40% (CNN Fear & Greed, a low VIX, a low VIX against its 3-month version, a low put/call ratio, a tight junk bond spread), Price heat 30% (S&P 500 and Nasdaq-100 over their 200-day averages, the S&P 500’s one-year return, new 52-week highs in the last month), Valuation 15% (P/E over its 10-year median) and Crypto 15% (Crypto Fear & Greed, Bitcoin over its 200-day average). Each day is ranked only against the days before it, back to 1990.',
      'What to do with it: high euphoria is the time to stop adding leverage, let the margin buffer grow and build cash for the next doom cycle. Not to sell everything: high readings have not reliably come before falls, and markets often keep rising for months after one. A great run is not proof of genius, and it can still reverse.'],
    'Today against past tops': ['Today’s score and its groups next to the hottest day before the market tops of January 2018, February 2020, January 2022 and February 2025. It shows which kind of greed today has and how it compares with tops that did turn. These bars rank every day against one fixed set, the trading days of 2010 to the end of last year, so they line up side by side; cycles and eras never use it.'],
    'Euphoria cycle': [
      'A euphoria cycle starts the day the score closes at 70 or higher, peaks at its highest close, and ends after 10 trading days in a row under 50. One that peaks at 80 or higher is an era of euphoria. The start is known at the time; the peak only later.',
      'How to use it for selling: while a cycle is on, trim leverage in steps into strength instead of trying to call the exact top, and move what you free up to cash or margin room. That is the money the next doom cycle is for.'],
    'Euphoria score over time': ['The euphoria and doom scores every trading day, with your own highs marked. The shaded band is 80 and up; the dashed line is today’s level.'],
    'Your highs, and what the market looked like': ['Every high of your own time-weighted return that was followed by a fall of 15% or more, with the euphoria score then (and the highest in the month before), what ran hottest, how much you rose in the 3 months before, your leverage, how far you fell and how long it took to get back. These are your own tells for when to rein in.'],
    'Every euphoria cycle since 2010': ['The dates, highest score and strongest readings in each cycle. The current peak can still change.'],
    'What followed each level': ['The first day the score reached each level after 40 trading days below it, and the S&P 500 from the next close: its deepest fall within six months, and where it was a year later with dividends. When two of those windows overlap, only the first is counted. The last row is the same measure for every trading day since 2010: a level says something only where it differs from that row. Past results only.'],
    'Every reading, today against past tops': ['Each of the fourteen readings today and on each past top, with its 0 to 100 greed score, so you can see which part of today’s greed is high.'],
    'Stock Analysis': [
      'Type any ticker Yahoo knows: a stock, a fund, or a coin like BTC-USD. Basis pulls its prices since 2009, its financials, analyst estimates and news, and reads it with the same yardsticks as the rest of the app: VOO, the M2 money supply, and the Doom and Euphoria cycles.',
      'Your holdings, your watch list and the tickers you looked up lately are graded in the background and listed here. These are yardsticks, not advice; every number shows how it was worked out.'],
    'Graded stocks': ['Each stock’s overall grade (the average of its grades, as a GPA from 0 to 4), its doom-era value and euphoria target, forward P/E, and its yearly return against VOO and M2. A stock with fewer than 5 of the 10 checks has thin evidence and no letter. Click a column to sort; click a row for the full analysis.'],
    'Basis grade': [
      'Ten checks, A to F, each with a fixed rule (hover a grade to see it): return vs VOO and vs M2, forward P/E, growth for the price (PEG), value against its own past, price against its doom-era value, room to its euphoria target, expected growth, the analysts, and insiders.',
      'A check only counts when the data for it is there: a fund has no forward P/E, a coin has no analysts. The overall letter is their average, the way Basis Advising grades your portfolio, and it needs at least 5 of the 10. With fewer the page says thin evidence, and Basis Advising treats the stock as ungraded.'],
    'Doom to euphoria': [
      'Its recent high is measured the way each era is: its highest close since three months before the doom cycle that is on began (the last three months when none is on).',
      'Doom-era value: what it would cost if it fell the way it has in past eras of doom (doom cycles that peaked at 80 or higher). The average of the readings with enough eras behind them: its recent high less its median fall in those eras (3 or more), and its median P/E at those lows times its earnings now (2 or more; price/sales and its sales now when it has no earnings). While an era is on, the lower of that value and its lowest close since its high shows beside it; that one is never graded.',
      'Euphoria target: what it would cost in the next euphoric market. The same average of its recent high moved by where it usually peaked in the euphoria after an era (against its high before that era), and its median P/E at its highs in euphoria cycles times its earnings now. Only finished euphoria cycles count, and only those that began after an era’s low and before the next era of doom; a climb still under way is left out. Both use earnings now: the old P/Es are on reported earnings, so they are not put on analysts’ forward estimates.',
      'Yahoo keeps about four years of earnings, so the P/E readings only reach recent eras; the price readings go back to 2010. A P/E over 300 or a price/sales over 100 is left out, and that reading is not used at all when a third or more of its values are that high (a company valued on something else). Each reading shows its middle value, its lowest to highest, and how many eras are behind it; one with too few is shown and left out. Past earnings count from 40 days after the period they cover, an estimate of when they were reported, so the old P/Es describe the past and are not a tested record.'],
    'Stock price and eras': ['Daily closes with every doom cycle (orange) and euphoria cycle (green, darker for an era) shaded, and the doom-era value and euphoria target as dashed lines when they fit the chart. vs VOO and M2 shows the growth of the same money in the stock with dividends, in VOO with dividends, and in the M2 money supply.'],
    'Stock against VOO and M2': ['Return with dividends over each period against VOO and against the growth of the M2 money supply over the same days. Three years and longer are per year. Beating M2 keeps you ahead of new money; under it you lose ground even when the return is positive.'],
    'Stock valuation': ['Forward P/E is the price over next fiscal year’s expected earnings (the analysts’ average). PEG divides it by next year’s expected growth in percent. Against its last 3 years compares the P/E now with its median at each month end, on the twelve-month earnings of that time. All from Yahoo.'],
    'Stock in eras of doom': ['Each era of doom since 2010, and the cycle on now: how far it fell from its high before the era (its highest close in the three months before the cycle began, up to the doom peak) to its lowest close before the cycle ended; the S&P 500 measured the same way; its P/E (or price/sales) at that low on the earnings of the time; where it was a year later; and its highest close in the finished euphoria cycles that began after that low and before the next era, against its old high and against the low.'],
    'Stock in euphoria cycles': ['Each euphoria cycle since 2010 (score 70 or higher): its highest close in the cycle, its P/E (or price/sales) there, how far it fell from that high by the end of the next era of doom, and the price now against that high.'],
    'Stock by year': ['Yahoo’s reported fiscal years, plus the latest four quarters added up. Margins are each line over revenue; shares are the diluted average for the period.'],
    'Stock health': ['Growth, margins, cash and debt from Yahoo’s latest figures. Shares outstanding over the last year shows dilution: new shares make each one a smaller piece of the company.'],
    'Stock analysts': ['Yahoo’s analyst consensus (1 strong buy to 5 sell), price targets, the share rating it a buy now and three months ago, rating changes in the last 90 days, how next year’s earnings estimate moved, and the last four quarters’ earnings against what was expected.'],
    'Stock risk': ['Beta is how much it moved for each 1% move of the S&P 500 over the last year of daily closes (Yahoo’s own beta uses five years of months). Volatility is the yearly spread of daily moves. Margin it needs is your broker’s rate where you entered one, else the estimate the Margin page uses.'],
    'Insiders': ['The company’s officers, directors and largest owners, from their SEC Form 4 filings via Yahoo. Only trades on the open market are shown; grants and option exercises are left out. The grade is a B when they bought with their own money in the last 6 months; it is left out when they didn’t.'],
    'Wealth rank': ['Where your account balance ranks among SnapTrade’s users, from SnapTrade’s own percentile figure. SnapTrade works it out once a month; Basis keeps each reading.'],
  };
  function helpIcon(key) {
    return HELP[key] ? h('button', { type: 'button', class: 'qhelp', 'data-help': key, 'aria-label': 'How this works', 'aria-expanded': 'false' }, '?') : null;
  }
  function ht(title, key, attrs) { return h('h2', attrs || {}, title, helpIcon(key || title)); }
  const qtip = h('div', { class: 'qtip', id: 'qtip', role: 'tooltip', hidden: true });
  document.body.append(qtip);
  let qFor = null, qPinned = false, qTimer = 0;
  function qShow(btn, pin) {
    clearTimeout(qTimer);
    const paras = btn._tip ? btn._tip() : btn.dataset.hint ? [btn.dataset.hint] : HELP[btn.dataset.help];
    if (!paras) return;
    if (qFor && qFor !== btn) qFor.setAttribute('aria-expanded', 'false');
    qFor = btn; qPinned = !!pin;
    fill(qtip, ...paras.map((t) => (t.nodeType ? t : h('p', { text: t }))));
    qtip.hidden = false;
    if (!btn.dataset.hint) btn.setAttribute('aria-expanded', 'true');
    btn.setAttribute('aria-describedby', 'qtip');
    const r = btn.getBoundingClientRect(), w = Math.min(btn._tip ? 330 : 380, window.innerWidth - 24);
    qtip.style.width = w + 'px';
    qtip.style.left = Math.max(12, Math.min(r.left - 14, window.innerWidth - w - 12)) + 'px';
    const tall = qtip.offsetHeight, below = r.bottom + 8;
    const top = below + tall > window.innerHeight - 8 && r.top - 8 - tall > 8 ? r.top - 8 - tall : below;
    qtip.style.top = Math.max(8, Math.min(top, window.innerHeight - tall - 8)) + 'px';
  }
  function qClose() {
    clearTimeout(qTimer);
    if (qFor) { if (!qFor.dataset.hint) qFor.setAttribute('aria-expanded', 'false'); qFor.removeAttribute('aria-describedby'); }
    qFor = null; qPinned = false; qtip.hidden = true;
  }
  const HOVERS = window.matchMedia && window.matchMedia('(hover: hover)').matches;   // a mouse: choices explain themselves on hover
  document.addEventListener('mouseover', (e) => {
    const b = e.target.closest ? e.target.closest(HOVERS ? '[data-help],[data-hint]' : '[data-help]') : null;
    if (b) { if (b !== qFor) qShow(b, false); else clearTimeout(qTimer); return; }
    if (e.target.closest && e.target.closest('.qtip')) { clearTimeout(qTimer); return; }
    if (qFor && !qPinned) { clearTimeout(qTimer); qTimer = setTimeout(qClose, 160); }
  });
  document.addEventListener('click', (e) => {
    const b = e.target.closest ? e.target.closest('[data-help]') : null;
    if (b) { e.preventDefault(); e.stopPropagation(); if (b === qFor && qPinned) qClose(); else qShow(b, true); return; }
    if (qFor && !(e.target.closest && e.target.closest('.qtip'))) qClose();
  }, true);
  document.addEventListener('focusin', (e) => { if (e.target.dataset && e.target.dataset.help && e.target !== qFor) qShow(e.target, false); });
  document.addEventListener('focusout', (e) => { if (e.target === qFor && !qPinned) qClose(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && qFor) { const b = qFor; qClose(); b.focus(); } });
  window.addEventListener('scroll', () => {
    if (!qFor) return;
    const r = qFor.getBoundingClientRect();
    if (!qFor.isConnected || r.bottom < 0 || r.top > window.innerHeight) qClose(); else qShow(qFor, qPinned);
  }, { passive: true, capture: true });
  window.addEventListener('resize', () => { if (qFor) qClose(); });
  function sparkline(values, color) {
    const vals = values.filter(isNum);
    const svg = s('svg', { viewBox: '0 0 120 32', class: 'spark', preserveAspectRatio: 'none', 'aria-hidden': 'true' });
    if (vals.length < 2) return svg;
    const lo = Math.min(...vals), hi = Math.max(...vals), n = values.length;
    let d = '', pen = false;
    values.forEach((v, i) => { if (!isNum(v)) { pen = false; return; } d += (pen ? 'L' : 'M') + ((i / (n - 1)) * 120).toFixed(1) + ' ' + (30 - ((v - lo) / (hi - lo || 1)) * 28).toFixed(1); pen = true; });
    svg.append(s('path', { d, fill: 'none', stroke: color, 'stroke-width': 1.5, 'vector-effect': 'non-scaling-stroke', 'stroke-linejoin': 'round' }));
    return svg;
  }
  // diverging color: red below zero, green above, a neutral gray at zero
  function heatColor(p, span) {
    const t = Math.max(-1, Math.min(1, (p || 0) / span));
    const mix = (a, b, k) => a.map((x, i) => Math.round(x + (b[i] - x) * k));
    const mid = [42, 42, 72], up = [24, 150, 98], dn = [190, 58, 78];
    const c = t >= 0 ? mix(mid, up, Math.sqrt(t)) : mix(mid, dn, Math.sqrt(-t));
    return `rgb(${c[0]},${c[1]},${c[2]})`;
  }
  function squarify(items, x, y, w, hgt) {
    // items sorted by value desc; returns rects {item,x,y,w,h}
    const out = [], total = items.reduce((a, b) => a + b.v, 0);
    if (!total) return out;
    let rest = items.map((it) => ({ ...it, a: (it.v / total) * w * hgt }));
    const worst = (row, len) => { const sum = row.reduce((a, b) => a + b.a, 0), mx = Math.max(...row.map((r) => r.a)), mn = Math.min(...row.map((r) => r.a)); return Math.max((len * len * mx) / (sum * sum), (sum * sum) / (len * len * mn)); };
    while (rest.length) {
      const len = Math.min(w, hgt); let row = [rest[0]], i = 1;
      while (i < rest.length && worst([...row, rest[i]], len) <= worst(row, len)) { row.push(rest[i]); i++; }
      const sum = row.reduce((a, b) => a + b.a, 0);
      if (w >= hgt) { const cw = sum / hgt; let cy = y; for (const r of row) { const rh = r.a / cw; out.push({ item: r, x, y: cy, w: cw, h: rh }); cy += rh; } x += cw; w -= cw; }
      else { const ch = sum / w; let cx = x; for (const r of row) { const rw = r.a / ch; out.push({ item: r, x: cx, y, w: rw, h: ch }); cx += rw; } y += ch; hgt -= ch; }
      rest = rest.slice(i);
    }
    return out;
  }
  function heatmap(m) {
    const mode = ST.heatMode || 'day';
    const box = h('div', { class: 'heat' });
    const chips = h('div', { class: 'chips' }, [['day', 'Today'], ['gain', 'Total gain'], ['high', 'From high']].map(([k, l]) => h('button', { class: 'chip' + (mode === k ? ' on' : ''), text: l, onclick: () => { ST.heatMode = k; render(); } })));
    // From high: green at the all-time high, gray 20% under it, red 40% or more under
    const span = mode === 'day' ? 4 : mode === 'high' ? 20 : 60;
    const legend = h('div', { class: 'heat-legend' }, h('span', { text: mode === 'high' ? '-40%' : `-${span}%` }), h('i'), h('span', { text: mode === 'high' ? 'at high' : `+${span}%` }));
    const card2 = panel('Holdings map', ['/positions', 'All positions'], h('div', { class: 'head', style: 'margin:-4px 0 10px' }, chips, legend), box,
      h('p', { class: 'faint', style: 'font-size:12px;margin:8px 0 0', text: mode === 'high' ? 'Box size is the position’s value; color is how far the price is under its all-time high. Hover or tap a box for the high and its date.' : 'Box size is the position’s value; color is the move. Hover a box for more, including its distance from the all-time high. Other holds the smallest positions.' }));
    requestAnimationFrame(() => {
      const W = box.clientWidth || 600, H = W < 600 ? Math.round(W * 1.15) : Math.max(260, Math.min(520, Math.round(W * 0.56)));
      box.style.height = H + 'px';
      // small positions fold into one "Other" box so the map stays on a clean grid
      const all = m.positions.filter((p) => p.value > 1);
      const total = all.reduce((a, p) => a + p.value, 0) || 1;
      const minShare = Math.max(0.003, (W < 600 ? 1200 : 1700) / (W * H));   // smallest box about 41 x 41 px (35 on a phone)
      let keep = all.filter((p, i) => i < 10 || p.value / total >= minShare);
      let rest = all.filter((p) => !keep.includes(p));
      if (rest.length === 1) { keep = all; rest = []; }
      const items = keep.map((p) => ({ v: p.value, p }));
      items.sort((a, b) => b.v - a.v);
      let rects;
      if (!rest.length) rects = squarify(items, 0, 0, W, H);
      else {
        // "Other" is a small fixed box in the bottom-right corner, not sized by value. The smallest named holdings
        // fill the rest of that bottom strip, and the strip's height is solved so every named box keeps its share.
        const v = rest.reduce((a, p) => a + p.value, 0);
        const day = rest.every(dayKnown) ? rest.reduce((a, p) => a + p.value * p.change_pct, 0) / v : null;
        const gk = rest.filter((p) => isNum(p.gain_pct)), gv = gk.reduce((a, p) => a + p.value, 0);
        const ak = rest.filter((p) => isNum(p.from_ath)), av = ak.reduce((a, p) => a + p.value, 0);
        const other = { symbol: 'Other', name: `${rest.length} smaller holdings`, value: v, change_pct: day,
                        gain_pct: gv ? gk.reduce((a, p) => a + p.value * p.gain_pct, 0) / gv : null, gain: null, weight: v / total, other: rest,
                        from_ath: av ? ak.reduce((a, p) => a + p.value * p.from_ath, 0) / av : null };
        const wo = Math.max(70, Math.min(120, W * 0.11)), target = Math.max(40, Math.min(60, H * 0.1));
        const kept = items.reduce((a, it) => a + it.v, 0);
        let k = 1, hb = 0;
        for (; k < items.length; k++) {
          const share = items.slice(-k).reduce((a, it) => a + it.v, 0) / kept;
          hb = (share * W * H) / (W - wo + share * wo);
          if (hb >= target) break;
        }
        const strip = items.slice(-k), top = items.slice(0, items.length - k);
        rects = [...squarify(top, 0, 0, W, H - hb), ...squarify(strip, 0, H - hb, W - wo, hb),
                 { item: { v, p: other }, x: W - wo, y: H - hb, w: wo, h: hb }];
      }
      fill(box, ...rects.map((r) => {
        const p = r.item.p;
        const val = mode === 'day' ? (dayKnown(p) ? p.change_pct : null) : mode === 'high' ? (isNum(p.from_ath) ? p.from_ath * 100 + 20 : null) : (isNum(p.gain_pct) ? p.gain_pct * 100 : null);
        const label = val == null ? (mode === 'gain' ? 'basis ?' : mode === 'day' ? (p.stale ? 'Old' : '?') : '') : mode === 'high' ? (p.from_ath > -0.005 ? 'at high' : (p.from_ath * 100).toFixed(0) + '%')
          : `${val > 0 ? '+' : ''}${val.toFixed(mode === 'day' ? 2 : 0)}%`;
        const el = h('button', { class: 'tile-h', title: `${p.symbol} ${money(p.value, 0)}` });
        el.style.cssText = `left:${r.x}px;top:${r.y}px;width:${Math.max(0, r.w - 2)}px;height:${Math.max(0, r.h - 2)}px;background:${val == null ? '#2A2A48' : heatColor(val, span)}`;
        if (r.w > 29 && r.h > 21) {
          el.append(h('b', { text: p.symbol }));
          if (r.h > 40 && r.w > 46) el.append(h('span', { text: label }));
          if (r.h > 70 && r.w > 80) el.append(h('em', { text: money(p.value, 0) }));
          const fs = Math.max(r.w < 40 ? 9.5 : 11, Math.min(22, Math.sqrt(r.w * r.h) / 6));
          el.style.fontSize = fs + 'px';
        }
        if (p.other) {
          el.classList.add('other');
          el.style.background = '';
          el.style.fontSize = '12px';
          el.replaceChildren(h('b', { text: 'Other' }), h('span', { text: `${p.other.length} more` }), r.h > 58 ? h('em', { text: money(p.value, 0) }) : '');
          el.addEventListener('click', () => go('/positions'));
          el.addEventListener('pointermove', (ev) => showTip(ev.clientX, ev.clientY, `${p.other.length} smaller holdings`, mode === 'high'
            ? [{ label: 'Value', value: money(p.value, 0) }].concat([...p.other].filter((x) => isNum(x.from_ath)).sort((a, b) => b.from_ath - a.from_ath).slice(0, 6).map((x) => ({ label: x.symbol, value: x.from_ath > -0.005 ? 'at the high' : spct(x.from_ath, 1) })))
            : [{ label: 'Value', value: money(p.value, 0) }, { label: 'Today', value: dayKnown(p) ? spct(p.change_pct / 100, 2) : 'Incomplete', cls: tone(p.change_pct) }]
              .concat([...p.other].sort((a, b) => Math.abs(b.change_pct || 0) - Math.abs(a.change_pct || 0)).slice(0, 6)
                .map((x) => ({ label: x.symbol, value: !dayKnown(x) ? dayNote(x) : spct(x.change_pct / 100, 2), cls: dayKnown(x) ? tone(x.change_pct) : '' })))));
          el.addEventListener('pointerleave', hideTip);
          return el;
        }
        el.addEventListener('click', () => openSymbol(p.symbol));
        el.addEventListener('pointermove', (ev) => showTip(ev.clientX, ev.clientY, `${p.symbol}  ${p.name || ''}`, [
          { label: 'Value', value: money(p.value, 0) }, { label: 'Today', value: dayKnown(p) ? spct(p.change_pct / 100, 2) : dayNote(p), cls: dayKnown(p) ? tone(p.change_pct) : '' },
          { label: 'Total gain', value: isNum(p.gain) ? `${smoney(p.gain, 0)} (${spct(p.gain_pct)})` : 'basis unknown', cls: tone(p.gain) },
          { label: 'Weight', value: pct(p.weight) }, ...athRows(p)]));
        el.addEventListener('pointerleave', hideTip);
        return el;
      }));
    });
    return card2;
  }
  // distance from the all-time high: hover rows (map, Positions) and short text
  const athRows = (p) => (isNum(p.from_ath) ? [{ label: 'From all-time high', value: p.from_ath > -0.005 ? 'at the high' : spct(p.from_ath, 1) },
    { label: 'All-time high', value: `${price(p.ath)}, ${shortDate(p.ath_date)}` }] : []);
  function segbar(parts, colors) {
    const tot = parts.reduce((a, b) => a + Math.max(b.v, 0), 0) || 1;
    const bar = h('div', { class: 'segbar' }), leg = h('div', { class: 'seglegend' });
    parts.forEach((p, i) => {
      const seg = h('i'); seg.style.flex = String(Math.max(p.v, 0) / tot); seg.style.background = colors[i % colors.length];
      seg.addEventListener('pointermove', (ev) => showTip(ev.clientX, ev.clientY, p.name, [{ label: 'Value', value: money(p.v, 0) }, { label: 'Share', value: pct(p.v / tot) }]));
      seg.addEventListener('pointerleave', hideTip);
      bar.append(seg);
      const k = h('i'); k.style.background = colors[i % colors.length];
      leg.append(h('span', {}, k, `${p.name} `, h('b', { text: pct(p.v / tot, 0) })));
    });
    return h('div', {}, bar, leg);
  }
  // "By type" keeps a fixed order and color per type (checked for colorblind separation in this order)
  const TYPE_COLORS = { 'Stock': '#3987e5', 'Bitcoin & Equivalents': '#d95926', 'Crypto & Equivalents': '#199e70', 'ETF': '#9085e9', 'Option income ETF': '#c98500', 'Leveraged ETF': '#d55181', 'Preferred stock': '#008300' };
  const TYPE_ORDER = Object.keys(TYPE_COLORS);
  // sector bars: each sector keeps its color; Bitcoin and crypto match the By type bar. Every bar is labeled, so the
  // color is a second cue, never the only one
  const SECTOR_COLORS = { 'Technology': '#3987e5', 'Bitcoin & Equivalents': '#d95926', 'Crypto & Equivalents': '#199e70', 'Communication Services': '#9085e9',
    'Financial Services': '#c98500', 'Consumer Cyclical': '#d55181', 'Industrials': '#5f8fb8', 'Utilities': '#3f9a3f', 'Energy': '#e66767', 'Healthcare': '#18a5b5',
    'Consumer Defensive': '#8f9a3c', 'Basic Materials': '#b0784e', 'Real Estate': '#b06fc9' };
  const sectorColor = (x) => SECTOR_COLORS[x.name] || '#77739C';
  const ACCT_COLORS = ['#3987e5', '#d55181', '#C98500', '#199e70', '#9085e9', '#d95926', '#77739C', '#A7A3C6'];
  // returns over each period, and the same against M2: (1 + you) / (1 + M2 growth) - 1
  function periodReturns(m, benchmark = 'M2') {
    const p = m.performance, hs = m.history;
    if (!p || !p.ready) return [];
    const idx = p.index, dates = hs.dates, n = dates.length, last = Date.parse(dates[n - 1]);
    const lv = p.bench?.[benchmark]?.px;
    const at = (iso) => { let i = dates.findIndex((d) => d >= iso); if (i < 0) i = n - 1; return Math.max(0, i - (i > 0 ? 1 : 0)); };
    const back = (days) => new Date(last - days * 864e5).toISOString().slice(0, 10);
    const r = (i0) => idx[n - 1] / idx[i0] - 1;
    const vs = (i0, ret) => (lv && lv[i0] && isNum(ret) ? (1 + ret) / (lv[n - 1] / lv[i0]) - 1 : null);
    const row = (k, i0) => { const ret = r(i0); return [k, ret, vs(i0, ret)]; };
    const ext = ((m.extended || {}).move || 0) + ((m.estimated || {}).move || 0), pc = m.net_worth - m.day_change - ext;
    const today = pc ? (m.day_change + ext) / pc : null;                // since the last close, extended hours and estimates included
    const first = dates.findIndex((d) => d >= p.start);
    return [['1D', today, null], row('1W', at(back(7))), row('1M', at(back(31))), row('YTD', at(dates[n - 1].slice(0, 4) + '-01-01')), row('1Y', at(back(366))),
      ['All', p.twr, vs(Math.max(0, first), p.twr)]];
  }
  const m2Word = (v) => (!isNum(v) ? '' : v >= 0 ? `${pct(v, 1)} ahead of M2` : `${pct(-v, 1)} behind M2`);
  function accountLabel(accounts, a) {
    const same = accounts.filter((x) => x.name === a.name);
    return same.length > 1 ? `${a.name} (#${a.id})` : a.name;
  }
  function marginAccount(m, mg) {
    const accounts = m.accounts || [];
    if (mg.account_id != null) return accounts.find((a) => String(a.id) === String(mg.account_id));
    // Older data has only a name. Never guess between two accounts.
    const matches = accounts.filter((a) => a.name === mg.account);
    return matches.length === 1 ? matches[0] : undefined;
  }
  function marginName(m, mg) {
    const a = marginAccount(m, mg);
    return a ? accountLabel(m.accounts, a) : accountText(mg);
  }
  // Result rows use account_id. Position and cash breakdowns carry the local ID as id.
  function accountText(row, id = row.account_id, accounts = [...(ST.model?.accounts || []), ...(ST.model?.hidden_accounts || [])]) {
    const a = id == null ? null : accounts.find((x) => String(x.id) === String(id));
    if (a) return accountLabel(accounts, a);
    // A legacy name alone cannot tell two accounts apart.
    const name = row.account || row.name || '';
    if (id != null) return name ? `${name} (#${id})` : `Account #${id}`;
    return name && accounts.filter((x) => x.name === name).length > 1 ? `${name} (account unknown)` : name;
  }
  function accountList(row, join = ' and ') {
    if (row.account_ids?.length) return row.account_ids.map((id) => accountText({}, id)).join(join);
    if (row.account_id != null) return accountText(row);
    return (row.accounts || []).map((name) => accountText({ account: name })).join(join);
  }
  const smallestBuffer = (m) => (m.margin || []).reduce((low, mg) =>
    isNum(mg.excess) && (!low || mg.excess < low.excess) ? mg : low, null);
  function heroCard(m) {
    const p = m.performance || {}, inc = (m.income || {}).next12 || {}, margins = m.margin || [], lev = m.leverage, m2 = m.m2;
    const loan = isNum(m.loan) ? m.loan : margins.reduce((sum, x) => sum + (x.debt || 0), 0);
    const mg = margins.length === 1 ? margins[0] : null;
    const borrowing = margins.filter((x) => x.debt > 0);
    const interest = borrowing.reduce((sum, x) => sum + (x.interest_year || 0), 0);
    const extMove = ((m.extended || {}).move || 0) + ((m.estimated || {}).move || 0), est = m.estimate;
    const prevClose = m.net_worth - m.day_change - extMove;               // net worth is live; today is the session
    const dayPct = prevClose ? m.day_change / prevClose : null;
    const stat = (label, value, cls, sub, title) => h('div', { class: 'hstat', title: title || null }, h('div', { class: 'label', text: label }), h('div', { class: 'v ' + (cls || ''), text: value }), sub ? h('div', { class: 'sub2' }, sub) : null);
    const benchmark = comparison(), per = periodReturns(m, benchmark);
    const compare = benchmark !== 'off' && p.bench?.[benchmark]?.px;
    const m2b = p.bench && p.bench.M2, behind = m2b ? p.final - m2b.final : null;
    const gainPct = p.net_in ? p.gain / p.net_in : null;
    const loanSub = margins.length > 1 ? (borrowing.some((x) => !isNum(x.interest_year))
      ? 'Some loan rates are missing' : `${money(-interest / 12, 0)} a month across all loans`) : mg && mg.rate ? [`${pct(mg.rate, 2)} a year`, CENSOR ? '' : `, ${money(-mg.interest_year / 12, 0)} a month`,
      isNum(mg.vs_m2) ? h('span', { class: mg.vs_m2 <= 0 ? 'up' : 'down', text: `. ${Math.abs(mg.vs_m2 * 100).toFixed(2)} pts ${mg.vs_m2 <= 0 ? 'under' : 'over'} M2` }) : null] : '';
    return h('div', { class: 'card hero2' },
      h('div', { class: 'hmain' }, h('div', { class: 'hnum' }, h('div', { class: 'label' }, 'Net worth', helpIcon('Net worth')), h('div', { class: 'big', text: money(m.net_worth, 0) }),
        h('div', { class: 'hdelta' }, h('span', { class: 'pill ' + tone(m.day_change), text: `${spct(dayPct, 2)} today` }),
          CENSOR ? null : h('span', { class: 'delta ' + tone(m.day_change), text: smoney(m.day_change, 0) })),
        m.extended && Math.abs(m.extended.move) >= 1 ? h('div', { class: 'delta ' + tone(m.extended.move), style: 'font-size:13px;margin-top:6px', text: `${chgText(m.extended.move, m.extended.move / (m.net_worth - extMove))} ${m.extended.session === 'pre' ? 'pre-market' : 'after hours'}` }) : null,
        est && Math.abs(est.move) >= 1 ? h('div', { class: 'delta est-line ' + tone(est.move) }, `${chgText(est.move, est.move / (m.net_worth - est.move))} ${est.kind === 'partial' ? 'partial estimate' : 'estimate'}`, helpIcon('Estimated prices')) : null),
        !per.length ? null : h('div', { class: 'ptable' },
          h('span', {}), ...per.map(([k]) => h('em', { text: k })),
          h('span', { class: 'pl', text: 'Return' }), ...per.map(([, v]) => h('b', { class: tone(v), text: spct(v, 1) })),
          compare ? h('span', { class: 'pl', text: 'vs ' + benchmark, title: 'Your return relative to ' + benchmark + ' over the same days' }) : null,
          ...(compare ? per.map(([k, , v]) => h('b', { class: tone(v), text: k === '1D' || (benchmark === 'M2' && k === '1W') || !isNum(v) ? '' : spct(v, 1) })) : []))),
      h('div', { class: 'hstats', style: '--hs-n:' + (m.margin_on ? (lev ? 5 : 4) : 3) },
        stat('Gain since ' + (p.start ? shortDate(p.start) : '-'), CENSOR ? spct(gainPct, 1) : smoney(p.gain, 0), tone(p.gain),
          p.ready ? [CENSOR ? 'on the money you put in' : `${money(p.net_in, 0)} put in`, isNum(behind) ? h('span', { class: tone(behind), text: CENSOR ? `. ${m2Word(p.final / m2b.final - 1)}` : `. ${money(Math.abs(behind), 0)} ${behind >= 0 ? 'ahead of' : 'behind'} M2` }) : null] : '',
          m2b ? 'M2: the same deposits growing with the money supply' : null),
        stat('Assets', money(isNum(m.assets) ? m.assets : m.invested, 0), '', `${m.positions.length} holdings, ${openAccounts(m).length} accounts` + (m.margin_on ? ', before the loan' : '')),
        !m.margin_on ? null : stat('Margin loan', money(-loan, 0), loan ? 'down' : '', loanSub,
          m2 && mg && mg.rate ? `M2 grew ${pct(m2.yoy, 2)} in the last 12 months. A loan that costs less than that is cheaper than new money.` : null),
        lev ? stat('Leverage', lev.margin.toFixed(2) + 'x', lev.margin >= 3 ? 'down' : lev.margin >= 2 ? 'warn' : '',
          [CENSOR ? 'holdings over your own money, margin account' : `${money(lev.held, 0)} held on ${money(lev.equity, 0)} of your own`, isNum(lev.taxable) ? `. ${lev.taxable.toFixed(2)}x across taxable accounts` : ''],
          'Holdings divided by your own money in the margin account. Retirement accounts are left out: they are not collateral.') : null,
        stat('Income, next 12 months', smoney(inc.net, 0), tone(inc.net), CENSOR ? 'dividends and options, less interest' : `dividends ${money(inc.dividends, 0)}, options ${smoney(inc.options_pace, 0)}, interest ${money(inc.interest, 0)}`)));
  }
  function marginCard(m) {
    const mg = smallestBuffer(m);
    if (!mg) return null;
    const account = marginAccount(m, mg), buffer = mg.excess, reqv = mg.requirement;
    const total = Math.max(reqv + Math.max(buffer, 0), 1);
    const bar = h('div', { class: 'gauge' }), used = h('i', { class: 'req' }), free = h('i', { class: 'buf ' + (buffer < 0 ? 'neg' : buffer / total < 0.1 ? 'thin' : '') });
    used.style.flex = String(reqv / total); free.style.flex = String(Math.max(buffer, 0) / total || 0.002);
    bar.append(used, free);
    const kv = (a, v, cls) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', { class: cls || '', text: v }));
    return panel('Margin buffer', ['/risk', 'Details'],
      h('div', { class: 'dim', text: marginName(m, mg) + (m.margin.length > 1 ? ' · smallest buffer' : '') }),
      h('div', { class: 'mid ' + (buffer < 0 ? 'down' : buffer / total < 0.1 ? 'warn' : 'up'), text: `${money(buffer, 0)}` },
        h('span', { class: 'dim', style: 'font-size:14px;margin-left:8px', text: pct(buffer / total, 1) })),
      h('div', { class: 'faint', style: 'font-size:12px;margin:-2px 0 8px', text: priceFeed(m).partial ? priceFeed(m).text : m.estimate ? 'Estimate at estimated prices (markets closed)' : 'Estimate at live prices' }),
      bar,
      h('div', { style: 'margin-top:10px' },
        kv('Maintenance', money(reqv, 0)),
        kv('Margin loan', money(mg.debt, 0)),
        kv('A call after a drop of', isNum(mg.drop_to_call) ? pct(mg.drop_to_call, 1) : 'no call', isNum(mg.drop_to_call) && mg.drop_to_call < 0.05 ? 'down' : ''),
        mg.crypto ? kv('Crypto, not counted', money(mg.crypto, 0)) : null,
        ...(m.transit || []).filter((t) => t.status === 'in transit' && account && t.to === account.id).map((t) => kv('On the way in, not counted yet', money(t.value, 0))),
        mg.interest_year ? kv(`Interest at ${pct(mg.rate, 2)}`, money(-mg.interest_year, 0) + ' a year') : null,
        isNum(mg.vs_m2) ? kv(`Loan rate vs M2 (${pct(mg.m2_yoy, 2)})`, `${Math.abs(mg.vs_m2 * 100).toFixed(2)} pts ${mg.vs_m2 <= 0 ? 'under' : 'over'}`, mg.vs_m2 <= 0 ? 'up' : 'down') : null,
        isNum(mg.leverage) ? kv('Leverage', mg.leverage.toFixed(2) + 'x') : null),
      mg.crypto ? h('p', { class: 'note', text: `Crypto carries no margin. Selling it pays down the loan, so every ${price(1000, 0)} sold adds ${price(1000, 0)} to the buffer (enough for about ${price(4000, 0)} of stock at 25%).` }) : null);
  }
  function openAccounts(m) { return m.accounts.filter((a) => (a.rows || a.equity) && !a.closed); }
  function accountsCard(m) {
    const hs = m.history;
    const rows = openAccounts(m).sort((a, b) => b.equity - a.equity);
    const moving = (m.transit || []).filter((t) => t.status === 'in transit' && t.value > 0.5);
    const pend = m.accounts.filter((a) => (a.pending || []).length), off = m.hidden_accounts || [];
    const pendTxt = pend.map((a) => `${accountLabel(m.accounts, a)} ${a.pending.slice(0, 5).map((x) => `${x.qty > 0 ? '+' : ''}${qty(x.qty)} ${x.symbol.replace('-USD', '')}`).join(', ')}${a.pending.length > 5 ? ` and ${a.pending.length - 5} more` : ''}`).join('; ');
    return panel('Accounts', ['/settings?view=accounts', 'Manage'], h('div', { class: 'rows' }, rows.map((a, i) => {
      const ser = (hs.accounts || []).find((x) => x.account_id === a.id);
      const vals = ser ? ser.value.slice(-90) : [];
      return h('div', { class: 'row acct' }, h('div', { class: 'l' }, h('div', { class: 'aname', text: accountLabel(m.accounts, a) }), h('div', { class: 'faint', style: 'font-size:12px', text: a.value_note ? 'total only' : a.is_margin && a.cash < 0 ? `loan ${money(-a.cash, 0)}` : `cash ${money(a.cash, 0)}` })),
        sparkline(vals, ACCT_COLORS[i % ACCT_COLORS.length]),
        h('div', { class: 'r' }, h('div', { text: money(a.equity, 0) }), h('div', { class: tone(a.day_change), style: 'font-size:12.5px', text: smoney(a.day_change, 0) })));
    }), moving.map((t) => h('div', { class: 'row acct' }, h('div', { class: 'l' }, h('div', { class: 'aname', text: `On the way to ${accountText({ account: t.to_name }, t.to)}` }), h('div', { class: 'faint', style: 'font-size:12px', text: `from ${accountText({ account: t.from_name }, t.from)}, since ${shortDate(t.start)}${t.expected ? `, expected ${shortDate(t.expected)}` : ''}` })),
      h('span', {}), h('div', { class: 'r' }, h('div', { text: money(t.value, 0) }), h('div', { class: 'faint', style: 'font-size:12.5px', text: 'in transit' }))))),
    h('div', { style: 'margin-top:12px' }, segbar(rows.map((a) => ({ name: accountLabel(m.accounts, a), v: a.equity })), ACCT_COLORS)),
    pend.length ? h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: `Taken from the brokers’ positions until the activity rows catch up (they arrive about a day later): ${pendTxt}.` }) : null,
    off.length ? h('p', { class: 'acoff', style: 'margin:12px 0 0' }, `Switched off, not counted anywhere: ${off.map((a) => accountLabel([...m.accounts, ...off], a)).join(', ')}. `, h('a', { href: '/settings?view=accounts', text: 'Change in Data and Settings' })) : null);
  }
  function moversCard(m) {
    const movers = [...m.positions].sort((a, b) => Math.abs(b.day_change) - Math.abs(a.day_change)).slice(0, 7);
    return panel('Biggest moves today', null, h('div', { class: 'rows' }, movers.map((x) => h('div', { class: 'row click', onclick: () => openSymbol(x.symbol) },
      h('div', { class: 'l' }, h('div', { class: 'sym', text: x.symbol }), h('div', { class: 'name', text: x.name })),
      h('div', { class: 'r' }, !dayKnown(x) ? h('small', { class: 'warn', text: dayNote(x) }) :
        [h('div', { class: tone(x.day_change), text: smoney(x.day_change, 0) }), fsub(spct(x.change_pct / 100, 2))])))));
  }
  function comingCard(m) {
    const today = m.today, limit = new Date(Date.parse(today) + 21 * 864e5);
    const end = limit.toISOString().slice(0, 10), ev = [];
    for (const u of (m.income.upcoming || [])) if (u.pay >= today && u.pay <= end) ev.push({ d: u.pay, what: `${u.symbol} dividend`, v: money(u.amount), tag: u.declared ? '' : 'estimate' });
    for (const p of m.positions) if (p.earnings && p.earnings >= today && p.earnings <= end) ev.push({ d: p.earnings, what: `${p.symbol} earnings`, v: '', tag: '' });
    const exp = {};
    for (const o of (m.options.open || [])) if (o.status === 'open' && o.expiry >= today && o.expiry <= end) (exp[o.expiry] = exp[o.expiry] || []).push(`${o.underlying} ${o.strike}${o.right}`);
    for (const [d, list] of Object.entries(exp)) ev.push({ d, what: `Options expire: ${list.join(', ')}`, v: '', tag: '' });
    for (const x of (m.macro || [])) if (x.d <= end) ev.push({ d: x.d, what: 'Fed rate decision', v: '', tag: '' });
    ev.sort((a, b) => (a.d < b.d ? -1 : 1));
    return panel('Coming up', null, ev.length ? h('div', { class: 'rows' }, ev.slice(0, 12).map((e) => h('div', { class: 'row' },
      h('div', { class: 'l' }, h('div', { class: 'faint mono', style: 'font-size:12px', text: new Date(e.d + 'T12:00:00').toLocaleDateString([], { weekday: 'short', month: 'numeric', day: 'numeric' }) }), h('div', { style: 'font-size:13.5px', text: e.what })),
      h('div', { class: 'r' }, e.v ? h('div', { text: e.v }) : null, e.tag ? h('span', { class: 'tag est', text: e.tag }) : null)))) : h('p', { class: 'dim', text: 'Nothing in the next three weeks.' }));
  }
  function receivedCard(m) {
    const subs = { dividend: '', dividend_in_lieu: 'paid while lent out', return_of_capital: 'return of capital' };
    const rows = (m.income.received_rows || []).filter((r) => r.sub in subs && r.date <= m.today);
    const year = m.today.slice(0, 4);
    const shortAcct = (a) => (a || '').replace('Robinhood ', 'RH ').replace('Fidelity ', 'Fid ');
    return panel('Recent dividends', ['/income', 'All income'],
      h('div', { class: 'feed-tot' }, h('span', {}, h('div', { class: 'label', text: 'Last 30 days' }), h('div', { class: 'up', text: money(m.income.received_30d) })),
        h('span', {}, h('div', { class: 'label', text: `In ${year}` }), h('div', { class: 'up', text: money(m.income.received_ytd) }))),
      rows.length ? h('div', { class: 'rows' }, rows.slice(0, 12).map((r) => h('div', { class: 'row' },
        h('div', { class: 'l' }, h('div', {}, h('span', { class: 'sym', text: r.symbol || 'Cash' }), h('span', { class: 'faint', style: 'font-size:12px;margin-left:8px', text: shortAcct(accountText(r)) })),
          h('div', { class: 'faint mono', style: 'font-size:12px', text: new Date(r.date + 'T12:00:00').toLocaleDateString([], { month: 'short', day: 'numeric' }) + (subs[r.sub] ? `  \u00b7  ${subs[r.sub]}` : '') })),
        h('div', { class: 'r up', text: '+' + money(r.amount) })))) : h('p', { class: 'dim', text: 'No dividends yet.' }));
  }

  function incomeCard(m) {
    const inc = m.income, n = inc.next12 || {}, years = (inc.by_year || []).filter((b) => b.year >= +m.today.slice(0, 4) - 2);
    const box = h('div', { class: 'chart' });
    const part = (label, v, cls) => h('div', { class: 'ipart' }, h('div', { class: 'label', text: label }), h('div', { class: 'v ' + (cls || ''), text: smoney(v, 0) }));
    requestAnimationFrame(() => barChart(box, {
      labels: years.map((b) => String(b.year) + (b.kind === 'projected' ? '*' : '')),
      values: years.map((b) => b.net + (b.kind === 'so far' ? (b.rest_dividends || 0) + (b.rest_options || 0) + (b.rest_interest || 0) : 0)),
      colorFn: (v, i) => (years[i].kind === 'projected' ? 'rgba(57,135,229,0.45)' : v >= 0 ? 'var(--s-blue)' : 'var(--down)'), name: 'Net income', height: 170, fmt: smoney, toneTip: true,
      tipTitle: (i) => `${years[i].year} ${years[i].kind === 'projected' ? '(projected)' : years[i].kind === 'so far' ? '(so far plus rest of year)' : ''}`,
      extraTip: (i) => [{ label: 'Dividends', value: money(years[i].dividends + (years[i].rest_dividends || 0), 0) }, { label: 'Options', value: smoney(years[i].options + (years[i].rest_options || 0), 0) }, { label: 'Margin interest', value: money(years[i].interest + (years[i].rest_interest || 0), 0) }] }));
    return panel('Income', ['/income', 'Income details'],
      h('div', { class: 'iparts' }, part('Dividends, 12 months', n.dividends, ''), part('Options, at last year’s pace', n.options_pace, tone(n.options_pace)), part('Margin interest', n.interest, 'down'), part('Net', n.net, tone(n.net))),
      box, h('p', { class: 'faint', style: 'font-size:12px;margin:6px 0 0', text: `Years with * are projected: today’s holdings with each one’s own dividend growth (about ${pct(n.dividend_growth, 1)} a year on average), options at the last 12 months’ pace, interest on today’s loan.` }));
  }
  function allocationCard(m) {
    const d = m.diversification || {};
    const rank = (n) => { const i = TYPE_ORDER.indexOf(n); return i < 0 ? 99 : i; };
    const classes = (d.classes || []).map((c) => ({ name: c.name, v: c.weight * m.invested })).sort((a, b) => rank(a.name) - rank(b.name));
    return panel('What you own', ['/advice', 'Basis Advising'],
      h('h3', { text: 'By type' }), segbar(classes, classes.map((c) => TYPE_COLORS[c.name] || '#77739C')),
      h('h3', { text: 'Top sectors (funds looked through)', style: 'margin-top:16px' }), hbars((d.sectors || []).slice(0, 8), pct, sectorColor),
      h('div', { style: 'margin-top:10px' },
        h('div', { class: 'kv' }, h('span', { text: 'Largest holding' }), h('span', { text: m.positions[0] ? `${m.positions[0].symbol} ${pct(m.positions[0].weight)}` : '-' })),
        h('div', { class: 'kv' }, h('span', { text: 'Top 5 holdings' }), h('span', { text: pct(d.top5, 0) })),
        h('div', { class: 'kv' }, h('span', { text: 'Moves with bitcoin' }), h('span', { text: pct(((d.links || {}).bitcoin || {}).weight, 0) }))));
  }
  function optionsCard() {
    const c = panel('Options this week', ['/options', 'Full menu'], h('div', { class: 'loading', text: 'Reading chains' }));
    const fillIt = (mn) => {
      if (!mn || mn.error) { fill(c, c.firstChild, h('p', { class: 'dim', text: mn && mn.error ? mn.error : 'Not available.' })); return; }
      const ideas = [...mn.puts.filter((r) => r.meets_target), ...mn.calls.filter((r) => r.pick === 'target' || r.pick === 'safe')].slice(0, 4);
      fill(c, c.firstChild, h('p', { class: 'dim', style: 'margin:0 0 8px;font-size:13px', text: `${dayOf(mn.expiry)} ${shortDate(mn.expiry)}. ${mn.calls.length} call and ${mn.puts.length} put ideas pass your rules; ${mn.skips.length} skips.` }),
        ideas.length ? h('div', { class: 'rows' }, ideas.map((r) => h('div', { class: 'row' }, h('div', { class: 'l' }, h('div', { class: 'sym', text: `${r.symbol} ${r.strike} ${r.right === 'P' ? 'CSP' : 'CC'}` }), h('div', { class: 'faint', style: 'font-size:12px', text: [accountText(r), r.reason.split(';')[0]].filter(Boolean).join(' · ') })),
          h('div', { class: 'r' }, h('div', { text: `${pct(r.week, 2)} return` }), h('div', { class: 'faint', style: 'font-size:12px', text: `${money(r.credit, 0)} on ${money(r.collateral * r.contracts, 0)} held` }))))) : h('p', { class: 'dim', text: 'Nothing meets the target this week.' }),
        mn.notes.length ? h('p', { class: 'note', text: mn.notes[0] }) : null);
    };
    getMenu().then(fillIt);
    return c;
  }
  async function marketData() {
    if (ST.market) return ST.market;
    const gen = ST.portfolioGen;
    const data = await api('/api/market');
    if (gen === ST.portfolioGen && !data.error) ST.market = data;
    return data;
  }
  function marketCard() {
    const c = panel('Market valuation', ['/market', 'Market'], h('div', { class: 'loading', text: 'Loading' }));
    marketData().then((mk) => {
      if (!mk || mk.error || !mk.overall) { c.remove(); return; }
      const rows = ['sp500_pe', 'ndx_pe', 'cape'].filter((k) => mk.series[k]).map((k) => {
        const sr = mk.series[k], w = sr.windows['20'];
        const z = Math.max(-3, Math.min(3, w.z || 0)), dot = h('i'); dot.style.left = ((z + 3) / 6) * 100 + '%';
        return h('div', { class: 'zrow' }, h('span', { text: sr.short }), h('b', { class: 'mono', text: sr.current.toFixed(1) }), h('div', { class: 'zbar' }, h('span', { class: 'fair' }), dot), h('span', { class: 'tag ' + (VERDICT_TONE[w.verdict] || ''), text: w.verdict }));
      });
      fill(c, c.firstChild, h('div', { class: 'mid', style: 'font-family:var(--sans);font-size:19px;font-weight:600', text: mk.overall.verdict + (mk.overall.lean ? `, ${mk.overall.lean}` : '') }),
        h('div', { style: 'margin-top:10px' }, rows), h('p', { class: 'faint', style: 'font-size:12px;margin:8px 0 0', text: 'P/E against the last 20 years; the shaded middle is fair value.' }));
    }).catch(() => c.remove());
    return c;
  }
  // ---- doom score (fin/doom.py) -------------------------------------------------------------------------------
  const longDate = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
  function doomColor(v) {            // sequential: dark slate at 0, amber at 50, red at 100
    const t = Math.max(0, Math.min(100, v || 0)), [a, b, k] = t <= 50 ? [[66, 66, 104], [176, 122, 52], t / 50] : [[176, 122, 52], [229, 72, 77], (t - 50) / 50];
    return `rgb(${a.map((x, i) => Math.round(x + (b[i] - x) * k)).join(',')})`;
  }
  // a Doom or Euphoria score as shown: whole, except one just under 80, which would read as an era (79.8 stays 79.8)
  const dnum = (v) => (v >= 79.5 && v < 80 ? (Math.floor(v * 10) / 10).toFixed(1) : v.toFixed(0));
  function getDoom(brief) {
    const key = brief ? 'doomBrief' : 'doomFull', c = ST[key];
    if (c && Date.now() - c.at < 600e3) return Promise.resolve(c.d);
    const gen = ST.portfolioGen;
    return api('/api/doom' + (brief ? '?brief=1' : '')).then((d) => {
      if (gen === ST.portfolioGen) ST[key] = { d, at: Date.now() };
      return d;
    });
  }
  // A cycle's peak as shown: the highest reading inside any day when the app has one (refresh_hilo in fin/doom.py),
  // else the highest closing reading. Cycles and eras themselves are judged on closing readings.
  const etTime = (ts) => new Date(ts * 1000).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/New_York' }) + ' ET';
  const doomPeak = (c) => (isNum(c.high) ? c.high : c.peak);
  const doomPeakDate = (c) => (isNum(c.high) ? c.high_date : c.peak_date);
  const doomPeakHow = (c) => (!isNum(c.high) ? '' : c.high_src === 'seen' ? 'as you saw it live' : c.high_src === 'live' ? `read live${c.high_at ? ' at ' + etTime(c.high_at) : ''}` : `inside the day${c.high_at ? ', ' + etTime(c.high_at) : ''}`);
  function doomHead(d, big) {
    const n = d.now, rng = isNum(n.high) && isNum(n.low) && dnum(n.high) !== dnum(n.low) ? ` Range that day: ${dnum(n.low)} to ${dnum(n.high)}.` : '';
    return h('div', { class: 'dhead' + (big ? ' lg' : '') }, h('div', { class: 'dscore', text: dnum(n.score) }),
      h('div', {}, h('div', { class: 'dlabel', text: n.label }), h('div', { class: 'faint', style: 'font-size:12px', text: `0 is calm, 100 is panic. ${longDate(n.date)}.${rng}` })));
  }
  function doomGauge(d, cls) {
    const g = h('div', { class: 'dgauge' + (cls ? ' ' + cls : '') });
    for (const mk of d.marks) {
      const t = h('b', { class: 'dmark' }); t.style.left = mk.score + '%';
      t.addEventListener('pointermove', (ev) => showTip(ev.clientX, ev.clientY, mk.name, [{ label: longDate(mk.date), value: dnum(mk.score) }]));
      t.addEventListener('pointerleave', hideTip);
      g.append(t);
    }
    const now = h('i', { class: 'dnow' }); now.style.left = d.now.score + '%';
    g.append(now);
    return h('div', { class: 'dgauge-wrap' }, g, h('div', { class: 'dzones' }, [...d.bands].reverse().map((b) => h('span', { text: b.name }))));
  }
  function doomGroups(d, col = doomColor) {
    return h('div', { class: 'dgroups' }, d.groups.map((gr) => {
      const v = d.now.groups[gr.key], bar = h('i');
      bar.style.width = (v || 0) + '%'; bar.style.background = col(v);
      return h('div', {}, h('span', { text: gr.name }), h('b', { class: 'mono', text: isNum(v) ? v.toFixed(0) : '-' }), h('div', { class: 'dbar' }, bar));
    }));
  }
  function doomCompare(d, col = doomColor, extra = []) {
    const on = (x) => (d.panel && isNum(x.panel) ? x.panel : x.score);      // all on one fixed scale, so days line up
    const rows = [{ name: 'Today', date: d.now.date, score: on(d.now), today: true }, ...d.marks.map((mk) => ({ name: mk.name, date: mk.date, score: on(mk) })), ...extra.map((x) => ({ ...x, score: on(x) }))]
      .sort((a, b) => b.score - a.score);
    return h('div', { class: 'dcmp' }, rows.map((r) => {
      const bar = h('i'); bar.style.width = r.score + '%'; bar.style.background = col(r.score);
      return h('div', { class: 'drow' + (r.today ? ' today' : '') }, h('span', { class: 'n' }, h('b', { text: r.name }), h('em', { text: longDate(r.date) })),
        h('div', { class: 'dbar' }, bar), h('span', { class: 'v mono', text: dnum(r.score) }));
    }), d.panel ? h('p', { class: 'faint', style: 'font-size:12px;margin:4px 0 0', text: `Compared on one fixed scale, the trading days of 2010 to ${longDate(d.panel.to)}. The score itself ranks each day only against the days before it, so the two can differ.` }) : null);
  }
  // Buyability (fin/doom.py): how big the S&P 500's fall is, with no fear in the number, as a scale of how hard to buy
  const level = (v) => v.toLocaleString('en-US', { maximumFractionDigits: 0 });        // an index level, not money
  function buyScale(b) {
    const g = h('div', { class: 'dgauge buy' }), now = h('i', { class: 'dnow' });
    for (const st of b.steps) if (st.fall > 0 && st.fall < 0.4) { const t = h('u'); t.style.left = st.fall * 250 + '%'; g.append(t); }
    now.style.left = b.score + '%';
    g.append(now);
    return h('div', { class: 'dgauge-wrap' }, g, h('div', { class: 'bticks', 'aria-hidden': 'true' }, b.steps.filter((st) => st.fall >= 0.1).map((st) => {
      const t = h('span', {}, `${(st.fall * 100).toFixed(0)}%`, h('em', { text: ' down' })); t.style.left = st.fall * 250 + '%'; return t; })));
  }
  function buySteps(b) {
    return table([
      { label: 'Step', get: (st) => h('div', {}, h('div', { style: st.now ? 'font-weight:600;color:var(--text)' : '', text: st.name + (st.now ? ' (now)' : '') }),
        h('div', { class: 'faint', style: 'font-size:12px;white-space:nowrap', text: st.fall ? `${(st.fall * 100).toFixed(0)}% down, S&P 500 at ${level(st.price)}` : 'Under 3% down' }),
        h('div', { class: 'only-m', style: 'font-size:13px;margin-top:4px', text: st.do }),
        st.n ? h('div', { class: 'only-m faint', style: 'font-size:12px;margin-top:4px', text: st.note || `Higher a year later ${st.up} of ${st.n} times since ${b.since}. Typical further fall in 6 months: ${pct(st.further, 1)}.` }) : null) },
      { label: 'How hard to buy', m: true, get: (st) => h('div', { class: 'bdo' }, st.do, st.note ? h('div', { class: 'faint', style: 'font-size:12px;margin-top:4px', text: st.note }) : null) },
      { label: `Higher a year later since ${b.since}`, r: true, m: true, get: (st) => (st.n ? `${st.up} of ${st.n}` : '-') },
      { label: 'Typical further fall in 6 months', r: true, m: true, get: (st) => (st.n ? pct(st.further, 1) : '-') }], b.steps, { sort: false });
  }
  function buyBody(b, big) {
    const next = b.steps[b.steps.findIndex((st) => st.now) + 1];
    return [h('div', { class: 'dhead' + (big ? ' lg' : '') }, h('div', { class: 'dscore', text: Math.round(b.score) }),
      h('div', {}, h('div', { class: 'dlabel', text: b.band }), h('div', { class: 'faint', style: 'font-size:12px', text: `S&P 500 down ${pct(b.fall, 1)}. Below the 52-week closing high.` }))),
    h('p', { style: 'margin:0 0 10px', text: b.do }), buyScale(b),
    next ? h('p', { class: 'dim', style: 'font-size:13px;margin:0 0 8px', text: `Next step: ${next.name}, at ${(next.fall * 100).toFixed(0)}% down (S&P 500 at ${level(next.price)}).` }) : null,
    b.fear ? h('p', { class: 'dim', style: 'font-size:13px;margin:0 0 8px', text: 'Fear is high too.' }) : null,
    b.odds ? h('p', { class: 'dim', style: 'font-size:13px;margin:0 0 8px', text: b.odds.text }) : null,
    h('p', { class: 'dim', style: 'font-size:13px;margin:0', text: `Extra money only. Keep regular buying unchanged. Never borrow because of this score.${(ST.model || {}).margin_on ? ' Protect your margin buffer first.' : ''}` }),
    big ? h('div', { style: 'margin-top:14px' }, buySteps(b)) : null];
  }
  // what the S&P 500 did after a reading (fin/doom.py _after), with the same measure for any day beside it
  const FEW = 'Very small sample.';
  const share = (k, n) => (n ? pct(k / n, 0) : 'not available');
  const oddsFell = (x, any) => `After readings of ${x.level} or more, the S&P 500 fell at least 10% within six months in ${x.fell10} of ${x.n_6m} cases. That happened after ${share(any.fell10, any.n_6m)} of all days.${x.n_6m < 10 ? ' ' + FEW : ''}`;
  const oddsYear = (x, any) => (x.n_12m ? ` It was higher a year later, dividends included, in ${x.up_12m} of ${x.n_12m} cases. That happened after ${share(any.up_12m, any.n_12m)} of all days.${x.n_12m < 10 ? ' ' + FEW : ''}` : '');
  const oddsCount = (k, n) => (!n ? 'not available' : n < 10 ? h('div', { class: 'stackr' }, h('div', { text: `${k} of ${n}` }), h('div', { class: 'faint', style: 'font-size:11.5px;font-family:var(--sans)', text: FEW })) : `${k} of ${n}`);
  const oddsMed = (v, n) => (isNum(v) ? spct(v, 1) : n ? FEW : 'not available');
  function doomLine(d) {
    const out = [], ref = d.marks.find((mk) => mk.key === 'tariff'), b = d.base, n = d.now.score;
    if (ref) {
      const diff = Math.round(ref.score) - Math.round(n);
      out.push(diff > 0 ? `${diff} point${diff === 1 ? '' : 's'} under the April 8, 2025 bottom (${dnum(ref.score)}).` : diff < 0 ? `${-diff} point${diff === -1 ? '' : 's'} above the April 8, 2025 bottom (${dnum(ref.score)}).` : 'Level with the April 8, 2025 bottom.');
    }
    if (b) out.push(oddsFell(b, b.any) + oddsYear(b, b.any));
    return out.join(' ');
  }
  function doomButton(d) {
    const cur = d.cycle && d.cycle.current;
    return h('a', { class: 'btn doom-btn' + (cur ? ' on' : ''), href: '/doom' },
      h('span', { text: 'Doom Dashboard' }), h('em', { text: cur ? `${cur.phase}, day ${cur.length}, peak ${dnum(doomPeak(cur))}` : 'standby' }));
  }
  function doomCard(m) {
    const c = panel('Doom score', ['/doom', 'Details'], h('div', { class: 'loading', text: 'Loading' }));
    getDoom(true).then((d) => {
      if (!d || d.error || !d.now) { fill(c, c.firstChild, h('p', { class: 'faint', text: (d && d.error) || 'No data yet.' })); return; }
      const eu = h('div');
      fill(c, c.firstChild, doomHead(d), doomGauge(d), doomGroups(d), doomCompare(d), h('p', { class: 'dim', style: 'font-size:13px;margin:12px 0 0', text: doomLine(d) }),
        d.buyability ? h('div', { class: 'eguard', style: 'margin-bottom:14px' }, ht('Buyability', null, { style: 'font-size:15px;margin:0 0 8px' }), buyBody(d.buyability)) : null, doomButton(d), eu);
      if (inMenu('euphoria', m)) getEuph(true).then((e) => { if (e && e.now) fill(eu, euphButton(e)); }).catch(() => {});
    }).catch(() => c.remove());
    return c;
  }
  // ---- euphoria score (fin/euphoria.py): the mirror of the doom score ----------------------------------------------
  function euphColor(v) {           // sequential: dark slate at 0, teal at 50, mint at 100
    const t = Math.max(0, Math.min(100, v || 0)), [a, b, k] = t <= 50 ? [[66, 66, 104], [36, 128, 128], t / 50] : [[36, 128, 128], [86, 226, 166], (t - 50) / 50];
    return `rgb(${a.map((x, i) => Math.round(x + (b[i] - x) * k)).join(',')})`;
  }
  function getEuph(brief) {
    const key = brief ? 'euphBrief' : 'euphFull', c = ST[key];
    if (c && Date.now() - c.at < 600e3) return Promise.resolve(c.d);
    const gen = ST.portfolioGen;
    return api('/api/euphoria' + (brief ? '?brief=1' : '')).then((d) => {
      if (gen === ST.portfolioGen) ST[key] = { d, at: Date.now() };
      return d;
    });
  }
  function euphHead(d, big) {
    return h('div', { class: 'dhead' + (big ? ' lg' : '') }, h('div', { class: 'dscore', text: dnum(d.now.score) }),
      h('div', {}, h('div', { class: 'dlabel', text: d.now.label }), h('div', { class: 'faint', style: 'font-size:12px', text: `0 is cold, 100 is euphoria. ${longDate(d.now.date)}.` })));
  }
  function euphButton(d) {
    const cur = d.cycle && d.cycle.current;
    return h('a', { class: 'btn doom-btn eu' + (cur ? ' on' : ''), href: '/euphoria' }, h('span', { text: 'Euphoria Dashboard' }),
      h('em', { text: cur ? `${cur.phase}, day ${cur.length}, peak ${dnum(cur.peak)}` : `${dnum(d.now.score)}, ${d.now.label.toLowerCase()}` }));
  }
  // short names and values for a reading, as the tables show them
  const EU_SHORT = { fg: 'CNN Fear & Greed', vix: 'VIX', vix_ratio: 'VIX vs 3-month', pc: 'Put/call', junk: 'Junk spread', spx_200: 'S&P vs 200-day',
    ndx_200: 'Nasdaq-100 vs 200-day', spx_1y: 'S&P one-year', spx_highs: 'New highs', spx_pe: 'S&P P/E vs median', ndx_pe: 'Nasdaq-100 P/E vs median',
    cfg: 'Crypto Fear & Greed', cmc_fg: 'Crypto Fear & Greed (CoinMarketCap)', btc_200: 'Bitcoin vs 200-day' };
  function euRaw(unit, raw, pe) {
    if (!isNum(raw)) return '-';
    if (unit === 'index') return raw.toFixed(0);
    if (unit === 'level') return raw.toFixed(1);
    if (unit === 'ratio') return raw.toFixed(2);
    if (unit === 'pctpt') return raw.toFixed(2) + '%';
    if (unit === 'pct') return spct(raw, 1);
    if (unit === 'count') return `${raw} of 21`;
    return isNum(pe) ? `${pe.toFixed(1)} (${spct(raw - 1, 0)})` : spct(raw - 1, 0);
  }
  function euHot(d, hot) {
    const unit = Object.fromEntries(d.components.map((c) => [c.key, c.unit]));
    return (hot || []).map((x) => `${EU_SHORT[x.key]} ${euRaw(unit[x.key], x.raw)}`).join(', ');
  }
  // a score in a colored chip, with an optional line under it
  function scoreChip(v, col = euphColor) {
    if (!isNum(v)) return h('span', { class: 'faint', text: '-' });
    const b = h('b', { class: 'mono chipv', text: dnum(v) }); b.style.background = col(v);
    return b;
  }
  function euphLine(d) {
    const out = [], ref = d.marks.find((mk) => mk.key === '2025'), n = Math.round(d.now.score);
    if (ref) {
      const diff = Math.round(ref.score) - n;
      out.push(diff > 0 ? `${diff} point${diff === 1 ? '' : 's'} under the peak before the tariff crash (${dnum(ref.score)} on ${longDate(ref.date)}).`
        : diff < 0 ? `${-diff} point${diff === -1 ? '' : 's'} above the peak before the tariff crash (${dnum(ref.score)}).` : 'Level with the peak before the tariff crash.');
    }
    if (d.now.hot && d.now.hot.length) out.push(`Greediest readings now: ${euHot(d, d.now.hot)}.`);
    return out.join(' ');
  }
  // the reminder: when things are great, what came after readings like it, beside what came after any day
  function euphGuard(d) {
    const sc = d.now.score, rules = (d.cycle || {}).rules || {};
    const lv = (d.levels || []).filter((x) => x.level <= Math.max(sc, 60)).pop();
    if (sc >= 60 && lv) {
      return h('div', { class: 'eguard hot' }, h('b', { text: 'Things are great. It can still go back down.' }),
        h('p', { text: `Euphoria has not reliably predicted falls. ${oddsFell(lv, d.any)}${oddsYear(lv, d.any)} Stop adding leverage.` }));
    }
    return h('div', { class: 'eguard' }, h('b', { text: 'Euphoria check' }),
      h('p', { text: `Nothing to rein in right now. A euphoria cycle starts when the score reaches ${rules.start}.` }));
  }

  // ---- wealth rank (SnapTrade) --------------------------------------------------------------------------------------
  // SnapTrade's Wealth Rank chart, traced bar by bar from its page in November 2026: members by portfolio size, smallest
  // on the left. SnapTrade's API gives the percentile, not the chart, so the shape stays as traced and the marker moves.
  const WR_SHAPE = [2, 2, 3, 2, 3, 3, 3, 3, 4, 3, 4, 4, 5, 7, 6, 7, 8, 8, 11, 12, 13, 16, 17, 21, 20, 23, 27, 29, 32, 34,
    37, 40, 38, 40, 37, 36, 34, 31, 27, 24, 21, 17, 14, 10, 8, 7, 4, 5];
  const monthName = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { month: 'long' });
  function wealthCard(m) {
    const wr = m.wealth_rank;
    if (!wr || !wr.readings || !wr.readings.length) return null;
    const rs = wr.readings, r = rs[rs.length - 1], prev = rs.length > 1 ? rs[rs.length - 2] : null;
    const total = WR_SHAPE.reduce((a, b) => a + b, 0), want = (r.percentile / 100) * total, n = WR_SHAPE.length;
    let acc = 0, pos = n;
    for (let i = 0; i < n; i++) { if (acc + WR_SHAPE[i] >= want) { pos = i + (want - acc) / WR_SHAPE[i]; break; } acc += WR_SHAPE[i]; }
    const bw = 10, HH = 52, mx = Math.max(...WR_SHAPE);
    const svg = s('svg', { viewBox: `0 0 ${n * bw} ${HH}`, class: 'wr-chart', preserveAspectRatio: 'none', 'aria-hidden': 'true' });
    WR_SHAPE.forEach((v, i) => {
      const hh = Math.max(2, (v / mx) * HH);
      svg.append(s('rect', { x: i * bw + 1, y: HH - hh, width: bw - 2, height: hh, fill: i + 0.5 <= pos ? 'var(--accent)' : 'var(--bar-flat)' }));
    });
    const you = h('span', { class: 'wr-you', text: 'You' }); you.style.left = (pos / n) * 100 + '%';
    const diff = prev ? r.percentile - prev.percentile : null;
    return panel('Wealth rank', null,
      h('div', { class: 'wr-num', text: `Larger than ${r.percentile}%` }),
      h('div', { class: 'faint', style: 'font-size:12.5px;margin:2px 0 12px', text: 'of SnapTrade members' + (diff ? `, ${diff > 0 ? 'up' : 'down'} ${Math.abs(diff)} since ${monthName(prev.as_of)}` : '') }),
      h('div', { class: 'wr', role: 'img', 'aria-label': `Larger than ${r.percentile}% of SnapTrade members` }, svg, you),
      h('div', { class: 'wr-axis' }, h('span', { text: 'Smaller portfolios' }), h('span', { text: 'Larger' })),
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: `Data from SnapTrade, as of ${longDate(r.as_of)}. SnapTrade works the rank out once a month.` }));
  }
  // what was sold and bought on each day (today's come from the broker's share counts until the rows arrive)
  function tradesByDay(m) {
    const byDay = {};
    for (const a of m.accounts) for (const t of a.trades || []) {
      const sell = t.side === 'sell' || (t.side === 'out' && t.sub === 'pending'), buy = t.side === 'buy' || (t.side === 'in' && t.sub === 'pending');
      if (!sell && !buy) continue;
      const v = t.side === 'sell' || t.side === 'buy' ? Math.abs(t.amount || 0) : Math.abs((t.qty || 0) * (t.price || 0));
      const day = (byDay[t.date] = byDay[t.date] || { sold: {}, bought: {} });
      const k = sell ? 'sold' : 'bought', sym = t.symbol.replace('-USD', '');
      day[k][sym] = (day[k][sym] || 0) + v;
    }
    return byDay;
  }
  const topTrades = (o) => Object.entries(o).sort((a, b) => b[1] - a[1]).slice(0, 3).map(([k, v]) => `${k} ${money(v, 0)}`).join(', ');
  function assetsButton(m) {
    const g = m.glory;
    return h('a', { class: 'btn doom-btn', href: '/assets' }, h('span', { text: 'Assets Dashboard' }),
      h('em', { text: g ? `Glory Days Net Worth ${money(g.now, 0)}${g.calls_by?.length ? '*' : ''}` : '' }));
  }

  // assets: what you own before the margin loan; a sale that pays down the loan shows as a drop here, not in net worth.
  // It shares the range chips with the net worth chart (one choice sets both) and its hover line (group 'home').
  function assetsCard(m, opts = {}) {
    const hs = m.history;
    if (!hs || !hs.assets || hs.dates.length < 3) return null;
    const R = ST.range, ikey = INTRA_KEY[R];
    const A = hs.assets, L = hs.loan, V = hs.value, F = hs.flow, dates = hs.dates, n = dates.length, i1 = n - 1;
    const color = { a: 'var(--s-you)', l: 'var(--s-loan)' };
    const box = h('div', { class: 'chart' }, ikey ? h('div', { class: 'loading', text: 'Loading' }) : null);
    const head = h('div', { class: 'panel-head ahead' }, ht('Assets'),
      h('div', { class: 'chips' }, CHART_RANGES.map((k) => h('button', { class: 'chip' + (R === k ? ' on' : '') + (k === 'Live' ? ' live' : ''), text: k, onclick: () => { ST.range = k; render(); } }))));
    const byDay = tradesByDay(m), top = topTrades;
    const loanDays = (i0) => {
      const big = [];
      for (let i = i0 + 1; i <= i1; i++) {
        const dl = L[i] - L[i - 1];
        if (Math.abs(dl) >= 500) big.push({ i, d: dates[i], dl, flow: F[i], day: byDay[dates[i]] || { sold: {}, bought: {} } });
      }
      return big;
    };
    const daysList = (big) => (big.length ? h('div', { class: 'adays' }, h('div', { class: 'kv faint', style: 'font-size:12.5px' }, h('span', { text: 'Days the loan moved $500 or more' }), h('span', { text: 'Loan' })),
      big.slice(-6).reverse().map((b) => h('div', { class: 'kv' }, h('span', {}, h('b', { style: 'font-weight:500;color:var(--text)', text: shortDate(b.d) + ' ' }),
        [b.dl < 0 ? (top(b.day.sold) ? 'sold ' + top(b.day.sold) : '') : (top(b.day.bought) ? 'bought ' + top(b.day.bought) : ''), b.flow > 100 ? `money in ${money(b.flow, 0)}` : b.flow < -100 ? `money out ${money(-b.flow, 0)}` : ''].filter(Boolean).join('; ') || (b.dl < 0 ? 'paid down' : 'borrowed'),
        b.d === m.today ? h('span', { class: 'faint', text: ' (from share counts until the rows arrive)' }) : null),
        h('span', { class: 'aamt', text: smoney(b.dl, 0) })))) : null);
    const lineH = tallCharts() ? 280 : 220;

    if (ikey) {
      // Live, 1D, 1W: the net worth chart's points plus the loan (today's holdings priced through the day)
      const sum = h('div', { class: 'asum' }, h('span', { class: 'mid', text: money(m.assets, 0) }));
      const legend = h('div', { class: 'legend' }, h('span', {}, mkKey(color.a), 'Assets'));
      const days = h('div');
      const c = h('div', { class: 'card panel' }, head, sum,
        h('p', { class: 'faint', style: 'font-size:12.5px;margin:2px 0 8px', text: `Live, 1D and 1W price the holdings you have now through the day, like the net worth chart${m.margin_on ? `, plus today’s loan of ${money(m.loan || 0, 0)}` : ''}. Sales show as drops on 1M and longer.` }),
        legend, box, days, opts.page ? null : assetsButton(m));
      intraData(ikey).then(async (d) => {
        await new Promise((res) => requestAnimationFrame(res));
        if (!box.isConnected) return;
        if (d.error || !d.value || d.value.length < 2) {
          fill(box, h('div', { class: 'faint', text: ikey === 'live' ? 'The live line fills in as prices refresh.' : (d.error || 'No intraday prices yet.') }));
          return;
        }
        const k = d.value.length, loan = d.value.map((_, i) => (d.loan && isNum(d.loan[i]) ? d.loan[i] : m.loan || 0));
        const AV = d.value.map((v, i) => v + loan[i]);
        const base = ikey === '1d' && isNum(d.prev_close) ? d.prev_close + (m.loan || 0) : AV[0], chg = AV[k - 1] - base;
        fill(sum, h('span', { class: 'mid', text: money(AV[k - 1], 0) }),
          h('span', { class: 'mono ' + tone(chg), text: `${smoney(chg, 0)} (${spct(base ? chg / base : null, 2)}) ${INTRA_WORD[ikey]}` }),
          ikey === 'live' || ikey === '1d' ? pausedNote(m, ikey) : null);
        legend.append(h('span', {}, h('i', { class: 'dash' }), ikey === '1d' ? 'Previous close' : 'Start'));
        const ax = intraAxis(d, ikey, box);
        lineChart(box, { ...ax, series: [{ name: 'Assets', color: color.a, values: AV }], refs: [{ y: base, color: 'var(--s-ref)' }],
          fmt: (v) => money(v, 0), height: lineH, label: 'Assets ' + INTRA_WORD[ikey],
          extraTip: (i) => [{ label: 'Net worth', value: money(d.value[i], 0) }].concat(m.margin_on ? [{ label: 'Margin loan', value: money(loan[i], 0) }] : []),
          sync: { ...ax.sync, group: 'home', id: 'assets', label: (i) => ['Assets', money(AV[i], 0)] } });
        // the days inside the range when the loan moved, from the daily history
        const from = d.labels[0].slice(0, 10), j = dates.findIndex((x) => x >= from);
        if (m.margin_on) fill(days, daysList(loanDays(j < 0 ? i1 : Math.max(0, j - 1))));
      });
      return c;
    }

    const i0 = rangeSlice(dates, R);
    let flows = 0;
    for (let i = i0 + 1; i <= i1; i++) flows += F[i];
    const dA = A[i1] - A[i0], dL = L[i1] - L[i0], market = V[i1] - V[i0] - flows;
    const big = loanDays(i0);
    // asset units over the range, 100 at its start: only buying and selling move them, never prices
    const U = hs.units || [], u0 = U[i0] || 1, ui = U.slice(i0).map((v) => (isNum(v) ? (v / u0) * 100 : null));
    const uchg = (k) => (k > 0 && U[k - 1] ? U[k] / U[k - 1] - 1 : 0);
    const ucolors = ui.map((_, j) => { const c = uchg(j + i0); return c >= 0.0005 ? 'var(--bar-up)' : c <= -0.0005 ? 'var(--bar-down)' : 'var(--bar-flat)'; });
    let uhi = i0;
    for (let k = i0; k <= i1; k++) if (U[k] > U[uhi]) uhi = k;
    const fromHigh = U[uhi] ? U[i1] / U[uhi] - 1 : 0;
    const loanOn = !!m.margin_on;                 // margin off: assets alone, no loan line, dots or loan figures
    const series = [{ name: 'Assets', color: color.a, values: A.slice(i0) }].concat(loanOn ? [{ name: 'Margin loan', color: color.l, values: L.slice(i0) }] : []);
    // the loan dots can be switched off to see the assets line on its own (remembered in this browser)
    if (ST.adots == null) { ST.adots = true; try { ST.adots = localStorage.getItem('basis.loanDots') !== 'off'; } catch (e) { /* no storage */ } }
    const dotsToggle = loanOn && big.some((b) => b.dl <= -1000) ? h('button', { class: 'lgbtn' + (ST.adots ? '' : ' off'), type: 'button', 'aria-pressed': String(ST.adots),
      title: ST.adots ? 'Hide the dots' : 'Show the dots', onclick: () => {
        ST.adots = !ST.adots;
        try { localStorage.setItem('basis.loanDots', ST.adots ? 'on' : 'off'); } catch (e) { /* no storage */ }
        render();
      } }, mkKey(color.l, true), 'Loan paid down $1,000+') : null;
    const cell = (label, v, sub, plain) => h('div', { class: 'acell' }, h('div', { class: 'faint', text: label }), h('div', { class: 'mono ' + (plain ? '' : tone(v)), text: smoney(v, 0) }), h('div', { class: 'faint small', text: sub }));
    const c = h('div', { class: 'card panel' }, head,
      h('div', { class: 'asum' }, h('span', { class: 'mid', text: money(A[i1], 0) }),
        h('span', { class: 'mono ' + tone(dA), text: `${smoney(dA, 0)} (${spct(A[i0] ? dA / A[i0] : null, 1)}) since ${shortDate(dates[i0])}` })),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:2px 0 8px', text: !loanOn ? 'Everything you own at market value.' : 'Everything you own at market value, before the margin loan. Selling to pay down the loan lowers assets and the loan by the same amount, so net worth stays put while what you own shrinks.' }),
      h('div', { class: 'legend' }, series.map((sr) => h('span', {}, mkKey(sr.color), sr.name)), dotsToggle),
      box,
      ui.length ? h('div', { class: 'aunits' },
        h('div', { class: 'legend', style: 'margin:6px 0 2px' }, h('span', { class: 'faint', text: 'Asset units, bars under the chart:' }),
          h('span', {}, mkKey('var(--bar-up)'), 'bought or added'), h('span', {}, mkKey('var(--bar-down)'), 'sold or sent out')),
        h('p', { class: 'faint', style: 'font-size:12.5px;margin:0', text: `Your holdings counted as units of a fund made of them: price moves change what a unit is worth, never how many you have. 100 on ${shortDate(dates[i0])}, ${ui[ui.length - 1].toFixed(1)} now` + (fromHigh < -0.0005 ? `, ${pct(-fromHigh, 1)} fewer than the high on ${shortDate(dates[uhi])}.` : '.') })) : null,
      h('div', { class: 'abreak' },
        cell('Market moves', market, 'prices, dividends, interest'),
        cell('Money in or out', flows, 'deposits, withdrawals, coins sent in', true),
        loanOn ? cell(dL <= 0 ? 'Loan paid down' : 'Borrowed more', dL, dL <= 0 ? 'sales and deposits that paid the loan' : 'bought on margin', true) : null,
        h('div', { class: 'acell' }, h('div', { class: 'faint', text: 'Assets' }), h('div', { class: 'mono ' + tone(dA), text: smoney(dA, 0) }), loanOn ? h('div', { class: 'faint small', text: `loan now ${money(L[i1], 0)}` }) : null)),
      loanOn ? daysList(big) : null, opts.page ? null : assetsButton(m));
    requestAnimationFrame(() => lineChart(box, { dates: dates.slice(i0), series, fmt: (v) => money(v, 0), height: lineH + (ui.length ? 70 : 0), label: 'Assets and margin loan over time',
      marks: loanOn && ST.adots ? big.filter((b) => b.dl <= -1000).map((b) => ({ i: b.i - i0, v: A[b.i], color: color.l })) : [],
      strip: ui.length ? { values: ui, colors: ucolors, height: 58, fmt: (v) => v.toFixed(0) } : null,
      sync: { group: 'home', id: 'assets', keys: dayKeys(dates.slice(i0)), label: (i) => ['Assets', money(A[i + i0], 0)] },
      extraTip: (i) => {
        const k = i + i0, dl = k > 0 ? L[k] - L[k - 1] : 0, c = uchg(k);
        return [{ label: 'Net worth', value: money(A[k] - L[k], 0) }]
          .concat(loanOn && Math.abs(dl) >= 1 ? [{ label: dl < 0 ? 'Loan paid down' : 'Borrowed', value: money(Math.abs(dl), 0) }] : [])
          .concat(isNum(ui[i]) ? [{ label: 'Asset units', value: ui[i].toFixed(1) + (Math.abs(c) >= 0.0005 ? ` (${spct(c, 1)})` : ''), cls: c >= 0.0005 ? 'up' : c <= -0.0005 ? 'down' : '' }] : []);
      } }));
    return c;
  }

  // Live, 1D and 1W data, shared by the net worth and assets charts (one request per refresh)
  const INTRA_KEY = { Live: 'live', '1D': '1d', '1W': '5d' };
  function intraData(key) {
    ST.intra = ST.intra || {};
    const c = ST.intra[key], maxAge = key === 'live' ? 25e3 : 110e3;
    if (c && Date.now() - c.at < maxAge) return c.p;
    const p = api('/api/intraday?range=' + key).catch((e) => ({ error: e.message }));
    ST.intra[key] = { p, at: Date.now() };
    return p;
  }
  // x axis: Live and 1D run on the clock (Live the last hour, 1D 4 AM to 8 PM Eastern); 1W steps bar by bar with a tick
  // at the start of each day, so nights and the weekend take no room
  function intraAxis(d, key, box) {
    const n = d.value.length, labels = d.labels;
    const hhmm = (l) => { const [hh, mm] = l.slice(11, 16).split(':').map(Number); return { hh, mm }; };
    const vbands = [], shade = 'rgba(170,165,230,0.06)', plotW = Math.max(280, box.clientWidth || 600) - 64;
    let xopts;
    if (key === '5d') {
      const ticks = []; let lastDay = '';
      const days = new Set(labels.map((l) => l.slice(0, 10))).size, roomy = plotW / Math.max(1, days) >= 84;
      labels.forEach((l, i) => { const dd = l.slice(0, 10); if (dd !== lastDay) { ticks.push([i, new Date(dd + 'T12:00:00').toLocaleDateString('en-US', roomy ? { weekday: 'short', month: 'numeric', day: 'numeric' } : { weekday: 'short' })]); lastDay = dd; } });
      xopts = { ticks };
    } else {
      const off = isNum(d.et_offset) ? d.et_offset : -5 * 3600;
      const dom = d.domain || [d.ts[0], d.ts[n - 1]];
      xopts = { x: d.ts, xdomain: dom, xticks: timeTicks(dom[0], dom[1], off, plotW, key === '1d' ? 60 : 1) };
      if (key === '1d' && d.domain) vbands.push({ x0: dom[0], x1: dom[0] + 330 * 60, fill: shade }, { x0: dom[0] + 720 * 60, x1: dom[1], fill: shade });
      if (key === 'live' && d.domain) {
        const outside = (t) => { const e = new Date((t + off) * 1000), mm = e.getUTCHours() * 60 + e.getUTCMinutes(), wd = e.getUTCDay(); return wd === 0 || wd === 6 || mm < 570 || mm >= 960; };
        let from = null;
        for (let t = dom[0]; t <= dom[1] + 30; t += 30) {
          const o = t <= dom[1] && outside(t);
          if (o && from === null) from = t;
          if (!o && from !== null) { vbands.push({ x0: from, x1: Math.min(t, dom[1]), fill: shade }); from = null; }
        }
      }
    }
    if (d.session && !d.domain) {
      let start = null;
      d.session.forEach((sn, i) => {
        const ext = sn === 'pre' || sn === 'post' || sn === 'closed';
        if (ext && start === null) start = i;
        if ((!ext || i === n - 1) && start !== null) { vbands.push({ i0: start, i1: ext ? i : i - 1, fill: shade }); start = null; }
      });
    }
    const titleFmt = (dd, i) => { const l = labels[i]; const { hh, mm } = hhmm(l); const sn = d.session ? { pre: ' pre-market', post: ' after hours', closed: ' closed', est: ' (estimate)' }[d.session[i]] || '' : '';
      return (key === '5d' ? new Date(l.slice(0, 10) + 'T12:00:00').toLocaleDateString([], { weekday: 'short', month: 'numeric', day: 'numeric' }) + ' ' : '') + `${hh % 12 || 12}:${String(mm).padStart(2, '0')} ${hh < 12 ? 'AM' : 'PM'} ET` + sn; };
    return { dates: labels.map((l) => l.slice(0, 10)), vbands, titleFmt, ...xopts,
      sync: { keys: d.ts, tol: key === '5d' ? 1800 : key === '1d' ? 300 : 60 } };
  }
  const INTRA_WORD = { live: 'last hour', '1d': 'today, with pre-market and after-hours', '5d': 'past week' };
  async function intradayChart(el, m, controls, height) {
    const key = INTRA_KEY[ST.range];
    const summary = h('div', { class: 'range-sum' }), legendBox = h('div', { class: 'legend' }), box = h('div', { class: 'chart' }, h('div', { class: 'loading', text: 'Loading' }));
    el.append(controls, summary, legendBox, box);
    const d = await intraData(key);
    await new Promise((res) => requestAnimationFrame(res));   // wait until the card is on the page (cached data arrives at once)
    if (!box.isConnected) return;
    if (d.error || !d.value || d.value.length < 2) {
      fill(box, h('div', { class: 'faint', text: key === 'live' ? 'The live line fills in as prices refresh: every 30 seconds while the market is open, every minute before and after it, every 5 minutes overnight.' : (d.error || 'No intraday prices yet.') }));
      return;
    }
    const n = d.value.length;
    const base = key === '1d' && isNum(d.prev_close) ? d.prev_close : d.value[0];
    const chg = d.value[n - 1] - base;
    const word = INTRA_WORD[key];
    fill(summary, h('b', { class: tone(chg), text: `${smoney(chg, 0)} (${spct(chg / base, 2)})` }), h('span', { class: 'dim', text: ` ${word}` }),
      key === 'live' || key === '1d' ? pausedNote(ST.model, key) : null);
    let series, fmt, yfmt, refs = [];
    // Live: the stretch that counts estimated prices is its own dashed line, joined to the last live point
    const estAt = key === 'live' && d.session && d.session.includes('est') ? d.session.map((sn) => sn === 'est') : null;
    const you = (vals) => (!estAt ? [{ name: 'You', color: 'var(--s-you)', values: vals }]
      : [{ name: 'You', color: 'var(--s-you)', values: vals.map((v, i) => (estAt[i] ? null : v)), gaps: true },
        { name: 'Estimate', color: 'var(--s-you)', dash: true, width: 2, values: vals.map((v, i) => (estAt[i] || estAt[i + 1] ? v : null)), gaps: true }]);
    const estKey = estAt ? h('span', {}, h('i', { class: 'dash', style: 'background:var(--s-you)' }), 'Estimate') : null;
    if (chartMode() === 'value') {
      series = you(d.value);
      refs = [{ y: base, color: 'var(--s-ref)' }];
      fmt = (v) => money(v, 0);
      fill(legendBox, h('span', {}, mkKey('var(--s-you)'), 'You'), estKey, h('span', {}, h('i', { class: 'dash' }), key === '1d' ? 'Previous close' : 'Start'));
    } else {
      const norm = (arr, b0) => { const b = isNum(b0) ? b0 : arr.find(isNum); return arr.map((v) => (isNum(v) && b ? v / b - 1 : null)); };
      series = you(norm(d.value, base));
      if (d.bench) {
        const bp = d.bench_prev || {};
        series.push({ name: 'VOO', color: 'var(--s-voo)', values: norm(d.bench.VOO || [], bp.VOO), dot: true });
        series.push({ name: 'QQQM', color: 'var(--s-qqqm)', values: norm(d.bench.QQQM || [], bp.QQQM), dot: true });
      }
      refs = [{ y: 0, color: 'var(--s-ref)' }];
      fmt = (v) => spct(v, 2); yfmt = axisPct;
      fill(legendBox, ...series.map((sr) => { const i = h('i', { class: sr.dot ? 'dot' : sr.dash ? 'dash' : '' }); i.style.background = sr.color; return h('span', {}, i, sr.name); }));
    }
    const ax = intraAxis(d, key, box), norm0 = (i) => series.map((sr) => sr.values[i]).find(isNum);
    lineChart(box, { ...ax, series, fmt, yfmt, refs, vbands: ax.vbands, height: height || 280, label: 'Portfolio value ' + word,
      sync: { ...ax.sync, group: 'home', id: 'networth', label: (i) => (chartMode() === 'value' ? ['Net worth', money(d.value[i], 0)] : ['You', fmt(norm0(i))]) } });
  }

  // Preferences are local to this browser. Account-wide feature switches always take precedence.
  const HOME_PREF = 'basis.dashboard.v1';
  const defaultPins = ['positions', 'income', 'advice', 'activity'];
  const pinLabels = { positions: 'Positions', income: 'Projected income', activity: 'Activity', advice: 'Total gain',
    risk: 'Margin buffer', bitcoin: 'Bitcoin stack', options: 'Options', m2: 'Return vs M2', assets: 'Assets', week: 'Weekly return' };
  const pinRoute = (k) => k === 'm2' ? 'advice' : k;
  // the Return shortcut compares with the benchmark picked under Compare returns with (M2 when that is Off)
  const benchKey = () => (comparison() === 'off' ? 'M2' : comparison());
  const pinLabel = (k) => (k === 'm2' ? 'Return vs ' + benchKey() : pinLabels[k]);
  const homeViews = { holdings: 'Holdings', cash: 'Cash flow', assets: 'Assets & risk', market: 'Market' };
  function availableViews(m) {
    return Object.keys(homeViews).filter((k) => {
      if (k === 'market') return ['market', 'doom', 'euphoria', 'briefing'].some((pg) => inMenu(pg, m));
      if (k === 'assets') return inMenu('assets', m) || m.margin_on || m.wealth_rank?.readings?.length;
      return true;
    });
  }
  function readHome() {
    try { return JSON.parse(localStorage.getItem(HOME_PREF)) || {}; } catch { return {}; }
  }
  let prefs = readHome();
  if (CHART_RANGES.includes(prefs.range)) ST.range = prefs.range;
  const comparison = () => ['VOO', 'QQQM', 'M2', 'off'].includes(prefs.compare) ? prefs.compare : 'VOO';
  const viewFor = (m) => [new URLSearchParams(location.search).get('panel'), prefs.view, 'holdings'].find((v) => availableViews(m).includes(v));
  function canPin(k, m) {
    return Object.hasOwn(pinLabels, k) && inMenu(pinRoute(k), m)
      && (k !== 'm2' || m.performance?.bench?.[benchKey()]) && (k !== 'risk' || m.margin?.length);
  }
  function pinsFor(m) {
    const pins = Array.isArray(prefs.pins) ? prefs.pins : [];
    return [...new Set([...pins, ...defaultPins, ...Object.keys(pinLabels)])].filter((k) => canPin(k, m)).slice(0, 4);
  }
  function dashboardSettings(m) {
    const pins = pinsFor(m), status = h('span', { role: 'status', class: 'dim' });
    const save = (next) => {
      try { localStorage.setItem(HOME_PREF, JSON.stringify(next)); }
      catch { status.textContent = 'Could not save. Check browser storage permissions.'; return; }
      if (prefs.range !== next.range) ST.range = CHART_RANGES.includes(next.range) ? next.range : '1Y';
      prefs = next;
      // Replace just this card so a local layout edit never reloads account data.
      status.closest('.card').replaceWith(dashboardSettings(m));
    };
    const select = (label, choices, value, change) => h('label', { class: 'f' }, label,
      h('select', { onchange: (e) => change(e.target.value) }, choices.map(([k, text]) => h('option', { value: k, text, selected: k === value }))));
    return card('Dashboard',
      h('p', { class: 'dim', text: 'Choose four shortcuts for this browser. Picking one already in use swaps their places. The Return shortcut compares with what you pick under Compare returns with. Turn on additional tools in Features.' }),
      h('div', { class: 'dash-form' }, pins.map((key, i) => select('Shortcut ' + (i + 1),
        Object.keys(pinLabels).filter((k) => canPin(k, m)).map((k) => [k, pinLabel(k)]), key, (k) => {
          const prev = pins.indexOf(k);
          if (prev >= 0) pins[prev] = key;
          pins[i] = k; save({ ...prefs, pins });
        })), select('Opening panel', availableViews(m).map((v) => [v, homeViews[v]]), viewFor(m), (view) => save({ ...prefs, view })),
        select('Starting chart range', CHART_RANGES.map((r) => [r, r]), prefs.range || '1Y', (range) => save({ ...prefs, range })),
        select('Compare returns with', [['VOO', 'VOO'], ['QQQM', 'QQQM'], ['M2', 'M2 money supply'], ['off', 'Off']],
          comparison(), (compare) => save({ ...prefs, compare }))),
      h('h3', { text: 'More pages in the menu' }),
      h('div', { class: 'pagechk local-pages' }, (m.app?.manage ? ['options', 'customize'] : ['options']).map((k) =>
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: !prefs.hidden?.includes(k), onchange: (e) => {
          const hidden = new Set(prefs.hidden || []);
          if (e.target.checked) hidden.delete(k); else hidden.add(k);
          save({ ...prefs, hidden: [...hidden] });
        } }), destination(k).label))),
      h('div', { class: 'chips' }, h('a', { class: 'btn primary', href: '/', text: 'View dashboard' }),
        h('button', { type: 'button', class: 'btn', text: 'Restore defaults', onclick: () => save({}) }), status));
  }

  function metric(key, m) {
    const { href, svg, label: routeName } = destination(pinRoute(key)), p = m.performance || {}, hs = m.history;
    const label = h('span', { class: 'metric-label', text: pinLabel(key) });
    const number = h('b'), note = h('small'), plot = h('span', { class: 'micro' });
    const link = h('a', { href, class: 'metric metric-' + key, title: 'Open ' + routeName }, h('span', { class: 'metric-icon' }, svg),
      h('span', { class: 'metric-copy' }, label, number, note), plot, icon('m9 6 6 6-6 6'));
    const write = (value, detail, cls = '') => { number.textContent = value; number.className = cls; note.textContent = detail; };
    const trace = (values, title) => {
      if (values?.length > 1) { plot.title = title; fill(plot, sparkline(values, 'currentColor')); }
    };
    const meter = (ratio) => {
      const line = h('i'); line.style.width = Math.min(100, Math.max(0, ratio * 100)) + '%';
      fill(plot, h('span', { class: 'micro-track' }, line), h('small', { text: pct(ratio, Math.abs(ratio) < 0.1 ? 1 : 0) }));
    };
    if (key === 'positions' || key === 'assets') {
      write(money(key === 'assets' ? m.assets : m.invested, 0), m.positions.length + ' holdings · ' + openAccounts(m).length + ' accounts');
      if (key === 'assets') trace(hs.assets?.slice(-90), 'Assets · last 90 readings');
      else {
        const up = m.positions.filter((x) => dayKnown(x) && x.day_change > 0).length, down = m.positions.filter((x) => dayKnown(x) && x.day_change < 0).length;
        fill(plot, h('span', { class: 'up', text: '↑ ' + up }), '  ', h('span', { class: 'down', text: '↓ ' + down }));
        plot.title = 'Positions up and down today';
      }
    } else if (key === 'risk') {
      const mg = smallestBuffer(m);
      if (!mg) return null;
      const pctRoom = mg.excess / Math.max(1, mg.requirement + Math.max(mg.excess, 0));
      write(money(mg.excess, 0), marginName(m, mg) + ' · Est. · ' + (mg.excess < 0 ? 'Below maintenance' : isNum(mg.drop_to_call)
        ? pct(mg.drop_to_call, 1) + ' drop to call' : 'No call in this model'), mg.excess < 0 ? 'down' : pctRoom < 0.1 ? 'warn' : 'up');
      meter(pctRoom); plot.title = 'Estimated margin buffer';
    } else if (key === 'bitcoin') {
      write('View stack', 'Coins, funds & companies');
      if (!ST.stackPreview || Date.now() - ST.stackPreview.at > 60000) {
        ST.stackPreview = { at: Date.now(), data: api('/api/btc-stack?since=' + (Math.floor(Date.now() / 1000) - 86400)).catch(() => null) };
      }
      const preview = ST.stackPreview;
      preview.data.then((d) => {
        if (ST.stackPreview !== preview) return;
        const points = d?.points, last = points?.at(-1);
        if (!last || !link.isConnected) return;
        write(sats(last[1]) + ' sats', 'As of ' + new Date(last[0] * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }));
        const star = pointStar(last);
        if (star) fill(number, sats(last[1]), star, ' sats');
        trace(points.map((r) => r[1]), 'Sats · past 24 hours');
      });
    } else if (key === 'options') {
      write(String((m.options?.open || []).filter((o) => o.status === 'open').length), 'Open contracts');
    } else if (key === 'm2') {
      const b = benchKey(), bb = p.bench[b], v = periodReturns(m, b).at(-1)?.[2], diff = isNum(bb.final) ? p.final - bb.final : null;
      write(spct(v, 1), CENSOR || !isNum(diff) ? 'All time' : money(Math.abs(diff), 0) + (diff < 0 ? ' behind' : ' ahead') + ' · same deposits', tone(v));
      trace(p.index?.slice(-90).map((x, i, arr) => {
        const base = bb.px[p.index.length - arr.length + i]; return base && isNum(x) ? x / base : null;
      }), `Portfolio index relative to ${b} · last 90 readings`);
    } else if (key === 'advice') {
      write(CENSOR ? spct(p.twr, 1) : smoney(p.gain, 0), p.ready ? 'Since ' + shortDate(p.start) : 'Performance & benchmarks', tone(CENSOR ? p.twr : p.gain));
      if (CENSOR) label.textContent = 'Total return';
      trace(p.index?.slice(-90), 'Return index · last 90 readings');
    } else if (key === 'week') {
      const v = periodReturns(m).find(([k]) => k === '1W')?.[1];
      write(spct(v, 2), 'Trailing 7 days', tone(v)); trace(p.index?.slice(-7), 'Last 7 readings');
    } else if (key === 'income') {
      const inc = m.income.next12 || {};
      write(smoney(inc.net, 0), 'Next 12 months · net', tone(inc.net));
      trace((m.income.by_year || []).filter((x) => x.kind !== 'projected').map((x) => x.net), 'Annual net income through today');
    } else if (key === 'activity') {
      const today = Date.parse(m.today), days = Array(30).fill(0);
      for (const account of m.accounts) for (const trade of account.trades || []) {
        const age = (today - Date.parse(trade.date)) / 86400000;
        if (Number.isInteger(age) && age >= 0 && age < 30 && ['buy', 'sell'].includes(trade.side)) days[29 - age]++;
      }
      const count = days.reduce((a, b) => a + b, 0);
      write(count + (count === 1 ? ' trade' : ' trades'), 'Buys & sells · 30 days');
      if (count) trace(days, 'Daily buys and sells · last 30 days');
    }
    return link;
  }

  function home(page, m) {
    page.classList.add('wide', 'portfolio');
    const view = viewFor(m), large = window.innerWidth >= 2100, placedMap = large && m.positions.length > 0;
    const hero = heroCard(m), stats = $('.hstats', hero);
    const pins = pinsFor(m);
    const details = h('details', { class: 'summary-detail', open: !!ST.breakdown, ontoggle: (e) => { if (e.target.isConnected) ST.breakdown = e.target.open; } },
      h('summary', { 'aria-label': 'Balance breakdown' }), stats);
    // Keep headline figures readable when the explanatory rows are folded.
    const summary = $('summary', details);
    fill(summary, h('span', { class: 'ledger-toggle', text: 'Details' }),
      Array.from(stats.children, (cell, i) => {
        const title = $('.label', cell).textContent;
        const item = (text, value) => h('span', { class: 'ledger-item' }, h('small', { text }), value);
        if (!i && pins.includes('advice')) return item('Net deposits', h('span', { class: 'v', text: money(m.performance?.net_in, 0) }));
        if (title.startsWith('Income') && pins.includes('income')) return item('12mo dividends', h('span', { class: 'v', text: money(m.income.next12?.dividends, 0) }));
        return item(!i ? 'Gain' : title.startsWith('Income') ? '12mo income' : title, $('.v', cell).cloneNode(true));
      }));
    const graph = h('div', { class: 'worth-chart' });
    perfChart(graph, m, window.innerWidth < 700 ? 208 : large ? 366 : 286);
    hero.append(graph, details);
    const focus = h('section', { class: 'card focus' },
      h('div', { class: 'panel-head' }, h('h2', { text: 'Portfolio overview' }), h('a', { class: 'more', href: '/settings?view=dashboard', text: 'Edit' })),
      pins.map((k) => metric(k, m)));
    const compact = window.innerWidth <= 540;
    if (compact) graph.before(focus);
    const lead = h('div', { class: 'overview-row' + (placedMap ? ' with-map' : '') }, hero, compact ? null : focus, placedMap ? heatmap(m) : null);
    const strip = h('nav', { class: 'panels-nav', 'aria-label': 'Dashboard panels' },
      availableViews(m).map((k) => h('a', { href: '/?panel=' + k, text: homeViews[k], 'aria-current': k === view ? 'page' : null })));
    const row = h('div', { class: 'panel-bar' }, strip);
    const panels = [];
    if (view === 'holdings') {
      if (!placedMap && m.positions.length) panels.push(heatmap(m));
      if (openAccounts(m).length) panels.push(accountsCard(m));
      if (m.positions.length) panels.push(moversCard(m), allocationCard(m));
      else panels.push(card('Add holdings', h('p', { class: 'dim', text: 'Connect your brokerage or import a statement to start tracking your positions.' }),
        h('div', { class: 'chips' }, pageLink('accounts', 'route', 'Manage accounts'), pageLink('import', 'route', 'Import a statement'))));
    } else if (view === 'cash') {
      panels.push(incomeCard(m), comingCard(m), receivedCard(m));
      if (m.sells_options && inMenu('options', m)) panels.push(optionsCard());
    } else if (view === 'assets') {
      if (inMenu('assets', m)) panels.push(assetsCard(m));
      if (m.margin_on) panels.push(marginCard(m));
      panels.push(wealthCard(m));
    } else {
      if (inMenu('doom', m)) panels.push(doomCard(m));
      else if (inMenu('euphoria', m)) {
        const box = h('div', { class: 'dim', text: 'Loading' });
        panels.push(panel('Euphoria', ['/euphoria', 'Open dashboard'], box));
        getEuph(true).then((d) => fill(box, d?.now ? euphHead(d) : 'No data yet.')).catch(() => fill(box, 'Unavailable'));
      }
      if (inMenu('market', m)) panels.push(marketCard());
      panels.push(comingCard(m));
    }
    const visible = panels.filter(Boolean);
    const grid = h('div', { class: 'panel-grid ' + view + (placedMap ? ' mapped' : '') }, visible);
    if (!visible.length) grid.append(accountsCard(m));
    page.append(...alerts(m), lead, row, grid);
    if (inMenu('week', m)) lead.after(weekPeek());
  }

  // A quote record without a mark can still have a value filled in from cost.
  const pricedOption = (o) => !o.stale && o.quoted && isNum(o.pnl) && isNum(o.mark);
  const optionNote = (o) => o.stale && o.quoted && isNum(o.mark) ? oldPrice(o) : 'No quote';
  function positions(page, m) {
    const [key, dir] = ST.sort;
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Positions', helpIcon('Positions')), h('p', { class: 'sub', text: `${m.positions.length} holdings across ${openAccounts(m).filter((a) => a.rows).length} account(s), ${money(m.invested, 0)} invested` })),
      h('div', { class: 'chips' },
        h('button', { class: 'chip' + (ST.showAth ? ' on' : ''), text: 'From all-time high', title: 'Show how far each price is under its all-time high', onclick: () => {
          ST.showAth = !ST.showAth;
          if (ST.showAth) ST.sort = ['ath', -1]; else if (ST.sort[0] === 'ath') ST.sort = ['value', -1];
          render(); } }),
        h('input', { type: 'text', placeholder: 'Filter', value: ST.filter, oninput: (e) => { ST.filter = e.target.value.toUpperCase(); renderTable(); } }))));
    const holder = h('div', { class: 'card' });
    page.append(holder);
    function renderTable() {
      const rows = m.positions.filter((p) => !ST.filter || p.symbol.includes(ST.filter) || (p.name || '').toUpperCase().includes(ST.filter));
      const get = { symbol: (p) => p.symbol, value: (p) => p.value, day: (p) => p.day_change, gain: (p) => (CENSOR ? (isNum(p.gain_pct) ? p.gain_pct : -9) : isNum(p.gain) ? p.gain : -1e12), weight: (p) => p.weight, income: (p) => p.income, qty: (p) => p.qty, ath: (p) => (isNum(p.from_ath) ? p.from_ath : -9), m2: (p) => (isNum(p.vs_m2) ? p.vs_m2 : -9), price: (p) => p.price || 0, avg: (p) => p.avg_cost || 0 }[key] || ((p) => p.value);
      const priceCell = (p) => {
        if (p.price_source === 'statement') return h('div', {}, price(p.price), fsub(`Statement ${p.price_date}`));
        const d = h('div', {}, h('div', { text: noPrice(p) ? 'No price' : price(p.price) }),
          dayKnown(p) ? h('div', { class: tone(p.change_pct) + ' faint', style: 'font-size:12px', text: spct(p.change_pct / 100, 2) }) : null,
          isNum(p.ext_pct) && Math.abs(p.ext_pct) >= 0.01 ? h('div', { class: tone(p.ext_pct), style: 'font-size:11.5px', text: `${spct(p.ext_pct / 100, 2)} ${(m.extended || {}).session === 'pre' ? 'pre' : 'after'}` }) : null,
          p.est ? h('div', { class: tone(p.est.pct), style: 'font-size:11.5px', title: p.est.close ? `A spot fund, at what its coins are worth: its close at ${price(p.est.close)} moved by ${estFrom(p.est)} since${estDiv(p.est)}. Last trade ${price(p.est.last)}` : `Estimated from ${estFrom(p.est)} since the last trade at ${price(p.est.last)}${estDiv(p.est)}`, text: `${spct(p.est.pct, 2)} est.` }) : null);
        if (isNum(p.from_ath)) {
          d.addEventListener('pointermove', (ev) => showTip(ev.clientX, ev.clientY, p.symbol, athRows(p)));
          d.addEventListener('pointerleave', hideTip);
        }
        return d;
      };
      rows.sort((a, b) => (get(a) > get(b) ? 1 : get(a) < get(b) ? -1 : 0) * dir);
      const cols = [
        { label: 'Holding', key: 'symbol', get: (p) => h('div', {}, h('div', { class: 'sym', text: p.symbol }), h('div', { class: 'name', text: p.name }),
          p.accounts?.length ? fsub(p.accounts.map((a) => accountText(a, a.id)).join(', ')) : null) },
        { label: 'Shares', key: 'qty', r: true, m: !!ST.showAth, get: (p) => holdingQty(p.symbol, p.qty) },   // on a phone, From high takes its place
        { label: 'Price', key: 'price', r: true, m: true, get: priceCell },
        ST.showAth ? { label: 'From high', key: 'ath', r: true, get: (p) => (isNum(p.from_ath) ? h('div', {}, h('div', { text: p.from_ath > -0.005 ? 'at high' : spct(p.from_ath, 1) }), h('div', { class: 'faint', style: 'font-size:12px', text: price(p.ath) })) : '') } : null,
        { label: 'Value', key: 'value', r: true, get: (p) => noPrice(p) ? 'No price' : h('div', {}, h('div', { text: money(p.value, 0) }),
          !dayKnown(p) ? h('small', { class: 'warn', text: dayNote(p) }) : CENSOR ? null : h('div', { class: tone(p.day_change), style: 'font-size:12px', text: smoney(p.day_change, 0) })) },
        { label: 'Weight', key: 'weight', r: true, m: true, get: (p) => noPrice(p) ? '-' : pct(p.weight) },
        { label: 'Avg cost', key: 'avg', r: true, m: true, get: (p) => (p.avg_cost ? money(p.avg_cost) : h('span', { class: 'tag est', text: 'partial' })) },
        { label: 'Total gain', key: 'gain', r: true, get: (p) => noPrice(p) ? 'No price' : (isNum(p.gain) ? (CENSOR ? h('div', { class: tone(p.gain), text: spct(p.gain_pct) }) : h('div', {}, h('div', { class: tone(p.gain), text: smoney(p.gain, 0) }), h('div', { class: tone(p.gain), style: 'font-size:12px', text: spct(p.gain_pct) }))) : h('span', { class: 'faint', text: 'basis unknown' })) },
        m.m2 ? { label: 'vs M2', key: 'm2', r: true, m: true, get: (p) => (isNum(p.vs_m2) ? h('span', { class: tone(p.vs_m2), title: 'Value against what you paid, grown at the pace of M2 since each purchase', text: spct(p.vs_m2, 0) }) : '') } : null,
        { label: 'Income / yr', key: 'income', r: true, m: true, get: (p) => (p.income ? money(p.income, 0) : '') },
      ];
      fill(holder, table(cols.filter(Boolean), rows, { sortKey: key, sortDir: dir, onSort: (k) => { ST.sort = [k, ST.sort[0] === k ? -ST.sort[1] : k === 'symbol' ? 1 : -1]; render(); }, onRow: (p) => openSymbol(p.symbol) }));
    }
    renderTable();
    const opts = (m.options || {}).open || [];
    if (opts.length) page.append(h('section', { class: 'block' }, card('Open options', table([
      { label: 'Contract', get: (o) => h('div', {}, h('span', { class: 'mono', text: `${o.underlying} ${shortDate(o.expiry)} ${o.strike} ${o.right === 'C' ? 'call' : 'put'}` }), fsub(accountText(o))) },
      { label: 'Position', r: true, sort: (o) => o.qty, get: (o) => `${o.qty < 0 ? 'short' : 'long'} ${qty(Math.abs(o.qty))}` },
      { label: 'Opened for', r: true, get: (o) => money(-o.cost) },
      { label: 'Now', r: true, get: (o) => (o.status === 'open' ? (pricedOption(o) ? money(o.value) : optionNote(o)) : o.status) },
      { label: 'P/L', r: true, cls: (o) => o.status === 'open' && !pricedOption(o) ? 'faint' : tone(o.pnl), get: (o) => o.status === 'open' && !pricedOption(o) ? optionNote(o) : smoney(o.pnl) },
      { label: 'Stock', r: true, m: true, get: (o) => price(o.underlying_price) }], opts),
      h('p', { class: 'note', text: 'Contracts past their date that your latest export has not closed yet are shown as expired (or probably assigned if they finished in the money). The next upload settles them.' }))));
  }

  // ---- options: one dashboard. Selling on (Data and Settings): this week's menu, open contracts and the
  // record. Selling off (the default): open contracts and the record, with the (?) by the title saying where to turn it on.
  const MARKET_STATE = { REGULAR: 'market open', PRE: 'pre-market', POST: 'after hours', POSTPOST: 'market closed', CLOSED: 'market closed', PREPRE: 'market closed' };
  function sellSwitch(m) {
    const on = !!m.sells_options;
    return h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'I sell covered calls and cash-secured puts',
      onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
        try { await api('/api/sells-options', { json: { on: !on } }); await load(true); render(); }
        catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
  }
  // what an estimate is made from, in words: "Nasdaq-100 futures and Bitcoin"
  const estDiv = (e) => (e.div ? `, less the ${price(e.div)} dividend that goes ex ${shortDate(e.ex)}` : '') + (e.ex_bare ? `. It goes ex-dividend ${shortDate(e.ex_bare)} and the amount isn\u2019t known, so it may open lower` : '');
  const estFrom = (e) => e.factors.map(([f]) => ({ 'ES=F': 'S&P 500 futures', 'NQ=F': 'Nasdaq-100 futures', 'RTY=F': 'Russell 2000 futures', 'BTC-USD': 'Bitcoin', 'ETH-USD': 'Ether' }[f] || f)).join(' and ');
  function estCard(m) {
    const on = !!(m.app || {}).estimates;
    const sw = h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'Estimate prices while stock prices are paused',
      onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
        try { await api('/api/estimates', { json: { on: !on } }); await load(true); render(); }
        catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    return card('Overnight estimates',
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'While stock prices are paused (8 PM to 4 AM Eastern, weekends and holidays), estimate each holding from S&P 500, Nasdaq-100 and Russell 2000 futures, Bitcoin and Ether, the way it has moved with them over the last year. Net worth, the margin buffer and the Live chart then move overnight, marked as an estimate until real prices are back.' }), sw));
  }
  const COUNTRIES = [['', 'Read it from my accounts'], ['US', 'United States'], ['CA', 'Canada'], ['other', 'Somewhere else']];
  const COUNTRY_NAME = { US: 'the United States', CA: 'Canada', other: 'somewhere outside the United States and Canada' };
  function countryCard(m) {
    const picked = m.country_how === 'picked';
    const sel = h('select', { 'aria-label': 'Country', onchange: async () => {
      sel.disabled = true;
      try { await api('/api/country', { json: { country: sel.value } }); await load(true); render(); }
      catch (er) { sel.disabled = false; alert(er.message); }
    } }, COUNTRIES.map(([k, t]) => h('option', { value: k, text: t, selected: picked ? k === m.country : k === '' })));
    const how = picked ? `You picked ${COUNTRY_NAME[m.country]}.`
      : String(m.country_how || '').startsWith('found: ') ? `Your accounts look like ${COUNTRY_NAME[m.country]} (${m.country_how.slice(7)}).`
      : 'Nothing in your accounts says otherwise, so Basis assumes the United States.';
    return card('Country', h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: `${how} The Taxes page works out United States federal tax, so it shows only there. In Canada, a sale at a loss bought back within 30 days is a superficial loss rather than a wash sale. Amounts are in US dollars: anything held or paid in another currency is turned into dollars at that day's rate.` }), sel));
  }
  // Margin: on when the brokerage says an account uses it (or you switch it on). On, it lists what Basis reads from the
  // broker and what it still needs from you; off, the loan, leverage, buffer and margin call math leave every page.
  function marginSwitchCard(m) {
    const on = !!m.margin_on, how = String(m.margin_how || '');
    const sw = h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'I use margin',
      onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true;
        try { await api('/api/margin-on', { json: { on: !on } }); await load(true); render(); }
        catch (er) { b.disabled = false; alert(er.message); }
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    const said = how === 'picked' ? (on ? 'You turned it on.' : 'You turned it off.')
      : how.startsWith('found: ') ? `Turned on from your brokerage: ${how.slice(7)} uses margin.` : 'None of your accounts uses margin, so it is off.';
    const kids = [h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: `Turn this on if you borrow on margin. Basis then shows your loan, leverage and margin buffer, how far the market can fall before a margin call, and alerts when the buffer runs thin. Off, all of that stays out of view. ${said}` }), sw)];
    if (on) {
      const accts = (m.accounts || []).filter((a) => !a.closed && a.kind === 'taxable');      // retirement and crypto accounts can't borrow
      const step = (done, title, text, btn) => h('div', { class: 'mstep' + (done ? ' done' : '') }, h('i', { 'aria-hidden': 'true', text: done ? '\u2713' : '' }),
        h('div', {}, h('b', { text: title }), h('p', { text }), btn || null));
      const mgs = m.margin || [];
      const rated = mgs.length > 0 && mgs.every((x) => x.rate), rows = mgs.flatMap((x) => x.rows.filter((r) => r.why !== 'long option' && r.why !== 'short put held as cash'));
      const own = rows.filter((r) => r.why === 'your rate').length;
      const rateText = mgs.map((x) => `${marginName(m, x)}: ${x.rate ? pct(x.rate, 2) + ' a year' : 'rate needed'}`).join('. ');
      const alertCard = (m.app || {}).alerts ? 'Phone alerts' : canNotify() ? 'Notifications' : null;
      kids.push(h('div', { class: 'msteps' },
        step(mgs.length > 0, 'Which accounts borrow', mgs.length ? `${mgs.map((x) => marginName(m, x)).join(', ')}.` + (how.startsWith('found: ') ? ' Your brokerage says so.' : '') : 'Tick the account your loan is in.',
          h('div', { class: 'macct' }, accts.map((a) => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: !!a.is_margin, onchange: async (e) => {
            await api('/api/account/margin', { json: { id: a.id, margin: e.target.checked } }); await load(true); render();
          } }), ' ' + accountLabel(m.accounts, a))))),
        step(rated, 'Interest rate', rateText || 'Enter the rate your broker charges on each loan.',
          h('a', { class: 'btn small', href: '/risk', text: rated ? 'Change it' : 'Enter it' })),
        step(rows.length > 0 && own >= rows.length, 'Each stock\u2019s maintenance rate', rows.length ? `${own} of ${rows.length} holdings have your broker\u2019s rate; the rest count at 25%, scaled to your broker\u2019s total if you entered one. SnapTrade doesn\u2019t pass these along from your broker.` : 'Shows once the account has holdings.',
          h('button', { type: 'button', class: 'btn small', text: 'Paste your broker\u2019s table', onclick: () => goCard('Margin rates per stock') })),
        alertCard ? step(true, 'Margin call alert', 'An alert when the buffer falls under the line you pick.', h('button', { type: 'button', class: 'btn small', text: 'Pick the line', onclick: () => goCard(alertCard) })) : null));
    }
    return card('Margin', ...kids);
  }
  // an On/Off switch for a feature: posts {on} to url, then reads the model again
  function featSwitch(on, label, url, after) {
    return h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': label,
      onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
        try { await api(url, { json: { on: !on } }); if (after) after(); await load(true); render(); }
        catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
  }
  function bitcoinCard(m) {
    return card('Bitcoin tab',
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'For anyone holding Bitcoin, as coins, in spot funds like IBIT, or through companies that hold it like Strategy. Turn this on and a Bitcoin tab counts every sat you own (a company\u2019s after what it owes ahead of its shares), with your stack over time; if you sell options, covered calls on the bitcoin you hold in shares and what they have paid. It reads the figures iShares, Strategy and Twenty One publish, and CoinGecko\u2019s public list of companies that hold bitcoin.' }),
        featSwitch(!!m.bitcoin_on, 'Show the Bitcoin tab', '/api/bitcoin-on', () => { ST.btc = null; })));
  }
  // pages anyone can take out of the menu (server.py MENU_PAGES); the rest have a switch of their own or are core
  const MENU_OPT = [['advice', 'Basis Advising'], ['market', 'Market'], ['briefing', 'Briefing'], ['tax', 'Taxes'], ['assets', 'Assets Dashboard'],
    ['doom', 'Doom Dashboard'], ['euphoria', 'Euphoria Dashboard'], ['stock', 'Stock Analysis'], ['finder', 'Stock Finder'], ['week', 'Weekly Review']];
  function pagesCard(m) {
    const off = new Set(m.menu_hidden || []);
    const save = async () => { await api('/api/menu-pages', { json: { hidden: [...off] } }); await load(true); render(); };
    return card('Pages in the menu',
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: 'Untick a page you don\u2019t use to take it out of the menu. It still opens from links on other pages, and its alerts keep their own switches.' }),
      h('div', { class: 'pagechk' }, MENU_OPT.filter(([k]) => k !== 'tax' || !m.country || m.country === 'US').map(([k, t]) => h('label', { class: 'check' },
        h('input', { type: 'checkbox', checked: !off.has(k), onchange: (e) => {
          if (e.target.checked) off.delete(k); else off.add(k);
          save().catch((er) => alert(er.message));
        } }), ' ' + t))));
  }
  function sellCard(m) {
    return card('Selling options',
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'Turn this on if you sell covered calls on lots of 100 shares or cash-secured puts with your cash. The Options page then adds a menu of contracts to sell each week, the Monday menu alert starts, and the premium you collect joins your income projection.' }), sellSwitch(m)));
  }
  // one labeled number in a strip of four
  const mcell = (label, value, cls, note) => h('div', {}, h('span', { text: label }), h('b', { class: cls || '', text: value }), note ? h('em', { text: note }) : null);
  // a list that shows its first rows until opened
  function moreList(rows, n, make, what) {
    const box = h('div', {});
    const show = (all) => fill(box, make(all ? rows : rows.slice(0, n)), rows.length > n
      ? h('button', { class: 'btn small morerows', 'data-more': what, 'aria-expanded': String(all), text: all ? 'Show fewer' : `Show all ${rows.length} ${what}`, onclick: () => show(!all) }) : null);
    show(false);
    return box;
  }
  const fsub = (t) => h('div', { class: 'faint', style: 'font-size:12px', text: t });
  function openList(rows) {
    if (!rows.length) return h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'Nothing open right now.' });
    return h('div', { class: 'rows olist' }, rows.map((o) => h('div', { class: 'row' },
        h('div', { class: 'l' }, h('div', { class: 'sym', text: `${o.underlying} ${o.strike} ${o.right === 'C' ? 'call' : 'put'}` }),
          fsub(`${shortDate(o.expiry)}${accountText(o) ? ' in ' + accountText(o) : ''}, ${o.qty < 0 ? 'sold' : 'bought'} ${qty(Math.abs(o.qty))} for ${money(Math.abs(o.cost), 0)}`)),
        h('div', { class: 'r' }, h('div', { class: pricedOption(o) ? tone(o.pnl) : 'faint', text: pricedOption(o) ? smoney(o.pnl, 0) : optionNote(o) }),
          fsub(o.underlying_price ? `strike ${spct(o.strike / o.underlying_price - 1, 1)} from price` : '')))));
  }

  const WEEKDAY = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  const dayOf = (iso) => WEEKDAY[new Date(iso + 'T12:00:00').getDay()];
  function options(page, m) {
    const sell = !!m.sells_options, o = m.options || {}, k = o.kinds || {}, n = (x) => (x && x.n) || 0;
    const open = (o.open || []).filter((x) => x.status === 'open');
    const summary = (open) => {
      const quoted = open.filter(pricedOption);
      const openPnl = quoted.length ? quoted.reduce((a, x) => a + x.pnl, 0) : null;
      const old = open.filter((x) => x.stale && x.quoted && isNum(x.mark)).length;
      const missing = open.length - quoted.length - old;
      return tile('Open contracts', !open.length ? 'None' : quoted.length ? smoney(openPnl, 0) : 'No quotes', tone(openPnl),
        open.length ? `${qty(quoted.length)} position${quoted.length === 1 ? '' : 's'} priced`
          + (missing ? `, ${qty(missing)} without quotes` : '') + (old ? `, ${qty(old)} with old quotes` : '') : 'Nothing open');
    };
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Options', helpIcon(sell ? 'Options' : 'Options, selling off')),
        h('p', { class: 'sub', text: sell ? 'What to sell this week, what you have open, and every contract you have closed.' : 'Every option contract in your accounts: what is open now and every one you have closed.' })),
      sell ? h('button', { class: 'btn', text: 'Refresh chains', onclick: () => { menuChanged(); ST.refreshMenu = true; render(); } }) : null));
    if (!sell && !o.count && !open.length) {
      page.append(h('section', { class: 'block' }, card('Nothing here yet', h('p', { class: 'dim', style: 'margin:0', text: 'Option contracts you buy or sell show up here once your broker reports them: the ones open now at live quotes, and every one you close.' }))));
      return;
    }
    let openTile = summary(open);
    let contracts = openList(open);
    const updateOpen = (latest) => {
      const fresh = (latest.options?.open || []).filter((x) => x.status === 'open');
      openTile = replaceFigure(openTile, summary(fresh));
      contracts = replaceFigure(contracts, openList(fresh));
    };
    page.updateQuotes = updateOpen;
    const rec = optRecordParts(m);
    if (!sell) {
      const cut = new Date(m.today.slice(0, 7) + '-01T00:00:00Z'); cut.setUTCMonth(cut.getUTCMonth() - 11);
      const yr = (o.by_month || []).filter((r) => r.month >= cut.toISOString().slice(0, 7)).reduce((a, r) => a + r.pnl, 0);
      page.append(h('div', { class: 'grid g4' }, openTile,
        tile('All closed contracts', smoney(o.realized, 0), tone(o.realized), `${qty(o.count)} closed, ${pct(o.win_rate, 0)} at a profit`),
        tile('Last 12 months', smoney(yr, 0), tone(yr), 'closed in that time'),
        tile('Bought options', smoney(o.long_pnl, 0), tone(o.long_pnl), `${qty(n(k.bought))} contracts bought and closed`)));
      page.append(h('div', { class: 'odash split' }, h('div', { class: 'col' }, rec ? rec.chart : card('Closed contracts by month', h('p', { class: 'dim', style: 'margin:0', text: 'None closed yet.' })), rec ? rec.byStock : null),
        h('div', { class: 'col' }, card('Open contracts', contracts), rec ? rec.kind : null, rec ? rec.ended : null)));
      return;
    }
    const mo = (o.by_month || []).find((r) => r.month === m.today.slice(0, 7));
    page.append(h('div', { class: 'grid g4' },
      tile('Premium, last 12 months', smoney(o.short_ttm, 0), tone(o.short_ttm), `${qty(o.short_ttm_n)} contracts sold, kept after buy-backs`),
      tile('This month', smoney(mo ? mo.sold : 0, 0), tone(mo ? mo.sold : 0), 'kept on contracts closed'),
      tile('All closed contracts', smoney(o.realized || 0, 0), tone(o.realized), o.count ? `${qty(o.count)} closed, ${pct(o.win_rate, 0)} at a profit` : 'none closed yet'), openTile));
    const menuBox = h('div', {}, h('div', { class: 'loading', text: 'Reading option chains (a few seconds)' }));
    const skipBox = h('div', {}, h('div', { class: 'loading', text: 'Loading' }));
    page.append(h('div', { class: 'odash split' }, h('div', { class: 'card' }, ht('This week’s menu', 'Options menu'), menuBox),
      h('div', { class: 'col' }, card('Open contracts', contracts), card('Skip this week', skipBox))));
    if (rec) page.append(h('div', { class: 'odash split' }, h('div', { class: 'col' }, rec.chart, rec.byStock), h('div', { class: 'col' }, rec.ended, rec.kind)));
    fillMenu(menuBox, skipBox);
    page.updateQuotes = (latest) => {
      updateOpen(latest);
      menuBox.updateQuotes?.(latest);
    };
  }

  // one fetch of the menu for everything on the page that waits on it
  function currentMenu() {
    if (ST.menu && Date.now() >= ST.menuUntil) menuChanged();
    return ST.menu;
  }
  function getMenu() {
    if (currentMenu()) return Promise.resolve(ST.menu);
    if (!ST.menuP) {
      const gen = ST.menuGen;
      ST.menuP = api('/api/options' + (ST.refreshMenu ? '?refresh=1' : '')).catch((e) => ({ error: e.message })).then((d) => {
        if (gen !== ST.menuGen) return { error: 'Portfolio changed. Refresh for new prices.' };
        ST.menuP = null;
        if (!d.error) {
          ST.menu = d; ST.refreshMenu = false;
          ST.menuUntil = Date.now() + (ST.model?.sync?.session === 'regular' ? 600000 : 3600000);
        }
        return d;
      });
    }
    return ST.menuP;
  }
  function menuChanged() { ST.menu = null; ST.menuP = null; ST.menuGen = (ST.menuGen || 0) + 1; }
  async function fillMenu(box, skipBox) {
    const pending = getMenu(), gen = ST.menuGen;
    const mn = await pending;
    if (gen !== ST.menuGen || !box.isConnected) return;
    if (mn.error) { fill(box, h('div', { class: 'alert bad', text: mn.error })); fill(skipBox, h('p', { class: 'dim', style: 'margin:0', text: 'Not available.' })); return; }
    // The chain is a snapshot. Refresh its account buffer from the same prices as Margin.
    const strip = (model) => {
      const loan = mn.cushion && marginAccount(model, mn.cushion);
      const mg = loan && model.margin?.find((x) => marginAccount(model, x)?.id === loan.id);
      const biggest = mg?.rows.filter((r) => isNum(r.pct) && r.why !== 'long option')
        .reduce((a, r) => !a || r.value > a.value ? r : a, null);
      const cu = mg ? { ...mn.cushion, excess: mg.excess, symbol: biggest?.symbol,
        ten_pct: biggest ? biggest.value * .10 * (1 - biggest.pct) : null } : mn.cushion;
      return h('div', { class: 'mstrip' },
        mcell('Expiry', shortDate(mn.expiry), '', MARKET_STATE[mn.market] || mn.market),
        mcell('Target', `${mn.target[0]}-${mn.target[1]}% a week`, '', 'premium on the money held'),
        ...(model.margin_on ? [mcell('Margin cushion', cu ? money(cu.excess, 0) : '-', cu ? tone(cu.excess) : '', cu ? accountText(cu) : ''),
          mcell(cu?.symbol ? `If ${cu.symbol} moves 10%` : 'A 10% move', isNum(cu?.ten_pct) ? money(cu.ten_pct, 0) : '-', '', 'change in the cushion')] : []));
    };
    let stats = strip(ST.model || {});
    box.updateQuotes = (latest) => { stats = replaceFigure(stats, strip(latest)); };
    const kindTag = (r) => h('span', { class: 'tag ' + (['bid', 'ask'].includes(r.premium_kind) ? '' : 'est'), text: r.premium_kind });
    const free = (mn.cash || []).filter((a) => a.free >= 1);
    const cols = [
      { label: 'Stock', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub((r.right === 'C' ? 'call' : 'put') + (r.contracts > 1 ? ` x${qty(r.contracts)}` : '') + `, ${shortDate(r.expiry)}` + (accountText(r) ? `, ${accountText(r)}` : ''))) },
      { label: 'Strike', r: true, get: (r) => h('div', {}, h('div', { text: price(r.strike) }), fsub(`${spct(r.distance, 1)} from price`)) },
      { label: 'Premium', r: true, get: (r) => h('div', {}, h('div', { text: price(r.premium) }), kindTag(r), isNum(r.limit) ? fsub(`limit to try ${price(r.limit)}`) : null) },
      { label: 'Per week', r: true, get: (r) => h('div', {}, h('div', { text: pct(r.week, 2) }), fsub(`${money(r.credit, 0)} on ${money(r.collateral * r.contracts, 0)}`)) },
      { label: 'Delta', r: true, m: true, get: (r) => (isNum(r.delta) ? r.delta.toFixed(2) : '-') },
      { label: 'Why', cls: () => 'why', sort: false, get: (r) => r.reason }];
    const group = (title, hint, rows, tbl) => [h('div', { class: 'osub' }, h('h3', { text: title }), h('em', { text: hint })),
      rows.length ? h('div', { class: 'opt-table' }, tbl || table(cols, rows)) : h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'Nothing passes your rules this week.' })];
    const longs = mn.long || [], longCalls = longs.filter((x) => x.strategy === 'call'), collars = longs.filter((x) => x.strategy === 'collar');
    fill(box,
      stats,
      mn.generated ? fsub(`Option quotes as of ${mn.generated.replace('T', ' ')}. Use Refresh chains to check again.`) : null,
      mn.cash ? h('p', { class: 'faint ocash', text: free.length
        ? `Room to secure puts: ${free.map((a) => `${money(a.free, 0)} in ${accountText(a, a.id)}`).join(', ')}. Each put is sized to one account.`
        : 'No account has room to secure a put this week, so there are none.' }, helpIcon('Cash for puts')) : null,
      ...mn.notes.map((x) => h('div', { class: 'alert', style: 'margin:12px 0 0' }, icon(WARN_ICON), h('div', { text: x }))),
      ...group('Covered calls', 'a safe strike at or above your cost, and the highest at 0.30 delta or less that pays your target', mn.calls),
      ...group('Cash-secured puts at support', 'at or under a swing low or the 50 or 200-day average', mn.puts),
      ...(longCalls.length ? group('30-45 day calls', 'instead of weeklies, on your biggest holdings', longCalls) : []),
      ...(collars.length ? group('Hedge a big holding (collar)', 'sell a call, buy a put: a floor and a cap', collars, table([
        { label: 'Stock', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(shortDate(r.expiry) + (accountText(r) ? `, ${accountText(r)}` : ''))) },
        { label: 'Sell call', r: true, get: (r) => `${price(r.call_strike)} @ ${price(r.call_premium)}` },
        { label: 'Buy put', r: true, get: (r) => `${price(r.put_strike)} @ ${price(r.put_premium)}` },
        { label: 'Net', r: true, cls: (r) => tone(r.credit), get: (r) => smoney(r.credit, 0) },
        { label: 'Why', cls: () => 'why', sort: false, get: (r) => r.reason }], collars)) : []),
      h('p', { class: 'note', style: 'margin-top:14px', text: `Built ${new Date(mn.generated).toLocaleString()}. Every premium is the bid, what a sale gets now; a limit to try is the middle of a tight bid and ask. "estimate" is Black-Scholes from the volatility near the money (when the market is closed), "last" is the last trade. A contract nobody bids on is left out. Check your broker's quote before selling.` }));
    fill(skipBox, mn.skips.length ? moreList(mn.skips, 6, (rows) => h('div', { class: 'rows' }, rows.map((x) => h('div', { class: 'row skiprow' },
      h('div', { class: 'l' }, h('div', {}, h('b', { class: 'sym', text: x.symbol }), h('span', { class: 'faint', text: ` ${x.side}` })), fsub(x.reason))))), 'skips')
      : h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'Nothing skipped this week.' }));
  }

  // the record: every closed contract by month, by how it ended, by kind and by stock
  function optRecordParts(m) {
    const o = m.options || {}, k = o.kinds || {}, oc = o.outcomes || {}, n = (x) => (x && x.n) || 0;
    if (!o.count) return null;
    const bm = o.by_month || [], c = h('div', { class: 'chart' });
    requestAnimationFrame(() => barChart(c, { months: bm.map((r) => r.month), values: bm.map((r) => r.pnl), colorFn: (v) => (v >= 0 ? 'var(--up)' : 'var(--down)'), fmt: smoney, toneTip: true, name: 'All contracts', height: 230,
      extraTip: (i) => [{ label: 'Selling', value: smoney(bm[i].sold, 0), cls: tone(bm[i].sold) }, { label: 'Buying', value: smoney(bm[i].bought, 0), cls: tone(bm[i].bought) }] }));
    const row = (label, x) => h('div', { class: 'kv' }, h('span', { text: `${label} (${qty(n(x))})` }), h('span', { class: tone((x || {}).pnl), text: smoney((x || {}).pnl || 0, 0) }));
    return {
      chart: card('Closed contracts by month', c),
      ended: n(k.calls) + n(k.puts) ? card('How sold contracts ended', row('Expired worthless', oc.expired), row('Bought back', oc['bought back']), row('Assigned', oc.assigned),
        h('p', { class: 'note', text: 'Assigned counts the premium only, not what the shares did after.' })) : null,
      kind: card('By kind', row('Calls sold', k.calls), row('Puts sold', k.puts), row('Bought', k.bought)),
      byStock: card('Options by stock', table([
        { label: 'Stock', get: (x) => h('span', { class: 'sym', text: x.symbol }) },
        { label: 'Contracts', r: true, m: true, get: (x) => qty(x.n) },
        { label: 'Selling', r: true, cls: (x) => tone(x.sold), get: (x) => (x.sold ? smoney(x.sold, 0) : '') },
        { label: 'Buying', r: true, cls: (x) => tone(x.bought), get: (x) => (x.bought ? smoney(x.bought, 0) : '') },
        { label: 'Net', r: true, cls: (x) => tone(x.pnl), get: (x) => smoney(x.pnl, 0) }], o.by_underlying || [], { limit: 10, what: 'stocks', onRow: (x) => openSymbol(x.symbol) })) };
  }

  function income(page, m) {
    const inc = m.income, n12 = inc.next12 || {};
    const loanRate = m.margin?.length === 1 ? n12.margin_rate : null;
    page.append(h('h1', { text: 'Income' }), h('p', { class: 'sub', text: inc.note }));
    // The server totals include payments beyond the rows sent for display.
    const up = (inc.upcoming || []).filter((u) => u.pay >= m.today);
    const end30 = new Date(Date.parse(m.today) + 30 * 864e5).toISOString().slice(0, 10);
    const nextPay = up.find((u) => u.pay < end30);
    const next30 = inc.next30;
    page.append(h('div', { class: 'grid g4' },
      tile('Dividends, next 12 months', money(inc.annual, 0), '', `about ${money(inc.monthly, 0)} a month on what you hold now`),
      tile('Received, last 12 months', money(inc.received_ttm, 0), '', 'dividends, in-lieu and return of capital'),
      tile('Next 30 days', money(next30, 0), '', nextPay ? `${inc.next30_count} payment${inc.next30_count === 1 ? '' : 's'}. Next is ${nextPay.symbol} on ${shortDate(nextPay.pay)}` : next30 ? 'Payment dates unavailable' : 'No payments expected'),
      tile('Dividend growth', isNum(n12.dividend_growth) ? spct(n12.dividend_growth, 1) : '-', '', 'a year, each holding’s own, weighted by what it pays')));
    const cal = h('div', { class: 'chart' }), c1 = h('div', { class: 'chart' });
    const rec = inc.received_by_month || [];
    const divv = rec.map((r) => (r.dividend || 0) + (r.dividend_in_lieu || 0) + (r.return_of_capital || 0));
    const optv = rec.map((r) => r.options || 0);
    const intv = rec.map((r) => r.margin_interest || 0);
    page.append(h('section', { class: 'block grid g2' }, card('Projected dividends by month', cal), card('Dividends received', c1)));
    requestAnimationFrame(() => {
      barChart(cal, { months: inc.calendar.map((c) => c.month), values: inc.calendar.map((c) => c.amount), color: 'var(--s-blue)', name: 'Projected' });
      barChart(c1, { months: rec.map((r) => r.month), values: divv, color: 'var(--s-blue)', name: 'Received',
        extraTip: (i) => [{ label: 'paid while lent out', value: money(rec[i].dividend_in_lieu || 0) }, { label: 'return of capital', value: money(rec[i].return_of_capital || 0) }] });
    });
    const bySym = Object.values(inc.by_symbol).sort((a, b) => b.annual - a.annual);
    page.append(h('section', { class: 'block grid g2', style: 'align-items:start' },
      card('Coming payments', up.length ? table([
        { label: 'Pay date', get: (u) => shortDate(u.pay) },
        { label: 'Holding', get: (u) => h('span', { class: 'sym', text: u.symbol }) },
        { label: 'Ex-date', r: true, m: true, get: (u) => shortDate(u.ex) },
        { label: 'Amount', r: true, get: (u) => money(u.amount) },
        { label: '', get: (u) => h('span', { class: 'tag ' + (u.declared ? 'good' : 'est'), text: u.declared ? 'declared' : 'estimate' }) }], up, { limit: 12, what: 'payments' }) : h('p', { class: 'dim', text: 'No payments in the next two months.' })),
      card('By holding', table([
        { label: 'Holding', get: (x) => h('span', { class: 'sym', text: x.symbol }) },
        { label: 'Per year', r: true, get: (x) => money(x.annual) },
        { label: 'Yield', r: true, get: (x) => pct(x.yield, 2) },
        { label: 'Pays', r: true, m: true, sort: (x) => x.payments_per_year, get: (x) => ({ 1: 'yearly', 2: 'twice a year', 4: 'quarterly', 12: 'monthly', 52: 'weekly' }[Math.round(x.payments_per_year)] || `${x.payments_per_year}x a year`) },
        { label: 'Last', r: true, m: true, get: (x) => (x.last_amount ? `${price(x.last_amount, 4)} ${shortDate(x.last_ex)}` : '') }], bySym, { onRow: (x) => openSymbol(x.symbol), limit: 12, what: 'holdings' }))));

    // everything together: dividends, option premium and margin interest
    const mi = (m.costs || {}).ttm || {};
    page.append(h('h2', { class: 'section-title', text: 'All income' }),
      h('p', { class: 'sub', text: 'Dividends, the premium from options you sell and what the margin loan costs, together.' }));
    page.append(h('div', { class: 'grid g4' },
      tile('All income, next 12 months', smoney(n12.net, 0), tone(n12.net), n12.selling ? 'dividends, option premium at last year’s pace, less today’s loan interest' : 'dividends less today’s loan interest'),
      tile('Option premium, last 12 months', smoney(n12.options_ttm || 0, 0), tone(n12.options_ttm), 'kept on contracts sold and closed'),
      tile('Margin interest, last 12 months', money(mi.margin_interest || 0, 0), mi.margin_interest ? 'down' : '', isNum(n12.interest) ? n12.interest === 0 ? 'No interest expected on today’s loan' : `about ${money(-n12.interest, 0)} over the next 12 months` : 'what the loan cost'),
      tile('Dividends against interest', isNum(n12.interest) && n12.interest ? `${(inc.annual / -n12.interest).toFixed(1)}x` : '-', '', 'what dividends pay for each dollar of interest')));
    const c2 = h('div', { class: 'chart' }), c3 = h('div', { class: 'chart' });
    page.append(h('section', { class: 'block grid g2' }, card('Options sold, by month', c2), card('Margin interest paid, by month', c3)));
    requestAnimationFrame(() => {
      barChart(c2, { months: rec.map((r) => r.month), values: optv, colorFn: (v) => (v >= 0 ? 'var(--up)' : 'var(--down)'), name: 'Premium kept', fmt: smoney, toneTip: true, height: 180 });
      barChart(c3, { months: rec.map((r) => r.month), values: intv.map((v) => -v), color: 'var(--down)', name: 'Interest', height: 180 });
    });
    const yrs = inc.by_year || [];
    const ybox = h('div', { class: 'chart' });
    const yrows = yrs.filter((b) => b.dividends || b.options || b.interest || b.kind === 'projected');
    page.append(h('section', { class: 'block grid g2' },
      card('Income by year', h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: `Past years are what came in. ${m.today.slice(0, 4)} is so far plus the rest of the year at today’s pace; later years are projected from today’s holdings with each one’s own dividend growth, ${n12.selling ? 'option premium at the last 12 months’ pace' : 'no option premium (selling options is off)'}, and interest on current loans${loanRate ? ` (about ${pct(loanRate, 1)} a year)` : ''}.` }), ybox),
      card('By year, in numbers', table([
        { label: 'Year', get: (b) => h('span', {}, String(b.year), b.kind === 'projected' ? h('span', { class: 'tag est', style: 'margin-left:6px', text: 'projected' }) : b.kind === 'so far' ? h('span', { class: 'tag', style: 'margin-left:6px', text: 'so far' }) : null) },
        { label: 'Dividends', r: true, get: (b) => money(b.dividends + (b.rest_dividends || 0), 0) },
        { label: 'Options', r: true, cls: (b) => tone(b.options), get: (b) => smoney(b.options + (b.rest_options || 0), 0) },
        { label: 'Interest', r: true, get: (b) => money(b.interest + (b.rest_interest || 0), 0) },
        { label: 'Other', r: true, m: true, get: (b) => money(b.other || 0, 0) },
        { label: 'Net', r: true, cls: (b) => tone(b.net), get: (b) => smoney(b.net + (b.rest_dividends || 0) + (b.rest_options || 0) + (b.rest_interest || 0), 0) }], yrows))));
    requestAnimationFrame(() => barChart(ybox, { labels: yrows.map((b) => String(b.year)), values: yrows.map((b) => b.net + (b.rest_dividends || 0) + (b.rest_options || 0) + (b.rest_interest || 0)),
      colorFn: (v, i) => (yrows[i].kind === 'projected' ? 'rgba(57,135,229,0.45)' : v >= 0 ? 'var(--s-blue)' : 'var(--down)'), name: 'Net income', fmt: smoney, toneTip: true, height: 220,
      tipTitle: (i) => `${yrows[i].year}${yrows[i].kind === 'projected' ? ' (projected)' : ''}`,
      extraTip: (i) => [{ label: 'Dividends', value: money(yrows[i].dividends + (yrows[i].rest_dividends || 0), 0) }, { label: 'Options', value: smoney(yrows[i].options + (yrows[i].rest_options || 0), 0) }, { label: 'Interest', value: money(yrows[i].interest + (yrows[i].rest_interest || 0), 0) }] }));
    page.append(h('section', { class: 'block' }, card('Income received (statement)', table([
      { label: 'Date', get: (r) => shortDate(r.date) },
      { label: 'Holding', get: (r) => r.symbol || '' },
      { label: 'Account', get: (r) => accountText(r) },
      { label: 'Type', get: (r) => ({ dividend: 'Dividend', dividend_in_lieu: 'Paid while lent out', return_of_capital: 'Return of capital', interest: 'Interest', bonus: 'Bonus', stock_lending: 'Stock lending', cash_in_lieu: 'Cash in lieu' }[r.sub] || r.sub) },
      { label: 'Shares', r: true, m: true, get: (r) => (r.shares ? qty(r.shares) : '') },
      { label: 'Amount', r: true, get: (r) => money(r.amount) }], inc.received_rows, { limit: 80, what: 'payments' }))));
  }

  // the report card, you against VOO, QQQM and M2, and what you hold: the analysis half of Basis Advising
  function analysisParts(m) {
    const p = m.performance, g = m.grades, d = m.diversification, out = {};
    // report card
    const items = Object.entries(g.items || {});
    out.report = h('div', { class: 'report', id: 'report' },
      h('div', { class: 'card gpa' }, h('div', { class: 'label', text: 'Overall' }), h('div', { class: 'letter g-' + (g.overall || 'C'), text: g.overall || '-' }), h('div', { class: 'dim', style: 'font-size:13px;margin-top:6px', text: isNum(g.gpa) ? `${g.gpa.toFixed(1)} of 4.0` : '' })),
      h('div', { class: 'grades' }, items.map(([k, x]) => h('div', { class: 'card grade-card' },
        h('div', { class: 'top' }, h('span', { class: 'label', text: x.label }), h('span', { class: 'letter s g-' + x.grade, text: x.grade })),
        h('div', { style: 'font-size:14px;margin-top:6px', text: x.text }), h('div', { class: 'why', text: m.grade_rules[k] })))));
    if (p.ready) {
      const voo = p.bench.VOO || {}, q = p.bench.QQQM || {}, m2b = p.bench.M2 || {};
      const over = (a) => (isNum(a) && isNum(m2b.annual) ? h('span', { class: tone(a - m2b.annual), text: spct(a - m2b.annual) }) : '-');
      const rows = [
        ['Total return (time-weighted)', spct(p.twr), spct(voo.twr), spct(q.twr), spct(m2b.twr)],
        ...(p.years >= 1 ? [['Per year', spct(p.annual), spct(voo.annual), spct(q.annual), spct(m2b.annual)]] : []),
        ...(p.bench.M2 ? [[p.years >= 1 ? 'Per year, above M2' : 'Above M2 so far', over(p.annual), over(voo.annual), over(q.annual), '']] : []),
        ['Ending value with the same deposits', money(p.final, 0), end(voo), end(q), money(m2b.final, 0)],
        ['Sharpe ratio', fx(p.stats.sharpe), fx(voo.stats && voo.stats.sharpe), fx(q.stats && q.stats.sharpe)],
        ['Sortino ratio', fx(p.stats.sortino), fx(voo.stats && voo.stats.sortino), fx(q.stats && q.stats.sortino)],
        ['Volatility per year', pct(p.stats.vol), pct(voo.stats && voo.stats.vol), pct(q.stats && q.stats.vol)],
        ['Largest drop from a high', pct(p.stats.max_dd), pct(voo.stats && voo.stats.max_dd), pct(q.stats && q.stats.max_dd)],
        ['Best day', spct(p.stats.best_day, 2), spct(voo.stats && voo.stats.best_day, 2), spct(q.stats && q.stats.best_day, 2)],
        ['Worst day', spct(p.stats.worst_day, 2), spct(voo.stats && voo.stats.worst_day, 2), spct(q.stats && q.stats.worst_day, 2)]];
      function fx(v) { return isNum(v) ? v.toFixed(2) : '-'; }
      function end(b) { return b.incomplete ? 'Incomplete' : money(b.final, 0); }
      const gone = (q.missing || []).filter((d) => d !== m.today).length;
      const chart = h('div', { class: 'card' });
      out.vs = h('section', { class: 'block grid g2', id: 'vs' },
        card(`You vs VOO, QQQM and M2 since ${shortDate(p.start)}`, table([{ label: '', get: (r) => r[0] }, { label: 'You', r: true, get: (r) => r[1] }, { label: 'VOO', r: true, get: (r) => r[2] }, { label: 'QQQM', r: true, get: (r) => r[3] },
          ...(p.bench.M2 ? [{ label: 'M2', r: true, get: (r) => (r[4] == null ? '' : r[4]) }] : [])], rows),
          h('div', { style: 'margin-top:12px' },
            h('div', { class: 'kv' }, h('span', { text: 'Money-weighted return (your timing)' }), h('span', { class: tone(p.irr), text: spct(p.irr) })),
            h('div', { class: 'kv' }, h('span', { text: 'Beta to VOO' }), h('span', { text: isNum(p.beta) ? p.beta.toFixed(2) : '-' })),
            h('div', { class: 'kv' }, h('span', { text: 'Correlation to VOO' }), h('span', { text: isNum(p.correlation) ? p.correlation.toFixed(2) : '-' })),
            h('div', { class: 'kv' }, h('span', { text: 'Alpha per year' }), h('span', { class: tone(p.alpha), text: spct(p.alpha) })),
            h('div', { class: 'kv' }, h('span', { text: 'Largest drop' }), h('span', { text: p.stats.dd_peak ? `${shortDate(p.stats.dd_peak)} to ${shortDate(p.stats.dd_trough)}` : '-' })),
            p.note ? h('p', { class: 'note', text: p.note }) : null,
            gone ? h('p', { class: 'note', text: `QQQM has no price on ${gone} of these days. Its total carries across them, and its daily figures leave them out.${q.incomplete ? ' Money moved on one of them, so its ending value is incomplete.' : ''}` }) : null)),
        chart);
      out.drawChart = () => perfChart(chart, m, 320);
    }
    if (d.ready) {
      const links = d.links || {};
      out.holdings = h('section', { class: 'block grid g3 stack', id: 'holdmix' },
        card('Sectors (funds looked through)', hbars(d.sectors.slice(0, 14), pct, sectorColor)),
        card('Asset types', hbars(d.classes, pct, (x) => TYPE_COLORS[x.name] || 'var(--s-ref)'),
          h('div', { style: 'margin-top:14px' },
            h('div', { class: 'kv' }, h('span', { text: 'Effective number of holdings' }), h('span', { text: d.effective_n.toFixed(1) })),
            h('div', { class: 'kv' }, h('span', { text: 'Holdings' }), h('span', { text: d.count })),
            h('div', { class: 'kv' }, h('span', { text: 'Largest holding' }), h('span', { text: pct(d.top1) })),
            h('div', { class: 'kv' }, h('span', { text: 'Top 5 / top 10' }), h('span', { text: `${pct(d.top5, 0)} / ${pct(d.top10, 0)}` })),
            h('div', { class: 'kv' }, h('span', { text: 'Average correlation between holdings' }), h('span', { text: isNum(d.avg_corr) ? d.avg_corr.toFixed(2) : '-' })),
            h('div', { class: 'kv' }, h('span', { text: 'Diversification ratio' }), h('span', { text: isNum(d.div_ratio) ? d.div_ratio.toFixed(2) : '-' })))),
        card('What moves together', ...Object.entries(links).map(([k, v]) => h('div', { style: 'margin-bottom:14px' },
          h('div', { class: 'kv' }, h('span', { text: `Moves with ${k} (correlation 0.6+)` }), h('span', { text: pct(v.weight, 0) })),
          h('div', { class: 'dim', style: 'font-size:13px', text: v.symbols.slice(0, 10).map((x) => x.symbol).join(', ') || 'none' }))),
          h('h3', { text: 'Most alike pairs, last 6 months', style: 'margin-top:8px' }),
          h('div', {}, (d.most_alike || []).map((x) => h('div', { class: 'kv' }, h('span', { class: 'mono', text: `${x.a} + ${x.b}` }), h('span', { text: x.corr.toFixed(2) }))))));
    }
    return out;
  }

  async function doomSection(box) {
    const d = await getDoom(false).catch((e) => ({ error: e.message }));
    if (!box.isConnected) return;
    if (!d || d.error || !d.now) { fill(box, h('div', { class: 'alert', text: (d && d.error) || 'No doom score data yet.' })); return; }
    const now = d.now, marks = d.marks, comps = d.components;
    // 1. today, the scale, the groups, today against the remembered bottoms
    const top = h('div', { class: 'grid g2 stack' },
      h('div', { class: 'card' }, ht('Doom score'), doomHead(d, true), doomGauge(d), doomGroups(d),
        h('p', { class: 'dim', style: 'font-size:13.5px;margin:14px 0 0', text: doomLine(d) }), doomButton(d)),
      h('div', { class: 'card' }, ht('Today against past bottoms'), doomCompare(d),
        h('div', { class: 'dnotes' }, marks.map((mk) => h('p', {}, h('b', { text: `${mk.name}, ${longDate(mk.date)}. ` }), mk.note || '')))));
    // 2. history
    const range = ST.doomRange || '5Y';
    const chips = h('div', { class: 'chips' }, ['1Y', '2Y', '5Y', 'All'].map((k) => h('button', { class: 'chip' + (range === k ? ' on' : ''), text: k === 'All' ? 'Since 2010' : k, onclick: () => { ST.doomRange = k; render(); } })));
    const hs = d.history, back = { '1Y': 366, '2Y': 731, '5Y': 1827 }[range];
    let i0 = 0;
    if (back) { const s0 = new Date(Date.now() - back * 864e5).toISOString().slice(0, 10); i0 = Math.max(0, hs.dates.findIndex((x) => x >= s0)); }
    const chartBox = h('div', { class: 'chart' });
    const histCard = h('div', { class: 'card' }, h('div', { class: 'head' }, ht('Doom score over time', null, { style: 'margin:0' }), chips),
      h('div', { class: 'legend' }, h('span', {}, mkKey('var(--s-doom)'), 'Doom score'), h('span', {}, mkKey('var(--gold)', true), 'Past bottoms'), h('span', {}, h('i', { class: 'dash' }), 'Today’s level'), h('span', {}, mkKey('rgba(229,72,77,0.16)', true), 'Panic (80 and up)')),
      chartBox);
    // 3. every reading, today against each bottom
    const fmtRaw = (c, snap) => {
      const x = snap.components[c.key]; if (!x || !isNum(x.raw)) return '-';
      if (c.unit === 'index') return x.raw.toFixed(0);
      if (c.unit === 'level') return x.raw.toFixed(1);
      if (c.unit === 'ratio') return x.raw.toFixed(2);
      if (c.unit === 'pctpt') return x.raw.toFixed(2) + '%';
      if (c.unit === 'pct') return spct(x.raw, 1);
      const pe = snap.pe[c.key === 'spx_pe' ? 'spx' : 'ndx'];
      return `${isNum(pe) ? pe.toFixed(1) : '-'} (${spct(x.raw - 1, 0)})`;
    };
    const cell = (raw, score) => h('div', { class: 'dcell' }, h('span', { text: raw }), isNum(score) ? (() => { const b = h('b', { class: 'mono', text: dnum(score) }); b.style.background = doomColor(score); return b; })() : null);
    const snaps = [now, ...marks];
    const rows = [{ kind: 'total', name: 'Doom score' }];
    for (const gr of d.groups) {
      rows.push({ kind: 'group', key: gr.key, name: `${gr.name} (${Math.round(gr.weight * 100)}%)` });
      comps.filter((c) => c.group === gr.key).forEach((c) => rows.push({ kind: 'comp', c, name: c.name }));
    }
    rows.push({ kind: 'you', name: 'Your portfolio from its high (not scored)' });
    const cols = [{ label: 'Reading', get: (r) => h('span', { class: r.kind === 'comp' ? 'dim' : '', style: r.kind === 'comp' ? 'padding-left:12px' : 'font-weight:600', text: r.name }) },
      ...snaps.map((sn, k) => ({ label: k === 0 ? 'Today' : `${sn.name}, ${shortDate(sn.date)}`, r: true, get: (r) => {
        if (r.kind === 'total') return cell('', sn.score);
        if (r.kind === 'group') return cell('', sn.groups[r.key]);
        if (r.kind === 'you') return isNum(sn.you_dd) ? spct(sn.you_dd, 1) : '-';
        return cell(fmtRaw(r.c, sn), (sn.components[r.c.key] || {}).score);
      } }))];
    const cmpCard = h('div', { class: 'card' }, ht('Every reading, today against past bottoms'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: 'Each cell is the reading and its 0 to 100 fear score. P/E rows show the estimated P/E and how far it sits from its own 10-year median.' }),
      (() => { const t = table(cols, rows, { pin: (r) => r.kind !== 'comp' }); t.classList.add('dtable'); return t; })());
    // 4. what happened after readings like today's
    const b = d.base, eps = d.episodes || [], off = (e, k) => (e.counted[k] ? '' : 'faint');
    const epCard = h('div', { class: 'card' }, ht(`After the score first reached ${d.level}`, 'After the score first reached'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: b ? `${b.count} times since 2010, a new time only after 40 trading days below it. Everything is measured from the next close, returns with dividends. Where the time after one overlaps an earlier one, it is left out of the counts and gray in the list. Past results only, not a forecast.` : 'Not enough history at this level.' }),
      b ? table([
        { label: 'S&P 500', get: (r) => r[0] },
        { label: `After ${b.level} or more`, r: true, get: (r) => r[1] },
        { label: 'Any day since 2010', r: true, get: (r) => r[2] }], [
        ['Fell at least 10% within six months', oddsCount(b.fell10, b.n_6m), share(b.any.fell10, b.any.n_6m)],
        ['Median deepest fall within six months', oddsMed(b.median_fall, b.n_6m), oddsMed(b.any.median_fall, b.any.n_6m)],
        ['Median three months later', oddsMed(b.median_3m, b.n_3m), oddsMed(b.any.median_3m, b.any.n_3m)],
        ['Higher a year later', oddsCount(b.up_12m, b.n_12m), share(b.any.up_12m, b.any.n_12m)],
        ['Median a year later', oddsMed(b.median_12m, b.n_12m), oddsMed(b.any.median_12m, b.any.n_12m)]], { sort: false, id: 'doom:odds' }) : null,
      h('div', { style: 'height:16px' }),
      table([
        { label: 'First reached', get: (e) => shortDate(e.date) + (e.complete ? '' : ' (still going)') },
        { label: 'What it was', get: (e) => h('span', { class: 'dim', text: e.name || '' }) },
        { label: 'Score then', r: true, get: (e) => dnum(e.score) },
        { label: 'Highest in 6 months', r: true, get: (e) => `${dnum(e.peak_score)} on ${shortDate(e.peak_date)}` },
        { label: 'S&P 500 fell further', r: true, sort: (e) => (isNum(e.further_drop) ? e.further_drop : 1), cls: (e) => off(e, '126') || (e.further_drop < -0.0005 ? 'down' : ''), get: (e) => (!isNum(e.further_drop) ? 'not yet' : e.further_drop < -0.0005 ? spct(e.further_drop, 1) : 'none') },
        { label: 'Days to low', r: true, m: true, get: (e) => (isNum(e.days_to_low) ? String(e.days_to_low) : 'not yet') },
        { label: '3 months later', r: true, cls: (e) => off(e, '63') || tone(e.fwd['63']), get: (e) => (isNum(e.fwd['63']) ? spct(e.fwd['63'], 1) : b && !b.any.n_3m ? 'not available' : 'not yet') },
        { label: '1 year later', r: true, cls: (e) => off(e, '252') || tone(e.fwd['252']), get: (e) => (isNum(e.fwd['252']) ? spct(e.fwd['252'], 1) : b && !b.any.n_12m ? 'not available' : 'not yet') }], [...eps].reverse()));
    const pk = d.peaks || [];
    const pkCard = h('div', { class: 'card' }, ht('Every panic since 2010'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: 'The most fearful day of each stretch at 80 or above, what was going on, and what the S&P 500 did after it.' }),
      table([
        { label: 'Day', get: (x) => shortDate(x.date) },
        { label: 'What it was', get: (x) => h('span', { class: 'dim', text: x.name || '' }) },
        { label: 'Score', r: true, get: (x) => dnum(x.score) },
        { label: '3 months later', r: true, cls: (x) => tone(x.fwd['63']), get: (x) => (isNum(x.fwd['63']) ? spct(x.fwd['63'], 1) : '-') },
        { label: '1 year later', r: true, cls: (x) => tone(x.fwd['252']), get: (x) => (isNum(x.fwd['252']) ? spct(x.fwd['252'], 1) : 'not yet') }], [...pk].reverse()));
    const how = h('div', { class: 'card' }, h('h2', { text: 'How the score works' }),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 8px', text: 'Fourteen readings, each turned into 0 to 100 where 100 is the most fear. CNN Fear & Greed and Crypto Fear & Greed are already 0 to 100, so they are flipped. Every other reading is ranked against every earlier trading day since 1990, or since its own data starts, once there are 252 of them: a VIX higher than on 89% of those days scores 89. No day is scored with anything that came after it, so past scores stay put, and a cycle that has ended keeps the class it was given. Readings are averaged inside their group, and the groups are weighted Fear 40%, Price damage 30%, Valuation 15%, Crypto 15%. Before 2021 CNN’s readings do not exist, so those days use the rest.' }),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:0', text: 'Sources: Yahoo (VIX, 3-month VIX, S&P 500, Nasdaq-100, Bitcoin), CoinMetrics (Bitcoin from July 2010 to September 2014), CNN Fear & Greed with its put/call and junk bond readings, alternative.me Crypto Fear & Greed, multpl.com and worldperatio.com P/E. Refreshed every 30 minutes while the market is open.' }));
    fill(box, top, h('div', { class: 'block' }, histCard), h('div', { class: 'block' }, cmpCard), h('div', { class: 'block' }, epCard), h('div', { class: 'block grid g2 stack' }, pkCard, how));
    const dates = hs.dates.slice(i0), vals = hs.score.slice(i0), spx = hs.spx.slice(i0);
    requestAnimationFrame(() => lineChart(chartBox, { dates, series: [{ name: 'Doom score', color: 'var(--s-doom)', values: vals }], yrange: [0, 100],
      yfmt: (v) => v.toFixed(0), fmt: (v) => (isNum(v) ? dnum(v) : '-'), height: 260, label: 'Doom score over time',
      bands: [{ lo: 80, hi: 100, fill: 'rgba(229,72,77,0.10)' }], refs: [{ y: now.score }],
      titleFmt: (dd) => longDate(dd), extraTip: (i) => [{ label: 'S&P 500', value: isNum(spx[i]) ? spx[i].toLocaleString('en-US', { maximumFractionDigits: 0 }) : '-' }],
      markers: marks.filter((mk) => mk.date >= dates[0]).map((mk) => ({ date: mk.date, value: mk.score, color: 'var(--gold)', label: mk.name, text: dnum(mk.score) })) }));
  }

  // ---- Assets Dashboard: Glory Days Net Worth (analytics._glory) and the assets chart ---------------------------------
  function assetsPage(page, m) {
    page.classList.add('wide');
    const g = m.glory, hs = m.history;
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', { text: 'Assets Dashboard' }),
      h('p', { class: 'sub', text: 'What you own before the loan, and what it would be worth back at the prices of your best day.' }))));
    if (!g || !hs.glory) { page.append(h('div', { class: 'card' }, h('p', { class: 'dim', text: 'Not enough history yet.' }))); return; }
    const hd = g.date, day = new Date(hd + 'T12:00:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric' }), k = hs.dates.indexOf(hd), dates = hs.dates.slice(k), n = dates.length;
    const line = hs.glory.slice(k), nw = hs.value.slice(k), eff = (hs.glory_effect || []).slice(k), flows = hs.flow.slice(k);
    const byDay = tradesByDay(m);
    const big = (v) => Math.abs(v) >= Math.max(50, Math.abs(g.now) * 0.0005);
    const colors = eff.map((v) => (!isNum(v) || !big(v) ? 'var(--bar-flat)' : v > 0 ? 'var(--bar-up)' : 'var(--bar-down)'));
    const color = { g: 'var(--s-you)', n: 'var(--s-blue)' };
    const series = [{ name: 'Glory Days Net Worth', color: color.g, values: line }, { name: 'Net worth', color: color.n, values: nw }];
    const box = h('div', { class: 'chart' });
    const cell = (label, v, sub, cls) => h('div', { class: 'acell' }, h('div', { class: 'faint', text: label }), h('div', { class: 'mono ' + (cls || ''), text: (cls === undefined ? money : smoney)(v, 0) }), h('div', { class: 'faint small', text: sub }));
    const rows = g.rows.filter((r) => isNum(r.change));
    const adds = rows.filter((r) => r.change >= 1).sort((a, b) => b.change - a.change).slice(0, 5);
    const cuts = rows.filter((r) => r.change <= -1).sort((a, b) => a.change - b.change).slice(0, 5);
    const sym = (s) => s.replace('-USD', '');
    const dq = (r) => { const d = r.qty - r.qty_high; return (d > 0 ? '+' : '−') + qty(Math.abs(d)) + (r.option ? (Math.abs(d) === 1 ? ' contract' : ' contracts') : r.symbol.endsWith('-USD') ? '' : ' sh'); };
    const optName = (r) => `${sym(r.symbol)} $${+r.option.strike} ${r.option.right === 'C' ? 'call' : 'put'}`;
    const gname = (r) => (r.option ? optName(r) : sym(r.symbol));
    const moveList = (title, list) => h('div', { class: 'gmoves' }, h('div', { class: 'faint', style: 'font-size:12.5px;margin-bottom:4px', text: title }),
      list.length ? list.map((r) => h('div', { class: 'kv' }, h('span', {}, h('b', { class: 'sym', text: gname(r) }), h('span', { class: 'faint', text: ' ' + dq(r) + (r.qty < 1e-9 ? ', all of it' : '') })),
        h('span', { class: 'mono ' + tone(r.change), text: smoney(r.change, 0) }))) : h('div', { class: 'faint', style: 'font-size:13px', text: 'None' }));
    // options you bought count only if prices get back before they expire: Glory Days at each deadline
    const calls = g.calls_by || [], word = g.rows.some((r) => r.option && r.option.right === 'P' && r.qty > 0) ? 'options' : 'calls';
    const names = (list) => [...new Set(list.flatMap((b) => b.symbols))].map(sym).join(' and ');
    const callsBox = calls.length ? h('div', { class: 'gcalls' },
      h('div', { class: 'faint', style: 'font-size:12.5px;margin-bottom:6px', text: `* Includes ${money(g.calls_worth, 0)} from ${word} you bought, at what they would be worth on their last day with their stock back at its ${day} price. They count only if prices get back before they expire:` }),
      [...calls, null].map((c, i) => {
        const gone = calls.slice(0, i), left = calls.slice(i), lost = gone.reduce((a, b) => a + b.worth, 0);
        return h('div', { class: 'kv' }, h('span', {}, h('b', { style: 'font-weight:500;color:var(--text)', text: c ? `Back by ${longDate(c.expiry)}` : `Back after ${longDate(calls.at(-1).expiry)}` }),
          h('em', { class: 'kvsub', text: [left.length ? `${names(left)} ${word} count` : `No ${word} left`, gone.length ? `${names(gone)} ${word} expired` : ''].filter(Boolean).join('; ') })),
          h('span', { class: 'mono', text: money(g.now - lost, 0) }));
      })) : null;
    const glory = h('div', { class: 'card panel' },
      h('div', { class: 'panel-head' }, ht('Glory Days Net Worth'), h('span', { class: 'tag', text: `${day} prices` })),
      h('div', { class: 'gnum mono', text: money(g.now, 0) + (calls.length ? '*' : '') }),
      h('div', { class: 'gline' }, h('span', { class: 'mono ' + tone(g.trading), text: smoney(g.trading, 0) }), ` from buying and selling since your ${day} high, at that day’s prices`),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:4px 0 10px', text: `If every holding went back to its ${day} price, net worth would be ${money(g.now, 0)}, ${money(g.now - g.net_worth, 0)} more than today’s ${money(g.net_worth, 0)}.` }),
      callsBox,
      h('div', { class: 'legend' }, series.map((sr) => h('span', {}, mkKey(sr.color), sr.name)), h('span', {}, h('i', { class: 'dash' }), `Your high plus money added since, ${money(g.start, 0)}`)),
      box,
      h('div', { class: 'legend', style: 'margin:6px 0 2px' }, h('span', { class: 'faint', text: 'Each day’s change, bars under the chart:' }),
        h('span', {}, mkKey('var(--bar-up)'), 'bought or added'), h('span', {}, mkKey('var(--bar-down)'), 'sold')),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:0 0 12px', text: `Your holdings each day at the price they traded for on ${longDate(hd)}, the day of your highest net worth (${money(g.high, 0)}), plus that day’s cash and loan. Price moves don’t change it. Buying adds the gain the new shares would make on the way back to that price; selling takes it away. Money and shares added or taken out count as if they were there on ${day}, so the line moves only when you buy or sell, collect dividends or pay interest. Calls and puts you bought count at what they would be worth on their last day with their stock back at its ${day} price, so buying one adds that less what it cost, and one that expires takes it away.` + (g.missing.length ? ` ${g.missing.join(', ')} had no price on ${day} and count${g.missing.length === 1 ? 's' : ''} at today’s price.` : '') + ' Today’s trades come from the broker’s share counts at live prices until the activity rows arrive.' }),
      h('div', { class: 'abreak' },
        cell(`Net worth on ${day}`, g.high, 'your high'),
        Math.abs(g.time_value || 0) >= 1 ? cell('Options’ time value that day', g.time_value, 'in your high, not in this line', '') : null,
        cell('Money in or out since', g.money_in, 'shares and coins at that day’s prices', ''),
        cell('Buying and selling', g.trading, 'with dividends, interest and options', tone(g.trading)),
        cell('Glory Days Net Worth', g.now, 'now')),
      h('div', { class: 'gmovesrow' }, moveList(`Added since ${day}, at that day’s prices`, adds), moveList(`Sold since ${day}, at that day’s prices`, cuts)));
    requestAnimationFrame(() => lineChart(box, { dates, series, fmt: (v) => money(v, 0), height: (tallCharts() ? 300 : 230) + 70, label: 'Glory Days Net Worth since the high',
      refs: [{ y: g.start, color: 'var(--s-ref)' }],
      strip: { values: eff.map((v, i) => (i === 0 ? null : v)), colors, height: 58, zero: true, fmt: (v) => smoney(v, 0) },
      sync: { group: 'home', id: 'glory', keys: dayKeys(dates), label: (i) => ['Glory Days Net Worth', money(line[i], 0)] },
      extraTip: (i) => {
        const out = [];
        if (i > 0 && isNum(eff[i]) && Math.abs(eff[i]) >= 1) out.push({ label: 'Buying and selling that day', value: smoney(eff[i], 0), cls: big(eff[i]) ? tone(eff[i]) : '' });
        if (i > 0 && Math.abs(flows[i]) >= 1) out.push({ label: 'Money in or out', value: smoney(flows[i], 0) });
        const t = byDay[dates[i]];
        if (t && i > 0) {
          if (topTrades(t.bought)) out.push({ label: 'Bought', value: topTrades(t.bought) });
          if (topTrades(t.sold)) out.push({ label: 'Sold', value: topTrades(t.sold) });
        }
        return out;
      } }));

    // every holding now, and the ones sold since, at the high-day price
    const sortKey = ST.gsort || ['worth', -1];
    const val = (r, key) => (key === 'symbol' ? r.symbol : key === 'back' ? (r.star && r.price ? r.star / r.price - 1 : null) : r[key]);
    const sorted = [...g.rows].sort((a, b) => {
      const x = val(a, sortKey[0]), y = val(b, sortKey[0]);
      if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
      return (typeof x === 'string' ? x.localeCompare(y) : x - y) * sortKey[1];
    });
    const shown = ST.gall ? sorted : sorted.slice(0, 25);
    const cols = [
      { label: 'Holding', key: 'symbol', get: (r) => h('span', {}, h('b', { class: 'sym', text: gname(r) }), r.option ? h('span', { class: 'faint', text: ` ${longDate(r.option.expiry)}*` }) : null, r.qty < 1e-9 ? h('span', { class: 'faint', text: ' sold' }) : null) },
      { label: 'Now', key: 'qty', r: true, get: (r) => qty(r.qty) },
      { label: `Since ${day}`, key: 'change', r: true, m: true, get: (r) => (Math.abs(r.qty - r.qty_high) < 1e-6 ? '' : dq(r)) },
      { label: `${day} price`, key: 'star', r: true, get: (r) => (r.star ? price(r.star, 2) : 'none') },
      { label: 'Price now', key: 'price', r: true, m: true, get: (r) => (r.price ? price(r.price, 2) : '-') },
      { label: 'To get back', key: 'back', r: true, m: true, get: (r) => (r.star && r.price ? spct(r.star / r.price - 1, 0) : ''), cls: (r) => (r.star && r.price ? tone(r.star / r.price - 1) : '') },
      { label: `Worth at ${day} price`, key: 'worth', r: true, get: (r) => (isNum(r.worth) ? money(r.worth, 0) : '') },
      { label: 'Adds on the way back', key: 'upside', r: true, m: true, get: (r) => (isNum(r.upside) ? smoney(r.upside, 0) : ''), cls: (r) => (isNum(r.upside) ? tone(r.upside) : '') }];
    const holdCard = h('div', { class: 'card panel' }, h('div', { class: 'panel-head' }, ht(`Your holdings at ${day} prices`, 'Glory holdings'), h('span', { class: 'faint', style: 'font-size:12.5px', text: `${g.rows.filter((r) => r.qty > 1e-9).length} held, ${g.rows.filter((r) => r.qty <= 1e-9).length} sold since` })),
      table(cols, shown, { sortKey: sortKey[0], sortDir: sortKey[1], onSort: (key) => { ST.gsort = [key, sortKey[0] === key ? -sortKey[1] : key === 'symbol' ? 1 : -1]; render(); }, onRow: (r) => openSymbol(r.symbol) }),
      sorted.length > 25 ? h('div', { style: 'margin-top:10px' }, h('button', { class: 'btn small', text: ST.gall ? 'Show the top 25' : `Show all ${sorted.length}`, onclick: () => { ST.gall = !ST.gall; render(); } })) : null);
    page.append(h('div', { class: 'adash' }, glory, assetsCard(m, { page: true })), h('div', { style: 'margin-top:14px' }, holdCard));
  }

  // ---- Customize: a chat where an AI changes the program (fin/agent.py, fin/helpers.py) ----------------------------
  let conn = null;
  const connect = () => (conn = conn || window.basisConnect({ h, fill, api, codeBox }));                            // web/connect.js
  const ci = (d) => { const v = s('svg', { viewBox: '0 0 24 24', class: 'ci', 'aria-hidden': 'true' }); v.append(s('path', { d })); return v; };
  const CI = { clip: 'M20 11.5l-8.2 8.2a5 5 0 0 1-7.1-7.1l8.5-8.5a3.5 3.5 0 0 1 5 5l-8.5 8.4a2 2 0 0 1-2.8-2.8l7.8-7.8', copy: 'M9 9h11v12H9zM5 15V4h10',
    check: 'M5 12.5l4.5 4.5L19 7.5', x: 'M6 6l12 12M18 6L6 18', up: 'M12 19V5M6 11l6-6 6 6', stop: 'M7 7h10v10H7z', down: 'M12 5v14M6 13l6 6 6-6', plus: 'M12 5v14M5 12h14',
    file: 'M7 3h7l4 4v14H7zM14 3v4h4', retry: 'M4 12a8 8 0 1 0 2.6-5.9M4 4v4.5h4.5', globe: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c2.6 2.4 3.9 5.4 3.9 9s-1.3 6.6-3.9 9c-2.6-2.4-3.9-5.4-3.9-9s1.3-6.6 3.9-9z',
    term: 'M4 5h16v14H4zM7.5 9.5l3 2.5-3 2.5M12.5 15h4', tune: 'M4 7h9M17 7h3M4 17h3M11 17h9M13 4.5v5M7 14.5v5' };
  // Copying works on the plain http address too (the clipboard API needs https; the old command does not)
  async function copyText(text, btn) {
    let ok = false;
    try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); ok = true; } } catch (e) { /* try the old way */ }
    if (!ok) {
      const ta = h('textarea', { class: 'offscreen', 'aria-hidden': 'true', tabindex: '-1' });
      ta.value = text; document.body.append(ta); ta.select();
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      ta.remove();
    }
    if (btn && !btn._busy) {
      const old = [...btn.childNodes]; btn._busy = true;
      fill(btn, ci(ok ? CI.check : CI.x), btn.dataset.label ? (ok ? 'Copied' : 'Could not copy') : null);
      setTimeout(() => { fill(btn, ...old); btn._busy = false; }, 1400);
    }
    return ok;
  }
  const copyBtn = (getText, label) => {
    const b = h('button', { class: 'cpy', type: 'button', title: 'Copy', 'aria-label': 'Copy', 'data-label': label ? '1' : null }, ci(CI.copy), label || null);
    b.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); copyText(getText(), b); });
    return b;
  };
  const diffView = (lines) => h('pre', { class: 'diff' }, lines.map((l) => h('div', { class: l[0] === '+' ? 'add' : l[0] === '-' ? 'del' : l.startsWith('@@') ? 'hunk' : '', text: l || ' ' })));
  const codeBox = (text, lang) => h('div', { class: 'codebox' }, h('div', { class: 'codehead' }, h('span', { text: lang || 'text' }), copyBtn(() => text, 'Copy')),
    lang === 'diff' ? diffView(text.split('\n')) : h('pre', {}, h('code', { text })));
  // Markdown as nodes (never as HTML): headings, lists, tables, quotes, code boxes with a copy button, links, bold, italic
  function mdInline(text, into) {
    const re = /(`+)(.+?)\1|\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>]*[^\s<>.,;:!?)\]'"*])|\*\*(.+?)\*\*|~~(.+?)~~|(^|[^\w*])\*(?!\s)([^*\n]+?)\*(?![\w*])|(^|[^\w_])_(?!\s)([^_\n]+?)_(?![\w_])/g;
    let last = 0, m;
    const wrap = (tag, inner) => { const el = h(tag); mdInline(inner, el); into.append(el); };
    while ((m = re.exec(text))) {
      const pre = m[8] != null ? m[8] : m[10] != null ? m[10] : '';
      if (m.index + pre.length > last) into.append(text.slice(last, m.index + pre.length));
      if (m[1]) into.append(h('code', { text: m[2] }));
      else if (m[3]) { const a = h('a', { href: m[4], target: '_blank', rel: 'noopener noreferrer' }); mdInline(m[3], a); into.append(a); }
      else if (m[5]) into.append(h('a', { href: m[5], target: '_blank', rel: 'noopener noreferrer', text: m[5] }));
      else if (m[6] != null) wrap('strong', m[6]);
      else if (m[7] != null) wrap('s', m[7]);
      else if (m[9] != null) wrap('em', m[9]);
      else if (m[11] != null) wrap('em', m[11]);
      last = re.lastIndex;
    }
    if (last < text.length) into.append(text.slice(last));
  }
  function md(src) {
    const out = [], lines = String(src || '').replace(/\r/g, '').split('\n');
    const LI = /^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$/, FENCE = /^\s*(`{3,}|~{3,})\s*([\w+#.-]*)\s*$/, HEAD = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/, RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
    const TSEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
    const cells = (l) => l.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
    const cell = (tag, c) => { const el = h(tag); mdInline(c, el); return el; };
    let i = 0;
    const list = (indent) => {
      const first = LI.exec(lines[i]), ordered = /\d/.test(first[2]);
      const el = h(ordered ? 'ol' : 'ul', ordered && parseInt(first[2], 10) !== 1 ? { start: parseInt(first[2], 10) } : null);
      while (i < lines.length) {
        const m = LI.exec(lines[i]);
        if (!m) break;
        const ind = m[1].replace(/\t/g, '    ').length;
        if (ind < indent) break;
        if (ind > indent + 1 && el.lastChild) { el.lastChild.append(list(ind)); continue; }
        if (/\d/.test(m[2]) !== ordered) break;                 // bullets after numbers (or the reverse) start a new list
        const li = h('li'); mdInline(m[3], li); el.append(li); i++;
        while (i < lines.length && lines[i].trim() && !LI.test(lines[i]) && /^\s{2,}\S/.test(lines[i]) && !FENCE.test(lines[i])) { li.append(h('br')); mdInline(lines[i].trim(), li); i++; }
        if (i + 1 < lines.length && !lines[i].trim() && LI.test(lines[i + 1])) i++;       // a blank line between items
      }
      return el;
    };
    while (i < lines.length) {
      const line = lines[i];
      let m;
      if (!line.trim()) { i++; continue; }
      if ((m = FENCE.exec(line))) {
        const close = new RegExp('^\\s*' + (m[1][0] === '`' ? '`' : '~') + '{' + m[1].length + ',}\\s*$'), body = [];
        i++;
        while (i < lines.length && !close.test(lines[i])) body.push(lines[i++]);
        i++;
        out.push(codeBox(body.join('\n'), m[2]));
      } else if ((m = HEAD.exec(line))) { out.push(cell('h' + Math.min(6, m[1].length + 2), m[2])); i++; }
      else if (RULE.test(line)) { out.push(h('hr')); i++; }
      else if (/^\s*>/.test(line)) {
        const q = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) q.push(lines[i++].replace(/^\s*>\s?/, ''));
        out.push(h('blockquote', {}, md(q.join('\n'))));
      } else if (line.includes('|') && i + 1 < lines.length && TSEP.test(lines[i + 1]) && lines[i + 1].includes('-')) {
        const head = cells(line), body = [], align = cells(lines[i + 1]).map((c) => (/^:-+:$/.test(c) ? 'center' : /-:$/.test(c) ? 'right' : ''));
        const acell = (tag, c, k) => { const el = cell(tag, c); if (align[k]) el.style.textAlign = align[k]; return el; };
        i += 2;
        while (i < lines.length && lines[i].trim() && lines[i].includes('|')) body.push(cells(lines[i++]));
        out.push(h('div', { class: 'mdt-wrap' }, sortableMd(h('table', { class: 'mdt' }, h('thead', {}, h('tr', {}, head.map((c, k) => acell('th', c, k)))),
          h('tbody', {}, body.map((r) => h('tr', {}, head.map((_, k) => acell('td', r[k] || '', k)))))))));
      } else if (LI.test(line)) out.push(list(LI.exec(line)[1].replace(/\t/g, '    ').length));
      else {
        const p = h('p');
        let k = 0;
        while (i < lines.length && lines[i].trim() && !(k && (FENCE.test(lines[i]) || HEAD.test(lines[i]) || LI.test(lines[i]) || /^\s*>/.test(lines[i]) || RULE.test(lines[i])))) {
          if (k++) p.append(h('br'));
          mdInline(lines[i++], p);
        }
        out.push(p);
      }
    }
    return out;
  }
  function lightbox(src, name) {
    const box = h('div', { class: 'lightbox', role: 'dialog', 'aria-label': name || 'Image' }, h('img', { src, alt: name || '' }));
    const close = () => { box.remove(); document.removeEventListener('keydown', onKey); };
    const onKey = (e) => { if (e.key === 'Escape') close(); };
    box.addEventListener('click', close);
    document.addEventListener('keydown', onKey);
    document.body.append(box);
  }
  // What the chat page keeps while you move around the app: which chat is open, the unsent text and attachments
  const CHAT = { id: null, fresh: false, rev: 0, gen: 0, msgs: new Map(), order: [], nodes: new Map(), open: new Set(), diffs: new Set(), draft: '', files: [], st: null, paste: null, ctl: null, poll: 0, title: null };
  try { CHAT.id = localStorage.getItem('basis.chat') || null; CHAT.draft = localStorage.getItem('basis.chatDraft') || ''; } catch (e) { /* no storage */ }
  document.addEventListener('paste', (e) => { if (ST.page === 'customize' && CHAT.paste) CHAT.paste(e); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && CHAT.title) { document.title = CHAT.title; CHAT.title = null; } });
  const readDataUrl = (file) => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = () => rej(new Error('Could not read ' + (file.name || 'the file'))); r.readAsDataURL(file); });
  const loadImage = (url) => new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = () => rej(new Error('That image could not be opened.')); im.src = url; });
  // An image for Claude: at most 1568 pixels on the long side (it sees no more than that), PNG kept for screenshots
  async function prepImage(file) {
    const url = await readDataUrl(file), name = file.name && file.name !== 'image.png' ? file.name : 'Pasted image.png';
    if (file.type === 'image/gif') return { name, url, kind: 'image' };
    const im = await loadImage(url), k = Math.min(1, 1568 / Math.max(im.naturalWidth, im.naturalHeight));
    if (k === 1 && /^image\/(png|jpeg|webp)$/.test(file.type) && file.size < 1500000) return { name, url, kind: 'image' };
    const cv = document.createElement('canvas');
    cv.width = Math.max(1, Math.round(im.naturalWidth * k)); cv.height = Math.max(1, Math.round(im.naturalHeight * k));
    cv.getContext('2d').drawImage(im, 0, 0, cv.width, cv.height);
    let out = file.type === 'image/jpeg' ? '' : cv.toDataURL('image/png');
    if (!out || out.length > 2600000) out = cv.toDataURL('image/jpeg', 0.9);
    return { name: name.replace(/\.[a-z0-9]+$/i, '') + (out.startsWith('data:image/png') ? '.png' : '.jpg'), url: out, kind: 'image' };
  }
  const bytes = (n) => (n >= 1e6 ? (n / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1e3)) + ' KB');
  const agoText = (ts) => { const sec = Date.now() / 1000 - ts; return sec < 90 ? 'now' : sec < 3600 ? Math.round(sec / 60) + 'm' : sec < 86400 ? Math.round(sec / 3600) + 'h' : sec < 86400 * 14 ? Math.round(sec / 86400) + 'd' : new Date(ts * 1000).toLocaleDateString('en-US', { month: 'short', day: 'numeric' }); };

  const AI = { claude: ['Claude', 'Claude Code', 'Anthropic'], codex: ['Codex', 'Codex', 'OpenAI'], agy: ['Antigravity', 'Antigravity', 'Google'], grok: ['Grok', 'Grok Build', 'xAI'] };
  function chatNotice(key) {
    const [who, name, company] = AI[key] || AI.claude;
    return [`When you send or retry, ${name} sends ${company} your message, attachment names and contents, and the Basis instructions. `,
      `${who} can use earlier messages in this chat, program files it reads and tool results. Basis sends nothing to ${company} otherwise.`,
      key === 'agy' ? ' Google says people may review these chats unless you turn that off in Antigravity\u2019s own settings.' : ''].join('');
  }
  async function customizePage(page) {
    page.classList.add('wide');
    const C = CHAT, gen = ++C.gen;
    if (C.ctl) C.ctl.abort();
    if (CENSOR) {
      page.append(h('h1', { text: 'Customize' }), chatNotice(), card('', h('p', { text: 'Show amounts to open chats and drafts. They may contain private numbers.' })));
      return;
    }
    C.rev = 0; C.nodes = new Map(); C.msgs = new Map(); C.order = []; C.st = null;
    const live = () => gen === C.gen && ST.page === 'customize' && root.isConnected;
    const note = h('div', { class: 'cx-note', role: 'status' });
    const say = (text, bad) => { note.textContent = text || ''; note.classList.toggle('down', !!bad); };
    const act = async (body) => { try { say(''); return await api('/api/agent', { json: body }); } catch (e) { say(e.message, true); return null; } };
    const waitBack = async () => {            // after a restart: wait for the server, then load the new code
      C.gen++;
      fill(msgs, h('div', { class: 'loading', text: 'Restarting. This takes up to a minute.' }));
      await new Promise((r) => setTimeout(r, 4000));
      for (let i = 0; i < 100; i++) {
        try { const r = await fetch('/api/status', { headers: { 'X-Requested-With': 'finance' } }); if (r.ok) { location.reload(); return; } } catch (e) { /* still down */ }
        await new Promise((r) => setTimeout(r, 2000));
      }
      fill(msgs, h('div', { class: 'alert bad', text: 'The server did not come back. Open /recover on this address to undo the last change.' }));
    };

    // ---- messages ----
    const msgs = h('div', { class: 'cx-msgs', tabindex: '0', 'aria-label': 'Conversation' }, h('div', { class: 'loading', text: 'Loading' }));
    const jump = h('button', { class: 'cx-jump', type: 'button', hidden: true, title: 'Jump to the latest' }, ci(CI.down), 'Latest');
    const atEnd = () => msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 90;
    let stick = true;                       // follow the newest text until you scroll up
    const toEnd = () => { msgs.scrollTop = msgs.scrollHeight; jump.hidden = true; stick = true; };
    jump.addEventListener('click', toEnd);
    msgs.addEventListener('scroll', () => { stick = atEnd(); if (stick) jump.hidden = true; });
    const settle = () => { if (stick) toEnd(); else jump.hidden = atEnd(); };       // after a picture loads or a box opens
    const keep = (el, key) => { el.open = C.open.has(key); el.addEventListener('toggle', () => { if (el.open) C.open.add(key); else C.open.delete(key); }); return el; };
    // what a step gave back: a web search as a list of links, anything else as plain text
    const toolOut = (b) => {
      const m = b.name === 'WebSearch' && /Links: (\[.*\])/.exec(b.out);
      let links = null;
      if (m) { try { links = JSON.parse(m[1]).filter((l) => l && /^https?:\/\//.test(l.url)); } catch (e) { links = null; } }
      if (!links || !links.length) return h('pre', { class: 'tout', text: b.out });
      return h('ul', { class: 'tlinks' }, links.map((l) => h('li', {}, h('a', { href: l.url, target: '_blank', rel: 'noopener noreferrer', text: l.title || l.url }), h('span', { class: 'faint', text: ' ' + l.url.split('/')[2] }))));
    };
    const toolRow = (b, key) => {
      const mark = b.state === 'run' ? h('i', { class: 'tdot run' }) : b.state === 'err' ? ci(CI.x) : b.state === 'stop' ? h('i', { class: 'tdot' }) : ci(CI.check);
      const head = [h('span', { class: 'tstate ' + (b.state || 'ok') }, mark), h('span', { class: 'tlabel', text: b.label || b.name || 'Step' })];
      if (!(b.diff && b.diff.length) && !b.cmd && !b.out) return h('div', { class: 'trow' }, head);
      return keep(h('details', { class: 'trow' }, h('summary', {}, head),
        h('div', { class: 'tbody' },
          b.cmd ? codeBox(b.cmd, 'command') : null,
          b.diff && b.diff.length ? diffView(b.diff) : null,
          b.more ? h('div', { class: 'faint tmore', text: `${b.more} more lines not shown here. View changes under the message shows the full diff.` }) : null,
          b.out ? toolOut(b) : null)), key);
    };
    const changeBox = (m, isLast) => {
      const ch = m.changed || [];
      if (!ch.length) return null;
      const web = ch.some((c) => c.file.startsWith('web/'));
      const plus = ch.reduce((a, c) => a + (c.plus || 0), 0), minus = ch.reduce((a, c) => a + (c.minus || 0), 0);
      const dbox = h('div', { class: 'cdiff', hidden: true });
      const show = async () => {
        dbox.hidden = false; view.textContent = 'Hide changes';
        if (dbox._done) return;
        fill(dbox, h('div', { class: 'faint', text: 'Loading' }));
        try {
          const d = await api('/api/agent/diff?id=' + m.snap);
          fill(dbox, ...d.files.map((f) => h('div', { class: 'dfile' }, h('div', { class: 'dname' }, h('span', { text: f.file }), h('span', { class: 'faint', text: f.what === 'changed' ? '' : f.what }), copyBtn(() => f.lines.join('\n'))),
            f.lines.length ? diffView(f.lines) : h('div', { class: 'faint tmore', text: 'No text to show.' }), f.more ? h('div', { class: 'faint tmore', text: `${f.more} more lines not shown.` }) : null)));
          dbox._done = true;
        } catch (e) { fill(dbox, h('p', { class: 'down', text: e.message })); }
      };
      const view = h('button', { class: 'btn small', type: 'button', text: 'View changes', onclick: () => { if (dbox.hidden) { C.diffs.add(m.snap); show(); } else { C.diffs.delete(m.snap); dbox.hidden = true; view.textContent = 'View changes'; } } });
      if (C.diffs.has(m.snap)) show();
      return h('div', { class: 'cchange' },
        h('div', { class: 'chead' }, h('b', { text: m.undone ? 'Changed, then undone' : `Changed ${ch.length} file${ch.length === 1 ? '' : 's'}` }),
          plus || minus ? h('span', { class: 'mono' }, h('span', { class: 'up', text: '+' + plus }), ' ', h('span', { class: 'down', text: '-' + minus })) : null),
        h('div', { class: 'cfiles' }, ch.map((c) => h('span', { class: 'tag', text: `${c.file}${c.what === 'changed' ? '' : ' ' + c.what}` }))),
        h('div', { class: 'cbtns' }, view,
          !m.undone && m.needs_restart ? h('button', { class: 'btn small primary', type: 'button', text: 'Restart to apply', title: 'Server code changed. If the server does not come back, the change is undone.', onclick: async () => { if (await act({ action: 'apply', id: m.snap })) waitBack(); } }) : null,
          !m.undone && web && !m.needs_restart ? h('button', { class: 'btn small', type: 'button', text: 'Reload the page', onclick: () => location.reload() }) : null,
          !m.undone ? h('button', { class: 'btn small', type: 'button', text: 'Undo this change', onclick: async () => { const r = await act({ action: 'undo', id: m.snap }); if (r && web) location.reload(); } }) : null),
        dbox);
    };
    const renderAssistant = (m, isLast) => {
      const kids = [], blocks = m.blocks || [];
      let group = null, n = 0;
      const closeGroup = () => {
        if (group && !m.working && group.childElementCount > 5) {       // a long run of steps folds away once the answer is in
          const count = group.childElementCount, key = m.id + ':g' + n++;
          const d = keep(h('details', { class: 'tfold' }, h('summary', { text: `${count} steps` })), key);
          kids[kids.indexOf(group)] = d; d.append(group);
        }
        group = null;
      };
      blocks.forEach((b, i) => {
        if (b.t === 'tool') { if (!group) { group = h('div', { class: 'tgroup' }); kids.push(group); } group.append(toolRow(b, m.id + ':' + i)); return; }
        closeGroup();
        if (b.t === 'think') { if ((b.text || '').trim()) kids.push(keep(h('details', { class: 'think' }, h('summary', { text: b.live ? 'Thinking' : 'Thought' }), h('div', { text: b.text })), m.id + ':' + i)); return; }
        kids.push(h('div', { class: 'md' }, md(b.text)));
      });
      closeGroup();
      const text = () => blocks.filter((b) => b.t === 'text').map((b) => b.text.trim()).join('\n\n');
      if (m.working) {
        const lastB = blocks[blocks.length - 1];
        const status = !lastB ? 'Starting' : lastB.t === 'think' ? 'Thinking' : lastB.t === 'tool' ? (lastB.state === 'run' ? lastB.label : 'Working') : 'Writing';
        kids.push(h('div', { class: 'cwork' }, h('i'), h('span', { text: status })));
      }
      const retryBtn = isLast && !m.working ? h('button', { class: 'btn small', type: 'button', onclick: () => act({ action: 'retry', chat: C.id }) }, 'Try again') : null;
      if (m.error) kids.push(h('div', { class: 'cerr' }, h('span', { text: m.error }), retryBtn));
      else if (m.stopped) kids.push(h('div', { class: 'cstop' }, h('span', { text: 'Stopped.' }), retryBtn));
      if (m.check) kids.push(h('div', { class: 'cerr col' }, h('span', { text: 'The change did not pass the syntax check, so it was undone.' }), h('pre', { class: 'tout', text: m.check })));
      kids.push(changeBox(m, isLast));
      if (!m.working) kids.push(h('div', { class: 'cact' }, text() ? copyBtn(text) : null,
        h('span', { class: 'faint', text: [m.model ? m.model.replace(/^claude-/, '') : '', isNum(m.secs) && m.secs >= 1 ? (m.secs >= 90 ? (m.secs / 60).toFixed(1) + ' min' : Math.round(m.secs) + ' s') : ''].filter(Boolean).join(' · ') })));
      return h('div', { class: 'cmsg ai' }, kids);
    };
    const renderUser = (m) => {
      const fs = m.files || [], imgs = fs.filter((f) => f.kind === 'image'), rest = fs.filter((f) => f.kind !== 'image');
      return h('div', { class: 'cmsg me' + (m.queued ? ' queued' : '') },
        h('div', { class: 'bubble' },
          imgs.length ? h('div', { class: 'cimgs' }, imgs.map((f) => { const im = h('img', { src: '/api/agent/file/' + f.id, alt: f.name, title: f.name }); im.addEventListener('click', () => lightbox(im.src, f.name)); im.addEventListener('load', settle); return im; })) : null,
          rest.length ? h('div', { class: 'cfiles' }, rest.map((f) => h('a', { class: 'fchip', href: '/api/agent/file/' + f.id, download: f.name }, ci(CI.file), h('span', { text: f.name }), h('span', { class: 'faint', text: bytes(f.size) })))) : null,
          m.text ? h('div', { class: 'utext', text: m.text }) : null),
        h('div', { class: 'cact' },
          m.queued ? h('span', { class: 'tag', text: 'Queued' }) : null,
          m.queued ? h('button', { class: 'cpy', type: 'button', title: 'Take it back', 'data-label': '1', onclick: async () => { const r = await act({ action: 'unqueue', chat: C.id, id: m.id }); if (r && r.text && !box.value) { box.value = r.text; grow(); saveDraft(); } } }, ci(CI.x), 'Cancel') : null,
          m.text ? copyBtn(() => m.text) : null));
    };
    const renderMsg = (m, isLast) => (m.role === 'user' ? renderUser(m) : m.role === 'note'
      ? h('div', { class: 'cnote' }, m.text, m.needs_restart ? h('button', { class: 'btn small', type: 'button', text: 'Restart to apply', onclick: async () => { if (await act({ action: 'apply', id: m.snap_undo })) waitBack(); } }) : null)
      : renderAssistant(m, isLast));
    const QUICK = [['What can you change?', 'In a few lines, what parts of this program can you change for me? Give three examples. Change nothing.'],
      ['Security check', 'Run a security check of this program: read every file and report anything that sends data out, writes a secret to a log or the page, or skips the request checks. Change nothing.'],
      ['Add a Bitcoin stock', 'Count the symbol ____ as Bitcoin & Equivalents.'],
      ['Fix what is in my screenshot', 'Here is a screenshot of something that looks wrong. Find the cause and fix it.']];
    const toolOf = (st) => (st.tools || []).find((t) => t.key === st.tool) || { key: 'claude', who: 'Claude', name: 'Claude Code', company: 'Anthropic' };
    const ready = (st) => st.available && toolOf(st).signed !== false;
    // the list of tools, with the one that answers; made once, it looks after itself
    let listBox = null;
    const connectBox = (st) => {
      if (!listBox) {
        listBox = h('div', { class: 'cn-box' });
        listBox._opts = { windows: APP().platform === 'windows', using: st.tool, onUse: useTool,
          onReady: (ts) => { const was = C.st && JSON.stringify(C.st.tools.map((t) => t.signed)); if (C.st) { C.st.tools = ts; if (was !== JSON.stringify(ts.map((t) => t.signed))) { paintBar(); C.nodes.clear(); paintMsgs(); } } } };
        queueMicrotask(() => { if (listBox.isConnected) listBox._list = connect().list(listBox, listBox._opts); });
      }
      return listBox;
    };
    // a chat stays with the one it started with, so another one starts a new chat
    async function useTool(key) {
      if (!await act({ tool: key })) return;
      if (listBox) { listBox._opts.using = key; }
      closeSheet(); listBox = null; openChat(null);
    }
    const showTools = () => { listBox = null; const el = connectBox(C.st); openSheet(h('div', {}, h('h2', { text: 'Who answers' }), h('p', { class: 'dim', text: 'Each one runs on this computer, on your own account with them. A chat stays with the one it started with.' }), el)); };
    const paintMsgs = () => {
      const st = C.st, wasEnd = stick || !C.nodes.size;
      if (!C.order.length) {
        C.nodes.clear();
        fill(msgs, h('div', { class: 'cempty' },
          h('h2', { text: st && !ready(st) ? 'Connect an AI' : 'What should change?' }),
          st && !ready(st) ? connectBox(st) : h('p', { class: 'dim', text: 'Ask for a change, a fix or an explanation. Paste a screenshot, drop in a file, or start from one of these.' }),
          st && !ready(st) ? null : h('div', { class: 'chips', style: 'justify-content:center' }, QUICK.map(([l, t]) => h('button', { class: 'chip', type: 'button', text: l, onclick: () => { box.value = t; grow(); saveDraft(); box.focus(); } })))));
        return;
      }
      const lastAi = [...C.order].reverse().find((id) => (C.msgs.get(id) || {}).role === 'assistant');
      const want = [];
      for (const id of C.order) {
        const m = C.msgs.get(id);
        if (!m) continue;
        const isLast = id === lastAi && !(st && st.busy), sig = `${m.rev}|${isLast}`;
        let node = C.nodes.get(id);
        if (!node || node._sig !== sig) { node = renderMsg(m, isLast); node._sig = sig; C.nodes.set(id, node); }
        want.push(node);
      }
      for (const id of [...C.nodes.keys()]) if (!C.order.includes(id)) C.nodes.delete(id);
      const have = [...msgs.children];
      if (have.length !== want.length || have.some((el, k) => el !== want[k])) {
        // keep untouched messages where they are, so a selection or an open box in them survives
        let k = 0;
        for (const node of want) { if (msgs.children[k] !== node) msgs.insertBefore(node, msgs.children[k] || null); k++; }
        while (msgs.children.length > want.length) msgs.lastChild.remove();
      }
      if (wasEnd) toEnd(); else jump.hidden = atEnd();
    };

    // ---- composer ----
    const box = h('textarea', { rows: 1, placeholder: 'Ask for a change, or paste a screenshot', 'aria-label': 'Message' });
    box.value = C.draft || '';
    const saveDraft = () => { C.draft = box.value; try { localStorage.setItem('basis.chatDraft', box.value.slice(0, 20000)); } catch (e) { /* no storage */ } };
    const grow = () => { box.style.height = 'auto'; box.style.height = Math.min(box.scrollHeight + 2, Math.round(window.innerHeight * 0.38)) + 'px'; };
    const tray = h('div', { class: 'cx-tray', hidden: true });
    const paintTray = () => {
      tray.hidden = !C.files.length;
      fill(tray, ...C.files.map((f, k) => {
        const rm = h('button', { type: 'button', title: 'Remove', 'aria-label': 'Remove ' + f.name, onclick: () => { C.files.splice(k, 1); paintTray(); } }, ci(CI.x));
        if (f.kind === 'image') { const im = h('img', { src: f.url, alt: f.name, title: f.name }); im.addEventListener('click', () => lightbox(f.url, f.name)); return h('div', { class: 'cx-att' }, im, rm); }
        return h('div', { class: 'cx-att file', title: f.name }, ci(CI.file), h('span', { text: f.name }), rm);
      }));
    };
    const addFiles = async (list) => {
      for (const file of [...list]) {
        if (C.files.length >= 10) { say('At most 10 attachments in one message.', true); break; }
        try {
          if (file.size > 12e6 && !file.type.startsWith('image/')) throw new Error(`${file.name} is too large (the limit is 12 MB).`);
          C.files.push(file.type.startsWith('image/') ? await prepImage(file) : { name: file.name || 'file', url: await readDataUrl(file), kind: 'file' });
          say('');
        } catch (e) { say(e.message, true); }
      }
      paintTray(); box.focus();
    };
    C.paste = (e) => {
      const fl = e.clipboardData && e.clipboardData.files;
      if (!live() || !fl || !fl.length) return;
      const txt = e.clipboardData.getData('text/plain');
      if (txt && txt.trim()) return;                    // copied cells or text that also carry a picture: paste the text
      e.preventDefault(); addFiles(fl);
    };
    const pick = h('input', { type: 'file', multiple: true, hidden: true, accept: 'image/*,application/pdf,text/*,.md,.csv,.json,.py,.js,.css,.html,.log,.txt,.yaml,.yml,.toml,.sh' });
    pick.addEventListener('change', () => { addFiles(pick.files); pick.value = ''; });
    const attachBtn = h('button', { class: 'cbtn', type: 'button', title: 'Attach images or files', 'aria-label': 'Attach', onclick: () => pick.click() }, ci(CI.clip));
    const sendBtn = h('button', { class: 'cbtn primary', type: 'button', title: 'Send', 'aria-label': 'Send' }, ci(CI.up));
    const stopBtn = h('button', { class: 'cbtn stop', type: 'button', title: 'Stop', 'aria-label': 'Stop', hidden: true, onclick: () => act({ action: 'stop' }) }, ci(CI.stop));
    const toolBtn = h('button', { class: 'chip tog', type: 'button', title: 'Who answers', onclick: () => showTools() });
    const modelSel = h('select', { 'aria-label': 'Model', title: 'Model' });
    const effortSel = h('select', { 'aria-label': 'Effort', title: 'How hard it thinks before it answers' });
    const webBtn = h('button', { class: 'chip tog', type: 'button', title: 'Let it search the web and read pages' }, ci(CI.globe), 'Web');
    const shellBtn = h('button', { class: 'chip tog', type: 'button', title: 'Let it run commands on this machine' }, ci(CI.term), 'Commands');
    modelSel.addEventListener('change', () => act({ model: modelSel.value }));
    effortSel.addEventListener('change', () => act({ effort: effortSel.value }));
    webBtn.addEventListener('click', async () => { const on = !(C.st && C.st.web); if (await act({ web: on })) { C.st.web = on; paintBar(); } });
    shellBtn.addEventListener('click', async () => {
      const on = !(C.st && C.st.shell);
      if (on && !window.confirm(`Turn commands on?\n\n${C.st ? toolOf(C.st).who : 'It'} gets a shell on this machine. A shell is not held back by the file rules: it can run anything your user account can, and that includes reading the data folder (your database and brokerage key). Its rules tell it not to, but nothing else stops it.\n\nLeave this off unless a job needs it.`)) return;
      if (await act({ shell: on })) { C.st.shell = on; paintBar(); }
    });
    const hint = h('div', { class: 'faint cx-hint' });
    const paintBar = () => {
      const st = C.st;
      if (!st) return;
      const me = toolOf(st), sig = JSON.stringify(st.models);
      toolBtn.textContent = me.name; toolBtn.hidden = !st.available;
      if (modelSel.dataset.sig !== sig) { fill(modelSel, ...st.models.map(([k, t]) => h('option', { value: k, text: t }))); modelSel.dataset.sig = sig; }
      const said = chatNotice(st.tool);
      if (notice.textContent !== said) notice.textContent = said;
      if (!effortSel.options.length) fill(effortSel, ...[['', 'Effort: default'], ['low', 'Effort: low'], ['medium', 'Effort: medium'], ['high', 'Effort: high']].map(([v, t]) => h('option', { value: v, text: t })));
      if (document.activeElement !== modelSel) modelSel.value = st.model;
      if (document.activeElement !== effortSel) effortSel.value = st.effort || '';
      webBtn.classList.toggle('on', st.web); webBtn.setAttribute('aria-pressed', String(st.web));
      shellBtn.classList.toggle('on', st.shell); shellBtn.setAttribute('aria-pressed', String(st.shell));
      const here = st.busy && st.running === C.id, elsewhere = st.busy && !here;
      stopBtn.hidden = !here;
      sendBtn.disabled = !st.available || !st.enabled || elsewhere;
      sendBtn.title = here ? `Send when ${me.who} finishes this one` : 'Send';
      hint.textContent = elsewhere ? 'Another chat is still working.' : here ? `${me.who} is working. A message sent now waits its turn.`
        : window.matchMedia('(pointer: coarse)').matches ? 'Paste or attach screenshots.' : 'Enter sends, Shift+Enter makes a new line. Paste or drop screenshots.';
    };
    const send = async () => {
      const text = box.value.trim();
      if (!text && !C.files.length) return;
      if (C.files.reduce((a, f) => a + f.url.length, 0) > 44e6) { say('Those attachments are too large together. Send fewer at a time.', true); return; }
      sendBtn.disabled = true;
      const r = await act({ action: 'send', chat: C.fresh ? null : C.id, message: text, files: C.files.map((f) => ({ name: f.name, data: f.url.slice(f.url.indexOf(',') + 1) })) });
      sendBtn.disabled = false;
      if (!r) return;
      box.value = ''; C.files = []; saveDraft(); grow(); paintTray();
      if (r.chat !== C.id || C.fresh) openChat(r.chat); else toEnd();
    };
    sendBtn.addEventListener('click', send);
    box.addEventListener('input', () => { saveDraft(); grow(); });
    box.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.isComposing && (e.metaKey || e.ctrlKey || (!e.shiftKey && !window.matchMedia('(pointer: coarse)').matches))) { e.preventDefault(); send(); }
      else if (e.key === 'ArrowUp' && !box.value) {             // bring back your last message to edit
        const mine = [...C.order].reverse().map((id) => C.msgs.get(id)).find((m) => m && m.role === 'user' && m.text);
        if (mine) { e.preventDefault(); box.value = mine.text; grow(); saveDraft(); }
      }
    });

    // ---- chats, limits ----
    const title = h('button', { class: 'cx-title', type: 'button', title: 'Rename this chat' });
    title.addEventListener('click', () => {
      if (!C.id || C.fresh) return;
      const inp = h('input', { type: 'text', class: 'cx-rename', maxlength: 80, 'aria-label': 'Chat name' });
      inp.value = (C.st && C.st.chat && C.st.chat.title) || '';
      let done = false;
      const finish = async (save) => { if (done) return; done = true; const v = inp.value.trim(); inp.replaceWith(title); if (save && v && v !== title.textContent) { title.textContent = v; await act({ action: 'rename', chat: C.id, title: v }); } };
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') finish(true); else if (e.key === 'Escape') finish(false); });
      inp.addEventListener('blur', () => finish(true));
      title.replaceWith(inp); inp.focus(); inp.select();
    });
    const chatSel = h('select', { class: 'cx-pick', 'aria-label': 'Chats' });
    chatSel.addEventListener('change', () => openChat(chatSel.value === 'new' ? null : chatSel.value));
    const newBtn = h('button', { class: 'btn small', type: 'button', onclick: () => openChat(null) }, 'New chat');
    const chatList = h('div', { class: 'cx-chats' });
    const limits = h('div', { class: 'card cx-side-card', hidden: true });
    const paintSide = () => {
      const st = C.st;
      if (!st) return;
      title.textContent = C.fresh || !st.chat ? 'New chat' : st.chat.title || 'New chat';
      fill(chatSel, h('option', { value: 'new', text: 'New chat', selected: C.fresh || !st.chat }), ...st.chats.map((c) => h('option', { value: c.id, text: c.title, selected: !C.fresh && c.id === C.id })));
      fill(chatList, ...(st.chats.length ? st.chats.map((c) => {
        const row = h('div', { class: 'cx-chat' + (!C.fresh && c.id === C.id ? ' on' : '') },
          h('button', { type: 'button', class: 'open', onclick: () => openChat(c.id) }, h('span', { class: 't', text: c.title }), st.busy && st.running === c.id ? h('i', { class: 'tdot run', title: 'Working' }) : h('span', { class: 'faint', text: agoText(c.updated) })),
          h('button', { type: 'button', class: 'del', title: 'Delete this chat', 'aria-label': 'Delete ' + c.title, onclick: async () => {
            if (!window.confirm(`Delete the chat "${c.title}"?\n\nChanges it made to the program stay as they are.`)) return;
            if (await act({ action: 'delete', chat: c.id }) && c.id === C.id) openChat(null);
          } }, ci(CI.x)));
        return row;
      }) : [h('p', { class: 'faint', style: 'font-size:13px;margin:0', text: 'No chats yet.' })]));
      const w = (st.usage && st.usage.windows) || {}, keys = Object.keys(w).filter((k) => isNum(w[k].used));
      limits.hidden = !keys.length;
      const label = (k) => ({ five_hour: '5-hour limit', seven_day: 'Weekly limit', seven_day_opus: 'Weekly limit, Opus', seven_day_sonnet: 'Weekly limit, Sonnet' }[k] || k.replace(/_/g, ' '));
      fill(limits, h('h2', { text: 'Your Claude limits' }), ...keys.map((k) => {
        const bar = h('i'); bar.style.width = Math.min(100, w[k].used * 100) + '%';
        if (w[k].used >= 0.9) bar.style.background = 'var(--down)'; else if (w[k].used >= 0.7) bar.style.background = 'var(--warn)';
        return h('div', { class: 'cx-lim' }, h('div', { class: 'kv' }, h('span', { text: label(k) }), h('span', { text: Math.round(w[k].used * 100) + '% used' })), h('div', { class: 'cx-limbar' }, bar),
          w[k].resets ? h('div', { class: 'faint', text: 'Resets ' + new Date(w[k].resets * 1000).toLocaleString('en-US', { weekday: 'short', hour: 'numeric', minute: '2-digit' }) }) : null);
      }), h('p', { class: 'faint', style: 'font-size:12px;margin:8px 0 0', text: 'As Claude Code reported them after the last message. The chat shares these with your other Claude use.' }));
    };
    function openChat(id) {
      C.id = id; C.fresh = !id; C.rev = 0; C.nodes = new Map(); C.msgs = new Map(); C.order = [];
      try { if (id) localStorage.setItem('basis.chat', id); else localStorage.removeItem('basis.chat'); } catch (e) { /* no storage */ }
      fill(msgs, h('div', { class: 'loading', text: 'Loading' }));
      loop();
      box.focus();
    }
    // One request waits on the server until something changes, so words show as Claude writes them
    async function loop() {
      const mine = ++C.poll;
      if (C.ctl) C.ctl.abort();
      let first = true, fails = 0;
      while (live() && mine === C.poll) {
        C.ctl = new AbortController();
        const sentFor = C.fresh ? 'new' : C.id || '';
        let st;
        try { st = await api(`/api/agent?chat=${sentFor}&rev=${C.rev}&wait=${first ? 0 : 1}`, { signal: C.ctl.signal }); fails = 0; }
        catch (e) {
          if (!live() || mine !== C.poll) return;
          if (++fails > 2) say('Lost the connection to the app. Trying again.', true);
          await new Promise((r) => setTimeout(r, Math.min(8000, 1000 * fails)));
          continue;
        }
        if (!live() || mine !== C.poll) return;
        if (fails === 0 && note.textContent.startsWith('Lost the connection')) say('');
        first = false;
        const was = C.st;
        if (!C.fresh && st.chat && st.chat.id !== C.id) { C.id = st.chat.id; C.nodes = new Map(); C.msgs = new Map(); try { localStorage.setItem('basis.chat', C.id); } catch (e) { /* no storage */ } }
        if (!C.fresh && !st.chat) C.fresh = true;
        C.st = st; C.rev = st.rev; C.order = st.order;
        for (const m of st.messages) C.msgs.set(m.id, m);
        for (const id of [...C.msgs.keys()]) if (!st.order.includes(id)) C.msgs.delete(id);
        paintMsgs(); paintBar();
        if (!was || JSON.stringify([was.chats, was.usage, was.chat, was.busy]) !== JSON.stringify([st.chats, st.usage, st.chat, st.busy])) paintSide();
        if (was && was.busy && !st.busy && document.hidden) { CHAT.title = CHAT.title || document.title; document.title = `${toolOf(st).who} is done · Basis`; }
      }
    }

    // ---- the page ----
    const notice = h('p', { class: 'dim', style: 'font-size:12.5px;margin:0 0 8px', text: chatNotice('claude') });
    const drop = h('div', { class: 'cx-drop', hidden: true }, h('div', {}, ci(CI.clip), 'Drop to attach'));
    const compose = h('div', { class: 'cx-compose' }, tray, box, pick);
    // on a phone the model and effort pickers fold behind this button
    const optBtn = h('button', { class: 'cbtn cx-opt', type: 'button', title: 'Model and effort', 'aria-label': 'Model and effort', 'aria-expanded': 'false',
      onclick: () => { const on = compose.classList.toggle('opts'); optBtn.setAttribute('aria-expanded', String(on)); optBtn.classList.toggle('on', on); } }, ci(CI.tune));
    compose.append(h('div', { class: 'cx-row' }, attachBtn, toolBtn, webBtn, shellBtn, optBtn, modelSel, effortSel, h('span', { class: 'sp' }), stopBtn, sendBtn));
    const main = h('div', { class: 'card cx-main' },
      h('div', { class: 'cx-bar' }, title, chatSel, newBtn),
      h('div', { class: 'cx-scroll' }, msgs, jump),
      h('div', { class: 'cx-foot' }, notice, note, compose, hint),
      drop);
    let depth = 0;
    const hasFiles = (e) => e.dataTransfer && [...(e.dataTransfer.types || [])].includes('Files');
    main.addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth++; drop.hidden = false; });
    main.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
    main.addEventListener('dragleave', () => { depth = Math.max(0, depth - 1); if (!depth) drop.hidden = true; });
    main.addEventListener('drop', (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth = 0; drop.hidden = true; addFiles(e.dataTransfer.files); });
    const how = h('details', { class: 'card cx-side-card cx-how' }, h('summary', {}, h('h2', { text: 'How this works' })),
      h('ul', { class: 'chow' },
        h('li', { text: 'Each message runs Claude Code, Codex, Antigravity or Grok Build on this machine, signed in as you, on your own account with them. You pick which one.' }),
        h('li', { text: 'Anything visible in a screenshot, PDF or text file goes to the one you picked. Remove private details first. Basis scales down large images.' }),
        h('li', { text: 'Basis does not attach your portfolio, database or brokerage key. The AI can read and edit the program files, including your local notes. Data, backups and logs are closed to it. Before Codex answers, Basis checks on a dummy file that its sandbox really keeps it out.' }),
        h('li', { text: 'Web is on by default and allows searches and page visits. Commands is off by default. Turning it on allows commands to read anything your computer account can, including your database and brokerage key. Their output can go to the company behind it. Antigravity can search the web through Google even with Web off.' }),
        h('li', { text: 'Before every message the program’s files are copied aside. Each change shows its diff and has an Undo button.' }),
        h('li', { text: 'If a change has a syntax error, Basis sends the error back to be repaired. If you undo a change or Basis rolls it back, your next message includes a note about that.' }),
        h('li', { text: 'Changes to the page show after a reload. Changes to server code need Restart to apply; if the server does not come back, the change is undone.' }),
        h('li', {}, 'If a change breaks this page, open ', h('a', { href: '/recover', text: '/recover' }), ' to undo it.')),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:10px 0 0', text: 'The rules it follows are in agent/RULES.md. You can ask it to show them.' }));
    how.open = (function () { try { return localStorage.getItem('basis.chatHow') === 'open'; } catch (e) { return false; } })();
    how.addEventListener('toggle', () => { try { localStorage.setItem('basis.chatHow', how.open ? 'open' : 'closed'); } catch (e) { /* no storage */ } });
    const root = h('div', { class: 'cx' }, main,
      h('div', { class: 'cx-side' },
        h('div', { class: 'card cx-side-card' }, h('div', { class: 'panel-head' }, h('h2', { text: 'Chats' }), h('button', { class: 'btn small', type: 'button', onclick: () => openChat(null) }, 'New chat')), chatList),
        limits, how));
    page.append(h('div', { class: 'head cx-head' }, h('div', {}, h('h1', { text: 'Customize' }),
      h('p', { class: 'sub', text: 'Ask an AI to change, fix or explain this program. It works on the program’s own files, on your own subscription.' }))), root);
    paintTray(); grow();
    loop();
  }

  // ---- the desktop program: first run, updates, links (server.py first_run_state, fin/update.py, basis.pyw) ----------
  const APP = () => (ST.model && ST.model.app) || { mode: 'server', ready: true, alerts: true };
  const clientBrowser = () => !APP().local || APP().service || APP().mode !== 'desktop';
  const signInLink = (url) => h('a', { class: 'btn primary', href: url, target: '_blank',
    rel: 'noopener noreferrer', text: 'Open SnapTrade to sign in' });
  const openLink = async (url) => {
    // Keep the click in this browser on phones and home servers. Only a desktop app has a separate window.
    if (clientBrowser()) {
      const u = new URL(url);
      if (u.protocol === 'https:') window.open(u.href, '_blank', 'noopener,noreferrer');
      return;
    }
    try {
      const r = await api('/api/open', { json: { url } });
      if (!r.opened) location.assign(r.url);
    } catch (e) { alert(e.message); }
  };
  const SECURITY_PROMPT = 'Read every file in this folder. It is a portfolio dashboard that I am about to give a read-only brokerage key. Report anything that sends data anywhere other than SnapTrade and the public market-data sites it names, anything that writes a key or account number to a log or a page, any request handler that skips the host and origin checks, and anything that runs or downloads code. Give file and line for each finding. Change nothing.';
  const stepCard = (n, total, title, state, ...kids) => h('section', { class: 'wstep ' + state },
    h('div', { class: 'whead' }, h('span', { class: 'wnum', text: state === 'done' ? '' : String(n) }, state === 'done' ? ci(CI.check) : null),
      h('div', {}, h('div', { class: 'faint', style: 'font-size:12px', text: `Step ${n} of ${total}` }), h('h2', { text: title }))),
    state === 'wait' ? null : h('div', { class: 'wbody' }, kids));
  async function welcomePage(page) {
    document.body.classList.add('setup');
    ST.welcome = true;
    const box = h('div', { class: 'welcome' }, h('div', { class: 'loading', text: 'Loading' }));
    page.append(box);
    const W = ST.wz || (ST.wz = { msg: '', opened: false });
    const live = () => box.isConnected;
    const post = async (path, body) => { try { W.msg = ''; return await api(path, { json: body }); } catch (e) { W.msg = e.message; return null; } };
    const paint = (st) => {
      const keys = st.has_keys && !W.editKeys, linked = st.connections.filter((c) => !c.disabled), job = st.job;
      const synced = !job.running && (st.ready || job.done);
      const msg = W.msg ? h('p', { class: 'down', style: 'margin:10px 0 0;font-size:13.5px', text: W.msg }) : null;
      // 1. the key
      let s1;
      if (keys) s1 = stepCard(1, 3, 'Your SnapTrade key', 'done', h('p', { class: 'dim', text: `Saved (ending ${st.key_tail}).` }),
        !synced ? h('button', { class: 'linkish', type: 'button', text: 'Use a different key', onclick: () => { W.editKeys = true; tick(); } }) : null);
      else {
        const cid = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', 'aria-label': 'Client ID' }), key = h('input', { type: 'password', autocomplete: 'off', 'aria-label': 'Consumer Key' });
        cid.value = W.cid || ''; key.value = W.key || '';
        cid.addEventListener('input', () => { W.cid = cid.value; }); key.addEventListener('input', () => { W.key = key.value; });
        s1 = stepCard(1, 3, 'Get a SnapTrade key', 'now',
          h('p', { text: 'Basis reads your accounts through SnapTrade, a service that links to brokerages. Its Personal plan is free, covers up to 20 brokerage connections, and Basis asks it for read-only access.' }),
          h('ol', { class: 'wlist' },
            h('li', {}, 'Create a Personal account in the SnapTrade dashboard and verify your email. ', h('button', { class: 'btn small', type: 'button', text: 'Open SnapTrade', onclick: () => openLink('https://dashboard.snaptrade.com/signup') })),
            h('li', { text: 'Turn on two-factor authentication there.' }),
            h('li', {}, 'In the dashboard’s left menu, open ', h('b', { text: 'Build' }), ', then ', h('b', { text: 'API Keys' }), '. ', h('button', { class: 'btn small', type: 'button', text: 'Open API Keys', onclick: () => openLink('https://dashboard.snaptrade.com/api-key') })),
            h('li', {}, 'Copy the ', h('b', { text: 'Client ID' }), ' (it starts with PERS-) and the ', h('b', { text: 'Consumer Key' }), '. The Consumer Key is hidden: copy it with the button at the end of its box, or press the eye to show it.'),
            h('li', { text: 'Paste both below and press Save the key.' })),
          h('div', { class: 'form' }, h('label', { class: 'f' }, 'Client ID', cid), h('label', { class: 'f' }, 'Consumer Key', key),
            h('div', {}, h('button', { class: 'btn primary', type: 'button', text: 'Save the key', onclick: async () => {
              if (await post('/api/snaptrade/keys', { client_id: cid.value, consumer_key: key.value })) { W.editKeys = false; W.key = ''; W.portal = ''; W.opened = false; }
              tick();
            } }))),
          h('p', { class: 'faint', style: 'font-size:12.5px;margin:10px 0 0', text: 'The key is saved on the computer running Basis (on Windows it is encrypted for your Windows account) and is sent nowhere except to SnapTrade. One key can serve more than one copy of Basis: brokerages you linked with it before show up here as already linked.' }), msg);
      }
      // 2. a brokerage
      let s2;
      if (!keys) s2 = stepCard(2, 3, 'Link a brokerage', 'wait');
      else if (synced) s2 = stepCard(2, 3, 'Your brokerage', job.error ? 'now' : 'done',
        h('p', { class: 'dim', text: `${st.accounts} account${st.accounts === 1 ? '' : 's'} read.` }),
        job.error ? h('p', { class: 'down', text: job.error }) : null,
        job.error ? h('button', { class: 'btn', type: 'button', text: 'Try again', onclick: async () => {
          await post('/api/first-run', { action: 'sync' }); tick();
        } }) : null, msg);
      else {
        const connect = h('button', { class: 'btn' + (linked.length ? '' : ' primary'), type: 'button', text: linked.length ? 'Link another' : 'Link a brokerage', onclick: async () => {
          connect.disabled = true;
          const r = await post('/api/snaptrade/connect', {});
          if (r) { W.opened = true; W.portal = r.url; if (!clientBrowser()) openLink(r.url); }
          tick();
        } });
        s2 = stepCard(2, 3, 'Link a brokerage', 'now',
          h('p', { text: 'Choose Link a brokerage, then open SnapTrade in this browser. Pick your broker and sign in on its page. Basis has read-only access.' }),
          linked.length ? h('div', { class: 'wlinked' }, linked.map((c) => h('div', {}, ci(CI.check), h('span', { text: `${c.broker} is linked` })))) : null,
          W.portal && !job.running ? h('div', { class: 'cbtns' }, signInLink(W.portal), h('span', { class: 'dim', text: 'The link works for five minutes.' })) : null,
          W.opened && !linked.length ? h('p', { class: 'wwait' }, h('i'), 'Waiting for the link. Finish in your browser, then come back: this page notices by itself.') : null,
          st.error ? h('p', { class: 'down', style: 'font-size:13.5px', text: st.error }) : null,
          job.running ? h('p', { class: 'wwait' }, h('i'), job.step) : null,
          job.running && job.waiting ? h('button', { class: 'btn small', type: 'button', text: 'Continue without waiting', onclick: async () => { await post('/api/first-run', { action: 'skip-wait' }); tick(); } }) : null,
          job.running && job.waiting ? h('p', { class: 'faint', style: 'font-size:12.5px;margin:6px 0 0', text: 'If you go on now, the holdings SnapTrade has not finished show from today until it is done; Basis then fills in the past by itself.' }) : null,
          job.error && !job.running ? h('p', { class: 'down', style: 'font-size:13.5px', text: job.error }) : null,
          h('div', { class: 'cbtns', style: 'margin-top:12px' }, job.running ? null : connect,
            (linked.length || job.error) && !job.running ? h('button', { class: 'btn primary', type: 'button', text: job.error ? 'Try again' : 'Continue', onclick: async () => { await post('/api/first-run', { action: 'sync' }); tick(); } }) : null), msg);
      }
      // 3. an AI for the Customize page, optional (web/connect.js)
      let s3;
      if (!synced) s3 = stepCard(3, 3, st.local && !st.service ? 'Connect an AI (optional)' : 'Open Basis', 'wait');
      else {
        const done = async (value) => { await post('/api/first-run', { action: 'agent', value }); ST.welcome = false; ST.wz = null; document.body.classList.remove('setup'); await load(true); go('/'); };
        if (!st.local || st.service) {
          s3 = stepCard(3, 3, 'Open Basis', 'now',
            h('p', { class: 'dim', text: 'An AI for the Customize page is optional. You can connect one later on the computer running Basis.' }),
            h('button', { class: 'btn primary', type: 'button', text: 'Open Basis', onclick: () => done('skipped') }));
        } else {
          // the list keeps its own state, so it is made once and not again with every look at the setup
          if (!W.connect) {
            W.connect = h('div');
            W.openLater = h('span', { class: 'faint', style: 'font-size:12.5px;align-self:center', text: 'You can do this later from the Customize page.' });
          }
          s3 = stepCard(3, 3, 'Connect an AI (optional)', 'now',
            h('p', { text: 'The Customize page is a chat that changes Basis for you: add a metric, fix something, recolor a chart. Sign in to whichever one you already use. It runs on this computer, on your own account with them.' }),
            W.connect,
            h('p', { class: 'faint', style: 'font-size:12.5px', text: 'Basis sends them nothing until you send a message. Then they get your message, what you attach, and the program\u2019s code they read.' }),
            h('div', { class: 'cbtns', style: 'margin-top:14px' },
              h('button', { class: 'btn primary', type: 'button', text: 'Open Basis', onclick: () => done(W.signed ? 'ready' : 'skipped') }), W.openLater));
          if (!W.list) queueMicrotask(() => { if (!W.list && W.connect.isConnected) W.list = connect().list(W.connect, { windows: st.platform === 'windows', onReady: (ts) => { W.signed = ts.some((t) => t.signed); W.openLater.hidden = W.signed; } }); });
        }
      }
      const check = h('details', { class: 'wcheck' }, h('summary', { text: 'Want to check the program before you give it a key?' }),
        h('p', { class: 'dim', text: 'Basis is plain source code on your computer, and nothing in it is hidden. Open its folder in Claude Code or another coding agent and paste this:' }),
        codeBox(SECURITY_PROMPT, 'prompt'),
        h('p', { class: 'faint', style: 'font-size:12.5px;margin:8px 0 0', text: 'The program folder: ' + st.folder }));
      check.open = !!W.checkOpen;
      check.addEventListener('toggle', () => { W.checkOpen = check.open; });
      const active = document.activeElement, keep = active && box.contains(active) && active.matches('input') ? active.getAttribute('aria-label') : null;
      fill(box, h('div', { class: 'whero' }, h('img', { src: '/static/icon.svg', alt: '', width: 56, height: 56 }),
        h('div', {}, h('h1', { text: 'Welcome to Basis' }), h('p', { class: 'sub', text: 'Add your SnapTrade key, link a brokerage and open Basis. Your records stay on the computer running Basis.' }))),
        st.local ? check : null, s1, s2, s3, h('p', { class: 'faint wfoot', text: `Basis ${st.version}` }));
      if (keep) { const again = box.querySelector(`input[aria-label="${keep}"]`); if (again) again.focus(); }
    };
    let last = '';
    async function tick() {
      if (!live()) return;
      const st = await api('/api/first-run').catch(() => null);
      if (!st || !live()) return;
      const sig = JSON.stringify([st.has_keys, st.connections, st.job, st.ready, st.agent, st.error, W.msg, W.editKeys, W.opened, W.portal, st.manage]);
      if (sig !== last) { last = sig; paint(st); }
    }
    await tick();
    const loop = setInterval(() => { if (!live()) { clearInterval(loop); return; } if (!box.querySelector('input:focus')) tick(); }, 3000);
  }
  // updates: a button in the top bar when a newer version is out, and a note after one was installed
  const updateBtn = $('#updateBtn');
  async function checkUpdate() {
    if (!APP().manage || APP().mode !== 'desktop') { updateBtn.hidden = true; ST.update = null; return; }
    const u = await api('/api/update').catch(() => null);
    if (!u) return;
    ST.update = u;
    const show = u.supported && (u.available || u.installer_only || (u.last && !u.last.seen) || u.busy);
    updateBtn.hidden = !show;
    if (show) fill(updateBtn, h('i'), u.last && !u.last.seen && !u.available ? 'Updated' : 'Update');
    paintUpPop(u);
  }
  // ---- What's new: a window once after each update (web/whatsnew.js), each new thing with a way straight to it ----
  let wnMod = null;
  function goCard(title, located = false) {
    if (!located) {
      const views = { 'Pages in the menu': 'dashboard', 'Upload a statement': 'data', 'Basis on your phone': 'settings',
        'Basis Server Mode': 'settings', 'Notifications': 'settings', 'Phone alerts': 'settings', 'Margin rates per stock': 'settings', 'Country': 'settings' };
      go('/settings?view=' + (views[title] || 'features'));
    }
    let n = 0;
    const t = setInterval(() => {
      const el = [...document.querySelectorAll('.card h2')].find((x) => (x.childNodes[0] || {}).textContent === title);
      if (!el && ++n < 50) return;
      clearInterval(t);
      if (!el) return;
      const c = el.closest('.card');
      const section = c.closest('.setsec');
      if (section?.hidden) {
        history.replaceState(history.state, '', '/settings?view=' + section.id.slice(4));
        render(); return goCard(title, true);
      }
      c.scrollIntoView({ behavior: 'smooth', block: 'center' });
      c.classList.add('flash');
      setTimeout(() => c.classList.remove('flash'), 2200);
    }, 100);
  }
  async function openWhatsNew(version, auto) {
    wnMod = wnMod || await import('/static/whatsnew.js').catch(() => null);
    const n = wnMod && wnMod.NOTES[version];
    if (!n) return false;
    const m = ST.model || {};
    const fits = (it) => !it.need || (it.need === 'sells_options' ? m.sells_options : it.need === 'margin' ? (m.margin || []).length
      : it.need === 'us' ? (m.country || 'US') === 'US' : it.need === 'notify' ? canNotify()
        : it.need === 'desktop' ? (m.app || {}).mode === 'desktop' : it.need === 'servermode' ? !!(m.app || {}).servermode : true);
    const groups = n.groups.map((g) => ({ ...g, items: g.items.filter(fits) })).filter((g) => g.items.length);
    const prev = document.activeElement;
    const close = () => {
      ov.remove(); document.removeEventListener('keydown', esc);
      api('/api/whatsnew', { json: { version } }).catch(() => null);
      if (APP().manage && ST.update && ST.update.last && !ST.update.last.seen && ST.update.last.to === version) api('/api/update', { json: { action: 'dismiss' } }).then(checkUpdate).catch(() => null);
      if (prev && prev.focus) prev.focus();
    };
    const esc = (e) => { if (e.key === 'Escape') close(); };
    const way = (it) => {
      if (it.act === 'notify') {
        if (notesOn()) return h('span', { class: 'wnon', text: 'On' });
        return h('button', { type: 'button', class: 'wnlink', text: it.label + ' →', onclick: async (e) => { const button = e.currentTarget; button.disabled = true; if (await setNotes(true)) fill(button.parentNode, h('span', { class: 'wnon', text: 'On' })); else button.disabled = false; } });
      }
      if (it.on && !m[it.on]) return h('button', { type: 'button', class: 'wnlink', text: 'Turn it on in Data and Settings →', onclick: () => { close(); goCard(it.card); } });
      if (it.href) return h('button', { type: 'button', class: 'wnlink', text: it.label + ' →', onclick: () => { close(); go(it.href); } });
      if (it.card) return h('button', { type: 'button', class: 'wnlink', text: it.label + ' →', onclick: () => { close(); goCard(it.card); } });
      return null;
    };
    const item = (it) => h('div', { class: 'wnitem' }, h('b', { text: it.title }), h('p', { text: it.text }),
      h('div', { class: 'wnways' }, way(it), it.site ? h('a', { class: 'wnsite', href: it.site[1], target: '_blank', rel: 'noopener', text: it.site[0] }) : null));
    const x = h('button', { type: 'button', class: 'wnx', 'aria-label': 'Close', title: 'Close', onclick: close }, '\u00d7');
    const panel = h('div', { class: 'wnp', tabindex: '-1' },
      h('div', { class: 'wnhead' }, h('div', {}, h('span', { class: 'wneye', text: auto ? 'Just updated' : 'What\u2019s new' }), h('h2', { id: 'wnTitle', text: `Basis ${version}` }),
        h('p', { text: `What changed since ${n.from}.` })), x),
      h('div', { class: 'wnbody' }, groups.map((g) => h('section', { class: 'wnsec' }, h('h3', { text: g.title }), h('div', { class: 'wngrid' }, g.items.map(item)))),
        n.small && n.small.length ? h('section', { class: 'wnsec' }, h('h3', { text: 'Smaller things' }), h('ul', { class: 'wnsmall' }, n.small.map((t) => h('li', { text: t })))) : null),
      h('div', { class: 'wnfoot' }, h('a', { href: `https://github.com/Connor-03/Basis/releases/tag/v${version}`, target: '_blank', rel: 'noopener', text: 'Every change, in detail' }),
        h('button', { type: 'button', class: 'btn primary', text: 'Got it', onclick: close })));
    const ov = h('div', { class: 'wn', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'wnTitle', onclick: (e) => { if (e.target === ov) close(); } }, panel);
    document.body.append(ov);
    document.addEventListener('keydown', esc);
    if (auto) upPop.hidden = true;
    panel.focus();                                   // the window itself, so no button opens with a focus ring
    return true;
  }
  async function maybeWhatsNew() {
    if (ST.wnChecked || !ST.model || !(ST.model.app || {}).ready) return;
    ST.wnChecked = true;
    const d = await api('/api/whatsnew').catch(() => null);
    if (d && d.seen !== d.version) openWhatsNew(d.version, true);
  }

  // the same news as a pop-up in the top right corner, until it is closed with its X (once per version)
  const upPop = h('div', { class: 'uppop', role: 'status', 'aria-live': 'polite', hidden: true });
  document.body.append(upPop);
  function paintUpPop(u) {
    const moved = !!(u.last && !u.last.seen && u.last.switched);           // to Premium or back, often at the same version
    const fresh = moved || !!(u.last && !u.last.seen && !u.available && !u.installer_only) && !(wnMod && wnMod.NOTES[u.last.to]);
    const out = (u.available || u.installer_only) && u.popup_closed !== u.latest && !u.busy;
    if (!u.supported || !(fresh || out)) { upPop.hidden = true; return; }
    const x = h('button', { type: 'button', class: 'uppop-x', 'aria-label': 'Close', title: 'Close' }, '\u00d7');
    x.addEventListener('click', async () => {
      upPop.hidden = true;
      await api('/api/update', { json: fresh ? { action: 'dismiss' } : { action: 'popup', version: u.latest } }).catch(() => null);
      checkUpdate();
    });
    fill(upPop, moved ? [h('div', { class: 'uppop-head' }, h('i'), h('b', { text: u.last.switched === 'premium' ? 'Basis Premium is on' : 'You are back on free Basis' }), x),
      h('p', { text: 'Your data and settings are as they were.' }),
      u.last.switched === 'premium' ? h('div', { class: 'cbtns' }, h('button', { type: 'button', class: 'btn small primary', text: 'See what you have', onclick: () => { x.click(); go('/settings?view=upgrade'); } })) : null]
      : [h('div', { class: 'uppop-head' }, h('i'), h('b', { text: fresh ? `Basis updated to ${u.last.to}` : `Basis ${u.latest} is out` }), x),
      h('p', { text: fresh ? `You were on ${u.last.from}. Your data and settings are as they were.` : `You have ${u.current}. Updating takes under a minute, keeps your data, and puts the old version back if the new one does not start.` }),
      h('div', { class: 'cbtns' }, h('button', { type: 'button', class: 'btn small primary', text: fresh ? 'What changed' : 'See what’s new', onclick: openUpdate }))]);
    upPop.hidden = false;
  }
  const waitRestart = async (box) => {
    fill(box, h('div', { class: 'loading', text: 'Restarting. This takes up to a minute.' }));
    await new Promise((r) => setTimeout(r, 3500));
    for (let i = 0; i < 120; i++) {
      try { const r = await fetch('/api/status', { headers: { 'X-Requested-With': 'finance' } }); if (r.ok) { location.reload(); return; } } catch (e) { /* still down */ }
      await new Promise((r) => setTimeout(r, 1500));
    }
    fill(box, h('div', { class: 'alert bad', text: 'Basis did not come back. Close this window and start it again; if the update was the cause, the previous version is restored.' }));
  };
  function openUpdate() {
    const u = ST.update;
    if (!u) return;
    const body = h('div', {});
    const paint = () => {
      const kids = [];
      if (u.last && !u.last.seen) {
        const files = u.last.replaced || [];
        kids.push(h('div', { class: 'card flat', style: 'margin-bottom:14px' }, h('h3', { text: `Updated to ${u.last.to}` }),
          h('p', { class: 'dim', style: 'font-size:13.5px', text: files.length ? `The update replaced ${files.length} file${files.length === 1 ? '' : 's'} you had changed. Your versions are saved in the folder ${u.last.kept} inside the program folder.` : `You were on ${u.last.from}. Nothing of yours was replaced.` }),
          u.current_notes ? h('div', { class: 'md', style: 'margin:4px 0 12px' }, md(u.current_notes)) : null,
          files.length ? h('div', { class: 'cfiles', style: 'margin-bottom:10px' }, files.map((f) => h('span', { class: 'tag', text: f }))) : null,
          h('div', { class: 'cbtns' },
            files.length ? h('button', { class: 'btn small primary', type: 'button', text: 'Ask for them back in Customize', onclick: async () => {
              CHAT.draft = `Basis was just updated from ${u.last.from} to ${u.last.to}. The update replaced these files I had changed: ${files.join(', ')}. My versions are saved in ${u.last.kept}/. Compare each with the new file and bring my changes back where they still make sense, without undoing what the update fixed. Tell me what you did.`;
              try { localStorage.setItem('basis.chatDraft', CHAT.draft); } catch (e) { /* no storage */ }
              await api('/api/update', { json: { action: 'dismiss' } }).catch(() => null); closeSheet(); checkUpdate(); go('/customize');
            } }) : null,
            h('button', { class: 'btn small', type: 'button', text: 'OK', onclick: async () => { await api('/api/update', { json: { action: 'dismiss' } }).catch(() => null); closeSheet(); checkUpdate(); } }))));
      }
      if (u.available || u.installer_only) {
        kids.push(h('h2', { text: `Basis ${u.latest} is out` }), h('p', { class: 'sub', text: `You have ${u.current}.` }),
          u.notes ? h('div', { class: 'card flat md', style: 'margin-bottom:14px' }, md(u.notes)) : null);
        if (u.installer_only) kids.push(h('p', { class: 'dim', text: 'This version needs the new installer.' }), h('button', { class: 'btn primary', type: 'button', text: 'Open the download page', onclick: () => openLink(u.url) }));
        else {
          if (u.customized.length) kids.push(h('div', { class: 'alert' }, icon(WARN_ICON), h('div', {}, h('b', { text: `You have changed ${u.customized.length} file${u.customized.length === 1 ? '' : 's'}. ` }),
            'Basis saves copies in the program folder before it replaces your files. You can use Customize to bring changes back afterwards.',
            h('div', { class: 'cfiles', style: 'margin-top:8px' }, u.customized.map((f) => h('span', { class: 'tag', text: f }))))));
          const err = h('p', { class: 'down', style: 'font-size:13.5px', text: u.error && !u.busy ? u.error : '' });
          kids.push(h('p', { class: 'dim', style: 'font-size:13.5px', text: 'The current version is copied aside first. If the new one does not start, the old one is put back.' }),
            h('div', { class: 'cbtns' },
              h('button', { class: 'btn primary', type: 'button', text: 'Update now', onclick: async (e) => {
                e.target.disabled = true;
                try { await api('/api/update', { json: { action: 'apply' } }); } catch (er) { err.textContent = er.message; e.target.disabled = false; return; }
                const watch = setInterval(async () => {
                  const s2 = await api('/api/update').catch(() => null);
                  if (!s2) { clearInterval(watch); waitRestart(body); return; }
                  if (s2.error && !s2.busy) { clearInterval(watch); err.textContent = s2.error; e.target.disabled = false; return; }
                  e.target.textContent = s2.step || 'Working';
                  if (s2.step === 'Restarting') { clearInterval(watch); waitRestart(body); }
                }, 700);
              } }),
              h('button', { class: 'btn', type: 'button', text: 'Later', onclick: closeSheet }),
              h('button', { class: 'linkish', type: 'button', text: 'Stop checking for updates', onclick: async () => { await api('/api/update', { json: { check: false } }).catch(() => null); closeSheet(); updateBtn.hidden = true; } })), err);
        }
      }
      fill(body, ...kids);
    };
    paint();
    openSheet(body);
  }
  updateBtn.addEventListener('click', openUpdate);
  let upg = null;
  const upgrade = () => (upg = upg || window.basisUpgrade({ h, fill, api, icon, md, waitRestart, app: APP }));    // web/upgrade.js
  // the last card in Settings: version, updates, where things are, and who made it
  async function aboutCard(box) {
    const [u, f] = await Promise.all([APP().manage ? api('/api/update').catch(() => null) : null, api('/api/first-run').catch(() => null)]);
    if (!box.isConnected) return;
    const msg = h('span', { class: 'faint', style: 'font-size:12.5px' });
    const kv = (a, v) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', { text: v }));
    const auto = h('input', { type: 'checkbox', checked: u && u.check });
    auto.addEventListener('change', async () => { await api('/api/update', { json: { check: auto.checked } }).catch(() => null); msg.textContent = auto.checked ? 'Basis will look for new versions.' : 'Basis will not look for new versions or contact GitHub.'; });
    fill(box, h('h2', { text: 'About Basis' }),
      kv('Version', (u && u.current) || (f && f.version) || '-'),
      h('div', { style: 'margin:8px 0 4px' }, h('button', { type: 'button', class: 'btn small', text: 'What\u2019s new in this version', onclick: async () => {
        if (!(await openWhatsNew((u && u.current) || (f && f.version)))) msg.textContent = 'Nothing is listed for this version.';
      } })),
      f && f.folder ? kv('Program folder', f.folder) : null, f && f.data_folder ? kv('Your data', f.data_folder) : null,
      u && u.supported ? h('div', { style: 'margin-top:12px' },
        h('label', { class: 'check' }, auto, APP().edition === 'premium' ? ' Look for new versions (asks finance.connoraherne.com twice a day, sends nothing about you)' : ' Look for new versions (asks GitHub twice a day, sends nothing about you)'),
        h('div', { style: 'display:flex;gap:12px;align-items:center;margin-top:10px;flex-wrap:wrap' },
          h('button', { class: 'btn small', type: 'button', text: 'Check now', onclick: async () => {
            msg.textContent = 'Checking';
            const r = await api('/api/update', { json: { action: 'check' } }).catch((e) => ({ error: e.message }));
            ST.update = r; await checkUpdate();
            msg.textContent = r.error ? 'Could not check: ' + r.error : r.available || r.installer_only ? `Version ${r.latest} is out.` : 'You have the newest version.';
            if (r.available || r.installer_only) openUpdate();
          } }), msg))
        : h('p', { class: 'faint', style: 'font-size:12.5px;margin:10px 0 0', text: !APP().manage ? 'Updates are managed on the computer running Basis.' : APP().service ? 'Run the latest Linux installer on the home server to enable updates.' : u && u.mode === 'server' ? 'This copy runs from its source on a server and is updated there.' : 'This copy runs from its source and is updated with git.' }),
      h('div', { class: 'cbtns', style: 'margin-top:14px' },
        h('button', { class: 'btn small', type: 'button', text: 'Source on GitHub', onclick: () => openLink('https://github.com/Connor-03/Basis') })),
      h('p', { class: 'credit' }, 'Built by Connor Aherne, assisted by Agentic Intelligence. ',
        h('a', { href: 'https://connoraherne.com', target: '_blank', rel: 'noopener', text: 'connoraherne.com', onclick: (e) => { e.preventDefault(); openLink('https://connoraherne.com'); } })),
      h('p', { class: 'faint', style: 'font-size:12px;margin:6px 0 0', text: 'Basis shows your own records and public market data. It is not financial advice, and its estimates (the margin buffer above all) can be wrong: your broker’s own numbers are the ones that count.' }));
  }
  // while the desktop window is open the page checks in, and says goodbye when it closes, so the program can stop
  let deskHooks = false;
  function desktopHooks() {
    if (deskHooks || APP().mode !== 'desktop') return;
    deskHooks = true;
    setInterval(() => { fetch('/api/ping', { headers: { 'X-Requested-With': 'finance' } }).catch(() => {}); }, 10000);
    if (APP().local) window.addEventListener('pagehide', () => { try { fetch('/api/bye', { keepalive: true, headers: { 'X-Requested-With': 'finance' } }); } catch (e) { /* closing anyway */ } });
    checkUpdate();
    setTimeout(checkUpdate, 90e3);                // the program asks GitHub just after it starts: catch that answer
    setInterval(checkUpdate, 600e3);
  }

  // ---- Doom Dashboard (fin/doom.py cycles) -------------------------------------------------------------------------
  async function doomPage(page) {
    page.classList.add('wide');
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', { text: 'Doom Dashboard' }),
      h('p', { class: 'sub', text: 'Doom cycles from start to peak to calm, how big the fall is, and every past era.' })),
      h('a', { class: 'more', href: '/market', text: 'Doom score details' })));
    const body = h('div', {}, loadingView('Reading the doom cycle'));
    page.append(body);
    const d = await getDoom(false).catch((e) => ({ error: e.message }));
    if (ST.page !== 'doom' || !body.isConnected) return;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    const now = d.now || {}, cyc = d.cycle || {}, cur = cyc.current, rules = cyc.rules || {}, es = cyc.era_stats;
    const kv = (a, v, cls) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', { class: cls || '', text: v }));
    // 1. the cycle
    const phases = ['Rising', 'Peaking', 'Easing', 'Calming'];
    const stepper = h('div', { class: 'phases' }, [...phases, 'Ended'].map((ph) => h('span', { class: cur && cur.phase === ph ? 'on' : '', text: ph })));
    const cycCard = h('div', { class: 'card' }, h('div', { class: 'panel-head' }, ht('Doom cycle'), h('span', { class: 'tag ' + (cur ? 'bad' : ''), text: cur ? 'On' : 'Standby' })),
      cur ? h('div', {},
        h('div', { class: 'dhead' }, h('div', { class: 'dscore', text: dnum(cur.now) }),
          h('div', {}, h('div', { class: 'dlabel', text: now.label || '' }), h('div', { class: 'faint', style: 'font-size:12px', text: `Peak so far ${dnum(doomPeak(cur))} on ${longDate(doomPeakDate(cur))}` }))),
        stepper,
        h('div', { style: 'margin-top:12px' },
          kv('Started', `${longDate(cur.start)} (${cur.length} trading days)`),
          isNum(cur.high) ? kv('Peak so far', `${cur.high.toFixed(0)}, ${doomPeakHow(cur)}`) : null,
          cur.before ? kv('Highest on the earlier scoring', `${cur.before.high.toFixed(0)}, ${cur.before.src === 'seen' ? 'as you saw it live, ' : ''}${shortDate(cur.before.date)}`) : null,
          kv(isNum(cur.high) ? 'Highest close' : 'Peak so far', `${dnum(cur.peak)}, ${cur.days_since_peak === 0 ? 'today' : cur.days_since_peak === 1 ? '1 trading day ago' : cur.days_since_peak + ' trading days ago'}`),
          kv('S&P 500 since the start', spct(cur.spx_from_start, 1), tone(cur.spx_from_start)),
          kv(`Calm days (under ${rules.calm})`, `${cur.calm_days} of ${rules.calm_days}`)),
        es ? h('p', { class: 'dim', style: 'font-size:13px;margin:12px 0 0', text: `The ${es.count} eras since 2010 peaked at a median ${dnum(es.median_peak)}, a median ${Math.round(es.median_days_to_peak)} trading days after they started. The S&P 500’s low came a median ${Math.round(Math.abs(es.median_low_vs_peak))} days from the doom peak, and it fell a median ${pct(-es.median_drop, 1)} from the start of the cycle to its low.` }) : null)
      : h('p', { class: 'dim', text: `No cycle is on. One starts when the doom score reaches ${rules.start}. Score now ${isNum(now.score) ? dnum(now.score) : '-'}.` }),
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: `Rules: a cycle starts at ${rules.start}; its peak is the highest score until it ends; it ends after ${rules.calm_days} trading days in a row under ${rules.calm}. Rising means a new high in the last 3 trading days, Easing means 10 or more points under the peak. A cycle that peaks at ${rules.era} or higher is an era of doom. These rules, and every past cycle, use the closing reading of each day. The peak shown for this cycle is the highest reading at any moment, which can sit above the highest close.` }));
    // 2. this cycle against past eras
    const eras = cyc.eras || [];
    const show = eras.slice(-5);
    const ERA_COLORS = ['#3987e5', '#9A7AE0', '#4FB39A', '#C8A045', '#A7A3C6'];
    const maxLen = Math.max(...show.map((e) => e.path.length), cur ? cur.path.length : 0, 2);
    const idx = Array.from({ length: maxLen }, (_, i) => i);
    const series = show.map((e, k) => ({ name: `${e.name || 'Era'} (${e.peak_date.slice(0, 4)})`, color: ERA_COLORS[k], values: idx.map((i) => e.path[i] ?? null), width: 1.6, opacity: 0.75 }));
    if (cur) series.push({ name: 'This cycle', color: 'var(--s-doom)', values: idx.map((i) => cur.path[i] ?? null), width: 3 });
    const pathBox = h('div', { class: 'chart' });
    const pathCard = h('div', { class: 'card' }, ht('This cycle against the last five eras'),
      h('p', { class: 'dim', style: 'margin:0 0 8px;font-size:13px', text: 'Doom score by trading day since each cycle started.' }),
      h('div', { class: 'legend' }, series.map((sr) => h('span', {}, mkKey(sr.color), sr.name))), pathBox);
    // 3. eras table
    const allEras = [...eras].reverse();
    const eraRows = [...(cur ? [{ ...cur, name: 'This cycle', current: true }] : []), ...allEras];
    const scares = cyc.scares || [];
    const eraCard = h('div', { class: 'card' }, ht(`Eras of doom since 2010 (peak ${rules.era} or higher)`, 'Eras of doom'),
      table([
        { label: 'Era', sort: (e) => e.start, get: (e) => h('div', {}, h('div', { style: e.current ? 'font-weight:600;color:var(--text)' : '', text: e.name || 'Unnamed' }), h('div', { class: 'faint', style: 'font-size:12px', text: `${shortDate(e.start)} to ${e.end ? shortDate(e.end) : 'now'}` })) },
        { label: 'Peak', r: true, get: (e) => h('div', {}, h('div', { class: 'mono', text: dnum(e.peak) }), h('div', { class: 'faint', style: 'font-size:12px', text: shortDate(e.peak_date) })) },
        { label: 'Days to peak', r: true, m: true, get: (e) => String(e.days_to_peak) },
        { label: 'Length', r: true, m: true, get: (e) => `${e.length} days` },
        { label: 'S&P 500 fell', r: true, cls: () => 'down', get: (e) => spct(e.spx_drop, 1) },
        { label: 'S&P low vs doom peak', r: true, m: true, sort: (e) => e.low_vs_peak_days, get: (e) => (e.low_vs_peak_days === 0 ? 'same day' : `${Math.abs(e.low_vs_peak_days)} days ${e.low_vs_peak_days > 0 ? 'after' : 'before'}`) },
        { label: '3 months after peak', r: true, cls: (e) => tone(e.spx_from_peak['63']), get: (e) => (isNum(e.spx_from_peak['63']) ? spct(e.spx_from_peak['63'], 1) : '-') },
        { label: '1 year after peak', r: true, cls: (e) => tone(e.spx_from_peak['252']), get: (e) => (isNum(e.spx_from_peak['252']) ? spct(e.spx_from_peak['252'], 1) : '-') }], eraRows, { limit: 6 + (cur ? 1 : 0), what: 'eras' }),
      h('div', { class: 'line', style: 'margin-top:10px' },
        h('span', { class: 'faint', style: 'font-size:12.5px', text: `Plus ${scares.length} smaller cycles that peaked at ${rules.start} or more but under ${rules.era}.` })));
    const cycle = h('div', { class: 'grid g2 stack' }, cycCard, pathCard);
    const buy = d.buyability ? h('div', { class: 'block card' }, ht('Buyability'), buyBody(d.buyability, true)) : null;
    fill(body, cycle, buy, h('div', { class: 'block' }, eraCard), movesBlock());
    requestAnimationFrame(() => lineChart(pathBox, { dates: idx.map(() => '2000-01-01'), series, yrange: [0, 100], yfmt: (v) => v.toFixed(0), fmt: (v) => (isNum(v) ? dnum(v) : '-'),
      height: 260, label: 'Doom cycles by day', ticks: idx.filter((i) => i % (maxLen > 100 ? 40 : 20) === 0).map((i) => [i, `day ${i}`]), titleFmt: (_, i) => `Day ${i}`,
      refs: [{ y: rules.era, color: 'rgba(229,72,77,0.5)' }] }));
  }

  // ---- Euphoria Dashboard (fin/euphoria.py) -------------------------------------------------------------------------
  async function euphoriaPage(page) {
    page.classList.add('wide');
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', { text: 'Euphoria Dashboard' }),
      h('p', { class: 'sub', text: 'The mirror of the Doom score: how hard greed is pushing prices up, what the market looked like at your own highs, and what came after.' })),
      h('a', { class: 'more', href: '/doom', text: 'Doom Dashboard' })));
    const body = h('div', {}, loadingView('Scoring every trading day since 2010'));
    page.append(body);
    const d = await getEuph(false).catch((e) => ({ error: e.message }));
    if (ST.page !== 'euphoria' || !body.isConnected) return;
    if (!d || d.error || !d.now) { fill(body, h('div', { class: 'alert', text: (d && d.error) || 'No euphoria score data yet.' })); return; }
    const now = d.now, cyc = d.cycle || {}, rules = cyc.rules || {}, tops = d.tops || [], cur = cyc.current;
    const kv = (a, v, cls) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', { class: cls || '', text: v }));
    const med = (xs) => { const v = xs.filter(isNum).sort((a, b) => a - b); return v.length ? (v.length % 2 ? v[(v.length - 1) / 2] : (v[v.length / 2 - 1] + v[v.length / 2]) / 2) : null; };
    const lastTop = tops.length ? tops[tops.length - 1] : null;
    // 1. today, the scale, the groups, today against past tops
    const top = h('div', { class: 'grid g2 stack' },
      h('div', { class: 'card' }, ht('Euphoria score'), euphHead(d, true), doomGauge(d, 'eu'), doomGroups(d, euphColor),
        h('p', { class: 'dim', style: 'font-size:13.5px;margin:14px 0 0', text: euphLine(d) }), euphGuard(d)),
      h('div', { class: 'card' }, ht('Today against past tops'),
        doomCompare(d, euphColor, lastTop ? [{ name: 'Your last high', date: lastTop.date, score: lastTop.score, panel: lastTop.panel }] : []),
        h('div', { class: 'dnotes' }, d.marks.map((mk) => h('p', {}, h('b', { text: `${mk.name}. ` }),
          `The score peaked at ${dnum(mk.score)} on ${longDate(mk.date)}. The S&P 500 topped on ${longDate(mk.spx_top)} and fell ${pct(-mk.spx_fall, 1)} by ${longDate(mk.spx_low)}` + (mk.spx_back ? `; it was back above that high on ${longDate(mk.spx_back)}.` : '.'))),
          lastTop ? h('p', {}, h('b', { text: 'Your last high. ' }), `${longDate(lastTop.date)}, with the score at ${dnum(lastTop.score)}. Your portfolio then fell ${pct(-lastTop.fall, 1)} by ${longDate(lastTop.low_date)}.`) : null)));
    // 2. the cycle, and what selling the top would have done
    const phases = ['Rising', 'Peaking', 'Fading', 'Cooling'];
    const cycCard = h('div', { class: 'card' }, h('div', { class: 'panel-head' }, ht('Euphoria cycle'), h('span', { class: 'tag ' + (cur ? 'good' : ''), text: cur ? 'On' : 'Standby' })),
      cur ? h('div', {},
        h('div', { class: 'dhead' }, h('div', { class: 'dscore', text: dnum(cur.now) }),
          h('div', {}, h('div', { class: 'dlabel', text: now.label }), h('div', { class: 'faint', style: 'font-size:12px', text: `Peak so far ${dnum(cur.peak)} on ${longDate(cur.peak_date)}` }))),
        h('div', { class: 'phases eu' }, [...phases, 'Ended'].map((ph) => h('span', { class: cur.phase === ph ? 'on' : '', text: ph }))),
        h('div', { style: 'margin-top:12px' },
          kv('Started', `${longDate(cur.start)} (${cur.length} trading days)`),
          kv('Peak so far', `${dnum(cur.peak)}, ${cur.days_since_peak === 0 ? 'today' : cur.days_since_peak === 1 ? '1 trading day ago' : cur.days_since_peak + ' trading days ago'}`),
          kv('S&P 500 since the start', spct(cur.spx_from_start, 1), tone(cur.spx_from_start)),
          kv(`Cool days (under ${rules.calm})`, `${cur.calm_days} of ${rules.calm_days}`)))
        : h('p', { class: 'dim', text: `No cycle is on. One starts when the score reaches ${rules.start}. Score now ${dnum(now.score)}.` }),
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: `Rules, the mirror of a doom cycle: a cycle starts at ${rules.start}; its peak is the highest score until it ends; it ends after ${rules.calm_days} trading days in a row under ${rules.calm}. Rising means a new high in the last 3 trading days, Fading means 10 or more points under the peak, Cooling means under ${rules.calm}. A cycle that peaks at ${rules.era} or higher is an era of euphoria. Closing readings only.` }));
    // 3. history, with your own highs on it
    const range = ST.euRange || '5Y';
    const chips = h('div', { class: 'chips' }, ['1Y', '2Y', '5Y', 'All'].map((k) => h('button', { class: 'chip' + (range === k ? ' on' : ''), text: k === 'All' ? 'Since 2010' : k, onclick: () => { ST.euRange = k; render(); } })));
    const hsr = d.history, back = { '1Y': 366, '2Y': 731, '5Y': 1827 }[range];
    let i0 = 0;
    if (back) { const s0 = new Date(Date.now() - back * 864e5).toISOString().slice(0, 10); i0 = Math.max(0, hsr.dates.findIndex((x) => x >= s0)); }
    const chartBox = h('div', { class: 'chart' });
    const histCard = h('div', { class: 'card' }, h('div', { class: 'head' }, ht('Euphoria score over time', null, { style: 'margin:0' }), chips),
      h('div', { class: 'legend' }, h('span', {}, mkKey('var(--s-euph)'), 'Euphoria score'), h('span', {}, mkKey('var(--s-doom)'), 'Doom score'),
        tops.length ? h('span', {}, mkKey('var(--gold)', true), 'Your highs') : null, h('span', {}, h('i', { class: 'dash' }), 'Today’s level'), h('span', {}, mkKey('rgba(69,201,166,0.22)', true), 'Euphoric (80 and up)')),
      chartBox);
    // 4. your own highs
    const big = tops.filter((t) => t.max_before >= rules.start), cold = tops.filter((t) => t.score < 50);
    const topsLine = !tops.length ? '' : [`At ${big.length} of your ${tops.length} highs the score had reached ${rules.start} or more in the month before`,
      big.length ? `, and those falls were a median ${pct(-med(big.map((t) => t.fall)), 0)}.` : '.',
      cold.length ? ` ${cold.length === 1 ? 'One' : cold.length} came with the score under 50 (${cold.map((t) => shortDate(t.date)).join(', ')}): bounces inside fearful markets, not euphoria.` : ''].join('');
    const topsCard = h('div', { class: 'card' }, ht('Your highs, and what the market looked like'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: `Every high of your time-weighted return that was followed by a fall of 15% or more. ${topsLine}` }),
      table([
        { label: 'Your high', get: (t) => h('div', {}, h('div', { text: shortDate(t.date) }), t.name ? h('div', { class: 'faint', style: 'font-size:12px', text: t.name }) : null) },
        { label: 'Euphoria', r: true, get: (t) => h('div', { class: 'stackr' }, scoreChip(t.score), Math.round(t.max_before) > Math.round(t.score) ? h('div', { class: 'faint', style: 'font-size:11.5px', text: `${dnum(t.max_before)} on ${shortDate(t.max_before_date)}` }) : null) },
        { label: 'What ran hottest', get: (t) => h('span', { class: 'dim', style: 'font-size:12.5px', text: euHot(d, t.hot) }) },
        { label: '3 months before', r: true, m: true, cls: (t) => tone(t.run_up_3m), get: (t) => spct(t.run_up_3m, 0) },
        ...((ST.model || {}).margin_on ? [{ label: 'Leverage', r: true, m: true, get: (t) => (isNum(t.leverage) ? t.leverage.toFixed(2) + 'x' : '-') }] : []),
        { label: 'Then you fell', r: true, get: (t) => h('div', { class: 'stackr' }, h('span', { class: 'down', text: spct(t.fall, 1) }), h('div', { class: 'faint', style: 'font-size:11.5px', text: `by ${shortDate(t.low_date)}` })) },
        { label: 'S&P 500 same days', r: true, m: true, cls: (t) => tone(t.spx_same), get: (t) => spct(t.spx_same, 1) },
        { label: 'Doom in the fall', r: true, m: true, get: (t) => scoreChip(t.doom_peak, doomColor) },
        { label: 'Back above it', r: true, sort: (t) => t.back || '9999-12-31', get: (t) => (t.back ? shortDate(t.back) : `not yet (${spct(t.now_vs_high, 0)})`) }], [...tops].reverse()),
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: 'Euphoria shows the reading on the day, and under it the highest in the month before when that was higher. What ran hottest is the three readings with the highest scores that day.' + ((ST.model || {}).margin_on ? ' Leverage is everything held over your own money across all accounts.' : '') }));
    // 5. every cycle
    const past = [...(cyc.past || [])].reverse();
    const cycRows = [...(cur ? [{ ...cur, name: 'This cycle', current: true }] : []), ...past];
    const cycTable = h('div', { class: 'card' }, ht('Every euphoria cycle since 2010'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: `Each cycle starts at ${rules.start}. The peak of an open cycle can still change.` }),
      table([
        { label: 'Cycle', sort: (e) => e.start, get: (e) => h('div', {}, h('div', { style: e.current ? 'font-weight:600;color:var(--text)' : '', text: e.name || 'Unnamed' }), h('div', { class: 'faint', style: 'font-size:12px', text: `${shortDate(e.start)} to ${e.end ? shortDate(e.end) : 'now'}, ${e.length} days` })) },
        { label: 'Peak', r: true, get: (e) => h('div', { class: 'stackr' }, scoreChip(e.peak), h('div', { class: 'faint', style: 'font-size:11.5px', text: shortDate(e.peak_date) })) },
        { label: 'Hottest at the peak', m: true, get: (e) => h('span', { class: 'dim', style: 'font-size:12.5px', text: euHot(d, e.hot) }) },
        { label: 'Trading days to peak', r: true, get: (e) => String(e.days_to_peak) }], cycRows, { limit: 8 + (cur ? 1 : 0), what: 'cycles' }));
    // 6. what followed each level
    const at70 = (d.levels || []).find((x) => x.level === 70), any = d.any;
    const lvCard = h('div', { class: 'card' }, ht('What followed each level'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: `${at70 ? `Euphoria has not reliably predicted falls. ${oddsFell(at70, any)} ` : ''}Each case is the first day the score reached the level after 40 trading days below it, measured from the next close, returns with dividends. Where the time after one overlaps an earlier one, it is left out. Past results only, not a forecast.` }),
      table([
        { label: 'First reached', get: (x) => h('span', { style: x.now ? 'font-weight:600;color:var(--text)' : '', text: x.level ? `${x.level}${x.now ? ' (today)' : ''}` : 'Any day since 2010' }) },
        { label: 'Fell 5% or more in 6 months', r: true, get: (x) => (x.level ? oddsCount(x.fell5, x.n_6m) : share(x.fell5, x.n_6m)) },
        { label: 'Fell 10% or more', r: true, get: (x) => (x.level ? oddsCount(x.fell10, x.n_6m) : share(x.fell10, x.n_6m)) },
        { label: 'Median deepest fall', r: true, cls: (x) => (isNum(x.median_fall) ? 'down' : 'faint'), get: (x) => oddsMed(x.median_fall, x.n_6m) },
        { label: 'Worst', r: true, m: true, cls: () => 'down', get: (x) => `${spct(x.worst_fall, 1)} (${shortDate(x.worst_date)})` },
        { label: 'Higher a year later', r: true, get: (x) => (x.level ? oddsCount(x.up_12m, x.n_12m) : share(x.up_12m, x.n_12m)) },
        { label: 'Median year', r: true, m: true, cls: (x) => (isNum(x.median_12m) ? tone(x.median_12m) : 'faint'), get: (x) => oddsMed(x.median_12m, x.n_12m) }], any && any.n_6m ? [...(d.levels || []), any] : [], { sort: false }));
    // 7. every reading, today against past tops
    const cell = (raw, score, col = euphColor) => h('div', { class: 'dcell' }, h('span', { text: raw }), isNum(score) ? scoreChip(score, col) : null);
    const snaps = [now, ...d.marks];
    const rows = [{ kind: 'total', name: 'Euphoria score' }];
    for (const gr of d.groups) {
      rows.push({ kind: 'group', key: gr.key, name: `${gr.name} (${Math.round(gr.weight * 100)}%)` });
      d.components.filter((c) => c.group === gr.key).forEach((c) => rows.push({ kind: 'comp', c, name: c.name }));
    }
    rows.push({ kind: 'doom', name: 'Doom score that day' }, { kind: 'you', name: 'Your portfolio from its high (not scored)' });
    const cols = [{ label: 'Reading', get: (r) => h('span', { class: r.kind === 'comp' ? 'dim' : '', style: r.kind === 'comp' ? 'padding-left:12px' : 'font-weight:600', text: r.name }) },
      ...snaps.map((sn, k) => ({ label: k === 0 ? 'Today' : `${sn.name}, ${shortDate(sn.date)}`, r: true, get: (r) => {
        if (r.kind === 'total') return cell('', sn.score);
        if (r.kind === 'group') return cell('', sn.groups[r.key]);
        if (r.kind === 'doom') return cell('', sn.doom, doomColor);
        if (r.kind === 'you') return isNum(sn.you_dd) ? spct(sn.you_dd, 1) : '-';
        const x = sn.components[r.c.key] || {};
        return cell(euRaw(r.c.unit, x.raw, r.c.unit === 'pe' ? sn.pe[r.c.key === 'spx_pe' ? 'spx' : 'ndx'] : null), x.score);
      } }))];
    const cmpCard = h('div', { class: 'card' }, ht('Every reading, today against past tops'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: 'Each cell is the reading and its 0 to 100 greed score. P/E rows show the estimated P/E and how far it sits from its own 10-year median.' }),
      (() => { const t = table(cols, rows, { pin: (r) => r.kind !== 'comp' }); t.classList.add('dtable'); return t; })());
    const how = h('div', { class: 'card' }, h('h2', { text: 'How the score works' }),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 8px', text: 'Fourteen readings, each turned into 0 to 100 where 100 is the most greed. CNN Fear & Greed and Crypto Fear & Greed are already 0 to 100. Every other reading is ranked against every earlier trading day since 1990, or since its own data starts, once there are 252 of them: a VIX lower than on 89% of those days scores 89. No day is scored with anything that came after it, so past scores stay put, and a cycle that has ended keeps the class it was given. Readings are averaged inside their group, and the groups are weighted Greed 40%, Price heat 30%, Valuation 15%, Crypto 15%, as in the Doom score.' }),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 8px', text: 'Greed: CNN Fear & Greed, the VIX, the VIX against the 3-month VIX, the put/call ratio and the junk bond spread (low readings mean calm, few hedges and easy credit). Price heat: the S&P 500 and Nasdaq-100 against their 200-day averages, the S&P 500 one-year return, and how many of the last 21 trading days closed at a new 52-week high. Valuation: S&P 500 and Nasdaq-100 P/E against their 10-year medians. Crypto: Crypto Fear & Greed and Bitcoin against its 200-day average.' }),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 8px', text: 'Both scores come from the same data, so they move close to mirror images. Near a high the Doom score’s price readings all sit near the bottom of their range, calm market or manic one; this score swaps them for readings that keep climbing in a melt-up, so it can tell the two apart.' }),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:0', text: 'Your highs come from your time-weighted return, so deposits and withdrawals do not count. Sources: the Doom score’s (Yahoo, CNN, alternative.me, multpl.com, worldperatio.com), refreshed with it.' }));
    fill(body, top, h('div', { class: 'block' }, cycCard), h('div', { class: 'block' }, histCard), h('div', { class: 'block' }, topsCard),
      h('div', { class: 'block' }, cycTable), h('div', { class: 'block' }, lvCard), h('div', { class: 'block' }, cmpCard), h('div', { class: 'block' }, how));
    const dates = hsr.dates.slice(i0), vals = hsr.score.slice(i0), dv = hsr.doom.slice(i0), spx = hsr.spx.slice(i0);
    requestAnimationFrame(() => lineChart(chartBox, { dates, series: [{ name: 'Euphoria score', color: 'var(--s-euph)', values: vals }, { name: 'Doom score', color: 'var(--s-doom)', values: dv, width: 1.2, opacity: 0.45 }],
      yrange: [0, 100], yfmt: (v) => v.toFixed(0), fmt: (v) => (isNum(v) ? dnum(v) : '-'), height: 280, label: 'Euphoria score over time',
      bands: [{ lo: 80, hi: 100, fill: 'rgba(69,201,166,0.10)' }], refs: [{ y: now.score }], titleFmt: (dd) => longDate(dd),
      extraTip: (i) => [{ label: 'S&P 500', value: isNum(spx[i]) ? spx[i].toLocaleString('en-US', { maximumFractionDigits: 0 }) : '-' }],
      markers: tops.filter((t) => t.date >= dates[0]).map((t) => ({ date: t.date, value: t.score, color: 'var(--gold)', label: 'Your high, euphoria', text: dnum(t.score) })) }));
  }

  // ---- moves: decisions you log, then and now --------------------------------------------------------------
  function movesBlock() {
    const box = h('div', { class: 'block card moves-card' }, h('div', { class: 'panel-head' }, ht('Your moves')), h('div', { class: 'loading', text: 'Loading' }));
    (async () => {
      if (!ST.moves || Date.now() - ST.moves.at > 60e3) {
        const gen = ST.portfolioGen;
        const d = await api('/api/moves').catch((e) => ({ error: e.message }));
        if (gen !== ST.portfolioGen || !box.isConnected) return;
        ST.moves = { d, at: Date.now() };
      }
      fill(box, ...movesBody(ST.moves.d));
    })();
    return box;
  }
  function movesBody(d) {
    const head = h('div', { class: 'panel-head' }, ht('Your moves'),
      h('button', { class: 'btn small', text: ST.moveEdit ? 'Close' : 'Log a move', onclick: () => { ST.moveEdit = ST.moveEdit ? null : {}; fill(box0(), ...movesBody(d)); } }));
    if (d.error) return [head, h('div', { class: 'alert bad', text: d.error })];
    const list = d.moves || [];
    const out = [head, h('p', { class: 'dim', style: 'margin:0 0 12px;font-size:13.5px', text: 'The decisions you make in a cycle, with the picture when you made them and how each has played out since. Quantities and prices you leave blank are filled from your trades on that day or the three after.' })];
    if (ST.moveEdit) out.push(moveForm(d, ST.moveEdit));
    if (!list.length && !ST.moveEdit) out.push(h('p', { class: 'dim', text: 'Nothing logged yet.' }));
    out.push(h('div', { class: 'moves' }, list.map((mv) => moveRow(mv, d))));
    return out;
  }
  const box0 = () => document.querySelector('.moves-card');
  function moveRow(mv, d) {
    const t = mv.then || {}, n = d.now || {}, r = mv.result || {};
    const cell = (label, a, b, fmt, cls) => [h('span', { class: 'faint', text: label }), h('span', { class: 'mono', text: isNum(a) ? fmt(a) : '-' }), h('span', { class: 'mono ' + (cls || ''), text: isNum(b) ? fmt(b) : '-' })];
    const doomTxt = (x, l) => (isNum(x) ? dnum(x) + (l ? ' ' + l : '') : '-');
    const grid = h('div', { class: 'mv-grid' },
      h('span', {}), h('span', { class: 'faint', text: t.live ? 'Then' : `On ${shortDate(mv.d)}` }), h('span', { class: 'faint', text: 'Now' }),
      ...cell('Net worth', t.net_worth, n.net_worth, (v) => money(v, 0), tone((n.net_worth || 0) - (t.net_worth || 0))),
      ...((ST.model || {}).margin_on ? [...cell('Margin buffer', t.buffer, n.buffer, (v) => money(v, 0), isNum(n.buffer) ? (n.buffer < 0 ? 'down' : 'up') : ''),
        ...cell('Margin loan', t.loan, n.loan, (v) => money(v, 0))] : []),
      h('span', { class: 'faint', text: 'Doom score' }), h('span', { class: 'mono', text: doomTxt(t.doom, t.doom_label) }), h('span', { class: 'mono', text: doomTxt(n.doom, n.doom_label) }),
      ...cell('S&P 500', t.spx, n.spx, (v) => v.toLocaleString('en-US', { maximumFractionDigits: 0 }), tone((n.spx || 0) - (t.spx || 0))),
      ...cell('Bitcoin', t.btc, n.btc, (v) => price(v, 0), tone((n.btc || 0) - (t.btc || 0))));
    let res = null;
    const leg = (x) => (x && x.symbol ? `${qty(x.qty)} ${x.symbol.replace('-USD', '')}${isNum(x.price) ? ' at ' + money(x.price, x.price < 10 ? 2 : 0) : ''}` : '');
    const ahead = (v, what) => (isNum(v) ? h('div', { class: 'mv-res ' + tone(v) }, `${v >= 0 ? what[0] : what[1]} ${money(Math.abs(v), 0)} so far`) : null);
    if (mv.kind === 'sell' && r.sold) {
      res = h('div', {}, h('div', { text: `Sold ${leg(r.sold)}${isNum(r.proceeds) ? ` for ${money(r.proceeds, 0)}` : ''}.${isNum(r.sold_now) ? ` Kept, it would be worth ${money(r.sold_now, 0)} now.` : ''}` }),
        ahead(r.delta, ['Selling is ahead by', 'Selling cost']));
    } else if (mv.kind === 'buy' && r.bought) {
      res = h('div', {}, h('div', { text: `Bought ${leg(r.bought)}${isNum(r.cost) ? ` for ${money(r.cost, 0)}` : ''}.${isNum(r.bought_now) ? ` Worth ${money(r.bought_now, 0)} now.` : ''}` }), ahead(r.delta, ['Up', 'Down']));
    } else if (mv.kind === 'swap') {
      const parts = [];
      parts.push(r.sold && r.sold.symbol ? `Sold ${leg(r.sold)}${isNum(r.proceeds) ? ` (${money(r.proceeds, 0)})` : ' (sale not seen yet)'}.` : '');
      parts.push(r.bought && r.bought.symbol ? (isNum(r.cost) ? `Bought ${leg(r.bought)} (${money(r.cost, 0)}).` : `No ${r.bought.symbol} buy seen yet.`) : '');
      if (isNum(r.cash_kept)) parts.push(`Kept ${money(r.cash_kept, 0)} as cash.`);
      res = h('div', {}, h('div', { text: parts.filter(Boolean).join(' ') }),
        isNum(r.swap_now) ? h('div', { class: 'dim', text: `Now: ${money(r.bought_now, 0)} of ${r.bought.symbol} plus the cash is ${money(r.swap_now, 0)}; the ${r.sold.symbol.replace('-USD', '')} would be ${money(r.sold_now, 0)}.` }) : null,
        ahead(r.delta, ['The swap is ahead by', 'The swap is behind by']),
        (r.sold && r.sold.filled) || (r.bought && r.bought.filled) ? h('div', { class: 'faint', style: 'font-size:12px', text: 'Filled from your trades; edit the move to set exact numbers.' }) : null);
    } else if (mv.kind === 'transfer') {
      const st = r.status;
      const fromName = accountText({ account: r.from_name }, r.from, d.accounts);
      const toName = accountText({ account: r.to_name }, r.to, d.accounts);
      const txt = r.from_off && r.to_off ? 'Both accounts are switched off, so Basis does not follow this transfer.'
        : r.from_off ? `${fromName} is switched off, so Basis does not follow this transfer: what lands in ${toName} counts as new money coming in.`
        : r.to_off ? `${toName} is switched off, so Basis does not follow this transfer: what leaves ${fromName} counts as money going out.`
        : st === 'in transit' ? `${money(r.value, 0)} on the way to ${toName}${r.symbols_waiting ? ` (${r.symbols_waiting} holding${r.symbols_waiting === 1 ? '' : 's'}${r.cash_waiting > 0.5 ? ' and cash' : ''})` : ''}. It stays in your net worth while it moves, and counts toward ${toName}’s margin once it lands.`
        : st === 'arrived' ? `Arrived in ${toName}${r.arrived_on ? ' on ' + longDate(r.arrived_on) : ''}.`
        : st === 'gone' ? `Left ${fromName} but never showed up in ${toName} within 20 days.`
        : `Nothing has left ${fromName} yet${isNum(r.from_value) ? ` (${money(r.from_value, 0)} there now)` : ''}. Its holdings count as in transit from the day they leave until they land in ${toName}, keeping their buy dates and cost.`;
      res = h('div', {}, h('div', { text: `${fromName} to ${toName}.${r.expected && st !== 'arrived' && !r.from_off && !r.to_off ? ` Expected to clear ${longDate(r.expected)}.` : ''}` }), h('div', { class: 'dim', text: txt }),
        r.from_closed ? h('div', { class: 'faint', style: 'font-size:12px', text: `${fromName} reads zero and is off the dashboard.` }) : null);
    }
    const kindTag = { sell: 'Sold', buy: 'Bought', swap: 'Swap', transfer: 'Transfer', note: 'Note' }[mv.kind] || 'Note';
    return h('div', { class: 'mv' }, h('div', { class: 'mv-main' },
      h('div', { class: 'mv-head' }, h('div', {}, h('div', { class: 'faint', style: 'font-size:12px', text: longDate(mv.d) + (t.live && t.cycle_day ? ` · doom cycle day ${t.cycle_day}` : '') }), h('div', { class: 'mv-title', text: CENSOR ? kindTag : mv.title })),
        h('div', { style: 'display:flex;gap:8px;align-items:center' }, h('span', { class: 'tag', text: kindTag }),
          h('button', { class: 'btn small', text: 'Edit', onclick: () => { ST.moveEdit = mv; fill(box0(), ...movesBody(d)); box0().scrollIntoView({ block: 'start', behavior: 'smooth' }); } }))),
      mv.note && !CENSOR ? h('p', { class: 'mv-note', text: mv.note }) : null,
      res ? h('div', { class: 'mv-body' }, res) : null),
      grid);
  }
  function moveForm(d, mv) {
    if (CENSOR) return h('div', { class: 'form' }, 'Show amounts to edit a move.',
      h('button', { class: 'btn small', text: 'Cancel', onclick: () => { ST.moveEdit = null; render(); } }));
    const data = mv.data || {};
    const today = ST.model.today;
    const kind = h('select', {}, [['note', 'Note'], ['sell', 'Sold something'], ['buy', 'Bought something'], ['swap', 'Sold one thing for another'], ['transfer', 'Moved money between accounts']]
      .map(([v, l]) => h('option', { value: v, text: l, selected: (mv.kind || 'note') === v })));
    const dt = h('input', { type: 'date', value: mv.d || today });
    const title = h('input', { type: 'text', value: mv.title || '', placeholder: 'Sold $2,000 of BTC for margin room', style: 'flex:1;min-width:220px' });
    const note = h('textarea', { rows: 2, placeholder: 'Why, in your words', style: 'width:100%' }); note.value = mv.note || '';
    const legIn = (x) => ({ sym: h('input', { type: 'text', value: (x && x.symbol) || '', placeholder: 'Symbol', style: 'width:110px;text-transform:uppercase' }),
      q: h('input', { type: 'number', step: 'any', value: x && isNum(x.qty) && !x.filled ? x.qty : '', placeholder: 'Qty (blank: from trades)', style: 'width:170px' }),
      p: h('input', { type: 'number', step: 'any', value: x && isNum(x.price) && !x.filled ? x.price : '', placeholder: 'Price (blank: from trades)', style: 'width:180px' }) });
    const sold = legIn(data.sold), bought = legIn(data.bought);
    const accts = (d.accounts || []);
    const acctSel = (sel) => h('select', {}, h('option', { value: '', text: 'Pick an account' }), accts.map((a) => h('option', { value: a.id, text: accountLabel(accts, a) + (a.closed ? ' (closed)' : a.hidden ? ' (switched off)' : ''), selected: a.id === sel })));
    const from = acctSel(data.from), to = acctSel(data.to);
    const cash = h('input', { type: 'number', step: 'any', value: isNum(data.cash) ? data.cash : '', placeholder: 'Cash kept (blank: the difference)', style: 'width:230px' });
    const soldLine = h('div', { class: 'line' }, h('label', { class: 'f' }, 'Sold', sold.sym), sold.q, sold.p);
    const boughtLine = h('div', { class: 'line' }, h('label', { class: 'f' }, 'Bought', bought.sym), bought.q, bought.p);
    const cashLine = h('div', { class: 'line' }, cash);
    const expected = h('input', { type: 'date', value: data.expected || '' });
    const xferLine = h('div', { class: 'line' }, h('label', { class: 'f' }, 'From', from), h('label', { class: 'f' }, 'To', to), h('label', { class: 'f' }, 'Expected to clear', expected));
    const show = () => {
      const k = kind.value;
      soldLine.hidden = !(k === 'sell' || k === 'swap'); boughtLine.hidden = !(k === 'buy' || k === 'swap');
      cashLine.hidden = k !== 'swap'; xferLine.hidden = k !== 'transfer';
    };
    kind.onchange = show; show();
    const msg = h('div', { class: 'msg' });
    const legVal = (x) => (x.sym.value.trim() ? { symbol: x.sym.value.trim().toUpperCase(), qty: x.q.value, price: x.p.value } : null);
    const save = async (remove) => {
      try {
        if (remove && !confirm('Delete this move?')) return;
        const k = kind.value;
        await api('/api/moves', { json: remove ? { id: mv.id, remove: true } : { id: mv.id, d: dt.value, title: title.value, note: note.value, kind: k,
          data: { sold: (k === 'sell' || k === 'swap') ? legVal(sold) : null, bought: (k === 'buy' || k === 'swap') ? legVal(bought) : null,
            cash: k === 'swap' ? cash.value : null, from: k === 'transfer' ? from.value : null, to: k === 'transfer' ? to.value : null,
            expected: k === 'transfer' ? expected.value : null, accounts: data.accounts } } });
        ST.moveEdit = null; ST.moves = null;
        if (k === 'transfer' || mv.kind === 'transfer' || remove) await load(true);
        render();
      } catch (e) { msg.textContent = e.message; }
    };
    return h('div', { class: 'form mv-form' },
      h('div', { class: 'line' }, h('label', { class: 'f' }, 'What', kind), h('label', { class: 'f' }, 'Date', dt), h('label', { class: 'f', style: 'flex:1' }, 'Title', title)),
      soldLine, boughtLine, cashLine, xferLine, note,
      h('div', { class: 'line' }, h('button', { class: 'btn primary', text: mv.id ? 'Save changes' : 'Log it', onclick: () => save(false) }),
        mv.id ? h('button', { class: 'btn danger', text: 'Delete', onclick: () => save(true) }) : null,
        h('span', { class: 'faint', style: 'font-size:12.5px', text: mv.id ? '' : 'A move dated today is stamped with the numbers right now.' })), msg);
  }

  async function market(page) {
    page.append(h('h1', { text: 'Market' }), h('p', { class: 'sub', text: 'How scared the market is and how expensive stocks are, each against its own history.' }));
    const doomBox = h('section', { class: 'block' }, h('div', { class: 'loading', text: 'Loading the doom score' }));
    page.append(doomBox);
    doomSection(doomBox);
    page.append(h('h2', { class: 'section-title', text: 'Valuation' }), h('p', { class: 'sub', text: 'Price divided by earnings for the S&P 500 and the Nasdaq-100, and the Shiller P/E, which uses ten years of earnings so one bad year cannot distort it.' }));
    const body = h('div', {}, loadingView('Reading market valuations'));
    page.append(body);
    const mk = await marketData().catch((e) => ({ error: e.message }));
    if (ST.page !== 'market') return;
    if (mk.error) { fill(body, h('div', { class: 'alert bad', text: mk.error })); return; }
    const win = ST.valWin || '20';
    const winLabel = { 10: 'last 10 years', 20: 'last 20 years', all: 'all history' }[win];
    const chips = h('div', { class: 'chips' }, [['10', '10 years'], ['20', '20 years'], ['all', 'All history']].map(([k, l]) =>
      h('button', { class: 'chip' + (win === k ? ' on' : ''), text: l, onclick: () => { ST.valWin = k; render(); } })));
    const o = mk.overall || {};
    const sideZ = (z) => (isNum(z) ? `${z >= 0 ? '+' : ''}${z.toFixed(2)}` : '-');
    const head = h('div', { class: 'card' },
      h('div', { class: 'label', text: 'On average, stocks look' }),
      h('div', { class: 'big', style: 'font-family:var(--sans);font-weight:600', text: o.verdict ? o.verdict + (o.lean ? `, ${o.lean}` : '') : 'Not enough data yet' }),
      h('p', { class: 'dim', style: 'margin:6px 0 0;font-size:14px', text: `Average distance of the ${o.count || 3} measures below from their typical level over the last 20 years: ${sideZ(o.z)} spreads. Within 1 spread is fair value; 1 to 2 above is overvalued, more than 2 strongly overvalued (and the same below for undervalued).` }));
    const cards = ['sp500_pe', 'ndx_pe', 'cape'].filter((k) => mk.series[k]).map((k) => {
      const sr = mk.series[k], w = sr.windows[win] || {};
      const box = h('div', { class: 'chart' });
      const card2 = h('div', { class: 'card' },
        h('div', { class: 'head', style: 'margin-bottom:6px' }, h('div', {}, h('div', { class: 'label', text: sr.name }), h('div', { class: 'mid', text: sr.current.toFixed(2) })),
          h('span', { class: 'tag ' + (VERDICT_TONE[w.verdict] || ''), text: w.verdict || '' })),
        h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: isNum(w.mean) ? `Typical over the ${winLabel}: ${w.mean.toFixed(1)}. Today is ${sideZ(w.z)} spreads from it and higher than ${pct(w.percentile, 0)} of months since ${shortDate(w.from)}.` : 'Not enough history for this window.' }),
        h('div', { class: 'legend' }, h('span', {}, mkKey('var(--s-blue)'), 'P/E'), h('span', {}, h('i', { class: 'dash' }), 'Typical'), h('span', {}, mkKey('rgba(57,135,229,0.16)', true), 'Fair zone (within 1 spread)')),
        box, h('p', { class: 'faint', style: 'font-size:12px;margin:6px 0 0', text: `Reading from ${shortDate(sr.date)}. Source: ${mk.sources[k]}.` }));
      const hist = sr.history.filter(([d]) => win === 'all' || d >= (w.from || ''));
      const vals = hist.map(([, v]) => v);
      const sorted = [...vals].sort((a, b) => a - b);
      const cap = sorted.length ? Math.max(sorted[Math.floor(sorted.length * 0.9)] * 1.3, (w.mean || 0) + 4 * (w.sd || 0)) : null;
      requestAnimationFrame(() => lineChart(box, {
        dates: hist.map(([d]) => d), series: [{ name: 'P/E', color: 'var(--s-blue)', values: vals }],
        fmt: (v) => (isNum(v) ? v.toFixed(2) : '-'), yfmt: (v) => v.toFixed(0), height: 230, ymax: cap, label: sr.name + ' over time',
        bands: isNum(w.mean) && isNum(w.sd) ? [{ lo: w.mean - w.sd, hi: w.mean + w.sd, fill: 'rgba(57,135,229,0.10)' }] : [],
        refs: isNum(w.mean) ? [{ y: w.mean }, ...(isNum(w.sd) ? [{ y: w.mean + 2 * w.sd, dash: '2 4' }, { y: w.mean - 2 * w.sd, dash: '2 4' }] : [])] : [],
        titleFmt: (d) => new Date(d + 'T12:00:00').toLocaleString('en-US', { month: 'short', year: 'numeric' }),
        extraTip: (i) => (isNum(w.mean) && isNum(w.sd) ? [{ label: 'vs typical', value: sideZ((vals[i] - w.mean) / w.sd) + ' spreads' }] : []) }));
      return card2;
    });
    const m2 = (ST.model || {}).m2, yg0 = mk.yield_gap, perf = (ST.model || {}).performance || {}, loans = ST.model?.margin || [];
    let m2Card = null;
    if (m2) {
      const box = h('div', { class: 'chart' });
      const mo = m2.history.months, mv = m2.history.values, yoyD = [], yoyV = [];
      for (let i = 12; i < mo.length; i++) { yoyD.push(mo[i] + '-15'); yoyV.push(mv[i] / mv[i - 12] - 1); }
      const gap = (v, good) => (isNum(v) ? h('span', { class: (v >= 0) === good ? 'up' : 'down', text: `${Math.abs(v * 100).toFixed(2)} pts ${v >= 0 ? 'over' : 'under'} M2` }) : '');
      const per = periodReturns(ST.model).find((r) => r[0] === '1Y') || [];
      const kv = (a, ...v) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', {}, ...v));
      m2Card = h('div', { class: 'card' }, ht('M2 money supply: the bar to beat'),
        h('div', { class: 'grid g4 stack-m' },
          tile('M2 growth, last 12 months', pct(m2.yoy, 2), '', `through ${monthYear(m2.month)}`),
          tile('Last 3 months, yearly pace', pct(m2.three_month, 2), '', 'where it is heading'),
          tile('Per year, last 10 years', pct(m2.cagr10, 2), '', `${pct(m2.cagr5, 2)} over 5, ${pct(m2.cagr20, 2)} over 20`),
          tile('M2 now', price(m2.value / 1e12, 2) + ' trillion', '', 'all the dollars in circulation and in the bank')),
        h('p', { class: 'dim', style: 'font-size:13.5px;margin:12px 0 8px', text: 'A return above M2’s growth beats the pace new dollars are made. A return under it loses ground even when the number is positive. A loan that costs less than M2’s growth is cheap money.' }),
        h('div', { class: 'grid g2 stack' },
          h('div', {},
            yg0 ? kv('10-year Treasury pays', `${yg0.treasury.toFixed(2)}%  `, gap(yg0.treasury / 100 - m2.yoy, true)) : null,
            ...loans.filter((x) => x.rate).map((x) => kv(`${marginName(ST.model, x)} loan costs`, pct(x.rate, 2), gap(x.vs_m2, false))),
            isNum(per[1]) ? kv('You, last 12 months', `${spct(per[1], 1)}  `, h('span', { class: tone(per[2]), text: m2Word(per[2]) })) : null,
            perf.bench && perf.bench.M2 ? kv(`You${perf.years >= 1 ? ' per year' : ' so far,'} since ${shortDate(perf.start)}`, `${spct(perf.annual, 1)}  `, gap(perf.annual - perf.bench.M2.annual, true)) : null,
            perf.bench && perf.bench.VOO && perf.bench.M2 ? kv(`VOO${perf.years >= 1 ? ' per year' : ''}, same dates`, `${spct(perf.bench.VOO.annual, 1)}  `, gap(perf.bench.VOO.annual - perf.bench.M2.annual, true)) : null),
          h('div', {}, h('div', { class: 'legend' }, h('span', {}, mkKey('var(--s-m2)'), 'M2 growth over the 12 months before')), box)),
        h('p', { class: 'faint', style: 'font-size:12px;margin:8px 0 0', text: m2.note }));
      requestAnimationFrame(() => lineChart(box, { dates: yoyD, series: [{ name: 'M2, 12-month growth', color: 'var(--s-m2)', values: yoyV }], fmt: (v) => pct(v, 2), yfmt: axisPct, height: 200, label: 'M2 growth over time',
        titleFmt: (d) => new Date(d + 'T12:00:00').toLocaleString('en-US', { month: 'short', year: 'numeric' }) }));
    }
    const yg = mk.yield_gap;
    const ygCard = yg ? h('div', { class: 'card' }, ht('Stocks against bonds'),
      h('div', { class: 'grid g3' }, tile('S&P 500 earnings yield', yg.earnings_yield.toFixed(2) + '%', '', '1 divided by the P/E'), tile('10-year Treasury', yg.treasury.toFixed(2) + '%', '', 'what a safe bond pays'),
        tile('Difference', (yg.gap > 0 ? '+' : '') + yg.gap.toFixed(2) + ' points', yg.gap < 0 ? 'down' : 'up', yg.gap < 0 ? 'bonds pay more than stock earnings' : 'stock earnings pay more than bonds')),
      h('p', { class: 'note', text: 'When the earnings yield is below the Treasury yield, investors are paying up for stocks and counting on growth; historically that has come before lower long-run returns more often than higher ones.' })) : null;
    fill(body, head, h('div', { class: 'head', style: 'margin:18px 0 10px' }, ht('Against their own history', null, { style: 'margin:0' }), chips),
      h('div', { class: 'grid' }, cards), ygCard ? h('section', { class: 'block' }, ygCard) : null, m2Card ? h('section', { class: 'block' }, m2Card) : null,
      h('p', { class: 'note', text: 'Trailing P/E jumps when earnings collapse (the S&P 500 read 123 in May 2009), so charts cap those spikes and the typical level is the median, not the average. Valuation says little about the next few months; it is a better guide to the next ten years.' }));
  }

  function risk(page, m) {
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', { text: 'Margin' }))));
    if (!m.margin_on) { page.append(h('p', { class: 'sub', text: 'Margin is off, so Basis leaves the loan, leverage and margin call math out of view.' }), h('div', { class: 'block' }, marginSwitchCard(m))); return; }
    if (!m.margin.length || m.margin.some((x) => !x.rate)) page.append(h('div', { class: 'block' }, marginSwitchCard(m)));
    if (!m.margin.length) return;
    const updates = [];
    page.updateQuotes = (latest) => updates.forEach((paintAccount) => paintAccount(latest));
    for (const mg of m.margin) {
      const acct = marginAccount(m, mg);
      const summary = (mg) => {
        return h('div', {}, h('p', { class: 'sub', text: `${marginName(m, mg)}. ${mg.note}` }), ...alerts({ margin: [mg], accounts: m.accounts, gaps: [] }),
        h('div', { class: 'grid g6' },
        tile('Equity', money(mg.equity, 0)), tile('Margin loan', money(mg.debt, 0)), tile('Maintenance', money(mg.requirement, 0), '', `${pct(mg.avg_maint, 0)} of holdings`),
        tile('Buffer (estimate)', money(mg.excess, 0), tone(mg.excess)), tile('Drop to a call', isNum(mg.drop_to_call) ? pct(mg.drop_to_call, 0) : 'No call', '', 'every stock falling together'),
        tile('Leverage', isNum(mg.leverage) ? mg.leverage.toFixed(2) + 'x' : '-', '', 'holdings / equity')),
        mg.rate ? h('div', { class: 'grid g3', style: 'margin-top:14px' },
          tile('Margin rate', pct(mg.rate, 2), isNum(mg.vs_m2) ? (mg.vs_m2 <= 0 ? 'up' : 'down') : '', (isNum(mg.vs_m2) ? `${Math.abs(mg.vs_m2 * 100).toFixed(2)} pts ${mg.vs_m2 <= 0 ? 'under' : 'over'} M2’s ${pct(mg.m2_yoy, 2)}. ` : '') + (mg.rate_change_at && mg.rate_below ? `${pct(mg.rate_below, 2)} if the loan drops under ${money(mg.rate_change_at, 0)}` : (mg.rate_source || ''))),
          tile('Interest at this loan', money(-mg.interest_year, 0) + ' a year', 'down', `${money(-mg.interest_year / 12, 0)} a month` + (mg.free ? `; the first ${money(mg.free, 0)} is free` : '')),
          tile('Last month’s charge implies', isNum(mg.rate_implied) ? pct(mg.rate_implied, 2) : '-', '', 'last charge over the average loan before it')) : null);
      };
      const stressTable = (mg) => card('If the market falls', table([
          { label: 'Everything drops', get: (r) => pct(r.drop, 0) },
          { label: 'Equity', r: true, get: (r) => money(r.equity, 0) },
          { label: 'Maintenance', r: true, get: (r) => money(r.requirement, 0) },
          { label: 'Buffer', r: true, cls: (r) => tone(r.excess), get: (r) => money(r.excess, 0) }], mg.stress));
      const holdings = (mg, model) => {
        const missing = new Set((model.positions || []).filter(noPrice).map((p) => p.symbol));
        const unpriced = (r) => missing.has(r.symbol);
        return h('section', { class: 'block' }, card('What each holding needs', table([
        { label: 'Holding', get: (r) => h('span', { class: 'sym', text: r.symbol }) },
        { label: 'Value', r: true, get: (r) => unpriced(r) ? 'No price' : money(r.value, 0) },
        { label: 'Rate', r: true, get: (r) => (isNum(r.pct) ? pct(r.pct, 0) : '-') },
        { label: 'Needs', r: true, get: (r) => unpriced(r) ? 'No price' : money(r.req, 0) },
        { label: 'Alone, a call after', r: true, m: true, sort: (r) => r.solo_drop, get: (r) => (!unpriced(r) && isNum(r.solo_drop) ? (r.solo_drop > 1 ? 'never' : pct(r.solo_drop, 0) + ' drop') : '-') },
        { label: 'Rate from', m: true, get: (r) => r.why }], mg.rows)));
      };
      let top = summary(mg), stress = stressTable(mg), rows = holdings(mg, m);
      page.append(top);
      const form = h('div', { class: 'form' });
      const bufIn = h('input', { type: 'number', step: '0.01', placeholder: 'e.g. -700' });
      const cashIn = h('input', { type: 'number', step: '0.01', placeholder: 'e.g. 61250' });
      const msg = h('div', { class: 'msg' });
      const estimate = (mg) => h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: `If your broker’s margin screen shows a different buffer, type it here and the estimate recalibrates the rates of the holdings you have not entered a rate for. The current estimate is ${money(mg.excess, 0)}.` + (acct?.linked ? ' The loan comes from your broker through SnapTrade.' : '') });
      let explanation = estimate(mg);
      form.append(explanation,
        h('div', { class: 'line' }, h('label', { class: 'f' }, 'Buffer your broker shows now', bufIn),
          acct?.linked ? null : h('label', { class: 'f' }, 'Margin balance owed today', cashIn),
          h('button', { class: 'btn primary', text: 'Recalibrate', onclick: async () => {
            try {
              if (cashIn.value) await api('/api/balance', { json: { account_id: acct.id, kind: 'cash', margin_balance: true, value: cashIn.value, note: 'entered on the Margin page' } });
              if (bufIn.value) { const r = await api('/api/margin-nudge', { json: { account_id: acct.id, buffer: bufIn.value } }); msg.textContent = `Done. The estimate was ${money(r.before, 0)}.`; }
              else msg.textContent = 'Saved.';
              delete bufIn.dataset.editing; delete cashIn.dataset.editing;
              await load(true);
              if (page.isConnected && !editingPrices()) redrawPrices();
            } catch (e) { msg.textContent = e.message; }
          } })), msg,
        mg.scale_note ? h('div', { class: 'dim', style: 'font-size:12.5px', text: mg.scale_note }) : '');
      // the loan's rate: typed in, or else read from the last interest charge
      const rateIn = h('input', { type: 'number', step: '0.01', min: '0', max: '30', placeholder: 'e.g. 6.25' }), freeIn = h('input', { type: 'number', step: '1', min: '0', placeholder: '0' });
      const rmsg = h('div', { class: 'msg' });
      if (mg.rate && mg.rate_source === 'the rate you entered') rateIn.value = (mg.rate * 100).toFixed(2);
      if (!CENSOR && mg.free) freeIn.value = mg.free;
      const rateForm = h('div', { class: 'form' },
        h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'Enter the yearly rate your broker charges on this loan. Left empty, the rate is worked out from the last interest charge. Some brokers charge nothing on the first part of a loan: enter that amount too if yours does.' + (mg.rate_source ? ` In use now: ${mg.rate_source}.` : '') }),
        h('div', { class: 'line' }, h('label', { class: 'f' }, 'Rate, % a year', rateIn), h('label', { class: 'f' }, 'Free amount, $', freeIn),
          h('button', { class: 'btn', text: 'Save', onclick: async () => {
            try { await api('/api/margin-rate', { json: { account_id: acct.id, rate: rateIn.value, free: freeIn.value } }); delete rateIn.dataset.editing; delete freeIn.dataset.editing;
              await load(true);
              if (page.isConnected && !editingPrices()) redrawPrices();
              else if (page.isConnected) rmsg.textContent = 'Saved. Finish the other edits to refresh.'; } catch (e) { rmsg.textContent = e.message; }
          } })), rmsg);
      if (!acct) page.append(h('p', { class: 'warn', text: 'Could not identify this account. Check Accounts in Settings.' }));
      else page.append(CENSOR ? h('p', { class: 'dim', text: 'Show amounts to edit the balance and loan terms.' })
        : h('section', { class: 'block grid g2' }, card('Line up the estimate', form), card('Your margin rate', rateForm)));
      page.append(h('section', { class: 'block grid g2' },
        stress,
        card('Interest paid by month, all accounts', (() => { const c = h('div', { class: 'chart' }); const mi = m.costs.margin_interest_by_month; requestAnimationFrame(() => barChart(c, { months: mi.map((r) => r.month), values: mi.map((r) => r.amount), color: 'var(--down)', name: 'Interest', height: 190 })); return c; })())));
      page.append(rows);
      updates.push((latest) => {
        const next = latest.margin.find((x) => acct && marginAccount(latest, x)?.id === acct.id);
        if (!next) return;
        top = replaceFigure(top, summary(next));
        stress = replaceFigure(stress, stressTable(next));
        rows = replaceFigure(rows, holdings(next, latest));
        explanation = replaceFigure(explanation, estimate(next));
      });
    }
  }

  async function activity(page, m) {
    const f = ST.actFilter;
    const kinds = [['', 'Everything'], ['trade', 'Buys and sells'], ['option', 'Options'], ['income', 'Income'], ['flow', 'Deposits and transfers'], ['expense', 'Interest and fees']];
    const acctSel = h('select', { onchange: (e) => { f.account = e.target.value; render(); } }, h('option', { value: '', text: 'All accounts' }), m.accounts.map((a) => h('option', { value: a.id, text: accountLabel(m.accounts, a), selected: String(a.id) === f.account })));
    const symIn = h('input', { type: 'text', placeholder: 'Symbol', value: f.symbol, onchange: (e) => { f.symbol = e.target.value.toUpperCase(); render(); } });
    page.append(h('h1', { text: 'Activity' }), h('p', { class: 'sub', text: 'Every row from your exports, newest first.' }),
      h('div', { class: 'head' }, h('div', { class: 'chips' }, kinds.map(([k, l]) => h('button', { class: 'chip' + (f.kind === k ? ' on' : ''), text: l, onclick: () => { f.kind = k; render(); } }))), h('div', { class: 'chips' }, acctSel, symIn)));
    const box = h('div', { class: 'card' }, h('div', { class: 'loading', text: 'Loading' }));
    page.append(box);
    const q = new URLSearchParams({ limit: 600 }); if (f.kind) q.set('kind', f.kind); if (f.symbol) q.set('symbol', f.symbol); if (f.account) q.set('account', f.account);
    const data = await api('/api/activity?' + q).catch((e) => ({ rows: [], error: e.message }));
    if (ST.page !== 'activity') return;
    fill(box, actTable(data.rows), data.rows.length >= 600 ? h('p', { class: 'note', text: 'Showing the newest 600. Filter to see older rows.' }) : null);
  }
  function actTable(rows) {
    const label = (r) => ({ trade: r.sub === 'drip' ? 'Reinvested' : r.code, option_trade: r.code, option_close: { expired: 'Expired', assigned: 'Assigned', exercised: 'Exercised' }[r.sub] || r.code, income: 'Income', expense: 'Cost', flow: 'Transfer', transfer_sec: 'Shares in/out', split: 'Split', option_ca: 'Adjusted' }[r.kind] || r.code);
    return table([
      { label: 'Date', get: (r) => shortDate(r.date) },
      { label: 'What', get: (r) => h('span', { class: 'tag', text: label(r) }) },
      { label: 'Account', get: (r) => accountText(r) },
      { label: 'Symbol', get: (r) => h('span', { class: 'sym', text: r.symbol || '' }) },
      { label: 'Description', m: true, get: (r) => h('span', { class: 'dim', text: CENSOR ? HID : r.desc }) },
      { label: 'Qty', r: true, get: (r) => (isNum(r.qty) ? holdingQty(r.symbol, r.qty) : '') },
      { label: 'Price', r: true, m: true, get: (r) => (isNum(r.price) ? price(r.price) : '') },
      { label: 'Amount', r: true, cls: (r) => tone(r.amount), get: (r) => r.missing_fx ? 'No exchange rate' : r.amount ? smoney(r.amount) : '' }], rows);
  }

  async function settings(page, m) {
    page.append(h('h1', { text: 'Data and Settings' }), h('p', { class: 'sub', text: 'Manage your dashboard, features, accounts and data.' }));
    const holder = h('div', {}, loadingView('Reading your data and settings'));
    page.append(holder);
    const sd = await api('/api/setup').catch((e) => ({ error: e.message }));
    if (!holder.isConnected) return;
    if (sd.error) { fill(holder, h('div', { class: 'alert bad', text: sd.error })); return; }
    const accountName = (id) => {
      const a = sd.accounts.find((x) => x.id === id);
      return a ? accountLabel(sd.accounts, a) + (a.hidden ? ' (switched off)' : '') : `Account #${id}`;
    };
    const pickAccount = (accounts) => h('select', {}, h('option', { value: '', text: 'Choose an account' }),
      accounts.map((a) => h('option', { value: a.id, text: accountName(a.id) })));
    const refresh = async () => { await load(true); render(); };
    // a long list shows its first rows until opened

    // upload
    const acctSel = pickAccount(sd.accounts);
    const file = h('input', { type: 'file', accept: '.csv,text/csv', hidden: true });
    const files = sd.imports.filter((i) => i.broker !== 'snaptrade'), syncs = sd.imports.length - files.length;
    const result = h('div', { class: 'result' });
    const drop = h('div', { class: 'drop' }, h('div', { text: 'Drop a CSV here or ' }, h('button', { class: 'linkish', text: 'choose a file', onclick: () => file.click() })),
      h('div', { class: 'faint', style: 'font-size:12.5px;margin-top:6px', text: 'Robinhood: Account, Reports and statements, Reports, Account activity (pick the widest date range). Fidelity and Schwab: a positions CSV works today. A Bitcoin wallet: Sparrow’s CSV of a wallet’s transactions, into an account of its own (a withdrawal to it from another account counts as a move).' }));
    const send = async (fl) => {
      if (!fl) return;
      const account = acctSel.value;
      if (!account) { result.textContent = 'Choose the account before adding a file.'; file.value = ''; acctSel.focus(); return; }
      result.textContent = `Reading ${fl.name}`;
      try {
        const buf = await fl.arrayBuffer();
        const r = await fetch('/api/import?account=' + account, { method: 'POST', body: buf, headers: { 'X-Requested-With': 'finance', 'X-Filename': encodeURIComponent(fl.name), 'Content-Type': 'text/csv' } });
        const d = await r.json(); if (!r.ok) throw new Error(d.error);
        fill(result, h('div', { class: 'up', text: `${d.kind}: ${d.added} new rows, ${d.skipped} already stored (${shortDate(d.first)} to ${shortDate(d.last)}).` }),
          d.unknown_codes.length ? h('div', { class: 'warn', text: 'Codes the console does not know yet (kept as cash rows): ' + d.unknown_codes.join(', ') }) : null);
        await refresh();
      } catch (e) { fill(result, h('div', { class: 'down', text: e.message })); }
    };
    file.addEventListener('change', () => send(file.files[0]));
    drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
    drop.addEventListener('dragleave', () => drop.classList.remove('over'));
    drop.addEventListener('drop', (e) => { e.preventDefault(); drop.classList.remove('over'); send(e.dataTransfer.files[0]); });
    const up = card('Upload a statement', h('div', { class: 'form' }, h('label', { class: 'f' }, 'Account', acctSel), drop, file, result),
      h('h3', { text: 'Uploads', style: 'margin-top:18px' }),
      files.length ? table([{ label: 'Account', get: (i) => accountName(i.account_id) }, { label: 'When', get: (i) => shortDate((i.created || '').slice(0, 10)) }, { label: 'File', get: (i) => h('span', { class: 'dim', text: i.filename }) },
        { label: 'Covers', m: true, get: (i) => `${shortDate(i.first_date)} to ${shortDate(i.last_date)}` }, { label: 'Added', r: true, sort: (i) => (i.undone ? -1 : i.rows_added), get: (i) => (i.undone ? 'undone' : `${i.rows_added} of ${i.rows_total}`) },
        { label: '', r: true, get: (i) => (i.undone ? '' : h('button', { class: 'btn small danger', text: 'Undo', onclick: async () => { if (confirm(`Remove the ${i.rows_added} rows this upload added?`)) { await api('/api/import/undo', { json: { id: i.id } }); await refresh(); } } })) }], files, { limit: 6, what: 'uploads' })
        : h('p', { class: 'faint', style: 'font-size:13px;margin:0', text: 'No files uploaded yet.' }),
      syncs ? h('p', { class: 'note', text: `Linked brokerages sync on their own (${syncs.toLocaleString('en-US')} times so far); those are not listed here.` }) : null);

    // data checks
    for (const [old, current] of Object.entries(m.symbol_aliases || {})) {
      up.append(h('p', { class: 'note', text: `Saved ticker change from ${old} to ${current} applies to every account.` }));
    }
    for (const text of portfolioNotes(m)) page.append(h('div', { class: 'alert', text }));
    const gaps = m.gaps || [];
    const opening = sd.opening, holdingAccount = pickAccount(sd.accounts);
    const holdingId = () => {
      if (!holdingAccount.value) { alert('Choose an account first.'); holdingAccount.focus(); return null; }
      return +holdingAccount.value;
    };
    const openTable = table([
      { label: 'Account', get: (o) => accountName(o.account_id) },
      { label: 'Holding', get: (o) => h('span', { class: 'sym', text: o.symbol }) },
      { label: 'Shares', r: true, get: (o) => qty(o.qty) },
      { label: 'Cost', r: true, get: (o) => (isNum(o.cost) ? money(o.cost, 0) : h('span', { class: 'faint', text: 'unknown' })) },
      { label: 'Why', m: true, get: (o) => h('span', { class: 'dim', style: 'font-size:12.5px', text: CENSOR ? HID : o.note }) },
      { label: '', r: true, get: (o) => h('button', { class: 'btn small', text: 'Edit', onclick: () => editOpening(o) }) }], opening, { limit: 8, what: 'holdings' });
    function editOpening(o) {
      if (CENSOR) { alert('Show amounts before editing shares.'); return; }
      const q = prompt(`${accountName(o.account_id)}. Shares of ${o.symbol} held before ${shortDate(o.as_of)} (0 to remove)`, o.qty);
      if (!q?.trim() || !isNum(+q)) return;
      if (+q === 0) { api('/api/opening/delete', { json: { id: o.id } }).then(refresh).catch((e) => alert(e.message)); return; }
      const c = prompt(`Total cost of those ${q} shares in dollars (blank if unknown)`, o.cost == null ? '' : o.cost); if (c === null) return;
      api('/api/opening', { json: { id: o.id, account_id: o.account_id, symbol: o.symbol, qty: q, cost: c, note: (o.note || '') + ' (edited)' } }).then(refresh).catch((e) => alert(e.message));
    }
    const est = gaps.flatMap((g) => g.basis_estimated || []);
    const checks = card('Holdings the history does not show',
      h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Shares a broker’s history never shows being bought (it starts after you got them, or skipped a reinvestment or reward) are filled in here: from shares sold before any buy, and from each broker’s own share counts when the account was linked. Each line says why.' }),
      openTable,
      h('div', { style: 'margin-top:10px', class: 'chips' }, h('label', { class: 'f' }, 'Account', holdingAccount),
        h('button', { class: 'btn small', text: 'Match a share count', onclick: async () => {
          const account_id = holdingId(); if (!account_id) return;
          if (CENSOR) { alert('Show amounts before entering shares.'); return; }
          const sym = prompt('Symbol')?.trim().toUpperCase(); if (!sym) return;
          const q = prompt(`Shares of ${sym} in ${accountName(account_id)} right now`); if (!q?.trim()) return;
          try {
            const r = await api('/api/reconcile', { json: { account_id, symbol: sym, qty: q, source: 'your count' } });
            alert(r.changed.length ? `Changed by ${r.changed[0].diff > 0 ? '+' : ''}${qty(r.changed[0].diff)}` : 'Already matches.');
            await refresh();
          } catch (e) { alert(e.message); }
        } }), h('button', { class: 'btn small', text: 'Add a holding', onclick: async () => {
          const account_id = holdingId(); if (!account_id) return;
          if (CENSOR) { alert('Show amounts before entering shares.'); return; }
          const sym = prompt('Symbol')?.trim().toUpperCase(); if (!sym) return;
          const q = prompt(`Shares of ${sym} in ${accountName(account_id)} before your first file`); if (!q?.trim()) return;
          const c = prompt('Total cost in dollars (blank if unknown)', ''); if (c === null) return;
          try { await api('/api/opening', { json: { account_id, symbol: sym, qty: q, cost: c } }); await refresh(); }
          catch (e) { alert(e.message); }
        } })),
      est.length ? h('p', { class: 'note', text: `${qty(est.length)} transferred-in lots use the market price on the transfer day as cost, because the broker did not send the original cost.` }) : null);

    function editAccount(a = {}) {
      const name = h('input', { type: 'text', maxlength: 60, value: a.name || '', placeholder: 'Fidelity Brokerage' });
      const broker = h('input', { type: 'text', maxlength: 30, value: a.broker || 'fidelity' });
      const kinds = { taxable: 'Taxable', roth: 'Roth IRA', traditional: 'Traditional IRA', ira: 'IRA',
        '401k': '401(k)', hsa: 'HSA', retirement: 'Other retirement', crypto: 'Crypto', other: 'Other' };
      const current = a.kind === '401(k)' ? '401k' : a.kind || 'taxable';
      if (!Object.hasOwn(kinds, current)) kinds[current] = current;
      const kind = h('select', {}, Object.entries(kinds).map(([value, text]) => h('option', { value, text, selected: value === current })));
      const margin = h('input', { type: 'checkbox', checked: !!a.margin });
      const update = () => {
        margin.disabled = !['taxable', 'other'].includes(kind.value);
        if (margin.disabled) margin.checked = false;
      };
      kind.addEventListener('change', update);
      update();
      const msg = h('div', { class: 'msg down' });
      const save = async (e) => {
        const button = e.currentTarget;
        if (!name.value.trim()) { msg.textContent = 'Enter an account name.'; name.focus(); return; }
        button.disabled = true;
        try {
          await api('/api/account', { json: { id: a.id, name: name.value.trim(), broker: broker.value.trim() || 'other',
            kind: kind.value, margin: !margin.disabled && margin.checked } });
          if (button.isConnected) closeSheet();
          await refresh();
        } catch (err) { msg.textContent = err.message; button.disabled = false; }
      };
      openSheet(h('h2', { text: a.id ? `Edit ${accountName(a.id)}` : 'Add an account' }),
        h('div', { class: 'form' }, h('label', { class: 'f' }, 'Account name', name),
          h('label', { class: 'f' }, 'Broker (robinhood, fidelity, schwab, other)', broker),
          h('label', { class: 'f' }, 'Type', kind), h('label', { class: 'check' }, margin, ' Margin account'),
          h('div', {}, h('button', { class: 'btn primary', text: 'Save', onclick: save })), msg));
      name.focus();
    }

    // accounts, each with a switch that leaves it out of everything without touching its data
    const acctSwitch = (a) => {
      const on = !a.hidden;
      return h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': `Count ${accountName(a.id)} in Basis`,
        title: on ? 'Counted everywhere. Click to leave it out.' : 'Left out of every page. Click to count it again.', onclick: async (e) => {
          const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
          try {
            await api('/api/account/hide', { json: { id: a.id, hidden: on } });
            await refresh();
          }
          catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
        } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    };
    const offCount = sd.accounts.filter((a) => a.hidden).length;
    const sources = sd.accounts.filter((a) => !a.hidden && a.broker === 'robinhood' && a.kind === 'taxable');
    const funding = Object.entries(sd.crypto_sources || {}).map(([id, source]) => {
      const label = `Robinhood Crypto funding for ${accountName(+id)}`;
      if (sources.length < 2) return h('p', { class: 'note', text: source
        ? `${label} comes from ${accountName(source)}.` : `${label} needs a visible taxable Robinhood account.` });
      const pick = pickAccount(sources);
      pick.value = source || '';
      pick.addEventListener('change', async () => {
        pick.disabled = true;
        try {
          await api('/api/crypto-source', { json: { crypto: +id, source: +pick.value || null } });
          await refresh();
        } catch (err) { pick.value = source || ''; pick.disabled = false; alert(err.message); }
      });
      return h('label', { class: 'f' }, label, pick,
        h('span', { class: 'note', text: 'Until you choose, no cash transfer is added to either account.' }));
    });
    const accts = card('Accounts',
      ...funding,
      h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Switch an account off to leave it out of Basis entirely: net worth, charts, holdings, margin, income and the dashboards all work as if it did not exist. It keeps syncing, so switching it back on brings it back up to date.' }),
      offCount ? h('p', { class: 'acoff', text: `${offCount} account${offCount === 1 ? ' is' : 's are'} switched off and not counted anywhere.` }) : null,
      table([
      { label: 'Counted', sort: (a) => (a.hidden ? 0 : 1), get: (a) => acctSwitch(a) },
      { label: 'Name', cls: (a) => (a.hidden ? 'faint' : ''), get: (a) => accountLabel(sd.accounts, a) }, { label: 'Broker', m: true, get: (a) => a.broker }, { label: 'Type', get: (a) => ({ '401k': '401(k)', hsa: 'HSA' })[a.kind] || a.kind },
      { label: 'Margin', get: (a) => (a.margin ? 'yes' : 'no') },
      { label: '', r: true, get: (a) => h('button', { class: 'btn small', text: 'Edit', onclick: () => editAccount(a) }) }], sd.accounts),
      h('div', { style: 'margin-top:10px' }, h('button', { class: 'btn small', text: 'Add an account', onclick: () => editAccount() })));

    // other assets and debts
    const man = card('Other assets and debts', h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Things no link or export covers, like a crypto wallet or cash at a bank. With a symbol (BTC-USD) the value follows the live price.' }),
      table([{ label: 'Name', get: (x) => x.label }, { label: 'Type', get: (x) => x.liability ? 'Debt' : 'Asset' }, { label: 'Holding', get: (x) => (x.symbol ? `${qty(x.qty)} ${x.symbol}` : '') }, { label: 'Value', r: true, get: (x) => (x.symbol ? 'live' : money(x.liability ? -x.value : x.value, 0)) },
        { label: 'Note', m: true, get: (x) => h('span', { class: 'dim', style: 'font-size:12.5px', text: CENSOR ? HID : x.note }) },
        { label: '', r: true, get: (x) => h('button', { class: 'btn small', text: 'Edit', onclick: () => editManual(x) }) }], sd.manual),
      h('div', { style: 'margin-top:10px' }, h('button', { class: 'btn small', text: 'Add an asset or debt', onclick: () => editManual({}) })));
    function editManual(x) {
      if (CENSOR) { alert('Show amounts before editing assets or debts.'); return; }
      const name = h('input', { type: 'text', value: x.label || '', maxlength: 60 });
      const type = h('select', {}, h('option', { value: 'asset', text: 'Asset' }), h('option', { value: 'debt', text: 'Debt', selected: !!x.liability }));
      const sym = h('input', { type: 'text', value: x.symbol || '', placeholder: 'BTC-USD or blank for a fixed value' });
      const amount = h('input', { type: 'number', step: 'any', min: 0, value: x.symbol ? x.qty : x.value });
      const cost = h('input', { type: 'number', step: 'any', value: x.cost });
      const unit = h('span'), msg = h('div', { class: 'msg down' });
      const update = () => { unit.textContent = sym.value.trim() ? 'Quantity' : 'Value in dollars'; };
      sym.addEventListener('input', () => {
        const before = unit.textContent; update();
        if (before !== unit.textContent) amount.value = '';
      });
      update();
      const save = async (e, remove) => {
        const button = e.currentTarget, label = name.value.trim(), symbol = sym.value.trim().toUpperCase();
        if (remove) { if (!confirm(`Delete ${x.label}?`)) return; }
        else if (!label || !amount.value || !amount.validity.valid || !cost.validity.valid) {
          msg.textContent = 'Enter a name and a nonnegative amount. Check the cost.'; return;
        }
        const kind = x.kind && !!x.symbol === !!symbol ? x.kind : symbol ? 'crypto' : 'other';
        button.disabled = true;
        try {
          if (remove) await api('/api/manual/delete', { json: { id: x.id } });
          else await api('/api/manual', { json: { id: x.id, label, symbol, kind, liability: type.value === 'debt',
            qty: symbol ? amount.value : null, value: symbol ? null : amount.value, cost: cost.value || null, note: x.note || '' } });
          if (button.isConnected) closeSheet();
          await refresh();
        } catch (err) { msg.textContent = err.message; button.disabled = false; }
      };
      openSheet(h('h2', { text: x.id ? 'Edit asset or debt' : 'Add an asset or debt' }),
        h('div', { class: 'form' }, h('label', { class: 'f' }, 'Name', name), h('label', { class: 'f' }, 'Type', type),
          h('label', { class: 'f' }, 'Live symbol (optional)', sym), h('label', { class: 'f' }, unit, amount),
          h('p', { class: 'dim', text: 'Enter debts as positive amounts. They reduce your net worth.' }),
          h('label', { class: 'f' }, 'Total cost in dollars (optional)', cost),
          h('div', { class: 'line' }, h('button', { class: 'btn primary', text: 'Save', onclick: (e) => save(e, false) }),
            x.id ? h('button', { class: 'btn danger', text: 'Delete', onclick: (e) => save(e, true) }) : null), msg));
      name.focus();
    }

    // option rules
    const r = sd.option_rules;
    const tl = h('input', { type: 'number', step: '0.1', value: r.target_low, style: 'width:80px' }), th = h('input', { type: 'number', step: '0.1', value: r.target_high, style: 'width:80px' });
    const watch = h('input', { type: 'text', value: (r.watch || []).join(', '), style: 'min-width:260px;flex:1' });
    const macro = h('input', { type: 'text', value: (r.macro_dates || []).join(', '), placeholder: '2026-12-09, 2026-12-10', style: 'min-width:260px;flex:1' });
    const symRules = h('textarea', { rows: 8, style: 'width:100%;font-family:var(--mono);font-size:12.5px' }); if (!CENSOR) symRules.value = JSON.stringify(r.symbols, null, 1);
    const rmsg = h('div', { class: 'msg' });
    const rules = card('Options menu rules', CENSOR ? h('p', { class: 'dim', text: 'Show amounts to edit option rules.' }) : h('div', { class: 'form' },
      h('div', { class: 'line' }, h('label', { class: 'f' }, 'Weekly target low %', tl), h('label', { class: 'f' }, 'high %', th)),
      h('label', { class: 'f' }, 'Put watch list', watch),
      h('label', { class: 'f' }, 'News days to wait on (FOMC, CPI, jobs)', macro),
      h('label', { class: 'f' }, 'Per-stock rules (no_puts, calls_above_basis, keep_uncovered, max_contracts, long_dated, note)', symRules),
      h('div', {}, h('button', { class: 'btn primary', text: 'Save rules', onclick: async () => {
        try {
          await api('/api/option-rules', { json: { target_low: tl.value, target_high: th.value, watch: watch.value.split(/[\s,]+/), macro_dates: macro.value.split(/[\s,]+/).filter(Boolean), symbols: JSON.parse(symRules.value) } });
          dropPortfolio(); rmsg.textContent = 'Saved. The menu rebuilds on its next visit.';
        } catch (e) { rmsg.textContent = e.message; }
      } })), rmsg));

    // maintenance overrides
    const marginAccts = sd.accounts.filter((a) => a.margin);
    const rateAccount = pickAccount(marginAccts);
    const currentRates = () => sd.maintenance_by_account?.[rateAccount.value] || {};
    const ovIn = h('input', { type: 'text', placeholder: 'MSTR=100, SMCI=50', style: 'flex:1;min-width:180px' });
    const pasteIn = h('textarea', { rows: 5, placeholder: CENSOR ? 'Show amounts to paste a broker table.' : 'Paste the positions table from your broker’s margin screen (on Robinhood: Account, Margin, Positions). Basis reads each symbol and its maintenance ratio.', style: 'width:100%;font-family:var(--mono);font-size:12.5px' });
    const pasteMsg = h('div', { class: 'msg' });
    const showRates = () => {
      ovIn.disabled = !rateAccount.value;
      pasteIn.disabled = CENSOR || !rateAccount.value;
      pasteIn.value = '';
      ovIn.value = rateAccount.value ? Object.entries(currentRates()).map(([k, v]) => `${k}=${v}`).join(', ') : '';
      pasteMsg.textContent = '';
    };
    rateAccount.addEventListener('change', showRates);
    showRates();
    const saveRates = async (rates, requirement) => {
      if (!rateAccount.value) { rateAccount.focus(); throw new Error('Choose a margin account first.'); }
      const body = { account_id: +rateAccount.value, rates };
      if (Object.values(rates).some((v) => v !== '' && (!isNum(v) || v < 0 || v > 100))) {
        throw new Error('Enter maintenance rates from 0 to 100 percent.');
      }
      if (requirement != null) body.requirement = requirement;
      await api('/api/maintenance', { json: body });
      await refresh();
    };
    const maint = card('Margin rates per stock', h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Your broker sets a maintenance rate for each stock (25% for most, more for volatile ones, 100% for some it will not lend on). Paste its margin table below, or enter rates as SYMBOL=percent. Holdings without one use 25%, scaled so the total matches what your broker shows if you have entered that.' }),
      h('div', { class: 'form' }, h('label', { class: 'f' }, 'Account for both editors', rateAccount),
        !marginAccts.length ? h('p', { class: 'dim', text: 'Choose a margin account in Features first.' }) : null, pasteIn,
        h('div', { style: 'display:flex;gap:12px;align-items:center;flex-wrap:wrap' }, h('button', { class: 'btn primary', text: 'Read the table', disabled: CENSOR, onclick: async () => {
          if (!rateAccount.value) { pasteMsg.textContent = 'Choose a margin account first.'; rateAccount.focus(); return; }
          const got = marginTable(pasteIn.value);
          const n = Object.keys(got.rates).length;
          if (!n) { pasteMsg.textContent = 'No rates found. Copy the whole table, symbols and the Maint ratio column included.'; return; }
          try {
            await saveRates(got.rates, got.total);
          } catch (e) { pasteMsg.textContent = e.message; }
        } }), pasteMsg)),
      h('div', { class: 'line', style: 'display:flex;gap:8px;flex-wrap:wrap;margin-top:14px' }, ovIn, h('button', { class: 'btn', text: 'Save', onclick: async () => {
        const rates = {};
        for (const part of ovIn.value.split(',')) {
          if (!part.trim()) continue;
          const [key, value, extra] = part.split('=').map((s) => s.trim());
          if (!key || extra != null || value == null) {
            pasteMsg.textContent = 'Use SYMBOL=percent, with a rate from 0 to 100.'; return;
          }
          rates[key.toUpperCase()] = value === '' ? '' : +value;
        }
        for (const k of Object.keys(currentRates())) if (!(k in rates)) rates[k] = '';
        try { await saveRates(rates); } catch (e) { pasteMsg.textContent = e.message; }
      } })));

    // which stocks count with Bitcoin or crypto in "By type" and the sector lists
    const tg = sd.type_groups || {}, tgList = (name) => Object.keys(tg).filter((k) => tg[k] === name).join(', ');
    const btcIn = h('input', { type: 'text', value: tgList('Bitcoin & Equivalents'), placeholder: 'none', style: 'width:100%' });
    const cryIn = h('input', { type: 'text', value: tgList('Crypto & Equivalents'), placeholder: 'none', style: 'width:100%' });
    const outIn = h('input', { type: 'text', value: tgList('none'), placeholder: 'none', style: 'width:100%' });
    const tgMsg = h('span', { class: 'faint', style: 'font-size:12.5px' });
    const auto = (ST.model || {}).type_auto || [], autoOf = (g) => auto.filter((x) => x.group === g && !(x.symbol in tg)).map((x) => x.symbol).join(', ') || 'none';
    const types = card('Bitcoin and crypto stocks', h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Coins, funds named for a coin, and companies that hold a coin as their treasury are grouped on their own under By type and in the sector lists. Add a symbol to a group, or keep one out, here. Separate symbols with commas.' }),
      h('div', { class: 'kv' }, h('span', { text: 'Found on their own, Bitcoin' }), h('span', { text: autoOf('Bitcoin & Equivalents') })),
      h('div', { class: 'kv', style: 'margin-bottom:10px' }, h('span', { text: 'Found on their own, crypto' }), h('span', { text: autoOf('Crypto & Equivalents') })),
      h('div', { class: 'form' }, h('label', { class: 'f' }, 'Also count as Bitcoin & Equivalents', btcIn), h('label', { class: 'f' }, 'Also count as Crypto & Equivalents', cryIn), h('label', { class: 'f' }, 'Keep out of both', outIn),
      h('div', { style: 'display:flex;gap:12px;align-items:center' }, h('button', { class: 'btn', text: 'Save', onclick: async () => {
        try { await api('/api/type-groups', { json: { bitcoin: btcIn.value, crypto: cryIn.value, none: outIn.value } }); tgMsg.textContent = 'Saved.'; await refresh(); } catch (e) { tgMsg.textContent = e.message; }
      } }), tgMsg)));

    const connect = card('Linked brokerages (SnapTrade)', h('div', { class: 'loading', text: 'Loading' }));
    const phone = !m.app || m.app.alerts;                    // a copy served over https from a home server
    const notif = card('Phone alerts', h('div', { class: 'loading', text: 'Loading' }));
    const onPhone = m.app ? h('div', { class: 'card' }, h('div', { class: 'loading', text: 'Loading' })) : null;
    const smBox = m.app && m.app.servermode ? h('div', { class: 'card' }, h('div', { class: 'loading', text: 'Loading' })) : null;
    const desk = canNotify() ? card('Notifications', h('div', { class: 'loading', text: 'Loading' })) : null;
    const about = h('div', { class: 'card about' }, h('div', { class: 'loading', text: 'Loading' })), upBox = h('div', { class: 'upgrade' });

    // settings first, then accounts, then the data behind them
    // Features: every switch; then Settings, with the selling rules while selling is on
    const featCards = [[sellCard(m), marginSwitchCard(m), estCard(m)],
      [bitcoinCard(m), nfaCard(m)]];
    const col = (...k) => h('div', { class: 'grid' }, ...k.filter(Boolean));
    const sect = (id, title, ...kids) => h('section', { class: 'setsec', id: 'set-' + id }, title ? h('h2', { class: 'section-title', text: title }) : null, ...kids);
    const categories = [['dashboard', 'Dashboard'], ['features', 'Features'], ['settings', 'Settings'], ['accounts', 'Accounts'], ['data', 'Your data'], ['upgrade', upgrade().title(APP())], ['about', 'About']];
    const query = new URLSearchParams(location.search).get('view');
    const selected = categories.some(([k]) => k === query) ? query : 'features';
    const jumps = h('nav', { class: 'subtabs setjump', 'aria-label': 'Settings sections' }, categories.map(([k, text]) =>
      h('a', { href: '/settings?view=' + k, class: k === selected ? 'on' : '', 'aria-current': k === selected ? 'page' : null, text })));
    fill(holder, jumps,
      sect('dashboard', '', h('div', { class: 'grid g2' }, dashboardSettings(m), pagesCard(m))),
      sect('features', 'Features', h('div', { class: 'grid g2' }, col(...featCards[0]), col(...featCards[1]))),
      sect('settings', 'Settings', h('div', { class: 'grid g2' }, col(m.sells_options && !CENSOR ? rules : null, countryCard(m), types), col(onPhone, smBox, desk, phone ? notif : null, m.margin_on ? maint : null))),
      sect('accounts', 'Accounts', h('div', { class: 'grid g2' }, accts, col(connect, man))),
      sect('data', 'Your data', h('div', { class: 'grid g2' }, up, checks)),
      sect('upgrade', '', upBox),
      sect('about', '', h('div', { class: 'block' }, about)));
    holder.querySelectorAll('.setsec').forEach((el) => { el.hidden = el.id !== 'set-' + selected; });
    if (selected === 'settings') {
      if (phone) notifCard(notif);
      if (desk) deskCard(desk);
      if (onPhone) phoneCard(onPhone);
      if (smBox) serverModeCard(smBox);
    }
    if (selected === 'accounts') snapCard(connect, sd);
    if (selected === 'about') aboutCard(about);
    if (selected === 'upgrade') upgrade().draw(upBox);
  }

  async function snapCard(box, sd) {
    const d = await api('/api/snaptrade').catch((e) => ({ error: e.message }));
    const title = h('h2', { text: 'Linked brokerages (SnapTrade)' });
    if (d.error) { fill(box, title, h('p', { class: 'down', text: d.error })); return; }
    const msg = h('div', { class: 'msg', text: ST.snapMsg || '' });
    ST.snapMsg = '';
    const again = () => snapCard(box, sd);
    const after = async () => { await load(true); render(); };
    if (!d.has_keys || box.dataset.editKeys) {
      const cid = h('input', { type: 'text', placeholder: 'Client ID', autocomplete: 'off', value: d.client_id || '' });
      const key = h('input', { type: 'password', placeholder: 'Consumer Key', autocomplete: 'off' });
      fill(box, title,
        h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Free for up to 20 connections, read-only. In the SnapTrade dashboard (dashboard.snaptrade.com) open Build, then API Keys, and copy the Client ID (it starts with PERS-) and the Consumer Key (hidden until you press the eye, or use its copy button). They stay on this computer and are never shown again.' }),
        h('div', { class: 'form' }, h('label', { class: 'f' }, 'Client ID', cid), h('label', { class: 'f' }, 'Consumer Key', key),
          h('div', {}, h('button', { class: 'btn primary', text: 'Save keys', onclick: async () => {
            try { await api('/api/snaptrade/keys', { json: { client_id: cid.value, consumer_key: key.value } }); delete box.dataset.editKeys; again(); }
            catch (e) { msg.textContent = e.message; }
          } }))), msg);
      return;
    }
    const linkSlot = h('div', { class: 'chips' });
    const connectBtn = (label, broker) => h('button', { class: 'btn', text: label, onclick: async (e) => {
      e.target.disabled = true; msg.textContent = 'Getting a sign-in link';
      try {
        const r = await api('/api/snaptrade/connect', { json: { broker } });
        msg.textContent = '';
        fill(linkSlot, clientBrowser() ? signInLink(r.url) : h('button', { class: 'btn primary', type: 'button', text: 'Open SnapTrade to sign in', onclick: () => openLink(r.url) }),
          h('span', { class: 'faint', style: 'font-size:12.5px;align-self:center', text: 'The link works for 5 minutes. Come back and tap Sync when done.' }));
      } catch (er) { msg.textContent = er.message; }
      e.target.disabled = false;
    } });
    const acctSel = (row) => h('select', { onchange: async (e) => {
      const select = e.currentTarget, account_id = +select.value;
      select.disabled = true;
      try {
        const result = await api('/api/snaptrade/map', { json: { snap_id: row.snap_id, account_id } });
        if (result.message) alert(result.message);
        await after();
      } catch (err) { select.value = String(row.account_id ?? ''); select.disabled = false; msg.textContent = err.message; }
    } }, row.account_id == null ? h('option', { value: '', text: 'Choose an account', disabled: true, selected: true }) : null,
      sd.accounts.map((a) => h('option', { value: a.id, text: accountLabel(sd.accounts, a) + (a.hidden ? ' (switched off)' : ''),
        disabled: a.id !== row.account_id && d.linked.some((x) => x.account_id === a.id), selected: a.id === row.account_id })));
    const match = async (button, row) => {
      button.disabled = true;
      try {
        const body = row ? { account_id: row.account_id, symbol: row.symbol } : {};
        await api('/api/snaptrade/match', { json: body });
        await after();
      } catch (err) { button.disabled = false; msg.textContent = err.message; }
    };
    const conns = [...new Set(d.linked.map((r) => r.authorization_id).filter(Boolean))];
    fill(box, title,
      h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: `Key ending ${d.key_tail} saved. ` + (d.last_sync ? `Last sync ${d.last_sync.replace('T', ' ')}. Syncs every hour in market hours, every 6 hours otherwise. Transactions arrive a day late (SnapTrade refreshes them daily); balances and positions are live.` : 'Not synced yet.') }),
      h('div', { class: 'chips' }, connectBtn('Link a brokerage', null),
        h('button', { class: 'btn', text: 'Sync now', onclick: async (e) => {
          e.target.disabled = true; msg.textContent = 'Syncing (can take a minute)';
          try {
            const r = await api('/api/snaptrade/sync', { json: {} });
            ST.snapMsg = (r.accounts ? `Read ${r.accounts} account(s) and ${r.new_rows} new transactions.` : 'No accounts were read. Try again.') +
              (r.errors.length ? ' ' + r.errors.join(' ') : '');
            await after();
          }
          catch (er) { msg.textContent = er.message; e.target.disabled = false; }
        } }),
        h('button', { class: 'linkish', text: 'Replace keys', onclick: () => { box.dataset.editKeys = '1'; again(); } })),
      linkSlot, msg, d.last_error ? h('p', { class: 'down', style: 'font-size:13px', text: d.last_error }) : null,
      d.linked.length ? h('div', { style: 'margin-top:12px' }, table([
        { label: 'Broker account', get: (r) => h('div', {}, h('div', { text: `${r.institution} ${r.name || ''}` }), h('div', { class: 'faint', style: 'font-size:12px', text: (CENSOR ? HID : r.number || '') + (r.last_error ? '  ' + r.last_error : '') })) },
        { label: 'Shows as', get: (r) => acctSel(r) },
        { label: 'Synced', r: true, m: true, get: (r) => (r.synced_at ? r.synced_at.slice(5, 16).replace('T', ' ') : '-') }], d.linked)) : null,
      d.diffs.length && d.suspicious ? h('p', { class: 'warn', style: 'font-size:13.5px;margin-top:14px', text: `The broker's list differs on ${d.diffs.length} holdings, which looks like an incomplete answer from SnapTrade rather than real differences. Matching is off until a sync looks normal.` }) : null,
      d.diffs.length && !d.suspicious ? h('div', { style: 'margin-top:14px' }, h('h3', { text: 'Share counts that differ from the broker' }),
        h('p', { class: 'faint', style: 'font-size:12.5px;margin:0 0 6px', text: 'A trade from today shows up here until SnapTrade sends its transaction tomorrow; match only differences that last.' }), table([
        { label: 'Account', get: (r) => accountText(r, r.account_id, sd.accounts) }, { label: 'Holding', get: (r) => h('span', { class: 'sym', text: r.symbol }) },
        { label: 'Console', r: true, get: (r) => qty(r.ours) }, { label: 'Broker', r: true, get: (r) => qty(r.theirs) },
        { label: '', r: true, get: (r) => h('button', { class: 'btn small', text: 'Match', disabled: r.account_id == null, onclick: (e) => match(e.currentTarget, r) }) }], d.diffs),
        h('div', { style: 'margin-top:8px' }, h('button', { class: 'btn small', text: 'Match all', onclick: (e) => match(e.currentTarget) }))) : null,
      conns.length ? h('div', { style: 'margin-top:12px' }, conns.map((c) => h('button', { class: 'btn small danger', text: 'Disconnect ' + (d.linked.find((r) => r.authorization_id === c) || {}).institution, onclick: async () => {
        if (!confirm('Remove this brokerage connection at SnapTrade? Its history stays here.')) return;
        try { await api('/api/snaptrade/disconnect', { json: { authorization_id: c } }); await after(); }
        catch (err) { msg.textContent = err.message; }
      } }))) : null);
  }

  // which alerts go out, shared by the phone and the desktop: one setting for both
  function alertKinds(a) {
    const chk = (k, text) => h('label', { style: 'display:flex;gap:8px;align-items:center;font-size:14px' },
      h('input', { type: 'checkbox', checked: !!a[k], onchange: (e) => api('/api/alerts', { json: { [k]: e.target.checked } }) }), text);
    const thr = CENSOR ? h('span', { text: HID }) : h('input', { type: 'number', value: a.margin_threshold, style: 'width:100px', onchange: async (e) => {
      try { await api('/api/alerts', { json: { margin_threshold: e.target.value } }); dropPortfolio(); }
      catch (err) { alert(err.message); }
    } });
    const mv = h('input', { type: 'number', step: '0.5', value: a.big_move_pct, style: 'width:80px', onchange: (e) => api('/api/alerts', { json: { big_move_pct: e.target.value } }) });
    return h('div', { class: 'form', style: 'margin-top:10px' },
      chk('weekly', 'The weekly review, Monday at 9:45 (Eastern)' + (ST.model && ST.model.sells_options ? ', with the options menu' : '')),
      chk('monday_menu', ST.model && ST.model.sells_options ? 'The options menu, Monday at 9:45 (Eastern), on its own when the weekly review is off' : 'The options menu, Monday at 9:45 (Eastern)'),
      chk('news', 'Big news on your 10 largest holdings (earnings, guidance, deals, lawsuits, rating changes, big moves)'),
      ST.model && ST.model.sells_options && ST.model.bitcoin_on ? chk('btc_calls', 'Covered calls on a bitcoin fund with calls every weekday (IBIT), each trading morning at 9:45 (Eastern)') : null,
      APP().servermode || APP().service ? chk('computer', APP().service ? 'This server shuts down or Basis stops, and when it’s back' : 'This computer shuts down, sleeps or gets unplugged, and when Basis is back (Server Mode)') : null,
      ST.model && !ST.model.margin_on ? null : h('div', { class: 'line' }, chk('margin', 'Margin cushion under'), thr),
      h('div', { class: 'line' }, h('span', { style: 'font-size:14px', text: 'A day up or down more than' }), mv, h('span', { style: 'font-size:14px', text: '%' })));
  }
  // desktop notifications: the switch (the same as the bell at the top), a test, and which alerts
  async function deskCard(box) {
    const d = await api('/api/notes').catch((e) => ({ error: e.message }));
    const title = h('h2', { text: 'Notifications' });
    if (d.error) { fill(box, title, h('p', { class: 'down', text: d.error })); return; }
    const on = notesOn(), msg = h('div', { class: 'msg' });
    const blocked = canNotify() && Notification.permission === 'denied';
    const sw = h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'Notifications on this computer',
      onclick: async (e) => { e.currentTarget.disabled = true; await setNotes(!on); deskCard(box); } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    fill(box, title,
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'Basis shows its alerts as notifications on this computer while it is open: the weekly review, big news on your largest holdings, a thin margin cushion, a big day up or down and the rest below. Turn them on and off here or with the bell at the top.' }), sw),
      blocked ? h('p', { class: 'down', style: 'font-size:13.5px', text: 'Notifications are blocked for Basis. Allow them in the browser\u2019s site settings for this address, then turn them on here.' }) : null,
      on ? h('div', { style: 'display:flex;gap:12px;align-items:center;margin-top:6px' }, h('button', { class: 'btn small', text: 'Send a test', onclick: async () => {
        await api('/api/desktop-alerts', { json: { on: true, test: true } }); await pollNotes(); msg.textContent = 'Sent. It shows in a moment.';
      } }), msg) : null,
      alertKinds(d.alerts));
  }
  async function notifCard(box) {
    const d = await api('/api/push').catch((e) => ({ error: e.message }));
    if (d.error) { fill(box, h('h2', { text: 'Phone alerts' }), h('p', { class: 'down', text: d.error })); return; }
    const a = d.alerts, msg = h('div', { class: 'msg' });
    const can = window.isSecureContext && 'serviceWorker' in navigator && 'PushManager' in window;
    const keyBytes = (b64) => { const p = (b64 + '='.repeat((4 - (b64.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/'); return Uint8Array.from(atob(p), (c) => c.charCodeAt(0)); };
    const turnOn = async () => {
      try {
        if ((await Notification.requestPermission()) !== 'granted') { msg.textContent = 'Notifications are blocked for this app in the phone\u2019s settings.'; return; }
        const reg = await navigator.serviceWorker.ready;
        const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(d.public_key) });
        const label = /iPhone/.test(navigator.userAgent) ? 'iPhone' : /iPad/.test(navigator.userAgent) ? 'iPad' : /Android/.test(navigator.userAgent) ? 'Android' : 'Computer';
        await api('/api/push/subscribe', { json: { subscription: sub.toJSON(), label } });
        notifCard(box);
      } catch (e) { msg.textContent = e.message; }
    };
    fill(box, h('h2', { text: 'Phone alerts' }),
      isLocalPage() && APP().mode === 'desktop' ? h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Turn them on from your phone: open Basis from its Home Screen icon, go to Data and Settings, and tap Turn on for this device here.' })
      : can ? h('button', { class: 'btn primary', text: 'Turn on for this device', onclick: turnOn })
        : h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Alerts need the https address. On the iPhone, open the app from the Home Screen icon, then turn them on here.' }),
      msg,
      d.devices.length ? h('div', { class: 'rows', style: 'margin:10px 0' }, d.devices.map((v) => h('div', { class: 'row' },
        h('div', { class: 'l' }, h('div', { text: v.label }), h('div', { class: 'faint', style: 'font-size:12px', text: v.last_error ? 'Last error: ' + v.last_error : v.last_ok ? 'Last alert ' + v.last_ok.replace('T', ' ') : 'No alerts yet' })),
        h('div', { class: 'chips' }, h('button', { class: 'btn small', text: 'Test', onclick: async () => { const r = await api('/api/push/test', { json: { id: v.id } }); msg.textContent = r.sent ? 'Sent.' : 'Not delivered; see the error above.'; notifCard(box); } }),
          h('button', { class: 'btn small danger', text: 'Remove', onclick: async () => { await api('/api/push/remove', { json: { id: v.id } }); notifCard(box); } }))))) : null,
      alertKinds(a),
      d.macro.length ? h('p', { class: 'note', text: 'Coming Fed meetings (the menu warns that week): ' + d.macro.filter((x) => x.label === 'FOMC decision').map((x) => shortDate(x.d)).join(', ') + '. CPI and jobs days go in the rules box.' }) : null);
  }

  // ---- Basis on a phone (fin/phone.py) and keeping this computer on for it (fin/servermode.py) ------------------------
  const HOME_SERVER = 'https://github.com/Connor-03/Basis#basis-for-home-servers';
  const qrImg = (text, size, label) => h('img', { class: 'qr', src: '/api/qr?d=' + encodeURIComponent(text), width: size, height: size, alt: `QR code: ${label}` });
  const okLine = (text) => h('div', { class: 'psok' }, ci(CI.check), h('span', { text }));
  const waitLine = (text) => h('div', { class: 'pswait' }, h('i', { class: 'psdot' }), h('span', { text }));
  const badLine = (text) => h('div', { class: 'psbad' }, h('span', { text }));
  const steps = (...items) => h('ol', { class: 'pssteps' }, items.filter(Boolean).map((t) => h('li', {}, ...(Array.isArray(t) ? t : [t]))));
  const isLocalPage = () => /^(127\.0\.0\.1|localhost)$/.test(location.hostname);
  const phoneOnline = (d) => ((d.tailscale && d.tailscale.phones) || []).find((p) => p.online);
  const phoneKind = (d) => ((phoneOnline(d) || (d.tailscale && d.tailscale.phones || [])[0] || {}).os) || (d.seen && d.seen.device) || 'iPhone';
  const signedIn = (d) => !!(d.tailscale && d.tailscale.running);
  const addressReady = (d) => !!d.address && (d.served || []).some((x) => x.host === d.host);

  // The walk-through, one thing at a time. Each step checks for itself (every 3 seconds) and Next lights up when it's done.
  async function phoneSetup(start) {
    let d = await api('/api/phone').catch((e) => ({ error: e.message }));
    if (d.error) { alert(d.error); return; }
    const win = d.platform === 'windows', sm = d.servermode && d.servermode.supported;
    const tsName = { windows: 'Windows', mac: 'Mac', linux: 'Linux' }[d.platform] || 'this computer';
    let served = null;                                     // the answer to "Make the address"
    const S = [
      { title: 'Basis on your phone', next: 'Start', make: () => [
        h('p', { class: 'pslead', text: 'Put Basis on your phone’s Home Screen, like an app. It shows everything Basis shows here, and it can send you alerts.' }),
        h('div', { class: 'psbox' }, h('h3', { text: 'How it works' }),
          h('p', { text: 'Your phone doesn’t run Basis. It opens the Basis on this computer, through Tailscale: a free app that connects your own phone and computer to each other privately. Anyone your Tailscale rules allow to reach this address can see your portfolio and edit your data. Limit access to devices you trust.' })),
        h('div', { class: 'psbox' }, h('h3', { text: 'What you need' }),
          h('ul', {}, h('li', { text: 'This computer, left on and plugged in. If it’s off or asleep, Basis on your phone can’t open.' }),
            h('li', { text: 'Your phone (an iPhone or an Android phone).' }), h('li', { text: 'About 10 minutes.' }))),
        h('p', { class: 'dim psnote' }, 'Have a computer that’s always on, like a home server or a Raspberry Pi? ',
          h('a', { href: HOME_SERVER, onclick: (e) => { e.preventDefault(); openLink(HOME_SERVER); }, text: 'Basis for home servers' }),
          ' runs there all day and night. It’s the best way to use Basis on your phone.')] },
      { title: 'Keep this computer on', make: () => [
        h('p', { class: 'pslead', text: 'Basis on your phone opens Basis on this computer. So this computer has to stay on, plugged in and awake, with Basis running.' }),
        sm ? h('div', { class: 'psbox' }, h('h3', { text: 'Basis Server Mode does that for you' }),
          h('ul', {}, h('li', { text: 'This computer never sleeps while it’s plugged in, even with the lid closed.' }),
            h('li', { text: 'Basis asks Windows Update to avoid automatic restarts while you’re signed in.' }),
            h('li', { text: 'Basis starts when you sign in to Windows, and keeps running after you close its window.' }),
            h('li', { text: 'Your phone gets an alert if this computer shuts down, goes to sleep or gets unplugged, and another when Basis is back.' })),
          h('p', { class: 'dim', text: 'When you click the button, Windows asks for permission. Click Yes.' }), smSwitch(d))
          : h('div', { class: 'psbox' }, steps('Open your computer’s power settings.', 'Set it to never sleep while it’s plugged in.', 'Leave Basis open.')),
        h('p', { class: 'dim psnote', text: 'You can skip this. Basis on your phone then only opens while this computer is awake and Basis is running.' })],
        live: (d) => (sm ? (d.servermode.on ? okLine('Server Mode is on.') : waitLine('Server Mode is off.')) : null), skip: (d) => !(sm && d.servermode.on) },
      { title: `Get Tailscale on this computer`, make: () => [
        h('p', { class: 'pslead', text: 'Tailscale is the free app that lets your phone reach this computer privately.' }),
        steps([`Click this button to download Tailscale for ${tsName}: `, h('button', { class: 'btn primary small', text: 'Download Tailscale', onclick: () => openLink(d.links[d.platform]) })],
          win ? 'Open the file you downloaded (it’s in your Downloads folder) and install it. Click Yes if Windows asks.' : 'Install it the way the download page says.',
          'Tailscale opens a sign-in page. Sign in with Google, Microsoft, Apple or GitHub, whichever you like.',
          'Remember which account you used. Your phone has to sign in with the same one.')],
        live: (d) => { const t = d.tailscale || {};
          if (!t.installed) return waitLine('Waiting for Tailscale on this computer. This updates by itself.');
          if (!t.running) return h('div', {}, waitLine('Tailscale is installed. Now sign in.'),
            t.login ? h('button', { class: 'btn small', text: 'Open the sign-in page', onclick: () => openLink(t.login) })
              : h('p', { class: 'dim', text: win ? 'Click the Tailscale icon by the clock (bottom right; it may be under the ^ arrow) and click Log in.' : 'Open Tailscale and click Log in.' }));
          return okLine(`Tailscale is on. This computer is “${t.computer}”${t.account ? `, signed in as ${t.account}` : ''}.`); },
        ok: signedIn },
      { title: 'Get Tailscale on your phone', make: (d) => [
        h('div', { class: 'psqrs' },
          h('figure', {}, qrImg(d.links.iphone, 150, 'Tailscale on the App Store'), h('figcaption', { text: 'iPhone' })),
          h('figure', {}, qrImg(d.links.android, 150, 'Tailscale on Google Play'), h('figcaption', { text: 'Android' }))),
        steps('Open your phone’s Camera app and point it at the code for your phone. Tap the link that pops up.',
          'Tap Get (iPhone) or Install (Android).',
          `Open Tailscale and sign in with the same account as this computer${d.tailscale && d.tailscale.account ? ` (${d.tailscale.account})` : ''}.`,
          'Your phone asks to add a VPN. Tap Allow: that’s how Tailscale connects privately. Then make sure the switch at the top of Tailscale is on.')],
        live: (d) => { const ph = (d.tailscale && d.tailscale.phones) || [], on = phoneOnline(d);
          if (on) return okLine(`Your ${on.os} “${on.name}” is connected.`);
          if (ph.length) return badLine(`Your ${ph[0].os} “${ph[0].name}” joined, but Tailscale is off on it. Open Tailscale on your phone and turn it on.`);
          return waitLine('Waiting for your phone to show up. This updates by itself.'); },
        ok: (d) => !!phoneOnline(d) },
      { title: 'Give Basis a private address', make: () => {
        const out = h('div', { class: 'pslive2' });
        const go = async (btn) => {
          btn.disabled = true; btn.textContent = 'Working on it';
          try { served = await api('/api/phone', { json: { action: 'serve' } }); } catch (e) { served = { error: e.message }; }
          btn.disabled = false; btn.textContent = served && served.host ? 'Make it again' : 'Try again';
          d = await api('/api/phone').catch(() => d); showServed(); update();
        };
        const btn = h('button', { class: 'btn primary', text: 'Make the address', onclick: (e) => go(e.currentTarget) });
        const showServed = () => fill(out, !served ? null : served.host ? null
          : served.enable ? h('div', { class: 'psbox' }, h('h3', { text: 'Tailscale needs you to switch this on, once' }),
            steps(['Click this button: ', h('button', { class: 'btn small primary', text: 'Open Tailscale’s page', onclick: () => openLink(served.enable) })],
              'On the page that opens, click Enable. Sign in if it asks.', 'Come back here and click Try again.'))
            : badLine(served.error || 'That didn’t work.'));
        return [h('p', { class: 'pslead', text: 'Tailscale can give Basis a private address. Check who has access in Tailscale before you make it.' }), h('div', { class: 'acts' }, btn), out];
      }, live: (d) => (addressReady(d) ? okLine(`Done. Basis’s address is ${d.address}`) : null), ok: addressReady },
      { title: 'Open Basis on your phone', make: (d) => {
        if (!d.address) return [badLine('Basis doesn’t have its address yet. Go back a step and click Make the address.')];
        const tabs = h('div', { class: 'chips' }), how = h('div', {});
        const show = (k) => {
          [...tabs.children].forEach((b) => { b.classList.toggle('on', b.dataset.k === k); b.setAttribute('aria-pressed', String(b.dataset.k === k)); });
          fill(how, k === 'iPhone' ? steps('Point your iPhone’s camera at the code and tap the link. Basis opens in Safari.',
            'Tap the Share button: the square with an arrow pointing up, at the bottom of Safari.',
            'Scroll down and tap Add to Home Screen. Then tap Add.',
            'Close Safari, and open Basis from its new icon on your Home Screen.')
            : steps('Point your phone’s camera at the code and tap the link. Basis opens in Chrome.',
              'Tap ⋮ (the three dots at the top right of Chrome).', 'Tap Add to Home screen (or Install app), then Install.',
              'Open Basis from its new icon on your Home Screen.'));
        };
        for (const k of ['iPhone', 'Android']) tabs.append(h('button', { type: 'button', class: 'chip', 'data-k': k, text: k, onclick: () => show(k) }));
        show(phoneKind(d));
        return [h('div', { class: 'psqrs one' }, h('figure', {}, qrImg(d.address, 200, 'Basis on your phone'), h('figcaption', { text: d.address }))), tabs, how,
          h('p', { class: 'dim psnote', text: 'If it says it can’t open the page, check that Tailscale is on on your phone.' })];
      }, live: (d) => { const s = d.seen || {};
        if (s.home) return okLine(`Basis is on your ${s.device || 'phone'}’s Home Screen.`);
        if (s.browser) return h('div', {}, okLine(`Your ${s.device || 'phone'} opened Basis.`), waitLine('Now add it to your Home Screen and open it from there.'));
        return waitLine('Waiting for your phone to open Basis. This updates by itself.'); },
      ok: (d) => !!(d.seen && d.seen.browser) },
      { title: 'Turn on alerts', make: () => [
        h('p', { class: 'pslead', text: 'Basis can send alerts to your phone: the weekly review, big news on what you own, and this computer shutting down.' }),
        steps('On your phone, open Basis from its Home Screen icon.', 'Tap More at the bottom, then Data and Settings.',
          'Under Phone alerts, tap Turn on for this device.', 'Tap Allow when your phone asks.'),
        h('p', { class: 'dim psnote', text: 'On an iPhone, alerts only work in Basis opened from the Home Screen icon, not in Safari.' })],
        live: (d) => (d.alerts && d.alerts.length ? h('div', {}, okLine(`Alerts are on for your ${d.alerts[0].label}.`),
          h('button', { class: 'btn small', text: 'Send a test alert', onclick: async (e) => { e.target.disabled = true; await api('/api/push/test', { json: { id: d.alerts[0].id } }).catch(() => null); e.target.textContent = 'Sent. Check your phone.'; } }))
          : waitLine('Waiting for alerts to be turned on. This updates by itself.')),
        skip: (d) => !(d.alerts && d.alerts.length) },
      { title: 'All set', next: 'Done', make: () => [
        h('p', { class: 'pslead', text: 'Basis is on your phone.' }),
        h('div', { class: 'psbox' }, h('ul', {},
          h('li', { text: 'Open it from the icon on your Home Screen.' }),
          h('li', { text: 'Keep Tailscale turned on on your phone. If Basis ever won’t open there, check that first.' }),
          h('li', { text: sm ? 'Keep this computer plugged in. With Server Mode on, your phone hears if it shuts down or sleeps, and again when Basis is back.' : 'Keep this computer on and awake, with Basis running.' }),
          h('li', { text: 'This setup lives in Data and Settings, under Basis on your phone.' })))] },
    ];
    let i = Math.max(0, Math.min(start || 0, S.length - 1)), timer = null, alive = true, live = null, nextBtn = null;
    const back = h('div', { class: 'bb-back' });
    const box = h('div', { class: 'bb-modal ps-modal', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'psTitle' });
    const esc = (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
    const close = () => { alive = false; clearTimeout(timer); back.remove(); box.remove(); document.removeEventListener('keydown', esc, true); if (ST.page === 'settings') render(); };
    function update() {
      const st = S[i];
      if (live) fill(live, st.live ? st.live(d) : null);
      if (nextBtn) {
        const ok = !st.ok || st.ok(d);
        nextBtn.disabled = !ok;
        nextBtn.textContent = st.next || (st.skip && st.skip(d) ? 'Skip for now' : 'Next');
      }
    }
    function draw() {
      const st = S[i];
      live = h('div', { class: 'pslive', 'aria-live': 'polite' });
      nextBtn = h('button', { class: 'btn primary', onclick: () => { if (i === S.length - 1) close(); else { i++; draw(); } } });
      const prev = i ? h('button', { class: 'btn', text: 'Back', onclick: () => { i--; draw(); } }) : h('button', { class: 'btn', text: 'Not now', onclick: close });
      const anyway = st.ok ? h('button', { class: 'linkish', text: 'I did it, keep going', onclick: () => { i++; draw(); } }) : null;
      fill(box, h('div', { class: 'psprog' }, h('span', { text: `Step ${i + 1} of ${S.length}` }), h('div', { class: 'psbar' }, h('i', { style: `width:${((i + 1) / S.length) * 100}%` }))),
        h('h2', { id: 'psTitle', text: st.title }), ...[].concat(st.make(d)), live,
        h('div', { class: 'psfoot' }, prev, h('div', { class: 'psright' }, anyway, nextBtn)));
      update();
      box.scrollTop = 0;
      nextBtn.focus({ preventScroll: true });
    }
    async function poll() {
      if (!alive) return;
      const nd = await api('/api/phone').catch(() => null);
      if (!alive) return;
      if (nd && !nd.error) { d = nd; update(); }
      timer = setTimeout(poll, 3000);
    }
    document.body.append(back, box);
    back.addEventListener('click', close);
    document.addEventListener('keydown', esc, true);
    draw();
    timer = setTimeout(poll, 3000);
  }

  // The Server Mode switch: Windows asks for permission while it waits.
  function smSwitch(d, after) {
    const msg = h('span', { class: 'faint', style: 'font-size:12.5px' });
    const label = h('span');
    const update = () => {
      const state = d.servermode || {};
      sw.setAttribute('aria-checked', String(!!state.on));
      sw.setAttribute('aria-label', state.pending ? 'Restore settings' : 'Basis Server Mode');
      label.textContent = state.pending ? 'Restore settings' : state.on ? 'On' : 'Off';
    };
    const sw = h('button', { type: 'button', class: 'acsw', role: 'switch',
      onclick: async () => {
        sw.disabled = true;
        msg.textContent = 'Waiting for permission from Windows.';
        try {
          const r = await api('/api/servermode', { json: { on: !d.servermode.pending && !d.servermode.on } });
          msg.textContent = r.declined ? 'Windows did not receive permission. No settings changed.' : '';
          if (!r.declined) { d.servermode = r; if (after) after(r); }
        } catch (e) {
          msg.textContent = e.message;
          d.servermode = await api('/api/servermode').catch(() => d.servermode);
        } finally {
          update(); sw.disabled = false;
        }
      } }, h('i'), label);
    update();
    return h('div', { class: 'pssw' }, sw, msg);
  }

  // Data and Settings: Basis on your phone. Set up: its address with a code to scan, and each part's state.
  async function phoneCard(box) {
    const title = ht('Basis on your phone');
    const d = await api('/api/phone').catch((e) => ({ error: e.message }));
    if (!box.isConnected) return;
    if (d.error) { fill(box, title, h('p', { class: 'down', text: d.error })); return; }
    if (!d.local) {                          // opened through Tailscale: on the phone itself, or another device
      fill(box, title, h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'You’re using Basis through its private Tailscale address.' }),
        steps('iPhone: in Safari, tap Share, then Add to Home Screen.', 'Android: in Chrome, tap ⋮, then Add to Home screen.', 'Then open Basis from its Home Screen icon and turn on Phone alerts below.'));
      return;
    }
    const t = d.tailscale || {}, s = d.seen || {}, on = phoneOnline(d);
    if (!d.address) {
      fill(box, title,
        d.cleanup ? h('button', { class: 'btn small', text: 'Retry removing the old address', onclick: async () => {
          try { await api('/api/phone', { json: { action: 'forget' } }); } catch (e) { alert(e.message); }
          phoneCard(box);
        } }) : null,
        h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Use Basis on your phone like an app, with alerts. Your phone opens Basis on this computer through Tailscale, a free app that links your own devices privately. This computer does the work, so it stays on. It takes about 10 minutes, and Basis walks you through each step.' }),
        h('div', { class: 'acts' }, h('button', { class: 'btn primary', text: 'Set it up', onclick: () => phoneSetup(0) })),
        d.service ? null : h('p', { class: 'note' }, 'Have a computer that’s always on, like a home server? ', h('a', { href: HOME_SERVER, onclick: (e) => { e.preventDefault(); openLink(HOME_SERVER); }, text: 'Basis for home servers' }), ' is the best way to use Basis on your phone.'));
      return;
    }
    const row = (good, text) => h('div', { class: good ? 'psok' : 'pswait' }, good ? ci(CI.check) : h('i', { class: 'psdot' }), h('span', { text }));
    fill(box, title,
      h('div', { class: 'psaddr' }, qrImg(d.address, 120, 'Basis on your phone'),
        h('div', {}, h('p', { class: 'dim', style: 'margin:0 0 6px;font-size:13.5px', text: 'Your phone opens Basis at:' }), h('b', { class: 'mono', text: d.address }),
          h('p', { class: 'faint', style: 'margin:6px 0 0;font-size:12.5px', text: 'Scan the code with your phone’s camera. Check your Tailscale rules. Everyone with access can see and edit portfolio data.' }))),
      h('div', { class: 'pslist' },
        row(signedIn(d), signedIn(d) ? `Tailscale is on here${t.account ? `, signed in as ${t.account}` : ''}` : 'Tailscale is off or signed out on this computer'),
        row(!!on, on ? `Your ${on.os} “${on.name}” is connected` : 'No phone connected to Tailscale right now'),
        row(addressReady(d), addressReady(d) ? 'The address points at Basis' : 'The address isn’t pointing at Basis: run the setup again'),
        row(!!s.home, s.home ? `On your ${s.device || 'phone'}’s Home Screen` : s.browser ? 'Opened on your phone, not yet on its Home Screen' : 'Not opened on a phone yet'),
        row(!!(d.alerts && d.alerts.length), d.alerts && d.alerts.length ? `Alerts on for your ${d.alerts.map((a) => a.label).join(' and ')}` : 'Alerts are off on your phone')),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: d.allow_changes, onchange: async (e) => {
        const control = e.currentTarget, on = control.checked;
        if (on && !confirm('Allow all devices that can reach Basis to use Customize, run commands, change the program, install updates and restore files? Commands can reach your personal files.')) {
          control.checked = false; return;
        }
        control.disabled = true;
        try { await api('/api/phone', { json: { action: 'allow_changes', on } }); }
        catch (err) { alert(err.message); }
        phoneCard(box);
      } }), ' Allow program changes from other devices'),
      h('p', { class: 'note', text: 'Includes Customize, commands, updates and restore. Only this computer can change this permission.' }),
      h('div', { class: 'acts' }, h('button', { class: 'btn small', text: 'Walk me through it again', onclick: () => phoneSetup(1) }),
        h('button', { class: 'btn danger small', text: 'Stop using a phone', onclick: async () => {
          if (!window.confirm('Turn off phone access to Basis and remove alerts from every connected phone?')) return;
          try {
            const result = await api('/api/phone', { json: { action: 'forget' } });
            alert(result.message || 'Phone access is off. Alerts have been removed from all connected phones.');
          } catch (e) { alert(e.message); }
          phoneCard(box);
        } })));
  }

  // Data and Settings: Basis Server Mode (Windows), with each part as it is now.
  async function serverModeCard(box) {
    const d = await api('/api/servermode').catch((e) => ({ error: e.message }));
    if (!box.isConnected) return;
    const title = ht('Basis Server Mode');
    if (d.error) { fill(box, title, h('p', { class: 'down', text: d.error })); return; }
    const mins = (v) => (v == null ? null : v === 0 ? 'never' : v % 3600 === 0 ? `after ${v / 3600} hour${v === 3600 ? '' : 's'}` : `after ${Math.round(v / 60)} minutes`);
    const row = (good, text) => h('div', { class: good ? 'psok' : 'pswait' }, good ? ci(CI.check) : h('i', { class: 'psdot' }), h('span', { text }));
    const parts = [
      row(d.sleep === 0, d.sleep === 0 ? 'Never sleeps while plugged in' : `Sleeps ${mins(d.sleep) || 'on its own'} while plugged in`),
      row(d.hibernate === 0, d.hibernate === 0 ? 'Never hibernates while plugged in' : `Hibernates ${mins(d.hibernate) || 'on its own'} while plugged in`),
      d.lid == null ? null : row(d.lid === 0, d.lid === 0 ? 'Closing the lid does nothing while plugged in' : 'Closing the lid puts it to sleep'),
      row(d.update_policy === 1, d.update_policy === 1 ? 'Basis has asked Windows Update to avoid automatic restarts while you’re signed in.' : 'Windows Update can restart it on its own'),
      row(d.signin, d.signin ? 'Basis starts when you sign in to Windows' : 'Basis starts only when you open it'),
      row(d.on, d.on ? 'Closing Basis’s window leaves it running' : 'Closing Basis’s window stops it')];
    fill(box, title,
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'Keeps this computer awake while plugged in. Windows asks for permission to change or restore settings.' }), smSwitch({ servermode: d }, () => serverModeCard(box))),
      d.warning ? h('div', { class: 'alert', text: d.warning }) : null,
      d.pending ? h('div', { class: 'alert', text: 'Windows settings may have changed. Choose Restore settings to put the saved values back.' }) : null,
      d.power === 'battery' ? h('div', { class: 'alert', style: 'margin-top:10px', text: 'This computer is running on battery. Server Mode only keeps it awake while it’s plugged in.' }) : null,
      h('div', { class: 'pslist' }, ...parts.filter(Boolean)),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:10px 0 0', text: 'After a restart, Basis starts once you sign in to Windows. With alerts on, your phone hears when this computer shuts down, sleeps or gets unplugged, and again when Basis is back.' }),
      d.on ? h('div', { class: 'acts' }, h('button', { class: 'btn small', text: 'Quit Basis', onclick: async () => {
        if (!window.confirm('Quit Basis? It stops running until you open it again, and Basis on your phone won’t open meanwhile.')) return;
        await api('/api/quit', { json: {} }).catch(() => null); document.body.textContent = 'Basis has quit. Open it again from the Start menu.';
      } })) : null);
  }

  // ---- stock analysis (fin/stock.py): any symbol from Yahoo, graded against VOO, M2 and the Doom and Euphoria eras --
  // company figures are public, so they stay visible with the amounts hidden (the word joiner keeps scrubText off them)
  const big$ = (v) => {
    if (!isNum(v)) return '-';
    const a = Math.abs(v), sign = v < 0 ? '-' : '';
    const [d, u] = a >= 1e12 ? [1e12, 'T'] : a >= 1e9 ? [1e9, 'B'] : a >= 1e6 ? [1e6, 'M'] : a >= 1e3 ? [1e3, 'K'] : [1, ''];
    return `${sign}$⁠${(a / d).toFixed(a / d >= 100 ? 0 : a / d >= 10 ? 1 : 2)}${u}`;
  };
  const mult = (v, dp = 1) => (isNum(v) ? v.toFixed(Math.abs(v) >= 100 ? 0 : dp) : '-');
  const cycName = (c) => (c.open ? 'This cycle' : c.name && c.name !== 'Unnamed' ? c.name : monthYear(c.peak_date.slice(0, 7)));
  const stockSym = () => (new URLSearchParams(location.search).get('s') || '').toUpperCase();
  const SRC = { held: 'Held', watch: 'Watch list', recent: 'Looked up' };

  async function stockPage(page) {
    page.classList.add('wide');
    const sym = stockSym();
    const box = h('input', { type: 'text', placeholder: 'Any ticker: AAPL, VOO, BTC-USD', 'aria-label': 'Ticker to analyze', autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false', value: sym });
    const form = h('form', { class: 'sform', onsubmit: (e) => { e.preventDefault(); const q = box.value.trim().toUpperCase(); if (/^[A-Z0-9.^=-]{1,12}$/.test(q)) go('/stock?s=' + encodeURIComponent(q)); } },
      box, h('button', { class: 'btn primary', type: 'submit', text: 'Analyze' }));
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Stock Analysis', helpIcon('Stock Analysis')),
      h('p', { class: 'sub', text: 'Any stock, fund or coin graded against VOO, the M2 money supply, its own past, and every era of doom and euphoria since 2010.' })),
      sym ? h('a', { class: 'more', href: '/stock', text: 'All graded stocks' }) : null), form);
    const body = h('div', {}, loadingView(sym ? `Pulling ${sym} from Yahoo` : 'Grading your stocks', sym ? 'The first look at a ticker fetches its whole history since 2009. After that it opens at once.' : null));
    page.append(body);
    if (!sym) return stockList(body);
    await stockLoad(body, sym);
  }

  async function stockLoad(body, sym, tries) {
    const d = await api('/api/stock?s=' + encodeURIComponent(sym)).catch((e) => ({ error: e.message }));
    if (ST.page !== 'stock' || !body.isConnected || stockSym() !== sym) return;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    if (d.symbol !== sym) history.replaceState(history.state, '', '/stock?s=' + encodeURIComponent(d.symbol));
    stockDetail(body, d);
    // a first read of its filings can take longer than the page waits: ask again, a few times
    if (d.filings_wait && !(tries >= 4)) setTimeout(() => { if (ST.page === 'stock' && body.isConnected && stockSym() === d.symbol) stockLoad(body, d.symbol, (tries || 0) + 1); }, 7000);
  }

  // A broker's margin positions table, pasted as text: each symbol, then its share count, then its maintenance ratio
  // ("25%"). A row of several positions (shares with a covered call) shows "-": its rate is its requirement over its
  // value. Robinhood's copy wraps each cell in a link; the link is dropped. "Total maint requirement" is kept to
  // calibrate holdings the table leaves out.
  function marginTable(text) {
    const cash = (t) => { const v = parseFloat(String(t).replace(/[$,\s]/g, '')); return Number.isFinite(v) ? v : null; };
    const lines = String(text || '').replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !/^(buy|sell)$/i.test(l));
    const rates = {}; let total = null;
    for (let i = 0; i < lines.length; i++) {
      if (/^total maint(enance)? requirement/i.test(lines[i])) { const v = cash((lines[i].match(/\$[\d,.]+/) || [lines[i + 1]])[0]); if (v) total = v; continue; }
      if (!/^[A-Z][A-Z0-9.\-]{0,9}$/.test(lines[i]) || !/^[\d,.]+\s+(shares?|positions?)$/i.test(lines[i + 1] || '')) continue;
      const sym = lines[i], cell = lines[i + 2] || '';
      const pct = cell.match(/^(\d+(\.\d+)?)%$/);
      if (pct) rates[sym] = +pct[1];
      else if (/^[-\u2013]$/.test(cell)) {
        const req = cash(lines[i + 3]), val = cash(lines[i + 5]);
        if (req && val > 0) rates[sym] = Math.round((req / val) * 1000) / 10;
      }
      i += 2;
    }
    return { rates, total };
  }

  const mdy = (iso) => (iso ? new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }) : '-');

  // ---- Stock Finder (fin/finder.py): every company on a US exchange worth $100 million or more, narrowed to the kinds
  // you know and sorted by a lens. Company figures are public, so they stay visible with the amounts hidden.
  const FINDER_SECTORS = ['Technology', 'Communication Services', 'Consumer Cyclical', 'Consumer Defensive', 'Healthcare', 'Financial Services', 'Industrials', 'Energy', 'Utilities', 'Real Estate', 'Basic Materials'];
  const FINDER_GROUPS = (d) => [
    ['Yours', [['owned', 'What you own']]],
    ['Themes', Object.entries(d.themes || {}).map(([k, t]) => [k, t.label || t])],
    ['Who’s buying', [['insiders', 'Insiders bought']]],
    ['Indexes', [['sp500', 'S&P 500'], ['ndx', 'Nasdaq-100'], ['sp400', 'S&P MidCap 400'], ['sp600', 'S&P SmallCap 600']]],
    ['Dividends', [['aristocrats', 'Dividend Aristocrats'], ['div25', 'Raised 25+ years'], ['growers', 'Raised 10+ years'], ['yield', 'Steady high yield'], ['dividend', 'Pays a dividend']]],
    ['Kind of company', [['growth', 'Growth'], ['value', 'Value'], ['cheapind', 'Cheap for its industry'], ['netcash', 'More cash than debt']]],
    ['Size', [['mega', 'Mega, $200B+'], ['large', 'Large, $10B to $200B'], ['mid', 'Mid, $2B to $10B'], ['small', 'Small, $300M to $2B'], ['micro', 'Micro, under $300M']]],
    ['Sectors', FINDER_SECTORS.map((s) => ['sector:' + s, s])],
  ];
  // what each choice means, shown on hover before it is clicked
  const FINDER_HINTS = {
    owned: 'Stocks you hold in any account.',
    sp500: 'The 500 large US companies in the S&P 500 index.',
    ndx: 'The 100 largest companies on the Nasdaq outside of finance: the Nasdaq-100, what QQQ holds.',
    sp400: 'The S&P MidCap 400: midsize US companies.',
    sp600: 'The S&P SmallCap 600: small US companies with a record of profits.',
    aristocrats: 'The S&P 500 Dividend Aristocrats: S&P 500 companies that have raised their dividend every year for 25 years or more.',
    div25: 'Any company here that has raised its dividend every year for 25 years or more, in the S&P 500 or not.',
    growers: 'Raised its dividend every year for 10 years or more.',
    yield: 'A dividend of 3.5% or more from a company that has raised it 5 years running, pays out under 90% of its earnings and is not in financial distress.',
    dividend: 'Pays any dividend at all.',
    growth: 'Sales up 20% or more on the same quarter a year before.',
    value: 'Profitable, priced under 2 times sales and under 15 times earnings.',
    netcash: 'More cash than debt. Banks and lenders are left out, since debt is their business.',
    insiders: 'The company’s own officers and directors bought shares on the open market in the last 6 months (grants, option exercises and sales left out). Fills in as company figures are read again.',
    mega: 'Worth $200 billion or more.', large: 'Worth $10 billion to $200 billion.', mid: 'Worth $2 billion to $10 billion.',
    small: 'Worth $300 million to $2 billion.', micro: 'Worth $100 million to $300 million.',
    only: 'Stocks in at least one of the categories you picked.',
    all: 'Only stocks in every category you picked, like AI and S&P 500 together.',
    favor: 'Stocks in your categories first, then every other stock below them.',
  };
  const FINDER_LENSES = [
    ['dip', 'Buy the dip', 'Companies that make money, and are expected to next year, 20% or more under their 52-week high. The deepest drop comes first.'],
    ['growth', 'Growth', 'The fastest sales growth first.'],
    ['dividends', 'Dividends', 'The most years of dividend raises first, then the highest yield.'],
    ['value', 'Cheapest', 'The lowest price to sales among companies that make money and are expected to next year.'],
    ['momentum', 'Momentum', 'The best return over the last year first.'],
    ['big', 'Biggest', 'The largest market value first.'],
    ['mine', 'Your own', 'Your own limits and sort, set below and saved: for example under 4 times sales and a dividend of at least 3%.'],
  ];
  Object.assign(HELP, {
    'Stock Finder': [
      'Every company listed on a US exchange (Nasdaq, NYSE, NYSE American, NYSE Arca and Cboe) worth $100 million or more: about 4,500 stocks you can buy. Pick the kinds of companies you know and like, then a way to sort them. Hover over any choice to see what it means. A stock in more than one of your picks shows every one of them.',
      'Any of these shows a stock in at least one pick; All of these, only stocks in every pick; Favor these puts your picks first and keeps the rest below. Click a stock for its full analysis and grades.',
      'Prices come from Yahoo every day. Company figures (sales, debt, growth, margins, analysts’ estimates) come in one stock a second, what you own and your picks first, and are kept 5 days, so the first full read takes about an hour and a half. A company that reports in another currency has its figures turned into dollars at the latest rate. Until a stock has them it shows only its price figures. Everything is free and read on this computer.'],
    'The market now': ['How the S&P 500, the Nasdaq-100 and the Shiller P/E compare with the last 20 years, from the Market page.',
      'Market to GDP adds up every US company here, each counted once (a company with two share classes or preferred shares counts at its largest market value), against a year of US GDP from the Bureau of Economic Analysis, read once a week. Warren Buffett called it probably the best single measure of where valuations stand (Fortune, 2001): near 200% is playing with fire, while 70% to 80% is when buying stocks is likely to work very well. Companies under $100 million and those listed only abroad are left out, so it runs a little under the whole market.'],
    'Your own lens': ['Your own way to narrow and sort: fill in only the limits you care about (like price to sales of 4 or less or a dividend of at least 3%), then pick a sort. A stock missing a number one of your limits needs is left out, since it can’t be checked. Saved on this computer, and it works with the categories above like any other lens.'],
    'Compare': ['Tick the box at the start of 2 to 4 rows, then Side by side: every number Basis has for each. Your picks stay ticked while you change categories or lenses, so you can compare stocks from different lists.'],
    'Sort by': [...FINDER_LENSES.map(([, t, about]) => `${t}: ${about}`),
      'When the Doom Dashboard reads Very fearful or worse (60 and up), Buy the dip moves to the front and the page says so: fear is when good companies go on sale. Buy the dip always shows each stock’s doom-era value from Stock Analysis, read for the first 25 stocks.',
      'Columns chooses what shows next to each stock, like the next earnings date, who’s buying, P/S against its industry and the doom-era value. Saved on this computer.'],
  });


  async function finderPage(page, m) {
    page.classList.add('wide');
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Stock Finder', helpIcon('Stock Finder')),
      h('p', { class: 'sub', text: 'Every US-listed company worth $100 million or more, narrowed to what you know and sorted your way.' }))));
    const body = h('div', { class: 'fstack' }, loadingView('Reading the market'));
    page.append(body);
    let d = null, q = '', budget = '', timer = null, seq = 0, more = false, colsOpen = false, cmpOpen = false, cmpData = null;
    try { more = localStorage.getItem('basis.finderMore') === '1'; } catch (e) { /* no storage */ }
    let cmp = [];                                         // up to 4 symbols picked to compare
    try { cmp = JSON.parse(sessionStorage.getItem('basis.finderCmp') || '[]').filter((s) => typeof s === 'string').slice(0, 4); } catch (e) { cmp = []; }
    const saveCmp = () => { try { sessionStorage.setItem('basis.finderCmp', JSON.stringify(cmp)); } catch (e) { /* no storage */ } };
    const xt = {};                                        // doom-era values read for this page
    const st = { cats: null, mode: null, lens: null, own: null, earn: null };
    const params = (limit) => {
      const p = new URLSearchParams();
      if (st.cats) p.set('cats', st.cats.join(','));
      for (const k of ['mode', 'lens', 'own']) if (st[k]) p.set(k, st[k]);
      if (st.earn != null) p.set('earn', String(st.earn));
      if (budget) p.set('budget', budget);
      if (q) p.set('q', q);
      p.set('limit', limit == null ? 150 : limit);
      return p.toString();
    };
    const save = () => api('/api/finder/prefs', { json: { cats: d.cats, mode: d.mode, lens: d.lens, own: d.own, earn: d.earn } }).catch(() => null);
    async function load(keep) {
      const my = ++seq;                                  // only the newest answer counts when picks change quickly
      const nd = await api('/api/finder?' + params()).catch((e) => ({ error: e.message }));
      if (my !== seq || ST.page !== 'finder' || !body.isConnected) return;
      if (nd.error) { fill(body, h('div', { class: 'alert bad', text: nd.error })); return; }
      if (keep) { for (const k of ['cats', 'mode', 'lens', 'own']) nd[k] = st[k]; nd.earn = st.earn; }
      d = nd;
      if (!keep) { st.cats = d.cats; st.mode = d.mode; st.lens = d.lens; st.own = d.own; st.earn = d.earn; draw(); } else { drawFear(); drawRows(); }
    }
    const set = (k, v) => { st[k] = v; d[k] = v; save(); load(true); };
    const toggle = (c) => { const s = new Set(st.cats || []); s.has(c) ? s.delete(c) : s.add(c); set('cats', [...s]); drawPicks(); };

    const hintOf = (k) => (k === 'cheapind' ? cheapHint() : FINDER_HINTS[k] || ((d.themes || {})[k] || {}).about || (k.startsWith('sector:') ? `Companies Yahoo files under ${k.slice(7)}.` : null));
    const cheapHint = () => `Price to sales under ${Math.round((d.peer_bar || 0.8) * 100)}% of its own industry’s median (its sector’s, when the industry has fewer than 8 stocks), so software isn’t held to a steel company’s bar.`;
    const picksEl = h('div'), lensEl = h('div'), mineEl = h('div'), rowsEl = h('div'), marketEl = h('div'), fearEl = h('div'), cmpEl = h('div'), statusEl = h('p', { class: 'note' });
    const quarter = (iso) => (iso ? `Q${Math.floor((+iso.slice(5, 7) - 1) / 3) + 1} ${iso.slice(0, 4)}` : '');
    function drawMarket() {
      const mv = d.market || [], g = d.gdp;
      if (!mv.length && !g) { fill(marketEl); return; }
      const hot = mv.filter((x) => /overvalued/i.test(x.verdict || '')).length, cheap = mv.filter((x) => /undervalued/i.test(x.verdict || '')).length;
      const hotNames = mv.filter((x) => /overvalued/i.test(x.verdict || '')).map((x) => x.name.replace(/ \(CAPE\)/, ''));
      const line = !mv.length ? null : hot === mv.length ? 'The index is expensive.'
        : hot ? `The index is expensive by the ${hotNames.join(' and the ')} and near its usual value by the rest.`
          : cheap ? 'The index is cheap.'
            : 'The index is near its usual value.';
      const gv = g ? (g.ratio >= 2 ? 'Overvalued' : g.ratio <= 0.8 ? 'Undervalued' : 'In between') : null;
      const tiles = mv.map((x) => h('div', {}, h('div', { class: 'label', text: x.name }),
        h('div', { class: 'n', text: isNum(x.current) ? x.current.toFixed(1) : '-' }),
        h('span', { class: 'tag ' + (/overvalued/i.test(x.verdict || '') ? 'bad' : /undervalued/i.test(x.verdict || '') ? 'good' : ''), text: x.verdict || '-' })));
      if (g) {
        tiles.push(h('div', { 'data-hint': 'Every US company here added up, each counted once, against a year of US GDP. Buffett in 2001: near 200% is playing with fire; 70% to 80% is when buying stocks is likely to work very well.' },
          h('div', { class: 'label', text: 'Market to GDP' }), h('div', { class: 'n', text: Math.round(g.ratio * 100) + '%' }),
          h('span', { class: 'tag ' + (gv === 'Overvalued' ? 'bad' : gv === 'Undervalued' ? 'good' : ''), text: gv })));
      }
      fill(marketEl, card('', ht('The market now'),
        h('div', { class: 'fmarket' + (tiles.length > 3 ? ' four' : '') }, tiles),
        line ? h('p', { class: 'dim', style: 'margin:10px 0 0', text: line }) : null,
        g ? h('p', { class: 'dim', style: 'margin:6px 0 0', text: `The ${g.companies.toLocaleString('en-US')} US companies here are worth ${big$(g.cap)} together, ${Math.round(g.ratio * 100)}% of a year of GDP (${big$(g.gdp)} a year in ${quarter(g.q)}, from the ${g.source === 'BEA' ? 'Bureau of Economic Analysis' : 'Bureau of Economic Analysis by way of FRED'}). Buffett called near 200% playing with fire.` }) : null));
    }
    function drawFear() {
      const f = d.fear;
      if (!f || !f.high) { fill(fearEl); return; }
      fill(fearEl, h('div', { class: 'alert ffear' },
        h('div', {}, h('b', { text: `The Doom Dashboard reads ${Math.round(f.score)}: ${f.label}.` }),
          ' When fear runs this high, Buy the dip comes first: profitable companies 20% or more under their high, each with its doom-era value from Stock Analysis.'),
        st.lens !== 'dip' ? h('button', { class: 'btn small', type: 'button', text: 'Show Buy the dip', onclick: () => { set('lens', 'dip'); drawLens(); drawMine(); drawFear(); } }) : null));
    }
    function drawPicks() {
      const sel = new Set(st.cats || []), f = d.facets || {};
      fill(picksEl, card('', h('div', { class: 'fhead' }, ht('Companies you know and like'),
        sel.size ? h('button', { class: 'btn small', type: 'button', text: 'Clear', onclick: () => { set('cats', []); drawPicks(); } }) : null),
      h('div', { class: 'fmode' }, h('span', { class: 'label', text: 'Show' }), h('div', { class: 'chips' }, [['only', 'Any of these'], ['all', 'All of these'], ['favor', 'Favor these']].map(([k, t]) =>
        h('button', { type: 'button', class: 'chip' + (st.mode === k ? ' on' : ''), text: t, 'data-hint': FINDER_HINTS[k], onclick: () => { set('mode', k); drawPicks(); } })))),
      FINDER_GROUPS(d).map(([g, items], i) => {
        const shown = items.filter(([k]) => f[k] || sel.has(k));
        if (!shown.length || (i > 2 && !more && !shown.some(([k]) => sel.has(k)))) return null;
        return h('div', { class: 'fgroup' }, h('div', { class: 'label', text: g }), h('div', { class: 'chips' }, shown.map(([k, t]) =>
          h('button', { type: 'button', class: 'chip' + (sel.has(k) ? ' on' : ''), 'data-hint': hintOf(k), onclick: () => toggle(k) }, t, h('span', { class: 'fcount', text: (f[k] || 0).toLocaleString('en-US') })))));
      }),
      h('button', { class: 'btn small fmore', type: 'button', text: more ? 'Fewer categories' : 'More: indexes, dividends, size, sectors', onclick: () => {
        more = !more; try { localStorage.setItem('basis.finderMore', more ? '1' : '0'); } catch (e) { /* no storage */ } drawPicks();
      } })));
    }
    function drawLens() {
      let lenses = FINDER_LENSES;
      if (d.fear && d.fear.high) lenses = [...lenses.filter(([k]) => k === 'dip'), ...lenses.filter(([k]) => k !== 'dip')];
      const bud = h('input', { type: 'number', min: '0', step: '100', placeholder: CENSOR ? HID : 'Any', disabled: CENSOR, value: CENSOR ? '' : budget, 'aria-label': 'Most for 100 shares',
        onchange: () => { budget = bud.value; load(true); } });
      const search = h('input', { type: 'text', inputmode: 'search', autocomplete: 'off', spellcheck: 'false', placeholder: 'Symbol or name', value: q, 'aria-label': 'Find a stock',
        oninput: () => { clearTimeout(timer); timer = setTimeout(() => { q = search.value.trim(); load(true); }, 300); } });
      const own = h('select', { 'aria-label': 'Stocks you own', onchange: () => set('own', own.value) },
        [['show', 'Include what you own'], ['hide', 'Leave out what you own'], ['only', 'Only what you own']].map(([k, t]) => h('option', { value: k, text: t, selected: st.own === k || null })));
      const earn = h('select', { 'aria-label': 'Earnings', onchange: () => set('earn', +earn.value) },
        [[0, 'Any time'], [7, 'Not in the next 7 days'], [30, 'Not in the next 30 days'], [45, 'Not in the next 45 days']].map(([k, t]) => h('option', { value: String(k), text: t, selected: (st.earn || 0) === k || null })));
      fill(lensEl, card('', ht('Sort by'),
        h('div', { class: 'chips' }, lenses.map(([k, t, about]) => h('button', { type: 'button', class: 'chip' + (st.lens === k ? ' on' : '') + (k === 'dip' && d.fear && d.fear.high ? ' hot' : ''), text: t, 'data-hint': about, onclick: () => {
          set('lens', k); drawLens(); drawMine(); drawFear();
        } }))),
        h('div', { class: 'fctl' },
          h('label', {}, h('span', { class: 'label', text: '100 shares up to $' }), bud),
          h('label', {}, h('span', { class: 'label', text: 'What you own' }), own),
          h('label', { 'data-hint': 'Leave out stocks reporting earnings before your calls would expire: a report can move a stock past your strike or through your put. Dates are Yahoo’s, some of them its estimates.' }, h('span', { class: 'label', text: 'Earnings' }), earn),
          h('label', { class: 'fwide' }, h('span', { class: 'label', text: 'Find' }), search),
          h('button', { class: 'btn small' + (colsOpen ? ' primary' : ''), type: 'button', text: 'Columns', 'data-hint': 'Choose what shows next to each stock. Saved on this computer.', onclick: () => { colsOpen = !colsOpen; drawLens(); } })),
        colsOpen ? colsPicker() : null));
    }
    function drawMine() {
      if (st.lens !== 'mine') { fill(mineEl); return; }
      const lim = (d.mine || {}).limits || {}, inputs = [];
      const unitOf = (u) => (u === 'pct' ? ' (%)' : u === 'bn' ? ' ($ billions)' : '');
      const shown = (v, u) => (v == null ? '' : String(u === 'pct' ? +(v * 100).toFixed(4) : u === 'bn' ? +(v / 1e9).toFixed(4) : +v.toFixed(4)));
      const typed = (s, u) => { if (s.trim() === '') return null; const n = Number(s); return isFinite(n) ? (u === 'pct' ? n / 100 : u === 'bn' ? n * 1e9 : n) : null; };
      const grid = h('div', { class: 'fmine' }, (d.mine_limits || []).map((x) => {
        const inp = h('input', { type: 'number', step: 'any', value: shown(lim[x.key], x.unit), placeholder: 'No limit', 'aria-label': x.label });
        inputs.push([x.key, inp, x.unit]);
        return h('label', {}, h('span', { class: 'label', text: x.label + unitOf(x.unit) }), inp);
      }));
      const sort = h('select', { 'aria-label': 'Sort your lens by' }, (d.mine_sorts || []).map((x) => h('option', { value: x.key, text: x.label, selected: (d.mine || {}).sort === x.key || null })));
      const msg = h('span', { class: 'faint', role: 'status' });
      fill(mineEl, card('', ht('Your own lens'),
        h('p', { class: 'dim', style: 'margin:0 0 12px;font-size:13.5px', text: 'Fill in the limits you want and leave the rest blank, then pick how to sort. A stock missing a number one of your limits needs is left out. Saved on this computer.' }),
        grid,
        h('div', { class: 'fctl' }, h('label', {}, h('span', { class: 'label', text: 'Sort by' }), sort),
          h('button', { class: 'btn primary', type: 'button', text: 'Save and show', onclick: async () => {
            const limits = {};
            for (const [k, inp, u] of inputs) { const v = typed(inp.value, u); if (v != null) limits[k] = v; }
            const r = await api('/api/finder/mine', { json: { limits, sort: sort.value } }).catch((e) => ({ error: e.message }));
            if (r.error) { msg.textContent = r.error; return; }
            d.mine = r; msg.textContent = 'Saved.'; load(true);
          } }),
          h('button', { class: 'btn small', type: 'button', text: 'Clear the limits', onclick: () => { for (const [, inp] of inputs) inp.value = ''; } }), msg)));
    }
    const p0 = (v) => (isNum(v) && Math.abs(v) < 0.005 ? '0%' : pct(v, 0));
    const short = (iso) => (iso ? new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) : '-');
    const label = (c) => (c === 'owned' ? 'You own' : ((d.themes || {})[c] || {}).label || ({ sp500: 'S&P 500', ndx: 'Nasdaq-100', aristocrats: 'Aristocrat' })[c]);
    const doomOf = (r) => r.doom || xt[r.sym] || null;
    const reading = (r) => (r.sym in xt ? '-' : h('span', { class: 'faint', title: 'Reading it now', text: '…' }));
    const doomCell = (r) => {
      const v = doomOf(r);
      if (!v) return reading(r);
      return h('div', { class: 'fsub' + (v.solid ? '' : ' thin'), title: 'From Stock Analysis: the price its past doom eras point to.' },
        h('span', { text: price(v.value, 2) }), h('span', { class: isNum(v.vs) && v.vs <= 0 ? 'up' : 'faint', text: isNum(v.vs) ? (v.vs <= 0 ? `${pct(-v.vs, 0)} under it` : `${pct(v.vs, 0)} over it`) : '' }));
    };
    const whoCell = (r) => {
      const parts = [];
      if (r.ins_buys) parts.push(h('span', { class: 'tag good', title: `The company’s insiders bought on the open market ${r.ins_buys} time${r.ins_buys === 1 ? '' : 's'} in the last 6 months${r.ins_last ? `, last on ${mdy(r.ins_last)}` : ''}.`, text: `Insiders ${r.ins_buys}×` }));
      return parts.length ? h('span', { class: 'ftags' }, parts) : '-';
    };
    // every column the table can show; Columns picks them (the Stock column always comes first)
    const COLS = {
      price: { label: 'Price', r: true, get: (r) => price(r.price, 2), sort: (r) => r.price },
      lot: { label: '100 shares', r: true, get: (r) => big$(r.lot), sort: (r) => r.lot },
      ps: { label: 'Price/sales', r: true, get: (r) => mult(r.ps), sort: (r) => (isNum(r.ps) ? r.ps : 1e9) },
      ps_rel: { label: 'P/S vs industry', r: true, m: true, get: (r) => (isNum(r.ps_rel) ? h('span', { class: r.ps_rel < (d.peer_bar || 0.8) ? 'up' : '', title: `Its industry’s median is ${mult(r.ps_peer)} times sales`, text: `${r.ps_rel.toFixed(2)}×` }) : '-'), sort: (r) => (isNum(r.ps_rel) ? r.ps_rel : 1e9) },
      fpe: { label: 'Fwd P/E', r: true, m: true, get: (r) => (isNum(r.fpe) && r.fpe > 0 ? mult(r.fpe) : '-'), sort: (r) => (isNum(r.fpe) && r.fpe > 0 ? r.fpe : 1e9) },
      pe: { label: 'P/E', r: true, m: true, get: (r) => (isNum(r.pe) && r.pe > 0 ? mult(r.pe) : '-'), sort: (r) => (isNum(r.pe) && r.pe > 0 ? r.pe : 1e9) },
      ev_ebitda: { label: 'EV/EBITDA', r: true, m: true, get: (r) => (isNum(r.ev_ebitda) && r.ev_ebitda > 0 ? mult(r.ev_ebitda) : '-'), sort: (r) => (isNum(r.ev_ebitda) && r.ev_ebitda > 0 ? r.ev_ebitda : 1e9) },
      fcf_yield: { label: 'FCF yield', r: true, m: true, get: (r) => p0(r.fcf_yield), sort: (r) => r.fcf_yield },
      rev_growth: { label: 'Sales growth', r: true, get: (r) => p0(r.rev_growth), sort: (r) => r.rev_growth },
      earn_growth: { label: 'Earnings growth', r: true, m: true, get: (r) => p0(r.earn_growth), sort: (r) => r.earn_growth },
      growth_0y: { label: 'EPS growth this year', r: true, m: true, get: (r) => p0(r.growth_0y), sort: (r) => r.growth_0y },
      net_margin: { label: 'Profit margin', r: true, m: true, get: (r) => p0(r.net_margin), sort: (r) => r.net_margin },
      roe: { label: 'Return on equity', r: true, m: true, get: (r) => p0(r.roe), sort: (r) => r.roe },
      off_high: { label: 'Off its high', r: true, get: (r) => p0(r.off_high), sort: (r) => r.off_high },
      chg52: { label: '1 year', r: true, m: true, get: (r) => p0(r.chg52), sort: (r) => r.chg52 },
      div: { label: 'Dividend', r: true, get: (r) => (r.div ? `${pct(r.div, 1)}${r.div_years ? ` · ${r.div_years}+ yrs` : ''}` : '-'), sort: (r) => r.div || 0 },
      cap: { label: 'Market value', r: true, m: true, get: (r) => big$(r.cap), sort: (r) => r.cap },
      earn: { label: 'Next earnings', r: true, m: true, get: (r) => (r.next_earn ? short(r.next_earn) + (r.earn_guess ? ' est.' : '') : '-'), sort: (r) => r.next_earn || '9999' },
      who: { label: 'Who’s buying', m: true, get: whoCell, sort: (r) => r.ins_buys || 0 },
      doom: { label: 'Doom-era value', r: true, get: doomCell, sort: (r) => { const v = doomOf(r); return v && isNum(v.vs) ? v.vs : 1e9; } },
      sector: { label: 'Sector', m: true, get: (r) => r.sector || '-', sort: (r) => r.sector || '' },
      analyst: { label: 'Analysts', r: true, m: true, get: (r) => (isNum(r.analyst) ? r.analyst.toFixed(1) : '-'), sort: (r) => (isNum(r.analyst) ? r.analyst : 9) },
    };
    const COL_DEFAULT = ['price', 'lot', 'ps', 'fpe', 'rev_growth', 'earn_growth', 'off_high', 'chg52', 'div', 'cap'];
    const COL_HINTS = {
      ps_rel: 'Price to sales as a share of its industry’s median: under 1 is cheaper than most of its industry.',
      earn: 'The next earnings report: Yahoo’s date, or its estimate (est.).',
      who: 'Insiders buying on the open market in the last 6 months.',
      doom: 'The price its past doom eras point to, from Stock Analysis, and how far today’s price is over or under it. Read for the first 25 stocks shown.',
      analyst: 'Wall Street analysts’ average rating: 1 is a strong buy, 5 a strong sell.',
    };
    const colsChosen = () => { const keep = (Array.isArray(d.cols) ? d.cols : []).filter((k) => Object.hasOwn(COLS, k)); return keep.length ? keep : [...COL_DEFAULT]; };
    function colsShown() {
      const keys = colsChosen();
      const add = (k, after) => { if (!keys.includes(k)) { const i = keys.indexOf(after); keys.splice(i >= 0 ? i + 1 : keys.length, 0, k); } };
      if (st.lens === 'dip') add('doom', 'price');             // Buy the dip shows each stock's doom-era value
      return keys;
    }
    function colsPicker() {
      const on = new Set(colsChosen());
      const keep = (keys) => { d.cols = keys; api('/api/finder/prefs', { json: { cols: keys } }).catch(() => null); drawLens(); drawRows(); };
      return h('div', { class: 'fcols' }, h('div', { class: 'label', text: 'Show next to each stock' }),
        h('div', { class: 'chips' }, Object.entries(COLS).map(([k, c]) =>
          h('button', { type: 'button', class: 'chip' + (on.has(k) ? ' on' : ''), text: c.label, 'data-hint': COL_HINTS[k] || null, onclick: () => {
            const keys = Object.keys(COLS).filter((x) => (x === k ? !on.has(k) : on.has(x)));
            keep(keys.length ? keys : COL_DEFAULT);
          } }))),
        h('button', { class: 'btn small', type: 'button', text: 'Back to the usual columns', onclick: () => keep(null) }));
    }
    const pickCell = (r) => {
      const on = cmp.includes(r.sym);
      const box = h('input', { type: 'checkbox', checked: on || null, disabled: (!on && cmp.length >= 4) || null, 'aria-label': `Compare ${r.sym}` });
      box.addEventListener('change', () => {
        cmp = box.checked ? [...cmp, r.sym].slice(0, 4) : cmp.filter((s) => s !== r.sym);
        saveCmp(); cmpData = null; drawCmp(); drawRows();
      });
      return h('label', { class: 'fpick', 'data-hint': 'Tick 2 to 4 stocks to compare them side by side.', onclick: (e) => e.stopPropagation() }, box);
    };
    let xtTimer = null, xtTries = 0;
    function scheduleExtras(delay) {
      if (xtTimer || !colsShown().includes('doom')) return;
      const want = (d.rows || []).slice(0, 25).filter((r) => !r.doom && !(r.sym in xt)).map((r) => r.sym);
      if (!want.length) return;
      xtTimer = setTimeout(async () => {
        const res = await api('/api/finder/extras?doom=' + want.join(',')).catch(() => null);
        xtTimer = null;
        if (!res || !body.isConnected || ST.page !== 'finder') return;
        let got = 0;
        for (const [s, v] of Object.entries(res.doom || {})) { if (!(s in xt)) got++; xt[s] = v; }
        if (got) drawRows();
        if (res.pending && ++xtTries < 60) scheduleExtras(4000);
      }, delay || 0);
    }
    function drawRows() {
      const rows = d.rows || [], s = d.status || {};
      const pg = s.progress, coming = s.running && s.step === 'facts' && pg;
      fill(statusEl, `${s.prices_at ? `Prices ${new Date(s.prices_at).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}. ` : ''}${s.running && s.step === 'prices' ? 'Reading every stock’s price now. ' : s.running && s.step === 'lists' ? 'Reading the index and dividend lists now. ' : ''}Company figures for ${(s.facts || 0).toLocaleString('en-US')} of ${(d.all || 0).toLocaleString('en-US')} stocks${coming ? `, ${pg[0].toLocaleString('en-US')} of ${pg[1].toLocaleString('en-US')} read this round, yours and your categories first` : ''}. None of this is advice: it sorts, you decide.`);
      if (!d.all) {
        fill(rowsEl, card('', h('p', { class: 'dim', style: 'margin:0', text: s.running ? 'Reading every US stock from Yahoo. This takes about half a minute the first time.' : 'No stocks yet.' })));
        return;
      }
      const cols = [
        { label: '', get: pickCell, sort: false },
        { label: 'Stock', get: (r) => h('div', { class: 'fname' }, h('b', { text: r.sym }), h('span', { class: 'dim', text: r.name || '' }),
          h('div', { class: 'ftags' }, r.cats.map(label).filter(Boolean).slice(0, 3).map((t) => h('span', { class: 'tag', text: t })))), sort: (r) => r.sym },
        ...colsShown().map((k) => COLS[k]),
      ];
      fill(rowsEl,
        h('div', { class: 'fcount-line' }, h('b', { text: d.total.toLocaleString('en-US') }), ` stock${d.total === 1 ? '' : 's'} match${d.total === 1 ? 'es' : ''}`, d.total > rows.length ? `, the first ${rows.length} shown` : '', coming ? h('button', { class: 'btn small', type: 'button', text: 'Update with new figures', onclick: () => load(true) }) : null),
        rows.length ? h('section', { class: 'block' }, table(cols, rows, { id: 'finder:' + st.lens + ':' + colsShown().join(','), onRow: (r) => go('/stock?s=' + encodeURIComponent(r.sym)) }))
          : card('', h('p', { class: 'dim', style: 'margin:0', text: q ? 'No stock by that symbol or name.' : st.lens === 'mine' ? 'No stock passes all of your limits. Try fewer limits, Any of these, or wait for more company figures.' : 'No stock passes this lens in those picks yet. Try Any of these, another lens, or wait for more company figures.' })),
        statusEl);
      scheduleExtras();
    }
    // Compare: 2 to 4 ticked stocks side by side, across every number
    const CMP_ROWS = [
      ['Company', (r) => r.name || '-'], ['Sector', (r) => r.sector || '-'], ['Industry', (r) => r.industry || '-'],
      ['Price', (r) => price(r.price, 2)], ['100 shares', (r) => big$(r.lot)], ['Market value', (r) => big$(r.cap)],
      ['Price/sales', (r) => mult(r.ps)], ['P/S vs industry', (r) => (isNum(r.ps_rel) ? `${r.ps_rel.toFixed(2)}× (median ${mult(r.ps_peer)})` : '-')],
      ['P/E', (r) => (isNum(r.pe) && r.pe > 0 ? mult(r.pe) : '-')], ['Fwd P/E', (r) => (isNum(r.fpe) && r.fpe > 0 ? mult(r.fpe) : '-')],
      ['EV/EBITDA', (r) => (isNum(r.ev_ebitda) && r.ev_ebitda > 0 ? mult(r.ev_ebitda) : '-')], ['FCF yield', (r) => p0(r.fcf_yield)],
      ['Sales', (r) => big$(r.revenue)], ['Sales growth', (r) => p0(r.rev_growth)], ['Earnings growth', (r) => p0(r.earn_growth)],
      ['EPS growth this year', (r) => p0(r.growth_0y)], ['EPS growth next year', (r) => p0(r.growth_1y)],
      ['Gross margin', (r) => p0(r.gross_margin)], ['Operating margin', (r) => p0(r.op_margin)], ['Profit margin', (r) => p0(r.net_margin)],
      ['Return on equity', (r) => p0(r.roe)], ['Return on assets', (r) => p0(r.roa)],
      ['Debt to equity', (r) => (isNum(r.de) ? (r.de / 100).toFixed(2) : '-')], ['Current ratio', (r) => (isNum(r.cr) ? r.cr.toFixed(2) : '-')],
      ['Cash', (r) => big$(r.cash)], ['Debt', (r) => big$(r.debt)],
      ['Off its high', (r) => p0(r.off_high)], ['1 year', (r) => p0(r.chg52)],
      ['Dividend', (r) => (r.div ? `${pct(r.div, 1)}${r.div_years ? ` · ${r.div_years}+ yrs` : ''}` : '-')], ['Payout', (r) => p0(r.payout)],
      ['Beta', (r) => (isNum(r.beta) ? r.beta.toFixed(2) : '-')], ['Short interest', (r) => p0(r.short)],
      ['Analysts', (r) => (isNum(r.analyst) ? r.analyst.toFixed(1) : '-')], ['Next earnings', (r) => (r.next_earn ? mdy(r.next_earn) + (r.earn_guess ? ' (est.)' : '') : '-')],
      ['Who’s buying', whoCell], ['Doom-era value', (r) => (doomOf(r) ? doomCell(r) : '-')],
    ];
    async function drawCmp() {
      if (!cmp.length) { fill(cmpEl); return; }
      const bar = h('div', { class: 'fcmpbar' }, h('span', { class: 'label', text: 'Compare' }),
        h('div', { class: 'chips' }, cmp.map((s) => h('button', { type: 'button', class: 'chip on', 'aria-label': `Take ${s} out`, title: `Take ${s} out`, onclick: () => { cmp = cmp.filter((x) => x !== s); saveCmp(); cmpData = null; drawCmp(); drawRows(); } }, s, ' ×'))),
        h('button', { class: 'btn small primary', type: 'button', disabled: cmp.length < 2 || null, text: cmpOpen ? 'Hide' : `Side by side (${cmp.length})`, onclick: () => { cmpOpen = !cmpOpen; drawCmp(); } }),
        h('button', { class: 'btn small', type: 'button', text: 'Clear', onclick: () => { cmp = []; cmpOpen = false; saveCmp(); cmpData = null; drawCmp(); drawRows(); } }),
        cmp.length < 2 ? h('span', { class: 'faint', text: 'Tick one more to compare.' }) : null);
      if (!cmpOpen || cmp.length < 2) { fill(cmpEl, card('', bar)); return; }
      if (!cmpData || cmpData.rows.map((r) => r.sym).join() !== cmp.join()) {
        fill(cmpEl, card('', bar, h('p', { class: 'dim', text: 'Reading them…' })));
        const res = await api('/api/finder/compare?syms=' + encodeURIComponent(cmp.join(','))).catch((e) => ({ error: e.message }));
        if (!body.isConnected) return;
        if (res.error) { fill(cmpEl, card('', bar, h('div', { class: 'alert bad', text: res.error }))); return; }
        cmpData = res;
      }
      const rs = cmp.map((s) => cmpData.rows.find((r) => r.sym === s)).filter(Boolean);
      const cols = [{ label: '', get: (x) => h('b', { text: x[0] }), sort: false },
        ...rs.map((r) => ({ label: r.sym, get: (x) => x[1](r), sort: false }))];
      fill(cmpEl, card('', h('div', { class: 'fhead' }, ht('Side by side', 'Compare'), null), bar,
        h('div', { class: 'fcmp' }, table(cols, CMP_ROWS, { id: 'finder:cmp', sort: false, onRow: null }))));
    }
    function draw() {
      drawMarket(); drawFear(); drawPicks(); drawLens(); drawMine(); drawCmp(); drawRows();
      fill(body, marketEl, fearEl, picksEl, lensEl, mineEl, cmpEl, rowsEl);
    }
    await load(false);
    const tick = setInterval(async () => {                // the status line, while figures come in
      if (!body.isConnected || ST.page !== 'finder') { clearInterval(tick); return; }
      if (!d || !(d.status || {}).running) return;
      const nd = await api('/api/finder?' + params(0)).catch(() => null);
      if (nd && body.isConnected) { d.status = nd.status; d.all = nd.all; drawRows(); }
    }, 20000);
  }

  // ---- Bitcoin tab (setting bitcoin_on): every sat held, as coins, in spot funds and through treasury companies;
  // covered calls on the bitcoin held in shares; the stack over time (fin/bitcoin.py). One page, in Bitcoin's orange.
  const sats = (v) => (!isNum(v) ? '-' : CENSOR ? HID : Math.round(v).toLocaleString('en-US'));
  const btcOf = (v) => (!isNum(v) ? '-' : CENSOR ? HID : (v / 1e8).toLocaleString('en-US', { minimumFractionDigits: 4, maximumFractionDigits: 4 }));
  // Calls you bought on a bitcoin fund or company are in the stack beside the holdings, as temporary sats (bitcoin.py
  // option_sats). Their key is "IBIT 2027-06-18 C 40"; a ticker has no spaces. A total with them in it has an asterisk
  // that says how much of it is temporary and until when: point at it, or tap it.
  const optParts = (s) => { const k = /^(\S+) (\d{4}-\d\d-\d\d) ([CP]) (\S+)$/.exec(s); return k && { und: k[1], exp: k[2], word: k[3] === 'C' ? 'call' : 'put', strike: +k[4] }; };
  const holdName = (s) => { const o = optParts(s); return o ? `${o.und} ${o.word}s` : s === 'BTC-USD' ? 'Coins' : s; };
  function tempStar(by, total, more) {                     // by: {contract key: its sats}
    const g = {};
    for (const [key, v] of Object.entries(by)) {
      const o = optParts(key), name = holdName(key), r = o && (g[name + o.exp] = g[name + o.exp] || { name, exp: o.exp, v: 0 });
      if (r) r.v += v;
    }
    const rows = Object.values(g).filter((r) => Math.abs(r.v) >= 1).sort((a, b) => (a.exp < b.exp ? -1 : a.exp > b.exp ? 1 : b.v - a.v));
    if (!rows.length) return null;
    const sum = rows.reduce((a, r) => a + r.v, 0), word = rows.every((r) => r.name.endsWith('calls')) ? 'calls' : 'options';
    const el = h('button', { type: 'button', class: 'tempstar', title: '', 'data-help': 'temp', 'aria-expanded': 'false', 'aria-label': 'Part of this is temporary: how much and until when' }, '*');
    el._tip = () => [
      h('div', { class: 'qt-h' }, h('b', { text: `${pct(sum / (total || 1), 0)} of this is temporary` }), h('span', { text: `Bitcoin through ${word} you bought` })),
      h('div', { class: 'qt-rows' }, rows.map((r) => h('div', {}, h('span', {}, r.name, h('small', { text: `until ${longDate(r.exp)}` })), h('b', { text: sats(r.v) })))),
      `Each contract counts as the bitcoin in its 100 shares times its delta, how much it moves with the stock right now. It ends when the ${word} expire.`,
      ...(more || [])];
    return el;
  }
  const pointStar = (p, more) => tempStar(Object.fromEntries(Object.entries(p[3]).filter(([s]) => optParts(s)).map(([s, [q, b]]) => [s, q * b * 1e8])), p[1], more);
  const monYr = (iso) => (iso ? new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { month: 'short', year: 'numeric' }) : '-');
  Object.assign(HELP, {
    'Bitcoin': [
      'Every sat you hold. Coins count as they are. A spot fund holds a set amount of bitcoin per share. A treasury company counts the bitcoin one common share owns once the company’s debt and preferred stock are paid, since those come first (its cash counts toward paying them, and cash beyond them adds no bitcoin). When a company’s debt, preferred stock and cash are not all on one balance sheet in US dollars, or it raised a lot since and the new figures aren’t out, or its filing lists several share classes that can’t be added up, its net is unknown and it is listed under Not counted.',
      'Average cost is what you paid for each bitcoin you hold now: every holding’s cost over its bitcoin today. A fund’s bitcoin per share barely changes, so its cost per bitcoin is close to what you paid. A company’s is the bitcoin a share owns after its debt and preferred stock, which are in dollars, so as Bitcoin rises a share owns more of it and the cost per bitcoin falls a little (and the other way). Holdings with no known cost are left out.',
      'Verified means the figure is the issuer’s or the company’s own, read from what it publishes: iShares for IBIT (each day’s NAV over the bitcoin price it was struck at), Strategy’s live dashboard for MSTR, Twenty One’s site for XXI. Calculated means Basis worked it out: a fund’s price against Bitcoin’s every 5 minutes over 5 trading days (within about 0.1%), or a company’s bitcoin, shares, debt, preferred stock and cash from its own SEC filing, all on one date. When the filing doesn’t have them all, its bitcoin is CoinGecko’s public count, its shares are Yahoo’s and its debts are from its latest balance sheet: an estimate, and the page says how old the debts are. When the filing’s share count and the market’s disagree, a warning sits beside the figure. Preferred stock and futures or leveraged funds are listed but not counted.',
      'Calls you bought on a bitcoin fund or company are in your total too, as temporary bitcoin: the bitcoin in each contract’s 100 shares times its delta, until it expires. A total with them in it has an asterisk that says how much and until when. A call on a stock whose bitcoin per share isn’t known is listed under Not counted. Average cost counts only the bitcoin you hold.'],
    'Your stack': [
      'Day and week: a reading of your sats every few minutes, live while this page is open. A buy or sale shows as a step (a green or red mark), once your broker reports the new count; the rest of a change is a share\u2019s bitcoin moving: a company\u2019s debt and preferred are in dollars, so as Bitcoin falls they claim more of its bitcoin and each share owns less (and the other way), and Strategy\u2019s own figures update through the day.',
      'Month, year and all: each day\u2019s shares and coins at that day\u2019s bitcoin per share (orange), beside the same shares at today\u2019s (dashed: buying and selling only, so the gap is what a share\u2019s bitcoin moving did). A fund\u2019s bitcoin per share only shrinks by its fee; a company\u2019s is today\u2019s balance sheet at each day\u2019s Bitcoin close, so share issuance before today is not in it. The bars are each day\u2019s change: green for a buy, red for a sale, orange for a share\u2019s bitcoin moving. Under the chart, what moved your stack over the range.',
      'Calls you bought are part of it from the day you bought them (a green mark), each at its delta that day: how much it moves with its stock.'],
    'Where your sats are': ['Each holding’s sats, its bitcoin per share and where that figure comes from. mNAV is what the company is valued at, its debt and preferred stock included, over the bitcoin it holds (the company’s own figure when it publishes one). Under it, a share’s price against the bitcoin it owns after those: under 0% you pay less than that bitcoin is worth.'],
    'Margin-call distance': [
      'Margin-call distance is how far Bitcoin alone could fall (everything else held still) before a margin call. Each margin account is worked out on its own, and the closest one is shown by name. An account with no loan is left out when its cash covers every put it sold and its shares cover every call. If it still reads under its requirement, a note says so. Coins and spot funds fall as much as Bitcoin. A company, a preferred stock or a futures fund falls by its beta, how much its weekly closes moved with Bitcoin’s over the last 52 weeks (1.5 with under 20 weeks to go by), and never by more than all of its value. The stress estimate, shown first, uses a beta of at least 2 for those; the second line uses each one’s own beta, which has fallen short more often than not.'],
    'Ways to add bitcoin': ['What a whole bitcoin costs through each: the share price over its bitcoin per share (for a company, after its debt and preferred stock), against Bitcoin’s own price. Maintenance is the margin your broker holds back for each dollar of it; sats per $1 of maintenance is how much bitcoin each dollar of margin room carries.'],
    'Option income on your bitcoin': ['Every call and put you sold on a bitcoin fund or company (the ones counted on this page, past ones too): what each kept once it closed, by stock and by month, and in sats at Bitcoin’s close the day it ended. It is in your Options totals as well; this is the bitcoin part of them. Bought options are trades, not income, and are left out, as on the Income page.'],
    'Covered calls on your bitcoin': [
      'For every bitcoin fund and bitcoin company you hold 100 shares of, whether or not its bitcoin per share is known: the shortest expiry with a call worth selling, one contract per strike, as many strikes as you have 100-share lots free in that account, safest first. A strike counts when its bid pays your weekly target (scaled to the days) and at least 5 cents a share. Strikes at 0.30 delta or less come first, spread evenly; when there are fewer of those than lots, the highest strikes up to 0.40 join them, and any lots left go on the safest one. Nothing at 0.40 or less: the next expiry.',
      'With calls only above your cost on for the fund (Options rules), no strike is under what the shares cost in that account, and shares with no known cost are skipped. With it off, a strike under your cost shows its loss if assigned, after the premium.',
      'Bitcoin at is the Bitcoin price where the call starts to cost you: the strike over the fund’s bitcoin per share. A week at this pace is the premium over the share price for the days to expiry, times a week. Sell at: start at the middle of the bid and ask and come down a cent at a time, no lower than the bid. Bitcoin trades on weekends, so a call over a weekend carries its moves.',
      'IBIT has calls expiring every weekday, so most days the pick is that day’s calls, until 1:30 PM Eastern (10:30 AM when the market closes early); after that, the next day’s. Each trading morning at 9:45 (Eastern) Basis sends the day’s list as an alert (Data and Settings, Phone alerts or Notifications).'],
  });

  // One page: your bitcoin and its stack over time, then where your sats are, a margin call's distance, calls to sell and
  // option income.
  async function bitcoinPage(page, m) {
    page.classList.add('wide', 'btcpage');
    if (!m.bitcoin_on) {                                  // switched off: what the tab is, and its switch
      page.append(h('div', { class: 'head bthead' }, h('div', {}, h('h1', {}, h('span', { class: 'btcmark', 'aria-hidden': 'true', text: '₿' }), 'Bitcoin', helpIcon('Bitcoin')),
        h('p', { class: 'sub', text: 'Every sat you hold, as coins, in spot funds and through companies, and how your stack has moved.' }))), bitcoinCard(m));
      return;
    }
    const gen = ST.portfolioGen;
    const alive = () => gen === ST.portfolioGen && ST.page === 'bitcoin' && body.isConnected;
    const btn = h('button', { class: 'btn', text: 'Refresh', onclick: async (e) => { e.target.disabled = true; e.target.textContent = 'Fetching'; const data = await api('/api/bitcoin?refresh=1').catch((er) => ({ error: er.message })); if (alive()) { ST.btc = data.error ? null : data; render(); } } });
    page.append(h('div', { class: 'head bthead' },
      h('div', {}, h('h1', {}, h('span', { class: 'btcmark', 'aria-hidden': 'true', text: '₿' }), 'Bitcoin', helpIcon('Bitcoin')),
        h('p', { class: 'sub', text: 'Every sat you hold, as coins, in spot funds and through companies, and how your stack has moved.' })),
      h('div', { class: 'bthead-r' }, btn)));
    const body = h('div', {}, loadingView('Counting your sats', 'Measuring each fund against Bitcoin and reading the option chains.'));
    page.append(body);
    const d = ST.btc || await api('/api/bitcoin').catch((e) => ({ error: e.message }));
    if (!alive()) return;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    ST.btc = d;
    setTimeout(() => { if (ST.btc === d) ST.btc = null; }, 60 * 1000);
    const side = [d.margin ? btcMargin(d) : null, (d.calls || []).length ? btcCalls(d) : null].filter(Boolean);
    fill(body, btcHero(d), h('section', { class: 'block' }, stackCard(d)),
      h('div', { class: 'odash btmain' + (side.length ? ' split' : '') },
        h('div', { class: 'col' }, card('Where your sats are', satsTable(d)), d.opt ? btcOptsCard(d) : null, d.income ? btcIncome(d) : null),
        side.length ? h('div', { class: 'col' }, side) : null),
      h('div', { class: 'nfa' }, h('b', { text: 'Not financial advice. ' }), 'A margin loan can force a sale at the worst time; every figure here is an estimate.'));
  }

  const HERO_STAR = ['The dollars beside it are that much bitcoin at today’s price, not what the contracts would sell for. Average cost counts only the bitcoin you hold.'];
  const optWord = (d) => (d.opt && d.opt.rows.some((r) => r.right === 'P') ? 'options' : 'calls');
  // the contracts as rows beside the holdings, one for each stock: "IBIT calls"
  function callRows(d) {
    const g = {};
    for (const r of (d.opt || {}).rows || []) {
      const k = holdName(r.key), x = g[k] = g[k] || { symbol: k, kind: 'opt', sats: 0, qty: 0, exps: [] };
      x.sats += r.sats; x.qty += r.qty;
      if (!x.exps.includes(r.expiry)) x.exps.push(r.expiry);
    }
    return Object.values(g).map((x) => ({ ...x, btc_value: x.sats / 1e8 * d.btc })).sort((a, b) => b.sats - a.sats);
  }
  // the strip at the top: your sats, Bitcoin's price, how far Bitcoin can fall before a margin call
  function btcHero(d) {
    const mg = d.margin;
    const total = d.total || 1, part = { ...d.by_kind, opt: d.opt ? d.opt.sats : 0 };
    const kinds = [['coin', 'coins'], ['fund', 'funds'], ['company', 'companies'], ['opt', optWord(d)]].filter(([k]) => part[k] > 0);
    const cell = (cls, label, big, ...lines) => h('div', { class: 'bcell ' + (cls || '') }, h('div', { class: 'label', text: label }), big,
      ...lines.filter(Boolean).map((t) => (typeof t === 'string' ? h('div', { class: 'bsub', text: t }) : t)));
    const mix = kinds.map(([k, l]) => `${part[k] / total < 0.005 ? 'under 1%' : pct(part[k] / total, 0)} ${l}`).join(', ')
      + (d.sats ? `; ${d.sats_verified >= total * 0.9995 ? 'all' : pct(d.sats_verified / total, 0)} verified` : '');
    const tight = mg && isNum(mg.stress.drop) && mg.stress.drop < 0.1;
    const inAcct = (x) => (mg.accounts > 1 && accountText(x) ? `, in ${accountText(x)}` : '');
    return h('div', { class: 'card bthero' + (mg ? ' three' : '') },
      cell('me', 'Bitcoin stack', h('div', { class: 'bbig' }, sats(d.total), d.opt ? tempStar(Object.fromEntries(d.opt.rows.map((r) => [r.key, r.sats])), d.total, HERO_STAR) : null, h('small', { text: 'sats' })),
        h('div', { class: 'bsub' }, `₿${btcOf(d.total)}, worth `, money(d.total / 1e8 * d.btc, 0)),
        d.cost && !CENSOR ? `Average cost ${money(d.cost.avg, 0)} a bitcoin, ${spct(d.cost.gain, 0)} now` : null, mix),
      cell('', 'Bitcoin now', h('div', { class: 'bbig', text: price(d.btc, 0) }), isNum(d.btc_change) ? `${spct(d.btc_change / 100, 1)} today` : null),
      mg ? cell(tight ? 'warn' : '', 'Margin-call distance, stress estimate', h('div', { class: 'bbig ' + (tight ? 'down' : ''), text: isNum(mg.stress.drop) ? spct(-mg.stress.drop, 0) : 'No breach' }),
        isNum(mg.stress.drop) ? `Bitcoin at ${price(mg.stress.btc, 0)}, everything else held still${inAcct(mg.stress)}` : 'No breach in this scenario',
        `With each company’s own beta: ${isNum(mg.call.drop) ? spct(-mg.call.drop, 0) + inAcct(mg.call) : 'No breach in this scenario'}`,
        tight ? 'Very close: see the Margin page' : null) : null);
  }

  // Your stack: the day and week views are the readings Basis takes every few minutes (live, while the page is open);
  // the month, year and all views are daily, at each day's bitcoin per share, beside the same days at today's (buying
  // and selling only), with every buy and sale marked and a bar for each day's change
  const STACK_RANGES = [['1D', 1], ['1W', 7], ['1M', 31], ['1Y', 366], ['All', 0]];
  const ssats = (v) => (!isNum(v) ? '-' : CENSOR ? HID : (v > 0 ? '+' : v < 0 ? '-' : '') + Math.abs(Math.round(v)).toLocaleString('en-US'));
  const BTC_ORANGE = '#F7931A', SHARE_DRIFT = 'rgba(247,147,26,0.55)';
  // sats on an axis, with as many decimals as the step between ticks needs (70.1M, 70.2M, not 70M twice)
  const axisSatsStep = (v, step) => {
    if (CENSOR) return '';
    const a = Math.abs(v), m = a >= 1e6 ? [1e6, 'M'] : a >= 1e3 ? [1e3, 'K'] : [1, ''];
    const dp = Math.max(0, Math.min(3, Math.ceil(-Math.log10((step || a || 1) / m[0]))));
    return (v < 0 ? '-' : '') + (a / m[0]).toFixed(dp) + m[1];
  };
  const stripSats = (v) => (CENSOR ? '' : (v > 0 ? '+' : '') + axisSatsStep(v, Math.abs(v) / 10));
  function stackCard(d) {
    const box = h('div', { class: 'card btstack' });
    box._d = d;
    box.portfolioGen = ST.portfolioGen;
    drawStack(box);
    return box;
  }
  function stackLive(box) {
    // the newest readings every minute while the page is open: the strip's sats tick, and the day and week views move
    clearInterval(ST.stackTimer);
    const gen = ST.portfolioGen;
    const timer = ST.stackTimer = setInterval(async () => {
      if (!box.isConnected || box.portfolioGen !== ST.portfolioGen) { clearInterval(timer); return; }
      const last = (ST.stackPts || []).at(-1);
      const got = await api('/api/btc-stack?since=' + (last ? last[0] : Math.floor(Date.now() / 1000) - 8 * 86400)).catch(() => null);
      if (gen !== ST.portfolioGen || !got?.points || !box.isConnected) return;
      const start = got.start || 0;
      ST.stackPts = (ST.stackPts || []).filter((p) => p[0] >= start).concat(got.points);
      ST.stackCo = (ST.stackCo || []).filter((e) => e.at >= start).concat(got.co_events || []);
      if (!got.points.length) {
        if (last && last[0] < start) drawStack(box);
        return;
      }
      const now = got.points.at(-1), big = document.querySelector('.bthero .me .bbig');
      if (big && big.firstChild && big.firstChild.nodeType === 3) {
        big.firstChild.textContent = sats(now[1]);
        const old = big.querySelector('.tempstar'), star = pointStar(now, HERO_STAR);
        if (old && star) old._tip = star._tip; else if (old) old.remove(); else if (star) big.firstChild.after(star);
      }
      if (['1D', '1W'].includes(ST.btcRange || '1M')) drawStack(box);
    }, 60 * 1000);
  }
  async function drawStack(box) {
    const d = box._d, st = d.stack, R = ST.btcRange || '1M', days = STACK_RANGES.find((r) => r[0] === R)[1];
    const chips = h('div', { class: 'chips' }, STACK_RANGES.map(([k]) => h('button', { class: 'chip' + (R === k ? ' on' : ''), text: k, onclick: () => { ST.btcRange = k; drawStack(box); } })));
    const plot = h('div', { class: 'chart' }), moved = h('div', { class: 'btmoved' }), legend = h('div', { class: 'legend btlegend' });
    const head = h('div', { class: 'panel-head' }, h('div', {}, ht('Your stack', 'Your stack'), h('div', { class: 'btstack-now' })), chips);
    fill(box, head, legend, plot, moved);
    if (!st) { fill(plot, h('p', { class: 'dim', text: 'No history yet.' })); return; }
    const intraday = days > 0 && days <= 7;
    let pts = null;
    if (intraday) {
      if (!ST.stackPts) {
        fill(plot, h('div', { class: 'loading', text: 'Reading your stack' }));
        const gen = ST.portfolioGen;
        const got = await api('/api/btc-stack?since=' + (Math.floor(Date.now() / 1000) - 8 * 86400)).catch(() => ({ points: [] }));
        if (gen !== ST.portfolioGen || !plot.isConnected || (ST.btcRange || '1M') !== R) return;
        ST.stackPts = got.points || [];
        ST.stackCo = got.co_events || [];
      }
      pts = ST.stackPts.filter((p) => p[0] >= Date.now() / 1000 - days * 86400);
      if (pts.length < 2) {
        fill(plot, h('p', { class: 'dim', style: 'margin:24px 0', text: `Basis reads your stack every few minutes and has ${pts.length ? 'one reading' : 'none'} in this range yet. The day and week views fill in from now; the month view has the daily history.` }));
        stackLive(box);
        return;
      }
    }
    const nowRow = box.querySelector('.btstack-now');
    if (intraday) drawStackLive(plot, legend, moved, nowRow, pts, d);
    else drawStackDaily(plot, legend, moved, nowRow, st, days, d);
    stackLive(box);
  }
  // the stack chart's hover box: your sats (temp: some of them through calls) and the change, what moved it (each buy or sale with the account it was in,
  // and each holding's bitcoin per share), then each holding with its part of the stack; foot rows are small extras
  // (the dashed line, Bitcoin's price). moved: [{label, value, note, kids: [[label, value, note]]}]
  function stackTip({ total, temp, change, since, moved, by, foot }) {
    const groups = {};                                      // each stock's contracts as one row
    for (const [s, v] of by) { const k = holdName(s) + (optParts(s) ? '*' : ''); groups[k] = (groups[k] || 0) + v; }
    by = Object.entries(groups);
    const sec = (title, rows) => (rows.length ? h('div', { class: 'stt-sec' }, title ? h('div', { class: 'stt-h', text: title }) : null, rows) : null);
    const row = (label, value, cls, o = {}) => h('div', { class: 'stt-r' + (o.sub ? ' sub' : '') },
      h('span', {}, o.key || null, h('div', {}, label, o.note ? h('small', { text: o.note }) : null)), h('b', { class: cls || '', text: value }), h('em', { text: o.pct || '' }));
    const held = by.filter(([, v]) => Math.abs(v) >= 1).sort((a, b) => b[1] - a[1]), sum = held.reduce((a, [, v]) => a + v, 0) || 1;
    const shown = held.length > 6 ? held.slice(0, 5) : held, rest = held.slice(shown.length).reduce((a, [, v]) => a + v, 0);
    const share = (v) => (v / sum >= 0.995 && held.length === 1 ? '' : v / sum < 0.01 ? '<1%' : Math.round((v / sum) * 100) + '%');
    const movedRows = moved.filter((m) => m && (m.keep || Math.abs(m.value) >= 1)).flatMap((m) => [row(m.label, ssats(m.value), tone(m.value), { note: m.note })]
      .concat((m.kids || []).map(([l, v, note]) => row(l, ssats(v), tone(v), { sub: true, note }))));
    return [
      h('div', { class: 'stt-now' }, h('b', { text: sats(total) + (temp ? '*' : '') }), h('span', { text: 'sats' })),
      !isNum(change) ? null : Math.abs(change) < 1 ? h('div', { class: 'stt-chg' }, h('span', { text: 'No change ' + since })) : h('div', { class: 'stt-chg' }, h('b', { class: tone(change), text: ssats(change) }), h('span', { text: since })),
      sec('What moved it', movedRows),
      sec('By holding', shown.map(([s, v]) => row(s, sats(v), '', { pct: share(v) }))
        .concat(rest >= 1 ? [row(`${held.length - shown.length} more`, sats(rest), '', { pct: share(rest) })] : [])),
      sec('', (foot || []).map(([l, v, key]) => row(l, v, 'faint', { key }))),
    ].filter(Boolean);
  }
  const stackTipDay = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
  // a count of coins (BTC) or shares (Grayscale's Bitcoin Mini Trust trades as BTC too)
  const units = (sym, q) => { const o = optParts(sym); return o ? `${qty(Math.abs(q))} ${o.und} $${o.strike} ${o.word}${Math.abs(q) === 1 ? '' : 's'}` : shares(sym, q); };
  const shares = (sym, q) => `${qty(Math.abs(q))} ${sym === 'BTC-USD' ? 'BTC' : sym + (Math.abs(q) === 1 ? ' share' : ' shares')}`;
  const tradeLabel = (sym, q, day) => `${q > 0 ? 'Bought' : day > (optParts(sym) || {}).exp ? 'Expired:' : 'Sold'} ${units(sym, q)}`;
  // the daily chart's rows for one holding's day: its deals (analytics._coin_deals, in sats by bitcoin._stack)
  function dealRows(e) {
    const n = (q) => units(e.symbol, q), from = (x) => (x.from ? `, from ${accountText({ account: x.from }, x.from_id)}` : x.note ? `, from ${x.note}` : '');
    if (!e.deals || !e.deals.length) return [{ label: tradeLabel(e.symbol, e.qty, e.date), value: e.sats }];
    return e.deals.map((x) => (
      x.kind === 'move' ? { label: `Moved ${n(x.qty)}`, note: `${accountText({ account: x.from }, x.from_id)} to ${accountText({ account: x.to }, x.to_id)}`, value: x.sats, keep: true }
        : x.kind === 'buy' || x.kind === 'sell' ? { label: tradeLabel(e.symbol, x.qty), note: accountText(x), value: x.sats }
          : x.kind === 'in' ? { label: `Received ${n(x.qty)}`, note: accountText(x) + from(x), value: x.sats }
            : x.kind === 'out' ? { label: `Sent ${n(x.qty)}`, note: accountText(x) + (x.to ? `, to ${accountText({ account: x.to }, x.to_id)}` : x.note ? `, to ${x.note}` : ''), value: x.sats }
              : x.kind === 'broker' ? { label: `${accountText(x)} shows ${n(x.qty)} ${x.qty > 0 ? 'more' : 'less'}`, note: 'No trade on record for it yet', value: x.sats }
                : { label: `${x.qty > 0 ? 'Added' : 'Took off'} ${n(x.qty)}`, note: `${accountText(x)}, a count correction`, value: x.sats }));
  }
  // Old stack readings used names as keys. Match a unique name across the change to account IDs.
  // If an old reading lost a duplicate name, only the total is safe to compare.
  function stackCounts(holding) {
    const counts = new Map(), accounts = ST.model?.accounts || [];
    if (!holding) return counts;
    if (!holding[2]) return null;
    let sum = 0;
    for (const [key, q] of Object.entries(holding[2])) {
      const named = accounts.filter((a) => a.name === key);
      const numbered = /^\d+$/.test(key);
      if (named.length > 1 || (numbered && named.length && String(named[0].id) !== key)) return null;
      const id = numbered ? key : named[0]?.id;
      const label = accountText({ account: numbered ? '' : key }, id);
      counts.set(label, (counts.get(label) || 0) + q);
      sum += q;
    }
    return Math.abs(sum - holding[0]) < 1e-7 ? counts : null;
  }
  // the live chart's rows: one per account a buy or sale happened in, [{account, qty, sats}] from two readings.
  // Legs both ways at once are a move between accounts.
  function dealItems(sym, q, sts, legs, day) {
    legs = (legs || []).filter((l) => Math.abs(l.qty) > 1e-9);
    if (!legs.length) return [{ label: tradeLabel(sym, q, day), value: sts }];
    const both = legs.some((l) => l.qty > 0) && legs.some((l) => l.qty < 0);
    return legs.map((l) => ({
      label: l.broker ? `${accountText(l) || 'The broker'} shows ${units(sym, l.qty)} ${l.qty > 0 ? 'more' : 'less'}`
        : both ? `${units(sym, l.qty)} moved ${l.qty > 0 ? 'in' : 'out'}` : tradeLabel(sym, l.qty),
      value: l.sats, note: l.broker ? 'No trade on record for it yet' : accountText(l) }));
  }
  // each holding's bitcoin per share moving, one total row with a row for each holding under it (one holding: one row).
  // o.btc is Bitcoin's move over the same time and o.kinds each symbol's kind: a company's figures changing comes out
  // first (figItem), so what is left of a company's move is Bitcoin's price against its debt, which is in dollars
  function perShareItem(parts, total, o = {}) {
    parts = parts.filter(([, v]) => Math.abs(v) >= 1).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
    const rest = total - parts.reduce((a, [, v]) => a + v, 0);
    if (Math.abs(rest) >= 10) parts.push(['Other', rest]);              // under 10 sats is rounding
    const cos = parts.filter(([sym]) => (o.kinds || {})[sym] === 'company'), named = parts.filter(([sym]) => sym !== 'Other');
    const up = o.btc > 0, moved = isNum(o.btc) && Math.abs(o.btc) >= 5e-5 && cos.length > 0;
    const label = moved && cos.length === named.length ? `Bitcoin ${up ? 'up' : 'down'} ${pct(Math.abs(o.btc), Math.abs(o.btc) < 0.01 ? 2 : 1)}` : 'Bitcoin per share';
    const note = moved ? `${cos.length === 1 ? cos[0][0] + '’s' : 'Company'} debt is in dollars, so it claims ${up ? 'fewer' : 'more'} bitcoin` : '';
    if (parts.length === 1) return { label: label === 'Bitcoin per share' && parts[0][0] !== 'Other' ? `${parts[0][0]} bitcoin per share` : label, note, value: parts[0][1] };
    return { label, note, value: total, kids: parts };
  }
  // calls you bought, moving with their stock: parts are [contract key, sats]
  const callsSum = (parts) => parts.reduce((a, [, v]) => a + v, 0);
  function callsItem(parts) {
    const g = {};
    for (const [s, v] of parts) g[holdName(s)] = (g[holdName(s)] || 0) + v;
    const kids = Object.entries(g).filter(([, v]) => Math.abs(v) >= 1).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
    if (!kids.length) return null;
    const note = 'Their delta moves with the stock';
    return kids.length === 1 ? { label: kids[0][0], note, value: kids[0][1] } : { label: 'Your calls', note, value: callsSum(parts), kids };
  }
  // a company's new figures (bitcoin._fig_parts), each part in your sats: the bitcoin it bought or sold, new shares
  // (dilution) or fewer, and what it owes ahead of its shares. The figures are public, so they show with amounts hidden.
  const figSum = (e) => e.bought + e.diluted + e.owed_sats;
  const bigN = (n) => (n >= 1e6 ? parseFloat((n / 1e6).toFixed(2)).toLocaleString('en-US') + 'M' : Math.round(n).toLocaleString('en-US'));
  function figItem(e) {
    const kids = [], info = e.info || {}, sp = Math.abs(e.shares_pct);
    const at = new Date(e.ts * 1000).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
    if (Math.abs(e.btc) >= 0.5) kids.push([`${e.btc > 0 ? 'Bought' : 'Sold'} ${Math.abs(e.btc).toLocaleString('en-US', { maximumFractionDigits: 2 })} BTC`, e.bought, info.held_as_of ? `Reported as of ${shortDate(info.held_as_of)}` : '']);
    if (e.shares) kids.push([e.shares > 0 ? `Dilution: ${bigN(e.shares)} new shares` : `${bigN(-e.shares)} fewer shares`, e.diluted,
      `${pct(sp, sp < 0.001 ? 3 : sp < 0.01 ? 2 : 1)} ${e.shares > 0 ? 'more' : 'fewer'} shares${info.shares_as_of ? ', as of ' + shortDate(info.shares_as_of) : ''}`]);
    if (Math.abs(e.usd) >= 1e6) kids.push([`Owes ${big$(Math.abs(e.usd))} ${e.usd > 0 ? 'more' : 'less'}`, e.owed_sats, 'Debt and preferred, less cash']);
    return { label: `${e.name}’s new figures`, note: `${e.symbol}${e.by === 'Basis' || e.by === 'Filing' ? ', calculated' : ''}, first seen ${at}`, value: figSum(e), kids, keep: true };
  }
  // the change over the range, split: buying and selling, and each company's or fund's bitcoin per share moving
  function movedStrip(el, parts, total) {
    const cells = [['Change', total, 'all of it']].concat(parts.filter(([, v]) => Math.abs(v) >= 1));
    fill(el, h('div', { class: 'mstrip btmovedstrip' }, cells.map(([label, v, note]) => mcell(label, ssats(v), v > 0 ? 'up' : v < 0 ? 'down' : '', note))));
  }
  function drawStackDaily(plot, legend, moved, nowRow, st, days, d) {
    const cut = days ? new Date(Date.now() - days * 864e5).toISOString().slice(0, 10) : '';
    const i0 = Math.max(0, st.dates.findIndex((x) => x >= cut));
    const dates = st.dates.slice(i0), sat = st.sats.slice(i0), tr = st.trades.slice(i0), ft = st.from_trades.slice(i0), fs = st.from_shares.slice(i0);
    const ev = st.events.filter((e) => e.date >= dates[0]);
    const byDay = {};
    for (const e of ev) (byDay[e.date] = byDay[e.date] || []).push(e);
    const chg = sat.map((v, i) => (i ? v - sat[i - 1] : 0));
    const syms = Object.keys(st.by).sort((a, b) => (st.by[b].at(-1) || 0) - (st.by[a].at(-1) || 0)), calls = syms.filter(optParts), held = syms.filter((s) => !optParts(s));
    fill(nowRow, h('span', { class: 'mono' }, sats(sat.at(-1)), tempStar(Object.fromEntries(calls.map((s) => [s, st.by[s].at(-1)])), sat.at(-1)), ' sats'),
      h('span', { class: tone(sat.at(-1) - sat[0]), text: ` ${ssats(sat.at(-1) - sat[0])} over the range` }));
    fill(legend, h('span', {}, mkKey(BTC_ORANGE), 'Your sats, at each day’s bitcoin per share'), h('span', {}, h('i', { class: 'dash' }), 'From buying and selling only'),
      h('span', {}, mkKey('var(--up)', true), 'A buy'), h('span', {}, mkKey('var(--down)', true), 'A sale'), h('span', {}, mkKey(SHARE_DRIFT, true), 'A share’s bitcoin moving'),
      (st.co_events || []).some((e) => e.date > dates[0]) ? h('span', {}, ringKey(BTC_ORANGE), 'A company’s new figures') : null);
    const marks = [];
    const onlyMoves = (e) => e.deals && e.deals.length && e.deals.every((x) => x.kind === 'move');
    dates.forEach((dt, i) => { for (const e of byDay[dt] || []) if (!onlyMoves(e)) marks.push({ i, v: sat[i], color: e.qty > 0 ? 'var(--up)' : 'var(--down)' }); });
    const kinds = Object.fromEntries((d.rows || []).map((r) => [r.symbol, r.kind])), coByDay = {};
    for (const e of st.co_events || []) (coByDay[e.date] = coByDay[e.date] || []).push(e);
    // a ring for a company's new figures, drawn first so a buy or sale that day sits inside it
    dates.forEach((dt, i) => { if (i && coByDay[dt]) marks.unshift({ i, v: sat[i], color: BTC_ORANGE, ring: true, r: (byDay[dt] || []).some((e) => !onlyMoves(e)) ? 8 : 5 }); });
    requestAnimationFrame(() => lineChart(plot, { dates, height: 300, label: 'Your sats each day',
      series: [{ name: 'Your sats', color: BTC_ORANGE, values: sat }, { name: 'Buying and selling only', color: 'var(--s-ref)', values: tr, dash: true }],
      marks, fmt: (v) => (CENSOR ? 'hidden' : sats(v) + ' sats'), yfmt: axisSatsStep,
      strip: { values: chg, colors: chg.map((v, i) => (Math.abs(ft[i]) >= Math.abs(fs[i]) && ft[i] ? (ft[i] > 0 ? 'var(--bar-up)' : 'var(--bar-down)') : SHARE_DRIFT)), height: 64, zero: true, fmt: stripSats },
      titleFmt: (dt) => stackTipDay(dt),
      tipBody: (i) => {
        const j = i0 + i, day = byDay[dates[i]] || [], fromEv = day.reduce((a, e) => a + e.sats, 0);
        const moved = day.flatMap(dealRows);
        if (Math.abs(ft[i] - fromEv) >= 10) moved.push({ label: 'Other buying and selling', value: ft[i] - fromEv });
        if (j) {
          const cos = coByDay[dates[i]] || [], coOf = (s) => cos.filter((e) => e.symbol === s).reduce((a, e) => a + figSum(e), 0);
          const bp = st.btc && st.btc[j] && st.btc[j - 1] ? st.btc[j] / st.btc[j - 1] - 1 : null;
          const drift = (s) => [s, st.by[s][j] - st.by[s][j - 1] - day.filter((e) => e.symbol === s).reduce((a, e) => a + e.sats, 0) - coOf(s)];
          const callMv = calls.map(drift);
          moved.push(perShareItem(held.map(drift), fs[i] - cos.reduce((a, e) => a + figSum(e), 0) - callsSum(callMv), { btc: bp, kinds }), callsItem(callMv));
          moved.push(...cos.map(figItem));
        }
        return stackTip({ total: sat[i], temp: !!(st.opt && st.opt[j]), change: j ? st.sats[j] - st.sats[j - 1] : null, since: 'that day', moved,
          by: syms.map((s) => [s, st.by[s][j]]), foot: [...(Math.abs(tr[i] - sat[i]) >= 1 ? [['Buying and selling only', sats(tr[i]), h('i', { class: 'stt-dash' })]] : [])] });
      } }));
    // what moved it over the range: buying and selling, and each holding's bitcoin per share
    const parts = [['Buying and selling', ft.slice(1).reduce((a, v) => a + v, 0), `${ev.length} change${ev.length === 1 ? '' : 's'} in holdings`]], callMv = {};
    for (const s of syms) {
      const by = st.by[s].slice(i0), traded = ev.filter((e) => e.symbol === s && e.date > dates[0]).reduce((a, e) => a + e.sats, 0);
      const co = (st.co_events || []).filter((e) => e.symbol === s && e.date > dates[0]), coV = co.reduce((a, e) => a + figSum(e), 0);
      const drift = (by.at(-1) - by[0]) - traded - coV;
      if (optParts(s)) { callMv[holdName(s)] = (callMv[holdName(s)] || 0) + drift; continue; }
      const r = (d.rows || []).find((x) => x.symbol === s);
      if (s !== 'BTC-USD' && Math.abs(drift) >= 1) parts.push([`${s} per share`, drift, !r ? 'sold since' : r.kind === 'company' ? 'Bitcoin’s price against its debt' : 'as the fund reports it']);
      if (co.length && Math.abs(coV) >= 1) parts.push([`${s} new figures`, coV, `${co.length} update${co.length === 1 ? '' : 's'}: bitcoin, shares, debt`]);
    }
    movedStrip(moved, parts.concat(Object.entries(callMv).map(([k, v]) => [k, v, 'their delta moving'])), sat.at(-1) - sat[0]);
  }
  function drawStackLive(plot, legend, moved, nowRow, pts, d) {
    // a reading every two pixels at most, so each can be hovered (what changed between kept readings adds up the same)
    const room = Math.max(120, Math.floor((plot.clientWidth || 1000) / 2));
    if (pts.length > room) { const k = Math.ceil(pts.length / room); pts = pts.filter((_, i) => i % k === 0 || i === pts.length - 1); }
    const x = pts.map((p) => p[0]), sat = pts.map((p) => p[1]);
    const isoDay = (t) => { const k = new Date(t * 1000); return new Date(k - k.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
    const coAt = (i) => (ST.stackCo || []).filter((e) => e.at > x[i - 1] && e.at <= x[i]);
    const t0 = x[0], t1 = x.at(-1), span = t1 - t0;
    const step = span <= 1.5 * 86400 ? 3 * 3600 : 86400, ticks = [];
    const fmtT = (t) => new Date(t * 1000).toLocaleString('en-US', step < 86400 ? { hour: 'numeric' } : { weekday: 'short' });
    for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step) ticks.push([t, fmtT(t)]);
    // a holding's count changing between two readings is a buy or a sale; the rest of a change is bitcoin per share moving
    const marks = [], trade = [0], drift = [0], deals = [[]];
    for (let i = 1; i < pts.length; i++) {
      let tq = 0, sq = 0;
      const a = pts[i - 1][3], b = pts[i][3], got = [];
      for (const s of new Set([...Object.keys(a), ...Object.keys(b)])) {
        const [qa, ba] = a[s] || [0, (b[s] || [0, 0])[1]], [qb, bb] = b[s] || [0, ba];
        tq += (qb - qa) * bb * 1e8;
        sq += qa * (bb - ba) * 1e8;
        if (Math.abs(qb - qa) > 1e-9 && Math.abs((qb - qa) * bb * 1e8) >= 1) {
          const wa = stackCounts(a[s]), wb = stackCounts(b[s]), legs = [];
          if (wa && wb) for (const key of new Set([...wa.keys(), ...wb.keys()])) {
            const dq = (wb.get(key) || 0) - (wa.get(key) || 0);
            if (Math.abs(dq) > 1e-9) legs.push({ account: key, qty: dq, sats: dq * bb * 1e8 });
          }
          got.push(...dealItems(s, qb - qa, (qb - qa) * bb * 1e8, legs, isoDay(x[i])));
        }
      }
      trade.push(tq); drift.push(sq); deals.push(got);
      if (coAt(i).length) marks.unshift({ i, v: sat[i], color: BTC_ORANGE, ring: true, r: Math.abs(tq) >= 1 ? 8 : 5 });
      if (Math.abs(tq) >= 1) marks.push({ i, v: sat[i], color: tq > 0 ? 'var(--up)' : 'var(--down)' });
    }
    fill(nowRow, h('span', { class: 'mono' }, sats(sat.at(-1)), pointStar(pts.at(-1)), ' sats'), h('span', { class: tone(sat.at(-1) - sat[0]), text: ` ${ssats(sat.at(-1) - sat[0])} over the range` }),
      h('span', { class: 'faint', text: ` · live, a reading every few minutes` }));
    fill(legend, h('span', {}, mkKey(BTC_ORANGE), 'Your sats'),
      h('span', {}, mkKey('var(--up)', true), 'A buy'), h('span', {}, mkKey('var(--down)', true), 'A sale'),
      marks.some((m) => m.ring) ? h('span', {}, ringKey(BTC_ORANGE), 'A company’s new figures') : null);
    const when = (t) => new Date(t * 1000).toLocaleString('en-US', { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
    const kinds = Object.fromEntries((d.rows || []).map((r) => [r.symbol, r.kind]));
    requestAnimationFrame(() => lineChart(plot, { dates: x.map((t) => new Date(t * 1000).toISOString().slice(0, 10)), x, xdomain: [t0, t1], xticks: ticks, height: 300,
      label: 'Your sats, a reading every few minutes', series: [{ name: 'Your sats', color: BTC_ORANGE, values: sat }], marks,
      fmt: (v) => (CENSOR ? 'hidden' : sats(v) + ' sats'), yfmt: axisSatsStep,
      strip: { values: sat.map((v, i) => (i ? v - sat[i - 1] : 0)), colors: trade.map((v, i) => (Math.abs(v) >= Math.abs(drift[i]) && v ? (v > 0 ? 'var(--bar-up)' : 'var(--bar-down)') : SHARE_DRIFT)), height: 56, zero: true, fmt: stripSats },
      titleFmt: (_, i) => when(x[i]),
      tipBody: (i) => {
        const moved = deals[i].slice(), fromEv = moved.reduce((a, m) => a + m.value, 0);
        if (Math.abs(trade[i] - fromEv) >= 1) moved.push({ label: 'Other buying and selling', value: trade[i] - fromEv });
        if (i) {
          const a = pts[i - 1][3], b = pts[i][3], cos = coAt(i);
          const coOf = (s) => cos.filter((e) => e.symbol === s).reduce((v, e) => v + figSum(e), 0);
          const bp = isNum(pts[i][2]) && pts[i - 1][2] ? pts[i][2] / pts[i - 1][2] - 1 : null;
          const both = Object.keys(a).filter((s) => b[s]).map((s) => [s, a[s][0] * (b[s][1] - a[s][1]) * 1e8 - coOf(s)]), callMv = both.filter(([s]) => optParts(s));
          moved.push(perShareItem(both.filter(([s]) => !optParts(s)), drift[i] - cos.reduce((v, e) => v + figSum(e), 0) - callsSum(callMv), { btc: bp, kinds }), callsItem(callMv));
          moved.push(...cos.map(figItem));
        }
        return stackTip({ total: sat[i], temp: !!pts[i][4], change: i ? sat[i] - sat[i - 1] : null, since: 'since the reading before', moved,
          by: Object.entries(pts[i][3]).map(([s, [q, b]]) => [s, q * b * 1e8]),
          foot: isNum(pts[i][2]) ? [['Bitcoin', price(pts[i][2], 0)]] : [] });
      } }));
    const parts = [['Buying and selling', trade.reduce((a, v) => a + v, 0), 'between readings']];
    const callMv = {};
    for (const s of new Set(pts.flatMap((p) => Object.keys(p[3]).filter(optParts)))) {
      for (let i = 1; i < pts.length; i++) { const a = pts[i - 1][3][s], b = pts[i][3][s]; if (a && b) callMv[holdName(s)] = (callMv[holdName(s)] || 0) + a[0] * (b[1] - a[1]) * 1e8; }
    }
    for (const s of new Set(pts.flatMap((p) => Object.keys(p[3])))) {       // sold since too, so the parts add up
      if (s === 'BTC-USD' || optParts(s)) continue;
      const co = (ST.stackCo || []).filter((e) => e.symbol === s && e.at > x[0] && e.at <= x.at(-1)), coV = co.reduce((a, e) => a + figSum(e), 0);
      let dr = -coV;
      for (let i = 1; i < pts.length; i++) { const a = pts[i - 1][3][s], b = pts[i][3][s]; if (a && b) dr += a[0] * (b[1] - a[1]) * 1e8; }
      const r = (d.rows || []).find((y) => y.symbol === s);
      if (Math.abs(dr) >= 1) parts.push([`${s} per share`, dr, !r ? 'sold since' : r.kind === 'company' ? 'Bitcoin’s price against its debt' : 'as the fund reports it']);
      if (co.length && Math.abs(coV) >= 1) parts.push([`${s} new figures`, coV, `${co.length} update${co.length === 1 ? '' : 's'}: bitcoin, shares, debt`]);
    }
    movedStrip(moved, parts.concat(Object.entries(callMv).map(([k, v]) => [k, v, 'their delta moving'])), sat.at(-1) - sat[0]);
  }

  // where a holding's bitcoin per share comes from: the issuer's or company's own figure (Verified) or Basis's
  function satSource(r) {
    const s = r.source || {};
    const at = (t) => { const x = new Date(t * 1000); return x.toDateString() === new Date().toDateString() ? x.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }) : shortDate(x.toISOString().slice(0, 10)); };
    if (r.kind === 'coin') return r.verified ? 'The coins your broker reports' : 'Entered by hand';
    if (s.by === 'Strategy') return `Strategy’s live figures${s.as_of ? ', ' + at(s.as_of) : ''}`;
    if (s.by === 'iShares') return `iShares, ${s.what === 'creation basket' ? 'creation basket' : 'NAV'}${s.as_of_date ? ' ' + shortDate(s.as_of_date) : ''}`;
    if (s.by === 'Twenty One') return `Twenty One’s figures: bitcoin ${shortDate(s.held_as_of)}, shares ${shortDate(s.shares_as_of)}`;
    if (r.kind === 'fund') return 'Measured from its price against Bitcoin’s';
    return s.what ? s.what.charAt(0).toUpperCase() + s.what.slice(1) : 'Calculated by Basis';
  }
  const satTag = (r) => (r.verified ? h('span', { class: 'tag good', text: 'Verified' }) : r.verified === false ? h('span', { class: 'tag est', text: 'Calculated' }) : h('span', { class: 'tag', text: 'Entered' }));

  // options you bought on bitcoin funds and companies (bitcoin.option_sats), contract by contract: the temporary sats
  // in your total, each until it expires
  const cnt = (v) => (isNum(v) ? Math.round(v).toLocaleString('en-US') : '-');      // a count, never hidden
  function btcOptsCard(d) {
    const o = d.opt, word = optWord(d);
    const name = (r) => `${r.underlying}\u00a0$${+r.strike}\u00a0${r.right === 'C' ? 'call' : 'put'}`;
    const cols = [
      { label: 'Contract', get: (r) => h('div', {}, h('div', { class: 'nw' }, h('span', { class: 'sym', text: name(r) })), fsub(`${longDate(r.expiry)}, ${cnt(r.days)}\u00a0day${r.days === 1 ? '' : 's'}${accountList(r) ? ` in ${accountList(r)}` : ''}`)) },
      { label: 'Contracts', r: true, m: true, sort: (r) => r.qty, get: (r) => qty(r.qty) },
      { label: 'Delta', r: true, sort: (r) => r.delta, get: (r) => h('div', {}, h('div', { text: r.delta.toFixed(2) }), fsub(isNum(r.iv) ? `${pct(r.iv, 0)} vol` : 'vol assumed')) },
      { label: 'Sats now', r: true, sort: (r) => r.sats, get: (r) => h('div', {}, h('div', { text: sats(r.sats) }), fsub(pct(r.sats / (d.total || 1), 1) + ' of stack')) },
      { label: 'Up to', r: true, m: true, sort: (r) => r.full || 0, get: (r) => (isNum(r.full) ? sats(r.full) : '-') },
      { label: 'Sells for', r: true, m: true, sort: (r) => r.value, get: (r) => r.quoted && !r.stale ? money(r.value, 0) : optionNote(r) }];
    const until = o.by_expiry.map((b) => `${b.symbols.join(' and ')} ${word} until ${longDate(b.expiry)}`).join('; ');
    return card(`Sats through ${word}`,
      o.rows.some((r) => r.stale || !r.quoted) ? fsub('Some quotes are old or missing. Sats for those contracts use the last price or cost.') : null,
      h('div', { class: 'kv' }, h('span', {}, h('b', { style: 'font-weight:500;color:var(--text)', text: 'Now' }), h('em', { class: 'kvsub', text: `${pct(o.sats / (d.total || 1), 0)} of your stack` })), h('span', { text: `${sats(o.sats)} sats` })),
      h('div', { class: 'kv' }, h('span', {}, h('b', { style: 'font-weight:500;color:var(--text)', text: 'Up to' }), h('em', { class: 'kvsub', text: `if every call ends in the money` })), h('span', { text: `${sats(o.full)} sats` })),
      table(cols, o.rows),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:10px 0 0', text: `In your total, and temporary: ${until}. Sats now is the bitcoin in each contract’s 100 shares times its delta, how much it moves with the stock today (from the volatility its own price implies). Up to is all 100 shares’ bitcoin, what a call that ends in the money comes to. Calls you sold are not taken off.` }));
  }
  function satsTable(d) {
    const share = (r) => r.sats / (d.total || 1);
    const kind = (r) => (r.kind === 'opt' ? `until ${r.exps.map(longDate).join(' and ')}` : r.kind === 'coin' ? `coins, ${accountList(r, ', ')}` : `${r.kind === 'fund' ? 'spot fund' : 'treasury company'}, ${cnt(r.bps * 1e8)} sats a share`);
    const cols = [
      { label: 'Holding', get: (r) => h('div', { class: 'btcsrc' }, h('div', { class: 'nw' }, h('span', { class: 'sym', text: r.symbol === 'BTC-USD' ? 'Bitcoin' : r.symbol }), r.kind === 'opt' ? h('span', { class: 'tag', text: 'Temporary' }) : satTag(r), r.warn ? h('span', { class: 'tag bad', title: CENSOR ? null : r.warn, text: 'Share count differs' }) : null), fsub(kind(r))) },
      { label: 'Sats', r: true, sort: (r) => r.sats, get: (r) => h('div', {}, h('div', { text: sats(r.sats) }),
        h('div', { class: 'satbar' }, h('i', { style: `width:${Math.max(2, share(r) * 100).toFixed(1)}%` })), fsub(pct(share(r), 1))) },
      { label: 'Shares', r: true, m: true, sort: (r) => r.qty, get: (r) => (r.kind === 'coin' || r.kind === 'opt' ? h('div', {}, h('div', { text: qty(r.qty) }), fsub(r.kind === 'opt' ? `contract${r.qty === 1 ? '' : 's'}` : 'coins')) : qty(r.qty)) },
      { label: 'Price', r: true, sort: (r) => r.price, get: (r) => (r.kind === 'opt' ? '-' : h('div', {}, h('div', { text: price(r.price, r.kind === 'coin' ? 0 : 2) }),
        r.est ? h('div', { class: 'faint', style: 'font-size:12px', title: estWhy(r) }, 'est. open ', h('span', { class: tone(r.est.pct), text: spct(r.est.pct, 1) })) : null)) },
      { label: 'Worth', r: true, sort: (r) => r.btc_value, get: (r) => h('span', { text: money(r.btc_value, 0) }) },
      { label: 'Paid a bitcoin', r: true, m: true, sort: (r) => r.paid, get: (r) => (isNum(r.paid) ? h('div', {}, h('div', { text: money(r.paid, 0) }), fsub(`${spct(d.btc / r.paid - 1, 0)} now`)) : '-') },
      { label: 'mNAV', r: true, m: true, get: (r) => (isNum(r.mnav) ? h('div', {}, h('div', { text: `${r.mnav.toFixed(2)}x` }),
        isNum(r.premium) ? fsub(`${spct(r.premium, 0)} vs its bitcoin`) : null) : '-') },
    ];
    const out = (d.left_out || []).concat(d.also || []);
    const srcs = d.rows.filter((r) => r.kind !== 'coin' || r.verified !== true);
    const est = d.rows.some((r) => r.est);
    const more = (title, ...kids) => h('details', { class: 'btmore' }, h('summary', { text: title }), ...kids);
    const closed = ((ST.model || {}).sync || {}).session === 'closed';
    return [est ? h('p', { class: 'note btestnote', text: closed ? 'Market closed: fund and company prices are estimates for the next open, following Bitcoin’s live price until they trade again.'
      : 'Prices marked est. have not traded in the last half hour: they are estimates for the next open, following Bitcoin’s live price until they trade again.' }) : null,
      table(cols, d.rows.concat(callRows(d)), { id: 'btc-rows' }),
      ...d.rows.filter((r) => r.note).map((r) => h('p', { class: 'note', text: `${r.symbol}: ${r.warn ? r.warn + ' ' : ''}${r.note}` })),
      srcs.length ? more('Where each figure comes from', srcs.map((r) => h('div', { class: 'row' },
        h('div', { class: 'l' }, h('span', { class: 'sym', text: r.symbol === 'BTC-USD' ? 'Bitcoin' : r.symbol }), fsub(satSource(r) + (r.kind === 'company' && r.how ? `: ${r.how}` : '')))))) : null,
      out.length ? more(`Not counted (${out.length})`, out.map((r) => h('div', { class: 'row' },
        h('div', { class: 'l' }, h('span', { class: 'sym', text: r.option ? `${r.symbol}\u00a0$${+r.strike}\u00a0${r.right === 'C' ? 'call' : 'put'}` : r.symbol }),
          fsub(r.option ? `You bought ${qty(r.qty)}, ${longDate(r.expiry)}. ${r.why}` : r.why || `Holds ${r.btc.toLocaleString('en-US')} bitcoin, ${pct(r.share, 2)} of its value: a company that holds some, not a bitcoin company`)),
        h('div', { class: 'r' }, isNum(r.sats) ? h('span', { class: 'faint', text: `${sats(r.sats)} sats` }) : null)))) : null,
      more('Ways to add bitcoin: what a whole bitcoin costs each way', waysTable(d),
        h('p', { class: 'note', text: 'Bitcoin trades all week; funds and companies only while the market is open, so their price against Bitcoin’s shows only then for funds. Not advice.' }))];
  }

  const estWhy = (r) => (r.est.close
    ? `Estimated for the next open. A spot fund trades at what its bitcoin is worth: its close at ${price(r.est.close)}, moved by Bitcoin since. Last trade ${price(r.est.last)}.`
    : `Estimated for the next open: its last trade at ${price(r.est.last)}, moved by ${estFrom(r.est)} since, the way it has moved with them over the last year${estDiv(r.est)}.`);

  // how far Bitcoin can fall before a margin call, by each reading
  function btcMargin(d) {
    const mg = d.margin, many = mg.accounts > 1;
    const row = (label, x) => h('div', { class: 'row' }, h('div', { class: 'l' }, h('div', { text: label })),
      h('div', { class: 'r' }, h('div', { class: 'mono', text: isNum(x.drop) ? spct(-x.drop, 0) : 'No breach in this scenario' }), isNum(x.drop) ? fsub(`Bitcoin at ${price(x.btc, 0)}${many ? `, ${accountText(x)}` : ''}`) : null));
    const flags = [
      ...(mg.odd || []).map((o) => `${accountText(o)} reads ${money(o.short, 0)} under its requirement, but it has no loan and its cash and shares cover what it sold, so it isn’t a margin call. The requirement may be counted too high.`),
      mg.options.length ? `Options on these are left out: ${mg.options.map((o) => `${qty(o.n)} contract${o.n === 1 ? '' : 's'}${many ? ` in ${accountText(o)}` : ''}`).join(', ')}.` : null,
      mg.unknown.length ? `Maintenance rate not entered, so Basis’s estimate is used: ${mg.unknown.map((s) => (s === 'BTC-USD' ? 'Bitcoin' : s)).join(', ')}.` : null,
      mg.assumed.length ? `Under 20 weeks of prices, so a beta of 1.5 is assumed: ${mg.assumed.join(', ')}.` : null].filter(Boolean);
    return card('Margin-call distance',
      h('div', { class: 'rows' }, row('Stress estimate', mg.stress), row('With each company’s own beta', mg.call)),
      flags.length ? h('p', { class: 'dim btwhy', text: flags.join(' ') }) : null,
      h('p', { class: 'faint btwhy', text: 'Bitcoin alone falling, everything else held still. The stress estimate has every company fall at least twice as hard as Bitcoin. When Bitcoin fell 10% or more, across four companies, it covered what the company lost in 88% of five-day falls and 76% of twenty-day falls; the company’s own beta covered 38% and 39%. The stress estimate’s worst miss was 33 percentage points. The companies often fell together, so these are fewer separate tests than they look, and they check a company’s loss, not a margin call.' }));
  }

  function waysTable(d) {
    const callsOf = Object.fromEntries((d.calls || []).filter((c) => c.expiries).map((c) => [c.symbol, c]));
    const note = (w) => {
      if (w.kind === 'coin') return 'Held as coins: no fund fee, no margin, no options';
      const c = callsOf[w.symbol];
      const wk = c ? c.expiries.filter((x) => x <= new Date(Date.parse(ST.model.today) + 7 * 864e5).toISOString().slice(0, 10)).length : 0;
      return [w.kind === 'fund' ? 'spot fund' : 'treasury company', wk >= 4 ? `options expire ${wk} days this week` : null, w.held ? null : 'not held'].filter(Boolean).join(', ');
    };
    const cols = [
      { label: 'Way', get: (w) => h('div', {}, h('span', { class: 'sym', text: w.symbol === 'BTC-USD' ? 'Coins' : w.symbol }), fsub(note(w))) },
      { label: 'A bitcoin costs', r: true, sort: (w) => w.per_btc, get: (w) => price(w.per_btc, 0) },
      { label: 'vs Bitcoin', r: true, sort: (w) => w.vs_spot, get: (w) => (isNum(w.vs_spot) ? h('span', { class: w.vs_spot < -0.005 ? 'up' : w.vs_spot > 0.005 ? 'down' : '', text: spct(w.vs_spot, 1) }) : '-') },
      { label: 'mNAV', r: true, m: true, get: (w) => (isNum(w.mnav) ? `${w.mnav.toFixed(2)}x` : '-') },
      { label: 'Maint.', r: true, get: (w) => (isNum(w.maint) ? pct(w.maint, 0) : '-') },
      { label: 'Sats per $1 of maint.', r: true, m: true, sort: (w) => w.sats_per_maint, get: (w) => (isNum(w.sats_per_maint) ? cnt(w.sats_per_maint) : '-') },
    ];
    return h('div', { 'data-public': '' }, table(cols, d.wrappers, { id: 'btc-ways' }));
  }

  function btcIncome(d) {
    const inc = d.income, T = 'Option income on your bitcoin';
    if (inc.error) return card(T, h('div', { class: 'alert bad', text: inc.error }));
    const t = inc.total;
    if (!t.rows && !inc.open.length) return card(T, h('p', { class: 'dim', style: 'margin:0', text: 'Calls and puts you sell on bitcoin funds and companies show here once one closes: what each kept, in dollars and in sats.' }));
    const strip = h('div', { class: 'mstrip btstrip' },
      mcell('Last 12 months', smoney(t.ttm, 0), tone(t.ttm), isNum(inc.share_ttm) ? `${pct(inc.share_ttm, 0)} of your option income` : ''),
      mcell('All time', smoney(t.pnl, 0), tone(t.pnl), inc.since ? `${qty(t.n)} contracts since ${monYr(inc.since)}` : ''),
      mcell('In sats', sats(t.sats), '', 'at each day’s close'));
    const chart = h('div', { class: 'chart' });
    const cols = [
      { label: 'Stock', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(`${shortDate(r.first)} to ${shortDate(r.last)}`)) },
      { label: 'Contracts', r: true, m: true, sort: (r) => r.n, get: (r) => qty(r.n) },
      { label: 'Kept', r: true, sort: (r) => r.pnl, get: (r) => h('span', { class: tone(r.pnl), text: smoney(r.pnl, 0) }) },
      { label: 'In sats', r: true, m: true, sort: (r) => r.sats, get: (r) => sats(r.sats) },
      { label: 'Kept a profit', r: true, m: true, get: (r) => pct(r.win_rate, 0) },
    ];
    const openRows = inc.open.length ? h('div', { class: 'rows' }, inc.open.map((o) => h('div', { class: 'row' },
      h('div', { class: 'l' }, h('div', {}, h('span', { class: 'sym', text: o.symbol }), ` ${price(o.strike)} ${o.right === 'C' ? 'call' : 'put'}${o.qty > 1 ? ` x${qty(o.qty)}` : ''}`), fsub(`open${accountText(o) ? ' in ' + accountText(o) : ''}, expires ${shortDate(o.expiry)}`)),
      h('div', { class: 'r' }, h('div', { text: money(o.received, 0) + ' in' }), fsub(pricedOption(o) ? `${smoney(o.pnl, 0)} at today’s quotes` : optionNote(o)))))) : null;
    const el = card(T, strip, chart, openRows,
      h('details', { class: 'btmore' }, h('summary', { text: 'By stock' }), table(cols, inc.by_symbol, { id: 'btc-inc' }),
        h('p', { class: 'note', text: `In your Options totals too: this is their bitcoin part. Calls kept ${smoney(t.calls, 0)}, puts ${smoney(t.puts, 0)}.` + (inc.bought.n ? ` ${qty(inc.bought.n)} bought ${inc.bought.n === 1 ? 'option' : 'options'} on these (${smoney(inc.bought.pnl, 0)}) are trades, left out.` : '') })));
    const ms = inc.months.slice(-18);
    if (ms.length) requestAnimationFrame(() => barChart(chart, { months: ms.map((r) => r.month), values: ms.map((r) => r.pnl), colorFn: (v) => (v >= 0 ? 'var(--up)' : 'var(--down)'), fmt: smoney, toneTip: true, name: 'Kept', height: 150 }));
    else fill(chart, h('p', { class: 'dim', text: 'None closed yet.' }));
    return el;
  }

  // covered calls on the bitcoin held in shares, compact: a ladder per fund, every strike near the price on demand
  function btcCalls(d) {
    const ok = d.calls.filter((c) => !c.error), bad = d.calls.filter((c) => c.error);
    const RISK = (n, i) => (n === 1 ? 'Pick' : i === 0 ? 'Safest' : i === n - 1 ? 'Riskiest' : `Step ${i + 1}`);
    const blocks = ok.map((c) => {
      const n = c.picks.length;
      const rows = c.picks.map((x, i) => h('div', { class: 'cleg' },
        h('div', {}, h('span', { class: 'tag ' + (i === 0 ? 'good' : i === n - 1 && n > 1 ? 'bad' : ''), text: RISK(n, i) }), x.n > 1 ? h('span', { class: 'faint', text: ` ×${qty(x.n)}` }) : null),
        h('div', { class: 'r' }, h('b', { class: 'mono', text: price(x.strike, 2) }), fsub(isNum(x.btc_at) ? `Bitcoin ${price(x.btc_at, 0)}` : `${spct(x.away, 1)} away`)),
        h('div', { class: 'r' }, h('span', { class: 'mono', text: x.sell ? price(x.sell.start, 2) : price(x.premium, 2) }), fsub(`Delta ${x.delta.toFixed(2)}${x.vol_est ? ', est. volatility' : ''}`)),
        x.loss > 0 ? h('p', { class: 'note', style: 'grid-column:1 / -1;margin:2px 0 0', text: `Loss if assigned at this premium: ${money(x.loss, 0)}` }) : null));
      const when = `${dayOf(c.expiry).slice(0, 3)} ${shortDate(c.expiry)}${c.same_day ? ', today' : ''}`;
      const note = [c.from_btc ? `Market closed: ${c.symbol} figured at Bitcoin now (${price(c.price, 2)}), premiums from the last close.` : null,
        c.stale ? 'Old quotes: these are not live prices, so today’s alert waits for new ones.' : null,
        c.basis_floor ? `Strikes at or over your ${money(c.basis_floor, 2)} cost.` : null,
        c.daily && d.btc_calls_alert ? 'Sent each trading morning at 9:45 (Eastern).' : null].filter(Boolean).join(' ');
      const every = h('details', { class: 'btmore' }, h('summary', { text: 'Every strike near the price' }),
        table([
          { label: 'Strike', r: true, get: (x) => price(x.strike, 2) },
          { label: 'Bid / ask', r: true, get: (x) => `${price(x.bid, 2)} / ${price(x.ask, 2)}` },
          { label: 'Delta', r: true, get: (x) => (isNum(x.delta) ? x.delta.toFixed(2) + (x.vol_est ? ' est.' : '') : '-') },
          { label: 'Bitcoin at', r: true, m: true, get: (x) => (isNum(x.btc_at) ? price(x.btc_at, 0) : '-') },
          { label: 'Worth it', r: true, get: (x) => (x.worth ? 'yes' : 'no') },
        ], c.chain, { id: 'btc-chain-' + c.symbol + c.account_id, sort: false }));
      return h('div', { class: 'btccall' },
        h('div', { class: 'chead' }, h('b', { text: c.symbol + (accountText(c) ? ` in ${accountText(c)}` : '') }), h('span', { class: 'faint', text: `${when}, ${qty(c.contracts)} ${c.contracts === 1 ? 'lot' : 'lots'} free` })),
        h('div', { class: 'cleg chdr' }, h('span', { text: 'Ladder' }), h('span', { class: 'r', text: 'Strike' }), h('span', { class: 'r', text: 'Sell at' })),
        ...rows, note ? h('p', { class: 'note', text: note }) : null, every);
    });
    return h('div', { class: 'card' }, ht('Covered calls on your bitcoin'), ...blocks,
      bad.length ? h('div', { class: 'btcout' }, bad.map((c) => h('p', { class: 'note', text: `${c.symbol}${accountText(c) ? ` in ${accountText(c)}` : ''}: ${c.error}` }))) : null,
      ok.length ? null : h('p', { class: 'dim', style: 'margin:0', text: 'Nothing to sell right now.' }),
      h('div', { class: 'cardfoot' }, h('a', { class: 'btn small', href: '/options', text: 'This week’s options menu' })));
  }

  async function stockList(body) {
    const d = await api('/api/stocks').catch((e) => ({ error: e.message }));
    if (ST.page !== 'stock' || !body.isConnected || stockSym()) return;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    const f = ST.stockFilter || 'all';
    const rows = d.rows.filter((r) => f === 'all' || r.source === f);
    const chips = h('div', { class: 'chips' }, [['all', 'All'], ['held', 'Held'], ['watch', 'Watch list'], ['recent', 'Looked up']]
      .filter(([k]) => k === 'all' || d.rows.some((r) => r.source === k))
      .map(([k, t]) => h('button', { class: 'chip' + (f === k ? ' on' : ''), text: t, onclick: () => { ST.stockFilter = k; render(); } })));
    const grades = ['A', 'B', 'C', 'D', 'F'].map((g) => [g, d.rows.filter((r) => r.grade === g).length]);
    const two = (a, b, cls) => h('div', {}, h('div', { class: 'mono ' + (cls || ''), text: a }), b ? h('div', { class: 'faint', style: 'font-size:12px', text: b }) : null);
    fill(body,
      d.waiting.length ? h('div', { class: 'alert', style: 'margin-bottom:14px', text: `Fetching ${d.waiting.length} more from Yahoo in the background (${d.rows.length} done). This page fills in as they arrive.` }) : null,
      h('div', { class: 'card' },
        h('div', { class: 'panel-head ahead' }, ht('Your stocks, graded', 'Graded stocks'), chips),
        h('div', { class: 'gcount' }, grades.map(([g, n]) => h('span', {}, h('b', { class: 'g-' + g, text: g }), ` ${n}`))),
        rows.length ? table([
          { label: 'Stock', sort: (r) => r.symbol, get: (r) => h('div', {}, h('div', {}, h('b', { text: r.symbol }), r.source !== 'held' ? h('span', { class: 'tag', style: 'margin-left:8px', text: SRC[r.source] }) : null), h('div', { class: 'faint ell', style: 'font-size:12px', text: r.name })) },
          { label: 'Grade', sort: (r) => r.gpa, get: (r) => h('div', {}, h('span', { class: 'letter s g-' + (r.grade || ''), style: 'font-size:20px', text: r.grade || '-' }), isNum(r.gpa) ? h('span', { class: 'faint', style: 'font-size:12px;margin-left:6px', text: r.gpa.toFixed(1) }) : null,
            h('div', { class: 'faint', style: 'font-size:12px', text: r.grade ? `${r.checks} of ${r.checks_of} checks` : `Thin evidence, ${r.checks} of ${r.checks_of} checks` })) },
          { label: 'Price', r: true, m: true, get: (r) => price(r.price) },
          { label: 'Doom-era value', r: true, sort: (r) => r.vs_doom, get: (r) => two(price(r.doom_value), isNum(r.vs_doom) ? (r.vs_doom <= 0 ? `${pct(-r.vs_doom, 0)} under it` : `${pct(r.vs_doom, 0)} over`) : '', isNum(r.vs_doom) && r.vs_doom <= 0 ? 'up' : '') },
          { label: 'Euphoria target', r: true, sort: (r) => r.upside, get: (r) => two(price(r.target), isNum(r.upside) ? `${spct(r.upside, 0)} to it` : '') },
          { label: 'Forward P/E', r: true, m: true, get: (r) => mult(r.fpe) },
          { label: 'vs VOO / yr', r: true, m: true, get: (r) => h('span', { class: tone(r.vs_voo), text: spct(r.vs_voo, 1) }) },
          { label: 'vs M2 / yr', r: true, m: true, get: (r) => h('span', { class: tone(r.vs_m2), text: spct(r.vs_m2, 1) }) },
          { label: 'From its high', r: true, m: true, get: (r) => pct(r.from_ath, 0) },
          { label: 'Your value', r: true, m: true, sort: (r) => (r.position ? r.position.value : null), get: (r) => (r.position ? money(r.position.value, 0) : '') },
        ].filter(Boolean), rows, { onRow: (r) => go('/stock?s=' + encodeURIComponent(r.symbol)), id: 'stock:list', limit: 60, what: 'stocks' })
          : h('p', { class: 'dim', text: d.waiting.length ? 'The first ones are on their way.' : 'Nothing here yet. Look up any ticker above.' }),
        h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: 'Return vs VOO and vs M2 are per year over the last 3 years, or since a stock listed. Thin evidence means fewer than 5 of the 10 checks have the data, so there is no letter. Click a row for the full analysis.' })));
    if (d.waiting.length || d.loading) setTimeout(() => { if (ST.page === 'stock' && !stockSym() && body.isConnected && sheet.hidden) stockList(body); }, 8000);
  }

  // where the price sits between its doom-era value and its euphoria target (log scale)
  function stockRange(d) {
    const r = d.range || {}, p = d.price, an = d.analysts || {};
    const dms = r.doom_methods || [], tms = r.target_methods || [];
    if (!dms.length && !tms.length) return h('p', { class: 'dim', text: 'Not enough history in eras of doom and euphoria for this one yet.' });
    const marks = [['Now', p, 'now'], ['Doom-era value', r.doom_value, 'doom'], ['Euphoria target', r.target, 'eu'], ['This era’s low so far', r.era_low, 'tick'], ['Recent high', r.recent_high, 'tick'],
      ['Last euphoria high', r.last_euphoria_high && r.last_euphoria_high.value, 'tick'], ['Analysts’ target', an.target, 'tick']].filter((x) => isNum(x[1]) && x[1] > 0);
    const vals = marks.map((x) => x[1]), lo = Math.log(Math.min(...vals) / 1.12), hi = Math.log(Math.max(...vals) * 1.12);
    const at = (v) => ((Math.log(v) - lo) / (hi - lo)) * 100;
    const bar = h('div', { class: 'srange' }, h('div', { class: 'strack' }));
    if (isNum(r.doom_value) && isNum(r.target)) {
      const zone = h('div', { class: 'szone' });
      zone.style.left = at(r.doom_value) + '%'; zone.style.width = Math.max(0.5, at(r.target) - at(r.doom_value)) + '%';
      bar.append(zone);
    }
    for (const [label, v, cls] of marks) {
      const x = at(v), m = h('div', { class: 'smark ' + cls + (x < 12 ? ' l' : x > 88 ? ' r' : ''), title: `${label}: ${price(v)}` }, cls === 'now' ? h('span', { text: `Now ${price(v)}` }) : null);
      m.style.left = x + '%';
      bar.append(m);
    }
    const ratio = isNum(r.upside) && isNum(r.downside) && r.downside < 0 ? r.upside / -r.downside : null;
    const eras = (n) => `${n} past era${n === 1 ? '' : 's'} of doom`;
    const where = (eu, n) => (eu ? `at its highs in ${n} euphoria cycle${n === 1 ? '' : 's'}` : `at ${n} doom-era low${n === 1 ? '' : 's'}`);
    const how = { fall: (m) => `Its recent high of ${price(m.base)} less its median fall of ${pct(-m.median, 0)} in ${eras(m.n)}`,
      over: (m) => `Its recent high of ${price(m.base)} moved by its median euphoria peak of ${spct(m.median, 0)} against its high before each era (${eras(m.n)})`,
      pe: (m, eu) => `Its median P/E of ${mult(m.median)} ${where(eu, m.n)}, times its earnings now of ${price(m.base)} a share`,
      ps: (m, eu) => `Its median price/sales of ${mult(m.median)} ${where(eu, m.n)}, times its sales now of ${price(m.base)} a share` };
    const NEED = { fall: 3, over: 3, pe: 2, ps: 2 };
    const method = (m, eu) => h('div', { class: 'kv' }, h('span', { class: 'dim', style: 'font-size:13px' }, how[m.how](m, eu),
      h('div', { class: 'faint', style: 'font-size:12px', text: `${m.n > 1 ? `Lowest to highest ${price(m.low)} to ${price(m.high)}. ` : ''}${m.n} reading${m.n === 1 ? '' : 's'}${m.ok ? '' : `, too few to count (it takes ${NEED[m.how]})`}` })), h('span', { class: m.ok ? '' : 'faint', text: price(m.value) }));
    const methods = (title, list, eu, v) => (list.length ? h('div', { class: 'smeth' }, h('div', { class: 'label', text: title }), list.map((m) => method(m, eu)),
      isNum(v) ? null : h('div', { class: 'faint', style: 'font-size:12px', text: 'Too few past eras for a value, so it is not graded.' })) : null);
    const lagged = [...dms, ...tms].some((m) => m.how === 'pe' || m.how === 'ps');
    return h('div', {},
      h('div', { class: 'srow' },
        h('div', {}, h('div', { class: 'label', text: 'Doom-era value' }), h('div', { class: 'mid', style: 'color:var(--s-doom)', text: price(r.doom_value) }),
          h('div', { class: 'small dim', text: isNum(r.vs_doom) ? (r.vs_doom <= 0 ? `Price is ${pct(-r.vs_doom, 1)} under it` : `${pct(-r.downside, 1)} down to it`) : '' }),
          isNum(r.era_low) ? h('div', { class: 'small dim', text: `This era’s low so far, ${price(r.era_low)}, is already under it (shown, not graded)` }) : null),
        h('div', { style: 'text-align:right' }, h('div', { class: 'label', text: 'Euphoria target' }), h('div', { class: 'mid', style: 'color:var(--s-euph)', text: price(r.target) }),
          h('div', { class: 'small dim', text: isNum(r.upside) ? (r.upside >= 0 ? `${spct(r.upside, 1)} up to it` : `Price is ${pct(-r.upside, 1)} over it`) : '' }))),
      bar,
      h('div', { class: 'legend', style: 'margin-top:26px' }, marks.filter((x) => x[2] === 'tick').map(([label, v]) => h('span', {}, h('i', { class: 'box tickkey' }), `${label} ${price(v)}`))),
      isNum(ratio) ? h('p', { class: 'dim', style: 'font-size:13.5px;margin:4px 0 10px', text: `${ratio.toFixed(1)} of upside to the euphoria target for each 1 of downside to the doom-era value.` }) : null,
      methods('Past crash prices', dms, false, r.doom_value),
      methods('Past euphoric peaks', tms, true, r.target),
      lagged ? h('p', { class: 'faint', style: 'font-size:12px;margin:8px 0 0', text: 'Estimated reporting dates, 40-day delay.' }) : null);
  }

  function stockChart(d) {
    const c = d.chart, r = d.range || {};
    const mode = ST.stockMode || 'price', rng = ST.stockRange || '5Y';
    const box = h('div', { class: 'chart' });
    const chips = h('div', { class: 'ahead-chips' },
      h('div', { class: 'chips' }, [['price', 'Price'], ['growth', 'vs VOO and M2']].map(([k, t]) => h('button', { class: 'chip' + (mode === k ? ' on' : ''), text: t, onclick: () => { ST.stockMode = k; draw(); } }))),
      h('div', { class: 'chips' }, ['1Y', '3Y', '5Y', '10Y', 'Max'].map((k) => h('button', { class: 'chip' + (rng === k ? ' on' : ''), text: k, onclick: () => { ST.stockRange = k; draw(); } }))));
    const legend = h('div', { class: 'legend' });
    const card = h('div', { class: 'card' }, h('div', { class: 'panel-head ahead' }, ht('Price and eras', 'Stock price and eras'), chips), legend, box);
    function draw() {
      const mode2 = ST.stockMode || 'price', rng2 = ST.stockRange || '5Y';
      chips.querySelectorAll('.chip').forEach((b) => b.classList.toggle('on', b.textContent === (mode2 === 'price' ? 'Price' : 'vs VOO and M2') || b.textContent === rng2));
      const back = { '1Y': 366, '3Y': 1096, '5Y': 1827, '10Y': 3653 }[rng2];
      const start = back ? new Date(Date.now() - back * 864e5).toISOString().slice(0, 10) : '';
      let idx = c.dates.map((_, i) => i).filter((i) => c.dates[i] >= start);
      if (rng2 !== '1Y') idx = idx.filter((i) => c.wk[i]);
      if (idx.length < 2) { fill(box, h('div', { class: 'faint', text: 'No prices for this range.' })); return; }
      const dates = idx.map((i) => c.dates[i]);
      const vb = [];
      const band = (a, b, fill) => {
        if (b < dates[0] || a > dates[dates.length - 1]) return;
        const i0 = Math.max(0, dates.findIndex((x) => x >= a)), j = dates.findIndex((x) => x > b), i1 = j < 0 ? dates.length - 1 : Math.max(i0, j - 1);
        vb.push({ i0, i1, fill });
      };
      c.doom.forEach(([a, b]) => band(a, b, 'rgba(224,112,62,0.13)'));
      c.euphoria.forEach(([a, b, era]) => band(a, b, era ? 'rgba(69,201,166,0.16)' : 'rgba(69,201,166,0.08)'));
      const keys = [h('span', {}, mkKey('rgba(224,112,62,0.45)', true), 'Doom cycles'), h('span', {}, mkKey('rgba(69,201,166,0.45)', true), 'Euphoria cycles')];
      if (mode2 === 'price') {
        const vals = idx.map((i) => c.price[i]), vmin = Math.min(...vals), vmax = Math.max(...vals);
        const refs = [], off = [];
        for (const [v, color, name] of [[r.doom_value, 'var(--s-doom)', 'Doom-era value'], [r.target, 'var(--s-euph)', 'Euphoria target']]) {
          if (!isNum(v)) continue;
          if (v <= vmax * 1.6 && v >= vmin / 1.6) { refs.push({ y: v, color, dash: '5 4' }); keys.push(h('span', {}, h('i', { class: 'dash', style: `background:repeating-linear-gradient(90deg, ${color} 0 4px, transparent 4px 7px)` }), `${name} ${price(v)}`)); } else off.push(`${name} ${price(v)} is off this chart`);
        }
        fill(legend, h('span', {}, mkKey('var(--s-blue)'), d.symbol), ...keys, off.length ? h('span', { class: 'faint', text: off.join('; ') }) : null);
        lineChart(box, { dates, series: [{ name: d.symbol, color: 'var(--s-blue)', values: vals }], refs, vbands: vb, height: 300,
          fmt: (v) => price(v), yfmt: (v, step) => price(v, Math.min(2, stepDec(step))), titleFmt: (dd) => longDate(dd), label: `${d.symbol} price` });
      } else {
        const rel = (arr) => { if (!arr) return null; const b = arr[idx[0]]; return idx.map((i) => (isNum(arr[i]) && isNum(b) && b ? arr[i] / b - 1 : null)); };
        const series = [{ name: d.symbol, color: 'var(--s-blue)', values: rel(c.total) }, { name: 'VOO', color: 'var(--s-voo)', values: rel(c.voo) }];
        if (c.m2) series.push({ name: 'M2', color: 'var(--s-m2)', values: rel(c.m2), dash: true });
        fill(legend, series.map((sr) => h('span', {}, mkKey(sr.color), sr.name)), ...keys);
        lineChart(box, { dates, series, vbands: vb, height: 300, fmt: (v) => spct(v, 1), yfmt: axisPct, titleFmt: (dd) => longDate(dd), label: `${d.symbol} against VOO and M2` });
      }
    }
    requestAnimationFrame(draw);
    return card;
  }

  function stockDetail(body, d) {
    const s = d.summary || {}, v = d.valuation || {}, rk = d.risk || {}, an = d.analysts || {}, pos = d.position, q = d.price;
    const kv = (a, val, cls) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', { class: cls || '', text: val }));
    const two = (a, b, cls) => h('div', {}, h('div', { class: 'mono ' + (cls || ''), text: a }), b ? h('div', { class: 'faint', style: 'font-size:12px', text: b }) : null);
    const ov = d.overall || {};
    // 1. who it is, the price, your position
    const watchBtn = h('button', { class: 'btn small', type: 'button', text: d.in_watch ? 'On your watch list' : 'Add to your watch list',
      onclick: async () => {
        watchBtn.disabled = true;
        try { await api('/api/watch', { json: { symbol: d.symbol, remove: d.in_watch } }); d.in_watch = !d.in_watch; watchBtn.textContent = d.in_watch ? 'On your watch list' : 'Add to your watch list'; } catch (e) { watchBtn.textContent = e.message; }
        watchBtn.disabled = false;
      } });
    const sub = [s.sector, s.industry || s.category, s.country].filter(Boolean).join(' · ');
    const head = h('div', { class: 'card shead' },
      h('div', {}, h('div', { class: 'sname' }, h('span', { class: 'ssym', text: d.symbol }), h('span', { text: d.name })),
        h('div', { class: 'faint', style: 'font-size:13px;margin-top:4px', text: [sub, s.market_cap ? `Market cap ${big$(s.market_cap)}` : '', d.first ? `Prices since ${d.first.slice(0, 4)}` : ''].filter(Boolean).join(' · ') })),
      h('div', { class: 'sprice' }, h('div', { class: 'mid', text: isNum(q) ? price(q) : 'No price' }),
        isNum(rk.from_ath) ? h('div', { class: 'faint', style: 'font-size:12.5px', text: rk.from_ath > -0.005 ? 'At its all-time high' : `${pct(-rk.from_ath, 1)} under its high of ${price(rk.ath)} (${shortDate(rk.ath_date)})` }) : null),
      h('div', { class: 'sacts' }, pos ? h('button', { class: 'btn small', type: 'button', text: 'Your holding', onclick: () => openSymbol(d.symbol) }) : null, d.kind !== 'crypto' && /^[A-Z0-9.-]+$/.test(d.symbol) ? watchBtn : null));
    // 2. the grades
    const report = h('div', { class: 'card' }, h('div', { class: 'panel-head' }, ht('Basis grade', 'Basis grade'), h('span', { class: 'faint', style: 'font-size:12.5px', text: `${ov.count || 0} of ${ov.of || 10} checks` })),
      h('div', { class: 'sgrade' },
        h('div', { class: 'gpa' }, h('div', { class: 'letter g-' + (ov.grade || 'C'), text: ov.grade || '-' }), h('div', { class: 'dim', style: 'font-size:13px;margin-top:6px', text: isNum(ov.gpa) ? `${ov.gpa.toFixed(1)} of 4.0` : `Thin evidence, ${ov.count || 0} of ${ov.of || 10} checks` })),
        h('div', { class: 'glist' }, (d.grades || []).map((g) => h('div', { class: 'grow', title: g.rule },
          h('span', { class: 'letter s g-' + g.grade, text: g.grade }),
          h('div', {}, h('div', { text: g.label }), h('div', { class: 'faint', style: 'font-size:12.5px', text: gradeText(g, d) })))))));
    // 3. performance
    const perf = d.performance || [];
    const perfCard = h('div', { class: 'card' }, ht('Against VOO and M2', 'Stock against VOO and M2'),
      table([
        { label: 'Period', sort: (r) => r.days, get: (r) => h('div', {}, h('div', { text: r.label }), h('div', { class: 'faint', style: 'font-size:12px', text: (r.per_year ? 'per year, ' : '') + 'from ' + shortDate(r.from) })) },
        { label: d.symbol, r: true, get: (r) => h('span', { class: tone(r.stock), text: spct(r.stock, 1) }) },
        { label: 'VOO', r: true, get: (r) => spct(r.voo, 1) },
        { label: 'M2', r: true, m: true, get: (r) => spct(r.m2, 1) },
        { label: 'vs VOO', r: true, get: (r) => h('span', { class: tone(r.vs_voo), text: spct(r.vs_voo, 1) }) },
        { label: 'vs M2', r: true, get: (r) => h('span', { class: tone(r.vs_m2), text: spct(r.vs_m2, 1) }) }], perf, { id: 'stock:perf' }),
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: 'Dividends included. Under M2 means it lost ground to new money even when the number is positive.' }));
    // 4. valuation
    const own = v.own, ipe = d.index_pe || {};
    const valCard = h('div', { class: 'card' }, ht('Valuation', 'Stock valuation'),
      kv('Forward P/E (next fiscal year)', mult(v.fpe)),
      kv('P/E (last 12 months)', isNum(v.pe) ? mult(v.pe) : isNum(v.eps) && v.eps <= 0 ? 'losing money' : '-'),
      isNum(v.feps) ? kv('Next year’s expected earnings', `${price(v.feps)} a share${isNum(v.growth_next) ? `, ${spct(v.growth_next, 0)}` : ''}`) : null,
      kv('Growth for the price (PEG)', mult(v.peg, 2)),
      own ? kv(`${own.how === 'pe' ? 'P/E' : 'Price/sales'} against its last 3 years`, `${mult(own.now)} vs median ${mult(own.median)} (${own.vs <= 0 ? pct(-own.vs, 0) + ' under' : pct(own.vs, 0) + ' over'})`, own.vs <= 0 ? 'up' : '') : null,
      kv('Price/sales', mult(v.ps)), kv('EV/EBITDA', mult(v.ev_ebitda)), kv('Price/free cash flow', mult(v.p_fcf)),
      kv('Free cash flow yield', pct(v.fcf_yield, 1), tone(v.fcf_yield)), kv('Price/book', mult(v.pb, 2)),
      isNum(ipe.sp500_pe) || isNum(ipe.ndx_pe) ? h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: `For scale: the S&P 500’s P/E is ${mult(ipe.sp500_pe)} and the Nasdaq-100’s ${mult(ipe.ndx_pe)} (last 12 months).` }) : null);
    // 5. eras of doom and euphoria
    const eras = [...(d.doom_eras || [])].reverse(), past = eras.filter((e) => !e.open);
    const med = (xs) => { const a = xs.filter(isNum).sort((x, y) => x - y); return a.length ? (a.length % 2 ? a[(a.length - 1) / 2] : (a[a.length / 2 - 1] + a[a.length / 2]) / 2) : null; };
    const mf = med(past.map((e) => e.fall)), ms = med(past.map((e) => e.spx_fall));
    const mult2 = (e, k) => (isNum(e['pe_' + k]) ? `P/E ${mult(e['pe_' + k])}` : isNum(e['ps_' + k]) ? `P/S ${mult(e['ps_' + k])}` : '-');
    const doomCard = h('div', { class: 'card' }, ht(`${d.symbol} in every era of doom`, 'Stock in eras of doom'),
      isNum(mf) && isNum(ms) ? h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 10px', text: `In ${past.length} past era${past.length === 1 ? '' : 's'} it fell a median ${pct(-mf, 0)}, against ${pct(-ms, 0)} for the S&P 500: about ${(mf / ms).toFixed(1)} times as far.` }) : null,
      eras.length ? table([
        { label: 'Era', sort: (e) => e.start, get: (e) => h('div', {}, h('div', { style: e.open ? 'font-weight:600;color:var(--text)' : '', text: cycName(e) }), h('div', { class: 'faint', style: 'font-size:12px', text: `${shortDate(e.start)} to ${e.end ? shortDate(e.end) : 'now'}, peak ${Math.round(e.peak)}` })) },
        { label: 'S&P 500 fell', r: true, m: true, get: (e) => pct(-e.spx_fall, 1) },
        { label: 'It fell', r: true, get: (e) => two(pct(-e.fall, 1), `${shortDate(e.top_date)} to ${shortDate(e.low_date)}`, 'down') },
        { label: 'At its low', r: true, sort: (e) => e.pe_low || e.ps_low, get: (e) => two(price(e.low), mult2(e, 'low')) },
        { label: 'A year later', r: true, m: true, get: (e) => h('span', { class: tone(e.after_1y), text: spct(e.after_1y, 0) }) },
        { label: 'Next euphoria high', r: true, sort: (e) => e.over, get: (e) => (isNum(e.over) ? two(`${spct(e.over, 0)} vs its old high`, `${spct(e.climb, 0)} from the low, ${shortDate(e.climb_date)}${e.climb_open ? ', so far' : ''}`, tone(e.over)) : '') }],
      eras, { id: 'stock:doom', pin: (e) => e.open, limit: 12, what: 'eras' }) : h('p', { class: 'dim', text: 'It was not trading in any era of doom since 2010.' }));
    const eu = [...(d.euphoria_cycles || [])].reverse();
    const euCard = h('div', { class: 'card' }, ht(`${d.symbol} in every euphoria cycle`, 'Stock in euphoria cycles'),
      eu.length ? table([
        { label: 'Cycle', sort: (e) => e.start, get: (e) => h('div', {}, h('div', {}, cycName(e), e.era ? h('span', { class: 'tag good', style: 'margin-left:8px', text: 'era' }) : null), h('div', { class: 'faint', style: 'font-size:12px', text: `${shortDate(e.start)} to ${e.end ? shortDate(e.end) : 'now'}, peak ${Math.round(e.peak)}` })) },
        { label: 'Its high', r: true, sort: (e) => e.high, get: (e) => two(price(e.high), shortDate(e.high_date)) },
        { label: 'Valued at', r: true, sort: (e) => e.pe_high || e.ps_high, get: (e) => mult2(e, 'high') },
        { label: 'Fell after', r: true, get: (e) => (isNum(e.fall_after) ? two(pct(-e.fall_after, 0), `by ${shortDate(e.fall_date)}${e.fall_open ? ', so far' : ''}`, 'down') : '') },
        { label: 'Now vs that high', r: true, m: true, get: (e) => h('span', { class: tone(e.vs_now), text: spct(e.vs_now, 0) }) }],
      eu, { id: 'stock:eu', limit: 10, what: 'cycles' }) : h('p', { class: 'dim', text: 'It was not trading in any euphoria cycle since 2010.' }));
    // 6. the business by year, and its health
    const yrs = d.years || [];
    const yrCard = yrs.length ? h('div', { class: 'card' }, ht('By year', 'Stock by year'),
      table([
        { label: 'Year', sort: (y) => y.d, get: (y) => two(y.ttm ? 'Last 12 months' : 'FY ' + y.d.slice(0, 4), 'to ' + shortDate(y.d)) },
        { label: 'Revenue', r: true, get: (y) => big$(y.revenue) },
        { label: 'Growth', r: true, get: (y) => h('span', { class: tone(y.rev_growth), text: spct(y.rev_growth, 0) }) },
        { label: 'Gross margin', r: true, m: true, get: (y) => (y.revenue && isNum(y.gross) && y.gross ? pct(y.gross / y.revenue, 0) : '-') },
        { label: 'Operating margin', r: true, m: true, get: (y) => (y.revenue && isNum(y.operating) ? pct(y.operating / y.revenue, 0) : '-') },
        { label: 'Net income', r: true, get: (y) => h('span', { class: tone(y.net), text: big$(y.net) }) },
        { label: 'EPS', r: true, get: (y) => price(y.eps) },
        { label: 'Free cash flow', r: true, m: true, get: (y) => h('span', { class: tone(y.fcf), text: big$(y.fcf) }) },
        { label: 'Shares', r: true, m: true, get: (y) => (isNum(y.shares) ? (y.shares / 1e6).toLocaleString('en-US', { maximumFractionDigits: 1 }) + 'M' : '-') }], yrs, { id: 'stock:years', sort: false }),
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: 'Its reported years; the last row adds up the latest four quarters.' })) : null;
    const dil = d.dilution;
    const healthCard = d.kind === 'stock' ? h('div', { class: 'card' }, ht('Health', 'Stock health'),
      kv('Revenue growth, latest quarter vs a year ago', spct(s.rev_growth, 0), tone(s.rev_growth)),
      kv('Gross / operating / net margin', [s.gross_margin, s.op_margin, s.net_margin].map((x) => pct(x, 0)).join(' / ')),
      kv('Free cash flow, last 12 months', big$(s.fcf), tone(s.fcf)),
      kv('Cash / debt', `${big$(s.cash)} / ${big$(s.debt)}`),
      kv('Debt to equity', isNum(s.debt_equity) ? pct(s.debt_equity / 100, 0) : '-'), kv('Current ratio', mult(s.current_ratio, 2)),
      kv('Return on equity', pct(s.roe, 0), tone(s.roe)),
      dil ? kv(`Shares outstanding, ${shortDate(dil.from)} to ${shortDate(dil.to)}`, spct(dil.change, 1), dil.change > 0.03 ? 'down' : dil.change < -0.005 ? 'up' : '') : null,
      kv('Dividend yield', s.div_yield ? `${pct(s.div_yield, 2)}${isNum(s.payout) && s.payout > 0 ? `, ${pct(s.payout, 0)} of earnings` : ''}` : 'none'),
      kv('Enterprise value', big$(s.ev)),
      s.earnings_date ? kv('Next earnings', `${longDate(s.earnings_date)}${s.earnings_estimated ? ' (estimated)' : ''}`) : null) : null;
    // 7. analysts and risk
    const surp = (an.surprises || []).filter((x) => isNum(x.actual));
    const nx = (s.trend || {})['+1y'] || {};
    const anCard = isNum(an.n) && an.n ? h('div', { class: 'card' }, ht('Analysts', 'Stock analysts'),
      kv('Consensus', `${isNum(an.mean) ? an.mean.toFixed(2) : '-'} (${(an.key || '').replace('_', ' ')}), ${an.n} analysts`),
      kv('Mean target', `${price(an.target)} (${spct(an.upside, 0)})`, tone(an.upside)),
      kv('Range of targets', `${price(an.target_low)} to ${price(an.target_high)}`),
      isNum(an.buy_share) ? kv('Rate it a buy, now and 3 months ago', `${pct(an.buy_share, 0)} / ${pct(an.buy_share_3m, 0)}`) : null,
      kv('Upgrades / downgrades, 90 days', `${an.ups || 0} / ${an.downs || 0}`),
      isNum(nx.eps) && isNum(nx.eps_90d) ? kv('Next year’s earnings estimate, now and 90 days ago', `${price(nx.eps)} / ${price(nx.eps_90d)}`, nx.eps > nx.eps_90d ? 'up' : nx.eps < nx.eps_90d ? 'down' : '') : null,
      surp.length ? h('div', { style: 'margin-top:10px' }, table([
        { label: 'Quarter', get: (x) => shortDate(x.quarter) }, { label: 'Expected', r: true, get: (x) => price(x.estimate) }, { label: 'Reported', r: true, get: (x) => price(x.actual) },
        { label: 'Surprise', r: true, get: (x) => h('span', { class: tone(x.surprise), text: spct(x.surprise, 0) }) }], surp, { id: 'stock:surp' })) : null) : null;
    const mr = d.margin_rate, rateRows = mr?.rows || [];
    const marginRateText = (rate, entered) => isNum(rate) ? pct(rate, 2) + (entered == null ? '' : entered ? ' (entered)' : ' (estimated)') : 'Unknown';
    const riskCard = h('div', { class: 'card' }, ht('Risk', 'Stock risk'),
      kv('Beta to the S&P 500, last year', mult(rk.beta, 2)), isNum(rk.beta_yahoo) ? kv('Beta, Yahoo (5 years, monthly)', mult(rk.beta_yahoo, 2)) : null,
      kv('Volatility per year', pct(rk.vol, 0)), kv(`Largest drop from a high since ${(d.first || '').slice(0, 4)}`, pct(rk.max_drawdown, 0), 'down'),
      kv('52-week range', `${price(rk.low52)} to ${price(rk.high52)}`),
      isNum(rk.short_float) ? kv('Sold short', `${pct(rk.short_float, 1)} of the float`) : null,
      isNum(s.insiders) ? kv('Held by insiders / institutions', `${pct(s.insiders, 1)} / ${pct(s.institutions, 0)}`) : null,
      mr ? kv(rateRows.length > 1 ? 'Highest margin requirement' : 'Margin it needs', marginRateText(mr.rate, rateRows.length ? mr.yours : null)) : null,
      ...rateRows.map((r) => kv(accountText(r), marginRateText(r.rate, r.why === 'your rate'))));
    const heldPrice = ST.model?.positions?.find((p) => p.symbol === d.symbol);
    const missingPrice = pos?.price === null || (heldPrice ? noPrice(heldPrice) : !isNum(q) && !isNum(pos?.price));
    const posCard = pos ? h('div', { class: 'card' }, h('div', { class: 'panel-head' }, ht('Your position'), h('button', { class: 'more linkbtn', type: 'button', text: 'Lots and history', onclick: () => openSymbol(d.symbol) })),
      kv('Shares', qty(pos.qty)), kv('Value', missingPrice ? 'No price' : money(pos.value, 0)), kv('Average cost', money(pos.avg_cost)),
      kv('Total gain', missingPrice ? 'No price' : isNum(pos.gain) ? (CENSOR ? spct(pos.gain_pct, 1) : `${smoney(pos.gain, 0)} (${spct(pos.gain_pct, 1)})`) : 'basis unknown', missingPrice ? '' : tone(pos.gain)),
      isNum(pos.vs_m2) ? kv('Against M2 since you bought', m2Word(pos.vs_m2), tone(pos.vs_m2)) : null,
      kv('Share of your holdings', missingPrice ? '-' : pct(pos.weight, 1))) : null;
    // 8. about and news
    const news = d.news || [];
    const ago = (t) => { const hrs = (Date.now() / 1000 - t) / 3600; return hrs < 1 ? 'just now' : hrs < 24 ? `${Math.round(hrs)} h ago` : `${Math.round(hrs / 24)} d ago`; };
    const aboutCard = s.summary || news.length ? h('div', { class: 'card' }, ht('About and news'),
      s.summary ? h('p', { class: 'dim', style: 'font-size:13.5px;line-height:1.55;margin:0 0 12px', text: s.summary }) : null,
      news.length ? h('div', { class: 'snews', id: 'snews' }, news.map((n) => h('a', { href: n.link, target: '_blank', rel: 'noopener noreferrer' },
        h('span', { text: n.title }), h('span', { class: 'faint', text: [n.publisher, n.at ? ago(n.at) : ''].filter(Boolean).join(' · ') })))) : null) : null;
    const side = [healthCard, anCard, riskCard, posCard].filter(Boolean);
    fill(body, head,
      h('div', { class: 'block grid g2 stack' }, report, h('div', { class: 'card' }, ht('Doom-era value to euphoria target', 'Doom to euphoria'), stockRange(d))),
      h('div', { class: 'block' }, stockChart(d)),
      h('div', { class: 'block grid g2 stack' }, perfCard, valCard),
      h('div', { class: 'block' }, doomCard), h('div', { class: 'block' }, euCard),
      yrCard ? h('div', { class: 'block' }, yrCard) : null,
      h('div', { class: 'block grid g2 stack' }, side),
      d.kind === 'stock' ? h('div', { class: 'block' }, insidersCard(d.insiders || {})) : null,
      pos ? bfStories(d.symbol, 5, 'Latest on your holding', () => {
        const y = $('#snews'), c = y && y.closest('.card'), t = c && c.querySelector('h2');
        if (y) y.remove();
        if (t && t.firstChild && t.firstChild.nodeType === 3) t.firstChild.nodeValue = 'About';
      }) : null,
      aboutCard ? h('div', { class: 'block' }, aboutCard) : null,
      h('p', { class: 'faint', style: 'font-size:12px;margin:14px 0 0', text: `From Yahoo, its SEC filings and the Doom and Euphoria scores.${d.converted && d.converted.rate ? ` It reports in ${d.converted.from}; figures are converted at today’s rate.` : ''} These are yardsticks, not advice. Hover a grade for its rule.` }));
  }

  function gradeText(g, d) {
    const v = g.value, r = d.range || {}, span = d.graded_span || {};
    const yrs = span.key === 'listed' ? 'since it listed' : 'over 3 years';
    switch (g.key) {
      case 'vs_voo': return `${spct(v, 1)} a year vs VOO ${yrs}`;
      case 'vs_m2': return `${spct(v, 1)} a year vs M2 ${yrs}`;
      case 'fpe': return isNum(v) ? `${mult(v)} times next year’s earnings` : 'No profit expected next year';
      case 'peg': return isNum(v) ? `PEG ${mult(v, 2)}` : 'Earnings growth of 2% or less expected';
      case 'own': return `${(d.valuation.own || {}).how === 'ps' ? 'Price/sales' : 'P/E'} ${v <= 0 ? pct(-v, 0) + ' under' : pct(v, 0) + ' over'} its 3-year median`;
      case 'doom': return v <= 0 ? `${pct(-v, 0)} under its doom-era value of ${price(r.doom_value)}` : `${pct(v, 0)} over its doom-era value of ${price(r.doom_value)}`;
      case 'euphoria': return v >= 0 ? `${spct(v, 0)} to its euphoria target of ${price(r.target)}` : `${pct(-v, 0)} over its euphoria target`;
      case 'growth': {
        const tr = (d.summary || {}).trend || {}, a = (tr['0y'] || {}).eps, b = (tr['+1y'] || {}).eps;
        // a US company's estimates are in dollars; another's can be in its own currency, so its amounts are left out
        const eps = !g.sales && isNum(a) && isNum(b) && a > 0 && d.summary.country === 'United States';
        return `${spct(v, 0)} expected next year${g.sales ? ' (sales)' : ''}` + (eps ? `: ${price(a, 2)} to ${price(b, 2)} a share${a < 0.10 && v >= 1 ? ', growth from a very small base' : ''}` : '');
      }
      case 'analysts': return `${v.toFixed(2)} mean rating`;
      case 'insiders': return 'insiders bought';
      default: return '';
    }
  }

  // ---- insiders (fin/stock.py insiders) -----------------------------------------------------------------------------
  // insiders' open-market trades in the last 13 months, as a table (none: null)
  function insiderTable(insRows) {
    return insRows.length ? h('div', { style: 'margin-top:16px' }, h('div', { class: 'label', style: 'margin-bottom:4px', text: 'Insiders on the open market, last 13 months' }), table([
        { label: 'Date', sort: (x) => x.d, get: (x) => shortDate(x.d) },
        { label: 'Insider', get: (x) => h('div', {}, h('div', { text: x.name }), h('div', { class: 'faint', style: 'font-size:12px', text: x.role || '' })) },
        { label: 'Did', get: (x) => h('span', { class: x.kind === 'buy' ? 'up' : 'down', text: x.kind === 'buy' ? 'Bought' : 'Sold' }) },
        { label: 'Shares', r: true, get: (x) => (isNum(x.shares) ? x.shares.toLocaleString('en-US') : '-') },
        { label: 'Price', r: true, m: true, get: (x) => price(x.price) },
        { label: 'Value', r: true, get: (x) => big$(x.value) }], insRows, { id: 'stock:insiders', limit: 6, what: 'trades' })) : null;
  }
  function insidersCard(ins) {
    const insRows = (ins.rows || []).filter((x) => x.kind !== 'other');
    const line = ins.buys || ins.sells ? `Last 6 months: its insiders bought on the open market ${ins.buys} time${ins.buys === 1 ? '' : 's'}${ins.buys ? ` (${big$(ins.buy_value)})` : ''} and sold ${ins.sells} time${ins.sells === 1 ? '' : 's'}${ins.sells ? ` (${big$(ins.sell_value)})` : ''}.` : 'Its insiders made no open-market trades in the last 6 months.';
    return h('div', { class: 'card' }, ht('Insiders'),
      h('p', { style: 'font-size:14px;margin:0 0 4px', text: line + (ins.sells && !ins.buys ? ' Insiders sell for many reasons (taxes, plans set in advance); buying with their own money is the rarer signal.' : '') }),
      insiderTable(insRows),
      h('p', { class: 'faint', style: 'font-size:12px;margin:12px 0 0', text: 'Their SEC Form 4 filings, from Yahoo.' }));
  }

  // ---- taxes (fin/tax.py): this year's federal and state tax on your investing, live from the brokers' activity -----
  const FILING = { single: 'Single', mfj: 'Married filing jointly', mfs: 'Married filing separately', hoh: 'Head of household' };
  async function taxPage(page, m) {
    const year = ST.taxYear || +String(m.today || new Date().toISOString()).slice(0, 4);
    const body = h('div', {}, h('div', { class: 'loading', text: 'Working out the year' }));
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Taxes', helpIcon('Taxes')),
      h('p', { class: 'sub', text: 'Your tax on investing this year, worked out live from what your brokers report, and every move that would make it smaller. An estimate, not tax advice.' }))), body);
    if (m.country && m.country !== 'US') {
      fill(body, h('div', { class: 'alert', text: `This page works out United States federal tax, and your country is set to ${COUNTRY_NAME[m.country]}, so it stays out of the way. Change the country below if that is wrong.` }), countryCard(m));
      return;
    }
    const d = await api('/api/tax?year=' + year).catch((e) => ({ error: e.message }));
    if (!body.isConnected) return;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    const g = d.income, s = d.settings;
    const years = h('div', { class: 'chips', style: 'margin:-6px 0 16px' }, d.years.map((y) => h('button', { class: 'chip' + (y === d.year ? ' on' : ''), text: String(y), onclick: () => { ST.taxYear = y; render(); } })));
    const gains = g.st + g.lt, income = g.qualified + g.ordinary_div + g.interest;
    const owe = d.owe.federal + d.owe.state, paid = s.fed_paid + s.state_paid;
    const tiles = h('div', { class: 'grid g4' },
      tile('Tax on your investing', money(d.investing, 0), '', `federal ${money(d.investing - (d.state_tax - d.without.state), 0)}, ${d.state.code === 'none' ? 'no state tax' : `${d.state.name} ${money(d.state_tax - d.without.state, 0)}`}`),
      tile('Net capital gains', smoney(gains, 0), tone(gains), `short-term ${smoney(g.st, 0)}, long-term ${smoney(g.lt, 0)}`),
      tile('Dividends and interest', money(income, 0), '', `${money(g.qualified, 0)} qualified dividends`),
      paid > 0 ? tile(owe >= 0 ? 'Owe at filing' : 'Refund at filing', money(Math.abs(owe), 0), owe > 0 ? 'down' : 'up', `after ${money(paid, 0)} paid`)
        : tile('Whole bill', money(d.total, 0), '', s.saved ? 'federal and state, all income' : 'add your income in the settings'));
    const settings = taxSettingsCard(d, year);
    const ask = s.saved ? null : h('div', { class: 'alert' }, icon(WARN_ICON), h('div', {}, h('b', { text: 'Basis doesn’t know your income yet. ' }),
      'Every number on this page depends on it: what a loss saves, whether gains can be taken at 0%, what an IRA is worth. ',
      h('a', { href: '#', text: 'Fill in the settings', onclick: (e) => { e.preventDefault(); settings.scrollIntoView({ behavior: 'smooth', block: 'start' }); } }), '.'));
    fill(body, years, ask, tiles, taxPlanCard(d),
      h('div', { class: 'odash split' }, h('div', { class: 'col' }, taxReturnCard(d)), h('div', { class: 'col' }, settings)),
      taxWashCard(d),
      h('div', { class: 'odash split' }, h('div', { class: 'col' }, taxDivCard(d, year)), h('div', { class: 'col' }, taxBySymbolCard(d))),
      d.notes.length ? h('section', { class: 'block' }, card('Notes', h('ul', { class: 'taxnotes' }, portfolioNotes(d).map((t) => h('li', { text: t }))))) : null);
  }
  function taxReturnCard(d) {
    const g = d.income, f = d.federal, s = d.settings;
    const line = (label, v, opts = {}) => h('div', { class: 'tline' + (opts.total ? ' total' : '') + (opts.sub ? ' tsub' : '') },
      h('span', { text: label }), h('b', { class: opts.cls || '', text: opts.signed ? smoney(v, 0) : money(v, 0) }));
    const opt = (label, v, opts) => (Math.abs(v || 0) >= 0.5 ? line(label, v, opts) : null);
    const bands = f.cg_bands, rate = (r) => `${Math.round(r * 100)}%`;
    const pay = s.wages || s.se_profit;
    return card('The return, estimated',
      h('div', { class: 'tlines' },
        pay ? opt('Wages', s.wages) : null,
        pay ? opt('Business profit', s.se_profit) : null,
        line(pay ? 'Other income' : 'Other income (wages and the rest)', s.other_income),
        line('Interest', g.interest),
        line('Ordinary dividends', g.ordinary_div),
        line('Qualified dividends', g.qualified),
        line('Short-term gains', g.st, { signed: true, cls: tone(g.st) }),
        g.wash_st ? line('of which wash sales held back', g.wash_st, { sub: true }) : null,
        line('Long-term gains', g.lt, { signed: true, cls: tone(g.lt) }),
        g.wash_lt ? line('of which wash sales held back', g.wash_lt, { sub: true }) : null,
        s.carry_st || s.carry_lt ? line('Losses carried in from last year', -(s.carry_st + s.carry_lt), { signed: true }) : null,
        f.loss_deduction ? line('Capital loss deducted (the yearly limit)', -f.loss_deduction, { signed: true }) : null,
        opt('Half of self-employment tax', -f.half_se, { signed: true }),
        opt('SEP or solo 401(k)', -f.plan, { signed: true }),
        opt('Traditional IRA', -f.ira, { signed: true }),
        line('Adjusted gross income', f.agi, { total: true }),
        line(f.itemized ? 'Itemized deductions' : 'Standard deduction', -(f.deduction - (f.charity_std || 0)), { signed: true }),
        f.itemized && f.inv_interest ? line('of which margin interest', f.inv_interest, { sub: true }) : null,
        opt('Charity, without itemizing', -f.charity_std, { signed: true }),
        opt('Business income deduction (QBI)', -f.qbi, { signed: true }),
        line('Taxable income', f.taxable, { total: true }),
        line(`Tax on ordinary income (top rate ${rate(f.ordinary_rate)})`, f.ordinary_tax),
        line(`Tax on long-term gains and qualified dividends (${[['0', '0%'], ['15', '15%'], ['20', '20%']].filter(([k]) => bands[k] > 0.5).map(([, l]) => l).join(', ') || 'none'})`, f.cg_tax),
        opt('Foreign tax credit', -f.ftc, { signed: true }),
        opt('Saver’s Credit', -f.savers, { signed: true }),
        f.niit ? line('Net Investment Income Tax (3.8%)', f.niit) : null,
        opt('Self-employment tax', f.se_tax),
        opt('Additional Medicare Tax', f.addl_medicare),
        line('Federal tax', f.total, { total: true }),
        line(d.state.code === 'none' ? 'State tax' : `${d.state.name} tax`, d.state_tax),
        line('Total', d.total, { total: true }),
        line('Without your investing', d.without.federal + d.without.state, { sub: true }),
        line('Your investing adds', d.investing, { total: true })),
      h('div', { class: 'tlines', style: 'margin-top:14px' },
        line('Federal paid so far', d.settings.fed_paid),
        line(d.owe.federal >= 0 ? 'Federal still owed' : 'Federal refund', Math.abs(d.owe.federal), { total: true, cls: d.owe.federal > 0 ? 'down' : 'up' }),
        d.state.code !== 'none' ? line(d.owe.state >= 0 ? 'State still owed' : 'State refund', Math.abs(d.owe.state), { cls: d.owe.state > 0 ? 'down' : 'up' }) : null),
      h('p', { class: 'note', style: 'margin-top:12px' }, taxSafeText(d), ' ', helpIcon('Paying during the year')),
      d.carry_next.st || d.carry_next.lt ? h('p', { class: 'note', text: `Losses to carry into next year: ${money(d.carry_next.st, 0)} short-term, ${money(d.carry_next.lt, 0)} long-term.` }) : null);
  }
  function taxSafeText(d) {
    const sh = d.safe_harbor;
    const progress = sh.short > 0 ? `You are about ${money(sh.short, 0)} short of that target.` : 'Your payments cover that target.';
    return `Your yearly federal payment target is ${money(sh.required, 0)}. ${progress} Estimated payments also have due dates through the year. This estimate cannot tell whether you owe a penalty for an earlier period.`;
  }
  function taxSettingsCard(d, year) {
    if (CENSOR) return card('Settings for the estimate', h('p', { class: 'dim', text: 'Show amounts to edit your tax settings.' }));
    const s = d.settings, msg = h('div', { class: 'msg' });
    const num = (k, v, ph) => h('input', { type: 'number', step: '1', min: '0', inputmode: 'decimal', value: v || '', placeholder: ph || '0', 'data-k': k });
    const sel = (k, opts, v) => h('select', { 'data-k': k }, Object.entries(opts).map(([val, label]) => h('option', { value: val, selected: val === v, text: label })));
    const box = (k, label) => h('label', { class: 'tcheck' }, h('input', { type: 'checkbox', checked: !!s[k], 'data-k': k }), h('span', { text: label }));
    const f = (label, input) => h('label', { class: 'f' }, label, input);
    const rate = h('input', { type: 'number', step: '0.01', min: '0', value: s.state_rate || '', placeholder: '5.0', 'data-k': 'state_rate', style: 'width:90px' });
    const deps = h('input', { type: 'number', step: '1', min: '0', value: s.dependents || '', placeholder: '0', 'data-k': 'dependents', style: 'width:90px' });
    const st = sel('state', d.states, s.state);
    const rateRow = f('State rate %', rate), depRow = f('Dependents (New Jersey exemptions)', deps);
    const show = () => { rateRow.hidden = st.value !== 'flat'; depRow.hidden = st.value !== 'nj'; };
    st.addEventListener('change', show); show();
    const roth = h('input', { type: 'number', step: '1', min: '0', inputmode: 'decimal', value: s.has.roth_ira ? s.roth_ira || '0' : '', placeholder: d.roth_seen && !CENSOR ? String(Math.round(d.roth_seen)) : '0', 'data-k': 'roth_ira' });
    const form = h('div', { class: 'form taxform', oninput: (e) => { e.currentTarget.dataset.dirty = '1'; } },
      h('div', { class: 'line' }, f('Filing status', sel('filing', FILING, s.filing)), f('State', st)),
      h('div', { class: 'line' }, rateRow, depRow),
      h('div', { class: 'line' }, f(`Wages in ${year} (W-2 box 1)`, num('wages', s.wages)), f('Business profit (self-employed, after expenses)', num('se_profit', s.se_profit))),
      f('Other income (anything else outside these accounts)', num('other_income', s.other_income)),
      h('div', { class: 'line' }, f('Federal tax paid so far (withholding and estimates)', num('fed_paid', s.fed_paid)), f('State tax paid so far', num('state_paid', s.state_paid))),
      h('div', { class: 'line' }, f(`Traditional IRA put in for ${year}`, num('trad_ira', s.trad_ira)), f(`Roth IRA put in for ${year}`, roth)),
      d.roth_seen ? h('p', { class: 'faint tfhint', text: `Basis saw ${money(d.roth_seen, 0)} deposited into Roth accounts in ${year} and counts it until you enter your own figure. A deposit made before April 15 can be for the year before.` }) : null,
      h('div', { class: 'line' }, f('SEP IRA or solo 401(k) put in', num('se_plan', s.se_plan)), f('Cash given to charity', num('charity', s.charity))),
      f('Itemized deductions besides margin interest and charity (mortgage interest, state and property taxes); blank for the standard deduction', num('itemized', s.itemized)),
      h('div', { class: 'line' }, f('Loss carried in: short-term', num('carry_st', s.carry_st)), f('long-term', num('carry_lt', s.carry_lt))),
      h('div', { class: 'line' }, f(`Last year’s total tax (for the yearly target)`, num('last_tax', s.last_tax)), f('and its AGI', num('last_agi', s.last_agi))),
      h('div', { class: 'tchecks' }, box('workplace_plan', 'Covered by a retirement plan at work'), box('student', 'Full-time student this year'),
        box('dependent', 'Someone can claim me as a dependent')),
      h('div', {}, h('button', { class: 'btn primary', text: 'Save and work it out again', onclick: async (e) => {
        const b = { year };
        form.querySelectorAll('[data-k]').forEach((x) => { b[x.dataset.k] = x.type === 'checkbox' ? x.checked : x.value; });
        e.target.disabled = true; msg.textContent = 'Saving';
        try { await api('/api/tax', { json: b }); dropPortfolio(); render(); } catch (er) { e.target.disabled = false; msg.textContent = er.message; }
      } })), msg);
    return card('Settings for the estimate', h('p', { class: 'dim', style: 'margin:0 0 12px;font-size:13.5px', text: 'Basis can’t see your paycheck or what you have paid. Fill these in once and Basis will include them in the estimate for this year.' }), form);
  }

  // the plan: every move, priced by the server working the return again with it in place
  const MOVE_HELP = { losses: 'Take losses', zero: 'Gains at 0%', wait: 'Wait for long-term', ira: 'Traditional IRA', savers: 'Saver’s Credit', plan: 'Business retirement plan',
    excess: 'Extra IRA money', where: 'Where to sell options', index: 'Index options', trader: 'Trader tax status', estimate: 'Paying during the year' };
  const MOVE_KIND = { now: 'This year', if: 'If you sell', habit: 'For next year', info: 'Worth a look' };
  function taxPlanCard(d) {
    const p = d.plan, mv = (p.moves || []).map((x) => x.key === 'estimate' ? {
      ...x, title: 'Check the fourth-quarter payment',
      do: 'This is the gap to your yearly target. Estimated payments have due dates through the year. A January payment may leave a penalty for an earlier period.'
    } : x);
    const dated = mv.filter((x) => x.by && x.kind !== 'info').sort((a, b) => (a.by < b.by ? -1 : 1));
    const later = mv.reduce((a, x) => a + (x.later || 0), 0);
    const sellAll = d.unrealized.st + d.unrealized.lt;
    return h('section', { class: 'block' }, h('div', { class: 'card' }, ht('Ways to pay less'),
      h('div', { class: 'mstrip', style: 'margin-bottom:6px' },
        mcell('Could save this year', money(p.combined, 0), p.combined > 0.5 ? 'up' : '', 'every move marked this year, done together'),
        later > 0.5 ? mcell('Less tax later', money(later, 0), 'up', 'from gains taken at 0% now')
          : mcell('Losses to carry forward', money(p.carry_all, 0), '', 'past this year, if you sold every loss listed'),
        mcell('Gains you are sitting on', smoney(sellAll, 0), tone(sellAll), p.sell_all >= 0 ? `selling it all adds ${money(p.sell_all, 0)} of tax` : `selling it all takes ${money(-p.sell_all, 0)} off the bill`),
        mcell('Next deadline', dated.length ? shortDate(dated[0].by) : '-', '', dated.length ? dated[0].title : 'nothing due')),
      mv.length ? h('div', { class: 'tmoves' }, mv.map((x) => taxMove(x, d)))
        : h('p', { class: 'dim', style: 'margin:14px 0 0;font-size:13.5px', text: p.open ? 'Nothing to do right now: no losses to take, no gains about to turn long-term, nothing due.' : `The deadlines for ${d.year} have passed.` })));
  }
  function taxMove(x, d) {
    const amt = x.saves > 0.5 ? [x.kind === 'if' ? 'saves, if you sell' : x.kind === 'habit' ? 'would have saved' : 'saves', money(x.saves, 0), 'up']
      : x.later > 0.5 ? ['less tax later, up to', money(x.later, 0), 'up']
        : x.cost > 0.5 ? ['cost you this year', money(x.cost, 0), 'down']
          : x.amount > 0.5 ? [x.key === 'estimate' ? 'to reach the yearly target' : 'amount', money(x.amount, 0), ''] : null;
    const when = [MOVE_KIND[x.kind], x.by && x.kind !== 'info' ? `by ${longDate(x.by)}` : x.by ? `decide by ${longDate(x.by)}` : ''].filter(Boolean).join(', ');
    const more = taxMoveDetail(x, d);
    const wrap = h('div', { class: 'tmdetail', hidden: true });
    let open = false;
    const btn = more ? h('button', { class: 'btn small', text: more.label, onclick: () => { open = !open; wrap.hidden = !open; if (open && !wrap.firstChild) wrap.append(more.make()); btn.textContent = open ? 'Hide' : more.label; } }) : null;
    return h('div', { class: 'tmove ' + x.kind },
      h('div', { class: 'tmhead' }, h('div', {}, h('h3', {}, x.title, helpIcon(MOVE_HELP[x.key])), h('div', { class: 'tmwhen', text: when })),
        amt ? h('div', { class: 'tmamt' }, h('span', { text: amt[0] }), h('b', { class: amt[2], text: amt[1] })) : null),
      h('p', { text: x.do }),
      x.key === 'zero' && x.cost_now > 0.5 ? h('p', { class: 'faint', style: 'font-size:12.5px', text: `This year it costs ${money(x.cost_now, 0)} in state tax.` }) : null,
      btn, wrap);
  }
  function saleAccounts(r) {
    return accountList(r);
  }
  function taxMoveDetail(x, d) {
    if (x.key === 'losses' && x.rows.length) {
      const now = x.rows.slice(0, x.enough), rest = x.rows.slice(x.enough);
      const cols = (carry) => [
        { label: 'Sell', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(r.every ? `every share, ${saleAccounts(r)}` : `${r.term === 'lt' ? 'long-term' : 'short-term'}, ${saleAccounts(r)}`),
          r.lots.length ? fsub(`lots bought ${r.lots.slice(0, 3).map(shortDate).join(', ')}${r.lots.length > 3 ? ` and ${r.lots.length - 3} more` : ''}`) : null) },
        { label: 'Shares', r: true, m: true, get: (r) => qty(r.qty) },
        { label: 'Worth', r: true, m: true, get: (r) => money(r.value, 0) },
        { label: 'Loss', r: true, cls: () => 'down', get: (r) => money(r.loss, 0) },
        carry ? null : { label: 'Saves', r: true, cls: (r) => tone(r.saves), get: (r) => money(r.saves, 0) },
        carry ? null : { label: 'Running total', r: true, m: true, get: (r) => money(r.running, 0) },
        { label: 'Watch out for', cls: () => 'why', sort: false, get: (r) => lossWatch(r) }].filter(Boolean);
      // a table on wide screens, a list of rows on a phone
      const both = (rs, carry) => h('div', {}, h('div', { class: 'opt-table tlwide' }, table(cols(carry), rs, { sort: false })), lossList(rs, carry));
      return { label: `Show the ${x.rows.length} holding${x.rows.length === 1 ? '' : 's'}`, make: () => h('div', {},
        now.length ? both(now, false) : null,
        rest.length ? h('div', {}, h('div', { class: 'osub' }, h('h3', { text: now.length ? 'Past this year’s savings: these carry forward' : 'These carry forward' }), h('em', { text: 'losses to use against next year’s gains' })),
          moreList(rest, 10, (rs) => both(rs, true), 'holdings')) : null) };
    }
    if (x.key === 'zero') {
      return { label: `Show the ${x.rows.length} lot${x.rows.length === 1 ? '' : 's'}`, make: () => h('div', { class: 'opt-table' }, table([
        { label: 'Sell and buy back', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(`bought ${shortDate(r.acquired)}, ${accountText(r)}`)) },
        { label: 'Shares', r: true, get: (r) => qty(r.qty) + (r.all ? '' : ' of the lot') },
        { label: 'Worth', r: true, m: true, get: (r) => money(r.value, 0) },
        { label: 'Gain', r: true, cls: () => 'up', get: (r) => money(r.gain, 0) }], x.rows, { sort: false })) };
    }
    if (x.key === 'wait') {
      return { label: `Show the ${x.rows.length} lot${x.rows.length === 1 ? '' : 's'}`, make: () => h('div', { class: 'opt-table' }, table([
        { label: 'Stock', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(`bought ${shortDate(r.acquired)}, ${accountText(r)}`)) },
        { label: 'Gain', r: true, cls: () => 'up', get: (r) => money(r.gain, 0) },
        { label: 'Long-term on', r: true, get: (r) => `${shortDate(r.turns)} (${r.days} days)` },
        { label: 'Tax if sold now', r: true, m: true, get: (r) => money(r.tax_now, 0) },
        { label: 'After', r: true, m: true, get: (r) => money(r.tax_then, 0) },
        { label: 'Waiting saves', r: true, cls: (r) => tone(r.saves), get: (r) => money(r.saves, 0) }], x.rows)) };
    }
    return null;
  }
  function lossList(rows, carry) {
    return h('div', { class: 'tlrows' }, rows.map((r) => h('div', { class: 'tlrow' },
      h('div', { class: 'tltop' },
        h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(r.every ? `every share, ${saleAccounts(r)}` : `${r.term === 'lt' ? 'long-term' : 'short-term'}, ${saleAccounts(r)}`),
          r.lots.length ? fsub(`lots bought ${r.lots.slice(0, 3).map(shortDate).join(', ')}${r.lots.length > 3 ? ` and ${r.lots.length - 3} more` : ''}`) : null),
        h('div', { class: 'tlnum' }, h('b', { class: 'down', text: money(r.loss, 0) }), carry ? h('span', { text: 'loss' }) : h('span', { class: 'up', text: `saves ${money(r.saves, 0)}` }))),
      h('div', { class: 'tlwhy', text: lossWatch(r) }))));
  }
  function lossWatch(r) {
    if (r.coin) return 'A coin: the wash sale rule doesn’t cover it, so buy it back right away to keep it.';
    return [
      r.every ? 'Sell every share in each taxable account.' : '',
      r.disallowed > 0 ? `The wash sale rule disallows ${money(r.disallowed, 2)} of this loss.` : '',
      r.freed > 0 ? `Selling the replacement shares releases ${money(r.freed, 2)} of earlier losses.` : '',
      r.bought.length ? `Recent purchases include ${r.bought.map((b) => `${shortDate(b.date)} in ${accountText(b)}`).join(' and ')}.` : '',
      r.open_put ? 'An open put on it could be assigned within 30 days, which would make it a wash sale.' : '',
      r.in_ira ? 'You hold it in an IRA too: don’t buy more there (dividend reinvesting counts) for 31 days.' : '',
      `Rebuy on ${shortDate(r.rebuy)} or later.`].filter(Boolean).join(' ');
  }
  function taxWashCard(d) {
    const w = d.income.washes || [];
    if (!w.length) return null;
    const held = w.reduce((a, x) => a + x.held_back, 0), lost = w.reduce((a, x) => a + x.lost, 0);
    return h('section', { class: 'block' }, h('div', { class: 'card' }, ht('Wash sales this year', 'Wash sale'),
      h('p', { class: 'dim', style: 'margin:0 0 12px;font-size:13.5px', text: `${w.length} sales at a loss had the same stock bought within 30 days. ${money(held, 0)} of those losses is held back this year${lost > 0 ? `, ${money(lost, 0)} of it for good (bought back in an IRA)` : ''}; the rest came back when the new shares were sold. Your broker only adjusts a wash sale inside one account, so its 1099-B can show less.` }),
      moreList(w, 8, (rows) => h('div', { class: 'opt-table' }, table([
        { label: 'Sold', get: (x) => h('div', {}, h('span', { class: 'sym', text: x.symbol }), fsub(`${shortDate(x.date)}, ${accountText(x)}`)) },
        { label: 'Loss', r: true, get: (x) => money(x.loss, 0) },
        { label: 'Replaced', r: true, m: true, get: (x) => `${qty(x.replaced)} of ${qty(x.shares)}` },
        { label: 'Held back', r: true, get: (x) => money(x.held_back, 0) },
        { label: 'Bought again', cls: () => 'why', sort: false, get: (x) => x.by.map((b, i) => {
          const id = x.account_ids?.[i], assigned = b.endsWith(' (put assigned)');
          if (id == null) return b.replace(/^(\d{4}-\d\d-\d\d)/, (q) => shortDate(q));
          return `${shortDate(b.slice(0, 10))} in ${accountText({}, id)}${assigned ? ' (put assigned)' : ''}`;
        }).join('; ') + (x.lost > 0 ? '. In an IRA: this part is lost for good.' : x.still_held ? '. Still held: the loss waits in their cost.' : '. Sold since: the loss came back.') }], rows)), 'wash sales')));
  }
  function taxDivCard(d, year) {
    const rows = d.income.dividends || [];
    const set = async (sym, kind) => { try { await api('/api/tax', { json: { year, dividend: { symbol: sym, kind } } }); render(); } catch (er) { alert(er.message); } };
    return h('div', { class: 'card' }, ht('Dividends', 'Dividends, qualified or not'), rows.length ? moreList(rows, 10, (rs) => h('div', { class: 'opt-table' }, table([
      { label: 'Stock', get: (x) => h('div', {}, h('span', { class: 'sym', text: x.symbol }), fsub(x.why || (x.kind === 'qualified' ? 'held over 60 days' : ''))) },
      { label: 'Paid', r: true, get: (x) => money(x.amount, 0) },
      { label: 'Qualified', r: true, get: (x) => h('div', {}, money(x.qualified, 0), x.pending ? fsub(`${money(x.pending, 2)} pending`) : null) },
      { label: 'Ordinary', r: true, get: (x) => money(x.ordinary + (x.exempt || 0), 0) },
      { label: 'Treat as', sort: false, get: (x) => h('div', { class: 'chips' },
        h('button', { class: 'chip' + (/you marked/.test(x.why || '') && x.kind === 'qualified' ? ' on' : ''), text: 'Qualified', onclick: () => set(x.symbol, /you marked/.test(x.why || '') && x.kind === 'qualified' ? null : 'qualified') }),
        h('button', { class: 'chip' + (/you marked/.test(x.why || '') && x.kind === 'ordinary' ? ' on' : ''), text: 'Ordinary', onclick: () => set(x.symbol, /you marked/.test(x.why || '') && x.kind === 'ordinary' ? null : 'ordinary') })) }], rs)), 'dividends')
      : h('p', { class: 'dim', style: 'margin:0', text: 'No dividends in taxable accounts this year.' }));
  }
  function taxBySymbolCard(d) {
    const rows = (d.income.by_symbol || []).map((x) => ({ ...x, total: x.st + x.lt + x.options }));
    return card('Gains by stock', rows.length ? moreList(rows, 10, (rs) => h('div', { class: 'opt-table' }, table([
      { label: 'Stock', get: (x) => h('div', {}, h('span', { class: 'sym', text: x.symbol }), fsub(`${x.sales} sale${x.sales === 1 ? '' : 's'}`)) },
      { label: 'Short-term', r: true, cls: (x) => tone(x.st), get: (x) => smoney(x.st, 0) },
      { label: 'Long-term', r: true, cls: (x) => tone(x.lt), get: (x) => smoney(x.lt, 0) },
      { label: 'Options', r: true, cls: (x) => tone(x.options), get: (x) => smoney(x.options, 0) },
      { label: 'Total', r: true, cls: (x) => tone(x.total), get: (x) => smoney(x.total, 0) }], rs)), 'stocks')
      : h('p', { class: 'dim', style: 'margin:0', text: 'Nothing sold in taxable accounts this year.' }));
  }

  // ---- briefing (fin/briefing.py): the week's news on the market and on what you hold, ranked ------------------------
  const bfAgo = (ts) => { const s = Date.now() / 1000 - ts; return s < 3600 ? `${Math.max(1, Math.round(s / 60))} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : s < 7 * 86400 ? new Date(ts * 1000).toLocaleDateString('en-US', { weekday: 'long' }) : shortDate(new Date(ts * 1000).toISOString().slice(0, 10)); };
  const BF_BAD = new Set(['Downgrade', 'Legal', 'Bankruptcy', 'Short report', 'Layoffs', 'Offering']);
  function bfImg(x, cls) {
    const box = h('div', { class: 'bfimg ' + (cls || '') });
    const img = h('img', { src: '/api/briefing/img?id=' + x.id, alt: '', loading: 'lazy', decoding: 'async' });
    img.addEventListener('error', () => { img.remove(); box.classList.add('none'); box.append(h('span', { text: x.symbol || x.source || '' })); });
    box.append(img);
    return box;
  }
  function bfMeta(x) {
    return h('div', { class: 'bfmeta' }, h('b', { text: x.source || '' }), h('span', { text: bfAgo(x.at) }),
      x.also && x.also.length ? h('span', { text: `also ${x.also.slice(0, 2).join(', ')}${x.also.length > 2 ? ` and ${x.also.length - 2} more` : ''}` }) : null);
  }
  function bfLink(x, cls, ...kids) { return h('a', { class: cls, href: x.url, target: '_blank', rel: 'noopener noreferrer' }, ...kids); }
  // one story on a holding; pos: its rank and share of your money; compact: no opening lines
  function bfRow(x, opts = {}) {
    return bfLink(x, 'bfrow' + (opts.compact ? ' compact' : ''), bfImg(x, 'thumb'), h('div', { class: 'bftext' },
      h('div', { class: 'bftags' }, h('span', { class: 'sym', text: x.symbol }), opts.pos ? h('span', { class: 'bfpos', text: `your #${x.rank} holding, ${pct(x.share, 1)}` }) : null,
        x.label !== 'News' ? h('span', { class: 'bftag ' + (BF_BAD.has(x.label) ? 'down' : ''), text: x.label }) : null,
        x.move != null && Math.abs(x.move) >= 0.005 ? h('span', { class: 'bfmove ' + tone(x.move), text: `${spct(x.move, 1)} that day` }) : null),
      h('h3', { text: x.title }), opts.compact ? null : h('p', { text: x.excerpt }), bfMeta(x)));
  }
  // a holding's stories from the Briefing, on the holding sheet and the stock page; hidden when there are none
  function bfStories(sym, n, title, found) {
    const box = h('section', { class: 'block', hidden: true });
    api('/api/briefing?s=' + encodeURIComponent(sym)).then((d) => {
      const list = d.stories || [];
      if (!list.length) return;
      fill(box, card(title, h('div', { class: 'bflist' }, list.slice(0, n).map((x) => bfRow(x, { compact: true }))),
        h('div', { class: 'cardfoot' }, h('a', { class: 'btn small', href: '/briefing?s=' + encodeURIComponent(sym), text: list.length > n ? `All ${list.length} on the Briefing` : 'Open the Briefing' }))));
      box.hidden = false;
      if (found) found();
    }).catch(() => {});
    return box;
  }
  async function briefingPage(page) {
    const body = h('div', {}, h('div', { class: 'loading', text: 'Gathering the news' }));
    const stamp = h('span', { class: 'faint bfstamp' });
    const again = h('button', { class: 'btn small', text: 'Refresh', onclick: async () => { again.disabled = true; stamp.textContent = 'Pulling every source'; try { await api('/api/briefing', { json: { refresh: true } }); } catch (e) { /* shown below */ } setTimeout(show, 4000); } });
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Briefing', helpIcon('Briefing')),
      h('p', { class: 'sub', text: 'What is moving the market and what you own this week, ranked by how much it matters and how much of your money it touches.' })),
      h('div', { class: 'bfhead' }, stamp, again)), body);
    let filter = (new URLSearchParams(location.search).get('s') || '').toUpperCase() || null, shown = 24, timer = null, jump = !!filter;
    async function show() {
      clearTimeout(timer);
      const d = await api('/api/briefing').catch((e) => ({ error: e.message }));
      if (!body.isConnected) return;
      if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
      again.disabled = !!d.running;
      stamp.textContent = d.running ? 'Pulling every source' : d.updated ? `Updated ${bfAgo(d.updated)}, from ${d.sources} feeds` : '';
      if (d.running) timer = setTimeout(show, 6000);
      if (!d.market.length && !d.positions.length) {
        fill(body, h('div', { class: 'card bfempty' }, h('p', { text: d.running ? 'Pulling this week’s news from every source for the first time. It takes about a minute.' : 'No news yet. Press Refresh to pull it.' })));
        return;
      }
      const draw = () => {
        const list = filter ? d.positions.filter((x) => x.symbol === filter) : d.positions;
        fill(body,
          d.indexes.length ? h('div', { class: 'bfidx' }, d.indexes.map((q) => h('div', {}, h('span', { text: q.name }),
            h('b', { text: q.symbol === '^TNX' ? `${q.price.toFixed(2)}%` : q.symbol === '^VIX' ? q.price.toFixed(2) : ['CL=F', 'BTC-USD'].includes(q.symbol) ? price(q.price, q.symbol === 'CL=F' ? 2 : 0) : q.price.toLocaleString('en-US', { maximumFractionDigits: 0 }) }),
            q.change != null ? h('em', { class: tone(q.change), text: spct(q.change / 100, 2) }) : null))) : null,
          d.market.length ? h('section', { class: 'bfsec' }, h('h2', { class: 'bfh2', text: 'The market' }),
            bfLink(d.market[0], 'bfhero', bfImg(d.market[0], 'wide'), h('div', { class: 'bftext' }, bfMeta(d.market[0]), h('h3', { text: d.market[0].title }), h('p', { text: d.market[0].excerpt }))),
            d.market.length > 1 ? h('div', { class: 'bfpair' }, d.market.slice(1).map((x) => bfLink(x, 'bfcard', bfImg(x, 'wide'), h('div', { class: 'bftext' }, bfMeta(x), h('h3', { text: x.title }), h('p', { text: x.excerpt }))))) : null) : null,
          h('section', { class: 'bfsec' }, h('div', { class: 'bfsechead' }, h('h2', { class: 'bfh2', text: 'Latest on your positions' }), helpIcon('Latest on your positions')),
            d.tickers.length > 1 ? h('div', { class: 'chips bfchips' }, h('button', { class: 'chip' + (filter ? '' : ' on'), text: 'All', onclick: () => { filter = null; shown = 24; draw(); } }),
              d.tickers.map((t) => h('button', { class: 'chip' + (filter === t.symbol ? ' on' : ''), text: `${t.symbol} ${t.n}`, onclick: () => { filter = t.symbol; draw(); } }))) : null,
            list.length ? h('div', { class: 'bflist' }, list.slice(0, filter ? list.length : shown).map((x) => bfRow(x, { pos: true })))
              : h('p', { class: 'dim', text: filter ? `No stories on ${filter} this week.` : 'Nothing on your holdings yet.' }),
            !filter && list.length > shown ? h('button', { class: 'btn morerows', text: `Show ${Math.min(24, list.length - shown)} more`, onclick: () => { shown += 24; draw(); } }) : null));
      };
      draw();
      if (jump) { jump = false; const sec = body.querySelectorAll('.bfsec'); const t = sec[sec.length - 1]; if (t) requestAnimationFrame(() => t.scrollIntoView({ block: 'start' })); }
    }
    await show();
  }

  // ---- weekly review (fin/week.py): how the week went, what moved it, the money in and out, the margin, the news ----
  const wkDay = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { weekday: 'short' });
  const wkSpan = (a, b) => {
    const d1 = new Date(a + 'T12:00:00'), d2 = new Date(b + 'T12:00:00');
    const m1 = MON[d1.getMonth()], m2 = MON[d2.getMonth()];
    if (a === b) return `${m1} ${d1.getDate()}`;
    return m1 === m2 ? `${m1} ${d1.getDate()} to ${d2.getDate()}` : `${m1} ${d1.getDate()} to ${m2} ${d2.getDate()}`;
  };
  async function weekPage(page, m) {
    const want = new URLSearchParams(location.search).get('week') || ST.week || '';
    const body = h('div', {}, h('div', { class: 'loading', text: 'Going over the week' }));
    const nav = h('div', { class: 'wknav' });
    const sub = h('p', { class: 'sub', text: 'How the week went against the market and M2, what moved it, what came in and went out, and the news that mattered.' });
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Weekly Review', helpIcon('Weekly Review')), sub), nav), body);
    const d = await api('/api/week' + (want ? '?week=' + encodeURIComponent(want) : '')).catch((e) => ({ error: e.message }));
    if (ST.page !== 'week' || !body.isConnected) return;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    if (!d.weeks || !d.weeks.length) { fill(body, h('div', { class: 'card' }, h('p', { class: 'dim', style: 'margin:0', text: 'No full week of history yet.' }))); return; }
    const go = (w) => { ST.week = w; history.replaceState(history.state, '', '/week?week=' + w); render(); };
    const i = d.weeks.indexOf(d.week);
    const sel = h('select', { 'aria-label': 'Week', onchange: (e) => go(e.target.value) }, d.weeks.map((w) => {
      const f = new Date(w + 'T12:00:00'); f.setDate(f.getDate() + 4);
      return h('option', { value: w, selected: w === d.week, text: (w === d.weeks[0] && w !== d.default ? 'This week, ' : '') + wkSpan(w, f.toISOString().slice(0, 10)) });
    }));
    fill(nav, h('button', { class: 'btn small', text: 'Older', disabled: i >= d.weeks.length - 1, onclick: () => go(d.weeks[i + 1]) }), sel,
      h('button', { class: 'btn small', text: 'Newer', disabled: i <= 0, onclick: () => go(d.weeks[i - 1]) }));
    if (d.empty) { fill(body, h('div', { class: 'card' }, h('p', { class: 'dim', style: 'margin:0', text: 'No closes in this week yet.' }))); return; }
    sub.textContent = `${d.current ? `This week so far (${wkSpan(d.week, d.end)})` : `The week of ${wkSpan(d.week, d.end)}`}, from the close on ${wkDay(d.start)} ${shortDate(d.start)}.`;
    if (d.week === d.default && !(ST.peek && !ST.peek.show)) { ST.peek = { show: false }; api('/api/week-seen', { json: { week: d.week } }).catch(() => {}); }

    // the headline numbers
    const best = d.days.reduce((a, b) => (!a || b.ret > a.ret ? b : a), null), worst = d.days.reduce((a, b) => (!a || b.ret < a.ret ? b : a), null);
    const vs = (b) => { if (!isNum(b.ret) || !isNum(d.ret)) return 'Incomplete'; const gap = d.ret - b.ret; return `you ${Math.abs(gap * 100).toFixed(1)} pts ${gap >= 0 ? 'ahead' : 'behind'}`; };
    const tiles = h('div', { class: 'grid g6' },
      tile('Your return', spct(d.ret, 1), tone(d.ret), CENSOR ? 'after money in and out' : `${smoney(d.gain, 0)} after money in and out`),
      d.bench.map((b) => tile(b.label, spct(b.ret, 1), tone(b.ret), CENSOR || !isNum(b.gain) ? vs(b) : `${smoney(b.gain, 0)} on your money`)),
      tile('M2 fund (Hypothetical)', isNum(d.m2) ? spct(d.m2, 2) : '-', '', !isNum(d.m2) ? 'no reading' : CENSOR || !isNum(d.m2_gain) ? vs({ ret: d.m2 }) : `${smoney(d.m2_gain, 0)} just to keep up`),
      d.days.length > 1 ? tile('Best day', spct(best.ret, 1), tone(best.ret), `${wkDay(best.d)} ${shortDate(best.d)}`) : null,
      d.days.length > 1 ? tile('Worst day', spct(worst.ret, 1), tone(worst.ret), `${wkDay(worst.d)} ${shortDate(worst.d)}`) : null);

    // day by day, and what moved it
    const daysBox = h('div', { class: 'chart' });
    requestAnimationFrame(() => barChart(daysBox, { labels: d.days.map((x) => wkDay(x.d)), values: d.days.map((x) => x.ret), fmt: (v) => spct(v, 2), yfmt: (t) => spct(t, 0),
      colorFn: (v) => (v >= 0 ? 'var(--up)' : 'var(--down)'), name: 'Return', toneTip: true, height: 220,
      tipTitle: (k) => `${wkDay(d.days[k].d)} ${shortDate(d.days[k].d)}`, extraTip: (k) => (CENSOR ? [] : [{ label: 'Gain', value: smoney(d.days[k].gain, 0), cls: tone(d.days[k].gain) }]) }));
    const up = d.movers.filter((x) => x.gain > 0).slice(0, 6), down = d.movers.filter((x) => x.gain < 0).slice(-6).reverse();
    const mrow = (x) => h('div', { class: 'row click', onclick: () => openSymbol(x.symbol) },
      h('div', { class: 'l' }, h('div', { class: 'sym', text: x.symbol }), h('div', { class: 'name', text: x.name || '' })),
      h('div', { class: 'r' }, h('div', { class: tone(x.gain), text: smoney(x.gain, 0) }), isNum(x.move) ? h('div', { class: 'faint', style: 'font-size:12px', text: `stock ${spct(x.move, 1)}` }) : null));
    const moved = card('What moved it',
      h('div', { class: 'wkmovers' },
        h('div', {}, h('div', { class: 'wkcol', text: 'Helped' }), up.length ? h('div', { class: 'rows' }, up.map(mrow)) : h('p', { class: 'dim', text: 'Nothing rose.' })),
        h('div', {}, h('div', { class: 'wkcol', text: 'Hurt' }), down.length ? h('div', { class: 'rows' }, down.map(mrow)) : h('p', { class: 'dim', text: 'Nothing fell.' }))),
      h('div', { class: 'kv wkrest' }, h('span', { text: 'Options, interest and the rest' }), h('span', { class: tone(d.rest), text: smoney(d.rest, 0) })));

    // money in and out, the margin
    const kv = (a, v, cls) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', { class: cls || '', text: v }));
    const mo = d.money;
    const money1 = card('Money in and out',
      m.sells_options || mo.premium ? kv('Option premium, less buy-backs', smoney(mo.premium, 0), tone(mo.premium)) : null,
      kv('Dividends', money(mo.dividends, 0), mo.dividends ? 'up' : ''),
      mo.interest_in ? kv('Interest earned', money(mo.interest_in, 0), 'up') : null,
      kv('Margin interest', money(mo.margin_interest, 0), mo.margin_interest ? 'down' : ''),
      kv('Bought', money(mo.bought, 0)), kv('Sold', money(mo.sold, 0)),
      kv('Money put in or taken out', smoney(d.net_in, 0)));
    const arrow = (a, b, f) => `${f(a)} to ${f(b)}`;
    const lev = (v) => (isNum(v) ? v.toFixed(2) + 'x' : '-');
    const margin1 = !(ST.model || {}).margin_on ? null : card('Margin and leverage',
      d.margin.map((x) => kv(`Cushion${d.margin.length > 1 ? ', ' + accountText(x) : ''}`, arrow(x.cushion_start, x.cushion_end, (v) => money(v, 0)), tone(x.cushion_end - x.cushion_start))),
      kv('Margin loan', arrow(d.loan_start, d.loan_end, (v) => money(v, 0)), tone(d.loan_start - d.loan_end)),
      kv('Leverage, all accounts', arrow(d.leverage_start, d.leverage_end, lev), tone((d.leverage_start || 0) - (d.leverage_end || 0))),
      d.margin.length ? h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: 'The cushion at the start is worked out like the Margin page’s estimate, at today’s maintenance rates.' }) : null,
      h('div', { class: 'cardfoot' }, h('a', { class: 'btn small', href: '/risk', text: 'Margin' })));

    // the news that mattered, and what is coming
    const stories = card('Top stories that week',
      d.stories.length ? h('div', { class: 'bflist' }, d.stories.map((x) => bfRow(x, { compact: true })))
        : h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'The Briefing keeps a week of news, so older weeks have no stories. Open the Briefing once to start collecting them.' }),
      h('div', { class: 'cardfoot' }, h('a', { class: 'btn small', href: '/briefing', text: 'Open the Briefing' })));
    const same = h('section', { class: 'block' }, h('div', { class: 'card' }, ht('Same money, somewhere else'),
      sameMoney({ ret: d.ret, gain: d.gain }, d.bench.filter((b) => isNum(b.gain)).map((b) => ({ label: `All in the ${b.label}`, sub: b.symbol, ret: b.ret, gain: b.gain, beat: b.beat })),
        isNum(d.m2_gain) ? { ret: d.m2, gain: d.m2_gain, beat: d.gain - d.m2_gain } : null, `Your money at the start${d.net_in ? ' and what you put in' : ''}`)));
    fill(body, tiles, same,
      h('section', { class: 'block grid g2 stack' }, card('Day by day', daysBox), moved),
      h('section', { class: 'block' + (margin1 ? ' grid g2 stack' : '') }, money1, margin1),
      h('section', { class: 'block grid g2 stack' }, stories, comingCard(m)),
      m.sells_options ? h('p', { class: 'wkfoot' }, h('a', { class: 'btn', href: '/options', text: 'This week’s options menu' })) : null);
  }

  // ---- the same money somewhere else: you against the same money in the S&P 500, the Nasdaq-100 and an M2 fund
  // (fin/week.py same_money). Used by the Weekly Review and NFA Advising.
  function sameMoney(you, rows, m2, span) {
    const vals = [you.gain, ...rows.map((r) => r.gain), m2 ? m2.gain : null].filter(isNum);
    const top = Math.max(1, ...vals.map(Math.abs));
    const bar = (v) => h('div', { class: 'smbar' }, h('i', { class: v >= 0 ? 'up' : 'down', style: `width:${Math.max(1.5, (Math.abs(v) / top) * 100).toFixed(1)}%` }));
    const row = (label, sub, ret, gain, vs, cls) => h('div', { class: 'smrow' + (cls ? ' ' + cls : '') },
      h('div', { class: 'sml' }, h('b', { text: label }), sub ? h('span', { text: sub }) : null),
      h('div', { class: 'smret ' + tone(ret), text: isNum(ret) ? spct(ret, ret && Math.abs(ret) < 0.01 ? 2 : 1) : '-' }),
      h('div', { class: 'smgain' }, h('div', { class: tone(gain), text: isNum(gain) ? smoney(gain, 0) : 'Incomplete' }), isNum(gain) ? bar(gain) : null),
      h('div', { class: 'smvs' }, vs || ''));
    const vs = (beat) => (!isNum(beat) ? 'a price is missing on a day money moved' : CENSOR ? (beat >= 0 ? 'you did better' : 'better than you')
      : beat >= 0 ? h('span', { class: 'up', text: `you made ${money(beat, 0)} more` }) : h('span', { class: 'down', text: `${money(-beat, 0)} more than you` }));
    const out = [h('div', { class: 'smhead' }, h('span', { text: span || '' }), h('span', { text: 'Return' }), h('span', { text: 'On your money' }), h('span', {})),
      row('You', 'what really happened', you.ret, you.gain, null, 'you'),
      ...rows.map((r) => row(r.label, r.sub, r.ret, r.gain, vs(r.beat)))];
    if (m2) out.push(row('An M2 fund (Hypothetical)', 'grows with the dollar supply', m2.ret, m2.gain, vs(m2.beat), 'm2'));
    if (m2 && isNum(m2.gain) && isNum(m2.beat)) {
      const real = isNum(you.ret) && isNum(m2.ret) ? (1 + you.ret) / (1 + m2.ret) - 1 : null;
      const ahead = m2.beat >= 0;
      out.push(h('div', { class: 'smnote ' + (ahead ? 'up' : 'down') },
        h('b', { text: ahead ? `Real gain after M2: ${CENSOR ? spct(real, 2) : smoney(m2.beat, 0)}` : `Short of M2 by ${CENSOR ? spct(-real, 2) : money(-m2.beat, 0)}` }),
        h('span', { text: ` M2, the dollars in checking, savings and money market accounts, grew ${spct(m2.ret, 2)}, so each dollar became that much smaller a slice of all dollars. `
          + (ahead ? `${CENSOR ? 'Part' : money(Math.max(m2.gain, 0), 0)} of your gain only kept your slice the same; the rest made you richer in real terms.`
            : 'Your money didn’t keep its slice: in real terms you got poorer, even if the number went up.') })));
    }
    return h('div', { class: 'smtable' }, ...out);
  }

  // ---- the weekly review on Home, once: from the end of a week until you open it or dismiss it ----------------
  function weekPeek() {
    const box = h('div', { class: 'wkpeek' });
    box.hidden = true;
    const seen = (w) => { ST.peek = { show: false }; api('/api/week-seen', { json: { week: w } }).catch(() => {}); };
    const show = (d) => {
      const voo = d.bench.find((b) => b.symbol === 'VOO');
      const big = d.movers.slice(0, 3).map((x) => x.symbol).join(', ');
      fill(box, h('div', { class: 'card wkpeekcard' },
        h('div', { class: 'wkph' }, h('div', {}, h('div', { class: 'label', text: 'Last week' }), h('b', { text: wkSpan(d.week, d.end) })),
          h('button', { class: 'linkbtn faint', type: 'button', text: 'Dismiss', onclick: () => { seen(d.week); box.remove(); } })),
        h('div', { class: 'wkpnums' },
          h('div', {}, h('span', { text: 'You' }), h('b', { class: tone(d.ret), text: spct(d.ret, 1) }), h('em', { class: tone(d.gain), text: CENSOR ? '' : smoney(d.gain, 0) })),
          ...d.bench.map((b) => h('div', {}, h('span', { text: b.label }), h('b', { class: tone(b.ret), text: spct(b.ret, 1) }), h('em', { text: CENSOR ? '' : `same money ${smoney(b.gain, 0)}` }))),
          isNum(d.m2) ? h('div', {}, h('span', { text: 'M2 fund (Hypothetical)' }), h('b', { text: spct(d.m2, 2) }), h('em', { text: CENSOR || !isNum(d.m2_gain) ? '' : `to keep up ${smoney(d.m2_gain, 0)}` })) : null),
        h('p', { class: 'wkpline', text: (isNum(voo?.beat) && !CENSOR ? (voo.beat >= 0 ? `You made ${money(voo.beat, 0)} more than the same money in the S&P 500. ` : `The same money in the S&P 500 would have made ${money(-voo.beat, 0)} more. `) : '')
          + (big ? `Moved it most: ${big}.` : '') }),
        h('a', { class: 'btn small primary', href: '/week?week=' + d.week, onclick: () => seen(d.week), text: 'Open the weekly review' })));
      box.hidden = false;
    };
    if (ST.peek && !ST.peek.show) return box;
    const gen = ST.portfolioGen;
    (ST.peek ? Promise.resolve(ST.peek) : api('/api/week-peek').catch(() => ({ show: false }))).then((d) => { if (gen !== ST.portfolioGen) return; ST.peek = d; if (d.show && box.isConnected) show(d); });
    return box;
  }

  // ---- Basis Advising (fin/advice.py, with the report card from analysisParts): common-sense reads of your own
  // numbers. Not financial advice. The reads are opt in (Data and Settings); the report card is always there.
  const TONE_TAG = { act: ['bad', 'Worth acting on'], watch: ['est', 'Watch'], good: ['good', 'Going well'], info: ['', 'Idea'] };
  function nfaCard(m) {
    const on = !!m.nfa_advising;
    const sw = h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'Basis Advising reads',
      onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
        try { await api('/api/nfa-advising', { json: { on: !on } }); await load(true); render(); }
        catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    return card('Basis Advising reads',
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'Turn this on and Basis Advising adds common-sense reads of your own accounts to your report card: how they did against the same money in the S&P 500, the Nasdaq-100 and M2, what stands out (leverage, one big bet, weak holdings, idle cash), each account against the S&P 500, and a place to try mixes like adding Bitcoin on your own history. Not financial advice: Basis does the arithmetic, and doesn’t know your goals, taxes or life.' }), sw));
  }
  function adviceExplore(d, m) {
    const p = m.performance || {}, hs = m.history || {};
    const dates = d.dates || [], n = dates.length, bench = p.bench || {};
    if (!n || p.index?.length !== n || hs.value?.length !== n || hs.flow?.length !== n || (hs.dates && (hs.dates.length !== n || hs.dates.some((day, i) => day !== dates[i])))) return null;
    // Prices can be carried forward on a day without a quote. Keep the gap, and take the full move at the next quote.
    const odd = new Set(p.odd || []), gaps = {}, R = {};
    for (const [key, b] of Object.entries({ you: { px: p.index }, voo: bench.VOO, qqqm: bench.QQQM, btc: { px: d.btc_px, missing: Array.isArray(d.btc_missing) ? d.btc_missing : [] }, m2: bench.M2 })) {
      const missing = new Set(b?.missing || []);
      let last = null;
      gaps[key] = dates.map((day, i) => missing.has(day) || !isNum(b?.px?.[i]) || b.px[i] <= 0);
      R[key] = dates.map((day, i) => {
        if (gaps[key][i]) return 0;
        const v = b.px[i], change = last ? v / last - 1 : 0;
        last = v;
        return change;
      });
    }
    const st = ST.adviceMix || (ST.adviceMix = { btc: 10, voo: 0, qqqm: 0, cash: 0, range: '3Y' });
    const box = h('div', { class: 'chart' }), legend = h('div', { class: 'legend' }), stats = h('div', {});
    const slider = (k, label) => {
      const out = h('b', { text: st[k] + '%' });
      const inp = h('input', { type: 'range', min: 0, max: 100, step: 5, value: st[k], 'aria-label': label, oninput: (e) => {
        st[k] = +e.target.value;
        const others = ['btc', 'voo', 'qqqm', 'cash'].filter((x) => x !== k);
        let over = others.reduce((a, x) => a + st[x], 0) + st[k] - 100;
        for (const x of others) { if (over <= 0) break; const cut = Math.min(st[x], over); st[x] -= cut; over -= cut; }
        sliders.forEach((s) => { s.inp.value = st[s.k]; s.out.textContent = st[s.k] + '%'; });
        rest.textContent = `${100 - st.btc - st.voo - st.qqqm - st.cash}%`;
        draw();
      } });
      return { k, inp, out, el: h('label', { class: 'mixrow' }, h('span', { text: label }), inp, out) };
    };
    const sliders = [slider('btc', 'Bitcoin'), slider('voo', 'S&P 500 (VOO)'), slider('qqqm', 'Nasdaq-100 (QQQM)'), slider('cash', 'Cash, earning nothing')];
    const rest = h('b', { text: `${100 - st.btc - st.voo - st.qqqm - st.cash}%` });
    const chips = h('div', { class: 'chips' }, ['1Y', '3Y', 'All'].map((k) => h('button', { class: 'chip' + (st.range === k ? ' on' : ''), text: k, onclick: (e) => {
      st.range = k; chips.querySelectorAll('.chip').forEach((c) => c.classList.toggle('on', c === e.target)); draw(); } })));
    function draw() {
      const back = { '1Y': 365, '3Y': 1095 }[st.range];
      const cut = back ? new Date(Date.parse(m.today || dates[n - 1]) - back * 864e5).toISOString().slice(0, 10) : '';
      const i0 = Math.max(0, dates.findIndex((x) => x >= cut));
      const w = { you: (100 - st.btc - st.voo - st.qqqm - st.cash) / 100, btc: st.btc / 100, voo: st.voo / 100, qqqm: st.qqqm / 100, cash: st.cash / 100 };
      const active = Object.keys(w).filter((k) => k !== 'cash' && w[k] > 0);
      const mixGap = dates.map((day, i) => active.some((k) => gaps[k][i]));
      // As in btc_mixes, defer a rebalance until all its holdings have prices.
      const mixR = [0];
      let parts = { ...w }, due = false;
      for (let i = i0 + 1; i < n; i++) {
        due = due || dates[i].slice(0, 7) !== dates[i - 1].slice(0, 7);
        if (due && !mixGap[i - 1]) {
          const t = Object.values(parts).reduce((a, b) => a + b, 0);
          parts = Object.fromEntries(Object.keys(w).map((k) => [k, t * w[k]]));
          due = false;
        }
        const before = Object.values(parts).reduce((a, b) => a + b, 0);
        for (const k of active) parts[k] *= 1 + R[k][i];
        mixR.push(Object.values(parts).reduce((a, b) => a + b, 0) / before - 1);
      }
      // A missing price at a cash flow makes the amount bought or sold unknowable.
      const yrs = Math.max((new Date(dates[n - 1]) - new Date(dates[i0])) / 3.15576e10, 1 / 365);
      const series = [], rowsM = [];
      const add = (name, color, change, gap, style = {}) => {
        const actual = name === 'You';
        const incomplete = gap[i0] || gap[n - 1] || (!actual && gap.some((bad, i) =>
          bad && i > i0 && i < n - 1 && Math.abs(hs.flow[i]) > 0.005));
        let g = 1, pk = 1, worst = 0, v = hs.value[i0];
        const rs = [], values = [v];
        for (let i = i0 + 1; i < n; i++) {
          const r = change(i);
          g *= 1 + r;
          v = actual ? hs.value[i] : v * (1 + r) + (hs.flow[i] || 0);
          values.push(!actual && gap[i] ? null : v);
          if (gap[i]) continue;
          pk = Math.max(pk, g); worst = Math.min(worst, g / pk - 1);
          if (!gap[i - 1] && !odd.has(dates[i])) rs.push(r);
        }
        if (worst > -5e-4) worst = 0;
        const mean = rs.reduce((a, b) => a + b, 0) / (rs.length || 1);
        const vol = rs.length ? Math.sqrt(rs.reduce((a, b) => a + (b - mean) ** 2, 0) / rs.length * 252) : null;
        const metrics = gap[i0] || gap[n - 1] ? {} : { ann: yrs >= 1 ? g ** (1 / yrs) - 1 : g - 1, worst, vol };
        rowsM.push([name, metrics, actual ? hs.value[n - 1] : incomplete ? null : v]);
        if (actual || !incomplete) series.push({ name, color, values, gaps: true, ...style });
      };
      add('You', 'var(--s-you)', (i) => R.you[i], gaps.you);
      add('The mix', 'var(--accent-hi)', (i) => mixR[i - i0], mixGap);
      add('All in VOO', 'var(--s-voo)', (i) => R.voo[i], gaps.voo, { dot: true });
      add('An M2 fund (Hypothetical)', 'var(--s-m2)', (i) => R.m2[i], gaps.m2, { dash: true });
      fill(legend, series.map((s) => h('span', {}, s.dash ? h('i', { class: 'dash', style: `background:repeating-linear-gradient(90deg, ${s.color} 0 4px, transparent 4px 7px)` }) : mkKey(s.color), s.name)));
      lineChart(box, { dates: dates.slice(i0), series, height: 280, label: 'Your money in a different mix', titleFmt: (dd) => longDate(dd) });
      const now = (r) => isNum(r[2]) ? money(r[2], 0) : 'Incomplete';
      const fall = (v) => (v && Math.abs(v) < 0.01 ? pct(v, 1) : pct(v, 0));
      fill(stats, h('div', { class: 'opt-table tlwide' }, table([
        { label: '', get: (r) => h('b', { text: r[0] }) },
        { label: yrs >= 1 ? 'A year' : 'So far', r: true, cls: (r) => tone(r[1].ann), get: (r) => spct(r[1].ann, 1) },
        { label: 'Worst fall', r: true, get: (r) => fall(r[1].worst) },
        { label: 'Swings (volatility)', r: true, get: (r) => pct(r[1].vol, 0) },
        { label: 'Your money now', r: true, get: now }], rowsM, { sort: false })),
        h('div', { class: 'tlrows' }, rowsM.map((r) => h('div', { class: 'tlrow' }, h('div', { class: 'tltop' },
          h('div', {}, h('div', { text: r[0] }), fsub(`worst fall ${fall(r[1].worst)}, swings ${pct(r[1].vol, 0)}${!isNum(r[2]) ? ', incomplete' : CENSOR ? '' : `, now ${now(r)}`}`)),
          h('div', { class: 'tlnum' }, h('b', { class: tone(r[1].ann), text: spct(r[1].ann, 1) }), h('span', { text: yrs >= 1 ? 'a year' : 'so far' })))))),
        rowsM.some((r) => !isNum(r[2])) ? h('p', { class: 'note', text: 'Incomplete lines are left off the chart. A price is missing at the start, at the end or on a day money moved.' }) : null,
        h('p', { class: 'note', text: `From ${shortDate(dates[i0])}. "You" includes your whole portfolio and its loans. The mix starts with the same amount and follows the same deposits and withdrawals. Past returns do not predict future results.` }));
    }
    requestAnimationFrame(draw);
    return h('div', { class: 'card', id: 'explore' }, h('div', { class: 'panel-head ahead' }, ht('Try a different mix', 'Try a different mix'), chips),
      h('div', { class: 'mixgrid' }, h('div', { class: 'mixctl' }, ...sliders.map((s) => s.el), h('div', { class: 'mixrow rest' }, h('span', { text: 'Your portfolio, as it was' }), h('i'), rest))),
      legend, box, stats);
  }
  async function advicePage(page, m) {
    const on = !!m.nfa_advising, parts = analysisParts(m);
    const slot = () => h('div', {});
    const S = { read: slot(), same: slot(), takes: slot(), accts: slot(), mix: slot() };
    const when = h('span', {});
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Basis Advising', helpIcon('Basis Advising')),
      h('p', { class: 'sub', text: 'How your accounts are doing against the same money in the S&P 500, the Nasdaq-100 and M2, what stands out, your report card, and a place to try other mixes on your own history.' }))),
      S.read, parts.report ? h('section', { class: 'block' }, parts.report) : null, S.same, S.takes, parts.vs || null, S.accts, parts.holdings || null, S.mix,
      h('div', { class: 'nfa' }, h('b', { text: 'Not financial advice.' }),
        h('span', { text: ' Basis Advising is arithmetic on the accounts you linked, said plainly. It doesn’t know your goals, your taxes, your job, your debts or when you need the money, which is most of what a real adviser asks about. Past returns are not a forecast, grades are rules of thumb, and a take is a second look, not an instruction. Decisions, and their results, are yours.' }), when));
    if (parts.drawChart) requestAnimationFrame(parts.drawChart);
    if (!on) { fill(S.read, h('section', { class: 'block' }, nfaCard(m))); return; }
    fill(S.read, h('div', { class: 'loading', text: 'Reading your accounts' }));
    const gen = ST.portfolioGen;
    const d = ST.advice || await api('/api/advice' + (ST.refreshAdvice ? '?refresh=1' : '')).catch((e) => ({ error: e.message }));
    if (gen !== ST.portfolioGen || ST.page !== 'advice' || !S.read.isConnected) return;
    if (d.error) { fill(S.read, h('div', { class: 'alert bad', text: d.error })); return; }
    if (d.on === false) {
      await load();
      if (!S.read.isConnected) return;
      if (!ST.model?.nfa_advising) render();
      else fill(S.read, h('p', { class: 'dim', text: 'Advising is unavailable. Try again after refreshing.' }));
      return;
    }
    ST.advice = d; ST.refreshAdvice = false;
    setTimeout(() => { if (ST.advice === d) ST.advice = null; }, 5 * 60 * 1000);
    const fact = (f) => { const [label, v, kind] = f; return h('div', { class: 'kv' }, h('span', { text: label }),
      h('span', { class: kind === 'smoney' ? tone(v) : '', text: kind === 'money' ? money(v, 0) : kind === 'smoney' ? smoney(v, 0) : kind === 'pct' ? pct(v, 0) : String(v) })); };
    const takeCard = (x) => h('div', { class: 'card take ' + x.tone },
      h('div', { class: 'takeh' }, h('h3', { text: x.account_id == null ? x.title : `${accountText(x)} · ${x.title}` }), h('span', { class: 'tag ' + TONE_TAG[x.tone][0], text: TONE_TAG[x.tone][1] })),
      h('p', { class: 'taket', text: x.text }),
      x.facts.length ? h('div', { class: 'takef' }, x.facts.map(fact)) : null,
      x.link ? h('div', { class: 'cardfoot' }, x.link.href[0] === '#'
        ? h('button', { class: 'btn small', type: 'button', text: x.link.text, onclick: () => { const el = $(x.link.href); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' }); } })
        : h('a', { class: 'btn small', href: x.link.href, text: x.link.text })) : null);
    // the scorecard: a period at a time
    const per = ST.advicePer && d.scorecard.find((r) => r.key === ST.advicePer) ? ST.advicePer : (d.scorecard[0] || {}).key;
    const scoreBox = h('div', {});
    const scoreChips = h('div', { class: 'chips' }, d.scorecard.map((r) => h('button', { class: 'chip' + (r.key === per ? ' on' : ''), text: r.label, onclick: (e) => {
      ST.advicePer = r.key; scoreChips.querySelectorAll('.chip').forEach((c) => c.classList.toggle('on', c === e.target)); showScore(r); } })));
    const showScore = (r) => fill(scoreBox, sameMoney(r.you,
      [['VOO', 'All in the S&P 500', 'VOO'], ['QQQM', 'All in the Nasdaq-100', 'QQQM']].filter(([k]) => r[k]).map(([k, label, sub]) => ({ label, sub, ret: r[k].ret, gain: r[k].gain, beat: r[k].beat })),
      r.M2 ? { ret: r.M2.ret, gain: r.M2.gain, beat: r.M2.beat } : null, `From ${shortDate(r.from)}${r.so_far ? ', so far' : ''}${r.years >= 1.5 ? `, ${spct(r.you.annual, 1)} a year for you` : ''}`));
    const cur = d.scorecard.find((r) => r.key === per);
    if (cur) showScore(cur);
    const n = (t) => d.takes.filter((x) => x.tone === t).length;
    const acctSpan = (a) => (a.full_year ? 'last 12 months' : `so far, since ${shortDate(a.from)}`)
      + (a.odd.length ? `, ${a.odd.length} day${a.odd.length > 1 ? 's' : ''} that jumped more than prices do held flat` : '');
    const whole = (v) => (isNum(v) ? smoney(v, 0) : 'Incomplete');
    const acctCols = [
      { label: 'Account', get: (a) => h('div', {}, h('div', { text: accountText(a) }), fsub(acctSpan(a))) },
      { label: 'Return', r: true, cls: (a) => tone(a.ret), get: (a) => (isNum(a.ret) ? spct(a.ret, 1) : 'Incomplete') },
      { label: 'VOO', r: true, get: (a) => spct(a.voo, 1) },
      { label: 'You made', r: true, cls: (a) => tone(a.gain), get: (a) => whole(a.gain) },
      { label: 'Same money in VOO', r: true, get: (a) => whole(a.voo_gain) },
      { label: 'You against it', r: true, cls: (a) => tone(a.beat), get: (a) => whole(a.beat) }];
    fill(S.read, h('section', { class: 'block' }, h('div', { class: 'card nfahero' }, h('div', {}, h('div', { class: 'label', text: 'The read' }), h('p', { class: 'nfaverdict', text: d.verdict })),
      h('div', { class: 'nfacount' }, [['act', 'Worth acting on'], ['watch', 'Watch'], ['good', 'Going well']].map(([t, l]) => h('div', { class: t }, h('b', { text: String(n(t)) }), h('span', { text: l })))))));
    if (d.scorecard.length) fill(S.same, h('section', { class: 'block' }, h('div', { class: 'card' }, h('div', { class: 'panel-head ahead' }, ht('Same money, somewhere else', 'Same money, somewhere else'), scoreChips), scoreBox)));
    fill(S.takes, h('section', { class: 'block takes' }, ...d.takes.map(takeCard)));
    if (d.accounts.length) fill(S.accts, h('section', { class: 'block' }, h('div', { class: 'card' }, ht('Each account against the S&P 500'),
      h('div', { class: 'opt-table tlwide' }, table(acctCols, d.accounts, { sort: false })),
      h('div', { class: 'tlrows' }, d.accounts.map((a) => h('div', { class: 'tlrow' }, h('div', { class: 'tltop' },
        h('div', {}, h('div', { text: accountText(a) }), fsub(`${acctSpan(a)}, VOO ${spct(a.voo, 1)}${CENSOR ? '' : `, you made ${whole(a.gain)}`}`)),
        h('div', { class: 'tlnum' }, h('b', { class: tone(a.ret), text: spct(a.ret, 1) }), h('span', { class: tone(a.beat), text: CENSOR ? '' : `${whole(a.beat)} vs VOO` })))))),
      h('p', { class: 'note', text: 'Return is per dollar over time, so money moved in or out (between your own accounts too) never counts as a gain. The dollars follow when the money was there: a fall right after a big deposit costs more dollars than the percent suggests, so an account can be up in percent and down in dollars. Same money in VOO: the account’s value at the start and every deposit since, grown at VOO’s pace instead.' }))));
    fill(S.mix, h('section', { class: 'block' }, adviceExplore(d, m)));
    when.textContent = ` Read ${new Date(d.at).toLocaleString()}.`;
    if (location.hash === '#explore') requestAnimationFrame(() => { const el = $('#explore'); if (el) el.scrollIntoView({ block: 'start' }); });
  }

  // ---- symbol sheet -------------------------------------------------------------------------------------------
  const sheet = $('#sheet'), back = $('#sheetBack');
  function closeSheet() { sheet.hidden = true; back.hidden = true; hideTip(); }
  back.addEventListener('click', closeSheet);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeSheet(); });
  function openSheet(...kids) {
    delete sheet.dataset.symbol;
    sheet.classList.remove('wide');
    fill(sheet, h('button', { class: 'btn small close', text: 'Close', onclick: closeSheet }), ...kids);
    sheet.hidden = false; back.hidden = false; sheet.scrollTop = 0;
  }
  async function openSymbol(sym) {
    const pending = h('div', { class: 'loading', text: 'Loading ' + sym });
    openSheet(pending);
    const d = await api('/api/symbol?s=' + encodeURIComponent(sym)).catch((e) => ({ error: e.message }));
    if (sheet.hidden || !pending.isConnected) return;
    if (d.error) { openSheet(h('div', { class: 'alert bad', text: d.error })); return; }
    const p = d.position || {}, q = d.quote || {}, prof = d.profile || {}, inc = d.income_projection || {};
    const unavailable = p.price === null || (!isNum(p.price) && !isNum(q.regularMarketPrice));
    const chartBox = h('div', { class: 'chart' });
    const lots = (p.lots || []).filter((l) => l.qty > (l.wallet ? 1e-10 : 1e-6));
    const held = (p.accounts || []).filter((a) => a.qty > 1e-9), unit = p.class === 'Crypto' ? 'coins' : 'shares';
    openSheet(
      h('div', { class: 'shtop' }, h('h1', { text: sym }), h('a', { class: 'btn small', href: '/stock?s=' + encodeURIComponent(sym), text: 'Full analysis' })),
      h('p', { class: 'sub', text: [p.name || q.longName, prof.sector_name, prof.industry || prof.category].filter(Boolean).join(' · ') }),
      h('div', { class: 'grid g3' },
        h('div', { class: 'card tile' }, h('div', { class: 'label', text: 'Price' }),
          h('div', { class: 'val ' + (q.stale || p.stale ? '' : tone(q.regularMarketChangePercent)), text: unavailable ? 'No price' : price(p.price ?? q.regularMarketPrice) }),
          h('div', { class: 'small', text: unavailable ? '' : p.price_source === 'statement' ? `Statement ${p.price_date}` : p.stale || q.stale ? oldPrice({ ...q, ...p })
            : isNum(q.regularMarketChangePercent) ? spct(q.regularMarketChangePercent / 100, 2) + ' today' : 'Change unknown' }),
          isNum(p.from_ath) ? h('div', { class: 'small', text: p.from_ath > -0.005 ? `At its all-time high (${price(p.ath)})` : `${pct(-p.from_ath, 1)} under its all-time high of ${price(p.ath)} (${shortDate(p.ath_date)})` }) : null),
        tile(unit === 'coins' ? 'Coins you hold' : 'Shares you hold', isNum(p.qty) ? holdingQty(sym, p.qty) : '0', '', !held.length ? 'none held now'
          : held.length === 1 ? `in ${accountText(held[0], held[0].id)}${lots.length > 1 ? `, ${qty(lots.length)} lots` : ''}` : held.map((a) => `${holdingQty(sym, a.qty)} in ${accountText(a, a.id)}`).join(', ')),
        tile('Value', unavailable ? 'No price' : money(p.value, 0), '', !unavailable && isNum(p.weight) ? `${pct(p.weight)} of holdings` : ''),
        tile('Total gain', unavailable ? 'No price' : isNum(p.gain) ? (CENSOR ? spct(p.gain_pct, 1) : smoney(p.gain, 0)) : 'basis unknown', unavailable ? '' : tone(p.gain), (isNum(p.avg_cost) ? `avg cost ${money(p.avg_cost)}` : '') + (isNum(p.vs_m2) ? `${isNum(p.avg_cost) ? ', ' : ''}${m2Word(p.vs_m2)}` : '')),
        tile('Income / yr', money(inc.annual || 0, 0), '', inc.yield ? `yield ${pct(inc.yield, 2)}` : 'no dividend')),
      h('section', { class: 'block' }, card('Price, last year, with your buys and sells', h('div', { class: 'legend' }, h('span', {}, mkKey('var(--s-blue)'), 'Price'), h('span', {}, mkKey('var(--up)', true), 'Buy'), h('span', {}, mkKey('var(--down)', true), 'Sell')), chartBox)),
      held.length ? bfStories(sym, 3, 'In the news') : null,
      lots.length ? h('section', { class: 'block' }, card(`Lots you hold: ${holdingQty(sym, p.qty)} ${unit} in ${lots.length} lot${lots.length === 1 ? '' : 's'}`, table([
        { label: 'Acquired', get: (l) => shortDate(l.date) }, { label: 'How', get: (l) => l.src }, { label: 'Shares', r: true, get: (l) => holdingQty(sym, l.qty) },
        { label: 'Cost', r: true, get: (l) => (isNum(l.cost) ? money(l.cost) : 'unknown') }, { label: 'Per share', r: true, get: (l) => (isNum(l.cost) ? money(l.cost / l.qty) : '') }], lots))) : null,
      h('section', { class: 'block' }, card('Statement log', actTable(d.activity))));
    sheet.dataset.symbol = sym;
    const bars = d.bars.slice(-260);
    const trades = d.activity.filter((a) => a.kind === 'trade' && a.date >= (bars[0] || [''])[0]);
    requestAnimationFrame(() => lineChart(chartBox, { dates: bars.map((b) => b[0]), series: [{ name: 'Close', color: 'var(--s-blue)', values: bars.map((b) => b[1]) }], fmt: (v) => price(v), yfmt: (v, step) => price(v, Math.min(2, stepDec(step))), height: 240,
      markers: trades.slice(0, 120).map((t) => ({ date: t.date, value: t.price, color: t.qty && t.amount < 0 ? 'var(--up)' : 'var(--down)', label: t.amount < 0 ? 'Bought' : 'Sold', text: `${qty(t.qty)} @ ${price(t.price)}` })) }));
  }
  function mkKey(color, dot) { const i = h('i', { class: dot ? 'box' : '' }); i.style.background = color; if (dot) i.style.borderRadius = '50%'; return i; }
  function ringKey(color) { const i = mkKey('transparent', true); i.style.boxShadow = `inset 0 0 0 2px ${color}`; return i; }

  // ---- start --------------------------------------------------------------------------------------------------
  let timer = null;
  // Price changes leave forms and folds mounted. A change of holdings can require new rows.
  // Restore those opened by the reader as the asynchronous cards arrive.
  function redrawPrices() {
    if (editingPrices()) return;
    const old = main.firstElementChild, y = window.scrollY;
    const key = (el) => el.dataset.more || el.className;
    const opened = new Set([...main.querySelectorAll('details[open], [data-more][aria-expanded="true"]')].map(key));
    const height = old?.offsetHeight || 0;
    render();
    const page = main.firstElementChild;
    if (!page) return;
    if (y) page.style.minHeight = height + 'px';
    const restore = () => {
      if (!page.isConnected) { stop(); return; }
      for (const el of page.querySelectorAll('[data-more], details')) {
        if (!el.isConnected || !opened.delete(key(el))) continue;
        if (el.tagName === 'DETAILS') el.open = true;
        else if (el.getAttribute('aria-expanded') !== 'true') el.click();
      }
    };
    const observer = new MutationObserver(restore);
    const stop = () => {
      observer.disconnect();
      page.style.minHeight = '';
      page.removeEventListener('pointerdown', stop, true);
      page.removeEventListener('keydown', stop, true);
    };
    if (opened.size) observer.observe(page, { childList: true, subtree: true });
    page.addEventListener('pointerdown', stop, true);
    page.addEventListener('keydown', stop, true);
    restore();
    window.scrollTo(0, y);
    setTimeout(stop, 8000);
  }
  const pricePage = () => ST.page === 'risk' || ST.page === 'options';
  const editingPrices = () => pricePage() && !!main.querySelector('[data-editing]');
  const markEdit = (e) => {
    if (pricePage() && e.target.matches('input,select,textarea')) e.target.dataset.editing = '1';
  };
  main.addEventListener('input', markEdit, true);
  main.addEventListener('change', markEdit, true);
  const editingTax = () => ST.page === 'tax' && !!$('.taxform[data-dirty]');
  const portfolioPages = ['home', 'positions', 'options', 'advice', 'income', 'bitcoin', 'risk', 'tax', 'week', 'stock', 'assets', 'market', 'doom', 'euphoria'];
  async function refreshView(resumed) {
    if (document.hidden) return;
    if (resumed || portfolioPages.includes(ST.page) || ST.menu || ST.menuP || ST.advice || ST.btc || ST.peek || ST.intra || ST.moves || ST.stackPreview) await load();
    if (document.hidden || !sheet.hidden || (ST.moveEdit && ST.page === 'doom')) return;
    const changed = ST.paintGen !== ST.portfolioGen || (ST.page === 'options' && ST.menu && Date.now() >= ST.menuUntil);
    const page = main.firstElementChild;
    if (pricePage() && !changed && ST.model && page?.updateQuotes) {
      const y = window.scrollY;
      showPriceNote(page, ST.model);
      page.updateQuotes(ST.model);
      if (window.scrollY !== y) window.scrollTo(0, y);
      return;
    }
    if (editingPrices() || document.activeElement?.matches('input,select,textarea')) return;
    if (pricePage() && changed) { redrawPrices(); return; }
    if (!editingTax() && (['home', 'positions', 'tax'].includes(ST.page) || (changed && portfolioPages.includes(ST.page)))) render();
  }
  function schedule() {
    clearTimeout(timer);
    if (document.hidden) return;
    const session = ST.model?.sync?.session;
    timer = setTimeout(async () => {
      await refreshView(false);
      schedule();
    }, session === 'regular' || (['Live', '1D'].includes(ST.range) && session !== 'closed') ? 30000 : ST.model?.estimate ? 60000 : 300000);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshView(true); schedule(); });
  window.addEventListener('pageshow', (e) => { if (e.persisted) refreshView(true); });
  let rz, rw = window.innerWidth;
  window.addEventListener('resize', () => {
    clearTimeout(rz);
    rz = setTimeout(() => {
      if (window.innerWidth === rw) return;
      rw = window.innerWidth;
      if (sheet.hidden && !editingTax() && !editingPrices() && !(ST.page === 'doom' && ST.moveEdit)
          && !['settings', 'activity', 'customize'].includes(ST.page)) {
        if (pricePage()) redrawPrices(); else render();
      }
    }, 200);
  });
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).catch(() => {});
  render();                                          // the loading screen until the first numbers arrive
  load().then(() => { go(location.pathname + location.search, false); schedule(); });
})();
