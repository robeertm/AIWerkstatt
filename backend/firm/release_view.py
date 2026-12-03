"""The releases view (company entry R2, docs/release-view.md): what `#/releases` shows, as one washed document.

Per registered repo: the version on the default branch ("main") against the last published release ("latest"), the
Unreleased changelog entries, the running train with its stations and gate steps (green / red / running, a washed
excerpt of each step log), the reason when something is stuck, and which buttons make sense for an admin.

Two parts, kept apart on purpose:

* ``refresh`` (network, git) runs only inside the release train's tick, never in a request: it fetches the branch and
  the tags into the repo's bare mirror, reads the version and changelog at the tip and asks the forge for the latest
  release. The result is kept in memory (``Service.status``). A request for the view therefore never waits for a forge
  and never races the train for the mirror. An admin can ask for a fresh look (``request_refresh``); the tick
  does it within one beat.
* ``build`` (database and files only) assembles the document from the register, the trains and that memory.

Every text that came from outside (changelog lines, step logs, error text, forge answers) passes ``wash.clean``;
the forge token is also cut out by value. Standard library only.
"""
import os
import re
import time

from . import register, release_train as rt, store, wash

FORMAT = "releases/1"
STATUS_EVERY_S = 300           # a quiet repo is looked at every five minutes (forge rate limits are kept in mind)
ENTRIES_MAX = 14               # changelog lines shown per repo
ENTRY_CHARS = 180
LOG_LINES = 6
LOG_CHARS = 420
PIPELINE = ("frozen", "gating", "awaiting_approval", "tagging", "waiting_release", "verifying", "promoting")
STATES = ("current", "unreleased", "version_set", "unlogged", "unknown")


# ---------------------------------------------------------------- refresh (tick only)

def _clean(text, limit=300, secrets=()):
    text = "" if text is None else str(text)
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return wash.clean(text, limit=limit, multiline=False)


def entries(body):
    """Bullet lines of an Unreleased body as ``[{section, text}]`` (headings give the section, continuation lines
    are folded into the bullet before them)."""
    out, section = [], ""
    for raw in (body or "").splitlines():
        s = raw.strip()
        if not s or s.startswith("<!--"):
            continue
        if s.startswith("###"):
            section = s.lstrip("#").strip()
            continue
        if s[0] in "-*":
            out.append({"section": section, "text": s.lstrip("-* ").strip()})
        elif out and raw[:1] in (" ", "\t"):
            out[-1]["text"] += " " + s
    return out


def highest(tags, prefix):
    v = rt.released_version(tags, prefix)
    return rt.fmt_version(v) if v else None


def refresh(service, repo, now=None):
    """Look at one repo now. -> the status dict (also stored in ``service.status``). Never raises."""
    t = time.time() if now is None else now
    old = service.status.get(repo["id"]) or {}
    st = {"fetched_at": store.iso(t), "fetched": t}
    try:
        tip = service.source.fetch(repo)
        tags = service.source.tags(repo)
        vf = repo["version_files"]
        files = {}
        paths = ([vf[0]["path"]] if vf else []) + ([repo["changelog"]] if repo["changelog"] else [])
        for p in paths:
            files[p] = service.source.read_file(repo, tip, p)
        main_v = rt.read_version(vf[0], files.get(vf[0]["path"])) if vf else None
        cl = files.get(repo["changelog"]) if repo["changelog"] else None
        body, _ = rt.unreleased(cl) if cl is not None else (None, None)
        ents = entries(body)
        highest_tag = highest(tags, repo["tag_prefix"])
        latest = highest_tag
        if repo["release_kind"] in ("release", "image"):
            tag = service.forge(repo).latest_tag(repo["remote"])
            if tag:
                latest = tag[len(repo["tag_prefix"]):] if repo["tag_prefix"] and tag.startswith(repo["tag_prefix"]) else tag
        ahead = None
        if latest and hasattr(service.source, "ahead_of"):
            ahead = service.source.ahead_of(repo, repo["tag_prefix"] + latest)
        preview = None
        if vf:
            try:
                p = rt.plan_version(repo, {k: v for k, v in files.items()}, tags, "0000-00-00")
                preview = {"version": p["version"], "bump": p["bump"]}
            except rt.TrainError:
                preview = None
        mv, lv = rt.parse_version(main_v), rt.parse_version(latest)
        if has_pending(body):
            state = "unreleased"
        elif mv and lv and mv > lv:
            state = "version_set"
        elif mv and lv and mv == lv:
            state = "unlogged" if (ahead or 0) > 0 else "current"
        else:
            state = "unknown"
        st.update(
            ok=True, error="", state=state,
            main={"version": main_v, "commit": tip[:12], "ahead": ahead},
            latest={"version": latest, "tag": (repo["tag_prefix"] + latest) if latest else None,
                    "highest_tag": highest_tag,
                    "lagging": bool(highest_tag and latest and rt.parse_version(highest_tag) > rt.parse_version(latest))},
            unreleased={"count": len(ents), "shown": [dict(section=_clean(e["section"], 40),
                                                           text=_clean(e["text"], ENTRY_CHARS))
                                                      for e in ents[:ENTRIES_MAX]],
                        "more": max(0, len(ents) - ENTRIES_MAX),
                        "bump": preview["bump"] if preview else None,
                        "next_version": preview["version"] if preview else None})
    except Exception as e:   # noqa: BLE001 — a repo that cannot be read is shown as such, never hidden
        keep = {k: v for k, v in old.items() if k in ("main", "latest", "unreleased", "state")}
        st.update(keep)
        st.update(ok=False, error=_clean("%s: %s" % (type(e).__name__, e), secrets=service.secrets()),
                  state=keep.get("state", "unknown"), stale=bool(keep))
    service.status[repo["id"]] = st
    return st


