"""Chief runtime (company entry C1, docs/chief-runtime.md): wake per event batch, exactly once, modes, budget,
NEVER list, kill switch, nightly compaction, rules document, and a real runner turn with the demo provider.

Run: cd backend && python3 -m unittest tests.test_chief_runtime

The worker logic runs against a fake task system (``FakeEngine``): it records what would be filed and answers the
marker search like the real ``events`` table. The runner test starts the real session driver with the demo provider
and a tiny local API that checks the bearer token read from the 0600 file.
"""
import http.server
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from tests.test_firm_core import ROOT, FreshStore  # noqa: E402  (temporary data dirs, master switch on)

from firm import chief, events, register, store, worker  # noqa: E402

T0 = 1_800_000_000.0


class FakeEngine:
    """The task system as the Chief sees it: one thread, user messages with their task ids."""

    def __init__(self):
        self.tid = None
        self.msgs = []          # (task_id, text, urgent)
        self.busy_now = False
        self.braked_now = False
        self.session_id = ""
        self.cleared = 0

    def thread(self):
        return {"id": self.tid} if self.tid else None

    def busy(self, tid):
        return bool(tid) and self.busy_now

    def braked(self):
        return self.braked_now

    def has_marker(self, tid, mark):
        return any(mark in t for _, t, _ in self.msgs)

    def task_of_marker(self, tid, mark):
        hits = [i for i, t, _ in self.msgs if mark in t]
        return hits[-1] if hits else None

    def start(self, text):
        self.tid = 7
        self.msgs.append((len(self.msgs) + 1, text, False))
        with store.tx() as c:
            chief._kv_set(c, chief.THREAD_KEY, self.tid)
        return self.tid

    def follow(self, tid, text, urgent=False):
        self.msgs.append((len(self.msgs) + 1, text, urgent))
        return len(self.msgs)

    def clear_session(self, tid):
        self.cleared += 1
        self.session_id = ""

    def session(self, tid):
        return self.session_id


class Base(FreshStore):
    def setUp(self):
        super().setUp()
        self.eng = FakeEngine()
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_CHIEF_DEBOUNCE_S": "120", "AIWERKSTATT_CHIEF_MAX_WAIT_S": "600",
                                         "AIWERKSTATT_CHIEF_DAILY_ACTIONS": "2", "AIWERKSTATT_CHIEF_COMPACT_HOUR": "4",
                                         "AIWERKSTATT_CHIEF_EVENTS": "", "AIWERKSTATT_FIRM_CHIEF": "",
                                         "AIWERKSTATT_CHIEF_HANDOVER_TIME": "23:59"})
        p.start()
        self.addCleanup(p.stop)
        self.done = []
        # give back the web app's executor (shared process): remember it BEFORE the fake goes in, otherwise the cleanup
        # restores the fake itself and the next module's real-executor test files its task into a stand-in
        self.addCleanup(chief.set_executor, chief._executor)
        chief.set_executor(lambda action, payload, by: self.done.append((action, payload, by)) or {"ok": action})

    def tick(self, t):
        return chief.run_once(now=t, eng=self.eng)

    def wakes(self):
        return [m for m in self.eng.msgs if "[wake " in m[1]]


# ---------------------------------------------------------------- collect: exactly once

