"""Sign-in security without Flask: passwords, TOTP, passkeys, recovery codes, fresh confirmations, settings, brakes.

Company entry S1 (docs/sign-in-security.md). Standard library plus werkzeug's password hashing (already a Flask
dependency). Every table lives in the company database (``firm.store``); nothing here runs while the security area
is off, because the web app only calls in when ``switches.enabled("security")`` is true.

User names are stored lower case (the users table compares names case-insensitively).

CLI (on the host, for the last admin who lost every factor):
    python -m firm.auth reset-factors <name>
"""
import base64
import collections
import hashlib
import hmac
import json
import os
import secrets
import struct
import sys
import threading
import time
import urllib.parse

from werkzeug.security import check_password_hash, generate_password_hash

import secret_box

from . import audit, store, switches, webauthn

# ---------------------------------------------------------------- constants

CONFIRM_TTL = 120            # seconds from begin to use
CHALLENGE_TTL = 300          # passkey challenges, pending TOTP enrolment
PENDING_TTL = 300            # password ok, second factor outstanding
GRACE_HOURS = 48             # admins without a factor after the requirement was switched on
CONFIRM_ATTEMPTS = 5
PASSWORD_MIN, PASSWORD_MAX = 10, 128
TOTP_STEP, TOTP_DIGITS, TOTP_DRIFT = 30, 6, 1
RECOVERY_COUNT = 10
LABEL_MAX = 60

ROLES = ("admin", "member", "guest")


class AuthError(ValueError):
    """A refused step; the message is safe to show."""


# Authenticator-app secrets are stored encrypted (secret_box, docs/security.md, "Encryption at rest"). A missing or different secret
# key never turns the factor off: it stays on, the code cannot be checked, and the user is told what else works.
MSG_TOTP_KEY = ("The authenticator code cannot be checked right now: the server's secret key is missing or "
                "different. Use a passkey or a recovery code, or ask the administrator to restore the key file. "
                "Nothing was changed or turned off.")


def _data_dir():
    return os.path.dirname(os.path.abspath(store.db_path()))


def _seal_for(c, aad, secret):
    """Encrypt ``secret`` inside the open transaction ``c`` (records the key fingerprint on first use; raises
    ``secret_box.SecretKeyError`` when the key at hand does not fit what is stored)."""
    return secret_box.seal(secret_box.write_key(c, _data_dir()), aad, secret)


def _open_totp(aad, stored):
    """Plain authenticator secret of a stored value (legacy plaintext is returned as it is)."""
    if not secret_box.is_sealed(stored):
        return stored
    v = secret_box.reveal(_data_dir(), aad, stored, None)
    if v is None:
        raise AuthError(MSG_TOTP_KEY)
    return v


def _totp_aad(name):
    return "totp:" + key(name)


def enabled():
    return switches.enabled("security")


def key(name):
    return (name or "").strip().lower()


def actor(name):
    """Audit actor for a user name: ``user:<slug>`` (the audit chain allows a narrow alphabet)."""
    slug = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "_.-") else "-" for ch in key(name))[:56]
    return "user:" + (slug.strip("-") or "unknown")


def note(name, action, target="", detail=""):
    """Audit line; never raises (the audit must not turn a sign-in into an error)."""
    try:
        audit.append(actor(name) if name else "anonymous", action, target, detail)
    except Exception:   # pragma: no cover - audit switched off or database busy
        pass


def _now():
    return time.time()


def _sha(text):
    return hashlib.sha256(text.encode("utf-8") if isinstance(text, str) else text).hexdigest()


# ---------------------------------------------------------------- rate limits ("brakes")

class Brake:
    """Sliding window of failures per key, in memory (one web process)."""

    def __init__(self, limit, window_s):
        self.limit, self.window = limit, window_s
        self._hits = collections.defaultdict(collections.deque)
        self._lock = threading.Lock()

    def _trim(self, q, now):
        while q and q[0] <= now - self.window:
            q.popleft()

    def retry_after(self, k, now=None):
        """Seconds until ``k`` may try again; 0 = free."""
        now = _now() if now is None else now
        with self._lock:
            q = self._hits.get(k)
            if not q:
                return 0
            self._trim(q, now)
            if len(q) < self.limit:
                return 0
            return max(1, int(q[0] + self.window - now) + 1)

    def fail(self, k, now=None):
        now = _now() if now is None else now
        with self._lock:
            q = self._hits[k]
            self._trim(q, now)
            q.append(now)

    def clear(self, k):
        with self._lock:
            self._hits.pop(k, None)

    def reset(self):
        with self._lock:
            self._hits.clear()


