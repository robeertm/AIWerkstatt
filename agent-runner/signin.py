"""Guided subscription sign-in and credential check — runs inside a short-lived agent-runner container.

The web app never builds a sign-in link and never talks to the provider's sign-in service itself. It starts this helper
in a fresh agent-runner container, and the helper drives the *unmodified* provider CLI (``claude setup-token``) in a
pseudo terminal. Everything the person sees comes from the CLI's own flow:

  1. the CLI prints its sign-in link            -> we hand it to the browser UI (status.json, state "open_link")
  2. the person signs in, the provider shows a code -> the UI writes it to <dir>/code, we type it into the CLI
  3. the CLI prints the long-lived token        -> we write it one-time-pad encrypted to <dir>/result (0600)

Mode ``probe`` runs one tiny ``claude -p`` call with the credential from the environment and writes a plain verdict
(``ok``, ``invalid``, ``expired``, ``no_access``, ``limited``, ``no_credit``, ``unreachable``, ``unknown``).

Files live in a private folder on the internal events volume (``WK_SIGNIN_DIR``). Nothing secret is ever printed:
container logs only see state names. The token on disk is XOR'ed with a random one-time key that exists only in the
web process and in this container's environment, so the file alone reveals nothing.

Environment:
  WK_SIGNIN_DIR      folder for status.json / code / result / cancel (required)
  WK_SIGNIN_MODE     "signin" (default), "probe", or for GitHub Copilot "copilot_signin" / "copilot_probe"
                     (copilot_signin.py, docs/providers-copilot.md)
  WK_SIGNIN_KEY      hex one-time key (signin mode, at least 2x the token length)
  WK_SIGNIN_TIMEOUT  seconds before giving up (default 600 for signin, 120 for probe)
  CLAUDE_BIN         CLI to run (default "claude"; tests point it at a stand-in)
Docs: docs/providers.md (section "Subscription sign-in").
"""
from __future__ import annotations

import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time

TOKEN_RE = re.compile(r"sk-ant-oat01-[A-Za-z0-9_\-]{20,}")
# The CLI prints its own sign-in link; accept any https link to the provider's sign-in pages it prints.
URL_RE = re.compile(r"https://[A-Za-z0-9.\-]*(?:claude\.ai|claude\.com|anthropic\.com)/[^\s\x07\x1b\"'<>]*oauth[^\s\x07\x1b\"'<>]*")
ANSI_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?<>=]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
SECRET_RE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")
MAX_BUF = 256 * 1024


def _now():
    return time.time()


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r", "")


def mask(text: str) -> str:
    """Hide anything that looks like a key or token (for the short diagnostic line)."""
    return SECRET_RE.sub("‹hidden›", text or "")


def encrypt(token: str, key_hex: str) -> str:
    key = bytes.fromhex(key_hex)
    raw = token.encode()
    if len(key) < len(raw):
        raise ValueError("one-time key too short")
    return bytes(a ^ b for a, b in zip(raw, key)).hex()


def squash(text: str) -> str:
    """Lower case without any whitespace: the CLI positions words with cursor moves, so spaces come and go."""
    return "".join(strip_ansi(text or "").lower().split())


# What the CLI shows when the pasted code was refused; it then waits for Enter to start over.
_REFUSED = ("oautherror", "pressentertoretry", "wasn'taccepted", "wasnotaccepted", "invalid_grant")


def refused(text: str) -> bool:
    t = squash(text)
    return any(w in t for w in _REFUSED)


def classify_cli_error(text: str) -> str:
    """Plain reason for a failed sign-in, from what the CLI printed (matched without spaces, no secrets kept)."""
    t = squash(text)
    if "subscription" in t and any(w in t for w in ("required", "notincluded", "doesnot", "upgrade", "noactive")):
        return "no_subscription"
    if any(w in t for w in ("enotfound", "econnrefused", "econnreset", "etimedout", "networkerror", "fetchfailed",
                            "getaddrinfo", "sockethangup")):
        return "network"
    if any(w in t for w in _REFUSED + ("invalidcode", "codeexpired", "expiredcode", "invalidorexpired")):
        return "invalid_code"
    if "error" in t or "failed" in t:
        return "invalid_code"
    return "unknown"


