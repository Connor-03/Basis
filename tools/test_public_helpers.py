"""The AI tools on the Customize page (fin/helpers.py, fin/agent.py), without any of them: recorded answers, and a stand-in program."""
import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def setUpModule():                                 # not before: test_public.py loads the app in its own empty folder first
    global agent, helpers
    from fin import agent, helpers


CODEX = [{'type': 'thread.started', 'thread_id': 'T1'}, {'type': 'turn.started'},
         {'type': 'item.completed', 'item': {'id': 'item_0', 'type': 'agent_message', 'text': 'I will look.'}},
         {'type': 'item.started', 'item': {'id': 'item_1', 'type': 'command_execution', 'command': "/bin/bash -lc 'ls web'", 'aggregated_output': '', 'exit_code': None, 'status': 'in_progress'}},
         {'type': 'item.completed', 'item': {'id': 'item_1', 'type': 'command_execution', 'command': "/bin/bash -lc 'ls web'", 'aggregated_output': 'app.css\n', 'exit_code': 0, 'status': 'completed'}},
         {'type': 'item.completed', 'item': {'id': 'item_2', 'type': 'file_change', 'changes': [{'path': os.path.join(str(ROOT), 'web', 'app.css'), 'kind': 'update'}], 'status': 'completed'}},
         {'type': 'item.completed', 'item': {'id': 'item_9', 'type': 'something_new'}},
         {'type': 'item.completed', 'item': {'id': 'item_3', 'type': 'agent_message', 'text': 'Done.'}}, {'type': 'turn.completed', 'usage': {}}]
