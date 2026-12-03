"""Notifier (N1): levels A-D, quiet hours, bundling, wash, adapters, event bridge, old hooks, entry mask, API.

Run: cd backend && python3 -m unittest tests.test_notify
"""
import calendar
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore  # noqa: E402  (sets up the temporary data dirs)

from firm import audit, events, notify, store, wash  # noqa: E402


def ts(y, mo, d, h=0, mi=0):
    return calendar.timegm((y, mo, d, h, mi, 0))


NOON = ts(2026, 12, 2, 12, 0)
NIGHT = ts(2026, 12, 2, 23, 30)
EARLY = ts(2026, 12, 2, 5, 30)
MORNING = ts(2026, 12, 3, 7, 5)


def _read(path):
    with open(path) as f:
        return f.read()


def fake_token(prefix="sk-"):
    # built at run time so the source never holds a complete credential look-alike
    return prefix + "Ab1" * 10


class Fake:
    """An adapter that records what would leave."""
    name = "fake"

    def __init__(self, fail=None):
        self.sent, self.fail = [], fail

    def send(self, title, text, level, source):
        if self.fail:
            raise notify.NotifyError(self.fail)
        self.sent.append((level, title, text, source))


class Secrets:
    """Dictionary instead of the web app's encrypted store."""

    def __init__(self):
        self.d = {}

    def get_secret(self, k, default=None):
        return self.d.get(k, default)

    def set_secret(self, k, v):
        self.d[k] = v

    def delete_secret(self, k):
        self.d.pop(k, None)


class Base(FreshStore):
    def setUp(self):
        super().setUp()
        self.secrets = Secrets()
        p = mock.patch.object(notify, "_secret_store", lambda: self.secrets)
        p.start()
        self.addCleanup(p.stop)
        self.ad = Fake()

    def configure(self, **kw):
        base = {"channel": "webhook"}
        base.update(kw)
        self.secrets.set_secret("notify:webhook_url", "https://hook.example/h/abc")
        return notify.save_settings(base)


class Levels(Base):
    def test_d_is_counted_not_stored(self):
        self.configure()
        r = notify.send("D", "tick", source="firm", now=NOON)
        self.assertEqual(r["state"], "counted")
        self.assertEqual(store.query_one("SELECT COUNT(*) AS n FROM notify_queue")["n"], 0)
        notify.send("D", "tick", source="firm", now=NOON + 5)
        self.assertEqual(notify.since(NOON - 10)["counted"], {"firm": 2})

    def test_c_waits_for_the_report_and_is_never_delivered(self):
        self.configure()
        notify.send("C", "later", "detail", source="x", now=NOON)
        self.assertEqual(notify.flush(NOON + 60, self.ad), "0 sent, 0 failed")
        self.assertEqual(self.ad.sent, [])
        self.assertEqual([n["title"] for n in notify.since(NOON - 1)["notices"]], ["later"])

    def test_a_goes_out_at_once(self):
        self.configure()
        notify.send("A", "red", "gate is red", source="release", now=NOON)
        notify.flush(NOON, self.ad)
        self.assertEqual(self.ad.sent, [("A", "red", "gate is red", "release")])
        notify.flush(NOON + 60, self.ad)
        self.assertEqual(len(self.ad.sent), 1, "a message is delivered once")

    def test_b_is_bundled_once_per_period(self):
        self.configure(bundle_hours=3)
        for i in range(3):
            notify.send("B", "n%d" % i, "d", source="s", now=NOON)
        notify.flush(NOON, self.ad)
        self.assertEqual(len(self.ad.sent), 1)
        lvl, title, text, src = self.ad.sent[0]
        self.assertEqual((lvl, src, title), ("B", "bundle", "3 notices"))
        for i in range(3):
            self.assertIn("n%d" % i, text)
        notify.send("B", "late", source="s", now=NOON + 600)
        notify.flush(NOON + 3600, self.ad)
        self.assertEqual(len(self.ad.sent), 1, "inside the bundle period nothing more leaves")
        notify.flush(NOON + 3 * 3600 + 1, self.ad)
        self.assertEqual(len(self.ad.sent), 2)

    def test_many_a_messages_become_one(self):
        self.configure()
        for i in range(5):
            notify.send("A", "a%d" % i, source="s", now=NOON)
        notify.flush(NOON, self.ad)
        self.assertEqual(len(self.ad.sent), 1)
        self.assertEqual(self.ad.sent[0][1], "5 notices")

    def test_channel_none_keeps_everything_for_the_report(self):
        notify.save_settings({"channel": "none"})
        r = notify.send("A", "red", source="x", now=NOON)
        self.assertEqual(r["state"], "report")
        self.assertEqual(notify.flush(NOON), "no channel")

    def test_bad_level_and_off_switch(self):
        with self.assertRaises(notify.Invalid):
            notify.send("Z", "x")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            self.assertEqual(notify.send("A", "x")["state"], "off")
            self.assertEqual(notify.flush(), "off")
            self.assertEqual(notify.run(), "off")


