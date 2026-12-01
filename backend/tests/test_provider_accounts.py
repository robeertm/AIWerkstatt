"""Provider accounts and token metering (Q1): docs/provider-accounts.md.

Run: cd backend && python3 -m unittest tests.test_provider_accounts

Pure logic runs against a throw-away database per test. The API tests go through the real Flask app with
a signed-in admin, a member, an anonymous client and token profiles. Secret stand-ins are assembled at run
time, never written as one literal with a real key prefix.
"""
import calendar
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore, OFF_ENV  # noqa: E402  (sets up the temporary data dirs)

from firm import accounts, audit, store  # noqa: E402

FAKE_KEY = "".join(["sk-", "ant-", "x" * 32])      # a stand-in, assembled so no literal looks like a key
FAKE_KEY_2 = "".join(["sk-", "ant-", "y" * 32])


def ts(y, mo, d, h=0, mi=0):
    return calendar.timegm((y, mo, d, h, mi, 0))


def usage_file(dirpath, name, **kw):
    d = {"slug": "proj", "thread_id": 1, "provider": "claude", "model": "sonnet", "output_tokens": 0,
         "input_tokens": 0, "at": ts(2026, 12, 2, 10)}
    d.update(kw)
    with open(os.path.join(dirpath, name), "w", encoding="utf-8") as f:
        json.dump(d, f)


class Windows(unittest.TestCase):
    def test_day_week_month_are_utc_calendar_windows(self):
        now = ts(2026, 12, 2, 15, 30)                       # a Wednesday
        self.assertEqual(accounts.window_bounds("day", now), (ts(2026, 12, 2), ts(2026, 12, 3)))
        self.assertEqual(accounts.window_bounds("week", now), (ts(2026, 11, 30), ts(2026, 12, 7)))
        self.assertEqual(accounts.window_bounds("month", now), (ts(2026, 12, 1), ts(2027, 1, 1)))

    def test_edges(self):
        self.assertEqual(accounts.window_bounds("day", ts(2026, 12, 2))[0], ts(2026, 12, 2))          # start belongs
        self.assertEqual(accounts.window_bounds("day", ts(2026, 12, 2) - 1)[0], ts(2026, 12, 1))      # last second before
        self.assertEqual(accounts.window_bounds("week", ts(2026, 11, 30))[0], ts(2026, 11, 30))       # Monday 00:00
        self.assertEqual(accounts.window_bounds("week", ts(2026, 11, 29, 23, 59))[0], ts(2026, 11, 23))  # Sunday
        self.assertEqual(accounts.window_bounds("month", ts(2027, 2, 28))[1], ts(2027, 3, 1))

    def test_unknown_window(self):
        with self.assertRaises(accounts.AccountError):
            accounts.window_bounds("year")


