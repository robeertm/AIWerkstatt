"""Automatic night update (off by default), hold, going back and "Set up the updater".

Run: cd backend && python3 -m unittest tests.test_update_auto
"""
import atexit
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

_TMP_DATA = tempfile.mkdtemp(prefix="aiw-auto-data-")
_TMP_WS = tempfile.mkdtemp(prefix="aiw-auto-ws-")
atexit.register(shutil.rmtree, _TMP_DATA, True)
atexit.register(shutil.rmtree, _TMP_WS, True)
os.environ.setdefault("AIWERKSTATT_DATA", _TMP_DATA)
os.environ.setdefault("AIWERKSTATT_WORKSPACES", _TMP_WS)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import store  # noqa: E402
import update_guard  # noqa: E402
import update_settings  # noqa: E402
import updater_setup  # noqa: E402


def local(hour, minute=0):
    """An epoch second at the given local time today."""
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hour, minute, 0, 0, 0, -1))


def reset():
    for f in (update_guard.STATE_FILE, update_settings.SETTINGS_FILE):
        try:
            os.remove(f)
        except OSError:
            pass
    update_guard._last_poll["at"] = 0.0


OLD = "2026-01-01T00:00:00Z"
INFO = {"latest": "9.9.9", "update_available": True, "published_at": OLD}


class Decision(unittest.TestCase):
    def d(self, info=INFO, phase=None, updater=True, settings=None, now=None, check=True):
        s = {"auto": True}
        s.update(settings or {})
        return update_settings.auto_decision(info, "1.0.0", phase, updater, s, now if now is not None else local(3), check)

    def test_off_by_default(self):
        self.assertEqual(update_settings.auto_decision(INFO, "1.0.0", None, True, {}, local(3)), (False, "off"))
        self.assertFalse(update_settings.auto_enabled())

    def test_installs_in_the_window(self):
        self.assertEqual(self.d(), (True, ""))

    def test_stands_back_outside_the_window(self):
        self.assertEqual(self.d(now=local(12)), (False, "window"))
        self.assertEqual(self.d(now=local(1, 59)), (False, "window"))
        self.assertEqual(self.d(now=local(5, 0)), (False, "window"))

    def test_stands_back_for_a_hold(self):
        self.assertEqual(self.d(settings={"hold": "1.0.0"}), (False, "held"))

    def test_stands_back_for_a_switched_off_search(self):
        self.assertEqual(self.d(check=False), (False, "check_off"))

    def test_stands_back_while_something_runs_or_no_updater(self):
        self.assertEqual(self.d(phase="drain"), (False, "busy"))
        self.assertEqual(self.d(phase="install"), (False, "busy"))
        self.assertEqual(self.d(updater=False), (False, "no_updater"))

    def test_nothing_new(self):
        self.assertEqual(self.d(info={"latest": "1.0.0", "update_available": False}), (False, "none"))

    def test_a_version_younger_than_a_day_waits(self):
        now = local(3)
        young = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 3600))
        self.assertEqual(self.d(info=dict(INFO, published_at=young), now=now), (False, "young"))
        old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 30 * 3600))
        self.assertEqual(self.d(info=dict(INFO, published_at=old), now=now), (True, ""))

    def test_missing_publish_date_does_not_block(self):
        self.assertEqual(self.d(info={"latest": "9.9.9", "update_available": True}), (True, ""))

    def test_one_try_per_version(self):
        self.assertEqual(self.d(settings={"last_auto": {"version": "9.9.9", "at": 1}}), (False, "tried"))
        self.assertEqual(self.d(info=dict(INFO, latest="9.9.10"), settings={"last_auto": {"version": "9.9.9", "at": 1}}),
                         (True, ""))

    def test_window_crossing_midnight(self):
        old = update_settings.WINDOW
        self.addCleanup(setattr, update_settings, "WINDOW", old)
        update_settings.WINDOW = (23 * 60, 2 * 60)
        self.assertTrue(update_settings.in_window(local(23, 30)))
        self.assertTrue(update_settings.in_window(local(1, 0)))
        self.assertFalse(update_settings.in_window(local(12)))


class Endpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global wk
        import app as wk
        for n, role in (("autoboss", "admin"), ("automember", "member")):
            if not store.get_user(n):
                store.add_user(n, "4321", role, "x")

    def setUp(self):
        reset()
        self.addCleanup(reset)
        self.calls = []
        self.previous = b"0.9.0\n"
        outer = self

        class Container:
            def exec_run(self, cmd, **kw):
                outer.calls.append((cmd, kw))
                return mock.Mock(exit_code=0, output=outer.previous if cmd[-1] == "--previous" else b"")

        client = mock.Mock()
        client.containers.get.return_value = Container()
        p1 = mock.patch.object(wk.ORCH, "_client", client)
        p1.start()
        self.addCleanup(p1.stop)
        self.live = 0
        p2 = mock.patch.object(wk, "_live_runs", lambda: self.live)
        p2.start()
        self.addCleanup(p2.stop)
        wk._update_cache.update(at=0, data=None)
        wk._auto_tick["at"] = 0.0
        p3 = mock.patch.object(wk, "_release_info", lambda force=False: dict(INFO, current=wk.config.VERSION))
        p3.start()
        self.addCleanup(p3.stop)

    def client(self, name="autoboss"):
        c = wk.app.test_client()
        with c.session_transaction() as s:
            s["user"] = name
        return c

    def install_calls(self):
        return [c for c in self.calls if c[0][-1] != "--previous"]

    # ---- settings
    def test_settings_default_off_and_admin_only(self):
        d = self.client().get("/api/update/settings").get_json()
        self.assertFalse(d["auto"])
        self.assertIsNone(d["hold"])
        self.assertEqual(d["previous"], "0.9.0")
        self.assertTrue(d["updater"])
        m = self.client("automember")
        self.assertEqual(m.get("/api/update/settings").status_code, 403)
        self.assertEqual(m.put("/api/update/settings", json={"auto": True}).status_code, 403)

    def test_switch_auto_and_hold(self):
        c = self.client()
        d = c.put("/api/update/settings", json={"auto": True}).get_json()
        self.assertTrue(d["auto"])
        d = c.put("/api/update/settings", json={"hold": True}).get_json()
        self.assertEqual(d["hold"], wk.config.VERSION)
        d = c.put("/api/update/settings", json={"hold": False}).get_json()
        self.assertIsNone(d["hold"])
        self.assertEqual(c.put("/api/update/settings", json={"auto": "yes"}).status_code, 400)

    def test_hold_refuses_install_and_shows_in_the_check(self):
        c = self.client()
        c.put("/api/update/settings", json={"hold": True})
        r = c.post("/api/update/install", json={})
        self.assertEqual((r.status_code, r.get_json()["code"]), (409, "held"))
        self.assertEqual(self.install_calls(), [])
        self.assertEqual(c.get("/api/update").get_json()["held"], wk.config.VERSION)
        c.put("/api/update/settings", json={"hold": False})
        self.assertEqual(c.post("/api/update/install", json={}).status_code, 202)

    # ---- automatic update
    def test_auto_schedules_in_the_window_and_the_run_is_the_checked_one(self):
        self.client().put("/api/update/settings", json={"auto": True})
        self.assertEqual(wk._auto_update_tick(local(3)), "scheduled")
        self.assertEqual(update_guard.phase(), "drain")
        self.assertEqual(update_guard.read()["by"], "auto")
        self.assertEqual(update_settings.last_auto()["version"], "9.9.9")
        # idle: the guard starts the very same script a click starts
        self.assertEqual(update_guard.tick(0, wk._start_updater, wk._read_update_result), "started")
        cmd = self.install_calls()[0][0]
        self.assertEqual(cmd, ["sh", "/project/scripts/self-update.sh"])
        self.assertEqual(update_guard.phase(), "install")

    def test_auto_does_nothing_when_switched_off(self):
        self.assertIsNone(wk._auto_update_tick(local(3)))
        self.assertIsNone(update_guard.phase())

    def test_auto_waits_for_tasks_and_gives_up_when_the_window_ends(self):
        self.client().put("/api/update/settings", json={"auto": True})
        self.assertEqual(wk._auto_update_tick(local(3)), "scheduled")
        self.live = 1
        self.assertEqual(update_guard.tick(1, wk._start_updater, wk._read_update_result), "draining")
        self.assertEqual(update_guard.phase(), "drain")
        self.assertEqual(wk._auto_update_tick(local(6)), "cancelled")
        self.assertIsNone(update_guard.phase())

    def test_auto_tries_a_version_once(self):
        self.client().put("/api/update/settings", json={"auto": True})
        wk._auto_update_tick(local(3))
        update_guard.clear({"code": "10", "text": "rolled back"})
        wk._auto_tick["at"] = 0.0
        self.assertEqual(wk._auto_update_tick(local(4)), "tried")
        self.assertIsNone(update_guard.phase())

    def test_auto_stands_back_when_the_search_is_off(self):
        self.client().put("/api/update/settings", json={"auto": True})
        with mock.patch.object(wk.config, "UPDATE_CHECK", False):
            self.assertIsNone(wk._auto_update_tick(local(3)))
        self.assertIsNone(update_guard.phase())

    # ---- going back
    def test_rollback_starts_the_script_with_the_flag_and_holds_the_old_version(self):
        c = self.client()
        r = c.post("/api/update/rollback", json={})
        self.assertEqual(r.status_code, 202, r.get_json())
        self.assertEqual(r.get_json()["target"], "0.9.0")
        self.assertEqual(self.install_calls()[0][0], ["sh", "/project/scripts/self-update.sh", "--rollback"])
        st = update_guard.status(0)
        self.assertEqual((st["phase"], st["kind"], st["target"]), ("install", "rollback", "0.9.0"))
        since = update_guard.read()["since"]
        done = "0 %d went back 1.0.0 -> 0.9.0" % (since + 30)
        self.assertEqual(update_guard.tick(0, None, lambda: done, now=since + 60), "finished")
        self.assertEqual(update_settings.held(), "0.9.0")      # no update notice until the admin releases it

    def test_rollback_refused_without_previous_or_with_running_tasks(self):
        c = self.client()
        self.previous = b""
        r = c.post("/api/update/rollback", json={})
        self.assertEqual((r.status_code, r.get_json()["code"]), (409, "no_previous"))
        self.previous = b"0.9.0\n"
        self.live = 2
        r = c.post("/api/update/rollback", json={})
        self.assertEqual((r.status_code, r.get_json()["code"]), (409, "busy"))
        self.assertEqual(self.install_calls(), [])
        r = c.post("/api/update/rollback", json={"when": "after_tasks"})
        self.assertEqual(r.status_code, 202)
        self.assertEqual(update_guard.status(2)["kind"], "rollback")

    def test_scheduled_rollback_starts_with_the_flag(self):
        self.live = 1
        self.client().post("/api/update/rollback", json={"when": "after_tasks"})
        self.live = 0
        wk._update_tick()
        self.assertEqual(self.install_calls()[0][0][-1], "--rollback")

    def test_rollback_admin_only(self):
        self.assertEqual(self.client("automember").post("/api/update/rollback", json={}).status_code, 403)

    # ---- no updater
    def test_missing_updater_names_the_click_not_a_command(self):
        wk.ORCH._client.containers.get.side_effect = Exception("not found")
        r = self.client().post("/api/update/install", json={})
        d = r.get_json()
        self.assertEqual((r.status_code, d["code"]), (409, "no_updater"))
        self.assertNotIn("docker", d["error"].lower())
        self.assertNotIn("`", d["error"])

    def test_setup_updater_endpoint(self):
        with mock.patch.object(wk.updater_setup, "setup", return_value="created") as m:
            r = self.client().post("/api/update/setup-updater")
        self.assertEqual((r.status_code, r.get_json()["result"]), (200, "created"))
        m.assert_called_once()
        with mock.patch.object(wk.updater_setup, "setup", side_effect=updater_setup.SetupError("plain reason")):
            r = self.client().post("/api/update/setup-updater")
        self.assertEqual((r.status_code, r.get_json()["error"]), (409, "plain reason"))
        self.assertEqual(self.client("automember").post("/api/update/setup-updater").status_code, 403)


