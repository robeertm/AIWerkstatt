"""Washing of text (entry S2): one net of rules, the replacement names the rule, the value never leaves.

Run: cd backend && python3 -m unittest tests.test_wash
Stand-ins for credentials are assembled at run time; no literal in this file looks like a real one.
"""
import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore  # noqa: E402  (sets up the temporary data dirs)

from firm import events, store, switches, wash  # noqa: E402
from scrub import scan  # noqa: E402

GH = "".join(["gh", "p_", "Ab1" * 8])
SK = "".join(["sk-", "ant-", "q" * 30])
AWS = "".join(["AK", "IA", "ABCDEFGHIJKLMNOP"])
JWT = ".".join(["ey" + "J" + "hbGciOiJIUzI1NiJ9", "ey" + "J" + "zdWIiOiIxMjM0NTY3ODkwIn0", "dozjgNryP4J3jVmNHl0w5N"])
HEXKEY = "9f2c" * 10
SHA = "0a1b2c3d" * 5          # 40 hex characters: a commit hash must survive in text between people
PEM = "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIabc\ndef\n-----END " + "RSA PRIVATE KEY-----"
ALL = {"gh": GH, "sk": SK, "aws": AWS, "jwt": JWT}


class Net(unittest.TestCase):
    def test_there_is_one_net_and_it_is_the_scanner_rule_file(self):
        names = [r["name"] for r in scan.wash_rules()]
        self.assertEqual(len(names), len(set(names)), "rule names are unique")
        for must in ("github_pat_classic", "anthropic_key", "aws_access_key", "private_key_full", "bearer_header",
                     "url_credentials", "jwt", "long_hex"):
            self.assertIn(must, names)
        # no second list of patterns in the washing module: its only regex is the control-character filter
        with open(wash.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(len(re.findall(r"re\.compile\(", src)), 1)
        # text-only rules do not reach the file scan, file-only rules do not reach the washing
        scan_names = [n for n, _, _ in scan.load_rules(overlay="")["rules"]]
        self.assertNotIn("bearer_header", scan_names)
        self.assertIn("github_pat_classic", scan_names)
        self.assertNotIn("private_ipv4", names)
        self.assertNotIn("generic_secret_assignment", names)

    def test_the_leak_scanner_still_finds_what_it_found(self):
        d = tempfile.mkdtemp(prefix="aiw-wash-scan-")
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "a.txt"), "w") as f:
            f.write("x = %s\n" % GH)
        res = scan.scan_tree(d, overlay="")
        self.assertEqual(res["blocking"], 1)
        self.assertEqual(res["findings"][0]["rule"], "github_pat_classic")


class Redaction(unittest.TestCase):
    def test_each_credential_shape_is_replaced_and_named(self):
        cases = [(GH, "github_pat_classic"), (SK, "anthropic_key"), (AWS, "aws_access_key"), (JWT, "jwt"),
                 (PEM, "private_key_full"), ("Authorization: Bearer abcdefghijklmnop", "bearer_header"),
                 ("password: hunter22x", "secret_assignment")]
        for value, rule in cases:
            out = wash.clean("before %s after" % value)
            self.assertIn("[redacted:%s]" % rule, out, rule)
            self.assertNotIn(value.split("\n")[1] if "\n" in value else value.split(" ")[-1], out)
            self.assertTrue(out.startswith("before") and out.endswith("after") or rule == "private_key_full", out)

    def test_the_value_never_survives_in_any_profile(self):
        for strict in (True, False):
            text = " | ".join(ALL.values())
            out = wash.clean(text, strict=strict)
            for v in ALL.values():
                self.assertNotIn(v, out)

    def test_credentials_inside_a_url(self):
        out = wash.clean("clone https://user:pa55word@git.example/x.git then https://h.example/p?token=abc12345&k=1")
        self.assertIn("https://[redacted:url_credentials]@git.example/x.git", out)
        self.assertIn("?token=[redacted:url_query_secret]&k=1", out)
        self.assertNotIn("pa55word", out)
        self.assertNotIn("abc12345", out)

    def test_long_hex_depends_on_the_profile(self):
        self.assertIn("[redacted:long_hex]", wash.clean("key " + HEXKEY))
        self.assertEqual(wash.clean("merged " + SHA, strict=False), "merged " + SHA, "a commit hash stays in chat text")
        self.assertIn("[redacted:long_hex]", wash.clean("merged " + SHA))            # reports and mail: strict
        self.assertNotIn("long_hex", wash.findings("merged " + SHA))

    def test_washing_twice_changes_nothing(self):
        once = wash.clean("a %s b password: hunter22x c %s" % (GH, HEXKEY))
        self.assertEqual(wash.clean(once), once)
        self.assertFalse(wash.dirty(once))
        self.assertTrue(wash.dirty(GH))

    def test_limit_folding_and_control_characters(self):
        self.assertEqual(wash.clean("a\x00b\r\nc"), "ab\nc")
        self.assertEqual(wash.clean("a\n\n b", multiline=False), "a b")
        self.assertEqual(len(wash.clean("x" * 500, limit=100)), 100)
        self.assertEqual(wash.clean(None), "")

    def test_ordinary_text_is_left_alone(self):
        text = "Fix the login page (issue 42): the token field was too narrow, see https://example.org/docs"
        self.assertEqual(wash.clean(text, strict=False), text)
        self.assertFalse(wash.looks_secret(text))
        self.assertFalse(wash.looks_secret("def f(token=None): return token"))
        self.assertFalse(wash.looks_secret("token = request.args"))
        self.assertTrue(wash.dirty("password: abcd"), "the strict profile keeps the broad assignment rule")


