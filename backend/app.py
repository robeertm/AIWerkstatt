"""AIWerkstatt — web control plane.

Flask app that serves the React UI and the API, owns SQLite, and runs two
background threads: the orchestrator (launches agent-runner containers) and the
ingest loop (folds agent events into SQLite and deploys the app the agent built).
"""
import json
import mimetypes
import re
import os
import stat
import subprocess
import sys
import threading
import time

from functools import wraps

import requests
from flask import Flask, g, jsonify, request, send_from_directory, send_file, abort, session

import app_feedback
import automode
import config
import data_transfer
import db
import store
import engine
import providers
import provider_signin
import publish
import project_import
import runner_network
from providers import copilot as copilot_provider
import review
import service_token
import planlimit
import pool_slots
import quota_accounts
import quota_controller
import queue_priority
import review_flow
import review_jobs
import review_runner
import update_guard
import update_settings
import updater_setup
import orchestrator as orch
from firm import (accounts as firm_accounts, audit as firm_audit, book as firm_book, capacity as firm_capacity, events as firm_events,
                  flow as firm_flow, night_report as firm_report, notify as firm_notify, plans as firm_plans, register as firm_register,
                  store as firm_store, secret_mask as firm_secret_mask,
                  related as firm_related, switches as firm_switches, tiers as firm_tiers, update_watch as firm_watch,
                  view as firm_view, knowledge as firm_knowledge, setup as firm_setup)
import quota_source
import issue_api
import knowledge_api
import chat_api
import chief_api
import setup_api
import machines_api
import machines as machines_core
import release_api
import security_api
from firm import auth as firm_auth
from firm import chief as firm_chief
from firm import chief_work as firm_chief_work
from firm import titles as firm_titles

DIST = os.environ.get("AIWERKSTATT_DIST",
                      os.path.join(os.path.dirname(__file__), "..", "frontend", "dist"))
WORKSPACES = os.environ.get("AIWERKSTATT_WORKSPACES", "/workspaces")

app = Flask(__name__, static_folder=None)
store.ensure_seed()
planlimit.forget_legacy_tokens(store)   # rows of the removed sign-in flow, see planlimit.py
store.migrate_secrets()   # plaintext rows of an older version -> encrypted (web process only; the firm worker only reads)
app.secret_key = store.get_secret_key()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=False,
                  PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 30)


# ---------- auth helpers ----------

# Optional service access via `Authorization: Bearer <token>`. Deliberately narrow, and per
# token profile (see store.TOKEN_PROFILES):
#   restricted  (default) list/view projects, view/create tasks, create projects. Its tasks
#               are restricted (review gate). Projects listed in AIWERKSTATT_API_BLOCKLIST
#               (comma-separated ids, default empty) are invisible to it.
#   coordinator list/view projects, view/create tasks and send follow-ups, in every project
#               (no blocklist); its tasks run like those of a signed-in user (no review).
#               Writes (new task, follow-up) are rate limited per token.
# Everything else (publish, release, delete, settings, users, reviews ...) stays sign-in only:
# a token there is not a user at all (401).
API_ENDPOINTS = {
    "restricted": frozenset({"projects_list", "projects_create", "project_detail",
                             "thread_create", "thread_get"}),
    "coordinator": frozenset({"projects_list", "project_detail", "thread_create", "thread_get",
                              "thread_comment", "thread_stop_coordinator"}),
    # reporter: for a service that files tasks on behalf of explicitly trusted reporters.
    # Creates tasks in ONE project (AIWERKSTATT_REPORTER_PROJECT; unset = always 403), reads
    # and follows up on its own tasks only, own (stricter) write rate limit, review gate on.
    "reporter": frozenset({"thread_create", "thread_get", "thread_comment"}),
    # chain: for the automatic task-chain tool (scripts/chain). Creates tasks in ONE project
    # (AIWERKSTATT_CHAIN_PROJECT) with a fixed title prefix (AIWERKSTATT_CHAIN_TITLE_PREFIX),
    # standard models only, no attachments; reads and follows up on its own tasks only.
    # Unset project or prefix = always 403. Own write rate limit. No other route.
    "chain": frozenset({"thread_create", "thread_get", "thread_comment"}),
    # peer: for parallel agents that hand each other a note. One route only (thread_peer_note):
    # a note from one OPEN task to a different OPEN task. No create, no stop, no read.
    "peer": frozenset({"thread_peer_note"}),
    # app: for a self-hosted app instance. Bound to one project + one instance (stored with the token):
    # submit a wish and read the state of its own wishes. Nothing else (docs/app-feedback.md).
    "app": frozenset({"app_wish_create", "app_wish_list", "app_wish_get"}),
}
API_ENDPOINTS["coordinator"] |= {"app_wish_pending", "app_wish_release", "app_wish_resolve", "app_wish_image"}
# review runner (docs/review-runner.md): a coordinator hands over commits, reads jobs and records findings; the mode
# switch stays sign-in only (admins)
API_ENDPOINTS["coordinator"] |= {"review_status", "review_handover", "review_jobs_list", "review_job_get",
                                 "review_step_log", "review_finding", "review_cancel", "review_flow_view"}
# company core (docs/firm-core.md): a coordinator reads the service register and the event feed; nothing else
API_ENDPOINTS["coordinator"] |= {"firm_register_list", "firm_events_list", "firm_view_get"}
# flow and capacity views (docs/firm-flow.md): a coordinator reads both, the department switch is sign-in only
API_ENDPOINTS["coordinator"] |= {"firm_flow_get", "firm_capacity_get"}
# update watch (docs/update-watch.md): a coordinator may read the watch list, never change it
API_ENDPOINTS["coordinator"] |= {"firm_update_watch_get", "firm_update_watch_run", "firm_related_get"}
# night report (docs/notify.md): a coordinator reads the reports; ticking, running and the notifier settings are sign-in only
API_ENDPOINTS["coordinator"] |= {"firm_reports_list", "firm_report_get"}
# decision register and request book (docs/firm-book.md): a coordinator reads and PROPOSES, an admin decides
API_ENDPOINTS["coordinator"] |= {"firm_decisions_list", "firm_decision_get", "firm_requests_list", "firm_request_get",
                                 "firm_proposals_list", "firm_proposal_create"}
# chief (docs/firm-plans.md): the Chief agent reads projects, tasks, plans, the register and the event feed and WRITES plan
# drafts, nothing else. It can never approve, pause, withdraw, change a priority or an option, change settings or release.
API_ENDPOINTS["coordinator"] |= {"firm_plans_list", "firm_plan_get", "firm_plan_schedule", "firm_plan_diff"}
API_ENDPOINTS["chief"] = frozenset({"projects_list", "project_detail", "thread_get", "firm_register_list",
                                    "firm_events_list", "firm_plans_list", "firm_plan_get", "firm_plan_schedule", "firm_plan_diff",
                                    "firm_plans_validate",
                                    "firm_plan_draft"})
API_WRITES = {"coordinator": frozenset({"thread_create", "thread_comment"}),
              "chief": frozenset({"firm_plan_draft"}),
              "reporter": frozenset({"thread_create", "thread_comment"}),
              "chain": frozenset({"thread_create", "thread_comment"}),
              "peer": frozenset({"thread_peer_note"}),
              "app": frozenset({"app_wish_create"})}
API_WRITES["coordinator"] = API_WRITES["coordinator"] | {"app_wish_release", "app_wish_resolve",
                                                         "review_handover", "review_finding", "review_cancel",
                                                         "firm_proposal_create"}
API_BLOCKLIST = {s.strip() for s in os.environ.get("AIWERKSTATT_API_BLOCKLIST", "").split(",") if s.strip()}
WRITE_LIMIT = service_token.WriteLimiter()
REPORTER_LIMIT = service_token.WriteLimiter(service_token.reporter_rate())
CHAIN_LIMIT = service_token.WriteLimiter(service_token.chain_rate())
PEER_LIMIT = service_token.WriteLimiter(service_token.peer_rate())
APP_LIMIT = service_token.WriteLimiter(service_token.app_rate())
CHIEF_LIMIT = service_token.WriteLimiter(service_token.chief_rate())
PEER_NOTE_MAX = 4000


@app.before_request
def _service_token_gate():
    """Resolve a bearer token once per request (a signed-in session always wins). Unknown
    tokens leave the request anonymous. Known ones are remembered for the audit log; a
    coordinator's writes beyond the hourly limit answer 429 before anything happens."""
    g.api_token = None
    h = request.headers.get("Authorization", "")
    if not h.startswith("Bearer ") or session.get("user"):
        return None
    tok = store.api_token_lookup(h[7:].strip())
    if not tok:
        return None
    g.api_token = tok
    if tok["disabled"] or request.endpoint not in API_ENDPOINTS.get(tok["profile"], ()):
        return None   # the route itself answers 401: a token is no user here
    if tok["profile"] == "app":
        # only from allowed networks (socket address, never a forwarding header) and with a bounded body
        if not app_feedback.net_ok(request.remote_addr):
            return jsonify(error="Not allowed from this network."), 403
        if request.method == "POST" and (request.content_length or 0) > app_feedback.REQUEST_MAX:
            return jsonify(error="Request too large."), 413
    if request.endpoint in API_WRITES.get(tok["profile"], ()):
        limiter = {"reporter": REPORTER_LIMIT, "chain": CHAIN_LIMIT, "peer": PEER_LIMIT, "app": APP_LIMIT,
                   "chief": CHIEF_LIMIT}.get(tok["profile"], WRITE_LIMIT)
        ok, retry = limiter.allow(tok["name"])
        if not ok:
            resp = jsonify(error="Too many requests from this service token. Try again later.")
            resp.status_code = 429
            resp.headers["Retry-After"] = str(retry)
            return resp
    return None


def _audit_project():
    va = request.view_args or {}
    if va.get("pid"):
        return va["pid"]
    if va.get("tid") is not None:
        th = db.query_one("SELECT project_id FROM threads WHERE id=?", (va["tid"],))
        return th["project_id"] if th else None
    return None


@app.after_request
def _service_token_audit(resp):
    """Append every request made with a known token to the audit log (never the token)."""
    tok = getattr(g, "api_token", None)
    if tok:
        try:
            project = _audit_project()
        except Exception:   # the audit must never turn a response into an error
            project = None
        service_token.audit({
            "at": store.now(), "token": tok["name"], "profile": tok["profile"],
            "disabled": bool(tok["disabled"]), "method": request.method,
            "route": request.url_rule.rule if request.url_rule else None,
            "path": request.path, "project": project, "status": resp.status_code})
    return resp


def _api_user():
    tok = getattr(g, "api_token", None)
    if not tok or tok["disabled"] or request.endpoint not in API_ENDPOINTS.get(tok["profile"], ()):
        return None
    name = tok["name"]
    return {"name": name.capitalize(), "role": "member", "emoji": "🤖", "api": True,
            "service": name, "profile": tok["profile"]}


def _coordinator():
    u = current_user()
    return bool(u and u.get("api") and u.get("profile") == "coordinator")


def _reporter():
    u = current_user()
    return bool(u and u.get("api") and u.get("profile") == "reporter")


def _reporter_project():
    return os.environ.get("AIWERKSTATT_REPORTER_PROJECT", "").strip()


def _reporter_owns(tid):
    """True when the thread exists and was created by the calling reporter or chain token."""
    th = db.query_one("SELECT origin FROM threads WHERE id=?", (tid,))
    return bool(th and th["origin"] and th["origin"] == _origin())


def _chain():
    u = current_user()
    return bool(u and u.get("api") and u.get("profile") == "chain")


def _chain_project():
    return os.environ.get("AIWERKSTATT_CHAIN_PROJECT", "").strip()


def _chain_prefix():
    return os.environ.get("AIWERKSTATT_CHAIN_TITLE_PREFIX", "")


def _chain_unreviewed():
    """Chain tasks go through the review gate unless the operator explicitly turns it off
    with AIWERKSTATT_CHAIN_REVIEW=off (then they run like coordinator tasks)."""
    return _chain() and os.environ.get("AIWERKSTATT_CHAIN_REVIEW", "on").strip().lower() == "off"


def _chain_plan_projects():
    """Projects a multi-project plan may file into (AIWERKSTATT_CHAIN_PLAN_PROJECTS, comma separated)."""
    return {x.strip() for x in os.environ.get("AIWERKSTATT_CHAIN_PLAN_PROJECTS", "").split(",") if x.strip()}


def _chain_plan_excluded():
    """Projects no chain token may ever touch (AIWERKSTATT_CHAIN_PLAN_EXCLUDED); beats every other rule."""
    return {x.strip().lower() for x in os.environ.get("AIWERKSTATT_CHAIN_PLAN_EXCLUDED", "").split(",") if x.strip()}


def _chain_plan_prefix():
    return os.environ.get("AIWERKSTATT_CHAIN_PLAN_PREFIX", "")


def _chain_scope_prefix(pid):
    """Title prefix required for a chain task in project ``pid``; None = this project is not reachable.
    The collecting project takes the chain prefix, a listed plan project the plan prefix, an excluded
    project nothing. Unset project list or prefix = nowhere."""
    if pid.lower() in _chain_plan_excluded():
        return None
    if pid in _chain_plan_projects():
        return _chain_plan_prefix() or None
    if _chain_project() and pid == _chain_project():
        return _chain_prefix() or None
    return None


def _chain_request_ok(p, d, title, prefix=None):
    """Every limit of a chain task in one place. False = answer 403. ``prefix`` is the scope prefix of the target
    project (see _chain_scope_prefix); without it the collecting-project rule applies."""
    if prefix is None:
        prefix = _chain_prefix()
        if not _chain_project():
            return False
    if not prefix or not title.startswith(prefix):
        return False
    if d.get("files") or d.get("attachments") or d.get("attachment"):
        return False   # no attachments of any kind
    spec = providers.get_spec(p["provider"])
    model = (d.get("model") or "").strip() if isinstance(d.get("model"), (str, type(None))) else None
    effort = (d.get("effort") or "").strip() if isinstance(d.get("effort"), (str, type(None))) else None
    if model is None or effort is None or spec is None:
        return False
    if model and model != automode.AUTO_MODEL and model not in {m.id for m in spec.models if m.in_auto or m.chain_ok}:
        return False   # only the standard list: no special-purpose or legacy model
    return not effort or effort in spec.efforts


def _origin():
    """Origin of a task created in this request: "api:<service>" for a token, else None.
    Bound to the token alone; no request field can set or clear it."""
    u = current_user()
    if u and u.get("api"):
        return "api:%s" % (u.get("service") or u["name"]).strip().lower()
    return None


def _restricted_origin():
    """The origin when this request creates a restricted task (restricted token), else None."""
    return None if (_coordinator() or _chain_unreviewed()) else _origin()


def _snapshot_or_none(pid):
    """Take the review snapshot of a project before a restricted task may change it.
    Returns an error response when that fails (the caller then refuses: fail closed)."""
    try:
        review.ensure_snapshot(pid)
    except OSError:
        return jsonify(error="Could not snapshot the project workspace for review, so the "
                             "task was not created. Nothing was changed."), 500
    return None


def current_user():
    if session.get("user"):
        return store.get_user(session.get("user"))
    return _api_user()


def _blocked(pid):
    """The blocklist applies to restricted tokens only; a coordinator sees every project."""
    u = current_user()
    return bool(u and u.get("api") and u.get("profile") != "coordinator" and pid in API_BLOCKLIST)


def login_required(fn):
    @wraps(fn)
    def wrap(*a, **k):
        if not current_user():
            return jsonify(error="Please sign in.", need_login=True), 401
        return fn(*a, **k)
    return wrap


# ---------- sign-in security: role table, CSRF, fresh confirmation (docs/sign-in-security.md) ----------
# One gate before every route (after the service-token gate above): firm/access.py decides for every endpoint.
security_api.install(app, lambda: current_user())


def admin_required(fn):
    @wraps(fn)
    def wrap(*a, **k):
        u = current_user()
        if not u:
            return jsonify(error="Please sign in.", need_login=True), 401
        if u["role"] != "admin":
            return jsonify(error="Admins only."), 403
        return fn(*a, **k)
    return wrap


# ---------- provider credentials ----------

def provider_creds(provider_id):
    """Env vars to hand a run, from the private secret store. Never persisted elsewhere."""
    spec = providers.get_spec(provider_id)
    if not spec:
        return {}
    env = {}
    key = store.get_secret("provider:%s:key" % provider_id)
    oauth = store.get_secret("provider:%s:oauth" % provider_id)
    if key and spec.key_env:
        env[spec.key_env] = key
    if oauth:
        env["CLAUDE_CODE_OAUTH_TOKEN" if provider_id == "claude" else (spec.key_env or "OAUTH_TOKEN")] = oauth
    return env


def provider_connected(provider_id):
    spec = providers.get_spec(provider_id)
    if spec and not spec.auth_modes:
        return True   # demo — no credentials needed (always runnable)
    return store.provider_connected(provider_id)


def any_real_connected():
    """True once at least one credential-based provider (Claude/OpenAI/Gemini) is
    connected. Used to retire the zero-key demo from the choosers."""
    return any(store.provider_connected(s.id) for s in providers.all_specs() if s.auth_modes)


# ---------- auth routes ----------

@app.get("/api/health")
def health():
    try:
        st = store.secret_status(max_age=30)
        secrets_state = {"ok": bool(st["ok"]), "reason": st["reason"]}
    except Exception as e:  # noqa: BLE001 - health must answer
        secrets_state = {"ok": False, "reason": "secret status unavailable (%s)" % type(e).__name__}
    return jsonify(ok=True, version=config.VERSION,
                   providers=[s.id for s in providers.all_specs()],
                   secrets=secrets_state, docker=ORCH.docker_status())


@app.errorhandler(store.SecretKeyError)
def secret_key_error(e):
    """A secret cannot be stored with the key at hand (missing or different key file): say what to restore, never a
    value. 503: the store is unavailable until the key is back."""
    return jsonify(error=str(e), code="secret_key"), 503


@app.get("/api/me")
def me():
    u = current_user()
    if not u:
        users = store.list_users()
        first_run = len(users) == 1 and users[0].get("must_change")
        return jsonify(logged_in=False,
                       users=[{"name": x["name"], "emoji": x.get("emoji", "🙂")} for x in users],
                       first_run=bool(first_run))
    out = dict(logged_in=True, user=store.public_user(u), firm=firm_switches.state())
    if u["role"] == "admin" and not u.get("api"):
        # the setup entry (docs/firm-setup.md): absent for an instance that never touched the company and has it off
        st = firm_setup.status()
        if st["available"]:
            out["setup"] = st
    if security_api.on() and not u.get("api"):
        out["security"] = security_api.me_security(u)
    return jsonify(out)


