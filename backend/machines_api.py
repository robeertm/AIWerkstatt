"""Web wiring of the machines (docs/remote-machines.md).

Admins (signed in, never a service token):
  GET    /api/machines                      all machines with their grants
  POST   /api/machines                      add one (fresh confirmation ``machine.add``): pairing code + setup links once
  GET    /api/machines/<id>                 one machine, grants, the newest audit lines
  PATCH  /api/machines/<id>                 name, address, SSH port (``settings``)
  DELETE /api/machines/<id>                 remove access, one click (no further question: removing never adds power)
  POST   /api/machines/<id>/pairing         a fresh pairing code, optionally a new level and folders (``machine.pair``)
  POST   /api/machines/<id>/reply           the reply block a setup file printed when it could not reach this app
  POST   /api/machines/<id>/check           is it reachable now?
  PUT    /api/machines/<id>/grants          which project may do what (``settings``)
  GET    /api/machines/<id>/audit           audit lines (``?limit=``)
  GET    /api/machines/<id>/removal         a small file that removes a left-over key line on the machine
Members and up:
  GET    /api/machines/choices?project=P    machines a task of project P may name (task form)
Without a session (the routes refuse signed-in people):
  GET    /api/machines/pair/<code>/<file>   the setup file (a signed-in admin may download it too)
  POST   /api/machines/pair                 the setup file reports back (bearer ``aiw-pairing``, code in the body)
  POST   /api/machines/run                  one operation of an agent run (bearer = the run token)
"""
import threading
import time

from flask import Response, jsonify, request

import machines as M
from machines import gateway, pairing

ROUTES = ("machines_list", "machines_create", "machine_get", "machine_update", "machine_revoke", "machine_pairing",
          "machine_reply", "machine_check", "machine_grants_set", "machine_audit_get", "machine_removal",
          "machines_choices", "machine_setup_file", "machine_pair_report", "machine_run")
_FAILS = {}
_FAILS_LOCK = threading.Lock()
FAIL_LIMIT = 20
FAIL_WINDOW = 600


def _too_many(addr):
    t = time.time()
    with _FAILS_LOCK:
        lst = [x for x in _FAILS.get(addr, []) if t - x < FAIL_WINDOW]
        _FAILS[addr] = lst
        return len(lst) >= FAIL_LIMIT


def _failed(addr):
    with _FAILS_LOCK:
        _FAILS.setdefault(addr, []).append(time.time())


def _probe_later(mid):
    threading.Thread(target=lambda: M.find_address(mid, gateway.probe), daemon=True, name="machine-probe").start()


