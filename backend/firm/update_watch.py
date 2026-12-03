"""Update watch for the operator's own host (docs/update-watch.md, blueprint 4.8 and AD-10).

Inventory. Only three kinds of containers are ever looked at:

  own      the AIWerkstatt stack itself (its compose project). Shown only: its version belongs to the
           one-click updater (docs/updater.md), the watch never checks or touches it.
  label    a container that opted in with the label ``aiwerkstatt.watch=1``.
  project  every service of a compose project the admin registered in the app.

Everything else is invisible to the watch: no row, no registry request, never touched. A watched
container that loses its label (or whose project is removed) turns ``present = 0`` and is never
touched again until it opts in again.

Registry check (every ``AIWERKSTATT_UPDATE_WATCH_CHECK_H`` hours, default 6, or on request): the digest
the tag points at now, compared with the digests the local image was pulled by; for a version tag
also the newest tag of the same shape (reported only, see below).

Maturity. A new digest becomes a candidate when it is first seen and is ``ready`` only after the
maturity time (default 3 days, per item adjustable). If the tag moves again, the clock starts again.

Modes per item: ``observe`` (default) only reports, it never changes anything; ``apply`` updates a
ready candidate inside the maintenance window (default 02:00-06:00 local time) through the fixed
executor in the updater sidecar (``scripts/watch-apply.sh``): pull exactly the matured digest, tag it,
recreate the one service in its own compose project with ``--pull never``. Apply works for the same
tag only; a newer version tag needs a change of the compose file and is therefore only reported.

Before/after. Before an apply the watch records health, the optional HTTP probe, recent restarts and
the error rate in the log (10 minutes). After the recreate it waits the settle time (default 10
minutes) and compares: worse health, a failing probe, restarts or a clearly higher error rate are
red, and red rolls back to the old image (kept by its id) the same way. Every step raises an event
(``update_watch.*``) and important steps an audit line.

Kill switch: ``<data>/firm/OFF-update-watch`` stops the whole watch (also a running verification); the
area switch ``AIWERKSTATT_FIRM_UPDATE_WATCH`` and the master switch ``AIWERKSTATT_FIRM`` do the same.
"""
import hashlib
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from . import audit, events, register, registry, secret_mask, store, switches, wash

NAME = "update-watch"
AREA = "update_watch"
MODES = ("observe", "apply")
LABEL = "aiwerkstatt.watch"
LABEL_PROBE = "aiwerkstatt.watch.probe"
LABEL_WINDOW = "aiwerkstatt.watch.window"
SECRET_PREFIX = "update-watch:registry:"

ERROR_WINDOW_S = 600          # log window for the error rate before an apply
ERRORS_MIN = 5                # fewer errors than this after an apply are never red
EXEC_TIMEOUT_S = 1800         # an executor run that reports nothing within this time is treated as lost
EARLY_RED_RESTARTS = 3        # this many restarts during the settle time end the wait at once
PROBE_TIMEOUT_S = 5
RETRY_FAILED_S = 6 * 3600     # a failed apply (nothing changed) is tried again after this time
RETRY_BUSY_S = 600            # the own updater was busy
APPLY_NOW_TTL_S = 2 * 3600    # an "apply now" request the worker could not start lapses after this time
HOLD_MAX_DAYS = 90
ACTIVE_PHASES = ("applying", "verifying", "rolling_back")
_ERROR_LINE = re.compile(r"(?i)\b(error|fatal|panic|exception|traceback|critical)\b")
_PROJECT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
_WINDOW = re.compile(r"^(?:(?P<days>[a-z]{3}(?:-[a-z]{3})?(?:,[a-z]{3}(?:-[a-z]{3})?)*)\s+)?"
                     r"(?P<a>\d{2}):(?P<am>\d{2})-(?P<b>\d{2}):(?P<bm>\d{2})$")
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_TRUE = ("1", "true", "yes", "on")


class WatchError(ValueError):
    """A request the admin can fix; the message is safe to show."""


def enabled():
    return switches.enabled(AREA)


# ---------- settings ----------

def _env_float(name, default, lo, hi):
    try:
        return max(lo, min(hi, float(os.environ.get(name, "") or default)))
    except ValueError:
        return default


def maturity_days_default():
    return _env_float("AIWERKSTATT_UPDATE_WATCH_MATURITY_DAYS", 3, 0, 60)


def check_interval_s():
    return _env_float("AIWERKSTATT_UPDATE_WATCH_CHECK_H", 6, 0.25, 168) * 3600


def settle_s():
    return _env_float("AIWERKSTATT_UPDATE_WATCH_SETTLE_S", 600, 10, 3600)


def window_default():
    w = (os.environ.get("AIWERKSTATT_UPDATE_WATCH_WINDOW", "") or "02:00-06:00").strip()
    try:
        parse_window(w)
        return w
    except WatchError:
        return "02:00-06:00"


def insecure_registries():
    """Hosts reached over plain HTTP (a local lab registry). They never get a credential."""
    raw = os.environ.get("AIWERKSTATT_UPDATE_WATCH_INSECURE", "")
    return {h.strip() for h in raw.split(",") if h.strip()}


