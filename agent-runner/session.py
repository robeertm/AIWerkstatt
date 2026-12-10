#!/usr/bin/env python3
"""AIWerkstatt session driver — one long-lived agent session per task, in a
container (provider-neutral).

Ported from the proven production driver. The valuable core is unchanged:
  * an ORDERED expectation queue maps each fed message to exactly one result,
  * mid-turn follow-ups folded by the provider are resolved together,
  * a context meter drives AUTO-COMPACTION so the session never dies on a full
    context, and the UI can trigger `/compact` manually,
  * usage (output tokens / cost) and rate-limit handling are tracked and
    reported, unanswered tasks are requeued on an unexpected exit.

Isolation is the CONTAINER, so this process is simply the direct parent of the
provider CLI and writes to its stdin pipe (no extra plumbing). Everything
provider-specific (argv, stdin encoding, stream parsing, compaction) lives
behind an ``AgentAdapter`` (see ``providers/``). Credentials arrive in the
environment (sourced by the entrypoint), never on the command line.
"""
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from providers import get_adapter, RunContext  # noqa: E402
from evidence import Evidence  # noqa: E402
import reading_proof  # noqa: E402
try:
    import stall_guard as _sg  # noqa: E402
except ImportError:  # pragma: no cover - without the module there is no stall guard
    _sg = None

# ---------------------------------------------------------------- env contract
SLUG        = os.environ["WK_SLUG"]
THREAD_ID   = int(os.environ["WK_THREAD_ID"])
REPO        = os.environ.get("WK_REPO", "")
PROVIDER    = os.environ.get("WK_PROVIDER", "claude")
MODEL       = os.environ.get("WK_MODEL", "")
EFFORT      = (os.environ.get("WK_EFFORT", "") or "").strip().lower()
READ_ONLY   = os.environ.get("AIW_ISSUE_ANALYSIS") == "1"   # entry I2: a sandboxed issue analysis only reads
CHIEF       = os.environ.get("AIW_CHIEF") == "1"            # a Chief wake: coordinator rules, no subagents
ALLOWED     = os.environ.get("WK_ALLOWED",
                             "Bash,Read,Edit,Write,Glob,Grep,WebFetch,WebSearch,TodoWrite")
WT          = os.environ.get("WK_WT", "/workspace")
FIRST_MSG_F = os.environ["WK_FIRST_MSG_FILE"]
FIRST_TASK  = int(os.environ["WK_FIRST_TASK"])
RESUME_SID  = os.environ.get("WK_RESUME_SID", "").strip()

EVENTS      = os.environ.get("WK_EVENTS", "/events")
USAGE_DIR   = os.environ.get("WK_USAGE_DIR", os.path.join(EVENTS, "usage"))
STATUS_FILE = os.environ.get("WK_STATUS_FILE", os.path.join(EVENTS, "status-%d.json" % THREAD_ID))
SESS_STATE  = os.environ.get("WK_SESS_STATE", os.path.join(EVENTS, "sess-%d.txt" % THREAD_ID))
LIMITFILE   = os.environ.get("WK_LIMITFILE", os.path.join(EVENTS, "limit.json"))
LASTFILE    = os.environ.get("WK_LASTFILE", os.path.join(EVENTS, "limit-last.json"))
PLAN_DIR    = os.environ.get("WK_PLAN_DIR", os.path.join(EVENTS, "plan"))
LIVEFILE    = os.environ.get("WK_LIVEFILE", os.path.join(EVENTS, "live-%d.jsonl" % THREAD_ID))
INBOX       = os.environ.get("WK_INBOX", "/inbox")
RUNLOG      = os.environ.get("WK_RUNLOG", "/tmp/agent-runlog.jsonl")

# How long a session stays open after "done" so a quick follow-up lands in the
# same live conversation. Kept short — once the agent is finished, the slot frees
# up fast; a later follow-up resumes the session (full context preserved). Raise
# via WK_IDLE_TIMEOUT if you want a longer warm window.
IDLE_TIMEOUT = int(os.environ.get("WK_IDLE_TIMEOUT", "30"))
MAX_SESSION  = int(os.environ.get("WK_MAX_SESSION", "7200"))
# One hint into the session this long before the maximum duration (save state, no new long runs). 0 = off.
MAX_WARN_S   = int(os.environ.get("WK_MAX_SESSION_WARN", "1200"))
MAX_WARN_TEXT = ("Heads-up from the workshop: this session reaches its maximum duration in about %d minutes. Save your state "
                 "now (commit, note the next step in the todo list), start no new long runs and answer the open task "
                 "as far as it is done. A task without an answer is queued again at the front and continues in this same session.")
# Stall watchdog: if the agent produces NO output for this long while tasks are still
# pending (e.g. it hangs in an API-retry dead end / on a dead socket), treat it as stuck,
# terminate it and re-queue the tasks. Without this the session would stay open forever
# (the idle timeout only fires when nothing is pending) and block the project's slot.
STALL_TIMEOUT = int(os.environ.get("WK_STALL_TIMEOUT", "600"))
AUTO_PCT     = int(os.environ.get("WK_AUTO_COMPACT_PCT", "80"))
# Compact at natural pauses: measured on a real fleet (7 days), Claude Code only compacts itself at ~366k tokens, far
# above what a turn needs, and a turn at 300k context re-reads ~4.5x as many cached tokens as one under 100k. So when a
# follow-up arrives while the agent is idle and the context is at least COMPACT_PAUSE_PCT % of an EFFECTIVE window
# (COMPACT_EFFECTIVE tokens, capped by the real window), the session compacts first and feeds the follow-up afterwards.
# 0 switches it off. Never in the middle of a turn.
COMPACT_PAUSE_PCT = int(os.environ.get("WK_COMPACT_PAUSE_PCT", "60"))
COMPACT_EFFECTIVE = int(os.environ.get("WK_COMPACT_EFFECTIVE", "300000"))
COMPACT_HOLD_S    = int(os.environ.get("WK_COMPACT_HOLD_S", "600"))
COMPACT_INSTRUCTION = ("Keep verbatim: the task text and every follow-up; the branch and commits of this task; what is done, "
                       "what is open and the next step; known pitfalls and decisions with their reason; the required result "
                       "lines and the files being worked on. Read file contents, long tool output and intermediate "
                       "reasoning may be shortened.")


def compact_pause_needed(tokens, window, fresh=True):
    """One rule: is a compaction due at this pause? `fresh` = the size comes from an answer AFTER the last compaction."""
    if COMPACT_PAUSE_PCT <= 0 or not fresh or not tokens:
        return False
    effective = min(int(window or COMPACT_EFFECTIVE), COMPACT_EFFECTIVE)
    return int(tokens) >= effective * COMPACT_PAUSE_PCT // 100
LIMIT_WAIT   = int(os.environ.get("WK_LIMIT_WAIT", "1800"))

# 🔁 API-error retry (0.17.0): a run that ends on an API/edge error (not a real usage limit) keeps its task
# open, waits the next delay and then continues in the SAME session. Comma-separated seconds, one entry per
# attempt; empty = off (the older immediate stream-resume path stays in charge).
API_RETRY_DELAYS = [int(x) for x in os.environ.get("AIW_API_RETRY_DELAYS", "120,300,900").split(",")
                    if x.strip().isdigit()]
