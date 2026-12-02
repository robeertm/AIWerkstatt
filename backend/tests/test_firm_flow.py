"""Flow and capacity views (F2): firm/flow.py and firm/capacity.py (pure) and GET /api/firm/flow, /api/firm/capacity,
the department switch.

Run: cd backend && python3 -m unittest tests.test_firm_flow
"""
import json
import os
import time
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore, OFF_ENV  # noqa: E402  (sets up the temporary data dirs)

from firm import book, capacity, flow, store  # noqa: E402

PIN = "482916"
NOW = 1_800_000_000.0
H = 3600


def iso(ts):
    return store.iso(ts)


def req(rid=1, state="open", age_h=1, refs=None, project="shop", quote="Add a cart", waiting_for="", updated_h=None):
    since = NOW - age_h * H
    return {"id": rid, "quote": quote, "project": project, "state": state, "refs": refs or {"tasks": [], "plans": []},
            "waiting_for": waiting_for, "state_since": iso(since), "updated": iso(NOW - (age_h if updated_h is None else updated_h) * H),
            "accepted_at": iso(since) if state == "accepted" else None}


def fl(stage, working=False, waiting=False):
    return {"stage": stage, "working": working, "waiting": waiting}


def one(r, tasks=None, review=None, plans=None, role="admin"):
    out = flow.build([r], tasks, review, plans, role=role, project_name=lambda s: "Web shop", now=NOW)
    return out["items"][0] if out["items"] else None


def states(it):
    return {s["id"]: s["state"] for s in it["stations"]}


