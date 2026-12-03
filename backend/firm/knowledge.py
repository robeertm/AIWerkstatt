"""Knowledge store of the company part (plan entry M1, docs/knowledge-store.md, blueprint 4.3 and AD-6).

The source of truth are plain markdown files in one folder (the ``knowledge`` volume). They stay readable and editable
outside the app, can be backed up with any file tool and use the common agent memory format::

    ---
    name: short-name
    description: one line, used to decide relevance
    metadata:
      type: feedback
    ---
    The text.

Layout (the folder decides the kind)::

    memory/       kind memory     facts and preferences
    lessons/      kind lesson     rule + why + how to apply
    handover/     kind handover   daily handover
    projects/     kind project    one master document per project (projects/<slug>.md)
    notes/        kind note       everything else (night reports live in notes/reports/)
    INDEX.md                      written automatically: newest first, at most 150 lines
    <folder>/INDEX.md             topic index per kind, written automatically
    .history/<path>/              revisions: append-only copies 000001.md, 000002.md ... plus revisions.jsonl

The database is ONLY an index and can be thrown away at any time (``rebuild()``): table ``knowledge_index`` (one row
per file), the full-text table ``knowledge_fts`` (FTS5, ``unicode61 remove_diacritics 2``, so "uber" finds "Über") and
``knowledge_links`` (``[[name]]`` and relative markdown links, resolved to files, read backwards as backlinks).

Every save is washed first (``firm.wash``, the rules of the leak scanner): a finding refuses the save and names the
rule, never the value. Files changed outside the app are picked up by the company worker (``job()``, a polling file
watcher: portable, no inotify needed on any host), get a revision of their own and are indexed with washed text.

Standard library only. Nothing here runs while ``AIWERKSTATT_FIRM`` or ``AIWERKSTATT_FIRM_KNOWLEDGE`` is off.
"""
import contextlib
import hashlib
import io
import json
import logging
import os
import posixpath
import re
import stat
import threading
import time
import unicodedata
import zipfile
from urllib.parse import unquote

from . import audit, store, switches, wash

try:                       # file lock between the web app and the worker (both Linux in the containers)
    import fcntl
except ImportError:        # pragma: no cover - running from source on a system without fcntl
    fcntl = None

log = logging.getLogger("aiwerkstatt.knowledge")

AREA = "knowledge"
KINDS = (("memory", "memory"), ("lesson", "lessons"), ("handover", "handover"), ("project", "projects"),
         ("note", "notes"))
FOLDER = dict(KINDS)
KIND_OF = {folder: kind for kind, folder in KINDS}
KIND_TITLE = {"memory": "Memory", "lesson": "Lessons", "handover": "Handover", "project": "Projects", "note": "Notes"}
HISTORY = ".history"
INDEX_NAME = "INDEX.md"
INDEX_MAX_LINES = 150
TOPIC_MAX_LINES = 400
MAX_BYTES = 1000000             # one document
ZIP_MAX_BYTES = 50000000        # one uploaded archive
ZIP_MAX_UNPACKED = 200000000    # sum of the documents in it
ZIP_MAX_ENTRIES = 5000
LIST_MAX = 500
SYNC_EVERY_S = 10.0             # reads in the web app re-scan at most this often (the worker scans every tick)
MARKER = "<!-- Written automatically by the knowledge store. Edits here are overwritten. -->"
_ADOPT_KEY = "knowledge.adopted"


class Invalid(ValueError):
    status = 400


class NotFound(LookupError):
    status = 404


class Conflict(Exception):
    status = 409


class Refused(Exception):
    """Saving refused by the washing. The text names the rules, never the found value."""
    status = 422

    def __init__(self, rules):
        self.rules = list(rules)
        super().__init__("Not saved: the text contains something that looks like a credential (%s). Remove it and "
                         "save again." % ", ".join(self.rules))


def enabled():
    return switches.enabled(AREA)


def root():
    """The knowledge folder: ``AIWERKSTATT_KNOWLEDGE_ROOT`` (the ``knowledge`` volume in docker-compose.yml), else
    ``<data>/knowledge`` next to the database."""
    r = os.environ.get("AIWERKSTATT_KNOWLEDGE_ROOT", "").strip()
    return os.path.abspath(r or os.path.join(os.path.dirname(store.data_dir()), "knowledge"))


# ---------------------------------------------------------------- paths

_BAD = re.compile(r'[\x00-\x1f\x7f\\:*?"<>|]')


def norm_rel(path):
    """The checked relative path of a document (``memory/x.md``). Refuses everything that could leave the folder or
    touch something that is not a document: absolute paths, ``..``, hidden parts (``.history``), backslashes, drive
    letters, other file types, the generated index files."""
    if not isinstance(path, str) or not path.strip():
        raise Invalid("A document path is needed, for example memory/name.md.")
    p = unicodedata.normalize("NFC", path.strip())
    if p.startswith("/") or _BAD.search(p):
        raise Invalid("The path must be relative and must not contain \\ : * ? \" < > | or control characters.")
    parts = p.split("/")
    for part in parts:
        if part in ("", ".", "..") or part.startswith("."):
            raise Invalid("The path leaves the knowledge folder or names a hidden file.")
    if parts[0] not in KIND_OF or len(parts) < 2:
        raise Invalid("Documents live in one of the folders %s." % ", ".join(f + "/" for _, f in KINDS))
    if not parts[-1].lower().endswith(".md") or len(parts[-1]) < 4:
        raise Invalid("Only markdown documents (.md) are kept here.")
    if parts[-1] == INDEX_NAME:
        raise Invalid("INDEX.md is written automatically.")
    if len(p.encode("utf-8")) > 400 or len(parts) > 8:
        raise Invalid("The path is too long.")
    return p


