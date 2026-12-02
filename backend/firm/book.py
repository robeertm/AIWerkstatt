"""Decision register and request book of the company core (tables ``decisions``, ``requests``,
``book_proposals``; docs/firm-book.md).

* **Decisions** are what was decided and why, one entry per ``key`` (for example ``repo#12``): topic,
  state (``approved``, ``running``, ``declined``, ``done``, ``info``), text, source, author. A later
  write with the same key replaces the entry (``revision`` counts, every change is an audit line).
* **Requests** are what a person asked for: the wording, the project, a state that only moves along
  allowed steps, links to tasks and plans. A request is **accepted only after it was published and
  with an acceptance proof**; without the proof the answer is 409 ("done" is not a state anyone can
  claim alone). There is exactly one write path for the state: ``set_request_state``.
* **Proposals** are how a coordinator (and later the chief) suggests a change. A proposal changes
  nothing until an admin approves it; approving applies it through the same functions as a direct
  write.
* **Deadline watch** (``check_deadlines``, run by the ``firm`` worker): a request that waits too long
  produces ONE bundled event (``book.deadlines``) per round, and the same request is mentioned again
  only after the reminder pause. Never one message per request, never a steady stream.

Standard library only. Every function is a no-op or refuses while the ``book`` area is off (the web
routes answer 404 before they get here).
"""
import json
import os
import re
import time

from . import audit, events, store, switches

DECISION_STATES = ("approved", "running", "declined", "done", "info")
REQUEST_STATES = ("open", "planned", "in_progress", "waiting_for_human", "published", "accepted", "dropped")

# Allowed next states. The same state again is always allowed (text or links changed) except for
# ``accepted``, which is final.
DECISION_NEXT = {
    "approved": ("running", "done", "declined", "info"),
    "running": ("approved", "done", "declined", "info"),
    "declined": ("approved", "info"),
    "done": ("info",),
    "info": ("approved", "running", "declined", "done"),
}
REQUEST_NEXT = {
    "open": ("planned", "in_progress", "waiting_for_human", "dropped"),
    "planned": ("open", "in_progress", "waiting_for_human", "dropped"),
    "in_progress": ("planned", "waiting_for_human", "published", "dropped"),
    "waiting_for_human": ("open", "planned", "in_progress", "dropped"),
    "published": ("accepted", "in_progress", "dropped"),
    "accepted": (),
    "dropped": ("open",),
}
OPEN_REQUEST_STATES = ("open", "planned", "in_progress", "waiting_for_human", "published")

PROPOSAL_KINDS = ("decision", "request", "request_status")
PROPOSAL_PENDING_MAX = 50

TOPIC_MAX, TEXT_MAX, QUOTE_MAX, PROOF_MAX, SOURCE_MAX, WAITING_MAX = 120, 4000, 2000, 1000, 80, 300
LIST_MAX = 200

# Deadlines (hours) for the watch. A request in one of these situations is "due".
WAIT_HUMAN_H = 24        # waiting for a human longer than this
OPEN_H = 24              # still open (nobody picked it up) longer than this
PUBLISHED_H = 72         # published but not accepted longer than this
STALLED_H = 24 * 7       # planned or in progress without any change for this long
REMIND_H = 24            # the same request is mentioned again only after this pause
BUNDLE_MAX = 50          # entries listed in one bundled event

_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:#@/-]{0,119}$")
_PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
_SOURCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:#@/ -]{0,%d}$" % (SOURCE_MAX - 1))
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class Invalid(ValueError):
    """The input is wrong (HTTP 400)."""


class Conflict(Exception):
    """The input is fine but the current state does not allow it (HTTP 409)."""


class NotFound(LookupError):
    """No such entry (HTTP 404)."""


def enabled():
    return switches.enabled("book")


def _need_enabled():
    if not enabled():
        raise Conflict("the decision register and request book are switched off")


# ------------------------------------------------------------------ input checks

