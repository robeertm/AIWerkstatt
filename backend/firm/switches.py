"""Master switch and area switches of the company core.

``AIWERKSTATT_FIRM`` (off | on, default off) turns the whole company part on or off. While it is
off nothing of it runs: the new API routes answer 404, ``events.emit`` does nothing, the worker
only keeps its heartbeat file fresh and never opens the database. The app then behaves exactly
as without the company core.

Each area has its own switch ``AIWERKSTATT_FIRM_<AREA>`` (default on, but only while the master
switch is on), so a single part can be turned off without touching the rest. The switches are read
on every call: no restart of the web app is needed in tests, the containers read them at start.

``features()`` is the list the user interface shows (key, English title, translation key, env name,
state). Later plan entries add their own area to ``AREAS``.
"""
import os

MASTER = "AIWERKSTATT_FIRM"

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


def master_on():
    """True only when AIWERKSTATT_FIRM is explicitly switched on."""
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
    if area in EXPLICIT:
        return _value(area_env(area)) in _ON
    return _value(area_env(area)) not in _OFF


def enabled(area=None):
    """Master switch on and, when ``area`` is given, that area not switched off."""
    if not master_on():
        return False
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
