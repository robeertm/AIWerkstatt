"""Web wiring of the Chief runtime (company entry C1, docs/chief-runtime.md). The logic lives in ``firm.chief``.

``install(app, admin_required, current_user, orch_ref)`` adds the routes and hands the executor to ``firm.chief``.
Every route answers 404 while ``AIWERKSTATT_FIRM`` or ``AIWERKSTATT_FIRM_CHIEF`` is off.

Two kinds of callers:

* the **Chief token** (profile ``chief``, delivered as a file into the Chief's run): status, act, propose, ask, read
  knowledge, propose decisions and requests, draft an answer on an issue case (entry I2: a draft only, a person
  approves every post; the Chief never posts and never closes on its own). These routes refuse signed-in people (403): people act directly.
  With the kill switch ``OFF-chief`` every write answers 503.
* **signed-in admins**: read the Chief (status, proposals, questions), switch the mode (fresh confirmation
  ``chief.mode``), decide proposals, answer questions, write a message to the Chief.

What the Chief can never reach is not listed here at all: release, publish, plan approval, settings, users, providers,
secrets, update. ``CHIEF_TOKEN_ROUTES`` is the complete positive list the token profile adds to ``app.API_ENDPOINTS``.
"""
import os
from functools import wraps

from flask import jsonify, request

from firm import book as firm_book, chat, chief, chief_events, chief_work, events as firm_events, switches

# routes of this module the Chief token may call (the profile adds the read routes of other modules in app.py)
CHIEF_TOKEN_READS = ("chief_status", "chief_knowledge_search", "chief_knowledge_show", "chief_tiers")
CHIEF_TOKEN_WRITES = ("chief_act", "chief_propose", "chief_ask", "chief_book_propose", "chief_handover",
                      "chief_issue_draft", "chief_accept")
CHIEF_TOKEN_ROUTES = CHIEF_TOKEN_READS + CHIEF_TOKEN_WRITES
ADMIN_READS = ("chief_get",)
ADMIN_WRITES = ("chief_mode_set", "chief_proposal_decide", "chief_question_answer", "chief_message")


def _gate(fn):
    @wraps(fn)
    def wrap(*a, **k):
        if not chief.enabled():
            return jsonify(error="Not found."), 404
        return fn(*a, **k)
    return wrap


def _call(fn):
    try:
        return fn()
    except chief.Stopped as e:
        return jsonify(error=str(e), stopped=True), 503
    except (chief.Invalid, chief.Refused, chief.Conflict, chief.NotFound) as e:
        return jsonify(error=str(e)), e.status
    except (chief_events.Invalid, chief_events.Refused) as e:
        return jsonify(error=str(e)), e.status
    except (firm_book.Invalid, chief_work.Invalid) as e:
        return jsonify(error=str(e)), 400
    except firm_book.Conflict as e:
        return jsonify(error=str(e)), 409


def _body():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else None


def resolve_tier(project, payload):
    """(model, effort, class) for a task of the Chief. An explicit model/effort wins; a class of the tier policy
    (trivial … critical) is resolved for the project's provider (the admin's rules, else the built-in ladder of auto
    mode). Without either, the project's own setting decides (None, None)."""
    model, effort, cls = payload.get("model"), payload.get("effort"), payload.get("class") or ""
    if model or not cls:
        return model, effort, cls
    try:
        import automode               # noqa: PLC0415
        import providers              # noqa: PLC0415
        from firm import tiers        # noqa: PLC0415
        spec = providers.get_spec(project["provider"])
        if not spec:
            return None, effort, cls
        models = [m.id for m in spec.models if m.id != automode.AUTO_MODEL]
        m, e, _src = tiers.pick(spec.id, cls, automode.default_policy(spec.id), models, list(spec.efforts))
        return (m or None), (effort or e or None), cls
    except Exception:   # noqa: BLE001 - an unreadable policy never blocks a task; the project setting decides
        return None, effort, cls


