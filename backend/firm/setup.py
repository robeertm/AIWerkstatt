"""Setup wizard, switch page and demo company (company entry E1, docs/firm-setup.md).

Standard library only (the wizard routes live in ``setup_api.py``). What this module owns:

* the **state of the first-run wizard** (``pending`` until an admin finishes or skips it; the wizard can be opened again
  at any time) in ``<data>/firm/setup.json`` beside the database, together with a short journal of every change;
* the **company mode** the wizard offers: ``off`` (the app looks like before), ``simple`` (the Chief observes, people click;
  the watchers - issue watch, update watch, release trains, notifications - stay off until switched on) and ``full``
  (every area on). Every mode starts with the **safe defaults** below: nothing acts on its own;
* the **switch page**: the master switch and every area switch with plain words, where the value comes from
  (the app, the environment, the default) and the **emergency stop** (master switch off at once, one click, no
  confirmation, remembered until somebody switches the company on again);
* the **demo company**: a few decisions, requests, knowledge notes and one chat conversation that need no provider key,
  marked as demo and removable as a whole.

The master switch and the area switches themselves are stored by ``switches.store_choice`` (the same file the ``firm``
worker reads). While the master switch is off nothing here touches the database: the wizard state and the switch
choice are files, so an instance that never opened the wizard behaves exactly as before.
"""
import json
import os
import tempfile
import time

from . import switches

FORMAT = "setup/1"
MODES = ("off", "simple", "full")
STATES = ("pending", "skipped", "done")

# Areas that stay off in the "simple" mode: everything that talks to the outside or touches other containers.
WATCHERS = ("issues", "update_watch", "trains", "notify")
JOURNAL_MAX = 30
BUDGET_MAX = 10 ** 12

# The sensible defaults of the blueprint (4.11). Each one names the place that decides it, so the check below reads the
# real value instead of repeating a promise: ``key``, the sentence for the page and a function that returns the
# value in force.


def _chief_mode():
    from . import chief                               # noqa: PLC0415
    return chief.mode()


def _issue_levels():
    from . import issue_watch                         # noqa: PLC0415
    return sorted(set(issue_watch.policy().values()))


def _watch_modes():
    from . import update_watch                        # noqa: PLC0415
    return update_watch.MODES[0]           # the first mode listed is the default (observe)


def _regulator_mode():
    import quota_controller                           # noqa: PLC0415
    return quota_controller.MODE_DEFAULT


def _notifier_channel():
    from . import notify                              # noqa: PLC0415
    return notify.DEFAULTS["channel"]


SAFE_DEFAULTS = (
    ("chief", "observer", _chief_mode),
    ("issues", ["draft"], _issue_levels),
    ("update_watch", "observe", _watch_modes),
    ("quota", "observe", _regulator_mode),
    ("notify", "none", _notifier_channel),
)


class Invalid(ValueError):
    status = 400


class Conflict(Exception):
    status = 409


# ---------------------------------------------------------------- the state file

def state_path():
    from . import store                               # noqa: PLC0415
    return os.path.join(store.data_dir(), "setup.json")


def _blank():
    return {"format": FORMAT, "state": "pending", "mode": None, "demo": None, "emergency": None, "journal": []}


def read():
    """The stored wizard state (a blank one when there is none or the file is broken)."""
    try:
        with open(state_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return _blank()
    out = _blank()
    if isinstance(d, dict):
        if d.get("state") in STATES:
            out["state"] = d["state"]
        if d.get("mode") in MODES:
            out["mode"] = d["mode"]
        if isinstance(d.get("demo"), dict):
            out["demo"] = d["demo"]
        if isinstance(d.get("emergency"), dict):
            out["emergency"] = d["emergency"]
        if isinstance(d.get("journal"), list):
            out["journal"] = [j for j in d["journal"] if isinstance(j, dict)][-JOURNAL_MAX:]
    return out


def _write(d):
    p = state_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".setup-", dir=os.path.dirname(p))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _iso(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if ts is None else ts))


def _actor(by):
    return " ".join(str(by or "admin").split())[:40] or "admin"


