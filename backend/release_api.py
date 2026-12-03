"""Web wiring of the release train (docs/release-train.md): routes, real adapters, the background tick.

Kept out of ``app.py`` so the company feature stays one block there: ``install(app, ...)`` adds the routes,
``build_service(docker_client)`` builds the service with the real forge, git mirror and container executor,
``loop(service)`` ticks it in a background thread.

Rules of the routes (all answer 404 while ``AIWERKSTATT_FIRM`` or ``AIWERKSTATT_FIRM_TRAINS`` is off):

* reading (register, trains, one train): a signed-in admin or a coordinator token;
* every write (register entries, start, cancel, confirmation, approval, step logs): signed-in admins only. No
  token profile reaches them, so releasing is never a Chief matter;
* approving needs a fresh confirmation: ``POST .../confirm`` hands out a single-use token for exactly this
  train, commit, version and admin (two minutes), ``POST .../approve`` with ``{"confirm": token}``.
"""
import os
import sys
import time
from functools import wraps

from flask import jsonify, request

import publish
import review_runner
import store as app_store
from firm import forge as firm_forge, mirror as firm_mirror, release_train as rt, release_view as rv

TICK_S = 15
LOG_TAIL = 20000


def _gate(fn):
    @wraps(fn)
    def wrap(*a, **k):
        if not rt.enabled():
            return jsonify(error="Not found."), 404
        return fn(*a, **k)
    return wrap


def _err(e):
    return jsonify(error=str(e)), getattr(e, "status", 400)


# ---------------------------------------------------------------- adapters

def forge_token():
    """The forge connection of the app (a write-only secret, never returned by any route)."""
    return app_store.get_secret("github:token")


def mirror_root():
    return os.path.join(publish.WORKSPACES, ".release-mirrors")


def clone_url(repo):
    return "%s/%s.git" % (repo["forge_url"].rstrip("/"), repo["remote"])


def identity(repo):
    if repo.get("identity"):
        return repo["identity"]
    env = os.environ.get("AIWERKSTATT_TRAIN_IDENTITY", "").strip()
    if env:
        return env
    login = app_store.get_secret("github:login")
    if login and repo["forge_url"].rstrip("/") == "https://github.com":
        return "%s <%s@users.noreply.github.com>" % (login, login)
    return ""


class TrainExecutor(review_runner.DockerExecutor):
    """The review runner's container executor, with the source taken from the repo's bare mirror instead of a
    project workspace (same unprivileged containers, same limits, no network while preparing)."""

    def prepare(self, job, log_path):
        import shlex
        rid, commit = job["project"], job["commit"]
        if not rt.REPO_ID_RX.match(rid) or not rt.SHA_RX.match(commit):
            raise ValueError("invalid repo or commit")
        vol = self._ensure_volume(job)
        repo = "/repo/.release-mirrors/" + rid
        git = "git -c safe.directory='*' -C %s" % shlex.quote(repo)
        script = ("set -e; %s cat-file -e %s^{commit}; %s archive --format=tar %s | tar -x -C %s -f -; "
                  "echo \"source of %s ready\"" % (git, commit, git, commit, shlex.quote(self.workdir), commit[:12]))
        c = self.client.containers.run(
            self.image, entrypoint=["sh", "-c"], command=[script], working_dir=self.workdir,
            volumes={self.workspaces_volume: {"bind": "/repo", "mode": "ro"}, vol: {"bind": self.workdir, "mode": "rw"}},
            network_mode="none", mem_limit=self.mem, environment={"HOME": "/tmp"}, **self._common(job, 0))
        return review_runner._DockerHandle(c, log_path)


def build_service(docker_client=None):
    forges = {}

    def forge_for(repo):
        api = firm_forge.api_for(repo["forge_url"])
        if api not in forges:
            forges[api] = firm_forge.HttpForge(api, forge_token)
        return forges[api]

    executor = TrainExecutor(docker_client) if docker_client is not None else None
    source = firm_mirror.GitMirror(mirror_root(), clone_url, forge_token)
    svc = rt.Service(forge_for, source, executor=executor, registry=firm_forge.OciRegistry(), identity=identity)
    svc.secrets = lambda: (forge_token(),)
    return svc


def loop(service, log_error):
    """Background tick. Cheap while switched off: ``Service.tick`` returns before opening the database."""
    time.sleep(5)
    while True:
        try:
            service.tick()
        except Exception as e:   # noqa: BLE001
            log_error("release train", e)
        time.sleep(TICK_S)


# ---------------------------------------------------------------- routes

