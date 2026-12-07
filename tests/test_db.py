import os
import sqlite3
import stat
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import db
import ledger


# 独立固定 v0 格式，不能用待测的迁移代码生成旧库。
LEGACY_SQL = """
CREATE TABLE stores (id INTEGER PRIMARY KEY, name TEXT NOT NULL, rules TEXT NOT NULL);
CREATE TABLE packs (id INTEGER PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL,
                    price INTEGER NOT NULL);
CREATE TABLE opening (id INTEGER PRIMARY KEY CHECK (id = 1), date TEXT NOT NULL,
                      posted_at TEXT NOT NULL, qty INTEGER NOT NULL, value INTEGER NOT NULL,
                      balances TEXT NOT NULL);
CREATE TABLE docs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, date TEXT NOT NULL,
                   posted_at TEXT NOT NULL, store_id INTEGER REFERENCES stores(id),
                   qty INTEGER NOT NULL, value INTEGER NOT NULL, amount INTEGER NOT NULL,
                   freight INTEGER NOT NULL, detail TEXT NOT NULL);
CREATE TABLE requests (token TEXT PRIMARY KEY, payload TEXT NOT NULL, result TEXT NOT NULL);
INSERT INTO stores VALUES (3, '老店', '[{"days":[31],"effective":"0001-01-01","type":"month"}]');
INSERT INTO packs VALUES (7, '盒', 6, 550);
INSERT INTO opening VALUES (1, '2025-01-01', '2025-01-01T10:00:00+08:00', 90, 4250, '{"3":720}');
INSERT INTO docs VALUES (8, 'delivery', '2025-01-02', '2025-01-03T09:30:00+08:00', 3,
                         6, 283, 550, 12, '{"lines":[{"pack_id":7,"name":"盒","size":6,"price":550,"count":1}]}');
INSERT INTO requests VALUES ('r7', '["pack",{"name":"盒","price":"5.50","size":6,"token":"r7"}]', '{"id":7}');
"""
BUSINESS_TABLES = ('stores', 'packs', 'opening', 'docs', 'requests')
AUTH_TABLES = ('users', 'sessions', 'login_attempts')


