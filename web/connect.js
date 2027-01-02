'use strict';
// The AI tools that can answer on the Customize page, each with its own sign-in: setup step 3 and Customize use this list.
// The sign-in page is the maker's own, opened in the browser by its own program. Basis never sees the password.
window.basisConnect = (K) => {
  const { h, fill, api, codeBox } = K;
  const post = (body) => api('/api/agent', { json: body });
  const one = (t, draw, say, opts) => {
    const wait = t.login && t.login.waiting, busy = (label, work) => h('button', { type: 'button', class: 'btn small' + (label === 'Sign in' ? ' primary' : ''), text: label, onclick: async (e) => {
      e.currentTarget.disabled = true; say('');
      try { await work(); } catch (er) { say(er.message); }
      draw(true);
    } });
    const state = !t.here ? 'Not installed' : wait ? 'Waiting for you to sign in' : t.signed ? 'Signed in' : t.signed === null ? 'Checking' : 'Not signed in';
    const more = [];
    if (!t.here && opts.open === t.key) {
      more.push(h('p', { class: 'dim', text: opts.windows ? 'Open PowerShell, paste this and press Enter:' : 'Paste this in a terminal:' }), codeBox(t.install, opts.windows ? 'PowerShell' : 'Terminal'),
        h('div', { class: 'cbtns' }, h('button', { type: 'button', class: 'btn small', text: 'I installed it', onclick: () => { say(''); draw(true); } })));
    }
    if (wait) {
      more.push(h('p', { class: 'dim', text: `${t.company}\u2019s sign-in page should open in your browser. Finish there and come back.` }),
        t.login.link ? h('p', {}, h('a', { href: t.login.link, target: '_blank', rel: 'noopener noreferrer', text: 'It didn\u2019t open? Use this link' })) : null);
      if (t.login.paste) {
        const code = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: 'Code from the page', 'aria-label': `Code from ${t.company}` });
        more.push(h('p', { class: 'faint', text: 'If the page shows you a code at the end, paste it here.' }),
          h('form', { class: 'cn-code', onsubmit: async (e) => { e.preventDefault(); try { await post({ action: 'login-code', which: t.key, code: code.value }); code.value = ''; say('Checking the code'); } catch (er) { say(er.message); } } },
            code, h('button', { type: 'submit', class: 'btn small', text: 'Send' })));
      }
    }
    const buttons = [
      !t.here ? h('button', { type: 'button', class: 'btn small', text: opts.open === t.key ? 'Hide' : 'How to install', 'aria-expanded': String(opts.open === t.key), onclick: () => { opts.open = opts.open === t.key ? null : t.key; draw(); } })
        : wait ? busy('Cancel', () => post({ action: 'login-stop', which: t.key }))
          : t.signed ? (opts.onUse ? (opts.using === t.key ? h('span', { class: 'tag', text: 'In use' }) : busy('Use this', () => opts.onUse(t.key))) : null)
            : t.signed === false ? busy('Sign in', () => post({ action: 'login', which: t.key })) : null];
    return h('li', { class: 'cn' + (t.signed ? ' ok' : '') },
      h('div', { class: 'cn-head' }, h('div', {}, h('b', { text: t.name }), h('span', { class: 'faint', text: `${t.company}. ${t.plan}` })),
        h('span', { class: 'cn-state', text: state }), ...buttons), more.length ? h('div', { class: 'cn-more' }, more) : null,
      t.login && !t.login.waiting && t.login.ok === false && !t.signed ? h('p', { class: 'down cn-more', text: 'That sign-in did not finish. Try again.' }) : null);
  };
  return {
    // opts: windows; onUse(key) and using for a page where one is picked; onReady(list) after each look
    list(box, opts) {
      const ul = h('ul', { class: 'cns' }), note = h('div', { class: 'msg down', role: 'status', 'aria-live': 'polite' });
      fill(box, ul, note);
      const say = (t) => { note.textContent = t; };
      let tools = null, timer = null, sig = '';
      const paint = () => {
        if (!tools) { fill(ul, h('li', { class: 'dim', text: 'Looking for the tools on this computer' })); return; }
        if (ul.contains(document.activeElement) && document.activeElement.matches('input') && document.activeElement.value) return;      // a code is being typed
        fill(ul, tools.map((t) => one(t, draw, say, opts)));
      };
      async function draw(again) {
        clearTimeout(timer);
        if (again || !tools) {
          const d = await api('/api/agent/tools' + (again === true ? '?fresh=1' : '')).catch((e) => ({ error: e.message }));
          if (!box.isConnected) return;
          if (d.error) say(d.error); else { tools = d.tools; if (opts.onReady) opts.onReady(tools); }
          sig = '';
        }
        const now = JSON.stringify([tools, opts.open, opts.using]);
        if (now !== sig) { sig = now; paint(); }
        // only while a sign-in or a first look is under way
        if (tools && tools.some((t) => (t.login && t.login.waiting) || (t.here && t.signed === null))) timer = setTimeout(() => { if (box.isConnected) look(); }, 2000);
      }
      async function look() { const d = await api('/api/agent/tools').catch(() => null); if (!box.isConnected) return; if (d) { tools = d.tools; if (opts.onReady) opts.onReady(tools); } draw(); }
      draw();
      return { draw };
    },
  };
};
