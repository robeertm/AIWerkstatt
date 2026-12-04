"""Plan status (session / weekly use of a subscription) as reported by the unmodified CLI itself.

Where the numbers come from: the agent runner drives the provider's own, unmodified command line tool. While a run
is going, the Claude CLI prints a ``rate_limit_event`` into its stream output with the plan windows of the account it
runs on (share used, reset time). The runner writes the latest of those into ``<events>/plan/<provider>[-<account>].json``
(``agent-runner/session.py`` ``write_plan``); this module only reads those files.

What this module deliberately does NOT do: it never signs anyone in, never builds a sign-in link, never
uses the CLI's client id, never sends a User-Agent of another program and never calls a provider endpoint. The terms of
the provider allow third-party apps to use the unmodified CLI, not to offer their own sign-in to the consumer service
or to act as the CLI (see docs/security.md, "Provider sign-in"). A test guards this (tests/test_no_client_impersonation.py).

Consequences, stated honestly: the numbers exist only for accounts that run on a subscription sign-in (an API key has
no plan windows), they are as fresh as the last run's last event, and they show nothing before the first run.
"""
import json
import os
import time
from datetime import datetime, timezone

EVENTS_DIR = os.environ.get("AIWERKSTATT_EVENTS_DIR", "/events")
PLAN_DIR = os.path.join(EVENTS_DIR, "plan")
STALE_S = 6 * 3600          # a reading older than this is shown as stale (the controller has its own, stricter limit)
_LEGACY_PREFIXES = ("planlimit_token:", "planlimit_pkce:")


def _iso(ts):
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slot(d):
    if not isinstance(d, dict):
        return None
    pct = d.get("pct")
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not 0 <= pct <= 100:
        return None
    return {"pct": round(float(pct), 1), "resets_at": _iso(d.get("resets_at")), "at": d.get("at")}


