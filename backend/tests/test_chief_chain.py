"""The Chief steers the slots end to end (docs/chief-central.md, "End-to-end chain"): the Chief's run has its own seat
outside the build pool, runs with coordinator rules instead of the builder rules, a slot can ask the Chief and gets its
answer as a follow-up, an action on a task belongs to the message the task was made for, the native tool loop can
answer in the chat, and the end-to-end probe walks the whole chain with the demo provider as the stand-in model.

Run: cd backend && python3 -m unittest tests.test_chief_chain
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from unittest import mock

from tests.test_chief_runtime import Base, T0, ROOT   # noqa: E402  (temporary data dirs, fake task system)

import orchestrator   # noqa: E402
from firm import chat, chief, chief_events, chief_work, store   # noqa: E402

RUNNER = os.path.join(ROOT, "agent-runner")


def _load(name, path, pkg=None):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path, submodule_search_locations=pkg)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# the runner's providers package and modules under private names (the backend has its own ``providers``)
_providers = _load("aiw_runner_providers_chain", os.path.join(RUNNER, "providers", "__init__.py"),
                   [os.path.join(RUNNER, "providers")])
cc = sys.modules["aiw_runner_providers_chain.claude_code"]
RunContext = sys.modules["aiw_runner_providers_chain.base"].RunContext
loop = _load("aiw_api_tools_loop_chain", os.path.join(RUNNER, "providers", "api_tools.py"))
demo = _load("aiw_demo_agent_chain", os.path.join(RUNNER, "demo_agent.py"))


# ------------------------------------------------------------------ own seat

class FakePool(orchestrator.Orchestrator):
    """The orchestrator's queue logic without Docker: a launch records the order and keeps the run alive."""

    def __init__(self):
        self._creds_fn = lambda p: {}
        self._client = None
        self._running = {}
        self._lock = threading.Lock()
        self.launched = []
        self.account_gate = None
        os.makedirs(orchestrator.TASK_QUEUE, exist_ok=True)

    def _alive(self, slug):
        return self._running.get(slug)

    def _launch(self, d):
        self.launched.append(d["slug"])
        role = orchestrator.CHIEF_ROLE if d["slug"] == chief.PROJECT else (d.get("role") or "build")
        self._running[d["slug"]] = {"thread_id": int(d["thread_id"]), "role": role, "account": "a1"}


def drop(tid, slug, kind="new"):
    with open(os.path.join(orchestrator.TASK_QUEUE, "%d.json" % tid), "w") as f:
        json.dump({"id": tid, "slug": slug, "thread_id": tid, "kind": kind, "text": "x"}, f)