class Collect(Base):
    def test_first_call_sets_the_cursor_without_history(self):
        events.emit("task.done", {"thread": 1})
        self.assertEqual(chief.collect(T0), 0)
        self.assertEqual(chief.pending(), [])
        events.emit("task.done", {"thread": 2})
        self.assertEqual(chief.collect(T0), 1)
        self.assertEqual([json.loads(r["payload"])["thread"] for r in chief.pending()], [2])

    def test_only_waking_kinds_and_never_its_own(self):
        chief.collect(T0)
        for k in ("task.failed", "firm.worker.started", "chief.proposal", "chief.mode", "chief.message",
                  "chief.answer", "release.train.red", "plans.approved", "plans.runway"):
            events.emit(k, {})
        chief.collect(T0)
        self.assertEqual([r["kind"] for r in chief.pending()],
                         ["task.failed", "chief.message", "chief.answer", "release.train.red", "plans.runway"])

    def test_event_reaches_the_chief_exactly_once_even_after_a_lost_cursor(self):
        chief.collect(T0)
        ids = [events.emit("task.done", {"n": i}) for i in range(5)]
        chief.collect(T0)
        wid = chief._new_wake(chief.pending(), "quiet", T0)
        # crash: the cursor is lost and the same events are read again
        with store.tx() as c:
            chief._kv_set(c, chief.CURSOR_KEY, 0)
        chief.collect(T0)
        chief.collect(T0)
        self.assertEqual(chief.pending(), [], "events already in a wake never come back")
        self.assertEqual([r["event_id"] for r in chief.wake_events(wid)], ids)

    def test_two_workers_never_double(self):
        chief.collect(T0)
        for i in range(30):
            events.emit("task.done", {"n": i})
        out = []
        ts = [threading.Thread(target=lambda: out.append(chief.collect(T0))) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sum(out), 30)
        self.assertEqual(len(chief.pending()), 30)

    def test_wake_kinds_from_the_environment(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_CHIEF_EVENTS": "issue."}):
            self.assertTrue(chief.wakes_on("issue.case.new"))
            self.assertFalse(chief.wakes_on("task.done"))
            self.assertTrue(chief.wakes_on("chief.message"), "a person always wakes the Chief")


# ---------------------------------------------------------------- bundling and wakes

class Wake(Base):
    def test_debounce_then_one_wake_with_structured_lines(self):
        self.tick(T0)                                   # sets the cursor and the rules document
        events.emit("task.done", {"thread": 4, "title": "Fix login"})
        self.assertIn("waiting", self.tick(T0 + 10))
        events.emit("review.result", {"thread": 4, "state": "green"})
        self.assertIn("waiting", self.tick(T0 + 100))
        self.assertEqual(self.wakes(), [])
        r = self.tick(T0 + 100 + 121)
        self.assertIn("wake 1 (quiet, 2 event(s))", r)
        (task, text, urgent), = self.wakes()
        self.assertIn("[wake 1]", text)
        self.assertIn("You are the Chief", text, "the first wake starts the thread with the seed")
        self.assertIn("task.done", text)
        self.assertIn("review.result", text)
        self.assertFalse(urgent)
        self.assertEqual(self.tick(T0 + 400), "asleep")

    def test_max_wait_beats_a_steady_trickle(self):
        self.tick(T0)
        t = T0
        for i in range(12):
            t += 60
            events.emit("task.done", {"n": i})
            r = self.tick(t)
            if "wake" in r:
                break
        self.assertIn("max_wait", r)

    def test_human_message_wakes_at_once_even_while_busy(self):
        self.tick(T0)
        self.eng.start("seed")
        self.eng.busy_now = True
        events.emit("task.done", {})
        self.assertIn("busy", self.tick(T0 + 500))
        chief.message("Please look at the queue", "admin")
        r = self.tick(T0 + 501)
        self.assertIn("(human, 2 event(s))", r)
        _, text, urgent = self.wakes()[-1]
        self.assertTrue(urgent, "a person goes first in the queue")
        self.assertIn('message #', text)
        self.assertLess(text.index("message #"), text.index("task.done"), "human messages come first")

    def test_braked_account_holds_the_batch(self):
        self.tick(T0)
        self.eng.braked_now = True
        events.emit("task.done", {})
        self.assertIn("waiting", self.tick(T0 + 1000))
        self.assertIn("waiting", self.tick(T0 + 2000), "still braked: no wake however long it is quiet")
        self.eng.braked_now = False
        self.assertIn("wake", self.tick(T0 + 2001))

    def test_crash_after_filing_never_files_twice(self):
        self.tick(T0)
        self.eng.start("seed")
        events.emit("task.done", {})
        self.tick(T0 + 1)
        rows = chief.pending()
        wid = chief._new_wake(rows, "quiet", T0 + 200)
        self.eng.follow(7, chief.batch_text(wid, chief.wake_events(wid), T0 + 200))   # filed, then the worker died
        n = len(self.eng.msgs)
        self.tick(T0 + 300)                              # the pending wake is finished, not filed again
        self.assertEqual(len(self.eng.msgs), n)
        self.assertEqual(store.query_one("SELECT state, task_id FROM chief_wakes WHERE id=?", (wid,))["state"], "filed")

    def test_mode_off_drops_and_never_wakes(self):
        self.tick(T0)
        chief.set_mode("off", "admin")
        events.emit("task.done", {})
        self.assertIn("off", self.tick(T0 + 1000))
        self.assertEqual(self.wakes(), [])
        self.assertEqual(chief.pending(), [])
        chief.set_mode("observer", "admin")
        self.assertEqual(self.tick(T0 + 2000), "asleep", "dropped events never come back after switching on")

    def test_many_events_are_cut_but_counted(self):
        self.tick(T0)
        for i in range(60):
            events.emit("task.done", {"n": i})
        self.tick(T0 + 1)
        self.tick(T0 + 1000)
        _, text, _ = self.wakes()[-1]
        self.assertIn("and 20 more events", text)


# ---------------------------------------------------------------- compaction

class Compaction(Base):
    def at_hour(self, h, day=0):
        lt = time.localtime(T0)
        base = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, 30, 0, 0, 0, -1))
        return base + day * 86400

    def test_nightly_fresh_session_once_per_day(self):
        self.tick(self.at_hour(1))
        self.eng.start("seed")
        self.eng.session_id = "abc"
        self.assertEqual(self.tick(self.at_hour(3)), "asleep", "before the compaction hour")
        r = self.tick(self.at_hour(5))
        self.assertIn("compaction", r)
        self.assertEqual(self.eng.cleared, 1)
        _, text, _ = self.eng.msgs[-1]
        self.assertIn("Fresh session (compaction", text)
        self.assertIn("Rules of the Chief", text)
        self.assertIn("## Last handover", text)
        self.eng.session_id = "def"
        self.assertEqual(self.tick(self.at_hour(6)), "asleep", "once per day")
        self.assertIn("compaction", self.tick(self.at_hour(5, day=1)))

    def test_no_compaction_while_busy_or_without_session(self):
        self.tick(self.at_hour(1))
        self.eng.start("seed")
        self.eng.session_id = ""
        self.assertEqual(self.tick(self.at_hour(5)), "asleep")
        self.eng.session_id, self.eng.busy_now = "abc", True
        self.assertEqual(self.tick(self.at_hour(5)), "asleep")

    def test_seed_carries_handover_index_and_open_questions(self):
        from firm import knowledge as kn
        kn.save(kind="handover", name="handover-day-one", description="day one", body="Shipped the login fix.",
                by="test")
        kn.write_indexes()
        q = chief.ask("Which repo first?", ["web", "api"])
        text = chief.seed_text("compaction", T0)
        self.assertIn("Shipped the login fix.", text)
        self.assertIn("## Knowledge index (INDEX.md)", text)
        self.assertIn("question %d" % q["id"], text)


