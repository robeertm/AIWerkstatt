"""Take your data with you: projects, tasks and settings as one file, restored into a fresh installation.

The export is a zip (format ``aiwerkstatt-data/1``)::

    manifest.json        format, app version, time, counts, SHA-256 of every other member
    manifest.sha256      SHA-256 of manifest.json (a damaged file is refused, nothing is imported)
    data/<table>.jsonl   projects, tasks, messages and their bookkeeping
    settings.json        the app settings named below
    workspaces/<id>/...  the project files
    snapshots/<id>/...   the state before an unreviewed task, so that the review gate keeps working

Never in the file: provider keys, tokens, PINs and passwords, passkeys, sessions, the key file. Secret-looking files
(``.env``, key files, credentials) and files in which the leak scanner finds a real key are left out and listed;
message texts are washed. Git history inside a project folder is copied as it is. Not covered: the company records
(knowledge has its own export; plans, issue watch and the decision register stay where they are), deployed containers
and the agents' own session memory.

The import only ever ADDS: a project whose id or folder already exists is skipped, nothing is overwritten. Tasks that
had not finished come back as failed, so nothing starts by itself. docs/data-transfer.md.
"""
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import time
import zipfile

from flask import abort, jsonify, request, send_file

import config
import db
import engine
import orchestrator
import pool_slots
import project_import
import providers
import publish
import review
import store
import update_settings
from firm import audit as firm_audit, switches as firm_switches, tiers as firm_tiers, wash
from scrub import scan

FORMAT = "aiwerkstatt-data/1"
# SQL column lists are read from the database; these are the tables, in the order they are restored
TABLES = ("projects", "threads", "tasks", "events", "thread_seen", "pubmeta", "project_imports", "model_usage",
          "auto_decision")
NOT_FINISHED = ("queued", "running", "retrying", "waiting")
NOTE_NOT_FINISHED = "not finished when the data was exported"
PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
FILE_ID = re.compile(r"^[a-f0-9]{32}$")
KEEP_SECONDS = 3600
MANIFEST_MAX = 64 * 1024 * 1024
TABLE_MAX = 512 * 1024 * 1024

_one_at_a_time = threading.Lock()


class Refused(ValueError):
    """A request or file the user can fix; the message is safe to show."""

    def __init__(self, message, code="bad_file"):
        super().__init__(message)
        self.code = code


def max_bytes():
    try:
        return max(1, int(os.environ.get("AIWERKSTATT_DATA_MAX_MB", "2048"))) * 1024 * 1024
    except ValueError:
        return 2048 * 1024 * 1024


def _dir():
    d = os.path.join(config.DATA, "transfer")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def _sweep(now=None):
    """Remove files older than an hour (an export holds the whole history)."""
    now = now or time.time()
    for name in os.listdir(_dir()):
        path = os.path.join(_dir(), name)
        try:
            if now - os.path.getmtime(path) > KEEP_SECONDS:
                shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        except OSError:
            pass


def _path(file_id, kind):
    if not FILE_ID.match(file_id or ""):
        raise Refused("That file is gone. Start again.", "gone")
    p = os.path.join(_dir(), "%s-%s.zip" % (kind, file_id))
    if not os.path.isfile(p):
        raise Refused("That file is gone. Start again.", "gone")
    return p


# ---------- what goes in ----------

class _Keys:
    """The leak scanner's blocking rules: decides which project files stay behind."""

    def __init__(self):
        rules = scan.load_rules()
        self.rules = [rx for _n, severity, rx in rules["rules"] if severity == "block"]

    def in_file(self, path, name):
        if project_import._SECRET_FILE.match(name) and not project_import._SECRET_OK.search(name):
            return True
        try:
            if os.path.getsize(path) > scan._MAX_BYTES:
                return False
            with open(path, "rb") as f:
                raw = f.read()
        except OSError:
            return False
        if b"\x00" in raw[:8192]:
            return False
        text = raw.decode("utf-8", errors="replace")
        return any(rx.search(line) for line in text.splitlines() for rx in self.rules)


_URL_USER = re.compile(r"(?<=://)[^/\s@\"']+@")


