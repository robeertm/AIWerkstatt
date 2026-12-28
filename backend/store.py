"""Users, secrets and app key — thin layer over the shared SQLite db.

Users log in with a name + PIN (hashed). Provider credentials (API keys / OAuth
tokens) live in the `secrets` table inside the private data volume — never in the
repo, never in a container image; they are handed to a run only as that ephemeral
container's environment.
"""
import hashlib
import hmac
import json
import os
import re
import secrets as pysecrets
import time

from werkzeug.security import check_password_hash, generate_password_hash

import config
import db
import secret_box


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------- app secret key (session cookies) ----------
# The key that signs the sign-in cookies is a normal encrypted secret (row SESSION_KEY_ROW, see secret_box.py); the
# plaintext ``meta.secret_key`` of older versions is moved there once and its row removed. When the secret key (file
# or AIWERKSTATT_SECRET_KEY) is missing or different, the stored session key cannot be read: this process then signs
# with a random key of its own (everybody signs in again after a restart, nothing else is lost) and the stored value
# is left untouched, so the old sessions work again as soon as the key file is back.

SESSION_KEY_ROW = "app:session-key"


def get_secret_key():
    row = db.query_one("SELECT value FROM secrets WHERE key=?", (SESSION_KEY_ROW,))
    if row:
        v = secret_box.reveal(_data_dir(), SESSION_KEY_ROW, row["value"], None)
        if v:
            return v
        secret_box.warn_once("The stored session key cannot be read; sign-ins last until this process restarts. "
                             "Restore the secret key to keep them.")
        return pysecrets.token_hex(32)
    legacy = db.query_one("SELECT value FROM meta WHERE key='secret_key'")
    key = legacy["value"] if legacy and legacy["value"] else pysecrets.token_hex(32)
    try:
        set_secret(SESSION_KEY_ROW, key)
    except SecretKeyError as e:   # sealed values exist that this key cannot open: keep the old state, change nothing
        secret_box.warn_once(str(e))
        return key
    if legacy:
        with db._lock:
            c = db.conn()
            c.execute("DELETE FROM meta WHERE key='secret_key'")
            if c.in_transaction:
                c.commit()
            secret_box.scrub(c)
    return key


# ---------- users ----------

def _pin_ok(pin):
    return isinstance(pin, str) and pin.isdigit() and 4 <= len(pin) <= 12


def ensure_seed():
    db.conn()  # create schema
    if not db.query_one("SELECT 1 FROM users LIMIT 1"):
        name = (config.ADMIN or "admin").strip()
        pin = config.ADMIN_PIN or "1234"
        db.execute("INSERT INTO users(name, pin_hash, role, emoji, must_change) VALUES(?,?,?,?,1)",
                   (name, generate_password_hash(pin), "admin", "🛠️"))


def list_users():
    return [dict(r) for r in db.query_all("SELECT name, role, emoji, must_change FROM users ORDER BY name")]


def get_user(name):
    if not name:
        return None
    r = db.query_one("SELECT name, role, emoji, must_change FROM users WHERE name=? COLLATE NOCASE", (name,))
    return dict(r) if r else None


def public_user(u):
    return {"name": u["name"], "role": u["role"], "emoji": u.get("emoji", "🙂"),
            "must_change": bool(u.get("must_change"))}


def verify(name, pin):
    if not name or not pin:
        return None
    r = db.query_one("SELECT * FROM users WHERE name=? COLLATE NOCASE", (name,))
    if r and check_password_hash(r["pin_hash"], str(pin)):
        return dict(r)
    return None


def set_pin(name, pin):
    if not _pin_ok(str(pin)):
        raise ValueError("PIN must be 4–12 digits.")
    if not get_user(name):
        raise ValueError("No such user.")
    db.execute("UPDATE users SET pin_hash=?, must_change=0 WHERE name=? COLLATE NOCASE",
               (generate_password_hash(str(pin)), name))


def add_user(name, pin, role="member", emoji="🙂", allow_guest=False):
    name = (name or "").strip()
    if not name:
        raise ValueError("Name required.")
    if get_user(name):
        raise ValueError("User already exists.")
    if not _pin_ok(str(pin)):
        raise ValueError("PIN must be 4–12 digits.")
    # guest (read only) exists only with the sign-in security of the company part (docs/sign-in-security.md)
    role = role if role == "admin" or (role == "guest" and allow_guest) else "member"
    db.execute("INSERT INTO users(name, pin_hash, role, emoji, must_change) VALUES(?,?,?,?,0)",
               (name, generate_password_hash(str(pin)), role, emoji or "🙂"))
    return {"name": name, "role": role, "emoji": emoji or "🙂"}