def _text(v, label, limit, required=True):
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise Invalid("%s must be text" % label)
    v = _CTRL.sub("", v).strip()
    if required and not v:
        raise Invalid("%s must not be empty" % label)
    if len(v) > limit:
        raise Invalid("%s is longer than %d characters" % (label, limit))
    return v


def _choice(v, label, allowed):
    if not isinstance(v, str) or v not in allowed:
        raise Invalid("%s must be one of %s" % (label, ", ".join(allowed)))
    return v


def _key(v):
    if not isinstance(v, str) or not _KEY.match(v.strip()):
        raise Invalid("key must be 1-120 characters: letters, digits and _ . : # @ / -")
    return v.strip()


def _project(v):
    v = _text(v, "project", 80, required=False)
    if v and not _PROJECT.match(v):
        raise Invalid("project must be a short name: letters, digits, _ . -")
    return v


def _source(v, default):
    v = _text(v, "source", SOURCE_MAX, required=False)
    if not v:
        return default
    if not _SOURCE.match(v):
        raise Invalid("source may only contain letters, digits and _ . : # @ / - and spaces")
    return v


def _refs(v):
    """Links to tasks (whole numbers) and plans (short names)."""
    if v is None:
        return {"tasks": [], "plans": []}
    if not isinstance(v, dict):
        raise Invalid("refs must be an object with tasks and plans")
    tasks, plans = v.get("tasks") or [], v.get("plans") or []
    if not isinstance(tasks, list) or not isinstance(plans, list) or len(tasks) > 50 or len(plans) > 50:
        raise Invalid("refs.tasks and refs.plans must be lists of at most 50 entries")
    t = []
    for x in tasks:
        if isinstance(x, bool) or not isinstance(x, int) or x < 1:
            raise Invalid("refs.tasks must be whole numbers")
        if x not in t:
            t.append(x)
    p = []
    for x in plans:
        if not isinstance(x, str) or not _KEY.match(x.strip()):
            raise Invalid("refs.plans must be short names")
        if x.strip() not in p:
            p.append(x.strip())
    return {"tasks": t, "plans": p}


def _merge_refs(old, new):
    return {"tasks": list(old.get("tasks", [])) + [x for x in new["tasks"] if x not in old.get("tasks", [])],
            "plans": list(old.get("plans", [])) + [x for x in new["plans"] if x not in old.get("plans", [])]}


def author_slug(name):
    """An audit-safe actor name (letters, digits and _ . : @ / -) for any display name."""
    s = re.sub(r"[^A-Za-z0-9_.:@/-]+", "_", str(name or "").strip()) or "unknown"
    return s[:50] if s[0].isalnum() else ("u" + s)[:50]


def _audit(author, action, target, detail=""):
    try:
        audit.append(author_slug(author), action, target, detail)
    except Exception:   # the audit is a record, it must never turn a saved entry into an error
        pass


def _event(kind, payload):
    try:
        events.emit(kind, payload)
    except Exception:
        pass


# ------------------------------------------------------------------ decisions

def _decision(r):
    d = dict(r)
    d["next"] = list(DECISION_NEXT.get(d["state"], ()))
    return d


def validate_decision(data):
    if not isinstance(data, dict):
        raise Invalid("expected a JSON object")
    return {"topic": _text(data.get("topic"), "topic", TOPIC_MAX),
            "key": _key(data.get("key")),
            "state": _choice(data.get("state", "approved"), "state", DECISION_STATES),
            "text": _text(data.get("text"), "text", TEXT_MAX),
            "source": _source(data.get("source"), "")}


