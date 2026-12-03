"""Usage sources for the quota controller: a small adapter registry (0.52.0).

The controller never talks to a provider itself. It asks ``read()`` for one normalised reading:

    {"source": "<adapter>", "plan": "<label>" | None, "at": <unix, when the SOURCE measured>,
     "weekly":  {"pct": 0..100, "resets_at": <unix or ISO text>},
     "session": {"pct": 0..100, "resets_at": ...} | None}      # ``session`` = the short window (hours), only if the plan has one

``None`` means "no usable source" and the controller then stays out of the way (state ``no_source``, nothing is switched).

Adapters (``ADAPTERS``; add one with ``register()``):

* ``file``      - a JSON file written by any script the operator likes (``AIWERKSTATT_QUOTA_USAGE_FILE``). Same shape as above,
                  ``at`` may be a unix time or ISO text, missing = the file's modification time.
* ``planlimit`` - the plan windows the unmodified Claude CLI reported during the latest runs (``planlimit.py``; no sign-in,
                  no provider call). With the setting ``account`` the reading of that provider account, else the
                  provider-wide one (or the only account that reported). ``source_user`` is accepted and ignored.

Choice: the setting ``source`` (``auto`` | ``file`` | ``planlimit`` | ``none``); ``auto`` = ``file`` when the environment names a
file, else ``planlimit`` when the CLI has reported plan windows, else none. Every adapter is defensive: any error is ``None``, never a raise.
"""
import json
import os
import time
from datetime import datetime

import planlimit

FILE_ENV = "AIWERKSTATT_QUOTA_USAGE_FILE"
SOURCES = ("auto", "file", "planlimit", "none")


def epoch(v):
    """Unix seconds from a number or an ISO-8601 text; None otherwise."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and v:
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _pct(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x, 2) if 0.0 <= x <= 100.0 else None


def _slot(d):
    if not isinstance(d, dict):
        return None
    p = _pct(d.get("pct"))
    return None if p is None else {"pct": p, "resets_at": epoch(d.get("resets_at"))}


def normalise(raw, source, at):
    """Any adapter's raw dict -> the reading shape above, or None when the weekly number is missing or out of range."""
    if not isinstance(raw, dict):
        return None
    weekly = _slot(raw.get("weekly"))
    if weekly is None or at is None:
        return None
    return {"source": source, "plan": (str(raw.get("plan"))[:40] if raw.get("plan") else None), "at": float(at),
            "weekly": weekly, "session": _slot(raw.get("session"))}


def _read_file(now, setting):
    path = os.environ.get(FILE_ENV, "").strip()
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        at = epoch(raw.get("at")) if isinstance(raw, dict) else None
        if at is None:
            at = os.path.getmtime(path)
    except (OSError, ValueError):
        return None
    return normalise(raw, "file", at)


def _account(setting):
    return str((setting or {}).get("account") or "").strip() or None


def _read_planlimit(now, setting):
    acct = _account(setting)
    try:
        st = planlimit.get_status(account=acct, now=now)
    except Exception:
        return None
    if not st.get("available"):
        return None
    return normalise({"plan": "Claude", "weekly": st.get("weekly"), "session": st.get("session")}, "planlimit",
                     st.get("at"))


ADAPTERS = {"file": _read_file, "planlimit": _read_planlimit}


def register(name, fn):
    """Add a source adapter ``fn(now, setting) -> reading | None``. The name must not be one of the reserved choices."""
    if name in ("auto", "none") or not isinstance(name, str) or not name:
        raise ValueError("reserved or empty adapter name")
    ADAPTERS[name] = fn


def resolve(setting):
    """The adapter name that would be used now, or None."""
    choice = str((setting or {}).get("source") or "auto")
    if choice == "none":
        return None
    if choice in ADAPTERS:
        return choice
    if os.environ.get(FILE_ENV, "").strip():
        return "file"
    try:
        return "planlimit" if planlimit.is_connected(account=_account(setting)) else None
    except Exception:
        return None


def read(now=None, setting=None):
    """One normalised reading from the chosen adapter, or None (no source / not readable). Never raises."""
    now = time.time() if now is None else now
    name = resolve(setting)
    if not name:
        return None
    try:
        return ADAPTERS[name](now, setting)
    except Exception:
        return None