def set_role(name, role):
    """Change the role of a user; the last admin stays admin."""
    if role not in ("admin", "member", "guest"):
        raise ValueError("Role must be admin, member or guest.")
    u = get_user(name)
    if not u:
        raise ValueError("No such user.")
    admins = db.query_one("SELECT COUNT(*) c FROM users WHERE role='admin'")["c"]
    if u["role"] == "admin" and role != "admin" and admins <= 1:
        raise ValueError("Cannot demote the last admin.")
    db.execute("UPDATE users SET role=? WHERE name=? COLLATE NOCASE", (role, name))
    return public_user(get_user(name))


def remove_user(name):
    if not get_user(name):
        raise ValueError("No such user.")
    admins = db.query_one("SELECT COUNT(*) c FROM users WHERE role='admin'")["c"]
    u = get_user(name)
    if u["role"] == "admin" and admins <= 1:
        raise ValueError("Cannot remove the last admin.")
    db.execute("DELETE FROM users WHERE name=? COLLATE NOCASE", (name,))
    # second factors and password of the sign-in security (if those tables were ever created): a new user of the
    # same name must never inherit them, also when the company part is switched off right now
    for table in ("user_auth", "user_passkeys", "auth_challenges"):
        if db.query_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)):
            db.execute("DELETE FROM %s WHERE name=?" % table, (name.strip().lower(),))


# ---------- secrets (provider credentials) ----------
# Encrypted at rest (secret_box.py: AES-256-GCM, key in <data>/secret.key or AIWERKSTATT_SECRET_KEY). Rows
# "api_token:<name>" stay as they are: they hold only a SHA-256 digest plus the profile (see secret_box.EXEMPT_PREFIXES)
# and are read by raw SQL further down. Every other read of the table goes through get_secret / secret_rows.

SecretKeyError = secret_box.SecretKeyError


def _data_dir():
    return os.path.dirname(os.path.abspath(db._DB))


def set_secret(key, value):
    """Store a secret (text, or anything JSON-serialisable). Raises SecretKeyError when the key at hand does not fit
    the secrets already stored (missing or different key file): nothing is written then."""
    if value is None or secret_box.exempt(key):
        db.execute("INSERT OR REPLACE INTO secrets(key, value) VALUES(?,?)", (key, value))
        return
    with db._lock:
        c = db.conn()
        try:
            stored = secret_box.seal(secret_box.write_key(c, _data_dir()), key, value)
        finally:
            if c.in_transaction:
                c.commit()      # the first write records the key fingerprint in meta
        db.execute("INSERT OR REPLACE INTO secrets(key, value) VALUES(?,?)", (key, stored))


def get_secret(key, default=None):
    """The plain value, or ``default`` when there is none or it cannot be decrypted (missing/different key)."""
    r = db.query_one("SELECT value FROM secrets WHERE key=?", (key,))
    if not r:
        return default
    return secret_box.reveal(_data_dir(), key, r["value"], default)


def delete_secret(key):
    db.execute("DELETE FROM secrets WHERE key=?", (key,))


def delete_secrets_with_prefix(prefix):
    """Delete every row whose key starts with ``prefix`` (no value is read). Returns the number of rows removed."""
    return db.execute("DELETE FROM secrets WHERE substr(key, 1, ?)=?", (len(prefix), prefix)).rowcount


def secret_rows(prefix):
    """[(key, plain value)] of every row whose key starts with ``prefix``; rows that cannot be decrypted are left
    out (and reported once on stderr)."""
    out = []
    for r in db.query_all("SELECT key, value FROM secrets WHERE substr(key, 1, ?)=? ORDER BY key",
                          (len(prefix), prefix)):
        v = secret_box.reveal(_data_dir(), r["key"], r["value"], None)
        if v is not None:
            out.append((r["key"], v))
    return out


def migrate_secrets():
    """Encrypt plaintext rows left by an older version (web process only, at start). Never raises: a missing or
    different key is reported once on stderr and by secret_status(); nothing is changed then."""
    try:
        with db._lock:
            return secret_box.migrate(db.conn(), _data_dir())
    except secret_box.SecretKeyError as e:
        secret_box.warn_once(str(e))
    except Exception as e:  # noqa: BLE001 - the app starts anyway; values stay readable as they are
        secret_box.warn_once("Encrypting the stored secrets failed (%s); nothing was changed." % type(e).__name__)
    return 0


_status_cache = [0.0, None]


