#!/usr/bin/env python3
"""API tool loop - the Chief without an agent CLI (plan entry C2, docs/chief-runtime.md "Without an agent CLI").

Builders keep their agent CLIs. The Chief can instead run on a plain provider HTTP API: this module is BOTH

  * the run adapter ``api_tools`` (imported by ``session.py`` when ``WK_RUNTIME=api_tools``), and
  * the loop process it starts (``python3 api_tools.py``), standard library only.

The loop reads the same stream-json user lines the Claude CLI reads on stdin and prints the same stream-json shapes
the Claude adapter parses (``system/init``, ``assistant``, ``user`` with tool results, ``rate_limit_event``,
``result``). So the session driver, the live view, the usage file (company accounts), the limit pause, the API-error
retry and the stall watchdog work unchanged.

API forms (``AIW_API_FORM``; ``auto`` picks one from the provider):

  messages   messages API with tool use (``POST <base>/messages``)
  chat       OpenAI-compatible chat completions with function calling, also local servers (``POST <base>/chat/completions``)
  responses  OpenAI-compatible responses API with function calling (``POST <base>/responses``)
  gemini     Gemini ``streamGenerateContent`` with function declarations

Tools are the Chief API (the same routes ``aiw`` reaches with the chief token). There is no shell, no file access and
no code execution: an unknown tool name is answered with an error and nothing runs. The API key comes from the
environment (sourced from the 0600 secret file by the entrypoint) and is sent in a request header only, never in a URL,
an argument or a log line; provider error texts are cut and washed before they are shown.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from email.utils import parsedate_to_datetime

RUNNER_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FORMS = ("messages", "chat", "responses", "gemini")
PROVIDER_FORM = {"claude": "messages", "codex": "chat", "gemini": "gemini"}
DEFAULT_BASE = {"messages": "https://api.anthropic.com/v1", "chat": "https://api.openai.com/v1",
                "responses": "https://api.openai.com/v1", "gemini": "https://generativelanguage.googleapis.com/v1beta"}
KEY_VARS = {"messages": ("ANTHROPIC_API_KEY",), "chat": ("OPENAI_API_KEY",), "responses": ("OPENAI_API_KEY",),
            "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY")}
DEFAULT_MODEL = {"messages": "claude-sonnet-5-5", "chat": "gpt-5.1", "responses": "gpt-5.1", "gemini": "gemini-2.5-pro"}
DEFAULT_WINDOW = {"messages": 200_000, "chat": 128_000, "responses": 400_000, "gemini": 1_000_000}
MESSAGES_VERSION = "2023-06-01"

TOOL_RESULT_MAX = 12_000       # characters of one tool result handed back to the model
ERROR_TEXT_MAX = 300           # characters of a provider error text shown in the live view / reply
TRANSIENT_STATUS = (408, 409, 425, 500, 502, 503, 504, 520, 522, 524, 529)
AUTH_STATUS = (401, 403)

SYSTEM_PROMPT = (
    "You are the Chief of this AIWerkstatt company: the coordinator that reads what happens and files, follows up and "
    "prioritises the work of the agents. You have NO shell, NO file system and NO code execution. Everything you know "
    "and everything you do goes through the tools, which call the company's Chief API with your own narrow token. "
    "Each user message is a wake batch, a seed or a person's message. Read before you act (company_status, "
    "decisions_list, knowledge_search); check the decision register before asking a person. Writes follow your mode: "
    "in observer mode they become proposals that a person approves. Never ask for or write down a credential. You can "
    "never release, publish, approve plans, change settings, users, providers or secrets, or install updates; propose "
    "a task instead. You never build anything yourself: split a request into a few precise tasks for the slots "
    "(file_task, with a tier class and what done means), then answer every human message on its own with "
    "reply_message, by its number, naming the tasks you filed. Do not wait for results: they, the questions of the "
    "slots and review findings come back as events in a later wake; then read the result with task_detail, answer a "
    "question or send weak work back with follow_up, and accept good work with accept_task. When a wake asks for the "
    "daily handover, write it with write_handover. End each turn with a short plain-text reply."
)
COMPACT_PROMPT = (
    "Summarise this conversation for yourself so you can continue without it: who asked what, what you decided, which "
    "tool calls already ran and with which result (ids of tasks, proposals and questions), what is still open and the "
    "exact next step. Plain text, at most 400 words. Do not call tools."
)


def _env_int(name, default, lo=0, hi=10 ** 9):
    try:
        v = int(str(os.environ.get(name, "")).strip() or default)
    except ValueError:
        v = default
    return max(lo, min(hi, v))


def _env_delays(name, default):
    raw = os.environ.get(name)
    raw = default if raw is None else raw
    return [max(0.0, float(x)) for x in raw.split(",") if x.strip().replace(".", "", 1).isdigit()]


def resolve_form(provider, form=""):
    """The API form for this run: explicit ``form`` if valid, else the provider's natural form, else ''."""
    form = (form or "").strip().lower()
    if form in FORMS:
        return form
    return PROVIDER_FORM.get((provider or "").strip().lower(), "")


# ======================================================================== tools (the Chief API, nothing else)

def _s(desc, **extra):
    return dict({"type": "string", "description": desc}, **extra)


def _i(desc):
    return {"type": "integer", "description": desc}


def _obj(props, required=()):
    return {"type": "object", "properties": props, "required": list(required)}


