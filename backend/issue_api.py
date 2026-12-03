"""Web wiring of the issue watch (docs/issue-watch.md): routes and the task adapter of the app.

Kept out of ``app.py`` like the release train: ``install(app, admin_required, reader, current_user)`` adds the
routes and returns the endpoints a coordinator token may read.

Rules (every route answers 404 while ``AIWERKSTATT_FIRM`` or ``AIWERKSTATT_FIRM_ISSUES`` is off):

* reading (overview, cases, one case, reporters, ledger): a signed-in admin or a coordinator token;
* every write (repos, forge token, reporters, policy, stage, task, drafts, poll now): signed-in admins only;
  approving a draft (the post) also needs a fresh confirmation (purpose ``issue.post``) while sign-in security is on.
  No token profile reaches a write, so nothing is ever posted to a forge without a human's click;
* the forge token is write-only: ``PUT`` stores it, no route returns it, the overview shows a fingerprint.
"""
import time
from functools import wraps

from flask import jsonify, request

import store as app_store
from firm import issue_watch as iw, secret_mask


def _gate(fn):
    @wraps(fn)
    def wrap(*a, **k):
        if not iw.enabled():
            return jsonify(error="Not found."), 404
        return fn(*a, **k)
    return wrap


def _call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except iw.Invalid as e:
        return jsonify(error=str(e)), 400
    except iw.NotFound as e:
        return jsonify(error=str(e)), 404
    except iw.Conflict as e:
        return jsonify(error=str(e)), 409


def _body():
    d = request.get_json(force=True, silent=True)
    return d if isinstance(d, dict) else {}