PLAN_HINT = ("As the FIRST action update your todo list (TaskUpdate the existing steps or recreate them with "
             "TaskCreate, exactly one in_progress).")
API_CONTINUE = ("The previous attempt ended with an API error. Continue exactly where you left off - do not "
                "start over and do not repeat steps you already completed. Check the current state briefly, "
                "then finish the task. " + PLAN_HINT)
# A turn that ends with open background work is not a finished task (0.23.0). When the agent starts a long job in the
# background and ends its turn with "I am waiting for the notification", the result is NOT the final reply: the task stays
# open, the CLI wakes the agent itself when the job ends, and if it does not (nothing open for BG_EMPTY_S) or the job runs
# longer than BG_NUDGE_S, the driver feeds a continuation into the SAME session. At most BG_MAX continuations per task,
# then the task ends with a "stuck" reply (no requeue).
BG_MAX = int(os.environ.get("AIW_BG_MAX_CONTINUATIONS", "3"))
BG_NUDGE_S = int(os.environ.get("AIW_BG_NUDGE_S", "900"))
BG_EMPTY_S = int(os.environ.get("AIW_BG_EMPTY_S", "60"))
BG_CONTINUE = ("Automatic continuation by the workshop: your last turn ended while work was still open (a background "
               "task or an announced wait). Notifications after the end of a turn are not reliable. Check your "
               "background tasks now (read the output file or wait in the foreground with a timeout and a sleep "
               "loop) and carry on until the task is really done. End your turn only when nothing is open.")
STUCK_PREFIX = "\u23f3 Stuck on a background run"
# Reading proof (0.29.0, opt-in): with AIW_READING_PROOF=1 the result of the task that started this run must carry
# a valid `READ: <files>` line (AIW_READING_PATHS / AIW_READING_STEMS = JSON lists from the reading list in the first
# message). Without it the task is NOT finished: ONE follow-up ("Reading proof missing: read first, then confirm.") goes into
# the same session (AIW_READING_MAX_NUDGES, default 1). If the line is still missing the reply goes out anyway - no abort,
# no loop, nothing discarded; the session result (`reading`) says so. Unset = unchanged behaviour.
READING_PROOF = os.environ.get("AIW_READING_PROOF") == "1"
try:
    READING_STEMS = [str(x) for x in json.loads(os.environ.get("AIW_READING_STEMS") or "[]")]
    READING_PATHS = [str(x) for x in json.loads(os.environ.get("AIW_READING_PATHS") or "[]")]
except ValueError:
    READING_STEMS, READING_PATHS = [], []
try:
    READING_MAX_NUDGES = max(0, int(os.environ.get("AIW_READING_MAX_NUDGES", "1")))
except ValueError:
    READING_MAX_NUDGES = 1
# Fallback without a state event: short replies that only announce a wait (kept narrow; German variants because agents
# may answer in the language of the task).
_WAIT_PATTERN = re.compile(
    r"(?i)(i.ll (wait|report back) (for|when|once)|i will (wait|report back) (for|when|once)"
    r"|waiting for the (monitor|notification|background)|nothing (else )?to do until"
    r"|ich warte (auf|bis)|benachrichtigung (dieses|des|vom) monitors?|bis dahin ist nichts (weiter )?zu tun"
    r"|melde mich, ?sobald)")


def waits_only(text):
    """True if a (short) reply only announces waiting for something later. Long reports never match."""
    t = " ".join(str(text or "").split())
    return bool(t) and len(t) <= 1200 and bool(_WAIT_PATTERN.search(t[-500:]))


# 🩺 Stall guard (0.44.0; the orchestrator sets WK_STALL_GUARD=1 by default, 0 = off; see docs/stall-guard.md). While a turn is open the runner measures real
# activity every minute on several axes (output, CPU/I/O of the tool processes, growing logs, git, gate progress). Silence on
# ALL axes: stage 1 (15 min) nudges the agent, stage 2 (25 min) ends the hung tool processes and asks it to check the state
# and continue, stage 3 (40 min) ends the run cleanly and reports "hung" - the engine re-queues the task at the front with
# context (no "failed" event, so the normal self-healing retry does not fire a second time). Release/gate/deploy steps and
# their whole tool subtree are never ended. With the guard on, the plain output-silence watchdog is only a backstop.
STALL_GUARD = os.environ.get("WK_STALL_GUARD") == "1" and _sg is not None
STALL_STAGES = _sg.stages_from(os.environ.get("WK_STALL_GUARD_STAGES", "")) if _sg else (900, 1500, 2400)
try:
    STALL_TICK = float(os.environ.get("WK_STALL_GUARD_TICK_S", "60") or 60)
except ValueError:
    STALL_TICK = 60.0
STALL_PROGRESS_DIR = os.environ.get("AIW_STALL_GUARD_PROGRESS_DIR") or os.environ.get("AIWERKSTATT_PROGRESS_DIR", "")
STALL_PROC = os.environ.get("WK_STALL_GUARD_PROC", "/proc")
STALL_TMP = os.environ.get("WK_STALL_GUARD_TMP", "/tmp")
STALL_BACKSTOP = int(os.environ.get("WK_STALL_GUARD_BACKSTOP", str(STALL_STAGES[2] + 3600)) or 0)
STALL_NUDGE = ("Workshop stall guard (stage 1/3): for %s there has been no activity on any axis (no output, no CPU or I/O "
               "from your tools, no growing logs, no git activity, no gate progress). Your last action: %s. Check the real "
               "state now - read the log or the git state instead of waiting in a loop, and do not poll another run's "
               "process. If something else is blocking, work around it or finish with what is done.")
STALL_CONTINUE = ("Workshop stall guard (stage 2/3): a tool of yours showed no activity for %s and was ended (%s). Check the "
                  "current state briefly (git status, the files you were working on), do not repeat finished steps, and "
                  "continue. Do not wait for processes that belong to another run.")

# Knowledge folder (also read by the subagent rules block through the environment).
KNOWLEDGE_DIR = os.environ.get("AIW_KNOWLEDGE_DIR") or os.environ.get("WK_VAULT") or "/vault/%s" % SLUG
os.environ["AIW_KNOWLEDGE_DIR"] = KNOWLEDGE_DIR

_seq = 0
# Chief without an agent CLI (plan entry C2): WK_RUNTIME=api_tools runs the native tool loop over the provider's HTTP API
# instead of the provider CLI. The provider stays the same (usage file, account, limits); only the run adapter changes.
RUNTIME = os.environ.get("WK_RUNTIME", "").strip()
adapter = get_adapter("api_tools") if RUNTIME == "api_tools" else get_adapter(PROVIDER)
MODEL = MODEL or (adapter.model if adapter else "")
CTX_WINDOW = adapter.default_context_window(MODEL) if adapter else 200_000


def _api_reason(ev):
    """Short human reason for an API-error result (status + start of the text)."""
    txt = " ".join(str(ev.get("text") or "").split())[:80]
    st = ev.get("api_status")
    return ("%s \u00b7 %s" % (st, txt)) if st and txt else (str(st) if st else (txt or ev.get("reason") or "API error"))


