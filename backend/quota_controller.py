"""Quota controller: a target curve instead of a fixed credit limit (0.52.0).

Goal: spend what the plan allows over the week and leave a little over, without anyone watching token numbers.
The controller moves ONE control variable, the number of **build slots** (the active worker slots minus the slots reserved for
reviewers, see ``review_flow``), through the one write path of the slot switch (``pool_slots.set_active``, ``by`` =
``quota-controller``). Runs that are already working are never aborted; a smaller number only decides what may START.

Two roles in one file (like ``pool_slots.py``):

1. **Rules** - pure functions with an injectable clock: target curve of the week, target curve of the short window, estimate,
   forecast, decision, view (format ``quota-controller/1``, contract in ``docs/quota-controller.md``).
2. **Step** - ``step()`` reads the usage source (``quota_source.py``, an exchangeable adapter), decides and, in mode ``on``,
   switches. Called once a minute by one background thread of the web process (``app.py``); the only writer.

Rules in short (every number is a parameter, nothing about the plan is hard-wired):

* Week: target rises linearly from the start of the week (reset - ``week_h``) to ``target_pct`` (90) at ``reset - before_reset_h``
  (12 h), then linearly to 100 at the reset. The reset time comes from the source, never from the code; if it is missing the last
  known one plus the week length is used.
* Short window (only when the source reports one - a smaller plan with hourly limits): from ``100 - window_margin_pct`` (85)
  the build slots drop to the minimum; running faster than the window's own target + dead band takes one slot away.
* Dead band +-``deadband_pct`` (3 points) around the curve, damping: ONE slot less at once but only on a fresh measurement and
  ``less_hold_min`` (5) minutes after the last switch, ONE slot more at most every ``more_hold_min`` (5) minutes.
* Priority reserve: an urgent order that waits longer than ``urgent_wait_s`` while every build slot is busy gets one extra slot
  (up to the maximum) - never while the week is ahead of plan; then the next slot that frees up goes to the urgent order.
* Emergency brake: week >= ``emergency_pct`` (95) -> minimum.
* Hand limit: when a person switches the slots after the controller's last switch (or last mode change), that number is the
  upper limit until the mode is set again. Never regulate against the operator.
* Source missing / unreadable / stale: switch nothing (``unreadable`` / ``no_source``). No notification in normal operation.

Mode (``QUOTA_CONTROLLER`` env = default, the setting file wins): ``off`` | ``observe`` (default: measures and logs what it
WOULD do, switches nothing) | ``on``. Without a usable source the controller is inert in every mode.
"""
import fcntl
import json
import os
import time
import uuid
from datetime import datetime, timezone

import config
import pool_slots
import quota_source

FORMAT = "quota-controller/1"
SETTING_FORMAT = "quota-controller-setting/1"
FILE_SETTING = "quota-controller.json"
FILE_STATE = "quota-controller-state.json"
FILE_LOG = "quota-controller.jsonl"
FILE_HISTORY = "quota-controller-history.jsonl"
FILE_KILL = "quota-controller-OFF"
VON = "quota-controller"
MODES = ("off", "observe", "on")
MODE_DEFAULT = "observe"
REASON_MAX = 300
HISTORY_EVERY_S = 600
HISTORY_DAYS = 14
LOG_MAX = 400

DEFAULTS = {
    "target_pct": 90.0,        # this much should be spent at ``reset - before_reset_h``
    "before_reset_h": 12.0,
    "week_h": 168.0,           # length of the weekly window (plan configuration)
    "window_h": 5.0,           # length of the short window (only used when the source reports one)
    "deadband_pct": 3.0,
    "window_margin_pct": 15.0,  # always keep this much of a short window free
    "emergency_pct": 95.0,
    "more_hold_min": 5.0,
    "less_hold_min": 5.0,
    "min_build": 1,
    "max_build": None,         # None = every slot the pool has
    "urgent_wait_s": 90.0,
    "max_age_s": 1800.0,       # a reading older than this is "unreadable"
}
LIMITS = {"target_pct": (50, 100), "before_reset_h": (0, 72), "week_h": (24, 744), "window_h": (1, 24), "deadband_pct": (0.5, 20),
          "window_margin_pct": (0, 50), "emergency_pct": (50, 100), "more_hold_min": (0, 120), "less_hold_min": (0, 60),
          "min_build": (0, 9), "max_build": (0, 9), "urgent_wait_s": (0, 3600), "max_age_s": (300, 7200)}