def secret_status(max_age=0):
    """{"ok", "reason", counts ...} for health views; never a value or key material. ``max_age`` (s) reuses a recent
    answer (the health route is polled often)."""
    if max_age and _status_cache[1] is not None and time.monotonic() - _status_cache[0] < max_age:
        return dict(_status_cache[1])
    with db._lock:
        c = db.conn()
        try:
            st = secret_box.status(c, _data_dir())
        finally:
            if c.in_transaction:
                c.commit()
    _status_cache[:] = [time.monotonic(), st]
    return dict(st)


def provider_connected(provider_id):
    return bool(get_secret("provider:%s:key" % provider_id)) or \
        bool(get_secret("provider:%s:oauth" % provider_id))


# ---------- service tokens (optional bearer access for assistants/scripts) ----------
# Only the SHA-256 of a token is stored (secrets table, key "api_token:<name>").
# The value is the bare hex digest for a "restricted" token (the original format, so tokens
# created before profiles existed stay restricted), or JSON {"sha256": ..., "profile": ...}
# for any other profile. Kill switch: a file <DATA>/service-token-disabled/<name> makes the
# token answer 401 immediately, without a restart.

TOKEN_PROFILES = ("restricted", "coordinator", "reporter", "chain", "peer", "app", "chief")
DISABLED_DIR = os.path.join(config.DATA, "service-token-disabled")
_TOKEN_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


def _hash_token(token):
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def _token_name(name):
    name = (name or "").strip().lower()
    if not name:
        raise ValueError("Name required.")
    if not _TOKEN_NAME.match(name):
        raise ValueError("Token names use a-z, 0-9, '.', '_' and '-' (at most 64 characters).")
    return name


_BIND = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def _token_value(digest, profile, project=None, instance=None):
    if profile not in TOKEN_PROFILES:
        raise ValueError("Profile must be one of: %s." % ", ".join(TOKEN_PROFILES))
    if profile == "app":
        # an app token is bound to one project + one instance; without both it is never valid
        if not (_BIND.match(project or "") and _BIND.match(instance or "")):
            raise ValueError("Profile app needs --project and --instance (a-z, 0-9, dash).")
        return json.dumps({"sha256": digest, "profile": profile, "project": project, "instance": instance})
    if project or instance:
        raise ValueError("--project/--instance only belong to profile app.")
    if profile == "restricted":
        return digest
    return json.dumps({"sha256": digest, "profile": profile})


def _token_binding(value):
    """(project, instance) stored with an app token, else (None, None)."""
    try:
        d = json.loads(value) if str(value).startswith("{") else {}
    except ValueError:
        return None, None
    p, i = d.get("project"), d.get("instance")
    return (p, i) if _BIND.match(str(p or "")) and _BIND.match(str(i or "")) else (None, None)


def _parse_token_value(value):
    """(digest, profile) of a stored token. Anything unreadable stays restricted."""
    value = str(value or "")
    if value.startswith("{"):
        try:
            d = json.loads(value)
        except ValueError:
            return "", "restricted"
        if not isinstance(d, dict):
            return "", "restricted"
        profile = d.get("profile")
        return str(d.get("sha256") or ""), (profile if profile in TOKEN_PROFILES else "restricted")
    return value, "restricted"


def api_token_create(name, profile="restricted", project=None, instance=None):
    """Create (or replace) the bearer token of a service. Returns the plain token ONCE."""
    name = _token_name(name)
    token = pysecrets.token_urlsafe(32)
    set_secret("api_token:" + name, _token_value(_hash_token(token), profile, project, instance))
    return token


def api_token_register(name, sha256_hex, profile="restricted", project=None, instance=None):
    """Register (or replace) a token generated elsewhere by its SHA-256 hex digest only.
    The plain token never reaches this process."""
    name = _token_name(name)
    digest = (sha256_hex or "").strip().lower()
    if not _SHA256_HEX.match(digest):
        raise ValueError("Expected a SHA-256 hex digest (64 characters 0-9a-f).")
    set_secret("api_token:" + name, _token_value(digest, profile, project, instance))
    return name


def api_token_delete(name):
    name = (name or "").strip().lower()
    delete_secret("api_token:" + name)


def api_token_disabled(name):
    """True while the kill-switch file <DATA>/service-token-disabled/<name> exists."""
    if not name or "/" in name or name in (".", ".."):
        return False
    return os.path.exists(os.path.join(DISABLED_DIR, name))


def api_token_set_disabled(name, disabled=True):
    name = _token_name(name)
    path = os.path.join(DISABLED_DIR, name)
    if disabled:
        os.makedirs(DISABLED_DIR, exist_ok=True)
        with open(path, "a", encoding="utf-8"):
            pass
    elif os.path.exists(path):
        os.remove(path)


