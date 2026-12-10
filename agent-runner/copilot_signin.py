"""GitHub Copilot sign-in and test call - runs inside a short-lived agent-runner container (docs/providers-copilot.md).

Called by ``signin.py`` for the modes ``copilot_signin`` and ``copilot_probe``. Like the Claude sign-in, the web app never
builds a sign-in link and never talks to GitHub's sign-in service itself; everything comes from the unmodified CLI:

``copilot_signin``
  1. runs ``copilot login --device-code`` (documented: OAuth device code flow, the default for headless machines) with a
     throw-away ``COPILOT_HOME`` and ``storeTokenPlaintext`` (documented setting; a container has no keychain),
  2. reads the two things the CLI prints - the verification page (``https://github.com/login/device`` or the company's
     ``https://<name>.ghe.com/login/device``) and the one-time user code - and hands them to the browser UI
     (status.json, state ``show_code``). The person opens the page and confirms; the company's single sign-on runs
     there, on GitHub, as usual,
  3. when the CLI ends successfully, takes the OAuth token the CLI stored in its own throw-away config folder and writes
     it one-time-pad encrypted to ``<dir>/result``; the folder is deleted. Runs then hand the token back to the same
     CLI through its documented variable ``COPILOT_GITHUB_TOKEN`` (the CLI documents OAuth tokens of its own app as
     supported there).

``copilot_probe``
  one tiny ``copilot -p`` call (no tools allowed) with the stored token from ``COPILOT_GITHUB_TOKEN``. The verdict tells
  apart: works, token invalid/expired, single sign-on not authorized, no Copilot seat, organization policy blocks the
  CLI or the model, allowance used up, network/proxy/certificate problem. The CLI's own quota reading (if it sends
  one) rides along, so the app can show "left this month" right after signing in.

Nothing secret is printed: container logs only see state names; the user code is not secret (it is shown to the
person anyway) but is never logged either.
"""
from __future__ import annotations

import json
import os
import re
import select
import shutil
import signal
import subprocess
import tempfile
import time

from providers import copilot as cp   # the adapter's parsing helpers (quota reading, error classes, masking)

URL_RE = re.compile(r"https://(?:github\.com|[A-Za-z0-9-]+\.ghe\.com)/login/device\b[^\s\"'<>]*")
CODE_RE = re.compile(r"\b([A-Z0-9]{4}-[A-Z0-9]{4})\b")
# Tokens the CLI may store after `copilot login`: OAuth app tokens (gho_), user-to-server tokens (ghu_), fine-grained
# personal access tokens (github_pat_). Classic PATs (ghp_) are not supported by the CLI and never taken.
TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])(gh[ou]_[A-Za-z0-9]{30,255}|github_pat_[A-Za-z0-9_]{40,255})(?![A-Za-z0-9_])")
HOST_RE = re.compile(r"^https://[A-Za-z0-9-]+\.ghe\.com$")
MAX_BUF = 64 * 1024
NET_WORDS = ("certificate", "unable to get local issuer", "self signed", "self-signed", "enotfound", "econnrefused",
             "econnreset", "etimedout", "getaddrinfo", "error sending request", "proxy", "network", "timed out",
             "dns", "tls")


def network_env(env: dict | None = None) -> dict:
    """Proxy and company certificate for the CLI (docs/providers-copilot.md "Behind a company proxy"). ``WK_EXTRA_CA_PEM``
    (the PEM text the web app passes on) becomes a private file and ``NODE_EXTRA_CA_CERTS`` (documented by the CLI)."""
    src = os.environ if env is None else env
    out = {}
    for k in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy"):
        if src.get(k):
            out[k] = src[k]
    pem = src.get("WK_EXTRA_CA_PEM") or ""
    if "-----BEGIN CERTIFICATE-----" in pem:
        path = os.path.join(tempfile.gettempdir(), "aiw-extra-ca.pem")
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(pem)
            out["NODE_EXTRA_CA_CERTS"] = path
        except OSError:
            pass
    elif src.get("NODE_EXTRA_CA_CERTS"):
        out["NODE_EXTRA_CA_CERTS"] = src["NODE_EXTRA_CA_CERTS"]
    return out