INTS = ("min_build", "max_build")


def _iso(t):
    return datetime.fromtimestamp(float(t), timezone.utc).isoformat(timespec="seconds") if t else None


def _num(x):
    if isinstance(x, bool) or x is None:
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _path(name):
    return os.path.join(config.DATA, name)


# ---------------------------------------------------------------- setting (one writer: the web process)
def settings_read(env=None):
    """-> {"mode", "mode_source": default|env|setting|kill_file, "param", "source", "source_user", "since", "by", "reason", "invalid"}.
    Never raises. A broken file falls back to the env/default mode (default ``observe``: never silently armed)."""
    env = os.environ if env is None else env
    em = str(env.get("QUOTA_CONTROLLER") or "").strip().lower()
    out = {"mode": em if em in MODES else MODE_DEFAULT, "mode_source": "env" if em in MODES else "default",
           "param": dict(DEFAULTS), "source": "auto", "source_user": None, "since": None, "since_ts": None, "by": None,
           "reason": None, "invalid": False}
    try:
        with open(_path(FILE_SETTING), encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        d = None
    except (OSError, ValueError):
        d, out["invalid"] = None, True
    if isinstance(d, dict):
        if d.get("mode") in MODES:
            out.update(mode=d["mode"], mode_source="setting", since=d.get("since"), since_ts=d.get("since_ts"),
                       by=d.get("by"), reason=d.get("reason"))
        if d.get("source") in quota_source.SOURCES:
            out["source"] = d["source"]
        out["source_user"] = (str(d["source_user"])[:60] or None) if d.get("source_user") else None
        for k, v in (d.get("param") or {}).items():
            z = _num(v)
            if k in LIMITS and z is not None and LIMITS[k][0] <= z <= LIMITS[k][1]:
                out["param"][k] = int(z) if k in INTS else z
    if os.path.exists(_path(FILE_KILL)):
        out.update(mode="off", mode_source="kill_file")
    return out


def check_param(param):
    """Validate requested parameters -> cleaned dict (known keys, inside the limits). Raises ValueError."""
    if param is None:
        return {}
    if not isinstance(param, dict):
        raise ValueError("param must be an object")
    out = {}
    for k, v in param.items():
        if k not in LIMITS:
            raise ValueError("unknown parameter %s" % str(k)[:40])
        if v is None and k == "max_build":
            out[k] = None
            continue
        z = _num(v)
        lo, hi = LIMITS[k]
        if z is None or not lo <= z <= hi:
            raise ValueError("%s must be a number from %g to %g" % (k, lo, hi))
        out[k] = int(z) if k in INTS else z
    return out


def _atomic(path, data):
    # unique per call: the app's own regulation thread and a caller in the same process must never share a temp file
    tmp = "%s.tmp%d-%s" % (path, os.getpid(), uuid.uuid4().hex[:8])
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)


