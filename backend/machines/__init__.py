"""Your own machines: pairing, access levels per project, audit, run tokens, revocation (docs/remote-machines.md).

The web app keeps one record per machine (table ``machines``), the private key of each machine encrypted in the secrets
table (``machine-key:<id>``, ``secret_box``), the grants (``machine_grants``: which project may do what, at most the
ceiling installed on the machine), the machine a task works on (``thread_machines``), short-lived run tokens
(``machine_run_tokens``, SHA-256 digests only) and an append-only audit log (``machine_audit``, a hash chain; triggers
refuse UPDATE and DELETE). The operations themselves run over SSH in ``machines.gateway``.

Nothing here depends on the company switch: machines work in every installation.
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import posixpath
import re
import secrets
import time

import db
import store

LEVELS = ("read", "folders", "full")
KINDS = ("desktop", "laptop", "server", "nas")
SYSTEMS = ("linux", "macos", "windows")
STATES = ("pairing", "ready", "unreachable", "revoked")
PAIR_TTL = 30 * 60
RUN_TOKEN_TTL = 24 * 3600
ALL_PROJECTS = "*"
NAME_MAX = 60
FOLDER_MAX = 300
FOLDERS_MAX = 10
SECRET_PREFIX = "machine-key:"
PAIRING_BEARER = "aiw-pairing"   # the constant bearer word of the setup file's report; the code itself is in the body

_ID = re.compile(r"^m[a-z0-9]{10}$")
_CODE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
_HOST_KEY = re.compile(r"^(ssh-ed25519|ecdsa-sha2-nistp256|ecdsa-sha2-nistp384|ecdsa-sha2-nistp521|ssh-rsa) "
                       r"([A-Za-z0-9+/]+={0,3})(?: .*)?$")
_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,252})$")
_USER = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._@ -]{0,63}$")
_ACTOR = re.compile(r"[^A-Za-z0-9_.:@/-]")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS machines (
  id TEXT PRIMARY KEY, name TEXT, kind TEXT, system TEXT, state TEXT, ceiling TEXT, roots TEXT,
  address TEXT, port INTEGER, user TEXT, host_keys TEXT, public_key TEXT, origin TEXT,
  pair_code_sha TEXT, pair_expires REAL, created_by TEXT, created_at TEXT, paired_at TEXT,
  last_seen TEXT, last_error TEXT, revoked_at TEXT, revoked_by TEXT, remote_removed TEXT, info TEXT
);
CREATE TABLE IF NOT EXISTS machine_grants (
  machine_id TEXT, project_id TEXT, level TEXT, folders TEXT, created_by TEXT, created_at TEXT,
  PRIMARY KEY (machine_id, project_id)
);
CREATE TABLE IF NOT EXISTS thread_machines (
  thread_id INTEGER PRIMARY KEY, machine_id TEXT, folder TEXT, set_by TEXT, at TEXT
);
CREATE TABLE IF NOT EXISTS machine_run_tokens (
  token_sha TEXT PRIMARY KEY, thread_id INTEGER, machine_id TEXT, project_id TEXT, expires REAL
);
CREATE TABLE IF NOT EXISTS machine_audit (
  id INTEGER PRIMARY KEY, ts TEXT, machine_id TEXT, actor TEXT, op TEXT, target TEXT, result TEXT,
  detail TEXT, ms INTEGER, prev_hash TEXT, hash TEXT
);
CREATE INDEX IF NOT EXISTS idx_machine_audit_machine ON machine_audit(machine_id);
CREATE TRIGGER IF NOT EXISTS machine_audit_no_update BEFORE UPDATE ON machine_audit
  BEGIN SELECT RAISE(ABORT, 'the machine audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS machine_audit_no_delete BEFORE DELETE ON machine_audit
  BEGIN SELECT RAISE(ABORT, 'the machine audit log is append-only'); END;
"""
_ready = set()


class Error(Exception):
    status = 400


class Invalid(Error):
    status = 400


class NotFound(Error):
    status = 404


class Refused(Error):
    status = 403


class Conflict(Error):
    status = 409


class Unreachable(Error):
    status = 503


def ensure_schema():
    key = id(db.conn())
    if key in _ready:
        return
    with db._lock:
        db.conn().executescript(_SCHEMA)
        db.conn().commit()
    _ready.add(key)


def now():
    return store.now()


def rank(level):
    return LEVELS.index(level) + 1 if level in LEVELS else 0


