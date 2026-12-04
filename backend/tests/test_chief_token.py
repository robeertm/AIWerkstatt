"""Chief token profile and routes (company entry C1, docs/chief-runtime.md).

Run: cd backend && python3 -m unittest tests.test_chief_token

The profile may call its positive list and nothing else; observer turns every write into a proposal, leading acts
within the daily budget, the NEVER list has no route at all, the kill switch answers 503, the token reaches the run
as a 0600 file inside the container (archive upload before start), never in argv or the environment.
"""
import io
import os
import tarfile
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore  # noqa: E402  (temporary data dirs, master switch on)

from firm import access, chief, events, register  # noqa: E402

PIN = "482916"
EXPECTED = {
    # reads of the company
    "projects_list", "project_detail", "thread_get", "firm_register_list", "firm_events_list",
    "firm_plans_list", "firm_plan_get", "firm_plan_schedule", "firm_plan_diff",
    "firm_decisions_list", "firm_decision_get", "firm_requests_list", "firm_request_get", "firm_proposals_list",
    "chief_status", "chief_knowledge_search", "chief_knowledge_show",
    # issue watch flow (entry I2): the Chief reads the cases and drafts answers, a person posts them
    "firm_issues_get", "firm_issue_case_get",
    # writes: plan drafts (validate is a check), and its own routes (proposals in observer mode)
    "firm_plans_validate", "firm_plan_draft", "chief_act", "chief_propose", "chief_ask", "chief_book_propose",
    "chief_handover", "chief_issue_draft",
    "chief_reply", "chief_say",   # chat with the Chief (docs/chief-chat.md)
    "chief_tiers", "chief_accept",   # the Chief as the one entry point (docs/chief-central.md)
}
EXPECTED_WRITES = {"firm_plan_draft", "chief_act", "chief_propose", "chief_ask", "chief_book_propose", "chief_handover",
                   "chief_issue_draft", "chief_reply", "chief_say", "chief_accept"}
# a sample of what the Chief may never reach (release, publish, plan approval, settings, users, providers, secrets,
# update, its own mode, deciding its own proposals, the plain task routes)
NEVER_CALLS = (
    ("post", "/api/projects/x/release"), ("post", "/api/projects/x/publish"), ("post", "/api/update/install"),
    ("post", "/api/firm/plans/x/approve"), ("post", "/api/pool/slots"), ("post", "/api/quota"),
    ("post", "/api/users"), ("post", "/api/providers/claude/credentials"), ("put", "/api/firm/accounts/1/secret"),
    ("put", "/api/firm/chief/mode"), ("post", "/api/firm/chief/proposals/1/decide"),
    ("post", "/api/firm/chief/questions/1/answer"), ("post", "/api/firm/chief/message"),
    ("post", "/api/queue/1/priority"), ("post", "/api/projects/x/threads"), ("post", "/api/threads/1/comment"),
    ("get", "/api/firm/chief"), ("put", "/api/firm/knowledge/doc"), ("post", "/api/firm/decisions"),
)


