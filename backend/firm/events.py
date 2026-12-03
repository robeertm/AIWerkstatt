"""Internal event bus of the company core (table ``firm_events``).

* ``emit(kind, payload)`` stores one event and returns its id; while the master switch or the
  ``events`` area is off it does nothing and returns None.
* ``claim(consumer)`` hands out open events to ONE reader: the claim runs under the database write
  lock (BEGIN IMMEDIATE), so two readers, also in two processes, never receive the same event.
  Each claim carries a lease (default 60 s).
* ``ack(consumer, ids)`` closes events for good; an acknowledged event is never handed out again.
  Only the reader holding the claim can acknowledge it.
* An event claimed but not acknowledged before its lease ends (the reader crashed) goes to the next
  reader. Delivery is therefore "exactly once" for every event that is acknowledged, and "again
  after the lease" only for events whose reader never confirmed them.
* ``since(after_id)`` is a read-only feed for the API; it never claims or acknowledges.
* ``prune(days=30)`` removes events older than the retention (acknowledged or not); the ``firm``
  worker runs it every hour.
"""
import json
import re
import time

from . import store, switches, wash

RETENTION_DAYS = 30
LEASE_S = 60
PAYLOAD_MAX = 64 * 1024
CLAIM_MAX = 500

_KIND = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_CONSUMER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")


def enabled():
    return switches.enabled("events")


def _check_consumer(consumer):
    if not isinstance(consumer, str) or not _CONSUMER.match(consumer):
        raise ValueError("consumer must be 1-64 characters: letters, digits, _ . : -")


def _row(r):
    return {"id": r["id"], "kind": r["kind"], "payload": json.loads(r["payload"] or "{}"),
            "created": r["created"], "delivered_at": r["delivered_at"], "deliveries": r["deliveries"],
            "acked": r["acked_at"] is not None, "acked_at": r["acked_at"]}


def emit(kind, payload=None, now=None):
    """Store an event. Returns its id, or None while the event bus is switched off."""
    if not enabled():
        return None
    if not isinstance(kind, str) or not _KIND.match(kind):
        raise ValueError("kind must be 1-64 characters: lower-case letters, digits, _ . -")
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    if switches.enabled("secrets"):
        payload = wash.clean_data(payload, where="event payload")     # a credential never rides on the event bus
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    if len(body.encode("utf-8")) > PAYLOAD_MAX:
        raise ValueError("payload larger than %d bytes" % PAYLOAD_MAX)
    ts = time.time() if now is None else now
    with store.tx() as c:
        cur = c.execute("INSERT INTO firm_events (kind, payload, created, created_ts) VALUES (?,?,?,?)",
                        (kind, body, store.iso(ts), ts))
        return cur.lastrowid


def claim(consumer, limit=50, lease_s=LEASE_S, kinds=None, now=None):
    """Hand out up to ``limit`` open events (oldest first) to ``consumer`` with a lease of ``lease_s``.
    ``kinds`` optionally restricts the claim to these kinds. Returns a list of events."""
    _check_consumer(consumer)
    limit = max(1, min(int(limit), CLAIM_MAX))
    ts = time.time() if now is None else now
    where = "acked_at IS NULL AND (lease_until IS NULL OR lease_until < ?)"
    args = [ts]
    if kinds:
        kinds = list(kinds)
        where += " AND kind IN (%s)" % ",".join("?" * len(kinds))
        args += kinds
    with store.tx() as c:
        ids = [r[0] for r in c.execute("SELECT id FROM firm_events WHERE %s ORDER BY id LIMIT ?" % where,
                                       args + [limit]).fetchall()]
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        c.execute("UPDATE firm_events SET claimed_by=?, lease_until=?, delivered_at=?, deliveries=deliveries+1 "
                  "WHERE id IN (%s)" % marks, [consumer, ts + lease_s, store.iso(ts)] + ids)
        rows = c.execute("SELECT * FROM firm_events WHERE id IN (%s) ORDER BY id" % marks, ids).fetchall()
    return [_row(r) for r in rows]


def ack(consumer, ids, now=None):
    """Acknowledge events this consumer holds. Returns how many were closed now; ids that belong to
    another reader (its lease ran out and someone else claimed it) or are closed already are skipped."""
    _check_consumer(consumer)
    ids = [int(i) for i in ids]
    if not ids:
        return 0
    ts = time.time() if now is None else now
    with store.tx() as c:
        cur = c.execute("UPDATE firm_events SET acked_at=?, lease_until=NULL WHERE id IN (%s) "
                        "AND claimed_by=? AND acked_at IS NULL" % ",".join("?" * len(ids)),
                        [store.iso(ts)] + ids + [consumer])
        return cur.rowcount


def since(after_id=0, limit=100, kind=None):
    """Read-only feed: events with an id above ``after_id`` (oldest first). Never claims anything."""
    limit = max(1, min(int(limit), CLAIM_MAX))
    if kind:
        rows = store.query_all("SELECT * FROM firm_events WHERE id>? AND kind=? ORDER BY id LIMIT ?",
                               (int(after_id), kind, limit))
    else:
        rows = store.query_all("SELECT * FROM firm_events WHERE id>? ORDER BY id LIMIT ?", (int(after_id), limit))
    return [_row(r) for r in rows]


def prune(days=RETENTION_DAYS, now=None):
    """Delete events older than ``days``. Returns the number deleted."""
    ts = time.time() if now is None else now
    with store.tx() as c:
        return c.execute("DELETE FROM firm_events WHERE created_ts < ?", (ts - days * 86400,)).rowcount


def stats():
    r = store.query_one("SELECT COUNT(*) AS n, SUM(acked_at IS NULL) AS open, MAX(id) AS last FROM firm_events")
    return {"total": r["n"] or 0, "open": r["open"] or 0, "last_id": r["last"] or 0}