def set_decision(data, author, source_default="admin", now=None):
    """Create the entry for ``key`` or replace it. Returns (decision, created)."""
    _need_enabled()
    v = validate_decision(data)
    v["source"] = v["source"] or source_default
    ts = store.iso(time.time() if now is None else now)
    with store.tx() as c:
        old = c.execute("SELECT * FROM decisions WHERE key=?", (v["key"],)).fetchone()
        if old is None:
            cur = c.execute("INSERT INTO decisions (topic, key, state, text, source, author, revision, created, updated) "
                            "VALUES (?,?,?,?,?,?,1,?,?)",
                            (v["topic"], v["key"], v["state"], v["text"], v["source"], author, ts, ts))
            did, created = cur.lastrowid, True
        else:
            if v["state"] != old["state"] and v["state"] not in DECISION_NEXT[old["state"]]:
                raise Conflict("a decision cannot go from %s to %s" % (old["state"], v["state"]))
            c.execute("UPDATE decisions SET topic=?, state=?, text=?, source=?, author=?, revision=revision+1, updated=? "
                      "WHERE id=?", (v["topic"], v["state"], v["text"], v["source"], author, ts, old["id"]))
            did, created = old["id"], False
        row = c.execute("SELECT * FROM decisions WHERE id=?", (did,)).fetchone()
    _audit(author, "book.decision.set", v["key"], {"state": v["state"], "revision": row["revision"]})
    _event("book.decision.set", {"id": did, "key": v["key"], "state": v["state"], "created": created})
    return _decision(row), created


def get_decision(did):
    r = store.query_one("SELECT * FROM decisions WHERE id=?", (int(did),))
    if r is None:
        raise NotFound("no such decision")
    return _decision(r)


def _like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def list_decisions(state=None, topic=None, q=None, limit=100, offset=0):
    where, args = [], []
    if state:
        where.append("state=?"); args.append(_choice(state, "state", DECISION_STATES))
    if topic:
        where.append("topic=?"); args.append(topic)
    if q:
        where.append("(topic LIKE ? ESCAPE '\\' OR key LIKE ? ESCAPE '\\' OR text LIKE ? ESCAPE '\\')")
        args += [_like(q)] * 3
    w = (" WHERE " + " AND ".join(where)) if where else ""
    limit, offset = max(1, min(int(limit), LIST_MAX)), max(0, int(offset))
    total = store.query_one("SELECT COUNT(*) AS n FROM decisions" + w, args)["n"]
    rows = store.query_all("SELECT * FROM decisions%s ORDER BY updated DESC, id DESC LIMIT ? OFFSET ?" % w,
                           args + [limit, offset])
    topics = [r[0] for r in store.query_all("SELECT DISTINCT topic FROM decisions ORDER BY topic")]
    return {"decisions": [_decision(r) for r in rows], "total": total, "topics": topics,
            "states": list(DECISION_STATES)}


# ------------------------------------------------------------------ requests

def _request(r):
    d = dict(r)
    try:
        d["refs"] = json.loads(d.get("refs") or "{}")
    except ValueError:
        d["refs"] = {}
    d["refs"].setdefault("tasks", [])
    d["refs"].setdefault("plans", [])
    d["next"] = list(REQUEST_NEXT.get(d["state"], ()))
    d["open"] = d["state"] in OPEN_REQUEST_STATES
    d.pop("last_reminded", None)
    return d


def validate_request(data):
    if not isinstance(data, dict):
        raise Invalid("expected a JSON object")
    return {"quote": _text(data.get("quote"), "quote", QUOTE_MAX),
            "project": _project(data.get("project")),
            "refs": _refs(data.get("refs")),
            "source": _source(data.get("source"), "")}


def create_request(data, author, source_default="admin", now=None):
    _need_enabled()
    v = validate_request(data)
    ts = store.iso(time.time() if now is None else now)
    with store.tx() as c:
        cur = c.execute("INSERT INTO requests (quote, project, state, refs, source, author, created, updated, state_since) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (v["quote"], v["project"], "open", json.dumps(v["refs"]), v["source"] or source_default,
                         author, ts, ts, ts))
        row = c.execute("SELECT * FROM requests WHERE id=?", (cur.lastrowid,)).fetchone()
    _audit(author, "book.request.create", "R-%d" % row["id"], {"project": v["project"]})
    _event("book.request.created", {"id": row["id"], "project": v["project"]})
    return _request(row)


