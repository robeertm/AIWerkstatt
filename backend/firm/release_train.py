"""Release train per repo as a service (docs/release-train.md, blueprint 4.7, plan entry R1).

Three tables, all behind ``AIWERKSTATT_FIRM`` and the area switch ``AIWERKSTATT_FIRM_TRAINS``:

``repos``            the repo register: project <-> forge remote, release kind (none | tag | release | image),
                     default branch, version files, changelog, delivery forms, gate definition, approval mode
``release_trains``   one train per repo at a time (a partial unique index refuses a second open train)
``train_gates``      gate results per (repo, commit, gate hash): a green gate stays green for exactly that commit

The life of a train (one step per tick, every step idempotent, so a restart continues where it stopped):

  frozen ── pin the branch tip, assign the version (Unreleased -> version + changelog section) in a version
     │      commit pushed fast-forward; the pinned commit is that version commit
  gating ── the gate runs on exactly that commit: built-in steps (branch check, version, leak scan) and the
     │      review-runner check commands; red -> event + proposed fix task (terminal ``red``)
  awaiting_approval ── an admin approves with a fresh confirmation (or the repo is set to ``auto``)
  tagging ── tag exactly the gated commit through the forge API, never move an existing tag; create the
     │       release as a pre-release (or wait for the one the repo's CI creates)
  waiting_release ── until the release and every announced asset is uploaded
  verifying ── download the published archive, check its checksum, unpack it safely, compare the version,
     │        run the leak scan on the unpacked files, check every delivery form; a finding -> ``failed``
     │        (the release stays a pre-release, nobody downloads it as "latest")
  promoting ── set the latest marker, read it back -> ``published``

Nothing is tagged without a green gate on exactly the pinned commit (``assert_green`` runs again right before
the tag). A train that sits in one state for more than two hours raises one ``release.train.stalled`` event.
Releasing is never a Chief matter: approval and repo changes are admin routes that no token profile reaches.

Standard library only; the forge, the git source, the step executor and the image registry are adapters.
"""
import datetime
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import tarfile
import tempfile
import time
import zipfile

from . import audit, events, register, store, switches
from .mirror import MirrorError, extract_tar

AREA = "trains"
SERVICE = "release-train"
KINDS = ("none", "tag", "release", "image")
APPROVALS = ("manual", "auto")
RELEASE_BY = ("train", "ci")
OPEN = ("frozen", "gating", "awaiting_approval", "tagging", "waiting_release", "verifying", "promoting")
TERMINAL = ("published", "red", "failed", "cancelled")
STATES = OPEN + TERMINAL
STALL_S = 2 * 3600
CONFIRM_S = 120
MAX_REFREEZE = 5
MAX_STEPS = 20
EXTRACT_MAX = 2 * 1024 * 1024 * 1024
EXTRACT_FILES_MAX = 100000

