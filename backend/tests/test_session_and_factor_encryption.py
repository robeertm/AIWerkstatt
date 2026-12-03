"""Encryption at rest of the session signing key and of the authenticator-app secrets (follow-up of secret_box).

Same temporary-database setup as test_secret_encryption.py. Attrappen werden zur Laufzeit gebaut (kein Literal).
"""
import base64
import os
import sqlite3
import time
import unittest

from tests import test_secret_encryption as tse   # noqa: E402  (sets up the temporary data dirs and the key checks)
from tests.test_secret_encryption import db, secret_box, store, firm_store, raw_bytes   # noqa: E402

from firm import auth   # noqa: E402


def b32():
    return base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")


def code_now(secret_text, offset=0):
    return auth.totp_at(auth._b32(secret_text), time.time() + offset * auth.TOTP_STEP)


class Base(tse.Base):
    def setUp(self):
        super().setUp()
        db.conn()   # creates the engine schema (secrets, meta ...)
        firm_store.conn()   # and the company tables (user_auth ...)
        self.addCleanup(firm_store.close)

    def legacy_totp_user(self, name="alice", secret=None):
        secret = secret or b32()
        firm_store.query_all("SELECT 1")
        with firm_store.tx() as c:
            c.execute("INSERT INTO user_auth(name, totp_secret, totp_created, totp_last_step, updated) "
                      "VALUES(?,?,?,0,?)", (name, secret, firm_store.iso(), firm_store.iso()))
        return secret

    def stored_totp(self, name="alice"):
        r = firm_store.query_one("SELECT totp_secret FROM user_auth WHERE name=?", (name,))
        return r["totp_secret"] if r else None


class SessionKey(Base):
    def test_new_install_key_is_sealed_and_not_in_meta(self):
        k = store.get_secret_key()
        self.assertEqual(len(k), 64)
        raw = self.raw(store.SESSION_KEY_ROW)
        self.assertTrue(raw.startswith("enc:v1:"))
        self.assertNotIn(k, raw)
        self.assertIsNone(db.query_one("SELECT value FROM meta WHERE key='secret_key'"))
        self.assertEqual(store.get_secret_key(), k)      # stable across calls (= across restarts)
        self.assertNotIn(k.encode(), raw_bytes(self.path))

    def test_legacy_plaintext_key_moves_and_keeps_old_sessions_valid(self):
        legacy = os.urandom(32).hex()
        db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('secret_key', ?)", (legacy,))
        self.assertIn(legacy.encode(), raw_bytes(self.path))
        self.assertEqual(store.get_secret_key(), legacy)          # same value: nobody is signed out
        self.assertIsNone(db.query_one("SELECT value FROM meta WHERE key='secret_key'"))
        self.assertTrue(self.raw(store.SESSION_KEY_ROW).startswith("enc:v1:"))
        self.assertNotIn(legacy.encode(), raw_bytes(self.path))   # vacuumed and WAL truncated
        self.assertEqual(store.get_secret_key(), legacy)

    def test_missing_key_signs_out_but_loses_nothing(self):
        k = store.get_secret_key()
        stored = self.raw(store.SESSION_KEY_ROW)
        os.rename(self.keyfile, self.keyfile + ".away")
        secret_box._cache.clear()
        k2 = store.get_secret_key()
        self.assertNotEqual(k2, k)                                # an own key for this process only
        self.assertEqual(self.raw(store.SESSION_KEY_ROW), stored)  # the stored one is untouched
        self.assertIn("secret key", self.err.getvalue())
        self.assertNotIn(k, self.err.getvalue())
        os.rename(self.keyfile + ".away", self.keyfile)
        secret_box._cache.clear()
        secret_box._warned.clear()
        self.assertEqual(store.get_secret_key(), k)               # key back: the old sessions work again

    def test_legacy_key_with_foreign_secret_key_stays_readable_and_unchanged(self):
        store.set_secret("github:token", tse.canary())
        os.remove(self.keyfile)
        secret_box._cache.clear()
        legacy = os.urandom(32).hex()
        db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('secret_key', ?)", (legacy,))
        self.assertEqual(store.get_secret_key(), legacy)           # still the key sessions were signed with
        self.assertEqual(db.query_one("SELECT value FROM meta WHERE key='secret_key'")["value"], legacy)
        self.assertIsNone(self.raw(store.SESSION_KEY_ROW))

    def test_rotate_keeps_session_key(self):
        k = store.get_secret_key()
        with db._lock:
            secret_box.rotate(db.conn(), os.path.dirname(self.path))
        secret_box._cache.clear()
        self.assertEqual(store.get_secret_key(), k)

    def test_app_uses_the_sealed_key(self):
        import app as wk
        self.assertEqual(len(wk.app.secret_key), 64)


