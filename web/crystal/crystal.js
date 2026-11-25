// Crystal Ball: the page for fin/crystal.py's analysis. Shared by bitcoin.connoraherne.com/crystal-ball and Basis:
// mount(root, data, opts) draws everything into root. opts.mine (Basis only) adds the viewer's holdings.
const NS = 'http://www.w3.org/2000/svg';
const DAY = 864e5;
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const FAM = { cycle: 'Cycle timing', price: 'Price history', onchain: 'On-chain', mining: 'Mining', network: 'Network',
  calendar: 'Calendar', model: 'Published model' };
const LINES = [
  { key: 'realized', label: 'Realized price', c: 'var(--cb-realized)', on: true },
  { key: 'balanced', label: 'Balanced price', c: 'var(--cb-balanced)' },
  { key: 'cvdd', label: 'CVDD', c: 'var(--cb-cvdd)' },
  { key: 'w200', label: '200-week average', c: 'var(--cb-w200)' },
  { key: 'terminal', label: 'Terminal price', c: 'var(--cb-terminal)', dash: '6 4' },
];
const RAINBOW_C = ['#c00000', '#d64018', '#ed7d31', '#f6b45a', '#ffeb84', '#b1d580', '#63be7b', '#54989f', '#4472c4', '#9568db'];

// ---- small helpers ---------------------------------------------------------------------------------------------------
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'text') e.textContent = v;
    else if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'style' && typeof v === 'object') for (const [sk, sv2] of Object.entries(v)) e.style.setProperty(sk.startsWith('--') ? sk : sk.replace(/[A-Z]/g, (m) => '-' + m.toLowerCase()), sv2);
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : String(c));
  return e;
}
function sv(tag, attrs, ...kids) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'text') e.textContent = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : String(c));
  return e;
}
const ms = (iso) => Date.parse(iso + 'T00:00:00Z');
const iso = (t) => new Date(t).toISOString().slice(0, 10);
const day = (s) => { if (!s) return ''; const d = new Date(ms(s)); return `${MON[d.getUTCMonth()]} ${d.getUTCDate()}, ${d.getUTCFullYear()}`; };
const mon = (s) => { const d = new Date(ms(s)); return `${MON[d.getUTCMonth()]} ${d.getUTCFullYear()}`; };
const comma = (v, dp = 0) => Number(v).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp });
// the dollar sign; a host that hides its own amounts can ask for '$' plus a word joiner to mark these as public prices
let USD = '$';
let NODE = 'my node';                          // whose node the difficulty comes from, in the page's words
const usd = (v) => (v == null ? 'n/a' : (v < 0 ? '-' : '') + USD + comma(Math.abs(v), Math.abs(v) < 10 ? 2 : 0));
function usd3(v) {                                   // three significant figures: $48,000, $244,000, $1.23M
  if (v == null || !isFinite(v)) return 'n/a';
  const a = Math.abs(v);
  if (a >= 1e9) return USD + (a / 1e9).toPrecision(3) + 'B';
  if (a >= 1e6) return USD + (a / 1e6).toPrecision(3) + 'M';
  if (a < 1) return USD + a.toPrecision(2);
  const k = Math.pow(10, Math.max(0, Math.floor(Math.log10(a)) - 2));
  return USD + comma(Math.round(a / k) * k);
}
const usdk = (v) => (v >= 1e6 ? USD + +(v / 1e6).toPrecision(3) + 'M' : v >= 1e3 ? USD + +(v / 1e3).toPrecision(3) + 'K' : USD + +v.toPrecision(3));
const pct = (x, dp = 0) => { if (x == null) return 'n/a'; const t = Math.abs(x * 100).toFixed(dp); return (+t === 0 ? '' : x > 0 ? '+' : '-') + t + '%'; };
const under = (x) => (x == null ? '' : x < 0 ? `${Math.abs(x * 100).toFixed(0)}% under` : `${(x * 100).toFixed(0)}% over`);
const daysTxt = (n) => (n > 0 ? '+' : n < 0 ? '-' : '') + comma(Math.abs(n)) + (Math.abs(n) === 1 ? ' day' : ' days');
const median = (a) => { const v = a.filter((x) => x != null).sort((p, q) => p - q); if (!v.length) return null; const m = v.length >> 1; return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2; };
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
function fit(xs, ys) {
  const n = xs.length; if (n < 2) return null;
  const mx = xs.reduce((a, b) => a + b, 0) / n, my = ys.reduce((a, b) => a + b, 0) / n;
  let sxx = 0, sxy = 0; for (let i = 0; i < n; i++) { sxx += (xs[i] - mx) ** 2; sxy += (xs[i] - mx) * (ys[i] - my); }
  if (!sxx) return null; const b = sxy / sxx; return { a: my - b * mx, b };
}
function logTicks(lo, hi) {                          // 1, 2, 5 steps on a log axis, fewer when the span is wide
  const out = [], span = Math.log10(hi / lo);
  const steps = span > 3.5 ? [1] : span > 1.6 ? [1, 3] : [1, 2, 5];
  for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++)
    for (const m of steps) { const v = m * 10 ** e; if (v >= lo && v <= hi) out.push(v); }
  return out.length >= 3 ? out : niceTicks(lo, hi, 4).filter((v) => v > 0);
}
function niceTicks(lo, hi, n = 5) {
  const span = hi - lo || 1, step0 = span / n, mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((k) => span / k <= n + 0.5) || mag * 10;
  const out = []; for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10)); return out;
}

function thin(svg, items, minGap) {          // [{x, el}] in order: append labels that keep minGap apart
  let last = -1e9; for (const it of items) { if (it.x - last >= minGap) { svg.append(it.el); last = it.x; } }
}

// ---- tooltip -----------------------------------------------------------------------------------------------------------
let TIP = null;
function tip() { if (!TIP) { TIP = h('div', { class: 'cb-tip', hidden: true }); document.body.append(TIP); } return TIP; }
function showTip(x, y, title, rows, note) {
  const t = tip();
  t.replaceChildren(h('div', { class: 't', text: title }), ...rows.map((r) => h('div', { class: 'r' },
    h('span', {}, r.c ? h('i', { style: { background: r.c } }) : null, r.label), h('b', { text: r.value }))), note ? h('div', { class: 'w', text: note }) : null);
  t.hidden = false;
  const w = t.offsetWidth, hh = t.offsetHeight;
  t.style.left = clamp(x + 14, 8, window.innerWidth - w - 8) + 'px';
  t.style.top = (y - hh - 12 < 8 ? y + 18 : y - hh - 12) + 'px';
}
const hideTip = () => { if (TIP) TIP.hidden = true; };

// ---- the data, prepared once -------------------------------------------------------------------------------------------
function prep(d) {
  const t0 = ms(d.start), n = d.series.p.length;
  const D = { ...d, t0, n, today: t0 + (n - 1) * DAY };
  D.tAt = (i) => t0 + i * DAY;
  D.iAt = (t) => Math.round((t - t0) / DAY);
  D.power = (t) => 10 ** (d.power.a + d.power.b * Math.log10((t - ms(d.genesis)) / DAY));
  D.rb = (t) => { const nn = (t - ms(d.rainbow.zero)) / DAY; return d.rainbow.lines.map(([a, c]) => 10 ** (a * Math.log(nn + c) + d.rainbow.k)); };
  // power law lines through the cycle tops and bottoms (log price against log days since the genesis block)
  const g = ms(d.genesis), lx = (s) => Math.log10((ms(s) - g) / DAY);
  const tops = d.cycles.slice(-3), bots = d.cycles.filter((c) => c.bottom_set).slice(-3);
  const ft = fit(tops.map((c) => lx(c.top)), tops.map((c) => Math.log10(c.top_price)));
  const fb = fit(bots.map((c) => lx(c.bottom)), bots.map((c) => Math.log10(c.bottom_price)));
  D.ceil = ft ? (t) => 10 ** (ft.a + ft.b * Math.log10((t - g) / DAY)) : null;
  D.floor = fb ? (t) => 10 ** (fb.a + fb.b * Math.log10((t - g) / DAY)) : null;
  return D;
}
const Q = (D, q) => D.questions[q] || {};
const qv = (D, q, f = 'mid') => (Q(D, q).crowd || {})[f];

// ---- the page ------------------------------------------------------------------------------------------------------------
function publicText(o) {                       // every '$' in the engine's own sentences gets the same mark
  if (typeof o === 'string') return o.indexOf('$') >= 0 ? o.split('$').join(USD) : o;
  if (Array.isArray(o)) return o.map(publicText);
  if (o && typeof o === 'object') { const out = {}; for (const [k, v] of Object.entries(o)) out[k] = k === 'series' ? v : publicText(v); return out; }
  return o;
}

