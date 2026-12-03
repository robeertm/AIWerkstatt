"""Web wiring of the knowledge store (docs/knowledge-store.md): routes only, the logic lives in ``firm.knowledge``.

Kept out of ``app.py`` like the release train and the issue watch: ``install(app, admin_required, current_user)`` adds
the routes. Rules (every route answers 404 while ``AIWERKSTATT_FIRM`` or ``AIWERKSTATT_FIRM_KNOWLEDGE`` is off):

* reading (overview, list, search, one document, revisions, export): signed-in members and admins. Guests have no
  access to knowledge at all, and no service token reaches these routes yet (the context pack reads the folder
  itself, plan entry M3);
* every write (save, delete, restore, import, adopt, rebuild): signed-in admins only;
* a save that contains a credential is refused with 422 and the rule names, never the value.
"""
from functools import wraps

from flask import Response, jsonify, request

from firm import knowledge as kn


def _gate(fn):
    @wraps(fn)
    def wrap(*a, **k):
        if not kn.enabled():
            return jsonify(error="Not found."), 404
        return fn(*a, **k)
    return wrap


def _call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except kn.Refused as e:
        return jsonify(error=str(e), rules=e.rules), 422
    except (kn.Invalid, kn.NotFound, kn.Conflict) as e:
        return jsonify(error=str(e)), e.status


def _body():
    d = request.get_json(force=True, silent=True)
    return d if isinstance(d, dict) else {}


def _int(name, default, lo, hi):
    try:
        v = int(request.args.get(name, default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(v, hi))


def _rev(v):
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        raise kn.Invalid("base_rev must be a number.")


def install(app, admin_required, current_user):
    def member(fn):
        """Signed-in members and admins; guests and service tokens never."""
        @wraps(fn)
        def wrap(*a, **k):
            u = current_user()
            if not u:
                return jsonify(error="Please sign in.", need_login=True), 401
            if u.get("api") or u.get("role") not in ("member", "admin"):
                return jsonify(error="Not allowed for guests."), 403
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
        return current_user()["name"]

    # ---- reads
    @app.get("/api/firm/knowledge")
    @_gate
    @member
    def firm_knowledge_list():
        kind = (request.args.get("kind") or "").strip() or None
        return _call(lambda: jsonify(summary=kn.summary(), **kn.list_docs(
            kind, limit=_int("limit", 100, 1, kn.LIST_MAX), offset=_int("offset", 0, 0, 2 ** 31))))

    @app.get("/api/firm/knowledge/search")
    @_gate
    @member
    def firm_knowledge_search():
        kind = (request.args.get("kind") or "").strip() or None
        return _call(lambda: jsonify(results=kn.search(request.args.get("q", ""), kind, _int("limit", 20, 1, 100))))

    @app.get("/api/firm/knowledge/doc")
    @_gate
    @member
    def firm_knowledge_get():
        return _call(lambda: jsonify(kn.get(request.args.get("path", ""))))

    @app.get("/api/firm/knowledge/index")
    @_gate
    @member
    def firm_knowledge_index():
        kind = (request.args.get("kind") or "").strip() or None
        return _call(lambda: jsonify(kn.index_view(kind)))

    @app.get("/api/firm/knowledge/revisions")
    @_gate
    @member
    def firm_knowledge_revisions():
        def go():
            path = kn.norm_rel(request.args.get("path", ""))
            if request.args.get("rev"):
                return jsonify(kn.revision_view(path, _rev(request.args.get("rev"))))
            return jsonify(path=path, revisions=kn.revisions(path))
        return _call(go)

    @app.get("/api/firm/knowledge/export")
    @_gate
    @member
    def firm_knowledge_export():
        def go():
            blob = kn.export_zip(with_history=request.args.get("history") == "1")
            return Response(blob, mimetype="application/zip",
                            headers={"Content-Disposition": 'attachment; filename="knowledge.zip"',
                                     "Cache-Control": "no-store"})
        return _call(go)

    # ---- writes (admins)
    @app.put("/api/firm/knowledge/doc")
    @_gate
    @admin_session
    def firm_knowledge_save():
        d = _body()

        def go():
            path = d.get("path") if isinstance(d.get("path"), str) and d.get("path").strip() else None
            # a new document unless the caller names the revision it edited (no silent overwrite)
            base = _rev(d.get("base_rev", 0))
            out = kn.save(path, d.get("content") if isinstance(d.get("content"), str) else None, by=by(),
                          base_rev=base, kind=d.get("kind"), name=d.get("name"),
                          description=d.get("description") or "", body=d.get("body") or "", mtype=d.get("type") or "")
            return jsonify(out)
        return _call(go)

    @app.delete("/api/firm/knowledge/doc")
    @_gate
    @admin_session
    def firm_knowledge_delete():
        d = _body()
        return _call(lambda: jsonify(kn.delete(d.get("path") or request.args.get("path", ""), by=by(),
                                               base_rev=_rev(d.get("base_rev")))))

    @app.post("/api/firm/knowledge/restore")
    @_gate
    @admin_session
    def firm_knowledge_restore():
        d = _body()
        return _call(lambda: jsonify(kn.restore(d.get("path", ""), _rev(d.get("rev")), by=by(),
                                                base_rev=_rev(d.get("base_rev")))))

    @app.post("/api/firm/knowledge/import")
    @_gate
    @admin_session
    def firm_knowledge_import():
        f = request.files.get("file")
        blob = f.read(kn.ZIP_MAX_BYTES + 1) if f else request.get_data(cache=False)
        overwrite = (request.args.get("overwrite") or request.form.get("overwrite") or "") in ("1", "true", "on")
        return _call(lambda: jsonify(kn.import_zip(blob, by=by(), overwrite=overwrite)))

    @app.post("/api/firm/knowledge/adopt")
    @_gate
    @admin_session
    def firm_knowledge_adopt():
        return _call(lambda: jsonify(kn.adopt(by=by(), force=bool(_body().get("force")))))

    @app.post("/api/firm/knowledge/rebuild")
    @_gate
    @admin_session
    def firm_knowledge_rebuild():
        return _call(lambda: jsonify(kn.rebuild(by=by())))

    return ()
