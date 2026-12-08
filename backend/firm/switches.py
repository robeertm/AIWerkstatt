"""Master switch and area switches of the company core.

``AIWERKSTATT_FIRM`` (off | on, default off) turns the whole company part on or off. While it is
off nothing of it runs: the new API routes answer 404, ``events.emit`` does nothing, the worker
only keeps its heartbeat file fresh and never opens the database. The app then behaves exactly
as without the company core.

Each area has its own switch ``AIWERKSTATT_FIRM_<AREA>`` (default on, but only while the master
switch is on), so a single part can be turned off without touching the rest. The switches are read
on every call: no restart of the web app is needed in tests, the containers read them at start.

``stored()`` is the choice made in the app (setup wizard, switch page): it wins over the environment, see below.

``features()`` is the list the user interface shows (key, English title, translation key, env name,
state). Later plan entries add their own area to ``AREAS``.
"""
import json
import os
import tempfile
import threading

MASTER = "AIWERKSTATT_FIRM"
STORED_FORMAT = "switches/1"

_ON = ("on", "1", "true", "yes", "enabled")
_OFF = ("off", "0", "false", "no", "disabled")

# key, English title, English purpose. The translation key is "firm.feature.<key>" (i18n arrives with G1).
AREAS = (
    ("events", "Event bus", "Internal events, delivered to exactly one reader and acknowledged"),
    ("register", "Service register", "Background services announce themselves with state, last and next run"),
    ("audit", "Audit chain", "Append-only audit log whose hash chain reveals any change"),
    ("accounts", "Provider accounts",
     "One account per credential (plan, API key, local) with token metering and budget windows"),
    ("update_watch", "Update watch",
     "Watches opted-in containers for new images: maturity time, observe or apply, before/after check, rollback"),
    ("trains", "Release trains",
     "One release train per repo: gate on a pinned commit, tag, pre-release, verified archive, then latest"),
    ("book", "Decisions and requests", "Decision register and request book; a request is accepted only with proof"),
    ("quota", "Quota per account",
     "A target-curve controller per provider account: build slots per account, reserve, emergency brake, hand limit"),
    ("tiers", "Tier policy", "Task class to model and effort per provider, used by auto mode"),
    ("issues", "Issue watch",
     "Issues and pull requests of watched repos: cases, trusted reporters by numeric id, ledger, deadlines, drafts"),
    ("plans", "Plans", "Project plans in the app: draft, approval, pause, priority, waves, options, runway"),
    ("notify", "Notifications",
     "Notifier with levels A to D, quiet hours and a webhook, push service or mail channel; credentials only through the mask"),
    ("reports", "Night report",
     "A report at a set time from every registered source, kept as a knowledge document and shown in the app"),
    ("flow", "Flow and capacity",
     "Requests through the stations with the reason when stuck and who is on it; slots, quota and queue per department"),
    ("secrets", "Secret washing",
     "Credentials in chat, live feed, knowledge, events and reports are replaced before they are stored or shown; "
     "credentials are entered through a write-only mask that answers with a fingerprint"),
    ("knowledge", "Knowledge",
     "Markdown files as the source with an automatic index, full-text search, links, revisions and washing on save"),
    ("security", "Sign-in security", "Guest role, passkeys and authenticator codes, fresh confirmation, CSRF, rate limits"),
    ("chief", "Chief agent",
     "A system project that wakes per event batch, resumes its session, is compacted nightly and acts by mode: "
     "off, observer (proposals only) or leading (within a daily budget)"),
)
_KEYS = tuple(a[0] for a in AREAS)


def _value(name):
    return os.environ.get(name, "").strip().lower()


# ---------------------------------------------------------------- the choice made in the app (entry E1)
# The setup wizard and the switch page store the admin's choice in ``<data>/firm/switches.json`` beside the database,
# so the web app and the ``firm`` worker (same data volume) read the same file. The environment is the *default of the
# instance*: a choice made in the app wins over it, and without a file the environment decides exactly as before.
# Areas in ``LOCKED`` are never changed from the app (they carry the audit trail, the washing and the sign-in checks).

LOCKED = ("events", "register", "audit", "secrets", "security")
SWITCHABLE = tuple(a[0] for a in AREAS if a[0] not in LOCKED)

_cache = {"key": None, "data": {}}
_cache_lock = threading.Lock()


def stored_path():
    from . import store                       # noqa: PLC0415 - stays importable without the database layer
    return os.path.join(store.data_dir(), "switches.json")