def lower(a, b):
    """The lower of two levels."""
    return a if rank(a) <= rank(b) else b


# ---------------------------------------------------------------- paths

def norm_path(path, system="linux"):
    """A clean absolute path for comparisons: forward slashes, no '.', no trailing slash; Windows drive letters upper
    case. '~' and '~/x' stay as they are (the gate expands them). Raises Invalid for '..', empty or relative paths."""
    p = str(path or "").strip()
    if not p or "\n" in p or "\x00" in p or len(p) > FOLDER_MAX:
        raise Invalid("A folder must be a path of at most %d characters." % FOLDER_MAX)
    if system == "windows":
        p = p.replace("\\", "/")
    parts = p.split("/")
    if ".." in parts:
        raise Invalid("A path must not contain '..'.")
    if p == "~" or p.startswith("~/"):
        head, rest = "~", p[1:]
    elif system == "windows" and re.match(r"^[A-Za-z]:(/|$)", p):
        head, rest = p[0].upper() + ":", p[2:]
    elif p.startswith("/"):
        head, rest = "", p
    else:
        raise Invalid("Paths must be absolute (start with / or ~/%s)." % (", or a drive letter" if system == "windows"
                                                                         else ""))
    rest = posixpath.normpath("/" + rest.lstrip("/")) if rest.strip("/") else "/"
    out = (head + rest) if head else rest
    if head and out.endswith("/") and len(out) > len(head) + 1:
        out = out.rstrip("/")
    return out


def _cmp(p, system):
    return p.lower() if system in ("windows", "macos") else p


def under(path, folder, system="linux"):
    """True when ``path`` is ``folder`` or inside it (both normalised)."""
    a, b = _cmp(path, system), _cmp(folder, system)
    return a == b or a.startswith(b.rstrip("/") + "/")


def clean_folders(folders, system="linux", required=True):
    if isinstance(folders, str):
        folders = [f for f in folders.splitlines()]
    if not isinstance(folders, list):
        raise Invalid("Folders must be a list.")
    out = []
    for f in folders:
        f = str(f or "").strip()
        if not f:
            continue
        n = norm_path(f, system)
        if n not in out:
            out.append(n)
    if len(out) > FOLDERS_MAX:
        raise Invalid("At most %d folders." % FOLDERS_MAX)
    if required and not out:
        raise Invalid("Name at least one folder.")
    return out


def folder_problem(folder, system="linux"):
    """Why a folder cannot be a working folder on 'read' or 'folders' (same rule as the setup file and the gate), or ''.
    Only the parts AIWerkstatt can know without the machine: the gate checks the resolved path again."""
    f = folder.rstrip("/") or "/"
    if f in ("/", "~") or re.match(r"^[A-Za-z]:/?$", f):
        return "the whole disk or the home folder itself"
    parts = [p for p in f.split("/") if p]
    if any(p.startswith(".") for p in parts):
        return "a hidden folder"
    low = f.lower()
    for bad in ("~/library", "/etc", "/usr", "/bin", "/sbin", "/var", "/system", "/boot", "/dev", "/proc", "/sys",
                "c:/windows", "c:/program files"):
        if low == bad or low.startswith(bad + "/"):
            return "a system folder"
    if system == "windows" and re.match(r"^[a-z]:/users/[^/]+/appdata(/|$)", low):
        return "a system folder"
    if re.match(r"^(/home|/users|[a-z]:/users)(/[^/]+)?$", low) or low in ("/root", "/var/services/homes"):
        return "the home folder itself or the folder of all homes"
    return ""


def expand_home(m, folder):
    """'~/x' with the home folder the machine reported (unchanged before pairing)."""
    home = ((m.get("info") or {}).get("home") or "").rstrip("/\\")
    if not home or not (folder == "~" or folder.startswith("~/")):
        return folder
    try:
        return norm_path(home + folder[1:], m.get("system") or "linux")
    except Invalid:
        return folder


def check_folders(level, folders, system):
    if level == "full":
        return
    for f in folders:
        why = folder_problem(f, system)
        if why:
            raise Invalid("Folder %s is not allowed on this level (%s). Pick a project folder, or give full access."
                          % (f, why))


# ---------------------------------------------------------------- keys

