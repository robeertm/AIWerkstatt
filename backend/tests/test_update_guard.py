"""Update guard: no update while tasks work (409), "update after current tasks" (new runs wait, running ones finish,
then the update starts by itself, cancellable), hold during the install, release notes in the update check.

Run: cd backend && python3 -m unittest tests.test_update_guard
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

_TMP_DATA = tempfile.mkdtemp(prefix="aiw-guard-data-")
_TMP_WS = tempfile.mkdtemp(prefix="aiw-guard-ws-")
atexit.register(shutil.rmtree, _TMP_DATA, True)
atexit.register(shutil.rmtree, _TMP_WS, True)
os.environ.setdefault("AIWERKSTATT_DATA", _TMP_DATA)
os.environ.setdefault("AIWERKSTATT_WORKSPACES", _TMP_WS)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import orchestrator  # noqa: E402
import store  # noqa: E402
import update_guard  # noqa: E402


def reset():
    # the test modules share one data folder: never leave a hold behind for the pool tests
    try:
        os.remove(update_guard.STATE_FILE)
    except OSError:
        pass
    update_guard._last_poll["at"] = 0.0


class Guard(unittest.TestCase):
    def setUp(self):
        reset()
        self.addCleanup(reset)

    def test_normal_operation_holds_nothing(self):
        self.assertIsNone(update_guard.phase())
        self.assertFalse(update_guard.hold_new_runs())

    def test_schedule_holds_new_runs_and_cancel_releases(self):
        self.assertTrue(update_guard.schedule("admin", "9.9.9", "1.0.0"))
        self.assertEqual(update_guard.phase(), "drain")
        self.assertTrue(update_guard.hold_new_runs())
        self.assertTrue(update_guard.cancel())
        self.assertFalse(update_guard.hold_new_runs())
        self.assertFalse(update_guard.cancel())            # nothing left to cancel

    def test_running_install_cannot_be_cancelled_or_rescheduled(self):
        update_guard.begin_install("admin", "9.9.9", "1.0.0")
        self.assertFalse(update_guard.cancel())
        self.assertFalse(update_guard.schedule("admin", "9.9.9", "1.0.0"))
        self.assertEqual(update_guard.phase(), "install")

    def test_install_hold_expires(self):
        update_guard.begin_install("admin", "9.9.9", "1.0.0")
        self.assertIsNone(update_guard.phase(now=time.time() + 7200))
        self.assertEqual(update_guard.read()["last"]["code"], "timeout")
        self.assertFalse(update_guard.hold_new_runs())

    def test_drain_waits_while_runs_work_then_starts(self):
        update_guard.schedule("admin", "9.9.9", "1.0.0")
        started = []
        start = lambda: started.append(1)       # noqa: E731 - returns None = no error
        self.assertEqual(update_guard.tick(2, start, lambda: ""), "draining")
        self.assertEqual(started, [])
        self.assertEqual(update_guard.tick(0, start, lambda: ""), "started")
        self.assertEqual(started, [1])
        self.assertEqual(update_guard.phase(), "install")    # new runs keep waiting during the install

    def test_drain_start_error_releases_the_hold(self):
        update_guard.schedule("admin", "9.9.9", "1.0.0")
        self.assertEqual(update_guard.tick(0, lambda: "no updater", lambda: ""), "error")
        self.assertIsNone(update_guard.phase())
        self.assertEqual(update_guard.read()["last"], dict(update_guard.read()["last"], code="error", text="no updater"))

    def test_install_ends_on_the_updaters_result_of_this_run(self):
        update_guard.begin_install("admin", "9.9.9", "1.0.0")
        since = update_guard.read()["since"]
        old = "0 %d updated 0.9 -> 1.0.0" % (since - 600)       # an earlier run's result does not count
        self.assertEqual(update_guard.tick(0, None, lambda: old, now=since + 20), "installing")
        update_guard._last_poll["at"] = 0.0
        self.assertEqual(update_guard.tick(0, None, lambda: "running %d x" % since, now=since + 40), "installing")
        update_guard._last_poll["at"] = 0.0
        done = "10 %d rolled back to 1.0.0: health" % (since + 50)
        self.assertEqual(update_guard.tick(0, None, lambda: done, now=since + 60), "finished")
        self.assertIsNone(update_guard.phase())
        self.assertEqual(update_guard.read()["last"]["code"], "10")

    def test_new_version_on_startup_ends_the_hold(self):
        update_guard.begin_install("admin", "9.9.9", "1.0.0")
        update_guard.on_startup("1.0.0")             # same version (restart during build): still held
        self.assertEqual(update_guard.phase(), "install")
        update_guard.on_startup("9.9.9")
        self.assertIsNone(update_guard.phase())
        self.assertIn("9.9.9", update_guard.read()["last"]["text"])


class FakePool(orchestrator.Orchestrator):
    def __init__(self):
        self._creds_fn = lambda p: {}
        self._client = None
        self._running = {}
        self._lock = __import__("threading").Lock()
        self.launched = []
        self.inbox = []
        os.makedirs(orchestrator.TASK_QUEUE, exist_ok=True)

    def _alive(self, slug):
        return self._running.get(slug)

    def _launch(self, d):
        self.launched.append(int(d["id"]))
        self._running[d["slug"]] = {"thread_id": int(d["thread_id"])}

    def _drop_inbox(self, thread_id, payload):
        self.inbox.append((thread_id, payload["kind"]))


def drop(tid, slug, kind="new", thread=None):
    with open(os.path.join(orchestrator.TASK_QUEUE, "%d.json" % tid), "w") as f:
        json.dump({"id": tid, "slug": slug, "thread_id": thread or tid, "kind": kind, "text": "x"}, f)


class PoolHold(unittest.TestCase):
    def setUp(self):
        reset()
        self.addCleanup(reset)
        shutil.rmtree(orchestrator.TASK_QUEUE, ignore_errors=True)
        os.makedirs(orchestrator.TASK_QUEUE)
        self.addCleanup(shutil.rmtree, orchestrator.TASK_QUEUE, True)
        self.old = orchestrator.MAX_PARALLEL_RUNS
        orchestrator.MAX_PARALLEL_RUNS = 5
        self.addCleanup(setattr, orchestrator, "MAX_PARALLEL_RUNS", self.old)
        try:
            os.remove(orchestrator.review_jobs.mode_file())
        except OSError:
            pass

    def test_scheduled_update_lets_no_new_run_start_and_drops_nothing(self):
        o = FakePool()
        o._running["busy"] = {"thread_id": 50}
        update_guard.schedule("admin", "9.9.9", "1.0.0")
        drop(1, "p1")
        drop(2, "p2", kind="followup")                       # no live session: would start a run
        drop(3, "busy", kind="followup", thread=50)          # follow-up into the run that already works
        o.poll_once()
        self.assertEqual(o.launched, [])
        self.assertEqual(o.inbox, [(50, "followup")])        # the running task may finish its work
        self.assertEqual(sorted(os.listdir(orchestrator.TASK_QUEUE)), ["1.json", "2.json"])
        update_guard.cancel()
        o.poll_once()
        self.assertEqual(o.launched, [1, 2])

    def test_install_hold_also_waits(self):
        o = FakePool()
        update_guard.begin_install("admin", "9.9.9", "1.0.0")
        drop(1, "p1")
        o.poll_once()
        self.assertEqual(o.launched, [])
        self.assertEqual(os.listdir(orchestrator.TASK_QUEUE), ["1.json"])


class FakeContainer:
    def __init__(self):
        self.calls = []

    def exec_run(self, cmd, **kw):
        self.calls.append((cmd, kw))
        return mock.Mock(exit_code=0, output=b"")


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global wk
        import app as wk
        for n, role in (("updboss", "admin"), ("updmember", "member")):
            if not store.get_user(n):
                store.add_user(n, "4321", role, "x")

    def setUp(self):
        reset()
        self.addCleanup(reset)
        self.container = FakeContainer()
        client = mock.Mock()
        client.containers.get.return_value = self.container
        p1 = mock.patch.object(wk.ORCH, "_client", client)
        p1.start()
        self.addCleanup(p1.stop)
        self.live = 0
        p2 = mock.patch.object(wk, "_live_runs", lambda: self.live)
        p2.start()
        self.addCleanup(p2.stop)
        wk._update_cache.update(at=0, data=None)

    def client(self, name="updboss"):
        c = wk.app.test_client()
        with c.session_transaction() as s:
            s["user"] = name
        return c

    def test_running_task_refuses_with_409_and_starts_nothing(self):
        self.live = 1
        r = self.client().post("/api/update/install", json={"when": "now"})
        self.assertEqual(r.status_code, 409)
        d = r.get_json()
        self.assertEqual(d["code"], "busy")
        self.assertEqual(d["running"], 1)
        self.assertTrue(d["can_schedule"])
        self.assertIn("still working", d["error"])
        self.assertEqual(self.container.calls, [])
        self.assertIsNone(update_guard.phase())

    def test_idle_install_starts_the_updater_with_the_repo(self):
        r = self.client().post("/api/update/install", json={})
        self.assertEqual(r.status_code, 202, r.get_json())
        cmd, kw = self.container.calls[0]
        self.assertEqual(cmd, ["sh", "/project/scripts/self-update.sh"])
        self.assertTrue(kw["detach"])
        self.assertEqual(kw["environment"]["UPDATE_REPO"], wk.config.REPO_SLUG)
        self.assertEqual(update_guard.phase(), "install")
        r2 = self.client().post("/api/update/install", json={"when": "now"})
        self.assertEqual(r2.status_code, 409)
        self.assertEqual(r2.get_json()["code"], "installing")

    def test_update_after_current_tasks_and_cancel(self):
        self.live = 2
        c = self.client()
        r = c.post("/api/update/install", json={"when": "after_tasks"})
        self.assertEqual(r.status_code, 202)
        self.assertEqual(r.get_json()["guard"]["phase"], "drain")
        self.assertEqual(self.container.calls, [])           # nothing starts while runs work
        st = c.get("/api/update/status").get_json()
        self.assertEqual((st["phase"], st["running"], st["by"]), ("drain", 2, "updboss"))
        self.assertEqual(c.delete("/api/update/install").status_code, 200)
        self.assertIsNone(update_guard.phase())
        self.assertEqual(c.delete("/api/update/install").status_code, 404)

    def test_scheduled_update_starts_when_the_runs_are_done(self):
        c = self.client()
        self.live = 1
        c.post("/api/update/install", json={"when": "after_tasks"})
        wk._update_tick()
        self.assertEqual(self.container.calls, [])
        self.live = 0
        wk._update_tick()
        self.assertEqual(self.container.calls[0][0], ["sh", "/project/scripts/self-update.sh"])
        self.assertEqual(update_guard.phase(), "install")

    def test_members_cannot_update(self):
        c = self.client("updmember")
        self.assertEqual(c.post("/api/update/install", json={}).status_code, 403)
        self.assertEqual(c.delete("/api/update/install").status_code, 403)

    def test_bad_when_is_rejected(self):
        self.assertEqual(self.client().post("/api/update/install", json={"when": "later"}).status_code, 400)

    def test_check_carries_the_release_notes_and_the_guard(self):
        resp = mock.Mock(status_code=200)
        resp.json.return_value = {"tag_name": "v999.0.0", "html_url": "https://example.invalid/r",
                                  "body": "### Fixed\n- Something.", "published_at": "2026-01-01T00:00:00Z"}
        with mock.patch.object(wk.requests, "get", return_value=resp):
            d = self.client().get("/api/update?force=1").get_json()
        self.assertTrue(d["update_available"])
        self.assertEqual(d["notes"], "### Fixed\n- Something.")
        self.assertEqual(d["guard"]["phase"], None)
        self.assertEqual(d["guard"]["running"], 0)


if __name__ == "__main__":
    unittest.main()
