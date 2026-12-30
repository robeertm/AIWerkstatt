"""Engine — projects, threads, tasks and the task/event pipeline.

The web control plane owns SQLite. To dispatch work it drops a descriptor file in
``/data/task-queue`` which the orchestrator picks up; the agent-runner streams
typed events into the shared ``events`` volume which ``ingest_once`` folds back
into SQLite. This file-drop-box decoupling keeps the web process and the
ephemeral run containers loosely coupled.
"""
import calendar
import json
import os
import re
import time

import config
import db
import store
import providers
import automode   # 🤖 auto mode: pick model + intensity per task
from firm import switches as _firm_switches, wash as _firm_wash

TASK_QUEUE = os.path.join(config.DATA, "task-queue")
EVENTS_DIR = os.environ.get("AIWERKSTATT_EVENTS_DIR", "/events")
# 📚 Shared project vault (per-project knowledge base). Web mounts it read-only-ish to seed
# and to serve its contents to the UI; agents mount it read/write in their run containers.
VAULT_DIR = os.environ.get("AIWERKSTATT_VAULT_DIR", "/vault")
INGESTED_DIR = os.path.join(EVENTS_DIR, ".ingested")
USAGE_DIR = os.path.join(EVENTS_DIR, "usage")
LIMIT_FILE = os.path.join(EVENTS_DIR, "limit.json")

# Agent-authored event types that count as "new for the user" (an actual answer
# or state change), so pure acks/user turns don't light up the unread badge.
_UNREAD_TYPES = ("reply", "failed", "stopped", "limited")

PALETTE = ["#f472b6", "#fb7185", "#f59e0b", "#facc15", "#34d399",
           "#22d3ee", "#60a5fa", "#a78bfa", "#f97316", "#2dd4bf"]

# Given to the agent as the first thing it reads: what environment it is in and
# the one hard rule for the live preview to work (serve on 0.0.0.0:8080).
PREAMBLE = (
    "You are an AI coding agent working inside AIWerkstatt. Your working directory "
    "is a fresh project workspace. Build what the user asks as a small self-contained "
    "web app.\n\n"
    "IMPORTANT for the live preview to work:\n"
    "- Put the app in this directory.\n"
    "- It MUST be viewable on http://0.0.0.0:8080 . The simplest way: create an "
    "`index.html` (and any css/js) here — AIWerkstatt serves this folder statically "
    "on port 8080 automatically. For a dynamic app, add a `Dockerfile` that builds "
    "and runs it listening on 0.0.0.0:8080.\n"
    "- Keep it simple, working and self-contained. Explain briefly what you built.\n\n"
    "The user's request:\n"
)


# Given instead of PREAMBLE when the project was imported (project_import.py): an existing project, not a blank one.
IMPORT_PREAMBLE = (
    "You are an AI coding agent working inside AIWerkstatt. Your working directory holds an EXISTING project that "
    "was imported as a working copy (a Git branch `aiwerkstatt` when it is a Git working tree). Do not rebuild it "
    "from scratch: read the README and the code first, keep its structure and conventions, change only what the "
    "request needs and run its existing tests when there are any. The original outside AIWerkstatt is not touched.\n"
    "If the project has a web page, it should be viewable on http://0.0.0.0:8080 (a `Dockerfile` that listens there, "
    "or an `index.html` in this folder).\n\n"
    "The user's request:\n"
)


def preamble_for(project_id):
    """The first-message preamble of a project: the existing-project one for an import, else the blank-project one."""
    if str(project_id).startswith("_"):
        return ""
    if db.query_one("SELECT 1 FROM project_imports WHERE project_id=?", (project_id,)):
        return IMPORT_PREAMBLE
    return PREAMBLE


def _slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s[:24] or "project"


def _used_ports():
    return {r["port"] for r in db.query_all("SELECT port FROM projects WHERE port IS NOT NULL")}


def _free_port():
    lo, hi = config.PORT_RANGE
    used = _used_ports()
    for p in range(lo, hi + 1):
        if p not in used:
            return p
    raise RuntimeError("No free ports left in the configured range.")


# ---------- projects ----------

def create_project(name, emoji, descr, created_by, provider=None, model=None, effort=""):
    base = _slug(name)
    existing = {r["id"] for r in db.query_all("SELECT id FROM projects")}
    pid, i = base, 2
    while pid in existing:
        pid, i = "%s-%d" % (base, i), i + 1
    provider = provider or "claude"
    spec = providers.get_spec(provider)
    model = model or (spec.default_model if spec else "")
    accent = PALETTE[abs(hash(pid)) % len(PALETTE)]
    db.execute(
        "INSERT INTO projects(id,name,emoji,descr,accent,provider,model,effort,port,live_ready,created_at,created_by)"
        " VALUES(?,?,?,?,?,?,?,?,?,0,?,?)",
        (pid, name.strip(), (emoji or "✨").strip(), (descr or "").strip(), accent,
         provider, model, effort or "", _free_port(), store.now(), created_by))
    return get_project(pid)


def list_projects(include_system=False):
    """Projects for the gallery. System projects (an id starting with "_", e.g. the Chief's ``_chief``; a user slug
    never starts with "_") are hidden unless ``include_system``."""
    rows = [dict(r) for r in db.query_all("SELECT * FROM projects ORDER BY created_at DESC")]
    return rows if include_system else [r for r in rows if not str(r["id"]).startswith("_")]


def get_project(pid):
    r = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    return dict(r) if r else None


def set_reading_proof(pid, value):
    """Reading proof of a project: 'on', 'off' or '' (follow the environment)."""
    v = (value or "").strip().lower()
    if v in ("default", "env"):
        v = ""
    if v not in ("", "on", "off"):
        raise ValueError("Reading proof must be on, off or default.")
    if not get_project(pid):
        raise ValueError("No such project.")
    db.execute("UPDATE projects SET reading_proof=? WHERE id=?", (v, pid))
    return get_project(pid)


def set_project_settings(pid, provider=None, model=None, effort=None):
    p = get_project(pid)
    if not p:
        raise ValueError("No such project.")
    provider = provider or p["provider"]
    spec = providers.get_spec(provider)
    if model is None:
        model = p["model"] if provider == p["provider"] else (spec.default_model if spec else "")
    if effort is None:
        effort = p["effort"]
    db.execute("UPDATE projects SET provider=?, model=?, effort=? WHERE id=?",
               (provider, model, effort or "", pid))
    return get_project(pid)


def delete_project(pid):
    """Delete all of a project's DB state and return its thread ids so the caller can purge
    the matching runtime artifacts (workspace, Claude store, event files, deployed image)."""
    tids = [r["id"] for r in db.query_all("SELECT id FROM threads WHERE project_id=?", (pid,))]
    for tid in tids:
        db.execute("DELETE FROM events WHERE thread_id=?", (tid,))
        db.execute("DELETE FROM tasks WHERE thread_id=?", (tid,))
        db.execute("DELETE FROM thread_seen WHERE thread_id=?", (tid,))
    db.execute("DELETE FROM threads WHERE project_id=?", (pid,))
    db.execute("DELETE FROM pubmeta WHERE project_id=?", (pid,))
    db.execute("DELETE FROM project_imports WHERE project_id=?", (pid,))
    store.delete_secret("import:token:%s" % pid)      # the token an import kept (encrypted) for later fetches
    db.execute("DELETE FROM projects WHERE id=?", (pid,))
    return tids