def new_key_pair(mid):
    """(private key in OpenSSH PEM, public key line) of a fresh ed25519 key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                          serialization.NoEncryption()).decode("ascii")
    pub = k.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                      serialization.PublicFormat.OpenSSH).decode("ascii")
    return pem, "%s aiwerkstatt-%s" % (pub, mid)


def private_key(mid):
    return store.get_secret(SECRET_PREFIX + mid)


def fingerprint(key_line):
    """``SHA256:...`` of a public key line (what ``ssh-keygen -lf`` prints)."""
    m = _HOST_KEY.match(str(key_line or "").strip())
    if not m:
        return ""
    digest = hashlib.sha256(base64.b64decode(m.group(2))).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def clean_host_keys(keys):
    out = []
    for k in keys or []:
        m = _HOST_KEY.match(str(k or "").strip())
        if not m:
            continue
        try:
            base64.b64decode(m.group(2), validate=True)
        except Exception:   # noqa: BLE001 - not base64: skip
            continue
        line = "%s %s" % (m.group(1), m.group(2))
        if line not in out:
            out.append(line)
    return out[:8]


def known_hosts(m):
    """Lines of a known_hosts file that pin the machine's host keys under its own alias."""
    return "".join("aiw-%s %s\n" % (m["id"], k) for k in m.get("host_keys") or [])


# ---------------------------------------------------------------- records

def _row(r, with_secret_state=True):
    if not r:
        return None
    d = dict(r)
    for k, default in (("roots", []), ("host_keys", []), ("info", {})):
        try:
            d[k] = json.loads(d.get(k) or "null") or default
        except ValueError:
            d[k] = default
    d.pop("pair_code_sha", None)
    d["pairing_open"] = bool(d.get("state") == "pairing" and (d.get("pair_expires") or 0) > time.time())
    d["fingerprints"] = [fingerprint(k) for k in d["host_keys"]]
    if with_secret_state:
        d["has_key"] = bool(db.query_one("SELECT 1 FROM secrets WHERE key=?", (SECRET_PREFIX + d["id"],)))
    return d


def get(mid):
    ensure_schema()
    if not isinstance(mid, str) or not _ID.match(mid):
        return None
    return _row(db.query_one("SELECT * FROM machines WHERE id=?", (mid,)))


def must(mid):
    m = get(mid)
    if not m:
        raise NotFound("No such machine.")
    return m


def list_machines(include_revoked=True):
    ensure_schema()
    rows = db.query_all("SELECT * FROM machines ORDER BY created_at, id")
    out = [_row(r) for r in rows]
    if not include_revoked:
        out = [m for m in out if m["state"] != "revoked"]
    for m in out:
        m["grants"] = grants(m["id"])
    return out


def public(m):
    """What the page shows: never the code digest, never a key; the public key line is not secret."""
    keep = ("id", "name", "kind", "system", "state", "ceiling", "roots", "address", "port", "user", "fingerprints",
            "public_key", "origin", "created_by", "created_at", "paired_at", "last_seen", "last_error", "revoked_at",
            "revoked_by", "remote_removed", "info", "pairing_open", "pair_expires", "has_key", "grants")
    return {k: m.get(k) for k in keep if k in m}


def _code_sha(code):
    return hashlib.sha256(("aiw-pair:" + code).encode("ascii")).hexdigest()


def _clean_name(name):
    name = " ".join(str(name or "").split())
    if not name or len(name) > NAME_MAX:
        raise Invalid("Give the machine a name of at most %d characters." % NAME_MAX)
    return name


def clean_origin(origin):
    o = str(origin or "").strip().rstrip("/")
    if not re.match(r"^https?://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(:\d{1,5})?$", o):
        raise Invalid("The address of this AIWerkstatt must look like http://192.168.1.10:8095.")
    return o


