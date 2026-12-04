"""Chat with the Chief (company entry C3, docs/chief-chat.md).

One timeline of ``chat_messages``: what people write (``author = human``), what the Chief says (``chief``), and the
cards the Chief puts into the conversation (a question with option buttons, a proposal to approve). A card points at
its ``chief_questions`` / ``chief_proposals`` row by ``ref``; its live state is read from there, never copied.

* **State of every message from a person**: ``sent`` (stored, the wake event is out), ``seen`` (the Chief's wake
  batch that carried it was filed), ``answered`` (the Chief wrote a reply that names it in ``reply_to``). Every message
  needs its own reply: an open one is marked, so no message is left without an answer.
* **Replies** come from the Chief token only (``aiw reply <number> "<text>"``). One reply names ONE message; answering
  two messages takes two replies (there is no way to settle several with one).
* **Chat protection**: text that looks like a credential (``wash.looks_secret``) is held back with the rule names, never
  the match. Sending anyway stores and forwards the washed text, so the value reaches no table, event or log.
* **Attachments**: at most 3 per message, 2 MB each. A positive list of types (png, jpeg, gif, webp; plain text,
  markdown, csv, json), the content is checked against the type, text is washed. Nothing else is accepted (no svg, no
  html). They are served with the stored type, ``nosniff`` and a sandboxing policy.
* **Rights** (the routes enforce them, the matrix test pins them): admins write; members read and write while the
  setting ``chat_member_write`` is on (default on); guests have no chat. Switching the mode, the model and approving
  a proposal stay with admins.

Everything runs only while ``AIWERKSTATT_FIRM`` and the area switch ``AIWERKSTATT_FIRM_CHIEF`` are on (this is part of
the Chief area, there is no extra switch).
"""
import base64
import binascii
import json
import re
import time

from . import audit, chief, events, store, wash

TEXT_MAX = chief.TEXT_MAX
ATTACH_MAX = 3
ATTACH_BYTES = 2 * 1024 * 1024
NAME_MAX = 80
PAGE_MAX = 200
SETTING_MEMBER_WRITE = "chat_member_write"
READ_KEY = "chat_read:"

# type -> check of the first bytes (images) or "text" (decoded as UTF-8, washed)
IMAGE_TYPES = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/gif": (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",),
}
TEXT_TYPES = {"text/plain": (".txt", ".log"), "text/markdown": (".md",), "text/csv": (".csv",),
              "application/json": (".json",)}
CRITICAL = ("task", "followup")      # approving these starts agent work: a fresh confirmation when sign-in security is on


class LooksSecret(Exception):
    """The text looks like a credential. ``rules`` names the rules that matched, never the value."""
    status = 409

    def __init__(self, rules):
        super().__init__("This looks like a key.")
        self.rules = list(rules)


class Forbidden(Exception):
    status = 403


def enabled():
    return chief.enabled()


def is_critical(action):
    return action in CRITICAL


# ------------------------------------------------------------------ member write setting

def _setting(k, default=None):
    r = store.query_one("SELECT value FROM firm_settings WHERE key=?", (k,))
    if not r:
        return default
    try:
        return json.loads(r["value"])
    except ValueError:
        return default


def member_write():
    return bool(_setting(SETTING_MEMBER_WRITE, True))


def set_member_write(on, by):
    on = bool(on)
    before = member_write()
    with store.tx() as c:
        c.execute("INSERT INTO firm_settings(key, value, updated, updated_by) VALUES(?,?,?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated=excluded.updated, "
                  "updated_by=excluded.updated_by", (SETTING_MEMBER_WRITE, json.dumps(on), store.iso(), str(by)[:64]))
    if before != on:
        audit.append(chief._actor(by), "chat.member_write", "on" if on else "off", {"before": before})
    return on


def can_write(role):
    """Admins always, members while the setting is on, guests never."""
    return role == "admin" or (role == "member" and member_write())


# ------------------------------------------------------------------ attachments

def _clean_name(name):
    n = re.sub(r"[^A-Za-z0-9._ -]", "_", str(name or "").replace("\\", "/").rsplit("/", 1)[-1]).strip(" .")
    return n[:NAME_MAX] or "file"


