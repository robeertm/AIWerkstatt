"""Secrets encrypted at rest (secret_box.py, store.set_secret/get_secret, firm readers, migration, key handling).

Run: cd backend && python3 -m unittest tests.test_secret_encryption -v

Every test gets its own database file and key file (db._DB and firm.store pointed at a throw-away folder). Canary
values are assembled at run time from pieces and random hex, never written as one literal.
"""
import base64
import contextlib
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests.test_firm_core import BACKEND, OFF_ENV  # noqa: E402  (sets up the temporary data dirs)

import db  # noqa: E402
import secret_box  # noqa: E402
import store  # noqa: E402
from firm import issue_watch, store as firm_store, update_watch  # noqa: E402

try:
    import cryptography  # noqa: F401
except ImportError:   # pragma: no cover
    raise unittest.SkipTest("cryptography not installed")


def canary(tag=""):
    return "".join(["sk-", "ant-", "api03-"]) + tag + os.urandom(20).hex()


def raw_bytes(path):
    out = b""
    for suffix in ("", "-wal"):
        if os.path.exists(path + suffix):
            with open(path + suffix, "rb") as f:
                out += f.read()
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="aiw-secrets-")
        self.addCleanup(shutil.rmtree, self.t, True)
        self.path = os.path.join(self.t, "engine.db")
        self.keyfile = os.path.join(self.t, "secret.key")
        env = mock.patch.dict(os.environ, dict(OFF_ENV, AIWERKSTATT_FIRM="on"))
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(secret_box.ENV, None)
        self._old_db = db._DB
        self._close_db()
        db._DB = self.path
        self.addCleanup(self._restore_db)
        firm_store.set_path(self.path)
        self.addCleanup(firm_store.set_path, None)
        secret_box._warned.clear()
        secret_box._cache.clear()
        store._status_cache[:] = [0.0, None]
        self.err = io.StringIO()
        p = mock.patch.object(sys, "stderr", self.err)
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def _close_db():
        with db._lock:
            if db._conn is not None:
                try:
                    db._conn.close()
                except sqlite3.Error:
                    pass
            db._conn = None

    def _restore_db(self):
        self._close_db()
        db._DB = self._old_db
        secret_box._warned.clear()
        secret_box._cache.clear()
        store._status_cache[:] = [0.0, None]

    def raw(self, key):
        r = db.query_one("SELECT value FROM secrets WHERE key=?", (key,))
        return r["value"] if r else None

    def all_raw(self):
        return {r["key"]: r["value"] for r in db.query_all("SELECT key, value FROM secrets")}


class Roundtrip(Base):
    def test_roundtrip_text_and_json(self):
        v = canary("a")
        store.set_secret("provider:claude:key", v)
        self.assertEqual(store.get_secret("provider:claude:key"), v)
        raw = self.raw("provider:claude:key")
        self.assertTrue(raw.startswith("enc:v1:"))
        self.assertNotIn(v, raw)
        d = {"access": canary("b"), "expires_at": 123}
        store.set_secret("planlimit:tok:alice", d)
        self.assertEqual(store.get_secret("planlimit:tok:alice"), d)
        self.assertIsNone(store.get_secret("missing"))
        self.assertEqual(store.get_secret("missing", "dflt"), "dflt")

    def test_key_file_created_0600_and_fingerprint_in_meta(self):
        self.assertFalse(os.path.exists(self.keyfile))
        store.set_secret("github:token", canary())
        self.assertTrue(os.path.exists(self.keyfile))
        self.assertEqual(stat.S_IMODE(os.stat(self.keyfile).st_mode), 0o600)
        with open(self.keyfile) as f:
            key = secret_box._decode_key(f.read())
        fp = db.query_one("SELECT value FROM meta WHERE key='secret_key_fp'")["value"]
        self.assertEqual(fp, secret_box.fingerprint(key))
        # the key itself is nowhere in the database
        self.assertNotIn(base64.urlsafe_b64encode(key).rstrip(b"="), raw_bytes(self.path))
        self.assertNotIn(key, raw_bytes(self.path))

    def test_loose_key_file_permissions_are_tightened(self):
        store.set_secret("github:token", canary())
        os.chmod(self.keyfile, 0o644)
        secret_box._cache.clear()
        store.get_secret("github:token")
        self.assertEqual(stat.S_IMODE(os.stat(self.keyfile).st_mode), 0o600)

    def test_ciphertext_differs_per_write(self):
        v = canary()
        store.set_secret("a", v)
        first = self.raw("a")
        store.set_secret("a", v)
        self.assertNotEqual(first, self.raw("a"))
        self.assertEqual(store.get_secret("a"), v)

    def test_aad_binds_value_to_its_row(self):
        va, vb = canary("a"), canary("b")
        store.set_secret("provider:claude:key", va)
        store.set_secret("github:token", vb)
        db.execute("UPDATE secrets SET value=? WHERE key='github:token'", (self.raw("provider:claude:key"),))
        self.assertIsNone(store.get_secret("github:token"))
        self.assertEqual(store.get_secret("provider:claude:key"), va)
        st = store.secret_status()
        self.assertFalse(st["ok"])
        self.assertEqual(st["undecryptable"], 1)
        self.assertNotIn(va, json.dumps(st))

    def test_api_token_rows_stay_digests_and_work(self):
        tok = store.api_token_create("svc", "coordinator")
        raw = self.raw("api_token:svc")
        self.assertFalse(raw.startswith("enc:v1:"))
        self.assertNotIn(tok, raw)
        self.assertEqual(store.api_token_name(tok), "svc")
        self.assertEqual([t["name"] for t in store.api_token_list()], ["svc"])

    def test_secret_rows_prefix_is_exact_and_decrypted(self):
        a, b = canary("a"), canary("b")
        store.set_secret("x:one", a)
        store.set_secret("x:two", b)
        store.set_secret("xy:other", canary())
        self.assertEqual(store.secret_rows("x:"), [("x:one", a), ("x:two", b)])