def create(name, kind, system, level, folders, by, origin, projects=None):
    """A new machine waiting for its setup file. Returns (machine, pairing code); the code is shown once."""
    ensure_schema()
    name = _clean_name(name)
    if kind not in KINDS:
        raise Invalid("Kind must be one of: %s." % ", ".join(KINDS))
    if system not in SYSTEMS:
        raise Invalid("System must be one of: %s." % ", ".join(SYSTEMS))
    if level not in LEVELS:
        raise Invalid("Access level must be one of: %s." % ", ".join(LEVELS))
    folders = clean_folders(folders, system, required=level != "full")
    check_folders(level, folders, system)
    origin = clean_origin(origin)
    if db.query_one("SELECT 1 FROM machines WHERE lower(name)=lower(?) AND state != 'revoked'", (name,)):
        raise Conflict("A machine with this name exists already.")
    mid = "m" + "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(10))
    pem, pub = new_key_pair(mid)
    store.set_secret(SECRET_PREFIX + mid, pem)          # encrypted at rest (secret_box); never shown, never in a run
    code = secrets.token_urlsafe(24)
    db.execute("INSERT INTO machines (id, name, kind, system, state, ceiling, roots, port, public_key, origin, "
               "pair_code_sha, pair_expires, created_by, created_at, host_keys, info) "
               "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (mid, name, kind, system, "pairing", level, json.dumps(folders), 22, pub, origin, _code_sha(code),
                time.time() + PAIR_TTL, by, now(), "[]", "{}"))
    plist = projects if projects else [ALL_PROJECTS]
    for p in plist:
        _put_grant(mid, p, level, folders, by)
    audit(mid, "user:%s" % by, "create", name, "ok", {"level": level, "folders": folders, "projects": plist})
    return get(mid), code


def new_pairing(mid, by):
    """A fresh pairing code (for a machine not paired yet, or to pair again with another level or folders)."""
    m = must(mid)
    if m["state"] == "revoked":
        raise Conflict("Access to this machine was removed. Add it again.")
    code = secrets.token_urlsafe(24)
    db.execute("UPDATE machines SET pair_code_sha=?, pair_expires=? WHERE id=?",
               (_code_sha(code), time.time() + PAIR_TTL, mid))
    audit(mid, "user:%s" % by, "pairing-code", m["name"], "ok", {})
    return code


def change_pairing(mid, level, folders, by):
    """Change level and folders that the next setup file run installs; returns a fresh code."""
    m = must(mid)
    if level not in LEVELS:
        raise Invalid("Access level must be one of: %s." % ", ".join(LEVELS))
    folders = clean_folders(folders, m["system"], required=level != "full")
    check_folders(level, folders, m["system"])
    code = secrets.token_urlsafe(24)
    db.execute("UPDATE machines SET pair_code_sha=?, pair_expires=?, info=? WHERE id=?",
               (_code_sha(code), time.time() + PAIR_TTL,
                json.dumps(dict(m.get("info") or {}, next_level=level, next_roots=folders)), mid))
    audit(mid, "user:%s" % by, "pairing-code", m["name"], "ok", {"level": level, "folders": folders})
    return code


def pairing_by_code(code):
    """The machine a still valid pairing code belongs to, or None."""
    ensure_schema()
    if not isinstance(code, str) or not _CODE.match(code):
        return None
    sha = _code_sha(code)
    for r in db.query_all("SELECT id, pair_code_sha, pair_expires, state FROM machines WHERE pair_code_sha IS NOT NULL"):
        if hmac.compare_digest(r["pair_code_sha"] or "", sha):
            if (r["pair_expires"] or 0) < time.time() or r["state"] == "revoked":
                return None
            return get(r["id"])
    return None


def install_values(m):
    """Level and folders the setup file installs (a pending change wins over the current ceiling)."""
    info = m.get("info") or {}
    return info.get("next_level") or m["ceiling"], info.get("next_roots") or m["roots"]


def _candidates(remote_addr, addresses, hostname):
    out = []

    def add(a):
        a = str(a or "").strip()
        if not a or a in out or len(out) >= 8:
            return
        try:
            ip = ipaddress.ip_address(a.split("%")[0])
            if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
                return
            if ip.is_loopback and not (remote_addr and ipaddress.ip_address(remote_addr).is_loopback):
                return
        except ValueError:
            if not _HOST.match(a):
                return
        out.append(a)
    add(remote_addr)
    for a in addresses or []:
        add(a)
    if hostname and _HOST.match(str(hostname)):
        add(hostname)
        if "." not in hostname:
            add(hostname + ".local")
    return out


