"""A follow-up that lands in the inbox of a run which is already closing must not be lost.

The runner reads its inbox in a loop and closes after an idle time; a follow-up dropped between the last look and
the end of the run was never read (the Chief's second wake stayed unanswered). The order rides along in the inbox
file, and when the run is gone the orchestrator puts every unread follow-up back into the task queue.

Run: cd backend && python3 -m unittest tests.test_followup_closing_run
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import orchestrator  # noqa: E402


class Box:
    """Just what ``_monitor`` needs of a container."""
    id = "c1"

    def wait(self):
        return {"StatusCode": 0}

    def remove(self, force=False):
        pass


def make():
    o = orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
    o._running = {}
    o._lock = threading.Lock()
    return o


class ClosingRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aiw-closing-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name, sub in (("INBOX_BIND", "inbox"), ("TASK_QUEUE", "queue")):
            p = mock.patch.object(orchestrator, name, os.path.join(self.tmp, sub))
            p.start()
            self.addCleanup(p.stop)
        os.makedirs(orchestrator.TASK_QUEUE)

    def queued(self):
        out = []
        for n in sorted(os.listdir(orchestrator.TASK_QUEUE)):
            with open(os.path.join(orchestrator.TASK_QUEUE, n)) as f:
                out.append(json.load(f))
        return out

    def test_a_follow_up_for_a_live_run_carries_its_order(self):
        o = make()
        box = Box()
        o._running["app"] = {"container": box, "thread_id": 7}
        with mock.patch.object(o, "_alive", return_value=o._running["app"]):
            o._handle({"id": 12, "slug": "app", "thread_id": 7, "kind": "followup", "text": "more"})
        inbox = orchestrator.Orchestrator._thread_inbox(o, 7)
        names = [n for n in os.listdir(inbox) if n.endswith(".json")]
        self.assertEqual(len(names), 1)
        with open(os.path.join(inbox, names[0])) as f:
            payload = json.load(f)
        self.assertEqual((payload["kind"], payload["id"], payload["text"]), ("followup", 12, "more"))
        self.assertEqual(payload["order"]["slug"], "app")

    def test_an_unread_follow_up_is_queued_again_when_the_run_ends(self):
        o = make()
        box = Box()
        o._running["app"] = {"container": box, "thread_id": 7}
        order = {"id": 12, "slug": "app", "thread_id": 7, "kind": "followup", "text": "more"}
        o._drop_inbox(7, {"kind": "followup", "id": 12, "text": "more", "order": order})
        o._drop_inbox(7, {"kind": "stop", "id": None, "text": ""})      # a stop for a run that is gone: just dropped
        o._monitor("app", box)
        self.assertEqual(self.queued(), [order])
        inbox = orchestrator.Orchestrator._thread_inbox(o, 7)
        self.assertEqual([n for n in os.listdir(inbox) if n.endswith(".json")], [])
        self.assertNotIn("app", o._running)

    def test_a_follow_up_the_runner_already_read_is_not_queued_twice(self):
        o = make()
        box = Box()
        o._running["app"] = {"container": box, "thread_id": 7}
        o._monitor("app", box)          # the runner removes what it read: the inbox holds nothing
        self.assertEqual(self.queued(), [])

    def test_an_old_inbox_file_without_an_order_is_only_removed(self):
        o = make()
        box = Box()
        o._running["app"] = {"container": box, "thread_id": 7}
        o._drop_inbox(7, {"kind": "followup", "id": 5, "text": "old"})
        o._monitor("app", box)
        self.assertEqual(self.queued(), [])


if __name__ == "__main__":
    unittest.main()