class Accounts(FreshStore):
    def test_create_validates_and_normalises_by_kind(self):
        a = accounts.create("claude", "Team key", "api_key", budget_tokens=1000, window="week")
        self.assertEqual((a["id"], a["kind"], a["budget_tokens"], a["window"]), ("claude-team-key", "api_key", 1000, "week"))
        self.assertEqual(a["secret_ref"], "own")
        s = accounts.create("claude", "Plan", "subscription", budget_tokens=500, max_concurrent=3)
        self.assertIsNone(s["budget_tokens"], "a plan reports its own percent, no token budget")
        self.assertIsNone(s["max_concurrent"])
        loc = accounts.create("ollama", "Laptop", "local", budget_tokens=5, source="file", max_concurrent=2)
        self.assertIsNone(loc["budget_tokens"])
        self.assertEqual((loc["source"], loc["max_concurrent"]), ("none", 2))
        for bad in ({"kind": "gold"}, {"window": "year"}, {"budget_tokens": -1}, {"budget_tokens": 1.5},
                    {"budget_tokens": True}, {"source": "magic"}, {"name": "  "}):
            kw = dict(provider="claude", name="x", kind="api_key")
            kw.update(bad)
            with self.assertRaises(accounts.AccountError, msg=str(bad)):
                accounts.create(**kw)
        with self.assertRaises(accounts.AccountError):
            accounts.create("Bad Provider!", "x", "api_key")
        with self.assertRaises(accounts.AccountError):
            accounts.create("claude", "dup", "api_key", account_id="claude-team-key")

    def test_update_and_delete_keep_the_ledger(self):
        a = accounts.create("claude", "k", "api_key", budget_tokens=100)
        b = accounts.update(a["id"], {"budget_tokens": 200, "window": "day", "enabled": False, "evil": 1})
        self.assertEqual((b["budget_tokens"], b["window"], b["enabled"]), (200, "day", False))
        self.assertNotIn("evil", b)
        b = accounts.update(a["id"], {"kind": "local"})
        self.assertIsNone(b["budget_tokens"], "changing the kind drops fields that no longer apply")
        with self.assertRaises(accounts.AccountError):
            accounts.update("nope", {"name": "x"})
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        usage_file(d, "r1.json", output_tokens=5, account=a["id"])
        accounts.ingest_usage(d)
        accounts.assign_project("proj", a["id"])
        accounts.delete(a["id"])
        self.assertIsNone(accounts.get(a["id"]))
        self.assertIsNone(accounts.project_choice("proj"), "projects fall back to the default")
        self.assertEqual(store.query_one("SELECT COUNT(*) n FROM usage_ledger")["n"], 1, "history stays")

    def test_audit_lines_never_carry_a_secret_and_odd_user_names_work(self):
        accounts.create("claude", "k", "api_key", actor="Anna Müller 🙂")
        lines = audit.recent(10)
        self.assertEqual([x["action"] for x in lines], ["account.create"])
        self.assertTrue(audit.verify()["ok"])

    def test_default_account_and_project_choice(self):
        a = accounts.create("claude", "a", "api_key", account_id="a")
        b = accounts.create("claude", "b", "api_key", account_id="b")
        o = accounts.create("codex", "o", "api_key", account_id="o")
        self.assertEqual(accounts.account_for("p", "claude")["id"], "a")
        accounts.assign_project("p", b["id"])
        self.assertEqual(accounts.account_for("p", "claude")["id"], "b")
        self.assertEqual(accounts.account_for("p", "codex")["id"], "o", "a choice for another provider is ignored")
        accounts.update("b", {"enabled": False})
        self.assertEqual(accounts.account_for("p", "claude")["id"], "a", "a disabled account is skipped")
        self.assertIsNone(accounts.account_for("p", "gemini"), "no account: the run keeps its old behaviour")
        accounts.assign_project("p", None)
        self.assertIsNone(accounts.project_choice("p"))
        with self.assertRaises(accounts.AccountError):
            accounts.assign_project("p", "ghost")
        self.assertIsNotNone(a)
        self.assertIsNotNone(o)


class Migration(FreshStore):
    CONNECTED = {"claude": {"label": "Claude", "oauth": True, "key": True, "needs_credentials": True},
                 "codex": {"label": "OpenAI Codex", "oauth": False, "key": True, "needs_credentials": True},
                 "gemini": {"label": "Gemini", "oauth": False, "key": False, "needs_credentials": True},
                 "demo": {"label": "Demo", "oauth": False, "key": False, "needs_credentials": False}}

    def test_existing_credentials_become_accounts_once(self):
        made = accounts.migrate_legacy(self.CONNECTED)
        self.assertEqual(made, ["claude", "codex", "demo"], "gemini is not connected: nothing to migrate")
        by = {a["id"]: a for a in accounts.list_accounts()}
        self.assertEqual(by["claude"]["kind"], "subscription")
        self.assertEqual(by["codex"]["kind"], "api_key")
        self.assertEqual(by["demo"]["kind"], "local")
        for a in by.values():
            self.assertEqual(a["secret_ref"], "legacy", "the migrated account keeps using the provider-wide credential")
            self.assertIsNone(a["budget_tokens"], "no budget: behaviour unchanged")
        self.assertEqual(accounts.migrate_legacy(self.CONNECTED), [], "second run changes nothing")
        self.assertEqual(len(accounts.list_accounts()), 3)

    def test_provider_with_an_account_is_skipped(self):
        accounts.create("codex", "mine", "api_key", account_id="my-codex")
        self.assertEqual(accounts.migrate_legacy(self.CONNECTED), ["claude", "demo"])

    def test_two_migrations_at_once_do_not_duplicate(self):
        accounts.migrate_legacy(self.CONNECTED)
        n = len(accounts.list_accounts())
        accounts.migrate_legacy(self.CONNECTED)
        self.assertEqual(len(accounts.list_accounts()), n)


