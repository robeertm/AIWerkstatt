"""The role table firm/access.py against the real routes (entry S1, docs/sign-in-security.md).

Run: cd backend && python3 -m unittest tests.test_access_roles

* every endpoint in ``app.url_map`` has exactly one line in ``access.RULES`` and every line names a real endpoint;
* for every route x role (anonymous, guest, member, admin) x method: a role below the line never reaches the route
  (401/403 before it runs, so nothing happens), a guest never writes, a guest never reads file contents, knowledge or
  live feeds; allowed guest reads are not refused by the gate;
* with the company part switched off the old rules hold (admin/member decorators answer as before).
"""
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from security_base import OFF, SecurityCase

ROLES = ("anon", "guest", "member", "admin")
RANK = {"anon": -1, "guest": 0, "member": 1, "admin": 2}
DUMMY = {"pid": "matrix-none", "tid": "999999", "thread_id": "999999", "name": "matrix-nobody", "wid": "w-none",
         "jid": "j-none", "nr": "1", "pk_id": "999999", "path": "matrix/none.txt"}


def url_for_rule(rule):
    def sub(m):
        if m.group(1) == "int":
            return "999999"               # an id that never exists, in the converter's own format
        return DUMMY.get(m.group(2), "x")
    return re.sub(r"<(?:([a-z_]+):)?([a-z_]+)>", sub, rule.rule)