class Quiet(Base):
    def test_window_wraps_midnight(self):
        s = dict(notify.DEFAULTS)
        self.assertTrue(notify.in_quiet(NIGHT, s))
        self.assertTrue(notify.in_quiet(EARLY, s))
        self.assertFalse(notify.in_quiet(NOON, s))
        self.assertFalse(notify.in_quiet(ts(2026, 12, 2, 7, 0), s))
        self.assertTrue(notify.in_quiet(ts(2026, 12, 2, 6, 59), s))

    def test_time_zone_shifts_the_window(self):
        utc, berlin = dict(notify.DEFAULTS), dict(notify.DEFAULTS, tz="Europe/Berlin")
        late = ts(2026, 12, 2, 21, 30)      # 21:30 UTC = 22:30 in Berlin (winter)
        self.assertFalse(notify.in_quiet(late, utc))
        self.assertTrue(notify.in_quiet(late, berlin))
        morning = ts(2026, 12, 2, 6, 30)    # 06:30 UTC = 07:30 in Berlin
        self.assertTrue(notify.in_quiet(morning, utc))
        self.assertFalse(notify.in_quiet(morning, berlin))

    def test_a_is_held_during_quiet_hours_and_sent_after(self):
        self.configure()
        notify.send("A", "red", source="s", now=NIGHT)
        notify.flush(NIGHT, self.ad)
        self.assertEqual(self.ad.sent, [])
        self.assertEqual(notify.stats()["pending"], 1)
        notify.flush(MORNING, self.ad)
        self.assertEqual([m[1] for m in self.ad.sent], ["red"])

    def test_a_can_break_quiet_hours(self):
        self.configure(a_breaks_quiet=True)
        notify.send("A", "red", source="s", now=NIGHT)
        notify.flush(NIGHT, self.ad)
        self.assertEqual(len(self.ad.sent), 1)

    def test_b_never_leaves_during_quiet_hours(self):
        self.configure(a_breaks_quiet=True)
        notify.send("B", "n", source="s", now=NIGHT)
        notify.flush(NIGHT, self.ad)
        self.assertEqual(self.ad.sent, [])
        notify.flush(MORNING, self.ad)
        self.assertEqual(len(self.ad.sent), 1)

    def test_quiet_hours_can_be_switched_off(self):
        self.configure(quiet_enabled=False)
        notify.send("A", "red", source="s", now=NIGHT)
        notify.flush(NIGHT, self.ad)
        self.assertEqual(len(self.ad.sent), 1)