def readings(provider="claude"):
    """Every plan file of ``provider``: [{"account", "at", "status", "session", "weekly"}], newest first."""
    out = []
    try:
        names = sorted(os.listdir(PLAN_DIR))
    except OSError:
        return out
    for n in names:
        if not n.endswith(".json") or not (n == provider + ".json" or n.startswith(provider + "-")):
            continue
        try:
            with open(os.path.join(PLAN_DIR, n), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or str(d.get("provider") or provider) != provider:
            continue
        r = {"account": str(d.get("account") or ""), "at": d.get("at") if isinstance(d.get("at"), (int, float)) else None,
             "status": str(d.get("status") or ""), "session": _slot(d.get("session")), "weekly": _slot(d.get("weekly"))}
        if r["at"] and (r["session"] or r["weekly"]):
            out.append(r)
    out.sort(key=lambda r: r["at"], reverse=True)
    return out


def pick(account=None, provider="claude"):
    """The reading for ``account`` (exact match). Without an account: the provider-wide one (runs without an account),
    else the only account that reported; None when several accounts reported (ambiguous - choose one per account)."""
    rs = readings(provider)
    if account:
        return next((r for r in rs if r["account"] == str(account)), None)
    wide = [r for r in rs if not r["account"]]
    if wide:
        return wide[0]
    return rs[0] if len({r["account"] for r in rs}) == 1 else None


def get_status(user=None, account=None, now=None):
    """Plan status for the cockpit. ``user`` is accepted for compatibility and ignored: the numbers belong to the account
    the runs use, not to a person. Never raises; returns a plain dict."""
    now = time.time() if now is None else now
    r = pick(account)
    if not r:
        return {"available": False, "source": "cli"}
    return {"available": True, "source": "cli", "account": r["account"], "status": r["status"],
            "at": r["at"], "stale": now - r["at"] > STALE_S,
            "session": r["session"], "weekly": r["weekly"]}


def fetched_at(user=None, account=None):
    """Unix time of the newest reading (when the CLI reported it), or None."""
    r = pick(account)
    return r["at"] if r else None


def is_connected(user=None, account=None):
    """True when the CLI has reported plan windows for this account (kept under the old name for the usage source)."""
    return pick(account) is not None


def forget_legacy_tokens(store):
    """Remove what the old sign-in flow may have stored. Returns how many rows went. Idempotent, never
    raises (the app starts anyway)."""
    n = 0
    for prefix in _LEGACY_PREFIXES:
        try:
            n += store.delete_secrets_with_prefix(prefix)
        except Exception:
            pass
    return n


# ---------------------------------------------------------------- GitHub Copilot: the monthly allowance (docs/providers-copilot.md)
# The Copilot CLI reports the account's quota itself (its `session.quota_observation` event: an authoritative budget
# with entitlement, consumption and reset, and/or the service's monthly consumption of this user). The runner keeps the
# latest of those as the `monthly` slot of <events>/plan/copilot[-<account>].json, the test call of the providers page
# writes the provider-wide file. Nothing here talks to GitHub.
COPILOT = "copilot"


def _month_end(now):
    d = datetime.fromtimestamp(now, timezone.utc)
    nxt = d.replace(year=d.year + 1, month=1, day=1) if d.month == 12 else d.replace(month=d.month + 1, day=1)
    return int(nxt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _plan_files(provider):
    out = []
    try:
        names = sorted(os.listdir(PLAN_DIR))
    except OSError:
        return out
    for n in names:
        if not n.endswith(".json") or not (n == provider + ".json" or n.startswith(provider + "-")):
            continue
        try:
            with open(os.path.join(PLAN_DIR, n), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and str(d.get("provider") or provider) == provider:
            out.append(d)
    return out


def _copilot_file(account=None, legacy=True):
    """The plan file of a Copilot account (exact match); the provider-wide one (runs without an account, the test call)
    for an account on the provider-wide credential (``legacy``) or when no account is given."""
    files = _plan_files(COPILOT)
    if account:
        hit = next((d for d in files if str(d.get("account") or "") == str(account)), None)
        if hit and isinstance(hit.get("monthly"), dict):
            return hit
        if not legacy:
            return hit
    return next((d for d in files if not d.get("account")), None)


def _n(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def copilot_month(account=None, legacy=True, budget=None, now=None):
    """The public monthly picture of a Copilot account, or None before the CLI ever reported one.

    ``basis`` says where "left this month" comes from: ``plan`` (the budget GitHub reports for this person),
    ``own_budget`` (the service's monthly consumption against the budget an admin set on the account in the app),
    ``usage_only`` (only consumption is known: the company shares one pool and no personal budget is set). ``used`` and
    ``limit`` are in ``unit`` (AI credits, or premium requests on the legacy billing)."""
    now = time.time() if now is None else now
    d = _copilot_file(account, legacy)
    m = (d or {}).get("monthly")
    if not isinstance(m, dict):
        return None
    at = _n(m.get("at"))
    resets = _n(m.get("resets_at")) or _n(m.get("cycle_end"))
    out = {"at": int(at) if at else None, "stale": bool(at and now - at > STALE_S), "unit": str(m.get("unit") or "unknown"),
           "access": str(m.get("access") or "unknown"), "capacity": str(m.get("capacity") or "unknown"),
           "overage_allowed": bool(m.get("overage_allowed")), "unlimited": bool(m.get("unlimited")),
           "basis": None, "used": None, "limit": None, "remaining": None, "pct": None, "after_reset": False,
           "resets_at": None, "models": [str(x) for x in ((d or {}).get("models") or []) if isinstance(x, str)][:40]}
    ent, used, rp = _n(m.get("entitlement")), _n(m.get("consumed")), _n(m.get("remaining_pct"))
    month_used = _n(m.get("month_consumed"))
    if ent and ent > 0:
        out.update(basis="plan", limit=ent, used=used if used is not None else (ent * (100 - rp) / 100.0 if rp is not None else None))
    elif budget and month_used is not None:
        out.update(basis="own_budget", limit=float(budget), used=month_used,
                   unit=str(m.get("month_unit") or out["unit"]))
    elif month_used is not None:
        out.update(basis="usage_only", used=month_used, unit=str(m.get("month_unit") or out["unit"]))
    elif rp is not None:
        out.update(basis="plan", pct=round(100.0 - rp, 2))
    if resets and now >= resets:
        # the reading is from the previous month: the allowance has reset since (1st of the month, 00:00 UTC)
        out.update(after_reset=True, used=0.0 if out["used"] is not None else None, pct=0.0 if out["pct"] is not None else None)
        resets = _month_end(now)
    out["resets_at"] = int(resets) if resets else _month_end(now)
    if out["limit"] and out["used"] is not None:
        out["pct"] = round(out["used"] * 100.0 / out["limit"], 2)
        out["remaining"] = round(max(0.0, out["limit"] - out["used"]), 2)
    if out["unlimited"]:
        out["pct"] = None
    return out


def copilot_reading(account=None, legacy=True, budget=None, now=None):
    """The usage-source reading of a Copilot account for the quota controller (shape of ``quota_source.normalise``:
    the regulated window is called ``weekly`` there, here it is the month), or None when no percent is known."""
    now = time.time() if now is None else now
    m = copilot_month(account, legacy, budget, now)
    if not m or m["pct"] is None or not m["at"]:
        return None
    return {"source": "cli", "plan": "Copilot", "at": float(m["at"]),
            "weekly": {"pct": min(100.0, max(0.0, m["pct"])), "resets_at": float(m["resets_at"])}, "session": None,
            "monthly": m}


def copilot_models():
    """Models Copilot runs of this installation really used (newest file first), for the model choice."""
    out = []
    for d in sorted(_plan_files(COPILOT), key=lambda x: x.get("at") or 0, reverse=True):
        for x in d.get("models") or []:
            if isinstance(x, str) and x not in out:
                out.append(x)
    return out[:40]


def write_copilot_probe(status, now=None):
    """Keep what the test call of the providers page learned (quota reading, models) as the provider-wide plan file.
    ``status`` = the helper's final status (``plan``: monthly slot, ``models``). Never raises."""
    now = int(time.time() if now is None else now)
    plan = (status or {}).get("plan")
    models = [str(x)[:80] for x in ((status or {}).get("models") or []) if isinstance(x, str)]
    if not isinstance(plan, dict) and not models:
        return False
    path = os.path.join(PLAN_DIR, COPILOT + ".json")
    try:
        os.makedirs(PLAN_DIR, exist_ok=True)
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            d = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            d = {}
        if isinstance(plan, dict):
            d["monthly"] = dict({k: v for k, v in plan.items() if isinstance(v, (str, int, float, bool))}, at=now)
            d.update(status=str(plan.get("capacity") or ""), at=now)
        seen = [x for x in (d.get("models") or []) if isinstance(x, str)]
        for x in models:
            if x not in seen:
                seen.append(x)
        d.update(models=seen[-40:], provider=COPILOT, account="", source="cli")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, path)
        return True
    except OSError:
        return False