def _env(home: str) -> dict:
    env = {"HOME": home, "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "LANG": "C.UTF-8",
           "NO_COLOR": "1", "BROWSER": "/bin/false", "COPILOT_HOME": os.path.join(home, ".copilot"),
           "COPILOT_AUTO_UPDATE": "false", "TERM": "dumb"}
    if os.environ.get("COPILOT_CACHE_HOME"):
        env["COPILOT_CACHE_HOME"] = os.environ["COPILOT_CACHE_HOME"]
    host = os.environ.get("WK_COPILOT_HOST", "")
    if HOST_RE.match(host):
        env["COPILOT_GH_HOST"] = host
    env.update(network_env())
    return env


def find_link(text: str):
    """(verification url, user code) from what the CLI printed, or (None, None)."""
    u = URL_RE.search(text or "")
    if not u:
        return None, None
    c = CODE_RE.search(text[u.end():]) or CODE_RE.search(text)
    return u.group(0).rstrip(".,;)"), (c.group(1) if c else None)


def find_token(folder: str):
    """The token the CLI stored in its own throw-away config folder (``storeTokenPlaintext``), or None."""
    for root, _dirs, files in os.walk(folder):
        for n in sorted(files, key=lambda x: (x != "config.json", x)):
            p = os.path.join(root, n)
            try:
                if os.path.getsize(p) > 2 * 1024 * 1024:
                    continue
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    m = TOKEN_RE.search(f.read())
            except OSError:
                continue
            if m:
                return m.group(1)
    return None


def signin_failure(text: str) -> str:
    """Plain reason for a failed `copilot login`, from what the CLI printed (lower case, no secrets kept)."""
    t = (text or "").lower()
    if "expired" in t:
        return "code_expired"
    if "access_denied" in t or "denied" in t or "cancel" in t:
        return "denied"
    if any(w in t for w in NET_WORDS):
        return "network"
    if "copilot" in t and any(w in t for w in ("no access", "not have access", "subscription", "seat", "license")):
        return "no_subscription"
    return "unknown"


def _stop_cleanly():
    """SIGTERM (the app stops the helper when the flow ends) ends this process through ``finally``, so the throw-away
    home folder - which may hold the CLI's token for a moment - is always removed, also outside a container."""
    def _term(signum, _frame):
        raise SystemExit(128 + signum)
    try:
        signal.signal(signal.SIGTERM, _term)
    except ValueError:      # not the main thread (tests calling in-process): nothing to install
        pass


def _remove_home(home):
    """Remove the throw-away home for good. The app stops the helper with SIGTERM as soon as it sees the final status,
    which can land while this very removal runs; the SystemExit handler would then cut it off half way and leave the
    folder (and maybe a token) behind. So SIGTERM is ignored for the removal - it is quick, and the app kills after 3 s."""
    try:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    except ValueError:      # not the main thread (tests calling in-process)
        pass
    shutil.rmtree(home, ignore_errors=True)


