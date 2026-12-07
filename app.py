"""本机鸡蛋进销台账。运行 python3 app.py 后在浏览器打开启动地址。"""
import argparse
import getpass
import ipaddress
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import date, datetime, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import auth
import db
import ledger
from reports import overview, statement

ROOT = Path(__file__).resolve().parent
STATIC = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
          '/style.css': ('style.css', 'text/css'), '/forms.js': ('forms.js', 'text/javascript')}
ACTIONS = {'store', 'store_delete', 'store_archive', 'pack', 'pack_delete', 'opening', 'rule',
           'purchase', 'delivery', 'payment', 'return', 'refund'}


class Handler(BaseHTTPRequestHandler):
    def response_headers(self, status, mime, length, headers=None):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(length))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()

    def send_body(self, status, mime, body, headers=None):
        self.response_headers(status, mime + '; charset=utf-8', len(body), headers)
        self.wfile.write(body)

    def json_response(self, status, data, headers=None):
        self.send_body(status, 'application/json', json.dumps(data, ensure_ascii=False).encode(), headers)

    def require_session(self):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get('Cookie', ''))
        except CookieError:
            pass
        item = cookies.get('egg_session')
        if not item or not auth.valid_session(self.server.db_path, item.value):
            raise auth.AuthError(401, '请先登录')
        return item.value

    def session_cookie(self, token):
        cookie = SimpleCookie()
        cookie['egg_session'] = token
        item = cookie['egg_session']
        item['httponly'] = True
        item['samesite'] = 'Lax'
        item['path'] = '/'
        item['max-age'] = auth.SESSION_SECONDS if token else 0
        if self.server.public_origin:
            item['secure'] = True
        return {'Set-Cookie': item.OutputString()}

    def client_ip(self):
        peer = self.client_address[0]
        if self.server.public_origin and self.headers.get('Origin') == self.server.public_origin and ipaddress.ip_address(peer).is_loopback:
            last = self.headers.get('X-Forwarded-For', '').rsplit(',', 1)[-1].strip()
            try:
                return str(ipaddress.ip_address(last))
            except ValueError:
                pass
        return peer

    def send_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            name = datetime.now(timezone.utc).strftime('egg-ledger-%Y%m%dT%H%M%SZ.sqlite3')
            file = Path(directory) / name
            db.backup_database(self.server.db_path, file)
            with file.open('rb') as snapshot:
                self.response_headers(200, 'application/x-sqlite3', file.stat().st_size,
                                      {'Content-Disposition': f'attachment; filename="{name}"'})
                shutil.copyfileobj(snapshot, self.wfile)


    def allowed_site(self):
        hosts = {f'{name}:{self.server.server_port}' for name in ('127.0.0.1', 'localhost')}
        if self.server.server_port == 80:
            hosts.update(('localhost', '127.0.0.1'))
        host = self.headers.get('Host', '').lower()
        origin = self.headers.get('Origin')
        if host in hosts and origin in (None, 'http://' + host):
            return True
        public = self.server.public_origin
        if public != 'https://' + host.removesuffix(':443'):
            return False
        return origin == public or (self.command == 'GET' and origin is None)

    def do_GET(self):
        if not self.allowed_site():
            return self.json_response(403, {'error': '请使用配置的台账地址访问'})
        url = urlsplit(self.path)
        if url.path in STATIC:
            file, mime = STATIC[url.path]
            return self.send_body(200, mime, (ROOT / 'static' / file).read_bytes())
        try:
            if url.path == '/api/health':
                with closing(db.connect(self.server.db_path.as_uri() + '?mode=rw', uri=True)) as conn:
                    conn.execute('SELECT 1').fetchone()
                return self.json_response(200, {'status': 'ok'})
            if url.path.startswith('/api/'):
                self.require_session()
            if url.path == '/api/backup':
                return self.send_backup()
            if url.path not in ('/api/state', '/api/overview', '/api/statement'):
                return self.json_response(404, {'error': '找不到页面'})
            state = ledger.snapshot(self.server.db_path)
            state['today'] = date.today().isoformat()
            state['supports_refunds'] = True
            state['supports_delivery_prices'] = True
            if url.path == '/api/state':
                return self.json_response(200, state)
            params = parse_qs(url.query)
            store = params.get('store', [''])[0]
            store_id = int(store) if store else None
            if url.path == '/api/overview':
                result = overview(state, params.get('from', [''])[0], params.get('to', [''])[0], store_id)
            else:
                result = statement(state, store_id, params.get('day', [''])[0])
            result['snapshot'] = state
            self.json_response(200, result)
        except auth.AuthError as error:
            self.json_response(error.status, {'error': str(error)})
        except (BrokenPipeError, ConnectionResetError):
            return
        except (TypeError, ValueError) as error:
            self.json_response(400, {'error': str(error)})
        except (OSError, sqlite3.Error):
            self.json_response(503, {'error': '数据库暂时无法读取，请重试'})

    def do_POST(self):
        if not self.allowed_site():
            return self.json_response(403, {'error': '请从台账页面提交'})
        path = urlsplit(self.path).path
        if not path.startswith('/api/'):
            return self.json_response(404, {'error': '找不到操作'})
        action = path[5:]
        try:
            token = self.require_session() if action != 'login' else None
            if action not in ACTIONS and action not in ('login', 'logout', 'password'):
                return self.json_response(404, {'error': '找不到操作'})
            if self.headers.get_content_type() != 'application/json':
                return self.json_response(403, {'error': '请从台账页面提交'})
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 1048576:
                raise ValueError('提交内容为空或超过 1 MB')
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError('提交格式有误')
            db_path = self.server.db_path
            if action == 'login':
                token = auth.login(db_path, payload.get('username'), payload.get('password'), self.client_ip())
                return self.json_response(200, {'ok': True}, self.session_cookie(token))
            if action == 'logout':
                auth.logout(db_path, token)
                return self.json_response(200, {'ok': True}, self.session_cookie(''))
            if action == 'password':
                auth.change_password(db_path, token, payload.get('current_password'), payload.get('new_password'))
                return self.json_response(200, {'ok': True})
            self.json_response(200, ledger.mutate(db_path, action, payload))
        except auth.AuthError as error:
            headers = {'Retry-After': str(error.retry_after)} if error.retry_after else None
            self.json_response(error.status, {'error': str(error)}, headers)
        except ledger.SubmissionConflict as error:
            self.json_response(409, {'error': str(error), 'previous': error.previous})
        except (TypeError, ValueError, OverflowError) as error:
            self.json_response(400, {'error': str(error)})
        except sqlite3.Error:
            self.json_response(503, {'error': '数据库暂时无法写入，请保留此页并重试'})


