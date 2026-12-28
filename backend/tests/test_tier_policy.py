"""Tier policy (Q2): task class -> model + effort per provider, used by auto mode (docs/quota-accounts.md).

Run: cd backend && python3 -m unittest tests.test_tier_policy
"""
import os
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore, OFF_ENV  # noqa: E402  (sets up the temporary data dirs)

os.environ["AIWERKSTATT_QUOTA_LOOP"] = "off"

import automode  # noqa: E402
import providers  # noqa: E402
from firm import audit, tiers  # noqa: E402

TIER_ENV = dict(OFF_ENV, AIWERKSTATT_FIRM_QUOTA="", AIWERKSTATT_FIRM_TIERS="")


def lists(pid):
    spec = providers.get_spec(pid)
    return [m.id for m in spec.models if m.id != automode.AUTO_MODEL], list(spec.efforts)


HARD = "debug the crash in the parser, the stack trace shows a race and a deadlock " * 24   # long + hard -> top tier


class Pure(unittest.TestCase):
    def test_defaults_come_from_the_auto_ladder(self):
        d = automode.default_policy("claude")
        self.assertEqual(set(d), set(tiers.CLASSES))
        spec = providers.get_spec("claude")
        auto = [m.id for m in spec.models if m.id != automode.AUTO_MODEL and m.in_auto]
        self.assertEqual(d["critical"][0], auto[0])            # the strongest model of the list
        self.assertEqual(d["trivial"][0], auto[-1])            # the cheapest
        self.assertEqual(automode.default_policy("no-such-provider"), {})

    def test_claude_5_6_offered_and_5_5_stays_valid(self):
        import store   # noqa: PLC0415
        spec = providers.get_spec("claude")
        by_id = {m.id: m for m in spec.models}
        self.assertEqual(spec.default_model, "claude-opus-5-6")
        ladder = automode.default_policy("claude")
        self.assertEqual((ladder["critical"][0], ladder["standard"][0]), ("claude-opus-5-6", "claude-sonnet-5-6"))
        for fam, name in (("opus", "Opus"), ("sonnet", "Sonnet")):
            for v in ("5-6", "5-5"):
                mid = "claude-%s-%s" % (fam, v)
                self.assertIn(mid, by_id)
                self.assertEqual(store._MODEL_LABEL[mid], "%s %s" % (name, v.replace("-", ".")))
            old = by_id["claude-%s-5-5" % fam]
            self.assertEqual((old.in_auto, old.chain_ok), (False, True))

    def test_effective_merges_and_never_keeps_a_model_that_is_gone(self):
        defaults = {c: ("m-default", "high") for c in tiers.CLASSES}
        rows = {"hard": {"model": "m-x", "effort": "max"}, "light": {"model": "m-gone", "effort": "low"}}
        eff = {r["class"]: r for r in tiers.effective(defaults, rows, models=["m-default", "m-x"], efforts=["low", "high", "max"])}
        self.assertEqual([r["class"] for r in tiers.effective(defaults, rows)], list(tiers.CLASSES))
        self.assertEqual((eff["hard"]["model"], eff["hard"]["effort"], eff["hard"]["source"]), ("m-x", "max", "policy"))
        self.assertEqual((eff["light"]["model"], eff["light"]["source"]), ("m-default", "default"))   # model no longer offered
        self.assertEqual(eff["hard"]["default_model"], "m-default")

    def test_class_names(self):
        self.assertEqual(automode.CLASS_OF["max"], "critical")
        self.assertEqual(automode.TIER_OF["critical"], "max")


