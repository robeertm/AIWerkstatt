"""Plans in the app (P1): the projectplan/2 engine on the database, drafts, approval, controls, worker, runway, API.

Run: cd backend && python3 -m unittest tests.test_plans_service

The engine itself is tested by ``scripts/chain/test_projectplan.py`` (unchanged); here the same engine runs over the
app's tables with a scripted task system, plus one test with the real internal task function. Every test starts with
empty plan tables (the database file may be shared with other test modules, so only plan tables are touched).
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT = os.path.dirname(BACKEND)
_TMP_DATA = tempfile.mkdtemp(prefix="aiw-plans-data-")
_TMP_WS = tempfile.mkdtemp(prefix="aiw-plans-ws-")
os.environ.setdefault("AIWERKSTATT_DATA", _TMP_DATA)
os.environ.setdefault("AIWERKSTATT_WORKSPACES", _TMP_WS)
sys.path.insert(0, BACKEND)

from firm import audit, events, plans, register, store, switches, worker  # noqa: E402

PIN = "482916"
ENV = {"AIWERKSTATT_FIRM": "on", "AIWERKSTATT_FIRM_PLANS": "", "AIWERKSTATT_FIRM_EVENTS": "",
       "AIWERKSTATT_FIRM_AUDIT": "", "AIWERKSTATT_FIRM_REGISTER": "", "AIWERKSTATT_CHAIN_PLAN_EXCLUDED": ""}


def plan(name="demo", projects=None, **extra):
    d = {"format": "projectplan/2", "name": name, "title": "Demo plan", "date": "2026-12-01",
         "projects": projects or [{"id": "alpha", "name": "Alpha", "release": {"kind": "none"}, "tasks": [
             {"id": "A1", "track": "x", "title": "one", "model": "claude-sonnet-5-5", "effort": "high", "hours": 2,
              "prompt": "Do the first thing."},
             {"id": "A2", "track": "x", "title": "two", "model": "claude-opus-5-5", "hours": 1, "depends_on": ["A1"],
              "prompt": "Do the second thing."},
             {"id": "A3", "track": "y", "title": "extra", "hours": 1, "optional": True, "prompt": "Optional work."}]}]}
    d.update(extra)
    return d


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def now(self):
        return self.t


class Api:
    """A scripted task system: the engine files tasks here and reads their state."""

    def __init__(self):
        self.n = 100
        self.filed = []
        self.threads = {}
        self.comments = []

    def create_in(self, project, title, request, model="", effort=""):
        self.n += 1
        self.filed.append({"thread": self.n, "project": project, "title": title, "request": request,
                           "model": model, "effort": effort})
        self.threads[self.n] = {"status": "working", "timeline": [], "started": None}
        return self.n

    def get(self, thread):
        return self.threads[int(thread)]

    def comment(self, thread, text):
        self.comments.append((thread, text))

    def finish(self, thread, started, text="Done.\nEvidence."):
        self.threads[thread] = {"status": "done", "started": started,
                                "timeline": [{"type": "reply", "text": text}]}


class Fresh(unittest.TestCase):
    """Own empty plan tables per test; the company core on."""

    def setUp(self):
        p = mock.patch.dict(os.environ, ENV)
        p.start()
        self.addCleanup(p.stop)
        store.set_path(None)
        self.addCleanup(store.set_path, None)
        for t in ("plans", "plan_entry_state", "plan_meta", "plan_approved"):
            store.conn().execute("DELETE FROM %s" % t)
        shutil.rmtree(os.path.join(store.data_dir(), "plans"), ignore_errors=True)
        self.clock, self.api = Clock(), Api()

    def engine(self, **kw):
        kw.setdefault("load", lambda: {"slots_total": 2})
        return plans.DbPlans(api=self.api, clock=self.clock, **kw)

    def approved(self, p=None, by="admin", **kw):
        p = p or plan()
        e = self.engine(**kw)
        r = e.save_draft(p, "chief:test")
        e.approve_plan(p["name"], by, r["sha256"])
        return e

    def state_of(self, e, name, key):
        return {t["key"]: t["state"] for pl in e.view()["plans"] if pl["name"] == name for t in pl["tasks"]}[key]


# ------------------------------------------------------------------ the engine is the one of the scripts

class Library(unittest.TestCase):
    def test_engine_is_the_script_module(self):
        path = os.path.realpath(plans.pp.__file__)
        self.assertEqual(path, os.path.realpath(os.path.join(ROOT, "scripts", "chain", "projectplan.py")))
        self.assertEqual(plans.pp.FORMAT, "projectplan/2")

    def test_image_ships_the_engine(self):
        with open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("COPY scripts/chain/chain.py scripts/chain/projectplan.py ./chainlib/", text)

    def test_validation_and_simulation_match_the_script(self):
        v = plans.validate_text(plan())
        self.assertTrue(v["ok"], v)
        self.assertEqual(v["tasks"], 3)
        self.assertEqual(v["sum_h"], plans.pp.simulate(plan())["sum_h"])
        bad = plan()
        bad["projects"][0]["tasks"][1]["depends_on"] = ["nope"]
        self.assertFalse(plans.validate_text(bad)["ok"])
        self.assertFalse(plans.validate_text("{not json")["ok"])


# ------------------------------------------------------------------ drafts

class Drafts(Fresh):
    def test_draft_is_stored_with_hash_and_author_and_is_never_run(self):
        e = self.engine()
        r = e.save_draft(plan(), "chief:planner")
        row = plans.plan_text("demo")
        self.assertEqual(row["state"], "draft")
        self.assertEqual(row["sha256"], r["sha256"])
        self.assertEqual(row["drafted_by"], "chief:planner")
        self.assertEqual(plans.sha_of(plans.canonical(plan())), r["sha256"])
        self.assertEqual(e.run_check(), "nothing to file")
        self.assertEqual(self.api.filed, [], "a draft is never started")
        self.assertEqual(self.state_of(e, "demo", "alpha/A1"), "draft")

    def test_invalid_draft_is_refused_and_nothing_stored(self):
        bad = plan()
        bad["projects"][0]["tasks"][0]["hours"] = "many"
        with self.assertRaises(plans.Refused):
            self.engine().save_draft(bad, "admin")
        self.assertIsNone(plans.plan_text("demo"))
        with self.assertRaises(plans.Refused):
            self.engine().save_draft("x" * (plans.DRAFT_MAX_BYTES + 1), "admin")

    def test_excluded_project_is_refused(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_CHAIN_PLAN_EXCLUDED": "alpha"}):
            with self.assertRaises(plans.Refused):
                self.engine().save_draft(plan(), "admin")

    def test_redraft_changes_hash_and_approved_plan_is_never_replaced(self):
        e = self.engine()
        h1 = e.save_draft(plan(), "admin")["sha256"]
        p2 = plan()
        p2["title"] = "Changed"
        h2 = e.save_draft(p2, "admin")["sha256"]
        self.assertNotEqual(h1, h2)
        e.approve_plan("demo", "admin", h2)
        with self.assertRaises(plans.Refused):
            e.save_draft(plan(), "chief:planner")
        self.assertEqual(plans.plan_text("demo")["sha256"], h2)
        self.assertEqual(plans.plan_text("demo")["state"], "approved")

    def test_delete_draft_only(self):
        e = self.engine()
        e.save_draft(plan(), "admin")
        e.delete_draft("demo", "admin")
        self.assertIsNone(plans.plan_text("demo"))
        e = self.approved()
        with self.assertRaises(plans.Refused):
            e.delete_draft("demo", "admin")

    def test_drafts_folder_imports_and_reports_per_file(self):
        d = os.path.join(store.data_dir(), "plans", "drafts")
        os.makedirs(d)
        with open(os.path.join(d, "demo.json"), "w", encoding="utf-8") as f:
            json.dump(plan(), f)
        with open(os.path.join(d, "broken.json"), "w", encoding="utf-8") as f:
            f.write("{nope")
        e = self.engine()
        e.run_check()
        self.assertEqual(plans.plan_text("demo")["state"], "draft")
        self.assertEqual(plans.plan_text("demo")["drafted_by"], "drafts-folder")
        with open(os.path.join(d, "broken.json.result"), encoding="utf-8") as f:
            res = json.load(f)
        self.assertFalse(res["ok"])
        self.assertIn("not JSON", res["error"])
        # an unchanged file is not read again: a later edit in the app stays
        p2 = plan()
        p2["title"] = "Edited in the app"
        e.save_draft(p2, "admin")
        e.run_check()
        self.assertEqual(plans.plan_text("demo")["plan"]["title"], "Edited in the app")

    def test_a_file_never_approves(self):
        d = os.path.join(store.data_dir(), "plans", "drafts")
        os.makedirs(d)
        with open(os.path.join(d, "demo.json"), "w", encoding="utf-8") as f:
            json.dump(plan(approved=True, state="approved"), f)
        e = self.engine()
        e.run_check()
        self.assertNotEqual(plans.plan_text("demo")["state"], "approved")
        self.assertEqual(self.api.filed, [])


# ------------------------------------------------------------------ approval

class Approval(Fresh):
    def test_approval_freezes_hash_who_and_when(self):
        e = self.engine()
        h = e.save_draft(plan(), "chief:planner")["sha256"]
        r = e.approve_plan("demo", "robin", h)
        row = plans.plan_text("demo")
        self.assertEqual((row["state"], row["approved_by"], row["sha256"]), ("approved", "robin", h))
        self.assertRegex(row["approved_at"], r"^\d{4}-\d\d-\d\dT")
        self.assertEqual(r["sha256"], h)
        pl = [x for x in e.view()["plans"] if x["name"] == "demo"][0]
        self.assertEqual((pl["approved"], pl["approved_by"], pl["sha256"]), (True, "robin", h))
        self.assertTrue(pl["sha"] and h.startswith(pl["sha"]))

    def test_approval_of_a_changed_draft_is_refused(self):
        e = self.engine()
        h = e.save_draft(plan(), "admin")["sha256"]
        p2 = plan()
        p2["projects"][0]["tasks"][0]["prompt"] = "Something else entirely."
        e.save_draft(p2, "chief:planner")         # rewritten after the approver looked
        with self.assertRaises(plans.Mismatch):
            e.approve_plan("demo", "admin", h)
        self.assertEqual(plans.plan_text("demo")["state"], "draft")

    def test_audit_and_events_record_the_decision(self):
        e = self.approved(by="robin")
        lines = [r["action"] for r in store.query_all("SELECT action FROM audit_log ORDER BY id")]
        self.assertIn("plans.draft", lines)
        self.assertIn("plans.approve", lines)
        self.assertTrue(audit.verify()["ok"])
        kinds = [x["kind"] for x in events.since(0, 100)]
        self.assertIn("plans.approved", kinds)
        self.assertIsNotNone(e)

    def test_an_approved_text_that_no_longer_matches_its_hash_never_runs(self):
        e = self.approved()
        row = plans.plan_text("demo")
        tampered = dict(row["plan"])
        tampered["projects"][0]["tasks"][0]["prompt"] = "Do something else."
        store.conn().execute("UPDATE plans SET json=? WHERE name='demo'", (plans.canonical(tampered),))
        self.assertEqual(e.run_check(), "nothing to file")
        self.assertEqual(self.api.filed, [])

    def test_withdraw_stops_new_entries_and_can_be_approved_again(self):
        e = self.approved()
        e.run_check()
        self.assertEqual(len(self.api.filed), 1)
        e.withdraw_plan("demo", "admin", "wrong order")
        self.assertEqual(plans.plan_text("demo")["state"], "withdrawn")
        pl = [x for x in e.view()["plans"] if x["name"] == "demo"][0]
        self.assertFalse(pl["approved"])
        self.api.finish(101, self.clock.t - 7200)
        e.run_check()
        self.assertEqual(len(self.api.filed), 1, "nothing new starts after the withdrawal")
        e.approve_plan("demo", "admin", plans.plan_text("demo")["sha256"])
        e.run_check()
        self.assertEqual(len(self.api.filed), 2, "the same plan after a new approval goes on")

    def test_withdraw_of_a_draft_is_refused(self):
        e = self.engine()
        e.save_draft(plan(), "admin")
        with self.assertRaises(plans.Refused):
            e.withdraw_plan("demo", "admin")


# ------------------------------------------------------------------ the running plan

class Running(Fresh):
    def test_ready_entries_are_filed_through_the_internal_function_in_order(self):
        e = self.approved()
        self.assertEqual(e.run_check(), "filed 1")
        f = self.api.filed[0]
        self.assertEqual((f["project"], f["model"], f["effort"]), ("alpha", "claude-sonnet-5-5", "high"))
        self.assertIn("Do the first thing.", f["request"])
        self.assertIn("Plan **demo**", f["request"])
        self.assertEqual(e.run_check(), "nothing to file", "A2 waits for A1, A3 is an option")
        self.assertEqual(self.state_of(e, "demo", "alpha/A2"), "waiting")
        self.assertEqual(self.state_of(e, "demo", "alpha/A3"), "held")
        self.api.finish(101, self.clock.t - 3600)
        e.run_check()
        self.assertEqual([x["title"].split(": ")[0][-2:] for x in self.api.filed], ["A1", "A2"])

    def test_state_survives_a_new_engine_object_and_a_second_process_view(self):
        e = self.approved()
        e.run_check()
        e2 = self.engine()
        self.assertEqual(e2.run_check(), "nothing to file", "the second object does not file A1 again")
        self.assertEqual(len(self.api.filed), 1)
        rows = store.query_all("SELECT entry_key, state FROM plan_entry_state WHERE plan='demo'")
        self.assertEqual({r["entry_key"]: r["state"] for r in rows}["alpha/A1"], "running")

    def test_pause_and_resume(self):
        e = self.approved()
        e.pause_plan("demo", "admin")
        self.assertEqual(e.run_check(), "nothing to file")
        self.assertEqual(self.api.filed, [])
        self.assertTrue([x for x in e.view()["plans"] if x["name"] == "demo"][0]["paused"])
        e.pause_plan("demo", "admin", paused=False)
        self.assertEqual(e.run_check(), "filed 1")
        with self.assertRaises(plans.Refused):
            e.pause_plan("ghost", "admin")

    def test_option_is_held_until_switched_on(self):
        e = self.approved()
        e.run_check()
        self.assertEqual(self.state_of(e, "demo", "alpha/A3"), "held")
        e.hand("option", "demo:alpha/A3", "admin")
        e.run_check()
        self.assertEqual(sorted(x["title"].split(": ")[0][-2:] for x in self.api.filed), ["A1", "A3"])
        with self.assertRaises(plans.Refused):
            e.hand("option", "demo:alpha/ZZ", "admin")
        with self.assertRaises(plans.Refused):
            e.hand("option", "ghost:alpha/A1", "admin")
        with self.assertRaises(plans.Refused):
            e.hand("delete", "demo:alpha/A1", "admin")

    def test_done_and_retry_by_hand(self):
        e = self.approved()
        e.run_check()
        self.api.threads[101] = {"status": "stopped", "timeline": [], "started": None}
        e.run_check()
        self.assertEqual(self.state_of(e, "demo", "alpha/A1"), "stopped")
        e.hand("retry", "demo:alpha/A1", "admin")
        e.run_check()
        self.assertEqual(len(self.api.filed), 2, "the stopped entry is filed again")
        e.hand("done", "demo:alpha/A1", "admin", "finished by hand")
        e.run_check()
        self.assertEqual(self.state_of(e, "demo", "alpha/A2"), "running")

    def test_plan_priority_orders_the_plans(self):
        e = self.engine()
        for n in ("later", "first"):
            p = plan(n, projects=[{"id": "p-" + n, "name": n, "release": {"kind": "none"}, "tasks": [
                {"id": "T1", "track": "x", "title": n, "hours": 1, "prompt": "go"}]}])
            e.approve_plan(n, "admin", e.save_draft(p, "admin")["sha256"])
        e.set_priority("first", 1, "admin")
        e.set_priority("later", 9, "admin")
        e.run_check()
        self.assertEqual([f["project"] for f in self.api.filed], ["p-first", "p-later"])
        with self.assertRaises(plans.Refused):
            e.set_priority("first", 10, "admin")
        with self.assertRaises(plans.Refused):
            e.set_priority("ghost", 1, "admin")
        pl = {x["name"]: x for x in e.view()["plans"]}
        self.assertEqual((pl["first"]["plan_priority"], pl["later"]["plan_priority"]), (1, 9))

    def test_waves_wait_for_the_other_plan(self):
        e = self.engine()
        first = plan("wave-a", projects=[{"id": "alpha", "name": "A", "release": {"kind": "none"}, "tasks": [
            {"id": "A1", "track": "x", "title": "base", "hours": 1, "prompt": "base"}]}])
        second = plan("wave-b", projects=[{"id": "beta", "name": "B", "release": {"kind": "none"}, "tasks": [
            {"id": "B1", "track": "x", "title": "next", "hours": 1, "depends_on": ["wave-a:alpha/A1"], "prompt": "next"}]}])
        e.approve_plan("wave-b", "admin", e.save_draft(second, "admin")["sha256"])
        pl = [x for x in e.view()["plans"] if x["name"] == "wave-b"][0]
        self.assertEqual(pl["waves"], [{"plan": "wave-a", "known": False, "state": None}])
        e.run_check()
        self.assertEqual(self.api.filed, [], "the other plan does not exist yet")
        e.approve_plan("wave-a", "admin", e.save_draft(first, "admin")["sha256"])
        e.run_check()
        self.assertEqual([f["project"] for f in self.api.filed], ["alpha"])
        self.api.finish(101, self.clock.t - 600)
        e.run_check()
        self.assertEqual([f["project"] for f in self.api.filed], ["alpha", "beta"])
        pl = [x for x in e.view()["plans"] if x["name"] == "wave-b"][0]
        self.assertEqual(pl["waves"], [{"plan": "wave-a", "known": True, "state": "approved"}])

    def test_kill_switches_hold_everything(self):
        e = self.approved()
        register.set_off(plans.NAME, True, actor="test")
        self.addCleanup(register.set_off, plans.NAME, False, "test")
        self.assertIn("kill switch", e.run_check())
        self.assertEqual(self.api.filed, [])
        register.set_off(plans.NAME, False, actor="test")
        self.assertEqual(e.run_check(), "filed 1")

    def test_question_and_stuck_are_recognised(self):
        e = self.approved()
        e.run_check()
        self.api.finish(101, self.clock.t - 600, "QUESTION FOR THE COORDINATOR: which colour?")
        e.run_check()
        self.assertEqual(self.state_of(e, "demo", "alpha/A1"), "question")
        self.assertEqual(len(self.api.filed), 1)


# ------------------------------------------------------------------ pace per model and the runway horizon

class Runway(Fresh):
    def finish_entry(self, e, thread, hours_real):
        self.api.finish(thread, self.clock.t - hours_real * 3600)

    def test_pace_comes_from_the_real_slot_start_per_model(self):
        projects = [{"id": "alpha", "name": "Alpha", "release": {"kind": "none"}, "tasks": [
            {"id": "S%d" % i, "track": "t%d" % i, "title": "s%d" % i, "model": "claude-sonnet-5-5", "hours": 1,
             "prompt": "go"} for i in range(1, 5)] + [
            {"id": "O1", "track": "o", "title": "o1", "model": "claude-opus-5-5", "hours": 2, "prompt": "go"}]}]
        e = self.approved(plan(projects=projects))
        e.run_check()
        for i in range(4):
            self.api.finish(101 + i, self.clock.t - 2 * 3600)       # sonnet entries took 2 h for 1 plan hour
        e.run_check()
        pace = e.view()["runway"]["pace"]
        self.assertEqual(pace["sonnet"], {"factor": 2.0, "n": 4, "inherited": False})
        self.assertTrue(pace["opus"]["inherited"] and pace["opus"]["n"] == 0, "no opus entry finished yet")
        self.assertEqual(pace["all"]["factor"], 2.0)

    def test_entry_without_a_real_start_is_no_measurement(self):
        e = self.approved()
        e.run_check()
        self.api.threads[101] = {"status": "done", "started": None, "timeline": [{"type": "reply", "text": "ok"}]}
        e.run_check()
        self.assertEqual(e.view()["runway"]["pace"]["all"]["n"], 0)

    def test_horizon_default_is_24_hours_and_configurable(self):
        self.assertEqual(plans.settings(), {"horizon_h": 24.0})
        e = self.approved()
        self.assertEqual(e.view()["runway"]["warn_h"], 24.0)
        self.assertEqual(plans.set_horizon(48, "admin"), 48.0)
        e = self.engine()
        self.assertEqual(e.view()["runway"]["warn_h"], 48.0)
        self.assertEqual(e.view()["settings"], {"horizon_h": 48.0})
        for bad in (0, -1, 1000, "x", True, None):
            with self.assertRaises(plans.Refused):
                plans.set_horizon(bad, "admin")
        self.assertEqual(plans.settings()["horizon_h"], 48.0)

    def test_warning_once_below_the_horizon_and_again_only_after_it_recovered(self):
        plans.set_horizon(10, "admin")
        before = (store.query_one("SELECT COALESCE(MAX(id),0) AS m FROM firm_events")["m"])
        e = self.approved()
        e.run_check()
        e.run_check()
        warned = [x for x in events.since(before, 500) if x["kind"] == "plans.runway"]
        self.assertEqual(len(warned), 1, "exactly one warning, never a stream")
        self.assertIn("threshold 10 h", warned[0]["payload"]["text"])
        self.assertTrue(e.view()["runway"]["warned"])

    def test_running_entry_counts_only_with_what_is_left(self):
        e = self.approved()                      # A1 2 h, A2 1 h (waiting), A3 optional
        e.run_check()
        self.assertEqual(e.view()["runway"]["rest_h"], 3.0)
        self.clock.t += 3600                     # A1 has run for one hour
        self.assertEqual(e.view()["runway"]["rest_h"], 2.0)
        self.clock.t += 10 * 3600                # far over its estimate: nothing left of it, never negative
        self.assertEqual(e.view()["runway"]["rest_h"], 1.0)

    def test_the_script_keeps_its_old_numbers(self):
        # without the app's options the engine counts the full hours and warns at 6 h (scripts/chain tests rely on it)
        with tempfile.TemporaryDirectory() as t:
            pr = plans.pp.ProjectPlans(t, plans.pp.FakeApi(), clock=Clock())
            self.assertEqual((pr.warn_h(), pr.clear_h(), pr.running_remaining), (6.0, 9.0, False))
            self.assertEqual(plans.pp.ProjectPlans(t, plans.pp.FakeApi(), horizon_h=24).clear_h(), 36.0)


# ------------------------------------------------------------------ the worker

class WorkerJob(Fresh):
    def test_job_is_registered_and_runs_through_the_worker(self):
        jobs = {j.name: j for j in worker.default_jobs()}
        self.assertIn("firm-plans", jobs)
        self.assertEqual(jobs["firm-plans"].switch, "plans")
        w = worker.Worker([jobs["firm-plans"]])
        with mock.patch.object(plans, "job", return_value="filed 0"):
            self.assertEqual(w.tick(now=1000.0), {"firm-plans": "ok"})
        entry = {r["name"]: r for r in register.entries()}["firm-plans"]
        self.assertEqual(entry["state"], "ok")

    def test_job_is_off_with_the_area_switch_and_never_imports_the_engine(self):
        w = worker.Worker([j for j in worker.default_jobs() if j.name == "firm-plans"])
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_PLANS": "off"}), \
                mock.patch.object(plans, "job", side_effect=AssertionError("must not run")):
            self.assertEqual(w.tick(now=1000.0), {"firm-plans": "off"})

    def test_job_files_with_the_real_internal_task_function(self):
        import db
        import engine
        pid = engine.create_project("Plans Real Alpha", "x", "d", "admin", provider="demo")["id"]
        self.addCleanup(engine.delete_project, pid)      # a leftover project would hold one of the test ports
        p = plan("real", projects=[{"id": pid, "name": "Real", "release": {"kind": "none"}, "tasks": [
            {"id": "R1", "track": "x", "title": "real one", "hours": 1, "prompt": "Do the real thing."}]}])
        try:
            e = plans.DbPlans()
            e.approve_plan("real", "admin", e.save_draft(p, "admin")["sha256"])
            self.assertEqual(plans.job(), "filed 1")
            self.assertEqual(plans.job(), "nothing to file")
            th = db.query_one("SELECT id, title, origin, origin_profile, review FROM threads WHERE project_id=?", (pid,))
            self.assertTrue(th["title"].startswith("Project plan · %s R1" % pid))
            self.assertEqual((th["origin"], th["origin_profile"]), ("plan:firm", "coordinator"))
            self.assertIsNone(th["review"], "an approved plan runs like a coordinator task, no review gate")
            row = store.query_one("SELECT state, data FROM plan_entry_state WHERE plan='real'")
            self.assertEqual(row["state"], "running")
            self.assertEqual(json.loads(row["data"])["thread"], th["id"])
        finally:
            for r in db.query_all("SELECT t.id FROM tasks t JOIN threads h ON h.id=t.thread_id WHERE h.project_id=?", (pid,)):
                try:
                    os.remove(os.path.join(engine.TASK_QUEUE, "%d.json" % r["id"]))
                except OSError:
                    pass
                db.execute("UPDATE tasks SET status='cancelled' WHERE id=?", (r["id"],))


# ------------------------------------------------------------------ the API

class View(Fresh):
    """P2: the approved text is kept, the draft is compared with it, the schedule is the engine's simulation."""

    def edit(self, p, key="A2", **fields):
        for t in p["projects"][0]["tasks"]:
            if t["id"] == key:
                t.update(fields)
        return p

    def test_author_kind_names_who_wrote_the_draft(self):
        self.assertEqual([plans.author_kind(x) for x in ("chief:planner", "drafts-folder", "cli", "robin", "", None)],
                         ["chief", "folder", "cli", "human", "unknown", "unknown"])
        e = self.engine()
        e.save_draft(plan(), "chief:planner")
        self.assertEqual(e.view()["plans"][0]["drafted_kind"], "chief")
        e.save_draft(plan("other"), "robin")
        kinds = {p["name"]: p["drafted_kind"] for p in e.view()["plans"]}
        self.assertEqual(kinds, {"demo": "chief", "other": "human"})

    def test_compare_has_no_base_before_the_first_approval(self):
        self.engine().save_draft(plan(), "robin")
        c = plans.compare("demo")
        self.assertEqual((c["state"], c["has_base"], c["diff"]), ("draft", False, None))
        self.assertIsNone(plans.compare("nope"))

    def test_approved_plan_equals_its_base(self):
        self.approved()
        c = plans.compare("demo")
        self.assertTrue(c["has_base"] and c["diff"]["same"])
        self.assertEqual(c["base_sha256"], c["sha256"])
        self.assertEqual(c["base_approved_by"], "admin")

    def test_withdrawn_and_redrafted_plan_shows_what_changed(self):
        e = self.approved()
        base = plans.plan_text("demo")["sha256"]
        e.withdraw_plan("demo", "admin", "rework")
        p = self.edit(plan(), "A2", hours=3, title="two again", depends_on=[])
        p["projects"][0]["tasks"].append({"id": "A4", "track": "z", "title": "new one", "hours": 1.5, "prompt": "New work."})
        p["projects"][0]["tasks"] = [t for t in p["projects"][0]["tasks"] if t["id"] != "A3"]
        e.save_draft(p, "chief:planner")
        c = plans.compare("demo")
        self.assertEqual((c["state"], c["base_sha256"]), ("draft", base))
        self.assertNotEqual(c["sha256"], base)
        d = c["diff"]
        self.assertFalse(d["same"])
        self.assertEqual((d["added"], d["removed"]), (["alpha/A4"], ["alpha/A3"]))
        self.assertEqual([x["key"] for x in d["changed"]], ["alpha/A2"])
        fields = {f["field"]: (f["old"], f["new"]) for f in d["changed"][0]["fields"]}
        self.assertEqual(fields["hours"], (1, 3))
        self.assertEqual(fields["depends_on"], (["alpha/A1"], []))
        self.assertEqual(fields["title"], ("two", "two again"))
        self.assertEqual((d["hours"]["old"], d["hours"]["new"]), (4, 6.5))

    def test_diff_reports_prompt_change_without_the_text(self):
        old, new = plan(), self.edit(plan(), "A1", prompt="Do the first thing.\nAnd a second line.")
        d = plans.diff_plans(old, new)
        self.assertEqual(d["changed"], [{"key": "alpha/A1", "fields": [{"field": "prompt", "old": 1, "new": 2}]}])
        self.assertNotIn("second line", json.dumps(d))
        self.assertTrue(plans.diff_plans(old, plan())["same"])

    def test_redraft_keeps_the_base_and_delete_removes_it(self):
        e = self.approved()
        e.withdraw_plan("demo", "admin")
        e.save_draft(self.edit(plan(), "A1", hours=9), "robin")
        self.assertTrue(plans.compare("demo")["has_base"])
        e.delete_draft("demo", "admin")
        self.assertEqual(store.query_all("SELECT name FROM plan_approved"), [])

    def test_schedule_is_the_simulation_per_entry(self):
        self.engine().save_draft(plan(), "robin")
        s = plans.schedule("demo", 2, engine=self.engine())
        rows = {r["key"]: r for r in s["entries"]}
        self.assertEqual((rows["alpha/A1"]["start_h"], rows["alpha/A1"]["end_h"]), (0.0, 2.0))
        self.assertEqual((rows["alpha/A2"]["start_h"], rows["alpha/A2"]["end_h"]), (2.0, 3.0))
        self.assertIsNone(rows["alpha/A3"]["start_h"])               # optional: stays out
        self.assertTrue(rows["alpha/A3"]["optional"])
        self.assertEqual((rows["alpha/A1"]["model"], rows["alpha/A1"]["effort"]), ("claude-sonnet-5-5", "high"))
        self.assertEqual((rows["alpha/A2"]["model"], rows["alpha/A2"]["effort"]), ("claude-opus-5-5", None))
        self.assertEqual(rows["alpha/A2"]["depends_on"], ["alpha/A1"])
        self.assertEqual((s["end_h"], s["sum_h"], s["slots"]), (3.0, 4.0, 2))
        self.assertNotIn("prompt", json.dumps(s))

    def test_schedule_slots_change_the_end(self):
        p = plan(projects=[{"id": "alpha", "name": "Alpha", "release": {"kind": "none"}, "tasks": [
            {"id": "A1", "track": "x", "title": "one", "hours": 2, "prompt": "p"},
            {"id": "A2", "track": "y", "title": "two", "hours": 2, "prompt": "p"}]}])
        self.engine().save_draft(p, "robin")
        e = self.engine()
        self.assertEqual(plans.schedule("demo", 1, engine=e)["end_h"], 4.0)
        self.assertEqual(plans.schedule("demo", 2, engine=e)["end_h"], 2.0)
        self.assertEqual(plans.schedule("demo", 999, engine=e)["slots"], plans.SLOTS_MAX)
        self.assertEqual(plans.schedule("demo", 0, engine=e)["slots"], 1)
        self.assertIsNone(plans.schedule("nope", 1, engine=e))


