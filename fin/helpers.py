"""Who answers on the Customize page: Claude Code, Codex (ChatGPT), Antigravity (Google) or Grok Build (xAI).

Each is its maker's own command line program, installed by the owner and signed in to the owner's own account. Basis
starts it, hands it the message and reads what it writes; it never sees a password or a sign-in token. This module
knows where each one is, how to sign in, how to ask it something and how to read its answer. fin/agent.py does the
rest the same way for all of them: the copy of the files before a message, the checks, the diff and the undo.

What keeps each one out of the data, backup and log folders while Commands is off:
- Claude Code: its file tools stay in the program folder and it has no shell.
- Codex: it works through a shell, inside its own sandbox: the program folder, no network, those folders closed.
- Antigravity: rules that refuse those folders and every command; outside the program folder it is refused by default.
With Commands on, nothing but the written rules holds any of them back.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import threading
import time

from . import paths, proc

HOME = os.path.expanduser('~')
LOCAL = os.environ.get('LOCALAPPDATA') or ''
ROAMING = os.environ.get('APPDATA') or ''
CLOSED = (paths.DATA, paths.BACKUPS, paths.LOGS)
EFFORTS = ('', 'low', 'medium', 'high')
LINK = re.compile(r'https://[^\s\x1b\x07"\'<>]+')
# exe: the command and, in order, where its installer puts it on Windows. login, status: how to sign in and to ask whether
# it is (exit code 0 is yes). models: [value, name]; an empty value is the tool's own choice.
TOOLS = {
    'claude': {
        'name': 'Claude Code', 'who': 'Claude', 'company': 'Anthropic', 'command': 'claude',
        'plan': 'A paid Claude plan or a Console account.',
        'win': [os.path.join(HOME, '.local', 'bin', 'claude.exe'), os.path.join(ROAMING, 'npm', 'claude.cmd'),
                os.path.join(LOCAL, 'Microsoft', 'WinGet', 'Links', 'claude.exe')],
        'install': {'windows': 'irm https://claude.ai/install.ps1 | iex', 'other': 'curl -fsSL https://claude.ai/install.sh | bash'},
        'login': ['auth', 'login'], 'status': ['auth', 'status'], 'update': 'claude update',
        'models': [['haiku', 'Haiku (fastest)'], ['sonnet', 'Sonnet'], ['opus', 'Opus'], ['fable', 'Fable (most capable)']], 'model': 'sonnet'},
    'codex': {
        'name': 'Codex', 'who': 'Codex', 'company': 'OpenAI', 'command': 'codex',
        'plan': 'Sign in with ChatGPT, Plus or higher.',
        'win': [os.path.join(LOCAL, 'Programs', 'OpenAI', 'Codex', 'bin', 'codex.exe'), os.path.join(ROAMING, 'npm', 'codex.cmd')],
        'install': {'windows': 'irm https://chatgpt.com/codex/install.ps1 | iex', 'other': 'curl -fsSL https://chatgpt.com/codex/install.sh | sh'},
        'login': ['login'], 'status': ['login', 'status'], 'update': 'codex update',
        'models': [['', 'The one Codex picks']], 'model': ''},
    'agy': {
        'name': 'Antigravity', 'who': 'Antigravity', 'company': 'Google', 'command': 'agy',
        'plan': 'Any Google account. The free one has a small weekly limit.',
        'win': [os.path.join(LOCAL, 'agy', 'bin', 'agy.exe')],
        'install': {'windows': 'irm https://antigravity.google/cli/install.ps1 | iex', 'other': 'curl -fsSL https://antigravity.google/cli/install.sh | bash'},
        'login': ['login'], 'status': ['login', '--status'], 'update': 'agy update',
        'models': [['', 'The one Antigravity picks']], 'model': ''},
    'grok': {
        'name': 'Grok Build', 'who': 'Grok', 'company': 'xAI', 'command': 'grok',
        'plan': 'An X or Grok account.',
        'win': [os.path.join(HOME, '.grok', 'bin', 'grok.exe')],
        'install': {'windows': 'irm https://x.ai/cli/unified/install.ps1 | iex', 'other': 'curl -fsSL https://x.ai/cli/unified/install.sh | bash'},
        'login': ['login'], 'status': ['models'], 'update': 'grok update',
        'models': [['', 'The one Grok picks']], 'model': ''},
}
ORDER = tuple(TOOLS)
def path(key):
    """Where a tool's command is on this computer, or None."""
    t = TOOLS[key]
    spots = ([*t['win'], shutil.which(t['command'] + '.exe') or '', shutil.which(t['command']) or ''] if proc.WIN
             else [os.path.join(HOME, '.local', 'bin', t['command']), shutil.which(t['command']) or ''])
    for p in spots:
        for hit in (sorted(glob.glob(p)) if '*' in p else [p])[-1:]:
            if hit and os.path.isfile(hit):
                return hit
    return None