def run_signin(folder, cli: str, key_hex: str, timeout: float, encrypt, mask) -> int:
    _stop_cleanly()
    home = tempfile.mkdtemp(prefix="aiw-copilot-signin-")
    chome = os.path.join(home, ".copilot")
    os.makedirs(chome, mode=0o700, exist_ok=True)
    with open(os.path.join(chome, "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"storeTokenPlaintext": True, "autoUpdate": False}, f)
    argv = [cli, "login", "--device-code"]
    host = os.environ.get("WK_COPILOT_HOST", "")
    if HOST_RE.match(host):
        argv += ["--host", host]
    folder.status(state="starting")
    try:
        proc = subprocess.Popen(argv, env=_env(home), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
    except OSError:
        folder.status(state="failed", reason="unavailable", detail="copilot CLI missing")
        shutil.rmtree(home, ignore_errors=True)
        return 1
    buf = b""
    shown = False
    deadline = time.time() + timeout
    try:
        while True:
            if folder.has("cancel"):
                folder.take("cancel")
                proc.kill()
                folder.status(state="cancelled")
                return 0
            if time.time() > deadline:
                proc.kill()
                folder.status(state="failed", reason="timeout")
                return 1
            r, _, _ = select.select([proc.stdout], [], [], 0.3)
            if r:
                chunk = os.read(proc.stdout.fileno(), 4096)
                if chunk:
                    buf = (buf + chunk)[-MAX_BUF:]
                    if not shown:
                        url, code = find_link(buf.decode("utf-8", "replace"))
                        if url and code:
                            folder.status(state="show_code", url=url, user_code=code)
                            shown = True
                    continue
            if proc.poll() is not None:
                break
        rc = proc.wait()
        text = buf.decode("utf-8", "replace")
        if rc != 0:
            folder.status(state="failed", reason=signin_failure(text), detail=mask(cp.mask(_last(text)))[:200])
            return 1
        folder.status(state="checking")
        token = find_token(chome)
        if not token:
            folder.status(state="failed", reason="no_token",
                          detail="signed in, but the CLI kept no token this app can hand back to it")
            return 1
        folder.write_private("result", encrypt(token, key_hex))
        folder.status(state="done")
        return 0
    finally:
        if proc.poll() is None:
            proc.kill()
        _remove_home(home)


def _last(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").replace("\r", "\n").splitlines() if ln.strip()]
    errs = [ln for ln in lines if "error" in ln.lower() or "fail" in ln.lower()]
    return (errs[-1] if errs else (lines[-1] if lines else ""))


PROBE_OF_REASON = {"expired": "expired", "invalid": "invalid", "sso": "sso", "policy": "policy", "no_seat": "no_seat",
                   "quota": "no_credit", "limited": "limited"}


def probe_verdict(stdout: str, stderr: str, rc: int) -> dict:
    """What a test prompt says about the account. Uses the CLI's own JSONL events (documented schema)."""
    reply, err, quota, models = "", None, None, set()
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if not isinstance(o, dict):
            continue
        t, d = o.get("type"), (o.get("data") if isinstance(o.get("data"), dict) else {})
        if t == "assistant.message" and not o.get("agentId") and str(d.get("content") or "").strip():
            reply = str(d["content"])
        elif t == "session.error":
            err = {"errorType": d.get("errorType"), "message": str(d.get("message") or "")}
        elif t == "session.quota_observation":
            q = cp.quota_reading(d.get("observation"))
            if q:
                quota = q
        elif t == "assistant.usage" and d.get("model"):
            models.add(str(d["model"])[:80])
    out = {"detail": "", "plan": quota, "models": sorted(models)}
    reason = cp.classify_error(err)
    low = (((err or {}).get("message") or "") + "\n" + (stderr or "")).lower()
    if reason in PROBE_OF_REASON:
        out["result"] = PROBE_OF_REASON[reason]
    elif reply and rc == 0:
        out["result"] = "ok"
    elif "could not be validated" in low or any(w in low for w in NET_WORDS):
        out["result"] = "unreachable"       # the CLI's wording when a proxy or certificate blocks the token check
    elif any(w in low for w in ("not authenticated", "no authentication", "copilot login", "please log in")):
        out["result"] = "invalid"
    else:
        out["result"] = "unknown"
    out["detail"] = cp.mask((err or {}).get("message") or _last(stderr or ""))[:200]
    return out


def run_probe(folder, cli: str, timeout: float) -> int:
    _stop_cleanly()
    home = tempfile.mkdtemp(prefix="aiw-copilot-probe-")
    folder.status(state="checking")
    env = _env(home)
    if os.environ.get("COPILOT_GITHUB_TOKEN"):
        env["COPILOT_GITHUB_TOKEN"] = os.environ["COPILOT_GITHUB_TOKEN"]
    usage = os.path.join(home, "usage.json")
    model = cp.cli_model(os.environ.get("WK_COPILOT_PROBE_MODEL", "auto"))
    argv = [cli, "-p", "Reply with the single word OK.", "--output-format", "json", "--model", model, "--no-ask-user",
            "--no-auto-update", "--no-color", "--disable-builtin-mcps", "--no-custom-instructions",
            "--max-ai-credits", "30", "--usage-output-file", usage,
            "--secret-env-vars=COPILOT_GITHUB_TOKEN,GH_TOKEN,GITHUB_TOKEN"]
    try:
        p = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                           cwd=home)
        verdict = probe_verdict(p.stdout, p.stderr, p.returncode)
        verdict.update(cp.read_usage(usage))
    except subprocess.TimeoutExpired:
        verdict = {"result": "unreachable", "detail": "timeout"}
    except OSError:
        verdict = {"result": "unknown", "detail": "cli missing"}
    finally:
        _remove_home(home)
    folder.status(state="done", **verdict)
    return 0