def parse_window(text):
    """``always`` | ``HH:MM-HH:MM`` | ``sat,sun HH:MM-HH:MM`` | ``mon-fri HH:MM-HH:MM`` -> (days, start, end) in
    minutes; days is a frozenset of weekday numbers (0 = Monday) or None for every day. The range may wrap
    past midnight. Raises WatchError."""
    t = (text or "").strip().lower()
    if t == "always":
        return None, 0, 24 * 60
    m = _WINDOW.match(t)
    if not m:
        raise WatchError("maintenance window must look like 02:00-06:00, sat,sun 02:00-06:00 or always")
    a = int(m.group("a")) * 60 + int(m.group("am"))
    b = int(m.group("b")) * 60 + int(m.group("bm"))
    if a > 24 * 60 or b > 24 * 60 or int(m.group("am")) > 59 or int(m.group("bm")) > 59 or a == b:
        raise WatchError("maintenance window has an invalid time")
    days = None
    if m.group("days"):
        days = set()
        for part in m.group("days").split(","):
            lo, _, hi = part.partition("-")
            if lo not in _DAYS or (hi and hi not in _DAYS):
                raise WatchError("unknown weekday in the maintenance window")
            i, j = _DAYS.index(lo), _DAYS.index(hi or lo)
            k = i
            while True:
                days.add(k)
                if k == j:
                    break
                k = (k + 1) % 7
        days = frozenset(days)
    return days, a, b


def in_window(text, ts):
    """True when the local time ``ts`` lies in the window (a wrapping range belongs to its start day)."""
    days, a, b = parse_window(text)
    lt = time.localtime(ts)
    minute, wday = lt.tm_hour * 60 + lt.tm_min, lt.tm_wday
    if a < b:
        return a <= minute < b and (days is None or wday in days)
    if minute >= a:
        return days is None or wday in days
    if minute < b:
        return days is None or (wday - 1) % 7 in days
    return False


def check_probe(url):
    """A probe URL: http(s), no credentials in it, at most 300 characters. Returns it or raises."""
    u = (url or "").strip()
    if not u:
        return ""
    if len(u) > 300 or any(c.isspace() for c in u):
        raise WatchError("probe URL is too long or contains spaces")
    p = urllib.parse.urlsplit(u)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise WatchError("probe URL must start with http:// or https://")
    if "@" in p.netloc:
        raise WatchError("probe URL must not contain a user name or password")
    return u


def http_probe(url):
    """True when the URL answers below 400 within five seconds."""
    try:
        req = urllib.request.Request(url, method="GET", headers={"User-Agent": "aiwerkstatt-update-watch"})
        with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT_S) as r:
            return r.status < 400
    except urllib.error.HTTPError as e:
        return e.code < 400
    except (urllib.error.URLError, OSError, ValueError):
        return False


# ---------- before/after ----------

def healthy(s):
    """A sample is healthy when its health check says so, or, without a health check, it runs."""
    if not s or not s.get("present", True):
        return False
    if s.get("health"):
        return s["health"] == "healthy"
    return s.get("status") == "running"


def rate(s):
    return float(s.get("errors") or 0) / max(1.0, float(s.get("minutes") or 1))


def compare(before, after):
    """(green, reasons). Red only when something got WORSE than before (an already unhealthy container
    that stays unhealthy is not the update's fault, but is mentioned)."""
    reasons = []
    if not healthy(after):
        if healthy(before):
            reasons.append("health: %s before, %s after" % (_hs(before), _hs(after)))
    if after.get("probe_ok") is False and before.get("probe_ok") is not False:
        reasons.append("HTTP probe fails after the update")
    if int(after.get("restarts") or 0) > int(before.get("restarts") or 0):
        reasons.append("restarted %d times after the update (%d before)" % (after.get("restarts") or 0,
                                                                            before.get("restarts") or 0))
    rb, ra = rate(before), rate(after)
    if int(after.get("errors") or 0) >= ERRORS_MIN and ra > max(2 * rb, rb + 0.5):
        reasons.append("error rate %.1f/min after, %.1f/min before" % (ra, rb))
    if after.get("image_ok") is False:
        reasons.append("the new container does not run the new image")
    return not reasons, reasons


def _hs(s):
    if not s or not s.get("present", True):
        return "missing"
    return s.get("health") or s.get("status") or "unknown"


def parse_result(text):
    """``"<code> <epoch> <message>"`` -> {"code", "at", "text"} or None (same format as the updater)."""
    parts = (text or "").strip().split(" ", 2)
    if len(parts) < 2:
        return None
    try:
        at = float(parts[1])
    except ValueError:
        return None
    return {"code": parts[0], "at": at, "text": parts[2] if len(parts) > 2 else ""}


# ---------- rows ----------

def item_id(key):
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


_JSON_COLS = ("local_digests",)


def _item(r):
    d = dict(r)
    try:
        d["local_digests"] = json.loads(d.get("local_digests") or "[]")
    except ValueError:
        d["local_digests"] = []
    return d


def _run(r):
    d = dict(r)
    for k in ("before", "after", "reasons"):
        try:
            d[k] = json.loads(d.get(k) or "null")
        except ValueError:
            d[k] = None
    return d


def items():
    return [_item(r) for r in store.query_all("SELECT * FROM watch_items ORDER BY kind='own' DESC, key")]


def get_item(iid):
    r = store.query_one("SELECT * FROM watch_items WHERE id=?", (iid,))
    return _item(r) if r else None


def runs(limit=20, item=None):
    if item:
        rows = store.query_all("SELECT * FROM watch_runs WHERE item_id=? ORDER BY started DESC LIMIT ?", (item, limit))
    else:
        rows = store.query_all("SELECT * FROM watch_runs ORDER BY started DESC LIMIT ?", (limit,))
    return [_run(r) for r in rows]


def get_run(rid):
    r = store.query_one("SELECT * FROM watch_runs WHERE id=?", (rid,))
    return _run(r) if r else None