def make_executor(engine, db, queue_priority, orch_ref):
    """The one place that really files a task, a follow-up or a priority change for the Chief (direct in leading mode,
    or after a person approved the proposal). ``by`` is ``chief:<token>`` or the approving admin.

    Projects on ``AIWERKSTATT_API_BLOCKLIST`` or on the chain exclusion list are closed to the Chief: it can neither
    read them through its token nor file, continue, stop or reorder work there (security review A1)."""
    def closed(pid):
        pid = str(pid or "")
        if pid.startswith("_"):
            return True
        block = {x.strip() for x in os.environ.get("AIWERKSTATT_API_BLOCKLIST", "").split(",") if x.strip()}
        if pid in block:
            return True
        try:
            from firm import plans as _plans
            return pid.lower() in {str(x).lower() for x in (_plans.excluded() or ())}
        except Exception:   # noqa: BLE001 - an unreadable exclusion list never opens a project, the blocklist still holds
            return False

    def thread_project(tid):
        th = db.query_one("SELECT project_id FROM threads WHERE id=?", (tid,))
        if not th or closed(th["project_id"]):
            raise chief.Invalid("no task %s" % tid)
        return th["project_id"]

    def execute(action, payload, by):
        if action == "task":
            p = engine.get_project(payload["project"])
            if not p or closed(p["id"]):
                raise chief.Invalid("no project %s" % payload["project"])
            model, effort, tier = resolve_tier(p, payload)
            res = engine.create_thread(p, payload["title"], payload["text"] + chief.TASK_FOOTER, chief.AUTHOR, model=model,
                                       effort=effort, origin=chief.ORIGIN, profile=engine.COORDINATOR)
            out = {"thread": int(res["thread_id"]), "project": p["id"]}
            out.update({k: v for k, v in (("model", model), ("effort", effort), ("tier", tier)) if v})
            return out
        if action == "stop":
            pid = thread_project(payload["thread"])
            engine.enqueue_stop(engine.get_project(pid), payload["thread"],
                                note="⏹️ stopped by the Chief: %s" % payload["reason"])
            return {"thread": payload["thread"], "project": pid, "stopped": True}
        if action == "followup":
            pid = thread_project(payload["thread"])
            task = engine.create_comment(engine.get_project(pid), payload["thread"], payload["text"],
                                         chief.AUTHOR, origin=chief.ORIGIN)
            return {"thread": payload["thread"], "task": task}
        if action == "priority":
            thread_project(payload["thread"])
            o = orch_ref()
            try:
                res = queue_priority.change(o.PRIORITY_FILE, o.TASK_QUEUE, payload["thread"], payload["action"],
                                            str(by), position=payload.get("position"))
            except ValueError as e:
                raise chief.Invalid(str(e))
            except LookupError as e:
                raise chief.Conflict(str(e))
            return {"thread": payload["thread"], "action": payload["action"], "after": res.get("after")}
        if action == "lesson":
            # only after an admin approved the proposal (``chief.decide``); ``chief.act`` does not know this action
            return chief_events.save_lesson(payload, by)
        raise chief.Invalid("unknown action")
    return execute