def _clean_stored(raw):
    out = {"master": None, "areas": {}}
    if not isinstance(raw, dict):
        return out
    if raw.get("master") in ("on", "off"):
        out["master"] = raw["master"]
    areas = raw.get("areas")
    if isinstance(areas, dict):
        out["areas"] = {k: v for k, v in areas.items() if k in SWITCHABLE and v in ("on", "off")}
    for k in ("since", "by"):
        if isinstance(raw.get(k), str):
            out[k] = raw[k][:64]
    return out


def stored():
    """The choice stored in the app: ``{"master": "on"|"off"|None, "areas": {key: "on"|"off"}}``. Never raises; a
    missing or broken file means no choice. Re-read only when the file changed."""
    try:
        p = stored_path()
        st = os.stat(p)
        key = (p, st.st_mtime_ns, st.st_size)
    except (OSError, ValueError):
        return {"master": None, "areas": {}}
    with _cache_lock:
        if _cache["key"] == key:
            return _cache["data"]
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = _clean_stored(json.load(f))
    except (OSError, ValueError):
        data = {"master": None, "areas": {}}
    with _cache_lock:
        _cache["key"], _cache["data"] = key, data
    return data


def store_choice(master=None, areas=None, by=""):
    """Write the choice (only the given parts change). ``master`` is "on", "off" or "clear"; ``areas`` maps a switchable
    area to "on", "off" or "clear". Returns the new choice. Raises ValueError for an unknown or locked area."""
    import time                                # noqa: PLC0415
    if master not in (None, "on", "off", "clear"):
        raise ValueError("master must be on, off or clear")
    cur = json.loads(json.dumps(stored()))
    for k, v in (areas or {}).items():
        if k in LOCKED:
            raise ValueError("%s cannot be changed from the app" % k)
        if k not in SWITCHABLE:
            raise ValueError("unknown company area: %r" % (k,))
        if v not in ("on", "off", "clear"):
            raise ValueError("an area is on, off or clear")
        if v == "clear":
            cur["areas"].pop(k, None)
        else:
            cur["areas"][k] = v
    if master == "clear":
        cur["master"] = None
    elif master:
        cur["master"] = master
    cur["format"] = STORED_FORMAT
    cur["since"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cur["by"] = str(by or "")[:64]
    p = stored_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".switches-", dir=os.path.dirname(p))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cur, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return stored()


def master_source():
    """Where the master switch comes from: ``stored`` (a choice in the app), ``env`` or ``default`` (nothing set)."""
    if stored()["master"]:
        return "stored"
    return "env" if _value(MASTER) else "default"


def master_on():
    """The master switch: the choice stored in the app, else AIWERKSTATT_FIRM (on only when explicitly switched on)."""
    m = stored()["master"]
    if m:
        return m == "on"
    return _value(MASTER) in _ON


def area_env(area):
    if area not in _KEYS:
        raise ValueError("unknown company area: %r" % (area,))
    return "%s_%s" % (MASTER, area.upper())


# Areas that stay off unless their variable says "on". Sign-in security changes how every browser request is checked
# (CSRF, fresh confirmation), so it is explicit: docker-compose.yml sets it "on" by default for real installs, a bare
# process (running from source, the test suites of other areas) keeps the old sign-in until it is switched on.
EXPLICIT = ("security",)


def area_on(area):
    """The area switch on its own (default on, ``EXPLICIT`` areas default off); says nothing about the master switch."""
    area_env(area)                                     # unknown areas raise
    choice = stored()["areas"].get(area)
    if choice:
        return choice == "on"
    if area in EXPLICIT:
        return _value(area_env(area)) in _ON
    return _value(area_env(area)) not in _OFF


def security_kept():
    """Sign-in security outlives a master switch turned off IN THE APP (emergency stop, switch page): CSRF, fresh
    confirmations, sign-in limits and the second factor stay while the ``security`` area itself is on. Turning the
    company off must never be a way around the second factor (security review A1, docs/security.md). Only a master
    switch that was never switched in the app (environment or default) gives the old sign-in back."""
    return stored()["master"] == "off" and area_on("security")


def enabled(area=None):
    """Master switch on and, when ``area`` is given, that area not switched off. Exception: ``security`` (see
    ``security_kept``)."""
    if not master_on():
        return area == "security" and security_kept()
    return area is None or area_on(area)


def features():
    """Every area with its state, for the user interface."""
    on = master_on()
    return [{"key": key, "title": title, "purpose": purpose, "label_key": "firm.feature.%s" % key,
             "env": area_env(key), "enabled": on and area_on(key)}
            for key, title, purpose in AREAS]


def state():
    """Public summary: master switch plus the area list (empty while the master switch is off)."""
    on = master_on()
    return {"on": on, "env": MASTER, "features": features() if on else []}
