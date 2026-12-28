"""A task queued before a model switch starts with the successor; resumed sessions and later choices keep theirs.

Run: cd backend && python3 -m unittest tests.test_queued_model_switch
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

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
        self.assertEqual(self.started_with(dict(d)), NEW)
        self.assertEqual(self.started_with(dict(d), resume=True), OLD)

    def test_retry_keeps_the_catalogue_of_the_request(self):
        db.execute("UPDATE tasks SET catalog=NULL WHERE id=?", (self.task,))       # requested before the switch
        thread = db.query_one("SELECT thread_id FROM tasks WHERE id=?", (self.task,))["thread_id"]
        engine._drop_descriptor(self.task, self.project, thread, "new", "x", log=False, req_model=OLD, req_effort="low")
        self.assertEqual(self.started_with(self.descriptor()), NEW)


if __name__ == "__main__":
    unittest.main()
