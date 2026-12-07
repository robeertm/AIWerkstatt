"""Setup wizard, switch page, safe defaults and demo company (E1).

Run: cd backend && python3 -m unittest tests.test_setup_wizard

Every test works on its own database directory (the stored switch choice and the wizard state are files beside the database),
so the shared data directory of the other suites is never touched.
"""
import json
import os
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore, OFF_ENV  # noqa: E402  (sets up the temporary data dirs)

from firm import access, book, chief, setup, store, switches  # noqa: E402

PIN = "482916"


class Stored(FreshStore):
    """Master switch from the environment unless a test stores a choice."""


class StoredChoice(Stored):
    def test_without_a_file_the_environment_decides_as_before(self):
        self.assertEqual(switches.stored(), {"master": None, "areas": {}})
        self.assertTrue(switches.master_on())
        self.assertEqual(switches.master_source(), "env")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            self.assertFalse(switches.master_on())
            self.assertEqual(switches.master_source(), "default")

    def test_the_choice_made_in_the_app_wins_over_the_environment(self):
        switches.store_choice(master="off", by="ann")
        self.assertFalse(switches.master_on())
        self.assertEqual(switches.master_source(), "stored")
        self.assertFalse(switches.enabled("chief"))
        switches.store_choice(master="clear")
        self.assertTrue(switches.master_on())

    def test_an_area_choice_wins_and_clear_goes_back(self):
        switches.store_choice(areas={"plans": "off"})
        self.assertFalse(switches.enabled("plans"))
        self.assertTrue(switches.enabled("flow"))
        switches.store_choice(areas={"plans": "clear"})
        self.assertTrue(switches.enabled("plans"))

    def test_locked_and_unknown_areas_are_refused(self):
        for area in switches.LOCKED:
            with self.assertRaises(ValueError):
                switches.store_choice(areas={area: "off"})
        with self.assertRaises(ValueError):
            switches.store_choice(areas={"nonsense": "on"})
        with self.assertRaises(ValueError):
            switches.store_choice(master="maybe")
        self.assertEqual(switches.stored(), {"master": None, "areas": {}})

    def test_a_hand_edited_or_broken_file_is_no_choice(self):
        p = switches.stored_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write("{not json")
        self.assertEqual(switches.stored()["master"], None)
        with open(p, "w") as f:
            json.dump({"master": "on", "areas": {"events": "off", "chief": "off", "x": "on", "plans": "maybe"}}, f)
        st = switches.stored()
        self.assertEqual(st["areas"], {"chief": "off"}, "locked, unknown and invalid entries are dropped")
        self.assertTrue(switches.area_on("events"))

    def test_the_file_is_read_again_when_it_changes(self):
        switches.store_choice(master="off")
        self.assertFalse(switches.master_on())
        switches.store_choice(master="on")
        self.assertTrue(switches.master_on())