class Failure(Base):
    def test_retry_with_backoff_then_give_up(self):
        self.configure(quiet_enabled=False)
        notify.send("A", "red", source="s", now=NOON)
        bad = Fake(fail="the webhook answered HTTP 500")
        t = NOON
        for n in range(notify.MAX_ATTEMPTS):
            self.assertIn("1 failed", notify.flush(t, bad))
            t += 5 * 3600
        self.assertEqual(notify.stats()["failed"], 1)
        self.assertEqual(notify.stats()["last_error"], "the webhook answered HTTP 500")
        self.assertEqual(notify.flush(t, self.ad), "0 sent, 0 failed")

    def test_backoff_blocks_an_early_retry(self):
        self.configure()
        notify.send("A", "red", source="s", now=NOON)
        notify.flush(NOON, Fake(fail="x"))
        notify.flush(NOON + 10, self.ad)
        self.assertEqual(self.ad.sent, [])
        notify.flush(NOON + 61, self.ad)
        self.assertEqual(len(self.ad.sent), 1)

    def test_error_text_never_holds_the_address(self):
        url = "https://hook.example/h/abc"

        def boom(*a, **k):
            raise OSError("cannot reach %s via hook.example" % url)
        with self.assertRaises(notify.NotifyError) as cm:
            notify.Webhook(url, post=boom).send("t", "x", "A", "s")
        self.assertNotIn("abc", str(cm.exception))
        self.assertNotIn("hook.example", str(cm.exception))


class Wash(Base):
    def test_text_and_title_are_washed_before_they_are_stored(self):
        self.configure()
        tok = fake_token()
        notify.send("A", "key " + tok + "\nnext", "line one\nBearer abcdefghijklmnop1234\npassword=hunter22xyz", source="s", now=NOON)
        notify.flush(NOON, self.ad)
        level, title, text, _ = self.ad.sent[0]
        for out in (title, text):
            self.assertNotIn(tok, out)
            self.assertNotIn("abcdefghijklmnop1234", out)
            self.assertNotIn("hunter22xyz", out)
        self.assertNotIn("\n", title)
        self.assertIn("[redacted:", text)

    def test_wash_patterns(self):
        for raw in (fake_token("ghp_"), fake_token("sk-ant-"), "https://user:pw12345@host.example/x",
                    "https://h.example/x?token=abc12345", "-----BEGIN " + "PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----",
                    "a" * 5 + "0123456789abcdef" * 3):
            out = wash.clean("see " + raw + " ok")
            self.assertNotIn("pw12345", out)
            self.assertNotIn("abc12345", out)
            self.assertNotIn("0123456789abcdef", out)
            self.assertNotIn("Ab1Ab1Ab1", out)
        self.assertEqual(wash.clean("Release 1.2.3 of repo done"), "Release 1.2.3 of repo done")
        self.assertEqual(len(wash.clean("x" * 50, limit=10)), 10)


class Adapters(Base):
    class Resp:
        def __init__(self, code=200):
            self.status_code = code

    def test_webhook_posts_json_without_redirects(self):
        post = mock.Mock(return_value=self.Resp(204))
        notify.Webhook("https://hook.example/h", post).send("Title", "Body", "A", "src")
        args, kw = post.call_args
        self.assertEqual(args[0], "https://hook.example/h")
        self.assertEqual((kw["json"]["title"], kw["json"]["level"], kw["allow_redirects"]), ("Title", "A", False))
        self.assertTrue(kw["timeout"] <= 15)

    def test_webhook_refuses_on_http_error(self):
        with self.assertRaises(notify.NotifyError) as cm:
            notify.Webhook("https://hook.example/h", mock.Mock(return_value=self.Resp(500))).send("t", "x", "A", "s")
        self.assertIn("500", str(cm.exception))

    def test_push_sends_text_with_title_and_priority(self):
        post = mock.Mock(return_value=self.Resp(200))
        notify.Push("https://push.example/topic", post).send("Gate red", "details", "A", "s")
        args, kw = post.call_args
        self.assertEqual(kw["data"], b"details")
        self.assertEqual(kw["headers"]["Title"], b"Gate red")
        self.assertEqual(kw["headers"]["Priority"], "high")
        notify.Push("https://push.example/topic", post).send("t", "x", "B", "s")
        self.assertEqual(post.call_args[1]["headers"]["Priority"], "default")

    def test_smtp_builds_a_safe_message(self):
        sent = []

        class Srv:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def starttls(self, context=None):
                sent.append("tls")

            def login(self, u, p):
                sent.append(("login", u, p))

            def send_message(self, m):
                sent.append(m)
        s = dict(notify.DEFAULTS, channel="smtp", smtp_host="mail.example", smtp_from="a@x.example", smtp_to="b@y.example",
                 smtp_user="u")
        notify.Smtp(s, "pw", lambda h, p, sec: Srv()).send("Subject\r\nBcc: evil@z.example", "text", "A", "s")
        self.assertEqual(sent[0], "tls")
        self.assertEqual(sent[1], ("login", "u", "pw"))
        m = sent[2]
        self.assertNotIn("\n", m["Subject"])
        self.assertIsNone(m["Bcc"])
        self.assertEqual(m["To"], "b@y.example")

    def test_adapter_choice_needs_the_credentials(self):
        s = dict(notify.DEFAULTS, channel="webhook")
        self.assertIsNone(notify.adapter(s, secret=lambda n: ""))
        self.assertIsInstance(notify.adapter(s, secret=lambda n: "https://h.example/x"), notify.Webhook)
        self.assertIsNone(notify.adapter(dict(notify.DEFAULTS), secret=lambda n: "x"))