def projects():
    return [dict(r) for r in store.query_all("SELECT project, added_by, added FROM watch_projects ORDER BY project")]


def _update_item(iid, **fields):
    if not fields:
        return
    fields["updated"] = time.time()
    cols = ", ".join("%s=?" % k for k in fields)
    vals = [json.dumps(v) if k in _JSON_COLS else v for k, v in fields.items()]
    with store.tx() as c:
        c.execute("UPDATE watch_items SET %s WHERE id=?" % cols, vals + [iid])


def _update_run(rid, **fields):
    for k in ("before", "after", "reasons"):
        if k in fields and not isinstance(fields[k], str):
            fields[k] = json.dumps(fields[k], sort_keys=True)
    cols = ", ".join("%s=?" % k for k in fields)
    with store.tx() as c:
        c.execute("UPDATE watch_runs SET %s WHERE id=?" % cols, list(fields.values()) + [rid])


def _actor(name):
    return re.sub(r"[^A-Za-z0-9_.:@/-]", "_", str(name or ""))[:64].lstrip("_.:@/-") or "user"


def _audit(actor, action, target, detail=""):
    try:
        audit.append(_actor(actor), action, target, detail)
    except Exception:
        pass   # the audit area may be off; the watch never fails because of the audit


def _emit(kind, payload):
    try:
        events.emit(kind, payload)
    except Exception:
        pass


def own_updater_busy():
    """True while the one-click updater drains or installs (update guard state on the data volume)."""
    path = os.path.join(os.path.dirname(os.path.abspath(store.db_path())), "update-state.json")
    try:
        with open(path, encoding="utf-8") as f:
            return (json.load(f) or {}).get("phase") in ("drain", "install")
    except (OSError, ValueError, AttributeError):
        return False


# ---------- derived view ----------

def effective(it):
    """Settings in force for an item: own setting, then label, then default."""
    md = it.get("maturity_days")
    return {"maturity_days": maturity_days_default() if md is None else float(md),
            "window": it.get("window") or it.get("label_window") or window_default(),
            "probe": it.get("probe") or it.get("label_probe") or ""}


def mature_at(it):
    if not it.get("candidate_seen"):
        return None
    return float(it["candidate_seen"]) + effective(it)["maturity_days"] * 86400


def apply_blocker(it):
    """Why an item can never be applied (None when it can). Independent of time and candidate."""
    if it.get("kind") == "own":
        return "the AIWerkstatt stack is updated by its own updater"
    if not (it.get("project") and it.get("service") and it.get("working_dir") and it.get("config_files")):
        return "only containers started by docker compose can be recreated"
    if (it.get("replicas") or 1) > 1:
        return "scaled services are observe-only"
    try:
        ref = registry.parse_ref(it.get("image_ref") or "")
    except registry.RegistryError as e:
        return str(e)
    if ref.pinned:
        return "the image is pinned by digest"
    return None


def held(it, now=None):
    """True while the operator keeps this item on hold (open end, or until ``held_until``)."""
    if not it.get("held"):
        return False
    until = it.get("held_until")
    return until is None or (time.time() if now is None else now) < float(until)


def skipped(it):
    """True while the candidate is the digest the operator chose to skip (a new digest ends the skip)."""
    return bool(it.get("candidate_digest")) and it.get("candidate_digest") == it.get("skipped_digest")


def apply_now_pending(it, now=None):
    """The operator asked to apply the candidate right now and the worker has not started it yet."""
    t = time.time() if now is None else now
    return bool(it.get("apply_now_digest")) and it.get("apply_now_digest") == it.get("candidate_digest") \
        and t - float(it.get("apply_now_at") or 0) < APPLY_NOW_TTL_S


def apply_now_blocker(it, now=None):
    """Why "apply now" is not possible for this item right now (None when it is)."""
    t = time.time() if now is None else now
    why = apply_blocker(it)
    if why:
        return why
    if not it.get("present"):
        return "the container is not there"
    if it.get("active_run") or state(it, t) in ACTIVE_PHASES:
        return "an update of this container is running"
    if not it.get("candidate_digest") or it.get("check_state") != "update":
        return "there is no newer version to apply"
    if it.get("candidate_digest") == it.get("blocked_digest"):
        return "this version was rolled back and is blocked"
    if skipped(it):
        return "this version is skipped; take the skip back first"
    if held(it, t):
        return "this container is on hold; release the hold first"
    return None


def state(it, now=None):
    """Display state of an item."""
    t = time.time() if now is None else now
    if it.get("kind") == "own":
        return "own"
    if not it.get("present"):
        return "missing"
    if it.get("active_run"):
        r = get_run(it["active_run"])
        if r and r["phase"] in ACTIVE_PHASES:
            return r["phase"]
    cs = it.get("check_state") or "pending"
    if cs == "update":
        if it.get("candidate_digest") and it.get("candidate_digest") == it.get("blocked_digest"):
            return "blocked"
        if skipped(it):
            return "skipped"
        if held(it, t):
            return "held"
        m = mature_at(it)
        return "maturing" if m and t < m else "ready"
    return cs


def last_runs():
    """{item id: newest run} in one query."""
    rows = store.query_all("SELECT * FROM watch_runs WHERE rowid IN "
                           "(SELECT MAX(rowid) FROM watch_runs GROUP BY item_id)")
    return {r["item_id"]: _run(r) for r in rows}


