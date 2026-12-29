"""Your own machines (docs/remote-machines.md): rights matrix, no escalation, pairing, keys at rest, run tokens, audit,
revocation, setup files and the web routes. No SSH server needed (see test_machine_container.py for the real one).

Run: cd backend && python3 -m unittest tests.test_machines
"""
import base64
import glob
import io
import itertools
import os
import re
import subprocess
import sys
import time
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from tests import security_base as sb  # noqa: E402

PIN = "4821"
HERE = os.path.dirname(os.path.abspath(__file__))
# a counter, not the clock: a fast host creates two machines of one test within the same millisecond
NAMES = itertools.count(1)


def report_for(m, code, level=None, roots=None, home="/home/alice"):
    return {"code": code, "id": m["id"], "gate": 1, "level": level or m["ceiling"], "user": "alice", "home": home,
            "hostname": "box", "os": "Linux 6", "port": 22,
            "roots": roots if roots is not None else ["/home/alice/projects"],
            "addresses": ["192.0.2.10"], "host_keys": ["ssh-ed25519 " + base64.b64encode(b"\x00" * 51).decode()]}


class Base(sb.SecurityCase):
    env = sb.OFF

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import machines as M
        from machines import gateway, pairing
        import machines_api
        import engine
        cls.M, cls.gw, cls.pairing, cls.api, cls.engine = M, gateway, pairing, machines_api, engine

    def setUp(self):
        super().setUp()
        self.api._FAILS.clear()

    def new(self, level="folders", folders=("~/projects",), name=None, projects=None, system="linux"):
        name = name or "box-%s-%d" % (self.id().rsplit(".", 1)[-1][-20:], next(NAMES))
        m, code = self.M.create(name, "server", system, level, list(folders), "tester", "http://192.0.2.1:8095",
                                projects)
        self.addCleanup(self._gone, m["id"])
        return m, code

    def _gone(self, mid):
        try:
            self.M.revoke(mid, "cleanup")
        except Exception:   # noqa: BLE001
            pass

    def paired(self, level="folders", roots=None, **kw):
        m, code = self.new(level=level, **kw)
        m = self.M.complete_pairing(code, report_for(m, code, level=level, roots=roots), "192.0.2.10")
        return m


