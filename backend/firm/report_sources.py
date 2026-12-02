"""The built-in sections of the night report (entry N1). Each one is optional: a source whose area is switched off,
whose module or table is missing, or that has nothing to look at simply returns ``None`` and its section is left out.
Later plan entries (issue watch, chief questions, plans) register their own section with
``night_report.register_section``; nothing here depends on them.

Sections, in report order: tasks, releases, issues, updates, quota, health (heals and stalls), questions (open questions),
decisions (decisions due), notices (level C messages and the level D counters).
"""


from . import notify, register, store, switches


def _m(code, text, **params):
    return {"code": code, "params": params, "text": text}


def _iso(ts):
    return store.iso(ts)


def tasks(ctx):
    import db
    since = _iso(ctx["since"])
    rows = db.query_all("SELECT t.id, t.status, t.error, th.title AS title FROM tasks t LEFT JOIN threads th "
                        "ON th.id=t.thread_id WHERE t.finished_at>=? OR t.status IN ('queued','running','retrying','waiting')",
                        (since,))
    n = {}
    for r in rows:
        n[r["status"]] = n.get(r["status"], 0) + 1
    if not n:
        return {"summary": _m("tasks.none", "No task activity."), "items": []}
    items = [{"level": "attention", "ref": "task:%d" % r["id"],
              **_m("tasks.failed", "Task #%d failed: %s" % (r["id"], (r["title"] or "untitled")[:80]),
                   id=r["id"], title=(r["title"] or "")[:80])}
             for r in rows if r["status"] == "failed"]
    done, failed = n.get("done", 0), n.get("failed", 0)
    open_n = sum(n.get(k, 0) for k in ("queued", "running", "retrying", "waiting"))
    return {"summary": _m("tasks.summary", "%d done, %d failed, %d open." % (done, failed, open_n),
                          done=done, failed=failed, open=open_n), "items": items}


def releases(ctx):
    from . import release_train
    if not release_train.enabled():
        return None
    since = _iso(ctx["since"])
    rows = [t for t in release_train.list_trains(limit=100)
            if t["state"] in release_train.OPEN or (t.get("finished") or "") >= since]
    if not rows:
        return {"summary": _m("releases.none", "No release activity."), "items": []}
    items = []
    for t in rows:
        label = "%s %s" % (t["repo_id"], t.get("version") or "").strip()
        if t["state"] in ("red", "failed"):
            items.append({"level": "attention", "ref": "train:%d" % t["id"],
                          **_m("releases.red", "%s: release gate %s" % (label, t["state"]), repo=t["repo_id"],
                               version=t.get("version") or "", state=t["state"])})
        elif t["state"] in release_train.OPEN:
            stalled = t.get("stall_state") not in (None, "", "ok")
            items.append({"level": "attention" if stalled else "info", "ref": "train:%d" % t["id"],
                          **_m("releases.open", "%s: %s%s" % (label, t["state"], " (stuck)" if stalled else ""),
                               repo=t["repo_id"], version=t.get("version") or "", state=t["state"], stuck=stalled)})
        else:
            items.append({"level": "info", "ref": "train:%d" % t["id"],
                          **_m("releases.done", "%s: %s" % (label, t["state"]), repo=t["repo_id"],
                               version=t.get("version") or "", state=t["state"])})
    pub = sum(1 for t in rows if t["state"] == "published")
    bad = sum(1 for t in rows if t["state"] in ("red", "failed"))
    return {"summary": _m("releases.summary", "%d published, %d red or failed, %d running." %
                          (pub, bad, sum(1 for t in rows if t["state"] in release_train.OPEN)),
                          published=pub, red=bad, open=sum(1 for t in rows if t["state"] in release_train.OPEN)),
            "items": items}


def updates(ctx):
    from . import update_watch
    if not switches.enabled("update_watch"):
        return None
    view = update_watch.view(ctx["now"])
    if not view:
        return None
    items, ready = [], 0
    for it in view:
        name = it["name"] or it["key"]
        if it["state"] in ("ready", "maturing", "blocked"):
            ready += it["state"] == "ready"
            items.append({"level": "attention" if it["state"] in ("ready", "blocked") else "info",
                          "ref": "watch:%s" % it["key"],
                          **_m("updates.%s" % it["state"], "%s: update %s" % (name, it["state"]), name=name)})
        elif it["state"] in ("error", "rolling_back", "failed") or it["check"]["error"]:
            items.append({"level": "attention", "ref": "watch:%s" % it["key"],
                          **_m("updates.error", "%s: update check problem" % name, name=name)})
    return {"summary": _m("updates.summary", "%d watched, %d with an update ready." % (len(view), ready),
                          watched=len(view), ready=ready), "items": items}


