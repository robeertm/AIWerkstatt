"""Web wiring of the chat with the Chief (company entry C3, docs/chief-chat.md). The logic lives in ``firm.chat``.

``install(app, current_user, alive_fn, engine, providers)`` adds the routes. Every route answers 404 while
``AIWERKSTATT_FIRM`` or ``AIWERKSTATT_FIRM_CHIEF`` is off.

Who may do what (firm/access.py holds the table, tests/test_access_matrix.py pins it):

* members and admins read the conversation, mark it read and fetch attachments;
* admins write, members write while the setting ``chat_member_write`` is on (the route checks it), guests have no chat;
* admins only: approve a proposal (a fresh confirmation, purpose ``chief.proposal``), switch the mode (route of entry
  C1, purpose ``chief.mode``), choose model and effort, and set whether members may write (purpose ``settings``);
* the Chief token (profile ``chief``): ``reply`` (one message) and ``say`` (a note that answers nothing). People get 403.
"""
import os
from functools import wraps

from flask import Response, jsonify, request

from chief_api import _body, _gate
from firm import chat, chief, chief_work

CHAT_TOKEN_WRITES = ("chief_reply", "chief_say")
MEMBER_READS = ("chat_get", "chat_attachment", "chat_work")
MEMBER_SELF = ("chat_read",)
MEMBER_WRITES = ("chat_post", "chat_question_answer")
ADMIN_WRITES = ("chat_proposal_approve", "chat_settings_set", "chat_model_set")


def _call(fn):
    try:
        return fn()
    except chat.LooksSecret as e:
        return jsonify(error="This looks like a key. Use the credential mask?", looks_secret=True, rules=e.rules), 409
    except chief.Stopped as e:
        return jsonify(error=str(e), stopped=True), 503
    except (chief.Invalid, chief.Refused, chief.Conflict, chief.NotFound, chat.Forbidden) as e:
        return jsonify(error=str(e)), e.status