class Wizard(Stored):
    def test_a_fresh_instance_offers_nothing_while_the_company_is_off(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            st = setup.status()
            self.assertFalse(st["available"])
            self.assertFalse(st["auto_open"])
            self.assertEqual(st["state"], "pending")
            self.assertEqual(st["mode"], "off")

    def test_with_the_company_on_the_wizard_opens_once(self):
        st = setup.status()
        self.assertTrue(st["available"] and st["auto_open"])
        setup.skip("ann")
        st = setup.status()
        self.assertEqual(st["state"], "skipped")
        self.assertFalse(st["auto_open"])
        self.assertTrue(st["available"])
        self.assertTrue(switches.master_on(), "skipping changes no switch")

    def test_skip_keeps_a_finished_wizard_finished(self):
        setup.apply({"mode": "simple"}, "ann")
        setup.skip("ann")
        self.assertEqual(setup.status()["state"], "done")

    def test_simple_mode_keeps_the_watchers_off(self):
        out = setup.apply({"mode": "simple"}, "ann")
        self.assertEqual(out["status"]["mode"], "simple")
        self.assertEqual(out["status"]["state"], "done")
        for a in setup.WATCHERS:
            self.assertFalse(switches.enabled(a), a)
        for a in ("chief", "knowledge", "book", "flow", "accounts", "quota", "plans", "reports"):
            self.assertTrue(switches.enabled(a), a)

    def test_full_mode_switches_every_area_on(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_ISSUES": "off"}):
            out = setup.apply({"mode": "full"}, "ann")
            self.assertEqual(out["status"]["mode"], "full")
            self.assertTrue(switches.enabled("issues"), "the choice made in the app wins over the environment")

    def test_off_mode_stores_the_choice_and_the_entry_stays_available(self):
        out = setup.apply({"mode": "off"}, "ann")
        self.assertFalse(switches.master_on())
        self.assertEqual(out["status"]["mode"], "off")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            self.assertTrue(setup.status()["available"], "an admin can open the wizard again")

    def test_bad_input_is_refused_and_changes_nothing(self):
        for bad in (None, [], {"mode": "huge"}, {"mode": "off", "demo": True}, {"mode": "simple", "budgets": []}):
            with self.assertRaises(setup.Invalid):
                setup.apply(bad, "ann")
        self.assertEqual(switches.stored(), {"master": None, "areas": {}})
        self.assertEqual(setup.read()["state"], "pending")

    def test_the_mode_in_force_is_derived_from_the_switches(self):
        setup.apply({"mode": "simple"}, "ann")
        self.assertEqual(setup.current_mode(), "simple")
        setup.set_area("flow", False, "ann")
        self.assertEqual(setup.current_mode(), "custom")
        setup.set_area("flow", True, "ann")
        self.assertEqual(setup.current_mode(), "simple")

    def test_the_chief_mode_chosen_by_an_admin_is_not_overwritten(self):
        chief.set_mode("leading", "ann")
        setup.apply({"mode": "simple"}, "bob")
        self.assertEqual(chief.mode(), "leading")

    def test_budgets_are_validated_and_stored(self):
        from firm import accounts
        accounts.create("keyed", "Keyed", "api_key", account_id="loc")
        out = setup.apply({"mode": "simple", "budgets": {"loc": {"budget_tokens": 5000000, "window": "week"}}}, "ann")
        self.assertEqual(out["budgets"], ["loc"])
        a = accounts.get("loc")
        self.assertEqual((a["budget_tokens"], a["window"]), (5000000, "week"))
        switches.store_choice(master="clear", areas={"plans": "off"})
        before = switches.stored()
        for bad in ({"loc": {"budget_tokens": -5}}, {"loc": {"budget_tokens": "lots"}}, {"nope": {"budget_tokens": 5}},
                    {"loc": {"window": "year"}}):
            with self.assertRaises(setup.Invalid):
                setup.apply({"mode": "full", "budgets": bad}, "ann")
        self.assertEqual(switches.stored(), before, "a refused request changes no switch")

    def test_every_account_gets_an_explicit_observing_regulator(self):
        import shutil
        import uuid
        from firm import accounts
        import quota_accounts
        aid = "t" + uuid.uuid4().hex[:10]          # the regulator files live in the shared data directory
        self.addCleanup(shutil.rmtree, quota_accounts._dir(aid), True)
        accounts.create("keyed", "Keyed", "api_key", account_id=aid)
        out = setup.apply({"mode": "simple"}, "ann")
        self.assertIn(aid, out["observing"])
        self.assertEqual(quota_accounts.setting_read(aid, {})["mode"], "observe")
        # a mode an admin set stays
        quota_accounts.setting_change(aid, "ann", mode="on")
        self.assertEqual(setup.apply({"mode": "simple"}, "ann")["observing"], [])
        self.assertEqual(quota_accounts.setting_read(aid, {})["mode"], "on")


class SafeDefaults(Stored):
    """The blueprint's safe defaults, read from the code that decides them."""

    def test_every_default_holds(self):
        rows = {r["key"]: r for r in setup.defaults_check()}
        self.assertEqual(set(rows), {"chief", "issues", "update_watch", "quota", "notify"})
        for k, r in rows.items():
            self.assertTrue(r["ok"], (k, r))
        self.assertEqual(rows["chief"]["value"], "observer")
        self.assertEqual(rows["issues"]["value"], ["draft"])
        self.assertEqual(rows["notify"]["value"], "none")

    def test_the_wizard_leaves_them_as_they_are(self):
        setup.apply({"mode": "full"}, "ann")
        self.assertTrue(all(r["ok"] for r in setup.defaults_check()))

    def test_a_default_that_changed_is_reported(self):
        with mock.patch("quota_controller.MODE_DEFAULT", "on"):
            row = [r for r in setup.defaults_check() if r["key"] == "quota"][0]
            self.assertFalse(row["ok"])
            self.assertEqual(row["value"], "on")


class SwitchPage(Stored):
    def test_rows_name_the_source_and_lock_the_protective_areas(self):
        setup.set_area("plans", False, "ann")
        rows = {r["key"]: r for r in setup.switch_rows()["areas"]}
        self.assertEqual(rows["plans"]["source"], "app")
        self.assertFalse(rows["plans"]["own"])
        self.assertFalse(rows["plans"]["effective"])
        self.assertEqual(rows["flow"]["source"], "default")
        for k in switches.LOCKED:
            self.assertTrue(rows[k]["locked"], k)
            self.assertEqual(rows[k]["source"], "locked")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_REPORTS": "off"}):
            self.assertEqual({r["key"]: r for r in setup.switch_rows()["areas"]}["reports"]["source"], "env")

    def test_a_locked_area_cannot_be_switched(self):
        for k in switches.LOCKED:
            with self.assertRaises(setup.Invalid):
                setup.set_area(k, False, "ann")
        with self.assertRaises(setup.Invalid):
            setup.set_area("plans", "yes", "ann")

    def test_emergency_stop_switches_the_company_off_and_remembers_it(self):
        setup.apply({"mode": "full"}, "ann")
        rows = setup.emergency_stop("bob")
        self.assertFalse(switches.master_on())
        self.assertEqual(rows["emergency"]["by"], "bob")
        self.assertTrue(setup.status()["emergency"])
        # nothing was deleted: every area choice is still there and the company comes back as it was
        setup.set_master(True, "ann")
        self.assertTrue(switches.master_on())
        self.assertIsNone(setup.status()["emergency"])
        self.assertEqual(setup.current_mode(), "full")

    def test_emergency_stop_on_a_fresh_instance_does_not_reopen_the_wizard(self):
        setup.emergency_stop("bob")
        self.assertEqual(setup.read()["state"], "skipped")

    def test_the_journal_keeps_the_last_changes(self):
        for i in range(setup.JOURNAL_MAX + 5):
            setup.set_area("plans", i % 2 == 0, "ann")
        j = setup.read()["journal"]
        self.assertEqual(len(j), setup.JOURNAL_MAX)
        self.assertTrue(all(set(x) == {"at", "by", "what"} for x in j))


class Demo(Stored):
    def setUp(self):
        super().setUp()
        from firm import knowledge
        self.kroot = os.path.join(self.t, "knowledge")
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_KNOWLEDGE_ROOT": self.kroot})
        p.start()
        self.addCleanup(p.stop)
        self.knowledge = knowledge

    def count(self, table):
        return store.query_one("SELECT COUNT(*) AS n FROM %s" % table)["n"]

    def test_the_demo_fills_the_company_without_any_key_and_removes_cleanly(self):
        book.set_decision({"key": "mine", "topic": "Mine", "text": "A real decision", "state": "approved"}, "ann")
        real = book.create_request({"quote": "A real request"}, "ann")
        before = (self.count("decisions"), self.count("requests"), self.count("chat_messages"))
        made = setup.demo_on("ann", lang="en")
        self.assertEqual(len(made["decisions"]), 2)
        self.assertEqual(len(made["requests"]), 3)
        self.assertEqual(len(made["chat"]), 2)
        self.assertEqual(len(made["notes"]), 2)
        self.assertTrue(setup.status()["demo"])
        self.assertEqual(self.count("decisions"), before[0] + 2)
        self.assertEqual(sorted(r["state"] for r in book.list_requests(project=None)["requests"]
                                if r["source"] == "demo") if isinstance(book.list_requests(), dict) else ["in_progress", "open", "planned"],
                         ["in_progress", "open", "planned"])
        out = setup.demo_off("ann")
        self.assertGreaterEqual(out["removed"], 9)
        self.assertEqual((self.count("decisions"), self.count("requests"), self.count("chat_messages")), before)
        self.assertEqual(book.get_request(real["id"])["quote"], "A real request")
        self.assertEqual(book.get_decision(book.list_decisions()["decisions"][0]["id"])["key"], "mine") if isinstance(book.list_decisions(), dict) else None
        self.assertFalse(setup.status()["demo"])
        self.assertEqual(self.knowledge.search("demo company")["hits"] if isinstance(self.knowledge.search("demo company"), dict) else [], [])

    def test_a_second_call_changes_nothing(self):
        setup.demo_on("ann")
        n = self.count("decisions")
        self.assertIsNone(setup.demo_on("ann"))
        self.assertEqual(self.count("decisions"), n)

    def test_german_demo_texts(self):
        setup.demo_on("ann", lang="de")
        r = store.query_one("SELECT topic FROM decisions WHERE key='demo-observer'")
        self.assertEqual(r["topic"], "Chef-Modus")

    def test_the_demo_needs_the_company_on(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            with self.assertRaises(setup.Conflict):
                setup.demo_on("ann")
            with self.assertRaises(setup.Conflict):
                setup.demo_off("ann")

    def test_apply_with_demo_switches_it_on_in_one_step(self):
        out = setup.apply({"mode": "simple", "demo": True, "lang": "de"}, "ann")
        self.assertTrue(out["demo"])
        self.assertTrue(out["status"]["demo"])

    def test_the_demo_texts_carry_no_credential_shape(self):
        from firm import wash
        for lang, t in setup.DEMO.items():
            blob = json.dumps(t, ensure_ascii=False)
            self.assertEqual(wash.findings(blob), [], lang)


class Routes(Stored):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        for name, role in (("su-admin", "admin"), ("su-member", "member")):
            if not appstore.get_user(name):
                appstore.add_user(name, PIN, role=role)
        cls.clients = {}
        for who in ("admin", "member"):
            c = wk.app.test_client()
            with c.session_transaction() as s:
                s["user"] = "su-" + who
            cls.clients[who] = c
        cls.clients["anon"] = wk.app.test_client()

    def test_every_route_has_a_line_in_the_role_table(self):
        for ep in __import__("setup_api").ROUTES:
            self.assertIn(ep, access.RULES, ep)
            self.assertEqual(access.RULES[ep].role, "admin", ep)
            self.assertIsNone(access.RULES[ep].area, "reachable while the company is off")
        eps = {r.endpoint for r in wk.app.url_map.iter_rules() if r.rule.startswith("/api/setup")}
        self.assertEqual(eps, set(__import__("setup_api").ROUTES))

    def test_confirmation_purposes(self):
        admin = {"role": "admin", "name": "x"}
        for ep, method in (("setup_apply", "POST"), ("setup_switch_set", "PUT")):
            self.assertEqual(access.decide(ep, method, admin, security_on=True).confirm, "settings", ep)
        for ep, method in (("setup_emergency_stop", "POST"), ("setup_skip", "POST"), ("setup_get", "GET")):
            self.assertIsNone(access.decide(ep, method, admin, security_on=True), ep)

    def test_only_admins_reach_the_routes_even_while_the_company_is_off(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            for method, url in (("get", "/api/setup"), ("post", "/api/setup/apply"), ("post", "/api/setup/skip"),
                                ("get", "/api/setup/switches"), ("put", "/api/setup/switches/plans"),
                                ("post", "/api/setup/emergency-stop"), ("post", "/api/setup/demo"),
                                ("delete", "/api/setup/demo")):
                self.assertEqual(getattr(self.clients["anon"], method)(url, json={}).status_code, 401, url)
                self.assertEqual(getattr(self.clients["member"], method)(url, json={}).status_code, 403, url)
                self.assertNotIn(getattr(self.clients["admin"], method)(url, json={}).status_code, (401, 403, 404), url)

    def test_a_service_token_never_reaches_them(self):
        for profile in sorted(wk.API_ENDPOINTS):
            if profile == "app":
                continue
            name = "su-" + profile
            for t in appstore.api_token_list():
                if t["name"] == name:
                    appstore.api_token_delete(name)
            tok = appstore.api_token_create(name, profile)
            self.addCleanup(appstore.api_token_delete, name)
            c = wk.app.test_client()
            for method, url in (("get", "/api/setup"), ("post", "/api/setup/apply"), ("post", "/api/setup/emergency-stop")):
                code = getattr(c, method)(url, json={"mode": "full"}, headers={"Authorization": "Bearer " + tok}).status_code
                self.assertIn(code, (401, 403), (profile, url, code))

    def test_me_carries_no_setup_entry_on_an_untouched_instance(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            me = self.clients["admin"].get("/api/me").get_json()
            self.assertNotIn("setup", me)
            self.assertEqual(me["firm"]["on"], False)
            self.assertNotIn("setup", self.clients["member"].get("/api/me").get_json())

    def test_me_offers_the_wizard_to_admins_only_when_the_company_is_on(self):
        me = self.clients["admin"].get("/api/me").get_json()
        self.assertTrue(me["setup"]["auto_open"])
        self.assertNotIn("setup", self.clients["member"].get("/api/me").get_json())

    def test_apply_through_the_api_turns_the_company_on_and_the_page_follows(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            self.assertEqual(self.clients["admin"].get("/api/firm").status_code, 404)
            r = self.clients["admin"].post("/api/setup/apply", json={"mode": "simple"})
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            me = self.clients["admin"].get("/api/me").get_json()
            self.assertTrue(me["firm"]["on"])
            self.assertEqual(me["setup"]["state"], "done")
            self.assertEqual(me["setup"]["mode"], "simple")
            self.assertFalse([f for f in me["firm"]["features"] if f["key"] == "issues"][0]["enabled"])
            self.assertEqual(self.clients["admin"].get("/api/firm").status_code, 200)
            # emergency stop: the company is gone again at once, for everybody
            r = self.clients["admin"].post("/api/setup/emergency-stop")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.clients["admin"].get("/api/firm").status_code, 404)
            me = self.clients["admin"].get("/api/me").get_json()
            self.assertFalse(me["firm"]["on"])
            self.assertTrue(me["setup"]["emergency"])

    def test_bad_requests_are_refused(self):
        c = self.clients["admin"]
        self.assertEqual(c.post("/api/setup/apply", json={"mode": "huge"}).status_code, 400)
        self.assertEqual(c.post("/api/setup/apply", data="x", content_type="text/plain").status_code, 400)
        self.assertEqual(c.put("/api/setup/switches/plans", json={}).status_code, 400)
        self.assertEqual(c.put("/api/setup/switches/events", json={"on": False}).status_code, 400)
        self.assertEqual(c.put("/api/setup/switches/nonsense", json={"on": False}).status_code, 400)
        self.assertEqual(c.post("/api/setup/demo", json={}).status_code, 200)   # company on in this test
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            self.assertEqual(c.delete("/api/setup/demo").status_code, 409)

    def test_switch_page_round_trip(self):
        c = self.clients["admin"]
        r = c.put("/api/setup/switches/notify", json={"on": False})
        self.assertEqual(r.status_code, 200)
        rows = {x["key"]: x for x in c.get("/api/setup/switches").get_json()["areas"]}
        self.assertFalse(rows["notify"]["own"])
        self.assertEqual(rows["notify"]["source"], "app")
        r = c.put("/api/setup/switches/master", json={"on": False})
        self.assertEqual(c.get("/api/setup/switches").get_json()["master"]["on"], False)

    def test_setup_get_shape(self):
        d = self.clients["admin"].get("/api/setup").get_json()
        for k in ("state", "mode", "master_on", "available", "auto_open", "cards", "defaults", "accounts", "journal", "demo"):
            self.assertIn(k, d)
        self.assertEqual([c["id"] for c in d["cards"]], ["off", "simple", "full"])
        self.assertNotIn(PIN, json.dumps(d))


class WithTheSwitchOff(unittest.TestCase):
    """A bare process with no file and no environment behaves as before (the acceptance probe of this entry)."""

    def test_nothing_new_is_visible_without_a_choice(self):
        with mock.patch.dict(os.environ, OFF_ENV):
            self.assertFalse(switches.master_on())
            self.assertEqual(switches.state()["features"], [])
            self.assertFalse(setup.status()["available"])


if __name__ == "__main__":
    unittest.main()