def table_names(conn):
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def legacy_rows(conn):
    rows = {name: conn.execute(f'SELECT * FROM {name} ORDER BY 1').fetchall()
            for name in BUSINESS_TABLES if name != 'stores'}
    rows['stores'] = conn.execute('SELECT id, name, rules FROM stores ORDER BY id').fetchall()
    return rows


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'test.sqlite3'

    def test_empty_database_has_v3_schema_and_ordered_indexes(self):
        ledger.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 3)
            self.assertEqual(table_names(conn), set(BUSINESS_TABLES + AUTH_TABLES))
            for name, table, columns in (
                ('idx_docs_kind_store_date', 'docs', ['kind', 'store_id', 'date']),
                ('idx_docs_posted_at', 'docs', ['posted_at']),
                ('idx_sessions_expires_at', 'sessions', ['expires_at']),
            ):
                with self.subTest(index=name):
                    self.assertIn(name, [row[1] for row in conn.execute(f'PRAGMA index_list({table})')])
                    self.assertEqual([row[2] for row in conn.execute(f'PRAGMA index_info({name})')], columns)

    def test_factory_configures_each_connection(self):
        import db

        for _ in range(2):
            with closing(db.connect(self.path)) as conn:
                for name, expected in (('journal_mode', 'wal'), ('foreign_keys', 1),
                                       ('busy_timeout', 15000), ('synchronous', 1)):
                    with self.subTest(pragma=name):
                        self.assertEqual(conn.execute(f'PRAGMA {name}').fetchone()[0], expected)

    def test_upgrade_preserves_all_v0_rows_and_receipt_replay(self):
        with closing(sqlite3.connect(self.path)) as conn:
            conn.executescript(LEGACY_SQL)
            before = legacy_rows(conn)
        ledger.initialize(self.path)
        result = ledger.mutate(self.path, 'pack', {'token': 'r7', 'name': '盒', 'price': '5.50', 'size': 6})
        self.assertEqual(result, {'id': 7})
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(legacy_rows(conn), before)
            self.assertEqual(conn.execute('SELECT id, archived FROM stores').fetchall(), [(3, 0)])
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 3)

    def make_v2(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executescript(LEGACY_SQL)
            for statement in db._MIGRATIONS[1]:
                conn.execute(statement)
            conn.execute("INSERT INTO users VALUES (1,'admin',x'01',x'02')")
            conn.execute("INSERT INTO sessions VALUES ('token',1234)")
            conn.execute("INSERT INTO login_attempts VALUES ('127.0.0.1','admin',123)")
            conn.execute('PRAGMA user_version = 2')
            return legacy_rows(conn)

    def test_v2_upgrade_preserves_business_auth_and_archived_on_restart(self):
        before = self.make_v2()
        ledger.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone(), (3,))
            self.assertEqual(legacy_rows(conn), before)
            self.assertEqual(conn.execute('SELECT * FROM users').fetchall(), [(1, 'admin', b'\x01', b'\x02')])
            self.assertEqual(conn.execute('SELECT * FROM sessions').fetchall(), [('token', 1234)])
            self.assertEqual(conn.execute('SELECT * FROM login_attempts').fetchall(), [('127.0.0.1', 'admin', 123)])
            self.assertEqual(conn.execute('SELECT archived FROM stores').fetchall(), [(0,)])
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute('UPDATE stores SET archived=2')
            conn.execute('UPDATE stores SET archived=1')
        ledger.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('SELECT archived FROM stores').fetchall(), [(1,)])

    def test_v3_failure_rolls_back_column_and_version(self):
        before = self.make_v2()
        migrations = db._MIGRATIONS
        with patch.object(db, '_MIGRATIONS', migrations[:2] + (migrations[2] + ('INVALID SQL',),)):
            with self.assertRaises(sqlite3.OperationalError):
                ledger.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone(), (2,))
            self.assertNotIn('archived', [row[1] for row in conn.execute('PRAGMA table_info(stores)')])
            self.assertEqual(legacy_rows(conn), before)
        ledger.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('SELECT archived FROM stores').fetchall(), [(0,)])

    def test_restart_preserves_auth_rows_and_does_not_rebuild_schema(self):
        ledger.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO users(id,username,salt,password_hash) VALUES (1,'admin',x'01',x'02')")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO users(id,username,salt,password_hash) VALUES (2,'other',x'03',x'04')")
            conn.execute("INSERT INTO sessions(token_hash,expires_at) VALUES ('hash',1234)")
            attempts = [('127.0.0.1', 'admin', t) for t in (100, 100, 100, 100, 110)]
            conn.executemany('INSERT INTO login_attempts(ip,username,failed_at) VALUES (?,?,?)', attempts)
            schema = conn.execute('PRAGMA schema_version').fetchone()
        ledger.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('PRAGMA schema_version').fetchone(), schema)
            self.assertEqual(conn.execute('SELECT * FROM users').fetchall(), [(1, 'admin', b'\x01', b'\x02')])
            self.assertEqual(conn.execute('SELECT * FROM sessions').fetchall(), [('hash', 1234)])
            self.assertEqual(conn.execute('SELECT * FROM login_attempts ORDER BY failed_at').fetchall(), attempts)

    def test_current_version_needs_no_write_lock(self):
        ledger.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as writer:
            for mode in ('wal', 'delete'):
                self.assertEqual(writer.execute(f'PRAGMA journal_mode={mode}').fetchone()[0], mode)
                writer.execute('BEGIN IMMEDIATE')
                try:
                    ledger.initialize(self.path)
                finally:
                    writer.rollback()

    def test_concurrent_initialization_of_empty_database(self):
        barrier = Barrier(8)

        def initialize(_):
            barrier.wait(timeout=10)
            ledger.initialize(self.path)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(initialize, range(8)))
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 3)
            self.assertEqual(table_names(conn), set(BUSINESS_TABLES + AUTH_TABLES))

    def test_failed_v2_rolls_back_only_that_step_and_can_resume(self):
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute('CREATE TABLE idx_sessions_expires_at (sentinel INTEGER)')
        with self.assertRaises(sqlite3.OperationalError):
            ledger.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 1)
            self.assertEqual(table_names(conn), set(BUSINESS_TABLES) | {'idx_sessions_expires_at'})
            self.assertEqual(conn.execute('PRAGMA index_list(docs)').fetchall(), [])
            conn.execute('DROP TABLE idx_sessions_expires_at')
        ledger.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 3)

    def test_future_version_rejected_without_schema_changes(self):
        import db

        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute('CREATE TABLE future_ledger (id INTEGER PRIMARY KEY)')
            conn.execute('PRAGMA user_version = 4')
        for open_db in (ledger.initialize, db.connect):
            with self.subTest(entry=open_db.__name__):
                with self.assertRaises(ValueError):
                    open_db(self.path)
                with closing(sqlite3.connect(self.path)) as conn:
                    self.assertEqual(conn.execute('PRAGMA journal_mode').fetchone()[0], 'delete')
                    self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 4)
                    self.assertEqual(table_names(conn), {'future_ledger'})


class BackupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / 'live' / '在线账本 #1?.sqlite3'
        self.src.parent.mkdir()
        self.dst = self.root / 'snapshot.sqlite3'
        db.initialize(self.src)

    def test_snapshot_includes_committed_wal_rows_while_reader_stays_online(self):
        self.dst.write_bytes(b'old snapshot')
        with closing(db.connect(self.src)) as reader, closing(db.connect(self.src)) as writer:
            reader.execute('BEGIN')
            self.assertEqual(reader.execute('SELECT id FROM docs').fetchall(), [])
            insert = "INSERT INTO docs VALUES (?, 'delivery', '2026-01-01', 'noon', NULL, 1, 2, 3, 0, '{}')"
            writer.execute(insert, (11,))
            writer.commit()
            writer.execute(insert, (12,))
            db.backup_database(self.src, self.dst)
            self.assertEqual(reader.execute('SELECT id FROM docs').fetchall(), [])
            reader.commit()
            self.assertEqual(reader.execute('SELECT id FROM docs').fetchall(), [(11,)])
        with closing(sqlite3.connect(self.dst)) as snapshot:
            self.assertEqual(snapshot.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
            self.assertEqual(snapshot.execute('SELECT id FROM docs').fetchall(), [(11,)])
        self.assertEqual(stat.S_IMODE(self.dst.stat().st_mode), 0o600)
        self.assertEqual(set(self.root.iterdir()), {self.src.parent, self.dst})

    def corrupt_source(self):
        # SQLite 仍能复制这些页，但快照的 integrity_check 会报告 CHECK 约束损坏。
        with closing(db.connect(self.src)) as conn, conn:
            conn.execute('PRAGMA ignore_check_constraints = ON')
            conn.execute("INSERT INTO users VALUES (2, 'invalid', x'01', x'02')")

    def test_integrity_failure_preserves_previous_snapshot_byte_for_byte(self):
        db.backup_database(self.src, self.dst)
        old = self.dst.read_bytes()
        self.corrupt_source()
        with self.assertRaises(sqlite3.DatabaseError):
            db.backup_database(self.src, self.dst)
        self.assertEqual(self.dst.read_bytes(), old)
        self.assertEqual(set(self.root.iterdir()), {self.src.parent, self.dst})

    def test_failed_publish_removes_private_sibling_and_preserves_target(self):
        self.dst.write_bytes(b'previous')

        def fail_publish(temp, target):
            self.assertEqual(Path(temp).parent, self.dst.parent)
            self.assertEqual(Path(target), self.dst)
            self.assertEqual(stat.S_IMODE(Path(temp).stat().st_mode), 0o600)
            raise PermissionError('publication denied')

        with patch('os.replace', side_effect=fail_publish), self.assertRaises(PermissionError):
            db.backup_database(self.src, self.dst)
        self.assertEqual(self.dst.read_bytes(), b'previous')
        self.assertEqual(set(self.root.iterdir()), {self.src.parent, self.dst})

    def test_missing_source_is_not_created(self):
        missing = self.root / 'missing.sqlite3'
        self.dst.write_bytes(b'previous')
        with self.assertRaises((FileNotFoundError, sqlite3.OperationalError)):
            db.backup_database(missing, self.dst)
        self.assertEqual(self.dst.read_bytes(), b'previous')
        self.assertEqual(set(self.root.iterdir()), {self.src.parent, self.dst})

    def test_source_and_its_aliases_are_never_replaced(self):
        symlink = self.root / 'symlink.sqlite3'
        symlink.symlink_to(self.src)
        hardlink = self.root / 'hardlink.sqlite3'
        original = self.src.read_bytes()
        for target in (self.src, symlink):
            with self.subTest(target=target), self.assertRaises(ValueError):
                db.backup_database(self.src, target)
        os.link(self.src, hardlink)
        with self.assertRaises(ValueError):
            db.backup_database(self.src, hardlink)
        self.assertTrue(symlink.is_symlink())
        self.assertTrue(hardlink.samefile(self.src))
        self.assertEqual(self.src.read_bytes(), original)

    def test_live_sqlite_companions_are_not_backup_targets(self):
        with closing(db.connect(self.src)) as live:
            for suffix in ('-wal', '-shm', '-journal'):
                with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                    db.backup_database(self.src, self.src.with_name(self.src.name + suffix))
            self.assertEqual(live.execute('PRAGMA integrity_check').fetchall(), [('ok',)])

    def test_rotation_keeps_two_and_ignores_unmanaged_and_other_source_backups(self):
        directory = self.root / 'backups'
        first = db.rotate_backup(self.src, directory, 2)
        unrelated = directory / (first.stem + '-manual.sqlite3')
        unrelated.write_bytes(b'not managed')
        other = self.root / 'other' / self.src.name
        other.parent.mkdir()
        db.initialize(other)
        separate_backup = db.rotate_backup(other, directory, 2)
        second = db.rotate_backup(self.src, directory, 2)
        third = db.rotate_backup(self.src, directory, 2)
        self.assertNotEqual(second, third)
        self.assertEqual(third.suffix, '.sqlite3')
        self.assertFalse(first.exists())
        self.assertEqual(set(directory.iterdir()), {unrelated, separate_backup, second, third})
        self.assertEqual(unrelated.read_bytes(), b'not managed')
        self.assertTrue(self.src.is_file())

    def test_rotation_never_prunes_symlink_to_live_source(self):
        with closing(db.connect(self.src)) as live:
            symlink = db.rotate_backup(self.src, self.src.parent, 2)
            symlink.unlink()
            symlink.symlink_to(self.src)
            db.rotate_backup(self.src, self.src.parent, 1)
            self.assertTrue(symlink.is_symlink())
            self.assertEqual(live.execute('SELECT count(*) FROM docs').fetchone(), (0,))

    def test_overlapping_rotations_keep_newest_snapshot(self):
        directory = self.root / 'backups'
        both_published = Barrier(2)
        backup = db.backup_database

        def publish_then_wait(src, dst):
            backup(src, dst)
            both_published.wait(timeout=10)

        with patch.object(db, 'backup_database', side_effect=publish_then_wait), ThreadPoolExecutor(2) as pool:
            paths = list(pool.map(lambda _: db.rotate_backup(self.src, directory, 1), range(2)))
        self.assertEqual(set(directory.iterdir()), {max(paths)})
        with closing(sqlite3.connect(max(paths))) as snapshot:
            self.assertEqual(snapshot.execute('PRAGMA integrity_check').fetchall(), [('ok',)])

    def test_source_companions_rejected_by_case_and_file_identity(self):
        # 使用离线临时夹具，若保护失效不会覆盖正在使用的 WAL。
        live_wal = self.src.with_name(self.src.name + '-wal')
        live_wal.touch()
        hardlink = self.root / 'journal-alias'
        os.link(live_wal, hardlink)
        for dst in (hardlink, self.src.with_name(self.src.name + '-WAL')):
            with self.subTest(dst=dst), self.assertRaises(ValueError):
                db.backup_database(self.src, dst)
        self.assertTrue(hardlink.samefile(live_wal))

    def test_reserved_journal_name_is_protected_even_if_symlink_is_dangling(self):
        journal = self.src.with_name(self.src.name + '-journal')
        journal.symlink_to(self.root / 'gone')
        with self.assertRaises(ValueError):
            db.backup_database(self.src, journal)
        self.assertTrue(journal.is_symlink())

    def test_existing_target_companions_block_publication(self):
        self.dst.write_bytes(b'old snapshot')
        for suffix in ('-journal', '-shm', '-wal'):
            with self.subTest(suffix=suffix):
                sidecar = self.dst.with_name(self.dst.name + suffix)
                sidecar.write_bytes(b'old sidecar')
                with self.assertRaises(ValueError):
                    db.backup_database(self.src, self.dst)
                self.assertEqual(self.dst.read_bytes(), b'old snapshot')
                self.assertEqual(sidecar.read_bytes(), b'old sidecar')
                sidecar.unlink()

    def test_truncated_source_does_not_replace_or_rotate_good_snapshot(self):
        directory = self.root / 'backups'
        good = db.rotate_backup(self.src, directory, 1)
        previous = good.read_bytes()
        self.src.write_bytes(b'')
        with self.assertRaises(ValueError):
            db.rotate_backup(self.src, directory, 1)
        self.assertEqual(self.src.stat().st_size, 0)
        self.assertEqual(set(directory.iterdir()), {good})
        self.assertEqual(good.read_bytes(), previous)

    def test_hardlinked_source_is_rejected_through_each_name_without_pruning(self):
        directory = self.root / 'backups'
        good = db.rotate_backup(self.src, directory, 1)
        previous = good.read_bytes()
        alias = self.root / 'other-name.sqlite3'
        with closing(db.connect(self.src)) as live:
            os.link(self.src, alias)
            for source in (self.src, alias):
                with self.subTest(source=source), self.assertRaises(ValueError):
                    db.rotate_backup(source, directory, 1)
            self.assertTrue(alias.samefile(self.src))
            self.assertEqual(live.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
        self.assertEqual(set(directory.iterdir()), {good})
        self.assertEqual(good.read_bytes(), previous)

    def test_invalid_keep_and_failed_validation_do_not_prune(self):
        directory = self.root / 'backups'
        previous = {db.rotate_backup(self.src, directory, 2) for _ in range(2)}
        for keep in (0, -1, 1.5, True):
            with self.subTest(keep=keep), self.assertRaises(ValueError):
                db.rotate_backup(self.src, directory, keep)
        self.corrupt_source()
        with self.assertRaises(sqlite3.DatabaseError):
            db.rotate_backup(self.src, directory, 1)
        self.assertEqual(set(directory.iterdir()), previous)
