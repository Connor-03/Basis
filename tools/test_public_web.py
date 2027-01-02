"""Offline checks of the pages and their requests. Run with the public test suite."""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'Node is optional')
class WebPages(unittest.TestCase):
    def run_node(self, *args, script=None):
        env = os.environ.copy()
        env.setdefault('OPENSSL_CONF', os.devnull)
        result = subprocess.run([NODE, *args], input=script, cwd=ROOT, text=True, encoding='utf-8',
                                env=env, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_syntax(self):
        for path in sorted((ROOT / 'web').rglob('*.js')):
            with self.subTest(name=path.name):
                if path.name == 'whatsnew.js':
                    self.run_node('--input-type=module', '--check', script=path.read_text(encoding='utf-8'))
                else:
                    self.run_node('--check', str(path))

    def page(self, checks):
        app = (ROOT / 'web/app.js').read_text(encoding='utf-8')
        start, marker, _ = app.rpartition('  render();')
        self.assertTrue(marker)
        upgrade = (ROOT / 'web/upgrade.js').read_text(encoding='utf-8')
        self.run_node('-', script=DOM + upgrade + start + '(async () => {\n' + SETUP + checks +
                      '\n})().catch(e => { console.error(e); process.exitCode = 1; });\n})();\n')

    def test_saved_pages(self):
        self.run_node('-', script=r'''
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync('web/sw.js', 'utf8');
const handlers = {}, gone = [];
let online = true, incomplete = true, ready = false, saved;
const self = { location: new URL('http://localhost'), clients: {claim() {}},
  skipWaiting() { ready = true; }, addEventListener(k, f) { handlers[k] = f; } };
class Request { constructor(url, opts) { this.url = url; this.cache = opts.cache; } }
const Response = { error: () => 'missing' };
const fetch = async () => { if (online) return 'new'; throw Error('offline'); };
const caches = { keys: async () => ['basis-v1', 'other'], delete: k => gone.push(k),
  open: async () => ({
    async addAll(requests) {
      if (incomplete) throw Error('missing file');
      assert.ok(requests.every(r => r.cache === 'no-store'));
      saved = new Set(requests.map(r => r.url));
    },
    match: async p => saved.has(p) ? p : null
  })
};
eval(source);
const invoke = (k, request) => {
  let reply;
  handlers[k]({ request, waitUntil(p) { reply = p; }, respondWith(p) { reply = p; } });
  return reply;
};
const get = (path, mode = 'cors', method = 'GET') =>
  invoke('fetch', {url: new URL(path, self.location).href, mode, method});
(async () => {
  await assert.rejects(invoke('install'));
  assert.equal(ready, false);
  incomplete = false;
  await invoke('install');
  assert.ok(ready && saved.has('/static/menu.js') && saved.has('/static/app.js'));
  await invoke('activate');
  assert.deepEqual(gone, ['basis-v1']);
  assert.equal(await get('/static/app.js'), 'new');
  online = false;
  assert.equal(await get('/static/app.js?v=3'), '/static/app.js');
  assert.equal(await get('/positions', 'navigate'), '/');
  assert.equal(await get('/missing.js'), 'missing');
  assert.equal(await get('/'), 'missing');
  assert.equal(get('/api/model'), undefined);
  assert.equal(get('/static/app.js', 'cors', 'POST'), undefined);
  assert.equal(get('https://elsewhere.invalid/'), undefined);
})().catch(e => { console.error(e); process.exitCode = 1; });
''')

    def test_price_refresh(self):
        self.page(r'''
const o = {status:'open', account_id:11, qty:1, mark:7, quoted:true, pnl:200, underlying:'ABC',
           stale:true, quote_at:Date.parse('2026-12-24T16:45:00Z') / 1000};
const m = {...model, options:{open:[o]}};
options(root, m);
assert.match(root.textContent, /Old quote, Dec 24.*11:45.*ET/);
assert.doesNotMatch(root.textContent, /\$200/);
const changed = [];
replaceFigure = (_, el) => { changed.push(el.textContent); return el; };
root.updateQuotes({...m, options:{open:[{...o, stale:false}]}});
assert.equal(changed.length, 2);
assert.ok(changed.every(t => t.includes('$200') && !t.includes('Old quote')));
assert.equal(portfolioKey(m), portfolioKey({...m, options:{open:[{...o, stale:false}]}}));
assert.notEqual(portfolioKey(m), portfolioKey({...m, options:{open:[{...o, qty:2}]}}));
''')

    def test_failed_refresh(self):
        self.page(r'''
const sync = {session:'regular', quotes:new Date().toISOString(), quotes_failed:true};
assert.equal(priceFeed({...model, sync, estimate:{kind:'partial'}}).text, 'Prices delayed');
assert.equal(priceFeed({...model, sync:{...sync, quotes_failed:false}}).live, true);
assert.match(actTable([{missing_fx:'EURUSD=X'}]).textContent, /No exchange rate/);
''')

    def test_chat_notice(self):
        self.page(r'''
for (const [key, company] of [['claude', 'Anthropic'], ['codex', 'OpenAI'], ['agy', 'Google'], ['grok', 'xAI']]) {
  const notice = chatNotice(key);
  assert.match(notice, new RegExp(company + '.*message.*attachment names and contents'));
  assert.match(notice, /program files.*tool results/);
  assert.match(notice, new RegExp('nothing to ' + company + ' otherwise'));
}
assert.match(chatNotice('agy'), /people may review/);
''')

    def test_account_choices_and_posts(self):
        self.page(r'''
await settings(root, model);
assert.match(root.textContent, /Same \(#22\)/);
const holds = cardWith(root, 'Holdings the history does not show');
const pick = find(holds, 'select');
assert.equal(pick.value, '');
await click(holds, 'Add a holding');
await click(holds, 'Match a share count');
assert.equal(calls.length, 1);
assert.equal(messages.length, 2);
pick.value = '22';
answers = ['abc', '12', '800', 'abc', '13'];
responses['/api/opening'] = {};
responses['/api/reconcile'] = {changed: []};
await click(holds, 'Add a holding');
await click(holds, 'Match a share count');
assert.deepEqual(calls.filter(([p]) => ['/api/opening', '/api/reconcile'].includes(p)), [
  ['/api/opening', {account_id: 22, symbol: 'ABC', qty: '12', cost: '800'}],
  ['/api/reconcile', {account_id: 22, symbol: 'ABC', qty: '13', source: 'your count'}]
]);
const rates = cardWith(root, 'Margin rates per stock');
const selector = find(rates, 'select'), entered = find(rates, 'input'), paste = find(rates, 'textarea');
assert.equal(selector.value, '');
assert.ok(entered.disabled && paste.disabled);
selector.value = '11';
selector.fire('change');
assert.equal(entered.value, 'AAA=35');
paste.value = 'unsaved';
selector.value = '22';
selector.fire('change');
assert.equal(entered.value, 'AAA=50, BBB=10');
assert.equal(paste.value, '');
responses['/api/maintenance'] = {};
entered.value = 'AAA=101';
await click(rates, 'Save');
entered.value = 'AAA=25';
await click(rates, 'Save');
paste.value = 'CCC\n4 shares\n35%\nTotal maintenance requirement $450';
await click(rates, 'Read the table');
assert.deepEqual(calls.filter(([p]) => p === '/api/maintenance').map(c => c[1]), [
  {account_id: 22, rates: {AAA: 25, BBB: ''}},
  {account_id: 22, rates: {CCC: 35}, requirement: 450}
]);
const linked = h('div');
responses['/api/snaptrade'] = {has_keys: true, linked: [], diffs: accts.map(a => ({account_id: a.id, account: a.name, symbol: 'ABC'}))};
responses['/api/snaptrade/match'] = {};
await snapCard(linked, responses['/api/setup']);
await linked.querySelectorAll('button').filter(c => c.textContent === 'Match')[1].fire('click');
await click(linked, 'Match all');
assert.deepEqual(calls.filter(([p]) => p === '/api/snaptrade/match').map(c => c[1]), [{account_id: 22, symbol: 'ABC'}, {}]);

const upload = cardWith(root, 'Upload a statement');
const account = find(upload, 'select');
const input = find(upload, 'input');
input.files = [{name:'test.csv', arrayBuffer: async () => {account.value = '11'; return null;}}];
assert.equal(account.value, '');
await input.fire('change');
assert.ok(!calls.some(([p]) => p.startsWith('/api/import')));
account.value = '22';
responses['/api/import?account=22'] = {added: 1, skipped: 0, unknown_codes: []};
await input.fire('change');
assert.ok(calls.some(([p]) => p === '/api/import?account=22'));
''')

    def test_debt_and_account_types(self):
        self.page(r'''
await settings(root, model);
await click(root, 'Add an account');
const kind = find(sheet, 'select');
assert.equal(find(kind, 'option', '401(k)').value, '401k');
assert.equal(find(kind, 'option', 'HSA').value, 'hsa');
responses['/api/manual'] = {};
await click(root, 'Add an asset or debt');
find(sheet, 'select').value = 'debt';
const [name, symbol, amount, cost] = sheet.querySelectorAll('input');
name.value = 'Car';
amount.value = '876';
cost.value = '800';
await click(sheet, 'Save');
const debt = calls.find(([p]) => p === '/api/manual')[1];
assert.equal(debt.liability, true);
assert.equal(debt.value, '876');
responses['/api/setup'].manual = [{id: 42, ...debt}];
fill(root);
await settings(root, model);
await click(cardWith(root, 'Other assets and debts'), 'Edit');
assert.equal(find(sheet, 'select').value, 'debt');
find(sheet, 'select').value = 'asset';
await click(sheet, 'Save');
assert.deepEqual(calls.filter(([p]) => p === '/api/manual').at(-1)[1], {...debt, id: 42, liability: false});
''')

    def test_loans_dividends_and_quotes(self):
        self.page(r'''
assert.match(heroCard(model).textContent, /Margin loan-\$300.*\$2 a month across all loans/);
assert.match(marginCard(model).textContent, /Same \(#22\).*smallest buffer.*-\$7/);
assert.equal(smallestBuffer({ margin: [{ excess: null }, { excess: 0 }] }).excess, 0);
assert.equal(marginAccount(model, {account: 'Same'}), undefined);
assert.equal(marginAccount(model, {account_id: 22, account: 'Old name'}), accts[1]);
const inc = {received_rows: [], by_symbol: {}, received_30d: 76, received_ytd: 2200,
  next30: 888, next30_count: 63, upcoming: [{pay: '2026-11-20', symbol: 'PAST'}, {pay: '2026-11-27', symbol: 'ABC', amount: 4}]};
model.income = inc;
assert.match(receivedCard(model).textContent, /\$76\.00.*\$2,200/);
income(root, model);
assert.match(root.textContent, /Next 30 days\$888.*63 payments.*ABC/);
assert.ok(!root.textContent.includes('PAST'));
const open = [{status: 'open', account_id: 22, quoted: true, pnl: -12, mark: 0, qty: -1},
  {status: 'open', account_id: 11, quoted: true, pnl: 105, mark: null, qty: 7},
  {status: 'open', account_id: 11, quoted: false, pnl: 555, mark: 1, qty: 2}];
options(root, {...model, options: {open}});
assert.match(root.textContent, /Open contracts-\$121 position priced, 2 without quotes/);
assert.match(root.textContent, /Same \(#22\)/);
fill(root);
options(root, {...model, options: {open: open.slice(1)}});
assert.match(root.textContent, /No quotes0 positions priced, 2 without quotes/);

assert.match(heroCard({...model, loan: 845}).textContent, /Margin loan-\$845/);
assert.equal(saleAccounts({account_ids: [11,22], accounts:['Same']}), 'Same (#11) and Same (#22)');
const paths = [];
sparkline = vals => { paths.push(vals); return h('span'); };
accountsCard({...model, accounts: accts.map((a,i) => ({...a, equity: 2 - i})),
  history: {accounts: [{account_id:22, value:[25]}, {account_id:11, value:[60]}]}});
assert.deepEqual(paths, [[60],[25]]);
''')

    def test_hidden_amounts(self):
        self.page(r'''
CENSOR = true;
assert.equal(maskAmounts('Sold 2 of 5 contracts, 1,432.50 shares for $9,870.40.'),
  `Sold ${HID} contracts, ${HID} shares for $${HID}.`);
assert.ok(maskAmounts(price(381.20)).includes('381.20'));
const text = {nodeValue: '415 shares'};
scrubNode(text);
assert.equal(text.nodeValue, `${HID} shares`);
text.nodeValue = '2 lots worth $823';
scrubNode(text);
assert.equal(text.nodeValue, `${HID} lots worth $${HID}`);
assert.ok(!actTable([{desc:'987654', qty: 888, amount: 543}]).textContent.match(/987654|888|543/));
assert.ok(!alertKinds({margin_threshold: 987654}).querySelectorAll('input').some(c => c.value === '987654'));
assert.ok(!taxSettingsCard({}, 2026).querySelectorAll('input').length);
assert.match(moveForm({}, {}).textContent, /Show amounts/);
model.sells_options = true;
responses['/api/setup'].option_rules.symbols = {AAA: {max_contracts: 87}};
await settings(root, model);
assert.ok(!root.querySelectorAll('textarea').some(c => c.value.includes('87')));
await click(root, 'Add an asset or debt');
assert.match(messages.pop(), /Show amounts/);
const o = {qty: -345, status: 'open', cost: 987, quoted: true, mark: 1, pnl: 876};
options(root, {...model, sells_options: false, options: {open:[o]}});
assert.doesNotMatch(root.textContent, /345|987|876/);
const ladder = btcCalls({calls: [{symbol:'ABC', expiry:'2026-11-27', contracts: 123, account_id: 22, chain: [],
  basis_floor: 965, picks: [{n: 123, delta: .2, strike: 900, premium: 55}]}]});
assert.doesNotMatch(ladder.textContent, /123|965/);
assert.match(ladder.textContent, /900/);
''')

    def test_edit_and_session_change(self):
        self.page(r'''
await load();
let finishMenu;
responses['/api/options'] = new Promise(resolve => { finishMenu = resolve; });
const oldMenu = getMenu();
assert.equal(getMenu(), oldMenu);
ST.advice = ST.peek = ST.stackPts = ST.btc = ST.moves = ST.intra = {};
await load(true);
for (const key of ['menu', 'menuP', 'advice', 'peek', 'stackPts', 'btc', 'moves', 'intra']) assert.equal(ST[key], null);
responses['/api/options?refresh=1'] = {version: 2};
await getMenu();
finishMenu({version: 1});
await oldMenu;
assert.equal(ST.menu.version, 2);
const gen = ST.portfolioGen;
responses['/api/model'] = {...model, net_worth: 998, as_of: 'later'};
await load();
assert.equal(ST.portfolioGen, gen);
ST.page = 'options';
sheet.hidden = true;
let renders = 0;
render = () => {renders++;};
responses['/api/model'] = {...model, sync: {session: 'post'}};
await refreshView(false);
assert.equal(ST.portfolioGen, gen + 1);
assert.equal(ST.menu, null);
assert.equal(renders, 1);
await getMenu();
ST.menuUntil = Date.now() - 1;
assert.equal(currentMenu(), null);
let release;
responses['/api/model'] = new Promise(resolve => {release = resolve;});
const past = load();
const edited = {...model, positions: [{symbol: 'XYZ', qty: 10}]};
responses['/api/model?force=1'] = edited;
await load(true);
release(model);
await past;
assert.equal(ST.model, edited);

ST.page = 'tax';
const query = document.querySelector;
document.querySelector = s => s === '.taxform[data-dirty]' ? root : query(s);
const before = renders;
responses['/api/model'] = model;
await refreshView(true);
assert.equal(renders, before);
''')

    def test_missing_prices(self):
        self.page(r'''
const dates = ['2026-01-28','2026-01-29','2026-01-30','2026-02-02','2026-02-03'];
const VOO = {px:[100, 200, 200, 300, 300], missing:[dates[2]]};
const history = {dates, value:[100,100,100,100,100], flow:[0,0,0,0,0]};
const m = {history, today:dates.at(-1), performance:{index:[1,1,1,1,1], bench:{VOO, M2:{px:[1,1,1,1,1]}}}};
let series;
lineChart = (_, cfg) => { series = Object.fromEntries(cfg.series.map(s => [s.name, s.values])); };
requestAnimationFrame = f => f();
ST.adviceMix = {btc:0, qqqm:0, voo:50, cash:50, range:'All'};
const explore = () => adviceExplore({dates, btc_px: [10,11,null,14,15]}, m);
explore();
assert.deepEqual(series['All in VOO'], [100,200,null,300,300]);
// Jan 30 has no quote. The mix still holds half a share on Feb 2.
assert.deepEqual(series['The mix'], [100,150,null,200,200]);
history.flow[2] = 40;
assert.match(explore().textContent, /Incomplete/);
assert.ok(!series['The mix'] && !series['All in VOO']);
assert.ok(series['An M2 fund (Hypothetical)']);
ST.adviceMix.voo = 0;
ST.adviceMix.cash = 100;
explore();
assert.equal(series['The mix'].at(-1), 140);
ST.adviceMix.cash = 0;
ST.adviceMix.btc = 100;
explore();
assert.ok(!series['The mix']);
VOO.missing = [dates.at(-1)];
explore();
assert.ok(!series['All in VOO']);
assert.equal(adviceExplore({dates:dates.slice(1)}, m), null);
''')

    def test_tax_and_margin(self):
        self.page(r'''
for (const short of [0, 420]) {
  const t = taxSafeText({safe_harbor:{required: 700, short, under_1000: true}});
  assert.match(t, /due dates.*earlier period/);
  assert.doesNotMatch(t, /no underpayment penalty/);
}
const plan = taxPlanCard({plan:{moves:[{key:'estimate', amount:75, kind:'now', by:'2027-01-15',
  do:'old promise'}]}, unrealized:{st:0,lt:0}});
assert.match(plan.textContent, /January payment may leave a penalty/);
assert.doesNotMatch(plan.textContent, /old promise/);
risk(root, model);
const forms = root.querySelectorAll('button').filter(c => c.textContent === 'Save');
assert.equal(forms.length, 2);
responses['/api/margin-rate'] = {};
await forms[1].fire('click');
assert.equal(calls.find(([p]) => p === '/api/margin-rate')[1].account_id, 22);
CENSOR = true;
fill(root);
risk(root, model);
assert.equal(root.querySelectorAll('input').length, 0);
''')


DOM = r'''
const assert = require('node:assert/strict');

// Only the DOM operations used by the cards below. No real timers or network.
class Element {
  constructor(tag) {
    this.tag = tag;
    this.nodeType = 1;
    this.children = [];
    this.events = {};
    this.style = {};
    this.dataset = {};
    this.validity = { valid: true };
    this.classList = { toggle() {}, add() {}, remove() {} };
    this.isConnected = true;
    this.value = '';
  }
  setAttribute(k, v) {
    this[k] = ['checked', 'selected', 'disabled', 'hidden'].includes(k) ? true : String(v);
  }
  addEventListener(k, f) { this.events[k] = f; }
  fire(k) { return this.events[k]({ target: this, currentTarget: this }); }
  focus() {}
  append(...children) {
    for (const c of children) {
      if (this.tag === 'select' && (!this.children.length || c.selected)) this.value = c.value;
      this.children.push(c);
    }
  }
  replaceChildren(...kids) { this.children = []; this.append(...kids); }
  set textContent(v) { this.replaceChildren(String(v)); }
  get textContent() { return this.children.map(c => c.textContent ?? c).join(''); }
  get firstChild() { return this.children[0]; }
  get lastChild() { return this.children.at(-1); }
  all() { return [this, ...this.children.flatMap(c => c instanceof Element ? c.all() : [])]; }
  querySelectorAll(sel) { return this.all().filter(c => c.tag === sel || '.' + c.className === sel); }
  querySelector(sel) { return this.querySelectorAll(sel)[0]; }
}
const window = new Element(), document = new Element(), navigator = {}, history = {};
const location = { hostname: 'localhost', search: '?view=data' };
const MutationObserver = class { observe() {} };
const localStorage = { getItem() {}, setItem() {} };
document.body = new Element('body');
document.createElement = t => new Element(t);
document.createElementNS = (_, t) => new Element(t);
document.createTextNode = s => s;
document.getElementById = document.querySelector = () => new Element();
const setInterval = () => {}, setTimeout = () => {};
let requestAnimationFrame = () => {};
let answers = [], messages = [], calls = [], responses = {};
const prompt = () => answers.shift(), alert = s => messages.push(s);
const fetch = async (path, opts) => {
  const body = opts.body ? JSON.parse(opts.body) : undefined;
  calls.push([path, body]);
  assert.ok(path in responses, path);
  const result = await responses[path];
  return { ok: true, json: async () => result };
};
const find = (node, tag, text) => {
  const found = node.querySelectorAll(tag).find(e => text == null || e.textContent === text);
  assert.ok(found, `Missing ${tag} ${text}`);
  return found;
};
const click = (node, title) => find(node, 'button', title).fire('click');
const cardWith = (node, title) => node.querySelectorAll('.card').find(c => c.textContent.startsWith(title));
'''

SETUP = r'''
// Use the app's views and event handlers. Stop before the initial navigation.
render = () => {};
const accts = [11, 22].map(id => ({ id, name: 'Same', margin: 1, kind: 'taxable', is_margin: true }));
const model = { today: '2026-11-27', accounts: accts, positions: [], income: {}, costs: {margin_interest_by_month: []}, sync: { session: 'regular' },
  margin_on: true, margin: accts.map((a, i) => ({ account_id: a.id, account: a.name, debt: 100 * (1 + i),
    rate: .06, interest_year: -6 * (1 + i), excess: i ? -7 : 123, requirement: 50, rows: [], stress: [] })) };
ST.model = model;
responses['/api/model?force=1'] = responses['/api/model'] = model;
responses['/api/setup'] = { accounts: accts, opening: [], imports: [], manual: [],
  maintenance_by_account: {11: {AAA: 35}, 22: {AAA: 50, BBB: 10}}, option_rules: {symbols: {}} };
const root = h('div');
destination = key => ({ label: key, href: '/' + key, svg: h('svg') });
'''