export function mount(root, data, opts = {}) {
  USD = opts.publicPrices ? '$\u2060' : '$';
  NODE = opts.node || 'my node';
  const D = prep(opts.publicPrices ? publicText(data) : data);
  root.classList.add('cb');
  const redraw = [];
  root.replaceChildren(
    nowPanel(D),
    crowdSection(D, redraw),
    clockSection(D, redraw),
    signalSection(D),
    chartSection(D, redraw),
    cyclesSection(D, redraw),
    indicatorSection(D, redraw),
    miningSection(D, redraw),
    treasurySection(D, opts),
    methodSection(D),
  );
  let w = root.clientWidth, rt;
  const ro = new ResizeObserver(() => {
    if (Math.abs(root.clientWidth - w) < 8) return;
    w = root.clientWidth; clearTimeout(rt); rt = setTimeout(() => redraw.forEach((f) => f()), 120);
  });
  ro.observe(root);
  requestAnimationFrame(() => redraw.forEach((f) => f()));
  return { destroy: () => { ro.disconnect(); hideTip(); } };
}

// ---- now -----------------------------------------------------------------------------------------------------------------
function verdict(D) {
  const n = D.now, out = [];
  const cps = Object.fromEntries((D.checkpoints || []).map((c) => [c.key, c]));
  const b = cps.bottom;
  if (b && !n.bottom_set) {
    const m = /(\d+) to (\d+)/.exec(b.label);
    if (m) out.push(`Past bottoms came ${m[1]} to ${m[2]} days after the top; this cycle is ${comma(n.days_since_top)} days in.`);
    const above = D.price / n.low_price - 1;
    out.push(`The lowest close so far is ${usd(n.low_price)} on ${day(n.low)}` + (above > 0.005 ? `, ${Math.round(above * 100)}% under today's price.` : ', about where it is today.'));
  } else if (n.bottom_set) {
    out.push(`The bottom is in: ${usd(n.low_price)} on ${day(n.low)}, ${comma(Math.round((ms(n.low) - ms(n.top)) / DAY))} days after the top.`);
  }
  const r = cps.realized;
  if (r && !n.bottom_set) out.push(r.status === 'on' ? 'Like every past bottom, this cycle has closed under the realized price.'
    : `Every past bottom closed under the realized price (${usd(n.realized)}); this cycle has not yet.`);
  const sig = D.signals.bottom.rows, met = sig.filter((x) => x.met).length;
  if (!n.bottom_set) out.push(`${met} of ${sig.length} readings that marked past bottoms are there now.`);
  return out.join(' ');
}

function nowPanel(D) {
  const n = D.now;
  const kpi = (k, v, note) => h('div', { class: 'kpi' }, h('div', { class: 'k', text: k }), h('div', { class: 'v num', text: v }), h('div', { class: 'n', text: note }));
  const bp = Q(D, 'bottom_price').crowd, bd = Q(D, 'bottom_date').crowd, tp = Q(D, 'top_price').crowd, td = Q(D, 'top_date').crowd;
  const built = new Date(D.built);
  return h('div', { class: 'box' },
    h('div', { class: 'now' },
      h('div', { class: 'now-main' },
        h('div', { class: 'k', text: 'Where we are' }),
        h('div', { class: 'phase', text: D.phase.label }),
        h('div', { class: 'now-price num', text: usd(D.price) }),
        h('div', { class: 'now-sub', text: n.top ? `${comma(n.days_since_top)} days after the ${day(n.top)} top, ${under(n.from_top)} it` : '' }),
        h('p', { class: 'verdict', text: verdict(D) })),
      h('div', { class: 'kpis' },
        bp ? kpi(n.bottom_set ? 'Bottom' : 'Crowd bottom', n.bottom_set ? usd3(n.low_price) : usd3(bp.mid), n.bottom_set ? day(n.low) : `middle half ${usd3(bp.lo)} to ${usd3(bp.hi)}`) : null,
        bd ? kpi('Bottom date', n.bottom_set ? day(n.low) : day(bd.mid), n.bottom_set ? 'set' : `middle half ${day(bd.lo)} to ${day(bd.hi)}`) : null,
        kpi('Realized price', usd(n.realized), `price is ${under(D.price / n.realized - 1)} it`),
        kpi('Next halving', day(n.halving), n.next_halving_height ? `block ${comma(n.next_halving_height)}${n.height ? `, ${comma(n.next_halving_height - n.height)} blocks away` : ''}` : ''),
        td ? kpi('Next top', mon(td.mid), `middle half ${day(td.lo)} to ${day(td.hi)}`) : null,
        tp ? kpi('Crowd top', usd3(tp.mid), `middle half ${usd3(tp.lo)} to ${usd3(tp.hi)}`) : null)),
    h('div', { class: 'stamp', text: `Daily data through ${day(D.cm_last)}${D.spot ? ', price now from Coinbase' : ''}. Coin days destroyed through ${day(D.cdd_to)}. Built ${built.toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}.` }));
}

// ---- the crowd -------------------------------------------------------------------------------------------------------------
function recText(Qd, kind) {
  const f = (r) => (kind === 'date' ? daysTxt(r.err) : pct(r.err)) + ' in ' + r.cycle;
  const a = (Qd.record || []).map(f), b = (Qd.weighted_record || []).map(f);
  if (!a.length) return null;
  return h('div', { class: 'rec' }, 'Replayed on past cycles with only what was known then, the crowd missed by ', h('b', { text: a.join(', ') }),
    b.length ? ['; weighted by record, ', h('b', { text: b.join(', ') })] : null, '.');
}

function strip(D, q, Qd, redraw) {
  const box = h('div', { class: 'strip' });
  const kind = Qd.kind, takes = Qd.takes.filter((t) => t.v != null);
  const val = (v) => (kind === 'date' ? ms(v) : v);
  const draw = () => {
    const W = box.clientWidth || 600, H = 92, pad = 6;
    const vals = takes.map((t) => val(t.v));
    const ref = kind === 'date' ? D.today : D.price;
    if (q !== 'top_date' && q !== 'top_price') vals.push(ref);
    let lo = Math.min(...vals), hi = Math.max(...vals);
    const logx = kind !== 'date';
    const tx = logx ? Math.log : (v) => v;
    if (logx) { lo /= 1.08; hi *= 1.08; } else { const p = (hi - lo) * 0.06 || 20 * DAY; lo -= p; hi += p; }
    const X = (v) => pad + (tx(v) - tx(lo)) / (tx(hi) - tx(lo) || 1) * (W - pad * 2);
    const svg = sv('svg', { viewBox: `0 0 ${W} ${H}`, height: H });
    const ticks = logx ? logTicks(lo, hi) : niceDateTicks(lo, hi, Math.max(3, Math.floor(W / 110)));
    for (const t of ticks) {
      svg.append(sv('line', { class: 'grid', x1: X(t), x2: X(t), y1: 8, y2: H - 20 }));
      svg.append(sv('text', { class: 'ax', x: X(t), y: H - 6, 'text-anchor': 'middle', text: logx ? usdk(t) : (ticks.length > 6 ? mon(iso(t)).slice(0, 3) + " '" + iso(t).slice(2, 4) : mon(iso(t))) }));
    }
    const cr = Qd.crowd;
    if (cr) {
      svg.append(sv('rect', { class: 'iqr', x: X(val(cr.lo)), y: 8, width: Math.max(2, X(val(cr.hi)) - X(val(cr.lo))), height: H - 28, rx: 3 }));
      svg.append(sv('line', { class: 'mid', x1: X(val(cr.mid)), x2: X(val(cr.mid)), y1: 4, y2: H - 20 }));
    }
    if (q !== 'top_date' && q !== 'top_price') {
      svg.append(sv('line', { class: 'nowl', x1: X(ref), x2: X(ref), y1: 4, y2: H - 20 }));
      svg.append(sv('text', { class: 'lab', x: X(ref) + 4, y: 14, text: kind === 'date' ? 'today' : 'now' }));
    }
    // dots, lifted into rows so close guesses stay apart
    const placed = [], rows = [H - 30, H - 42, H - 54, H - 66, H - 78];
    const sorted = takes.map((t) => ({ t, x: X(val(t.v)) })).sort((a, b) => a.x - b.x);
    for (const p of sorted) {
      let r = 0; while (r < rows.length - 1 && placed.some((o) => o.r === r && Math.abs(o.x - p.x) < 11)) r++;
      placed.push({ ...p, r });
    }
    for (const p of placed) {
      const dot = sv('circle', { class: 'dot', cx: p.x, cy: rows[p.r], r: 5 });
      const hit = sv('circle', { class: 'hit', cx: p.x, cy: rows[p.r], r: 9 });
      const on = (e) => {
        dot.classList.add('on');
        showTip(e.clientX, e.clientY, p.t.name, [{ label: FAM[p.t.family] || p.t.family, value: kind === 'date' ? day(p.t.v) : usd3(p.t.v) }], p.t.why);
      };
      hit.addEventListener('pointerenter', on); hit.addEventListener('pointermove', on);
      hit.addEventListener('pointerleave', () => { dot.classList.remove('on'); hideTip(); });
      svg.append(dot, hit);
    }
    box.replaceChildren(svg);
  };
  redraw.push(draw);
  return box;
}

