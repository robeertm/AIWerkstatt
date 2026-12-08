"""Web side of sign-in security (company entry S1, docs/sign-in-security.md).

``install(app)`` adds the gate that runs before every route (role table, CSRF, must-enrol, fresh confirmation), the
CSRF cookie, the session cookie flags and the new routes. Everything new is part of the company area ``security``:
while it is off the gate only applies the role table (which encodes the old admin/member rules unchanged), and every
new route answers 404.
"""
import hashlib
import os
import secrets
import time
from functools import wraps

from flask import g, jsonify, request, session
from flask.sessions import SecureCookieSessionInterface
from werkzeug.exceptions import HTTPException

import store
from firm import access, auth, switches, webauthn

CSRF_COOKIE = "aiw_csrf"
CSRF_HEADER = "X-CSRF-Token"
CONFIRM_HEADER = "X-Confirm"
UNSAFE = ("POST", "PUT", "PATCH", "DELETE")


def on():
    return switches.enabled("security")


# ---------------------------------------------------------------- request facts

def page_origin():
    """Origin of the page that sent this request: Origin header, else Referer, else scheme + host."""
    o = request.headers.get("Origin")
    if o and webauthn.origin_host(o):
        return o
    ref = request.headers.get("Referer", "")
    if "://" in ref:
        scheme, rest = ref.split("://", 1)
        cand = "%s://%s" % (scheme, rest.split("/", 1)[0])
        if webauthn.origin_host(cand):
            return cand
    scheme = request.scheme
    if trust_proxy() and request.headers.get("X-Forwarded-Proto") in ("http", "https"):
        scheme = request.headers["X-Forwarded-Proto"]
    return "%s://%s" % (scheme, request.host)


def page_is_https():
    return page_origin().startswith("https://")


def rp_id():
    return os.environ.get("AIWERKSTATT_RP_ID", "").strip().lower() or webauthn.origin_host(page_origin()) or ""


def allowed_origins():
    return tuple(o.strip().rstrip("/") for o in os.environ.get("AIWERKSTATT_PUBLIC_ORIGIN", "").split(",")
                 if o.strip())


def passkey_possible():
    """Browsers offer passkeys only in a secure context (https or localhost)."""
    origin = page_origin()
    allowed = allowed_origins()
    if allowed:
        return origin in allowed
    return origin.startswith("https://") or webauthn.is_local(webauthn.origin_host(origin))


def trust_proxy():
    return os.environ.get("AIWERKSTATT_TRUST_PROXY", "").strip().lower() in ("1", "on", "true", "yes")


def client_addr():
    if trust_proxy():
        hops = [h.strip() for h in request.headers.get("X-Forwarded-For", "").split(",") if h.strip()]
        if hops:
            return hops[-1]          # the address our own proxy saw (clients can only prepend)
    return request.remote_addr or "?"


def session_user():
    return store.get_user(session.get("user")) if session.get("user") else None


def _bearer_only():
    """A request authenticated by a service token, without a browser session: no cookie, nothing to forge."""
    return request.headers.get("Authorization", "").startswith("Bearer ") and not session.get("user")


def _new_csrf():
    session["csrf"] = secrets.token_urlsafe(24)


def _deny(status, body, retry=None):
    resp = jsonify(body)
    resp.status_code = status
    if retry:
        resp.headers["Retry-After"] = str(int(retry))
    return resp


def _too_many(retry, who=None, what="sign-in"):
    auth.note(who, "auth.rate_limited", what, {"addr": client_addr()})
    return _deny(429, {"error": "Too many attempts. Wait a moment and try again.", "retry_after": int(retry)}, retry)


def json_body():
    d = request.get_json(force=True, silent=True)
    return d if isinstance(d, dict) else {}


# ---------------------------------------------------------------- session cookie flags

class SessionCookies(SecureCookieSessionInterface):
    """SameSite=Strict while the security area is on; Secure whenever the page came over https."""

    def get_cookie_samesite(self, app):
        return "Strict" if on() else super().get_cookie_samesite(app)

    def get_cookie_secure(self, app):
        if super().get_cookie_secure(app):
            return True
        try:
            return on() and page_is_https()
        except RuntimeError:     # outside a request
            return False