TOOLS = [
    {"name": "company_status", "description": "Chief mode, budget, open questions and proposals, and all projects. "
     "Set events to also get the latest company events.",
     "parameters": _obj({"events": {"type": "boolean", "description": "include the latest events"}})},
    {"name": "project_detail", "description": "One project with its tasks.",
     "parameters": _obj({"project": _s("project id")}, ["project"])},
    {"name": "task_detail", "description": "One task (thread) with its messages and state.",
     "parameters": _obj({"thread": _i("task (thread) id")}, ["thread"])},
    {"name": "events_feed", "description": "Company events after an event id (read only).",
     "parameters": _obj({"since": _i("last event id you have seen (0 = from the start)")})},
    {"name": "plans_list", "description": "All plans with state and progress.", "parameters": _obj({})},
    {"name": "plan_detail", "description": "One plan with its entries.",
     "parameters": _obj({"name": _s("plan name")}, ["name"])},
    {"name": "file_task", "description": "File a new task for a project (direct in leading mode within the daily "
     "budget, otherwise a proposal).",
     "parameters": _obj({"project": _s("project id"), "title": _s("short title"), "text": _s("the full task"),
                         "class": _s("tier class: picks model and effort from the tier policy",
                                     enum=["trivial", "light", "standard", "hard", "critical"]),
                         "model": _s("model (optional, instead of a class)"), "effort": _s("effort (optional)"),
                         "reason": _s("why this task and this tier, one short sentence"),
                         "for": _i("the chat message number this task is for")}, ["project", "title", "text"])},
    {"name": "follow_up", "description": "Add a follow-up to an existing task (by mode); also the answer to a "
     "question a slot asked in its result.",
     "parameters": _obj({"thread": _i("task (thread) id"), "text": _s("the follow-up"), "reason": _s("why"),
                         "for": _i("the chat message number this is for (optional)")}, ["thread", "text"])},
    {"name": "stop_task", "description": "Stop a task that runs or waits (by mode).",
     "parameters": _obj({"thread": _i("task (thread) id"), "reason": _s("why it is stopped"),
                         "for": _i("the chat message number this is for (optional)")}, ["thread", "reason"])},
    {"name": "reply_message", "description": "Answer ONE chat message of a person by its number (every human message "
     "needs its own reply; say which tasks you filed for it).",
     "parameters": _obj({"message": _i("the chat message number you answer"), "text": _s("your answer")},
                        ["message", "text"])},
    {"name": "chat_note", "description": "A short status line in the chat that answers no message in particular "
     "(never instead of a reply).",
     "parameters": _obj({"text": _s("the note")}, ["text"])},
    {"name": "accept_task", "description": "Accept a finished task after reading its result with task_detail; the "
     "chat shows it under the message the task was made for.",
     "parameters": _obj({"thread": _i("task (thread) id"), "note": _s("what you checked")}, ["thread", "note"])},
    {"name": "tier_policy", "description": "Which model and effort each tier class gets (for one project's provider).",
     "parameters": _obj({"project": _s("project id (optional)")})},
    {"name": "change_priority", "description": "Change the queue priority of a task (by mode).",
     "parameters": _obj({"thread": _i("task (thread) id"),
                         "action": _s("what to do", enum=["urgent", "normal", "front", "up", "down", "end", "position"]),
                         "position": _i("target position (only for action position)"), "reason": _s("why")},
                        ["thread", "action"])},
    {"name": "propose", "description": "Always a proposal that a person decides (task, followup or priority).",
     "parameters": _obj({"action": _s("the action", enum=["task", "followup", "priority", "stop"]),
                         "payload": {"type": "object", "description": "same fields as file_task / follow_up / "
                                     "change_priority"},
                         "reason": _s("why")}, ["action", "payload"])},
    {"name": "ask_person", "description": "Ask a person a question; the answer wakes you later.",
     "parameters": _obj({"question": _s("the question"),
                         "options": {"type": "array", "items": {"type": "string"}, "description": "up to 6 options"}},
                        ["question"])},
    {"name": "knowledge_search", "description": "Search the company knowledge store.",
     "parameters": _obj({"query": _s("search words")}, ["query"])},
    {"name": "knowledge_read", "description": "Read one knowledge document by its path.",
     "parameters": _obj({"path": _s("document path, e.g. notes/chief-rules.md")}, ["path"])},
    {"name": "decisions_list", "description": "Read the decision register.",
     "parameters": _obj({"q": _s("filter word (optional)")})},
    {"name": "decision_propose", "description": "Propose an entry for the decision register (a person decides).",
     "parameters": _obj({"topic": _s("topic"), "text": _s("the decision"), "key": _s("key (optional)")},
                        ["topic", "text"])},
    {"name": "requests_list", "description": "Read the request book.",
     "parameters": _obj({"open": {"type": "boolean", "description": "only open requests"}})},
    {"name": "request_propose", "description": "Propose a new request for the request book (a person decides).",
     "parameters": _obj({"quote": _s("the request in the person's words"), "project": _s("project id (optional)")},
                        ["quote"])},
    {"name": "write_handover", "description": "Write today's handover (asked for by the daily handover wake): the state, "
     "what is open and the next step. Stored by the server and used to seed your next fresh session.",
     "parameters": _obj({"state": _s("where things stand"), "open": _s("what is still open"),
                         "next": _s("the next step")}, ["state", "open", "next"])},
    {"name": "propose_lesson", "description": "Propose a lesson for the knowledge store (always a proposal; an admin "
     "takes it over).",
     "parameters": _obj({"name": _s("short lesson name"), "rule": _s("the rule"), "why": _s("why it matters"),
                         "how": _s("how to apply it"), "reason": _s("why you propose it now")},
                        ["name", "rule", "why", "how"])},
    {"name": "update_todo_list", "description": "Your step list for this turn (shown live to people).",
     "parameters": _obj({"todos": {"type": "array", "description": "all steps", "items": _obj({
         "content": _s("step"), "status": _s("state", enum=["pending", "in_progress", "completed"]),
         "activeForm": _s("step in -ing form")}, ["content", "status"])}}, ["todos"])},
]
TOOL_NAMES = {t["name"] for t in TOOLS}


class ToolFailed(Exception):
    """A tool call that did not work; the message goes back to the model as an error result."""


def _aiw():
    if RUNNER_DIR not in sys.path:
        sys.path.insert(0, RUNNER_DIR)
    import aiw  # noqa: E402  (the Chief's command line module: token from file, narrow routes)
    return aiw


def _int_arg(args, name, required=True):
    v = args.get(name)
    if v is None or v == "":
        if required:
            raise ToolFailed("%s is required" % name)
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ToolFailed("%s must be a number" % name)


def _str_arg(args, name, required=True):
    v = args.get(name)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise ToolFailed("%s is required" % name)
        return None
    return str(v)