function niceDateTicks(lo, hi, n) {
  const span = (hi - lo) / DAY, out = [];
  const stepM = span > 3000 ? 24 : span > 1500 ? 12 : span > 700 ? 6 : span > 300 ? 3 : span > 120 ? 1 : 1;
  const d = new Date(lo); d.setUTCDate(1); d.setUTCHours(0, 0, 0, 0);
  while (d.getTime() < lo || d.getUTCMonth() % stepM) d.setUTCMonth(d.getUTCMonth() + 1);
  while (d.getTime() <= hi) { out.push(d.getTime()); d.setUTCMonth(d.getUTCMonth() + stepM); }
  if (span <= 120 && out.length < 3) { out.length = 0; const s = Math.max(7, Math.round(span / n / 7) * 7) * DAY; for (let t = lo + s / 2; t < hi; t += s) out.push(t); }
  return out;
}

function takesTable(Qd) {
  const kind = Qd.kind;
  const rows = Qd.takes.slice().sort((a, b) => (b.v != null) - (a.v != null) || (b.weight || 0) - (a.weight || 0));
  return h('details', { class: 'takes' }, h('summary', { text: `All ${Qd.takes.length} takes, with how each did on past cycles` }),
    h('div', { class: 'tw' }, h('table', { class: 't' },
      h('thead', {}, h('tr', {}, h('th', { text: 'Take' }), h('th', { text: 'Guess' }), h('th', { text: 'Past cycles' }), h('th', { class: 'r', text: 'Weight' }))),
      h('tbody', {}, rows.map((t) => h('tr', { class: t.v == null ? 'off' : '' },
        h('td', {}, h('span', { class: 'nm', text: t.name }), ' ', h('span', { class: 'fam', text: FAM[t.family] || t.family }), h('span', { class: 'how', text: t.how })),
        h('td', {}, h('span', { class: 'num', text: t.v == null ? 'waiting' : kind === 'date' ? day(t.v) : usd3(t.v) }), t.why ? h('span', { class: 'how', text: t.why }) : null),
        h('td', {}, t.record.length ? t.record.map((r) => h('div', { class: 'miss' }, h('span', { class: 'dim', text: r.cycle + ' ' }),
          h('span', { class: Math.abs(kind === 'date' ? r.err / 120 : r.err) < 0.15 ? 'up' : Math.abs(kind === 'date' ? r.err / 120 : r.err) > 0.4 ? 'down' : '',
            text: kind === 'date' ? daysTxt(r.err) : pct(r.err) }))) : h('span', { class: 'dim', text: 'untested' })),
        h('td', { class: 'r num', text: t.weight != null ? Math.round(t.weight * 100) + '%' : '' })))))));
}

function crowdSection(D, redraw) {
  const box = (q, wide) => {
    const Qd = Q(D, q); if (!Qd.takes) return null;
    const kind = Qd.kind, cr = Qd.crowd, wc = Qd.weighted;
    const f = (v) => (kind === 'date' ? day(v) : usd3(v));
    const ans = Qd.answer != null ? h('div', { class: 'alt' }, 'Answered: ', h('b', { text: f(Qd.answer) })) : null;
    const el = h('div', { class: 'box q' + (wide ? ' wide' : '') },
      h('div', { class: 'hd' }, h('h3', { text: Qd.label }), h('span', { class: 'sp' }), h('span', { class: 'k', text: `${cr ? cr.n : 0} of ${Qd.takes.length} takes` })),
      h('div', { class: 'ans' }, h('span', { class: 'big num', text: cr ? f(cr.mid) : 'waiting' }), cr ? h('span', { class: 'rng', text: `middle half ${f(cr.lo)} to ${f(cr.hi)}` }) : null),
      wc ? h('div', { class: 'alt' }, 'Weighted by each take\'s record: ', h('b', { text: f(wc.mid) })) : null, ans,
      cr ? strip(D, q, Qd, redraw) : null,
      recText(Qd, kind), takesTable(Qd));
    return el;
  };
  const sec = h('div', { class: 'sec', id: 'crowd' },
    h('h2', { text: 'The crowd' }),
    h('p', { class: 'lede', text: 'Each rule below is a take: one guess at one question, from one way of reading Bitcoin\'s history. The answer is the median of the takes, the way a fair crowd\'s median guess at an ox\'s weight in 1906 landed within 1% of it. A crowd only cancels errors that are independent, and many of these read the same price history, so they can be wrong together. Each take was also replayed on the 2017 and 2021 cycles with only the data that existed then.' }),
    h('div', { class: 'qgrid' }, box('bottom_price'), box('bottom_date'), box('top_price'), box('top_date'), box('fair', true)));
  return sec;
}

// ---- cycle clock --------------------------------------------------------------------------------------------------------------
const STATUS = { on: 'On schedule', off: 'Off schedule', early: 'Early', late: 'Late', open: 'Open', 'open-late': 'Open, late', due: 'Due', waiting: 'Waiting' };

function clockSection(D, redraw) {
  const cps = (D.checkpoints || []).filter((c) => c.from || c.date);
  const box = h('div', { class: 'clock' });
  const draw = () => {
    const W = box.clientWidth - 40 || 800, rowH = 30, top = 24, H = top + cps.length * rowH + 24;
    const ts = cps.flatMap((c) => [c.from, c.to, c.date].filter(Boolean).map(ms)).concat([D.today]);
    const lo = Math.min(...ts) - 60 * DAY, hi = Math.max(...ts) + 60 * DAY;
    const X = (t) => (t - lo) / (hi - lo) * W;
    const svg = sv('svg', { viewBox: `0 0 ${W} ${H}`, height: H });
    for (let y = new Date(lo).getUTCFullYear() + 1; ms(`${y}-01-01`) < hi; y++) {
      const x = X(ms(`${y}-01-01`));
      svg.append(sv('line', { class: 'grid', x1: x, x2: x, y1: 14, y2: H - 18 }), sv('text', { class: 'ax', x, y: H - 4, 'text-anchor': 'middle', text: String(y) }));
    }
    cps.forEach((c, i) => {
      const y = top + i * rowH;
      svg.append(sv('rect', { class: 'lane', x: 0, y: y - 9, width: W, height: 18, rx: 4 }));
      if (c.from && c.to) svg.append(sv('rect', { class: 'win ' + c.status, x: X(ms(c.from)), y: y - 6, width: Math.max(4, X(ms(c.to)) - X(ms(c.from))), height: 12, rx: 3 }));
      if (c.date) svg.append(sv('circle', { class: 'ev', cx: X(ms(c.date)), cy: y, r: 5.5 }));
      const anchorRight = X(ms(c.from || c.date)) > W * 0.62;
      const lx = anchorRight ? X(ms(c.from || c.date)) - 8 : X(ms(c.to || c.date)) + 9;
      svg.append(sv('text', { class: 'lbl', x: lx, y: y + 4, 'text-anchor': anchorRight ? 'end' : 'start', text: c.label.split(',')[0] }));
    });
    svg.append(sv('line', { class: 'today', x1: X(D.today), x2: X(D.today), y1: 8, y2: H - 18 }),
      sv('text', { class: 'ax', x: X(D.today), y: 9, 'text-anchor': 'middle', text: 'today', fill: 'var(--cb-accent-hi)' }));
    box.replaceChildren(svg);
  };
  redraw.push(draw);
  return h('div', { class: 'sec', id: 'clock' },
    h('h2', { text: 'Cycle clock' }),
    h('p', { class: 'lede', text: 'This cycle against the last three, event by event. Each bar is the window past cycles set for that event; a dot is when it happened. The estimate for the next top gets firmer as these land on schedule.' }),
    h('div', { class: 'box' }, box,
      h('div', { class: 'tw' }, h('table', { class: 't' },
        h('thead', {}, h('tr', {}, h('th', { text: 'Checkpoint' }), h('th', { class: 'hide-s', text: 'Window' }), h('th', { text: 'Status' }))),
        h('tbody', {}, cps.map((c) => h('tr', {},
          h('td', {}, h('span', { class: 'nm', text: c.label }), h('span', { class: 'how', text: c.note }),
            h('span', { class: 'how num show-s', text: c.from ? `${day(c.from)} to ${day(c.to)}` : day(c.date) })),
          h('td', { class: 'num hide-s', text: c.from ? `${day(c.from)} to ${day(c.to)}` : day(c.date) }),
          h('td', {}, h('span', { class: 'pill ' + c.status, text: STATUS[c.status] || c.status })))))))));
}