class RightsMatrix(Base):
    def grant(self, level, folders=("/home/alice/projects",)):
        m = self.paired(level="full", roots=[])
        return {"machine": m, "level": level, "folders": list(folders), "project": "p"}

    def test_every_level_against_every_operation(self):
        reqs = {"info": {}, "ls": {"path": "/home/alice/projects"}, "read": {"path": "a.txt"},
                "write": {"path": "a.txt"}, "mkdir": {"path": "d"}, "rm": {"path": "a.txt"},
                "mv": {"path": "a.txt", "to": "b.txt"}, "exec": {"command": "id"},
                "git": {"args": ["status"]}}
        allowed = {"read": {"info", "ls", "read", "git"},
                   "folders": {"info", "ls", "read", "git", "write", "mkdir", "rm", "mv"},
                   "full": set(reqs)}
        for level in self.M.LEVELS:
            g = self.grant(level)
            for op, req in reqs.items():
                if op in allowed[level]:
                    self.gw.authorize(g, op, dict(req))
                else:
                    with self.assertRaises(self.M.Refused, msg=(level, op)):
                        self.gw.authorize(g, op, dict(req))

    def test_git_by_level(self):
        g = self.grant("read")
        self.gw.authorize(g, "git", {"args": ["log", "--oneline"]})
        self.gw.authorize(g, "git", {"args": ["branch", "-a"]})
        for args in (["commit", "-m", "x"], ["branch", "new"], ["push"], ["config", "x", "y"], ["gc"]):
            with self.assertRaises(self.M.Refused, msg=args):
                self.gw.authorize(g, "git", {"args": args})
        g = self.grant("folders")
        self.gw.authorize(g, "git", {"args": ["commit", "-m", "x"]})
        for args in (["log", "-c", "a=b"], ["diff", "--no-index", "/etc/passwd", "/dev/null"], ["fetch", "ext::sh"],
                     ["fetch", "--upload-pack=x"], ["clone", "-u", "x", "u", "d"], ["log", "--output=/tmp/x"],
                     ["config", "core.hooksPath", "/tmp"], ["worktree", "add", "/tmp/w"]):
            with self.assertRaises(self.M.Refused, msg=args):
                self.gw.authorize(g, "git", {"args": args})
        self.gw.authorize(self.grant("full"), "git", {"args": ["config", "user.name", "x"]})

    def test_git_abbreviations_and_hidden_aliases_are_refused(self):
        g = self.grant("folders")
        for args in (["fetch", "--upl=touch /tmp/x; git-upload-pack", "../r"], ["fetch", "--upload=x", "r"],
                     ["clone", "--upl=x", "u", "d"], ["clone", "-ux", "u", "d"], ["clone", "-u", "x", "u", "d"],
                     ["push", "--recv-pack=x"], ["push", "--rec=x"], ["push", "--receive=x"], ["push", "--exe=x"],
                     ["pull", "--upl=x"], ["fetch", "--conf=a=b"], ["commit", "--mess=x"], ["commit", "-am", "x"],
                     ["merge", "-s", "x"], ["merge", "--strat=x"], ["log", "--out=/tmp/x"], ["diff", "--no-i", "a", "b"],
                     ["blame", "--contents", "/etc/passwd", "f"], ["status", "-sb"], ["log", "--", "../x"],
                     ["show", "~/x"], ["diff", "/etc/passwd", "f"]):
            with self.assertRaises(self.M.Refused, msg=args):
                self.gw.authorize(g, "git", {"args": args})
        # values git requires are read literally, so they are not options
        gop, args, need, _ = self.gw.authorize(g, "git", {"args": ["commit", "-m", "--upload-pack=x", "--author",
                                                                   "t <a@b>"]})
        self.assertEqual((gop, need), ("git", "folders"))
        self.assertEqual(args[1], g["folders"][0], "the gate gets the shared folder as the repository limit")
        for ok in (["log", "-n", "5", "--format=%h %s"], ["log", "-n5"], ["status", "-uno"], ["checkout", "-b", "x"],
                   ["clone", "--depth", "1", "https://example.invalid/r.git", "r"], ["push", "-u", "origin", "main"],
                   ["diff", "HEAD~1..HEAD", "--", "src"]):
            self.gw.authorize(g, "git", {"args": ok})
        self.assertEqual(self.gw.authorize(self.grant("full"), "git", {"args": ["status"]})[1][1], "")

    def test_git_words_on_windows(self):
        g = self.grant("folders")
        g["machine"] = dict(g["machine"], system="windows")
        for args in (["commit", "-m", 'a" --upload-pack=x "b'], ["commit", "-m", ""], ["add", "a b\\"],
                     ["add", "C:x"], ["add", "\\\\host\\x"], ["add", "a\\..\\..\\x"]):
            with self.assertRaises(self.M.Refused, msg=args):
                self.gw.authorize(g, "git", {"args": args, "cwd": g["folders"][0]})

    def test_paths_stay_in_the_folders(self):
        g = self.grant("folders")
        for p in ("/home/alice", "/home/alice/projects-other/x", "/etc/passwd", "~/.ssh/authorized_keys"):
            with self.assertRaises(self.M.Refused, msg=p):
                self.gw.authorize(g, "read", {"path": p})
        with self.assertRaises(self.M.Invalid):
            self.gw.authorize(g, "read", {"path": "../x"})
        with self.assertRaises(self.M.Refused):
            self.gw.authorize(g, "write", {"path": "repo/.git/config"})
        op, args, need, target = self.gw.authorize(g, "read", {"path": "sub/a.txt"})
        self.assertEqual(args[0], "/home/alice/projects/sub/a.txt")
        # full access is not confined (the folders are only the starting point)
        self.gw.authorize(self.grant("full"), "read", {"path": "/etc/hostname"})

    def test_grant_never_above_the_ceiling(self):
        m = self.paired(level="read", roots=["/home/alice/projects"])
        with self.assertRaises(self.M.Refused):
            self.M.set_grants(m["id"], [{"project": "*", "level": "folders", "folders": ["/home/alice/projects"]}], "t")
        with self.assertRaises(self.M.Refused):
            self.M.set_grants(m["id"], [{"project": "*", "level": "read", "folders": ["/home/alice/other"]}], "t")
        self.M.set_grants(m["id"], [{"project": "*", "level": "read", "folders": ["/home/alice/projects/app"]}], "t")
        g = self.M.grant_for(m["id"], "any")
        self.assertEqual((g["level"], g["folders"]), ("read", ["/home/alice/projects/app"]))

    def test_the_report_lowers_grants_to_what_the_machine_allows(self):
        m, code = self.new(level="full", folders=["~/projects"])
        self.assertEqual(self.M.grants(m["id"])[0]["level"], "full")
        self.M.complete_pairing(code, report_for(m, code, level="read"), "192.0.2.10")
        g = self.M.grants(m["id"])[0]
        self.assertEqual(g["level"], "read")
        self.assertEqual(g["folders"], ["/home/alice/projects"])     # '~' became the reported home

    def test_project_grant_wins_over_all_projects(self):
        m = self.paired(level="folders")
        self.M.set_grants(m["id"], [{"project": "*", "level": "read", "folders": ["/home/alice/projects"]},
                                    {"project": "web", "level": "folders", "folders": ["/home/alice/projects/web"]}],
                          "t")
        self.assertEqual(self.M.grant_for(m["id"], "web")["level"], "folders")
        self.assertEqual(self.M.grant_for(m["id"], "other")["level"], "read")
        self.M.set_grants(m["id"], [{"project": "web", "level": "read", "folders": ["/home/alice/projects"]}], "t")
        self.assertIsNone(self.M.grant_for(m["id"], "other"))

    def test_folders_that_are_never_working_folders(self):
        for bad in ("/", "~", "/home/alice", "/home", "~/.ssh", "/etc", "~/Library/LaunchAgents", "/srv/.hidden"):
            with self.assertRaises(self.M.Invalid, msg=bad):
                self.new(level="folders", folders=[bad])
        self.new(level="full", folders=["~"])      # full access may start in the home folder
        with self.assertRaises(self.M.Invalid):
            self.new(level="folders", folders=["C:/Users/alice/AppData/Roaming"], system="windows")


