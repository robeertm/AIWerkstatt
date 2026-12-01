"""Company view (F1): firm/view.py (pure) and GET /api/firm + the kill switch routes.

Run: cd backend && python3 -m unittest tests.test_firm_view
"""
import os
import time
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore, OFF_ENV  # noqa: E402  (sets up the temporary data dirs)

from firm import audit, register, view  # noqa: E402

PIN = "482916"


def run(tid, role="build", project="shop", title="Add a cart", model="claude-sonnet-5-5"):
    return {"thread_id": tid, "role": role, "project": project, "title": title, "model": model,
            "started_at": "2026-12-02 10:00:00"}


def snap(runs=(), max_=4, active=4, review=1, waiting=0):
    return {"max": max_, "active": active, "review_slots": review, "runs": list(runs), "waiting": waiting}


class Pure(unittest.TestCase):
    def dept(self, d, i):
        return d["departments"][i]

    def test_idle_pool_has_idle_tiles_per_department(self):
        d = view.build(snap(), [])
        b, r = self.dept(d, 0), self.dept(d, 1)
        self.assertEqual((b["id"], b["total"], b["busy"], b["idle"]), ("build", 3, 0, 3))
        self.assertEqual((r["id"], r["total"], r["busy"], r["idle"]), ("review", 1, 0, 1))
        self.assertEqual([t["state"] for t in b["tiles"]], ["idle"] * 3)

    def test_busy_runs_land_in_their_department_with_plain_names(self):
        d = view.build(snap([run(7), run(8, role="review")]), [], project_name=lambda s: "Web shop")
        b, r = self.dept(d, 0), self.dept(d, 1)
        self.assertEqual((b["busy"], b["idle"]), (1, 2))
        self.assertEqual((r["busy"], r["idle"]), (1, 0))
        t = b["tiles"][0]
        self.assertEqual((t["state"], t["thread_id"], t["title"], t["project"]), ("busy", 7, "Add a cart", "Web shop"))
        self.assertEqual(r["tiles"][0]["thread_id"], 8)

    def test_shared_pool_reviewer_takes_a_builder_slot(self):
        d = view.build(snap([run(1, role="review")], review=0), [])
        b, r = self.dept(d, 0), self.dept(d, 1)
        self.assertEqual((b["total"], b["busy"], b["idle"]), (4, 0, 3))
        self.assertEqual((r["total"], r["busy"], r["idle"]), (0, 1, 0))

    def test_unlimited_pool_draws_only_busy_tiles(self):
        d = view.build(snap([run(1), run(2)], max_=0, active=None, review=0), [])
        b = self.dept(d, 0)
        self.assertIsNone(b["total"])
        self.assertIsNone(b["idle"])
        self.assertEqual([t["state"] for t in b["tiles"]], ["busy", "busy"])

    def test_pool_switched_down_to_zero(self):
        d = view.build(snap(max_=4, active=0, review=0), [])
        self.assertEqual(self.dept(d, 0)["tiles"], [])
        self.assertEqual(d["pool"]["active"], 0)

    def test_tiles_are_capped_and_counted(self):
        d = view.build(snap([run(i) for i in range(40)], max_=0, active=None, review=0), [])
        b = self.dept(d, 0)
        self.assertEqual(len(b["tiles"]), view.TILES_MAX)
        self.assertEqual(b["more"], 40 - view.TILES_MAX)
        self.assertEqual(b["busy"], 40)

    def test_untitled_task_and_unknown_project_are_none_not_raw(self):
        d = view.build(snap([run(1, title="  ", project="x")]), [], project_name=lambda s: "")
        t = self.dept(d, 0)["tiles"][0]
        self.assertIsNone(t["title"])
        self.assertIsNone(t["project"])

    def test_guest_gets_no_content(self):
        d = view.build(snap([run(1)]), [{"name": "a"}], role="guest", can_control=True)
        self.assertFalse(d["content"])
        self.assertEqual((d["departments"], d["services"], d["can_control"]), ([], [], False))
        self.assertEqual(d["chief"]["state"], "not_set_up")

    def test_chief_not_set_up(self):
        c = view.build(snap(), [])["chief"]
        self.assertEqual(c, {"state": "not_set_up", "mode": None, "model": None, "last_run": None, "open_questions": 0})

    def test_service_names_in_plain_text(self):
        self.assertEqual(view.humanize("firm-events_retention"), "Firm events retention")
        row = view.service_row({"name": "firm-worker", "title": None, "purpose": None, "state": "ok", "off": 0})
        self.assertEqual((row["title"], row["purpose"], row["state"]), ("Firm worker", "", "ok"))
        self.assertEqual(view.service_row({"name": "x", "title": "X", "state": "ok", "off": True})["state"], "off")

    def test_garbage_snapshot_does_not_crash(self):
        d = view.build(None, None)
        self.assertEqual(d["departments"][0]["tiles"], [])
        d = view.build({"runs": ["x", None, 3], "review_slots": True, "max": True, "active": None}, [])
        self.assertTrue(d["content"])


