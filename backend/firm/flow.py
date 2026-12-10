"""Flow view of the company (``GET /api/firm/flow``, entry F2): every request of the book on its way through the stations

    request -> plan -> build -> review -> release -> live -> accepted

Each request shows where it stands, whether it is stuck (red, with a reason in plain words) and **who is on it**:
``human`` (a person has to act), ``chief`` (the Chief agent), ``slot`` (a worker slot, builder or reviewer),
``watch`` (a watcher such as the release train) or ``null`` (nobody, nothing to do, for example finished).

Pure functions, standard library only: the web app hands in the requests of the book, the review flow items, the
tasks the requests link to and the plan states; the tests hand in plain dictionaries. Nothing here touches Flask or
the database. The deadlines are the ones of the deadline watch of the book (``firm.book``), so the page and the
reminders never disagree about "overdue".

The answer (``firm-flow/1``, fields only additive):

    stations   ["request", "plan", "build", "review", "release", "live", "accepted"]
    items      [{id, ref ("R-12"), quote, project, state, since, waiting_for, current, stations: [{id, state}],
                 who, blocked: null | {reason, since, hours}, waiting: null | "slot" | "queue",
                 links: {tasks: [{id, title}], plans: [name], releases: bool}}]
    counts     {total, blocked, human, chief, slot, watch}
    content    false for a role that may not see anything: then ``items`` is empty

Station state: ``done``, ``current``, ``blocked`` (the current station, stuck) or ``todo``.
"""
import time

from . import book, store
from .titles import short_title

FORMAT = "firm-flow/1"
STATIONS = ("request", "plan", "build", "review", "release", "live", "accepted")
WHO = ("human", "chief", "slot", "watch")
CONTENT_ROLES = ("admin", "member")
QUOTE_SHOW = 160
RECENT_ACCEPTED_S = 7 * 86400        # an accepted request stays on the page this long
ITEMS_MAX = 200
TASKS_SHOWN = 6
HOUR = 3600


def _epoch(iso):
    return book._epoch(iso)


