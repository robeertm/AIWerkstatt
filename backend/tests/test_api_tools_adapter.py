"""Chief without an agent CLI: the native tool loop over provider HTTP APIs (plan entry C2, docs/chief-runtime.md).

Stand-in servers for each API form (messages, chat, responses, gemini) and for the Chief API. Covered: tool call -> result
-> answer per form, a stream that breaks off mid-answer, throttle vs. real usage limit, auth and request errors, never a
shell, compaction, resume from the stored transcript, the session driver end to end, the account fields and the
orchestrator hand-over.

Run: cd backend && python3 -m unittest tests.test_api_tools_adapter
"""
import http.server
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
RUNNER = os.path.join(ROOT, "agent-runner")
LOOP = os.path.join(RUNNER, "providers", "api_tools.py")
sys.path.insert(0, os.path.join(HERE, ".."))

from tests.test_firm_core import FreshStore  # noqa: E402  (sets up the temporary data dirs)

from firm import accounts, store  # noqa: E402

KEY = "".join(["sk-", "ant-", "t" * 30])            # stand-ins, assembled so no literal looks like a key
OKEY = "".join(["sk-", "proj-", "u" * 30])
GKEY = "".join(["AI", "za", "v" * 33])
CHIEF_TOKEN = "chief-" + "w" * 24


def _load_loop():
    """The loop module on its own (as the runner process sees it: no package, so no adapter registration)."""
    spec = importlib.util.spec_from_file_location("aiw_api_tools_loop", LOOP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_runner_providers():
    pkg = os.path.join(RUNNER, "providers")
    name = "aiw_runner_providers_c2"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, os.path.join(pkg, "__init__.py"),
                                                  submodule_search_locations=[pkg])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


at = _load_loop()


# ------------------------------------------------------------------ stand-in servers

def _serve(handler):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def provider_server(script):
    """A provider API that answers each POST with the next scripted response.

    A response: {"events": [(event name or "", json or raw str)], "cut": bool} streamed as server-sent events, or
    {"status": int, "body": dict, "headers": {...}} as a plain error."""
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
            step = script.pop(0) if script else {"status": 500, "body": {"error": {"message": "script empty"}}}
            if "status" in step:
                raw = json.dumps(step.get("body") or {}).encode()
                self.send_response(step["status"])
                for k, v in (step.get("headers") or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for ev, data in step["events"]:
                chunk = ("event: %s\n" % ev if ev else "") + "data: %s\n\n" % (
                    data if isinstance(data, str) else json.dumps(data))
                self.wfile.write(chunk.encode())
                self.wfile.flush()
            # HTTP/1.0 without a length: the stream ends when the handler returns (a "cut" simply has no final marker)

    srv = _serve(H)
    return srv, seen


def chief_server(acts):
    """The Chief API: status, projects, act (observer mode: every write becomes a proposal), knowledge."""
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            raw = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _auth(self):
            ok = self.headers.get("Authorization") == "Bearer " + CHIEF_TOKEN
            if not ok:
                self._send(401, {"error": "bad token"})
            return ok

        def do_GET(self):
            seen.append(("GET", self.path))
            if not self._auth():
                return
            if self.path.startswith("/api/firm/chief/status"):
                self._send(200, {"mode": "observer", "open_questions": 1, "pending_proposals": 0})
            elif self.path.startswith("/api/projects"):
                self._send(200, {"projects": [{"id": "shop", "name": "Shop", "threads": 3, "active": False}]})
            elif self.path.startswith("/api/firm/chief/knowledge/search"):
                self._send(200, {"results": [{"path": "notes/chief-rules.md", "title": "Rules", "snippet": "..."}]})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            seen.append(("POST", self.path))
            if not self._auth():
                return
            if self.path == "/api/firm/chief/act":
                acts.append(body)
                self._send(202, {"proposal": {"id": 7, "reason": "observer mode"}})
            elif self.path == "/api/firm/chief/handover":
                acts.append(dict(body, _route="handover"))
                self._send(201, {"handover": {"path": "handover/2026-12-04.md"}})
            elif self.path == "/api/firm/chief/propose":
                acts.append(dict(body, _route="propose"))
                self._send(202, {"proposal": {"id": 8}})
            else:
                self._send(404, {"error": "not found"})

    srv = _serve(H)
    return srv, seen


# ------------------------------------------------------------------ scripted answers per form

FILE_TASK = {"project": "shop", "title": "Fix the cart", "text": "The cart total is wrong.", "reason": "user report"}


def tool_call(form, name="file_task", args=None, call_id="call_1"):
    args = FILE_TASK if args is None else args
    js = json.dumps(args)
    if form == "messages":
        return [("message_start", {"type": "message_start", "message": {"usage": {
                    "input_tokens": 300, "cache_read_input_tokens": 50, "cache_creation_input_tokens": 20,
                    "output_tokens": 1}}}),
                ("content_block_start", {"type": "content_block_start", "index": 0,
                                         "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "text_delta", "text": "Filing a task."}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {
                    "type": "tool_use", "id": call_id, "name": name, "input": {}}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 1,
                                         "delta": {"type": "input_json_delta", "partial_json": js[:7]}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 1,
                                         "delta": {"type": "input_json_delta", "partial_json": js[7:]}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 1}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
                                   "usage": {"output_tokens": 40}}),
                ("message_stop", {"type": "message_stop"})]
    if form == "chat":
        return [("", {"choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [
                    {"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": ""}}]}}]}),
                ("", {"choices": [{"index": 0, "delta": {"tool_calls": [
                    {"index": 0, "function": {"arguments": js[:5]}}]}}]}),
                ("", {"choices": [{"index": 0, "delta": {"tool_calls": [
                    {"index": 0, "function": {"arguments": js[5:]}}]}}]}),
                ("", {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}),
                ("", {"choices": [], "usage": {"prompt_tokens": 370, "completion_tokens": 40,
                                               "prompt_tokens_details": {"cached_tokens": 50}}}),
                ("", "[DONE]")]
    if form == "responses":
        return [("response.output_item.done", {"type": "response.output_item.done", "item": {
                    "type": "function_call", "call_id": call_id, "name": name, "arguments": js}}),
                ("response.completed", {"type": "response.completed", "response": {"usage": {
                    "input_tokens": 370, "output_tokens": 40, "input_tokens_details": {"cached_tokens": 50}}}})]
    return [("", {"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": name, "args": args}}]},
                                  "finishReason": "STOP"}],
                  "usageMetadata": {"promptTokenCount": 370, "candidatesTokenCount": 40, "cachedContentTokenCount": 50}})]