def run_summary(r):
    """The short form of a run for the list (the washed protocol is fetched per run)."""
    if not r:
        return None
    return {"id": r["id"], "phase": r["phase"], "started": r["started"], "finished": r["finished"],
            "from_digest": r["from_digest"], "to_digest": r["to_digest"], "before": r["before"], "after": r["after"],
            "reasons": r["reasons"] or [], "detail": wash.clean(r["detail"], limit=300, multiline=False)}


def view(now=None):
    """Everything the API shows; never a credential."""
    t = time.time() if now is None else now
    out = []
    lasts = last_runs()
    for it in items():
        e = effective(it)
        m = mature_at(it)
        out.append({
            "id": it["id"], "key": it["key"], "kind": it["kind"], "name": it["name"], "project": it["project"],
            "service": it["service"], "image": it["image_ref"], "status": it["status"], "health": it["health"],
            "present": bool(it["present"]), "state": state(it, t), "mode": it["mode"],
            "settings": {"mode": it["mode"], "probe": it.get("probe") or "", "window": it.get("window") or "",
                         "maturity_days": it.get("maturity_days")},
            "effective": e, "check": {"state": it["check_state"], "error": it["check_error"],
                                      "last": it["last_check"], "requested": bool(it["force_check"])},
            "current_digest": (it["local_digests"] or [None])[0], "candidate_digest": it["candidate_digest"],
            "candidate_seen": it["candidate_seen"], "mature_at": m, "newer_tag": it["newer_tag"],
            "blocked_digest": it["blocked_digest"], "apply_blocker": apply_blocker(it),
            "active_run": it["active_run"], "detail": wash.clean(it["detail"], limit=300, multiline=False),
            "last_seen": it["last_seen"],
            "hold": {"on": held(it, t), "until": it.get("held_until") if held(it, t) else None,
                     "by": it.get("held_by") if held(it, t) else None},
            "skipped": skipped(it), "skipped_tag": bool(it.get("newer_tag")) and it.get("newer_tag") == it.get("skipped_tag"),
            "apply_now": {"pending": apply_now_pending(it, t), "blocker": apply_now_blocker(it, t)},
            "window_open": _window_open(it, t), "last_run": run_summary(lasts.get(it["id"]))})
    return out


def _window_open(it, now):
    try:
        return in_window(effective(it)["window"], now)
    except WatchError:
        return False


def run_protocol(rid):
    """The washed protocol of one run: the steps from the events, the before/after samples and the reasons.
    Everything passes ``wash`` (the executor's text can quote a registry error with a credential in it)."""
    r = get_run(rid) if isinstance(rid, str) and re.fullmatch(r"[0-9a-f]{16}", rid) else None
    if not r:
        return None
    steps = []
    try:
        rows = store.query_all("SELECT kind, payload, created_ts FROM firm_events WHERE kind LIKE 'update_watch.%' "
                               "AND payload LIKE ? ORDER BY id LIMIT 50", ("%" + rid + "%",))
    except Exception:
        rows = []
    for e in rows:
        try:
            p = json.loads(e["payload"])
        except ValueError:
            continue
        if p.get("run") != rid:
            continue
        steps.append({"at": e["created_ts"], "kind": e["kind"].split(".", 1)[1],
                      "detail": wash.clean(p.get("detail") or "", limit=300, multiline=False),
                      "reasons": [wash.clean(x, limit=200, multiline=False) for x in (p.get("reasons") or [])][:10]})
    out = run_summary(r)
    out.update(key=r["key"], image=wash.clean(r["image_ref"], limit=300, multiline=False), steps=steps,
               reasons=[wash.clean(x, limit=200, multiline=False) for x in (r["reasons"] or [])][:10])
    return out


# ---------- admin writes (called by the web app) ----------

def set_item(iid, data, actor):
    """Change mode / probe / window / maturity_days of one item. Returns the new row; raises WatchError."""
    it = get_item(iid)
    if not it:
        raise WatchError("unknown item")
    if not isinstance(data, dict):
        raise WatchError("expected a JSON object")
    fields = {}
    if "mode" in data:
        mode = data.get("mode")
        if mode not in MODES:
            raise WatchError("mode must be observe or apply")
        if mode == "apply":
            why = apply_blocker(it)
            if why:
                raise WatchError("apply is not possible: %s" % why)
        fields["mode"] = mode
    if "probe" in data:
        fields["probe"] = check_probe(data.get("probe") if isinstance(data.get("probe"), str) else "") or None
    if "window" in data:
        w = (data.get("window") or "").strip() if isinstance(data.get("window"), str) else ""
        if w:
            parse_window(w)
        fields["window"] = w or None
    if "maturity_days" in data:
        md = data.get("maturity_days")
        if md is None or md == "":
            fields["maturity_days"] = None
        else:
            try:
                md = float(md)
            except (TypeError, ValueError):
                raise WatchError("maturity_days must be a number of days")
            if not 0 <= md <= 60:
                raise WatchError("maturity_days must lie between 0 and 60")
            fields["maturity_days"] = md
    if not fields:
        raise WatchError("nothing to change")
    if it["kind"] == "own":
        raise WatchError("the AIWerkstatt stack is updated by its own updater")
    _update_item(iid, **fields)
    _audit(actor, "update_watch.settings", it["key"], {k: v for k, v in fields.items()})
    return get_item(iid)


def _own_guard(it):
    if it["kind"] == "own":
        raise WatchError("the AIWerkstatt stack is updated by its own updater")