def _hours(since, now):
    return max(0, int((now - since) // HOUR)) if since else 0


def _task_ids(refs):
    out = []
    for t in (refs or {}).get("tasks") or []:
        if isinstance(t, int) and not isinstance(t, bool) and t not in out:
            out.append(t)
    return out


def _rank(stage):
    """How far a review flow stage is along the stations (build 2 ... live 5)."""
    return {"plan": 2, "build": 2, "rework": 2, "review": 3, "release": 4, "live": 5}.get(stage, 2)


def _task_view(tid, tasks, review):
    t = tasks.get(tid) or {}
    return {"id": tid, "title": short_title(t.get("title"), 80) or None,
            "status": t.get("status"), "flow": review.get(tid)}


def position(r, tvs, plans):
    """(station index, who, waiting, reason) of one request from its book state and what it links to.

    ``reason`` is only set for a request that is stuck by its nature; the deadline rules come on top in ``item``.
    """
    st = r["state"]
    refs = r.get("refs") or {}
    plan_states = [plans.get(p) for p in refs.get("plans") or []]
    flows = [tv["flow"] for tv in tvs if tv.get("flow")]
    has_tasks = bool(tvs)
    if st == "accepted":
        return 6, None, None, None
    if st == "published":
        return 6, "human", None, None            # released and live: waiting for the acceptance proof
    if flows:
        top = max(flows, key=lambda f: 9 if f.get("stage") == "escalated" else _rank(f.get("stage")))
        stage = top.get("stage")
        i = _rank(stage)
        if stage == "escalated":
            return 3, "human", None, "review_escalated"
        if stage in ("review",):
            return i, "slot", ("slot" if not top.get("working") else None), None
        if stage in ("release",):
            return i, "watch", None, None
        if stage == "live":
            return i, "watch", None, None
        # plan (queued) / build / rework
        if top.get("waiting") and not top.get("working"):
            return 2, "slot", "queue", None
        return 2, "slot", None, None
    if has_tasks:
        statuses = [tv.get("status") for tv in tvs]
        if any(s == "failed" for s in statuses) and not any(s in ("running", "queued", "retrying") for s in statuses):
            return 2, "human", None, "task_failed"
        if any(s in ("running", "retrying") for s in statuses):
            return 2, "slot", None, None
        if any(s == "queued" for s in statuses):
            return 2, "slot", "queue", None
        if statuses and all(s in ("done", "cancelled") for s in statuses) and st == "in_progress":
            return 2, "chief", None, None        # all tasks finished, nobody moved the request on
        return 2, "slot", None, None
    if refs.get("plans"):
        if any(s in ("paused", "withdrawn") for s in plan_states):
            return 1, "human", None, "plan_paused"
        if plan_states and all(s == "draft" for s in plan_states):
            return 1, "human", None, "plan_unapproved"
        return 1, "watch", None, None            # approved plan: the plan worker files the entries
    return 1, "chief", None, None          # nothing linked yet: the Chief picks it up


def _blocked(r, reason, now):
    """The stuck reason of a request: the nature of its position first, then the deadlines of the book."""
    st = r["state"]
    since = _epoch(r.get("state_since"))
    age = (now - since) if since else 0
    if st == "waiting_for_human":
        return "waiting_for_human", since
    if reason:
        return reason, since
    if st == "open" and age > book.OPEN_H * HOUR:
        return "nobody_picked_up", since
    if st == "published" and age > book.PUBLISHED_H * HOUR:
        return "acceptance_overdue", since
    if st in ("planned", "in_progress"):
        upd = _epoch(r.get("updated")) or since
        if upd and now - upd > book.STALLED_H * HOUR:
            return "stalled", upd
    return None, None


def item(r, tasks, review, plans, project_name, now):
    st = r["state"]
    tvs = [_task_view(t, tasks, review) for t in _task_ids(r.get("refs"))]
    idx, who, waiting, reason = position(r, tvs, plans)
    if st == "waiting_for_human":
        who = "human"
    br, bsince = _blocked(r, reason, now)
    if br in ("nobody_picked_up", "stalled") and who is None:
        who = "chief"
    if br == "acceptance_overdue":
        who = "human"
    blocked = {"reason": br, "since": store_iso(bsince), "hours": _hours(bsince, now)} if br else None
    stations = []
    for i, sid in enumerate(STATIONS):
        if st == "accepted" or i < idx:
            state = "done"
        elif i == idx:
            state = "blocked" if blocked else "current"
        else:
            state = "todo"
        stations.append({"id": sid, "state": state})
    shown = tvs[:TASKS_SHOWN]
    return {"id": r["id"], "ref": "R-%d" % r["id"], "quote": " ".join(str(r.get("quote") or "").split())[:QUOTE_SHOW],
            "project": (project_name(r.get("project")) or "") if r.get("project") else "",
            "state": st, "since": r.get("state_since"), "waiting_for": r.get("waiting_for") or "",
            "current": STATIONS[idx] if st != "accepted" else "accepted",
            "stations": stations, "who": None if st == "accepted" else who, "blocked": blocked,
            "waiting": waiting if not blocked else None,
            "links": {"tasks": [{"id": t["id"], "title": t["title"]} for t in shown], "tasks_more": max(0, len(tvs) - len(shown)),
                      "plans": list((r.get("refs") or {}).get("plans") or []),
                      "releases": st in ("published", "accepted") or idx >= 4}}


def store_iso(ts):
    return store.iso(ts) if ts else None


def _sort_key(it):
    # stuck first (longest first), then by how far along; accepted last, newest first
    if it["state"] == "accepted":
        return (2, 0, -it["id"])
    if it["blocked"]:
        return (0, -(it["blocked"]["hours"]), -it["id"])
    return (1, 0, -it["id"])


def build(requests, tasks=None, review=None, plans=None, role="admin", project_name=None, now=None):
    """Assemble the snapshot. ``requests`` = request rows of the book (``book.list_requests(...)["requests"]``),
    ``tasks`` = {thread id: {title, status}}, ``review`` = {thread id: review flow item}, ``plans`` = {plan name: state}."""
    now = time.time() if now is None else now
    project_name = project_name or (lambda slug: slug)
    out = {"format": FORMAT, "content": role in CONTENT_ROLES, "stations": list(STATIONS), "items": [],
           "counts": {"total": 0, "blocked": 0, "human": 0, "chief": 0, "slot": 0, "watch": 0}}
    if not out["content"]:
        return out
    tasks, review, plans = tasks or {}, review or {}, plans or {}
    items = []
    for r in requests or []:
        if r.get("state") == "dropped":
            continue
        if r.get("state") == "accepted":
            at = _epoch(r.get("accepted_at")) or _epoch(r.get("updated"))
            if not at or now - at > RECENT_ACCEPTED_S:
                continue
        items.append(item(r, tasks, review, plans, project_name, now))
    items.sort(key=_sort_key)
    items = items[:ITEMS_MAX]
    c = out["counts"]
    c["total"] = len(items)
    for it in items:
        if it["blocked"]:
            c["blocked"] += 1
        if it["who"] in WHO and it["state"] != "accepted":
            c[it["who"]] += 1
    out["items"] = items
    return out
