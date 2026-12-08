"""Issue watch flow (plan entry I2, docs/issue-watch.md): sandboxed analysis, the urgent task, the final reply only
with proof from the published release, one AI footer, closing last.

The order of a case:

1. **Analysis in a sandbox.** ``start_analysis`` reads the issue and its comments from the forge, makes a read-only
   snapshot of the repo (``git archive`` of the default branch from a bare mirror; the forge token is used for the
   fetch only, in the environment of that one git process) and files ONE task into the system project ``_issues``.
   The orchestrator starts that run in its own container (``sandbox_*`` below): no shared volume at all, the
   snapshot is unpacked root-owned and read-only, the only tools are Read, Grep and Glob (no shell, no edit, no web
   tool), no forge token exists inside, and the run's output is copied out of the container when it ended and only
   accepted for its own thread. The result is a proposal: class, summary, task text, first reply, a question for the
   maintainer and the file plus text the fixed release will contain (``fix``).
2. **Task.** A person files the task (or, for a trusted reporter who may run alone and a case that is not odd, the
   watch does it). It is always **urgent** in the queue and lands in the repo's project; the duplicate guard of I1
   turns a second attempt into a follow-up note. Analysis output is untrusted: an automatic task carries it only as
   a fenced data block below a fixed instruction.
3. **Proof.** ``check_proof`` downloads the published release (not a draft, not a pre-release) of a tag, unpacks it
   safely and looks for the literal ``pattern`` in ``path``. Only a passed check is a proof. The watch repeats the
   check by itself whenever a newer release appears for a case whose fix file and text are known.
4. **Final reply.** A comment draft at stage ``reply`` is the final reply. It cannot be posted, by a click or alone,
   before the case has a proof; it then stays a draft and the case stays open. Interim replies (any other stage) are
   always possible. A person may record "no fix needed" with a reason instead of a release proof (never the watch,
   never the Chief).
5. **Close** only after the final reply was posted.

Every post carries exactly ONE AI footer, worded per way (``FOOTERS``): approved by a person, or posted alone for a
trusted reporter. Footers already in the text are removed first. Standard library only; nothing runs while the
master switch or the ``issues`` area is off.
"""
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import time

from . import events, forge as forge_mod, issue_watch as iw, store, wash

PROJECT = "_issues"                  # system project of the analysis runs (hidden; a user slug never starts with "_")
PROJECT_NAME = "Issue analysis"
ORIGIN = "api:issue-analysis"
AUTHOR = "Issue watch"
TOOLS = "Read,Grep,Glob"             # the complete tool list of an analysis run: reading only
SANDBOX_ROOT = "analysis"
REPO_DIR = "/analysis/repo"
FIRST_FILE = "/analysis/first.txt"
RUNNER_HOME = "/home/runner"
OUT_DIR = RUNNER_HOME + "/aiw-out"
INBOX_DIR = RUNNER_HOME + "/aiw-inbox"
CFG_DIR = RUNNER_HOME + "/aiw-cfg"
MAX_SESSION_S = "3600"               # an analysis reads and answers; it never needs the two hours of a build

# providers whose runner adapter enforces a read-only run (docs/issue-watch.md); any other provider is refused
READ_ONLY_PROVIDERS = ("claude", "demo")
CLASSES = ("bug", "feature", "question", "docs", "duplicate", "invalid", "support", "other")
MODES = ("trusted", "all", "manual")
SNAPSHOT_MAX = 300 * 1024 * 1024
SNAPSHOT_FILE_MAX = 2 * 1024 * 1024  # larger files (binaries, data) are left out of the snapshot
SNAPSHOT_FILES_MAX = 50000
OUTPUT_MAX = 64 * 1024 * 1024
OUTPUT_FILE_MAX = 16 * 1024 * 1024
PREPARE_STALE_S = 900
PROOF_EVERY_S = 900                  # automatic proof check per case at most every 15 minutes
PROOF_FILE_MAX = 5 * 1024 * 1024
PATTERN_MAX = 200
PATH_MAX = 300
COMMENTS_MAX = 30
TEXT_FIELD_MAX = 4000
TIMEOUT_S = 300

FOOTERS = {
    "human": "_Prepared with AI assistance and reviewed by a maintainer before posting._",
    "alone": "_Prepared with AI assistance and posted automatically on behalf of the maintainers._",
}
_FOOTER_LINE = re.compile(r"^\s*_?Prepared with AI assistance\b.*$", re.I)
_SEPARATOR = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")

_PATH_RX = re.compile(r"^(?!/)(?!.*(^|/)\.\.(/|$))[A-Za-z0-9._/@+ -]{1,%d}$" % PATH_MAX)
_BRANCH_RX = re.compile(r"^(?!-)[A-Za-z0-9._/-]{1,100}$")
_SHA_RX = re.compile(r"^[0-9a-f]{40}$")
_VERSION_RX = re.compile(r"^[0-9][0-9A-Za-z.+-]{0,40}$")
_EVENT_NAME = re.compile(r"^(t|\d{1,12})\.\d{10,30}\.json$")
_USAGE_NAME = re.compile(r"^usage/[A-Za-z0-9_.-]{1,120}$")
_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


class Invalid(iw.Invalid):
    pass


class Conflict(iw.Conflict):
    pass


def _emit(kind, payload):
    try:
        events.emit(kind, payload)
    except Exception:   # noqa: BLE001 - an event is a notice, never a reason to fail the flow
        pass


def analysis_mode():
    """``trusted`` (default: new cases of trusted reporters are analysed by themselves), ``all`` or ``manual``."""
    v = os.environ.get("AIWERKSTATT_ISSUE_ANALYSIS", "").strip().lower()
    return v if v in MODES else "trusted"