def validate_status(data):
    if not isinstance(data, dict):
        raise Invalid("expected a JSON object")
    return {"state": _choice(data.get("state"), "state", REQUEST_STATES),
            "proof": _text(data.get("proof", data.get("acceptance_proof")), "proof", PROOF_MAX, required=False),
            "waiting_for": _text(data.get("waiting_for"), "waiting_for", WAITING_MAX, required=False),
            "refs": _refs(data.get("refs")),
            "release": _text(data.get("release"), "release", 120, required=False)}


def set_request_state(rid, data, author, now=None):
    """THE write path for a request's state (and its links). Rules:

    * only the steps in ``REQUEST_NEXT`` (or the same state again) are allowed, otherwise 409;
    * ``accepted`` needs the request to be ``published`` AND a non-empty acceptance proof, otherwise 409;
    * ``waiting_for_human`` needs a short statement of what is awaited;
    * ``accepted`` is final.
    """
    _need_enabled()
    v = validate_status(data)
    ts_f = time.time() if now is None else now
    ts = store.iso(ts_f)
    with store.tx() as c:
        old = c.execute("SELECT * FROM requests WHERE id=?", (int(rid),)).fetchone()
        if old is None:
            raise NotFound("no such request")
        cur, new = old["state"], v["state"]
        if cur == "accepted":
            raise Conflict("an accepted request is final")
        if new != cur and new not in REQUEST_NEXT[cur]:
            raise Conflict("a request cannot go from %s to %s" % (cur, new))
        if new == "accepted" and not v["proof"]:
            raise Conflict("acceptance needs a proof (what was published and how it was checked)")
        if new == "waiting_for_human" and not (v["waiting_for"] or old["waiting_for"]):
            raise Invalid("waiting_for must say what is awaited")
        refs = _merge_refs(json.loads(old["refs"] or "{}"), v["refs"])
        sets = {"state": new, "refs": json.dumps(refs), "updated": ts}
        if new != cur:
            sets["state_since"] = ts
            sets["last_reminded"] = None
        if new == "waiting_for_human":
            sets["waiting_for"] = v["waiting_for"] or old["waiting_for"]
        elif new != cur:
            sets["waiting_for"] = ""
        if new == "published":
            sets["published_at"] = ts
            if v["release"]:
                sets["release"] = v["release"]
        if new == "accepted":
            sets.update(acceptance_proof=v["proof"], accepted_at=ts, accepted_by=author)
        if new == "dropped" and v["proof"]:
            sets["note"] = v["proof"]
        c.execute("UPDATE requests SET %s WHERE id=?" % ", ".join("%s=?" % k for k in sets),
                  list(sets.values()) + [old["id"]])
        row = c.execute("SELECT * FROM requests WHERE id=?", (old["id"],)).fetchone()
    _audit(author, "book.request.state", "R-%d" % row["id"], {"from": cur, "to": new})
    _event("book.request.state", {"id": row["id"], "from": cur, "to": new, "project": row["project"]})
    return _request(row)


def get_request(rid):
    r = store.query_one("SELECT * FROM requests WHERE id=?", (int(rid),))
    if r is None:
        raise NotFound("no such request")
    return _request(r)


def list_requests(state=None, project=None, q=None, only_open=False, limit=100, offset=0):
    where, args = [], []
    if state:
        where.append("state=?"); args.append(_choice(state, "state", REQUEST_STATES))
    if only_open:
        where.append("state IN (%s)" % ",".join("?" * len(OPEN_REQUEST_STATES))); args += OPEN_REQUEST_STATES
    if project:
        where.append("project=?"); args.append(project)
    if q:
        like = _like(q)
        m = re.fullmatch(r"[Rr]-(\d+)", q.strip())
        if m:
            where.append("id=?"); args.append(int(m.group(1)))
        else:
            where.append("(quote LIKE ? ESCAPE '\\' OR project LIKE ? ESCAPE '\\' OR acceptance_proof LIKE ? ESCAPE '\\')")
            args += [like] * 3
    w = (" WHERE " + " AND ".join(where)) if where else ""
    limit, offset = max(1, min(int(limit), LIST_MAX)), max(0, int(offset))
    total = store.query_one("SELECT COUNT(*) AS n FROM requests" + w, args)["n"]
    rows = store.query_all("SELECT * FROM requests%s ORDER BY updated DESC, id DESC LIMIT ? OFFSET ?" % w,
                           args + [limit, offset])
    counts = {r["state"]: r["n"] for r in store.query_all("SELECT state, COUNT(*) AS n FROM requests GROUP BY state")}
    projects = [r[0] for r in store.query_all("SELECT DISTINCT project FROM requests WHERE project<>'' ORDER BY project")]
    return {"requests": [_request(r) for r in rows], "total": total, "counts": counts, "projects": projects,
            "states": list(REQUEST_STATES)}


