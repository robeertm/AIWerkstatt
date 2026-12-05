"""Events to the Chief, daily handover, lesson proposals (company entry C4, docs/chief-events.md).

Run: cd backend && python3 -m unittest tests.test_chief_events tests.test_firm_core

Covers: the reporter de-duplicates (the same key inside the window is one event, repeats are counted), the lesson
hint after an escalation or a repeat, every source reaches the bus (engine, review flow is in test_review_flow,
regulator, night report), the handover wake comes exactly once per local day and only when the Chief can take it,
the handover document, lessons exist only as proposals until an admin approves, nothing happens with the switch off.
"""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import tests.test_chief_runtime as tcr   # noqa: E402  (FakeEngine, Base: temporary data dirs, master switch on)
from tests.test_firm_core import FreshStore  # noqa: E402

from firm import chief, chief_events as ce, events, knowledge as kn, night_report, store  # noqa: E402

T0 = 1_800_000_000.0
CLEAR_KN = {k: "" for k in ("AIWERKSTATT_FIRM_KNOWLEDGE", "AIWERKSTATT_KNOWLEDGE_DIR", "AIWERKSTATT_MEMORY_DIR")}


def local(day, hh, mm=0):
    """A local timestamp (the handover time is local time)."""
    return time.mktime((2027, 1, day, hh, mm, 0, 0, 0, -1))


def kinds():
    return [e["kind"] for e in events.since(0, 500)]