# ---- plan status as reported by the unmodified CLI during runs (planlimit.py; no sign-in, no provider call) ----
@app.get("/api/planlimit")
@login_required
def planlimit_status():
    return jsonify(planlimit.get_status(current_user()["name"]))


@app.post("/api/login")
def login():
    d = request.get_json(force=True) or {}
    if security_api.on():
        return security_api.login(d)
    # the sign-in limits hold in every mode (security review A1): PINs can be four digits
    addr, who = security_api.client_addr(), firm_auth.key(str(d.get("name") or "")[:64])
    for brake, k in ((firm_auth.LOGIN_BY_ADDR, addr), (firm_auth.LOGIN_BY_NAME, who)):
        retry = brake.retry_after(k)
        if retry:
            resp = jsonify(error="Too many attempts. Wait a moment and try again.", retry_after=int(retry))
            resp.status_code = 429
            resp.headers["Retry-After"] = str(int(retry))
            return resp
    u = store.verify(d.get("name"), d.get("pin"))
    if not u:
        firm_auth.LOGIN_BY_ADDR.fail(addr)
        firm_auth.LOGIN_BY_NAME.fail(who)
        return jsonify(error="Wrong name or PIN."), 401
    firm_auth.LOGIN_BY_NAME.clear(who)
    session["user"] = u["name"]
    session.permanent = True
    return jsonify(user=store.public_user(u))


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.post("/api/me/pin")
@login_required
def change_pin():
    d = request.get_json(force=True) or {}
    try:
        store.set_pin(current_user()["name"], d.get("pin"))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True)


# ---------- users (admin) ----------

@app.get("/api/users")
@admin_required
def users_list():
    users = store.list_users()
    if security_api.on():
        for u in users:
            u["second_factor"] = firm_auth.has_factor(u["name"])
    return jsonify(users=users)


@app.post("/api/users")
@admin_required
def users_add():
    d = request.get_json(force=True) or {}
    if d.get("role") == "guest" and not security_api.on():
        return jsonify(error="The guest role needs the sign-in security of the company part."), 400
    try:
        u = store.add_user(d.get("name"), d.get("pin"), d.get("role", "member"), d.get("emoji", "🙂"),
                           allow_guest=security_api.on())
    except ValueError as e:
        return jsonify(error=str(e)), 400
    if security_api.on():
        firm_auth.note(current_user()["name"], "users.add", firm_auth.actor(u["name"]), {"role": u["role"]})
    return jsonify(user=u), 201


@app.delete("/api/users/<name>")
@admin_required
def users_remove(name):
    if name.lower() == current_user()["name"].lower():
        return jsonify(error="You can't remove yourself."), 400
    try:
        store.remove_user(name)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    if security_api.on():
        firm_auth.note(current_user()["name"], "users.remove", firm_auth.actor(name))
    return jsonify(ok=True)


# ---------- providers ----------

@app.get("/api/providers")
@login_required
def providers_list():
    real = any_real_connected()
    out = []
    for s in providers.all_specs():
        d = s.public()
        d["connected"] = provider_connected(s.id)
        # `available` = offer this as a choice. The demo retires once a real
        # provider is connected; it returns when no credential is left.
        d["available"] = (not real) if not s.auth_modes else d["connected"]
        d["credential"] = provider_signin.view(s.id) if s.auth_modes else None
        d["signin"] = s.id in provider_signin.SIGNIN_PROVIDERS and SIGNIN.available()
        if s.id == copilot_provider.PROVIDER_ID:
            d["copilot"] = _copilot_public()
        out.append(d)
    return jsonify(providers=out)


# ---------- GitHub Copilot settings (docs/providers-copilot.md) ----------

_COPILOT_SETTINGS = "provider:copilot:settings"


def _copilot_settings():
    """{"host": "" or https://<name>.ghe.com, "models": [model ids the organization allows]} (admin-maintained)."""
    raw = store.get_secret(_COPILOT_SETTINGS)
    try:
        d = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        d = {}
    d = d if isinstance(d, dict) else {}
    host = d.get("host") if copilot_provider.host_ok(d.get("host")) else ""
    return {"host": host or "", "models": copilot_provider.clean_models(d.get("models"))}


def _copilot_refresh():
    """Offer copilot-auto, the models the admin listed and the models runs really used. Never raises."""
    try:
        st = _copilot_settings()
        learned = planlimit.copilot_models()
        return copilot_provider.set_models(st["models"] + [m for m in learned if m not in st["models"]])
    except Exception:
        return []


def _copilot_public():
    st = _copilot_settings()
    learned = planlimit.copilot_models()
    _copilot_refresh()
    month, account = None, None
    try:
        acct = firm_accounts.account_for("", "copilot") if firm_switches.enabled("accounts") else None
        if acct:
            month = planlimit.copilot_month(acct["id"], acct["secret_ref"] != "own", acct.get("budget_credits"))
            account = {"id": acct["id"], "name": acct["name"], "kind": acct["kind"],
                       "budget_credits": acct.get("budget_credits")}
        else:
            month = planlimit.copilot_month()
    except Exception:
        month = None
    return {"host": st["host"], "models": st["models"], "learned_models": learned, "month": month,
            "account": account, "network": runner_network.status()}


@app.put("/api/providers/copilot/settings")
@admin_required
def copilot_settings_put():
    """Company host (GitHub Enterprise Cloud with data residency) and the model ids the organization allows."""
    d = request.get_json(silent=True) or {}
    cur = _copilot_settings()
    host = cur["host"]
    if "host" in d:
        host = str(d.get("host") or "").strip().rstrip("/")
        if not copilot_provider.host_ok(host):
            return jsonify(error="The address must look like https://<name>.ghe.com (or stay empty for github.com).",
                           code="host"), 400
    models = cur["models"]
    if "models" in d:
        raw = d.get("models")
        if isinstance(raw, str):
            raw = raw.replace(",", " ").split()
        if not isinstance(raw, list):
            return jsonify(error="models must be a list of model ids.", code="models"), 400
        bad = [m for m in raw if not copilot_provider.MODEL_RE.match(str(m or "").strip())]
        if bad:
            return jsonify(error="Some model ids contain characters that are not allowed.", code="models"), 400
        models = copilot_provider.clean_models(raw)
    store.set_secret(_COPILOT_SETTINGS, json.dumps({"host": host, "models": models}, sort_keys=True))
    _copilot_refresh()
    return jsonify(ok=True, copilot=_copilot_public())


def _helper_env(provider):
    """Extra environment of a sign-in/test helper: company proxy + certificate; Copilot: the company host."""
    env = runner_network.env()
    if provider == copilot_provider.PROVIDER_ID:
        host = _copilot_settings()["host"]
        if host:
            env["WK_COPILOT_HOST"] = host
    return env


def _probe_result(provider, status):
    """A Copilot test call brings the account's quota reading and the models it ran on: keep both."""
    if provider == copilot_provider.PROVIDER_ID and planlimit.write_copilot_probe(status):
        _copilot_refresh()


def _provider_env(provider, acct):
    """Orchestrator hook: non-secret run environment per provider. Copilot: the company host and an AI-credit cap per
    run, so one run can never spend more than what is left of the account's monthly budget (docs/providers-copilot.md)."""
    if provider != copilot_provider.PROVIDER_ID:
        return {}
    env = {}
    host = _copilot_settings()["host"]
    if host:
        env["COPILOT_GH_HOST"] = host
    if os.environ.get("AIWERKSTATT_COPILOT_GITHUB_MCP") == "1":
        env["AIWERKSTATT_COPILOT_GITHUB_MCP"] = "1"   # opt-in: the CLI's built-in GitHub MCP server (acts on GitHub as you)
    caps = []
    try:
        per_run = int(os.environ.get("AIWERKSTATT_COPILOT_MAX_CREDITS_PER_RUN", "0") or 0)
    except ValueError:
        per_run = 0
    if per_run >= 30:
        caps.append(per_run)
    if acct and acct.get("id"):
        a = firm_accounts.get(acct["id"]) if firm_switches.enabled("accounts") else None
        if a:
            m = planlimit.copilot_month(a["id"], a["secret_ref"] != "own", a.get("budget_credits"))
            if m and m.get("remaining") is not None and m.get("basis") in ("plan", "own_budget") \
                    and not (m["basis"] == "plan" and m.get("overage_allowed")):
                caps.append(max(30, int(m["remaining"])))    # 30 = the CLI's smallest session cap
    if caps:
        env["WK_MAX_AI_CREDITS"] = str(min(caps))
    return env


@app.post("/api/providers/<pid>/credentials")
@admin_required
def providers_connect(pid):
    spec = providers.get_spec(pid)
    if not spec:
        return jsonify(error="Unknown provider."), 404
    d = request.get_json(force=True) or {}
    mode = d.get("mode", "api_key")
    value = provider_signin.clean(d.get("value"))
    found = provider_signin.classify(pid, value)
    # The format decides the slot; "mode" only says what the person meant. An API key pasted as a subscription
    # token costs extra per use, so it needs an explicit yes ("accept_api_key").
    if not found["use"]:
        return jsonify(error="That doesn't look like a valid key or token.", kind=found["kind"]), 400
    if found["use"] == "api_key" and mode == "oauth" and not d.get("accept_api_key"):
        return jsonify(error="That is an API key, not a subscription token. API keys are billed per use.",
                       kind="api_key", need_accept=True), 400
    if found["use"] == "api_key" and not spec.validate_key(value):
        return jsonify(error="That key doesn't match the expected format.", kind=found["kind"]), 400
    provider_signin.save(pid, value, by=current_user()["name"], source="paste")
    PROBES.start(pid)
    return jsonify(ok=True, connected=True, credential=provider_signin.view(pid))


@app.post("/api/providers/<pid>/replace")
@admin_required
def providers_replace(pid):
    """Swap the stored key or token: the new one is tested first, the old one stays until that test worked."""
    spec = providers.get_spec(pid)
    if not spec:
        return jsonify(error="Unknown provider."), 404
    if pid not in provider_signin.SIGNIN_PROVIDERS:
        return jsonify(error="cannot_test", code="cannot_test"), 409
    d = request.get_json(silent=True) or {}
    value = provider_signin.clean(d.get("value"))
    found = provider_signin.classify(pid, value)
    if not found["use"]:
        return jsonify(error="format", code="format", kind=found["kind"]), 400
    if found["use"] == "api_key" and found["kind"] == "api_key" and pid == "claude" and not d.get("accept_api_key"):
        slot_now = provider_signin.stored(pid)[0]
        if slot_now != "api_key":
            return jsonify(error="need_accept", code="need_accept", kind="api_key", need_accept=True), 400
    if found["use"] == "api_key" and not spec.validate_key(value):
        return jsonify(error="format", code="format", kind=found["kind"]), 400
    try:
        ok, result, cred = provider_signin.replace(pid, value, by=current_user()["name"], probes=PROBES)
    except store.SecretKeyError as e:
        return jsonify(error="secret_key", code="secret_key", detail=str(e)), 500
    if not ok:
        return jsonify(error="probe_failed", code="probe_failed", result=result, kept=bool(cred), credential=cred), 422
    return jsonify(ok=True, result=result, credential=cred)


@app.delete("/api/providers/<pid>/credentials")
@admin_required
def providers_disconnect(pid):
    provider_signin.forget(pid)
    return jsonify(ok=True)


# ---------- guided subscription sign-in + format check + test call (docs/providers.md) ----------

def _signin_launcher():
    """Where the sign-in helper runs: a fresh agent-runner container, or a child process in development/tests."""
    if os.environ.get("AIWERKSTATT_SIGNIN_LOCAL") == "1":
        return provider_signin.LocalLauncher()
    o = globals().get("ORCH")
    if o is None or getattr(o, "_client", None) is None:
        return None
    return provider_signin.DockerLauncher(o._client, config.AGENT_RUNNER_IMAGE, orch.VOL_EVENTS,
                                          orch.EVENTS_BIND, orch.APP_UID)


def _signin_dir():
    if os.environ.get("AIWERKSTATT_SIGNIN_DIR"):
        return os.environ["AIWERKSTATT_SIGNIN_DIR"]
    if os.environ.get("AIWERKSTATT_SIGNIN_LOCAL") == "1":
        return os.path.join(config.DATA, "signin")
    return os.path.join(orch.EVENTS_BIND, "signin")


def _signin_token(user, pid, token, source):
    provider_signin.save(pid, token, by=user, source=source)
    PROBES.start(pid)


SIGNIN = provider_signin.Flows(_signin_launcher, _signin_dir(), _signin_token, env_fn=_helper_env)
PROBES = provider_signin.Probes(_signin_launcher, _signin_dir(), env_fn=_helper_env, on_result=_probe_result)


def _signin_error(e):
    return jsonify(error=e.code, code=e.code), e.status


@app.post("/api/providers/<pid>/check")
@admin_required
def providers_check(pid):
    """Format check while typing: what was pasted, nothing is stored and nothing is sent anywhere."""
    if not providers.get_spec(pid):
        return jsonify(error="Unknown provider."), 404
    d = request.get_json(silent=True) or {}
    return jsonify(provider_signin.classify(pid, d.get("value")))


@app.post("/api/providers/<pid>/signin")
@admin_required
def providers_signin_start(pid):
    try:
        return jsonify(SIGNIN.start(current_user()["name"], pid))
    except provider_signin.SigninError as e:
        return _signin_error(e)


@app.get("/api/providers/<pid>/signin/<sid>")
@admin_required
def providers_signin_get(pid, sid):
    try:
        out = SIGNIN.get(sid, current_user()["name"])
    except provider_signin.SigninError as e:
        return _signin_error(e)
    if out["state"] == "connected":
        out["credential"] = provider_signin.view(pid)
    return jsonify(out)


@app.post("/api/providers/<pid>/signin/<sid>/code")
@admin_required
def providers_signin_code(pid, sid):
    d = request.get_json(silent=True) or {}
    try:
        return jsonify(SIGNIN.submit_code(sid, current_user()["name"], d.get("code")))
    except provider_signin.SigninError as e:
        return _signin_error(e)


@app.delete("/api/providers/<pid>/signin/<sid>")
@admin_required
def providers_signin_cancel(pid, sid):
    try:
        return jsonify(SIGNIN.cancel(sid, current_user()["name"]))
    except provider_signin.SigninError as e:
        return _signin_error(e)


@app.post("/api/providers/<pid>/probe")
@admin_required
def providers_probe(pid):
    try:
        state = PROBES.start(pid)
    except provider_signin.SigninError as e:
        return _signin_error(e)
    return jsonify(state=state, credential=provider_signin.view(pid))


# ---------- projects ----------

def _reading_setting_available():
    """The per-project reading proof setting exists only while the company knowledge area is on."""
    try:
        return bool(firm_knowledge.enabled())
    except Exception:
        return False


def _shape_project(p):
    d = dict(p)
    d["descr"] = p.get("descr")
    d["live_port"] = p.get("port")
    d["live_url"] = "http://%s:%s" % (config.PUBLIC_HOST, p["port"]) if p.get("port") else None
    d["live_ready"] = bool(p.get("live_ready"))
    d["mine"] = bool(current_user() and p.get("created_by") == current_user()["name"])
    kn = _reading_setting_available()
    d["reading_proof_setting"] = kn
    d["reading_proof"] = ((p.get("reading_proof") or "") if kn else "")
    return d


@app.get("/api/projects")
@login_required
def projects_list():
    me_name = current_user()["name"]
    out = []
    for p in engine.list_projects():
        if _blocked(p["id"]):
            continue
        d = _shape_project(p)
        threads = engine.list_threads(p["id"])
        d["threads"] = len(threads)
        d["active"] = engine.project_active(p["id"], ORCH._alive(p["id"]) is not None)
        d["unread"] = engine.project_unread(p["id"], me_name)
        out.append(d)
    return jsonify(projects=out, me=me_name)


@app.post("/api/projects")
@login_required
def projects_create():
    d = request.get_json(force=True) or {}
    name = (d.get("name") or "").strip()
    if not name:
        return jsonify(error="Please give the project a name."), 400
    provider = d.get("provider") or "demo"
    if not provider_connected(provider):
        return jsonify(error="Connect that AI provider first (⚙️ Providers)."), 409
    p = engine.create_project(name, d.get("emoji"), d.get("desc"), current_user()["name"],
                              provider=provider, model=d.get("model"), effort=d.get("effort", ""))
    idea = (d.get("idea") or "").strip()
    if idea:
        origin = _origin()
        if origin:
            err = _snapshot_or_none(p["id"])
            if err:
                engine.delete_project(p["id"])
                return err
        engine.create_thread(p, "Let's go 🚀", idea, current_user()["name"], origin=origin)
    return jsonify(project=_shape_project(p)), 201


# ---------- import of existing projects (docs/project-import.md) ----------

def _import_provider(d):
    """(provider, model, error response) for an import: the same rule as a new project."""
    provider = d.get("provider") or "demo"
    if not provider_connected(provider):
        return None, None, (jsonify(error="Connect that AI provider first (⚙️ Providers)."), 409)
    return provider, d.get("model"), None


def _import_failed(e):
    dup = getattr(e, "duplicate", None)
    if dup:    # the page offers "Open it" with a link to the project that already holds this
        return jsonify(error=str(e), duplicate=dup), getattr(e, "status", 400)
    return jsonify(error=str(e)), getattr(e, "status", 400)


