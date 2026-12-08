"""Append-only audit log as a hash chain (table ``audit_log``).

Every line stores ``hash = sha256(prev_hash, id, ts, actor, action, target, detail)``; the first line
links to 64 zeros. Changing, inserting, reordering or deleting a line breaks the chain from that
line on. Removing the newest lines leaves a shorter but intact chain, so the newest id and hash are
also written to an anchor file ``<data>/firm/audit-head.json`` (inside the same write transaction);
``verify`` compares the chain end with it. Database triggers refuse UPDATE and DELETE on the table.

Limits (also in docs/firm-core.md): whoever can write both the database file and the anchor file
can rewrite the whole chain consistently. The chain reveals accidental or partial manipulation and
anything done through SQL alone; an external copy of the anchor gives stronger evidence.

Check from the command line (exit 0 = intact, 1 = broken):
    python -m firm.audit verify
"""
import hashlib
import json
import os
import re
import sys
import time

from . import store, switches, wash

GENESIS = "0" * 64
DETAIL_MAX = 4000
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@/-]{0,63}$")


def enabled():
    return switches.enabled("audit")


def head_path():
    return os.path.join(store.data_dir(), "audit-head.json")


def _hash(prev_hash, line_id, ts, actor, action, target, detail):
    body = json.dumps([prev_hash, line_id, ts, actor, action, target, detail], ensure_ascii=False,
                      separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _write_head(line_id, digest):
    store.ensure_data_dir()
    tmp = "%s.%d.tmp" % (head_path(), os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"id": line_id, "hash": digest}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, head_path())


def read_head():
    try:
        with open(head_path(), encoding="utf-8") as f:
            d = json.load(f)
        return {"id": int(d["id"]), "hash": str(d["hash"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def append(actor, action, target="", detail="", now=None):
    """Add one line. Returns its id, or None while the audit area is switched off."""
    if not enabled():
        return None
    for label, v in (("actor", actor), ("action", action)):
        if not isinstance(v, str) or not _NAME.match(v):
            raise ValueError("%s must be 1-64 characters: letters, digits, _ . : @ / -" % label)
    target = str(target or "")
    if not isinstance(detail, str):
        detail = json.dumps(detail, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    # the chain is append-only: a credential written here could never be removed again (security review A1)
    target, detail = (wash.redact(x, strict=False)[0] for x in (target, detail))
    target, detail = target[:200], detail[:DETAIL_MAX]
    ts = store.iso(time.time() if now is None else now)
    with store.tx() as c:
        last = c.execute("SELECT id, hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
        line_id = (last["id"] + 1) if last else 1
        prev = last["hash"] if last else GENESIS
        digest = _hash(prev, line_id, ts, actor, action, target, detail)
        c.execute("INSERT INTO audit_log (id, ts, actor, action, target, detail, hash, prev_hash) "
                  "VALUES (?,?,?,?,?,?,?,?)", (line_id, ts, actor, action, target, detail, digest, prev))
        _write_head(line_id, digest)   # under the write lock: anchors are written in commit order
    return line_id


def verify():
    """Walk the whole chain. Returns {ok, count, first_bad, reason, head}."""
    prev, expect, count, last_hash = GENESIS, 1, 0, None
    for r in store.query_all("SELECT * FROM audit_log ORDER BY id"):
        count += 1
        if r["id"] != expect:
            return _bad(count, expect if r["id"] > expect else r["id"],
                        "line %d is missing or the numbering was changed" % expect)
        if r["prev_hash"] != prev:
            return _bad(count, r["id"], "line %d does not link to the line before it" % r["id"])
        if _hash(r["prev_hash"], r["id"], r["ts"], r["actor"], r["action"], r["target"], r["detail"]) != r["hash"]:
            return _bad(count, r["id"], "line %d was changed after it was written" % r["id"])
        prev, last_hash, expect = r["hash"], r["hash"], expect + 1
    head = read_head()
    if count == 0:
        if head:
            return _bad(0, 1, "the log is empty but the anchor names line %d" % head["id"])
        return {"ok": True, "count": 0, "first_bad": None, "reason": "", "head": None}
    if head is None:
        return _bad(count, None, "the anchor file is missing")
    if head["id"] != count or head["hash"] != last_hash:
        if head["id"] > count:
            return _bad(count, count + 1, "lines after %d were removed (anchor names line %d)" % (count, head["id"]))
        return _bad(count, head["id"], "the chain end does not match the anchor")
    return {"ok": True, "count": count, "first_bad": None, "reason": "", "head": last_hash}


def _bad(count, first_bad, reason):
    return {"ok": False, "count": count, "first_bad": first_bad, "reason": reason, "head": None}


def recent(limit=50):
    rows = store.query_all("SELECT id, ts, actor, action, target, detail FROM audit_log ORDER BY id DESC LIMIT ?",
                           (max(1, min(int(limit), 500)),))
    return [dict(r) for r in rows]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] != ["verify"]:
        print("usage: python -m firm.audit verify", file=sys.stderr)
        return 2
    res = verify()
    if res["ok"]:
        print("audit chain intact: %d lines" % res["count"])
        return 0
    print("audit chain BROKEN: %s" % res["reason"], file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
