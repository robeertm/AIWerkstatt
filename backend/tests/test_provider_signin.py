"""Guided subscription sign-in, format check, test call and expiry (provider_signin.py, agent-runner/signin.py).

Run: cd backend && python3 -m unittest tests.test_provider_signin

The provider CLI is replaced by tests/fixtures/fake_claude_cli.py, which prints what the real CLI prints (escape
sequences, cursor moves, a hyperlinked sign-in link, the paste prompt, the token or the refusal). The helper runs as a
child process (LocalLauncher) instead of a container. No network: the API-key check is a stub.
Secret stand-ins are assembled at run time, never written as one literal with a real key prefix.
"""
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from tests.test_firm_core import BACKEND, ROOT  # noqa: E402  (sets up the temporary data dirs)

import provider_signin as ps  # noqa: E402

FIXTURE = os.path.join(BACKEND, "tests", "fixtures", "fake_claude_cli.py")
HELPER = os.path.join(ROOT, "agent-runner", "signin.py")
SUB = "".join(["sk-", "ant-", "oat01-"])
API = "".join(["sk-", "ant-", "api03-"])
FAKE_TOKEN = SUB + "Tk" * 45 + "_-end"          # what the stand-in CLI prints for the code good#state
VAR = "".join(["CLAUDE_CODE_", "OAUTH_", "TOKEN"])  # the CLI's variable name, assembled so no line looks like a secret


