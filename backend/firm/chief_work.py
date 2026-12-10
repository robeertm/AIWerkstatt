"""The Chief as the one entry point of the company (docs/chief-central.md).

One sentence in the chat should become distributed work on the slots without further clicks, and the chat should show
what became of it. This module keeps the bookkeeping that ties the two together; the Chief runtime (``firm.chief``)
and the chat (``firm.chat``) call it, the web app enriches the rows with the live state of the tasks.

* **links** (``chief_links``): a task, follow-up, priority change or stop the Chief made, and the chat message(s) it
  was made for. The Chief names the message (``aiw task … --for 12``); without that, the human messages of the wake
  the Chief is working on right now are taken (the newest filed wake that carried a message, at most
  ``DEFAULT_FOR_S`` old). A proposal carries the same message numbers, so the link appears once a person approves it.
* **acceptance** (``chief_accepts``): the Chief accepts a finished task (``aiw accept <task> "<note>"``) after reading
  its result; the chat shows the acceptance under the message the task was made for.
* **tier**: the Chief may name a class of the tier policy (trivial … critical) instead of a model; the web app resolves
  the class to model and effort of the project's provider and the link keeps class, model, effort and the reason.
* **setup**: the daily budget of direct actions can be set in the app (``chief_daily_actions``, else the environment
  ``AIWERKSTATT_CHIEF_DAILY_ACTIONS``), and ``chief_setup`` remembers that an admin made the leading/observer choice,
  so the setup card of the Chief home is shown until then.

Every function is soft where it is called from a flow (a failed link never stops a task), and nothing here runs
while ``AIWERKSTATT_FIRM`` or the Chief area is off (the callers check).
"""
import json
import time

from . import store
from .titles import short_title

LINK_ACTIONS = ("task", "followup", "priority", "stop")
FOR_MAX = 10                       # message numbers one action may name
DEFAULT_FOR_S = 6 * 3600           # the wake whose messages are taken when the Chief names none
NOTE_MAX = 600
REASON_MAX = 300
RECENT_MAX = 12
SETUP_KEY = "chief_setup"
BUDGET_KEY = "chief_daily_actions"
BUDGET_CHOICES = (5, 10, 20, 50, 100)
# task states that count as finished for the acceptance (engine._thread_status)
FINISHED = ("done",)
TERMINAL = ("done", "failed", "stopped")


class Invalid(ValueError):
    status = 400


def _kv(k, default=None):
    r = store.query_one("SELECT v FROM firm_kv WHERE k=?", (k,))
    return r["v"] if r else default


