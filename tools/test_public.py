"""Offline public release checks. Run with python -B -m unittest discover -s tools -p "test_public*.py"."""
import hashlib
import io
import runpy
import subprocess
import tarfile
import zipfile
import json
import os
import sys
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def setUpModule():
    global s, home
    temp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(temp.cleanup)
    home = Path(temp.name)
    env = patch.dict(os.environ, FIN_MODE='desktop', FIN_DATA=str(home / 'data'), FIN_LOGS=str(home / 'logs'),
                     FIN_BACKUPS=str(home / 'backups'), BASIS_TEST='1', BASIS_TAILSCALE=str(home / 'no-cli'))
    env.start()
    unittest.addModuleCleanup(env.stop)
    for key in ('FIN_SERVICE', 'FIN_LAUNCHED', 'FIN_CONFIG', 'SNAPTRADE_BASE'):
        os.environ.pop(key, None)
    network = patch('urllib.request.urlopen', side_effect=AssertionError('unexpected network access'))
    network.start()
    unittest.addModuleCleanup(network.stop)
    import server as s
    if Path(s.DATA) != home / 'data':
        raise RuntimeError('Run these tests in a fresh Python process.')
    unittest.addModuleCleanup(s.db.c.close)


def request(path, obj=None, *, host=None, peer='127.0.0.1', extra=None, origin=None):
    h = s.H.__new__(s.H)
    h.client_address = (peer, 8888)
    h.path = path
    h.headers = Message()
    h.headers['Host'] = host or s.CONFIG['hosts'][0]
    h.headers['Origin'] = origin or ('https://' if host else 'http://') + h.headers['Host']
    h.headers['X-Requested-With'] = 'finance'
    for k, v in (extra or {}).items():
        h.headers[k] = v
    payload = json.dumps(obj).encode() if obj is not None else b''
    h.headers['Content-Length'] = str(len(payload))
    h.rfile, h.wfile = io.BytesIO(payload), io.BytesIO()
    h.request_version, h.requestline = 'HTTP/1.1', ''
    h.command = 'POST' if obj is not None else 'GET'
    getattr(h, 'do_' + h.command)()
    headers, _, content = h.wfile.getvalue().partition(b'\r\n\r\n')
    return int(headers.split()[1]), json.loads(content) if b'application/json' in headers else content


class Portfolio(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=home)
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.data = self.tmp / 'data'
        self.app = self.tmp / 'program'
        self.app.mkdir()
        self.db = s.DB(str(self.data / 'finance.db'))
        self.addCleanup(self.db.c.close)
        s.push.init(self.db)
        self.enterContext(patch.object(s, 'db', self.db))
        self.enterContext(patch.object(s, 'DATA', str(self.data)))
        self.enterContext(patch.multiple(s.paths, DATA=str(self.data), APP=str(self.app)))
        self.enterContext(patch.dict(s.STATE, model=None, model_key=None, sync={}, errors=[]))
        self.enterContext(patch.dict(s.JOB, running=False, done=False, error=None, waiting=False))
        self.enterContext(patch.object(s, 'log'))
        self.enterContext(patch.object(s.servermode, 'supported', return_value=False))
        self.enterContext(patch.object(s.agent, 'info', return_value={'available': False}))


