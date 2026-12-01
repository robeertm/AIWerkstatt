"""Decision register and request book (D1): states, transitions, acceptance proof, proposals, deadline
watch, roles, switch off.

Run: cd backend && python3 -m unittest tests.test_decisions_requests

Every test points the company core at its own throw-away database (firm.store.set_path).
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AIWERKSTATT_DATA", tempfile.mkdtemp(prefix="aiw-book-data-"))
os.environ.setdefault("AIWERKSTATT_WORKSPACES", tempfile.mkdtemp(prefix="aiw-book-ws-"))
sys.path.insert(0, BACKEND)

from firm import audit, book, events, register, store, switches, worker  # noqa: E402

ON = {"AIWERKSTATT_FIRM": "on"}
CLEAR = {k: "" for k in ("AIWERKSTATT_FIRM", "AIWERKSTATT_FIRM_EVENTS", "AIWERKSTATT_FIRM_REGISTER",
                         "AIWERKSTATT_FIRM_AUDIT", "AIWERKSTATT_FIRM_BOOK", "AIWERKSTATT_FIRM_BOOK_REMIND_H")}
H = 3600


class Fresh(unittest.TestCase):
    env = ON

    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="aiw-book-")
        self.addCleanup(shutil.rmtree, self.t, True)
        self.path = os.path.join(self.t, "engine.db")
        store.set_path(self.path)
        self.addCleanup(store.set_path, None)
        p = mock.patch.dict(os.environ, dict(CLEAR, **self.env))
        p.start()
        self.addCleanup(p.stop)

    def req(self, quote="Please add a dark mode", project="demo", **kw):
        return book.create_request(dict(quote=quote, project=project, **kw), "admin")

    def state(self, rid, state, **kw):
        return book.set_request_state(rid, dict(state=state, **kw), "admin")

    def to_published(self, rid):
        self.state(rid, "in_progress")
        return self.state(rid, "published")


# ---------------------------------------------------------------- decisions

class Decisions(Fresh):
    def d(self, **kw):
        base = dict(topic="releases", key="demo#1", state="approved", text="Ship on Fridays")
        base.update(kw)
        return base

    def test_create_and_read(self):
        dec, created = book.set_decision(self.d(source="task:7"), "admin")
        self.assertTrue(created)
        self.assertEqual((dec["key"], dec["state"], dec["revision"], dec["author"], dec["source"]),
                         ("demo#1", "approved", 1, "admin", "task:7"))
        self.assertEqual(book.get_decision(dec["id"])["text"], "Ship on Fridays")
        self.assertEqual(dec["next"], ["running", "done", "declined", "info"])

    def test_same_key_replaces_and_counts_revisions(self):
        a, _ = book.set_decision(self.d(), "admin")
        b, created = book.set_decision(self.d(text="Ship on Mondays", state="running"), "admin")
        self.assertFalse(created)
        self.assertEqual((b["id"], b["revision"], b["state"], b["text"]), (a["id"], 2, "running", "Ship on Mondays"))
        self.assertEqual(book.list_decisions()["total"], 1)

    def test_transitions(self):
        book.set_decision(self.d(state="done"), "admin")
        with self.assertRaises(book.Conflict):
            book.set_decision(self.d(state="running"), "admin")        # done is closed except info
        book.set_decision(self.d(state="info"), "admin")
        book.set_decision(self.d(state="declined"), "admin")
        with self.assertRaises(book.Conflict):
            book.set_decision(self.d(state="done"), "admin")           # declined -> done is not a step
        self.assertEqual(book.get_decision(1)["state"], "declined")

    def test_validation(self):
        for bad in (dict(topic=""), dict(key="has space"), dict(key=""), dict(state="finished"), dict(text=" "),
                    dict(text="x" * 4001), dict(topic=5), dict(source="bad|source")):
            with self.assertRaises(book.Invalid, msg=bad):
                book.set_decision(self.d(**bad), "admin")
        with self.assertRaises(book.Invalid):
            book.set_decision("not an object", "admin")
        self.assertEqual(book.list_decisions()["total"], 0)

    def test_filter_and_search(self):
        book.set_decision(self.d(), "admin")
        book.set_decision(self.d(key="demo#2", topic="plans", state="info", text="Budget is 100% of the week"), "admin")
        book.set_decision(self.d(key="demo#3", topic="plans", state="done", text="Under_score only"), "admin")
        self.assertEqual({x["key"] for x in book.list_decisions(state="info")["decisions"]}, {"demo#2"})
        self.assertEqual({x["key"] for x in book.list_decisions(topic="plans")["decisions"]}, {"demo#2", "demo#3"})
        self.assertEqual({x["key"] for x in book.list_decisions(q="100%")["decisions"]}, {"demo#2"})
        self.assertEqual(book.list_decisions(q="%")["total"], 1, "a percent sign is searched, not a wildcard")
        self.assertEqual({x["key"] for x in book.list_decisions(q="under_score")["decisions"]}, {"demo#3"})
        self.assertEqual(book.list_decisions(q="demo#1")["total"], 1)
        self.assertEqual(book.list_decisions()["topics"], ["plans", "releases"])
        self.assertEqual(len(book.list_decisions(limit=2)["decisions"]), 2)
        with self.assertRaises(book.Invalid):
            book.list_decisions(state="bogus")
        with self.assertRaises(book.NotFound):
            book.get_decision(99)

    def test_audit_and_event(self):
        book.set_decision(self.d(), "admin")
        self.assertEqual([r["action"] for r in audit.recent()], ["book.decision.set"])
        self.assertEqual([e["kind"] for e in events.since(0)], ["book.decision.set"])
        self.assertTrue(audit.verify()["ok"])


# ---------------------------------------------------------------- requests

class Requests(Fresh):
    def test_create(self):
        r = self.req(refs={"tasks": [3, 3, 4], "plans": ["plan-a"]})
        self.assertEqual((r["state"], r["project"], r["open"], r["author"]), ("open", "demo", True, "admin"))
        self.assertEqual(r["refs"], {"tasks": [3, 4], "plans": ["plan-a"]})
        self.assertEqual(r["next"], ["planned", "in_progress", "waiting_for_human", "dropped"])
        self.assertNotIn("last_reminded", r)

    def test_validation(self):
        for bad in (dict(quote=""), dict(quote="x" * 2001), dict(project="bad name"), dict(quote=None),
                    dict(refs={"tasks": ["a"]}), dict(refs={"tasks": [True]}), dict(refs="x"),
                    dict(refs={"plans": ["no way"]}), dict(refs={"tasks": list(range(1, 60))})):
            kw = dict(quote="ok", project="demo")
            kw.update(bad)
            with self.assertRaises(book.Invalid, msg=bad):
                book.create_request(kw, "admin")

    def test_full_life(self):
        r = self.req()
        rid = r["id"]
        self.assertEqual(self.state(rid, "planned", refs={"plans": ["p1"]})["refs"]["plans"], ["p1"])
        self.state(rid, "in_progress", refs={"tasks": [11]})
        pub = self.state(rid, "published", release="1.2.3")
        self.assertEqual((pub["release"], bool(pub["published_at"])), ("1.2.3", True))
        done = self.state(rid, "accepted", proof="released 1.2.3, checked the page")
        self.assertEqual((done["state"], done["accepted_by"], done["open"]),
                         ("accepted", "admin", False))
        self.assertEqual(done["acceptance_proof"], "released 1.2.3, checked the page")
        self.assertEqual(done["refs"], {"tasks": [11], "plans": ["p1"]})
        self.assertEqual(done["next"], [])

    def test_accept_without_proof_is_409(self):
        rid = self.req()["id"]
        self.to_published(rid)
        for proof in ("", "   ", None):
            with self.assertRaises(book.Conflict, msg=repr(proof)):
                self.state(rid, "accepted", proof=proof)
        self.assertEqual(book.get_request(rid)["state"], "published")
        self.assertEqual(book.get_request(rid)["acceptance_proof"], "")

    def test_accept_before_publish_is_409(self):
        rid = self.req()["id"]
        for s in ("open", "planned", "in_progress"):
            if s != "open":
                self.state(rid, s)
            with self.assertRaises(book.Conflict, msg=s):
                self.state(rid, "accepted", proof="looks good to me")
        with self.assertRaises(book.Conflict):
            self.state(self.req()["id"], "published")        # open -> published is no step either

    def test_accepted_is_final(self):
        rid = self.req()["id"]
        self.to_published(rid)
        self.state(rid, "accepted", proof="proof")
        for s in ("open", "in_progress", "dropped", "accepted"):
            with self.assertRaises(book.Conflict, msg=s):
                self.state(rid, s, proof="again")

    def test_other_invalid_steps(self):
        rid = self.req()["id"]
        with self.assertRaises(book.Conflict):
            self.state(rid, "published")
        self.state(rid, "dropped", proof="not needed any more")
        self.assertEqual(book.get_request(rid)["note"], "not needed any more")
        with self.assertRaises(book.Conflict):
            self.state(rid, "planned")
        self.state(rid, "open")                           # reopening is allowed
        with self.assertRaises(book.Invalid):
            self.state(rid, "bogus")
        with self.assertRaises(book.NotFound):
            self.state(999, "planned")

    def test_same_state_adds_links(self):
        rid = self.req()["id"]
        self.state(rid, "planned")
        before = book.get_request(rid)["state_since"]
        r = self.state(rid, "planned", refs={"tasks": [5]})
        self.assertEqual((r["refs"]["tasks"], r["state_since"]), ([5], before))

    def test_waiting_for_human(self):
        rid = self.req()["id"]
        with self.assertRaises(book.Invalid):
            self.state(rid, "waiting_for_human")
        r = self.state(rid, "waiting_for_human", waiting_for="needs a decision on pricing")
        self.assertEqual(r["waiting_for"], "needs a decision on pricing")
        self.assertEqual(self.state(rid, "in_progress")["waiting_for"], "", "cleared when it moves on")

    def test_reopen_after_published_keeps_no_acceptance(self):
        rid = self.req()["id"]
        self.to_published(rid)
        r = self.state(rid, "in_progress")
        self.assertEqual((r["state"], r["accepted_at"]), ("in_progress", None))

    def test_list_filter_search(self):
        a = self.req("Add dark mode", project="alpha")["id"]
        b = self.req("Faster login 100%", project="beta")["id"]
        self.state(b, "planned")
        self.to_published(self.req("Export to CSV", project="alpha")["id"])
        self.assertEqual(book.list_requests()["total"], 3)
        self.assertEqual({x["id"] for x in book.list_requests(project="alpha")["requests"]}, {a, 3})
        self.assertEqual([x["id"] for x in book.list_requests(state="planned")["requests"]], [b])
        self.assertEqual([x["id"] for x in book.list_requests(q="login")["requests"]], [b])
        self.assertEqual([x["id"] for x in book.list_requests(q="100%")["requests"]], [b])
        self.assertEqual([x["id"] for x in book.list_requests(q="R-%d" % a)["requests"]], [a])
        self.assertEqual(book.list_requests(only_open=True)["total"], 3)
        self.state(a, "dropped")
        self.assertEqual(book.list_requests(only_open=True)["total"], 2)
        c = book.list_requests()
        self.assertEqual((c["counts"]["planned"], c["counts"]["dropped"], c["projects"]), (1, 1, ["alpha", "beta"]))
        with self.assertRaises(book.Invalid):
            book.list_requests(state="bogus")
        with self.assertRaises(book.NotFound):
            book.get_request(999)

    def test_audit_chain_stays_intact(self):
        rid = self.req()["id"]
        self.to_published(rid)
        self.state(rid, "accepted", proof="p")
        self.assertEqual([r["action"] for r in audit.recent()][0], "book.request.state")
        self.assertEqual(len(audit.recent()), 4)
        self.assertTrue(audit.verify()["ok"])

    def test_cross_process_tables_are_idempotent(self):
        self.req()
        store.close()
        store.conn()
        store.close()
        self.assertEqual(book.list_requests()["total"], 1)


# ---------------------------------------------------------------- proposals

class Proposals(Fresh):
    def test_propose_does_nothing_until_approved(self):
        p = book.propose("request", {"quote": "Add export", "project": "demo"}, "coordinator:oberboss")
        self.assertEqual((p["state"], p["kind"], p["proposed_by"]), ("pending", "request", "coordinator:oberboss"))
        self.assertEqual(book.list_requests()["total"], 0)
        out = book.decide_proposal(p["id"], True, "admin")
        self.assertEqual((out["state"], out["decided_by"]), ("applied", "admin"))
        self.assertEqual(out["result"], "request R-1")
        r = book.get_request(1)
        self.assertEqual((r["author"], r["source"]), ("admin", "proposal:P-%d" % p["id"]))

    def test_reject(self):
        p = book.propose("decision", dict(topic="t", key="k#1", state="info", text="x"), "coordinator:c")
        out = book.decide_proposal(p["id"], False, "admin")
        self.assertEqual(out["state"], "rejected")
        self.assertEqual(book.list_decisions()["total"], 0)

    def test_decide_twice_is_409(self):
        p = book.propose("request", {"quote": "q"}, "coordinator:c")
        book.decide_proposal(p["id"], False, "admin")
        with self.assertRaises(book.Conflict):
            book.decide_proposal(p["id"], True, "admin")
        with self.assertRaises(book.NotFound):
            book.decide_proposal(99, True, "admin")

    def test_status_proposal_cannot_skip_the_proof_rule(self):
        rid = self.req()["id"]
        self.to_published(rid)
        p = book.propose("request_status", {"id": rid, "state": "accepted"}, "coordinator:c")
        with self.assertRaises(book.Conflict):
            book.decide_proposal(p["id"], True, "admin")
        self.assertEqual(book.list_proposals()[0]["state"], "pending", "stays pending, nothing applied")
        self.assertEqual(book.get_request(rid)["state"], "published")
        p2 = book.propose("request_status", {"id": rid, "state": "accepted", "proof": "seen live"}, "coordinator:c")
        book.decide_proposal(p2["id"], True, "admin")
        self.assertEqual(book.get_request(rid)["acceptance_proof"], "seen live")

    def test_validation_at_proposal_time(self):
        for kind, payload in (("bogus", {}), ("request", {"quote": ""}), ("decision", {"topic": "t"}),
                              ("request_status", {"state": "planned"}), ("request_status", {"id": 1, "state": "x"}),
                              ("request", "text")):
            with self.assertRaises(book.Invalid, msg=(kind, payload)):
                book.propose(kind, payload, "coordinator:c")
        self.assertEqual(book.list_proposals(None), [])

    def test_pending_cap(self):
        with mock.patch.object(book, "PROPOSAL_PENDING_MAX", 2):
            book.propose("request", {"quote": "a"}, "coordinator:c")
            book.propose("request", {"quote": "b"}, "coordinator:c")
            with self.assertRaises(book.Conflict):
                book.propose("request", {"quote": "c"}, "coordinator:c")

    def test_list_states(self):
        p = book.propose("request", {"quote": "a"}, "coordinator:c")
        self.assertEqual(len(book.list_proposals("pending")), 1)
        book.decide_proposal(p["id"], False, "admin")
        self.assertEqual(book.list_proposals("pending"), [])
        self.assertEqual(len(book.list_proposals("rejected")), 1)
        with self.assertRaises(book.Invalid):
            book.list_proposals("bogus")


# ---------------------------------------------------------------- deadline watch

class Deadlines(Fresh):
    def age(self, rid, hours, col="state_since"):
        c = sqlite3.connect(self.path, isolation_level=None)
        try:
            c.execute("UPDATE requests SET %s=? WHERE id=?" % col, (store.iso(time.time() - hours * H), rid))
        finally:
            c.close()

    def deadline_events(self):
        return [e for e in events.since(0, 500) if e["kind"] == "book.deadlines"]

    def test_nothing_overdue(self):
        self.req()
        self.assertEqual(book.check_deadlines(), "nothing overdue")
        self.assertEqual(self.deadline_events(), [])

    def test_one_bundled_event_for_many_requests(self):
        ids = [self.req("Request %d" % i)["id"] for i in range(5)]
        for rid in ids:
            self.age(rid, 30)
        self.state(ids[0], "waiting_for_human", waiting_for="needs an answer")
        self.age(ids[0], 30)
        book.check_deadlines()
        ev = self.deadline_events()
        self.assertEqual(len(ev), 1, "five overdue requests, ONE event")
        self.assertEqual(ev[0]["payload"]["count"], 5)
        self.assertEqual({i["reason"] for i in ev[0]["payload"]["items"]}, {"unanswered", "waiting_for_human"})

    def test_no_repeat_inside_the_pause_and_again_after(self):
        rid = self.req()["id"]
        self.age(rid, 30)
        t = time.time()
        book.check_deadlines(t)
        for step in (1, 5, 23):
            book.check_deadlines(t + step * H)
        self.assertEqual(len(self.deadline_events()), 1, "no steady stream")
        book.check_deadlines(t + 25 * H)
        self.assertEqual(len(self.deadline_events()), 2, "mentioned again after the pause")

    def test_state_change_starts_a_new_clock(self):
        rid = self.req()["id"]
        self.age(rid, 30)
        book.check_deadlines()
        self.state(rid, "planned")
        self.age(rid, 1)
        book.check_deadlines(time.time() + 40 * H)       # planned for 41 h is not overdue (stalled after a week)
        self.assertEqual(len(self.deadline_events()), 1)
        self.age(rid, 24 * 8)
        book.check_deadlines()
        self.assertEqual(self.deadline_events()[-1]["payload"]["items"][0]["reason"], "stalled")

    def test_published_waits_for_acceptance(self):
        rid = self.req()["id"]
        self.to_published(rid)
        self.age(rid, 71)
        self.assertEqual(book.check_deadlines(), "nothing overdue")
        self.age(rid, 73)
        book.check_deadlines()
        self.assertEqual(self.deadline_events()[0]["payload"]["items"][0]["reason"], "awaiting_acceptance")

    def test_closed_requests_are_never_mentioned(self):
        a = self.req()["id"]
        self.state(a, "dropped")
        b = self.req()["id"]
        self.to_published(b)
        self.state(b, "accepted", proof="p")
        for rid in (a, b):
            self.age(rid, 500)
        self.assertEqual(book.check_deadlines(), "nothing overdue")

    def test_bundle_is_capped(self):
        with mock.patch.object(book, "BUNDLE_MAX", 3):
            for i in range(5):
                self.age(self.req("r%d" % i)["id"], 30)
            book.check_deadlines()
        p = self.deadline_events()[0]["payload"]
        self.assertEqual((p["count"], len(p["items"]), p["more"]), (5, 3, 2))

    def test_event_bus_off_does_not_swallow_reminders(self):
        rid = self.req()["id"]
        self.age(rid, 30)
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_EVENTS": "off"}):
            self.assertIn("no event sent", book.check_deadlines())
        book.check_deadlines()
        self.assertEqual(len(self.deadline_events()), 1)

    def test_remind_hours_setting(self):
        rid = self.req()["id"]
        self.age(rid, 30)
        t = time.time()
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_BOOK_REMIND_H": "2"}):
            book.check_deadlines(t)
            book.check_deadlines(t + 1 * H)
            book.check_deadlines(t + 3 * H)
        self.assertEqual(len(self.deadline_events()), 2)

    def test_worker_runs_the_job(self):
        rid = self.req()["id"]
        self.age(rid, 30)
        w = worker.Worker()
        self.assertEqual(w.tick()["firm-book-deadlines"], "ok")
        e = {x["name"]: x for x in register.entries()}["firm-book-deadlines"]
        self.assertEqual((e["switch"], e["state"]), ("book", "ok"))
        self.assertIn("1 overdue", e["detail"])
        self.assertEqual(len(self.deadline_events()), 1)

    def test_worker_area_switch_off(self):
        rid = self.req()["id"]
        self.age(rid, 30)
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_BOOK": "off"}):
            self.assertEqual(worker.Worker().tick()["firm-book-deadlines"], "off")
            self.assertEqual(book.check_deadlines(), "off")
        self.assertEqual(self.deadline_events(), [])


# ---------------------------------------------------------------- switch off

class SwitchOff(Fresh):
    env = {}

    def test_everything_refuses_and_nothing_is_created(self):
        with self.assertRaises(book.Conflict):
            book.create_request({"quote": "x"}, "admin")
        with self.assertRaises(book.Conflict):
            book.set_decision({"topic": "t", "key": "k", "text": "x"}, "admin")
        with self.assertRaises(book.Conflict):
            book.propose("request", {"quote": "x"}, "coordinator:c")
        self.assertEqual(book.check_deadlines(), "off")
        self.assertFalse(os.path.exists(self.path), "switched off: the database is never opened")

    def test_master_off_beats_area_on(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_BOOK": "on"}):
            self.assertFalse(book.enabled())
        self.assertFalse(switches.enabled("book"))


# ---------------------------------------------------------------- API

class Api(Fresh):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.admin = wk.app.test_client()
        with cls.admin.session_transaction() as s:
            s["user"] = [u for u in appstore.list_users() if u["role"] == "admin"][0]["name"]
        if not appstore.get_user("book-member"):
            appstore.add_user("book-member", "482916", role="member")
        cls.member = wk.app.test_client()
        with cls.member.session_transaction() as s:
            s["user"] = "book-member"
        cls.anon = wk.app.test_client()
        names = {t["name"] for t in appstore.api_token_list()}
        for name in ("book-coord", "book-restricted"):
            if name in names:
                appstore.api_token_delete(name)
        cls.coord = appstore.api_token_create("book-coord", "coordinator")
        cls.restricted = appstore.api_token_create("book-restricted")

    def bearer(self, tok):
        return {"Authorization": "Bearer " + tok}

    READ = ("/api/firm/decisions", "/api/firm/decisions/1", "/api/firm/requests", "/api/firm/requests/1",
            "/api/firm/proposals")
    WRITE = (("/api/firm/decisions", {"topic": "t", "key": "k#1", "text": "x"}),
             ("/api/firm/requests", {"quote": "x"}),
             ("/api/firm/requests/1/status", {"state": "planned"}),
             ("/api/firm/proposals/1/decide", {"approve": False}))

    def test_switch_off_is_404_for_everyone_and_creates_nothing(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            for url in self.READ:
                for c, h in ((self.admin, {}), (self.member, {}), (self.anon, {}), (self.anon, self.bearer(self.coord))):
                    self.assertEqual(c.get(url, headers=h).status_code, 404, url)
            for url, body in self.WRITE + (("/api/firm/proposals", {"kind": "request", "payload": {"quote": "x"}}),):
                for c, h in ((self.admin, {}), (self.anon, self.bearer(self.coord))):
                    self.assertEqual(c.post(url, json=body, headers=h).status_code, 404, url)
        self.assertFalse(os.path.exists(self.path))

    def test_area_switch_off_is_404_only_here(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_BOOK": "off"}):
            self.assertEqual(self.admin.get("/api/firm/requests").status_code, 404)
            self.assertEqual(self.admin.get("/api/firm/register").status_code, 200)

    def test_roles_read(self):
        for url in self.READ:
            self.assertEqual(self.anon.get(url).status_code, 401, url)
            self.assertEqual(self.member.get(url).status_code, 403, url)
            self.assertEqual(self.anon.get(url, headers=self.bearer(self.restricted)).status_code, 401, url)
        self.assertEqual(self.admin.get("/api/firm/requests").status_code, 200)
        self.assertEqual(self.anon.get("/api/firm/requests", headers=self.bearer(self.coord)).status_code, 200)
        self.assertEqual(self.anon.get("/api/firm/decisions", headers=self.bearer(self.coord)).status_code, 200)
        self.assertEqual(self.anon.get("/api/firm/proposals", headers=self.bearer(self.coord)).status_code, 200)

    def test_roles_write(self):
        for url, body in self.WRITE:
            self.assertEqual(self.anon.post(url, json=body).status_code, 401, url)
            self.assertEqual(self.member.post(url, json=body).status_code, 403, url)
            self.assertEqual(self.anon.post(url, json=body, headers=self.bearer(self.restricted)).status_code, 401, url)
            # a coordinator token has no write route here: it is no user at all (401), nothing is stored
            self.assertEqual(self.anon.post(url, json=body, headers=self.bearer(self.coord)).status_code, 401, url)
        self.assertEqual(book.list_requests()["total"], 0)
        self.assertEqual(book.list_decisions()["total"], 0)

    def test_admin_decisions(self):
        r = self.admin.post("/api/firm/decisions", json={"topic": "plans", "key": "demo#9", "state": "approved",
                                                         "text": "Go"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["decision"]["author"], self.admin_name())
        r = self.admin.post("/api/firm/decisions", json={"topic": "plans", "key": "demo#9", "state": "done", "text": "Went"})
        self.assertEqual((r.status_code, r.get_json()["created"]), (200, False))
        r = self.admin.post("/api/firm/decisions", json={"topic": "plans", "key": "demo#9", "state": "running", "text": "x"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.admin.post("/api/firm/decisions", json={"topic": "plans"}).status_code, 400)
        self.assertEqual(self.admin.post("/api/firm/decisions", data="nope",
                                         headers={"Content-Type": "application/json"}).status_code, 400)
        self.assertEqual(self.admin.get("/api/firm/decisions?q=went").get_json()["total"], 1)
        self.assertEqual(self.admin.get("/api/firm/decisions/1").get_json()["decision"]["key"], "demo#9")
        self.assertEqual(self.admin.get("/api/firm/decisions/77").status_code, 404)
        self.assertEqual(self.admin.get("/api/firm/decisions?limit=x").status_code, 400)
        self.assertEqual(self.admin.get("/api/firm/decisions?state=bogus").status_code, 400)

    def admin_name(self):
        return book.author_slug([u for u in appstore.list_users() if u["role"] == "admin"][0]["name"])

    def test_admin_requests_and_the_409_rule(self):
        r = self.admin.post("/api/firm/requests", json={"quote": "Add export", "project": "demo"})
        self.assertEqual(r.status_code, 201)
        rid = r.get_json()["request"]["id"]
        url = "/api/firm/requests/%d/status" % rid
        self.assertEqual(self.admin.post(url, json={"state": "in_progress"}).status_code, 200)
        self.assertEqual(self.admin.post(url, json={"state": "accepted", "proof": "x"}).status_code, 409,
                         "not published yet")
        self.assertEqual(self.admin.post(url, json={"state": "published"}).status_code, 200)
        r = self.admin.post(url, json={"state": "accepted"})
        self.assertEqual((r.status_code, "proof" in r.get_json()["error"]), (409, True))
        self.assertEqual(self.admin.post(url, json={"state": "accepted", "proof": "  "}).status_code, 409)
        self.assertEqual(self.admin.get("/api/firm/requests/%d" % rid).get_json()["request"]["state"], "published")
        r = self.admin.post(url, json={"state": "accepted", "acceptance_proof": "published and looked at"})
        self.assertEqual((r.status_code, r.get_json()["request"]["state"]), (200, "accepted"))
        self.assertEqual(self.admin.post(url, json={"state": "open"}).status_code, 409)
        self.assertEqual(self.admin.post(url, json={"state": "bogus"}).status_code, 400)
        self.assertEqual(self.admin.post("/api/firm/requests/99/status", json={"state": "planned"}).status_code, 404)
        self.assertEqual(self.admin.post("/api/firm/requests", json={"quote": ""}).status_code, 400)
        self.assertEqual(self.admin.get("/api/firm/requests?state=accepted").get_json()["total"], 1)
        self.assertEqual(self.admin.get("/api/firm/requests?open=1").get_json()["total"], 0)
        self.assertEqual(self.admin.get("/api/firm/requests?q=export&project=demo").get_json()["total"], 1)
        self.assertTrue(self.admin.get("/api/firm/audit/verify").get_json()["ok"])

    def test_coordinator_proposes_admin_decides(self):
        h = self.bearer(self.coord)
        body = {"kind": "request", "payload": {"quote": "Please add a tutorial", "project": "demo"}}
        r = self.anon.post("/api/firm/proposals", json=body, headers=h)
        self.assertEqual(r.status_code, 201)
        pid = r.get_json()["proposal"]["id"]
        self.assertEqual(r.get_json()["proposal"]["proposed_by"], "coordinator:book-coord")
        self.assertEqual(self.admin.get("/api/firm/requests").get_json()["total"], 0, "a proposal changes nothing")
        self.assertEqual(self.anon.get("/api/firm/proposals", headers=h).get_json()["proposals"][0]["id"], pid)
        # the coordinator cannot decide, a member cannot, an admin can
        for c, hh in ((self.anon, h), (self.member, {})):
            self.assertIn(c.post("/api/firm/proposals/%d/decide" % pid, json={"approve": True}, headers=hh).status_code,
                          (401, 403))
        self.assertEqual(self.admin.post("/api/firm/proposals/%d/decide" % pid, json={"approve": "yes"}).status_code, 400)
        r = self.admin.post("/api/firm/proposals/%d/decide" % pid, json={"approve": True})
        self.assertEqual((r.status_code, r.get_json()["proposal"]["state"]), (200, "applied"))
        self.assertEqual(self.admin.get("/api/firm/requests").get_json()["total"], 1)
        self.assertEqual(self.admin.post("/api/firm/proposals/%d/decide" % pid, json={"approve": True}).status_code, 409)
        self.assertEqual(self.admin.post("/api/firm/proposals/99/decide", json={"approve": True}).status_code, 404)

    def test_proposal_routes_who_may_create(self):
        body = {"kind": "request", "payload": {"quote": "x"}}
        self.assertEqual(self.anon.post("/api/firm/proposals", json=body).status_code, 401)
        self.assertEqual(self.member.post("/api/firm/proposals", json=body).status_code, 403)
        self.assertEqual(self.admin.post("/api/firm/proposals", json=body).status_code, 403)
        self.assertEqual(self.anon.post("/api/firm/proposals", json=body,
                                        headers=self.bearer(self.restricted)).status_code, 401)
        self.assertEqual(self.anon.post("/api/firm/proposals", json={"kind": "bogus", "payload": {}},
                                        headers=self.bearer(self.coord)).status_code, 400)
        self.assertEqual(book.list_proposals(None), [])

    def test_method_checks(self):
        self.assertEqual(self.admin.delete("/api/firm/requests/1").status_code, 405)
        self.assertEqual(self.admin.put("/api/firm/decisions").status_code, 405)


if __name__ == "__main__":
    unittest.main()