def quota(ctx):
    import quota_accounts
    if not switches.enabled("quota"):
        return None
    data = quota_accounts.view_all(ctx["now"])
    if not data["accounts"]:
        return None
    items = []
    for a in data["accounts"]:
        w = a["week"]
        if w["actual_pct"] is None:
            continue
        over = w["gap_pct"] is not None and w["gap_pct"] > 5
        items.append({"level": "attention" if over else "info", "ref": "quota:%s" % a["id"],
                      **_m("quota.account", "%s: %.0f%% used%s" % (
                          a["name"], w["actual_pct"],
                          (", target %.0f%%" % w["target_pct"]) if w["target_pct"] is not None else ""),
                           name=a["name"], used=round(w["actual_pct"]),
                           target=round(w["target_pct"]) if w["target_pct"] is not None else None, over=over)})
    return {"summary": _m("quota.summary", "%d accounts." % len(data["accounts"]), n=len(data["accounts"])),
            "items": items}


def health(ctx):
    if not switches.enabled("register"):
        return None
    rows = register.entries(ctx["now"])
    if not rows:
        return None
    bad = [r for r in rows if (r["state"] == "error" or r["stale"]) and not r["off"]]
    items = [{"level": "attention", "ref": "service:%s" % r["name"],
              **_m("health.stale" if r["stale"] else "health.error",
                   "%s: %s" % (r["title"] or r["name"], "overdue" if r["stale"] else (r["detail"] or "error")[:120]),
                   name=r["title"] or r["name"])} for r in bad]
    items += [{"level": "info", "ref": "service:%s" % r["name"],
               **_m("health.off", "%s is switched off" % (r["title"] or r["name"]), name=r["title"] or r["name"])}
              for r in rows if r["off"]]
    return {"summary": _m("health.summary", "%d services, %d with a problem." % (len(rows), len(bad)),
                          services=len(rows), problems=len(bad)), "items": items}


def questions(ctx):
    from . import book
    if not book.enabled():
        return None
    rows = book.list_requests(state="waiting_for_human", limit=50)["requests"]
    if not rows:
        return None
    return {"summary": _m("questions.summary", "%d waiting for a person." % len(rows), n=len(rows)),
            "items": [{"level": "attention", "ref": "request:%d" % r["id"],
                       **_m("questions.waiting", "Request #%d waits: %s" % (r["id"], (r["waiting_for"] or r["quote"])[:100]),
                            id=r["id"], what=(r["waiting_for"] or r["quote"])[:100])} for r in rows]}


def issues(ctx):
    """Issue watch: overdue answers first, then cases that need a person and drafts waiting for a click."""
    from . import issue_watch
    if not issue_watch.enabled():
        return None
    o = issue_watch.overview()
    if not o["repos"]:
        return None
    items = [{"level": "overdue", "ref": "issue:%s" % k, **_m("issues.overdue", "Answer overdue: %s" % k, key=k)}
             for k in o["overdue_keys"]]
    if o["human_required"]:
        items.append({"level": "attention", "ref": "issues:human",
                      **_m("issues.human", "%d open cases need a person." % o["human_required"], n=o["human_required"])})
    if o["drafts_pending"]:
        items.append({"level": "attention", "ref": "issues:drafts",
                      **_m("issues.drafts", "%d replies wait for a click." % o["drafts_pending"], n=o["drafts_pending"])})
    return {"summary": _m("issues.summary", "%d open, %d overdue, %d tasks open." % (o["open"], o["overdue"], o["tasks_open"]),
                          open=o["open"], overdue=o["overdue"], tasks=o["tasks_open"]), "items": items}


def decisions(ctx):
    from . import book
    if not book.enabled():
        return None
    due = book.due_requests(ctx["now"])
    if not due:
        return None
    return {"summary": _m("decisions.summary", "%d overdue." % len(due), n=len(due)),
            "items": [{"level": "overdue", "ref": "request:%d" % r["id"],
                       **_m("decisions.due.%s" % reason, "Request #%d is overdue (%s): %s" % (
                           r["id"], reason.replace("_", " "), r["quote"][:90]),
                            id=r["id"], quote=r["quote"][:90])} for r, reason in due]}


def notices(ctx):
    if not notify.enabled():
        return None
    got = notify.since(ctx["since"])
    if not got["notices"] and not got["counted"]:
        return None
    items = [{"level": "info", "ref": "notice:%d" % int(n["created_ts"]) + n["title"],
              **_m("notices.item", "%s%s" % ("[%s] " % n["source"] if n["source"] else "", n["title"]),
                   source=n["source"], title=n["title"])} for n in got["notices"]]
    total = sum(got["counted"].values())
    return {"summary": _m("notices.summary", "%d notes, %d counted events." % (len(items), total),
                          notes=len(items), counted=total), "items": items}


SECTIONS = (
    ("tasks", "Tasks", 10, tasks), ("releases", "Releases", 20, releases),
    ("issues", "Issues", 30, issues), ("updates", "Updates", 40, updates),
    ("quota", "Quota", 50, quota), ("health", "Heals and stalls", 60, health),
    ("questions", "Open questions", 70, questions), ("decisions", "Decisions due", 80, decisions),
    ("notices", "Other notices", 90, notices),
)


def install(register_section):
    for key, title, order, fn in SECTIONS:
        register_section(key, title, order, fn)