@app.get("/api/import/sources")
@login_required
def import_sources():
    """What can be imported here: the mounted folder, editor storage, the connected GitHub account."""
    roots = project_import.roots()
    return jsonify(roots=[{"id": r["id"], "label": r["label"]} for r in roots],
                   folder_hint=project_import.import_dir(), github=publish.github_connected(),
                   limit_mb=project_import.max_bytes() // (1024 * 1024))


@app.get("/api/import/scan")
@login_required
def import_scan():
    try:
        return jsonify(projects=project_import.scan(request.args.get("root") or "mounted"))
    except project_import.ImportRefused as e:
        return _import_failed(e)


@app.get("/api/import/workspaces")
@login_required
def import_workspaces():
    try:
        return jsonify(groups=project_import.editor_workspaces(request.args.get("root") or "mounted"))
    except project_import.ImportRefused as e:
        return _import_failed(e)


@app.post("/api/import/repo")
@login_required
def import_repo():
    d = request.get_json(force=True) or {}
    provider, model, err = _import_provider(d)
    if err:
        return err
    try:
        res = project_import.import_repo(d.get("url"), current_user()["name"], provider, model,
                                         token=d.get("token"), use_github=bool(d.get("use_github")),
                                         name=(d.get("name") or "").strip() or None, force=bool(d.get("force")))
    except project_import.ImportRefused as e:
        return _import_failed(e)
    except (OSError, subprocess.SubprocessError) as e:
        return jsonify(error="The import failed: %s" % str(e)[:200]), 502
    res["project"] = _shape_project(res["project"])
    return jsonify(res), 201


@app.post("/api/import/folders")
@login_required
def import_folders():
    """Import every ticked folder (a scan or workspace entry); one result row each, a failure never stops the rest."""
    d = request.get_json(force=True) or {}
    items = d.get("items") if isinstance(d.get("items"), list) else []
    if not items or len(items) > 50:
        return jsonify(error="Tick between 1 and 50 projects."), 400
    provider, model, err = _import_provider(d)
    if err:
        return err
    out = []
    for it in items:
        it = it if isinstance(it, dict) else {}
        row = {"root": str(it.get("root") or "mounted"), "path": str(it.get("path") or "")}
        try:
            res = project_import.import_folder(row["root"], row["path"], current_user()["name"], provider, model,
                                               force=bool(it.get("force")))
            res["project"] = _shape_project(res["project"])
            row.update(ok=True, **res)
        except project_import.ImportRefused as e:
            row.update(ok=False, error=str(e), status=getattr(e, "status", 400))
            if getattr(e, "duplicate", None):
                row["duplicate"] = e.duplicate
        except OSError as e:
            row.update(ok=False, error="The copy failed: %s" % str(e)[:200], status=500)
        out.append(row)
    return jsonify(results=out), 201 if any(r["ok"] for r in out) else 400



@app.get("/api/projects/<pid>")
@login_required
def project_detail(pid):
    p = engine.get_project(pid)
    if not p:
        abort(404)
    if _blocked(pid):
        abort(403)
    return jsonify(project=_shape_project(p),
                   threads=engine.list_threads(pid, current_user()["name"]),
                   publish=publish.pub_status(pid))


@app.post("/api/projects/<pid>/settings")
@login_required
def project_settings(pid):
    p = engine.get_project(pid)
    if not p:
        abort(404)
    if current_user()["role"] != "admin" and p.get("created_by") != current_user()["name"]:
        return jsonify(error="Only the owner or an admin can change this."), 403
    d = request.get_json(force=True) or {}
    prov = d.get("provider")
    if prov and not provider_connected(prov):
        return jsonify(error="Connect that provider first."), 409
    if "reading_proof" in d:
        if not _reading_setting_available():
            return jsonify(error="The reading proof setting needs the company knowledge area."), 409
        try:
            engine.set_reading_proof(pid, d.get("reading_proof"))
        except ValueError as e:
            return jsonify(error=str(e)), 400
    if prov or d.get("model") is not None or d.get("effort") is not None:
        p = engine.set_project_settings(pid, provider=prov, model=d.get("model"), effort=d.get("effort"))
    else:
        p = engine.get_project(pid)
    return jsonify(ok=True, project=_shape_project(p))


@app.delete("/api/projects/<pid>")
@login_required
def project_delete(pid):
    p = engine.get_project(pid)
    if not p:
        abort(404)
    if current_user()["role"] != "admin" and p.get("created_by") != current_user()["name"]:
        return jsonify(error="Only the owner or an admin can delete this."), 403
    tids = engine.delete_project(pid)
    ORCH.purge_project(pid, tids)
    review.drop_snapshot(pid)
    return jsonify(ok=True)


# ---------- threads ----------

def _requested(d, key):
    """Per-task model/effort are admin-only (like the project setting); ignored for members.
    A coordinator token may choose them too (it dispatches work like an admin would)."""
    return d.get(key) if current_user()["role"] == "admin" or _coordinator() or _chain() else None


@app.post("/api/projects/<pid>/threads")
@login_required
def thread_create(pid):
    p = engine.get_project(pid)
    if not p:
        abort(404)
    if _blocked(pid):
        abort(403)
    if _reporter() and pid != _reporter_project():
        abort(403)   # a reporter files into the one intake project; unset = nowhere
    chain_prefix = _chain_scope_prefix(pid) if _chain() else None
    if _chain() and chain_prefix is None:
        abort(403)   # the chain: its collecting project or a listed plan project; unset or excluded = nowhere
    d = request.get_json(force=True) or {}
    title = (d.get("title") or "").strip()
    body = (d.get("request") or d.get("body") or "").strip()
    if _chain() and not _chain_request_ok(p, d, title, chain_prefix):
        abort(403)
    if not title or not body:
        return jsonify(error="Title and request are required."), 400
    if not provider_connected(p["provider"]):
        return jsonify(error="Connect this project's AI provider first."), 409
    machine = (d.get("machine") or "").strip() if isinstance(d.get("machine"), str) else ""
    folder = (d.get("folder") or "").strip() if isinstance(d.get("folder"), str) else ""
    if machine:
        # a target machine (docs/remote-machines.md): people only, and only one this project has a grant for
        if current_user().get("api"):
            return jsonify(error="Service tokens cannot name a machine."), 403
        try:
            machines_core.validate_attach(pid, machine, folder)
        except machines_core.Error as e:
            return jsonify(error=str(e)), e.status
    if _restricted_origin():
        err = _snapshot_or_none(pid)
        if err:
            return err
    res = engine.create_thread(p, title, body, current_user()["name"],
                               model=_requested(d, "model"), effort=_requested(d, "effort"),
                               origin=_origin(),
                               profile=engine.COORDINATOR if _chain_unreviewed()
                               else current_user().get("profile"))
    if machine:
        machines_core.attach_thread(res["thread_id"], pid, machine, folder, current_user()["name"])
    return jsonify(number=res["thread_id"], id=res["thread_id"]), 201


# ---------- app feedback intake (docs/app-feedback.md) ----------

def _wish_instance(pid):
    """(project, instance) of the calling app token when it matches ``pid``, else None (403)."""
    u = current_user()
    tok = getattr(g, "api_token", None)
    if not (u and u.get("api") and u.get("profile") == "app" and tok):
        return None
    if not (tok.get("project") and tok.get("instance")) or tok["project"] != pid:
        return None
    return tok["project"], tok["instance"], tok["name"]


def _wish_running(thread_id):
    return bool(db.query_one("SELECT 1 FROM tasks WHERE thread_id=? AND (started_at IS NOT NULL OR status IN "
                             "('running','retrying','done'))", (thread_id,)))


def _wish_admin(fn):
    """A signed-in admin or a coordinator token. An app token is never one of them."""
    @wraps(fn)
    def wrap(*a, **k):
        u = current_user()
        if not u:
            return jsonify(error="Please sign in.", need_login=True), 401
        if not ((not u.get("api") and u["role"] == "admin") or _coordinator()):
            return jsonify(error="Admins only."), 403
        return fn(*a, **k)
    return wrap


def _wish_start(row):
    """Turn a wish into a restricted task (review gate on: the text comes from a third party).
    One task per wish. -> (thread id or None, error text or None)."""
    p = engine.get_project(row["project"])
    if not p:
        return None, "project not found"
    if not provider_connected(p["provider"]):
        return None, "provider not connected"
    if _snapshot_or_none(p["id"]):
        return None, "workspace snapshot failed"
    wish = {"text": row["text"], "context": json.loads(row["context"] or "{}")}
    title = "App wish: " + (row["text"].splitlines()[0][:60] or "wish")
    tid = app_feedback.claim(row["id"], lambda r: engine.create_thread(
        p, title, app_feedback.fence(wish), "App feedback", origin="api:%s" % r["token"])["thread_id"])
    return tid, None


@app.post("/api/app-feedback/<pid>/wishes")
@login_required
def app_wish_create(pid):
    who = _wish_instance(pid)
    if not who:
        abort(403)
    project, instance, token = who
    if not engine.get_project(project):
        abort(404)
    try:
        wish, image, ext = app_feedback.validate(request.get_json(silent=True))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    row, created = app_feedback.submit(project, instance, token, wish, image, ext)
    if created:
        reason = app_feedback.screen(wish["text"])
        if reason:
            app_feedback.hold(row["id"], reason)
        elif app_feedback.mode_for(project) == "auto":
            _, err = _wish_start(row)
            if err:
                app_feedback.hold(row["id"], err)
    return jsonify(id=row["id"], status="submitted"), (201 if created else 200)


@app.get("/api/app-feedback/<pid>/wishes")
@login_required
def app_wish_list(pid):
    who = _wish_instance(pid)
    if not who:
        abort(403)
    return jsonify(wishes=[app_feedback.public(r, _wish_running) for r in app_feedback.own(who[0], who[1])])


@app.get("/api/app-feedback/<pid>/wishes/<wid>")
@login_required
def app_wish_get(pid, wid):
    who = _wish_instance(pid)
    if not who:
        abort(403)
    row = app_feedback.get(wid)
    if not row or row["project"] != who[0] or row["instance"] != who[1]:
        abort(404)   # another instance's wish looks like an unknown one
    return jsonify(app_feedback.public(row, _wish_running))


@app.get("/api/app-feedback/<pid>/pending")
@_wish_admin
def app_wish_pending(pid):
    return jsonify(wishes=[app_feedback.review_view(r, _wish_running) for r in app_feedback.pending(pid)])


@app.get("/api/app-feedback/<pid>/wishes/<wid>/image")
@_wish_admin
def app_wish_image(pid, wid):
    row = app_feedback.get(wid)
    if not row or row["project"] != pid or not row["image"]:
        abort(404)
    return send_from_directory(app_feedback.IMAGE_DIR, row["image"])


@app.post("/api/app-feedback/<pid>/wishes/<wid>/release")
@_wish_admin
def app_wish_release(pid, wid):
    row = app_feedback.get(wid)
    if not row or row["project"] != pid:
        abort(404)
    if row["thread_id"] or row["status"] != "submitted":
        return jsonify(error="Already released or closed.", thread=row["thread_id"]), 409
    tid, err = _wish_start(row)
    if err:
        return jsonify(error=err), 409
    return jsonify(ok=True, thread=tid), 201


@app.post("/api/app-feedback/<pid>/wishes/<wid>/resolve")
@_wish_admin
def app_wish_resolve(pid, wid):
    row = app_feedback.get(wid)
    if not row or row["project"] != pid:
        abort(404)
    d = request.get_json(silent=True) or {}
    try:
        row = app_feedback.resolve(wid, d.get("status"), d.get("version"), d.get("answer"))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(app_feedback.public(row, _wish_running))


@app.get("/api/threads/<int:tid>")
@login_required
def thread_get(tid):
    if (_reporter() or _chain()) and not _reporter_owns(tid):
        abort(403)   # also for unknown ids: no probing which tasks exist
    tl = engine.thread_timeline(tid)
    if not tl:
        abort(404)
    th = db.query_one("SELECT project_id FROM threads WHERE id=?", (tid,))
    if th and _blocked(th["project_id"]):
        abort(403)
    p = engine.get_project(th["project_id"]) if th else None
    tl["project_id"] = th["project_id"] if th else None
    tl["live_port"] = p.get("port") if p else None
    tl["live_url"] = ("http://%s:%s" % (config.PUBLIC_HOST, p["port"])) if p and p.get("port") else None
    tl["live_ready"] = bool(p.get("live_ready")) if p else False
    return jsonify(tl)


@app.post("/api/threads/<int:tid>/comment")
@login_required
def thread_comment(tid):
    if (_reporter() or _chain()) and not _reporter_owns(tid):
        abort(403)
    th = db.query_one("SELECT project_id FROM threads WHERE id=?", (tid,))
    if not th:
        abort(404)
    d = request.get_json(force=True) or {}
    text = (d.get("text") or "").strip()
    if not text:
        return jsonify(error="Empty message."), 400
    if engine.get_review(tid):   # restricted task: the follow-up is restricted too
        err = _snapshot_or_none(th["project_id"])
        if err:
            return err
    engine.create_comment(engine.get_project(th["project_id"]), tid, text, current_user()["name"],
                          model=_requested(d, "model"), effort=_requested(d, "effort"),
                          origin=_origin())
    return jsonify(ok=True), 201


@app.post("/api/threads/<int:tid>/review")
@admin_required
def thread_review(tid):
    """Approve or reject a restricted task. Sign-in only: never in API_ENDPOINTS, and a
    token user is refused explicitly as well."""
    u = current_user()
    if u.get("api"):
        return jsonify(error="Reviews need a signed-in admin."), 403
    th = db.query_one("SELECT project_id FROM threads WHERE id=?", (tid,))
    if not th:
        abort(404)
    pid = th["project_id"]
    decision = ((request.get_json(force=True, silent=True) or {}).get("decision") or "").strip()
    if decision not in ("approve", "reject"):
        return jsonify(error="Decision must be approve or reject."), 400
    with _review_lock:   # one decision at a time (a double click must not decide twice)
        return _decide(tid, pid, decision, u)


_review_lock = threading.Lock()


def _decide(tid, pid, decision, u):
    rv = engine.get_review(tid)
    if not rv or rv["state"] != "pending":
        return jsonify(error="This task is not awaiting review."), 409
    deploying = False
    if decision == "approve":
        engine.set_review(tid, "approved", u["name"])
        if not engine.project_held(pid):
            review.drop_snapshot(pid)
            threading.Thread(target=_deploy_now, args=(pid, tid), daemon=True,
                             name="review-deploy").start()
            deploying = True
    else:
        try:
            review.restore_snapshot(pid)
        except OSError:
            return jsonify(error="Could not restore the previous state. The task is still "
                                 "awaiting review and nothing went live."), 500
        engine.set_review(tid, "rejected", u["name"])
        if not engine.project_held(pid):
            review.drop_snapshot(pid)
    return jsonify(ok=True, review=engine.get_review(tid), deploying=deploying)


@app.post("/api/threads/<int:tid>/compact")
@login_required
def thread_compact(tid):
    th = db.query_one("SELECT project_id FROM threads WHERE id=?", (tid,))
    if not th:
        abort(404)
    if not engine.thread_session(tid):
        return jsonify(error="No open session to compact."), 409
    engine.enqueue_compact(engine.get_project(th["project_id"]), tid)
    return jsonify(ok=True), 202


@app.post("/api/threads/<int:tid>/stop")
@login_required
def thread_stop(tid):
    th = db.query_one("SELECT project_id FROM threads WHERE id=?", (tid,))
    if not th:
        abort(404)
    engine.enqueue_stop(engine.get_project(th["project_id"]), tid)
    return jsonify(ok=True), 202


@app.post("/api/coordinator/threads/<int:tid>/stop")
@login_required
def thread_stop_coordinator(tid):
    """Stop a task WITH a reason (and optionally the thread that continues the work). Only for
    the trusted coordinator token or a signed-in admin; every other token profile never gets
    here (401, the route is not in its endpoint list). The plain stop route stays sign-in only."""
    u = current_user()
    if not (_coordinator() or u["role"] == "admin"):
        return jsonify(error="Coordinator or admin only."), 403
    th = db.query_one("SELECT project_id FROM threads WHERE id=?", (tid,))
    if not th:
        abort(404)
    d = request.get_json(force=True, silent=True) or {}
    reason = d.get("reason")
    reason = reason.strip() if isinstance(reason, str) else ""
    if not 4 <= len(reason) <= 500:
        return jsonify(error="A reason of 4 to 500 characters is required."), 400
    repl = d.get("replacement")
    if repl in (None, ""):
        repl = None
    else:
        if isinstance(repl, bool) or not isinstance(repl, (int, str)) or not str(repl).lstrip("#").isdigit():
            return jsonify(error="replacement must be a thread id."), 400
        repl = int(str(repl).lstrip("#"))
        if not db.query_one("SELECT id FROM threads WHERE id=?", (repl,)):
            return jsonify(error="Unknown replacement thread."), 404
    note = "⏹️ stopped by the coordinator: %s" % reason
    if repl:
        note += " (continued in #%d)" % repl
    engine.enqueue_stop(engine.get_project(th["project_id"]), tid, note=note)
    service_token.stop_log({"at": store.now(), "thread": tid, "project": th["project_id"],
                            "by": u["name"], "reason": reason, "replacement": repl})
    return jsonify(ok=True, thread=tid, replacement=repl), 202


@app.post("/api/threads/<int:tid>/peer-note")
@login_required
def thread_peer_note(tid):
    """A note from one open task to ANOTHER open task. Only for the "peer" token profile.
    Body {"from": <own thread id>, "text": "..."}.
    The receiver gets the text prefixed with "from #<id>:". It never stops anything, never moves
    a task up the queue, never creates a task and takes no attachments. Targets that wait for a
    review decision are refused (409): a note must not slip past the review gate."""
    u = current_user()
    if not (u and u.get("api") and u.get("profile") == "peer"):
        return jsonify(error="Peer notes need a peer token."), 403
    d = request.get_json(force=True, silent=True) or {}
    src = d.get("from")
    if isinstance(src, bool) or not isinstance(src, (int, str)) or not str(src).lstrip("#").isdigit():
        return jsonify(error="from must be the sending thread id."), 400
    src = int(str(src).lstrip("#"))
    text = d.get("text")
    text = text.strip() if isinstance(text, str) else ""
    if not text or len(text) > PEER_NOTE_MAX:
        return jsonify(error="text of 1 to %d characters is required." % PEER_NOTE_MAX), 400
    if d.get("files") or d.get("attachments") or d.get("attachment"):
        return jsonify(error="No attachments in peer notes."), 400
    if src == tid:
        return jsonify(error="A task cannot send a note to itself."), 400
    th = db.query_one("SELECT project_id FROM threads WHERE id=?", (tid,))
    sender = db.query_one("SELECT project_id FROM threads WHERE id=?", (src,))
    if not th or not sender:
        abort(404)
    if not (engine.thread_is_open(src) and engine.thread_is_open(tid)):
        return jsonify(error="Sender and receiver must both be open tasks."), 409
    if engine.get_review(tid):
        return jsonify(error="The receiving task is restricted (review gate)."), 409
    note = "\u21b3 from #%d: %s" % (src, text)
    engine.create_comment(engine.get_project(th["project_id"]), tid, note, current_user()["name"],
                          origin=_origin())
    service_token.peer_log({"at": store.now(), "token": u["name"], "from": src, "to": tid,
                            "project": th["project_id"], "chars": len(text)})
    return jsonify(ok=True, thread=tid, **{"from": src}), 201


@app.post("/api/threads/<int:tid>/seen")
@login_required
def thread_seen(tid):
    engine.mark_seen(tid, current_user()["name"])
    return jsonify(ok=True)


@app.get("/api/threads/<int:tid>/live")
@login_required
def thread_live(tid):
    try:
        offset = int(request.args.get("offset", 0))
    except (TypeError, ValueError):
        offset = 0
    return jsonify(engine.read_live(tid, offset))


# ---------- live activity, usage, rate-limit (visibility) ----------

@app.get("/api/projects/<pid>/activity")
@login_required
def project_activity(pid):
    if not engine.get_project(pid):
        abort(404)
    return jsonify(activity=engine.project_activity(pid))


@app.get("/api/projects/<pid>/vault")
@login_required
def project_vault(pid):
    """📚 The project's shared knowledge base (what agents accumulate across runs)."""
    if not engine.get_project(pid):
        abort(404)
    return jsonify(engine.vault_read(pid))


@app.get("/api/usage")
@login_required
def usage():
    return jsonify(engine.usage_summary())


TEST_RUNNER_FRESH_S = 120
TEST_RUNNER_FIELDS = ("load", "cores", "psi_cpu", "psi_io", "ram_free_gb", "cpu_percent", "test_runs", "max_runs")


def test_runner_status():
    """The load of the optional second test machine, read from the collector file named by
    AIWERKSTATT_TEST_RUNNER_STATUS (scripts/test-runner). None when unset or unreadable. `fresh` is true while
    the collector's last successful sample is younger than 120 s; `stand` is that sample's unix time."""
    path = os.environ.get("AIWERKSTATT_TEST_RUNNER_STATUS", "").strip()
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    stand = d.get("stand")
    stand = stand if isinstance(stand, (int, float)) and not isinstance(stand, bool) else None
    out = {k: d.get(k) for k in TEST_RUNNER_FIELDS}
    q = d.get("queue") if isinstance(d.get("queue"), dict) else {}
    n = q.get("length")
    out["queue_waiting"] = n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0   # FIFO queue (0.24.0), count only
    out["stand"] = int(stand) if stand is not None else None
    out["fresh"] = bool(d.get("ok")) and stand is not None and 0 <= time.time() - stand < TEST_RUNNER_FRESH_S
    return out


@app.get("/api/pool")
@admin_required
def pool():
    """Agents at work: how many of the fixed worker slots are busy, how many orders wait.
    With a configured test runner collector the answer also carries an optional `test_runner` field."""
    snap = ORCH.pool_snapshot()
    tr = test_runner_status()
    if tr is not None:
        snap = dict(snap, test_runner=tr)
    return jsonify(snap)


@app.post("/api/queue/<int:thread_id>/priority")
@admin_required
def queue_priority_set(thread_id):
    """The one write path for the priority of a WAITING order. Body: {"action": "urgent"|"normal"|"front"|"up"|"down"|
    "end"|"position", "position": n}. Admins only. A running order is never touched (409: it does not wait)."""
    d = request.get_json(silent=True) or {}
    try:
        res = queue_priority.change(orch.PRIORITY_FILE, orch.TASK_QUEUE, thread_id, d.get("action"),
                                    current_user()["name"], position=d.get("position"))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except LookupError as e:
        return jsonify(error=str(e)), 409
    return jsonify(res)


@app.get("/api/pool/slots")
@admin_required
def pool_slots_get():
    """Active worker slots (admins): ``active`` of ``max``; ``configurable`` is false for an unlimited pool."""
    return jsonify(dict(pool_slots.view(orch.MAX_PARALLEL_RUNS), max=max(orch.MAX_PARALLEL_RUNS, 0)))


@app.post("/api/pool/slots")
@admin_required
def pool_slots_set():
    """The one write path for the active slot count. Body: {"active": 0..max}. Admins only.
    Runs that are already working are never aborted; the change only decides what may START."""
    d = request.get_json(silent=True) or {}
    try:
        change = pool_slots.set_active(d.get("active"), orch.MAX_PARALLEL_RUNS, current_user()["name"])
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True, change=change, **dict(pool_slots.view(orch.MAX_PARALLEL_RUNS), max=max(orch.MAX_PARALLEL_RUNS, 0)))