class Setup(unittest.TestCase):
    def fake(self, labels=None, existing=None, image=True):
        web = mock.Mock()
        web.labels = {"com.docker.compose.project": "aiwerkstatt",
                      "com.docker.compose.project.working_dir": "/srv/stack"} if labels is None else labels
        web.attrs = {"NetworkSettings": {"Networks": {"aiwerkstatt_internal": {}, "aiwerkstatt-chief": {}}}}
        client = mock.Mock()

        def get(name):
            if name == updater_setup.WEB_NAME:
                return web
            if existing is not None:
                return existing
            raise Exception("not found")
        client.containers.get.side_effect = get
        if not image:
            client.images.get.side_effect = Exception("no image")
        return client

    def test_creates_the_sidecar_with_the_compose_labels_and_the_install_folder(self):
        client = self.fake()
        self.assertEqual(updater_setup.setup(client), "created")
        client.images.build.assert_not_called()
        args, kw = client.containers.run.call_args
        self.assertEqual(args[0], updater_setup.UPDATER_IMAGE)
        self.assertEqual(kw["name"], "aiwerkstatt-updater")
        self.assertEqual(kw["volumes"], {"/srv/stack": {"bind": "/project", "mode": "rw"}})
        self.assertEqual(kw["environment"], {"DOCKER_HOST": "tcp://dockerproxy:2375"})
        self.assertEqual(kw["network"], "aiwerkstatt_internal")
        self.assertEqual(kw["labels"]["com.docker.compose.service"], "updater")
        self.assertEqual(kw["labels"]["com.docker.compose.project"], "aiwerkstatt")
        self.assertEqual(kw["restart_policy"], {"Name": "unless-stopped"})

    def test_builds_the_image_when_it_is_missing(self):
        client = self.fake(image=False)
        self.assertEqual(updater_setup.setup(client), "created")
        client.images.build.assert_called_once()
        self.assertEqual(client.images.build.call_args[1]["tag"], updater_setup.UPDATER_IMAGE)

    def test_the_recipe_travels_with_the_app(self):
        self.assertTrue(os.path.isfile(os.path.join(updater_setup.CONTEXT, "Dockerfile")))

    def test_a_stopped_sidecar_is_started_a_running_one_left_alone(self):
        stopped = mock.Mock(status="exited")
        self.assertEqual(updater_setup.setup(self.fake(existing=stopped)), "started")
        stopped.start.assert_called_once()
        running = mock.Mock(status="running")
        client = self.fake(existing=running)
        self.assertEqual(updater_setup.setup(client), "present")
        client.containers.run.assert_not_called()

    def test_without_compose_labels_it_says_so_in_plain_words(self):
        with self.assertRaises(updater_setup.SetupError) as cm:
            updater_setup.setup(self.fake(labels={}))
        self.assertNotIn("`", str(cm.exception))

    def test_build_failure_is_a_plain_message(self):
        client = self.fake(image=False)
        client.images.build.side_effect = Exception("network down")
        with self.assertRaises(updater_setup.SetupError) as cm:
            updater_setup.setup(client)
        self.assertIn("could not be built", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