// ---- signals ----------------------------------------------------------------------------------------------------------------
function signalSection(D) {
  const wrap = h('div', {});
  let which = 'bottom';
  const fmtv = (r, v) => (v == null ? 'n/a' : r.unit === 'band' ? D.rainbow.names[v] : v.toFixed(2));
  const draw = () => {
    const S = D.signals[which], met = S.rows.filter((r) => r.met).length;
    wrap.replaceChildren(
      h('div', { class: 'hd' }, h('h3', { text: `${met} of ${S.rows.length} readings are where they were at past ${which === 'bottom' ? 'bottoms' : 'tops'}` }), h('span', { class: 'sp' }),
        h('div', { class: 'seg' }, ['bottom', 'top'].map((k) => h('button', { type: 'button', class: k === which ? 'on' : '', text: k === 'bottom' ? 'Bottoms' : 'Tops', onclick: () => { which = k; draw(); } })))),
      h('div', { class: 'tw' }, h('table', { class: 't' },
        h('thead', {}, h('tr', {}, h('th', { text: 'Reading' }), S.cycles.map((c) => h('th', { class: 'r', text: c.slice(0, 4) })), h('th', { class: 'r', text: 'Now' }), h('th', { class: 'r', text: 'There now' }))),
        h('tbody', {}, S.rows.map((r) => h('tr', {},
          h('td', {}, h('span', { class: 'nm', text: r.label })),
          r.then.map((v) => h('td', { class: 'r num', text: fmtv(r, v) })),
          h('td', { class: 'r num', text: fmtv(r, r.now) }),
          h('td', { class: 'r' }, h('span', { class: r.met ? 'yes' : 'no', text: r.met ? 'Yes' : 'Not yet' }))))))));
  };
  draw();
  return h('div', { class: 'sec', id: 'signals' },
    h('h2', { text: 'Then and now' }),
    h('p', { class: 'lede', text: 'The readings at each past bottom and top beside today\'s. A reading counts as there when it is at least as low as the highest past bottom reading (or as high as the lowest past top reading).' }),
    h('div', { class: 'box' }, wrap));
}