def complete_pairing(code, report, remote_addr="", probe=None):
    """The setup file reported back. Stores user, host keys and addresses, then tries the addresses (``probe`` =
    function(machine) -> True when the gate answered; None = later in the background). Returns the machine."""
    m = pairing_by_code(code)
    if not m:
        raise NotFound("This pairing code is unknown or expired. Create a new one on the Machines page.")
    if not isinstance(report, dict):
        raise Invalid("The report must be a JSON object.")
    if report.get("id") != m["id"]:
        raise Invalid("The report belongs to another machine.")
    keys = clean_host_keys(report.get("host_keys"))
    if not keys:
        raise Invalid("The report has no SSH host key. Is the SSH server installed?")
    user = str(report.get("user") or "").strip()
    if not _USER.match(user):
        raise Invalid("The report has no valid user name.")
    level = report.get("level")
    want_level, _ = install_values(m)
    if level not in LEVELS:
        raise Invalid("The report names no access level.")
    roots = clean_folders(report.get("roots") or [], m["system"], required=level != "full")
    try:
        port = int(report.get("port") or 22)
    except (TypeError, ValueError):
        port = 22
    if not 1 <= port <= 65535:
        port = 22
    hostname = str(report.get("hostname") or "")[:120]
    addrs = _candidates(remote_addr, report.get("addresses") if isinstance(report.get("addresses"), list) else [],
                        hostname)
    info = {"hostname": hostname, "os": str(report.get("os") or "")[:120], "home": str(report.get("home") or "")[:300],
            "addresses": addrs, "gate": report.get("gate"), "asked_level": want_level}
    db.execute("UPDATE machines SET state='unreachable', ceiling=?, roots=?, user=?, host_keys=?, port=?, "
               "address=?, pair_code_sha=NULL, pair_expires=NULL, paired_at=?, info=?, last_error=? WHERE id=?",
               (level, json.dumps(roots), user, json.dumps(keys), port, addrs[0] if addrs else "", now(),
                json.dumps(info), "not checked yet", m["id"]))
    # the grants can never be more than the machine allows: lower them now so the page shows the truth, and '~' becomes
    # the reported home folder
    mm = get(m["id"])
    for g in grants(m["id"]):
        lv = lower(g["level"], level)
        fs = [expand_home(mm, f) for f in g["folders"]]
        if lv != "full":
            fs = [f for f in fs if any(under(f, r, m["system"]) for r in roots)] or list(roots)
        if lv != g["level"] or fs != g["folders"]:
            _put_grant(m["id"], g["project_id"], lv, fs, "pairing")
    audit(m["id"], "machine:%s" % m["id"], "paired", m["name"], "ok",
          {"user": user, "level": level, "roots": roots, "host_keys": [fingerprint(k) for k in keys],
           "from": remote_addr})
    if probe is not None:
        find_address(m["id"], probe)
    return get(m["id"])


def decode_reply(text):
    """The reply block the setup file prints when it cannot reach AIWerkstatt: ``AIW-PAIR-REPLY:<base64 json>``."""
    s = "".join(str(text or "").split())
    i = s.find("AIW-PAIR-REPLY:")
    if i < 0:
        raise Invalid("Paste the whole line that starts with AIW-PAIR-REPLY:.")
    try:
        d = json.loads(base64.b64decode(s[i + len("AIW-PAIR-REPLY:"):] + "==").decode("utf-8"))
    except Exception:   # noqa: BLE001
        raise Invalid("The reply could not be read. Paste it again, without changes.")
    if not isinstance(d, dict) or not isinstance(d.get("code"), str):
        raise Invalid("The reply has no pairing code.")
    return d


def complete_from_reply(mid, text, probe=None):
    d = decode_reply(text)
    m = pairing_by_code(d["code"])
    if not m or m["id"] != mid:
        raise NotFound("This reply belongs to another machine or its pairing code expired.")
    return complete_pairing(d["code"], d, "", probe=probe)


def find_address(mid, probe):
    """Try the known addresses (the current one first). The first that answers wins; the machine is 'ready' then."""
    m = must(mid)
    tried = []
    for a in [m.get("address")] + list((m.get("info") or {}).get("addresses") or []):
        if not a or a in tried:
            continue
        tried.append(a)
        mm = dict(m, address=a)
        try:
            if probe(mm):
                db.execute("UPDATE machines SET address=?, state='ready', last_seen=?, last_error=NULL WHERE id=?",
                           (a, now(), mid))
                return a
        except Exception:   # noqa: BLE001 - the next address
            continue
    db.execute("UPDATE machines SET state='unreachable', last_error=? WHERE id=?",
               ("none of the addresses answered: %s" % ", ".join(tried) if tried else "no address known", mid))
    return None