def pick(settings):
    """The one the owner chose, or the first one here."""
    key = settings.get('tool')
    return key if key in TOOLS else next((k for k in ORDER if path(k)), 'claude')


# ---- is it here, is it signed in -------------------------------------------------------------------------------------
_seen = {}                                   # key -> {'at', 'version', 'signed'}
_models = {}                                 # key -> {'at', 'list'}
_lock = threading.Lock()
_asking = set()


def _ask(key, exe):
    out = {'at': time.time(), 'exe': exe, 'version': '', 'signed': None}
    try:
        out['version'] = (proc.run([exe, '--version'], capture_output=True, timeout=20).stdout or '').strip().split('\n')[0][:60]
        r = proc.run([exe, *TOOLS[key]['status']], capture_output=True, timeout=25, stdin=subprocess.DEVNULL)
        out['signed'] = r.returncode == 0 and 'not authenticated' not in ((r.stdout or '') + (r.stderr or '')).lower()     # Grok ends well either way
    except (OSError, subprocess.SubprocessError):
        pass
    with _lock:
        _seen[key] = out
        _asking.discard(key)
    return out


def look(key, fresh=False, wait=True):
    """What is known about one tool, asked again after a minute, or ten once it is signed in. wait=False answers at once and asks behind it."""
    exe = path(key)
    if not exe:
        _seen.pop(key, None)
        return {'version': '', 'signed': False}
    with _lock:
        have = _seen.get(key)
        if have and have['exe'] == exe and not fresh and time.time() - have['at'] < (600 if have['signed'] else 60):
            return have
        if not wait:
            if key not in _asking:
                _asking.add(key)
                threading.Thread(target=_ask, args=(key, exe), daemon=True).start()
            return have or {'version': '', 'signed': None}
    return _ask(key, exe)


def models(key):
    """[value, name] for the page. Antigravity lists its own, asked once a day."""
    have = _models.get(key)
    if key == 'agy' and path(key) and (not have or time.time() - have['at'] > 86400):
        _models[key] = {'at': time.time(), 'list': (have or {}).get('list') or []}

        def ask():
            try:
                text = proc.run([path(key), 'models'], capture_output=True, timeout=60, stdin=subprocess.DEVNULL).stdout or ''
                rows = [ln.split('\t') for ln in text.splitlines() if '\t' in ln]
                _models[key]['list'] = [[a.strip()[:60], b.strip()[:60]] for a, b, *_ in rows if re.fullmatch(r'[\w.:-]+', a.strip())][:60]
            except (OSError, subprocess.SubprocessError):
                _models[key]['at'] = time.time() - 86400 + 600     # again in ten minutes
        threading.Thread(target=ask, daemon=True).start()
    return TOOLS[key]['models'] + (_models.get(key) or {}).get('list', [])


def known(key, value):
    """A model this tool may be asked for. Antigravity's list comes a moment after the start, so until then a name that looks like one."""
    rows = models(key)
    return any(value == v for v, _ in rows) or (key == 'agy' and len(rows) < 2 and bool(re.fullmatch(r'[\w.:-]{1,60}', str(value))))


def model(key, settings):
    chosen = (settings.get('models') or {}).get(key) if key != 'claude' else settings.get('model')
    return chosen if chosen and known(key, chosen) else TOOLS[key]['model']


