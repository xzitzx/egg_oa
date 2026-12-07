"""SQLite 连接配置、账本结构迁移与在线备份。"""

import hashlib
import os
import re
import secrets
import sqlite3
import stat
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


_BUSY_TIMEOUT_MS = 15000
_SQLITE_SIDECARS = ('-journal', '-wal', '-shm')
_MIGRATIONS = (
    (
        """CREATE TABLE IF NOT EXISTS stores (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, rules TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS packs (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL,
            price INTEGER NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS opening (
            id INTEGER PRIMARY KEY CHECK (id = 1), date TEXT NOT NULL,
            posted_at TEXT NOT NULL, qty INTEGER NOT NULL, value INTEGER NOT NULL,
            balances TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS docs (
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, date TEXT NOT NULL,
            posted_at TEXT NOT NULL, store_id INTEGER REFERENCES stores(id),
            qty INTEGER NOT NULL, value INTEGER NOT NULL, amount INTEGER NOT NULL,
            freight INTEGER NOT NULL, detail TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS requests (
            token TEXT PRIMARY KEY, payload TEXT NOT NULL, result TEXT NOT NULL
        )""",
    ),
    (
        """CREATE TABLE users (
            id INTEGER PRIMARY KEY CHECK (id = 1), username TEXT NOT NULL,
            salt BLOB NOT NULL, password_hash BLOB NOT NULL
        )""",
        """CREATE TABLE sessions (
            token_hash TEXT PRIMARY KEY NOT NULL, expires_at INTEGER NOT NULL
        )""",
        """CREATE TABLE login_attempts (
            ip TEXT NOT NULL, username TEXT NOT NULL, failed_at INTEGER NOT NULL
        )""",
        "CREATE INDEX idx_docs_kind_store_date ON docs(kind, store_id, date)",
        "CREATE INDEX idx_docs_posted_at ON docs(posted_at)",
        "CREATE INDEX idx_sessions_expires_at ON sessions(expires_at)",
    ),
    ("ALTER TABLE stores ADD COLUMN archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1))",),
)


def _version(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= len(_MIGRATIONS):
        raise ValueError(f"不支持的数据库版本：{version}")
    return version


def _configure(conn, *, migration_only=False):
    conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys = ON")
    version = _version(conn)
    if migration_only and version == len(_MIGRATIONS):
        return version
    # 多个进程首次切换 WAL 时，SQLite 可能不等 busy_timeout 就报告锁冲突。
    deadline = time.monotonic() + _BUSY_TIMEOUT_MS / 1000
    while True:
        try:
            mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            break
        except sqlite3.OperationalError as error:
            if str(error) != "database is locked" or time.monotonic() >= deadline:
                raise
            time.sleep(0.01)
    if mode != "wal":
        raise ValueError("数据库无法启用 WAL 日志模式")
    conn.execute("PRAGMA synchronous = NORMAL")
    return version


def connect(path, *, uri=False) -> sqlite3.Connection:
    conn = sqlite3.connect(path, uri=uri)
    try:
        _configure(conn)
        return conn
    except BaseException:
        conn.close()
        raise


def initialize(path) -> None:
    with closing(sqlite3.connect(path)) as conn:
        version = _configure(conn, migration_only=True)
        while version < len(_MIGRATIONS):
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                version = _version(conn)
                if version == len(_MIGRATIONS):
                    return
                for statement in _MIGRATIONS[version]:
                    conn.execute(statement)
                version += 1
                conn.execute(f"PRAGMA user_version = {version}")


def _check_backup_paths(src, dst):
    info = src.stat()
    if info.st_size == 0:
        raise ValueError("不能备份零字节源数据库")
    if info.st_nlink != 1:
        raise ValueError("源数据库有多个硬链接，无法确定对应的 WAL")

    protected = [src] + [src.with_name(src.name + ext) for ext in _SQLITE_SIDECARS]
    if (dst.parent.samefile(src.parent) and
            any(dst.name.casefold() == p.name.casefold() for p in protected)):
        raise ValueError("备份目标不能是源数据库或其伴生文件")
    if dst.exists() and any(p.exists() and dst.samefile(p) for p in protected):
        raise ValueError("备份目标与源数据库或其伴生文件相同")
    if any(os.path.lexists(str(dst) + ext) for ext in _SQLITE_SIDECARS):
        raise ValueError("备份目标仍有 SQLite 伴生文件，不能替换")


def backup_database(src_path, dst_path) -> None:
    src = Path(src_path).resolve(strict=True)
    dst = Path(dst_path)
    _check_backup_paths(src, dst)

    fd, name = tempfile.mkstemp(dir=dst.parent, prefix='.egg-backup-')
    temp = Path(name)
    try:
        os.close(fd)
        # mode=rw 保留连接工厂的 PRAGMA，但源路径失效时绝不创建空库。
        with closing(connect(src.as_uri() + '?mode=rw', uri=True)) as source, \
                closing(sqlite3.connect(temp)) as snapshot:
            source.backup(snapshot)
            # 备份会继承源库的 WAL 模式，交付的快照应可作为单个文件打开。
            snapshot.execute('PRAGMA journal_mode = DELETE')
            if snapshot.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise sqlite3.DatabaseError("备份未通过完整性校验")
        _check_backup_paths(src, dst)
        os.replace(temp, dst)
    finally:
        # 部分 SQLite 构建在关闭连接后仍保留 WAL 伴生文件；只清理本次临时库。
        for suffix in (*_SQLITE_SIDECARS, ''):
            temp.with_name(temp.name + suffix).unlink(missing_ok=True)


def rotate_backup(src_path, directory, keep) -> Path:
    if type(keep) is not int or keep < 1:
        raise ValueError("备份保留份数必须是正整数")
    src = Path(src_path).resolve(strict=True)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    # 用源路径区分同名账本；只轮转本源、严格符合托管命名的普通文件。
    key = hashlib.sha256(os.fsencode(src)).hexdigest()[:16]
    prefix = f'egg-backup-{key}-'
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    dst = directory / f'{prefix}{stamp}-{secrets.token_hex(8)}.sqlite3'
    backup_database(src, dst)

    managed = re.compile(prefix + r'[0-9]{8}T[0-9]{12}Z-[0-9a-f]{16}\.sqlite3')
    source_stat = src.stat()
    snapshots = []
    for path in directory.iterdir():
        if not managed.fullmatch(path.name):
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(info.st_mode) and not os.path.samestat(info, source_stat):
            snapshots.append(path)
    # 所有轮转任务按同一顺序保留前 keep 份，包括本次发布的快照。
    for path in sorted(snapshots, reverse=True)[keep:]:
        path.unlink(missing_ok=True)
    return dst