def install(app, admin_required, reader, current_user, service=None):
    """Add the routes. ``reader``: decorator for admin-or-coordinator reads; ``admin_required``: signed-in admins
    (a token is never an admin)."""

    def admin_session(fn):
        @wraps(fn)
        def wrap(*a, **k):
            u = current_user()
            if u and u.get("api"):                 # belt and braces: no token profile ever writes here
                return jsonify(error="Admins only."), 403
            return fn(*a, **k)
        return admin_required(wrap)

    def by():
        return current_user()["name"]

    @app.get("/api/firm/repos")
    @_gate
    @reader
    def firm_repos_list():
        repos = [rt.public_repo(r) for r in rt.list_repos()]
        open_by = {}
        for r in repos:
            t = rt.open_train(r["id"])
            if t:
                open_by[r["id"]] = rt.public_train(t)
        return jsonify(repos=repos, open=open_by, kinds=list(rt.KINDS), presets=sorted(rt.PRESETS),
                       builtin=rt.BUILTIN)

    @app.put("/api/firm/repos/<rid>")
    @_gate
    @admin_session
    def firm_repo_save(rid):
        d = request.get_json(force=True, silent=True) or {}
        if not isinstance(d, dict):
            return jsonify(error="expected an object"), 400
        d = dict(d, id=rid)
        try:
            return jsonify(rt.public_repo(rt.save_repo(d, by())))
        except rt.TrainError as e:
            return _err(e)

    @app.delete("/api/firm/repos/<rid>")
    @_gate
    @admin_session
    def firm_repo_delete(rid):
        try:
            rt.delete_repo(rid, by())
        except rt.TrainError as e:
            return _err(e)
        return jsonify(ok=True)

    @app.get("/api/firm/releases")
    @_gate
    @reader
    def firm_releases_get():
        """The `#/releases` document (docs/release-view.md): never waits for the forge, reads what the tick saw."""
        svc = service() if callable(service) else service
        return jsonify(rv.build(svc, current_user(), secrets=(forge_token(),)))

    @app.post("/api/firm/repos/<rid>/refresh")
    @_gate
    @admin_session
    def firm_repo_refresh(rid):
        """Ask for a fresh look at one repo; the tick does it within one beat (no git or forge work in the request)."""
        svc = service() if callable(service) else service
        if not rt.get_repo(rid):
            return jsonify(error="unknown repo"), 404
        rv.request_refresh(svc, rid)
        return jsonify(ok=True, repo=rid), 202

    @app.get("/api/firm/trains")
    @_gate
    @reader
    def firm_trains_list():
        try:
            limit = int(request.args.get("limit", 50))
        except ValueError:
            return jsonify(error="limit must be a whole number"), 400
        repo = (request.args.get("repo") or "").strip() or None
        return jsonify(trains=[rt.public_train(t) for t in rt.list_trains(repo, limit)])

    @app.get("/api/firm/trains/<int:tid>")
    @_gate
    @reader
    def firm_train_get(tid):
        t = rt.get_train(tid)
        if not t:
            return jsonify(error="unknown train"), 404
        return jsonify(rt.public_train(t))

    @app.get("/api/firm/trains/<int:tid>/log/<int:nr>")
    @_gate
    @admin_session
    def firm_train_log(tid, nr):
        if not rt.get_train(tid) or not 0 <= nr <= rt.MAX_STEPS:
            return jsonify(error="unknown train or step"), 404
        path = os.path.join(rt.train_dir(tid), "step-%d.log" % nr)
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - LOG_TAIL))
                text = f.read().decode("utf-8", "replace")
        except OSError:
            return jsonify(error="no log for this step yet"), 404
        tok = forge_token()
        if tok:
            text = text.replace(tok, "***")
        return jsonify(train=tid, step=nr, size=size, tail=text)

    @app.post("/api/firm/repos/<rid>/train")
    @_gate
    @admin_session
    def firm_train_start(rid):
        try:
            return jsonify(rt.public_train(rt.start(rid, by()))), 201
        except rt.TrainError as e:
            return _err(e)

    @app.post("/api/firm/trains/<int:tid>/cancel")
    @_gate
    @admin_session
    def firm_train_cancel(tid):
        d = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(rt.public_train(rt.cancel(tid, by(), str(d.get("reason") or "")[:200])))
        except rt.TrainError as e:
            return _err(e)

    @app.post("/api/firm/trains/<int:tid>/confirm")
    @_gate
    @admin_session
    def firm_train_confirm(tid):
        try:
            return jsonify(rt.begin_confirm(tid, by()))
        except rt.TrainError as e:
            return _err(e)

    @app.post("/api/firm/trains/<int:tid>/approve")
    @_gate
    @admin_session
    def firm_train_approve(tid):
        d = request.get_json(force=True, silent=True) or {}
        tok = d.get("confirm") if isinstance(d, dict) else None
        if not tok:
            return jsonify(error="A fresh confirmation is required.", confirm_required=True, purpose="release"), 403
        try:
            return jsonify(rt.public_train(rt.approve(tid, by(), tok)))
        except rt.TrainError as e:
            return _err(e)

    return ("firm_repos_list", "firm_trains_list", "firm_train_get", "firm_releases_get")


def log_to_stderr(what, e):
    print("[release-train] %s failed: %s: %s" % (what, type(e).__name__, e), file=sys.stderr, flush=True)