def check_attachment(item):
    """``(name, mime, bytes)`` of a clean attachment or raise ``chief.Invalid``. ``item`` = {name, mime, data} with the
    data as base64. Text is washed; an image must start like its type."""
    if not isinstance(item, dict):
        raise chief.Invalid("an attachment must be an object")
    name, mime = _clean_name(item.get("name")), str(item.get("mime") or "").strip().lower()
    raw = item.get("data")
    if not isinstance(raw, str) or not raw:
        raise chief.Invalid("the attachment %s has no data" % name)
    if len(raw) > ATTACH_BYTES * 4 // 3 + 8:
        raise chief.Invalid("the attachment %s is larger than 2 MB" % name)
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise chief.Invalid("the attachment %s is not valid base64" % name)
    if not data or len(data) > ATTACH_BYTES:
        raise chief.Invalid("the attachment %s must be between 1 byte and 2 MB" % name)
    if mime in IMAGE_TYPES:
        if not any(data.startswith(m) for m in IMAGE_TYPES[mime]) or (mime == "image/webp" and data[8:12] != b"WEBP"):
            raise chief.Invalid("the attachment %s is not a real %s" % (name, mime))
        return name, mime, data
    if mime in TEXT_TYPES:
        if not name.lower().endswith(TEXT_TYPES[mime]):
            raise chief.Invalid("the name of %s does not fit its type" % name)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise chief.Invalid("the attachment %s is not UTF-8 text" % name)
        if "\x00" in text:
            raise chief.Invalid("the attachment %s is not text" % name)
        return name, mime, wash.clean(text, limit=ATTACH_BYTES, strict=False, where="chat attachment").encode("utf-8")
    raise chief.Invalid("the type of %s is not allowed (images: png, jpeg, gif, webp; text: txt, md, csv, json)" % name)


# ------------------------------------------------------------------ writing

def _need_chat():
    if not enabled():
        raise chief.NotFound("the Chief is switched off")


def post(text, by, attachments=None, force=False, now=None):
    """A person writes to the Chief. Stored as ``sent``, emitted as ``chief.message`` (wakes the Chief at once).
    Raises ``LooksSecret`` unless ``force``; with ``force`` the washed text is what is stored and forwarded."""
    _need_chat()
    ts = time.time() if now is None else now
    text = str(text or "").replace("\r\n", "\n").strip()
    if len(text) > TEXT_MAX:
        raise chief.Invalid("the message is longer than %d characters" % TEXT_MAX)
    items = attachments or []
    if not isinstance(items, list) or len(items) > ATTACH_MAX:
        raise chief.Invalid("at most %d attachments per message" % ATTACH_MAX)
    if not text and not items:
        raise chief.Invalid("the message is empty")
    if chief.mode() == "off":
        raise chief.Conflict("the Chief is off; switch it on first")
    checked = [check_attachment(i) for i in items]
    if text and not force:
        rules = wash.findings(text)
        if rules:
            raise LooksSecret(rules)
    body = wash.clean(text, limit=TEXT_MAX, strict=False, where="chat message")
    who = chief._clean(by, 40)
    with store.tx() as c:
        mid = c.execute("INSERT INTO chat_messages (author, by, kind, body, state, created) VALUES (?,?,?,?,?,?)",
                        ("human", who, "text", body, "sent", ts)).lastrowid
        for name, mime, data in checked:
            c.execute("INSERT INTO chat_attachments (message_id, name, mime, size, data, created) VALUES (?,?,?,?,?,?)",
                      (mid, name, mime, len(data), data, ts))
    payload = {"text": body, "by": who, "message": mid,
               "attachments": [{"name": n, "mime": m, "size": len(d)} for n, m, d in checked]}
    eid = events.emit("chief.message", payload)
    return {"message": get(mid), "event": eid}