def mark_live_ready(pid):
    db.execute("UPDATE projects SET live_ready=1 WHERE id=?", (pid,))


# ---------- threads / tasks / events ----------

def _washing():
    """Secret washing of text people read (company part, area ``secrets``); off = the text stays as it is."""
    return _firm_switches.enabled("secrets")


def _wash_text(text, where):
    """Chat and timeline text without credentials; commit hashes and other long hex strings stay."""
    if not _washing() or not isinstance(text, str):
        return text
    out, found = _firm_wash.redact(text, strict=False)
    _firm_wash.note(where, found)
    return out


def _tell_chief(fn, project, *args, **kw):
    """Tell the Chief (company entry C4, docs/chief-events.md): nothing while the company part or the Chief area is
    off, nothing for system projects (the Chief's own project never wakes itself), never an error into the task flow."""
    try:
        if str(project or "").startswith("_"):
            return
        from firm import chief_events as _ce
        getattr(_ce, fn)(project, *args, **kw)
    except Exception:   # noqa: BLE001 - a report must never stop the engine
        pass


def _chief_question(text):
    """The question a slot asked the Chief at the end of its reply, "" when there is none (never raises)."""
    try:
        from firm import chief as _chief
        return _chief.question_in(text)
    except Exception:   # noqa: BLE001
        return ""


def thread_asks_chief(thread_id):
    """True when the newest reply of a task ends with a question to the Chief and nothing was added after it."""
    try:
        r = db.query_one("SELECT type, text FROM events WHERE thread_id=? AND type IN ('reply','user','comment') "
                         "ORDER BY id DESC LIMIT 1", (thread_id,))
    except Exception:   # noqa: BLE001
        return False
    return bool(r and r["type"] == "reply" and _chief_question(r["text"]))


def _add_event(thread_id, task_id, etype, text, author):
    text = _wash_text(text, "chat")
    db.execute("INSERT INTO events(thread_id,task_id,type,text,author,created_at) VALUES(?,?,?,?,?,?)",
               (thread_id, task_id, etype, text, author, store.now()))


def _clean_override(provider, model=None, effort=None):
    """Validate a requester-chosen model/effort against the provider's lists.
    Invalid, empty or "auto" -> None (= previous behaviour). Never raises."""
    spec = providers.get_spec(provider)
    m = model.strip() if isinstance(model, str) else ""
    e = effort.strip() if isinstance(effort, str) else ""
    ok_m = {x.id for x in spec.models if x.id != automode.AUTO_MODEL} if spec else set()
    ok_e = set(spec.efforts) if spec else set()
    return (m if m in ok_m else None), (e if e in ok_e else None)


def _resolve_model(project, kind, text, log=True, req_model=None, req_effort=None):
    """Resolve the project's model/effort for one dispatch. On 🤖 Auto, pick a concrete
    model+intensity per task (automode), store the decision for the live view, and log the
    choice for the usage overview. The runner never sees "auto" — only a real model."""
    provider = project["provider"]
    model = project["model"]
    effort = project["effort"]
    extra = {}
    req_m, req_e = _clean_override(provider, req_model, req_effort)
    if req_m and req_e:
        model, effort = req_m, req_e
    elif model == automode.AUTO_MODEL and not req_m:
        if kind in ("new", "followup"):
            dec = automode.decide(provider=provider, prompt=text or "", kind=kind)
            model, effort = dec["model"], dec["effort"]
            store.set_auto_decision(project["id"], dec)
            if log:
                store.log_model_usage(project["id"], provider, model, effort, True, dec.get("reason", ""))
            extra = {"auto": True, "auto_reason": dec.get("reason", ""), "auto_plan": dec.get("plan")}
        else:
            last = store.get_auto_decision(project["id"])
            spec = providers.get_spec(provider)
            model = last.get("model") or (spec.default_model if spec else "")
            effort = last.get("effort") or ""
    elif log and kind in ("new", "followup") and not (req_m or req_e):
        store.log_model_usage(project["id"], provider, model, effort, False, "")
    if model == automode.AUTO_MODEL:           # only the effort was pinned on an auto project
        spec = providers.get_spec(provider)
        model = spec.default_model if spec else ""
    if (req_m or req_e) and kind in ("new", "followup"):
        if req_m:
            model = req_m
        if req_e:
            effort = req_e
        reason = "chosen by the requester: %s / %s" % (model, effort or "default")
        extra = {"requested": True, "auto_reason": reason}
        if log:
            store.log_model_usage(project["id"], provider, model, effort, False, reason)
    return provider, model, effort, extra


def _drop_descriptor(task_id, project, thread_id, kind, text, session_id="", log=True,
                     req_model=None, req_effort=None, urgent=False):
    os.makedirs(TASK_QUEUE, exist_ok=True)
    provider, model, effort, extra = _resolve_model(project, kind, text, log=log,
                                                    req_model=req_model, req_effort=req_effort)
    d = {"id": task_id, "slug": project["id"], "thread_id": thread_id, "repo": "",
         "kind": kind, "text": text, "provider": provider,
         "model": model, "effort": effort, "session_id": session_id or "", **extra}
    if req_model and req_model == model:
        d["asked"] = True          # picked by the requester (providers.start_model)
    spec = providers.get_spec(provider)
    if log and spec:        # a request (not a retry): remember the catalogue it was made under
        db.execute("UPDATE tasks SET catalog=? WHERE id=?", (spec.default_model, task_id))
    row = db.query_one("SELECT catalog FROM tasks WHERE id=?", (task_id,))
    d["catalog"] = (row["catalog"] if row else "") or ""
    if urgent:
        d["urgent"] = True          # queue_priority reads it (a rework from the review starts before normal work)
    p = os.path.join(TASK_QUEUE, "%d.json" % task_id)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, p)


COORDINATOR = "coordinator"


def create_thread(project, title, body, author, model=None, effort=None, origin=None,
                  profile=None, urgent=False):
    """``model``/``effort`` (optional) override project settings and Auto mode for this task.
    ``origin`` ("api:<service>", set by the caller from the token only) records which service
    token created the task. With any ``profile`` other than "coordinator" it is a restricted
    task: it starts in review state ``running`` and never deploys by itself. A coordinator
    task carries the origin but runs like a task from a signed-in user (no review). ``urgent`` puts the new task
    before normal orders in the queue (a task from the issue watch)."""
    req_m, req_e = _clean_override(project["provider"], model, effort)
    title, body = _wash_text(title, "chat"), _wash_text(body, "chat")   # also what the agent is handed
    restricted = bool(origin) and profile != COORDINATOR
    cur = db.execute("INSERT INTO threads(project_id,title,state,created_at,origin,review,"
                     "origin_profile) VALUES(?,?, 'open', ?, ?, ?, ?)",
                     (project["id"], title.strip(), store.now(), origin or None,
                      json.dumps({"state": "running"}) if restricted else None,
                      (COORDINATOR if not restricted else "restricted") if origin else None))
    thread_id = cur.lastrowid
    cur = db.execute("INSERT INTO tasks(thread_id,kind,status,created_at,req_model,req_effort,"
                     "origin) VALUES(?, 'new','queued', ?, ?, ?, ?)",
                     (thread_id, store.now(), req_m, req_e, origin or None))
    task_id = cur.lastrowid
    _add_event(thread_id, task_id, "user", body.strip(), author)
    # a system project (the Chief, id "_chief") brings its own first message; the web-app preamble is for builders
    preamble = preamble_for(project["id"])
    _drop_descriptor(task_id, project, thread_id, "new", preamble + body.strip(),
                     req_model=req_m, req_effort=req_e, urgent=urgent)
    return {"thread_id": thread_id}