def _kv_set(k, v):
    with store.tx() as c:
        c.execute("INSERT INTO firm_kv (k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def _clean(v, n):
    s = "".join(" " if ord(ch) < 32 and ch != "\n" else ch for ch in str(v if v is not None else ""))
    return s.strip()[:n]


# ------------------------------------------------------------------ which messages an action is for

def clean_for(raw):
    """The message numbers an action names (``for``): one number or a list, at most ``FOR_MAX``, each a message of a
    person. Returns a sorted list without duplicates; raises Invalid for anything else."""
    if raw is None or raw == "" or raw == []:
        return []
    items = raw if isinstance(raw, list) else [raw]
    out = []
    for i in items:
        if isinstance(i, bool) or not isinstance(i, int):
            try:
                i = int(str(i).lstrip("#"))
            except (TypeError, ValueError):
                raise Invalid("for must name chat message numbers")
        if i < 1:
            raise Invalid("for must name chat message numbers")
        if i not in out:
            out.append(i)
    if len(out) > FOR_MAX:
        raise Invalid("an action names at most %d messages" % FOR_MAX)
    marks = ",".join("?" * len(out))
    found = {r["id"] for r in store.query_all("SELECT id FROM chat_messages WHERE author='human' AND id IN (%s)" % marks,
                                              out)}
    missing = [i for i in out if i not in found]
    if missing:
        raise Invalid("no message from a person with number %s" % ", ".join(str(i) for i in missing))
    return sorted(out)


def default_for(now=None):
    """The messages of the wake the Chief is handling now: the newest filed wake that carried a person's message, if
    it is not older than ``DEFAULT_FOR_S``. Empty when there is none (an action out of an event-only wake)."""
    ts = time.time() if now is None else now
    # the wake the Chief handles now is the newest filed one; when that one carried no person's message (a question
    # of a slot, a finished task) the action is not for an older message
    w = store.query_one("SELECT id, created, human FROM chief_wakes WHERE state='filed' ORDER BY id DESC LIMIT 1")
    if not w or not w["human"] or ts - (w["created"] or 0) > DEFAULT_FOR_S:
        return []
    out = []
    for r in store.query_all("SELECT payload FROM chief_wake_events WHERE wake_id=? AND kind='chief.message' "
                             "ORDER BY event_id", (w["id"],)):
        try:
            n = json.loads(r["payload"] or "{}").get("message")
        except ValueError:
            n = None
        if isinstance(n, int) and not isinstance(n, bool) and n not in out:
            out.append(n)
    return out[:FOR_MAX]


def messages_of(thread):
    """The chat messages a task was made for (its links), oldest first: a follow-up, priority change or stop on that
    task belongs to the same messages."""
    if isinstance(thread, bool) or not isinstance(thread, int):
        return []
    out = []
    for r in store.query_all("SELECT message_id FROM chief_links WHERE thread_id=? ORDER BY id", (thread,)):
        if r["message_id"] not in out:
            out.append(r["message_id"])
    return out[:FOR_MAX]


# ------------------------------------------------------------------ links

def link(message_ids, action, payload, result, proposal_id=None, now=None):
    """Remember that ``action`` (done, with its ``result``) was made for these messages. Returns the number of rows.
    Soft: anything malformed is skipped, never raised."""
    if action not in LINK_ACTIONS or not message_ids or not isinstance(result, dict):
        return 0
    thread = result.get("thread")
    if isinstance(thread, bool) or not isinstance(thread, int) or thread < 1:
        return 0
    ts = time.time() if now is None else now
    p = payload if isinstance(payload, dict) else {}
    tier = _clean(result.get("tier") or p.get("class"), 20)
    model = _clean(result.get("model") or p.get("model"), 80)
    effort = _clean(result.get("effort") or p.get("effort"), 20)
    reason = _clean(p.get("reason_line") or "", REASON_MAX)
    project = _clean(result.get("project") or "", 64)
    n = 0
    with store.tx() as c:
        for mid in message_ids:
            if isinstance(mid, bool) or not isinstance(mid, int):
                continue
            n += c.execute("INSERT OR IGNORE INTO chief_links (message_id, thread_id, project_id, action, tier, model, "
                           "effort, reason, proposal_id, created) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (mid, thread, project, action, tier, model, effort, reason, proposal_id, ts)).rowcount
    return n


def links_for(message_ids):
    """``{message_id: [link rows]}`` for these messages, oldest link first."""
    ids = [int(i) for i in message_ids if isinstance(i, int) and not isinstance(i, bool)]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out = {}
    for r in store.query_all("SELECT * FROM chief_links WHERE message_id IN (%s) ORDER BY id" % marks, ids):
        out.setdefault(r["message_id"], []).append(dict(r))
    return out


def recent(limit=RECENT_MAX):
    """The newest distinct tasks the Chief started or touched (newest first), one row per task."""
    limit = max(1, min(int(limit), 50))
    rows = store.query_all("SELECT thread_id, MAX(id) AS last, MIN(message_id) AS message_id FROM chief_links "
                           "GROUP BY thread_id ORDER BY last DESC LIMIT ?", (limit,))
    out = []
    for r in rows:
        first = store.query_one("SELECT * FROM chief_links WHERE thread_id=? ORDER BY (action='task') DESC, id LIMIT 1",
                                (r["thread_id"],))
        d = dict(first)
        d["message_id"] = r["message_id"]
        out.append(d)
    return out


# ------------------------------------------------------------------ acceptance

def accept(thread, note, by, status, now=None):
    """The Chief accepts a finished task. ``status`` = the live state of the task (the web app reads it). Accepting
    twice keeps the first acceptance."""
    if isinstance(thread, bool) or not isinstance(thread, int) or thread < 1:
        raise Invalid("accept needs a task number")
    if status not in FINISHED:
        raise Invalid("task %d is not finished (%s); accept it once it is done" % (thread, status or "unknown"))
    text = _clean(note, NOTE_MAX)
    if len(text) < 4:
        raise Invalid("say in a short note what you checked (at least 4 characters)")
    ts = time.time() if now is None else now
    with store.tx() as c:
        c.execute("INSERT OR IGNORE INTO chief_accepts (thread_id, note, by, at) VALUES (?,?,?,?)",
                  (thread, text, _clean(by, 64), ts))
    return accepted([thread]).get(thread)


def accepted(thread_ids):
    ids = [int(i) for i in thread_ids if isinstance(i, int) and not isinstance(i, bool)]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return {r["thread_id"]: {"note": r["note"], "at": store.iso(r["at"])}
            for r in store.query_all("SELECT * FROM chief_accepts WHERE thread_id IN (%s)" % marks, ids)}


# ------------------------------------------------------------------ enrich for the chat and the home

def work_rows(rows, info):
    """Shape link rows for the chat. ``info(thread_id)`` -> {status, title, project, project_name, slot} from the web
    app (live). One entry per task (a follow-up and a priority change on the same task fold into it)."""
    by_thread = {}
    order = []
    for r in rows:
        t = r["thread_id"]
        if t not in by_thread:
            by_thread[t] = {"thread": t, "actions": [], "tier": "", "model": "", "effort": "", "reason": ""}
            order.append(t)
        e = by_thread[t]
        if r["action"] not in e["actions"]:
            e["actions"].append(r["action"])
        for k in ("tier", "model", "effort", "reason"):
            if r.get(k) and not e[k]:
                e[k] = r[k]
    acc = accepted(order)
    out = []
    for t in order:
        e = by_thread[t]
        live = info(t) or {}
        full = " ".join(str(live.get("title") or "").split())
        e.update({"status": live.get("status") or "unknown", "title": short_title(full, 80),
                  "title_full": full if full != short_title(full, 80) else "",
                  "project": live.get("project") or "", "project_name": live.get("project_name") or "",
                  "slot": live.get("slot"), "accepted": acc.get(t)})
        out.append(e)
    return out


def slots(snapshot, project_name, chief_project):
    """Who works on what: the live runs of the pool (one row per busy slot, numbered by start), without the Chief's own
    run, plus how many orders wait. ``project_name(id)`` -> display name."""
    snap = snapshot if isinstance(snapshot, dict) else {}
    runs = [r for r in (snap.get("runs") or []) if isinstance(r, dict) and r.get("project") != chief_project]
    out = []
    for i, r in enumerate(runs, 1):
        out.append({"slot": i, "thread": r.get("thread_id"), "project": r.get("project") or "",
                    "project_name": project_name(r.get("project")) or r.get("project") or "",
                    "title": short_title(r.get("title"), 80), "title_full": _clean(r.get("title"), 200), "model": _clean(r.get("model"), 80),
                    "role": "review" if r.get("role") == "review" else "build", "started_at": r.get("started_at")})
    mx = snap.get("max")
    return {"max": mx if isinstance(mx, int) and not isinstance(mx, bool) else 0, "busy": len(out),
            "waiting": snap.get("waiting") if isinstance(snap.get("waiting"), int) else 0, "runs": out}


def slot_of(snapshot, chief_project):
    """``{thread_id: slot number}`` for the live runs (same numbering as ``slots``)."""
    runs = [r for r in ((snapshot or {}).get("runs") or []) if isinstance(r, dict) and r.get("project") != chief_project]
    return {r.get("thread_id"): i for i, r in enumerate(runs, 1)}


# ------------------------------------------------------------------ setup (leading as the proposed way)

def budget_override():
    raw = _kv(BUDGET_KEY)
    try:
        v = int(raw) if raw is not None else None
    except ValueError:
        return None
    return v if v is not None and 0 <= v <= 1000 else None


def set_budget(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1000:
        raise Invalid("the daily budget must be a whole number from 0 to 1000")
    _kv_set(BUDGET_KEY, value)
    return value


def setup_state():
    raw = _kv(SETUP_KEY)
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def mark_setup(mode, by, now=None):
    ts = time.time() if now is None else now
    _kv_set(SETUP_KEY, json.dumps({"mode": mode, "by": _clean(by, 64), "at": store.iso(ts)}))
