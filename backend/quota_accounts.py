"""Quota controller per provider account (plan entry Q2, docs/quota-accounts.md).

``quota_controller.py`` regulates ONE usage source through the pool's slot switch. With the company core on
(``AIWERKSTATT_FIRM`` plus the areas ``accounts`` and ``quota``) every provider account of ``firm/accounts.py`` gets its
own controller instead, built from the same rules (target curve, dead band and damping, emergency brake, priority reserve,
hand limit, modes off/observe/on with default observe):

* **Measurement per kind.** ``subscription``: the account's usage source (percent of the plan week + reset), exactly what
  the single controller reads; a plan that counts per calendar month (GitHub Copilot) runs its curve over the month
  and reads the percent of its monthly budget (docs/providers-copilot.md). ``api_key``: tokens of the account's budget window from the usage ledger, in percent of the
  token budget; the curve runs over that window (day, week or month) and the goal lead scales with it (12 h of a week =
  about 7 % of any window). ``local``: nothing to measure; only its fixed ``max_concurrent`` applies.
* **Control variable = build slots of this account.** The controller sets a cap: how many build runs on this account may
  run at the same time. The orchestrator asks ``limit_for`` before it starts a build run; an order whose account is at its
  cap waits in the queue while orders of every other account keep starting (``Orchestrator._account_full``). Running work
  is never stopped. Reviewer runs never wait on an account cap: review work has its own reserved slots.
* **Priority reserve** counts urgent orders and issue work of this account (descriptor ``issue``) that wait while every
  slot of the account is busy - one extra slot, never while the account is ahead of plan.
* **Budget spent** (API key at 100 % of its budget): cap 0, nothing new starts on that key, not even reserve work.
* **Hand limit** is set per account through the API (``PUT /api/firm/quota/<id>``) and stays the upper limit until the
  mode is set again.
* **observe** computes and logs what it would do but never limits anything; **off** does nothing. The global kill file
  ``quota-controller-OFF`` switches every controller off. A state older than ``max_age_s`` is never enforced.

Files per account under ``<data>/quota-accounts/<id>/``: ``setting.json`` (one writer: the web process), ``state.json``,
``history.jsonl`` (a point every 10 minutes, 14 days), ``log.jsonl``. The rules are the pure functions of
``quota_controller`` - one implementation, two plants.
"""
import fcntl
import json
import os
import time

import config
import planlimit
import quota_controller as qc
from firm import accounts, switches

FORMAT = "account-quota/1"
SETTING_FORMAT = "account-quota-setting/1"
DIRNAME = "quota-accounts"
IDLE_STATES = ("off", "disabled", "no_source", "no_budget", "local", "unlimited")
_UNSET = object()


def enabled():
    """Master switch on and both areas on (the controllers need the accounts)."""
    return switches.enabled("accounts") and switches.enabled("quota")


def _dir(aid):
    if not isinstance(aid, str) or not accounts._ID.match(aid):
        raise ValueError("bad account id")
    return os.path.join(config.DATA, DIRNAME, aid)