# ---------------------------------------------------------------- the gate

def _netloc(origin):
    o = (origin or "").strip().rstrip("/").lower()
    return o.split("://", 1)[1] if "://" in o else ""


def cross_site_write():
    """True for a browser write that comes from another origin (security review A1, docs/security.md).

    Applies in every mode, also while the company part is off: apps the agents build are served on other ports of
    the same host, and browsers count another port as the same site, so SameSite cookies alone do not stop a form
    on such an app from posting here. Browsers always send ``Origin`` on a cross-origin POST; a page cannot forge
    it, nor set ``X-Forwarded-Host`` without a CORS preflight (this app answers none). Accepted: the address the
    request was sent to (``Host``, or ``X-Forwarded-Host`` from a reverse proxy) and ``AIWERKSTATT_PUBLIC_ORIGIN``.
    No ``Origin`` (scripts, old clients) is left to the other checks; ``null`` (sandboxed frames, files) is refused."""
    if request.method not in UNSAFE or _bearer_only():
        return False
    o = request.headers.get("Origin")
    if o is None:
        return False
    if o.strip().lower() == "null":
        return True
    if o.strip().rstrip("/") in allowed_origins():
        return False
    got = _netloc(o)
    hosts = {request.host.lower()}
    hosts.update(h.strip().lower() for h in request.headers.get("X-Forwarded-Host", "").split(",") if h.strip())
    return not got or got not in hosts


def gate(current_user):
    """Runs before every route, after the service-token gate."""
    if request.routing_exception is not None:
        return None                   # unknown URL or method: Flask answers 404 / 405 as before
    if cross_site_write():
        return _deny(403, {"error": "This request came from another site and was refused.", "cross_site": True})
    sec = on()
    if sec and "csrf" not in session:
        _new_csrf()
    if sec and request.method in UNSAFE and not _bearer_only():
        want = session.get("csrf") or ""
        sent = request.headers.get(CSRF_HEADER, "")
        cookie = request.cookies.get(CSRF_COOKIE, "")
        if not (want and secrets.compare_digest(sent, want) and secrets.compare_digest(cookie, want)):
            return _deny(403, {"error": "The page was open too long. Reload it and try again.", "csrf": True})
    u = current_user()
    must = False
    if sec and u and not u.get("api"):
        must, _ = auth.enrolment_state(u["name"], u.get("role"))
    d = access.decide(request.endpoint, request.method, u, security_on=sec, must_enroll=must)
    if (d is None and sec and u and not u.get("api") and request.method in UNSAFE
            and request.endpoint in access.FACTOR_ENROL and auth.has_factor(u["name"])):
        d = access.Decision(None, None, "factors")
    if d is None:
        return None
    if d.confirm:
        ok, reason = auth.confirm_consume(request.headers.get(CONFIRM_HEADER, ""), u["name"], d.confirm,
                                          request.method, request.path, request.get_data(cache=True))
        if ok:
            g.confirmed = d.confirm
            return None
        return _deny(403, {"error": "Please confirm this action.", "confirm_required": True,
                           "purpose": d.confirm, "reason": reason})
    return _deny(d.status, d.body)


def after(resp):
    if on() and session.get("csrf") and request.cookies.get(CSRF_COOKIE) != session["csrf"]:
        resp.set_cookie(CSRF_COOKIE, session["csrf"], samesite="Strict", secure=page_is_https(),
                        httponly=False, path="/", max_age=60 * 60 * 24 * 30)
    return resp


def area_route(fn):
    """404 while the security area is off (before any sign-in check), 401 without a browser session."""
    @wraps(fn)
    def wrap(*a, **k):
        if not on():
            return _deny(404, {"error": "Not found."})
        if fn.__name__ != "login_second" and not session_user():
            return _deny(401, {"error": "Please sign in.", "need_login": True})
        return fn(*a, **k)
    return wrap


# ---------------------------------------------------------------- pieces used by app.py

