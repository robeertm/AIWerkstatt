"""Company core (K1): switches, event bus, service register, audit chain, worker, API, compose.

Run: cd backend && python3 -m unittest tests.test_firm_core

Every unit test points the company core at its own throw-away database (firm.store.set_path), so the
shared data directory of other test modules is never touched. Cross-process behaviour (two readers,
two migrations at once) runs in real subprocesses against the same SQLite file.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT = os.path.dirname(BACKEND)
_TMP_DATA = tempfile.mkdtemp(prefix="aiw-firm-data-")
_TMP_WS = tempfile.mkdtemp(prefix="aiw-firm-ws-")
os.environ.setdefault("AIWERKSTATT_DATA", _TMP_DATA)
os.environ.setdefault("AIWERKSTATT_WORKSPACES", _TMP_WS)
sys.path.insert(0, BACKEND)

from firm import audit, events, register, store, switches, worker  # noqa: E402

ON = {"AIWERKSTATT_FIRM": "on"}
OFF_ENV = {k: "" for k in ("AIWERKSTATT_FIRM", "AIWERKSTATT_FIRM_EVENTS", "AIWERKSTATT_FIRM_REGISTER",
                           "AIWERKSTATT_FIRM_AUDIT", "AIWERKSTATT_FIRM_BOOK", "AIWERKSTATT_FIRM_ACCOUNTS",
                           "AIWERKSTATT_FIRM_UPDATE_WATCH", "AIWERKSTATT_FIRM_TRAINS",
                           "AIWERKSTATT_FIRM_QUOTA", "AIWERKSTATT_FIRM_TIERS", "AIWERKSTATT_FIRM_PLANS", "AIWERKSTATT_FIRM_ISSUES",
                           "AIWERKSTATT_FIRM_NOTIFY", "AIWERKSTATT_FIRM_REPORTS", "AIWERKSTATT_FIRM_FLOW",
                           "AIWERKSTATT_FIRM_SECRETS", "AIWERKSTATT_FIRM_CHIEF")}


class FreshStore(unittest.TestCase):
    """Own database file per test, master switch on unless a test says otherwise."""
    env = ON

    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="aiw-firm-")
        self.addCleanup(shutil.rmtree, self.t, True)
        self.path = os.path.join(self.t, "engine.db")
        store.set_path(self.path)
        self.addCleanup(store.set_path, None)
        p = mock.patch.dict(os.environ, dict(OFF_ENV, **self.env))
        p.start()
        self.addCleanup(p.stop)

    def raw(self):
        c = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(c.close)
        return c


def run_py(code, *args, env=None, timeout=120):
    e = dict(os.environ, PYTHONPATH=BACKEND, **(env or {}))
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code), *args], cwd=BACKEND, env=e,
                          capture_output=True, text=True, timeout=timeout)


# ---------------------------------------------------------------- switches

class Switches(unittest.TestCase):
    def test_master_default_off(self):
        with mock.patch.dict(os.environ, OFF_ENV):
            self.assertFalse(switches.master_on())
            self.assertFalse(switches.enabled())
            self.assertFalse(switches.enabled("events"))
            self.assertEqual(switches.state(), {"on": False, "env": "AIWERKSTATT_FIRM", "features": []})

    def test_master_values(self):
        for v, want in (("on", True), ("ON", True), ("1", True), ("true", True), ("off", False),
                        ("observer", False), ("", False), ("0", False)):
            with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": v}):
                self.assertEqual(switches.master_on(), want, v)

    def test_area_switch(self):
        with mock.patch.dict(os.environ, dict(OFF_ENV, AIWERKSTATT_FIRM="on", AIWERKSTATT_FIRM_AUDIT="off")):
            self.assertTrue(switches.enabled("events"))
            self.assertFalse(switches.enabled("audit"))
            f = {x["key"]: x for x in switches.features()}
            self.assertEqual(set(f), {"events", "register", "audit", "security", "book", "accounts", "update_watch", "trains", "quota", "tiers", "plans", "notify", "reports", "issues", "flow", "secrets", "knowledge", "chief"})
            self.assertFalse(f["audit"]["enabled"])
            self.assertEqual(f["events"]["label_key"], "firm.feature.events")
            self.assertEqual(f["audit"]["env"], "AIWERKSTATT_FIRM_AUDIT")
        # an area switch alone never turns anything on
        with mock.patch.dict(os.environ, dict(OFF_ENV, AIWERKSTATT_FIRM_EVENTS="on")):
            self.assertFalse(switches.enabled("events"))

    def test_unknown_area(self):
        with self.assertRaises(ValueError):
            switches.area_env("nope")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "on"}), self.assertRaises(ValueError):
            switches.enabled("nope")


# ---------------------------------------------------------------- migration

class Migration(FreshStore):
    def objects(self):
        return sorted(self.raw().execute("SELECT type, name FROM sqlite_master").fetchall())

    def test_migrate_twice_changes_nothing(self):
        c = store.conn()
        before = self.objects()
        self.assertIn(("table", "firm_events"), before)
        self.assertIn(("table", "service_register"), before)
        self.assertIn(("table", "audit_log"), before)
        self.assertIn(("trigger", "audit_log_no_update"), before)
        self.assertEqual(store.migrate(c), [])
        self.assertEqual(store.migrate(c), [])
        self.assertEqual(self.objects(), before)

    def test_added_column_only_once(self):
        c = store.conn()
        with mock.patch.object(store, "ADDED_COLUMNS", (("service_register", "owner", "TEXT"),)):
            self.assertEqual(store.migrate(c), ["service_register.owner"])
            self.assertEqual(store.migrate(c), [])

    def test_next_to_existing_app_schema(self):
        # an engine.db written by the app before (other tables, WAL) keeps all its data
        c = sqlite3.connect(self.path)
        c.execute("CREATE TABLE users (name TEXT PRIMARY KEY)")
        c.execute("INSERT INTO users VALUES ('admin')")
        c.commit()
        c.close()
        store.conn()
        store.close()
        store.conn()
        self.assertEqual(self.raw().execute("SELECT name FROM users").fetchall(), [("admin",)])
        self.assertEqual(self.raw().execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_two_processes_migrate_at_once(self):
        code = """
            import sys
            from firm import store
            store.set_path(sys.argv[1])
            store.conn()
            print("ok")
        """
        e = dict(os.environ, PYTHONPATH=BACKEND)
        procs = [subprocess.Popen([sys.executable, "-c", textwrap.dedent(code), self.path], cwd=BACKEND,
                                  env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(4)]
        for p in procs:
            out, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, err)
            self.assertEqual(out.strip(), "ok")
        self.assertEqual(store.migrate(store.conn()), [])


# ---------------------------------------------------------------- events

class Events(FreshStore):
    def test_emit_off_does_nothing(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            self.assertIsNone(events.emit("task.done", {"id": 1}))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_EVENTS": "off"}):
            self.assertIsNone(events.emit("task.done", {"id": 1}))
        self.assertFalse(os.path.exists(self.path), "a switched-off bus must not even create the database")

    def test_emit_validates(self):
        for kind in ("", "Upper", "a b", "x" * 65, "../x", None):
            with self.assertRaises(ValueError, msg=kind):
                events.emit(kind)
        with self.assertRaises(ValueError):
            events.emit("ok", ["not", "an", "object"])
        with self.assertRaises(ValueError):
            events.emit("ok", {"big": "x" * (events.PAYLOAD_MAX + 1)})

    def test_claim_ack_once(self):
        a = events.emit("task.done", {"task": 7})
        b = events.emit("task.failed", {"task": 8})
        got = events.claim("chief", limit=10)
        self.assertEqual([e["id"] for e in got], [a, b])
        self.assertEqual(got[0]["payload"], {"task": 7})
        self.assertEqual(events.claim("other"), [], "a claimed event is not handed out twice")
        self.assertEqual(events.ack("chief", [a, b]), 2)
        self.assertEqual(events.ack("chief", [a, b]), 0, "a second ack changes nothing")
        self.assertEqual(events.claim("chief", now=time.time() + 10 ** 6), [], "acknowledged = never again")
        self.assertEqual(events.stats(), {"total": 2, "open": 0, "last_id": b})

    def test_kinds_filter(self):
        events.emit("a.one")
        b = events.emit("b.two")
        self.assertEqual([e["id"] for e in events.claim("x", kinds=["b.two"])], [b])

    def test_lease_expiry_goes_to_next_reader_only(self):
        t = 1_000_000.0
        i = events.emit("x.y", now=t)
        self.assertEqual(len(events.claim("a", lease_s=10, now=t)), 1)
        self.assertEqual(events.claim("b", now=t + 5), [])
        got = events.claim("b", lease_s=10, now=t + 11)
        self.assertEqual([e["id"] for e in got], [i])
        self.assertEqual(got[0]["deliveries"], 2)
        self.assertEqual(events.ack("a", [i]), 0, "the first reader lost its claim")
        self.assertEqual(events.ack("b", [i]), 1)

    def test_bad_consumer(self):
        for c in ("", "a b", "x" * 65, None):
            with self.assertRaises(ValueError):
                events.claim(c)

    def test_since_is_read_only(self):
        ids = [events.emit("k.%d" % n) for n in range(5)]
        self.assertEqual([e["id"] for e in events.since(ids[1], limit=2)], ids[2:4])
        self.assertEqual([e["id"] for e in events.since(0, kind="k.4")], [ids[4]])
        self.assertEqual(len(events.claim("chief", limit=10)), 5, "the feed claimed nothing")

    def test_retention_30_days(self):
        now = time.time()
        old = events.emit("old.one", now=now - 31 * 86400)
        events.claim("chief", now=now)
        new = events.emit("new.one", now=now - 29 * 86400)
        self.assertEqual(events.prune(now=now), 1)
        self.assertEqual([e["id"] for e in events.since(0)], [new])
        self.assertNotEqual(old, new)

    def test_exactly_once_with_two_reader_processes(self):
        n = 300
        for k in range(n):
            events.emit("load.event", {"n": k})
        store.close()
        code = """
            import json, sys, time
            from firm import events, store
            store.set_path(sys.argv[1])
            mine, empty = [], 0
            while empty < 5:
                got = events.claim(sys.argv[2], limit=7, lease_s=600)
                if not got:
                    empty += 1
                    time.sleep(0.02)
                    continue
                empty = 0
                ids = [e["id"] for e in got]
                if events.ack(sys.argv[2], ids) != len(ids):
                    raise SystemExit("ack lost")
                mine += ids
            print(json.dumps(mine))
        """
        e = dict(os.environ, PYTHONPATH=BACKEND)
        procs = [subprocess.Popen([sys.executable, "-c", textwrap.dedent(code), self.path, name], cwd=BACKEND,
                                  env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for name in ("reader-a", "reader-b")]
        got = []
        for p in procs:
            out, err = p.communicate(timeout=300)
            self.assertEqual(p.returncode, 0, err)
            got.append(json.loads(out))
        a, b = set(got[0]), set(got[1])
        self.assertFalse(a & b, "an event reached both readers")
        self.assertEqual(len(got[0]) + len(got[1]), n, "an event was delivered twice to one reader")
        self.assertEqual(a | b, {e["id"] for e in events.since(0, limit=500)})
        self.assertEqual(store.query_one("SELECT MAX(deliveries) FROM firm_events")[0], 1)
        self.assertEqual(events.stats()["open"], 0)


# ---------------------------------------------------------------- audit

class Audit(FreshStore):
    def fill(self, n=5):
        return [audit.append("admin", "settings.change", "line%d" % k, {"k": k}) for k in range(n)]

    def test_chain_intact(self):
        self.assertEqual(audit.verify()["ok"], True)
        self.assertEqual(self.fill(), [1, 2, 3, 4, 5])
        res = audit.verify()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["count"], 5)
        self.assertEqual(audit.read_head()["id"], 5)
        self.assertEqual(audit.main(["verify"]), 0)
        self.assertEqual(audit.recent(2)[0]["id"], 5)

    def test_off_writes_nothing(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_AUDIT": "off"}):
            self.assertIsNone(audit.append("admin", "x"))
        self.assertFalse(os.path.exists(self.path))

    def test_validates(self):
        for actor in ("", "a b", "x" * 65, None):
            with self.assertRaises(ValueError):
                audit.append(actor, "x")

    def test_database_refuses_update_and_delete(self):
        self.fill(2)
        c = self.raw()
        with self.assertRaises(sqlite3.DatabaseError):
            c.execute("UPDATE audit_log SET detail='x' WHERE id=1")
        with self.assertRaises(sqlite3.DatabaseError):
            c.execute("DELETE FROM audit_log WHERE id=2")

    def tamper(self, *sql):
        c = self.raw()
        c.execute("DROP TRIGGER audit_log_no_update")
        c.execute("DROP TRIGGER audit_log_no_delete")
        for s in sql:
            c.execute(s)

    def test_changed_line_detected(self):
        self.fill()
        self.tamper("UPDATE audit_log SET detail='{\"k\":99}' WHERE id=3")
        res = audit.verify()
        self.assertFalse(res["ok"])
        self.assertEqual(res["first_bad"], 3)
        self.assertIn("changed", res["reason"])
        self.assertEqual(audit.main(["verify"]), 1)

    def test_recomputed_line_breaks_the_next_link(self):
        self.fill()
        r = store.query_one("SELECT * FROM audit_log WHERE id=3")
        forged = audit._hash(r["prev_hash"], 3, r["ts"], r["actor"], r["action"], r["target"], "forged")
        self.tamper("UPDATE audit_log SET detail='forged', hash='%s' WHERE id=3" % forged)
        res = audit.verify()
        self.assertFalse(res["ok"])
        self.assertEqual(res["first_bad"], 4)

    def test_deleted_middle_line_detected(self):
        self.fill()
        self.tamper("DELETE FROM audit_log WHERE id=2")
        res = audit.verify()
        self.assertFalse(res["ok"])
        self.assertEqual(res["first_bad"], 2)

    def test_removed_newest_lines_detected_by_anchor(self):
        self.fill()
        self.tamper("DELETE FROM audit_log WHERE id>=4")
        res = audit.verify()
        self.assertFalse(res["ok"])
        self.assertIn("removed", res["reason"])

    def test_missing_anchor_detected(self):
        self.fill(2)
        os.remove(audit.head_path())
        self.assertFalse(audit.verify()["ok"])

    def test_cli_usage(self):
        self.assertEqual(audit.main([]), 2)


# ---------------------------------------------------------------- register

class Register(FreshStore):
    def test_announce_beat_entries(self):
        register.announce("night-report", "Night report", "Writes the nightly report", switch="events", every_s=86400)
        register.beat("night-report", "ok", "done\nsecond line", next_run=time.time() + 3600)
        e = register.entries()[0]
        self.assertEqual((e["name"], e["title"], e["state"], e["detail"], e["switch"]),
                         ("night-report", "Night report", "ok", "done", "events"))
        self.assertTrue(e["last_run"])
        self.assertFalse(e["off"])
        self.assertTrue(e["switch_on"])
        self.assertFalse(e["stale"])
        register.announce("night-report", "Night report 2", "x", switch="events", every_s=86400)
        self.assertEqual(register.entries()[0]["state"], "ok", "announcing again keeps the run state")

    def test_stale_when_next_run_overdue(self):
        t = time.time()
        register.announce("job", "Job", "p", every_s=60)
        register.beat("job", "ok", next_run=t - 1000, now=t - 1060)
        self.assertTrue(register.entries(now=t)[0]["stale"])

    def test_names_are_slugs(self):
        for bad in ("../etc", "A", "a/b", "a.b", "x" * 49, "", "-a"):
            with self.assertRaises(ValueError, msg=bad):
                register.off_path(bad)
        with self.assertRaises(ValueError):
            register.announce("ok", "t", "p", switch="unknown-area")
        with self.assertRaises(ValueError):
            register.beat("ok", state="exploded")

    def test_kill_switch_file(self):
        register.announce("job", "Job", "p")
        self.assertTrue(register.set_off("job", True, actor="admin"))
        self.assertTrue(os.path.exists(os.path.join(self.t, "firm", "OFF-job")))
        self.assertTrue(register.is_off("job"))
        self.assertTrue(register.entries()[0]["off"])
        self.assertFalse(register.set_off("job", True), "unchanged")
        self.assertTrue(register.set_off("job", False))
        self.assertFalse(register.is_off("job"))
        self.assertEqual([r["action"] for r in reversed(audit.recent())], ["service.off", "service.on"])
        self.assertTrue(audit.verify()["ok"])
        self.assertEqual(register.main(["off", "job"]), 0)
        self.assertTrue(register.is_off("job"))
        self.assertEqual(register.main(["bogus"]), 2)


# ---------------------------------------------------------------- worker

def _kinds_without_report():
    """Event kinds as the worker tests care about them: the night report (default 05:30 UTC) is built by the same tick
    once its time of day has passed, so ``night_report.ready`` shows up only at some hours and is not part of these tests."""
    return [e["kind"] for e in events.since(0) if e["kind"] != "night_report.ready"]


class Worker(FreshStore):
    def test_off_only_heartbeat(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            self.assertEqual(worker.Worker().tick(), {})
            self.assertTrue(worker.healthy())
        self.assertFalse(os.path.exists(self.path), "switched off, the worker never opens the database")

    def test_health_from_heartbeat(self):
        self.assertFalse(worker.healthy())
        worker.write_heartbeat()
        self.assertTrue(worker.healthy())
        old = time.time() - 600
        os.utime(worker.heartbeat_path(), (old, old))
        self.assertFalse(worker.healthy())

    def test_on_runs_jobs_and_registers(self):
        w = worker.Worker()
        t = time.time()
        p = mock.patch.object(worker, "_update_watch", return_value="0 watched")   # no Docker in unit tests
        p.start()
        self.addCleanup(p.stop)
        self.assertEqual(w.tick(t), {"firm-worker": "ok", "firm-events-retention": "ok", "update-watch": "ok",
                                      "firm-book-deadlines": "ok", "issue-watch": "ok", "firm-plans": "ok", "firm-notify": "ok",
                                      "firm-knowledge": "ok", "firm-night-report": "ok", "chief": "ok"})
        names = {e["name"]: e for e in register.entries()}
        self.assertEqual(set(names), {"firm-worker", "firm-events-retention", "update-watch", "firm-book-deadlines", "firm-plans",
                                      "firm-notify", "firm-night-report", "issue-watch", "firm-knowledge", "chief"})
        self.assertEqual(names["update-watch"]["switch"], "update_watch")
        self.assertEqual(names["firm-events-retention"]["switch"], "events")
        # the Chief job creates its editable rules document once (knowledge.save); everything else is the start
        self.assertEqual([r["action"] for r in audit.recent() if r["action"] != "knowledge.save"], ["worker.start"])
        self.assertEqual(_kinds_without_report(), ["firm.worker.started"])
        # next tick: the hourly job is not due yet, the heartbeat job is
        self.assertEqual(w.tick(t + 31), {"firm-worker": "ok", "firm-notify": "ok", "firm-knowledge": "ok",
                                          "chief": "ok"})   # the 15-minute job is not due either
        self.assertEqual(len([r for r in audit.recent() if r["action"] == "worker.start"]), 1, "the start is recorded once")

    def test_retention_job_prunes(self):
        events.emit("old.event", now=time.time() - 40 * 86400)
        worker.Worker().tick()
        self.assertEqual(_kinds_without_report(), ["firm.worker.started"])

    def test_kill_switch_and_area_switch(self):
        register.set_off("firm-events-retention", True)
        w = worker.Worker()
        self.assertEqual(w.tick()["firm-events-retention"], "off")
        e = {x["name"]: x for x in register.entries()}["firm-events-retention"]
        self.assertEqual(e["state"], "off")
        self.assertIsNone(e["last_run"], "a skipped job did not run")
        register.set_off("firm-events-retention", False)
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_EVENTS": "off"}):
            w2 = worker.Worker()
            self.assertEqual(w2.tick()["firm-events-retention"], "off")

    def test_failing_job_does_not_stop_others(self):
        def boom():
            raise RuntimeError("source unreachable")
        jobs = [worker.Job("bad-job", "Bad", "p", 60, "events", boom),
                worker.Job("good-job", "Good", "p", 60, "events", lambda: "fine")]
        res = worker.Worker(jobs).tick()
        self.assertEqual(res, {"bad-job": "error", "good-job": "ok"})
        e = {x["name"]: x for x in register.entries()}
        self.assertIn("source unreachable", e["bad-job"]["detail"])

    def test_cli_health_and_once(self):
        env = {"AIWERKSTATT_DATA": self.t, "AIWERKSTATT_FIRM": "off"}
        self.assertEqual(run_py("import sys; from firm import worker; sys.exit(worker.main(['--health']))",
                                env=env).returncode, 1)
        r = run_py("import sys; from firm import worker; sys.exit(worker.main(['--once']))", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(run_py("import sys; from firm import worker; sys.exit(worker.main(['--health']))",
                                env=env).returncode, 0)

    def test_sigterm_stops_cleanly(self):
        env = dict(os.environ, PYTHONPATH=BACKEND, AIWERKSTATT_DATA=self.t, AIWERKSTATT_FIRM="on",
                   AIWERKSTATT_FIRM_TICK="1")
        p = subprocess.Popen([sys.executable, "-m", "firm.worker"], cwd=BACKEND, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.time() + 60
        while time.time() < deadline and not os.path.exists(os.path.join(self.t, "firm", "audit-head.json")):
            time.sleep(0.1)
        p.terminate()
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        self.assertIn("worker stopped", out)
        self.assertEqual([r["action"] for r in reversed(audit.recent()) if r["action"] != "knowledge.save"],
                         ["worker.start", "worker.stop"])
        self.assertTrue(audit.verify()["ok"])


# ---------------------------------------------------------------- import without background threads

class Background(unittest.TestCase):
    def test_import_app_without_background_threads(self):
        t = tempfile.mkdtemp(prefix="aiw-firm-bg-")
        self.addCleanup(shutil.rmtree, t, True)
        code = """
            import threading
            import app
            names = sorted(th.name for th in threading.enumerate())
            print(",".join(n for n in names if n in ("orchestrator", "ingest", "quota-controller", "review-runner")))
        """
        r = run_py(code, env={"AIWERKSTATT_DATA": t, "AIWERKSTATT_WORKSPACES": t, "AIWERKSTATT_BACKGROUND": "off"})
        if r.returncode != 0 and "ModuleNotFoundError" in r.stderr:
            self.skipTest("web dependencies not installed: %s" % r.stderr.strip().splitlines()[-1])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "")


# ---------------------------------------------------------------- API

class Api(FreshStore):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.admin = wk.app.test_client()
        with cls.admin.session_transaction() as s:
            s["user"] = [u for u in appstore.list_users() if u["role"] == "admin"][0]["name"]
        if not appstore.get_user("firm-member"):
            appstore.add_user("firm-member", "482916", role="member")
        cls.member = wk.app.test_client()
        with cls.member.session_transaction() as s:
            s["user"] = "firm-member"
        cls.anon = wk.app.test_client()
        names = {t["name"] for t in appstore.api_token_list()}
        for name in ("firm-coord", "firm-restricted"):
            if name in names:
                appstore.api_token_delete(name)
        cls.coord = appstore.api_token_create("firm-coord", "coordinator")
        cls.restricted = appstore.api_token_create("firm-restricted")

    ROUTES = ("/api/firm/register", "/api/firm/events?since=0", "/api/firm/audit/verify")

    def bearer(self, tok):
        return {"Authorization": "Bearer " + tok}

    def test_switch_off_routes_are_404_for_everyone(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            for url in self.ROUTES:
                for c, h in ((self.admin, {}), (self.member, {}), (self.anon, {}),
                             (self.anon, self.bearer(self.coord))):
                    r = c.get(url, headers=h)
                    self.assertEqual(r.status_code, 404, url)
                    self.assertEqual(r.get_json(), {"error": "Not found."})
            me = self.admin.get("/api/me").get_json()
            self.assertEqual(me["firm"], {"on": False, "env": "AIWERKSTATT_FIRM", "features": []})
        self.assertFalse(os.path.exists(self.path), "switched off, no request created the company tables")

    def test_area_switch_off_is_404(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_EVENTS": "off", "AIWERKSTATT_FIRM_AUDIT": "off"}):
            self.assertEqual(self.admin.get("/api/firm/events").status_code, 404)
            self.assertEqual(self.admin.get("/api/firm/audit/verify").status_code, 404)
            self.assertEqual(self.admin.get("/api/firm/register").status_code, 200)

    def test_admin_reads_everything(self):
        register.announce("demo-job", "Demo", "p", switch="events")
        a = events.emit("demo.event", {"x": 1})
        audit.append("admin", "demo.action")
        d = self.admin.get("/api/firm/register").get_json()
        self.assertEqual([s["name"] for s in d["services"]], ["demo-job"])
        self.assertEqual({f["key"] for f in d["features"]}, {"events", "register", "audit", "security", "book", "accounts", "update_watch", "trains", "quota", "tiers", "plans", "notify", "reports", "issues", "flow", "secrets", "knowledge", "chief"})
        d = self.admin.get("/api/firm/events?since=0").get_json()
        self.assertEqual([e["id"] for e in d["events"]], [a])
        self.assertEqual(d["next"], a)
        self.assertEqual(self.admin.get("/api/firm/events?since=%d" % a).get_json()["events"], [])
        self.assertEqual(self.admin.get("/api/firm/events?since=abc").status_code, 400)
        self.assertEqual(self.admin.get("/api/firm/audit/verify").get_json()["ok"], True)
        self.assertTrue(self.admin.get("/api/me").get_json()["firm"]["on"])
        # the feed never consumed the event
        self.assertEqual(len(events.claim("chief")), 1)

    def test_roles(self):
        for url in self.ROUTES:
            self.assertEqual(self.anon.get(url).status_code, 401, url)
            self.assertEqual(self.member.get(url).status_code, 403, url)
            self.assertEqual(self.anon.get(url, headers=self.bearer(self.restricted)).status_code, 401, url)
        # coordinator token: register and event feed read-only, never the audit check
        self.assertEqual(self.anon.get(self.ROUTES[0], headers=self.bearer(self.coord)).status_code, 200)
        self.assertEqual(self.anon.get(self.ROUTES[1], headers=self.bearer(self.coord)).status_code, 200)
        self.assertEqual(self.anon.get(self.ROUTES[2], headers=self.bearer(self.coord)).status_code, 401)

    def test_routes_are_get_only(self):
        for url in self.ROUTES:
            self.assertEqual(self.admin.post(url).status_code, 405, url)


# ---------------------------------------------------------------- compose and updater

class Compose(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8") as f:
            self.text = f.read()

    def service_block(self, name):
        start = self.text.index("\n  %s:\n" % name)
        rest = self.text[start + 1:]
        nxt = [i for i in (rest.find("\n  %s" % c) for c in "abcdefghijklmnopqrstuvwxyz") if i > 0]
        return rest[:min(nxt)] if nxt else rest

    def test_firm_service(self):
        b = self.service_block("firm")
        self.assertIn('command: ["python", "-m", "firm.worker"]', b)
        self.assertIn("image: aiwerkstatt-web:latest", b, "same image as web")
        self.assertIn("- data:/data", b)
        self.assertIn('"firm.worker", "--health"', b)
        self.assertIn("AIWERKSTATT_FIRM: ${AIWERKSTATT_FIRM:-off}", b, "master switch defaults to off")
        # Docker only through the proxy (update watch), never the socket itself
        self.assertNotIn("docker.sock", b, "no raw socket for the worker")
        for line in b.splitlines():
            if "DOCKER_HOST" in line:
                self.assertEqual(line.strip(), "DOCKER_HOST: tcp://dockerproxy:2375")
        self.assertNotIn("ports:", b)
        self.assertIn("AIWERKSTATT_FIRM: ${AIWERKSTATT_FIRM:-off}", self.service_block("web"))

    def test_updater_recreates_firm(self):
        with open(os.path.join(ROOT, "scripts", "self-update.sh"), encoding="utf-8") as f:
            s = f.read()
        keep = s.split('KEEP="${UPDATE_KEEP_SERVICES:-', 1)[1].split('}"', 1)[0].split()
        self.assertNotIn("firm", keep, "the updater must rebuild and recreate the firm worker like web")

    def test_compose_config_valid(self):
        if not shutil.which("docker"):
            self.skipTest("docker not installed")
        r = subprocess.run(["docker", "compose", "config", "--services"], cwd=ROOT, capture_output=True,
                           text=True, timeout=60)
        if r.returncode != 0 and "is not a docker command" in r.stderr:
            self.skipTest("docker compose plugin not installed")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("firm", r.stdout.split())


if __name__ == "__main__":
    unittest.main()