def _p(aid, name):
    return os.path.join(_dir(aid), name)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _append(aid, line):
    try:
        os.makedirs(_dir(aid), exist_ok=True)
        with open(_p(aid, "log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        pass


def _int_or_none(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


# ---------------------------------------------------------------- setting per account
def setting_read(aid, env=None):
    """-> {"mode", "mode_source": default|env|setting|kill_file, "param" (overrides only), "since", "since_ts", "by",
    "reason", "hand_cap", "hand_ts"}. Never raises; a broken file is never armed (default observe)."""
    env = os.environ if env is None else env
    em = str(env.get("QUOTA_CONTROLLER") or "").strip().lower()
    out = {"mode": em if em in qc.MODES else qc.MODE_DEFAULT, "mode_source": "env" if em in qc.MODES else "default",
           "param": {}, "since": None, "since_ts": None, "by": None, "reason": None, "hand_cap": None, "hand_ts": None}
    d = _read_json(_p(aid, "setting.json"))
    if d.get("mode") in qc.MODES:
        out.update(mode=d["mode"], mode_source="setting", since=d.get("since"), since_ts=d.get("since_ts"),
                   by=d.get("by"), reason=d.get("reason"))
    for k, v in (d.get("param") or {}).items():
        z = qc._num(v)
        if k in qc.LIMITS and z is not None and qc.LIMITS[k][0] <= z <= qc.LIMITS[k][1]:
            out["param"][k] = int(z) if k in qc.INTS else z
    if _int_or_none(d.get("hand_cap")) is not None:
        out.update(hand_cap=d["hand_cap"], hand_ts=d.get("hand_ts"))
    if os.path.exists(os.path.join(config.DATA, qc.FILE_KILL)):
        out.update(mode="off", mode_source="kill_file")
    return out


def setting_change(aid, who, mode=None, param=None, hand_cap=_UNSET, reason="", now=None):
    """The one write path of an account's setting. Setting the mode (even to the same value) ends a hand limit.
    ``hand_cap`` = whole number >= 0 (upper limit of this account's build slots) or None (clear). Raises ValueError."""
    t = time.time() if now is None else now
    if mode is not None and mode not in qc.MODES:
        raise ValueError("mode must be off, observe or on")
    new_param = qc.check_param(param)
    if hand_cap is not _UNSET and hand_cap is not None and _int_or_none(hand_cap) is None:
        raise ValueError("hand_cap must be a whole number from 0, or null")
    if hand_cap is not _UNSET and hand_cap is not None and hand_cap > 99:
        raise ValueError("hand_cap must be at most 99")
    reason = " ".join(str(reason or "").split())[:qc.REASON_MAX]
    who = str(who)[:60]
    os.makedirs(_dir(aid), exist_ok=True)
    with open(_p(aid, "setting.json") + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        raw = _read_json(_p(aid, "setting.json"))
        before = setting_read(aid, {})
        p = dict(raw.get("param") or {})
        p.update(new_param)
        data = dict(raw, format=SETTING_FORMAT, param=p)
        if mode is not None:
            data.update(mode=mode, since=qc._iso(t), since_ts=int(t), by=who, reason=reason)
            data.pop("hand_cap", None)
            data.pop("hand_ts", None)
        if hand_cap is not _UNSET:
            if hand_cap is None:
                data.pop("hand_cap", None)
                data.pop("hand_ts", None)
            else:
                data.update(hand_cap=int(hand_cap), hand_ts=int(t))
        if data == raw:
            return {"before": before["mode"], "after": before["mode"], "changed": False}
        qc._atomic(_p(aid, "setting.json"), data)
        after = setting_read(aid, {})
        if mode is not None or new_param:
            _append(aid, {"at": qc._iso(t), "ts": int(t), "kind": "setting", "by": who, "before": before["mode"],
                          "after": after["mode"], "param": new_param or None, "reason": reason})
        if hand_cap is not _UNSET and before["hand_cap"] != after["hand_cap"]:
            _append(aid, {"at": qc._iso(t), "ts": int(t), "kind": "hand", "by": who, "before": before["hand_cap"],
                          "after": after["hand_cap"], "reason": reason})
        return {"before": before["mode"], "after": after["mode"], "changed": True}


# ---------------------------------------------------------------- parameters per kind
def window_of(account, now):
    """(start, end, kind) of the account's regulation window: the plan week for a subscription is taken from the source
    (None here), the budget window for an API key from its calendar window, the calendar month (UTC) for a plan that
    counts per month (GitHub Copilot, docs/providers-copilot.md)."""
    if account["kind"] == "api_key":
        start, end = accounts.window_bounds(account["window"], now)
        return start, end, account["window"]
    if monthly(account):
        start, end = accounts.window_bounds("month", now)
        return start, end, "month"
    return None, None, "week"


def monthly(account):
    """True for a subscription whose plan counts per calendar month (Copilot)."""
    return accounts.plan_window(account) == "month"


def _decimals(account):
    """Readings with decimals are never estimated between whole percent (API key ledger, Copilot's credit numbers)."""
    return account["kind"] == "api_key" or monthly(account)


def params(account, setting, now):
    """Effective parameters: defaults, scaled to the budget window for an API key, then the account's overrides. The window
    length of an API key is fixed by its window and never taken from an override."""
    p = dict(qc.DEFAULTS)
    wh = None
    if account["kind"] == "api_key" or monthly(account):
        start, end, _ = window_of(account, now)
        wh = (end - start) / 3600.0
        p["week_h"] = wh
        p["before_reset_h"] = round(qc.DEFAULTS["before_reset_h"] * wh / qc.DEFAULTS["week_h"], 3)
    p.update(setting.get("param") or {})
    if wh is not None:
        p["week_h"] = wh
    p["before_reset_h"] = min(p["before_reset_h"], p["week_h"] / 2.0)
    return p


def ledger_reading(account, now):
    """Reading of an API key from the usage ledger: percent of the token budget in the current window (may pass 100).
    None without a budget."""
    b = account.get("budget_tokens")
    if account["kind"] != "api_key" or not b:
        return None
    u = accounts.usage(account["id"], account["window"], now)
    return {"source": "ledger", "plan": None, "at": float(now), "tokens": u["tokens"], "budget": int(b),
            "weekly": {"pct": round(u["tokens"] * 100.0 / b, 2), "resets_at": u["end"]}, "session": None}


# ---------------------------------------------------------------- the cap the orchestrator obeys
def state_read(aid):
    try:
        return _read_json(_p(aid, "state.json"))
    except ValueError:
        return {}


def controller_cap(aid, now=None):
    """The cap the controller enforces for this account right now, or None (no limit). Only mode ``on`` limits; a state
    older than its ``max_age_s`` (the loop stopped) is never enforced."""
    now = time.time() if now is None else now
    st = setting_read(aid)
    if st["mode"] != "on":
        return None
    s = state_read(aid)
    cap = s.get("cap")
    if s.get("mode") != "on" or _int_or_none(cap) is None:
        return None
    if now - (s.get("ts") or 0) > float(s.get("max_age_s") or qc.DEFAULTS["max_age_s"]):
        return None
    return cap


def limit_for(account, now=None):
    """Upper limit of simultaneous build runs on ``account`` (dict from firm/accounts), or None = no limit. The fixed
    ``max_concurrent`` of a local account and the controller's cap both apply; the smaller one wins."""
    if not account:
        return None
    caps = []
    if account["kind"] == "local" and account.get("max_concurrent"):
        caps.append(int(account["max_concurrent"]))
    c = controller_cap(account["id"], now)
    if c is not None:
        caps.append(c)
    return min(caps) if caps else None


# ---------------------------------------------------------------- one regulation round per account
def _idle(aid, prev, now, mode, state, plant_acct=None, extra=None):
    """Write an idle state (nothing is limited) without disk noise: the same idle state is rewritten at most hourly."""
    same = (prev.get("decision") or {}).get("state") == state and prev.get("mode") == mode
    if same and now - (prev.get("ts") or 0) < 3600 and not extra:
        return None
    new = {"format": FORMAT, "ts": int(now), "mode": mode, "decision": {"state": state}, "cap": None,
           "plant": plant_acct or {}}
    new.update(extra or {})
    os.makedirs(_dir(aid), exist_ok=True)
    qc._atomic(_p(aid, "state.json"), new)
    return None


def step_one(account, plant, reader=None, now=None):
    """One round for one account. ``plant`` = {"max", "review", "accounts": {id: {busy, waiting, urgent_waiting}}};
    ``reader`` = fn(account) -> usage-source reading (subscription). Returns the decision, or None when idle."""
    now = time.time() if now is None else now
    aid = account["id"]
    st = setting_read(aid)
    prev = state_read(aid)
    mode = st["mode"]
    pa = dict(((plant or {}).get("accounts") or {}).get(aid) or {})
    pa = {"busy": int(pa.get("busy") or 0), "waiting": int(pa.get("waiting") or 0),
          "urgent_waiting": int(pa.get("urgent_waiting") or 0)}
    if mode == "off":
        return _idle(aid, prev, now, mode, "off", pa)
    if not account.get("enabled"):
        return _idle(aid, prev, now, mode, "disabled", pa)
    if account["kind"] == "local":
        return _idle(aid, prev, now, mode, "local", pa)
    p = params(account, st, now)
    review = int((plant or {}).get("review") or 0)
    pool_max = int((plant or {}).get("max") or 0)
    max_b = max(0, pool_max - review) if pool_max > 0 else (int(p["max_build"]) if p.get("max_build") is not None else 0)
    if max_b <= 0:
        return _idle(aid, prev, now, mode, "unlimited", pa)
    if account["kind"] == "api_key":
        if not account.get("budget_tokens"):
            return _idle(aid, prev, now, mode, "no_budget", pa)
        reading = ledger_reading(account, now)
    else:
        reading = None
        if reader is not None:
            try:
                reading = reader(account)
            except Exception:
                reading = None
        if reading is not None and now - reading["at"] > p["max_age_s"]:
            reading = None
        if reading is None and (account.get("source") == "none" or reader is None or not prev.get("had_reading")):
            return _idle(aid, prev, now, mode, "no_source", pa)
        if reading is None and now - (qc._num(prev.get("unreadable_since")) or now) > p["max_age_s"]:
            # unreadable for too long: stop limiting instead of holding an old cap without any measurement
            return _idle(aid, prev, now, mode, "no_source", pa, {"had_reading": False})
    history = qc.read_jsonl(_p(aid, "history.jsonl"), 80)
    if account["kind"] == "api_key":
        reset_ts, reset_src = float(reading["weekly"]["resets_at"]), "window"
        raw_since = raw_last = None                         # the ledger has decimals: never estimated
    elif monthly(account):
        # Copilot: the reset the CLI reported, else the end of the calendar month (the documented reset)
        reset_ts, reset_src = qc.pick_reset(reading, prev.get("reset_ts"), p, now)
        if not reset_ts or reset_ts <= now:
            reset_ts, reset_src = window_of(account, now)[1], "window"
        raw_since = raw_last = None                         # credit numbers have decimals: never estimated
    else:
        reset_ts, reset_src = qc.pick_reset(reading, prev.get("reset_ts"), p, now)
        raw = reading["weekly"]["pct"] if reading else None
        raw_since, raw_last = prev.get("raw_since"), prev.get("raw_last")
        if raw is not None and raw != raw_last:
            raw_since, raw_last = int(now), raw
    pace = qc.measure_pace(history, now, reset_ts)
    # the account's current cap: the enforced one while armed, else what observe has been following, else every slot
    if prev.get("mode") == "on" and _int_or_none(prev.get("cap")) is not None:
        active = prev["cap"]
    elif _int_or_none(prev.get("observed_cap")) is not None:
        active = prev["observed_cap"]
    else:
        active = max_b
    active = max(0, min(max_b, active))
    hand = st["hand_cap"]
    m = {"reading": reading, "reset_ts": reset_ts, "pace": pace, "raw_since": raw_since, "hand_cap": hand,
         "urgent_waiting": pa["urgent_waiting"],
         "plant": {"max_build": max_b, "active_build": active, "busy_build": pa["busy"], "review": 0}}
    since_mode = qc._num(st.get("since_ts")) or 0
    prev_for = dict(prev)
    if since_mode > (qc._num(prev.get("last_switch_ts")) or 0):
        prev_for["last_switch_ts"] = since_mode            # a mode change counts like a switch for the damping
    d = qc.decide(m, p, prev_for, now)
    if account["kind"] == "api_key" and d.get("ist_pct") is not None and d["ist_pct"] >= 100.0:
        d.update(state="budget_spent", emergency=True, reserve=0, target_build=0, target_curve=0,
                 reason="token budget of the window is used up: nothing new starts on this key")
    elif monthly(account) and _month_spent(reading):
        d.update(state="budget_spent", emergency=True, reserve=0, target_build=0, target_curve=0,
                 reason="the monthly allowance is used up: nothing new starts on this account until the reset")
    d["active_build"] = active
    before = (prev.get("decision") or {}).get("state")
    if before and before != d["state"]:
        qc._tell_chief("quota_account", aid, d["state"], before, d.get("reason") or "")
    d["action"] = "more" if d["target_build"] > active else "less" if d["target_build"] < active else "hold"
    changed = d["target_build"] != active
    if changed:
        _append(aid, {"at": qc._iso(now), "ts": int(now), "kind": "switch", "before": active, "after": d["target_build"],
                      "state": d["state"], "reason": d["reason"], "observed_only": mode != "on", "gap_pct": d.get("gap_pct")})
    new = {"format": FORMAT, "ts": int(now), "mode": mode, "kind": account["kind"], "reset_ts": reset_ts,
           "reset_source": reset_src, "reading": reading, "pace": pace, "raw_since": raw_since, "raw_last": raw_last,
           "decision": d, "cap": d["target_build"] if mode == "on" else None,
           "observed_cap": d["target_build"] if mode != "on" else None,
           "target_curve": d.get("target_curve", prev.get("target_curve")),
           "last_switch_ts": int(now) if changed else prev.get("last_switch_ts"),
           "less_at": d.get("less_at", prev.get("less_at")), "max_age_s": p["max_age_s"],
           "had_reading": bool(reading) or bool(prev.get("had_reading")),
           "unreadable_since": None if reading else (prev.get("unreadable_since") or int(now)),
           "plant": dict(pa, max_build=max_b, review=review)}
    _history(aid, prev, history, new, now)
    qc._atomic(_p(aid, "state.json"), new)
    return d


def _month_spent(reading):
    """Copilot: used up = 100 % of the person's budget (GitHub's or the one set in the app) and no paid additional usage
    allowed (with additional usage on, work may go on: the controller's curve still brakes before the end)."""
    m = (reading or {}).get("monthly") or {}
    pct = m.get("pct")
    if pct is None or pct < 100.0:
        return False
    return m.get("basis") == "own_budget" or not m.get("overage_allowed")


def _history(aid, prev, history, new, now):
    last = max((v.get("ts") or 0 for v in history), default=0)
    if new.get("reading") and now - last >= qc.HISTORY_EVERY_S:
        d = new["decision"]
        try:
            with open(_p(aid, "history.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": int(now), "ist": d.get("ist_pct"), "reset_ts": new.get("reset_ts"),
                                    "build": d.get("active_build")}, sort_keys=True) + "\n")
        except OSError:
            pass
    if now - (qc._num(prev.get("trimmed_ts")) or 0) > 3600:
        qc._trim(_p(aid, "history.jsonl"), lambda rows: [v for v in rows if now - (v.get("ts") or 0) <= qc.HISTORY_DAYS * 86400])
        qc._trim(_p(aid, "log.jsonl"), lambda rows: rows[-qc.LOG_MAX:])
        new["trimmed_ts"] = int(now)
    else:
        new["trimmed_ts"] = prev.get("trimmed_ts")


def step_all(plant=None, readers=None, usage_dir=None, now=None):
    """One round for every account. ``plant`` = callable -> plant dict (see ``step_one``); ``readers`` = {kind: fn(account)};
    ``usage_dir`` = the runners' usage files, folded into the ledger first. Returns {account id: decision or None}.
    One broken account never stops the others."""
    if not enabled():
        return {}
    now = time.time() if now is None else now
    if usage_dir:
        try:
            accounts.ingest_usage(usage_dir)
        except Exception:
            pass
    pl = plant() if plant else {}
    out = {}
    for a in accounts.list_accounts():
        try:
            out[a["id"]] = step_one(a, pl, (readers or {}).get(a["kind"]), now)
        except Exception:
            out[a["id"]] = None
    return out


# ---------------------------------------------------------------- view (format account-quota/1)
def _sentence_state(account, st, s):
    if st["mode"] == "off":
        return "off"
    d = s.get("decision") or {}
    return d.get("state") or ("local" if account["kind"] == "local" else "unknown")


def view_one(account, now=None, label=None):
    now = time.time() if now is None else now
    aid = account["id"]
    st = setting_read(aid)
    s = state_read(aid)
    p = params(account, st, now)
    d = s.get("decision") or {}
    reading = s.get("reading") or {}
    reset_ts = s.get("reset_ts")
    pace = s.get("pace")
    roh = (reading.get("weekly") or {}).get("pct")
    if roh is not None and _decimals(account):
        ist, est = roh, False
    elif roh is not None:
        ist, est = qc.estimate(roh, s.get("raw_since"), pace, qc.target_pace(p), now)
    else:
        ist, est = None, False
    soll = round(qc.week_target(now, reset_ts, p), 2) if reset_ts and roh is not None else None
    gap = round(ist - soll, 2) if ist is not None and soll is not None else None
    goal_ts = reset_ts - p["before_reset_h"] * 3600 if reset_ts else None
    win = reading.get("session")
    pl = s.get("plant") or {}
    state = _sentence_state(account, st, s)
    if not account.get("enabled") and st["mode"] != "off":
        state = "disabled"
    log = [z for z in reversed(qc.read_jsonl(_p(aid, "log.jsonl"), 200))][:30]
    cap = controller_cap(aid, now)
    win_kind = account["window"] if account["kind"] == "api_key" else ("month" if monthly(account) else "week")
    window = None
    if reset_ts:
        window = {"kind": win_kind, "start": qc._iso(reset_ts - p["week_h"] * 3600), "reset": qc._iso(reset_ts),
                  "goal": qc._iso(goal_ts)}
    tokens = None
    if account["kind"] == "api_key":
        u = accounts.usage(aid, account["window"], now)
        tokens = {"used": u["tokens"], "budget": account.get("budget_tokens")}
    return {
        "id": aid, "name": account["name"], "provider": account["provider"], "provider_label": label or account["provider"],
        "kind": account["kind"], "enabled": bool(account.get("enabled")),
        "mode": st["mode"], "mode_source": st["mode_source"], "mode_since": st.get("since"), "mode_by": st.get("by"),
        "state": state, "readable": bool(reading) and d.get("state") not in ("unreadable",) and state not in IDLE_STATES,
        "stale": s.get("ts") is not None and now - s["ts"] > 300 and st["mode"] != "off",
        "window": window,
        "week": {"actual_pct": ist, "target_pct": soll, "gap_pct": gap, "goal_pct": p["target_pct"],
                 "forecast_goal_pct": qc.forecast(ist, pace, now, goal_ts) if goal_ts else None,
                 "estimated": est, "raw_pct": roh},
        "tokens": tokens,
        # Copilot: left this month in the plan's unit (AI credits / premium requests), as the CLI reported it
        "credits": _credits_view(reading.get("monthly"), account),
        "short_window": ({"pct": win["pct"], "target_pct": qc.window_target(now, win, p)} if win else None),
        "slots": {"cap": cap if cap is not None else (s.get("observed_cap") if st["mode"] == "observe" else None),
                  "target": d.get("target_build"), "min": d.get("min_build"), "max": d.get("max_build"),
                  "busy": int(pl.get("busy") or 0), "waiting": int(pl.get("waiting") or 0),
                  "reserve": int(d.get("reserve") or 0), "urgent_waiting": int(pl.get("urgent_waiting") or 0),
                  "hand_cap": st["hand_cap"], "max_concurrent": account.get("max_concurrent"),
                  "enforced": cap is not None or bool(account["kind"] == "local" and account.get("max_concurrent"))},
        "measurement": {"measured": qc._iso(reading.get("at")),
                        "age_s": max(0, int(now - reading["at"])) if reading.get("at") else None},
        "curve": qc.curve(qc.read_jsonl(_p(aid, "history.jsonl"), 3000), reset_ts, p, now, pace)
        if reset_ts and state not in IDLE_STATES else None,
        "events": [{"at": e.get("at"), "kind": e.get("kind"), "before": e.get("before"), "after": e.get("after"),
                    "observed_only": bool(e.get("observed_only")), "state": e.get("state"), "reason": e.get("reason")}
                   for e in log],
        "param": p,
    }


def _credits_view(m, account):
    if not monthly(account):
        return None
    if not isinstance(m, dict) or not m:
        try:   # no controller reading (e.g. only consumption known): show what the CLI reported anyway
            m = planlimit.copilot_month(account["id"], account.get("secret_ref") != "own",
                                        account.get("budget_credits")) or {}
        except Exception:
            m = {}
    return {"basis": m.get("basis"), "unit": m.get("unit"), "used": m.get("used"), "limit": m.get("limit"),
            "remaining": m.get("remaining"), "pct": m.get("pct"), "resets_at": m.get("resets_at"),
            "overage_allowed": bool(m.get("overage_allowed")), "budget": account.get("budget_credits")}


def view_all(now=None, labels=None):
    """Snapshot for ``GET /api/firm/quota``. ``labels`` = {provider id: display label}."""
    now = time.time() if now is None else now
    out = [view_one(a, now, (labels or {}).get(a["provider"])) for a in accounts.list_accounts()]
    return {"format": FORMAT, "kill": os.path.exists(os.path.join(config.DATA, qc.FILE_KILL)), "modes": list(qc.MODES),
            "accounts": out}