def me_security(u):
    """The ``security`` block of GET /api/me (only while the area is on)."""
    must, deadline = auth.enrolment_state(u["name"], u.get("role"))
    f = auth.factor_summary(u["name"])
    return {"on": True, "csrf": session.get("csrf"), "role": u.get("role"), "password_set": f["password_set"],
            "factors": {"totp": f["totp"]["on"], "passkeys": len(f["passkeys"]), "recovery_left": f["recovery_left"]},
            "must_enroll": must, "enroll_deadline": deadline, "passkey_possible": passkey_possible(),
            "require_admin_2fa": auth.security_settings()["require_admin_2fa"]}


def login(d):
    """POST /api/login while the area is on. Returns a response."""
    name = str(d.get("name") or "").strip()[:64]
    addr = client_addr()
    for brake, k in ((auth.LOGIN_BY_ADDR, addr), (auth.LOGIN_BY_NAME, auth.key(name))):
        retry = brake.retry_after(k)
        if retry:
            return _too_many(retry, name or None)
    secret = d.get("password") if d.get("password") not in (None, "") else d.get("pin")
    u = store.get_user(name) if name else None
    ok = bool(u) and auth.check_first_factor(u["name"], str(secret or ""),
                                              lambda n, s: store.verify(n, s) is not None)
    if not ok:
        auth.LOGIN_BY_ADDR.fail(addr)
        auth.LOGIN_BY_NAME.fail(auth.key(name))
        auth.note(u["name"] if u else None, "auth.login_failed", "", {"addr": addr})
        return _deny(401, {"error": "Wrong name, PIN or password."})
    auth.LOGIN_BY_NAME.clear(auth.key(name))
    session.clear()
    _new_csrf()
    if auth.has_factor(u["name"]):
        session["pending"] = {"name": u["name"], "at": time.time()}
        methods = auth.factor_methods(u["name"], passkey_possible())
        opts = auth.passkey_request_options(u["name"], "passkey-login") if "passkey" in methods else None
        return jsonify(second_factor={"methods": methods, "passkey": opts})
    return _sign_in(u, "first")


def _sign_in(u, how):
    session.pop("pending", None)
    session["user"] = u["name"]
    session.permanent = True
    auth.note(u["name"], "auth.login", "", {"factor": how, "addr": client_addr()})
    return jsonify(user=store.public_user(u))