def _note(d, by, what, now=None):
    d["journal"] = (d.get("journal") or [])[-(JOURNAL_MAX - 1):] + [{"at": _iso(now), "by": _actor(by), "what": what}]


def _audit(by, action, target="", detail=""):
    """One line of the audit chain while the master and audit switches are on; never an error here."""
    try:
        from . import audit                            # noqa: PLC0415
        if audit.enabled():
            audit.append(_actor(by).replace(" ", "_"), action, target, detail)
    except Exception:                                  # noqa: BLE001 - the journal in setup.json stays
        pass


# ---------------------------------------------------------------- modes

def current_mode():
    """``off``, ``simple``, ``full`` or ``custom`` (some other combination of area switches) as in force now."""
    if not switches.master_on():
        return "off"
    on = {k for k in switches.SWITCHABLE if switches.area_on(k)}
    if on == set(switches.SWITCHABLE):
        return "full"
    if on == set(switches.SWITCHABLE) - set(WATCHERS):
        return "simple"
    return "custom"


def mode_areas(mode):
    """The area choices a mode stands for: ``{area: "on"|"off"}``."""
    if mode == "full":
        return {a: "on" for a in switches.SWITCHABLE}
    if mode == "simple":
        return {a: ("off" if a in WATCHERS else "on") for a in switches.SWITCHABLE}
    raise Invalid("mode must be one of: %s" % ", ".join(MODES))


def mode_cards():
    """The three offers of the wizard, for the page (plain English; the page translates by ``id``)."""
    return [{"id": "off", "areas": []},
            {"id": "simple", "areas": [a for a in switches.SWITCHABLE if a not in WATCHERS]},
            {"id": "full", "areas": list(switches.SWITCHABLE)}]


# ---------------------------------------------------------------- the safe defaults, read from the code that decides them

def defaults_check():
    """Each safe default with the value in force. Reading a value that needs the database while the company is off is
    skipped (``value`` None, ``ok`` True): nothing runs then."""
    rows = []
    for key, expected, getter in SAFE_DEFAULTS:
        value, ok = None, True
        try:
            if switches.master_on() or key in ("quota", "notify"):
                value = getter()
                ok = value == expected
        except Exception:                              # noqa: BLE001 - a broken read is a finding, not a crash
            value, ok = None, False
        rows.append({"key": key, "expected": expected, "value": value, "ok": ok})
    return rows


# ---------------------------------------------------------------- what the page needs

def status(first_seen=True):
    """The summary of ``GET /api/setup`` and ``/api/me``: state, mode in force, where the master switch comes from, whether
    the entry is offered and whether the wizard opens by itself.

    ``available`` is false for an instance that never touched the company and has it off: the app then shows nothing new."""
    d = read()
    on = switches.master_on()
    available = on or d["state"] != "pending"
    demo = d.get("demo")
    return {"format": FORMAT, "state": d["state"], "mode": current_mode(), "chosen": d["mode"],
            "master_on": on, "master_source": switches.master_source(), "env": switches.MASTER,
            "available": available, "auto_open": bool(on and d["state"] == "pending" and first_seen),
            "demo": bool(demo), "demo_since": (demo or {}).get("at"),
            "emergency": d.get("emergency")}


def switch_rows():
    """Master switch and every area, for the switch page. ``source`` says where the value in force comes from."""
    on = switches.master_on()
    st = switches.stored()
    rows = []
    for key, title, purpose in switches.AREAS:
        locked = key in switches.LOCKED
        if key in st["areas"] and not locked:
            source = "app"
        elif os.environ.get(switches.area_env(key), "").strip():
            source = "env"
        else:
            source = "default"
        rows.append({"key": key, "title": title, "purpose": purpose, "label_key": "firm.feature.%s" % key,
                     "locked": locked, "own": switches.area_on(key), "effective": on and switches.area_on(key),
                     "source": "locked" if locked else source})
    return {"master": {"on": on, "source": switches.master_source(), "env": switches.MASTER},
            "areas": rows, "mode": current_mode(), "emergency": read().get("emergency"),
            "defaults": defaults_check()}