def mark(mid, ok, error=""):
    if ok:
        db.execute("UPDATE machines SET state='ready', last_seen=?, last_error=NULL WHERE id=? AND state!='revoked'",
                   (now(), mid))
    else:
        db.execute("UPDATE machines SET state='unreachable', last_error=? WHERE id=? AND state!='revoked'",
                   (str(error)[:300], mid))


def update(mid, by, name=None, address=None, port=None):
    m = must(mid)
    if m["state"] == "revoked":
        raise Conflict("Access to this machine was removed.")
    changes = {}
    if name is not None:
        changes["name"] = _clean_name(name)
    if address is not None:
        a = str(address).strip()
        if a:
            try:
                ipaddress.ip_address(a)
            except ValueError:
                if not _HOST.match(a):
                    raise Invalid("The address must be an IP address or a host name.")
        changes["address"] = a
    if port is not None:
        try:
            p = int(port)
        except (TypeError, ValueError):
            raise Invalid("The SSH port must be a number.")
        if not 1 <= p <= 65535:
            raise Invalid("The SSH port must be between 1 and 65535.")
        changes["port"] = p
    if not changes:
        return m
    sets = ", ".join("%s=?" % k for k in changes)
    db.execute("UPDATE machines SET %s WHERE id=?" % sets, tuple(changes.values()) + (mid,))
    audit(mid, "user:%s" % by, "update", m["name"], "ok", changes)
    return get(mid)


# ---------------------------------------------------------------- grants

def _put_grant(mid, project, level, folders, by):
    db.execute("INSERT OR REPLACE INTO machine_grants (machine_id, project_id, level, folders, created_by, created_at) "
               "VALUES (?,?,?,?,?,?)", (mid, project, level, json.dumps(folders), by, now()))


def grants(mid):
    ensure_schema()
    out = []
    for r in db.query_all("SELECT * FROM machine_grants WHERE machine_id=? ORDER BY project_id", (mid,)):
        d = dict(r)
        try:
            d["folders"] = json.loads(d["folders"] or "[]")
        except ValueError:
            d["folders"] = []
        out.append(d)
    return out


def set_grants(mid, items, by, project_exists=None):
    """Replace all grants of a machine. Each item: {project, level, folders}. A grant is never more than the ceiling,
    and its folders lie inside the machine's folders (on 'read' and 'folders')."""
    m = must(mid)
    if m["state"] == "revoked":
        raise Conflict("Access to this machine was removed.")
    if not isinstance(items, list) or len(items) > 200:
        raise Invalid("Grants must be a list.")
    clean = []
    seen = set()
    for it in items:
        if not isinstance(it, dict):
            raise Invalid("Each grant must be an object.")
        project = str(it.get("project") or "").strip()
        if not project:
            raise Invalid("Each grant names a project (or * for all).")
        if project != ALL_PROJECTS and project_exists and not project_exists(project):
            raise Invalid("Project %s does not exist." % project)
        if project in seen:
            raise Invalid("Project %s is listed twice." % project)
        seen.add(project)
        level = it.get("level")
        if level not in LEVELS:
            raise Invalid("Access level must be one of: %s." % ", ".join(LEVELS))
        if rank(level) > rank(m["ceiling"]):
            raise Refused("This machine allows at most '%s'. To allow more, run the setup file again with a higher "
                          "level." % m["ceiling"])
        folders = clean_folders(it.get("folders") or [], m["system"], required=level != "full")
        folders = [expand_home(m, f) for f in folders]
        check_folders(level, folders, m["system"])
        if m["ceiling"] != "full" and m.get("paired_at"):
            for f in folders:
                if not any(under(f, r, m["system"]) for r in m["roots"]):
                    raise Refused("Folder %s is outside the machine's folders (%s)." % (f, ", ".join(m["roots"])))
        clean.append((project, level, folders))
    with db._lock:
        db.execute("DELETE FROM machine_grants WHERE machine_id=?", (mid,))
        for project, level, folders in clean:
            _put_grant(mid, project, level, folders, by)
    audit(mid, "user:%s" % by, "grants", m["name"], "ok",
          [{"project": p, "level": lv, "folders": f} for p, lv, f in clean])
    return grants(mid)


def grant_for(mid, project):
    """The grant that applies to a project (its own line wins over '*'), with the level lowered to the ceiling;
    None when the project may not use the machine or the machine is gone."""
    m = get(mid)
    if not m or m["state"] == "revoked" or not m.get("has_key"):
        return None
    rows = {g["project_id"]: g for g in grants(mid)}
    g = rows.get(project) or rows.get(ALL_PROJECTS)
    if not g:
        return None
    level = lower(g["level"], m["ceiling"])
    folders = g["folders"] or (m["roots"] if level != "full" else [])
    return {"machine": m, "level": level, "folders": folders, "project": project}