def install(app, current_user):
    app.session_interface = SessionCookies()

    @app.before_request
    def _access_gate():
        return gate(current_user)

    @app.after_request
    def _csrf_cookie(resp):
        return after(resp)

    def me_name():
        return session_user()["name"]

    # ---- second step of the sign-in
    @app.post("/api/login/second", endpoint="login_second")
    @area_route
    def login_second():
        p = session.get("pending") or {}
        if not p.get("name") or time.time() - float(p.get("at") or 0) > auth.PENDING_TTL:
            session.pop("pending", None)
            return _deny(401, {"error": "Sign in again.", "need_login": True})
        name = p["name"]
        retry = auth.CODE_BY_NAME.retry_after(auth.key(name))
        if retry:
            return _too_many(retry, name, "second-factor")
        d = json_body()
        method = d.get("method")
        msg = "The code does not match."
        try:
            ok = auth.check_second_factor(name, method, d, "passkey-login", allowed_origins())
        except auth.AuthError as e:
            ok, msg = False, str(e)
        if not ok:
            auth.CODE_BY_NAME.fail(auth.key(name))
            auth.note(name, "auth.second_factor_failed", str(method or "")[:20])
            return _deny(401, {"error": msg})
        auth.CODE_BY_NAME.clear(auth.key(name))
        u = store.get_user(name)
        if not u:
            session.clear()
            return _deny(401, {"error": "Sign in again.", "need_login": True})
        session.clear()
        _new_csrf()
        session["mfa"] = True
        return _sign_in(u, str(method))

    # ---- own factors
    @app.get("/api/me/factors", endpoint="me_factors")
    @area_route
    def me_factors():
        return jsonify(auth.factor_summary(me_name()))

    @app.post("/api/me/factors/totp/begin", endpoint="totp_begin")
    @area_route
    def totp_begin():
        if auth.totp_on(me_name()):
            return _deny(400, {"error": "An authenticator app is already set up. Remove it first."})
        return jsonify(auth.totp_begin(me_name()))

    @app.post("/api/me/factors/totp/finish", endpoint="totp_finish")
    @area_route
    def totp_finish():
        name = me_name()
        retry = auth.CODE_BY_NAME.retry_after(auth.key(name))
        if retry:
            return _too_many(retry, name, "totp-setup")
        try:
            codes = auth.totp_finish(name, json_body().get("code"))
        except auth.AuthError as e:
            auth.CODE_BY_NAME.fail(auth.key(name))
            return _deny(400, {"error": str(e)})
        return jsonify(ok=True, recovery_codes=codes)

    def _last_factor_required(name):
        u = store.get_user(name)
        s = auth.security_settings()
        return bool(u and u["role"] == "admin" and s["require_admin_2fa"])

    @app.delete("/api/me/factors/totp", endpoint="totp_remove")
    @area_route
    def totp_remove():
        name = me_name()
        if not auth.totp_on(name):
            return _deny(404, {"error": "No authenticator app is set up."})
        if not auth.passkeys(name) and _last_factor_required(name):
            return _deny(400, {"error": "Admins need a second factor here. Add another one first."})
        auth.totp_remove(name)
        return jsonify(ok=True)

    @app.post("/api/me/factors/passkey/begin", endpoint="passkey_begin")
    @area_route
    def passkey_begin():
        if not passkey_possible():
            return _deny(400, {"error": "Passkeys need https or localhost.", "insecure_context": True})
        name = me_name()
        handle = hashlib.sha256(("aiwerkstatt-user:" + auth.key(name)).encode("utf-8")).digest()
        return jsonify(auth.passkey_register_begin(name, handle, rp_id()))

    @app.post("/api/me/factors/passkey/finish", endpoint="passkey_finish")
    @area_route
    def passkey_finish():
        d = json_body()
        try:
            pk_id, codes = auth.passkey_register_finish(me_name(), d.get("credential"), d.get("label"),
                                                        allowed_origins())
        except auth.AuthError as e:
            return _deny(400, {"error": str(e)})
        return jsonify(ok=True, id=pk_id, recovery_codes=codes)

    @app.delete("/api/me/factors/passkey/<int:pk_id>", endpoint="passkey_remove")
    @area_route
    def passkey_remove(pk_id):
        name = me_name()
        if not any(p["id"] == pk_id for p in auth.passkeys(name)):
            return _deny(404, {"error": "No such passkey."})
        if len(auth.passkeys(name)) == 1 and not auth.totp_on(name) and _last_factor_required(name):
            return _deny(400, {"error": "Admins need a second factor here. Add another one first."})
        auth.passkey_remove(name, pk_id)
        return jsonify(ok=True)

    @app.post("/api/me/factors/recovery", endpoint="recovery_new")
    @area_route
    def recovery_new():
        name = me_name()
        if not auth.has_factor(name):
            return _deny(400, {"error": "Add a passkey or an authenticator app first."})
        return jsonify(recovery_codes=auth.new_recovery_codes(name))

    @app.post("/api/me/password", endpoint="password_set")
    @area_route
    def password_set():
        try:
            auth.set_password(me_name(), json_body().get("password"))
        except auth.AuthError as e:
            return _deny(400, {"error": str(e)})
        return jsonify(ok=True)

    @app.delete("/api/me/password", endpoint="password_clear")
    @area_route
    def password_clear():
        auth.clear_password(me_name())
        return jsonify(ok=True)

    # ---- fresh confirmation
    @app.post("/api/confirm/begin", endpoint="confirm_begin")
    @area_route
    def confirm_begin():
        u = session_user()
        d = json_body()
        method = str(d.get("method") or "POST").upper()
        path = d.get("path")
        body = d.get("body") if isinstance(d.get("body"), str) else ""
        if method not in UNSAFE or not isinstance(path, str) or not path.startswith("/api/") or "?" in path:
            return _deny(400, {"error": "Unknown action."})
        try:
            endpoint, _ = app.url_map.bind("localhost").match(path, method=method)
        except HTTPException:
            return _deny(400, {"error": "Unknown action."})
        r = access.rule(endpoint)
        purpose = r.confirm if r else None
        if r and not purpose and endpoint in access.FACTOR_ENROL and auth.has_factor(u["name"]):
            purpose = "factors"            # a further factor (see gate)
        if not purpose:
            return _deny(400, {"error": "This action needs no confirmation."})
        dec = access.decide(endpoint, method, u, security_on=True)
        if dec is not None and not dec.confirm:
            return _deny(dec.status, dec.body)
        cid = auth.confirm_begin(u["name"], purpose, method, path, body)
        methods = auth.factor_methods(u["name"], passkey_possible()) if auth.has_factor(u["name"]) else ["secret"]
        opts = auth.passkey_request_options(u["name"], "passkey-confirm") if "passkey" in methods else None
        return jsonify(id=cid, purpose=purpose, expires_in=auth.CONFIRM_TTL, methods=methods, passkey=opts)

    @app.post("/api/confirm/finish", endpoint="confirm_finish")
    @area_route
    def confirm_finish():
        name = me_name()
        d = json_body()
        c = auth.confirm_get(d.get("id"), name)
        if not c:
            return _deny(403, {"error": "The confirmation expired. Try again.", "confirm_expired": True})
        retry = auth.CODE_BY_NAME.retry_after(auth.key(name))
        if retry:
            return _too_many(retry, name, "confirm")
        if not auth.confirm_attempt(c["id"]):
            return _deny(403, {"error": "Too many tries. Start again.", "confirm_expired": True})
        method = d.get("method")
        msg = "That did not match."
        try:
            if auth.has_factor(name):
                if method not in ("passkey", "totp", "recovery"):
                    return _deny(400, {"error": "Use your passkey or authenticator app."})
                ok = auth.check_second_factor(name, method, d, "passkey-confirm", allowed_origins())
            else:
                if method != "secret":
                    return _deny(400, {"error": "Enter your PIN or password."})
                ok = auth.check_first_factor(name, d.get("secret"), lambda n, s: store.verify(n, s) is not None)
        except auth.AuthError as e:
            ok, msg = False, str(e)
        if not ok:
            auth.CODE_BY_NAME.fail(auth.key(name))
            auth.note(name, "confirm.failed", c["path"], {"purpose": c["purpose"]})
            return _deny(403, {"error": msg, "confirm_failed": True})
        auth.CODE_BY_NAME.clear(auth.key(name))
        try:
            token = auth.confirm_issue(c["id"])
        except auth.AuthError as e:
            return _deny(403, {"error": str(e), "confirm_expired": True})
        left = max(1, int(auth.CONFIRM_TTL - (time.time() - c["created_ts"])))
        return jsonify(token=token, expires_in=left)

    # ---- admin: settings, roles, factors of others
    @app.get("/api/security/settings", endpoint="security_settings_get")
    @area_route
    def security_settings_get():
        return jsonify(auth.security_settings())

    @app.post("/api/security/settings", endpoint="security_settings_set")
    @area_route
    def security_settings_set():
        d = json_body()
        if not isinstance(d.get("require_admin_2fa"), bool):
            return _deny(400, {"error": "require_admin_2fa must be true or false."})
        return jsonify(auth.set_require_admin_2fa(d["require_admin_2fa"], me_name()))

    @app.post("/api/users/<name>/role", endpoint="user_role_set")
    @area_route
    def user_role_set(name):
        role = json_body().get("role")
        if role not in auth.ROLES:
            return _deny(400, {"error": "Role must be admin, member or guest."})
        if auth.key(name) == auth.key(me_name()):
            return _deny(400, {"error": "You can't change your own role."})
        try:
            u = store.set_role(name, role)
        except ValueError as e:
            return _deny(400, {"error": str(e)})
        auth.note(me_name(), "users.role", auth.actor(name), {"role": role})
        return jsonify(user=u)

    @app.delete("/api/users/<name>/factors", endpoint="user_factors_reset")
    @area_route
    def user_factors_reset(name):
        if not store.get_user(name):
            return _deny(404, {"error": "No such user."})
        auth.reset_factors(name, me_name())
        return jsonify(ok=True)
