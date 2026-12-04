"""Notifier of the company core (entry N1, docs/notify.md): one place that decides WHEN and HOW a message leaves.

Levels (what the sender says about the message):

* ``A`` immediately. Held during quiet hours (it goes out when they end) unless ``a_breaks_quiet`` is set.
* ``B`` bundled: one message per bundle period (default 3 hours) in the daytime, never during quiet hours.
* ``C`` only in the next report; never delivered on its own.
* ``D`` only counted per day and source (shown as a number in the report).

Channels (adapters): ``webhook`` (JSON POST), ``push`` (plain text POST to a topic address, the common push
services take that), ``smtp`` (mail) and ``none`` (nothing leaves, everything stays visible in the report).
Credentials (webhook address, topic address, mail password) are **write-only**: they are stored once through the
entry mask (``set_secret``), never returned, never logged, and also removed from error texts. Every outgoing text
passes ``wash.clean`` first.

Old hooks keep working: ``deliver(text, env_name, source)`` is the single entry for the former stdin hooks
(``AIWERKSTATT_PLAN_NOTIFY``, ``AIWERKSTATT_REVIEW_NOTIFY``). With the notifier on and a channel configured the text
goes through it (level A); otherwise the old command runs exactly as before (the text through stdin).

The ``firm`` worker calls ``run()`` every 30 seconds: it turns new internal events into messages (own read cursor,
it never claims events another reader needs) and delivers what is due. Standard library plus ``requests``.
"""
import json
import os
import re
import smtplib
import ssl
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from . import store, switches, wash

LEVELS = ("A", "B", "C", "D")
CHANNELS = ("none", "webhook", "push", "smtp")
SECRETS = ("webhook_url", "push_url", "smtp_password")
SECRET_PREFIX = "notify:"
SMTP_SECURITY = ("starttls", "ssl", "none")
LANGS = ("en", "de")

DEFAULTS = {
    "channel": "none", "lang": "en", "tz": "UTC",
    "quiet_enabled": True, "quiet_start": "22:00", "quiet_end": "07:00", "a_breaks_quiet": False,
    "bundle_hours": 3,
    "report_enabled": True, "report_time": "05:30", "base_url": "",
    "smtp_host": "", "smtp_port": 587, "smtp_security": "starttls", "smtp_user": "", "smtp_from": "", "smtp_to": "",
    "levels": {},
}
SETTINGS_KEY = "notify_settings"
CURSOR_KEY = "notify_event_cursor"
LAST_BUNDLE_KEY = "notify_last_bundle"

TITLE_MAX, TEXT_MAX, SOURCE_MAX = 120, 3000, 60
BACKOFF_S = (60, 300, 900, 3600, 4 * 3600)
MAX_ATTEMPTS = 6
A_BUNDLE_OVER = 3          # more than this many held A messages go out as one message
PER_ROUND = 25
QUEUE_KEEP_DAYS = 30
HTTP_TIMEOUT = 10
SMTP_TIMEOUT = 20

_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_MAIL = re.compile(r"^[^\s@<>,;]{1,64}@[^\s@<>,;]{1,255}$")
_SOURCE = re.compile(r"[^a-z0-9_.:-]")
_KIND = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


class NotifyError(Exception):
    """A delivery failed; the text never contains an address or a credential."""


class Invalid(ValueError):
    """The settings or the message are wrong (HTTP 400)."""


def enabled():
    return switches.enabled("notify")


# ---------------------------------------------------------------- settings and secrets

def _kv_get(key):
    r = store.query_one("SELECT v FROM firm_kv WHERE k=?", (key,))
    return r["v"] if r else None


