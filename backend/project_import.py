"""Import of projects that were made outside AIWerkstatt (docs/project-import.md).

Three sources, one result (an ordinary AIWerkstatt project on a working copy):

* a Git repository by URL (https only; a private one with an access token that goes to git through the environment of
  that one process, never into a command line or a remote URL, and is kept encrypted);
* a folder below the mounted import folder (``AIWERKSTATT_IMPORT_DIR``, default ``/import``, mount it read-only): the
  tree is searched for projects (``.git``, ``package.json``, ``pyproject.toml`` ...) and offered as a list;
* editor workspaces: ``.code-workspace`` files below the import folder and the recently opened folders the editor
  keeps in its own storage file (``AIWERKSTATT_EDITOR_DIR``, default ``/editor``, mounted read-only).

The original is never touched: the project is copied (without dependency folders, secrets files and symlinks) and,
for a Git working tree, a branch ``aiwerkstatt`` is checked out in the copy. Duplicates are recognised by source
folder and by repository address. Nothing here starts an agent run.
"""
import base64
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import tomllib
from urllib.parse import unquote, urlsplit

import db
import engine
import store

WORKSPACES = os.environ.get("AIWERKSTATT_WORKSPACES", "/workspaces")
BRANCH = "aiwerkstatt"
SCAN_DEPTH = 3
SCAN_LIMIT = 300
SECRET_PREFIX = "import:token:"

# Dependency and cache folders: never copied. The scan also passes over build output folders.
SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".cache", ".mypy_cache", ".pytest_cache", ".gradle",
             ".next", ".nuxt", ".tox", "site-packages"}
SCAN_SKIP = SKIP_DIRS | {"vendor", "target", "dist", "build"}

# file name -> stack (the first hit is the main stack)
MARKERS = (("package.json", "Node.js"), ("pyproject.toml", "Python"), ("requirements.txt", "Python"),
           ("setup.py", "Python"), ("Pipfile", "Python"), ("go.mod", "Go"), ("Cargo.toml", "Rust"),
           ("pom.xml", "Java"), ("build.gradle", "Java"), ("build.gradle.kts", "Java"), ("Gemfile", "Ruby"),
           ("composer.json", "PHP"), ("pubspec.yaml", "Dart"), ("index.html", "Static web"),
           ("Dockerfile", "Docker"))
STACK_EMOJI = {"Node.js": "🟩", "Python": "🐍", "Go": "🐹", "Rust": "🦀", "Java": "☕", "Ruby": "💎", "PHP": "🐘",
               "Dart": "🎯", "Static web": "🌐", ".NET": "🟪", "Docker": "🐳"}

_SECRET_FILE = re.compile(r"^(\.env(\..+)?|.*\.(pem|key|p12|pfx|jks)|id_(rsa|dsa|ecdsa|ed25519)|\.npmrc|\.netrc|"
                          r"\.pypirc|credentials(\.json)?)$", re.I)
_SECRET_OK = re.compile(r"\.(example|sample|template|dist)$", re.I)
_README = ("readme.md", "readme.rst", "readme.txt", "readme.markdown", "readme")
_TEST_DIRS = {"tests", "test", "__tests__", "spec", "specs"}
_TEST_FILE = re.compile(r"(^test_.*\.py$|.*_test\.(py|go)$|.*\.(test|spec)\.[cm]?[jt]sx?$)")


class ImportRefused(ValueError):
    """A refusal with a sentence for the person (HTTP 400/409)."""

    def __init__(self, message, status=400, duplicate=None):
        super().__init__(message)
        self.status = status
        self.duplicate = duplicate      # {"project_id", "project_name"} of the project that already holds it


def _int_env(name, default):
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def import_dir():
    return os.environ.get("AIWERKSTATT_IMPORT_DIR", "/import")


def editor_dir():
    return os.environ.get("AIWERKSTATT_EDITOR_DIR", "/editor")


def max_bytes():
    return _int_env("AIWERKSTATT_IMPORT_MAX_MB", 500) * 1024 * 1024


def max_files():
    return _int_env("AIWERKSTATT_IMPORT_MAX_FILES", 20000)


def roots():
    """The places a folder can be imported from. One mounted folder today; a connected machine would add its own
    entry here (same shape) without changing the callers."""
    base = import_dir()
    if base and os.path.isdir(base):
        return [{"id": "mounted", "label": "mounted", "path": os.path.realpath(base)}]
    return []


# ---------- paths ----------