# ------------------------------------------------------------------ proposals

def _proposal(r):
    d = dict(r)
    d["payload"] = json.loads(d["payload"] or "{}")
    return d


def propose(kind, payload, proposer, now=None):
    """A coordinator suggests a change; nothing happens until an admin approves it."""
    _need_enabled()
    kind = _choice(kind, "kind", PROPOSAL_KINDS)
    if not isinstance(payload, dict):
        raise Invalid("payload must be an object")
    if kind == "decision":
        validate_decision(payload)
    elif kind == "request":
        validate_request(payload)
    else:
        rid = payload.get("id")
        if isinstance(rid, bool) or not isinstance(rid, int) or rid < 1:
            raise Invalid("payload.id must be the number of a request")
        validate_status(payload)
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(body.encode("utf-8")) > 16 * 1024:
        raise Invalid("proposal is larger than 16 KB")
    ts = store.iso(time.time() if now is None else now)
    with store.tx() as c:
        if c.execute("SELECT COUNT(*) FROM book_proposals WHERE state='pending'").fetchone()[0] >= PROPOSAL_PENDING_MAX:
            raise Conflict("too many open proposals; an admin has to decide on some first")
        cur = c.execute("INSERT INTO book_proposals (kind, payload, state, proposed_by, created) VALUES (?,?,?,?,?)",
                        (kind, body, "pending", proposer, ts))
        row = c.execute("SELECT * FROM book_proposals WHERE id=?", (cur.lastrowid,)).fetchone()
    _audit(proposer, "book.proposal.create", "P-%d" % row["id"], {"kind": kind})
    _event("book.proposal.created", {"id": row["id"], "kind": kind})
    return _proposal(row)


def list_proposals(state="pending", limit=100):
    if state and state not in ("pending", "applied", "rejected"):
        raise Invalid("state must be pending, applied or rejected")
    limit = max(1, min(int(limit), LIST_MAX))
    if state:
        rows = store.query_all("SELECT * FROM book_proposals WHERE state=? ORDER BY id DESC LIMIT ?", (state, limit))
    else:
        rows = store.query_all("SELECT * FROM book_proposals ORDER BY id DESC LIMIT ?", (limit,))
    return [_proposal(r) for r in rows]


def decide_proposal(pid, approve, admin, now=None):
    """Approve (applies it through the normal write path as the admin) or reject. Returns the proposal.
    A proposal that cannot be applied now (the state moved on) stays pending and the error is raised."""
    _need_enabled()
    row = store.query_one("SELECT * FROM book_proposals WHERE id=?", (int(pid),))
    if row is None:
        raise NotFound("no such proposal")
    if row["state"] != "pending":
        raise Conflict("this proposal was decided already (%s)" % row["state"])
    p = _proposal(row)
    result = ""
    if approve:
        src = "proposal:P-%d" % p["id"]
        if p["kind"] == "decision":
            d, _ = set_decision(dict(p["payload"], source=p["payload"].get("source") or src), admin, now=now)
            result = "decision %s" % d["key"]
        elif p["kind"] == "request":
            r = create_request(dict(p["payload"], source=p["payload"].get("source") or src), admin, now=now)
            result = "request R-%d" % r["id"]
        else:
            r = set_request_state(p["payload"]["id"], p["payload"], admin, now=now)
            result = "request R-%d is now %s" % (r["id"], r["state"])
    ts = store.iso(time.time() if now is None else now)
    new = "applied" if approve else "rejected"
    with store.tx() as c:
        n = c.execute("UPDATE book_proposals SET state=?, decided_by=?, decided_at=?, result=? "
                      "WHERE id=? AND state='pending'", (new, admin, ts, result, p["id"])).rowcount
        if n != 1:
            raise Conflict("this proposal was decided at the same time by someone else")
        row = c.execute("SELECT * FROM book_proposals WHERE id=?", (p["id"],)).fetchone()
    _audit(admin, "book.proposal.%s" % ("approve" if approve else "reject"), "P-%d" % p["id"], result)
    return _proposal(row)