class ChiefToken(FreshStore):
    @classmethod
    def setUpClass(cls):
        global wk, appstore, engine, db, orch, chief_api
        try:
            import app as wk
            import chief_api
            import store as appstore
            import engine
            import db
            import orchestrator as orch
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        for name, role in (("ct-admin", "admin"), ("ct-member", "member")):
            if not appstore.get_user(name):
                appstore.add_user(name, PIN, role=role)
        cls.admin, cls.member, cls.anon = wk.app.test_client(), wk.app.test_client(), wk.app.test_client()
        for c, n in ((cls.admin, "ct-admin"), (cls.member, "ct-member")):
            with c.session_transaction() as s:
                s["user"] = n
        cls.tok = appstore.api_token_create("ct-chief", "chief")
        cls.coord = appstore.api_token_create("ct-coord", "coordinator")

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_CHIEF_DAILY_ACTIONS": "1", "AIWERKSTATT_FIRM_CHIEF": ""})
        p.start()
        self.addCleanup(p.stop)
        wk.CHIEF_LIMIT.reset()
        proj = engine.create_project("Chief target %s" % self.id().rsplit(".", 1)[-1][:12], "x", "d", "ct-admin",
                                     provider="demo")
        self.pid = proj["id"]
        self.addCleanup(self._cleanup_projects)
        self.addCleanup(self._cleanup_tasks)
        # the web app's executor (another module may have swapped it in this shared test process)
        chief.set_executor(chief_api.make_executor(engine, db, wk.queue_priority, lambda: orch))
        wk.ORCH._running.pop(chief.PROJECT, None)

    def _cleanup_projects(self):
        """Every project this test made goes again: the test process shares one database and one port range."""
        for pid in (self.pid, chief.PROJECT):
            engine.delete_project(pid)
        self.assertIsNone(engine.get_project(self.pid))

    def _cleanup_tasks(self):
        for r in db.query_all("SELECT t.id FROM tasks t JOIN threads h ON h.id=t.thread_id WHERE h.project_id IN (?,?)",
                              (self.pid, chief.PROJECT)):
            try:
                os.remove(os.path.join(engine.TASK_QUEUE, "%d.json" % r["id"]))
            except OSError:
                pass
            db.execute("UPDATE tasks SET status='cancelled' WHERE id=? AND status NOT IN ('done','cancelled')", (r["id"],))

    def h(self, tok=None):
        return {"Authorization": "Bearer " + (tok or self.tok)}

    def act(self, action, payload):
        return self.anon.post("/api/firm/chief/act", headers=self.h(), json={"action": action, "payload": payload})

    def threads(self):
        return db.query_all("SELECT * FROM threads WHERE project_id=?", (self.pid,))

    def task_payload(self):
        return {"project": self.pid, "title": "Fix the cart", "text": "The cart loses items."}

    # ---- the positive list
    def test_positive_list_is_exactly_the_documented_one(self):
        self.assertEqual(set(wk.API_ENDPOINTS["chief"]), EXPECTED)
        self.assertEqual(set(wk.API_WRITES["chief"]), EXPECTED_WRITES)

    def test_no_route_of_the_profile_is_a_critical_write(self):
        for ep in wk.API_ENDPOINTS["chief"]:
            r = access.rule(ep)
            self.assertIsNotNone(r, ep)
            self.assertIsNone(r.confirm, "%s needs a fresh confirmation: never a Chief route" % ep)

    def test_never_routes_answer_401(self):
        for method, url in NEVER_CALLS:
            code = getattr(self.anon, method)(url, headers=self.h(), json={}).status_code
            self.assertIn(code, (401, 404), (method, url, code))
            self.assertNotEqual(code // 100, 2)

    def test_every_route_outside_the_list_refuses_the_token(self):
        """A sweep over the whole URL map: outside its list the Chief token is no user (never 2xx, never a 400 that
        would mean the route looked at the body)."""
        for rule in wk.app.url_map.iter_rules():
            if rule.endpoint in EXPECTED or rule.endpoint in ("static", "static_proxy", "index") or \
                    not rule.rule.startswith("/api/"):
                continue
            url = rule.rule
            for arg in rule.arguments:
                url = url.replace("<int:%s>" % arg, "1").replace("<%s>" % arg, "x")
            for m in sorted(rule.methods - {"HEAD", "OPTIONS"}):
                code = getattr(self.anon, m.lower())(url, headers=self.h(), json={}).status_code
                if access.rule(rule.endpoint) and access.rule(rule.endpoint).kind == "public":
                    continue
                self.assertIn(code, (401, 403, 404, 405), (m, url, rule.endpoint, code))

    def test_people_and_other_tokens_cannot_use_the_chief_routes(self):
        for c, h in ((self.admin, {}), (self.member, {}), (self.anon, self.h(self.coord))):
            r = c.post("/api/firm/chief/act", headers=h, json={"action": "task", "payload": self.task_payload()})
            self.assertIn(r.status_code, (401, 403), r.status_code)
        self.assertEqual(len(self.threads()), 0)

    # ---- modes
    def test_observer_turns_a_task_into_a_proposal(self):
        r = self.act("task", self.task_payload())
        self.assertEqual(r.status_code, 202, r.get_json())
        self.assertEqual(r.get_json()["mode"], "observer")
        self.assertEqual(len(self.threads()), 0, "observer never files")
        pid = r.get_json()["proposal"]["id"]
        d = self.admin.post("/api/firm/chief/proposals/%d/decide" % pid, json={"approve": True})
        self.assertEqual(d.status_code, 200, d.get_json())
        self.assertEqual(d.get_json()["proposal"]["state"], "done")
        (th,) = self.threads()
        self.assertEqual(th["origin"], chief.ORIGIN)
        self.assertIsNone(th["review"], "approved Chief tasks run like coordinator tasks")

    def test_leading_files_within_the_budget(self):
        chief.set_mode("leading", "ct-admin")
        r = self.act("task", self.task_payload())
        self.assertEqual(r.status_code, 201, r.get_json())
        tid = r.get_json()["done"]["thread"]
        self.assertEqual([t["id"] for t in self.threads()], [tid])
        r2 = self.act("followup", {"thread": tid, "text": "Check the totals too."})
        self.assertEqual(r2.status_code, 202, "budget 1 is used up: the follow-up becomes a proposal")
        self.assertEqual(r2.get_json()["proposal"]["reason"], "daily action budget used up")

    def test_leading_priority_and_followup(self):
        chief.set_mode("leading", "ct-admin")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_CHIEF_DAILY_ACTIONS": "5"}):
            tid = self.act("task", self.task_payload()).get_json()["done"]["thread"]
            r = self.act("priority", {"thread": tid, "action": "urgent"})
            self.assertEqual(r.status_code, 201, r.get_json())
            r = self.act("followup", {"thread": tid, "text": "Also the totals."})
            self.assertEqual(r.status_code, 201, r.get_json())
            self.assertEqual(self.act("followup", {"thread": 999999, "text": "x"}).status_code, 400)
            self.assertEqual(self.act("task", dict(self.task_payload(), project=chief.PROJECT)).status_code, 400)

    def test_never_actions_are_refused_through_the_api(self):
        chief.set_mode("leading", "ct-admin")
        for action in chief.NEVER:
            self.assertEqual(self.act(action, {}).status_code, 403, action)
            r = self.anon.post("/api/firm/chief/propose", headers=self.h(), json={"action": action, "payload": {}})
            self.assertEqual(r.status_code, 403, action)

    def test_mode_switch_admin_only(self):
        self.assertEqual(self.member.put("/api/firm/chief/mode", json={"mode": "leading"}).status_code, 403)
        r = self.admin.put("/api/firm/chief/mode", json={"mode": "leading"})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(chief.mode(), "leading")
        self.assertEqual(self.admin.put("/api/firm/chief/mode", json={"mode": "boss"}).status_code, 400)
        self.assertEqual(access.rule("chief_mode_set").confirm, "chief.mode", "the switch needs a fresh confirmation")

    def test_mode_switch_needs_a_fresh_confirmation_with_sign_in_security(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_SECURITY": "on"}):
            r = self.admin.put("/api/firm/chief/mode", json={"mode": "leading"})
        self.assertNotEqual(r.status_code, 200)
        self.assertEqual(chief.mode(), "observer")

    # ---- kill switch, questions, messages, status
    def test_kill_switch_answers_503_on_writes(self):
        register.set_off(chief.JOB, True, actor="test")
        self.addCleanup(register.set_off, chief.JOB, False, "test")
        self.assertEqual(self.act("task", self.task_payload()).status_code, 503)
        r = self.anon.post("/api/firm/chief/ask", headers=self.h(), json={"text": "Ship?"})
        self.assertEqual(r.status_code, 503)
        r = self.anon.post("/api/firm/chief/book", headers=self.h(), json={"kind": "request",
                                                                          "payload": {"quote": "Dark theme"}})
        self.assertEqual(r.status_code, 503)
        st = self.anon.get("/api/firm/chief/status", headers=self.h())
        self.assertEqual(st.status_code, 200)
        self.assertTrue(st.get_json()["killed"])
        self.assertTrue(orch.chief_stopped())

    def test_question_then_answer(self):
        r = self.anon.post("/api/firm/chief/ask", headers=self.h(), json={"text": "Which first?", "options": ["a", "b"]})
        self.assertEqual(r.status_code, 201, r.get_json())
        qid = r.get_json()["question"]["id"]
        g = self.admin.get("/api/firm/chief").get_json()
        self.assertEqual([q["id"] for q in g["questions"]], [qid])
        a = self.admin.post("/api/firm/chief/questions/%d/answer" % qid, json={"answer": "b"})
        self.assertEqual(a.status_code, 200, a.get_json())
        self.assertIn("chief.answer", [e["kind"] for e in events.since(0)])

    def test_message_and_book_proposals(self):
        r = self.admin.post("/api/firm/chief/message", json={"text": "Please check the queue"})
        self.assertEqual(r.status_code, 202, r.get_json())
        ev = [e for e in events.since(0) if e["kind"] == "chief.message"]
        self.assertEqual(ev[0]["payload"]["text"], "Please check the queue")
        r = self.anon.post("/api/firm/chief/book", headers=self.h(),
                           json={"kind": "decision", "payload": {"topic": "Release day", "text": "Fridays only",
                                                                 "key": "chief:release-day", "state": "info"}})
        self.assertEqual(r.status_code, 202, r.get_json())
        self.assertTrue(r.get_json()["proposal"]["proposed_by"].startswith("chief:"))
        bad = self.anon.post("/api/firm/chief/book", headers=self.h(), json={"kind": "request_status", "payload": {}})
        self.assertEqual(bad.status_code, 400)

    def test_knowledge_reads(self):
        from firm import knowledge as kn
        kn.save(kind="memory", name="deploy-rule", description="deploy on weekdays", body="Never on Fridays.", by="t")
        r = self.anon.get("/api/firm/chief/knowledge/search?q=fridays", headers=self.h())
        self.assertEqual(r.status_code, 200, r.get_json())
        path = r.get_json()["results"][0]["path"]
        d = self.anon.get("/api/firm/chief/knowledge/doc?path=" + path, headers=self.h())
        self.assertIn("Never on Fridays.", d.get_json()["content"])
        self.assertEqual(self.anon.put("/api/firm/knowledge/doc", headers=self.h(), json={}).status_code, 401)

    def test_switch_off_is_404(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_CHIEF": "off"}):
            self.assertEqual(self.act("task", self.task_payload()).status_code, 404)
            self.assertEqual(self.admin.get("/api/firm/chief").status_code, 404)
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            self.assertEqual(self.anon.get("/api/firm/chief/status", headers=self.h()).status_code, 404)

    # ---- system project, company view
    def test_system_project_is_hidden_and_the_card_is_filled(self):
        chief.Engine().ensure_project(provider="demo")
        ids = [p["id"] for p in self.admin.get("/api/projects").get_json()["projects"]]
        self.assertNotIn(chief.PROJECT, ids)
        self.assertIn(self.pid, ids)
        ids = [p["id"] for p in self.anon.get("/api/projects", headers=self.h()).get_json()["projects"]]
        self.assertNotIn(chief.PROJECT, ids)
        card = self.admin.get("/api/firm").get_json()["chief"]
        self.assertEqual(card["state"], "asleep")
        self.assertEqual(card["mode"], "observe")
        self.assertEqual(card["model"], engine.get_project(chief.PROJECT)["model"] or None)

    def test_first_wake_has_no_web_app_preamble(self):
        eng = chief.Engine()
        tid = eng.start("[wake 1] seed text")
        row = db.query_one("SELECT id FROM tasks WHERE thread_id=?", (tid,))
        import json
        with open(os.path.join(engine.TASK_QUEUE, "%d.json" % row["id"])) as f:
            d = json.load(f)
        self.assertTrue(d["text"].startswith("[wake 1]"), d["text"][:80])
        self.assertNotIn("0.0.0.0:8080", d["text"])

    # ---- entry C4: the handover route and lesson proposals (docs/chief-events.md)
    def _knowledge(self):
        from firm import knowledge as kn
        root, vault = os.path.join(self.t, "knowledge"), os.path.join(self.t, "vault")
        os.makedirs(vault)
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_KNOWLEDGE": "", "AIWERKSTATT_KNOWLEDGE_DIR": "",
                                         "AIWERKSTATT_MEMORY_DIR": "", "AIWERKSTATT_KNOWLEDGE_ROOT": root,
                                         "AIWERKSTATT_VAULT_DIR": vault})
        p.start()
        self.addCleanup(p.stop)
        kn._last_sync.clear()
        kn._adopt_tried.clear()
        return kn

    def handover(self, tok=None, **body):
        body = body or {"state": "Builds green.", "open": "One question.", "next": "Release first."}
        return self.anon.post("/api/firm/chief/handover", headers=self.h(tok), json=body)

    def test_the_chief_writes_its_handover_only_through_its_route(self):
        kn = self._knowledge()
        r = self.handover()
        self.assertEqual(r.status_code, 201, r.get_json())
        path = r.get_json()["handover"]["path"]
        self.assertRegex(path, r"^handover/\d{4}-\d{2}-\d{2}\.md$", "the name comes from the server, not the caller")
        self.assertIn("## Next steps\nRelease first.", kn.get(path)["content"])
        self.assertEqual(self.handover(path="../../etc/x", state="a", open="b", next="c").status_code, 201)
        self.assertEqual([d["path"] for d in kn.list_docs("handover")["docs"]], [path], "an extra field changes nothing")

    def test_the_handover_route_refuses_people_and_other_tokens_and_bad_bodies(self):
        self._knowledge()
        for c, h in ((self.admin, {}), (self.member, {})):
            r = c.post("/api/firm/chief/handover", headers=h, json={"state": "a", "open": "b", "next": "c"})
            self.assertIn(r.status_code, (401, 403))
        self.assertIn(self.handover(self.coord).status_code, (401, 403))
        self.assertEqual(self.handover(state="a", open="", next="c").status_code, 400)
        self.assertEqual(self.anon.post("/api/firm/chief/handover", headers=self.h(), json=[1]).status_code, 400)

    def test_the_handover_route_follows_mode_kill_switch_and_store(self):
        self._knowledge()
        chief.set_mode("off", "ct-admin")
        self.assertEqual(self.handover().status_code, 403)
        chief.set_mode("observer", "ct-admin")
        register.set_off(chief.JOB, True, actor="test")
        self.addCleanup(register.set_off, chief.JOB, False, "test")
        self.assertEqual(self.handover().status_code, 503)
        register.set_off(chief.JOB, False, actor="test")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_KNOWLEDGE": "off"}):
            self.assertEqual(self.handover().status_code, 403)

    def test_a_lesson_is_a_proposal_until_an_admin_approves(self):
        kn = self._knowledge()
        lesson = {"name": "Read the log first", "rule": "Read the failure before a retry.",
                  "why": "Blind retries burn the budget.", "how": "Open the log, then follow up."}
        r = self.anon.post("/api/firm/chief/propose", headers=self.h(), json={"action": "lesson", "payload": lesson})
        self.assertEqual(r.status_code, 202, r.get_json())
        pid = r.get_json()["proposal"]["id"]
        self.assertEqual(kn.list_docs("lesson")["docs"], [])
        self.assertEqual(self.act("lesson", lesson).status_code, 400, "no direct act, in no mode")
        chief.set_mode("leading", "ct-admin")
        self.assertEqual(self.act("lesson", lesson).status_code, 400)
        self.assertEqual(self.member.post("/api/firm/chief/proposals/%d/decide" % pid, json={"approve": True}).status_code, 403)
        d = self.admin.post("/api/firm/chief/proposals/%d/decide" % pid, json={"approve": True})
        self.assertEqual(d.status_code, 200, d.get_json())
        self.assertEqual(d.get_json()["proposal"]["state"], "done")
        (doc,) = kn.list_docs("lesson")["docs"]
        self.assertIn("**Rule:** Read the failure before a retry.", kn.get(doc["path"])["content"])
        bad = self.anon.post("/api/firm/chief/propose", headers=self.h(), json={"action": "lesson", "payload": {"name": "x"}})
        self.assertEqual(bad.status_code, 400)


# ---------------------------------------------------------------- the token reaches the run as a file only

class FakeContainer:
    def __init__(self, log):
        self.log = log

    def put_archive(self, path, data):
        self.log.append(("put_archive", path, data))
        return True

    def start(self):
        self.log.append(("start",))

    def remove(self, force=False):
        self.log.append(("remove",))


class FakeClient:
    def __init__(self, nets=("aiwerkstatt-chief",)):
        self.log, self.nets = [], nets
        outer = self

        class Containers:
            def create(self, image, **kw):
                outer.log.append(("create", kw))
                return FakeContainer(outer.log)

            def run(self, *a, **kw):   # pragma: no cover - a Chief run never uses run()
                raise AssertionError("a Chief run must be created, filled and then started")

        class Networks:
            def get(self, name):
                if name not in outer.nets:
                    raise LookupError(name)
                return name

        self.containers, self.networks = Containers(), Networks()


class TokenFile(FreshStore):
    @classmethod
    def setUpClass(cls):
        global orch, appstore
        try:
            import orchestrator as orch
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover
            raise unittest.SkipTest("web dependencies not installed: %s" % e)

    def launch(self, client):
        o = orch.Orchestrator.__new__(orch.Orchestrator)
        o._client = client
        env = dict(orch.chief_env(), WK_SLUG=chief.PROJECT)
        o._launch_chief("aiwerkstatt-run-_chief-7-1", env, {"environment": env, "volumes": {}})
        return env

    def test_archive_holds_a_0600_file_for_the_runner_user(self):
        data = orch.chief_token_archive("abc")
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            d, f = tar.getmember(".aiw"), tar.getmember(".aiw/token")
            self.assertTrue(d.isdir())
            self.assertEqual(d.mode, 0o700)
            self.assertEqual(f.mode, 0o600)
            self.assertEqual((f.uid, f.gid), (int(orch.APP_UID), int(orch.APP_UID)))
            self.assertEqual(tar.extractfile(f).read(), b"abc\n")

    def test_launch_uploads_the_token_before_start_and_never_in_env(self):
        client = FakeClient()
        env = self.launch(client)
        kinds = [x[0] for x in client.log]
        self.assertEqual(kinds, ["create", "put_archive", "start"], "file first, then start")
        create = client.log[0][1]
        self.assertEqual(create["network"], "aiwerkstatt-chief")
        self.assertNotIn("network_mode", create)
        _, path, data = client.log[1]
        self.assertEqual(path, orch.CHIEF_HOME)
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            token = tar.extractfile(".aiw/token").read().decode().strip()
        found = appstore.api_token_lookup(token)
        self.assertEqual((found["name"], found["profile"]), (chief.TOKEN_NAME, "chief"))
        self.assertNotIn(token, repr(env))
        self.assertNotIn(token, repr(create))
        self.assertEqual(env["AIW_TOKEN_FILE"], orch.CHIEF_TOKEN_FILE)
        self.assertNotIn("Write", env["WK_ALLOWED"].split(","))
        self.assertNotIn("Edit", env["WK_ALLOWED"].split(","))
        self.assertIn("Bash(aiw *)", env["WK_ALLOWED"])

    def test_every_run_rotates_the_token(self):
        c1, c2 = FakeClient(), FakeClient()
        self.launch(c1)
        self.launch(c2)
        t = []
        for c in (c1, c2):
            with tarfile.open(fileobj=io.BytesIO(c.log[1][2])) as tar:
                t.append(tar.extractfile(".aiw/token").read().decode().strip())
        self.assertNotEqual(t[0], t[1])
        self.assertIsNone(appstore.api_token_lookup(t[0]), "the old token no longer works")

    def test_without_the_chief_network_the_run_uses_the_bridge(self):
        client = FakeClient(nets=())
        self.launch(client)
        self.assertEqual(client.log[0][1]["network"], "bridge")

    def test_kill_switch_holds_a_chief_order(self):
        o = orch.Orchestrator.__new__(orch.Orchestrator)
        o._running, o._lock = {}, __import__("threading").Lock()
        requeued = []
        o._requeue = requeued.append
        o._launch = lambda d: self.fail("no Chief run while the kill switch is set")
        register.set_off(chief.JOB, True, actor="test")
        self.addCleanup(register.set_off, chief.JOB, False, "test")
        d = {"id": 1, "slug": chief.PROJECT, "thread_id": 7, "kind": "followup", "text": "[wake 3]"}
        self.assertEqual(o._handle(d), "requeued_pool")
        self.assertEqual(requeued, [d])


if __name__ == "__main__":
    unittest.main()