class Settings(Base):
    def test_defaults_and_validation(self):
        self.assertEqual(notify.settings()["channel"], "none")
        for bad in ({"channel": "pigeon"}, {"quiet_start": "25:00"}, {"tz": "Mars/Base"}, {"bundle_hours": 0},
                    {"nope": 1}, {"smtp_to": "not-a-mail"}, {"base_url": "ftp://x"}, {"base_url": "https://u:p@h.example"},
                    {"levels": {"a b": "A"}}, {"levels": {"x.y": "Q"}}, {"quiet_enabled": "yes"}, "text"):
            with self.assertRaises(notify.Invalid, msg=bad):
                notify.save_settings(bad)

    def test_channel_needs_its_data_first(self):
        with self.assertRaises(notify.Invalid):
            notify.save_settings({"channel": "webhook"})
        with self.assertRaises(notify.Invalid):
            notify.save_settings({"channel": "smtp"})
        self.secrets.set_secret("notify:push_url", "https://push.example/t")
        self.assertEqual(notify.save_settings({"channel": "push"})["channel"], "push")

    def test_partial_update_keeps_the_rest(self):
        notify.save_settings({"report_time": "06:15", "tz": "Europe/Berlin"})
        notify.save_settings({"lang": "de"})
        s = notify.settings()
        self.assertEqual((s["report_time"], s["tz"], s["lang"]), ("06:15", "Europe/Berlin", "de"))

    def test_secret_mask_is_write_only(self):
        notify.set_secret("webhook_url", "https://hook.example/h/SECRETPART")
        self.assertTrue(notify.has_secret("webhook_url"))
        view = json.dumps(notify.public_view())
        self.assertNotIn("SECRETPART", view)
        self.assertEqual(notify.public_view()["secrets"], {"webhook_url": True, "push_url": False, "smtp_password": False})
        notify.delete_secret("webhook_url")
        self.assertFalse(notify.has_secret("webhook_url"))
        for name, bad in (("webhook_url", "javascript:alert(1)"), ("webhook_url", "https://u:p@h.example"),
                          ("push_url", "http://x y"), ("smtp_password", ""), ("smtp_password", "a\nb")):
            with self.assertRaises(notify.Invalid, msg=(name, bad)):
                notify.set_secret(name, bad)
        with self.assertRaises(notify.Invalid):
            notify.set_secret("other", "x")