def run_tool(name, args):
    """Run one tool against the Chief API. Returns a JSON-able result; raises ToolFailed with a readable reason."""
    if name not in TOOL_NAMES:
        raise ToolFailed("unknown tool %r - there is no shell or file access; available tools: %s"
                         % (str(name)[:60], ", ".join(sorted(TOOL_NAMES))))
    if not isinstance(args, dict):
        raise ToolFailed("the arguments must be a JSON object")
    if name == "update_todo_list":
        todos = args.get("todos")
        if not isinstance(todos, list):
            raise ToolFailed("todos must be a list")
        return {"ok": True, "steps": len(todos)}
    aiw = _aiw()
    q = urllib.parse.quote
    try:
        if name == "company_status":
            _, st = aiw.call("GET", "/api/firm/chief/status")
            _, pr = aiw.call("GET", "/api/projects")
            res = {"chief": st, "projects": [{"id": p.get("id"), "name": p.get("name"), "tasks": p.get("threads"),
                                              "active": p.get("active")} for p in pr.get("projects", [])]}
            if args.get("events"):
                _, ev = aiw.call("GET", "/api/firm/events", query={"since": 0, "limit": 50})
                res["events"] = ev.get("events", ev)
            return res
        if name == "project_detail":
            return aiw.call("GET", "/api/projects/%s" % q(_str_arg(args, "project"), safe=""))[1]
        if name == "task_detail":
            return aiw.task_summary(aiw.call("GET", "/api/threads/%d" % _int_arg(args, "thread"))[1])
        if name == "accept_task":
            _, d = aiw.call("POST", "/api/firm/chief/accept", {"thread": _int_arg(args, "thread"),
                                                               "note": _str_arg(args, "note")})
            return {"accepted": d.get("thread")}
        if name == "reply_message":
            _, d = aiw.call("POST", "/api/firm/chief/reply", {"reply_to": _int_arg(args, "message"),
                                                              "text": _str_arg(args, "text")})
            m = d.get("message") or {}
            return {"reply": m.get("id"), "answers": m.get("reply_to")}
        if name == "chat_note":
            _, d = aiw.call("POST", "/api/firm/chief/say", {"text": _str_arg(args, "text")})
            return {"note": (d.get("message") or {}).get("id")}
        if name == "tier_policy":
            return aiw.call("GET", "/api/firm/chief/tiers", query={"project": _str_arg(args, "project", False)})[1]
        if name == "events_feed":
            return aiw.call("GET", "/api/firm/events",
                            query={"since": _int_arg(args, "since", False) or 0, "limit": 50})[1]
        if name == "plans_list":
            return aiw.call("GET", "/api/firm/plans")[1]
        if name == "plan_detail":
            return aiw.call("GET", "/api/firm/plans/%s" % q(_str_arg(args, "name"), safe=""))[1]
        if name in ("file_task", "follow_up", "change_priority", "stop_task"):
            if name == "file_task":
                action, payload = "task", {"project": _str_arg(args, "project"), "title": _str_arg(args, "title"),
                                           "text": _str_arg(args, "text")}
                for k in ("model", "effort", "class"):
                    if _str_arg(args, k, False):
                        payload[k] = args[k]
            elif name == "follow_up":
                action, payload = "followup", {"thread": _int_arg(args, "thread"), "text": _str_arg(args, "text")}
            elif name == "stop_task":
                action, payload = "stop", {"thread": _int_arg(args, "thread"), "reason": _str_arg(args, "reason")}
            else:
                action, payload = "priority", {"thread": _int_arg(args, "thread"), "action": _str_arg(args, "action")}
                if _int_arg(args, "position", False) is not None:
                    payload["position"] = _int_arg(args, "position")
            if _int_arg(args, "for", False) is not None:
                payload["for"] = [_int_arg(args, "for")]
            _, d = aiw.call("POST", "/api/firm/chief/act",
                            {"action": action, "payload": payload, "reason": str(args.get("reason") or "")})
            if "done" in d:
                return {"done": d["done"]}
            p = d.get("proposal") or {}
            return {"proposal": p.get("id"), "why": p.get("reason"),
                    "note": "a person decides; you get the result as an event"}
        if name == "propose":
            payload = args.get("payload")
            if not isinstance(payload, dict):
                raise ToolFailed("payload must be an object")
            _, d = aiw.call("POST", "/api/firm/chief/propose", {"action": _str_arg(args, "action"), "payload": payload,
                                                                "reason": str(args.get("reason") or "")})
            return {"proposal": (d.get("proposal") or {}).get("id")}
        if name == "ask_person":
            opts = args.get("options") or []
            if not isinstance(opts, list):
                raise ToolFailed("options must be a list")
            _, d = aiw.call("POST", "/api/firm/chief/ask",
                            {"text": _str_arg(args, "question"), "options": [str(o) for o in opts][:6]})
            return {"question": (d.get("question") or {}).get("id"),
                    "note": "the answer arrives as an event in a later wake"}
        if name == "knowledge_search":
            _, d = aiw.call("GET", "/api/firm/chief/knowledge/search", query={"q": _str_arg(args, "query")})
            return [{"path": r.get("path"), "title": r.get("title"), "snippet": r.get("snippet")}
                    for r in d.get("results", [])]
        if name == "knowledge_read":
            _, d = aiw.call("GET", "/api/firm/chief/knowledge/doc", query={"path": _str_arg(args, "path")})
            return {"path": args["path"], "content": d.get("content") or ""}
        if name == "decisions_list":
            _, d = aiw.call("GET", "/api/firm/decisions", query={"q": _str_arg(args, "q", False), "limit": 50})
            return [{"id": x.get("id"), "topic": x.get("topic"), "key": x.get("key"), "state": x.get("state"),
                     "text": x.get("text")} for x in d.get("decisions", [])]
        if name == "decision_propose":
            topic = _str_arg(args, "topic")
            key = _str_arg(args, "key", False) or "chief:" + "-".join(
                "".join(c if c.isalnum() else " " for c in topic.lower()).split())[:100]
            payload = {"topic": topic, "text": _str_arg(args, "text"), "state": "info", "key": key, "source": "chief"}
            _, d = aiw.call("POST", "/api/firm/chief/book", {"kind": "decision", "payload": payload})
            return {"proposal": (d.get("proposal") or {}).get("id")}
        if name == "requests_list":
            _, d = aiw.call("GET", "/api/firm/requests", query={"open": "1" if args.get("open") else None, "limit": 50})
            return [{"id": x.get("id"), "quote": x.get("quote"), "project": x.get("project"), "state": x.get("state")}
                    for x in d.get("requests", [])]
        if name == "write_handover":
            _, d = aiw.call("POST", "/api/firm/chief/handover",
                            {k: _str_arg(args, k) for k in ("state", "open", "next")})
            return {"handover": (d.get("handover") or {}).get("path")}
        if name == "propose_lesson":
            payload = {k: _str_arg(args, k) for k in ("name", "rule", "why", "how")}
            _, d = aiw.call("POST", "/api/firm/chief/propose", {"action": "lesson", "payload": payload,
                                                                "reason": str(args.get("reason") or "")
                                                                or "lesson proposed by the Chief"})
            return {"proposal": (d.get("proposal") or {}).get("id"),
                    "note": "an admin decides whether this lesson is taken over"}
        if name == "request_propose":
            payload = {"quote": _str_arg(args, "quote")}
            if _str_arg(args, "project", False):
                payload["project"] = args["project"]
            _, d = aiw.call("POST", "/api/firm/chief/book", {"kind": "request", "payload": payload})
            return {"proposal": (d.get("proposal") or {}).get("id")}
    except aiw.Fail as e:
        raise ToolFailed(str(e))
    raise ToolFailed("tool %s is not wired" % name)   # pragma: no cover - every name above returns