class Access(Portfolio):
    host = 'computer.example.ts.net'

    def enable(self):
        s.phone.remember(self.db, {**s.phone.address(self.host, 443), 'local_port': 8440})

    def test_both_modes_listen_on_loopback(self):
        config = self.tmp / 'config.json'
        config.write_text(json.dumps({'port': 8571, 'binds': ['0.0.0.0'], 'hosts': ['desktop']}))
        with patch.object(s.paths, 'CONFIG_PATH', str(config)), patch.object(s, 'DESKTOP', False):
            cfg = s._config()
            self.assertEqual(cfg['port'], 8571)
            self.assertEqual(cfg['binds'], ['127.0.0.1'])
            self.assertNotIn('desktop', cfg['hosts'])
        self.assertEqual(s.CONFIG['binds'], ['127.0.0.1'])
        self.assertEqual(request('/api/model', host=self.host)[0], 421)
        with patch.object(s.phone, 'served', return_value=[(self.host, 443, 8440)]):
            s.phone_start()
        self.assertFalse(s.phone.hosts(self.db))

    def test_direct_local_requests_only(self):
        self.enable()
        for key in ('X-Forwarded-Host', 'Forwarded', 'Tailscale-User-Login', 'X-Real-IP', 'Host'):
            self.assertEqual(request('/api/phone', {'action': 'allow_changes', 'on': True}, extra={key: 'test'})[0], 421)
        self.assertEqual(request('/api/agent', peer='192.0.2.1')[0], 421)
        self.assertEqual(request('/api/phone', {'action': 'allow_changes', 'on': True}, origin='https://elsewhere.test')[0], 403)
        self.assertFalse(s.phone.saved(self.db).get('allow_changes'))

    def test_local_grant_revocation_and_remote_limits(self):
        self.enable()
        remote = {'host': self.host}
        grant = {'action': 'allow_changes', 'on': True}
        self.assertEqual(request('/api/ping', **remote)[0], 200)
        for path in ['/recover', '/customize', '/static/recover.js', '/api/agent', '/api/agent/changes',
                     '/api/agent/file/image', '/api/agent/diff?id=1', '/api/update', '/api/bye']:
            self.assertEqual(request(path, **remote)[0], 403, path)
        for op in ['send', 'retry', 'apply', 'undo', 'stop', 'rename', 'delete', '']:
            self.assertEqual(request('/api/agent', {'action': op, 'shell': True}, **remote)[0], 403)
        for op in ['apply', 'check', 'dismiss']:
            self.assertEqual(request('/api/update', {'action': op}, **remote)[0], 403)
        self.assertIsNone(self.db.setting('agent'))
        self.assertEqual(request('/api/phone', grant, **remote)[0], 403)
        self.assertEqual(request('/api/phone', grant)[0], 200)
        self.assertEqual(request('/api/update', **remote)[0], 200)
        self.assertEqual(request('/recover', **remote)[0], 200)
        with patch.object(s.agent, 'undo_change', return_value={'ok': True}) as undo:
            self.assertEqual(request('/api/agent', {'action': 'undo', 'id': '1'}, **remote)[0], 200)
            undo.assert_called_once_with('1')
        for path in ['/api/quit', '/api/computer', '/api/servermode', '/api/phone']:
            self.assertEqual(request(path, grant, **remote)[0], 403)
        self.assertEqual(request('/api/phone', {**grant, 'on': False})[0], 200)
        self.assertEqual(request('/api/update', **remote)[0], 403)
        self.assertEqual(request('/api/update')[0], 200)

    def test_service_remote_setup_keeps_computer_details_private(self):
        self.enable()
        with patch.object(s, 'SERVICE', True), patch.object(s.phone, 'status', return_value={'installed': False}) as cli:
            code, info = request('/api/phone', host=self.host)
            self.assertEqual(code, 200)
            self.assertFalse(info['local'])
            self.assertFalse({'tailscale', 'alerts', 'served', 'seen', 'links', 'servermode'} & info.keys())
            cli.assert_not_called()
            info = request('/api/first-run', host=self.host)[1]
            self.assertFalse(info['folder'] or info['data_folder'] or info['manage'])
            s.agent.info.assert_not_called()
            info = request('/api/phone')[1]
            self.assertTrue(info['local'])
            cli.assert_called_once()

    def test_phone_sign_in_stays_on_requesting_device(self):
        self.enable()
        url = 'https://app.snaptrade.com/portal?test=1'
        with patch.object(s.webbrowser, 'open') as opened, patch.object(s.snaptrade, 'Client') as client:
            client.return_value.login_url.return_value = url
            os.environ.pop('BASIS_TEST', None)
            try:
                for service in (True, False):
                    with patch.object(s, 'SERVICE', service):
                        self.assertEqual(request('/api/snaptrade/connect', {}, host=self.host)[1]['url'], url)
                        self.assertEqual(request('/api/open', {'url': url}, host=self.host), (200, {'url': url, 'opened': False}))
                opened.assert_not_called()
                client.return_value.login_url.return_value = 'https://invalid.example/portal'
                self.assertEqual(request('/api/snaptrade/connect', {}, host=self.host)[0], 400)
            finally:
                os.environ['BASIS_TEST'] = '1'

    def test_failed_forget_stays_disabled_after_restart(self):
        self.enable()
        s.phone.allow_changes(self.db, True)
        rule = {self.host + ':443': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:8440'}}}}
        with patch.object(s.phone, '_web', return_value=rule), patch.object(s.phone, 'unserve', return_value=False):
            self.assertEqual(request('/api/phone', {'action': 'forget'})[0], 400)
            s.phone_start()
            s.phone.seen(self.db, 'iPhone', True)
            self.assertEqual(request('/api/ping', host=self.host)[0], 421)
            self.assertTrue(self.db.setting('phone')['disabled'])
        with patch.object(s.phone, '_web', side_effect=[rule, {}]), patch.object(s.phone, 'unserve', return_value=True) as off:
            s.phone.forget(self.db, 8440)
            off.assert_called_once_with(443)
        self.enable()
        self.assertFalse(s.phone.saved(self.db).get('allow_changes'))

    def test_tcp_and_public_addresses_are_not_reused(self):
        address = self.host + ':8443'
        raw = {'TCP': {'443': {'TCPForward': '127.0.0.1:9000'}, '8443': {'HTTPS': True}},
               'Web': {address: {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:8440'}}}},
               'AllowFunnel': {address: True}}
        with patch.object(s.phone, 'run', return_value=(0, json.dumps(raw))):
            sites = s.phone._web()
            self.assertEqual(s.phone.served(), [])
            for port in (443, 8443):
                self.assertTrue(s.phone._sites(sites, port))
                self.assertTrue(all(lp is None for _, lp in s.phone._sites(sites, port)))

    def test_unrelated_sites_are_untouched(self):
        for other in [{'Handlers': {'/': {'Proxy': 'http://127.0.0.1:84401'}}},
                      {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:8440'}, '/other': {'Text': 'ok'}}}]:
            self.enable()
            with patch.object(s.phone, '_web', return_value={self.host + ':443': other}), patch.object(s.phone, 'unserve') as off:
                with self.assertRaises(ValueError):
                    s.phone.forget(self.db, 8440)
                off.assert_not_called()
                self.assertFalse(s.phone.hosts(self.db))


class Uploads(Portfolio):
    def setUp(self):
        super().setUp()
        self.aid = self.db.x("INSERT INTO accounts(name, broker) VALUES('Example','test')")

    def test_failed_write_after_validation_cleans_up_its_own_copy(self):
        from fin import uploads
        payload = b'Symbol,Quantity\nABC,2\n'
        with patch.object(s.imports, '_import_positions', side_effect=ValueError('rejected')):
            with self.assertRaises(ValueError):
                s.imports.import_file(self.db, self.aid, 'statement.csv', payload)
        self.assertEqual(list((self.data / 'uploads').iterdir()), [])
        with self.assertRaises(ValueError):
            uploads.store('../outside.csv', payload)
        self.assertFalse((self.data / 'outside.csv').exists())

    def test_bad_statements_leave_no_file(self):
        bad = [b'bad input', b'Symbol,Quantity\n', b'Date (UTC),Label,Value,Balance,Fee,Txid\n',
               (','.join(s.imports.robinhood.FIELDS) + '\n').encode()]
        for body in bad:
            with self.assertRaises(ValueError):
                s.imports.import_file(self.db, self.aid, 'test.csv', body)
        self.assertEqual(self.db.q('SELECT * FROM imports'), [])
        self.assertFalse((self.data / 'uploads').exists())

    def test_all_formats_use_the_data_directory(self):
        bodies = [b'Symbol,Quantity\nABC,3\n', b'Date (UTC),Label,Value,Balance,Fee,Txid\n2025-05-05 00:00:00,test,100,100,0,example\n',
                  (','.join(s.imports.robinhood.FIELDS) + '\n05/05/2025,,,ABC,Test,Buy,3,1,-3\n').encode()]
        for payload in bodies:
            result = s.imports.import_file(self.db, self.aid, 'record.csv', payload)
            path = Path(self.db.one('SELECT stored FROM imports WHERE id=?', (result['import_id'],))['stored'])
            self.assertEqual(path.parent, self.data / 'uploads')
            self.assertEqual(path.read_bytes(), payload)
        self.assertFalse((self.app / 'data').exists())

    def test_migrate_old_statements_without_overwriting(self):
        from fin import uploads
        old = self.app / 'data' / 'uploads' / 'first.csv'
        old.parent.mkdir(parents=True)
        old.write_bytes(b'original')
        other, _ = uploads.store(old.name, b'existing')
        for undone in [0, 1]:
            self.db.x('INSERT INTO imports(account_id,stored,undone) VALUES(?,?,?)', (self.aid, str(old), undone))
        uploads.migrate()
        uploads.migrate()
        rows = self.db.q('SELECT stored,undone FROM imports ORDER BY id')
        self.assertEqual([r['undone'] for r in rows], [0, 1])
        self.assertEqual(rows[0]['stored'], rows[1]['stored'])
        self.assertEqual(Path(rows[0]['stored']).read_bytes(), b'original')
        self.assertEqual(Path(other).read_bytes(), b'existing')
        self.assertEqual(len(list((self.data / 'uploads').iterdir())), 2)
        self.assertFalse(old.exists())
        with patch.object(s.paths, 'DATA', str(self.app / 'data')):
            old.parent.mkdir(parents=True, exist_ok=True)
            old.write_bytes(b'server')
            uploads.migrate()
            self.assertEqual(old.read_bytes(), b'server')

    def test_interrupted_move_keeps_original(self):
        from fin import uploads
        old = self.app / 'data' / 'uploads' / 'copy.csv'
        old.parent.mkdir(parents=True)
        old.write_bytes(b'old')
        with patch.object(uploads, 'store', side_effect=OSError('disk full')), self.assertRaises(OSError):
            uploads.migrate()
        self.assertEqual(old.read_bytes(), b'old')
        uploads.migrate()
        self.assertEqual((self.data / 'uploads' / old.name).read_bytes(), b'old')


class Sync(Portfolio):
    def setUp(self):
        super().setUp()
        self.client = self.enterContext(patch.object(s.snaptrade, 'Client')).return_value
        self.client.c = {'last_sync': 'previous'}
        self.client.connections.return_value = []
        self.client.accounts.return_value = [{'id': 'first', 'institution_name': 'Sample', 'name': 'Account'}]
        self.client.balances.return_value = []
        self.client.positions.return_value = []
        self.client.activities.return_value = []
        self.enterContext(patch.object(s.snaptrade, 'save'))
        self.enterContext(patch.object(s.snaptrade.fx, 'fetch_now', return_value={}))
        self.match = self.enterContext(patch.object(s.reconcile, 'setup', return_value=[]))
        self.heal = self.enterContext(patch.object(s.reconcile, 'heal', return_value=[]))
        self.enterContext(patch.object(s, 'needed_symbols', return_value=({'accounts': [], 'positions': []}, [], [])))
        for name in ('history', 'profiles', 'dividends', 'ath', 'quotes'):
            self.enterContext(patch.object(s.sync, name))
        thread = self.enterContext(patch.object(s.threading, 'Thread'))
        thread.side_effect = lambda target, **kw: Mock(start=target)

    def test_no_success_means_no_setup_and_retry_works(self):
        for method in ('balances', 'positions', 'activities'):
            with self.subTest(method=method):
                fn = getattr(self.client, method)
                fn.side_effect = s.snaptrade.SnapError('temporarily unavailable')
                s.first_sync()
                self.assertFalse(s.JOB['done'] or s.JOB['running'] or s.setup_done())
                self.assertIn('No accounts could be read', s.JOB['error'])
                self.assertEqual(s.JOB['read'], 0)
                self.assertEqual(self.client.c['last_sync'], 'previous')
                self.assertFalse(self.db.setting('snap_reconciled'))
                self.assertFalse(self.db.setting(s.snaptrade.HISTORY_CHECKED))
                self.assertFalse(self.db.q('SELECT * FROM snap_snapshots'))
                self.match.assert_not_called()
                self.heal.assert_not_called()
                fn.side_effect = None
        s.first_sync()
        self.assertTrue(s.setup_done() and s.JOB['done'])
        self.assertEqual(self.db.setting('snap_reconciled'), ['first'])
        self.assertEqual(s.JOB['read'], 1)
        self.assertFalse(s.JOB['error'])

    def test_partial_success_matches_only_completed_account(self):
        self.client.accounts.return_value.append({'id': 'second', 'institution_name': 'Second', 'name': 'Other'})
        self.client.activities.side_effect = [[], s.snaptrade.SnapError('offline')]
        s.first_sync()
        self.assertEqual(s.JOB['read'], 1)
        self.assertIn('offline', s.JOB['error'])
        self.assertTrue(s.setup_done())
        self.assertEqual(self.db.setting('snap_reconciled'), ['first'])
        aid = self.db.one("SELECT account_id FROM snap_accounts WHERE snap_id='first'")['account_id']
        self.assertEqual(self.match.call_args.kwargs['only'], {aid})
        self.assertFalse(self.db.setting(s.snaptrade.HISTORY_CHECKED))

    def test_waiting_for_history_and_failed_retry(self):
        self.client.accounts.return_value[0]['sync_status'] = {'transactions': {'initial_sync_completed': False}}
        result = s.snaptrade.sync(self.db)
        self.assertEqual(result['completed'], [])
        self.assertTrue(result['loading'])
        s.after_sync(result)
        self.match.assert_not_called()
        self.client.balances.side_effect = [[], s.snaptrade.SnapError('offline')]
        with patch.object(s.time, 'sleep'):
            s.first_sync()
        self.assertFalse(s.JOB['done'] or s.JOB['waiting'] or s.setup_done())
        self.assertIn('offline', s.JOB['error'])

    def test_failed_refresh_preserves_existing_matching(self):
        self.db.set_setting('first_run', {'done': True})
        self.db.set_setting('snap_reconciled', ['first'])
        self.client.balances.side_effect = s.snaptrade.SnapError('offline')
        with patch.object(s, 'first_sync') as retry:
            code, result = request('/api/snaptrade/sync', {})
            self.assertEqual((code, result['accounts']), (200, 0))
            self.assertTrue(result['errors'])
            retry.assert_not_called()
        self.match.assert_not_called()
        self.heal.assert_not_called()
        self.assertTrue(s.setup_done())
        self.assertEqual(self.db.setting('snap_reconciled'), ['first'])


class Settings(Portfolio):
    def test_older_data_is_preserved_and_hidden(self):
        from smoke import left_over
        left_over(self.db.path)
        first = request('/api/setup')[1]['option_rules']
        self.assertNotIn('other_limit', first)
        self.assertEqual(first['symbols'], {'COST': {'no_puts': True}})
        self.assertNotIn('older_hour', request('/api/notes')[1]['alerts'])
        if s.push.AVAILABLE:
            self.assertNotIn('older_hour', request('/api/push')[1]['alerts'])
        self.assertNotIn('older_hour', request('/api/alerts', {'weekly': True, 'older_hour': 1})[1])
        self.assertEqual(self.db.setting('alerts')['older_hour'], 21)
        self.assertTrue(self.db.setting('alerts')['weekly'])
        self.assertEqual(request('/api/option-rules', {'symbols': {'cost': {'max_contracts': 2, 'another': False}}})[0], 200)
        self.assertEqual(s.option_rules()['symbols'], {'COST': {'max_contracts': 2}})
        request('/api/option-rules', {'symbols': {}})
        self.assertFalse(s.option_rules()['symbols'])
        self.assertEqual(self.db.setting('option_rules')['symbols'], {'COST': {'another': True}})
        self.assertEqual(self.db.setting('option_rules')['other_limit'], 100)
        self.assertEqual(request('/api/menu-pages', {'hidden': ['week']})[0], 200)
        self.assertIn('old-tab', self.db.setting('menu_hidden'))
        self.assertIn('week', self.db.setting('menu_hidden'))
        self.assertNotIn('doom', self.db.setting('menu_hidden'))
        self.assertEqual(self.db.one('SELECT name FROM older_rows')['name'], 'Sample')
        self.assertTrue(self.db.setting('older_on'))
        self.assertTrue(self.db.setting('bitcoin_on'))
        self.assertTrue(self.db.setting('sells_options'))


class Updates(Portfolio):
    def setUp(self):
        super().setUp()
        self.backups = self.tmp / 'backups'
        self.snapshots = self.backups / 'agent'
        self.manifest = self.app / 'MANIFEST.json'
        self.note = self.data / 'update.json'
        self.note.write_bytes(b'{"seen":true}')
        self.enterContext(patch.multiple(s.paths, BACKUPS=str(self.backups), MANIFEST=str(self.manifest)))
        self.enterContext(patch.multiple(s.agent, BASE=str(self.app), SNAPS=str(self.snapshots)))
        self.enterContext(patch.object(s.update.edition, 'NAME', 'free'))
        self.enterContext(patch.dict(s.update._state, latest='2.0.0', busy=False, error=None, asset='app', sums='sums'))
        self.old = {'server.py': b'old server', 'basis.pyw': b'launcher', 'web/retired.js': b'old js',
                    'README.md': b'readme', 'VERSION': b'1.0.0\n', 'web/fonts/sample.txt': b'font note'}
        self.new = {'server.py': b'new server', 'basis.pyw': b'new launcher', 'web/added.js': b'added js',
                    'README.md': b'new readme', 'VERSION': b'2.0.0\n', 'web/fonts/sample.txt': b'changed font note'}
        for name in s.update.release.REQUIRED:
            self.new.setdefault(name, b'release file')
        for rel, data in self.old.items():
            p = self.app / rel
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_bytes(data)
        self.manifest.write_bytes(self.inventory(self.old))
        (self.app / 'README.md').write_bytes(b'user edit')
        (self.app / 'web/private.txt').write_bytes(b'personal')
        self.initial = self.contents()

    @staticmethod
    def inventory(files):
        return json.dumps({'version': files['VERSION'].decode().strip(),
                           'files': {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}}).encode()

    def contents(self):
        return {p.relative_to(self.app).as_posix(): p.read_bytes() for p in self.app.rglob('*')
                if p.is_file() and 'kept' not in p.parts}

    def install(self, restart):
        s.update._install(self.new, self.inventory(self.new), '2.0.0', s.agent.snapshot, restart)

    def test_customization_waits_for_update(self):
        with patch.dict(s.update._state, busy=True):
            with self.assertRaisesRegex(ValueError, 'Wait for the update'):
                s.post_action('/api/agent', {'action': 'undo'})
        with patch.dict(s.agent._run, busy=True):
            with self.assertRaisesRegex(ValueError, 'Claude is working'):
                s.post_action('/api/update', {'action': 'apply'})

    def test_snapshot_index_and_legacy_backup(self):
        sid, sid2 = s.agent.snapshot(), s.agent.snapshot()
        self.assertNotEqual(sid, sid2)
        names = [p.name.casefold() for p in (self.snapshots / sid).iterdir()]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn('snapshot-index.json', names)
        self.assertEqual((self.snapshots / sid / 'MANIFEST.json').read_bytes(), self.initial['MANIFEST.json'])
        self.manifest.write_bytes(b'broken')
        self.assertEqual(s.agent.changes(sid), [{'file': 'MANIFEST.json', 'what': 'changed'}])
        note = self.app / 'web/fonts/sample.txt'
        note.write_bytes(b'new note')
        self.assertIn({'file': 'web/fonts/sample.txt', 'what': 'changed'}, s.agent.changes(sid))
        s.agent.undo(sid)
        self.assertEqual(self.contents(), self.initial)
        legacy = self.snapshots / '20250101-000000'
        legacy.mkdir()
        index = {'id': legacy.name, 'files': {'README.md': 'old'}}
        (legacy / 'manifest.json').write_text(json.dumps(index))
        self.assertEqual(s.agent._manifest(legacy.name), index['files'])
        with self.assertRaises((OSError, ValueError)):
            s.agent.undo(legacy.name)
        self.assertEqual(self.contents(), self.initial)

    def test_failures_restore_files_manifest_and_update_note(self):
        replace = os.replace
        for target in ('basis.pyw', 'web/fonts/sample.txt', 'MANIFEST.json', 'update.json'):
            with self.subTest(target=target):
                path = self.note if target == 'update.json' else self.app / target
                def write(tmp, dst):
                    if Path(dst).resolve() == path.resolve():    # Windows may write the folder in its short form
                        raise PermissionError('read only')
                    replace(tmp, dst)
                with patch.object(os, 'replace', side_effect=write), self.assertRaises(PermissionError):
                    self.install(Mock())
                self.assertEqual(self.contents(), self.initial)
                self.assertEqual(self.note.read_bytes(), b'{"seen":true}')

    def test_restart_request_failure_and_failed_boot(self):
        with self.assertRaises(OSError):
            self.install(Mock(side_effect=OSError('no restart')))
        self.assertEqual(self.contents(), self.initial)
        restarted = Mock()
        self.install(restarted)
        sid = restarted.call_args.args[0]
        self.assertEqual((self.app / 'server.py').read_bytes(), b'new server')
        self.assertEqual((self.app / 'kept' / sid / 'README.md').read_bytes(), b'user edit')
        self.assertFalse((self.app / 'web/retired.js').exists())
        self.assertEqual(json.loads(self.note.read_bytes())['to'], '2.0.0')
        s.agent.undo_cli(sid, failed=True)
        self.assertEqual(self.contents(), self.initial)
        self.assertEqual(self.note.read_bytes(), b'{"seen":true}')

    def test_complete_package_and_checksum_rejection(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as archive:
            for name, data in self.new.items():
                archive.writestr(name, data)
            archive.writestr('MANIFEST.json', self.inventory(self.new))
        blob = buf.getvalue()
        sums = (hashlib.sha256(blob).hexdigest() + '  basis-2.0.0-app.zip').encode()
        restart = Mock()
        with patch.object(s.update.threading, 'Thread', side_effect=lambda target, **kw: Mock(start=target)), \
                patch.object(s.update, '_get', side_effect=[blob, b'bad', blob, sums]):
            s.update.apply(s.agent.snapshot, restart)
            restart.assert_not_called()
            self.assertIn('checksum', s.update._state['error'])
            self.assertEqual(self.contents(), self.initial)
            s.update.apply(s.agent.snapshot, restart)
        self.assertIsNone(s.update._state['error'])
        restart.assert_called_once()
        self.assertEqual(self.manifest.read_bytes(), self.inventory(self.new))

    def test_headless_service_rolls_back_bad_restart(self):
        launcher = runpy.run_path(str(ROOT / 'basis.pyw'), run_name='basis_test')
        scope = launcher['main'].__globals__
        first, broken, recovered = Mock(), Mock(), Mock()
        first.poll.return_value = 75
        broken.poll.return_value = 3
        recovered.poll.return_value = 0
        start = Mock(side_effect=[first, broken, recovered])
        undo = Mock()
        restart_file = self.data / 'restart.json'
        restart_file.write_text('{"snap":"123-45"}')
        with patch.dict(scope, SERVICE=True, WIN=False, RUN=str(self.data / 'run.json'), RESTART=str(restart_file),
                        status=Mock(return_value=None), start_server=start, wait_up=Mock(side_effect=[True, False, True]),
                        log=Mock(), undo=undo), patch.object(sys, 'argv', ['basis.pyw', '--no-window', '--port', '8571']), \
                patch.object(scope['time'], 'sleep'), patch.object(scope['proc'], 'kill_tree') as kill, \
                patch('signal.signal'), patch.dict(os.environ, FIN_SERVICE='1'):
            self.assertFalse(s.update.supported())
            with patch.dict(os.environ, FIN_LAUNCHED='1'):
                self.assertTrue(s.update.supported())
            self.assertEqual(launcher['main'](), 0)
        self.assertEqual(start.call_count, 3)
        undo.assert_called_once_with('123-45')
        kill.assert_called_once_with(broken)


class Release(unittest.TestCase):
    def setUp(self):
        import build_release
        self.b = build_release
        temp = tempfile.TemporaryDirectory(dir=home)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dist = self.root / 'dist'
        self.enterContext(patch.multiple(self.b, ROOT=str(self.root), DIST=str(self.dist)))
        self.names = set(self.b.TOP) | set(self.b.release.REQUIRED) | {self.b.INSTALLER, 'web/fonts/OFL.txt'}
        for name in self.names | {'web/untracked.js', 'fin/temp.json', 'data/private.json'}:
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes((ROOT / name).read_bytes() if (ROOT / name).is_file() else b'local only')

    def test_git_allowlist_and_linux_archive(self):
        listed = b'\0'.join(os.fsencode(name) for name in self.names | {'data/private.json'}) + b'\0'
        with patch.object(subprocess, 'check_output', return_value=listed) as git, patch.object(sys, 'argv', ['build_release.py']):
            version = self.b.main()
            self.assertIn('ls-files', git.call_args.args[0])
        with zipfile.ZipFile(self.dist / f'basis-{version}-app.zip') as z:
            names = set(z.namelist())
            self.assertEqual(names, self.names - {self.b.INSTALLER} | {'MANIFEST.json'})
            text = z.read('web/fonts/OFL.txt').decode()
            for line in ['IBM Corp.', 'SIL OPEN FONT LICENSE Version 1.1', 'PERMISSION & CONDITIONS', 'TERMINATION', 'DISCLAIMER']:
                self.assertIn(line, text)
        with tarfile.open(self.dist / 'Basis-Linux.tar.gz') as tar:
            self.assertIn('basis/app/web/fonts/OFL.txt', tar.getnames())
            self.assertTrue(tar.getmember('basis/install.sh').mode & 0o100)
            self.assertNotIn('basis/app/web/untracked.js', tar.getnames())

    def test_missing_git_uses_only_shipped_manifest(self):
        with patch.object(subprocess, 'check_output', side_effect=FileNotFoundError()):
            with self.assertRaises(RuntimeError):
                self.b.files()
            (self.root / 'MANIFEST.json').write_text(json.dumps({'files': {'web/app.js': 'listed', '../web/no.js': 'bad'}}))
            self.assertEqual(self.b.files(), ['web/app.js'])
            (self.root / 'MANIFEST.json').write_text('broken')
            with self.assertRaises(RuntimeError):
                self.b.files()

    def test_no_symlinks_in_release(self):
        path = self.root / 'web' / 'link.js'
        try:
            path.symlink_to(self.root / 'web' / 'untracked.js')
        except OSError:
            self.skipTest('Creating links is disabled on this machine')
        self.assertEqual(self.b.files({'web/link.js'}), [])


class WindowsSettings(Portfolio):
    def setUp(self):
        super().setUp()
        self.sm = s.servermode
        self.before = {'sleep': 1900, 'hibernate': 3600, 'lid': 1}
        self.awake = dict.fromkeys(self.before, 0)
        self.scheme = '12345678-1234-1234-1234-123456789abc'
        self.enterContext(patch.object(self.sm, 'supported', return_value=True))
        self.active = self.enterContext(patch.object(self.sm, 'active_scheme', return_value=self.scheme))
        self.power = self.enterContext(patch.object(self.sm, 'read_power', return_value=self.before))
        self.policy = self.enterContext(patch.object(self.sm, 'read_update_policy', return_value=None))
        self.signin = self.enterContext(patch.object(self.sm, 'signin_value', return_value=['older startup', 1]))
        self.write_signin = self.enterContext(patch.object(self.sm, 'set_signin'))
        self.elevate = self.enterContext(patch.object(self.sm, 'elevated', return_value=0))
        self.enterContext(patch.object(self.sm, 'edition', return_value='Pro'))
        self.enterContext(patch.object(self.sm, 'power_source', return_value='ac'))

    def test_unreadable_original_is_never_overwritten(self):
        self.power.return_value = {**self.before, 'sleep': None}
        with self.assertRaises(ValueError):
            self.sm.turn_on(self.db)
        self.elevate.assert_not_called()
        self.write_signin.assert_not_called()
        self.assertFalse(self.sm.state(self.db))

    def test_decline_and_command_error_are_different(self):
        self.elevate.return_value = self.sm.DECLINED
        self.assertTrue(self.sm.turn_on(self.db)['declined'])
        self.assertFalse(self.sm.state(self.db))
        def fail(script):
            self.assertEqual(self.sm.state(self.db)['saved']['power'], self.before)
            self.assertIn('$LASTEXITCODE', script)
            self.assertNotIn('exit /b 0', script)
            return 9
        self.elevate.side_effect = fail
        with self.assertRaisesRegex(ValueError, 'error 9'):
            self.sm.turn_on(self.db)
        self.assertTrue(self.sm.state(self.db)['pending'])
        self.assertFalse(self.sm.on(self.db))
        self.write_signin.assert_not_called()
        self.elevate.side_effect = None
        self.elevate.return_value = 0
        self.sm.turn_off(self.db)
        self.write_signin.assert_called_once_with(['older startup', 1])
        self.assertNotIn('saved', self.sm.state(self.db))

    def test_success_reports_require_verified_changes(self):
        with self.assertRaisesRegex(ValueError, 'did not keep'):
            self.sm.turn_on(self.db)
        self.assertTrue(self.sm.status(self.db)['pending'])
        self.assertFalse(self.sm.on(self.db))
        self.elevate.return_value = self.sm.DECLINED
        self.assertTrue(self.sm.turn_off(self.db)['declined'])
        self.assertEqual(self.sm.state(self.db)['saved']['power'], self.before)

    def test_restore_original_plan_without_switching_the_new_plan(self):
        from fin import maintenance
        self.power.side_effect = [self.before, self.awake, self.awake]
        self.policy.side_effect = [None, 1, 1]
        self.assertTrue(self.sm.turn_on(self.db)['on'])
        self.power.side_effect = self.policy.side_effect = None
        self.active.return_value = '00000000-0000-0000-0000-000000000000'
        maintenance.prepare_uninstall(self.db)
        command = self.elevate.call_args.args[0]
        self.assertIn(self.scheme, command)
        self.assertIn('STANDBYIDLE 1900', command)
        self.assertNotIn('/setactive', command)
        self.assertIn('delete', command)
        self.write_signin.assert_called_with(['older startup', 1])
        self.assertFalse(self.sm.on(self.db))

    def test_older_incomplete_backup_restores_only_known_values(self):
        from fin import maintenance
        saved = {'power': {**self.before, 'lid': None}, 'update': None}
        self.db.set_setting('server_mode', {'on': True, 'saved': saved})
        warning = maintenance.prepare_uninstall(self.db)
        self.assertIn('lid', warning)
        self.assertEqual(self.sm.state(self.db)['legacy_saved'], saved)
        command = self.elevate.call_args.args[0]
        self.assertNotIn('LIDACTION', command)
        self.assertIn('STANDBYIDLE 1900', command)
        self.assertFalse(self.sm.on(self.db))

    def test_declined_uninstall_retains_recovery_state(self):
        from fin import maintenance
        saved = {'on': True, 'saved': {'power': self.before, 'update': None}}
        self.db.set_setting('server_mode', saved)
        self.elevate.return_value = self.sm.DECLINED
        with self.assertRaises(ValueError):
            maintenance.prepare_uninstall(self.db)
        self.assertEqual(self.sm.state(self.db), saved)
        self.write_signin.assert_not_called()


class LinuxInstall(Portfolio):
    def test_cron_only_job_and_mixed_jobs(self):
        from fin import maintenance
        app = '/home/sample space/app'
        job = f'@reboot cd "{app}" && python3 server.py # basis'
        other = b'@daily /something\n@reboot other # basis\n'
        for keep in [b'', other]:
            read = subprocess.CompletedProcess([], 0, stdout=keep + job.encode() + b'\n', stderr=b'')
            with patch.object(subprocess, 'run', return_value=read) as proc:
                maintenance.update_cron(app)
                proc.assert_called_with(['crontab', '-'], input=keep, check=True)
        with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, stderr=b'permission denied')) as proc:
            with self.assertRaises(OSError):
                maintenance.update_cron(app, job)
            proc.assert_called_once()

    def test_uninstall_only_removes_the_saved_site(self):
        from fin import maintenance
        host = 'test.example.ts.net'
        s.phone.remember(self.db, {**s.phone.address(host, 8443), 'local_port': 8440})
        def site(port):
            return {'Handlers': {'/': {'Proxy': f'http://127.0.0.1:{port}'}}}
        other = {host + ':443': site(9000), host + ':8444': site(8440)}
        current = {**other, host + ':8443': site(8440)}
        with patch.object(s.phone, '_web', side_effect=[current, other]), patch.object(s.phone, 'unserve', return_value=True) as off:
            maintenance.prepare_uninstall(self.db, 8440)
            off.assert_called_once_with(8443)
        self.assertFalse(s.phone.hosts(self.db))
        self.assertTrue(Path(self.db.path).exists())

    def test_install_paths_and_prompt(self):
        script = (ROOT / 'packaging/linux/install.sh').read_text(encoding='utf-8')
        self.assertIn('[ -t 0 ] || return 1', script)
        self.assertIn('ask "Set up phone access', script)
        self.assertNotIn('serve --https=', script)
        self.assertEqual(script.count('--no-window --port'), 4)
        self.assertIn('maintenance migrate "$APP"', script)
        self.assertIn('maintenance uninstall "$PORT"', script)
        self.assertNotIn('grep -v', script)


class PageRequests(Portfolio):
    def test_rates_by_account(self):
        left, right = [request('/api/account', {'name': 'Brokerage', 'margin': True})[1]['id'] for _ in range(2)]
        for aid, field, rates in [(left, 'overrides', {'AAA': 50}), (right, 'rates', {'AAA': 20, 'BBB': 0})]:
            code, reply = request('/api/maintenance', {'account_id': aid, field: rates})
            self.assertEqual(code, 200, reply)
            self.assertEqual(reply['rates'], len(rates))
        self.assertEqual(request('/api/maintenance', {'account_id': right, 'rates': {'AAA': ''}})[0], 200)
        self.assertEqual(request('/api/setup')[1]['maintenance_by_account'],
                         {str(left): {'AAA': 50}, str(right): {'BBB': 0}})

    def test_one_match_and_all(self):
        rows = [{'account_id': aid, 'symbol': 'AAA'} for aid in (11, 22)]
        with patch.object(s, 'snap_state', return_value={'diffs': rows, 'suspicious': False}), \
                patch.object(s.reconcile, 'apply') as apply:
            self.assertEqual(request('/api/snaptrade/match', {'symbol': 'AAA'})[0], 400)
            self.assertEqual(request('/api/snaptrade/match', rows[1]), (200, {'changed': 1}))
            apply.assert_called_once_with(self.db, 22, rows[1], 'SnapTrade')
            self.assertEqual(request('/api/snaptrade/match', {}), (200, {'changed': 2}))

    def test_debt_and_account_kinds(self):
        for kind in ['401(k)', 'HSA']:
            self.assertEqual(request('/api/account', {'name': kind, 'kind': kind})[0], 200)
        kinds = {a['name']: a['kind'] for a in request('/api/setup')[1]['accounts']}
        self.assertEqual([kinds['401(k)'], kinds['HSA']], ['401k', 'hsa'])
        row = request('/api/manual', {'label': 'Balance', 'value': 350, 'cost': 75, 'liability': True})[1]
        self.assertEqual(request('/api/model')[1]['manual_total'], -350)
        self.assertEqual(request('/api/manual', {**row, 'liability': False})[0], 200)
        self.assertEqual(request('/api/model')[1]['manual_total'], 350)
        self.assertEqual(request('/api/setup')[1]['manual'][0]['cost'], 75)


class PublicPages(Portfolio):
    def test_large_change_note_has_portable_day(self):
        dates = ['2025-04-01', '2025-04-02', '2025-04-03']
        history = {'dates': dates, 'value': [100, 500, 501], 'flow': [0, 0, 0]}
        prices = s.analytics.Prices(self.db, set())
        result = s.analytics._performance(history, prices, dates[-1])
        self.assertEqual(result['odd'], [dates[1]])
        self.assertIn(' 2, 2025', result['note'])

    def test_free_euphoria_cycles(self):
        e = s.euphoria
        score = [65, 71, 83, 60, 52, 72, 75]
        u = {'days': [f'2025-07-0{i}' for i in range(1, 8)], 'spx': [100] * 7, 'total': score, 'first': 0,
             'scores': {k: score for k, *_ in e.COMPONENTS}, 'raw': {k: score for k, *_ in e.COMPONENTS}}
        rows = e._cycle_rows(u, [{'start': 1, 'peak': 2, 'score': 83, 'era': True, 'version': 3, 'end': 4},
                                 {'start': 5, 'peak': 6, 'score': 75, 'era': False, 'version': 3}])
        self.assertEqual(rows[0]['peak_date'], '2025-07-03')
        self.assertTrue(rows[1]['open'])
        self.assertTrue(all('next_doom' not in row for row in rows))
        self.assertTrue(callable(s.options.Menu.build))
        self.assertTrue(callable(s.euphoria.summary))

    def test_ui_targets_and_license(self):
        js = (ROOT / 'web/app.js').read_text(encoding='utf-8')
        notes = (ROOT / 'web/whatsnew.js').read_text(encoding='utf-8')
        self.assertIn("card: 'Upload a statement'", notes)
        self.assertIn("card('Upload a statement'", js)
        self.assertIn("'Upload a statement': 'data'", js)
        self.assertIn('signInLink(W.portal)', js)
        self.assertIn('Allow program changes from other devices', js)
        self.assertIn('Euphoria Dashboard', js)
        self.assertIn('Bitcoin', js)
        self.assertTrue((ROOT / 'web/fonts/OFL.txt').is_file())
        history = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        self.assertEqual([x for x in history.splitlines() if x.startswith('## ')],
                         [f'## 1.0.{i}' for i in range(11, -1, -1)])
        self.assertNotIn('docs/img/home.png', (ROOT / 'README.md').read_text(encoding='utf-8'))


class SlowSources(unittest.TestCase):
    def test_nasdaq_that_hangs(self):
        """Two symbols without an answer end the round, and nothing is marked as read."""
        import urllib.error
        from fin import market, sync
        db = Mock()
        db.one.return_value = None
        hang = Mock(side_effect=TimeoutError())
        with patch.object(market.urllib.request, 'urlopen', hang), patch.object(sync.time, 'sleep'):
            self.assertIsNone(market.nasdaq_dividends('AAPL'))
            hang.reset_mock()
            self.assertEqual(sync.dividends(db, ['AAPL', 'MSFT', 'KO', 'PEP'], log=Mock()), 0)
        self.assertEqual(hang.call_count, 2)
        db.x.assert_not_called()
        refused = urllib.error.HTTPError('u', 404, 'no', {}, None)
        with patch.object(market.urllib.request, 'urlopen', side_effect=refused):
            self.assertEqual(market.nasdaq_dividends('AAPL'), [])


if __name__ == '__main__':
    unittest.main()