LOGIN_BY_ADDR = Brake(20, 900)
LOGIN_BY_NAME = Brake(8, 900)
CODE_BY_NAME = Brake(6, 300)


def reset_brakes():
    for b in (LOGIN_BY_ADDR, LOGIN_BY_NAME, CODE_BY_NAME):
        b.reset()


# ---------------------------------------------------------------- settings

def get_setting(k, default=None):
    r = store.query_one("SELECT value FROM firm_settings WHERE key=?", (k,))
    if not r:
        return default
    try:
        return json.loads(r["value"])
    except ValueError:
        return default


def set_setting(k, value, by=""):
    with store.tx() as c:
        c.execute("INSERT INTO firm_settings(key, value, updated, updated_by) VALUES(?,?,?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated=excluded.updated, "
                  "updated_by=excluded.updated_by", (k, json.dumps(value), store.iso(), by))


def security_settings():
    s = get_setting("require_admin_2fa", {}) or {}
    return {"require_admin_2fa": bool(s.get("on")), "since": s.get("since"), "grace_hours": GRACE_HOURS}


def set_require_admin_2fa(on, by):
    cur = get_setting("require_admin_2fa", {}) or {}
    if bool(cur.get("on")) == bool(on):
        return security_settings()
    set_setting("require_admin_2fa", {"on": bool(on), "since": _now() if on else None}, by)
    note(by, "security.settings", "require_admin_2fa", {"on": bool(on)})
    return security_settings()


def enrolment_state(name, role, now=None):
    """(must_enroll, deadline_ts or None) for a signed-in user."""
    if role != "admin":
        return False, None
    s = get_setting("require_admin_2fa", {}) or {}
    if not s.get("on") or has_factor(name):
        return False, None
    deadline = float(s.get("since") or 0) + GRACE_HOURS * 3600
    now = _now() if now is None else now
    return now >= deadline, deadline


# ---------------------------------------------------------------- user rows

def _row(name):
    return store.query_one("SELECT * FROM user_auth WHERE name=?", (key(name),))


def _ensure(c, name):
    c.execute("INSERT OR IGNORE INTO user_auth(name, updated) VALUES(?,?)", (key(name), store.iso()))


def forget_user(name):
    """A user was removed: drop every factor and password, so a new user of the same name starts clean."""
    with store.tx() as c:
        c.execute("DELETE FROM user_auth WHERE name=?", (key(name),))
        c.execute("DELETE FROM user_passkeys WHERE name=?", (key(name),))
        c.execute("DELETE FROM auth_challenges WHERE name=?", (key(name),))


# ---------------------------------------------------------------- password

def password_set(name):
    r = _row(name)
    return bool(r and r["password_hash"])


def set_password(name, password):
    if not isinstance(password, str) or not (PASSWORD_MIN <= len(password) <= PASSWORD_MAX):
        raise AuthError("Password must be %d-%d characters." % (PASSWORD_MIN, PASSWORD_MAX))
    if password.strip() != password or password.isdigit() and len(set(password)) == 1:
        raise AuthError("Choose a stronger password.")
    with store.tx() as c:
        _ensure(c, name)
        c.execute("UPDATE user_auth SET password_hash=?, updated=? WHERE name=?",
                  (generate_password_hash(password), store.iso(), key(name)))
    note(name, "auth.password_set")


def clear_password(name):
    with store.tx() as c:
        c.execute("UPDATE user_auth SET password_hash=NULL, updated=? WHERE name=?", (store.iso(), key(name)))
    note(name, "auth.password_removed")


def check_first_factor(name, secret, check_pin):
    """Password when the user has one, otherwise the PIN (``check_pin(name, secret)`` -> bool)."""
    if not isinstance(secret, str) or not secret or len(secret) > PASSWORD_MAX:
        return False
    r = _row(name)
    if r and r["password_hash"]:
        return check_password_hash(r["password_hash"], secret)
    return bool(check_pin(name, secret))