class AccessMatrix(SecurityCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from firm import access
        cls.access = access
        cls.rules = [r for r in cls.wk.app.url_map.iter_rules()]

    def setUp(self):
        super().setUp()
        self.clients = {"anon": self.browser()}
        for role in ("guest", "member", "admin"):
            self.clients[role] = self.browser(self.user(role, prefix="mx-" + role))
        # nothing in the matrix may reach the network or start containers
        for target in ("requests.get", "requests.post"):
            p = mock.patch(target, side_effect=RuntimeError("no network in the matrix test"))
            p.start()
            self.addCleanup(p.stop)

    # ------------------------------------------------------------ coverage

    def test_every_route_has_exactly_one_line(self):
        endpoints = {r.endpoint for r in self.rules}
        missing = sorted(endpoints - set(self.access.RULES))
        stale = sorted(set(self.access.RULES) - endpoints)
        self.assertEqual(missing, [], "routes without a line in firm/access.py RULES")
        self.assertEqual(stale, [], "lines in firm/access.py RULES without a route")

    def test_lines_are_well_formed(self):
        for ep, r in self.access.RULES.items():
            self.assertIn(r.kind, ("public", "self", "read", "write"), ep)
            if r.kind == "public":
                self.assertIsNone(r.role, ep)
            else:
                self.assertIn(r.role, self.access.RANK, ep)
            if r.confirm:
                self.assertIn(r.confirm, self.access.PURPOSES, ep)
                self.assertNotEqual(r.kind, "read", ep)

    def test_route_without_a_line_is_admin_only(self):
        u = {"name": "x", "role": "member"}
        d = self.access.decide("some_new_route_nobody_listed", "GET", u, security_on=False)
        self.assertEqual(d.status, 403)
        self.assertIsNone(self.access.decide("some_new_route_nobody_listed", "GET",
                                             {"name": "x", "role": "admin"}, security_on=False))

    def test_critical_writes_need_a_confirmation(self):
        need = {"publish_go", "release_go", "users_add", "users_remove", "user_role_set", "user_factors_reset",
                "providers_connect", "providers_replace", "providers_disconnect", "github_connect", "github_disconnect",
                "pool_slots_set", "quota_set", "review_mode", "security_settings_set", "update_install",
                "project_delete", "password_set", "password_clear", "totp_remove", "passkey_remove",
                "recovery_new", "firm_plan_approve", "firm_accounts_secret_put", "firm_issue_token_put", "firm_issue_draft_decide", "firm_knowledge_restore",
                "firm_notify_secret_put", "firm_update_watch_registry_put", "firm_accounts_create", "data_export",
                "data_restore"}
        have = {ep for ep, r in self.access.RULES.items() if r.confirm}
        self.assertEqual(need - have, set())

    # ------------------------------------------------------------ the matrix

    def _call(self, role, method, url):
        b = self.clients[role]
        if method == "GET":
            return b.get(url)
        return b.send(method, url, {})

    def test_no_role_gets_past_its_line(self):
        problems = []
        for rule in self.rules:
            line = self.access.RULES[rule.endpoint]
            if line.kind == "public":
                continue
            url = url_for_rule(rule)
            for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
                write = self.access.is_write(line, method)
                for role in ROLES:
                    denied = (role == "anon" or RANK[role] < RANK[line.role]
                              or (role == "guest" and write))
                    if not denied:
                        continue
                    r = self._call(role, method, url)
                    want = (401, 403, 404) if role == "anon" else (403,)
                    if r.status_code not in want:
                        problems.append("%s %s as %s -> %s" % (method, rule.rule, role, r.status_code))
        self.assertEqual(problems, [])

    def test_guest_never_writes(self):
        problems = []
        for rule in self.rules:
            line = self.access.RULES[rule.endpoint]
            if line.kind in ("public", "self"):
                continue
            for method in sorted(rule.methods - {"GET", "HEAD", "OPTIONS"}):
                r = self._call("guest", method, url_for_rule(rule))
                if r.status_code != 403:
                    problems.append("%s %s -> %s" % (method, rule.rule, r.status_code))
        self.assertEqual(problems, [])

    def test_guest_reads_no_files_knowledge_or_live_feed(self):
        for ep in ("project_files", "project_file_raw", "publish_export", "project_vault", "thread_live"):
            rule = [r for r in self.rules if r.endpoint == ep][0]
            r = self.clients["guest"].get(url_for_rule(rule))
            self.assertEqual(r.status_code, 403, ep)

    def test_allowed_guest_reads_pass_the_gate(self):
        for rule in self.rules:
            line = self.access.RULES[rule.endpoint]
            if "GET" not in rule.methods or line.kind == "public" or line.role != "guest":
                continue
            r = self.clients["guest"].get(url_for_rule(rule))
            body = r.get_json(silent=True) or {}
            self.assertFalse(r.status_code == 403 and (body.get("guest") or body.get("role_required")),
                             "%s refused for a guest by the gate" % rule.rule)

    def test_table_and_route_agree_on_reads(self):
        """A role the line admits must not be turned away by the route's own decorator (table too loose)."""
        problems = []
        for rule in self.rules:
            line = self.access.RULES[rule.endpoint]
            if "GET" not in rule.methods or line.kind == "public":
                continue
            for role in ("guest", "member"):
                if RANK[role] < RANK[line.role]:
                    continue
                r = self.clients[role].get(url_for_rule(rule))
                body = r.get_json(silent=True) or {}
                if r.status_code == 403 and body.get("error") in ("Admins only.", "Coordinator or admin only.", "Reviews need a signed-in admin."):
                    problems.append("%s: line admits %s, the route refuses" % (rule.rule, role))
        self.assertEqual(problems, [])

    def test_guest_sees_projects_and_tasks(self):
        g = self.clients["guest"]
        self.assertEqual(g.get("/api/projects").status_code, 200)
        self.assertEqual(g.get("/api/me").get_json()["user"]["role"], "guest")


class AccessMatrixSwitchedOff(SecurityCase):
    env = OFF

    def test_old_rules_hold_without_the_company_part(self):
        member = self.browser(self.user("member", prefix="off-m"))
        admin = self.browser(self.user("admin", prefix="off-a"))
        self.assertEqual(member.get("/api/users").status_code, 403)
        self.assertEqual(admin.get("/api/users").status_code, 200)
        # no CSRF, no confirmation: a plain request works as before
        r = admin.c.post("/api/users", json={"name": "off-new-%d" % id(self), "pin": "1234"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(admin.c.delete("/api/users/" + r.get_json()["user"]["name"]).status_code, 200)

    def test_guest_stays_read_only_when_switched_off(self):
        g = self.browser(self.user("guest", prefix="off-g"))
        self.assertEqual(g.c.post("/api/projects", json={"name": "x"}).status_code, 403)
        self.assertEqual(g.get("/api/projects").status_code, 200)

    def test_no_guest_can_be_created_while_off(self):
        admin = self.browser(self.user("admin", prefix="off-a2"))
        r = admin.c.post("/api/users", json={"name": "off-guest-%d" % id(self), "pin": "1234", "role": "guest"})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