class EventBridge(Base):
    def test_first_round_skips_history_then_maps_levels(self):
        self.configure()
        events.emit("release.train.red", {"repo": "r"})
        self.assertEqual(notify.dispatch_events(NOON), "cursor set")
        events.emit("release.train.red", {"repo": "app", "version": "1.2.3"})
        events.emit("release.train.published", {"repo": "app", "version": "1.2.3"})
        events.emit("release.train.green", {"repo": "app"})
        events.emit("some.job.failed", {"error": "boom"})
        events.emit("firm.worker.started", {})
        self.assertEqual(notify.dispatch_events(NOON), "5 events")
        rows = {r["title"]: r["level"] for r in store.query_all("SELECT title, level FROM notify_queue")}
        self.assertEqual(rows, {"Release gate is red": "A", "Release published": "B", "Release gate is green": "C",
                                "Something failed": "A"})
        self.assertEqual(notify.since(NOON - 1)["counted"], {"firm": 1})
        self.assertEqual(notify.dispatch_events(NOON), "0 events")

    def test_it_does_not_claim_events_for_other_readers(self):
        self.configure()
        notify.dispatch_events(NOON)
        events.emit("book.deadlines", {"count": 2})
        notify.dispatch_events(NOON)
        self.assertEqual(len(events.claim("chief")), 1)

    def test_level_override_and_german_titles(self):
        self.configure(lang="de", levels={"release.train.green": "A"})
        notify.dispatch_events(NOON)
        events.emit("release.train.green", {"repo": "app"})
        notify.dispatch_events(NOON)
        r = store.query_one("SELECT title, level, text FROM notify_queue")
        self.assertEqual((r["level"], r["title"]), ("A", "Freigabe-Prüfung ist grün"))
        self.assertIn("repo=app", r["text"])

    def test_run_does_both_steps(self):
        self.configure()
        with mock.patch.object(notify, "adapter", return_value=self.ad):
            notify.run(NOON)
            events.emit("release.train.red", {"repo": "app"})
            notify.run(NOON)
        self.assertEqual([m[1] for m in self.ad.sent], ["Release gate is red"])


class OldHooks(Base):
    def hook(self, path):
        code = "import sys;open(%r,'w').write(sys.stdin.read())" % path
        return json.dumps([sys.executable, "-c", code])

    def test_command_hook_unchanged_without_notifier_channel(self):
        out = os.path.join(tempfile.mkdtemp(prefix="aiw-hook-"), "t.txt")
        self.addCleanup(lambda: os.path.exists(out) and os.remove(out))
        self.assertTrue(notify.deliver("hello text", "AIWERKSTATT_REVIEW_NOTIFY", raw=self.hook(out)))
        self.assertEqual(_read(out), "hello text")
        self.assertTrue(notify.deliver("x", "AIWERKSTATT_REVIEW_NOTIFY", raw=""))
        self.assertFalse(notify.deliver("x", "AIWERKSTATT_REVIEW_NOTIFY", raw="not json"))
        self.assertFalse(notify.deliver("x", "AIWERKSTATT_REVIEW_NOTIFY", raw=json.dumps([sys.executable, "-c", "raise SystemExit(3)"])))

    def test_with_a_channel_the_text_goes_through_the_notifier(self):
        self.configure()
        out = os.path.join(tempfile.mkdtemp(prefix="aiw-hook-"), "t.txt")
        self.assertTrue(notify.deliver("Gate is red\nmore", "AIWERKSTATT_REVIEW_NOTIFY", source="review", raw=self.hook(out)))
        self.assertFalse(os.path.exists(out), "the old command is not run as well")
        r = store.query_one("SELECT level, title, state, source FROM notify_queue")
        self.assertEqual((r["level"], r["title"], r["state"], r["source"]), ("A", "Gate is red", "pending", "review"))

    def test_switch_off_is_exactly_the_old_behaviour(self):
        out = os.path.join(tempfile.mkdtemp(prefix="aiw-hook-"), "t.txt")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": ""}):
            self.assertTrue(notify.deliver("plain", "AIWERKSTATT_PLAN_NOTIFY", raw=self.hook(out)))
        self.assertEqual(_read(out), "plain")

    def test_review_flow_and_plan_script_use_the_single_entry(self):
        import review_flow
        out = os.path.join(tempfile.mkdtemp(prefix="aiw-hook-"), "r.txt")
        self.assertTrue(review_flow.notify("from review", raw=self.hook(out)))
        self.assertEqual(_read(out), "from review")
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        sys.path.insert(0, os.path.join(root, "scripts", "chain"))
        try:
            import projectplan
        finally:
            sys.path.pop(0)
        out2 = os.path.join(os.path.dirname(out), "p.txt")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "", "AIWERKSTATT_PLAN_NOTIFY": self.hook(out2)}):
            self.assertTrue(projectplan.notify_command("from plan"))
        self.assertEqual(_read(out2), "from plan")