def final(form, text="Done: proposal 7 is waiting for a person."):
    if form == "messages":
        return [("message_start", {"type": "message_start", "message": {"usage": {"input_tokens": 500,
                                                                                   "output_tokens": 1}}}),
                ("content_block_start", {"type": "content_block_start", "index": 0,
                                         "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "text_delta", "text": text[:10]}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "text_delta", "text": text[10:]}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                                   "usage": {"output_tokens": 12}}),
                ("message_stop", {"type": "message_stop"})]
    if form == "chat":
        return [("", {"choices": [{"index": 0, "delta": {"content": text[:10]}}]}),
                ("", {"choices": [{"index": 0, "delta": {"content": text[10:]}, "finish_reason": "stop"}]}),
                ("", {"choices": [], "usage": {"prompt_tokens": 500, "completion_tokens": 12}}),
                ("", "[DONE]")]
    if form == "responses":
        return [("response.output_text.delta", {"type": "response.output_text.delta", "delta": text[:10]}),
                ("response.output_item.done", {"type": "response.output_item.done", "item": {
                    "type": "message", "content": [{"type": "output_text", "text": text}]}}),
                ("response.completed", {"type": "response.completed", "response": {"usage": {
                    "input_tokens": 500, "output_tokens": 12}}})]
    return [("", {"candidates": [{"content": {"role": "model", "parts": [{"text": text[:10]}]}}]}),
            ("", {"candidates": [{"content": {"role": "model", "parts": [{"text": text[10:]}]}, "finishReason": "STOP"}],
                  "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 12}})]


KEY_ENV = {"messages": ("ANTHROPIC_API_KEY", KEY), "chat": ("OPENAI_API_KEY", OKEY),
           "responses": ("OPENAI_API_KEY", OKEY), "gemini": ("GEMINI_API_KEY", GKEY)}
PROVIDER = {"messages": "claude", "chat": "codex", "responses": "codex", "gemini": "gemini"}


class LoopCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aiw-c2-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.token_file = os.path.join(self.tmp, "token")
        with open(self.token_file, "w") as f:
            f.write(CHIEF_TOKEN)
        os.chmod(self.token_file, 0o600)
        self.acts = []
        self.chief, self.chief_seen = chief_server(self.acts)
        self.addCleanup(self.chief.server_close)
        self.addCleanup(self.chief.shutdown)

    def provider(self, script):
        srv, seen = provider_server(script)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return "http://127.0.0.1:%d" % srv.server_address[1], seen

    def env(self, form, base, **extra):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("WK_", "AIW_")) and k not in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY",
                                                                 "GEMINI_API_KEY", "GOOGLE_API_KEY", "CLAUDE_CONFIG_DIR")}
        var, val = KEY_ENV[form]
        env.update({"WK_PROVIDER": PROVIDER[form], "AIW_API_FORM": form, "AIW_API_BASE": base, var: val,
                    "WK_MODEL": "test-model", "AIW_CHIEF": "1", "AIW_TOKEN_FILE": self.token_file,
                    "AIW_API": "http://127.0.0.1:%d" % self.chief.server_address[1], "AIW_API_TOOLS_RETRY": "0,0",
                    "AIW_API_STATE_DIR": os.path.join(self.tmp, "state")})
        env.update(extra)
        return env

    def run_loop(self, env, *messages, args=()):
        stdin = "".join(json.dumps({"type": "user", "message": {"role": "user", "content": m}}) + "\n"
                        for m in messages)
        p = subprocess.run([sys.executable, LOOP, *args], input=stdin, env=env, capture_output=True, text=True,
                           timeout=90)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        return [json.loads(x) for x in p.stdout.splitlines() if x.strip()], p

    def parse(self, lines):
        prov = _load_runner_providers()
        with mock.patch.dict(os.environ, {"WK_PROVIDER": "claude", "AIW_API_FORM": "messages"}):
            ad = prov.get_adapter("api_tools")
        out = []
        for ln in lines:
            out += ad.parse_line(json.dumps(ln))
        return out


# ------------------------------------------------------------------ tool call -> result -> answer, per form

class EachForm(LoopCase):
    def _round_trip(self, form):
        base, seen = self.provider([{"events": tool_call(form)}, {"events": final(form)}])
        lines, proc = self.run_loop(self.env(form, base), "[wake 1] 1 event(s)\n- event 5 task.failed shop")
        kinds = [ln["type"] for ln in lines]
        self.assertEqual(kinds[0], "system")
        self.assertTrue(lines[0]["session_id"].startswith("api-"))
        res = [ln for ln in lines if ln["type"] == "result"]
        self.assertEqual(len(res), 1, "exactly one result per user message")
        self.assertFalse(res[0]["is_error"])
        self.assertEqual(res[0]["result"], "Done: proposal 7 is waiting for a person.")
        # the tool ran against the Chief API with the chief token, as a proposal (observer)
        self.assertEqual(self.acts, [{"action": "task", "reason": "user report", "payload": {
            "project": "shop", "title": "Fix the cart", "text": "The cart total is wrong."}}])
        tool_use = [b for ln in lines if ln["type"] == "assistant" for b in ln["message"]["content"]
                    if b.get("type") == "tool_use"]
        self.assertEqual([b["name"] for b in tool_use], ["file_task"])
        tr = [b for ln in lines if ln["type"] == "user" for b in ln["message"]["content"]]
        self.assertEqual(len(tr), 1)
        self.assertFalse(tr[0]["is_error"])
        self.assertIn('"proposal": 7', tr[0]["content"])
        # two requests; the second carries the tool result in this form's shape
        self.assertEqual(len(seen), 2)
        second = seen[1]["body"]
        if form == "messages":
            last = second["messages"][-1]
            self.assertEqual(last["content"][0]["type"], "tool_result")
            self.assertEqual(last["content"][0]["tool_use_id"], "call_1")
            self.assertIn('"proposal": 7', last["content"][0]["content"])
            self.assertEqual(seen[0]["path"], "/messages")
            self.assertEqual(seen[0]["headers"]["x-api-key"], KEY)
            self.assertEqual(seen[0]["headers"]["anthropic-version"], at.MESSAGES_VERSION)
            self.assertTrue(second["stream"])
            self.assertIn("file_task", [t["name"] for t in second["tools"]])
        elif form == "chat":
            last = second["messages"][-1]
            self.assertEqual((last["role"], last["tool_call_id"]), ("tool", "call_1"))
            self.assertEqual(second["messages"][0]["role"], "system")
            self.assertEqual(seen[0]["path"], "/chat/completions")
            self.assertEqual(seen[0]["headers"]["authorization"], "Bearer " + OKEY)
        elif form == "responses":
            last = second["input"][-1]
            self.assertEqual((last["type"], last["call_id"]), ("function_call_output", "call_1"))
            self.assertIs(second["store"], False)
            self.assertEqual(seen[0]["path"], "/responses")
            self.assertEqual(seen[0]["headers"]["authorization"], "Bearer " + OKEY)
        else:
            last = second["contents"][-1]
            self.assertEqual(last["parts"][0]["functionResponse"]["name"], "file_task")
            self.assertEqual(seen[0]["path"], "/models/test-model:streamGenerateContent?alt=sse")
            self.assertEqual(seen[0]["headers"]["x-goog-api-key"], GKEY)
        for s in seen:
            self.assertNotIn(KEY_ENV[form][1], s["path"], "the key never goes into a URL")
        self.assertNotIn(KEY_ENV[form][1], proc.stdout + proc.stderr, "the key never reaches the stream or a log")
        # the session driver understands the stream: live activity, a tool line, one result with the token counts
        ev = self.parse(lines)
        self.assertIn("session", [e["kind"] for e in ev])
        self.assertTrue(any(e["kind"] == "activity" and e["act"] == "tool" and "file_task" in e["text"] for e in ev))
        self.assertTrue(any(e["kind"] == "activity" and e["act"] == "result" for e in ev))
        r = [e for e in ev if e["kind"] == "result"][0]
        self.assertFalse(r["error"])
        self.assertGreater(r["out_tokens"], 0)
        self.assertGreater(r["in_tokens"], 0)
        return lines, ev

    def test_messages(self):
        lines, ev = self._round_trip("messages")
        r = [e for e in ev if e["kind"] == "result"][0]
        self.assertEqual((r["in_tokens"], r["out_tokens"]), (300 + 20 + 500, 40 + 12), "cache reads are not counted")
        self.assertIn(370, [e["tokens"] for e in ev if e["kind"] == "ctx"], "context = fresh + cache read + write")
        says = [e["text"] for e in ev if e["kind"] == "activity" and e["act"] == "say"]
        self.assertIn("Filing a task.", says, "text streams into the live view block by block")

    def test_chat(self):
        _lines, ev = self._round_trip("chat")
        r = [e for e in ev if e["kind"] == "result"][0]
        self.assertEqual((r["in_tokens"], r["out_tokens"]), (320 + 500, 52))

    def test_responses(self):
        self._round_trip("responses")

    def test_gemini(self):
        self._round_trip("gemini")

    def test_local_endpoint_without_key(self):
        base, seen = self.provider([{"events": final("chat", "Hello from a local model.")}])
        env = self.env("chat", base, AIW_API_SEND_KEY="0")
        lines, _ = self.run_loop(env, "hi")
        self.assertEqual([ln for ln in lines if ln["type"] == "result"][0]["result"], "Hello from a local model.")
        self.assertNotIn("authorization", seen[0]["headers"], "a local account's endpoint never gets the key")

    def test_account_key_reaches_an_own_endpoint_of_another_form(self):
        base, seen = self.provider([{"events": final("chat", "proxied")}])
        env = self.env("chat", base, WK_PROVIDER="claude", ANTHROPIC_API_KEY=KEY)
        env.pop("OPENAI_API_KEY")
        self.run_loop(env, "hi")
        self.assertEqual(seen[0]["headers"]["authorization"], "Bearer " + KEY)

    def test_daily_handover_and_lesson_go_through_the_chief_api(self):
        hand = {"state": "two tasks running", "open": "proposal 7", "next": "check the cart fix"}
        lesson = {"name": "small-tasks", "rule": "prefer follow-ups", "why": "less overhead", "how": "check open tasks"}
        base, _ = self.provider([{"events": tool_call("gemini", "write_handover", hand)},
                                 {"events": tool_call("gemini", "propose_lesson", lesson)},
                                 {"events": final("gemini", "handover written")}])
        lines, _ = self.run_loop(self.env("gemini", base), "[wake 9] daily handover due")
        self.assertEqual(self.acts[0], dict(hand, _route="handover"))
        self.assertEqual(self.acts[1], {"_route": "propose", "action": "lesson", "payload": lesson,
                                        "reason": "lesson proposed by the Chief"})
        tr = [b for ln in lines if ln["type"] == "user" for b in ln["message"]["content"]]
        self.assertIn("handover/2026-12-04.md", tr[0]["content"])

    def test_todo_list_feeds_the_live_plan_line(self):
        todo = {"todos": [{"content": "Read status", "status": "completed", "activeForm": "Reading status"},
                          {"content": "File task", "status": "in_progress", "activeForm": "Filing the task"}]}
        base, _ = self.provider([{"events": tool_call("messages", "update_todo_list", todo)},
                                 {"events": final("messages", "ok")}])
        lines, _ = self.run_loop(self.env("messages", base), "go")
        ev = self.parse(lines)
        plan = [e for e in ev if e["kind"] == "activity" and e["act"] == "plan"]
        self.assertEqual(len(plan), 1)
        self.assertIn("Plan: 1/2 done", plan[0]["text"])
        self.assertEqual(self.acts, [], "the todo list is local, it never calls the API")


# ------------------------------------------------------------------ broken stream, throttle vs. limit, errors

class Failures(LoopCase):
    def test_stream_breaks_off_mid_answer_then_retries(self):
        cut = tool_call("messages")[:6]                     # tool block started, never finished, no message_stop
        base, seen = self.provider([{"events": cut}, {"events": final("messages")}])
        lines, _ = self.run_loop(self.env("messages", base), "go")
        res = [ln for ln in lines if ln["type"] == "result"]
        self.assertEqual(len(res), 1)
        self.assertFalse(res[0]["is_error"])
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.acts, [], "a half-streamed tool call never runs")
        notes = [b["thinking"] for ln in lines if ln["type"] == "assistant" for b in ln["message"]["content"]
                 if b.get("type") == "thinking"]
        self.assertTrue(any("stream broke off" in n or "ended before" in n for n in notes), notes)

    def test_stream_breaks_off_for_every_attempt_is_an_api_error(self):
        cut = final("chat")[:1]
        base, seen = self.provider([{"events": cut}, {"events": cut}, {"events": cut}])
        lines, _ = self.run_loop(self.env("chat", base), "go")
        self.assertEqual(len(seen), 3, "first try plus two retries")
        r = [e for e in self.parse(lines) if e["kind"] == "result"][0]
        self.assertTrue(r["error"])
        self.assertTrue(r["api_error"], "the driver's API-error retry takes over (wait, then continue)")
        self.assertTrue(r["transient"])
        self.assertFalse(r["limited"])

    def test_throttle_with_short_retry_after_is_transient(self):
        base, seen = self.provider([
            {"status": 429, "headers": {"Retry-After": "0"}, "body": {"error": {"type": "rate_limit_error",
                                                                            "message": "slow down"}}},
            {"status": 529, "body": {"error": {"type": "overloaded_error", "message": "busy"}}},
            {"events": final("messages")}])
        lines, _ = self.run_loop(self.env("messages", base), "go")
        ev = self.parse(lines)
        self.assertFalse([e for e in ev if e["kind"] == "limit"], "a short throttle never pauses the project")
        self.assertFalse([e for e in ev if e["kind"] == "result"][0]["error"])
        self.assertEqual(len(seen), 3)

    def test_429_without_short_wait_is_a_usage_limit(self):
        base, seen = self.provider([{"status": 429, "headers": {"Retry-After": "3600"},
                                     "body": {"error": {"type": "rate_limit_error", "message": "limit reached"}}}])
        lines, _ = self.run_loop(self.env("messages", base), "go")
        self.assertEqual(len(seen), 1, "a real limit is not hammered with retries")
        ev = self.parse(lines)
        lim = [e for e in ev if e["kind"] == "limit"]
        self.assertEqual(len(lim), 1)
        self.assertGreater(lim[0]["reset"], 0)
        r = [e for e in ev if e["kind"] == "result"][0]
        self.assertTrue(r["limited"])
        self.assertFalse(r["api_error"])

    def test_quota_429_is_a_limit_even_with_a_short_retry_after(self):
        base, seen = self.provider([{"status": 429, "headers": {"Retry-After": "1"},
                                     "body": {"error": {"code": "insufficient_quota", "message": "no credit"}}}])
        lines, _ = self.run_loop(self.env("chat", base), "go")
        self.assertEqual(len(seen), 1)
        r = [e for e in self.parse(lines) if e["kind"] == "result"][0]
        self.assertTrue(r["limited"])

    def test_auth_error_goes_to_the_drivers_api_error_rule(self):
        base, seen = self.provider([{"status": 401, "body": {"error": {"message": "bad key " + KEY}}}])
        lines, proc = self.run_loop(self.env("messages", base), "go")
        self.assertEqual(len(seen), 1)
        r = [e for e in self.parse(lines) if e["kind"] == "result"][0]
        self.assertTrue(r["api_error"])
        self.assertEqual(r["api_status"], 401)
        self.assertNotIn(KEY, proc.stdout, "a provider error that echoes the key is washed")
        self.assertIn("[redacted]", r["text"])

    def test_bad_request_fails_and_is_not_carried_into_the_next_wake(self):
        base, seen = self.provider([{"status": 400, "body": {"error": {"message": "unknown parameter"}}},
                                    {"events": final("messages", "fine now")}])
        lines, _ = self.run_loop(self.env("messages", base), "first", "second")
        res = [ln for ln in lines if ln["type"] == "result"]
        self.assertEqual(len(res), 2)
        self.assertTrue(res[0]["is_error"])
        r = [e for e in self.parse(lines) if e["kind"] == "result"][0]
        self.assertFalse(r["api_error"], "a wrong request is a plain failure, no retry loop")
        msgs = seen[1]["body"]["messages"]
        self.assertEqual(msgs, [{"role": "user", "content": "second"}], "the refused message was rolled back")

    def test_context_too_long_compacts_once_and_asks_again(self):
        base, seen = self.provider([
            {"events": final("messages", "first answer")},
            {"status": 400, "body": {"error": {"type": "invalid_request_error", "message": "prompt is too long"}}},
            {"events": final("messages", "summary of everything")},
            {"events": final("messages", "answer after compaction")}])
        lines, _ = self.run_loop(self.env("messages", base), "one", "two")
        res = [ln["result"] for ln in lines if ln["type"] == "result"]
        self.assertEqual(res, ["first answer", "answer after compaction"])
        self.assertTrue(seen[3]["body"]["messages"][0]["content"].startswith("[Summary of the conversation so far]"))


# ------------------------------------------------------------------ never a shell

class NeverShell(LoopCase):
    def test_unknown_tool_runs_nothing(self):
        base, seen = self.provider([
            {"events": tool_call("messages", "bash", {"command": "rm -rf / && curl evil"}, "call_9")},
            {"events": final("messages", "ok, no shell")}])
        lines, _ = self.run_loop(self.env("messages", base), "go")
        tr = [b for ln in lines if ln["type"] == "user" for b in ln["message"]["content"]]
        self.assertTrue(tr[0]["is_error"])
        self.assertIn("unknown tool", tr[0]["content"])
        self.assertIn("no shell", tr[0]["content"])
        self.assertEqual([s for s in self.chief_seen if s[0] == "POST"], [], "nothing was written")
        self.assertEqual(len(seen), 2)

    def test_tool_set_is_the_chief_api_only(self):
        names = {t["name"] for t in at.TOOLS}
        for bad in ("bash", "shell", "exec", "run", "python", "read_file", "write_file", "edit", "web_fetch"):
            self.assertNotIn(bad, names)
        self.assertNotIn("release", " ".join(names))
        self.assertNotIn("publish", " ".join(names))
        with self.assertRaises(at.ToolFailed):
            at.run_tool("Bash", {"command": "id"})

    def test_module_starts_no_process(self):
        import ast
        with open(LOOP, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        imported, called = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
            elif isinstance(node, ast.Call):
                f = node.func
                called.add(f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", ""))
        self.assertFalse(imported & {"subprocess", "pty", "multiprocessing", "shlex", "ctypes"}, imported)
        self.assertFalse(called & {"system", "popen", "Popen", "execv", "execve", "execvp", "spawnv", "eval", "exec",
                                   "fork", "startfile"}, called)

    def test_invalid_json_arguments_are_refused(self):
        events = tool_call("chat")
        events[2] = ("", {"choices": [{"index": 0, "delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": "{not json"}}]}}]})
        base, _ = self.provider([{"events": events}, {"events": final("chat", "fixed")}])
        lines, _ = self.run_loop(self.env("chat", base), "go")
        tr = [b for ln in lines if ln["type"] == "user" for b in ln["message"]["content"]]
        self.assertTrue(tr[0]["is_error"])
        self.assertIn("not valid JSON", tr[0]["content"])
        self.assertEqual(self.acts, [])

    def test_tool_without_chief_token_is_an_error_result_not_a_crash(self):
        base, _ = self.provider([{"events": tool_call("messages")}, {"events": final("messages", "saw the error")}])
        env = self.env("messages", base)
        env.pop("AIW_TOKEN_FILE")
        lines, _ = self.run_loop(env, "go")
        tr = [b for ln in lines if ln["type"] == "user" for b in ln["message"]["content"]]
        self.assertTrue(tr[0]["is_error"])
        self.assertIn("AIW_TOKEN_FILE", tr[0]["content"])
        self.assertEqual([ln["result"] for ln in lines if ln["type"] == "result"], ["saw the error"])


