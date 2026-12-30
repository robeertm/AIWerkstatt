"""A task queued before a model switch starts with the successor; resumed sessions and later choices keep theirs.

Run: cd backend && python3 -m unittest tests.test_queued_model_switch
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

_TMP_DATA = tempfile.mkdtemp(prefix="aiw-qms-data-")
_TMP_WS = tempfile.mkdtemp(prefix="aiw-qms-ws-")
for _d in (_TMP_DATA, _TMP_WS):
    atexit.register(shutil.rmtree, _d, True)
os.environ.setdefault("AIWERKSTATT_DATA", _TMP_DATA)
os.environ.setdefault("AIWERKSTATT_WORKSPACES", _TMP_WS)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import db  # noqa: E402
import engine  # noqa: E402
import orchestrator  # noqa: E402
import providers  # noqa: E402

OLD, NEW = "claude-sonnet-5-5", "claude-sonnet-5-6"


class Rule(unittest.TestCase):
    def test_only_new_sessions_of_tasks_from_before_the_switch(self):
        spec = providers.get_spec("claude")
        start = providers.start_model
        self.assertEqual(start(spec, OLD, "", False), NEW)
        self.assertEqual(start(spec, "claude-opus-5-5", "claude-opus-4-8", False), "claude-opus-5-6")
        self.assertEqual(start(spec, OLD, "", True), OLD)                           # resumed session
        self.assertEqual(start(spec, OLD, spec.default_model, False), OLD)          # chosen after the switch
        for other in ("claude-opus-4-8", "claude-fable-5-1", NEW, "", "unknown"):  # no successor: unchanged
            self.assertEqual(start(spec, other, "", False), other)
        self.assertEqual(start(None, OLD, "", False), OLD)

    def test_successors_exist_in_the_same_family(self):
        ids = {m.id: m for m in providers.get_spec("claude").models}
        for m in ids.values():
            if m.replaced_by:
                self.assertIn(m.replaced_by, ids)
                self.assertEqual(m.replaced_by.split("-")[1], m.id.split("-")[1])


class QueuedTask(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        old_range = engine.config.PORT_RANGE
        engine.config.PORT_RANGE = (28200, 28299)
        try:
            p = engine.create_project("Switch %d" % time.time_ns(), "x", "d", "tester")
        finally:
            engine.config.PORT_RANGE = old_range
        cls.project = p if isinstance(p, dict) else engine.get_project(p)

    def setUp(self):
        self.q = tempfile.mkdtemp(prefix="aiw-qms-q-")
        self.addCleanup(shutil.rmtree, self.q, True)
        self.old_queue, engine.TASK_QUEUE = engine.TASK_QUEUE, self.q
        self.addCleanup(setattr, engine, "TASK_QUEUE", self.old_queue)
        r = engine.create_thread(self.project, "Build it", "Build a clock.", "tester", model=OLD, effort="low")
        self.task = db.query_one("SELECT id FROM tasks WHERE thread_id=?", (r["thread_id"],))["id"]

    def descriptor(self):
        with open(os.path.join(self.q, "%d.json" % self.task), encoding="utf-8") as f:
            return json.load(f)

    def started_with(self, d, resume=False):
        orchestrator.Orchestrator._start_model(None, d, resume)
        return d["model"]

    def test_choice_made_under_the_current_catalogue_is_kept(self):
        d = self.descriptor()
        self.assertEqual(d["catalog"], providers.get_spec("claude").default_model)
        self.assertEqual(self.started_with(d), OLD)

    def test_task_queued_before_the_switch_moves_to_the_successor(self):
        d = self.descriptor()
        del d["catalog"]                            # written by the previous release
        self.assertEqual(self.started_with(dict(d), resume=True), OLD)     # that session ran on the older model
        self.assertEqual(self.started_with(dict(d)), NEW)
        self.assertEqual(self.started_with(dict(d), resume=True), NEW)     # once lifted, it stays lifted

    def test_retry_keeps_the_catalogue_of_the_request(self):
        db.execute("UPDATE tasks SET catalog=NULL WHERE id=?", (self.task,))       # requested before the switch
        thread = db.query_one("SELECT thread_id FROM tasks WHERE id=?", (self.task,))["thread_id"]
        engine._drop_descriptor(self.task, self.project, thread, "new", "x", log=False, req_model=OLD, req_effort="low")
        self.assertEqual(self.started_with(self.descriptor()), NEW)


class Box:
    pass


class Containers:
    def __init__(self):
        self.runs = []

    def run(self, image, **kw):
        self.runs.append(kw)
        return Box()


class Client:
    def __init__(self):
        self.containers = Containers()


class StartPaths(unittest.TestCase):
    """One test per way a run can start. Each goes through the real Orchestrator._launch with a fake Docker client."""

    @classmethod
    def setUpClass(cls):
        QueuedTask.setUpClass.__func__(cls)

    def setUp(self):
        self.q = tempfile.mkdtemp(prefix="aiw-qms-q-")
        self.ws = tempfile.mkdtemp(prefix="aiw-qms-run-")
        for d in (self.q, self.ws):
            self.addCleanup(shutil.rmtree, d, True)
        orch = orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
        orch._client, orch._creds_fn, orch.account_fn = Client(), (lambda p: {}), None
        orch._lock, orch._running = threading.Lock(), {}
        self.orch = orch
        for target, name, value in (
                (engine, "TASK_QUEUE", self.q), (orchestrator, "TASK_QUEUE", self.q),
                (orchestrator, "WORKSPACES_BIND", self.ws), (orchestrator, "AGENTHOME_BIND", os.path.join(self.ws, "home")),
                (orch, "_ensure_vault", lambda slug: ""), (orch, "_write_first", lambda t, x: os.path.join(self.ws, "first")),
                (orch, "_resume_ok", lambda cfg, sid: True), (orch, "_machine_of", lambda slug, t: None),
                (orchestrator.review_flow, "build_block", lambda *a: ""), (orchestrator.threading, "Thread", mock.MagicMock())):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    # -- helpers ------------------------------------------------------------
    def order(self, model=OLD, before_switch=True):
        """A new order; ``before_switch`` = written by the previous release (no catalogue recorded)."""
        r = engine.create_thread(self.project, "Build it", "Build a clock.", "tester", model=model, effort="low")
        thread = r["thread_id"]
        task = db.query_one("SELECT id FROM tasks WHERE thread_id=?", (thread,))["id"]
        if before_switch:
            db.execute("UPDATE tasks SET catalog=NULL WHERE id=?", (task,))
            d = self.queued(task)
            d.pop("catalog", None)
            orchestrator.Orchestrator._requeue(self.orch, d)
        return task, thread

    def queued(self, task):
        with open(os.path.join(self.q, "%d.json" % task), encoding="utf-8") as f:
            return json.load(f)

    def start(self, task):
        """Claim the descriptor and start it -> (model, resumed session id) the runner gets."""
        d = self.queued(task)
        os.remove(os.path.join(self.q, "%d.json" % task))
        self.orch._launch(d)
        env = self.orch._client.containers.runs[-1]["environment"]
        return env["WK_MODEL"], env["WK_RESUME_SID"]

    def session(self, thread, sid="s-1"):
        db.execute("UPDATE threads SET session_id=? WHERE id=?", (sid, thread))

    def started(self, **kw):
        task, thread = self.order(**kw)
        model = self.start(task)[0]
        self.session(thread)
        db.execute("UPDATE tasks SET status='running' WHERE id=?", (task,))
        return task, thread, model

    def pinned(self, model):
        """The project itself is set to a model (no choice by the requester)."""
        old = self.project["model"]
        db.execute("UPDATE projects SET model=? WHERE id=?", (model, self.project["id"]))
        self.project = engine.get_project(self.project["id"])

        def back():
            db.execute("UPDATE projects SET model=? WHERE id=?", (old, self.project["id"]))
            self.__class__.project = engine.get_project(self.project["id"])
        self.addCleanup(back)

    def hang(self, task, thread, times):
        for _ in range(times):
            engine._add_event(thread, task, "hung", "quiet", "System")
        engine.requeue_hung(task, thread, self.project["id"], {"session_id": "s-1", "quiet_s": 1500})

    def retry(self, task):
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        db.execute("UPDATE tasks SET started_at=?, finished_at=?, status='failed', error=NULL WHERE id=?",
                   (past, past, task))
        engine.resurrect_stale_tasks(lambda project: False)

    # -- one test per start path ---------------------------------------------
    def test_new_session_moves_to_the_successor_and_stores_it(self):
        task, _ = self.order()
        self.assertEqual(self.start(task), (NEW, ""))
        self.assertEqual(db.query_one("SELECT run_model FROM tasks WHERE id=?", (task,))["run_model"], NEW)

    def test_resumed_follow_up_stays_on_the_successor(self):
        self.pinned(OLD)                                    # follow-up without a choice resolves to the older model
        _, thread, model = self.started()
        self.assertEqual(model, NEW)
        follow = engine.create_comment(self.project, thread, "one more thing", "tester")
        self.assertEqual(self.start(follow), (NEW, "s-1"))

    def test_hang_requeue_in_the_same_session(self):
        task, thread, _ = self.started()
        self.hang(task, thread, 1)
        self.assertEqual(self.start(task), (NEW, "s-1"))

    def test_hang_requeue_in_a_fresh_session(self):
        task, thread, _ = self.started()
        self.hang(task, thread, 2)
        self.assertEqual(self.start(task), (NEW, ""))

    def test_hang_requeue_on_a_project_set_to_the_older_model(self):
        self.pinned(OLD)
        task, thread, model = self.started(model=None)      # no choice by the requester at all
        self.assertEqual(model, NEW)
        self.hang(task, thread, 1)
        self.assertEqual(self.start(task), (NEW, "s-1"))

    def test_self_healing_retry_of_a_new_order(self):
        task, _, _ = self.started()
        self.retry(task)
        self.assertEqual(self.start(task), (NEW, ""))

    def test_self_healing_retry_of_a_follow_up(self):
        self.pinned(OLD)
        _, thread, _ = self.started()
        follow = engine.create_comment(self.project, thread, "go on", "tester")
        self.assertEqual(self.start(follow)[0], NEW)
        self.retry(follow)
        self.assertEqual(self.start(follow), (NEW, "s-1"))

    def test_order_that_had_to_wait_for_a_slot(self):
        task, _ = self.order()
        orchestrator.Orchestrator._requeue(self.orch, self.queued(task))      # pool or account full: put back as it is
        self.assertEqual(self.start(task), (NEW, ""))

    def test_another_model_in_between_does_not_reopen_the_fall_back(self):
        self.pinned(OLD)
        _, thread, _ = self.started()
        small = engine.create_comment(self.project, thread, "small fix", "tester", model="claude-haiku-5-5", effort="low")
        self.assertEqual(self.start(small)[0], "claude-haiku-5-5")
        follow = engine.create_comment(self.project, thread, "back to work", "tester")
        self.assertEqual(self.start(follow), (NEW, "s-1"))

    def test_explicit_other_models_are_never_changed(self):
        for chosen in ("claude-haiku-5-5", "claude-fable-5-1"):
            with self.subTest(chosen):
                _, thread, _ = self.started()
                follow = engine.create_comment(self.project, thread, "small fix", "tester", model=chosen, effort="low")
                self.assertEqual(self.start(follow), (chosen, "s-1"))

    def test_older_model_picked_after_the_switch_is_respected(self):
        _, thread, _ = self.started()
        follow = engine.create_comment(self.project, thread, "use the older one", "tester", model=OLD, effort="low")
        self.assertEqual(self.start(follow), (OLD, "s-1"))

    def test_session_started_on_the_older_model_keeps_it(self):
        self.pinned(OLD)
        task, thread = self.order(before_switch=False)      # chosen under today's catalogue
        self.assertEqual(self.start(task)[0], OLD)
        self.session(thread)
        follow = engine.create_comment(self.project, thread, "more", "tester")
        self.assertEqual(self.start(follow), (OLD, "s-1"))


if __name__ == "__main__":
    unittest.main()
