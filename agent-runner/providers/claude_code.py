"""Claude run adapter — drives the Claude Code CLI (`claude`) in stream-json mode.

Ported 1:1 from the proven production session driver: same argv, same stdin
encoding, same stream-json parsing (session_id / assistant usage / rate-limit /
result). Auth is inherited from the environment (ANTHROPIC_API_KEY or
CLAUDE_CODE_OAUTH_TOKEN), sourced by the entrypoint — never on the command line.
"""
from __future__ import annotations

import json
import os
import shlex
import tempfile

from .base import AgentAdapter, RunContext, register

# Subagent guard (0.15.0): at most N parallel subagents per run, one level deep, model never above the
# run's own model, default haiku. Enforced by a PreToolUse/PostToolUse hook passed via --settings.
_GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "subagent_guard.py")
_SUBAGENT_MAX = int(os.environ.get("AIW_SUBAGENT_MAX", "2") or 2)


def _guard_settings(model: str) -> str:
    """Write the hook settings for this run and return the file path ("" if the guard is missing)."""
    if not os.path.exists(_GUARD):
        return ""
    folder = tempfile.mkdtemp(prefix="aiw-guard-")
    cmd = "python3 %s --model %s --max %d --state %s" % (_GUARD, model or "haiku", _SUBAGENT_MAX, folder)
    # Knowledge/memory folders for the subagent rules block come from the environment (nothing hard-coded).
    for flag, var in (("--knowledge", "AIW_KNOWLEDGE_DIR"), ("--memory", "AIW_MEMORY_DIR")):
        if os.environ.get(var):
            cmd += " %s %s" % (flag, shlex.quote(os.environ[var]))
    hook = [{"type": "command", "command": cmd, "timeout": 15}]
    cfg = {"hooks": {"PreToolUse": [{"matcher": "^(Agent|Task)$", "hooks": hook}],
                     "PostToolUse": [{"matcher": "^(Agent|Task)$", "hooks": hook}],
                     "PostToolUseFailure": [{"matcher": "^(Agent|Task)$", "hooks": hook}]}}
    path = os.path.join(folder, "settings.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    return path


def _plan_line(tasks: dict) -> str:
    live = [t for t in tasks.values() if t.get("status") != "deleted"]
    done = sum(1 for t in live if t.get("status") == "completed")
    cur = next((t for t in live if t.get("status") == "in_progress"), None)
    line = "Plan: %d/%d done" % (done, len(live))
    if cur:
        line += " — now: " + (cur.get("active") or cur.get("subject") or "")
    return line

_VALID_EFFORT = {"low", "medium", "high", "xhigh", "max"}
_MAX_ACT = 300           # compact one-liner (default live view)
# Full, unclipped text per entry (detail / full-screen view): every line of a tool
# result, the whole thought, the whole multi-line command. Capped only against a
# pathological mega-dump (20 000 chars ≈ several hundred lines of output).
_FULL_MAX = 20000


def _clip(s: str) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= _MAX_ACT else s[:_MAX_ACT] + " …"


def _tool_line(name: str, inp: dict) -> str:
    """A tool call as one human-readable line (matches the live-ticker style)."""
    if name == "Bash":
        cmd = str(inp.get("command", "")).strip().split("\n")[0]
        return "$ " + cmd
    for key in ("file_path", "path", "pattern", "url", "query", "prompt"):
        if inp.get(key):
            return "%s: %s" % (name, inp[key])
    return name


def _result_line(content) -> str:
    if isinstance(content, list):
        content = " ".join(b.get("text", "") for b in content
                           if isinstance(b, dict) and b.get("type") == "text")
    text = str(content or "")
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        return "(empty)"
    return lines[0] if len(lines) == 1 else "%s   … (%d lines)" % (lines[0], len(lines))


def _tool_full(name: str, inp: dict) -> str:
    """The WHOLE tool call — multi-line bash commands in full, otherwise the full
    input parameters as readable JSON."""
    if name == "Bash":
        return "$ " + str(inp.get("command", "")).strip()
    if inp:
        return name + "\n" + json.dumps(inp, ensure_ascii=False, indent=2)
    return name


def _result_full(content) -> str:
    """The WHOLE tool result, newlines preserved (not collapsed to the first line)."""
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content
                            if isinstance(b, dict) and b.get("type") == "text")
    return str(content or "")