# ------------------------------------------------------------------ deadline watch

def _epoch(iso):
    import calendar
    try:
        return calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def remind_hours():
    try:
        return max(1.0, float(os.environ.get("AIWERKSTATT_FIRM_BOOK_REMIND_H", REMIND_H)))
    except ValueError:
        return float(REMIND_H)


def _due_reason(r, now):
    """Why a request is overdue (a short code), or None."""
    since = _epoch(r["state_since"]) or _epoch(r["created"]) or now
    age_h = (now - since) / 3600.0
    s = r["state"]
    if s == "waiting_for_human" and age_h >= WAIT_HUMAN_H:
        return "waiting_for_human"
    if s == "open" and age_h >= OPEN_H:
        return "unanswered"
    if s == "published" and age_h >= PUBLISHED_H:
        return "awaiting_acceptance"
    if s in ("planned", "in_progress") and age_h >= STALLED_H:
        return "stalled"
    return None


def due_requests(now=None):
    """Read-only list of the open requests that are overdue right now: [(request, reason code)] (night report)."""
    if not enabled():
        return []
    t = time.time() if now is None else now
    rows = store.query_all("SELECT * FROM requests WHERE state IN (%s) ORDER BY id" %
                           ",".join("?" * len(OPEN_REQUEST_STATES)), OPEN_REQUEST_STATES)
    return [(_request(r), reason) for r in rows for reason in [_due_reason(r, t)] if reason]


def check_deadlines(now=None):
    """One round of the watch. Collects every overdue request that was not mentioned within the reminder
    pause and emits ONE bundled event ``book.deadlines`` (at most ``BUNDLE_MAX`` entries listed, the rest only
    counted). Returns a one-line summary for the service register."""
    if not enabled():
        return "off"
    t = time.time() if now is None else now
    pause = remind_hours() * 3600.0
    ts = store.iso(t)
    with store.tx() as c:
        due = []
        for r in c.execute("SELECT * FROM requests WHERE state IN (%s) ORDER BY id" %
                           ",".join("?" * len(OPEN_REQUEST_STATES)), OPEN_REQUEST_STATES).fetchall():
            reason = _due_reason(r, t)
            if not reason:
                continue
            last = _epoch(r["last_reminded"]) if r["last_reminded"] else None
            if last is not None and t - last < pause:
                continue
            due.append((r, reason))
        if not due:
            return "nothing overdue"
        c.executemany("UPDATE requests SET last_reminded=? WHERE id=?", [(ts, r["id"]) for r, _ in due])
    items = [{"id": r["id"], "project": r["project"], "state": r["state"], "reason": reason,
              "since": r["state_since"], "quote": r["quote"][:120]} for r, reason in due[:BUNDLE_MAX]]
    sent = None
    try:
        sent = events.emit("book.deadlines", {"count": len(due), "items": items, "more": max(0, len(due) - BUNDLE_MAX)})
    finally:
        if sent is None:   # nothing was delivered (event bus off or failing): mention them again next round
            with store.tx() as c:
                c.executemany("UPDATE requests SET last_reminded=NULL WHERE id=?", [(r["id"],) for r, _ in due])
    if sent is None:
        return "%d overdue, no event sent (event bus off)" % len(due)
    return "%d overdue, bundled in one event" % len(due)
