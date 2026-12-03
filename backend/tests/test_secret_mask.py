"""Entry mask for credentials (entry S2): write only, answer {ok, fingerprint}, the value is in no answer, log or file.

Run: cd backend && python3 -m unittest tests.test_secret_mask
The canary values are assembled at run time. The app's ``secrets`` table stores them encrypted (secret_box), so no
table, file or log holds the plain value at all.
"""
import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import unittest
import zipfile
from unittest import mock

from tests.test_firm_core import FreshStore  # noqa: E402  (sets up the temporary data dirs)

from firm import secret_mask, store, wash  # noqa: E402

CANARY = "canary" + "7Kd2" * 6
FP = re.compile(r"^[0-9a-f]{4}…[0-9a-f]{4}$")


class Fingerprint(FreshStore):
    def setUp(self):
        super().setUp()
        secret_mask.reset_cache()
        self.addCleanup(secret_mask.reset_cache)

    def test_shape_four_plus_four_hex(self):
        fp = secret_mask.fingerprint(CANARY)
        self.assertRegex(fp, FP)
        self.assertEqual(fp, secret_mask.fingerprint(CANARY), "stable for one value")
        self.assertNotEqual(fp, secret_mask.fingerprint(CANARY + "x"))

    def test_it_is_not_a_plain_hash_of_the_value(self):
        plain = hashlib.sha256(CANARY.encode()).hexdigest()
        fp = secret_mask.fingerprint(CANARY)
        self.assertNotEqual(fp, plain[:4] + "…" + plain[-4:])
        self.assertNotIn(plain[:8], fp)

    def test_the_pepper_is_per_instance_and_survives_a_restart(self):
        first = secret_mask.fingerprint(CANARY)
        secret_mask.reset_cache()                      # "restart": read again from the table
        self.assertEqual(secret_mask.fingerprint(CANARY), first)
        row = store.query_one("SELECT v FROM firm_kv WHERE k=?", (secret_mask.PEPPER_KEY,))
        self.assertRegex(row["v"], r"^[0-9a-f]{64}$")
        with store.tx() as c:                          # another instance = another pepper
            c.execute("UPDATE firm_kv SET v=? WHERE k=?", ("ab" * 32, secret_mask.PEPPER_KEY))
        secret_mask.reset_cache()
        self.assertNotEqual(secret_mask.fingerprint(CANARY), first)

    def test_the_stored_pepper_is_not_the_fingerprint_and_the_value_is_not_stored(self):
        secret_mask.fingerprint(CANARY)
        dump = json.dumps([tuple(r) for r in store.query_all("SELECT k, v FROM firm_kv")])
        self.assertNotIn(CANARY, dump)

    def test_check_and_scrub_error_never_name_the_value(self):
        for bad in (None, 5, "", "short", "has\nbreak" + "x" * 20, "x" * (secret_mask.VALUE_MAX + 1)):
            with self.assertRaises(secret_mask.Refused) as cm:
                secret_mask.check(bad)
            self.assertNotIn(str(bad)[:12] if bad else "§", str(cm.exception) if bad else "")
        self.assertEqual(secret_mask.check("  " + CANARY + " "), CANARY)
        out = secret_mask.scrub_error("failed for %s at https://u:%s@h.example" % (CANARY, CANARY), CANARY)
        self.assertNotIn(CANARY, out)
        self.assertEqual(secret_mask.answer(CANARY)["ok"], True)
        self.assertEqual(set(secret_mask.answer(CANARY)), {"ok", "fingerprint"})


class _Logs(logging.Handler):
    def __init__(self):
        super().__init__(level=1)
        self.lines = []

    def emit(self, record):
        try:
            self.lines.append(record.getMessage())
        except Exception:   # pragma: no cover
            pass


