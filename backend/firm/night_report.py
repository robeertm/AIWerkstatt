"""Night report of the company core (entry N1, docs/notify.md).

At the set time (default 05:30, local time of the notifier settings) the worker builds ONE report from every
registered section and keeps it as

* a row in ``night_reports`` (sections as JSON, the source for the app view ``#/reports``) and
* a markdown knowledge document ``<data>/knowledge/notes/reports/<date>.md`` (portable, readable outside the app;
  the front matter follows the common memory format: name, description, metadata.type).

**Section register.** A source announces itself with ``register_section(key, title, order, fn)``; the report asks
each one at build time. ``fn(ctx)`` returns ``None`` (no source, nothing to say: the section is simply left out) or
``{"summary": msg, "items": [msg + {"level": ...}]}``. A source that is missing, switched off or raises leaves its
section out without a trace in the report; there is no hard dependency between the report and any source. A message
(``msg``) is ``{"code", "params", "text"}``: the English text is the fallback, the app translates by code.
Item levels: ``overdue`` (listed first in its section), ``attention``, ``info``.

Every text is washed (``wash.clean``). Items can be ticked in the app; the tick is stored per report and shown as
``[x]`` in the document. Standard library only.
"""
import hashlib
import json
import os
import re
import sys
import time

from . import notify, store, switches, wash

REPORT_AREA = "reports"
SERVICE = "firm-night-report"
ITEMS_PER_SECTION = 30
DEFAULT_WINDOW_S = 24 * 3600
MAX_WINDOW_S = 7 * 24 * 3600
KEEP_REPORTS = 120
LEVELS = ("overdue", "attention", "info")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ITEM = re.compile(r"^[0-9a-f]{10}$")

_SECTIONS = {}
_defaults = {"done": False}


def enabled():
    return switches.enabled(REPORT_AREA)


def msg(code, text, **params):
    """A translatable message: the code names the translation, ``params`` fill it, ``text`` is the English fallback."""
    return {"code": code, "params": params, "text": text}


def register_section(key, title, order, fn):
    """Announce a section. Registering the same key again replaces it (a source may restart)."""
    if not re.match(r"^[a-z][a-z0-9_]{0,31}$", str(key)):
        raise ValueError("section key must be 1-32 characters: a-z, 0-9, _")
    _SECTIONS[key] = {"key": key, "title": str(title), "order": int(order), "fn": fn}


def unregister_section(key):
    _SECTIONS.pop(key, None)


def section_keys():
    return [s["key"] for s in sorted(_SECTIONS.values(), key=lambda s: (s["order"], s["key"]))]


def _install_defaults():
    """The built-in sections are announced once, at the first build; a key a source registered earlier is kept."""
    if _defaults["done"]:
        return
    _defaults["done"] = True
    from . import report_sources
    report_sources.install(lambda key, title, order, fn: _SECTIONS.setdefault(
        key, {"key": key, "title": title, "order": order, "fn": fn}))


def reset_sections(defaults=True):
    """Forget every registered section (tests). ``defaults=False`` also keeps the built-in ones out."""
    _SECTIONS.clear()
    _defaults["done"] = not defaults


# ---------------------------------------------------------------- building

def _item_id(key, item):
    ref = item.get("ref") or item["text"]
    return hashlib.sha1(("%s|%s" % (key, ref)).encode("utf-8")).hexdigest()[:10]


def _wash_msg(m, limit):
    if isinstance(m, str):
        m = {"code": "", "params": {}, "text": m}
    if not isinstance(m, dict):
        return None
    params = {str(k)[:32]: (v if isinstance(v, (int, float, bool)) else wash.clean(v, 200, multiline=False))
              for k, v in (m.get("params") or {}).items() if v is not None}
    text = wash.clean(m.get("text", ""), limit, multiline=False)
    return {"code": re.sub(r"[^a-z0-9_.]", "", str(m.get("code") or "").lower())[:64], "params": params, "text": text}


