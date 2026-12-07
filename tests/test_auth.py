import hashlib
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import auth
import db


class AuthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'test.sqlite3'
        self.username = '管理员'
        self.password = '八个字符也够用了'
        self.ip = '192.0.2.1'

    def init(self):
        auth.init_user(self.path, self.username, self.password)

    def login(self):
        return auth.login(self.path, self.username, self.password, self.ip)

    def rejected(self, status, function, *args):
        with self.assertRaises(auth.AuthError) as caught:
            function(self.path, *args)
        self.assertEqual(caught.exception.status, status)
        if status != 429:
            self.assertIsNone(caught.exception.retry_after)
        return caught.exception

    def test_init_migrates_and_resalts_same_password(self):
        self.init()
        self.assertTrue(auth.is_initialized(self.path))
        with closing(db.connect(self.path)) as conn:
            def credentials():
                return conn.execute('SELECT salt, password_hash FROM users WHERE id=1').fetchone()

            salt, digest = credentials()
            self.assertEqual(len(salt), 16)
            self.assertEqual(digest, hashlib.scrypt(self.password.encode(), salt=salt,
                                                    n=2**14, r=8, p=1, dklen=len(digest)))
            self.init()
            new_salt, new_digest = credentials()
            self.assertNotEqual(new_salt, salt)
            self.assertNotEqual(new_digest, digest)

    def test_invalid_initial_credentials_do_not_create_user(self):
        db.initialize(self.path)
        for username, password in [(self.username, '七个字符还不够'), ('', self.password)]:
            with self.subTest(username=username):
                self.rejected(400, auth.init_user, username, password)
        self.assertFalse(auth.is_initialized(self.path))

    def test_missing_scrypt_has_actionable_error_and_no_fallback(self):
        self.init()
        with patch.object(hashlib, 'scrypt'):
            del hashlib.scrypt
            for function, args in [(auth.init_user, ('replacement', self.password)),
                                   (auth.login, (self.username, self.password, self.ip)),
                                   (auth.login, ('unknown', self.password, self.ip))]:
                with self.subTest(function=function.__name__, username=args[0]):
                    error = self.rejected(500, function, *args)
                    for required in ('OpenSSL', 'scrypt', 'Python 3.9+', '支持'):
                        self.assertIn(required, str(error))
        self.assertTrue(auth.valid_session(self.path, self.login()))

    def test_uninitialized_login_explains_cli_setup(self):
        db.initialize(self.path)
        self.assertFalse(auth.is_initialized(self.path))
        error = self.rejected(401, auth.login, self.username, self.password, self.ip)
        self.assertIn('init-user', str(error))

    def test_unknown_username_does_the_same_password_work_and_returns_same_error(self):
        self.init()
        with patch.object(hashlib, 'scrypt', wraps=hashlib.scrypt) as kdf:
            known = self.rejected(401, auth.login, self.username, 'invalid', self.ip)
            unknown = self.rejected(401, auth.login, 'unknown', 'invalid', self.ip)
        self.assertEqual(str(known), str(unknown))
        self.assertEqual(kdf.call_count, 2)
        for key in ('n', 'r', 'p'):
            self.assertEqual(kdf.call_args_list[0].kwargs[key], kdf.call_args_list[1].kwargs[key])
        self.rejected(401, auth.login, 'unknown', self.password, self.ip)

    def test_non_text_or_invalid_unicode_credentials_are_client_errors(self):
        self.init()
        for username, password in [(None, self.password), (self.username, []),
                                   ('\ud800', self.password), (self.username, '\ud800')]:
            with self.subTest():
                self.rejected(400, auth.login, username, password, self.ip)
                self.rejected(400, auth.init_user, username, password)
        self.assertTrue(self.login())

    def test_only_token_digest_is_stored_and_expiry_is_exclusive(self):
        self.init()
        with patch('time.time', return_value=1000) as clock:
            token = self.login()
            with closing(db.connect(self.path)) as conn:
                rows = conn.execute('SELECT token_hash, expires_at FROM sessions').fetchall()
            self.assertEqual(rows, [(hashlib.sha256(token.encode()).hexdigest(), 605800)])
            self.assertFalse(auth.valid_session(self.path, rows[0][0]))
            for bogus in (None, '', 'forged'):
                self.assertFalse(auth.valid_session(self.path, bogus))
            clock.return_value = 605799
            self.assertTrue(auth.valid_session(self.path, token))
            clock.return_value = 605800
            self.assertFalse(auth.valid_session(self.path, token))
            self.rejected(401, auth.change_password, token, self.password, 'replacement')

    def test_fifth_failure_starts_full_cooldown_without_extending_on_retry(self):
        self.init()
        with patch('time.time', return_value=100) as clock:
            for instant in (100, 400, 700, 900):
                clock.return_value = instant
                self.rejected(401, auth.login, self.username, 'invalid', self.ip)
            clock.return_value = 999
            self.assertEqual(self.rejected(429, auth.login, self.username, 'invalid', self.ip).retry_after, 900)
            for instant, remaining in [(999, 900), (1000, 899), (1898, 1)]:
                clock.return_value = instant
                error = self.rejected(429, auth.login, self.username, self.password, self.ip)
                self.assertEqual(error.retry_after, remaining)
            clock.return_value = 1899
            self.assertTrue(self.login())

    def test_failure_at_left_edge_is_outside_the_sliding_window(self):
        self.init()
        with patch('time.time') as clock:
            for instant in (100, 350, 600, 799, 1000):
                clock.return_value = instant
                self.rejected(401, auth.login, self.username, 'invalid', self.ip)
            clock.return_value = 1001
            self.rejected(429, auth.login, self.username, 'invalid', self.ip)
            clock.return_value = 1002
            error = self.rejected(429, auth.login, self.username, 'invalid', self.ip)
            self.assertEqual(error.retry_after, 899)

    def test_success_only_clears_failures_for_exact_ip_username_pair(self):
        self.init()
        others = [(self.username, '192.0.2.2'), ('unknown', self.ip)]
        for name, ip in [(self.username, self.ip)] + others:
            for _ in range(4):
                self.rejected(401, auth.login, name, 'invalid', ip)
        self.assertTrue(self.login())
        for _ in range(4):
            self.rejected(401, auth.login, self.username, 'invalid', self.ip)
        self.assertTrue(self.login())
        for name, ip in others:
            self.rejected(429, auth.login, name, 'invalid', ip)
            self.rejected(429, auth.login, name, self.password, ip)

    def test_concurrent_failures_share_one_persistent_limit(self):
        self.init()
        start = Barrier(8)

        def attempt():
            start.wait(timeout=10)
            try:
                auth.login(self.path, self.username, 'invalid', self.ip)
            except auth.AuthError as error:
                return error.status

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = [pool.submit(attempt) for _ in range(8)]
            self.assertCountEqual([f.result() for f in outcomes], [401] * 4 + [429] * 4)
        self.rejected(429, auth.login, self.username, self.password, self.ip)

    def test_logout_only_revokes_its_token(self):
        self.init()
        first, second = self.login(), self.login()
        auth.logout(self.path, first)
        self.assertFalse(auth.valid_session(self.path, first))
        self.assertTrue(auth.valid_session(self.path, second))

    def test_reset_replaces_the_single_user_and_revokes_every_session(self):
        self.init()
        tokens = [self.login(), self.login()]
        auth.init_user(self.path, 'replacement', 'new password')
        for token in tokens:
            self.assertFalse(auth.valid_session(self.path, token))
        self.rejected(401, auth.login, self.username, self.password, self.ip)
        self.assertTrue(auth.login(self.path, 'replacement', 'new password', self.ip))

    def test_rejected_password_changes_preserve_credentials_and_sessions(self):
        self.init()
        current, other = self.login(), self.login()
        self.rejected(401, auth.change_password, 'forged', self.password, 'replacement')
        self.rejected(400, auth.change_password, current, 'invalid', 'replacement')
        self.rejected(400, auth.change_password, current, self.password, 'short')
        self.assertTrue(auth.valid_session(self.path, current))
        self.assertTrue(auth.valid_session(self.path, other))
        self.assertTrue(self.login())

    def test_password_change_keeps_current_session_and_revokes_others(self):
        self.init()
        current, other = self.login(), self.login()
        auth.change_password(self.path, current, self.password, 'replacement')
        self.assertTrue(auth.valid_session(self.path, current))
        self.assertFalse(auth.valid_session(self.path, other))
        self.rejected(401, auth.login, self.username, self.password, self.ip)
        self.assertTrue(auth.login(self.path, self.username, 'replacement', self.ip))
