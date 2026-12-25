"""Guided provider sign-in, format check, test call and expiry (docs/providers.md, "Subscription sign-in").

Three parts, all for the provider credentials an admin connects in the Providers dialog:

* ``classify()`` tells what was pasted: a subscription token, an API key (costs extra, billed per use), a refresh
  token or sign-in code (wrong thing), a key of another provider, or nothing usable. ``clean()`` forgives the usual
  copy mistakes (``export NAME=...``, quotes, line breaks inside the token).
* ``Flows`` runs the guided subscription sign-in. It never builds a sign-in link itself: it starts the unmodified
  provider CLI (``claude setup-token``) in a short-lived agent-runner container (``agent-runner/signin.py``), shows
  the link the CLI prints, types the code the person pastes back into the CLI and stores the token the CLI prints.
  A flow belongs to the admin who started it; nobody else can read it, feed it or cancel it.
* ``Probes`` makes one tiny test call. Subscription tokens are tested through the CLI in a container (the token is
  only ever used by the provider's own CLI); API keys with the free model list of the provider's API.
* GitHub Copilot (docs/providers-copilot.md) uses the same two classes: the helper runs ``copilot login
  --device-code`` and shows GitHub's verification page plus the one-time code (state ``show_code``); the person
  confirms on GitHub (the company's single sign-on runs there) and the app notices the end by itself. The test call
  is one tiny ``copilot -p`` prompt that tells apart single sign-on, organization policy, missing seat and network.

Secrets: the token travels from the container to this process one-time-pad encrypted (the key lives only in memory
and in the container environment), is stored in the same secrets table as every other provider credential and never
reaches the browser, a log, an event or the live feed. Metadata (kind, connected at, ends at, last check) is stored
next to it under ``provider:<id>:meta``.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import secret_box
import store

YEAR = 365 * 86400                 # the CLI's long-lived token lasts one year (documented by the provider)
REMIND_DAYS = 14                   # remind this many days before the end
SIGNIN_TTL = 600                   # seconds a sign-in may take
PROBE_TTL = 150

SUB_RE = re.compile(r"^sk-ant-oat01-[A-Za-z0-9_\-]{20,}$")
API_RE = re.compile(r"^sk-ant-api\d\d-[A-Za-z0-9_\-]{20,}$")
_TOKEN_IN_TEXT = re.compile(r"sk-ant-oat01-[A-Za-z0-9_\-]{20,}")
_EXPORT = re.compile(r"^\s*(?:export\s+|set\s+|\$env:)?[A-Z_][A-Z0-9_]*\s*=\s*", re.I)
_SID = re.compile(r"^[0-9a-f]{24}$")
# GitHub Copilot (docs/providers-copilot.md): OAuth tokens of the Copilot CLI's own sign-in (gho_), user-to-server tokens
# (ghu_) and fine-grained personal access tokens (github_pat_) work with the CLI; classic tokens (ghp_) do not.
GH_OAUTH_RE = re.compile(r"^gh[ou]_[A-Za-z0-9]{30,255}$")
GH_PAT_RE = re.compile(r"^github_pat_[A-Za-z0-9_]{40,255}$")
SIGNIN_PROVIDERS = ("claude", "copilot")

# reasons a sign-in or a test can end with (the UI has a plain sentence for each)
SIGNIN_REASONS = ("invalid_code", "no_subscription", "network", "timeout", "no_link", "unavailable", "unknown",
                  "code_expired", "denied", "no_token")
# sso / policy / no_seat: GitHub Copilot only - single sign-on not authorized for the token, the organization's policy
# blocks the CLI (or the model), no Copilot seat on the account
PROBE_RESULTS = ("ok", "invalid", "expired", "no_access", "limited", "no_credit", "unreachable", "unknown",
                 "not_checked", "sso", "policy", "no_seat")


class SigninError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


# ---------------------------------------------------------------- format check
def clean(value) -> str:
    """Forgive copy mistakes: ``export NAME=``, quotes, spaces and line breaks inside the pasted value."""
    v = str(value or "").strip()
    v = _EXPORT.sub("", v, count=1)
    v = v.strip().strip("'\"`").strip()
    return "".join(v.split())


def classify(provider_id: str, value) -> dict:
    """What was pasted. ``use`` is the credential slot it fits (``oauth``, ``api_key``) or None."""
    v = clean(value)
    out = {"kind": "unknown", "use": None, "length": len(v)}
    if provider_id == "copilot" and re.match(r"^[A-Z0-9]{4}-[A-Z0-9]{4}$", v):
        out["kind"] = "signin_code"         # the one-time code belongs on GitHub's page, not here
        return out
    if len(v) < 20:
        out["kind"] = "empty" if not v else "too_short"
        return out
    if provider_id == "claude":
        if SUB_RE.match(v):
            out.update(kind="subscription", use="oauth")
        elif API_RE.match(v):
            out.update(kind="api_key", use="api_key")
        elif v.startswith("sk-ant-ort"):
            out["kind"] = "refresh_token"
        elif v.startswith("sk-ant-admin"):
            out["kind"] = "admin_key"
        elif v.startswith("sk-ant-sid"):
            out["kind"] = "session_cookie"
        elif v.startswith("sk-ant-"):
            out["kind"] = "unknown"
        elif v.startswith("sk-"):
            out["kind"] = "other_provider"
        elif v.startswith("AIza"):
            out["kind"] = "other_provider"
        elif "#" in v and re.match(r"^[A-Za-z0-9_\-]+#[A-Za-z0-9_\-]+$", v):
            out["kind"] = "signin_code"
        return out
    if provider_id == "copilot":
        if GH_OAUTH_RE.match(v):
            out.update(kind="subscription", use="oauth", token_type="oauth")
        elif GH_PAT_RE.match(v):
            out.update(kind="subscription", use="oauth", token_type="fine_grained")
        elif v.startswith("ghp_"):
            out["kind"] = "classic_token"       # the CLI rejects classic personal access tokens
        elif re.match(r"^gh[sr]_", v):
            out["kind"] = "unknown"             # app installation / refresh tokens are not for people
        elif v.startswith("sk-") or v.startswith("AIza"):
            out["kind"] = "other_provider"
        return out
    if provider_id == "codex":
        if v.startswith("sk-ant-") or v.startswith("AIza"):
            out["kind"] = "other_provider"
        elif v.startswith("sk-"):
            out.update(kind="api_key", use="api_key")
        return out
    if provider_id == "gemini":
        if v.startswith("AIza"):
            out.update(kind="api_key", use="api_key")
        elif v.startswith("sk-"):
            out["kind"] = "other_provider"
        return out
    out.update(kind="api_key", use="api_key")
    return out


# ---------------------------------------------------------------- stored credential + metadata
def _meta_key(pid):
    return "provider:%s:meta" % pid


def meta(pid) -> dict:
    raw = store.get_secret(_meta_key(pid))
    if not raw:
        return {}
    try:
        d = json.loads(raw) if isinstance(raw, str) else dict(raw)
        return d if isinstance(d, dict) else {}
    except (ValueError, TypeError):
        return {}


def _set_meta(pid, d):
    store.set_secret(_meta_key(pid), json.dumps(d, sort_keys=True))


def save(pid, value, *, by, source, now=None) -> dict:
    """Store a credential in the slot its format says, replacing the other slot (exactly one credential per
    provider: the CLI prefers an API key over a subscription token, so a forgotten key would be billed)."""
    now = int(now if now is not None else time.time())
    v = clean(value)
    c = classify(pid, v)
    if not c["use"]:
        raise SigninError("format:%s" % c["kind"])
    if c["use"] == "oauth":
        store.set_secret("provider:%s:oauth" % pid, v)
        store.delete_secret("provider:%s:key" % pid)
    else:
        store.set_secret("provider:%s:key" % pid, v)
        store.delete_secret("provider:%s:oauth" % pid)
    m = {"kind": c["kind"], "source": source, "by": by, "connected_at": now}
    if c.get("token_type"):
        m["token_type"] = c["token_type"]
    if c["kind"] == "subscription" and pid != "copilot":   # a Copilot sign-in token has no fixed end the app knows
        # A token from the guided sign-in was made just now; a pasted one at some earlier day (at the latest now).
        m["expires_at"] = now + YEAR
        m["expires_known"] = source == "signin"
    m["check"] = {"result": "not_checked", "at": None}
    _set_meta(pid, m)
    return m


# A replacement is stored only after one of these answers (the second one: the key works, the plan is just used up).
REPLACE_OK = ("ok", "limited")


def replace(pid, value, *, by, probes, now=None):
    """Swap the stored credential for a new one, but only after a test call with the NEW value worked. Until then the
    old credential stays untouched. Returns ``(ok, result, view_or_None)``; ``result`` is a PROBE_RESULTS word."""
    v = clean(value)
    c = classify(pid, v)
    if not c["use"]:
        raise SigninError("format:%s" % c["kind"])
    result, detail = probes.test_value(pid, c["use"], v)
    if result not in PROBE_RESULTS:
        result = "unknown"
    if result not in REPLACE_OK:
        return False, result, view(pid, now)
    save(pid, v, by=by, source="replace", now=now)
    _set_check(pid, result, detail, now)
    return True, result, view(pid, now)


def forget(pid):
    for k in ("key", "oauth", "meta"):
        store.delete_secret("provider:%s:%s" % (pid, k))


def stored(pid):
    """(slot, value) of the stored credential, or (None, None)."""
    v = store.get_secret("provider:%s:oauth" % pid)
    if v:
        return "oauth", v
    v = store.get_secret("provider:%s:key" % pid)
    if v:
        return "api_key", v
    return None, None


def view(pid, now=None) -> dict | None:
    """What the UI may know about the stored credential (never the value)."""
    now = int(now if now is not None else time.time())
    slot, value = stored(pid)
    if not slot:
        return None
    m = meta(pid)
    kind = m.get("kind") or classify(pid, value)["kind"]
    if kind not in ("subscription", "api_key"):
        kind = "subscription" if slot == "oauth" else "api_key"
    out = {"kind": kind, "source": m.get("source") or "unknown", "connected_at": m.get("connected_at"),
           "expires_at": None, "expires_known": False, "days_left": None, "renew_soon": False, "expired": False,
           "check": m.get("check") or {"result": "not_checked", "at": None}}
    if m.get("token_type"):
        out["token_type"] = m["token_type"]
    if kind == "subscription" and m.get("expires_at"):
        left = int(m["expires_at"]) - now
        out.update(expires_at=int(m["expires_at"]), expires_known=bool(m.get("expires_known")),
                   days_left=max(0, -(-left // 86400)), expired=left <= 0,
                   renew_soon=left <= REMIND_DAYS * 86400)
    if out["check"].get("result") == "expired":
        out["expired"] = True
        out["renew_soon"] = True
    return out


def _set_check(pid, result, detail="", now=None):
    m = meta(pid)
    if not m and not stored(pid)[0]:
        return
    m["check"] = {"result": result, "at": int(now if now is not None else time.time()), "detail": detail[:200]}
    _set_meta(pid, m)


# ---------------------------------------------------------------- launchers (where the helper runs)
class _LocalHandle:
    def __init__(self, proc):
        self.proc = proc

    def stop(self):
        """SIGTERM first (the helper then removes its throw-away folders), SIGKILL if it does not end in 3 s."""
        try:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=5)
        except Exception:
            pass


class LocalLauncher:
    """Runs agent-runner/signin.py as a child process (development and tests; ``AIWERKSTATT_SIGNIN_LOCAL=1``)."""

    def __init__(self, script=None, cli=None, copilot_cli=None):
        here = os.path.dirname(os.path.abspath(__file__))
        self.script = script or os.path.join(os.path.dirname(here), "agent-runner", "signin.py")
        self.cli = cli or os.environ.get("AIWERKSTATT_SIGNIN_CLI", "claude")
        self.copilot_cli = copilot_cli or os.environ.get("AIWERKSTATT_SIGNIN_COPILOT_CLI", "copilot")

    def launch(self, mode, folder, env):
        e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "WK_SIGNIN_DIR": folder, "WK_SIGNIN_MODE": mode,
             "CLAUDE_BIN": self.cli, "COPILOT_BIN": self.copilot_cli, **env}
        proc = subprocess.Popen([sys.executable, "-I", self.script], env=e, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return _LocalHandle(proc)


class _DockerHandle:
    def __init__(self, container):
        self.container = container

    def stop(self):
        try:
            self.container.remove(force=True)
        except Exception:
            pass


class DockerLauncher:
    """Starts the helper in a fresh, unprivileged agent-runner container (same image and limits as agent runs)."""

    def __init__(self, client, image, volume, bind="/events", uid="10001"):
        self.client, self.image, self.volume, self.bind, self.uid = client, image, volume, bind, uid

    def launch(self, mode, folder, env):
        name = "aiwerkstatt-signin-%s-%d" % (mode, int(time.time() * 1000) % 10 ** 10)
        container = self.client.containers.run(
            self.image, detach=True, name=name, entrypoint=["python3", "/runner/signin.py"],
            environment={"WK_SIGNIN_DIR": folder, "WK_SIGNIN_MODE": mode, **env},
            volumes={self.volume: {"bind": self.bind, "mode": "rw"}},
            user="%s:%s" % (self.uid, self.uid), cap_drop=["ALL"], security_opt=["no-new-privileges"],
            pids_limit=128, mem_limit="768m", network_mode="bridge",
            labels={"aiwerkstatt.role": "signin"})
        return _DockerHandle(container)


# ---------------------------------------------------------------- small file helpers
def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_private(path, data):
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(data)
    os.replace(path + ".tmp", path)


def _decrypt(cipher_hex, key):
    raw = bytes.fromhex(cipher_hex.strip())
    if len(raw) > len(key):
        raise ValueError("cipher longer than key")
    return bytes(a ^ b for a, b in zip(raw, key)).decode()


# ---------------------------------------------------------------- guided sign-in
ACTIVE_STATES = ("starting", "open_link", "show_code", "checking")
# What the Copilot CLI prints for its device code flow: GitHub's verification page (github.com or a data-residency
# host <name>.ghe.com) and a one-time code like ABCD-1234. Nothing else is ever shown as a link.
DEVICE_URL_RE = re.compile(r"^https://(?:github\.com|[A-Za-z0-9-]{1,63}\.ghe\.com)/login/device(?:[/?][^\s\"'<>]*)?$")
DEVICE_CODE_RE = re.compile(r"^[A-Z0-9]{4}-[A-Z0-9]{4}$")


class Flows:
    """At most one sign-in at a time per installation; each belongs to the admin who started it."""

    def __init__(self, launcher_fn, base_dir, on_token, ttl=SIGNIN_TTL, poll=0.4, env_fn=None):
        self._launcher_fn = launcher_fn
        self.base_dir = base_dir
        self._on_token = on_token
        self._env_fn = env_fn          # fn(provider) -> extra helper environment (Copilot: company host, proxy, CA)
        self.ttl = ttl
        self.poll = poll
        self._lock = threading.Lock()
        self._flows = {}

    def available(self):
        return self._launcher_fn() is not None

    def reset_leftovers(self):
        """At start-up: folders of an earlier process are useless (their one-time keys died with it)."""
        shutil.rmtree(self.base_dir, ignore_errors=True)

    def _public(self, f):
        out = {"id": f["id"], "provider": f["provider"], "state": f["state"], "started": f["started"],
               "reason": f.get("reason"), "detail": f.get("detail") or ""}
        if f["state"] in ("open_link", "show_code", "checking") and f.get("url"):
            out["url"] = f["url"]
        if f["state"] in ("show_code", "checking") and f.get("user_code"):
            out["user_code"] = f["user_code"]       # GitHub's one-time device code (shown to the person anyway)
        return out

    def _active(self):
        return [f for f in self._flows.values() if f["state"] in ACTIVE_STATES]

    def start(self, user, provider="claude"):
        if provider not in SIGNIN_PROVIDERS:
            raise SigninError("unsupported", 404)
        launcher = self._launcher_fn()
        if launcher is None:
            raise SigninError("unavailable", 409)
        with self._lock:
            for f in self._active():
                if f["user"] != user and time.time() - f["started"] < self.ttl:
                    raise SigninError("busy", 409)
            mine = [f for f in self._active() if f["user"] == user]
        for f in mine:
            self.cancel(f["id"], user)
        sid = secrets.token_hex(12)
        folder = os.path.join(self.base_dir, sid)
        os.makedirs(folder, mode=0o700, exist_ok=False)
        os.chmod(folder, 0o700)
        key = secrets.token_bytes(320)
        f = {"id": sid, "user": user, "provider": provider, "state": "starting", "started": int(time.time()),
             "folder": folder, "key": key, "handle": None}
        with self._lock:
            self._flows[sid] = f
        env = {"WK_SIGNIN_KEY": key.hex(), "WK_SIGNIN_TIMEOUT": str(self.ttl)}
        if self._env_fn is not None:
            try:
                env.update(self._env_fn(provider) or {})
            except Exception:
                pass
        try:
            f["handle"] = launcher.launch("copilot_signin" if provider == "copilot" else "signin", folder, env)
        except Exception:
            self._finish(f, "failed", reason="unavailable")
            raise SigninError("unavailable", 409)
        threading.Thread(target=self._watch, args=(f,), daemon=True, name="signin-%s" % sid).start()
        return self._public(f)

    def _get(self, sid, user):
        if not _SID.match(str(sid or "")):
            raise SigninError("not_found", 404)
        with self._lock:
            f = self._flows.get(sid)
        if not f or f["user"] != user:            # another admin's flow is invisible, not forbidden
            raise SigninError("not_found", 404)
        return f

    def get(self, sid, user):
        return self._public(self._get(sid, user))

    def submit_code(self, sid, user, code):
        f = self._get(sid, user)
        c = clean(code)
        if f["provider"] == "copilot":
            raise SigninError("not_waiting", 409)   # the code is confirmed on GitHub's page, nothing is typed here
        if f["state"] != "open_link":
            raise SigninError("not_waiting", 409)
        if not c or len(c) > 1024 or not re.match(r"^[\x21-\x7e]+$", c):
            raise SigninError("code_format")
        if _TOKEN_IN_TEXT.fullmatch(c):           # the finished token was pasted here: take it directly
            self._store(f, c, source="paste")
            return self._public(f)
        if API_RE.match(c):
            raise SigninError("code_is_api_key")
        _write_private(os.path.join(f["folder"], "code"), c)
        return self._public(f)

    def cancel(self, sid, user):
        f = self._get(sid, user)
        if f["state"] in ACTIVE_STATES:
            try:
                _write_private(os.path.join(f["folder"], "cancel"), "1")
            except OSError:
                pass
            self._finish(f, "cancelled")
        return self._public(f)

    def _store(self, f, token, source="signin"):
        try:
            self._on_token(f["user"], f["provider"], token, source)
        except secret_box.SecretKeyError as e:   # the key file is missing or different: say so (never the token)
            self._finish(f, "failed", reason="unknown", detail=str(e))
            return
        except Exception:
            self._finish(f, "failed", reason="unknown")
            return
        self._finish(f, "connected")

    def _finish(self, f, state, reason=None, detail=""):
        """End a flow once: stop the helper and remove its folder first, then publish the final state."""
        with self._lock:
            if f.get("closing"):
                return
            f["closing"] = True
            f["key"] = None
        h = f.get("handle")
        if h is not None:
            h.stop()
        shutil.rmtree(f["folder"], ignore_errors=True)
        with self._lock:
            f.update(state=state, reason=reason, detail=detail, url=None, user_code=None)

    def _watch(self, f):
        deadline = f["started"] + self.ttl + 30
        status_path = os.path.join(f["folder"], "status.json")
        result_path = os.path.join(f["folder"], "result")
        while f["state"] in ACTIVE_STATES:
            if time.time() > deadline:
                self._finish(f, "failed", reason="timeout")
                return
            st = _read_json(status_path)
            state = st.get("state")
            if state == "open_link" and f["state"] == "starting" and st.get("url"):
                with self._lock:
                    f["url"] = str(st["url"])[:2000]
                    f["state"] = "open_link"
            elif state == "show_code" and f["state"] == "starting" and st.get("url") and st.get("user_code"):
                url, code = str(st["url"]), str(st["user_code"])
                if not DEVICE_URL_RE.match(url) or not DEVICE_CODE_RE.match(code):
                    self._finish(f, "failed", reason="no_link")
                    return
                with self._lock:
                    f.update(url=url, user_code=code, state="show_code")
            elif state == "checking" and f["state"] in ("open_link", "show_code"):
                with self._lock:
                    f["state"] = "checking"
            elif state == "done" and os.path.exists(result_path):
                key = f.get("key")
                try:
                    with open(result_path, "r", encoding="utf-8") as fh:
                        token = _decrypt(fh.read(), key)
                except (OSError, ValueError, TypeError):
                    token = ""
                try:
                    os.remove(result_path)
                except OSError:
                    pass
                ok = (GH_OAUTH_RE.match(token) or GH_PAT_RE.match(token)) if f["provider"] == "copilot" \
                    else SUB_RE.match(token)
                if not ok:
                    self._finish(f, "failed", reason="unknown")
                else:
                    self._store(f, token)
                return
            elif state == "failed":
                reason = st.get("reason") if st.get("reason") in SIGNIN_REASONS else "unknown"
                self._finish(f, "failed", reason=reason, detail=str(st.get("detail") or "")[:200])
                return
            elif state == "cancelled":
                self._finish(f, "cancelled")
                return
            time.sleep(self.poll)


# ---------------------------------------------------------------- test call
API_MODELS_URL = "https://api.anthropic.com/v1/models"


def check_api_key(key, timeout=15):
    """Free check of an API key: the provider's model list (no tokens are used)."""
    req = urllib.request.Request(API_MODELS_URL, headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    try:
        urllib.request.urlopen(req, timeout=timeout).read(1)
        return "ok"
    except urllib.error.HTTPError as e:
        return {401: "invalid", 403: "no_access", 429: "limited"}.get(e.code, "unknown")
    except (urllib.error.URLError, OSError):
        return "unreachable"


class Probes:
    def __init__(self, launcher_fn, base_dir, api_check=check_api_key, ttl=PROBE_TTL, poll=0.5, env_fn=None,
                 on_result=None):
        self._launcher_fn = launcher_fn
        self.base_dir = base_dir
        self._api_check = api_check
        self._env_fn = env_fn          # fn(provider) -> extra helper environment (Copilot: company host, proxy, CA)
        self._on_result = on_result    # fn(provider, status dict) - Copilot: the quota reading of the test prompt
        self.ttl = ttl
        self.poll = poll
        self._lock = threading.Lock()
        self._running = set()

    def start(self, pid):
        """Start a test of the stored credential in the background; the result lands in the metadata."""
        slot, value = stored(pid)
        if not slot:
            raise SigninError("not_connected", 404)
        if pid not in SIGNIN_PROVIDERS:
            _set_check(pid, "not_checked")
            return "not_checked"
        with self._lock:
            if pid in self._running:
                return "running"
            self._running.add(pid)
        _set_check(pid, "running")
        threading.Thread(target=self._run, args=(pid, slot, value), daemon=True, name="probe-%s" % pid).start()
        return "running"

    def test_value(self, pid, slot, value):
        """Test a credential that is NOT stored (the replace dialog) and wait for the answer: (result, detail).
        Nothing is written; ``not_checked`` when this provider or installation cannot test."""
        if pid not in SIGNIN_PROVIDERS:
            return "not_checked", ""
        try:
            return self._test(pid, slot, value)
        except Exception:
            return "unknown", ""

    def _test(self, pid, slot, value):
        if slot == "api_key" and pid == "claude":
            return self._api_check(value), ""
        return self._via_cli(value, pid)

    def _run(self, pid, slot, value):
        try:
            result, detail = self._test(pid, slot, value)
            if stored(pid)[1] == value:              # still the same credential (not replaced meanwhile)
                _set_check(pid, result if result in PROBE_RESULTS else "unknown", detail)
        except Exception:
            if stored(pid)[1] == value:
                _set_check(pid, "unknown")
        finally:
            with self._lock:
                self._running.discard(pid)

    def _via_cli(self, token, pid="claude"):
        launcher = self._launcher_fn()
        if launcher is None:
            return "not_checked", ""
        folder = os.path.join(self.base_dir, "probe-" + secrets.token_hex(8))
        os.makedirs(folder, mode=0o700, exist_ok=True)
        handle = None
        if pid == "copilot":
            mode, env = "copilot_probe", {"COPILOT_GITHUB_TOKEN": token}
            if self._env_fn is not None:
                try:
                    env.update(self._env_fn(pid) or {})
                except Exception:
                    pass
        else:
            mode, env = "probe", {"CLAUDE_CODE_OAUTH_TOKEN": token}
        env["WK_SIGNIN_TIMEOUT"] = str(self.ttl - 30)
        try:
            handle = launcher.launch(mode, folder, env)
            deadline = time.time() + self.ttl
            while time.time() < deadline:
                st = _read_json(os.path.join(folder, "status.json"))
                if st.get("state") == "done":
                    if self._on_result is not None:
                        try:
                            self._on_result(pid, st)
                        except Exception:
                            pass
                    return str(st.get("result") or "unknown"), str(st.get("detail") or "")
                time.sleep(self.poll)
            return "unreachable", "timeout"
        finally:
            if handle is not None:
                handle.stop()
            shutil.rmtree(folder, ignore_errors=True)
