"""Capacity view of the company (``GET /api/firm/capacity``, entry F2): slots per department, the quota state of every
provider account, the waiting queue and the remaining time.

Pure functions, standard library only (plus a tiny file for "what was it before the switch"). The web app hands in the
pool snapshot, the review setting and the quota view; the tests hand in plain dictionaries.

The answer (``firm-capacity/1``, fields only additive):

    content      false for a role that may not see anything (guest): then everything else is empty
    can_control  true for an admin session (department switch, priority buttons)
    departments  [{id: build|review, total, busy, idle, on, switchable, reason, runs: [{thread_id, title, project,
                   model, started_at, eta_text}]}]
    pool         {max, active, waiting, waiting_reason, review_slots, queue: [...], waiting_list: [...]}
                 (a queue row is the row of ``/api/pool`` plus ``project_name``, the display name of its project)
    accounts     null for a non-admin or while the quota area is off, else the compact state per account:
                 [{id, name, provider_label, kind, mode, state, stale, actual_pct, target_pct, gap_pct, slots: {...}}]

``on`` of a department: build = the pool starts new work (active slots above 0), review = the review runner is not
``off``. A department can be switched down and up again by an admin with a fresh confirmation; the value before the
switch is remembered so "on" returns to it (``remember`` / ``recall``).
"""
import json
import os

from . import store, view
from .titles import short_title

FORMAT = "firm-capacity/1"
CONTENT_ROLES = ("admin", "member")
DEPARTMENTS = view.DEPARTMENTS
MEMORY_FILE = "capacity.json"
RUNS_MAX = 24
QUEUE_MAX = 100


def _int(v, default=0):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else default


def _run(r, project_name):
    full = " ".join(str(r.get("title") or "").split())
    title = short_title(full, view.TITLE_MAX) or None
    return {"thread_id": r.get("thread_id"), "title": title, "title_full": full if full and full != title else None,
            "project": project_name(r.get("project")) or None, "model": r.get("model") or None,
            "started_at": r.get("started_at") or None, "eta_text": r.get("eta_text") or None}


def department(dept, snap, review_mode, project_name):
    runs = [r for r in snap.get("runs") or [] if isinstance(r, dict)]
    build_total, review_total = view.slot_totals(snap)
    mine = [r for r in runs if (r.get("role") == "review") == (dept == "review")]
    total = review_total if dept == "review" else build_total
    shared = dept == "build" and review_total == 0 and build_total
    shared_with = sum(1 for r in runs if r.get("role") == "review") if shared else 0
    idle = None if total is None else max(0, total - len(mine) - shared_with)
    if dept == "build":
        cap = snap.get("active")
        on = cap is None or cap > 0
        switchable = bool(snap.get("max"))
        reason = None if switchable else "unlimited"
    else:
        on = review_mode != "off"
        switchable = True
        reason = None
    return {"id": dept, "total": total, "busy": len(mine), "idle": idle, "on": bool(on), "switchable": switchable,
            "reason": reason, "runs": [_run(r, project_name) for r in mine[:RUNS_MAX]],
            "more": max(0, len(mine) - RUNS_MAX)}


def account_row(a):
    w, s = a.get("week") or {}, a.get("slots") or {}
    return {"id": a.get("id"), "name": a.get("name"), "provider_label": a.get("provider_label"), "kind": a.get("kind"),
            "mode": a.get("mode"), "state": a.get("state"), "stale": bool(a.get("stale")),
            "actual_pct": w.get("actual_pct"), "target_pct": w.get("target_pct"), "gap_pct": w.get("gap_pct"),
            "slots": {k: s.get(k) for k in ("cap", "target", "max", "busy", "waiting", "reserve", "hand_cap",
                                            "max_concurrent", "enforced")}}


def build(snap, review_mode="off", quota=None, role="admin", project_name=None, can_control=False):
    """Assemble the snapshot. ``snap`` = ``Orchestrator.pool_snapshot()``, ``review_mode`` = the review runner mode,
    ``quota`` = ``quota_accounts.view_all()`` (or ``None`` while the area is off / for a non-admin)."""
    project_name = project_name or (lambda slug: None)
    snap = snap if isinstance(snap, dict) else {}
    content = role in CONTENT_ROLES
    out = {"format": FORMAT, "content": content, "can_control": bool(can_control and content), "departments": [],
           "pool": {"max": None, "active": None, "waiting": 0, "waiting_reason": None, "review_slots": 0,
                    "queue": [], "waiting_list": []},
           "accounts": None}
    if not content:
        return out
    out["departments"] = [department(d, snap, review_mode, project_name) for d in DEPARTMENTS]
    out["pool"] = {"max": snap.get("max") or None, "active": snap.get("active"), "waiting": _int(snap.get("waiting")),
                   "waiting_reason": snap.get("waiting_reason"), "review_slots": _int(snap.get("review_slots")),
                   "queue": [dict(q, project_name=project_name(q.get("slug")) or None)
                             for q in (snap.get("queue") or [])[:QUEUE_MAX] if isinstance(q, dict)],
                   "waiting_list": list(snap.get("waiting_list") or [])[:QUEUE_MAX]}
    if role == "admin" and isinstance(quota, dict):
        out["accounts"] = [account_row(a) for a in quota.get("accounts") or []]
    return out


# ------------------------------------------------------------------ what it was before a department was switched down

def _path():
    return os.path.join(store.data_dir(), MEMORY_FILE)


def _read():
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(dept, value):
    """Keep the value a department had before it was switched down (``build``: active slots, ``review``: mode)."""
    if dept not in DEPARTMENTS:
        raise ValueError("unknown department")
    d = _read()
    d[dept] = value
    os.makedirs(store.data_dir(), exist_ok=True)
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, _path())


def recall(dept, default=None):
    v = _read().get(dept)
    return default if v is None else v
