"""Events to the Chief, the daily handover and lesson proposals (company entry C4, docs/chief-events.md).

Three small parts, all behind the Chief area switch (``AIWERKSTATT_FIRM`` + ``AIWERKSTATT_FIRM_CHIEF``):

* ``report(kind, payload, key=None)`` is the ONE function every source uses to tell the Chief something. It
  de-duplicates (the same key inside the window = one event, the repeats are only counted) and then puts the
  event on the company bus; the Chief worker collects it from there (``firm.chief.collect``). A source never
  imports anything of the Chief: a later source (release train, issue watch, update watch, night report) calls
  ``report`` in a ``try`` block, or just ``events.emit``, and that is all the wiring it needs.
* the daily handover: ``handover_due`` says when the wake "write the handover" is due (default 22:30 local time),
  ``write_handover`` stores what the Chief wrote as ``handover/<day>.md`` in the knowledge store.
* lessons: ``lesson_payload`` checks a lesson the Chief proposes (always only a proposal, an admin takes it over),
  ``save_lesson`` writes it into ``lessons/`` once an admin approved it. After an escalation or a repeated
  event the reporter adds a ``lesson.candidate`` event that tells the Chief a lesson may be worth proposing.

Nothing here raises into a source: a broken reporter never stops a task, a review or a regulator.
"""
import json
import os
import re
import time

from . import events, store, switches, wash

AREA = "chief"
DEDUP_DEFAULT_S = 1800                  # the same key inside 30 minutes is one event
REPEAT_HINT_AT = 3                      # this many occurrences of a key on one day make a lesson candidate
HANDOVER_DEFAULT = "22:30"
HANDOVER_KEY = "chief_handover_day"     # firm_kv: the local day the handover wake was created for
HANDOVER_DIR = "handover"
SECTIONS = ("state", "open", "next")
SECTION_TITLES = {"state": "State", "open": "Open", "next": "Next steps"}
SECTION_MAX = 4000
LESSON_FIELDS = ("rule", "why", "how")
LESSON_MAX = 1500
LESSON_NAME_MAX = 80
TEXT_MAX = 200

# the identity of an event inside its kind, first field present wins (the default dedup key)
IDENTITY = ("key", "thread", "task", "job", "account", "plan", "train", "repo", "project", "reason")

# what is known to report here (name -> kinds). Informational (docs, status); a source needs no entry to report.
SOURCES = {
    "tasks": ("task.done", "task.failed", "task.rework", "task.escalated", "task.gave_up"),
    "review": ("review.result",),
    "regulator": ("quota.regulator", "quota.account"),
    "plans": ("plans.runway", "plans.filed"),
    "stall guard": ("stall.hung",),
    "release train": ("release.train.*",),
    "issue watch": ("issue.*",),
    "update watch": ("update_watch.*",),
    "night report": ("night_report.*",),
    "reporter": ("lesson.candidate",),
}

_KIND = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


class Invalid(ValueError):
    status = 400


class Refused(Exception):
    status = 403


# ------------------------------------------------------------------ settings

def enabled():
    return switches.enabled(AREA)


def _clean(v, n=TEXT_MAX):
    return " ".join(str(v if v is not None else "").split())[:n]


def dedup_s():
    try:
        v = int(os.environ.get("AIWERKSTATT_CHIEF_DEDUP_S", DEDUP_DEFAULT_S))
    except (TypeError, ValueError):
        v = DEDUP_DEFAULT_S
    return max(0, min(v, 86400))


def local_day(ts=None):
    return time.strftime("%Y-%m-%d", time.localtime(time.time() if ts is None else ts))


def handover_time():
    """``(hour, minute)`` of the handover wake (``AIWERKSTATT_CHIEF_HANDOVER_TIME`` = ``HH:MM``, default 22:30)."""
    raw = os.environ.get("AIWERKSTATT_CHIEF_HANDOVER_TIME", HANDOVER_DEFAULT).strip() or HANDOVER_DEFAULT
    m = re.match(r"^(\d{1,2}):(\d{2})$", raw)
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return int(m.group(1)), int(m.group(2))
    return 22, 30


# ------------------------------------------------------------------ the reporter

def _identity(kind, payload):
    for f in IDENTITY:
        v = payload.get(f)
        if v not in (None, "", [], {}):
            return "%s=%s" % (f, _clean(v, 80))
    return ""


def make_key(kind, payload):
    """The default dedup key: the kind plus the identity of the thing it is about."""
    return "%s|%s" % (kind, _identity(kind, payload or {}))


def report(kind, payload=None, key=None, now=None):
    """Tell the Chief something. Returns the event id, or None when nothing was reported (area off, the same key was
    reported inside the window, or anything went wrong: a source is never stopped by this). Repeats are counted;
    the third occurrence of a key on one day (and every escalation) adds a ``lesson.candidate`` event."""
    try:
        return _report(kind, payload, key, now)
    except Exception:   # noqa: BLE001 - reporting must never break a task, a review or a regulator
        return None