def choices(project):
    """Machines a project's tasks may name (for the task form): id, name, level, folders, state."""
    out = []
    for m in list_machines(include_revoked=False):
        g = grant_for(m["id"], project)
        if g and m["state"] != "pairing":
            out.append({"id": m["id"], "name": m["name"], "kind": m["kind"], "system": m["system"],
                        "state": m["state"], "level": g["level"], "folders": g["folders"]})
    return out


# ---------------------------------------------------------------- tasks and run tokens

def attach_thread(thread_id, project, mid, folder, by):
    """Bind a task to a machine (and optionally a folder inside its grant)."""
    g = grant_for(mid, project)
    if not g:
        raise Refused("This project may not use that machine.")
    m = g["machine"]
    f = ""
    if folder:
        f = expand_home(m, norm_path(folder, m["system"]))
        if g["level"] != "full" and not any(under(f, x, m["system"]) for x in g["folders"]):
            raise Refused("Folder %s is outside what this project may use on %s." % (f, m["name"]))
    db.execute("INSERT OR REPLACE INTO thread_machines (thread_id, machine_id, folder, set_by, at) VALUES (?,?,?,?,?)",
               (int(thread_id), mid, f, by, now()))
    audit(mid, "user:%s" % by, "attach", "task %d" % int(thread_id), "ok", {"project": project, "folder": f})


def validate_attach(project, mid, folder):
    """The same checks as attach_thread, before the task exists (so a wrong machine creates no task)."""
    g = grant_for(mid, project)
    if not g:
        raise Refused("This project may not use that machine.")
    if folder:
        m = g["machine"]
        f = expand_home(m, norm_path(folder, m["system"]))
        if g["level"] != "full" and not any(under(f, x, m["system"]) for x in g["folders"]):
            raise Refused("Folder %s is outside what this project may use on %s." % (f, m["name"]))
    return g


def thread_machine(thread_id):
    ensure_schema()
    r = db.query_one("SELECT * FROM thread_machines WHERE thread_id=?", (int(thread_id),))
    return dict(r) if r else None


def run_token_create(thread_id, mid, project):
    """A token for one run: this task, this machine, this project's grant. Only the digest is stored."""
    ensure_schema()
    token = "aiwm_" + secrets.token_urlsafe(32)
    db.execute("DELETE FROM machine_run_tokens WHERE thread_id=? OR expires < ?", (int(thread_id), time.time()))
    db.execute("INSERT INTO machine_run_tokens (token_sha, thread_id, machine_id, project_id, expires) VALUES (?,?,?,?,?)",
               (hashlib.sha256(token.encode("ascii")).hexdigest(), int(thread_id), mid, project,
                time.time() + RUN_TOKEN_TTL))
    return token


def run_token_lookup(token):
    ensure_schema()
    if not isinstance(token, str) or not token.startswith("aiwm_") or len(token) > 100:
        return None
    sha = hashlib.sha256(token.encode("ascii")).hexdigest()
    r = db.query_one("SELECT * FROM machine_run_tokens WHERE token_sha=?", (sha,))
    if not r or (r["expires"] or 0) < time.time():
        return None
    return dict(r)


def run_tokens_drop(thread_id, started_by=None):
    """Delete the run tokens of a task. With ``started_by`` (a time stamp) only tokens made up to then: a run that
    started after the one which just ended keeps its own token."""
    ensure_schema()
    if started_by is None:
        db.execute("DELETE FROM machine_run_tokens WHERE thread_id=?", (int(thread_id),))
    else:
        db.execute("DELETE FROM machine_run_tokens WHERE thread_id=? AND expires <= ?",
                   (int(thread_id), float(started_by) + RUN_TOKEN_TTL))


# ---------------------------------------------------------------- revocation