def file_name(name):
    """A file name from a document name; letters of every script stay (``Übergabe`` -> ``Übergabe.md``)."""
    s = unicodedata.normalize("NFC", str(name or "")).strip()
    if s.lower().endswith(".md"):
        s = s[:-3]
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^\w.-]", "", s).strip(".-_")[:120]
    if not s:
        raise Invalid("The name needs at least one letter or digit.")
    return s + ".md"


def kind_of(rel):
    return KIND_OF.get(rel.split("/", 1)[0], "note")


def _inside(path, base):
    base = os.path.realpath(base)
    real = os.path.realpath(path)
    return real == base or real.startswith(base + os.sep)


def abs_path(rel):
    """Absolute path of a checked relative path. Refuses a symlink anywhere on the way out of the folder."""
    r = root()
    p = os.path.join(r, *rel.split("/"))
    if not _inside(os.path.dirname(p), r) or (os.path.lexists(p) and os.path.islink(p)):
        raise Invalid("The path leaves the knowledge folder.")
    return p


def _history_dir(rel):
    return os.path.join(root(), HISTORY, *rel.split("/"))


# ---------------------------------------------------------------- front matter, title, links

def _unquote_value(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        inner = v[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\") if v[0] == '"' else inner.replace("''", "'")
    return v


def parse(text):
    """``(front matter dict, body)``. Reads the simple subset the memory format uses: ``key: value`` and one nested
    level (``metadata:`` / ``  type: x``). Anything else is kept in the file and ignored here."""
    if not (text.startswith("---\n") or text.startswith("---\r\n")):
        return {}, text
    lines = text.splitlines(True)
    end = None
    for i in range(1, min(len(lines), 300)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, text
    meta, parent = {}, None
    for raw in lines[1:end]:
        line = raw.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^(\s*)([A-Za-z0-9_.-]+):\s*(.*)$", line)
        if not m:
            continue
        indent, key, val = m.groups()
        val = _unquote_value(val)
        if not indent:
            parent = key if val == "" else None
            meta[key] = {} if val == "" else val
        elif parent and isinstance(meta.get(parent), dict):
            meta[parent][key] = val
    return meta, "".join(lines[end + 1:])


def describe(rel, text):
    """name, title, description and type of a document."""
    meta, body = parse(text)
    stem = rel.rsplit("/", 1)[-1][:-3]
    name = meta.get("name") if isinstance(meta.get("name"), str) and meta.get("name").strip() else stem
    md = meta.get("metadata")
    mtype = md.get("type", "") if isinstance(md, dict) else (meta.get("type") if isinstance(meta.get("type"), str) else "")
    title = ""
    description = meta.get("description") if isinstance(meta.get("description"), str) else ""
    for line in body.splitlines():
        s = line.strip()
        if not title and s.startswith("# "):
            title = s[2:].strip()
        elif not description and s and not s.startswith(("#", ">", "-", "|", "```", "<!--")):
            description = s
        if title and description:
            break
    return {"name": name.strip(), "title": (title or name).strip()[:200], "description": description.strip()[:300],
            "type": str(mtype or "").strip()[:40], "body": body}


_FENCE = re.compile(r"^(```|~~~)[^\n]*\n.*?^\1[ \t]*$", re.M | re.S)
_CODE = re.compile(r"`[^`\n]*`")
_WIKI = re.compile(r"\[\[([^\[\]|#\n]+)(?:#[^\[\]|\n]*)?(?:\|[^\[\]\n]*)?\]\]")
_MDLINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(\s*(?:<([^>\n]+)>|([^)\s]+))(?:\s+\"[^\"\n]*\")?\s*\)")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


def links(rel, body):
    """Outgoing links of a document: ``[("wiki", name), ("md", relative path)]``, code blocks left out."""
    text = _CODE.sub("", _FENCE.sub("", body))
    out = []
    for m in _WIKI.finditer(text):
        out.append(("wiki", unicodedata.normalize("NFC", m.group(1).strip())))
    base = posixpath.dirname(rel)
    for m in _MDLINK.finditer(text):
        t = (m.group(1) or m.group(2) or "").strip()
        if not t or _SCHEME.match(t) or t.startswith(("#", "/")):
            continue
        t = unquote(t.split("#", 1)[0])
        if not t.lower().endswith(".md"):
            continue
        target = posixpath.normpath(posixpath.join(base, t))
        if target == ".." or target.startswith("../"):
            continue
        out.append(("md", unicodedata.normalize("NFC", target)))
    return [(s, t) for s, t in dict.fromkeys(out) if t]


def _key(s):
    s = unicodedata.normalize("NFC", str(s or "")).strip()
    if s.lower().endswith(".md"):
        s = s[:-3]
    return s.casefold()


# ---------------------------------------------------------------- index schema

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS knowledge_index (
         uid TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL, stem_key TEXT NOT NULL,
         title TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '', mtype TEXT NOT NULL DEFAULT '',
         rev INTEGER NOT NULL DEFAULT 0, sha256 TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
         washed TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT '', indexed REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS knowledge_index_name ON knowledge_index(name_key)",
    "CREATE INDEX IF NOT EXISTS knowledge_index_stem ON knowledge_index(stem_key)",
    "CREATE INDEX IF NOT EXISTS knowledge_index_kind ON knowledge_index(kind, mtime_ns)",
    """CREATE TABLE IF NOT EXISTS knowledge_links (
         src TEXT NOT NULL, style TEXT NOT NULL, target TEXT NOT NULL, target_uid TEXT,
         PRIMARY KEY (src, style, target))""",
    "CREATE INDEX IF NOT EXISTS knowledge_links_target ON knowledge_links(target_uid)",
)
_FTS = ("CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(uid UNINDEXED, name, title, description, body, "
        "tokenize='unicode61 remove_diacritics 2')")

_lock = threading.RLock()
_ready = {}          # db path -> FTS5 available
_last_sync = {}      # (db path, root) -> monotonic time of the last scan in this process
_adopt_tried = set()  # (db path, root) for which this process has run the one-time adoption


def _ensure():
    """Create the index tables once per database (lazily: a missing FTS5 build must never break the company core)."""
    path = store.db_path()
    if path in _ready:
        return _ready[path]
    with store.tx() as c:
        for stmt in _SCHEMA:
            c.execute(stmt)
        try:
            c.execute(_FTS)
            fts = True
        except Exception as e:     # pragma: no cover - SQLite without FTS5
            log.warning("knowledge search without FTS5 (%s); searching names and descriptions only", e)
            fts = False
    _ready[path] = fts
    return fts


def _fts():
    return _ensure()


@contextlib.contextmanager
def _locked():
    """One writer at a time across threads and processes (web app and worker share the folder)."""
    with _lock:
        hist = os.path.join(root(), HISTORY)
        os.makedirs(hist, exist_ok=True)
        f = open(os.path.join(hist, ".lock"), "a+b")
        try:
            if fcntl is not None:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            if fcntl is not None:
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            f.close()


def _need():
    if not enabled():
        raise NotFound("Not found.")


# ---------------------------------------------------------------- file helpers

def _read(p, limit=MAX_BYTES):
    with open(p, "rb") as f:
        data = f.read(limit + 1)
    return data if len(data) <= limit else None


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _write_atomic(p, data, mtime_ns=None):
    d = os.path.dirname(p)
    os.makedirs(d, exist_ok=True)
    if not _inside(d, root()):
        raise Invalid("The path leaves the knowledge folder.")
    tmp = os.path.join(d, ".%s.%d.tmp" % (os.path.basename(p), os.getpid()))
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)
    if mtime_ns is not None:
        os.utime(p, ns=(mtime_ns, mtime_ns))


def _text(data):
    return data.decode("utf-8", "replace")


def _utf8(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


# ---------------------------------------------------------------- revisions (append-only copies)

def revisions(rel):
    """Every revision of a document, oldest first: rev, at, by, sha256, size, kept (False = not copied because it
    contained a credential), deleted."""
    rel = norm_rel(rel)
    path = os.path.join(_history_dir(rel), "revisions.jsonl")
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and isinstance(r.get("rev"), int):
                    out.append(r)
    except FileNotFoundError:
        pass
    return out


def current_rev(rel):
    revs = revisions(rel)
    return revs[-1]["rev"] if revs else 0


def _last_sha(rel):
    revs = revisions(rel)
    return (revs[-1].get("sha256") or "") if revs and not revs[-1].get("deleted") else ""


def _add_revision(rel, data, by, deleted=False, washed=()):
    """Append one revision: the copy (never overwritten: exclusive create) and its line in revisions.jsonl."""
    d = _history_dir(rel)
    os.makedirs(d, exist_ok=True)
    rev = current_rev(rel) + 1
    kept = not deleted and not washed
    if kept:
        while True:
            try:
                with open(os.path.join(d, "%06d.md" % rev), "xb") as f:
                    f.write(data)
                break
            except FileExistsError:    # a copy without its line (crash between the two writes): take the next number
                rev += 1
    entry = {"rev": rev, "at": store.iso(), "by": str(by or "")[:80], "sha256": "" if deleted else _sha(data),
             "size": 0 if deleted else len(data), "kept": kept}
    if deleted:
        entry["deleted"] = True
    if washed:
        entry["washed"] = sorted(set(washed))
    with open(os.path.join(d, "revisions.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return rev


def revision_bytes(rel, rev):
    rel = norm_rel(rel)
    for r in revisions(rel):
        if r["rev"] == int(rev):
            if r.get("deleted"):
                raise NotFound("Revision %d records the deletion; it has no text." % r["rev"])
            if not r.get("kept"):
                raise NotFound("Revision %d was not kept because it contained a credential." % r["rev"])
            p = os.path.join(_history_dir(rel), "%06d.md" % r["rev"])
            try:
                with open(p, "rb") as f:
                    return f.read()
            except FileNotFoundError:
                raise NotFound("The copy of revision %d is missing." % r["rev"])
    raise NotFound("No revision %s of %s." % (rev, rel))


# ---------------------------------------------------------------- indexing

def _index_one(c, rel, data, size, mtime_ns, by, fts):
    text = _text(data)
    d = describe(rel, text)
    found = wash.findings(text)
    body, desc, title = d["body"], d["description"], d["title"]
    if found:     # the index never holds a credential: washed copies only
        body, desc, title = (wash.redact(x, strict=False)[0] for x in (body, desc, title))
    rev = current_rev(rel)
    c.execute("""INSERT INTO knowledge_index (uid, kind, name, name_key, stem_key, title, description, mtype, rev, sha256,
                   size, mtime_ns, washed, updated_by, indexed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                 ON CONFLICT(uid) DO UPDATE SET kind=excluded.kind, name=excluded.name, name_key=excluded.name_key,
                   stem_key=excluded.stem_key, title=excluded.title, description=excluded.description,
                   mtype=excluded.mtype, rev=excluded.rev, sha256=excluded.sha256, size=excluded.size,
                   mtime_ns=excluded.mtime_ns, washed=excluded.washed, updated_by=excluded.updated_by,
                   indexed=excluded.indexed""",
              (rel, kind_of(rel), d["name"][:200], _key(d["name"]), _key(rel.rsplit("/", 1)[-1]), title, desc,
               d["type"], rev, _sha(data), size, mtime_ns, ",".join(found), str(by or "")[:80], time.time()))
    if fts:
        c.execute("DELETE FROM knowledge_fts WHERE uid=?", (rel,))
        c.execute("INSERT INTO knowledge_fts (uid, name, title, description, body) VALUES (?,?,?,?,?)",
                  (rel, d["name"], title, desc, body))
    c.execute("DELETE FROM knowledge_links WHERE src=?", (rel,))
    for style, target in links(rel, d["body"]):
        c.execute("INSERT OR IGNORE INTO knowledge_links (src, style, target) VALUES (?,?,?)", (rel, style, target))


def _drop(c, rel, fts):
    c.execute("DELETE FROM knowledge_index WHERE uid=?", (rel,))
    c.execute("DELETE FROM knowledge_links WHERE src=?", (rel,))
    if fts:
        c.execute("DELETE FROM knowledge_fts WHERE uid=?", (rel,))


def _resolve_links(c):
    rows = c.execute("SELECT uid, name_key, stem_key FROM knowledge_index ORDER BY uid").fetchall()
    uids = {r["uid"] for r in rows}
    by_name, by_stem, by_path = {}, {}, {}
    for r in rows:
        by_name.setdefault(r["name_key"], r["uid"])
        by_stem.setdefault(r["stem_key"], r["uid"])
        by_path.setdefault(_key(r["uid"]), r["uid"])
    for ln in c.execute("SELECT src, style, target, target_uid FROM knowledge_links").fetchall():
        if ln["style"] == "md":
            uid = ln["target"] if ln["target"] in uids else None
        else:
            k = _key(ln["target"])
            uid = by_name.get(k) or by_stem.get(k) or by_path.get(k)
        if uid != ln["target_uid"]:
            c.execute("UPDATE knowledge_links SET target_uid=? WHERE src=? AND style=? AND target=?",
                      (uid, ln["src"], ln["style"], ln["target"]))


def scan_files():
    """``{relative path: (absolute path, size, mtime_ns)}`` of every document in the kind folders. Hidden files and
    folders, symlinks and the generated INDEX.md files are left out."""
    r = root()
    out = {}
    for _, folder in KINDS:
        base = os.path.join(r, folder)
        if not os.path.isdir(base) or os.path.islink(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames
                                 if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d)))
            for f in sorted(filenames):
                if f.startswith(".") or not f.lower().endswith(".md") or f == INDEX_NAME:
                    continue
                p = os.path.join(dirpath, f)
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                out[os.path.relpath(p, r).replace(os.sep, "/")] = (p, st.st_size, st.st_mtime_ns)
    return out


def sync(by="outside", force=False):
    """Bring the index in line with the files (the file watcher). Changed files get a revision (when the text differs
    from the newest copy) and are re-indexed; removed files leave the index; INDEX.md and the topic indexes are
    rewritten when anything changed. Returns ``{changed, removed, skipped, total}``; does nothing while switched off."""
    if not enabled():
        return None
    fts = _fts()
    with _locked():
        files = scan_files()
        known = {r["uid"]: r for r in store.query_all("SELECT uid, size, mtime_ns, sha256 FROM knowledge_index")}
        changed, skipped, touched = [], [], []
        for rel, (p, size, mtime_ns) in files.items():
            k = known.get(rel)
            if k and not force and k["size"] == size and k["mtime_ns"] == mtime_ns:
                continue
            try:
                data = _read(p)
            except OSError:
                continue
            if data is None:
                skipped.append({"path": rel, "reason": "larger than %d bytes" % MAX_BYTES})
                continue
            if k and k["sha256"] == _sha(data) and not force:
                touched.append((rel, size, mtime_ns))
                continue
            if _last_sha(rel) != _sha(data):
                found = wash.findings(_text(data))
                _add_revision(rel, data, by, washed=found)
            changed.append((rel, data, size, mtime_ns))
        removed = [u for u in known if u not in files]
        with store.tx() as c:
            for rel, size, mtime_ns in touched:
                c.execute("UPDATE knowledge_index SET size=?, mtime_ns=? WHERE uid=?", (size, mtime_ns, rel))
            for rel, data, size, mtime_ns in changed:
                _index_one(c, rel, data, size, mtime_ns, by, fts)
            for rel in removed:
                _drop(c, rel, fts)
            if changed or removed or force:
                _resolve_links(c)
        if changed or removed or force or not os.path.exists(os.path.join(root(), INDEX_NAME)):
            write_indexes()
        _last_sync[(store.db_path(), root())] = time.monotonic()
    return {"changed": len(changed), "removed": len(removed), "skipped": skipped, "total": len(files)}


def maybe_sync():
    """Scan at most every ``SYNC_EVERY_S`` seconds from the web app (the worker may be stopped when running from
    source); a broken folder never breaks a read."""
    key = (store.db_path(), root())
    if time.monotonic() - _last_sync.get(key, -1e9) < SYNC_EVERY_S:
        return
    try:
        if key not in _adopt_tried:      # the web app may see folders the worker does not (own mounts): adopt once
            _adopt_tried.add(key)
            adopt()
        sync()
    except Exception as e:      # pragma: no cover - a read never fails because of the watcher
        log.warning("knowledge scan failed: %s", e)


def rebuild(by="rebuild"):
    """Throw the index away and build it again from the files (the files are the source; nothing is lost)."""
    _need()
    fts = _fts()
    with _locked():
        with store.tx() as c:
            c.execute("DELETE FROM knowledge_index")
            c.execute("DELETE FROM knowledge_links")
            if fts:
                c.execute("DELETE FROM knowledge_fts")
    return sync(by=by, force=True)


# ---------------------------------------------------------------- INDEX.md and topic indexes

def _link(target):
    return "<%s>" % target if re.search(r"[\s()<>]", target) else target


def _one_line(s, limit):
    s = " ".join(str(s or "").split())
    s, _ = wash.redact(s, strict=False)
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def _entry(row, base=""):
    target = posixpath.relpath(row["uid"], base) if base else row["uid"]
    title = _one_line(row["title"] or row["name"], 90).replace("[", "(").replace("]", ")")
    desc = _one_line(row["description"], 160)
    day = time.strftime("%Y-%m-%d", time.gmtime(row["mtime_ns"] / 1e9))
    label = row["mtype"] or row["kind"]
    return "- [%s](%s)%s (%s, %s)" % (title, _link(target), " - " + desc if desc else "", label, day)


def render_index(rows):
    """The text of INDEX.md: newest first, never more than ``INDEX_MAX_LINES`` lines."""
    counts = {}
    for r in rows:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    head = [MARKER, "# Knowledge index", "",
            "%d document%s, newest first." % (len(rows), "" if len(rows) == 1 else "s")]
    topics = ["[%s](%s/%s) %d" % (KIND_TITLE[k], FOLDER[k], INDEX_NAME, counts[k]) for k, _ in KINDS if counts.get(k)]
    if topics:
        head.append("Topic indexes: " + " · ".join(topics))
    head.append("")
    room = INDEX_MAX_LINES - len(head)
    lines = [_entry(r) for r in rows]
    if len(lines) > room:
        lines = lines[:room - 1] + ["- … %d more in the topic indexes." % (len(rows) - room + 1)]
    return "\n".join(head + lines) + "\n"


def render_topic(kind, rows):
    folder = FOLDER[kind]
    head = [MARKER, "# %s" % KIND_TITLE[kind], "",
            "%d document%s, newest first. Back to the [index](../%s)." % (len(rows), "" if len(rows) == 1 else "s",
                                                                        INDEX_NAME), ""]
    room = TOPIC_MAX_LINES - len(head)
    lines = [_entry(r, folder) for r in rows]
    if len(lines) > room:
        lines = lines[:room - 1] + ["- … %d more (search finds every document)." % (len(rows) - room + 1)]
    return "\n".join(head + lines) + "\n"


def _put_if_changed(p, text):
    data = text.encode("utf-8")
    try:
        if _read(p, limit=len(data) + 1) == data:
            return False
    except OSError:
        pass
    _write_atomic(p, data)
    return True


def write_indexes():
    """Write INDEX.md and the topic indexes from the index table; a file is touched only when its text changes."""
    rows = store.query_all("SELECT uid, kind, name, title, description, mtype, mtime_ns FROM knowledge_index "
                           "ORDER BY mtime_ns DESC, uid")
    r = root()
    os.makedirs(r, exist_ok=True)
    written = int(_put_if_changed(os.path.join(r, INDEX_NAME), render_index(rows)))
    for kind, folder in KINDS:
        of_kind = [x for x in rows if x["kind"] == kind]
        p = os.path.join(r, folder, INDEX_NAME)
        if of_kind:
            written += int(_put_if_changed(p, render_topic(kind, of_kind)))
        elif os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    ours = f.readline().strip() == MARKER
                if ours:
                    os.remove(p)
            except OSError:
                pass
    return written


# ---------------------------------------------------------------- reading

def _row(r):
    return {"path": r["uid"], "kind": r["kind"], "name": r["name"], "title": r["title"],
            "description": r["description"], "type": r["mtype"], "rev": r["rev"], "size": r["size"],
            "updated": store.iso(r["mtime_ns"] / 1e9), "updated_by": r["updated_by"],
            "washed": [x for x in (r["washed"] or "").split(",") if x]}


def counts():
    rows = store.query_all("SELECT kind, COUNT(*) AS n FROM knowledge_index GROUP BY kind")
    have = {r["kind"]: r["n"] for r in rows}
    return {k: have.get(k, 0) for k, _ in KINDS}


def list_docs(kind=None, limit=100, offset=0):
    _need()
    _ensure()
    maybe_sync()
    if kind is not None and kind not in FOLDER:
        raise Invalid("Unknown kind; use one of %s." % ", ".join(FOLDER))
    limit = max(1, min(int(limit), LIST_MAX))
    where, args = ("WHERE kind=?", (kind,)) if kind else ("", ())
    total = store.query_one("SELECT COUNT(*) AS n FROM knowledge_index %s" % where, args)["n"]
    rows = store.query_all("SELECT * FROM knowledge_index %s ORDER BY mtime_ns DESC, uid LIMIT ? OFFSET ?" % where,
                           args + (limit, max(0, int(offset))))
    return {"docs": [_row(r) for r in rows], "total": total, "counts": counts(),
            "kinds": [{"kind": k, "folder": f} for k, f in KINDS]}


def search(q, kind=None, limit=20):
    """Full-text search (names, titles and descriptions weigh more than the text). Every word must match, as a
    prefix; accents and case do not matter. Returns documents with a short washed snippet."""
    _need()
    fts = _ensure()
    maybe_sync()
    words = re.findall(r"\w+", unicodedata.normalize("NFC", str(q or ""))[:200])[:12]
    if not words:
        return []
    if kind is not None and kind not in FOLDER:
        raise Invalid("Unknown kind; use one of %s." % ", ".join(FOLDER))
    limit = max(1, min(int(limit), 100))
    if fts:
        match = " ".join('"%s"*' % w.replace('"', "") for w in words)
        sql = ("SELECT i.*, snippet(knowledge_fts, 4, '**', '**', '…', 14) AS snip, "
               "bm25(knowledge_fts, 0.0, 6.0, 5.0, 2.0, 1.0) AS score "
               "FROM knowledge_fts JOIN knowledge_index i ON i.uid = knowledge_fts.uid "
               "WHERE knowledge_fts MATCH ? %s ORDER BY score, i.mtime_ns DESC LIMIT ?"
               % ("AND i.kind=?" if kind else ""))
        rows = store.query_all(sql, (match,) + ((kind,) if kind else ()) + (limit,))
    else:      # pragma: no cover - SQLite without FTS5
        like = "%%%s%%" % words[0]
        rows = store.query_all("SELECT i.*, '' AS snip FROM knowledge_index i WHERE (name LIKE ? OR title LIKE ? "
                               "OR description LIKE ?) %s ORDER BY mtime_ns DESC LIMIT ?" % ("AND kind=?" if kind else ""),
                               (like, like, like) + ((kind,) if kind else ()) + (limit,))
    out = []
    for r in rows:
        d = _row(r)
        d["snippet"] = _one_line(r["snip"], 300)
        out.append(d)
    return out


def get(rel):
    """One document: the text exactly as in the file (washed only if it holds a credential, then not editable),
    its index entry, outgoing links and backlinks."""
    _need()
    _ensure()
    rel = norm_rel(rel)
    p = abs_path(rel)
    if not os.path.isfile(p):
        raise NotFound("No document %s." % rel)
    data = _read(p)
    if data is None:
        raise Invalid("The document is larger than %d bytes." % MAX_BYTES)
    row = store.query_one("SELECT * FROM knowledge_index WHERE uid=?", (rel,))
    if row is None or row["sha256"] != _sha(data):
        sync()
        row = store.query_one("SELECT * FROM knowledge_index WHERE uid=?", (rel,))
    text = _utf8(data)
    found = wash.findings(text if text is not None else _text(data))
    content = text if text is not None and not found else wash.redact(_text(data), strict=False)[0]
    out = _row(row) if row else {"path": rel, "kind": kind_of(rel), "rev": current_rev(rel)}
    out.update(content=content, sha256=_sha(data), editable=text is not None and not found, washed=found,
               links=link_view(rel), backlinks=backlinks(rel))
    return out


def index_view(kind=None):
    """The generated INDEX.md (``kind`` None) or the topic index of one kind, as the files hold them. The text is
    washed like every other read; nothing outside the generated files can be named here."""
    _need()
    _ensure()
    maybe_sync()
    if kind is not None and kind not in FOLDER:
        raise Invalid("Unknown kind; use one of %s." % ", ".join(FOLDER))
    rel = "%s/%s" % (FOLDER[kind], INDEX_NAME) if kind else INDEX_NAME
    p = os.path.join(root(), *rel.split("/"))
    data = _read(p) if os.path.isfile(p) and not os.path.islink(p) else None
    if data is None:
        write_indexes()
        data = _read(p) if os.path.isfile(p) and not os.path.islink(p) else b""
    return {"path": rel, "kind": kind, "content": wash.redact(_text(data or b""), strict=False)[0]}


def link_view(rel):
    rows = store.query_all("SELECT l.style, l.target, l.target_uid, i.title FROM knowledge_links l "
                           "LEFT JOIN knowledge_index i ON i.uid = l.target_uid WHERE l.src=? ORDER BY l.target", (rel,))
    return [{"style": r["style"], "target": r["target"], "path": r["target_uid"], "title": r["title"] or "",
             "found": r["target_uid"] is not None} for r in rows]


def backlinks(rel):
    rows = store.query_all("SELECT DISTINCT l.src, i.title, i.kind FROM knowledge_links l "
                           "JOIN knowledge_index i ON i.uid = l.src WHERE l.target_uid=? AND l.src<>? ORDER BY l.src",
                           (rel, rel))
    return [{"path": r["src"], "title": r["title"], "kind": r["kind"]} for r in rows]


# ---------------------------------------------------------------- writing

def compose(name, description="", body="", mtype=""):
    """A new document in the memory format (used when the caller gives the parts instead of the whole text)."""
    def q(v):
        v = " ".join(str(v or "").split())
        return '"%s"' % v.replace("\\", "\\\\").replace('"', '\\"') if re.search(r"[:#\"'\[\]{}&*!|>%@`]|^\s|^-", v) else v
    lines = ["---", "name: %s" % q(name), "description: %s" % q(description)]
    if mtype:
        lines += ["metadata:", "  type: %s" % q(mtype)]
    lines += ["---", ""]
    return "\n".join(lines) + str(body or "").replace("\r\n", "\n")


def _audit(by, action, target, detail=""):
    try:
        actor = re.sub(r"[^A-Za-z0-9_.:@/-]", "-", "user:%s" % (by or "system"))[:64]
        audit.append(actor, action, target, detail)
    except Exception:       # the audit is a record; a saved document never fails because of it
        pass


def _store(rel, data, by, base_rev=None):
    """Write one checked document under the lock: revision first (append-only), then the file, then the index."""
    p = abs_path(rel)
    cur = None
    if os.path.isfile(p):
        cur = _read(p)
        if cur is None:
            raise Invalid("The existing document is larger than %d bytes; edit it outside the app." % MAX_BYTES)
        if _last_sha(rel) != _sha(cur):            # changed outside and not yet seen: keep that text as a revision
            _add_revision(rel, cur, "outside", washed=wash.findings(_text(cur)))
    rev = current_rev(rel)
    if base_rev is not None and int(base_rev) != (rev if cur is not None else 0):
        raise Conflict("The document changed meanwhile (now revision %d). Reload it and apply your change again." % rev)
    if cur == data:
        return rev, False
    rev = _add_revision(rel, data, by)
    _write_atomic(p, data)
    st = os.stat(p)
    with store.tx() as c:
        _index_one(c, rel, data, st.st_size, st.st_mtime_ns, by, _fts())
        _resolve_links(c)
    write_indexes()
    return rev, True


def save(path=None, content=None, by="", base_rev=None, kind=None, name=None, description="", body="", mtype=""):
    """Create or change a document. Either ``path`` + ``content`` (the whole text, stored byte for byte as UTF-8),
    or ``kind`` + ``name`` (+ description, body, type) for a new document in the memory format. ``base_rev`` is the
    revision the caller edited (0 = must not exist yet); a different current revision is a Conflict. A credential in
    the text refuses the save (``Refused``). Returns the document as ``get`` does, plus ``changed``."""
    _need()
    _ensure()
    if path is None:
        if kind not in FOLDER:
            raise Invalid("Give a path, or a kind (%s) and a name." % ", ".join(FOLDER))
        path = "%s/%s" % (FOLDER[kind], file_name(name))
        if content is None:
            content = compose(name, description, body, mtype or kind)
    rel = norm_rel(path)
    if not isinstance(content, str):
        raise Invalid("The text of the document is missing.")
    data = content.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise Invalid("A document holds at most %d bytes." % MAX_BYTES)
    found = wash.findings(content)
    if found:
        raise Refused(found)
    with _locked():
        rev, changed = _store(rel, data, by, base_rev)
    if changed:
        _audit(by, "knowledge.save", rel, {"rev": rev, "size": len(data)})
    out = get(rel)
    out["changed"] = changed
    return out


def delete(rel, by="", base_rev=None):
    """Remove a document. Its revisions stay; ``restore`` brings it back."""
    _need()
    _ensure()
    rel = norm_rel(rel)
    with _locked():
        p = abs_path(rel)
        if not os.path.isfile(p):
            raise NotFound("No document %s." % rel)
        cur = _read(p) or b""
        if _last_sha(rel) != _sha(cur):
            _add_revision(rel, cur, "outside", washed=wash.findings(_text(cur)))
        if base_rev is not None and int(base_rev) != current_rev(rel):
            raise Conflict("The document changed meanwhile (now revision %d)." % current_rev(rel))
        rev = _add_revision(rel, b"", by, deleted=True)
        os.remove(p)
        with store.tx() as c:
            _drop(c, rel, _fts())
            _resolve_links(c)
        write_indexes()
    _audit(by, "knowledge.delete", rel, {"rev": rev})
    return {"path": rel, "rev": rev, "deleted": True}


def restore(rel, rev, by="", base_rev=None):
    """Bring back the text of an earlier revision as a NEW revision (history is never rewritten)."""
    _need()
    rel = norm_rel(rel)
    data = revision_bytes(rel, rev)
    text = _utf8(data)
    if text is None:
        raise Invalid("Revision %s is not UTF-8 text." % rev)
    out = save(rel, text, by=by, base_rev=base_rev)
    _audit(by, "knowledge.restore", rel, {"from_rev": int(rev), "rev": out.get("rev")})
    return out


def revision_view(rel, rev):
    _need()
    data = revision_bytes(rel, rev)
    text = _utf8(data)
    found = wash.findings(text if text is not None else _text(data))
    return {"path": norm_rel(rel), "rev": int(rev), "sha256": _sha(data), "washed": found,
            "content": text if text is not None and not found else wash.redact(_text(data), strict=False)[0]}


# ---------------------------------------------------------------- adoption of the old knowledge places, import, export

def _report():
    return {"added": [], "same": [], "conflict": [], "skipped": [], "overwritten": []}


def _take(rel, data, by, report, overwrite=False, mtime_ns=None, origin=""):
    """Copy one checked document in (under the lock). Never overwrites unless ``overwrite`` (then as a new revision)."""
    where = origin or rel
    if data is None:
        report["skipped"].append({"path": where, "reason": "larger than %d bytes" % MAX_BYTES})
        return
    text = _utf8(data)
    if text is None:
        report["skipped"].append({"path": where, "reason": "not UTF-8 text"})
        return
    found = wash.findings(text)
    if found:
        report["skipped"].append({"path": where, "reason": "looks like a credential (%s)" % ", ".join(found)})
        return
    p = abs_path(rel)
    if os.path.isfile(p):
        cur = _read(p)
        if cur == data:
            report["same"].append(rel)
            return
        if not overwrite:
            report["conflict"].append(rel)
            return
        _store(rel, data, by)
        report["overwritten"].append(rel)
        return
    _add_revision(rel, data, by)
    _write_atomic(p, data, mtime_ns)
    report["added"].append(rel)


def _walk_md(base):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d)))
        for f in sorted(filenames):
            p = os.path.join(dirpath, f)
            if f.startswith(".") or not f.lower().endswith(".md") or os.path.islink(p):
                continue
            yield p, os.path.relpath(p, base).replace(os.sep, "/")