class Migration(Base):
    def _old_database(self):
        """A database as an older version left it: plaintext rows, an old value replaced, one deleted, part of it
        still in the WAL (a connection without secure_delete and without auto checkpoint stays open)."""
        self.vals = {"provider:claude:key": canary("k"), "github:token": canary("g"),
                     issue_watch.SECRET_PREFIX + "forge.example": canary("f"),
                     update_watch.SECRET_PREFIX + "ghcr.io": json.dumps({"username": "u", "token": canary("r")})}
        self.stale = [canary("old"), canary("del"), canary("big")]
        c = sqlite3.connect(self.path)
        c.execute("PRAGMA secure_delete=OFF")   # some SQLite builds default to ON; older versions never set it
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(db._SCHEMA)
        c.execute("INSERT INTO secrets VALUES('provider:claude:key', ?)", (self.stale[0],))
        c.execute("INSERT INTO secrets VALUES('provider:gone:key', ?)", (self.stale[1],))
        # a long value (overflow pages) removed by the old version: its pages sit in the free list, content intact
        c.execute("INSERT INTO secrets VALUES('notify:secret:blob', ?)", ("." * 9000 + self.stale[2],))
        c.execute("INSERT INTO secrets VALUES('api_token:svc', ?)", ("ab" * 32,))
        c.commit()
        c.execute("DELETE FROM secrets WHERE key='notify:secret:blob'")
        c.commit()
        c.close()               # checkpointed into the main file
        self.assertIn(self.stale[2].encode(), raw_bytes(self.path), "the free list holds the old value")
        old = sqlite3.connect(self.path)
        old.execute("PRAGMA secure_delete=OFF")
        old.execute("PRAGMA wal_autocheckpoint=0")
        old.execute("DELETE FROM secrets WHERE key='provider:gone:key'")
        for k, v in self.vals.items():
            old.execute("INSERT OR REPLACE INTO secrets VALUES(?,?)", (k, v))
        old.commit()
        self.addCleanup(old.close)
        everything = raw_bytes(self.path)
        self.assertTrue(any(v.encode() in everything for v in self.vals.values()), "the probe must see plaintext first")
        return old

    def test_migration_encrypts_everything_once_and_leaves_no_plaintext(self):
        self._old_database()
        self.assertEqual(store.migrate_secrets(), len(self.vals))
        raws = self.all_raw()
        for k, v in self.vals.items():
            self.assertTrue(raws[k].startswith("enc:v1:"), k)
            self.assertEqual(store.get_secret(k), v)
        self.assertEqual(raws["api_token:svc"], "ab" * 32)      # a digest: left as it is
        # idempotent
        self.assertEqual(store.migrate_secrets(), 0)
        self.assertEqual(self.all_raw(), raws)
        # grep probe over the raw file and its WAL: no current and no stale plaintext
        db.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        blob = raw_bytes(self.path)
        for v in list(self.vals.values()) + self.stale:
            secret = json.loads(v)["token"] if v.startswith("{") else v
            self.assertNotIn(secret.encode(), blob)
        st = store.secret_status()
        self.assertTrue(st["ok"], st)
        self.assertEqual((st["encrypted"], st["plain"], st["exempt"]), (len(self.vals), 0, 1))

    def test_firm_readers_decrypt(self):
        self._old_database()
        store.migrate_secrets()
        fk = issue_watch.SECRET_PREFIX + "forge.example"
        self.assertEqual(issue_watch.token_for("forge.example"), self.vals[fk])
        view = issue_watch.token_view()
        self.assertEqual([v["forge"] for v in view], ["forge.example"])
        self.assertNotIn(self.vals[fk], json.dumps(view))
        reg = json.loads(self.vals[update_watch.SECRET_PREFIX + "ghcr.io"])
        self.assertEqual(update_watch.credentials(), {"ghcr.io": ("u", reg["token"])})

    def test_secure_delete_zeroes_overwritten_content(self):
        store.set_secret("x", canary())
        self.assertEqual(db.conn().execute("PRAGMA secure_delete").fetchone()[0], 1)
        probe = canary("probe")
        db.execute("CREATE TABLE scratch (v TEXT)")
        db.execute("INSERT INTO scratch VALUES(?)", (probe,))
        db.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.assertIn(probe.encode(), raw_bytes(self.path))
        db.execute("DELETE FROM scratch")
        db.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.assertNotIn(probe.encode(), raw_bytes(self.path))

    def test_migration_keeps_plaintext_when_the_key_is_missing(self):
        store.set_secret("github:token", canary())
        os.rename(self.keyfile, self.keyfile + ".away")
        secret_box._cache.clear()
        v = canary("p")
        db.execute("INSERT INTO secrets VALUES('provider:claude:key', ?)", (v,))
        self.assertEqual(store.migrate_secrets(), 0)
        self.assertEqual(self.raw("provider:claude:key"), v)
        self.assertFalse(os.path.exists(self.keyfile))


