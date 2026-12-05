"""The Chief as the one entry point (docs/chief-central.md): a chat message becomes tasks on the slots, the chat shows
what became of every message (task number, slot, tier, live state, acceptance), the Chief picks the tier by class,
stops and accepts tasks, the quota brake turns direct work into proposals, and the setup card proposes leading mode
with a daily budget.

Run: cd backend && python3 -m unittest tests.test_chief_central

``Core`` runs against the fake task system of the Chief tests (an executor that records); ``Api`` talks to the real
routes (sign-in security on) and files one real task through the real executor; ``Cli`` pins the ``aiw`` options.
"""
import importlib.util
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

from tests.test_chief_runtime import Base, T0, ROOT   # noqa: E402  (temporary data dirs, fake task system)
from tests.security_base import SecurityCase         # noqa: E402

from firm import chat, chief, chief_work, store, tiers   # noqa: E402

# the Chief's command line, loaded from its file (the runner's ``providers`` package must not shadow the backend's)
_spec = importlib.util.spec_from_file_location("aiw_cli_central", os.path.join(ROOT, "agent-runner", "aiw.py"))
aiw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(aiw)


class Core(Base):
    TASK = {"project": "shop", "title": "Fix the cart", "text": "The cart loses items."}

    def setUp(self):
        super().setUp()
        chief.collect(T0 - 100)            # the first round only sets the cursor
        self.results = []

        def ex(action, payload, by):
            self.done.append((action, payload, by))
            res = {"thread": payload.get("thread") or 40 + len(self.done), "project": payload.get("project", "shop")}
            if action == "task" and payload.get("class"):
                res.update(model="m-%s" % payload["class"], effort="high", tier=payload["class"])
            return res
        self.addCleanup(chief.set_executor, chief._executor)   # give back the web app's executor (shared process)
        chief.set_executor(ex)
        self.addCleanup(chief.set_brake_check, None)

    def message(self, text, at=T0):
        mid = chat.post(text, "robin", now=at)["message"]["id"]
        self.tick(at + 1)                  # a person goes first: the wake with the message is filed at once
        return mid

    def info(self, status="working", slot=2):
        return lambda tid: {"status": status, "title": "T%d" % tid, "project": "shop", "project_name": "Shop",
                            "slot": slot}

    def test_one_sentence_becomes_a_task_that_shows_under_the_message(self):
        chief.set_mode("leading", "admin")
        mid = self.message("Please make the cart keep its items.")
        r = chief.act("task", dict(self.TASK, **{"class": "hard"}), "chief:x", reason="a bug in checkout", now=T0 + 5)
        self.assertIn("done", r)
        self.assertEqual(self.done[-1][1]["for"], [mid], "without --for the message of the current wake is taken")
        rows = chief_work.work_rows(chief_work.links_for([mid])[mid], self.info())
        self.assertEqual(len(rows), 1)
        w = rows[0]
        self.assertEqual((w["thread"], w["tier"], w["model"], w["effort"], w["status"], w["slot"]),
                         (r["done"]["thread"], "hard", "m-hard", "high", "working", 2))
        self.assertEqual(w["reason"], "a bug in checkout")
        self.assertEqual(w["actions"], ["task"])

    def test_explicit_for_wins_and_must_name_a_message_of_a_person(self):
        chief.set_mode("leading", "admin")
        a = self.message("first")
        b = self.message("second", at=T0 + 10)
        chief.act("task", dict(self.TASK, **{"for": [a]}), "chief:x", now=T0 + 20)
        self.assertEqual(self.done[-1][1]["for"], [a])
        self.assertIn(a, chief_work.links_for([a, b]))
        self.assertNotIn(b, chief_work.links_for([a, b]))
        note = chat.say("a note of the Chief")["id"]
        for bad in ([999999], [note], ["x"], list(range(1, 20)), [0]):
            with self.assertRaises(chief.Invalid, msg=bad):
                chief.act("task", dict(self.TASK, **{"for": bad}), "chief:x", now=T0 + 30)

    def test_follow_up_and_priority_on_the_same_task_fold_into_one_row(self):
        chief.set_mode("leading", "admin")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_CHIEF_DAILY_ACTIONS": "10"}):
            mid = self.message("Speed the cart fix up")
            chief_work.link([mid], "task", {}, {"thread": 77, "project": "shop"})
            chief.act("followup", {"thread": 77, "text": "also totals"}, "chief:x", now=T0 + 5)
            chief.act("priority", {"thread": 77, "action": "front"}, "chief:x", now=T0 + 6)
        links = chief_work.links_for([mid])[mid]
        self.assertEqual(sorted(x["action"] for x in links), ["followup", "priority", "task"])
        rows = chief_work.work_rows(links, self.info("queued", None))
        self.assertEqual([r["thread"] for r in rows], [77])
        self.assertEqual(rows[0]["actions"], ["task", "followup", "priority"])

    def test_observer_proposal_carries_the_message_and_links_once_approved(self):
        mid = self.message("Build an export")
        p = chief.act("task", self.TASK, "chief:x", reason="new feature", now=T0 + 5)["proposal"]
        self.assertEqual(p["payload"]["for"], [mid])
        self.assertEqual(chief_work.links_for([mid]), {}, "nothing is linked before a person approves")
        chief.decide(p["id"], True, "alice", now=T0 + 6)
        link = chief_work.links_for([mid])[mid][0]
        self.assertEqual((link["proposal_id"], link["reason"], link["action"]), (p["id"], "new feature", "task"))

    def test_stop_is_an_action_with_a_reason_and_never_on_the_never_list(self):
        self.assertIn("stop", chief.ACTIONS)
        self.assertNotIn("stop", chief.NEVER)
        chief.set_mode("leading", "admin")
        with self.assertRaises(chief.Invalid):
            chief.act("stop", {"thread": 5}, "chief:x", now=T0)
        with self.assertRaises(chief.Invalid):
            chief.act("stop", {"thread": 5, "reason": "no"}, "chief:x", now=T0)
        r = chief.act("stop", {"thread": 5, "reason": "superseded by #6"}, "chief:x", now=T0)
        self.assertIn("done", r)
        self.assertEqual(self.done[-1][:2], ("stop", {"thread": 5, "reason": "superseded by #6"}))
        self.assertEqual(chat.summary("stop", {"thread": 5, "reason": "superseded"}), "#5: superseded")

    def test_tier_class_is_checked_and_the_same_list_as_the_policy(self):
        self.assertEqual(chief.TIER_CLASSES, tiers.CLASSES)
        with self.assertRaises(chief.Invalid):
            chief.act("task", dict(self.TASK, **{"class": "huge"}), "chief:x", now=T0)

    def test_quota_brake_turns_direct_work_into_a_proposal(self):
        chief.set_mode("leading", "admin")
        chief.set_brake_check(lambda action, payload: "budget of the account used up")
        r = chief.act("task", self.TASK, "chief:x", now=T0)
        self.assertEqual(r["proposal"]["reason"], "budget of the account used up")
        r = chief.act("followup", {"thread": 3, "text": "x"}, "chief:x", now=T0)
        self.assertIn("proposal", r)
        self.assertIn("done", chief.act("priority", {"thread": 3, "action": "up"}, "chief:x", now=T0),
                      "a priority change starts no work: the brake does not hold it")
        self.assertEqual(chief.actions_left(T0), 1, "a braked action does not use the budget")
        chief.set_brake_check(lambda *a: (_ for _ in ()).throw(RuntimeError("controller down")))
        self.assertIn("done", chief.act("task", self.TASK, "chief:x", now=T0), "an unreadable brake never blocks")

    def test_accept_needs_a_finished_task_and_a_note(self):
        with self.assertRaises(chief_work.Invalid):
            chief_work.accept(9, "looks good", "chief", "working")
        with self.assertRaises(chief_work.Invalid):
            chief_work.accept(9, "ok", "chief", "done")
        a = chief_work.accept(9, "tests green, page checked", "chief", "done", now=T0)
        self.assertEqual(a["note"], "tests green, page checked")
        chief_work.accept(9, "second word", "chief", "done", now=T0 + 5)
        self.assertEqual(chief_work.accepted([9])[9]["note"], "tests green, page checked", "the first acceptance stays")
        mid = self.message("x")
        chief_work.link([mid], "task", {}, {"thread": 9, "project": "shop"})
        row = chief_work.work_rows(chief_work.links_for([mid])[mid], self.info("done", None))[0]
        self.assertEqual(row["accepted"]["note"], "tests green, page checked")

    def test_setup_sets_mode_budget_and_remembers_the_choice(self):
        self.assertIsNone(chief.status()["setup"])
        r = chief.set_mode("leading", "admin", daily=5, setup=True)
        self.assertEqual((r["mode"], r["daily_actions"]), ("leading", 5))
        self.assertEqual(chief.daily_actions(), 5, "the budget from the app beats the environment")
        self.assertEqual(chief.status()["setup"]["mode"], "leading")
        for bad in (-1, 1001, True, "5"):
            with self.assertRaises(chief.Invalid, msg=bad):
                chief.set_mode("leading", "admin", daily=bad)

    def test_wake_text_tells_the_chief_to_distribute_and_to_accept(self):
        self.message("Please add a dark mode")
        text = self.wakes()[-1][1]
        self.assertIn("one entry point", text)
        self.assertIn("--class", text)
        self.assertIn("--for", text)
        self.assertIn("aiw accept", chief.CLI_HELP)
        self.assertIn("aiw stop", chief.CLI_HELP)

    def test_default_for_is_empty_for_an_event_only_or_old_wake(self):
        self.assertEqual(chief_work.default_for(T0), [])
        self.message("old one")
        self.assertEqual(len(chief_work.default_for(T0 + 10)), 1)
        self.assertEqual(chief_work.default_for(T0 + chief_work.DEFAULT_FOR_S + 10), [], "an old wake is not taken")

    def test_slots_show_who_works_on_what_without_the_chief(self):
        snap = {"max": 3, "waiting": 4, "runs": [
            {"project": "_chief", "thread_id": 1, "title": "Chief", "model": "m"},
            {"project": "shop", "thread_id": 41, "title": "Fix the cart", "model": "big", "role": "build",
             "started_at": "2026-12-04T10:00:00"},
            {"project": "blog", "thread_id": 42, "title": "Review", "model": "small", "role": "review"}]}
        s = chief_work.slots(snap, lambda p: p.title(), chief.PROJECT)
        self.assertEqual((s["max"], s["busy"], s["waiting"]), (3, 2, 4))
        self.assertEqual([(r["slot"], r["thread"], r["project_name"], r["role"]) for r in s["runs"]],
                         [(1, 41, "Shop", "build"), (2, 42, "Blog", "review")])
        self.assertEqual(chief_work.slot_of(snap, chief.PROJECT), {41: 1, 42: 2})