// ---- the main chart -------------------------------------------------------------------------------------------------------------
function chartSection(D, redraw) {
  const st = { range: 'all', on: new Set(['realized', 'power']) };
  for (const l of LINES) if (l.on) st.on.add(l.key);
  const chart = h('div', { class: 'chart' });
  const chips = h('div', { class: 'chips' });
  const seg = h('div', { class: 'seg' });
  const RANGES = [['all', 'All'], ['2017', 'Since 2017'], ['4y', '4 years'], ['1y', '1 year'], ['ahead', 'Ahead']];
  const extra = [{ key: 'power', label: 'Power law', c: 'var(--cb-power)' }, { key: 'rainbow', label: 'Rainbow', c: '#ffeb84' }];
  const paintCtl = () => {
    seg.replaceChildren(...RANGES.map(([k, l]) => h('button', { type: 'button', class: st.range === k ? 'on' : '', text: l, onclick: () => { st.range = k; paintCtl(); draw(); } })));
    chips.replaceChildren(...[...LINES, ...extra].map((l) => h('button', { type: 'button', class: 'chip' + (st.on.has(l.key) ? ' on' : ''), style: { '--c': l.c },
      onclick: () => { st.on.has(l.key) ? st.on.delete(l.key) : st.on.add(l.key); paintCtl(); draw(); } }, h('i'), l.label)));
  };
  const td = Q(D, 'top_date').crowd, bd = Q(D, 'bottom_date').crowd, tp = Q(D, 'top_price').crowd, bp = Q(D, 'bottom_price').crowd;
  const end = Math.max(D.today + 365 * DAY, td ? ms(td.hi) + 150 * DAY : 0);
  const draw = () => {
    const W = Math.max(300, chart.clientWidth - 8), H = W < 600 ? 300 : 420, L = 8, R = W < 600 ? 64 : 92, T = 10, B = 24;
    let t0 = D.t0, t1 = end;
    if (st.range === '2017') t0 = ms('2017-01-01');
    if (st.range === '4y') { t0 = D.today - 4 * 365 * DAY; t1 = D.today + 30 * DAY; }
    if (st.range === '1y') { t0 = D.today - 365 * DAY; t1 = D.today + 10 * DAY; }
    if (st.range === 'ahead') t0 = ms('2024-01-01');
    const i0 = clamp(D.iAt(t0), 0, D.n - 1), i1 = clamp(D.iAt(Math.min(t1, D.today)), 0, D.n - 1);
    const S = D.series, vals = [];
    for (let i = i0; i <= i1; i++) { vals.push(S.p[i]); for (const l of LINES) if (st.on.has(l.key) && S[l.key][i] > S.p[i] / 6) vals.push(S[l.key][i]); }
    if (t1 > D.today) { if (bp && st.range !== '1y') vals.push(bp.lo); if (tp) vals.push(tp.hi); }
    if (st.on.has('power')) { vals.push(D.power(t0), D.power(t1)); if (D.ceil && t1 > D.today) vals.push(Math.min(D.ceil(t1), tp ? tp.hi * 2 : Infinity)); }
    let lo = Math.min(...vals.filter((v) => v > 0)), hi = Math.max(...vals);
    lo /= 1.25; hi *= 1.25;
    const X = (t) => L + (t - t0) / (t1 - t0) * (W - L - R), Y = (v) => T + (Math.log(hi) - Math.log(v)) / (Math.log(hi) - Math.log(lo)) * (H - T - B);
    const svg = sv('svg', { viewBox: `0 0 ${W} ${H}`, height: H });
    const clip = 'cbclip' + Math.random().toString(36).slice(2, 7);
    svg.append(sv('defs', {}, sv('clipPath', { id: clip }, sv('rect', { x: L, y: T, width: W - L - R, height: H - T - B }))));
    const body = sv('g', { 'clip-path': `url(#${clip})` });
    if (t1 > D.today) body.append(sv('rect', { class: 'future', x: X(D.today), y: T, width: X(t1) - X(D.today), height: H - T - B }));
    const step = Math.max(1, Math.floor((i1 - i0) / (W * 1.2)));
    const pathOf = (f, ta, tb, n = 160) => { let d = ''; for (let k = 0; k <= n; k++) { const t = ta + (tb - ta) * k / n, v = f(t); if (v > 0) d += (d ? 'L' : 'M') + X(t).toFixed(1) + ',' + Y(v).toFixed(1); } return d; };
    if (st.on.has('rainbow')) {
      const n = 200, xs = [], bands = [];
      const r0 = Math.max(t0, ms(D.rainbow.zero));            // Blockchaincenter's chart starts in 2012
      for (let k = 0; k <= n; k++) { const t = r0 + (t1 - r0) * k / n; xs.push(t); const Lr = D.rb(t); const e = [Lr[0] * Math.sqrt(Lr[0] / Lr[1])]; for (let j = 0; j < Lr.length - 1; j++) e.push(Math.sqrt(Lr[j] * Lr[j + 1])); e.push(Lr[Lr.length - 1] * Math.sqrt(Lr[Lr.length - 1] / Lr[Lr.length - 2])); bands.push(e); }
      for (let j = 0; j < RAINBOW_C.length; j++) {
        let d = 'M'; xs.forEach((t, k) => { d += X(t).toFixed(1) + ',' + Y(bands[k][j]).toFixed(1) + 'L'; });
        for (let k = xs.length - 1; k >= 0; k--) d += X(xs[k]).toFixed(1) + ',' + Y(bands[k][j + 1]).toFixed(1) + (k ? 'L' : 'Z');
        body.append(sv('path', { d, fill: RAINBOW_C[j], 'fill-opacity': 0.2 }));
      }
    }
    for (const t of logTicks(lo, hi)) {
      svg.append(sv('line', { class: 'grid', x1: L, x2: W - R, y1: Y(t), y2: Y(t) }));
      svg.append(sv('text', { class: 'ax', x: W - R + 6, y: Y(t) + 3.5, text: usdk(t) }));
    }
    const span = (t1 - t0) / DAY, yrs = [];
    for (let y = new Date(t0).getUTCFullYear() + 1; ms(`${y}-01-01`) < t1; y++) {
      if (span > 2500 && y % 2) continue;
      yrs.push({ x: X(ms(`${y}-01-01`)), el: sv('text', { class: 'ax', x: X(ms(`${y}-01-01`)), y: H - 6, 'text-anchor': 'middle', text: String(y) }) });
    }
    thin(svg, yrs, 42);
    if (span < 500) for (let m = new Date(t0); m < t1; m.setUTCMonth(m.getUTCMonth() + 1)) {
      m.setUTCDate(1); if (m.getTime() < t0 || m.getUTCMonth() === 0) continue;
      if (span > 200 && m.getUTCMonth() % 3) continue;
      svg.append(sv('text', { class: 'ax', x: X(m.getTime()), y: H - 6, 'text-anchor': 'middle', text: MON[m.getUTCMonth()] }));
    }
    // halvings, the next one dashed
    const hls = [];
    for (const hd of [...D.halvings, D.now.halving]) {
      const t = ms(hd); if (t < t0 || t > t1) continue;
      body.append(sv('line', { class: 'hl', x1: X(t), x2: X(t), y1: T, y2: H - B }));
      const lt = hd === D.now.halving ? 'Halving (est.)' : 'Halving', wl = lt.length * 6.2, right = X(t) + 6 + wl > W - R;
      const x0 = right ? X(t) - 4 - wl : X(t) + 4;
      if (hls.length && x0 < hls[hls.length - 1] + 8) continue;           // no room beside the last label
      hls.push(x0 + wl);
      body.append(sv('text', { class: 'hlab', x: right ? X(t) - 4 : X(t) + 4, y: H - B - 7, 'text-anchor': right ? 'end' : 'start', text: lt }));
    }
    // crowd windows ahead
    const win = (dq, pq, label) => {
      if (!dq || !pq) return;
      const x0 = X(ms(dq.lo)), x1 = X(ms(dq.hi)), y0 = Y(pq.hi), y1 = Y(pq.lo);
      body.append(sv('rect', { class: 'win', x: x0, y: y0, width: Math.max(3, x1 - x0), height: Math.max(3, y1 - y0) }),
        sv('rect', { class: 'winb', x: x0, y: y0, width: Math.max(3, x1 - x0), height: Math.max(3, y1 - y0) }),
        x1 + 8 + label.length * 6.2 > W - R ? sv('text', { class: 'hlab', x: x0 - 5, y: (y0 + y1) / 2 + 3, 'text-anchor': 'end', text: label, fill: 'var(--cb-accent-hi)' })
          : sv('text', { class: 'hlab', x: x1 + 5, y: (y0 + y1) / 2 + 3, text: label, fill: 'var(--cb-accent-hi)' }));
    };
    if (!D.now.bottom_set) win(bd, bp, 'Crowd bottom');
    win(td, tp, 'Crowd top');
    if (st.on.has('power')) {
      body.append(sv('path', { class: 'line', d: pathOf(D.power, t0, t1), stroke: 'var(--cb-power)', 'stroke-dasharray': '7 5' }));
      if (D.floor) body.append(sv('path', { class: 'line', d: pathOf(D.floor, Math.max(t0, ms('2014-06-01')), t1), stroke: 'var(--cb-power)', 'stroke-opacity': 0.55, 'stroke-dasharray': '2 4' }));
      if (D.ceil) body.append(sv('path', { class: 'line', d: pathOf(D.ceil, Math.max(t0, ms('2013-06-01')), t1), stroke: 'var(--cb-power)', 'stroke-opacity': 0.55, 'stroke-dasharray': '2 4' }));
    }
    const seriesPath = (arr) => { let d = ''; for (let i = i0; i <= i1; i += step) { const v = arr[i]; if (v > 0) d += (d ? 'L' : 'M') + X(D.tAt(i)).toFixed(1) + ',' + Y(v).toFixed(1); else if (d && !d.endsWith('M')) d += ''; } const v = arr[i1]; if (v > 0) d += 'L' + X(D.tAt(i1)).toFixed(1) + ',' + Y(v).toFixed(1); return d; };
    for (const l of LINES) if (st.on.has(l.key)) body.append(sv('path', { class: 'line', d: seriesPath(S[l.key]), stroke: l.c, 'stroke-dasharray': l.dash }));
    // price: daily highs and lows per pixel so tops and bottoms survive the thinning
    let dp = '';
    for (let i = i0; i <= i1; i += step) {
      let mx = -Infinity, mn = Infinity, last = null;
      for (let j = i; j < Math.min(i + step, i1 + 1); j++) { const v = S.p[j]; if (v > 0) { mx = Math.max(mx, v); mn = Math.min(mn, v); last = v; } }
      if (last == null) continue;
      const x = X(D.tAt(i)).toFixed(1);
      dp += (dp ? 'L' : 'M') + x + ',' + Y(step > 1 ? mx : last).toFixed(1) + (step > 1 ? 'L' + x + ',' + Y(mn).toFixed(1) : '');
    }
    body.append(sv('path', { class: 'line price', d: dp }));
    for (const c of D.cycles) {
      if (ms(c.top) >= t0 && ms(c.top) <= t1) body.append(sv('circle', { class: 'mk top', cx: X(ms(c.top)), cy: Y(c.top_price), r: 4.5 }));
      if (c.bottom_set && ms(c.bottom) >= t0) body.append(sv('circle', { class: 'mk bot', cx: X(ms(c.bottom)), cy: Y(c.bottom_price), r: 4.5 }));
    }
    svg.append(body);
    // labels at the right edge of today for the lines that are on
    const labs = [{ v: S.p[i1], t: 'Price', c: 'var(--cb-price)' }, ...LINES.filter((l) => st.on.has(l.key) && S[l.key][i1]).map((l) => ({ v: S[l.key][i1], t: l.label.replace(' price', '').replace(' average', ''), c: l.c }))];
    if (t1 <= D.today + 40 * DAY) {
      labs.sort((a, b) => Y(a.v) - Y(b.v));
      let yPrev = -99;
      for (const lb of labs) { const y = Math.max(Y(lb.v) + 3.5, yPrev + 12); yPrev = y; svg.append(sv('text', { class: 'endlab', x: X(D.tAt(i1)) + 6, y, fill: lb.c, text: lb.t })); }
    }
    // hover
    const cross = sv('line', { class: 'cross', y1: T, y2: H - B, visibility: 'hidden' });
    const dot = sv('circle', { class: 'cdot', r: 4, fill: 'var(--cb-price)', visibility: 'hidden' });
    svg.append(cross, dot);
    const move = (e) => {
      const r = svg.getBoundingClientRect(), x = (e.clientX - r.left) * W / r.width;
      if (x < L || x > W - R) { leave(); return; }
      const t = t0 + (x - L) / (W - L - R) * (t1 - t0), i = D.iAt(t);
      cross.setAttribute('x1', x); cross.setAttribute('x2', x); cross.setAttribute('visibility', 'visible');
      const rows = [];
      if (i >= 0 && i < D.n) {
        dot.setAttribute('cx', X(D.tAt(i))); dot.setAttribute('cy', Y(S.p[i])); dot.setAttribute('visibility', 'visible');
        rows.push({ label: 'Price', value: usd(S.p[i]), c: 'var(--cb-price)' });
        for (const l of LINES) if (st.on.has(l.key) && S[l.key][i]) rows.push({ label: l.label, value: usd(S[l.key][i]), c: l.c });
      } else dot.setAttribute('visibility', 'hidden');
      if (st.on.has('power')) rows.push({ label: 'Power law', value: usd(D.power(t)), c: 'var(--cb-power)' });
      if (st.on.has('rainbow')) { const Lr = D.rb(t), p = i < D.n ? S.p[i] : null; if (p) { let b = Lr.length - 1; for (let j = 0; j < Lr.length - 1; j++) if (p > Math.sqrt(Lr[j] * Lr[j + 1])) { b = j; break; } rows.push({ label: 'Rainbow', value: D.rainbow.names[b] }); } }
      showTip(e.clientX, e.clientY, day(iso(t)) + (t > D.today ? ' (ahead)' : ''), rows);
    };
    const leave = () => { cross.setAttribute('visibility', 'hidden'); dot.setAttribute('visibility', 'hidden'); hideTip(); };
    svg.addEventListener('pointermove', move); svg.addEventListener('pointerleave', leave); svg.addEventListener('pointerdown', move);
    chart.replaceChildren(svg);
  };
  paintCtl();
  redraw.push(draw);
  return h('div', { class: 'sec', id: 'chart' },
    h('h2', { text: 'Price, the yardsticks and the crowd ahead' }),
    h('p', { class: 'lede', text: 'Daily closes since July 2010 on a log scale, with the lines the takes read. The boxes ahead are the crowd\'s middle half for the bottom and the next top, in time and price.' }),
    h('div', { class: 'box' }, h('div', { class: 'ctl' }, seg, chips), chart,
      h('div', { class: 'legend' }, h('span', {}, h('i', { class: 'dot', style: { '--c': 'var(--cb-terminal)' } }), 'Cycle top'),
        h('span', {}, h('i', { class: 'dot', style: { '--c': 'var(--cb-balanced)' } }), 'Cycle bottom'),
        h('span', {}, h('i', { style: { '--c': 'var(--cb-power)' } }), 'Power law fit (dashed), lines through tops and bottoms (dotted)'))));
}

