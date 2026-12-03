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