# ---------------------------------------------------------------- changes

def _plan_budgets(items):
    """Check the optional budgets of the wizard (``{account_id: {budget_tokens, window}}``) before anything is changed.
    Returns ``[(account_id, changes)]``. A budget only counts for API-key accounts (the account rules drop it for others)."""
    if items in (None, {}):
        return []
    if not isinstance(items, dict):
        raise Invalid("budgets must be an object of account ids")
    from . import accounts                             # noqa: PLC0415
    plan = []
    for aid, v in items.items():
        if not isinstance(v, dict):
            raise Invalid("a budget is an object")
        if not isinstance(aid, str) or not accounts.get(aid):
            raise Invalid("unknown account")
        changes = {}
        if "budget_tokens" in v:
            b = v["budget_tokens"]
            if b is not None and (isinstance(b, bool) or not isinstance(b, int) or not 1 <= b <= BUDGET_MAX):
                raise Invalid("a budget is a whole number of tokens, or empty")
            changes["budget_tokens"] = b
        if "window" in v:
            if v["window"] not in ("day", "week", "month"):
                raise Invalid("window must be day, week or month")
            changes["window"] = v["window"]
        if changes:
            plan.append((aid, changes))
    return plan


def _apply_budgets(plan, by):
    from . import accounts                             # noqa: PLC0415
    done = []
    for aid, changes in plan:
        try:
            accounts.update(aid, changes, actor=_actor(by))
        except accounts.AccountError as e:
            raise Invalid(str(e))
        done.append(aid)
    return done


def _observe_every_account(by):
    """Every provider account gets an explicit regulator setting ``observe`` unless an admin already set one."""
    import quota_accounts                              # noqa: PLC0415
    from . import accounts                             # noqa: PLC0415
    if not (switches.enabled("accounts") and quota_accounts.enabled()):
        return []
    made = []
    for a in accounts.list_accounts():
        if os.path.exists(quota_accounts._p(a["id"], "setting.json")):
            continue
        quota_accounts.setting_change(a["id"], "setup:%s" % _actor(by), mode="observe",
                                      reason="safe default of the setup wizard")
        made.append(a["id"])
    return made


def apply(choice, by, connected=None, now=None):
    """Finish the wizard: store the mode, the area switches, the budgets and the demo choice.

    ``choice`` = ``{"mode": "off"|"simple"|"full", "budgets": {...}, "demo": bool, "lang": "en"|"de"}``. Existing provider
    keys become accounts (``connected`` as ``accounts.migrate_legacy`` takes it); the Chief stays an observer, the issue
    watch drafts only, the update watch and the regulator observe, the notifier has no channel: those are the values the code
    already starts with, ``defaults_check`` proves it. Returns ``{"status", "accounts", "budgets", "demo"}``."""
    if not isinstance(choice, dict):
        raise Invalid("expected a JSON object")
    mode = choice.get("mode")
    if mode not in MODES:
        raise Invalid("mode must be one of: %s" % ", ".join(MODES))
    demo = choice.get("demo") is True
    if demo and mode == "off":
        raise Invalid("the demo company needs the company switched on")
    d = read()
    out = {"accounts": [], "budgets": [], "demo": False, "observing": []}
    plan = _plan_budgets(choice.get("budgets")) if mode != "off" else []     # everything is checked before anything changes
    if mode == "off":
        switches.store_choice(master="off", by=_actor(by))
    else:
        switches.store_choice(master="on", areas=mode_areas(mode), by=_actor(by))
        d["emergency"] = None
        if connected is not None and switches.enabled("accounts"):
            from . import accounts                     # noqa: PLC0415
            out["accounts"] = accounts.migrate_legacy(connected)
        out["budgets"] = _apply_budgets(plan, by)
        out["observing"] = _observe_every_account(by)
        if demo:
            out["demo"] = bool(demo_on(by, lang=choice.get("lang"), now=now, state=d))
    d["state"] = "done"
    d["mode"] = mode
    _note(d, by, "wizard finished: mode %s%s" % (mode, ", demo" if out["demo"] else ""), now)
    _write(d)
    _audit(by, "setup.apply", mode, {"demo": out["demo"], "accounts": len(out["accounts"])})
    out["status"] = status()
    return out