class Reporter(FreshStore):
    def test_same_key_inside_the_window_is_one_event(self):
        a = ce.report("task.done", {"project": "p", "thread": 5}, now=T0)
        b = ce.report("task.done", {"project": "p", "thread": 5}, now=T0 + 600)
        self.assertIsNotNone(a)
        self.assertIsNone(b)
        self.assertEqual(kinds(), ["task.done"])
        row = ce.seen()[0]
        self.assertEqual((row["count"], row["suppressed"]), (2, 1), "the repeat is counted, not lost")

    def test_after_the_window_it_is_reported_again(self):
        ce.report("task.done", {"thread": 5}, now=T0)
        self.assertIsNone(ce.report("task.done", {"thread": 5}, now=T0 + 1799))
        self.assertIsNotNone(ce.report("task.done", {"thread": 5}, now=T0 + 1801))
        self.assertEqual(kinds().count("task.done"), 2)

    def test_the_window_does_not_slide_with_every_repeat(self):
        """A storm of the same event gives one event per window, not one forever."""
        ce.report("stall.hung", {"thread": 9}, now=T0)
        for i in range(1, 40):
            ce.report("stall.hung", {"thread": 9}, now=T0 + i * 60)
        self.assertEqual(kinds().count("stall.hung"), 2, "at 0 and at the first repeat after 30 minutes")

    def test_other_keys_are_independent(self):
        ce.report("task.done", {"thread": 5}, now=T0)
        ce.report("task.done", {"thread": 6}, now=T0 + 1)
        ce.report("task.failed", {"thread": 5}, now=T0 + 2)
        self.assertEqual(kinds(), ["task.done", "task.done", "task.failed"])

    def test_an_explicit_key_wins_and_the_window_is_a_setting(self):
        ce.report("plans.runway", {"text": "a"}, key="runway", now=T0)
        self.assertIsNone(ce.report("plans.runway", {"text": "b"}, key="runway", now=T0 + 5))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_CHIEF_DEDUP_S": "0"}):
            self.assertIsNotNone(ce.report("plans.runway", {"text": "c"}, key="runway", now=T0 + 6))
        self.assertEqual(ce.dedup_s(), 1800)

    def test_the_default_key_is_the_kind_plus_the_identity(self):
        self.assertEqual(ce.make_key("task.done", {"thread": 5, "project": "p"}), "task.done|thread=5")
        self.assertEqual(ce.make_key("quota.regulator", {}), "quota.regulator|")

    def test_nothing_with_the_area_or_the_master_switch_off(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_CHIEF": "off"}):
            self.assertIsNone(ce.report("task.done", {"thread": 1}, now=T0))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            self.assertIsNone(ce.report("task.done", {"thread": 1}, now=T0))
        self.assertEqual(kinds(), [])
        self.assertEqual(ce.seen(), [])

    def test_a_bad_kind_or_a_broken_bus_never_raises(self):
        self.assertIsNone(ce.report("Not A Kind!", {}))
        self.assertIsNone(ce.report(None, {}))
        with mock.patch.object(events, "emit", side_effect=RuntimeError("bus down")):
            self.assertIsNone(ce.report("task.done", {"thread": 1}, now=T0))

    def test_a_credential_never_rides_on_the_bus(self):
        fake = "".join(["sk-", "ant-", "api03-", "A" * 40])
        ce.report("task.failed", {"thread": 1, "reason": "login failed with " + fake}, now=T0)
        (e,) = events.since(0, 10)
        self.assertNotIn(fake, json.dumps(e["payload"]))

    def test_escalation_and_repeats_add_one_lesson_candidate_per_key_and_day(self):
        ce.task_escalated("p", 7, round_=3, job="j7-r3")
        ce.task_escalated("p", 7, round_=3, job="j7-r3")
        self.assertEqual(kinds().count("lesson.candidate"), 1, "once per key and day")
        hint = [e for e in events.since(0, 50) if e["kind"] == "lesson.candidate"][0]["payload"]
        self.assertEqual((hint["why"], hint["kind"]), ("escalation", "task.escalated"))
        for i in range(ce.REPEAT_HINT_AT):
            ce.report("task.failed", {"thread": 8}, now=T0 + i)
        c = [e for e in events.since(0, 50) if e["kind"] == "lesson.candidate"]
        self.assertEqual(len(c), 2)
        self.assertEqual(c[1]["payload"]["why"], "repeated")
        ce.report("task.failed", {"thread": 8}, now=T0 + 10)
        self.assertEqual(kinds().count("lesson.candidate"), 2, "no second hint the same day")

    def test_typed_helpers_make_short_payloads(self):
        ce.task_done("p", 5, 9)
        ce.task_failed("p", 6, 10, reason="x" * 900)
        ce.task_gave_up("p", 6, 10, reason="out of retries")
        ce.task_rework("p", 5, round_=1, job="j5-r1")
        ce.review_result("p", 5, "green", round_=2, job="j5-r2", commit="a" * 40)
        ce.stall_hung("p", 5, 9, count=1, limit=2)
        ce.quota_regulator("emergency_brake", "on_plan", "week 95 %")
        ce.quota_account("acct-1", "budget_spent", "on_plan")
        got = {e["kind"]: e["payload"] for e in events.since(0, 50)}
        self.assertEqual(set(got), {"task.done", "task.failed", "task.gave_up", "task.rework", "review.result",
                                    "stall.hung", "quota.regulator", "quota.account"})
        self.assertLessEqual(len(got["task.failed"]["reason"]), ce.TEXT_MAX)
        self.assertEqual(got["review.result"]["commit"], "a" * 12)
        for p in got.values():
            self.assertLess(len(json.dumps(p)), 600)

    def test_every_default_source_wakes_the_chief(self):
        for k in ("task.done", "task.failed", "task.rework", "task.escalated", "task.gave_up", "review.result",
                  "quota.regulator", "quota.account", "plans.runway", "stall.hung", "night_report.ready",
                  "lesson.candidate", "release.train.red", "issue.case.new", "update_watch.candidate"):
            self.assertTrue(chief.wakes_on(k), k)
        self.assertFalse(chief.wakes_on("chief.acted"), "the Chief's own events never wake it")

    def test_dedup_rows_are_pruned(self):
        ce.report("task.done", {"thread": 1}, now=T0)
        ce.report("task.done", {"thread": 2}, now=T0 + 8 * 86400)
        self.assertEqual(ce.prune(days=7, now=T0 + 8 * 86400), 1)
        self.assertEqual([r["key"] for r in ce.seen()], ["task.done|thread=2"])


class Sources(FreshStore):
    """The wiring in the engine, the regulator and the night report: each reaches the bus; system projects never."""

    @classmethod
    def setUpClass(cls):
        global db, engine
        try:
            import db
            import engine
        except ModuleNotFoundError as e:   # pragma: no cover
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        alt = engine.config.PORT_RANGE
        engine.config.PORT_RANGE = (29100, 29199)       # a range of its own: the shared run uses 8100-8199 up
        try:
            p = engine.create_project("Events %d" % time.time_ns(), "x", "d", "tester", provider="demo")
        finally:
            engine.config.PORT_RANGE = alt
        cls.project = p if isinstance(p, dict) else engine.get_project(p)

    @classmethod
    def tearDownClass(cls):
        engine.delete_project(cls.project["id"])

    def setUp(self):
        super().setUp()
        self.ev, self.q = tempfile.mkdtemp(prefix="aiw-ce-ev-"), tempfile.mkdtemp(prefix="aiw-ce-q-")
        self.old = (engine.EVENTS_DIR, engine.TASK_QUEUE)
        engine.EVENTS_DIR, engine.TASK_QUEUE = self.ev, self.q
        self.addCleanup(self._back)
        r = engine.create_thread(self.project, "Build it", "Build a clock.", "tester")
        self.thread = r["thread_id"]
        self.task = db.query_one("SELECT id FROM tasks WHERE thread_id=?", (self.thread,))["id"]
        self.n = 0

    def _back(self):
        engine.EVENTS_DIR, engine.TASK_QUEUE = self.old
        shutil.rmtree(self.ev, ignore_errors=True)
        shutil.rmtree(self.q, ignore_errors=True)

    def ingest(self, etype, text="x", payload=None):
        self.n += 1
        with open(os.path.join(self.ev, "e-%d.json" % self.n), "w") as f:
            json.dump({"thread_id": self.thread, "task_id": self.task, "type": etype, "text": text,
                       "payload": payload or {}}, f)
        engine.ingest_once()

    def test_a_finished_task_is_reported(self):
        self.ingest("reply", "done")
        (e,) = [x for x in events.since(0, 50) if x["kind"] == "task.done"]
        self.assertEqual((e["payload"]["thread"], e["payload"]["project"]), (self.thread, self.project["id"]))

    def test_a_failed_task_is_reported_with_a_short_reason(self):
        self.ingest("failed", "the runner stopped: out of memory")
        (e,) = [x for x in events.since(0, 50) if x["kind"] == "task.failed"]
        self.assertIn("out of memory", e["payload"]["reason"])

    def test_a_hang_is_reported_by_the_stall_guard_path(self):
        db.execute("UPDATE tasks SET status='running' WHERE id=?", (self.task,))
        self.ingest("hung", "hung", {"quiet_s": 2400, "session_id": "s", "state": "x"})
        (e,) = [x for x in events.since(0, 50) if x["kind"] == "stall.hung"]
        self.assertEqual((e["payload"]["thread"], e["payload"]["limit"]), (self.thread, engine.HUNG_MAX))

    def test_giving_up_the_self_healing_is_reported(self):
        engine._give_up(self.task, self.thread, "3 automatic attempts used")
        (e,) = [x for x in events.since(0, 50) if x["kind"] == "task.gave_up"]
        self.assertEqual(e["payload"]["reason"], "3 automatic attempts used")

    def test_the_chief_project_never_reports_about_itself(self):
        engine._tell_chief("task_done", chief.PROJECT, 1, 1)
        engine._tell_chief("task_done", "_anything", 1, 1)
        self.assertEqual(events.since(0, 10), [])

    def test_nothing_reaches_the_bus_with_the_area_off(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_CHIEF": "off"}):
            self.ingest("reply", "done")
        self.assertEqual(events.since(0, 10), [])

    def test_the_regulator_reports_a_changed_state_only(self):
        import quota_controller as qc
        qc._tell_chief("quota_regulator", "emergency_brake", "on_plan", "week 95 %")
        (e,) = events.since(0, 10)
        self.assertEqual((e["kind"], e["payload"]["state"], e["payload"]["before"]), ("quota.regulator", "emergency_brake",
                                                                                      "on_plan"))

    def test_the_regulator_step_calls_the_report_on_a_state_change(self):
        import quota_controller as qc
        calls = []
        with mock.patch.object(qc, "_tell_chief", lambda fn, *a, **k: calls.append((fn, a))), \
                mock.patch.object(qc, "state_read", return_value={"decision": {"state": "on_plan"}, "mode": "observe"}), \
                mock.patch.object(qc, "decide", return_value={"target_build": 1, "state": "emergency_brake",
                                                              "reason": "r", "action": "hold"}), \
                mock.patch.object(qc.quota_source, "read", return_value=None), \
                mock.patch.object(qc.quota_source, "resolve", return_value=True), \
                mock.patch.object(qc, "_atomic"), mock.patch.object(qc, "_append"), mock.patch.object(qc, "_history"):
            qc.step(now=T0, plant=lambda: {"max": 3, "review": 0, "active_total": None},
                    settings={"mode": "observe", "param": {"max_age_s": 600, "max_build": None, "min_build": 0}})
        self.assertEqual(calls, [("quota_regulator", ("emergency_brake", "on_plan", "r"))])

    def test_the_night_report_tells_the_chief_once(self):
        rep = {"date": "2027-01-15", "items": 4}
        with mock.patch.object(night_report, "enabled", return_value=True), \
                mock.patch.object(night_report, "due", return_value=True), \
                mock.patch.object(night_report, "generate", return_value=rep):
            night_report.run_due(now=T0)
            night_report.run_due(now=T0 + 60)
        self.assertEqual([e["kind"] for e in events.since(0, 10)], ["night_report.ready"])


class HandoverWake(tcr.Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_CHIEF_HANDOVER_TIME": "22:30"})
        p.start()
        self.addCleanup(p.stop)

    def wakes(self):
        return [dict(r) for r in store.query_all("SELECT * FROM chief_wakes WHERE reason='handover' ORDER BY id")]

    def test_not_due_before_the_time_then_once_per_day(self):
        self.tick(local(15, 22, 29))
        self.assertEqual(self.wakes(), [])
        out = self.tick(local(15, 22, 31))
        self.assertIn("handover wake", out)
        for t in (local(15, 22, 40), local(15, 23, 30), local(15, 23, 59)):
            self.tick(t)
        self.assertEqual(len(self.wakes()), 1, "exactly once per local day")
        self.assertEqual(len([m for m in self.eng.msgs if "daily handover" in m[1]]), 1)
        self.tick(local(16, 22, 31))
        self.assertEqual(len(self.wakes()), 2, "the next day again")

    def test_the_wake_text_asks_for_the_three_parts(self):
        self.tick(local(15, 22, 31))
        text = [m[1] for m in self.eng.msgs if "daily handover" in m[1]][0]
        self.assertIn("aiw handover", text)
        for part in ("State", "Open", "Next steps"):
            self.assertIn(part, text)
        self.assertIn("no events since the last wake", text)

    def test_waiting_events_ride_along(self):
        self.tick(local(15, 22, 0))                                    # cursor set
        t = local(15, 22, 30) + 10
        events.emit("task.done", {"thread": 3}, now=t - 5)
        self.tick(t)                                                   # collected, debounce not over, handover is due
        text = [m[1] for m in self.eng.msgs if "daily handover" in m[1]][0]
        self.assertIn("task.done", text)
        self.assertIn("Handle the events above first", text)
        self.assertEqual(chief.pending(), [])

    def test_a_busy_or_braked_chief_is_asked_later_not_never(self):
        self.tid_ready = self.eng.start("seed")
        self.eng.busy_now = True
        self.tick(local(15, 22, 31))
        self.assertEqual(self.wakes(), [])
        self.eng.busy_now, self.eng.braked_now = False, True
        self.tick(local(15, 22, 40))
        self.assertEqual(self.wakes(), [])
        self.eng.braked_now = False
        self.tick(local(15, 23, 0))
        self.assertEqual(len(self.wakes()), 1)

    def test_mode_off_asks_nothing_and_back_on_it_does(self):
        chief.set_mode("off", "admin")
        self.tick(local(15, 22, 31))
        self.assertEqual(self.wakes(), [])
        chief.set_mode("observer", "admin")
        self.tick(local(15, 22, 32))
        self.assertEqual(len(self.wakes()), 1)

    def test_the_time_is_a_setting_and_a_bad_value_falls_back(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_CHIEF_HANDOVER_TIME": "06:15"}):
            self.assertEqual(ce.handover_time(), (6, 15))
            self.tick(local(15, 6, 16))
            self.assertEqual(len(self.wakes()), 1)
        for bad in ("25:99", "soon", "22.30", ""):
            with mock.patch.dict(os.environ, {"AIWERKSTATT_CHIEF_HANDOVER_TIME": bad}):
                self.assertEqual(ce.handover_time(), (22, 30), bad)

    def test_the_status_names_the_handover(self):
        self.tick(local(15, 22, 31))
        s = chief.status(now=local(15, 22, 32))
        self.assertEqual((s["handover"]["time"], s["handover"]["today"], s["handover"]["woken_day"]),
                         ("22:30", "2027-01-15", "2027-01-15"))


class KnowledgeBase(FreshStore):
    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.t, "knowledge")
        self.vault = os.path.join(self.t, "vault")
        os.makedirs(self.vault)
        p = mock.patch.dict(os.environ, dict(CLEAR_KN, AIWERKSTATT_KNOWLEDGE_ROOT=self.root,
                                             AIWERKSTATT_VAULT_DIR=self.vault))
        p.start()
        self.addCleanup(p.stop)
        kn._last_sync.clear()
        kn._adopt_tried.clear()


class Handover(KnowledgeBase):
    def test_the_handover_is_stored_under_the_day(self):
        out = ce.write_handover("All builds green.", "Question 3 is open.", "Start with the release.", by="chief:x",
                                now=local(15, 22, 40))
        self.assertEqual(out["path"], "handover/2027-01-15.md")
        text = kn.get(out["path"])["content"]
        for part in ("## State\nAll builds green.", "## Open\nQuestion 3 is open.", "## Next steps\nStart with the release."):
            self.assertIn(part, text)
        self.assertTrue(ce.handover_state(local(15, 23))["written"])
        self.assertFalse(ce.handover_state(local(16, 9))["written"])

    def test_writing_again_the_same_day_replaces_it(self):
        ce.write_handover("a", "b", "c", now=local(15, 22, 40))
        ce.write_handover("a2", "b2", "c2", now=local(15, 22, 50))
        self.assertIn("## State\na2", kn.get("handover/2027-01-15.md")["content"])
        self.assertEqual(len(kn.list_docs("handover")["docs"]), 1)

    def test_the_newest_handover_is_what_a_fresh_session_is_seeded_with(self):
        ce.write_handover("State of the day.", "Open things.", "First step tomorrow.", now=local(15, 22, 40))
        self.assertIn("State of the day.", chief.seed_text("compaction", local(16, 4)))

    def test_every_part_is_needed(self):
        for args in (("", "b", "c"), ("a", " ", "c"), ("a", "b", None)):
            with self.assertRaises(ce.Invalid):
                ce.write_handover(*args)

    def test_a_credential_refuses_the_handover(self):
        fake = "".join(["ghp", "_", "A1b2C3d4E5f6G7h8I9j0" * 2])
        with self.assertRaises(ce.Refused):
            ce.write_handover("token " + fake, "b", "c")
        self.assertFalse(ce.handover_state()["written"])

    def test_off_when_the_area_or_the_store_is_off(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_CHIEF": "off"}):
            with self.assertRaises(ce.Refused):
                ce.write_handover("a", "b", "c")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_KNOWLEDGE": "off"}):
            with self.assertRaises(ce.Refused):
                ce.write_handover("a", "b", "c")


class Lessons(KnowledgeBase):
    PAYLOAD = {"name": "Never retry blind", "rule": "Read the failure before a retry.",
               "why": "Three blind retries burned the budget.", "how": "Open the log first, then follow up."}

    def setUp(self):
        super().setUp()
        self.saved = []
        self.addCleanup(chief.set_executor, chief._executor)   # before the swap: give back the one that was there
        chief.set_executor(lambda action, payload, by: ce.save_lesson(payload, by) if action == "lesson" else {"ok": action})

    def test_a_lesson_is_only_a_proposal_in_every_mode(self):
        for m in ("observer", "leading"):
            chief.set_mode(m, "admin")
            p = chief.propose("lesson", self.PAYLOAD, by="chief")
            self.assertEqual((p["state"], p["action"]), ("pending", "lesson"))
        self.assertEqual(kn.list_docs("lesson")["docs"], [], "nothing is written before an admin decides")

    def test_the_chief_cannot_act_on_a_lesson_directly(self):
        chief.set_mode("leading", "admin")
        with self.assertRaises(chief.Invalid):
            chief.act("lesson", self.PAYLOAD)
        self.assertEqual(kn.list_docs("lesson")["docs"], [])

    def test_approval_writes_the_lesson_rejection_does_not(self):
        keep = chief.propose("lesson", self.PAYLOAD, by="chief")
        drop = chief.propose("lesson", dict(self.PAYLOAD, name="Other one"), by="chief")
        chief.decide(drop["id"], False, "admin")
        self.assertEqual(kn.list_docs("lesson")["docs"], [])
        done = chief.decide(keep["id"], True, "admin")
        self.assertEqual(done["state"], "done", done)
        (doc,) = kn.list_docs("lesson")["docs"]
        text = kn.get(doc["path"])["content"]
        for part in ("**Rule:** Read the failure before a retry.", "**Why:** Three blind retries", "**How to apply:** Open the log"):
            self.assertIn(part, text)
        self.assertIn("type: lesson", text)

    def test_a_malformed_lesson_is_refused_at_once(self):
        for bad in ({}, dict(self.PAYLOAD, name=""), dict(self.PAYLOAD, why=""), {"name": "x", "rule": "r", "why": "w"}, "text"):
            with self.assertRaises(chief.Invalid):
                chief.propose("lesson", bad, by="chief")

    def test_a_credential_in_a_lesson_is_refused(self):
        fake = "".join(["sk-", "ant-", "api03-", "B" * 40])
        with self.assertRaises(chief.Invalid):
            chief.propose("lesson", dict(self.PAYLOAD, how="use " + fake), by="chief")

    def test_never_actions_stay_refused_and_lessons_are_not_one_of_them(self):
        self.assertNotIn("lesson", chief.NEVER)
        self.assertNotIn("lesson", chief.ACTIONS)
        self.assertIn("lesson", chief.PROPOSAL_ONLY)
        with self.assertRaises(chief.Refused):
            chief.propose("release", {}, by="chief")


class CommandLine(unittest.TestCase):
    """``aiw handover`` and ``aiw lesson`` (standard library only): arguments, the calls they make, exit codes."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location("aiw_c4", os.path.join(tcr.ROOT, "agent-runner", "aiw.py"))
        cls.aiw = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.aiw)

    def run_cli(self, *argv):
        calls = []

        def fake(method, path, body=None, query=None):
            calls.append((method, path, body))
            return 200, {"handover": {"path": "handover/2027-01-15.md"}, "proposal": {"id": 4}}
        with mock.patch.object(self.aiw, "call", fake), mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            code = self.aiw.main(list(argv))
        return code, calls

    def test_handover_posts_the_three_parts(self):
        code, calls = self.run_cli("handover", "--state", "S", "--open", "O", "--next", "N")
        self.assertEqual((code, calls), (0, [("POST", "/api/firm/chief/handover", {"state": "S", "open": "O", "next": "N"})]))

    def test_lesson_is_always_a_proposal_call(self):
        code, calls = self.run_cli("lesson", "Name", "--rule", "R", "--why", "W", "--how", "H")
        self.assertEqual(code, 0)
        (method, path, body), = calls
        self.assertEqual((method, path, body["action"]), ("POST", "/api/firm/chief/propose", "lesson"))
        self.assertEqual(body["payload"], {"name": "Name", "rule": "R", "why": "W", "how": "H"})

    def test_missing_parts_are_wrong_use(self):
        self.assertEqual(self.run_cli("handover", "--state", "S")[0], 2)
        self.assertEqual(self.run_cli("lesson", "Name", "--rule", "R")[0], 2)
        self.assertEqual(self.run_cli("lesson", "--rule", "R", "--why", "W", "--how", "H")[0], 2)
        self.assertEqual(self.run_cli("handover", "extra", "--state", "S", "--open", "O", "--next", "N")[0], 2)


if __name__ == "__main__":
    unittest.main()