def load_helper():
    spec = importlib.util.spec_from_file_location("aiw_signin_helper", HELPER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


helper = load_helper()


def fake_cli_dir():
    d = tempfile.mkdtemp(prefix="aiw-fakecli-")
    path = os.path.join(d, "claude")
    with open(path, "w", encoding="utf-8") as f:
        f.write("#!%s\n" % sys.executable)
        with open(FIXTURE, encoding="utf-8") as src:
            f.write(src.read())
    os.chmod(path, 0o755)
    return d, path


class MemStore:
    def __init__(self):
        self.d = {}

    def get_secret(self, k, default=None):
        return self.d.get(k, default)

    def set_secret(self, k, v):
        self.d[k] = v

    def delete_secret(self, k):
        self.d.pop(k, None)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def read_json(path):
    try:
        return json.loads(read(path))
    except (OSError, ValueError):
        return {}


def wait_for(fn, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("condition not reached within %.0f s" % timeout)


class Base(unittest.TestCase):
    def setUp(self):
        self.mem = MemStore()
        for name in ("get_secret", "set_secret", "delete_secret"):
            p = mock.patch.object(ps.store, name, getattr(self.mem, name))
            p.start()
            self.addCleanup(p.stop)
        self.cli_dir, self.cli = fake_cli_dir()
        self.addCleanup(shutil.rmtree, self.cli_dir, True)
        self.base = tempfile.mkdtemp(prefix="aiw-signin-")
        self.addCleanup(shutil.rmtree, self.base, True)


# ---------------------------------------------------------------- format check
class FormatCheck(unittest.TestCase):
    def test_subscription_token_and_api_key_are_told_apart(self):
        self.assertEqual(ps.classify("claude", SUB + "a" * 90), {"kind": "subscription", "use": "oauth",
                                                                 "length": len(SUB) + 90})
        self.assertEqual(ps.classify("claude", API + "b" * 90)["kind"], "api_key")
        self.assertEqual(ps.classify("claude", API + "b" * 90)["use"], "api_key")

    def test_wrong_things_are_named_and_never_usable(self):
        cases = {
            "".join(["sk-", "ant-", "ort01-"]) + "c" * 60: "refresh_token",
            "".join(["sk-", "ant-", "admin01-"]) + "c" * 60: "admin_key",
            "".join(["sk-", "proj-"]) + "d" * 60: "other_provider",
            "AIza" + "e" * 35: "other_provider",
            "Abc123def456ghi789jkl#state0987654321": "signin_code",
            "short": "too_short",
            "": "empty",
            "hello world this is not a key at all": "unknown",
        }
        for value, kind in cases.items():
            with self.subTest(kind=kind):
                got = ps.classify("claude", value)
                self.assertEqual(got["kind"], kind)
                self.assertIsNone(got["use"])

    def test_copy_mistakes_are_forgiven(self):
        tok = SUB + "x" * 40 + "y" * 40
        for pasted in ('export %s="%s"' % (VAR, tok), "  '%s'  \n" % tok,
                       tok[:50] + "\n" + tok[50:], "$env:%s = %s" % (VAR, tok),
                       "set %s=%s" % (VAR, tok)):
            with self.subTest(pasted=pasted[:30]):
                self.assertEqual(ps.clean(pasted), tok)
                self.assertEqual(ps.classify("claude", pasted)["kind"], "subscription")

    def test_other_providers(self):
        self.assertEqual(ps.classify("codex", "".join(["sk-", "proj-"]) + "a" * 40)["use"], "api_key")
        self.assertEqual(ps.classify("codex", API + "a" * 40)["kind"], "other_provider")
        self.assertEqual(ps.classify("gemini", "AIza" + "a" * 35)["use"], "api_key")
        self.assertEqual(ps.classify("gemini", "".join(["sk-", "x"]) + "a" * 40)["kind"], "other_provider")


# ---------------------------------------------------------------- stored credential, expiry
class Expiry(Base):
    def test_guided_token_ends_after_one_year_and_reminds_two_weeks_before(self):
        now = 1_800_000_000
        ps.save("claude", SUB + "a" * 90, by="admin", source="signin", now=now)
        v = ps.view("claude", now=now)
        self.assertEqual((v["kind"], v["expires_known"], v["days_left"], v["renew_soon"]), ("subscription", True, 365, False))
        self.assertFalse(ps.view("claude", now=now + ps.YEAR - 15 * 86400)["renew_soon"])
        self.assertTrue(ps.view("claude", now=now + ps.YEAR - 14 * 86400)["renew_soon"])
        late = ps.view("claude", now=now + ps.YEAR + 1)
        self.assertTrue(late["expired"])
        self.assertEqual(late["days_left"], 0)

    def test_pasted_token_end_is_marked_as_estimate(self):
        ps.save("claude", SUB + "a" * 90, by="admin", source="paste", now=1_800_000_000)
        self.assertFalse(ps.view("claude", now=1_800_000_000)["expires_known"])

    def test_one_credential_per_provider(self):
        ps.save("claude", API + "k" * 90, by="admin", source="paste")
        ps.save("claude", SUB + "s" * 90, by="admin", source="signin")
        self.assertIsNone(self.mem.get_secret("provider:claude:key"))
        self.assertEqual(ps.stored("claude")[0], "oauth")
        ps.save("claude", API + "k" * 90, by="admin", source="paste")
        self.assertIsNone(self.mem.get_secret("provider:claude:oauth"))
        self.assertEqual(ps.view("claude")["kind"], "api_key")
        self.assertIsNone(ps.view("claude")["expires_at"])

    def test_unusable_value_is_refused_and_nothing_stored(self):
        with self.assertRaises(ps.SigninError) as e:
            ps.save("claude", "".join(["sk-", "ant-", "ort01-"]) + "r" * 60, by="admin", source="paste")
        self.assertEqual(e.exception.code, "format:refresh_token")
        self.assertEqual(self.mem.d, {})

    def test_view_never_contains_the_value(self):
        tok = SUB + "q" * 90
        ps.save("claude", tok, by="admin", source="signin")
        self.assertNotIn(tok, json.dumps(ps.view("claude")))
        self.assertNotIn("q" * 30, json.dumps(ps.view("claude")))

    def test_legacy_token_without_metadata(self):
        self.mem.set_secret("provider:claude:oauth", SUB + "z" * 90)
        v = ps.view("claude")
        self.assertEqual((v["kind"], v["expires_at"], v["check"]["result"]), ("subscription", None, "not_checked"))


# ---------------------------------------------------------------- helper (agent-runner/signin.py)
class Helper(unittest.TestCase):
    def test_one_time_pad_round_trip_and_cipher_hides_the_token(self):
        key = os.urandom(320)
        cipher = helper.encrypt(FAKE_TOKEN, key.hex())
        self.assertNotIn("Tk" * 4, cipher)
        self.assertNotIn(FAKE_TOKEN.encode().hex(), cipher)
        self.assertEqual(ps._decrypt(cipher, key), FAKE_TOKEN)
        with self.assertRaises(ValueError):
            helper.encrypt(FAKE_TOKEN, os.urandom(8).hex())

    def test_link_and_token_are_found_in_real_terminal_output(self):
        raw = ("\x1b[1ABrowser didn't open?\x1b[23GUse the URL\r\n\x1b]8;id=x;https://claude.ai/oauth/authorize?ABC"
               "\x07\x1b[38;5;246mhttps://claude.ai/oauth/authorize?ABC\x1b[39m\x1b]8;;\x07\r\n")
        self.assertEqual(helper.URL_RE.search(helper.ANSI_RE.sub(" ", raw)).group(0),
                         "https://claude.ai/oauth/authorize?ABC")
        printed = "token:\r\n\x1b[1m%s\x1b[22m\r\nStore\x1b[7Gthis" % FAKE_TOKEN
        self.assertEqual(helper.find_token(printed).group(0), FAKE_TOKEN)   # never glued to "Store"

    def test_refusal_and_reasons(self):
        self.assertTrue(helper.refused("✘OAuth error: That code wasn't accepted.\r\n\r\nPressEnter toretry"))
        self.assertEqual(helper.classify_cli_error("OAuth error: That code wasn't accepted."), "invalid_code")
        self.assertEqual(helper.classify_cli_error("A Claude subscription is required"), "no_subscription")
        self.assertEqual(helper.classify_cli_error("Error: getaddrinfo ENOTFOUND"), "network")

    def test_probe_verdicts(self):
        def r(**kw):
            return json.dumps(dict({"type": "result"}, **kw))
        self.assertEqual(helper.probe_verdict(r(is_error=False, result="OK"), 0)["result"], "ok")
        self.assertEqual(helper.probe_verdict(r(is_error=True, api_error_status=401, result="OAuth access token is invalid"), 0)["result"], "invalid")
        self.assertEqual(helper.probe_verdict(r(is_error=True, api_error_status=401, result="OAuth token has expired"), 0)["result"], "expired")
        self.assertEqual(helper.probe_verdict(r(is_error=True, api_error_status=403, result="no access"), 0)["result"], "no_access")
        self.assertEqual(helper.probe_verdict(r(is_error=True, api_error_status=429, result="usage limit"), 0)["result"], "limited")
        self.assertEqual(helper.probe_verdict(r(is_error=True, api_error_status=400, result="Your credit balance is too low"), 0)["result"], "no_credit")
        self.assertEqual(helper.probe_verdict("not json at all: fetch failed", 1)["result"], "unreachable")
        tok = SUB + "w" * 60
        v = helper.probe_verdict(r(is_error=True, api_error_status=401, result="bad %s" % tok), 0)
        self.assertNotIn(tok, json.dumps(v))                          # a key in the CLI text is masked

    def test_helper_signin_against_stand_in_cli_prints_no_secret(self):
        cli_dir, cli = fake_cli_dir()
        self.addCleanup(shutil.rmtree, cli_dir, True)
        folder = tempfile.mkdtemp(prefix="aiw-helper-")
        self.addCleanup(shutil.rmtree, folder, True)
        key = os.urandom(320)
        env = {"PATH": os.environ.get("PATH", ""), "WK_SIGNIN_DIR": folder, "WK_SIGNIN_KEY": key.hex(),
               "CLAUDE_BIN": cli, "WK_SIGNIN_TIMEOUT": "30"}
        p = subprocess.Popen([sys.executable, "-I", HELPER], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        status = os.path.join(folder, "status.json")
        st = wait_for(lambda: read_json(status).get("state") == "open_link" and read_json(status))
        self.assertEqual(st["url"], "https://claude.ai/oauth/authorize?TESTLINK0123456789abcdef")
        with open(os.path.join(folder, "code"), "w") as f:
            f.write("  good#state \n")
        out, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(read_json(status)["state"], "done")
        result = os.path.join(folder, "result")
        self.assertEqual(stat.S_IMODE(os.stat(result).st_mode), 0o600)
        cipher = read(result)
        self.assertEqual(ps._decrypt(cipher, key), FAKE_TOKEN)
        self.assertNotIn(b"Tk" * 4, out + err)                        # container logs: state names only
        self.assertNotIn(b"TESTLINK", out + err)
        for name in os.listdir(folder):
            if name != "result":
                self.assertNotIn("Tk" * 4, read(os.path.join(folder, name)))


# ---------------------------------------------------------------- the flow manager
class Flow(Base):
    def flows(self, **kw):
        stored = []

        def on_token(user, pid, token, source):
            ps.save(pid, token, by=user, source=source)
            stored.append((user, source))

        launcher = ps.LocalLauncher(script=HELPER, cli=self.cli)
        f = ps.Flows(lambda: launcher, self.base, on_token, ttl=kw.get("ttl", 30), poll=0.05)
        self.addCleanup(lambda: [f.cancel(x["id"], x["user"]) for x in list(f._flows.values())])
        return f, stored

    def open_flow(self, f, user="ada"):
        start = f.start(user)
        self.assertEqual(start["state"], "starting")
        self.assertNotIn("url", start)
        return wait_for(lambda: f.get(start["id"], user)["state"] == "open_link" and f.get(start["id"], user))

    def test_happy_path_stores_token_and_cleans_up(self):
        f, stored = self.flows()
        st = self.open_flow(f)
        self.assertTrue(st["url"].startswith("https://claude.ai/oauth/authorize?"))
        f.submit_code(st["id"], "ada", "good#state")
        done = wait_for(lambda: f.get(st["id"], "ada")["state"] in ("connected", "failed") and f.get(st["id"], "ada"))
        self.assertEqual(done["state"], "connected")
        self.assertEqual(self.mem.get_secret("provider:claude:oauth"), FAKE_TOKEN)
        self.assertEqual(stored, [("ada", "signin")])
        self.assertTrue(ps.view("claude")["expires_known"])
        self.assertFalse(os.path.exists(os.path.join(self.base, st["id"])))   # folder gone
        self.assertNotIn("Tk" * 4, json.dumps(done))
        self.assertNotIn("url", done)

    def test_wrong_code_is_a_plain_reason(self):
        f, stored = self.flows()
        st = self.open_flow(f)
        f.submit_code(st["id"], "ada", "nope#nope")
        done = wait_for(lambda: f.get(st["id"], "ada")["state"] in ("connected", "failed") and f.get(st["id"], "ada"))
        self.assertEqual((done["state"], done["reason"]), ("failed", "invalid_code"))
        self.assertEqual(self.mem.d, {})

    def test_plan_without_code_access(self):
        f, _ = self.flows()
        st = self.open_flow(f)
        f.submit_code(st["id"], "ada", "nosub#x")
        done = wait_for(lambda: f.get(st["id"], "ada")["state"] == "failed" and f.get(st["id"], "ada"))
        self.assertEqual(done["reason"], "no_subscription")

    def test_flow_belongs_to_its_admin(self):
        f, _ = self.flows()
        st = self.open_flow(f, "ada")
        for call in (lambda: f.get(st["id"], "bob"), lambda: f.submit_code(st["id"], "bob", "good#state"),
                     lambda: f.cancel(st["id"], "bob")):
            with self.assertRaises(ps.SigninError) as e:
                call()
            self.assertEqual(e.exception.code, "not_found")
        with self.assertRaises(ps.SigninError) as e:
            f.start("bob")                                      # one sign-in at a time
        self.assertEqual(e.exception.code, "busy")
        self.assertEqual(f.get(st["id"], "ada")["state"], "open_link")

    def test_pasting_the_finished_token_or_an_api_key_into_the_code_box(self):
        f, stored = self.flows()
        st = self.open_flow(f)
        with self.assertRaises(ps.SigninError) as e:
            f.submit_code(st["id"], "ada", API + "a" * 90)
        self.assertEqual(e.exception.code, "code_is_api_key")
        tok = SUB + "p" * 90
        self.assertEqual(f.submit_code(st["id"], "ada", tok)["state"], "connected")
        self.assertEqual(stored, [("ada", "paste")])
        self.assertFalse(ps.view("claude")["expires_known"])

    def test_cancel_and_restart(self):
        f, _ = self.flows()
        st = self.open_flow(f)
        self.assertEqual(f.cancel(st["id"], "ada")["state"], "cancelled")
        self.assertFalse(os.path.exists(os.path.join(self.base, st["id"])))
        again = self.open_flow(f)                              # a new flow right away
        self.assertNotEqual(again["id"], st["id"])

    def test_no_launcher_means_unavailable(self):
        f = ps.Flows(lambda: None, self.base, lambda *a: None)
        self.assertFalse(f.available())
        with self.assertRaises(ps.SigninError) as e:
            f.start("ada")
        self.assertEqual(e.exception.code, "unavailable")

    def test_timeout(self):
        f, _ = self.flows(ttl=1)
        st = f.start("ada")
        done = wait_for(lambda: f.get(st["id"], "ada")["state"] == "failed" and f.get(st["id"], "ada"), timeout=40)
        self.assertEqual(done["reason"], "timeout")


# ---------------------------------------------------------------- test call
class Probe(Base):
    def probes(self, api_check=None):
        launcher = ps.LocalLauncher(script=HELPER, cli=self.cli)
        return ps.Probes(lambda: launcher, self.base, api_check=api_check or (lambda key: "ok"), poll=0.05)

    def run_probe(self, value, api_check=None):
        ps.save("claude", value, by="admin", source="paste")
        p = self.probes(api_check)
        self.assertEqual(p.start("claude"), "running")
        return wait_for(lambda: ps.view("claude")["check"]["result"] != "running" and ps.view("claude")["check"])

    def test_subscription_ok_through_the_cli(self):
        self.assertEqual(self.run_probe(SUB + "o" * 90)["result"], "ok")

    def test_expired_invalid_denied_limited(self):
        for suffix, result in (("EXPIRED", "expired"), ("BROKEN", "invalid"), ("DENIED", "no_access"), ("LIMIT", "limited")):
            with self.subTest(result=result):
                tok = SUB + "o" * 80 + suffix
                check = self.run_probe(tok)
                self.assertEqual(check["result"], result)
                self.assertNotIn(tok, json.dumps(self.mem.d.get("provider:claude:meta")))

    def test_expired_check_marks_the_credential_for_renewal(self):
        self.run_probe(SUB + "o" * 80 + "EXPIRED")
        v = ps.view("claude")
        self.assertTrue(v["expired"])
        self.assertTrue(v["renew_soon"])

    def test_api_key_uses_the_free_model_list(self):
        seen = []
        check = self.run_probe(API + "k" * 90, api_check=lambda key: seen.append(key) or "invalid")
        self.assertEqual(check["result"], "invalid")
        self.assertEqual(seen, [API + "k" * 90])

    def test_without_container_the_subscription_is_not_checked(self):
        ps.save("claude", SUB + "o" * 90, by="admin", source="paste")
        p = ps.Probes(lambda: None, self.base)
        p.start("claude")
        wait_for(lambda: ps.view("claude")["check"]["result"] != "running")
        self.assertEqual(ps.view("claude")["check"]["result"], "not_checked")

    def test_nothing_connected(self):
        with self.assertRaises(ps.SigninError):
            self.probes().start("claude")


# ---------------------------------------------------------------- replacing a key (test first, old one stays)
class Replace(Base):
    OLD = API + "o" * 90
    NEW = API + "n" * 90

    def setUp(self):
        super().setUp()
        ps.save("claude", self.OLD, by="admin", source="paste", now=1000)

    def probes(self, answer):
        return ps.Probes(lambda: None, self.base, api_check=lambda key: answer(key))

    def test_works_then_swaps_and_records_the_check_time(self):
        seen = []
        ok, result, cred = ps.replace("claude", self.NEW, by="admin2", probes=self.probes(lambda k: seen.append(k) or "ok"),
                                      now=2000)
        self.assertTrue(ok)
        self.assertEqual(result, "ok")
        self.assertEqual(seen, [self.NEW])                      # the NEW value was tested, not the stored one
        self.assertEqual(ps.stored("claude"), ("api_key", self.NEW))
        self.assertEqual(cred["check"], {"result": "ok", "at": 2000, "detail": ""})

    def test_wrong_key_keeps_the_old_one_untouched(self):
        before = dict(self.mem.d)
        ok, result, cred = ps.replace("claude", self.NEW, by="admin", probes=self.probes(lambda k: "invalid"), now=2000)
        self.assertFalse(ok)
        self.assertEqual(result, "invalid")
        self.assertEqual(self.mem.d, before)
        self.assertEqual(ps.stored("claude"), ("api_key", self.OLD))

    def test_unreachable_or_untestable_or_crashing_test_keeps_the_old_one(self):
        def boom(key):
            raise RuntimeError(key)
        for answer in (lambda k: "unreachable", lambda k: "not_checked", boom, lambda k: "nonsense"):
            with self.subTest():
                ok, result, _ = ps.replace("claude", self.NEW, by="admin", probes=self.probes(answer))
                self.assertFalse(ok)
                self.assertEqual(ps.stored("claude")[1], self.OLD)

    def test_a_used_up_plan_still_counts_as_a_working_key(self):
        ok, result, _ = ps.replace("claude", self.NEW, by="admin", probes=self.probes(lambda k: "limited"))
        self.assertTrue(ok)
        self.assertEqual(ps.view("claude")["check"]["result"], "limited")

    def test_bad_format_is_refused_before_any_test(self):
        called = []
        with self.assertRaises(ps.SigninError):
            ps.replace("claude", "short", by="admin", probes=self.probes(lambda k: called.append(k) or "ok"))
        self.assertEqual(called, [])

    def test_subscription_token_is_tested_through_the_cli_with_the_new_value(self):
        launcher = ps.LocalLauncher(script=HELPER, cli=self.cli)
        pr = ps.Probes(lambda: launcher, self.base, poll=0.05)
        ok, result, _ = ps.replace("claude", SUB + "o" * 80 + "BROKEN", by="admin", probes=pr)
        self.assertEqual((ok, result), (False, "invalid"))
        self.assertEqual(ps.stored("claude")[1], self.OLD)
        ok, result, cred = ps.replace("claude", SUB + "o" * 90, by="admin", probes=pr)
        self.assertEqual((ok, result), (True, "ok"))
        self.assertEqual(ps.stored("claude"), ("oauth", SUB + "o" * 90))
        self.assertIsNone(self.mem.d.get("provider:claude:key"))   # exactly one credential per provider

    def test_the_view_never_holds_the_value(self):
        _, _, cred = ps.replace("claude", self.NEW, by="admin", probes=self.probes(lambda k: "ok"))
        self.assertNotIn(self.NEW, json.dumps(cred))


# ---------------------------------------------------------------- the web routes
class Api(Base):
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
        if not appstore.get_user("signin-member"):
            appstore.add_user("signin-member", "482916", role="member")
        cls.member = wk.app.test_client()
        with cls.member.session_transaction() as s:
            s["user"] = "signin-member"

    def setUp(self):
        super().setUp()
        launcher = ps.LocalLauncher(script=HELPER, cli=self.cli)
        flows = ps.Flows(lambda: launcher, self.base, wk._signin_token, ttl=30, poll=0.05)
        probes = ps.Probes(lambda: launcher, self.base, api_check=lambda key: "ok", poll=0.05)
        for name, obj in (("SIGNIN", flows), ("PROBES", probes)):
            p = mock.patch.object(wk, name, obj)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [flows.cancel(x["id"], x["user"]) for x in list(flows._flows.values())])

    def test_replace_route_tests_first_and_keeps_the_old_key_on_failure(self):
        old = SUB + "o" * 90
        ps.save("claude", old, by="admin", source="paste")
        bad = SUB + "o" * 80 + "BROKEN"
        r = self.admin.post("/api/providers/claude/replace", json={"value": bad})
        self.assertEqual(r.status_code, 422, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual((body["code"], body["result"], body["kept"]), ("probe_failed", "invalid", True))
        self.assertNotIn(bad, r.get_data(as_text=True))
        self.assertEqual(ps.stored("claude"), ("oauth", old))
        good = SUB + "g" * 90
        r = self.admin.post("/api/providers/claude/replace", json={"value": good})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()["credential"]["check"]["result"], "ok")
        self.assertNotIn(good, r.get_data(as_text=True))
        self.assertEqual(ps.stored("claude"), ("oauth", good))
        self.assertIsNotNone(r.get_json()["credential"]["check"]["at"])

    def test_replace_route_rules(self):
        ps.save("claude", SUB + "o" * 90, by="admin", source="paste")
        self.assertEqual(self.member.post("/api/providers/claude/replace", json={"value": SUB + "x" * 90}).status_code, 403)
        r = self.admin.post("/api/providers/claude/replace", json={"value": "nope"})
        self.assertEqual((r.status_code, r.get_json()["code"]), (400, "format"))
        r = self.admin.post("/api/providers/claude/replace", json={"value": API + "x" * 90})   # per-use key: needs a yes
        self.assertEqual((r.status_code, r.get_json()["code"]), (400, "need_accept"))
        r = self.admin.post("/api/providers/codex/replace", json={"value": "sk-" + "x" * 40})
        self.assertEqual((r.status_code, r.get_json()["code"]), (409, "cannot_test"))
        self.assertEqual(self.admin.post("/api/providers/nope/replace", json={}).status_code, 404)

    def test_guided_sign_in_end_to_end(self):
        r = self.admin.post("/api/providers/claude/signin")
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        sid = r.get_json()["id"]
        st = wait_for(lambda: self.admin.get("/api/providers/claude/signin/%s" % sid).get_json()
                      if self.admin.get("/api/providers/claude/signin/%s" % sid).get_json()["state"] == "open_link" else None)
        self.assertIn("TESTLINK", st["url"])
        self.assertEqual(self.member.get("/api/providers/claude/signin/%s" % sid).status_code, 403)
        r = self.admin.post("/api/providers/claude/signin/%s/code" % sid, json={"code": "good#state"})
        self.assertEqual(r.status_code, 200)
        done = wait_for(lambda: (lambda d: d if d["state"] in ("connected", "failed") else None)(
            self.admin.get("/api/providers/claude/signin/%s" % sid).get_json()))
        self.assertEqual(done["state"], "connected")
        self.assertEqual(done["credential"]["kind"], "subscription")
        wait_for(lambda: ps.view("claude")["check"]["result"] == "ok")
        listing = self.admin.get("/api/providers").get_data(as_text=True)
        self.assertNotIn("Tk" * 4, listing)
        claude = [p for p in json.loads(listing)["providers"] if p["id"] == "claude"][0]
        self.assertTrue(claude["connected"])
        self.assertTrue(claude["signin"])
        self.assertEqual(claude["credential"]["check"]["result"], "ok")
        self.assertEqual(claude["credential"]["days_left"], 365)

    def test_api_key_pasted_as_subscription_needs_a_yes(self):
        key = API + "k" * 90
        r = self.admin.post("/api/providers/claude/credentials", json={"mode": "oauth", "value": key})
        self.assertEqual(r.status_code, 400)
        self.assertEqual((r.get_json()["kind"], r.get_json()["need_accept"]), ("api_key", True))
        self.assertEqual(self.mem.d, {})
        r = self.admin.post("/api/providers/claude/credentials", json={"mode": "oauth", "value": key, "accept_api_key": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["credential"]["kind"], "api_key")
        self.assertEqual(self.mem.get_secret("provider:claude:key"), key)

    def test_pasted_subscription_token_with_copy_mistakes(self):
        tok = SUB + "m" * 90
        r = self.admin.post("/api/providers/claude/credentials",
                            json={"mode": "api_key", "value": 'export %s="%s"\n' % (VAR, tok)})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(self.mem.get_secret("provider:claude:oauth"), tok)
        self.assertNotIn(tok, r.get_data(as_text=True))

    def test_refresh_token_is_refused_with_its_kind(self):
        r = self.admin.post("/api/providers/claude/credentials",
                            json={"mode": "oauth", "value": "".join(["sk-", "ant-", "ort01-"]) + "r" * 60})
        self.assertEqual((r.status_code, r.get_json()["kind"]), (400, "refresh_token"))

    def test_format_check_route_stores_nothing(self):
        r = self.admin.post("/api/providers/claude/check", json={"value": API + "a" * 90})
        self.assertEqual(r.get_json()["kind"], "api_key")
        self.assertEqual(self.mem.d, {})
        self.assertEqual(self.member.post("/api/providers/claude/check", json={"value": "x"}).status_code, 403)

    def test_probe_route_and_disconnect(self):
        self.admin.post("/api/providers/claude/credentials", json={"mode": "oauth", "value": SUB + "n" * 90})
        r = self.admin.post("/api/providers/claude/probe")
        self.assertEqual(r.status_code, 200)
        wait_for(lambda: ps.view("claude")["check"]["result"] not in ("running", "not_checked"))
        self.assertEqual(self.member.post("/api/providers/claude/probe").status_code, 403)
        self.assertEqual(self.admin.delete("/api/providers/claude/credentials").status_code, 200)
        self.assertEqual(self.mem.d, {})
        self.assertEqual(self.admin.post("/api/providers/claude/probe").status_code, 404)

    def test_members_cannot_start_a_sign_in(self):
        self.assertEqual(self.member.post("/api/providers/claude/signin").status_code, 403)

    def test_unknown_flow_is_404(self):
        self.assertEqual(self.admin.get("/api/providers/claude/signin/%s" % ("0" * 24)).status_code, 404)
        self.assertEqual(self.admin.get("/api/providers/claude/signin/%s" % ("z" * 24)).status_code, 404)   # not a flow id


if __name__ == "__main__":
    unittest.main()