def create_comment(project, thread_id, text, author, model=None, effort=None, origin=None, urgent=False):
    """A follow-up. ``origin`` ("api:<service>", from the token only) is recorded on the task;
    whether the thread is restricted depends on the thread, never on who follows up. It resumes the
    thread's parked session (``session_id``). ``urgent`` puts it before normal orders in the queue
    (rework from the review). Returns the task id."""
    req_m, req_e = _clean_override(project["provider"], model, effort)
    text = _wash_text(text, "chat")
    th = db.query_one("SELECT * FROM threads WHERE id=?", (thread_id,))
    if not th:
        raise ValueError("No such thread.")
    if _restricted_row(th):
        set_review(thread_id, "running")   # a follow-up on a restricted task stays restricted
    cur = db.execute("INSERT INTO tasks(thread_id,kind,status,created_at,req_model,req_effort,"
                     "origin) VALUES(?, 'followup','queued', ?, ?, ?, ?)",
                     (thread_id, store.now(), req_m, req_e, origin or None))
    task_id = cur.lastrowid
    _add_event(thread_id, task_id, "user", text.strip(), author)
    _drop_descriptor(task_id, project, thread_id, "followup", text.strip(), th["session_id"] or "",
                     req_model=req_m, req_effort=req_e, urgent=urgent)
    return task_id


def add_review_event(thread_id, text):
    """A line of the build/review flow in a task's timeline (type ``review``)."""
    _add_event(thread_id, None, "review", text, "Review")


def thread_task_text(thread_id):
    """The task of a thread: its first user message (what a reviewer judges the change against)."""
    row = db.query_one("SELECT text FROM events WHERE thread_id=? AND type='user' ORDER BY id LIMIT 1", (thread_id,))
    return (row["text"] if row else "") or ""


def thread_is_open(thread_id):
    """True while the thread still has work that could run (queued, running, retrying, waiting,
    or failed without a final error). A finished or stopped task is not open."""
    return bool(db.query_one("SELECT 1 FROM tasks WHERE thread_id=? AND " + _STOPPABLE,
                             (thread_id,)))


def enqueue_compact(project, thread_id):
    _drop_descriptor(int(time.time()), project, thread_id, "compact", "")


# Tasks the self-healer would still pick up (``failed`` without ``error`` = not given up yet).
_STOPPABLE = ("(status IN ('queued','running','retrying','waiting') "
              "OR (status='failed' AND error IS NULL))")


def enqueue_stop(project, thread_id, note=None):
    # Cancel every task of the thread that could still run — including one that is waiting for
    # its next automatic retry, otherwise a stopped task would be re-queued by the self-healer.
    # A descriptor that was not claimed yet is removed; the live agent (if any) gets a stop signal.
    ids = [r["id"] for r in db.query_all(
        "SELECT id FROM tasks WHERE thread_id=? AND " + _STOPPABLE, (thread_id,))]
    db.execute("UPDATE tasks SET status='cancelled', finished_at=COALESCE(finished_at, ?) "
               "WHERE thread_id=? AND " + _STOPPABLE, (store.now(), thread_id))
    for tid in ids:
        try:
            os.remove(os.path.join(TASK_QUEUE, "%d.json" % tid))
        except OSError:
            pass
    _add_event(thread_id, None, "stopped", note or "⏹️ Stop requested.", "System")
    review_settle(thread_id)
    _drop_descriptor(int(time.time()), project, thread_id, "stop", "")


# ---------- review gate (restricted tasks, see review.py) ----------

HOLD_STATES = ("running", "pending")
_ACTIVE_TASK = ("queued", "running", "retrying", "waiting")


def _restricted_row(th):
    """A thread with an origin is restricted unless its profile is explicitly "coordinator"
    (fail closed: a missing or unknown profile counts as restricted)."""
    return bool(th and th["origin"]) and th["origin_profile"] != COORDINATOR


def get_review(thread_id):
    """The review object of a restricted thread, or None for an ordinary (or coordinator)
    one. An unreadable state counts as ``running`` (held), never as decided."""
    th = db.query_one("SELECT origin, origin_profile, review FROM threads WHERE id=?", (thread_id,))
    if not _restricted_row(th):
        return None
    try:
        rv = json.loads(th["review"] or "{}")
    except ValueError:
        rv = {}
    if not isinstance(rv, dict):
        rv = {}
    return {"state": rv.get("state") or "running", "origin": th["origin"],
            "decided_by": rv.get("decided_by"), "decided_at": rv.get("decided_at")}


def set_review(thread_id, state, decided_by=None):
    rv = {"state": state}
    if decided_by:
        rv.update(decided_by=decided_by, decided_at=store.now())
    db.execute("UPDATE threads SET review=? WHERE id=? AND origin IS NOT NULL AND origin<>''"
               " AND COALESCE(origin_profile,'')<>?", (json.dumps(rv), thread_id, COORDINATOR))


def review_settle(thread_id):
    """A restricted thread whose work has ended (reply or stop) waits for review."""
    rv = get_review(thread_id)
    if not rv or rv["state"] != "running":
        return
    ph = ",".join("?" * len(_ACTIVE_TASK))
    busy = db.query_one("SELECT COUNT(*) c FROM tasks WHERE thread_id=? AND status IN (%s)" % ph,
                        (thread_id, *_ACTIVE_TASK))
    if not busy or not busy["c"]:
        set_review(thread_id, "pending")


def project_held(project_id):
    """True while any restricted task of the project is running or awaiting review: the
    workspace then holds unreviewed changes, so nothing of it may go live or be published."""
    for th in db.query_all("SELECT id FROM threads WHERE project_id=? AND origin IS NOT NULL "
                           "AND origin<>'' AND COALESCE(origin_profile,'')<>?",
                           (project_id, COORDINATOR)):
        rv = get_review(th["id"])
        if rv and rv["state"] in HOLD_STATES:
            return True
    return False


# ---------- session state (from the shared events volume) ----------

def thread_session(thread_id):
    p = os.path.join(EVENTS_DIR, "status-%d.json" % thread_id)
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not d.get("alive"):
        return None
    return {"alive": True, "ctx_pct": int(d.get("ctx_pct", 0)),
            "pending": int(d.get("pending", 0)), "compacting": bool(d.get("compacting"))}


def _live_meta(thread_id):
    """(model, effort) this thread's run uses — from the runner's status file, for the live
    "what the agent is doing" label. Read regardless of `alive` so the chip stays while
    scrolling a just-finished run. ('', '') when unknown."""
    p = os.path.join(EVENTS_DIR, "status-%d.json" % thread_id)
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return "", ""
    return (d.get("model") or ""), (d.get("effort") or "")


# ---------- usage (aggregated from the runners' usage files) ----------