def _inside(root, full):
    root = os.path.realpath(root)
    full = os.path.realpath(full)
    return full == root or full.startswith(root + os.sep)


def resolve(root_id, rel):
    """The absolute folder of a relative path below a root, or an error: never outside the root, never a symlink out."""
    root = next((r for r in roots() if r["id"] == (root_id or "mounted")), None)
    if not root:
        raise ImportRefused("There is no folder to import from. Mount one at %s (docs/project-import.md)." % import_dir())
    rel = (rel or "").replace("\\", "/").strip("/")
    if rel in ("", "."):
        rel = ""
    if any(p == ".." for p in rel.split("/")):
        raise ImportRefused("That folder is outside the import folder.")
    full = os.path.join(root["path"], rel)
    if not _inside(root["path"], full):
        raise ImportRefused("That folder is outside the import folder.")
    if not os.path.isdir(full):
        raise ImportRefused("That folder does not exist.", 404)
    return root, os.path.realpath(full), rel or "."


# ---------- recognising a project ----------

def _read(path, limit=200_000):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def _has_marker(path):
    try:
        names = set(os.listdir(path))
    except OSError:
        return False
    if ".git" in names or any(m in names for m, _ in MARKERS):
        return True
    return any(n.endswith((".csproj", ".sln")) for n in names)


def _stacks(path):
    try:
        names = set(os.listdir(path))
    except OSError:
        return []
    out = []
    for marker, stack in MARKERS:
        if marker in names and stack not in out:
            out.append(stack)
    if any(n.endswith((".csproj", ".sln")) for n in names) and ".NET" not in out:
        out.insert(0, ".NET")
    # a static index page next to a real stack is just the page of that stack
    if len(out) > 1 and "Static web" in out:
        out.remove("Static web")
    return out


def _clean_remote(url):
    """A remote address as shown to people: no credentials."""
    url = (url or "").strip()
    m = re.match(r"^(\w+://)[^/@]+@(.*)$", url)
    return (m.group(1) + m.group(2)) if m else url


def normalize_remote(url):
    """Comparable form of a repository address (host/owner/repo), so https and ssh spellings match."""
    u = _clean_remote(url).strip().lower()
    if not u:
        return ""
    m = re.match(r"^[\w.-]+@([^:/]+):(.*)$", u)
    if m:
        u = "%s/%s" % (m.group(1), m.group(2))
    u = re.sub(r"^[a-z+]+://", "", u)
    u = re.sub(r"^[^/@]*@", "", u)
    u = u.rstrip("/")
    if u.endswith(".git"):
        u = u[:-4]
    return u


def _git_remote(path):
    """origin URL read straight from .git/config (no git process runs inside a folder we do not trust)."""
    cfg = os.path.join(path, ".git", "config")
    if not os.path.isfile(cfg):
        return ""
    section = ""
    first = ""
    for line in _read(cfg, 50_000).splitlines():
        s = line.strip()
        m = re.match(r'^\[remote "([^"]+)"\]$', s)
        if m:
            section = m.group(1)
            continue
        if s.startswith("["):
            section = ""
            continue
        m = re.match(r"^url\s*=\s*(.+)$", s)
        if m and section:
            if section == "origin":
                return _clean_remote(m.group(1))
            first = first or _clean_remote(m.group(1))
    return first


def _first_paragraph(text):
    """First sentence-like paragraph of a README without headings, badges, images, HTML and link syntax."""
    lines, para = (text or "").replace("\r", "").split("\n"), []
    for raw in lines:
        s = raw.strip()
        if not s:
            if para:
                break
            continue
        if s.startswith(("#", "![", "[![", "<", "```", "---", "===", "|", ">", "=")) or re.fullmatch(r"[-*_=~ ]{3,}", s):
            if para:
                break
            continue
        para.append(s)
    out = " ".join(para)
    out = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", out)
    out = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", out)
    out = re.sub(r"[*_`]+", "", out)
    out = re.sub(r"\s+", " ", out).strip()
    if len(out) > 140:
        out = out[:139].rsplit(" ", 1)[0].rstrip(",;:. ") + "…"
    return out