class Stations(unittest.TestCase):
    def test_fresh_open_request_is_with_the_chief_at_the_plan_station(self):
        it = one(req())
        self.assertEqual((it["current"], it["who"], it["blocked"]), ("plan", "chief", None))
        self.assertEqual(states(it), {"request": "done", "plan": "current", "build": "todo", "review": "todo",
                                      "release": "todo", "live": "todo", "accepted": "todo"})
        self.assertEqual((it["ref"], it["project"]), ("R-1", "Web shop"))

    def test_open_for_a_day_is_red_nobody_picked_it_up(self):
        it = one(req(age_h=25))
        self.assertEqual(it["blocked"]["reason"], "nobody_picked_up")
        self.assertEqual(it["blocked"]["hours"], 25)
        self.assertEqual(states(it)["plan"], "blocked")

    def test_building_task_puts_a_slot_on_it(self):
        r = req(state="in_progress", refs={"tasks": [7], "plans": []})
        it = one(r, {7: {"title": "Cart", "status": "running"}}, {7: fl("build", working=True)})
        self.assertEqual((it["current"], it["who"], it["blocked"]), ("build", "slot", None))
        self.assertEqual(states(it)["plan"], "done")
        self.assertEqual(it["links"]["tasks"], [{"id": 7, "title": "Cart"}])

    def test_queued_task_waits_for_a_slot_without_being_red(self):
        r = req(state="in_progress", refs={"tasks": [7], "plans": []})
        it = one(r, {7: {"title": "Cart", "status": "queued"}}, {7: fl("plan", waiting=True)})
        self.assertEqual((it["current"], it["waiting"], it["blocked"]), ("build", "queue", None))

    def test_review_release_live_follow_the_review_flow(self):
        r = req(state="in_progress", refs={"tasks": [7], "plans": []})
        for stage, cur, who in (("review", "review", "slot"), ("rework", "build", "slot"),
                                ("release", "release", "watch"), ("live", "live", "watch")):
            it = one(r, {7: {"title": "x", "status": "done"}}, {7: fl(stage)})
            self.assertEqual((it["current"], it["who"]), (cur, who), stage)
        it = one(r, {7: {"title": "x", "status": "done"}}, {7: fl("live")})
        self.assertEqual([s["state"] for s in it["stations"]], ["done"] * 5 + ["current", "todo"])
        self.assertTrue(it["links"]["releases"])

    def test_escalated_review_is_red_and_a_person_is_on_it(self):
        r = req(state="in_progress", refs={"tasks": [7, 8], "plans": []})
        it = one(r, {7: {"status": "done"}, 8: {"status": "running"}}, {7: fl("escalated"), 8: fl("build", working=True)})
        self.assertEqual((it["current"], it["who"], it["blocked"]["reason"]), ("review", "human", "review_escalated"))

    def test_failed_task_without_a_retry_is_red(self):
        r = req(state="in_progress", refs={"tasks": [7], "plans": []})
        it = one(r, {7: {"status": "failed"}})
        self.assertEqual((it["who"], it["blocked"]["reason"]), ("human", "task_failed"))
        r = req(state="in_progress", refs={"tasks": [7, 8], "plans": []})
        self.assertIsNone(one(r, {7: {"status": "failed"}, 8: {"status": "running"}})["blocked"])

    def test_waiting_for_human_is_red_with_the_statement(self):
        it = one(req(state="waiting_for_human", age_h=2, waiting_for="Which login?"))
        self.assertEqual((it["who"], it["blocked"]["reason"], it["waiting_for"]), ("human", "waiting_for_human", "Which login?"))

    def test_plans(self):
        r = req(state="planned", refs={"tasks": [], "plans": ["p1"]})
        self.assertEqual((one(r, plans={"p1": "draft"})["who"], one(r, plans={"p1": "draft"})["blocked"]["reason"]),
                         ("human", "plan_unapproved"))
        self.assertEqual(one(r, plans={"p1": "paused"})["blocked"]["reason"], "plan_paused")
        it = one(r, plans={"p1": "approved"})
        self.assertEqual((it["who"], it["blocked"], it["current"]), ("watch", None, "plan"))
        self.assertEqual(it["links"]["plans"], ["p1"])

    def test_published_waits_for_the_acceptance_and_goes_red_after_three_days(self):
        it = one(req(state="published", age_h=2))
        self.assertEqual((it["current"], it["who"], it["blocked"]), ("accepted", "human", None))
        self.assertEqual([s["state"] for s in it["stations"]], ["done"] * 6 + ["current"])
        it = one(req(state="published", age_h=73))
        self.assertEqual(it["blocked"]["reason"], "acceptance_overdue")
        self.assertEqual(states(it)["accepted"], "blocked")

    def test_stalled_after_a_week_without_change(self):
        r = req(state="in_progress", age_h=24 * 8, refs={"tasks": [7], "plans": []})
        it = one(r, {7: {"status": "running"}}, {7: fl("build", working=True)})
        self.assertEqual(it["blocked"]["reason"], "stalled")
        r = req(state="in_progress", age_h=24 * 8, updated_h=3, refs={"tasks": [7], "plans": []})
        self.assertIsNone(one(r, {7: {"status": "running"}}, {7: fl("build", working=True)})["blocked"])

    def test_accepted_is_all_green_and_leaves_after_a_week(self):
        it = one(req(state="accepted", age_h=5))
        self.assertEqual({s["state"] for s in it["stations"]}, {"done"})
        self.assertIsNone(it["who"])
        self.assertIsNone(one(req(state="accepted", age_h=24 * 8)))

    def test_dropped_is_not_part_of_the_flow(self):
        self.assertIsNone(one(req(state="dropped")))

    def test_order_and_counts(self):
        rs = [req(1, "accepted", age_h=3), req(2, "open", age_h=2), req(3, "waiting_for_human", age_h=30, waiting_for="x"),
              req(4, "open", age_h=26)]
        out = flow.build(rs, {}, {}, {}, project_name=lambda s: s, now=NOW)
        self.assertEqual([i["id"] for i in out["items"]], [3, 4, 2, 1])      # longest stuck first, accepted last
        self.assertEqual(out["counts"], {"total": 4, "blocked": 2, "human": 1, "chief": 2, "slot": 0, "watch": 0})

    def test_guest_gets_no_content_and_garbage_does_not_crash(self):
        out = flow.build([req()], role="guest", now=NOW)
        self.assertEqual((out["content"], out["items"]), (False, []))
        junk = {"id": 9, "state": "open", "refs": {"tasks": ["x", None, True, 3], "plans": None}, "quote": None}
        it = flow.build([junk], now=NOW)["items"][0]
        self.assertEqual(it["links"]["tasks"], [{"id": 3, "title": None}])

    def test_no_raw_identifiers_for_a_task_without_title(self):
        r = req(state="in_progress", refs={"tasks": [7], "plans": []})
        self.assertIsNone(one(r, {7: {"title": "  ", "status": "running"}})["links"]["tasks"][0]["title"])

    def test_long_task_lists_are_capped_and_counted(self):
        r = req(state="in_progress", refs={"tasks": list(range(1, 15)), "plans": []})
        it = one(r)
        self.assertEqual((len(it["links"]["tasks"]), it["links"]["tasks_more"]), (flow.TASKS_SHOWN, 14 - flow.TASKS_SHOWN))

    def test_deadlines_are_the_ones_of_the_book(self):
        self.assertEqual((flow.book.OPEN_H, flow.book.PUBLISHED_H, flow.book.STALLED_H), (24, 72, 168))


