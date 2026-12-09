"""Role matrix over EVERY route of the app (full acceptance, entry A4): anonymous, guest, member and admin.

Run: cd backend && python3 -m unittest tests.test_role_matrix_all_routes

test_access_matrix.py walks the company routes (/api/firm*) with a member and tokens. This module walks the whole URL
map (company part, projects, tasks, providers, users, setup, security, updater, ...) with the four roles as a real
browser session (sign-in, CSRF cookie, origin), with the company part and the sign-in security switched on. The
expected shape is derived from the documented rules (docs/sign-in-security.md, docs/security.md):

* anonymous: 401 everywhere except the few open routes (health, who-am-I, the page and its assets, sign-in, sign-out);
* guest: read only. Reads from a short list, writes only to their own account (second factor) and the read marker;
* member: no write reaches an admin-only route (403); a 2xx write only on the own-account/read-marker ones or on a
  route the access table opens to members (its status then depends on the shared database: 202 for a stop of task 1);
* admin: never 401, and no route ends in a server error (the one 502 is the notifier test without a target);
* the emergency stop of the switch page is the one write that changes the world under the walk: the stored choice is
  removed after every call so the later routes are walked with the company part still on.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))   # `tests` is importable under pytest too
from tests import security_base as sb  # noqa: E402

PIN = "4821"

OPEN_FOR_ANONYMOUS = {"health", "me", "index", "static_proxy", "login", "login_second", "logout"}
# What a guest may read (docs/sign-in-security.md: projects, tasks, usage, update state, the company overview)
GUEST_READS = {"health", "me", "me_factors", "planlimit_status", "providers_list", "projects_list", "usage", "model_usage",
               "limit", "update_check", "github_status", "firm_view_get", "firm_related_get", "firm_flow_get",
               "firm_capacity_get", "index", "static_proxy",
               # guest reads by policy (firm/access.py GUEST_READ); the walk only sees a 2xx for them when the id it
               # uses exists, which depends on what an earlier test left in the shared database
               "project_detail", "thread_get", "project_activity", "app_wish_list", "app_wish_get"}
# Writes that do not need more than a signed-in session because they only touch the caller's own account or the read marker
OWN_ACCOUNT = {"totp_begin", "totp_finish", "passkey_begin", "passkey_finish", "confirm_begin", "confirm_finish",
               "thread_seen", "login", "login_second", "logout"}
MEMBER_2XX_WRITES = {"totp_begin", "passkey_begin", "thread_seen"}
# A route that tries to deliver something to a target the demo instance does not have answers 502 on purpose
ADMIN_BAD_GATEWAY = {"firm_notify_test"}


def member_policy(endpoint):
    """True when the access table (firm/access.py) lets a member write to the route: such a write may end in a 2xx
    that depends on what an earlier test left in the shared database (e.g. a task with id 1 exists or not)."""
    from firm import access
    r = access.rule(endpoint)
    return r is not None and r.role == "member"


class AllRoutes(sb.SecurityCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from firm import store as fstore, switches
        cls.fstore, cls.switches = fstore, switches

    def heal(self):
        d = self.fstore.data_dir()
        for f in ("switches.json", "setup.json"):
            try:
                os.unlink(os.path.join(d, f))
            except FileNotFoundError:
                pass

    def walk(self):
        who = {}
        for role in ("admin", "member", "guest"):
            who[role] = self.browser(self.user(role, PIN, prefix="rm-" + role), PIN)
        who["anon"] = sb.Browser(self.wk)
        rows = []
        for rule in self.wk.app.url_map.iter_rules():
            if rule.endpoint == "static":
                continue
            url = re.sub(r"<[^>]+>", "1", rule.rule)
            for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
                if rule.endpoint == "logout":
                    continue                       # it ends the session the walk is using
                codes = {}
                for name in ("anon", "guest", "member", "admin"):
                    b = who[name]
                    r = b.get(url) if method == "GET" else b.send(method, url, {})
                    codes[name] = r.status_code
                    self.heal()
                    self.assertTrue(self.switches.master_on(), (method, url, name))
                rows.append((method, url, rule.endpoint, codes))
        return rows

    def test_every_route_for_every_role(self):
        rows = self.walk()
        self.assertGreater(len(rows), 200, "the URL map shrank: is the walk reading every rule?")
        seen_guest_reads = set()
        for method, url, ep, c in rows:
            where = (method, url, ep, c)
            # --- anonymous
            if ep in OPEN_FOR_ANONYMOUS:
                self.assertNotEqual(c["anon"], 403, where)
            else:
                self.assertEqual(c["anon"], 401, where)
            # --- nobody ends in a server error; the admin is never "unauthorised"
            for name, code in c.items():
                if ep in ADMIN_BAD_GATEWAY and name == "admin":
                    self.assertEqual(code, 502, where)
                else:
                    self.assertLess(code, 500, where)
            if ep not in OPEN_FOR_ANONYMOUS:
                self.assertNotEqual(c["admin"], 401, where)
                self.assertNotEqual(c["member"], 401, where)
                self.assertNotEqual(c["guest"], 401, where)
            # --- guest: read only
            if method == "GET":
                if 200 <= c["guest"] < 300:
                    seen_guest_reads.add(ep)
                    self.assertIn(ep, GUEST_READS, where)
            else:
                if ep not in OWN_ACCOUNT:
                    self.assertEqual(c["guest"], 403, where)
                    if member_policy(ep):
                        self.assertIn(c["member"], (200, 202, 400, 403, 404, 409), where)
                    else:
                        self.assertIn(c["member"], (200, 400, 403, 404, 409), where)
            # --- member: a 2xx write only on the own-account list
            if method != "GET" and 200 <= c["member"] < 300:
                if member_policy(ep):
                    self.assertEqual(c["guest"], 403, where)       # the table says member and up: never a guest
                else:
                    self.assertIn(ep, MEMBER_2XX_WRITES, where)
            # --- a role never sees more than the role above it
            if 200 <= c["guest"] < 300:
                self.assertTrue(200 <= c["member"] < 300 and 200 <= c["admin"] < 300, where)
            if method != "GET" and ep not in OWN_ACCOUNT and 200 <= c["member"] < 300:
                self.assertTrue(200 <= c["admin"] < 300, where)
        # every listed guest read exists (a renamed endpoint must not silently fall off the list)
        eps = {ep for _, _, ep, _ in rows}
        self.assertTrue(GUEST_READS - {"static_proxy"} <= eps, GUEST_READS - eps)
        self.assertTrue(seen_guest_reads <= GUEST_READS)

    def test_guest_cannot_read_what_the_docs_withhold(self):
        """Contents, knowledge base, live feed and exports are not for guests (docs/sign-in-security.md)."""
        g = self.browser(self.user("guest", PIN, prefix="rm-g2"), PIN)
        for url in ("/api/firm/knowledge", "/api/firm/knowledge/search?q=a", "/api/firm/chat", "/api/firm/reports",
                    "/api/firm/issues", "/api/threads/1/live", "/api/firm/knowledge/export"):
            self.assertEqual(g.get(url).status_code, 403, url)


if __name__ == "__main__":
    unittest.main()
