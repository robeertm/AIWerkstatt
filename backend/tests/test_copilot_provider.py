"""GitHub Copilot as a provider (docs/providers-copilot.md): run adapter + bridge, guided device-code sign-in, test call,
monthly allowance (plan files, accounts, quota controller), company network settings and the web routes.

Run: cd backend && python3 -m unittest tests.test_copilot_provider

The Copilot CLI is replaced by tests/fixtures/fake_copilot_cli.py, which prints what the real CLI prints for the parts the
app uses (device code lines, JSONL events of its documented schema, the usage file). No network, no real account.
Secret stand-ins are assembled at run time, never written as one literal with a real token prefix.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
import uuid
from unittest import mock

from tests.test_firm_core import BACKEND, ROOT, FreshStore  # noqa: E402  (sets up the temporary data dirs)

import planlimit  # noqa: E402
import provider_signin as ps  # noqa: E402
import runner_network  # noqa: E402
from firm import accounts as facc  # noqa: E402
from providers import copilot as backend_copilot, get_spec  # noqa: E402

FIXTURE = os.path.join(BACKEND, "tests", "fixtures", "fake_copilot_cli.py")
HELPER = os.path.join(ROOT, "agent-runner", "signin.py")
RUNNER = os.path.join(ROOT, "agent-runner")
BRIDGE = os.path.join(RUNNER, "providers", "copilot.py")
SESSION = os.path.join(RUNNER, "session.py")
OAUTH = "".join(["gh", "o_"])
PAT = "".join(["github", "_pat_"])
CLASSIC = "".join(["gh", "p_"])
FAKE_TOKEN = OAUTH + "Fk" * 18                     # what the stand-in CLI stores after its device-code sign-in
TOKEN_VAR = "".join(["COPILOT_", "GITHUB_", "TOKEN"])


def _load_runner():
    """agent-runner/providers as its own package (the backend has a package called ``providers`` too), then
    agent-runner/copilot_signin.py bound to it."""
    pkg = os.path.join(RUNNER, "providers")
    spec = importlib.util.spec_from_file_location("aiw_cp_providers", os.path.join(pkg, "__init__.py"),
                                                  submodule_search_locations=[pkg])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["aiw_cp_providers"] = mod
    spec.loader.exec_module(mod)
    cp = sys.modules["aiw_cp_providers.copilot"]
    saved = {k: sys.modules.get(k) for k in ("providers", "providers.copilot")}
    sys.modules["providers"], sys.modules["providers.copilot"] = mod, cp
    try:
        s = importlib.util.spec_from_file_location("aiw_copilot_signin", os.path.join(RUNNER, "copilot_signin.py"))
        signin = importlib.util.module_from_spec(s)
        s.loader.exec_module(signin)
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    return cp, signin


cp, csignin = _load_runner()


def fake_cli(settings=None):
    """The stand-in CLI as an executable called ``copilot`` in its own folder, with its switches next to it."""
    d = tempfile.mkdtemp(prefix="aiw-fakecopilot-")
    path = os.path.join(d, "copilot")
    with open(path, "w", encoding="utf-8") as f:
        f.write("#!%s\n" % sys.executable)
        with open(FIXTURE, encoding="utf-8") as src:
            f.write(src.read())
    os.chmod(path, 0o755)
    log = os.path.join(d, "argv.jsonl")
    with open(os.path.join(d, "fake_copilot.json"), "w", encoding="utf-8") as f:
        json.dump(dict({"FAKE_COPILOT_ARGV_LOG": log}, **(settings or {})), f)
    return d, path, log


def set_fake(d, **settings):
    p = os.path.join(d, "fake_copilot.json")
    with open(p, encoding="utf-8") as f:
        cur = json.load(f)
    cur.update(settings)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cur, f)


def calls(log):
    try:
        with open(log, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    except OSError:
        return []


def wait_for(fn, timeout=25.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("condition not reached within %.0f s" % timeout)


def fake_events(mode="ok"):
    """The JSONL lines the stand-in prints for one prompt, plus the result line the bridge adds."""
    d, path, _log = fake_cli({"FAKE_COPILOT_MODE": mode})
    try:
        usage = os.path.join(d, "u.json")
        r = subprocess.run([path, "-p", "hello", "--session-id", "s-1", "--usage-output-file", usage],
                           capture_output=True, text=True, timeout=30)
        lines = [x for x in r.stdout.splitlines() if x.strip()]
        res = {"type": cp.RESULT_TYPE, "exitCode": r.returncode, "stderr": r.stderr}
        res.update(cp.read_usage(usage))
        return lines + [json.dumps(res)]
    finally:
        shutil.rmtree(d, True)


# ================================================================ run adapter (agent-runner/providers/copilot.py)
class Adapter(unittest.TestCase):
    def ctx(self, **kw):
        return types.SimpleNamespace(**dict({"model": "copilot-auto", "effort": "", "resume_id": "", "read_only": False,
                                             "allowed_tools": ""}, **kw))

    def test_bridge_argv_keeps_the_session_and_maps_the_model(self):
        a = cp.CopilotAdapter()
        argv = a.build_argv(self.ctx(effort="high"))
        self.assertEqual(argv[1], os.path.abspath(BRIDGE))
        self.assertEqual(argv[argv.index("--model") + 1], "auto")            # copilot-auto -> GitHub picks
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        uuid.UUID(argv[argv.index("--session-id") + 1])
        sid = str(uuid.uuid4())
        argv = a.build_argv(self.ctx(resume_id=sid, model="gpt-x.1"))
        self.assertEqual((argv[argv.index("--session-id") + 1], argv[argv.index("--model") + 1]), (sid, "gpt-x.1"))
        self.assertEqual(a.build_argv(self.ctx(resume_id="../evil"))[3] != "../evil", True)
        for m in ("auto", "", "bad model; rm"):
            self.assertEqual(cp.cli_model(m), "auto")
        with self.assertRaises(RuntimeError):
            a.build_argv(self.ctx(read_only=True))

    def test_message_is_one_json_line(self):
        raw = cp.CopilotAdapter().encode_user_message("Hi\nthere")
        self.assertTrue(raw.endswith(b"\n"))
        self.assertEqual(json.loads(raw), {"type": "user", "text": "Hi\nthere"})
        self.assertIsNone(cp.CopilotAdapter().compact_message())

    def test_a_good_prompt_becomes_activity_context_plan_and_one_result(self):
        a = cp.CopilotAdapter()
        evs = [e for line in fake_events("ok") for e in a.parse_line(line)]
        kinds = [e["kind"] for e in evs]
        self.assertEqual(kinds.count("result"), 1)
        self.assertEqual(kinds[-1], "result")
        res = evs[-1]
        self.assertFalse(res["error"])
        self.assertTrue(res["text"].startswith("Done: hello"))
        self.assertEqual((res["in_tokens"], res["out_tokens"], res["ai_credits"], res["cost"]), (1200, 80, 2.5, 0.0))
        self.assertEqual(res["models"], ["gpt-test-mini"])
        ctx = [e for e in evs if e["kind"] == "ctx"][0]
        self.assertEqual((ctx["tokens"], ctx["window"]), (4200, 128000))
        plan = [e for e in evs if e["kind"] == "plan"][0]["monthly"]
        self.assertEqual((plan["entitlement"], plan["consumed"], plan["unit"]), (1000.0, 250.5, "ai_credits"))
        self.assertEqual(plan["cycle_start"], 1796083200)                     # 2026-12-01 00:00 UTC
        tool = [e for e in evs if e.get("act") == "tool"][0]
        self.assertIn("ls", tool["text"])
        # the next prompt starts with clean counters
        res2 = [e for line in fake_events("ok") for e in a.parse_line(line)][-1]
        self.assertEqual(res2["in_tokens"], 1200)

    def test_refusals_get_a_plain_reason_and_used_up_pauses(self):
        expect = {"policy": "policy", "sso": "sso", "seat": "no_seat", "auth": "invalid", "rate": "limited"}
        for mode, reason in expect.items():
            with self.subTest(mode=mode):
                a = cp.CopilotAdapter()
                res = [e for line in fake_events(mode) for e in a.parse_line(line)][-1]
                self.assertEqual((res["error"], res["api_error"], res["reason"], res["limited"]), (True, True, reason, False))
        a = cp.CopilotAdapter()
        res = [e for line in fake_events("quota") for e in a.parse_line(line)][-1]
        self.assertEqual((res["error"], res["limited"], res["reset"]), (True, True, 4102444800))
        a = cp.CopilotAdapter()
        res = [e for line in fake_events("crash") for e in a.parse_line(line)][-1]
        self.assertEqual((res["error"], res["reason"]), (True, "cli_exit"))
        self.assertIn("internal failure", res["text"])

    def test_error_texts_and_stderr_never_carry_a_token(self):
        a = cp.CopilotAdapter()
        tok = OAUTH + "S" * 36
        a.parse_line(json.dumps({"type": "session.error", "data": {"errorType": "authentication",
                                                                    "message": "token %s expired" % tok}}))
        res = a.parse_line(json.dumps({"type": cp.RESULT_TYPE, "exitCode": 1, "stderr": "x " + tok}))[0]
        self.assertEqual(res["reason"], "expired")
        self.assertNotIn(tok, json.dumps(res))
        self.assertNotIn(PAT + "A" * 30, cp.mask("a " + PAT + "A" * 30))

    def test_quota_reading_only_uses_reported_numbers(self):
        self.assertIsNone(cp.quota_reading({}))
        self.assertIsNone(cp.quota_reading({"unit": "ai_credits", "accessState": "allowed"}))
        only_month = cp.quota_reading({"unit": "ai_credits", "monthlyUsage": {"state": "available", "consumedQuantity": 12,
                                                                              "unit": "ai_credits"}})
        self.assertEqual(only_month["month_consumed"], 12.0)
        self.assertNotIn("entitlement", only_month)
        unl = cp.quota_reading({"quantityKind": "authoritative_budget", "budgetMetadata": {"unlimited": True,
                                                                                            "entitlement": 5}})
        self.assertTrue(unl["unlimited"])
        self.assertNotIn("entitlement", unl)
        denied = cp.quota_reading({"accessState": "denied"})
        self.assertEqual(denied["access"], "denied")

    def test_prompt_flags(self):
        argv = cp.prompt_argv("copilot", "do it", "sid-1234", "auto", "high", "/tmp/u.json", env={})
        for flag in ("--output-format", "--allow-all", "--no-ask-user", "--no-auto-update", "--disable-builtin-mcps",
                     "--usage-output-file"):
            self.assertIn(flag, argv)
        self.assertIn("--secret-env-vars=%s,GH_TOKEN,GITHUB_TOKEN" % TOKEN_VAR, argv)
        self.assertEqual(argv[argv.index("--reasoning-effort") + 1], "high")
        self.assertNotIn("--max-ai-credits", argv)
        self.assertNotIn("--max-ai-credits", cp.prompt_argv("c", "p", "s", "auto", "", "u", env={"WK_MAX_AI_CREDITS": "29"}))
        capped = cp.prompt_argv("c", "p", "s", "auto", "", "u", env={"WK_MAX_AI_CREDITS": "120",
                                                                  "AIWERKSTATT_COPILOT_GITHUB_MCP": "1"})
        self.assertEqual(capped[capped.index("--max-ai-credits") + 1], "120")
        self.assertNotIn("--disable-builtin-mcps", capped)

    def test_usage_file(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "u.json")
        with open(p, "w") as f:
            json.dump({"totalNanoAiu": 1_250_000_000, "totalPremiumRequestCost": 2}, f)
        self.assertEqual(cp.read_usage(p), {"aiCredits": 1.25, "premiumRequests": 2})
        self.assertEqual(cp.read_usage(os.path.join(d, "missing")), {})


# ================================================================ bridge process, end to end with the stand-in CLI
class Bridge(unittest.TestCase):
    def test_one_cli_call_per_message_same_session_token_only_in_the_environment(self):
        d, path, log = fake_cli()
        self.addCleanup(shutil.rmtree, d, True)
        wt = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, wt, True)
        sid = str(uuid.uuid4())
        env = {"PATH": os.environ.get("PATH", ""), "COPILOT_BIN": path, "WK_WT": wt, TOKEN_VAR: FAKE_TOKEN,
               "WK_MAX_AI_CREDITS": "40"}
        long_text = "x" * (cp.MAX_ARG_PROMPT + 10)
        stdin = "\n".join(json.dumps(m) for m in ({"type": "user", "text": "first"}, {"type": "other"},
                                                   {"type": "user", "text": "second"},
                                                   {"type": "user", "text": long_text})) + "\n"
        r = subprocess.run([sys.executable, BRIDGE, "--session-id", sid, "--model", "copilot-auto", "--effort", "low"],
                           input=stdin, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
        self.assertEqual(out[0], {"type": cp.SESSION_TYPE, "sessionId": sid})
        results = [o for o in out if o["type"] == cp.RESULT_TYPE]
        self.assertEqual([(x["exitCode"], x["aiCredits"]) for x in results], [(0, 2.5)] * 3)
        seen = calls(log)
        self.assertEqual(len(seen), 3)
        for c in seen:
            argv = c["argv"]
            self.assertTrue(c["has_token"])
            self.assertNotIn(FAKE_TOKEN, json.dumps(argv))
            self.assertEqual(argv[argv.index("--session-id") + 1], sid)
            self.assertEqual(argv[argv.index("--model") + 1], "auto")
            self.assertEqual(argv[argv.index("--reasoning-effort") + 1], "low")
            self.assertEqual(argv[argv.index("--max-ai-credits") + 1], "40")
        self.assertEqual(seen[0]["argv"][:2], ["-p", "first"])               # the stand-in logs argv without itself
        self.assertLess(len(seen[2]["argv"][1]), 1000)                     # the long task went through a private file
        self.assertIn("task.md", seen[2]["argv"][1])

    def test_bad_session_id_is_refused(self):
        r = subprocess.run([sys.executable, BRIDGE, "--session-id", "../x"], input="", capture_output=True, text=True,
                           timeout=30)
        self.assertEqual(r.returncode, 2)


class Session(unittest.TestCase):
    """session.py drives the bridge like any other CLI: plan file with the monthly slot and models, usage file with
    the AI credits."""

    def test_runner_writes_the_monthly_slot_and_the_credits(self):
        t = tempfile.mkdtemp(prefix="aiw-copilot-run-")
        self.addCleanup(shutil.rmtree, t, True)
        d, path, log = fake_cli()
        self.addCleanup(shutil.rmtree, d, True)
        for x in ("events", "inbox", "usage", "wt", "home"):
            os.makedirs(os.path.join(t, x))
        first = os.path.join(t, "first.txt")
        with open(first, "w") as f:
            f.write("Do the task.")
        env = dict(os.environ)
        env.update({"PATH": d + os.pathsep + env.get("PATH", ""), "WK_PROVIDER": "copilot", "WK_SLUG": "demo",
                    "WK_THREAD_ID": "7", "WK_REPO": "local/demo", "WK_WT": os.path.join(t, "wt"),
                    "WK_MODEL": "copilot-auto", "WK_FIRST_MSG_FILE": first, "WK_FIRST_TASK": "100",
                    "WK_EVENTS": os.path.join(t, "events"), "WK_INBOX": os.path.join(t, "inbox"),
                    "WK_RUNLOG": os.path.join(t, "run.log"), "WK_USAGE_DIR": os.path.join(t, "usage"),
                    "WK_IDLE_TIMEOUT": "1", "WK_STALL_TIMEOUT": "30", "WK_STREAM_RETRY_MAX": "0",
                    "AIW_API_RETRY_DELAYS": "", "WK_ACCOUNT": "copilot-work", TOKEN_VAR: FAKE_TOKEN,
                    "COPILOT_HOME": os.path.join(t, "home")})
        for k in ("AIW_MEMORY_DIR", "AIW_KNOWLEDGE_DIR", "COPILOT_BIN"):
            env.pop(k, None)
        r = subprocess.run([sys.executable, SESSION], env=env, capture_output=True, text=True, timeout=120)
        plan_dir = os.path.join(t, "events", "plan")
        names = os.listdir(plan_dir) if os.path.isdir(plan_dir) else []
        self.assertEqual(names, ["copilot-copilot-work.json"], (r.stderr[-2000:], calls(log)))
        with open(os.path.join(plan_dir, names[0])) as f:
            plan = json.load(f)
        self.assertEqual((plan["monthly"]["entitlement"], plan["monthly"]["consumed"]), (1000.0, 250.5))
        self.assertEqual(plan["models"], ["gpt-test-mini"])
        usage = []
        for n in os.listdir(os.path.join(t, "usage")):
            with open(os.path.join(t, "usage", n)) as f:
                usage.append(json.load(f))
        self.assertTrue(usage and usage[0].get("ai_credits") == 2.5, usage)
        with open(os.path.join(t, "run.log"), encoding="utf-8", errors="replace") as f:
            self.assertNotIn(FAKE_TOKEN, f.read())
        with mock.patch.object(planlimit, "PLAN_DIR", plan_dir):
            m = planlimit.copilot_month("copilot-work", legacy=False, now=time.time())
        self.assertEqual((m["basis"], m["used"], m["limit"], m["remaining"], m["pct"]), ("plan", 250.5, 1000.0, 749.5, 25.05))


# ================================================================ sign-in helper and flow (device code)
class Mem:
    def __init__(self):
        self.d = {}

    def get_secret(self, k, default=None):
        return self.d.get(k, default)

    def set_secret(self, k, v):
        self.d[k] = v

    def delete_secret(self, k):
        self.d.pop(k, None)


class Base(unittest.TestCase):
    def setUp(self):
        self.mem = Mem()
        for name in ("get_secret", "set_secret", "delete_secret"):
            p = mock.patch.object(ps.store, name, getattr(self.mem, name))
            p.start()
            self.addCleanup(p.stop)
        self.cli_dir, self.cli, self.log = fake_cli()
        self.addCleanup(shutil.rmtree, self.cli_dir, True)
        self.base = tempfile.mkdtemp(prefix="aiw-copilot-signin-")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.launcher = ps.LocalLauncher(script=HELPER, copilot_cli=self.cli)


class FormatCheck(unittest.TestCase):
    def test_copilot_tokens(self):
        self.assertEqual(ps.classify("copilot", OAUTH + "a" * 36)["token_type"], "oauth")
        self.assertEqual(ps.classify("copilot", "".join(["gh", "u_"]) + "a" * 36)["use"], "oauth")
        fg = ps.classify("copilot", PAT + "b" * 60)
        self.assertEqual((fg["kind"], fg["use"], fg["token_type"]), ("subscription", "oauth", "fine_grained"))
        cases = {CLASSIC + "c" * 36: "classic_token", "".join(["gh", "s_"]) + "d" * 36: "unknown",
                 "WDJB-MJHT": "signin_code", "".join(["sk-", "proj-"]) + "e" * 40: "other_provider", "short": "too_short"}
        for value, kind in cases.items():
            with self.subTest(kind=kind):
                got = ps.classify("copilot", value)
                self.assertEqual(got["kind"], kind)
                self.assertIsNone(got["use"])

    def test_device_page_and_code_are_checked(self):
        for url in ("https://github.com/login/device", "https://acme-1.ghe.com/login/device"):
            self.assertTrue(ps.DEVICE_URL_RE.match(url), url)
        for url in ("http://github.com/login/device", "https://github.com.evil.example/login/device",
                    "https://evil.example/login/device", "https://github.com/login/oauth"):
            self.assertFalse(ps.DEVICE_URL_RE.match(url), url)
        self.assertTrue(ps.DEVICE_CODE_RE.match("WDJB-MJHT"))
        self.assertFalse(ps.DEVICE_CODE_RE.match("wdjb mjht"))


class HelperParts(unittest.TestCase):
    def test_link_code_and_failures(self):
        text = "\x1b[1mTo authenticate, visit https://github.com/login/device and enter code AB12-CD34\x1b[0m\nWaiting"
        self.assertEqual(csignin.find_link(text), ("https://github.com/login/device", "AB12-CD34"))
        self.assertEqual(csignin.find_link("visit https://evil.example/login/device code AB12-CD34"), (None, None))
        self.assertEqual(csignin.signin_failure("Error: device code expired"), "code_expired")
        self.assertEqual(csignin.signin_failure("access_denied"), "denied")
        self.assertEqual(csignin.signin_failure("unable to get local issuer certificate"), "network")
        self.assertEqual(csignin.signin_failure("You do not have access to GitHub Copilot (no seat)"), "no_subscription")
        self.assertEqual(csignin.signin_failure("hm"), "unknown")

    def test_token_is_found_in_the_throw_away_config(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.assertIsNone(csignin.find_token(d))
        with open(os.path.join(d, "config.json"), "w") as f:
            json.dump({"copilotTokens": {"https://github.com:x": FAKE_TOKEN}}, f)
        self.assertEqual(csignin.find_token(d), FAKE_TOKEN)

    def test_probe_verdicts(self):
        self.assertEqual(csignin.probe_verdict("\n".join(fake_events("ok")[:-1]), "", 0)["result"], "ok")
        expect = {"sso": "sso", "policy": "policy", "seat": "no_seat", "quota": "no_credit", "auth": "invalid",
                  "rate": "limited"}
        for mode, result in expect.items():
            with self.subTest(mode=mode):
                self.assertEqual(csignin.probe_verdict("\n".join(fake_events(mode)[:-1]), "", 1)["result"], result)
        net = csignin.probe_verdict("", "Authentication token found but could not be validated", 1)
        self.assertEqual(net["result"], "unreachable")
        self.assertEqual(csignin.probe_verdict("", "Error: not authenticated, run copilot login", 1)["result"], "invalid")
        ok = csignin.probe_verdict("\n".join(fake_events("ok")[:-1]), "", 0)
        self.assertEqual((ok["plan"]["entitlement"], ok["models"]), (1000.0, ["gpt-test-mini"]))

    def test_a_stop_signal_during_the_cleanup_cannot_leave_the_home_behind(self):
        """The app sends SIGTERM as soon as it sees the final status; it can land while the helper removes its home."""
        import signal
        home = tempfile.mkdtemp(prefix="aiw-copilot-signin-")
        with open(os.path.join(home, "a"), "w") as f:
            f.write("x")
        old = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, old)
        csignin._stop_cleanly()
        real = shutil.rmtree

        def term_then_remove(path, *a, **kw):
            os.kill(os.getpid(), signal.SIGTERM)       # lands in the middle of the removal
            return real(path, *a, **kw)

        with mock.patch.object(csignin.shutil, "rmtree", term_then_remove):
            csignin._remove_home(home)                  # must not raise SystemExit
        self.assertFalse(os.path.exists(home))

    def test_company_certificate_becomes_a_private_file(self):
        pem = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"
        out = csignin.network_env({"WK_EXTRA_CA_PEM": pem, "HTTPS_PROXY": "http://proxy.local:3128", "FOO": "x"})
        self.addCleanup(lambda: os.path.exists(out["NODE_EXTRA_CA_CERTS"]) and os.remove(out["NODE_EXTRA_CA_CERTS"]))
        self.assertEqual(out["HTTPS_PROXY"], "http://proxy.local:3128")
        self.assertNotIn("FOO", out)
        with open(out["NODE_EXTRA_CA_CERTS"]) as f:
            self.assertEqual(f.read(), pem)
        self.assertEqual(os.stat(out["NODE_EXTRA_CA_CERTS"]).st_mode & 0o777, 0o600)
        self.assertNotIn("NODE_EXTRA_CA_CERTS", csignin.network_env({"WK_EXTRA_CA_PEM": "not a pem"}))


class Flow(Base):
    def flows(self, env_fn=None):
        stored = []

        def on_token(user, pid, token, source):
            ps.save(pid, token, by=user, source=source)
            stored.append((user, pid, source))

        self.helper_tmp = tempfile.mkdtemp(prefix="aiw-copilot-helpertmp-")
        self.addCleanup(shutil.rmtree, self.helper_tmp, True)

        def env(pid):       # the helper's own temp folder, to prove it leaves nothing behind
            return dict((env_fn(pid) if env_fn else {}), TMPDIR=self.helper_tmp)

        f = ps.Flows(lambda: self.launcher, self.base, on_token, ttl=30, poll=0.05, env_fn=env)
        self.addCleanup(lambda: [f.cancel(x["id"], x["user"]) for x in list(f._flows.values())])
        return f, stored

    def assert_no_leftovers(self):
        wait_for(lambda: not os.listdir(self.helper_tmp), timeout=10)

    def finished(self, f, sid):
        return wait_for(lambda: (lambda d: d if d["state"] in ("connected", "failed", "cancelled") else None)(
            f.get(sid, "ada")))

    def test_code_is_shown_then_connected_and_the_token_is_kept_encrypted_only(self):
        set_fake(self.cli_dir, FAKE_COPILOT_LOGIN_DELAY="1.5")
        f, stored = self.flows()
        st = f.start("ada", "copilot")
        self.assertEqual((st["state"], st["provider"]), ("starting", "copilot"))
        shown = wait_for(lambda: (lambda d: d if d["state"] == "show_code" else None)(f.get(st["id"], "ada")))
        self.assertEqual((shown["url"], shown["user_code"]), ("https://github.com/login/device", "WDJB-MJHT"))
        with self.assertRaises(ps.SigninError):
            f.submit_code(st["id"], "ada", "WDJB-MJHT")                    # nothing is typed into the app
        done = self.finished(f, st["id"])
        self.assertEqual(done["state"], "connected", done)
        self.assertEqual(self.mem.get_secret("provider:copilot:oauth"), FAKE_TOKEN)
        self.assertEqual(stored, [("ada", "copilot", "signin")])
        v = ps.view("copilot")
        self.assertEqual((v["kind"], v["token_type"], v["expires_at"]), ("subscription", "oauth", None))
        self.assertNotIn("Fk" * 4, json.dumps(done))
        self.assertNotIn("user_code", done)
        self.assertFalse(os.path.exists(os.path.join(self.base, st["id"])))
        argv = calls(self.log)[0]["argv"]
        self.assertEqual(argv, ["login", "--device-code"])
        self.assert_no_leftovers()                                          # the throw-away home with the token is gone

    def test_company_host_goes_to_the_cli(self):
        f, _ = self.flows(env_fn=lambda pid: {"WK_COPILOT_HOST": "https://acme.ghe.com"})
        st = f.start("ada", "copilot")
        self.assertEqual(self.finished(f, st["id"])["state"], "connected")
        self.assertEqual(calls(self.log)[0]["argv"], ["login", "--device-code", "--host", "https://acme.ghe.com"])

    def test_failures_have_plain_reasons_and_store_nothing(self):
        for mode, reason in (("expired", "code_expired"), ("denied", "denied"), ("notoken", "no_token")):
            with self.subTest(mode=mode):
                set_fake(self.cli_dir, FAKE_COPILOT_LOGIN=mode)
                f, stored = self.flows()
                st = f.start("ada", "copilot")
                done = self.finished(f, st["id"])
                self.assertEqual((done["state"], done["reason"]), ("failed", reason))
                self.assertEqual((stored, self.mem.d), ([], {}))
                self.assert_no_leftovers()

    def test_cancel(self):
        set_fake(self.cli_dir, FAKE_COPILOT_LOGIN="hang")
        f, stored = self.flows()
        st = f.start("ada", "copilot")
        wait_for(lambda: f.get(st["id"], "ada")["state"] == "show_code")
        self.assertEqual(f.cancel(st["id"], "ada")["state"], "cancelled")
        self.assertEqual(stored, [])
        self.assert_no_leftovers()                                          # stopped with SIGTERM, cleaned up itself


class Probe(Base):
    def run_probe(self, mode):
        set_fake(self.cli_dir, FAKE_COPILOT_MODE=mode)
        ps.save("copilot", OAUTH + "o" * 36, by="admin", source="paste")
        seen = []
        p = ps.Probes(lambda: self.launcher, self.base, poll=0.05, on_result=lambda pid, st: seen.append((pid, st)))
        self.assertEqual(p.start("copilot"), "running")
        check = wait_for(lambda: ps.view("copilot")["check"]["result"] != "running" and ps.view("copilot")["check"])
        return check, seen

    def test_results(self):
        expect = {"ok": "ok", "sso": "sso", "policy": "policy", "seat": "no_seat", "quota": "no_credit",
                  "auth": "invalid", "network": "unreachable"}
        for mode, result in expect.items():
            with self.subTest(mode=mode):
                check, seen = self.run_probe(mode)
                self.assertEqual(check["result"], result)
                self.assertNotIn("o" * 30, json.dumps(self.mem.d.get("provider:copilot:meta")))
        c = calls(self.log)[0]
        self.assertTrue(c["has_token"])
        self.assertNotIn(OAUTH, json.dumps(c["argv"]))
        self.assertEqual(c["argv"][c["argv"].index("--max-ai-credits") + 1], "30")

    def test_the_quota_reading_of_the_test_call_is_handed_on(self):
        check, seen = self.run_probe("ok")
        self.assertEqual(check["result"], "ok")
        pid, st = seen[0]
        self.assertEqual((pid, st["plan"]["entitlement"], st["models"], st["aiCredits"]), ("copilot", 1000.0,
                                                                                           ["gpt-test-mini"], 2.5))


# ================================================================ monthly allowance from the plan files
class Month(unittest.TestCase):
    NOW = 1_796_000_000          # 2026-11-30, the month resets 2026-12-01 00:00 UTC
    RESET = 1_796_083_200

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="aiw-copilot-plan-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = mock.patch.object(planlimit, "PLAN_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def write(self, name, monthly, account="", models=None):
        with open(os.path.join(self.dir, name), "w") as f:
            json.dump({"provider": "copilot", "account": account, "monthly": dict(monthly, at=self.NOW - 60),
                       "models": models or []}, f)

    def test_three_bases(self):
        self.write("copilot-a.json", {"unit": "ai_credits", "entitlement": 1900.0, "consumed": 950.0,
                                      "resets_at": self.RESET}, account="a")
        m = planlimit.copilot_month("a", legacy=False, now=self.NOW)
        self.assertEqual((m["basis"], m["pct"], m["remaining"], m["resets_at"]), ("plan", 50.0, 950.0, self.RESET))
        self.write("copilot-b.json", {"unit": "ai_credits", "month_consumed": 300.0, "month_unit": "ai_credits"},
                   account="b")
        own = planlimit.copilot_month("b", legacy=False, budget=600, now=self.NOW)
        self.assertEqual((own["basis"], own["used"], own["limit"], own["pct"]), ("own_budget", 300.0, 600.0, 50.0))
        only = planlimit.copilot_month("b", legacy=False, now=self.NOW)
        self.assertEqual((only["basis"], only["used"], only["pct"], only["limit"]), ("usage_only", 300.0, None, None))
        self.assertEqual(only["resets_at"], self.RESET)                      # no reported reset: end of the month
        self.assertIsNone(planlimit.copilot_reading("b", legacy=False, now=self.NOW))
        r = planlimit.copilot_reading("a", legacy=False, now=self.NOW)
        self.assertEqual((r["weekly"]["pct"], r["weekly"]["resets_at"], r["monthly"]["basis"]), (50.0, self.RESET, "plan"))

    def test_after_the_reset_the_month_starts_from_zero(self):
        self.write("copilot-a.json", {"unit": "ai_credits", "entitlement": 100.0, "consumed": 100.0,
                                      "resets_at": self.RESET}, account="a")
        m = planlimit.copilot_month("a", legacy=False, now=self.RESET + 3600)
        self.assertEqual((m["after_reset"], m["used"], m["pct"]), (True, 0.0, 0.0))
        self.assertGreater(m["resets_at"], self.RESET + 3600)

    def test_accounts_are_not_mixed_and_legacy_falls_back(self):
        self.write("copilot.json", {"unit": "ai_credits", "entitlement": 10.0, "consumed": 1.0})
        self.assertIsNone(planlimit.copilot_month("x", legacy=False, now=self.NOW))
        self.assertEqual(planlimit.copilot_month("x", legacy=True, now=self.NOW)["limit"], 10.0)
        self.assertEqual(planlimit.copilot_month(now=self.NOW)["limit"], 10.0)

    def test_the_test_call_file_merges_models(self):
        self.assertFalse(planlimit.write_copilot_probe({"result": "ok"}))
        self.assertTrue(planlimit.write_copilot_probe({"plan": {"entitlement": 5.0, "capacity": "available",
                                                                "nested": {"x": 1}}, "models": ["m1"]}, now=self.NOW))
        self.assertTrue(planlimit.write_copilot_probe({"models": ["m2", "m1"]}, now=self.NOW))
        with open(os.path.join(self.dir, "copilot.json")) as f:
            d = json.load(f)
        self.assertEqual((d["models"], d["monthly"]["entitlement"]), (["m1", "m2"], 5.0))
        self.assertNotIn("nested", d["monthly"])
        self.write("copilot-z.json", {"unit": "ai_credits"}, account="z", models=["m3"])
        self.assertEqual(sorted(planlimit.copilot_models()), ["m1", "m2", "m3"])


# ================================================================ account model and the controller
class Accounts(FreshStore):
    def test_monthly_budget_only_on_copilot_plans(self):
        a = facc.create("copilot", "Work", "subscription", budget_credits=500)
        self.assertEqual((a["budget_credits"], a["plan_window"]), (500, "month"))
        c = facc.create("claude", "Plan", "subscription", budget_credits=500)
        self.assertEqual((c["budget_credits"], c["plan_window"]), (None, "week"))
        k = facc.create("copilot", "Token", "api_key", budget_credits=500)
        self.assertIsNone(k["budget_credits"])
        self.assertIsNone(k["plan_window"])
        self.assertEqual(facc.update(a["id"], {"budget_credits": 900})["budget_credits"], 900)
        for bad in (0, -1, 1.5, True, "x"):
            with self.assertRaises(facc.AccountError, msg=repr(bad)):
                facc.update(a["id"], {"budget_credits": bad})


class Controller(FreshStore):
    def setUp(self):
        super().setUp()
        import config
        import quota_accounts as qa
        self.qa = qa
        self.tmp = tempfile.mkdtemp(prefix="aiw-copilot-qa-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(config, "DATA", self.tmp)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_QUOTA": ""})
        p.start()
        self.addCleanup(p.stop)
        self.acct = facc.create("copilot", "Work", "subscription", account_id="cop-w", budget_credits=600)
        self.now = 1_795_000_000.0       # 2026-11-18

    def reader(self, pct, basis="own_budget", overage=False):
        m = {"basis": basis, "unit": "ai_credits", "used": pct * 6, "limit": 600.0, "remaining": 600 - pct * 6,
             "pct": pct, "resets_at": 1_796_083_200, "overage_allowed": overage}
        return lambda a: {"source": "cli", "plan": "Copilot", "at": self.now, "session": None,
                          "weekly": {"pct": pct, "resets_at": 1_796_083_200.0}, "monthly": m}

    @staticmethod
    def plant():
        return {"max": 6, "review": 0, "accounts": {"cop-w": {"busy": 2, "waiting": 1, "urgent_waiting": 0}}}

    def test_month_window_and_curve(self):
        start, end, kind = self.qa.window_of(self.acct, self.now)
        self.assertEqual((kind, end), ("month", 1_796_083_200))
        self.assertEqual(self.qa.params(self.acct, self.qa.setting_read("cop-w"), self.now)["week_h"], 30 * 24.0)
        self.qa.setting_change("cop-w", "ann", mode="on", now=self.now)
        d = self.qa.step_one(self.acct, self.plant(), self.reader(40.0), self.now)
        self.assertNotEqual(d["state"], "budget_spent")
        v = self.qa.view_one(self.acct, self.now)
        self.assertEqual(v["window"]["kind"], "month")
        self.assertEqual((v["credits"]["basis"], v["credits"]["remaining"], v["credits"]["budget"]),
                         ("own_budget", 360.0, 600))
        self.assertFalse(v["week"]["estimated"])

    def test_used_up_stops_new_runs_unless_paid_usage_is_allowed(self):
        self.qa.setting_change("cop-w", "ann", mode="on", now=self.now)
        d = self.qa.step_one(self.acct, self.plant(), self.reader(100.0), self.now)
        self.assertEqual((d["state"], d["target_build"]), ("budget_spent", 0))
        d = self.qa.step_one(self.acct, self.plant(), self.reader(100.0, basis="plan", overage=True), self.now + 600)
        self.assertNotEqual(d["state"], "budget_spent")
        d = self.qa.step_one(self.acct, self.plant(), self.reader(100.0, basis="plan"), self.now + 1200)
        self.assertEqual(d["state"], "budget_spent")


# ================================================================ company network, provider spec
class Network(unittest.TestCase):
    def test_proxy_and_certificate(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        pem = os.path.join(d, "ca.pem")
        with open(pem, "w") as f:
            f.write("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n")
        src = {"HTTPS_PROXY": "http://proxy:3128", "no_proxy": "localhost", "AIWERKSTATT_EXTRA_CA_FILE": pem, "X": "y"}
        env = runner_network.env(src)
        self.assertEqual(set(env), {"HTTPS_PROXY", "no_proxy", "WK_EXTRA_CA_PEM"})
        self.assertEqual(runner_network.status(src), {"proxy": True, "ca_file": True, "ca_ok": True})
        bad = os.path.join(d, "bad.pem")
        with open(bad, "w") as f:
            f.write("hello")
        self.assertNotIn("WK_EXTRA_CA_PEM", runner_network.env({"AIWERKSTATT_EXTRA_CA_FILE": bad}))
        self.assertEqual(runner_network.status({"AIWERKSTATT_EXTRA_CA_FILE": bad})["ca_ok"], False)
        self.assertEqual(runner_network.env({}), {})
        self.assertEqual(runner_network.status({}), {"proxy": False, "ca_file": False, "ca_ok": False})


class Spec(unittest.TestCase):
    def tearDown(self):
        backend_copilot.set_models([])

    def test_models_the_organization_allows(self):
        self.assertEqual([m.id for m in get_spec("copilot").models], ["auto", "copilot-auto"])
        got = backend_copilot.set_models(["gpt-x.1", "auto", "bad id!", "gpt-x.1", "claude-y"])
        self.assertEqual(got, ["gpt-x.1", "claude-y"])
        spec = get_spec("copilot")
        self.assertEqual([m.id for m in spec.models], ["auto", "copilot-auto", "gpt-x.1", "claude-y"])
        self.assertFalse([m for m in spec.models if m.id == "gpt-x.1"][0].in_auto)
        self.assertEqual(spec.key_env, TOKEN_VAR)
        self.assertEqual(spec.auth_modes, ("oauth",))

    def test_company_host(self):
        for ok in ("", None, "https://acme.ghe.com"):
            self.assertTrue(backend_copilot.host_ok(ok), ok)
        for bad in ("http://acme.ghe.com", "https://acme.ghe.com/x", "https://github.com", "https://a.b.ghe.com", 5):
            self.assertFalse(backend_copilot.host_ok(bad), bad)


# ================================================================ web routes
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
        if not appstore.get_user("copilot-member"):
            appstore.add_user("copilot-member", "582916", role="member")
        cls.member = wk.app.test_client()
        with cls.member.session_transaction() as s:
            s["user"] = "copilot-member"

    def setUp(self):
        super().setUp()
        flows = ps.Flows(lambda: self.launcher, self.base, wk._signin_token, ttl=30, poll=0.05, env_fn=wk._helper_env)
        probes = ps.Probes(lambda: self.launcher, self.base, poll=0.05, env_fn=wk._helper_env,
                           on_result=wk._probe_result)
        for name, obj in (("SIGNIN", flows), ("PROBES", probes)):
            p = mock.patch.object(wk, name, obj)
            p.start()
            self.addCleanup(p.stop)
        self.plan_dir = tempfile.mkdtemp(prefix="aiw-copilot-api-plan-")
        self.addCleanup(shutil.rmtree, self.plan_dir, True)
        p = mock.patch.object(planlimit, "PLAN_DIR", self.plan_dir)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: [flows.cancel(x["id"], x["user"]) for x in list(flows._flows.values())])
        self.addCleanup(backend_copilot.set_models, [])

    def copilot(self):
        return [p for p in self.admin.get("/api/providers").get_json()["providers"] if p["id"] == "copilot"][0]

    def test_listing_has_the_copilot_block(self):
        c = self.copilot()
        self.assertTrue(c["signin"])
        self.assertEqual((c["copilot"]["host"], c["copilot"]["models"], c["copilot"]["month"]), ("", [], None))
        self.assertEqual(set(c["copilot"]["network"]), {"proxy", "ca_file", "ca_ok"})

    def test_settings_admin_only_and_validated(self):
        url = "/api/providers/copilot/settings"
        self.assertEqual(self.member.put(url, json={"models": ["a"]}).status_code, 403)
        self.assertEqual(self.admin.put(url, json={"host": "https://evil.example"}).status_code, 400)
        self.assertEqual(self.admin.put(url, json={"models": ["ok", "bad id!"]}).status_code, 400)
        r = self.admin.put(url, json={"host": "https://acme.ghe.com/", "models": "gpt-x.1, claude-y"})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual((r.get_json()["copilot"]["host"], r.get_json()["copilot"]["models"]),
                         ("https://acme.ghe.com", ["gpt-x.1", "claude-y"]))
        self.assertIn("gpt-x.1", [m["id"] for m in self.copilot()["models"]])
        self.assertEqual(wk._helper_env("copilot")["WK_COPILOT_HOST"], "https://acme.ghe.com")
        self.assertEqual(wk._provider_env("copilot", None)["COPILOT_GH_HOST"], "https://acme.ghe.com")
        self.assertEqual(wk._provider_env("claude", None), {})
        self.assertNotIn("AIWERKSTATT_COPILOT_GITHUB_MCP", wk._provider_env("copilot", None))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_COPILOT_GITHUB_MCP": "1"}):
            self.assertEqual(wk._provider_env("copilot", None)["AIWERKSTATT_COPILOT_GITHUB_MCP"], "1")
        self.admin.put(url, json={"host": "", "models": []})

    def test_sign_in_and_test_call_end_to_end(self):
        r = self.admin.post("/api/providers/copilot/signin")
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        sid = r.get_json()["id"]
        done = wait_for(lambda: (lambda d: d if d["state"] in ("connected", "failed") else None)(
            self.admin.get("/api/providers/copilot/signin/%s" % sid).get_json()))
        self.assertEqual(done["state"], "connected", done)
        self.assertEqual(self.member.post("/api/providers/copilot/signin").status_code, 403)
        wait_for(lambda: ps.view("copilot")["check"]["result"] == "ok")
        listing = self.admin.get("/api/providers").get_data(as_text=True)
        self.assertNotIn("Fk" * 4, listing)
        c = self.copilot()
        self.assertTrue(c["connected"])
        self.assertEqual(c["copilot"]["month"]["limit"], 1000.0)          # the test call's quota reading
        self.assertIn("gpt-test-mini", c["copilot"]["learned_models"])

    def test_pasted_classic_token_is_refused(self):
        r = self.admin.post("/api/providers/copilot/credentials", json={"mode": "oauth", "value": CLASSIC + "c" * 36})
        self.assertEqual((r.status_code, r.get_json()["kind"]), (400, "classic_token"))
        self.assertEqual(self.mem.d, {})

    def test_run_cap_is_what_is_left_of_the_month(self):
        acct = {"id": "cop-x", "secret_ref": "own", "budget_credits": None}
        with mock.patch.object(wk.firm_switches, "enabled", lambda *a, **k: True), \
                mock.patch.object(wk.firm_accounts, "get", lambda aid: acct), \
                mock.patch.object(planlimit, "copilot_month", lambda *a, **k: {"basis": "plan", "remaining": 75.4,
                                                                                "overage_allowed": False}):
            self.assertEqual(wk._provider_env("copilot", {"id": "cop-x"})["WK_MAX_AI_CREDITS"], "75")
        with mock.patch.object(wk.firm_switches, "enabled", lambda *a, **k: True), \
                mock.patch.object(wk.firm_accounts, "get", lambda aid: acct), \
                mock.patch.object(planlimit, "copilot_month", lambda *a, **k: {"basis": "plan", "remaining": 3,
                                                                                "overage_allowed": False}):
            self.assertEqual(wk._provider_env("copilot", {"id": "cop-x"})["WK_MAX_AI_CREDITS"], "30")
        with mock.patch.object(wk.firm_switches, "enabled", lambda *a, **k: True), \
                mock.patch.object(wk.firm_accounts, "get", lambda aid: acct), \
                mock.patch.object(planlimit, "copilot_month", lambda *a, **k: {"basis": "plan", "remaining": 3,
                                                                                "overage_allowed": True}):
            self.assertNotIn("WK_MAX_AI_CREDITS", wk._provider_env("copilot", {"id": "cop-x"}))


if __name__ == "__main__":
    unittest.main()