def adoption_sources():
    """Where the knowledge lived before this store: ``[(source key, source file, target path)]``.

    * ``<vault>/<slug>/knowledge.md`` (the per-project knowledge file the agents keep) -> ``projects/<slug>.md``;
    * ``AIWERKSTATT_KNOWLEDGE_DIR`` (master documents for the context pack) -> ``projects/<same path>``;
    * ``AIWERKSTATT_MEMORY_DIR`` (memory files and topic indexes) -> ``memory/<same path>``;
    * ``<data>/knowledge`` (night reports written before the store had its own volume) -> the same path.
    """
    out = []
    vault = os.environ.get("AIWERKSTATT_VAULT_DIR", "/vault")
    if os.path.isdir(vault):
        for slug in sorted(os.listdir(vault)):
            f = os.path.join(vault, slug, "knowledge.md")
            if not slug.startswith(".") and os.path.isfile(f) and not os.path.islink(f):
                out.append(("vault", f, "projects/%s.md" % slug))
    kd = os.environ.get("AIWERKSTATT_KNOWLEDGE_DIR", "").strip()
    if kd and os.path.isdir(kd) and not _inside(kd, root()):
        out += [("knowledge_dir", p, "projects/" + rel) for p, rel in _walk_md(kd)]
    md = os.environ.get("AIWERKSTATT_MEMORY_DIR", "").strip()
    if md and os.path.isdir(md) and not _inside(md, root()):
        out += [("memory_dir", p, "memory/" + rel) for p, rel in _walk_md(md)]
    legacy = os.path.join(os.path.dirname(store.data_dir()), "knowledge")
    if os.path.isdir(legacy) and os.path.realpath(legacy) != os.path.realpath(root()):
        out += [("legacy", p, rel) for p, rel in _walk_md(legacy) if rel.split("/", 1)[0] in KIND_OF]
    return out