def _append(name, line):
    try:
        with open(_path(name), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        pass


def settings_change(who, mode=None, param=None, source=None, source_user=None, reason="", now=None):
    """The one write path of the setting. -> {"before", "after", "changed"}. Raises ValueError on bad input."""
    t = time.time() if now is None else now
    if mode is not None and mode not in MODES:
        raise ValueError("mode must be off, observe or on")
    if source is not None and source not in quota_source.SOURCES:
        raise ValueError("source must be one of %s" % ", ".join(quota_source.SOURCES))
    new_param = check_param(param)
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    os.makedirs(config.DATA, exist_ok=True)
    with open(_path(FILE_SETTING) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(_path(FILE_SETTING), encoding="utf-8") as f:
                raw = json.load(f)
            raw = raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            raw = {}
        before = settings_read({})["mode"]
        p = dict(raw.get("param") or {})
        p.update(new_param)
        data = dict(raw, format=SETTING_FORMAT, param=p)
        if mode is not None and (mode != raw.get("mode") or not raw.get("since_ts")):
            data.update(mode=mode, since=_iso(t), since_ts=int(t), by=str(who)[:60], reason=reason)
        if source is not None:
            data["source"] = source
        if source_user is not None:
            data["source_user"] = str(source_user)[:60] or None
        if data == raw:
            return {"before": before, "after": before, "changed": False}
        _atomic(_path(FILE_SETTING), data)
        after = settings_read({})["mode"]
        _append(FILE_LOG, {"at": _iso(t), "ts": int(t), "kind": "setting", "by": str(who)[:60], "before": before,
                           "after": after, "param": new_param or None, "source": source, "reason": reason})
        return {"before": before, "after": after, "changed": True}


# ---------------------------------------------------------------- curves
def week_target(t, reset_ts, p):
    """Target in % at time t: 0 at the start of the week, ``target_pct`` at ``reset - before_reset_h``, 100 at the reset."""
    start = reset_ts - p["week_h"] * 3600
    goal_ts = reset_ts - p["before_reset_h"] * 3600
    z = p["target_pct"]
    if t <= start:
        return 0.0
    if t <= goal_ts:
        return z * (t - start) / max(1.0, goal_ts - start)
    if t >= reset_ts:
        return 100.0
    return z + (100.0 - z) * (t - goal_ts) / max(1.0, reset_ts - goal_ts)


def target_pace(p):
    """Target rise in %/h up to the goal time (about 0.58 for 90 % in 156 h)."""
    return p["target_pct"] / max(1.0, p["week_h"] - p["before_reset_h"])


def window_target(t, window, p):
    """Target inside the short window: linear up to ``100 - window_margin_pct`` at its end. None without a window/reset."""
    if not window or not window.get("resets_at"):
        return None
    end = window["resets_at"]
    dur = p["window_h"] * 3600
    share = min(1.0, max(0.0, (t - (end - dur)) / dur))
    return round((100.0 - p["window_margin_pct"]) * share, 1)


def estimate(raw, since_ts, pace, target_pace_, now):
    """Finer number between two whole-percent jumps of the source. If the source reports whole percent, the estimate grows from
    the moment the value last jumped, at the measured pace (else the target pace), and stays below the next whole percent.
    -> (value, estimated). Without a basis: the raw value, not estimated. A source with decimals is never estimated."""
    r = _num(raw)
    if r is None:
        return None, False
    if r != round(r) or not since_ts:
        return r, False
    rate = pace if (pace is not None and pace >= 0) else target_pace_
    if not rate or rate <= 0:
        return r, False
    add = min(0.99, rate * max(0.0, now - float(since_ts)) / 3600.0)
    return (round(r + add, 2), True) if add > 0.004 else (r, False)


def measure_pace(history, now, reset_ts, span_h=6.0):
    """Measured rise in %/h from the own history (last ``span_h`` hours, same week only). None with too little data."""
    pts = [(v["ts"], v["ist"]) for v in history if isinstance(v, dict) and v.get("ist") is not None and v.get("ts")
           and now - span_h * 3600 <= v["ts"] <= now
           and (not reset_ts or v.get("reset_ts") is None or abs(float(v["reset_ts"]) - reset_ts) < 3600)]
    if len(pts) < 2:
        return None
    (t0, a), (t1, b) = pts[0], pts[-1]
    if t1 - t0 < 1800 or b < a:
        return None
    return (b - a) / ((t1 - t0) / 3600.0)


def forecast(ist, pace, now, until_ts):
    if ist is None or pace is None or not until_ts:
        return None
    return round(min(100.0, ist + pace * max(0.0, until_ts - now) / 3600.0), 1)


def pick_reset(reading, last_reset, p, now):
    """Reset time from the source; without it the known predecessor (advanced by whole weeks while it is over)."""
    r = ((reading or {}).get("weekly") or {}).get("resets_at")
    if r:
        return float(round(r)), "source"          # whole seconds: a source may differ by fractions per read
    r = _num(last_reset)
    if not r:
        return None, None
    while r <= now:
        r += p["week_h"] * 3600
    return r, "carried"


# ---------------------------------------------------------------- decision (pure)
def decide(m, p, prev, now):
    """m = {reading, reset_ts, plant{max_build, active_build, busy_build, review}, urgent_waiting, hand_cap, pace, raw_since}.
    prev = last state (``last_switch_ts``, ``target_curve``, ``less_at``). -> decision dict. Pure, clock injected."""
    prev = prev or {}
    pl = m.get("plant") or {}
    max_build = int(pl.get("max_build") or 0)
    cap = int(p["max_build"]) if p.get("max_build") is not None else max_build
    max_b = max(0, min(max_build, cap))
    hand = m.get("hand_cap")
    if isinstance(hand, int) and not isinstance(hand, bool) and hand >= 0:
        max_b = min(max_b, hand)
    floor = 1 if (pl.get("review") or 0) > 0 else 0          # the build side never drops to nothing while reviewers wait on it
    min_b = max(0, min(max(int(p["min_build"]), floor), max_b))
    active = max(0, min(max_b, int(pl.get("active_build") if pl.get("active_build") is not None else max_b)))
    busy = int(pl.get("busy_build") or 0)
    d = {"target_build": active, "action": "hold", "state": "on_plan", "reason": "", "emergency": False, "window_guard": False,
         "reserve": 0, "ahead": False, "min_build": min_b, "max_build": max_b, "hand_cap": hand,
         "ist_pct": None, "ist_raw_pct": None, "ist_estimated": False, "target_pct_now": None, "gap_pct": None,
         "urgent_waiting": int(m.get("urgent_waiting") or 0), "urgent_before_plan": 0}
    reading = m.get("reading")
    if not reading or not m.get("reset_ts"):
        d.update(state="unreadable", reason="usage not readable, holding still")
        return d
    raw = reading["weekly"]["pct"]
    ist, est = estimate(raw, m.get("raw_since"), m.get("pace"), target_pace(p), now)
    soll = week_target(now, m["reset_ts"], p)
    gap = ist - soll
    d.update(ist_pct=round(ist, 2), ist_raw_pct=raw, ist_estimated=est, target_pct_now=round(soll, 2), gap_pct=round(gap, 2))
    window = reading.get("session")
    since_switch = now - (_num(prev.get("last_switch_ts")) or 0)
    fresh = reading["at"] != prev.get("less_at")
    base = prev.get("target_curve")
    waiting = d["urgent_waiting"]
    # a reserve slot goes back as soon as nothing urgent waits any more (the curve value, without the reserve, is the base)
    reserve_before = int((prev.get("decision") or {}).get("reserve") or 0)
    cur = base if (reserve_before and not waiting and isinstance(base, int) and base < active) else active
    cur = max(min_b, min(max_b, cur))
    if ist >= p["emergency_pct"]:
        d.update(state="emergency_brake", emergency=True, reason="emergency brake: week %.0f %% >= %.0f %%" % (ist, p["emergency_pct"]))
        target = min_b
    elif window and window["pct"] >= 100 - p["window_margin_pct"]:
        d.update(state="window_guard", window_guard=True,
                 reason="short window at %.0f %%, %.0f %% stay free" % (window["pct"], p["window_margin_pct"]))
        target = min_b
    else:
        wt = window_target(now, window, p) if window else None
        window_ahead = wt is not None and window["pct"] > wt + p["deadband_pct"]
        target = cur
        if gap < -p["deadband_pct"] and not window_ahead:
            d.update(state="behind_plan", reason="%.1f points behind plan" % -gap)
            if since_switch >= p["more_hold_min"] * 60 - 5:
                target = min(max_b, cur + 1)
            else:
                d["reason"] += ", holding after the last switch"
        elif gap > p["deadband_pct"] or window_ahead:
            d.update(state="ahead_of_plan", ahead=True,
                     reason=("%.1f points ahead of plan" % gap) if not window_ahead else "short window runs faster than its target")
            if cur > min_b and fresh and since_switch >= p["less_hold_min"] * 60 - 5:
                target = cur - 1
                d["less_at"] = reading["at"]
            elif cur > min_b:
                d["reason"] += ", waiting for a fresh measurement" if not fresh else ", short rest after the last switch"
        else:
            d.update(reason="on plan (+-%.0f points)" % p["deadband_pct"])
    d["target_curve"] = max(min_b, min(max_b, target))
    target = d["target_curve"]
    # priority reserve: urgent work waits and every build slot is busy -> one slot more, never while the week is ahead of plan
    if waiting > 0 and busy >= target:
        if d["ahead"]:
            d["urgent_before_plan"] = waiting          # no extra slot: the next freed slot goes to the urgent order
        elif target < max_b:
            d["reserve"] = min(max_b - target, waiting)
            target += d["reserve"]
    d["target_build"] = max(0, min(max_b, target))
    d["action"] = "more" if d["target_build"] > active else "less" if d["target_build"] < active else "hold"
    return d


def sentence(d, mode="on"):
    """One plain-language line for the card."""
    s = d.get("state")
    gap = d.get("gap_pct") or 0.0
    diff = (d.get("target_build") or 0) - (d.get("active_build") if d.get("active_build") is not None else d.get("target_build") or 0)
    if s == "unreadable":
        out = "Usage is not readable right now - the controller holds still and switches nothing."
    elif s == "emergency_brake":
        out = "Emergency brake: the weekly allowance is almost used up, only the minimum runs."
    elif s == "window_guard":
        out = "Short window almost full - the controller throttles and keeps some room free."
    elif d.get("reserve") and diff > 0:
        out = "%+.0f points to plan; urgent orders wait, the controller adds %d slot%s." % (gap, diff, "" if diff == 1 else "s")
    elif s == "behind_plan":
        out = "%.0f points behind plan, %s." % (-gap, ("the controller adds a slot" if diff > 0 else "every slot is running already"))
    elif s == "ahead_of_plan":
        out = "%.0f points ahead of plan, %s.%s" % (
            gap, ("the controller takes a slot away (running orders finish normally)" if diff < 0 else "the controller holds the slots"),
            " Urgent orders get the next free slot." if d.get("urgent_before_plan") else "")
    else:
        out = "On plan (%+.0f points), nothing to do." % gap
    return out + (OBSERVING if mode == "observe" else "")


# ---------------------------------------------------------------- files
def read_jsonl(path, max_lines=5000):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()[-max_lines:]
    except OSError:
        return out
    for z in lines:
        try:
            d = json.loads(z)
        except ValueError:
            continue
        if isinstance(d, dict):
            out.append(d)
    return out


def _trim(path, keep):
    rows = read_jsonl(path, 50000)
    try:
        tmp = path + ".tmp%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            for v in keep(rows):
                f.write(json.dumps(v, sort_keys=True) + "\n")
        os.replace(tmp, path)
    except OSError:
        pass


def state_read():
    try:
        with open(_path(FILE_STATE), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def hand_cap(slot_log, ref_ts, review):
    """The last change of the slot switch by a PERSON after ``ref_ts`` (the controller's last switch or the last mode change) ->
    build slots allowed by it (total - reserved for review), else None. A newer controller line ends the search."""
    for z in reversed(slot_log or []):
        if not isinstance(z, dict):
            continue
        if str(z.get("by") or "") == VON:
            return None
        ts = quota_source.epoch(z.get("at")) or 0
        if ref_ts and ts and ts <= ref_ts:
            return None
        after = z.get("after")
        if isinstance(after, int) and not isinstance(after, bool) and after >= 0:
            return max(0, after - int(review or 0))
        return None
    return None


# ---------------------------------------------------------------- step (the only place that switches)
def _tell_chief(fn, *args, **kw):
    """Tell the Chief about a regulator threshold (company entry C4, docs/chief-events.md); soft, never an error."""
    try:
        from firm import chief_events as _ce
        getattr(_ce, fn)(*args, **kw)
    except Exception:   # noqa: BLE001 - a report must never stop the regulator
        pass


def step(now=None, plant=None, settings=None):
    """One regulation round. ``plant`` = callable -> {max, review, active_total (None = unlimited), busy_build, urgent_waiting}.
    Writes the state file, history and log; in mode ``on`` also the slot switch. Returns the decision (or None when idle).
    Never raises into the loop except through the caller's own guard."""
    now = time.time() if now is None else now
    st = settings or settings_read()
    prev = state_read()
    mode, p = st["mode"], st["param"]
    if mode == "off":
        if prev.get("mode") != "off":
            _atomic(_path(FILE_STATE), {"format": FORMAT, "ts": int(now), "mode": "off", "decision": {"state": "off"}})
        return None
    pl = plant() if plant else None
    if not pl or not pl.get("max") or pl["max"] <= 0:
        _write_idle(prev, now, mode, "unlimited", "The pool is unlimited, there is nothing to control.")
        return None
    reading = quota_source.read(now, st)
    if reading is not None and now - reading["at"] > p["max_age_s"]:
        reading = None
    if reading is None and not quota_source.resolve(st):
        _write_idle(prev, now, mode, "no_source", "No usage source connected - the controller is inert.")
        return None
    review = int(pl.get("review") or 0)
    max_build = max(0, int(pl["max"]) - review)
    total = pl.get("active_total")
    active_real = max_build if total is None else max(0, min(max_build, int(total) - review))
    # observe mode follows its own imaginary slots, so that "what it would do" develops like the real thing
    active = active_real if mode == "on" else int(prev.get("observed_build") if prev.get("observed_build") is not None
                                                  else active_real)
    since_mode = _num(st.get("since_ts")) or 0
    ref = max(_num(prev.get("last_switch_ts")) or 0, since_mode)
    hand = hand_cap(read_jsonl(_path("pool-slots.jsonl"), 200), ref, review)
    hand_ts = int(now) if hand is not None and hand != prev.get("hand_cap") else prev.get("hand_ts")
    if hand is None and prev.get("hand_cap") is not None and (prev.get("hand_ts") or 0) >= since_mode:
        hand = prev["hand_cap"]                   # stays the upper limit until the mode is set again (even after our own switches)
    elif hand is None:
        hand_ts = None
    history = read_jsonl(_path(FILE_HISTORY), 80)          # the pace looks back 6 h = 36 points; the file itself is trimmed hourly
    reset_ts, reset_src = pick_reset(reading, prev.get("reset_ts"), p, now)
    raw = reading["weekly"]["pct"] if reading else None
    raw_since, raw_last = prev.get("raw_since"), prev.get("raw_last")
    if raw is not None and raw != raw_last:
        raw_since, raw_last = int(now), raw
    pace = measure_pace(history, now, reset_ts)
    m = {"reading": reading, "reset_ts": reset_ts, "pace": pace, "raw_since": raw_since, "hand_cap": hand,
         "urgent_waiting": int(pl.get("urgent_waiting") or 0),
         "plant": {"max_build": max_build, "active_build": active, "busy_build": int(pl.get("busy_build") or 0), "review": review}}
    d = decide(m, p, prev, now)
    d["active_build"] = active
    before = (prev.get("decision") or {}).get("state")
    if before and before != d["state"]:
        _tell_chief("quota_regulator", d["state"], before, d.get("reason") or "")
    switched = False
    new_total = d["target_build"] + review
    if d["target_build"] != active and mode == "on":
        try:
            pool_slots.set_active(new_total, int(pl["max"]), VON)
            switched = True
        except ValueError:
            pass
    if d["target_build"] != active:
        _append(FILE_LOG, {"at": _iso(now), "ts": int(now), "kind": "switch", "before": active, "after": d["target_build"],
                           "state": d["state"], "reason": d["reason"], "observed_only": mode != "on",
                           "gap_pct": d.get("gap_pct")})
    new = {"format": FORMAT, "ts": int(now), "mode": mode, "reset_ts": reset_ts, "reset_source": reset_src,
           "reading": reading, "pace": pace, "raw_since": raw_since, "raw_last": raw_last, "decision": d,
           "sentence": sentence(d, mode), "plant": dict(m["plant"], max=int(pl["max"]), active_total=total),
           "target_curve": d.get("target_curve", prev.get("target_curve")),
           "last_switch_ts": int(now) if (switched or (mode != "on" and d["target_build"] != active)) else prev.get("last_switch_ts"),
           "less_at": d.get("less_at", prev.get("less_at")),
           "observed_build": d["target_build"] if mode != "on" else None, "switched": switched,
           "hand_cap": hand, "hand_ts": hand_ts}
    _history(prev, history, new, now)
    _atomic(_path(FILE_STATE), new)
    return d


def _write_idle(prev, now, mode, state, text):
    if prev.get("decision", {}).get("state") == state and prev.get("mode") == mode and now - (prev.get("ts") or 0) < 3600:
        return                                      # nothing to say twice: no disk noise for an inert controller
    _atomic(_path(FILE_STATE), {"format": FORMAT, "ts": int(now), "mode": mode, "decision": {"state": state}, "sentence": text})


def _history(prev, history, new, now):
    """One point every 10 minutes while a reading exists; once an hour the history is cut to 14 days and the log to its tail."""
    last = max((v.get("ts") or 0 for v in history), default=0)
    r = new.get("reading") or {}
    if r and now - last >= HISTORY_EVERY_S:
        d = new["decision"]
        _append(FILE_HISTORY, {"ts": int(now), "ist": d.get("ist_pct"), "window": (r.get("session") or {}).get("pct"),
                               "reset_ts": new.get("reset_ts"), "build": d.get("active_build")})
    if now - (_num(prev.get("trimmed_ts")) or 0) > 3600:
        _trim(_path(FILE_HISTORY), lambda rows: [v for v in rows if now - (v.get("ts") or 0) <= HISTORY_DAYS * 86400])
        _trim(_path(FILE_LOG), lambda rows: rows[-LOG_MAX:])
        new["trimmed_ts"] = int(now)
    else:
        new["trimmed_ts"] = prev.get("trimmed_ts")


# ---------------------------------------------------------------- view (format quota-controller/1)
def curve(history, reset_ts, p, now, pace):
    if not reset_ts:
        return None
    start = reset_ts - p["week_h"] * 3600
    goal = reset_ts - p["before_reset_h"] * 3600
    ist = [{"ts": int(v["ts"]), "pct": v["ist"]} for v in history
           if isinstance(v, dict) and v.get("ist") is not None and start <= (v.get("ts") or 0) <= now]
    if len(ist) > 400:                                  # a full week is ~1000 points: thin out evenly, always keep the last one
        sampled = ist[::-(-len(ist) // 400)]
        ist = sampled if sampled[-1] is ist[-1] else sampled + [ist[-1]]
    last = ist[-1]["pct"] if ist else None
    prog = []
    if last is not None and pace is not None:
        prog = [{"ts": int(now), "pct": last}, {"ts": int(goal), "pct": forecast(last, pace, now, goal)},
                {"ts": int(reset_ts), "pct": forecast(last, pace, now, reset_ts)}]
        prog = [x for x in prog if x["ts"] >= int(now)]
    return {"start_ts": int(start), "goal_ts": int(goal), "reset_ts": int(reset_ts), "target_pct": p["target_pct"],
            "target": [{"ts": int(start), "pct": 0.0}, {"ts": int(goal), "pct": p["target_pct"]}, {"ts": int(reset_ts), "pct": 100.0}],
            "actual": ist, "forecast": prog, "now_ts": int(now)}


OBSERVING = " (observing only)"


def _sentence_for(text, mode):
    """The stored sentence belongs to the mode of the last round; the card shows the CURRENT mode at once."""
    if mode == "off":
        return "The controller is off - slots are set by hand."
    if not text:
        return "No measurement yet."
    text = text[:-len(OBSERVING)] if text.endswith(OBSERVING) else text
    return text + OBSERVING if mode == "observe" else text


def view(now=None, settings=None):
    """Snapshot for the cockpit (additive fields only, contract docs/quota-controller.md). Target curve, estimate and gap are
    recomputed on every call, never only at the last regulation round."""
    now = time.time() if now is None else now
    st = settings or settings_read()
    p, s = st["param"], state_read()
    d = s.get("decision") or {}
    reading = s.get("reading") or {}
    reset_ts = s.get("reset_ts")
    pace = s.get("pace")
    roh = (reading.get("weekly") or {}).get("pct")
    ist, est = (estimate(roh, s.get("raw_since"), pace, target_pace(p), now) if roh is not None else (None, False))
    soll = round(week_target(now, reset_ts, p), 2) if reset_ts and roh is not None else None
    gap = round(ist - soll, 2) if ist is not None and soll is not None else None
    goal_ts = reset_ts - p["before_reset_h"] * 3600 if reset_ts else None
    win = reading.get("session")
    pg = forecast(ist, pace, now, goal_ts) if goal_ts else None
    log = [z for z in reversed(read_jsonl(_path(FILE_LOG), 200))][:30]
    age = max(0, int(now - reading["at"])) if reading.get("at") else None
    stale = s.get("ts") is not None and now - s["ts"] > 300
    return {
        "format": FORMAT, "stamp": s.get("ts"), "mode": st["mode"], "mode_source": st["mode_source"], "mode_since": st.get("since"),
        "mode_by": st.get("by"), "setting_invalid": bool(st.get("invalid")), "param": p, "source": st.get("source"),
        "source_in_use": reading.get("source") or quota_source.resolve(st),
        "plan": reading.get("plan"), "readable": bool(reading) and d.get("state") != "unreadable",
        "short_window": bool(win),
        "state": d.get("state") or ("off" if st["mode"] == "off" else "unknown"),
        "sentence": _sentence_for(s.get("sentence"), st["mode"]),
        "stale": stale,
        "week": {"actual_pct": ist, "target_pct": soll, "gap_pct": gap, "reset": _iso(reset_ts), "goal": _iso(goal_ts),
                 "goal_pct": p["target_pct"], "pace_actual": round(pace, 3) if pace is not None else None,
                 "pace_target": round(target_pace(p), 3), "forecast_goal_pct": pg,
                 "forecast_reset_pct": forecast(ist, pace, now, reset_ts) if reset_ts else None,
                 "raw_pct": roh, "estimated": est, "reset_source": s.get("reset_source")},
        "measurement": {"measured": _iso(reading.get("at")), "age_s": age, "calculated": _iso(s.get("ts")),
                        "calculated_age_s": max(0, int(now - s["ts"])) if s.get("ts") else None},
        "window": ({"pct": win["pct"], "target_pct": window_target(now, win, p), "resets": _iso(win.get("resets_at")),
                    "margin_pct": p["window_margin_pct"]} if win else None),
        "slots": {"build_active": (s.get("plant") or {}).get("active_build"), "build_target": d.get("target_build"),
                  "build_min": d.get("min_build"), "build_max": d.get("max_build"), "busy": (s.get("plant") or {}).get("busy_build"),
                  "review_reserved": (s.get("plant") or {}).get("review"), "hand_cap": d.get("hand_cap"),
                  "reserve": d.get("reserve") or 0, "urgent_waiting": d.get("urgent_waiting") or 0,
                  "urgent_before_plan": d.get("urgent_before_plan") or 0, "switched": bool(s.get("switched"))},
        "curve": curve(read_jsonl(_path(FILE_HISTORY), 3000), reset_ts, p, now, pace),
        "events": log,
        "next_round": _iso((s.get("ts") or now) + 60),
    }
