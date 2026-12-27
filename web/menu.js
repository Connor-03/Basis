'use strict';
// The side menu: one entry a subject, always there. The pages that belong together are the tabs across the top.
// On a phone the four used most stay at the bottom, and Menu slides the whole list in from the left.
window.basisMenu = (K) => {
  const { h, fill, $ } = K;
  // [name, the page whose icon it carries, its pages: [key, tab name, other pages that count as this one]]
  const MENU = [
    ['Home', 'home', [['home', 'Overview'], ['week', 'This Week']]],
    ['Portfolio', 'positions', [['positions', 'Holdings'], ['activity', 'Activity'], ['assets', 'Assets']]],
    ['Options & Income', 'options', [['options', 'Options'], ['income', 'Income']]],
    ['Bitcoin', 'bitcoin', [['bitcoin', 'Bitcoin']]],
    null,
    ['Market', 'market', [['market', 'Market'], ['briefing', 'Briefing'], ['doom', 'Doom'], ['euphoria', 'Euphoria']]],
    ['Stocks', 'finder', [['finder', 'Find Stocks'], ['stock', 'Analyze a Stock']]],
    ['Advising', 'advice', [['advice', 'Advising']]],
    null,
    ['Margin', 'risk', [['risk', 'Margin']]],
    ['Taxes', 'tax', [['tax', 'Taxes']]],
    null,
    ['Settings', 'settings', [['settings', 'Settings', 'layout', 'accounts', 'import'], ['customize', 'Customize']]],
  ];
  const BAR = ['Home', 'Portfolio', 'Options & Income', 'Market'], SHORT = { 'Options & Income': 'Options' };
  const side = $('#side'), tabs = $('#tabs'), bar = $('#tabbar'), shade = $('#sideShade');
  const isKey = ([key, , ...also], cur) => key === cur || also.includes(cur);
  // a page the owner is on always shows, even when its switch is off
  const pages = (g, m, cur) => {
    const on = g[2].filter((p) => K.inMenu(p[0], m));
    return on.some((p) => isKey(p, cur)) ? on : g[2].filter((p) => on.includes(p) || isKey(p, cur));
  };
  const close = () => { document.body.classList.remove('menu-open'); shade.hidden = true; $('#menuBtn')?.setAttribute('aria-expanded', 'false'); };
  const open = () => {
    document.body.classList.add('menu-open'); shade.hidden = false; $('#menuBtn')?.setAttribute('aria-expanded', 'true');
    side.querySelector('a.on, a')?.focus({ preventScroll: true });
  };
  shade.addEventListener('click', close);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && document.body.classList.contains('menu-open')) { close(); $('#menuBtn')?.focus(); } });

  let was = '';
  return {
    close,
    draw(m, cur) {
      const shown = MENU.map((g) => (g ? [g, pages(g, m, cur)] : null)).filter((x) => !x || x[1].length);
      const link = ([g, list], cls) => {
        const on = list.some((p) => isKey(p, cur)), { href } = K.destination(list[0][0]);
        return h('a', { href, class: [cls, on ? 'on' : ''].join(' ').trim() || null, 'aria-current': on ? 'true' : null }, K.destination(g[1]).svg, h('span', { text: cls ? SHORT[g[0]] || g[0] : g[0] }));
      };
      // two lines never meet, and none stands first or last
      const list = shown.filter((x, i) => x || (shown[i - 1] && shown[i + 1]));
      fill(side, h('a', { href: '/', class: 'side-brand', 'aria-label': 'Basis, home' }, h('img', { src: '/static/icon.svg', width: 32, height: 32, alt: '' }), h('strong', { text: 'Basis' })),
        list.map((x) => (x ? link(x, '') : h('hr'))));
      const here = shown.find((x) => x && x[1].some((p) => isKey(p, cur)));
      const items = here ? here[1] : [];
      fill(tabs, items.length > 1 ? items.map((p) => { const on = isKey(p, cur); return h('a', { href: K.destination(p[0]).href, class: on ? 'on' : null, 'aria-current': on ? 'page' : null, text: p[1] }); })
        : h('strong', { text: here ? here[0][0] : 'Basis' }));
      const inBar = shown.filter((x) => x && BAR.includes(x[0][0]));
      fill(bar, inBar.map((x) => link(x, 'tb')), h('button', { type: 'button', id: 'menuBtn', class: 'tb' + (here && !BAR.includes(here[0][0]) ? ' on' : ''), 'aria-expanded': 'false', 'aria-controls': 'side',
        onclick: () => (document.body.classList.contains('menu-open') ? close() : open()) }, K.icon('M4 6h16M4 12h16M4 18h16'), h('span', { text: 'Menu' })));
      close();
      const tab = tabs.querySelector('.on');                      // the open tab is in sight on a narrow screen
      if (tab && was !== cur) tabs.scrollLeft = Math.max(0, tab.offsetLeft - (tabs.clientWidth - tab.offsetWidth) / 2);
      was = cur;
    }
  };
};