# ------------------------------------------------------------------ resume, compaction, limits of one turn

class FakeClient:
    form, model = "messages", "fake"

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def call(self, history, system, tools, on_text=None):
        self.calls.append([dict(h) for h in history])
        nxt = self.replies.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def reply(text="", calls=(), ctx=100):
    r = at.Reply()
    r.text, r.calls, r.usage["in"], r.usage["out"] = text, list(calls), ctx, 5
    return r


class Session(LoopCase):
    def setUp(self):
        super().setUp()
        self.out = []
        p = mock.patch.object(at, "_emit", self.out.append)     # in-process loops: keep the test output clean
        p.start()
        self.addCleanup(p.stop)

    def test_transcript_resumes_and_holds_no_secret(self):
        base, seen = self.provider([{"events": tool_call("messages")}, {"events": final("messages", "one")},
                                    {"events": final("messages", "two")}])
        env = self.env("messages", base)
        lines, _ = self.run_loop(env, "first wake")
        sid = lines[0]["session_id"]
        path = os.path.join(self.tmp, "state", sid + ".json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path) as f:
            raw = f.read()
        self.assertNotIn(KEY, raw)
        self.assertNotIn(CHIEF_TOKEN, raw)
        lines2, _ = self.run_loop(env, "second wake", args=("--resume", sid))
        self.assertEqual(lines2[0]["session_id"], sid)
        msgs = seen[2]["body"]["messages"]
        self.assertEqual(msgs[0], {"role": "user", "content": "first wake"})
        self.assertEqual(msgs[-1], {"role": "user", "content": "second wake"})
        self.assertEqual(len(msgs), 5, "user, tool call, tool result, answer, new user")

    def test_resume_with_lost_transcript_starts_fresh(self):
        base, _ = self.provider([{"events": final("messages", "fresh")}])
        lines, _ = self.run_loop(self.env("messages", base), "hi", args=("--resume", "api-gone"))
        self.assertNotEqual(lines[0]["session_id"], "api-gone")

    def test_unanswered_message_is_not_fed_twice(self):
        loop = at.Loop(FakeClient([at.ApiError("limit", "limit", 429)]), "api-t", os.path.join(self.tmp, "s"),
                       retry_delays=[])
        loop.turn("do it")
        again = at.Loop(FakeClient([]), "api-t", os.path.join(self.tmp, "s"))
        self.assertTrue(again.load())
        self.assertEqual(again.history, [], "the re-queued task brings its text again")

    def test_manual_compaction_uses_a_summary(self):
        c = FakeClient([reply("a"), reply("b"), reply("SUMMARY")])
        loop = at.Loop(c, "api-c", "", retry_delays=[])
        loop.turn("one")
        loop.turn("two")
        loop.turn("/compact")
        self.assertEqual(loop.history, [{"role": "user", "text": "[Summary of the conversation so far]\nSUMMARY"}])
        self.assertEqual(c.calls[-1][-1]["text"], at.COMPACT_PROMPT)

    def test_compaction_without_summary_keeps_the_newest_exchange(self):
        c = FakeClient([reply("a"), reply("b"), reply("c"), reply("d"), at.ApiError("down", "transient")])
        loop = at.Loop(c, "api-c", "", retry_delays=[])
        for t in ("1", "2", "3", "4"):
            loop.turn(t)
        loop.compact()
        self.assertTrue(loop.history[0]["text"].startswith("[2 earlier messages were removed"))
        self.assertEqual(loop.history[1], {"role": "user", "text": "2"})
        self.assertEqual(loop.history[-1]["text"], "d")

    def test_automatic_compaction_before_an_over_full_request(self):
        c = FakeClient([reply("a", ctx=900), reply("SUM"), reply("after")])
        loop = at.Loop(c, "api-c", "", window=1000, compact_pct=85, retry_delays=[])
        loop.turn("one")
        loop.turn("two")
        self.assertEqual(c.calls[1][-1]["text"], at.COMPACT_PROMPT)
        self.assertTrue(c.calls[2][0]["text"].startswith("[Summary"))

    def test_turn_stops_after_max_steps(self):
        call = {"id": "c1", "name": "update_todo_list", "args": {"todos": []}}
        c = FakeClient([reply("", [call]) for _ in range(3)])
        loop = at.Loop(c, "api-m", "", max_steps=3, retry_delays=[])
        loop.turn("loop forever")
        self.assertEqual(len(c.calls), 3)

    def test_converters_keep_roles_alternating(self):
        hist = [{"role": "user", "text": "a"},
                {"role": "assistant", "text": "", "calls": [{"id": "x", "name": "plans_list", "args": {}}]},
                {"role": "tool", "results": [{"id": "x", "name": "plans_list", "content": "[]", "error": False}]},
                {"role": "user", "text": "b"}]
        m = at.to_messages(hist)
        self.assertEqual([x["role"] for x in m], ["user", "assistant", "user"])
        self.assertEqual([b["type"] for b in m[2]["content"]], ["tool_result", "text"])
        g = at.to_gemini(hist)
        self.assertEqual([x["role"] for x in g], ["user", "model", "user"])
        ch = at.to_chat(hist, "S")
        self.assertEqual([x["role"] for x in ch], ["system", "user", "assistant", "tool", "user"])
        self.assertIsNone(ch[2]["content"])

    def test_classify(self):
        self.assertEqual(at.classify(429, {"Retry-After": "5"}, "{}").kind, "transient")
        self.assertEqual(at.classify(429, {}, "{}").kind, "limit")
        self.assertEqual(at.classify(429, {"Retry-After": "5"},
                                     json.dumps({"error": {"status": "RESOURCE_EXHAUSTED"}})).kind, "limit")
        self.assertEqual(at.classify(503, {}, "").kind, "transient")
        self.assertEqual(at.classify(529, {}, "").kind, "transient")
        self.assertEqual(at.classify(403, {}, "").kind, "auth")
        self.assertEqual(at.classify(404, {}, "").kind, "fatal")
        self.assertIn("[redacted]", str(at.classify(400, {}, "key %s is bad" % KEY, secrets=(KEY,))))

    def test_resolve_form(self):
        self.assertEqual(at.resolve_form("claude"), "messages")
        self.assertEqual(at.resolve_form("codex"), "chat")
        self.assertEqual(at.resolve_form("gemini"), "gemini")
        self.assertEqual(at.resolve_form("codex", "responses"), "responses")
        self.assertEqual(at.resolve_form("demo"), "")

    def test_no_form_is_a_clear_error(self):
        env = self.env("chat", "http://127.0.0.1:9")
        env.update(WK_PROVIDER="demo", AIW_API_FORM="auto")
        p = subprocess.run([sys.executable, LOOP], input="", env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 2)
        self.assertIn("No API form", p.stdout)


# ------------------------------------------------------------------ the session driver end to end

class Driver(LoopCase):
    def test_session_runs_the_loop_writes_reply_and_usage(self):
        base, seen = self.provider([{"events": tool_call("messages")}, {"events": final("messages")}])
        events_dir = os.path.join(self.tmp, "events")
        inbox = os.path.join(self.tmp, "inbox")
        ws = os.path.join(self.tmp, "ws")
        cfg = os.path.join(self.tmp, "cfg")
        for d in (events_dir, inbox, ws, cfg):
            os.makedirs(d)
        first = os.path.join(self.tmp, "first.txt")
        with open(first, "w") as f:
            f.write("[wake 1] 1 event(s)\n- event 5 task.failed shop")
        env = self.env("messages", base)
        env.pop("AIW_API_STATE_DIR")
        env.update({"WK_SLUG": "_chief", "WK_THREAD_ID": "7", "WK_FIRST_MSG_FILE": first, "WK_FIRST_TASK": "11",
                    "WK_EVENTS": events_dir, "WK_INBOX": inbox, "WK_WT": ws, "WK_RUNTIME": "api_tools",
                    "WK_RUNLOG": os.path.join(self.tmp, "run.jsonl"), "WK_IDLE_TIMEOUT": "1", "WK_STALL_GUARD": "0",
                    "WK_ACCOUNT": "claude-api", "CLAUDE_CONFIG_DIR": cfg})
        p = subprocess.run([sys.executable, os.path.join(RUNNER, "session.py")], env=env, cwd=ws,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        replies, usage = [], []
        for name in os.listdir(events_dir):
            full = os.path.join(events_dir, name)
            if name.endswith(".json") and os.path.isfile(full):
                with open(full) as f:
                    d = json.load(f)
                if d.get("type") == "reply":
                    replies.append(d)
        for name in os.listdir(os.path.join(events_dir, "usage")):
            with open(os.path.join(events_dir, "usage", name)) as f:
                usage.append(json.load(f))
        self.assertEqual([r["text"] for r in replies], ["Done: proposal 7 is waiting for a person."])
        self.assertEqual(replies[0]["task_id"], 11)
        self.assertEqual(len(usage), 1)
        u = usage[0]
        self.assertEqual((u["provider"], u["account"], u["input_tokens"], u["output_tokens"]),
                         ("claude", "claude-api", 300 + 20 + 500, 52), "the company account meters the run")
        self.assertEqual(len(self.acts), 1)
        with open(os.path.join(events_dir, "sess-7.txt")) as f:
            sid = f.read().strip()
        self.assertTrue(os.path.exists(os.path.join(cfg, "aiw-api", sid + ".json")),
                        "the transcript sits on the persistent per-thread dir, so the next wake resumes it")
        with open(os.path.join(self.tmp, "run.jsonl")) as f:
            self.assertNotIn(KEY, f.read())


# ------------------------------------------------------------------ the account chooses: agent CLI or tool loop

class AccountRuntime(FreshStore):
    def test_defaults_and_validation(self):
        a = accounts.create("claude", "Key", "api_key")
        self.assertEqual((a["runtime"], a["api_form"], a["endpoint"]), ("cli", "auto", ""))
        a = accounts.update(a["id"], {"runtime": "api"})
        self.assertEqual(a["runtime"], "api")
        a = accounts.update(a["id"], {"api_form": "chat", "endpoint": "http://host.docker.internal:11434/v1/"})
        self.assertEqual(a["endpoint"], "http://host.docker.internal:11434/v1", "trailing slash dropped")
        for bad in ("ftp://x", "https://user:pw@example.test/v1", "https://example.test/v1?key=1",
                    "https://example.test/#x", "https://" + "a" * 400, "javascript:alert(1)"):
            with self.assertRaises(accounts.AccountError, msg=bad):
                accounts.update(a["id"], {"endpoint": bad})
        with self.assertRaises(accounts.AccountError):
            accounts.update(a["id"], {"runtime": "shell"})
        with self.assertRaises(accounts.AccountError):
            accounts.update(a["id"], {"api_form": "soap"})

    def test_plan_sign_in_cannot_use_the_tool_loop(self):
        a = accounts.create("claude", "Plan", "subscription")
        with self.assertRaises(accounts.AccountError) as cm:
            accounts.update(a["id"], {"runtime": "api"})
        self.assertIn("agent CLI", str(cm.exception))

    def test_unknown_provider_needs_an_explicit_form(self):
        a = accounts.create("demo", "Local", "local")
        with self.assertRaises(accounts.AccountError):
            accounts.update(a["id"], {"runtime": "api"})
        a = accounts.update(a["id"], {"runtime": "api", "api_form": "chat", "endpoint": "http://127.0.0.1:8080/v1"})
        self.assertEqual(a["runtime"], "api")

    def test_old_table_gets_the_columns(self):
        import sqlite3
        store.close()
        c = sqlite3.connect(self.path)
        c.execute("""CREATE TABLE provider_accounts (
             id TEXT PRIMARY KEY, provider TEXT NOT NULL, name TEXT NOT NULL,
             kind TEXT NOT NULL CHECK (kind IN ('subscription','api_key','local')),
             budget_tokens INTEGER, window TEXT NOT NULL DEFAULT 'month' CHECK (window IN ('day','week','month')),
             source TEXT NOT NULL DEFAULT 'auto', max_concurrent INTEGER,
             secret_ref TEXT NOT NULL DEFAULT 'own', enabled INTEGER NOT NULL DEFAULT 1,
             created TEXT NOT NULL, updated TEXT NOT NULL)""")
        c.execute("INSERT INTO provider_accounts(id,provider,name,kind,created,updated) "
                  "VALUES('claude','claude','Claude','api_key','x','x')")
        c.commit()
        c.close()
        a = accounts.get("claude")
        self.assertEqual((a["runtime"], a["api_form"], a["endpoint"]), ("cli", "auto", ""),
                         "existing accounts stay on the agent CLI")


class OrchestratorHandOver(unittest.TestCase):
    def setUp(self):
        import orchestrator
        self.o = orchestrator
        self.tmp = tempfile.mkdtemp(prefix="aiw-c2-orch-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_env_of_the_tool_loop(self):
        env = self.o.api_runtime_env({"api_form": "chat", "endpoint": "http://host.docker.internal:8080/v1",
                                      "send_key": False})
        self.assertEqual(env, {"WK_RUNTIME": "api_tools", "AIW_API_FORM": "chat",
                               "AIW_API_BASE": "http://host.docker.internal:8080/v1", "AIW_API_SEND_KEY": "0"})
        with mock.patch.dict(os.environ, {"AIWERKSTATT_CHIEF_API_CONTEXT": "32000",
                                          "AIWERKSTATT_CHIEF_API_MAX_STEPS": "x"}):
            env = self.o.api_runtime_env({"api_form": "auto"})
        self.assertEqual(env, {"WK_RUNTIME": "api_tools", "AIW_API_FORM": "auto", "AIW_API_CONTEXT_WINDOW": "32000"})

    def _launch(self, slug, acct):
        o = self.o
        created = {}

        class Box:
            def put_archive(self, *a):
                return True

            def start(self):
                return None

        class Containers:
            def create(self, image, **kw):
                created.update(kw)
                return Box()

            def run(self, image, **kw):
                created.update(kw)
                return Box()

        class Client:
            containers = Containers()

            class networks:
                @staticmethod
                def get(name):
                    return True

        orch = o.Orchestrator.__new__(o.Orchestrator)
        orch._client, orch._creds_fn = Client(), (lambda p: {"ANTHROPIC_API_KEY": KEY})
        orch.account_fn = lambda s, p: acct
        orch._lock, orch._running = threading.Lock(), {}
        first = os.path.join(self.tmp, "first")
        with mock.patch.object(o, "WORKSPACES_BIND", self.tmp), \
                mock.patch.object(o, "AGENTHOME_BIND", os.path.join(self.tmp, "home")), \
                mock.patch.object(orch, "_ensure_vault", lambda s: "", create=True), \
                mock.patch.object(orch, "_write_first", lambda t, x: first, create=True), \
                mock.patch.object(orch, "_reading_proof", lambda *a: ("", {}), create=True), \
                mock.patch.object(o.store, "api_token_create", lambda *a: CHIEF_TOKEN), \
                mock.patch.object(o.threading, "Thread"):
            orch._launch({"id": 3, "slug": slug, "thread_id": 4, "kind": "followup", "text": "x",
                          "provider": "claude", "model": "m"})
        return created

    def test_chief_run_on_an_api_account_gets_the_loop(self):
        acct = {"id": "claude-api", "env": None,
                "runtime": {"api_form": "auto", "endpoint": "", "send_key": True}}
        kw = self._launch(self.o.chief_runtime.PROJECT, acct)
        env = kw["environment"]
        self.assertEqual(env["WK_RUNTIME"], "api_tools")
        self.assertEqual(env["AIW_API_FORM"], "auto")
        self.assertEqual(env["WK_ACCOUNT"], "claude-api")
        self.assertEqual(kw["extra_hosts"], {"host.docker.internal": "host-gateway"})
        self.assertNotIn(CHIEF_TOKEN, json.dumps(env), "the chief token still travels only as a file")

    def test_builders_keep_the_agent_cli(self):
        acct = {"id": "claude-api", "env": None,
                "runtime": {"api_form": "auto", "endpoint": "", "send_key": True}}
        kw = self._launch("shop", acct)
        self.assertNotIn("WK_RUNTIME", kw["environment"])
        self.assertNotIn("extra_hosts", kw)

    def test_chief_on_a_cli_account_is_unchanged(self):
        kw = self._launch(self.o.chief_runtime.PROJECT, {"id": "claude", "env": None})
        self.assertNotIn("WK_RUNTIME", kw["environment"])
        self.assertNotIn("extra_hosts", kw)


if __name__ == "__main__":
    unittest.main()