# ======================================================================== provider errors

class ApiError(Exception):
    """kind: transient (retry), limit (usage limit: pause), auth (401/403), fatal (the request itself is wrong)."""

    def __init__(self, message, kind="transient", status=None, retry_after=None):
        super().__init__(message)
        self.kind, self.status, self.retry_after = kind, status, retry_after


def retry_after_s(headers, now=None):
    """Seconds from a Retry-After header (number or HTTP date), or None."""
    if headers is None:
        return None
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if not raw:
        return None
    raw = str(raw).strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        return max(0.0, dt.timestamp() - (time.time() if now is None else now))
    except (TypeError, ValueError, IndexError):
        return None


def wash(text, secrets=()):
    """A provider text as one short line, with every known secret value cut out."""
    t = " ".join(str(text or "").split())
    for s in secrets:
        if s and len(s) >= 6:
            t = t.replace(s, "[redacted]")
    return t[:ERROR_TEXT_MAX] + (" ..." if len(t) > ERROR_TEXT_MAX else "")


def classify(status, headers, body, short_wait=60.0, secrets=()):
    """An HTTP error -> ApiError. A 429 that names a short wait is a throttle (transient); a 429 about quota or
    without a short wait is a real usage limit. 5xx, 408/409/529 and friends are transient."""
    text = body
    try:
        o = json.loads(body)
        err = o.get("error") if isinstance(o, dict) else None
        if isinstance(o, list) and o and isinstance(o[0], dict):
            err = o[0].get("error")
        if isinstance(err, dict):
            text = " ".join(str(err.get(k) or "") for k in ("type", "status", "code", "message")).strip() or body
        elif isinstance(err, str):
            text = err
    except (ValueError, AttributeError):
        pass
    msg = wash("HTTP %d: %s" % (status, text), secrets)
    ra = retry_after_s(headers)
    if status == 429:
        low = str(text).lower()
        quota = any(w in low for w in ("insufficient_quota", "quota", "billing", "credit", "resource_exhausted"))
        if not quota and ra is not None and ra <= short_wait:
            return ApiError(msg, "transient", status, ra)
        return ApiError(msg, "limit", status, ra)
    if status in TRANSIENT_STATUS or status >= 500:
        return ApiError(msg, "transient", status, ra if ra is not None and ra <= short_wait else None)
    if status in AUTH_STATUS:
        return ApiError(msg, "auth", status)
    return ApiError(msg, "fatal", status)


# ======================================================================== HTTP + server-sent events

def sse_events(resp):
    """Yield (event, data) from a server-sent event stream. Raises ApiError(transient) when the stream breaks."""
    event, data = "", []
    try:
        while True:
            raw = resp.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if not line:
                if data:
                    yield event, "\n".join(data)
                event, data = "", []
                continue
            if line.startswith(":"):
                continue
            field, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if field == "event":
                event = value
            elif field == "data":
                data.append(value)
    except (OSError, socket.timeout, ValueError) as e:     # reset, timeout, broken chunked encoding
        raise ApiError("the stream broke off: %s" % type(e).__name__, "transient")
    if data:
        yield event, "\n".join(data)


def post_stream(url, headers, body, timeout, short_wait, secrets):
    """POST JSON, return the open streaming response. HTTP and network errors become ApiError."""
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST")
    for k, v in headers.items():
        req.add_header(k, v)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "text/event-stream")
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", errors="replace")
        except OSError:
            raw = ""
        raise classify(e.code, e.headers, raw, short_wait, secrets)
    except (urllib.error.URLError, OSError, socket.timeout) as e:
        reason = getattr(e, "reason", None) or type(e).__name__
        raise ApiError(wash("the API is unreachable: %s" % reason, secrets), "transient")


# ======================================================================== conversation (neutral) -> API forms
# history entries:
#   {"role": "user", "text": str}
#   {"role": "assistant", "text": str, "calls": [{"id", "name", "args"}]}
#   {"role": "tool", "results": [{"id", "name", "content": str, "error": bool}]}

def _merge(msgs, key="content"):
    """Join consecutive messages of the same role (two user texts in a row, tool results followed by a user text)."""
    out = []
    for m in msgs:
        if out and out[-1]["role"] == m["role"]:
            a, b = out[-1][key], m[key]
            a = a if isinstance(a, list) else [{"type": "text", "text": a}] if key == "content" else a
            b = b if isinstance(b, list) else [{"type": "text", "text": b}] if key == "content" else b
            out[-1] = dict(out[-1], **{key: a + b})
        else:
            out.append(dict(m))
    return out


def to_messages(history):
    msgs = []
    for h in history:
        if h["role"] == "user":
            msgs.append({"role": "user", "content": h["text"]})
        elif h["role"] == "assistant":
            blocks = [{"type": "text", "text": h["text"]}] if h.get("text") else []
            blocks += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]}
                       for c in h.get("calls") or []]
            msgs.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "(no text)"}]})
        else:
            msgs.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": r["id"], "content": r["content"], "is_error": bool(r["error"])}
                for r in h["results"]]})
    return _merge(msgs)


