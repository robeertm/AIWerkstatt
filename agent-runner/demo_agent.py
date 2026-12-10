#!/usr/bin/env python3
"""Demo builder — the zero-config provider. No API key, no network: it turns each
request into a small, real, self-contained web page in the workspace so a fresh
`docker compose up` produces a working live app immediately (and powers the
end-to-end self-test). Speaks the same stream-json shape the Claude adapter parses.
"""
import json
import os
import sys
import time

SESSION = "demo-%d" % (time.time_ns() % 1_000_000)


def emit(o):
    sys.stdout.write(json.dumps(o) + "\n")
    sys.stdout.flush()


def page(request, n):
    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Built by AIWerkstatt</title>
<style>
:root{{color-scheme:light dark}}
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;font-family:ui-rounded,system-ui,sans-serif;
background:radial-gradient(1200px 600px at 20% -10%,#6e56cf33,transparent),#0f1020;color:#e5e7eb}}
.card{{max-width:34rem;margin:2rem;padding:2.2rem;border-radius:20px;background:#161a2e;
border:1px solid #ffffff18;box-shadow:0 20px 60px #0008}}
h1{{margin:.2rem 0 .6rem;font-size:1.6rem}}
.req{{padding:.9rem 1rem;border-radius:12px;background:#0f1020;border:1px solid #ffffff14;color:#c7d2fe;margin:.8rem 0 1.4rem}}
button{{font:inherit;font-weight:700;border:0;border-radius:12px;padding:.7rem 1.1rem;cursor:pointer;
background:#6e56cf;color:#fff}}
.count{{font-size:2.4rem;font-weight:800;margin:.4rem 0;font-variant-numeric:tabular-nums}}
.foot{{margin-top:1.4rem;opacity:.6;font-size:.8rem}}
</style></head>
<body><div class="card">
<div style="font-size:2rem">🛠️</div>
<h1>Your AIWerkstatt demo app</h1>
<div>You asked for:</div>
<div class="req">{req}</div>
<div class="count" id="c">0</div>
<button onclick="document.getElementById('c').textContent=++window.n">Tap me</button>
<script>window.n=0</script>
<div class="foot">Built live in a container · revision {n} · connect a real AI provider for the full experience.</div>
</div></body></html>""".format(req=(request or "a little demo").replace("<", "&lt;")[:300], n=n)


QUESTION_MARK = "QUESTION TO THE CHIEF:"   # same marker as backend/firm/chief.py (a test compares)


def _short(text, n):
    """A title of at most n characters, cut at a word end with an ellipsis (same rule as backend/firm/titles.py)."""
    s = " ".join(str(text or "").split())
    if len(s) <= n:
        return s
    cut = s[:n - 1]
    if s[len(cut)] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:.-\u2013\u2014") + "\u2026"


def _aiw_argv():
    aiw = os.environ.get("AIW_CLI") or "aiw"
    return [aiw] if os.path.sep not in aiw else [sys.executable, aiw]


def _aiw(*args):
    """Run one `aiw` command; (exit code, parsed JSON or None, stderr)."""
    import subprocess
    try:
        r = subprocess.run(_aiw_argv() + [str(a) for a in args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, None, str(e)[:200]
    try:
        data = json.loads(r.stdout) if r.stdout.strip() else None
    except ValueError:
        data = None
    return r.returncode, data, (r.stderr or "").strip()[:200]


def _pick_project(projects, text):
    """The project a request names (id or name), else the newest one; None without any project."""
    low = str(text).lower()
    for p in projects:
        for k in (p.get("id"), p.get("name")):
            if k and str(k).lower() in low:
                return p
    return projects[0] if projects else None


def chief_turn(content):
    """Demo Chief (AIW_CHIEF=1): no model, no key, but it really steers, so a fresh install (and the end-to-end test)
    sees the whole chain: every person's message becomes one task on a slot and a reply that names it; a question of
    a slot gets an answer as a follow-up; a finished task is read and accepted. In observer mode the same writes
    become proposals (the server decides, not the demo)."""
    import re
    content = str(content)
    code, st, err = _aiw("status")
    first = content.strip().splitlines()[0][:120] if content.strip() else ""
    if code != 0 or not isinstance(st, dict):
        return "Demo Chief: woke up for %s but could not read the company (%s)." % (first or "a batch",
                                                                                 err or "aiw not found")
    c = st.get("chief") or {}
    projects = [p for p in (st.get("projects") or []) if isinstance(p, dict) and not str(p.get("id", "")).startswith("_")]
    done = []
    if re.search(r"^\[wake \d+\][^\n]*daily handover", content, re.M):
        # the daily handover wake (docs/chief-events.md): the demo writes a plain one from what it can see
        facts = "%d project(s), mode %s." % (len(projects), c.get("mode"))
        h, _, _ = _aiw("handover", "--state", "Demo day: " + facts, "--open",
                       "%d open question(s), %d proposal(s) waiting." % (
                           c.get("open_questions") or 0, c.get("pending_proposals") or 0),
                       "--next", "Look at the queue first.")
        done.append("Handover written." if h == 0 else "Could not write the handover.")
    # 1. a person's message: one task for a slot, then one reply that names it
    for num, raw in re.findall(r'^- message #(\d+) from [^:\n]*: (.*)$', content, re.M)[:20]:
        try:
            text = json.loads(raw)
        except ValueError:
            text = raw
        text = str(text).strip()
        proj = _pick_project(projects, text)
        if not proj:
            _aiw("reply", num, "Demo Chief: there is no project yet. Create one in the gallery and write to me again; "
                               "I will file the work there.")
            done.append("message #%s: no project" % num)
            continue
        title = _short((text.splitlines()[0] if text else "Demo task"), 100)
        code, res, err = _aiw("task", proj["id"], title, text or title, "--class", "light", "--reason",
                              "demo Chief: one small task per message", "--for", num)
        name = proj.get("name") or proj["id"]
        if code == 0 and isinstance(res, dict) and isinstance(res.get("done"), dict):
            tid = res["done"].get("thread")
            _aiw("reply", num, "Demo Chief: I filed task #%s in %s for a slot. I read the result and accept it when it "
                               "is done." % (tid, name))
            done.append("message #%s: task #%s" % (num, tid))
        elif code == 0 and isinstance(res, dict) and res.get("proposal"):
            _aiw("reply", num, "Demo Chief: I proposed a task for %s (proposal %s). It starts once a person approves "
                               "it." % (name, res["proposal"]))
            done.append("message #%s: proposal %s" % (num, res["proposal"]))
        else:
            _aiw("reply", num, "Demo Chief: I could not file a task for this message (%s)." % (err or "no answer"))
            done.append("message #%s: not filed" % num)
    # 2. a slot asks: answer it, the slot continues
    for tid in re.findall(r"^- question of task (\d+) ", content, re.M)[:20]:
        code, _, _ = _aiw("followup", tid, "Demo Chief: take the simplest option that fits the request and finish "
                                           "the task.")
        done.append("question of task #%s: %s" % (tid, "answered" if code == 0 else "not answered"))
    # 3. a finished task: read the result, accept it when it says it is done
    for tid in re.findall(r'^- event \d+ task\.done \{.*?"thread": (\d+)', content, re.M)[:20]:
        code, show, _ = _aiw("show", tid)
        replies = [m for m in ((show or {}).get("newest") or []) if m.get("type") == "reply"]
        if code == 0 and replies:
            a, _, _ = _aiw("accept", tid, "Demo Chief: read the newest reply of task #%s; it reports the work as "
                                          "done." % tid)
            done.append("task #%s: %s" % (tid, "accepted" if a == 0 else "read"))
        else:
            done.append("task #%s: no result to read" % tid)
    return ("Demo Chief: woke up for %s. Mode %s, %d project(s), %d open question(s), %d proposal(s) waiting. %s" % (
        first or "a batch", c.get("mode"), len(projects), c.get("open_questions") or 0,
        c.get("pending_proposals") or 0, ("Did: " + "; ".join(done) + ".") if done else "Nothing to do; going back to "
                                                                                       "sleep."))


def asks_chief(request):
    """The demo builder asks the Chief once when the task says so (to show and test the way back)."""
    return "ask the chief" in str(request).lower()


def analysis_turn(content):
    """Demo issue analysis (AIW_ISSUE_ANALYSIS=1, entry I2): no model, nothing written. It counts the files of the
    read-only snapshot and answers in the result format, so a fresh install can watch the whole flow."""
    root = os.environ.get("WK_WT") or "."
    files = sum(len(f) for _, _, f in os.walk(root))
    result = {"classification": "other",
              "summary": "Demo analysis without an AI provider: the snapshot holds %d files. Connect a provider for a "
                         "real analysis." % files,
              "task": None, "reply": "", "question": "Connect an AI provider to get a real analysis of this issue.",
              "fix": None}
    return "```json\n%s\n```" % json.dumps(result)


def main():
    emit({"type": "system", "subtype": "init", "session_id": SESSION})
    chief = os.environ.get("AIW_CHIEF") == "1"
    analysis = os.environ.get("AIW_ISSUE_ANALYSIS") == "1"
    rev = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        content = (msg.get("message") or {}).get("content", "")
        if isinstance(content, list):
            content = " ".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
        # ignore control messages like /compact
        if str(content).strip() == "/compact":
            emit({"type": "result", "subtype": "success", "result": "Context compacted.",
                  "usage": {"output_tokens": 1}, "total_cost_usd": 0.0})
            continue
        if analysis:
            emit({"type": "result", "subtype": "success", "result": analysis_turn(content),
                  "usage": {"output_tokens": 20}, "total_cost_usd": 0.0, "modelUsage": {"demo": {"contextWindow": 200000}}})
            continue
        if chief:
            emit({"type": "result", "subtype": "success", "result": chief_turn(content),
                  "usage": {"output_tokens": 20}, "total_cost_usd": 0.0, "modelUsage": {"demo": {"contextWindow": 200000}}})
            continue
        if rev == 0 and asks_chief(content):
            rev = -1          # asked once; the next message (the Chief's answer) builds
            emit({"type": "result", "subtype": "success",
                  "result": "I looked at the request and need one decision first.\n" + QUESTION_MARK +
                            " Should the page use a light or a dark colour scheme?",
                  "usage": {"output_tokens": 20}, "total_cost_usd": 0.0,
                  "modelUsage": {"demo": {"contextWindow": 200000}}})
            continue
        rev = max(rev, 0) + 1
        try:
            with open("index.html", "w", encoding="utf-8") as f:
                f.write(page(content, rev))
        except OSError as e:
            emit({"type": "result", "is_error": True, "subtype": "error",
                  "result": "Could not write the app: %s" % e})
            continue
        emit({"type": "assistant", "message": {"usage": {
            "input_tokens": 400, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}})
        emit({"type": "result", "subtype": "success",
              "result": "Built a small demo page for your request and deployed it live. "
                        "Open the live preview to see it. Connect a real AI provider for full apps.",
              "usage": {"output_tokens": 30}, "total_cost_usd": 0.0,
              "modelUsage": {"demo": {"contextWindow": 200000}}})


if __name__ == "__main__":
    main()
