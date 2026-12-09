"""Update guard: no in-app update while agent runs are working.

Three phases, kept in one small JSON file on the data volume (so they survive the restart of the web container):

- none     normal operation.
- drain    "Update after current tasks": new runs wait in the queue (nothing is dropped), runs that already work
           finish, and as soon as no runner is alive the update starts by itself. An admin can cancel it.
- install  the updater sidecar works. New runs keep waiting until it reports a result (``.update/last-result`` in the
           install folder, read through the updater container), until a new web process with another version starts,
           or at the latest after ``AIWERKSTATT_UPDATE_HOLD_MAX_S`` (default one hour) — a hold never outlives a lost
           updater.

"Working" means a live runner container (the same rule as the pool: a run is busy only while its container is alive);
queued, retrying and limit-waiting tasks are counted separately and only wait.
"""
import json
import os
import time

import config
import db
import update_settings

STATE_FILE = os.path.join(config.DATA, "update-state.json")
RESULT_IN_UPDATER = "/project/.update/last-result"
RESULT_POLL_S = 10


def _hold_max_s():
    try:
        return max(60, int(os.environ.get("AIWERKSTATT_UPDATE_HOLD_MAX_S", "3600")))
    except ValueError:
        return 3600


def read():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, STATE_FILE)


def _set_phase(phase, **fields):
    d = read()
    last = d.get("last")
    d = {"phase": phase, "since": time.time()}
    d.update(fields)
    if last:
        d["last"] = last
    _write(d)
    return d


def clear(last=None):
    """Back to normal operation; ``last`` ({"code", "text", "at"}) is kept for the admin to see."""
    d = {}
    prev = read().get("last")
    if last is not None:
        d["last"] = dict(last, at=last.get("at") or time.time())
    elif prev:
        d["last"] = prev
    _write(d)


def phase(now=None):
    """The current phase (``drain``, ``install`` or None). An install hold older than the maximum is dropped here."""
    d = read()
    p = d.get("phase")
    if p == "install" and (now or time.time()) - float(d.get("since") or 0) > _hold_max_s():
        clear({"code": "timeout", "text": "The updater did not report back in time; new tasks run again."})
        return None
    return p if p in ("drain", "install") else None


def hold_new_runs():
    """True while new agent runs must wait (drain or install)."""
    return phase() is not None


def counts(live_runs):
    """{"running": live runner containers, "waiting": queued, retrying or limit-waiting tasks}."""
    row = db.query_one("SELECT COUNT(*) AS n FROM tasks WHERE status IN ('queued', 'retrying', 'waiting')")
    waiting = int(row["n"]) if row else 0
    return {"running": max(0, int(live_runs or 0)), "waiting": waiting}


def status(live_runs):
    d = read()
    out = {"phase": phase(), "since": d.get("since"), "by": d.get("by"), "target": d.get("target"),
           "kind": d.get("kind") or "update", "last": d.get("last")}
    out.update(counts(live_runs))
    return out


def schedule(by, target, from_version, kind="update"):
    """Arm "update after current tasks" (``kind`` "rollback": go back to ``target``). False when an install runs."""
    if phase() == "install":
        return False
    _set_phase("drain", by=by, target=target, kind=kind, **{"from": from_version})
    return True


def cancel():
    """Cancel a scheduled update. Only the drain phase can be cancelled; a running install cannot."""
    if phase() != "drain":
        return False
    clear()
    return True


def begin_install(by, target, from_version, kind="update"):
    _set_phase("install", by=by, target=target, kind=kind, **{"from": from_version})


def parse_result(text):
    """``"<code> <epoch> <message>"`` from the updater -> {"code", "at", "text"} or None."""
    parts = (text or "").strip().split(" ", 2)
    if len(parts) < 2:
        return None
    try:
        at = float(parts[1])
    except ValueError:
        return None
    return {"code": parts[0], "at": at, "text": parts[2] if len(parts) > 2 else ""}


def take_result(text):
    """Finish the install phase when the updater reported a final result of THIS run. True when finished."""
    d = read()
    if d.get("phase") != "install":
        return False
    r = parse_result(text)
    if not r or r["code"] == "running" or r["at"] < float(d.get("since") or 0) - 5:
        return False
    if d.get("kind") == "rollback" and r["code"] == "0" and d.get("target"):
        update_settings.set_hold(d.get("target"))   # after going back the app keeps that version until released
    clear(r)
    return True


def on_startup(version):
    """A new web process: when it already runs another version than the one the install started from, the update
    went through — new runs may start again."""
    d = read()
    if d.get("phase") == "install" and d.get("from") and d.get("from") != version:
        if d.get("kind") == "rollback":
            update_settings.set_hold(version)
            clear({"code": "0", "text": "went back %s -> %s" % (d.get("from"), version)})
        else:
            clear({"code": "0", "text": "updated %s -> %s" % (d.get("from"), version)})


_last_poll = {"at": 0.0}


def tick(live_runs, start_fn, read_result_fn, now=None):
    """One round of the background loop.

    drain   -> starts the update as soon as no runner is alive (``start_fn()`` returns an error text or None).
    install -> reads the updater's result every ``RESULT_POLL_S`` seconds (``read_result_fn()`` returns the text).
    """
    now = now or time.time()
    p = phase(now)
    if p == "drain":
        if counts(live_runs)["running"] > 0:
            return "draining"
        d = read()
        kind = d.get("kind") or "update"
        begin_install(d.get("by"), d.get("target"), d.get("from"), kind)
        err = start_fn(kind) if kind != "update" else start_fn()
        if err:
            clear({"code": "error", "text": err})
            return "error"
        return "started"
    if p == "install":
        if now - _last_poll["at"] < RESULT_POLL_S:
            return "installing"
        _last_poll["at"] = now
        try:
            text = read_result_fn()
        except Exception:
            text = ""
        return "finished" if take_result(text) else "installing"
    return None