def _report(kind, payload, key, now):
    if not enabled() or not events.enabled():
        return None
    if not isinstance(kind, str) or not _KIND.match(kind):
        return None
    payload = dict(payload) if isinstance(payload, dict) else {}
    ts = time.time() if now is None else now
    day = local_day(ts)
    k = _clean(key, 160) if key else make_key(kind, payload)
    window = dedup_s()
    with store.tx() as c:
        r = c.execute("SELECT * FROM chief_event_seen WHERE key=?", (k,)).fetchone()
        if r is None:
            c.execute("INSERT INTO chief_event_seen (key, kind, first_ts, last_ts, count, day, day_count) "
                      "VALUES (?,?,?,?,?,?,?)", (k, kind, ts, ts, 1, day, 1))
            emit_now, day_count, hinted = True, 1, ""
        else:
            day_count = (r["day_count"] + 1) if r["day"] == day else 1
            hinted = r["hint_day"] if r["day"] == day else ""
            emit_now = ts - r["first_ts"] >= window
            if emit_now:
                c.execute("UPDATE chief_event_seen SET first_ts=?, last_ts=?, count=1, day=?, day_count=? WHERE key=?",
                          (ts, ts, day, day_count, k))
            else:
                c.execute("UPDATE chief_event_seen SET last_ts=?, count=count+1, suppressed=suppressed+1, day=?, "
                          "day_count=? WHERE key=?", (ts, day, day_count, k))
        hint = (day_count >= REPEAT_HINT_AT or kind == "task.escalated") and hinted != day
        if hint:
            c.execute("UPDATE chief_event_seen SET hint_day=? WHERE key=?", (day, k))
    eid = None
    if emit_now:
        eid = events.emit(kind, payload, now=ts)
    if hint:
        events.emit("lesson.candidate", {"key": _clean(k, 120), "kind": kind, "count": day_count,
                                         "why": "escalation" if kind == "task.escalated" else "repeated"}, now=ts)
    return eid


def seen(limit=50):
    """The newest dedup rows (for the status and the tests)."""
    return [dict(r) for r in store.query_all("SELECT * FROM chief_event_seen ORDER BY last_ts DESC LIMIT ?",
                                             (max(1, min(int(limit), 500)),))]


def prune(days=7, now=None):
    """Drop dedup rows not touched for ``days`` (the worker runs it with the daily handover check)."""
    ts = time.time() if now is None else now
    with store.tx() as c:
        return c.execute("DELETE FROM chief_event_seen WHERE last_ts < ?", (ts - days * 86400,)).rowcount


# typed helpers: one place for the payload shape of each source (short, no free text from people)

def _base(project, thread, task=None):
    out = {"project": _clean(project, 64), "thread": thread}
    if task is not None:
        out["task"] = task
    return out


def task_done(project, thread, task=None):
    return report("task.done", _base(project, thread, task), key="task.done|%s" % thread)


def task_question(project, thread, task=None, question=""):
    """A slot ended its reply with a question to the Chief (docs/chief-central.md "Questions of a slot")."""
    return report("task.question", dict(_base(project, thread, task), question=_clean(question)),
                  key="task.question|%s|%s" % (thread, task))


def task_failed(project, thread, task=None, reason=""):
    return report("task.failed", dict(_base(project, thread, task), reason=_clean(reason)),
                  key="task.failed|%s" % thread)


def task_gave_up(project, thread, task=None, reason=""):
    return report("task.gave_up", dict(_base(project, thread, task), reason=_clean(reason)),
                  key="task.gave_up|%s" % thread)


def task_rework(project, thread, round_=None, job=None):
    return report("task.rework", dict(_base(project, thread), round=round_, job=job), key="task.rework|%s" % thread)


def task_escalated(project, thread, round_=None, job=None):
    return report("task.escalated", dict(_base(project, thread), round=round_, job=job),
                  key="task.escalated|%s" % thread)


def review_result(project, thread, decision, round_=None, job=None, commit=""):
    return report("review.result", dict(_base(project, thread), decision=_clean(decision, 20), round=round_, job=job,
                                        commit=_clean(commit, 12)), key="review.result|%s|%s" % (job or thread, round_))


def stall_hung(project, thread, task=None, count=None, limit=None):
    return report("stall.hung", dict(_base(project, thread, task), count=count, limit=limit),
                  key="stall.hung|%s" % thread)


def quota_regulator(state, before, reason=""):
    return report("quota.regulator", {"state": _clean(state, 40), "before": _clean(before, 40),
                                      "reason": _clean(reason, 160)}, key="quota.regulator|%s" % _clean(state, 40))