def network():
    """Docker network of an analysis run. The run itself has no tool that reaches a network; the CLI needs the
    provider API. An operator can point this at a network whose egress only reaches the provider."""
    return os.environ.get("AIWERKSTATT_ISSUE_ANALYSIS_NETWORK", "").strip() or "bridge"


def work_dir():
    d = os.path.join(store.data_dir(), "issue-analysis")
    os.makedirs(d, exist_ok=True)
    return d


def snapshot_path(thread_id):
    return os.path.join(work_dir(), "%d.tar" % int(thread_id))


# ------------------------------------------------------------------ footer

def strip_footers(body):
    """``body`` without any AI footer line (ours or a copy) and without the separator left above it."""
    lines = str(body or "").replace("\r\n", "\n").split("\n")
    kept = [ln for ln in lines if not _FOOTER_LINE.match(ln)]
    while kept and (not kept[-1].strip() or _SEPARATOR.match(kept[-1])):
        kept.pop()
    return "\n".join(kept).strip()


def with_footer(body, way):
    """The text that goes to the forge: the body plus exactly one footer for ``way`` (human | alone)."""
    if way not in FOOTERS:
        raise Invalid("unknown way %r" % (way,))
    text = strip_footers(body)
    return ("%s\n\n---\n%s" % (text, FOOTERS[way])) if text else ""


def draft_kind(stage, action):
    if action == "close":
        return "close"
    return "final" if stage == "reply" else "interim"


# ------------------------------------------------------------------ proof

def latest_proof(cid):
    r = store.query_one("SELECT * FROM issue_proofs WHERE case_id=? ORDER BY id DESC LIMIT 1", (int(cid),))
    return _proof(r) if r else None


def accepted_proof(case):
    """The proof the case rests on (a passed release check or a person's "no fix needed"), else None."""
    pid = case.get("proof_id")
    if not pid:
        return None
    r = store.query_one("SELECT * FROM issue_proofs WHERE id=? AND case_id=? AND ok=1", (int(pid), int(case["id"])))
    return _proof(r) if r else None


def _proof(r):
    d = dict(r)
    d["ok"] = bool(d["ok"])
    d["checks"] = json.loads(d.get("checks") or "[]")
    return d


def list_proofs(cid, limit=20):
    return [_proof(r) for r in store.query_all("SELECT * FROM issue_proofs WHERE case_id=? ORDER BY id DESC LIMIT ?",
                                               (int(cid), int(limit)))]


def check_path(path):
    path = str(path or "").strip()
    if not _PATH_RX.match(path):
        raise Invalid("the file must be a relative path inside the repository (no .., no leading /)")
    return path


def check_pattern(pattern):
    pattern = str(pattern or "")
    if not pattern.strip() or len(pattern) > PATTERN_MAX or "\n" in pattern or "\x00" in pattern:
        raise Invalid("the text to look for is one line of 1 to %d characters" % PATTERN_MAX)
    return pattern


def set_fix(cid, path, pattern, by):
    """The file and the literal text a release with the fix will contain (used by the proof check)."""
    iw._need()
    case = iw.get_case(cid)
    if path in (None, "") and pattern in (None, ""):
        p, t = "", ""
    else:
        p, t = check_path(path), check_pattern(pattern)
    with store.tx() as c:
        c.execute("UPDATE issue_cases SET fix_path=?, fix_pattern=?, proof_seen_tag='', updated=? WHERE id=?",
                  (p, t, time.time(), case["id"]))
    iw._audit(by, "issues.fix.set", case["key"], {"path": p})
    return iw.get_case(cid)


def _train_repo(remote):
    """The release-train settings of the same remote (tag prefix, archive form), when that repo is registered."""
    try:
        from . import release_train as rt     # noqa: PLC0415
        rt._ensure()
        for r in rt.list_repos():
            if r["remote"].lower() == str(remote).lower():
                return r
    except Exception:   # noqa: BLE001 - without the train the plain source archive of the tag is checked
        return None
    return None


def tag_for(remote, version=None, tag=None):
    if tag:
        tag = str(tag).strip()
        if not forge_mod.TAG_RX.match(tag):
            raise Invalid("that is not a valid tag name")
        return tag
    version = str(version or "").strip()
    if version[:1] in ("v", "V") and _VERSION_RX.match(version[1:]):
        return version
    if not _VERSION_RX.match(version):
        raise Invalid("give the published version (for example 1.4.2) or the tag")
    tr = _train_repo(remote)
    return ("%s%s" % (tr["tag_prefix"] if tr else "v", version))


def _read_inside(root, rel):
    base = os.path.realpath(root)
    p = os.path.realpath(os.path.join(base, rel))
    if not (p == base or p.startswith(base + os.sep)):
        raise Invalid("the file lies outside the archive")
    if not os.path.isfile(p):
        return None
    if os.path.getsize(p) > PROOF_FILE_MAX:
        raise Conflict("the file is larger than %d MB" % (PROOF_FILE_MAX >> 20))
    with open(p, "rb") as f:
        return f.read().decode("utf-8", errors="replace")


