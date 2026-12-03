"""Access matrix of every company route (/api/firm*): who may call what, with the switch on and off.

Run: cd backend && python3 -m unittest tests.test_access_matrix

The routes are read from the Flask URL map, so a route added by a later entry is covered the moment it exists: it
must answer 404 while the master switch is off, 401 to an anonymous caller, never 2xx to a member on a write, and
never 2xx to a token profile that is not on the explicit allow list below.
"""
import os
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore  # noqa: E402  (sets up the temporary data dirs)

PIN = "482916"
# Routes a coordinator token may read (everything else under /api/firm is sign-in only) and the routes a signed-in member may read.
# Release trains (docs/release-train.md): a coordinator reads the register and the trains; every train write is admin-only.
# Decision register and request book (docs/firm-book.md): a coordinator reads the lists.
COORDINATOR_READS = {"firm_register_list", "firm_events_list", "firm_view_get", "firm_update_watch_get",
                     "firm_update_watch_run",
                     "firm_repos_list", "firm_trains_list", "firm_train_get", "firm_releases_get",
                     "firm_decisions_list", "firm_decision_get", "firm_requests_list", "firm_request_get",
                     "firm_proposals_list", "firm_related_get", "firm_plans_list", "firm_plan_get",
                     "firm_plan_schedule", "firm_plan_diff", "firm_reports_list", "firm_report_get",
                     # Issue watch (docs/issue-watch.md): a coordinator reads cases, reporters and the ledger; nothing posts
                     "firm_issues_get", "firm_issue_case_get", "firm_issue_reporters_list", "firm_issue_ledger_list",
                     "firm_flow_get", "firm_capacity_get"}
# Plans (docs/firm-plans.md): the Chief token reads the same lists and WRITES drafts (and may validate a plan); nothing else.
CHIEF_READS = {"firm_register_list", "firm_events_list", "firm_plans_list", "firm_plan_get", "firm_plan_schedule",
               "firm_plan_diff",
               # Chief runtime (docs/chief-runtime.md): the book lists, its own status and the knowledge reads
               "firm_decisions_list", "firm_decision_get", "firm_requests_list", "firm_request_get", "firm_proposals_list",
               "chief_status", "chief_knowledge_search", "chief_knowledge_show",
               # issue watch flow (entry I2): the Chief reads the cases and drafts; it never posts
               "firm_issues_get", "firm_issue_case_get",
               # the Chief as the one entry point (docs/chief-central.md): the tier policy it picks from
               "chief_tiers"}
CHIEF_WRITES = {"firm_plans_validate": 200, "firm_plan_draft": 400,   # an empty body: checked / refused, nothing stored
                "chief_act": 400, "chief_propose": 400, "chief_ask": 400, "chief_book_propose": 400,
                "chief_handover": 400, "chief_issue_draft": 400,
                # chat with the Chief (docs/chief-chat.md): its reply and its note; an empty body is refused
                "chief_reply": 400, "chief_say": 400,
                # the Chief as the one entry point: accepting a finished task (an empty body names no task)
                "chief_accept": 400}
# The only write a coordinator token has under /api/firm: it SUGGESTS a change to the decision register or request book.
# A suggestion changes nothing until an admin approves it (docs/firm-book.md); every other write is sign-in only.
COORDINATOR_PROPOSES = {"firm_proposal_create"}
MEMBER_READS = {"firm_view_get", "firm_related_get", "firm_flow_get", "firm_capacity_get",
                "firm_knowledge_list", "firm_knowledge_search", "firm_knowledge_get", "firm_knowledge_revisions",
                "firm_knowledge_export", "firm_knowledge_index", "chat_get",
                "chat_work"}   # the Chief home: who works on what (docs/chief-central.md)
# Chat with the Chief: members read, mark read and write (while the setting is on); an empty body or a missing object is
# refused for a reason of its own, never as "forbidden". Guests have no chat at all.
MEMBER_CHAT_OTHER = {"chat_attachment": 404, "chat_read": 400, "chat_post": 400, "chat_question_answer": 404}
# Reads that name their object in the query (?path=): without it the route is reached and answers 400, still no 401/403
QUERY_READS = {"firm_knowledge_get", "firm_knowledge_revisions", "chief_knowledge_show"}
# Reads of one object by id: with the placeholder id of this test the object does not exist, so access granted = 404.
# an entry by number that does not exist (the matrix asks for 1 on an empty store) answers 404, still no 401/403
OBJECT_READS = {"firm_update_watch_run", "firm_train_get", "firm_decision_get", "firm_request_get", "firm_plan_get", "firm_plan_schedule",
                "firm_plan_diff", "firm_report_get",
                "firm_issue_case_get"}


