"""Main switch AIWERKSTATT_FIRM: `/api/me` tells the page which optional areas exist (0.55.0, entry G1).

Run: cd backend && python3 -m unittest discover -s tests
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

_TMP_DATA = tempfile.mkdtemp(prefix="aiw-firm-data-")
_TMP_WS = tempfile.mkdtemp(prefix="aiw-firm-ws-")
atexit.register(shutil.rmtree, _TMP_DATA, True)
atexit.register(shutil.rmtree, _TMP_WS, True)
os.environ.setdefault("AIWERKSTATT_DATA", _TMP_DATA)
os.environ.setdefault("AIWERKSTATT_WORKSPACES", _TMP_WS)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
import store  # noqa: E402


class FirmSwitch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global wk
        import app as wk
        if not store.get_user("firmboss"):
            store.add_user("firmboss", "4321", "admin", "x")

    def me(self, env):
        c = wk.app.test_client()
        with c.session_transaction() as s:
            s["user"] = "firmboss"
        with mock.patch.dict(os.environ, env, clear=False):
            return c.get("/api/me").get_json()

    def test_default_is_off(self):
        env = dict(os.environ)
        env.pop("AIWERKSTATT_FIRM", None)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertFalse(config.firm_enabled())
            c = wk.app.test_client()
            with c.session_transaction() as s:
                s["user"] = "firmboss"
            self.assertEqual(c.get("/api/me").get_json()["features"], {"firm": False})

    def test_on_values(self):
        for v in ("on", "ON", "1", "true", " yes "):
            self.assertTrue(self.me({"AIWERKSTATT_FIRM": v})["features"]["firm"], v)

    def test_junk_and_off_values_stay_off(self):
        for v in ("off", "", "0", "maybe", "no"):
            self.assertFalse(self.me({"AIWERKSTATT_FIRM": v})["features"]["firm"], v)

    def test_signed_out_answer_carries_no_features(self):
        d = wk.app.test_client().get("/api/me").get_json()
        self.assertFalse(d["logged_in"])
        self.assertNotIn("features", d)


if __name__ == "__main__":
    unittest.main()