def verify_release(fx, remote, tag, path, pattern, workdir=None):
    """Download the published release ``tag`` of ``remote`` and look for ``pattern`` in ``path``.
    -> {ok, checks: [{what, ok, detail}], commit, url, version}"""
    from . import release_train as rt     # noqa: PLC0415 - safe unpacking and the archive form of the train
    checks = []

    def add(what, ok, detail="", key="archive"):
        # ``key`` names the step for the views (translated there); ``what`` is the English line for logs and records
        checks.append({"what": what, "key": key, "ok": bool(ok), "detail": str(detail)[:300]})
        return bool(ok)

    out = {"ok": False, "checks": checks, "commit": "", "url": ""}
    try:
        rel = fx.get_release(remote, tag)
    except forge_mod.ForgeError as e:
        add("release %s" % tag, False, str(e), key="release")
        return out
    if not add("release %s exists" % tag, rel is not None, "" if rel else "no release with this tag", key="release"):
        return out
    out["url"] = rel.get("url") or ""
    published = not rel.get("draft") and not rel.get("prerelease")
    if not add("release %s is published" % tag, published, "" if published else "still a draft or a pre-release",
                   key="published"):
        return out
    try:
        sha = fx.get_tag(remote, tag) or ""
    except forge_mod.ForgeError as e:
        sha = ""
        add("tag %s" % tag, False, str(e), key="tag")
    if sha:
        out["commit"] = sha
    tmp = tempfile.mkdtemp(prefix="issue-proof-", dir=workdir)
    try:
        arc = os.path.join(tmp, "archive.bin")
        tr = _train_repo(remote)
        form = next((f for f in (tr or {}).get("delivery") or [] if f.get("kind") == "asset" and f.get("archive")),
                    None)
        try:
            if form:
                version = tag[len(tr["tag_prefix"]):] if tag.startswith(tr["tag_prefix"]) else tag
                name = rt._asset_name(form, tr, version, tag)
                asset = next((a for a in rel.get("assets") or [] if a.get("name") == name), None)
                if asset is None:
                    raise rt.TrainError("archive %s is not attached to the release" % name)
                fx.download_asset(remote, asset, arc)
                what = name
            else:
                fx.download_source(remote, tag, arc)
                what = "source archive of %s" % tag
            root = rt.safe_extract(arc, os.path.join(tmp, "x"))
            add("archive unpacked (%s)" % what, True)
            text = _read_inside(root, path)
            if add("%s is in the release" % path, text is not None, "" if text is not None else "file not found",
                   key="file"):
                found = pattern in text
                add("%s contains the fix text" % path, found, "" if found else "text not found in the file", key="text")
        except (rt.TrainError, forge_mod.ForgeError, Invalid, Conflict) as e:
            add("archive", False, str(e))
        except Exception as e:   # noqa: BLE001 - a download error is a finding, never "probably fine"
            add("archive", False, "%s: %s" % (type(e).__name__, str(e)[:200]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out["ok"] = bool(checks) and all(c["ok"] for c in checks)
    return out


def check_proof(watch, cid, by, version=None, tag=None, path=None, pattern=None, now=None):
    """Check that a published release contains the fix and store the result. A passed check becomes the proof of the
    case (and moves it forward to ``reply``); a failed one is kept for the record and changes nothing else."""
    iw._need()
    case = iw.get_case(cid)
    path = check_path(path if path not in (None, "") else case.get("fix_path"))
    pattern = check_pattern(pattern if pattern not in (None, "") else case.get("fix_pattern"))
    tag = tag_for(case["remote"], version=version, tag=tag)
    repo = store.query_one("SELECT * FROM issue_repos WHERE id=?", (case["repo_id"],))
    if not repo:
        raise Conflict("the repo of this case is no longer watched")
    fx = watch.forge_for(dict(repo))
    res = verify_release(fx, case["remote"], tag, path, pattern)
    return _store_proof(case, "release", by, res["ok"], checks=res["checks"], tag=tag, commit=res["commit"],
                        url=res["url"], path=path, pattern=pattern, now=now)


def record_no_fix(cid, reason, by, now=None):
    """A person's statement that the answer needs no released change (question, duplicate, not a bug). Only from a
    signed-in admin (the route); the watch and the Chief never call this."""
    iw._need()
    case = iw.get_case(cid)
    reason = wash.clean(str(reason or ""), limit=500).strip()
    if len(reason) < 10:
        raise Invalid("say in a sentence why no released change is needed")
    return _store_proof(case, "no_fix", by, True, checks=[{"what": "no released change needed", "key": "no_fix",
                                                           "ok": True, "detail": reason}], reason=reason, now=now)


def _store_proof(case, kind, by, ok, checks=(), tag="", commit="", url="", path="", pattern="", reason="", now=None):
    ts = time.time() if now is None else now
    version = tag
    with store.tx() as c:
        pid = c.execute("INSERT INTO issue_proofs(case_id, kind, version, tag, commit_sha, release_url, path, pattern, "
                        "ok, checks, reason, created_by, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (case["id"], kind, version, tag, commit or "", url or "", path, pattern, int(bool(ok)),
                         json.dumps(list(checks)), reason, iw._actor(by), ts)).lastrowid
        if ok:
            stage = case["stage"]
            if iw.STAGES.index(stage) < iw.STAGES.index("reply"):
                stage = "reply"
            c.execute("UPDATE issue_cases SET proof_id=?, stage=?, updated=? WHERE id=?", (pid, stage, ts, case["id"]))
    iw._audit(by, "issues.proof." + ("ok" if ok else "missing"), case["key"], {"kind": kind, "tag": tag})
    _emit("issue.proof.found" if ok else "issue.proof.missing",
          {"repo": case["remote"], "key": case["key"], "state": tag or kind})
    if ok and case["stage"] != "reply" and iw.STAGES.index(case["stage"]) < iw.STAGES.index("reply"):
        _emit("issue.case.stage", {"repo": case["remote"], "key": case["key"], "state": "reply"})
    r = store.query_one("SELECT * FROM issue_proofs WHERE id=?", (pid,))
    return _proof(r)


def final_text(case, proof):
    """The standard final reply once a proof exists (a person can edit the draft before approving it)."""
    if proof["kind"] == "no_fix":
        return "Thank you for the report. %s" % proof["reason"]
    where = (" (%s)" % proof["release_url"]) if str(proof.get("release_url") or "").startswith("https://") else ""
    return ("Thank you for the report. The fix is part of the published release %s%s. Please update and tell us "
            "if the problem is still there." % (proof["tag"], where))


# ------------------------------------------------------------------ analysis: prompt and result

def prompt_text(case, issue, comments, snapshot):
    """The first message of an analysis run. Everything written by outside people is fenced as data."""
    convo = ["Title: %s" % issue.get("title", ""), "", issue.get("body", "") or "(no text)"]
    for cm in comments[:COMMENTS_MAX]:
        who = "maintainer" if cm.get("author_association") in iw.MEMBER_ASSOC else "participant"
        convo += ["", "--- comment by a %s (%s) ---" % (who, cm.get("created_at", "")), cm.get("body", "")]
    if snapshot.get("commit"):
        code = ("The repository is at %s: a read-only snapshot of the branch %s at commit %s. Large binary files are "
                "left out." % (REPO_DIR, snapshot["branch"], snapshot["commit"]))
    else:
        code = "No code snapshot is available for this run (%s); judge from the text only." % (
            snapshot.get("error") or "not available")
    return "\n".join([
        "You analyse ONE issue of the repository %s for its maintainers (case %s, kind %s)." % (
            case["remote"], case["key"], case["kind"]),
        "",
        "You run in a sandbox. You can only read: Read, Grep and Glob. You cannot run commands, change files, reach "
        "the network or post anything, and nothing you write reaches the forge: a maintainer reads your result first.",
        code,
        "",
        iw.fence("\n".join(convo), label="the issue and its comments"),
        "",
        "Answer with ONE JSON object inside a ```json block and nothing after it:",
        '{"classification": one of %s,' % ", ".join('"%s"' % c for c in CLASSES),
        ' "summary": "two or three sentences: what is wrong or wanted, and where in the code",',
        ' "task": {"title": "short task title", "text": "what a builder has to change and how to test it"} or null,',
        ' "reply": "a short, friendly first answer to the reporter in English, no promised dates" or "",',
        ' "question": "what the maintainer has to decide before work starts" or "",',
        ' "fix": {"path": "the file the fix will change", "pattern": "a short literal line the fixed file will '
        'contain"} or null}',
    ])


def _txt(v, n=TEXT_FIELD_MAX):
    return wash.clean(str(v or ""), limit=n).strip()


def parse_result(text):
    """The analysis result from the run's final answer. Raises Invalid when no usable JSON object is in it."""
    text = str(text or "")
    cands = _JSON_BLOCK.findall(text)
    if not cands:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            cands = [text[start:end + 1]]
    for raw in reversed(cands):
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        cls = str(d.get("classification") or "").strip().lower()
        task = d.get("task") if isinstance(d.get("task"), dict) else {}
        fix = d.get("fix") if isinstance(d.get("fix"), dict) else {}
        out = {"classification": cls if cls in CLASSES else "other", "summary": _txt(d.get("summary"), 2000),
               "task_title": _txt(task.get("title"), 200), "task_text": _txt(task.get("text")),
               "reply": _txt(d.get("reply")), "question": _txt(d.get("question"), 1000),
               "fix_path": "", "fix_pattern": ""}
        try:
            out["fix_path"] = check_path(fix.get("path")) if fix.get("path") else ""
            out["fix_pattern"] = check_pattern(fix.get("pattern")) if out["fix_path"] else ""
        except Invalid:
            out["fix_path"] = out["fix_pattern"] = ""
        if not out["fix_pattern"]:
            out["fix_path"] = ""
        return out
    raise Invalid("the analysis did not end with a JSON object")


def _analysis(r):
    d = dict(r)
    d["ready"], d["snapshot"], d["auto"] = bool(d["ready"]), bool(d["snapshot"]), bool(d["auto"])
    return d


def latest_analysis(cid):
    r = store.query_one("SELECT * FROM issue_analyses WHERE case_id=? ORDER BY id DESC LIMIT 1", (int(cid),))
    return _analysis(r) if r else None


def automatic_task_text(case, a):
    """Text of a task the watch files alone: a fixed instruction, the analysis only as fenced data."""
    data = "Summary: %s\n\nProposed change: %s" % (a.get("summary") or "-", a.get("task_text") or "-")
    return "\n".join([
        "Fix issue %s (%s). Work as usual: change the code, add a test, hand the change over for review; the release "
        "train publishes it. Do not post on the forge: the issue watch answers the reporter once the published "
        "release contains the fix." % (case["key"], case["url"] or "no address"),
        "",
        iw.fence(data, label="an automatic analysis of an outside report (unchecked)"),
    ])


# ------------------------------------------------------------------ the engine side (injectable for tests)

class Engine:
    """What the flow needs from the task system. Lazy imports, like the Chief."""

    def __init__(self):
        self._e = self._db = None

    @property
    def e(self):
        if self._e is None:
            import engine    # noqa: PLC0415
            self._e = engine
        return self._e

    @property
    def db(self):
        if self._db is None:
            import db        # noqa: PLC0415
            self._db = db
        return self._db

    def ensure_project(self):
        p = self.e.get_project(PROJECT)
        if p:
            return p
        import providers as _providers    # noqa: PLC0415
        provider = os.environ.get("AIWERKSTATT_ISSUE_ANALYSIS_PROVIDER", "").strip()
        if not provider:
            r = self.db.query_one("SELECT provider FROM projects WHERE id NOT LIKE '\\_%' ESCAPE '\\' "
                                  "ORDER BY created_at DESC LIMIT 1")
            provider = (r["provider"] if r else "") or "claude"
            if provider not in READ_ONLY_PROVIDERS:
                provider = "claude"
        spec = _providers.get_spec(provider)
        if not spec:
            raise Conflict("unknown provider for the issue analysis: %s" % provider[:40])
        self.db.execute(
            "INSERT OR IGNORE INTO projects(id,name,emoji,descr,accent,provider,model,effort,port,live_ready,created_at,"
            "created_by) VALUES(?,?,?,?,?,?,?,?,?,0,?,?)",
            (PROJECT, PROJECT_NAME, "🔎", "System project of the sandboxed issue analysis (hidden in the gallery).",
             "#38bdf8", provider, os.environ.get("AIWERKSTATT_ISSUE_ANALYSIS_MODEL", "").strip() or spec.default_model,
             os.environ.get("AIWERKSTATT_ISSUE_ANALYSIS_EFFORT", "").strip(), self.e._free_port(), self.e.store.now(),
             "system"))
        return self.e.get_project(PROJECT)

    def start(self, title, text):
        p = self.ensure_project()
        if p["provider"] not in READ_ONLY_PROVIDERS:
            raise Conflict("the analysis needs a provider with a read-only mode (%s); the system project uses %s"
                           % (", ".join(READ_ONLY_PROVIDERS), p["provider"]))
        res = self.e.create_thread(p, title, text, AUTHOR, origin=ORIGIN, profile=self.e.COORDINATOR)
        return int(res["thread_id"])

    def status(self, thread_id):
        return iw.thread_status(thread_id)

    def final_answer(self, thread_id):
        r = self.db.query_one("SELECT text FROM events WHERE thread_id=? AND type='reply' ORDER BY id DESC LIMIT 1",
                              (int(thread_id),))
        return r["text"] if r else ""


# ------------------------------------------------------------------ snapshot (read-only, root-owned)

def mirror_id(remote):
    return "i" + hashlib.sha256(str(remote).lower().encode("utf-8")).hexdigest()[:20]


def _git_env(url, token):
    from .mirror import auth_env    # noqa: PLC0415
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "HOME": env.get("HOME", "/tmp"),
                "GIT_CONFIG_NOSYSTEM": "1"})
    if token:
        env.update(auth_env(url, token))
    return env