def has_pending(body):
    return rt.has_entries(body)


def request_refresh(service, repo_id):
    """Ask the tick for a fresh look at one repo (it runs within one beat)."""
    service.status_wanted.add(repo_id)


def refresh_due(service, now=None):
    """Called by the tick: refresh the repos whose look is older than ``STATUS_EVERY_S`` or was asked for."""
    t = time.time() if now is None else now
    wanted = set(service.status_wanted)
    for repo in rt.list_repos():
        if not repo["enabled"]:
            service.status.pop(repo["id"], None)
            continue
        old = service.status.get(repo["id"])
        due = repo["id"] in wanted or not old or t - old.get("fetched", 0) >= STATUS_EVERY_S
        if due:
            refresh(service, repo, t)
            service.status_wanted.discard(repo["id"])


# ---------------------------------------------------------------- the document

def _excerpt(train_id, nr, secrets):
    path = os.path.join(rt.train_dir(train_id), "step-%d.log" % nr)
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 4000))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    lines = [ln for ln in text.splitlines() if ln.strip()][-LOG_LINES:]
    return wash.clean("\n".join(lines), limit=LOG_CHARS) or None


def _steps(train, secrets):
    out = []
    for s in (train.get("gate") or {}).get("steps") or []:
        status = s.get("status", "waiting")
        out.append({"nr": s.get("nr"), "kind": s.get("kind"), "title": _clean(s.get("title") or s.get("kind"), 120),
                    "status": {"waiting": "waiting", "running": "running", "green": "green", "red": "red",
                               "after_publish": "after_publish"}.get(status, "waiting"),
                    "detail": _clean(s.get("detail"), 300), "seconds": s.get("seconds"),
                    "log": _excerpt(train["id"], s["nr"], secrets) if s.get("nr") is not None else None})
    return out


def _pipeline(train):
    state = train["state"]
    if state == "published":
        return [{"id": p, "status": "done"} for p in PIPELINE]
    # the last station a closed train reached is the one it stopped in
    at = PIPELINE.index(state) if state in PIPELINE else None
    if at is None:
        reached = {"red": "gating"}.get(state)
        if reached is None:
            reached = "gating" if train.get("gate_hash") and not train.get("approved_at") else \
                      "verifying" if train.get("verify") else "tagging" if train.get("approved_at") else "frozen"
        at = PIPELINE.index(reached)
        bad = True
    else:
        bad = False
    out = []
    for i, p in enumerate(PIPELINE):
        if i < at:
            out.append({"id": p, "status": "done"})
        elif i == at:
            out.append({"id": p, "status": "failed" if bad and state != "cancelled" else
                        "stopped" if bad else "current"})
        else:
            out.append({"id": p, "status": "pending"})
    return out