def find_token(raw: str):
    """The token as printed: escapes become spaces (never glue the token to the next word)."""
    return TOKEN_RE.search(ANSI_RE.sub(" ", raw).replace("\r", " "))


def last_line(text: str) -> str:
    lines = [ln.strip(" │╭╮╰╯─") for ln in strip_ansi(text).splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith(("✻", "✶", "✽", "✢", "·", "*"))]
    errors = [ln for ln in lines if "error" in ln.lower()]      # the CLI's error line beats "Press Enter to retry"
    pick = errors[-1] if errors else (lines[-1] if lines else "")
    return mask(pick.lstrip("✘✗ "))[:200]


class Folder:
    def __init__(self, path: str):
        self.path = path

    def p(self, name: str) -> str:
        return os.path.join(self.path, name)

    def status(self, **fields):
        fields.setdefault("at", int(_now()))
        tmp = self.p(".status.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(fields, f)
        os.replace(tmp, self.p("status.json"))
        print("signin: state=%s" % fields.get("state"), flush=True)   # never the link, code or token

    def take(self, name: str) -> str | None:
        """Read and delete a file the web app dropped (code / cancel)."""
        path = self.p(name)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = f.read()
        except OSError:
            return None
        try:
            os.remove(path)
        except OSError:
            pass
        return data

    def has(self, name: str) -> bool:
        return os.path.exists(self.p(name))

    def write_private(self, name: str, data: str):
        path = self.p(name)
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        os.replace(path + ".tmp", path)


def _clean_env(home: str) -> dict:
    env = {"HOME": home, "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "TERM": "xterm-256color",
           "BROWSER": "/bin/false", "LANG": "C.UTF-8", "CLAUDE_CONFIG_DIR": os.path.join(home, ".claude"),
           "DISABLE_AUTOUPDATER": "1"}
    return env


def run_signin(folder: Folder, cli: str, key_hex: str, timeout: float) -> int:
    import fcntl
    import pty
    import struct
    import termios

    home = tempfile.mkdtemp(prefix="aiw-signin-home-")
    folder.status(state="starting")
    pid, fd = pty.fork()
    if pid == 0:                                       # child: the unmodified CLI, nothing else
        try:
            os.execvpe(cli, [cli, "setup-token"], _clean_env(home))
        finally:
            os._exit(127)
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 500, 0, 0))   # wide: no wrapped link/token
    except OSError:
        pass
    buf = ""
    url = ""
    sent = False
    deadline = _now() + timeout
    result = 1
    try:
        while True:
            if _now() > deadline:
                folder.status(state="failed", reason="timeout")
                break
            if folder.take("cancel") is not None:
                folder.status(state="cancelled")
                break
            ready, _, _ = select.select([fd], [], [], 0.25)
            if ready:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    chunk = b""
                if not chunk:                          # the CLI ended
                    clean = strip_ansi(buf)
                    tok = find_token(buf)
                    if tok:
                        folder.write_private("result", encrypt(tok.group(0), key_hex))
                        folder.status(state="done")
                        result = 0
                    else:
                        folder.status(state="failed", reason=classify_cli_error(clean) if sent else "no_link",
                                      detail=last_line(buf))
                    break
                buf = (buf + chunk.decode("utf-8", "replace"))[-MAX_BUF:]
                tok = find_token(buf)
                if tok and sent:
                    time.sleep(0.3)                    # let the CLI finish printing the whole token
                    try:
                        more = os.read(fd, 65536) if select.select([fd], [], [], 0.3)[0] else b""
                    except OSError:
                        more = b""
                    tok = find_token((buf + more.decode("utf-8", "replace"))[-MAX_BUF:]) or tok
                    folder.write_private("result", encrypt(tok.group(0), key_hex))
                    folder.status(state="done")
                    result = 0
                    break
                if sent and refused(buf):              # the CLI refused the code and waits for Enter: stop here
                    folder.status(state="failed", reason=classify_cli_error(buf), detail=last_line(buf))
                    break
                if not url:
                    m = URL_RE.search(ANSI_RE.sub(" ", buf).replace("\r", " "))
                    if m:
                        url = m.group(0)
                        folder.status(state="open_link", url=url)
            if url and not sent:
                code = folder.take("code")
                if code is not None:
                    code = "".join(code.split())
                    # bracketed paste: typed keys would trigger the CLI's shortcuts ("c" copies the link)
                    os.write(fd, b"\x1b[200~" + code.encode() + b"\x1b[201~")
                    time.sleep(0.3)
                    os.write(fd, b"\r")
                    sent = True
                    buf = ""                           # judge errors only on what follows the code
                    folder.status(state="checking", url=url)
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            os.waitpid(pid, 0)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass
        shutil.rmtree(home, ignore_errors=True)
    return result