def _kv_get(k):
    r = store.query_one("SELECT v FROM firm_kv WHERE k=?", (k,))
    try:
        return json.loads(r["v"]) if r else {}
    except ValueError:
        return {}


def adopt(by="system", force=False):
    """Copy the old knowledge places in, byte for byte, once per source (``force`` = again; still never overwrites:
    an existing different file is reported as a conflict). Running it twice changes nothing."""
    _need()
    _ensure()
    done = _kv_get(_ADOPT_KEY)
    report = _report()
    todo = {}
    for key, src, rel in adoption_sources():
        if force or key not in done:
            todo.setdefault(key, []).append((src, rel))
    if not todo:
        return report
    with _locked():
        for key, items in todo.items():
            for src, rel in items:
                try:
                    rel = norm_rel(rel)
                except Invalid as e:
                    report["skipped"].append({"path": src, "reason": str(e)})
                    continue
                try:
                    st = os.stat(src)
                    data = _read(src)
                except OSError as e:
                    report["skipped"].append({"path": src, "reason": e.strerror or "unreadable"})
                    continue
                _take(rel, data, "import:%s" % key, report, mtime_ns=st.st_mtime_ns, origin=src)
            done[key] = store.iso()
        with store.tx() as c:
            c.execute("INSERT INTO firm_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                      (_ADOPT_KEY, json.dumps(done, sort_keys=True)))
    sync(by="import")
    if report["added"]:
        _audit(by, "knowledge.adopt", "", {k: len(v) for k, v in report.items()})
    return report


def export_zip(with_history=False):
    """A zip of the folder: every document and the generated indexes (and ``.history`` on request), byte for byte."""
    _need()
    sync()
    r = root()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        names = sorted(scan_files())
        names += [n for n in [INDEX_NAME] + ["%s/%s" % (f, INDEX_NAME) for _, f in KINDS]
                  if os.path.isfile(os.path.join(r, *n.split("/")))]
        if with_history:
            hist = os.path.join(r, HISTORY)
            for dirpath, _, filenames in os.walk(hist):
                for f in sorted(filenames):
                    if f.startswith("."):
                        continue
                    names.append(os.path.relpath(os.path.join(dirpath, f), r).replace(os.sep, "/"))
        for n in names:
            p = os.path.join(r, *n.split("/"))
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            with open(p, "rb") as f:
                data = f.read()
            t = time.gmtime(max(os.stat(p).st_mtime, 315532800))
            zi = zipfile.ZipInfo(n, date_time=t[:6])
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            z.writestr(zi, data)
    return buf.getvalue()


def import_zip(blob, by="", overwrite=False):
    """Bring documents in from a zip. Everything is checked before anything is written: paths (no ``../``, no
    absolute paths, no links), size, UTF-8, washing. Existing equal files are left alone, existing different files
    are conflicts unless ``overwrite`` (then a new revision, history kept). The generated indexes and ``.history``
    in the archive are ignored. Importing the same archive twice changes nothing."""
    _need()
    _ensure()
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        raise Invalid("Send a zip file.")
    if len(blob) > ZIP_MAX_BYTES:
        raise Invalid("The archive is larger than %d bytes." % ZIP_MAX_BYTES)
    try:
        z = zipfile.ZipFile(io.BytesIO(bytes(blob)))
        infos = z.infolist()
    except (zipfile.BadZipFile, ValueError):
        raise Invalid("That is not a zip file.")
    if len(infos) > ZIP_MAX_ENTRIES:
        raise Invalid("The archive holds more than %d entries." % ZIP_MAX_ENTRIES)
    report = _report()
    report["ignored"] = 0
    items, total = [], 0
    for zi in infos:
        if zi.is_dir():
            continue
        name = zi.filename
        base = name.rsplit("/", 1)[-1]
        if name.startswith(HISTORY + "/") or base == INDEX_NAME:
            report["ignored"] += 1
            continue
        if stat.S_ISLNK(zi.external_attr >> 16):
            report["skipped"].append({"path": name, "reason": "a link, not a file"})
            continue
        try:
            rel = norm_rel(name)
        except Invalid as e:
            report["skipped"].append({"path": name, "reason": str(e)})
            continue
        if zi.file_size > MAX_BYTES:
            report["skipped"].append({"path": rel, "reason": "larger than %d bytes" % MAX_BYTES})
            continue
        total += zi.file_size
        if total > ZIP_MAX_UNPACKED:
            raise Invalid("The archive unpacks to more than %d bytes." % ZIP_MAX_UNPACKED)
        try:
            with z.open(zi) as f:
                data = f.read(MAX_BYTES + 1)     # the size in the header can lie: read at most one byte more
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as e:
            raise Invalid("The archive is damaged (%s)." % type(e).__name__)
        mtime = None
        try:
            mtime = int(time.mktime(zi.date_time + (0, 0, -1)) * 1e9)
        except (OverflowError, ValueError):
            pass
        items.append((rel, data if len(data) <= MAX_BYTES else None, mtime))
    with _locked():
        for rel, data, mtime in items:
            _take(rel, data, by or "import", report, overwrite=overwrite, mtime_ns=mtime)
    sync(by="import")
    if report["added"] or report["overwritten"]:
        _audit(by, "knowledge.import", "", {k: len(v) if isinstance(v, list) else v for k, v in report.items()})
    return report


# ---------------------------------------------------------------- worker job and summary

def job():
    """The worker's file watcher: adopt the old places once, then bring the index in line with the files."""
    a = adopt()
    s = sync() or {}
    parts = []
    if a["added"]:
        parts.append("adopted %d" % len(a["added"]))
    if s.get("changed") or s.get("removed"):
        parts.append("re-indexed %d, removed %d" % (s.get("changed", 0), s.get("removed", 0)))
    return ", ".join(parts) or "%d documents, nothing changed" % s.get("total", 0)


def summary():
    """For the overview: the folder state without reading any document."""
    _need()
    _ensure()
    maybe_sync()
    return {"counts": counts(), "total": sum(counts().values()), "fts": _fts(),
            "adopted": sorted(_kv_get(_ADOPT_KEY)), "index_lines": INDEX_MAX_LINES}