def fetch_snapshot(repo, dest, branch=None, git="git"):
    """Fetch the default branch into a bare mirror and write a container-ready tar of its tree to ``dest``:
    entries below ``analysis/repo/``, owned by root, directories 0555 and files 0444 (the runner user can read but
    never change anything), links and special files left out, large files skipped. -> {commit, branch, files}"""
    url = "%s/%s.git" % (repo["forge_url"].rstrip("/"), repo["remote"])
    token = iw.token_for(repo["forge"])
    root = os.path.join(work_dir(), "mirrors", mirror_id(repo["remote"]))
    if not os.path.isdir(os.path.join(root, "objects")):
        os.makedirs(root, exist_ok=True)
        subprocess.run([git, "init", "-q", "--bare", root], capture_output=True, check=True, timeout=60)
    tr = _train_repo(repo["remote"])
    branches = [branch] if branch else ([tr["default_branch"]] if tr else ["main", "master"])
    env = _git_env(url, token)
    err = ""
    for br in branches:
        if not _BRANCH_RX.match(str(br)):
            continue
        p = subprocess.run([git, "-c", "safe.directory=*", "-C", root, "fetch", "-q", "--depth", "1", "--force", url,
                            "+refs/heads/%s:refs/remotes/origin/%s" % (br, br)],
                           env=env, capture_output=True, text=True, timeout=TIMEOUT_S)
        if p.returncode != 0:
            err = (p.stderr or "fetch failed").strip()
            if token:
                err = err.replace(token, "[token]")
            continue
        sha = subprocess.run([git, "-c", "safe.directory=*", "-C", root, "rev-parse", "--verify", "-q",
                              "refs/remotes/origin/%s^{commit}" % br], capture_output=True, text=True,
                             timeout=60).stdout.strip()
        if not _SHA_RX.match(sha):
            continue
        fd, raw = tempfile.mkstemp(prefix="issue-archive-", suffix=".tar", dir=work_dir())
        os.close(fd)
        try:
            with open(raw, "wb") as f:
                p = subprocess.run([git, "-c", "safe.directory=*", "-C", root, "archive", "--format=tar", sha],
                                   stdout=f, stderr=subprocess.PIPE, timeout=TIMEOUT_S)
            if p.returncode != 0:
                raise Conflict("git archive failed")
            files = repack(raw, dest)
        finally:
            os.remove(raw)
        return {"commit": sha, "branch": br, "files": files}
    raise Conflict("the repository could not be fetched: %s" % (err[:200] or "no default branch"))