def hold_item(iid, on, days, actor, now=None):
    """Keep an item from being applied automatically (``days`` = None: until released). Returns the new row."""
    it = get_item(iid)
    if not it:
        raise WatchError("unknown item")
    _own_guard(it)
    if not on:
        _update_item(iid, held=0, held_until=None, held_by=None)
        _audit(actor, "update_watch.hold", it["key"], "released")
        return get_item(iid)
    until = None
    if days not in (None, ""):
        try:
            days = float(days)
        except (TypeError, ValueError):
            raise WatchError("days must be a number")
        if not 0 < days <= HOLD_MAX_DAYS:
            raise WatchError("a hold lasts between a day and %d days" % HOLD_MAX_DAYS)
        until = (time.time() if now is None else now) + days * 86400
    _update_item(iid, held=1, held_until=until, held_by=_actor(actor), apply_now_digest=None, apply_now_by=None,
                 apply_now_at=None)
    _audit(actor, "update_watch.hold", it["key"], {"days": days if until else "open"})
    return get_item(iid)


def skip_item(iid, on, actor):
    """Skip the version that is waiting now (the candidate digest, or the newer tag when there is no candidate)."""
    it = get_item(iid)
    if not it:
        raise WatchError("unknown item")
    _own_guard(it)
    if not on:
        _update_item(iid, skipped_digest=None, skipped_tag=None)
        _audit(actor, "update_watch.skip", it["key"], "taken back")
        return get_item(iid)
    fields = {}
    if it.get("check_state") == "update" and it.get("candidate_digest"):
        if it["candidate_digest"] == it.get("blocked_digest"):
            raise WatchError("this version was rolled back and is blocked already")
        fields.update(skipped_digest=it["candidate_digest"], apply_now_digest=None, apply_now_by=None, apply_now_at=None)
    if it.get("newer_tag"):
        fields["skipped_tag"] = it["newer_tag"]
    if not fields:
        raise WatchError("there is no newer version to skip")
    _update_item(iid, **fields)
    _audit(actor, "update_watch.skip", it["key"], {"digest": fields.get("skipped_digest"), "tag": fields.get("skipped_tag")})
    return get_item(iid)


def request_apply_now(iid, actor, digest=None, now=None):
    """Ask the worker to apply the waiting version at once (no maturity time, no window). The request is bound to
    the digest the person saw: if the tag moves before the worker starts it, nothing is applied. Nothing is
    started here; Docker belongs to the worker."""
    t = time.time() if now is None else now
    it = get_item(iid)
    if not it:
        raise WatchError("unknown item")
    why = apply_now_blocker(it, t)
    if why:
        raise WatchError("apply now is not possible: %s" % why)
    if digest and digest != it["candidate_digest"]:
        raise WatchError("the waiting version changed; look at it again")
    if register.is_off(NAME):
        raise WatchError("the kill switch is on; nothing is applied")
    _update_item(iid, apply_now_digest=it["candidate_digest"], apply_now_by=_actor(actor), apply_now_at=t)
    _audit(actor, "update_watch.apply_now", it["key"], {"to": it["candidate_digest"]})
    return get_item(iid)


def request_check(iid=None):
    """Ask the worker to check one item (or all) in its next round. Returns the number of items."""
    with store.tx() as c:
        if iid:
            cur = c.execute("UPDATE watch_items SET force_check=1 WHERE id=? AND kind!='own'", (iid,))
        else:
            cur = c.execute("UPDATE watch_items SET force_check=1 WHERE kind!='own' AND present=1")
        return cur.rowcount


def add_project(project, actor, own_project=None):
    p = (project or "").strip() if isinstance(project, str) else ""
    if not _PROJECT.match(p):
        raise WatchError("compose project names use a-z, 0-9, - and _ and start with a letter or digit")
    if p == (own_project or "aiwerkstatt"):
        raise WatchError("the AIWerkstatt stack is updated by its own updater")
    with store.tx() as c:
        c.execute("INSERT OR IGNORE INTO watch_projects (project, added_by, added) VALUES (?,?,?)",
                  (p, _actor(actor), time.time()))
    _audit(actor, "update_watch.project.add", p)
    return p


def remove_project(project, actor):
    with store.tx() as c:
        n = c.execute("DELETE FROM watch_projects WHERE project=?", (project,)).rowcount
    if n:
        _audit(actor, "update_watch.project.remove", project)
    return bool(n)


def check_registry_host(host):
    h = (host or "").strip().lower()
    if h in ("docker.io", "index.docker.io"):
        h = registry.DEFAULT_REGISTRY
    if not h or not registry._HOST.match(h) or len(h) > 120:
        raise WatchError("invalid registry host")
    return h


def credentials():
    """{host: (username, token)} from the app's secret table (written by the web app only)."""
    out = {}
    for key, value in store.secret_rows(SECRET_PREFIX):    # decrypted (secret_box)
        try:
            d = json.loads(value) if isinstance(value, str) else value
            out[key[len(SECRET_PREFIX):]] = (str(d["username"]), str(d["token"]))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def registries_view():
    """Host, user name and a short fingerprint per stored read credential; the token itself never leaves."""
    return [{"host": h, "username": u, "fingerprint": secret_mask.fingerprint(t)}
            for h, (u, t) in sorted(credentials().items())]


# ---------- the watcher ----------

