"""Issue watch view (docs/firm-issues-view.md): what the page reads and the confirmation of the one post.

The page itself is pinned by ``frontend/tests/issues.test.mjs``; here the backend side: the list carries the footer of
a post, the server clock and the trust of each reporter; approving a draft needs a fresh confirmation while sign-in
security is on, rejecting is the same route and therefore asks too; members and guests read nothing.
"""
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AIWERKSTATT_DATA", tempfile.mkdtemp(prefix="aiw-issueview-data-"))
os.environ.setdefault("AIWERKSTATT_WORKSPACES", tempfile.mkdtemp(prefix="aiw-issueview-ws-"))
sys.path.insert(0, BACKEND)

from firm import access, issue_watch as iw, store  # noqa: E402

ENV = {"AIWERKSTATT_FIRM": "on", "AIWERKSTATT_FIRM_ISSUES": "", "AIWERKSTATT_FIRM_SECURITY": ""}


class IssueView(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)

    def setUp(self):
        store.set_path(None)
        self.addCleanup(store.close)
        p = mock.patch.dict(os.environ, ENV)
        p.start()
        self.addCleanup(p.stop)
        iw.save_repo({"remote": "view/demo", "forge_url": "https://forge.example"}, "admin")
        self.addCleanup(iw.delete_repo, "view-demo", "admin")
        now = time.time()
        with store.tx() as c:
            c.execute("DELETE FROM issue_cases WHERE repo_id='view-demo'")
            for n, uid in ((1, 71), (2, 72)):
                c.execute("INSERT INTO issue_cases(repo_id, remote, number, kind, title, reporter_forge, reporter_id, "
                          "reporter_login, created, updated) VALUES('view-demo','view/demo',?, 'issue', 'A title', "
                          "'forge.example', ?, ?, ?, ?)", (n, uid, "rep%d" % uid, now, now))
        self.addCleanup(self._clean)
        iw.set_reporter("forge.example", 71, {"trusted": True}, "admin")

    def _clean(self):
        with store.tx() as c:
            c.execute("DELETE FROM issue_cases WHERE repo_id='view-demo'")
            c.execute("DELETE FROM reporters WHERE forge='forge.example' AND user_id IN (71, 72)")

    def client(self, role):
        name = "iv-" + role
        if not appstore.get_user(name):
            appstore.add_user(name, "482916", role=role)
        c = wk.app.test_client()
        with c.session_transaction() as s:
            s["user"] = name
        return c

    def test_list_carries_footer_clock_and_trust(self):
        d = self.client("admin").get("/api/firm/issues?repo=view-demo").get_json()
        self.assertEqual(d["footer"], iw.AI_FOOTER)
        self.assertAlmostEqual(d["now"], time.time(), delta=60)
        trust = {c["number"]: c["reporter_trusted"] for c in d["cases"]}
        self.assertEqual(trust, {1: True, 2: False})
        self.assertTrue(all(c["reporter_alone"] is False for c in d["cases"]))

    def test_members_and_guests_read_nothing(self):
        for role in ("member", "guest"):
            self.assertEqual(self.client(role).get("/api/firm/issues").status_code, 403, role)

    def test_posting_needs_a_fresh_confirmation(self):
        rule = access.RULES["firm_issue_draft_decide"]
        self.assertEqual(rule.confirm, "issue.post")
        self.assertIn("issue.post", access.PURPOSES)
        admin = {"name": "x", "role": "admin"}
        d = access.decide("firm_issue_draft_decide", "POST", admin, security_on=True)
        self.assertEqual(d.confirm, "issue.post")
        self.assertIsNone(access.decide("firm_issue_draft_decide", "POST", admin, security_on=False))

    def test_saving_a_draft_does_not_post(self):
        c = self.client("admin")
        case = iw.find_case("view-demo", 1)
        r = c.post("/api/firm/issues/cases/%d/drafts" % case["id"],
                   json={"stage": "build", "body": "Working on it.", "action": "comment"})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()["draft"]["state"], "pending")
        d = c.get("/api/firm/issues/cases/%d" % case["id"]).get_json()
        self.assertEqual([x["state"] for x in d["drafts"]], ["pending"])
        self.assertIsNone(iw.get_case(case["id"])["answered_at"])


if __name__ == "__main__":
    unittest.main()