class Tier(unittest.TestCase):
    def test_class_resolves_to_model_and_effort_explicit_model_wins(self):
        import automode    # noqa: PLC0415
        import chief_api   # noqa: PLC0415
        import providers   # noqa: PLC0415
        spec = next((s for s in providers.all_specs() if automode.default_policy(s.id)), None)
        if spec is None:
            self.skipTest("no provider with a model list")
        proj = {"provider": spec.id}
        want_m, want_e = automode.default_policy(spec.id)["hard"]
        self.assertEqual(chief_api.resolve_tier(proj, {"class": "hard"}), (want_m, want_e or None, "hard"))
        self.assertEqual(chief_api.resolve_tier(proj, {"class": "hard", "model": "x", "effort": "low"}), ("x", "low", "hard"))
        self.assertEqual(chief_api.resolve_tier(proj, {}), (None, None, ""), "no class: the project setting decides")


class Api(SecurityCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_CHIEF": ""})
        p.start()
        self.addCleanup(p.stop)
        chief.set_mode("observer", "test")
        with store.tx() as c:
            c.execute("DELETE FROM firm_kv WHERE k IN (?, ?)", (chief_work.SETUP_KEY, chief_work.BUDGET_KEY))
        self.admin = self.browser(self.user("admin", prefix="za"))
        self.member = self.browser(self.user("member", prefix="zm"))
        self.guest = self.browser(self.user("guest", prefix="zg"))

    def put_mode(self, body):
        r = self.admin.send("PUT", "/api/firm/chief/mode", body)
        if r.status_code == 403 and r.get_json().get("confirm_required"):
            r = self.admin.confirmed("PUT", "/api/firm/chief/mode", body)
        return r

    def test_setup_card_for_admins_until_the_choice_is_made(self):
        d = self.admin.get("/api/firm/chat").get_json()
        self.assertTrue(d["setup"]["needed"])
        self.assertEqual(d["setup"]["recommended"], "leading")
        self.assertIn(20, d["setup"]["choices"])
        self.assertIsNone(self.member.get("/api/firm/chat").get_json()["setup"], "members never see the setup card")
        self.assertEqual(self.put_mode({"mode": "leading", "daily_actions": "x"}).status_code, 400)
        r = self.put_mode({"mode": "leading", "daily_actions": 10, "setup": True})
        self.assertEqual(r.status_code, 200, r.get_json())
        d = self.admin.get("/api/firm/chat").get_json()
        self.assertFalse(d["setup"]["needed"])
        self.assertEqual((d["mode"], d["budget"]["daily"]), ("leading", 10))
        self.assertEqual(self.member.send("PUT", "/api/firm/chief/mode", {"mode": "observer"}).status_code, 403)

    def test_work_route_for_members_not_for_guests(self):
        r = self.member.get("/api/firm/chat/work")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertEqual(set(d), {"slots", "recent", "waiting", "mode", "budget"})
        self.assertEqual(set(d["waiting"]), {"questions", "proposals", "messages"})
        self.assertIn("runs", d["slots"])
        self.assertEqual(self.guest.get("/api/firm/chat/work").status_code, 403)
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_CHIEF": "off"}):
            self.assertEqual(self.member.get("/api/firm/chat/work").status_code, 404)

    def test_a_real_task_through_the_real_executor_shows_under_its_message(self):
        import db         # noqa: PLC0415
        import engine     # noqa: PLC0415
        p = engine.create_project("Central %s" % self.id().rsplit(".", 1)[-1][:12], "x", "d", "admin", provider="demo")
        self.addCleanup(self._cleanup, p["id"])
        mid = self.member.post("/api/firm/chat/messages", {"text": "Please add a footer"}).get_json()["message"]["id"]
        chief.set_mode("leading", "test")
        r = chief.act("task", {"project": p["id"], "title": "Footer", "text": "Add a footer.", "class": "light",
                               "for": [mid]}, "chief:test", reason="small layout change")
        self.assertIn("done", r, r)
        tid = r["done"]["thread"]
        self.assertEqual(r["done"]["tier"], "light")
        self.assertTrue(db.query_one("SELECT 1 FROM threads WHERE id=? AND project_id=?", (tid, p["id"])))
        msgs = self.member.get("/api/firm/chat").get_json()["messages"]
        w = next(m for m in msgs if m["id"] == mid)["work"]
        self.assertEqual(len(w), 1)
        self.assertEqual((w[0]["thread"], w[0]["title"], w[0]["project"], w[0]["tier"]), (tid, "Footer", p["id"], "light"))
        self.assertIn(w[0]["status"], ("queued", "working", "waiting", "done"))
        self.assertTrue(w[0]["project_name"])
        rec = self.member.get("/api/firm/chat/work").get_json()["recent"]
        self.assertEqual((rec[0]["thread"], rec[0]["message"]), (tid, mid))
        # the real executor stops a task of a normal project, never one of a system project
        r = chief.act("stop", {"thread": tid, "reason": "test is over"}, "chief:test")
        self.assertEqual(r["done"]["stopped"], True)

    def _cleanup(self, pid):
        import db         # noqa: PLC0415
        import engine     # noqa: PLC0415
        for r in db.query_all("SELECT t.id FROM tasks t JOIN threads h ON h.id=t.thread_id WHERE h.project_id=?", (pid,)):
            try:
                os.remove(os.path.join(engine.TASK_QUEUE, "%d.json" % r["id"]))
            except OSError:
                pass
            db.execute("UPDATE tasks SET status='cancelled', finished_at=? WHERE id=? AND status NOT IN ('done','cancelled')",
                       (engine.store.now(), r["id"]))
        for n in os.listdir(engine.TASK_QUEUE) if os.path.isdir(engine.TASK_QUEUE) else []:
            if n.startswith("stop-") or n.endswith("-stop.json"):
                try:
                    os.remove(os.path.join(engine.TASK_QUEUE, n))
                except OSError:
                    pass
        engine.delete_project(pid)      # gives its port back to the shared range (8100-8199)


class Cli(unittest.TestCase):
    def run_aiw(self, argv, reply=None):
        calls = []

        def fake(method, path, body=None, query=None):
            calls.append((method, path, body, query))
            return 201, reply if reply is not None else {"done": {"thread": 5}}
        out = io.StringIO()
        with mock.patch.object(aiw, "call", fake), redirect_stdout(out):
            code = aiw.main(argv)
        return code, calls, out.getvalue()

    def test_task_takes_class_reason_and_for(self):
        code, calls, _ = self.run_aiw(["task", "shop", "T", "text", "--class", "hard", "--reason", "bug", "--for", "#12",
                                       "--for", "13"])
        self.assertEqual(code, 0)
        body = calls[0][2]
        self.assertEqual(calls[0][1], "/api/firm/chief/act")
        self.assertEqual(body["payload"], {"project": "shop", "title": "T", "text": "text", "class": "hard", "for": [12, 13]})
        self.assertEqual(body["reason"], "bug")

    def test_stop_needs_a_reason_show_cuts_accept_and_tiers(self):
        self.assertEqual(self.run_aiw(["stop", "5"])[0], 2)
        code, calls, _ = self.run_aiw(["stop", "5", "--reason", "superseded"])
        self.assertEqual(calls[0][2]["payload"], {"thread": 5, "reason": "superseded"})
        tl = [{"type": "agent", "author": "a", "text": "x" * 5000, "created_at": "t"}] * 12
        code, calls, out = self.run_aiw(["show", "5"], reply={"id": 5, "title": "T", "status": "done", "timeline": tl,
                                                              "review": {"state": "approved"}, "project_id": "shop"})
        d = json.loads(out)
        self.assertEqual((d["status"], d["messages"], len(d["newest"]), d["review"]["state"]), ("done", 12, 8, "approved"))
        self.assertLessEqual(len(d["newest"][0]["text"]), 1500)
        code, calls, _ = self.run_aiw(["accept", "5", "tests green"], reply={"thread": 5, "accepted": {"note": "tests green"}})
        self.assertEqual((calls[0][1], calls[0][2]), ("/api/firm/chief/accept", {"thread": 5, "note": "tests green"}))
        code, calls, _ = self.run_aiw(["tiers", "shop"], reply={"classes": [], "providers": []})
        self.assertEqual((calls[0][1], calls[0][3]), ("/api/firm/chief/tiers", {"project": "shop"}))


if __name__ == "__main__":
    unittest.main()