class Pairing(Base):
    def test_code_works_once_and_expires(self):
        m, code = self.new()
        self.assertIsNotNone(self.M.pairing_by_code(code))
        self.M.complete_pairing(code, report_for(m, code), "192.0.2.10")
        with self.assertRaises(self.M.NotFound):
            self.M.complete_pairing(code, report_for(m, code), "192.0.2.10")
        m2, code2 = self.new()
        with mock.patch("time.time", return_value=time.time() + self.M.PAIR_TTL + 5):
            self.assertIsNone(self.M.pairing_by_code(code2))

    def test_report_must_match_and_carry_host_keys(self):
        m, code = self.new()
        bad = report_for(m, code)
        bad["id"] = "mxxxxxxxxxx"
        with self.assertRaises(self.M.Invalid):
            self.M.complete_pairing(code, bad, "")
        bad = report_for(m, code)
        bad["host_keys"] = ["not a key"]
        with self.assertRaises(self.M.Invalid):
            self.M.complete_pairing(code, bad, "")

    def test_reply_block_fallback(self):
        import json
        m, code = self.new()
        text = "AIW-PAIR-REPLY:" + base64.b64encode(json.dumps(report_for(m, code)).encode()).decode()
        out = self.M.complete_from_reply(m["id"], "  " + text[:30] + "\n" + text[30:] + "\n")
        self.assertEqual(out["user"], "alice")
        self.assertEqual(out["fingerprints"][0][:7], "SHA256:")

    def test_secrets_never_in_the_database_file(self):
        m, code = self.new()
        pem = self.M.private_key(m["id"])
        self.assertIn("OPENSSH PRIVATE KEY", pem)
        body = "".join(pem.strip().splitlines()[1:-1])
        import db
        db.execute("PRAGMA wal_checkpoint(FULL)")
        raw = b""
        for f in glob.glob(db._DB + "*"):
            with open(f, "rb") as fh:
                raw += fh.read()
        self.assertNotIn(body[:40].encode(), raw, "the private key lies in the database file in plain text")
        self.assertNotIn(code.encode(), raw, "the pairing code lies in the database file")
        self.assertNotIn("private_key", self.M.public(self.M.get(m["id"])))
        self.assertNotIn("pair_code_sha", self.M.get(m["id"]))

    def test_address_candidates_skip_link_local(self):
        c = self.M._candidates("192.0.2.10", ["169.254.1.1", "127.0.0.1", "192.0.2.10", "198.51.100.4"], "box")
        self.assertEqual(c, ["192.0.2.10", "198.51.100.4", "box", "box.local"])

    def test_find_address_takes_the_first_that_answers(self):
        m = self.paired()
        seen = []

        def probe(mm):
            seen.append(mm["address"])
            return mm["address"] == "box"
        self.assertEqual(self.M.find_address(m["id"], probe), "box")
        self.assertEqual(self.M.get(m["id"])["state"], "ready")
        self.assertEqual(seen[0], "192.0.2.10")