def reply(reply_to, text, by, now=None):
    """The Chief answers ONE message of a person (``reply_to`` is required). That message becomes ``answered``."""
    chief.check_live()
    ts = time.time() if now is None else now
    try:
        rid = int(reply_to)
    except (TypeError, ValueError):
        raise chief.Invalid("reply_to must name a message")
    body = wash.clean(text, limit=TEXT_MAX, strict=False, where="chat reply")
    if not body:
        raise chief.Invalid("the reply is empty")
    target = store.query_one("SELECT * FROM chat_messages WHERE id=?", (rid,))
    if not target or target["author"] != "human":
        raise chief.NotFound("no message %s from a person" % rid)
    with store.tx() as c:
        mid = c.execute("INSERT INTO chat_messages (author, by, kind, body, reply_to, state, created) "
                        "VALUES (?,?,?,?,?,?,?)", ("chief", "Chief", "text", body, rid, "", ts)).lastrowid
        c.execute("UPDATE chat_messages SET state='answered', answered=? WHERE id=? AND author='human'", (ts, rid))
    events.emit("chief.reply", {"message": rid, "reply": mid})
    return get(mid)


def say(text, by="chief", now=None):
    """A line from the Chief that answers nothing in particular (a status note). Never a substitute for a reply."""
    chief.check_live()
    ts = time.time() if now is None else now
    body = wash.clean(text, limit=TEXT_MAX, strict=False, where="chat note")
    if not body:
        raise chief.Invalid("the note is empty")
    with store.tx() as c:
        mid = c.execute("INSERT INTO chat_messages (author, by, kind, body, state, created) VALUES (?,?,?,?,?,?)",
                        ("chief", "Chief", "text", body, "", ts)).lastrowid
    return get(mid)


def add_card(kind, ref, text, by="chief", now=None):
    """Put a question or proposal of the Chief into the conversation (called by ``chief.ask`` / ``chief.propose``)."""
    if kind not in ("question", "proposal") or not enabled():
        return None
    ts = time.time() if now is None else now
    with store.tx() as c:
        return c.execute("INSERT INTO chat_messages (author, by, kind, body, ref, state, created) VALUES (?,?,?,?,?,?,?)",
                         ("chief", "Chief", kind, wash.clean(text, limit=2000, strict=False), int(ref), "", ts)).lastrowid


def mark_seen(message_ids, now=None):
    """The wake batch with these messages was filed into the Chief thread: ``sent`` becomes ``seen``."""
    ids = [int(i) for i in message_ids if isinstance(i, int) and not isinstance(i, bool)]
    if not ids:
        return 0
    ts = time.time() if now is None else now
    marks = ",".join("?" * len(ids))
    with store.tx() as c:
        return c.execute("UPDATE chat_messages SET state='seen', seen=? WHERE state='sent' AND author='human' "
                         "AND id IN (%s)" % marks, [ts] + ids).rowcount


# ------------------------------------------------------------------ reading

def _attachments(ids):
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out = {}
    for r in store.query_all("SELECT id, message_id, name, mime, size FROM chat_attachments WHERE message_id IN (%s) "
                             "ORDER BY id" % marks, list(ids)):
        out.setdefault(r["message_id"], []).append(
            {"id": r["id"], "name": r["name"], "mime": r["mime"], "size": r["size"], "image": r["mime"] in IMAGE_TYPES,
             "url": "/api/firm/chat/attachments/%d" % r["id"]})
    return out


def _card(kind, ref):
    if kind == "question":
        r = store.query_one("SELECT * FROM chief_questions WHERE id=?", (ref,))
        if not r:
            return None
        return {"id": r["id"], "options": json.loads(r["options"] or "[]"), "state": r["state"],
                "answer": r["answer"], "answered_by": r["answered_by"]}
    r = store.query_one("SELECT * FROM chief_proposals WHERE id=?", (ref,))
    if not r:
        return None
    payload = json.loads(r["payload"] or "{}")
    return {"id": r["id"], "action": r["action"], "state": r["state"], "reason": r["reason"],
            "critical": is_critical(r["action"]), "summary": summary(r["action"], payload), "decided_by": r["decided_by"]}


def summary(action, payload):
    """One short line for a proposal card, without the full text of a task."""
    if action == "task":
        return "%s: %s" % (chief._clean(payload.get("project"), 64), chief._clean(payload.get("title"), 120))
    if action == "followup":
        return "#%s: %s" % (payload.get("thread"), chief._clean(payload.get("text"), 120))
    if action == "priority":
        return "#%s: %s%s" % (payload.get("thread"), payload.get("action"),
                              (" %s" % payload["position"]) if payload.get("position") else "")
    if action == "stop":
        return "#%s: %s" % (payload.get("thread"), chief._clean(payload.get("reason"), 120))
    return chief._clean(action, 40)