def make_server(db_path, port, public_origin=None):
    if public_origin:
        site = urlsplit(public_origin)
        if (site.scheme != 'https' or not site.hostname or site.username is not None
                or site.path not in ('', '/') or site.query or site.fragment):
            raise ValueError('EGG_PUBLIC_ORIGIN 应为 HTTPS 台账网址，例如 https://ledger.example.com')
        public_origin = 'https://' + site.netloc.lower().removesuffix(':443')
    db_path = Path(db_path).expanduser().resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    ledger.initialize(db_path)
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.db_path = db_path
    server.public_origin = public_origin
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description='鸡蛋进销台账')
    parser.add_argument('--db', type=Path, default=ROOT / 'data' / 'ledger.sqlite3', help='SQLite 文件路径')
    parser.add_argument('--port', type=int, default=8765, help='本机监听端口')
    parser.add_argument('--open', action='store_true', help='启动后打开默认浏览器')
    commands = parser.add_subparsers(dest='command')
    init = commands.add_parser('init-user', help='初始化或重置唯一账号')
    init.add_argument('--username', default='admin')
    backup = commands.add_parser('backup', help='在线备份并按份数轮转')
    backup.add_argument('--dir', type=Path, required=True)
    backup.add_argument('--keep', type=int, default=7)
    for cmd in (init, backup):
        cmd.add_argument('--db', type=Path, default=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    path = args.db.expanduser()
    try:
        if args.command == 'init-user':
            password = os.environ.get('EGG_ADMIN_PASSWORD')
            if password is None:
                password = getpass.getpass('管理员密码（至少 8 个字符）：')
                if password != getpass.getpass('请再次输入密码：'):
                    raise ValueError('两次输入的密码不一致')
            path.parent.mkdir(parents=True, exist_ok=True)
            auth.init_user(path, args.username, password)
            print('账号已设置，旧会话已全部失效。')
            return
        if args.command == 'backup':
            print(db.rotate_backup(path, args.dir.expanduser(), args.keep))
            return
        server = make_server(path, args.port, os.environ.get('EGG_PUBLIC_ORIGIN'))
    except (auth.AuthError, EOFError, OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f'操作失败：{error}\n')
    if not auth.is_initialized(server.db_path):
        print('尚未初始化管理员账号，请先在服务器命令行运行 init-user。', file=sys.stderr, flush=True)
    print(f'鸡蛋进销台账  http://127.0.0.1:{server.server_port}\n数据库  {server.db_path}', flush=True)
    if args.open:
        import webbrowser
        webbrowser.open(f'http://127.0.0.1:{server.server_port}/')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
