"""GitHub Copilot run adapter: drives the unmodified ``copilot`` CLI (GitHub Copilot CLI). Docs: docs/providers-copilot.md.

The Copilot CLI answers one prompt per process in its documented non-interactive mode (``copilot -p``). The session
driver (session.py) keeps ONE child process per session and writes each message to that child's stdin. So this file is
two things at once:

* the **run adapter** (imported by session.py): ``build_argv`` starts this very file as a small bridge, and
  ``parse_line`` turns the CLI's JSONL output (``--output-format json``, schema shipped with the CLI as
  ``session-events.schema.json``) into the driver's neutral events;
* the **bridge process** (``python3 copilot.py --model ... --session-id ...``): it reads one JSON message per line from
  stdin and runs ``copilot -p <message> --output-format json --session-id <id> ...`` for each message, one after the
  other. It forwards the CLI's JSONL lines unchanged and ends every prompt with exactly one ``aiw.copilot.result`` line
  (exit status, AI credits from ``--usage-output-file``, a short masked stderr tail).

What it deliberately does NOT do: it never talks to a GitHub or Copilot endpoint itself, never reads a token from an
editor or a keychain and never acts as another client. The credential arrives in ``COPILOT_GITHUB_TOKEN`` (the
CLI's documented variable) from the container environment, never in argv, and ``--secret-env-vars`` removes it from
the environment of every shell command the agent runs. The built-in GitHub MCP server (which would act on GitHub with
the signed-in account) stays off unless ``AIWERKSTATT_COPILOT_GITHUB_MCP=1``.

Session continuity: the first prompt creates the session with a UUID chosen here (``--session-id``, documented as
"set the UUID for a new session"); every later prompt and every later run passes the same id. ``COPILOT_HOME`` points
at the thread's persistent agent home (orchestrator), so the session survives the ephemeral container.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone

try:
    from .base import AgentAdapter, RunContext, register
except ImportError:  # run as the bridge process (python3 copilot.py): no package context, adapter parts unused
    AgentAdapter = object  # type: ignore[assignment,misc]
    RunContext = None  # type: ignore[assignment]

    def register(_adapter):  # type: ignore[no-redef]
        return None

# The app's own auto mode is the model id "auto"; Copilot's own automatic model choice is offered as "copilot-auto"
# and becomes `--model auto` for the CLI.
COPILOT_AUTO = "copilot-auto"
_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,79}$")
_SID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")
# Masks anything that looks like a GitHub token in text that leaves the bridge (stderr tail).
TOKEN_TEXT_RE = re.compile(r"(gh[opusr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})")
MAX_ARG_PROMPT = 100_000          # bytes; longer messages go through a private file (argv has a per-argument limit)
STDERR_TAIL = 4000
RESULT_TYPE = "aiw.copilot.result"
SESSION_TYPE = "aiw.copilot.session"
_FULL_MAX = 20000


def mask(text: str) -> str:
    return TOKEN_TEXT_RE.sub("‹hidden›", text or "")


def _clip(text: str, n: int = 240) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _epoch(v):
    """RFC 3339 text or epoch number -> unix seconds (int) or None."""
    n = _num(v)
    if n is not None:
        return int(n / 1000) if n > 10 ** 11 else int(n)
    if isinstance(v, str) and v:
        try:
            return int(datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp())
        except ValueError:
            return None
    return None


def quota_reading(obs: dict) -> dict | None:
    """One ``session.quota_observation`` -> the monthly slot the driver keeps per account (plain numbers only).

    Only what the CLI reports is used: an authoritative budget (entitlement, consumed, reset) and/or the service's
    monthly consumption of this user. Nothing is estimated here; missing numbers stay missing."""
    if not isinstance(obs, dict):
        return None
    bm = obs.get("budgetMetadata") if isinstance(obs.get("budgetMetadata"), dict) else {}
    mu = obs.get("monthlyUsage") if isinstance(obs.get("monthlyUsage"), dict) else {}
    out = {"unit": str(obs.get("unit") or "unknown")[:20], "access": str(obs.get("accessState") or "unknown")[:20],
           "capacity": str(obs.get("capacityState") or "unknown")[:20]}
    budget = obs.get("quantityKind") == "authoritative_budget" and bm
    if budget:
        unlimited = bool(bm.get("unlimited"))
        out["unlimited"] = unlimited
        ent, used = _num(bm.get("entitlement")), _num(bm.get("consumed"))
        if not unlimited and ent and ent > 0:
            out["entitlement"] = float(ent)
            if used is not None and used >= 0:
                out["consumed"] = float(used)
        rp = _num(bm.get("remainingPercentage"))
        if rp is not None and 0 <= rp <= 100:
            out["remaining_pct"] = float(rp)
        out["overage_allowed"] = bool(bm.get("overageAllowedWhenExhausted") or bm.get("usageAllowedWhenExhausted"))
        r = _epoch(bm.get("resetAtEpochMs"))
        if r:
            out["resets_at"] = r
            out["reset_estimated"] = bool(bm.get("resetEstimated"))
    if mu.get("state") == "available" and _num(mu.get("consumedQuantity")) is not None:
        out["month_consumed"] = float(mu["consumedQuantity"])
        out["month_unit"] = str(mu.get("unit") or "unknown")[:20]
        cs, ro = _epoch(mu.get("cycleStart")), _epoch(mu.get("resetOn"))
        if cs:
            out["cycle_start"] = cs
        if ro:
            out["cycle_end"] = ro
            out.setdefault("resets_at", ro)
    if not any(k in out for k in ("entitlement", "remaining_pct", "month_consumed", "unlimited")) \
            and out["access"] != "denied" and out["capacity"] != "exhausted":
        return None
    return out


def classify_error(err: dict | None) -> str:
    """The CLI's error category (``session.error`` data) -> one plain reason the app has a sentence for."""
    if not err:
        return ""
    et = str(err.get("errorType") or "").lower()
    msg = str(err.get("message") or "").lower()
    if et == "authentication":
        return "expired" if "expired" in msg else "invalid"
    if et in ("authorization", "policy"):
        if "saml" in msg or "single sign-on" in msg or " sso" in (" " + msg):
            return "sso"
        if et == "policy" or "policy" in msg or "disabled" in msg or "not enabled" in msg:
            return "policy"
        return "no_seat"
    if et == "quota":
        return "quota"
    if et == "rate_limit":
        return "limited"
    if et == "context_limit":
        return "context"
    return "error"