# ---------------------------------------------------------------- modes, budget, NEVER, proposals

class Modes(Base):
    TASK = {"project": "shop", "title": "Fix the cart", "text": "The cart loses items."}

    def test_default_is_observer_and_every_write_is_a_proposal(self):
        self.assertEqual(chief.mode(), "observer")
        r = chief.act("task", self.TASK, "chief:chief-runtime")
        self.assertIn("proposal", r)
        self.assertEqual(self.done, [], "observer never executes")
        self.assertEqual(r["proposal"]["reason"], "observer mode")

    def test_leading_executes_within_the_budget_then_proposes(self):
        chief.set_mode("leading", "admin")
        self.assertIn("done", chief.act("task", self.TASK, "chief:x", now=T0))
        self.assertIn("done", chief.act("followup", {"thread": 3, "text": "Also check the totals."}, "chief:x", now=T0))
        r = chief.act("priority", {"thread": 3, "action": "front"}, "chief:x", now=T0)
        self.assertIn("proposal", r, "the daily budget (2) is used up")
        self.assertEqual(r["proposal"]["reason"], "daily action budget used up")
        self.assertEqual([a for a, _, _ in self.done], ["task", "followup"])
        self.assertEqual(chief.actions_left(T0), 0)
        self.assertIn("done", chief.act("priority", {"thread": 3, "action": "front"}, "chief:x", now=T0 + 86400),
                      "a new day brings a new budget")

    def test_never_list_in_every_mode_and_never_as_a_proposal(self):
        for m in chief.MODES:
            chief.set_mode(m, "admin")
            for action in chief.NEVER:
                with self.assertRaises((chief.Refused, chief.NotFound), msg=(m, action)):
                    chief.act(action, {}, "chief:x")
                with self.assertRaises((chief.Refused, chief.NotFound)):
                    chief.propose(action, {}, "chief:x")
        self.assertEqual(self.done, [])
        self.assertEqual(store.query_one("SELECT COUNT(*) AS n FROM chief_proposals")["n"], 0)

    def test_a_never_action_smuggled_into_the_table_is_still_refused(self):
        with store.tx() as c:
            c.execute("INSERT INTO chief_proposals (action, payload, state, created) VALUES ('release','{}','pending',0)")
        pid = store.query_one("SELECT id FROM chief_proposals")["id"]
        with self.assertRaises(chief.Refused):
            chief.decide(pid, True, "admin")
        self.assertEqual(self.done, [])

    def test_unknown_or_malformed_actions(self):
        for action, payload in (("delete", {}), ("task", {"project": "x"}), ("followup", {"thread": "3", "text": "a"}),
                                ("priority", {"thread": 3, "action": "top"}), ("task", dict(self.TASK, project="_chief")),
                                ("priority", {"thread": 3, "action": "position", "position": 0})):
            with self.assertRaises(chief.Invalid, msg=(action, payload)):
                chief.act(action, payload, "chief:x")

    def test_off_refuses(self):
        chief.set_mode("off", "admin")
        with self.assertRaises(chief.Refused):
            chief.act("task", self.TASK, "chief:x")

    def test_approve_executes_as_the_person_reject_does_not(self):
        p1 = chief.act("task", self.TASK, "chief:x")["proposal"]
        p2 = chief.act("followup", {"thread": 2, "text": "go"}, "chief:x")["proposal"]
        self.assertEqual(chief.decide(p1["id"], True, "alice")["state"], "done")
        self.assertEqual(chief.decide(p2["id"], False, "alice")["state"], "rejected")
        self.assertEqual(self.done, [("task", self.TASK, "alice")])
        with self.assertRaises(chief.Conflict):
            chief.decide(p1["id"], True, "alice")
        self.assertEqual(chief.actions_done(), 0, "approved proposals do not use the Chief's own budget")

    def test_failed_execution_is_recorded(self):
        chief.set_executor(lambda *a: (_ for _ in ()).throw(RuntimeError("no such project")))
        p = chief.act("task", self.TASK, "chief:x")["proposal"]
        d = chief.decide(p["id"], True, "alice")
        self.assertEqual(d["state"], "failed")
        self.assertIn("no such project", d["result"])

    def test_mode_switch_is_audited_and_validated(self):
        with self.assertRaises(chief.Invalid):
            chief.set_mode("boss", "admin")
        chief.set_mode("leading", "admin")
        self.assertIn("chief.mode", [e["kind"] for e in events.since(0)])

    def test_pending_proposals_are_bounded(self):
        with mock.patch.object(chief, "PROPOSALS_PENDING_MAX", 3):
            for i in range(3):
                chief.act("followup", {"thread": 1, "text": str(i)}, "chief:x")
            with self.assertRaises(chief.Conflict):
                chief.act("followup", {"thread": 1, "text": "more"}, "chief:x")


