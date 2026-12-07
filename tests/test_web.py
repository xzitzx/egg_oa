import http.client
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import patch

import app
import auth


class WebEntry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / 'ledger.db'
        self.creds = dict(username='clerk', password='test password')

    @contextmanager
    def running(self, public=None):
        server = app.make_server(self.path, 0, public_origin=public)
        self.assertEqual(server.server_address[0], '127.0.0.1')
        self.port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def request(self, path, data=None, cookie=None, **headers):
        if cookie:
            headers['Cookie'] = cookie
        if data is not None:
            headers['Content-Type'] = 'application/json'
        with closing(http.client.HTTPConnection('127.0.0.1', self.port, timeout=8)) as client:
            client.request('GET' if data is None else 'POST', path,
                           None if data is None else json.dumps(data).encode(), headers)
            response = client.getresponse()
            body = response.read()
            if response.headers.get_content_type() == 'application/json':
                body = json.loads(body)
            return response.status, response.headers, body

    def login(self, **headers):
        status, response, body = self.request('/api/login', self.creds, **headers)
        self.assertEqual(status, 200, body)
        value = response['Set-Cookie']
        for attr in ('egg_session=', 'HttpOnly', 'SameSite=Lax', 'Path=/'):
            self.assertIn(attr, value)
        self.assertEqual('Secure' in value, 'Origin' in headers)
        return value.split(';')[0]

    def cli(self, *args, password=None):
        env = os.environ.copy()
        env.pop('EGG_ADMIN_PASSWORD', None)
        if password is not None:
            env['EGG_ADMIN_PASSWORD'] = password
        return subprocess.run([sys.executable, app.__file__, *args], text=True, capture_output=True, env=env, timeout=10)

    def test_public_health_and_denied_routes(self):
        with self.running():
            self.assertIn('鸡蛋进销台账', self.request('/')[2].decode())
            with patch.object(app.ledger, 'snapshot', side_effect=AssertionError('探活不能读取业务数据')):
                status, _, data = self.request('/api/health')
                self.assertEqual((status, data), (200, {'status': 'ok'}))
            for path, payload in [('state', None), ('overview', None), ('statement', None), ('backup', None),
                                  ('opening', {}), ('password', {}), ('logout', {}), ('unknown', None)]:
                with self.subTest(path=path):
                    status, _, data = self.request('/api/' + path, payload, cookie='egg_session=invalid')
                    self.assertEqual(status, 401)
                    self.assertEqual(set(data), {'error'})
            status, _, data = self.request('/api/login', self.creds)
            self.assertEqual(status, 401)
            self.assertIn('init-user', data['error'])

    def test_https_proxy_reads_and_posts_for_configured_site(self):
        auth.init_user(self.path, **self.creds)
        host = 'ledger.example.test'
        origin = 'https://' + host
        with self.running(origin):
            good = {'Host': host, 'Origin': origin}
            self.assertEqual(self.request('/api/login', self.creds, Host=host)[0], 403)
            cookie = self.login(**good)
            self.assertIsNone(self.request('/api/state', cookie=cookie, Host=host)[2]['opening'])
            payload = dict(date=date.today().isoformat(), qty=10, mode='total', cost='5', balances=[], token='windows-entry')
            for headers in ({'Host': host}, {'Host': host, 'Origin': 'https://other.example.test'},
                            {'Host': 'other.example.test', 'Origin': origin}):
                self.assertEqual(self.request('/api/opening', payload, cookie, **headers)[0], 403)
            self.assertEqual(self.request('/api/backup', cookie=cookie, Host=host, Origin='https://other.test')[0], 403)
            self.assertEqual(self.request('/api/opening', payload, cookie, **good)[0], 200)
            self.assertEqual(self.request('/api/state', cookie=cookie, Host=host)[2]['opening']['qty'], 10)

    def test_rate_limit_and_trusted_forwarded_address(self):
        auth.init_user(self.path, **self.creds)
        bad = dict(self.creds, password='wrong')
        for public in (None, 'https://ledger.example.test'):
            with self.running(public):
                headers = {'Host': 'ledger.example.test', 'Origin': public} if public else {}
                for i in range(5):
                    headers['X-Forwarded-For'] = f'192.0.2.{i}, 198.51.100.1'
                    status, response, _ = self.request('/api/login', bad, **headers)
                    self.assertEqual(status, 401 if i < 4 else 429)
                self.assertTrue(0 < int(response['Retry-After']) <= 900)
                self.assertEqual(self.request('/api/login', self.creds, **headers)[0], 429)
                headers['X-Forwarded-For'] = '198.51.100.2'
                self.assertEqual(self.request('/api/login', self.creds, **headers)[0], 200 if public else 429)

    def test_password_logout_expiry_and_replay(self):
        auth.init_user(self.path, **self.creds)
        with self.running():
            current, other = self.login(), self.login()
            data = dict(current_password='wrong', new_password='replacement')
            self.assertEqual(self.request('/api/password', data, current)[0], 400)
            self.assertEqual(self.request('/api/state', cookie=other)[0], 200)
            data['current_password'] = self.creds['password']
            self.assertEqual(self.request('/api/password', data, current)[0], 200)
            self.assertEqual(self.request('/api/state', cookie=other)[0], 401)
            self.assertEqual(self.request('/api/login', self.creds)[0], 401)
            self.assertEqual(self.request('/api/login', dict(self.creds, password='replacement'))[0], 200)
            status, headers, _ = self.request('/api/logout', {}, current)
            self.assertEqual(status, 200)
            self.assertIn('Max-Age=0', headers['Set-Cookie'])
            self.assertEqual(self.request('/api/state', cookie=current)[0], 401)
            self.creds['password'] = 'replacement'
            token = self.login()
            with closing(sqlite3.connect(self.path)) as conn, conn:
                conn.execute('UPDATE sessions SET expires_at=0')
            self.assertEqual(self.request('/api/overview', cookie=token)[0], 401)

    def test_open_confirm_restart_and_download(self):
        auth.init_user(self.path, **self.creds)
        with self.running():
            cookie = self.login()
            payload = dict(date=date.today().isoformat(), qty=180, mode='average', cost='0.40', balances=[], token='open-example')
            self.assertEqual(self.request('/api/opening', payload, cookie)[0], 200)
            purchase = dict(date=date.today().isoformat(), boxes=1, box_price='12', freight='0', token='purchase-example')
            self.assertEqual(self.request('/api/purchase', purchase, cookie)[0], 200)
        with self.running():
            status, _, state = self.request('/api/state', cookie=cookie)
            self.assertEqual(status, 200)
            self.assertTrue(state['supports_refunds'])
            self.assertEqual(state['opening']['value'], 7200)
            self.assertEqual(self.request('/api/state', cookie=cookie, Host='other.example.test')[0], 403)
            status, headers, raw = self.request('/api/backup', cookie=cookie)
            self.assertEqual((status, headers['Content-Type']), (200, 'application/x-sqlite3'))
            self.assertRegex(headers['Content-Disposition'], r'^attachment; filename=".*\d.*\.sqlite3"$')
            download = self.folder / 'download.sqlite3'
            download.write_bytes(raw)
            with closing(sqlite3.connect(download)) as conn:
                self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone(), ('ok',))
                self.assertEqual(conn.execute('SELECT kind,qty FROM docs').fetchall(), [('purchase', 360)])

    def test_cli_init_reset_backup_and_invalid_inputs(self):
        args = ('init-user', '--db', str(self.path), '--username', self.creds['username'])
        bad = self.cli(*args, password='short')
        self.assertNotEqual(bad.returncode, 0)
        self.assertNotIn('Traceback', bad.stderr)
        first = self.cli(*args, password=self.creds['password'])
        self.assertEqual(first.returncode, 0, first.stderr)
        with self.running():
            cookie = self.login()
            reset = self.cli(*args, password='new password')
            self.assertEqual(reset.returncode, 0, reset.stderr)
            self.assertEqual(self.request('/api/state', cookie=cookie)[0], 401)
        dest = self.folder / 'backups'
        backup = ('backup', '--dir', str(dest), '--keep', '2', '--db')
        for _ in range(3):
            run = self.cli(*backup, str(self.path))
            self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(len(list(dest.glob('*.sqlite3'))), 2)
        missing = self.folder / 'missing.db'
        self.assertNotEqual(self.cli(*backup, str(missing)).returncode, 0)
        self.assertFalse(missing.exists())

    def test_interactive_password_uses_getpass(self):
        with patch.dict(os.environ, clear=True), patch('getpass.getpass', return_value='interactive pass') as prompt:
            app.main(['init-user', '--db', str(self.path)])
            prompt.assert_called()
        self.assertTrue(auth.login(self.path, 'admin', 'interactive pass', 'local'))