def _act(act: str, compact: str, full: str | None = None) -> dict:
    """One live-activity event: always the compact one-liner, PLUS the full text when
    it genuinely adds detail (multi-line / longer). Full is capped only against a
    pathological dump — otherwise every last bit is kept, newlines and all."""
    d = {"kind": "activity", "act": act, "text": compact}
    full = (full or "").rstrip()
    if full:
        if len(full) > _FULL_MAX:
            full = full[:_FULL_MAX] + " …"
        if " ".join(full.split()) != compact:
            d["full"] = full
    return d


# Behaviour rule injected on every turn (--append-system-prompt). Core: real parallelism goes ONLY
# through the Agent tool (subagents run synchronously within the same run and return their results) —
# never through detached background jobs, whose output is lost when the run ends.
_AGENT_RULES = (
    "You run as a single non-interactive pass. For parallelism, use the Agent tool: subagents run "
    "SYNCHRONOUSLY within THIS run and return their results, so you can reassemble them. NEVER use "
    "background processes (nohup, &, disown, daemons or self-invoked CLI calls) — their output is lost "
    "the moment your run ends. Wait for long runs in the foreground with a timeout and a sleep loop; "
    "notifications from background Bash or Monitor after your turn ends are not reliable. Do EVERYTHING within this run: wait for subagents, reassemble, verify "
    "and commit BEFORE you reply. Never announce that you will report back later — after your reply "
    "the run ends, there is no later. "
    "Keep a todo list from the start (TaskCreate per step, TaskUpdate with in_progress/completed; "
    "TodoWrite if that is the tool you have) so progress is visible. Subagents: at most 2 at the same "
    "time, one level only, always set model (haiku for searching, reading, summarising, logs and docs; "
    "sonnet for regular code/config changes, tests and translations; opus only for security, "
    "architecture and hard debugging), never more expensive than your own model."
)


# A Chief wake (docs/chief-runtime.md) gets these rules instead of the builder rules above: the builder rules tell an
# agent to fan out to subagents and to finish everything inside its run, which is the opposite of what a coordinator
# does. The Chief files work for the slots with `aiw`, ends its turn, and gets results and questions back as events.
CHIEF_RULES = (
    "You are the Chief of this company and run as one short, non-interactive wake. You never build, edit, test or "
    "review anything yourself and you have no subagents: the work is done by the agents on the slots. Steer them with "
    "the `aiw` command only: `aiw task` files a task for a slot (pick the tier class per task), `aiw followup` answers "
    "a question of a slot or sends a task back, `aiw priority` and `aiw stop` steer the queue. Split a composite "
    "request into a few precise tasks, for example the build and, once it is done, an independent check; say in each "
    "task what done means and how the slot proves it. Do not wait for results: file the tasks, answer every human "
    "message with `aiw reply`, and end your turn. Results, questions of the slots and review findings come back to you "
    "as events in a later wake; then read the result with `aiw show`, answer a question with `aiw followup`, send weak "
    "work back with `aiw followup`, and accept good work with `aiw accept`. Never start background processes or sleep "
    "loops. Never write a credential anywhere."
)
# Tools a Chief run never gets, also when a later CLI would offer them by default (subagents, file edits).
CHIEF_DENIED = "Agent,Task,Edit,Write,NotebookEdit,WebFetch,WebSearch"


_BG_DONE = ("completed", "failed", "killed", "cancelled", "stopped", "error")
_API_ERROR_STATUS = (401, 403, 408, 409, 529)
_API_ERROR_WORDS = ("failed to authenticate", "overloaded", "api error", "attention required")


# Plan status from the CLI's own stream (the only source of plan usage this app uses). The unmodified CLI reports
# its plan windows in every `rate_limit_event` it prints (`rate_limit_info`): status, the window that event is
# about (`rateLimitType`), `utilization` (fraction of that window, usually 0..1) and `resetsAt` (unix seconds),
# and on newer versions all windows at once (`unifiedWindows`). The app never asks the provider for this itself.
_PLAN_WINDOWS = {"five_hour": "session", "seven_day": "weekly"}


def _plan_slot(util, reset) -> dict | None:
    try:
        u = float(util)
    except (TypeError, ValueError):
        return None
    if isinstance(util, bool) or not 0.0 <= u <= 5.0:
        return None
    try:
        r = int(reset or 0)
    except (TypeError, ValueError):
        r = 0
    return {"pct": round(min(u, 1.0) * 100, 1), "resets_at": r if r > 0 else None}