REPO_ID_RX = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
PROJECT_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
REMOTE_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}/[A-Za-z0-9._-]{1,100}$")
BRANCH_RX = re.compile(r"^(?!-)[A-Za-z0-9._/-]{1,100}$")
PATH_RX = re.compile(r"^(?!/)(?!.*(^|/)\.\.(/|$))[A-Za-z0-9._/+-]{1,200}$")
PATTERN_RX = re.compile(r"^[A-Za-z0-9._{}+-]{1,120}$")
IMAGE_RX = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}(:[0-9]{1,5})?/[a-z0-9._/-]{1,200}$")
IDENT_RX = re.compile(r"^[^<>\n]{1,80} <[^<>\s@]{1,80}@[^<>\s]{1,120}>$")
SHA_RX = re.compile(r"^[0-9a-f]{40}$")
SEMVER_RX = re.compile(r"^(\d{1,6})\.(\d{1,6})\.(\d{1,6})$")

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS repos (
         id TEXT PRIMARY KEY, project_id TEXT NOT NULL DEFAULT '', remote TEXT NOT NULL,
         forge_url TEXT NOT NULL DEFAULT 'https://github.com',
         release_kind TEXT NOT NULL CHECK (release_kind IN ('none','tag','release','image')),
         default_branch TEXT NOT NULL DEFAULT 'main', version_files TEXT NOT NULL DEFAULT '[]',
         changelog TEXT NOT NULL DEFAULT 'CHANGELOG.md', tag_prefix TEXT NOT NULL DEFAULT 'v',
         delivery TEXT NOT NULL DEFAULT '[]', gate TEXT NOT NULL DEFAULT '[]',
         approval TEXT NOT NULL DEFAULT 'manual', release_by TEXT NOT NULL DEFAULT 'train',
         identity TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
         created TEXT NOT NULL, updated TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS release_trains (
         id INTEGER PRIMARY KEY AUTOINCREMENT, repo_id TEXT NOT NULL, state TEXT NOT NULL,
         base_commit TEXT, commit_sha TEXT, version TEXT, tag TEXT, gate_hash TEXT,
         gate TEXT NOT NULL DEFAULT '{}', verify TEXT NOT NULL DEFAULT '{}', release_id INTEGER,
         release_url TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', refreezes INTEGER NOT NULL DEFAULT 0,
         stall_state TEXT, created_by TEXT NOT NULL, approved_by TEXT, approved_at TEXT,
         created TEXT NOT NULL, state_since REAL NOT NULL, finished TEXT)""",
    # one open train per repo: the database itself refuses a second one
    """CREATE UNIQUE INDEX IF NOT EXISTS release_trains_one_open ON release_trains(repo_id)
         WHERE state IN ('frozen','gating','awaiting_approval','tagging','waiting_release','verifying','promoting')""",
    "CREATE INDEX IF NOT EXISTS release_trains_repo ON release_trains(repo_id, id)",
    """CREATE TABLE IF NOT EXISTS train_gates (
         repo_id TEXT NOT NULL, commit_sha TEXT NOT NULL, gate_hash TEXT NOT NULL, ok INTEGER NOT NULL,
         steps TEXT NOT NULL, finished TEXT NOT NULL, PRIMARY KEY (repo_id, commit_sha, gate_hash))""",
    """CREATE TABLE IF NOT EXISTS train_confirms (
         token_hash TEXT PRIMARY KEY, train_id INTEGER NOT NULL, user_name TEXT NOT NULL, digest TEXT NOT NULL,
         expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0)""",
)

_ready = set()


class TrainError(Exception):
    """A refused request. ``status`` is the HTTP status the API answers with."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def enabled():
    return switches.enabled(AREA)


def _ensure():
    key = os.path.abspath(store.db_path())
    if key in _ready:
        return
    with store.tx() as c:
        for stmt in SCHEMA:
            c.execute(stmt)
    _ready.add(key)


def _now(now=None):
    return time.time() if now is None else now


# ---------------------------------------------------------------- versions and changelog

def parse_version(v):
    m = SEMVER_RX.match(str(v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def fmt_version(t):
    return "%d.%d.%d" % t


DEFAULT_PATTERNS = {
    "pyproject.toml": r'(?m)^version\s*=\s*"([^"\n]+)"',
    "Cargo.toml": r'(?m)^version\s*=\s*"([^"\n]+)"',
    "package.json": r'"version"\s*:\s*"([^"\n]+)"',
    "VERSION": r"\A\s*(\S+)\s*\Z",
    "version.txt": r"\A\s*(\S+)\s*\Z",
}


def version_pattern(entry):
    pat = entry.get("pattern") or DEFAULT_PATTERNS.get(os.path.basename(entry["path"]))
    if not pat:
        raise TrainError("version file %s needs a pattern (a regular expression with one group)" % entry["path"])
    rx = re.compile(pat)
    if rx.groups != 1:
        raise TrainError("the pattern of %s must have exactly one group" % entry["path"])
    return rx


def read_version(entry, text):
    if text is None:
        return None
    m = version_pattern(entry).search(text)
    return m.group(1).strip() if m else None


def write_version(entry, text, version):
    m = version_pattern(entry).search(text or "")
    if not m:
        raise TrainError("no version found in %s" % entry["path"])
    return text[:m.start(1)] + version + text[m.end(1):]


_UNRELEASED = re.compile(r"(?mi)^##[ \t]*\[?unreleased\]?[ \t]*$")
_NEXT_H2 = re.compile(r"(?m)^##[ \t]")


def unreleased(text):
    """-> (body of the Unreleased section or None when there is no such heading, its span)."""
    m = _UNRELEASED.search(text or "")
    if not m:
        return None, None
    n = _NEXT_H2.search(text, m.end())
    end = n.start() if n else len(text)
    return text[m.end():end], (m.start(), end)


def has_entries(body):
    return any(ln.strip() and not ln.lstrip().startswith("###") and not ln.strip().startswith("<!--")
               for ln in (body or "").splitlines())


def bump_kind(body):
    """``major`` for breaking changes (``minor`` while the major is 0, see ``bump``), ``minor`` for additions and
    changes, ``patch`` when only fixes and security entries are listed."""
    b = body or ""
    if re.search(r"(?mi)^###[ \t]*removed\b|\bBREAKING\b", b):
        return "major"
    if re.search(r"(?mi)^###[ \t]*(added|changed|deprecated)\b", b):
        return "minor"
    return "patch"


def bump(v, kind):
    major, minor, patch = v
    if kind == "major" and major >= 1:
        return (major + 1, 0, 0)
    if kind in ("major", "minor"):
        return (major, minor + 1, 0)
    return (major, minor, patch + 1)


def has_section(text, version):
    return re.search(r"(?m)^##[ \t]*\[?%s\]?([ \t]|$)" % re.escape(version), text or "") is not None


def changelog_release(text, version, day):
    """Turn the Unreleased section into ``## [version] - day`` and open a fresh empty Unreleased above it."""
    m = _UNRELEASED.search(text or "")
    if not m:
        raise TrainError("the changelog has no Unreleased section")
    return text[:m.start()] + "## [Unreleased]\n\n## [%s] - %s" % (version, day) + text[m.end():]


def released_version(tags, prefix):
    best = None
    for t in tags:
        if prefix and not t.startswith(prefix):
            continue
        v = parse_version(t[len(prefix):])
        if v and (best is None or v > best):
            best = v
    return best


def plan_version(repo, files, tags, day):
    """Decide what this train releases. ``files``: {path: text or None} at the pinned commit.

    -> {version, changes: {path: new text} (empty = no version commit), bump, reason}
    Raises TrainError("nothing to release") when the branch holds nothing new."""
    vf = repo["version_files"]
    if not vf:
        raise TrainError("the repo has no version file")
    main_entry = vf[0]
    file_v_raw = read_version(main_entry, files.get(main_entry["path"]))
    file_v = parse_version(file_v_raw)
    if not file_v:
        raise TrainError("no X.Y.Z version found in %s" % main_entry["path"])
    released = released_version(tags, repo["tag_prefix"])
    cl_path = repo["changelog"]
    cl = files.get(cl_path) if cl_path else None
    if cl_path and cl is None:
        raise TrainError("changelog %s not found" % cl_path)
    body, _ = unreleased(cl) if cl is not None else (None, None)
    pending = has_entries(body)
    if pending:
        if (released is None or file_v > released) and not has_section(cl, fmt_version(file_v)):
            target, kind = file_v, "set at merge"
        else:
            kind = bump_kind(body)
            target = bump(max(file_v, released or file_v), kind)
    else:
        if (released is None or file_v > released) and (cl is None or has_section(cl, fmt_version(file_v))):
            target, kind = file_v, "set at merge"
        else:
            raise TrainError("nothing to release: no Unreleased entries and %s is already tagged"
                             % fmt_version(file_v), 409)
    version = fmt_version(target)
    changes = {}
    for entry in vf:
        text = files.get(entry["path"])
        if text is None:
            raise TrainError("version file %s not found" % entry["path"])
        if read_version(entry, text) != version:
            changes[entry["path"]] = write_version(entry, text, version)
    if pending:
        changes[cl_path] = changelog_release(cl, version, day)
    return {"version": version, "changes": changes, "bump": kind,
            "released": fmt_version(released) if released else None}


# ---------------------------------------------------------------- repo register

PRESETS = {
    # review-runner commands for the repo's own scripts; the repo must contain them
    "security_gate": {"kind": "check", "title": "Security gate (dependencies)", "target": "online",
                      "cmd": "python3 scripts/security-gate/security_gate.py check . --only dependencies"},
    "unit_tests": {"kind": "check", "title": "Unit tests", "target": "local",
                   "cmd": "python3 -m unittest discover -s tests"},
}
BUILTIN = {
    "on_branch": "Commit is on the default branch",
    "version": "Version files and changelog section match the release",
    "leak_scan": "Leak scan of the commit's files",
}
DEFAULT_GATE = [{"kind": "on_branch"}, {"kind": "version"}, {"kind": "leak_scan"}]


def _targets():
    try:
        import review_jobs
        return review_jobs.load_targets()[0]
    except Exception:   # noqa: BLE001 — outside the web app: the two default targets
        return {"local": {"limit": 1, "network": "none"}, "online": {"limit": 1, "network": "bridge"}}


def normalize_gate(raw, kind):
    """The gate definition of a repo: built-in steps, review-runner checks and presets. For release and image
    repos a final ``release_check`` step (verify the published result) is always added."""
    steps = raw if raw not in (None, "", []) else DEFAULT_GATE
    if not isinstance(steps, list):
        raise TrainError("gate must be a list of steps")
    targets = _targets()
    out = []
    for i, s in enumerate(steps):
        if isinstance(s, str):
            s = {"kind": "check", "cmd": s}
        if not isinstance(s, dict):
            raise TrainError("gate[%d]: a step object or a command string" % i)
        k = s.get("kind", "check")
        if k == "preset":
            name = s.get("name")
            if name not in PRESETS:
                raise TrainError("gate[%d]: unknown preset (known: %s)" % (i, ", ".join(sorted(PRESETS))))
            s = dict(PRESETS[name], preset=name)
            k = "check"
        if k in BUILTIN:
            out.append({"kind": k, "title": BUILTIN[k]})
        elif k == "check":
            cmd = str(s.get("cmd") or "").strip()
            if not cmd or len(cmd) > 2000 or "\x00" in cmd:
                raise TrainError("gate[%d].cmd: 1-2000 characters" % i)
            target = str(s.get("target") or "local")
            if target not in targets:
                raise TrainError("gate[%d].target: unknown target %r (known: %s)"
                                 % (i, target[:32], ", ".join(sorted(targets))))
            step = {"kind": "check", "cmd": cmd, "target": target,
                    "title": str(s.get("title") or cmd.splitlines()[0])[:120]}
            if s.get("preset"):
                step["preset"] = s["preset"]
            out.append(step)
        elif k == "release_check":
            continue                    # added below for the kinds that publish something
        else:
            raise TrainError("gate[%d]: unknown step kind %r" % (i, str(k)[:40]))
    if kind in ("release", "image"):
        out.append({"kind": "release_check", "title": "Published archive and delivery forms (after publishing)",
                    "after": True})
    if len(out) > MAX_STEPS:
        raise TrainError("gate: at most %d steps" % MAX_STEPS)
    for n, s in enumerate(out, 1):
        s["nr"] = n
    return out


def gate_hash(steps):
    body = json.dumps([{k: v for k, v in s.items() if k != "title"} for s in steps], sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:32]


def normalize_delivery(raw, kind):
    forms = raw if raw not in (None, "") else []
    if not isinstance(forms, list) or len(forms) > 20:
        raise TrainError("delivery must be a list of at most 20 forms")
    out = []
    for i, f in enumerate(forms):
        if not isinstance(f, dict):
            raise TrainError("delivery[%d]: an object" % i)
        k = f.get("kind")
        if k == "asset":
            pat = str(f.get("pattern") or "")
            if not PATTERN_RX.match(pat) or re.search(r"\{(?!v\}|name\}|tag\})", pat):
                raise TrainError("delivery[%d].pattern: file name with {v}, {name} or {tag}" % i)
            item = {"kind": "asset", "pattern": pat, "archive": bool(f.get("archive"))}
            chk = f.get("checksum")
            if chk not in (None, ""):
                if not re.match(r"^\.[a-z0-9]{2,10}$", str(chk)):
                    raise TrainError("delivery[%d].checksum: a suffix such as .sha256" % i)
                item["checksum"] = chk
            out.append(item)
        elif k == "source":
            out.append({"kind": "source"})
        elif k == "image":
            ref = str(f.get("ref") or "")
            if not IMAGE_RX.match(ref):
                raise TrainError("delivery[%d].ref: registry.host/owner/name" % i)
            out.append({"kind": "image", "ref": ref})
        else:
            raise TrainError("delivery[%d].kind must be asset, source or image" % i)
    if kind in ("none", "tag") and out:
        raise TrainError("a %s repo publishes no delivery forms" % kind)
    if kind == "release" and not out:
        out = [{"kind": "source"}]
    if kind == "image" and not any(f["kind"] == "image" for f in out):
        raise TrainError("an image repo needs at least one image form")
    if sum(1 for f in out if f.get("archive")) > 1:
        raise TrainError("at most one asset can be the archive to verify")
    return out


def normalize_version_files(raw):
    files = raw if raw not in (None, "") else []
    if isinstance(files, str):
        files = [files]
    if not isinstance(files, list) or len(files) > 5:
        raise TrainError("version_files: a list of at most 5 files")
    out = []
    for i, f in enumerate(files):
        if isinstance(f, str):
            f = {"path": f}
        if not isinstance(f, dict) or not PATH_RX.match(str(f.get("path") or "")):
            raise TrainError("version_files[%d].path: a relative path" % i)
        e = {"path": f["path"]}
        if f.get("pattern"):
            e["pattern"] = str(f["pattern"])[:300]
        try:
            version_pattern(e)
        except re.error:
            raise TrainError("version_files[%d].pattern is not a valid regular expression" % i)
        out.append(e)
    return out


def _repo_row(r):
    d = dict(r)
    for k in ("version_files", "delivery", "gate"):
        d[k] = json.loads(d[k] or "[]")
    d["enabled"] = bool(d["enabled"])
    d["name"] = d["remote"].split("/", 1)[1]
    return d


def get_repo(repo_id):
    _ensure()
    r = store.query_one("SELECT * FROM repos WHERE id=?", (repo_id,))
    return _repo_row(r) if r else None


def list_repos():
    _ensure()
    return [_repo_row(r) for r in store.query_all("SELECT * FROM repos ORDER BY id")]


def save_repo(data, by, now=None):
    """Create or replace a register entry. -> the stored repo."""
    _ensure()
    if not isinstance(data, dict):
        raise TrainError("expected an object")
    rid = str(data.get("id") or "")
    if not REPO_ID_RX.match(rid):
        raise TrainError("id: 1-48 characters a-z, 0-9 and -")
    remote = str(data.get("remote") or "")
    if not REMOTE_RX.match(remote):
        raise TrainError("remote must look like owner/name")
    project = str(data.get("project_id") or "")
    if project and not PROJECT_RX.match(project):
        raise TrainError("project_id is malformed")
    forge_url = str(data.get("forge_url") or "https://github.com").rstrip("/")
    if not re.match(r"^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._-]+)*$", forge_url):
        raise TrainError("forge_url must be an https address")
    kind = data.get("release_kind", "release")
    if kind not in KINDS:
        raise TrainError("release_kind must be one of %s" % ", ".join(KINDS))
    branch = str(data.get("default_branch") or "main")
    if not BRANCH_RX.match(branch):
        raise TrainError("default_branch is malformed")
    vfiles = normalize_version_files(data.get("version_files"))
    if kind != "none" and not vfiles:
        raise TrainError("version_files: at least one file for a repo that releases")
    changelog = data.get("changelog", "CHANGELOG.md")
    changelog = "" if changelog in (None, "") else str(changelog)
    if changelog and not PATH_RX.match(changelog):
        raise TrainError("changelog: a relative path or empty")
    prefix = str(data.get("tag_prefix", "v") or "")
    if prefix not in ("", "v"):
        raise TrainError("tag_prefix must be 'v' or empty")
    approval = data.get("approval", "manual")
    if approval not in APPROVALS:
        raise TrainError("approval must be manual or auto")
    release_by = data.get("release_by", "train")
    if release_by not in RELEASE_BY:
        raise TrainError("release_by must be train or ci")
    identity = str(data.get("identity") or "")
    if identity and not IDENT_RX.match(identity):
        raise TrainError("identity must look like 'Name <address>'")
    gate = normalize_gate(data.get("gate"), kind)
    delivery = normalize_delivery(data.get("delivery"), kind)
    ts = store.iso(_now(now))
    row = (rid, project, remote, forge_url, kind, branch, json.dumps(vfiles), changelog, prefix,
           json.dumps(delivery), json.dumps(gate), approval, release_by, identity,
           1 if data.get("enabled", True) else 0, ts, ts)
    with store.tx() as c:
        existed = c.execute("SELECT 1 FROM repos WHERE id=?", (rid,)).fetchone() is not None
        c.execute("INSERT INTO repos (id, project_id, remote, forge_url, release_kind, default_branch, version_files, "
                  "changelog, tag_prefix, delivery, gate, approval, release_by, identity, enabled, created, updated) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                  "project_id=excluded.project_id, remote=excluded.remote, forge_url=excluded.forge_url, "
                  "release_kind=excluded.release_kind, default_branch=excluded.default_branch, "
                  "version_files=excluded.version_files, changelog=excluded.changelog, tag_prefix=excluded.tag_prefix, "
                  "delivery=excluded.delivery, gate=excluded.gate, approval=excluded.approval, "
                  "release_by=excluded.release_by, identity=excluded.identity, enabled=excluded.enabled, "
                  "updated=excluded.updated", row)
    audit.append(_actor(by), "repo.update" if existed else "repo.create", rid,
                 {"remote": remote, "kind": kind, "approval": approval, "gate": gate_hash(gate)})
    return get_repo(rid)


def delete_repo(repo_id, by):
    _ensure()
    if open_train(repo_id):
        raise TrainError("a train is running for this repo; cancel it first", 409)
    with store.tx() as c:
        n = c.execute("DELETE FROM repos WHERE id=?", (repo_id,)).rowcount
    if not n:
        raise TrainError("unknown repo", 404)
    audit.append(_actor(by), "repo.delete", repo_id)


def _actor(by):
    s = re.sub(r"[^A-Za-z0-9_.:@/-]", "-", str(by or "system"))[:64].strip("-") or "system"
    return s if re.match(r"^[A-Za-z0-9]", s) else "u" + s[:63]


# ---------------------------------------------------------------- trains: rows

def _train_row(r):
    d = dict(r)
    d["commit"] = d.pop("commit_sha")
    d["gate"] = json.loads(d["gate"] or "{}")
    d["verify"] = json.loads(d["verify"] or "{}")
    return d


def get_train(train_id):
    _ensure()
    r = store.query_one("SELECT * FROM release_trains WHERE id=?", (int(train_id),))
    return _train_row(r) if r else None


def open_train(repo_id):
    _ensure()
    r = store.query_one("SELECT * FROM release_trains WHERE repo_id=? AND state IN (%s)"
                        % ",".join("?" * len(OPEN)), (repo_id,) + OPEN)
    return _train_row(r) if r else None


def list_trains(repo_id=None, limit=50):
    _ensure()
    limit = max(1, min(int(limit), 500))
    if repo_id:
        rows = store.query_all("SELECT * FROM release_trains WHERE repo_id=? ORDER BY id DESC LIMIT ?",
                               (repo_id, limit))
    else:
        rows = store.query_all("SELECT * FROM release_trains ORDER BY id DESC LIMIT ?", (limit,))
    return [_train_row(r) for r in rows]


_COLS = {"state", "base_commit", "commit", "version", "tag", "gate_hash", "gate", "verify", "release_id",
         "release_url", "error", "refreezes", "stall_state", "approved_by", "approved_at", "finished"}


def _update(train_id, now=None, **fields):
    bad = set(fields) - _COLS
    if bad:
        raise ValueError("unknown train fields %s" % sorted(bad))
    sets, args = [], []
    for k, v in fields.items():
        if k in ("gate", "verify"):
            v = json.dumps(v, sort_keys=True)
        sets.append("%s=?" % ("commit_sha" if k == "commit" else k))
        args.append(v)
    if "state" in fields:
        sets.append("state_since=?")
        args.append(_now(now))
        if fields["state"] in TERMINAL:
            sets.append("finished=?")
            args.append(store.iso(_now(now)))
    with store.tx() as c:
        c.execute("UPDATE release_trains SET %s WHERE id=?" % ", ".join(sets), args + [int(train_id)])
    return get_train(train_id)


def gate_result(repo_id, commit, ghash):
    _ensure()
    r = store.query_one("SELECT * FROM train_gates WHERE repo_id=? AND commit_sha=? AND gate_hash=?",
                        (repo_id, commit, ghash))
    if not r:
        return None
    return {"ok": bool(r["ok"]), "steps": json.loads(r["steps"]), "finished": r["finished"]}


def assert_green(train):
    """The one rule: nothing is tagged or published without a green gate on exactly the pinned commit."""
    commit = train.get("commit")
    if not commit or not SHA_RX.match(commit) or not train.get("gate_hash"):
        raise TrainError("no pinned commit")
    g = gate_result(train["repo_id"], commit, train["gate_hash"])
    if not g or not g["ok"]:
        raise TrainError("the gate is not green on %s" % commit[:12], 409)
    return g


# ---------------------------------------------------------------- start, cancel, approve

def start(repo_id, by, now=None):
    """Start the train of a repo. Refused for unknown, disabled or ``none`` repos and while a train is open."""
    _ensure()
    repo = get_repo(repo_id)
    if not repo:
        raise TrainError("unknown repo", 404)
    if not repo["enabled"]:
        raise TrainError("this repo is switched off in the register", 409)
    if repo["release_kind"] == "none":
        raise TrainError("this repo has release kind 'none'; nothing to release", 409)
    t = _now(now)
    try:
        with store.tx() as c:
            cur = c.execute("INSERT INTO release_trains (repo_id, state, created_by, created, state_since) "
                            "VALUES (?,?,?,?,?)", (repo_id, "frozen", _actor(by), store.iso(t), t))
            tid = cur.lastrowid
    except sqlite3.IntegrityError:
        other = open_train(repo_id)
        raise TrainError("a train for %s is already running (#%s, %s); one train per repo"
                         % (repo_id, other["id"] if other else "?", other["state"] if other else "?"), 409)
    audit.append(_actor(by), "train.start", repo_id, {"train": tid})
    _event("release.train.started", get_train(tid), repo)
    return get_train(tid)


def cancel(train_id, by, reason="", now=None):
    tr = get_train(train_id)
    if not tr:
        raise TrainError("unknown train", 404)
    if tr["state"] not in OPEN:
        raise TrainError("the train has ended already (%s)" % tr["state"], 409)
    note = "cancelled by %s" % _actor(by) + (": %s" % str(reason)[:200] if reason else "")
    if tr["state"] in ("waiting_release", "verifying", "promoting"):
        note += " (the tag and the pre-release stay; nothing becomes latest)"
    tr = _update(train_id, now, state="cancelled", error=note)
    audit.append(_actor(by), "train.cancel", tr["repo_id"], {"train": tr["id"], "reason": str(reason)[:200]})
    _event("release.train.cancelled", tr, get_repo(tr["repo_id"]))
    return tr


def _digest(tr, user):
    return hashlib.sha256(json.dumps([tr["id"], tr["commit"], tr["version"], tr["gate_hash"], user]).encode()).hexdigest()


def begin_confirm(train_id, user, now=None):
    """First half of the fresh confirmation: a single-use token for exactly this train, commit, version and user,
    valid for two minutes. -> {token, expires_in, phrase}"""
    tr = get_train(train_id)
    if not tr:
        raise TrainError("unknown train", 404)
    if tr["state"] != "awaiting_approval":
        raise TrainError("the train is not waiting for approval (%s)" % tr["state"], 409)
    assert_green(tr)
    tok = secrets.token_urlsafe(24)
    t = _now(now)
    with store.tx() as c:
        c.execute("DELETE FROM train_confirms WHERE expires < ?", (t - 3600,))
        c.execute("INSERT INTO train_confirms (token_hash, train_id, user_name, digest, expires) VALUES (?,?,?,?,?)",
                  (hashlib.sha256(tok.encode()).hexdigest(), tr["id"], user, _digest(tr, user), t + CONFIRM_S))
    return {"token": tok, "expires_in": CONFIRM_S,
            "phrase": "%s@%s %s" % (tr["repo_id"], tr["commit"][:12], tr["tag"])}


def approve(train_id, user, token, now=None):
    """Second half: an admin approves the release with the token from ``begin_confirm``."""
    tr = get_train(train_id)
    if not tr:
        raise TrainError("unknown train", 404)
    if tr["state"] != "awaiting_approval":
        raise TrainError("the train is not waiting for approval (%s)" % tr["state"], 409)
    if not isinstance(token, str) or not token:
        raise TrainError("a fresh confirmation is required", 403)
    t = _now(now)
    h = hashlib.sha256(token.encode()).hexdigest()
    with store.tx() as c:
        row = c.execute("SELECT * FROM train_confirms WHERE token_hash=?", (h,)).fetchone()
        ok = bool(row and not row["used"] and row["expires"] >= t and row["train_id"] == tr["id"]
                  and row["user_name"] == user and row["digest"] == _digest(tr, user))
        if row:
            c.execute("UPDATE train_confirms SET used=1 WHERE token_hash=?", (h,))
    if not ok:
        raise TrainError("the confirmation is missing, used, expired or for another release", 403)
    assert_green(tr)
    tr = _update(train_id, now, state="tagging", approved_by=_actor(user), approved_at=store.iso(t))
    audit.append(_actor(user), "train.approve", tr["repo_id"],
                 {"train": tr["id"], "commit": tr["commit"], "version": tr["version"]})
    _event("release.train.approved", tr, get_repo(tr["repo_id"]))
    return tr


# ---------------------------------------------------------------- events

def _event(kind, tr, repo, **extra):
    payload = {"train": tr["id"], "repo": tr["repo_id"], "state": tr["state"], "version": tr.get("version"),
               "commit": tr.get("commit"), "tag": tr.get("tag")}
    if repo:
        payload["project"] = repo.get("project_id") or repo["id"]
    payload.update(extra)
    try:
        events.emit(kind, payload)
    except Exception:   # noqa: BLE001 — an event must never stop a train
        pass


def fix_proposal(tr, repo, red_steps):
    lines = ["The release gate of %s %s is red on commit %s." % (repo["id"], tr.get("version") or "",
                                                                   (tr.get("commit") or "")[:12]), ""]
    for s in red_steps:
        lines.append("- step %s %s: %s" % (s["nr"], s.get("title", s["kind"]), (s.get("detail") or "")[:300]))
    lines += ["", "Fix only what the red steps name, then start a new train."]
    return {"action": "fix_task", "project": repo.get("project_id") or repo["id"],
            "title": "Release gate red: %s %s" % (repo["id"], tr.get("version") or ""), "text": "\n".join(lines)[:4000]}


# ---------------------------------------------------------------- archive check

def safe_extract(archive, dest):
    """Unpack an untrusted archive (tar, tar.gz, zip): no absolute paths, no ``..``, no links leaving the folder,
    no devices, at most 2 GB and 100,000 files. -> the folder holding the content (a single top folder is entered)."""
    os.makedirs(dest, exist_ok=True)
    total = files = 0
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for i in z.infolist():
                n = i.filename
                if n.startswith("/") or "\\" in n or ".." in n.split("/"):
                    raise TrainError("archive entry with an unsafe path: %s" % n[:120])
                total += i.file_size
                files += 1
                if total > EXTRACT_MAX or files > EXTRACT_FILES_MAX:
                    raise TrainError("archive too large to check")
            z.extractall(dest)
    else:
        try:
            with tarfile.open(archive) as t:
                for m in t.getmembers():
                    # Refuse here, whatever the interpreter: Python 3.12+ "data" filter silently strips a
                    # leading slash instead of failing, 3.11 has no filter. One rule for both.
                    parts = m.name.replace("\\", "/").split("/")
                    if m.name.startswith("/") or ".." in parts:
                        raise TrainError("archive entry with an unsafe path: %s" % m.name[:120])
                    total += max(0, m.size)
                    files += 1
                    if total > EXTRACT_MAX or files > EXTRACT_FILES_MAX:
                        raise TrainError("archive too large to check")
                extract_tar(t, dest)
        except (tarfile.TarError, OSError, MirrorError) as e:
            raise TrainError("archive could not be unpacked safely: %s" % str(e)[:200])
    entries = [e for e in os.listdir(dest) if e not in ("pax_global_header",)]
    if len(entries) == 1 and os.path.isdir(os.path.join(dest, entries[0])):
        return os.path.join(dest, entries[0])
    return dest


def leak_scan(root):
    from scrub.scan import scan_tree     # backend/scrub: standard library only
    r = scan_tree(root)
    return r["blocking"], [f for f in r["findings"] if f["severity"] == "block"][:20]


def _asset_name(form, repo, version, tag):
    return form["pattern"].replace("{v}", version).replace("{name}", repo["name"]).replace("{tag}", tag)


def missing_assets(repo, release, version, tag):
    have = {a["name"]: a for a in (release or {}).get("assets") or []}
    missing = []
    for f in repo["delivery"]:
        if f["kind"] != "asset":
            continue
        names = [_asset_name(f, repo, version, tag)]
        if f.get("checksum"):
            names.append(names[0] + f["checksum"])
        for n in names:
            a = have.get(n)
            if not a or a.get("state", "uploaded") != "uploaded" or int(a.get("size") or 0) <= 0:
                missing.append(n)
    return missing


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_published(repo, tr, release, forge, registry=None, workdir=None):
    """Download the published archive and check it. -> {ok, checks: [{what, ok, detail}]}"""
    checks = []

    def add(what, ok, detail=""):
        checks.append({"what": what, "ok": bool(ok), "detail": str(detail)[:400]})
        return ok

    version, tag = tr["version"], tr["tag"]
    missing = missing_assets(repo, release, version, tag)
    add("delivery forms complete", not missing, "missing: %s" % ", ".join(missing) if missing else "")
    tmp = tempfile.mkdtemp(prefix="train-verify-", dir=workdir)
    try:
        form = next((f for f in repo["delivery"] if f["kind"] == "asset" and f.get("archive")), None)
        arc = os.path.join(tmp, "archive.bin")
        try:
            if form:
                name = _asset_name(form, repo, version, tag)
                asset = next((a for a in release["assets"] if a["name"] == name), None)
                if not asset:
                    raise TrainError("archive %s is not attached" % name)
                forge.download_asset(repo["remote"], asset, arc)
                what = name
                if form.get("checksum"):
                    sums = os.path.join(tmp, "sums.txt")
                    partner = next((a for a in release["assets"] if a["name"] == name + form["checksum"]), None)
                    if not partner:
                        raise TrainError("checksum file %s%s is not attached" % (name, form["checksum"]))
                    forge.download_asset(repo["remote"], partner, sums)
                    with open(sums, encoding="utf-8", errors="replace") as f:
                        want = (f.read().split() or [""])[0].lower()
                    add("checksum of %s" % name, want == _sha256_file(arc), "" if want else "empty checksum file")
            else:
                forge.download_source(repo["remote"], tag, arc)
                what = "source archive of %s" % tag
            root = safe_extract(arc, os.path.join(tmp, "x"))
            add("archive unpacked (%s)" % what, True)
            for entry in repo["version_files"]:
                p = os.path.join(root, entry["path"])
                text = None
                if os.path.isfile(p):
                    with open(p, encoding="utf-8", errors="replace") as f:
                        text = f.read()
                found = read_version(entry, text)
                add("version in %s" % entry["path"], found == version,
                    "found %s, expected %s" % (found or "nothing", version) if found != version else "")
            blocking, findings = leak_scan(root)
            add("leak scan of the unpacked archive", blocking == 0,
                "%d blocking: %s" % (blocking, ", ".join("%s:%s %s" % (f["file"], f["line"], f["rule"])
                                                         for f in findings)) if blocking else "")
        except TrainError as e:
            add("archive", False, str(e))
        except Exception as e:   # noqa: BLE001 — a download error is a finding, never "probably fine"
            add("archive", False, "%s: %s" % (type(e).__name__, str(e)[:300]))
        for f in repo["delivery"]:
            if f["kind"] != "image":
                continue
            try:
                ok = registry is not None and registry.has_tag(f["ref"], version)
                add("image %s:%s" % (f["ref"], version), ok, "" if ok else "not found in the registry")
            except Exception as e:   # noqa: BLE001
                add("image %s:%s" % (f["ref"], version), False, str(e)[:300])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


# ---------------------------------------------------------------- the service

def train_dir(train_id):
    return os.path.join(store.data_dir(), "trains", str(int(train_id)))


class Service:
    """Drives every open train one step per tick. Adapters:

    ``forge``     firm.forge.Forge, or callable(repo) -> Forge (one forge address per repo)
    ``source``    firm.mirror.GitMirror     fetch, read files, version commit, push, snapshot
    ``executor``  review-runner executor    containers for ``check`` steps (None = check steps cannot run)
    ``registry``  firm.forge.Registry       image delivery forms
    ``identity``  callable(repo) -> 'Name <address>' for the version commit
    """

    def __init__(self, forge, source, executor=None, registry=None, identity=None, clock=time.time):
        self._forge_of = forge if callable(forge) and not hasattr(forge, "get_tag") else (lambda repo: forge)
        self.source, self.executor, self.registry = source, executor, registry
        self.identity = identity or (lambda repo: repo.get("identity") or "")
        self.clock = clock
        self.handles = {}           # (train id, step nr; 0 = prepare) -> handle of a running container
        self._announced = False
        self.status = {}            # repo id -> last look at branch, tags and latest release (release_view.refresh)
        self.status_wanted = set()  # repo ids an admin asked a fresh look for
        self.secrets = lambda: ()   # values to cut out of any text shown (the forge token), set by the web wiring

    def forge(self, repo):
        return self._forge_of(repo)

    # ---- loop
    def tick(self):
        """One round over every open train. Returns {train id: state}."""
        if not enabled():
            return {}
        _ensure()
        self._look()
        if register.is_off(SERVICE):
            self._beat("off", "kill switch file OFF-%s exists" % SERVICE, ran=False)
            return {}
        out = {}
        rows = store.query_all("SELECT id FROM release_trains WHERE state IN (%s) ORDER BY id"
                               % ",".join("?" * len(OPEN)), OPEN)
        for r in rows:
            try:
                tr = self.step(r["id"])
            except Exception as e:   # noqa: BLE001 — one train must never stop the others
                tr = get_train(r["id"])
                if tr:
                    _update(tr["id"], self.clock(), error="%s: %s" % (type(e).__name__, str(e)[:300]))
            if tr:
                self._stall(tr)
                out[tr["id"]] = get_train(tr["id"])["state"]
        self._beat("ok", "%d open train(s)" % len(out) if out else "no open train")
        return out

    def _look(self):
        """The releases view's read-only look at every repo (never stops a train, never raises)."""
        try:
            from . import release_view
            release_view.refresh_due(self, self.clock())
        except Exception:   # noqa: BLE001
            pass

    def _beat(self, state, detail, ran=True):
        if not register.enabled():
            return
        try:
            if not self._announced:
                register.announce(SERVICE, "Release train", "One train per repo: gate on a pinned commit, tag, "
                                  "pre-release, verified archive, then latest", switch=AREA, every_s=None)
                self._announced = True
            register.beat(SERVICE, state, detail, ran=ran)
        except Exception:   # noqa: BLE001
            pass

    def _stall(self, tr):
        tr = get_train(tr["id"])
        if tr["state"] not in OPEN or tr["stall_state"] == tr["state"]:
            return
        if self.clock() - tr["state_since"] > STALL_S:
            _update(tr["id"], stall_state=tr["state"])
            _event("release.train.stalled", tr, get_repo(tr["repo_id"]),
                   since=store.iso(tr["state_since"]), hours=round((self.clock() - tr["state_since"]) / 3600.0, 1),
                   detail=tr.get("error") or "")

    def step(self, train_id):
        tr = get_train(train_id)
        if not tr or tr["state"] not in OPEN:
            return tr
        repo = get_repo(tr["repo_id"])
        if not repo:
            return _update(tr["id"], self.clock(), state="failed", error="the repo left the register")
        fn = getattr(self, "_s_" + tr["state"])
        return fn(tr, repo) or get_train(train_id)

    def _fail(self, tr, repo, state, error, kind="release.train.blocked", **extra):
        tr = _update(tr["id"], self.clock(), state=state, error=str(error)[:1000])
        _event(kind, tr, repo, error=str(error)[:1000], **extra)
        self._cleanup(tr)
        return tr

    def _cleanup(self, tr):
        for key in [k for k in self.handles if k[0] == tr["id"]]:
            h = self.handles.pop(key)
            try:
                h.close()
            except Exception:   # noqa: BLE001
                pass
        if self.executor is not None:
            try:
                self.executor.cleanup(self._job(tr))
            except Exception:   # noqa: BLE001
                pass
        shutil.rmtree(os.path.join(train_dir(tr["id"]), "src"), ignore_errors=True)

    # ---- frozen: pin the commit, assign the version
    def _s_frozen(self, tr, repo):
        tip = self.source.fetch(repo)
        tags = self.source.tags(repo)
        paths = [e["path"] for e in repo["version_files"]] + ([repo["changelog"]] if repo["changelog"] else [])
        files = {p: self.source.read_file(repo, tip, p) for p in paths}
        day = datetime.datetime.fromtimestamp(self.clock(), datetime.timezone.utc).strftime("%Y-%m-%d")
        try:
            plan = plan_version(repo, files, tags, day)
        except TrainError as e:
            return self._fail(tr, repo, "cancelled", e, kind="release.train.cancelled")
        tag = repo["tag_prefix"] + plan["version"]
        if tag in tags:
            return self._fail(tr, repo, "failed", "tag %s exists already; the train never moves a tag" % tag)
        commit = tip
        if plan["changes"]:
            ident = self.identity(repo)
            if not ident:
                return self._fail(tr, repo, "failed", "no commit identity for the version commit (set one in the "
                                                      "register or connect the forge account)")
            commit = self.source.commit_files(
                repo, tip, plan["changes"],
                "v%s: version and changelog for the release (release train)\n" % plan["version"], ident)
            ok, why = self.source.push(repo, commit, repo["default_branch"])
            if not ok:
                n = int(tr["refreezes"] or 0) + 1
                if n > MAX_REFREEZE:
                    return self._fail(tr, repo, "failed", "the branch kept moving; push refused %d times: %s" % (n, why))
                return _update(tr["id"], refreezes=n, error="branch moved, pinned again (%s)" % why[:200])
        steps = repo["gate"]
        tr = _update(tr["id"], self.clock(), state="gating", base_commit=tip, commit=commit, version=plan["version"],
                     tag=tag, gate_hash=gate_hash(steps), error="",
                     gate={"steps": [dict(s, status="after_publish" if s.get("after") else "waiting") for s in steps],
                           "bump": plan["bump"], "released": plan["released"], "version_commit": commit != tip})
        _event("release.train.pinned", tr, repo, base=tip, version_commit=commit != tip)
        return tr

    # ---- gating: run the gate on exactly this commit
    def _job(self, tr):
        return {"id": "train-%d" % tr["id"], "project": tr["repo_id"], "commit": tr["commit"] or ""}

    def _log(self, tr, nr):
        d = train_dir(tr["id"])
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "step-%d.log" % nr)

    def _write_log(self, tr, nr, text):
        with open(self._log(tr, nr), "w", encoding="utf-8") as f:
            f.write(text if text.endswith("\n") else text + "\n")

    def _snapshot(self, tr, repo):
        d = os.path.join(train_dir(tr["id"]), "src")
        if not os.path.isdir(d):
            self.source.snapshot(repo, tr["commit"], d + ".part")
            os.replace(d + ".part", d)
        return d

    def _builtin(self, tr, repo, s):
        """-> (green?, detail)"""
        k = s["kind"]
        if k == "on_branch":
            self.source.fetch(repo)
            ok = self.source.on_branch(repo, tr["commit"])
            return ok, "on %s" % repo["default_branch"] if ok else "commit is not on %s" % repo["default_branch"]
        if k == "version":
            bad = []
            for e in repo["version_files"]:
                found = read_version(e, self.source.read_file(repo, tr["commit"], e["path"]))
                if found != tr["version"]:
                    bad.append("%s has %s" % (e["path"], found or "no version"))
            if repo["changelog"]:
                cl = self.source.read_file(repo, tr["commit"], repo["changelog"]) or ""
                if not has_section(cl, tr["version"]):
                    bad.append("%s has no section %s" % (repo["changelog"], tr["version"]))
                body, _ = unreleased(cl)
                if has_entries(body):
                    bad.append("%s still has Unreleased entries" % repo["changelog"])
            return not bad, "; ".join(bad) or "version %s everywhere" % tr["version"]
        if k == "leak_scan":
            blocking, findings = leak_scan(self._snapshot(tr, repo))
            return blocking == 0, ("%d blocking finding(s): %s" % (blocking, ", ".join(
                "%s:%s %s" % (f["file"], f["line"], f["rule"]) for f in findings)) if blocking else "clean")
        raise TrainError("unknown built-in step %s" % k)

    def _s_gating(self, tr, repo):
        cached = gate_result(repo["id"], tr["commit"], tr["gate_hash"])
        if cached is not None:
            return self._gate_done(tr, repo, cached["ok"], cached["steps"], cached=True)
        g = dict(tr["gate"])
        steps = g["steps"]
        for s in steps:                       # after a restart nothing runs any more: run it again
            if s["status"] == "running" and (tr["id"], s["nr"]) not in self.handles:
                s.update(status="waiting", detail="restarted")
                g["prepared"] = False
        for s in steps:
            if s["status"] in ("green", "after_publish"):
                continue
            if s["status"] == "red":
                break
            if s["kind"] in BUILTIN:
                t0 = self.clock()
                try:
                    ok, detail = self._builtin(tr, repo, s)
                except Exception as e:   # noqa: BLE001 — a broken step is red, never skipped
                    ok, detail = False, "%s: %s" % (type(e).__name__, str(e)[:300])
                self._write_log(tr, s["nr"], "%s\n%s\n" % (s["title"], detail))
                s.update(status="green" if ok else "red", detail=detail, seconds=round(self.clock() - t0, 1))
                if not ok:
                    break
                continue
            # a review-runner check in a container
            if self.executor is None:
                s["detail"] = "no container runtime here; the check cannot run"
                break
            if not g.get("prepared"):
                h = self.handles.get((tr["id"], 0))
                if h is None:
                    self.handles[(tr["id"], 0)] = self.executor.prepare(self._job(tr), self._log(tr, 0))
                    s.update(status="waiting", detail="preparing the source of %s" % tr["commit"][:12])
                    break
                rc = h.poll()
                if rc is None:
                    break
                self.handles.pop((tr["id"], 0)).close()
                if rc != 0:
                    s.update(status="red", detail="preparing the source failed (exit %s)" % rc)
                    break
                g["prepared"] = True
            key = (tr["id"], s["nr"])
            if s["status"] == "waiting":
                target = _targets().get(s["target"], {"network": "none"})
                self.handles[key] = self.executor.start(self._job(tr), {"nr": s["nr"], "cmd": s["cmd"]}, target,
                                                        self._log(tr, s["nr"]))
                s.update(status="running", started=store.iso(self.clock()), detail="")
                break
            rc = self.handles[key].poll()
            if rc is None:
                break
            self.handles.pop(key).close()
            s.update(status="green" if rc == 0 else "red", rc=rc, finished=store.iso(self.clock()),
                     detail="" if rc == 0 else "exit %s, see the step log" % rc)
            if rc != 0:
                break
        g["steps"] = steps
        tr = _update(tr["id"], gate=g)
        red = [s for s in steps if s["status"] == "red"]
        if red:
            return self._gate_done(tr, repo, False, steps)
        if all(s["status"] in ("green", "after_publish") for s in steps):
            return self._gate_done(tr, repo, True, steps)
        return tr

    def _gate_done(self, tr, repo, ok, steps, cached=False):
        with store.tx() as c:
            c.execute("INSERT OR IGNORE INTO train_gates (repo_id, commit_sha, gate_hash, ok, steps, finished) "
                      "VALUES (?,?,?,?,?,?)", (repo["id"], tr["commit"], tr["gate_hash"], 1 if ok else 0,
                                               json.dumps(steps), store.iso(self.clock())))
        g = dict(tr["gate"], steps=steps, cached=cached)
        self._cleanup(tr)
        if not ok:
            red = [s for s in steps if s["status"] == "red"]
            tr = _update(tr["id"], self.clock(), state="red", gate=g,
                         error="gate red: " + "; ".join("step %s %s" % (s["nr"], s.get("title", "")) for s in red))
            _event("release.train.red", tr, repo, steps=[{"nr": s["nr"], "title": s.get("title"),
                                                          "detail": (s.get("detail") or "")[:300]} for s in red],
                   proposal=fix_proposal(tr, repo, red))
            return tr
        if repo["approval"] == "auto":
            tr = _update(tr["id"], self.clock(), state="tagging", gate=g, approved_by="auto",
                         approved_at=store.iso(self.clock()))
            audit.append("release-train", "train.approve", repo["id"],
                         {"train": tr["id"], "commit": tr["commit"], "version": tr["version"], "auto": True})
        else:
            tr = _update(tr["id"], self.clock(), state="awaiting_approval", gate=g)
        _event("release.train.green", tr, repo)
        return tr

    # ---- awaiting approval: nothing to do until an admin approves
    def _s_awaiting_approval(self, tr, repo):
        return tr

    # ---- tagging: tag exactly the gated commit
    def _s_tagging(self, tr, repo):
        try:
            assert_green(tr)
        except TrainError as e:
            return self._fail(tr, repo, "failed", e)
        self.source.fetch(repo)
        if not self.source.on_branch(repo, tr["commit"]):
            return self._fail(tr, repo, "failed", "the gated commit is no longer on %s" % repo["default_branch"])
        have = self.forge(repo).get_tag(repo["remote"], tr["tag"])
        if have is None:
            self.forge(repo).create_tag(repo["remote"], tr["tag"], tr["commit"])
            have = self.forge(repo).get_tag(repo["remote"], tr["tag"])
            audit.append("release-train", "train.tag", repo["id"], {"train": tr["id"], "tag": tr["tag"],
                                                                    "commit": tr["commit"]})
        if have != tr["commit"]:
            return self._fail(tr, repo, "failed", "tag %s points to %s, not to the gated commit %s; the train never "
                                                  "moves a tag" % (tr["tag"], (have or "?")[:12], tr["commit"][:12]))
        _event("release.train.tagged", tr, repo)
        if repo["release_kind"] == "tag":
            tr = _update(tr["id"], self.clock(), state="published", error="")
            _event("release.train.published", tr, repo)
            return tr
        return _update(tr["id"], self.clock(), state="waiting_release", error="")

    # ---- waiting for the release and its assets
    def _s_waiting_release(self, tr, repo):
        rel = self.forge(repo).get_release(repo["remote"], tr["tag"])
        if rel is None:
            if repo["release_by"] == "ci":
                return _update(tr["id"], error="waiting for the release the repo's CI creates")
            rel = self.forge(repo).create_release(repo["remote"], tr["tag"], tr["tag"], self._notes(tr, repo))
        if rel.get("draft"):
            return _update(tr["id"], release_id=rel["id"], release_url=rel["url"], error="the release is a draft")
        if not rel.get("prerelease"):
            latest = self.forge(repo).latest_tag(repo["remote"])
            if latest == tr["tag"]:
                return self._fail(tr, repo, "failed", "the forge marked %s latest before the train verified it; "
                                                      "check the repo's release workflow" % tr["tag"])
        missing = missing_assets(repo, rel, tr["version"], tr["tag"])
        if missing:
            return _update(tr["id"], release_id=rel["id"], release_url=rel["url"],
                           error="waiting for assets: %s" % ", ".join(missing)[:300])
        return _update(tr["id"], self.clock(), state="verifying", release_id=rel["id"], release_url=rel["url"], error="")

    def _notes(self, tr, repo):
        if not repo["changelog"]:
            return ""
        cl = self.source.read_file(repo, tr["commit"], repo["changelog"]) or ""
        m = re.search(r"(?m)^##[ \t]*\[?%s\]?[^\n]*\n" % re.escape(tr["version"]), cl)
        if not m:
            return ""
        n = _NEXT_H2.search(cl, m.end())
        return cl[m.end():n.start() if n else len(cl)].strip()[:20000]

    # ---- verifying the published archive
    def _s_verifying(self, tr, repo):
        rel = self.forge(repo).get_release(repo["remote"], tr["tag"])
        if rel is None:
            return self._fail(tr, repo, "failed", "the release %s disappeared" % tr["tag"])
        result = verify_published(repo, tr, rel, self.forge(repo), self.registry)
        g = dict(tr["gate"])
        for s in g.get("steps") or []:
            if s["kind"] == "release_check":
                bad = [c["what"] for c in result["checks"] if not c["ok"]]
                s.update(status="green" if result["ok"] else "red", detail="; ".join(bad)[:300] or "all checks green")
        tr = _update(tr["id"], gate=g)
        if not result["ok"]:
            bad = [c for c in result["checks"] if not c["ok"]]
            tr = _update(tr["id"], verify=result)
            return self._fail(tr, repo, "failed", "published result not accepted, it stays a pre-release: "
                              + "; ".join("%s (%s)" % (c["what"], c["detail"]) for c in bad)[:800],
                              checks=bad)
        return _update(tr["id"], self.clock(), state="promoting", verify=result, error="")

    # ---- promoting: latest marker, read back
    def _s_promoting(self, tr, repo):
        assert_green(tr)
        if not tr.get("verify", {}).get("ok"):
            return self._fail(tr, repo, "failed", "no verified archive; latest refused")
        if self.forge(repo).latest_tag(repo["remote"]) != tr["tag"]:
            self.forge(repo).promote(repo["remote"], tr["release_id"])
            audit.append("release-train", "train.promote", repo["id"], {"train": tr["id"], "tag": tr["tag"]})
        if self.forge(repo).latest_tag(repo["remote"]) != tr["tag"]:
            return _update(tr["id"], error="latest marker not yet on %s; retrying" % tr["tag"])
        tr = _update(tr["id"], self.clock(), state="published", error="")
        _event("release.train.published", tr, repo, url=tr["release_url"])
        return tr


# ---------------------------------------------------------------- public views

def public_repo(r):
    return dict(r)


def public_train(t):
    d = dict(t)
    d["open"] = d["state"] in OPEN
    d["state_since_iso"] = store.iso(d.pop("state_since"))
    return d