def revoke(mid, by, unpair=None):
    """Remove access with one click: key, grants and run tokens go first (nothing can connect from then on), then the
    gate on the machine is asked to remove its key line (``unpair`` = function(machine) -> True/False, None = skip).
    Returns {"remote_removed": bool, "reason": str}."""
    m = must(mid)
    if m["state"] == "revoked":
        return {"remote_removed": m.get("remote_removed") == "yes", "reason": "already removed"}
    pem = private_key(mid)
    store.delete_secret(SECRET_PREFIX + mid)
    db.execute("DELETE FROM machine_grants WHERE machine_id=?", (mid,))
    db.execute("DELETE FROM machine_run_tokens WHERE machine_id=?", (mid,))
    db.execute("UPDATE machines SET state='revoked', revoked_at=?, revoked_by=?, pair_code_sha=NULL, "
               "pair_expires=NULL WHERE id=?", (now(), by, mid))
    removed, reason = False, "machine was never paired" if not m.get("paired_at") else ""
    if unpair is not None and pem and m.get("paired_at"):
        try:
            removed = bool(unpair(dict(m, private_key=pem)))
            reason = "" if removed else "the machine did not confirm"
        except Exception as e:   # noqa: BLE001 - offline: the key line is useless without the deleted private key
            reason = str(e)[:300] or "not reachable"
    pem = None
    db.execute("UPDATE machines SET remote_removed=? WHERE id=?", ("yes" if removed else "no", mid))
    audit(mid, "user:%s" % by, "revoke", m["name"], "ok", {"remote_removed": removed, "reason": reason})
    return {"remote_removed": removed, "reason": reason}


# ---------------------------------------------------------------- audit

def _audit_hash(prev, line_id, ts, mid, actor, op, target, result, detail, ms):
    body = json.dumps([prev, line_id, ts, mid, actor, op, target, result, detail, ms], ensure_ascii=False,
                      separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _wash(text):
    try:
        from firm import wash
        return wash.redact(text, strict=False)[0]
    except Exception:   # noqa: BLE001 - washing must never stop the log
        return text


def audit(mid, actor, op, target="", result="ok", detail=None, ms=0):
    """Append one line to the machine audit log (always on, also while the company part is off)."""
    ensure_schema()
    actor = _ACTOR.sub("_", str(actor or "-"))[:64] or "-"
    op = _ACTOR.sub("_", str(op or "-"))[:40] or "-"
    target = _wash(str(target or ""))[:300]
    if detail is None:
        detail = ""
    if not isinstance(detail, str):
        detail = json.dumps(detail, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    detail = _wash(detail)[:2000]
    ms = int(ms or 0)
    ts = now()
    with db._lock:
        c = db.conn()
        last = c.execute("SELECT id, hash FROM machine_audit ORDER BY id DESC LIMIT 1").fetchone()
        line_id = (last["id"] + 1) if last else 1
        prev = last["hash"] if last else "0" * 64
        h = _audit_hash(prev, line_id, ts, mid, actor, op, target, result, detail, ms)
        c.execute("INSERT INTO machine_audit (id, ts, machine_id, actor, op, target, result, detail, ms, prev_hash, hash) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (line_id, ts, mid, actor, op, target, result, detail, ms, prev, h))
        c.commit()
    try:
        from firm import audit as firm_audit
        firm_audit.append(actor, "machine." + op, target=mid, detail={"target": target, "result": result})
    except Exception:   # noqa: BLE001 - the company chain is a mirror; machines keep their own log
        pass
    return line_id


def audit_lines(mid=None, limit=100):
    ensure_schema()
    limit = max(1, min(int(limit or 100), 1000))
    if mid:
        rows = db.query_all("SELECT id, ts, machine_id, actor, op, target, result, detail, ms FROM machine_audit "
                            "WHERE machine_id=? ORDER BY id DESC LIMIT ?", (mid, limit))
    else:
        rows = db.query_all("SELECT id, ts, machine_id, actor, op, target, result, detail, ms FROM machine_audit "
                            "ORDER BY id DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]


def audit_verify():
    """Walk the chain: {"ok", "count", "first_bad"}."""
    ensure_schema()
    prev, expect, count = "0" * 64, 1, 0
    for r in db.query_all("SELECT * FROM machine_audit ORDER BY id"):
        count += 1
        if r["id"] != expect or r["prev_hash"] != prev or r["hash"] != _audit_hash(
                r["prev_hash"], r["id"], r["ts"], r["machine_id"], r["actor"], r["op"], r["target"], r["result"],
                r["detail"], r["ms"]):
            return {"ok": False, "count": count, "first_bad": r["id"]}
        prev, expect = r["hash"], expect + 1
    return {"ok": True, "count": count, "first_bad": None}