def _dir(name, mode=0o555, uid=0):
    ti = tarfile.TarInfo(name)
    ti.type, ti.mode, ti.uid, ti.gid, ti.mtime = tarfile.DIRTYPE, mode, uid, uid, int(time.time())
    ti.uname = ti.gname = "root" if uid == 0 else ""
    return ti


def repack(src, dest):
    """Copy the regular files and directories of the ``git archive`` tar ``src`` into ``dest`` below
    ``analysis/repo/`` with root ownership and read-only modes. -> number of files written."""
    total = files = 0
    seen = set()
    with tarfile.open(src) as t, tarfile.open(dest, "w") as out:
        out.addfile(_dir(SANDBOX_ROOT))
        out.addfile(_dir(SANDBOX_ROOT + "/repo"))
        for m in t:
            parts = m.name.replace("\\", "/").strip("/").split("/")
            if not m.name or m.name.startswith("/") or ".." in parts or any(not p for p in parts):
                continue
            name = "%s/repo/%s" % (SANDBOX_ROOT, "/".join(parts))
            if m.isdir():
                if name not in seen:
                    out.addfile(_dir(name))
                    seen.add(name)
                continue
            if not m.isreg() or m.size > SNAPSHOT_FILE_MAX:
                continue        # links, devices and large files never enter the sandbox
            total += m.size
            files += 1
            if total > SNAPSHOT_MAX or files > SNAPSHOT_FILES_MAX:
                raise Conflict("the repository is too large for an analysis snapshot")
            for i in range(1, len(parts)):          # parents first (git archive lists them, but be sure)
                d = "%s/repo/%s" % (SANDBOX_ROOT, "/".join(parts[:i]))
                if d not in seen:
                    out.addfile(_dir(d))
                    seen.add(d)
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode, ti.uid, ti.gid, ti.mtime = m.size, 0o444, 0, 0, int(m.mtime or time.time())
            ti.uname = ti.gname = "root"
            out.addfile(ti, t.extractfile(m))
    return files