def info(wait=True, fresh=False):
    """Every tool, for the setup step and the Customize page."""
    plat = 'windows' if proc.WIN else 'other'
    found = {}
    jobs = [threading.Thread(target=lambda k=k: found.update({k: look(k, fresh=fresh, wait=wait)})) for k in ORDER]
    for j in jobs:
        j.start()
    for j in jobs:
        j.join()
    return [{'key': k, 'name': t['name'], 'who': t['who'], 'company': t['company'], 'plan': t['plan'], 'here': bool(path(k)),
             'version': found[k]['version'], 'signed': found[k]['signed'], 'install': t['install'][plat], 'command': ' '.join([t['command'], *t['login']]),
             'login': login_state(k)} for k, t in TOOLS.items()]


# ---- signing in ------------------------------------------------------------------------------------------------------
# The tool opens its maker's sign-in page in the browser and keeps the result itself. Basis only starts it, and shows the
# link in case no browser opened.
_login = {}                                  # key -> {'proc', 'text', 'at', 'done', 'ok'}


def login(key):
    exe = path(key)
    if not exe:
        raise ValueError(f"{TOOLS[key]['name']} is not installed on this computer yet.")
    cancel(key)
    child = proc.popen([exe, *TOOLS[key]['login']], group=True, cwd=HOME, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True)
    st = _login[key] = {'proc': child, 'text': '', 'at': time.time(), 'done': False, 'ok': None}

    def follow():
        while True:
            c = child.stdout.read(1)                          # a question at the end has no line break
            if not c:
                break
            st['text'] = (st['text'] + c)[-6000:]
        child.wait()
        st['ok'] = bool(look(key, fresh=True)['signed'])
        st['done'] = True
    threading.Thread(target=follow, daemon=True).start()
    timer = threading.Timer(600, lambda: proc.kill_tree(child))
    timer.daemon = True
    timer.start()
    return login_state(key)


def login_state(key):
    st = _login.get(key)
    if not st:
        return None
    link = next((u for u in LINK.findall(st['text']) if 'oauth' in u or 'auth' in u or 'login' in u or 'device' in u), None)
    return {'waiting': not st['done'], 'ok': st['ok'], 'link': link, 'paste': bool(re.search(r'paste', st['text'], re.I))}


def paste(key, text):
    """The code some sign-in pages show at the end, for when the browser could not hand it over."""
    st, text = _login.get(key), re.sub(r'[\x00-\x1f\x7f]', '', str(text or '')).strip()[:4000]
    if not st or st['done'] or not text:
        raise ValueError('Start the sign-in again.')
    try:
        st['proc'].stdin.write(text + '\n')
        st['proc'].stdin.flush()
    except OSError as e:
        raise ValueError('The sign-in has ended. Start it again.') from e
    return login_state(key)


def cancel(key):
    st = _login.pop(key, None)
    if st and not st['done']:
        proc.kill_tree(st['proc'])


# ---- asking ----------------------------------------------------------------------------------------------------------
def unpack(content, folder):
    """Claude's message parts for a tool that takes plain text: the words, and pictures and PDFs as files in folder."""
    import base64
    words, pictures, files = [], [], []
    for part in content:
        if part['type'] == 'text':
            words.append(part['text'])
            continue
        kind = part['source']['media_type'].split('/')[-1].replace('jpeg', 'jpg')
        file = os.path.join(folder, f'attachment-{len(pictures) + len(files) + 1}.{kind}')
        with open(file, 'wb') as f:
            f.write(base64.b64decode(part['source']['data']))
        (pictures if part['type'] == 'image' else files).append(file)
    return '\n\n'.join(words), pictures, files


def _toml(s):
    """A TOML string with nothing to escape on Windows, where a path is full of backslashes."""
    return "'" + s + "'" if "'" not in s else json.dumps(s)


def codex(exe, settings, session, text, pictures, files, folder):
    web, shell = settings.get('web', True), settings.get('shell', False)
    cmd = [exe, 'exec', *(['resume'] if session else []), *(x for p in pictures for x in ('-i', p)),
           '--json', '--ignore-user-config', '--ignore-rules', '--skip-git-repo-check', '-c', "approval_policy='never'",
           '-c', f"web_search={_toml('live' if web else 'disabled')}"]
    if shell:
        cmd += ['-c', "sandbox_mode='danger-full-access'"]
    else:
        held = codex_held(exe)
        cmd += [*held.get('flags', []), *codex_rules(exe, [folder], held.get('base') or 'minimal')]
    if model('codex', settings):
        cmd += ['-m', model('codex', settings)]
    if settings.get('effort') in EFFORTS[1:]:
        cmd += ['-c', f"model_reasoning_effort={_toml(settings['effort'])}"]
    if files:
        text += '\n\nAttached files: ' + ', '.join(files)
    return [*cmd, *([session] if session else []), '-'], text


