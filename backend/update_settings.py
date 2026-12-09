"""Update settings kept on the data volume: automatic night update (off by default), hold, last automatic try.

One small JSON file, written atomically. The decision "may an update start by itself now?" lives in
``auto_decision`` as a pure function so it can be tested without a clock, a network or Docker.
See docs/updater.md ("Automatic update at night", "Hold this version").
"""
import json
import os
import time

import config

SETTINGS_FILE = os.path.join(config.DATA, "update-settings.json")
# Local time of the web container (TZ); the window may cross midnight.
WINDOW = (2 * 60, 5 * 60)           # 02:00 - 05:00, minutes after midnight
MIN_AGE_S = 24 * 3600               # a version must be published for a day before it installs by itself


def read():
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d):
    os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, SETTINGS_FILE)


def auto_enabled():
    return bool(read().get("auto"))


def held():
    """The version the admin keeps (a version string) or None."""
    h = read().get("hold")
    return str(h) if h else None


def set_auto(on):
    d = read()
    d["auto"] = bool(on)
    _write(d)


def set_hold(version):
    """Keep ``version`` (None releases the hold)."""
    d = read()
    if version:
        d["hold"] = str(version)
    else:
        d.pop("hold", None)
    _write(d)


def last_auto():
    """{"version", "at"} of the last automatic start, or None."""
    a = read().get("last_auto")
    return a if isinstance(a, dict) else None


def record_auto(version, now=None):
    now = now if now is not None else time.time()
    d = read()
    d["last_auto"] = {"version": str(version), "at": now}
    _write(d)


def in_window(now=None):
    lt = time.localtime(now if now is not None else time.time())
    m = lt.tm_hour * 60 + lt.tm_min
    a, b = WINDOW
    return a <= m < b if a < b else (m >= a or m < b)


def _parse_iso(ts):
    """GitHub ``published_at`` (``2026-12-01T10:00:00Z``) -> epoch seconds, or None."""
    try:
        import calendar
        return calendar.timegm(time.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, TypeError):
        return None


def auto_decision(info, running_version, guard_phase, updater_present, settings, now=None, update_check=True):
    """Should an update start by itself right now? Returns ``(True, "")`` or ``(False, reason)``.

    ``info`` is the release check (``latest``, ``update_available``, ``published_at``). Reasons are short keys the
    admin page can show: off, window, check_off, held, busy, no_updater, none, young, tried.
    """
    now = now if now is not None else time.time()
    if not settings.get("auto"):
        return False, "off"
    if not update_check:
        return False, "check_off"
    if settings.get("hold"):
        return False, "held"
    if not in_window(now):
        return False, "window"
    if guard_phase is not None:
        return False, "busy"
    if not updater_present:
        return False, "no_updater"
    latest = (info or {}).get("latest")
    if not latest or not (info or {}).get("update_available"):
        return False, "none"
    pub = _parse_iso((info or {}).get("published_at"))
    if pub is not None and now - pub < MIN_AGE_S:
        return False, "young"
    last = settings.get("last_auto") or {}
    # one automatic try per version: a failed or rolled-back version is never retried by itself,
    # a newer version is a new chance (a click is always possible)
    if last.get("version") == latest:
        return False, "tried"
    return True, ""