def plan_reading(ri) -> dict | None:
    """``rate_limit_info`` -> {"status", "session"?, "weekly"?} with percent 0..100, or None if it names no window."""
    if not isinstance(ri, dict):
        return None
    out: dict = {}
    windows = ri.get("unifiedWindows")
    if isinstance(windows, dict):
        for name, slot in _PLAN_WINDOWS.items():
            w = windows.get(name)
            if isinstance(w, dict):
                s = _plan_slot(w.get("utilization"), w.get("resetsAt"))
                if s:
                    out[slot] = s
    slot = _PLAN_WINDOWS.get(str(ri.get("rateLimitType") or ""))
    if slot and slot not in out and ri.get("utilization") is not None:
        s = _plan_slot(ri.get("utilization"), ri.get("resetsAt"))
        if s:
            out[slot] = s
    if not out:
        return None
    status = str(ri.get("status") or "")
    out["status"] = status if status in ("allowed", "allowed_warning", "rejected") else ""
    return out


def _is_api_error(o: dict) -> bool:
    """Did this (error) result end on an API/edge error rather than a real usage limit? The caller has already
    excluded limits (rate_limit / 429). Such a run may be worth retrying after a pause."""
    if str(o.get("terminal_reason") or "") == "api_error" or o.get("is_api_error_message"):
        return True
    st = o.get("api_error_status")
    if isinstance(st, int) and (st in _API_ERROR_STATUS or st >= 500):
        return True
    txt = str(o.get("result") or "").lower()
    return any(w in txt for w in _API_ERROR_WORDS)


# Issue analysis (entry I2): the complete tool list of a read-only run, and what is denied by name on top.
READ_ONLY_TOOLS = "Read,Grep,Glob"
READ_ONLY_DENIED = ("Bash,BashOutput,KillShell,Edit,MultiEdit,Write,NotebookEdit,WebFetch,WebSearch,Agent,Task,"
                    "TodoWrite,SlashCommand")