// ---- cycles lined up -----------------------------------------------------------------------------------------------------------
function cyclesSection(D, redraw) {
  let anchor = 'top';
  const seg = h('div', { class: 'seg' }), chart = h('div', { class: 'chart' }), legend = h('div', { class: 'legend' });
  const COLS = ['var(--cb-realized)', 'var(--cb-balanced)', 'var(--cb-cvdd)', 'var(--cb-accent)'];
  const draw = () => {
    seg.replaceChildren(...[['top', 'From the top'], ['bottom', 'From the bottom'], ['halving', 'From the halving']].map(([k, l]) =>
      h('button', { type: 'button', class: anchor === k ? 'on' : '', text: l, onclick: () => { anchor = k; draw(); } })));
    const cyc = D.cycles.slice(-4);
    const lines = cyc.map((c, j) => {
      const a = anchor === 'top' ? c.top_i : anchor === 'bottom' ? c.bottom_i : c.halving_i;
      const nxt = D.cycles[D.cycles.indexOf(c) + 1];
      const end = nxt ? (anchor === 'top' ? nxt.top_i : anchor === 'bottom' ? nxt.bottom_i : nxt.halving_i) : D.n - 1;
      if (anchor === 'bottom' && !c.bottom_set) return null;
      const pts = []; for (let i = a; i <= Math.min(end, D.n - 1); i++) pts.push([i - a, D.series.p[i] / D.series.p[a]]);
      return { label: (anchor === 'top' ? c.top : anchor === 'bottom' ? c.bottom : c.halving).slice(0, 4), pts, c: j === cyc.length - 1 ? 'var(--cb-accent-hi)' : COLS[j], now: j === cyc.length - 1 };
    }).filter(Boolean);
    const W = Math.max(300, chart.clientWidth - 8), H = W < 600 ? 280 : 360, L = 8, R = 64, T = 10, B = 24;
    const maxX = Math.max(...lines.map((l) => l.pts.length)) + 20;
    const all = lines.flatMap((l) => l.pts.map((p) => p[1]));
    const lo = Math.min(...all) / 1.15, hi = Math.max(...all) * 1.15;
    const X = (x) => L + x / maxX * (W - L - R), Y = (v) => T + (Math.log(hi) - Math.log(v)) / (Math.log(hi) - Math.log(lo)) * (H - T - B);
    const svg = sv('svg', { viewBox: `0 0 ${W} ${H}`, height: H });
    for (const t of logTicks(lo, hi)) { svg.append(sv('line', { class: 'grid', x1: L, x2: W - R, y1: Y(t), y2: Y(t) }), sv('text', { class: 'ax', x: W - R + 6, y: Y(t) + 3.5, text: +t.toPrecision(2) + 'x' })); }
    const dl = []; for (let x = 0; x <= maxX; x += maxX > 1200 ? 365 : 180) dl.push({ x: X(x), el: sv('text', { class: 'ax', x: X(x), y: H - 6, 'text-anchor': x ? 'middle' : 'start', text: x ? `day ${comma(x)}` : 'day 0' }) });
    thin(svg, dl, 74);
    svg.append(sv('line', { class: 'grid', x1: L, x2: W - R, y1: Y(1), y2: Y(1), stroke: 'rgba(255,255,255,.25)' }));
    for (const l of lines) {
      const step = Math.max(1, Math.floor(l.pts.length / W));
      let d = ''; for (let k = 0; k < l.pts.length; k += step) d += (d ? 'L' : 'M') + X(l.pts[k][0]).toFixed(1) + ',' + Y(l.pts[k][1]).toFixed(1);
      svg.append(sv('path', { class: 'line', d, stroke: l.c, 'stroke-width': l.now ? 2.4 : 1.5 }));
      const last = l.pts[l.pts.length - 1];
      svg.append(sv('text', { class: 'endlab', x: X(last[0]) + 5, y: Y(last[1]) + 3.5, fill: l.c, text: l.label }));
    }
    const cross = sv('line', { class: 'cross', y1: T, y2: H - B, visibility: 'hidden' }); svg.append(cross);
    svg.addEventListener('pointermove', (e) => {
      const r = svg.getBoundingClientRect(), x = (e.clientX - r.left) * W / r.width, dd = Math.round((x - L) / (W - L - R) * maxX);
      if (dd < 0 || dd > maxX) return;
      cross.setAttribute('x1', X(dd)); cross.setAttribute('x2', X(dd)); cross.setAttribute('visibility', 'visible');
      showTip(e.clientX, e.clientY, `Day ${comma(dd)} after the ${anchor}`, lines.filter((l) => l.pts[dd]).map((l) => ({ label: l.label, value: pct(l.pts[dd][1] - 1), c: l.c })));
    });
    svg.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); hideTip(); });
    chart.replaceChildren(svg);
    legend.replaceChildren(...lines.map((l) => h('span', {}, h('i', { style: { '--c': l.c } }), (anchor === 'top' ? 'Top of ' : anchor === 'bottom' ? 'Bottom of ' : 'Halving of ') + l.label)));
  };
  redraw.push(draw);
  return h('div', { class: 'sec', id: 'cycles' },
    h('h2', { text: 'Cycles lined up' }),
    h('p', { class: 'lede', text: 'Each cycle from the same starting point, as a multiple of the price on that day.' }),
    h('div', { class: 'box' }, h('div', { class: 'ctl' }, seg), chart, legend));
}