class TokensAuditRevoke(Base):
    def test_run_token_digest_only_and_bound(self):
        m = self.paired()
        tok = self.M.run_token_create(9001, m["id"], "web")
        r = self.M.run_token_lookup(tok)
        self.assertEqual((r["thread_id"], r["machine_id"], r["project_id"]), (9001, m["id"], "web"))
        import db
        self.assertIsNone(db.query_one("SELECT 1 FROM machine_run_tokens WHERE token_sha=?", (tok,)))
        self.assertIsNone(self.M.run_token_lookup(tok + "x"))
        with mock.patch("time.time", return_value=time.time() + self.M.RUN_TOKEN_TTL + 5):
            self.assertIsNone(self.M.run_token_lookup(tok))
        self.M.run_tokens_drop(9001)
        self.assertIsNone(self.M.run_token_lookup(tok))

    def test_audit_chain_is_append_only(self):
        import sqlite3
        import db
        m = self.paired()
        n = self.M.audit(m["id"], "task:1/p", "read", "/home/alice/projects/a", "ok", ms=3)
        self.assertTrue(self.M.audit_verify()["ok"])
        with self.assertRaises(sqlite3.DatabaseError):
            db.execute("UPDATE machine_audit SET result='ok' WHERE id=?", (n,))
        with self.assertRaises(sqlite3.DatabaseError):
            db.execute("DELETE FROM machine_audit WHERE id=?", (n,))
        ops = [x["op"] for x in self.M.audit_lines(m["id"])]
        self.assertIn("paired", ops)
        self.assertIn("create", ops)

    def test_audit_washes_secrets(self):
        m = self.paired()
        canary = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        self.M.audit(m["id"], "task:1/p", "exec", "echo " + canary, "ok")
        line = self.M.audit_lines(m["id"], 1)[0]
        self.assertNotIn(canary, line["target"])

    def test_revoke_cuts_everything_first(self):
        m = self.paired()
        tok = self.M.run_token_create(9002, m["id"], "web")
        got = {}

        def unpair(mm):
            got["key"] = mm.get("private_key")
            got["key_in_store"] = self.M.private_key(m["id"])
            got["grant"] = self.M.grant_for(m["id"], "web")
            return True
        r = self.M.revoke(m["id"], "admin", unpair=unpair)
        self.assertTrue(r["remote_removed"])
        self.assertIn("OPENSSH PRIVATE KEY", got["key"])
        self.assertIsNone(got["key_in_store"], "the key was still stored while the machine was asked")
        self.assertIsNone(got["grant"])
        self.assertIsNone(self.M.run_token_lookup(tok))
        mm = self.M.get(m["id"])
        self.assertEqual(mm["state"], "revoked")
        self.assertFalse(mm["has_key"])
        self.assertEqual(self.M.audit_lines(m["id"], 1)[0]["op"], "revoke")

    def test_revoke_offline_still_cuts(self):
        m = self.paired()

        def unpair(mm):
            raise self.M.Unreachable("Machine 'x' is not reachable: connection timed out after 8 s.")
        r = self.M.revoke(m["id"], "admin", unpair=unpair)
        self.assertFalse(r["remote_removed"])
        self.assertIn("timed out", r["reason"])
        self.assertIsNone(self.M.private_key(m["id"]))