def to_chat(history, system):
    msgs = [{"role": "system", "content": system}]
    for h in history:
        if h["role"] == "user":
            if msgs[-1]["role"] == "user":
                msgs[-1] = dict(msgs[-1], content=msgs[-1]["content"] + "\n\n" + h["text"])
            else:
                msgs.append({"role": "user", "content": h["text"]})
        elif h["role"] == "assistant":
            m = {"role": "assistant", "content": h.get("text") or None}
            if h.get("calls"):
                m["tool_calls"] = [{"id": c["id"], "type": "function",
                                    "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                                   for c in h["calls"]]
            msgs.append(m)
        else:
            msgs += [{"role": "tool", "tool_call_id": r["id"], "content": r["content"]} for r in h["results"]]
    return msgs


def to_responses(history):
    items = []
    for h in history:
        if h["role"] == "user":
            items.append({"role": "user", "content": h["text"]})
        elif h["role"] == "assistant":
            if h.get("text"):
                items.append({"role": "assistant", "content": h["text"]})
            items += [{"type": "function_call", "call_id": c["id"], "name": c["name"],
                       "arguments": json.dumps(c["args"])} for c in h.get("calls") or []]
        else:
            items += [{"type": "function_call_output", "call_id": r["id"], "output": r["content"]}
                      for r in h["results"]]
    return items


def to_gemini(history):
    contents = []
    for h in history:
        if h["role"] == "user":
            contents.append({"role": "user", "parts": [{"text": h["text"]}]})
        elif h["role"] == "assistant":
            parts = [{"text": h["text"]}] if h.get("text") else []
            parts += [{"functionCall": {"name": c["name"], "args": c["args"]}} for c in h.get("calls") or []]
            contents.append({"role": "model", "parts": parts or [{"text": "(no text)"}]})
        else:
            contents.append({"role": "user", "parts": [
                {"functionResponse": {"name": r["name"], "response": {"content": r["content"], "error": r["error"]}}}
                for r in h["results"]]})
    return _merge(contents, key="parts")


def _parse_args(raw):
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        v = json.loads(raw)
    except ValueError:
        return {"_invalid_json": str(raw)[:200]}
    return v if isinstance(v, dict) else {"_invalid_json": str(raw)[:200]}


class Reply:
    def __init__(self):
        self.text, self.calls = "", []
        self.usage = {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0}
        self.stop = ""

    def ctx_tokens(self):
        return self.usage["in"] + self.usage["cache_read"] + self.usage["cache_write"]


class Client:
    """One API form. ``call(history, system, tools, on_text)`` -> Reply; ``on_text(text)`` per finished text block."""

    def __init__(self, form, base, key, model, max_tokens=8192, timeout=120.0, short_wait=60.0):
        self.form, self.base = form, (base or DEFAULT_BASE[form]).rstrip("/")
        self.key, self.model = key or "", model
        self.max_tokens, self.timeout, self.short_wait = max_tokens, timeout, short_wait

    # -- request
    def _request(self, history, system, tools):
        f = self.form
        if f == "messages":
            h = {"anthropic-version": MESSAGES_VERSION}
            if self.key:
                h["x-api-key"] = self.key
            body = {"model": self.model, "max_tokens": self.max_tokens, "system": system, "stream": True,
                    "messages": to_messages(history)}
            if tools:
                body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                                 for t in tools]
            return self.base + "/messages", h, body
        if f in ("chat", "responses"):
            h = {"Authorization": "Bearer " + self.key} if self.key else {}
            if f == "chat":
                body = {"model": self.model, "messages": to_chat(history, system), "stream": True,
                        "stream_options": {"include_usage": True}}
                if tools:
                    body["tools"] = [{"type": "function", "function": {
                        "name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
                        for t in tools]
                return self.base + "/chat/completions", h, body
            body = {"model": self.model, "instructions": system, "input": to_responses(history), "stream": True,
                    "store": False}
            if tools:
                body["tools"] = [{"type": "function", "name": t["name"], "description": t["description"],
                                  "parameters": t["parameters"]} for t in tools]
            return self.base + "/responses", h, body
        h = {"x-goog-api-key": self.key} if self.key else {}
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": to_gemini(history)}
        if tools:
            body["tools"] = [{"functionDeclarations": [
                {"name": t["name"], "description": t["description"], "parameters": t["parameters"]} for t in tools]}]
        return ("%s/models/%s:streamGenerateContent?alt=sse" % (self.base, urllib.parse.quote(self.model, safe=""))), h, body

    def call(self, history, system, tools, on_text=None):
        url, headers, body = self._request(history, system, tools)
        resp = post_stream(url, headers, body, self.timeout, self.short_wait, (self.key,))
        try:
            return getattr(self, "_read_" + self.form)(resp, on_text or (lambda _t: None))
        finally:
            try:
                resp.close()
            except OSError:
                pass

    # -- stream readers (each raises ApiError(transient) when the stream ends without its final marker)
    def _stream_error(self, o):
        err = o.get("error") if isinstance(o, dict) else None
        err = err if isinstance(err, dict) else {"message": str(err or o)}
        kind = str(err.get("type") or err.get("code") or err.get("status") or "")
        msg = wash("stream error: %s %s" % (kind, err.get("message") or ""), (self.key,))
        low = kind.lower()
        if "rate_limit" in low or "quota" in low or "resource_exhausted" in low:
            return ApiError(msg, "limit", 429)
        if any(w in low for w in ("overloaded", "api_error", "server", "unavailable", "timeout", "internal")):
            return ApiError(msg, "transient", 529 if "overloaded" in low else 500)
        return ApiError(msg, "fatal", 400)

    def _read_messages(self, resp, on_text):
        r, blocks, done = Reply(), {}, False
        for ev, data in sse_events(resp):
            try:
                o = json.loads(data)
            except ValueError:
                continue
            t = o.get("type") or ev
            if t == "message_start":
                u = (o.get("message") or {}).get("usage") or {}
                r.usage["in"] = int(u.get("input_tokens") or 0)
                r.usage["cache_read"] = int(u.get("cache_read_input_tokens") or 0)
                r.usage["cache_write"] = int(u.get("cache_creation_input_tokens") or 0)
                r.usage["out"] = int(u.get("output_tokens") or 0)
            elif t == "content_block_start":
                cb = o.get("content_block") or {}
                blocks[o.get("index", 0)] = {"type": cb.get("type"), "id": cb.get("id"), "name": cb.get("name"),
                                             "text": cb.get("text") or "", "json": ""}
            elif t == "content_block_delta":
                b, d = blocks.get(o.get("index", 0)), o.get("delta") or {}
                if b is None:
                    continue
                if d.get("type") == "text_delta":
                    b["text"] += d.get("text") or ""
                elif d.get("type") == "input_json_delta":
                    b["json"] += d.get("partial_json") or ""
            elif t == "content_block_stop":
                b = blocks.get(o.get("index", 0))
                if b and b["type"] == "text" and b["text"]:
                    r.text += b["text"]
                    on_text(b["text"])
                elif b and b["type"] == "tool_use":
                    r.calls.append({"id": b["id"] or _call_id(), "name": b["name"] or "", "args": _parse_args(b["json"])})
            elif t == "message_delta":
                r.stop = (o.get("delta") or {}).get("stop_reason") or r.stop
                u = o.get("usage") or {}
                if u.get("output_tokens") is not None:
                    r.usage["out"] = int(u.get("output_tokens") or 0)
            elif t == "message_stop":
                done = True
                break
            elif t == "error":
                raise self._stream_error(o)
        if not done:
            raise ApiError("the stream ended before the answer was complete", "transient")
        return r

    def _read_chat(self, resp, on_text):
        r, calls, done, finished = Reply(), {}, False, False
        for _ev, data in sse_events(resp):
            if data.strip() == "[DONE]":
                done = True
                break
            try:
                o = json.loads(data)
            except ValueError:
                continue
            if o.get("error"):
                raise self._stream_error(o)
            u = o.get("usage")
            if isinstance(u, dict):
                r.usage["in"] = int(u.get("prompt_tokens") or 0)
                r.usage["out"] = int(u.get("completion_tokens") or 0)
                cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
                r.usage["cache_read"], r.usage["in"] = int(cached), max(0, r.usage["in"] - int(cached))
            for ch in o.get("choices") or []:
                d = ch.get("delta") or {}
                if d.get("content"):
                    r.text += d["content"]
                for tc in d.get("tool_calls") or []:
                    c = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                    c["id"] = tc.get("id") or c["id"]
                    fn = tc.get("function") or {}
                    c["name"] += fn.get("name") or ""
                    c["args"] += fn.get("arguments") or ""
                if ch.get("finish_reason"):
                    r.stop, finished = ch["finish_reason"], True
        if not (done or finished):
            raise ApiError("the stream ended before the answer was complete", "transient")
        if r.text:
            on_text(r.text)
        r.calls = [{"id": c["id"] or _call_id(), "name": c["name"], "args": _parse_args(c["args"])}
                   for _, c in sorted(calls.items())]
        return r

    def _read_responses(self, resp, on_text):
        r, done = Reply(), False
        for ev, data in sse_events(resp):
            try:
                o = json.loads(data)
            except ValueError:
                continue
            t = o.get("type") or ev
            if t == "response.output_item.done":
                it = o.get("item") or {}
                if it.get("type") == "message":
                    txt = "".join(c.get("text") or "" for c in it.get("content") or []
                                  if c.get("type") in ("output_text", "text"))
                    if txt:
                        r.text += txt
                        on_text(txt)
                elif it.get("type") == "function_call":
                    r.calls.append({"id": it.get("call_id") or it.get("id") or _call_id(), "name": it.get("name") or "",
                                    "args": _parse_args(it.get("arguments"))})
            elif t in ("response.completed", "response.incomplete"):
                u = (o.get("response") or {}).get("usage") or {}
                cached = (u.get("input_tokens_details") or {}).get("cached_tokens") or 0
                r.usage["in"] = max(0, int(u.get("input_tokens") or 0) - int(cached))
                r.usage["cache_read"] = int(cached)
                r.usage["out"] = int(u.get("output_tokens") or 0)
                r.stop, done = t.split(".")[-1], True
                break
            elif t in ("response.failed", "error"):
                raise self._stream_error((o.get("response") or {}) if t == "response.failed" else o)
        if not done:
            raise ApiError("the stream ended before the answer was complete", "transient")
        return r

    def _read_gemini(self, resp, on_text):
        r, finished = Reply(), False
        for _ev, data in sse_events(resp):
            try:
                o = json.loads(data)
            except ValueError:
                continue
            if isinstance(o, dict) and o.get("error"):
                raise self._stream_error(o)
            u = o.get("usageMetadata") or {}
            if u:
                cached = int(u.get("cachedContentTokenCount") or 0)
                r.usage["in"] = max(0, int(u.get("promptTokenCount") or 0) - cached)
                r.usage["cache_read"] = cached
                r.usage["out"] = int(u.get("candidatesTokenCount") or 0) + int(u.get("thoughtsTokenCount") or 0)
            for cand in o.get("candidates") or []:
                for p in (cand.get("content") or {}).get("parts") or []:
                    if p.get("text") and not p.get("thought"):
                        r.text += p["text"]
                    elif p.get("functionCall"):
                        fc = p["functionCall"]
                        r.calls.append({"id": fc.get("id") or _call_id(), "name": fc.get("name") or "",
                                        "args": fc.get("args") if isinstance(fc.get("args"), dict) else {}})
                if cand.get("finishReason"):
                    r.stop, finished = cand["finishReason"], True
        if not finished:
            raise ApiError("the stream ended before the answer was complete", "transient")
        if r.stop in ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT") and not r.text and not r.calls:
            raise ApiError("the provider refused the answer (%s)" % r.stop, "fatal", 400)
        if r.text:
            on_text(r.text)
        return r


def _call_id():
    return "call_" + uuid.uuid4().hex[:20]


# ======================================================================== the loop process

def _emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class Loop:
    """One session: reads stream-json user lines, runs tool turns, prints stream-json lines."""

    def __init__(self, client, session_id, state_dir="", window=200_000, max_steps=30, retry_delays=(2, 5, 15),
                 compact_pct=85, sleep=time.sleep, tool_fn=run_tool, system=SYSTEM_PROMPT):
        self.client, self.sid, self.state_dir = client, session_id, state_dir
        self.window, self.max_steps, self.retry_delays = window, max_steps, list(retry_delays)
        self.compact_pct, self.sleep, self.tool_fn, self.system = compact_pct, sleep, tool_fn, system
        self.history, self.last_ctx = [], 0

    # -- persistence (the transcript lives on the persistent per-thread dir, never a secret in it)
    def _path(self):
        return os.path.join(self.state_dir, "%s.json" % self.sid) if self.state_dir else ""

    def load(self):
        p = self._path()
        if not p or not os.path.exists(p):
            return False
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return False
        hist = d.get("history") if isinstance(d, dict) else None
        if not isinstance(hist, list):
            return False
        # A user text that never got an answer is fed again by the driver (re-queued task): drop it, never twice.
        while hist and hist[-1].get("role") == "user":
            hist.pop()
        self.history, self.last_ctx = hist, int(d.get("ctx") or 0)
        return True

    def save(self):
        p = self._path()
        if not p:
            return
        try:
            os.makedirs(self.state_dir, mode=0o700, exist_ok=True)
            tmp = p + ".tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "form": self.client.form, "model": self.client.model, "ctx": self.last_ctx,
                           "history": self.history}, f, ensure_ascii=False)
            os.replace(tmp, p)
        except OSError:
            pass   # a lost transcript only costs the context of the next resume, never the run

    # -- output in the shapes of the Claude stream
    def _note(self, text):
        _emit({"type": "assistant", "session_id": self.sid,
               "message": {"content": [{"type": "thinking", "thinking": text}]}})

    def _result(self, text, usage, error=None):
        o = {"type": "result", "session_id": self.sid, "result": text, "total_cost_usd": 0.0,
             "usage": {"input_tokens": usage["in"], "cache_creation_input_tokens": usage["cache_write"],
                       "output_tokens": usage["out"]},
             "modelUsage": {self.client.model: {"contextWindow": self.window}}}
        if error is None:
            o.update(subtype="success", is_error=False)
        else:
            o.update(subtype="error", is_error=True)
            if error.kind == "limit":
                o["error"], o["api_error_status"] = "rate_limit", 429
                reset = int(time.time() + error.retry_after) if error.retry_after else 0
                o["rate_limit_info"] = {"status": "rejected", "resetsAt": reset}
                _emit({"type": "rate_limit_event", "session_id": self.sid, "rate_limit_info": o["rate_limit_info"]})
            elif error.kind in ("transient", "auth"):
                o["terminal_reason"] = "api_error"
                if error.status:
                    o["api_error_status"] = error.status
        _emit(o)

    # -- one model request with in-run retries for transient errors
    def _ask(self, tools, on_text):
        attempt = 0
        while True:
            try:
                return self.client.call(self.history, self.system, tools, on_text)
            except ApiError as e:
                if e.kind != "transient" or attempt >= len(self.retry_delays):
                    raise
                wait = e.retry_after if e.retry_after is not None else self.retry_delays[attempt]
                attempt += 1
                self._note("API hiccup (%s) - attempt %d/%d in %ds" % (e, attempt, len(self.retry_delays), int(wait)))
                self.sleep(wait)

    # -- compaction: a summary from the model, else a mechanical cut that keeps the newest complete exchange
    def compact(self, why="manual"):
        if len(self.history) < 2:
            return "Nothing to compact."
        before = len(self.history)
        summary = ""
        saved = self.history
        try:
            self.history = saved + [{"role": "user", "text": COMPACT_PROMPT}]
            summary = self._ask(None, None).text.strip()
        except ApiError as e:
            self._note("Compaction summary failed (%s) - keeping only the newest messages" % e)
        finally:
            self.history = saved
        if summary:
            self.history = [{"role": "user", "text": "[Summary of the conversation so far]\n" + summary}]
        else:
            keep = 6
            cut = len(self.history) - keep
            while 0 < cut < len(self.history) and self.history[cut].get("role") != "user":
                cut += 1
            tail = self.history[cut:] if 0 < cut < len(self.history) else []
            self.history = [{"role": "user", "text": "[%d earlier messages were removed to free the context]"
                             % (before - len(tail))}] + tail
        self.last_ctx = 0
        self.save()
        return "Context compacted (%s): %d messages -> %d." % (why, before, len(self.history))

    def _over(self):
        return self.window and self.last_ctx >= self.window * self.compact_pct / 100.0

    # -- one user message = one turn = exactly one result line
    def turn(self, text):
        if text.strip() == "/compact":
            self._result(self.compact("manual"), {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0})
            return
        start = len(self.history)
        self.history.append({"role": "user", "text": text})
        self.save()
        total = {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0}
        squeezed = False
        for _step in range(self.max_steps):
            if self._over():
                self._note(self.compact("automatic, %d%% of the context" % self.compact_pct))
            try:
                reply = self._ask(TOOLS, self._say)
            except ApiError as e:
                low = str(e).lower()
                if (e.kind == "fatal" and not squeezed and e.status in (400, 413)
                        and any(w in low for w in ("too long", "too many tokens", "context", "maximum"))):
                    squeezed = True     # the conversation outgrew the model: compact once and ask again
                    self._note(self.compact("the provider said the context is too long"))
                    start = -1          # no rollback after a compaction
                    continue
                if e.kind == "fatal" and len(self.history) == start + 1:
                    del self.history[start:]    # the request itself is refused: never carry it into the next wake
                    self.save()
                if e.kind == "limit":
                    msg = "Usage limit of the provider reached (%s)." % e
                elif e.kind == "fatal":    # wording matters: the driver retries on "API error", a wrong request must not
                    msg = "The provider refused the request: %s" % e
                else:
                    msg = "API error: %s" % e
                self._result(msg, total, e)
                return
            for k in total:
                total[k] += reply.usage[k]
            self.last_ctx = reply.ctx_tokens()
            blocks = [{"type": "tool_use", "id": c["id"], "input": c["args"],
                       "name": "TodoWrite" if c["name"] == "update_todo_list" else c["name"]} for c in reply.calls]
            _emit({"type": "assistant", "session_id": self.sid, "message": {"content": blocks, "usage": {
                "input_tokens": reply.usage["in"], "cache_read_input_tokens": reply.usage["cache_read"],
                "cache_creation_input_tokens": reply.usage["cache_write"], "output_tokens": reply.usage["out"]}}})
            self.history.append({"role": "assistant", "text": reply.text, "calls": reply.calls})
            self.save()
            if not reply.calls:
                text_out = reply.text.strip() or "(The model ended its turn without text.)"
                self._result(text_out, total)
                return
            results = []
            for c in reply.calls:
                try:
                    if "_invalid_json" in c["args"]:
                        raise ToolFailed("the arguments were not valid JSON")
                    content, err = json.dumps(self.tool_fn(c["name"], c["args"]), ensure_ascii=False), False
                except ToolFailed as e:
                    content, err = "Error: %s" % e, True
                except Exception as e:  # noqa: BLE001 - a tool bug must never end the session
                    content, err = "Error: the tool failed (%s)" % type(e).__name__, True
                if len(content) > TOOL_RESULT_MAX:
                    content = content[:TOOL_RESULT_MAX] + " ... (cut, %d characters)" % len(content)
                results.append({"id": c["id"], "name": c["name"], "content": content, "error": err})
            _emit({"type": "user", "session_id": self.sid, "message": {"content": [
                {"type": "tool_result", "tool_use_id": r["id"], "content": r["content"], "is_error": r["error"]}
                for r in results]}})
            self.history.append({"role": "tool", "results": results})
            self.save()
        self._result("Stopped after %d tool steps in one turn; the state is kept. Ask again to continue."
                     % self.max_steps, total)

    def _say(self, text):
        _emit({"type": "assistant", "session_id": self.sid, "message": {"content": [{"type": "text", "text": text}]}})

    def run(self, stream):
        _emit({"type": "system", "subtype": "init", "session_id": self.sid, "model": self.client.model,
               "tools": sorted(TOOL_NAMES)})
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            content = (msg.get("message") or {}).get("content", "") if isinstance(msg, dict) else ""
            if isinstance(content, list):
                content = "\n".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
            self.turn(str(content))


PROVIDER_KEY_VAR = {"claude": "ANTHROPIC_API_KEY", "codex": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}


def _key(form, provider=""):
    """The key for this run: AIW_API_KEY, else the provider's own key variable (an account's key sits there even when
    the account speaks another form on its own endpoint), else the form's usual variables. Empty when sending is off."""
    if os.environ.get("AIW_API_SEND_KEY", "1") == "0":
        return ""
    names = ["AIW_API_KEY", PROVIDER_KEY_VAR.get((provider or "").strip().lower(), "")] + list(KEY_VARS.get(form, ()))
    for var in names:
        if var and os.environ.get(var):
            return os.environ[var]
    return ""


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    resume = argv[argv.index("--resume") + 1] if "--resume" in argv and argv.index("--resume") + 1 < len(argv) else ""
    form = resolve_form(os.environ.get("WK_PROVIDER", ""), os.environ.get("AIW_API_FORM", ""))
    if not form:
        _emit({"type": "result", "subtype": "error", "is_error": True, "total_cost_usd": 0.0, "usage": {},
               "result": "No API form for provider %r: set the account's API form (messages, chat, responses or gemini)."
                         % os.environ.get("WK_PROVIDER", "")})
        return 2
    model = os.environ.get("WK_MODEL", "").strip()
    if not model or model == "auto":
        model = DEFAULT_MODEL[form]
    client = Client(form, os.environ.get("AIW_API_BASE", "").strip(), _key(form, os.environ.get("WK_PROVIDER", "")), model,
                    max_tokens=_env_int("AIW_API_TOOLS_MAX_TOKENS", 8192, 256, 200_000),
                    timeout=float(_env_int("AIW_API_TOOLS_TIMEOUT", 120, 5, 3600)),
                    short_wait=float(_env_int("AIW_API_TOOLS_SHORT_WAIT", 60, 0, 3600)))
    state = os.environ.get("AIW_API_STATE_DIR") or (
        os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "aiw-api") if os.environ.get("CLAUDE_CONFIG_DIR") else "")
    loop = Loop(client, resume or "api-" + uuid.uuid4().hex[:16], state,
                window=_env_int("AIW_API_CONTEXT_WINDOW", DEFAULT_WINDOW[form], 4096, 10_000_000),
                max_steps=_env_int("AIW_API_TOOLS_MAX_STEPS", 30, 1, 500),
                retry_delays=_env_delays("AIW_API_TOOLS_RETRY", "2,5,15"),
                compact_pct=_env_int("AIW_API_TOOLS_COMPACT_PCT", 85, 10, 99))
    if resume and not loop.load():
        loop.sid = "api-" + uuid.uuid4().hex[:16]   # transcript gone: a fresh session (the driver saves the new id)
    loop.run(sys.stdin)
    return 0