// ---- one reading through time -------------------------------------------------------------------------------------------------
function indicatorSection(D, redraw) {
  const IND = [['mvrv', 'Price / realized', (i) => D.series.mvrv[i]], ['z', 'MVRV Z-score', (i) => D.series.z[i]], ['puell', 'Puell multiple', (i) => D.series.puell[i]],
    ['mayer', 'Mayer multiple', (i) => D.series.mayer[i]], ['w200', 'Price / 200-week', (i) => (D.series.w200[i] ? D.series.p[i] / D.series.w200[i] : null)],
    ['power', 'Price / power law', (i) => D.series.p[i] / D.power(D.tAt(i))]];
  let pick = 'mvrv';
  const seg = h('div', { class: 'seg' }), chart = h('div', { class: 'chart' });
  const draw = () => {
    seg.replaceChildren(...IND.map(([k, l]) => h('button', { type: 'button', class: pick === k ? 'on' : '', text: l, onclick: () => { pick = k; draw(); } })));
    const [, label, f] = IND.find((x) => x[0] === pick);
    const logy = pick !== 'z';
    const i0 = D.iAt(ms('2012-01-01'));
    const W = Math.max(300, chart.clientWidth - 8), H = W < 600 ? 240 : 300, L = 8, R = 56, T = 10, B = 24;
    const vals = []; for (let i = i0; i < D.n; i++) { const v = f(i); if (v != null && (!logy || v > 0)) vals.push(v); }
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (logy) { lo /= 1.1; hi *= 1.1; } else { const p = (hi - lo) * 0.06; lo -= p; hi += p; }
    const tY = logy ? Math.log : (v) => v;
    const X = (i) => L + (i - i0) / (D.n - 1 - i0) * (W - L - R), Y = (v) => T + (tY(hi) - tY(v)) / (tY(hi) - tY(lo)) * (H - T - B);
    const svg = sv('svg', { viewBox: `0 0 ${W} ${H}`, height: H });
    for (const t of logy ? logTicks(lo, hi) : niceTicks(lo, hi)) svg.append(sv('line', { class: 'grid', x1: L, x2: W - R, y1: Y(t), y2: Y(t) }), sv('text', { class: 'ax', x: W - R + 6, y: Y(t) + 3.5, text: String(+t.toPrecision(3)) }));
    const iy = []; for (let y = 2013; y <= new Date(D.today).getUTCFullYear(); y += 2) iy.push({ x: X(D.iAt(ms(`${y}-01-01`))), el: sv('text', { class: 'ax', x: X(D.iAt(ms(`${y}-01-01`))), y: H - 6, 'text-anchor': 'middle', text: String(y) }) });
    thin(svg, iy, 42);
    if (logy || (lo < 1 && hi > 1)) svg.append(sv('line', { class: 'grid', x1: L, x2: W - R, y1: Y(logy ? 1 : 0), y2: Y(logy ? 1 : 0), stroke: 'rgba(255,255,255,.3)' }));
    const step = Math.max(1, Math.floor((D.n - i0) / (W * 1.2)));
    let d = ''; for (let i = i0; i < D.n; i += step) { const v = f(i); if (v != null && (!logy || v > 0)) d += (d ? 'L' : 'M') + X(i).toFixed(1) + ',' + Y(v).toFixed(1); }
    svg.append(sv('path', { class: 'line', d, stroke: 'var(--cb-price)' }));
    for (const c of D.cycles) {
      const vt = f(c.top_i); if (vt != null && c.top_i >= i0) svg.append(sv('circle', { class: 'mk top', cx: X(c.top_i), cy: Y(vt), r: 4.5 }));
      const vb = f(c.bottom_i); if (vb != null && c.bottom_set && c.bottom_i >= i0) svg.append(sv('circle', { class: 'mk bot', cx: X(c.bottom_i), cy: Y(vb), r: 4.5 }));
    }
    const vn = f(D.n - 1);
    if (vn != null) svg.append(sv('circle', { class: 'cdot', cx: X(D.n - 1), cy: Y(vn), r: 4.5, fill: 'var(--cb-accent-hi)' }), sv('text', { class: 'endlab', x: X(D.n - 1) + 6, y: Y(vn) - 6, fill: 'var(--cb-accent-hi)', text: vn.toFixed(2) }));
    const cross = sv('line', { class: 'cross', y1: T, y2: H - B, visibility: 'hidden' }); svg.append(cross);
    svg.addEventListener('pointermove', (e) => {
      const r = svg.getBoundingClientRect(), x = (e.clientX - r.left) * W / r.width, i = Math.round(i0 + (x - L) / (W - L - R) * (D.n - 1 - i0));
      if (i < i0 || i >= D.n) return;
      cross.setAttribute('x1', X(i)); cross.setAttribute('x2', X(i)); cross.setAttribute('visibility', 'visible');
      const v = f(i); showTip(e.clientX, e.clientY, day(iso(D.tAt(i))), [{ label, value: v == null ? 'n/a' : v.toFixed(2) }, { label: 'Price', value: usd(D.series.p[i]) }]);
    });
    svg.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); hideTip(); });
    chart.replaceChildren(svg);
  };
  redraw.push(draw);
  return h('div', { class: 'sec', id: 'readings' },
    h('h2', { text: 'One reading through time' }),
    h('p', { class: 'lede', text: 'Each reading since 2012 with the cycle tops and bottoms marked, and where it is today.' }),
    h('div', { class: 'box' }, h('div', { class: 'ctl' }, seg), chart,
      h('div', { class: 'legend' }, h('span', {}, h('i', { class: 'dot', style: { '--c': 'var(--cb-terminal)' } }), 'Cycle top'), h('span', {}, h('i', { class: 'dot', style: { '--c': 'var(--cb-balanced)' } }), 'Cycle bottom'), h('span', {}, h('i', { class: 'dot', style: { '--c': 'var(--cb-accent-hi)' } }), 'Today'))));
}

// ---- mining -----------------------------------------------------------------------------------------------------------------------
function miningSection(D, redraw) {
  const M = D.mining || {};
  const fact = (k, v, n) => h('div', { class: 'fact' }, h('div', { class: 'k', text: k }), h('div', { class: 'v num', text: v }), h('div', { class: 'n', text: n }));
  const eh = (x) => (x ? comma(x / 1e6) + ' EH/s' : 'n/a');
  const rt = M.retarget || {};
  const lag = M.lag, pr = M.predict;
  const facts = [
    fact('Hash rate, 30 days', eh(M.hash_now), M.hash_elasticity ? `Over four years each 1% on the price has come with ${M.hash_elasticity.four_years}% on the hash rate (${M.hash_elasticity.all}% over all history).` : ''),
    fact('Next difficulty change', rt.change != null ? pct(rt.change / 100, 1) : 'n/a', rt.retarget_at ? `Estimated at block ${comma(rt.retarget_height)}, about ${day(iso(rt.retarget_at * 1000))}. The last change was ${pct((rt.previous_change || 0) / 100, 1)}.` : ''),
    fact('Hash rate follows price', lag ? `${lag.lag} days` : 'n/a', lag && pr ? `A 90-day price move has lined up best with the hash rate's move ${lag.lag} days later (r = ${lag.r.toFixed(2)}). The price is ${pct(pr.price_90d)} over 90 days, which points to the hash rate ${pct(pr.hash_change)} by ${day(pr.by)}.` : ''),
    fact('Hash price', M.hashprice && M.hashprice.now ? `${USD}${M.hashprice.now.toFixed(1)}` : 'n/a', M.hashprice ? `A day of new coins per petahash. Its median over four years is ${USD}${(M.hashprice.median4 || 0).toFixed(1)}; the low was ${USD}${(M.hashprice.low4 || 0).toFixed(1)}.` : ''),
    fact('Hash ribbon', M.ribbon && M.ribbon.capitulating ? 'Miners capitulating' : 'Clear', M.ribbon ? (M.ribbon.capitulating ? `The 30-day hash rate has been under the 60-day since ${day(M.ribbon.since)}. Crossing back up has come near past bottoms.` : `The 30-day hash rate is above the 60-day. The last capitulation ran ${day((M.ribbon.recent.at(-1) || [])[0])} to ${day((M.ribbon.recent.at(-1) || [])[1])}.`) : ''),
    fact('Price the network supports', M.diff_value ? usd3(M.diff_value) : 'n/a', M.diff_value ? `Price fitted to difficulty since 2010 (price grows with difficulty^${(M.diff_exponent || 0).toFixed(2)}); fitted to hash rate, ${usd3(M.hash_value)}. Difficulty from ${M.diff_source === 'node' ? NODE : 'the hash rate'}.` : ''),
  ];
  const chart = h('div', { class: 'chart' });
  const draw = () => {
    const S = D.series, W = Math.max(300, chart.clientWidth - 8), H = W < 600 ? 260 : 320, L = 8, R = 64, T = 10, B = 30;
    const pts = []; for (let i = D.iAt(ms('2012-01-01')); i < D.n; i += 7) if (S.hash[i] && S.p[i]) pts.push([S.hash[i], S.p[i], i]);
    const now = [S.hash[D.n - 1], S.p[D.n - 1]];
    const xl = Math.min(...pts.map((p) => p[0])) / 1.3, xh = Math.max(...pts.map((p) => p[0])) * 1.3, yl = Math.min(...pts.map((p) => p[1])) / 1.3, yh = Math.max(...pts.map((p) => p[1])) * 1.3;
    const X = (v) => L + Math.log(v / xl) / Math.log(xh / xl) * (W - L - R), Y = (v) => T + Math.log(yh / v) / Math.log(yh / yl) * (H - T - B);
    const svg = sv('svg', { viewBox: `0 0 ${W} ${H}`, height: H });
    for (const t of logTicks(yl, yh)) svg.append(sv('line', { class: 'grid', x1: L, x2: W - R, y1: Y(t), y2: Y(t) }), sv('text', { class: 'ax', x: W - R + 6, y: Y(t) + 3.5, text: usdk(t) }));
    const xt = []; for (const t of logTicks(xl, xh)) xt.push({ x: X(t), el: sv('text', { class: 'ax', x: X(t), y: H - 12, 'text-anchor': 'middle', text: t >= 1e9 ? +(t / 1e9).toPrecision(2) + ' ZH' : t >= 1e6 ? +(t / 1e6).toPrecision(2) + ' EH' : t >= 1e3 ? +(t / 1e3).toPrecision(2) + ' PH' : t + ' TH' }) });
    thin(svg, xt, 52);
    svg.append(sv('text', { class: 'ax', x: (W - R) / 2, y: H, 'text-anchor': 'middle', text: 'hash rate (log)' }));
    const f = fit(pts.map((p) => Math.log10(p[0])), pts.map((p) => Math.log10(p[1])));
    for (const p of pts) svg.append(sv('circle', { class: 'sc', cx: X(p[0]), cy: Y(p[1]), r: 2.2 }));
    if (f) svg.append(sv('path', { class: 'reg', d: `M${X(xl)},${Y(10 ** (f.a + f.b * Math.log10(xl)))}L${X(xh)},${Y(10 ** (f.a + f.b * Math.log10(xh)))}` }));
    svg.append(sv('circle', { class: 'sc now', cx: X(now[0]), cy: Y(now[1]), r: 5.5 }), sv('text', { class: 'endlab', x: X(now[0]) - 8, y: Y(now[1]) - 9, 'text-anchor': 'end', fill: 'var(--cb-accent-hi)', text: 'today' }));
    svg.addEventListener('pointermove', (e) => {
      const r = svg.getBoundingClientRect(), x = (e.clientX - r.left) * W / r.width, y = (e.clientY - r.top) * H / r.height;
      let best = null, bd = 144; for (const p of pts) { const dd = (X(p[0]) - x) ** 2 + (Y(p[1]) - y) ** 2; if (dd < bd) { bd = dd; best = p; } }
      if (!best) { hideTip(); return; }
      showTip(e.clientX, e.clientY, day(iso(D.tAt(best[2]))), [{ label: 'Hash rate', value: eh(best[0]) }, { label: 'Price', value: usd(best[1]) }]);
    });
    svg.addEventListener('pointerleave', hideTip);
    chart.replaceChildren(svg);
  };
  redraw.push(draw);
  return h('div', { class: 'sec', id: 'mining' },
    h('h2', { text: 'Mining' }),
    h('p', { class: 'lede', text: 'How hash rate and difficulty scale with the price, and what each says about the other. ' + (M.diff_source === 'node' ? `The difficulty comes from ${NODE} at every retarget since 2009.` : 'The difficulty is worked out from the hash rate.') }),
    h('div', { class: 'box' }, h('div', { class: 'facts' }, facts)),
    h('div', { class: 'box' }, h('div', { class: 'hd' }, h('h3', { text: 'Price against hash rate, weekly since 2012' })), chart,
      h('div', { class: 'legend' }, h('span', {}, h('i', { class: 'dot', style: { '--c': 'var(--cb-body)' } }), 'A week'), h('span', {}, h('i', { style: { '--c': 'var(--cb-accent)' } }), 'Fit (log against log)'))));
}