class UpdateWatch:
    """One instance per worker. ``source``: a DockerSource (or a test double); ``executor``: runs
    ``watch-apply.sh`` (UpdaterExecutor in the stack); ``client_factory(credentials, insecure)`` builds the
    registry client; ``prober(url)`` runs the HTTP probe."""

    def __init__(self, source, executor, client_factory=None, prober=None):
        self.source, self.executor = source, executor
        self.client_factory = client_factory or (lambda creds, insecure: registry.Client(creds, insecure))
        self.prober = prober or http_probe

    # --- inventory ---

    def own_project(self, conts):
        env = os.environ.get("AIWERKSTATT_COMPOSE_PROJECT", "").strip()
        if env:
            return env
        for c in conts:
            if c["name"] in ("aiwerkstatt-web", "aiwerkstatt-firm"):
                p = (c["labels"] or {}).get("com.docker.compose.project")
                if p:
                    return p
        return "aiwerkstatt"

    def select(self, conts, own, registered):
        """{key: (kind, container dict, replicas)} — the only containers the watch will ever look at."""
        chosen = {}
        for c in conts:
            lab = c.get("labels") or {}
            if str(lab.get("com.docker.compose.oneoff", "")).lower() == "true":
                continue
            proj, svc = lab.get("com.docker.compose.project"), lab.get("com.docker.compose.service")
            if proj and proj == own:
                kind = "own"
            elif str(lab.get(LABEL, "")).strip().lower() in _TRUE:
                kind = "label"
            elif proj and proj in registered:
                kind = "project"
            else:
                continue
            key = ("compose:%s/%s" % (proj, svc)) if proj and svc else ("container:%s" % c["name"])
            if key in chosen:
                k0, c0, n = chosen[key]
                keep = c if (c.get("state") == "running" and c0.get("state") != "running") else c0
                chosen[key] = (k0, keep, n + 1)
            else:
                chosen[key] = (kind, c, 1)
        return chosen

    def inventory(self, now):
        conts = self.source.containers()
        own = self.own_project(conts)
        registered = {p["project"] for p in projects()}
        chosen = self.select(conts, own, registered)
        known = {r["key"]: _item(r) for r in store.query_all("SELECT * FROM watch_items")}
        for key, (kind, c, replicas) in chosen.items():
            info = self.source.inspect(c["id"]) or {}
            lab = info.get("labels") or c.get("labels") or {}
            it = known.get(key)
            image_id = info.get("image_id") or c.get("image_id") or ""
            restarts = int(info.get("restarts") or 0)
            fields = {"kind": kind, "name": info.get("name") or c["name"], "container_id": info.get("id") or c["id"],
                      "replicas": replicas, "image_ref": info.get("image_ref") or "", "image_id": image_id,
                      "project": lab.get("com.docker.compose.project"), "service": lab.get("com.docker.compose.service"),
                      "working_dir": lab.get("com.docker.compose.project.working_dir"),
                      "config_files": lab.get("com.docker.compose.project.config_files"),
                      "status": info.get("status") or c.get("state") or "", "health": info.get("health"),
                      "restarts": restarts, "label_probe": None, "label_window": None, "present": 1, "last_seen": now}
            try:
                fields["label_probe"] = check_probe(lab.get(LABEL_PROBE) or "") or None
            except WatchError:
                pass
            if lab.get(LABEL_WINDOW):
                try:
                    parse_window(lab[LABEL_WINDOW])
                    fields["label_window"] = lab[LABEL_WINDOW].strip()
                except WatchError:
                    pass
            if kind != "own" and (not it or it.get("image_id") != image_id or not it.get("local_digests")):
                fields["local_digests"] = self.source.repo_digests(image_id) if image_id else []
            if not it or it.get("container_id") != fields["container_id"] or it.get("restarts_base") is None \
                    or restarts < int(it.get("restarts_base") or 0):
                fields["restarts_base"], fields["restarts_base_at"] = restarts, now
            elif now - float(it.get("restarts_base_at") or 0) >= ERROR_WINDOW_S * 2:
                fields["restarts_base"], fields["restarts_base_at"] = int(it.get("restarts") or restarts), now
            if it:
                _update_item(it["id"], **fields)
            else:
                iid = item_id(key)
                with store.tx() as cx:
                    cx.execute("INSERT OR IGNORE INTO watch_items (id, key, created, updated) VALUES (?,?,?,?)",
                               (iid, key, now, now))
                _update_item(iid, **fields)
        gone = [it["id"] for k, it in known.items() if k not in chosen and it.get("present")]
        for iid in gone:
            _update_item(iid, present=0)
        return len(chosen)

    # --- registry ---

    def due(self, it, now):
        if it["kind"] == "own" or not it["present"]:
            return False
        return bool(it["force_check"]) or not it["last_check"] or now - float(it["last_check"]) >= check_interval_s()

    def check_all(self, now):
        todo = [it for it in items() if self.due(it, now)]
        if not todo:
            return 0
        client = self.client_factory(credentials(), insecure_registries())
        for it in todo:
            self.check(it, client, now)
        return len(todo)

    def check(self, it, client, now):
        fields = {"last_check": now, "force_check": 0, "check_error": None}
        try:
            ref = registry.parse_ref(it["image_ref"] or "")
        except registry.RegistryError as e:
            fields.update(check_state="unchecked", check_error=str(e))
            _update_item(it["id"], **fields)
            return
        if ref.pinned:
            fields.update(check_state="pinned", candidate_digest=None, candidate_seen=None)
            _update_item(it["id"], **fields)
            return
        if not it["local_digests"]:
            fields.update(check_state="local", candidate_digest=None, candidate_seen=None)
            _update_item(it["id"], **fields)
            return
        try:
            remote = client.digest(ref)
            newer = registry.newer_tag(ref.tag, client.tags(ref)) if registry.version_key(ref.tag) else None
        except registry.RegistryError as e:
            fields.update(check_state="error" if it["check_state"] in ("pending", "error") else it["check_state"],
                          check_error=str(e))
            _update_item(it["id"], **fields)
            return
        fields["remote_digest"] = remote
        if newer != it["newer_tag"]:
            fields.update(newer_tag=newer, newer_tag_seen=now if newer else None)
            if newer:
                _emit("update_watch.newer_tag", {"key": it["key"], "image": it["image_ref"], "tag": newer})
        if remote in it["local_digests"]:
            fields.update(check_state="current", candidate_digest=None, candidate_seen=None)
        else:
            fields["check_state"] = "update"
            if remote != it["candidate_digest"]:
                fields.update(candidate_digest=remote, candidate_seen=now)
                _emit("update_watch.candidate", {"key": it["key"], "image": it["image_ref"], "digest": remote})
        _update_item(it["id"], **fields)

    # --- before/after samples ---

    def sample(self, it, since, now, restarts):
        """Health, probe, restarts and log errors of the item's current container since ``since``."""
        s = {"at": now, "present": bool(it.get("present")), "status": it.get("status"), "health": it.get("health"),
             "restarts": restarts, "minutes": round(max(1.0, (now - since) / 60.0), 2)}
        lines = self.source.logs_since(it["container_id"], since) if it.get("container_id") else None
        s["errors"] = sum(1 for ln in lines if _ERROR_LINE.search(ln)) if lines is not None else 0
        s["log_read"] = lines is not None
        probe = effective(it)["probe"]
        s["probe_ok"] = bool(self.prober(probe)) if probe else None
        return s

    # --- apply / verify / roll back ---

    def _exec_args(self, it, run, rollback=False):
        ref = registry.parse_ref(run["image_ref"])
        base = [it["working_dir"], it["project"], it["service"], it["config_files"], ref.written, ref.tag]
        return base + ([run["old_image_id"]] if rollback else [run["to_digest"], run["old_image_id"]])

    def start_run(self, it, now):
        """Take the before sample and hand the apply to the executor. Returns the run id."""
        rid = secrets.token_hex(8)
        before = self.sample(it, now - ERROR_WINDOW_S, now,
                             max(0, int(it.get("restarts") or 0) - int(it.get("restarts_base") or 0)))
        run = {"id": rid, "item_id": it["id"], "key": it["key"], "phase": "applying", "exec_id": rid, "started": now,
               "phase_at": now, "image_ref": it["image_ref"], "from_digest": (it["local_digests"] or [None])[0],
               "to_digest": it["candidate_digest"], "old_image_id": it["image_id"],
               "before": json.dumps(before, sort_keys=True)}
        with store.tx() as c:
            c.execute("INSERT INTO watch_runs (%s) VALUES (%s)" % (", ".join(run), ", ".join("?" * len(run))),
                      list(run.values()))
        _update_item(it["id"], active_run=rid, detail="applying %s" % (run["to_digest"] or "")[:19])
        _audit(NAME, "update_watch.apply", it["key"], {"from": run["from_digest"], "to": run["to_digest"]})
        _emit("update_watch.applying", {"key": it["key"], "run": rid, "to": run["to_digest"]})
        err = self.executor.start("apply", rid, self._exec_args(it, run))
        if err:
            self.finish(get_run(rid), "failed", err, now, retry_s=RETRY_FAILED_S)
        return rid

    def finish(self, run, phase, detail, now, retry_s=None, block=False, reasons=None, after=None):
        fields = {"phase": phase, "phase_at": now, "finished": now, "detail": str(detail or "")[:300]}
        if reasons is not None:
            fields["reasons"] = reasons
        if after is not None:
            fields["after"] = after
        _update_run(run["id"], **fields)
        it_fields = {"active_run": None, "detail": "%s: %s" % (phase, str(detail or ""))[:300]}
        if retry_s:
            it_fields["retry_after"] = now + retry_s
        if block:
            it_fields["blocked_digest"] = run["to_digest"]
        if phase == "done":
            it_fields.update(check_state="current", candidate_digest=None, candidate_seen=None, retry_after=None,
                             force_check=1)
        _update_item(run["item_id"], **it_fields)
        payload = {"key": run["key"], "run": run["id"], "from": run["from_digest"], "to": run["to_digest"],
                   "detail": str(detail or "")[:300]}
        if reasons:
            payload["reasons"] = reasons
        kind = {"done": "update_watch.applied", "rolled_back": "update_watch.rolled_back",
                "rollback_failed": "update_watch.rollback_failed"}.get(phase, "update_watch.failed")
        _emit(kind, payload)
        if phase in ("done", "rolled_back", "rollback_failed"):
            _audit(NAME, kind, run["key"], {"to": run["to_digest"], "reasons": reasons or []})

    def start_rollback(self, run, it, reasons, now, after=None):
        xid = secrets.token_hex(8)
        _update_run(run["id"], phase="rolling_back", phase_at=now, exec_id=xid, reasons=reasons,
                    **({"after": after} if after is not None else {}))
        _emit("update_watch.rolling_back", {"key": run["key"], "run": run["id"], "reasons": reasons})
        if not (it and self.source.image_exists(run["old_image_id"])):
            self.finish(get_run(run["id"]), "rollback_failed", "the old image is gone; nothing to roll back to",
                        now, reasons=reasons)
            return
        err = self.executor.start("rollback", xid, self._exec_args(it, run, rollback=True))
        if err:
            self.finish(get_run(run["id"]), "rollback_failed", err, now, reasons=reasons)

    def drive(self, now):
        """Advance the active run (at most one at a time). Returns its phase or None."""
        r = store.query_one("SELECT * FROM watch_runs WHERE phase IN ('applying','verifying','rolling_back') "
                            "ORDER BY started LIMIT 1")
        if not r:
            return None
        run = _run(r)
        it = get_item(run["item_id"])
        if run["phase"] == "applying":
            res = parse_result(self.executor.result(run["exec_id"]))
            if not res or res["code"] == "running":
                if now - run["phase_at"] > EXEC_TIMEOUT_S:
                    self.start_rollback(run, it, ["the executor did not report back in time"], now)
                return run["phase"]
            if res["code"] == "ok":
                _update_run(run["id"], phase="verifying", phase_at=now, detail=res["text"][:300])
                _update_item(run["item_id"], detail="verifying for %d s" % settle_s())
                return "verifying"
            if res["code"] == "restore_failed":
                self.finish(run, "rollback_failed", res["text"], now, block=True,
                            reasons=["the recreate failed and the previous image could not be started again"])
                return "rollback_failed"
            retry = RETRY_BUSY_S if res["code"] == "busy" else RETRY_FAILED_S
            self.finish(run, "failed", "%s: %s" % (res["code"], res["text"]), now, retry_s=retry)
            return "failed"
        if run["phase"] == "verifying":
            return self.verify(run, it, now)
        res = parse_result(self.executor.result(run["exec_id"]))
        if not res or res["code"] == "running":
            if now - run["phase_at"] > EXEC_TIMEOUT_S:
                self.finish(run, "rollback_failed", "the executor did not report back in time", now,
                            reasons=run["reasons"], block=True)
            return run["phase"]
        if res["code"] == "ok":
            self.finish(run, "rolled_back", res["text"] or "back on the previous image", now,
                        reasons=run["reasons"], block=True)
            return "rolled_back"
        self.finish(run, "rollback_failed", "%s: %s" % (res["code"], res["text"]), now, reasons=run["reasons"],
                    block=True)
        return "rollback_failed"

    def verify(self, run, it, now):
        before = run["before"] or {}
        if not it:
            self.start_rollback(run, it, ["the watched item disappeared"], now)
            return "rolling_back"
        early = None
        if not it.get("present"):
            if now - run["phase_at"] > 120:
                early = "the container did not come back"
        elif it.get("status") in ("exited", "dead"):
            early = "the container stopped (%s)" % it["status"]
        elif int(it.get("restarts") or 0) >= EARLY_RED_RESTARTS:
            early = "the container restarted %d times" % it["restarts"]
        if early is None and now - run["phase_at"] < settle_s():
            return "verifying"
        after = self.sample(it, run["phase_at"], now, int(it.get("restarts") or 0))
        after["image_ok"] = run["to_digest"] in (it.get("local_digests") or [])
        green, reasons = compare(before, after)
        if early:
            green, reasons = False, [early] + reasons
        if green:
            self.finish(run, "done", "updated and verified", now, after=after, reasons=[])
            return "done"
        self.start_rollback(run, it, reasons, now, after=after)
        return "rolling_back"

    def maybe_start(self, now):
        """Start at most one apply: an "apply now" request first, then mode apply, ready, inside the window, not
        blocked, not on hold, not skipped, nothing else running."""
        if store.query_one("SELECT 1 FROM watch_runs WHERE phase IN ('applying','verifying','rolling_back')"):
            return None
        if own_updater_busy():
            return None
        todo = items()
        for it in todo:
            if it.get("apply_now_digest") and not apply_now_pending(it, now):
                # stale: lapsed, or the tag moved on to another digest since the person looked
                _update_item(it["id"], apply_now_digest=None, apply_now_by=None, apply_now_at=None)
                it["apply_now_digest"] = None
        now_first = sorted(todo, key=lambda x: 0 if x.get("apply_now_digest") else 1)
        for it in now_first:
            if not it["present"] or it["kind"] == "own" or apply_blocker(it):
                continue
            manual = bool(it.get("apply_now_digest"))
            if manual:
                if apply_now_blocker(it, now):
                    _update_item(it["id"], apply_now_digest=None, apply_now_by=None, apply_now_at=None)
                    continue
            else:
                if it["mode"] != "apply" or state(it, now) != "ready":
                    continue
                if it.get("retry_after") and now < float(it["retry_after"]):
                    continue
            if not it.get("image_id") or not it.get("candidate_digest"):
                continue
            if not manual:
                try:
                    if not in_window(effective(it)["window"], now):
                        continue
                except WatchError:
                    continue
            if not self.executor.available():
                _update_item(it["id"], detail="waiting: the updater container is not running")
                return None
            if manual:
                _update_item(it["id"], apply_now_digest=None, apply_now_by=None, apply_now_at=None)
                _audit(it.get("apply_now_by") or NAME, "update_watch.apply_now.start", it["key"],
                       {"to": it["candidate_digest"]})
            return self.start_run(it, now)
        return None

    def run_once(self, now=None):
        """One round of the worker job. Does nothing while switched off or the kill switch file exists."""
        t = time.time() if now is None else now
        if not enabled():
            return "area switch is off"
        if register.is_off(NAME):
            return "kill switch file OFF-%s exists" % NAME
        n = self.inventory(t)
        checked = self.check_all(t)
        phase = self.drive(t)
        started = self.maybe_start(t) if phase is None else None
        if started:
            phase = self.drive(t) or "applying"
        parts = ["%d watched" % n]
        if checked:
            parts.append("%d checked" % checked)
        if phase:
            parts.append("run %s" % phase)
        return ", ".join(parts)