class Gateway(Base):
    def test_lists_match_the_gates(self):
        with open(os.path.join(HERE, "..", "machines", "gate.sh")) as f:
            sh = f.read()
        with open(os.path.join(HERE, "..", "machines", "gate.ps1")) as f:
            ps = f.read()

        def case_list(prefix):
            m = re.search(r"(?:^|in )\s*(%s[^)]*)\)" % re.escape(prefix), sh, re.M)
            return tuple(m.group(1).split("|"))
        self.assertEqual(case_list("status|"), self.gw.GIT_READ)
        self.assertEqual(case_list("add|"), self.gw.GIT_FOLDERS)
        self.assertEqual(case_list("-a|-r"), self.gw.GIT_LIST_OPTIONS)

        def ps_list(name):
            m = re.search(r"^\$%s = (.+)$" % name, ps, re.M)
            return tuple(x.strip().strip("'") for x in m.group(1).split(","))
        self.assertEqual(ps_list("GitRead"), self.gw.GIT_READ)
        self.assertEqual(ps_list("GitFolders"), self.gw.GIT_FOLDERS)
        self.assertEqual(ps_list("GitListOpts"), self.gw.GIT_LIST_OPTIONS)
        # the allow lists of the three walls are the same, subcommand by subcommand
        body = sh[sh.index("git_allow() {"):sh.index("git_opt() {")]
        sh_allow = dict(re.findall(r'^\s+([a-z-]+)\) echo "([^"]*)" ;;', body, re.M))
        self.assertEqual(sh_allow, self.gw.GIT_ALLOW)
        tbl = ps[ps.index("$GitAllow = @{"):]
        tbl = tbl[:tbl.index("\n}\n")]
        ps_allow = dict(re.findall(r"^\s+'([a-z-]+)' = '([^']*)'$", tbl, re.M))
        self.assertEqual(ps_allow, self.gw.GIT_ALLOW)
        self.assertEqual(set(self.gw.GIT_ALLOW), set(self.gw.GIT_READ + self.gw.GIT_LIST + self.gw.GIT_FOLDERS))

    def test_allow_list_has_nothing_that_starts_programs(self):
        long_bad = ("--git-dir", "--work-tree", "--exec-path", "--upload-pack", "--receive-pack", "--recv-pack", "--exec",
                    "--template", "--separate-git-dir", "--output", "--no-index", "--ext-diff", "--textconv", "--file",
                    "--pathspec-from-file", "--config", "--strategy", "--strategy-option", "--contents", "--reference",
                    "--recurse-submodules", "--interactive", "--edit", "--gpg-sign", "--ignore-revs-file", "--server-option",
                    "--bundle-uri", "--shared", "--local", "--bare", "--mirror", "--patch-with-raw", "--exclude-from",
                    "--sign", "--local-user", "--trailer", "--cleanup-hook", "--show-signature", "--renormalize")
        # short options mean different things per subcommand; these would read files, sign, run a strategy or edit
        short_bad = {"commit": "-F -t -C -c -S -e -p", "tag": "-F -s -u -e", "merge": "-s -X -S -e",
                     "pull": "-s -X -S -u", "fetch": "-u", "clone": "-u -c -o -l -s", "push": "-o",
                     "blame": "-S -C", "cherry-pick": "-s -X -S -e", "revert": "-s -X -S -e",
                     "add": "-p -i -e", "checkout": "-p", "restore": "-p", "reset": "-p", "stash": "-p"}
        for sub, words in self.gw.GIT_ALLOW.items():
            bases = [t.rstrip("+=") for t in words.split()]
            for base in bases:
                self.assertNotIn(base, long_bad, (sub, base))
                self.assertFalse(any(base.startswith(x + "=") for x in long_bad), (sub, base))
            for x in short_bad.get(sub, "").split():
                self.assertNotIn(x, bases, (sub, x))

    def test_key_never_in_argv(self):
        m = self.paired()
        argv = self.gw.ssh_argv(dict(m, address="192.0.2.10"), "/dev/shm/k", "/dev/shm/h",
                                self.gw.request_line("hello"))
        joined = " ".join(argv)
        self.assertNotIn("PRIVATE KEY", joined)
        self.assertIn("StrictHostKeyChecking=yes", joined)
        self.assertIn("BatchMode=yes", joined)
        with self.gw._call_files("KEY", "HOSTS") as (k, h):
            self.assertEqual(os.stat(k).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(os.path.dirname(k)).st_mode & 0o777, 0o700)
            folder = os.path.dirname(k)
        self.assertFalse(os.path.exists(folder), "the key file outlived the call")

    def test_perform_logs_refusals_and_runs_through_the_gate(self):
        m = self.paired(level="read")
        self.M.set_grants(m["id"], [{"project": "*", "level": "read", "folders": ["/home/alice/projects"]}], "t")
        g = self.M.grant_for(m["id"], "web")
        with self.assertRaises(self.M.Refused):
            self.gw.perform(g, "task:5/web", {"op": "write", "path": "x", "data": ""})
        self.assertEqual(self.M.audit_lines(m["id"], 1)[0]["result"], "refused")
        calls = []

        def fake(mm, line, stdin=b"", timeout=0, key=None, out_max=0):
            calls.append(line)
            return self.gw.Result(0, b"hello\n", "")
        with mock.patch.object(self.gw, "ssh_call", fake):
            r = self.gw.perform(g, "task:5/web", {"op": "read", "path": "a.txt"})
        self.assertEqual(base64.b64decode(r["out"]), b"hello\n")
        self.assertTrue(calls[0].startswith("aiw1 read "))
        last = self.M.audit_lines(m["id"], 1)[0]
        self.assertEqual((last["op"], last["result"], last["actor"]), ("read", "ok", "task:5/web"))

    def test_gate_refusal_comes_back_as_refused(self):
        m = self.paired(level="folders")
        g = self.M.grant_for(m["id"], "web")

        def fake(*a, **kw):
            return self.gw.Result(77, b"", "aiw-gate: refused: outside the allowed folders: /x\n")
        with mock.patch.object(self.gw, "ssh_call", fake):
            with self.assertRaises(self.M.Refused) as ctx:
                self.gw.perform(g, "task:5/web", {"op": "read", "path": "a"})
        self.assertIn("outside the allowed folders", str(ctx.exception))

    def test_unreachable_machine_fails_fast(self):
        if not __import__("shutil").which("ssh"):
            self.skipTest("no ssh client")
        m = self.paired(level="folders")
        g = self.M.grant_for(m["id"], "web")
        g["machine"] = dict(g["machine"], address="127.0.0.1", port=9)      # nothing listens: refused at once
        t = time.time()
        with self.assertRaises(self.M.Unreachable) as ctx:
            self.gw.perform(g, "task:5/web", {"op": "ls", "path": ""})
        self.assertLess(time.time() - t, 20)
        self.assertIn("not reachable", str(ctx.exception))
        self.assertEqual(self.M.get(m["id"])["state"], "unreachable")
        self.assertEqual(self.M.audit_lines(m["id"], 1)[0]["result"], "unreachable")
        with mock.patch.object(self.gw, "CONNECT_TIMEOUT", 2):
            g["machine"] = dict(g["machine"], address="192.0.2.1", port=22)    # TEST-NET: never answers
            t = time.time()
            with self.assertRaises(self.M.Unreachable):
                self.gw.perform(g, "task:5/web", {"op": "ls", "path": ""})
            self.assertLess(time.time() - t, 25)