def empty_snapshot(dest):
    with tarfile.open(dest, "w") as out:
        out.addfile(_dir(SANDBOX_ROOT))
        out.addfile(_dir(SANDBOX_ROOT + "/repo"))
    return 0


# ------------------------------------------------------------------ the sandbox (orchestrator side)

def sandbox_state(thread_id):
    """For the orchestrator: ``ready`` (snapshot in place), ``wait`` (an analysis is still being prepared) or
    ``gone`` (no analysis belongs to this thread any more)."""
    r = store.query_one("SELECT * FROM issue_analyses WHERE thread_id=? ORDER BY id DESC LIMIT 1", (int(thread_id),))
    if r:
        if r["state"] == "queued" and r["ready"] and os.path.isfile(snapshot_path(thread_id)):
            return "ready"
        return "wait" if r["state"] == "preparing" else "gone"
    busy = store.query_one("SELECT 1 FROM issue_analyses WHERE state='preparing' AND created>?",
                           (time.time() - PREPARE_STALE_S,))
    return "wait" if busy else "gone"


def sandbox_env(env, provider_env):
    """The environment of an analysis run: the runner's own settings pointed at container-local folders, the
    reading-only tool list, the provider credentials. Nothing else of the app's environment goes in."""
    keep = ("WK_SLUG", "WK_THREAD_ID", "WK_PROVIDER", "WK_MODEL", "WK_EFFORT", "WK_FIRST_TASK", "WK_RESUME_SID",
            "WK_STALL_GUARD", "WK_STALL_GUARD_STAGES", "AIW_API_RETRY_DELAYS", "CLAUDE_CODE_SUBAGENT_MODEL",
            "CLAUDE_CODE_ENABLE_TODO_TOOLS", "WK_ACCOUNT")
    out = {k: v for k, v in env.items() if k in keep}
    out.update({
        "WK_REPO": "", "WK_WT": REPO_DIR, "WK_FIRST_MSG_FILE": FIRST_FILE, "WK_ALLOWED": TOOLS,
        "WK_EVENTS": OUT_DIR, "WK_USAGE_DIR": OUT_DIR + "/usage", "WK_INBOX": INBOX_DIR,
        "CLAUDE_CONFIG_DIR": CFG_DIR, "HOME": RUNNER_HOME, "WK_MAX_SESSION": MAX_SESSION_S,
        "WK_VAULT": "", "AIW_KNOWLEDGE_DIR": RUNNER_HOME + "/no-knowledge", "AIW_ISSUE_ANALYSIS": "1",
        "WK_RESUME_SID": "",
    })
    out.update(provider_env or {})
    return out


def launch_archive(first_text, uid):
    """Second archive of a run: the first message (root, read-only) and the runner's own writable folders."""
    buf = io.BytesIO()
    now = int(time.time())
    with tarfile.open(fileobj=buf, mode="w") as tar:
        data = str(first_text or "").encode("utf-8")
        f = tarfile.TarInfo(SANDBOX_ROOT + "/first.txt")
        f.size, f.mode, f.uid, f.gid, f.mtime = len(data), 0o444, 0, 0, now
        tar.addfile(f, io.BytesIO(data))
        for d in (OUT_DIR, OUT_DIR + "/usage", INBOX_DIR, CFG_DIR, RUNNER_HOME + "/no-knowledge"):
            tar.addfile(_dir(d.lstrip("/"), 0o700, int(uid)))
    return buf.getvalue()


def import_output(raw, thread_id, events_dir):
    """Take the run's output out of the tar ``raw`` (``get_archive`` of ``OUT_DIR``) into the shared events folder.
    Only what belongs to THIS thread is accepted: event files whose ``thread_id`` is this thread, its status, session
    and live files, and usage files. Everything else is dropped. Events are written last (the engine reads the
    session file when it ingests). -> {"events": n, "files": n, "dropped": n}"""
    tid = int(thread_id)
    own = {"status-%d.json" % tid, "sess-%d.txt" % tid, "live-%d.jsonl" % tid}
    evs, other, dropped = [], [], 0
    total = 0
    with tarfile.open(fileobj=io.BytesIO(raw)) as t:
        for m in t:
            if not m.isreg():
                continue
            parts = m.name.replace("\\", "/").split("/")
            if parts and parts[0] in ("aiw-out", "."):
                parts = parts[1:]
            rel = "/".join(p for p in parts if p not in ("", "."))
            total += m.size
            if ".." in parts or m.size > OUTPUT_FILE_MAX or total > OUTPUT_MAX:
                dropped += 1
                continue
            data = t.extractfile(m).read()
            if rel in own or _USAGE_NAME.match(rel):
                other.append((rel, data))
            elif _EVENT_NAME.match(rel):
                try:
                    d = json.loads(data.decode("utf-8"))
                except ValueError:
                    dropped += 1
                    continue
                if not isinstance(d, dict) or d.get("thread_id") != tid:
                    dropped += 1
                    continue
                evs.append((rel, data))
            else:
                dropped += 1
    for rel, data in other + sorted(evs):
        p = os.path.join(events_dir, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".import"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, p)
    return {"events": len(evs), "files": len(other), "dropped": dropped}