class AuthenticatorSecrets(Base):
    def test_enrolment_stores_only_ciphertext(self):
        begin = auth.totp_begin("alice")
        secret = begin["secret"]
        # the pending secret is encrypted too
        self.assertNotIn(secret.encode(), raw_bytes(self.path))
        codes = auth.totp_finish("alice", code_now(secret))
        self.assertEqual(len(codes), auth.RECOVERY_COUNT)
        raw = self.stored_totp()
        self.assertTrue(raw.startswith("enc:v1:"))
        self.assertNotIn(secret.encode(), raw_bytes(self.path))
        self.assertTrue(auth.totp_on("alice"))
        self.assertTrue(auth.totp_verify("alice", code_now(secret, 1)))
        self.assertFalse(auth.totp_verify("alice", "000000"))

    def test_value_is_bound_to_its_user(self):
        sa, sb = b32(), b32()
        for name, sec in (("alice", sa), ("bob", sb)):
            auth.totp_begin(name)   # nothing to do with these secrets, makes the key file
            with firm_store.tx() as c:
                auth._ensure(c, name)
                c.execute("UPDATE user_auth SET totp_secret=?, totp_last_step=0 WHERE name=?",
                          (auth._seal_for(c, auth._totp_aad(name), sec), name))
        with firm_store.tx() as c:
            c.execute("UPDATE user_auth SET totp_secret=? WHERE name='bob'", (self.stored_totp("alice"),))
        with self.assertRaises(auth.AuthError):
            auth.totp_verify("bob", code_now(sa))
        self.assertTrue(auth.totp_on("bob"))                       # still on: never switched off silently

    def test_migration_encrypts_legacy_secret_in_one_step_and_login_still_works(self):
        secret = self.legacy_totp_user()
        self.assertIn(secret.encode(), raw_bytes(self.path))
        self.assertEqual(store.migrate_secrets(), 1)
        self.assertTrue(self.stored_totp().startswith("enc:v1:"))
        self.assertNotIn(secret.encode(), raw_bytes(self.path))
        self.assertTrue(auth.totp_verify("alice", code_now(secret)))
        self.assertEqual(store.migrate_secrets(), 0)               # idempotent

    def test_migration_handles_secrets_and_factors_in_one_transaction(self):
        secret = self.legacy_totp_user()
        db.execute("INSERT OR REPLACE INTO secrets(key, value) VALUES('github:token', ?)", (tse.canary(),))
        self.assertEqual(store.migrate_secrets(), 2)
        self.assertTrue(store.get_secret("github:token").startswith("sk-"))
        self.assertTrue(auth.totp_verify("alice", code_now(secret)))

    def test_migration_failure_rolls_everything_back(self):
        secret = self.legacy_totp_user()
        db.execute("INSERT OR REPLACE INTO secrets(key, value) VALUES('github:token', ?)", ("plain-value",))
        real = secret_box.open_sealed
        calls = []

        def flaky(key, name, stored):
            calls.append(name)
            if name.startswith("totp:"):
                return "something else"
            return real(key, name, stored)
        orig = secret_box.open_sealed
        secret_box.open_sealed = flaky
        try:
            self.assertEqual(store.migrate_secrets(), 0)           # never raises: the app starts anyway
        finally:
            secret_box.open_sealed = orig
        self.assertEqual(self.stored_totp(), secret)               # factor untouched
        self.assertEqual(self.raw("github:token"), "plain-value")  # and so is the other row
        self.assertTrue(calls)
        self.assertEqual(store.migrate_secrets(), 2)               # a later start succeeds

    def test_open_enrolment_of_the_old_format_is_dropped(self):
        secret = b32()
        auth._challenge_put("alice", "totp-enroll", secret, {})
        self.assertIn(secret.encode(), raw_bytes(self.path))
        store.migrate_secrets()
        self.assertIsNone(firm_store.query_one("SELECT 1 FROM auth_challenges WHERE kind='totp-enroll'"))
        self.assertNotIn(secret.encode(), raw_bytes(self.path))

    def test_open_enrolment_of_the_old_format_still_finishes_when_not_migrated_yet(self):
        secret = b32()
        auth._challenge_put("alice", "totp-enroll", secret, {})
        self.assertTrue(auth.totp_finish("alice", code_now(secret)))
        self.assertTrue(self.stored_totp().startswith("enc:v1:"))

    def test_missing_key_never_turns_the_factor_off(self):
        secret = self.legacy_totp_user()
        store.migrate_secrets()
        stored = self.stored_totp()
        os.rename(self.keyfile, self.keyfile + ".away")
        secret_box._cache.clear()
        with self.assertRaises(auth.AuthError) as cm:
            auth.totp_verify("alice", code_now(secret))
        msg = str(cm.exception)
        self.assertIn("passkey or a recovery code", msg)
        self.assertNotIn(secret, msg)
        self.assertTrue(auth.totp_on("alice"))
        self.assertIn("totp", auth.factor_methods("alice", passkey_possible=False))
        self.assertEqual(self.stored_totp(), stored)
        st = store.secret_status()
        self.assertFalse(st["ok"])
        self.assertEqual(st["two_factor"]["undecryptable"], 1)
        os.rename(self.keyfile + ".away", self.keyfile)
        secret_box._cache.clear()
        self.assertTrue(auth.totp_verify("alice", code_now(secret)))

    def test_recovery_codes_work_without_the_key(self):
        secret = self.legacy_totp_user()
        store.migrate_secrets()
        codes = auth.new_recovery_codes("alice")
        os.rename(self.keyfile, self.keyfile + ".away")
        secret_box._cache.clear()
        self.assertTrue(auth.use_recovery_code("alice", codes[0]))
        self.assertTrue(auth.totp_on("alice"))
        self.assertIsNotNone(secret)

    def test_setup_with_the_wrong_key_is_refused_not_overwritten(self):
        self.legacy_totp_user()
        store.migrate_secrets()
        os.remove(self.keyfile)
        secret_box._cache.clear()
        with self.assertRaises(secret_box.SecretKeyError):
            auth.totp_begin("bob")
        self.assertIsNone(firm_store.query_one("SELECT 1 FROM auth_challenges WHERE name='bob'"))

    def test_remove_still_works_without_the_key(self):
        self.legacy_totp_user()
        store.migrate_secrets()
        os.remove(self.keyfile)
        secret_box._cache.clear()
        auth.totp_remove("alice")           # the user's own explicit action
        self.assertFalse(auth.totp_on("alice"))

    def test_rotate_re_encrypts_the_factors_too(self):
        secret = self.legacy_totp_user()
        store.migrate_secrets()
        before = self.stored_totp()
        with db._lock:
            out = secret_box.rotate(db.conn(), os.path.dirname(self.path))
        self.assertEqual(out["rotated"], 1)
        secret_box._cache.clear()
        self.assertNotEqual(self.stored_totp(), before)
        self.assertTrue(auth.totp_verify("alice", code_now(secret)))
        st = store.secret_status()
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["two_factor"]["encrypted"], 1)

    def test_status_counts_plain_and_encrypted_factors(self):
        self.legacy_totp_user()
        st = store.secret_status()
        self.assertEqual(st["two_factor"]["plain"], 1)
        self.assertEqual(st["plain"], 1)
        store.migrate_secrets()
        st = store.secret_status()
        self.assertEqual((st["two_factor"]["plain"], st["two_factor"]["encrypted"]), (0, 1))
        self.assertTrue(st["ok"])

    def test_forget_undecryptable_turns_only_the_lost_factor_off(self):
        self.legacy_totp_user("alice")
        other = self.legacy_totp_user("bob")
        store.migrate_secrets()
        with firm_store.tx() as c:   # a damaged row: bob's value cannot be opened
            c.execute("UPDATE user_auth SET totp_secret=? WHERE name='alice'", ("enc:v1:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",))
        with db._lock:
            gone = secret_box.forget_undecryptable(db.conn(), os.path.dirname(self.path))
        self.assertEqual(gone, ["totp:alice"])
        self.assertFalse(auth.totp_on("alice"))
        self.assertTrue(auth.totp_on("bob"))
        self.assertTrue(auth.totp_verify("bob", code_now(other)))

    def test_cli_status_reports_factors_without_values(self):
        import subprocess
        import sys
        secret = self.legacy_totp_user()
        store.migrate_secrets()
        out = subprocess.run([sys.executable, "-m", "secret_box", "--db", self.path, "status"], capture_output=True,
                             text=True, cwd=tse.BACKEND, env=dict(os.environ, AIWERKSTATT_DATA=self.t))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('"two_factor"', out.stdout)
        self.assertNotIn(secret, out.stdout + out.stderr)


