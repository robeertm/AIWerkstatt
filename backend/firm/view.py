"""Company view (``GET /api/firm``, entry F1): one read-only snapshot for the org chart.

Pure functions, standard library only: the web app hands in the pool snapshot, the service register
entries and a few lookups, the tests hand in plain dictionaries. Nothing here touches Flask, Docker or
the database.

The answer (``firm-view/1``, fields only additive):

    chief        {state, mode, model, last_run, open_questions}     "not_set_up" until the Chief exists (entry C1)
    departments  [{id: build|review, reports_to, total, busy, idle, tiles: [...]}]
    services     [{name, title, purpose, state, last_run, next_run, stale, off, detail, reports_to}]
    pool         {max, active, waiting}
    content      false for a role that may not see anything (guest): then departments and services are empty

A tile is one worker slot: ``{state: "busy", thread_id, title, project, model, started_at}`` or
``{state: "idle"}``. A pool without a limit has no idle tiles (there is no fixed number of slots to draw).
Display names come out as plain text: a service without a title is named after its slug, a task without a title
is "Untitled task"; raw identifiers stay in ``name`` / ``thread_id`` for the links and the kill switch only.
"""
from .titles import short_title

FORMAT = "firm-view/1"
CONTENT_ROLES = ("admin", "member")
DEPARTMENTS = ("build", "review")
TILES_MAX = 24            # the page never draws more slots than this (a pool of hundreds is not an org chart)
TITLE_MAX = 80


def _int(v, default=0):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else default


def humanize(name):
    """``firm-worker`` -> ``Firm worker``: the fallback for a service that never announced a title."""
    words = str(name or "").replace("_", "-").replace("-", " ").split()
    return " ".join(words).capitalize() if words else ""


def chief_card(state=None):
    """The Chief card. Before entry C1 there is no Chief: ``not_set_up`` with empty fields."""
    base = {"state": "not_set_up", "mode": None, "model": None, "last_run": None, "open_questions": 0}
    if isinstance(state, dict):
        base.update({k: state[k] for k in ("mode", "model", "last_run") if k in state})
        base["open_questions"] = _int(state.get("open_questions"))
        base["state"] = str(state.get("state") or "set_up")
    return base


def _tile(run, project_name):
    full = " ".join(str(run.get("title") or "").split())
    title = short_title(full, TITLE_MAX) or None
    return {"state": "busy", "thread_id": run.get("thread_id"), "title": title,
            "title_full": full if full and full != title else None,
            "project": project_name(run.get("project")) or None, "model": run.get("model") or None,
            "started_at": run.get("started_at") or None}


def _department(dept, runs, total, project_name, shared_with=0):
    """``shared_with``: runs of the other department that occupy slots of this one (a pool without reserved
    reviewer slots: a reviewer takes a builder slot)."""
    mine = [r for r in runs if (r.get("role") == "review") == (dept == "review")]
    tiles = [_tile(r, project_name) for r in mine]
    free = None if total is None else max(0, total - len(mine) - shared_with)
    if free:
        tiles += [{"state": "idle"} for _ in range(free)]
    return {"id": dept, "reports_to": "chief", "total": total, "busy": len(mine), "idle": free,
            "tiles": tiles[:TILES_MAX], "more": max(0, len(tiles) - TILES_MAX)}


def slot_totals(snap):
    """(build, review) slots from a pool snapshot; ``None`` = no fixed number (unlimited pool)."""
    cap = snap.get("active") if snap.get("active") is not None else (snap.get("max") or None)
    if not cap:
        return None, None
    review = min(_int(snap.get("review_slots")), cap)
    return cap - review, review


def service_row(e):
    """One register entry for the page: plain names, no database fields."""
    title = str(e.get("title") or "").strip() or humanize(e.get("name"))
    state = "off" if e.get("off") else str(e.get("state") or "idle")
    return {"name": e.get("name"), "title": title, "purpose": str(e.get("purpose") or "").strip(),
            "state": state, "last_run": e.get("last_run"), "next_run": e.get("next_run"),
            "stale": bool(e.get("stale")), "off": bool(e.get("off")), "detail": str(e.get("detail") or ""),
            "reports_to": "chief"}


def build(snap, services, role="admin", project_name=None, chief=None, can_control=False):
    """Assemble the snapshot. ``snap`` = ``Orchestrator.pool_snapshot()``, ``services`` = ``register.entries()``
    (or ``[]`` while the register area is off), ``project_name`` maps a project slug to its display name."""
    project_name = project_name or (lambda slug: None)
    snap = snap if isinstance(snap, dict) else {}
    content = role in CONTENT_ROLES
    out = {"format": FORMAT, "content": content, "chief": chief_card(chief if content else None),
           "can_control": bool(can_control and content), "departments": [], "services": [],
           "pool": {"max": None, "active": None, "waiting": 0}}
    if not content:
        return out
    runs = [r for r in snap.get("runs") or [] if isinstance(r, dict)]
    build_total, review_total = slot_totals(snap)
    shared = bool(review_total == 0 and build_total)      # no reserved reviewer slots
    reviewers = sum(1 for r in runs if r.get("role") == "review")
    out["departments"] = [_department("build", runs, build_total, project_name, shared_with=reviewers if shared else 0),
                          _department("review", runs, review_total, project_name)]
    out["services"] = [service_row(e) for e in services or []]
    out["pool"] = {"max": snap.get("max") or None, "active": snap.get("active"), "waiting": _int(snap.get("waiting"))}
    return out