class Api(Base):
    @classmethod
    def setUpClass(cls):
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.wk, cls.appstore = wk, appstore
        for name, role in (("nt-admin", "admin"), ("nt-member", "member")):
            if not appstore.get_user(name):
                appstore.add_user(name, "482916", role=role)

    def setUp(self):
        super().setUp()
        p = mock.patch.object(notify, "_secret_store", lambda: self.appstore)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: [self.appstore.delete_secret(notify.SECRET_PREFIX + n) for n in notify.SECRETS])
        self.clients = {}
        for who in ("admin", "member"):
            c = self.wk.app.test_client()
            with c.session_transaction() as s:
                s["user"] = "nt-" + who
            self.clients[who] = c

    def test_access(self):
        anon = self.wk.app.test_client()
        self.assertEqual(anon.get("/api/firm/notify").status_code, 401)
        self.assertEqual(self.clients["member"].get("/api/firm/notify").status_code, 403)
        self.assertEqual(self.clients["member"].put("/api/firm/notify", json={}).status_code, 403)
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_NOTIFY": "off"}):
            self.assertEqual(self.clients["admin"].get("/api/firm/notify").status_code, 404)

    def test_settings_and_mask_roundtrip_never_echo_the_secret(self):
        a = self.clients["admin"]
        url = "https://hook.example/h/TOPSECRETPART"
        r = a.put("/api/firm/notify", json={"channel": "webhook"})
        self.assertEqual(r.status_code, 400)
        r = a.put("/api/firm/notify/secret/webhook_url", json={"value": url})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.get_json()), {"ok", "fingerprint"})
        self.assertRegex(r.get_json()["fingerprint"], r"^[0-9a-f]{4}…[0-9a-f]{4}$")
        self.assertNotIn("TOPSECRETPART", r.get_data(as_text=True))
        self.assertEqual(a.get("/api/firm/notify").get_json()["secrets"]["webhook_url"], True)
        r = a.put("/api/firm/notify", json={"channel": "webhook", "quiet_start": "21:00"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["settings"]["quiet_start"], "21:00")
        r = a.get("/api/firm/notify")
        self.assertNotIn("TOPSECRETPART", r.get_data(as_text=True))
        if audit.enabled():
            lines = json.dumps([dict(x) for x in store.query_all("SELECT * FROM audit_log")])
            self.assertNotIn("TOPSECRETPART", lines)
            self.assertIn("notify.secret", lines)
        self.assertEqual(a.put("/api/firm/notify", json={"bundle_hours": 99}).status_code, 400)
        self.assertEqual(a.put("/api/firm/notify/secret/other", json={"value": "x"}).status_code, 400)
        r = a.delete("/api/firm/notify/secret/webhook_url")
        self.assertEqual(r.get_json()["secrets"]["webhook_url"], False)

    def test_test_message_reports_the_result(self):
        a = self.clients["admin"]
        self.assertEqual(a.post("/api/firm/notify/test").status_code, 502)
        with mock.patch.object(notify, "adapter", return_value=self.ad):
            r = a.post("/api/firm/notify/test")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.ad.sent[0][1], "Test message")
        with mock.patch.object(notify, "adapter", return_value=Fake(fail="down")):
            r = a.post("/api/firm/notify/test")
        self.assertEqual((r.status_code, r.get_json()["message"]), (502, "down"))


if __name__ == "__main__":
    unittest.main()
