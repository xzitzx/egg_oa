"""单用户凭据、登录限流与服务端会话。除 init_user 外，调用前须已迁移数据库。"""

import hashlib
import hmac
import secrets
import time
from contextlib import closing

import db


SESSION_SECONDS = 7 * 24 * 60 * 60
_WINDOW = 15 * 60
_FAILURE_LIMIT = 5


class AuthError(Exception):
    def __init__(self, status, message, retry_after=None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def _utf8(value):
    if isinstance(value, str):
        try:
            return value.encode('utf-8')
        except UnicodeEncodeError:
            pass
    raise AuthError(400, '认证参数必须是有效文本')


def _derive(password, salt):
    scrypt = getattr(hashlib, 'scrypt', None)
    if scrypt is None:
        raise AuthError(500, '当前 Python 缺少 hashlib.scrypt，请使用带 OpenSSL/scrypt 支持的 Python 3.9+')
    return scrypt(_utf8(password), salt=salt, n=2**14, r=8, p=1)


def _new_credentials(password):
    if not isinstance(password, str) or len(password) < 8:
        raise AuthError(400, '密码至少需要 8 个字符')
    salt = secrets.token_bytes(16)
    return salt, _derive(password, salt)


def _token_hash(token):
    if isinstance(token, str) and token and token.isascii():
        return hashlib.sha256(token.encode('ascii')).hexdigest()
    return None


def _active(conn, token_hash):
    return conn.execute('SELECT 1 FROM sessions WHERE token_hash=? AND expires_at>?',
                        (token_hash, int(time.time()))).fetchone() is not None


def is_initialized(path) -> bool:
    with closing(db.connect(path)) as conn:
        return conn.execute('SELECT 1 FROM users WHERE id=1').fetchone() is not None


def init_user(path, username, password) -> None:
    _utf8(username)
    if not username.strip():
        raise AuthError(400, '用户名不能为空')
    salt, digest = _new_credentials(password)
    db.initialize(path)
    with closing(db.connect(path)) as conn, conn:
        conn.execute('INSERT OR REPLACE INTO users(id,username,salt,password_hash) VALUES (1,?,?,?)',
                     (username, salt, digest))
        conn.execute('DELETE FROM sessions')
        conn.execute('DELETE FROM login_attempts')


def _check_cooldown(conn, ip, username, now):
    # 第五次失败可以紧贴滑窗末端；须保留整个计数窗口和随后的冷却期。
    conn.execute('DELETE FROM login_attempts WHERE failed_at<=?', (now - 2 * _WINDOW,))
    failures = [t for t, in conn.execute(
        'SELECT failed_at FROM login_attempts WHERE ip=? AND username=? ORDER BY failed_at DESC LIMIT ?',
        (ip, username, _FAILURE_LIMIT))]
    if len(failures) == _FAILURE_LIMIT and failures[0] - failures[-1] < _WINDOW:
        remaining = failures[0] + _WINDOW - now
        if remaining > 0:
            raise AuthError(429, '登录失败次数过多，请稍后再试', remaining)
    return sum(t > now - _WINDOW for t in failures)


def login(path, username, password, ip) -> str:
    name = _utf8(username)
    with closing(db.connect(path)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT username,salt,password_hash FROM users WHERE id=1').fetchone()
        if row is None:
            raise AuthError(401, '尚未初始化管理员账号，请先在服务器命令行运行 init-user')
        now = int(time.time())
        failures = _check_cooldown(conn, ip, username, now)
        stored_name, salt, digest = row
        # 只有一个账号；无论提交的用户名是否匹配，均用相同的盐和参数校验密码。
        password_ok = hmac.compare_digest(_derive(password, salt), digest)
        if hmac.compare_digest(name, stored_name.encode('utf-8')) and password_ok:
            token = secrets.token_urlsafe(32)
            conn.execute('DELETE FROM sessions WHERE expires_at<=?', (now,))
            conn.execute('INSERT INTO sessions(token_hash,expires_at) VALUES (?,?)',
                         (_token_hash(token), now + SESSION_SECONDS))
            conn.execute('DELETE FROM login_attempts WHERE ip=? AND username=?', (ip, username))
            return token
        conn.execute('INSERT INTO login_attempts(ip,username,failed_at) VALUES (?,?,?)', (ip, username, now))
    # 先提交失败记录；在事务内抛错会把这次失败也回滚。
    if failures + 1 >= _FAILURE_LIMIT:
        raise AuthError(429, '登录失败次数过多，请稍后再试', _WINDOW)
    raise AuthError(401, '用户名或密码错误')


def valid_session(path, token) -> bool:
    with closing(db.connect(path)) as conn:
        return _active(conn, _token_hash(token))


def logout(path, token) -> None:
    with closing(db.connect(path)) as conn, conn:
        conn.execute('DELETE FROM sessions WHERE token_hash=?', (_token_hash(token),))


def change_password(path, token, current_password, new_password) -> None:
    token_hash = _token_hash(token)
    with closing(db.connect(path)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if not _active(conn, token_hash):
            raise AuthError(401, '请先登录')
        salt, digest = conn.execute('SELECT salt,password_hash FROM users WHERE id=1').fetchone()
        if not hmac.compare_digest(_derive(current_password, salt), digest):
            raise AuthError(400, '当前密码错误')
        conn.execute('UPDATE users SET salt=?, password_hash=? WHERE id=1', _new_credentials(new_password))
        conn.execute('DELETE FROM sessions WHERE token_hash<>?', (token_hash,))