def skip(by, now=None):
    """The admin leaves the wizard without choosing. The company stays as it is (no change of any switch)."""
    d = read()
    if d["state"] == "pending":
        d["state"] = "skipped"
    _note(d, by, "wizard skipped", now)
    _write(d)
    _audit(by, "setup.skip")
    return status()


def set_area(area, on, by, now=None):
    """One area switch from the switch page. A locked area is refused, an unknown one too."""
    if not isinstance(on, bool):
        raise Invalid("on must be true or false")
    try:
        switches.store_choice(areas={area: "on" if on else "off"}, by=_actor(by))
    except ValueError as e:
        raise Invalid(str(e))
    d = read()
    _note(d, by, "area %s %s" % (area, "on" if on else "off"), now)
    _write(d)
    _audit(by, "setup.area", area, {"on": on})
    return switch_rows()


def set_master(on, by, now=None):
    """The master switch from the switch page (on needs a fresh confirmation on the route, off is the emergency stop)."""
    if not isinstance(on, bool):
        raise Invalid("on must be true or false")
    d = read()
    if on:
        switches.store_choice(master="on", by=_actor(by))
        d["emergency"] = None
        _note(d, by, "company on", now)
    else:
        switches.store_choice(master="off", by=_actor(by))
        _note(d, by, "company off", now)
    if d["state"] == "pending":
        d["state"] = "skipped"                         # choosing a switch is a choice: the wizard does not pop up again
    _write(d)
    _audit(by, "setup.master", "on" if on else "off")
    return switch_rows()


def emergency_stop(by, now=None):
    """Master switch off at once, remembered with who and when; the page shows a banner until the company is switched on
    again. Needs no confirmation: it must work in a second. Harmless: nothing is deleted, every setting stays, and the
    sign-in security stays on (``switches.security_kept``), so the stop is never a way around the second factor."""
    d = read()
    _audit(by, "setup.emergency_stop")                 # while the audit area is still on
    switches.store_choice(master="off", by=_actor(by))
    d["emergency"] = {"at": _iso(now), "by": _actor(by)}
    if d["state"] == "pending":
        d["state"] = "skipped"
    _note(d, by, "emergency stop", now)
    _write(d)
    return switch_rows()


# ---------------------------------------------------------------- the demo company

DEMO = {
    "en": {
        "decisions": [
            ("demo-observer", "Chief mode", "The Chief starts as an observer: it proposes, a person clicks."),
            ("demo-budget", "Budgets", "Every provider account gets a monthly budget; the regulator only observes at first."),
        ],
        "requests": [
            ("Add a dark theme to the dashboard", "open"),
            ("Weekly summary of finished tasks by e-mail", "planned"),
            ("Show the remaining time of every running task", "in_progress"),
        ],
        "notes": [
            ("Welcome to the demo company", "A short tour: the Chief is the entry point, tasks run in slots, the watchers are off until you switch them on."),
            ("How the demo works", "Everything marked as demo can be removed in one click on the switch page. No key was used."),
        ],
        "chat": [
            ("What is going on in the company today?",
             "Quiet day: two tasks finished, nothing waits for your decision. This conversation is a demo, no model ran."),
        ],
    },
    "de": {
        "decisions": [
            ("demo-observer", "Chef-Modus", "Der Chef startet als Beobachter: Er schlägt vor, ein Mensch klickt."),
            ("demo-budget", "Budgets", "Jedes Anbieter-Konto bekommt ein Monatsbudget; der Regler beobachtet zuerst nur."),
        ],
        "requests": [
            ("Ein dunkles Design für die Übersicht", "open"),
            ("Wöchentliche Zusammenfassung erledigter Aufgaben per E-Mail", "planned"),
            ("Restzeit jeder laufenden Aufgabe anzeigen", "in_progress"),
        ],
        "notes": [
            ("Willkommen in der Demo-Firma", "Eine kurze Tour: Der Chef ist die Eingabestelle, Aufgaben laufen in Plätzen, die Wächter bleiben aus, bis Sie sie einschalten."),
            ("So funktioniert die Demo", "Alles, was als Demo markiert ist, lässt sich auf der Schalter-Seite mit einem Klick entfernen. Es wurde kein Schlüssel benutzt."),
        ],
        "chat": [
            ("Was ist heute in der Firma los?",
             "Ruhiger Tag: zwei Aufgaben sind fertig, nichts wartet auf Ihre Entscheidung. Dieses Gespräch ist eine Demo, es lief kein Modell."),
        ],
    },
}