def _shape(r, atts):
    d = {"id": r["id"], "author": r["author"], "by": r["by"], "kind": r["kind"], "text": r["body"],
         "reply_to": r["reply_to"], "state": r["state"] or None, "at": store.iso(r["created"]),
         "seen_at": store.iso(r["seen"]) if r["seen"] else None,
         "answered_at": store.iso(r["answered"]) if r["answered"] else None,
         "open": r["author"] == "human" and r["state"] != "answered", "attachments": atts.get(r["id"], [])}
    if r["kind"] in ("question", "proposal"):
        d["card"] = _card(r["kind"], r["ref"])
    return d


def get(mid):
    r = store.query_one("SELECT * FROM chat_messages WHERE id=?", (int(mid),))
    if not r:
        raise chief.NotFound("no message %s" % mid)
    return _shape(r, _attachments([r["id"]]))


def timeline(since=0, limit=100):
    """The newest ``limit`` messages with id above ``since``, oldest first. ``since=0``: the newest page."""
    limit = max(1, min(int(limit), PAGE_MAX))
    if since:
        rows = store.query_all("SELECT * FROM chat_messages WHERE id>? ORDER BY id LIMIT ?", (int(since), limit))
    else:
        rows = list(reversed(store.query_all("SELECT * FROM chat_messages ORDER BY id DESC LIMIT ?", (limit,))))
    atts = _attachments([r["id"] for r in rows])
    return [_shape(r, atts) for r in rows]


def attachment(aid):
    r = store.query_one("SELECT name, mime, data FROM chat_attachments WHERE id=?", (int(aid),))
    if not r:
        raise chief.NotFound("no attachment %s" % aid)
    return r["name"], r["mime"], bytes(r["data"])


def attachment_text(message_id, limit=1500):
    """Washed text of the text attachments of a message, for the Chief's wake line (images only by name)."""
    out = []
    for r in store.query_all("SELECT name, mime, data FROM chat_attachments WHERE message_id=? ORDER BY id",
                             (int(message_id),)):
        if r["mime"] in TEXT_TYPES:
            out.append((r["name"], bytes(r["data"]).decode("utf-8", "replace")[:limit]))
    return out


def open_count():
    return store.query_one("SELECT COUNT(*) AS n FROM chat_messages WHERE author='human' AND state!='answered'")["n"]


def _kv(k):
    r = store.query_one("SELECT v FROM firm_kv WHERE k=?", (k,))
    return r["v"] if r else None


def unread(user):
    """Messages and cards of the Chief after this person's read marker."""
    upto = int(_kv(READ_KEY + str(user)[:64]) or 0)
    return store.query_one("SELECT COUNT(*) AS n FROM chat_messages WHERE author!='human' AND id>?", (upto,))["n"]


def mark_read(user, upto):
    """Move the read marker forward (never back) to ``upto`` (at most the newest id)."""
    newest = store.query_one("SELECT COALESCE(MAX(id),0) AS m FROM chat_messages")["m"]
    try:
        upto = max(0, min(int(upto), newest))
    except (TypeError, ValueError):
        raise chief.Invalid("upto must be a number")
    key = READ_KEY + str(user)[:64]
    with store.tx() as c:
        cur = int((c.execute("SELECT v FROM firm_kv WHERE k=?", (key,)).fetchone() or ["0"])[0] or 0)
        chief._kv_set(c, key, max(cur, upto))
    return max(cur, upto)


def line_state(alive, now=None):
    """The state line of the Chief: ``off``, ``thinking`` (a run is going), ``quiet`` (idle, nothing open, woke in the
    last 30 minutes) or ``asleep``."""
    ts = time.time() if now is None else now
    st = chief.status(now=ts, alive=alive)
    if st["mode"] == "off" or st["killed"]:
        return "off"
    if alive:
        return "thinking"
    last = store.query_one("SELECT created FROM chief_wakes ORDER BY id DESC LIMIT 1")
    if last and ts - last["created"] <= 1800 and not open_count() and not st["pending_events"]:
        return "quiet"
    return "asleep"