def snap(runs=(), max_=4, active=4, review=1, waiting=0):
    return {"max": max_, "active": active, "review_slots": review, "runs": list(runs), "waiting": waiting,
            "queue": [{"thread_id": 3, "slug": "shop", "title": "T", "urgent": False, "position": 1}],
            "waiting_list": [{"thread_id": 3, "start_text": "in about 10 minutes"}], "waiting_reason": None}


def run(tid, role="build", title="Cart", eta="about 20 minutes left"):
    return {"thread_id": tid, "role": role, "project": "shop", "title": title, "model": "m", "started_at": "2026-12-02 10:00:00",
            "eta_text": eta}


QUOTA = {"accounts": [{"id": "acc1", "name": "Main", "provider_label": "Claude", "kind": "subscription", "mode": "observe",
                       "state": "on_plan", "stale": False, "week": {"actual_pct": 40.0, "target_pct": 42.0, "gap_pct": -2.0},
                       "slots": {"cap": 3, "target": 3, "max": 4, "busy": 1, "waiting": 0, "reserve": 1, "hand_cap": None,
                                 "max_concurrent": None, "enforced": False}, "curve": {"big": "x"}, "events": [1, 2]}]}


class Capacity(unittest.TestCase):
    def test_departments_busy_idle_on_and_runs_with_remaining_time(self):
        d = capacity.build(snap([run(1), run(2, role="review", eta=None)]), "on", QUOTA, project_name=lambda s: "Web shop",
                           can_control=True)
        b, r = d["departments"]
        self.assertEqual((b["id"], b["total"], b["busy"], b["idle"], b["on"]), ("build", 3, 1, 2, True))
        self.assertEqual((r["id"], r["total"], r["busy"], r["idle"], r["on"]), ("review", 1, 1, 0, True))
        self.assertEqual(b["runs"][0]["eta_text"], "about 20 minutes left")
        self.assertEqual(b["runs"][0]["project"], "Web shop")
        self.assertTrue(d["can_control"])

    def test_switched_down_departments(self):
        d = capacity.build(snap(active=0), "off", None)
        self.assertEqual([x["on"] for x in d["departments"]], [False, False])

    def test_unlimited_pool_build_cannot_be_switched(self):
        d = capacity.build({"max": 0, "active": None, "runs": []}, "off", None)
        b = d["departments"][0]
        self.assertEqual((b["total"], b["idle"], b["switchable"], b["reason"]), (None, None, False, "unlimited"))

    def test_accounts_are_compact_and_only_for_admins(self):
        d = capacity.build(snap(), "on", QUOTA)
        a = d["accounts"][0]
        self.assertEqual((a["id"], a["actual_pct"], a["target_pct"], a["slots"]["cap"]), ("acc1", 40.0, 42.0, 3))
        self.assertNotIn("curve", a)
        self.assertNotIn("events", a)
        self.assertIsNone(capacity.build(snap(), "on", QUOTA, role="member")["accounts"])
        self.assertIsNone(capacity.build(snap(), "on", None)["accounts"])

    def test_queue_is_passed_on_and_guest_sees_nothing(self):
        d = capacity.build(snap(), "on", None)
        self.assertEqual(d["pool"]["queue"][0]["thread_id"], 3)
        self.assertEqual(d["pool"]["queue"][0]["project_name"], None)
        self.assertEqual(capacity.build(snap(), "on", None, project_name=lambda s: "Web shop")["pool"]["queue"][0]["project_name"], "Web shop")
        self.assertEqual(d["pool"]["waiting_list"][0]["start_text"], "in about 10 minutes")
        g = capacity.build(snap(), "on", QUOTA, role="guest")
        self.assertEqual((g["content"], g["departments"], g["pool"]["queue"], g["accounts"], g["can_control"]),
                         (False, [], [], None, False))

    def test_runs_are_capped(self):
        d = capacity.build(snap([run(i) for i in range(1, 40)], max_=0, active=None), "on", None)
        b = d["departments"][0]
        self.assertEqual((len(b["runs"]), b["more"]), (capacity.RUNS_MAX, 39 - capacity.RUNS_MAX))

    def test_garbage_snapshot_does_not_crash(self):
        d = capacity.build(None, None, {"accounts": None})
        self.assertEqual(len(d["departments"]), 2)


class Memory(FreshStore):
    def test_remember_and_recall(self):
        self.assertEqual(capacity.recall("build", 9), 9)
        capacity.remember("build", 3)
        self.assertEqual(capacity.recall("build", 9), 3)
        with self.assertRaises(ValueError):
            capacity.remember("kitchen", 1)