class Matrix(FreshStore):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        for name, role in (("mx-admin", "admin"), ("mx-member", "member")):
            if not appstore.get_user(name):
                appstore.add_user(name, PIN, role=role)
        cls.clients = {}
        for who in ("admin", "member"):
            c = wk.app.test_client()
            with c.session_transaction() as s:
                s["user"] = "mx-" + who
            cls.clients[who] = c
        cls.clients["anon"] = wk.app.test_client()
        existing = {t["name"] for t in appstore.api_token_list()}
        cls.tokens = {}
        for profile in sorted(wk.API_ENDPOINTS) + ["restricted"]:
            name = "mx-" + profile
            if name in existing:
                appstore.api_token_delete(name)
            if profile == "app":
                continue          # bound to a project and an instance: it never reaches a company route, checked by the allow list
            cls.tokens[profile] = appstore.api_token_create(name, profile)

    def routes(self):
        out = []
        for rule in wk.app.url_map.iter_rules():
            if rule.rule == "/api/firm" or rule.rule.startswith("/api/firm/"):
                url = rule.rule
                for arg in rule.arguments:
                    url = url.replace("<%s>" % arg, "x")
                    url = url.replace("<int:%s>" % arg, "1")
                for m in rule.methods - {"HEAD", "OPTIONS"}:
                    out.append((m, url, rule.endpoint))
        return sorted(out)

    def call(self, who, method, url, token=None):
        c = self.clients.get(who) or self.clients["anon"]
        h = {"Authorization": "Bearer " + token} if token else {}
        return getattr(c, method.lower())(url, json={}, headers=h)

    def test_routes_exist(self):
        eps = {e for _, _, e in self.routes()}
        self.assertTrue({"firm_view_get", "firm_register_list", "firm_events_list", "firm_service_off"} <= eps, eps)
        self.assertGreaterEqual(len(self.routes()), 8)

    def test_master_switch_off_everything_is_404(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            for method, url, ep in self.routes():
                for who in ("admin", "member", "anon"):
                    self.assertEqual(self.call(who, method, url).status_code, 404, (who, method, url))
                for profile, tok in self.tokens.items():
                    self.assertEqual(self.call("anon", method, url, tok).status_code, 404, (profile, method, url))

    def test_anonymous_is_never_let_in(self):
        for method, url, ep in self.routes():
            self.assertEqual(self.call("anon", method, url).status_code, 401, (method, url))

    def test_member_reads_only_what_is_listed_and_never_writes(self):
        for method, url, ep in self.routes():
            code = self.call("member", method, url).status_code
            if method == "GET" and ep in MEMBER_READS:
                self.assertEqual(code, 400 if ep in QUERY_READS else 200, (method, url))
            elif ep in MEMBER_CHAT_OTHER:
                self.assertEqual(code, MEMBER_CHAT_OTHER[ep], (method, url, code))
            else:
                self.assertEqual(code, 403, (method, url, code))

    def test_tokens_only_reach_the_allow_list_and_never_write(self):
        for method, url, ep in self.routes():
            for profile, tok in self.tokens.items():
                code = self.call("anon", method, url, tok).status_code
                if profile == "coordinator" and method == "GET" and ep in COORDINATOR_READS:
                    self.assertEqual(code, 404 if ep in OBJECT_READS else 200, (profile, method, url))
                elif profile == "coordinator" and method == "POST" and ep in COORDINATOR_PROPOSES:
                    self.assertEqual(code, 400, (profile, method, url, code))   # an empty body is refused, nothing is stored
                elif profile == "chief" and method == "GET" and ep in CHIEF_READS:
                    want = 404 if ep in OBJECT_READS else (400 if ep in QUERY_READS else 200)
                    self.assertEqual(code, want, (profile, method, url))
                elif profile == "chief" and method == "POST" and ep in CHIEF_WRITES:
                    self.assertEqual(code, CHIEF_WRITES[ep], (profile, method, url, code))
                else:
                    self.assertIn(code, (401, 403), (profile, method, url, code))

    def test_admin_session_is_the_only_writer(self):
        # a write with no body is refused for a reason of its own (400/403/404/409) but never as "unauthorised"
        for method, url, ep in self.routes():
            if method == "GET":
                continue
            self.assertNotIn(self.call("admin", method, url).status_code, (401,), (method, url))

    def test_coordinator_allow_list_is_exactly_the_documented_one(self):
        listed = {e for e in wk.API_ENDPOINTS["coordinator"] if e.startswith("firm_")}
        self.assertEqual(listed, COORDINATOR_READS | COORDINATOR_PROPOSES)
        self.assertEqual({e for e in wk.API_WRITES["coordinator"] if e.startswith("firm_")}, COORDINATOR_PROPOSES)
        firm_or_chief = lambda e: e.startswith("firm_") or e.startswith("chief_")   # noqa: E731
        self.assertEqual({e for e in wk.API_ENDPOINTS["chief"] if firm_or_chief(e)}, CHIEF_READS | set(CHIEF_WRITES))
        self.assertEqual({e for e in wk.API_WRITES["chief"] if firm_or_chief(e)}, set(CHIEF_WRITES) - {"firm_plans_validate"})
        for profile, eps in wk.API_ENDPOINTS.items():
            if profile not in ("coordinator", "chief"):
                self.assertFalse({e for e in eps if e.startswith("firm_") or e.startswith("chief_")}, profile)


if __name__ == "__main__":
    unittest.main()