def _package_info(path):
    try:
        d = json.loads(_read(os.path.join(path, "package.json"), 100_000) or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _pyproject_info(path):
    try:
        d = tomllib.loads(_read(os.path.join(path, "pyproject.toml"), 100_000))
    except (tomllib.TOMLDecodeError, ValueError):
        return {}
    return d.get("project") or (d.get("tool") or {}).get("poetry") or {}


def _tests(path, stacks):
    """(found, how to run them) from the folder names, test files near the top and the package scripts."""
    hint = ""
    pkg = _package_info(path) if "Node.js" in stacks else {}
    script = ((pkg.get("scripts") or {}).get("test") or "") if isinstance(pkg.get("scripts"), dict) else ""
    if script and "no test specified" not in script:
        hint = "npm test"
    found = bool(hint)
    try:
        top = os.listdir(path)
    except OSError:
        top = []
    for n in top:
        full = os.path.join(path, n)
        if n in _TEST_DIRS and os.path.isdir(full) and not os.path.islink(full):
            found = True
        elif _TEST_FILE.match(n):
            found = True
    if not hint and found:
        hint = {"Python": "pytest", "Go": "go test ./...", "Rust": "cargo test", "Node.js": "npm test",
                "Java": "mvn test", "Ruby": "bundle exec rake test", "PHP": "composer test"}.get(
            stacks[0] if stacks else "", "")
    return found, hint


def describe(path, name=None):
    """Everything the import list and the project card need about one folder."""
    stacks = _stacks(path)
    pkg = _package_info(path) if "Node.js" in stacks else {}
    py = _pyproject_info(path) if "Python" in stacks else {}
    readme = next((n for n in sorted(os.listdir(path)) if n.lower() in _README), "") if os.path.isdir(path) else ""
    text = _read(os.path.join(path, readme), 20_000) if readme else ""
    descr = _first_paragraph(text) or str(pkg.get("description") or py.get("description") or "").strip()[:140]
    found, hint = _tests(path, stacks)
    remote = _git_remote(path)
    return {"name": (name or os.path.basename(path.rstrip(os.sep)) or "project").strip(),
            "stack": stacks, "git": os.path.exists(os.path.join(path, ".git")), "remote": remote,
            "readme": bool(readme), "tests": found, "test_hint": hint, "descr": descr}


# ---------- search a folder tree ----------

def scan(root_id="mounted", depth=SCAN_DEPTH, limit=SCAN_LIMIT):
    """Projects below a root, as a list to tick. A found project is not searched further."""
    root, base, _ = resolve(root_id, "")
    out = []
    for dirpath, dirnames, _files in os.walk(base, followlinks=False):
        rel = os.path.relpath(dirpath, base)
        level = 0 if rel == "." else rel.count(os.sep) + 1
        if _has_marker(dirpath):
            entry = describe(dirpath)
            entry["path"] = "." if rel == "." else rel.replace(os.sep, "/")
            out.append(entry)
            dirnames[:] = []
            if len(out) >= limit:
                break
            continue
        if level >= depth:
            dirnames[:] = []
            continue
        dirnames[:] = sorted(d for d in dirnames if d not in SCAN_SKIP and not d.startswith("."))
    for e in out:
        e["root"] = root["id"]
        e["duplicate"] = find_duplicate("%s:%s" % (root["id"], e["path"]), e["remote"], e["name"])
    return out


# ---------- editor workspaces ----------

def _json_lenient(text):
    """JSON with comments and trailing commas (the workspace file format)."""
    out, i, n, instr = [], 0, len(text), False
    while i < n:
        c = text[i]
        if instr:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                instr = False
        elif c == '"':
            instr = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        else:
            out.append(c)
        i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


def _map_host_path(p, base):
    """A folder path as the editor knows it (on the person's own machine) -> the same folder below the mounted
    import folder: the longest tail of the path that exists there. A path that already lies below it is kept."""
    p = (p or "").replace("\\", "/")
    p = re.sub(r"^/?[A-Za-z]:", "", p)
    if p.startswith(base.rstrip("/") + "/") and os.path.isdir(p) and _inside(base, p):
        return os.path.realpath(p)
    parts = [x for x in p.split("/") if x]
    for i in range(len(parts)):
        cand = os.path.join(base, *parts[i:])
        if os.path.isdir(cand) and _inside(base, cand):
            return os.path.realpath(cand)
    return None


def _workspace_folders(wfile, base):
    """Folders listed in a .code-workspace file, mapped below the import folder."""
    try:
        data = _json_lenient(_read(wfile, 200_000))
    except ValueError:
        return []
    out = []
    for f in (data.get("folders") or []) if isinstance(data, dict) else []:
        p = f.get("path") if isinstance(f, dict) else None
        if not isinstance(p, str):
            continue
        full = p if os.path.isabs(p) else os.path.normpath(os.path.join(os.path.dirname(wfile), p))
        full = _map_host_path(full, base) if not (os.path.isdir(full) and _inside(base, full)) else os.path.realpath(full)
        if full:
            out.append(full)
    return out


def _file_uris(node, out):
    if isinstance(node, str):
        if node.startswith("file://"):
            out.append(node)
    elif isinstance(node, dict):
        for k, v in node.items():
            _file_uris(k, out)
            _file_uris(v, out)
    elif isinstance(node, list):
        for v in node:
            _file_uris(v, out)


def _storage_uris():
    ed = editor_dir()
    uris = []
    for rel in ("User/globalStorage/storage.json", "globalStorage/storage.json", "storage.json"):
        f = os.path.join(ed, rel)
        if os.path.isfile(f):
            try:
                _file_uris(json.loads(_read(f, 2_000_000) or "{}"), uris)
            except ValueError:
                continue
            break
    return uris


def _find_workspace_files(base, depth=SCAN_DEPTH):
    found = []
    for dirpath, dirnames, files in os.walk(base, followlinks=False):
        rel = os.path.relpath(dirpath, base)
        level = 0 if rel == "." else rel.count(os.sep) + 1
        found += [os.path.join(dirpath, f) for f in files if f.endswith(".code-workspace")]
        dirnames[:] = [] if level >= depth else sorted(d for d in dirnames if d not in SCAN_SKIP and not d.startswith("."))
    return found


def editor_workspaces(root_id="mounted"):
    """Editor workspaces and recently opened folders that exist below the import folder, as import entries."""
    root, base, _ = resolve(root_id, "")
    groups, seen = [], set()

    def entry(full, via, label):
        full = os.path.realpath(full)
        if full in seen or full == base or not _inside(base, full) or not os.path.isdir(full):
            return None
        seen.add(full)
        rel = os.path.relpath(full, base).replace(os.sep, "/")
        e = describe(full)
        e.update(path=rel, root=root["id"], via=via, workspace=label)
        e["duplicate"] = find_duplicate("%s:%s" % (root["id"], rel), e["remote"], e["name"])
        return e

    wfiles = _find_workspace_files(base)
    for uri in _storage_uris():
        path = unquote(urlsplit(uri).path)
        if path.endswith(".code-workspace"):
            mapped = _map_host_path(path, base)
            if mapped and os.path.isfile(mapped) and mapped not in wfiles:
                wfiles.append(mapped)
    for wf in sorted(set(wfiles)):
        label = os.path.basename(wf)[:-len(".code-workspace")] or "workspace"
        items = [e for e in (entry(f, "workspace", label) for f in _workspace_folders(wf, base)) if e]
        if items:
            groups.append({"label": label, "via": "workspace", "projects": items})
    recent = []
    for uri in _storage_uris():
        path = unquote(urlsplit(uri).path)
        if path.endswith(".code-workspace"):
            continue
        mapped = _map_host_path(path, base)
        e = entry(mapped, "recent", "") if mapped else None
        if e:
            recent.append(e)
    if recent:
        groups.append({"label": "", "via": "recent", "projects": recent})
    return groups


# ---------- duplicates ----------

def _dup_info(dup):
    return {"project_id": dup["project_id"], "project_name": dup["project_name"]}


def find_duplicate(source, remote, name):
    """An existing import of the same folder or the same repository blocks (``block`` true); the same project name
    only warns. ``None`` when nothing matches."""
    row = db.query_one("SELECT project_id FROM project_imports WHERE source=?", (source,))
    reason = "folder" if row else ""
    norm = normalize_remote(remote)
    if not row and norm:
        row = db.query_one("SELECT project_id FROM project_imports WHERE remote=?", (norm,))
        reason = "repository" if row else ""
    if row:
        p = engine.get_project(row["project_id"])
        if p:
            return {"project_id": p["id"], "project_name": p["name"], "reason": reason, "block": True}
    slug = engine._slug(name)
    p = engine.get_project(slug) if name else None
    if p:
        return {"project_id": p["id"], "project_name": p["name"], "reason": "name", "block": False}
    return None


# ---------- copy ----------

def _copy_tree(src, dst, byte_limit, file_limit):
    """Copy a project into ``dst`` without dependency folders, hooks, symlinks and secrets files.
    Returns (files, skipped secret file names)."""
    files = total = 0
    skipped = []
    os.makedirs(dst, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        rel = os.path.relpath(dirpath, src)
        in_git = rel == ".git" or rel.startswith(".git" + os.sep)
        dirnames[:] = sorted(d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
                             and (d not in SKIP_DIRS or in_git)
                             and not (rel == ".git" and d == "hooks"))
        target = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(target, exist_ok=True)
        for fn in sorted(filenames):
            s = os.path.join(dirpath, fn)
            if os.path.islink(s) or not os.path.isfile(s):
                continue
            if not in_git and _SECRET_FILE.match(fn) and not _SECRET_OK.search(fn):
                skipped.append(os.path.join("" if rel == "." else rel, fn).replace(os.sep, "/"))
                continue
            try:
                size = os.path.getsize(s)
            except OSError:
                continue
            files += 1
            total += size
            if files > file_limit or total > byte_limit:
                raise ImportRefused("This project is too big to import (more than %d MB or %d files). "
                                   "Remove build output and dependencies or raise AIWERKSTATT_IMPORT_MAX_MB."
                                   % (byte_limit // (1024 * 1024), file_limit))
            d = os.path.join(target, fn)
            shutil.copyfile(s, d)
            os.chmod(d, (os.stat(s).st_mode & 0o777) | 0o600)
    return files, skipped


_GIT_SAFE = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.sshCommand=false",
             "-c", "protocol.ext.allow=never"]


def _git_env(token=None, host=None):
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    if token and host:
        b64 = base64.b64encode(("x-access-token:" + token).encode()).decode()
        env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://%s/.extraheader" % host,
                    "GIT_CONFIG_VALUE_0": "AUTHORIZATION: basic " + b64})
    return env


def _run_git(args, cwd, token=None, host=None, timeout=300):
    env = _git_env(token, host)
    p = subprocess.run(["git", *_GIT_SAFE, *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "git failed").strip()
        if token:
            err = err.replace(token, "***").replace(env.get("GIT_CONFIG_VALUE_0", "\0"), "***")
        raise ImportRefused("Git could not do that: %s" % err[:300])
    return p.stdout


def _checkout_branch(workdir):
    """Work happens on its own branch, so the original history stays as it was. Best effort."""
    if not os.path.exists(os.path.join(workdir, ".git")):
        return ""
    try:
        _run_git(["checkout", "-b", BRANCH], workdir, timeout=60)
        return BRANCH
    except (ImportRefused, OSError, subprocess.SubprocessError):
        return ""


# ---------- repository by URL ----------

def validate_url(raw):
    """A clone address that is safe to hand to git: https only, no credentials inside, no address of this machine."""
    url = (raw or "").strip()
    if not url or len(url) > 300 or re.search(r"[\s\x00-\x1f]", url) or url.startswith("-"):
        raise ImportRefused("Enter the address of a Git repository, for example https://github.com/owner/name.")
    if "://" not in url:
        if re.match(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}/", url):
            url = "https://" + url
        else:
            raise ImportRefused("Enter the address of a Git repository, for example https://github.com/owner/name.")
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise ImportRefused("Only https addresses can be imported.")
    if parts.username or parts.password or "@" in parts.netloc:
        raise ImportRefused("Leave the user name and token out of the address; enter the token in its own field.")
    host = parts.hostname or ""
    if not host or not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise ImportRefused("That address has no valid host.")
    path = parts.path.strip("/")
    if not path or ".." in path.split("/"):
        raise ImportRefused("That address does not name a repository.")
    _check_host(host)
    return "https://%s%s/%s" % (host, (":%d" % parts.port) if parts.port else "", path), host, path


def _check_host(host):
    """Never an address of this machine or its network metadata; a private network address only on request."""
    allow_private = os.environ.get("AIWERKSTATT_IMPORT_ALLOW_PRIVATE", "").strip().lower() in ("1", "on", "yes", "true")
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        raise ImportRefused("That host cannot be reached.", 502)
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
            raise ImportRefused("That address points to this machine or a reserved range.")
        if ip.is_private and not allow_private:
            raise ImportRefused("That address is in a private network. Set AIWERKSTATT_IMPORT_ALLOW_PRIVATE=on to allow it.")


def clone_repo(url, token=None, protocols="https"):
    """Clone into a fresh temp folder below the workspaces. Returns (folder, clean url, repo name)."""
    clean, host, path = validate_url(url) if protocols == "https" else (url, "", os.path.basename(url.rstrip("/")))
    repo = re.sub(r"\.git$", "", path.rstrip("/").split("/")[-1]) or "project"
    os.makedirs(WORKSPACES, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".import-", dir=WORKSPACES)
    try:
        _run_git(["-c", "protocol.allow=never", "-c", "protocol.%s.allow=always" % protocols,
                  "clone", "--no-tags", "--", clean, tmp], WORKSPACES, token, host)
        _check_size(tmp)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return tmp, clean, repo


def _check_size(path):
    total = files = 0
    for dirpath, _d, names in os.walk(path, followlinks=False):
        for n in names:
            files += 1
            try:
                total += os.path.getsize(os.path.join(dirpath, n))
            except OSError:
                pass
        if files > max_files() * 2 or total > max_bytes() * 2:
            raise ImportRefused("This repository is too big to import (limit %d MB)." % (max_bytes() // (1024 * 1024)))


# ---------- making the project ----------

def _record(pid, kind, source, remote, stack, branch, skipped, user):
    db.execute("INSERT OR REPLACE INTO project_imports(project_id,kind,source,remote,stack,branch,skipped,imported_at,"
               "imported_by) VALUES(?,?,?,?,?,?,?,?,?)",
               (pid, kind, source, normalize_remote(remote), ", ".join(stack), branch, len(skipped), store.now(), user))


def _create(info, workdir, kind, source, user, provider, model, skipped, name=None, remote=None):
    """Turn a ready working copy into a project: card, files, branch, bookkeeping. ``workdir`` is moved into place."""
    stack = info["stack"]
    emoji = STACK_EMOJI.get(stack[0], "📦") if stack else "📦"
    p = engine.create_project(name or info["name"], emoji, info["descr"], user, provider=provider, model=model)
    dst = os.path.join(WORKSPACES, p["id"])
    try:
        shutil.rmtree(dst, ignore_errors=True)
        os.replace(workdir, dst)
        os.chmod(dst, 0o755)
        branch = _checkout_branch(dst)
        _record(p["id"], kind, source, info["remote"] if remote is None else remote, stack, branch, skipped, user)
    except Exception:
        engine.delete_project(p["id"])
        shutil.rmtree(dst, ignore_errors=True)
        raise
    return p, branch


def _result(p, info, branch, skipped, files=None):
    return {"project": p, "stack": info["stack"], "readme": info["readme"], "tests": info["tests"],
            "test_hint": info["test_hint"], "branch": branch, "skipped_secrets": len(skipped), "files": files}


def import_folder(root_id, rel, user, provider, model, force=False):
    """Import one folder below a root (a scan or editor-workspace entry) as a copy."""
    root, full, rel = resolve(root_id, rel)
    info = describe(full)
    if rel == "." and not info["stack"] and not info["git"]:
        raise ImportRefused("That folder does not look like a project.")
    source = "%s:%s" % (root["id"], rel)
    dup = find_duplicate(source, info["remote"], info["name"])
    if dup and dup["block"] and not force:
        raise ImportRefused("This project is already imported as “%s”." % dup["project_name"], 409, _dup_info(dup))
    tmp = tempfile.mkdtemp(prefix=".import-", dir=_ensure(WORKSPACES))
    try:
        files, skipped = _copy_tree(full, tmp, max_bytes(), max_files())
        p, branch = _create(info, tmp, "folder", source, user, provider, model, skipped)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return _result(p, info, branch, skipped, files)


def import_repo(url, user, provider, model, token=None, use_github=False, name=None, force=False, protocols="https"):
    """Import a repository by URL. A token (typed or the connected GitHub account for github.com) is used for the
    clone only and kept encrypted for later fetches of this project."""
    clean_for_dup = url if protocols != "https" else validate_url(url)[0]
    dup = find_duplicate("repo:" + normalize_remote(clean_for_dup), clean_for_dup, "")
    if dup and dup["block"] and not force:
        raise ImportRefused("This repository is already imported as “%s”." % dup["project_name"], 409, _dup_info(dup))
    token = (token or "").strip() or None
    if token is None and use_github and "github.com" in clean_for_dup:
        token = store.get_secret("github:token") or None
    folder, clean, repo = clone_repo(url, token, protocols)
    try:
        info = describe(folder, name or repo)
        info["remote"] = clean
        p, branch = _create(info, folder, "repo", "repo:" + normalize_remote(clean), user, provider, model, [],
                            name=name or repo, remote=clean)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    if token:
        try:
            store.set_secret(SECRET_PREFIX + p["id"], token)
        except Exception:   # noqa: BLE001 - an unreadable key store must not undo a finished import
            pass
    return _result(p, info, branch, [])


def _ensure(path):
    os.makedirs(path, exist_ok=True)
    return path


def import_of(pid):
    r = db.query_one("SELECT * FROM project_imports WHERE project_id=?", (pid,))
    return dict(r) if r else None