def log(msg):
    sys.stderr.write("[session %s/%s] %s\n" % (SLUG, THREAD_ID, msg))
    sys.stderr.flush()


def _atomic_write(path, data, mode=0o644):
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except OSError as e:
        log("write %s failed: %s" % (path, e))


def emit(task_id, etype, text, payload=None):
    """Typed event into the shared events volume (the web control plane ingests it)."""
    global _seq
    _seq += 1
    d = {"task_id": (int(task_id) if task_id is not None else None),
         "thread_id": THREAD_ID, "repo": REPO, "type": etype, "text": text, "author": "Agent"}
    if payload is not None:
        d["payload"] = payload
    name = "%s.%d%03d.json" % (task_id if task_id is not None else "t", time.time_ns(), _seq % 1000)
    _atomic_write(os.path.join(EVENTS, name), json.dumps(d, ensure_ascii=False))


_live_seq = 0
LIVE = {"api_error": None,     # api_error state shown in the status file
        "background": {},      # open background tasks: id -> {description, type, since}
        "waiting": None,       # turn ended with open work: {since, continuations, reason}
        "sid": None,           # session id of this run (saved with the plan)
        "tasks": None,         # full todo list (id -> step), for the plan file
        "todo": None,          # plan summary shown in the status file: {done, total, current, stand_since[, carried_over]}
        "stall_guard": None}   # 0.44.0: state of the stall guard (stage, quiet_s, axes) for the overview
EVIDENCE = Evidence([KNOWLEDGE_DIR])
PLAN_MAX_AGE_S = 7 * 86400   # a saved plan older than this is ignored
RUN_STARTED = int(time.time())  # when THIS run began (a restart/resume is a new run) → "run since" in the UI
_last_output = [time.time()]   # when did the agent last produce ANY output (silent thinking included)? → status file