def install(app, current_user, alive_fn, engine, providers, pool_fn=None, info_fn=None, name_fn=None):
    """``pool_fn() -> pool snapshot``, ``info_fn(snapshot) -> info(thread)`` (live state of a task), ``name_fn(project)``
    -> display name: the Chief home (docs/chief-central.md) shows what the Chief made of every message and who works
    on what. Without them the chat works as before (no work rows)."""
    def alive():
        return bool(alive_fn and alive_fn())

    def snapshot():
        try:
            return pool_fn() if pool_fn else {}
        except Exception:   # noqa: BLE001 - a pool hiccup never hides the chat
            return {}

    def model_label(mid):
        """The display name of a model id (no raw ids on the page); the id itself when no provider lists it."""
        if not mid:
            return ""
        try:
            for spec in providers.all_specs():
                for m in spec.models:
                    if m.id == mid:
                        return m.label.split(" (")[0]
        except Exception:   # noqa: BLE001
            pass
        return mid

    def labelled(rows):
        for r in rows:
            r["model_label"] = model_label(r.get("model"))
        return rows

    def work_for(messages, snap):
        """``{message id: [work rows]}`` for the messages of a person on this page."""
        if not info_fn:
            return {}
        ids = [m["id"] for m in messages if m["author"] == "human"]
        links = chief_work.links_for(ids)
        if not links:
            return {}
        info = info_fn(snap)
        return {mid: labelled(chief_work.work_rows(rows, info)) for mid, rows in links.items()}

    def setup_block(st):
        """The setup card of the Chief home: shown to admins until one made the leading/observer choice."""
        return {"needed": st["mode"] != "off" and not st.get("setup"), "recommended": "leading",
                "daily_actions": st["daily_actions"], "actions_left": st["actions_left"],
                "choices": list(chief_work.BUDGET_CHOICES), "never": st["never"], "done": st.get("setup")}

    def session(role_ok):
        def deco(fn):
            @wraps(fn)
            def wrap(*a, **k):
                u = current_user()
                if not u:
                    return jsonify(error="Please sign in.", need_login=True), 401
                if u.get("api"):
                    return jsonify(error="People only."), 403
                if not role_ok(u):
                    return jsonify(error="Not allowed for your role."), 403
                return fn(*a, **k)
            return wrap
        return deco

    reader = session(lambda u: u.get("role") in ("member", "admin"))
    admin = session(lambda u: u.get("role") == "admin")

    def writer(fn):
        @wraps(fn)
        def wrap(*a, **k):
            u = current_user()
            if not chat.can_write(u.get("role")):
                return jsonify(error="Writing in the chat is switched off for members.", member_write=False), 403
            return fn(*a, **k)
        return reader(wrap)

    def token_only(fn):
        @wraps(fn)
        def wrap(*a, **k):
            u = current_user()
            if not u:
                return jsonify(error="Please sign in.", need_login=True), 401
            if not (u.get("api") and u.get("profile") == "chief"):
                return jsonify(error="Only the Chief token calls this; people write in the chat."), 403
            return fn(*a, **k)
        return wrap

    def by():
        return current_user()["name"]

    # ---- the conversation
    def chief_block():
        p = engine.get_project(chief.PROJECT)
        prov = (p or {}).get("provider") or os.environ.get("AIWERKSTATT_CHIEF_PROVIDER", "").strip() or "claude"
        spec = providers.get_spec(prov)
        model = (p or {}).get("model") or os.environ.get("AIWERKSTATT_CHIEF_MODEL", "").strip() or (
            spec.default_model if spec else "")
        pub = spec.public() if spec else {"models": [], "efforts": []}
        # no connected provider = the Chief can never answer: the page says so and shows the way (docs/chief-runtime.md)
        return {"set_up": bool(p), "provider": prov, "model": model, "connected": chief.provider_connected(prov),
                "effort": (p or {}).get("effort") or os.environ.get("AIWERKSTATT_CHIEF_EFFORT", "").strip(),
                "models": pub["models"], "efforts": pub["efforts"]}

    @app.get("/api/firm/chat")
    @_gate
    @reader
    def chat_get():
        u = current_user()
        try:
            since, limit = int(request.args.get("since", 0)), int(request.args.get("limit", 100))
        except ValueError:
            return jsonify(error="since and limit must be numbers."), 400
        st = chief.status(alive=alive())
        msgs = chat.timeline(since, limit)
        work = work_for(msgs, snapshot())
        for m in msgs:
            if m["id"] in work:
                m["work"] = work[m["id"]]
        return jsonify(messages=msgs, unread=chat.unread(u["name"]), open=chat.open_count(),
                       setup=setup_block(st) if u.get("role") == "admin" else None,
                       budget={"daily": st["daily_actions"], "left": st["actions_left"]},
                       can_write=chat.can_write(u.get("role")), is_admin=u.get("role") == "admin",
                       member_write=chat.member_write(), state=chat.line_state(alive()), mode=st["mode"],
                       modes=list(chief.MODES), killed=st["killed"], chief=chief_block(),
                       limits={"text": chat.TEXT_MAX, "attachments": chat.ATTACH_MAX, "bytes": chat.ATTACH_BYTES,
                               "types": sorted(list(chat.IMAGE_TYPES) + list(chat.TEXT_TYPES))})

    @app.get("/api/firm/chat/work")
    @_gate
    @reader
    def chat_work():
        """The live side of the Chief home: who works on what (busy slots, waiting orders), the newest tasks the Chief
        made with their state, and what waits for a person (open questions, proposals, unanswered messages)."""
        snap = snapshot()
        info = info_fn(snap) if info_fn else (lambda _t: None)
        rows = chief_work.recent()
        recent = []
        for r in rows:
            shaped = labelled(chief_work.work_rows([r], info))
            if shaped:
                recent.append(dict(shaped[0], message=r["message_id"]))
        st = chief.status(alive=alive())
        slots = chief_work.slots(snap, name_fn or (lambda _p: ""), chief.PROJECT)
        labelled(slots["runs"])
        return jsonify(slots=slots, recent=recent, waiting={"questions": st["open_questions"],
                                                            "proposals": st["pending_proposals"],
                                                            "messages": chat.open_count()},
                       mode=st["mode"], budget={"daily": st["daily_actions"], "left": st["actions_left"]})

    @app.post("/api/firm/chat/messages")
    @_gate
    @writer
    def chat_post():
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400

        def go():
            r = chat.post(d.get("text"), by(), d.get("attachments"), force=d.get("force") is True)
            resp = jsonify(r)
            resp.status_code = 201
            return resp
        return _call(go)

    @app.post("/api/firm/chat/read")
    @_gate
    @reader
    def chat_read():
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400
        return _call(lambda: jsonify(upto=chat.mark_read(by(), d.get("upto")), unread=chat.unread(by())))

    @app.get("/api/firm/chat/attachments/<int:aid>")
    @_gate
    @reader
    def chat_attachment(aid):
        def go():
            name, mime, data = chat.attachment(aid)
            resp = Response(data, mimetype=mime)
            resp.headers["Content-Disposition"] = 'inline; filename="%s"' % name
            resp.headers["X-Content-Type-Options"] = "nosniff"
            resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
            resp.headers["Cache-Control"] = "private, max-age=3600"
            return resp
        return _call(go)

    @app.post("/api/firm/chat/questions/<int:qid>/answer")
    @_gate
    @writer
    def chat_question_answer(qid):
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400

        def go():
            value = d.get("answer")
            q = chief.get_question(qid)
            if not q["options"] and d.get("force") is not True:
                rules = chat.wash.findings(str(value or ""))
                if rules:
                    raise chat.LooksSecret(rules)
            return jsonify(question=chief.answer(qid, chat.wash.clean(value, limit=2000, strict=False), by()))
        return _call(go)

    # ---- admins
    @app.post("/api/firm/chat/proposals/<int:pid>/approve")
    @_gate
    @admin
    def chat_proposal_approve(pid):
        """Approving a proposal, with the fresh confirmation the access table asks for (purpose ``chief.proposal``)."""
        return _call(lambda: jsonify(proposal=chief.decide(pid, True, by())))

    @app.put("/api/firm/chat/settings")
    @_gate
    @admin
    def chat_settings_set():
        d = _body()
        if d is None or not isinstance(d.get("member_write"), bool):
            return jsonify(error="Send {\"member_write\": true} or {\"member_write\": false}."), 400
        return jsonify(member_write=chat.set_member_write(d["member_write"], by()))

    @app.put("/api/firm/chat/model")
    @_gate
    @admin
    def chat_model_set():
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400
        model, effort = d.get("model"), d.get("effort")

        def go():
            blk = chief_block()
            if model is not None and model not in [m["id"] for m in blk["models"]]:
                raise chief.Invalid("unknown model for %s" % blk["provider"])
            if effort not in (None, "") and effort not in blk["efforts"]:
                raise chief.Invalid("unknown effort for %s" % blk["provider"])
            chief.Engine().ensure_project(blk["provider"])
            engine.set_project_settings(chief.PROJECT, model=model, effort=effort)
            chat.audit.append(chief._actor(by()), "chat.model", str(model or ""), {"effort": effort or ""})
            return jsonify(chief=chief_block())
        return _call(go)

    # ---- the Chief token
    @app.post("/api/firm/chief/reply")
    @_gate
    @token_only
    def chief_reply():
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400

        def go():
            if chief.mode() == "off":          # A1: off means silent, also for the token
                raise chief.Refused("the Chief is off")
            resp = jsonify(message=chat.reply(d.get("reply_to"), d.get("text"), "chief"))
            resp.status_code = 201
            return resp
        return _call(go)

    @app.post("/api/firm/chief/say")
    @_gate
    @token_only
    def chief_say():
        d = _body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400

        def go():
            if chief.mode() == "off":
                raise chief.Refused("the Chief is off")
            resp = jsonify(message=chat.say(d.get("text")))
            resp.status_code = 201
            return resp
        return _call(go)

    return CHAT_TOKEN_WRITES