def usage_summary():
    """Fold the per-run usage files the runners drop in the events volume into a
    small summary: totals, a per-provider breakdown, and today's figures."""
    total_tokens = total_cost = runs = 0
    today_tokens = today_cost = today_runs = 0.0
    by_provider = {}
    day_start = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    try:
        names = os.listdir(USAGE_DIR)
    except OSError:
        names = []
    for n in names:
        if not n.endswith(".json"):
            continue
        try:
            with open(os.path.join(USAGE_DIR, n), "r", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        tok = int(d.get("output_tokens", 0) or 0)
        cost = float(d.get("cost_usd", 0) or 0)
        prov = d.get("provider", "?")
        total_tokens += tok
        total_cost += cost
        runs += 1
        p = by_provider.setdefault(prov, {"provider": prov, "tokens": 0, "cost": 0.0, "runs": 0})
        p["tokens"] += tok
        p["cost"] += cost
        p["runs"] += 1
        if int(d.get("at", 0) or 0) >= day_start:
            today_tokens += tok
            today_cost += cost
            today_runs += 1
    for p in by_provider.values():
        p["cost"] = round(p["cost"], 4)
    return {
        "total": {"tokens": total_tokens, "cost": round(total_cost, 4), "runs": runs},
        "today": {"tokens": int(today_tokens), "cost": round(today_cost, 4), "runs": int(today_runs)},
        "by_provider": sorted(by_provider.values(), key=lambda x: -x["tokens"]),
    }


def vault_read(project_id):
    """Read the project's vault files (markdown/text/json) for the UI. The agents write
    these across runs; here the web side just surfaces them read-only."""
    d = os.path.join(VAULT_DIR, project_id)
    files = []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return {"available": False, "files": []}
    for n in names:
        fp = os.path.join(d, n)
        if not os.path.isfile(fp) or not n.lower().endswith((".md", ".txt", ".json")):
            continue
        try:
            with open(fp, "r", encoding="utf-8", errors="replace") as f:
                content = f.read(200_000)
            files.append({"name": n, "content": _wash_text(content, "knowledge"), "size": os.path.getsize(fp)})
        except OSError:
            continue
    return {"available": True, "files": files}


# ---------- rate-limit status (written by a runner when it hits a limit) ----------

def limit_status():
    try:
        with open(LIMIT_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {"active": False}
    until = int(d.get("until", 0) or 0)
    now = int(time.time())
    if until <= now:
        return {"active": False}
    # Only expose a resume clock time when it's a REAL provider reset — otherwise the pause
    # is just our internal retry cadence and a shown time would be a made-up value.
    known = bool(d.get("known"))
    out = {"active": True, "until": until, "reset_known": known}
    if known:
        out["resumes_at"] = time.strftime("%H:%M", time.localtime(until))
    return out


# ---------- live agent feed (watch what the agent is doing, step by step) ----------

def read_live(thread_id, offset=0):
    """Incremental read of the shared live-activity file a runner appends to.
    Returns new entries since `offset` (a byte position), the next offset, and
    whether the session is still alive."""
    path = os.path.join(EVENTS_DIR, "live-%d.jsonl" % thread_id)
    live = bool(thread_session(thread_id))
    try:
        size = os.path.getsize(path)
    except OSError:
        return {"entries": [], "offset": 0, "live": live}
    start = max(0, int(offset or 0))
    if start > size:      # file rotated/shrank → restart from the top
        start = 0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            f.seek(start)
            raw = f.read()
    except OSError:
        return {"entries": [], "offset": start, "live": live}
    cut = raw.rfind("\n")   # only parse up to the last COMPLETE line
    if cut < 0:
        return {"entries": [], "offset": start, "live": live}
    usable = raw[:cut + 1]
    new_offset = start + len(usable.encode("utf-8"))
    entries = []
    for line in usable.split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    if _washing():      # what the agents wrote into the run file never reaches the screen with a credential in it
        entries = [_firm_wash.clean_data(e, where=None) if isinstance(e, (dict, list)) else e for e in entries]
    # High cap — the detail/full-text view wants to scroll far back through a run.
    if len(entries) > 1500:
        entries = entries[-1500:]
    # Full-text budget, handed out from the NEWEST entries backwards: the most recent
    # keep their every-last-bit detail; the oldest fall back to compact on overflow.
    # Guards a fresh full-history load of a long run (mobile) against a huge payload.
    spent = 0
    for e in reversed(entries):
        f = e.get("full") if isinstance(e, dict) else None
        if not f:
            continue
        if spent + len(f) > 3_000_000:
            del e["full"]
        else:
            spent += len(f)
    model, effort = _live_meta(thread_id)
    out = {"entries": entries, "offset": new_offset, "live": live,
           "model": model, "effort": effort}
    out.update(live_vitals(thread_id))
    out.update(task_timing(thread_id, out.get("command_since")))
    # 🤖 Auto: if this thread's project runs on auto, add the chosen model/intensity
    # (the status file's effort isn't populated) plus the reason + plan for the UI.
    th = db.query_one("SELECT project_id FROM threads WHERE id=?", (thread_id,))
    if th:
        proj = get_project(th["project_id"])
        if proj and proj["model"] == automode.AUTO_MODEL:
            dec = store.get_auto_decision(proj["id"])
            if not out["model"]:
                out["model"] = dec.get("model", "")
            out["effort"] = dec.get("effort", "") or out["effort"]
            out["auto"] = True
            out["auto_reason"] = dec.get("reason", "")
            out["auto_plan"] = dec.get("plan")
    return out


# ---------- vital signs: "is the agent alive?" (0.16.0) ----------
# Derived from the live feed, not from the task status. Activity = any feed line or any byte
# the runner saw from the agent (status file `last_output`, which also covers silent thinking).
# Thresholds (seconds): a model turn rarely takes longer than 1-2 min, so 90 s without a line is
# "quiet" (normal, waiting for the model). 10 min with no output and no open command is unusual
# (yellow), 30 min practically certain to be stuck (red). An open command (say a 7-minute test
# run) is never suspicious by itself: it shows "command running since …" and gets no warning.
THINKING_S = 90
QUIET_YELLOW_S = 10 * 60
QUIET_RED_S = 30 * 60
LIVE_TAIL_BYTES = 512 * 1024
_SUBAGENT_PREFIXES = ("Agent:", "Task:")


def vitals_from(entries, last_output=0, now=None):
    """Pure core. `entries` = feed entries (dicts with act/text/at), oldest first.
    Returns {} when there is nothing to judge, else last_activity (epoch s), quiet_s, state
    (command | subagent | thinking | quiet | stalled_yellow | stalled_red), command_since,
    command (short text) and `now` (server clock, for the browser to count on from)."""
    now = time.time() if now is None else now
    last = int(last_output or 0)
    opened = []                                  # FIFO of (at, text) for tool calls without a result yet
    for e in entries:
        if not isinstance(e, dict):
            continue
        at = e.get("at")
        if isinstance(at, (int, float)) and at > last:
            last = int(at)
        act = e.get("act")
        if act in ("tool", "plan"):
            opened.append((at if isinstance(at, (int, float)) else None, str(e.get("text") or "")))
        elif act == "result" and opened:
            opened.pop(0)
    if not last:
        return {}
    quiet = max(0, int(now - last))
    opened = [o for o in opened if o[0] is not None]
    commands = [o for o in opened if not o[1].startswith(_SUBAGENT_PREFIXES)]
    subs = [o for o in opened if o[1].startswith(_SUBAGENT_PREFIXES)]
    since = text = None
    if commands:
        state, (since, text) = "command", commands[0]
    elif subs and quiet < QUIET_YELLOW_S:
        state, (since, text) = "subagent", subs[0]
    elif quiet >= QUIET_RED_S:
        state = "stalled_red"
    elif quiet >= QUIET_YELLOW_S:
        state = "stalled_yellow"
    elif quiet < THINKING_S:
        state = "thinking"
    else:
        state = "quiet"
    out = {"last_activity": last, "quiet_s": quiet, "state": state, "now": int(now)}
    if since is not None:
        out["command_since"] = int(since)
        out["command"] = text[:160]
    return out


def _live_tail(path):
    size = os.path.getsize(path)
    start = max(0, size - LIVE_TAIL_BYTES)
    with open(path, "rb") as f:
        f.seek(start)
        raw = f.read().decode("utf-8", errors="replace")
    lines = raw.split("\n")
    if start > 0:
        lines = lines[1:]                       # first line may be cut
    out = []
    for line in lines:
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def live_vitals(thread_id, now=None):
    """Vital signs of the thread's current run ({} if nothing to judge)."""
    path = os.path.join(EVENTS_DIR, "live-%d.jsonl" % thread_id)
    try:
        entries = _live_tail(path)
    except OSError:
        entries = []
    last_output = 0
    try:
        with open(os.path.join(EVENTS_DIR, "status-%d.json" % thread_id), "r", encoding="utf-8") as f:
            last_output = int(json.load(f).get("last_output") or 0)
    except (OSError, ValueError, TypeError):
        pass
    out = vitals_from(entries, last_output, now)
    # 🔁 an API error that is being retried is its own state: the runner waits on purpose, so
    # "no sign of life" would be wrong. After giving up the usual states apply again.
    ae = api_error_state(_status_file(thread_id))
    if ae:
        out["api_error"] = ae
        if out and not ae["gave_up"] and ae["next_attempt"]:
            out["state"] = "api_error"
    # A turn that ended with open background work: the runner waits on purpose and continues it by itself,
    # so the agent is neither finished nor stuck.
    bw = background_wait_state(_status_file(thread_id))
    if bw:
        out["background_wait"] = bw
        if out and not (ae and not ae["gave_up"] and ae["next_attempt"]):
            out["state"] = "waiting_background"
    return out


def _iso_epoch(v):
    try:
        return calendar.timegm(time.strptime(str(v), "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, TypeError):
        return 0


def _status_file(thread_id):
    try:
        with open(os.path.join(EVENTS_DIR, "status-%d.json" % thread_id), "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def api_error_state(status):
    """Normalised ``api_error`` object from a runner status file, or None. Shape:
    {attempt, max, next_attempt (Unix s, 0 = none planned), gave_up, reason}. Used by the live
    vitals and the pool snapshot, so both show the same thing."""
    ae = status.get("api_error") if isinstance(status, dict) else None
    if not isinstance(ae, dict):
        return None
    def _i(k):
        try:
            return int(ae.get(k) or 0)
        except (TypeError, ValueError):
            return 0
    return {"attempt": _i("attempt"), "max": _i("max"), "next_attempt": _i("next_attempt"),
            "gave_up": bool(ae.get("gave_up")), "reason": str(ae.get("reason") or "")[:120]}


def stall_guard_state(status, now=None):
    """Short fixed view of the stall guard from a runner status file, or None: {stage, quiet_s, active, deferred, text}.
    Only numbers and fixed words. Nothing is shown while the agent is plainly active."""
    g = status.get("stall_guard") if isinstance(status, dict) else None
    if not isinstance(g, dict):
        return None
    now = time.time() if now is None else now
    names = {"output": "output", "cpu": "CPU", "io": "I/O", "files": "logs", "git": "git", "gate": "gate"}
    try:
        stage = int(g.get("stage") or 0)
        quiet = max(0, int(now - int(g["last_activity"]))) if g.get("last_activity") else int(g.get("quiet_s") or 0)
        axes = {str(k): int(v) for k, v in (g.get("axes") or {}).items() if str(k) in names}
    except (TypeError, ValueError):
        return None
    active = sorted((k for k, v in axes.items() if v <= 300), key=lambda k: axes[k])
    if stage >= 3:
        text = "stall guard: re-queueing"
    elif stage == 2:
        text = "stall guard: tool ended, %d min quiet" % (quiet // 60) + (" (gate running, no abort)" if g.get("deferred") else "")
    elif stage == 1:
        text = "stall guard: nudged, %d min quiet" % (quiet // 60)
    elif quiet >= 300 and not active:
        text = "quiet for %d min" % (quiet // 60)
    else:
        text = ("active: " + ", ".join(names[k] for k in active[:3])) if active else ""
    return {"stage": stage, "quiet_s": quiet, "active": active, "deferred": bool(g.get("deferred")), "text": text}


def background_wait_state(status):
    """Normalised ``background_wait`` object from a runner status file, or None. Shape:
    {since, count, continuations, max, reason, description}."""
    bw = status.get("background_wait") if isinstance(status, dict) else None
    if not isinstance(bw, dict):
        return None
    def _i(k):
        try:
            return int(bw.get(k) or 0)
        except (TypeError, ValueError):
            return 0
    return {"since": _i("since"), "count": _i("count"), "continuations": _i("continuations"), "max": _i("max"),
            "reason": str(bw.get("reason") or "")[:20], "description": str(bw.get("description") or "")[:120]}


def task_timing(thread_id, command_since=None):
    """Two different clocks, kept apart (0.18.0). ``task_since`` = when the task first began
    (the first attempt of the running task — a retry or a restart does not move it);
    ``run_since`` = when the CURRENT run (container) began. The task never starts later than the
    run or an open command, so the screen cannot say "command since 10:35, task since 10:40".
    ``started`` (0.16.0 field) stays the start of the latest attempt for older clients."""
    out = {}
    row = db.query_one("SELECT started_at, first_started_at FROM tasks WHERE thread_id=? AND status='running' "
                       "ORDER BY id DESC LIMIT 1", (thread_id,))
    attempt = _iso_epoch(row["started_at"]) if row else 0
    first = (_iso_epoch(row["first_started_at"]) if row else 0) or attempt
    try:
        run = int(_status_file(thread_id).get("run_started") or 0)
    except (TypeError, ValueError):
        run = 0
    run = run or attempt
    if attempt:
        out["started"] = attempt
    if run:
        out["run_since"] = run
    since = [t for t in (first, run, command_since) if t]
    if since and row:
        out["task_since"] = int(min(since))
    return out


# ---------- live activity (for the ticker) ----------

def project_activity(project_id):
    """What each thread is doing right now — feeds the live activity strip."""
    out = []
    for th in db.query_all("SELECT id, title FROM threads WHERE project_id=? ORDER BY id DESC",
                           (project_id,)):
        status = _thread_status(th["id"])
        sess = thread_session(th["id"])
        if status not in ("working", "queued") and not sess:
            continue
        last = db.query_one(
            "SELECT type, text, created_at FROM events WHERE thread_id=? ORDER BY id DESC LIMIT 1",
            (th["id"],))
        out.append({"thread_id": th["id"], "title": th["title"], "status": status,
                    "session": sess,
                    "last": ({"type": last["type"], "text": (last["text"] or "")[:160],
                              "created_at": last["created_at"]} if last else None)})
    return out


def _thread_status(thread_id):
    st = _task_status(thread_id)
    if st in ("done", "stopped"):
        rv = get_review(thread_id)
        if rv and rv["state"] == "pending":
            return "review"
    return st


def _task_status(thread_id):
    # 🔴 Only tasks belonging to the CURRENT request count. An older, long-finished task of
    # the same thread must not make a fresh request look "done".
    since = db.query_one("SELECT created_at FROM events WHERE thread_id=? AND type='user' "
                         "ORDER BY id DESC LIMIT 1", (thread_id,))
    if since and since["created_at"]:
        tasks = db.query_all("SELECT status, error FROM tasks WHERE thread_id=? AND created_at>=? "
                             "ORDER BY id", (thread_id, since["created_at"]))
        if not tasks:      # request accepted, no task recorded yet
            tasks = db.query_all("SELECT status, error FROM tasks WHERE thread_id=? ORDER BY id",
                                 (thread_id,))
    else:
        tasks = db.query_all("SELECT status, error FROM tasks WHERE thread_id=? ORDER BY id", (thread_id,))
    st = [t["status"] for t in tasks]
    errors = [t["error"] for t in tasks]
    if "running" in st:
        return "working"
    if "queued" in st:
        return "queued"
    if "waiting" in st:
        return "waiting"
    # Newest task is retrying/failed and nothing newer runs/queues → the self-healer retries
    # it automatically → show "retrying", not a dead "failed" (and not a misleading "done").
    # Once the self-healer has given up (``error`` set), it is a real, terminal "failed".
    if st and st[-1] in ("retrying", "failed"):
        if st[-1] == "failed" and errors[-1]:
            return "failed"
        return "retrying"
    # 🔴 SUCCESS BEATS CANCELLATION. If any task of this request finished, the request is
    # done — even when a duplicate follow-up run was stopped afterwards. Judging by the
    # newest event (or the newest task) instead showed a completed order as "stopped".
    if "done" in st:
        return "done"
    if "cancelled" in st:
        return "stopped"
    last = db.query_one("SELECT type FROM events WHERE thread_id=? ORDER BY id DESC LIMIT 1", (thread_id,))
    if last and last["type"] == "stopped":
        return "stopped"
    return "done"


def project_active(project_id, agent_alive):
    """Is this project genuinely busy right now? A ``queued`` task always counts — an
    agent will start. A ``running`` task counts ONLY when its agent container is really
    alive (``agent_alive``). A leftover ``running`` row from a hard-killed runner — one
    that died (OOM, kill, host restart) before writing a terminal event — must not pin
    the gallery to "in progress" forever."""
    rows = db.query_all(
        "SELECT t.status AS status FROM tasks t "
        "JOIN threads th ON th.id = t.thread_id "
        "WHERE th.project_id = ? AND t.status IN ('queued', 'running', 'retrying')", (project_id,))
    if any(r["status"] in ("queued", "retrying") for r in rows):
        return True
    return bool(agent_alive) and any(r["status"] == "running" for r in rows)


# ---------- unread markers (per user) ----------

def _seen_id(user, thread_id):
    if not user:
        return 0
    r = db.query_one("SELECT seen_id FROM thread_seen WHERE user=? AND thread_id=?", (user, thread_id))
    return int(r["seen_id"]) if r else 0


def thread_unread(thread_id, user):
    if not user:
        return 0
    ph = ",".join("?" * len(_UNREAD_TYPES))
    r = db.query_one(
        "SELECT COUNT(*) c FROM events WHERE thread_id=? AND id>? AND type IN (%s)" % ph,
        (thread_id, _seen_id(user, thread_id), *_UNREAD_TYPES))
    return int(r["c"]) if r else 0


def mark_seen(thread_id, user):
    if not user:
        return
    top = db.query_one("SELECT COALESCE(MAX(id),0) m FROM events WHERE thread_id=?", (thread_id,))["m"]
    db.execute(
        "INSERT INTO thread_seen(user,thread_id,seen_id) VALUES(?,?,?) "
        "ON CONFLICT(user,thread_id) DO UPDATE SET seen_id=excluded.seen_id",
        (user, thread_id, int(top)))


def project_unread(project_id, user):
    if not user:
        return 0
    total = 0
    for th in db.query_all("SELECT id FROM threads WHERE project_id=?", (project_id,)):
        total += thread_unread(th["id"], user)
    return total


def list_threads(project_id, user=None):
    out = []
    for th in db.query_all("SELECT * FROM threads WHERE project_id=? ORDER BY id DESC", (project_id,)):
        snippet = db.query_one("SELECT text FROM events WHERE thread_id=? AND type='user' ORDER BY id LIMIT 1",
                               (th["id"],))
        out.append({"id": th["id"], "title": th["title"], "status": _thread_status(th["id"]),
                    "snippet": (snippet["text"][:160] if snippet else ""),
                    "created_at": th["created_at"], "unread": thread_unread(th["id"], user),
                    "origin": th["origin"] or None})
    return out


def thread_timeline(thread_id):
    th = db.query_one("SELECT * FROM threads WHERE id=?", (thread_id,))
    if not th:
        return None
    evs = db.query_all("SELECT * FROM events WHERE thread_id=? ORDER BY id", (thread_id,))
    timeline = [{"id": "e-%d" % e["id"], "type": e["type"], "author": e["author"],
                 "text": e["text"], "created_at": e["created_at"]} for e in evs]
    first = db.query_one("SELECT MIN(COALESCE(first_started_at, started_at)) AS s FROM tasks WHERE thread_id=?", (thread_id,))
    started = (_iso_epoch(first["s"]) if first and first["s"] else 0) or None
    return {"id": thread_id, "title": th["title"], "status": _thread_status(thread_id),
            "started": started,      # epoch of the first real start of a run (not the queue entry); None = never started
            "timeline": timeline, "session": thread_session(thread_id),
            "review": get_review(thread_id), "origin": th["origin"] or None}


# ---------- ingest events written by agent-runners ----------

def ingest_once():
    """Fold event files from the shared volume into SQLite. Returns a list of
    (project_id, thread_id, etype) for the app to react to (e.g. deploy on reply)."""
    reacted = []
    try:
        names = sorted(os.listdir(EVENTS_DIR))
    except OSError:
        return reacted
    for n in names:
        if not n.endswith(".json") or n.startswith("status-") or n.startswith("limit") or n == ".ingested":
            continue
        p = os.path.join(EVENTS_DIR, n)
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            try: os.remove(p)
            except OSError: pass
            continue
        thread_id = d.get("thread_id")
        task_id = d.get("task_id")
        etype = d.get("type")
        text = d.get("text") or ""
        th = db.query_one("SELECT project_id FROM threads WHERE id=?", (thread_id,)) if thread_id else None
        if th is None:
            try: os.remove(p)
            except OSError: pass
            continue
        # store the visible event (skip pure acks from cluttering; keep as 'ack')
        _add_event(thread_id, task_id, etype, text, d.get("author", "Agent"))
        # update task/thread state
        if etype == "ack" and task_id:
            db.execute("UPDATE tasks SET status='running', started_at=?, "
                       "first_started_at=COALESCE(first_started_at, ?) WHERE id=? AND status='queued'",
                       (store.now(), store.now(), task_id))
        elif etype == "reply" and task_id:
            db.execute("UPDATE tasks SET status='done', finished_at=? WHERE id=?", (store.now(), task_id))
            q = _chief_question(text)
            if q:
                _tell_chief("task_question", th["project_id"], thread_id, task_id, question=q)
            else:
                _tell_chief("task_done", th["project_id"], thread_id, task_id)
        elif etype == "failed" and task_id:
            db.execute("UPDATE tasks SET status='failed', finished_at=? WHERE id=?", (store.now(), task_id))
            _tell_chief("task_failed", th["project_id"], thread_id, task_id, reason=text)
        elif etype == "stopped" and task_id:
            db.execute("UPDATE tasks SET status='cancelled', finished_at=? WHERE id=?", (store.now(), task_id))
        elif etype == "limited" and task_id:
            db.execute("UPDATE tasks SET status='waiting' WHERE id=?", (task_id,))
        elif etype == "hung" and task_id:
            requeue_hung(task_id, thread_id, th["project_id"], d.get("payload"))
        # capture session id for resume
        sp = os.path.join(EVENTS_DIR, "sess-%d.txt" % thread_id)
        try:
            with open(sp, "r", encoding="utf-8") as f:
                sid = f.read().strip()
            if sid:
                db.execute("UPDATE threads SET session_id=? WHERE id=?", (sid, thread_id))
        except OSError:
            pass
        reacted.append((th["project_id"], thread_id, etype))
        try: os.remove(p)
        except OSError: pass
    return reacted


# Self-healing backoff (Mars pattern): retry with a growing cooldown instead of hammering
# during a provider/API outage.
# Pause before retry n+1 is BASE * FACTOR**n, capped: 5 min, 15 min, 45 min with the defaults.
RETRY_BASE_SEC = int(os.environ.get("AIWERKSTATT_RETRY_BASE_SEC", "300") or 300)
RETRY_FACTOR = int(os.environ.get("AIWERKSTATT_RETRY_FACTOR", "3") or 3)
RETRY_CAP_SEC = int(os.environ.get("AIWERKSTATT_RETRY_CAP_SEC", "2700") or 2700)
# Two hard bounds, whichever comes first ends the self-healing for a task:
#   RETRY_MAX_AGE_SEC  window since the original request (the user has moved on — no
#                      resurrection of ancient tasks)
#   MAX_RETRIES        automatic attempts per task (``AIWERKSTATT_MAX_RETRIES``, default 3;
#                      0 = no attempt limit, the age window still applies). Every attempt
#                      costs provider tokens, so a task that keeps failing must stop.
RETRY_MAX_AGE_SEC = int(os.environ.get("AIWERKSTATT_RETRY_MAX_AGE_SEC", "43200") or 43200)  # 12h
MAX_RETRIES = max(0, int(config.MAX_RETRIES))


def _iso_age(iso):
    """Seconds since a ``%Y-%m-%dT%H:%M:%SZ`` UTC timestamp (huge if unparseable → very old)."""
    try:
        return time.time() - calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, TypeError):
        return 1e12


def _retry_cooldown(attempts):
    """Growing pause in seconds, capped: 5 min → 15 min → 45 min."""
    return min(RETRY_CAP_SEC, RETRY_BASE_SEC * (RETRY_FACTOR ** min(int(attempts or 0), 6)))


def _give_up(task_id, thread_id, reason, announce=True):
    """Make a task terminal for the self-healer: ``failed`` with ``error`` set. A task with
    ``error`` set is never retried again, so this runs (and announces) once per task."""
    db.execute("UPDATE tasks SET status='failed', finished_at=COALESCE(finished_at, ?), error=? "
               "WHERE id=? AND status NOT IN ('done','cancelled')", (store.now(), reason, task_id))
    if announce:
        _add_event(thread_id, task_id, "failed",
                   "⏹️ Automatic retries stopped: %s. Please send the request again." % reason,
                   "System")
    th = db.query_one("SELECT project_id FROM threads WHERE id=?", (thread_id,))
    if th:
        _tell_chief("task_gave_up", th["project_id"], thread_id, task_id, reason=reason)


# 🩺 Stall guard (0.44.0): the runner ends a hung run cleanly and reports it as a `hung` event (no `failed` event, so the
# self-healing retry below does not fire a second time). The task is re-queued at once under the SAME task id: the queue is
# strictly FIFO by task id, so it sorts in front of everything newer ("front of the queue"). Attempts are not counted; the
# self-healer's cooldown does not apply. First hang: the same session continues (resume + context). Second hang: a fresh
# session with the original request + context. Further hangs: the old path - the task is marked failed (without a final
# error) and the self-healing retry with its growing cooldown takes over.
HUNG_MAX = max(0, int(os.environ.get("AIWERKSTATT_STALL_GUARD_MAX", "2") or 2))


def hung_count(task_id):
    row = db.query_one("SELECT COUNT(*) AS n FROM events WHERE task_id=? AND type='hung'", (task_id,))
    return int(row["n"]) if row else 0


def hung_context(payload, quiet_min, n):
    """Short factual hint for the re-queued run (never raw tool output)."""
    pl = payload if isinstance(payload, dict) else {}
    lines = ["[Workshop stall guard] The previous run of this task made no progress for %d min and was ended (hang %d; last "
             "action: %s)." % (quiet_min, n, str(pl.get("last_action") or "unknown")[:60])]
    state = str(pl.get("state") or "").strip()[:600]
    if state:
        lines.append("State of the working directory when it ended:\n" + state)
    lines.append("Check the real state first (git log, git status, the files you were working on). If the work is already "
                 "done and committed, do not rebuild it - finish with the result. Do not wait in a loop for another run's "
                 "process.")
    return "\n".join(lines)


def requeue_hung(task_id, thread_id, project_id, payload):
    """Handle one `hung` event: re-queue at the front with context, or fall back to the self-healing retry."""
    proj = get_project(project_id)
    n = hung_count(task_id)
    row = db.query_one("SELECT kind, req_model, req_effort, status FROM tasks WHERE id=?", (task_id,))
    if not proj or not row or row["status"] in ("done", "cancelled"):
        return None
    _tell_chief("stall_hung", project_id, thread_id, task_id, count=n, limit=HUNG_MAX)
    if n > HUNG_MAX:
        db.execute("UPDATE tasks SET status='failed', finished_at=? WHERE id=? AND status NOT IN ('done','cancelled')",
                   (store.now(), task_id))
        _add_event(thread_id, task_id, "retrying",
                   "🩺 Stall guard: the task hung %d times - the normal self-healing retry takes over." % n, "System")
        return None
    pl = payload if isinstance(payload, dict) else {}
    quiet_min = max(1, int(round(float(pl.get("quiet_s") or 0) / 60.0)))
    own = db.query_all("SELECT text FROM events WHERE task_id=? AND type='user' ORDER BY id", (task_id,))
    texts = [(r["text"] or "") for r in own]
    for tid2 in (pl.get("also") or [])[:5]:
        if isinstance(tid2, int):
            texts += [(r["text"] or "") for r in db.query_all(
                "SELECT text FROM events WHERE task_id=? AND type='user' ORDER BY id", (tid2,))]
    original = "\n\n".join(t for t in texts if t) or ""
    ctx = hung_context(pl, quiet_min, n)
    sess = (pl.get("session_id") or "")
    if not sess:
        th = db.query_one("SELECT session_id FROM threads WHERE id=?", (thread_id,))
        sess = (th["session_id"] if th else "") or ""
    if n == 1 and sess:
        kind, text, sid = "followup", ctx + "\n\nContinue where you left off. The task:\n" + original, sess
        how = "the same session continues"
    else:
        first = db.query_one("SELECT text FROM events WHERE thread_id=? AND type='user' ORDER BY id LIMIT 1", (thread_id,))
        base = original if row["kind"] != "new" or not first else (first["text"] or original)
        kind, text, sid = "new", preamble_for(project_id) + base + "\n\n" + ctx, ""
        how = "a fresh session starts with the context"
    db.execute("UPDATE tasks SET status='queued', error=NULL, finished_at=NULL, "
               "first_started_at=COALESCE(first_started_at, started_at, ?), started_at=? "
               "WHERE id=? AND status NOT IN ('done','cancelled')", (store.now(), store.now(), task_id))
    _drop_descriptor(task_id, proj, thread_id, kind, text, sid, log=False,
                     req_model=row["req_model"], req_effort=row["req_effort"])
    _add_event(thread_id, task_id, "retrying",
               "🩺 Stall guard: re-queued at the front (hang %d of %d) - %s." % (n, HUNG_MAX, how), "System")
    return kind


def resurrect_stale_tasks(is_alive):
    """Self-healing: a run that ended WITHOUT completion (runner hard-killed, or a transient
    provider/API error mid-turn, leaving no terminal event, or a ``failed`` run) is
    AUTOMATICALLY re-queued with a growing cooldown instead of hammering; skipped entirely
    while a usage limit is active (the task waits for the reset).

    Bounded twice — no endless loop, whatever the provider does: at most ``MAX_RETRIES``
    automatic attempts per task, and only within ``RETRY_MAX_AGE_SEC`` of the original
    request. Whichever bound is reached first makes the task terminal (``failed`` with
    ``error`` set, one visible event); such a task is never picked up again.

    Per orphan (``queued``/``running``/``failed``/``retrying``, no live runner, descriptor
    already claimed): during the cooldown → status ``retrying`` (UI shows "retrying"); after
    it → re-queue (attempts++, drop a fresh descriptor). ``is_alive(project_id) -> bool``.

    Returns the re-started ``(project_id, thread_id, task_id, attempts)`` tuples."""
    if limit_status().get("active"):
        return []
    started = []
    # 🔴 TWO SEPARATE CLOCKS — they used to be the same field, and that is exactly how a
    # failing task turns into a runaway (observed: 18 attempts in 25 minutes):
    #   `ts`      = `created_at`, IMMUTABLE → only for the max-age window. A long-abandoned
    #               task must not look "fresh" again just because it was retried today.
    #   `last_ts` = the most recent attempt (`finished_at`/`started_at`, else `created_at`)
    #               → ONLY for the cooldown. Measured against `created_at` the gap grows
    #               monotonically, so `age < cooldown` is PERMANENTLY false once the task is
    #               older than the cap — every poll re-queues immediately and the backoff
    #               effectively exists only during a task's first few minutes.
    rows = db.query_all(
        "SELECT t.id AS id, t.thread_id AS thread_id, t.kind AS kind, t.attempts AS attempts, "
        "t.status AS status, th.project_id AS project_id, th.session_id AS session_id, "
        "t.req_model AS req_model, t.req_effort AS req_effort, "
        "t.created_at AS ts, "
        "COALESCE(t.finished_at, t.started_at, t.created_at) AS last_ts "
        "FROM tasks t JOIN threads th ON th.id = t.thread_id "
        "WHERE t.status IN ('queued', 'running', 'failed', 'retrying') "
        "AND (t.status != 'failed' OR t.error IS NULL)")
    for r in rows:
        try:
            if is_alive(r["project_id"]):
                continue                       # a runner for this project is alive → real work
        except Exception:
            continue                           # liveness unknown → stay conservative, skip
        if os.path.exists(os.path.join(TASK_QUEUE, "%d.json" % r["id"])):
            continue                           # descriptor still queued → not claimed yet, legit wait
        attempts = int(r["attempts"] or 0)
        if _iso_age(r["ts"] or "") > RETRY_MAX_AGE_SEC:
            # too old for auto-resume → terminal, no zombie revive. A run that was already shown
            # as failed is closed silently; one still shown as working/queued gets a visible
            # note, otherwise the thread would claim "retrying" forever.
            _give_up(r["id"], r["thread_id"],
                     "no reply within %d h of the request" % max(1, RETRY_MAX_AGE_SEC // 3600),
                     announce=r["status"] != "failed")
            continue
        if MAX_RETRIES and attempts >= MAX_RETRIES:
            _give_up(r["id"], r["thread_id"],
                     "still no reply after %d automatic %s" % (attempts, "retry" if attempts == 1 else "retries"))
            continue
        # 🔴 Always measure the cooldown against the LAST ATTEMPT, never against `created_at`.
        if _iso_age(r["last_ts"] or r["ts"] or "") < _retry_cooldown(r["attempts"]):
            if r["status"] != "retrying":       # in cooldown → show "retrying" (self-healing, not dead)
                db.execute("UPDATE tasks SET status='retrying' WHERE id=? AND status NOT IN ('done','cancelled')",
                           (r["id"],))
            continue
        # cooldown elapsed → next attempt. The growing pause caps the RATE (5 → 15 → 45 min),
        # MAX_RETRIES and the age window cap the TOTAL.
        proj = get_project(r["project_id"])
        if not proj:
            continue
        n = attempts + 1
        last_user = db.query_one("SELECT text FROM events WHERE thread_id=? AND type='user' "
                                 "ORDER BY id DESC LIMIT 1", (r["thread_id"],))
        utext = (last_user["text"] if last_user else "") or ""
        if r["kind"] == "new":
            kind, text, sess = "new", preamble_for(r["project_id"]) + utext, ""
        else:
            kind, text, sess = "followup", utext, (r["session_id"] or "")
        # started_at = this attempt: if the runner dies before it writes anything, the next
        # cooldown is measured from here, not from an older attempt.
        db.execute("UPDATE tasks SET status='queued', attempts=?, error=NULL, finished_at=NULL, "
                   "first_started_at=COALESCE(first_started_at, started_at, ?), "
                   "started_at=? WHERE id=? AND status NOT IN ('done','cancelled')",
                   (n, store.now(), store.now(), r["id"]))
        _drop_descriptor(r["id"], proj, r["thread_id"], kind, text, sess, log=False,
                         req_model=r["req_model"], req_effort=r["req_effort"])
        _add_event(r["thread_id"], r["id"], "retrying",
                   "🔁 Self-healing: retry (%s) — the previous run ended without a reply."
                   % (("%d of %d" % (n, MAX_RETRIES)) if MAX_RETRIES else str(n)), "System")
        started.append((r["project_id"], r["thread_id"], r["id"], n))
    return started