def install(app, admin_required, current_user, executor, alive_fn=None, model_fn=None, status_fn=None, slots_fn=None,
            brake_fn=None, tiers_fn=None):
    """``status_fn(thread) -> live state`` (acceptance), ``slots_fn() -> chief_work.slots(...)`` (who works on what, for
    ``aiw status``), ``brake_fn(action, payload) -> reason|None`` (quota brake), ``tiers_fn(project|None) -> policy``."""
    chief.set_executor(executor)
    chief.set_brake_check(brake_fn)

    def token_only(fn):
        """The Chief token only; people act directly and get 403 here."""
        @wraps(fn)
        def wrap(*a, **k):
            u = current_user()
            if not u:
                return jsonify(error="Please sign in.", need_login=True), 401
            if not (u.get("api") and u.get("profile") == "chief"):
                return jsonify(error="Only the Chief token calls this; people act directly."), 403
            return fn(*a, **k)
        return wrap

    def chief_or_admin(fn):
        @wraps(fn)
        def wrap(*a, **k):
            u = current_user()
            if not u:
                return jsonify(error="Please sign in.", need_login=True), 401
            if not ((u.get("api") and u.get("profile") == "chief") or (not u.get("api") and u.get("role") == "admin")):
                return jsonify(error="Admins only."), 403
            return fn(*a, **k)
        return wrap

    def admin_session(fn):
        @wraps(fn)
        def wrap(*a, **k):
            u = current_user()
            if u and u.get("api"):
                return jsonify(error="Admins only."), 403
            return fn(*a, **k)
        return admin_required(wrap)

    def by():
        u = current_user()
        return ("chief:%s" % u["service"]) if u.get("api") else u["name"]

    def live():
        return bool(alive_fn and alive_fn())

    # ---- the Chief token (and admins for the status)
    @app.get("/api/firm/chief/status")
    @_gate
    @chief_or_admin
    def chief_status():
        out = chief.status(alive=live())
        if slots_fn:
            try:
                out["slots"] = slots_fn()
            except Exception:   # noqa: BLE001 - the status never fails on the pool view
                out["slots"] = None
        return jsonify(out)

    @app.post("/api/firm/chief/accept")
    @_gate
    @token_only
    def chief_accept():
        """``{"thread": n, "note": "what was checked"}``: the Chief accepts a finished task. A record in every mode
        (it changes no work); the chat shows it under the message the task was made for."""
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400

        def go():
            chief.check_live()
            if chief.mode() == "off":
                raise chief.Refused("the Chief is off")
            tid = d.get("thread")
            st = status_fn(tid) if status_fn and isinstance(tid, int) and not isinstance(tid, bool) else None
            res = chief_work.accept(tid, d.get("note"), by(), st)
            firm_events.emit("chief.accepted", {"thread": tid})
            resp = jsonify(accepted=res, thread=tid)
            resp.status_code = 201
            return resp
        return _call(go)

    @app.get("/api/firm/chief/tiers")
    @_gate
    @token_only
    def chief_tiers():
        """The tier policy the Chief picks from: per class model and effort (for one project's provider, or all)."""
        if not tiers_fn:
            return jsonify(error="Not available."), 404
        return jsonify(tiers_fn(request.args.get("project") or None))

    @app.post("/api/firm/chief/act")
    @_gate
    @token_only
    def chief_act():
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400

        def go():
            r = chief.act(d.get("action"), d.get("payload"), by(), reason=str(d.get("reason") or "")[:300])
            resp = jsonify(r)
            resp.status_code = 201 if "done" in r else 202
            return resp
        return _call(go)

    @app.post("/api/firm/chief/propose")
    @_gate
    @token_only
    def chief_propose():
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400

        def go():
            resp = jsonify(proposal=chief.propose(d.get("action"), d.get("payload"), by(),
                                                  reason=str(d.get("reason") or "")[:300]))
            resp.status_code = 202
            return resp
        return _call(go)

    @app.post("/api/firm/chief/ask")
    @_gate
    @token_only
    def chief_ask():
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400
        opts = d.get("options") or []
        if not isinstance(opts, list):
            return jsonify(error="options must be a list."), 400

        def go():
            resp = jsonify(question=chief.ask(d.get("text"), opts, by()))
            resp.status_code = 201
            return resp
        return _call(go)

    @app.post("/api/firm/chief/handover")
    @_gate
    @token_only
    def chief_handover():
        """Today's handover (entry C4): state, open, next -> handover/<day>.md in the knowledge store."""
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400

        def go():
            chief.check_live()
            if chief.mode() == "off":
                raise chief.Refused("the Chief is off")
            resp = jsonify(handover=chief_events.write_handover(d.get("state"), d.get("open"), d.get("next"), by()))
            resp.status_code = 201
            return resp
        return _call(go)

    @app.post("/api/firm/chief/book")
    @_gate
    @token_only
    def chief_book_propose():
        """A decision or a request: always a proposal in the book, in every mode (an admin decides there)."""
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400
        if not switches.enabled("book"):
            return jsonify(error="The decision register is switched off."), 404
        if d.get("kind") not in ("decision", "request"):
            return jsonify(error="kind must be decision or request."), 400

        def go():
            chief.check_live()
            if chief.mode() == "off":          # A1: off means silent, also for the token
                raise chief.Refused("the Chief is off")
            resp = jsonify(proposal=firm_book.propose(d["kind"], d.get("payload"), by()))
            resp.status_code = 202
            return resp
        return _call(go)

    @app.post("/api/firm/chief/issues/<int:cid>/draft")
    @_gate
    @token_only
    def chief_issue_draft(cid):
        """``{"stage": "build", "body": "…", "action": "comment" | "close"}``: a draft on the case. It is never posted
        from here (``auto=False``), in no mode; an admin approves it in the issue view."""
        from firm import issue_watch as iw    # noqa: PLC0415
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400
        if not iw.enabled():
            return jsonify(error="The issue watch is switched off."), 404
        if d.get("stage") not in iw.POLICY_STAGES or d.get("action", "comment") not in iw.DRAFT_ACTIONS:
            return jsonify(error="stage must be one of %s and action comment or close." % ", ".join(iw.POLICY_STAGES)), 400

        def go():
            chief.check_live()
            if chief.mode() == "off":
                raise chief.Refused("the Chief is off")
            try:
                draft = iw.IssueWatch(iw.http_forge_for).create_draft(cid, d.get("stage"), d.get("body"), by(),
                                                                     action=d.get("action") or "comment", auto=False)
            except iw.Invalid as e:
                raise chief.Invalid(str(e))
            except iw.NotFound as e:
                raise chief.NotFound(str(e))
            except iw.Conflict as e:
                raise chief.Conflict(str(e))
            resp = jsonify(draft={k: draft[k] for k in ("id", "case_id", "stage", "action", "kind", "state")},
                           note="a person approves the post in the issue view")
            resp.status_code = 201
            return resp
        return _call(go)

    @app.get("/api/firm/chief/knowledge/search")
    @_gate
    @token_only
    def chief_knowledge_search():
        from firm import knowledge as kn      # noqa: PLC0415
        if not kn.enabled():
            return jsonify(error="The knowledge store is switched off."), 404
        try:
            limit = max(1, min(int(request.args.get("limit", 10)), 50))
        except ValueError:
            limit = 10
        try:
            return jsonify(results=kn.search(request.args.get("q", ""), (request.args.get("kind") or None), limit))
        except kn.Invalid as e:
            return jsonify(error=str(e)), 400

    @app.get("/api/firm/chief/knowledge/doc")
    @_gate
    @token_only
    def chief_knowledge_show():
        from firm import knowledge as kn      # noqa: PLC0415
        if not kn.enabled():
            return jsonify(error="The knowledge store is switched off."), 404
        try:
            d = kn.get(request.args.get("path", ""))
        except (kn.Invalid, kn.NotFound) as e:
            return jsonify(error=str(e)), e.status
        return jsonify({k: d.get(k) for k in ("path", "kind", "title", "rev", "content", "links", "backlinks")})

    # ---- signed-in admins
    @app.get("/api/firm/chief")
    @_gate
    @admin_session
    def chief_get():
        return jsonify(status=chief.status(alive=live()), proposals=chief.list_proposals("pending", 50),
                       questions=chief.list_questions("open", 50), modes=list(chief.MODES), actions=list(chief.ACTIONS),
                       never=list(chief.NEVER))

    @app.put("/api/firm/chief/mode")
    @_gate
    @admin_session
    def chief_mode_set():
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400
        daily = d.get("daily_actions")
        if daily is not None and (isinstance(daily, bool) or not isinstance(daily, int)):
            return jsonify(error="daily_actions must be a whole number."), 400
        return _call(lambda: jsonify(chief.set_mode(d.get("mode"), by(), daily=daily, setup=d.get("setup") is True)))

    @app.post("/api/firm/chief/proposals/<int:pid>/decide")
    @_gate
    @admin_session
    def chief_proposal_decide(pid):
        d = _body()
        if d is None or not isinstance(d.get("approve"), bool):
            return jsonify(error="Send {\"approve\": true} or {\"approve\": false}."), 400
        def go():
            if d["approve"] and switches.enabled("security") and chat.is_critical(chief.get_proposal(pid)["action"]):
                # this proposal starts agent work: with sign-in security on it needs the fresh confirmation of the chat route
                return jsonify(error="Approve this proposal from the chat: it needs a fresh confirmation.",
                               use="/api/firm/chat/proposals/%d/approve" % pid), 403
            return jsonify(proposal=chief.decide(pid, d["approve"], by()))
        return _call(go)

    @app.post("/api/firm/chief/questions/<int:qid>/answer")
    @_gate
    @admin_session
    def chief_question_answer(qid):
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400
        return _call(lambda: jsonify(question=chief.answer(qid, d.get("answer"), by())))

    @app.post("/api/firm/chief/message")
    @_gate
    @admin_session
    def chief_message():
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400

        def go():
            resp = jsonify(chief.message(d.get("text"), by()))
            resp.status_code = 202
            return resp
        return _call(go)

    return CHIEF_TOKEN_ROUTES