// ---- treasury companies -----------------------------------------------------------------------------------------------------------
const CUR = { USD: '$', JPY: '¥', GBP: '£', GBp: '', EUR: '€', CAD: 'C$', HKD: 'HK$' };
function money(v, cur) {
  if (v == null) return 'n/a';
  const dp = v < 10 ? 2 : v < 1000 ? 2 : 0;
  if (cur === 'GBp') return comma(v, dp) + 'p';
  return (cur === 'USD' ? USD : CUR[cur] != null ? CUR[cur] : cur + ' ') + comma(v, dp);
}
function treasurySection(D, opts) {
  const T = D.treasury || {}, cos = T.companies || [];
  if (!cos.length) return null;
  const btc = T.btc;
  const lv = T.levels || {};
  const presets = [['Crowd bottom', lv.bottom], ['Realized price', lv.realized], ['Now', lv.now], ['Crowd fair value', lv.fair], ['Crowd top', lv.top]].filter((p) => p[1]);
  const LO = 20000, HI = 1000000;
  let X = lv.bottom || btc;
  const xv = h('span', { class: 'xv num' }), xn = h('span', { class: 'dim' });
  const range = h('input', { type: 'range', min: 0, max: 1000, step: 1, 'aria-label': 'Bitcoin price' });
  const pre = h('div', { class: 'presets' });
  const body = h('tbody');
  const mine = opts.mine || {};
  const paint = () => {
    range.value = Math.round(Math.log(X / LO) / Math.log(HI / LO) * 1000);
    xv.textContent = usd3(X);
    xn.textContent = `${under(X / btc - 1)} today's ${usd(btc)}`;
    pre.replaceChildren(...presets.map(([l, v]) => h('button', { type: 'button', class: Math.abs(v - X) / v < 0.002 ? 'on' : '', onclick: () => { X = v; paint(); } }, l, h('b', { text: usd3(v) }))));
    const ratio = X / btc;
    body.replaceChildren(...cos.map((c) => {
      const atB = c.beta != null ? c.price * Math.pow(ratio, c.beta) : null, atP = c.btc_ps != null && c.fx ? c.btc_ps * X * c.fx : null;
      const held = mine[c.symbol];
      return h('tr', {},
        h('td', {}, h('span', { class: 'nm', text: c.name }), ' ', h('span', { class: 'fam', text: c.symbol }), held ? h('span', { class: 'how', text: `You hold ${comma(held.qty, held.qty < 10 ? 2 : 0)}, ${usd(held.value)} now: ${usd(atB != null ? held.value * atB / c.price : held.value * ratio)} at ${usd3(X)}` }) : null),
        h('td', { class: 'r num hide-s', text: comma(c.btc) }),
        h('td', { class: 'r num hide-s', text: c.mnav != null ? c.mnav.toFixed(2) + 'x' : 'n/a' }),
        h('td', { class: 'r num', text: money(c.price, c.currency) }),
        h('td', { class: 'r num hide-s', text: c.beta != null ? c.beta.toFixed(2) : 'n/a' }),
        h('td', { class: 'r' }, h('div', { class: 'num', text: atB != null ? money(atB, c.currency) : 'n/a' }), atB != null ? h('div', { class: 'miss ' + (atB >= c.price ? 'up' : 'down'), text: pct(atB / c.price - 1) }) : null),
        h('td', { class: 'r hide-s' }, h('div', { class: 'num', text: money(atP, c.currency) }), atP != null ? h('div', { class: 'miss dim', text: pct(atP / c.price - 1) + ' vs price' }) : null));
    }));
  };
  range.addEventListener('input', () => { X = LO * Math.pow(HI / LO, range.value / 1000); paint(); });
  paint();
  return h('div', { class: 'sec', id: 'treasuries' },
    h('h2', { text: 'Treasury companies at any Bitcoin price' }),
    h('p', { class: 'lede', text: 'The largest holders whose Bitcoin is at least a third of their market value, and where each stock would be at the price you pick, from how much it has moved with Bitcoin over the last year (its beta on weekly moves). Beside it, the Bitcoin behind each share at that price.' }),
    h('div', { class: 'box' },
      h('div', { class: 'slider' }, h('div', { class: 'row' }, h('span', { class: 'k', text: 'Bitcoin at' }), xv, xn), range, pre),
      h('div', { class: 'tw' }, h('table', { class: 't' },
        h('thead', {}, h('tr', {}, h('th', { text: 'Company' }), h('th', { class: 'r hide-s', text: 'Bitcoin held' }), h('th', { class: 'r hide-s', text: 'mNAV' }),
          h('th', { class: 'r', text: 'Price now' }), h('th', { class: 'r hide-s', text: 'Beta' }), h('th', { class: 'r', text: 'On its beta' }), h('th', { class: 'r hide-s', text: 'Its Bitcoin per share' }))),
        body)),
      h('div', { class: 'cnote', text: 'mNAV is the market cap over the value of the Bitcoin held. Both it and the Bitcoin per share leave out debt and preferred stock. Holdings from CoinGecko, prices from Yahoo.' })));
}

// ---- method -------------------------------------------------------------------------------------------------------------------
function methodSection(D) {
  const a = (href, text) => h('a', { href, rel: 'noopener', target: '_blank', text });
  return h('div', { class: 'sec', id: 'method' },
    h('h2', { text: 'How it works' }),
    h('div', { class: 'box' }, h('div', { class: 'method' },
      h('p', {}, 'A cycle top is the highest daily close in the two years after a halving; its bottom is the lowest close between that top and the next halving. Rules read the last three cycles. When a reading moved the same way at every past bottom or top, a take follows that drift (the last reading plus half its last step); otherwise it uses the median.'),
      h('p', {}, 'Replays use only what was known on the day: a take on the bottom is replayed on the day of each past bottom, a take on the bottom date on the day that cycle\'s top was clear, and a take on the next top on the day the bottom before it was clear. A take\'s weight is 1 over (0.05 plus its typical miss), and untested takes get the median weight.'),
      h('p', {}, 'Realized price is market cap over MVRV over supply. Transferred price is the sum of coin days destroyed times the price, over the days since July 18, 2010 times the supply; terminal price is 21 times that, balanced price is realized minus transferred, and CVDD is the same sum over the days times 6 million. The Rainbow chart is Blockchaincenter\'s formula.'),
      h('p', {}, 'Data: ', a('https://coinmetrics.io/community-network-data/', 'CoinMetrics community'), ' (price, market cap, MVRV, supply, issuance, hash rate, active addresses), coin days destroyed from ', a('https://chainexposed.com/BDD.html', 'ChainExposed'), ' and ', a('https://bitcoin-data.com', 'bitcoin-data.com'), ', difficulty and block height from ' + (D.mining && D.mining.diff_source === 'node' ? NODE : 'mempool.space') + ', the spot price from Coinbase, treasury holdings from CoinGecko and stock prices from Yahoo.'),
      h('p', { class: 'dim' }, 'Not financial advice. Past cycles are three data points, and nothing here promises the next one repeats them.'))));
}