class Api(FreshStore):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        for name, role in (("flow-admin", "admin"), ("flow-member", "member")):
            if not appstore.get_user(name):
                appstore.add_user(name, PIN, role=role)
        cls.admin, cls.member, cls.anon = wk.app.test_client(), wk.app.test_client(), wk.app.test_client()
        for c, name in ((cls.admin, "flow-admin"), (cls.member, "flow-member")):
            with c.session_transaction() as s:
                s["user"] = name
        names = {t["name"] for t in appstore.api_token_list()}
        for n in ("flow-coord", "flow-restricted"):
            if n in names:
                appstore.api_token_delete(n)
        cls.coord = appstore.api_token_create("flow-coord", "coordinator")
        cls.restricted = appstore.api_token_create("flow-restricted")

    def setUp(self):
        super().setUp()
        wk._KILL_FAILS.clear()
        for p in (mock.patch.object(wk.ORCH, "pool_snapshot", lambda: snap([run(5), run(6, role="review")])),
                  mock.patch.object(wk.orch, "MAX_PARALLEL_RUNS", 4),
                  mock.patch.object(wk.pool_slots, "stored", lambda: self._active)):
            p.start()
            self.addCleanup(p.stop)
        self._active = None
        self._mode = {"mode": "on"}
        self.addCleanup(self._cleanup_files)

        def set_active(value, max_runs, who):
            before = wk.pool_slots.limit(max_runs)
            self._active = wk.pool_slots.parse(value, max_runs)
            return {"before": before, "after": self._active, "max": max_runs}
        for p in (mock.patch.object(wk.pool_slots, "set_active", set_active),
                  mock.patch.object(wk.review_jobs, "load_mode", lambda *a, **k: dict(self._mode)),
                  mock.patch.object(wk.review_jobs, "set_mode", self._set_mode)):
            p.start()
            self.addCleanup(p.stop)

    def _set_mode(self, mode, by, probe_max=None, reason="", **kw):
        self._mode = {"mode": mode}
        return {"mode": mode}, None

    def _cleanup_files(self):
        pass

    def bearer(self, tok):
        return {"Authorization": "Bearer " + tok}

    def add(self, **kw):
        d = {"quote": "Add a cart", "project": "shop"}
        d.update(kw)
        r = self.admin.post("/api/firm/requests", json=d)
        self.assertEqual(r.status_code, 201, r.get_json())
        return r.get_json()["request"]["id"]

    # ---- switches

    def test_switch_off_is_404_for_everyone_and_writes_nothing(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            for url in ("/api/firm/flow", "/api/firm/capacity"):
                for c, h in ((self.admin, {}), (self.member, {}), (self.anon, {}), (self.anon, self.bearer(self.coord))):
                    self.assertEqual(c.get(url, headers=h).status_code, 404, url)
            for url in ("/api/firm/capacity/departments/build/off", "/api/firm/capacity/departments/review/on"):
                self.assertEqual(self.admin.post(url, json={"pin": PIN}).status_code, 404, url)
        self.assertIsNone(self._active)

    def test_area_switch_off_is_404_only_here(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_FLOW": "off"}):
            self.assertEqual(self.admin.get("/api/firm/flow").status_code, 404)
            self.assertEqual(self.admin.get("/api/firm/capacity").status_code, 404)
            self.assertEqual(self.admin.get("/api/firm/requests").status_code, 200)

    # ---- roles

    def test_roles_read(self):
        for url in ("/api/firm/flow", "/api/firm/capacity"):
            self.assertEqual(self.anon.get(url).status_code, 401, url)
            self.assertEqual(self.anon.get(url, headers=self.bearer(self.restricted)).status_code, 401, url)
            self.assertEqual(self.admin.get(url).status_code, 200, url)
            self.assertEqual(self.member.get(url).status_code, 200, url)
            self.assertEqual(self.anon.get(url, headers=self.bearer(self.coord)).status_code, 200, url)

    def test_roles_write_department_switch(self):
        for dept in ("build", "review"):
            for how in ("off", "on"):
                url = "/api/firm/capacity/departments/%s/%s" % (dept, how)
                self.assertEqual(self.anon.post(url, json={"pin": PIN}).status_code, 401, url)
                self.assertEqual(self.member.post(url, json={"pin": PIN}).status_code, 403, url)
                # a coordinator token is no user for a write route
                self.assertEqual(self.anon.post(url, json={"pin": PIN}, headers=self.bearer(self.coord)).status_code, 401, url)
        self.assertIsNone(self._active)
        self.assertEqual(self._mode, {"mode": "on"})

    # ---- flow

    def test_flow_lists_requests_with_stations_and_hides_dropped(self):
        a = self.add(quote="First")
        b = self.add(quote="Second", refs={"tasks": [], "plans": ["p1"]})
        self.admin.post("/api/firm/requests/%d/status" % b, json={"state": "dropped"})
        d = self.admin.get("/api/firm/flow").get_json()
        self.assertEqual(d["format"], "firm-flow/1")
        self.assertEqual([i["id"] for i in d["items"]], [a])
        self.assertEqual(d["items"][0]["current"], "plan")
        self.assertEqual(len(d["stations"]), 7)
        self.assertTrue(d["book"])

    def test_flow_for_member_and_token_has_content(self):
        self.add()
        self.assertEqual(len(self.member.get("/api/firm/flow").get_json()["items"]), 1)
        self.assertEqual(len(self.anon.get("/api/firm/flow", headers=self.bearer(self.coord)).get_json()["items"]), 1)

    def test_flow_without_the_book_is_empty_not_an_error(self):
        self.add()
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_BOOK": "off"}):
            d = self.admin.get("/api/firm/flow").get_json()
        self.assertEqual((d["items"], d["book"]), ([], False))

    def test_flow_reads_linked_task_state(self):
        rid = self.add()
        with mock.patch.object(wk, "_flow_inputs", lambda rs: ({7: {"title": "Cart", "status": "running"}},
                                                               {7: fl("review", working=True)}, {})):
            self.admin.post("/api/firm/requests/%d/status" % rid, json={"state": "in_progress", "refs": {"tasks": [7]}})
            it = self.admin.get("/api/firm/flow").get_json()["items"][0]
        self.assertEqual((it["current"], it["who"]), ("review", "slot"))
        self.assertEqual(it["links"]["tasks"][0]["title"], "Cart")

    # ---- capacity

    def test_capacity_for_admin_member_token(self):
        d = self.admin.get("/api/firm/capacity").get_json()
        self.assertEqual(d["format"], "firm-capacity/1")
        self.assertTrue(d["can_control"])
        self.assertEqual([x["id"] for x in d["departments"]], ["build", "review"])
        self.assertEqual(d["pool"]["queue"][0]["thread_id"], 3)
        self.assertIsNone(self.member.get("/api/firm/capacity").get_json()["accounts"])
        self.assertFalse(self.member.get("/api/firm/capacity").get_json()["can_control"])
        self.assertIsNone(self.anon.get("/api/firm/capacity", headers=self.bearer(self.coord)).get_json()["accounts"])

    def test_capacity_accounts_for_admin_when_the_quota_area_is_on(self):
        with mock.patch.object(wk.quota_accounts, "view_all", lambda labels=None: QUOTA), \
                mock.patch.object(wk.quota_accounts, "enabled", lambda: True), \
                mock.patch.object(wk.firm_accounts, "migrate_legacy", lambda *a, **k: None):
            d = self.admin.get("/api/firm/capacity").get_json()
        self.assertTrue(d["quota_on"])
        self.assertEqual(d["accounts"][0]["id"], "acc1")

    # ---- department switch

    def post(self, dept, how, pin=PIN, client=None):
        return (client or self.admin).post("/api/firm/capacity/departments/%s/%s" % (dept, how), json={"pin": pin})

    def test_wrong_pin_changes_nothing_and_five_wrong_lock(self):
        for _ in range(5):
            self.assertEqual(self.post("build", "off", pin="000000").status_code, 403)
        self.assertEqual(self.post("build", "off").status_code, 429)
        self.assertIsNone(self._active)

    def test_build_off_and_on_returns_to_the_value_before(self):
        self._active = 2
        r = self.post("build", "off")
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self._active, 0)
        self.assertEqual(self.post("build", "on").status_code, 200)
        self.assertEqual(self._active, 2)

    def test_review_off_and_on_returns_to_the_mode_before(self):
        self._mode = {"mode": "probe"}
        self.assertEqual(self.post("review", "off").status_code, 200)
        self.assertEqual(self._mode["mode"], "off")
        self.assertEqual(self.post("review", "on").status_code, 200)
        self.assertEqual(self._mode["mode"], "probe")

    def test_unknown_department_and_unlimited_pool(self):
        self.assertEqual(self.post("kitchen", "off").status_code, 404)
        with mock.patch.object(wk.orch, "MAX_PARALLEL_RUNS", 0):
            r = self.post("build", "off")
        self.assertEqual((r.status_code, r.get_json()["code"]), (409, "unlimited"))

    def test_switch_is_written_to_the_audit_chain(self):
        from firm import audit
        self.post("review", "off")
        self.assertTrue(any(l["action"] == "capacity.department.off" and l["target"] == "review" for l in audit.recent()))


if __name__ == "__main__":
    unittest.main()