class WrongKey(Base):
    def _seed(self):
        self.v = canary()
        store.set_secret("provider:claude:key", self.v)
        store.set_secret("github:token", canary())
        self.before = self.all_raw()

    def _check_locked(self):
        self.assertEqual(store.get_secret("provider:claude:key", "not-connected"), "not-connected")
        self.assertEqual(self.all_raw(), self.before, "rows are never touched")
        with self.assertRaises(store.SecretKeyError) as cm:
            store.set_secret("provider:claude:key", canary())
        self.assertIn("nothing was deleted", str(cm.exception))
        self.assertEqual(self.all_raw(), self.before)
        st = store.secret_status()
        self.assertFalse(st["ok"])
        self.assertIn("Restore the key file from your backup", st["reason"])
        self.assertNotIn(self.v, json.dumps(st))
        lines = [ln for ln in self.err.getvalue().splitlines() if "cannot be decrypted" in ln]
        self.assertEqual(len(lines), 1, self.err.getvalue())
        self.assertNotIn(self.v, self.err.getvalue())

    def test_missing_key_file(self):
        self._seed()
        os.rename(self.keyfile, self.keyfile + ".away")
        secret_box._cache.clear()
        self._check_locked()
        self.assertFalse(os.path.exists(self.keyfile), "never a fresh key over encrypted values")
        self.assertIsNone(issue_watch._secret("provider:claude:key"))
        # the key file comes back from the backup: works again without a restart
        os.rename(self.keyfile + ".away", self.keyfile)
        self.assertEqual(store.get_secret("provider:claude:key"), self.v)
        store.set_secret("github:token", canary())
        self.assertTrue(store.secret_status()["ok"])

    def test_missing_key_file_and_no_fingerprint_but_encrypted_rows(self):
        self._seed()
        db.execute("DELETE FROM meta WHERE key='secret_key_fp'")
        os.rename(self.keyfile, self.keyfile + ".away")
        secret_box._cache.clear()
        self.before = self.all_raw()
        self._check_locked()
        self.assertFalse(os.path.exists(self.keyfile))

    def test_wrong_key_from_env(self):
        self._seed()
        os.environ[secret_box.ENV] = secret_box.new_key_text()
        self._check_locked()
        del os.environ[secret_box.ENV]
        self.assertEqual(store.get_secret("provider:claude:key"), self.v)

    def test_malformed_env_key(self):
        self._seed()
        os.environ[secret_box.ENV] = "too-short"
        self.assertIsNone(store.get_secret("provider:claude:key"))
        with self.assertRaises(store.SecretKeyError):
            store.set_secret("a", canary())
        self.assertFalse(store.secret_status()["ok"])
        self.assertEqual(self.all_raw(), self.before)

    def test_env_key_is_used_instead_of_a_file(self):
        os.environ[secret_box.ENV] = secret_box.new_key_text()
        v = canary()
        store.set_secret("a", v)
        self.assertFalse(os.path.exists(self.keyfile))
        self.assertEqual(store.get_secret("a"), v)
        self.assertEqual(store.secret_status()["key_source"], "env")