def _int(name, default, lo, hi):
    try:
        v = int(request.args.get(name, default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(v, hi))


_watch = None


def watch():
    """The app's ``IssueWatch``: real forge, tasks through the engine (the web app owns thread writes)."""
    global _watch
    if _watch is None:
        create, note = iw.engine_task_creator()
        _watch = iw.IssueWatch(iw.http_forge_for, create_task=create, add_note=note, thread_status=iw.thread_status)
    return _watch


def install(app, admin_required, reader, current_user):
    def admin_session(fn):
        @wraps(fn)
        def wrap(*a, **k):
            u = current_user()
            if u and u.get("api"):           # belt and braces: no token profile ever writes here
                return jsonify(error="Admins only."), 403
            return fn(*a, **k)
        return admin_required(wrap)

    def by():
        return current_user()["name"]

    # ---- reads
    @app.get("/api/firm/issues")
    @_gate
    @reader
    def firm_issues_get():
        repo = (request.args.get("repo") or "").strip() or None
        state = (request.args.get("state") or "").strip() or None
        stage = (request.args.get("stage") or "").strip() or None
        cases = iw.list_cases(repo=repo, state=state, stage=stage, only_open=request.args.get("open") == "1",
                              limit=_int("limit", 100, 1, iw.LIST_MAX), offset=_int("offset", 0, 0, 2 ** 31))
        for c in cases["cases"]:      # the list shows "trusted" or "new" per reporter without a second call
            rep = iw.get_reporter(c["reporter_forge"], c["reporter_id"]) if c["reporter_id"] else None
            c["reporter_trusted"] = bool(rep and rep["trusted"])
            c["reporter_alone"] = bool(rep and rep["alone"])
        return jsonify(overview={k: v for k, v in iw.overview().items() if k != "overdue_keys"},
                       repos=iw.list_repos(), tokens=iw.token_view(), policy=iw.policy(),
                       stages=list(iw.STAGES), levels=list(iw.LEVELS), footer=iw.AI_FOOTER, now=time.time(), **cases)

    @app.get("/api/firm/issues/cases/<int:cid>")
    @_gate
    @reader
    def firm_issue_case_get(cid):
        def go():
            case = iw.get_case(cid)
            rep = iw.get_reporter(case["reporter_forge"], case["reporter_id"]) if case["reporter_id"] else None
            return jsonify(case=case, reporter=rep, tasks=iw.case_tasks(cid), drafts=iw.list_drafts(cid),
                           ledger=iw.ledger(repo=case["repo_id"], number=case["number"]),
                           may_act_alone={s: iw.may_act_alone(case, s) for s in iw.POLICY_STAGES})
        return _call(go)

    @app.get("/api/firm/issues/reporters")
    @_gate
    @reader
    def firm_issue_reporters_list():
        rows = iw.list_reporters(trusted_only=request.args.get("trusted") == "1", limit=_int("limit", 100, 1, iw.LIST_MAX))
        for r in rows:
            r["ledger"] = iw.ledger_counts(r["forge"], r["user_id"])
        return jsonify(reporters=rows)

    @app.get("/api/firm/issues/ledger")
    @_gate
    @reader
    def firm_issue_ledger_list():
        try:
            uid = int(request.args["user_id"]) if request.args.get("user_id") else None
        except ValueError:
            return jsonify(error="user_id is the numeric forge id"), 400
        return jsonify(ledger=iw.ledger(forge=request.args.get("forge") or None, uid=uid,
                                        repo=request.args.get("repo") or None, limit=_int("limit", 200, 1, iw.LIST_MAX)))

    # ---- admin writes
    @app.put("/api/firm/issues/repos/<rid>")
    @_gate
    @admin_session
    def firm_issue_repo_save(rid):
        d = _body()
        if iw.repo_id(d.get("remote") or "") != rid:
            return jsonify(error="the address names another repo than the body"), 400
        return _call(lambda: jsonify(repo=iw.save_repo(d, by())))

    @app.delete("/api/firm/issues/repos/<rid>")
    @_gate
    @admin_session
    def firm_issue_repo_delete(rid):
        return _call(lambda: (iw.delete_repo(rid, by()), jsonify(ok=True))[1])

    @app.put("/api/firm/issues/forges/<forge>/token")
    @_gate
    @admin_session
    def firm_issue_token_put(forge):
        """Write-only: stores the forge token; no route ever returns it."""
        def go():
            host = iw.forge_host("https://" + forge)
            tok = iw.check_token(_body().get("token"))
            app_store.set_secret(iw.SECRET_PREFIX + host, tok)
            iw._audit(by(), "issues.token.set", host)      # never the value
            return jsonify(secret_mask.answer(tok))
        return _call(go)

    @app.delete("/api/firm/issues/forges/<forge>/token")
    @_gate
    @admin_session
    def firm_issue_token_delete(forge):
        def go():
            host = iw.forge_host("https://" + forge)
            app_store.delete_secret(iw.SECRET_PREFIX + host)
            iw._audit(by(), "issues.token.remove", host)
            return jsonify(ok=True, tokens=iw.token_view())
        return _call(go)

    @app.put("/api/firm/issues/reporters/<forge>/<int:uid>")
    @_gate
    @admin_session
    def firm_issue_reporter_set(forge, uid):
        return _call(lambda: jsonify(reporter=iw.set_reporter(forge, uid, _body(), by())))

    @app.put("/api/firm/issues/policy")
    @_gate
    @admin_session
    def firm_issue_policy_set():
        return _call(lambda: jsonify(policy=iw.set_policy(_body(), by())))

    @app.post("/api/firm/issues/cases/<int:cid>/stage")
    @_gate
    @admin_session
    def firm_issue_case_stage(cid):
        return _call(lambda: jsonify(case=iw.set_stage(cid, _body().get("stage"), by())))

    @app.post("/api/firm/issues/cases/<int:cid>/task")
    @_gate
    @admin_session
    def firm_issue_case_task(cid):
        d = _body()
        return _call(lambda: jsonify(watch().file_task(cid, d.get("title"), d.get("text"), by())))

    @app.post("/api/firm/issues/cases/<int:cid>/drafts")
    @_gate
    @admin_session
    def firm_issue_draft_create(cid):
        d = _body()
        return _call(lambda: jsonify(draft=watch().create_draft(cid, d.get("stage"), d.get("body"), by(),
                                                                action=d.get("action") or "comment")))

    @app.post("/api/firm/issues/drafts/<int:did>/decide")
    @_gate
    @admin_session
    def firm_issue_draft_decide(did):
        d = _body()
        if not isinstance(d.get("approve"), bool):
            return jsonify(error="approve must be true or false"), 400
        return _call(lambda: jsonify(draft=watch().decide_draft(did, d["approve"], by())))

    @app.post("/api/firm/issues/repos/<rid>/poll")
    @_gate
    @admin_session
    def firm_issue_repo_poll(rid):
        """Read this repo now (``{"reconcile": true}`` = full re-read of the ledger)."""
        d = _body()
        return _call(lambda: jsonify(result=watch().poll_repo(rid, reconcile=bool(d.get("reconcile")))))

    return ("firm_issues_get", "firm_issue_case_get", "firm_issue_reporters_list", "firm_issue_ledger_list")