def install(app, admin_required, login_required, current_user, session_user, project_exists, probe_inline=False):
    """``session_user()`` = the signed-in person (None for token callers); ``project_exists(id)`` -> bool."""

    def admin_session(fn):
        from functools import wraps

        @wraps(fn)
        def wrap(*a, **k):
            u = current_user()
            if u and u.get("api"):
                return jsonify(error="Admins only."), 403
            return fn(*a, **k)
        return admin_required(wrap)

    def by():
        return current_user()["name"]

    def body():
        d = request.get_json(silent=True)
        return d if isinstance(d, dict) else {}

    def call(fn):
        try:
            return fn()
        except M.Error as e:
            return jsonify(error=str(e), kind=getattr(e, "kind", None)), e.status

    def probe(mid):
        if probe_inline:
            M.find_address(mid, gateway.probe)
        else:
            _probe_later(mid)

    def with_links(m, code):
        out = M.public(m)
        out["grants"] = M.grants(m["id"])
        if code:
            out["pairing"] = {"code_expires_in": M.PAIR_TTL, "links": pairing.links(m["origin"], code)}
        return out

    @app.get("/api/machines")
    @admin_session
    def machines_list():
        return jsonify(machines=[M.public(m) for m in M.list_machines()], levels=list(M.LEVELS), kinds=list(M.KINDS),
                       systems=list(M.SYSTEMS))

    @app.post("/api/machines")
    @admin_session
    def machines_create():
        d = body()

        def go():
            projects = d.get("projects") or None
            if projects is not None:
                if not isinstance(projects, list) or not all(isinstance(p, str) for p in projects):
                    raise M.Invalid("Projects must be a list of project ids.")
                for p in projects:
                    if p != M.ALL_PROJECTS and not project_exists(p):
                        raise M.Invalid("Project %s does not exist." % p)
            m, code = M.create(d.get("name"), d.get("kind"), d.get("system"), d.get("level"), d.get("folders") or [],
                               by(), d.get("origin") or request.host_url, projects)
            return jsonify(machine=with_links(m, code)), 201
        return call(go)

    @app.get("/api/machines/<mid>")
    @admin_session
    def machine_get(mid):
        def go():
            m = M.must(mid)
            out = M.public(m)
            out["grants"] = M.grants(mid)
            out["audit"] = M.audit_lines(mid, 50)
            return jsonify(machine=out)
        return call(go)

    @app.patch("/api/machines/<mid>")
    @admin_session
    def machine_update(mid):
        d = body()
        return call(lambda: jsonify(machine=M.public(M.update(mid, by(), d.get("name"), d.get("address"),
                                                               d.get("port")))))

    @app.delete("/api/machines/<mid>")
    @admin_session
    def machine_revoke(mid):
        return call(lambda: jsonify(M.revoke(mid, by(), unpair=gateway.unpair)))

    @app.post("/api/machines/<mid>/pairing")
    @admin_session
    def machine_pairing(mid):
        d = body()

        def go():
            if d.get("level") or d.get("folders"):
                m0 = M.must(mid)
                code = M.change_pairing(mid, d.get("level") or m0["ceiling"], d.get("folders") or m0["roots"], by())
            else:
                code = M.new_pairing(mid, by())
            return jsonify(machine=with_links(M.must(mid), code))
        return call(go)

    @app.post("/api/machines/<mid>/reply")
    @admin_session
    def machine_reply(mid):
        d = body()

        def go():
            M.must(mid)
            m = M.complete_from_reply(mid, d.get("reply"))
            probe(mid)
            return jsonify(machine=M.public(M.get(mid) or m))
        return call(go)

    @app.post("/api/machines/<mid>/check")
    @admin_session
    def machine_check(mid):
        return call(lambda: jsonify(gateway.check(mid, by())))

    @app.put("/api/machines/<mid>/grants")
    @admin_session
    def machine_grants_set(mid):
        d = body()
        return call(lambda: jsonify(grants=M.set_grants(mid, d.get("grants"), by(), project_exists)))

    @app.get("/api/machines/<mid>/audit")
    @admin_session
    def machine_audit_get(mid):
        def go():
            M.must(mid)
            try:
                limit = int(request.args.get("limit") or 100)
            except ValueError:
                limit = 100
            return jsonify(lines=M.audit_lines(mid, limit), chain=M.audit_verify())
        return call(go)

    @app.get("/api/machines/<mid>/removal")
    @admin_session
    def machine_removal(mid):
        def go():
            m = M.must(mid)
            if m["system"] == "windows":
                text = ("powershell -NoProfile -Command \"$f=Join-Path $env:ProgramData 'ssh\\administrators_"
                        "authorized_keys'; (Get-Content $f) | Where-Object { $_ -notlike '*aiwerkstatt-%s*' } | "
                        "Set-Content $f; Remove-Item -Recurse -Force (Join-Path $env:USERPROFILE '.aiwerkstatt\\%s')\"\r\n"
                        "pause\r\n" % (m["id"], m["id"]))
                name, mime = "aiwerkstatt-remove-%s.cmd" % m["id"], "application/octet-stream"
            else:
                text = ("#!/bin/sh\n# AIWerkstatt: remove the access of machine %s from this computer\n"
                        "ak=\"$HOME/.ssh/authorized_keys\"\n"
                        "[ -f \"$ak\" ] && grep -v -F 'aiwerkstatt-%s' \"$ak\" > \"$ak.aiw\" ; "
                        "[ -f \"$ak.aiw\" ] && cat \"$ak.aiw\" > \"$ak\" && rm -f \"$ak.aiw\"\n"
                        "rm -rf \"$HOME/.aiwerkstatt/%s\"\necho 'AIWerkstatt access removed.'\n"
                        % (m["id"], m["id"], m["id"]))
                name, mime = "aiwerkstatt-remove-%s.sh" % m["id"], "text/x-shellscript"
            return Response(text, mimetype=mime, headers={"Content-Disposition": "attachment; filename=%s" % name})
        return call(go)

    @app.get("/api/machines/choices")
    @login_required
    def machines_choices():
        u = current_user()
        if u.get("api"):
            return jsonify(error="Not for service tokens."), 403
        project = (request.args.get("project") or "").strip()
        if not project or not project_exists(project):
            return jsonify(machines=[])
        return jsonify(machines=M.choices(project))

    # ---------------------------------------------------------------- no session: setup file, report, agent runs

    @app.get("/api/machines/pair/<code>/<fname>")
    def machine_setup_file(code, fname):
        person = session_user()
        addr = request.remote_addr or "-"
        if not person and _too_many(addr):
            return jsonify(error="Too many attempts. Wait a few minutes."), 429
        m = M.pairing_by_code(code)
        system = {"setup.sh": "linux", "setup.zip": "macos", "setup.command": "macos", "setup.cmd": "windows"}.get(fname)
        if not m or not system:
            if not person:
                _failed(addr)
                return jsonify(error="This pairing link is unknown or expired."), 401
            return jsonify(error="This pairing link is unknown or expired."), 404
        if fname == "setup.command":
            system = "linux"          # the plain script for a terminal on a Mac (curl | sh)
        try:
            name, mime, data = pairing.render(m, code, system)
        except M.Error as e:
            return jsonify(error=str(e)), e.status
        if fname == "setup.command":
            name = name.replace(".sh", ".command")
        M.audit(m["id"], "user:%s" % person["name"] if person else "machine:%s" % m["id"], "setup-file", fname, "ok",
                {"from": addr})
        return Response(data, mimetype=mime, headers={"Content-Disposition": "attachment; filename=%s" % name,
                                                      "Cache-Control": "no-store"})

    @app.post("/api/machines/pair")
    def machine_pair_report():
        if session_user():
            return jsonify(error="This address is for the setup file on the machine."), 403
        addr = request.remote_addr or "-"
        if request.headers.get("Authorization", "") != "Bearer " + M.PAIRING_BEARER:
            return jsonify(error="Unknown caller."), 401
        if _too_many(addr):
            return jsonify(error="Too many attempts. Wait a few minutes."), 429
        if (request.content_length or 0) > 64 * 1024:
            return jsonify(error="Report too large."), 413
        d = request.get_json(silent=True)
        if not isinstance(d, dict) or not isinstance(d.get("code"), str) or not M.pairing_by_code(d["code"]):
            _failed(addr)
            return jsonify(error="This pairing code is unknown or expired. Create a new one on the Machines page."), 401
        try:
            m = M.complete_pairing(d["code"], d, addr)
        except M.Error as e:
            return jsonify(error=str(e)), e.status
        probe(m["id"])
        return jsonify(ok=True, name=m["name"], fingerprints=m["fingerprints"])

    @app.post("/api/machines/run")
    def machine_run():
        if session_user():
            return jsonify(error="This address is for agent runs."), 403
        h = request.headers.get("Authorization", "")
        tok = M.run_token_lookup(h[7:].strip()) if h.startswith("Bearer ") else None
        if not tok:
            return jsonify(error="Unknown or expired run token."), 401
        if (request.content_length or 0) > gateway.WRITE_MAX * 4 // 3 + 64 * 1024:
            return jsonify(error="Request too large."), 413
        actor = "task:%s/%s" % (tok["thread_id"], tok["project_id"])
        grant = M.grant_for(tok["machine_id"], tok["project_id"])
        if not grant:
            M.audit(tok["machine_id"], actor, str((request.get_json(silent=True) or {}).get("op") or "-"), "",
                    "refused", "no grant any more")
            return jsonify(error="This task may not use the machine any more (access was changed or removed)."), 403
        tm = M.thread_machine(tok["thread_id"])
        grant["base"] = (tm or {}).get("folder") or ""
        try:
            return jsonify(gateway.perform(grant, actor, request.get_json(silent=True) or {}))
        except M.Error as e:
            return jsonify(error=str(e), kind=getattr(e, "kind", None) or type(e).__name__.lower()), e.status

    return ROUTES
