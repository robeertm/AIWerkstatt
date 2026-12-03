"""Plan status from the unmodified CLI (planlimit.py, agent-runner write_plan, claude_code.plan_reading).

The app shows a subscription's session / weekly use only from what the CLI itself prints during a run
(`rate_limit_event`). These tests pin that chain end to end - CLI stream line -> runner file -> backend status - and
that the backend module has no way left to sign in or to call a provider.

Run: cd backend && python3 -m unittest tests.test_planlimit"""
import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("AIWERKSTATT_DATA", tempfile.mkdtemp(prefix="aiw-test-"))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

import planlimit  # noqa: E402

_PKG = os.path.abspath(os.path.join(HERE, "..", "..", "agent-runner", "providers"))
_spec = importlib.util.spec_from_file_location("aiw_plan_providers", os.path.join(_PKG, "__init__.py"),
                                               submodule_search_locations=[_PKG])
_mod = importlib.util.module_from_spec(_spec)
sys.modules["aiw_plan_providers"] = _mod
_spec.loader.exec_module(_mod)
from aiw_plan_providers import claude_code as cc  # noqa: E402

SESSION = os.path.join(HERE, "..", "..", "agent-runner", "session.py")
RESET5, RESET7 = 4_100_000_000, 4_100_300_000


def rl_event(**info):
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": info, "session_id": "s"})


class AdapterReadsTheCliStream(unittest.TestCase):
    def parse(self, line):
        return cc.ClaudeAdapter().parse_line(line)

    def test_unified_windows_give_both_slots_in_percent(self):
        evs = self.parse(rl_event(status="allowed", unifiedWindows={
            "five_hour": {"utilization": 0.123, "resetsAt": RESET5},
            "seven_day": {"utilization": 0.4, "resetsAt": RESET7}}))
        plan = [e for e in evs if e["kind"] == "plan"]
        self.assertEqual(plan, [{"kind": "plan", "status": "allowed",
                                 "session": {"pct": 12.3, "resets_at": RESET5},
                                 "weekly": {"pct": 40.0, "resets_at": RESET7}}])
        self.assertFalse([e for e in evs if e["kind"] == "limit"])     # allowed is no limit

    def test_top_level_window_only(self):
        evs = self.parse(rl_event(status="allowed_warning", rateLimitType="seven_day", utilization=0.91,
                                  resetsAt=RESET7))
        self.assertEqual([e for e in evs if e["kind"] == "plan"],
                         [{"kind": "plan", "status": "allowed_warning", "weekly": {"pct": 91.0, "resets_at": RESET7}}])

    def test_rejected_still_pauses_and_reports_the_window(self):
        evs = self.parse(rl_event(status="rejected", rateLimitType="five_hour", utilization=1.02, resetsAt=RESET5))
        kinds = [e["kind"] for e in evs]
        self.assertIn("limit", kinds)
        self.assertEqual([e for e in evs if e["kind"] == "plan"][0]["session"], {"pct": 100.0, "resets_at": RESET5})

    def test_nothing_usable_gives_no_plan_event(self):
        for info in ({"status": "allowed"}, {"status": "allowed", "rateLimitType": "overage", "utilization": 0.2},
                     {"status": "allowed", "rateLimitType": "five_hour", "utilization": "x"},
                     {"status": "allowed", "rateLimitType": "five_hour", "utilization": True},
                     {"status": "allowed", "unifiedWindows": "junk"}):
            self.assertFalse([e for e in self.parse(rl_event(**info)) if e["kind"] == "plan"], info)
        self.assertEqual(self.parse(json.dumps({"type": "rate_limit_event", "rate_limit_info": "junk"})), [])


class Backend(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="aiw-plan-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = mock.patch.object(planlimit, "PLAN_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def put(self, name, **d):
        with open(os.path.join(self.dir, name), "w") as f:
            json.dump(d, f)

    def test_nothing_reported_yet(self):
        self.assertEqual(planlimit.get_status("anyone"), {"available": False, "source": "cli"})
        self.assertFalse(planlimit.is_connected())
        self.assertIsNone(planlimit.fetched_at())
        shutil.rmtree(self.dir)
        self.assertEqual(planlimit.get_status(), {"available": False, "source": "cli"})   # no folder: no raise

    def test_status_from_the_runner_file(self):
        now = 2_000_000_000
        self.put("claude.json", provider="claude", account="", at=now - 60, status="allowed",
                 session={"pct": 12.3, "resets_at": RESET5, "at": now - 60}, weekly={"pct": 40, "resets_at": RESET7})
        st = planlimit.get_status("u", now=now)
        self.assertTrue(st["available"])
        self.assertFalse(st["stale"])
        self.assertEqual(st["session"]["pct"], 12.3)
        self.assertEqual(st["weekly"]["resets_at"], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(RESET7)))
        self.assertEqual(planlimit.fetched_at(), now - 60)
        self.assertTrue(planlimit.get_status(now=now + planlimit.STALE_S + 120)["stale"])

    def test_accounts_are_never_mixed(self):
        self.put("claude-a1.json", provider="claude", account="a1", at=100, weekly={"pct": 10})
        self.assertEqual(planlimit.get_status(now=200)["weekly"]["pct"], 10.0)          # the only account
        self.put("claude-a2.json", provider="claude", account="a2", at=150, weekly={"pct": 70})
        self.assertFalse(planlimit.get_status(now=200)["available"])                   # two accounts: ambiguous
        self.assertEqual(planlimit.get_status(account="a2", now=200)["weekly"]["pct"], 70.0)
        self.assertFalse(planlimit.get_status(account="zz", now=200)["available"])
        self.put("claude.json", provider="claude", account="", at=120, weekly={"pct": 33})
        self.assertEqual(planlimit.get_status(now=200)["weekly"]["pct"], 33.0)          # provider-wide wins

    def test_broken_or_foreign_files_are_ignored(self):
        with open(os.path.join(self.dir, "claude.json"), "w") as f:
            f.write("{not json")
        self.put("codex.json", provider="codex", at=100, weekly={"pct": 5})
        self.put("claude-x.json", provider="claude", at=100, weekly={"pct": 150})       # out of range
        self.put("claude-y.json", provider="claude", weekly={"pct": 5})                  # no time
        self.assertFalse(planlimit.get_status()["available"])

    def test_legacy_rows_of_the_old_sign_in_are_removed(self):
        calls = []

        class S:
            def delete_secrets_with_prefix(self, prefix):
                calls.append(prefix)
                return 1

        self.assertEqual(planlimit.forget_legacy_tokens(S()), 2)
        self.assertEqual(sorted(calls), ["planlimit_pkce:", "planlimit_token:"])

        class Broken:
            def delete_secrets_with_prefix(self, prefix):
                raise RuntimeError("db gone")

        self.assertEqual(planlimit.forget_legacy_tokens(Broken()), 0)                    # start never fails on it


