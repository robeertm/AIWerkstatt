"""Night report (N1): section register, missing sources, order, wash, schedule, document, ticks, delivery, API.

Run: cd backend && python3 -m unittest tests.test_night_report
"""
import json
import os
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore  # noqa: E402  (sets up the temporary data dirs)
from tests.test_notify import EARLY, NIGHT, NOON, Fake, Secrets, ts  # noqa: E402

from firm import book, night_report as nr, notify, store  # noqa: E402

LATE_MORNING = ts(2026, 12, 2, 8, 0)


def _doc(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def section(summary, *items):
    return lambda ctx: {"summary": nr.msg("t.sum", summary), "items": list(items)}


def item(text, level="info", **kw):
    d = {"code": "t.item", "params": {}, "text": text, "level": level}
    d.update(kw)
    return d


class Base(FreshStore):
    def setUp(self):
        super().setUp()
        nr.reset_sections(defaults=False)
        self.addCleanup(nr.reset_sections)
        self.secrets = Secrets()
        p = mock.patch.object(notify, "_secret_store", lambda: self.secrets)
        p.start()
        self.addCleanup(p.stop)


class Register(Base):
    def test_order_follows_the_register_not_the_registration(self):
        nr.register_section("late", "Late", 90, section("l"))
        nr.register_section("early", "Early", 10, section("e"))
        nr.register_section("mid", "Mid", 50, section("m"))
        self.assertEqual(nr.section_keys(), ["early", "mid", "late"])
        self.assertEqual([s["key"] for s in nr.build(NOON)["sections"]], ["early", "mid", "late"])

    def test_a_missing_source_leaves_no_trace(self):
        nr.register_section("here", "Here", 10, section("ok", item("one")))
        nr.register_section("gone", "Gone", 20, lambda ctx: None)
        nr.register_section("empty", "Empty", 30, lambda ctx: {})

        def boom(ctx):
            raise RuntimeError("source is down")
        nr.register_section("broken", "Broken", 40, boom)
        body = nr.build(NOON)
        self.assertEqual([s["key"] for s in body["sections"]], ["here"])
        self.assertNotIn("Broken", json.dumps(body))
        self.assertNotIn("down", json.dumps(body))

    def test_overdue_first_then_attention_then_info(self):
        nr.register_section("i", "Issues", 10, section("s", item("a info"), item("b attention", "attention"),
                                                       item("c overdue", "overdue"), item("d overdue", "overdue")))
        texts = [i["text"] for i in nr.build(NOON)["sections"][0]["items"]]
        self.assertEqual(texts, ["c overdue", "d overdue", "b attention", "a info"])

    def test_cap_and_ids(self):
        nr.register_section("big", "Big", 10, section("s", *[item("n%d" % i) for i in range(45)]))
        sec = nr.build(NOON)["sections"][0]
        self.assertEqual((len(sec["items"]), sec["more"]), (nr.ITEMS_PER_SECTION, 15))
        ids = [i["id"] for i in sec["items"]]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual(ids, [i["id"] for i in nr.build(NOON)["sections"][0]["items"]], "ids are stable")

    def test_every_text_is_washed(self):
        tok = "sk-" + "Ab1" * 10
        nr.register_section("w", "W " + tok, 10, section("sum " + tok, item("pw: " + tok + " done", ref="r"),
                                                         {"code": "x", "params": {"k": tok}, "text": "p"}))
        out = json.dumps(nr.build(NOON))
        self.assertNotIn(tok, out)
        self.assertIn("[redacted:", out)

    def test_bad_section_key(self):
        for k in ("", "A", "a b", "1x", "x" * 40):
            with self.assertRaises(ValueError, msg=k):
                nr.register_section(k, "t", 1, section("s"))

    def test_defaults_come_in_and_a_source_registered_earlier_wins(self):
        nr.reset_sections(defaults=True)
        nr.register_section("tasks", "My tasks", 5, section("mine"))
        nr.build(NOON)
        self.assertIn("health", nr.section_keys())
        self.assertEqual(nr._SECTIONS["tasks"]["title"], "My tasks")


class Schedule(Base):
    def test_due_only_after_the_time_and_once_a_day(self):
        nr.register_section("a", "A", 10, section("s"))
        notify.save_settings({"report_time": "05:30"})
        self.assertFalse(nr.due(ts(2026, 12, 2, 5, 29)))
        self.assertTrue(nr.due(EARLY))
        self.assertTrue(nr.due(NOON), "a missed time is caught up the same day")
        rep = nr.generate(EARLY)
        self.assertEqual(rep["date"], "2026-12-02")
        self.assertFalse(nr.due(NOON))
        self.assertIsNone(nr.generate(NOON))
        self.assertTrue(nr.due(ts(2026, 12, 3, 5, 31)))

    def test_time_zone_and_switch(self):
        nr.register_section("a", "A", 10, section("s"))
        notify.save_settings({"report_time": "05:30", "tz": "Europe/Berlin"})
        self.assertFalse(nr.due(ts(2026, 12, 2, 4, 20)))      # 05:20 local
        self.assertTrue(nr.due(ts(2026, 12, 2, 4, 31)))       # 05:31 local
        notify.save_settings({"report_enabled": False})
        self.assertFalse(nr.due(NOON))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_REPORTS": "off"}):
            self.assertEqual(nr.run_due(NOON), "off")
            self.assertIsNone(nr.generate(NOON))

    def test_run_due_summary(self):
        nr.register_section("a", "A", 10, section("s", item("x")))
        self.assertEqual(nr.run_due(ts(2026, 12, 2, 5, 0)), "not due")
        self.assertEqual(nr.run_due(EARLY), "report 2026-12-02: 1 items")
        self.assertEqual(nr.run_due(NOON), "not due")

    def test_window_starts_where_the_last_report_ended(self):
        seen = []
        nr.register_section("a", "A", 10, lambda ctx: seen.append(ctx["since"]) or None)
        nr.generate(ts(2026, 12, 1, 5, 30))
        nr.generate(EARLY)
        self.assertEqual(seen[1], ts(2026, 12, 1, 5, 30))
        self.assertEqual(seen[0], ts(2026, 12, 1, 5, 30) - nr.DEFAULT_WINDOW_S)


class Document(Base):
    def make(self):
        nr.register_section("a", "Tasks", 10, section("2 done", item("fail one", "attention", ref="1"), item("note")))
        nr.register_section("b", "Releases", 20, section("none", item("late", "overdue", ref="2")))
        return nr.generate(EARLY)

    def test_markdown_document(self):
        rep = self.make()
        path = nr.doc_path("2026-12-02")
        self.assertTrue(path.endswith(os.path.join("knowledge", "notes", "reports", "2026-12-02.md")))
        text = _doc(path)
        self.assertTrue(text.startswith("---\nname: report-2026-12-02\ndescription: "))
        self.assertIn("  type: note", text)
        self.assertIn("## Tasks", text)
        self.assertIn("- [ ] fail one <!-- id:", text)
        self.assertIn("- [ ] OVERDUE: late <!-- id:", text)
        self.assertEqual(rep["items"], 3)

    def test_tick_untick_updates_view_and_document(self):
        rep = self.make()
        iid = rep["sections"][0]["items"][0]["id"]
        r = nr.set_checked("2026-12-02", iid, True, "robert")
        self.assertEqual((r["done"], r["open"]), (1, 2))
        self.assertIn("- [x] fail one", _doc(nr.doc_path("2026-12-02")))
        self.assertTrue(nr.get_report("2026-12-02")["sections"][0]["items"][0]["checked"])
        nr.set_checked("2026-12-02", iid, True, "robert")     # twice changes nothing
        self.assertEqual(nr.get_report("2026-12-02")["done"], 1)
        nr.set_checked("2026-12-02", iid, False, "robert")
        self.assertEqual(nr.get_report("2026-12-02")["done"], 0)
        self.assertIn("- [ ] fail one", _doc(nr.doc_path("2026-12-02")))

    def test_unknown_report_or_item(self):
        self.make()
        for day, iid in (("2026-12-09", "abcdef0123"), ("2026-12-02", "0000000000"), ("../x", "abcdef0123"),
                         ("2026-12-02", "zz")):
            with self.assertRaises(LookupError, msg=(day, iid)):
                nr.set_checked(day, iid, True, "x")
        self.assertIsNone(nr.get_report("nope"))

    def test_forced_rebuild_keeps_ticks_and_does_not_announce_again(self):
        rep = self.make()
        iid = rep["sections"][0]["items"][0]["id"]
        nr.set_checked("2026-12-02", iid, True, "robert")
        again = nr.generate(NOON, force=True, deliver=True)
        self.assertEqual(again["done"], 1)
        self.assertEqual(len(nr.list_reports()), 1)

    def test_list_and_retention(self):
        nr.register_section("a", "A", 10, section("s", item("x", "attention")))
        for d in range(1, 4):
            nr.generate(ts(2026, 12, d, 6, 0))
        lst = nr.list_reports()
        self.assertEqual([r["date"] for r in lst], ["2026-12-03", "2026-12-02", "2026-12-01"])
        self.assertEqual(lst[0]["sections"], [{"key": "a", "title": "A", "items": 1, "attention": 1}])
        with mock.patch.object(nr, "KEEP_REPORTS", 2):
            nr.generate(ts(2026, 12, 4, 6, 0))
        self.assertEqual(len(nr.list_reports()), 2)


class Delivery(Base):
    def setUp(self):
        super().setUp()
        self.secrets.set_secret("notify:webhook_url", "https://hook.example/h")
        nr.register_section("a", "Tasks", 10, section("3 done", item("x", "attention")))

    def test_the_finished_report_is_announced_once_at_level_a(self):
        notify.save_settings({"channel": "webhook", "base_url": "https://aiw.example"})
        rep = nr.generate(LATE_MORNING)
        self.assertTrue(rep["delivered"])
        ad = Fake()
        notify.flush(LATE_MORNING, ad)
        level, title, text, source = ad.sent[0]
        self.assertEqual((level, title, source), ("A", "Night report 2026-12-02", "report"))
        self.assertIn("1 items, 1 need attention", text)
        self.assertIn("Tasks: 3 done", text)
        self.assertTrue(text.endswith("https://aiw.example/#/reports"))

    def test_a_report_built_in_quiet_hours_arrives_when_they_end(self):
        notify.save_settings({"channel": "webhook"})
        nr.generate(EARLY)
        ad = Fake()
        notify.flush(EARLY, ad)
        self.assertEqual(ad.sent, [])
        notify.flush(ts(2026, 12, 2, 7, 1), ad)
        self.assertEqual(len(ad.sent), 1)

    def test_german_message_and_manual_run_sends_nothing(self):
        notify.save_settings({"channel": "webhook", "lang": "de"})
        nr.generate(LATE_MORNING, deliver=False)
        self.assertEqual(notify.stats()["pending"], 0)
        nr.generate(LATE_MORNING, force=True, deliver=True)
        self.assertEqual(notify.stats()["pending"], 0, "a forced rebuild never announces again")
        with store.tx() as c:
            c.execute("DELETE FROM night_reports")
        nr.generate(LATE_MORNING)
        r = store.query_one("SELECT title FROM notify_queue")
        self.assertEqual(r["title"], "Nachtbericht 2026-12-02")

    def test_c_and_d_end_up_in_the_notices_section(self):
        nr.reset_sections()
        notify.save_settings({"channel": "none"})
        notify.send("C", "Gate green", "app", source="release", now=NOON - 100)
        notify.send("D", "tick", source="firm", now=NOON - 90)
        body = nr.build(NOON, NOON - 3600)
        sec = {s["key"]: s for s in body["sections"]}["notices"]
        self.assertEqual([i["text"] for i in sec["items"]], ["[release] Gate green"])
        self.assertEqual(sec["summary"]["params"], {"notes": 1, "counted": 1})


class DefaultSources(Base):
    def setUp(self):
        super().setUp()
        nr.reset_sections()

    def test_empty_install_builds_without_error(self):
        body = nr.build(NOON)
        keys = [s["key"] for s in body["sections"]]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertNotIn("issues", keys)      # that source is not built yet: no section, no hint

    def test_overdue_requests_show_up_as_decisions_due(self):
        r = book.create_request({"quote": "Please do the thing", "project": "proj"}, "robert", now=NOON - 5 * 86400)
        due = book.due_requests(NOON)
        self.assertEqual([(d["id"], why) for d, why in due], [(r["id"], "unanswered")])
        sec = {s["key"]: s for s in nr.build(NOON)["sections"]}["decisions"]
        self.assertEqual(sec["items"][0]["level"], "overdue")
        self.assertTrue(sec["items"][0]["code"].startswith("decisions.due."))

    def test_tasks_and_health_sources_report_real_data(self):
        import db
        # The task table of the shared engine database is written by many other tests (and worker threads they start),
        # so this test works on a private database of its own and counts nothing but its own rows.
        old_conn, old_path = db._conn, db._DB
        db._conn, db._DB = None, os.path.join(self.t, "tasks-private.db")

        def restore():
            if db._conn is not None:
                db._conn.close()
            db._conn, db._DB = old_conn, old_path
        self.addCleanup(restore)
        open_before = 0
        tid = db.execute("INSERT INTO threads(project_id, title, created_at) VALUES ('p', 'Fix the thing', '2026-12-02T01:00:00Z')").lastrowid
        db.execute("INSERT INTO tasks(thread_id, kind, status, created_at, finished_at, error) VALUES (?, 'new', 'failed', "
                   "'2026-12-02T01:00:00Z', '2026-12-02T02:00:00Z', 'boom')", (tid,))
        db.execute("INSERT INTO tasks(thread_id, kind, status, created_at, finished_at) VALUES (?, 'new', 'done', "
                   "'2026-12-02T01:00:00Z', '2026-12-02T03:00:00Z')", (tid,))
        from firm import register
        register.announce("svc-a", "Service A", "p", every_s=60)
        register.beat("svc-a", "error", "it broke", now=NOON - 100)
        secs = {s["key"]: s for s in nr.build(NOON, ts(2026, 12, 2, 0, 0))["sections"]}
        t = secs["tasks"]
        self.assertEqual(t["summary"]["params"], {"done": 1, "failed": 1, "open": open_before})
        self.assertEqual(t["items"][0]["code"], "tasks.failed")
        self.assertIn("Fix the thing", t["items"][0]["text"])
        h = secs["health"]
        self.assertEqual(h["items"][0]["level"], "attention")
        self.assertIn("Service A", h["items"][0]["text"])

    def test_switched_off_areas_leave_their_section_out(self):
        book.create_request({"quote": "Old", "project": "proj"}, "robert", now=NOON - 5 * 86400)
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_BOOK": "off", "AIWERKSTATT_FIRM_REGISTER": "off"}):
            keys = [s["key"] for s in nr.build(NOON)["sections"]]
        self.assertNotIn("decisions", keys)
        self.assertNotIn("health", keys)


class Api(Base):
    @classmethod
    def setUpClass(cls):
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.wk = wk
        for name, role in (("nr-admin", "admin"), ("nr-member", "member")):
            if not appstore.get_user(name):
                appstore.add_user(name, "482916", role=role)

    def setUp(self):
        super().setUp()
        self.c = {}
        for who in ("admin", "member"):
            c = self.wk.app.test_client()
            with c.session_transaction() as s:
                s["user"] = "nr-" + who
            self.c[who] = c

    def test_run_list_get_tick(self):
        nr.register_section("a", "Tasks", 10, section("s", item("x", "attention", ref="1")))
        a = self.c["admin"]
        self.assertEqual(a.get("/api/firm/reports").get_json()["reports"], [])
        r = a.post("/api/firm/reports/run")
        self.assertEqual(r.status_code, 200)
        day = r.get_json()["date"]
        lst = a.get("/api/firm/reports").get_json()
        self.assertEqual((lst["reports"][0]["date"], lst["report_time"], lst["can_edit"]), (day, "05:30", True))
        rep = a.get("/api/firm/reports/%s" % day).get_json()
        iid = rep["sections"][0]["items"][0]["id"]
        self.assertEqual(a.get("/api/firm/reports/1999-01-01").status_code, 404)
        self.assertEqual(a.post("/api/firm/reports/%s/items/%s" % (day, iid), json={"checked": "yes"}).status_code, 400)
        r = a.post("/api/firm/reports/%s/items/%s" % (day, iid), json={"checked": True})
        self.assertEqual((r.status_code, r.get_json()["done"]), (200, 1))
        self.assertEqual(a.post("/api/firm/reports/%s/items/0000000000" % day, json={"checked": True}).status_code, 404)

    def test_member_and_anonymous_are_kept_out(self):
        for method, url in (("get", "/api/firm/reports"), ("get", "/api/firm/reports/2026-12-02"),
                            ("post", "/api/firm/reports/run")):
            self.assertEqual(getattr(self.wk.app.test_client(), method)(url).status_code, 401, url)
            self.assertEqual(getattr(self.c["member"], method)(url).status_code, 403, url)

    def test_switch_off_is_404(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_REPORTS": "off"}):
            self.assertEqual(self.c["admin"].get("/api/firm/reports").status_code, 404)
            self.assertEqual(self.c["admin"].post("/api/firm/reports/run").status_code, 404)


class Worker(Base):
    def test_jobs_are_announced_and_run(self):
        from firm import register, worker
        names = [j.name for j in worker.default_jobs()]
        self.assertIn("firm-notify", names)
        self.assertIn("firm-night-report", names)
        nr.register_section("a", "A", 10, section("s", item("x")))
        w = worker.Worker()
        # The jobs read the clock themselves (``run_due()`` takes no argument), so pin it to the test day;
        # without this the test only passed on the calendar day of EARLY.
        with mock.patch("time.time", return_value=EARLY):
            res = w.tick(EARLY)
        self.assertEqual(res["firm-notify"], "ok")
        self.assertEqual(res["firm-night-report"], "ok")
        self.assertIsNotNone(nr.get_report("2026-12-02"))
        by = {e["name"]: e for e in register.entries()}
        self.assertTrue(by["firm-night-report"]["detail"].startswith("report 2026-12-02"))


if __name__ == "__main__":
    unittest.main()