def _train_doc(train, repo, now, secrets, full):
    doc = {"id": train["id"], "state": train["state"], "open": train["state"] in rt.OPEN,
           "version": train.get("version"), "tag": train.get("tag"),
           "commit": (train.get("commit") or "")[:12] or None, "created": train["created"],
           "finished": train.get("finished"), "created_by": train["created_by"],
           "since": store.iso(train["state_since"]),
           "hours": round(max(0.0, now - train["state_since"]) / 3600.0, 1) if train["state"] in rt.OPEN else None,
           "stalled": train["state"] in rt.OPEN and train.get("stall_state") == train["state"],
           "error": _clean(train.get("error"), 400), "release_url": _clean(train.get("release_url"), 200)}
    if full:
        doc["pipeline"] = _pipeline(train)
        doc["steps"] = _steps(train, secrets)
        v = train.get("verify") or {}
        doc["verify"] = [{"what": _clean(c.get("what"), 120), "ok": bool(c.get("ok")), "detail": _clean(c.get("detail"), 200)}
                         for c in (v.get("checks") or [])]
        doc["bump"] = (train.get("gate") or {}).get("bump")
        if train["state"] == "awaiting_approval" and train.get("commit"):
            doc["phrase"] = "%s@%s %s" % (train["repo_id"], train["commit"][:12], train["tag"])
    return doc


def blocker(repo, open_t, last_t, status, paused, now):
    """Why does this repo not move? -> {code, detail, since, hours, on_it} or None. ``on_it`` names who has to act."""
    def b(code, detail="", since=None, on_it=None):
        hours = round(max(0.0, now - since) / 3600.0, 1) if isinstance(since, (int, float)) else None
        return {"code": code, "detail": _clean(detail, 300), "hours": hours, "on_it": on_it}

    if not repo["enabled"]:
        return b("disabled", on_it="admin")
    if repo["release_kind"] == "none":
        return b("kind_none", on_it="admin")
    if paused:
        return b("paused", on_it="admin")
    if open_t:
        s = open_t["state"]
        since = open_t["state_since"]
        if open_t.get("stall_state") == s:
            return b("stalled", "%s: %s" % (s, open_t.get("error") or ""), since, "admin")
        if s == "awaiting_approval":
            return b("approval", "", since, "admin")
        if s == "gating":
            for st in (open_t.get("gate") or {}).get("steps") or []:
                if st.get("status") == "waiting" and "no container runtime" in (st.get("detail") or ""):
                    return b("no_runtime", st.get("detail"), since, "admin")
            return None
        if s == "waiting_release" and open_t.get("error"):
            return b("waiting_assets", open_t["error"], since, "ci" if repo["release_by"] == "ci" else "forge")
        if open_t.get("error") and s != "frozen":
            return b("retrying", open_t["error"], since, "train")
        return None
    if last_t and last_t["state"] in ("red", "failed") and (not status or status.get("state") != "current"):
        code = "red" if last_t["state"] == "red" else "failed"
        return b(code, last_t.get("error"), last_t["state_since"], "admin")
    if status and not status.get("ok", True):
        return b("forge_error", status.get("error"), status.get("fetched"), "admin")
    return None


def build(service, user, secrets=(), now=None):
    """The whole `#/releases` document. ``user``: the signed-in user dict, or one with ``api`` for a token."""
    t = time.time() if now is None else now
    is_admin = bool(user) and not user.get("api") and user.get("role") == "admin"
    paused = register.is_off(rt.SERVICE)
    repos = []
    for repo in rt.list_repos():
        open_t = rt.open_train(repo["id"])
        recent = rt.list_trains(repo["id"], 1)
        last_t = recent[0] if recent else None
        st = service.status.get(repo["id"])
        shown = open_t or last_t
        status = None
        if st:
            status = {k: v for k, v in st.items() if k != "fetched"}
            status["age_s"] = int(max(0, t - st.get("fetched", t)))
        can_start = is_admin and repo["enabled"] and repo["release_kind"] != "none" and not open_t
        repos.append({
            "id": repo["id"], "name": repo["name"], "remote": repo["remote"], "project": repo["project_id"] or None,
            "kind": repo["release_kind"], "branch": repo["default_branch"], "enabled": repo["enabled"],
            "approval": repo["approval"], "release_by": repo["release_by"],
            "status": status, "refreshing": repo["id"] in service.status_wanted,
            "train": _train_doc(shown, repo, t, secrets, True) if shown else None,
            "blocker": blocker(repo, open_t, last_t, st, paused, t),
            "actions": {"start": bool(can_start), "refresh": is_admin,
                        "cancel": bool(is_admin and open_t),
                        "approve": bool(is_admin and open_t and open_t["state"] == "awaiting_approval")},
        })
    return {"format": FORMAT, "generated": store.iso(t), "paused": paused, "can_write": is_admin,
            "stations": list(PIPELINE), "repos": repos}