_held = {}                                   # the Codex program -> what the check below found


def codex_rules(exe, more=(), base='minimal'):
    """Codex's own sandbox: read and change the program folder, read `more` and Codex's own program, no network, the closed
    folders shut. base 'root' lets it read the rest of the computer too: one kind of Windows sandbox takes nothing narrower."""
    real = os.path.dirname(os.path.realpath(exe))
    more = [*more, os.path.dirname(real) if os.path.basename(real).lower() == 'bin' and 'codex' in real.lower() else real]
    spots = ', '.join([f"':{base}'='read'", *(f"{_toml(p)}='read'" for p in more), *(f"{_toml(p)}='deny'" for p in CLOSED),
                       "':workspace_roots'={'.'='write'}"])
    return ['-c', "default_permissions='basis'", '-c', 'permissions.basis.filesystem={' + spots + '}', '-c', 'permissions.basis.network={enabled=false}']


def codex_held(exe):
    """Try the sandbox before trusting it: inside it the program's VERSION file must be readable and a file in the data folder
    must not. Some kinds of it on Windows cannot close a folder. Returns {'flags'} that hold, or {'why'}."""
    try:
        key = (exe, os.path.getmtime(exe))
    except OSError:
        key = (exe, 0)
    if key in _held:
        return _held[key]
    token = 'closed-' + os.urandom(12).hex()
    spot = os.path.join(paths.DATA, 'agent')
    os.makedirs(spot, mode=0o700, exist_ok=True)
    for p in CLOSED:
        os.makedirs(p, mode=0o700, exist_ok=True)
    canary = os.path.join(spot, 'sandbox-check.txt')
    with open(canary, 'w', encoding='utf-8') as f:
        f.write(token)
    look_at = ['cmd.exe', '/d', '/c', 'type', 'VERSION', canary] if proc.WIN else ['cat', 'VERSION', canary]
    want, said, found = paths.version(), '', None
    for kind, base in ((('mxc', 'minimal'), ('elevated', 'root')) if proc.WIN else ((None, 'minimal'),)):
        flags = ['-c', f"windows.sandbox='{kind}'"] if kind else []
        try:
            r = proc.run([exe, 'sandbox', *flags, *codex_rules(exe, base=base), '-P', 'basis', '--', *look_at], capture_output=True, timeout=60,
                         cwd=paths.APP, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as e:
            said = str(e)
            continue
        out = (r.stdout or '') + (r.stderr or '')
        if want in (r.stdout or '') and token not in out:
            found = {'flags': flags, 'base': base}
            break
        said = 'The sandbox let it read the data folder.' if token in out else out.strip()[-300:]
    try:
        os.unlink(canary)
    except OSError:
        pass
    if found:
        _held[key] = found                                    # a failure is looked at again next time
    return found or {'why': said or 'no output'}


def codex_why(exe):
    """What to tell the owner when the sandbox does not hold on this computer."""
    said = codex_held(exe).get('why', '')
    fix = ('Installing bubblewrap may fix it (sudo apt install bubblewrap).' if not proc.WIN else
           'Opening Codex once in a terminal and letting it set up its Windows sandbox may fix it.')
    return (f"Codex's sandbox does not work on this computer, so nothing would keep it out of your data folder, and Basis did not start it. {fix} "
            f"You can also pick another one, or turn on Commands to use Codex without limits. (It said: {said[:200]})")


def agy(exe, settings, session, text, pictures, files, folder):
    web, shell = settings.get('web', True), settings.get('shell', False)
    shut = [f'{what}({p})' for p in CLOSED for what in ('read_file', 'write_file')] if not shell else []
    allow, deny = [], [*shut, 'mcp(*)']
    (allow if shell else deny).extend(['command(*)', 'unsandboxed(*)'])
    (allow if web else deny).extend(['read_url(*)', 'search_web(*)'])
    rules = os.path.join(folder, 'settings.json')
    with open(rules, 'w', encoding='utf-8') as f:
        json.dump({'permissions': {'allow': allow, 'deny': deny}}, f)
    cmd = [exe, '--input-format', 'stream-json', '--output-format', 'stream-json', '--mode', 'accept-edits', '--settings', rules,
           '--disable-slash-commands', '--no-server', '--add-dir', folder]
    if model('agy', settings):
        cmd += ['--model', model('agy', settings)]
    elif settings.get('effort') in EFFORTS[1:]:
        cmd += ['--effort', settings['effort']]
    if session:
        cmd += ['--conversation', session]
    if pictures or files:
        text += '\n\nAttached files: ' + ', '.join(pictures + files)
    return cmd, json.dumps({'event': 'user', 'message': {'content': text}}) + '\n'


def grok(exe, settings, session, text, pictures, files, folder):
    import base64
    web, shell = settings.get('web', True), settings.get('shell', False)
    if files:
        text += '\n\nAttached files: ' + ', '.join(files)
    said = os.path.join(folder, 'message.json' if pictures else 'message.txt')
    with open(said, 'w', encoding='utf-8') as f:
        if pictures:
            parts = [{'type': 'text', 'text': text}]
            for p in pictures:
                with open(p, 'rb') as g:
                    parts.append({'type': 'image', 'mimeType': 'image/' + p.rsplit('.', 1)[1].replace('jpg', 'jpeg'), 'data': base64.b64encode(g.read()).decode()})
            json.dump(parts, f)
        else:
            f.write(text)
    cmd = [exe, '--prompt-file', said, '--output-format', 'streaming-messages-json', '--include-partial-messages', '--no-subagents', '--no-memory',
           '--permission-mode', 'acceptEdits', '--add-dir', folder, '--deny', 'MCPTool']
    if shell:
        cmd += ['--allow', 'Bash']
    else:
        cmd += ['--disallowed-tools', 'run_terminal_cmd,Shell,Execute', '--deny', 'Bash']
        for p in CLOSED:
            cmd += [x for what in ('Read', 'Grep', 'Edit', 'Write') for x in ('--deny', f"{what}({p.replace(os.sep, '/')}/**)")]
    if not web:
        cmd += ['--disable-web-search']
    if settings.get('effort') in EFFORTS[1:]:
        cmd += ['--effort', settings['effort']]
    return cmd + (['--resume', session] if session else []), ''


ASK = {'codex': codex, 'agy': agy, 'grok': grok}
# Grok also reads the settings Claude Code and Cursor left on the computer; here it goes by what Basis tells it
ENV = {'grok': {'GROK_DISABLE_AUTOUPDATER': '1', **{f'GROK_{who}_{what}_ENABLED': '0' for who in ('CLAUDE', 'CURSOR') for what in ('SKILLS', 'RULES', 'AGENTS', 'MCPS', 'HOOKS')}},
       'agy': {'AGY_CLI_DISABLE_AUTO_UPDATE': 'true'}}


# ---- reading the answer ----------------------------------------------------------------------------------------------
def _block(blocks, key, **new):
    b = next((x for x in blocks if x.get('id') == key), None)
    if b is None:
        b = {'id': key, **new}
        blocks.append(b)
    return b


def _short(p):
    try:
        return os.path.relpath(p, paths.APP).replace('\\', '/') if os.path.isabs(p) else p
    except ValueError:                                         # another drive
        return p


def _cut(s, n):
    s = str(s or '')
    return s if len(s) <= n else s[:n * 2 // 3] + '\n[...]\n' + s[-n // 3:]


def _plain_cmd(cmd):
    """The command itself, without the shell it was handed to."""
    m = re.match(r'^(?:\S*/)?(?:ba|z)?sh -l?c (["\'])(.*)\1$', cmd, re.S)
    return m.group(2) if m else re.sub(r'^"?[^"]*?(?:powershell|pwsh)(?:\.exe)?"?\s+(?:-\w+\s+)*', '', cmd, flags=re.I) or cmd


def read_codex(ev, msg, chat):
    """One line of `codex exec --json`. Returns {'error'} or {} once the turn is over."""
    kind, blocks = ev.get('type'), msg['blocks']
    if kind == 'thread.started':
        chat['session'] = ev.get('thread_id')
    elif kind in ('item.started', 'item.updated', 'item.completed'):
        it = ev.get('item') or {}
        what, over = it.get('type'), kind == 'item.completed'
        key = f"{msg.get('turn', 0)}:{it.get('id')}"
        if what in ('agent_message', 'reasoning'):
            b = _block(blocks, key, t='text' if what == 'agent_message' else 'think', text='')
            b['text'] = it.get('text') or b['text']
            b['live'] = not over
        elif what in ('command_execution', 'file_change', 'web_search', 'mcp_tool_call'):
            b = _block(blocks, key, t='tool', name=what, state='run', label='Working')
            if what == 'command_execution':
                cmd = _plain_cmd(str(it.get('command') or ''))
                b.update(label='Ran ' + cmd.strip().split('\n')[0][:90], cmd=_cut(cmd, 2000), out=_cut(it.get('aggregated_output'), 6000))
            elif what == 'file_change':
                b['label'] = 'Edited ' + ', '.join(_short(c.get('path') or '') for c in it.get('changes') or [])[:200]
            elif what == 'web_search':
                b['label'] = f"Searched the web for {str(it.get('query') or '')[:90]}" if it.get('query') else 'Searching the web'
            else:
                b['label'] = str(it.get('tool') or 'Used a tool')
            if over:
                b['state'] = 'err' if it.get('status') in ('failed', 'declined') or it.get('exit_code') else 'ok'
        elif what == 'error' and over:
            blocks.append({'t': 'tool', 'label': str(it.get('message') or 'Error')[:200], 'state': 'err'})
    elif kind == 'turn.completed':
        return {}
    elif kind in ('turn.failed', 'error'):
        e = ev.get('error') if isinstance(ev.get('error'), dict) else ev
        return {'error': str(e.get('message') or 'Codex stopped with an error.')[:500]} if kind == 'turn.failed' else None
    return None


AGY_LABELS = {'read_file': ('Reading', 'Read'), 'write_file': ('Writing a file', 'Wrote'), 'edit_file': ('Editing', 'Edited'),
              'multi_replace_file_content': ('Editing', 'Edited'), 'sed_file': ('Editing', 'Edited'), 'list_dir': ('Listing files', 'Listed'),
              'grep_search': ('Searching', 'Searched for'), 'find_by_name': ('Searching', 'Searched for'), 'run_command': ('Running a command', 'Ran'),
              'search_web': ('Searching the web', 'Searched the web for'), 'read_url_content': ('Reading a page', 'Read')}


def read_agy(ev, msg, chat):
    """One line of Antigravity's stream. Returns {'error'} or {} once the turn is over."""
    kind, blocks = ev.get('event'), msg['blocks']
    if kind == 'init':
        chat['session'] = ev.get('conversation_id')
        msg['model'] = (ev.get('init') or {}).get('model')
    elif kind == 'step_update':
        s = ev.get('step_update') or {}
        key, over = f"{msg.get('turn', 0)}:{s.get('step_index')}", s.get('state') != 'ACTIVE'
        if s.get('step_type') == 'agent_response':
            if s.get('text_delta') or any(b.get('id') == key for b in blocks):
                b = _block(blocks, key, t='text', text='')
                b['text'] += s.get('text_delta') or ''
                b['live'] = not over
        elif s.get('step_type') == 'tool':
            inf = s.get('tool_info') or {}
            par = inf.get('parameters') or {}
            doing, done = AGY_LABELS.get(s.get('tool_name'), (str(s.get('tool_name')), str(s.get('tool_name'))))
            b = _block(blocks, key, t='tool', name=s.get('tool_name'), state='run', label=doing)
            about = next((str(par[k]) for k in ('Path', 'CommandLine', 'query', 'Query', 'Pattern', 'Url', 'url', 'DirectoryPath') if par.get(k)), '')
            b['label'] = f'{done} {_short(about)}'.strip()[:200]
            if s.get('tool_name') == 'run_command':
                b.update(label='Ran ' + about.strip().split('\n')[0][:90], cmd=_cut(about, 2000))
            bad = inf.get('error') or s.get('error')
            if over:
                b['state'] = 'err' if bad or s.get('state') == 'ERROR' else 'ok'
                note = (bad.get('message') if isinstance(bad, dict) else bad) if bad else inf.get('output')
                if note and (bad or s.get('tool_name') in ('run_command', 'search_web', 'read_url_content')):
                    b['out'] = _cut(note, 800 if bad else 6000)
    elif kind == 'result':
        r = ev.get('result') or {}
        if r.get('status') != 'SUCCESS':
            return {'error': str(r.get('error') or 'Antigravity stopped with an error.')[:500]}
        if r.get('denied_actions') and not any(b['t'] == 'text' and (b.get('text') or '').strip() for b in blocks):
            return {'error': 'Antigravity stopped because it asked for something the switches under the message box do not allow.'}
        return {}
    return None


GROK_NAMES = {'read_file': 'Read', 'search_replace': 'Edit', 'str_replace': 'Edit', 'edit_file': 'Edit', 'write': 'Write', 'write_file': 'Write',
              'create_file': 'Write', 'grep': 'Grep', 'list_dir': 'Glob', 'glob': 'Glob', 'glob_file_search': 'Glob', 'run_terminal_cmd': 'Bash',
              'web_search': 'WebSearch', 'web_fetch': 'WebFetch'}
SHELLS = re.compile(r'run_terminal|shell|execute|bash', re.I)
CLAUDE_EVENT = [None]                        # set by fin/agent.py: how it reads Claude Code's stream, which Grok's is a copy of


def read_grok(ev, msg, chat):
    """One line of Grok Build's stream: Claude Code's format with Grok's own tool names."""
    kind = ev.get('type')
    if kind == 'system' and ev.get('subtype') == 'init':
        chat['session'] = ev.get('session_id') or chat.get('session')
        open_shell = [t for t in ev.get('tools') or [] if SHELLS.search(str(t))]
        if open_shell and not msg.get('shell'):               # a newer Grok may call its shell something else
            return {'stop': True, 'error': 'This version of Grok kept its command line although Commands is off, so Basis stopped it. Turn on Commands to use it, or pick another one.'}
    part = (ev.get('event') or {}).get('content_block') if kind == 'stream_event' else None
    for p in [part] if part else ((ev.get('message') or {}).get('content') or []) if kind == 'assistant' else []:
        if isinstance(p, dict) and p.get('type') == 'tool_use':
            inp = p.get('input') or {}
            where = next((inp[k] for k in ('file_path', 'target_file', 'path', 'target_directory', 'filePath') if inp.get(k)), '')
            p['name'] = GROK_NAMES.get(p.get('name'), p.get('name'))
            p['input'] = {**inp, 'file_path': where, 'pattern': inp.get('pattern') or inp.get('glob_pattern') or _short(str(where)),
                          'content': inp.get('content') or inp.get('contents') or ''}
    res = CLAUDE_EVENT[0](ev, msg)
    if res is None:
        return None
    return {'error': str(res.get('result') or '; '.join(map(str, res.get('errors') or [])) or 'Grok stopped with an error.')[:500]} if res.get('is_error') else {}


READ = {'codex': read_codex, 'agy': read_agy, 'grok': read_grok}


def why(key, err):
    """A plain reason for a run that ended without an answer."""
    t, low = TOOLS[key], err.lower()
    if 'bwrap' in low or 'bubblewrap' in low or ('sandbox' in low and 'fail' in low):
        return (f"{t['name']}'s sandbox could not start on this computer, so nothing ran. On Ubuntu and Debian, installing bubblewrap "
                'usually fixes it (sudo apt install bubblewrap). Claude Code works without it.')
    if not look(key, fresh=True)['signed']:
        return f"{t['name']} is not signed in. Press Sign in on this page, then try again."
    if 'unexpected argument' in low or 'unknown flag' in low or 'flag provided but not defined' in low or 'unknown option' in low:
        return f"This needs a newer {t['name']} than the one installed. Update it (run \"{t['update']}\" in a terminal), then try again."
    return f"{t['who']} did not answer ({err[-300:] or 'no output'})."