def emit_activity(act, text):
    """Append one line to the shared live-activity feed (the web tails it so the
    user can watch what the agent is doing, step by step). Append-only; the web
    reads it incrementally by byte offset."""
    global _live_seq
    _live_seq += 1
    rec = {"seq": _live_seq, "act": act, "text": text, "at": int(time.time())}
    try:
        os.makedirs(os.path.dirname(LIVEFILE), exist_ok=True)
        with open(LIVEFILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        log("live write failed: %s" % e)


def background_update(ev):
    """Fold one neutral `background` event into LIVE["background"]."""
    bg = LIVE["background"]
    now = int(time.time())
    if "tasks" in ev:
        done = ("completed", "failed", "killed", "cancelled", "stopped", "error")
        LIVE["background"] = {
            x["id"]: {"description": (bg.get(x["id"]) or {}).get("description") or x.get("description", "")[:80],
                      "type": x.get("type", ""), "since": (bg.get(x["id"]) or {}).get("since") or now}
            for x in ev["tasks"] if x.get("status") not in done}
    elif ev.get("started"):
        s = ev["started"]
        bg[s["id"]] = {"description": s.get("description", "")[:80], "type": s.get("type", ""), "since": now}
    elif ev.get("ended"):
        bg.pop(ev["ended"], None)


def _background_fields():
    d = {}
    if LIVE["background"]:
        d["background_open"] = len(LIVE["background"])
    w = LIVE["waiting"]
    if w:
        d["background_wait"] = {"since": w["since"], "count": len(LIVE["background"]),
                                "continuations": w["continuations"], "max": BG_MAX, "reason": w["reason"],
                                "description": next((v["description"] for v in LIVE["background"].values()
                                                     if v.get("description")), "")}
    return d


# Plan survives a resume: the last known todo list is saved next to the status file on every change (with the
# session id). A resumed run shows it at once (always) and continues the task list only when it resumes the SAME
# session (otherwise the CLI numbers its tasks from 1 again). A real reply discards it; older than 7 days is ignored.
def _plan_path():
    return os.path.join(os.path.dirname(STATUS_FILE), "plan-%d.json" % THREAD_ID)


def plan_summary(tasks):
    live = [t for t in tasks.values() if t.get("status") != "deleted"]
    cur = next((t for t in live if t.get("status") == "in_progress"), None)
    return {"done": sum(1 for t in live if t.get("status") == "completed"), "total": len(live),
            "current": ((cur or {}).get("active") or (cur or {}).get("subject") or "")[:100]}


def todo_with_stand(new):
    """0.44.0: `stand_since` = since when counter and current step are unchanged (remaining time "overdue since ...")."""
    old = LIVE.get("todo") or {}
    same = bool(old) and (old.get("done"), old.get("total"), old.get("current")) == (new["done"], new["total"], new["current"])
    new["stand_since"] = int(old.get("stand_since") or time.time()) if same else int(time.time())
    return new


def plan_save():
    """Save the last known plan (never raises)."""
    if not LIVE.get("todo"):
        return
    d = {"sid": LIVE.get("sid") or RESUME_SID or "", "todo": {k: v for k, v in LIVE["todo"].items() if k != "carried_over"},
         "tasks": LIVE.get("tasks") or {}, "saved": int(time.time())}
    try:
        _atomic_write(_plan_path(), json.dumps(d, ensure_ascii=False))
    except OSError:
        pass


def plan_take_over(resume_sid):
    """At start: take over this thread's last plan. Returns the task list to continue (same session only)
    or None; the summary is shown either way (LIVE["todo"] with carried_over)."""
    try:
        with open(_plan_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    todo = d.get("todo") if isinstance(d, dict) else None
    try:
        age = time.time() - int(d.get("saved") or 0)
    except (TypeError, ValueError):
        return None
    if not isinstance(todo, dict) or not todo.get("total") or age > PLAN_MAX_AGE_S:
        return None
    LIVE["todo"] = dict(todo, carried_over=True, stand_since=int(time.time()))   # a resumed run starts its clock anew
    same = bool(resume_sid) and d.get("sid") == resume_sid and isinstance(d.get("tasks"), dict)
    if same:
        LIVE["tasks"] = d["tasks"]
    log("plan carried over (%s/%s, %s)" % (todo.get("done"), todo.get("total"),
                                           "same session" if same else "display only"))
    return d["tasks"] if same else None


def plan_discard():
    try:
        os.remove(_plan_path())
    except OSError:
        pass


def write_status(ctx_pct, alive, pending, compacting=False):
    # model/effort ride along so the live "what the agent is doing" view can show WHICH model
    # and intensity this run actually uses (the values this session was launched with).
    _atomic_write(STATUS_FILE, json.dumps(
        {"alive": bool(alive), "ctx_pct": int(ctx_pct), "pending": int(pending),
         "compacting": bool(compacting), "thread_id": THREAD_ID, "slug": SLUG,
         "model": MODEL, "effort": EFFORT, "updated": int(time.time()), "run_started": RUN_STARTED,
         "last_output": int(_last_output[0]), "api_error": LIVE["api_error"],
         "evidence": EVIDENCE.as_dict(), **_background_fields(),
         **({"compacted": LIVE["compacted"]} if LIVE.get("compacted") else {}),
         **({"todo": LIVE["todo"]} if LIVE.get("todo") else {}),
         **({"stall_guard": LIVE["stall_guard"]} if LIVE.get("stall_guard") else {})}, ensure_ascii=False))


def write_limit(until, since, known=False):
    # `known` = the resume time is a REAL provider reset (not a retry-cadence guess); the
    # banner only shows a clock time when it's true.
    for p in (LIMITFILE, LASTFILE):
        _atomic_write(p, json.dumps({"until": int(until), "since": int(since), "known": bool(known)}))


def write_plan(ev, now=None):
    """Plan windows the CLI itself reported (Claude: its `rate_limit_event`; Copilot: `session.quota_observation`, the
    `monthly` slot), one file per provider + account. A window the event does not mention keeps its last reading; every
    window carries the time it was read. Never raises."""
    now = int(time.time() if now is None else now)
    acct = re.sub(r"[^A-Za-z0-9_.-]", "_", os.environ.get("WK_ACCOUNT", ""))[:60]
    path = os.path.join(PLAN_DIR, "%s%s.json" % (re.sub(r"[^a-z0-9_-]", "_", PROVIDER.lower()) or "claude",
                                                 ("-" + acct) if acct else ""))
    try:
        os.makedirs(PLAN_DIR, exist_ok=True)
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d, dict):
                d = {}
        except (OSError, ValueError):
            d = {}
        for slot in ("session", "weekly", "monthly"):
            if isinstance(ev.get(slot), dict):
                d[slot] = dict(ev[slot], at=now)
        if isinstance(ev.get("models"), list):     # models the account really ran on (Copilot: what the org allows)
            seen = [str(m)[:80] for m in (d.get("models") or []) if isinstance(m, str)]
            for m in ev["models"]:
                if isinstance(m, str) and m and m not in seen:
                    seen.append(m[:80])
            d["models"] = seen[-40:]
        d.update(provider=PROVIDER, account=os.environ.get("WK_ACCOUNT", ""), source="cli")
        if any(isinstance(ev.get(k), dict) for k in ("session", "weekly", "monthly")):
            d.update(status=str(ev.get("status") or ""), at=now)
        _atomic_write(path, json.dumps(d, ensure_ascii=False))
    except Exception as e:   # the plan display is optional; a run never fails because of it
        log("plan status not written: %r" % e)


def save_session_id(sid):
    _atomic_write(SESS_STATE, sid)


# 🔴 A dropped stream is not a failed order. When the provider aborts OUR stream with an
# API error, the session still exists on their side — so we resume it instead of letting the
# self-healer restart the whole order from scratch (which is slow, wastes tokens and can
# redo work that was already done).
STREAM_RETRY_MAX = int(os.environ.get("WK_STREAM_RETRY_MAX", "4"))


def start_agent(resume_id=None):
    """Start the provider CLI as a child process: stdin = pipe (we feed messages),
    stdout+stderr → runlog file (we tail it). The container is the isolation
    boundary. ``resume_id`` continues the RUNNING session after a stream abort."""
    argv = adapter.build_argv(RunContext(model=MODEL, effort=EFFORT,
                                         resume_id=resume_id or RESUME_SID,
                                         allowed_tools=ALLOWED, read_only=READ_ONLY, chief=CHIEF))
    log("exec: %s" % " ".join(argv))
    runlog_fh = open(RUNLOG, "wb")
    proc = subprocess.Popen(argv, cwd=WT, stdin=subprocess.PIPE,
                            stdout=runlog_fh, stderr=subprocess.STDOUT)
    return proc


def _sg_view(sg, now):
    """Status-file view of the stall guard: only numbers and fixed words."""
    st = sg.state(now)
    st["active"] = sorted((k for k, v in st["axes"].items() if v <= 300), key=lambda k: st["axes"][k])
    return st


def main():
    if adapter is None:
        emit(FIRST_TASK, "failed", "Unknown provider '%s'." % PROVIDER)
        print(json.dumps({"ok": False, "error": "unknown provider", "requeue": [FIRST_TASK]}))
        return
    log("start (provider=%s model=%s effort=%s resume=%s%s)"
        % (PROVIDER, MODEL, EFFORT or "default", RESUME_SID or "no", " runtime=api_tools" if RUNTIME == "api_tools" else ""))
    carried = plan_take_over(RESUME_SID)
    if carried is not None and hasattr(adapter, "seed_plan"):
        adapter.seed_plan(carried)
    proc = start_agent()

    def feed(text):
        try:
            proc.stdin.write(adapter.encode_user_message(text))
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            log("feed failed: %s" % e)

    with open(FIRST_MSG_F, "r", encoding="utf-8") as f:
        first = f.read()
    emit(FIRST_TASK, "ack", "Received — the agent is starting.")
    feed(first + ("\n\n" + PLAN_HINT if RESUME_SID and LIVE.get("todo") else ""))
    expected = deque()
    expected.append(("task", FIRST_TASK))

    # tail the runlog
    def open_runlog():
        """Open the runlog for tailing. Each (re)start truncates the file, so a stale
        file offset would silently swallow the whole output of the restarted agent."""
        for _ in range(200):
            if os.path.exists(RUNLOG):
                return open(RUNLOG, "r", encoding="utf-8", errors="replace")
            time.sleep(0.05)
        h = open(RUNLOG, "a+", encoding="utf-8", errors="replace"); h.seek(0)
        return h

    rlf = open_runlog()

    start = time.time()
    last_activity = start
    last_output = start        # stall watchdog: when did the agent last produce ANY output?
    ctx_pct = 0
    ctx_window = CTX_WINDOW
    sid = None
    sess_out = 0
    sess_in = 0               # input tokens (fresh + cache writes) summed over the session's results
    sess_cost = 0.0
    sess_credits = [0.0, 0.0]  # [AI credits, premium requests] as reported by the CLI (Copilot); 0 for other providers
    sess_turns = 0
    stopped = False
    stream_retries = 0        # stream aborts (API) since the last real answer
    restart_request = None    # (task_id, reason) — handled in the main loop, not in the parser
    controls_since_compact = 0
    api_attempts = 0          # API-error retries since the last real answer
    api_wait_until = 0.0      # when the next "continue" is due (0 = not waiting)
    api_tid = None
    api_gave_up = False
    bg_continuations = {}     # automatic continuations per task id (at most BG_MAX)
    bg_tid = None             # task currently waiting for its background work
    bg_empty_since = 0.0      # since when no background task is open (the CLI did not wake the agent)
    bg_anchor = 0.0           # start of the wait / last continuation
    stuck = None              # {"task_id","continuations","description","reason"} -> result
    answered = set()          # tasks that already have a final reply: no automatic continuation ever starts for them
    reading_nudges = {}       # reading-proof follow-ups per task id (at most READING_MAX_NUDGES)
    reading = {}              # reading proof state for the session result: required, entries, valid, nudges, missing
    rl_size = 0               # last seen runlog size (truncation detection)
    sg = _sg.Guard(STALL_STAGES) if STALL_GUARD else None    # 0.44.0 stall guard
    sg_tick = 0.0             # last measuring time
    max_warned = False        # the heads-up before MAX_SESSION went out
    ended_by_max = False      # the session ran into MAX_SESSION (maybe with an unanswered task)
    hung = None               # stage 3 reached: {"task_id","quiet_s","last_action","state","stage"} -> result + "hung" event
    sg_info = {"reached": 0, "healed": 0, "ended": [], "deferred": False}
    last_action = [""]        # short text of the agent's last tool action (for the nudge and the hang report)
    should_close = False
    limited_close = None   # (task_id, reset)
    processed_inbox = set()
    can_compact = adapter.compact_message() is not None
    # an adapter whose compaction is the plain "/compact" line understands "/compact <instruction>" too
    compact_with_text = can_compact and adapter.compact_message() == adapter.encode_user_message("/compact")
    held = []                 # (text, task id): waits until the compaction before the follow-up is done
    ck = {"fresh": True, "done": False, "since": 0.0, "before": 0}
    ctx_tokens = 0

    def handle_result(ev):
        nonlocal ctx_pct, last_activity, should_close, limited_close, controls_since_compact
        nonlocal ctx_window, sess_out, sess_in, sess_cost, sess_turns, restart_request, stream_retries
        nonlocal api_attempts, api_wait_until, api_tid, api_gave_up
        nonlocal bg_tid, bg_empty_since, bg_anchor, stuck
        sess_out += int(ev.get("out_tokens", 0) or 0)
        sess_in += int(ev.get("in_tokens", 0) or 0)
        sess_credits[0] += float(ev.get("ai_credits", 0) or 0)          # Copilot: AI credits the CLI reported per prompt
        sess_credits[1] += float(ev.get("premium_requests", 0) or 0)
        if ev.get("models"):
            write_plan({"models": ev["models"]})
        sess_cost = max(sess_cost, float(ev.get("cost", 0) or 0))
        sess_turns += 1
        if ev.get("window"):
            ctx_window = ev["window"]
        head = expected.popleft() if expected else ("task", None)
        # 🔁 API error (not a limit): wait, then continue in the same session; give up after the last delay.
        if (API_RETRY_DELAYS and ev.get("api_error") and not ev.get("limited")
                and head[0] == "task" and head[1] is not None):
            why = _api_reason(ev)
            n = len(API_RETRY_DELAYS)
            if api_attempts < n:
                expected.appendleft(head)
                api_attempts += 1
                api_wait_until = time.time() + API_RETRY_DELAYS[api_attempts - 1]
                api_tid = head[1]
                LIVE["api_error"] = {"attempt": api_attempts, "max": n, "next_attempt": int(api_wait_until),
                                     "gave_up": False, "reason": why}
                emit(head[1], "progress", "API error (%s) \u2014 retrying at %s (%d/%d)"
                     % (why, time.strftime("%H:%M", time.localtime(api_wait_until)), api_attempts, n))
                log("API error (%s) -> retry %d/%d" % (why, api_attempts, n))
            else:
                api_gave_up = True
                api_wait_until = 0.0
                LIVE["api_error"] = {"attempt": api_attempts, "max": n, "next_attempt": 0,
                                     "gave_up": True, "reason": why}
                emit(head[1], "failed", "API error, gave up after %d retries (%s)" % (api_attempts, why))
                log("API error (%s) -> gave up after %d retries" % (why, api_attempts))
                expected.clear()
                should_close = True
            last_activity = time.time()
            return
        # 🔴 Transient stream abort → keep the task open and resume (handled in the main loop).
        if (ev.get("transient") and head[0] == "task" and head[1] is not None
                and sid and stream_retries < STREAM_RETRY_MAX):
            expected.appendleft(head)
            restart_request = (head[1], ev.get("reason") or "API error")
            last_activity = time.time()
            return
        if ev.get("limited"):
            reset = int(ev.get("reset", 0) or 0)
            tid = head[1] if head[0] == "task" else None
            limited_close = (tid, reset)
            should_close = True
            return
        if head[0] == "control":
            log("compact done (ctx now %d%%)" % ctx_pct)
            last_activity = time.time()
            ck["done"] = True
            release_held("compact done")
            return
        tid = head[1]
        text = ev.get("text") or ""
        if ev.get("error") or not text:
            emit(tid, "failed", "The run ended without a reply. It will be retried automatically "
                                "in a moment — no need to send it again (Stop cancels it).")
        else:
            stream_retries = 0      # a real answer resets the stream-abort counter
            api_attempts = 0        # ... and the API-error counter
            api_wait_until = 0.0
            LIVE["api_error"] = None
            # A turn that ends with open work (real CLI state; fallback: the reply only waits) is not a finished task.
            open_n = len(LIVE["background"])
            if tid is not None and (open_n or waits_only(text)):
                n_cont = bg_continuations.get(tid, 0)
                desc = next((v["description"] for v in LIVE["background"].values() if v.get("description")), "")
                reason = "background" if open_n else "text"
                if n_cont < BG_MAX:
                    expected.appendleft(head)           # the task stays open
                    now_t = time.time()
                    bg_tid, bg_anchor = tid, now_t
                    bg_empty_since = 0.0 if open_n else now_t
                    LIVE["waiting"] = {"since": int(now_t), "continuations": n_cont, "reason": reason}
                    what = (("%d background task%s open%s" % (open_n, "" if open_n == 1 else "s",
                                                              (": " + desc) if desc else ""))
                            if open_n else "the reply only announces a wait")
                    emit(tid, "progress", "\u23f3 Waiting for a background run (%s). The task stays open; the "
                         "workshop continues it automatically.\n\n%s" % (what, text[:1500]))
                    log("turn ended with open work (%s, %d open) -> task %s stays open, continuations %d/%d"
                        % (reason, open_n, tid, n_cont, BG_MAX))
                    last_activity = now_t
                    return
                stuck = {"task_id": tid, "continuations": n_cont, "description": desc, "reason": reason}
                LIVE["waiting"] = None
                emit(tid, "reply", "%s: the agent still ended its turn with open work after %d automatic "
                     "continuations (%s). The task is probably not finished; a follow-up continues it. "
                     "Last reply:\n\n%s" % (STUCK_PREFIX, n_cont, desc or reason, text[:5000]))
                log("open work after %d continuations -> stuck" % n_cont)
                answered.add(tid)
                expected.clear()
                should_close = True
                return
            if READING_PROOF and tid == FIRST_TASK:
                valid, entries = reading_proof.check(text, READING_STEMS)
                n_r = reading_nudges.get(tid, 0)
                reading.update({"required": True, "entries": entries or [], "valid": valid, "nudges": n_r,
                                "missing": not valid})
                if not valid and n_r < READING_MAX_NUDGES:
                    # Not finished: one follow-up into the same session (the first answer stays in the history).
                    reading_nudges[tid] = n_r + 1
                    reading["nudges"] = n_r + 1
                    expected.appendleft(head)
                    emit(tid, "progress", "\U0001F4DA Reading proof missing: read first, then confirm. The workshop sent a "
                         "follow-up - the task stays open, nothing is aborted or done twice.")
                    log("reading proof: no valid READ line -> follow-up %d/%d for task %s" % (n_r + 1, READING_MAX_NUDGES, tid))
                    feed(reading_proof.nudge_text(READING_PATHS))
                    last_activity = time.time()
                    return
                if not valid:
                    log("reading proof: still no valid READ line after %d follow-up(s) (task %s) - the reply goes out anyway"
                        % (n_r, tid))
                    emit(tid, "progress", "\U0001F4DA Reading proof: still missing after %d follow-up(s). The reply goes out "
                         "anyway; nothing was aborted." % n_r)
                else:
                    emit(tid, "progress", "\U0001F4DA Reading proof: ok - read %s" % ", ".join(entries)[:400])
            LIVE["waiting"] = None
            answered.add(tid)
            emit(tid, "reply", text[:6000])
            plan_discard()      # a real reply: the next follow-up starts with its own plan
            LIVE["todo"] = None
        # One result = the agent processed everything fed so far. A mid-turn
        # follow-up folded into this turn → resolve the remaining expected tasks.
        while expected:
            k2, t2 = expected.popleft()
            if k2 == "task" and t2 is not None:
                emit(t2, "reply", "↳ Handled together with the previous answer (folded follow-up).")
        controls_since_compact = 0
        last_activity = time.time()

    def release_held(why):
        nonlocal last_activity
        for txt_h, tid_h in held:
            feed(txt_h)
            log("task %s fed after the compaction (%s)" % (tid_h, why))
        held.clear()
        ck["since"] = 0.0
        last_activity = time.time()

    while True:
        # 0) runlog truncated (a restart truncates the file)? Read from the start, otherwise the offset would
        # sit behind the new end of file and new lines would stay invisible.
        try:
            size = os.fstat(rlf.fileno()).st_size
            if size < rl_size:
                log("runlog truncated (%d -> %d bytes) - reading from the start" % (rl_size, size))
                rlf.seek(0)
            rl_size = size
        except (OSError, ValueError):
            pass
        # 1) new runlog lines → normalised events
        for line in rlf:
            last_output = time.time()   # any byte from the agent → it's alive (stall watchdog)
            _last_output[0] = last_output
            for ev in adapter.parse_line(line):
                kind = ev.get("kind")
                if kind == "session":
                    if not sid:
                        sid = ev["id"]; save_session_id(sid)
                    LIVE["sid"] = ev["id"]
                elif kind == "ctx":
                    if ev.get("window"):
                        ctx_window = ev["window"]
                    c = int(ev.get("tokens", 0) or 0)
                    if c:
                        ctx_pct = min(100, round(100 * c / ctx_window)) if ctx_window else 0
                        ctx_tokens = c
                        if ck["done"]:                      # first answer after a compaction = the new size
                            ck["done"] = False
                            ck["fresh"] = True
                            LIVE["compacted"] = {"ts": int(time.time()), "from_tokens": ck["before"], "to_tokens": c}
                        elif not ck["since"]:
                            ck["fresh"] = True
                elif kind == "plan":
                    write_plan(ev)
                elif kind == "limit":
                    head = expected.popleft() if expected else ("task", None)
                    limited_close = (head[1] if head[0] == "task" else None,
                                     int(ev.get("reset", 0) or 0))
                    should_close = True
                elif kind == "activity":
                    if sg is not None:
                        sg.output()
                    if ev.get("tool"):
                        last_action[0] = str(ev["tool"].get("name", ""))[:40]
                    if ev.get("tool"):
                        EVIDENCE.tool(ev["tool"].get("name", ""), ev["tool"].get("input") or {})
                    if LIVE["waiting"] and ev.get("top") and ev.get("act") in ("say", "think", "tool"):
                        LIVE["waiting"] = None   # the CLI woke the agent itself - it works again
                    if ev.get("act") == "plan" and ev.get("top") and isinstance(ev.get("plan"), dict):
                        LIVE["tasks"] = ev["plan"]
                        LIVE["todo"] = todo_with_stand(plan_summary(ev["plan"]))
                        plan_save()
                    emit_activity(ev.get("act", "say"), ev.get("text", ""))
                    last_activity = time.time()
                elif kind == "background":
                    background_update(ev)
                elif kind == "result":
                    if sg is not None:
                        sg.output()
                    handle_result(ev)

        # 2) inbox: follow-ups / compact / stop
        try:
            names = sorted(os.listdir(INBOX), key=lambda n: (len(n), n))
        except OSError:
            names = []
        for n in names:
            if not n.endswith(".json") or n in processed_inbox:
                continue
            p = os.path.join(INBOX, n)
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                processed_inbox.add(n)
                try: os.remove(p)
                except OSError: pass
                continue
            processed_inbox.add(n)
            try: os.remove(p)
            except OSError: pass
            kind = d.get("kind", "followup")
            if kind == "stop":
                log("STOP received — terminating agent")
                try: proc.terminate()
                except Exception: pass
                for k2, t2 in list(expected):
                    if k2 == "task" and t2 is not None:
                        emit(t2, "stopped", "⏹️ Task stopped.")
                expected.clear()
                stopped = True
                should_close = True
                break
            if kind == "compact":
                if can_compact:
                    feed("/compact")
                    expected.append(("control",))
                    controls_since_compact = 0
                    write_status(ctx_pct, 1, len(expected), compacting=True)
                    log("manual compact fed")
            else:  # followup
                tid = int(d.get("id"))
                txt = d.get("text") or ""
                emit(tid, "ack", "Follow-up received — the agent folds it into the running task.")
                if can_compact and (held or (not expected and compact_pause_needed(ctx_tokens, ctx_window, ck["fresh"]))):
                    if not held:
                        emit(tid, "progress", "Context is large (%dk tokens) - the agent compacts it briefly before it "
                             "handles the follow-up." % round(ctx_tokens / 1000))
                        feed("/compact " + COMPACT_INSTRUCTION if compact_with_text else "/compact")
                        expected.append(("control",))
                        ck.update(fresh=False, done=False, since=time.time(), before=ctx_tokens)
                        write_status(ctx_pct, 1, len(expected), compacting=True)
                    held.append((txt, tid))
                    expected.append(("task", tid))
                    last_activity = time.time()
                    log("follow-up task %d waits for the compaction (%d tokens)" % (tid, ctx_tokens))
                    continue
                feed(txt)
                expected.append(("task", tid))
                last_activity = time.time()
                log("follow-up task %d fed live" % tid)

        # 3) auto-compact (deterministic safety net)
        if can_compact and ctx_pct >= AUTO_PCT and not expected and controls_since_compact == 0:
            feed("/compact")
            expected.append(("control",))
            controls_since_compact = 1
            write_status(ctx_pct, 1, len(expected), compacting=True)
            log("AUTO-COMPACT at %d%%" % ctx_pct)

        # 3x) the compaction takes unusually long: do not hold follow-ups forever
        if held and ck["since"] and time.time() - ck["since"] > COMPACT_HOLD_S:
            try:
                expected.remove(("control",))
            except ValueError:
                pass
            ck.update(fresh=True, since=0.0)
            release_held("wait expired")

        write_status(ctx_pct, 1, len(expected))

        # 3a) 🔁 API-error wait is over -> "continue" into the same session (restart via resume if it died)
        if api_wait_until and time.time() >= api_wait_until:
            api_wait_until = 0.0
            if LIVE["api_error"]:
                LIVE["api_error"] = dict(LIVE["api_error"], next_attempt=0)
            emit(api_tid, "progress", "Retry %d/%d after the API error \u2014 the agent continues."
                 % (api_attempts, len(API_RETRY_DELAYS)))
            log("API error: retry %d/%d" % (api_attempts, len(API_RETRY_DELAYS)))
            if proc.poll() is None:
                feed(API_CONTINUE)
                now = time.time()
                last_activity = last_output = now
                _last_output[0] = now
            elif sid:
                restart_request = (api_tid, "API error")   # same path as a stream abort (resume)

        # 3c) waiting for background work: the CLI did not wake the agent (nothing open for BG_EMPTY_S) or the job
        # runs longer than BG_NUDGE_S -> continue in the same session, at most BG_MAX times per task.
        if LIVE["waiting"] and bg_tid in answered:
            LIVE["waiting"] = None      # a final reply exists already -> never continue a finished task
            bg_tid = None
        if LIVE["waiting"] and not should_close and bg_tid is not None:
            now = time.time()
            if LIVE["background"]:
                bg_empty_since = 0.0
            elif not bg_empty_since:
                bg_empty_since = now
            if ((bg_empty_since and now - bg_empty_since >= BG_EMPTY_S) or now - bg_anchor >= BG_NUDGE_S) \
                    and proc.poll() is None:
                n_cont = bg_continuations.get(bg_tid, 0) + 1
                bg_continuations[bg_tid] = n_cont
                why = ("background task finished, no new turn" if bg_empty_since
                       else "background task running for %d min" % ((now - bg_anchor) // 60))
                emit(bg_tid, "progress", "\U0001f501 Automatic continuation %d/%d (%s) \u2014 the agent checks "
                     "its background tasks and carries on." % (n_cont, BG_MAX, why))
                log("background: continuation %d/%d (%s)" % (n_cont, BG_MAX, why))
                LIVE["waiting"] = None
                bg_anchor, bg_empty_since = now, 0.0
                feed(BG_CONTINUE)
                last_activity = last_output = now
                _last_output[0] = now
                continue

        # 3d) 🩺 Stall guard (0.44.0): only while a turn is open (answer pending). Waiting for background work (3c) and API
        # pauses (3a) have their own rules - the clock does not run there.
        if sg is not None:
            now = time.time()
            tid_g = next((t2 for k2, t2 in expected if k2 == "task" and t2 is not None), FIRST_TASK)
            for g in sg.pick_up_healed():
                sg_info["healed"] += 1
                emit(tid_g, "progress", "\U0001FA7A Stall guard: activity again (%s%s) after %s of silence - healed after stage "
                     "%d/3, the agent keeps working." % (_sg.AXIS_TEXT.get(g["axis"], g["axis"]),
                                                       (": " + g["text"]) if g.get("text") else "",
                                                       _sg.minutes(g["quiet_s"]), g["stage"]))
                log("stall guard: healed after stage %d (%s)" % (g["stage"], g["axis"]))
            if not expected or LIVE["waiting"] or api_wait_until or should_close:
                sg.rest(now)
                LIVE["stall_guard"] = None
            elif now - sg_tick >= STALL_TICK:
                sg_tick = now
                stage = sg.tick(_sg.measure(proc.pid, THREAD_ID, sid or LIVE.get("sid") or RESUME_SID, WT,
                                            os.path.expanduser("~"), proc_dir=STALL_PROC, tmp=STALL_TMP,
                                            progress_dir=STALL_PROGRESS_DIR), now)
                quiet = sg.quiet_s(now)
                act = last_action[0] or "unknown"
                if stage == 1:
                    sg_info["reached"] = max(sg_info["reached"], 1)
                    emit(tid_g, "progress", "\U0001FA7A Stall guard stage 1/3: no activity on any axis for %s (%s; last action: "
                         "%s) - nudging the agent." % (_sg.minutes(quiet), _sg.quiet_text(), act))
                    log("stall guard stage 1: %ds quiet - nudged" % quiet)
                    feed(STALL_NUDGE % (_sg.minutes(quiet), act))
                elif stage == 2:
                    sg_info["reached"] = max(sg_info["reached"], 2)
                    pids, protected = _sg.endable(sg.measurement or {})
                    names = sorted({(sg.measurement or {}).get("procs", {}).get(x, {}).get("prog") or "?" for x in pids})
                    hit = _sg.end(pids) if pids else []
                    sg_info["ended"] = (sg_info["ended"] + names)[:12]
                    what = ("%d process%s: %s" % (len(hit), "" if len(hit) == 1 else "es", ", ".join(names[:5]))
                            if hit else "no running tool found")
                    if protected:
                        what += "; a release/gate step is left untouched"
                    emit(tid_g, "progress", "\U0001FA7A Stall guard stage 2/3: %s without activity - hung tool ended (%s); the agent "
                         "checks the state and continues." % (_sg.minutes(quiet), what))
                    log("stall guard stage 2: %ds quiet - ended %s" % (quiet, what))
                    feed(STALL_CONTINUE % (_sg.minutes(quiet), what))
                elif stage == 3:
                    _p, protected = _sg.endable(sg.measurement or {})
                    if protected:
                        # Never abort a release/gate step: stage 3 waits (the backstop stays the output watchdog)
                        sg.stage = 2
                        if not sg.deferred:
                            sg.deferred = True
                            sg_info["deferred"] = True
                            emit(tid_g, "progress", "\U0001FA7A Stall guard: %s quiet, but a release/gate step is running in the "
                                 "tool tree - stage 3 (re-queue) waits, nothing is aborted." % _sg.minutes(quiet))
                            log("stall guard stage 3 deferred (protected step)")
                    else:
                        sg_info["reached"] = 3
                        ids = [t2 for k2, t2 in expected if k2 == "task" and t2 is not None]
                        hung = {"task_id": tid_g, "quiet_s": int(quiet), "last_action": act, "stage": 3,
                                "also": [t2 for t2 in ids if t2 != tid_g], "session_id": sid or "",
                                "state": _sg.work_state(WT)}
                        emit(tid_g, "hung", "\U0001FA7A Stall guard stage 3/3: %s without activity (last action: %s) - run ended "
                             "cleanly; the task is re-queued at the front with context." % (_sg.minutes(quiet), act),
                             payload=hung)
                        log("stall guard stage 3: %ds quiet - reporting hung" % quiet)
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        break
                LIVE["stall_guard"] = _sg_view(sg, now)

        # 4) exit conditions
        # 🔴 Stream abort (API) → resume THE SAME session. Done here, not in the parser:
        # we swap both the process and the file handle we are reading from.
        if restart_request:
            tid, why = restart_request
            restart_request = None
            stream_retries += 1
            emit(tid, "progress",
                 "🔁 The stream to the agent dropped (%s) — resuming automatically "
                 "(%d/%d). Your task stays open." % (why, stream_retries, STREAM_RETRY_MAX))
            log("stream abort (%s) → resume %d/%d, session=%s"
                % (why, stream_retries, STREAM_RETRY_MAX, sid))
            try:
                proc.terminate(); proc.wait(timeout=15)
            except Exception:
                try: proc.kill()
                except Exception: pass
            try: rlf.close()
            except Exception: pass
            time.sleep(min(30, 5 * stream_retries))   # let the hiccup settle
            proc = start_agent(resume_id=sid)
            rlf = open_runlog()
            rl_size = 0
            # --resume reloads the history; a short nudge continues the interrupted turn.
            # Do NOT re-send the order — it is already in the transcript.
            feed("The stream dropped because of an API error. Continue exactly where you "
                 "left off — do not start over and do not repeat steps you already "
                 "completed. Check the current state briefly, then finish the task. " + PLAN_HINT)
            now = time.time()
            last_activity = last_output = now
            _last_output[0] = now
            continue

        if should_close:
            break
        if api_wait_until:
            time.sleep(0.4)   # waiting for the next attempt: no stall watchdog, no idle close, process may be gone
            continue
        if proc.poll() is not None:
            log("agent process ended (rc=%s) — closing session" % proc.returncode)
            break
        now = time.time()
        # Stall watchdog: tasks are pending but the agent has gone silent for too long → it's
        # hung (API-retry dead end / dead socket). Terminate it; the pending tasks are re-queued
        # in teardown (auto-retry up to MAX_RETRIES). Keeps a hung agent from blocking the project.
        # 🩺 0.44.0: with the stall guard on, the plain output-silence watchdog is only a backstop (and never ends a run the
        # guard sees activity on - CPU of a tool, a growing log, gate progress, git).
        stall_limit = STALL_TIMEOUT
        if sg is not None:
            stall_limit = max(stall_limit, STALL_BACKSTOP)
            if sg.quiet_s(now) < stall_limit:
                stall_limit = max(stall_limit, now - last_output + 1)
        if expected and now - last_output > stall_limit and not LIVE["waiting"]:   # waiting is handled by 3c
            log("stall watchdog: no output for %ds with %d task(s) pending — agent hung, terminating + re-queueing"
                % (int(now - last_output), len(expected)))
            try:
                proc.terminate()
            except Exception:
                pass
            break
        idle = not expected
        if idle and now - last_activity > IDLE_TIMEOUT:
            log("idle timeout — closing session"); break
        if (MAX_WARN_S > 0 and not max_warned and expected and now - start > MAX_SESSION - min(MAX_WARN_S, MAX_SESSION // 2)):
            max_warned = True
            feed(MAX_WARN_TEXT % max(1, MAX_WARN_S // 60))
            log("max session in %ds — heads-up sent" % int(MAX_SESSION - (now - start)))
        if now - start > MAX_SESSION:
            ended_by_max = True
            log("max session reached — closing"); break
        time.sleep(0.4)

    # ---------------------------------------------------------------- teardown
    result = {"session_id": sid, "limited": None, "reset": 0, "requeue": [], "ok": True,
              "api_gave_up": api_gave_up, "api_error": LIVE["api_error"],
              "stuck": stuck, "continuations": sum(bg_continuations.values()),
              "stall_guard": (dict(sg_info, hung=hung) if sg is not None else None),   # 0.44.0
              "reading": (dict(reading) if reading else {"required": True, "entries": [], "valid": False,
                                                         "nudges": 0, "missing": True}) if READING_PROOF else None}
    if api_gave_up:
        result["ok"] = False

    if limited_close is not None:
        tid, reset = limited_close
        now = int(time.time())
        # Only show a concrete resume time when the provider gave a REAL reset time.
        # Agents here run on the project's own credential (usually an API key), which has
        # no plan "session reset" — so if the event carries none, we retry after LIMIT_WAIT
        # but must NOT invent a clock time (that reads as a bogus value). Word it honestly.
        real = bool(reset and reset > now)
        if not real:
            reset = now + LIMIT_WAIT   # internal retry cadence only — never shown as a time
        write_limit(reset, now, real)
        if real:
            msg = ("⏸️ Usage limit reached — the agent resumes automatically at %s."
                   % time.strftime("%H:%M", time.localtime(reset)))
        else:
            msg = "⏸️ Usage limit reached — the agent resumes automatically once the limit resets."
        if tid is not None:
            emit(tid, "limited", msg, {"reset": reset, "reset_known": real})
            result["requeue"].append(tid)
        result["limited"] = reset
        result["reset"] = reset

    # 🩺 0.44.0: stage 3 -> the engine re-queues the task at the front (same task id). No "failed" event, otherwise the
    # self-healing retry would queue it a second time. Folded follow-ups run with the re-queued task.
    if hung is not None and not stopped:
        for kind, tid in list(expected):
            if kind == "task" and tid is not None and tid != hung["task_id"]:
                emit(tid, "reply", "↳ Continues with the re-queued task (stall guard).")
        expected.clear()
    for kind, tid in expected:
        if kind == "task" and tid is not None and tid not in result["requeue"]:
            if ended_by_max and not stopped:
                # Real work cut off by the maximum duration: say so (not a plain failure) and re-queue the task.
                emit(tid, "failed", "🔚 Session reached its maximum duration (%d min) without an answer — the task is "
                                    "queued again and continues in the same session." % (MAX_SESSION // 60))
                result["no_answer"] = {"reason": "max_session", "after_s": int(time.time() - start),
                                       "warned": max_warned}
            else:
                emit(tid, "failed", "Session ended before answering — the task will be retried.")
            result["requeue"].append(tid)

    try:
        if proc.stdin:
            proc.stdin.close()   # EOF → CLI ends the session cleanly
    except OSError:
        pass
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.send_signal(signal.SIGTERM)
        try: proc.wait(timeout=10)
        except subprocess.TimeoutExpired: proc.kill()
    emit_activity("say", EVIDENCE.line())      # once, at session end
    result["evidence"] = EVIDENCE.as_dict()
    write_status(ctx_pct, 0, 0)

    if sess_out or sess_in or sess_cost or sess_credits[0]:
        usage = {"slug": SLUG, "thread_id": THREAD_ID, "provider": PROVIDER,
                 "model": MODEL, "output_tokens": sess_out, "input_tokens": sess_in,
                 "account": os.environ.get("WK_ACCOUNT", ""),
                 "cost_usd": round(sess_cost, 4), "turns": sess_turns,
                 "at": int(time.time()), "stopped": stopped}
        if sess_credits[0] or sess_credits[1]:
            usage.update(ai_credits=round(sess_credits[0], 4), premium_requests=round(sess_credits[1], 4))
        _atomic_write(os.path.join(USAGE_DIR, "%s-%d-%d.json" % (SLUG, THREAD_ID, int(time.time()))),
                      json.dumps(usage, ensure_ascii=False))
    print(json.dumps(result, ensure_ascii=False))
    log("session ended")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # never die silently
        log("FATAL: %r" % e)
        try:
            print(json.dumps({"ok": False, "error": str(e), "requeue": [int(os.environ.get("WK_FIRST_TASK", 0))]}))
        except Exception:
            pass
        sys.exit(1)