def _git_config(text):
    """``.git/config`` without sign-in data in addresses and without settings that start a program."""
    out = []
    for line in text.splitlines():
        key = line.split("=", 1)[0].strip().lower()
        if key in ("fsmonitor", "hookspath", "sshcommand", "askpass", "helper", "extraheader", "pager", "editor",
                   "gitproxy", "uploadpack", "receivepack", "clean", "smudge", "process", "textconv", "command",
                   "external", "driver", "program", "path") or line.strip().lower().startswith("[include"):
            continue
        out.append(_URL_USER.sub("", line))
    return "\n".join(out) + "\n"


def _walk(root):
    """(relative posix path, full path) of every regular file worth keeping; no links, dependency folders or hooks."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel = os.path.relpath(dirpath, root).replace(os.sep, "/")
        parts = [] if rel == "." else rel.split("/")
        in_git = ".git" in parts
        dirnames[:] = sorted(d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
                             and (in_git or d not in project_import.SKIP_DIRS)
                             and not (parts[-1:] == [".git"] and d == "hooks"))
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            try:
                if not stat.S_ISREG(os.lstat(full).st_mode):
                    continue
            except OSError:
                continue
            yield "/".join(parts + [fn]), full


def _add(z, files, name, data):
    z.writestr(name, data)
    files[name] = hashlib.sha256(data).hexdigest()


def _add_tree(z, files, prefix, root, keys, left_out, budget):
    n = 0
    for rel, full in _walk(root):
        parts = rel.split("/")
        name = parts[-1]
        try:
            if ".git" in parts:
                if name in ("credentials", ".git-credentials"):
                    left_out.append(prefix + rel)
                    continue
                if parts[-2:] == [".git", "config"]:
                    with open(full, encoding="utf-8", errors="replace") as f:
                        _add(z, files, prefix + rel, _git_config(f.read()).encode())
                    n += 1
                    continue
            elif keys.in_file(full, name):
                left_out.append(prefix + rel)
                continue
            budget[0] -= os.path.getsize(full)
            if budget[0] < 0:
                raise Refused("The projects are larger than %d MB. Remove build output or raise "
                              "AIWERKSTATT_DATA_MAX_MB." % (max_bytes() // (1024 * 1024)), "too_big")
            h = hashlib.sha256()
            info = zipfile.ZipInfo(prefix + rel, time.localtime(max(os.path.getmtime(full), 315532800))[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | (0o755 if os.stat(full).st_mode & 0o111 else 0o644)) << 16
            with open(full, "rb") as src, z.open(info, "w", force_zip64=True) as dst:
                for block in iter(lambda: src.read(1 << 20), b""):
                    h.update(block)
                    dst.write(block)
            files[prefix + rel] = h.hexdigest()
            n += 1
        except OSError:
            left_out.append(prefix + rel)
    return n


def _wash(value):
    if isinstance(value, str):
        return wash.redact(value, strict=False)[0]
    return value


def _rows():
    """Every table, read in one go. System projects (ids starting with "_") stay behind."""
    with db._lock:
        raw = {t: [dict(r) for r in db.conn().execute("SELECT * FROM %s" % t).fetchall()] for t in TABLES}
    projects = [p for p in raw["projects"] if PROJECT_ID.match(str(p["id"]))]
    pids = {p["id"] for p in projects}
    threads = [t for t in raw["threads"] if t["project_id"] in pids]
    tids = {t["id"] for t in threads}
    out = {"projects": projects, "threads": threads}
    for name in ("tasks", "events", "thread_seen"):
        out[name] = [r for r in raw[name] if r["thread_id"] in tids]
    for name in ("pubmeta", "project_imports", "model_usage", "auto_decision"):
        out[name] = [r for r in raw[name] if r["project_id"] in pids]
    for name in out:
        out[name] = [{k: _wash(v) for k, v in r.items()} for r in out[name]]
    return out


def _settings():
    st = {"update_auto": update_settings.auto_enabled(), "pool_slots": pool_slots.stored()}
    choice = firm_switches.stored()
    st["switches"] = {"master": choice.get("master"), "areas": dict(choice.get("areas") or {})}
    st["tiers"] = []
    if firm_tiers.enabled():
        for provider, classes in firm_tiers.overrides().items():
            st["tiers"] += [{"provider": provider, "class": c, "model": r["model"], "effort": r["effort"]}
                            for c, r in classes.items()]
    return st


def _reenter():
    """Names only: what the person has to enter again on the new installation."""
    return {"providers": [s.id for s in providers.all_specs() if s.auth_modes and store.provider_connected(s.id)],
            "github": publish.github_connected(),
            "users": [{"name": u["name"], "role": u["role"]} for u in store.list_users()]}


def build(target):
    """Write the export to ``target``; returns the manifest."""
    rows = _rows()
    keys, files, left_out, budget = _Keys(), {}, [], [max_bytes()]
    n_files = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for table in TABLES:
            body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows[table])
            _add(z, files, "data/%s.jsonl" % table, body.encode())
        _add(z, files, "settings.json", json.dumps(_settings(), ensure_ascii=False).encode())
        for p in rows["projects"]:
            root = os.path.join(project_import.WORKSPACES, p["id"])
            if os.path.isdir(root) and not os.path.islink(root):
                n_files += _add_tree(z, files, "workspaces/%s/" % p["id"], root, keys, left_out, budget)
            if review.has_snapshot(p["id"]):
                _add_tree(z, files, "snapshots/%s/" % p["id"], review.snapshot_path(p["id"]), keys, left_out, budget)
        manifest = {"format": FORMAT, "version": config.VERSION, "created": store.now(),
                    "counts": {"projects": len(rows["projects"]), "tasks": len(rows["threads"]),
                               "messages": len(rows["events"]), "files": n_files},
                    "left_out": left_out, "reenter": _reenter(), "files": files}
        blob = json.dumps(manifest, ensure_ascii=False).encode()
        z.writestr("manifest.json", blob)
        z.writestr("manifest.sha256", hashlib.sha256(blob).hexdigest())
    os.chmod(target, 0o600)
    return manifest


# ---------- reading a file ----------

def _member(z, name, limit):
    try:
        info = z.getinfo(name)
    except KeyError:
        raise Refused("This is not an AIWerkstatt data file.")
    if info.file_size > limit:
        raise Refused("This file is damaged or too big.")
    return z.read(info)


def _version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3])


def _good_member(name):
    parts = name.split("/")
    if "\\" in name or "\x00" in name or any(p in ("", ".", "..") for p in parts):
        return False
    if name == "settings.json" or (parts[0] == "data" and len(parts) == 2 and name.endswith(".jsonl")):
        return True
    if parts[0] not in ("workspaces", "snapshots") or len(parts) < 3 or not PROJECT_ID.match(parts[1]):
        return False
    low = [p.lower() for p in parts[2:]]
    return not any(low[i] == ".git" and low[i + 1] == "hooks" for i in range(len(low) - 1))


def _open(path):
    """(zip, manifest) after every check that needs no project data: format, version, names and checksums."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise Refused("This is not an AIWerkstatt data file.")
    try:
        blob = _member(z, "manifest.json", MANIFEST_MAX)
        if hashlib.sha256(blob).hexdigest() != _member(z, "manifest.sha256", 200).decode("ascii", "replace").strip():
            raise Refused("The checksum does not match: the file is damaged.", "checksum")
        m = json.loads(blob)
        if m.get("format") != FORMAT:
            raise Refused("This file has another format. Update this installation first.", "format")
        if _version_tuple(m.get("version"))[:2] > _version_tuple(config.VERSION)[:2]:
            raise Refused("This file comes from a newer version (%s). Update this installation first."
                          % str(m.get("version"))[:20], "newer")
        files = m["files"]
        names = [i.filename for i in z.infolist()]
        if len(names) != len(set(names)) or set(names) != set(files) | {"manifest.json", "manifest.sha256"}:
            raise Refused("The content does not match its list: the file is damaged.", "checksum")
        if not all(_good_member(n) for n in files):
            raise Refused("The file contains an unsafe path.", "unsafe")
        if sum(i.file_size for i in z.infolist()) > max_bytes() + TABLE_MAX:
            raise Refused("The file unpacks to more than this installation accepts.", "too_big")
        for name, digest in files.items():
            h = hashlib.sha256()
            with z.open(name) as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            if h.hexdigest() != digest:
                raise Refused("The checksum does not match: the file is damaged.", "checksum")
        return z, m
    except Refused:
        z.close()
        raise
    except Exception:
        z.close()
        raise Refused("This file is damaged.")


