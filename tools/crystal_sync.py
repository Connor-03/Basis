"""Bring the Crystal Ball page from its website source into Basis, so Basis ships the same version the site runs.

    python tools/crystal_sync.py PATH_TO_SITE_SOURCE

The site source has cycle-chart.js (the chart), cycle-path.mjs (the projected path), page.js.in (the page around the
chart) and hub.css. They become web/crystal/crystal.js, cycle-path.js, page.js and crystal.css here (.js, since the
release and the updater carry .js files). The changes:

- page.js gets its data from Basis (mountInto(root, quote, data, opts)) instead of fetching data.json every 5 minutes;
  links to the generator and the input snapshot point at the published site.
- The chart sets SVG styles through the style object, since Basis's content security policy refuses style attributes.
- crystal.css keeps only the page's own rules, each under .cbx, and leaves out the site's masthead, hero and footer.

Each change looks for the text it replaces and stops with an error if the site source has moved on, so nothing ships
half converted.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'web', 'crystal')
SITE = 'https://bitcoin.connoraherne.com/crystal-ball/'
SCOPE = '.cbx'
# the site's own frame, which Basis draws itself
DROP = re.compile(r'^(body|html|h1|\.wrap|\.mast|\.brand|\.btc-mark|\.crumb|\.portfolio|\.hero|footer)\b')


def swap(text, old, new, name, count=1):
    n = text.count(old)
    if n != count:
        sys.exit(f'{name}: expected {count} of {old[:60]!r}, found {n}. The site source changed; update tools/crystal_sync.py.')
    return text.replace(old, new)


def chart(src):
    src = swap(src, "from './cycle-path.mjs?v={{MODEL}}'", "from './cycle-path.js'", 'cycle-chart.js')
    return swap(src, "for(const [name,value] of Object.entries(attrs)) el.setAttribute(name,value)",
                "for(const [name,value] of Object.entries(attrs)) name==='style'?el.style.cssText=value:el.setAttribute(name,value)",
                'cycle-chart.js')


def page(src):
    src = swap(src, "from './crystal.js?v={{JS}}'", "from './crystal.js'", 'page.js.in')
    src = swap(src, "const app=document.getElementById('app')",
               f"let app,quoteBox,OPTS={{}}\nconst SITE='{SITE}'", 'page.js.in')
    src = swap(src, "document.getElementById('quote')", 'quoteBox', 'page.js.in')
    src = swap(src, "link('View the generator','cycle-path.mjs')", "link('View the generator',SITE+'cycle-path.mjs')", 'page.js.in')
    src = swap(src, "link('Download the input snapshot','data.json')", "link('Download the input snapshot',SITE+'data.json')", 'page.js.in')
    src = swap(src, "'the site’s Bitcoin node'", "(OPTS.node||'the site’s Bitcoin node')", 'page.js.in')
    tail = src.index('let update,built,loading=false')
    return src[:tail] + ("// Basis: the page hands over the data (/api/crystal) and calls the returned function with each new reading\n"
                         "export function mountInto(root,quote,data,opts={}){app=root;quoteBox=quote;OPTS=opts;return mount(data)}\n")


def _rules(css):
    """Top-level (prelude, body) pairs; an @media body is itself a list of pairs."""
    out, i = [], 0
    while True:
        j = css.find('{', i)
        if j < 0:
            break
        prelude = css[i:j].strip()
        depth, k = 1, j + 1
        while depth:
            depth += {'{': 1, '}': -1}.get(css[k], 0)
            k += 1
        body = css[j + 1:k - 1]
        out.append((prelude, _rules(body) if prelude.startswith('@media') else body.strip()))
        i = k
    return out


def _scope(sel):
    sel = sel.strip()
    if sel == ':root':
        return SCOPE
    if sel == '*':
        return SCOPE + ' *'
    if DROP.match(sel):
        return None
    return f'{SCOPE} {sel}'


def _write(rules, indent=''):
    lines = []
    for prelude, body in rules:
        if isinstance(body, list):
            inner = _write(body, indent + ' ')
            if inner:
                lines.append(f'{indent}{prelude}{{\n{inner}\n{indent}}}')
            continue
        if prelude.startswith('@'):
            continue
        sels = [s for s in (_scope(x) for x in prelude.split(',')) if s]
        if sels and body:
            lines.append(f"{indent}{','.join(sels)}{{{body}}}")
    return '\n'.join(lines)


def styles(css):
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    head = ('/* Crystal Ball, from the site source by tools/crystal_sync.py: every rule sits under .cbx so the page keeps\n'
            '   its own look inside Basis. Edit the site source and run the tool again instead of changing this file. */\n')
    return head + _write(_rules(css)) + '\n'


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    src = sys.argv[1]
    read = lambda n: open(os.path.join(src, n), encoding='utf-8').read()
    files = {'crystal.js': chart(read('cycle-chart.js')), 'cycle-path.js': read('cycle-path.mjs'),
             'page.js': page(read('page.js.in')), 'crystal.css': styles(read('hub.css'))}
    os.makedirs(OUT, exist_ok=True)
    for name, text in files.items():
        if '\u2014' in text:
            sys.exit(f'{name}: has an em dash; fix the site source first')
        with open(os.path.join(OUT, name), 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        print('wrote', os.path.relpath(os.path.join(OUT, name), ROOT), len(text), 'bytes')


if __name__ == '__main__':
    main()