def quota_account(account, state, before="", reason=""):
    return report("quota.account", {"account": _clean(account, 64), "state": _clean(state, 40),
                                    "before": _clean(before, 40), "reason": _clean(reason, 160)},
                  key="quota.account|%s|%s" % (_clean(account, 64), _clean(state, 40)))


# ------------------------------------------------------------------ the daily handover

def handover_due(now, last_day):
    """True when the handover wake is due: local time is past the set time and today was not woken for yet."""
    lt = time.localtime(now)
    h, m = handover_time()
    return (lt.tm_hour, lt.tm_min) >= (h, m) and last_day != local_day(now)


HANDOVER_INSTRUCTION = (
    "Write today's handover now: it is the basis of tomorrow's fresh session. Use `aiw handover --state \"…\" "
    "--open \"…\" --next \"…\"`: State = what happened today and where things stand; Open = unanswered questions, "
    "waiting proposals, tasks that are not finished or not published; Next steps = what you will do first tomorrow. "
    "Short, concrete, no credentials. Write it once, then end your turn.")


def handover_path(day):
    return "%s/%s.md" % (HANDOVER_DIR, day)


def _section(v, name):
    text = str(v or "").strip()
    if not text:
        raise Invalid("the handover needs %s" % SECTION_TITLES[name].lower())
    return text[:SECTION_MAX]


def handover_content(day, parts):
    body = "\n\n".join("## %s\n%s" % (SECTION_TITLES[n], parts[n]) for n in SECTIONS)
    from . import knowledge as kn    # noqa: PLC0415
    return kn.compose(day, "Daily handover of the Chief for %s" % day, "# Handover %s\n\n%s\n" % (day, body), "handover")


def write_handover(state, open_, next_, by="chief", now=None):
    """Store the handover of the local day as ``handover/<day>.md`` (writing it again the same day replaces it).
    Returns the stored document. Raises Invalid for a missing part, Refused for a credential or a switched-off store."""
    from . import knowledge as kn    # noqa: PLC0415
    if not enabled():
        raise Refused("the Chief is switched off")
    if not kn.enabled():
        raise Refused("the knowledge store is switched off")
    parts = {"state": _section(state, "state"), "open": _section(open_, "open"), "next": _section(next_, "next")}
    day = local_day(now)
    try:
        doc = kn.save(path=handover_path(day), content=handover_content(day, parts), by=_clean(by, 40) or "chief")
    except kn.Refused as e:
        raise Refused("the handover holds a credential (%s); it was not saved" % ", ".join(e.rules))
    return {"path": doc["path"], "rev": doc.get("rev"), "day": day}


def handover_state(now=None):
    """What the status shows: the day of the last handover wake and whether today's document exists."""
    day = local_day(now)
    out = {"time": "%02d:%02d" % handover_time(), "today": day, "written": False}
    try:
        from . import knowledge as kn    # noqa: PLC0415
        if kn.enabled():
            kn.get(handover_path(day))
            out["written"] = True
    except Exception:   # noqa: BLE001
        pass
    return out


# ------------------------------------------------------------------ lessons (proposals only)

def lesson_payload(payload):
    """The cleaned payload of a lesson proposal: name, rule, why, how. Raises Invalid for anything missing and for
    a credential. A lesson is never written by the Chief: ``save_lesson`` runs only after an admin approved."""
    if not isinstance(payload, dict):
        raise Invalid("payload must be an object")
    name = _clean(payload.get("name"), LESSON_NAME_MAX)
    if not name:
        raise Invalid("a lesson needs a name")
    out = {"name": name}
    for f in LESSON_FIELDS:
        v = str(payload.get(f) or "").strip()[:LESSON_MAX]
        if not v:
            raise Invalid("a lesson needs %s" % f)
        out[f] = v
    if wash.findings(json.dumps(out, ensure_ascii=False)):
        raise Invalid("a lesson never holds a credential")
    return out


def lesson_body(p):
    return "**Rule:** %s\n\n**Why:** %s\n\n**How to apply:** %s\n" % (p["rule"], p["why"], p["how"])


def save_lesson(payload, by):
    """Write an approved lesson into the knowledge store (the executor calls this for the approving admin)."""
    from . import knowledge as kn    # noqa: PLC0415
    p = lesson_payload(payload)
    if not kn.enabled():
        raise Refused("the knowledge store is switched off")
    try:
        doc = kn.save(kind="lesson", name=p["name"], description=p["rule"][:160], body=lesson_body(p), by=_clean(by, 40))
    except kn.Refused as e:
        raise Refused("the lesson holds a credential (%s)" % ", ".join(e.rules))
    return {"path": doc["path"], "rev": doc.get("rev")}