def build(now=None, since=None, tz=None):
    """Ask every section. Returns {sections: [...]}; a section that is missing or fails is left out."""
    _install_defaults()
    t = time.time() if now is None else now
    ctx = {"now": t, "since": since if since is not None else t - DEFAULT_WINDOW_S, "tz": tz or notify.settings()["tz"]}
    out = []
    for sec in sorted(_SECTIONS.values(), key=lambda s: (s["order"], s["key"])):
        try:
            got = sec["fn"](ctx)
        except Exception as e:   # a broken source leaves its section out; the report never fails because of one
            print("[report] section %s left out (%s)" % (sec["key"], type(e).__name__), file=sys.stderr)
            continue
        if not got:
            continue
        summary = _wash_msg(got.get("summary") or "", 300)
        items = []
        for it in got.get("items") or []:
            m = _wash_msg(it, 300)
            if not m or not m["text"]:
                continue
            m["level"] = it.get("level") if isinstance(it, dict) and it.get("level") in LEVELS else "info"
            m["ref"] = wash.clean(it.get("ref", ""), 120, multiline=False) if isinstance(it, dict) else ""
            items.append(m)
        items.sort(key=lambda m: LEVELS.index(m["level"]))   # overdue first, then attention, then info (stable)
        more = max(0, len(items) - ITEMS_PER_SECTION)
        items = items[:ITEMS_PER_SECTION]
        for m in items:
            m["id"] = _item_id(sec["key"], m)
            m.pop("ref", None)
        out.append({"key": sec["key"], "title": wash.clean(sec["title"], 80, multiline=False), "summary": summary,
                    "items": items, "more": more})
    return {"sections": out}


# ---------------------------------------------------------------- storage and document

def knowledge_dir():
    """``notes/reports`` in the knowledge store (docs/knowledge-store.md); indexed there like every other note."""
    from . import knowledge
    return os.path.join(knowledge.root(), "notes", "reports")


def doc_path(day):
    return os.path.join(knowledge_dir(), "%s.md" % day)


def render_markdown(day, body, checked=()):
    """The knowledge document of one report."""
    n_items = sum(len(s["items"]) for s in body["sections"])
    lines = ["---", "name: report-%s" % day,
             "description: Night report %s, %d sections, %d items" % (day, len(body["sections"]), n_items),
             "metadata:", "  type: note", "  report: true", "---", "", "# Night report %s" % day, ""]
    for s in body["sections"]:
        lines += ["## %s" % s["title"], ""]
        if s["summary"] and s["summary"]["text"]:
            lines += [s["summary"]["text"], ""]
        for it in s["items"]:
            mark = {"overdue": "OVERDUE: ", "attention": ""}.get(it["level"], "")
            lines.append("- [%s] %s%s <!-- id:%s -->" % ("x" if it["id"] in checked else " ", mark, it["text"], it["id"]))
        if s["more"]:
            lines.append("- … %d more" % s["more"])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _write_doc(day, body, checked=()):
    path = doc_path(day)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(render_markdown(day, body, checked))
    os.replace(tmp, path)
    return path


def _row_report(r, checks=None):
    body = json.loads(r["body"])
    checks = {} if checks is None else checks
    n_items = n_done = 0
    for s in body["sections"]:
        for it in s["items"]:
            it["checked"] = it["id"] in checks
            n_items += 1
            n_done += it["checked"]
    return {"date": r["day"], "created": store.iso(r["created_ts"]), "window_from": store.iso(r["window_from"]),
            "window_to": store.iso(r["window_to"]), "delivered": bool(r["delivered"]), "sections": body["sections"],
            "items": n_items, "done": n_done, "open": n_items - n_done}


def _checks(day):
    return {r["item_id"]: {"by": r["checked_by"], "at": r["checked_at"]}
            for r in store.query_all("SELECT item_id, checked_by, checked_at FROM report_checks WHERE day=?", (day,))}


def get_report(day):
    if not _DAY.match(str(day)):
        return None
    r = store.query_one("SELECT * FROM night_reports WHERE day=?", (day,))
    return _row_report(r, _checks(day)) if r else None


def list_reports(limit=60):
    out = []
    for r in store.query_all("SELECT * FROM night_reports ORDER BY day DESC LIMIT ?", (max(1, min(int(limit), 200)),)):
        rep = _row_report(r, _checks(r["day"]))
        out.append({"date": rep["date"], "created": rep["created"], "items": rep["items"], "done": rep["done"],
                    "open": rep["open"], "sections": [{"key": s["key"], "title": s["title"], "items": len(s["items"]),
                                                       "attention": sum(1 for i in s["items"] if i["level"] != "info")}
                                                      for s in rep["sections"]]})
    return out


def set_checked(day, item_id, checked, actor):
    """Tick or untick one item. Returns the new state; raises LookupError for an unknown report or item."""
    rep = get_report(day)
    if not rep or not _ITEM.match(str(item_id)) or not any(it["id"] == item_id for s in rep["sections"] for it in s["items"]):
        raise LookupError("unknown report item")
    if checked:
        with store.tx() as c:
            c.execute("INSERT OR IGNORE INTO report_checks (day, item_id, checked_by, checked_at) VALUES (?,?,?,?)",
                      (day, item_id, re.sub(r"[^A-Za-z0-9_.@ -]", "", str(actor))[:64], store.iso()))
    else:
        with store.tx() as c:
            c.execute("DELETE FROM report_checks WHERE day=? AND item_id=?", (day, item_id))
    rep = get_report(day)
    body = {"sections": rep["sections"]}
    try:
        _write_doc(day, body, {it["id"] for s in rep["sections"] for it in s["items"] if it["checked"]})
    except OSError:
        pass   # the database row is the truth for the view; the document is rewritten with the next change
    return {"checked": bool(checked), "open": rep["open"], "done": rep["done"]}