class NoPlaintextLeft(Base):
    def test_whole_database_file_holds_none_of_the_secrets(self):
        secret = self.legacy_totp_user()
        legacy_key = os.urandom(32).hex()
        db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('secret_key', ?)", (legacy_key,))
        token = tse.canary("t")
        db.execute("INSERT OR REPLACE INTO secrets(key, value) VALUES('github:token', ?)", (token,))
        store.migrate_secrets()
        store.get_secret_key()
        sqlite3.connect(self.path).execute("PRAGMA wal_checkpoint(TRUNCATE)").close()
        blob = raw_bytes(self.path)
        for needle in (secret, legacy_key, token):
            self.assertNotIn(needle.encode(), blob)


class Probe(Base):
    def probe(self):
        with db._lock:
            return secret_box.probe(db.conn(), os.path.dirname(self.path))

    def test_clean_after_migration(self):
        self.legacy_totp_user()
        db.execute("INSERT OR REPLACE INTO secrets(key, value) VALUES('github:token', ?)", (tse.canary(),))
        db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('secret_key', ?)", (os.urandom(32).hex(),))
        self.assertFalse(self.probe()["clean"])
        store.migrate_secrets()
        store.get_secret_key()
        res = self.probe()
        self.assertTrue(res["clean"], res)
        self.assertEqual(res["key_files"], {"secret.key": "600"})

    def test_finds_a_credential_in_a_stray_column_and_file_without_printing_it(self):
        token = tse.canary("p")
        db.execute("CREATE TABLE IF NOT EXISTS stray (note TEXT)")
        db.execute("INSERT INTO stray(note) VALUES(?)", ("keep " + token,))
        with open(os.path.join(self.t, "leftover.txt"), "w") as f:
            f.write("export KEY=" + token + "\n")
        res = self.probe()
        self.assertFalse(res["clean"])
        self.assertIn("stray.note", res["database"])
        self.assertIn("leftover.txt", res["files"])
        self.assertNotIn(token, str(res))

    def test_plain_factor_is_reported(self):
        self.legacy_totp_user()
        self.assertEqual(self.probe()["plain_in_known_stores"], 1)


if __name__ == "__main__":
    unittest.main()