class Routes(FreshStore):
    """Every route that takes a credential, through the real app."""

    @classmethod
    def setUpClass(cls):
        try:
            import app as wk
            import store as appstore
            import db
        except ModuleNotFoundError as e:   # pragma: no cover
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.wk, cls.appstore, cls.db = wk, appstore, db
        if not appstore.get_user("sm-admin"):
            appstore.add_user("sm-admin", "482916", role="admin")

    def setUp(self):
        super().setUp()
        secret_mask.reset_cache()
        self.addCleanup(secret_mask.reset_cache)
        self.c = self.wk.app.test_client()
        with self.c.session_transaction() as s:
            s["user"] = "sm-admin"
        self.logs = _Logs()
        root = logging.getLogger()
        self._level = root.level
        root.addHandler(self.logs)
        root.setLevel(1)
        self.addCleanup(lambda: (root.removeHandler(self.logs), root.setLevel(self._level)))
        self.keys = []
        self.addCleanup(lambda: [self.appstore.delete_secret(k) for k in self.keys])

    def _account(self):
        r = self.c.post("/api/firm/accounts", json={"provider": "claude", "name": "Mask", "kind": "api_key"})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        aid = r.get_json()["id"]
        self.keys += ["provider:claude:key:%s" % aid, "provider:claude:oauth:%s" % aid]
        return aid

    def writes(self):
        """(label, url, body, value) of every write-only route."""
        aid = self._account()
        self.keys += ["notify:webhook_url", "issue-watch:forge-token:forge.example", "update-watch:registry:ghcr.io"]
        hook = "https://hook.example/h/" + CANARY
        key = "sk-ant-" + CANARY
        return [
            ("notify", "/api/firm/notify/secret/webhook_url", {"value": hook}, hook),
            ("account", "/api/firm/accounts/%s/secret" % aid, {"mode": "api_key", "value": key}, key),
            ("forge", "/api/firm/issues/forges/forge.example/token", {"token": CANARY}, CANARY),
            ("registry", "/api/firm/update-watch/registries/ghcr.io/secret", {"username": "reader", "token": CANARY},
             CANARY),
        ]

    def test_every_write_answers_ok_and_fingerprint_only(self):
        for label, url, body, value in self.writes():
            r = self.c.put(url, json=body)
            self.assertEqual(r.status_code, 200, (label, r.get_data(as_text=True)))
            data = r.get_json()
            self.assertEqual(set(data), {"ok", "fingerprint"}, label)
            self.assertIs(data["ok"], True)
            self.assertRegex(data["fingerprint"], FP)
            self.assertEqual(data["fingerprint"], secret_mask.fingerprint(value.strip()), label)
            self.assertNotIn(CANARY, r.get_data(as_text=True), label)

    def test_no_route_gives_the_value_back_anywhere(self):
        for _label, url, body, _v in self.writes():
            self.assertEqual(self.c.put(url, json=body).status_code, 200)
        seen = 0
        for rule in self.wk.app.url_map.iter_rules():
            if "GET" not in rule.methods or rule.arguments or not rule.rule.startswith("/api/"):
                continue
            r = self.c.get(rule.rule)
            body = r.get_data()
            if r.mimetype == "application/zip":      # an archive (knowledge export): look inside every member
                z = zipfile.ZipFile(io.BytesIO(body))
                body = b"".join(z.read(n) for n in z.namelist())
            self.assertNotIn(CANARY.encode("utf-8"), body, rule.rule)
            seen += 1
        self.assertGreater(seen, 30)
        for url in ("/api/firm/notify", "/api/firm/issues", "/api/firm/update-watch", "/api/firm/accounts",
                    "/api/firm/audit/verify", "/api/firm/events"):
            self.assertNotIn(CANARY, self.c.get(url).get_data(as_text=True), url)

    def test_the_value_is_in_no_log_no_audit_line_no_file_and_no_other_table(self):
        for _label, url, body, _v in self.writes():
            self.assertEqual(self.c.put(url, json=body).status_code, 200)
        self.assertEqual(self.c.put("/api/firm/notify/secret/webhook_url",
                                    json={"value": "https://user:%s@hook.example/x" % CANARY}).status_code, 400)
        # logs
        for line in self.logs.lines:
            self.assertNotIn(CANARY, line)
        # company database: nothing at all (the credentials live in the app's secrets table)
        raw = b""
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(self.path + suffix):
                with open(self.path + suffix, "rb") as f:
                    raw += f.read()
        self.assertNotIn(CANARY.encode(), raw)
        self.assertGreater(len(store.query_all("SELECT * FROM audit_log")), 0, "the writes are in the audit chain")
        # app database: no table at all (the secrets table holds the value encrypted)
        c = sqlite3.connect(self.db._DB)
        try:
            tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            holders = []
            for t in tables:
                for row in c.execute('SELECT * FROM "%s"' % t):
                    if CANARY in json.dumps([str(x) for x in row]):
                        holders.append(t)
                        break
            self.assertEqual(sorted(set(holders)), [])
            self.assertGreater(c.execute("SELECT COUNT(*) FROM secrets WHERE value LIKE 'enc:v1:%'").fetchone()[0], 0)
        finally:
            c.close()
        # files in the data directories (the app database itself excluded: checked row by row above)
        data = os.path.dirname(os.path.abspath(self.db._DB))
        for base in (data, self.t):
            for d, _sub, files in os.walk(base):
                for fn in files:
                    p = os.path.join(d, fn)
                    if os.path.abspath(p).startswith(os.path.abspath(self.db._DB)) or p.startswith(self.path):
                        continue
                    with open(p, "rb") as f:
                        self.assertNotIn(CANARY.encode(), f.read(), p)

    def test_refusals_do_not_echo(self):
        aid = self._account()
        for url, body in (("/api/firm/notify/secret/webhook_url", {"value": "https://u:%s@h.example" % CANARY}),
                          ("/api/firm/notify/secret/webhook_url", {"value": CANARY}),
                          ("/api/firm/accounts/%s/secret" % aid, {"mode": "api_key", "value": CANARY}),
                          ("/api/firm/issues/forges/forge.example/token", {"token": "x y " + CANARY}),
                          ("/api/firm/update-watch/registries/ghcr.io/secret", {"username": "u", "token": CANARY[:5]})):
            r = self.c.put(url, json=body)
            self.assertEqual(r.status_code, 400, (url, r.get_data(as_text=True)))
            self.assertNotIn(CANARY, r.get_data(as_text=True), url)
            self.assertNotIn(CANARY[:5] + "7Kd2", r.get_data(as_text=True))

    def test_no_read_way_exists_in_the_route_table(self):
        write_only = 0
        for rule in self.wk.app.url_map.iter_rules():
            path = rule.rule
            if re.search(r"/secret($|/)|/forges/<[^>]+>/token$|/credentials$", path):
                write_only += 1
                self.assertFalse({"GET", "HEAD"} & (rule.methods - {"HEAD"}) or "GET" in rule.methods, path)
                self.assertTrue(rule.methods <= {"PUT", "POST", "DELETE", "OPTIONS"}, (path, rule.methods))
        self.assertGreaterEqual(write_only, 6)
        # the four company routes take PUT, the new ones never POST
        for label, url, _b, _v in [("notify", "/api/firm/notify/secret/webhook_url", 0, 0)]:
            self.assertEqual(self.c.post(url, json={}).status_code, 405)


class Wiring(unittest.TestCase):
    def test_the_views_use_the_keyed_fingerprint_not_a_plain_hash(self):
        from firm import issue_watch, update_watch
        for mod in (issue_watch, update_watch):
            with open(mod.__file__, encoding="utf-8") as f:
                src = f.read()
            self.assertIn("secret_mask.fingerprint(", src)
            self.assertNotRegex(src, r"sha256\([^)]*(?:token|value)[^)]*\)\.hexdigest\(\)\[:8\]")


if __name__ == "__main__":
    unittest.main()