class Api_(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ImportError as e:      # pragma: no cover
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.admin = wk.app.test_client()
        cls.admin_name = [u for u in appstore.list_users() if u["role"] == "admin"][0]["name"]
        with cls.admin.session_transaction() as s:
            s["user"] = cls.admin_name
        appstore.set_pin(cls.admin_name, PIN)
        if not appstore.get_user("plans-member"):
            appstore.add_user("plans-member", "135790", role="member")
        cls.member = wk.app.test_client()
        with cls.member.session_transaction() as s:
            s["user"] = "plans-member"
        cls.anon = wk.app.test_client()
        names = {t["name"] for t in appstore.api_token_list()}
        for n in ("plans-coord", "plans-chief", "plans-chain", "plans-restricted"):
            if n in names:
                appstore.api_token_delete(n)
        cls.coord = appstore.api_token_create("plans-coord", "coordinator")
        cls.chief = appstore.api_token_create("plans-chief", "chief")
        cls.chain = appstore.api_token_create("plans-chain", "chain")
        cls.restricted = appstore.api_token_create("plans-restricted")

    def setUp(self):
        p = mock.patch.dict(os.environ, ENV)
        p.start()
        self.addCleanup(p.stop)
        store.set_path(None)
        for t in ("plans", "plan_entry_state", "plan_meta", "plan_approved"):
            store.conn().execute("DELETE FROM %s" % t)
        wk.PLAN_CONFIRM_FAILS.clear()
        wk.CHIEF_LIMIT.reset()

    def bearer(self, tok):
        return {"Authorization": "Bearer " + tok}

    def draft(self, client=None, headers=None, p=None):
        return (client or self.admin).post("/api/firm/plans", json={"plan": p or plan()}, headers=headers or {})

    def approve(self, sha, **body):
        return self.admin.post("/api/firm/plans/demo/approve", json=dict({"sha256": sha}, **body))

    # ---- switch
    def test_switched_off_everything_is_404_and_nothing_is_created(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            for c, h in ((self.admin, {}), (self.member, {}), (self.anon, {}), (self.anon, self.bearer(self.chief))):
                for m, u in (("get", "/api/firm/plans"), ("get", "/api/firm/plans/demo"), ("post", "/api/firm/plans"),
                             ("post", "/api/firm/plans/demo/approve"), ("post", "/api/firm/plans/demo/pause"),
                             ("get", "/api/firm/plans-settings"), ("post", "/api/firm/plan-entries/option"),
                             ("get", "/api/firm/plans/demo/schedule"), ("get", "/api/firm/plans/demo/diff")):
                    r = getattr(c, m)(u, headers=h)
                    self.assertEqual(r.status_code, 404, (m, u))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_PLANS": "off"}):
            self.assertEqual(self.admin.get("/api/firm/plans").status_code, 404)
            self.assertEqual(self.admin.get("/api/firm/register").status_code, 200)

    def test_feature_list_names_the_area(self):
        f = {x["key"]: x for x in self.admin.get("/api/me").get_json()["firm"]["features"]}
        self.assertEqual(f["plans"]["env"], "AIWERKSTATT_FIRM_PLANS")
        self.assertEqual(f["plans"]["label_key"], "firm.feature.plans")

    # ---- roles
    def test_roles_for_reading_and_drafting(self):
        r = self.draft()
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.anon.get("/api/firm/plans").status_code, 401)
        self.assertEqual(self.member.get("/api/firm/plans").status_code, 403)
        self.assertEqual(self.draft(self.member).status_code, 403)
        self.assertEqual(self.draft(self.anon).status_code, 401)
        for tok in (self.chain, self.restricted):
            self.assertEqual(self.anon.get("/api/firm/plans", headers=self.bearer(tok)).status_code, 401)
            self.assertEqual(self.draft(self.anon, self.bearer(tok)).status_code, 401)
        for tok in (self.coord, self.chief):
            self.assertEqual(self.anon.get("/api/firm/plans", headers=self.bearer(tok)).status_code, 200)
            self.assertEqual(self.anon.get("/api/firm/plans/demo", headers=self.bearer(tok)).status_code, 200)
        self.assertEqual(self.draft(self.anon, self.bearer(self.coord)).status_code, 401, "a coordinator reads only")

    def test_chief_writes_drafts_and_nothing_else(self):
        r = self.draft(self.anon, self.bearer(self.chief))
        self.assertEqual(r.status_code, 200, r.get_json())
        row = plans.plan_text("demo")
        self.assertEqual((row["state"], row["drafted_by"]), ("draft", "chief:plans-chief"))
        h = self.bearer(self.chief)
        sha = row["sha256"]
        for m, u, body in (("post", "/api/firm/plans/demo/approve", {"sha256": sha, "confirm": PIN}),
                           ("post", "/api/firm/plans/demo/withdraw", {}), ("post", "/api/firm/plans/demo/pause", {}),
                           ("post", "/api/firm/plans/demo/resume", {}), ("post", "/api/firm/plans/demo/priority", {"value": 1}),
                           ("post", "/api/firm/plan-entries/option", {"target": "demo:alpha/A3"}),
                           ("post", "/api/firm/plans-settings", {"horizon_h": 12}), ("get", "/api/firm/plans-settings", None),
                           ("delete", "/api/firm/plans/demo", None)):
            kw = {"json": body} if body is not None else {}
            self.assertEqual(getattr(self.anon, m)(u, headers=h, **kw).status_code, 401, u)
        self.assertEqual(plans.plan_text("demo")["state"], "draft")
        # no way for a Chief to touch tasks, users or the release through this profile
        self.assertEqual(self.anon.post("/api/projects/x/threads", headers=h, json={"title": "t", "request": "r"}).status_code, 401)
        # an approved plan cannot be replaced by a Chief draft
        self.assertEqual(self.approve(sha, confirm=PIN).status_code, 200)
        self.assertEqual(self.draft(self.anon, self.bearer(self.chief)).status_code, 400)

    def test_chief_token_profile_exists_and_is_rate_limited(self):
        self.assertIn("chief", appstore.TOKEN_PROFILES)
        with mock.patch.object(wk, "CHIEF_LIMIT", wk.service_token.WriteLimiter(2)):
            codes = [self.draft(self.anon, self.bearer(self.chief)).status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])

    # ---- approval
    def test_approval_without_confirmation_is_403(self):
        sha = self.draft().get_json()["sha256"]
        self.assertEqual(self.approve(sha).status_code, 403)
        r = self.approve(sha, confirm="000000")
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.get_json()["need_confirmation"])
        self.assertEqual(self.approve(sha, confirm=12345).status_code, 403)
        self.assertEqual(plans.plan_text("demo")["state"], "draft")
        self.assertEqual(self.member.post("/api/firm/plans/demo/approve", json={"sha256": sha, "confirm": "135790"}).status_code, 403)
        self.assertEqual(self.anon.post("/api/firm/plans/demo/approve", json={"sha256": sha, "confirm": PIN}).status_code, 401)
        self.assertEqual(self.anon.post("/api/firm/plans/demo/approve", headers=self.bearer(self.coord),
                                        json={"sha256": sha, "confirm": PIN}).status_code, 401)

    def test_approval_with_confirmation_freezes_hash_and_who(self):
        sha = self.draft().get_json()["sha256"]
        r = self.approve(sha, confirm=PIN)
        self.assertEqual(r.status_code, 200, r.get_json())
        d = r.get_json()
        self.assertEqual((d["sha256"], d["approved_by"]), (sha, self.admin_name))
        row = plans.plan_text("demo")
        self.assertEqual((row["state"], row["approved_by"], row["sha256"]), ("approved", self.admin_name, sha))
        self.assertEqual(self.approve(sha, confirm=PIN).status_code, 400, "already approved")
        self.assertTrue(any(r["action"] == "plans.approve" for r in store.query_all("SELECT action FROM audit_log")))

    def test_approval_needs_the_hash_and_refuses_a_changed_draft(self):
        sha = self.draft().get_json()["sha256"]
        self.assertEqual(self.admin.post("/api/firm/plans/demo/approve", json={"confirm": PIN}).status_code, 400)
        p2 = plan()
        p2["title"] = "Swapped"
        self.draft(self.anon, self.bearer(self.chief), p2)
        r = self.approve(sha, confirm=PIN)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(plans.plan_text("demo")["state"], "draft")

    def test_wrong_confirmations_lock_for_a_while(self):
        sha = self.draft().get_json()["sha256"]
        codes = [self.approve(sha, confirm="000000").status_code for _ in range(wk.PLAN_CONFIRM_MAX)]
        self.assertEqual(codes, [403] * wk.PLAN_CONFIRM_MAX)
        self.assertEqual(self.approve(sha, confirm=PIN).status_code, 429, "even the right PIN waits")
        self.assertEqual(plans.plan_text("demo")["state"], "draft")

    # ---- controls
    def test_admin_controls_end_to_end(self):
        sha = self.draft().get_json()["sha256"]
        self.assertEqual(self.approve(sha, confirm=PIN).status_code, 200)
        a = self.admin
        self.assertEqual(a.post("/api/firm/plans/demo/pause").status_code, 200)
        self.assertTrue([p for p in a.get("/api/firm/plans").get_json()["plans"] if p["name"] == "demo"][0]["paused"])
        self.assertEqual(a.post("/api/firm/plans/demo/resume").status_code, 200)
        self.assertEqual(a.post("/api/firm/plans/demo/priority", json={"value": 2}).status_code, 200)
        self.assertEqual(a.post("/api/firm/plans/demo/priority", json={"value": 99}).status_code, 400)
        self.assertEqual(a.post("/api/firm/plan-entries/option", json={"target": "demo:alpha/A3"}).status_code, 200)
        self.assertEqual(a.post("/api/firm/plan-entries/bogus", json={"target": "demo:alpha/A3"}).status_code, 400)
        self.assertEqual(a.post("/api/firm/plans-settings", json={"horizon_h": 36}).get_json(), {"horizon_h": 36.0})
        self.assertEqual(a.post("/api/firm/plans-settings", json={"horizon_h": 0}).status_code, 400)
        self.assertEqual(a.get("/api/firm/plans-settings").get_json(), {"horizon_h": 36.0})
        self.assertEqual(a.post("/api/firm/plans/demo/withdraw", json={"reason": "test"}).status_code, 200)
        pl = [p for p in a.get("/api/firm/plans").get_json()["plans"] if p["name"] == "demo"][0]
        self.assertEqual((pl["approved"], pl["state"], pl["plan_priority"]), (False, "withdrawn", 2))
        for u in ("pause", "resume", "withdraw", "priority"):
            self.assertEqual(self.member.post("/api/firm/plans/demo/" + u, json={"value": 1}).status_code, 403, u)
        self.assertEqual(self.member.post("/api/firm/plans-settings", json={"horizon_h": 5}).status_code, 403)
        self.assertEqual(a.post("/api/firm/plans/nope/pause").status_code, 400)
        self.assertEqual(a.delete("/api/firm/plans/demo").status_code, 200)
        self.assertEqual(a.get("/api/firm/plans/demo").status_code, 404)

    def test_validate_route_changes_nothing(self):
        r = self.admin.post("/api/firm/plans-validate", json={"plan": plan()})
        self.assertTrue(r.get_json()["ok"])
        bad = plan()
        bad["projects"] = []
        self.assertFalse(self.anon.post("/api/firm/plans-validate", headers=self.bearer(self.chief), json={"plan": bad}).get_json()["ok"])
        self.assertIsNone(plans.plan_text("demo"))

    def test_view_carries_hash_runway_and_settings(self):
        self.draft()
        d = self.admin.get("/api/firm/plans").get_json()
        self.assertEqual(d["format"], "projectplan-status/1")
        self.assertEqual(d["settings"], {"horizon_h": 24.0})
        self.assertEqual(d["runway"]["warn_h"], 24.0)
        pl = d["plans"][0]
        self.assertEqual((pl["name"], pl["state"], pl["approved"]), ("demo", "draft", False))
        self.assertEqual(len(pl["sha256"]), 64)

    def test_schedule_and_diff_routes(self):
        sha = self.draft().get_json()["sha256"]
        d = self.admin.get("/api/firm/plans/demo/diff").get_json()
        self.assertEqual((d["state"], d["has_base"]), ("draft", False))
        self.assertEqual(self.approve(sha, confirm=PIN).status_code, 200)
        d = self.admin.get("/api/firm/plans/demo/diff").get_json()
        self.assertTrue(d["has_base"] and d["diff"]["same"])
        s = self.admin.get("/api/firm/plans/demo/schedule?slots=2").get_json()
        self.assertEqual((s["slots"], s["end_h"]), (2, 3.0))
        self.assertEqual(len(s["entries"]), 3)
        self.assertEqual(self.admin.get("/api/firm/plans/demo/schedule").status_code, 200)
        self.assertEqual(self.admin.get("/api/firm/plans/demo/schedule?slots=x").status_code, 400)
        for u in ("schedule", "diff"):
            self.assertEqual(self.admin.get("/api/firm/plans/nope/" + u).status_code, 404)
            self.assertEqual(self.admin.get("/api/firm/plans/Bad%20Name/" + u).status_code, 404)
            self.assertEqual(self.member.get("/api/firm/plans/demo/" + u).status_code, 403)
            self.assertEqual(self.anon.get("/api/firm/plans/demo/" + u).status_code, 401)
            self.assertEqual(self.anon.get("/api/firm/plans/demo/" + u, headers=self.bearer(self.chief)).status_code, 200)
            self.assertEqual(self.anon.get("/api/firm/plans/demo/" + u, headers=self.bearer(self.coord)).status_code, 200)
            self.assertEqual(self.anon.get("/api/firm/plans/demo/" + u, headers=self.bearer(self.chain)).status_code, 401)
            self.assertEqual(self.anon.get("/api/firm/plans/demo/" + u, headers=self.bearer(self.restricted)).status_code, 401)

    def test_malformed_names_and_bodies(self):
        self.assertEqual(self.admin.get("/api/firm/plans/Bad%20Name").status_code, 404)
        self.assertEqual(self.admin.post("/api/firm/plans", data="not json", content_type="text/plain").status_code, 400)
        self.assertEqual(self.admin.post("/api/firm/plans", json={"plan": "{nope"}).status_code, 400)
        self.assertEqual(self.admin.post("/api/firm/plans", json={}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