class ClaudeAdapter(AgentAdapter):
    id = "claude"

    def __init__(self):
        self.model = "claude-opus-4-8"
        self._tasks: dict = {}

    def build_argv(self, ctx: RunContext) -> list[str]:
        self.model = ctx.model or self.model
        argv = ["claude", "-p",
                "--input-format", "stream-json",
                "--output-format", "stream-json",
                "--verbose"]
        if ctx.resume_id:
            argv += ["--resume", ctx.resume_id]
        if (ctx.effort or "").lower() in _VALID_EFFORT:
            argv += ["--effort", ctx.effort.lower()]
        if ctx.read_only:
            # Issue analysis (docs/issue-watch.md): exactly the reading tools, every other tool denied by name, no
            # subagents, and the default permission mode (a tool outside the list is refused, never auto-accepted).
            return argv + ["--model", ctx.model or self.model, "--permission-mode", "default",
                           "--allowedTools", READ_ONLY_TOOLS, "--disallowedTools", READ_ONLY_DENIED,
                           "--append-system-prompt", _AGENT_RULES]
        if getattr(ctx, "chief", False):
            # A Chief wake: exactly its tool list (the `aiw` command and reading), no Agent tool, coordinator rules,
            # and the default permission mode (a tool outside the list is refused, never auto-accepted).
            tools = ctx.allowed_tools or "Bash(aiw:*),Bash(aiw *),Read,Grep,Glob,TodoWrite"
            return argv + ["--model", ctx.model or self.model, "--permission-mode", "default",
                           "--allowedTools", tools, "--disallowedTools", CHIEF_DENIED,
                           "--append-system-prompt", CHIEF_RULES]
        argv += ["--model", ctx.model or self.model,
                 "--permission-mode", "acceptEdits"]
        # Parallel subagents: ensure the Agent tool is available (Claude Code spawns subagents that
        # run SYNCHRONOUSLY within this same run). Scoped to the Claude adapter — other providers keep
        # their own tool set untouched.
        tools = ctx.allowed_tools or "Bash,Read,Edit,Write,Glob,Grep,WebFetch,WebSearch,TodoWrite"
        if "Agent" not in [x.strip() for x in tools.split(",")]:
            tools += ",Agent"
        argv += ["--allowedTools", tools,
                 "--append-system-prompt", _AGENT_RULES]
        settings = _guard_settings(ctx.model or self.model)
        if settings:
            argv += ["--settings", settings]
        return argv

    def encode_user_message(self, text: str) -> bytes:
        line = json.dumps({"type": "user",
                           "message": {"role": "user", "content": text}},
                          ensure_ascii=False) + "\n"
        return line.encode("utf-8")

    def compact_message(self) -> bytes | None:
        return self.encode_user_message("/compact")

    def default_context_window(self, model: str) -> int:
        return 1_000_000 if "opus" in (model or "") else 200_000

    def _ctx_tokens(self, usage) -> int | None:
        if not isinstance(usage, dict):
            return None
        try:
            return (int(usage.get("input_tokens", 0) or 0)
                    + int(usage.get("cache_read_input_tokens", 0) or 0)
                    + int(usage.get("cache_creation_input_tokens", 0) or 0))
        except (TypeError, ValueError):
            return None

    def _window(self, o) -> int | None:
        mu = o.get("modelUsage") or {}
        entry = mu.get(self.model) or (next(iter(mu.values()), None) if mu else None)
        try:
            cw = int((entry or {}).get("contextWindow", 0) or 0)
            return cw if cw > 0 else None
        except (TypeError, ValueError):
            return None

    def seed_plan(self, tasks: dict) -> None:
        """Continue a todo list carried over from an earlier run of the SAME session (the CLI keeps
        numbering its tasks there; a new session counts from 1 again)."""
        if isinstance(tasks, dict):
            self._tasks = {str(k): dict(v) for k, v in tasks.items() if isinstance(v, dict)}

    def _track_plan(self, name: str, inp: dict) -> None:
        """Fold the agent's todo calls into a step list (TaskCreate/TaskUpdate or TodoWrite)."""
        if name == "TodoWrite" and isinstance(inp.get("todos"), list):
            self._tasks = {str(i): {"subject": t.get("content", ""), "active": t.get("activeForm", ""),
                                    "status": t.get("status", "pending")}
                           for i, t in enumerate(inp["todos"], 1) if isinstance(t, dict)}
        elif name == "TaskCreate":
            self._tasks[str(len(self._tasks) + 1)] = {"subject": inp.get("subject", ""),
                                                      "active": inp.get("activeForm", ""), "status": "pending"}
        elif name == "TaskUpdate":
            t = self._tasks.setdefault(str(inp.get("taskId", "?")), {"subject": "", "active": "", "status": "pending"})
            for src, dst in (("status", "status"), ("subject", "subject"), ("activeForm", "active")):
                if inp.get(src):
                    t[dst] = inp[src]

    def parse_line(self, raw: str) -> list[dict]:
        raw = raw.strip()
        if not raw:
            return []
        try:
            o = json.loads(raw)
        except ValueError:
            return []
        if not isinstance(o, dict):
            return []
        out: list[dict] = []
        if o.get("session_id"):
            out.append({"kind": "session", "id": o["session_id"]})
        t = o.get("type")
        if t == "assistant":
            msg = o.get("message")
            if not isinstance(msg, dict):      # a malformed line must never end the run
                msg = {}
            # Only the MAIN conversation drives the context bar. Subagent messages carry a
            # parent_tool_use_id (≠ null) and have their own context — counting them would skew
            # the parent agent's ctx%.
            if not o.get("parent_tool_use_id"):
                c = self._ctx_tokens(msg.get("usage"))
                if c:
                    out.append({"kind": "ctx", "tokens": c, "window": None})
            # live activity: what the agent is saying / thinking / doing
            content = msg.get("content")
            if isinstance(content, list):
                for bl in content:
                    if not isinstance(bl, dict):
                        continue
                    bt = bl.get("type")
                    if bt == "text" and bl.get("text", "").strip():
                        out.append(_act("say", _clip(bl["text"]), bl["text"]))
                    elif bt == "thinking":
                        txt = bl.get("thinking") or bl.get("text") or ""
                        if txt.strip():
                            out.append(_act("think", _clip(txt), txt))
                    elif bt == "tool_use":
                        name, inp = bl.get("name", "?"), bl.get("input") or {}
                        if name in ("TaskCreate", "TaskUpdate", "TodoWrite") and not o.get("parent_tool_use_id"):
                            self._track_plan(name, inp)
                            ev = _act("plan", _clip(_plan_line(self._tasks)))
                            ev["plan"] = {k: dict(v) for k, v in self._tasks.items()}   # full list, for the session driver
                            out.append(ev)
                            continue
                        ev = _act("tool", _clip(_tool_line(name, inp)), _tool_full(name, inp))
                        ev["tool"] = {"name": name, "input": inp}   # raw call, for the per-run evidence counters
                        out.append(ev)
            top = not o.get("parent_tool_use_id")
            for e in out:
                if e["kind"] == "activity":
                    e["top"] = top          # main conversation (True) or a subagent (False)
        elif t == "user":
            umsg = o.get("message")
            content = umsg.get("content") if isinstance(umsg, dict) else None
            if isinstance(content, list):
                for bl in content:
                    if isinstance(bl, dict) and bl.get("type") == "tool_result":
                        cont = bl.get("content")
                        out.append(_act("result", _clip(_result_line(cont)), _result_full(cont)))
        elif t == "system":
            # Background work of the CLI (Bash run_in_background, Monitor, background subagents). The full list in
            # `background_tasks_changed` is authoritative; task_started/task_updated/task_notification are the
            # fallback for CLI versions without it. Neutral event: the driver decides what to do with it.
            st = o.get("subtype")
            if st == "background_tasks_changed" and isinstance(o.get("tasks"), list):
                out.append({"kind": "background", "tasks": [
                    {"id": str(x["task_id"]), "description": str(x.get("description") or ""),
                     "type": str(x.get("task_type") or ""), "status": str(x.get("status") or "")}
                    for x in o["tasks"] if isinstance(x, dict) and x.get("task_id")]})
            elif o.get("task_id"):
                tid = str(o["task_id"])
                if st == "task_started" and o.get("is_backgrounded"):
                    out.append({"kind": "background", "started": {
                        "id": tid, "description": str(o.get("description") or ""),
                        "type": str(o.get("task_type") or "")}})
                elif st == "task_updated":
                    patch = o.get("patch") or {}
                    if str(patch.get("status") or "") in _BG_DONE:
                        out.append({"kind": "background", "ended": tid})
                    elif patch.get("is_backgrounded"):
                        out.append({"kind": "background", "started": {"id": tid, "description": "", "type": ""}})
                elif st == "task_notification":
                    out.append({"kind": "background", "ended": tid})
        elif t == "rate_limit_event":
            ri = o.get("rate_limit_info")
            ri = ri if isinstance(ri, dict) else {}
            plan = plan_reading(ri)
            if plan:
                out.append({"kind": "plan", **plan})
            if ri.get("status") == "rejected":
                reset = 0
                try:
                    reset = int(ri.get("resetsAt") or 0)
                except (TypeError, ValueError):
                    reset = 0
                out.append({"kind": "limit", "reset": reset})
        elif t == "result":
            is_err = bool(o.get("is_error")) or str(o.get("subtype", "")).startswith("error")
            # Only a REAL usage limit pauses the whole workshop — NOT every API error.
            # `terminal_reason == "api_error"` also covers transient failures (server_error,
            # "Connection closed mid-response"); those must fall through to the normal
            # failed/retry path, otherwise a single network hiccup triggers a bogus
            # "usage limit reached" pause for every project. Real limits carry
            # error == "rate_limit" / api_error_status == 429 (plus the rate_limit_event
            # with status == "rejected", handled separately above).
            limited = (o.get("error") == "rate_limit" or o.get("api_error_status") == 429)
            reset = 0
            ri = o.get("rate_limit_info") or {}
            try:
                reset = int(ri.get("resetsAt") or 0)
            except (TypeError, ValueError):
                reset = 0
            usage = o.get("usage") or {}
            try:
                out_tokens = int(usage.get("output_tokens", 0) or 0)
            except (TypeError, ValueError):
                out_tokens = 0
            try:   # fresh input + cache writes; cache reads are not new tokens and would swamp every budget
                in_tokens = (int(usage.get("input_tokens", 0) or 0)
                             + int(usage.get("cache_creation_input_tokens", 0) or 0))
            except (TypeError, ValueError):
                in_tokens = 0
            try:
                cost = float(o.get("total_cost_usd", 0) or 0)
            except (TypeError, ValueError):
                cost = 0.0
            # 🔴 Transient stream abort: the provider dropped OUR stream, but the session
            # lives on server-side. Observed as subtype="error_during_execution" with
            # terminal_reason="aborted_streaming" (the runlog then shows
            # "[Request interrupted by user]"). This is NOT a failed task — the session
            # manager resumes it instead of starting the whole order over.
            reason = str(o.get("terminal_reason") or o.get("subtype") or "")
            transient = (is_err and not limited
                         and (str(o.get("subtype", "")) == "error_during_execution"
                              or reason in ("aborted_streaming", "api_error")))
            out.append({"kind": "result", "text": o.get("result") or "",
                        "error": is_err, "limited": limited, "reset": reset,
                        "transient": transient, "reason": reason,
                        "api_error": is_err and not limited and _is_api_error(o),
                        "api_status": o.get("api_error_status") if isinstance(o.get("api_error_status"), int) else None,
                        "out_tokens": out_tokens, "in_tokens": in_tokens, "cost": cost,
                        "window": self._window(o)})
        return out


register(ClaudeAdapter())