def _kv_set(key, value):
    with store.tx() as c:
        c.execute("INSERT INTO firm_kv (k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, str(value)))


def _tz(name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:   # unknown name, no tz database (slim image): UTC
        return timezone.utc


def valid_tz(name):
    if not isinstance(name, str) or not name or len(name) > 64:
        return False
    if name.upper() == "UTC":
        return True
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(name)
        return True
    except Exception:
        return False


def _hhmm(v, field):
    if not isinstance(v, str) or not _HHMM.match(v):
        raise Invalid("%s must be a time like 07:00." % field)
    return v


def _clean_settings(d, base):
    """Validated copy of ``base`` with the keys of ``d`` applied (unknown keys are refused)."""
    if not isinstance(d, dict):
        raise Invalid("expected a JSON object")
    out = dict(base)
    unknown = set(d) - set(DEFAULTS)
    if unknown:
        raise Invalid("unknown setting: %s" % sorted(unknown)[0])
    for k, v in d.items():
        if k == "channel":
            if v not in CHANNELS:
                raise Invalid("channel must be one of %s." % ", ".join(CHANNELS))
        elif k == "lang":
            if v not in LANGS:
                raise Invalid("lang must be en or de.")
        elif k == "tz":
            if not valid_tz(v):
                raise Invalid("tz must be a time zone name such as Europe/Berlin or UTC.")
        elif k in ("quiet_enabled", "a_breaks_quiet", "report_enabled"):
            if not isinstance(v, bool):
                raise Invalid("%s must be true or false." % k)
        elif k in ("quiet_start", "quiet_end", "report_time"):
            v = _hhmm(v, k)
        elif k == "bundle_hours":
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise Invalid("bundle_hours must be a number.")
            if not 0.25 <= v <= 24:
                raise Invalid("bundle_hours must be between 0.25 and 24.")
            v = int(v) if v == int(v) else v
        elif k == "base_url":
            v = str(v or "").strip()
            if v:
                p = urlsplit(v)
                if len(v) > 200 or p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
                    raise Invalid("base_url must be a http or https address without credentials.")
                v = v.rstrip("/")
        elif k == "smtp_host":
            v = str(v or "").strip()
            if v and not re.match(r"^[A-Za-z0-9.-]{1,253}$", v):
                raise Invalid("smtp_host must be a host name.")
        elif k == "smtp_port":
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise Invalid("smtp_port must be a number.")
            if not 1 <= v <= 65535:
                raise Invalid("smtp_port must be between 1 and 65535.")
        elif k == "smtp_security":
            if v not in SMTP_SECURITY:
                raise Invalid("smtp_security must be starttls, ssl or none.")
        elif k == "smtp_user":
            v = str(v or "").strip()
            if len(v) > 200 or any(ch in v for ch in "\r\n"):
                raise Invalid("smtp_user is not valid.")
        elif k == "smtp_from":
            v = str(v or "").strip()
            if v and not _MAIL.match(v):
                raise Invalid("smtp_from must be a mail address.")
        elif k == "smtp_to":
            v = ", ".join(a.strip() for a in str(v or "").split(",") if a.strip())
            addrs = [a for a in v.split(", ") if a]
            if len(addrs) > 5 or not all(_MAIL.match(a) for a in addrs):
                raise Invalid("smtp_to must be up to five mail addresses separated by commas.")
        elif k == "levels":
            if not isinstance(v, dict) or len(v) > 100:
                raise Invalid("levels must be an object {event kind: A|B|C|D}.")
            for kind, lv in v.items():
                if not isinstance(kind, str) or not _KIND.match(kind) or lv not in LEVELS:
                    raise Invalid("levels maps an event kind to A, B, C or D.")
        out[k] = v
    return out


def settings():
    raw = _kv_get(SETTINGS_KEY)
    out = dict(DEFAULTS)
    if raw:
        try:
            saved = json.loads(raw)
            if isinstance(saved, dict):
                out.update({k: v for k, v in saved.items() if k in DEFAULTS})
        except ValueError:
            pass
    return out


def save_settings(data, actor="admin"):
    """Change settings (only the keys given). Returns the new settings. A channel needs its own data first."""
    new = _clean_settings(data, settings())
    if new["channel"] != "none":
        why = channel_missing(new)
        if why:
            raise Invalid(why)
    _kv_set(SETTINGS_KEY, json.dumps(new, sort_keys=True))
    return new


def _secret_store():
    import store as app_store   # the web app's own store (encrypted secrets table); imported late, worker-safe
    return app_store


def get_secret(name):
    if name not in SECRETS:
        raise ValueError("unknown secret")
    return _secret_store().get_secret(SECRET_PREFIX + name) or ""


def has_secret(name):
    return bool(get_secret(name))


def check_secret_value(name, value):
    v = value.strip() if isinstance(value, str) else ""
    if name in ("webhook_url", "push_url"):
        p = urlsplit(v)
        if not v or len(v) > 500 or p.scheme not in ("http", "https") or not p.hostname or p.username or p.password \
                or any(ch.isspace() for ch in v):
            raise Invalid("That is not a valid http or https address (no credentials in front of the host).")
    elif name == "smtp_password":
        if not v or len(v) > 300 or any(ch in v for ch in "\r\n"):
            raise Invalid("That password is not valid.")
    return v


def set_secret(name, value):
    """The entry mask: store once, never read back (``has_secret`` says yes or no)."""
    if name not in SECRETS:
        raise Invalid("unknown credential")
    v = check_secret_value(name, value)
    _secret_store().set_secret(SECRET_PREFIX + name, v)
    return v


def delete_secret(name):
    if name not in SECRETS:
        raise Invalid("unknown credential")
    _secret_store().delete_secret(SECRET_PREFIX + name)


def channel_missing(s, secret=has_secret):
    """Why the channel cannot work yet (a sentence), or None."""
    ch = s["channel"]
    if ch == "webhook" and not secret("webhook_url"):
        return "Store the webhook address first."
    if ch == "push" and not secret("push_url"):
        return "Store the topic address first."
    if ch == "smtp":
        if not s["smtp_host"] or not s["smtp_from"] or not s["smtp_to"]:
            return "Mail needs a host, a sender and a recipient."
        if s["smtp_user"] and not secret("smtp_password"):
            return "Store the mail password first."
    return None


def public_view():
    """Everything the entry mask shows. Credentials appear only as yes/no."""
    s = settings()
    return {"settings": s, "secrets": {n: has_secret(n) for n in SECRETS}, "channels": list(CHANNELS),
            "levels": list(LEVELS), "missing": channel_missing(s) if s["channel"] != "none" else None,
            "queue": stats()}


# ---------------------------------------------------------------- time rules

def local_time(now, tz):
    return datetime.fromtimestamp(now, tz=_tz(tz))


def _minutes(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def in_quiet(now, s=None):
    s = s or settings()
    if not s["quiet_enabled"] or s["quiet_start"] == s["quiet_end"]:
        return False
    t = local_time(now, s["tz"])
    m = t.hour * 60 + t.minute
    a, b = _minutes(s["quiet_start"]), _minutes(s["quiet_end"])
    return a <= m < b if a < b else (m >= a or m < b)


# ---------------------------------------------------------------- adapters

def _scrub_error(e, secrets):
    text = "%s: %s" % (type(e).__name__, e)
    for v in secrets:
        if v:
            text = text.replace(v, wash.REMOVED)
            host = urlsplit(v).hostname
            if host:
                text = text.replace(host, "host")
    return wash.clean(text, limit=200, multiline=False)


class Webhook:
    """JSON POST: {title, text, content, level, source, time, app}. Redirects are not followed."""
    name = "webhook"

    def __init__(self, url, post=None):
        self.url, self._post = url, post

    def send(self, title, text, level, source):
        post = self._post or __import__("requests").post
        body = {"title": title, "text": text, "content": "%s\n%s" % (title, text), "level": level,
                "source": source, "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "app": "AIWerkstatt"}
        try:
            r = post(self.url, json=body, timeout=HTTP_TIMEOUT, allow_redirects=False)
        except Exception as e:
            raise NotifyError(_scrub_error(e, [self.url]))
        if not 200 <= r.status_code < 300:
            raise NotifyError("the webhook answered HTTP %d" % r.status_code)


class Push:
    """Plain text POST to a topic address (the title in the ``Title`` header, urgent messages with high priority)."""
    name = "push"

    def __init__(self, url, post=None):
        self.url, self._post = url, post

    def send(self, title, text, level, source):
        post = self._post or __import__("requests").post
        headers = {"Title": title.encode("utf-8"), "Priority": "high" if level == "A" else "default",
                   "Content-Type": "text/plain; charset=utf-8"}
        try:
            r = post(self.url, data=text.encode("utf-8"), headers=headers, timeout=HTTP_TIMEOUT, allow_redirects=False)
        except Exception as e:
            raise NotifyError(_scrub_error(e, [self.url]))
        if not 200 <= r.status_code < 300:
            raise NotifyError("the push service answered HTTP %d" % r.status_code)


class Smtp:
    name = "smtp"

    def __init__(self, s, password, factory=None):
        self.s, self.password, self.factory = s, password, factory

    def send(self, title, text, level, source):
        from email.message import EmailMessage
        s = self.s
        msg = EmailMessage()
        msg["Subject"] = wash.clean("[AIWerkstatt] " + title, limit=200, multiline=False)
        msg["From"] = s["smtp_from"]
        msg["To"] = s["smtp_to"]
        if level == "A":
            msg["X-Priority"] = "2"
        msg.set_content(text)
        try:
            if self.factory:
                srv = self.factory(s["smtp_host"], s["smtp_port"], s["smtp_security"])
            elif s["smtp_security"] == "ssl":
                srv = smtplib.SMTP_SSL(s["smtp_host"], s["smtp_port"], timeout=SMTP_TIMEOUT,
                                       context=ssl.create_default_context())
            else:
                srv = smtplib.SMTP(s["smtp_host"], s["smtp_port"], timeout=SMTP_TIMEOUT)
            with srv:
                if s["smtp_security"] == "starttls":
                    srv.starttls(context=ssl.create_default_context())
                if s["smtp_user"]:
                    srv.login(s["smtp_user"], self.password)
                srv.send_message(msg)
        except Exception as e:
            raise NotifyError(_scrub_error(e, [self.password]))


def adapter(s=None, secret=get_secret, **hooks):
    """The adapter of the configured channel, or None for ``none`` / an unfinished channel."""
    s = s or settings()
    ch = s["channel"]
    if ch == "webhook" and secret("webhook_url"):
        return Webhook(secret("webhook_url"), hooks.get("post"))
    if ch == "push" and secret("push_url"):
        return Push(secret("push_url"), hooks.get("post"))
    if ch == "smtp" and not channel_missing(s, lambda n: bool(secret(n))):
        return Smtp(s, secret("smtp_password"), hooks.get("smtp"))
    return None


# ---------------------------------------------------------------- the queue

def _day(now, s):
    return local_time(now, s["tz"]).strftime("%Y-%m-%d")


def _source(v):
    return _SOURCE.sub("", str(v or "").lower())[:SOURCE_MAX]


def send(level, title, text="", source="", now=None):
    """Hand a message to the notifier. Returns {state, id}: ``counted`` (D), ``report`` (C or no channel) or ``pending``.
    Does nothing (state ``off``) while the notifier is switched off."""
    if not enabled():
        return {"state": "off", "id": None}
    if level not in LEVELS:
        raise Invalid("level must be A, B, C or D.")
    t = time.time() if now is None else now
    s = settings()
    src = _source(source)
    title = wash.clean(title, TITLE_MAX, multiline=False) or "(no title)"
    text = wash.clean(text, TEXT_MAX)
    if level == "D":
        with store.tx() as c:
            c.execute("INSERT INTO notify_counts (day, source, n) VALUES (?,?,1) "
                      "ON CONFLICT(day, source) DO UPDATE SET n=n+1", (_day(t, s), src))
        return {"state": "counted", "id": None}
    state = "pending" if level in ("A", "B") and s["channel"] != "none" else "report"
    with store.tx() as c:
        cur = c.execute("INSERT INTO notify_queue (level, title, text, source, created_ts, state, next_try) "
                        "VALUES (?,?,?,?,?,?,?)", (level, title, text, src, t, state, 0))
    return {"state": state, "id": cur.lastrowid}


def _mark(ids, state, now, error=""):
    with store.tx() as c:
        c.executemany("UPDATE notify_queue SET state=?, sent_ts=?, error=? WHERE id=?",
                      [(state, now if state == "sent" else None, error, i) for i in ids])


def _failed(rows, now, err):
    with store.tx() as c:
        for r in rows:
            n = r["attempts"] + 1
            if n >= MAX_ATTEMPTS:
                c.execute("UPDATE notify_queue SET state='failed', attempts=?, error=? WHERE id=?", (n, err, r["id"]))
            else:
                c.execute("UPDATE notify_queue SET attempts=?, next_try=?, error=? WHERE id=?",
                          (n, now + BACKOFF_S[min(n - 1, len(BACKOFF_S) - 1)], err, r["id"]))


def _bundle_text(rows, lang):
    head = {"en": "%d notices", "de": "%d Hinweise"}[lang] % len(rows)
    lines = ["- %s%s" % ("[%s] " % r["source"] if r["source"] else "", r["title"]) +
             (": " + " ".join(r["text"].split())[:160] if r["text"] else "") for r in rows[:40]]
    if len(rows) > 40:
        lines.append({"en": "… and %d more", "de": "… und %d weitere"}[lang] % (len(rows) - 40))
    return head, wash.clean("\n".join(lines), TEXT_MAX)


def flush(now=None, ad=None):
    """Deliver what is due. Returns a one-line summary. ``ad`` replaces the configured adapter (tests)."""
    if not enabled():
        return "off"
    t = time.time() if now is None else now
    s = settings()
    ad = ad or adapter(s)
    if ad is None:
        return "no channel"
    quiet = in_quiet(t, s)
    sent = failed = 0
    due_a = [] if (quiet and not s["a_breaks_quiet"]) else store.query_all(
        "SELECT * FROM notify_queue WHERE state='pending' AND level='A' AND next_try<=? ORDER BY id LIMIT ?", (t, PER_ROUND))
    if len(due_a) > A_BUNDLE_OVER:
        title, text = _bundle_text(due_a, s["lang"])
        groups = [(due_a, title, text, "A", "bundle")]
    else:
        groups = [([r], r["title"], r["text"], "A", r["source"]) for r in due_a]
    if not quiet:
        last = float(_kv_get(LAST_BUNDLE_KEY) or 0)
        if t - last >= s["bundle_hours"] * 3600:
            rows = store.query_all("SELECT * FROM notify_queue WHERE state='pending' AND level='B' AND next_try<=? "
                                   "ORDER BY id LIMIT ?", (t, PER_ROUND))
            if rows:
                title, text = _bundle_text(rows, s["lang"])
                groups.append((rows, title, text, "B", "bundle"))
    for rows, title, text, level, src in groups:
        try:
            ad.send(title, text, level, src)
        except NotifyError as e:
            failed += len(rows)
            _failed(rows, t, str(e))
            continue
        sent += len(rows)
        _mark([r["id"] for r in rows], "sent", t)
        if level == "B":
            _kv_set(LAST_BUNDLE_KEY, t)
    return "%d sent, %d failed%s" % (sent, failed, ", quiet hours" if quiet else "")


def stats():
    q = {r["state"]: r["n"] for r in store.query_all("SELECT state, COUNT(*) AS n FROM notify_queue GROUP BY state")}
    last = store.query_one("SELECT MAX(sent_ts) AS t FROM notify_queue WHERE state='sent'")
    err = store.query_one("SELECT error FROM notify_queue WHERE error!='' ORDER BY id DESC LIMIT 1")
    return {"pending": q.get("pending", 0), "sent": q.get("sent", 0), "failed": q.get("failed", 0),
            "report": q.get("report", 0), "last_sent": store.iso(last["t"]) if last and last["t"] else None,
            "last_error": err["error"] if err else ""}


def since(ts):
    """Report input: level C messages (``report`` state) since ``ts`` and the D counters per source."""
    s = settings()
    rows = [dict(r) for r in store.query_all(
        "SELECT level, title, text, source, created_ts FROM notify_queue WHERE state='report' AND created_ts>=? "
        "ORDER BY id LIMIT 200", (ts,))]
    counts = {}
    for r in store.query_all("SELECT source, SUM(n) AS n FROM notify_counts WHERE day>=? GROUP BY source",
                             (_day(ts, s),)):
        counts[r["source"] or "other"] = r["n"]
    return {"notices": rows, "counted": counts}


def prune(now=None):
    t = time.time() if now is None else now
    with store.tx() as c:
        n = c.execute("DELETE FROM notify_queue WHERE created_ts<? AND state!='pending'",
                      (t - QUEUE_KEEP_DAYS * 86400,)).rowcount
        c.execute("DELETE FROM notify_counts WHERE day<?", (_day(t - QUEUE_KEEP_DAYS * 86400, DEFAULTS),))
    return n


def test_message(now=None, ad=None):
    """Send one test message right now (admin button). Returns (ok, text)."""
    s = settings()
    ad = ad or adapter(s)
    if ad is None:
        return False, channel_missing(s) or "No channel is selected."
    try:
        ad.send({"en": "Test message", "de": "Testnachricht"}[s["lang"]],
                {"en": "The notifier works.", "de": "Der Melder funktioniert."}[s["lang"]], "B", "test")
    except NotifyError as e:
        return False, str(e)
    return True, "ok"


# ---------------------------------------------------------------- events -> messages

# event kind -> level. Kinds ending in .failed / .error are level A; every other unknown kind is level D.
EVENT_LEVELS = {
    "release.train.red": "A", "release.train.stalled": "A", "release.train.published": "B",
    "release.train.green": "C", "release.train.tagged": "C", "release.train.approved": "C",
    "update_watch.rolling_back": "A", "update_watch.applying": "B", "update_watch.candidate": "C",
    "update_watch.newer_tag": "C", "book.deadlines": "B", "firm.worker.started": "D",
    "issue.deadline.overdue": "A", "issue.deadline.escalated": "B", "issue.case.odd": "B", "issue.case.new": "C",
    "issue.rate_limited": "C", "issue.ledger.healed": "C", "issue.draft.posted": "C", "issue.task.filed": "C",
    # entry I2: the flow (an analysis that failed is a hint, not an emergency)
    "issue.analysis.started": "D", "issue.analysis.done": "C", "issue.analysis.question": "B",
    "issue.analysis.failed": "B", "issue.proof.found": "C", "issue.proof.missing": "C", "issue.final.posted": "C",
}

_TITLES = {
    "en": {"release.train.red": "Release gate is red", "release.train.stalled": "Release train is stuck",
           "release.train.published": "Release published", "release.train.green": "Release gate is green",
           "release.train.tagged": "Release tagged", "release.train.approved": "Release approved",
           "update_watch.rolling_back": "Update rolled back", "update_watch.applying": "Update is being applied",
           "update_watch.candidate": "New image found", "update_watch.newer_tag": "Newer version tag found",
           "book.deadlines": "Requests are overdue", "issue.deadline.overdue": "Issue answer is overdue",
           "issue.deadline.escalated": "Issue answer is due soon", "issue.case.odd": "Issue needs a person",
           "issue.case.new": "New issue", "issue.rate_limited": "Forge rate limit: issue watch pauses",
           "issue.ledger.healed": "Issue ledger completed", "issue.draft.posted": "Issue reply posted",
           "issue.task.filed": "Task filed for an issue", "issue.analysis.started": "Issue analysis started",
           "issue.analysis.done": "Issue analysis finished", "issue.analysis.question": "Issue analysis has a question",
           "issue.analysis.failed": "Issue analysis failed", "issue.proof.found": "Fix found in the published release",
           "issue.proof.missing": "Fix not found in the release", "issue.final.posted": "Final issue reply posted",
           "_failed": "Something failed", "_other": "Event"},
    "de": {"release.train.red": "Freigabe-Prüfung ist rot", "release.train.stalled": "Release-Zug hängt",
           "release.train.published": "Release veröffentlicht", "release.train.green": "Freigabe-Prüfung ist grün",
           "release.train.tagged": "Release getaggt", "release.train.approved": "Release freigegeben",
           "update_watch.rolling_back": "Update zurückgerollt", "update_watch.applying": "Update wird eingespielt",
           "update_watch.candidate": "Neues Image gefunden", "update_watch.newer_tag": "Neuere Version gefunden",
           "book.deadlines": "Anfragen sind überfällig", "issue.deadline.overdue": "Antwort auf ein Issue ist überfällig",
           "issue.deadline.escalated": "Antwort auf ein Issue ist bald fällig", "issue.case.odd": "Issue braucht einen Menschen",
           "issue.case.new": "Neues Issue", "issue.rate_limited": "Forge-Limit: Issue-Wache pausiert",
           "issue.ledger.healed": "Issue-Kassenbuch ergänzt", "issue.draft.posted": "Antwort auf ein Issue gepostet",
           "issue.task.filed": "Auftrag zu einem Issue angelegt", "issue.analysis.started": "Issue-Analyse gestartet",
           "issue.analysis.done": "Issue-Analyse fertig", "issue.analysis.question": "Issue-Analyse hat eine Rückfrage",
           "issue.analysis.failed": "Issue-Analyse fehlgeschlagen",
           "issue.proof.found": "Fix im veröffentlichten Release gefunden",
           "issue.proof.missing": "Fix im Release nicht gefunden", "issue.final.posted": "Endantwort auf ein Issue gepostet",
           "_failed": "Etwas ist fehlgeschlagen", "_other": "Ereignis"},
}
_DETAIL_KEYS = ("repo", "project", "version", "tag", "key", "image", "count", "state", "error")


def event_level(kind, s=None):
    s = s or settings()
    if kind in s["levels"]:
        return s["levels"][kind]
    if kind in EVENT_LEVELS:
        return EVENT_LEVELS[kind]
    return "A" if kind.endswith((".failed", ".error")) else "D"


def describe(kind, payload, lang="en"):
    cat = _TITLES.get(lang, _TITLES["en"])
    title = cat.get(kind) or (cat["_failed"] if kind.endswith((".failed", ".error")) else cat["_other"] + ": " + kind)
    parts = ["%s=%s" % (k, payload[k]) for k in _DETAIL_KEYS if isinstance(payload, dict) and payload.get(k) not in (None, "")]
    return title, ", ".join(parts)


def dispatch_events(now=None):
    """New internal events -> messages by level. Own cursor in ``firm_kv`` (read-only feed, no claims). The first
    round starts at the newest event, so switching the notifier on never replays history."""
    from . import events
    if not (enabled() and events.enabled()):
        return "off"
    raw = _kv_get(CURSOR_KEY)
    if raw is None:
        _kv_set(CURSOR_KEY, events.stats()["last_id"])
        return "cursor set"
    s = settings()
    cursor, n = int(raw), 0
    while True:
        batch = events.since(cursor, 200)
        if not batch:
            break
        for ev in batch:
            cursor = ev["id"]
            level = event_level(ev["kind"], s)
            title, detail = describe(ev["kind"], ev["payload"], s["lang"])
            send(level, title, detail, source=ev["kind"].split(".")[0], now=now)
            n += 1
        _kv_set(CURSOR_KEY, cursor)
    return "%d events" % n


def run(now=None):
    """The worker job: events to messages, then deliver what is due."""
    if not enabled():
        return "off"
    a = dispatch_events(now)
    b = flush(now)
    return "%s; %s" % (a, b)


# ---------------------------------------------------------------- the old stdin hooks

def run_command_hook(raw, text):
    """The former hook: ``raw`` = JSON list (a command), the text goes through stdin. Empty -> True."""
    if not raw:
        return True
    try:
        cmd = json.loads(raw)
        if not (isinstance(cmd, list) and cmd and all(isinstance(x, str) for x in cmd)):
            return False
        return subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=60).returncode == 0
    except (ValueError, OSError, subprocess.SubprocessError):
        return False


def deliver(text, env_name, source="", raw=None):
    """Single entry for the former hooks. With the notifier on and a channel configured the text goes through it
    (level A, washed, queued, retried); otherwise the old command of ``env_name`` runs unchanged."""
    raw = os.environ.get(env_name, "") if raw is None else raw
    try:
        if enabled() and settings()["channel"] != "none":
            first = (str(text).strip().splitlines() or [""])[0]
            return send("A", first, text, source=source)["state"] in ("pending", "report")
    except Exception as e:   # a broken database must not swallow the message: the old way still works
        print("[notify] notifier unavailable (%s), using the command hook" % type(e).__name__, file=sys.stderr)
    return run_command_hook(raw, text)