class OwnSeat(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(orchestrator.TASK_QUEUE, ignore_errors=True)
        os.makedirs(orchestrator.TASK_QUEUE)
        p = mock.patch.object(orchestrator, "MAX_PARALLEL_RUNS", 1)
        p.start()
        self.addCleanup(p.stop)
        try:
            os.remove(orchestrator.review_jobs.mode_file())
        except OSError:
            pass
        # a priority left by another module (same data folder) would reorder the strict FIFO this test pins
        try:
            os.remove(orchestrator.PRIORITY_FILE)
        except OSError:
            pass
        self.addCleanup(shutil.rmtree, orchestrator.TASK_QUEUE, True)

    def test_the_chief_wakes_while_every_build_slot_is_busy_and_goes_first(self):
        o = FakePool()
        drop(1, "shop")
        o.poll_once()
        self.assertEqual(o.launched, ["shop"])                     # the only slot is busy now
        drop(2, "blog")                                            # a build that waits
        drop(3, chief.PROJECT)                                     # a Chief wake (newer than the waiting build)
        o.poll_once()
        self.assertEqual(o.launched, ["shop", chief.PROJECT], "the Chief never waits for a build slot")
        self.assertEqual(os.listdir(orchestrator.TASK_QUEUE), ["2.json"], "the build still waits for its slot")
        self.assertEqual(o._live_by_role(), (1, 0), "the Chief's run is not counted as a build")

    def test_the_chief_does_not_take_the_slot_of_a_build(self):
        o = FakePool()
        drop(1, chief.PROJECT)
        drop(2, "shop")
        o.poll_once()
        self.assertEqual(o.launched, [chief.PROJECT, "shop"], "a live Chief leaves the build slot free")

    def test_an_account_at_its_limit_does_not_hold_the_chief(self):
        o = FakePool()
        o.account_gate = lambda slug, provider: ("a1", 1)
        drop(1, "shop")
        drop(2, chief.PROJECT)
        o.poll_once()
        self.assertIn(chief.PROJECT, o.launched)

    def test_the_kill_switch_still_holds_the_chief(self):
        o = FakePool()
        drop(1, chief.PROJECT)
        with mock.patch.object(orchestrator, "chief_stopped", lambda: True):
            o.poll_once()
        self.assertEqual(o.launched, [])
        self.assertEqual(os.listdir(orchestrator.TASK_QUEUE), ["1.json"], "the order waits, never lost")

    def test_the_snapshot_shows_the_chief_apart_from_the_slots(self):
        o = FakePool()
        drop(1, chief.PROJECT)
        drop(2, "shop")
        o.poll_once()
        snap = o.pool_snapshot()
        self.assertEqual(snap["busy"], 1)
        self.assertEqual([r["project"] for r in snap["runs"]], ["shop"])
        self.assertEqual(snap["chief"], {"busy": True, "thread_id": 1})
        drop(3, chief.PROJECT, kind="followup")                    # a wake for the live Chief never "waits"
        self.assertEqual(o.pool_snapshot()["waiting"], 0)


# ------------------------------------------------------------------ coordinator rules

class ChiefArgv(unittest.TestCase):
    def argv(self, **kw):
        return cc.ClaudeAdapter().build_argv(RunContext(**kw))

    def test_a_chief_run_gets_coordinator_rules_and_no_subagents(self):
        tools = "Bash(aiw:*),Bash(aiw *),Read,Grep,Glob,TodoWrite,TaskCreate,TaskUpdate"
        a = self.argv(model="sonnet", allowed_tools=tools, chief=True)
        self.assertEqual(a[a.index("--allowedTools") + 1], tools, "exactly the Chief's tool list, no Agent added")
        self.assertIn("Agent", a[a.index("--disallowedTools") + 1].split(","))
        self.assertEqual(a[a.index("--permission-mode") + 1], "default")
        rules = a[a.index("--append-system-prompt") + 1]
        self.assertEqual(rules, cc.CHIEF_RULES)
        for word in ("aiw task", "aiw followup", "aiw accept", "end your turn", "no subagents"):
            self.assertIn(word, rules)
        self.assertNotIn("Agent tool", rules)
        self.assertNotIn("--settings", a, "no subagent guard: there are no subagents")

    def test_a_builder_run_keeps_its_rules(self):
        a = self.argv(model="sonnet")
        self.assertIn("Agent", a[a.index("--allowedTools") + 1].split(","))
        self.assertEqual(a[a.index("--append-system-prompt") + 1], cc._AGENT_RULES)
        self.assertEqual(a[a.index("--permission-mode") + 1], "acceptEdits")

    def test_the_session_driver_passes_the_chief_flag(self):
        with open(os.path.join(RUNNER, "session.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('os.environ.get("AIW_CHIEF") == "1"', src)
        self.assertIn("chief=CHIEF", src)


# ------------------------------------------------------------------ questions of a slot

class Questions(Base):
    def test_the_question_line_is_read_from_the_end_of_a_reply(self):
        q = chief.question_in
        self.assertEqual(q("Done.\nQUESTION TO THE CHIEF: light or dark?"), "light or dark?")
        self.assertEqual(q("**QUESTION TO THE CHIEF:** which port?"), "which port?")
        self.assertEqual(q("question to the chief: lower case works"), "lower case works")
        self.assertEqual(q("I built it. No questions."), "")
        self.assertEqual(q(""), "")
        self.assertEqual(q(None), "")

    def test_the_demo_builder_and_the_footer_use_the_same_marker(self):
        self.assertEqual(demo.QUESTION_MARK, chief.QUESTION_MARK)
        self.assertIn(chief.QUESTION_MARK, chief.TASK_FOOTER)

    def test_a_question_wakes_the_chief_at_once_and_says_how_to_answer(self):
        chief.collect(T0 - 100)
        chief_events.task_question("shop", 41, 7, question="Should the page be light or dark?")
        chief.collect(T0)
        rows = chief.pending()
        self.assertEqual([r["kind"] for r in rows], ["task.question"])
        self.assertEqual(chief.due(rows, T0), "question", "no debounce: the slot waits for the answer")
        self.assertIsNone(chief.due(rows, T0, busy=True), "a busy Chief gets it in its next wake")
        wid = chief._new_wake(rows, "question", T0)
        text = chief.batch_text(wid, chief.wake_events(wid), T0)
        self.assertIn('- question of task 41 (project shop): "Should the page be light or dark?"', text)
        self.assertIn("aiw followup <task>", text)

    def test_an_action_on_a_task_belongs_to_the_message_of_that_task(self):
        chief.collect(T0 - 100)
        m1 = chat.post("first request", "robin", now=T0)["message"]["id"]
        m2 = chat.post("second request", "robin", now=T0)["message"]["id"]
        self.tick(T0 + 1)
        chief_work.link([m2], "task", {"class": "light"}, {"thread": 41, "project": "shop"}, now=T0 + 2)
        self.assertEqual(chief_work.messages_of(41), [m2])
        self.assertEqual(chief_work.messages_of(99), [])
        self.assertEqual(sorted(chief_work.default_for(T0 + 3)), sorted([m1, m2]))
        # a later wake without a person's message (a question of a slot) is the one the Chief handles now
        chief_events.task_question("shop", 41, 7, question="light or dark?")
        self.tick(T0 + 10)
        self.assertEqual(chief_work.default_for(T0 + 11), [], "an action out of an event-only wake is for no message")

    def test_the_task_footer_tells_the_slot_how_to_ask(self):
        self.assertIn("do not guess", chief.TASK_FOOTER)
        self.assertIn("follow-up", chief.TASK_FOOTER)


class EngineQuestion(unittest.TestCase):
    def test_a_reply_with_a_question_reports_a_question_not_done(self):
        import engine   # noqa: PLC0415
        told = []
        with mock.patch.object(engine, "_tell_chief", lambda fn, *a, **k: told.append((fn, k))):
            self.assertEqual(engine._chief_question("Built.\nQUESTION TO THE CHIEF: which colour?"), "which colour?")
            self.assertEqual(engine._chief_question("Built."), "")
        with open(os.path.join(ROOT, "backend", "engine.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('_tell_chief("task_question"', src)


# ------------------------------------------------------------------ native tool loop can answer in the chat

class LoopReply(unittest.TestCase):
    def test_reply_and_note_tools_call_the_chat_routes(self):
        names = {t["name"] for t in loop.TOOLS}
        self.assertTrue({"reply_message", "chat_note", "file_task", "follow_up", "accept_task"} <= names)
        calls = []

        class Fake:
            Fail = loop.ToolFailed

            @staticmethod
            def call(method, path, body=None, query=None):
                calls.append((method, path, body))
                if path.endswith("/reply"):
                    return 201, {"message": {"id": 9, "reply_to": body["reply_to"]}}
                return 201, {"message": {"id": 10}}
        with mock.patch.object(loop, "_aiw", lambda: Fake):
            self.assertEqual(loop.run_tool("reply_message", {"message": 3, "text": "Filed task #41."}),
                             {"reply": 9, "answers": 3})
            self.assertEqual(loop.run_tool("chat_note", {"text": "Two tasks run."}), {"note": 10})
            with self.assertRaises(loop.ToolFailed):
                loop.run_tool("reply_message", {"text": "no number"})
        self.assertEqual(calls[0], ("POST", "/api/firm/chief/reply", {"reply_to": 3, "text": "Filed task #41."}))
        self.assertEqual(calls[1], ("POST", "/api/firm/chief/say", {"text": "Two tasks run."}))

    def test_the_loop_prompt_tells_the_chief_to_distribute_and_reply(self):
        for word in ("file_task", "reply_message", "accept_task", "follow_up", "never build"):
            self.assertIn(word, loop.SYSTEM_PROMPT)


# ------------------------------------------------------------------ the whole chain

class EndToEnd(unittest.TestCase):
    def test_the_chief_splits_steers_answers_and_accepts_with_the_demo_model(self):
        try:
            import flask      # noqa: F401,PLC0415
            import werkzeug   # noqa: F401,PLC0415
        except ImportError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AIWERKSTATT_", "WK_", "AIW_"))}
        p = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "chief_chain_probe.py")], env=env,
                           cwd=ROOT, capture_output=True, text=True, timeout=600)
        lines = [x for x in p.stdout.splitlines() if x.startswith("{")]
        self.assertTrue(lines, p.stdout[-2000:] + p.stderr[-2000:])
        proto = json.loads(lines[-1])
        broken = [x for x in proto.get("links", []) if not x["ok"]]
        self.assertEqual(p.returncode, 0, json.dumps({"broken": broken, "notes": proto.get("notes"),
                                                      "error": proto.get("error")}, indent=1)[:4000])
        self.assertTrue(proto["ok"])
        self.assertEqual(len(proto["links"]), 11)


if __name__ == "__main__":
    unittest.main()