class Store(FreshStore):
    env = dict(TIER_ENV, AIWERKSTATT_FIRM="on")

    def test_set_validate_reset_and_audit(self):
        models, efforts = lists("claude")
        tiers.set_rule("claude", "trivial", models[-1], efforts[0], models, efforts, actor="Admin Person")
        self.assertEqual(tiers.overrides()["claude"]["trivial"]["model"], models[-1])
        for bad in (("claude", "huge", models[0], efforts[0]), ("claude", "light", "no-such-model", efforts[0]),
                    ("claude", "light", models[0], "turbo"), ("Bad Provider!", "light", models[0], efforts[0])):
            with self.assertRaises(tiers.TierError):
                tiers.set_rule(*bad, models=models, efforts=efforts)
        tiers.set_rule("claude", "trivial", models[0], efforts[-1], models, efforts)       # replaces, one row per class
        self.assertEqual(len(tiers.overrides()["claude"]), 1)
        self.assertTrue(tiers.reset_rule("claude", "trivial"))
        self.assertFalse(tiers.reset_rule("claude", "trivial"))
        self.assertEqual(tiers.overrides(), {})
        actions = [r["action"] for r in audit.recent(20)]
        self.assertIn("tier.set", actions)
        self.assertIn("tier.reset", actions)
        self.assertTrue(audit.verify()["ok"])

    def test_provider_without_efforts_stores_none(self):
        tiers.set_rule("gem", "light", "g1", "high", ["g1"], [])
        self.assertEqual(tiers.overrides()["gem"]["light"]["effort"], "")

    def test_pick_follows_the_area_switch(self):
        models, efforts = lists("claude")
        defaults = automode.default_policy("claude")
        tiers.set_rule("claude", "standard", models[0], "max", models, efforts)
        self.assertEqual(tiers.pick("claude", "standard", defaults, models, efforts)[:2], (models[0], "max"))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_TIERS": "off"}):
            self.assertEqual(tiers.pick("claude", "standard", defaults, models, efforts)[2], "default")
        self.assertEqual(tiers.pick("claude", "nonsense", defaults, models, efforts)[0], models[0])   # unknown class = standard


class AutoModeUsesThePolicy(unittest.TestCase):
    def setUp(self):
        # keep the hook the web app installed (another test file may have imported it first) and put it back after
        saved = automode.policy_fn
        self.addCleanup(setattr, automode, "policy_fn", saved)

    def tearDown(self):
        automode.policy_fn = None

    def test_without_a_hook_nothing_changes(self):
        automode.policy_fn = None
        d = automode.decide("claude", HARD, "new")
        self.assertEqual(d["tier"], "max")
        self.assertEqual(d["class"], "critical")
        self.assertFalse(d["policy"])
        self.assertEqual((d["model"], d["effort"]), automode.default_policy("claude")["critical"])

    def test_the_hook_picks_model_and_effort_per_class(self):
        models, efforts = lists("claude")
        automode.policy_fn = lambda p: {"critical": (models[-1], "low"), "trivial": (models[0], "max")}
        d = automode.decide("claude", HARD, "new")
        self.assertEqual((d["model"], d["effort"], d["policy"]), (models[-1], "low", True))
        self.assertIn("tier policy", d["reason"])
        t = automode.decide("claude", "fix a typo in the label", "followup")
        self.assertEqual(t["class"], "trivial")
        self.assertEqual((t["model"], t["effort"]), (models[0], "max"))

    def test_a_broken_or_stale_hook_falls_back_to_the_ladder(self):
        default = automode.default_policy("claude")["critical"]
        for fn in (lambda p: {"critical": ("no-such-model", "high")}, lambda p: {"critical": (lists("claude")[0][0], "turbo")},
                   lambda p: 1 / 0, lambda p: None):
            automode.policy_fn = fn
            d = automode.decide("claude", HARD, "new")
            self.assertEqual((d["model"], d["effort"]), default)
            self.assertFalse(d["policy"])