def probe_verdict(out: str, rc: int) -> dict:
    """Map the CLI's JSON result to a plain verdict. Only the reason and a masked short line leave this function."""
    data = None
    for line in reversed((out or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
                break
            except ValueError:
                continue
    if not isinstance(data, dict):
        low = (out or "").lower()
        if any(w in low for w in ("enotfound", "econnrefused", "network", "fetch failed", "timed out")):
            return {"result": "unreachable", "detail": last_line(out)}
        return {"result": "unknown", "detail": last_line(out)}
    if not data.get("is_error"):
        return {"result": "ok", "detail": ""}
    status = data.get("api_error_status")
    kind = str(data.get("api_error_type") or "")
    text = str(data.get("result") or "")
    low = text.lower()
    if "credit balance" in low:
        reason = "no_credit"
    elif status == 429 or kind == "rate_limit_error" or "limit" in low and ("usage" in low or "reached" in low):
        reason = "limited"
    elif status == 401 or kind == "authentication_error":
        reason = "expired" if "expired" in low else "invalid"
    elif status == 403 or kind == "permission_error":
        reason = "no_access"
    elif status is None and any(w in low for w in ("connection", "network", "timed out", "enotfound")):
        reason = "unreachable"
    else:
        reason = "unknown"
    return {"result": reason, "detail": mask(text)[:200], "status": status}


def run_probe(folder: Folder, cli: str, timeout: float) -> int:
    home = tempfile.mkdtemp(prefix="aiw-probe-home-")
    folder.status(state="checking")
    env = _clean_env(home)
    for name in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
        if os.environ.get(name):
            env[name] = os.environ[name]
    try:
        p = subprocess.run([cli, "-p", "Reply with the single word OK.", "--model", "haiku", "--max-turns", "1",
                            "--output-format", "json"], env=env, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
        verdict = probe_verdict(p.stdout + "\n" + p.stderr, p.returncode)
    except subprocess.TimeoutExpired:
        verdict = {"result": "unreachable", "detail": "timeout"}
    except OSError:
        verdict = {"result": "unknown", "detail": "cli missing"}
    finally:
        shutil.rmtree(home, ignore_errors=True)
    folder.status(state="done", **verdict)
    return 0


def main() -> int:
    path = os.environ.get("WK_SIGNIN_DIR", "")
    if not path or not os.path.isdir(path):
        print("signin: WK_SIGNIN_DIR missing", file=sys.stderr)
        return 2
    folder = Folder(path)
    mode = os.environ.get("WK_SIGNIN_MODE", "signin")
    if mode in ("copilot_signin", "copilot_probe"):
        # GitHub Copilot (docs/providers-copilot.md): the unmodified `copilot` CLI's device-code sign-in / a test prompt
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import copilot_signin
        ccli = os.environ.get("COPILOT_BIN", "copilot")
        if mode == "copilot_probe":
            return copilot_signin.run_probe(folder, ccli, float(os.environ.get("WK_SIGNIN_TIMEOUT", "120")))
        key = os.environ.get("WK_SIGNIN_KEY", "")
        if len(key) < 512:
            folder.status(state="failed", reason="unknown", detail="missing one-time key")
            return 2
        return copilot_signin.run_signin(folder, ccli, key, float(os.environ.get("WK_SIGNIN_TIMEOUT", "600")),
                                         encrypt, mask)
    cli = os.environ.get("CLAUDE_BIN", "claude")
    if mode == "probe":
        return run_probe(folder, cli, float(os.environ.get("WK_SIGNIN_TIMEOUT", "120")))
    key = os.environ.get("WK_SIGNIN_KEY", "")
    if len(key) < 512:
        folder.status(state="failed", reason="unknown", detail="missing one-time key")
        return 2
    return run_signin(folder, cli, key, float(os.environ.get("WK_SIGNIN_TIMEOUT", "600")))


if __name__ == "__main__":
    sys.exit(main())