@app.get("/api/quota")
@admin_required
def quota_get():
    """Quota controller view (format quota-controller/1): target curve of the week, state, slots, events. Admins only."""
    v = quota_controller.view()
    v["per_account"] = quota_accounts.enabled()     # the per-account controllers replace this one (docs/quota-accounts.md)
    return jsonify(v)


@app.post("/api/quota")
@admin_required
def quota_set():
    """The one write path of the controller setting. Body: {"mode": "off"|"observe"|"on", "param": {...}, "source": "auto"|
    "file"|"planlimit"|"none", "source_user": "<name>", "reason": "<text>"}. Admins only; every change is logged."""
    d = request.get_json(silent=True) or {}
    try:
        change = quota_controller.settings_change(current_user()["name"], mode=d.get("mode"), param=d.get("param"),
                                                  source=d.get("source"), source_user=d.get("source_user"),
                                                  reason=d.get("reason"))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    slots = _quota_slots_after_mode(d, change)
    return jsonify(ok=True, change=change, slots_after=slots, **quota_controller.view())


def _quota_slots_after_mode(body, change):
    """Switching the controller to "off" hands the slots back: the controller may have switched the pool down, and with it off
    nobody would ever switch it up again. Sets the pool to its maximum unless the call names ``active`` itself; "observe" and
    "on" leave the slots as they are and the text says so. -> {"active": n|None, "text": str}"""
    mx = max(orch.MAX_PARALLEL_RUNS, 0)
    if not mx:
        return {"active": None, "text": "The pool is unlimited."}
    cur = pool_slots.limit(mx)
    if change.get("changed") and change.get("after") == "off" and change.get("before") != "off":
        if body.get("active") is None and cur is not None and cur < mx:
            try:
                pool_slots.set_active(mx, mx, current_user()["name"])
                cur = mx
                return {"active": cur, "text": "Controller off: all %d slots released." % mx}
            except ValueError:
                pass
        elif body.get("active") is not None:
            try:
                pool_slots.set_active(body.get("active"), mx, current_user()["name"])
                cur = pool_slots.limit(mx)
            except ValueError as e:
                return {"active": cur, "text": "Slots unchanged: %s." % e}
    text = "Slots unchanged: %s of %d active." % (cur if cur is not None else mx, mx)
    return {"active": cur, "text": text}


@app.get("/api/model-usage")
@login_required
def model_usage():
    """🤖 Auto-mode overview: which model·intensity combo ran most (incl. auto share)."""
    return jsonify(store.model_usage_stats())


@app.get("/api/limit")
@login_required
def limit():
    return jsonify(engine.limit_status())


# ---------- self-update check (admin) ----------

_update_cache = {"at": 0, "data": None}


NOTES_MAX = 20000   # characters of release notes shipped to the update dialog


def _release_info(force=False):
    """The release check (1 h cache). ``force`` asks GitHub right now. Also used by the automatic night update."""
    now = time.time()
    if not force and _update_cache["data"] and now - _update_cache["at"] < 3600:
        return _update_cache["data"]
    data = {"current": config.VERSION, "latest": None, "update_available": False,
            "url": "https://github.com/%s/releases" % config.REPO_SLUG, "notes": ""}
    if not force and not config.UPDATE_CHECK:
        # AIWERKSTATT_UPDATE_CHECK=off: the automatic check never contacts GitHub.
        # Only the "Check for updates" button (force=1) asks, on the admin's own click.
        return dict(data, check_disabled=True)
    try:
        # releases/latest only ever names a promoted release — the same target the updater installs.
        r = requests.get("https://api.github.com/repos/%s/releases/latest" % config.REPO_SLUG,
                         headers={"Accept": "application/vnd.github+json", "User-Agent": "AIWerkstatt"},
                         timeout=10)
        if r.status_code == 200:
            body = r.json()
            tag = (body.get("tag_name") or "").lstrip("v")
            data["latest"] = tag or None
            if tag and tag != config.VERSION:
                data["update_available"] = _newer(tag, config.VERSION)
                data["url"] = body.get("html_url") or data["url"]
                # The release text is the CHANGELOG section of that tag (release.yml uses it as the body).
                data["notes"] = str(body.get("body") or "")[:NOTES_MAX]
                data["published_at"] = body.get("published_at")
    except (requests.RequestException, ValueError):
        pass
    _update_cache.update(at=now, data=data)
    return data


@app.get("/api/update")
@login_required
def update_check():
    # `?force=1` bypasses the 1-hour cache so the "Check for updates" button always
    # asks GitHub live (a plain reload keeps using the cache — that's the fast path).
    return jsonify(_with_guard(_release_info(bool(request.args.get("force")))))


def _live_runs():
    if ORCH._client is None:
        return 0
    try:
        return sum(ORCH._live_by_role())
    except Exception:
        return 0


def _with_guard(data):
    out = dict(data)
    out["guard"] = update_guard.status(_live_runs())
    out["held"] = update_settings.held()   # the version an admin keeps: no banner, no update until released
    return out


def _updater():
    """The updater container, or None."""
    if ORCH._client is None:
        return None
    try:
        return ORCH._client.containers.get("aiwerkstatt-updater")
    except Exception:
        return None


NO_UPDATER_TEXT = ("The updater isn't set up on this install yet. Choose “Set up the updater”, then update again.")


def _start_updater(kind="update"):
    """Exec the self-update script in the updater sidecar (detached). Returns an error text or None.
    ``kind`` "rollback" goes back to the previous version instead (``self-update.sh --rollback``)."""
    c = _updater()
    if c is None:
        return NO_UPDATER_TEXT
    cmd = ["sh", "/project/scripts/self-update.sh"] + (["--rollback"] if kind == "rollback" else [])
    try:
        c.exec_run(cmd, detach=True, environment={"UPDATE_REPO": config.REPO_SLUG})
    except Exception as e:
        return "Could not start the update: %s" % e
    return None


def _read_update_result():
    c = _updater()
    if c is None:
        return ""
    res = c.exec_run(["cat", update_guard.RESULT_IN_UPDATER])
    out = getattr(res, "output", None)
    if out is None and isinstance(res, tuple):
        out = res[1]
    return out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out or "")


def _busy_text(n):
    return ("%d task%s still working. Updating now would interrupt %s. Choose “Update after current tasks”: "
            "new tasks wait, the running ones finish, then the update starts by itself."
            % (n, " is" if n == 1 else "s are", "it" if n == 1 else "them"))


@app.post("/api/update/install")
@admin_required
def update_install():
    """Start the one-click update, or arm it for after the current tasks.

    Body ``{"when": "now"}`` (default): refused with 409 while agent runs work — an update must never cut a
    running task off. ``{"when": "after_tasks"}``: new tasks wait, running ones finish, then the update starts by
    itself (cancel with DELETE). The script runs in the updater sidecar and replaces this process a minute
    later; the UI polls /api/health and reloads when the new version answers."""
    if ORCH._client is None:
        return jsonify(error="Docker is unavailable."), 503
    body = request.get_json(silent=True) or {}
    when = body.get("when") or "now"
    if when not in ("now", "after_tasks"):
        return jsonify(error="`when` must be `now` or `after_tasks`."), 400
    if _updater() is None:
        return jsonify(error=NO_UPDATER_TEXT, code="no_updater"), 409
    if update_guard.phase() == "install":
        return jsonify(error="An update is already running.", code="installing"), 409
    if update_settings.held():
        return jsonify(error="Version %s is held. Release the hold first." % update_settings.held(), code="held"), 409
    user = current_user()["name"]
    target = (_update_cache.get("data") or {}).get("latest")
    st = update_guard.status(_live_runs())
    if when == "after_tasks":
        update_guard.schedule(user, target, config.VERSION)
        return jsonify(ok=True, scheduled=True, guard=update_guard.status(_live_runs())), 202
    if st["running"] > 0:
        return jsonify(error=_busy_text(st["running"]), code="busy", running=st["running"],
                       waiting=st["waiting"], can_schedule=True), 409
    update_guard.begin_install(user, target, config.VERSION)
    err = _start_updater()
    if err:
        update_guard.clear({"code": "error", "text": err})
        return jsonify(error=err), 500
    return jsonify(ok=True), 202


@app.delete("/api/update/install")
@admin_required
def update_cancel():
    """Cancel "update after current tasks". A running install cannot be cancelled."""
    if update_guard.phase() == "install":
        return jsonify(error="The update is already running and can't be cancelled.", code="installing"), 409
    if not update_guard.cancel():
        return jsonify(error="No update is scheduled."), 404
    return jsonify(ok=True, guard=update_guard.status(_live_runs()))


@app.get("/api/update/status")
@admin_required
def update_status():
    return jsonify(update_guard.status(_live_runs()))


def _previous_version():
    """The version the updater could go back to (``self-update.sh --previous``), or None."""
    c = _updater()
    if c is None:
        return None
    try:
        res = c.exec_run(["sh", "/project/scripts/self-update.sh", "--previous"])
        out = getattr(res, "output", None)
        if out is None and isinstance(res, tuple):
            out = res[1]
        text = out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out or "")
    except Exception:
        return None
    v = text.strip().splitlines()[-1].strip() if text.strip() else ""
    return v if re.fullmatch(r"\d+\.\d+\.\d+", v) else None


def _audit_update(actor, action, detail=""):
    try:
        firm_audit.append(actor, action, "update", detail)
    except Exception:   # the audit must never break the update
        pass


def _update_settings_view():
    st = update_settings.read()
    la = update_settings.last_auto()
    return {"auto": bool(st.get("auto")), "hold": update_settings.held(), "current": config.VERSION,
            "window": "%02d:%02d-%02d:%02d" % (update_settings.WINDOW[0] // 60, update_settings.WINDOW[0] % 60,
                                               update_settings.WINDOW[1] // 60, update_settings.WINDOW[1] % 60),
            "check_enabled": bool(config.UPDATE_CHECK), "updater": _updater() is not None,
            "previous": _previous_version(), "last_auto": la}


@app.get("/api/update/settings")
@admin_required
def update_settings_get():
    return jsonify(_update_settings_view())


@app.put("/api/update/settings")
@admin_required
def update_settings_put():
    """Body ``{"auto": bool}`` switches the automatic night update, ``{"hold": bool}`` keeps (or releases) the running version."""
    d = request.get_json(silent=True) or {}
    user = current_user()["name"]
    if "auto" in d:
        if not isinstance(d["auto"], bool):
            return jsonify(error="`auto` must be true or false."), 400
        update_settings.set_auto(d["auto"])
        _audit_update(user, "update.auto_switch", "on" if d["auto"] else "off")
    if "hold" in d:
        if not isinstance(d["hold"], bool):
            return jsonify(error="`hold` must be true or false."), 400
        update_settings.set_hold(config.VERSION if d["hold"] else None)
        _audit_update(user, "update.hold", config.VERSION if d["hold"] else "released")
    return jsonify(_update_settings_view())


@app.post("/api/update/rollback")
@admin_required
def update_rollback():
    """Go back to the previous version with the same care as an update (same guard: never during running tasks).

    Body ``{"when": "now" | "after_tasks"}``. Afterwards the app holds that version until an admin releases it."""
    if ORCH._client is None:
        return jsonify(error="Docker is unavailable."), 503
    body = request.get_json(silent=True) or {}
    when = body.get("when") or "now"
    if when not in ("now", "after_tasks"):
        return jsonify(error="`when` must be `now` or `after_tasks`."), 400
    if _updater() is None:
        return jsonify(error=NO_UPDATER_TEXT, code="no_updater"), 409
    if update_guard.phase() == "install":
        return jsonify(error="An update is already running.", code="installing"), 409
    prev = _previous_version()
    if not prev:
        return jsonify(error="There is no previous version to go back to.", code="no_previous"), 409
    user = current_user()["name"]
    _audit_update(user, "update.rollback", "%s -> %s" % (config.VERSION, prev))
    st = update_guard.status(_live_runs())
    if when == "after_tasks":
        update_guard.schedule(user, prev, config.VERSION, kind="rollback")
        return jsonify(ok=True, scheduled=True, guard=update_guard.status(_live_runs())), 202
    if st["running"] > 0:
        return jsonify(error=_busy_text(st["running"]), code="busy", running=st["running"],
                       waiting=st["waiting"], can_schedule=True), 409
    update_guard.begin_install(user, prev, config.VERSION, kind="rollback")
    err = _start_updater("rollback")
    if err:
        update_guard.clear({"code": "error", "text": err})
        return jsonify(error=err), 500
    return jsonify(ok=True, target=prev), 202


@app.post("/api/update/setup-updater")
@admin_required
def update_setup_updater():
    """Add the update sidecar to an install that lacks it (one click; see backend/updater_setup.py)."""
    if ORCH._client is None:
        return jsonify(error="Docker is unavailable."), 503
    try:
        result = updater_setup.setup(ORCH._client)
    except updater_setup.SetupError as e:
        return jsonify(error=str(e)), 409
    _audit_update(current_user()["name"], "update.setup_updater", result)
    return jsonify(ok=True, result=result)


_auto_tick = {"at": 0.0}


def _auto_update_tick(now=None):
    """Background: install the stable version by itself at night when an admin switched that on.

    Same checked run as a click (the updater sidecar); stands back for a hold, a switched-off update search, running
    work, a version that is younger than a day and a version that was already tried. A scheduled automatic update
    that is still waiting for tasks when the window ends is cancelled."""
    now = now if now is not None else time.time()
    st = update_settings.read()
    if not st.get("auto"):
        return None
    g = update_guard.read()
    if g.get("phase") == "drain" and g.get("by") == "auto" and not update_settings.in_window(now):
        update_guard.cancel()
        return "cancelled"
    if now - _auto_tick["at"] < 60:
        return None
    _auto_tick["at"] = now
    if not update_settings.in_window(now) or not config.UPDATE_CHECK:
        return None
    info = _release_info()
    ok, why = update_settings.auto_decision(info, config.VERSION, update_guard.phase(now), _updater() is not None,
                                            st, now, config.UPDATE_CHECK)
    if not ok:
        return why
    latest = info.get("latest")
    update_settings.record_auto(latest, now)
    if update_guard.schedule("auto", latest, config.VERSION):
        _audit_update("auto", "update.auto", "%s -> %s" % (config.VERSION, latest))
        return "scheduled"
    return None


def _update_tick():
    """Background: start a scheduled update once the runs are done; finish the install hold on the updater's result."""
    if ORCH._client is None:   # no Docker (tests, broken setup): nothing to start, nothing to read
        return
    update_guard.tick(_live_runs(), _start_updater, _read_update_result)
    _auto_update_tick()


def _newer(a, b):
    def parts(v):
        out = []
        for x in v.split("."):
            try:
                out.append(int(x))
            except ValueError:
                out.append(0)
        return out
    return parts(a) > parts(b)


# ---------- GitHub account (for publishing) ----------

@app.get("/api/github")
@login_required
def github_status():
    return jsonify(connected=publish.github_connected(), login=publish.github_login())


@app.post("/api/github")
@admin_required
def github_connect():
    d = request.get_json(force=True) or {}
    token = (d.get("token") or "").strip()
    if len(token) < 20:
        return jsonify(error="That doesn't look like a GitHub token."), 400
    try:
        info = publish.connect_github(token)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True, login=info["login"])