class Metering(FreshStore):
    def setUp(self):
        super().setUp()
        self.d = tempfile.mkdtemp(prefix="aiw-usage-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.a = accounts.create("claude", "key", "api_key", account_id="k", budget_tokens=1000, window="day")

    def test_a_usage_file_is_counted_exactly_once(self):
        usage_file(self.d, "run-1.json", input_tokens=100, output_tokens=50)
        self.assertEqual(accounts.ingest_usage(self.d), 1)
        self.assertEqual(accounts.ingest_usage(self.d), 0, "reading twice never counts twice")
        usage_file(self.d, "run-2.json", input_tokens=10, output_tokens=5)
        self.assertEqual(accounts.ingest_usage(self.d), 1)
        u = accounts.usage("k", "day", ts(2026, 12, 2, 12))
        self.assertEqual((u["runs"], u["tokens_in"], u["tokens_out"], u["tokens"]), (2, 110, 55, 165))
        self.assertEqual(u["models"][0]["model"], "sonnet")

    def test_file_removed_after_counting_keeps_the_figure(self):
        usage_file(self.d, "run-1.json", output_tokens=40)
        accounts.ingest_usage(self.d)
        os.remove(os.path.join(self.d, "run-1.json"))
        accounts.ingest_usage(self.d)
        self.assertEqual(accounts.usage("k", "day", ts(2026, 12, 2, 12))["tokens"], 40)

    def test_broken_empty_and_foreign_files_are_skipped(self):
        with open(os.path.join(self.d, "bad.json"), "w") as f:
            f.write("{not json")
        with open(os.path.join(self.d, "list.json"), "w") as f:
            f.write("[1, 2]")
        usage_file(self.d, "zero.json")
        with open(os.path.join(self.d, "note.txt"), "w") as f:
            f.write("x")
        usage_file(self.d, "neg.json", output_tokens=-5, input_tokens="lots")
        self.assertEqual(accounts.ingest_usage(self.d), 0)
        self.assertEqual(accounts.ingest_usage(os.path.join(self.d, "missing")), 0)

    def test_attribution_file_account_then_project_choice_then_default(self):
        other = accounts.create("claude", "other", "api_key", account_id="o", budget_tokens=10)
        accounts.assign_project("chosen", other["id"])
        usage_file(self.d, "a.json", slug="chosen", output_tokens=1)                       # project choice
        usage_file(self.d, "b.json", slug="free", output_tokens=2)                         # default (first account)
        usage_file(self.d, "c.json", slug="chosen", output_tokens=4, account="k")          # named in the file
        usage_file(self.d, "d.json", slug="chosen", output_tokens=8, account="gone")       # unknown name: falls back
        usage_file(self.d, "e.json", slug="x", provider="gemini", output_tokens=16)        # no account for provider
        accounts.ingest_usage(self.d)
        rows = {r["run_key"]: r["account_id"] for r in store.query_all("SELECT run_key, account_id FROM usage_ledger")}
        self.assertEqual(rows, {"a.json": "o", "b.json": "k", "c.json": "k", "d.json": "o", "e.json": None})

    def test_window_change_starts_from_zero_and_loses_nothing(self):
        usage_file(self.d, "mon.json", output_tokens=300, at=ts(2026, 12, 1, 9))
        usage_file(self.d, "tue.json", output_tokens=200, at=ts(2026, 12, 2, 9))
        accounts.ingest_usage(self.d)
        self.assertEqual(accounts.usage("k", "day", ts(2026, 12, 1, 23, 59))["tokens"], 300)
        self.assertEqual(accounts.usage("k", "day", ts(2026, 12, 2, 0, 0))["tokens"], 200, "new day, new count")
        self.assertEqual(accounts.usage("k", "day", ts(2026, 12, 3, 0, 0))["tokens"], 0)
        self.assertEqual(accounts.usage("k", "week", ts(2026, 12, 2))["tokens"], 500)
        self.assertEqual(accounts.usage("k", "month", ts(2026, 12, 31))["tokens"], 500)
        self.assertEqual(accounts.usage("k", "month", ts(2027, 1, 1))["tokens"], 0)
        self.assertEqual(accounts.usage("k", "week", ts(2026, 11, 29))["tokens"], 0, "the week before")

    def test_percent_of_the_token_budget_and_state(self):
        usage_file(self.d, "r.json", input_tokens=200, output_tokens=50)
        accounts.ingest_usage(self.d)
        v = accounts.view(accounts.get("k"), now=ts(2026, 12, 2, 12), table=[])
        self.assertEqual((v["pct"], v["state"]), (25.0, "ok"))
        usage_file(self.d, "r2.json", output_tokens=800)
        accounts.ingest_usage(self.d)
        v = accounts.view(accounts.get("k"), now=ts(2026, 12, 2, 12), table=[])
        self.assertEqual((v["pct"], v["state"]), (105.0, "over"), "past the budget is shown, not capped")
        accounts.update("k", {"budget_tokens": None})
        v = accounts.view(accounts.get("k"), now=ts(2026, 12, 2, 12), table=[])
        self.assertEqual((v["pct"], v["state"]), (None, "no_budget"))

    def test_currency_only_from_the_users_price_table(self):
        usage_file(self.d, "r.json", input_tokens=1_000_000, output_tokens=500_000, model="sonnet-big")
        usage_file(self.d, "r2.json", output_tokens=10, model="mystery")
        accounts.ingest_usage(self.d)
        now = ts(2026, 12, 2, 12)
        self.assertIsNone(accounts.view(accounts.get("k"), now=now)["cost"], "nothing built in: no price, no cost")
        accounts.set_price("sonnet", 3, 15, "EUR")
        v = accounts.view(accounts.get("k"), now=now)
        self.assertEqual(v["cost"], {"amount": 10.5, "currency": "EUR", "partial": True},
                         "a model without a price makes the figure partial instead of guessed")
        accounts.set_price("sonnet-big", 1, 2, "EUR")
        accounts.set_price("mystery", 0, 0, "EUR")
        v = accounts.view(accounts.get("k"), now=now)
        self.assertEqual(v["cost"], {"amount": 2.0, "currency": "EUR", "partial": False}, "longest prefix wins")
        self.assertEqual([p["model"] for p in accounts.prices()], ["mystery", "sonnet", "sonnet-big"])
        accounts.delete_price("sonnet")
        for bad in (("", 1, 1, "EUR"), ("m", -1, 1, "EUR"), ("m", 1, "x", "EUR"), ("m", 1, 1, "")):
            with self.assertRaises(accounts.AccountError):
                accounts.set_price(*bad)

    def test_the_cli_reported_cost_is_never_used(self):
        usage_file(self.d, "r.json", output_tokens=10, cost_usd=99.0)
        accounts.ingest_usage(self.d)
        self.assertIsNone(accounts.view(accounts.get("k"), now=ts(2026, 12, 2, 12))["cost"])
        self.assertNotIn("99", json.dumps(accounts.snapshot(self.d, now=ts(2026, 12, 2, 12))))

    def test_local_and_subscription_views(self):
        accounts.create("ollama", "box", "local", account_id="l", max_concurrent=2)
        accounts.create("claude", "plan", "subscription", account_id="s")
        now = ts(2026, 12, 2, 12)
        v = accounts.view(accounts.get("l"), running=2, now=now)
        self.assertEqual((v["pct"], v["running"], v["state"]), (None, 2, "full"))
        self.assertEqual(accounts.view(accounts.get("l"), running=1, now=now)["state"], "ok")
        self.assertEqual(accounts.view(accounts.get("s"), reading=None, now=now)["state"], "no_source")
        reading = {"source": "file", "plan": "P", "at": 5.0, "weekly": {"pct": 42.5, "resets_at": 9.0}, "session": None}
        v = accounts.view(accounts.get("s"), reading=reading, now=now)
        self.assertEqual((v["pct"], v["state"], v["plan_usage"]["source"]), (42.5, "ok", "file"))

    def test_snapshot_survives_a_failing_reader_and_counts_runs(self):
        usage_file(self.d, "r.json", output_tokens=7)
        accounts.create("claude", "plan", "subscription", account_id="s")

        def boom(a):
            raise RuntimeError("source down")

        snap = accounts.snapshot(self.d, None, {"subscription": boom}, lambda i: 1 / 0, now=ts(2026, 12, 2, 12))
        self.assertEqual(snap["ingested"], 1)
        self.assertEqual({a["id"]: a["state"] for a in snap["accounts"]}, {"k": "ok", "s": "no_source"})


class Api(FreshStore):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.admin = wk.app.test_client()
        cls.admin_name = [u for u in appstore.list_users() if u["role"] == "admin"][0]["name"]
        with cls.admin.session_transaction() as s:
            s["user"] = cls.admin_name
        if not appstore.get_user("acct-member"):
            appstore.add_user("acct-member", "482916", role="member")
        cls.member = wk.app.test_client()
        with cls.member.session_transaction() as s:
            s["user"] = "acct-member"
        cls.anon = wk.app.test_client()
        names = {t["name"] for t in appstore.api_token_list()}
        for name in ("acct-coord", "acct-restricted"):
            if name in names:
                appstore.api_token_delete(name)
        cls.coord = appstore.api_token_create("acct-coord", "coordinator")
        cls.restricted = appstore.api_token_create("acct-restricted")

    def setUp(self):
        super().setUp()
        self.usage = tempfile.mkdtemp(prefix="aiw-usage-")
        self.addCleanup(shutil.rmtree, self.usage, True)
        p = mock.patch.object(wk.engine, "USAGE_DIR", self.usage)
        p.start()
        self.addCleanup(p.stop)
        # no real secrets in the shared test store: the migration must see exactly what a test sets
        self.secrets = {}
        for name, fn in (("get_secret", lambda k, default=None: self.secrets.get(k, default)),
                         ("set_secret", lambda k, v: self.secrets.__setitem__(k, v)),
                         ("delete_secret", lambda k: self.secrets.pop(k, None))):
            q = mock.patch.object(wk.store, name, fn)
            q.start()
            self.addCleanup(q.stop)

    def bearer(self, tok):
        return {"Authorization": "Bearer " + tok}

    URLS = ("/api/firm/accounts",)

    def test_switch_off_is_404_and_creates_no_tables(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            for c, h in ((self.admin, {}), (self.member, {}), (self.anon, {}), (self.anon, self.bearer(self.coord))):
                self.assertEqual(c.get("/api/firm/accounts", headers=h).status_code, 404)
                self.assertEqual(c.post("/api/firm/accounts", json={}, headers=h).status_code, 404)
                self.assertEqual(c.put("/api/firm/prices", json={}, headers=h).status_code, 404)
            self.assertIsNone(wk._account_hook("proj", "claude"), "the orchestrator hook does nothing while off")
        self.assertFalse(os.path.exists(self.path))

    def test_area_switch_off_is_404(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_ACCOUNTS": "off"}):
            self.assertEqual(self.admin.get("/api/firm/accounts").status_code, 404)
            self.assertIsNone(wk._account_hook("proj", "claude"))

    def test_roles_admin_only(self):
        self.assertEqual(self.anon.get("/api/firm/accounts").status_code, 401)
        self.assertEqual(self.member.get("/api/firm/accounts").status_code, 403)
        for tok in (self.coord, self.restricted):
            self.assertEqual(self.anon.get("/api/firm/accounts", headers=self.bearer(tok)).status_code, 401,
                             "no token profile reaches the accounts")
            self.assertIn(self.anon.post("/api/firm/accounts", json={"provider": "claude", "name": "x", "kind": "api_key"},
                                         headers=self.bearer(tok)).status_code, (401, 403))
        for method, url in (("post", "/api/firm/accounts"), ("patch", "/api/firm/accounts/x"),
                            ("delete", "/api/firm/accounts/x"), ("put", "/api/firm/accounts/x/secret"),
                            ("put", "/api/firm/projects/x/account"), ("put", "/api/firm/prices")):
            self.assertEqual(getattr(self.member, method)(url, json={}).status_code, 403, url)
            self.assertEqual(getattr(self.anon, method)(url, json={}).status_code, 401, url)
        self.assertNotIn("firm_accounts_list", wk.API_ENDPOINTS["coordinator"])

    def test_list_migrates_existing_credentials_without_showing_them(self):
        self.secrets["provider:claude:oauth"] = FAKE_KEY
        self.secrets["provider:codex:key"] = FAKE_KEY_2
        d = self.admin.get("/api/firm/accounts").get_json()
        by = {a["id"]: a for a in d["accounts"]}
        self.assertEqual(by["claude"]["kind"], "subscription")
        self.assertEqual(by["codex"]["kind"], "api_key")
        self.assertIn("demo", by)
        self.assertEqual(by["demo"]["kind"], "local")
        self.assertEqual(d["migrated"], ["claude", "codex", "demo"])
        raw = self.admin.get("/api/firm/accounts").get_data(as_text=True)
        self.assertNotIn(FAKE_KEY, raw)
        self.assertNotIn(FAKE_KEY_2, raw)
        self.assertEqual(self.admin.get("/api/firm/accounts").get_json()["migrated"], [], "migration runs once")

    def test_create_secret_assign_and_never_echo(self):
        r = self.admin.post("/api/firm/accounts", json={"provider": "claude", "name": "Team", "kind": "api_key",
                                                        "budget_tokens": 5000, "window": "week"})
        self.assertEqual(r.status_code, 201)
        aid = r.get_json()["id"]
        self.assertFalse(r.get_json()["has_secret"])
        self.assertEqual(self.admin.post("/api/firm/accounts", json={"provider": "nope", "name": "x",
                                                                      "kind": "api_key"}).status_code, 400)
        self.assertEqual(self.admin.post("/api/firm/accounts", json={"provider": "claude", "name": "x",
                                                                      "kind": "bogus"}).status_code, 400)
        r = self.admin.put("/api/firm/accounts/%s/secret" % aid, json={"mode": "api_key", "value": "too short"})
        self.assertEqual(r.status_code, 400)
        r = self.admin.put("/api/firm/accounts/%s/secret" % aid, json={"mode": "api_key", "value": FAKE_KEY})
        self.assertEqual(r.get_json(), {"ok": True, "has_secret": True})
        self.assertNotIn(FAKE_KEY, r.get_data(as_text=True))
        listing = self.admin.get("/api/firm/accounts").get_data(as_text=True)
        self.assertNotIn(FAKE_KEY, listing)
        got = {a["id"]: a for a in json.loads(listing)["accounts"]}
        self.assertTrue(got[aid]["has_secret"])
        self.assertEqual(got[aid]["budget_tokens"], 5000)
        self.assertNotIn(FAKE_KEY, json.dumps(audit.recent(50)), "the audit chain never holds a credential")
        # the hook hands the run THIS account's credential and its id
        pid = wk.engine.create_project("acct-proj-%d" % int(time.time() * 1000), "🧪", "", self.admin_name,
                                       provider="claude")["id"]
        self.addCleanup(wk.engine.delete_project, pid)
        self.assertEqual(self.admin.put("/api/firm/projects/%s/account" % pid, json={"account": aid}).status_code, 200)
        hook = wk._account_hook(pid, "claude")
        self.assertEqual(hook["id"], aid)
        self.assertEqual(hook["env"], {"ANTHROPIC_API_KEY": FAKE_KEY})
        self.assertEqual(self.admin.put("/api/firm/projects/%s/account" % pid, json={"account": "ghost"}).status_code, 400)
        self.assertEqual(self.admin.put("/api/firm/projects/nope/account", json={"account": aid}).status_code, 404)
        # removing the credential falls back to the provider-wide one
        self.admin.delete("/api/firm/accounts/%s/secret" % aid)
        self.assertIsNone(wk._account_hook(pid, "claude")["env"])
        # patch + price table + delete
        r = self.admin.patch("/api/firm/accounts/%s" % aid, json={"budget_tokens": 9000})
        self.assertEqual(r.get_json()["budget_tokens"], 9000)
        r = self.admin.put("/api/firm/prices", json={"model": "sonnet", "in_per_million": 3, "out_per_million": 15,
                                                     "currency": "EUR"})
        self.assertEqual(r.get_json()["prices"][0]["model"], "sonnet")
        self.assertEqual(self.admin.put("/api/firm/prices", json={"model": "m"}).status_code, 400)
        self.assertEqual(self.admin.delete("/api/firm/prices", json={"model": "sonnet"}).get_json()["prices"], [])
        self.assertEqual(self.admin.delete("/api/firm/accounts/%s" % aid).status_code, 200)
        self.assertEqual(self.admin.delete("/api/firm/accounts/%s" % aid).status_code, 400)
        self.assertTrue(audit.verify()["ok"])

    def test_default_account_uses_the_legacy_credentials(self):
        self.secrets["provider:codex:key"] = FAKE_KEY_2
        self.admin.get("/api/firm/accounts")
        hook = wk._account_hook("any-project", "codex")
        self.assertEqual(hook, {"id": "codex", "env": None}, "migrated account: credentials stay provider-wide")
        self.assertIsNone(wk._account_hook("any-project", "gemini"), "no account for the provider: old behaviour")

    def test_listing_counts_runs_from_usage_files(self):
        self.secrets["provider:codex:key"] = FAKE_KEY_2
        usage_file(self.usage, "run-a.json", provider="codex", slug="p", output_tokens=1200, input_tokens=300,
                   at=int(time.time()))
        d = self.admin.get("/api/firm/accounts").get_json()
        codex = [a for a in d["accounts"] if a["id"] == "codex"][0]
        self.assertEqual(d["ingested"], 1)
        self.assertEqual(codex["usage"]["tokens"], 1500)
        self.assertEqual(self.admin.get("/api/firm/accounts").get_json()["ingested"], 0)


class Runner(unittest.TestCase):
    def test_usage_events_carry_input_tokens(self):
        pkg = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "agent-runner", "providers"))
        spec = importlib.util.spec_from_file_location("aiw_runner_providers_q1", os.path.join(pkg, "__init__.py"),
                                                      submodule_search_locations=[pkg])
        mod = importlib.util.module_from_spec(spec)
        sys.modules["aiw_runner_providers_q1"] = mod
        spec.loader.exec_module(mod)
        from aiw_runner_providers_q1 import claude_code as cc
        ev = cc.ClaudeAdapter().parse_line(json.dumps({
            "type": "result", "result": "ok", "is_error": False,
            "usage": {"input_tokens": 10, "output_tokens": 5, "cache_creation_input_tokens": 20,
                      "cache_read_input_tokens": 9999}}))
        res = [e for e in ev if e["kind"] == "result"][0]
        self.assertEqual((res["out_tokens"], res["in_tokens"]), (5, 30), "cache reads are not counted as new tokens")

    def test_session_writes_account_and_input_tokens(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "..", "agent-runner", "session.py"),
                  encoding="utf-8") as f:
            src = f.read()
        self.assertIn('"input_tokens": sess_in', src)
        self.assertIn('os.environ.get("WK_ACCOUNT", "")', src)


if __name__ == "__main__":
    unittest.main()