def demo_on(by, lang=None, now=None, state=None):
    """Seed the demo company (needs the company on and the database). Idempotent: a second call changes nothing.
    Returns the ids it made (or None when the demo already exists)."""
    if not switches.master_on():
        raise Conflict("switch the company on first")
    from . import book, knowledge, store              # noqa: PLC0415
    d = state if state is not None else read()
    if d.get("demo"):
        return None
    texts = DEMO.get(lang if lang in DEMO else "en")
    ts = time.time() if now is None else now
    made = {"at": _iso(ts), "decisions": [], "requests": [], "notes": [], "chat": []}
    who = "demo"
    if switches.enabled("book"):
        for key, topic, text in texts["decisions"]:
            dec, _created = book.set_decision({"key": key, "topic": topic, "text": text, "state": "approved",
                                               "source": "demo"}, who, now=ts)
            made["decisions"].append(dec["id"])
        for quote, st in texts["requests"]:
            r = book.create_request({"quote": quote, "source": "demo"}, who, now=ts)
            made["requests"].append(r["id"])
            if st != "open":
                try:
                    book.set_request_state(r["id"], {"state": st}, who, now=ts)
                except Exception:                      # noqa: BLE001 - the demo is decoration, a refused step is not an error
                    pass
    if switches.enabled("knowledge") and knowledge.enabled():
        for name, body in texts["notes"]:
            try:
                doc = knowledge.save(kind="note", name=name, description="Demo", body=body, by=who)
                made["notes"].append(doc["path"])
            except Exception:                          # noqa: BLE001
                pass
    if switches.enabled("chief"):
        with store.tx() as c:
            for q, a in texts["chat"]:
                mid = c.execute("INSERT INTO chat_messages (author, by, kind, body, state, created, seen, answered) "
                                "VALUES ('human', ?, 'text', ?, 'answered', ?, ?, ?)", (who, q, ts, ts, ts)).lastrowid
                rid = c.execute("INSERT INTO chat_messages (author, by, kind, body, reply_to, state, created) "
                                "VALUES ('chief', 'Chief', 'text', ?, ?, '', ?)", (a, mid, ts + 1)).lastrowid
                made["chat"] += [mid, rid]
    d["demo"] = made
    _note(d, by, "demo company on", now)
    if state is None:
        _write(d)
    _audit(by, "setup.demo", "on", {"decisions": len(made["decisions"]), "requests": len(made["requests"])})
    return made


def demo_off(by, now=None):
    """Remove exactly what ``demo_on`` made (by the ids it stored); nothing else is touched. Returns what was removed."""
    if not switches.master_on():
        raise Conflict("switch the company on first")
    d = read()
    made = d.get("demo")
    if not made:
        return {"removed": 0}
    removed = 0
    from . import knowledge, store                     # noqa: PLC0415
    with store.tx() as c:
        for table, ids in (("decisions", made.get("decisions")), ("requests", made.get("requests")),
                           ("chat_messages", made.get("chat"))):
            for i in ids or []:
                if isinstance(i, int) and not isinstance(i, bool):
                    removed += c.execute("DELETE FROM %s WHERE id=?" % table, (i,)).rowcount
    for rel in made.get("notes") or []:
        try:
            knowledge.delete(rel, by="demo")
            removed += 1
        except Exception:                              # noqa: BLE001 - already gone is fine
            pass
    d["demo"] = None
    _note(d, by, "demo company removed", now)
    _write(d)
    _audit(by, "setup.demo", "off", {"removed": removed})
    return {"removed": removed}