def _table(z, name):
    raw = _member(z, "data/%s.jsonl" % name, TABLE_MAX).decode("utf-8")
    rows = [json.loads(line) for line in raw.split("\n") if line.strip()]
    if not all(isinstance(r, dict) for r in rows):
        raise Refused("This file is damaged.")
    return rows


def _conflict(pid):
    """Why a project of the file cannot be added here, or None."""
    if not PROJECT_ID.match(str(pid)):
        return "unsafe"
    if engine.get_project(pid):
        return "exists"
    for d in (os.path.join(project_import.WORKSPACES, pid), review.snapshot_path(pid)):
        if os.path.lexists(d) and not (os.path.isdir(d) and not os.listdir(d)):
            return "folder"
    return None


def preview(path):
    z, m = _open(path)
    with z:
        threads = _table(z, "threads")
        tids = {}
        for t in threads:
            tids.setdefault(t.get("project_id"), set()).add(t.get("id"))
        messages = {}
        for e in _table(z, "events"):
            messages[e.get("thread_id")] = messages.get(e.get("thread_id"), 0) + 1
        projects = []
        for p in _table(z, "projects"):
            pid = str(p.get("id"))
            mine = tids.get(p.get("id"), set())
            projects.append({"id": pid, "name": str(p.get("name") or pid), "emoji": str(p.get("emoji") or ""),
                             "tasks": len(mine), "messages": sum(messages.get(t, 0) for t in mine),
                             "files": sum(1 for n in m["files"] if n.startswith("workspaces/%s/" % pid)),
                             "skip": _conflict(pid)})
        settings = json.loads(_member(z, "settings.json", MANIFEST_MAX))
        reenter = m.get("reenter") or {}
        here = {u["name"].lower() for u in store.list_users()}
        return {"version": m.get("version"), "created": m.get("created"), "counts": m.get("counts"),
                "projects": projects, "left_out": list(m.get("left_out") or [])[:200],
                "left_out_total": len(m.get("left_out") or []),
                "reenter": {"providers": reenter.get("providers") or [], "github": bool(reenter.get("github")),
                            "users": [u["name"] for u in reenter.get("users") or []
                                      if str(u.get("name", "")).lower() not in here]},
                "settings": {"update_auto": bool(settings.get("update_auto")),
                             "pool_slots": settings.get("pool_slots"),
                             "company": (settings.get("switches") or {}).get("master"),
                             "tiers": len(settings.get("tiers") or [])}}