class Tools(Base):
    def _cli(self, *args):
        env = {k: v for k, v in os.environ.items() if k != secret_box.ENV}
        return subprocess.run([sys.executable, os.path.join(BACKEND, "secret_box.py"), "--db", self.path, *args],
                              cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)

    def test_status_cli_counts_without_values(self):
        v = canary()
        store.set_secret("a", v)
        db.execute("INSERT INTO secrets VALUES('legacy', ?)", (canary(),))
        store.api_token_create("svc")
        r = self._cli("status")
        self.assertEqual(r.returncode, 0, r.stderr)
        st = json.loads(r.stdout)
        self.assertEqual((st["encrypted"], st["plain"], st["exempt"], st["undecryptable"]), (1, 1, 1, 0))
        self.assertEqual(st["key_source"], "file")
        self.assertNotIn(v, r.stdout + r.stderr)
        with open(self.keyfile) as f:
            self.assertNotIn(f.read().strip(), r.stdout + r.stderr)

    def test_rotate_reencrypts_and_keeps_the_old_key(self):
        vals = {"a": canary(), "b": {"token": canary()}}
        for k, v in vals.items():
            store.set_secret(k, v)
        before = self.all_raw()
        with open(self.keyfile) as f:
            old_key = f.read()
        self._close_db()
        r = self._cli("rotate")
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout)
        self.assertEqual(res["rotated"], 2)
        with open(res["old_key_file"]) as f:
            self.assertEqual(f.read(), old_key)
        self.assertEqual(stat.S_IMODE(os.stat(res["old_key_file"]).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.keyfile).st_mode), 0o600)
        secret_box._cache.clear()
        for k, v in vals.items():
            self.assertNotEqual(self.raw(k), before[k])
            self.assertEqual(store.get_secret(k), v)
        self.assertTrue(store.secret_status()["ok"])

    def test_forget_undecryptable_only_removes_lost_rows(self):
        store.set_secret("lost", canary())
        os.rename(self.keyfile, self.keyfile + ".gone")
        secret_box._cache.clear()
        db.execute("INSERT INTO secrets VALUES('legacy', ?)", (canary(),))
        self._close_db()
        self.assertEqual(self._cli("forget-undecryptable").returncode, 1)     # needs --yes
        r = self._cli("forget-undecryptable", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["deleted"], ["lost"])
        self.assertEqual(set(self.all_raw()), {"legacy"})
        v = canary()
        store.set_secret("new", v)              # a fresh key is allowed now
        self.assertEqual(store.get_secret("new"), v)


class Routes(Base):
    @classmethod
    def setUpClass(cls):
        try:
            import app as wk
        except ModuleNotFoundError as e:   # pragma: no cover
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.wk = wk

    def setUp(self):
        super().setUp()
        store.ensure_seed()
        store.add_user("se-admin", "482916", role="admin")
        self.c = self.wk.app.test_client()
        with self.c.session_transaction() as s:
            s["user"] = "se-admin"

    def test_health_reports_the_secret_state(self):
        store.set_secret("github:token", canary())
        h = self.c.get("/api/health").get_json()
        self.assertEqual(h["secrets"], {"ok": True, "reason": ""})
        os.rename(self.keyfile, self.keyfile + ".away")
        secret_box._cache.clear()
        store._status_cache[:] = [0.0, None]
        h = self.c.get("/api/health").get_json()
        self.assertIs(h["ok"], True)
        self.assertIs(h["secrets"]["ok"], False)
        self.assertIn("secret.key", h["secrets"]["reason"])

    def test_writing_with_a_missing_key_answers_503_without_the_value(self):
        store.set_secret("github:token", canary())
        os.rename(self.keyfile, self.keyfile + ".away")
        secret_box._cache.clear()
        v = canary()
        with contextlib.ExitStack() as st:
            st.enter_context(mock.patch.object(self.wk.PROBES, "start", lambda pid: None))
            r = self.c.post("/api/providers/claude/credentials", json={"mode": "api_key", "value": v})
        self.assertEqual(r.status_code, 503, r.get_data(as_text=True))
        self.assertEqual(r.get_json()["code"], "secret_key")
        self.assertIn("Restore the key file", r.get_json()["error"])
        self.assertNotIn(v, r.get_data(as_text=True))
        self.assertIsNone(self.raw("provider:claude:key"))

    def test_connect_stores_encrypted(self):
        v = canary()
        with mock.patch.object(self.wk.PROBES, "start", lambda pid: None):
            r = self.c.post("/api/providers/claude/credentials", json={"mode": "api_key", "value": v})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertTrue(self.raw("provider:claude:key").startswith("enc:v1:"))
        self.assertTrue(self.raw("provider:claude:meta").startswith("enc:v1:"))
        self.assertEqual(store.get_secret("provider:claude:key"), v)


if __name__ == "__main__":
    unittest.main()