def api_token_list():
    """Names, profiles and kill-switch state of all tokens (never a hash)."""
    out = []
    for r in db.query_all("SELECT key, value FROM secrets WHERE key LIKE 'api_token:%' ORDER BY key"):
        name = r["key"][len("api_token:"):]
        out.append({"name": name, "profile": _parse_token_value(r["value"])[1],
                    "disabled": api_token_disabled(name)})
    return out


def api_token_lookup(token):
    """{"name", "profile", "disabled"} for a bearer token, or None (constant-time
    comparison against every stored digest)."""
    if not token:
        return None
    h = _hash_token(token)
    found = None
    for r in db.query_all("SELECT key, value FROM secrets WHERE key LIKE 'api_token:%'"):
        digest, profile = _parse_token_value(r["value"])
        if digest.isascii() and hmac.compare_digest(digest, h):
            found = {"name": r["key"][len("api_token:"):], "profile": profile}
            found["project"], found["instance"] = _token_binding(r["value"])
    if found:
        found["disabled"] = api_token_disabled(found["name"])
    return found


def api_token_name(token):
    """Service name for a usable bearer token, or None (unknown or switched off)."""
    t = api_token_lookup(token)
    return t["name"] if t and not t["disabled"] else None


# ---------- 🤖 auto mode: model-usage log + latest decision per project ----------

_MODEL_LABEL = {
    "auto": "🤖 Auto", "claude-opus-4-8": "Opus 4.8", "claude-opus-5": "Opus 5",
    "claude-sonnet-5": "Sonnet 5", "claude-haiku-4-5": "Haiku 4.5",
    "claude-haiku-4-5-20251001": "Haiku 4.5",
    "claude-opus-5-6": "Opus 5.6", "claude-sonnet-5-6": "Sonnet 5.6",
    "claude-opus-5-5": "Opus 5.5", "claude-sonnet-5-5": "Sonnet 5.5",
    "claude-haiku-5-5": "Haiku 5.5", "claude-fable-5-1": "Fable 5.1", "claude-fable-5": "Fable 5",
}
_EFFORT_LABEL = {"low": "low", "medium": "medium", "high": "high",
                 "xhigh": "very high", "max": "max", "": "default"}


def log_model_usage(project_id, provider, model, effort, auto=False, reason=""):
    """Record one dispatched task's model/intensity (for the usage overview). Never raises."""
    try:
        db.execute("INSERT INTO model_usage(project_id,provider,model,effort,auto,reason,at)"
                   " VALUES(?,?,?,?,?,?,?)",
                   (project_id, provider, model, effort or "", 1 if auto else 0,
                    (reason or "")[:300], now()))
    except Exception:
        pass


def set_auto_decision(project_id, dec):
    """Upsert the latest auto decision for a project (drives the live 🤖 badge)."""
    try:
        db.execute(
            "INSERT INTO auto_decision(project_id,model,effort,model_label,effort_label,reason,tier,plan,at)"
            " VALUES(?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(project_id) DO UPDATE SET model=excluded.model, effort=excluded.effort,"
            " model_label=excluded.model_label, effort_label=excluded.effort_label,"
            " reason=excluded.reason, tier=excluded.tier, plan=excluded.plan, at=excluded.at",
            (project_id, dec.get("model", ""), dec.get("effort", ""),
             dec.get("model_label", ""), dec.get("effort_label", ""), dec.get("reason", ""),
             dec.get("tier", ""), json.dumps(dec.get("plan") or None), now()))
    except Exception:
        pass


def get_auto_decision(project_id):
    r = db.query_one("SELECT * FROM auto_decision WHERE project_id=?", (project_id,))
    if not r:
        return {}
    d = dict(r)
    try:
        d["plan"] = json.loads(d.get("plan") or "null")
    except (ValueError, TypeError):
        d["plan"] = None
    return d


def model_usage_stats():
    """Aggregate the model-usage log → which model·intensity combo ran most (incl. auto share)."""
    rows = db.query_all(
        "SELECT model, effort, COUNT(*) c, SUM(auto) a FROM model_usage"
        " GROUP BY model, effort ORDER BY c DESC")
    out = []
    total = auto_total = 0
    for r in rows:
        ml = _MODEL_LABEL.get(r["model"], r["model"])
        el = _EFFORT_LABEL.get(r["effort"] or "", r["effort"] or "default")
        c = int(r["c"] or 0)
        a = int(r["a"] or 0)
        total += c
        auto_total += a
        out.append({"model": r["model"], "effort": r["effort"] or "",
                    "label": "%s · %s" % (ml, el), "count": c, "auto": a})
    return {"available": total > 0, "total": total, "auto_total": auto_total,
            "rows": out, "top": out[0] if out else None}
