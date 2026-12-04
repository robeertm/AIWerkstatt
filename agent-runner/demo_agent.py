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


def chief_turn(content):
    """Demo Chief (AIW_CHIEF=1): no model, no key. It reads the company through `aiw status` and answers with what it
    saw, so a fresh install can watch a full wake: event batch in, answer out, run ends on its idle timeout."""
    import subprocess
    aiw = os.environ.get("AIW_CLI") or "aiw"
    argv = [aiw] if os.path.sep not in aiw else [sys.executable, aiw]
    try:
        r = subprocess.run(argv + ["status"], capture_output=True, text=True, timeout=60)
        st = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        st, r = None, None
    first = str(content).strip().splitlines()[0][:120] if str(content).strip() else ""
    if st is None:
        err = (r.stderr.strip() if r is not None else "aiw not found")[:200]
        return "Demo Chief: woke up for %s but could not read the company (%s)." % (first or "a batch", err)
    c = st.get("chief") or {}
    note = ""
    if "daily handover" in first or "aiw handover" in str(content):
        # the daily handover wake (docs/chief-events.md): the demo writes a plain one from what it can see
        facts = "%d project(s), mode %s." % (len(st.get("projects") or []), c.get("mode"))
        h = subprocess.run(argv + ["handover", "--state", "Demo day: " + facts, "--open",
                                   "%d open question(s), %d proposal(s) waiting." % (
                                       c.get("open_questions") or 0, c.get("pending_proposals") or 0),
                                   "--next", "Look at the queue first."], capture_output=True, text=True, timeout=60)
        note = " Handover written." if h.returncode == 0 else " Could not write the handover."
    # every human message gets its own chat reply (the real Chief does the same with `aiw reply`)
    import re
    for num in re.findall(r"^- message #(\d+) from", str(content), re.M)[:20]:
        subprocess.run(argv + ["reply", num, "Demo Chief: I read your message #%s. In the demo I do not act on it; "
                               "connect a real provider for a real Chief." % num],
                       capture_output=True, text=True, timeout=60)
    return ("Demo Chief: woke up for %s. Mode %s, %d project(s), %d open question(s), %d proposal(s) waiting. "
            "Nothing to decide in the demo; going back to sleep.%s" % (
                first or "a batch", c.get("mode"), len(st.get("projects") or []), c.get("open_questions") or 0,
                c.get("pending_proposals") or 0, note))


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
        rev += 1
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