@app.delete("/api/github")
@admin_required
def github_disconnect():
    publish.disconnect_github()
    return jsonify(ok=True)


# ---------- publish & release a project ----------

def _may_publish(pid):
    p = engine.get_project(pid)
    if not p:
        abort(404)
    u = current_user()
    if u["role"] != "admin" and p.get("created_by") != u["name"]:
        return None
    return p


@app.post("/api/projects/<pid>/publish/scan")
@login_required
def publish_scan(pid):
    if not _may_publish(pid):
        return jsonify(error="Only the owner or an admin can publish."), 403
    return jsonify(scan=publish.scan_project(pid), has_files=publish.has_files(pid))


@app.get("/api/projects/<pid>/publish/export")
@login_required
def publish_export(pid):
    if not _may_publish(pid):
        return jsonify(error="Only the owner or an admin can export."), 403
    if not publish.has_files(pid):
        return jsonify(error="No files to export yet."), 400
    buf = publish.zip_project(pid)
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name="%s.zip" % pid, max_age=0)


_HELD = "A task from a service token is awaiting review in this project. Approve or reject it first."


@app.post("/api/projects/<pid>/publish")
@login_required
def publish_go(pid):
    if current_user().get("api"):
        return jsonify(error="Publishing needs a signed-in user."), 403
    p = _may_publish(pid)
    if not p:
        return jsonify(error="Only the owner or an admin can publish."), 403
    if engine.project_held(pid):
        return jsonify(error=_HELD), 409
    if not publish.github_connected():
        return jsonify(error="Connect a GitHub account first (⚙️ Providers → GitHub)."), 409
    d = request.get_json(force=True) or {}
    repo = (d.get("repo") or pid).strip()
    private = bool(d.get("private"))
    # replacing an existing repository that this project never published to: admins only, and only when asked
    replace = bool(d.get("replace_existing")) and current_user().get("role") == "admin"
    try:
        res = publish.publish_project(pid, p["name"], repo, private, replace)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True, **res, status=publish.pub_status(pid))


@app.post("/api/projects/<pid>/release")
@login_required
def release_go(pid):
    if current_user().get("api"):
        return jsonify(error="Releasing needs a signed-in user."), 403
    if not _may_publish(pid):
        return jsonify(error="Only the owner or an admin can release."), 403
    if engine.project_held(pid):
        return jsonify(error=_HELD), 409
    d = request.get_json(force=True) or {}
    try:
        res = publish.release_project(pid, d.get("version", ""), d.get("notes", ""),
                                      str(d.get("commit") or ""))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True, **res, status=publish.pub_status(pid))


# ---------- file browser (read-only, from the project workspace) ----------

_FILES_SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", ".cache", "dist"}
_TEXT_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".md", ".txt", ".css", ".scss",
             ".html", ".htm", ".xml", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".sh",
             ".env", ".sql", ".csv", ".vue", ".svelte", ".rs", ".go", ".rb", ".php",
             ".gitignore", ".dockerignore"}


def _safe(root, rel):
    rel = (rel or "").replace("\\", "/").lstrip("/")
    full = os.path.realpath(os.path.join(root, rel))
    root_real = os.path.realpath(root)
    return full if (full == root_real or full.startswith(root_real + os.sep)) else None


@app.get("/api/projects/<pid>/files")
@login_required
def project_files(pid):
    p = engine.get_project(pid)
    if not p:
        abort(404)
    root = os.path.join(WORKSPACES, pid)
    if not os.path.isdir(root):
        return jsonify(available=False, reason="No files yet.", path="", entries=[])
    full = _safe(root, request.args.get("path", ""))
    if not full or not os.path.exists(full):
        return jsonify(error="Not found."), 404
    if not os.path.isdir(full):
        return jsonify(error="Not a folder."), 400
    entries = []
    for name in os.listdir(full):
        if name in _FILES_SKIP:
            continue
        fp = os.path.join(full, name)
        try:
            st = os.stat(fp)
        except OSError:
            continue
        isdir = stat.S_ISDIR(st.st_mode)
        entries.append({"name": name, "dir": isdir, "size": 0 if isdir else st.st_size,
                        "mtime": int(st.st_mtime)})
    entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
    rel = os.path.relpath(full, root)
    return jsonify(available=True, path="" if rel == "." else rel.replace("\\", "/"), entries=entries)


@app.get("/api/projects/<pid>/files/raw")
@login_required
def project_file_raw(pid):
    if not engine.get_project(pid):
        abort(404)
    root = os.path.join(WORKSPACES, pid)
    full = _safe(root, request.args.get("path", ""))
    if not full or not os.path.isfile(full):
        abort(404)
    base = os.path.basename(full)
    ext = os.path.splitext(base)[1].lower()
    ctype, _ = mimetypes.guess_type(base)
    as_text = ext in _TEXT_EXT or base.startswith(".")
    if as_text:
        ctype = "text/plain"
    elif ctype is None:
        ctype = "application/octet-stream"
    resp = send_file(full, mimetype=ctype, as_attachment=(request.args.get("dl") == "1"),
                     download_name=base, max_age=0, conditional=True)
    if as_text:
        resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = "sandbox allow-scripts allow-popups allow-forms allow-modals;"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


# ---------- company core (docs/firm-core.md) ----------
# Every route answers 404 while the master switch AIWERKSTATT_FIRM or its area switch is off, before
# any sign-in check: with the switch off the app looks exactly as it did without the company core.

def _firm_gate(area):
    def deco(fn):
        @wraps(fn)
        def wrap(*a, **k):
            if not firm_switches.enabled(area):
                return jsonify(error="Not found."), 404
            return fn(*a, **k)
        return wrap
    return deco


def _firm_reader(fn):
    """A signed-in admin, a coordinator token or the Chief token (read only)."""
    @wraps(fn)
    def wrap(*a, **k):
        u = current_user()
        if not u:
            return jsonify(error="Please sign in.", need_login=True), 401
        if not (_coordinator() or _is_chief() or (not u.get("api") and u["role"] == "admin")):
            return jsonify(error="Admins only."), 403
        return fn(*a, **k)
    return wrap


def _int_arg(name, default, lo, hi):
    try:
        v = int(request.args.get(name, default))
    except (TypeError, ValueError):
        return None
    return max(lo, min(v, hi))


def _chief_card():
    """State of the Chief for its card, or None while the Chief area is off (the card then says "not set up")."""
    if not firm_chief.enabled():
        return None
    try:
        p = engine.get_project(firm_chief.PROJECT)
        return firm_chief.card(model=(p or {}).get("model") or None, alive=ORCH._alive(firm_chief.PROJECT) is not None)
    except Exception:    # a database hiccup must not hide the org chart
        return None


def _firm_project_name(slug):
    try:
        p = engine.get_project(slug) if slug else None
    except Exception:    # a database hiccup must not hide the org chart
        p = None
    return ((p or {}).get("name") or "").strip()[:60]


@app.get("/api/firm")
@_firm_gate(None)
def firm_view_get():
    """The company view for the org chart (docs/firm-view.md). Admin and member see everything, a coordinator token
    reads it, any other role (guest) gets the skeleton without content; anonymous callers get 401."""
    u = current_user()
    if not u:
        return jsonify(error="Please sign in.", need_login=True), 401
    api_user = bool(u.get("api"))
    if api_user and not _coordinator():
        return jsonify(error="Not allowed for this token."), 403
    services = firm_register.entries() if firm_switches.enabled("register") else []
    return jsonify(firm_view.build(ORCH.pool_snapshot(), services, role="member" if api_user else u.get("role"),
                                   project_name=_firm_project_name, chief=_chief_card(),
                                   can_control=not api_user and u.get("role") == "admin"))


@app.get("/api/firm/related")
@_firm_gate(None)
def firm_related_get():
    """Related apps for the company page (docs/related-apps.md). Same readers as the company view."""
    u = current_user()
    if not u:
        return jsonify(error="Please sign in.", need_login=True), 401
    if u.get("api") and not _coordinator():
        return jsonify(error="Not allowed for this token."), 403
    can_edit = not u.get("api") and u.get("role") == "admin"
    if not (u.get("api") or u.get("role") in firm_view.CONTENT_ROLES):
        return jsonify(apps=[], can_edit=False)
    return jsonify(apps=firm_related.view(), can_edit=can_edit,
                   items=firm_related.get() if can_edit else [])


@app.put("/api/firm/related")
@_firm_gate(None)
@admin_required
def firm_related_put():
    """Replace the list (admin). Body ``{apps: [{name, url, health_url?}]}``."""
    d = request.get_json(silent=True) or {}
    try:
        items = firm_related.put(d.get("apps"))
    except firm_related.RelatedError as e:
        return jsonify(error=str(e)), 400
    if firm_switches.enabled("audit"):
        firm_audit.append(current_user()["name"], "related.set", "related_apps", "%d apps" % len(items))
    return jsonify(ok=True, items=items, apps=firm_related.view())


@app.get("/api/firm/reports")
@_firm_gate("reports")
@_firm_reader
def firm_reports_list():
    """The night reports, newest first (docs/notify.md). Admin or a coordinator token; a member does not see them."""
    s = firm_notify.settings()
    return jsonify(reports=firm_report.list_reports(_int_arg("limit", 60, 1, 200) or 60), report_time=s["report_time"],
                   report_enabled=s["report_enabled"], tz=s["tz"],
                   can_edit=not current_user().get("api") and current_user().get("role") == "admin")


@app.get("/api/firm/reports/<day>")
@_firm_gate("reports")
@_firm_reader
def firm_report_get(day):
    rep = firm_report.get_report(day)
    if not rep:
        return jsonify(error="No such report."), 404
    return jsonify(rep)


@app.post("/api/firm/reports/run")
@_firm_gate("reports")
@admin_required
def firm_report_run():
    """Build today's report now (replaces today's, keeps the ticks). Nothing is sent."""
    rep = firm_report.generate(force=True, deliver=False)
    if firm_switches.enabled("audit"):
        firm_audit.append(current_user()["name"], "report.run", rep["date"] if rep else "", "")
    return jsonify(ok=True, date=rep["date"] if rep else None, items=rep["items"] if rep else 0)


@app.post("/api/firm/reports/<day>/items/<item_id>")
@_firm_gate("reports")
@admin_required
def firm_report_item(day, item_id):
    """Tick or untick one item: ``{checked: true|false}``."""
    d = request.get_json(silent=True) or {}
    if not isinstance(d.get("checked"), bool):
        return jsonify(error="checked must be true or false."), 400
    try:
        return jsonify(ok=True, **firm_report.set_checked(day, item_id, d["checked"], current_user()["name"]))
    except LookupError:
        return jsonify(error="No such report item."), 404


@app.get("/api/firm/notify")
@_firm_gate("notify")
@admin_required
def firm_notify_get():
    """Notifier settings and the queue numbers. Credentials appear only as yes or no."""
    return jsonify(firm_notify.public_view())


@app.put("/api/firm/notify")
@_firm_gate("notify")
@admin_required
def firm_notify_put():
    d = request.get_json(silent=True)
    try:
        firm_notify.save_settings(d)
    except firm_notify.Invalid as e:
        return jsonify(error=str(e)), 400
    if firm_switches.enabled("audit"):
        firm_audit.append(current_user()["name"], "notify.settings", "notify", ",".join(sorted(d)) if isinstance(d, dict) else "")
    return jsonify(firm_notify.public_view())


@app.put("/api/firm/notify/secret/<name>")
@_firm_gate("notify")
@admin_required
def firm_notify_secret_put(name):
    """The entry mask: the value is stored and never returned or logged."""
    d = request.get_json(silent=True) or {}
    try:
        value = firm_notify.set_secret(name, d.get("value"))
    except firm_notify.Invalid as e:
        return jsonify(error=str(e)), 400
    if firm_switches.enabled("audit"):
        firm_audit.append(current_user()["name"], "notify.secret", name, "set")   # the value is never logged
    return jsonify(firm_secret_mask.answer(value))


@app.delete("/api/firm/notify/secret/<name>")
@_firm_gate("notify")
@admin_required
def firm_notify_secret_delete(name):
    try:
        firm_notify.delete_secret(name)
    except firm_notify.Invalid as e:
        return jsonify(error=str(e)), 400
    if firm_switches.enabled("audit"):
        firm_audit.append(current_user()["name"], "notify.secret", name, "removed")
    return jsonify(ok=True, secrets=firm_notify.public_view()["secrets"])


@app.post("/api/firm/notify/test")
@_firm_gate("notify")
@admin_required
def firm_notify_test():
    ok, text = firm_notify.test_message()
    return jsonify(ok=ok, message=text), (200 if ok else 502)


_KILL_FAILS = {}          # user -> [timestamps of wrong confirmations]
KILL_FAILS_MAX, KILL_FAILS_WINDOW_S = 5, 300


def _kill_confirmed(user, pin):
    """Fresh confirmation for the kill switch: the signed-in admin types the own PIN again with every switch. Five wrong
    entries in five minutes lock it for the rest of the window (429). The signed single-use confirmation of the
    security entry S1 will replace this."""
    now = time.time()
    fails = [t for t in _KILL_FAILS.get(user["name"], []) if now - t < KILL_FAILS_WINDOW_S]
    if len(fails) >= KILL_FAILS_MAX:
        _KILL_FAILS[user["name"]] = fails
        return None
    if store.verify(user["name"], pin):
        _KILL_FAILS.pop(user["name"], None)
        return True
    _KILL_FAILS[user["name"]] = fails + [now]
    return False


def _firm_kill(name, off):
    u = current_user()
    if not u:
        return jsonify(error="Please sign in.", need_login=True), 401
    if u.get("api") or u["role"] != "admin":
        return jsonify(error="Admins only."), 403
    try:
        firm_register.check_name(name)
    except ValueError:
        return jsonify(error="Not found."), 404
    if not any(e["name"] == name for e in firm_register.entries()):
        return jsonify(error="Not found."), 404
    d = request.get_json(silent=True) or {}
    ok = _kill_confirmed(u, str(d.get("pin") or ""))
    if ok is None:
        return jsonify(error="Too many wrong entries. Try again in a few minutes.", code="confirm_locked"), 429
    if not ok:
        return jsonify(error="Wrong PIN.", code="confirm_failed"), 403
    changed = firm_register.set_off(name, off, actor=u["name"])
    row = next(e for e in firm_register.entries() if e["name"] == name)
    return jsonify(ok=True, changed=changed, service=firm_view.service_row(row))


@app.post("/api/firm/services/<name>/off")
@_firm_gate("register")
def firm_service_off(name):
    """Kill switch on (the service skips its work). Admin + fresh confirmation (own PIN in the body)."""
    return _firm_kill(name, True)


@app.post("/api/firm/services/<name>/on")
@_firm_gate("register")
def firm_service_on(name):
    """Kill switch off again. Admin + fresh confirmation."""
    return _firm_kill(name, False)


# ---------- flow and capacity (docs/firm-flow.md) ----------

def _firm_viewer():
    """(user, role, error response): admin, member or a coordinator token (read as member); guests get the skeleton."""
    u = current_user()
    if not u:
        return None, None, (jsonify(error="Please sign in.", need_login=True), 401)
    api_user = bool(u.get("api"))
    if api_user and not _coordinator():
        return None, None, (jsonify(error="Not allowed for this token."), 403)
    return u, ("member" if api_user else u.get("role")), None


def _flow_inputs(requests):
    """What the flow needs besides the requests: linked tasks (title, newest task status), the review flow items by
    task, and the state of the linked plans."""
    tids = sorted({t for r in requests for t in (r.get("refs") or {}).get("tasks") or [] if isinstance(t, int)})
    tasks = {}
    for tid in tids:
        th = db.query_one("SELECT title FROM threads WHERE id=?", (tid,))
        if not th:
            continue
        row = db.query_one("SELECT status FROM tasks WHERE thread_id=? ORDER BY id DESC LIMIT 1", (tid,))
        tasks[tid] = {"title": th["title"], "status": row["status"] if row else None}
    review = {}
    try:
        for it in _flow_snapshot().get("items") or []:
            review[int(it["thread_id"])] = it
    except Exception:    # a hiccup in the review flow must not hide the requests
        review = {}
    plans = {}
    if firm_switches.enabled("plans"):
        try:
            plans = {r["name"]: r["state"] for r in firm_store.query_all("SELECT name, state FROM plans")}
        except Exception:
            plans = {}
    return tasks, review, plans


@app.get("/api/firm/flow")
@_firm_gate("flow")
def firm_flow_get():
    """Every request of the book on its way through the stations, red with the reason and who is on it."""
    u, role, err = _firm_viewer()
    if err:
        return err
    requests = []
    if firm_book.enabled() and role in firm_flow.CONTENT_ROLES:
        requests = firm_book.list_requests(limit=firm_book.LIST_MAX)["requests"]
    tasks, review, plans = _flow_inputs(requests) if requests else ({}, {}, {})
    out = firm_flow.build(requests, tasks, review, plans, role=role, project_name=_firm_project_name)
    out["book"] = firm_book.enabled()
    return jsonify(out)


