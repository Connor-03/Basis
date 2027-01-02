'use strict';
// Settings, Upgrade: what Basis Premium adds, a box for a code, and what is being worked on.
// In Premium the same page lists what is there, each with a way straight to it, and goes back to the free version.
window.basisUpgrade = (K) => {
  const { h, fill, api, icon } = K;
  const DONE = 'M5 12.5l4.5 4.5L19 7.5', SOON = 'M12 7v5l3 2M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z';
  // [subject, [name, what it tells you, where it is in Premium]]
  const HAS = [
    ['Bitcoin', [
      ['Crystal Ball', 'Where Bitcoin is in its four-year cycle, with a price and a date for the next bottom and the next top.', '/crystal'],
      ['Buying guide', 'Whether now is a time to buy Bitcoin faster, slower or not at all.', '/bitcoin'],
      ['Halving clock', 'How far along this halving is, and where the old tops and bottoms fell on the way to the next one.', '/clock'],
    ]],
    ['Options', [
      ['Option trades', 'Which calls and puts are worth a look on the stocks you follow after a big move.', '/trade'],
      ['When to roll', 'Which covered call to roll, where to, and the price to ask for.', '/options'],
      ['Getting shares back', 'A plan for after a call takes your shares away.', '/options'],
      ['Wheel trades', 'What a put that handed you shares really made, counted until you sell them.', '/options'],
      ['Weekly premium goal', 'How much to sell this week so your options pay the interest on your margin loan.', '/options'],
    ]],
    ['Stocks', [
      ['Company report', 'A company\u2019s own SEC filings, read for you: what is strong, what is weak and what to watch.', '/stock'],
      ['Against its own past', 'If a stock is cheap or expensive next to its own last ten years.', '/stock'],
      ['Dip ranking', 'The stocks you hold and watch, with the best one to buy in a fall on top.', '/doom'],
      ['Quality', 'All 4,500 companies in Stock Finder sorted by how good the business is.', '/finder'],
      ['Congress trades', 'What members of Congress bought and sold, next to the stocks you look at.', '/stock'],
    ]],
    ['Your money', [
      ['Hindsight', 'What Basis told you to do, what you did, and who turned out to be right.', '/hindsight'],
      ['War chest', 'What you have ready for the next crash, and how far the market can fall before a margin call.', '/doom'],
      ['What to sell first', 'When you need cash or less margin: what to sell, in the order that costs you the least tax.', '/risk'],
      ['Credit Card Arbitrage', 'Your 0% cards, what they have saved you, and the day each one has to be paid off.', '/cards'],
    ]],
  ];
  const NEXT = [
    ['Aherne Picks', 'A short list of stocks to buy, with how every earlier pick turned out, the bad ones too.'],
    ['Aherne rating', 'One grade for every company in Stock Finder, from Strong Sell to Strong Buy.'],
    ['Capital Rotation', 'Which of your holdings to give up on, and what to put that money into.'],
    ['Right now', 'What your Bitcoin stocks and options are worth at 3 in the morning, when the stock market is closed.'],
  ];
  const row = (mark, [name, text, href], go) => h('li', { class: mark === SOON ? 'soon' : null }, icon(mark), h('div', {},
    go && href ? h('a', { href, text: name }) : h('b', { text: name }), h('p', { text })));

  return {
    title: (app) => (app.edition === 'premium' ? 'Premium' : 'Upgrade'),
    async draw(box) {
      const app = K.app(), premium = app.edition === 'premium';
      const lists = [
        h('div', { class: 'upg-sec' }, h('h2', { text: premium ? 'What you have' : 'What Premium adds' }),
          premium ? h('p', { class: 'sub', text: 'Each one has a switch under Features.' }) : null),
        h('div', { class: 'grid g2' }, HAS.map(([subject, items]) => h('div', { class: 'card' }, h('h2', { text: subject }), h('ul', { class: 'upg' }, items.map((x) => row(DONE, x, premium)))))),
        h('div', { class: 'upg-sec' }, h('h2', { text: 'Being worked on' }), h('p', { class: 'sub', text: 'These come to Premium once they are good enough.' })),
        h('div', { class: 'card' }, h('ul', { class: 'upg upg3' }, NEXT.map((x) => row(SOON, x)))),
      ];
      const top = h('div', { class: 'card upg-top' }, h('div', { class: 'loading', text: 'Loading' }));
      fill(box, top, lists);
      const u = app.manage ? await api('/api/update').catch(() => null) : null;
      if (!box.isConnected) return;
      const note = h('div', { class: 'msg', role: 'status', 'aria-live': 'polite' });
      const say = (text, bad) => { note.textContent = text; note.className = 'msg' + (bad ? ' down' : ''); };
      // the other edition goes in the way an update does: this version is copied aside first, then Basis restarts
      const move = async (to, button) => {
        button.disabled = true; say('Getting ready');
        try { await api('/api/update', { json: { action: 'apply', to } }); } catch (e) { say(e.message, true); button.disabled = false; return; }
        const watch = setInterval(async () => {
          const s = await api('/api/update').catch(() => null);
          if (!s || s.step === 'Restarting') { clearInterval(watch); K.waitRestart(note); return; }
          if (s.error && !s.busy) { clearInterval(watch); say(s.error, true); button.disabled = false; return; }
          if (s.step) say(s.step);
        }, 700);
      };
      const saved = (u && u.premium) || {};
      if (premium) {
        const back = h('button', { type: 'button', class: 'linkish', text: 'Go back to free Basis' });
        back.addEventListener('click', () => {
          if (confirm('Go back to free Basis? Your accounts, history and settings stay. Your code only works once, so coming back to Premium takes a new one.')) move('free', back);
        });
        fill(top, h('h2', { text: 'Basis Premium' }),
          h('p', { class: 'dim', text: saved.off ? 'Your code was turned off. Everything here keeps working, but it won\u2019t get updates anymore.' : saved.code ? `Opened with ${saved.code}. Updates come to you like before.` : 'Everything below is yours to use.' }),
          h('p', { class: 'faint', text: 'These are estimates. They can be wrong, and none of it is financial advice.' }),
          u && u.supported ? h('div', { class: 'cbtns' }, back) : null, note);
        return;
      }
      const intro = [h('h2', { text: 'Basis Premium' }),
        h('p', { class: 'dim', text: 'Free Basis stays free, with everything you see in it now. Premium is the same Basis with the deeper tools added. Your accounts, history and settings carry over.' })];
      if (!u || !u.supported) {
        fill(top, intro, h('p', { class: 'dim', text: app.manage ? 'Codes work in the installed program. This copy runs from its source.' : 'Have a code? Enter it here on the computer that runs Basis.' }));
        return;
      }
      const input = h('input', { type: 'text', placeholder: 'BASIS-XXXX-XXXX-XXXX-XXXX', autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false', 'aria-label': 'Your code', maxlength: 60 });
      const button = h('button', { type: 'submit', class: 'btn primary', text: 'Upgrade' });
      const form = h('form', { class: 'upg-code', onsubmit: async (e) => {
        e.preventDefault();
        button.disabled = true; say('Checking your code');
        try { if (input.value.trim() || !saved.code) await api('/api/update', { json: { action: 'code', code: input.value } }); } catch (er) { say(er.message, true); button.disabled = false; return; }
        move('premium', button);
      } }, input, button);
      if (saved.code) input.placeholder = `${saved.code} (your saved code)`;
      fill(top, intro, form, note,
        h('p', { class: 'faint', text: 'It isn\u2019t for sale yet. For now it opens with a code from Connor Aherne, who makes Basis. It takes about a minute, Basis restarts by itself, and you can go back to the free version whenever you want.' }));
    },
  };
};