# ---------------------------------------------------------------- TOTP (RFC 6238)

def hotp(secret_bytes, counter, digits=TOTP_DIGITS):
    mac = hmac.new(secret_bytes, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def totp_at(secret_bytes, ts, digits=TOTP_DIGITS):
    return hotp(secret_bytes, int(ts) // TOTP_STEP, digits)


def _b32(secret_text):
    return base64.b32decode(secret_text + "=" * (-len(secret_text) % 8))


def totp_match(secret_text, code, last_step=0, now=None):
    """Step number of the matching code within +-TOTP_DRIFT steps and newer than ``last_step``; None otherwise."""
    code = "".join(ch for ch in str(code or "") if not ch.isspace())
    if len(code) != TOTP_DIGITS or not code.isdigit():
        return None
    now = _now() if now is None else now
    step = int(now) // TOTP_STEP
    key_bytes = _b32(secret_text)
    for s in range(step - TOTP_DRIFT, step + TOTP_DRIFT + 1):
        if s > last_step and hmac.compare_digest(hotp(key_bytes, s), code):
            return s
    return None


def totp_on(name):
    r = _row(name)
    return bool(r and r["totp_secret"])


def totp_begin(name, issuer="AIWerkstatt"):
    secret = base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")
    with store.tx() as c:   # the pending secret is encrypted as well (it is a live secret for up to CHALLENGE_TTL)
        sealed = _seal_for(c, "totp-enroll:" + key(name), secret)
    _challenge_put(name, "totp-enroll", webauthn.b64u(secrets.token_bytes(16)), {"secret": sealed})
    label = urllib.parse.quote("%s:%s" % (issuer, name))
    uri = "otpauth://totp/%s?secret=%s&issuer=%s&algorithm=SHA1&digits=%d&period=%d" % (
        label, secret, urllib.parse.quote(issuer), TOTP_DIGITS, TOTP_STEP)
    return {"secret": secret, "uri": uri}


def totp_finish(name, code, now=None):
    """Activate the pending secret when ``code`` matches. Returns new recovery codes when this is the first factor."""
    with store.tx() as c:
        r = c.execute("SELECT challenge, extra, created_ts FROM auth_challenges WHERE name=? AND kind='totp-enroll' "
                      "ORDER BY created_ts DESC LIMIT 1", (key(name),)).fetchone()
    if not r or _now() - r["created_ts"] > CHALLENGE_TTL:
        raise AuthError("Setup expired. Start again.")
    try:
        sealed = json.loads(r["extra"] or "{}").get("secret")
    except ValueError:
        sealed = None
    if sealed:
        pending = _open_totp("totp-enroll:" + key(name), sealed)
    else:       # a pending setup of an older version (the secret was the challenge itself)
        pending = r["challenge"]
    step = totp_match(pending, code, 0, now)
    if step is None:
        raise AuthError("The code does not match. Check the clock of your device.")
    first = not has_factor(name)
    with store.tx() as c:
        _ensure(c, name)
        c.execute("UPDATE user_auth SET totp_secret=?, totp_created=?, totp_last_step=?, updated=? WHERE name=?",
                  (_seal_for(c, _totp_aad(name), pending), store.iso(), step, store.iso(), key(name)))
        c.execute("DELETE FROM auth_challenges WHERE name=? AND kind='totp-enroll'", (key(name),))
    note(name, "auth.factor_added", "totp")
    return new_recovery_codes(name, audit_it=False) if first else None


def totp_verify(name, code, now=None):
    """Check and consume one TOTP code (each step once). Raises AuthError (and changes nothing) when the stored
    secret cannot be decrypted: the factor stays on."""
    with store.tx() as c:
        r = c.execute("SELECT totp_secret, totp_last_step FROM user_auth WHERE name=?", (key(name),)).fetchone()
        if not r or not r["totp_secret"]:
            return False
        step = totp_match(_open_totp(_totp_aad(name), r["totp_secret"]), code, r["totp_last_step"] or 0, now)
        if step is None:
            return False
        c.execute("UPDATE user_auth SET totp_last_step=? WHERE name=?", (step, key(name)))
    return True


def totp_remove(name):
    with store.tx() as c:
        c.execute("UPDATE user_auth SET totp_secret=NULL, totp_created=NULL, totp_last_step=0, updated=? "
                  "WHERE name=?", (store.iso(), key(name)))
    note(name, "auth.factor_removed", "totp")
    _drop_recovery_without_factor(name)


# ---------------------------------------------------------------- recovery codes

def _norm_code(code):
    return "".join(ch for ch in str(code or "").lower() if ch.isalnum())


def new_recovery_codes(name, audit_it=True):
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    codes = ["".join(secrets.choice(alphabet) for _ in range(10)) for _ in range(RECOVERY_COUNT)]
    shown = ["%s-%s" % (cd[:5], cd[5:]) for cd in codes]
    with store.tx() as c:
        _ensure(c, name)
        c.execute("UPDATE user_auth SET recovery=?, updated=? WHERE name=?",
                  (json.dumps([_sha(cd) for cd in codes]), store.iso(), key(name)))
    if audit_it:
        note(name, "auth.recovery_regenerated")
    return shown


def recovery_left(name):
    r = _row(name)
    try:
        return len(json.loads(r["recovery"])) if r else 0
    except ValueError:
        return 0


def use_recovery_code(name, code):
    h = _sha(_norm_code(code))
    with store.tx() as c:
        r = c.execute("SELECT recovery FROM user_auth WHERE name=?", (key(name),)).fetchone()
        if not r:
            return False
        try:
            left = json.loads(r["recovery"])
        except ValueError:
            return False
        match = [x for x in left if hmac.compare_digest(x, h)]
        if not match:
            return False
        left.remove(match[0])
        c.execute("UPDATE user_auth SET recovery=? WHERE name=?", (json.dumps(left), key(name)))
    note(name, "auth.recovery_used", "", {"left": len(left)})
    return True


# ---------------------------------------------------------------- passkeys

def passkeys(name):
    return [{"id": r["id"], "label": r["label"], "created": r["created"], "last_used": r["last_used"]}
            for r in store.query_all("SELECT id, label, created, last_used FROM user_passkeys WHERE name=? "
                                     "ORDER BY id", (key(name),))]


def _passkey_rows(name):
    return store.query_all("SELECT * FROM user_passkeys WHERE name=? ORDER BY id", (key(name),))


def has_factor(name):
    return totp_on(name) or bool(_passkey_rows(name))


def factor_methods(name, passkey_possible=True):
    m = []
    if passkey_possible and _passkey_rows(name):
        m.append("passkey")
    if totp_on(name):
        m.append("totp")
    if recovery_left(name):
        m.append("recovery")
    return m


def _challenge_put(name, kind, challenge, extra):
    now = _now()
    with store.tx() as c:
        c.execute("DELETE FROM auth_challenges WHERE created_ts < ?", (now - CHALLENGE_TTL,))
        c.execute("DELETE FROM auth_challenges WHERE name=? AND kind=?", (key(name), kind))
        c.execute("INSERT INTO auth_challenges(challenge, name, kind, created_ts, extra) VALUES(?,?,?,?,?)",
                  (challenge, key(name), kind, now, json.dumps(extra)))


def _challenge_take(name, kind, challenge):
    """Consume a challenge once. Returns its extra dict or raises."""
    if not isinstance(challenge, str) or not challenge:
        raise AuthError("No passkey request is open. Start again.")
    with store.tx() as c:
        r = c.execute("SELECT * FROM auth_challenges WHERE challenge=? AND name=? AND kind=?",
                      (challenge, key(name), kind)).fetchone()
        c.execute("DELETE FROM auth_challenges WHERE challenge=?", (challenge,))
    if not r or _now() - r["created_ts"] > CHALLENGE_TTL:
        raise AuthError("The passkey request expired. Start again.")
    return json.loads(r["extra"] or "{}")


def _client_challenge(cred):
    """The challenge a credential answers (from its client data), to find the open request."""
    try:
        raw = webauthn.unb64u(cred["response"]["clientDataJSON"])
        return json.loads(raw.decode("utf-8")).get("challenge")
    except (KeyError, TypeError, ValueError, webauthn.WebAuthnError):
        return None


def passkey_register_begin(name, user_handle, rp_id, rp_name="AIWerkstatt"):
    challenge = webauthn.b64u(secrets.token_bytes(32))
    _challenge_put(name, "passkey-register", challenge, {"rp_id": rp_id})
    return {"publicKey": {
        "challenge": challenge,
        "rp": {"id": rp_id, "name": rp_name},
        "user": {"id": webauthn.b64u(user_handle), "name": name, "displayName": name},
        "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in webauthn.ALGS],
        "timeout": CHALLENGE_TTL * 1000,
        "attestation": "none",
        "authenticatorSelection": {"residentKey": "preferred", "userVerification": "preferred"},
        "excludeCredentials": [{"type": "public-key", "id": r["credential_id"]} for r in _passkey_rows(name)],
    }}


def passkey_register_finish(name, cred, label, allowed_origins=()):
    extra = _challenge_take(name, "passkey-register", _client_challenge(cred))
    try:
        rec = webauthn.verify_registration(cred, _client_challenge(cred), extra["rp_id"], allowed_origins)
    except webauthn.WebAuthnError as e:
        raise AuthError("Passkey not accepted: %s." % e)
    label = (str(label or "").strip() or "Passkey")[:LABEL_MAX]
    first = not has_factor(name)
    try:
        with store.tx() as c:
            cur = c.execute("INSERT INTO user_passkeys(name, credential_id, public_key, sign_count, rp_id, label, "
                            "created) VALUES(?,?,?,?,?,?,?)",
                            (key(name), rec["credential_id"], json.dumps(rec["public_key"]), rec["sign_count"],
                             rec["rp_id"], label, store.iso()))
            pk_id = cur.lastrowid
    except Exception as e:
        if "UNIQUE" in str(e):
            raise AuthError("This passkey is already registered.")
        raise
    note(name, "auth.factor_added", "passkey", {"id": pk_id})
    return pk_id, (new_recovery_codes(name, audit_it=False) if first else None)


def passkey_request_options(name, kind, rp_id=None):
    """Options for ``navigator.credentials.get`` (sign-in or confirmation); None without a passkey."""
    rows = _passkey_rows(name)
    if rp_id:
        rows = [r for r in rows if r["rp_id"] == rp_id]
    if not rows:
        return None
    challenge = webauthn.b64u(secrets.token_bytes(32))
    _challenge_put(name, kind, challenge, {})
    return {"publicKey": {
        "challenge": challenge, "rpId": rows[0]["rp_id"], "timeout": CHALLENGE_TTL * 1000,
        "userVerification": "preferred",
        "allowCredentials": [{"type": "public-key", "id": r["credential_id"]} for r in rows],
    }}


def passkey_verify(name, kind, cred, allowed_origins=()):
    """Check an assertion for ``name``; consumes the challenge, updates the counter."""
    challenge = _client_challenge(cred)
    _challenge_take(name, kind, challenge)
    cid = cred.get("id") if isinstance(cred, dict) else None
    row = store.query_one("SELECT * FROM user_passkeys WHERE name=? AND credential_id=?", (key(name), cid or ""))
    if not row:
        raise AuthError("This passkey is not registered for this user.")
    stored = {"rp_id": row["rp_id"], "public_key": json.loads(row["public_key"]), "sign_count": row["sign_count"]}
    try:
        count = webauthn.verify_assertion(cred, challenge, stored, allowed_origins)
    except webauthn.WebAuthnError as e:
        raise AuthError("Passkey not accepted: %s." % e)
    with store.tx() as c:
        c.execute("UPDATE user_passkeys SET sign_count=?, last_used=? WHERE id=?", (count, store.iso(), row["id"]))
    return True


def passkey_remove(name, pk_id):
    with store.tx() as c:
        n = c.execute("DELETE FROM user_passkeys WHERE id=? AND name=?", (pk_id, key(name))).rowcount
    if n:
        note(name, "auth.factor_removed", "passkey", {"id": pk_id})
        _drop_recovery_without_factor(name)
    return bool(n)


def _drop_recovery_without_factor(name):
    """Recovery codes stand in for a factor; with no factor left they would be a second password."""
    if not has_factor(name):
        with store.tx() as c:
            c.execute("UPDATE user_auth SET recovery='[]' WHERE name=?", (key(name),))


def reset_factors(name, by):
    with store.tx() as c:
        c.execute("UPDATE user_auth SET totp_secret=NULL, totp_created=NULL, totp_last_step=0, recovery='[]', "
                  "updated=? WHERE name=?", (store.iso(), key(name)))
        c.execute("DELETE FROM user_passkeys WHERE name=?", (key(name),))
    note(by, "users.factors_reset", actor(name))


def factor_summary(name):
    r = _row(name)
    return {"totp": {"on": bool(r and r["totp_secret"]), "created": r["totp_created"] if r else None},
            "passkeys": passkeys(name), "recovery_left": recovery_left(name),
            "password_set": bool(r and r["password_hash"])}


def check_second_factor(name, method, payload, kind, allowed_origins=()):
    """One second factor: totp (``code``), recovery (``code``) or passkey (``credential``). True/False/raises."""
    if method == "totp":
        return totp_verify(name, payload.get("code"))
    if method == "recovery":
        return use_recovery_code(name, payload.get("code"))
    if method == "passkey":
        return passkey_verify(name, kind, payload.get("credential"), allowed_origins)
    raise AuthError("Unknown method.")


# ---------------------------------------------------------------- fresh confirmation

def body_sha(body):
    return hashlib.sha256(body if isinstance(body, bytes) else (body or "").encode("utf-8")).hexdigest()


def confirm_begin(name, purpose, method, path, body):
    cid = secrets.token_urlsafe(18)
    now = _now()
    with store.tx() as c:
        c.execute("DELETE FROM auth_confirm WHERE created_ts < ?", (now - 3600,))
        c.execute("INSERT INTO auth_confirm(id, name, purpose, method, path, body_sha, created_ts) "
                  "VALUES(?,?,?,?,?,?,?)", (cid, key(name), purpose, method.upper(), path, body_sha(body), now))
    return cid


def confirm_get(cid, name):
    r = store.query_one("SELECT * FROM auth_confirm WHERE id=? AND name=?", (cid or "", key(name)))
    if not r or r["used_ts"] or r["token_sha"] or _now() - r["created_ts"] > CONFIRM_TTL:
        return None
    return dict(r)


def confirm_attempt(cid):
    """Count one try at ``finish``; False when the request has used up its tries."""
    with store.tx() as c:
        c.execute("UPDATE auth_confirm SET attempts=attempts+1 WHERE id=?", (cid,))
        r = c.execute("SELECT attempts FROM auth_confirm WHERE id=?", (cid,)).fetchone()
    return bool(r) and r["attempts"] <= CONFIRM_ATTEMPTS


def confirm_issue(cid):
    """The confirmation was made: hand out the single-use token (only its hash is stored)."""
    token = secrets.token_urlsafe(32)
    with store.tx() as c:
        n = c.execute("UPDATE auth_confirm SET token_sha=?, verified_ts=? WHERE id=? AND token_sha IS NULL "
                      "AND used_ts IS NULL", (_sha(token), _now(), cid)).rowcount
    if not n:
        raise AuthError("This confirmation was already used.")
    return token


def confirm_consume(token, name, purpose, method, path, body, now=None):
    """Use a token for exactly this request. Returns (True, None) or (False, reason)."""
    if not token or not isinstance(token, str) or len(token) > 200:
        return False, "missing"
    now = _now() if now is None else now
    with store.tx() as c:
        r = c.execute("SELECT * FROM auth_confirm WHERE token_sha=?", (_sha(token),)).fetchone()
        if not r:
            return False, "unknown"
        if r["used_ts"]:
            return False, "used"
        if now - r["created_ts"] > CONFIRM_TTL:
            return False, "expired"
        if (r["name"], r["purpose"], r["method"], r["path"]) != (key(name), purpose, method.upper(), path):
            return False, "other request"
        if not hmac.compare_digest(r["body_sha"], body_sha(body)):
            return False, "other body"
        n = c.execute("UPDATE auth_confirm SET used_ts=? WHERE id=? AND used_ts IS NULL", (now, r["id"])).rowcount
    if not n:
        return False, "used"
    note(name, "confirm.used", path, {"purpose": purpose, "method": method.upper()})
    return True, None


# ---------------------------------------------------------------- CLI

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) == 2 and argv[0] == "reset-factors":
        reset_factors(argv[1], "host-cli")
        print("second factors of %s removed" % argv[1])
        return 0
    print("usage: python -m firm.auth reset-factors <name>", file=sys.stderr)
    return 2


if __name__ == "__main__":   # pragma: no cover
    sys.exit(main())