@app.get("/api/firm/capacity")
@_firm_gate("flow")
def firm_capacity_get():
    """Slots per department, quota state per account (admins), the queue and the remaining time."""
    u, role, err = _firm_viewer()
    if err:
        return err
    quota = None
    if role == "admin" and not u.get("api") and firm_switches.enabled("quota") and quota_accounts.enabled():
        firm_accounts.migrate_legacy(_connected_providers())
        quota = quota_accounts.view_all(labels=_provider_labels())
    out = firm_capacity.build(ORCH.pool_snapshot(), review_jobs.load_mode().get("mode"), quota, role=role,
                              project_name=_firm_project_name, can_control=not u.get("api") and role == "admin")
    out["quota_on"] = quota is not None
    return jsonify(out)


def _department_switch(dept, on):
    u = current_user()
    if not u:
        return jsonify(error="Please sign in.", need_login=True), 401
    if u.get("api") or u["role"] != "admin":
        return jsonify(error="Admins only."), 403
    if dept not in firm_capacity.DEPARTMENTS:
        return jsonify(error="Not found."), 404
    d = request.get_json(silent=True) or {}
    ok = _kill_confirmed(u, str(d.get("pin") or ""))
    if ok is None:
        return jsonify(error="Too many wrong entries. Try again in a few minutes.", code="confirm_locked"), 429
    if not ok:
        return jsonify(error="Wrong PIN.", code="confirm_failed"), 403
    by = u["name"]
    if dept == "build":
        mx = max(orch.MAX_PARALLEL_RUNS, 0)
        if not mx:
            return jsonify(error="The pool has no fixed number of slots; there is nothing to switch.", code="unlimited"), 409
        now_active = pool_slots.limit(mx)
        if on:
            before = firm_capacity.recall("build", mx)
            target = before if isinstance(before, int) and before > 0 else mx
        else:
            if now_active and now_active > 0:
                firm_capacity.remember("build", now_active)
            target = 0
        change = pool_slots.set_active(target, mx, by)
        detail = "%s -> %s" % (change["before"], change["after"])
    else:
        cur = review_jobs.load_mode().get("mode")
        if on:
            target = firm_capacity.recall("review", "on")
            target = target if target in ("probe", "on") else "on"
        else:
            if cur != "off":
                firm_capacity.remember("review", cur)
            target = "off"
        res, e = review_jobs.set_mode(target, by, None, "department switch")
        if e:
            return jsonify(error=e), 400
        detail = "%s -> %s" % (cur, target)
    firm_audit.append(by, "capacity.department.%s" % ("on" if on else "off"), dept, detail)
    snap = firm_capacity.build(ORCH.pool_snapshot(), review_jobs.load_mode().get("mode"), None, role="admin",
                               project_name=_firm_project_name, can_control=True)
    return jsonify(ok=True, department=next(x for x in snap["departments"] if x["id"] == dept))


@app.post("/api/firm/capacity/departments/<dept>/off")
@_firm_gate("flow")
def firm_department_off(dept):
    """Switch a department down (build: no new work starts, review: the review runner is off). Admin + own PIN."""
    return _department_switch(dept, False)


@app.post("/api/firm/capacity/departments/<dept>/on")
@_firm_gate("flow")
def firm_department_on(dept):
    """Switch a department back to what it was. Admin + own PIN."""
    return _department_switch(dept, True)


@app.get("/api/firm/register")
@_firm_gate("register")
@_firm_reader
def firm_register_list():
    return jsonify(services=firm_register.entries(), features=firm_switches.features())


@app.get("/api/firm/events")
@_firm_gate("events")
@_firm_reader
def firm_events_list():
    after = _int_arg("since", 0, 0, 2 ** 62)
    limit = _int_arg("limit", 100, 1, 500)
    if after is None or limit is None:
        return jsonify(error="since and limit must be whole numbers."), 400
    kind = (request.args.get("kind") or "").strip() or None
    rows = firm_events.since(after, limit, kind)
    return jsonify(events=rows, next=rows[-1]["id"] if rows else after, stats=firm_events.stats())


@app.get("/api/firm/audit/verify")
@_firm_gate("audit")
@admin_required
def firm_audit_verify():
    return jsonify(firm_audit.verify())   # a token is never an admin here (its route list lacks this one)


# ---- provider accounts (docs/provider-accounts.md): admin only, a token profile never reaches these ----

def _account_secret_keys(a):
    return "account:%s:key" % a["id"], "account:%s:oauth" % a["id"]


def _account_has_secret(a):
    k, o = _account_secret_keys(a)
    return bool(store.get_secret(k) or store.get_secret(o))


def _connected_providers():
    """What the migration needs to know: which providers have a key or a sign-in token today."""
    out = {}
    for spec in providers.all_specs():
        out[spec.id] = {"label": spec.label, "key": bool(store.get_secret("provider:%s:key" % spec.id)),
                        "oauth": bool(store.get_secret("provider:%s:oauth" % spec.id)),
                        "needs_credentials": bool(spec.auth_modes)}
    return out


def _account_reading(a):
    """Usage-source reading of a subscription account (plan windows the CLI reported for runs on this account)."""
    if a["provider"] == copilot_provider.PROVIDER_ID and a["source"] in ("auto", "planlimit"):
        # GitHub Copilot: percent of the monthly budget the CLI reported (docs/providers-copilot.md)
        return planlimit.copilot_reading(a["id"], a["secret_ref"] != "own", a.get("budget_credits"))
    if a["source"] == "none" or (a["source"] in ("auto", "planlimit") and a["provider"] != "claude"):
        return None
    return quota_source.read(setting={"source": a["source"], "account": a["id"]})   # never another account's plan


def _account_running(account_id):
    n = 0
    for slug in ORCH.running_slugs():
        p = engine.get_project(slug)
        if p:
            acct = firm_accounts.account_for(slug, p.get("provider"))
            if acct and acct["id"] == account_id:
                n += 1
    return n


def _accounts_public(snap):
    for a in snap["accounts"]:
        a["has_secret"] = _account_has_secret(a)   # a yes/no, never the value
    return snap


def _account_hook(slug, provider):
    """Orchestrator hook: the account a run uses and, for an account with its own credential, that credential."""
    if not firm_switches.enabled("accounts"):
        return None
    a = firm_accounts.account_for(slug, provider)
    if not a:
        return None
    env = None
    if a["secret_ref"] == "own":
        spec = providers.get_spec(provider)
        k, o = _account_secret_keys(a)
        key, oauth = store.get_secret(k), store.get_secret(o)
        if spec and (key or oauth):   # without a stored credential the provider-wide one stays (see docs)
            env = {}
            if key and spec.key_env:
                env[spec.key_env] = key
            if oauth:
                env["CLAUDE_CODE_OAUTH_TOKEN" if provider == "claude" else (spec.key_env or "OAUTH_TOKEN")] = oauth
    out = {"id": a["id"], "env": env}
    if a.get("runtime") == "api":   # Chief without an agent CLI (docs/chief-runtime.md); builders ignore it
        out["runtime"] = {"api_form": a.get("api_form") or "auto", "endpoint": a.get("endpoint") or "",
                          "send_key": a["kind"] != "local"}
    return out


def _acct_call(fn, *a, **k):
    try:
        return fn(*a, **k), None
    except firm_accounts.AccountError as e:
        return None, (jsonify(error=str(e)), 400)


@app.get("/api/firm/accounts")
@_firm_gate("accounts")
@admin_required
def firm_accounts_list():
    snap = firm_accounts.snapshot(engine.USAGE_DIR, _connected_providers(),
                                  {"subscription": _account_reading}, _account_running)
    snap["choices"] = {r["project_id"]: r["account_id"] for r in
                       firm_accounts.store.query_all("SELECT project_id, account_id FROM project_account")}
    return jsonify(_accounts_public(snap))


@app.post("/api/firm/accounts")
@_firm_gate("accounts")
@admin_required
def firm_accounts_create():
    d = request.get_json(force=True, silent=True) or {}
    if not providers.get_spec(d.get("provider")):
        return jsonify(error="Unknown provider."), 400
    fields = {k: d[k] for k in ("window", "source", "budget_tokens", "max_concurrent", "enabled", "runtime", "api_form",
                                "endpoint", "budget_credits") if k in d}
    a, err = _acct_call(firm_accounts.create, d.get("provider"), d.get("name") or "", d.get("kind"),
                        current_user()["name"], **fields)
    if err:
        return err
    a["has_secret"] = False
    return jsonify(a), 201


@app.patch("/api/firm/accounts/<aid>")
@_firm_gate("accounts")
@admin_required
def firm_accounts_update(aid):
    d = request.get_json(force=True, silent=True) or {}
    a, err = _acct_call(firm_accounts.update, aid, d, current_user()["name"])
    if err:
        return err
    a["has_secret"] = _account_has_secret(a)
    return jsonify(a)


@app.delete("/api/firm/accounts/<aid>")
@_firm_gate("accounts")
@admin_required
def firm_accounts_delete(aid):
    a = firm_accounts.get(aid)
    _, err = _acct_call(firm_accounts.delete, aid, current_user()["name"])
    if err:
        return err
    for k in _account_secret_keys(a):
        store.delete_secret(k)
    return jsonify(ok=True)


@app.put("/api/firm/accounts/<aid>/secret")
@_firm_gate("accounts")
@admin_required
def firm_accounts_secret_put(aid):
    a = firm_accounts.get(aid)
    if not a:
        return jsonify(error="unknown account"), 404
    spec = providers.get_spec(a["provider"])
    d = request.get_json(force=True, silent=True) or {}
    mode = d.get("mode", "api_key")
    value = (d.get("value") or "").strip() if isinstance(d.get("value"), str) else ""
    if len(value) < 20:
        return jsonify(error="That doesn't look like a valid key/token."), 400
    k, o = _account_secret_keys(a)
    if mode == "oauth":
        store.set_secret(o, value)
    else:
        if not spec or not spec.validate_key(value):
            return jsonify(error="That key doesn't match the expected format."), 400
        store.set_secret(k, value)
    firm_accounts.audit_note(current_user()["name"], "account.secret", aid, "set")   # the value is never logged
    return jsonify(firm_secret_mask.answer(value))


@app.delete("/api/firm/accounts/<aid>/secret")
@_firm_gate("accounts")
@admin_required
def firm_accounts_secret_delete(aid):
    a = firm_accounts.get(aid)
    if not a:
        return jsonify(error="unknown account"), 404
    for k in _account_secret_keys(a):
        store.delete_secret(k)
    firm_accounts.audit_note(current_user()["name"], "account.secret", aid, "removed")
    return jsonify(ok=True, has_secret=False)


@app.put("/api/firm/projects/<pid>/account")
@_firm_gate("accounts")
@admin_required
def firm_project_account(pid):
    p = engine.get_project(pid)
    if not p:
        abort(404)
    d = request.get_json(force=True, silent=True) or {}
    acct = d.get("account")
    a = firm_accounts.get(acct) if acct else None
    if acct and (not a or a["provider"] != p.get("provider")):
        return jsonify(error="That account belongs to another provider or does not exist."), 400
    _, err = _acct_call(firm_accounts.assign_project, pid, acct or None, current_user()["name"])
    if err:
        return err
    return jsonify(ok=True, project=pid, account=acct or None)


# ---- release train per repo (docs/release-train.md): admin writes, admin or coordinator token reads ----
API_ENDPOINTS["coordinator"] |= set(release_api.install(app, admin_required, _firm_reader, current_user,
                                                         service=lambda: TRAINS))

# ---- issue watch (docs/issue-watch.md): admin writes, admin or coordinator token reads; nothing posts without a click ----
API_ENDPOINTS["coordinator"] |= set(issue_api.install(app, admin_required, _firm_reader, current_user))

# ---- knowledge store (docs/knowledge-store.md): members read, admins write; no token profile reaches it yet ----
knowledge_api.install(app, admin_required, current_user)
data_transfer.install(app, admin_required, current_user)   # export/import of your own data (docs/data-transfer.md)

# ---- setup wizard, switch page, demo company (docs/firm-setup.md): admins only, reachable while the company is off ----
setup_api.install(app, admin_required, current_user, _connected_providers)

# ---- your own machines (docs/remote-machines.md): admins manage, members pick one in the task form; the setup file and
# agent runs call their own routes without a session ----
machines_api.install(app, admin_required, login_required, current_user,
                     lambda: store.get_user(session.get("user")) if session.get("user") else None,
                     lambda pid: bool(engine.get_project(pid)))

# ---- Chief runtime (docs/chief-runtime.md): the chief token's positive list = reads of the company + its own routes ----
def _chief_slots():
    """Who works on what (the Chief home and ``aiw status``): the busy slots of the pool, without the Chief's own run."""
    return firm_chief_work.slots(ORCH.pool_snapshot(), _firm_project_name, firm_chief.PROJECT)


def _chief_thread_status(tid):
    """Live state of a task for the Chief: ``question`` while its newest reply asks the Chief something (accepting
    waits until the Chief answered it with a follow-up)."""
    status = engine._thread_status(tid)
    if status == "done" and engine.thread_asks_chief(tid):
        return "question"
    return status


def _chief_task_info(snapshot=None):
    """``info(thread) -> {status, title, project, project_name, slot}`` for the work rows of the chat (live)."""
    slot = firm_chief_work.slot_of(snapshot if snapshot is not None else ORCH.pool_snapshot(), firm_chief.PROJECT)

    def info(tid):
        th = db.query_one("SELECT title, project_id FROM threads WHERE id=?", (tid,))
        if not th or str(th["project_id"]).startswith("_"):
            return None
        return {"status": _chief_thread_status(tid), "title": firm_titles.short_title(th["title"], 120), "project": th["project_id"],
                "project_name": _firm_project_name(th["project_id"]), "slot": slot.get(tid)}
    return info


def _chief_brake(action, payload):
    """The quota brake of the account the Chief's task would run on: a reason while it allows no run, else None."""
    if not firm_switches.enabled("accounts"):        # same rule as the wake brake of the Chief (firm.chief.Engine.braked)
        return None
    pid = payload.get("project")
    if not pid and payload.get("thread"):
        th = db.query_one("SELECT project_id FROM threads WHERE id=?", (payload["thread"],))
        pid = th["project_id"] if th else None
    p = engine.get_project(pid) if pid else None
    if not p:
        return None
    acct = firm_accounts.account_for(p["id"], p["provider"])
    if acct and quota_accounts.limit_for(acct) == 0:
        return "the quota controller allows no run on the account of %s now (budget used up); a person decides" % p["id"]
    return None


def _chief_tiers(project=None):
    v = _tiers_view()
    if project:
        p = engine.get_project(project)
        if not p or str(p["id"]).startswith("_"):
            return {"error": "no project %s" % str(project)[:64]}
        v = dict(v, project=p["id"], provider=p["provider"],
                 providers=[x for x in v["providers"] if x["id"] == p["provider"]])
    return v


API_ENDPOINTS["chief"] = API_ENDPOINTS["chief"] | set(chief_api.install(
    app, admin_required, current_user, chief_api.make_executor(engine, db, queue_priority, lambda: orch),
    alive_fn=lambda: ORCH._alive(firm_chief.PROJECT) is not None, status_fn=_chief_thread_status,
    slots_fn=_chief_slots, brake_fn=_chief_brake, tiers_fn=_chief_tiers))
API_ENDPOINTS["chief"] |= {"firm_decisions_list", "firm_decision_get", "firm_requests_list", "firm_request_get",
                           "firm_proposals_list", "firm_issues_get", "firm_issue_case_get"}
API_WRITES["chief"] = API_WRITES["chief"] | set(chief_api.CHIEF_TOKEN_WRITES)
# ---- chat with the Chief (docs/chief-chat.md): people use the chat routes; the token adds reply and say ----
_chat_token = set(chat_api.install(app, current_user, lambda: ORCH._alive(firm_chief.PROJECT) is not None, engine, providers,
                                   pool_fn=lambda: ORCH.pool_snapshot(), info_fn=_chief_task_info,
                                   name_fn=_firm_project_name))
API_ENDPOINTS["chief"] |= _chat_token
API_WRITES["chief"] = API_WRITES["chief"] | _chat_token


@app.put("/api/firm/prices")
@_firm_gate("accounts")
@admin_required
def firm_prices_put():
    d = request.get_json(force=True, silent=True) or {}
    _, err = _acct_call(firm_accounts.set_price, d.get("model"), d.get("in_per_million"),
                        d.get("out_per_million"), d.get("currency"), current_user()["name"])
    if err:
        return err
    return jsonify(prices=firm_accounts.prices())


@app.delete("/api/firm/prices")
@_firm_gate("accounts")
@admin_required
def firm_prices_delete():
    d = request.get_json(force=True, silent=True) or {}
    firm_accounts.delete_price(str(d.get("model") or ""), current_user()["name"])
    return jsonify(prices=firm_accounts.prices())
# ---------- plans (docs/firm-plans.md) ----------
# Drafts: an admin or the Chief token. Everything else is an admin with a session; approval needs a fresh confirmation
# (the admin's own PIN) and the hash of the draft that was looked at. No token can approve, pause, withdraw or re-prioritise.

PLAN_CONFIRM_FAILS = {}      # user -> [timestamps of wrong confirmations]
PLAN_CONFIRM_MAX, PLAN_CONFIRM_WINDOW = 5, 600


def _is_chief():
    u = current_user()
    return bool(u and u.get("api") and u.get("profile") == "chief")


def _plans_reader(fn):
    """A signed-in admin, a coordinator token (read) or the Chief token (read)."""
    @wraps(fn)
    def wrap(*a, **k):
        u = current_user()
        if not u:
            return jsonify(error="Please sign in.", need_login=True), 401
        if not ((not u.get("api") and u["role"] == "admin") or _coordinator() or _is_chief()):
            return jsonify(error="Admins only."), 403
        return fn(*a, **k)
    return wrap


def _plans_drafter(fn):
    """A signed-in admin or the Chief token: the only two that may write a draft."""
    @wraps(fn)
    def wrap(*a, **k):
        u = current_user()
        if not u:
            return jsonify(error="Please sign in.", need_login=True), 401
        if not ((not u.get("api") and u["role"] == "admin") or _is_chief()):
            return jsonify(error="Admins only."), 403
        return fn(*a, **k)
    return wrap


