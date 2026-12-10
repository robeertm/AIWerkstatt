"""Compaction at natural pauses: a follow-up that arrives while the agent is idle and the context is large (60 % of an
effective window) is fed only AFTER a `/compact` that carries an instruction on what to keep; below the threshold nothing
changes. Runs agent-runner/session.py against a fake `claude`.
Run: cd backend && python3 -m unittest tests.test_session_compact_pause     (~25 s)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SESSION = os.path.join(HERE, "..", "..", "agent-runner", "session.py")

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
sid = "11111111-2222-4333-8444-555555555555"
ctx = int(os.environ["FAKE_CTX"])


def out(o):
    o.setdefault("session_id", sid)
    print(json.dumps(o), flush=True)


out({"type": "system", "subtype": "init"})
for line in sys.stdin:
    if not line.strip():
        continue
    with open(os.environ["FAKE_INPUT"], "a") as f:
        f.write(line)
    text = json.loads(line)["message"]["content"]
    if text.startswith("/compact"):
        out({"type": "system", "subtype": "status", "status": "compacting"})
        ctx = 20000
        out({"type": "system", "subtype": "status", "status": None, "compact_result": "success"})
        out({"type": "result", "subtype": "success", "is_error": False, "result": ""})
        continue
    out({"type": "assistant", "message": {"role": "assistant", "usage": {
        "input_tokens": 5, "cache_read_input_tokens": ctx - 20, "cache_creation_input_tokens": 15},
        "content": [{"type": "text", "text": "ok"}]}})
    out({"type": "result", "subtype": "success", "is_error": False, "result": "Done."})
'''


class CompactPause(unittest.TestCase):
    def run_session(self, ctx, followup=True):
        t = tempfile.mkdtemp(prefix="aiw-cp-")
        self.addCleanup(shutil.rmtree, t, True)
        bindir = os.path.join(t, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "claude"), "w") as f:
            f.write(FAKE_CLAUDE)
        os.chmod(os.path.join(bindir, "claude"), 0o755)
        for d in ("events", "inbox", "usage", "wt", "vault/demo"):
            os.makedirs(os.path.join(t, d))
        first = os.path.join(t, "first.txt")
        with open(first, "w") as f:
            f.write("Do the task.")
        env = dict(os.environ)
        env.update({
            "PATH": bindir + os.pathsep + env.get("PATH", ""), "WK_SLUG": "demo", "WK_THREAD_ID": "7",
            "WK_REPO": "local/demo", "WK_WT": os.path.join(t, "wt"), "WK_MODEL": "claude-haiku-5-5",
            "WK_FIRST_MSG_FILE": first, "WK_FIRST_TASK": "100", "WK_EVENTS": os.path.join(t, "events"),
            "WK_INBOX": os.path.join(t, "inbox"), "WK_RUNLOG": os.path.join(t, "run.log"),
            "WK_USAGE_DIR": os.path.join(t, "usage"), "WK_IDLE_TIMEOUT": "6", "WK_STALL_TIMEOUT": "60",
            "WK_STREAM_RETRY_MAX": "0", "AIW_API_RETRY_DELAYS": "", "AIW_KNOWLEDGE_DIR": os.path.join(t, "vault/demo"),
            "FAKE_CTX": str(ctx), "FAKE_INPUT": os.path.join(t, "input.jsonl"),
        })
        for k in ("CLAUDE_CODE_OAUTH_TOKEN", "AIW_MEMORY_DIR", "WK_COMPACT_PAUSE_PCT"):
            env.pop(k, None)

        def inject():
            time.sleep(2.5)
            with open(os.path.join(t, "inbox", "1.json"), "w") as f:
                json.dump({"kind": "followup", "id": 101, "text": "Here is the follow-up."}, f)
        if followup:
            threading.Thread(target=inject, daemon=True).start()
        r = subprocess.run([sys.executable, SESSION], env=env, capture_output=True, text=True, timeout=90)
        sent = [json.loads(x)["message"]["content"] for x in open(env["FAKE_INPUT"])] if os.path.exists(env["FAKE_INPUT"]) else []
        events = []
        for n in sorted(os.listdir(os.path.join(t, "events"))):
            if n.endswith(".json") and not n.startswith(("status", "limit")):
                with open(os.path.join(t, "events", n)) as f:
                    events.append(json.load(f))
        return sent, [(e["type"], e["text"]) for e in events], r

    def test_large_context_compacts_before_the_follow_up(self):
        sent, pairs, r = self.run_session(150000)
        self.assertEqual(len(sent), 3, (sent, r.stderr[-400:]))
        self.assertTrue(sent[1].startswith("/compact "), sent)
        self.assertIn("follow-up", sent[1])
        self.assertEqual(sent[2], "Here is the follow-up.")
        self.assertTrue(any(t == "progress" and "compacts it briefly" in x for t, x in pairs), pairs)
        self.assertTrue(any(t == "reply" and x == "Done." for t, x in pairs), pairs)

    def test_small_context_is_untouched(self):
        sent, pairs, r = self.run_session(50000)
        self.assertEqual(len(sent), 2, sent)
        self.assertFalse(any(s.startswith("/compact") for s in sent))


if __name__ == "__main__":
    unittest.main()
