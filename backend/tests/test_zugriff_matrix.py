"""Access matrix pinned to a file (entry AS35): tests/daten/zugriff.json says, per endpoint, what the route needs.

Run: cd backend && python3 -m unittest tests.test_zugriff_matrix

* the route count of the test equals the route count of the app (counter-check over url_map and view_functions);
* a new endpoint fails here until it is listed in the file on purpose (and in firm/access.py RULES);
* every route that is not public answers 401 without a sign-in, whatever the method;
* a public route is listed by name in the file, so nothing becomes open by accident.
The role-by-role walk lives in test_role_matrix_all_routes.py and test_access_roles.py.
"""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import security_base as sb  # noqa: E402

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "daten", "zugriff.json")
# open on purpose: the page, its assets and the sign-in dance (same list as the role walk)
OPEN_ANON = {"health", "me", "index", "static_proxy", "login", "login_second", "logout"}


class ZugriffMatrix(sb.SecurityCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with open(TABLE, encoding="utf-8") as f:
            cls.table = json.load(f)["endpoints"]
        cls.rules = [r for r in cls.wk.app.url_map.iter_rules() if r.endpoint != "static"]

    def test_route_count_matches_the_app(self):
        eps = {r.endpoint for r in self.rules}
        views = {e for e in self.wk.app.view_functions if e != "static"}
        self.assertEqual(eps, views, "url_map and view_functions disagree")
        self.assertEqual(len(self.table), len(eps))
        self.assertEqual(sorted(set(self.table) ^ eps), [], "endpoints missing from or stale in tests/daten/zugriff.json")

    def test_table_equals_the_access_rules(self):
        from firm import access
        for ep, (kind, role) in self.table.items():
            r = access.RULES.get(ep)
            self.assertIsNotNone(r, "no access rule for " + ep)
            self.assertEqual([r.kind, r.role], [kind, role], ep)

    def test_public_routes_are_the_listed_ones(self):
        public = {ep for ep, (kind, _) in self.table.items() if kind == "public"}
        self.assertTrue(OPEN_ANON <= public | {"static_proxy"} or OPEN_ANON - public <= {"static_proxy"}, OPEN_ANON - public)
        self.assertEqual(sorted(public - OPEN_ANON), [], "public route not on the open list")

    def test_anonymous_is_refused_everywhere_else(self):
        anon = sb.Browser(self.wk)
        checked = 0
        for rule in self.rules:
            if rule.endpoint in OPEN_ANON:
                continue
            url = re.sub(r"<[^>]+>", "1", rule.rule)
            for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
                r = anon.get(url) if method == "GET" else anon.send(method, url, {})
                self.assertEqual(r.status_code, 401, (method, url, rule.endpoint))
                checked += 1
        self.assertGreater(checked, 200)


if __name__ == "__main__":
    unittest.main()