def _plans_admin(fn):
    """A signed-in admin session only. A token is no admin here, whatever its profile."""
    @wraps(fn)
    def wrap(*a, **k):
        u = current_user()
        if not u:
            return jsonify(error="Please sign in.", need_login=True), 401
        if u.get("api") or u["role"] != "admin":
            return jsonify(error="Admins only."), 403
        return fn(*a, **k)
    return wrap


def _plans_actor():
    u = current_user()
    return ("chief:%s" % u.get("service")) if u.get("api") else u["name"]


def _plans_json():
    d = request.get_json(force=True, silent=True)
    return d if isinstance(d, dict) else {}


def _plans_fresh_confirmation(d):
    """The admin's own PIN, checked now (a signed-in session alone is not enough to approve). None = fine, else a response."""
    u = current_user()
    key = u["name"].lower()
    now = time.time()
    fails = [t for t in PLAN_CONFIRM_FAILS.get(key, []) if now - t < PLAN_CONFIRM_WINDOW]
    PLAN_CONFIRM_FAILS[key] = fails
    if len(fails) >= PLAN_CONFIRM_MAX:
        return jsonify(error="Too many wrong confirmations. Try again later."), 429
    pin = d.get("confirm")
    if not store.verify(u["name"], pin if isinstance(pin, str) else None):
        fails.append(now)
        return jsonify(error="Confirm with your PIN to approve a plan.", need_confirmation=True), 403
    PLAN_CONFIRM_FAILS.pop(key, None)
    return None


def _plans_call(fn):
    try:
        return jsonify(fn())
    except firm_plans.Mismatch as e:
        return jsonify(error=str(e)), 409
    except firm_plans.Refused as e:
        return jsonify(error=str(e)), 400
    except firm_plans.chain.Killed as e:
        return jsonify(error=str(e)), 409


@app.get("/api/firm/plans")
@_firm_gate("plans")
@_plans_reader
def firm_plans_list():
    return jsonify(firm_plans.DbPlans().view())


@app.get("/api/firm/plans/<name>")
@_firm_gate("plans")
@_plans_reader
def firm_plan_get(name):
    d = firm_plans.plan_text(name) if firm_plans.PLAN_RE.match(name) else None
    if not d:
        return jsonify(error="Plan not found."), 404
    return jsonify(d)


@app.get("/api/firm/plans/<name>/schedule")
@_firm_gate("plans")
@_plans_reader
def firm_plan_schedule(name):
    """Dry schedule of one plan (the simulation); ``?slots=1..16`` asks "what if there were n slots"."""
    raw = request.args.get("slots")
    try:
        slots = int(raw) if raw not in (None, "") else None
    except ValueError:
        return jsonify(error="slots must be a number from 1 to %d." % firm_plans.SLOTS_MAX), 400
    d = firm_plans.schedule(name, slots) if firm_plans.PLAN_RE.match(name) else None
    if not d:
        return jsonify(error="Plan not found."), 404
    return jsonify(d)


@app.get("/api/firm/plans/<name>/diff")
@_firm_gate("plans")
@_plans_reader
def firm_plan_diff(name):
    """Draft against the text that was approved (404 for an unknown plan, ``has_base: false`` if never approved)."""
    d = firm_plans.compare(name) if firm_plans.PLAN_RE.match(name) else None
    if not d:
        return jsonify(error="Plan not found."), 404
    return jsonify(d)


@app.post("/api/firm/plans-validate")
@_firm_gate("plans")
@_plans_drafter
def firm_plans_validate():
    d = _plans_json()
    return jsonify(firm_plans.validate_text(d.get("plan") if "plan" in d else d))


@app.post("/api/firm/plans")
@_firm_gate("plans")
@_plans_drafter
def firm_plan_draft():
    d = _plans_json()
    plan = d.get("plan")
    return _plans_call(lambda: firm_plans.DbPlans().save_draft(plan, _plans_actor()))


@app.delete("/api/firm/plans/<name>")
@_firm_gate("plans")
@_plans_admin
def firm_plan_delete(name):
    return _plans_call(lambda: (firm_plans.DbPlans().delete_draft(name, _plans_actor()), {"ok": True})[1])


@app.post("/api/firm/plans/<name>/approve")
@_firm_gate("plans")
@_plans_admin
def firm_plan_approve(name):
    d = _plans_json()
    bad = _plans_fresh_confirmation(d)
    if bad:
        return bad
    sha = d.get("sha256")
    if not isinstance(sha, str) or not sha:
        return jsonify(error="Send the sha256 of the draft you looked at."), 400
    return _plans_call(lambda: firm_plans.DbPlans().approve_plan(name, _plans_actor(), sha))


@app.post("/api/firm/plans/<name>/withdraw")
@_firm_gate("plans")
@_plans_admin
def firm_plan_withdraw(name):
    reason = str(_plans_json().get("reason") or "")
    return _plans_call(lambda: (firm_plans.DbPlans().withdraw_plan(name, _plans_actor(), reason), {"ok": True})[1])


@app.post("/api/firm/plans/<name>/pause")
@_firm_gate("plans")
@_plans_admin
def firm_plan_pause(name):
    return _plans_call(lambda: (firm_plans.DbPlans().pause_plan(name, _plans_actor(), True), {"ok": True})[1])


@app.post("/api/firm/plans/<name>/resume")
@_firm_gate("plans")
@_plans_admin
def firm_plan_resume(name):
    return _plans_call(lambda: (firm_plans.DbPlans().pause_plan(name, _plans_actor(), False), {"ok": True})[1])


@app.post("/api/firm/plans/<name>/priority")
@_firm_gate("plans")
@_plans_admin
def firm_plan_priority(name):
    value = _plans_json().get("value")
    return _plans_call(lambda: (firm_plans.DbPlans().set_priority(name, value, _plans_actor()), {"ok": True})[1])


@app.post("/api/firm/plan-entries/<kind>")
@_firm_gate("plans")
@_plans_admin
def firm_plan_entry(kind):
    d = _plans_json()
    target, reason = str(d.get("target") or ""), str(d.get("reason") or "")
    return _plans_call(lambda: (firm_plans.DbPlans().hand(kind, target, _plans_actor(), reason), {"ok": True})[1])


@app.get("/api/firm/plans-settings")
@_firm_gate("plans")
@_plans_admin
def firm_plans_settings_get():
    return jsonify(firm_plans.settings())


@app.post("/api/firm/plans-settings")
@_firm_gate("plans")
@_plans_admin
def firm_plans_settings_set():
    h = _plans_json().get("horizon_h")
    return _plans_call(lambda: {"horizon_h": firm_plans.set_horizon(h, _plans_actor())})


# ---------- update watch (docs/update-watch.md) ----------
# The web app only reads and writes the watch tables; Docker and the registries are touched by the firm worker alone.

def _watch_call(fn, *a):
    try:
        return fn(*a), None
    except firm_watch.WatchError as e:
        return None, (jsonify(error=str(e)), 400)


@app.get("/api/firm/update-watch")
@_firm_gate("update_watch")
@_firm_reader
def firm_update_watch_get():
    off = firm_register.is_off(firm_watch.NAME)
    return jsonify(items=firm_watch.view(), runs=firm_watch.runs(20), projects=firm_watch.projects(),
                   registries=firm_watch.registries_view(), kill_switch=off,
                   own={"version": config.VERSION, "managed_by": "updater"},
                   defaults={"maturity_days": firm_watch.maturity_days_default(),
                             "window": firm_watch.window_default(), "check_hours": firm_watch.check_interval_s() / 3600,
                             "settle_s": firm_watch.settle_s()})


@app.patch("/api/firm/update-watch/items/<iid>")
@_firm_gate("update_watch")
@admin_required
def firm_update_watch_item(iid):
    d = request.get_json(force=True, silent=True)
    it, err = _watch_call(firm_watch.set_item, iid, d, current_user()["name"])
    if err:
        return err if firm_watch.get_item(iid) else (jsonify(error="unknown item"), 404)
    return jsonify(ok=True, item=next((x for x in firm_watch.view() if x["id"] == it["id"]), None))


@app.get("/api/firm/update-watch/runs/<rid>")
@_firm_gate("update_watch")
@_firm_reader
def firm_update_watch_run(rid):
    """The washed protocol of one run (steps, before/after samples, reasons)."""
    p = firm_watch.run_protocol(rid)
    if not p:
        return jsonify(error="unknown run"), 404
    return jsonify(p)


def _watch_item_action(iid, fn):
    """Run one operator action on an item and answer with the fresh item row (400 text from the watch, 404 unknown)."""
    if not firm_watch.get_item(iid):
        return jsonify(error="unknown item"), 404
    it, err = _watch_call(fn)
    if err:
        return err
    return jsonify(ok=True, item=next((x for x in firm_watch.view() if x["id"] == it["id"]), None))


@app.post("/api/firm/update-watch/items/<iid>/apply-now")
@_firm_gate("update_watch")
@admin_required
def firm_update_watch_apply_now(iid):
    d = request.get_json(force=True, silent=True) or {}
    digest = d.get("digest") if isinstance(d.get("digest"), str) else None
    return _watch_item_action(iid, lambda: firm_watch.request_apply_now(iid, current_user()["name"], digest))


@app.post("/api/firm/update-watch/items/<iid>/hold")
@_firm_gate("update_watch")
@admin_required
def firm_update_watch_hold(iid):
    d = request.get_json(force=True, silent=True) or {}
    return _watch_item_action(iid, lambda: firm_watch.hold_item(iid, d.get("hold") is not False, d.get("days"),
                                                                current_user()["name"]))


@app.post("/api/firm/update-watch/items/<iid>/skip")
@_firm_gate("update_watch")
@admin_required
def firm_update_watch_skip(iid):
    d = request.get_json(force=True, silent=True) or {}
    return _watch_item_action(iid, lambda: firm_watch.skip_item(iid, d.get("skip") is not False,
                                                                current_user()["name"]))


@app.post("/api/firm/update-watch/check")
@_firm_gate("update_watch")
@admin_required
def firm_update_watch_check():
    d = request.get_json(force=True, silent=True) or {}
    iid = d.get("item") if isinstance(d.get("item"), str) else None
    n = firm_watch.request_check(iid)
    if iid and not n:
        return jsonify(error="unknown item"), 404
    return jsonify(ok=True, requested=n)


@app.post("/api/firm/update-watch/projects")
@_firm_gate("update_watch")
@admin_required
def firm_update_watch_project_add():
    d = request.get_json(force=True, silent=True) or {}
    p, err = _watch_call(firm_watch.add_project, d.get("project"), current_user()["name"],
                         os.environ.get("AIWERKSTATT_COMPOSE_PROJECT", "").strip() or "aiwerkstatt")
    if err:
        return err
    return jsonify(ok=True, project=p, projects=firm_watch.projects())


@app.delete("/api/firm/update-watch/projects/<name>")
@_firm_gate("update_watch")
@admin_required
def firm_update_watch_project_remove(name):
    if not firm_watch.remove_project(name, current_user()["name"]):
        return jsonify(error="unknown project"), 404
    return jsonify(ok=True, projects=firm_watch.projects())


@app.put("/api/firm/update-watch/registries/<host>/secret")
@_firm_gate("update_watch")
@admin_required
def firm_update_watch_registry_put(host):
    """Optional read credential for one registry. Write-only: no route ever returns the token."""
    h, err = _watch_call(firm_watch.check_registry_host, host)
    if err:
        return err
    d = request.get_json(force=True, silent=True) or {}
    user, tok = d.get("username"), d.get("token")
    if not isinstance(user, str) or not 0 < len(user.strip()) <= 200 or any(ord(c) < 32 for c in user):
        return jsonify(error="Please enter the user name of the read token."), 400
    if not isinstance(tok, str) or not 8 <= len(tok.strip()) <= 4096 or any(ord(c) < 32 for c in tok.strip()):
        return jsonify(error="That doesn't look like a valid token."), 400
    store.set_secret(firm_watch.SECRET_PREFIX + h, json.dumps({"username": user.strip(), "token": tok.strip()}))
    firm_watch._audit(current_user()["name"], "update_watch.registry.secret", h, "set")   # never the value
    return jsonify(firm_secret_mask.answer(tok.strip()))


@app.delete("/api/firm/update-watch/registries/<host>/secret")
@_firm_gate("update_watch")
@admin_required
def firm_update_watch_registry_delete(host):
    h, err = _watch_call(firm_watch.check_registry_host, host)
    if err:
        return err
    store.delete_secret(firm_watch.SECRET_PREFIX + h)
    firm_watch._audit(current_user()["name"], "update_watch.registry.secret", h, "removed")
    return jsonify(ok=True, registries=firm_watch.registries_view())
# ---------- decision register and request book (docs/firm-book.md) ----------
# Admin writes. A coordinator token reads and proposes; an admin approves. Status of a request has ONE write
# path (firm_request_status) and an acceptance without proof is a 409.

def _book_call(fn, *a, **k):
    try:
        out = fn(*a, **k)
    except firm_book.Invalid as e:
        return jsonify(error=str(e)), 400
    except firm_book.NotFound as e:
        return jsonify(error=str(e)), 404
    except firm_book.Conflict as e:
        return jsonify(error=str(e)), 409
    return out


def _body():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else None


def _book_author():
    u = current_user()
    return firm_book.author_slug(u["name"]) if u else "unknown"


def _page_args():
    limit, offset = _int_arg("limit", 100, 1, firm_book.LIST_MAX), _int_arg("offset", 0, 0, 2 ** 31)
    return (limit, offset) if limit is not None and offset is not None else (None, None)


@app.get("/api/firm/decisions")
@_firm_gate("book")
@_firm_reader
def firm_decisions_list():
    limit, offset = _page_args()
    if limit is None:
        return jsonify(error="limit and offset must be whole numbers."), 400
    a = request.args
    return _book_call(lambda: jsonify(firm_book.list_decisions(
        (a.get("state") or "").strip() or None, (a.get("topic") or "").strip() or None,
        (a.get("q") or "").strip()[:100] or None, limit, offset)))


@app.get("/api/firm/decisions/<int:did>")
@_firm_gate("book")
@_firm_reader
def firm_decision_get(did):
    return _book_call(lambda: jsonify(decision=firm_book.get_decision(did)))


@app.post("/api/firm/decisions")
@_firm_gate("book")
@admin_required
def firm_decision_set():
    d = _body()
    if d is None:
        return jsonify(error="Expected a JSON object."), 400
    def go():
        dec, created = firm_book.set_decision(d, _book_author())
        resp = jsonify(decision=dec, created=created)
        resp.status_code = 201 if created else 200
        return resp
    return _book_call(go)


@app.get("/api/firm/requests")
@_firm_gate("book")
@_firm_reader
def firm_requests_list():
    limit, offset = _page_args()
    if limit is None:
        return jsonify(error="limit and offset must be whole numbers."), 400
    a = request.args
    return _book_call(lambda: jsonify(firm_book.list_requests(
        (a.get("state") or "").strip() or None, (a.get("project") or "").strip() or None,
        (a.get("q") or "").strip()[:100] or None, a.get("open") in ("1", "true", "yes"), limit, offset)))


@app.get("/api/firm/requests/<int:rid>")
@_firm_gate("book")
@_firm_reader
def firm_request_get(rid):
    return _book_call(lambda: jsonify(request=firm_book.get_request(rid)))


@app.post("/api/firm/requests")
@_firm_gate("book")
@admin_required
def firm_request_create():
    d = _body()
    if d is None:
        return jsonify(error="Expected a JSON object."), 400
    def go():
        resp = jsonify(request=firm_book.create_request(d, _book_author()))
        resp.status_code = 201
        return resp
    return _book_call(go)


@app.post("/api/firm/requests/<int:rid>/status")
@_firm_gate("book")
@admin_required
def firm_request_status(rid):
    d = _body()
    if d is None:
        return jsonify(error="Expected a JSON object."), 400
    return _book_call(lambda: jsonify(request=firm_book.set_request_state(rid, d, _book_author())))


@app.get("/api/firm/proposals")
@_firm_gate("book")
@_firm_reader
def firm_proposals_list():
    limit = _int_arg("limit", 100, 1, firm_book.LIST_MAX)
    if limit is None:
        return jsonify(error="limit must be a whole number."), 400
    state = (request.args.get("state", "pending") or "").strip() or None
    return _book_call(lambda: jsonify(proposals=firm_book.list_proposals(state, limit)))


@app.post("/api/firm/proposals")
@_firm_gate("book")
def firm_proposal_create():
    """A coordinator token suggests a change; signed-in people write directly (403 here)."""
    u = current_user()
    if not u:
        return jsonify(error="Please sign in.", need_login=True), 401
    if not _coordinator():
        return jsonify(error="Only a coordinator token proposes; people write directly."), 403
    d = _body()
    if d is None:
        return jsonify(error="Expected a JSON object."), 400
    def go():
        resp = jsonify(proposal=firm_book.propose(d.get("kind"), d.get("payload"), "coordinator:%s" % u["service"]))
        resp.status_code = 201
        return resp
    return _book_call(go)


@app.post("/api/firm/proposals/<int:pid>/decide")
@_firm_gate("book")
@admin_required
def firm_proposal_decide(pid):
    d = _body()
    if d is None or not isinstance(d.get("approve"), bool):
        return jsonify(error="Send {\"approve\": true} or {\"approve\": false}."), 400
    return _book_call(lambda: jsonify(proposal=firm_book.decide_proposal(pid, d["approve"], _book_author())))
# ---- quota per account + tier policy (docs/quota-accounts.md): admin only, a token profile never reaches these ----

def _provider_labels():
    return {spec.id: spec.label for spec in providers.all_specs()}


def _account_id_of(slug, provider):
    a = firm_accounts.account_for(slug, provider)
    return a["id"] if a else None


def _account_gate(slug, provider):
    """Orchestrator hook: (account id, limit or None) for a build order, or None while the controllers are off."""
    if not quota_accounts.enabled():
        return None
    a = firm_accounts.account_for(slug, provider)
    if not a:
        return None
    return a["id"], quota_accounts.limit_for(a)