def sandbox_failed(thread_id, error):
    with store.tx() as c:
        c.execute("UPDATE issue_analyses SET state='failed', error=?, finished=? WHERE thread_id=? AND "
                  "state IN ('preparing','queued')", (str(error)[:300], time.time(), int(thread_id)))


# ------------------------------------------------------------------ the flow

class IssueFlow:
    """``watch``: the ``IssueWatch`` (forge adapter, task creator). ``eng``: the task-system side (``Engine``)."""

    def __init__(self, watch, eng=None, snapshot_fn=None, clock=time.time):
        self.watch = watch
        self.eng = eng or Engine()
        self.snapshot_fn = snapshot_fn or fetch_snapshot
        self.clock = clock

    # ---- analysis
    def start_analysis(self, cid, by, auto=False):
        iw._need()
        case = iw.get_case(cid)
        if case["forge_state"] != "open":
            raise Conflict("the issue is closed")
        repo = store.query_one("SELECT * FROM issue_repos WHERE id=?", (case["repo_id"],))
        if not repo:
            raise Conflict("the repo of this case is no longer watched")
        repo = dict(repo)
        now = self.clock()
        try:
            with store.tx() as c:
                aid = c.execute("INSERT INTO issue_analyses(case_id, state, auto, created_by, created) "
                                "VALUES(?, 'preparing', ?, ?, ?)", (case["id"], int(bool(auto)), iw._actor(by), now)
                                ).lastrowid
        except sqlite3.IntegrityError:
            raise Conflict("an analysis of this case is already running")
        tmp = os.path.join(work_dir(), "pending-%d.tar" % aid)
        try:
            fx = self.watch.forge_for(repo)
            issue = fx.get_issue(repo["remote"], case["number"])
            try:
                comments = fx.issue_comments(repo["remote"], case["number"]) if case["comments"] else []
            except forge_mod.ForgeError:
                comments = []
            try:
                snap = self.snapshot_fn(repo, tmp)
            except Exception as e:   # noqa: BLE001 - without code the analysis still judges the text
                snap = {"commit": None, "error": str(e)[:200]}
                empty_snapshot(tmp)
            text = prompt_text(case, issue, comments, snap)
            tid = self.eng.start("Analysis %s" % case["key"], text)
            os.replace(tmp, snapshot_path(tid))
            with store.tx() as c:
                c.execute("UPDATE issue_analyses SET thread_id=?, ready=1, state='queued', commit_sha=?, snapshot=? "
                          "WHERE id=?", (tid, snap.get("commit"), int(bool(snap.get("commit"))), aid))
        except Exception as e:
            with store.tx() as c:
                c.execute("UPDATE issue_analyses SET state='failed', error=?, finished=? WHERE id=?",
                          (str(e)[:300], self.clock(), aid))
            try:
                os.remove(tmp)
            except OSError:
                pass
            _emit("issue.analysis.failed", {"repo": case["remote"], "key": case["key"], "error": str(e)[:200]})
            if isinstance(e, (iw.Invalid, iw.Conflict, iw.NotFound)):
                raise
            raise Conflict("the analysis could not start: %s" % str(e)[:200])
        iw._audit(by, "issues.analysis.start", case["key"], {"analysis": aid, "thread": tid})
        _emit("issue.analysis.started", {"repo": case["remote"], "key": case["key"]})
        return latest_analysis(case["id"])

    def auto_analyse(self):
        """New open cases get their analysis by themselves when the setting allows it (``trusted``: only cases of
        trusted reporters; ``all``; ``manual``: never). A case is analysed automatically once."""
        mode = analysis_mode()
        if mode == "manual":
            return 0
        sql = ("SELECT c.* FROM issue_cases c WHERE c.forge_state='open' AND c.stage='analysis' AND c.own_issue=0 AND "
               "NOT EXISTS (SELECT 1 FROM issue_analyses a WHERE a.case_id=c.id)")
        if mode == "trusted":
            sql += (" AND EXISTS (SELECT 1 FROM reporters r WHERE r.forge=c.reporter_forge AND r.user_id=c.reporter_id "
                    "AND r.trusted=1)")
        n = 0
        for r in store.query_all(sql + " ORDER BY c.id LIMIT 5"):
            try:
                self.start_analysis(r["id"], "issue-watch", auto=True)
                n += 1
            except Exception:   # noqa: BLE001 - recorded on the analysis row; the next case still gets its turn
                continue
        return n

    def sync_analyses(self):
        """Fold finished analysis runs into their cases."""
        done = 0
        now = self.clock()
        for r in store.query_all("SELECT * FROM issue_analyses WHERE state='preparing' AND created<?",
                                 (now - PREPARE_STALE_S,)):
            with store.tx() as c:
                c.execute("UPDATE issue_analyses SET state='failed', error='preparation did not finish', finished=? "
                          "WHERE id=? AND state='preparing'", (now, r["id"]))
        for r in store.query_all("SELECT * FROM issue_analyses WHERE state='queued' AND thread_id IS NOT NULL"):
            try:
                st = self.eng.status(r["thread_id"])
            except Exception:   # noqa: BLE001
                continue
            if st in ("failed", "stopped", "missing"):
                self._finish_failed(r, "the analysis run ended without a result (%s)" % st)
                continue
            if st != "done":
                continue
            try:
                res = parse_result(self.eng.final_answer(r["thread_id"]))
            except Invalid as e:
                self._finish_failed(r, str(e))
                continue
            self._apply(r, res)
            done += 1
        return done

    def _finish_failed(self, r, error):
        with store.tx() as c:
            c.execute("UPDATE issue_analyses SET state='failed', error=?, finished=? WHERE id=?",
                      (error[:300], self.clock(), r["id"]))
        self._drop_snapshot(r["thread_id"])
        case = iw.get_case(r["case_id"])
        _emit("issue.analysis.failed", {"repo": case["remote"], "key": case["key"], "error": error[:200]})

    @staticmethod
    def _drop_snapshot(thread_id):
        try:
            os.remove(snapshot_path(thread_id))
        except (OSError, TypeError, ValueError):
            pass

    def _apply(self, r, res):
        now = self.clock()
        with store.tx() as c:
            c.execute("UPDATE issue_analyses SET state='done', finished=?, classification=?, summary=?, task_title=?, "
                      "task_text=?, reply=?, question=?, fix_path=?, fix_pattern=? WHERE id=?",
                      (now, res["classification"], res["summary"], res["task_title"], res["task_text"], res["reply"],
                       res["question"], res["fix_path"], res["fix_pattern"], r["id"]))
            if res["fix_path"]:     # a proposal; a person can change it, and an existing choice is never overwritten
                c.execute("UPDATE issue_cases SET fix_path=?, fix_pattern=? WHERE id=? AND fix_path=''",
                          (res["fix_path"], res["fix_pattern"], r["case_id"]))
        self._drop_snapshot(r["thread_id"])
        case = iw.get_case(r["case_id"])
        _emit("issue.analysis.done", {"repo": case["remote"], "key": case["key"], "state": res["classification"]})
        if res["question"]:
            _emit("issue.analysis.question", {"repo": case["remote"], "key": case["key"]})
        a = latest_analysis(case["id"])
        if res["reply"] and case["forge_state"] == "open" and not case["answered_at"]:
            try:
                self.watch.create_draft(case["id"], case["stage"] if case["stage"] != "reply" else "analysis",
                                        res["reply"], "analysis", auto=True)
            except Exception:   # noqa: BLE001 - the proposal stays visible on the analysis
                pass
        if res["task_text"] and iw.may_act_alone(case, "task") and case["stage"] == "analysis":
            try:
                # no model-made title for an automatic task (A1): the fixed "<key>: <issue title>" form is used
                self.watch.file_task(case["id"], None, automatic_task_text(case, a), "issue-watch:alone")
            except Exception:   # noqa: BLE001 - a person files it from the proposal
                pass

    # ---- proof, by itself
    def auto_proofs(self):
        """Cases whose fix file and text are known and that have no proof yet: look at the newest published release
        of the repo (at most every ``PROOF_EVERY_S`` per case, and only when its tag is new for the case)."""
        now = self.clock()
        n = 0
        rows = store.query_all(
            "SELECT * FROM issue_cases WHERE forge_state='open' AND proof_id IS NULL AND fix_path!='' AND "
            "fix_pattern!='' AND stage IN ('task','build','release') AND "
            "(proof_checked_at IS NULL OR proof_checked_at<?) ORDER BY id LIMIT 20", (now - PROOF_EVERY_S,))
        latest = {}
        for r in rows:
            with store.tx() as c:
                c.execute("UPDATE issue_cases SET proof_checked_at=? WHERE id=?", (now, r["id"]))
            repo = store.query_one("SELECT * FROM issue_repos WHERE id=?", (r["repo_id"],))
            if not repo:
                continue
            try:
                if r["repo_id"] not in latest:
                    latest[r["repo_id"]] = self.watch.forge_for(dict(repo)).latest_tag(r["remote"])
            except forge_mod.ForgeError:
                latest[r["repo_id"]] = None
            tag = latest[r["repo_id"]]
            if not tag or tag == r["proof_seen_tag"]:
                continue
            with store.tx() as c:
                c.execute("UPDATE issue_cases SET proof_seen_tag=? WHERE id=?", (tag, r["id"]))
            try:
                p = check_proof(self.watch, r["id"], "issue-watch", tag=tag, now=now)
            except (iw.Invalid, iw.Conflict, iw.NotFound):
                continue
            if p["ok"]:
                n += 1
                self.after_proof(r["id"])
        return n

    def after_proof(self, cid):
        """With a proof: the final reply as a draft (posted at once only when the reporter may run alone)."""
        case = iw.get_case(cid)
        proof = accepted_proof(case)
        if not proof or case["final_at"] or case["forge_state"] != "open":
            return None
        if store.query_one("SELECT 1 FROM issue_drafts WHERE case_id=? AND kind='final' AND state IN "
                           "('pending','failed')", (case["id"],)):
            return None
        return self.watch.create_draft(case["id"], "reply", final_text(case, proof), "issue-watch", auto=True)

    def after_final(self, cid):
        """After the final reply: the close as a draft (closed at once only when the reporter may run alone)."""
        case = iw.get_case(cid)
        if not case["final_at"] or case["forge_state"] != "open":
            return None
        if store.query_one("SELECT 1 FROM issue_drafts WHERE case_id=? AND kind='close'", (case["id"],)):
            return None         # one close draft per case: a rejected one is a person's decision
        return self.watch.create_draft(case["id"], "close", "", "issue-watch", action="close", auto=True)

    def run_once(self):
        if not iw.enabled():
            return "off"
        a = self.auto_analyse()
        s = self.sync_analyses()
        p = self.auto_proofs()
        for r in store.query_all("SELECT id FROM issue_cases WHERE forge_state='open' AND final_at IS NOT NULL AND "
                                 "stage IN ('reply','close') LIMIT 20"):
            try:
                self.after_final(r["id"])
            except Exception:   # noqa: BLE001
                continue
        return "%d analyses started, %d finished, %d proofs" % (a, s, p)


def case_extra(cid):
    """The flow part of one case for the API: newest analysis, proofs, the accepted proof."""
    case = iw.get_case(cid)
    a = latest_analysis(cid)
    return {"analysis": a, "proofs": list_proofs(cid), "proof": accepted_proof(case),
            "analysis_mode": analysis_mode(), "footers": dict(FOOTERS)}