class LooksSecret(unittest.TestCase):
    def test_flags_credentials_and_names_the_rules_not_the_value(self):
        self.assertTrue(wash.looks_secret("here: " + GH))
        self.assertTrue(wash.looks_secret("password = hunter22x"))
        self.assertFalse(wash.looks_secret("merged " + SHA))
        self.assertEqual(wash.findings("a %s b %s" % (GH, GH)), ["github_pat_classic"])
        self.assertNotIn(GH, json.dumps(wash.findings("a " + GH)))


class Structured(unittest.TestCase):
    def test_clean_data_washes_every_string_and_keeps_the_shape(self):
        obj = {"a": GH, "n": 7, "ok": True, "nested": {"l": ["x", SK, {"deep": "Bearer abcdefghijklmnop"}]}, "none": None}
        out = wash.clean_data(obj)
        self.assertEqual(set(out), set(obj))
        self.assertEqual((out["n"], out["ok"], out["none"]), (7, True, None))
        self.assertEqual(out["nested"]["l"][0], "x")
        flat = json.dumps(out)
        for v in (GH, SK):
            self.assertNotIn(v, flat)
        self.assertIn("[redacted:", flat)
        self.assertIn(GH, json.dumps(obj), "the input is not changed")

    def test_clean_data_is_bounded_in_depth(self):
        deep = cur = {}
        for _ in range(40):
            cur["x"] = {}
            cur = cur["x"]
        wash.clean_data(deep)           # no RecursionError

    def test_the_log_line_has_rules_and_counts_never_the_value(self):
        with self.assertLogs("aiwerkstatt.wash", level="INFO") as cm:
            wash.clean("a %s b" % GH, where="chat")
        line = "\n".join(cm.output)
        self.assertIn("chat", line)
        self.assertIn("github_pat_classic", line)
        self.assertNotIn(GH, line)
        self.assertNotIn("Ab1Ab1", line)


class OnTheEventBus(FreshStore):
    def test_event_payload_is_washed_when_the_area_is_on(self):
        eid = events.emit("probe.done", {"title": "deploy with " + GH, "n": 3, "list": [SK]})
        row = store.query_one("SELECT payload FROM firm_events WHERE id=?", (eid,))
        self.assertNotIn(GH, row["payload"])
        self.assertNotIn(SK, row["payload"])
        self.assertIn("[redacted:github_pat_classic]", row["payload"])
        self.assertEqual(json.loads(row["payload"])["n"], 3)

    def test_area_off_leaves_the_payload_as_it_was(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_SECRETS": "off"}):
            self.assertFalse(switches.enabled("secrets"))
            eid = events.emit("probe.done", {"title": GH})
        self.assertIn(GH, store.query_one("SELECT payload FROM firm_events WHERE id=?", (eid,))["payload"])


class InTheApp(unittest.TestCase):
    """Chat text, the timeline, the knowledge notes and the live feed, as the engine hands them out."""

    @classmethod
    def setUpClass(cls):
        try:
            import engine
        except ModuleNotFoundError as e:   # pragma: no cover
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.engine = engine

    def setUp(self):
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "on"})
        p.start()
        self.addCleanup(p.stop)
        self.d = tempfile.mkdtemp(prefix="aiw-wash-eng-")
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_chat_text_is_washed_and_a_commit_hash_stays(self):
        out = self.engine._wash_text("use %s then merge %s" % (GH, SHA), "chat")
        self.assertNotIn(GH, out)
        self.assertIn(SHA, out)

    def test_switch_off_leaves_chat_text(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            self.assertEqual(self.engine._wash_text(GH, "chat"), GH)

    def test_knowledge_notes_are_washed_when_shown(self):
        os.makedirs(os.path.join(self.d, "proj"))
        with open(os.path.join(self.d, "proj", "notes.md"), "w") as f:
            f.write("# Notes\nthe key is %s\n" % GH)
        with mock.patch.object(self.engine, "VAULT_DIR", self.d):
            res = self.engine.vault_read("proj")
        self.assertNotIn(GH, json.dumps(res))
        self.assertIn("[redacted:github_pat_classic]", res["files"][0]["content"])

    def test_live_feed_entries_are_washed(self):
        os.makedirs(os.path.join(self.d, "ev"))
        with open(os.path.join(self.d, "ev", "live-9.jsonl"), "w") as f:
            f.write(json.dumps({"type": "tool", "text": "export TOKEN=" + GH, "full": "curl -H 'Authorization: Bearer "
                                + "abcdefghijklmnop'", "ts": 1}) + "\n")
        eng = self.engine
        with mock.patch.object(eng, "EVENTS_DIR", os.path.join(self.d, "ev")), \
                mock.patch.object(eng, "thread_session", return_value=None), \
                mock.patch.object(eng, "_live_meta", return_value=(None, None)), \
                mock.patch.object(eng, "live_vitals", return_value={}), \
                mock.patch.object(eng, "task_timing", return_value={}), \
                mock.patch.object(eng.db, "query_one", return_value=None):
            res = eng.read_live(9, 0)
        flat = json.dumps(res)
        self.assertNotIn(GH, flat)
        self.assertNotIn("abcdefghijklmnop", flat)
        self.assertEqual(res["entries"][0]["ts"], 1)


if __name__ == "__main__":
    unittest.main()