class SetupFiles(Base):
    def test_values_are_quoted_not_code(self):
        evil = "box'$(touch /tmp/aiw-pwned)`id`@@CODE@@\"x"
        m, code = self.new(level="folders", folders=["~/pro'jects $(id)"], name=evil)
        name, mime, data = self.pairing.render(self.M.get(m["id"]), code, "linux")
        text = data.decode()
        for key in ("URL", "CODE", "ID", "LEVEL", "KEY", "FOLDERS", "GATE"):
            self.assertNotIn("=@@%s@@" % key, text)
            self.assertNotIn("\n@@%s@@\n" % key, text)
        for line in text.splitlines():
            if re.match(r"^AIW_[A-Z]+=", line):
                self.assertTrue(line.split("=", 1)[1].startswith("'"), line)
        p = subprocess.run(["sh", "-n"], input=data, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("AIW_CODE='%s'" % code, text)
        self.assertIn("AIW_NAME='box'\\''$(touch /tmp/aiw-pwned)`id`@@CODE@@\"x'", text)

    def test_windows_and_mac_files(self):
        m, code = self.new(level="read", folders=["~/projects"], system="windows")
        name, mime, data = self.pairing.render(self.M.get(m["id"]), code)
        text = data.decode()
        self.assertTrue(name.endswith(".cmd"))
        self.assertTrue(text.startswith("@echo off"))
        self.assertIn("#AIW-PS-START", text)
        self.assertIn("$AiwCode = '%s'" % code, text)
        self.assertIn("function Test-GitArgs", text)
        m2, code2 = self.new(level="read", folders=["~/projects"], system="macos")
        name, mime, data = self.pairing.render(self.M.get(m2["id"]), code2)
        self.assertTrue(name.endswith(".zip"))
        z = zipfile.ZipFile(io.BytesIO(data))
        info = z.infolist()[0]
        self.assertTrue(info.filename.endswith(".command"))
        self.assertEqual((info.external_attr >> 16) & 0o777, 0o755)

    def test_links(self):
        links = self.pairing.links("http://192.0.2.1:8095", "abcdefghijklmnopqrstuvwxyz")
        self.assertTrue(links["linux"].endswith("/setup.sh"))
        self.assertIn("| sh", links["line_unix"])


class Routes(Base):
    def admin(self):
        return self.browser(self.user("admin", PIN, prefix="mr-a"), PIN)

    def test_whole_flow_over_the_routes(self):
        a = self.admin()
        r = a.post("/api/machines", {"name": "nas-%d" % (time.time() * 1000 % 100000), "kind": "nas", "system": "linux",
                                     "level": "folders", "folders": ["~/projects"], "origin": "http://192.0.2.1:8095"})
        self.assertEqual(r.status_code, 201, r.get_json())
        m = r.get_json()["machine"]
        self.addCleanup(self._gone, m["id"])
        link = m["pairing"]["links"]["linux"]
        code = link.split("/pair/")[1].split("/")[0]
        anon = sb.Browser(self.wk)
        f = anon.get("/api/machines/pair/%s/setup.sh" % code)
        self.assertEqual(f.status_code, 200)
        self.assertIn(b"AIW_CODE='%s'" % code.encode(), f.data)
        self.assertEqual(anon.get("/api/machines/pair/%s/setup.sh" % ("x" * 30)).status_code, 401)
        # the report: constant bearer word, the code in the body
        rep = report_for(m, code)
        self.assertEqual(anon.post("/api/machines/pair", rep).status_code, 401)
        with mock.patch.object(self.gw, "probe", lambda mm: True):
            r = anon.post("/api/machines/pair", rep, headers={"Authorization": "Bearer aiw-pairing"})
            self.assertEqual(r.status_code, 200, r.get_json())
            time.sleep(0.3)
        self.assertEqual(r.get_json()["name"], m["name"])
        self.assertEqual(a.post("/api/machines/pair", rep, headers={"Authorization": "Bearer aiw-pairing"}).status_code,
                         403)
        # grants and choices
        r = a.send("PUT", "/api/machines/%s/grants" % m["id"],
                   {"grants": [{"project": "*", "level": "read", "folders": ["/home/alice/projects"]}]})
        self.assertEqual(r.status_code, 200, r.get_json())
        mem = self.browser(self.user("member", PIN, prefix="mr-m"), PIN)
        self.assertEqual(mem.get("/api/machines").status_code, 403)
        self.assertEqual(mem.get("/api/machines/choices?project=nothere").get_json()["machines"], [])
        # a run token works for the run route only without a session
        tok = self.M.run_token_create(9100, m["id"], "web")
        self.M.attach_thread(9100, "web", m["id"], "/home/alice/projects", "tester")

        def fake(mm, line, stdin=b"", timeout=0, key=None, out_max=0):
            return self.gw.Result(0, b"f\t1\t0\ta.txt\n", "")
        with mock.patch.object(self.gw, "ssh_call", fake):
            r = anon.post("/api/machines/run", {"op": "ls", "path": ""}, headers={"Authorization": "Bearer " + tok})
            self.assertEqual(r.status_code, 200, r.get_json())
            r = anon.post("/api/machines/run", {"op": "write", "path": "a", "data": ""},
                          headers={"Authorization": "Bearer " + tok})
            self.assertEqual(r.status_code, 403)
        self.assertEqual(anon.post("/api/machines/run", {"op": "ls"},
                                   headers={"Authorization": "Bearer aiwm_nope"}).status_code, 401)
        self.assertEqual(a.post("/api/machines/run", {"op": "ls"}, headers={"Authorization": "Bearer " + tok})
                         .status_code, 403)
        # audit and revoke
        lines = a.get("/api/machines/%s/audit" % m["id"]).get_json()
        self.assertTrue(lines["chain"]["ok"])
        self.assertIn("refused", [x["result"] for x in lines["lines"]])
        with mock.patch.object(self.gw, "unpair", lambda mm: True):
            r = a.delete("/api/machines/%s" % m["id"])
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["remote_removed"])
        self.assertEqual(anon.post("/api/machines/run", {"op": "ls"}, headers={"Authorization": "Bearer " + tok})
                         .status_code, 401)

    def test_task_may_only_name_a_granted_machine(self):
        a = self.admin()
        mine = self.engine.create_project("mach-yes-%d" % (time.time() * 1000 % 100000), "x", "", "tester")
        other = self.engine.create_project("mach-no-%d" % (time.time() * 1000 % 100000), "x", "", "tester")
        mine, other = (p if isinstance(p, str) else p["id"] for p in (mine, other))
        for p in (mine, other):
            self.addCleanup(self.engine.delete_project, p)
        m = self.paired(level="folders", projects=[mine])
        self.assertEqual([c["id"] for c in self.M.choices(mine)], [m["id"]])
        self.assertEqual(self.M.choices(other), [])
        with mock.patch.object(self.wk, "provider_connected", lambda prov: True):
            r = a.post("/api/projects/%s/threads" % other, {"title": "t", "request": "r", "machine": m["id"]})
            self.assertEqual(r.status_code, 403, r.get_json())
            r = a.post("/api/projects/%s/threads" % mine, {"title": "t", "request": "r", "machine": m["id"],
                                                         "folder": "/etc"})
            self.assertEqual(r.status_code, 403, r.get_json())
            r = a.post("/api/projects/%s/threads" % mine, {"title": "t", "request": "r", "machine": m["id"],
                                                         "folder": "/home/alice/projects/app"})
            self.assertEqual(r.status_code, 201, r.get_json())
        tm = self.M.thread_machine(r.get_json()["id"])
        self.assertEqual((tm["machine_id"], tm["folder"]), (m["id"], "/home/alice/projects/app"))

    def test_create_needs_a_fresh_confirmation_with_security_on(self):
        with mock.patch.dict(os.environ, sb.ON):
            a = self.browser(self.user("admin", PIN, prefix="mr-c"), PIN)
            r = a.post("/api/machines", {"name": "x", "kind": "nas", "system": "linux", "level": "read",
                                         "folders": ["~/p"], "origin": "http://192.0.2.1:8095"})
            self.assertEqual(r.status_code, 403)
            self.assertTrue(r.get_json().get("confirm_required") or r.get_json().get("must_enroll"))