class NoSignInNoProviderCall(unittest.TestCase):
    def test_module_has_no_network_and_no_sign_in(self):
        src = open(planlimit.__file__, encoding="utf-8").read()
        tree = ast.parse(src)
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                    for a in (n.names if isinstance(n, ast.Import) else [ast.alias(n.module or "")])}
        self.assertFalse(imported & {"urllib", "requests", "http", "socket", "ssl", "secrets", "hashlib", "store"})
        for gone in ("start_connect", "finish_connect", "disconnect", "CLIENT_ID", "_refresh"):
            self.assertFalse(hasattr(planlimit, gone), gone)

    def test_sign_in_routes_are_gone(self):
        app_src = open(os.path.join(HERE, "..", "app.py"), encoding="utf-8").read()
        self.assertNotIn("/api/planlimit/connect", app_src)
        self.assertIn('@app.get("/api/planlimit")', app_src)


FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, sys
sid = "11111111-2222-4333-8444-555555555555"
print(json.dumps({"type": "system", "subtype": "init", "session_id": sid}), flush=True)
for line in sys.stdin:
    if not line.strip():
        continue
    print(json.dumps({"type": "rate_limit_event", "session_id": sid, "rate_limit_info": {
        "status": "allowed", "rateLimitType": "five_hour", "utilization": 0.25, "resetsAt": 4100000000}}), flush=True)
    print(json.dumps({"type": "rate_limit_event", "session_id": sid, "rate_limit_info": {
        "status": "allowed", "rateLimitType": "seven_day", "utilization": 0.5, "resetsAt": 4100300000}}), flush=True)
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Done.",
                      "session_id": sid}), flush=True)
'''


class RunnerWritesThePlanFile(unittest.TestCase):
    def test_session_writes_merged_windows_and_backend_reads_them(self):
        t = tempfile.mkdtemp(prefix="aiw-plan-run-")
        self.addCleanup(shutil.rmtree, t, True)
        bindir = os.path.join(t, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "claude"), "w") as f:
            f.write(FAKE_CLAUDE)
        os.chmod(os.path.join(bindir, "claude"), 0o755)
        for d in ("events", "inbox", "usage", "wt"):
            os.makedirs(os.path.join(t, d))
        first = os.path.join(t, "first.txt")
        with open(first, "w") as f:
            f.write("Do the task.")
        env = dict(os.environ)
        env.update({"PATH": bindir + os.pathsep + env.get("PATH", ""), "WK_SLUG": "demo", "WK_THREAD_ID": "7",
                    "WK_REPO": "local/demo", "WK_WT": os.path.join(t, "wt"), "WK_MODEL": "claude-haiku-5-5",
                    "WK_FIRST_MSG_FILE": first, "WK_FIRST_TASK": "100", "WK_EVENTS": os.path.join(t, "events"),
                    "WK_INBOX": os.path.join(t, "inbox"), "WK_RUNLOG": os.path.join(t, "run.log"),
                    "WK_USAGE_DIR": os.path.join(t, "usage"), "WK_IDLE_TIMEOUT": "1", "WK_STALL_TIMEOUT": "20",
                    "WK_STREAM_RETRY_MAX": "0", "AIW_API_RETRY_DELAYS": "", "WK_ACCOUNT": "acc 1/x"})
        for k in ("CLAUDE_CODE_OAUTH_TOKEN", "AIW_MEMORY_DIR", "AIW_KNOWLEDGE_DIR"):
            env.pop(k, None)
        r = subprocess.run([sys.executable, SESSION], env=env, capture_output=True, text=True, timeout=90)
        plan_dir = os.path.join(t, "events", "plan")
        names = os.listdir(plan_dir) if os.path.isdir(plan_dir) else []
        self.assertEqual(names, ["claude-acc_1_x.json"], r.stderr[-2000:])
        with open(os.path.join(plan_dir, names[0])) as f:
            d = json.load(f)
        self.assertEqual((d["session"]["pct"], d["weekly"]["pct"], d["account"], d["source"]),
                         (25.0, 50.0, "acc 1/x", "cli"))       # the second event did not wipe the first window
        with mock.patch.object(planlimit, "PLAN_DIR", plan_dir):
            st = planlimit.get_status(account="acc 1/x", now=time.time())
        self.assertEqual((st["available"], st["session"]["pct"], st["weekly"]["pct"]), (True, 25.0, 50.0))


if __name__ == "__main__":
    unittest.main()