# ======================================================================== the run adapter (session.py side)

if __package__:
    from .base import RunContext, register
    from .claude_code import ClaudeAdapter

    class ApiToolsAdapter(ClaudeAdapter):
        """Starts the loop above. Parsing is the Claude adapter's: the loop prints the same stream shapes."""
        id = "api_tools"

        def __init__(self):
            super().__init__()
            form = resolve_form(os.environ.get("WK_PROVIDER", ""), os.environ.get("AIW_API_FORM", ""))
            self.model = DEFAULT_MODEL.get(form, "")

        def build_argv(self, ctx: RunContext) -> list[str]:
            form = resolve_form(os.environ.get("WK_PROVIDER", ""), os.environ.get("AIW_API_FORM", ""))
            self.model = ctx.model or DEFAULT_MODEL.get(form, "")
            argv = [sys.executable or "python3", os.path.abspath(__file__)]
            if ctx.resume_id:
                argv += ["--resume", ctx.resume_id]
            return argv

        def default_context_window(self, model: str) -> int:
            form = resolve_form(os.environ.get("WK_PROVIDER", ""), os.environ.get("AIW_API_FORM", ""))
            return _env_int("AIW_API_CONTEXT_WINDOW", DEFAULT_WINDOW.get(form, 200_000), 4096, 10_000_000)

    register(ApiToolsAdapter())


if __name__ == "__main__":
    sys.exit(main())