# ---------------------------------------------------------------- generating

def local_day(now, tz):
    return notify.local_time(now, tz).strftime("%Y-%m-%d")


def due(now=None, s=None):
    """True when the report time of today has passed and today's report does not exist yet."""
    s = s or notify.settings()
    if not s["report_enabled"]:
        return False
    t = time.time() if now is None else now
    lt = notify.local_time(t, s["tz"])
    hh, mm = s["report_time"].split(":")
    if lt.hour * 60 + lt.minute < int(hh) * 60 + int(mm):
        return False
    return store.query_one("SELECT 1 FROM night_reports WHERE day=?", (lt.strftime("%Y-%m-%d"),)) is None


def summary_text(rep, lang="en"):
    """The short message that announces a finished report (counts, attention first)."""
    head = {"en": "Night report %s: %d items, %d need attention.",
            "de": "Nachtbericht %s: %d Punkte, %d brauchen Aufmerksamkeit."}[lang]
    attn = sum(1 for s in rep["sections"] for i in s["items"] if i["level"] != "info")
    lines = [head % (rep["date"], rep["items"], attn)]
    for s in rep["sections"]:
        if s["summary"] and s["summary"]["text"]:
            lines.append("- %s: %s" % (s["title"], s["summary"]["text"]))
    return "\n".join(lines)


def generate(now=None, force=False, deliver=True):
    """Build today's report. Returns it, or None when it exists already (unless ``force``: replaces it, keeps ticks)
    or the report area is off."""
    if not enabled():
        return None
    s = notify.settings()
    t = time.time() if now is None else now
    day = local_day(t, s["tz"])
    existing = store.query_one("SELECT created_ts FROM night_reports WHERE day=?", (day,))
    if existing and not force:
        return None
    last = store.query_one("SELECT MAX(window_to) AS w FROM night_reports WHERE day<?", (day,))
    since = t - DEFAULT_WINDOW_S
    if last and last["w"]:
        since = max(float(last["w"]), t - MAX_WINDOW_S)
    body = build(t, since, s["tz"])
    path = ""
    try:
        path = _write_doc(day, body, set(_checks(day)))
    except OSError as e:
        print("[report] document not written (%s)" % type(e).__name__, file=sys.stderr)
    with store.tx() as c:
        c.execute("INSERT INTO night_reports (day, created_ts, window_from, window_to, body, path, delivered) "
                  "VALUES (?,?,?,?,?,?,0) ON CONFLICT(day) DO UPDATE SET created_ts=excluded.created_ts, "
                  "window_from=excluded.window_from, window_to=excluded.window_to, body=excluded.body, path=excluded.path",
                  (day, t, since, t, json.dumps(body, ensure_ascii=False, sort_keys=True), path))
        old = c.execute("SELECT day FROM night_reports ORDER BY day DESC LIMIT -1 OFFSET ?", (KEEP_REPORTS,)).fetchall()
        for r in old:
            c.execute("DELETE FROM night_reports WHERE day=?", (r["day"],))
            c.execute("DELETE FROM report_checks WHERE day=?", (r["day"],))
    rep = get_report(day)
    if deliver and not (existing and force):
        link = ("%s/#/reports" % s["base_url"]) if s["base_url"] else ""
        text = summary_text(rep, s["lang"]) + ("\n" + link if link else "")
        title = {"en": "Night report %s", "de": "Nachtbericht %s"}[s["lang"]] % day
        if notify.send("A", title, text, source="report", now=t)["state"] != "off":
            with store.tx() as c:
                c.execute("UPDATE night_reports SET delivered=1 WHERE day=?", (day,))
            rep["delivered"] = True
    return rep


def run_due(now=None):
    """The worker job (every minute): build the report once its time has come."""
    if not enabled():
        return "off"
    t = time.time() if now is None else now
    if not due(t):
        return "not due"
    rep = generate(t)
    if rep:
        from . import chief_events    # noqa: PLC0415 - the Chief hears about the report (entry C4); never an error
        chief_events.report("night_report.ready", {"date": rep["date"], "items": rep["items"]},
                            key="night_report.ready|%s" % rep["date"], now=t)
    return "report %s: %d items" % (rep["date"], rep["items"]) if rep else "nothing to do"