class Api(FreshStore):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        for name, role in (("view-admin", "admin"), ("view-member", "member")):
            if not appstore.get_user(name):
                appstore.add_user(name, PIN, role=role)
        cls.admin, cls.member, cls.anon = wk.app.test_client(), wk.app.test_client(), wk.app.test_client()
        for c, name in ((cls.admin, "view-admin"), (cls.member, "view-member")):
            with c.session_transaction() as s:
                s["user"] = name
        names = {t["name"] for t in appstore.api_token_list()}
        for n in ("view-coord", "view-restricted"):
            if n in names:
                appstore.api_token_delete(n)
        cls.coord = appstore.api_token_create("view-coord", "coordinator")
        cls.restricted = appstore.api_token_create("view-restricted")

    def setUp(self):
        super().setUp()
        wk._KILL_FAILS.clear()
        p = mock.patch.object(wk.ORCH, "pool_snapshot", lambda: snap([run(5), run(6, role="review")]))
        p.start()
        self.addCleanup(p.stop)

    def bearer(self, tok):
        return {"Authorization": "Bearer " + tok}

    def test_switch_off_is_404_for_everyone_and_writes_nothing(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            for c, h in ((self.admin, {}), (self.member, {}), (self.anon, {}), (self.anon, self.bearer(self.coord))):
                self.assertEqual(c.get("/api/firm", headers=h).status_code, 404)
                self.assertEqual(c.post("/api/firm/services/firm-worker/off", json={"pin": PIN}, headers=h).status_code, 404)
        self.assertFalse(os.path.exists(self.path))

    def test_admin_and_member_see_the_chart(self):
        for c in (self.admin, self.member):
            d = c.get("/api/firm").get_json()
            self.assertEqual(d["format"], view.FORMAT)
            self.assertTrue(d["content"])
            self.assertEqual([x["id"] for x in d["departments"]], ["build", "review"])
            self.assertEqual(d["departments"][0]["tiles"][0]["thread_id"], 5)
            self.assertEqual(d["departments"][1]["tiles"][0]["thread_id"], 6)
        self.assertTrue(self.admin.get("/api/firm").get_json()["can_control"])
        self.assertFalse(self.member.get("/api/firm").get_json()["can_control"])

    def test_services_come_from_the_register(self):
        register.announce("firm-worker", "Company worker", "Runs the schedulers", switch="register", every_s=30)
        register.beat("firm-worker", "ok", "alive")
        d = self.admin.get("/api/firm").get_json()
        row = [s for s in d["services"] if s["name"] == "firm-worker"][0]
        self.assertEqual((row["title"], row["state"], row["off"]), ("Company worker", "ok", False))

    def test_register_area_off_hides_services_only(self):
        register.announce("firm-worker", "Company worker", "x", switch="register", every_s=30)
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_REGISTER": "off"}):
            d = self.admin.get("/api/firm").get_json()
        self.assertEqual(d["services"], [])
        self.assertEqual(len(d["departments"]), 2)

    def test_anonymous_and_tokens(self):
        self.assertEqual(self.anon.get("/api/firm").status_code, 401)
        self.assertEqual(self.anon.get("/api/firm", headers=self.bearer(self.coord)).status_code, 200)
        self.assertEqual(self.anon.get("/api/firm", headers=self.bearer(self.restricted)).status_code, 401)
        d = self.anon.get("/api/firm", headers=self.bearer(self.coord)).get_json()
        self.assertFalse(d["can_control"], "a token never controls anything")

    def test_unknown_role_is_a_guest(self):
        with mock.patch.object(wk, "current_user", lambda: {"name": "g", "role": "guest"}):
            d = self.anon.get("/api/firm").get_json()
        self.assertFalse(d["content"])
        self.assertEqual(d["departments"], [])

    def test_get_only(self):
        for c in (self.admin, self.member, self.anon):
            self.assertEqual(c.post("/api/firm", json={}).status_code, 405)
            self.assertEqual(c.delete("/api/firm").status_code, 405)

    # ---- kill switch ----
    def setup_service(self):
        register.announce("demo-job", "Demo job", "Does nothing", switch="register", every_s=60)
        self.addCleanup(lambda: os.path.exists(register.off_path("demo-job")) and os.remove(register.off_path("demo-job")))

    def test_kill_needs_the_admins_own_pin(self):
        self.setup_service()
        u = "/api/firm/services/demo-job/off"
        self.assertEqual(self.admin.post(u, json={}).status_code, 403)
        self.assertEqual(self.admin.post(u, json={"pin": "000000"}).status_code, 403)
        self.assertFalse(register.is_off("demo-job"))
        r = self.admin.post(u, json={"pin": PIN})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["changed"])
        self.assertEqual(r.get_json()["service"]["state"], "off")
        self.assertTrue(register.is_off("demo-job"))
        self.assertTrue(self.admin.get("/api/firm").get_json()["services"][0]["off"])
        self.assertFalse(self.admin.post(u, json={"pin": PIN}).get_json()["changed"], "second time changes nothing")
        r = self.admin.post("/api/firm/services/demo-job/on", json={"pin": PIN})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(register.is_off("demo-job"))
        actions = [a["action"] for a in audit.recent(10)]
        self.assertIn("service.off", actions)
        self.assertIn("service.on", actions)
        self.assertNotIn(PIN, str(audit.recent(10)))

    def test_kill_roles(self):
        self.setup_service()
        u = "/api/firm/services/demo-job/off"
        self.assertEqual(self.member.post(u, json={"pin": PIN}).status_code, 403)
        self.assertEqual(self.anon.post(u, json={"pin": PIN}).status_code, 401)
        for tok in (self.coord, self.restricted):
            self.assertIn(self.anon.post(u, json={"pin": PIN}, headers=self.bearer(tok)).status_code, (401, 403))
        self.assertFalse(register.is_off("demo-job"))
        for method in ("put", "delete"):
            self.assertEqual(getattr(self.admin, method)(u).status_code, 405)

    def test_kill_unknown_or_bad_names_are_404_and_create_no_file(self):
        for name in ("nope", "UP", "a" * 80, "x.y"):
            self.assertEqual(self.admin.post("/api/firm/services/%s/off" % name, json={"pin": PIN}).status_code, 404, name)
        self.assertEqual([n for n in os.listdir(os.path.dirname(register.off_path("x"))) if n.startswith("OFF-")]
                         if os.path.isdir(os.path.dirname(register.off_path("x"))) else [], [])

    def test_wrong_pins_lock_the_confirmation(self):
        self.setup_service()
        u = "/api/firm/services/demo-job/off"
        for _ in range(wk.KILL_FAILS_MAX):
            self.assertEqual(self.admin.post(u, json={"pin": "111111"}).status_code, 403)
        r = self.admin.post(u, json={"pin": PIN})
        self.assertEqual(r.status_code, 429, "even the right PIN waits while locked")
        self.assertFalse(register.is_off("demo-job"))
        wk._KILL_FAILS["view-admin"] = [time.time() - wk.KILL_FAILS_WINDOW_S - 1] * wk.KILL_FAILS_MAX
        self.assertEqual(self.admin.post(u, json={"pin": PIN}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
