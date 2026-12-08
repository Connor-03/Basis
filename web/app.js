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
  const isPublic = (n) => !!(n.parentElement && n.parentElement.closest('[data-public]'));
  const scrubText = (root) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: (n) => (isPublic(n) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT) });
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      const t = n.nodeValue;
      if (t && t.indexOf('$') >= 0 && SCRUB.test(t)) { SCRUB.lastIndex = 0; n.nodeValue = t.replace(SCRUB, '$' + HID); }
      SCRUB.lastIndex = 0;
    }
  };
  const pct = (v, dp = 1) => (!isNum(v) ? '-' : (v * 100).toFixed(dp) + '%');
  const spct = (v, dp = 1) => (!isNum(v) ? '-' : (v > 0 ? '+' : '') + (v * 100).toFixed(dp) + '%');
  const qty = (v) => (!isNum(v) ? '-' : CENSOR ? HID : Number.isInteger(Math.round(v * 1e4) / 1e4) ? Math.round(v).toLocaleString('en-US') : v.toLocaleString('en-US', { maximumFractionDigits: 4 }));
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
  const ST = { model: null, page: 'home', range: 'All', mode: 'value', sort: ['value', -1], filter: '', acct: null,
               actFilter: { kind: '', symbol: '', account: '' }, menu: null, setup: null };
  const PAGES = { '/': 'home', '/positions': 'positions', '/options': 'options', '/income': 'income', '/analysis': 'advice',
                  '/risk': 'risk', '/activity': 'activity', '/settings': 'settings', '/market': 'market', '/doom': 'doom', '/euphoria': 'euphoria', '/assets': 'assets', '/customize': 'customize', '/stock': 'stock', '/crystal': 'crystal', '/tax': 'tax', '/briefing': 'briefing', '/week': 'week', '/trade': 'trade', '/advice': 'advice', '/bitcoin': 'bitcoin' };
  const main = $('#main');

  const TAB_OF = { trade: 'options' };              // a subpage lights up its tab in the sidebar
  // the Crystal Ball is part of the Bitcoin tab while that is on
  const tabOf = (pg) => (pg === 'crystal' && ST.model && ST.model.bitcoin_on ? 'bitcoin' : TAB_OF[pg] || pg);
  function go(path, push = true) {
    if (push && location.pathname + location.search !== path) history.pushState({}, '', path);
    ST.page = PAGES[path.split('?')[0]] || 'home';
    const tab = tabOf(ST.page);
    document.querySelectorAll('[data-page]').forEach((a) => a.classList.toggle('on', a.dataset.page === tab));
    closeSheet();
    render();
    main.scrollTop = 0; window.scrollTo(0, 0);
  }
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[href^="/"]');
    if (a && !e.metaKey && !e.ctrlKey && PAGES[a.getAttribute('href').split('?')[0]] !== undefined) { e.preventDefault(); go(a.getAttribute('href')); }
  });
  window.addEventListener('popstate', () => go(location.pathname + location.search, false));
  $('#moreBtn').addEventListener('click', openMore);

  async function load(force) {
    try {
      ST.model = await api('/api/model' + (force ? '?force=1' : ''));
      ST.error = null;
      // opened on a phone at the Tailscale address: the phone setup ticks this off (fin/phone.py seen)
      if (!ST.seenSent && !/^(127\.0\.0\.1|localhost)$/.test(location.hostname) && (ST.model.app || {}).mode === 'desktop') {
        ST.seenSent = true;
        const home = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
        api('/api/phone', { json: { action: 'seen', home_screen: home } }).catch(() => null);
      }
    } catch (e) { ST.error = e.message; }
    syncInfo();
  }
  // stock prices are live from Yahoo 4 AM to 8 PM Eastern on weekdays (fin/market.py session_now); outside that, or when
  // the last refresh is old, the top bar and the Live and 1D charts say so. While prices are paused, holdings are
  // estimated from futures, Bitcoin and Ether (fin/estimate.py): the same places say Estimate or Partial estimate.
  function priceFeed(m) {
    const sy = (m && m.sync) || {}, age = sy.quotes ? Date.now() - new Date(sy.quotes).getTime() : Infinity;
    const e = m && m.estimate;
    if (e && age <= 6 * 60e3) return { live: false, est: true, text: e.kind === 'partial' ? 'Partial estimate' : 'Estimate' };
    if (!sy.session || sy.session === 'closed') return { live: false, text: 'Prices paused' };
    if (age > 6 * 60e3) return { live: false, text: 'Prices delayed' };
    return { live: true, text: '' };
  }
  function pausedNote(m, key) {
    const feed = priceFeed(m);
    if (feed.live) return null;
    const et = new Date(new Date().toLocaleString('en-US', { timeZone: 'America/New_York' })), wd = et.getDay();
    const weekend = wd === 6 || wd === 0 || (wd === 5 && et.getHours() >= 20);
    if (feed.est) {
      const e = m.estimate;
      return h('button', { type: 'button', class: 'paused est inline', 'data-help': 'Estimated prices', 'aria-expanded': 'false' }, h('i'),
        key === '1d' ? 'Ends at 8 PM ET; the estimate since is on Live'
          : e.kind === 'partial' ? `Partial estimate: ${e.n} of ${e.of} holdings` : `Estimate until ${weekend ? 'Monday ' : ''}4 AM ET`);
    }
    return h('button', { type: 'button', class: 'paused inline', 'data-help': 'Live prices', 'aria-expanded': 'false' }, h('i'),
      feed.text === 'Prices paused' ? `Not live until ${weekend ? 'Monday ' : ''}4 AM ET` : 'Not live: prices are late');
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
  const showCensor = () => { censorBtn.classList.toggle('on', CENSOR); censorBtn.setAttribute('aria-pressed', String(CENSOR)); censorBtn.title = CENSOR ? 'Show dollar amounts' : 'Hide dollar amounts'; };
  censorBtn.addEventListener('click', () => {
    CENSOR = !CENSOR;
    try { localStorage.setItem('basis.censor', CENSOR ? 'on' : 'off'); } catch (e) { /* no storage */ }
    showCensor(); hideTip(); closeSheet(); render();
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
        const note = new Notification(n.title, { body: n.body, tag: n.tag || undefined, icon: '/static/icon-192.png' });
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
      if (mu.type === 'characterData') { if (isPublic(mu.target)) continue; const t = mu.target.nodeValue; if (t && t.indexOf('$') >= 0 && SCRUB.test(t)) { SCRUB.lastIndex = 0; mu.target.nodeValue = t.replace(SCRUB, '$' + HID); } SCRUB.lastIndex = 0; }
      else for (const nd of mu.addedNodes) { if (nd.nodeType === 3) { if (isPublic(nd)) continue; const t = nd.nodeValue; if (t && t.indexOf('$') >= 0 && SCRUB.test(t)) { SCRUB.lastIndex = 0; nd.nodeValue = t.replace(SCRUB, '$' + HID); } SCRUB.lastIndex = 0; } else if (nd.nodeType === 1) scrubText(nd); }
    }
  }).observe(document.body, { childList: true, subtree: true, characterData: true });

  // which pages the menu lists: the ones behind a switch only while it is on, the rest unless taken out in Data and
  // settings (Features, Pages in the menu)
  function inMenu(pg, m) {
    if (pg === 'bitcoin') return !!(m && m.bitcoin_on);
    if (pg === 'crystal') return !!(m && m.crystal_on && !m.bitcoin_on);
    if (pg === 'risk' && m && !m.margin_on) return false;
    if (pg === 'tax' && m && m.country && m.country !== 'US') return false;
    return !(m && (m.menu_hidden || []).includes(pg));
  }

  function render() {
    const m = ST.model;
    document.querySelectorAll('#side [data-page]').forEach((a) => { a.hidden = !inMenu(a.dataset.page, m); });
    if (m) document.querySelectorAll('#side [data-page]').forEach((a) => a.classList.toggle('on', a.dataset.page === tabOf(ST.page)));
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
    const fn = { home, positions, options, income, risk, activity, settings, market, doom: doomPage, euphoria: euphoriaPage, assets: assetsPage, customize: customizePage, stock: stockPage, crystal: crystalPage, tax: taxPage, briefing: briefingPage, week: weekPage, trade: tradePage, advice: advicePage, bitcoin: bitcoinPage }[ST.page] || home;
    const page = h('div', { class: 'page' + (['market', 'analysis', 'income', 'options', 'tax', 'briefing', 'week', 'trade', 'advice', 'bitcoin'].includes(ST.page) ? ' mid-w' : '') });
    fill(main, page);
    desktopHooks();
    if (m.app && m.app.mode === 'desktop' && (!m.app.ready || ST.welcome) && ST.page !== 'customize') { welcomePage(page); return; }
    document.body.classList.remove('setup');
    fn(page, m);
    askCalled();
  }

  // ---- charts -------------------------------------------------------------------------------------------------
  const tip = $('#tip');
  function showTip(x, y, title, rows) {
    fill(tip, h('div', { class: 't', text: title }), ...rows.map((r) => {
      const key = h('span'); if (r.color) { const i = h('i'); i.style.background = r.color; key.append(i); } key.append(r.label);
      return h('div', { class: 'r' }, key, h('b', { class: r.cls || '', text: r.value }));
    }));
    tip.hidden = false;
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
    // cfg: {dates, series:[{name,color,values,dash,dot}], fmt, yfmt, height, marks:[{i, v, color}], areas:[{hi, lo, fill}], extraTip(i)}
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
    const ticks = niceTicks(lo, hi); lo = Math.min(lo, ticks[0]); hi = Math.max(hi, ticks[ticks.length - 1]);
    const ystep = ticks.length > 1 ? ticks[1] - ticks[0] : 1, ybig = Math.max(...ticks.map(Math.abs));
    const ylab = ticks.map((t) => (cfg.yfmt || axisMoney)(t, ystep, ybig));
    const padL = Math.max(40, Math.ceil(Math.max(...ylab.map((l) => l.length)) * CHAR_W) + 14);
    const xv = cfg.x || null, plotW = W - padL - padR;
    const [d0, d1] = cfg.xdomain || (xv ? [xv[0], xv[n - 1]] : [0, n - 1]);
    const xs = (v) => padL + (d1 === d0 ? 0 : ((v - d0) / (d1 - d0)) * plotW);
    const x = (i) => xs(xv ? xv[i] : i);
    // a bar strip under the plot (cfg.strip: {values, colors, height, fmt}), sharing the x axis like a volume pane
    const stripH = cfg.strip ? (cfg.strip.height || 56) : 0, stripGap = cfg.strip ? 12 : 0, plotB = H - padB - stripH - stripGap;
    const y = (v) => padT + (1 - (v - lo) / (hi - lo || 1)) * (plotB - padT);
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
    for (const a of cfg.areas || []) {
      // a band between two lines (cfg.areas [{hi, lo, fill}]), drawn wherever both have a value
      let top = [], bot = [];
      const flush = () => { if (top.length > 1) svg.append(s('path', { d: 'M' + top.join('L') + 'L' + bot.reverse().join('L') + 'Z', fill: a.fill })); top = []; bot = []; };
      a.hi.forEach((v, i) => { if (isNum(v) && isNum(a.lo[i])) { top.push(`${x(i).toFixed(1)} ${y(v).toFixed(1)}`); bot.push(`${x(i).toFixed(1)} ${y(a.lo[i]).toFixed(1)}`); } else flush(); });
      flush();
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
      if (isNum(mk.v)) svg.append(s('circle', { cx: x(mk.i), cy: y(clamp(mk.v)), r: mk.r || 4, fill: mk.color, stroke: 'var(--panel)', 'stroke-width': 2 }));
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
      showTip(ev.clientX, ev.clientY, cfg.titleFmt ? cfg.titleFmt(cfg.dates[i], i) : shortDate(cfg.dates[i]),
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
    const vals = cfg.values.map((v) => (isNum(v) ? v : 0)), ref = cfg.line && isNum(cfg.line.value) && cfg.line.value > 0 ? cfg.line : null;
    let lo = Math.min(0, ...vals), hi = Math.max(0, ...vals, ref ? ref.value * 1.08 : 0);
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
    if (ref) {
      svg.append(s('line', { class: 'refline', x1: padL, x2: W - padR, y1: y(ref.value), y2: y(ref.value) }));
      if (ref.label) { const tx = s('text', { class: 'reflabel', x: padL + 4, y: y(ref.value) - 5 }); tx.textContent = ref.label; svg.append(tx); }
    }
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
  function alerts(m) {
    const out = [];
    for (const mg of m.margin || []) {
      if (mg.debt > 0 && (mg.excess < 0 || (mg.drop_to_call != null && mg.drop_to_call < 0.15))) {
        out.push(h('div', { class: 'alert ' + (mg.excess < 0 ? 'bad' : '') }, icon(WARN_ICON),
          h('div', {}, h('b', { text: mg.excess < 0 ? `Margin shortfall about ${money(-mg.excess, 0)}` : `Margin call after a ${pct(mg.drop_to_call, 0)} drop` }),
            ` on ${mg.account} (estimate, buffer ${money(mg.excess, 0)}). `, h('a', { href: '/risk', text: 'Margin details' }))));
      }
    }
    if ((m.snap_loading || []).length) out.push(h('div', { class: 'alert' }, icon(WARN_ICON), h('div', {}, h('b', { text: 'SnapTrade is still gathering your history' }),
      ` for ${m.snap_loading.join(', ')}. Until it is done those holdings show from today. Basis checks every few minutes and fills in the past by itself.`)));
    const gaps = (m.gaps || []).reduce((n, g) => n + (g.shares || []).length, 0);
    if (gaps) out.push(h('div', { class: 'alert' }, icon(WARN_ICON), h('div', {}, `${gaps} holding${gaps > 1 ? 's were' : ' was'} sold without a matching buy in the history. `, h('a', { href: '/settings', text: 'See Data and settings' }))));
    return out;
  }

  const CHART_RANGES = ['Live', '1D', '1W', '1M', '3M', 'YTD', '1Y', '3Y', '5Y', 'All'];
  const chartMode = () => (CENSOR ? 'return' : ST.mode);          // censored, the charts run in percent
  function perfChart(el, m, height) {
    const p = m.performance, hs = m.history;
    if (!p || !p.ready) { el.append(h('div', { class: 'faint', text: 'Upload an export to see your history.' })); return; }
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
    const legend = h('div', { class: 'legend' }, series.map((sr) => { const i = h('i', { class: sr.dash ? 'dash' : sr.dot ? 'dot' : '' }); i.style.background = sr.color; return h('span', {}, i, sr.name); }));
    const box = h('div', { class: 'chart' });
    el.append(controls, legend, box);
    requestAnimationFrame(() => lineChart(box, { dates, series, fmt, yfmt, height: height || 280, label: 'Portfolio value over time',
      sync: { group: 'home', id: 'networth', keys: dayKeys(dates), label: (i) => (chartMode() === 'value' ? ['Net worth', money(series[0].values[i], 0)] : ['You', fmt(series[0].values[i])]) } }));
  }

  const VERDICT_TONE = { 'Strongly overvalued': 'bad', Overvalued: 'bad', 'Fair value': '', Undervalued: 'good', 'Strongly undervalued': 'good' };
  // ---- dashboard pieces ---------------------------------------------------------------------------------------
  const tier = () => (window.innerWidth >= 3000 ? 4 : window.innerWidth >= 2200 ? 3 : window.innerWidth >= 1500 ? 2 : 1);
  function panel(title, link, ...kids) {
    return h('div', { class: 'card panel' },
      h('div', { class: 'panel-head' }, ht(title), link ? h('a', { class: 'more', href: link[0], text: link[1] }) : null), ...kids);
  }
  // ---- "?" beside a section title: how that section works, on hover, keyboard focus or tap ---------------------------
  // Keyed by the section's title (card() and panel() add the icon on their own); a title that changes with the data
  // passes a fixed key to ht(). Each entry is a list of paragraphs.
  const HELP = {
    'Net worth': [
      'Everything in your linked accounts at live prices, cash included and any margin loan taken off, plus the other assets you added in Data and settings. An account switched off there is left out.',
      'The returns are time-weighted: money you add or take out does not count as gain or loss, so they show how the holdings did. The vs M2 row sets each return against the growth of the M2 money supply over the same days. Above zero you kept ahead of the new money being created; under it you lost ground even when the return is positive.',
      'Gain is net worth minus the money you put in, less what you took out, since the first day the history shows money in an account.'],
    'Holdings map': [
      'Each box is a holding, sized by its value across all accounts. Color is today’s move, the total gain, or how far the price is under its all-time high, depending on the button. Small positions fold into one Other box.'],
    'Margin buffer': [
      'An estimate at live prices of the room before a margin call: what the margin account is worth after the loan, minus the maintenance the broker requires.',
      'Maintenance adds up each holding’s rate: the broker’s own rate where you entered one (Data and settings, Margin rates per stock), 25% for the rest, 25% times the leverage for leveraged funds and 100% for stocks under $3. A short put holds its full strike as cash. If you lined the estimate up with your broker on the Margin page, the estimated rates are scaled to match.',
      'A call after a drop of: how far everything in the account would have to fall together for the buffer to reach zero. Your broker’s own number is the one that counts.'],
    'Accounts': [
      'Each account’s value: holdings at live prices plus cash, less any margin loan, with today’s change and the last 90 trading days. A transfer you logged between your own accounts shows as on the way until it lands, so net worth does not dip while it moves.',
      'An account switched off in Data and settings is left out of every number in Basis, as if it did not exist. It keeps syncing, so switching it back on brings it back up to date.'],
    'Biggest moves today': ['The holdings with the largest dollar change today across all your accounts, at live prices.'],
    'Coming up': ['The next three weeks: dividend payments (marked estimate when the company has not declared one yet and the date comes from its past schedule), earnings dates, your options that expire, and Fed rate decisions.'],
    'Income': [
      'The next 12 months: dividends from the shares you hold at each holding’s current rate, option premium at the pace of the last 12 months, less margin interest on today’s loan at today’s rate.',
      'Years marked * are projected the same way, with each holding’s own dividend growth.'],
    'What you own': [
      'By type groups holdings by what they are. Bitcoin & Equivalents is Bitcoin, Bitcoin funds and companies that keep Bitcoin as their treasury; other coins and their equivalents are Crypto & Equivalents.',
      'Sectors look through funds to what they hold, so a Nasdaq-100 fund adds to Technology and the rest in its own weights. Moves with bitcoin is the share of your holdings whose price has moved closely with Bitcoin’s.'],
    'Options this week': ['Ideas for options expiring this Friday that pass your rules (Data and settings, Options menu rules): covered calls on lots of 100 shares and cash-secured puts. Return is the premium over the money held, per week. Basis only suggests; nothing is traded.'],
    'Premium goal': [
      'The least to sell in option premium each week so the options pay for the margin loan. It is the larger of what today\u2019s loan costs a week at its rate (the Margin page\u2019s yearly interest, over 52) and the average week of your last three months of interest charges. Set your own amount on the card and it takes their place.',
      'A week runs Monday to Sunday. Its premium is what selling calls and puts brought in, less what buying any back cost, so a roll counts as its net credit and a call sold in the morning that expired that afternoon counts too. The striped part of the bar is what the calls still due this week would bring at today\u2019s prices.',
      'The chart has the last 13 weeks against today\u2019s goal (the dashed line); the week in progress is the lighter bar.'],
    'Calls due today': [
      'The covered calls your rhythm says to sell today (Your call rhythm this week), one row per holding: how many contracts, the expiry, the strike and about what it pays at the bid and ask.',
      'The strike is the highest one that pays at least your weekly target return (Options rules) for the trading time it is open, at least 5 cents a share, and its share of what is left of the week\u2019s goal, with under a 30% chance of the shares being called (delta). When nothing that safe pays the goal\u2019s share, it is the safest strike that pays your target, and the row says what the goal would need. Holdings with only Friday weeklies take the Monday menu\u2019s pick.',
      'While the market is closed, the card becomes Orders for the open: limit orders to place the night before, which your broker holds until the market opens. The opening share price is estimated from the newest price there is (a pre-market trade, Basis\u2019s overnight estimate, or Bitcoin\u2019s price for a spot bitcoin fund), and the contract\u2019s volatility from its own last trades, each priced against the share price when it was made. Prices move faster while the market is open, so a contract that expires the same day is priced at about 1.2 times that, a figure Basis learns for each holding from the mornings since.',
      'Each limit is what the call is worth if the stock opens a little under the estimate (half of a typical overnight move), so it fills about 2 times in 3 on price alone; opening higher, it fills at the market price, above the limit, and opening lower, it waits. Several lots are laddered, safest strike first. A few minutes after each open Basis reads the real prices and keeps a record of whether each limit would have filled and how far the open came from the estimate.',
      'Not advice: check the bid and ask with your broker before you sell.'],
    'Call rhythm': [
      'Each holding with 100 shares or more in one account, and the days this week its calls are sold. A holding with only Friday weeklies sells on Monday for that week. One with more expiries a week sells a call whenever its last one is gone, at the nearest expiry: that afternoon\u2019s when one expires that day.',
      'So a fund with calls every weekday sells each morning for that afternoon, and a stock with Monday, Wednesday and Friday expiries sells Monday (for that afternoon), Tuesday (for Wednesday) and Thursday (for Friday). Same-day calls stop at 1:30 PM Eastern, with too little time left to pay; the sale waits for the next morning. A check marks a day you sold a call on it.',
      'Shares you keep uncovered or a contract limit (Options rules, per stock) count here too.'],
    'Options menu': [
      'Every idea follows rules, not a model: covered calls on lots of 100 shares and cash-secured puts at support, Monday for Friday, plus longer calls and collars for your biggest holdings. Your rules (Data and settings) set the weekly return target on the money held, per-stock limits like no puts or calls only above your cost, and news days to wait out.',
      'A stock is skipped when its shares are already covered, earnings land before expiry, it fell hard in the last 5 days (selling a call into the bounce pays pennies), or its option chain is not available.',
      'Premiums are the middle of bid and ask, the last trade when the market is closed, or an estimate from the chain’s implied volatility, as labeled.'],
    'Hedge a big holding (collar)': ['For a holding that is a large share of your stock: sell a call above the price and use the premium toward a put below it. The put protects you under its strike, the call caps the gain above its strike, and the two premiums offset each other.'],
    'Market valuation': [
      'The S&P 500 and Nasdaq-100 P/E and the Shiller P/E against their own last 20 years. The dot is where today sits: within one spread of the typical level is fair, one to two above is overvalued, more than two is strongly overvalued, and the same below for undervalued.',
      'The typical level is the median and the spread comes from the median distance from it, so one earnings collapse (the S&P 500 read 123 in May 2009) does not skew twenty years. Valuation says little about the next few months; it is a better guide to the next ten years.'],
    'Doom score': [
      'How hard fear is pressing on prices, 0 to 100, scored the same way for every trading day since 2010 so today can be lined up with past bottoms.',
      'Thirteen readings in four groups: Fear 40% (CNN Fear & Greed, the VIX, the VIX against its 3-month version, the put/call ratio, the junk bond spread), Price damage 30% (S&P 500 and Nasdaq-100 under their 52-week highs, the S&P 500 against its 200-day average and its one-month return), Valuation 15% (P/E against its own 10-year median) and Crypto 15% (Crypto Fear & Greed, Bitcoin under its 52-week high). Each reading is ranked against every day since 2010: a VIX higher than on 90% of those days scores 90.',
      'What to do with it: high doom has been the time to buy, in steps, while everyone else is selling. The Doom dashboard has the cycle, your buying room and which stocks look best. It measures fear, it does not call the bottom: the low can still be weeks away.'],
    'Today against past bottoms': ['Today’s score and its four groups next to the days the market bottomed in past panics. It shows which kind of fear today has, and how far it is from what those bottoms looked like. Bottoms came at different levels, so a match is not a signal on its own.'],
    'Doom score over time': ['The score every trading day since 2010. The shaded band is 80 and up, where past panics peaked; gold dots are the past bottoms used for comparison; the dashed line is today’s level. Hover for the S&P 500 that day.'],
    'Every reading, today against past bottoms': ['Each of the thirteen readings today and on each past bottom, with its 0 to 100 fear score, so you can see which part of today’s fear is high and which is not there yet. Your own portfolio’s fall from its high is shown for comparison and is not scored.'],
    'After the score first reached': [
      'Every time since 2010 the score first reached today’s level (a new time only after 40 trading days below it), and what the S&P 500 did next: how much further it fell before turning, how many days the low took, and where it was 3 months and a year later.',
      'This is the evidence behind buying in high doom. Read the last column for how often buying then paid off within a year, and the further-fall column for how much patience it took. Past results, not a promise.'],
    'Every panic since 2010': ['The most fearful day of each stretch at 80 or above, what was going on, and the S&P 500 three months and a year later.'],
    'M2 money supply: the bar to beat': [
      'M2 is cash, checking and savings deposits and money market funds: roughly the dollars in circulation. When it grows faster than your holdings, every dollar you hold is worth less, even if the number went up. Basis measures every return against it, and a loan that costs less than M2 grows is cheap money.',
      'Monthly Federal Reserve figures, spread over the days of each month; days after the last published month carry on at the last 12 months’ pace.'],
    'Stocks against bonds': ['The S&P 500 earnings yield (earnings over price, the P/E turned upside down) against the 10-year Treasury yield. When stocks earn less than a safe bond pays, buyers are paying up for growth; historically that has come before lower long-run returns more often than higher ones.'],
    'Against their own history': ['Each P/E over time against its own typical level (the median) and the bands one and two spreads either side. Trailing P/E jumps when earnings collapse, so the charts cap those spikes.'],
    'Doom cycle': [
      'A doom cycle starts the day the doom score closes at 65 or higher. Its peak is the highest close until it ends, and it ends after 10 trading days in a row under 45. A cycle that peaks at 80 or higher is an era of doom. Rising means a new high in the last 3 trading days, Easing 10 or more points under the peak.',
      'How to use it for buying: a cycle starting is the signal to get ready, not to spend everything. The S&P 500’s low has tended to come at or near the doom peak (the card gives the median gap for every era since 2010), and the peak is only known afterwards, so buying in steps from the start through the peak spreads the risk of being early.'],
    'Room to buy': [
      'Your margin buffer from the Margin page, turned into buying room: $1,000 of a stock the broker holds at 25% uses about $250 of it, more for stocks set higher. Crypto sold adds its full value.',
      'The buffer shrinks as prices fall, just when buying looks best, and using all of it leaves nothing for a further fall. A margin call sells at the worst prices, so keep some room back.'],
    'This cycle against the last five eras': ['The doom score by trading day since each cycle started, for this cycle and the last five eras of doom. It shows whether this one is climbing faster or slower than past eras did, and how long they took to peak.'],
    'Eras of doom': [
      'Every cycle since 2010 that peaked at 80 or higher: days to peak, length, how far the S&P 500 fell from the start of the cycle to its low, how many days its low came before or after the doom peak, and the S&P 500 three months and a year after the doom peak.',
      'The last two columns are what buying at the doom peak would have earned.'],
    'Where to buy the dip': [
      'Runs while a doom cycle is on. Every stock you hold or watch gets a dip score from 0 to 100, ranked against the others here: in a crash nearly everything looks cheap against its own past, so the useful question is which looks best right now.',
      'Value 30% (P/E against its own last 3 years, forward P/E, PEG), Quality 25% (expected earnings growth, revenue growth, profit margin), Pullback 15% (under the 52-week high), Analysts 15% (rating, price target, ratings rising or falling) and Strength 15% (3-month return against the S&P 500, and whether it is still making new lows).',
      'The top picks leave out anything over 10% of your holdings, companies with no positive earnings and stocks with too little data. A pick is the best of today’s numbers, not a forecast: analyst targets lag in a crash and expected growth can be cut.'],
    'Compare': ['Up to four stocks side by side on every reading behind the dip score. The higher scorer gets its main reasons listed, and anything to watch for.'],
    'Every stock, ranked': ['Every stock you hold or watch, by dip score. P/E paid → now sets the P/E you paid (your lots’ cost over the earnings known on each buy date) against today’s. Target is the analysts’ average price target against the price, shown with three or more analysts. Crowd is the share of bullish tags on the latest 30 StockTwits posts. Funds get no score.'],
    'Weakest of what you hold': ['Your holdings worth $100 or more with the lowest dip scores. Not a sell signal on its own: these are the least attractive to add to while the cycle lasts.'],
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
    'If the market falls': ['The margin account if everything in it fell 10%, 20%, 30% and 40% together: what you would have after the loan, what maintenance would require, and the buffer left. Under zero is a margin call.'],
    'What each holding needs': ['Each holding’s maintenance: its value times its rate (your broker’s where you entered one, 25% for the rest, more for leveraged funds and stocks under $3). Alone, a call after: how far that one holding would have to fall, everything else unchanged, to use the whole buffer.'],
    'Line up the estimate': ['Enter the buffer your broker shows and Basis scales the estimated rates (the holdings without a rate of their own) until its buffer matches. Holdings with your broker’s rate entered keep it.'],
    'Positions': ['Every holding across your accounts. Cost basis is first in, first out by lot, the way Robinhood counts realized gains; shares a broker never showed being bought use its average cost, or show as unknown. vs M2 sets the value against what the cost would be if it had only kept up with the money supply since each buy. From high is the distance under the all-time high at the live price.'],
    'Income by year': [
      'Dividends, option premium and margin interest for each year. Option income is what selling contracts brought in (covered calls and cash-secured puts). Contracts you bought and sold again are trading, like stock sales, so they are in the Options record instead.',
      'This year is what came in so far plus the rest of the year projected. Later years are projected from today\u2019s holdings with each one\u2019s own dividend growth, interest on today\u2019s loan, and premium at the last 12 months\u2019 pace while selling options is on (Data and settings). With it off, no premium is projected.'],
    'Projected dividends by month': ['What today’s shares should pay in each of the next 12 months, from each holding’s dividend schedule at its current rate. Payments not declared yet are estimates.'],
    'Live prices': [
      'Basis gets stock prices from Yahoo Finance, live on weekdays from 4:00 AM to 8:00 PM Eastern: pre-market from 4:00, the regular session from 9:30 to 4:00, after hours until 8:00. Crypto is live around the clock.',
      'Outside that window stock prices stay at the last trade before 8:00 PM. Robinhood’s 24 Hour Market keeps trading overnight (Sunday 8 PM to Friday 8 PM Eastern), so your broker’s numbers can move while these stay put. The two line up again when pre-market opens at 4:00 AM. With Overnight estimates on (Data and settings), Basis estimates the paused prices instead.'],
    'Estimated prices': [
      'While stock prices are paused, each holding is estimated from what still trades: S&P 500, Nasdaq-100 and Russell 2000 futures, Bitcoin and Ether. Basis measures how each holding moved with them over the last year (its daily moves against theirs) and picks the index that fits it best, adding Bitcoin or Ether when the stock moves with crypto too, as Bitcoin treasury companies and miners do. The estimate is the last real trade moved by what those did since. A spot Bitcoin or Ether fund (IBIT, FBTC) starts from its 4 PM close instead, since it trades at what its coins are worth and a thin after-hours trade can sit off that. While estimates show, the page reads them again every minute.',
      'Net worth, the margin buffer, the holdings and the Live chart use the estimate, marked as one, and a real price replaces it as soon as the holding trades again (pre-market from 4 AM). Partial estimate means some holdings are live or have nothing to move them: futures close from Friday 5 PM to Sunday 6 PM, so on a weekend only the crypto part moves. Futures show 10 minutes late. An estimate is a best guess; a stock’s own news (earnings, a filing) is not in it.'],
    'Your margin rate': ['The yearly rate on the loan. Basis works it out from the last interest charge and the average loan in the 30 days before it, or uses the rate you enter.'],
    Options: [
      'Everything about your options on one page. This week\u2019s menu is the contracts to sell by Friday that pass your rules, beside what you have open now and the stocks skipped this week. Wheel trades follows shares a put assigned to you from start to finish. Below that is the record of every contract you have closed.',
      'Selling options is on (Data and settings). Off, the page keeps your open contracts and the record, and option premium leaves your income projection.'],
    'Options, selling off': [
      'Every option contract in your linked accounts: the ones open now at today\u2019s quotes, and every one you have closed, by month, by kind and by stock.',
      'Selling options is off. If you sell covered calls or cash-secured puts, turn it on in Data and settings (Features, Selling options). This page then adds a menu of contracts to sell each week and wheel trades, which follow shares a put assigned to you to the end, and the premium you collect joins your income projection.'],
    'Selling options': [
      'On, the Options page adds a weekly menu of covered calls and cash-secured puts built from your rules, and wheel trades. The Monday menu alert starts, and the premium you collect is projected at the last 12 months\u2019 pace on the Income page. Off, all of that goes away. Contracts you already closed stay in the record either way.',
      'It starts off. Switching it never changes your data.'],
    'Open contracts': ['Each contract you hold now: when it expires, what you were paid to sell it (or paid to buy it), and its profit or loss if you closed it at today\u2019s quotes. The percent is how far the strike sits from the share price.',
      'Under each contract you sold, the bar is how much of its time decay has paid out (Covered calls in the money explains how it is worked out). Click it for the contract\u2019s time value from your sale to expiry: what it did so far, and the rest of the way if the share price holds.'],
    'Skip this week': ['Stocks the menu left out this week and why: earnings before Friday, shares already covered, a sharp drop in the last 5 days, no support level under the price, a falling knife, or a rule you set.'],
    'Wheel trades': [
      'A broker books an assigned put\u2019s premium as profit and shows the shares on their own, so a put that hands you shares worth less than the strike still looks like a win. A wheel trade counts it all as one. It starts when a put is assigned (or when you buy a block of exactly 100 shares, or 200 and so on, and sell calls on it within a week) and ends when those shares are sold or called away.',
      'In between it takes in the calls sold on those shares, any puts sold on the same stock while it is open, and the dividends the shares were paid. Premium is what the contracts made, Shares is what they sold for minus what the trade paid, and Net is both plus dividends. Open trades count the shares at today\u2019s price and open contracts at what buying them back would cost now.',
      'Only assigned shares and 100-share blocks belong to a trade, so shares you bought on your own stay out. Called-away shares and whole 100-share sales come out of the trade first; odd-lot sales come out of your other shares first. When a call covers more shares than the trade holds, only the trade\u2019s part of its premium counts. Under water is the strike minus that day\u2019s closing price, for each assignment.'],
    'Cash for puts': [
      'A short put needs the money to buy the shares if they are put to you: the broker sets aside the strike times 100 for each contract until the put expires or you close it.',
      'In a cash account or an IRA, that comes from cash: Basis counts the cash from the last sync, less the cash already holding your open puts. In a margin account it comes out of the margin buffer (what you hold over maintenance), the way the Margin page counts each open put at its full strike, and Basis keeps the buffer above your margin alert line (Data and settings, under Notifications or Phone alerts) after the put. Either way it never goes past the buying power the broker reports.',
      'Every put in the menu is sized to what one account can secure, and stocks it can\u2019t are listed under Skip this week. Each idea is checked on its own: selling two of them uses the same room twice.'],
    'Wash sale': [
      'If you sell a stock at a loss and buy the same stock within 30 days before or after, the loss doesn\u2019t count this year: it\u2019s added to the cost of the new shares instead, so it lowers your tax when you sell those. It isn\u2019t lost, only put off.',
      'A put assigned to you counts as buying, and so can selling a put that is deep in the money (Basis never pitches those). It only matters for sales in a taxable account. Buying the shares back in an IRA within the window is worse: that loss is gone for good.',
      'Not tax advice: check with your tax software or a tax professional.'],
    'Superficial loss': [
      'Canada\u2019s rule: if you sell at a loss and you (or your spouse, or a company you control) buy the same shares within 30 days before or after, and still hold them 30 days after the sale, the loss is denied. It\u2019s added to the new shares\u2019 adjusted cost base instead, so it counts when you sell those.',
      'It only matters outside a TFSA, RRSP or FHSA. Buying the shares back inside one of those within the window loses the loss for good.',
      'Not tax advice: check with your tax software or an accountant.'],
    'Covered calls in the money': [
      'A covered call that is in the money near expiry will likely be assigned: your broker sells the 100 shares at the strike. To keep them, roll the call: buy it back and sell a later call in the same order.',
      'Time decay in is how much of the call\u2019s time value has paid out since you sold it. A call is worth its in-the-money gap plus time value, and the time value falls to nothing by expiry. Basis follows the share price every 5 minutes from your sale and adds up what the passing time took off at each step, so a stock that ran up to the strike (which adds time value the sale never had) does not hide what has already paid out. Time only passes while the market is open.',
      'When to roll: at the same strike, a roll pays the later call\u2019s time value minus this one\u2019s, since the in-the-money part is in both. This call\u2019s time value falls faster near expiry than the later one\u2019s, so the credit grows while you wait, until the two fall at the same pace. Basis projects both at today\u2019s price and volatility and names the time the credit tops out. Waiting is a bet the price holds: a further jump shrinks the credit, and a drop under the strike leaves nothing to roll (the call expires and you keep the shares). With a dividend going ex before expiry, the window ends the day before.',
      'How easily the two contracts trade sets the window. Trading easily (bid/ask spreads adding up to 10 cents a share or less, and 100 or more open): it opens at 80% of the time decay in and can run to 3:30 PM on expiry day, with at least an hour and a half. Fair: it opens at 70% and ends at 2:00 PM on expiry day, with at least three hours. Thin (spreads over 30 cents, or fewer than 20 open): it opens at 55% and ends at 3:30 PM the day before, with at least a full day, since the last day\u2019s quotes are the thinnest.',
      'Your price is what to name in your broker\u2019s roll order (it asks whether the roll is a credit, paid to you, or a debit, paid by you, then for a price a share). It starts between the middle of the two contracts\u2019 bids and asks and the natural price (selling at the bid, buying at the ask): a fifth of the way to natural when they trade easily, about a third when fair, halfway when thin. If it doesn\u2019t fill, walk it toward natural a few cents at a time.',
      'Where to roll: every expiry up to four months out, at the same strike and at the highest strike any later call pays a credit for (up and out). A week is the credit as a share of the strike for each week added. The pick is the nearest expiry that meets the low end of your weekly target (Options rules); when none does, the one that pays the most a week, and when none pays at all, letting the shares go may be the better trade. Chance is the new call\u2019s delta, about the odds it ends in the money too.',
      'Over today\u2019s price (in the pop-up) moves the strike above the price, for a credit or the smallest debit. When time value left is close to zero, the call can be exercised early, most often the day before an ex-dividend date.'],
    'Taxes': [
      'This year\u2019s tax on your investing, worked out from what your brokers report and updated as they do. It counts taxable accounts only: an IRA, Roth or HSA is left out. Sales use each lot\u2019s cost first in, first out, short-term when held a year or less. Options: a sold contract that expired or was bought back is a short-term gain or loss; premium on an assigned one is already in the shares\u2019 cost or sale. Index options (SPX, XSP, NDX, XND, RUT, VIX) are 60% long-term, 40% short-term. Coins are outside the wash sale rule.',
      'The return adds your wages, business profit and other income from the settings, with self-employment tax (half of it deducted) and the 20% business income deduction (QBI). It takes the standard deduction or your itemized total (margin interest counts there, as investment interest), and from 2026 up to $\u20601,000 of cash given to charity without itemizing ($\u20602,000 joint). It limits a net capital loss to $\u20603,000 a year ($\u20601,500 filing separately) and carries the rest, taxes long-term gains and qualified dividends at 0%, 15% or 20% on top of your ordinary income, adds the 3.8% Net Investment Income Tax over $\u2060200,000 ($\u2060250,000 joint), and takes off the foreign tax credit and the Saver\u2019s Credit. Your investing adds is the bill minus the bill on everything else alone.',
      'Federal figures are the IRS\u2019s own: Rev. Proc. 2024-40 and Notice 2024-80 for 2025, Rev. Proc. 2025-32 and Notice 2025-67 for 2026, with the changes made in 2025. New Jersey and Alabama use their own schedules; any other state is a flat rate you enter. Your 1099s are the record: this is an estimate, not tax advice.'],
    'Briefing': [
      'The week\u2019s news on the market and on what you own, pulled every few hours from free sources: Yahoo Finance, Google News, Nasdaq and Seeking Alpha for each of your holdings, and CNBC, the Wall Street Journal, MarketWatch, Investing.com, Nasdaq and Google News for the market. No keys and no account. Every story opens the publisher\u2019s own page.',
      'The market shows the biggest subject of the last three days (most often the day\u2019s move) and a second or third only when it comes close, so the same story is never there three times. Stories that say the same thing are one card, with the other outlets that ran it listed.'],
    'Latest on your positions': [
      'Ranked by significance and by the size of the holding. Significance is what happened (earnings, guidance, a deal, a lawsuit, an analyst\u2019s upgrade or downgrade, a big move) against round-ups, lists, fund filings and law-firm ads that only mention the stock, raised for the bigger outlets, for a story many outlets ran, and for the stock\u2019s move that day. It is squared, so a real event on a small holding beats filler on a big one; the holding\u2019s share of your portfolio counts to the 0.7 power, so on an even match the bigger holding wins by a long shot. Newer counts more, halving every two and a half days.',
      'Funds that hold the whole market are left out (their news is the market\u2019s). After two stories on one stock, the next ones move down the list, so one name doesn\u2019t fill the page; pick a stock above the list to see all of its stories.'],
    'Weekly review': [
      'One week, Monday to Friday, from the close before its Monday. Your return chains each day\u2019s change in net worth after money put in or taken out, so a deposit isn\u2019t a gain; it is set against the S&P 500 (VOO) and the Nasdaq-100 (QQQM) over the same closes, and against M2 at its last 12 months\u2019 pace. With leverage, your weeks swing wider than either index both ways.',
      'On Monday at 9:45 (Eastern) the alert sums up the week just ended, with the options menu for Friday in the same message when you sell options.'],
    'What moved it': [
      'Each holding\u2019s part of the week: its value at the end, less its value at the start, plus what selling it brought in, less what buying it cost, plus its dividends. Shares sent in or out count at that day\u2019s price. Options, interest, cash and rounding are the last line.'],
    'What to sell first': [
      'The sales that bring this account to a goal: a fall it can take before a margin call (everything falling together), a cushion over maintenance, a leverage, or an amount of cash. A sale pays down the loan by what it brings in, so your equity stays the same while the maintenance falls by the holding\u2019s rate: selling $\u20601,000 of a stock at 25% maintenance frees $\u2060250 of cushion, at 40% it frees $\u2060400.',
      'The order: the weakest-graded holdings first (F, then D, then C and the ungraded, then B, then A, from Stock analysis), and within a grade the sale that costs the least tax this year for each dollar of cushion it frees, then the higher maintenance rate. Each sale is priced on top of the ones before it, by working your return again, so losses that wipe out this year\u2019s gains come up as the saving they are. The lots are losses first, then long-term gains, then short-term gains.',
      'Shares that back a covered call are left out: sold, they would leave the call uncovered. The last sale is only as many shares as the goal needs.'],
    'Basis Advising': [
      'Your report card, your returns and risk against VOO, QQQM and M2, and what you hold, with (once you turn the reads on in Data and settings) common-sense takes on the accounts you linked, said plainly: how they did against the same money in an index fund or a hypothetical M2 fund, how much leverage and how big a single bet you carry, holdings Stock analysis grades D or F, cash sitting while a loan costs interest, and what Bitcoin would have done in your mix.',
      'Basis doesn\u2019t know your goals, your job, your taxes or when you need the money, which is most of what a real adviser asks about. Treat a take as a second look, not an instruction. Worth acting on means the numbers are far from common sense (trailing the index, losing ground to M2, a margin call within an ordinary fall); Watch means worth a look; Going well means just that.'],
    'Same money, somewhere else': [
      'What your money would have made somewhere else: what you had at the start, and every dollar you put in after, grown at the S&P 500\u2019s (VOO), the Nasdaq-100\u2019s (QQQM) or M2\u2019s daily pace instead of your own. Your own return is time-weighted, so money put in is never counted as a gain.',
      'M2 is the dollars in checking, savings and money market accounts. When it grows, each dollar is a smaller slice of all dollars, so an M2 fund (hypothetical: there isn\u2019t one) would only keep your slice the same: what it makes is what your money needed just to keep up. Anything over it is a real gain; anything under it means your share of all money shrank, even when the number went up.'],
    'Try a different mix': [
      'Your whole portfolio as it really went (leverage included), with a share moved into Bitcoin, the S&P 500 (VOO), the Nasdaq-100 (QQQM) or cash, put back to those shares at the start of each month. The lines are your own money each way: what you had at the start and every deposit since.',
      'A year is the yearly return over the range; worst fall is the deepest drop from a high; swings is volatility, how much it moves in a typical year. Bitcoin prices start in 2021 in Basis, so a mix with Bitcoin starts there too. Past returns, not a forecast.'],
    'Option trades': [
      'Bollinger bands are the 20-day average of a stock\u2019s closes with a band two standard deviations above and below it, so the bands widen when the stock swings and squeeze together when it goes quiet. On the stocks Basis follows, about 88% of daily closes since 2009 land inside them.',
      'The idea: a stock that has already had a run and then jumps above its upper band tends to snap back, so buy a put; one that has already fallen and drops below its lower band tends to bounce, so buy a call. Not when it has been going sideways and jumps out of a quiet stretch: that is a breakout, not the trade. Sell at the middle band (the 20-day average) or after 10 trading days, whichever comes first; the most you can lose is what the option cost.',
      'Only what you hold is covered: stocks and funds, no coins. Each setup is ranked by how its kind did on your holdings since 2010, never by the stock\u2019s own few past setups, which did not predict its next ones. Tested well means that kind made money on average with at least 45% of trades making money over 50 or more trades.'],
    'How the strategy tested': [
      'Every first close outside a band in the daily closes of what you hold, from 2010 on, worked out again each week. The option bought is at the money with 30 days to expiry, priced with Black-Scholes at 1.1 times the larger of the stock\u2019s 20 and 60-day volatility, 3% worse each way for the spread. It is sold at the first close back at the middle band, or after 10 trading days. One trade counts at most +400% in an average.',
      'A run (or a drop) is a move of at least one of the stock\u2019s own 20-day standard deviations over the 20 days before. Quiet means the bands were in their narrowest fifth of the last 120 days the day before. Stock in 10 days is how far the stock itself went, against any 10 days on the same holdings.'],
    'Bollinger band picks': [
      'Closer strikes, for more premium, while a stock is outside its bands. A covered call at about 0.40 delta when the stock is above its upper band (not out of a quiet stretch); a cash-secured put at about 0.40 delta when a stock on your list is below its lower band and still over its 200-day average. Below the band in a downtrend there is no closer put: in testing those earned much less.',
      'Each pick says how often a 0.40-delta weekly sold there was assigned in testing against other weeks, from your holdings\u2019 daily closes since 2010. It is an alternative to the other picks for the same shares, not more contracts.'],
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
    'Index options': ['Options on a broad index (SPX, XSP, NDX, XND, RUT, VIX) are Section 1256 contracts: 60% of the gain or loss is long-term and 40% short-term, however long they were held. Options on ETFs like QQQ or SPY are taxed like stock options: short-term when held a year or less. Index options settle in cash (no shares change hands, so they can\u2019t be wheeled), are European style (no early assignment), and open ones are counted at their December 31 price.'],
    'Trader tax status': ['The tax law treats a trader, whose trading is a business (frequent, regular, all year, short holds), differently from an investor. A trader can deduct trading expenses and can elect mark-to-market (section 475(f)): every position counts as sold at its year-end price, gains and losses are ordinary, and the wash sale rule and the $\u20603,000 loss limit stop applying; long-term rates go too. The election for a year has to be made by the April 15 deadline of the year before, and undoing it later takes a filing too. Have a tax professional look first.'],
    'Wait for long-term': ['Shares held a year or less are taxed at your ordinary rate when sold; after a year and a day the gain is long-term, at 0%, 15% or 20%. These lots turn long-term within 60 days: selling after that date saves the difference shown.'],
    'Dividends, qualified or not': ['Qualified dividends are taxed like long-term gains; ordinary ones like wages. Basis counts a dividend as qualified unless the payer is a REIT, a bond, money market or option-income fund (YieldMax and the like pay mostly ordinary income or return of capital), or you held the shares 60 days or less around it. Your 1099-DIV says for sure: mark any stock here to override.'],
    'Paying during the year': ['Tax is owed as income comes in. You avoid an underpayment penalty if withholding and estimated payments cover the smaller of 90% of this year\u2019s tax and 100% of last year\u2019s (110% when last year\u2019s AGI was over $150,000), or if you owe under $1,000 at filing. The last estimated payment for a year is due in mid-January.'],
    'Getting shares back': [
      'When a covered call takes your shares, Basis asks once whether you want them back. Say yes and each week\u2019s menu pitches cash-secured puts on that stock: you are paid to wait, and when a put is assigned (the price closed under its strike) the shares are back.',
      'Each stock has its own strike setting. Under the price they went for (the default) keeps every strike at or under the call\u2019s strike, so the shares come back cheaper than they left, with the premium on top. Any strike is for a stock you want back no matter what: the strike nearest today\u2019s price, about a coin flip each week; buying the shares is the only sure way. Up to a price sets your own ceiling. No pick is ever above today\u2019s price.',
      'The highest strike allowed pays the most and is the likeliest to be assigned; a strike at support is a cheaper way in. When the price sits well above your limit, a 30 to 45 day put pays more while you wait. Chance is the put\u2019s delta, about the odds it finishes under the strike. If assigned is what each share costs you after the premium, against the price they went for. A plan is done when puts, or buys of 100 shares or more, bring back what was called away; smaller buys don\u2019t count. A call that finished in the money counts before your broker reports it, marked probably.'],
    'Closed contracts by month': ['Profit or loss of every contract that closed in each month, by the day it closed: expired, bought back, sold or assigned. Hover a bar for the selling and buying parts.'],
    'How sold contracts ended': ['Every contract you sold, by how it ended. Expired worthless kept the whole premium. Bought back is the premium less what closing it cost. Assigned is the premium only; Wheel trades follows the shares it moved.'],
    'By kind': ['Calls sold are covered calls, puts sold are cash-secured puts, and bought is every contract you bought and later sold, let expire or exercised.'],
    'Options by stock': ['Closed contracts for each stock: what selling made, what buying made, and the two together. Click a row for the stock.'],
    'Options sold': ['Premium from contracts you sold, by the month each one closed: the whole premium when it expired, less the cost when you bought it back. Contracts you bought are left out.'],
    'Euphoria score': [
      'The mirror of the Doom score: how much greed is pushing prices up, 0 to 100, scored the same way for every trading day since 2010. Greed 40% (CNN Fear & Greed, a low VIX, a low VIX against its 3-month version, a low put/call ratio, a tight junk bond spread), Price heat 30% (S&P 500 and Nasdaq-100 over their 200-day averages, the S&P 500’s one-year return, new 52-week highs in the last month), Valuation 15% (P/E over its 10-year median) and Crypto 15% (Crypto Fear & Greed, Bitcoin over its 200-day average).',
      'What to do with it: high euphoria is the time to stop adding leverage, let the margin buffer grow and build the war chest for the next doom cycle. Not to sell everything: markets often keep rising for months after a high reading. A great run is not proof of genius, and it can still reverse.'],
    'Today against past tops': ['Today’s score and its groups next to the hottest day before the market tops of January 2018, February 2020, January 2022 and February 2025. It shows which kind of greed today has and how it compares with tops that did turn.'],
    'Euphoria cycle': [
      'A euphoria cycle starts the day the score closes at 70 or higher, peaks at its highest close, and ends after 10 trading days in a row under 50. One that peaks at 80 or higher is an era of euphoria. The start is known at the time; the peak only later.',
      'How to use it for selling: while a cycle is on, trim leverage in steps into strength instead of trying to call the exact top, and move what you free up to cash or margin room. That is the money the next doom cycle is for.'],
    'Selling the top, buying the panic': ['Each past euphoria cycle against the doom peak that came after it: how often the S&P 500 was lower at the doom peak than on the day euphoria peaked, by how much, and how long it took. That gap is the case for trimming at high euphoria and buying again at high doom. Euphoria can run a long time, so the plan is steps, not one trade.'],
    'Euphoria score over time': ['The euphoria and doom scores every trading day, with your own highs marked. The shaded band is 80 and up; the dashed line is today’s level.'],
    'Your highs, and what the market looked like': ['Every high of your own time-weighted return that was followed by a fall of 15% or more, with the euphoria score then (and the highest in the month before), what ran hottest, how much you rose in the 3 months before, your leverage, how far you fell and how long it took to get back. These are your own tells for when to rein in.'],
    'Every euphoria cycle since 2010, and the panic after it': ['Each euphoria cycle from start to cool-off, its peak, and the doom peak that came after it: the S&P 500 at one peak against the other, and its fall from its top to its low.'],
    'What followed each level': ['The first day the score reached each level after 40 trading days below it, and the S&P 500 six months and a year later. High readings rarely end the run at once; they make the dips that do come more likely. Past results only.'],
    'Every reading, today against past tops': ['Each of the thirteen readings today and on each past top, with its 0 to 100 greed score, so you can see which part of today’s greed is high.'],
    'War chest': [
      'What you could put to work in the next crash: cash, plus what the margin account could still borrow at each depth of a fall and keep room for a further fall after buying (the safety margin you pick). Cash stays cash in a crash; margin room does not, because the same loan becomes a bigger share of what you hold as prices fall.',
      'Each holding moves by its own beta to the S&P 500 (a year of daily returns). Doom at each depth is the score past selloffs reached that far under the S&P 500’s high. Outside a doom cycle this is the main card: the war chest gets built before the panic, not during it.'],
    'Liquidation line': ['How far the S&P 500 would have to fall from today, with your holdings moving by their betas, before the margin buffer is gone and the broker can sell without asking, and where the loan would pass everything you hold. Each depth is set against past crashes, from light ones to 2008 and the dot-com bust, with the doom score those depths came with.'],
    'Stock analysis': [
      'Type any ticker Yahoo knows: a stock, a fund, or a coin like BTC-USD. Basis pulls its prices since 2009, its financials, analyst estimates and news, and reads it with the same yardsticks as the rest of the app: VOO, the M2 money supply, and the Doom and Euphoria cycles.',
      'Your holdings, your Doom watch list and the tickers you looked up lately are graded in the background and listed here. These are yardsticks, not advice; every number shows how it was worked out.'],
    'Crystal Ball': [
      'A guide to where Bitcoin is in its four-year cycle. Every rule is a take: one guess at where the bottom is, when it comes, when the next top comes, how high it goes, or what Bitcoin is worth now. The answer is the median of the takes, and each take was replayed on the 2017 and 2021 cycles with only the data that existed then, so its record shows beside it.',
      'The chart shows this cycle with a bottom era and a top era: the price and date windows the models agree on, followed once the price enters them. The dashed path is one way to the top target, shaped like a past recovery. The same page runs at bitcoin.connoraherne.com/crystal-ball. Not advice: past cycles are three data points.'],
    'Graded stocks': ['Each stock’s overall grade (the average of its grades, as a GPA from 0 to 4), its doom-era value and euphoria target, forward P/E, and its yearly return against VOO and M2. Click a column to sort; click a row for the full analysis.'],
    'Basis grade': [
      'Nine grades, A to F, each with a fixed rule (hover a grade to see it): return vs VOO and vs M2, forward P/E, growth for the price (PEG), value against its own past, price against its doom-era value, room to its euphoria target, expected growth, and the analysts.',
      'A grade only counts when Yahoo has the data for it: a fund has no forward P/E, a coin has no analysts. The overall grade is their average, the way Basis Advising grades your portfolio.'],
    'Doom to euphoria': [
      'Its recent high is measured the way each era is: its highest close since three months before the doom cycle that is on began (the last three months when none is on).',
      'Doom-era value: what it would cost if it fell the way it has in past eras of doom (doom cycles that peaked at 80 or higher). The average of two readings: its recent high less its median fall in those eras, and its median P/E at those lows times its earnings now (price/sales and its sales now when it has no earnings).',
      'Euphoria target: what it would cost in the next euphoric market. The average of its recent high moved by where it usually peaked in the euphoria after an era (against its high before that era), and its median P/E at its highs in euphoria cycles times its earnings now. Both use earnings now: the old P/Es are on reported earnings, so they are not put on analysts’ forward estimates.',
      'Yahoo keeps about four years of earnings, so the P/E readings only reach recent eras; the price readings go back to 2010. A P/E over 300 or a price/sales over 100 is left out, and that reading is not used at all when a third or more of its values are that high (a company valued on something else). A number that rests on fewer than three eras (two for a P/E) is shown but not graded.'],
    'Stock price and eras': ['Daily closes with every doom cycle (orange) and euphoria cycle (green, darker for an era) shaded, and the doom-era value and euphoria target as dashed lines when they fit the chart. vs VOO and M2 shows the growth of the same money in the stock with dividends, in VOO with dividends, and in the M2 money supply.'],
    'Stock against VOO and M2': ['Return with dividends over each period against VOO and against the growth of the M2 money supply over the same days. Three years and longer are per year. Beating M2 keeps you ahead of new money; under it you lose ground even when the return is positive.'],
    'Stock valuation': ['Forward P/E is the price over next fiscal year’s expected earnings (the analysts’ average). PEG divides it by next year’s expected growth in percent. Against its last 3 years compares the P/E now with its median at each month end, on the twelve-month earnings of that time. All from Yahoo.'],
    'Stock in eras of doom': ['Each era of doom since 2010, and the cycle on now: how far it fell from its high before the era (its highest close in the three months before the cycle began, up to the doom peak) to its lowest close before the cycle ended; the S&P 500 measured the same way; its P/E (or price/sales) at that low on the earnings of the time; where it was a year later; and its highest close in the euphoria cycles before the next era, against its old high and against the low.'],
    'Stock in euphoria cycles': ['Each euphoria cycle since 2010 (score 70 or higher): its highest close in the cycle, its P/E (or price/sales) there, how far it fell from that high by the end of the next era of doom, and the price now against that high.'],
    'Stock by year': ['Yahoo’s reported fiscal years, plus the latest four quarters added up. Margins are each line over revenue; shares are the diluted average for the period.'],
    'Stock health': ['Growth, margins, cash and debt from Yahoo’s latest figures. Shares outstanding over the last year shows dilution: new shares make each one a smaller piece of the company.'],
    'Stock analysts': ['Yahoo’s analyst consensus (1 strong buy to 5 sell), price targets, the share rating it a buy now and three months ago, rating changes in the last 90 days, how next year’s earnings estimate moved, and the last four quarters’ earnings against what was expected.'],
    'Stock risk': ['Beta is how much it moved for each 1% move of the S&P 500 over the last year of daily closes (Yahoo’s own beta uses five years of months). Volatility is the yearly spread of daily moves. Margin it needs is your broker’s rate where you entered one, else the estimate the Margin page uses.'],
    'Congress and insiders': [
      'Members of Congress must report each trade by them, their spouse or their children within 45 days. Basis keeps every trade they reported, from Capitol Trades, which reads the House and Senate filings and adds the price that day. A filing gives the amount as a range ($1M to $5M, say); when it also gives the shares, like Paul Pelosi’s do, the exact count is used.',
      'For each member: what they bought and sold, their average price, the return from that price to today and VOO over the same days. That return holds whether or not they still own it. Click a member for every trade they reported, and Follow the ones you want to count double in the grade.',
      'Basis starts you following Nancy Pelosi and the members with the highest returns in Unusual Whales\u2019 yearly Congress trading reports: David Rouzer and Ron Wyden (2024), and the 2025 top ten, Warren Davidson, Donald Norcross, Terri Sewell, Bryan Steil, Alex Padilla, Nick LaLota, Rick Scott, Michael Guest, Tom McClintock and Dwight Evans. Unfollow any of them on their page.',
      'Insiders are the company’s officers, directors and largest owners, from their SEC Form 4 filings via Yahoo. Only trades on the open market are shown; grants and option exercises are left out.',
      'The grade: +2 for Congress buying of $1M or more on balance in 6 months, by 3 or more members or by one you follow; +1 for less; the same down for selling; +1 more when insiders bought with their own money. A member whose trades in the stock come to less than $15,000 either way is left out (some family accounts trade a few thousand dollars of everything), unless you follow them.'],
    'Congress lately': ['The stocks members of Congress bought most on balance in the last 90 days of reported trades: the ones a member you follow bought first, then by how many members bought (each $15,000 or more net) and the dollars. Beside it, the newest trades of the members you follow. Reports come up to 45 days after a trade.'],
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
    const paras = HELP[btn.dataset.help];
    if (!paras) return;
    if (qFor && qFor !== btn) qFor.setAttribute('aria-expanded', 'false');
    qFor = btn; qPinned = !!pin;
    fill(qtip, ...paras.map((t) => h('p', { text: t })));
    qtip.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
    btn.setAttribute('aria-describedby', 'qtip');
    const r = btn.getBoundingClientRect(), w = Math.min(380, window.innerWidth - 24);
    qtip.style.width = w + 'px';
    qtip.style.left = Math.max(12, Math.min(r.left - 14, window.innerWidth - w - 12)) + 'px';
    const tall = qtip.offsetHeight, below = r.bottom + 8;
    const top = below + tall > window.innerHeight - 8 && r.top - 8 - tall > 8 ? r.top - 8 - tall : below;
    qtip.style.top = Math.max(8, Math.min(top, window.innerHeight - tall - 8)) + 'px';
  }
  function qClose() {
    clearTimeout(qTimer);
    if (qFor) { qFor.setAttribute('aria-expanded', 'false'); qFor.removeAttribute('aria-describedby'); }
    qFor = null; qPinned = false; qtip.hidden = true;
  }
  document.addEventListener('mouseover', (e) => {
    const b = e.target.closest ? e.target.closest('[data-help]') : null;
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
        const day = rest.reduce((a, p) => a + p.value * (p.change_pct || 0), 0) / v;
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
        const val = mode === 'day' ? (p.change_pct || 0) : mode === 'high' ? (isNum(p.from_ath) ? p.from_ath * 100 + 20 : null) : (isNum(p.gain_pct) ? p.gain_pct * 100 : null);
        const label = val == null ? (mode === 'gain' ? 'basis ?' : '') : mode === 'high' ? (p.from_ath > -0.005 ? 'at high' : (p.from_ath * 100).toFixed(0) + '%') : `${val > 0 ? '+' : ''}${val.toFixed(mode === 'day' ? 2 : 0)}%`;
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
            : [{ label: 'Value', value: money(p.value, 0) }, { label: 'Today', value: spct((p.change_pct || 0) / 100, 2), cls: tone(p.change_pct) }]
              .concat([...p.other].sort((a, b) => Math.abs(b.change_pct || 0) - Math.abs(a.change_pct || 0)).slice(0, 6).map((x) => ({ label: x.symbol, value: spct((x.change_pct || 0) / 100, 2), cls: tone(x.change_pct) })))));
          el.addEventListener('pointerleave', hideTip);
          return el;
        }
        el.addEventListener('click', () => openSymbol(p.symbol));
        el.addEventListener('pointermove', (ev) => showTip(ev.clientX, ev.clientY, `${p.symbol}  ${p.name || ''}`, [
          { label: 'Value', value: money(p.value, 0) }, { label: 'Today', value: spct((p.change_pct || 0) / 100, 2), cls: tone(p.change_pct) },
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
  function periodReturns(m) {
    const p = m.performance, hs = m.history;
    if (!p || !p.ready) return [];
    const idx = p.index, dates = hs.dates, n = dates.length, last = new Date(dates[n - 1] + 'T12:00:00');
    const lv = p.bench && p.bench.M2 ? p.bench.M2.px : null;
    const at = (iso) => { let i = dates.findIndex((d) => d >= iso); if (i < 0) i = n - 1; return Math.max(0, i - (i > 0 ? 1 : 0)); };
    const back = (days) => { const d = new Date(last); d.setDate(d.getDate() - days); return d.toISOString().slice(0, 10); };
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
  function heroCard(m) {
    const p = m.performance || {}, inc = (m.income || {}).next12 || {}, mg = (m.margin || [])[0], lev = m.leverage, m2 = m.m2;
    const extMove = ((m.extended || {}).move || 0) + ((m.estimated || {}).move || 0), est = m.estimate;
    const prevClose = m.net_worth - m.day_change - extMove;               // net worth is live; today is the session
    const dayPct = prevClose ? m.day_change / prevClose : null;
    const stat = (label, value, cls, sub, title) => h('div', { class: 'hstat', title: title || null }, h('div', { class: 'label', text: label }), h('div', { class: 'v ' + (cls || ''), text: value }), sub ? h('div', { class: 'sub2' }, sub) : null);
    const per = periodReturns(m);
    const m2b = p.bench && p.bench.M2, behind = m2b ? p.final - m2b.final : null;
    const gainPct = p.net_in ? p.gain / p.net_in : null;
    const loanSub = mg && mg.rate ? [`${pct(mg.rate, 2)} a year`, CENSOR ? '' : `, ${money(-mg.interest_year / 12, 0)} a month`,
      isNum(mg.vs_m2) ? h('span', { class: mg.vs_m2 <= 0 ? 'up' : 'down', text: `. ${Math.abs(mg.vs_m2 * 100).toFixed(2)} pts ${mg.vs_m2 <= 0 ? 'under' : 'over'} M2` }) : null] : '';
    return h('div', { class: 'card hero2' },
      h('div', { class: 'hmain' }, h('div', { class: 'hnum' }, h('div', { class: 'label' }, 'Net worth', helpIcon('Net worth')), h('div', { class: 'big', text: money(m.net_worth, 0) }),
        h('div', { class: 'hdelta' }, h('span', { class: 'pill ' + tone(m.day_change), text: `${spct(dayPct, 2)} today` }),
          CENSOR ? null : h('span', { class: 'delta ' + tone(m.day_change), text: smoney(m.day_change, 0) })),
        m.extended && Math.abs(m.extended.move) >= 1 ? h('div', { class: 'delta ' + tone(m.extended.move), style: 'font-size:13px;margin-top:6px', text: `${chgText(m.extended.move, m.extended.move / (m.net_worth - extMove))} ${m.extended.session === 'pre' ? 'pre-market' : 'after hours'}` }) : null,
        est && Math.abs(est.move) >= 1 ? h('div', { class: 'delta est-line ' + tone(est.move) }, `${chgText(est.move, est.move / (m.net_worth - est.move))} ${est.kind === 'partial' ? 'partial estimate' : 'estimate'}`, helpIcon('Estimated prices')) : null),
        h('div', { class: 'ptable' },
          h('span', {}), ...per.map(([k]) => h('em', { text: k })),
          h('span', { class: 'pl', text: 'Return' }), ...per.map(([, v]) => h('b', { class: tone(v), text: spct(v, 1) })),
          m2b ? h('span', { class: 'pl', text: 'vs M2', title: 'Your return against the growth of the M2 money supply over the same days' }) : null,
          ...(m2b ? per.map(([k, , v]) => h('b', { class: tone(v), text: k === '1D' || k === '1W' || !isNum(v) ? '' : spct(v, 1) })) : []))),
      h('div', { class: 'hstats', style: '--hs-n:' + (m.margin_on ? (lev ? 5 : 4) : 3) },
        stat('Gain since ' + (p.start ? shortDate(p.start) : '-'), CENSOR ? spct(gainPct, 1) : smoney(p.gain, 0), tone(p.gain),
          p.ready ? [CENSOR ? 'on the money you put in' : `${money(p.net_in, 0)} put in`, isNum(behind) ? h('span', { class: tone(behind), text: CENSOR ? `. ${m2Word(p.final / m2b.final - 1)}` : `. ${money(Math.abs(behind), 0)} ${behind >= 0 ? 'ahead of' : 'behind'} M2` }) : null] : '',
          m2b ? 'M2: the same deposits growing with the money supply' : null),
        stat('Assets', money(isNum(m.assets) ? m.assets : m.invested, 0), '', `${m.positions.length} holdings, ${openAccounts(m).length} accounts` + (m.margin_on ? ', before the loan' : '')),
        !m.margin_on ? null : stat('Margin loan', mg ? money(-mg.debt, 0) : '$0', mg && mg.debt ? 'down' : '', loanSub,
          m2 && mg && mg.rate ? `M2 grew ${pct(m2.yoy, 2)} in the last 12 months. A loan that costs less than that is cheaper than new money.` : null),
        lev ? stat('Leverage', lev.margin.toFixed(2) + 'x', lev.margin >= 3 ? 'down' : lev.margin >= 2 ? 'warn' : '',
          [CENSOR ? 'holdings over your own money, margin account' : `${money(lev.held, 0)} held on ${money(lev.equity, 0)} of your own`, isNum(lev.taxable) ? `. ${lev.taxable.toFixed(2)}x across all non-IRA accounts` : ''],
          'Holdings divided by your own money in the margin account. Retirement accounts are left out: they are not collateral.') : null,
        stat('Income, next 12 months', smoney(inc.net, 0), tone(inc.net), CENSOR ? 'dividends and options, less interest' : `dividends ${money(inc.dividends, 0)}, options ${smoney(inc.options_pace, 0)}, interest ${money(inc.interest, 0)}`)));
  }
  function marginCard(m) {
    const mg = (m.margin || [])[0];
    if (!mg) return null;
    const buffer = mg.excess, reqv = mg.requirement;
    const total = Math.max(reqv + Math.max(buffer, 0), 1);
    const bar = h('div', { class: 'gauge' }), used = h('i', { class: 'req' }), free = h('i', { class: 'buf ' + (buffer < 0 ? 'neg' : buffer / total < 0.1 ? 'thin' : '') });
    used.style.flex = String(reqv / total); free.style.flex = String(Math.max(buffer, 0) / total || 0.002);
    bar.append(used, free);
    const kv = (a, v, cls) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', { class: cls || '', text: v }));
    return panel('Margin buffer', ['/risk', 'Details'],
      h('div', { class: 'mid ' + (buffer < 0 ? 'down' : buffer / total < 0.1 ? 'warn' : 'up'), text: `${money(buffer, 0)}` },
        h('span', { class: 'dim', style: 'font-size:14px;margin-left:8px', text: pct(buffer / total, 1) })),
      h('div', { class: 'faint', style: 'font-size:12px;margin:-2px 0 8px', text: m.estimate ? 'Estimate at estimated prices (markets closed)' : 'Estimate at live prices' }),
      bar,
      h('div', { style: 'margin-top:10px' },
        kv('Maintenance', money(reqv, 0)),
        kv('Margin loan', money(mg.debt, 0)),
        kv('A call after a drop of', isNum(mg.drop_to_call) ? pct(mg.drop_to_call, 1) : '-', mg.drop_to_call < 0.05 ? 'down' : ''),
        mg.crypto ? kv('Crypto, not counted', money(mg.crypto, 0)) : null,
        ...(m.transit || []).filter((t) => t.status === 'in transit' && t.to_name === mg.account).map((t) => kv('On the way in, not counted yet', money(t.value, 0))),
        mg.interest_year ? kv(`Interest at ${pct(mg.rate, 2)}`, money(-mg.interest_year, 0) + ' a year') : null,
        isNum(mg.vs_m2) ? kv(`Loan rate vs M2 (${pct(mg.m2_yoy, 2)})`, `${Math.abs(mg.vs_m2 * 100).toFixed(2)} pts ${mg.vs_m2 <= 0 ? 'under' : 'over'}`, mg.vs_m2 <= 0 ? 'up' : 'down') : null,
        m.leverage ? kv('Leverage', m.leverage.margin.toFixed(2) + 'x') : null),
      mg.crypto ? h('p', { class: 'note', text: `Crypto carries no margin. Selling it pays down the loan, so every ${price(1000, 0)} sold adds ${price(1000, 0)} to the buffer (enough for about ${price(4000, 0)} of stock at 25%).` }) : null);
  }
  function openAccounts(m) { return m.accounts.filter((a) => (a.rows || a.equity) && !a.closed); }
  function accountsCard(m) {
    const hs = m.history;
    const rows = openAccounts(m).sort((a, b) => b.equity - a.equity);
    const moving = (m.transit || []).filter((t) => t.status === 'in transit' && t.value > 0.5);
    const pend = m.accounts.filter((a) => (a.pending || []).length), off = m.hidden_accounts || [];
    const pendTxt = pend.map((a) => `${a.name} ${a.pending.slice(0, 5).map((x) => `${x.qty > 0 ? '+' : ''}${qty(x.qty)} ${x.symbol.replace('-USD', '')}`).join(', ')}${a.pending.length > 5 ? ` and ${a.pending.length - 5} more` : ''}`).join('; ');
    return panel('Accounts', ['/settings', 'Manage'], h('div', { class: 'rows' }, rows.map((a, i) => {
      const ser = (hs.accounts || []).find((x) => x.account === a.name);
      const vals = ser ? ser.value.slice(-90) : [];
      return h('div', { class: 'row acct' }, h('div', { class: 'l' }, h('div', { class: 'aname', text: a.name }), h('div', { class: 'faint', style: 'font-size:12px', text: a.value_note ? 'total only' : a.is_margin && a.cash < 0 ? `loan ${money(-a.cash, 0)}` : `cash ${money(a.cash, 0)}` })),
        sparkline(vals, ACCT_COLORS[i % ACCT_COLORS.length]),
        h('div', { class: 'r' }, h('div', { text: money(a.equity, 0) }), h('div', { class: tone(a.day_change), style: 'font-size:12.5px', text: smoney(a.day_change, 0) })));
    }), moving.map((t) => h('div', { class: 'row acct' }, h('div', { class: 'l' }, h('div', { class: 'aname', text: `On the way to ${t.to_name}` }), h('div', { class: 'faint', style: 'font-size:12px', text: `from ${t.from_name}, since ${shortDate(t.start)}${t.expected ? `, expected ${shortDate(t.expected)}` : ''}` })),
      h('span', {}), h('div', { class: 'r' }, h('div', { text: money(t.value, 0) }), h('div', { class: 'faint', style: 'font-size:12.5px', text: 'in transit' }))))),
    h('div', { style: 'margin-top:12px' }, segbar(rows.map((a) => ({ name: a.name, v: a.equity })), ACCT_COLORS)),
    pend.length ? h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: `Taken from the brokers’ positions until the activity rows catch up (they arrive about a day later): ${pendTxt}.` }) : null,
    off.length ? h('p', { class: 'acoff', style: 'margin:12px 0 0' }, `Switched off, not counted anywhere: ${off.map((a) => a.name).join(', ')}. `, h('a', { href: '/settings', text: 'Change in Data and settings' })) : null);
  }
  function moversCard(m) {
    const movers = [...m.positions].sort((a, b) => Math.abs(b.day_change) - Math.abs(a.day_change)).slice(0, 7);
    return panel('Biggest moves today', null, h('div', { class: 'rows' }, movers.map((x) => h('div', { class: 'row click', onclick: () => openSymbol(x.symbol) },
      h('div', { class: 'l' }, h('div', { class: 'sym', text: x.symbol }), h('div', { class: 'name', text: x.name })),
      h('div', { class: 'r' }, h('div', { class: tone(x.day_change), text: smoney(x.day_change, 0) }), h('div', { class: 'faint', style: 'font-size:12px', text: spct((x.change_pct || 0) / 100, 2) }))))));
  }
  function comingCard(m) {
    const today = m.today, limit = new Date(today + 'T12:00:00'); limit.setDate(limit.getDate() + 21);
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
    const rows = (m.income.received_rows || []).filter((r) => r.sub in subs);
    const d30 = new Date(m.today + 'T12:00:00'); d30.setDate(d30.getDate() - 30);
    const iso30 = d30.toISOString().slice(0, 10), year = m.today.slice(0, 4);
    const sum = (f) => rows.filter(f).reduce((a, r) => a + r.amount, 0);
    const shortAcct = (a) => (a || '').replace('Robinhood ', 'RH ').replace('Fidelity ', 'Fid ');
    return panel('Recent dividends', ['/income', 'All income'],
      h('div', { class: 'feed-tot' }, h('span', {}, h('div', { class: 'label', text: 'Last 30 days' }), h('div', { class: 'up', text: money(sum((r) => r.date >= iso30)) })),
        h('span', {}, h('div', { class: 'label', text: `In ${year}` }), h('div', { class: 'up', text: money(sum((r) => r.date.startsWith(year))) }))),
      rows.length ? h('div', { class: 'rows' }, rows.slice(0, 12).map((r) => h('div', { class: 'row' },
        h('div', { class: 'l' }, h('div', {}, h('span', { class: 'sym', text: r.symbol || 'Cash' }), h('span', { class: 'faint', style: 'font-size:12px;margin-left:8px', text: shortAcct(r.account) })),
          h('div', { class: 'faint mono', style: 'font-size:12px', text: new Date(r.date + 'T12:00:00').toLocaleDateString([], { month: 'short', day: 'numeric' }) + (subs[r.sub] ? `  \u00b7  ${subs[r.sub]}` : '') })),
        h('div', { class: 'r up', text: '+' + money(r.amount) })))) : h('p', { class: 'dim', text: 'No dividends yet.' }));
  }

  function incomeCard(m) {
    const inc = m.income, n = inc.next12 || {}, years = (inc.by_year || []).filter((b) => b.year >= new Date().getFullYear() - 2);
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
      fill(c, c.firstChild, h('p', { class: 'dim', style: 'margin:0 0 8px;font-size:13px', text: `Friday ${shortDate(mn.expiry)}. ${mn.calls.length} call and ${mn.puts.length} put ideas pass your rules; ${mn.skips.length} skips.` }),
        ideas.length ? h('div', { class: 'rows' }, ideas.map((r) => h('div', { class: 'row' }, h('div', { class: 'l' }, h('div', { class: 'sym', text: `${r.symbol} ${r.strike} ${r.right === 'P' ? 'CSP' : 'CC'}` }), h('div', { class: 'faint', style: 'font-size:12px', text: r.reason.split(';')[0] })),
          h('div', { class: 'r' }, h('div', { text: `${pct(r.week, 2)} return` }), h('div', { class: 'faint', style: 'font-size:12px', text: `${money(r.credit, 0)} on ${money(r.collateral * r.contracts, 0)} held` }))))) : h('p', { class: 'dim', text: 'Nothing meets the target this week.' }),
        mn.notes.length ? h('p', { class: 'note', text: mn.notes[0] }) : null);
    };
    getMenu().then(fillIt);
    return c;
  }
  function marketCard() {
    const c = panel('Market valuation', ['/market', 'Market'], h('div', { class: 'loading', text: 'Loading' }));
    (ST.market ? Promise.resolve(ST.market) : api('/api/market').then((x) => (ST.market = x))).then((mk) => {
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
  function getDoom(brief) {
    const key = brief ? 'doomBrief' : 'doomFull', c = ST[key];
    if (c && Date.now() - c.at < 600e3) return Promise.resolve(c.d);
    return api('/api/doom' + (brief ? '?brief=1' : '')).then((d) => { ST[key] = { d, at: Date.now() }; return d; });
  }
  // A cycle's peak as shown: the highest reading inside any day when the app has one (refresh_hilo in fin/doom.py),
  // else the highest closing reading. Cycles and eras themselves are judged on closing readings.
  const etTime = (ts) => new Date(ts * 1000).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/New_York' }) + ' ET';
  const doomPeak = (c) => (isNum(c.high) ? c.high : c.peak);
  const doomPeakDate = (c) => (isNum(c.high) ? c.high_date : c.peak_date);
  const doomPeakHow = (c) => (!isNum(c.high) ? '' : c.high_src === 'seen' ? 'as you saw it live' : c.high_src === 'live' ? `read live${c.high_at ? ' at ' + etTime(c.high_at) : ''}` : `inside the day${c.high_at ? ', ' + etTime(c.high_at) : ''}`);
  function doomHead(d, big) {
    const n = d.now, rng = isNum(n.high) && isNum(n.low) && Math.round(n.high) !== Math.round(n.low) ? ` Range that day: ${n.low.toFixed(0)} to ${n.high.toFixed(0)}.` : '';
    return h('div', { class: 'dhead' + (big ? ' lg' : '') }, h('div', { class: 'dscore', text: Math.round(n.score) }),
      h('div', {}, h('div', { class: 'dlabel', text: n.label }), h('div', { class: 'faint', style: 'font-size:12px', text: `0 is calm, 100 is panic. ${longDate(n.date)}.${rng}` })));
  }
  function doomGauge(d, cls) {
    const g = h('div', { class: 'dgauge' + (cls ? ' ' + cls : '') });
    for (const mk of d.marks) {
      const t = h('b', { class: 'dmark' }); t.style.left = mk.score + '%';
      t.addEventListener('pointermove', (ev) => showTip(ev.clientX, ev.clientY, mk.name, [{ label: longDate(mk.date), value: mk.score.toFixed(0) }]));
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
    const rows = [{ name: 'Today', date: d.now.date, score: d.now.score, today: true }, ...d.marks.map((mk) => ({ name: mk.name, date: mk.date, score: mk.score })), ...extra]
      .sort((a, b) => b.score - a.score);
    return h('div', { class: 'dcmp' }, rows.map((r) => {
      const bar = h('i'); bar.style.width = r.score + '%'; bar.style.background = col(r.score);
      return h('div', { class: 'drow' + (r.today ? ' today' : '') }, h('span', { class: 'n' }, h('b', { text: r.name }), h('em', { text: longDate(r.date) })),
        h('div', { class: 'dbar' }, bar), h('span', { class: 'v mono', text: r.score.toFixed(0) }));
    }));
  }
  function doomLine(d) {
    const out = [], ref = d.marks.find((mk) => mk.key === 'tariff'), b = d.base, n = d.now.score;
    if (ref) {
      const diff = Math.round(ref.score) - Math.round(n);
      out.push(diff > 0 ? `${diff} point${diff === 1 ? '' : 's'} under the April 8, 2025 bottom (${ref.score.toFixed(0)}).` : diff < 0 ? `${-diff} point${diff === -1 ? '' : 's'} above the April 8, 2025 bottom (${ref.score.toFixed(0)}).` : 'Level with the April 8, 2025 bottom.');
    }
    if (b) out.push(`The ${b.count} times since 2010 the score first reached ${b.level}, the S&P 500 fell a median ${pct(-b.median_further_drop, 1)} more before turning (worst ${pct(-b.worst_further_drop, 0)}), the score topped out at a median ${b.median_peak.toFixed(0)}, and the S&P 500 was higher a year later ${b.up_12m} of ${b.n_12m} times.`);
    return out.join(' ');
  }
  function doomButton(d) {
    const cur = d.cycle && d.cycle.current;
    return h('a', { class: 'btn doom-btn' + (cur ? ' on' : ''), href: '/doom' },
      h('span', { text: 'Doom dashboard' }), h('em', { text: cur ? `${cur.phase}, day ${cur.length}, peak ${doomPeak(cur).toFixed(0)}` : 'standby' }));
  }
  function doomCard() {
    const c = panel('Doom score', ['/market', 'Details'], h('div', { class: 'loading', text: 'Loading' }));
    getDoom(true).then((d) => {
      if (!d || d.error || !d.now) { fill(c, c.firstChild, h('p', { class: 'faint', text: (d && d.error) || 'No data yet.' })); return; }
      const eu = h('div');
      fill(c, c.firstChild, doomHead(d), doomGauge(d), doomGroups(d), doomCompare(d), h('p', { class: 'dim', style: 'font-size:13px;margin:12px 0 0', text: doomLine(d) }), doomButton(d), eu);
      getEuph(true).then((e) => { if (e && e.now) fill(eu, euphButton(e)); }).catch(() => {});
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
    return api('/api/euphoria' + (brief ? '?brief=1' : '')).then((d) => { ST[key] = { d, at: Date.now() }; return d; });
  }
  function euphHead(d, big) {
    return h('div', { class: 'dhead' + (big ? ' lg' : '') }, h('div', { class: 'dscore', text: Math.round(d.now.score) }),
      h('div', {}, h('div', { class: 'dlabel', text: d.now.label }), h('div', { class: 'faint', style: 'font-size:12px', text: `0 is cold, 100 is euphoria. ${longDate(d.now.date)}.` })));
  }
  function euphButton(d) {
    const cur = d.cycle && d.cycle.current;
    return h('a', { class: 'btn doom-btn eu' + (cur ? ' on' : ''), href: '/euphoria' }, h('span', { text: 'Euphoria dashboard' }),
      h('em', { text: cur ? `${cur.phase}, day ${cur.length}, peak ${cur.peak.toFixed(0)}` : `${Math.round(d.now.score)}, ${d.now.label.toLowerCase()}` }));
  }
  // short names and values for a reading, as the tables show them
  const EU_SHORT = { fg: 'CNN Fear & Greed', vix: 'VIX', vix_ratio: 'VIX vs 3-month', pc: 'Put/call', junk: 'Junk spread', spx_200: 'S&P vs 200-day',
    ndx_200: 'Nasdaq-100 vs 200-day', spx_1y: 'S&P one-year', spx_highs: 'New highs', spx_pe: 'S&P P/E vs median', ndx_pe: 'Nasdaq-100 P/E vs median',
    cfg: 'Crypto Fear & Greed', btc_200: 'Bitcoin vs 200-day' };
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
    const b = h('b', { class: 'mono chipv', text: v.toFixed(0) }); b.style.background = col(v);
    return b;
  }
  function euphLine(d) {
    const out = [], ref = d.marks.find((mk) => mk.key === '2025'), n = Math.round(d.now.score);
    if (ref) {
      const diff = Math.round(ref.score) - n;
      out.push(diff > 0 ? `${diff} point${diff === 1 ? '' : 's'} under the peak before the tariff crash (${ref.score.toFixed(0)} on ${longDate(ref.date)}).`
        : diff < 0 ? `${-diff} point${diff === -1 ? '' : 's'} above the peak before the tariff crash (${ref.score.toFixed(0)}).` : 'Level with the peak before the tariff crash.');
    }
    if (d.now.hot && d.now.hot.length) out.push(`Greediest readings now: ${euHot(d, d.now.hot)}.`);
    return out.join(' ');
  }
  // the reminder: when things are great, what came after the last times they were this great
  function euphGuard(d) {
    const sc = d.now.score, rules = (d.cycle || {}).rules || {}, hs = (d.cycle || {}).hindsight;
    const lv = (d.levels || []).filter((x) => x.level <= Math.max(sc, 60)).pop();
    if (sc >= 60 && lv) {
      return h('div', { class: 'eguard hot' }, h('b', { text: 'Things are great. It can still go back down.' }),
        h('p', { text: `After the score first reached ${lv.level}, the S&P 500 dipped 5% or more within six months ${lv.dip5} of ${lv.count} times, and 10% or more ${lv.dip10} times (worst ${pct(-lv.worst_drop, 0)}, from ${longDate(lv.worst_date)}). It was higher a year later ${lv.up_12m} of ${lv.n_12m} times, so this is not a reason to sell everything. It is the time to stop adding leverage and to build the war chest.` }));
    }
    return h('div', { class: 'eguard' }, h('b', { text: 'Euphoria check' }),
      h('p', { text: `Nothing to rein in right now. A euphoria cycle starts when the score reaches ${rules.start}.` + (hs ? ` After past cycles, the S&P 500 was lower at the next Doom peak ${hs.lower} of ${hs.count} times.` : '') }));
  }

  // ---- war chest and liquidation line (fin/warchest.py) -------------------------------------------------------------
  const ACCT_STATUS = { ok: ['Buffer left'], call: ['Margin call'], wiped: ['Loan over holdings'], past: ['Already this deep'] };
  const ACCT_RANK = { past: 0, ok: 1, call: 2, wiped: 3 };               // how a status sorts: worse is higher
  const doomAt = (x) => (!x ? '-' : x.beyond ? `${x.max.toFixed(0)}+` : x.mid.toFixed(0));
  const doomAtText = (x) => (!x ? '' : x.beyond
    ? `that is deeper than any day since 2010 (the deepest was ${pct(x.deepest, 0)} under the high), so expect the Doom score at its highest readings (${x.max.toFixed(0)} so far)`
    : `the Doom score has read about ${x.mid.toFixed(0)} on past days that deep (${x.lo.toFixed(0)} to ${x.hi.toFixed(0)})`);
  const sumBuf = (r) => r.accounts.reduce((a, x) => a + x.buffer, 0);
  function warChestCard(w, active) {
    const f = String(ST.wcSafe || 0.1), s0 = w.scenarios[0], lines = w.lines || [];
    const kv = (a, v, cls, title) => h('div', { class: 'kv', title: title || null }, h('span', { text: a }), h('span', { class: cls || '', text: v }));
    const chips = h('div', { class: 'chips' }, w.safety.map((x) => h('button', { class: 'chip' + (String(x) === f ? ' on' : ''), text: pct(x, 0), onclick: () => { ST.wcSafe = x; render(); } })));
    const left = h('div', { class: 'wc-now' },
      h('div', { class: 'label', text: 'Ready to deploy now' }),
      h('div', { class: 'big' + (s0.chest[f] > 0 ? '' : ' down'), text: money(s0.chest[f], 0) }),
      h('div', { class: 'dim', style: 'font-size:13px', text: !lines.length ? `${money(w.cash_total, 0)} in cash, across your accounts.` : lines.some((l) => isNum(l.call) && l.call <= +f)
        ? `${money(w.cash_total, 0)} in cash, and no safe margin room: a ${pct(+f, 0)} S&P 500 fall would bring a margin call even if you bought nothing more.`
        : `${money(w.cash_total, 0)} in cash, plus ${money(s0.chest[f] - w.cash_total, 0)} you could borrow and still take another ${pct(+f, 0)} S&P 500 fall without a margin call.` }),
      h('div', { style: 'margin-top:12px' },
        kv('Cash, all accounts', money(w.cash_total, 0), '', w.cash.map((c) => `${c.account}: ${money(c.cash, 2)}`).join('\n')),
        ...lines.map((l) => kv(`Margin buffer, ${l.account}`, money(l.buffer, 0), l.buffer < 0 ? 'down' : '')),
        ...lines.filter((l) => isNum(l.buying_power)).map((l) => kv('Buying power the broker shows', money(l.buying_power, 0), '', 'From SnapTrade: what the broker would let you buy right now. Not all of it is safe to use.')),
        ...(w.transit || []).map((t) => kv(`On the way${t.to ? ' to ' + t.to : ''}, not counted`, money(t.value, 0)))),
      h('div', { class: 'wc-safe' }, h('span', { class: 'faint', text: 'After buying, still able to take another S&P 500 fall of' }), chips));
    const sq = table([
      { label: 'S&P 500 from here', sort: (r) => -r.fall, get: (r) => (r.fall ? spct(-r.fall, 0) : 'Today') },
      { label: 'Under its high', r: true, m: true, get: (r) => pct(r.under_high, 1) },
      { label: 'Doom', r: true, get: (r) => doomAt(r.doom) },
      { label: 'Net worth', r: true, get: (r) => money(r.net_worth, 0) },
      ...(lines.length ? [{ label: 'Margin buffer', r: true, cls: (r) => (sumBuf(r) < 0 ? 'down' : ''), get: (r) => money(sumBuf(r), 0) }] : []),
      { label: 'Ready to deploy', r: true, get: (r) => money(r.chest[f], 0) },
      ...(lines.length ? [{ label: 'Margin account', r: true, sort: (r) => ACCT_RANK[r.status], get: (r) => h('span', { class: 'st ' + r.status, text: ACCT_STATUS[r.status][0] }) }] : [])], w.scenarios);
    return h('div', { class: 'card wc' + (active ? '' : ' lead') },
      h('div', { class: 'panel-head' }, ht('War chest'), h('span', { class: 'tag ' + (active ? 'bad' : ''), text: active ? 'Doom cycle on: this is what it is for' : 'Standby: build it up' })),
      h('div', { class: 'wc-grid' }, left, h('div', { class: 'wc-table' }, h('div', { class: 'label', text: 'How it shrinks as prices fall' }), sq)),
      h('p', { class: 'note', text: `Cash stays cash in a crash. Margin room does not: as prices fall, the same loan is a bigger share of what you hold, so the room shrinks just when doom makes buying look best. Ready to deploy is cash plus what the margin account could borrow at that point and still take another ${pct(+f, 0)} fall after buying, new buys moving like what it holds now. Doom is what the score read on past days with the S&P 500 that far under its high.` }));
  }
  const RULER_LABELS = { iran: 'Iran war', tariff: 'Tariff crash', 2022: '2022', covid: 'COVID', dotcom: 'Dot-com', gfc: '2008' };
  function liqRuler(el, w, l) {
    const W = Math.max(300, el.clientWidth || 600), padL = 12, padR = 18, max = 0.6;
    const x = (v) => padL + (Math.min(Math.max(v, 0), max) / max) * (W - padL - padR);
    const now = -w.now.now, call = l ? l.call_under_high : null, wipe = l ? l.wipe_under_high : null;
    // now, the margin call and the loan-over-holdings lines: labels go in the first row above where they fit
    const marks = [[now, 'Now', 'var(--text)'], [call, 'Margin call', 'var(--warn)'], [wipe, 'Loan over holdings', 'var(--down)']].filter((mk) => isNum(mk[0]));
    const placed = [];
    for (const mk of marks) {
      const label = `${mk[1]} ${pct(mk[0], 1)}`, wpx = label.length * 6.8, cx = x(mk[0]);
      const anchor = cx < wpx / 2 + 4 ? 'start' : cx > W - wpx / 2 - 4 ? 'end' : 'middle';
      const x0 = anchor === 'start' ? cx : anchor === 'end' ? cx - wpx : cx - wpx / 2, x1 = x0 + wpx;
      let row = 0;
      while (placed.some((p) => p.row === row && !(x1 + 10 < p.x0 || x0 > p.x1 + 10))) row++;
      placed.push({ mk, label, anchor, x0, x1, row });
    }
    const rows = Math.max(1, ...placed.map((p) => p.row + 1)), y0 = 14 * rows + 16, H = y0 + 74;
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': 'Past crashes against your margin call line' });
    const zone = (a, b, fill) => { if (b > a) svg.append(s('rect', { x: x(a), y: y0, width: Math.max(0, x(b) - x(a)), height: 10, fill })); };
    zone(0, now, 'var(--line-hi)');
    zone(now, isNum(call) ? call : max, 'rgba(76,224,160,0.45)');
    if (isNum(call)) zone(Math.max(now, call), isNum(wipe) ? wipe : max, 'rgba(255,170,59,0.55)');
    if (isNum(wipe)) zone(Math.max(now, wipe), max, 'rgba(255,101,132,0.5)');
    const txt = (xx, yy, t, anchor, cls) => { const e = s('text', { x: Math.min(W - 4, Math.max(4, xx)), y: yy, 'text-anchor': anchor || 'middle', class: cls || '' }); e.textContent = t; svg.append(e); return e; };
    for (let t = 0; t <= max + 1e-9; t += 0.1) txt(x(t), H - 4, t === 0 ? '0%' : `${Math.round(t * 100)}%`, t === 0 ? 'start' : t >= max - 1e-9 ? 'end' : 'middle', 'axis');
    // past crashes: a dot each on the track, the best known named underneath
    const named = [];
    for (const r of w.crashes) {
      const cx = x(-r.spx), c = s('circle', { cx, cy: y0 + 5, r: 4, fill: 'var(--text)', stroke: 'var(--card)', 'stroke-width': 1.5 });
      c.addEventListener('pointermove', (ev) => showTip(ev.clientX, ev.clientY, r.name, [{ label: 'S&P 500', value: spct(r.spx, 1) }, { label: 'Dates', value: `${shortDate(r.top)} to ${shortDate(r.low)}` }, { label: 'Your margin account', value: ACCT_STATUS[r.status][0] }]));
      c.addEventListener('pointerleave', hideTip);
      svg.append(c);
      if (RULER_LABELS[r.key]) named.push([cx, RULER_LABELS[r.key]]);
    }
    named.forEach(([cx, t], k) => txt(cx, y0 + 27 + (k % 2) * 14, t, null, 'lbl'));
    for (const p of placed) {
      const [v, , col] = p.mk, yy = 10 + p.row * 14;
      svg.append(s('line', { x1: x(v), x2: x(v), y1: yy + 3, y2: y0 + 14, stroke: col, 'stroke-width': 2 }));
      txt(x(v), yy, p.label, p.anchor, 'mk').style.fill = col;
    }
    fill(el, svg);
  }
  function liquidationCard(w) {
    const l = w.line, now = w.now;
    if (!l) return { el: h('div', { class: 'card' }, ht('Liquidation line'), h('p', { class: 'dim', text: 'No margin loan, so nothing can be sold out from under you.' })), draw: () => {} };
    const stat = (label, value, cls, sub) => h('div', { class: 'lstat' }, h('div', { class: 'label', text: label }), h('div', { class: 'v ' + (cls || ''), text: value }), sub ? h('div', { class: 'faint', style: 'font-size:12px', text: sub }) : null);
    const head = l.call == null
      ? h('p', { class: 'dim', text: 'No fall of the S&P 500 empties the margin buffer at today’s holdings.' })
      : l.call === 0
        ? h('div', { class: 'liq-head' }, h('div', { class: 'big down', text: 'Now' }), h('p', { class: 'dim', text: `The buffer at ${l.account} is already gone (estimate). The broker can sell without asking.` }))
        : h('div', { class: 'liq-head' }, h('div', { class: 'big ' + (l.call < 0.1 ? 'down' : l.call < 0.2 ? 'warn' : 'up'), text: spct(-l.call, 1) }),
          h('div', {}, h('div', { class: 'dlabel', text: 'S&P 500 fall from here to a margin call' }),
            h('p', { class: 'dim', style: 'margin:4px 0 0;font-size:13.5px', text: `That puts the S&P 500 ${pct(l.call_under_high, 1)} under its ${longDate(now.top)} high, with your margin holdings down about ${pct(l.call_portfolio, 0)}. The buffer at ${l.account} is gone there and the broker can sell without asking. At that depth ${doomAtText(l.call_doom)}.` })));
    const ruler = h('div', { class: 'chart liq-ruler' });
    const stats = h('div', { class: 'lstats' },
      stat('S&P 500 now', `${pct(-now.now, 1)} under its high`, '', `High ${shortDate(now.top)}; lowest close since, ${pct(-now.low_fall, 1)} under, on ${shortDate(now.low)}`),
      stat('Loan bigger than the holdings', isNum(l.wipe) ? `${spct(-l.wipe, 1)} from here` : 'never', 'down', isNum(l.wipe_under_high) ? `${pct(l.wipe_under_high, 1)} under the high; Doom about ${doomAt(l.wipe_doom)}` : ''),
      stat('Your margin holdings move', `${l.beta.toFixed(2)}x the S&P 500`, '', 'Beta from the last year of daily prices'),
      stat('Average maintenance', pct(l.maint, 1), '', `On ${money(l.holdings, 0)} held, ${money(l.debt, 0)} borrowed`));
    const crashT = table([
      { label: 'Crash', sort: (r) => r.top, get: (r) => h('div', {}, h('div', { text: r.name }), h('div', { class: 'faint', style: 'font-size:12px', text: `${shortDate(r.top)} to ${shortDate(r.low)}` })) },
      { label: 'S&P 500', r: true, cls: () => 'down', get: (r) => spct(r.spx, 1) },
      { label: 'Nasdaq-100', r: true, m: true, cls: () => 'down', get: (r) => (isNum(r.ndx) ? spct(r.ndx, 1) : '-') },
      { label: 'Doom at the low', r: true, m: true, get: (r) => (isNum(r.doom) ? scoreChip(r.doom, doomColor) : h('span', { class: 'faint', text: 'before 2010' })) },
      { label: 'You then', r: true, m: true, get: (r) => (isNum(r.you) ? spct(r.you, 1) : '-') },
      { label: 'From here', r: true, m: true, sort: (r) => (isNum(r.further) ? -r.further : 0), get: (r) => (isNum(r.further) ? spct(-r.further, 1) : 'already past') },
      { label: 'Margin account', r: true, sort: (r) => ACCT_RANK[r.status], get: (r) => h('span', { class: 'st ' + r.status, text: ACCT_STATUS[r.status][0] }) },
      { label: 'Net worth there', r: true, m: true, get: (r) => (isNum(r.net_worth) ? money(r.net_worth, 0) : '-') }], w.crashes);
    const takeT = table([
      { label: 'To take an S&P 500 fall of', get: (t) => `${pct(t.fall, 0)} from here` },
      { label: 'Deposit', r: true, sort: (t) => (t.ok ? 0 : t.deposit), get: (t) => (t.ok ? 'nothing' : money(t.deposit, 0)) },
      { label: 'Or sell', r: true, sort: (t) => (t.ok ? 0 : t.sell == null ? 1e15 : t.sell), get: (t) => (t.ok ? 'nothing' : t.sell == null ? 'more than you hold' : money(t.sell, 0)) }], l.to_take);
    const topShare = Math.max(...l.weights.map((x) => x.share), 0.0001);
    const wts = h('div', {}, l.weights.map((x) => {
      const fl = h('div', { class: 'fill' }); fl.style.width = (x.share / topShare) * 100 + '%'; fl.style.background = 'var(--down)';
      return h('div', { class: 'hbar', title: `Beta ${x.beta.toFixed(2)} (${x.how}), maintenance ${pct(x.maint, 0)}, down ${pct(x.fall, 0)} at the line` },
        h('span', { class: 'n', text: x.symbol.replace('-USD', '') }), h('div', { class: 'track' }, fl), h('span', { class: 'v', text: pct(x.share, 0) }));
    }));
    const el = h('div', { class: 'card' }, h('div', { class: 'panel-head' }, ht('Liquidation line'), h('a', { class: 'more', href: '/risk', text: 'Margin' })),
      head, stats,
      h('div', { class: 'label', style: 'margin:18px 0 0', text: 'Past crashes, measured from the S&P 500’s high' }), ruler,
      h('div', { class: 'legend' }, h('span', {}, mkKey('var(--line-hi)', true), 'Fallen so far'), h('span', {}, mkKey('rgba(76,224,160,0.45)', true), 'Buffer left'), h('span', {}, mkKey('rgba(255,170,59,0.55)', true), 'Margin call'), h('span', {}, mkKey('rgba(255,101,132,0.5)', true), 'Loan over holdings')),
      h('div', { style: 'margin-top:8px' }, crashT),
      h('div', { class: 'liq-two' },
        h('div', {}, h('div', { class: 'label', style: 'margin-bottom:6px', text: 'Getting further from the line' }), takeT),
        h('div', {}, h('div', { class: 'label', style: 'margin-bottom:10px', text: 'What drains the buffer most at the line' }), wts)),
      h('p', { class: 'note', text: 'Each crash is measured from the S&P 500’s high to its lowest close. From here is how much further the S&P 500 would have to fall from today for this selloff to match it; the account status is what today’s holdings would face there. You then is your own portfolio’s fall in that crash, from your time-weighted return. Each holding moves by its own beta, no holding falls more than 95%, and the maintenance rates are the Margin page’s. A broker can raise its rates in a crash, which would move the line closer. Selling spreads the sale over everything held, the money paying down the loan. Estimates, not the broker’s numbers.' }));
    return { el, draw: () => liqRuler(ruler, w, l) };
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
  function chartCard(m) {
    const c = h('div', { class: 'card panel' });
    perfChart(c, m, tier() >= 2 ? 340 : 260);
    return c;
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
    return h('a', { class: 'btn doom-btn', href: '/assets' }, h('span', { text: 'Assets dashboard' }),
      h('em', { text: g ? `Glory Days Net Worth ${money(g.now, 0)}` : '' }));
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
    const lineH = tier() >= 2 ? 280 : 220;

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

  function home(page, m) {
    page.classList.add('wide');
    const t = tier();
    const al = [...alerts(m), weekPeek()];
    const hero = heroCard(m), chart = chartCard(m), assets = assetsCard(m), heat = heatmap(m), income = incomeCard(m), alloc = allocationCard(m);
    const opts = m.sells_options ? optionsCard() : null, mkt = marketCard(), margin = marginCard(m), accts = accountsCard(m), movers = moversCard(m), coming = comingCard(m), recv = receivedCard(m);
    const doomc = doomCard(), rank = wealthCard(m);
    const col = (...k) => h('div', { class: 'col' }, ...k.filter(Boolean));
    const pair = (a, b) => (a && b ? h('div', { class: 'pair' }, a, b) : a || b);
    let cols;
    if (t === 1) cols = [col(...al, hero, chart, margin, assets, doomc, heat, income, alloc, opts, mkt, accts, movers, coming, recv, rank)];
    else if (t === 2) cols = [col(...al, hero, chart, assets, heat, pair(income, alloc), pair(opts, mkt)), col(margin, doomc, accts, movers, coming, recv, rank)];
    else if (t === 3) cols = [col(...al, hero, chart, assets, heat), col(income, alloc, pair(opts, mkt)), col(margin, doomc, accts, movers, pair(coming, recv), rank)];
    else cols = [col(...al, hero, chart, assets, income), col(heat, alloc, recv), col(doomc, opts, mkt, coming), col(margin, accts, movers, rank)];
    page.append(h('div', { class: 'dash t' + t }, cols));
  }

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
        const d = h('div', {}, h('div', { text: price(p.price) }), h('div', { class: tone(p.change_pct) + ' faint', style: 'font-size:12px', text: spct((p.change_pct || 0) / 100, 2) }),
          isNum(p.ext_pct) && Math.abs(p.ext_pct) >= 0.01 ? h('div', { class: tone(p.ext_pct), style: 'font-size:11.5px', text: `${spct(p.ext_pct / 100, 2)} ${(m.extended || {}).session === 'pre' ? 'pre' : 'after'}` }) : null,
          p.est ? h('div', { class: tone(p.est.pct), style: 'font-size:11.5px', title: p.est.close ? `A spot fund, at what its coins are worth: its close at ${price(p.est.close)} moved by ${estFrom(p.est)} since. Last trade ${price(p.est.last)}` : `Estimated from ${estFrom(p.est)} since the last trade at ${price(p.est.last)}`, text: `${spct(p.est.pct, 2)} est.` }) : null);
        if (isNum(p.from_ath)) {
          d.addEventListener('pointermove', (ev) => showTip(ev.clientX, ev.clientY, p.symbol, athRows(p)));
          d.addEventListener('pointerleave', hideTip);
        }
        return d;
      };
      rows.sort((a, b) => (get(a) > get(b) ? 1 : get(a) < get(b) ? -1 : 0) * dir);
      const cols = [
        { label: 'Holding', key: 'symbol', get: (p) => h('div', {}, h('div', { class: 'sym', text: p.symbol }), h('div', { class: 'name', text: p.name })) },
        { label: 'Shares', key: 'qty', r: true, m: !!ST.showAth, get: (p) => qty(p.qty) },   // on a phone, From high takes its place
        { label: 'Price', key: 'price', r: true, m: true, get: priceCell },
        ST.showAth ? { label: 'From high', key: 'ath', r: true, get: (p) => (isNum(p.from_ath) ? h('div', {}, h('div', { text: p.from_ath > -0.005 ? 'at high' : spct(p.from_ath, 1) }), h('div', { class: 'faint', style: 'font-size:12px', text: price(p.ath) })) : '') } : null,
        { label: 'Value', key: 'value', r: true, get: (p) => h('div', {}, h('div', { text: money(p.value, 0) }), CENSOR ? null : h('div', { class: tone(p.day_change), style: 'font-size:12px', text: smoney(p.day_change, 0) })) },
        { label: 'Weight', key: 'weight', r: true, m: true, get: (p) => pct(p.weight) },
        { label: 'Avg cost', key: 'avg', r: true, m: true, get: (p) => (p.avg_cost ? price(p.avg_cost) : h('span', { class: 'tag est', text: 'partial' })) },
        { label: 'Total gain', key: 'gain', r: true, get: (p) => (isNum(p.gain) ? (CENSOR ? h('div', { class: tone(p.gain), text: spct(p.gain_pct) }) : h('div', {}, h('div', { class: tone(p.gain), text: smoney(p.gain, 0) }), h('div', { class: tone(p.gain), style: 'font-size:12px', text: spct(p.gain_pct) }))) : h('span', { class: 'faint', text: 'basis unknown' })) },
        m.m2 ? { label: 'vs M2', key: 'm2', r: true, m: true, get: (p) => (isNum(p.vs_m2) ? h('span', { class: tone(p.vs_m2), title: 'Value against what you paid, grown at the pace of M2 since each purchase', text: spct(p.vs_m2, 0) }) : '') } : null,
        { label: 'Income / yr', key: 'income', r: true, m: true, get: (p) => (p.income ? money(p.income, 0) : '') },
      ];
      fill(holder, table(cols.filter(Boolean), rows, { sortKey: key, sortDir: dir, onSort: (k) => { ST.sort = [k, ST.sort[0] === k ? -ST.sort[1] : k === 'symbol' ? 1 : -1]; render(); }, onRow: (p) => openSymbol(p.symbol) }));
    }
    renderTable();
    const opts = (m.options || {}).open || [];
    if (opts.length) page.append(h('section', { class: 'block' }, card('Open options', table([
      { label: 'Contract', get: (o) => h('span', { class: 'mono', text: `${o.underlying} ${shortDate(o.expiry)} ${o.strike} ${o.right === 'C' ? 'call' : 'put'}` }) },
      { label: 'Position', r: true, sort: (o) => o.qty, get: (o) => (o.qty < 0 ? `short ${-o.qty}` : `long ${o.qty}`) },
      { label: 'Opened for', r: true, get: (o) => money(-o.cost) },
      { label: 'Now', r: true, get: (o) => (o.status === 'open' ? (o.quoted ? money(o.value) : 'no quote') : o.status) },
      { label: 'P/L', r: true, cls: (o) => tone(o.pnl), get: (o) => smoney(o.pnl) },
      { label: 'Stock', r: true, m: true, get: (o) => price(o.underlying_price) }], opts),
      h('p', { class: 'note', text: 'Contracts past their date that your latest export has not closed yet are shown as expired (or probably assigned if they finished in the money). The next upload settles them.' }))));
  }

  // ---- options: one dashboard. Selling on (Data and settings): this week's menu, open contracts, wheel trades and the
  // record. Selling off (the default): open contracts and the record, with the (?) by the title saying where to turn it on.
  const OPT_HOW = { expired: 'expired worthless', 'bought back': 'bought back', assigned: 'assigned', exercised: 'exercised', sold: 'sold' };
  const optLabel = (key) => { const [, exp, r, k] = String(key || '').split(' '); return exp ? `${+k} ${r === 'C' ? 'call' : 'put'} ${shortDate(exp)}` : 'Contract'; };
  const MARKET_STATE = { REGULAR: 'market open', PRE: 'pre-market', POST: 'after hours', POSTPOST: 'market closed', CLOSED: 'market closed', PREPRE: 'market closed' };
  function sellSwitch(m) {
    const on = !!m.sells_options;
    return h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'I sell covered calls and cash-secured puts',
      onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
        try { await api('/api/sells-options', { json: { on: !on } }); ST.menu = ST.wheel = null; await load(true); render(); }
        catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
  }
  // what an estimate is made from, in words: "Nasdaq-100 futures and Bitcoin"
  const estFrom = (e) => e.factors.map(([f]) => ({ 'ES=F': 'S&P 500 futures', 'NQ=F': 'Nasdaq-100 futures', 'RTY=F': 'Russell 2000 futures', 'BTC-USD': 'Bitcoin', 'ETH-USD': 'Ether' }[f] || f)).join(' and ');
  function estCard(m) {
    const on = !!(m.app || {}).estimates;
    const sw = h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'Estimate prices while stock prices are paused',
      onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
        try { await api('/api/estimates', { json: { on: !on } }); ST.intra = null; await load(true); render(); }
        catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    return card('Overnight estimates',
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'While stock prices are paused (8 PM to 4 AM Eastern, weekends and holidays), estimate each holding from S&P 500, Nasdaq-100 and Russell 2000 futures, Bitcoin and Ether, the way it has moved with them over the last year. Net worth, the margin buffer and the Live chart then move overnight, marked as an estimate until real prices are back.' }), sw));
  }
  function tradeCard(m) {
    const on = !!m.trades_options;
    const sw = h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'I buy calls and puts to trade',
      onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
        try { await api('/api/trades-options', { json: { on: !on } }); ST.trades = null; await load(true); render(); }
        catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    return card('Trading options',
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'Turn this on if you buy calls and puts to trade (separate from selling them). The Options tab then gets a Trading page of Bollinger band setups on what you hold: a call when one falls below its lower band, a put when one jumps above its upper band, each with how that kind of setup has tested on your stocks and a contract to buy.' }), sw));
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
    return card('Country', h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: `${how} The Taxes page and the tax column in What to sell first work out United States federal tax, so they show only there. In Canada, a sale at a loss bought back within 30 days is a superficial loss rather than a wash sale. Amounts are in US dollars: anything held or paid in another currency is turned into dollars at that day's rate.` }), sel));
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
      const rated = mgs.some((x) => x.rate), rows = mgs.flatMap((x) => x.rows.filter((r) => r.why !== 'long option' && r.why !== 'short put held as cash'));
      const own = rows.filter((r) => r.why === 'your rate').length;
      const mg0 = mgs.find((x) => x.rate) || mgs[0] || {};
      const alertCard = (m.app || {}).alerts ? 'Phone alerts' : canNotify() ? 'Notifications' : null;
      kids.push(h('div', { class: 'msteps' },
        step(mgs.length > 0, 'Which accounts borrow', mgs.length ? `${mgs.map((x) => x.account).join(', ')}.` + (how.startsWith('found: ') ? ' Your brokerage says so.' : '') : 'Tick the account your loan is in.',
          h('div', { class: 'macct' }, accts.map((a) => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: !!a.is_margin, onchange: async (e) => {
            await api('/api/account/margin', { json: { id: a.id, margin: e.target.checked } }); await load(true); render();
          } }), ' ' + a.name)))),
        step(rated, 'Interest rate', rated ? `${pct(mg0.rate, 2)} a year, ${mg0.rate_source}.` : 'Basis reads it from your margin interest charges once one shows up. Until then, enter your broker\u2019s rate.',
          h('a', { class: 'btn small', href: '/risk', text: rated ? 'Change it' : 'Enter it' })),
        step(rows.length > 0 && own >= rows.length, 'Each stock\u2019s maintenance rate', rows.length ? `${own} of ${rows.length} holdings have your broker\u2019s rate; the rest count at 25%, scaled to your broker\u2019s total if you entered one. SnapTrade doesn\u2019t pass these along from your broker.` : 'Shows once the account has holdings.',
          h('button', { type: 'button', class: 'btn small', text: 'Paste your broker\u2019s table', onclick: () => goCard('Margin rates per stock') })),
        alertCard ? step(true, 'Margin call alert', 'An alert when the buffer falls under the line you pick.', h('button', { type: 'button', class: 'btn small', text: 'Pick the line', onclick: () => goCard(alertCard) })) : null));
    }
    return card('Margin', ...kids);
  }
  const washWord = () => ((ST.model && ST.model.country) === 'CA' ? 'superficial loss' : 'wash sale');
  const CRYSTAL_SITE = 'https://bitcoin.connoraherne.com/crystal-ball/';
  function crystalCard(m) {
    const on = !!m.crystal_on;
    const sw = h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'Show the Crystal Ball',
      onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
        try { await api('/api/crystal-on', { json: { on: !on } }); await load(true); render(); }
        catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    return card('Crystal Ball',
      h('div', { class: 'sellsw' }, h('p', { class: 'dim' }, 'For anyone following Bitcoin. Turn this on and a Crystal Ball page (part of the Bitcoin tab while that is on) shows where Bitcoin is in its four-year cycle, read from its own history: where models put this cycle’s bottom, when the next top comes and how high it goes, each replayed on past cycles. While it is open, its price streams live from Coinbase\u2019s public feed. It runs on the web too, at ',
        h('a', { href: CRYSTAL_SITE, target: '_blank', rel: 'noopener', text: 'bitcoin.connoraherne.com/crystal-ball' }), '.'), sw));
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
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'For anyone holding Bitcoin, as coins, in spot funds like IBIT, or through companies that hold it like Strategy. Turn this on and a Bitcoin tab counts every sat you own (a company\u2019s after what it owes ahead of its shares), with your stack over time and a buying guide; if you sell options, covered calls on the bitcoin you hold in shares and what they have paid. With the Crystal Ball on, the tab holds its cycle chart too and puts your sats at its next top. It reads the figures iShares, Strategy and Twenty One publish, and CoinGecko\u2019s public list of companies that hold bitcoin.' }),
        featSwitch(!!m.bitcoin_on, 'Show the Bitcoin tab', '/api/bitcoin-on', () => { ST.btc = null; })));
  }
  function congressCard(m) {
    return card('Congress trades',
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'The stock trades members of Congress report, from Capitol Trades (or the House and Senate filings when it fails). Stock analysis lists what they bought lately and the trades of members you follow, each stock shows who traded it, and their buying counts in its grade and shows on the Doom dashboard. Off, Basis stops downloading them and grades on insiders\u2019 buying alone.' }),
        featSwitch(m.congress_on !== false, 'Congress trades', '/api/congress-on', () => { ST.dip = null; })));
  }
  // pages anyone can take out of the menu (server.py MENU_PAGES); the rest have a switch of their own or are core
  const MENU_OPT = [['advice', 'Basis Advising'], ['market', 'Market'], ['briefing', 'Briefing'], ['tax', 'Taxes'], ['assets', 'Assets dashboard'],
    ['doom', 'Doom dashboard'], ['euphoria', 'Euphoria dashboard'], ['stock', 'Stock analysis'], ['week', 'Weekly review']];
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
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'Turn this on if you sell covered calls on lots of 100 shares or cash-secured puts with your cash. The Options page then adds a menu of contracts to sell each week and wheel trades (what shares a put assigned to you really made, start to finish), the Monday menu alert starts, and the premium you collect joins your income projection.' }), sellSwitch(m)));
  }
  // one labeled number in a strip of four
  const mcell = (label, value, cls, note) => h('div', {}, h('span', { text: label }), h('b', { class: cls || '', text: value }), note ? h('em', { text: note }) : null);
  // a list that shows its first rows until opened
  function moreList(rows, n, make, what) {
    const box = h('div', {});
    const show = (all) => fill(box, make(all ? rows : rows.slice(0, n)), rows.length > n
      ? h('button', { class: 'btn small morerows', text: all ? 'Show fewer' : `Show all ${rows.length} ${what}`, onclick: () => show(!all) }) : null);
    show(false);
    return box;
  }
  const fsub = (t) => h('div', { class: 'faint', style: 'font-size:12px', text: t });
  function openList(rows) {
    if (!rows.length) return h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'Nothing open right now.' });
    const decays = [];
    const list = h('div', { class: 'rows olist' }, rows.map((o) => {
      const row = h('div', { class: 'row' },
        h('div', { class: 'l' }, h('div', { class: 'sym', text: `${o.underlying} ${o.strike} ${o.right === 'C' ? 'call' : 'put'}` }),
          fsub(`${shortDate(o.expiry)}, ${o.qty < 0 ? 'sold' : 'bought'} ${qty(Math.abs(o.qty))} for ${money(Math.abs(o.cost), 0)}`)),
        h('div', { class: 'r' }, h('div', { class: o.quoted ? tone(o.pnl) : 'faint', text: o.quoted ? smoney(o.pnl, 0) : 'no quote' }),
          fsub(o.underlying_price ? `strike ${spct(o.strike / o.underlying_price - 1, 1)} from price` : '')));
      if (o.qty >= 0) return row;
      const bar = h('div', { class: 'tdecay' }), chart = h('div', { class: 'tchart' });
      chart.hidden = true;
      decays.push({ o, bar, chart });
      return h('div', { class: 'orow' }, row, bar, chart);
    }));
    if (decays.length) getTheta().then((d) => {
      for (const { o, bar, chart } of decays) {
        const t = (d.rows || []).find((x) => x.key === o.key && x.account_id === o.account_id);
        if (!t) continue;
        const btn = h('button', { type: 'button', class: 'tbtn', 'aria-expanded': 'false', title: 'Show its time value from the sale to expiry' },
          decayMeter(t.harvested), h('span', { text: decayText(t) }));
        btn.addEventListener('click', () => {
          chart.hidden = !chart.hidden;
          btn.setAttribute('aria-expanded', String(!chart.hidden));
          if (!chart.hidden && !chart.firstChild) thetaChart(chart, t, null, 180);
        });
        fill(bar, btn);
      }
    });
    return list;
  }

  // ---- the weekly premium goal (fin/goal.py): sell at least as much premium each week as the margin loan costs, on
  // each holding's rhythm of covered calls
  const WEEKDAY = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  const dayOf = (iso) => WEEKDAY[new Date(iso + 'T12:00:00').getDay()];
  function goalMeter(g, pace) {
    const top = Math.max(g.goal, pace || 0, g.so_far, 1e-9);
    const got = h('i', { class: 'got' }), more = h('i', { class: 'more' }), mark = h('b');
    got.style.width = Math.max(Math.min(g.so_far / top, 1), 0) * 100 + '%';
    more.style.width = Math.max(Math.min(((pace || 0) - g.so_far) / top, 1), 0) * 100 + '%';
    mark.style.left = (g.goal / top) * 100 + '%';
    return h('div', { class: 'gmeter', 'aria-hidden': 'true' }, h('div', { class: 'gtrack' }, got, more), g.goal ? mark : null);
  }
  function goalWhy(g) {
    const rate = isNum(g.rate) ? ` at ${pct(g.rate, 2)} a year` : '';
    if (g.source === 'set') return `You set this goal. Your margin loan costs about ${money(g.loan_week, 2)} a week${rate}.`;
    if (g.source === 'charges') return `Your last three months of margin interest charges averaged ${money(g.charges_week, 2)} a week, more than today’s loan costs (${money(g.loan_week, 2)} a week${rate}).`;
    if (g.source === 'loan') return `Your margin loan costs about ${money(g.loan_week, 2)} a week${rate}: sell at least that much premium and the options pay the interest. Your last three months of charges averaged ${money(g.charges_week, 2)} a week${g.charges_week < g.loan_week * 0.9 ? '; the loan is bigger now' : ''}.`;
    return 'No margin loan, so no goal from interest. Set one of your own below.';
  }
  // the goal, the week so far, the pace at today's prices (Options page) and the weeks before
  function goalCard(m, withPlan) {
    const g = m.premium_goal;
    if (!g) return null;
    const box = h('div', { class: 'card goalc' });
    const draw = (pl) => {
      if (!box.isConnected && box.firstChild) return;
      pl = pl && pl.week === g.week ? pl : null;
      const met = g.goal > 0 && g.so_far >= g.goal;
      const more = pl ? pl.today_credit + pl.rest : 0;
      const when = pl && pl.is_today ? 'today’s calls' : pl ? `${dayOf(pl.day)}’s calls` : '';
      const pace = !pl || met ? null : more > 0.5
        ? `At today’s prices, ${when}${pl.rest > 0.5 ? ' and the rest of the week’s' : ''} bring about ${money(more, 0)} more: ${money(pl.pace, 0)} by Friday, ${pl.on_pace ? 'over the goal' : `${money(g.goal - pl.pace, 0)} short of it`}.`
        : 'Nothing left on your rhythm this week: the menu’s puts or a later call can close the gap.';
      const weeks = g.weeks || [], chartBox = h('div', { class: 'chart' });
      const form = h('div', { class: 'gform' });
      form.hidden = true;
      const input = h('input', { type: 'number', min: '0', step: '1', placeholder: g.loan_week ? String(Math.round(g.loan_week)) : '50', 'aria-label': 'Weekly goal in dollars', style: 'width:110px' });
      const save = async (v) => { try { await api('/api/option-rules', { json: { weekly_goal: v } }); ST.menu = null; await load(true); render(); } catch (er) { alert(er.message); } };
      fill(form, h('span', { text: '$' }), input, h('button', { class: 'btn small', text: 'Save', onclick: () => save(input.value) }),
        g.source === 'set' ? h('button', { class: 'btn small', text: 'Back to what the loan costs', onclick: () => save(null) }) : null);
      fill(box, ht(g.goal ? 'Premium goal this week' : 'Premium this week', 'Premium goal'),
        h('div', { class: 'gbig' }, h('b', { class: 'mono', text: money(g.so_far, 0) }), g.goal ? h('span', { text: ` of ${money(g.goal, 0)}` }) : null,
          g.goal ? h('span', { class: 'tag ' + (met ? 'good' : ''), text: met ? 'Met' : `${money(g.left, 0)} left` }) : null),
        g.goal ? goalMeter(g, pl && !met ? pl.pace : null) : null,
        g.goal && pl && !met && more > 0.5 ? h('div', { class: 'gkey' }, h('span', {}, h('i', { class: 'got' }), 'Sold this week'), h('span', {}, h('i', { class: 'more' }), 'Still to sell, at today’s prices'), h('span', {}, h('b'), 'Goal')) : null,
        pace ? h('p', { class: 'gline', text: pace }) : met ? h('p', { class: 'gline', text: 'Met: everything you sell from here this week is over the interest.' }) : null,
        h('p', { class: 'dim gwhy', text: goalWhy(g) }),
        g.goal && g.of ? h('p', { class: 'dim gwhy', text: `Over it ${g.hit} of the last ${g.of} weeks, ${money(g.avg_week, 0)} in an average week. Premium is what selling calls and puts brought in, less what buying any back cost, Monday to Sunday.` }) : null,
        g.goal ? h('div', { class: 'legend', style: 'margin:14px 0 0' }, h('span', {}, mkKey('var(--up)', true), 'Over the goal'), h('span', {}, mkKey('var(--s-blue)', true), 'Under it'),
          h('span', {}, mkKey('rgba(57,135,229,0.45)', true), 'This week so far'), h('span', {}, h('i', { class: 'dash' }), 'Goal')) : null,
        chartBox,
        h('div', { class: 'gfoot' }, h('button', { class: 'linkbtn', text: g.source === 'set' ? 'Change your goal' : 'Set your own goal', onclick: () => { form.hidden = !form.hidden; if (!form.hidden) input.focus(); } }),
          withPlan ? null : h('a', { href: '/options', text: 'Calls due today' })), form);
      requestAnimationFrame(() => barChart(chartBox, { labels: weeks.map((w) => shortDate(w.monday).replace(/\/\d+$/, '')), values: weeks.map((w) => w.premium),
        colorFn: (v, i) => (v < 0 ? 'var(--down)' : g.goal && v >= g.goal ? (i === weeks.length - 1 ? 'var(--bar-up)' : 'var(--up)') : i === weeks.length - 1 ? 'rgba(57,135,229,0.45)' : 'var(--s-blue)'),
        name: 'Premium', fmt: smoney, toneTip: true, height: 170, line: g.goal ? { value: g.goal } : null, label: 'Premium by week',
        tipTitle: (i) => `Week of ${shortDate(weeks[i].monday)}${i === weeks.length - 1 ? ' (so far)' : ''}`,
        extraTip: (i) => [{ label: 'Calls', value: smoney(weeks[i].calls, 0) }, { label: 'Puts', value: smoney(weeks[i].puts, 0) }, ...(weeks[i].bought ? [{ label: 'Bought back', value: money(weeks[i].bought, 0) }] : [])] }));
    };
    draw(ST.menu && ST.menu.plan);
    if (withPlan) getMenu().then((mn) => { if (box.isConnected && mn && mn.plan) draw(mn.plan); });
    return box;
  }
  const strikeTxt = (v) => price(v, Number.isInteger(v) ? 0 : 2);
  // how the night's orders did at the open (fin/goal.py check and record)
  function openRecord(rec) {
    if (!rec || !rec.mornings) return null;
    const rows = (rec.last || []).map((r) => h('div', { class: 'kv' }, h('span', { text: `${shortDate(r.day)} ${r.symbol}: est. ${price(r.s, 2)}, opened ${price(r.s_open, 2)}` }),
      h('span', { text: r.orders.map((o) => `${strikeTxt(o.strike)} ${o.filled == null ? 'no quote' : `${o.filled ? '\u2713' : '\u2717'} bid ${price(o.open_bid, 2)}`}`).join(', ') })));
    return h('details', { class: 'orec' }, h('summary', { text: `How these have done: the bid reached ${rec.filled} of ${rec.orders} limits just after the open, over ${rec.mornings} morning${rec.mornings === 1 ? '' : 's'}${isNum(rec.miss) ? `; the open came in ${pct(rec.miss, 1)} from the estimate on average` : ''}` }), ...rows);
  }
  // what to sell today on each holding's rhythm, with the strike and about what it pays
  function dueCard() {
    const body = h('div', {}, h('div', { class: 'loading', text: 'Reading option chains (a few seconds)' }));
    const title = ht('Calls due today', 'Calls due today');
    const c = h('div', { class: 'card' }, title, body);
    getMenu().then((mn) => {
      const pl = mn && mn.plan;
      if (!c.isConnected) return;
      if (!pl) { fill(body, h('p', { class: 'dim', style: 'margin:0', text: (mn && mn.error) || 'Not available.' })); return; }
      const night = pl.due.some((x) => x.open);
      if (night) title.firstChild.textContent = `Orders for ${dayOf(pl.day)}’s open`;
      else if (!pl.is_today) title.firstChild.textContent = `Calls due ${dayOf(pl.day)}`;
      const moved = (x) => (x.moved_from ? `Nothing expiring ${dayOf(x.moved_from)} pays enough${x.above_cost ? ' at or over your cost' : ''}, so this is ${dayOf(x.expiry)}\u2019s; the shares stay covered until then. ` : '');
      const row = (x) => {
        const pk = x.pick, n = x.contracts;
        const left = h('div', { class: 'l' }, h('div', { class: 'sym', text: x.symbol }),
          fsub(`${qty(n)} call${n === 1 ? '' : 's'}, expiring ${x.same_day ? (pl.is_today ? 'today' : 'that afternoon') : `${dayOf(x.expiry)} ${shortDate(x.expiry)}`}`));
        if (!pk) return h('div', { class: 'row' }, left, h('div', { class: 'r' }, h('div', { class: 'faint', style: 'font-size:13px;max-width:240px', text: x.skip || 'Nothing worth selling' })));
        if (x.ladder) return h('div', { class: 'orow' }, h('div', { class: 'row' }, left,       // a bitcoin fund: the Bitcoin tab's ladder
          h('div', { class: 'r' }, h('div', { class: 'mono', text: x.ladder.map((l) => `${l.n > 1 ? `${qty(l.n)}x ` : ''}${strikeTxt(l.strike)}`).join(', ') }),
            fsub(`about ${money(x.credit, 0)} for all ${qty(n)}`))),
          h('p', { class: 'faint duenote', text: 'A ladder of strikes, safest first, the same as on the Bitcoin tab.' }));
        if (x.open) {                                         // the market is closed: limit orders to leave for the open
          const o = x.open;
          return h('div', { class: 'orow' }, h('div', { class: 'row' }, left,
            h('div', { class: 'r' }, h('div', { class: 'mono', text: `about ${money(o.credit, 0)}` }), fsub(`at least ${money(o.floor_credit, 0)} if they fill`))),
            h('div', { class: 'olegs' }, o.orders.map((y) => h('div', { class: 'oleg' },
              h('span', { class: 'mono', text: `${qty(y.n)} \u00d7 ${strikeTxt(y.strike)} call` }), h('b', { class: 'mono', text: `limit ${price(y.limit, 2)}` }),
              h('span', { class: 'faint', text: `about ${price(y.fair, 2)} at a flat open; ${pct(y.called, 0)} chance of being called` })))),
            h('p', { class: 'faint duenote', text: `${moved(x)}Fills if ${x.symbol} opens at ${price(o.s_low, 2)} or higher${o.btc_low ? ` (bitcoin ${price(o.btc_low, 0)})` : ''}, about ${Math.round(o.fill * 3)} times in 3 on price alone; it\u2019s about ${price(o.s, 2)} now. Opening higher, they fill at the market price, above the limit. Volatility ${pct(o.iv, 0)} a year, from ${o.iv_from === 'last trades' ? 'the contract\u2019s last trades' : 'its recent daily moves'}.` }));
        }
        return h('div', { class: 'orow' }, h('div', { class: 'row' }, left,
          h('div', { class: 'r' }, h('div', { class: 'mono', text: `${strikeTxt(pk.strike)} strike` }),
            fsub(`about ${price(pk.premium, 2)} a share${x.credit ? `, ${money(x.credit, 0)}` : ''}`))),
          h('p', { class: 'faint duenote', text: moved(x) + [
            isNum(pk.delta) ? `About a ${pct(pk.delta, 0)} chance of being called` : '',
            x.from_menu ? 'from this week’s menu' : '',
            pk.kind === 'estimate' ? 'estimated until the market opens' : isNum(pk.bid) ? `bid ${price(pk.bid, 2)}, ask ${price(pk.ask, 2)}` : '',
            pk.short_of_goal && isNum(x.need) ? `the goal needs about ${price(x.need, 2)} a share here, which takes a strike more likely to be called` : ''].filter(Boolean).join('; ') + '.' }));
      };
      const next = (pl.rhythm || []).filter((r) => r.next && r.next.pick).slice(0, 3);
      fill(body, pl.due.length ? h('div', { class: 'rows olist' }, pl.due.map(row))
        : h('p', { class: 'dim', style: 'margin:0', text: 'Nothing due on your rhythm right now.' + (next.length ? ` Next: ${next.map((r) => `${r.symbol} ${dayOf(r.next.day)}`).join(', ')}.` : '') }),
        pl.due.length && pl.today_credit ? h('div', { class: 'kv', style: 'margin-top:10px' }, h('span', { text: night ? 'All of them, at a flat open' : 'All of them' }), h('b', { class: 'mono', text: `about ${money(pl.today_credit, 0)}` })) : null,
        h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: night
          ? 'Sell to open, limit, good for the day. Place them tonight: brokers like Robinhood hold an order placed after hours until the market opens at 9:30 Eastern. Each limit is what the call is worth if the stock opens a little under the estimate, so it fills unless the open is worse; the numbers update through the night, closest to the open is best. An alert sends them the night before each market day (Phone alerts).'
          : `${pl.live ? 'At live quotes.' : 'The market is closed: prices are estimates until it opens.'} Each strike is the highest that pays your weekly target for the time it is open and its share of the goal, with under a 30% chance of being called. An alert lists them at 9:45 each trading morning (Phone alerts).` }),
        openRecord(pl.record));
    });
    return c;
  }
  // each holding's covered call rhythm this week, with the days a call was sold
  function rhythmCard() {
    const body = h('div', {}, h('div', { class: 'loading', text: 'Loading' }));
    const c = h('section', { class: 'block' }, h('div', { class: 'card' }, ht('Your call rhythm this week', 'Call rhythm'), body));
    getMenu().then((mn) => {
      const pl = mn && mn.plan;
      if (!c.isConnected) return;
      if (!pl || !(pl.rhythm || []).length) { c.remove(); return; }
      const days = pl.rhythm[0].days;
      const cell = (d) => {
        if (!d.trading) return h('span', { class: 'faint', text: 'closed' });
        if (!d.sell) return d.sold ? h('span', { class: 'rday done', text: '✓ sold' }) : '';
        return h('span', { class: 'rday' + (d.sold ? ' done' : '') }, d.sold ? '✓ ' : '', d.sell === d.day ? 'same day' : `for ${dayOf(d.sell).slice(0, 3)}`);
      };
      fill(body, table([
        { label: 'Holding', get: (r) => h('span', { class: 'sym', text: r.symbol }) },
        { label: 'Calls', r: true, sort: (r) => r.lots, get: (r) => qty(r.lots) },
        { label: 'Rhythm', m: true, get: (r) => r.text },
        ...days.map((d, i) => ({ label: dayOf(d.day).slice(0, 3), cls: () => (d.day === pl.day ? 'rtoday' : ''), get: (r) => cell(r.days[i]) }))], pl.rhythm, { sort: false }),
        h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: 'A holding with only Friday weeklies sells on Monday for that week. One with more expiries sells whenever its call is gone, at the nearest expiry: a fund with calls every weekday sells each morning for that afternoon, and a stock with Monday, Wednesday and Friday expiries sells Monday for that afternoon, Tuesday for Wednesday and Thursday for Friday. Same-day calls stop at 1:30 PM Eastern. A check is a day you sold one.' }));
    });
    return c;
  }

  function options(page, m) {
    const sell = !!m.sells_options, o = m.options || {}, k = o.kinds || {}, n = (x) => (x && x.n) || 0;
    const open = (o.open || []).filter((x) => x.status === 'open');
    const openPnl = open.reduce((a, x) => a + (x.quoted && isNum(x.pnl) ? x.pnl : 0), 0);
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Options', helpIcon(sell ? 'Options' : 'Options, selling off')),
        h('p', { class: 'sub', text: sell ? 'What to sell this week, what you have open, what assigned shares really made, and every contract you have closed.' : 'Every option contract in your accounts: what is open now and every one you have closed.' })),
      sell ? h('button', { class: 'btn', text: 'Refresh chains', onclick: async (e) => { e.target.disabled = true; e.target.textContent = 'Fetching'; ST.menu = await api('/api/options?refresh=1').catch((er) => ({ error: er.message })); render(); } }) : null),
      ...[optionTabs(m, 'options')].filter(Boolean));
    if (!sell && !o.count && !open.length) {
      page.append(h('section', { class: 'block' }, card('Nothing here yet', h('p', { class: 'dim', style: 'margin:0', text: 'Option contracts you buy or sell show up here once your broker reports them: the ones open now at live quotes, and every one you close.' }))));
      return;
    }
    const openTile = tile('Open contracts', open.length ? smoney(openPnl, 0) : 'None', open.length ? tone(openPnl) : '', open.length ? `${open.length} open, at today’s quotes` : 'nothing open right now');
    const rec = optRecordParts(m);
    if (!sell) {
      const cut = new Date(); cut.setMonth(cut.getMonth() - 11);
      const yr = (o.by_month || []).filter((r) => r.month >= cut.toISOString().slice(0, 7)).reduce((a, r) => a + r.pnl, 0);
      page.append(h('div', { class: 'grid g4' }, openTile,
        tile('All closed contracts', smoney(o.realized, 0), tone(o.realized), `${qty(o.count)} closed, ${pct(o.win_rate, 0)} at a profit`),
        tile('Last 12 months', smoney(yr, 0), tone(yr), 'closed in that time'),
        tile('Bought options', smoney(o.long_pnl, 0), tone(o.long_pnl), `${qty(n(k.bought))} contracts bought and closed`)));
      page.append(h('div', { class: 'odash split' }, h('div', { class: 'col' }, rec ? rec.chart : card('Closed contracts by month', h('p', { class: 'dim', style: 'margin:0', text: 'None closed yet.' })), rec ? rec.byStock : null),
        h('div', { class: 'col' }, card('Open contracts', openList(open)), rec ? rec.kind : null, rec ? rec.ended : null)));
      return;
    }
    const wt = tile('Wheel trades, all in', '...', '', 'closed and open together');
    const pg = m.premium_goal;
    if (pg) page.append(h('div', { class: 'odash split' }, goalCard(m, true), dueCard()), rhythmCard());
    const mo = (o.by_month || []).find((r) => r.month === m.today.slice(0, 7));
    page.append(h('div', { class: 'grid g4' },
      tile('Premium, last 12 months', smoney(o.short_ttm, 0), tone(o.short_ttm), `${qty(o.short_ttm_n)} contracts sold, kept after buy-backs`),
      pg && isNum(pg.avg_week) ? tile('An average week', smoney(pg.avg_week, 0), tone(pg.avg_week), `the last ${pg.of} weeks, sold less bought back`)
        : tile('This month', smoney(mo ? mo.sold : 0, 0), tone(mo ? mo.sold : 0), 'kept on contracts closed'),
      wt, openTile));
    if (pg) page.lastChild.classList.add('block');
    const bbSec = h('section', { class: 'block' });
    bbSec.hidden = true;
    page.append(bbSec);
    const menuBox = h('div', {}, h('div', { class: 'loading', text: 'Reading option chains (a few seconds)' }));
    const skipBox = h('div', {}, h('div', { class: 'loading', text: 'Loading' }));
    page.append(h('div', { class: 'odash split' }, h('div', { class: 'card' }, ht('This week’s menu', 'Options menu'), menuBox),
      h('div', { class: 'col' }, card('Open contracts', openList(open)), card('Skip this week', skipBox))));
    const wheelBox = h('div', {}, h('div', { class: 'loading', text: 'Putting each trade together' }));
    page.append(h('section', { class: 'block' }, card('Wheel trades', wheelBox)));
    if (rec) page.append(h('div', { class: 'odash split' }, h('div', { class: 'col' }, rec.chart, rec.byStock), h('div', { class: 'col' }, rec.ended, rec.kind)));
    const again = () => { ST.menu = null; fillMenu(menuBox, skipBox); fillBuyback(bbSec, again); };
    fillMenu(menuBox, skipBox);
    fillBuyback(bbSec, again);
    fillWheel(wheelBox, wt, m);
  }

  // A tab with subpages shows them as links under its title; the sidebar keeps one entry for the tab (TAB_OF).
  function subtabs(items, cur) {
    return h('nav', { class: 'subtabs', 'aria-label': 'Pages in this tab' }, items.map(([href, text, key]) =>
      h('a', { href, class: key === cur ? 'on' : null, 'aria-current': key === cur ? 'page' : null, text })));
  }
  // Options: selling (the menu, open contracts, wheel trades, the record) and trading (Bollinger band setups, once on)
  const optionTabs = (m, cur) => (m.trades_options || cur === 'trade'
    ? subtabs([['/options', m.sells_options ? 'Selling' : 'Your contracts', 'options'], ['/trade', 'Trading', 'trade']], cur) : null);

  // one fetch of the menu for everything on the page that waits on it
  function getMenu() {
    if (ST.menu) return Promise.resolve(ST.menu);
    if (!ST.menuP) {
      const gen = ST.menuGen;
      ST.menuP = api('/api/options').catch((e) => ({ error: e.message })).then((d) => { if (gen === ST.menuGen) { ST.menu = d; ST.menuP = null; } return d; });
    }
    return ST.menuP;
  }
  // a buy-back answer changes the menu: a fetch already under way is not kept
  const menuChanged = () => { ST.menu = null; ST.menuP = null; ST.menuGen = (ST.menuGen || 0) + 1; };

  async function fillMenu(box, skipBox) {
    const mn = await getMenu();
    if (!box.isConnected) return;
    if (mn.error) { fill(box, h('div', { class: 'alert bad', text: mn.error })); fill(skipBox, h('p', { class: 'dim', style: 'margin:0', text: 'Not available.' })); return; }
    const cu = mn.cushion;
    const kindTag = (r) => h('span', { class: 'tag ' + (r.premium_kind === 'quote' ? '' : 'est'), text: r.premium_kind });
    const free = (mn.cash || []).filter((a) => a.free >= 1);
    const cols = [
      { label: 'Stock', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub((r.right === 'C' ? 'call' : 'put') + (r.contracts > 1 ? ` x${r.contracts}` : '') + `, ${shortDate(r.expiry)}` + (r.account && free.length > 1 ? `, ${r.account}` : ''))) },
      { label: 'Strike', r: true, get: (r) => h('div', {}, h('div', { text: price(r.strike) }), fsub(`${spct(r.distance, 1)} from price`)) },
      { label: 'Premium', r: true, get: (r) => h('div', {}, h('div', { text: price(r.premium) }), kindTag(r)) },
      { label: 'Per week', r: true, get: (r) => h('div', {}, h('div', { text: pct(r.week, 2) }), fsub(`${money(r.credit, 0)} on ${money(r.collateral * r.contracts, 0)}`)) },
      { label: 'Delta', r: true, m: true, get: (r) => (isNum(r.delta) ? r.delta.toFixed(2) : '-') },
      { label: 'Why', cls: () => 'why', sort: false, get: (r) => r.reason }];
    const group = (title, hint, rows, tbl) => [h('div', { class: 'osub' }, h('h3', { text: title }), h('em', { text: hint })),
      rows.length ? h('div', { class: 'opt-table' }, tbl || table(cols, rows)) : h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'Nothing passes your rules this week.' })];
    const longs = mn.long || [], longCalls = longs.filter((x) => x.strategy === 'call'), collars = longs.filter((x) => x.strategy === 'collar');
    fill(box,
      h('div', { class: 'mstrip' },
        mcell('Expiry', shortDate(mn.expiry), '', MARKET_STATE[mn.market] || mn.market),
        mcell('Target', `${mn.target[0]}-${mn.target[1]}% a week`, '', 'premium on the money held'),
        ...((ST.model || {}).margin_on ? [mcell('Margin cushion', cu ? money(cu.excess, 0) : '-', cu ? tone(cu.excess) : '', cu ? 'equity minus maintenance' : ''),
          mcell(cu && cu.symbol ? `If ${cu.symbol} moves 10%` : 'A 10% move', cu && isNum(cu.ten_pct) ? money(cu.ten_pct, 0) : '-', '', 'change in the cushion')] : [])),
      mn.cash ? h('p', { class: 'faint ocash', text: free.length
        ? `Room to secure puts: ${free.map((a) => `${money(a.free, 0)} in ${a.name}`).join(', ')}. Each put is sized to one account.`
        : 'No account has room to secure a put this week, so there are none.' }, helpIcon('Cash for puts')) : null,
      ...mn.notes.map((x) => h('div', { class: 'alert', style: 'margin:12px 0 0' }, icon(WARN_ICON), h('div', { text: x }))),
      ...group('Covered calls', 'a safe strike at or above your cost, and one near 0.28 delta', mn.calls),
      ...group('Cash-secured puts at support', 'at or under a swing low or the 50 or 200-day average', mn.puts),
      ...(mn.bands ? [h('div', { class: 'osub' }, h('h3', {}, 'Bollinger band picks', helpIcon('Bollinger band picks')), h('em', { text: 'closer strikes, more risk: a call above the upper band, a put below the lower one' })),
        mn.bands.length ? h('div', { class: 'opt-table' }, table(cols, mn.bands)) : h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'Nothing on the menu is outside its bands right now.' })] : []),
      ...(longCalls.length ? group('30-45 day calls', 'instead of weeklies, on your biggest holdings', longCalls) : []),
      ...(collars.length ? group('Hedge a big holding (collar)', 'sell a call, buy a put: a floor and a cap', collars, table([
        { label: 'Stock', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(shortDate(r.expiry))) },
        { label: 'Sell call', r: true, get: (r) => `${price(r.call_strike)} @ ${price(r.call_premium)}` },
        { label: 'Buy put', r: true, get: (r) => `${price(r.put_strike)} @ ${price(r.put_premium)}` },
        { label: 'Net', r: true, cls: (r) => tone(r.credit), get: (r) => smoney(r.credit, 0) },
        { label: 'Why', cls: () => 'why', sort: false, get: (r) => r.reason }], collars)) : []),
      h('p', { class: 'note', style: 'margin-top:14px', text: `Built ${new Date(mn.generated).toLocaleString()}. "quote" is the bid/ask middle, "bid" is the bid when the spread is too wide to count on the middle, "estimate" is Black-Scholes from the volatility near the money (when the market is closed), "last" is the last trade. A contract nobody bids on is left out. Check your broker's mid before selling.` }));
    fill(skipBox, mn.skips.length ? moreList(mn.skips, 6, (rows) => h('div', { class: 'rows' }, rows.map((x) => h('div', { class: 'row skiprow' },
      h('div', { class: 'l' }, h('div', {}, h('b', { class: 'sym', text: x.symbol }), h('span', { class: 'faint', text: ` ${x.side}` })), fsub(x.reason))))), 'skips')
      : h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'Nothing skipped this week.' }));
  }

  async function fillWheel(box, wt, m) {
    if (!ST.wheel || ST.wheelFor !== m.as_of) { ST.wheel = await api('/api/wheel').catch((e) => ({ error: e.message })); ST.wheelFor = m.as_of; }
    const w = ST.wheel;
    if (!box.isConnected) return;
    const val = wt.querySelector('.val'), small = wt.querySelector('.small');
    if (w.error) { fill(box, h('div', { class: 'alert bad', text: w.error })); val.textContent = '-'; return; }
    const c = w.closed, o = w.open, all = w.trades || [];
    const net = c.net + o.net;
    val.textContent = all.length ? smoney(net, 0) : 'None'; val.className = 'val ' + (all.length ? tone(net) : '');
    small.textContent = all.length ? `closed ${smoney(c.net, 0)}, open ${smoney(o.net, 0)}` : 'no put has assigned shares yet';
    if (!all.length) { fill(box, h('p', { class: 'dim', style: 'margin:0', text: 'No put has assigned you shares yet, and no block of 100 shares was bought to sell calls on. When one is, it shows up here as one trade, start to finish.' })); return; }
    const prem = c.options + o.options, shr = c.shares + o.shares;
    const multi = new Set(all.map((t) => t.account)).size > 1;
    // the headings sort the trades like a table: once for highest first (newest, A to Z), again for lowest, then back
    const WCOLS = [['Stock', (t) => t.symbol, ''], ['When', (t) => t.start, ''], ['Shares in', (t) => t.shares_in, 'r hide-m'],
      ['Premium', (t) => t.options, 'r hide-m'], ['Shares', (t) => t.shares, 'r hide-m'], ['Net', (t) => t.net, 'r']];
    const list = h('div');
    const head = () => h('div', { class: 'wth' }, WCOLS.map(([label, , cls], k) => {
      const s = ST.wsort, dir = s && s[0] === k ? s[1] : 0;
      const go = () => {
        const first = k === 0 ? 1 : -1, cur = ST.wsort;
        ST.wsort = !cur || cur[0] !== k ? [k, first, first] : cur[1] === cur[2] ? [k, -first, first] : null;
        draw();
        const again = list.querySelector(`.wth [data-k="${k}"]`);
        if (again) again.focus({ preventScroll: true });
      };
      return h('span', { class: `wsort ${cls}${dir ? ' on' : ''}`, role: 'button', tabindex: '0', 'data-k': k, text: label + (dir ? (dir < 0 ? ' \u2193' : ' \u2191') : ''),
        onclick: go, onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } } });
    }), h('span'));
    const draw = () => {
      const s = ST.wsort, col = s && WCOLS[s[0]];
      const rows = col ? [...all].sort((a, b) => sortCmp(sortVal(col[1](a)), sortVal(col[1](b)), s[1])) : all;
      fill(list, moreList(rows, all.filter((t) => !t.end).length + 5, (rs) => h('div', { class: 'wtl' }, head(), rs.map((t) => wheelRow(t, multi))), 'trades'));
    };
    draw();
    fill(box,
      h('p', { class: 'dim wintro', text: 'A broker books an assigned put’s premium as profit and shows the shares on their own. Each row here is one whole trade, from the put that handed you the shares to their sale, with the calls sold on them in between. Open trades count the shares at today’s price. Click a trade for every step.' }),
      h('div', { class: 'mstrip' },
        mcell('Closed trades', smoney(c.net, 0), tone(c.net), c.n ? `${c.n} done, ${c.won} made money` : 'none finished yet'),
        mcell('Open trades, so far', smoney(o.net, 0), tone(o.net), o.n ? `${o.n} open, shares worth ${money(o.value, 0)}` : 'none open'),
        mcell('Premium in them', smoney(prem, 0), tone(prem), 'what the contracts alone show'),
        mcell('What the shares did', smoney(shr, 0), tone(shr), w.under > 0 ? `${money(w.under, 0)} under water when assigned` : 'bought at or under the market')),
      list);
  }
  // ---- covered calls (fin/buyback.py): before expiry, a call in the money asks whether to keep the shares (keep pitches
  // rolls from the menu); after, a call-away asks whether to get them back (yes pitches puts each week until they are)
  const bbVs = (px, strike) => (isNum(px) && strike ? px / strike - 1 : null);
  const bbVsText = (v, ref) => (!isNum(v) ? '' : Math.abs(v) < 0.0005 ? `right at ${price(ref)}` : `${pct(Math.abs(v), 1)} ${v < 0 ? 'under' : 'over'} ${price(ref)}`);
  const bbStrikes = (e) => (e.strikes && e.strikes.length > 1 ? `${price(e.strikes[0])} to ${price(e.strikes[e.strikes.length - 1])}` : price(e.strike));
  const bbWhen = (days) => (days <= 0 ? 'today' : days === 1 ? 'tomorrow' : `in ${days} days`);
  async function bbPost(body) { const r = await api('/api/buyback', { json: body }); menuChanged(); return r; }
  // the wash sale line under a call-away taken at a loss, with its (?)
  const bbWash = (x, done) => (x.loss && x.wash_until && (ST.model || {}).country !== 'other' ? h('p', { class: 'bbwash' },
    done ? (x.washed ? `The ${money(x.loss, 0)} loss became a ${washWord()}: it moves into the new shares’ cost.` : `Back after the ${washWord()} window: the ${money(x.loss, 0)} loss counts this year.`)
      : `Sold at a ${money(x.loss, 0)} loss. Shares back by ${shortDate(x.wash_until)} make it a ${washWord()}.`, helpIcon(washWord() === 'wash sale' ? 'Wash sale' : 'Superficial loss')) : null);
  // the strike setting: under the price they went for, any strike, or up to a price
  function bbModes(plan, changed) {
    const cap = h('input', { type: 'number', step: '0.5', min: '0', inputmode: 'decimal', value: plan.mode === 'max' && plan.max ? plan.max : '', placeholder: plan.strike, 'aria-label': `Highest strike for ${plan.symbol} puts` });
    const msg = h('span', { class: 'faint bbmsg' });
    const set = async (mode) => {
      if (mode === 'max' && !(+cap.value > 0)) { cap.focus(); msg.textContent = 'Type the highest strike, then press Enter.'; return; }
      msg.textContent = 'Saving';
      try { const r = await bbPost({ action: 'mode', symbol: plan.symbol, mode, max: cap.value }); Object.assign(plan, r.plan || { mode }); msg.textContent = ''; draw(); if (changed) changed(); }
      catch (er) { msg.textContent = er.message; }
    };
    const box = h('div', { class: 'chips bbmode', role: 'group', 'aria-label': `Strikes for ${plan.symbol} puts` });
    cap.addEventListener('change', () => set('max'));
    cap.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); set('max'); } });
    const draw = () => fill(box,
      h('button', { type: 'button', class: 'chip' + (plan.mode === 'below' ? ' on' : ''), 'aria-pressed': String(plan.mode === 'below'), text: `Under ${price(plan.strike)}`, title: 'Strikes at or under the price the shares went for', onclick: () => set('below') }),
      h('button', { type: 'button', class: 'chip' + (plan.mode === 'any' ? ' on' : ''), 'aria-pressed': String(plan.mode === 'any'), text: 'Any strike', title: 'Back in no matter what: up to today’s price', onclick: () => set('any') }),
      h('label', { class: 'chip bbmax' + (plan.mode === 'max' ? ' on' : ''), title: 'Strikes up to a price you set' }, 'Up to $', cap), msg);
    draw();
    return box;
  }
  // roll choices for one call, as rows (compact in the pop-up, a table on the page)
  const ROLL_KIND = { up: 'Up and out', same: 'Same strike, later', over: 'Over today’s price' };
  const rollNet = (c) => (c.net >= 0 ? `${money(c.net, 0)} credit` : `${money(-c.net, 0)} debit`);
  function rollTable(r) {
    if (!r || !r.choices || !r.choices.length) return null;
    return h('div', { class: 'opt-table' }, table([
      { label: 'Roll to', get: (c) => h('div', {}, h('span', { class: 'sym', text: `${price(c.strike)} call` }), fsub(`${shortDate(c.expiry)}, ${ROLL_KIND[c.kind]}`)) },
      { label: 'Net', r: true, cls: (c) => tone(c.net), get: (c) => h('div', {}, h('div', { text: rollNet(c) }), fsub(`${price(Math.abs(c.net_each), 2)} a share`)) },
      { label: 'Added', r: true, get: (c) => `${c.added} days` },
      { label: 'Chance', r: true, m: true, get: (c) => (isNum(c.delta) ? pct(c.delta, 0) : '-') },
      { label: 'Strike vs price', r: true, get: (c) => spct(c.distance, 1) },
      { label: 'Why', cls: () => 'why', sort: false, get: (c) => c.reason }], r.choices));
  }
  const rollList = (r) => h('div', { class: 'rows bbrolls' }, r.choices.map((c) => h('div', { class: 'row' },
    h('div', { class: 'l' }, h('div', {}, h('span', { class: 'sym', text: `${price(c.strike)} call ${shortDate(c.expiry)}` }), c.pick ? h('span', { class: 'tag good', text: 'Pick' }) : null),
      fsub(`${ROLL_KIND[c.kind]}, ${c.added} more days${isNum(c.delta) ? `, ${pct(c.delta, 0)} chance` : ''}`)),
    h('div', { class: 'r' }, h('div', { class: tone(c.net), text: rollNet(c) })))));
  const rollFor = (mn, c) => ((mn && mn.rolls) || []).find((r) => r.key === c.contract && r.account_id === c.account_id);

  // ---- time decay on the contracts you sold (fin/theta.py) ----------------------------------------------------------
  // How much of each one's time value has paid out, and for a covered call in the money, where and when to roll it.
  // The charts run on the session clock: one step per trading session, so nights and weekends take no room.
  const WKD = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const dayName = (iso) => WKD[new Date(iso + 'T12:00:00Z').getUTCDay()];
  const mdOf = (iso) => `${+iso.slice(5, 7)}/${+iso.slice(8, 10)}`;
  function getTheta() {
    if (ST.theta && Date.now() - ST.thetaAt < 120000) return Promise.resolve(ST.theta);
    if (!ST.thetaP) ST.thetaP = api('/api/theta').catch((e) => ({ error: e.message, rows: [] })).then((d) => { ST.theta = d; ST.thetaAt = Date.now(); ST.thetaP = null; return d; });
    return ST.thetaP;
  }
  // a moment on the session clock, as "Thu 12/3, 2:15 PM"
  function sessionAt(days, x) {
    let k = 0;
    days.forEach((d, i) => { if (d[0] <= x + 1e-6) k = i; });
    const [c, iso] = days[k] || [0, ''];
    const m = Math.round(570 + Math.min(Math.max(x - c, 0), 1) * 390), hh = Math.floor(m / 60);
    return `${dayName(iso)} ${mdOf(iso)}, ${((hh + 11) % 12) + 1}:${String(m % 60).padStart(2, '0')} ${hh < 12 ? 'AM' : 'PM'}`;
  }
  // a slim bar: the share of the time decay paid out, with a tick where a roll window opens
  const decayMeter = (f, tick) => h('div', { class: 'tmeter', 'aria-hidden': 'true' },
    h('i', { style: `width:${(Math.max(0, Math.min(1, f || 0)) * 100).toFixed(1)}%` }),
    isNum(tick) ? h('b', { style: `left:${(Math.max(0, Math.min(1, tick)) * 100).toFixed(1)}%` }) : null);
  const decayText = (t) => (isNum(t.harvested) ? `${pct(t.harvested, 0)} of its time decay in, ${price(t.tv_now, 2)} a share still to come`
    : `${price(t.tv_now, 2)} a share of time value left`);

  // time value left in a contract from its sale to expiry (ahead: at today's price), and with a roll plan, the credit
  // rolling pays at each time you could do it, with the roll window shaded
  function thetaChart(el, t, tm, height) {
    const past = t.history || [], ahead = t.ahead || [], roll = tm ? tm.points.map((p) => [p.x, p.credit]) : [];
    const xs = [...new Set([...past, ...ahead, ...roll].map((p) => p[0]))].sort((a, b) => a - b);
    const along = (pts) => xs.map((x) => {                // straight between a line's own points, nothing outside them
      if (!pts.length || x < pts[0][0] - 1e-6 || x > pts[pts.length - 1][0] + 1e-6) return null;
      let lo = 0, hi = pts.length - 1;
      while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (pts[mid][0] <= x) lo = mid; else hi = mid; }
      const [x0, v0] = pts[lo], [x1, v1] = pts[hi];
      return x1 - x0 < 1e-9 ? (Math.abs(x - x1) < 1e-9 ? v1 : v0) : v0 + ((v1 - v0) * (x - x0)) / (x1 - x0);
    });
    const near = (x) => xs.reduce((b, v, i) => (Math.abs(v - x) < Math.abs(xs[b] - x) ? i : b), 0);
    const series = [{ name: 'Time value left, a share', color: 'var(--s-tv)', values: along(past), gaps: true },
      { name: 'Ahead, if the price holds', color: 'var(--s-tv)', dash: true, values: along(ahead), gaps: true }];
    const marks = [];
    if (tm) {
      series.push({ name: `Roll credit, a share (to the ${mdOf(tm.target.expiry)} ${price(tm.target.strike, 2)} call)`, color: 'var(--s-credit)', values: along(roll), gaps: true });
      const best = tm.points[tm.rec];
      marks.push({ i: near(best.x), v: best.credit, color: 'var(--s-credit)', r: 5 });
    }
    marks.push({ i: near(t.x_now), v: t.tv_now, color: 'var(--s-tv)', r: 4 });
    const w = tm && tm.open === tm.end ? 0.04 : 0;
    const key = (sr) => { const i = h('i', { class: sr.dash ? 'dash tv' : '' }); if (!sr.dash) i.style.background = sr.color; return h('span', {}, i, sr.name); };
    const plot = h('div', { class: 'chart' });
    fill(el, h('div', { class: 'legend' }, ...series.map(key), tm ? h('span', {}, h('i', { class: 'box', style: 'background:var(--band-key)' }), 'Roll window') : null), plot);
    lineChart(plot, { dates: xs.map((x) => sessionAt(t.days, x)), titleFmt: (d) => d, x: xs, xdomain: [past.length ? Math.floor(past[0][0]) : Math.floor(xs[0] || 0), t.x_end],
      xticks: t.days.map(([c, iso]) => [c, `${dayName(iso)} ${mdOf(iso)}`]), series, marks, zero: true, height: height || 220,
      vbands: tm ? [{ x0: tm.points[tm.open].x - w, x1: tm.points[tm.end].x + w, fill: 'var(--band-fill)' }] : [],
      fmt: (v) => price(v, 2), yfmt: (v) => price(v, 2), label: `Time value of the ${t.symbol} ${t.strike} ${t.right === 'C' ? 'call' : 'put'}` });
  }

  // where and when to roll one covered call in the money (Menu.rolls in fin/options.py)
  const weeksText = (days) => (days % 7 ? `${days} more days` : days === 7 ? 'one more week' : `${days / 7} more weeks`);
  function rollWhere(r) {
    const k = price(r.strike), bar = pct(r.bar, 1), p = r.pick, nx = r.next;
    const call = (x) => `${mdOf(x.expiry)} ${price(x.strike)} call`;
    if (r.verdict === 'next') return `Next week works: the ${call(p)} pays ${money(p.net, 0)} more than buying this one back costs (${price(p.net_each, 2)} a share), ${pct(p.yield_wk, 1)} of the strike for ${weeksText(p.added)}. Your target is ${bar} a week.`;
    if (r.verdict === 'later') {
      const first = !nx ? `Next week has no ${k} call to roll into.` : nx.net < 0 ? `Next week’s ${k} call pays ${money(-nx.net, 0)} less than buying this one back costs.`
        : `Next week pays only ${money(nx.net, 0)} (${pct(nx.yield_wk, 1)} of the strike), under your ${bar} a week.`;
      return `${first} The ${call(p)} pays ${money(p.net, 0)} for ${weeksText(p.added)}, ${pct(p.yield_wk, 1)} a week: the nearest that meets your target.`;
    }
    if (r.verdict === 'thin') return `No roll within four months pays your ${bar} a week. The most a week is the ${call(p)}: ${money(p.net, 0)} for ${weeksText(p.added)} (${pct(p.yield_wk, 1)} a week). Letting the shares go at ${k} may be the better trade.`;
    return `Every later ${k} call pays less than buying this one back costs, so rolling would cost money. Letting the shares go at ${k} keeps the ${money(r.sold_for, 0)} you were paid for the call.`;
  }
  const LIQ_WORD = { liquid: 'fills easily', fair: 'fair market', thin: 'thin market' };
  // how easily the roll trades, and so how much room its window leaves (theta.LIQ)
  function rollLiq(o) {
    if (!o) return '';
    const sp = isNum(o.spread) ? `the two bid/ask spreads add up to ${price(o.spread, 2)} a share` : 'the market is closed, so there are no live spreads to read';
    if (o.tier === 'liquid') return `These contracts trade easily (${sp}), so the window can run late.`;
    if (o.tier === 'fair') return `Trading is fair (${sp}), so the window opens sooner and ends earlier, leaving time to work the order.`;
    return `These contracts trade thinly (${sp}${o.oi < 20 ? `, only ${qty(o.oi)} open` : ''}), so the window opens early and ends early, leaving time to get filled.`;
  }
  // the price to name in the broker's roll order: Credit or Debit, where to start, and how far to walk it
  function rollPrice(o, tm) {
    if (!o) return '';
    const cr = o.side === 'credit', side = cr ? 'Credit' : 'Debit';
    const last = isNum(o.last) ? (cr ? Math.min(o.last, o.limit) : Math.max(o.last, o.limit)) : null;
    let t = `Your price: choose ${side} and name ${price(o.limit, 2)} a share.`;
    t += isNum(last) && Math.abs(last - o.limit) >= 0.005
      ? ` If it hasn’t filled in 5 minutes, ${cr ? 'lower' : 'raise'} it ${price(o.step, 2)} at a time, ${cr ? 'no lower' : 'no higher'} than ${price(last, 2)} (selling at the bid and buying at the ask).`
      : isNum(last) ? ' That is already the natural price (selling at the bid and buying at the ask), so it should fill.' : ' Quotes are closed now: check the bid and ask once the market opens.';
    if (tm && tm.rec && isNum(tm.rec_limit)) t += ` By ${tm.points[tm.rec].label}, if the price holds, about ${tm.rec_side === 'credit' ? 'Credit' : 'Debit'} ${price(tm.rec_limit, 2)}.`;
    return t;
  }
  function rollWhen(r) {
    const tm = r.timing, n = r.qty;
    if (!tm) return null;
    const pts = tm.points, best = pts[tm.rec], first = pts[0], op = pts[tm.open], end = pts[tm.end];
    const cr = (p) => (p.credit >= 0 ? `${money(p.credit * 100 * n, 0)}` : `a ${money(-p.credit * 100 * n, 0)} debit`);
    const liq = rollLiq(tm.order);
    if (!tm.rec) return `Roll now${tm.end ? `, by ${end.label} at the latest` : ''}: ${isNum(first.harvested) ? `${pct(first.harvested, 0)} of this call’s time decay is in, and ` : ''}from here the later call loses time value faster than this one, so waiting only shrinks what it pays (${cr(first)} now). ${liq}`;
    let s = tm.open === 0 ? `The roll window is open now, until ${end.label}. ` : `Roll window: ${op.label} to ${end.label}. `;
    s += liq;
    s += ` It pays the most ${best.label}: about ${cr(best)}, against ${cr(first)} now${isNum(best.harvested) ? `, with ${pct(best.harvested, 0)} of this call’s time decay in` : ''}.`;
    if (isNum(tm.up5)) s += ` Waiting bets the price holds: if ${r.symbol} is 5% higher by then, the roll pays about ${money(tm.up5 * 100 * n, 0)}${isNum(tm.down5) ? `; 5% lower, about ${money(tm.down5 * 100 * n, 0)}.` : '; 5% lower and the call ends out of the money, with nothing to roll.'}`;
    return s;
  }
  function rollLadder(r) {
    if (!r.ladder || !r.ladder.length) return null;
    const pick = r.pick && r.pick.expiry;
    return h('div', { class: 'opt-table' }, table([
      { label: 'Roll to', get: (L) => h('div', {}, h('span', { class: 'sym', text: shortDate(L.expiry) }), L.expiry === pick ? h('span', { class: 'tag good', text: 'Pick' }) : null,
        fsub(`${L.added} more days${L.earnings ? ', earnings before it' : ''}`)) },
      { label: `Same strike, ${price(r.strike)}`, r: true, cls: (L) => (L.same ? tone(L.same.net) : ''), sort: (L) => (L.same ? L.same.net : null),
        get: (L) => (L.same ? h('div', {}, h('div', { text: rollNet(L.same) }), fsub(`${price(Math.abs(L.same.net_each), 2)} a share`)) : '-') },
      { label: 'A week', r: true, cls: (L) => (L.same && L.same.yield_wk >= r.bar ? 'up' : ''), sort: (L) => (L.same ? L.same.yield_wk : null),
        get: (L) => (L.same ? pct(L.same.yield_wk, 1) : '-') },
      { label: 'Your price', r: true, sort: (L) => (L.same && L.same.order ? L.same.net_each : null),
        get: (L) => (L.same && L.same.order ? h('div', {}, h('div', { text: `${L.same.order.side === 'credit' ? 'Credit' : 'Debit'} ${price(L.same.order.limit, 2)}` }), fsub(LIQ_WORD[L.same.order.tier])) : '-') },
      { label: 'Highest strike for a credit', r: true, sort: (L) => (L.up ? L.up.strike : null),
        get: (L) => (L.up ? h('div', {}, h('div', { text: `${price(L.up.strike)} call` }), fsub(`${rollNet(L.up)}`)) : '-') },
      { label: 'Chance', r: true, m: true, get: (L) => (L.same && isNum(L.same.delta) ? pct(L.same.delta, 0) : '-') }], r.ladder, { sort: false }));
  }
  // the whole plan under a call: where, when (with the chart), and the ladder
  function rollPlan(r, el) {
    const kids = [];
    const where = h('p', { class: 'rollp', text: rollWhere(r) });
    const up = (r.choices || []).find((c) => c.kind === 'up');
    kids.push(where);
    if (up && r.verdict !== 'debit') kids.push(h('p', { class: 'dim rollp', text: `Or up and out: the ${mdOf(up.expiry)} ${price(up.strike)} call pays ${rollNet(up)}${up.order ? ` (Credit ${price(up.order.limit, 2)} a share)` : ''} and raises the price the shares can go for by ${price(up.strike - r.strike, 2)} a share.` }));
    const order = (r.timing && r.timing.order) || (r.pick && r.pick.order);
    if (order) kids.push(h('p', { class: 'rollp rollpx', text: rollPrice(order, r.timing) }));
    const when = rollWhen(r);
    if (when) kids.push(h('p', { class: 'rollp', text: when }));
    const th = r.theta;
    if (th && th.sold_at) {
      const [d, tm] = th.sold_at.split('T'), [hh, mm] = tm.split(':').map(Number);
      const at = th.approx ? `${dayName(d)} ${mdOf(d)}` : `${dayName(d)} ${mdOf(d)} at ${((hh + 11) % 12) + 1}:${String(mm).padStart(2, '0')} ${hh < 12 ? 'AM' : 'PM'}`;
      const allTv = th.premium - th.tv_sold < 0.005;
      kids.push(h('p', { class: 'dim rollp', text: `You sold it ${at} for ${price(th.premium, 2)} a share${th.sales > 1 ? ' (on average, over ' + th.sales + ' sales)' : ''}, with ${th.symbol} at ${price(th.price_at_sale, 2)}${th.approx ? ' that day' : ''}: `
        + `${allTv ? 'all of it time value' : `${price(th.tv_sold, 2)} of it time value`}.` + (isNum(th.decayed) ? ` Since then ${price(th.decayed, 2)} a share has decayed${th.tv_now > th.tv_sold + 0.005 ? `, and the move toward the strike added time value, so ${price(th.tv_now, 2)} is still to come` : ''}.` : '') }));
    }
    if (r.theta) { const ch = h('div', { class: 'tchart' }); kids.push(ch); requestAnimationFrame(() => thetaChart(ch, r.theta, r.timing)); }
    kids.push(rollLadder(r));
    (r.notes || []).forEach((t) => kids.push(h('p', { class: 'dim', style: 'margin:8px 0 0;font-size:13.5px', text: t })));
    fill(el, ...kids);
  }

  function askCalled() {
    const m = ST.model;
    const list = [...((m && m.calls_itm) || []).map((c) => ({ ...c, kind: 'itm' })), ...((m && m.called_away) || []).map((e) => ({ ...e, kind: 'called' }))];
    if (!list.length || ST.bbLater || $('.bb-modal') || !m.sells_options || ST.page === 'customize' || document.body.classList.contains('setup')) return;
    const left = new Set(list.map((e) => e.key));
    const back = h('div', { class: 'bb-back' });
    const box = h('div', { class: 'bb-modal', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'bbTitle' });
    const esc = (e) => { if (e.key === 'Escape' && !$('.qtip:not([hidden])')) { e.stopPropagation(); close(true); } };
    const close = (later) => {
      back.remove(); box.remove(); document.removeEventListener('keydown', esc, true);
      if (later || left.size) ST.bbLater = true;         // anything left is asked again the next time Basis opens
      m.calls_itm = (m.calls_itm || []).filter((e) => left.has(e.key));
      m.called_away = (m.called_away || []).filter((e) => left.has(e.key));
      if (ST.page === 'options') render();
    };
    const foot = h('button', { class: 'btn', text: 'Ask me later', onclick: () => close(left.size > 0) });
    const answered = (e) => { left.delete(e.key); if (!left.size) { foot.textContent = 'Done'; foot.classList.add('primary'); } };
    const many = new Set(list.map((x) => x.account)).size > 1;
    const toOptions = () => h('button', { class: 'btn small', text: 'Open the Options page', onclick: () => { close(false); go('/options'); } });
    const itmItem = (c) => {
      const el = h('div', { class: 'bbitem' });
      const top = h('div', { class: 'bbfacts' }, h('b', { class: 'sym', text: c.symbol }),
        h('span', { text: `${qty(c.shares)} shares on a ${price(c.strike)} call that expires ${bbWhen(c.days)} (${shortDate(c.expiry)})${many ? ` in ${c.account}` : ''}.` }));
      const sub = `It trades at ${price(c.price)} now, ${bbVsText(bbVs(c.price, c.strike), c.strike)}. If it closes over ${price(c.strike)} at expiry, the shares go for ${price(c.strike)}.`;
      const ask = h('div', { class: 'acts' },
        h('button', { class: 'btn primary', text: 'Keep them: show rolls', onclick: () => answer(true) }),
        h('button', { class: 'btn', text: 'Let them go', onclick: () => answer(false) }));
      const answer = async (keep) => {
        ask.querySelectorAll('button').forEach((b) => { b.disabled = true; });
        try {
          await bbPost({ action: 'keep', key: c.key, keep });
          answered(c);
          if (!keep) { fill(el, top, h('p', { class: 'dim bbdone', text: `Letting them go at ${price(c.strike)}. Basis won’t ask about getting them back.` })); return; }
          const rollsBox = h('div', {}, h('div', { class: 'loading', text: 'Pricing the rolls' }));
          fill(el, top, h('p', { class: 'bbdone', text: 'Roll it: buy this call back and sell a later one in the same order.' }), rollsBox, h('div', { class: 'acts' }, toOptions()));
          const mn = await getMenu();
          const r = rollFor(mn, c);
          const when = r && rollWhen(r), order = r && ((r.timing && r.timing.order) || (r.pick && r.pick.order));
          fill(rollsBox, r && r.choices.length ? rollList(r) : null, order ? h('p', { class: 'rollp rollpx', text: rollPrice(order, r.timing) }) : null,
            when ? h('p', { class: 'rollp', text: when }) : null, ...((r && r.notes) || []).map((t) => h('p', { class: 'dim', text: t })),
            r && isNum(r.close) ? h('p', { class: 'faint', style: 'font-size:12.5px', text: `Buying it back alone costs about ${money(r.close, 0)}.` }) : null,
            !r ? h('p', { class: 'dim', text: mn.error || 'No prices for it yet. The Options page has them once the chain loads.' }) : null);
        } catch (er) { ask.querySelectorAll('button').forEach((b) => { b.disabled = false; }); alert(er.message); }
      };
      fill(el, top, h('p', { class: 'dim', text: sub }), h('p', { class: 'bbq', text: 'Want to keep them?' }), ask);
      return el;
    };
    const calledItem = (e) => {
      const el = h('div', { class: 'bbitem' });
      const vs = bbVs(e.price, e.strike);
      const top = h('div', { class: 'bbfacts' }, h('b', { class: 'sym', text: e.symbol }),
        h('span', { text: `${qty(e.shares)} shares ${e.probable ? 'probably ' : ''}went for ${bbStrikes(e)} on ${shortDate(e.date)}${many ? ` in ${e.account}` : ''}.` }));
      const sub = [isNum(e.price) ? `It trades at ${price(e.price)} now, ${bbVsText(vs, e.strike)}.` : '', e.premium > 0 ? `The call paid you ${money(e.premium, 0)}.` : '',
        e.probable ? 'The call finished in the money; your broker has not reported the assignment yet.' : ''].filter(Boolean).join(' ');
      const ask = h('div', { class: 'acts' },
        h('button', { class: 'btn primary', text: 'Yes, get them back', onclick: () => answer(true) }),
        h('button', { class: 'btn', text: 'No, let them go', onclick: () => answer(false) }));
      const answer = async (yes) => {
        ask.querySelectorAll('button').forEach((b) => { b.disabled = true; });
        try {
          const r = await bbPost({ action: 'answer', key: e.key, yes });
          answered(e);
          if (!yes) { fill(el, top, h('p', { class: 'dim bbdone', text: 'Let go. Change your mind any time under Called away lately on the Options page.' })); return; }
          fill(el, top, h('p', { class: 'bbdone', text: `Getting ${e.symbol} back. Each week’s menu pitches cash-secured puts on it, as many as your cash secures, until one is assigned. Strikes:` }), bbModes({ ...r.plan }),
            bbWash(e), h('div', { class: 'acts' }, h('button', { class: 'btn small', text: 'See this week’s puts', onclick: () => { close(false); go('/options'); } })));
        } catch (er) { ask.querySelectorAll('button').forEach((b) => { b.disabled = false; }); alert(er.message); }
      };
      fill(el, top, sub ? h('p', { class: 'dim', text: sub }) : null, bbWash(e), h('p', { class: 'bbq', text: 'Want them back?' }), ask);
      return el;
    };
    const itm = list.filter((x) => x.kind === 'itm'), called = list.filter((x) => x.kind === 'called');
    const title = list.length > 1 ? (called.length ? (itm.length ? 'Covered calls' : 'Shares called away') : 'Calls in the money')
      : itm.length ? `${list[0].symbol} call is in the money` : `${list[0].symbol} shares called away`;
    const intro = itm.length && called.length ? 'One covered call may take shares this week and one already did. Keep or let go, and get back or not.'
      : itm.length ? 'A covered call you sold is in the money near expiry. If it stays there, your broker sells the shares at the strike. To keep them, roll the call: buy it back and sell a later one, usually for a credit.'
        : 'A covered call was assigned. If you want the shares back, Basis pitches cash-secured puts on the stock each week, ideally under the price they went for, and you keep the premium until one is assigned.';
    fill(box, h('h2', { id: 'bbTitle', text: title }), h('p', { class: 'dim', text: intro }),
      ...itm.map(itmItem), ...called.map(calledItem), h('div', { class: 'bbfoot' }, foot));
    document.body.append(back, box);
    back.addEventListener('click', () => close(left.size > 0));
    document.addEventListener('keydown', esc, true);
    const first = box.querySelector('.btn.primary'); if (first) first.focus();
  }

  async function fillBuyback(sec, again) {
    const d = await api('/api/buyback').catch((e) => ({ error: e.message }));
    if (!sec.isConnected) return;
    if (d.error) { sec.hidden = false; fill(sec, card('Getting shares back', h('div', { class: 'alert bad', text: d.error }))); return; }
    const plans = d.plans || [], recent = d.recent || [], record = d.record || [], itm = d.itm || [];
    sec.hidden = !plans.length && !recent.length && !record.length && !itm.length;
    if (sec.hidden) return;
    const calls = itm.map((c) => itmBox(c, again));
    const boxes = plans.map((p) => bbPlan(p, again));
    const later = recent.length ? h('div', { class: 'bblater' }, h('div', { class: 'osub' }, h('h3', { text: 'Called away lately' }), h('em', { text: `the last ${d.list_days} days` })),
      h('div', { class: 'rows' }, recent.map((e) => {
        const vs = bbVs(e.price, e.strike);
        const go2 = h('button', { class: 'btn small', text: e.answer === 'yes' ? 'Start again' : 'Get them back', onclick: async (ev) => { ev.target.disabled = true; try { await bbPost({ action: 'answer', key: e.key, yes: true }); again(); } catch (er) { ev.target.disabled = false; alert(er.message); } } });
        return h('div', { class: 'row' },
          h('div', { class: 'l' }, h('div', {}, h('b', { class: 'sym', text: e.symbol }), h('span', { class: 'faint', text: ` ${qty(e.shares)} shares at ${bbStrikes(e)}` })),
            fsub(`${e.probable ? 'Probably called away' : 'Called away'} ${shortDate(e.date)}${isNum(e.price) ? `, now ${price(e.price)} (${bbVsText(vs, e.strike)})` : ''}${e.answer === 'no' ? '. You let them go.' : e.answer === 'yes' ? '. You stopped getting them back.' : ''}`)),
          h('div', { class: 'r' }, go2));
      }))) : null;
    const total = record.reduce((a, x) => a + (x.round_trip || 0), 0);
    const rec = record.length ? h('details', { class: 'bbrec' }, h('summary', {}, h('span', { text: `Buy-back record: ${record.length} done, ` }), h('b', { class: tone(total), text: smoney(total, 0) }), h('span', { class: 'faint', text: ' on the round trips' })),
      h('div', { class: 'opt-table' }, table([
        { label: 'Stock', get: (x) => h('div', {}, h('span', { class: 'sym', text: x.symbol }), fsub(`${shortDate(x.called)} to ${shortDate(x.done_on)}, ${x.days} days`)) },
        { label: 'Went for', r: true, get: (x) => price(x.avg_strike || x.strike) },
        { label: 'Back at', r: true, get: (x) => price(x.avg_back) },
        { label: 'Put premium', r: true, get: (x) => money(x.kept, 0) },
        { label: 'Round trip', r: true, cls: (x) => tone(x.round_trip), get: (x) => smoney(x.round_trip, 0) },
        { label: 'Shares', r: true, m: true, get: (x) => `${qty(x.shares)}${x.washed ? ', ' + washWord() : ''}` }], record))) : null;
    fill(sec,
      calls.length ? h('div', { class: 'card bbcard' }, ht('Covered calls in the money'),
        h('p', { class: 'dim', style: 'margin:0 0 12px;font-size:13.5px', text: 'If one of these closes over its strike at expiry, your broker sells the shares at the strike. Keep them by rolling: buy the call back and sell a later one in the same order.' }), ...calls) : null,
      plans.length || recent.length || record.length ? h('div', { class: 'card' }, ht('Getting shares back'),
        plans.length ? null : h('p', { class: 'dim', style: 'margin:0 0 12px;font-size:13.5px', text: 'Shares a covered call took. Say you want them back and the menu pitches cash-secured puts on the stock each week until one is assigned.' }),
        ...boxes, later, rec) : null);
    const mn = await getMenu();
    if (!sec.isConnected) return;
    [...calls, ...boxes].forEach((b) => b.fillMenu && b.fillMenu(mn));
  }

  function itmBox(c, again) {
    const box = h('div', { class: 'bbplan' });
    const tag = c.answer === 'let' ? h('span', { class: 'tag', text: 'Letting them go' }) : c.answer === 'keep' ? h('span', { class: 'tag good', text: c.carried ? 'Keeping them (you rolled to this call)' : 'Keeping them' })
      : h('span', { class: 'tag est', text: `Expires ${bbWhen(c.days)}` });
    // a choice, not a switch: clicking the one already picked leaves the answer alone (it used to clear it, and the
    // pop-up then asked again)
    const set = async (keep) => { if ((keep ? 'keep' : 'let') === c.answer && !c.carried) return; try { await bbPost({ action: 'keep', key: c.key, keep }); again(); } catch (er) { alert(er.message); } };
    const chips = h('div', { class: 'chips bbmode' },
      h('button', { type: 'button', class: 'chip' + (c.answer === 'keep' ? ' on' : ''), 'aria-pressed': String(c.answer === 'keep'), text: 'Keep the shares', onclick: () => set(true) }),
      h('button', { type: 'button', class: 'chip' + (c.answer === 'let' ? ' on' : ''), 'aria-pressed': String(c.answer === 'let'), text: 'Let them go', onclick: () => set(false) }));
    const closeCell = mcell('Buy it back now', '...', '', 'at prices you can get');
    const decayCell = mcell('Time decay in', '...', '', 'since you sold it');
    const whenCell = mcell('When to roll', '...', '', '');
    const meter = h('div', {});
    const plan = h('div', { class: 'bbputs' }, c.answer === 'let' ? null : h('div', { class: 'loading', text: 'Pricing the rolls' }));
    fill(box, h('div', { class: 'bbhead' }, h('div', { class: 'bbname' }, h('b', { class: 'sym', text: c.symbol }),
      h('span', { class: 'faint', text: `${price(c.strike)} call ${shortDate(c.expiry)}${c.qty > 1 ? ` x${qty(c.qty)}` : ''}, ${qty(c.shares)} shares in ${c.account}` }), tag)),
      h('div', { class: 'mstrip' }, mcell('Price now', price(c.price), '', bbVsText(bbVs(c.price, c.strike), c.strike)), closeCell, decayCell, whenCell),
      meter,
      h('div', { class: 'bbset' }, h('span', { class: 'faint', text: 'Your call' }), chips),
      c.answer === 'let' ? h('p', { class: 'dim bbopen', text: `They go at ${price(c.strike)} if it closes over the strike. Basis won’t ask about getting them back.` }) : null, plan);
    const cell = (el, v, note) => { el.querySelector('b').textContent = v; const em = el.querySelector('em') || el.appendChild(h('em')); em.textContent = note || ''; };
    box.fillMenu = (mn) => {
      const r = rollFor(mn, c), th = r && r.theta, tm = r && r.timing;
      cell(closeCell, r && isNum(r.close) ? money(r.close, 0) : '-', r && isNum(r.time_value) ? `${money(r.time_value, 0)} of it is time value` : 'at prices you can get');
      cell(decayCell, th && isNum(th.harvested) ? pct(th.harvested, 0) : '-', th ? `${price(th.tv_now, 2)} a share still to come` : 'since you sold it');
      // the time the window opens, short ("Fri 2:00 PM") so it fits the cell on a phone
      const short = (p) => (th && th.days ? sessionAt(th.days, p.x).replace(/ \d+\/\d+,/, '') : p.label.charAt(0).toUpperCase() + p.label.slice(1));
      cell(whenCell, !tm ? '-' : !tm.rec ? 'Now' : tm.open === 0 ? 'Window open' : short(tm.points[tm.open]),
        !tm ? '' : `until ${short(tm.points[tm.end])}${tm.order ? `; ${tm.order.side === 'credit' ? 'Credit' : 'Debit'} ${price(tm.order.limit, 2)} now` : ''}`);
      if (th && isNum(th.harvested)) {
        const tick = tm && isNum(tm.points[tm.open].harvested) ? tm.points[tm.open].harvested : null;
        fill(meter, h('div', { class: 'dline' }, decayMeter(th.harvested, tick), h('span', { class: 'faint', text: decayText(th) + (isNum(tick) && tm.open ? `; the roll window opens at ${pct(tick, 0)}` : '') })));
      }
      if (c.answer === 'let') return;
      if (mn.error) { fill(plan, h('div', { class: 'alert bad', text: mn.error })); return; }
      if (!r) { fill(plan, h('p', { class: 'dim', style: 'margin:8px 0 0;font-size:13.5px', text: 'Not in this menu yet. Refresh chains to build it again.' })); return; }
      rollPlan(r, plan);
    };
    return box;
  }

  function bbPlan(p, again) {
    const done = p.status === 'back';
    const box = h('div', { class: 'bbplan' });
    const vs = bbVs(p.price, p.strike);
    const stop = h('button', { class: 'btn small', text: done ? 'Clear' : 'Stop', title: done ? 'Take it off the page (it stays in the record)' : 'Stop pitching puts for it', onclick: async () => {
      if (!done && !window.confirm(`Stop pitching puts to get ${p.symbol} back?`)) return;
      stop.disabled = true;
      try { await bbPost({ action: 'stop', symbol: p.symbol }); again(); } catch (er) { stop.disabled = false; alert(er.message); }
    } });
    const tag = done ? h('span', { class: 'tag good', text: 'Back in' }) : p.status === 'part' ? h('span', { class: 'tag est', text: `${qty(p.back)} of ${qty(p.shares)} back` }) : h('span', { class: 'tag', text: 'Waiting for a put to be assigned' });
    const kids = [h('div', { class: 'bbhead' }, h('div', { class: 'bbname' }, h('b', { class: 'sym', text: p.symbol }), tag), stop),
      h('div', { class: 'mstrip' },
        p.strikes && p.strikes.length > 1 ? mcell('Went for', price(p.avg_strike || p.strike), '', `average of ${p.strikes.length} strikes, ${shortDate(p.called)}, ${qty(p.shares)} shares`)
          : mcell('Went for', price(p.strike), '', `${shortDate(p.called)}, ${qty(p.shares)} shares`),
        mcell('Price now', isNum(p.price) ? price(p.price) : '-', '', bbVsText(vs, p.strike)),
        mcell('Put premium since', money(p.collected, 0), p.collected ? tone(p.collected) : '', `${p.puts_closed.length} closed${p.puts_open.length ? `, ${p.puts_open.length} open` : ''}`),
        mcell('Back so far', `${qty(p.back)} of ${qty(p.shares)}`, '', !p.back ? 'none yet' : p.via_put >= p.back - 1e-6 ? 'from puts' : p.via_put > 0 ? 'from puts and buys' : 'bought'))];
    if (done) {
      const lower = p.per_share >= 0;
      const many = p.strikes && p.strikes.length > 1;
      kids.push(h('p', { class: 'bbresult', text: `Back in on ${shortDate(p.done_on)}: ${qty(p.back)} shares at ${price(p.avg_back)}${p.back > 100 ? ' on average' : ''}. They went for ${price(p.avg_strike || p.strike)}${many ? ' on average' : ''}, so they came back ${price(Math.abs(p.per_share))} a share ${lower ? 'lower' : 'higher'}, and the puts paid ${money(p.kept, 0)} while you waited: ${smoney(p.round_trip, 0)} on the round trip.` }), bbWash(p, true));
      fill(box, ...kids);
      return box;
    }
    const puts = h('div', { class: 'bbputs' }, h('div', { class: 'loading', text: 'Reading the option chain' }));
    kids.push(bbWash(p), h('div', { class: 'bbset' }, h('span', { class: 'faint', text: 'Strikes' }), bbModes(p, again)), puts);
    if (p.puts_open.length) kids.push(h('p', { class: 'faint bbopen', text: 'Open now: ' + p.puts_open.map((o) => `${price(o.strike)} put ${shortDate(o.expiry)}${o.qty > 1 ? ` x${qty(o.qty)}` : ''}, sold for ${money(o.premium, 0)}`).join('; ') + '.' }));
    fill(box, ...kids);
    box.fillMenu = (mn) => {
      if (mn.error) { fill(puts, h('div', { class: 'alert bad', text: mn.error })); return; }
      const b = (mn.buyback || {})[p.symbol] || { rows: [], note: 'Not in this menu yet. Refresh chains to build it again.' };
      const pick = { closest: 'best odds', support: 'at support', after_wash: 'after the 30 days' };
      const accts = new Set(b.rows.map((r) => r.account)).size > 1 || b.rows.some((r) => r.account_id !== p.account_id);
      fill(puts, b.rows.length ? h('div', { class: 'opt-table' }, table([
        { label: 'Put', get: (r) => h('div', {}, h('span', { class: 'sym', text: price(r.strike) }), fsub(`${shortDate(r.expiry)}${r.contracts > 1 ? ` x${r.contracts}` : ''}, ${r.pick === 'longer' ? `${r.days} days` : pick[r.pick]}${accts ? `, in ${r.account}` : ''}`)) },
        { label: 'Premium', r: true, get: (r) => h('div', {}, h('div', { text: price(r.premium) }), h('span', { class: 'tag ' + (r.premium_kind === 'quote' ? '' : 'est'), text: r.premium_kind })) },
        { label: 'Per week', r: true, get: (r) => h('div', {}, h('div', { text: pct(r.week, 2) }), fsub(`${money(r.credit, 0)} on ${money(r.collateral * r.contracts, 0)}`)) },
        { label: 'Chance', r: true, m: true, get: (r) => (isNum(r.delta) ? pct(r.delta, 0) : '-') },
        { label: 'If assigned', r: true, get: (r) => h('div', {}, h('div', { text: price(r.net) }), fsub(isNum(r.vs_sold) ? (r.vs_sold < 0 ? `${pct(-r.vs_sold, 1)} under` : `${pct(r.vs_sold, 1)} over`) : '')) },
        { label: 'Why', cls: () => 'why', sort: false, get: (r) => r.reason }], b.rows)) : null,
        b.note ? h('p', { class: 'dim', style: 'margin:8px 0 0;font-size:13.5px', text: b.note }) : null);
    };
    return box;
  }
  function wheelRow(t, multi) {
    const open = !t.end;
    const sum = h('summary', {},
      h('span', { class: 'ws' }, h('b', { class: 'sym', text: t.symbol }), open ? h('span', { class: 'tag', text: 'open' }) : null, multi ? h('em', { text: t.account }) : null),
      h('span', { class: 'wd' }, `${shortDate(t.start)} to ${open ? 'now' : shortDate(t.end)}`, h('em', { text: `${t.days} day${t.days === 1 ? '' : 's'}` })),
      h('span', { class: 'r hide-m', text: `${qty(t.shares_in)} at ${price(t.avg_in)}` }),
      h('span', { class: 'r hide-m ' + tone(t.options), text: smoney(t.options, 0) }),
      h('span', { class: 'r hide-m ' + tone(t.shares), text: smoney(t.shares, 0) }),
      h('span', { class: 'r net ' + tone(t.net), text: smoney(t.net, 0) }),
      h('i', { class: 'chev', 'aria-hidden': 'true' }));
    const d = h('details', { class: 'wt' }, sum);
    d.addEventListener('toggle', () => { if (d.open && d.children.length === 1) d.append(wheelBody(t)); });
    return d;
  }
  function wheelBody(t) {
    const open = !t.end, sold = t.shares - t.shares_open, kept = t.options - t.options_open;
    const kv = (l, v, cls) => h('div', { class: 'kv' }, h('span', { text: l }), h('span', { class: cls || '', text: v }));
    const tied = t.avg_in && t.max_qty ? t.avg_in * t.max_qty : null;
    const facts = h('div', { class: 'wfacts' },
      kv('Premium kept', smoney(kept, 2), tone(kept)),
      t.options_open ? kv('Open contracts, if bought back now', smoney(t.options_open, 2), tone(t.options_open)) : null,
      !open || Math.abs(sold) > 0.005 ? kv(open ? 'Shares sold so far' : 'Shares, bought to sold', smoney(sold, 2), tone(sold)) : null,
      t.qty ? kv(`${qty(t.qty)} shares now at ${price(t.price)}`, smoney(t.shares_open, 2), tone(t.shares_open)) : null,
      t.dividends ? kv('Dividends on these shares', smoney(t.dividends, 2), tone(t.dividends)) : null,
      kv('Net', smoney(t.net, 2), tone(t.net)),
      tied ? kv('On the most money it held', spct(t.net / tied, 1), tone(t.net)) : null,
      t.under > 0 ? kv('Under water on assignment', money(t.under, 0)) : null,
      t.left > 0 ? kv('Left on the table when called away', money(t.left, 0)) : null);
    const x = (n) => (n > 1 ? ` x${qty(n)}` : '');
    const rows = t.legs.map((l) => {
      let what = '', sub = '', amt = null;
      if (l.kind === 'assigned') {
        what = `${l.contract ? optLabel(l.contract) : 'Put'} assigned: bought ${qty(l.qty)} at ${price(l.price)}`;
        sub = isNum(l.close) ? `${t.symbol} closed at ${price(l.close)} that day${l.under > 0 ? `, ${money(l.under, 0)} under water` : ''}. Amount is the put’s premium.` : 'Amount is the put’s premium.';
        amt = isNum(l.premium) ? l.premium : null;
      } else if (l.kind === 'bought') {
        what = `Bought ${qty(l.qty)} at ${price(l.price)}`; sub = 'A block of 100s, with calls sold on it';
      } else if (l.kind === 'call' || l.kind === 'put') {
        what = `Sold ${optLabel(l.contract)}${x(l.qty)}: ${OPT_HOW[l.how] || l.how}`;
        if (l.part) sub = `${pct(l.part, 0)} of it counted here; the rest was covered by your other shares`;
        amt = l.amount;
      } else if (l.kind === 'called') {
        what = `Called away: sold ${qty(l.qty)} at ${price(l.price)}`;
        sub = [l.contract ? optLabel(l.contract) : '', l.left > 0 ? `${t.symbol} closed at ${price(l.close)}, ${money(l.left, 0)} left on the table` : '',
          isNum(l.premium) ? `premium ${smoney(l.premium)}, shares ${smoney(l.gain)}` : ''].filter(Boolean).join('. ');
        amt = (l.premium || 0) + l.gain;
      } else if (l.kind === 'sold' || l.kind === 'moved') {
        what = l.kind === 'sold' ? `Sold ${qty(l.qty)} at ${price(l.price)}` : `Moved ${qty(l.qty)} to another account`;
        sub = 'Against what the trade paid for them'; amt = l.gain;
      } else if (l.kind === 'dividend') {
        what = 'Dividend on these shares'; amt = l.amount;
      } else if (l.kind === 'split') {
        what = `Split: ${l.ratio >= 1 ? `${+l.ratio.toFixed(4)} for 1` : `1 for ${Math.round(1 / l.ratio)}`}`; sub = 'Share count adjusted';
      } else if (l.kind === 'open') {
        what = `Open: ${optLabel(l.contract)}${x(l.qty)}, sold for ${money(l.premium)}`;
        sub = (l.quoted ? 'What it is worth if bought back now' : 'No quote: counted at what it was sold for') + (l.part ? `; ${pct(l.part, 0)} of it counted here` : '');
        amt = l.amount;
      }
      return h('li', {}, h('time', { text: shortDate(l.d) }), h('span', {}, what, sub ? h('span', { class: 's', text: sub }) : null),
        h('span', { class: 'a ' + tone(amt), text: isNum(amt) ? smoney(amt, 2) : '' }));
    });
    if (open && t.qty) rows.push(h('li', { class: 'now' }, h('time', { text: 'Today' }),
      h('span', {}, `${qty(t.qty)} shares at ${price(t.price)}`, h('span', { class: 's', text: `Worth ${money(t.value, 0)}; the trade paid ${price((t.value - t.shares_open) / t.qty)} a share for them` })),
      h('span', { class: 'a ' + tone(t.shares_open), text: smoney(t.shares_open, 2) })));
    return h('div', { class: 'wtbody' }, facts, h('ol', { class: 'wlegs' }, rows));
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
        h('p', { class: 'note', text: m.sells_options ? 'Assigned counts the premium only. Wheel trades follows the shares it moved to the end.' : 'Assigned counts the premium only, not what the shares did after.' })) : null,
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
    page.append(h('h1', { text: 'Income' }), h('p', { class: 'sub', text: inc.note }));
    // dividends first: what what you hold pays, when, and what came in
    const up = inc.upcoming || [], nextPay = up[0];
    const in30 = up.filter((u) => u.pay <= new Date(Date.now() + 30 * 864e5).toISOString().slice(0, 10));
    page.append(h('div', { class: 'grid g4' },
      tile('Dividends, next 12 months', money(inc.annual, 0), '', `about ${money(inc.monthly, 0)} a month on what you hold now`),
      tile('Received, last 12 months', money(inc.received_ttm, 0), '', 'dividends, in-lieu and return of capital'),
      tile('Next 30 days', money(in30.reduce((a, u) => a + u.amount, 0), 0), '', nextPay ? `${in30.length} payment${in30.length === 1 ? '' : 's'}; next ${nextPay.symbol} on ${shortDate(nextPay.pay)}` : 'nothing in the next two months'),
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
    const mi = (m.costs || {}).ttm || {}, pg = m.premium_goal;
    page.append(h('h2', { class: 'section-title', text: 'All income' }),
      h('p', { class: 'sub', text: 'Dividends, the premium from options you sell and what the margin loan costs, together.' }));
    page.append(h('div', { class: 'grid g4' },
      tile('All income, next 12 months', smoney(n12.net, 0), tone(n12.net), n12.selling ? 'dividends, option premium at last year’s pace, less today’s loan interest' : 'dividends less today’s loan interest'),
      tile('Option premium, last 12 months', smoney(n12.options_ttm || 0, 0), tone(n12.options_ttm), 'kept on contracts sold and closed'),
      tile('Margin interest, last 12 months', money(mi.margin_interest || 0, 0), mi.margin_interest ? 'down' : '', isNum(n12.interest) && n12.interest ? `about ${money(-n12.interest, 0)} over the next 12 at today’s loan` : 'what the loan cost'),
      pg && pg.goal ? tile('Premium goal this week', `${money(pg.so_far, 0)} of ${money(pg.goal, 0)}`, pg.so_far >= pg.goal ? 'up' : '', `over it ${pg.hit} of the last ${pg.of} weeks`)
        : tile('Dividends against interest', isNum(n12.interest) && n12.interest ? `${(inc.annual / -n12.interest).toFixed(1)}x` : '-', '', 'what dividends pay for each dollar of interest')));
    if (pg && (m.sells_options || pg.goal)) page.append(h('section', { class: 'block grid g2', style: 'align-items:start' }, goalCard(m, false), (() => {
      const c2 = h('div', { class: 'chart' }), c3 = h('div', { class: 'chart' });
      requestAnimationFrame(() => {
        barChart(c2, { months: rec.map((r) => r.month), values: optv, colorFn: (v) => (v >= 0 ? 'var(--up)' : 'var(--down)'), name: 'Premium kept', fmt: smoney, toneTip: true, height: 170 });
        barChart(c3, { months: rec.map((r) => r.month), values: intv.map((v) => -v), color: 'var(--down)', name: 'Interest', height: 170 });
      });
      return h('div', { style: 'display:grid;gap:14px;min-width:0' }, card('Options sold, by month', c2), card('Margin interest paid, by month', c3));
    })()));
    else {
      const c2 = h('div', { class: 'chart' }), c3 = h('div', { class: 'chart' });
      page.append(h('section', { class: 'block grid g2' }, card('Options sold, by month', c2), card('Margin interest paid, by month', c3)));
      requestAnimationFrame(() => {
        barChart(c2, { months: rec.map((r) => r.month), values: optv, colorFn: (v) => (v >= 0 ? 'var(--up)' : 'var(--down)'), name: 'Premium kept', fmt: smoney, toneTip: true, height: 180 });
        barChart(c3, { months: rec.map((r) => r.month), values: intv.map((v) => -v), color: 'var(--down)', name: 'Interest', height: 180 });
      });
    }
    const yrs = inc.by_year || [];
    const ybox = h('div', { class: 'chart' });
    const yrows = yrs.filter((b) => b.dividends || b.options || b.interest || b.kind === 'projected');
    page.append(h('section', { class: 'block grid g2' },
      card('Income by year', h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: `Past years are what came in. ${new Date().getFullYear()} is so far plus the rest of the year at today’s pace; later years are projected from today’s holdings with each one’s own dividend growth, ${n12.selling ? 'option premium at the last 12 months’ pace' : 'no option premium (selling options is off)'}, and interest on today’s loan${n12.margin_rate ? ` (about ${pct(n12.margin_rate, 1)} a year)` : ''}.` }), ybox),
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
        ['Per year', spct(p.annual), spct(voo.annual), spct(q.annual), spct(m2b.annual)],
        ...(p.bench.M2 ? [['Per year, above M2', over(p.annual), over(voo.annual), over(q.annual), '']] : []),
        ['Ending value with the same deposits', money(p.final, 0), money(voo.final, 0), money(q.final, 0), money(m2b.final, 0)],
        ['Sharpe ratio', fx(p.stats.sharpe), fx(voo.stats && voo.stats.sharpe), fx(q.stats && q.stats.sharpe)],
        ['Sortino ratio', fx(p.stats.sortino), fx(voo.stats && voo.stats.sortino), fx(q.stats && q.stats.sortino)],
        ['Volatility per year', pct(p.stats.vol), pct(voo.stats && voo.stats.vol), pct(q.stats && q.stats.vol)],
        ['Largest drop from a high', pct(p.stats.max_dd), pct(voo.stats && voo.stats.max_dd), pct(q.stats && q.stats.max_dd)],
        ['Best day', spct(p.stats.best_day, 2), spct(voo.stats && voo.stats.best_day, 2), spct(q.stats && q.stats.best_day, 2)],
        ['Worst day', spct(p.stats.worst_day, 2), spct(voo.stats && voo.stats.worst_day, 2), spct(q.stats && q.stats.worst_day, 2)]];
      function fx(v) { return isNum(v) ? v.toFixed(2) : '-'; }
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
            p.note ? h('p', { class: 'note', text: p.note }) : null)),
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
    const cell = (raw, score) => h('div', { class: 'dcell' }, h('span', { text: raw }), isNum(score) ? (() => { const b = h('b', { class: 'mono', text: score.toFixed(0) }); b.style.background = doomColor(score); return b; })() : null);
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
    const b = d.base, eps = d.episodes || [];
    const epCard = h('div', { class: 'card' }, ht(`After the score first reached ${Math.round(now.score)}`, 'After the score first reached'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: b ? `${b.count} times since 2010 (counting a new time only after 40 trading days below it). Before turning, the S&P 500 fell a median ${pct(-b.median_further_drop, 1)} more, worst ${pct(-b.worst_further_drop, 1)}, and the low came a median ${Math.round(b.median_days_to_low)} trading days later. Three months on it was a median ${spct(b.median_3m, 1)}; a year on, higher ${b.up_12m} of ${b.n_12m} times (median ${spct(b.median_12m, 1)}). Past results only, not a forecast.` : 'Not enough history at this level.' }),
      table([
        { label: 'First reached', get: (e) => shortDate(e.date) + (e.complete ? '' : ' (still going)') },
        { label: 'What it was', get: (e) => h('span', { class: 'dim', text: e.name || '' }) },
        { label: 'Score then', r: true, get: (e) => e.score.toFixed(0) },
        { label: 'Highest in 6 months', r: true, get: (e) => `${e.peak_score.toFixed(0)} on ${shortDate(e.peak_date)}` },
        { label: 'S&P 500 fell further', r: true, sort: (e) => Math.min(e.further_drop, 0), cls: (e) => (e.further_drop < -0.0005 ? 'down' : ''), get: (e) => (e.further_drop < -0.0005 ? spct(e.further_drop, 1) : 'none') },
        { label: 'Days to low', r: true, m: true, get: (e) => String(e.days_to_low) },
        { label: '3 months later', r: true, cls: (e) => tone(e.fwd['63']), get: (e) => (isNum(e.fwd['63']) ? spct(e.fwd['63'], 1) : '-') },
        { label: '1 year later', r: true, cls: (e) => tone(e.fwd['252']), get: (e) => (isNum(e.fwd['252']) ? spct(e.fwd['252'], 1) : '-') }], [...eps].reverse()));
    const pk = d.peaks || [];
    const pkCard = h('div', { class: 'card' }, ht('Every panic since 2010'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: 'The most fearful day of each stretch at 80 or above, what was going on, and what the S&P 500 did after it.' }),
      table([
        { label: 'Day', get: (x) => shortDate(x.date) },
        { label: 'What it was', get: (x) => h('span', { class: 'dim', text: x.name || '' }) },
        { label: 'Score', r: true, get: (x) => x.score.toFixed(0) },
        { label: '3 months later', r: true, cls: (x) => tone(x.fwd['63']), get: (x) => (isNum(x.fwd['63']) ? spct(x.fwd['63'], 1) : '-') },
        { label: '1 year later', r: true, cls: (x) => tone(x.fwd['252']), get: (x) => (isNum(x.fwd['252']) ? spct(x.fwd['252'], 1) : 'not yet') }], [...pk].reverse()));
    const how = h('div', { class: 'card' }, h('h2', { text: 'How the score works' }),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 8px', text: 'Thirteen readings, each turned into 0 to 100 where 100 is the most fear. CNN Fear & Greed and Crypto Fear & Greed are already 0 to 100, so they are flipped. Every other reading is ranked against every trading day since 2010: a VIX higher than on 89% of those days scores 89. Readings are averaged inside their group, and the groups are weighted Fear 40%, Price damage 30%, Valuation 15%, Crypto 15%. Before 2021 CNN’s readings do not exist, so those days use the rest.' }),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:0', text: 'Sources: Yahoo (VIX, 3-month VIX, S&P 500, Nasdaq-100, Bitcoin), CNN Fear & Greed with its put/call and junk bond readings, alternative.me Crypto Fear & Greed, multpl.com and worldperatio.com P/E. Refreshed every 30 minutes while the market is open.' }));
    fill(box, top, h('div', { class: 'block' }, histCard), h('div', { class: 'block' }, cmpCard), h('div', { class: 'block' }, epCard), h('div', { class: 'block grid g2 stack' }, pkCard, how));
    const dates = hs.dates.slice(i0), vals = hs.score.slice(i0), spx = hs.spx.slice(i0);
    requestAnimationFrame(() => lineChart(chartBox, { dates, series: [{ name: 'Doom score', color: 'var(--s-doom)', values: vals }], yrange: [0, 100],
      yfmt: (v) => v.toFixed(0), fmt: (v) => (isNum(v) ? v.toFixed(0) : '-'), height: 260, label: 'Doom score over time',
      bands: [{ lo: 80, hi: 100, fill: 'rgba(229,72,77,0.10)' }], refs: [{ y: now.score }],
      titleFmt: (dd) => longDate(dd), extraTip: (i) => [{ label: 'S&P 500', value: isNum(spx[i]) ? spx[i].toLocaleString('en-US', { maximumFractionDigits: 0 }) : '-' }],
      markers: marks.filter((mk) => mk.date >= dates[0]).map((mk) => ({ date: mk.date, value: mk.score, color: 'var(--gold)', label: mk.name, text: mk.score.toFixed(0) })) }));
  }

  // ---- Assets dashboard: Glory Days Net Worth (analytics._glory) and the assets chart ---------------------------------
  function assetsPage(page, m) {
    page.classList.add('wide');
    const g = m.glory, hs = m.history;
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', { text: 'Assets dashboard' }),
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
    const dq = (r) => { const d = r.qty - r.qty_high; return (d > 0 ? '+' : '−') + qty(Math.abs(d)) + (r.symbol.endsWith('-USD') ? '' : ' sh'); };
    const moveList = (title, list) => h('div', { class: 'gmoves' }, h('div', { class: 'faint', style: 'font-size:12.5px;margin-bottom:4px', text: title }),
      list.length ? list.map((r) => h('div', { class: 'kv' }, h('span', {}, h('b', { class: 'sym', text: sym(r.symbol) }), h('span', { class: 'faint', text: ' ' + dq(r) + (r.qty < 1e-9 ? ', all of it' : '') })),
        h('span', { class: 'mono ' + tone(r.change), text: smoney(r.change, 0) }))) : h('div', { class: 'faint', style: 'font-size:13px', text: 'None' }));
    const glory = h('div', { class: 'card panel' },
      h('div', { class: 'panel-head' }, ht('Glory Days Net Worth'), h('span', { class: 'tag', text: `${day} prices` })),
      h('div', { class: 'gnum mono', text: money(g.now, 0) }),
      h('div', { class: 'gline' }, h('span', { class: 'mono ' + tone(g.trading), text: smoney(g.trading, 0) }), ` from buying and selling since your ${day} high, at that day’s prices`),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:4px 0 10px', text: `If every holding went back to its ${day} price, net worth would be ${money(g.now, 0)}, ${money(g.now - g.net_worth, 0)} more than today’s ${money(g.net_worth, 0)}.` }),
      h('div', { class: 'legend' }, series.map((sr) => h('span', {}, mkKey(sr.color), sr.name)), h('span', {}, h('i', { class: 'dash' }), `Your high plus money added since, ${money(g.start, 0)}`)),
      box,
      h('div', { class: 'legend', style: 'margin:6px 0 2px' }, h('span', { class: 'faint', text: 'Each day’s change, bars under the chart:' }),
        h('span', {}, mkKey('var(--bar-up)'), 'bought or added'), h('span', {}, mkKey('var(--bar-down)'), 'sold')),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:0 0 12px', text: `Your holdings each day at the price they traded for on ${longDate(hd)}, the day of your highest net worth (${money(g.high, 0)}), plus that day’s cash and loan. Price moves don’t change it. Buying adds the gain the new shares would make on the way back to that price; selling takes it away. Money and shares added or taken out count as if they were there on ${day}, so the line moves only when you buy or sell, collect dividends or pay interest.` + (g.missing.length ? ` ${g.missing.join(', ')} had no price on ${day} and count${g.missing.length === 1 ? 's' : ''} at today’s price.` : '') + ' Today’s trades come from the broker’s share counts at live prices until the activity rows arrive.' }),
      h('div', { class: 'abreak' },
        cell(`Net worth on ${day}`, g.high, 'your high'),
        cell('Money in or out since', g.money_in, 'shares and coins at that day’s prices', ''),
        cell('Buying and selling', g.trading, 'with dividends, interest and options', tone(g.trading)),
        cell('Glory Days Net Worth', g.now, 'now')),
      h('div', { class: 'gmovesrow' }, moveList(`Added since ${day}, at that day’s prices`, adds), moveList(`Sold since ${day}, at that day’s prices`, cuts)));
    requestAnimationFrame(() => lineChart(box, { dates, series, fmt: (v) => money(v, 0), height: (tier() >= 2 ? 300 : 230) + 70, label: 'Glory Days Net Worth since the high',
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
      { label: 'Holding', key: 'symbol', get: (r) => h('span', {}, h('b', { class: 'sym', text: sym(r.symbol) }), r.qty < 1e-9 ? h('span', { class: 'faint', text: ' sold' }) : null) },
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

  // ---- Customize: a chat where Claude changes the program (fin/agent.py) -------------------------------------------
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

  async function customizePage(page) {
    page.classList.add('wide');
    const C = CHAT, gen = ++C.gen;
    if (C.ctl) C.ctl.abort();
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
    const paintMsgs = () => {
      const st = C.st, wasEnd = stick || !C.nodes.size;
      if (!C.order.length) {
        C.nodes.clear();
        fill(msgs, h('div', { class: 'cempty' },
          h('h2', { text: st && !st.available ? 'Claude Code was not found' : 'What should change?' }),
          h('p', { class: 'dim', text: st && !st.available ? 'The claude command is not on this machine. Install Claude Code and sign in, then reload.' : 'Ask for a change, a fix or an explanation. Paste a screenshot, drop in a file, or start from one of these.' }),
          h('div', { class: 'chips', style: 'justify-content:center' }, QUICK.map(([l, t]) => h('button', { class: 'chip', type: 'button', text: l, onclick: () => { box.value = t; grow(); saveDraft(); box.focus(); } })))));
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
    const box = h('textarea', { rows: 1, placeholder: 'Ask for a change, or paste a screenshot', 'aria-label': 'Message to Claude' });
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
    const modelSel = h('select', { 'aria-label': 'Model', title: 'Model' });
    const effortSel = h('select', { 'aria-label': 'Effort', title: 'How hard Claude thinks before it answers' });
    const webBtn = h('button', { class: 'chip tog', type: 'button', title: 'Let Claude search the web and read pages' }, ci(CI.globe), 'Web');
    const shellBtn = h('button', { class: 'chip tog', type: 'button', title: 'Let Claude run commands on this machine' }, ci(CI.term), 'Commands');
    modelSel.addEventListener('change', () => act({ model: modelSel.value }));
    effortSel.addEventListener('change', () => act({ effort: effortSel.value }));
    webBtn.addEventListener('click', async () => { const on = !(C.st && C.st.web); if (await act({ web: on })) { C.st.web = on; paintBar(); } });
    shellBtn.addEventListener('click', async () => {
      const on = !(C.st && C.st.shell);
      if (on && !window.confirm('Turn commands on?\n\nClaude gets a shell on this machine. A shell is not held back by the file rules: it can run anything your user account can, and that includes reading the data folder (your database and brokerage key). Its rules tell it not to, but nothing else stops it.\n\nLeave this off unless a job needs it.')) return;
      if (await act({ shell: on })) { C.st.shell = on; paintBar(); }
    });
    const hint = h('div', { class: 'faint cx-hint' });
    const paintBar = () => {
      const st = C.st;
      if (!st) return;
      const names = { haiku: 'Haiku (fastest)', sonnet: 'Sonnet', opus: 'Opus', fable: 'Fable (most capable)' };
      if (modelSel.dataset.sig !== st.models.join()) { fill(modelSel, ...st.models.map((k) => h('option', { value: k, text: names[k] || k }))); modelSel.dataset.sig = st.models.join(); }
      if (!effortSel.options.length) fill(effortSel, ...[['', 'Effort: default'], ['low', 'Effort: low'], ['medium', 'Effort: medium'], ['high', 'Effort: high']].map(([v, t]) => h('option', { value: v, text: t })));
      if (document.activeElement !== modelSel) modelSel.value = st.model;
      if (document.activeElement !== effortSel) effortSel.value = st.effort || '';
      webBtn.classList.toggle('on', st.web); webBtn.setAttribute('aria-pressed', String(st.web));
      shellBtn.classList.toggle('on', st.shell); shellBtn.setAttribute('aria-pressed', String(st.shell));
      const here = st.busy && st.running === C.id, elsewhere = st.busy && !here;
      stopBtn.hidden = !here;
      sendBtn.disabled = !st.available || !st.enabled || elsewhere;
      sendBtn.title = here ? 'Send when Claude finishes this one' : 'Send';
      hint.textContent = elsewhere ? 'Claude is working in another chat.' : here ? 'Claude is working. A message sent now waits its turn.'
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
        if (was && was.busy && !st.busy && document.hidden) { CHAT.title = CHAT.title || document.title; document.title = 'Claude is done · Basis'; }
      }
    }

    // ---- the page ----
    const drop = h('div', { class: 'cx-drop', hidden: true }, h('div', {}, ci(CI.clip), 'Drop to attach'));
    const compose = h('div', { class: 'cx-compose' }, tray, box, pick);
    // on a phone the model and effort pickers fold behind this button
    const optBtn = h('button', { class: 'cbtn cx-opt', type: 'button', title: 'Model and effort', 'aria-label': 'Model and effort', 'aria-expanded': 'false',
      onclick: () => { const on = compose.classList.toggle('opts'); optBtn.setAttribute('aria-expanded', String(on)); optBtn.classList.toggle('on', on); } }, ci(CI.tune));
    compose.append(h('div', { class: 'cx-row' }, attachBtn, webBtn, shellBtn, optBtn, modelSel, effortSel, h('span', { class: 'sp' }), stopBtn, sendBtn));
    const main = h('div', { class: 'card cx-main' },
      h('div', { class: 'cx-bar' }, title, chatSel, newBtn),
      h('div', { class: 'cx-scroll' }, msgs, jump),
      h('div', { class: 'cx-foot' }, note, compose, hint),
      drop);
    let depth = 0;
    const hasFiles = (e) => e.dataTransfer && [...(e.dataTransfer.types || [])].includes('Files');
    main.addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth++; drop.hidden = false; });
    main.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
    main.addEventListener('dragleave', () => { depth = Math.max(0, depth - 1); if (!depth) drop.hidden = true; });
    main.addEventListener('drop', (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth = 0; drop.hidden = true; addFiles(e.dataTransfer.files); });
    const how = h('details', { class: 'card cx-side-card cx-how' }, h('summary', {}, h('h2', { text: 'How this works' })),
      h('ul', { class: 'chow' },
        h('li', { text: 'Each message runs Claude Code on this machine, signed in as you, on your own Claude subscription.' }),
        h('li', { text: 'Paste, drop or attach screenshots, PDFs and text files. Images are scaled down to what Claude can see before they are sent.' }),
        h('li', { text: 'Claude can read and edit the program’s files, and nothing outside its folder. The data folder (your database and brokerage key) is closed to those tools.' }),
        h('li', { text: 'Web lets it search and read pages. Commands gives it a shell on this machine, which is not held back by the file rules, so it is off unless you turn it on.' }),
        h('li', { text: 'Before every message the program’s files are copied aside. Each change shows its diff and has an Undo button.' }),
        h('li', { text: 'The app checks the code after each change. A change that does not parse goes back to Claude to fix, and is undone if it still fails.' }),
        h('li', { text: 'Changes to the page show after a reload. Changes to server code need Restart to apply; if the server does not come back, the change is undone.' }),
        h('li', {}, 'If a change breaks this page, open ', h('a', { href: '/recover', text: '/recover' }), ' to undo it.')),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:10px 0 0', text: 'The rules Claude follows are in agent/RULES.md. You can ask it to show them.' }));
    how.open = (function () { try { return localStorage.getItem('basis.chatHow') === 'open'; } catch (e) { return false; } })();
    how.addEventListener('toggle', () => { try { localStorage.setItem('basis.chatHow', how.open ? 'open' : 'closed'); } catch (e) { /* no storage */ } });
    const root = h('div', { class: 'cx' }, main,
      h('div', { class: 'cx-side' },
        h('div', { class: 'card cx-side-card' }, h('div', { class: 'panel-head' }, h('h2', { text: 'Chats' }), h('button', { class: 'btn small', type: 'button', onclick: () => openChat(null) }, 'New chat')), chatList),
        limits, how));
    page.append(h('div', { class: 'head cx-head' }, h('div', {}, h('h1', { text: 'Customize' }),
      h('p', { class: 'sub', text: 'Ask Claude to change, fix or explain this program. It works on the program’s own files, on your Claude subscription.' }))), root);
    paintTray(); grow();
    loop();
  }

  // ---- the desktop program: first run, updates, links (server.py first_run_state, fin/update.py, basis.pyw) ----------
  const APP = () => (ST.model && ST.model.app) || { mode: 'server', ready: true, alerts: true };
  // sign-in pages open in the computer's own browser, not in the app's window
  const openLink = async (url) => {
    try { const r = await api('/api/open', { json: { url } }); if (!r.opened) window.open(r.url || url, '_blank', 'noopener'); }
    catch (e) { window.open(url, '_blank', 'noopener'); }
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
      const synced = st.ready || job.done;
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
              if (await post('/api/snaptrade/keys', { client_id: cid.value, consumer_key: key.value })) { W.editKeys = false; W.key = ''; }
              tick();
            } }))),
          h('p', { class: 'faint', style: 'font-size:12.5px;margin:10px 0 0', text: 'The key is saved on this computer only (on Windows it is encrypted for your Windows account) and is sent nowhere except to SnapTrade. One key can serve more than one copy of Basis: brokerages you linked with it before show up here as already linked.' }), msg);
      }
      // 2. a brokerage
      let s2;
      if (!keys) s2 = stepCard(2, 3, 'Link a brokerage', 'wait');
      else if (synced) s2 = stepCard(2, 3, 'Your brokerage', 'done', h('p', { class: 'dim', text: `${st.accounts} account${st.accounts === 1 ? '' : 's'} linked and read.` }));
      else {
        const connect = h('button', { class: 'btn' + (linked.length ? '' : ' primary'), type: 'button', text: linked.length ? 'Link another' : 'Link a brokerage', onclick: async () => {
          connect.disabled = true;
          const r = await post('/api/snaptrade/connect', {});
          if (r) { W.opened = true; openLink(r.url); }
          tick();
        } });
        s2 = stepCard(2, 3, 'Link a brokerage', 'now',
          h('p', { text: 'SnapTrade opens in your browser. Pick your broker and sign in on the broker’s own page. Basis never sees that password and can only read: it cannot trade or move money.' }),
          linked.length ? h('div', { class: 'wlinked' }, linked.map((c) => h('div', {}, ci(CI.check), h('span', { text: `${c.broker} is linked` })))) : null,
          W.opened && !linked.length ? h('p', { class: 'wwait' }, h('i'), 'Waiting for the link. Finish in your browser, then come back: this page notices by itself.') : null,
          st.error ? h('p', { class: 'down', style: 'font-size:13.5px', text: st.error }) : null,
          job.running ? h('p', { class: 'wwait' }, h('i'), job.step) : null,
          job.running && job.waiting ? h('button', { class: 'btn small', type: 'button', text: 'Continue without waiting', onclick: async () => { await post('/api/first-run', { action: 'skip-wait' }); tick(); } }) : null,
          job.running && job.waiting ? h('p', { class: 'faint', style: 'font-size:12.5px;margin:6px 0 0', text: 'If you go on now, the holdings SnapTrade has not finished show from today until it is done; Basis then fills in the past by itself.' }) : null,
          job.error && !job.running ? h('p', { class: 'down', style: 'font-size:13.5px', text: job.error }) : null,
          h('div', { class: 'cbtns', style: 'margin-top:12px' }, job.running ? null : connect,
            linked.length && !job.running ? h('button', { class: 'btn primary', type: 'button', text: job.error ? 'Try again' : 'Continue', onclick: async () => { await post('/api/first-run', { action: 'sync' }); tick(); } }) : null), msg);
      }
      // 3. Claude, optional
      let s3;
      if (!synced) s3 = stepCard(3, 3, 'Connect Claude (optional)', 'wait');
      else {
        const done = async (value) => { await post('/api/first-run', { action: 'agent', value }); ST.welcome = false; ST.wz = null; document.body.classList.remove('setup'); await load(true); go('/'); };
        const cmd = 'irm https://claude.ai/install.ps1 | iex';
        s3 = stepCard(3, 3, 'Connect Claude (optional)', 'now',
          h('p', { text: 'Basis has a Customize page where Claude changes the program for you: add a metric, fix something, recolor a chart. It runs Claude Code on this computer, on your own Claude subscription. Nothing about your accounts is sent to it unless you paste it into that chat yourself.' }),
          st.agent.available
            ? h('div', { class: 'wlinked' }, h('div', {}, ci(CI.check), h('span', { text: `Claude Code is installed${st.agent.version ? ' (' + st.agent.version + ')' : ''}. If it is signed in, Customize is ready.` })))
            : h('div', {},
              h('ol', { class: 'wlist' },
                h('li', {}, 'Install Claude Code. In PowerShell:', codeBox(cmd, 'PowerShell')),
                h('li', {}, 'Run ', h('code', { text: 'claude' }), ' once in a terminal and sign in. It needs a paid Claude plan or a Console account.'),
                h('li', { text: 'Come back and press Check again.' })),
              h('button', { class: 'btn small', type: 'button', text: 'Check again', onclick: tick })),
          h('div', { class: 'cbtns', style: 'margin-top:14px' },
            h('button', { class: 'btn primary', type: 'button', text: 'Open Basis', onclick: () => done(st.agent.available ? 'ready' : 'skipped') }),
            st.agent.available ? null : h('span', { class: 'faint', style: 'font-size:12.5px;align-self:center', text: 'You can do this later from the Customize page.' })));
      }
      const check = h('details', { class: 'wcheck' }, h('summary', { text: 'Want to check the program before you give it a key?' }),
        h('p', { class: 'dim', text: 'Basis is plain source code on your computer, and nothing in it is hidden. Open its folder in Claude Code or another coding agent and paste this:' }),
        codeBox(SECURITY_PROMPT, 'prompt'),
        h('p', { class: 'faint', style: 'font-size:12.5px;margin:8px 0 0', text: 'The program folder: ' + st.folder }));
      check.open = !!W.checkOpen;
      check.addEventListener('toggle', () => { W.checkOpen = check.open; });
      const active = document.activeElement, keep = active && box.contains(active) && active.matches('input') ? active.getAttribute('aria-label') : null;
      fill(box, h('div', { class: 'whero' }, h('img', { src: '/static/icon.svg', alt: '', width: 56, height: 56 }),
        h('div', {}, h('h1', { text: 'Welcome to Basis' }), h('p', { class: 'sub', text: 'Three steps: a key, a brokerage, and (if you want it) Claude. Everything stays on this computer.' }))),
        check, s1, s2, s3, h('p', { class: 'faint wfoot', text: `Basis ${st.version}` }));
      if (keep) { const again = box.querySelector(`input[aria-label="${keep}"]`); if (again) again.focus(); }
    };
    let last = '';
    async function tick() {
      if (!live()) return;
      const st = await api('/api/first-run').catch(() => null);
      if (!st || !live()) return;
      const sig = JSON.stringify([st.has_keys, st.connections, st.job, st.ready, st.agent, st.error, W.msg, W.editKeys, W.opened]);
      if (sig !== last) { last = sig; paint(st); }
    }
    await tick();
    const loop = setInterval(() => { if (!live()) { clearInterval(loop); return; } if (!box.querySelector('input:focus')) tick(); }, 3000);
  }
  // updates: a button in the top bar when a newer version is out, and a note after one was installed
  const updateBtn = $('#updateBtn');
  async function checkUpdate() {
    if (APP().mode !== 'desktop') return;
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
  function goCard(title) {
    go('/settings');
    let n = 0;
    const t = setInterval(() => {
      const el = [...document.querySelectorAll('.card h2')].find((x) => (x.childNodes[0] || {}).textContent === title);
      if (!el && ++n < 50) return;
      clearInterval(t);
      if (!el) return;
      const c = el.closest('.card');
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
    const count = groups.reduce((s, g) => s + g.items.length, 0);
    const prev = document.activeElement;
    const close = () => {
      ov.remove(); document.removeEventListener('keydown', esc);
      api('/api/whatsnew', { json: { version } }).catch(() => null);
      if (ST.update && ST.update.last && !ST.update.last.seen && ST.update.last.to === version) api('/api/update', { json: { action: 'dismiss' } }).then(checkUpdate).catch(() => null);
      if (prev && prev.focus) prev.focus();
    };
    const esc = (e) => { if (e.key === 'Escape') close(); };
    const way = (it) => {
      if (it.act === 'notify') {
        if (notesOn()) return h('span', { class: 'wnon', text: 'On' });
        return h('button', { type: 'button', class: 'wnlink', text: it.label + ' →', onclick: async (e) => { e.currentTarget.disabled = true; if (await setNotes(true)) fill(e.currentTarget.parentNode, h('span', { class: 'wnon', text: 'On' })); else e.currentTarget.disabled = false; } });
      }
      if (it.on && !m[it.on]) return h('button', { type: 'button', class: 'wnlink', text: 'Turn it on in Data and settings →', onclick: () => { close(); goCard(it.card); } });
      if (it.href) return h('button', { type: 'button', class: 'wnlink', text: it.label + ' →', onclick: () => { close(); go(it.href); } });
      if (it.card) return h('button', { type: 'button', class: 'wnlink', text: it.label + ' →', onclick: () => { close(); goCard(it.card); } });
      return null;
    };
    const item = (it) => h('div', { class: 'wnitem' }, h('b', { text: it.title }), h('p', { text: it.text }),
      h('div', { class: 'wnways' }, way(it), it.site ? h('a', { class: 'wnsite', href: it.site[1], target: '_blank', rel: 'noopener', text: it.site[0] }) : null));
    const x = h('button', { type: 'button', class: 'wnx', 'aria-label': 'Close', title: 'Close', onclick: close }, '\u00d7');
    const panel = h('div', { class: 'wnp', tabindex: '-1' },
      h('div', { class: 'wnhead' }, h('div', {}, h('span', { class: 'wneye', text: auto ? 'Just updated' : 'What\u2019s new' }), h('h2', { id: 'wnTitle', text: `Basis ${version}` }),
        h('p', { text: `${count} new things since ${n.from}. Each one opens from here.` })), x),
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
    const fresh = !!(u.last && !u.last.seen && !u.available && !u.installer_only) && !(wnMod && wnMod.NOTES[u.last.to]);
    const out = (u.available || u.installer_only) && u.popup_closed !== u.latest && !u.busy;
    if (!u.supported || !(fresh || out)) { upPop.hidden = true; return; }
    const x = h('button', { type: 'button', class: 'uppop-x', 'aria-label': 'Close', title: 'Close' }, '\u00d7');
    x.addEventListener('click', async () => {
      upPop.hidden = true;
      await api('/api/update', { json: fresh ? { action: 'dismiss' } : { action: 'popup', version: u.latest } }).catch(() => null);
      checkUpdate();
    });
    fill(upPop, h('div', { class: 'uppop-head' }, h('i'), h('b', { text: fresh ? `Basis updated to ${u.last.to}` : `Basis ${u.latest} is out` }), x),
      h('p', { text: fresh ? `You were on ${u.last.from}. Your data and settings are as they were.` : `You have ${u.current}. Updating takes under a minute, keeps your data, and puts the old version back if the new one does not start.` }),
      h('div', { class: 'cbtns' }, h('button', { type: 'button', class: 'btn small primary', text: fresh ? 'What changed' : 'See what’s new', onclick: openUpdate })));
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
            files.length ? h('button', { class: 'btn small primary', type: 'button', text: 'Ask Claude to bring them back', onclick: async () => {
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
            'The update replaces them. Your versions are saved first, inside the program folder, and the Customize chat can bring your changes back afterwards.',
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
  // the last card in Settings: version, updates, where things are, and who made it
  async function aboutCard(box) {
    const [u, f] = await Promise.all([api('/api/update').catch(() => null), api('/api/first-run').catch(() => null)]);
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
      f ? kv('Program folder', f.folder) : null, f && f.data_folder ? kv('Your data', f.data_folder) : null,
      u && u.supported ? h('div', { style: 'margin-top:12px' },
        h('label', { class: 'check' }, auto, ' Look for new versions (asks GitHub twice a day, sends nothing about you)'),
        h('div', { style: 'display:flex;gap:12px;align-items:center;margin-top:10px;flex-wrap:wrap' },
          h('button', { class: 'btn small', type: 'button', text: 'Check now', onclick: async () => {
            msg.textContent = 'Checking';
            const r = await api('/api/update', { json: { action: 'check' } }).catch((e) => ({ error: e.message }));
            ST.update = r; await checkUpdate();
            msg.textContent = r.error ? 'Could not check: ' + r.error : r.available || r.installer_only ? `Version ${r.latest} is out.` : 'You have the newest version.';
            if (r.available || r.installer_only) openUpdate();
          } }), msg))
        : h('p', { class: 'faint', style: 'font-size:12.5px;margin:10px 0 0', text: u && u.mode === 'server' ? 'This copy runs from its source on a server and is updated there.' : 'This copy runs from its source and is updated with git.' }),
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
    window.addEventListener('pagehide', () => { try { fetch('/api/bye', { keepalive: true, headers: { 'X-Requested-With': 'finance' } }); } catch (e) { /* closing anyway */ } });
    checkUpdate();
    setTimeout(checkUpdate, 90e3);                // the program asks GitHub just after it starts: catch that answer
    setInterval(checkUpdate, 600e3);
  }

  // ---- Doom dashboard (fin/dip.py, fin/doom.py cycles) ---------------------------------------------------------
  async function doomPage(page) {
    page.classList.add('wide');
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', { text: 'Doom dashboard' }),
      h('p', { class: 'sub', text: 'Doom cycles from start to peak to calm, your war chest and liquidation line, and where the numbers say to buy the dip while one is on.' })),
      h('a', { class: 'more', href: '/market', text: 'Doom score details' })));
    const body = h('div', {}, loadingView('Reading the doom cycle, your margin and the dip analysis'));
    page.append(body);
    if (!ST.dip || Date.now() - ST.dip.at > 120e3) {
      const d = await api('/api/dip').catch((e) => ({ error: e.message }));
      ST.dip = { d, at: Date.now() };
    }
    if (ST.page !== 'doom' || !body.isConnected) return;
    const d = ST.dip.d;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    const cyc = d.cycle || {}, cur = cyc.current, rules = cyc.rules || {}, es = cyc.era_stats;
    const kv = (a, v, cls) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', { class: cls || '', text: v }));
    // 1. the cycle
    const phases = ['Rising', 'Peaking', 'Easing', 'Calming'];
    const stepper = h('div', { class: 'phases' }, [...phases, 'Ended'].map((ph) => h('span', { class: cur && cur.phase === ph ? 'on' : '', text: ph })));
    const cycCard = h('div', { class: 'card' }, h('div', { class: 'panel-head' }, ht('Doom cycle'), h('span', { class: 'tag ' + (cur ? 'bad' : ''), text: cur ? 'On' : 'Standby' })),
      cur ? h('div', {},
        h('div', { class: 'dhead' }, h('div', { class: 'dscore', text: cur.now.toFixed(0) }),
          h('div', {}, h('div', { class: 'dlabel', text: d.label || '' }), h('div', { class: 'faint', style: 'font-size:12px', text: `Peak so far ${doomPeak(cur).toFixed(0)} on ${longDate(doomPeakDate(cur))}` }))),
        stepper,
        h('div', { style: 'margin-top:12px' },
          kv('Started', `${longDate(cur.start)} (${cur.length} trading days)`),
          isNum(cur.high) ? kv('Peak so far', `${cur.high.toFixed(0)}, ${doomPeakHow(cur)}`) : null,
          kv(isNum(cur.high) ? 'Highest close' : 'Peak so far', `${cur.peak.toFixed(0)}, ${cur.days_since_peak === 0 ? 'today' : cur.days_since_peak === 1 ? '1 trading day ago' : cur.days_since_peak + ' trading days ago'}`),
          kv('S&P 500 since the start', spct(cur.spx_from_start, 1), tone(cur.spx_from_start)),
          kv(`Calm days (under ${rules.calm})`, `${cur.calm_days} of ${rules.calm_days}`)),
        es ? h('p', { class: 'dim', style: 'font-size:13px;margin:12px 0 0', text: `The ${es.count} eras since 2010 peaked at a median ${es.median_peak.toFixed(0)}, a median ${Math.round(es.median_days_to_peak)} trading days after they started. The S&P 500’s low came a median ${Math.round(Math.abs(es.median_low_vs_peak))} days from the doom peak, and it fell a median ${pct(-es.median_drop, 1)} from the start of the cycle to its low.` }) : null)
      : h('p', { class: 'dim', text: `No cycle is on. One starts when the doom score reaches ${rules.start}. Score now ${isNum(d.score) ? d.score.toFixed(0) : '-'}.` }),
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: `Rules: a cycle starts at ${rules.start}; its peak is the highest score until it ends; it ends after ${rules.calm_days} trading days in a row under ${rules.calm}. Rising means a new high in the last 3 trading days, Easing means 10 or more points under the peak. A cycle that peaks at ${rules.era} or higher is an era of doom. These rules, and every past cycle, use the closing reading of each day. The peak shown for this cycle is the highest reading at any moment, which can sit above the highest close.` }));
    // 2. margin room
    const mg = d.margin || {}, buf = mg.buffer;
    const marginCard2 = h('div', { class: 'card' }, h('div', { class: 'panel-head' }, ht('Room to buy'), h('a', { class: 'more', href: '/risk', text: 'Margin' })),
      isNum(buf) ? h('div', {},
        h('div', { class: 'mid ' + (buf < 0 ? 'down' : buf < 2000 ? 'warn' : 'up'), text: money(buf, 0) }, h('span', { class: 'dim', style: 'font-size:14px;margin-left:8px', text: 'margin buffer (estimate)' })),
        h('p', { class: 'dim', style: 'font-size:13.5px', text: buf < 0
          ? `Below maintenance by about ${money(-buf, 0)}. Buying on margin adds to that: each $1,000 of a 25% stock adds $250. Room only comes from selling, a deposit, or prices rising.`
          : `Each $1,000 bought on margin uses about $250 of the buffer for a 25% stock (more for the stocks your broker sets higher). About ${money(buf / 0.25, 0)} of 25% stock would use it all.` }),
        mg.crypto ? h('p', { class: 'faint', style: 'font-size:12.5px', text: `Crypto left: ${money(mg.crypto, 0)}. Selling it adds its full value to the buffer.` }) : null)
      : h('p', { class: 'dim', text: 'No margin account.' }));
    // 3. this cycle against past eras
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
    // 4. eras table
    const allEras = [...eras].reverse();
    const eraRows = [...(cur ? [{ ...cur, name: 'This cycle', current: true }] : []), ...allEras];
    const scares = cyc.scares || [];
    const eraCard = h('div', { class: 'card' }, ht(`Eras of doom since 2010 (peak ${rules.era} or higher)`, 'Eras of doom'),
      table([
        { label: 'Era', sort: (e) => e.start, get: (e) => h('div', {}, h('div', { style: e.current ? 'font-weight:600;color:var(--text)' : '', text: e.name || 'Unnamed' }), h('div', { class: 'faint', style: 'font-size:12px', text: `${shortDate(e.start)} to ${e.end ? shortDate(e.end) : 'now'}` })) },
        { label: 'Peak', r: true, get: (e) => h('div', {}, h('div', { class: 'mono', text: e.peak.toFixed(0) }), h('div', { class: 'faint', style: 'font-size:12px', text: shortDate(e.peak_date) })) },
        { label: 'Days to peak', r: true, m: true, get: (e) => String(e.days_to_peak) },
        { label: 'Length', r: true, m: true, get: (e) => `${e.length} days` },
        { label: 'S&P 500 fell', r: true, cls: () => 'down', get: (e) => spct(e.spx_drop, 1) },
        { label: 'S&P low vs doom peak', r: true, m: true, sort: (e) => e.low_vs_peak_days, get: (e) => (e.low_vs_peak_days === 0 ? 'same day' : `${Math.abs(e.low_vs_peak_days)} days ${e.low_vs_peak_days > 0 ? 'after' : 'before'}`) },
        { label: '3 months after peak', r: true, cls: (e) => tone(e.spx_from_peak['63']), get: (e) => (isNum(e.spx_from_peak['63']) ? spct(e.spx_from_peak['63'], 1) : '-') },
        { label: '1 year after peak', r: true, cls: (e) => tone(e.spx_from_peak['252']), get: (e) => (isNum(e.spx_from_peak['252']) ? spct(e.spx_from_peak['252'], 1) : '-') }], eraRows, { limit: 6 + (cur ? 1 : 0), what: 'eras' }),
      h('div', { class: 'line', style: 'margin-top:10px' },
        h('span', { class: 'faint', style: 'font-size:12.5px', text: `Plus ${scares.length} smaller cycles that peaked between ${rules.start} and ${rules.era - 1}.` })));
    // the war chest leads while no cycle is on (build it); in a cycle it follows the cycle (use it)
    const w = d.warchest, liq = w && (ST.model || {}).margin_on ? liquidationCard(w) : null, chest = w ? warChestCard(w, !!cur) : ((ST.model || {}).margin_on ? marginCard2 : null);
    const cycle = h('div', { class: 'grid g2 stack' + (cur ? '' : ' block') }, cycCard, pathCard);
    const parts = cur
      ? [cycle, h('div', { class: 'block' }, chest), liq ? h('div', { class: 'block' }, liq.el) : null, h('div', { class: 'block' }, eraCard), movesBlock()]
      : [chest, liq ? h('div', { class: 'block' }, liq.el) : null, cycle, h('div', { class: 'block' }, eraCard), movesBlock()];
    // 5. the dip analysis
    const on = d.active || ST.dipForce;
    if (!on) {
      parts.push(h('div', { class: 'block card' }, ht('Where to buy the dip'),
        h('p', { class: 'dim', text: `Standby. The full analysis turns on when a doom cycle starts (score ${rules.start}) and stays on until it ends.` }),
        h('button', { class: 'btn', text: 'Run it anyway', onclick: () => { ST.dipForce = true; render(); } })));
    } else parts.push(...dipSections(d));
    parts.push(h('div', { class: 'block card' }, h('h2', { text: 'How the dip score works' }),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 8px', text: 'Each reading is ranked against the same reading for the other stocks here: 100 is the best of the group, 0 the worst. In a crash nearly everything looks cheap against its own past, so the useful question is which looks best right now. Parts: Value 30% (P/E against its own last 3 years, forward P/E, PEG with growth capped at 50%; no positive earnings scores 0), Quality 25% (expected earnings growth, revenue growth, profit margin), Pullback 15% (under the 52-week high), Analysts 15% (rating, price target, ratings rising or falling over 3 months), Strength 15% (3-month return against the S&P 500, and whether it is still falling).' }),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 8px', text: 'Shown but not scored: the P/E you paid (your lots’ cost over the trailing earnings known on each buy date), crowd mood (StockTwits bullish and bearish tags on the latest 30 posts), short interest and insider buying. Funds get no score. The picks leave out anything over 10% of your holdings or with no positive earnings. This is a ranking of today’s numbers, not a forecast: analyst targets lag in a crash, and expected growth can be cut.' }),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:0', text: `Sources: Yahoo Finance (fundamentals, analyst ratings and targets, earnings history), StockTwits. Fundamentals refresh daily, crowd mood every 6 hours. Last update ${d.updated ? new Date(d.updated).toLocaleString() : '-'}.` })));
    fill(body, ...parts);
    requestAnimationFrame(() => lineChart(pathBox, { dates: idx.map(() => '2000-01-01'), series, yrange: [0, 100], yfmt: (v) => v.toFixed(0), fmt: (v) => (isNum(v) ? v.toFixed(0) : '-'),
      height: 260, label: 'Doom cycles by day', ticks: idx.filter((i) => i % (maxLen > 100 ? 40 : 20) === 0).map((i) => [i, `day ${i}`]), titleFmt: (_, i) => `Day ${i}`,
      refs: [{ y: rules.era, color: 'rgba(229,72,77,0.5)' }] }));
    if (liq) requestAnimationFrame(liq.draw);
  }

  // ---- Euphoria dashboard (fin/euphoria.py) -------------------------------------------------------------------------
  async function euphoriaPage(page) {
    page.classList.add('wide');
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', { text: 'Euphoria dashboard' }),
      h('p', { class: 'sub', text: 'The mirror of the Doom score: how hard greed is pushing prices up, what the market looked like at your own highs, and what came after.' })),
      h('a', { class: 'more', href: '/doom', text: 'Doom dashboard' })));
    const body = h('div', {}, loadingView('Scoring every trading day since 2010'));
    page.append(body);
    const d = await getEuph(false).catch((e) => ({ error: e.message }));
    if (ST.page !== 'euphoria' || !body.isConnected) return;
    if (!d || d.error || !d.now) { fill(body, h('div', { class: 'alert', text: (d && d.error) || 'No euphoria score data yet.' })); return; }
    const now = d.now, cyc = d.cycle || {}, rules = cyc.rules || {}, hs = cyc.hindsight, tops = d.tops || [], cur = cyc.current;
    const kv = (a, v, cls) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', { class: cls || '', text: v }));
    const med = (xs) => { const v = xs.filter(isNum).sort((a, b) => a - b); return v.length ? (v.length % 2 ? v[(v.length - 1) / 2] : (v[v.length / 2 - 1] + v[v.length / 2]) / 2) : null; };
    const lastTop = tops.length ? tops[tops.length - 1] : null;
    // 1. today, the scale, the groups, today against past tops
    const top = h('div', { class: 'grid g2 stack' },
      h('div', { class: 'card' }, ht('Euphoria score'), euphHead(d, true), doomGauge(d, 'eu'), doomGroups(d, euphColor),
        h('p', { class: 'dim', style: 'font-size:13.5px;margin:14px 0 0', text: euphLine(d) }), euphGuard(d)),
      h('div', { class: 'card' }, ht('Today against past tops'),
        doomCompare(d, euphColor, lastTop ? [{ name: 'Your last high', date: lastTop.date, score: lastTop.score }] : []),
        h('div', { class: 'dnotes' }, d.marks.map((mk) => h('p', {}, h('b', { text: `${mk.name}. ` }),
          `The score peaked at ${mk.score.toFixed(0)} on ${longDate(mk.date)}. The S&P 500 topped on ${longDate(mk.spx_top)} and fell ${pct(-mk.spx_fall, 1)} by ${longDate(mk.spx_low)}` + (mk.spx_back ? `; it was back above that high on ${longDate(mk.spx_back)}.` : '.'))),
          lastTop ? h('p', {}, h('b', { text: 'Your last high. ' }), `${longDate(lastTop.date)}, with the score at ${lastTop.score.toFixed(0)}. Your portfolio then fell ${pct(-lastTop.fall, 1)} by ${longDate(lastTop.low_date)}.`) : null)));
    // 2. the cycle, and what selling the top would have done
    const phases = ['Rising', 'Peaking', 'Fading', 'Cooling'];
    const cycCard = h('div', { class: 'card' }, h('div', { class: 'panel-head' }, ht('Euphoria cycle'), h('span', { class: 'tag ' + (cur ? 'good' : ''), text: cur ? 'On' : 'Standby' })),
      cur ? h('div', {},
        h('div', { class: 'dhead' }, h('div', { class: 'dscore', text: cur.now.toFixed(0) }),
          h('div', {}, h('div', { class: 'dlabel', text: now.label }), h('div', { class: 'faint', style: 'font-size:12px', text: `Peak so far ${cur.peak.toFixed(0)} on ${longDate(cur.peak_date)}` }))),
        h('div', { class: 'phases eu' }, [...phases, 'Ended'].map((ph) => h('span', { class: cur.phase === ph ? 'on' : '', text: ph }))),
        h('div', { style: 'margin-top:12px' },
          kv('Started', `${longDate(cur.start)} (${cur.length} trading days)`),
          kv('Peak so far', `${cur.peak.toFixed(0)}, ${cur.days_since_peak === 0 ? 'today' : cur.days_since_peak === 1 ? '1 trading day ago' : cur.days_since_peak + ' trading days ago'}`),
          kv('S&P 500 since the start', spct(cur.spx_from_start, 1), tone(cur.spx_from_start)),
          kv(`Cool days (under ${rules.calm})`, `${cur.calm_days} of ${rules.calm_days}`)))
        : h('p', { class: 'dim', text: `No cycle is on. One starts when the score reaches ${rules.start}. Score now ${now.score.toFixed(0)}.` }),
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: `Rules, the mirror of a doom cycle: a cycle starts at ${rules.start}; its peak is the highest score until it ends; it ends after ${rules.calm_days} trading days in a row under ${rules.calm}. Rising means a new high in the last 3 trading days, Fading means 10 or more points under the peak, Cooling means under ${rules.calm}. A cycle that peaks at ${rules.era} or higher is an era of euphoria. Closing readings only.` }));
    const hsCard = h('div', { class: 'card' }, ht('Selling the top, buying the panic'),
      hs ? h('div', {},
        h('div', { class: 'hsbig' }, h('b', { text: `${hs.lower} of ${hs.count}` }), h('span', { text: 'euphoria cycles since 2010 were followed by a Doom peak with the S&P 500 lower than on the day euphoria peaked.' })),
        h('div', { style: 'margin-top:12px' },
          kv('Median, euphoria peak to Doom peak', spct(hs.median_peak_to_peak, 1), tone(hs.median_peak_to_peak)),
          kv('Median time between the two', `${Math.round(hs.median_days)} trading days`),
          kv('Median fall, S&P 500 top to its low', spct(hs.median_top_to_low, 1), 'down'),
          kv('Selling the day a cycle started instead', `lower ${hs.lower_from_start} of ${hs.count}, median ${spct(hs.median_start_to_peak, 1)}`)),
        h('p', { class: 'dim', style: 'font-size:13px;margin:12px 0 0', text: `The day a cycle starts is known at the time; its peak is only known later. Euphoria can also run a long time: the longest cycle lasted ${hs.longest} trading days, from ${longDate(hs.longest_start)}. Buying back is the Doom dashboard's job.` }))
        : h('p', { class: 'dim', text: 'Not enough history yet.' }));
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
        { label: 'Euphoria', r: true, get: (t) => h('div', { class: 'stackr' }, scoreChip(t.score), Math.round(t.max_before) > Math.round(t.score) ? h('div', { class: 'faint', style: 'font-size:11.5px', text: `${t.max_before.toFixed(0)} on ${shortDate(t.max_before_date)}` }) : null) },
        { label: 'What ran hottest', get: (t) => h('span', { class: 'dim', style: 'font-size:12.5px', text: euHot(d, t.hot) }) },
        { label: '3 months before', r: true, m: true, cls: (t) => tone(t.run_up_3m), get: (t) => spct(t.run_up_3m, 0) },
        ...((ST.model || {}).margin_on ? [{ label: 'Leverage', r: true, m: true, get: (t) => (isNum(t.leverage) ? t.leverage.toFixed(2) + 'x' : '-') }] : []),
        { label: 'Then you fell', r: true, get: (t) => h('div', { class: 'stackr' }, h('span', { class: 'down', text: spct(t.fall, 1) }), h('div', { class: 'faint', style: 'font-size:11.5px', text: `by ${shortDate(t.low_date)}` })) },
        { label: 'S&P 500 same days', r: true, m: true, cls: (t) => tone(t.spx_same), get: (t) => spct(t.spx_same, 1) },
        { label: 'Doom in the fall', r: true, m: true, get: (t) => scoreChip(t.doom_peak, doomColor) },
        { label: 'Back above it', r: true, sort: (t) => t.back || '9999-12-31', get: (t) => (t.back ? shortDate(t.back) : `not yet (${spct(t.now_vs_high, 0)})`) }], [...tops].reverse()),
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: 'Euphoria shows the reading on the day, and under it the highest in the month before when that was higher. What ran hottest is the three readings with the highest scores that day.' + ((ST.model || {}).margin_on ? ' Leverage is everything held over your own money across all accounts.' : '') }));
    // 5. every cycle and the panic after it
    const past = [...(cyc.past || [])].reverse();
    const cycRows = [...(cur ? [{ ...cur, name: 'This cycle', current: true }] : []), ...past];
    const cycTable = h('div', { class: 'card' }, ht('Every euphoria cycle since 2010, and the panic after it'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: `Each cycle (from ${rules.start} until it cools), its peak, and the Doom peak that came after it: the S&P 500 on one peak against the other, and its fall from its top to its low.` }),
      table([
        { label: 'Cycle', sort: (e) => e.start, get: (e) => h('div', {}, h('div', { style: e.current ? 'font-weight:600;color:var(--text)' : '', text: e.name || 'Unnamed' }), h('div', { class: 'faint', style: 'font-size:12px', text: `${shortDate(e.start)} to ${e.end ? shortDate(e.end) : 'now'}, ${e.length} days` })) },
        { label: 'Peak', r: true, get: (e) => h('div', { class: 'stackr' }, scoreChip(e.peak), h('div', { class: 'faint', style: 'font-size:11.5px', text: shortDate(e.peak_date) })) },
        { label: 'Hottest at the peak', m: true, get: (e) => h('span', { class: 'dim', style: 'font-size:12.5px', text: euHot(d, e.hot) }) },
        { label: 'Next Doom peak', r: true, get: (e) => (e.next_doom ? h('div', { class: 'stackr' }, scoreChip(e.next_doom.peak, doomColor), h('div', { class: 'faint', style: 'font-size:11.5px;font-family:var(--sans)', text: shortDate(e.next_doom.peak_date) + (e.next_doom.name ? `, ${e.next_doom.name}` : '') })) : 'not yet') },
        { label: 'S&P 500, peak to peak', r: true, cls: (e) => (e.next_doom ? tone(e.next_doom.spx_peak_to_peak) : ''), get: (e) => (e.next_doom ? spct(e.next_doom.spx_peak_to_peak, 1) : '-') },
        { label: 'Top to low', r: true, m: true, cls: () => 'down', get: (e) => (e.next_doom ? spct(e.next_doom.spx_top_to_low, 1) : '-') },
        { label: 'Days between', r: true, m: true, get: (e) => (e.next_doom ? String(e.next_doom.days_after) : '-') }], cycRows, { limit: 8 + (cur ? 1 : 0), what: 'cycles' }));
    // 6. what followed each level
    const lvCard = h('div', { class: 'card' }, ht('What followed each level'),
      h('p', { class: 'dim', style: 'margin:0 0 10px;font-size:13.5px', text: 'The first day the score reached each level after 40 trading days below it, and the S&P 500 in the six months and the year after. High readings rarely end the run at once; they make the dips that do come more likely. Past results only, not a forecast.' }),
      table([
        { label: 'First reached', get: (x) => h('span', { style: x.now ? 'font-weight:600;color:var(--text)' : '', text: `${x.level}${x.now ? ' (today)' : ''}` }) },
        { label: 'Times', r: true, get: (x) => String(x.count) },
        { label: 'Dipped 5% or more in 6 months', r: true, get: (x) => `${x.dip5} of ${x.count}` },
        { label: 'Dipped 10% or more', r: true, get: (x) => `${x.dip10} of ${x.count}` },
        { label: 'Median deepest dip', r: true, cls: () => 'down', get: (x) => spct(x.median_drop, 1) },
        { label: 'Worst', r: true, m: true, cls: () => 'down', get: (x) => `${spct(x.worst_drop, 1)} (${shortDate(x.worst_date)})` },
        { label: 'Higher a year later', r: true, get: (x) => `${x.up_12m} of ${x.n_12m}` },
        { label: 'Median year', r: true, m: true, cls: (x) => tone(x.median_12m), get: (x) => spct(x.median_12m, 1) }], d.levels || []));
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
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 8px', text: 'Thirteen readings, each turned into 0 to 100 where 100 is the most greed. CNN Fear & Greed and Crypto Fear & Greed are already 0 to 100. Every other reading is ranked against every trading day since 2010: a VIX lower than on 89% of those days scores 89. Readings are averaged inside their group, and the groups are weighted Greed 40%, Price heat 30%, Valuation 15%, Crypto 15%, as in the Doom score.' }),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 8px', text: 'Greed: CNN Fear & Greed, the VIX, the VIX against the 3-month VIX, the put/call ratio and the junk bond spread (low readings mean calm, few hedges and easy credit). Price heat: the S&P 500 and Nasdaq-100 against their 200-day averages, the S&P 500 one-year return, and how many of the last 21 trading days closed at a new 52-week high. Valuation: S&P 500 and Nasdaq-100 P/E against their 10-year medians. Crypto: Crypto Fear & Greed and Bitcoin against its 200-day average.' }),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 8px', text: 'Both scores come from the same data, so they move close to mirror images. Near a high the Doom score’s price readings all sit near the bottom of their range, calm market or manic one; this score swaps them for readings that keep climbing in a melt-up, so it can tell the two apart.' }),
      h('p', { class: 'faint', style: 'font-size:12.5px;margin:0', text: 'Your highs come from your time-weighted return, so deposits and withdrawals do not count. Sources: the Doom score’s (Yahoo, CNN, alternative.me, multpl.com, worldperatio.com), refreshed with it.' }));
    fill(body, top, h('div', { class: 'block grid g2 stack' }, cycCard, hsCard), h('div', { class: 'block' }, histCard), h('div', { class: 'block' }, topsCard),
      h('div', { class: 'block' }, cycTable), h('div', { class: 'block' }, lvCard), h('div', { class: 'block' }, cmpCard), h('div', { class: 'block' }, how));
    const dates = hsr.dates.slice(i0), vals = hsr.score.slice(i0), dv = hsr.doom.slice(i0), spx = hsr.spx.slice(i0);
    requestAnimationFrame(() => lineChart(chartBox, { dates, series: [{ name: 'Euphoria score', color: 'var(--s-euph)', values: vals }, { name: 'Doom score', color: 'var(--s-doom)', values: dv, width: 1.2, opacity: 0.45 }],
      yrange: [0, 100], yfmt: (v) => v.toFixed(0), fmt: (v) => (isNum(v) ? v.toFixed(0) : '-'), height: 280, label: 'Euphoria score over time',
      bands: [{ lo: 80, hi: 100, fill: 'rgba(69,201,166,0.10)' }], refs: [{ y: now.score }], titleFmt: (dd) => longDate(dd),
      extraTip: (i) => [{ label: 'S&P 500', value: isNum(spx[i]) ? spx[i].toLocaleString('en-US', { maximumFractionDigits: 0 }) : '-' }],
      markers: tops.filter((t) => t.date >= dates[0]).map((t) => ({ date: t.date, value: t.score, color: 'var(--gold)', label: 'Your high, euphoria', text: t.score.toFixed(0) })) }));
  }

  // ---- moves: decisions you log, then and now --------------------------------------------------------------
  function movesBlock() {
    const box = h('div', { class: 'block card moves-card' }, h('div', { class: 'panel-head' }, ht('Your moves')), h('div', { class: 'loading', text: 'Loading' }));
    (async () => {
      if (!ST.moves || Date.now() - ST.moves.at > 60e3) ST.moves = { d: await api('/api/moves').catch((e) => ({ error: e.message })), at: Date.now() };
      if (!box.isConnected && ST.page !== 'doom') return;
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
    const doomTxt = (x, l) => (isNum(x) ? x.toFixed(0) + (l ? ' ' + l : '') : '-');
    const grid = h('div', { class: 'mv-grid' },
      h('span', {}), h('span', { class: 'faint', text: t.live ? 'Then' : `On ${shortDate(mv.d)}` }), h('span', { class: 'faint', text: 'Now' }),
      ...cell('Net worth', t.net_worth, n.net_worth, (v) => money(v, 0), tone((n.net_worth || 0) - (t.net_worth || 0))),
      ...((ST.model || {}).margin_on ? [...cell('Margin buffer', t.buffer, n.buffer, (v) => money(v, 0), isNum(n.buffer) ? (n.buffer < 0 ? 'down' : 'up') : ''),
        ...cell('Margin loan', t.loan, n.loan, (v) => money(v, 0))] : []),
      h('span', { class: 'faint', text: 'Doom score' }), h('span', { class: 'mono', text: doomTxt(t.doom, t.doom_label) }), h('span', { class: 'mono', text: doomTxt(n.doom, n.doom_label) }),
      ...cell('S&P 500', t.spx, n.spx, (v) => v.toLocaleString('en-US', { maximumFractionDigits: 0 }), tone((n.spx || 0) - (t.spx || 0))),
      ...cell('Bitcoin', t.btc, n.btc, (v) => price(v, 0), tone((n.btc || 0) - (t.btc || 0))));
    let res = null;
    const leg = (x) => (x && x.symbol ? `${qty(x.qty)} ${x.symbol.replace('-USD', '')}${isNum(x.price) ? ' at ' + price(x.price, x.price < 10 ? 2 : 0) : ''}` : '');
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
      const txt = r.from_off && r.to_off ? 'Both accounts are switched off, so Basis does not follow this transfer.'
        : r.from_off ? `${r.from_name} is switched off, so Basis does not follow this transfer: what lands in ${r.to_name} counts as new money coming in.`
        : r.to_off ? `${r.to_name} is switched off, so Basis does not follow this transfer: what leaves ${r.from_name} counts as money going out.`
        : st === 'in transit' ? `${money(r.value, 0)} on the way to ${r.to_name}${r.symbols_waiting ? ` (${r.symbols_waiting} holding${r.symbols_waiting === 1 ? '' : 's'}${r.cash_waiting > 0.5 ? ' and cash' : ''})` : ''}. It stays in your net worth while it moves, and counts toward ${r.to_name}’s margin once it lands.`
        : st === 'arrived' ? `Arrived in ${r.to_name}${r.arrived_on ? ' on ' + longDate(r.arrived_on) : ''}.`
        : st === 'gone' ? `Left ${r.from_name} but never showed up in ${r.to_name} within 20 days.`
        : `Nothing has left ${r.from_name} yet${isNum(r.from_value) ? ` (${money(r.from_value, 0)} there now)` : ''}. Its holdings count as in transit from the day they leave until they land in ${r.to_name}, keeping their buy dates and cost.`;
      res = h('div', {}, h('div', { text: `${r.from_name} to ${r.to_name}.${r.expected && st !== 'arrived' && !r.from_off && !r.to_off ? ` Expected to clear ${longDate(r.expected)}.` : ''}` }), h('div', { class: 'dim', text: txt }),
        r.from_closed ? h('div', { class: 'faint', style: 'font-size:12px', text: `${r.from_name} reads zero and is off the dashboard.` }) : null);
    }
    const kindTag = { sell: 'Sold', buy: 'Bought', swap: 'Swap', transfer: 'Transfer', note: 'Note' }[mv.kind] || 'Note';
    return h('div', { class: 'mv' }, h('div', { class: 'mv-main' },
      h('div', { class: 'mv-head' }, h('div', {}, h('div', { class: 'faint', style: 'font-size:12px', text: longDate(mv.d) + (t.live && t.cycle_day ? ` · doom cycle day ${t.cycle_day}` : '') }), h('div', { class: 'mv-title', text: mv.title })),
        h('div', { style: 'display:flex;gap:8px;align-items:center' }, h('span', { class: 'tag', text: kindTag }),
          h('button', { class: 'btn small', text: 'Edit', onclick: () => { ST.moveEdit = mv; fill(box0(), ...movesBody(d)); box0().scrollIntoView({ block: 'start', behavior: 'smooth' }); } }))),
      mv.note ? h('p', { class: 'mv-note', text: mv.note }) : null,
      res ? h('div', { class: 'mv-body' }, res) : null),
      grid);
  }
  function moveForm(d, mv) {
    const data = mv.data || {};
    const today = new Date().toLocaleDateString('en-CA');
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
    const acctSel = (sel) => h('select', {}, h('option', { value: '', text: 'Pick an account' }), accts.map((a) => h('option', { value: a.id, text: a.name + (a.closed ? ' (closed)' : a.hidden ? ' (switched off)' : ''), selected: a.id === sel })));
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
        if (k === 'transfer' || remove) await load(true);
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

  function dipSections(d) {
    const rows = d.rows || [];
    const stocks = rows.filter((r) => isNum(r.score));
    const picks = stocks.filter((r) => !r.unprofitable && (r.weight || 0) <= 0.10 && r.coverage >= 0.7).slice(0, 4);
    const fmtPE = (v) => (isNum(v) ? (v >= 1000 ? '999+' : v.toFixed(0)) : '-');
    const scoreBar = (v) => { const b = h('i'); b.style.width = (v || 0) + '%'; b.style.background = doomColor(100 - (v || 0)); return h('div', { class: 'dscore-cell' }, h('b', { class: 'mono', text: isNum(v) ? v.toFixed(0) : '-' }), h('div', { class: 'dbar' }, b)); };
    // top picks
    const pickCards = h('div', { class: 'grid g4 stack-m' }, picks.map((r, k) => h('div', { class: 'card pick' },
      h('div', { class: 'panel-head' }, h('div', {}, h('span', { class: 'faint mono', text: `#${k + 1}` }), ' ', h('b', { class: 'sym', text: r.symbol })), h('span', { class: 'pick-score mono', text: r.score.toFixed(0) })),
      h('div', { class: 'faint', style: 'font-size:12.5px;margin:-6px 0 8px', text: r.name }),
      h('div', { class: 'mid', text: price(r.price) }, h('span', { class: tone(r.from_52w) + ' mono', style: 'font-size:13px;margin-left:8px', text: spct(r.from_52w, 0) + ' from high' })),
      h('ul', { class: 'pick-why' }, r.reasons.slice(0, 5).map((t) => h('li', { text: t }))),
      r.support ? h('div', { class: 'faint', style: 'font-size:12.5px', text: `Support near ${price(r.support)} (${pct(1 - r.support / r.price, 0)} lower)` }) : null,
      r.flags.length ? h('div', { class: 'warn', style: 'font-size:12.5px;margin-top:6px', text: r.flags.join('; ') }) : null,
      h('button', { class: 'btn', style: 'margin-top:10px', text: (ST.cmp || []).includes(r.symbol) ? 'In the comparison' : 'Compare', onclick: () => { ST.cmp = [...new Set([...(ST.cmp || []), r.symbol])].slice(-4); render(); } }))));
    // compare
    if (!ST.cmp) ST.cmp = ['DELL', 'NVDA'].filter((x) => rows.some((r) => r.symbol === x));
    const sel = ST.cmp.map((x) => rows.find((r) => r.symbol === x)).filter(Boolean);
    const addIn = h('input', { type: 'text', placeholder: 'Add a ticker', style: 'width:130px;text-transform:uppercase' });
    const cmsg = h('span', { class: 'faint', style: 'font-size:12.5px' });
    const addBtn = h('button', { class: 'btn', text: 'Add', onclick: async () => {
      const sym = addIn.value.trim().toUpperCase(); if (!sym) return;
      if (rows.some((r) => r.symbol === sym)) { ST.cmp = [...new Set([...ST.cmp, sym])].slice(-4); render(); return; }
      try { await api('/api/dip/watch', { json: { symbol: sym } }); cmsg.textContent = `Added ${sym} to the watch list. Its data arrives in about a minute; reopen this page then.`; ST.cmp = [...new Set([...ST.cmp, sym])].slice(-4); ST.dip = null; }
      catch (e) { cmsg.textContent = e.message; }
    } });
    const chips = h('div', { class: 'chips' }, ST.cmp.map((x) => h('button', { class: 'chip on', text: x + ' ×', onclick: () => { ST.cmp = ST.cmp.filter((y) => y !== x); render(); } })), addIn, addBtn);
    const metric = (label, f, cls) => ({ label, f, cls });
    const metrics = [
      metric('Dip score', (r) => (isNum(r.score) ? r.score.toFixed(0) : 'fund')),
      metric('Price', (r) => price(r.price)),
      metric('From 52-week high', (r) => spct(r.from_52w, 0), (r) => tone(r.from_52w)),
      metric('From all-time high', (r) => (isNum(r.from_ath) ? spct(r.from_ath, 0) : '-')),
      metric('P/E now', (r) => fmtPE(r.pe_now)),
      metric('Its usual P/E (3 years)', (r) => fmtPE(r.pe_median_3y)),
      metric('P/E you paid', (r) => fmtPE(r.pe_paid)),
      metric('Forward P/E', (r) => fmtPE(r.fpe)),
      metric('PEG', (r) => (isNum(r.peg) ? r.peg.toFixed(2) : '-')),
      metric('Earnings growth next year (est.)', (r) => (isNum(r.growth_next_year) ? spct(r.growth_next_year, 0) : '-')),
      metric('Revenue growth', (r) => (isNum(r.rev_growth) ? spct(r.rev_growth, 0) : '-')),
      metric('Profit margin', (r) => (isNum(r.margin) ? pct(r.margin, 0) : '-')),
      metric('Analysts', (r) => (r.analysts ? `${(r.rec_key || '').replace('_', ' ')} (${r.analysts})` : '-')),
      metric('Average target', (r) => (isNum(r.target) ? `${price(r.target, 0)} (${spct(r.target_upside, 0)})` : '-')),
      metric('Upgrades / downgrades, 90 days', (r) => (r.analysts ? `${r.ups_90d || 0} / ${r.downs_90d || 0}` : '-')),
      metric('Crowd (StockTwits)', (r) => (isNum(r.crowd_bull) ? `${pct(r.crowd_bull, 0)} bullish of ${r.crowd_n}` : '-')),
      metric('3 months vs S&P 500', (r) => (isNum(r.rs_3m) ? spct(r.rs_3m, 0) : '-'), (r) => tone(r.rs_3m)),
      metric('Still falling', (r) => (r.falling ? 'yes' : 'no')),
      metric('Support', (r) => (r.support ? `${price(r.support)} (${pct(1 - r.support / r.price, 0)} lower)` : 'none under the price')),
      metric('Short interest', (r) => (isNum(r.short_float) ? pct(r.short_float, 0) : '-')),
      metric('Margin needed per $1,000', (r) => price(1000 * r.maint_rate, 0)),
      metric('Your weight', (r) => (isNum(r.weight) ? pct(r.weight, 1) : 'not held')),
      metric('Value / Quality / Pullback / Analysts / Strength', (r) => ['value', 'quality', 'pullback', 'analysts', 'trend'].map((k) => (isNum((r.parts || {})[k]) ? r.parts[k].toFixed(0) : '-')).join(' / ')),
    ];
    const best = sel.length > 1 ? sel.reduce((a, b) => ((b.score || -1) > (a.score || -1) ? b : a)) : null;
    const cmpCard = h('div', { class: 'card' }, ht('Compare'), chips, cmsg,
      sel.length ? table([{ label: '', get: (mt) => h('span', { class: 'dim', text: mt.label }) },
        ...sel.map((r) => ({ label: r.symbol + (best && best.symbol === r.symbol ? ' (higher score)' : ''), r: true, cls: (mt) => (mt.cls ? mt.cls(r) : ''), get: (mt) => mt.f(r) }))], metrics, { sort: false }) : h('p', { class: 'faint', text: 'Pick up to four.' }),
      best && sel.length > 1 ? h('p', { class: 'dim', style: 'font-size:13.5px;margin:10px 0 0', text: `${best.symbol} scores higher: ${best.reasons.slice(0, 3).join('; ')}.` + (best.flags.length ? ` Watch: ${best.flags.join('; ')}.` : '') }) : null);
    // full ranking
    const filt = ST.dipFilter || 'all';
    const fchips = h('div', { class: 'chips' }, [['all', 'All stocks'], ['held', 'Holdings'], ['watch', 'Watch list'], ['fund', 'Funds']].map(([k, l]) => h('button', { class: 'chip' + (filt === k ? ' on' : ''), text: l, onclick: () => { ST.dipFilter = k; render(); } })));
    const list = rows.filter((r) => (filt === 'fund' ? r.fund : !r.fund && (filt === 'all' || r.source === filt)));
    const rankCard = h('div', { class: 'card' }, h('div', { class: 'head' }, ht('Every stock, ranked', null, { style: 'margin:0' }), fchips),
      table([
        { label: 'Stock', get: (r) => h('div', {}, h('div', { class: 'sym', text: r.symbol + (r.source === 'watch' ? ' · watch' : '') }), h('div', { class: 'name', text: r.name })) },
        { label: 'Dip score', sort: (r) => (r.fund ? null : r.score), get: (r) => (r.fund ? h('span', { class: 'faint', text: 'fund' }) : scoreBar(r.score)) },
        { label: 'Price', r: true, get: (r) => h('div', {}, h('div', { text: price(r.price) }), h('div', { class: tone(r.from_52w) + ' faint', style: 'font-size:12px', text: spct(r.from_52w, 0) + ' 52w' })) },
        { label: 'P/E paid → now', r: true, m: true, get: (r) => (isNum(r.pe_paid) || isNum(r.pe_now) ? `${fmtPE(r.pe_paid)} → ${fmtPE(r.pe_now)}` : '-') },
        { label: 'Forward P/E', r: true, m: true, get: (r) => fmtPE(r.fpe) },
        { label: 'Growth next yr', r: true, m: true, get: (r) => (isNum(r.growth_next_year) ? spct(r.growth_next_year, 0) : '-') },
        { label: 'Target', r: true, m: true, get: (r) => (isNum(r.target_upside) && r.analysts >= 3 ? spct(r.target_upside, 0) : '-') },
        { label: 'Crowd', r: true, m: true, get: (r) => (isNum(r.crowd_bull) ? pct(r.crowd_bull, 0) + ' bull' : '-') },
        { label: 'Watch for', m: true, sort: (r) => r.flags.length, get: (r) => h('span', { class: 'warn', style: 'font-size:12.5px', text: r.flags.join('; ') }) }], list, { onRow: (r) => openSymbol(r.symbol) }));
    // weakest of what you hold
    const weak = stocks.filter((r) => r.source === 'held' && (r.value || 0) >= 100).slice(-6).reverse();
    const weakCard = h('div', { class: 'card' }, ht('Weakest of what you hold'),
      h('p', { class: 'dim', style: 'margin:0 0 8px;font-size:13px', text: 'Lowest dip scores among holdings worth $100 or more. Not a sell signal on its own; these are the least attractive to add to.' }),
      table([
        { label: 'Stock', get: (r) => h('span', { class: 'sym', text: r.symbol }) },
        { label: 'Score', r: true, get: (r) => r.score.toFixed(0) },
        { label: 'Value', r: true, get: (r) => money(r.value, 0) },
        { label: 'Why', sort: false, get: (r) => h('span', { class: 'dim', style: 'font-size:12.5px', text: [...r.flags, ...r.reasons.slice(0, 2)].join('; ') }) }], weak, { onRow: (r) => openSymbol(r.symbol) }));
    return [ht('Where to buy the dip', null, { class: 'section-title' }),
      h('p', { class: 'sub', text: `The top of ${stocks.length} stocks you hold or watch, ranked against each other (100 is the best of the group). Leaves out positions over 10% of your holdings and companies with no positive earnings.` }),
      pickCards, h('div', { class: 'block' }, cmpCard), h('div', { class: 'block' }, rankCard), h('div', { class: 'block' }, weakCard)];
  }

  async function market(page) {
    page.append(h('h1', { text: 'Market' }), h('p', { class: 'sub', text: 'How scared the market is and how expensive stocks are, each against its own history.' }));
    const doomBox = h('section', { class: 'block' }, h('div', { class: 'loading', text: 'Loading the doom score' }));
    page.append(doomBox);
    doomSection(doomBox);
    page.append(h('h2', { class: 'section-title', text: 'Valuation' }), h('p', { class: 'sub', text: 'Price divided by earnings for the S&P 500 and the Nasdaq-100, and the Shiller P/E, which uses ten years of earnings so one bad year cannot distort it.' }));
    const body = h('div', {}, loadingView('Reading market valuations'));
    page.append(body);
    const mk = ST.market || (ST.market = await api('/api/market').catch((e) => ({ error: e.message })));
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
    const m2 = (ST.model || {}).m2, yg0 = mk.yield_gap, perf = (ST.model || {}).performance || {}, mg0 = ((ST.model || {}).margin || [])[0];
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
            mg0 && mg0.rate ? kv('Your margin loan costs', `${pct(mg0.rate, 2)}  `, gap(mg0.vs_m2, false)) : null,
            isNum(per[1]) ? kv('You, last 12 months', `${spct(per[1], 1)}  `, h('span', { class: tone(per[2]), text: m2Word(per[2]) })) : null,
            perf.bench && perf.bench.M2 ? kv(`You per year since ${shortDate(perf.start)}`, `${spct(perf.annual, 1)}  `, gap(perf.annual - perf.bench.M2.annual, true)) : null,
            perf.bench && perf.bench.VOO && perf.bench.M2 ? kv('VOO per year, same dates', `${spct(perf.bench.VOO.annual, 1)}  `, gap(perf.bench.VOO.annual - perf.bench.M2.annual, true)) : null),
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

  // ---- what to sell first (fin/sellfirst.py): the sales that bring a margin account to a goal, cheapest first ------
  const SF_GOALS = [['drop', 'Take a fall of', '%', 25], ['cushion', 'Cushion of', '$', 5000], ['leverage', 'Leverage down to', 'x', 1.5], ['cash', 'Raise', '$', 5000]];
  function sellFirstCard(acctId) {
    const st = ST.sellFirst || (ST.sellFirst = { goal: 'drop', target: {} });
    const box = h('div', { class: 'sfbody' }, h('div', { class: 'loading', text: 'Working out the sales' }));
    const chips = h('div', { class: 'chips' });
    const input = h('input', { type: 'number', step: 'any', min: '0', inputmode: 'decimal', 'aria-label': 'Goal' });
    const unit = h('span', { class: 'sfunit' });
    let timer = 0, seq = 0;
    const go = async () => {
      const n = ++seq, goal = st.goal;
      const q = new URLSearchParams({ goal, account: acctId });
      if (input.value !== '') q.set('target', input.value);
      const d = await api('/api/sellfirst?' + q).catch((e) => ({ error: e.message }));
      if (n !== seq || !box.isConnected) return;
      fill(box, sfView(d, goal));
    };
    const pick = (k) => {
      st.goal = k;
      const g = SF_GOALS.find((x) => x[0] === k);
      fill(chips, SF_GOALS.map(([key, label]) => h('button', { class: 'chip' + (key === k ? ' on' : ''), text: label, onclick: () => pick(key) })));
      unit.textContent = g[2];
      unit.className = 'sfunit ' + (g[2] === '$' ? 'pre' : 'post');
      input.value = st.target[k] != null ? st.target[k] : g[3];
      input.step = k === 'leverage' ? '0.05' : k === 'drop' ? '1' : '500';
      go();
    };
    input.addEventListener('input', () => { st.target[st.goal] = input.value; clearTimeout(timer); timer = setTimeout(go, 450); });
    const c = card('What to sell first',
      h('p', { class: 'dim sfsub', text: 'Pick a goal and Basis lists the sales that reach it: the weakest-graded holdings first, then the ones that cost the least tax for each dollar of cushion they free.' }),
      h('div', { class: 'sfgoal' }, chips, h('label', { class: 'sfin' }, unit, input)), box);
    c.classList.add('sfcard');
    pick(st.goal);
    return c;
  }
  function sfView(d, goal) {
    if (d.error) return h('div', { class: 'alert bad', text: d.error });
    if (d.none) return h('p', { class: 'dim', text: 'No margin account.' });
    const b = d.before, a = d.after, n = d.steps.length;
    const x = (v) => (isNum(v) ? v.toFixed(2) + 'x' : '-');
    const now = (t) => 'now ' + t;
    const taxNote = !isNum(d.tax) ? 'not worked out' : Math.abs(d.tax) < 0.5 ? 'no change' : d.tax < 0 ? 'less than without these sales' : 'more than without these sales';
    const tiles = h('div', { class: 'grid g6 sftiles' },
      tile('A call only after a fall of', pct(a.drop, 0), goal === 'drop' ? 'hi' : '', now(pct(b.drop, 0))),
      tile('Cushion', money(a.cushion, 0), goal === 'cushion' ? 'hi' : '', now(money(b.cushion, 0))),
      tile('Leverage', x(a.leverage), goal === 'leverage' ? 'hi' : '', now(x(b.leverage))),
      tile('Margin loan', money(a.debt, 0), '', d.interest_saved >= 1 ? `${money(d.interest_saved, 0)} a year less interest` : now(money(b.debt, 0))),
      tile('Sell', money(d.sold, 0), goal === 'cash' ? 'hi' : '', `${n} sale${n === 1 ? '' : 's'}`),
      tile('Tax this year', isNum(d.tax) ? smoney(d.tax, 0) : '-', isNum(d.tax) ? tone(-d.tax) : '', taxNote));
    if (!n) {
      return h('div', {}, tiles, h('p', { class: 'sfdone', text: d.met ? 'Already there. Nothing to sell for this goal.' : 'Nothing in this account can be sold toward this goal.' }));
    }
    const thenOf = (r) => (goal === 'drop' ? pct(r.after.drop, 0) : goal === 'cushion' ? money(r.after.cushion, 0) : goal === 'leverage' ? x(r.after.leverage) : null);
    const lotText = (r) => {
      const ls = r.lots.filter((l) => l.date).sort((a, b) => (a.date < b.date ? -1 : 1));
      return ls.length ? 'lots bought ' + ls.slice(0, 3).map((l) => `${shortDate(l.date)} (${qty(l.shares)})`).join(', ') + (ls.length > 3 ? ` and ${ls.length - 3} more` : '') : '';
    };
    const sharesText = (r) => (r.all ? `all ${qty(r.shares)} shares` : `${qty(r.shares)} shares`);
    const rows = d.steps.map((r, i) => ({ ...r, i: i + 1 }));
    const cols = [
      { label: '#', get: (r) => h('span', { class: 'faint mono', text: String(r.i) }) },
      { label: 'Sell', get: (r) => h('div', {},
        h('div', { class: 'sfsym' }, h('span', { class: 'sym', text: r.symbol }), h('span', { class: 'faint', text: sharesText(r) }),
          r.wash ? h('span', { class: 'tag est', text: 'wash sale' }) : null, r.cost_unknown ? h('span', { class: 'tag est', text: 'cost unknown' }) : null),
        r.name ? fsub(r.name) : null, lotText(r) ? fsub(lotText(r)) : null) },
      { label: 'Brings in', r: true, get: (r) => money(r.value, 0) },
      { label: 'Frees', r: true, m: true, get: (r) => h('div', {}, h('div', { text: money(r.frees, 0) }), fsub(`${pct(r.rate, 0)} maintenance`)) },
      { label: 'Tax this year', r: true, cls: (r) => tone(-(r.tax || 0)), get: (r) => (isNum(r.tax) ? (Math.abs(r.tax) < 0.5 ? '0' : smoney(r.tax, 0)) : '-') },
      { label: 'Grade', r: true, get: (r) => h('span', { class: 'letter s g-' + (r.grade || ''), style: 'font-size:18px', text: r.grade || '-' }) }];
    if (thenOf(rows[0]) != null) cols.push({ label: goal === 'drop' ? 'Then a call after' : 'Then', r: true, m: true, get: (r) => thenOf(r) });
    const notes = [];
    if (!d.met) notes.push(n >= 60 ? 'The list stops at 60 sales. The goal is still out of reach at that point.' : 'Even all of these sales don’t reach the goal: nothing else in this account can be sold.');
    if (d.left_out.length) notes.push(`Left out, because they back covered calls: ${d.left_out.map((l) => `${qty(l.shares)} ${l.symbol}`).join(', ')}.`);
    if (d.steps.some((r) => r.wash)) notes.push('Wash sale: bought in the last 30 days or with a put open, so its loss would wait in the new shares and saves nothing this year.');
    if (!d.graded) notes.push('Stock grades aren’t ready yet, so the order goes by tax and maintenance rate alone.');
    notes.push('Tax is this year’s federal and state change, worked out with your Taxes page settings. Tell your broker which lots to sell; otherwise it sells the oldest first.');
    return h('div', {}, tiles,
      moreList(rows, 10, (rs) => h('div', {}, h('div', { class: 'opt-table sftable tlwide' }, table(cols, rs, { sort: false })),
        h('div', { class: 'tlrows' }, rs.map((r) => h('div', { class: 'tlrow' }, h('div', { class: 'tltop' },
          h('div', {}, h('div', { class: 'sfsym' }, h('span', { class: 'faint mono', text: r.i + '.' }), h('span', { class: 'sym', text: r.symbol }),
            h('span', { class: 'letter s g-' + (r.grade || ''), style: 'font-size:15px', text: r.grade || '' }), r.wash ? h('span', { class: 'tag est', text: 'wash sale' }) : null),
          fsub(sharesText(r) + `, frees ${money(r.frees, 0)}`), lotText(r) ? fsub(lotText(r)) : null),
          h('div', { class: 'tlnum' }, h('b', { text: money(r.value, 0) }),
            h('span', { class: isNum(r.tax) ? tone(-r.tax) : '', text: isNum(r.tax) ? (Math.abs(r.tax) < 0.5 ? 'no tax' : `tax ${smoney(r.tax, 0)}`) : '' }))))))), 'sales'),
      notes.map((t) => h('p', { class: 'faint sfnote', text: t })));
  }

  function risk(page, m) {
    page.append(h('h1', { text: 'Margin' }));
    if (!m.margin_on) { page.append(h('p', { class: 'sub', text: 'Margin is off, so Basis leaves the loan, leverage and margin call math out of view.' }), h('div', { class: 'block' }, marginSwitchCard(m))); return; }
    if (!m.margin.length || m.margin.some((x) => !x.rate)) page.append(h('div', { class: 'block' }, marginSwitchCard(m)));
    if (!m.margin.length) return;
    for (const mg of m.margin) {
      const acct = m.accounts.find((a) => a.name === mg.account) || {};
      page.append(h('p', { class: 'sub', text: `${mg.account}. ${mg.note}` }), ...alerts({ margin: [mg], gaps: [] }));
      page.append(h('div', { class: 'grid g6' },
        tile('Equity', money(mg.equity, 0)), tile('Margin loan', money(mg.debt, 0)), tile('Maintenance', money(mg.requirement, 0), '', `${pct(mg.avg_maint, 0)} of holdings`),
        tile('Buffer (estimate)', money(mg.excess, 0), tone(mg.excess)), tile('Drop to a call', isNum(mg.drop_to_call) ? pct(mg.drop_to_call, 0) : '-', '', 'everything falling together'),
        tile('Leverage', isNum(mg.leverage) ? mg.leverage.toFixed(2) + 'x' : '-', '', 'holdings / equity')),
        mg.rate ? h('div', { class: 'grid g3', style: 'margin-top:14px' },
          tile('Margin rate', pct(mg.rate, 2), isNum(mg.vs_m2) ? (mg.vs_m2 <= 0 ? 'up' : 'down') : '', (isNum(mg.vs_m2) ? `${Math.abs(mg.vs_m2 * 100).toFixed(2)} pts ${mg.vs_m2 <= 0 ? 'under' : 'over'} M2’s ${pct(mg.m2_yoy, 2)}. ` : '') + (mg.rate_change_at && mg.rate_below ? `${pct(mg.rate_below, 2)} if the loan drops under ${price(mg.rate_change_at, 0)}` : (mg.rate_source || ''))),
          tile('Interest at this loan', money(-mg.interest_year, 0) + ' a year', 'down', `${money(-mg.interest_year / 12, 0)} a month` + (mg.free ? `; the first ${price(mg.free, 0)} is free` : '')),
          tile('Last month’s charge implies', isNum(mg.rate_implied) ? pct(mg.rate_implied, 2) : '-', '', 'last charge over the average loan before it')) : null);
      page.append(h('section', { class: 'block' }, sellFirstCard(acct.id)));
      const form = h('div', { class: 'form' });
      const bufIn = h('input', { type: 'number', step: '0.01', placeholder: 'e.g. -700' });
      const cashIn = h('input', { type: 'number', step: '0.01', placeholder: 'e.g. 61250' });
      const msg = h('div', { class: 'msg' });
      form.append(h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: `If your broker’s margin screen shows a different buffer, type it here and the estimate recalibrates the rates of the holdings you have not entered a rate for. Right now the estimate is ${money(mg.excess, 0)}.` + (acct.linked ? ' The loan comes from your broker through SnapTrade.' : '') }),
        h('div', { class: 'line' }, h('label', { class: 'f' }, 'Buffer your broker shows now', bufIn),
          acct.linked ? null : h('label', { class: 'f' }, 'Margin balance owed today', cashIn),
          h('button', { class: 'btn primary', text: 'Recalibrate', onclick: async () => {
            try {
              if (cashIn.value) await api('/api/balance', { json: { account_id: acct.id, kind: 'cash', margin_balance: true, value: cashIn.value, note: 'entered on the Margin page' } });
              if (bufIn.value) { const r = await api('/api/margin-nudge', { json: { account_id: acct.id, buffer: bufIn.value } }); msg.textContent = `Done. The estimate was ${money(r.before, 0)}.`; }
              else msg.textContent = 'Saved.';
              await load(true); render();
            } catch (e) { msg.textContent = e.message; }
          } })), msg,
        mg.scale_note ? h('div', { class: 'dim', style: 'font-size:12.5px', text: mg.scale_note }) : '');
      // the loan's rate: typed in, or else read from the last interest charge
      const rateIn = h('input', { type: 'number', step: '0.01', min: '0', max: '30', placeholder: 'e.g. 6.25' }), freeIn = h('input', { type: 'number', step: '1', min: '0', placeholder: '0' });
      const rmsg = h('div', { class: 'msg' });
      if (mg.rate && mg.rate_source === 'the rate you entered') rateIn.value = (mg.rate * 100).toFixed(2);
      if (mg.free) freeIn.value = mg.free;
      const rateForm = h('div', { class: 'form' },
        h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'Enter the yearly rate your broker charges on this loan. Left empty, the rate is worked out from the last interest charge. Some brokers charge nothing on the first part of a loan: enter that amount too if yours does.' + (mg.rate_source ? ` In use now: ${mg.rate_source}.` : '') }),
        h('div', { class: 'line' }, h('label', { class: 'f' }, 'Rate, % a year', rateIn), h('label', { class: 'f' }, 'Free amount, $', freeIn),
          h('button', { class: 'btn', text: 'Save', onclick: async () => {
            try { await api('/api/margin-rate', { json: { account_id: acct.id, rate: rateIn.value, free: freeIn.value } }); await load(true); render(); } catch (e) { rmsg.textContent = e.message; }
          } })), rmsg);
      page.append(h('section', { class: 'block grid g2' }, card('Line up the estimate', form), card('Your margin rate', rateForm)));
      page.append(h('section', { class: 'block grid g2' },
        card('If the market falls', table([
          { label: 'Everything drops', get: (r) => pct(r.drop, 0) },
          { label: 'Equity', r: true, get: (r) => money(r.equity, 0) },
          { label: 'Maintenance', r: true, get: (r) => money(r.requirement, 0) },
          { label: 'Buffer', r: true, cls: (r) => tone(r.excess), get: (r) => money(r.excess, 0) }], mg.stress)),
        card('Interest paid by month', (() => { const c = h('div', { class: 'chart' }); const mi = m.costs.margin_interest_by_month; requestAnimationFrame(() => barChart(c, { months: mi.map((r) => r.month), values: mi.map((r) => r.amount), color: 'var(--down)', name: 'Interest', height: 190 })); return c; })())));
      page.append(h('section', { class: 'block' }, card('What each holding needs', table([
        { label: 'Holding', get: (r) => h('span', { class: 'sym', text: r.symbol }) },
        { label: 'Value', r: true, get: (r) => money(r.value, 0) },
        { label: 'Rate', r: true, get: (r) => (isNum(r.pct) ? pct(r.pct, 0) : '-') },
        { label: 'Needs', r: true, get: (r) => money(r.req, 0) },
        { label: 'Alone, a call after', r: true, m: true, sort: (r) => r.solo_drop, get: (r) => (isNum(r.solo_drop) ? (r.solo_drop > 1 ? 'never' : pct(r.solo_drop, 0) + ' drop') : '-') },
        { label: 'Rate from', m: true, get: (r) => r.why }], mg.rows))));
    }
  }

  async function activity(page, m) {
    const f = ST.actFilter;
    const kinds = [['', 'Everything'], ['trade', 'Buys and sells'], ['option', 'Options'], ['income', 'Income'], ['flow', 'Deposits and transfers'], ['expense', 'Interest and fees']];
    const acctSel = h('select', { onchange: (e) => { f.account = e.target.value; render(); } }, h('option', { value: '', text: 'All accounts' }), m.accounts.map((a) => h('option', { value: a.id, text: a.name, selected: String(a.id) === f.account })));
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
      { label: 'Symbol', get: (r) => h('span', { class: 'sym', text: r.symbol || '' }) },
      { label: 'Description', m: true, get: (r) => h('span', { class: 'dim', text: r.desc }) },
      { label: 'Qty', r: true, get: (r) => (isNum(r.qty) ? qty(r.qty) : '') },
      { label: 'Price', r: true, m: true, get: (r) => (isNum(r.price) ? price(r.price) : '') },
      { label: 'Amount', r: true, cls: (r) => tone(r.amount), get: (r) => (r.amount ? smoney(r.amount) : '') }], rows);
  }

  async function settings(page, m) {
    page.append(h('h1', { text: 'Data and settings' }), h('p', { class: 'sub', text: 'Your settings first, then your accounts, then the data Basis works from.' }));
    const holder = h('div', {}, loadingView('Reading your data and settings'));
    page.append(holder);
    const sd = await api('/api/setup').catch((e) => ({ error: e.message }));
    if (ST.page !== 'settings') return;
    if (sd.error) { fill(holder, h('div', { class: 'alert bad', text: sd.error })); return; }
    const acctOpts = (sel) => sd.accounts.map((a) => h('option', { value: a.id, text: a.name, selected: a.id === sel }));
    const refresh = async () => { ST.menu = null; await load(true); render(); };
    // a long list shows its first rows until opened

    // upload
    const acctSel = h('select', {}, acctOpts(sd.accounts[0] && sd.accounts[0].id));
    const file = h('input', { type: 'file', accept: '.csv,text/csv', hidden: true });
    const files = sd.imports.filter((i) => i.broker !== 'snaptrade'), syncs = sd.imports.length - files.length;
    const result = h('div', { class: 'result' });
    const drop = h('div', { class: 'drop' }, h('div', { text: 'Drop a CSV here or ' }, h('button', { class: 'linkish', text: 'choose a file', onclick: () => file.click() })),
      h('div', { class: 'faint', style: 'font-size:12.5px;margin-top:6px', text: 'Robinhood: Account, Reports and statements, Reports, Account activity (pick the widest date range). Fidelity and Schwab: a positions CSV works today.' }));
    const send = async (fl) => {
      if (!fl) return; result.textContent = `Reading ${fl.name}`;
      try {
        const buf = await fl.arrayBuffer();
        const r = await fetch('/api/import?account=' + acctSel.value, { method: 'POST', body: buf, headers: { 'X-Requested-With': 'finance', 'X-Filename': encodeURIComponent(fl.name), 'Content-Type': 'text/csv' } });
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
      files.length ? table([{ label: 'When', get: (i) => shortDate((i.created || '').slice(0, 10)) }, { label: 'File', get: (i) => h('span', { class: 'dim', text: i.filename }) },
        { label: 'Covers', m: true, get: (i) => `${shortDate(i.first_date)} to ${shortDate(i.last_date)}` }, { label: 'Added', r: true, sort: (i) => (i.undone ? -1 : i.rows_added), get: (i) => (i.undone ? 'undone' : `${i.rows_added} of ${i.rows_total}`) },
        { label: '', r: true, get: (i) => (i.undone ? '' : h('button', { class: 'btn small danger', text: 'Undo', onclick: async () => { if (confirm(`Remove the ${i.rows_added} rows this upload added?`)) { await api('/api/import/undo', { json: { id: i.id } }); await refresh(); } } })) }], files, { limit: 6, what: 'uploads' })
        : h('p', { class: 'faint', style: 'font-size:13px;margin:0', text: 'No files uploaded yet.' }),
      syncs ? h('p', { class: 'note', text: `Linked brokerages sync on their own (${syncs.toLocaleString('en-US')} times so far); those are not listed here.` }) : null);

    // data checks
    const gaps = m.gaps || [];
    const opening = sd.opening;
    const openTable = table([
      { label: 'Holding', get: (o) => h('span', { class: 'sym', text: o.symbol }) },
      { label: 'Shares', r: true, get: (o) => qty(o.qty) },
      { label: 'Cost', r: true, get: (o) => (isNum(o.cost) ? money(o.cost, 0) : h('span', { class: 'faint', text: 'unknown' })) },
      { label: 'Why', m: true, get: (o) => h('span', { class: 'dim', style: 'font-size:12.5px', text: o.note }) },
      { label: '', r: true, get: (o) => h('button', { class: 'btn small', text: 'Edit', onclick: () => editOpening(o) }) }], opening, { limit: 8, what: 'holdings' });
    function editOpening(o) {
      const q = prompt(`Shares of ${o.symbol} held before ${shortDate(o.as_of)} (0 to remove)`, o.qty); if (q === null) return;
      if (+q === 0) { api('/api/opening/delete', { json: { id: o.id } }).then(refresh); return; }
      const c = prompt(`Total cost of those ${q} shares in dollars (blank if unknown)`, o.cost == null ? '' : o.cost); if (c === null) return;
      api('/api/opening', { json: { id: o.id, account_id: o.account_id, symbol: o.symbol, qty: q, cost: c, note: o.note + ' (edited)' } }).then(refresh);
    }
    const est = gaps.flatMap((g) => g.basis_estimated || []);
    const checks = card('Holdings the history does not show',
      h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Shares a broker’s history never shows being bought (it starts after you got them, or skipped a reinvestment or reward) are filled in here: from shares sold before any buy, and from each broker’s own share counts when the account was linked. Each line says why.' }),
      openTable,
      h('div', { style: 'margin-top:10px', class: 'chips' }, h('button', { class: 'btn small', text: 'Match a share count', onclick: async () => {
        const sym = prompt('Symbol'); if (!sym) return;
        const q = prompt(`Shares of ${sym.toUpperCase()} your broker shows right now`); if (q === null || q === '') return;
        const r = await api('/api/reconcile', { json: { account_id: sd.accounts[0].id, symbol: sym, qty: q, source: 'your count' } }).catch((e) => ({ error: e.message }));
        alert(r.error ? r.error : r.changed.length ? `Changed by ${r.changed[0].diff > 0 ? '+' : ''}${r.changed[0].diff}` : 'Already matches.');
        refresh();
      } }), h('button', { class: 'btn small', text: 'Add a holding', onclick: () => {
        const sym = prompt('Symbol'); if (!sym) return; const q = prompt('Shares held before your first file'); if (!q) return; const c = prompt('Total cost in dollars (blank if unknown)', '');
        api('/api/opening', { json: { account_id: sd.accounts[0].id, symbol: sym, qty: q, cost: c } }).then(refresh);
      } })),
      est.length ? h('p', { class: 'note', text: `${est.length} transferred-in lots use the market price on the transfer day as cost, because the broker did not send the original cost.` }) : null);

    // accounts, each with a switch that leaves it out of everything without touching its data
    const acctSwitch = (a) => {
      const on = !a.hidden;
      return h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': `Count ${a.name} in Basis`,
        title: on ? 'Counted everywhere. Click to leave it out.' : 'Left out of every page. Click to count it again.', onclick: async (e) => {
          const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
          try {
            await api('/api/account/hide', { json: { id: a.id, hidden: on } });
            ST.dip = ST.moves = ST.doomFull = ST.doomBrief = ST.euphFull = ST.euphBrief = ST.intra = null;     // pages built from the old total
            await refresh();
          }
          catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
        } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    };
    const offCount = sd.accounts.filter((a) => a.hidden).length;
    const accts = card('Accounts',
      h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Switch an account off to leave it out of Basis entirely: net worth, charts, holdings, margin, income and the dashboards all work as if it did not exist. It keeps syncing, so switching it back on brings it back up to date.' }),
      offCount ? h('p', { class: 'acoff', text: `${offCount} account${offCount === 1 ? ' is' : 's are'} switched off and not counted anywhere.` }) : null,
      table([
      { label: 'Counted', sort: (a) => (a.hidden ? 0 : 1), get: (a) => acctSwitch(a) },
      { label: 'Name', cls: (a) => (a.hidden ? 'faint' : ''), get: (a) => a.name }, { label: 'Broker', m: true, get: (a) => a.broker }, { label: 'Type', m: true, get: (a) => a.kind },
      { label: 'Margin', get: (a) => (a.margin ? 'yes' : 'no') },
      { label: '', r: true, get: (a) => h('button', { class: 'btn small', text: 'Edit', onclick: () => {
        const name = prompt('Account name', a.name); if (!name) return; const margin = confirm('Is this a margin account? OK = yes, Cancel = no');
        api('/api/account', { json: { id: a.id, name, broker: a.broker, kind: a.kind, margin } }).then(refresh);
      } }) }], sd.accounts),
      h('div', { style: 'margin-top:10px' }, h('button', { class: 'btn small', text: 'Add an account', onclick: () => {
        const name = prompt('Account name (for example Fidelity Brokerage)'); if (!name) return;
        const broker = prompt('Broker (robinhood, fidelity, schwab, other)', 'fidelity') || 'other';
        const kind = prompt('Type (taxable, roth, traditional, hsa, other)', 'taxable') || 'taxable';
        api('/api/account', { json: { name, broker, kind, margin: false } }).then(refresh);
      } })));

    // other assets
    const man = card('Other assets', h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Things no link or export covers, like a crypto wallet or cash at a bank. With a symbol (BTC-USD) the value follows the live price.' }),
      table([{ label: 'Name', get: (x) => x.label }, { label: 'Holding', get: (x) => (x.symbol ? `${qty(x.qty)} ${x.symbol}` : '') }, { label: 'Value', r: true, get: (x) => (x.symbol ? 'live' : money(x.value, 0)) },
        { label: 'Note', m: true, get: (x) => h('span', { class: 'dim', style: 'font-size:12.5px', text: x.note }) },
        { label: '', r: true, get: (x) => h('button', { class: 'btn small', text: 'Edit', onclick: () => editManual(x) }) }], sd.manual),
      h('div', { style: 'margin-top:10px' }, h('button', { class: 'btn small', text: 'Add an asset', onclick: () => editManual({}) })));
    function editManual(x) {
      const label = prompt('Name (blank to delete)', x.label || ''); if (label === null) return;
      if (!label && x.id) { api('/api/manual/delete', { json: { id: x.id } }).then(refresh); return; }
      const sym = prompt('Live symbol, like BTC-USD (blank for a fixed value)', x.symbol || ''); if (sym === null) return;
      let q = null, v = null;
      if (sym) { q = prompt('How many', x.qty == null ? '' : x.qty); if (q === null) return; } else { v = prompt('Value in dollars', x.value == null ? '' : x.value); if (v === null) return; }
      api('/api/manual', { json: { id: x.id, label, symbol: sym, qty: q, value: v, kind: sym ? 'crypto' : 'other', note: x.note || '' } }).then(refresh);
    }

    // option rules
    const r = sd.option_rules;
    const tl = h('input', { type: 'number', step: '0.1', value: r.target_low, style: 'width:80px' }), th = h('input', { type: 'number', step: '0.1', value: r.target_high, style: 'width:80px' });
    const watch = h('input', { type: 'text', value: (r.watch || []).join(', '), style: 'min-width:260px;flex:1' });
    const macro = h('input', { type: 'text', value: (r.macro_dates || []).join(', '), placeholder: '2026-12-09, 2026-12-10', style: 'min-width:260px;flex:1' });
    const symRules = h('textarea', { rows: 8, style: 'width:100%;font-family:var(--mono);font-size:12.5px' }); symRules.value = JSON.stringify(r.symbols, null, 1);
    const rmsg = h('div', { class: 'msg' });
    const rules = card('Options menu rules', h('div', { class: 'form' },
      h('div', { class: 'line' }, h('label', { class: 'f' }, 'Weekly target low %', tl), h('label', { class: 'f' }, 'high %', th)),
      h('label', { class: 'f' }, 'Put watch list', watch),
      h('label', { class: 'f' }, 'News days to wait on (FOMC, CPI, jobs)', macro),
      h('label', { class: 'f' }, 'Per-stock rules (no_puts, calls_above_basis, keep_uncovered, max_contracts, long_dated, note)', symRules),
      h('div', {}, h('button', { class: 'btn primary', text: 'Save rules', onclick: async () => {
        try {
          await api('/api/option-rules', { json: { target_low: tl.value, target_high: th.value, watch: watch.value.split(/[\s,]+/), macro_dates: macro.value.split(/[\s,]+/).filter(Boolean), symbols: JSON.parse(symRules.value) } });
          ST.menu = null; rmsg.textContent = 'Saved. The menu rebuilds on its next visit.';
        } catch (e) { rmsg.textContent = e.message; }
      } })), rmsg));

    // maintenance overrides
    const ov = sd.maintenance;
    const marginAccts = sd.accounts.filter((a) => a.margin);
    const ovIn = h('input', { type: 'text', value: Object.entries(ov).map(([k, v]) => `${k}=${v}`).join(', '), placeholder: 'MSTR=100, SMCI=50', style: 'flex:1;min-width:240px' });
    const pasteIn = h('textarea', { rows: 5, placeholder: 'Paste the positions table from your broker’s margin screen (on Robinhood: Account, Margin, Positions). Basis reads each symbol and its maintenance ratio.', style: 'width:100%;font-family:var(--mono);font-size:12.5px' });
    const pasteMsg = h('div', { class: 'msg' });
    const pasteAcct = marginAccts.length > 1 ? h('select', {}, marginAccts.map((a) => h('option', { value: a.id, text: a.name }))) : null;
    const maint = card('Margin rates per stock', h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Your broker sets a maintenance rate for each stock (25% for most, more for volatile ones, 100% for some it will not lend on). Paste its margin table below, or enter rates as SYMBOL=percent. Holdings without one use 25%, scaled so the total matches what your broker shows if you have entered that.' }),
      h('div', { class: 'form' }, pasteIn, pasteAcct ? h('label', { class: 'f' }, 'Account', pasteAcct) : null,
        h('div', { style: 'display:flex;gap:12px;align-items:center;flex-wrap:wrap' }, h('button', { class: 'btn primary', text: 'Read the table', onclick: async () => {
          const got = marginTable(pasteIn.value);
          const n = Object.keys(got.rates).length;
          if (!n) { pasteMsg.textContent = 'No rates found. Copy the whole table, symbols and the Maint ratio column included.'; return; }
          try {
            const aid = pasteAcct ? +pasteAcct.value : (marginAccts[0] || sd.accounts[0]).id;
            await api('/api/maintenance', { json: { account_id: aid, overrides: got.rates, requirement: got.total } });
            pasteMsg.textContent = `Saved ${n} rate${n === 1 ? '' : 's'}` + (got.total ? ', and the total requirement to calibrate the rest.' : '.');
            pasteIn.value = ''; await refresh();
          } catch (e) { pasteMsg.textContent = e.message; }
        } }), pasteMsg)),
      h('div', { class: 'line', style: 'display:flex;gap:8px;flex-wrap:wrap;margin-top:14px' }, ovIn, h('button', { class: 'btn', text: 'Save', onclick: async () => {
        const o = {}; for (const part of ovIn.value.split(',')) { const [k, v] = part.split('='); if (k && k.trim()) o[k.trim().toUpperCase()] = v == null ? '' : v.trim(); }
        for (const k of Object.keys(ov)) if (!(k in o)) o[k] = '';
        await api('/api/maintenance', { json: { account_id: (marginAccts[0] || sd.accounts[0]).id, overrides: o } }); await refresh();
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
    // only a home-server copy with a phone address set (config.json, phone_url) can go on a phone; the desktop program never shows this
    const install = phone && m.app && m.app.phone_url ? card('Put it on your phone', h('ol', { class: 'dim', style: 'font-size:13.5px;margin:0;padding-left:18px' },
      h('li', { text: `Open ${m.app.phone_url} on your phone.` }),
      h('li', { text: 'iPhone: in Safari, tap Share, then Add to Home Screen.' }),
      h('li', { text: 'Android: in Chrome, open the menu, then Add to Home screen.' }),
      h('li', { text: 'It opens full screen, like an app.' }))) : null;
    const notif = card('Phone alerts', h('div', { class: 'loading', text: 'Loading' }));
    const onPhone = m.app && m.app.mode === 'desktop' ? h('div', { class: 'card' }, h('div', { class: 'loading', text: 'Loading' })) : null;
    const smBox = m.app && m.app.servermode ? h('div', { class: 'card' }, h('div', { class: 'loading', text: 'Loading' })) : null;
    const desk = canNotify() ? card('Notifications', h('div', { class: 'loading', text: 'Loading' })) : null;
    const about = h('div', { class: 'card about' }, h('div', { class: 'loading', text: 'Loading' }));

    // settings first, then accounts, then the data behind them
    // Features: every switch; then Settings, with the selling rules while selling is on
    const featCards = [[sellCard(m), tradeCard(m), marginSwitchCard(m), estCard(m)],
      [bitcoinCard(m), crystalCard(m), congressCard(m), nfaCard(m), pagesCard(m)]];
    const col = (...k) => h('div', { class: 'grid' }, ...k.filter(Boolean));
    const sect = (id, title, ...kids) => h('section', { class: 'setsec', id: 'set-' + id }, title ? h('h2', { class: 'section-title', text: title }) : null, ...kids);
    const jumps = h('nav', { class: 'chips setjump', 'aria-label': 'Sections' }, [['features', 'Features'], ['settings', 'Settings'], ['accounts', 'Accounts'], ['data', 'Your data'], ['about', 'About']].map(([k, l]) =>
      h('button', { type: 'button', class: 'chip', text: l, onclick: () => { const el = document.getElementById('set-' + k); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' }); } })));
    fill(holder, jumps,
      sect('features', 'Features', h('div', { class: 'grid g2' }, col(...featCards[0]), col(...featCards[1]))),
      sect('settings', 'Settings', h('div', { class: 'grid g2' }, col(m.sells_options ? rules : null, countryCard(m), types, install), col(onPhone, smBox, desk, phone ? notif : null, m.margin_on ? maint : null))),
      sect('accounts', 'Accounts', h('div', { class: 'grid g2' }, accts, col(connect, man))),
      sect('data', 'Your data', h('div', { class: 'grid g2' }, up, checks)),
      sect('about', '', h('div', { class: 'block' }, about)));
    if (phone) notifCard(notif);
    if (desk) deskCard(desk);
    if (onPhone) phoneCard(onPhone);
    if (smBox) serverModeCard(smBox);
    snapCard(connect, sd);
    aboutCard(about);
  }

  async function snapCard(box, sd) {
    const d = await api('/api/snaptrade').catch((e) => ({ error: e.message }));
    const title = h('h2', { text: 'Linked brokerages (SnapTrade)' });
    if (d.error) { fill(box, title, h('p', { class: 'down', text: d.error })); return; }
    const msg = h('div', { class: 'msg', text: ST.snapMsg || '' });
    ST.snapMsg = '';
    const again = () => snapCard(box, sd);
    const after = async () => { ST.menu = null; await load(true); render(); };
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
        fill(linkSlot, h('button', { class: 'btn primary', type: 'button', text: 'Open SnapTrade to sign in', onclick: () => openLink(r.url) }),
          h('span', { class: 'faint', style: 'font-size:12.5px;align-self:center', text: 'The link works for 5 minutes. Come back and tap Sync when done.' }));
      } catch (er) { msg.textContent = er.message; }
      e.target.disabled = false;
    } });
    const acctSel = (row) => h('select', { onchange: async (e) => { await api('/api/snaptrade/map', { json: { snap_id: row.snap_id, account_id: e.target.value } }); after(); } },
      sd.accounts.map((a) => h('option', { value: a.id, text: a.name + (a.hidden ? ' (switched off)' : ''), selected: a.id === row.account_id })));
    const conns = [...new Set(d.linked.map((r) => r.authorization_id).filter(Boolean))];
    fill(box, title,
      h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: `Key ending ${d.key_tail} saved. ` + (d.last_sync ? `Last sync ${d.last_sync.replace('T', ' ')}. Syncs every hour in market hours, every 6 hours otherwise. Transactions arrive a day late (SnapTrade refreshes them daily); balances and positions are live.` : 'Not synced yet.') }),
      h('div', { class: 'chips' }, connectBtn('Link a brokerage', null),
        h('button', { class: 'btn', text: 'Sync now', onclick: async (e) => {
          e.target.disabled = true; msg.textContent = 'Syncing (can take a minute)';
          try { const r = await api('/api/snaptrade/sync', { json: {} }); ST.snapMsg = `Synced ${r.accounts} account(s), ${r.new_rows} new transactions.` + (r.errors.length ? ' Problems: ' + r.errors.join('; ') : ''); await after(); }
          catch (er) { msg.textContent = er.message; e.target.disabled = false; }
        } }),
        h('button', { class: 'linkish', text: 'Replace keys', onclick: () => { box.dataset.editKeys = '1'; again(); } })),
      linkSlot, msg, d.last_error ? h('p', { class: 'down', style: 'font-size:13px', text: d.last_error }) : null,
      d.linked.length ? h('div', { style: 'margin-top:12px' }, table([
        { label: 'Broker account', get: (r) => h('div', {}, h('div', { text: `${r.institution} ${r.name || ''}` }), h('div', { class: 'faint', style: 'font-size:12px', text: (r.number || '') + (r.last_error ? '  ' + r.last_error : '') })) },
        { label: 'Shows as', get: (r) => acctSel(r) },
        { label: 'Synced', r: true, m: true, get: (r) => (r.synced_at ? r.synced_at.slice(5, 16).replace('T', ' ') : '-') }], d.linked)) : null,
      d.diffs.length && d.suspicious ? h('p', { class: 'warn', style: 'font-size:13.5px;margin-top:14px', text: `The broker's list differs on ${d.diffs.length} holdings, which looks like an incomplete answer from SnapTrade rather than real differences. Matching is off until a sync looks normal.` }) : null,
      d.diffs.length && !d.suspicious ? h('div', { style: 'margin-top:14px' }, h('h3', { text: 'Share counts that differ from the broker' }),
        h('p', { class: 'faint', style: 'font-size:12.5px;margin:0 0 6px', text: 'A trade from today shows up here until SnapTrade sends its transaction tomorrow; match only differences that last.' }), table([
        { label: 'Account', get: (r) => r.account }, { label: 'Holding', get: (r) => h('span', { class: 'sym', text: r.symbol }) },
        { label: 'Console', r: true, get: (r) => qty(r.ours) }, { label: 'Broker', r: true, get: (r) => qty(r.theirs) },
        { label: '', r: true, get: (r) => h('button', { class: 'btn small', text: 'Match', onclick: async () => { await api('/api/snaptrade/match', { json: { symbol: r.symbol } }); after(); } }) }], d.diffs),
        h('div', { style: 'margin-top:8px' }, h('button', { class: 'btn small', text: 'Match all', onclick: async () => { await api('/api/snaptrade/match', { json: {} }); after(); } }))) : null,
      conns.length ? h('div', { style: 'margin-top:12px' }, conns.map((c) => h('button', { class: 'btn small danger', text: 'Disconnect ' + (d.linked.find((r) => r.authorization_id === c) || {}).institution, onclick: async () => {
        if (!confirm('Remove this brokerage connection at SnapTrade? Its history stays here.')) return;
        await api('/api/snaptrade/disconnect', { json: { authorization_id: c } }).catch((e) => alert(e.message)); again();
      } }))) : null);
  }

  // which alerts go out, shared by the phone and the desktop: one setting for both
  function alertKinds(a) {
    const chk = (k, text) => h('label', { style: 'display:flex;gap:8px;align-items:center;font-size:14px' },
      h('input', { type: 'checkbox', checked: !!a[k], onchange: (e) => api('/api/alerts', { json: { [k]: e.target.checked } }) }), text);
    const thr = h('input', { type: 'number', value: a.margin_threshold, style: 'width:100px', onchange: (e) => api('/api/alerts', { json: { margin_threshold: e.target.value } }) });
    const mv = h('input', { type: 'number', step: '0.5', value: a.big_move_pct, style: 'width:80px', onchange: (e) => api('/api/alerts', { json: { big_move_pct: e.target.value } }) });
    return h('div', { class: 'form', style: 'margin-top:10px' },
      chk('weekly', 'The weekly review, Monday at 9:45 (Eastern)' + (ST.model && ST.model.sells_options ? ', with the options menu' : '')),
      chk('monday_menu', ST.model && ST.model.sells_options ? 'The options menu, Monday at 9:45 (Eastern), on its own when the weekly review is off' : 'The options menu, Monday at 9:45 (Eastern)'),
      chk('news', 'Big news on your 10 largest holdings (earnings, guidance, deals, lawsuits, rating changes, big moves)'),
      ST.model && ST.model.sells_options ? chk('called_away', 'Shares called away (asks if you want them back)') : null,
      ST.model && ST.model.sells_options ? chk('roll', 'A covered call in the money reaches its roll window') : null,
      ST.model && ST.model.sells_options && ST.model.bitcoin_on ? chk('btc_calls', 'Covered calls on a bitcoin fund with calls every weekday (IBIT), each trading morning at 9:45 (Eastern)') : null,
      ST.model && ST.model.sells_options ? chk('calls_today', 'Calls due on your weekly rhythm, each trading morning at 9:45 (Eastern), with the week against your premium goal') : null,
      ST.model && ST.model.sells_options ? h('div', { class: 'line' }, chk('open_orders', 'Limit orders to leave for the next open, the night before each market day, at'),
        h('select', { 'aria-label': 'When the orders for the open go out', onchange: (e) => api('/api/alerts', { json: { open_orders_hour: +e.target.value } }) },
          [18, 19, 20, 21, 22, 23, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9].map((hr) => h('option', { value: String(hr), selected: +a.open_orders_hour === hr,
            text: `${hr % 12 || 12} ${hr < 12 ? 'AM' : 'PM'}` }))), h('span', { style: 'font-size:14px', text: 'Eastern' })) : null,
      ST.model && ST.model.trades_options ? chk('bands', 'Bollinger band setups that tested well, from 3:30 (Eastern)') : null,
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
      isLocalPage() && APP().mode === 'desktop' ? h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Turn them on from your phone: open Basis from its Home Screen icon, go to Data and settings, and tap Turn on for this device here.' })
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
          h('p', { text: 'Your phone doesn’t run Basis. It opens the Basis on this computer, through Tailscale: a free app that connects your own phone and computer to each other privately. Nobody else can open it, and nothing goes through us.' })),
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
            h('li', { text: 'Windows Update won’t restart it on its own while you’re signed in.' }),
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
        return [h('p', { class: 'pslead', text: 'Basis needs a secure web address that only your own devices can open. Tailscale makes one for free. Click the button.' }), h('div', { class: 'acts' }, btn), out];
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
        h('p', { class: 'pslead', text: 'Basis can send alerts to your phone: the weekly review, big news on what you own, a roll window opening, and this computer shutting down.' }),
        steps('On your phone, open Basis from its Home Screen icon.', 'Tap More at the bottom, then Data and settings.',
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
          h('li', { text: 'This setup lives in Data and settings, under Basis on your phone.' })))] },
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
    const on = !!(d.servermode && d.servermode.on), msg = h('span', { class: 'faint', style: 'font-size:12.5px' });
    const sw = h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'Basis Server Mode',
      onclick: async () => {
        sw.disabled = true; msg.textContent = 'Windows is asking for permission. Click Yes.';
        try {
          const r = await api('/api/servermode', { json: { on: !on } });
          msg.textContent = r.declined ? 'Windows didn’t get permission, so nothing changed.' : '';
          if (!r.declined) { d.servermode = r; sw.setAttribute('aria-checked', String(r.on)); sw.lastChild.textContent = r.on ? 'On' : 'Off'; if (after) after(r); }
        } catch (e) { msg.textContent = e.message; }
        sw.disabled = false;
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    return h('div', { class: 'pssw' }, sw, msg);
  }

  // Data and settings: Basis on your phone. Set up: its address with a code to scan, and each part's state.
  async function phoneCard(box) {
    const title = ht('Basis on your phone');
    const d = await api('/api/phone').catch((e) => ({ error: e.message }));
    if (!box.isConnected) return;
    if (d.error) { fill(box, title, h('p', { class: 'down', text: d.error })); return; }
    if (!d.local && !d.service) {                          // opened through Tailscale: on the phone itself, or another device
      fill(box, title, h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'You’re using Basis through its private Tailscale address.' }),
        steps('iPhone: in Safari, tap Share, then Add to Home Screen.', 'Android: in Chrome, tap ⋮, then Add to Home screen.', 'Then open Basis from its Home Screen icon and turn on Phone alerts below.'));
      return;
    }
    const t = d.tailscale || {}, s = d.seen || {}, on = phoneOnline(d);
    if (!d.address) {
      fill(box, title, h('p', { class: 'dim', style: 'font-size:13.5px;margin-top:0', text: 'Use Basis on your phone like an app, with alerts. Your phone opens Basis on this computer through Tailscale, a free app that links your own devices privately. This computer does the work, so it stays on. It takes about 10 minutes, and Basis walks you through each step.' }),
        h('div', { class: 'acts' }, h('button', { class: 'btn primary', text: 'Set it up', onclick: () => phoneSetup(0) })),
        d.service ? null : h('p', { class: 'note' }, 'Have a computer that’s always on, like a home server? ', h('a', { href: HOME_SERVER, onclick: (e) => { e.preventDefault(); openLink(HOME_SERVER); }, text: 'Basis for home servers' }), ' is the best way to use Basis on your phone.'));
      return;
    }
    const row = (good, text) => h('div', { class: good ? 'psok' : 'pswait' }, good ? ci(CI.check) : h('i', { class: 'psdot' }), h('span', { text }));
    fill(box, title,
      h('div', { class: 'psaddr' }, qrImg(d.address, 120, 'Basis on your phone'),
        h('div', {}, h('p', { class: 'dim', style: 'margin:0 0 6px;font-size:13.5px', text: 'Your phone opens Basis at:' }), h('b', { class: 'mono', text: d.address }),
          h('p', { class: 'faint', style: 'margin:6px 0 0;font-size:12.5px', text: 'Scan the code with your phone’s camera. Only devices signed in to your Tailscale can open it.' }))),
      h('div', { class: 'pslist' },
        row(signedIn(d), signedIn(d) ? `Tailscale is on here${t.account ? `, signed in as ${t.account}` : ''}` : 'Tailscale is off or signed out on this computer'),
        row(!!on, on ? `Your ${on.os} “${on.name}” is connected` : 'No phone connected to Tailscale right now'),
        row(addressReady(d), addressReady(d) ? 'The address points at Basis' : 'The address isn’t pointing at Basis: run the setup again'),
        row(!!s.home, s.home ? `On your ${s.device || 'phone'}’s Home Screen` : s.browser ? 'Opened on your phone, not yet on its Home Screen' : 'Not opened on a phone yet'),
        row(!!(d.alerts && d.alerts.length), d.alerts && d.alerts.length ? `Alerts on for your ${d.alerts.map((a) => a.label).join(' and ')}` : 'Alerts are off on your phone')),
      d.service ? null : h('div', { class: 'acts' }, h('button', { class: 'btn small', text: 'Walk me through it again', onclick: () => phoneSetup(1) }),
        h('button', { class: 'btn danger small', text: 'Stop using a phone', onclick: async () => {
          if (!window.confirm('Take Basis off its Tailscale address? The app on your phone will stop opening.')) return;
          await api('/api/phone', { json: { action: 'forget' } }).catch((e) => alert(e.message)); phoneCard(box);
        } })));
  }

  // Data and settings: Basis Server Mode (Windows), with each part as it is now.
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
      row(d.update_policy === 1, d.update_policy === 1 ? `Windows Update won’t restart it on its own while you’re signed in${d.edition === 'Home' ? ' (Windows Home may still restart for an update; Basis starts again when you sign in)' : ''}` : 'Windows Update can restart it on its own'),
      row(d.signin, d.signin ? 'Basis starts when you sign in to Windows' : 'Basis starts only when you open it'),
      row(d.on, d.on ? 'Closing Basis’s window leaves it running' : 'Closing Basis’s window stops it')];
    fill(box, title,
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'Keeps this computer awake and Basis running, so Basis on your phone always opens. Turning it on or off asks Windows for permission (click Yes), and off puts every setting back the way it was.' }), smSwitch({ servermode: d }, () => serverModeCard(box))),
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
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Stock analysis', helpIcon('Stock analysis')),
      h('p', { class: 'sub', text: 'Any stock, fund or coin from Yahoo, graded against VOO, the M2 money supply, its own past, and every era of doom and euphoria since 2010.' })),
      sym ? h('a', { class: 'more', href: '/stock', text: 'All graded stocks' }) : null), form);
    const body = h('div', {}, loadingView(sym ? `Pulling ${sym} from Yahoo` : 'Grading your stocks', sym ? 'The first look at a ticker fetches its whole history since 2009. After that it opens at once.' : null));
    page.append(body);
    if (!sym) return stockList(body);
    const d = await api('/api/stock?s=' + encodeURIComponent(sym)).catch((e) => ({ error: e.message }));
    if (ST.page !== 'stock' || !body.isConnected || stockSym() !== sym) return;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    if (d.symbol !== sym) history.replaceState({}, '', '/stock?s=' + encodeURIComponent(d.symbol));
    stockDetail(body, d);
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

  // Crystal Ball: the Bitcoin cycle guide (fin/crystal.py), drawn by the same files as bitcoin.connoraherne.com/crystal-ball
  // (web/crystal, brought over from the site's source by tools/crystal_sync.py). Bitcoin's price is not yours, so the
  // page is marked data-public and hiding amounts leaves it alone.
  let crystalMod = null;
  // ---- Bitcoin tab (setting bitcoin_on): every sat held, as coins, in spot funds and through treasury companies; the Crystal Ball's
  // cycle chart; the next top in your sats; a buying guide; covered calls on the bitcoin held in shares; the stack over
  // time (fin/bitcoin.py). One page, in Bitcoin's orange.
  const sats = (v) => (!isNum(v) ? '-' : CENSOR ? HID : Math.round(v).toLocaleString('en-US'));
  const btcOf = (v) => (!isNum(v) ? '-' : CENSOR ? HID : (v / 1e8).toLocaleString('en-US', { minimumFractionDigits: 4, maximumFractionDigits: 4 }));
  const axisSats = (v) => (Math.abs(v) >= 1e6 ? (v / 1e6).toFixed(Math.abs(v) >= 1e7 ? 0 : 1) + 'M' : Math.abs(v) >= 1e3 ? Math.round(v / 1e3) + 'K' : String(Math.round(v)));
  const monYr = (iso) => (iso ? new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { month: 'short', year: 'numeric' }) : '-');
  const bps8 = (v) => (!isNum(v) ? '-' : v >= 0.01 ? v.toFixed(4) : v.toFixed(8));
  Object.assign(HELP, {
    'Bitcoin': [
      'Your bitcoin and the Crystal Ball on one page: the strip on top sums up your sats, what they come to at the next top, the buying guide and how far Bitcoin can fall before a margin call; the cycle chart follows, then where your sats are, the buying guide, calls to sell, your stack and option income. The Crystal Ball\u2019s full reading and its sections are at the foot.',
      'Every sat you hold. Coins count as they are. A spot fund holds a set amount of bitcoin per share. A treasury company counts the bitcoin one common share owns once the company’s debt and preferred stock are paid, since those come first (its cash counts toward paying them).',
      'Average cost is what you paid for each bitcoin you hold now: every holding’s cost over its bitcoin today. A fund’s bitcoin per share barely changes, so its cost per bitcoin is close to what you paid. A company’s is the bitcoin a share owns after its debt and preferred stock, which are in dollars, so as Bitcoin rises a share owns more of it and the cost per bitcoin falls a little (and the other way). Holdings with no known cost are left out.',
      'Verified means the figure is the issuer’s or the company’s own, read from what it publishes: iShares for IBIT (each day’s NAV over the bitcoin price it was struck at), Strategy’s live dashboard for MSTR, Twenty One’s site for XXI. Calculated means Basis worked it out: a fund’s price against Bitcoin’s every 5 minutes over 5 trading days (within about 0.1%), or a company’s bitcoin from CoinGecko’s public list, its debt from its latest balance sheet and its shares from Yahoo. Preferred stock and futures or leveraged funds are listed but not counted.'],
    'Your stack': [
      'Day and week: a reading of your sats every few minutes, live while this page is open. A buy or sale shows as a step (a green or red mark), once your broker reports the new count; the rest of a change is a share\u2019s bitcoin moving: a company\u2019s debt and preferred are in dollars, so as Bitcoin falls they claim more of its bitcoin and each share owns less (and the other way), and Strategy\u2019s own figures update through the day.',
      'Month, year and all: each day\u2019s shares and coins at that day\u2019s bitcoin per share (orange), beside the same shares at today\u2019s (dashed: buying and selling only, so the gap is what a share\u2019s bitcoin moving did). A fund\u2019s bitcoin per share only shrinks by its fee; a company\u2019s is today\u2019s balance sheet at each day\u2019s Bitcoin close, so share issuance before today is not in it. The bars are each day\u2019s change: green for a buy, red for a sale, orange for a share\u2019s bitcoin moving. Under the chart, what moved your stack over the range.'],
    'Where your sats are': ['Each holding’s sats, its bitcoin per share and where that figure comes from. mNAV is what the company is valued at, its debt and preferred stock included, over the bitcoin it holds (the company’s own figure when it publishes one). Under it, a share’s price against the bitcoin it owns after those: under 0% you pay less than that bitcoin is worth.'],
    'At the next top': ['Your sats today at the Crystal Ball’s next top: the middle of every take on its price and date, and the range they span. Nothing bought or sold between, and before the yearly fees a fund takes out in bitcoin. The bottom line is where the takes put this cycle’s bottom, if it is still ahead.'],
    'Buying guide': [
      'From where the Crystal Ball puts Bitcoin: three times your usual under the realized price (every past bottom closed there), under the crowd’s bottom, or so far under the 200-week average that 98% of weekly closes since 2014 sat higher; twice under the 200-week average or in the bottom zone; your usual between the bottom and fair value; half over fair value; nothing once Bitcoin is in the next top’s range.',
      'The levels are the Crystal Ball’s prices under today’s, worth a standing buy order, shown in Bitcoin and in the fund. Margin room is how much more of the fund fits before your margin alert line, and how far Bitcoin alone could fall (everything else held still) before a margin call, now and after buying half of it.'],
    'Ways to add bitcoin': ['What a whole bitcoin costs through each: the share price over its bitcoin per share (for a company, after its debt and preferred stock), against Bitcoin’s own price. Maintenance is the margin your broker holds back for each dollar of it; sats per $1 of maintenance is how much bitcoin each dollar of margin room carries.'],
    'Option income on your bitcoin': ['Every call and put you sold on a bitcoin fund or company (the ones counted on this page, past ones too): what each kept once it closed, by stock and by month, and in sats at Bitcoin’s close the day it ended. It is in your Options totals as well; this is the bitcoin part of them. Bought options are trades, not income, and are left out, as on the Income page.'],
    'Covered calls on your bitcoin': [
      'The shortest expiry with a call worth selling, one contract per strike, as many strikes as you have 100-share lots not already covered, safest first. The safest is the highest strike that still pays your weekly target (scaled to the days) and at least 5 cents a share; the riskiest is the closest strike with no more than a 30% chance of the shares being called (its delta); the rest sit evenly between.',
      'Bitcoin at is the Bitcoin price where the call starts to cost you: the strike over the fund’s bitcoin per share. A week at this pace is the premium over the share price for the days to expiry, times a week. Sell at: start at the middle of the bid and ask and come down a cent at a time, no lower than the bid. Bitcoin trades on weekends, so a call over a weekend carries its moves.',
      'IBIT has calls expiring every weekday, so most days the pick is that day’s calls, until 1:30 (Eastern); after that, the next day’s. Each trading morning at 9:45 (Eastern) Basis sends the day’s list as an alert (Data and settings, Phone alerts or Notifications).'],
  });

  // One page: your bitcoin, then the Crystal Ball's cycle chart, then where your sats are, the buying guide, calls to
  // sell, your stack and option income; the Crystal Ball's reading and its sections at the foot. /crystal opens it too.
  async function bitcoinPage(page, m, focus) {
    page.classList.add('wide', 'btcpage');
    if (!m.bitcoin_on) {                                  // switched off: what the tab is, and its switch
      page.append(h('div', { class: 'head bthead' }, h('div', {}, h('h1', {}, h('span', { class: 'btcmark', 'aria-hidden': 'true', text: '₿' }), 'Bitcoin', helpIcon('Bitcoin')),
        h('p', { class: 'sub', text: 'Your sats, where Bitcoin is in its four-year cycle, and what to do about it.' }))), bitcoinCard(m));
      return;
    }
    const alive = () => (ST.page === 'bitcoin' || ST.page === 'crystal') && body.isConnected;
    const quote = h('div', { class: 'quote' });
    const btn = h('button', { class: 'btn', text: 'Refresh', onclick: async (e) => { e.target.disabled = true; e.target.textContent = 'Fetching'; ST.btc = await api('/api/bitcoin?refresh=1').catch((er) => ({ error: er.message })); render(); } });
    page.append(h('div', { class: 'head bthead' },
      h('div', {}, h('h1', {}, h('span', { class: 'btcmark', 'aria-hidden': 'true', text: '₿' }), 'Bitcoin', helpIcon('Bitcoin')),
        h('p', { class: 'sub', text: 'Your sats, where Bitcoin is in its four-year cycle, and what to do about it.' })),
      h('div', { class: 'bthead-r' }, m.crystal_on ? h('div', { class: 'cbx', 'data-public': '' }, quote) : null, btn)));
    const body = h('div', {}, loadingView('Counting your sats', 'Measuring each fund against Bitcoin and reading the option chains.'));
    page.append(body);
    const cbP = m.crystal_on ? crystalData(alive) : Promise.resolve(null);
    const d = ST.btc || await api('/api/bitcoin').catch((e) => ({ error: e.message }));
    if (!alive()) return;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    ST.btc = d;
    setTimeout(() => { if (ST.btc === d) ST.btc = null; }, 60 * 1000);
    const cycle = h('section', { class: 'block btcycle', id: 'cycle' }, m.crystal_on ? loadingView('Reading the Bitcoin cycle', 'The first look fetches the whole history since 2010. After that it opens at once.') : crystalCard(m));
    const deep = h('section', { class: 'block' });
    fill(body, btcHero(d), h('section', { class: 'block' }, stackCard(d)), cycle,
      h('div', { class: 'odash split btmain' },
        h('div', { class: 'col' }, card('Where your sats are', satsTable(d)), d.income ? btcIncome(d) : null),
        h('div', { class: 'col' }, btcGuide(d), (d.calls || []).length ? btcCalls(d) : null)),
      deep,
      h('div', { class: 'nfa' }, h('b', { text: 'Not financial advice. ' }), 'The top, the bottom and the pace come from the Crystal Ball’s takes: educated guesses checked against three past cycles, which is not many. A margin loan can force a sale at the worst time; every figure here is an estimate.'));
    if (focus === 'cycle') requestAnimationFrame(() => cycle.scrollIntoView({ block: 'start' }));
    if (m.crystal_on) mountCycle(cycle, deep, quote, d, cbP, alive);
    let tickAt = 0;
    page.addEventListener('cb-price', (e) => {
      if (Date.now() - tickAt < 1000 || !(e.detail.price > 0) || !d.btc) return;
      tickAt = Date.now();
      livePrices(page, d, e.detail.price);
    });
  }
  // between the server's readings the page follows Coinbase's live price (the Crystal Ball's feed, which announces each
  // one): what your bitcoin is worth, and while the market is closed each estimated price, moved by its beta to Bitcoin
  // since the estimate (fin/estimate.py). A company's debt stays in dollars, so its bitcoin's worth moves by its gross sats.
  function livePrices(page, d, live) {
    const by = Object.fromEntries(d.rows.map((r) => [r.symbol, r]));
    const worth = (r) => { const g = r.sats_gross || r.sats; return (g * live - (g - r.sats) * d.btc) / 1e8; };
    const px = (r) => {
      if (r.kind === 'coin') return live;
      const b = r.est && (r.est.px || {})['BTC-USD'], beta = r.est && (r.est.factors.find(([f]) => f === 'BTC-USD') || [])[1];
      return b && isNum(beta) ? r.price * Math.pow(live / b, beta) : null;
    };
    page.querySelectorAll('[data-live]').forEach((el) => {
      const k = el.dataset.live, r = by[el.dataset.sym];
      if (k === 'total') el.textContent = money(d.rows.reduce((t, x) => t + worth(x), 0), 0);
      else if (k === 'worth' && r) el.textContent = money(worth(r), 0);
      else if (k === 'price' && r) { const v = px(r); if (isNum(v)) el.textContent = price(v, r.kind === 'coin' ? 0 : 2); }
      else if (k === 'pct' && r) { const v = px(r); if (isNum(v)) { el.textContent = spct(v / r.est.last - 1, 1); el.className = tone(v / r.est.last - 1); } }
    });
  }
  async function crystalData(alive) {
    let c;
    for (let tries = 0; tries < 40; tries++) {
      c = await api('/api/crystal').catch((e) => ({ error: e.message }));
      if (!alive() || !c.waiting) break;
      await new Promise((r) => setTimeout(r, 3000));
    }
    return c;
  }
  // the Crystal Ball's chart and forecasts under your numbers; its reading and its sections at the foot of the page
  async function mountCycle(box, deep, quote, d, cbP, alive) {
    const c = await cbP;
    if (!alive()) return;
    if (!c || c.on === false) { fill(box, crystalCard(ST.model)); return; }
    if (c.error || c.waiting) { fill(box, h('div', { class: 'alert bad', text: c.error || 'The Bitcoin history is still downloading. Try again in a minute.' })); return; }
    if (!document.getElementById('crystalCss')) document.head.append(h('link', { id: 'crystalCss', rel: 'stylesheet', href: '/static/crystal/crystal.css' }));
    crystalMod = crystalMod || await import('/static/crystal/page.js');
    if (!alive()) return;
    const root = h('div', { class: 'cbx cb-host', 'data-public': '' });
    fill(box, root);
    const cost = d.cost ? { avg: d.cost.avg, btc: CENSOR ? null : d.cost.btc } : null;
    crystalMod.mountInto(root, quote, c, { node: 'your Bitcoin node', cost });
    const evidence = root.querySelector(':scope > .cb-evidence'), stamp = root.querySelector(':scope > .stamp');
    if (!evidence) return;
    const read = evidence.firstElementChild;                     // the reading tiles stay with the chart
    if (read) root.insertBefore(read, evidence);
    fill(deep, h('h2', { class: 'section-title', text: 'The Crystal Ball, in depth' }), h('div', { class: 'cbx cb-host btdeep', 'data-public': '' }, evidence, stamp));
  }

  // the strip at the top: your sats, the next top, the buying guide, how far Bitcoin can fall before a margin call
  function btcHero(d) {
    const pr = d.projection, pc = d.pace, mg = d.margin;
    const kinds = [['coin', 'coins'], ['fund', 'funds'], ['company', 'companies']].filter(([k]) => d.by_kind[k] > 0);
    const cell = (cls, label, big, ...lines) => h('div', { class: 'bcell ' + (cls || '') }, h('div', { class: 'label', text: label }), big,
      ...lines.filter(Boolean).map((t) => (typeof t === 'string' ? h('div', { class: 'bsub', text: t }) : t)));
    const mix = kinds.map(([k, l]) => `${d.by_kind[k] / (d.sats || 1) < 0.005 ? 'under 1%' : pct(d.by_kind[k] / (d.sats || 1), 0)} ${l}`).join(', ')
      + (d.sats ? `; ${d.sats_verified >= d.sats * 0.9995 ? 'all' : pct(d.sats_verified / d.sats, 0)} verified` : '');
    const tight = mg && isNum(mg.drop_now) && mg.drop_now < 0.1;
    return h('div', { class: 'card bthero' },
      cell('me', 'Bitcoin you hold', h('div', { class: 'bbig' }, sats(d.sats), h('small', { text: 'sats' })),
        h('div', { class: 'bsub' }, `₿${btcOf(d.sats)}, worth `, h('span', { 'data-live': 'total', text: money(d.value, 0) })),
        d.cost ? `Average cost ${price(d.cost.avg, 0)} a bitcoin, ${spct(d.cost.gain, 0)} now` : null, mix),
      pr ? cell('', 'At the next top', h('div', { class: 'bbig up', text: money(pr.top.mid, 0) }),
        `Bitcoin ${price(pr.top_price.mid, 0)} around ${monYr(pr.top_date.mid)}, ${pr.times.toFixed(1)}x today`,
        `${money(pr.top.lo, 0)} to ${money(pr.top.hi, 0)} across the takes`,
        pr.bottom ? `At the bottom first (${price(pr.bottom.price, 0)}): ${money(pr.bottom.value, 0)}` : null)
        : cell('', 'At the next top', h('div', { class: 'bbig', text: '-' }), d.crystal_on ? 'The Crystal Ball is still reading' : 'Turn on the Crystal Ball below'),
      cell('', 'Buying guide', h('div', { class: 'bbig btcgo ' + (pc ? pc.key : ''), text: pc ? pc.label : '-' }),
        pc ? (pc.mult ? `${pc.mult}x your usual buy` : 'Hold what you have') : 'Needs the Crystal Ball', pc && d.ref && (d.levels || [])[0] ? `Next buy order: Bitcoin ${price(d.levels[0].btc, 0)}` : null),
      mg && isNum(mg.drop_now) ? cell(tight ? 'warn' : '', 'Bitcoin fall to a margin call', h('div', { class: 'bbig ' + (tight ? 'down' : ''), text: mg.drop_now >= 1 ? 'None' : spct(-mg.drop_now, 0) }),
        mg.btc_at_call ? `Bitcoin at ${price(mg.btc_at_call, 0)}, everything else held still` : 'Even Bitcoin at zero leaves room',
        tight ? 'Very close: see the Margin page' : null)
        : cell('', 'Bitcoin now', h('div', { class: 'bbig', text: price(d.btc, 0) }), isNum(d.btc_change) ? `${spct(d.btc_change / 100, 1)} today` : null));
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
    drawStack(box);
    return box;
  }
  function stackLive(box) {
    // the newest readings every minute while the page is open: the strip's sats tick, and the day and week views move
    clearInterval(ST.stackTimer);
    ST.stackTimer = setInterval(async () => {
      if (!box.isConnected) { clearInterval(ST.stackTimer); return; }
      const last = (ST.stackPts || []).at(-1);
      const got = await api('/api/btc-stack?since=' + (last ? last[0] : Math.floor(Date.now() / 1000) - 8 * 86400)).catch(() => null);
      if (!got || !got.points.length || !box.isConnected) return;
      ST.stackPts = (ST.stackPts || []).concat(got.points);
      const now = got.points.at(-1)[1], big = document.querySelector('.bthero .me .bbig');
      if (big && big.firstChild && big.firstChild.nodeType === 3) big.firstChild.textContent = sats(now);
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
        const got = await api('/api/btc-stack?since=' + (Math.floor(Date.now() / 1000) - 8 * 86400)).catch(() => ({ points: [] }));
        ST.stackPts = got.points || [];
        if (!box.isConnected || (ST.btcRange || '1M') !== R) return;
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
    fill(nowRow, h('span', { class: 'mono', text: `${sats(sat.at(-1))} sats` }), h('span', { class: tone(sat.at(-1) - sat[0]), text: ` ${ssats(sat.at(-1) - sat[0])} over the range` }));
    fill(legend, h('span', {}, mkKey(BTC_ORANGE), 'Sats held, at each day’s bitcoin per share'), h('span', {}, h('i', { class: 'dash' }), 'From buying and selling only'),
      h('span', {}, mkKey('var(--up)', true), 'A buy'), h('span', {}, mkKey('var(--down)', true), 'A sale'), h('span', {}, mkKey(SHARE_DRIFT, true), 'A share’s bitcoin moving'));
    const marks = [];
    dates.forEach((dt, i) => { for (const e of byDay[dt] || []) marks.push({ i, v: sat[i], color: e.qty > 0 ? 'var(--up)' : 'var(--down)' }); });
    const syms = Object.keys(st.by).sort((a, b) => (st.by[b].at(-1) || 0) - (st.by[a].at(-1) || 0));
    requestAnimationFrame(() => lineChart(plot, { dates, height: 300, label: 'Sats held each day',
      series: [{ name: 'Sats held', color: BTC_ORANGE, values: sat }, { name: 'Buying and selling only', color: 'var(--s-ref)', values: tr, dash: true }],
      marks, fmt: (v) => (CENSOR ? 'hidden' : sats(v) + ' sats'), yfmt: axisSatsStep,
      strip: { values: chg, colors: chg.map((v, i) => (Math.abs(ft[i]) >= Math.abs(fs[i]) && ft[i] ? (ft[i] > 0 ? 'var(--bar-up)' : 'var(--bar-down)') : SHARE_DRIFT)), height: 64, zero: true, fmt: stripSats },
      extraTip: (i) => {
        const rows = [];
        if (i) rows.push({ label: 'Change that day', value: ssats(chg[i]), cls: tone(chg[i]) });
        if (ft[i]) rows.push({ label: 'From buying and selling', value: ssats(ft[i]), cls: tone(ft[i]) });
        if (i && Math.abs(fs[i]) >= 1) rows.push({ label: 'From bitcoin per share', value: ssats(fs[i]), cls: tone(fs[i]) });
        for (const e of byDay[dates[i]] || []) rows.push({ label: `${e.qty > 0 ? 'Bought' : 'Sold'} ${qty(Math.abs(e.qty))} ${e.symbol === 'BTC-USD' ? 'BTC' : e.symbol}`, value: ssats(e.sats), cls: tone(e.sats) });
        for (const s of syms.slice(0, 5)) rows.push({ label: s === 'BTC-USD' ? 'Coins' : s, value: sats(st.by[s][i0 + i]) });
        return rows;
      } }));
    // what moved it over the range: buying and selling, and each holding's bitcoin per share
    const parts = [['Buying and selling', ft.slice(1).reduce((a, v) => a + v, 0), `${ev.length} change${ev.length === 1 ? '' : 's'} in holdings`]];
    for (const s of syms) {
      const by = st.by[s].slice(i0), traded = ev.filter((e) => e.symbol === s && e.date > dates[0]).reduce((a, e) => a + e.sats, 0);
      const drift = (by.at(-1) - by[0]) - traded;
      const r = (d.rows || []).find((x) => x.symbol === s);
      if (r && r.kind !== 'coin' && Math.abs(drift) >= 1) parts.push([`${s} per share`, drift, r.kind === 'company' ? 'its debt against Bitcoin’s price, and its own figures' : 'as the fund reports it']);
    }
    movedStrip(moved, parts, sat.at(-1) - sat[0]);
  }
  function drawStackLive(plot, legend, moved, nowRow, pts, d) {
    const x = pts.map((p) => p[0]), sat = pts.map((p) => p[1]);
    const t0 = x[0], t1 = x.at(-1), span = t1 - t0;
    const step = span <= 1.5 * 86400 ? 3 * 3600 : 86400, ticks = [];
    const fmtT = (t) => new Date(t * 1000).toLocaleString('en-US', step < 86400 ? { hour: 'numeric' } : { weekday: 'short' });
    for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step) ticks.push([t, fmtT(t)]);
    // a holding's count changing between two readings is a buy or a sale; the rest of a change is bitcoin per share moving
    const marks = [], trade = [0], drift = [0];
    for (let i = 1; i < pts.length; i++) {
      let tq = 0, sq = 0;
      const a = pts[i - 1][3], b = pts[i][3];
      for (const s of new Set([...Object.keys(a), ...Object.keys(b)])) {
        const [qa, ba] = a[s] || [0, (b[s] || [0, 0])[1]], [qb, bb] = b[s] || [0, ba];
        tq += (qb - qa) * bb * 1e8;
        sq += qa * (bb - ba) * 1e8;
      }
      trade.push(tq); drift.push(sq);
      if (Math.abs(tq) >= 1) marks.push({ i, v: sat[i], color: tq > 0 ? 'var(--up)' : 'var(--down)' });
    }
    fill(nowRow, h('span', { class: 'mono', text: `${sats(sat.at(-1))} sats` }), h('span', { class: tone(sat.at(-1) - sat[0]), text: ` ${ssats(sat.at(-1) - sat[0])} over the range` }),
      h('span', { class: 'faint', text: ` · live, a reading every few minutes` }));
    fill(legend, h('span', {}, mkKey(BTC_ORANGE), 'Sats held'), h('span', {}, mkKey('var(--up)', true), 'A buy'), h('span', {}, mkKey('var(--down)', true), 'A sale'));
    const when = (t) => new Date(t * 1000).toLocaleString('en-US', { weekday: 'short', hour: 'numeric', minute: '2-digit' });
    requestAnimationFrame(() => lineChart(plot, { dates: x.map((t) => new Date(t * 1000).toISOString().slice(0, 10)), x, xdomain: [t0, t1], xticks: ticks, height: 300,
      label: 'Sats held, a reading every few minutes', series: [{ name: 'Sats held', color: BTC_ORANGE, values: sat }], marks,
      fmt: (v) => (CENSOR ? 'hidden' : sats(v) + ' sats'), yfmt: axisSatsStep,
      strip: { values: sat.map((v, i) => (i ? v - sat[i - 1] : 0)), colors: trade.map((v, i) => (Math.abs(v) >= Math.abs(drift[i]) && v ? (v > 0 ? 'var(--bar-up)' : 'var(--bar-down)') : SHARE_DRIFT)), height: 56, zero: true, fmt: stripSats },
      titleFmt: (_, i) => when(x[i]),
      extraTip: (i) => {
        const rows = [];
        if (i) rows.push({ label: 'Since the reading before', value: ssats(sat[i] - sat[i - 1]), cls: tone(sat[i] - sat[i - 1]) });
        if (Math.abs(trade[i]) >= 1) rows.push({ label: 'From buying and selling', value: ssats(trade[i]), cls: tone(trade[i]) });
        if (i && Math.abs(drift[i]) >= 1) rows.push({ label: 'From bitcoin per share', value: ssats(drift[i]), cls: tone(drift[i]) });
        if (isNum(pts[i][2])) rows.push({ label: 'Bitcoin', value: price(pts[i][2], 0) });
        for (const [s, [q, b]] of Object.entries(pts[i][3]).sort((p1, p2) => p2[1][0] * p2[1][1] - p1[1][0] * p1[1][1]).slice(0, 5)) rows.push({ label: s === 'BTC-USD' ? 'Coins' : s, value: sats(q * b * 1e8) });
        return rows;
      } }));
    const parts = [['Buying and selling', trade.reduce((a, v) => a + v, 0), 'between readings']];
    const last = pts.at(-1)[3];
    for (const s of Object.keys(last)) {
      if (s === 'BTC-USD') continue;
      let dr = 0;
      for (let i = 1; i < pts.length; i++) { const a = pts[i - 1][3][s], b = pts[i][3][s]; if (a && b) dr += a[0] * (b[1] - a[1]) * 1e8; }
      const r = (d.rows || []).find((y) => y.symbol === s);
      if (Math.abs(dr) >= 1) parts.push([`${s} per share`, dr, r && r.kind === 'company' ? 'its debt against Bitcoin’s price, and its own figures' : 'as the fund reports it']);
    }
    movedStrip(moved, parts, sat.at(-1) - sat[0]);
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

  function satsTable(d) {
    const share = (r) => r.sats / (d.sats || 1);
    const kind = (r) => (r.kind === 'coin' ? `coins, ${r.accounts.join(', ')}` : `${r.kind === 'fund' ? 'spot fund' : 'treasury company'}, ${cnt(r.bps * 1e8)} sats a share`);
    const cols = [
      { label: 'Holding', get: (r) => h('div', { class: 'btcsrc' }, h('div', { class: 'nw' }, h('span', { class: 'sym', text: r.symbol === 'BTC-USD' ? 'Bitcoin' : r.symbol }), satTag(r)), fsub(kind(r))) },
      { label: 'Sats', r: true, sort: (r) => r.sats, get: (r) => h('div', {}, h('div', { text: sats(r.sats) }),
        h('div', { class: 'satbar' }, h('i', { style: `width:${Math.max(2, share(r) * 100).toFixed(1)}%` })), fsub(pct(share(r), 1))) },
      { label: 'Shares', r: true, m: true, sort: (r) => r.qty, get: (r) => (r.kind === 'coin' ? h('div', {}, h('div', { text: qty(r.qty) }), fsub('coins')) : qty(r.qty)) },
      { label: 'Price', r: true, sort: (r) => r.price, get: (r) => h('div', {}, h('div', { 'data-live': 'price', 'data-sym': r.symbol, text: price(r.price, r.kind === 'coin' ? 0 : 2) }),
        r.est ? h('div', { class: 'faint', style: 'font-size:12px', title: estWhy(r) }, 'est. open ', h('span', { class: tone(r.est.pct), 'data-live': 'pct', 'data-sym': r.symbol, text: spct(r.est.pct, 1) })) : null) },
      { label: 'Worth', r: true, sort: (r) => r.btc_value, get: (r) => h('span', { 'data-live': 'worth', 'data-sym': r.symbol, text: money(r.btc_value, 0) }) },
      { label: 'Paid a bitcoin', r: true, m: true, sort: (r) => r.paid, get: (r) => (isNum(r.paid) ? h('div', {}, h('div', { text: price(r.paid, 0) }), fsub(`${spct(d.btc / r.paid - 1, 0)} now`)) : '-') },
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
      table(cols, d.rows, { id: 'btc-rows' }),
      srcs.length ? more('Where each figure comes from', srcs.map((r) => h('div', { class: 'row' },
        h('div', { class: 'l' }, h('span', { class: 'sym', text: r.symbol === 'BTC-USD' ? 'Bitcoin' : r.symbol }), fsub(satSource(r) + (r.kind === 'company' && r.how ? `: ${r.how}` : '')))))) : null,
      out.length ? more(`Not counted (${out.length})`, out.map((r) => h('div', { class: 'row' },
        h('div', { class: 'l' }, h('span', { class: 'sym', text: r.symbol }), fsub(r.why || `Holds ${r.btc.toLocaleString('en-US')} bitcoin, ${pct(r.share, 2)} of its value: a company that holds some, not a bitcoin company`)),
        h('div', { class: 'r' }, isNum(r.sats) ? h('span', { class: 'faint', text: `${sats(r.sats)} sats` }) : null)))) : null,
      more('Ways to add bitcoin: what a whole bitcoin costs each way', waysTable(d),
        h('p', { class: 'note', text: 'Bitcoin trades all week; funds and companies only while the market is open, so their price against Bitcoin’s shows only then for funds. Not advice.' }))];
  }

  const estWhy = (r) => (r.est.close
    ? `Estimated for the next open. A spot fund trades at what its bitcoin is worth: its close at ${price(r.est.close)}, moved by Bitcoin since. Last trade ${price(r.est.last)}.`
    : `Estimated for the next open: its last trade at ${price(r.est.last)}, moved by ${estFrom(r.est)} since, the way it has moved with them over the last year.`);

  function btcGuide(d) {
    const pc = d.pace, mg = d.margin, ref = d.ref;
    const parts = [];
    if (pc) {
      parts.push(h('div', { class: 'btcpace ' + pc.key }, h('b', { text: pc.label }), h('span', { text: pc.mult ? `${pc.mult}x your usual` : 'none' })),
        h('p', { class: 'dim btwhy', text: pc.why }));
      let usual = null;
      try { usual = parseFloat(localStorage.getItem('basis.btcUsual')) || null; } catch (e) { /* no storage */ }
      const out = h('div', { class: 'dcaout' });
      const show = () => {
        const u = parseFloat(inp.value);
        if (!(u > 0)) { fill(out); return; }
        const amt = u * pc.mult, s = amt / d.btc * 1e8;
        fill(out, h('div', { class: 'kv' }, h('span', { text: `This week, ${sats(s)} sats` + (d.ref_bps ? ` (${qty(amt / (d.btc * d.ref_bps))} ${ref})` : '') }), h('span', { text: money(amt, 0) })),
          d.projection ? h('div', { class: 'kv' }, h('span', { text: 'Those sats at the next top' }), h('span', { class: 'up', text: money(s / 1e8 * d.projection.top_price.mid, 0) })) : null);
      };
      const inp = h('input', { type: 'number', min: '0', step: '25', inputmode: 'decimal', placeholder: '100', value: usual || '', 'aria-label': 'Your usual buy each week, in dollars',
        oninput: () => { try { localStorage.setItem('basis.btcUsual', inp.value); } catch (e) { /* no storage */ } show(); } });
      parts.push(h('label', { class: 'dcain' }, h('span', { text: 'Your usual buy' }), h('span', { class: 'dcabox' }, '$', inp), h('span', { class: 'faint', text: 'a week' })), out);
      show();
    }
    if ((d.levels || []).length) {
      parts.push(h('h3', { class: 'btch3', text: 'Prices worth a buy order' }),
        h('div', { class: 'rows', 'data-public': '' }, d.levels.map((l) => h('div', { class: 'row', title: l.why },
          h('div', { class: 'l' }, h('div', { text: l.label }), fsub(l.why)),
          h('div', { class: 'r' }, h('div', { class: 'mono', text: price(l.btc, 0) }), fsub(`${ref} ${price(l.fund, 2)}, ${spct(l.below, 0)}`))))));
    }
    if (mg) {
      const call = mg.drop_now >= 1 ? 'Bitcoin alone falling to zero would not bring a margin call' : `Bitcoin alone falling ${pct(mg.drop_now, 0)} would bring a margin call (Bitcoin at ${price(mg.btc_at_call, 0)})`;
      const half = mg.half && isNum(mg.half.drop) ? `; after buying half that room on margin, ${pct(mg.half.drop, 0)}` : '';
      const deep = Math.max(0, ...(mg.crowd_bottom_fall || []));
      const warn = mg.half && isNum(mg.half.drop) && deep > mg.half.drop;
      parts.push(h('h3', { class: 'btch3', text: 'Margin room' }),
        h('p', { class: 'dim btwhy' }, `About ${money(mg.room, 0)} more ${mg.ref} (${sats(mg.room_sats)} sats) fits before your ${money(mg.alert_line, 0)} margin alert line, at its ${pct(mg.ref_maint, 0)} maintenance. ${call}${half}, everything else held still.`),
        warn ? h('div', { class: 'alert', style: 'margin:10px 0 0' }, `The Crystal Ball’s weighted bottom is ${pct(deep, 0)} under today: buying half that room would put a margin call above it.`) : null);
    }
    return card('Buying guide', ...parts);
  }

  function waysTable(d) {
    const callsOf = Object.fromEntries((d.calls || []).filter((c) => c.expiries).map((c) => [c.symbol, c]));
    const note = (w) => {
      if (w.kind === 'coin') return 'Held as coins: no fund fee, no margin, no options';
      const c = callsOf[w.symbol];
      const wk = c ? c.expiries.filter((x) => x <= new Date(Date.now() + 7 * 864e5).toISOString().slice(0, 10)).length : 0;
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
      mcell('All time', smoney(t.pnl, 0), tone(t.pnl), inc.since ? `${cnt(t.n)} contracts since ${monYr(inc.since)}` : ''),
      mcell('In sats', sats(t.sats), '', 'at each day’s close'));
    const chart = h('div', { class: 'chart' });
    const cols = [
      { label: 'Stock', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(`${shortDate(r.first)} to ${shortDate(r.last)}`)) },
      { label: 'Contracts', r: true, m: true, sort: (r) => r.n, get: (r) => cnt(r.n) },
      { label: 'Kept', r: true, sort: (r) => r.pnl, get: (r) => h('span', { class: tone(r.pnl), text: smoney(r.pnl, 0) }) },
      { label: 'In sats', r: true, m: true, sort: (r) => r.sats, get: (r) => sats(r.sats) },
      { label: 'Kept a profit', r: true, m: true, get: (r) => pct(r.win_rate, 0) },
    ];
    const openRows = inc.open.length ? h('div', { class: 'rows' }, inc.open.map((o) => h('div', { class: 'row' },
      h('div', { class: 'l' }, h('div', {}, h('span', { class: 'sym', text: o.symbol }), ` ${price(o.strike)} ${o.right === 'C' ? 'call' : 'put'}${o.qty > 1 ? ` x${cnt(o.qty)}` : ''}`), fsub(`open, expires ${shortDate(o.expiry)}`)),
      h('div', { class: 'r' }, h('div', { text: money(o.received, 0) + ' in' }), fsub(isNum(o.pnl) ? `${smoney(o.pnl, 0)} at today’s quotes` : `${sats(o.sats)} sats now`))))) : null;
    const el = card(T, strip, chart, openRows,
      h('details', { class: 'btmore' }, h('summary', { text: 'By stock' }), table(cols, inc.by_symbol, { id: 'btc-inc' }),
        h('p', { class: 'note', text: `In your Options totals too: this is their bitcoin part. Calls kept ${smoney(t.calls, 0)}, puts ${smoney(t.puts, 0)}.` + (inc.bought.n ? ` ${cnt(inc.bought.n)} bought ${inc.bought.n === 1 ? 'option' : 'options'} on these (${smoney(inc.bought.pnl, 0)}) are trades, left out.` : '') })));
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
        h('div', {}, h('span', { class: 'tag ' + (i === 0 ? 'good' : i === n - 1 && n > 1 ? 'bad' : ''), text: RISK(n, i) }), x.n > 1 ? h('span', { class: 'faint', text: ` ×${x.n}` }) : null),
        h('div', { class: 'r' }, h('b', { class: 'mono', text: price(x.strike, 2) }), fsub(isNum(x.btc_at) ? `Bitcoin ${price(x.btc_at, 0)}` : `${spct(x.away, 1)} away`)),
        h('div', { class: 'r' }, h('span', { class: 'mono', text: x.sell ? price(x.sell.start, 2) : price(x.premium, 2) }), fsub(`${pct(x.delta, 0)} called`))));
      const when = `${dayName(c.expiry)} ${shortDate(c.expiry)}${c.same_day ? ', today' : ''}`;
      const note = [c.from_btc ? `Market closed: ${c.symbol} figured at Bitcoin now (${price(c.price, 2)}), premiums from the last close.` : null,
        c.basis_floor ? `Strikes at or over your ${price(c.basis_floor, 2)} cost.` : null,
        c.daily && d.btc_calls_alert ? 'Sent each trading morning at 9:45 (Eastern).' : null].filter(Boolean).join(' ');
      const every = h('details', { class: 'btmore' }, h('summary', { text: 'Every strike near the price' }),
        table([
          { label: 'Strike', r: true, get: (x) => price(x.strike, 2) },
          { label: 'Bid / ask', r: true, get: (x) => `${price(x.bid, 2)} / ${price(x.ask, 2)}` },
          { label: 'Called', r: true, get: (x) => pct(x.delta, 0) },
          { label: 'Bitcoin at', r: true, m: true, get: (x) => (isNum(x.btc_at) ? price(x.btc_at, 0) : '-') },
          { label: 'Worth it', r: true, get: (x) => (x.worth ? 'yes' : 'no') },
        ], c.chain, { id: 'btc-chain-' + c.symbol, sort: false }));
      return h('div', { class: 'btccall', 'data-public': '' },
        h('div', { class: 'chead' }, h('b', { text: c.symbol }), h('span', { class: 'faint', text: `${when}, ${c.contracts} ${c.contracts === 1 ? 'lot' : 'lots'} free` })),
        h('div', { class: 'cleg chdr' }, h('span', { text: 'Ladder' }), h('span', { class: 'r', text: 'Strike' }), h('span', { class: 'r', text: 'Sell at' })),
        ...rows, note ? h('p', { class: 'note', text: note }) : null, every);
    });
    return h('div', { class: 'card' }, ht('Covered calls on your bitcoin'), ...blocks,
      bad.length ? h('div', { class: 'btcout' }, bad.map((c) => h('p', { class: 'note', text: `${c.symbol}: ${c.error}` }))) : null,
      ok.length ? null : h('p', { class: 'dim', style: 'margin:0', text: 'Nothing to sell right now.' }),
      h('div', { class: 'cardfoot' }, h('a', { class: 'btn small', href: '/options', text: 'Orders and the weekly goal on Options' })));
  }

  // the Crystal Ball: with the Bitcoin tab on it is part of that page, and its address opens the page at the cycle
  // chart; otherwise a page of its own
  async function crystalPage(page, m) {
    if (m.bitcoin_on) return bitcoinPage(page, m, 'cycle');
    page.classList.add('wide');
    const quote = h('div', { class: 'quote' });
    page.append(h('div', { class: 'head cbhead' }, h('div', {}, h('h1', {}, 'Crystal Ball', helpIcon('Crystal Ball')),
      h('p', { class: 'sub' }, 'Bitcoin’s four-year cycle, from the last peak to the next. The same page runs at ', h('a', { href: CRYSTAL_SITE, target: '_blank', rel: 'noopener', text: 'bitcoin.connoraherne.com/crystal-ball' }), '.')),
      h('div', { class: 'cbx', 'data-public': '' }, quote)));
    if (!m.crystal_on) { page.append(crystalCard(m)); return; }
    const body = h('div', {}, loadingView('Reading the Bitcoin cycle', 'The first look fetches the whole history since 2010. After that it opens at once.'));
    page.append(body);
    const alive = () => ST.page === 'crystal' && body.isConnected;
    const d = await crystalData(alive);
    if (!alive()) return;
    if (!d || d.on === false) { fill(body, crystalCard(ST.model)); return; }
    if (d.error || d.waiting) { fill(body, h('div', { class: 'alert bad', text: d.error || 'The Bitcoin history is still downloading. Try again in a minute.' })); return; }
    if (!document.getElementById('crystalCss')) document.head.append(h('link', { id: 'crystalCss', rel: 'stylesheet', href: '/static/crystal/crystal.css' }));
    crystalMod = crystalMod || await import('/static/crystal/page.js');
    if (!alive()) return;
    const root = h('div', { class: 'cbx cb-host', 'data-public': '' });
    fill(body, root);
    crystalMod.mountInto(root, quote, d, { node: 'your Bitcoin node' });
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
          { label: 'Grade', sort: (r) => r.gpa, get: (r) => h('div', {}, h('span', { class: 'letter s g-' + (r.grade || ''), style: 'font-size:20px', text: r.grade || '-' }), isNum(r.gpa) ? h('span', { class: 'faint', style: 'font-size:12px;margin-left:6px', text: r.gpa.toFixed(1) }) : null) },
          { label: 'Price', r: true, m: true, get: (r) => price(r.price) },
          { label: 'Doom-era value', r: true, sort: (r) => r.vs_doom, get: (r) => two(price(r.doom_value), isNum(r.vs_doom) ? (r.vs_doom <= 0 ? `${pct(-r.vs_doom, 0)} under it` : `${pct(r.vs_doom, 0)} over`) + (r.thin_doom ? ', thin' : '') : '', isNum(r.vs_doom) && r.vs_doom <= 0 && !r.thin_doom ? 'up' : '') },
          { label: 'Euphoria target', r: true, sort: (r) => r.upside, get: (r) => two(price(r.target), isNum(r.upside) ? `${spct(r.upside, 0)} to it` + (r.thin_target ? ', thin' : '') : '') },
          { label: 'Forward P/E', r: true, m: true, get: (r) => mult(r.fpe) },
          { label: 'vs VOO / yr', r: true, m: true, get: (r) => h('span', { class: tone(r.vs_voo), text: spct(r.vs_voo, 1) }) },
          { label: 'vs M2 / yr', r: true, m: true, get: (r) => h('span', { class: tone(r.vs_m2), text: spct(r.vs_m2, 1) }) },
          { label: 'From its high', r: true, m: true, get: (r) => pct(r.from_ath, 0) },
          ST.model.congress_on === false ? null : { label: 'Congress', m: true, sort: (r) => (r.congress && isNum(r.congress.net) ? r.congress.net : null), get: (r) => {
            const c = r.congress || {}, b = c.buyer_names || [], sl = c.seller_names || [];
            const t = b.length ? `${b.length === 1 ? b[0] : b.length + ' members'} buying` : sl.length ? `${sl.length === 1 ? sl[0] : sl.length + ' members'} selling` : r.insider_buys ? 'insiders buying' : '';
            return h('span', { class: (b.length || r.insider_buys ? 'up' : sl.length ? 'down' : '') + (c.followed_buy ? ' strong' : ''), style: 'font-size:12.5px', text: t });
          } },
          { label: 'Your value', r: true, m: true, sort: (r) => (r.position ? r.position.value : null), get: (r) => (r.position ? money(r.position.value, 0) : '') },
        ].filter(Boolean), rows, { onRow: (r) => go('/stock?s=' + encodeURIComponent(r.symbol)), id: 'stock:list', limit: 60, what: 'stocks' })
          : h('p', { class: 'dim', text: d.waiting.length ? 'The first ones are on their way.' : 'Nothing here yet. Look up any ticker above.' }),
        h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: `Return vs VOO and vs M2 are per year over the last 3 years, or since a stock listed. Thin means fewer than three eras are behind the number, so it is not graded. ${ST.model.congress_on === false ? '' : 'Congress is the last 6 months of reported trades. '}Click a row for the full analysis.` })));
    if (ST.model.congress_on !== false) {
      const cl = h('div', { class: 'block' });
      body.append(cl);
      congressLately().then((el) => { if (cl.isConnected) fill(cl, el); });
    }
    if (d.waiting.length || d.loading) setTimeout(() => { if (ST.page === 'stock' && !stockSym() && body.isConnected && sheet.hidden) stockList(body); }, 8000);
  }

  // where the price sits between its doom-era value and its euphoria target (log scale)
  function stockRange(d) {
    const r = d.range || {}, p = d.price, an = d.analysts || {};
    if (!isNum(r.doom_value) && !isNum(r.target)) return h('p', { class: 'dim', text: 'Not enough history in eras of doom and euphoria for this one yet.' });
    const marks = [['Now', p, 'now'], ['Doom-era value', r.doom_value, 'doom'], ['Euphoria target', r.target, 'eu'], ['Recent high', r.recent_high, 'tick'],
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
    const method = (m, eu) => h('div', { class: 'kv' }, h('span', { class: 'dim', style: 'font-size:13px', text: how[m.how](m, eu) }), h('span', { text: price(m.value) }));
    return h('div', {},
      h('div', { class: 'srow' },
        h('div', {}, h('div', { class: 'label', text: 'Doom-era value' }), h('div', { class: 'mid', style: 'color:var(--s-doom)', text: price(r.doom_value) }),
          h('div', { class: 'small dim', text: isNum(r.vs_doom) ? (r.vs_doom <= 0 ? `Price is ${pct(-r.vs_doom, 1)} under it` : `${pct(-r.downside, 1)} down to it`) : '' })),
        h('div', { style: 'text-align:right' }, h('div', { class: 'label', text: 'Euphoria target' }), h('div', { class: 'mid', style: 'color:var(--s-euph)', text: price(r.target) }),
          h('div', { class: 'small dim', text: isNum(r.upside) ? (r.upside >= 0 ? `${spct(r.upside, 1)} up to it` : `Price is ${pct(-r.upside, 1)} over it`) : '' }))),
      bar,
      h('div', { class: 'legend', style: 'margin-top:26px' }, marks.filter((x) => x[2] === 'tick').map(([label, v]) => h('span', {}, h('i', { class: 'box tickkey' }), `${label} ${price(v)}`))),
      isNum(ratio) ? h('p', { class: 'dim', style: 'font-size:13.5px;margin:4px 0 10px', text: `${ratio.toFixed(1)} of upside to the euphoria target for each 1 of downside to the doom-era value.` }) : null,
      (r.doom_methods || []).length ? h('div', { class: 'smeth' }, h('div', { class: 'label', text: 'Doom-era value, the average of' }), r.doom_methods.map((m) => method(m, false))) : null,
      (r.target_methods || []).length ? h('div', { class: 'smeth' }, h('div', { class: 'label', text: 'Euphoria target, the average of' }), r.target_methods.map((m) => method(m, true))) : null,
      !r.doom_solid || !r.target_solid ? h('p', { class: 'faint', style: 'font-size:12px;margin:8px 0 0', text: 'Thin history: fewer than 3 eras (or 2 for a P/E) are behind ' + (!r.doom_solid && !r.target_solid ? 'both numbers' : !r.doom_solid ? 'the doom-era value' : 'the euphoria target') + ', so it is not graded.' }) : null);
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
    const watchBtn = h('button', { class: 'btn small', type: 'button', text: d.in_watch ? 'On the Doom watch list' : 'Add to the Doom watch list',
      onclick: async () => {
        watchBtn.disabled = true;
        try { await api('/api/dip/watch', { json: { symbol: d.symbol, remove: d.in_watch } }); d.in_watch = !d.in_watch; ST.dip = null; watchBtn.textContent = d.in_watch ? 'On the Doom watch list' : 'Add to the Doom watch list'; } catch (e) { watchBtn.textContent = e.message; }
        watchBtn.disabled = false;
      } });
    const sub = [s.sector, s.industry || s.category, s.country].filter(Boolean).join(' · ');
    const head = h('div', { class: 'card shead' },
      h('div', {}, h('div', { class: 'sname' }, h('span', { class: 'ssym', text: d.symbol }), h('span', { text: d.name })),
        h('div', { class: 'faint', style: 'font-size:13px;margin-top:4px', text: [sub, s.market_cap ? `Market cap ${big$(s.market_cap)}` : '', d.first ? `Prices since ${d.first.slice(0, 4)}` : ''].filter(Boolean).join(' · ') })),
      h('div', { class: 'sprice' }, h('div', { class: 'mid', text: price(q) }),
        isNum(rk.from_ath) ? h('div', { class: 'faint', style: 'font-size:12.5px', text: rk.from_ath > -0.005 ? 'At its all-time high' : `${pct(-rk.from_ath, 1)} under its high of ${price(rk.ath)} (${shortDate(rk.ath_date)})` }) : null),
      h('div', { class: 'sacts' }, pos ? h('button', { class: 'btn small', type: 'button', text: 'Your holding', onclick: () => openSymbol(d.symbol) }) : null, d.kind !== 'crypto' && /^[A-Z0-9.-]+$/.test(d.symbol) ? watchBtn : null));
    // 2. the grades
    const report = h('div', { class: 'card' }, h('div', { class: 'panel-head' }, ht('Basis grade', 'Basis grade'), h('span', { class: 'faint', style: 'font-size:12.5px', text: `${ov.count || 0} of 9 grades have the data` })),
      h('div', { class: 'sgrade' },
        h('div', { class: 'gpa' }, h('div', { class: 'letter g-' + (ov.grade || 'C'), text: ov.grade || '-' }), h('div', { class: 'dim', style: 'font-size:13px;margin-top:6px', text: isNum(ov.gpa) ? `${ov.gpa.toFixed(1)} of 4.0` : '' })),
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
        { label: 'Next euphoria high', r: true, sort: (e) => e.over, get: (e) => (isNum(e.over) ? two(`${spct(e.over, 0)} vs its old high`, `${spct(e.climb, 0)} from the low, ${shortDate(e.climb_date)}`, tone(e.over)) : '') }],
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
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: 'From Yahoo’s reported years; the last row adds up the latest four quarters.' })) : null;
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
    const mr = d.margin_rate;
    const riskCard = h('div', { class: 'card' }, ht('Risk', 'Stock risk'),
      kv('Beta to the S&P 500, last year', mult(rk.beta, 2)), isNum(rk.beta_yahoo) ? kv('Beta, Yahoo (5 years, monthly)', mult(rk.beta_yahoo, 2)) : null,
      kv('Volatility per year', pct(rk.vol, 0)), kv(`Largest drop from a high since ${(d.first || '').slice(0, 4)}`, pct(rk.max_drawdown, 0), 'down'),
      kv('52-week range', `${price(rk.low52)} to ${price(rk.high52)}`),
      isNum(rk.short_float) ? kv('Sold short', `${pct(rk.short_float, 1)} of the float`) : null,
      isNum(s.insiders) ? kv('Held by insiders / institutions', `${pct(s.insiders, 1)} / ${pct(s.institutions, 0)}`) : null,
      mr ? kv('Margin it needs', `${pct(mr.rate, 0)}${mr.yours ? ' (your broker’s rate)' : ' (estimated)'}`) : null);
    const posCard = pos ? h('div', { class: 'card' }, h('div', { class: 'panel-head' }, ht('Your position'), h('button', { class: 'more linkbtn', type: 'button', text: 'Lots and history', onclick: () => openSymbol(d.symbol) })),
      kv('Shares', qty(pos.qty)), kv('Value', money(pos.value, 0)), kv('Average cost', price(pos.avg_cost)),
      kv('Total gain', isNum(pos.gain) ? (CENSOR ? spct(pos.gain_pct, 1) : `${smoney(pos.gain, 0)} (${spct(pos.gain_pct, 1)})`) : 'basis unknown', tone(pos.gain)),
      isNum(pos.vs_m2) ? kv('Against M2 since you bought', m2Word(pos.vs_m2), tone(pos.vs_m2)) : null,
      kv('Share of your holdings', pct(pos.weight, 1))) : null;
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
      d.kind === 'stock' ? h('div', { class: 'block' }, smartCard(d)) : null,
      pos ? bfStories(d.symbol, 5, 'Latest on your holding', () => {
        const y = $('#snews'), c = y && y.closest('.card'), t = c && c.querySelector('h2');
        if (y) y.remove();
        if (t && t.firstChild && t.firstChild.nodeType === 3) t.firstChild.nodeValue = 'About';
      }) : null,
      aboutCard ? h('div', { class: 'block' }, aboutCard) : null,
      h('p', { class: 'faint', style: 'font-size:12px;margin:14px 0 0', text: 'From Yahoo and the Doom and Euphoria scores. These are yardsticks, not advice. Hover a grade for its rule.' }));
  }

  function gradeText(g, d) {
    const v = g.value, r = d.range || {}, span = d.graded_span || {};
    const yrs = span.key === 'listed' ? 'since it listed' : 'over 3 years';
    switch (g.key) {
      case 'vs_voo': return `${spct(v, 1)} a year vs VOO ${yrs}`;
      case 'vs_m2': return `${spct(v, 1)} a year vs M2 ${yrs}`;
      case 'fpe': return isNum(v) ? `${mult(v)} times next year’s earnings` : 'No profit expected next year';
      case 'peg': return isNum(v) ? `PEG ${mult(v, 2)}` : 'No earnings growth expected';
      case 'own': return `${(d.valuation.own || {}).how === 'ps' ? 'Price/sales' : 'P/E'} ${v <= 0 ? pct(-v, 0) + ' under' : pct(v, 0) + ' over'} its 3-year median`;
      case 'doom': return v <= 0 ? `${pct(-v, 0)} under its doom-era value of ${price(r.doom_value)}` : `${pct(v, 0)} over its doom-era value of ${price(r.doom_value)}`;
      case 'euphoria': return v >= 0 ? `${spct(v, 0)} to its euphoria target of ${price(r.target)}` : `${pct(-v, 0)} over its euphoria target`;
      case 'growth': return `${spct(v, 0)} expected next year${g.sales ? ' (sales)' : ''}`;
      case 'analysts': return `${v.toFixed(2)} mean rating`;
      case 'smart': {
        const rc = (d.smart || {}).recent || {}, ins = (d.smart || {}).insiders || {}, bits = [];
        if (rc.buyers && rc.buyers.length) bits.push(`${rc.buyer_names.slice(0, 2).join(', ')}${rc.buyers.length > 2 ? ` and ${rc.buyers.length - 2} more` : ''} bought`);
        if (rc.sellers && rc.sellers.length) bits.push(`${rc.seller_names.slice(0, 2).join(', ')} sold`);
        if (ins.buys) bits.push('insiders bought');
        return `${v > 0 ? '+' : ''}${v} point${Math.abs(v) === 1 ? '' : 's'}${bits.length ? ': ' + bits.join('; ') : ''}`;
      }
      default: return '';
    }
  }

  // ---- Congress and insiders (fin/congress.py, fin/stock.py smart) --------------------------------------------------
  const kround = (v) => { const r = Math.round(v / 1000) * 1000; return r >= 1e6 ? `$⁠${+(r / 1e6).toFixed(1)}M` : `$⁠${+(r / 1e3).toFixed(0)}K`; };
  const rangeText = (rg) => (!rg || !isNum(rg[0]) ? '-' : isNum(rg[1]) ? `${kround(rg[0])} to ${kround(rg[1])}` : `over ${kround(rg[0])}`);
  const partyOf = (m) => `${{ democrat: 'D', republican: 'R' }[m.party] || 'I'}-${m.state || '?'}, ${m.chamber === 'senate' ? 'Senate' : 'House'}`;
  const optText = (o) => `${o.contracts.toLocaleString('en-US')} ${o.right === 'C' ? 'call' : 'put'}${o.contracts === 1 ? '' : 's'}, $${o.strike} strike, ${longDate(o.expiry)}`;
  const tradeWord = (t) => ({ buy: 'Bought', sell: 'Sold', exercise: 'Exercised calls', gift: 'Gave away', exchange: 'Exchanged' }[t.kind] || 'Other');
  const tradeAmount = (t) => (t.exact && isNum(t.dollars) ? big$(t.dollars) : rangeText(t.range));
  const tradeNote = (t) => (t.comment || '').replace(/^Description:\s*/i, '');
  const optShort = (o) => `${o.contracts.toLocaleString('en-US')} ${o.right === 'C' ? 'call' : 'put'}${o.contracts === 1 ? '' : 's'}, $${o.strike}, ${shortDate(o.expiry)}`;
  const OWNER = { spouse: 'spouse', child: 'child', joint: 'joint', self: 'self' };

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
  // the same card with Congress's trades switched off (Data and settings, Features)
  function insidersCard(ins) {
    const insRows = (ins.rows || []).filter((x) => x.kind !== 'other');
    const line = ins.buys || ins.sells ? `Last 6 months: its insiders bought on the open market ${ins.buys} time${ins.buys === 1 ? '' : 's'}${ins.buys ? ` (${big$(ins.buy_value)})` : ''} and sold ${ins.sells} time${ins.sells === 1 ? '' : 's'}${ins.sells ? ` (${big$(ins.sell_value)})` : ''}.` : 'Its insiders made no open-market trades in the last 6 months.';
    return h('div', { class: 'card' }, ht('Insiders', 'Congress and insiders'),
      h('p', { style: 'font-size:14px;margin:0 0 4px', text: line + (ins.sells && !ins.buys ? ' Insiders sell for many reasons (taxes, plans set in advance); buying with their own money is the rarer signal.' : '') }),
      insiderTable(insRows),
      h('p', { class: 'faint', style: 'font-size:12px;margin:12px 0 0', text: 'Their SEC Form 4 filings, from Yahoo. Congress\u2019s trades are switched off in Data and settings.' }));
  }

  function smartCard(d) {
    const sm = d.smart || {}, rc = sm.recent || {}, ins = sm.insiders || {}, st = sm.state || {};
    if (sm.congress === false) return insidersCard(ins);
    const names = (xs) => (xs.length <= 3 ? xs.join(', ') : `${xs.slice(0, 3).join(', ')} and ${xs.length - 3} more`);
    const line = [];
    if (rc.buyers && rc.buyers.length) line.push(`${rc.buyers.length} member${rc.buyers.length === 1 ? '' : 's'} of Congress bought on balance (${names(rc.buyer_names)}), about ${big$(Math.max(0, rc.net))} net`);
    if (rc.sellers && rc.sellers.length) line.push(`${rc.sellers.length} sold on balance (${names(rc.seller_names)})`);
    if (!line.length) line.push(rc.trades ? 'Members of Congress traded it, with no buying or selling on balance' : 'No member of Congress reported a trade in it');
    const insLine = ins.buys || ins.sells ? `Its insiders bought on the open market ${ins.buys} time${ins.buys === 1 ? '' : 's'}${ins.buys ? ` (${big$(ins.buy_value)})` : ''} and sold ${ins.sells} time${ins.sells === 1 ? '' : 's'}${ins.sells ? ` (${big$(ins.sell_value)})` : ''}.` : 'Its insiders made no open-market trades.';
    const two = (a, b) => h('div', {}, h('div', { class: 'mono', text: a }), h('div', { class: 'faint', style: 'font-size:12px', text: b }));
    const mem = sm.members || [];
    const memTable = mem.length ? table([
      { label: 'Member', sort: (m) => m.name, get: (m) => h('div', {}, h('div', {}, h('b', { text: m.name }), m.followed ? h('span', { class: 'tag good', style: 'margin-left:8px', text: 'following' }) : null), h('div', { class: 'faint', style: 'font-size:12px', text: partyOf(m) })) },
      { label: 'Bought', r: true, sort: (m) => m.buy_dollars, get: (m) => (m.buy_n ? h('div', {}, h('div', { class: 'mono', text: `${m.exact ? '' : 'about '}${Math.round(m.buy_shares).toLocaleString('en-US')} shares` }), h('div', { class: 'faint', style: 'font-size:12px', text: `${big$(m.buy_dollars)}, ${m.buy_n} trade${m.buy_n === 1 ? '' : 's'}` })) : '-') },
      { label: 'Their price', r: true, sort: (m) => m.avg_buy, get: (m) => price(m.avg_buy) },
      { label: 'Since', r: true, sort: (m) => (isNum(m.avg_buy) ? d.price / m.avg_buy - 1 : null), get: (m) => (isNum(m.avg_buy) ? h('span', { class: tone(d.price / m.avg_buy - 1), text: spct(d.price / m.avg_buy - 1, 1) }) : '-') },
      { label: 'VOO, same days', r: true, m: true, get: (m) => spct(m.voo, 1) },
      { label: 'Sold', r: true, sort: (m) => m.sell_dollars, get: (m) => (m.sell_n ? two(`${m.exact ? '' : 'about '}${Math.round(m.sell_shares).toLocaleString('en-US')} shares`, `${big$(m.sell_dollars)}, avg ${price(m.avg_sell)}`) : '-') },
      { label: 'Options', m: true, sort: (m) => m.options.length, get: (m) => (m.options.length ? h('div', { style: 'font-size:12.5px' }, m.options.slice(0, 3).map((o) => h('div', { text: `${o.kind === 'sell' ? 'Sold' : 'Bought'} ${optText(o)}${isNum(o.now) ? `, $${o.now.toFixed(2)} now` : ''}` }))) : '') },
      { label: 'Last trade', r: true, sort: (m) => m.last, get: (m) => shortDate(m.last) }], mem, { id: 'stock:congress', limit: 8, what: 'members', onRow: (m) => openMember(m.id, d.symbol) }) : null;
    const insRows = (ins.rows || []).filter((x) => x.kind !== 'other');
    const insTable = insiderTable(insRows);
    return h('div', { class: 'card' }, ht('Congress and insiders', 'Congress and insiders'),
      h('p', { style: 'font-size:14px;margin:0 0 4px', text: `Last 6 months: ${line.join('; ')}.` }),
      h('p', { class: 'dim', style: 'font-size:13.5px;margin:0 0 12px', text: insLine + (ins.sells && !ins.buys ? ' Insiders sell for many reasons (taxes, plans set in advance); buying with their own money is the rarer signal.' : '') }),
      memTable ? h('div', {}, h('div', { class: 'label', style: 'margin-bottom:4px', text: 'Members of Congress, every reported trade (click one for all their trades)' }), memTable) : null,
      insTable,
      h('p', { class: 'faint', style: 'font-size:12px;margin:12px 0 0', text: `Congress: trades members reported (they have up to 45 days), from Capitol Trades${st.official ? ' (and the House and Senate filings themselves while it was failing)' : ''}${st.trades ? `, ${st.trades.toLocaleString('en-US')} kept, newest reported ${shortDate(st.last)}` : ''}${st.full === false ? '. The full history is still downloading' : ''}. Amounts are ranges unless the filing gives the shares. Insiders: their SEC Form 4 filings, from Yahoo.` }));
  }

  async function openMember(id, sym) {
    openSheet(h('div', { class: 'loading', text: 'Loading their trades' }));
    const d = await api('/api/congress/member?id=' + encodeURIComponent(id)).catch((e) => ({ error: e.message }));
    if (d.error) { openSheet(h('div', { class: 'alert bad', text: d.error })); return; }
    const mb = d.member, sm = d.summary;
    let only = !!(sym && d.trades.some((t) => t.ticker === sym) && d.trades.some((t) => t.ticker !== sym));
    const follow = h('button', { class: 'btn small', type: 'button', text: d.followed ? 'Following' : 'Follow',
      onclick: async () => {
        follow.disabled = true;
        try { await api('/api/congress/follow', { json: { id, follow: !d.followed } }); d.followed = !d.followed; follow.textContent = d.followed ? 'Following' : 'Follow'; ST.dip = null; } catch (e) { follow.textContent = e.message; }
        follow.disabled = false;
      } });
    const box = h('div', {});
    const chips = only ? h('div', { class: 'chips', style: 'margin:14px 0 6px' }, [[true, `${sym} only`], [false, 'Everything']].map(([v, t]) => h('button', { class: 'chip' + (only === v ? ' on' : ''), text: t, onclick: () => { only = v; draw(); } }))) : null;
    function draw() {
      if (chips) chips.querySelectorAll('.chip').forEach((b, k) => b.classList.toggle('on', (k === 0) === only));
      const rows = only ? d.trades.filter((t) => t.ticker === sym) : d.trades;
      fill(box, table([
        { label: 'Traded', sort: (t) => t.tx_date, get: (t) => h('div', { title: tradeNote(t) }, h('div', { text: shortDate(t.tx_date) }), h('div', { class: 'faint', style: 'font-size:12px', text: `reported ${shortDate(t.pub_date)}${OWNER[t.owner] ? ', ' + OWNER[t.owner] : ''}` })) },
        { label: 'Stock', sort: (t) => t.ticker || t.issuer, get: (t) => h('div', {}, h('b', { text: t.ticker || '-' }), h('div', { class: 'faint ell', style: 'font-size:12px;max-width:130px', text: t.issuer || '' })) },
        { label: 'Did', sort: (t) => t.kind, get: (t) => h('div', { title: tradeNote(t) }, h('div', { class: t.kind === 'buy' ? 'up' : t.kind === 'sell' ? 'down' : '', text: tradeWord(t) }), t.opt ? h('div', { class: 'faint nowrap', style: 'font-size:12px', text: optShort(t.opt) }) : null) },
        { label: 'Shares', r: true, sort: (t) => t.size, get: (t) => (t.opt || !isNum(t.size) ? '-' : `${t.exact ? '' : '~'}${Math.round(t.size).toLocaleString('en-US')}`) },
        { label: 'Then', r: true, get: (t) => (t.opt ? '-' : price(t.price)) },
        { label: 'Now', r: true, get: (t) => (t.opt ? (isNum(t.opt_now) ? `$${t.opt_now.toFixed(2)}` : '-') : price(t.now)) },
        { label: 'Since', r: true, sort: (t) => t.since, get: (t) => (isNum(t.since) ? h('div', {}, h('div', { class: tone(t.kind === 'sell' ? -t.since : t.since), text: spct(t.since, 1) }), isNum(t.voo) ? h('div', { class: 'faint', style: 'font-size:12px', text: `VOO ${spct(t.voo, 1)}` }) : null) : '-') },
        { label: 'Gain', r: true, sort: (t) => (t.opt && isNum(t.opt_now) ? t.opt.contracts * 100 * t.opt_now : t.gain), get: (t) => (t.opt ? (isNum(t.opt_now) ? h('span', { class: 'faint', style: 'font-size:12.5px', text: `worth ${big$(t.opt.contracts * 100 * t.opt_now)}` }) : '') : isNum(t.gain) ? h('span', { class: tone(t.gain), text: (t.gain >= 0 ? '+' : '-') + big$(Math.abs(t.gain)) }) : '') },
        { label: 'Amount', r: true, sort: (t) => t.dollars, get: (t) => tradeAmount(t) }],
      rows, { id: 'member:trades', limit: 40, what: 'trades', onRow: (t) => { if (t.ticker) go('/stock?s=' + encodeURIComponent(t.ticker)); } }));
    }
    openSheet(
      h('div', { class: 'shtop' }, h('h1', { text: mb.name }), follow),
      h('p', { class: 'sub', text: `${{ democrat: 'Democrat', republican: 'Republican' }[mb.party] || 'Independent'}, ${mb.chamber === 'senate' ? 'Senate' : 'House'}, ${mb.state}. ${sm.count} reported trades in ${sm.stocks} stocks, ${longDate(sm.first)} to ${longDate(sm.last)}.` }),
      h('div', { class: 'grid g4' },
        tile('Bought', big$(sm.bought), '', `sold ${big$(sm.sold)}`),
        tile('Their stock buys since', spct(sm.ret, 1), tone(sm.ret), `${sm.wins} of ${sm.buys} are up`),
        tile('VOO, the same days', spct(sm.voo, 1), tone(sm.voo), isNum(sm.ret_same) && isNum(sm.voo) ? `${spct(sm.ret_same - sm.voo, 1)} for them` : ''),
        tile('Gain on those buys', (sm.gain >= 0 ? '+' : '-') + big$(Math.abs(sm.gain)), tone(sm.gain), 'at today’s prices')),
      h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: 'Each stock buy at the price that day against the price now, weighted by its dollars, whether or not they still hold it. Option trades are left out of these numbers: a filing gives their cost only as a range, so an option shows what it is worth now beside the range paid. Exercised calls are left out too, since their cost was paid when the calls were bought. Hover a trade for the filing’s own words.' }),
      chips, box);
    sheet.classList.add('wide');
    draw();
  }

  async function congressLately() {
    const d = await api('/api/congress').catch((e) => ({ error: e.message }));
    if (d.error) return h('div', { class: 'alert bad', text: d.error });
    const st = d.state || {};
    if (!st.trades) return h('div', { class: 'card' }, ht('Congress lately', 'Congress lately'), h('p', { class: 'dim', text: 'The trades members of Congress reported are still downloading. This fills in within a few minutes.' }));
    return h('div', { class: 'grid g2 stack' },
      h('div', { class: 'card' }, ht('Most bought by Congress, last 90 days', 'Congress lately'),
        table([
          { label: 'Stock', sort: (s) => s.symbol, get: (s) => h('div', {}, h('b', { text: s.symbol }), s.followed ? h('span', { class: 'tag good', style: 'margin-left:8px', text: 'following' }) : null, h('div', { class: 'faint ell', style: 'font-size:12px', text: s.issuer || '' })) },
          { label: 'Buying', r: true, get: (s) => h('div', {}, h('div', { class: 'mono', text: `${s.buyers} member${s.buyers === 1 ? '' : 's'}` }), h('div', { class: 'faint ell', style: 'font-size:12px', text: s.buyer_names.join(', ') })) },
          { label: 'Net', r: true, sort: (s) => s.net, get: (s) => big$(s.net) },
          { label: 'Last', r: true, m: true, sort: (s) => s.last, get: (s) => shortDate(s.last) }], d.top, { id: 'congress:top', limit: 10, what: 'stocks', onRow: (s) => go('/stock?s=' + encodeURIComponent(s.symbol)) })),
      h('div', { class: 'card' }, ht('Members you follow'),
        d.followed.length ? table([
          { label: 'Traded', sort: (t) => t.tx_date, get: (t) => shortDate(t.tx_date) },
          { label: 'Member', get: (t) => t.name },
          { label: 'Stock', get: (t) => h('b', { text: t.ticker || '-' }) },
          { label: 'Did', get: (t) => h('div', {}, h('div', { class: t.kind === 'buy' ? 'up' : t.kind === 'sell' ? 'down' : '', text: tradeWord(t) }), t.opt ? h('div', { class: 'faint', style: 'font-size:12px', text: optText(t.opt) }) : null) },
          { label: 'Amount', r: true, get: (t) => tradeAmount(t) }], d.followed, { id: 'congress:follow', onRow: (t) => openMember(t.pol_id) })
          : h('p', { class: 'dim', text: 'Nobody yet. Open a member from a stock’s Congress list and press Follow.' }),
        h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: `${st.trades.toLocaleString('en-US')} reported trades kept, newest reported ${shortDate(st.last)}${st.full ? '' : '; the full history is still downloading'}. From Capitol Trades${st.official ? ', and the House and Senate filings themselves while it was failing' : ''}.` })));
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
      d.notes.length ? h('section', { class: 'block' }, card('Notes', h('ul', { class: 'taxnotes' }, d.notes.map((t) => h('li', { text: t }))))) : null);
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
    if (sh.under_1000) return 'You owe under $⁠1,000 after what you have paid, so there is no underpayment penalty.';
    if (sh.short <= 0) return `What you have paid covers the safe harbor (${money(sh.required, 0)}${sh.uses_last_year ? ', from last year’s tax' : ', 90% of this year’s'}), so there is no underpayment penalty.`;
    return `To avoid an underpayment penalty, about ${money(sh.short, 0)} more is due by the fourth-quarter estimated payment in mid-January (safe harbor ${money(sh.required, 0)}${sh.uses_last_year ? ', from last year’s tax' : ', 90% of this year’s; add last year’s tax below for the lower target'}).`;
  }
  function taxSettingsCard(d, year) {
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
    const form = h('div', { class: 'form taxform' },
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
      h('div', { class: 'line' }, f(`Last year’s total tax (for the safe harbor)`, num('last_tax', s.last_tax)), f('and its AGI', num('last_agi', s.last_agi))),
      h('div', { class: 'tchecks' }, box('workplace_plan', 'Covered by a retirement plan at work'), box('student', 'Full-time student this year'),
        box('dependent', 'Someone can claim me as a dependent')),
      h('div', {}, h('button', { class: 'btn primary', text: 'Save and work it out again', onclick: async (e) => {
        const b = { year };
        form.querySelectorAll('[data-k]').forEach((x) => { b[x.dataset.k] = x.type === 'checkbox' ? x.checked : x.value; });
        e.target.disabled = true; msg.textContent = 'Saving';
        try { await api('/api/tax', { json: b }); render(); } catch (er) { e.target.disabled = false; msg.textContent = er.message; }
      } })), msg);
    return card('Settings for the estimate', h('p', { class: 'dim', style: 'margin:0 0 12px;font-size:13.5px', text: 'Basis can’t see your paycheck or what you have paid. Fill these in once and the estimate becomes your real bill; the dollar amounts are kept per year.' }), form);
  }

  // the plan: every move, priced by the server working the return again with it in place
  const MOVE_HELP = { losses: 'Take losses', zero: 'Gains at 0%', wait: 'Wait for long-term', ira: 'Traditional IRA', savers: 'Saver’s Credit', plan: 'Business retirement plan',
    excess: 'Extra IRA money', where: 'Where to sell options', index: 'Index options', trader: 'Trader tax status', estimate: 'Paying during the year' };
  const MOVE_KIND = { now: 'This year', if: 'If you sell', habit: 'For next year', info: 'Worth a look' };
  function taxPlanCard(d) {
    const p = d.plan, mv = p.moves || [];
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
          : x.amount > 0.5 ? [x.key === 'estimate' ? 'to pay' : 'amount', money(x.amount, 0), ''] : null;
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
  function taxMoveDetail(x, d) {
    if (x.key === 'losses' && x.rows.length) {
      const now = x.rows.slice(0, x.enough), rest = x.rows.slice(x.enough);
      const cols = (carry) => [
        { label: 'Sell', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(r.every ? `every share, ${r.accounts.join(' and ')}` : `${r.term === 'lt' ? 'long-term' : 'short-term'}, ${r.accounts[0]}`),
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
        { label: 'Sell and buy back', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(`bought ${shortDate(r.acquired)}, ${r.account}`)) },
        { label: 'Shares', r: true, get: (r) => qty(r.qty) + (r.all ? '' : ' of the lot') },
        { label: 'Worth', r: true, m: true, get: (r) => money(r.value, 0) },
        { label: 'Gain', r: true, cls: () => 'up', get: (r) => money(r.gain, 0) }], x.rows, { sort: false })) };
    }
    if (x.key === 'wait') {
      return { label: `Show the ${x.rows.length} lot${x.rows.length === 1 ? '' : 's'}`, make: () => h('div', { class: 'opt-table' }, table([
        { label: 'Stock', get: (r) => h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(`bought ${shortDate(r.acquired)}, ${r.account}`)) },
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
        h('div', {}, h('span', { class: 'sym', text: r.symbol }), fsub(r.every ? `every share, ${r.accounts.join(' and ')}` : `${r.term === 'lt' ? 'long-term' : 'short-term'}, ${r.accounts[0]}`),
          r.lots.length ? fsub(`lots bought ${r.lots.slice(0, 3).map(shortDate).join(', ')}${r.lots.length > 3 ? ` and ${r.lots.length - 3} more` : ''}`) : null),
        h('div', { class: 'tlnum' }, h('b', { class: 'down', text: money(r.loss, 0) }), carry ? h('span', { text: 'loss' }) : h('span', { class: 'up', text: `saves ${money(r.saves, 0)}` }))),
      h('div', { class: 'tlwhy', text: lossWatch(r) }))));
  }
  function lossWatch(r) {
    if (r.coin) return 'A coin: the wash sale rule doesn’t cover it, so buy it back right away to keep it.';
    return [
      r.every ? `Sell every share in every taxable account: that also frees ${money(r.freed, 0)} wash sales held back.` : '',
      r.bought.length ? `Bought ${r.bought.map((b) => `${shortDate(b.date)} in ${b.account}`).join(' and ')}: a loss sale now is a wash sale for that many shares${r.bought.some((b) => b.ira) ? ', and in an IRA the loss is gone for good' : ''}.` : '',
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
        { label: 'Sold', get: (x) => h('div', {}, h('span', { class: 'sym', text: x.symbol }), fsub(`${shortDate(x.date)}, ${x.account}`)) },
        { label: 'Loss', r: true, get: (x) => money(x.loss, 0) },
        { label: 'Replaced', r: true, m: true, get: (x) => `${qty(x.replaced)} of ${qty(x.shares)}` },
        { label: 'Held back', r: true, get: (x) => money(x.held_back, 0) },
        { label: 'Bought again', cls: () => 'why', sort: false, get: (x) => x.by.map((b) => b.replace(/^(\d{4}-\d\d-\d\d)/, (q) => shortDate(q))).join('; ') + (x.lost > 0 ? '. In an IRA: this part is lost for good.' : x.still_held ? '. Still held: the loss waits in their cost.' : '. Sold since: the loss came back.') }], rows)), 'wash sales')));
  }
  function taxDivCard(d, year) {
    const rows = d.income.dividends || [];
    const set = async (sym, kind) => { try { await api('/api/tax', { json: { year, dividend: { symbol: sym, kind } } }); render(); } catch (er) { alert(er.message); } };
    return h('div', { class: 'card' }, ht('Dividends', 'Dividends, qualified or not'), rows.length ? moreList(rows, 10, (rs) => h('div', { class: 'opt-table' }, table([
      { label: 'Stock', get: (x) => h('div', {}, h('span', { class: 'sym', text: x.symbol }), fsub(x.why || (x.kind === 'qualified' ? 'held over 60 days' : ''))) },
      { label: 'Paid', r: true, get: (x) => money(x.amount, 0) },
      { label: 'Qualified', r: true, get: (x) => money(x.qualified, 0) },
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
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Weekly review', helpIcon('Weekly review')), sub), nav), body);
    const d = await api('/api/week' + (want ? '?week=' + encodeURIComponent(want) : '')).catch((e) => ({ error: e.message }));
    if (ST.page !== 'week' || !body.isConnected) return;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    if (!d.weeks || !d.weeks.length) { fill(body, h('div', { class: 'card' }, h('p', { class: 'dim', style: 'margin:0', text: 'No full week of history yet.' }))); return; }
    const go = (w) => { ST.week = w; history.replaceState(null, '', '/week?week=' + w); render(); };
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
    const vs = (b) => { const gap = d.ret - b.ret; return `you ${Math.abs(gap * 100).toFixed(1)} pts ${gap >= 0 ? 'ahead' : 'behind'}`; };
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
      d.margin.map((x) => kv(`Cushion${d.margin.length > 1 ? ', ' + x.account : ''}`, arrow(x.cushion_start, x.cushion_end, (v) => money(v, 0)), tone(x.cushion_end - x.cushion_start))),
      kv('Margin loan', arrow(d.loan_start, d.loan_end, (v) => money(v, 0)), tone(d.loan_start - d.loan_end)),
      kv('Leverage, all accounts', arrow(d.leverage_start, d.leverage_end, lev), tone((d.leverage_start || 0) - (d.leverage_end || 0))),
      d.margin.length ? h('p', { class: 'faint', style: 'font-size:12px;margin:10px 0 0', text: 'The cushion at the start is worked out like the Margin page’s estimate, at today’s maintenance rates.' }) : null,
      h('div', { class: 'cardfoot' }, h('a', { class: 'btn small', href: '/risk', text: 'What to sell first' })));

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

  // ---- option trades: Bollinger band setups on what you hold (fin/bands.py). On with Trading options in Data and
  // settings, separate from Selling options. Each setup shows how its kind tested on your stocks and a contract to buy.
  const BAND_KIND = { above: { run: 'after a run', quiet: 'out of a quiet stretch', plain: '' }, below: { run: 'after a drop', quiet: 'out of a quiet stretch', plain: '' } };
  const bandWhere = (x) => `${x.side === 'above' ? 'Above its upper band' : 'Below its lower band'}${BAND_KIND[x.side][x.kind] ? ' ' + BAND_KIND[x.side][x.kind] : ''}`;
  const cnt = (v) => (isNum(v) ? Math.round(v).toLocaleString('en-US') : '-');      // a count, never hidden
  const ivWord = (r) => (!isNum(r) ? '' : r <= 1.1 ? 'cheap' : r <= 1.35 ? 'fair' : 'rich');
  function bandChart(x, height) {
    const c = x.chart, box = h('div', { class: 'chart bandchart' });
    const out = c.close.map((v, i) => (isNum(c.up[i]) && (v > c.up[i] || v < c.lo[i]) ? i : -1)).filter((i) => i >= 0);
    requestAnimationFrame(() => lineChart(box, { dates: c.dates, height: height || 230, label: `${x.symbol} with its Bollinger bands`,
      series: [{ name: 'Upper band', color: 'var(--s-band)', values: c.up, width: 1.25 }, { name: 'Lower band', color: 'var(--s-band)', values: c.lo, width: 1.25 },
        { name: '20-day average', color: 'var(--s-ref)', values: c.mid, dash: true }, { name: x.symbol, color: 'var(--s-blue)', values: c.close }],
      areas: [{ hi: c.up, lo: c.lo, fill: 'var(--band-fill)' }], marks: out.map((i) => ({ i, v: c.close[i], color: 'var(--gold)', r: 3.5 })),
      fmt: (v) => price(v), yfmt: (v, step) => price(v, Math.min(2, stepDec(step))), titleFmt: (dd) => longDate(dd) }));
    return h('div', {}, h('div', { class: 'legend' }, h('span', {}, mkKey('var(--s-blue)'), x.symbol),
      h('span', {}, h('i', { class: 'dash', style: 'background:repeating-linear-gradient(90deg, var(--s-ref) 0 4px, transparent 4px 7px)' }), '20-day average'),
      h('span', {}, h('i', { class: 'box', style: 'background:var(--band-key)' }), 'Bands, 2 standard deviations'), h('span', {}, mkKey('var(--gold)', true), 'Closed outside')), box);
  }
  function tradeTested(x) {
    const st = x.tested, what = x.right === 'C' ? 'calls' : 'puts', on = x.class === 'fund' ? 'your funds' : 'your stocks';
    if (!st || !st.n) return 'Too few setups like this on ' + on + ' to test.';
    return `${cnt(st.n)} setups like this on ${on} since 2010: bought ${what} made ${spct(st.avg, 1)} a trade on average, ${pct(st.won, 0)} made money, `
      + `and ${pct(st.back, 0)} got back to the middle band within 10 trading days.`;
  }
  function setupCard(x) {
    const c = x.contract, right = x.right === 'C' ? 'call' : 'put';
    const kv = (a, v, cls) => h('div', { class: 'kv' }, h('span', { text: a }), h('span', { class: cls || '', text: v }));
    const band = x.side === 'above' ? x.up : x.lo;
    const notes = [];
    if (x.kind === 'quiet') notes.push('Out of a quiet stretch: the bands had squeezed together, so this is more a breakout than a stretch. The idea says that is not the trade.');
    if (x.kind === 'plain') notes.push(`No ${x.side === 'above' ? 'run' : 'drop'} before it: the idea wants a stock that had already moved, then ${x.side === 'above' ? 'jumped above' : 'fell below'} the band.`);
    if (!x.good && x.tested && x.tested.n >= 50) notes.push(`Not a good deal on the numbers: setups like this ${x.tested.avg < 0 ? 'lost money on average' : 'made money less than 45% of the time'} in testing.`);
    const plan = c ? h('div', { class: 'tsplan' },
      kv('Buy', `${price(c.strike)} ${right}, ${shortDate(c.expiry)} (${c.days} days)`),
      kv('Price', `${price(c.premium)} a share (${c.premium_kind}), ${money(c.cost, 0)} a contract`),
      kv('Implied volatility', `${pct(c.iv, 0)}${isNum(c.iv_ratio) ? `, ${c.iv_ratio.toFixed(2)}x its recent moves (${ivWord(c.iv_ratio)})` : ''}`),
      kv('Sell', `at the middle band (${price(x.mid)}) or on ${shortDate(c.stop)}`),
      kv('If it gets there in a week', `about ${money(c.at_target, 0)} (${spct(c.at_target / c.cost - 1, 0)})`, tone(c.at_target - c.cost)),
      kv(`If it hasn’t moved by ${shortDate(c.stop)}`, `about ${money(c.at_stop, 0)} (${spct(c.at_stop / c.cost - 1, 0)})`, tone(c.at_stop - c.cost)),
      kv('Most you can lose', money(c.cost, 0)))
      : h('p', { class: 'dim', style: 'font-size:13.5px', text: x.contract_error ? `No option chain: ${x.contract_error}` : 'No contract 3 to 6 weeks out with a price to buy at.' });
    const rec = (x.record || []).slice().reverse();
    return h('div', { class: 'card tsetup' + (x.good ? ' good' : '') },
      h('div', { class: 'tshead' },
        h('div', {}, h('button', { class: 'linkbtn sym', text: x.symbol, onclick: () => openSymbol(x.symbol) }), h('span', { class: 'name', text: x.name || '' })),
        h('span', { class: 'tag ' + (x.good ? 'good' : x.tested && x.tested.n >= 50 ? 'bad' : ''), text: x.good ? 'Tested well' : x.tested && x.tested.n >= 50 ? 'Tested poorly' : 'Not enough to test' })),
      h('p', { class: 'tswhere' }, h('b', { text: bandWhere(x) }),
        `: ${price(x.price)} against a ${x.side === 'above' ? 'top' : 'bottom'} of ${price(band)}. ${x.days_out > 1 ? `Outside ${x.days_out} trading days in a row.` : 'Its first day outside.'}${x.live ? '' : ' (last close)'}`),
      h('div', { class: 'tsbody' }, bandChart(x),
        h('div', {}, h('div', { class: 'tsk' }, x.right === 'C' ? 'Buy a call' : 'Buy a put'), plan)),
      h('p', { class: 'tstest' }, tradeTested(x)),
      ...notes.map((t) => h('p', { class: 'tsnote', text: t })),
      rec.length ? h('div', { class: 'tsrec' }, h('span', { class: 'faint', text: `Its last ${rec.length} ${x.side === 'above' ? 'closes above the upper band' : 'closes below the lower band'}, what the option did:` }),
        ...rec.map((r) => h('span', { class: 'chipline ' + tone(r.opt), text: `${shortDate(r.d)} ${spct(r.opt, 0)}` }))) : null);
  }
  function bandTestTable(t) {
    const part = (cls, on) => {
      const b = (t.buy || {})[cls] || {}, rows = [];
      for (const [right, label] of [['calls', 'Calls below the lower band'], ['puts', 'Puts above the upper band']]) {
        const g = b[right] || {};
        for (const [k, name] of [['run', right === 'calls' ? 'after a drop' : 'after a run'], ['plain', 'no move before it'], ['quiet', 'out of a quiet stretch'], ['all', 'every one']]) {
          const st = g[k];
          if (st && st.n) rows.push({ label, name, st, all: k === 'all' });
        }
      }
      if (!rows.length) return [];
      const cols = [
        { label: 'Setup', get: (r) => h('div', { class: r.all ? 'faint' : '' }, h('span', { text: r.label + ', ' }), h('b', { class: 'tsname', text: r.name })) },
        { label: 'Trades', r: true, get: (r) => cnt(r.st.n) },
        { label: 'Made money', r: true, get: (r) => pct(r.st.won, 0) },
        { label: 'Average', r: true, cls: (r) => tone(r.st.avg), get: (r) => spct(r.st.avg, 1) },
        { label: 'Middle band in 10 days', r: true, get: (r) => pct(r.st.back, 0) },
        { label: 'Stock in 10 days', r: true, get: (r) => spct(r.st.move, 1) }];
      return [h('div', { class: 'osub' }, h('h3', { text: on }), h('em', { text: isNum(b.move) ? `any 10 trading days: ${spct(b.move, 1)}` : '' })),
        h('div', { class: 'opt-table tlwide' }, table(cols, rows, { sort: false })),
        h('div', { class: 'tlrows' }, rows.map((r) => h('div', { class: 'tlrow' }, h('div', { class: 'tltop' },
          h('div', {}, h('div', { text: `${r.label}, ${r.name}` }), fsub(`${cnt(r.st.n)} trades, ${pct(r.st.back, 0)} back to the middle in 10 days, stock ${spct(r.st.move, 1)}`)),
          h('div', { class: 'tlnum' }, h('b', { class: tone(r.st.avg), text: spct(r.st.avg, 1) }), h('span', { text: `${pct(r.st.won, 0)} made money` }))))))];
    };
    return h('div', {}, ...part('stock', 'Your stocks'), ...part('fund', 'Your funds'));
  }
  function sellTestTable(t) {
    const s = ((t.sell || {}).stock) || {}, k = '0.40';
    const line = (right, grp, label) => { const a = ((s[right] || {})[grp] || {})[k], b = ((s[right] || {}).normal || {})[k]; return a && b ? { label, a, b } : null; };
    const rows = [line('C', 'above_run', 'Covered call, above the upper band after a run'), line('C', 'above', 'Covered call, above the upper band, no run'),
      line('C', 'below_up', 'Covered call, below the lower band, over the 200-day average'), line('P', 'below_up', 'Put, below the lower band, over the 200-day average'),
      line('P', 'below_down', 'Put, below the lower band, under the 200-day average'), line('P', 'above_run', 'Put, above the upper band after a run')].filter(Boolean);
    if (!rows.length) return null;
    const cols = [{ label: 'Weekly sale at 0.40 delta', get: (r) => r.label },
      { label: 'Assigned', r: true, get: (r) => h('div', {}, h('div', { text: pct(r.a.assigned, 0) }), fsub(`other weeks ${pct(r.b.assigned, 0)}`)) },
      { label: 'Kept per $100 a week', r: true, get: (r) => h('div', {}, h('div', { class: tone(r.a.earned), text: price(r.a.earned) }), fsub(`other weeks ${price(r.b.earned)}`)) }];
    return h('div', {}, h('div', { class: 'opt-table tlwide' }, table(cols, rows, { sort: false })),
      h('div', { class: 'tlrows' }, rows.map((r) => h('div', { class: 'tlrow' }, h('div', { class: 'tltop' },
        h('div', {}, h('div', { text: r.label }), fsub(`other weeks: assigned ${pct(r.b.assigned, 0)}, kept ${price(r.b.earned)}`)),
        h('div', { class: 'tlnum' }, h('b', { text: `${pct(r.a.assigned, 0)} assigned` }), h('span', { text: `kept ${price(r.a.earned)}` })))))));
  }
  async function tradePage(page, m) {
    const body = h('div', {}, h('div', { class: 'loading', text: 'Reading the bands and the option chains' }));
    const btn = h('button', { class: 'btn', text: 'Refresh', onclick: async (e) => { e.target.disabled = true; e.target.textContent = 'Fetching'; ST.trades = await api('/api/trades?refresh=1').catch((er) => ({ error: er.message })); render(); } });
    page.append(h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Options', helpIcon('Option trades')),
      h('p', { class: 'sub', text: 'Bollinger band setups on what you hold: a call when one falls below its lower band, a put when one jumps above its upper band. Each shows how that kind of setup has tested on your stocks, and a contract to buy.' })),
      m.trades_options ? btn : null), optionTabs(m, 'trade'), body);
    if (!m.trades_options) {
      fill(body, h('section', { class: 'block' }, tradeCard(m)));
      return;
    }
    const d = ST.trades || await api('/api/trades').catch((e) => ({ error: e.message }));
    if (ST.page !== 'trade' || !body.isConnected) return;
    if (d.error) { fill(body, h('div', { class: 'alert bad', text: d.error })); return; }
    ST.trades = d;
    setTimeout(() => { if (ST.trades === d) ST.trades = null; }, 5 * 60 * 1000);
    const t = d.test, good = d.setups.filter((x) => x.good), poor = d.setups.filter((x) => !x.good);
    const head = (b, right) => (((t || {}).buy || {}).stock || {})[right] || {};
    const runC = head(t, 'calls').run, runP = head(t, 'puts').run;
    const tiles = h('div', { class: 'grid g4' },
      tile('Outside a band now', cnt(d.setups.length), '', `of ${cnt(d.covered)} holdings with prices`),
      tile('Tested well now', cnt(good.length), good.length ? 'up' : '', good.length ? good.map((x) => x.symbol).join(', ') : 'none today'),
      tile('Calls after a drop', runC ? spct(runC.avg, 1) : '-', runC ? tone(runC.avg) : '', runC ? `a trade on average, ${pct(runC.won, 0)} made money` : 'testing'),
      tile('Puts after a run', runP ? spct(runP.avg, 1) : '-', runP ? tone(runP.avg) : '', runP ? `a trade on average, ${pct(runP.won, 0)} made money` : 'testing'));
    const nearRows = d.near.length ? h('div', { class: 'rows' }, d.near.map((x) => h('div', { class: 'row click', onclick: () => openSymbol(x.symbol) },
      h('div', { class: 'l' }, h('div', { class: 'sym', text: x.symbol }), h('div', { class: 'name', text: x.name || '' })),
      h('div', { class: 'r' }, h('div', { text: price(x.price) }), fsub(x.pb >= 0.5 ? `${pct(x.up / x.price - 1, 1)} under its upper band` : `${pct(1 - x.lo / x.price, 1)} over its lower band`)))))
      : h('p', { class: 'dim', style: 'margin:0;font-size:13.5px', text: 'Nothing is close to a band.' });
    const setups = d.setups.length ? [
      good.length ? h('div', { class: 'osub' }, h('h3', { text: 'Tested well' }), h('em', { text: 'setups whose kind made money in testing' })) : null,
      ...good.map(setupCard),
      poor.length ? h('div', { class: 'osub' }, h('h3', { text: good.length ? 'Also outside a band' : 'Outside a band now' }), h('em', { text: 'shown with how they tested, not recommended' })) : null,
      ...poor.map(setupCard)]
      : [card('Nothing outside its bands', h('p', { class: 'dim', style: 'margin:0 0 4px;font-size:13.5px', text: 'A setup shows here when a stock or fund you hold moves outside its bands. Closest now:' }), nearRows)];
    const notes = [
      `How it was tested: every first close outside a band in the daily closes of the stocks and funds you hold, ${t ? `${t.from ? t.from.slice(0, 4) : '2010'} to now (${cnt(t.setups)} setups)` : 'since 2010'}. The option is at the money with ${d.rules.expiry} days to expiry, priced with Black-Scholes at ${d.rules.iv_over}x the stock’s recent volatility, ${Math.round(d.rules.spread * 100)}% worse each way for the spread. It is sold at the first close back at the middle band, or after ${d.rules.hold} trading days.`,
      'The stocks are the ones you hold now, which mostly went up: that flatters calls and hurts puts. A stock’s own past setups did not predict its next ones (the first half of each stock’s setups against the second: no link), so the ranking goes by the kind of setup, not the stock.',
      'Real option prices differ from the model: implied volatility jumps after big drops (calls cost more than tested) and often eases after rallies. The contract above uses the live ask and its own volatility.'];
    fill(body, tiles,
      h('section', { class: 'block' }, ...setups),
      d.setups.length && d.near.length ? h('section', { class: 'block' }, card('Close to a band', nearRows)) : null,
      h('section', { class: 'block' }, h('div', { class: 'card' }, ht('How the strategy tested', 'How the strategy tested'),
        t ? bandTestTable(t) : h('p', { class: 'dim', text: d.testing ? 'Testing on your holdings now (a few seconds). Refresh to see it.' : 'No test yet.' }),
        ...notes.map((x) => h('p', { class: 'note', text: x })))),
      t && d.sells_options ? h('section', { class: 'block' }, h('div', { class: 'card' }, ht('Selling with the bands', 'Bollinger band picks'), sellTestTable(t),
        h('p', { class: 'note', text: 'Weekly options on your stocks at 0.40 delta, held 5 trading days, priced like the trades above. Kept is the premium less what the option cost at expiry, per $100 of stock. The options menu offers these as Bollinger band picks.' }),
        h('div', { class: 'cardfoot' }, h('a', { class: 'btn small', href: '/options', text: 'This week’s options menu' })))) : null,
      h('p', { class: 'note', style: 'margin-top:14px', text: `Built ${new Date(d.at).toLocaleString()}. Bands: the 20-day average of closes, 2 standard deviations each way, with today’s price as today’s close while the market is open. Not advice: a bought option can lose all it cost.` }));
  }

  // ---- the same money somewhere else: you against the same money in the S&P 500, the Nasdaq-100 and an M2 fund
  // (fin/week.py same_money). Used by the Weekly review and NFA Advising.
  function sameMoney(you, rows, m2, span) {
    const vals = [you.gain, ...rows.map((r) => r.gain), m2 ? m2.gain : null].filter(isNum);
    const top = Math.max(1, ...vals.map(Math.abs));
    const bar = (v) => h('div', { class: 'smbar' }, h('i', { class: v >= 0 ? 'up' : 'down', style: `width:${Math.max(1.5, (Math.abs(v) / top) * 100).toFixed(1)}%` }));
    const row = (label, sub, ret, gain, vs, cls) => h('div', { class: 'smrow' + (cls ? ' ' + cls : '') },
      h('div', { class: 'sml' }, h('b', { text: label }), sub ? h('span', { text: sub }) : null),
      h('div', { class: 'smret ' + tone(ret), text: isNum(ret) ? spct(ret, ret && Math.abs(ret) < 0.01 ? 2 : 1) : '-' }),
      h('div', { class: 'smgain' }, h('div', { class: tone(gain), text: smoney(gain, 0) }), bar(gain)),
      h('div', { class: 'smvs' }, vs || ''));
    const vs = (beat) => (!isNum(beat) ? '' : CENSOR ? (beat >= 0 ? 'you did better' : 'better than you')
      : beat >= 0 ? h('span', { class: 'up', text: `you made ${money(beat, 0)} more` }) : h('span', { class: 'down', text: `${money(-beat, 0)} more than you` }));
    const out = [h('div', { class: 'smhead' }, h('span', { text: span || '' }), h('span', { text: 'Return' }), h('span', { text: 'On your money' }), h('span', {})),
      row('You', 'what really happened', you.ret, you.gain, null, 'you'),
      ...rows.map((r) => row(r.label, r.sub, r.ret, r.gain, vs(r.beat)))];
    if (m2 && isNum(m2.gain)) {
      out.push(row('An M2 fund (Hypothetical)', 'grows with the dollar supply', m2.ret, m2.gain, vs(m2.beat), 'm2'));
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
        h('p', { class: 'wkpline', text: (voo && !CENSOR ? (voo.beat >= 0 ? `You made ${money(voo.beat, 0)} more than the same money in the S&P 500. ` : `The same money in the S&P 500 would have made ${money(-voo.beat, 0)} more. `) : '')
          + (big ? `Moved it most: ${big}.` : '') }),
        h('a', { class: 'btn small primary', href: '/week?week=' + d.week, onclick: () => seen(d.week), text: 'Open the weekly review' })));
      box.hidden = false;
    };
    if (ST.peek && !ST.peek.show) return box;
    (ST.peek ? Promise.resolve(ST.peek) : api('/api/week-peek').catch(() => ({ show: false }))).then((d) => { ST.peek = d; if (d.show && box.isConnected) show(d); });
    return box;
  }

  // ---- Basis Advising (fin/advice.py, with the report card from analysisParts): common-sense reads of your own
  // numbers. Not financial advice. The reads are opt in (Data and settings); the report card is always there.
  const TONE_TAG = { act: ['bad', 'Worth acting on'], watch: ['est', 'Watch'], good: ['good', 'Going well'], info: ['', 'Idea'] };
  function nfaCard(m) {
    const on = !!m.nfa_advising;
    const sw = h('button', { type: 'button', class: 'acsw', role: 'switch', 'aria-checked': String(on), 'aria-label': 'Basis Advising reads',
      onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true; b.setAttribute('aria-checked', String(!on)); b.lastChild.textContent = on ? 'Off' : 'On';
        try { await api('/api/nfa-advising', { json: { on: !on } }); ST.advice = null; await load(true); render(); }
        catch (er) { b.disabled = false; b.setAttribute('aria-checked', String(on)); b.lastChild.textContent = on ? 'On' : 'Off'; alert(er.message); }
      } }, h('i'), h('span', { text: on ? 'On' : 'Off' }));
    return card('Basis Advising reads',
      h('div', { class: 'sellsw' }, h('p', { class: 'dim', text: 'Turn this on and Basis Advising adds common-sense reads of your own accounts to your report card: how they did against the same money in the S&P 500, the Nasdaq-100 and M2, what stands out (leverage, one big bet, weak holdings, idle cash), each account against the S&P 500, and a place to try mixes like adding Bitcoin on your own history. Not financial advice: Basis does the arithmetic, and doesn’t know your goals, taxes or life.' }), sw));
  }
  function adviceExplore(d, m) {
    const p = m.performance || {}, hs = m.history || {};
    const dates = d.dates, n = dates.length;
    if (!p.index || p.index.length !== n || !hs.value || hs.value.length !== n) return null;
    const rets = (px) => px.map((v, i) => (i && isNum(v) && isNum(px[i - 1]) && px[i - 1] ? v / px[i - 1] - 1 : 0));
    const R = { you: rets(p.index), voo: rets((p.bench.VOO || {}).px || []), qqqm: rets((p.bench.QQQM || {}).px || []), btc: rets(d.btc_px), m2: rets((p.bench.M2 || {}).px || []) };
    const st = ST.adviceMix || (ST.adviceMix = { btc: 10, voo: 0, qqqm: 0, cash: 0, range: '3Y' });
    const firstBtc = d.btc_px.findIndex(isNum);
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
      const cut = back ? new Date(Date.now() - back * 864e5).toISOString().slice(0, 10) : '';
      let i0 = Math.max(0, dates.findIndex((x) => x >= cut));
      if (st.btc > 0 && firstBtc > i0) i0 = firstBtc;
      const w = { you: (100 - st.btc - st.voo - st.qqqm - st.cash) / 100, btc: st.btc / 100, voo: st.voo / 100, qqqm: st.qqqm / 100, cash: st.cash / 100 };
      // the mix: each part grows at its own daily return, put back to its share at each month's start
      const mixR = [0];
      let parts = { ...w };
      for (let i = i0 + 1; i < n; i++) {
        if (dates[i].slice(0, 7) !== dates[i - 1].slice(0, 7)) { const t = Object.values(parts).reduce((a, b) => a + b, 0); parts = Object.fromEntries(Object.keys(w).map((k) => [k, t * w[k]])); }
        const before = Object.values(parts).reduce((a, b) => a + b, 0);
        for (const k of Object.keys(parts)) if (k !== 'cash') parts[k] *= 1 + (R[k][i] || 0);
        mixR.push(Object.values(parts).reduce((a, b) => a + b, 0) / before - 1);
      }
      // your money (the value at the start and each day's money in) grown at each one's daily returns
      const path = (r) => { const out = [hs.value[i0]]; let v = hs.value[i0]; for (let i = i0 + 1; i < n; i++) { v = v * (1 + r(i)) + hs.flow[i]; out.push(v); } return out; };
      const series = [
        { name: 'You', color: 'var(--s-you)', values: hs.value.slice(i0) },
        { name: 'The mix', color: 'var(--accent-hi)', values: path((i) => mixR[i - i0]) },
        { name: 'All in VOO', color: 'var(--s-voo)', values: path((i) => R.voo[i]), dot: true },
        { name: 'An M2 fund (Hypothetical)', color: 'var(--s-m2)', values: path((i) => R.m2[i]), dash: true }];
      fill(legend, series.map((s) => h('span', {}, s.dash ? h('i', { class: 'dash', style: `background:repeating-linear-gradient(90deg, ${s.color} 0 4px, transparent 4px 7px)` }) : mkKey(s.color), s.name)));
      lineChart(box, { dates: dates.slice(i0), series, height: 280, label: 'Your money in a different mix', titleFmt: (dd) => longDate(dd) });
      const yrs = Math.max((new Date(dates[n - 1]) - new Date(dates[i0])) / 3.15576e10, 1 / 365);
      const metr = (r0) => { let g = 1, pk = 1, worst = 0; const rs = []; for (let i = i0 + 1; i < n; i++) { const r = r0(i); g *= 1 + r; rs.push(r); pk = Math.max(pk, g); worst = Math.min(worst, g / pk - 1); }
        if (worst > -5e-4) worst = 0;
        const mean = rs.reduce((a, b) => a + b, 0) / (rs.length || 1), sd = Math.sqrt(rs.reduce((a, b) => a + (b - mean) ** 2, 0) / (rs.length || 1));
        return { ret: g - 1, ann: yrs >= 1 ? g ** (1 / yrs) - 1 : g - 1, worst, vol: sd * Math.sqrt(252) }; };
      const rowsM = [['You', metr((i) => R.you[i]), series[0].values], ['The mix', metr((i) => mixR[i - i0]), series[1].values], ['All in VOO', metr((i) => R.voo[i]), series[2].values], ['An M2 fund (Hypothetical)', metr((i) => R.m2[i]), series[3].values]];
      const fall = (v) => (v && Math.abs(v) < 0.01 ? pct(v, 1) : pct(v, 0));
      fill(stats, h('div', { class: 'opt-table tlwide' }, table([
        { label: '', get: (r) => h('b', { text: r[0] }) },
        { label: yrs >= 1 ? 'A year' : 'Return', r: true, cls: (r) => tone(r[1].ann), get: (r) => spct(r[1].ann, 1) },
        { label: 'Worst fall', r: true, get: (r) => fall(r[1].worst) },
        { label: 'Swings (volatility)', r: true, get: (r) => pct(r[1].vol, 0) },
        { label: 'Your money now', r: true, get: (r) => money(r[2][r[2].length - 1], 0) }], rowsM, { sort: false })),
        h('div', { class: 'tlrows' }, rowsM.map((r) => h('div', { class: 'tlrow' }, h('div', { class: 'tltop' },
          h('div', {}, h('div', { text: r[0] }), fsub(`worst fall ${fall(r[1].worst)}, swings ${pct(r[1].vol, 0)}${CENSOR ? '' : `, now ${money(r[2][r[2].length - 1], 0)}`}`)),
          h('div', { class: 'tlnum' }, h('b', { class: tone(r[1].ann), text: spct(r[1].ann, 1) }), h('span', { text: yrs >= 1 ? 'a year' : 'return' })))))),
        h('p', { class: 'note', text: `From ${shortDate(dates[i0])}${st.btc > 0 && firstBtc === i0 ? ' (the first Bitcoin price Basis has)' : ''}. "You" is your whole portfolio as it really went, leverage included; the mix moves the shares above out of it. Your money: what you had at the start and every deposit since, grown each way. Past returns, not a forecast.` }));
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
    const d = ST.advice || await api('/api/advice').catch((e) => ({ error: e.message }));
    if (ST.page !== 'advice' || !S.read.isConnected) return;
    if (d.error) { fill(S.read, h('div', { class: 'alert bad', text: d.error })); return; }
    ST.advice = d;
    setTimeout(() => { if (ST.advice === d) ST.advice = null; }, 5 * 60 * 1000);
    const fact = (f) => { const [label, v, kind] = f; return h('div', { class: 'kv' }, h('span', { text: label }),
      h('span', { class: kind === 'smoney' ? tone(v) : '', text: kind === 'money' ? money(v, 0) : kind === 'smoney' ? smoney(v, 0) : kind === 'pct' ? pct(v, 0) : String(v) })); };
    const takeCard = (x) => h('div', { class: 'card take ' + x.tone },
      h('div', { class: 'takeh' }, h('h3', { text: x.title }), h('span', { class: 'tag ' + TONE_TAG[x.tone][0], text: TONE_TAG[x.tone][1] })),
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
      r.M2 ? { ret: r.M2.ret, gain: r.M2.gain, beat: r.M2.beat } : null, `From ${shortDate(r.from)}${r.years >= 1.5 ? `, ${spct(r.you.annual, 1)} a year for you` : ''}`));
    const cur = d.scorecard.find((r) => r.key === per);
    if (cur) showScore(cur);
    const n = (t) => d.takes.filter((x) => x.tone === t).length;
    const acctCols = [
      { label: 'Account', get: (a) => h('div', {}, h('div', { text: a.account }), fsub(a.full_year ? 'last 12 months' : `since ${shortDate(a.from)}`)) },
      { label: 'Return', r: true, cls: (a) => tone(a.ret), get: (a) => spct(a.ret, 1) },
      { label: 'VOO', r: true, get: (a) => spct(a.voo, 1) },
      { label: 'You made', r: true, cls: (a) => tone(a.gain), get: (a) => smoney(a.gain, 0) },
      { label: 'Same money in VOO', r: true, get: (a) => smoney(a.voo_gain, 0) },
      { label: 'You against it', r: true, cls: (a) => tone(a.beat), get: (a) => smoney(a.beat, 0) }];
    fill(S.read, h('section', { class: 'block' }, h('div', { class: 'card nfahero' }, h('div', {}, h('div', { class: 'label', text: 'The read' }), h('p', { class: 'nfaverdict', text: d.verdict })),
      h('div', { class: 'nfacount' }, [['act', 'Worth acting on'], ['watch', 'Watch'], ['good', 'Going well']].map(([t, l]) => h('div', { class: t }, h('b', { text: String(n(t)) }), h('span', { text: l })))))));
    if (d.scorecard.length) fill(S.same, h('section', { class: 'block' }, h('div', { class: 'card' }, h('div', { class: 'panel-head ahead' }, ht('Same money, somewhere else', 'Same money, somewhere else'), scoreChips), scoreBox)));
    fill(S.takes, h('section', { class: 'block takes' }, ...d.takes.map(takeCard)));
    if (d.accounts.length) fill(S.accts, h('section', { class: 'block' }, h('div', { class: 'card' }, ht('Each account against the S&P 500'),
      h('div', { class: 'opt-table tlwide' }, table(acctCols, d.accounts, { sort: false })),
      h('div', { class: 'tlrows' }, d.accounts.map((a) => h('div', { class: 'tlrow' }, h('div', { class: 'tltop' },
        h('div', {}, h('div', { text: a.account }), fsub(`${a.full_year ? 'last 12 months' : 'since ' + shortDate(a.from)}, VOO ${spct(a.voo, 1)}${CENSOR ? '' : `, you made ${smoney(a.gain, 0)}`}`)),
        h('div', { class: 'tlnum' }, h('b', { class: tone(a.ret), text: spct(a.ret, 1) }), h('span', { class: tone(a.beat), text: CENSOR ? '' : `${smoney(a.beat, 0)} vs VOO` })))))),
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
    sheet.classList.remove('wide');
    fill(sheet, h('button', { class: 'btn small close', text: 'Close', onclick: closeSheet }), ...kids);
    sheet.hidden = false; back.hidden = false; sheet.scrollTop = 0;
  }
  function openMore() {
    const m = ST.model;
    openSheet(h('h2', { text: 'More' }), h('div', { class: 'more-list' },
      [['/bitcoin', 'Bitcoin'], ['/advice', 'Basis Advising'], ['/market', 'Market'], ['/briefing', 'Briefing'], ['/risk', 'Margin'], ['/tax', 'Taxes'], ['/assets', 'Assets dashboard'], ['/doom', 'Doom dashboard'], ['/euphoria', 'Euphoria dashboard'], ['/stock', 'Stock analysis'], ['/crystal', 'Crystal Ball'], ['/week', 'Weekly review'], ['/activity', 'Activity'], ['/settings', 'Data and settings'], ['/customize', 'Customize']]
        .filter(([href]) => inMenu(PAGES[href], m)).map(([href, t]) => h('a', { href, text: t }))));
  }
  async function openSymbol(sym) {
    openSheet(h('div', { class: 'loading', text: 'Loading ' + sym }));
    const d = await api('/api/symbol?s=' + encodeURIComponent(sym)).catch((e) => ({ error: e.message }));
    if (d.error) { openSheet(h('div', { class: 'alert bad', text: d.error })); return; }
    const p = d.position || {}, q = d.quote || {}, prof = d.profile || {}, inc = d.income_projection || {};
    const chartBox = h('div', { class: 'chart' });
    const lots = (p.lots || []).filter((l) => l.qty > 1e-6);
    const held = (p.accounts || []).filter((a) => a.qty > 1e-9), unit = p.class === 'Crypto' ? 'coins' : 'shares';
    openSheet(
      h('div', { class: 'shtop' }, h('h1', { text: sym }), h('a', { class: 'btn small', href: sym === 'BTC-USD' ? '/crystal' : '/stock?s=' + encodeURIComponent(sym), text: 'Full analysis' })),
      h('p', { class: 'sub', text: [p.name || q.longName, prof.sector_name, prof.industry || prof.category].filter(Boolean).join(' · ') }),
      h('div', { class: 'grid g3' },
        h('div', { class: 'card tile' }, h('div', { class: 'label', text: 'Price' }), h('div', { class: 'val ' + tone(q.regularMarketChangePercent), text: price(q.regularMarketPrice || p.price) }),
          h('div', { class: 'small', text: spct((q.regularMarketChangePercent || 0) / 100, 2) + ' today' }),
          isNum(p.from_ath) ? h('div', { class: 'small', text: p.from_ath > -0.005 ? `At its all-time high (${price(p.ath)})` : `${pct(-p.from_ath, 1)} under its all-time high of ${price(p.ath)} (${shortDate(p.ath_date)})` }) : null),
        tile(unit === 'coins' ? 'Coins you hold' : 'Shares you hold', isNum(p.qty) ? qty(p.qty) : '0', '', !held.length ? 'none held now'
          : held.length === 1 ? `in ${held[0].account}${lots.length > 1 ? `, ${lots.length} lots` : ''}` : held.map((a) => `${qty(a.qty)} in ${a.account}`).join(', ')),
        tile('Value', money(p.value, 0), '', isNum(p.weight) ? `${pct(p.weight)} of holdings` : ''),
        tile('Total gain', isNum(p.gain) ? (CENSOR ? spct(p.gain_pct, 1) : smoney(p.gain, 0)) : 'basis unknown', tone(p.gain), (isNum(p.avg_cost) ? `avg cost ${price(p.avg_cost)}` : '') + (isNum(p.vs_m2) ? `${isNum(p.avg_cost) ? ', ' : ''}${m2Word(p.vs_m2)}` : '')),
        tile('Income / yr', money(inc.annual || 0, 0), '', inc.yield ? `yield ${pct(inc.yield, 2)}` : 'no dividend')),
      h('section', { class: 'block' }, card('Price, last year, with your buys and sells', h('div', { class: 'legend' }, h('span', {}, mkKey('var(--s-blue)'), 'Price'), h('span', {}, mkKey('var(--up)', true), 'Buy'), h('span', {}, mkKey('var(--down)', true), 'Sell')), chartBox)),
      held.length ? bfStories(sym, 3, 'In the news') : null,
      lots.length ? h('section', { class: 'block' }, card(`Lots you hold: ${qty(p.qty)} ${unit} in ${lots.length} lot${lots.length === 1 ? '' : 's'}`, table([
        { label: 'Acquired', get: (l) => shortDate(l.date) }, { label: 'How', get: (l) => l.src }, { label: 'Shares', r: true, get: (l) => qty(l.qty) },
        { label: 'Cost', r: true, get: (l) => (isNum(l.cost) ? money(l.cost) : 'unknown') }, { label: 'Per share', r: true, get: (l) => (isNum(l.cost) ? price(l.cost / l.qty) : '') }], lots))) : null,
      h('section', { class: 'block' }, card('Statement log', actTable(d.activity))));
    const bars = d.bars.slice(-260);
    const trades = d.activity.filter((a) => a.kind === 'trade' && a.date >= (bars[0] || [''])[0]);
    requestAnimationFrame(() => lineChart(chartBox, { dates: bars.map((b) => b[0]), series: [{ name: 'Close', color: 'var(--s-blue)', values: bars.map((b) => b[1]) }], fmt: (v) => price(v), yfmt: (v, step) => price(v, Math.min(2, stepDec(step))), height: 240,
      markers: trades.slice(0, 120).map((t) => ({ date: t.date, value: t.price, color: t.qty && t.amount < 0 ? 'var(--up)' : 'var(--down)', label: t.amount < 0 ? 'Bought' : 'Sold', text: `${qty(t.qty)} @ ${price(t.price)}` })) }));
  }
  function mkKey(color, dot) { const i = h('i', { class: dot ? 'box' : '' }); i.style.background = color; if (dot) i.style.borderRadius = '50%'; return i; }

  // ---- start --------------------------------------------------------------------------------------------------
  let timer = null;
  function schedule() {
    clearTimeout(timer);
    if (document.hidden) return;
    const session = ST.model && ST.model.sync && ST.model.sync.session;
    timer = setTimeout(async () => {
      if (!document.hidden && sheet.hidden && ['home', 'positions', 'tax'].includes(ST.page) && !document.activeElement.matches('input,select,textarea')) { await load(); render(); }
      schedule();
    }, session === 'regular' || (['Live', '1D'].includes(ST.range) && session !== 'closed') ? 30000 : ST.model && ST.model.estimate ? 60000 : 300000);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { load().then(() => { if (sheet.hidden && ['home', 'positions'].includes(ST.page)) render(); }); } schedule(); });
  let rz; window.addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(() => { if (sheet.hidden && !['settings', 'activity', 'customize'].includes(ST.page)) render(); }, 200); });
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
  render();                                          // the loading screen until the first numbers arrive
  load().then(() => { go(location.pathname + location.search, false); schedule(); });
})();
