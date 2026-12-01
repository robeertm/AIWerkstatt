"""Internal service register (table ``service_register``).

Background services announce themselves: name, title, purpose, the area switch they depend on and
their period; on every run they report state, last run and next run. The company view (F1) shows
this list. Each service has a kill switch file ``<data>/firm/OFF-<name>``: while it exists the
service skips its work and reports ``off``. The file works without the app (``touch`` it on the
host volume) and survives restarts.

    python -m firm.register list
    python -m firm.register off <name>      # creates the kill switch file
    python -m firm.register on <name>       # removes it
"""
import calendar
import json
import os
import re
import sys
import time

from . import audit, store, switches

STATES = ("idle", "ok", "running", "error", "off")
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


def enabled():
    return switches.enabled("register")


def check_name(name):
    """Service names are short slugs; anything else (paths, dots, upper case) is refused."""
    if not isinstance(name, str) or not _NAME.match(name):
        raise ValueError("service name must be 1-48 characters: a-z, 0-9 and -, starting with a letter or digit")
    return name


def off_path(name):
    return os.path.join(store.data_dir(), "OFF-%s" % check_name(name))


def is_off(name):
    return os.path.exists(off_path(name))


def set_off(name, off=True, actor="cli"):
    """Create (off=True) or remove the kill switch file. Writes an audit line when it changed."""
    path = off_path(name)
    changed = off != os.path.exists(path)
    if off:
        store.ensure_data_dir()
        with open(path, "w", encoding="utf-8") as f:
            f.write("switched off at %s by %s\n" % (store.iso(), actor))
    elif changed:
        os.remove(path)
    if changed:
        audit.append(actor, "service.off" if off else "service.on", name)
    return changed


def announce(name, title, purpose, switch=None, every_s=None, now=None):
    """Create or update the static part of a service entry; keeps state and run times."""
    check_name(name)
    if switch is not None:
        switches.area_env(switch)   # unknown area -> ValueError
    ts = store.iso(time.time() if now is None else now)
    with store.tx() as c:
        c.execute("INSERT INTO service_register (name, title, purpose, switch, every_s, updated_at) VALUES (?,?,?,?,?,?) "
                  "ON CONFLICT(name) DO UPDATE SET title=excluded.title, purpose=excluded.purpose, "
                  "switch=excluded.switch, every_s=excluded.every_s, updated_at=excluded.updated_at",
                  (name, str(title)[:120], str(purpose)[:400], switch, every_s, ts))


def beat(name, state="ok", detail="", ran=True, next_run=None, now=None):
    """Record a run: state, optional detail (first line, 300 characters), last run (when ``ran``)
    and the planned next run (epoch seconds or None)."""
    check_name(name)
    if state not in STATES:
        raise ValueError("state must be one of %s" % ", ".join(STATES))
    t = time.time() if now is None else now
    detail = (str(detail or "").strip().splitlines() or [""])[0][:300]
    nxt = store.iso(next_run) if next_run else None
    with store.tx() as c:
        if c.execute("SELECT 1 FROM service_register WHERE name=?", (name,)).fetchone() is None:
            c.execute("INSERT INTO service_register (name, updated_at) VALUES (?,?)", (name, store.iso(t)))
        if ran:
            c.execute("UPDATE service_register SET state=?, detail=?, last_run=?, next_run=?, updated_at=? WHERE name=?",
                      (state, detail, store.iso(t), nxt, store.iso(t), name))
        else:
            c.execute("UPDATE service_register SET state=?, detail=?, next_run=?, updated_at=? WHERE name=?",
                      (state, detail, nxt, store.iso(t), name))


def _epoch(iso):
    try:
        return calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def entries(now=None):
    """All services with their kill switch, area switch and a ``stale`` flag (next run overdue by more
    than its period, at least a minute)."""
    t = time.time() if now is None else now
    out = []
    for r in store.query_all("SELECT * FROM service_register ORDER BY name"):
        d = dict(r)
        d["off"] = is_off(d["name"]) if _NAME.match(d["name"]) else False
        d["switch_on"] = switches.enabled(d["switch"]) if d.get("switch") else switches.master_on()
        nxt = _epoch(d.get("next_run"))
        grace = max(60, int(d.get("every_s") or 0))
        d["stale"] = bool(nxt and not d["off"] and d["state"] != "off" and t > nxt + grace)
        out.append(d)
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["list"]:
        print(json.dumps(entries(), indent=2, ensure_ascii=False))
        return 0
    if len(argv) == 2 and argv[0] in ("off", "on"):
        changed = set_off(argv[1], argv[0] == "off", actor="cli")
        print("%s %s%s" % (argv[1], argv[0], "" if changed else " (unchanged)"))
        return 0
    print("usage: python -m firm.register list | off <name> | on <name>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