class Api(FreshStore):
    env = dict(TIER_ENV, AIWERKSTATT_FIRM="on")

    @classmethod
    def setUpClass(cls):
        global wk, appstore, engine
        try:
            import app as wk
            import engine
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        automode.policy_fn = wk._tier_policy_for   # the hook of the app, whatever an earlier test class left behind
        cls.admin = wk.app.test_client()
        cls.admin_name = [u for u in appstore.list_users() if u["role"] == "admin"][0]["name"]
        with cls.admin.session_transaction() as s:
            s["user"] = cls.admin_name
        if not appstore.get_user("tier-member"):
            appstore.add_user("tier-member", "573920", role="member")
        cls.member = wk.app.test_client()
        with cls.member.session_transaction() as s:
            s["user"] = "tier-member"
        names = {t["name"] for t in appstore.api_token_list()}
        if "tier-coord" in names:
            appstore.api_token_delete("tier-coord")
        cls.coord = appstore.api_token_create("tier-coord", "coordinator")

    def tearDown(self):
        automode.policy_fn = wk._tier_policy_for

    def test_switch_off_is_404_and_auto_mode_unchanged(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            self.assertEqual(self.admin.get("/api/firm/tiers").status_code, 404)
            self.assertEqual(self.admin.put("/api/firm/tiers", json={}).status_code, 404)
            self.assertIsNone(wk._tier_policy_for("claude"))
            self.assertFalse(automode.decide("claude", HARD, "new")["policy"])
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_TIERS": "off"}):
            self.assertEqual(self.admin.get("/api/firm/tiers").status_code, 404)

    def test_admin_reads_edits_and_resets(self):
        r = self.admin.get("/api/firm/tiers")
        self.assertEqual(r.status_code, 200)
        v = r.get_json()
        self.assertEqual(v["classes"], list(tiers.CLASSES))
        cl = [p for p in v["providers"] if p["id"] == "claude"][0]
        self.assertEqual([x["class"] for x in cl["rows"]], list(tiers.CLASSES))
        self.assertTrue(all(x["source"] == "default" for x in cl["rows"]))
        models, efforts = lists("claude")
        r = self.admin.put("/api/firm/tiers", json={"provider": "claude", "class": "critical", "model": models[-1], "effort": "low"})
        self.assertEqual(r.status_code, 200)
        row = [x for x in [p for p in r.get_json()["providers"] if p["id"] == "claude"][0]["rows"] if x["class"] == "critical"][0]
        self.assertEqual((row["model"], row["effort"], row["source"]), (models[-1], "low", "policy"))
        # auto mode follows at once (the hook reads the table per task)
        d = automode.decide("claude", HARD, "new")
        self.assertEqual((d["model"], d["effort"], d["policy"]), (models[-1], "low", True))
        self.assertEqual(self.admin.put("/api/firm/tiers", json={"provider": "claude", "class": "critical",
                                                                 "model": "nope", "effort": "low"}).status_code, 400)
        self.assertEqual(self.admin.put("/api/firm/tiers", json={"provider": "nope", "class": "critical"}).status_code, 400)
        r = self.admin.delete("/api/firm/tiers", json={"provider": "claude", "class": "critical"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(automode.decide("claude", HARD, "new")["policy"])

    def test_per_task_choice_still_wins(self):
        models, efforts = lists("claude")
        self.admin.put("/api/firm/tiers", json={"provider": "claude", "class": "critical", "model": models[-1], "effort": "low"})
        project = {"id": "p", "provider": "claude", "model": automode.AUTO_MODEL, "effort": "high"}
        _, model, effort, extra = engine._resolve_model(project, "new", HARD, log=False, req_model=models[0], req_effort="max")
        self.assertEqual((model, effort), (models[0], "max"))
        self.assertTrue(extra.get("requested"))

    def test_only_admins(self):
        self.assertEqual(self.member.get("/api/firm/tiers").status_code, 403)
        self.assertEqual(self.member.put("/api/firm/tiers", json={}).status_code, 403)
        c = wk.app.test_client()
        r = c.get("/api/firm/tiers", headers={"Authorization": "Bearer " + self.coord})
        self.assertIn(r.status_code, (401, 403))
        self.assertIn(c.get("/api/firm/tiers").status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()