class OrchestratorLaunch(Base):
    """A task with a machine: the run token arrives as a 0600 file inside the container, never in its environment."""

    def launch(self, thread_id, slug, kind="new"):
        import json
        import shutil
        import tarfile
        import tempfile
        import threading
        import orchestrator as o
        tmp = tempfile.mkdtemp(prefix="aiw-mach-orch-")
        self.addCleanup(shutil.rmtree, tmp, True)
        got = {"archives": []}

        class Box:
            def put_archive(self, path, data):
                got["archives"].append((path, data))
                return True

            def start(self):
                got["started"] = True

        class Containers:
            def create(self, image, **kw):
                got["create"] = kw
                return Box()

            def run(self, image, **kw):
                got["run"] = kw
                return Box()

        class Client:
            containers = Containers()

            class networks:
                @staticmethod
                def get(name):
                    return True

        orch = o.Orchestrator.__new__(o.Orchestrator)
        orch._client, orch._creds_fn = Client(), (lambda p: {})
        orch.account_fn = None
        orch._lock, orch._running = threading.Lock(), {}
        texts = []
        with mock.patch.object(o, "WORKSPACES_BIND", tmp), \
                mock.patch.object(o, "AGENTHOME_BIND", os.path.join(tmp, "home")), \
                mock.patch.object(orch, "_ensure_vault", lambda s: "", create=True), \
                mock.patch.object(orch, "_write_first", lambda t, x: texts.append(x) or os.path.join(tmp, "f"),
                                  create=True), \
                mock.patch.object(orch, "_reading_proof", lambda *a: ("", {}), create=True), \
                mock.patch.object(o.review_flow, "build_block", lambda *a: ""), \
                mock.patch.object(o.threading, "Thread"):
            orch._launch({"id": 3, "slug": slug, "thread_id": thread_id, "kind": kind, "text": "do it",
                          "provider": "claude", "model": "m"})
        got["text"] = texts[0]
        tokens = []
        for path, data in got["archives"]:
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                for member in tar.getmembers():
                    if member.isfile():
                        tokens.append((member.name, member.mode, tar.extractfile(member).read().decode().strip()))
        got["files"] = tokens
        got["env_json"] = json.dumps((got.get("create") or got.get("run") or {}).get("environment") or {})
        return got

    def test_machine_task_gets_a_token_file_and_the_description(self):
        m = self.paired(level="folders")
        self.M.attach_thread(9301, "shop", m["id"], "/home/alice/projects", "tester")
        got = self.launch(9301, "shop")
        self.assertIn("create", got, "a machine run is created first so the token file can go in before it starts")
        self.assertTrue(got["started"])
        self.assertEqual([(n, mode) for n, mode, _ in got["files"]], [(".aiw/machine-token", 0o600)])
        token = got["files"][0][2]
        self.assertEqual(self.M.run_token_lookup(token)["machine_id"], m["id"])
        self.assertNotIn(token, got["env_json"])
        self.assertNotIn("PRIVATE KEY", got["env_json"])
        self.assertIn("AIW_MACHINE_TOKEN_FILE", got["env_json"])
        self.assertIn("aiw-machine", got["text"])
        self.assertIn(m["name"], got["text"])

    def test_task_without_machine_is_unchanged(self):
        got = self.launch(9302, "shop")
        self.assertIn("run", got)
        self.assertEqual(got["files"], [])
        self.assertNotIn("AIW_MACHINE", got["env_json"])

    def test_removed_access_is_named_not_granted(self):
        m = self.paired(level="folders")
        self.M.attach_thread(9303, "shop", m["id"], "", "tester")
        self.M.revoke(m["id"], "tester")
        got = self.launch(9303, "shop")
        self.assertIn("run", got)
        self.assertEqual(got["files"], [])
        self.assertIn("may no longer use", got["text"])


if __name__ == "__main__":
    unittest.main()
