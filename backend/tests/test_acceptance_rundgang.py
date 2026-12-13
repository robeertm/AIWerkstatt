"""The expectations of the interim acceptance walk-through (scripts/acceptance_rundgang.py, plan entry Z1) stay true.

Run: cd backend && python3 -m unittest tests.test_acceptance_rundgang

The walk-through keeps its own role matrix (who may call which company route and what the answer is). It runs against a
real instance in a browser and is slow; this test pins the same table against the Flask routes and test clients in
seconds, so a route that is renamed or a role that gains or loses a right fails here first and the table is never silently
out of date. Roles: admin, member, guest (docs/sign-in-security.md).
"""
import importlib.util
import os
import unittest

from tests.test_firm_core import FreshStore  # noqa: E402  (sets up the temporary data dirs and the master switch)

PIN = "482916"
SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts", "acceptance_rundgang.py")


def load_script():
    spec = importlib.util.spec_from_file_location("acceptance_rundgang", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Table(FreshStore):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.script = load_script()
        for name, role in (("z1-admin", "admin"), ("z1-member", "member"), ("z1-guest", "guest")):
            if not appstore.get_user(name):
                appstore.add_user(name, PIN, role=role, **({"allow_guest": True} if role == "guest" else {}))
        cls.clients = {}
        for who in ("admin", "member", "guest"):
            c = wk.app.test_client()
            with c.session_transaction() as s:
                s["user"] = "z1-" + who
            cls.clients[who] = c

    def test_every_route_of_the_table_exists_with_its_method(self):
        adapter = wk.app.url_map.bind("localhost")
        for method, path, _ in self.script.MATRIX:
            try:
                adapter.match(path, method=method)
            except Exception as e:  # noqa: BLE001 - NotFound / MethodNotAllowed name the broken row
                self.fail("%s %s is not a route: %s" % (method, path, type(e).__name__))

    def test_nobody_below_admin_gets_a_write_through_and_a_guest_reads_neither_chat_nor_knowledge(self):
        for method, path, want in self.script.MATRIX:
            for role in ("member", "guest"):
                got = getattr(self.clients[role], method.lower())(path, json={}).status_code
                if method != "GET":
                    self.assertGreaterEqual(got, 400, "%s %s let a %s through (%s)" % (method, path, role, got))
                    self.assertNotIn(got, (200, 201, 204), "%s %s as %s" % (method, path, role))
                if role == "guest" and path in ("/api/firm/chat", "/api/firm/knowledge", "/api/firm/reports", "/api/firm/issues"):
                    self.assertEqual(got, 403, "%s %s must be closed to a guest" % (method, path))
                if want[role] == 403:
                    self.assertEqual(got, 403, "%s %s as %s" % (method, path, role))

    def test_the_reads_of_the_table_answer_as_written_for_every_role(self):
        for method, path, want in self.script.MATRIX:
            if method != "GET":
                continue
            for role in ("admin", "member", "guest"):
                got = self.clients[role].get(path).status_code
                self.assertEqual(got, want[role], "GET %s as %s" % (path, role))

    def test_the_navigation_per_role_matches_the_router(self):
        """NAV_BY_ROLE is the list the page draws: the router's ids, minus admin-only and guest-closed areas."""
        import re
        with open(os.path.join(os.path.dirname(SCRIPT), "..", "frontend", "src", "router.ts"), encoding="utf-8") as f:
            src = f.read()
        ids = re.findall(r"\{ id: '(\w+)', icon", src)
        admin_areas = set(re.findall(r"'(\w+)'", re.search(r"ADMIN_AREAS[^=]*=\s*\[([^\]]*)\]", src).group(1)))
        no_guest = set(re.findall(r"'(\w+)'", re.search(r"NO_GUEST_AREAS[^=]*=\s*\[([^\]]*)\]", src).group(1)))
        self.assertEqual(self.script.NAV_BY_ROLE["admin"], set(ids))
        self.assertEqual(self.script.NAV_BY_ROLE["member"], set(ids) - admin_areas)
        self.assertEqual(self.script.NAV_BY_ROLE["guest"], set(ids) - admin_areas - no_guest)


if __name__ == "__main__":
    unittest.main()


class NavigationNoise(unittest.TestCase):
    def test_noise_only_right_after_a_page_change(self):
        m = load_script()
        txt = "Fetch API cannot load https://x/api/y due to access control checks."
        self.assertTrue(m.is_navigation_noise(txt, 1.0))
        self.assertTrue(m.is_navigation_noise("Frame load interrupted", 0.0))
        self.assertFalse(m.is_navigation_noise(txt, 30.0))
        self.assertFalse(m.is_navigation_noise(txt, None))
        self.assertFalse(m.is_navigation_noise("TypeError: x is undefined", 1.0))