# ---------------------------------------------------------------- adapter (inside session.py)
class CopilotAdapter(AgentAdapter):
    id = "copilot"

    def __init__(self):
        self.session_id = ""
        self._reset_turn()
        self._window = 0
        self._last_quota = None

    def _reset_turn(self):
        self._text = ""
        self._error = None
        self._in = 0
        self._out = 0
        self._models = set()

    def build_argv(self, ctx) -> list:
        if ctx.read_only:
            # entry I2: an issue analysis must not write; this CLI's read-only mode is not proven here
            raise RuntimeError("this provider cannot run a read-only issue analysis")
        sid = (ctx.resume_id or "").strip()
        self.session_id = sid if _SID_RE.match(sid) else str(uuid.uuid4())
        argv = [sys.executable or "python3", os.path.abspath(__file__), "--session-id", self.session_id,
                "--model", cli_model(ctx.model)]
        eff = (ctx.effort or "").lower()
        if eff in _EFFORTS:
            argv += ["--effort", eff]
        return argv

    def encode_user_message(self, text: str) -> bytes:
        return (json.dumps({"type": "user", "text": text}, ensure_ascii=False) + "\n").encode("utf-8")

    def compact_message(self):
        return None     # the CLI compacts on its own (it counts as background work in its usage)

    def default_context_window(self, model: str) -> int:
        return 200_000

    def parse_line(self, raw: str) -> list:
        raw = (raw or "").strip()
        if not raw or not raw.startswith("{"):
            return []
        try:
            o = json.loads(raw)
        except ValueError:
            return []
        if not isinstance(o, dict):
            return []
        t = o.get("type")
        d = o.get("data") if isinstance(o.get("data"), dict) else {}
        top = not o.get("agentId")
        out: list = []
        if t == SESSION_TYPE:
            sid = str(o.get("sessionId") or "")
            if sid:
                out.append({"kind": "session", "id": sid})
        elif t == "assistant.message":
            text = str(d.get("content") or "")
            if text.strip():
                if top:
                    self._text = text
                out.append(_act("say", _clip(text), text, top))
            rt = str(d.get("reasoningText") or "")
            if rt.strip():
                out.append(_act("think", _clip(rt), rt, top))
        elif t == "tool.execution_start":
            name = str(d.get("toolName") or "tool")
            args = d.get("arguments") if isinstance(d.get("arguments"), dict) else {}
            title = str(d.get("toolTitle") or "")
            shown = (d.get("shellToolInfo") or {}).get("displayCommand") if isinstance(d.get("shellToolInfo"), dict) else ""
            line = "%s %s" % (title or name, _clip(shown or json.dumps(args, ensure_ascii=False), 160))
            ev = _act("tool", _clip(line), json.dumps(args, ensure_ascii=False, indent=1)[:_FULL_MAX], top)
            ev["tool"] = {"name": name, "input": args}
            out.append(ev)
        elif t == "session.usage_info":
            lim, cur = _num(d.get("tokenLimit")), _num(d.get("currentTokens"))
            if lim and lim > 0:
                self._window = int(lim)
            if cur is not None:
                out.append({"kind": "ctx", "tokens": int(cur), "window": self._window or None})
        elif t == "assistant.usage":
            self._in += int(_num(d.get("inputTokens")) or 0)
            self._out += int(_num(d.get("outputTokens")) or 0)
            if d.get("model"):
                self._models.add(str(d["model"])[:80])
        elif t == "session.quota_observation":
            m = quota_reading(d.get("observation"))
            if m:
                self._last_quota = m
                out.append({"kind": "plan", "status": m.get("capacity", ""), "monthly": m})
        elif t == "session.warning":
            msg = str(d.get("message") or "")
            if msg:
                out.append(_act("say", "⚠ " + _clip(msg), msg, True))
        elif t == "session.error":
            self._error = {"errorType": d.get("errorType"), "message": mask(str(d.get("message") or ""))[:400],
                           "statusCode": d.get("statusCode") if isinstance(d.get("statusCode"), int) else None}
            out.append(_act("say", "✖ " + _clip(self._error["message"] or str(d.get("errorType") or "error")),
                            None, True))
        elif t == RESULT_TYPE:
            out.extend(self._result(o))
        return out

    def _result(self, o: dict) -> list:
        rc = o.get("exitCode")
        credits = _num(o.get("aiCredits"))
        premium = _num(o.get("premiumRequests"))
        err = self._error
        reason = classify_error(err)
        text = self._text
        ev = {"kind": "result", "text": text, "error": False, "limited": False, "reset": 0, "transient": False,
              "reason": "", "api_error": False, "api_status": None, "out_tokens": self._out, "in_tokens": self._in,
              "cost": 0.0, "window": self._window or None, "ai_credits": float(credits or 0.0),
              "premium_requests": float(premium or 0.0), "models": sorted(self._models)}
        if reason == "quota":
            # the monthly allowance is used up (and additional paid usage is off): the driver pauses until the reset
            ev.update(error=True, limited=True, reset=_month_reset(self._last_quota), text="")
        elif reason:
            # Not a usage limit: an API/edge problem or a refusal (sign-in, organization policy, seat). The driver waits and
            # continues in the same session (120/300/900 s by default) and then gives up; the plain reason is in the text.
            ev.update(error=True, api_error=True, api_status=(err or {}).get("statusCode"),
                      text=(err or {}).get("message") or reason, reason=reason)
            if reason in ("error",) and not (err or {}).get("statusCode"):
                ev.update(api_error=False, transient=True)
        elif rc not in (0, None) or not text.strip():
            tail = mask(str(o.get("stderr") or ""))[-300:]
            ev.update(error=True, api_error=True, text=_clip(tail or "the Copilot CLI ended without a reply", 300),
                      reason="cli_exit")
        self._reset_turn()
        return [ev]