# ---------------------------------------------------------------- questions, kill switch, switch off

class QuestionsAndSwitches(Base):
    def test_question_answer_wakes_the_chief(self):
        self.tick(T0)
        q = chief.ask("Ship today?", ["yes", "no"])
        with self.assertRaises(chief.Invalid):
            chief.answer(q["id"], "maybe", "alice")
        chief.answer(q["id"], "yes", "alice")
        with self.assertRaises(chief.Conflict):
            chief.answer(q["id"], "no", "alice")
        r = self.tick(T0 + 1)
        self.assertIn("human", r)
        self.assertIn('answer to question %d by alice: "yes"' % q["id"], self.wakes()[-1][1])

    def test_kill_switch_stops_job_and_writes(self):
        self.tick(T0)
        register.set_off(chief.JOB, True, actor="test")
        self.addCleanup(register.set_off, chief.JOB, False, "test")
        with self.assertRaises(chief.Stopped):
            chief.act("task", Modes.TASK, "chief:x")
        with self.assertRaises(chief.Stopped):
            chief.ask("Anything?")
        w = worker.Worker(jobs=[j for j in worker.default_jobs() if j.name == chief.JOB])
        events.emit("chief.message", {"text": "hello"})
        self.assertEqual(w.tick(T0 + 5), {"chief": "off"})
        self.assertEqual(chief.pending(), [], "nothing is collected while stopped")
        self.assertEqual(chief.status()["killed"], True)

    def test_area_switch_off(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_CHIEF": "off"}):
            self.assertFalse(chief.enabled())
            w = worker.Worker(jobs=[j for j in worker.default_jobs() if j.name == chief.JOB])
            self.assertEqual(w.tick(T0), {"chief": "off"})
            with self.assertRaises(chief.NotFound):
                chief.message("hi", "alice")

    def test_master_switch_off_means_no_job_at_all(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            self.assertEqual(worker.Worker().tick(T0), {})
            self.assertFalse(chief.enabled())

    def test_rules_document_is_created_once_and_never_overwritten(self):
        from firm import knowledge as kn
        self.tick(T0)
        d = kn.get(chief.RULES_PATH)
        self.assertIn("check the decision register", d["content"])
        self.assertIn("Answer every human message with its own", d["content"])
        self.assertIn("Done means published", d["content"])
        self.assertIn("Never write a credential", d["content"])
        kn.save(path=chief.RULES_PATH, content=d["content"] + "\n10. Be brief.\n", by="alice", base_rev=d["rev"])
        with store.tx() as c:
            c.execute("DELETE FROM firm_kv WHERE k=?", (chief.RULES_KEY,))
        self.tick(T0 + 1)
        self.assertIn("10. Be brief.", kn.get(chief.RULES_PATH)["content"])
        self.assertIn("10. Be brief.", chief.seed_text("first", T0))

    def test_card_and_status(self):
        self.assertEqual(chief.card()["state"], "asleep")
        self.assertEqual(chief.card()["mode"], "observe")
        chief.ask("Q?")
        chief.act("followup", {"thread": 1, "text": "x"}, "chief:x")
        self.assertEqual(chief.card(alive=True)["open_questions"], 2)
        self.assertEqual(chief.card(alive=True)["state"], "awake")
        chief.set_mode("off", "admin")
        self.assertEqual(chief.card()["state"], "off")


# ---------------------------------------------------------------- the runner: wake -> answer -> sleep (demo provider)

class _Api(http.server.BaseHTTPRequestHandler):
    token = ""
    seen = []

    def log_message(self, *a):
        pass

    posted = []

    def do_POST(self):
        ok = self.headers.get("Authorization") == "Bearer " + _Api.token
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        _Api.seen.append((self.path, ok))
        if ok and self.path == "/api/firm/chief/handover":
            _Api.posted.append(body)
        data = json.dumps({"handover": {"path": "handover/x.md"}} if ok else {"error": "Please sign in."}).encode()
        self.send_response(201 if ok else 401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        ok = self.headers.get("Authorization") == "Bearer " + _Api.token
        _Api.seen.append((self.path, ok))
        if not ok:
            body, code = {"error": "Please sign in."}, 401
        elif self.path.startswith("/api/firm/chief/status"):
            body, code = {"mode": "observer", "open_questions": 1, "pending_proposals": 0}, 200
        elif self.path.startswith("/api/projects"):
            body, code = {"projects": [{"id": "shop", "name": "Shop", "threads": 2, "active": False}]}, 200
        else:
            body, code = {"error": "Not found."}, 404
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class RunnerTurn(unittest.TestCase):
    def test_demo_chief_wakes_answers_and_sleeps(self):
        self.run_demo("[wake 1] 2026-01-01T00:00:00Z · mode observer · 1 event(s)\n- event 5 task.done {}\n")

    def test_demo_chief_writes_the_handover_on_the_handover_wake(self):
        _Api.posted = []
        reply = self.run_demo("[wake 2] 2026-01-01T22:30:00Z · mode observer · 0 event(s) · daily handover\n"
                              "- no events since the last wake\n\nWrite today's handover now: `aiw handover ...`\n")
        self.assertIn("Handover written.", reply)
        (body,) = _Api.posted
        self.assertEqual(set(body), {"state", "open", "next"})
        self.assertTrue(all(body.values()))

    def run_demo(self, first_text):
        tmp = tempfile.mkdtemp(prefix="aiw-chief-run-")
        events_dir, inbox, ws = (os.path.join(tmp, d) for d in ("events", "inbox", "ws"))
        for d in (events_dir, inbox, ws):
            os.makedirs(d)
        tok = "t-" + os.urandom(12).hex()
        tf = os.path.join(tmp, "token")
        fd = os.open(tf, os.O_WRONLY | os.O_CREAT, 0o600)
        os.write(fd, (tok + "\n").encode())
        os.close(fd)
        self.assertEqual(stat.S_IMODE(os.stat(tf).st_mode), 0o600)
        first = os.path.join(tmp, "first.txt")
        with open(first, "w") as f:
            f.write(first_text)
        _Api.token, _Api.seen = tok, []
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Api)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("WK_", "AIW_"))}
        env.update({"WK_SLUG": chief.PROJECT, "WK_THREAD_ID": "7", "WK_FIRST_MSG_FILE": first, "WK_FIRST_TASK": "11",
                    "WK_PROVIDER": "demo", "WK_EVENTS": events_dir, "WK_INBOX": inbox, "WK_WT": ws,
                    "WK_RUNLOG": os.path.join(tmp, "run.jsonl"), "WK_IDLE_TIMEOUT": "1", "WK_STALL_GUARD": "0",
                    "AIW_CHIEF": "1", "AIW_API": "http://127.0.0.1:%d" % srv.server_address[1], "AIW_TOKEN_FILE": tf,
                    "AIW_CLI": os.path.join(ROOT, "agent-runner", "aiw.py")})
        t = time.time()
        p = subprocess.run([sys.executable, os.path.join(ROOT, "agent-runner", "session.py")], env=env, cwd=ws,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        self.assertLess(time.time() - t, 60, "the run ends on its idle timeout (sleep), it does not stay")
        replies = []
        for name in os.listdir(events_dir):
            if name.endswith(".json"):
                with open(os.path.join(events_dir, name)) as f:
                    d = json.load(f)
                if d.get("type") == "reply":
                    replies.append(d)
        self.assertEqual(len(replies), 1, replies)
        self.assertEqual(replies[0]["task_id"], 11)
        self.assertIn("Demo Chief: woke up for [wake ", replies[0]["text"])
        self.assertIn("Mode observer, 1 project(s), 1 open question(s)", replies[0]["text"])
        self.assertTrue(_Api.seen and all(ok for _, ok in _Api.seen), _Api.seen)
        self.assertNotIn(tok, p.stdout + p.stderr, "the token is never printed")
        with open(os.path.join(tmp, "run.jsonl")) as f:
            self.assertNotIn(tok, f.read())
        return replies[0]["text"]

    def test_aiw_without_token_file_refuses(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AIW_")}
        p = subprocess.run([sys.executable, os.path.join(ROOT, "agent-runner", "aiw.py"), "status"], env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 2)
        self.assertIn("only works inside a Chief run", p.stderr)


if __name__ == "__main__":
    unittest.main()