@app.get("/api/firm/quota")
@_firm_gate("quota")
@admin_required
def firm_quota_list():
    if not quota_accounts.enabled():
        return jsonify(error="Not found."), 404           # the controllers need the accounts area as well
    firm_accounts.migrate_legacy(_connected_providers())
    return jsonify(quota_accounts.view_all(labels=_provider_labels()))


@app.put("/api/firm/quota/<aid>")
@_firm_gate("quota")
@admin_required
def firm_quota_set(aid):
    """Body: {"mode": "off"|"observe"|"on", "hand_cap": n | null, "param": {...}, "reason": "..."}. Every change is logged
    per account and as one line of the audit chain."""
    if not quota_accounts.enabled():
        return jsonify(error="Not found."), 404
    if not firm_accounts.get(aid):
        return jsonify(error="unknown account"), 404
    d = request.get_json(silent=True) or {}
    if not isinstance(d, dict):
        return jsonify(error="body must be an object"), 400
    kw = {}
    if "hand_cap" in d:
        kw["hand_cap"] = d["hand_cap"]
    try:
        change = quota_accounts.setting_change(aid, current_user()["name"], mode=d.get("mode"), param=d.get("param"),
                                               reason=d.get("reason"), **kw)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    if change["changed"]:
        firm_accounts.audit_note(current_user()["name"], "quota.set", aid,
                                 ",".join(k for k in ("mode", "hand_cap", "param") if k in d))
    return jsonify(quota_accounts.view_all(labels=_provider_labels()))


def _tier_lists(spec):
    return [m.id for m in spec.models if m.id != automode.AUTO_MODEL], list(spec.efforts)


def _tiers_view():
    rows = firm_tiers.overrides()
    out = []
    for spec in providers.all_specs():
        models, efforts = _tier_lists(spec)
        defaults = automode.default_policy(spec.id)
        if not models or not defaults:
            continue                                      # a provider without a model list has nothing to choose
        out.append({"id": spec.id, "label": spec.label, "efforts": efforts,
                    "models": [{"id": m.id, "label": m.label} for m in spec.models if m.id != automode.AUTO_MODEL],
                    "rows": firm_tiers.effective(defaults, rows.get(spec.id, {}), models, efforts)})
    return {"classes": list(firm_tiers.CLASSES), "providers": out}


def _tier_policy_for(provider):
    """automode hook: {class: (model, effort)} of the provider while the tier policy is on, else None (built-in ladder)."""
    if not firm_tiers.enabled():
        return None
    spec = providers.get_spec(provider)
    if not spec:
        return None
    models, efforts = _tier_lists(spec)
    rows = firm_tiers.effective(automode.default_policy(provider), firm_tiers.overrides(provider).get(provider, {}),
                                models, efforts)
    return {r["class"]: (r["model"], r["effort"]) for r in rows if r["source"] == "policy"}   # defaults = the ladder itself


automode.policy_fn = _tier_policy_for    # a no-op while the company core or its area "tiers" is off


@app.get("/api/firm/tiers")
@_firm_gate("tiers")
@admin_required
def firm_tiers_list():
    return jsonify(_tiers_view())


@app.put("/api/firm/tiers")
@_firm_gate("tiers")
@admin_required
def firm_tiers_set():
    d = request.get_json(silent=True) or {}
    spec = providers.get_spec(str(d.get("provider") or "")) if isinstance(d, dict) else None
    if not spec:
        return jsonify(error="unknown provider"), 400
    models, efforts = _tier_lists(spec)
    try:
        firm_tiers.set_rule(spec.id, d.get("class"), d.get("model"), d.get("effort"), models, efforts,
                            current_user()["name"])
    except firm_tiers.TierError as e:
        return jsonify(error=str(e)), 400
    return jsonify(_tiers_view())


@app.delete("/api/firm/tiers")
@_firm_gate("tiers")
@admin_required
def firm_tiers_reset():
    d = request.get_json(silent=True) or {}
    try:
        firm_tiers.reset_rule(str(d.get("provider") or ""), d.get("class"), current_user()["name"])
    except firm_tiers.TierError as e:
        return jsonify(error=str(e)), 400
    return jsonify(_tiers_view())


# ---------- static SPA ----------

@app.get("/")
def index():
    return send_from_directory(DIST, "index.html")


@app.get("/<path:path>")
def static_proxy(path):
    full = os.path.join(DIST, path)
    if os.path.isfile(full):
        return send_from_directory(DIST, path)
    return send_from_directory(DIST, "index.html")


# ---------- review runner (build/review split, part 1; docs/review-runner.md) ----------

def _review_access(fn):
    """A signed-in admin or a coordinator token."""
    @wraps(fn)
    def wrap(*a, **k):
        u = current_user()
        if not u:
            return jsonify(error="Please sign in.", need_login=True), 401
        if not ((not u.get("api") and u["role"] == "admin") or _coordinator()):
            return jsonify(error="Admins only."), 403
        return fn(*a, **k)
    return wrap


def _review_by():
    u = current_user() or {}
    return ("api:%s" % u.get("service")) if u.get("api") else (u.get("name") or "")


@app.get("/api/review/runner")
@_review_access
def review_status():
    return jsonify(REVIEW.status())


@app.post("/api/review/runner/mode")
@admin_required
def review_mode():
    u = current_user()
    if u.get("api"):
        return jsonify(error="Admins only."), 403
    d = request.get_json(silent=True) or {}
    if not isinstance(d, dict):
        return jsonify(error="a JSON object is expected"), 400
    settings = {k: d.get(k) for k in ("review_slots", "rounds_max", "reviewer", "reviewer_model", "reviewer_effort")
                if k in d}
    if d.get("mode") in (None, "") and not settings:
        return jsonify(error="mode must be one of: %s" % ", ".join(review_jobs.MODES)), 400
    res, err = review_jobs.set_mode(d.get("mode"), u.get("name"), d.get("probe_max"), d.get("reason") or "",
                                    settings=settings)
    if err:
        return jsonify(error=err), 400
    return jsonify(res)


@app.get("/api/review/flow")
@_review_access
def review_flow_view():
    """Plan -> build -> review -> rework -> release -> live for dashboards (``review-flow/1``, fields only additive)."""
    return jsonify(_flow_snapshot())


def _flow_snapshot():
    snap = ORCH.pool_snapshot()
    settings = review_jobs.load_mode()
    index = review_flow.reviewer_index()
    live = {}
    for r in snap.get("runs") or []:
        if r.get("thread_id"):
            live[int(r["thread_id"])] = {"slug": r.get("project"), "started": _epoch(r.get("started_at")),
                                         "role": r.get("role")}
    waiting = []
    for q in snap.get("queue") or []:
        waiting.append({"thread_id": q.get("thread_id"), "slug": q.get("slug"), "since": _thread_waiting_since(q)})

    def info(tid):
        th = db.query_one("SELECT title, project_id FROM threads WHERE id=?", (tid,))
        if not th:
            return None
        row = db.query_one("SELECT MIN(COALESCE(first_started_at, started_at)) AS s FROM tasks WHERE thread_id=?",
                           (tid,))
        return {"title": firm_titles.short_title(th["title"], 120), "project": th["project_id"],
                "started": _epoch(row["s"]) if row else None}
    cap = snap.get("active") if snap.get("active") is not None else (snap.get("max") or None)
    slots = {"max": snap.get("max"), "active": snap.get("active"), "review_slots": snap.get("review_slots", 0),
             "build_slots": (cap - snap.get("review_slots", 0)) if cap else None,
             "busy_build": snap.get("busy", 0) - snap.get("busy_review", 0), "busy_review": snap.get("busy_review", 0)}
    return review_flow.flow_view(review_jobs.list_jobs(), waiting, live, info, settings, slots, index=index)


def _epoch(iso):
    if not iso:
        return None
    try:
        return int(orch._utc_epoch(iso)) or None
    except Exception:
        return None


def _thread_waiting_since(q):
    try:
        row = db.query_one("SELECT MIN(created_at) AS c FROM tasks WHERE thread_id=? AND status='queued'",
                           (int(q.get("thread_id")),))
        return _epoch(row["c"]) if row else None
    except Exception:
        return None


@app.post("/api/review/jobs")
@_review_access
def review_handover():
    d = request.get_json(silent=True) or {}
    try:
        tid = int(d.get("thread_id"))
    except (TypeError, ValueError):
        return jsonify(error="thread_id must be a number"), 400
    row = db.query_one("SELECT project_id FROM threads WHERE id=?", (tid,))
    project = engine.get_project(row["project_id"]) if row else None
    if not project:
        return jsonify(error="task not found"), 404
    job, created, err = review_jobs.hand_over(d, project, _review_by(), REVIEW.targets)
    if err:
        return jsonify(error=err), (409 if err.startswith(("the review runner is off", "probe mode")) else 400)
    return jsonify(job=review_jobs.public_job(job), created=created), (201 if created else 200)


@app.get("/api/review/jobs")
@_review_access
def review_jobs_list():
    jobs = review_jobs.list_jobs()
    if request.args.get("open") in ("1", "true"):
        jobs = [j for j in jobs if j["phase"] in review_jobs.OPEN]
    tid = request.args.get("thread_id", "")
    if tid.isdigit():
        jobs = [j for j in jobs if int(j.get("thread_id") or -1) == int(tid)]
    return jsonify(jobs=[review_jobs.public_job(j) for j in jobs[-200:]])


@app.get("/api/review/jobs/<jid>")
@_review_access
def review_job_get(jid):
    j = review_jobs.read_job(jid)
    if not j:
        return jsonify(error="not found"), 404
    return jsonify(review_jobs.public_job(j, tail=review_runner.TAIL_CHARS))


@app.get("/api/review/jobs/<jid>/steps/<int:nr>/log")
@_review_access
def review_step_log(jid, nr):
    j = review_jobs.read_job(jid)
    if not j:
        return jsonify(error="not found"), 404
    path = os.path.join(review_jobs.logs_dir(), j["id"], "step-0-prepare.log" if nr == 0 else "step-%d.log" % nr)
    if not os.path.isfile(path):
        return jsonify(error="no log for this step"), 404
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(max(0, size - 65536))
        text = f.read().decode("utf-8", "replace")
    return app.response_class(text, mimetype="text/plain; charset=utf-8")


@app.post("/api/review/jobs/<jid>/finding")
@_review_access
def review_finding(jid):
    j, err = review_jobs.record_finding(jid, request.get_json(silent=True), _review_by())
    if err:
        return jsonify(error=err), (404 if err == "not found" else 409 if err.startswith("a finding is accepted") else 400)
    return jsonify(review_jobs.public_job(j))


@app.post("/api/review/jobs/<jid>/cancel")
@_review_access
def review_cancel(jid):
    d = request.get_json(silent=True) or {}
    j, err = review_jobs.cancel(jid, _review_by(), d.get("reason") or "")
    if err:
        return jsonify(error=err), (404 if err == "not found" else 409)
    return jsonify(review_jobs.public_job(j))


# ---------- background: orchestrator + ingest ----------

ORCH = orch.Orchestrator(provider_creds)
ORCH.account_fn = _account_hook   # a no-op while the company core is off (docs/provider-accounts.md)
ORCH.account_gate = _account_gate  # build slots per account; a no-op while the controllers are off (docs/quota-accounts.md)
ORCH.provider_env_fn = _provider_env   # GitHub Copilot: company host + AI-credit cap per run (docs/providers-copilot.md)
_copilot_refresh()                     # the organization's models (admin list + models runs used) are offered at once
# AI-free review runner: containers through the same socket proxy; idles while there is no job (docs/review-runner.md)
REVIEW = review_runner.ReviewRunner(review_runner.DockerExecutor(ORCH._client))
TRAINS = release_api.build_service(ORCH._client)   # inert while AIWERKSTATT_FIRM or its area switch is off


def _deploy_now(project_id, thread_id=None):
    """Build and run the project's app, unless a restricted task holds it (checked again
    right before the build, so a task that started meanwhile still blocks it)."""
    if engine.project_held(project_id):
        return False
    p = engine.get_project(project_id)
    if p and ORCH.deploy(project_id, p["port"], thread_id):
        engine.mark_live_ready(project_id)
        return True
    return False


def _flow_create_thread(project, title, body, model, effort):
    return engine.create_thread(project, title, body, "Review", model=model, effort=effort)["thread_id"]


def _flow_create_comment(project, tid, text, urgent):
    return engine.create_comment(project, tid, text, "Review", urgent=urgent)


def _flow_title(tid):
    row = db.query_one("SELECT title FROM threads WHERE id=?", (tid,))
    return ((row["title"] if row else "") or "").strip()


# build/review split, part 2 (docs/review-runner.md): reviewer start, rework back to the builder session, escalation
FLOW = review_flow.Flow({
    "get_project": engine.get_project, "thread_title": _flow_title, "task_text": engine.thread_task_text,
    "thread_open": engine.thread_is_open, "create_thread": _flow_create_thread,
    "create_comment": _flow_create_comment, "add_event": engine.add_review_event,
    "deploy": lambda pid, tid: _deploy_now(pid, tid), "notify": review_flow.notify,
    "log": lambda m: print("[review-flow] %s" % m, file=sys.stderr, flush=True),
}, orch.WORKSPACES_BIND)


def _on_event(project_id, thread_id, etype):
    """React to one ingested agent event. A reply deploys the app, except while the project
    is held by a restricted task (then the workspace holds unreviewed changes and nothing
    goes live until an admin approves), and except when the build/review flow takes the reply
    (a builder handed over, or a reviewer answered: then a green review decides about the deploy).
    Returns True when a deploy happened."""
    if etype in ("reply", "stopped"):
        engine.review_settle(thread_id)
    if etype != "reply":
        return False
    try:
        taken = FLOW.on_reply(project_id, thread_id)
    except Exception as e:   # the flow must never block an ordinary reply
        _log_loop_error("review flow", e)
        taken = None
    if taken:
        return False
    if engine.project_held(project_id):
        ORCH._note_live(thread_id, "⏸️ Not deployed: a task from a service token is awaiting "
                                   "review in this project. An admin approves or rejects it "
                                   "in the task view.")
        return False
    return _deploy_now(project_id, thread_id)


_loop_errors_seen = set()


def _log_loop_error(step, exc):
    """Background-loop errors used to be swallowed without a trace — that is how the
    self-healing retry stayed broken unnoticed. Log each distinct error once (no log flood
    from a loop that runs every two seconds)."""
    key = (step, type(exc).__name__, str(exc))
    if key in _loop_errors_seen:
        return
    _loop_errors_seen.add(key)
    print("[ingest] %s failed: %s: %s" % (step, type(exc).__name__, exc), file=sys.stderr, flush=True)


FLOW_TICK_S = 6


def _review_loop():
    """The AI-free review runner and the part 2 flow (reviewer start, rework hand-back, escalation, deploy after
    green). Runs only where Docker is reachable: without it no step and no agent could start anyway."""
    print("[review-runner] started", file=sys.stderr, flush=True)
    last_flow = 0.0
    while True:
        try:
            REVIEW.tick()
        except Exception as e:
            _log_loop_error("review runner", e)
        if time.time() - last_flow >= FLOW_TICK_S:
            last_flow = time.time()
            try:
                FLOW.tick()
            except Exception as e:
                _log_loop_error("review flow", e)
        time.sleep(review_runner.TICK_S)


def _ingest_loop():
    time.sleep(2)
    while True:
        try:
            for project_id, thread_id, etype in engine.ingest_once():
                _on_event(project_id, thread_id, etype)
        except Exception as e:
            _log_loop_error("ingest", e)
        try:
            # self-healing: re-queue orphaned/aborted runs with a growing cooldown, bounded by
            # AIWERKSTATT_MAX_RETRIES attempts and a 12 h window (see engine.resurrect_stale_tasks)
            engine.resurrect_stale_tasks(lambda pid: ORCH._alive(pid) is not None)
        except Exception as e:
            _log_loop_error("self-healing", e)
        try:
            _update_tick()
        except Exception as e:
            _log_loop_error("update guard", e)
        time.sleep(2)


QUOTA_TICK_S = 60


def _quota_loop():
    """One regulation round a minute (quota_controller.step). Inert without a usage source; in mode observe it only logs."""
    time.sleep(10)
    while True:
        try:
            if os.environ.get("AIWERKSTATT_QUOTA_LOOP") == "off":     # tests drive step() themselves; the live loop must not touch their files
                time.sleep(QUOTA_TICK_S)
                continue
            if quota_accounts.enabled():
                _quota_accounts_round()   # one controller per provider account replaces the single one
            else:
                quota_controller.step(plant=lambda: ORCH.quota_plant(quota_controller.settings_read()["param"]["urgent_wait_s"]))
        except Exception as e:
            _log_loop_error("quota controller", e)
        time.sleep(QUOTA_TICK_S)


def _quota_accounts_round(now=None):
    """One round of every account controller (docs/quota-accounts.md): pool size plus busy/waiting/reserve per account."""
    wait = quota_controller.DEFAULTS["urgent_wait_s"]

    def plant():
        p = ORCH.quota_plant(wait)
        p["accounts"] = ORCH.account_plant(_account_id_of, wait)
        return p
    return quota_accounts.step_all(plant=plant, readers={"subscription": _account_reading}, usage_dir=engine.USAGE_DIR,
                                   now=now)


def background_enabled():
    """AIWERKSTATT_BACKGROUND=off: ``import app`` starts no background thread (tests that only need the
    routes; the known flakiness came from live loops sharing the test's data directory)."""
    return os.environ.get("AIWERKSTATT_BACKGROUND", "on").strip().lower() not in ("off", "0", "false", "no")


def _start_background():
    try:
        update_guard.on_startup(config.VERSION)   # an install that brought a new version ends its hold here
    except Exception as e:
        _log_loop_error("update guard startup", e)
    if not background_enabled():
        return
    SIGNIN.reset_leftovers()   # sign-in folders of an earlier process: their one-time keys are gone
    threading.Thread(target=ORCH.run_loop, daemon=True, name="orchestrator").start()
    threading.Thread(target=_ingest_loop, daemon=True, name="ingest").start()
    threading.Thread(target=_quota_loop, daemon=True, name="quota-controller").start()
    if firm_switches.master_on():   # read at start like every container switch; switched off, no thread at all
        threading.Thread(target=release_api.loop, args=(TRAINS, _log_loop_error), daemon=True, name="release-train").start()
    if ORCH._client is not None:
        threading.Thread(target=_review_loop, daemon=True, name="review-runner").start()


_start_background()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=config.PORT, debug=True)