AGY = [{'event': 'init', 'conversation_id': 'C1', 'init': {'model': 'gemini-helium-low', 'tools': []}},
       {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'ACTIVE', 'step_type': 'tool', 'tool_name': 'read_file', 'tool_info': {'parameters': {'Path': os.path.join(str(ROOT), 'README.md')}}}},
       {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'DONE', 'step_type': 'tool', 'tool_name': 'read_file', 'tool_info': {'parameters': {'Path': os.path.join(str(ROOT), 'README.md')}, 'output': '9 lines'}}},
       {'event': 'step_update', 'step_update': {'step_index': 2, 'state': 'ERROR', 'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'parameters': {'CommandLine': 'ls data'}, 'error': {'message': 'Permission denied'}}}},
       {'event': 'step_update', 'step_update': {'step_index': 3, 'state': 'ACTIVE', 'step_type': 'agent_response', 'text_delta': 'It says '}},
       {'event': 'step_update', 'step_update': {'step_index': 3, 'state': 'DONE', 'step_type': 'agent_response', 'text_delta': 'hello.'}},
       {'event': 'result', 'result': {'status': 'SUCCESS', 'response': 'It says hello.'}}]
GROK = [{'type': 'system', 'subtype': 'init', 'session_id': 'S1', 'model': 'grok', 'tools': ['read_file', 'search_replace']},
        {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 'a', 'name': 'search_replace', 'input': {'file_path': 'web/app.css', 'old_string': 'red', 'new_string': 'blue'}}]}},
        {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'a', 'content': 'ok'}]}},
        {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'Changed it.'}]}}, {'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'Changed it.', 'session_id': 'S1'}]


def play(key, events, **msg):
    chat, msg, end = {}, {'blocks': [], **msg}, None
    for ev in json.loads(json.dumps(events)):
        r = helpers.READ[key](ev, msg, chat)
        end = r if r is not None else end
    return chat, [(b['t'], b.get('label') or b.get('text'), b.get('state')) for b in msg['blocks']], end, msg


class Reading(unittest.TestCase):
    def test_codex(self):
        chat, blocks, end, _ = play('codex', CODEX)
        self.assertEqual((chat, end), ({'session': 'T1'}, {}))
        self.assertEqual(blocks, [('text', 'I will look.', None), ('tool', 'Ran ls web', 'ok'), ('tool', 'Edited web/app.css', 'ok'), ('text', 'Done.', None)])
        self.assertEqual(play('codex', [{'type': 'turn.failed', 'error': {'message': 'limit reached'}}])[2], {'error': 'limit reached'})

    def test_antigravity(self):
        chat, blocks, end, _ = play('agy', AGY)
        self.assertEqual((chat, end), ({'session': 'C1'}, {}))
        self.assertEqual(blocks, [('tool', 'Read README.md', 'ok'), ('tool', 'Ran ls data', 'err'), ('text', 'It says hello.', None)])
        self.assertIn('error', play('agy', [{'event': 'result', 'result': {'status': 'ERROR', 'error': 'no'}}])[2])

    def test_grok(self):
        chat, blocks, end, _ = play('grok', GROK)
        self.assertEqual((chat, end), ({'session': 'S1'}, {}))
        self.assertEqual(blocks, [('tool', 'Edited web/app.css', 'ok'), ('text', 'Changed it.', None)])
        opened = [{**GROK[0], 'tools': ['read_file', 'run_terminal_cmd']}]
        self.assertTrue(play('grok', opened)[2]['stop'])
        self.assertIsNone(play('grok', opened, shell=True)[2])


class Limits(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(helpers._held, {('codex', 0): {'flags': [], 'base': 'minimal'}}))

    def ask(self, key, **settings):
        return helpers.ASK[key](key, settings, None, 'hi', [], [], self.folder)

    def test_closed_folders(self):
        cmd, feed = self.ask('codex')
        self.assertEqual(feed, 'hi')
        for p in helpers.CLOSED:
            self.assertIn(f"'{p}'='deny'", ' '.join(cmd))
        self.assertNotIn('sandbox_mode', ' '.join(cmd))        # naming a sandbox mode would switch the closed folders off
        self.ask('agy')
        rules = json.loads(Path(self.folder, 'settings.json').read_text())['permissions']
        for p in helpers.CLOSED:
            self.assertIn(f'read_file({p})', rules['deny'])
        self.assertTrue({'command(*)', 'unsandboxed(*)', 'mcp(*)'} <= set(rules['deny']) and '**' not in json.dumps(rules))
        cmd, _ = self.ask('grok')
        self.assertIn('run_terminal_cmd,Shell,Execute', cmd)
        for p in helpers.CLOSED:
            self.assertIn(f"Read({p.replace(os.sep, '/')}/**)", cmd)

    def test_switches(self):
        self.assertIn("web_search='disabled'", self.ask('codex', web=False)[0])
        self.assertIn('--disable-web-search', self.ask('grok', web=False)[0])
        self.assertIn("sandbox_mode='danger-full-access'", self.ask('codex', shell=True)[0])
        self.ask('agy', web=False)
        self.assertIn('read_url(*)', json.loads(Path(self.folder, 'settings.json').read_text())['permissions']['deny'])

    def test_codex_is_not_trusted_untested(self):
        """A sandbox that lets the data folder be read, or does not start, is not used."""
        import subprocess
        for text, holds in (('{v}\n{t}', False), ('bwrap: no', False), ('{v}\ndenied', True)):
            helpers._held.clear()

            def run(cmd, **kw):
                token = Path(cmd[-1]).read_text()
                return subprocess.CompletedProcess(cmd, 1, text.format(v=helpers.paths.version(), t=token), '')
            with patch.multiple(helpers.paths, DATA=self.folder), patch.multiple(helpers, CLOSED=(self.folder,)), patch.object(helpers.proc, 'run', run):
                self.assertEqual('why' not in helpers.codex_held('codex'), holds, text)
        self.assertFalse(os.path.exists(os.path.join(self.folder, 'agent', 'sandbox-check.txt')))


class Chat(unittest.TestCase):
    """A whole message with a stand-in program that answers as Antigravity does, in a folder of its own."""
    def setUp(self):
        t = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = t / 'app'
        (self.app / 'web').mkdir(parents=True)
        (self.app / 'web/app.css').write_text('a { color: red; }\n')
        fake = t / 'fake.py'
        fake.write_text(textwrap.dedent('''
            import json, sys
            said = json.loads(sys.stdin.readline())['message']['content']
            open('web/app.css', 'w').write('a { color: blue; }\\n')
            for e in json.loads(sys.argv[1]): print(json.dumps(e), flush=True)
            print(json.dumps({'event': 'step_update', 'step_update': {'step_index': 8, 'state': 'DONE', 'step_type': 'agent_response', 'text_delta': 'RULES' if '<rules>' in said and said.endswith('make it blue') else 'NO'}}))
            '''))
        data = t / 'data'
        self.enterContext(patch.multiple(agent, BASE=str(self.app), SNAPS=str(t / 'snaps'), DATA=str(data), CHATS=str(data / 'chats'), FILES=str(data / 'files'),
                                         _chats={}, SETTINGS=lambda: {'tool': 'agy'}))
        agy = lambda exe, settings, session, text, *rest: ([sys.executable, '-B', str(fake), json.dumps(AGY[:1] + AGY[-1:])], json.dumps({'message': {'content': text}}) + '\n')
        self.enterContext(patch.dict(helpers.ASK, agy=agy))
        self.enterContext(patch.object(helpers, 'path', lambda key: 'agy' if key == 'agy' else None))

    def test_message(self):
        with patch.object(agent, 'check', lambda *a: None):
            r = agent.send({'tool': 'agy'}, 'make it blue')
            for _ in range(200):
                if not agent._run['busy']:
                    break
                time.sleep(0.05)
        st = agent.state({'tool': 'agy'}, r['chat'])
        m = st['messages'][-1]
        self.assertEqual((st['tool'], m.get('error'), [c['file'] for c in m['changed']]), ('agy', None, ['web/app.css']))
        self.assertEqual(m['blocks'][-1]['text'], 'RULES')
        agent.undo(m['snap'])
        self.assertEqual((self.app / 'web/app.css').read_text(), 'a { color: red; }\n')
        with self.assertRaisesRegex(ValueError, 'not on this computer'):
            agent.send({'tool': 'codex'}, 'hi')


if __name__ == '__main__':
    unittest.main()