def _act(act, compact, full=None, top=True):
    d = {"kind": "activity", "act": act, "text": compact, "top": bool(top)}
    full = (full or "").rstrip()
    if full and " ".join(full.split()) != compact:
        d["full"] = full[:_FULL_MAX]
    return d


def _month_reset(q):
    """Reset time for a monthly budget: what the CLI reported, else the start of the next calendar month (UTC), which
    is when the allowance resets per the provider's documentation."""
    if isinstance(q, dict) and _num(q.get("resets_at")):
        return int(q["resets_at"])
    now = datetime.now(timezone.utc)
    nxt = now.replace(year=now.year + 1, month=1, day=1) if now.month == 12 else now.replace(month=now.month + 1, day=1)
    return int(nxt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def cli_model(model: str) -> str:
    m = (model or "").strip()
    if not m or m in ("auto", COPILOT_AUTO) or not _MODEL_RE.match(m):
        return "auto"
    return m


register(CopilotAdapter())


# ---------------------------------------------------------------- bridge process (child of session.py)
def prompt_argv(cli: str, prompt: str, session_id: str, model: str, effort: str, usage_file: str,
                env=None) -> list:
    """The documented flags for one non-interactive prompt. The container is the isolation boundary, so every tool is
    allowed (``--allow-all``); the agent cannot ask questions (``--no-ask-user``); no self-update inside a run."""
    env = os.environ if env is None else env
    argv = [cli, "-p", prompt, "--output-format", "json", "--allow-all", "--no-ask-user", "--no-auto-update",
            "--no-color", "--session-id", session_id, "--model", model or "auto", "--usage-output-file", usage_file,
            "--secret-env-vars=COPILOT_GITHUB_TOKEN,GH_TOKEN,GITHUB_TOKEN"]
    if effort in _EFFORTS:
        argv += ["--reasoning-effort", effort]
    try:
        cap = int(str(env.get("WK_MAX_AI_CREDITS") or "0"))
    except ValueError:
        cap = 0
    if cap >= 30:                       # the CLI's minimum session cap; a soft cap (one reply may pass it)
        argv += ["--max-ai-credits", str(cap)]
    if str(env.get("AIWERKSTATT_COPILOT_GITHUB_MCP") or "") != "1":
        argv.append("--disable-builtin-mcps")
    return argv


def read_usage(path: str) -> dict:
    """``--usage-output-file`` -> {"aiCredits", "premiumRequests"} (documented: totalNanoAiu, 10^9 nano = 1 credit)."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    out = {}
    nano = _num(d.get("totalNanoAiu"))
    if nano is not None and nano >= 0:
        out["aiCredits"] = round(nano / 1e9, 6)
    pr = _num(d.get("totalPremiumRequestCost"))
    if pr is not None and pr >= 0:
        out["premiumRequests"] = pr
    return out


def _emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def run_prompt(cli, text, session_id, model, effort, workdir, state):
    tmp = tempfile.mkdtemp(prefix="aiw-copilot-")
    usage_file = os.path.join(tmp, "usage.json")
    prompt = text
    if len(text.encode("utf-8")) > MAX_ARG_PROMPT:
        path = os.path.join(tmp, "task.md")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        prompt = ("Your task is in the file %s (too long for one message). Read the whole file first, then do "
                  "exactly what it says." % path)
    argv = prompt_argv(cli, prompt, session_id, model, effort, usage_file)
    tail = []
    rc = None
    try:
        proc = subprocess.Popen(argv, cwd=workdir or None, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", bufsize=1)
    except OSError as e:
        _emit({"type": RESULT_TYPE, "exitCode": 127, "stderr": "copilot CLI not found (%s)" % e.__class__.__name__})
        return
    state["proc"] = proc

    def drain_err():
        for line in proc.stderr:
            tail.append(line)
            while sum(len(x) for x in tail) > STDERR_TAIL and len(tail) > 1:
                tail.pop(0)

    th = threading.Thread(target=drain_err, daemon=True)
    th.start()
    for line in proc.stdout:
        sys.stdout.write(line if line.endswith("\n") else line + "\n")
        sys.stdout.flush()
    rc = proc.wait()
    th.join(timeout=5)
    state["proc"] = None
    res = {"type": RESULT_TYPE, "exitCode": rc, "stderr": mask("".join(tail))[-STDERR_TAIL:]}
    res.update(read_usage(usage_file))
    try:
        for n in os.listdir(tmp):
            os.remove(os.path.join(tmp, n))
        os.rmdir(tmp)
    except OSError:
        pass
    _emit(res)


def bridge_main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="copilot-bridge")
    ap.add_argument("--session-id", required=True)
    ap.add_argument("--model", default="auto")
    ap.add_argument("--effort", default="")
    a = ap.parse_args(argv)
    if not _SID_RE.match(a.session_id):
        print("copilot bridge: bad session id", file=sys.stderr)
        return 2
    cli = os.environ.get("COPILOT_BIN", "copilot")
    workdir = os.environ.get("WK_WT") or os.getcwd()
    state = {"proc": None}

    def stop(signum, _frame):
        p = state.get("proc")
        if p is not None and p.poll() is None:
            try:
                p.send_signal(signal.SIGTERM)
                p.wait(timeout=10)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        sys.exit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    _emit({"type": SESSION_TYPE, "sessionId": a.session_id})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict) or msg.get("type") != "user" or not str(msg.get("text") or "").strip():
            continue
        run_prompt(cli, str(msg["text"]), a.session_id, cli_model(a.model), (a.effort or "").lower(), workdir, state)
    return 0


if __name__ == "__main__":
    sys.exit(bridge_main())
