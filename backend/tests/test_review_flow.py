"""Build/review split, part 2: reviewer slot class, exchange files, reviewer start, rework back to the same builder
session with priority, escalation after the round limit, deploy after green, flow view and its API.

Run: cd backend && python3 -m unittest tests.test_review_flow
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

_TMP_DATA = tempfile.mkdtemp(prefix="aiw-reviewflow-data-")
_TMP_WS = tempfile.mkdtemp(prefix="aiw-reviewflow-ws-")
atexit.register(shutil.rmtree, _TMP_DATA, True)
atexit.register(shutil.rmtree, _TMP_WS, True)
os.environ.setdefault("AIWERKSTATT_DATA", _TMP_DATA)
os.environ.setdefault("AIWERKSTATT_WORKSPACES", _TMP_WS)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import review_flow as rf  # noqa: E402
import review_jobs as rj  # noqa: E402

C1 = "a" * 40
C2 = "b" * 40
C3 = "c" * 40
SLUG = "demo-app"


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Hooks:
    """Fakes for the side effects the web app injects."""

    def __init__(self):
        self.threads = {}          # tid -> {"title", "body", "model", "effort"}
        self.comments = []         # (tid, text, urgent)
        self.events = []           # (tid, text)
        self.deploys = []
        self.notes = []
        self.open = set()
        self.next_tid = 100
        self.next_task = 500
        self.deploy_ok = True

    def as_dict(self):
        return {"get_project": lambda pid: {"id": pid} if pid == SLUG else None,
                "thread_title": lambda tid: "Add a dark mode" if tid < 100 else self.threads.get(tid, {}).get("title", ""),
                "task_text": lambda tid: "Add a dark mode switch to the settings page.",
                "thread_open": lambda tid: tid in self.open,
                "create_thread": self.create_thread, "create_comment": self.create_comment,
                "add_event": lambda tid, text: self.events.append((tid, text)),
                "deploy": self.deploy, "notify": lambda text: self.notes.append(text) or True,
                "log": lambda m: None}

    def create_thread(self, project, title, body, model, effort):
        self.next_tid += 1
        self.threads[self.next_tid] = {"title": title, "body": body, "model": model, "effort": effort}
        return self.next_tid

    def create_comment(self, project, tid, text, urgent):
        self.comments.append((tid, text, urgent))
        self.next_task += 1
        return self.next_task

    def deploy(self, pid, tid):
        self.deploys.append((pid, tid))
        return self.deploy_ok


class FlowBase(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp(prefix="aiw-flow-")
        self.ws = tempfile.mkdtemp(prefix="aiw-flow-ws-")
        os.makedirs(os.path.join(self.ws, SLUG))
        self.clock = Clock()
        self.hooks = Hooks()
        self.flow = rf.Flow(self.hooks.as_dict(), self.ws, data=self.data, clock=self.clock)
        rj.set_mode("on", "admin", data=self.data)

    def tearDown(self):
        shutil.rmtree(self.data, ignore_errors=True)
        shutil.rmtree(self.ws, ignore_errors=True)

    def write_exchange(self, name, obj):
        d = os.path.join(self.ws, SLUG, ".aiwerkstatt")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), "w") as f:
            f.write(obj if isinstance(obj, str) else json.dumps(obj))

    def handoff(self, tid=7, commit=C1, **kw):
        req = {"commit": commit, "branch": "feat/dark", "checks": ["python3 -m unittest"], "release": "deploy"}
        req.update(kw)
        self.write_exchange(rf.HANDOFF_FILE, req)
        return self.flow.on_reply(SLUG, tid)

    def runner_done(self, jid, green=True):
        rj.write_run(jid, {"status": "ran", "green": green, "start": 1, "end": 2,
                           "steps": [{"nr": 1, "cmd": "python3 -m unittest", "target": "local",
                                      "status": "green" if green else "red", "rc": 0 if green else 1,
                                      "duration_s": 4, "tail": "OK" if green else "FAILED (failures=1)"}]},
                     self.data)

    def finding(self, reviewer_tid, decision, jid=None, **kw):
        f = {"decision": decision, "summary": "checked"}
        if jid:
            f["job"] = jid
        if decision == "rework":
            f["findings"] = [{"file": "app.js", "line": 3, "expected": "the switch keeps its state", "severity": "high"}]
        f.update(kw)
        self.write_exchange(rf.FINDING_FILE, f)
        return self.flow.on_reply(SLUG, reviewer_tid)

    def job(self, jid):
        return rj.read_job(jid, self.data)


class SlotRules(unittest.TestCase):
    def test_review_slot_count(self):
        on = {"mode": "on", "review_slots": 2}
        self.assertEqual(rf.review_slot_count(on, 5), 2)
        self.assertEqual(rf.review_slot_count(on, 2), 1)          # builders keep at least one slot
        self.assertEqual(rf.review_slot_count(on, 1), 0)
        self.assertEqual(rf.review_slot_count(on, None), 0)       # unlimited pool: nothing to reserve
        self.assertEqual(rf.review_slot_count({"mode": "off", "review_slots": 2}, 5), 0)
        self.assertEqual(rf.review_slot_count({"mode": "probe", "review_slots": 0}, 5), 0)

    def test_pool_full(self):
        # 5 slots, 2 for reviewers: builders get 3, reviewers 2, never each other's
        self.assertFalse(rf.pool_full("build", 2, 2, 5, 2))
        self.assertTrue(rf.pool_full("build", 3, 0, 5, 2))
        self.assertFalse(rf.pool_full("review", 3, 1, 5, 2))
        self.assertTrue(rf.pool_full("review", 0, 2, 5, 2))
        # no reviewer slots: one shared pool as before
        self.assertTrue(rf.pool_full("review", 4, 1, 5, 0))
        self.assertTrue(rf.pool_full("build", 3, 2, 5, 0))
        self.assertFalse(rf.pool_full("build", 3, 1, 5, 0))
        self.assertFalse(rf.pool_full("build", 99, 99, None, 0))

    def test_role_of(self):
        self.assertEqual(rf.role_of(12, {12: "j3-r1"}), "review")
        self.assertEqual(rf.role_of(3, {12: "j3-r1"}), "build")


class Settings(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp(prefix="aiw-flow-set-")

    def tearDown(self):
        shutil.rmtree(self.data, ignore_errors=True)

    def test_defaults_and_env(self):
        m = rj.load_mode(self.data)
        self.assertEqual((m["review_slots"], m["rounds_max"], m["reviewer"]), (1, 3, "agent"))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_REVIEW_SLOTS": "2", "AIWERKSTATT_REVIEW_ROUNDS_MAX": "5",
                                          "AIWERKSTATT_REVIEWER": "manual"}):
            m = rj.load_mode(self.data)
        self.assertEqual((m["review_slots"], m["rounds_max"], m["reviewer"]), (2, 5, "manual"))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_REVIEW_SLOTS": "99"}):
            self.assertEqual(rj.load_mode(self.data)["review_slots"], 1)     # out of range: default

    def test_set_settings_keeps_mode_and_logs(self):
        rj.set_mode("probe", "admin", data=self.data)
        m, err = rj.set_mode("", "admin", data=self.data, settings={"review_slots": 2, "rounds_max": 4,
                                                                     "reviewer_model": "model-x"})
        self.assertIsNone(err)
        self.assertEqual((m["mode"], m["review_slots"], m["rounds_max"], m["reviewer_model"]), ("probe", 2, 4, "model-x"))
        with open(rj.mode_log(self.data)) as f:
            last = json.loads(f.read().splitlines()[-1])
        self.assertEqual((last["review_slots"], last["rounds_max"]), (2, 4))
        for bad in ({"review_slots": 9}, {"review_slots": True}, {"rounds_max": 0}, {"reviewer": "robot"},
                    {"reviewer_model": "a b"}):
            self.assertIsNotNone(rj.set_mode("", "admin", data=self.data, settings=bad)[1], bad)
        self.assertEqual(rj.load_mode(self.data)["review_slots"], 2)          # a refused change keeps the old value

    def test_broken_settings_in_file_fall_back(self):
        rj.write_json(rj.mode_file(self.data), {"mode": "on", "review_slots": "lots"})
        m = rj.load_mode(self.data)
        self.assertEqual((m["mode"], m["review_slots"]), ("on", 1))


class Exchange(FlowBase):
    def read(self, name=rf.HANDOFF_FILE):
        return rf.read_exchange(self.ws, SLUG, name)

    def test_missing_valid_and_removed(self):
        self.assertEqual(self.read(), (None, None))
        self.write_exchange(rf.HANDOFF_FILE, {"commit": C1})
        self.assertEqual(self.read(), ({"commit": C1}, None))
        self.assertEqual(self.read(), (None, None))                       # one hand-off = one file

    def test_symlinks_are_not_followed(self):
        secret = os.path.join(self.data, "secret.json")
        with open(secret, "w") as f:
            f.write('{"token": "x"}')
        d = os.path.join(self.ws, SLUG, ".aiwerkstatt")
        os.makedirs(d)
        os.symlink(secret, os.path.join(d, rf.HANDOFF_FILE))
        obj, err = self.read()
        self.assertIsNone(obj)
        self.assertIn("symlinks", err)
        shutil.rmtree(d)
        os.symlink(self.data, d)                                           # the folder itself is a link
        obj, err = self.read()
        self.assertIsNone(obj)
        self.assertIsNotNone(err)

    def test_size_json_and_type(self):
        self.write_exchange(rf.HANDOFF_FILE, "x" * (rf.MAX_FILE + 10))
        self.assertIn("larger", self.read()[1])
        self.write_exchange(rf.HANDOFF_FILE, "{not json")
        self.assertIn("not valid JSON", self.read()[1])
        self.write_exchange(rf.HANDOFF_FILE, "[1, 2]")
        self.assertIn("JSON object", self.read()[1])


class HandOff(FlowBase):
    def test_builder_hands_over(self):
        self.assertEqual(self.handoff(), "handed_over")
        j = self.job("j7-r1")
        self.assertEqual((j["commit"], j["branch"], j["by"], j["phase"]), (C1, "feat/dark", "builder", "waiting_runner"))
        self.assertIn("Handed over for review: job j7-r1", self.hooks.events[-1][1])

    def test_no_file_means_the_usual_way(self):
        self.assertIsNone(self.flow.on_reply(SLUG, 7))
        self.assertEqual(self.hooks.events, [])

    def test_bad_hand_off_is_reported_and_delivered_as_usual(self):
        self.assertIsNone(self.handoff(commit="abc"))
        self.assertIn("Hand-off not accepted: commit must be the full commit hash", self.hooks.events[-1][1])
        self.assertEqual(rj.list_jobs(self.data), [])
        rj.set_mode("off", "admin", data=self.data)
        self.assertIsNone(self.handoff())
        self.assertIn("review runner is off", self.hooks.events[-1][1])

    def test_build_block_only_when_switched_on(self):
        self.assertIn(".aiwerkstatt/handoff.json", rf.build_block({"mode": "on"}))
        self.assertIn(".aiwerkstatt/handoff.json", rf.build_block({"mode": "probe"}))
        self.assertEqual(rf.build_block({"mode": "off"}), "")


class ReviewerAndRework(FlowBase):
    def start(self, tid=7, commit=C1, green=True):
        self.handoff(tid, commit)
        jid = max((j for j in rj.list_jobs(self.data) if j["thread_id"] == tid), key=lambda j: j["round"])["id"]
        self.runner_done(jid, green)
        self.flow.tick()
        j = self.job(jid)
        return jid, j["run"]["reviewer"]["thread_id"]

    def test_reviewer_starts_with_a_brief_and_its_own_role(self):
        rj.set_mode("", "admin", data=self.data, settings={"reviewer_model": "model-r", "reviewer_effort": "medium"})
        jid, rtid = self.start(green=False)
        self.assertEqual(self.job(jid)["phase"], "in_review")
        t = self.hooks.threads[rtid]
        self.assertTrue(t["title"].startswith("🔍 Review · Add a dark mode · round 1"))
        self.assertEqual((t["model"], t["effort"]), ("model-r", "medium"))
        for part in (C1, "feat/dark", "[red] `python3 -m unittest`", "FAILED (failures=1)", "review-finding.json",
                     "git fetch . %s:" % C1, "Add a dark mode switch"):
            self.assertIn(part, t["body"])
        self.assertEqual(rf.reviewer_index(self.data), {rtid: jid})
        self.assertIn("Review started: job %s" % jid, self.hooks.events[-1][1])
        self.flow.tick()                                                   # never a second reviewer
        self.assertEqual(len(self.hooks.threads), 1)

    def test_manual_reviewer_starts_nothing(self):
        rj.set_mode("", "admin", data=self.data, settings={"reviewer": "manual"})
        self.handoff()
        self.runner_done("j7-r1")
        self.flow.tick()
        self.assertEqual(self.hooks.threads, {})
        self.assertEqual(self.job("j7-r1")["phase"], "waiting_review")

    def test_green_deploys_once(self):
        jid, rtid = self.start()
        self.assertEqual(self.finding(rtid, "green", jid), "review")       # a reviewer reply never deploys by itself
        self.assertEqual(self.job(jid)["phase"], "green")
        self.assertEqual(self.job(jid)["finding"]["by"], "reviewer:%d" % rtid)
        self.flow.tick()
        self.flow.tick()
        self.assertEqual(self.hooks.deploys, [(SLUG, 7)])
        self.assertEqual(self.job(jid)["run"]["deployed"]["ok"], True)
        self.assertTrue(any("Review green: job %s" % jid in e[1] for e in self.hooks.events))
        self.assertEqual(self.hooks.comments, [])

    def test_green_without_deploy_release(self):
        self.handoff(release="none")
        self.runner_done("j7-r1")
        self.flow.tick()
        rtid = self.job("j7-r1")["run"]["reviewer"]["thread_id"]
        self.finding(rtid, "green")                                        # job may be omitted: the reviewer's own
        self.flow.tick()
        self.assertEqual(self.hooks.deploys, [])
        self.assertEqual(self.job("j7-r1")["phase"], "green")

    def test_rework_goes_back_to_the_same_builder_session_with_priority(self):
        jid, rtid = self.start()
        self.finding(rtid, "rework", jid)
        self.flow.tick()
        self.flow.tick()
        self.assertEqual(len(self.hooks.comments), 1)                      # at most once
        tid, text, urgent = self.hooks.comments[0]
        self.assertEqual((tid, urgent), (7, True))
        for part in ("Rework from the review (round 1 of 3)", "app.js:3", "the switch keeps its state",
                     ".aiwerkstatt/handoff.json"):
            self.assertIn(part, text)
        self.assertEqual(self.job(jid)["run"]["rework_task"], self.hooks.next_task)
        # the builder fixes it and hands over a new commit: round 2
        jid2, rtid2 = self.start(commit=C2)
        self.assertEqual(jid2, "j7-r2")
        self.assertNotEqual(rtid2, rtid)

    def test_escalation_after_the_round_limit(self):
        for rnd, commit in ((1, C1), (2, C2)):
            jid, rtid = self.start(commit=commit)
            self.finding(rtid, "rework", jid)
            self.flow.tick()
        self.assertIn("This is the last round", self.hooks.comments[-1][1])   # round 2 of 3 warns
        jid, rtid = self.start(commit=C3)
        self.assertEqual(jid, "j7-r3")
        self.finding(rtid, "rework", jid)
        self.flow.tick()
        self.assertEqual(len(self.hooks.comments), 2)                      # no third rework
        self.assertEqual(self.job(jid)["phase"], "escalated")
        self.assertEqual(len(self.hooks.notes), 1)
        self.assertIn("Review escalated: round 3 of 3", self.hooks.notes[0])
        self.assertIn("Review escalated", self.hooks.events[-1][1])

    def test_released_extra_round_starts_a_new_account(self):
        for commit in (C1, C2, C3):
            jid, rtid = self.start(commit=commit)
            self.finding(rtid, "rework", jid)
            self.flow.tick()
        self.assertEqual(self.job("j7-r3")["phase"], "escalated")
        before = len(self.hooks.comments)
        jid, rtid = self.start(commit="d" * 40)             # a human released another round
        self.assertEqual(jid, "j7-r4")
        self.finding(rtid, "rework", jid)
        self.flow.tick()
        self.assertEqual(self.job(jid)["phase"], "rework")  # back to the builder, not escalated again
        self.assertEqual(len(self.hooks.comments), before + 1)
        self.assertEqual(len(self.hooks.notes), 1)

    def test_escalation_not_delivered_is_tried_again(self):
        sent = []
        self.hooks.as_dict  # fakes stay in place; override notify only
        h = self.hooks.as_dict()
        h["notify"] = lambda text: sent.append(text) or len(sent) > 1
        flow = rf.Flow(h, self.ws, data=self.data, clock=self.clock)
        rj.set_mode("", "admin", data=self.data, settings={"rounds_max": 1})
        jid, rtid = self.start()
        self.finding(rtid, "rework", jid)
        flow.tick()
        self.assertEqual(len(sent), 1)
        self.assertFalse(self.job(jid)["run"].get("escalation_notified"))
        flow.tick()
        self.assertEqual(len(sent), 1)                       # not before the retry pause
        self.clock.t += rf.ESCALATION_RETRY_S + 1
        flow.tick()
        self.assertEqual(len(sent), 2)
        self.assertTrue(self.job(jid)["run"].get("escalation_notified"))
        self.clock.t += rf.ESCALATION_RETRY_S + 1
        flow.tick()
        self.assertEqual(len(sent), 2)

    def test_round_limit_is_a_setting(self):
        rj.set_mode("", "admin", data=self.data, settings={"rounds_max": 1})
        jid, rtid = self.start()
        self.finding(rtid, "rework", jid)
        self.flow.tick()
        self.assertEqual(self.job(jid)["phase"], "escalated")
        self.assertEqual(self.hooks.comments, [])

    def test_finding_from_the_api_drives_the_flow_too(self):
        jid, rtid = self.start()
        rj.record_finding(jid, {"decision": "rework", "findings": [{"expected": "x"}]}, "admin", store_dir=self.data)
        self.flow.tick()
        self.assertEqual(self.hooks.comments[0][0], 7)

    def test_reviewer_without_finding_gets_one_reminder_then_a_human_decides(self):
        jid, rtid = self.start()
        self.assertEqual(self.flow.on_reply(SLUG, rtid), "review")
        self.assertEqual(self.hooks.comments[-1][0], rtid)
        self.assertIn("not recorded: no finding file was written", self.hooks.comments[-1][1])
        self.finding(rtid, "rework", jid, findings=[])                     # invalid: rework without a finding
        self.assertEqual(len(self.hooks.comments), 1)
        self.assertIn("finished without a valid finding", self.hooks.events[-1][1])
        self.assertEqual(len(self.hooks.notes), 1)
        self.assertEqual(self.job(jid)["phase"], "in_review")             # still open for a manual finding
        self.flow.on_reply(SLUG, rtid)
        self.assertEqual(len(self.hooks.notes), 1)                         # reported once

    def test_wrong_job_in_the_finding(self):
        jid, rtid = self.start()
        self.finding(rtid, "green", "j99-r1")
        self.assertIn("names job j99-r1", self.hooks.comments[-1][1])
        self.assertEqual(self.job(jid)["phase"], "in_review")

    def test_dead_reviewer_is_noticed(self):
        jid, rtid = self.start()
        self.hooks.open.add(rtid)
        self.clock.t += 600
        self.flow.tick()
        self.assertEqual(self.hooks.comments, [])                          # still working
        self.hooks.open.clear()
        self.flow.tick()
        self.assertIn("ended without a finding", self.hooks.comments[-1][1])

    def test_create_thread_failure_releases_the_claim(self):
        self.handoff()
        self.runner_done("j7-r1")
        self.hooks.create_thread = mock.Mock(side_effect=RuntimeError("db locked"))
        self.flow.h["create_thread"] = self.hooks.create_thread
        self.flow.tick()
        self.assertEqual(self.job("j7-r1")["phase"], "waiting_review")
        self.flow.h["create_thread"] = Hooks().create_thread
        self.flow.tick()
        self.assertEqual(self.job("j7-r1")["phase"], "in_review")


class FlowView(FlowBase):
    def view(self, waiting=(), live=None, now=None):
        info = {7: {"title": "Add a dark mode", "project": SLUG, "started": 1_799_999_000},
                8: {"title": "Fix the footer", "project": SLUG, "started": None},
                9: {"title": "Write docs", "project": SLUG, "started": 1_799_999_500}}
        slots = {"max": 5, "active": 5, "review_slots": 1, "build_slots": 4, "busy_build": 1, "busy_review": 0}
        return rf.flow_view(rj.list_jobs(self.data), list(waiting), live or {}, info.get, rj.load_mode(self.data),
                            slots, index=rf.reviewer_index(self.data), now=now or self.clock())

    def test_stages_counts_and_timeline(self):
        self.handoff(7, C1)
        self.runner_done("j7-r1")
        self.flow.tick()
        rtid = self.job("j7-r1")["run"]["reviewer"]["thread_id"]
        v = self.view(waiting=[{"thread_id": 8, "slug": SLUG, "since": 1_799_999_900}],
                      live={9: {"slug": SLUG, "started": 1_799_999_500, "role": "build"},
                            rtid: {"slug": SLUG, "started": 1_800_000_000, "role": "review"}})
        self.assertEqual(v["format"], "review-flow/1")
        stages = {it["thread_id"]: it["stage"] for it in v["items"]}
        self.assertEqual(stages, {7: "review", 8: "plan", 9: "build"})    # the reviewer task is not an item
        self.assertEqual((v["counts"]["plan"], v["counts"]["build"], v["counts"]["review"]), (1, 1, 1))
        it = next(i for i in v["items"] if i["thread_id"] == 7)
        self.assertEqual((it["job"], it["round"], it["rounds_max"], it["reviewer_thread"]), ("j7-r1", 1, 3, rtid))
        self.assertEqual([s["stage"] for s in it["steps"]], ["build", "review"])
        self.assertEqual(it["steps"][0]["from"], 1_799_999_000)
        self.assertEqual(v["slots"]["review_slots"], 1)
        self.assertEqual(v["stages"], ["plan", "build", "review", "rework", "release", "live"])

    def test_rework_release_live_and_escalated(self):
        self.handoff(7, C1)
        self.runner_done("j7-r1")
        self.flow.tick()
        r7 = self.job("j7-r1")["run"]["reviewer"]["thread_id"]
        self.finding(r7, "rework", "j7-r1")
        self.flow.tick()
        v = self.view(waiting=[{"thread_id": 7, "slug": SLUG, "since": 1_800_000_000}])
        it = v["items"][0]
        self.assertEqual((it["stage"], it["waiting"], it["findings"]), ("rework", True, 1))
        self.handoff(7, C2)
        self.runner_done("j7-r2")
        self.flow.tick()
        r7b = self.job("j7-r2")["run"]["reviewer"]["thread_id"]
        self.clock.t += 60
        self.finding(r7b, "green", "j7-r2")
        self.hooks.deploy_ok = False
        self.flow.tick()
        it = self.view()["items"][0]
        self.assertEqual(it["stage"], "release")                           # green, but the deploy did not go live
        self.assertEqual([s["stage"] for s in it["steps"]], ["build", "review", "rework", "review", "release"])
        rj.update_run("j7-r2", lambda run: run.__setitem__("deployed", {"time": self.clock() + 5, "ok": True}), self.data)
        v = self.view()
        self.assertEqual(v["items"][0]["stage"], "live")
        self.assertIsNotNone(v["review_lead_median_s"])
        # a day later the finished item leaves the view
        self.assertEqual(self.view(now=self.clock() + 2 * 86400)["items"], [])

    def test_escalated_item(self):
        rj.set_mode("", "admin", data=self.data, settings={"rounds_max": 1})
        self.handoff(7, C1)
        self.runner_done("j7-r1")
        self.flow.tick()
        r7 = self.job("j7-r1")["run"]["reviewer"]["thread_id"]
        self.finding(r7, "rework", "j7-r1")
        self.flow.tick()
        v = self.view()
        self.assertEqual(v["items"][0]["stage"], "escalated")
        self.assertEqual(v["counts"]["escalated"], 1)


class OrchestratorSlots(unittest.TestCase):
    """The pool starts reviewer orders in their own slot class and builders never take those slots."""

    def setUp(self):
        import orchestrator
        self.o_mod = orchestrator
        shutil.rmtree(orchestrator.TASK_QUEUE, ignore_errors=True)
        os.makedirs(orchestrator.TASK_QUEUE)
        self.old = orchestrator.MAX_PARALLEL_RUNS
        orchestrator.MAX_PARALLEL_RUNS = 3
        rj.set_mode("on", "admin", settings={"review_slots": 1})
        rj.write_json(rf.index_file(), {"50": "j1-r1", "51": "j2-r1"})

        class FakePool(orchestrator.Orchestrator):
            def __init__(self):
                self._creds_fn = lambda p: {}
                self._client = None
                self._running = {}
                self._lock = __import__("threading").Lock()
                self.launched = []

            def _alive(self, slug):
                return self._running.get(slug)

            def _launch(self, d):
                self.launched.append(int(d["id"]))
                self._running[d["slug"]] = {"thread_id": int(d["thread_id"]), "role": d.get("role") or "build"}
        self.pool = FakePool()

    def tearDown(self):
        self.o_mod.MAX_PARALLEL_RUNS = self.old
        shutil.rmtree(self.o_mod.TASK_QUEUE, ignore_errors=True)
        os.makedirs(self.o_mod.TASK_QUEUE)
        for p in (rj.mode_file(), rf.index_file()):
            try:
                os.remove(p)
            except OSError:
                pass

    def drop(self, task_id, thread_id, slug):
        with open(os.path.join(self.o_mod.TASK_QUEUE, "%d.json" % task_id), "w") as f:
            json.dump({"id": task_id, "slug": slug, "thread_id": thread_id, "kind": "new", "text": "x"}, f)

    def test_reviewer_slot_is_reserved(self):
        for task_id, tid in ((1, 1), (2, 2), (3, 3), (4, 50)):             # three builders queued before the reviewer
            self.drop(task_id, tid, "p%d" % tid)
        self.pool.poll_once()
        self.assertEqual(self.pool.launched, [1, 2, 4])                    # 2 builder slots + the reviewer slot
        self.assertEqual(os.listdir(self.o_mod.TASK_QUEUE), ["3.json"])
        self.drop(5, 51, "p51")                                            # a second reviewer waits for its own slot
        self.pool.poll_once()
        self.assertEqual(self.pool.launched, [1, 2, 4])
        self.pool._running.pop("p50")
        self.pool.poll_once()
        self.assertEqual(self.pool.launched[-1], 5)                        # the reviewer slot goes to the reviewer
        self.assertEqual(os.listdir(self.o_mod.TASK_QUEUE), ["3.json"])
        snap = self.pool.pool_snapshot()
        self.assertEqual((snap["review_slots"], snap["busy_review"]), (1, 1))
        self.assertEqual({r["role"] for r in snap["runs"]}, {"build", "review"})

    def test_switch_off_shares_the_pool(self):
        rj.set_mode("off", "admin")
        for task_id, tid in ((1, 1), (2, 2), (3, 3), (4, 50)):
            self.drop(task_id, tid, "p%d" % tid)
        self.pool.poll_once()
        self.assertEqual(self.pool.launched, [1, 2, 3])                    # strict FIFO over all three slots


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global db, engine, store
        import db  # noqa: F401
        import engine
        import store
        import app as wk
        cls.wk = wk
        cls.coord = store.api_token_create("flow-coord", "coordinator")
        cls.restricted = store.api_token_create("flow-restricted")
        cls.c = wk.app.test_client()
        cls.pid = engine.create_project("Flow API", "x", "d", "admin", provider="demo")["id"]

    @classmethod
    def tearDownClass(cls):
        engine.delete_project(cls.pid)
        for p in (rj.mode_file(),):
            try:
                os.remove(p)
            except OSError:
                pass

    def setUp(self):
        shutil.rmtree(rj.base_dir(), ignore_errors=True)
        try:
            os.remove(rj.mode_file())
        except OSError:
            pass
        self.wk.WRITE_LIMIT.reset()

    def admin(self):
        c = self.wk.app.test_client()
        with c.session_transaction() as s:
            s["user"] = "admin"
        return c

    def test_flow_access(self):
        r = self.admin().get("/api/review/flow")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertEqual(d["format"], "review-flow/1")
        self.assertTrue({"items", "counts", "slots", "stages", "settings", "jobs", "mode"} <= set(d))
        h = {"Authorization": "Bearer " + self.coord}
        self.assertEqual(self.c.get("/api/review/flow", headers=h).status_code, 200)
        h = {"Authorization": "Bearer " + self.restricted}
        self.assertEqual(self.c.get("/api/review/flow", headers=h).status_code, 401)
        self.assertEqual(self.c.get("/api/review/flow").status_code, 401)

    def test_flow_shows_a_handed_over_job(self):
        db.execute("INSERT INTO threads(project_id,title,created_at) VALUES(?,?,?)", (self.pid, "Flow item", store.now()))
        tid = db.query_one("SELECT MAX(id) AS m FROM threads")["m"]
        a = self.admin()
        a.post("/api/review/runner/mode", json={"mode": "on"})
        r = a.post("/api/review/jobs", json={"thread_id": tid, "commit": C1, "checks": ["true"]})
        self.assertEqual(r.status_code, 201)
        items = a.get("/api/review/flow").get_json()["items"]
        it = next(i for i in items if i["thread_id"] == tid)
        self.assertEqual((it["stage"], it["title"], it["project"]), ("review", "Flow item", self.pid))

    def test_settings_through_the_mode_route(self):
        a = self.admin()
        r = a.post("/api/review/runner/mode", json={"review_slots": 2, "rounds_max": 4})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual((r.get_json()["mode"], r.get_json()["review_slots"], r.get_json()["rounds_max"]), ("off", 2, 4))
        self.assertEqual(a.post("/api/review/runner/mode", json={"review_slots": 12}).status_code, 400)
        self.assertEqual(a.post("/api/review/runner/mode", json={}).status_code, 400)
        h = {"Authorization": "Bearer " + self.coord}
        self.assertEqual(self.c.post("/api/review/runner/mode", json={"review_slots": 1}, headers=h).status_code, 401)

    def test_reply_with_hand_off_does_not_deploy(self):
        db.execute("INSERT INTO threads(project_id,title,created_at) VALUES(?,?,?)", (self.pid, "Hand-off", store.now()))
        tid = db.query_one("SELECT MAX(id) AS m FROM threads")["m"]
        self.admin().post("/api/review/runner/mode", json={"mode": "on"})
        d = os.path.join(self.wk.orch.WORKSPACES_BIND, self.pid, ".aiwerkstatt")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "handoff.json"), "w") as f:
            json.dump({"commit": C2, "checks": ["true"]}, f)
        with mock.patch.object(self.wk, "_deploy_now") as dep:
            self.assertFalse(self.wk._on_event(self.pid, tid, "reply"))
            dep.assert_not_called()
            self.wk._on_event(self.pid, tid, "reply")                      # no hand-off file: the usual deploy
            dep.assert_called_once_with(self.pid, tid)
        self.assertEqual(rj.read_job("j%d-r1" % tid)["commit"], C2)
        ev = db.query_one("SELECT type, text FROM events WHERE thread_id=? ORDER BY id DESC LIMIT 1", (tid,))
        self.assertEqual(ev["type"], "review")


class EngineUrgentFollowUp(unittest.TestCase):
    def test_rework_follow_up_is_urgent_and_resumes_the_session(self):
        import db  # noqa: F401
        import engine
        import queue_priority
        import store
        pid = engine.create_project("Flow urgent", "x", "d", "admin", provider="demo")["id"]
        try:
            db.execute("INSERT INTO threads(project_id,title,created_at,session_id) VALUES(?,?,?,?)",
                       (pid, "Builder", store.now(), "sess-123"))
            tid = db.query_one("SELECT MAX(id) AS m FROM threads")["m"]
            task_id = engine.create_comment(engine.get_project(pid), tid, "fix it", "Review", urgent=True)
            path = os.path.join(engine.TASK_QUEUE, "%d.json" % task_id)
            with open(path) as f:
                d = json.load(f)
            os.remove(path)
            self.assertEqual((d["kind"], d["session_id"], d["urgent"]), ("followup", "sess-123", True))
            self.assertTrue(queue_priority.is_urgent(d, queue_priority.empty()))
            engine.add_review_event(tid, "line")
            self.assertEqual(engine.thread_task_text(tid), "fix it")
        finally:
            engine.delete_project(pid)


if __name__ == "__main__":
    unittest.main()