# ---------- restoring ----------

def _extract(z, names, prefix, into):
    for name in names:
        rel = name[len(prefix):]
        dst = os.path.join(into, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with z.open(name) as src, open(dst, "wb") as out:
            if rel.split("/")[-2:] == [".git", "config"]:
                out.write(_git_config(src.read(1 << 20).decode("utf-8", "replace")).encode())
            else:
                shutil.copyfileobj(src, out)
        os.chmod(dst, 0o755 if (z.getinfo(name).external_attr >> 16) & 0o111 else 0o644)


def _insert(c, table, row, columns):
    keys = [k for k in row if k in columns[table]]
    cur = c.execute("INSERT INTO %s(%s) VALUES(%s)" % (table, ",".join(keys), ",".join("?" * len(keys))),
                    [row[k] if not isinstance(row[k], (dict, list)) else json.dumps(row[k]) for k in keys])
    return cur.lastrowid


def _restore_project(z, members, data, project, columns):
    """One project, all or nothing. Returns (tasks, messages, files)."""
    pid = project["id"]
    ws_names = [n for n in members if n.startswith("workspaces/%s/" % pid)]
    snap_names = [n for n in members if n.startswith("snapshots/%s/" % pid)]
    threads = sorted((t for t in data["threads"] if t.get("project_id") == pid), key=lambda r: r["id"])
    old_tids = {t["id"] for t in threads}
    staging, moved = [], []
    os.makedirs(project_import.WORKSPACES, exist_ok=True)
    try:
        for names, prefix, dst in ((ws_names, "workspaces/%s/" % pid, os.path.join(project_import.WORKSPACES, pid)),
                                   (snap_names, "snapshots/%s/" % pid, review.snapshot_path(pid))):
            if not names and prefix.startswith("snapshots"):
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            tmp = tempfile.mkdtemp(prefix=".restore-", dir=os.path.dirname(dst))
            staging.append((tmp, dst))
            _extract(z, names, prefix, tmp)
            os.chmod(tmp, 0o755)
        with db._lock:
            c = db.conn()
            try:
                _insert(c, "projects", dict(project, port=engine._free_port(), live_ready=0), columns)
                tmap, kmap, emap = {}, {}, {}
                for t in threads:
                    tmap[t["id"]] = _insert(c, "threads", {k: v for k, v in dict(t, session_id="").items()
                                                           if k != "id"}, columns)
                for t in sorted((r for r in data["tasks"] if r.get("thread_id") in old_tids), key=lambda r: r["id"]):
                    row = {k: v for k, v in t.items() if k != "id"}
                    row["thread_id"] = tmap[t["thread_id"]]
                    if row.get("status") in NOT_FINISHED or (row.get("status") == "failed" and not row.get("error")):
                        row.update(status="failed", error=NOTE_NOT_FINISHED)
                    kmap[t["id"]] = _insert(c, "tasks", row, columns)
                events = sorted((r for r in data["events"] if r.get("thread_id") in old_tids), key=lambda r: r["id"])
                for e in events:
                    row = {k: v for k, v in e.items() if k != "id"}
                    row.update(thread_id=tmap[e["thread_id"]], task_id=kmap.get(e.get("task_id")))
                    emap[e["id"]] = _insert(c, "events", row, columns)
                for s in data["thread_seen"]:
                    if s.get("thread_id") in old_tids:
                        seen = max((new for old, new in emap.items() if old <= (s.get("seen_id") or 0)), default=0)
                        _insert(c, "thread_seen", dict(s, thread_id=tmap[s["thread_id"]], seen_id=seen), columns)
                for table in ("pubmeta", "project_imports", "model_usage", "auto_decision"):
                    for r in data[table]:
                        if r.get("project_id") == pid:
                            _insert(c, table, {k: v for k, v in r.items() if k != "id"}, columns)
                for tmp, dst in staging:
                    if os.path.isdir(dst):
                        os.rmdir(dst)          # only ever an empty one (_conflict)
                    os.replace(tmp, dst)
                    moved.append(dst)
                c.commit()
            except BaseException:
                c.rollback()
                raise
    except BaseException:
        for d in moved + [tmp for tmp, _d in staging]:
            shutil.rmtree(d, ignore_errors=True)
        raise
    return len(threads), len(events), len(ws_names)


def _restore_settings(st, actor):
    """Returns the names of the settings that could not be restored."""
    failed = []

    def step(name, fn):
        try:
            fn()
        except Exception:   # one unusable value never stops the rest; the page names it
            failed.append(name)

    sw = st.get("switches") or {}
    areas = {k: v for k, v in (sw.get("areas") or {}).items() if k in firm_switches.SWITCHABLE}
    if sw.get("master") or areas:
        step("company", lambda: firm_switches.store_choice(master=sw.get("master"), areas=areas, by=actor))
    step("update_auto", lambda: update_settings.set_auto(st.get("update_auto") is True))
    if st.get("pool_slots") is not None:
        step("pool_slots", lambda: pool_slots.set_active(min(st["pool_slots"], orchestrator.MAX_PARALLEL_RUNS),
                                                         orchestrator.MAX_PARALLEL_RUNS, actor))
    for r in st.get("tiers") or []:
        def tier(r=r):
            spec = providers.get_spec(str(r.get("provider")))
            firm_tiers.set_rule(spec.id, r.get("class"), r.get("model"), r.get("effort"),
                                [m.id for m in spec.models], spec.efforts, actor)
        if firm_tiers.enabled():
            step("tiers", tier)
    return sorted(set(failed))


def restore(path, actor, with_settings=True):
    z, _m = _open(path)
    with z:
        data = {t: _table(z, t) for t in TABLES}
        members = z.namelist()
        columns = {t: {r[1] for r in db.query_all("PRAGMA table_info(%s)" % t)} for t in TABLES}
        done = {"projects": 0, "tasks": 0, "messages": 0, "files": 0}
        skipped = []
        for p in data["projects"]:
            why = _conflict(p.get("id"))
            if not why:
                try:
                    t, e, f = _restore_project(z, members, data, p, columns)
                    done["projects"] += 1
                    done["tasks"] += t
                    done["messages"] += e
                    done["files"] += f
                    continue
                except RuntimeError:
                    why = "no_port"
                except Exception:
                    why = "failed"
            skipped.append({"id": str(p.get("id")), "name": str(p.get("name") or p.get("id")), "why": why})
        failed = []
        if with_settings:
            failed = _restore_settings(json.loads(_member(z, "settings.json", MANIFEST_MAX)), actor)
        return {"restored": done, "skipped": skipped, "settings_failed": failed,
                "settings": bool(with_settings)}


# ---------- web ----------

def _audit(actor, action, detail):
    try:
        firm_audit.append(actor, action, "data", detail)
    except Exception:   # the audit must never break the transfer
        pass


def install(app, admin_required, current_user):
    def guarded(fn):
        """One export or import at a time; refusals become a plain answer."""
        if not _one_at_a_time.acquire(blocking=False):
            return jsonify(error="Another export or import is running.", code="busy"), 409
        try:
            _sweep()
            return fn()
        except Refused as e:
            return jsonify(error=str(e), code=e.code), 400
        except OSError:
            return jsonify(error="Not enough space or the data folder cannot be written.", code="disk"), 507
        finally:
            _one_at_a_time.release()

    @app.post("/api/data/export")
    @admin_required
    def data_export():
        def go():
            file_id = secrets.token_hex(16)
            target = os.path.join(_dir(), "export-%s.zip" % file_id)
            try:
                m = build(target)
            except BaseException:
                if os.path.exists(target):
                    os.remove(target)
                raise
            _audit(current_user()["name"], "data.export", "%d projects" % m["counts"]["projects"])
            with open(target, "rb") as f:
                h = hashlib.sha256()
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            return jsonify(id=file_id, counts=m["counts"], version=m["version"], size=os.path.getsize(target),
                           sha256=h.hexdigest(), left_out=m["left_out"][:200], left_out_total=len(m["left_out"]))
        return guarded(go)

    @app.get("/api/data/export/<file_id>")
    @admin_required
    def data_download(file_id):
        try:
            path = _path(file_id, "export")
        except Refused:
            abort(404)
        name = "aiwerkstatt-data-%s-%s.zip" % (config.VERSION, time.strftime("%Y%m%d-%H%M"))
        resp = send_file(path, mimetype="application/zip", as_attachment=True, download_name=name)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.post("/api/data/import")
    @admin_required
    def data_upload():
        """The file as the raw body; stored and checked, nothing is changed yet."""
        def go():
            file_id = secrets.token_hex(16)
            target = os.path.join(_dir(), "import-%s.zip" % file_id)
            ok = False
            try:
                size = 0
                with open(target, "wb") as f:
                    os.chmod(target, 0o600)
                    for block in iter(lambda: request.stream.read(1 << 20), b""):
                        size += len(block)
                        if size > max_bytes() + TABLE_MAX:
                            raise Refused("The file is too big.", "too_big")
                        f.write(block)
                out = preview(target)
                ok = True
                return jsonify(id=file_id, **out)
            finally:
                if not ok and os.path.exists(target):
                    os.remove(target)
        return guarded(go)

    @app.post("/api/data/import/<file_id>")
    @admin_required
    def data_restore(file_id):
        def go():
            path = _path(file_id, "import")
            d = request.get_json(silent=True) or {}
            out = restore(path, current_user()["name"], with_settings=d.get("settings", True) is True)
            os.remove(path)
            _audit(current_user()["name"], "data.import", "%d projects" % out["restored"]["projects"])
            return jsonify(out)
        return guarded(go)
