"""Company network settings handed to every agent run and sign-in helper (docs/providers-copilot.md, "Behind a company
proxy").

At a workplace the provider CLIs often have to go through a proxy, and a proxy that inspects HTTPS re-signs the traffic
with the company's own root certificate. The CLIs (all Node based) understand the usual variables:

* ``HTTPS_PROXY`` / ``HTTP_PROXY`` / ``NO_PROXY`` (also lower case) - passed on unchanged when the web container has them;
* ``AIWERKSTATT_EXTRA_CA_FILE`` - path (inside the web container) of a PEM file with the company root certificate(s).
  Its text goes to the run as ``WK_EXTRA_CA_PEM``; the runner writes it to a private file and sets
  ``NODE_EXTRA_CA_CERTS`` (documented by the Copilot CLI and by Node itself) - in addition to the system roots, never
  instead of them.

Nothing here is a secret by design; a proxy address with a user name and password stays in the environment (never in
argv, never in a log). An unreadable or non-PEM file is ignored (the run starts anyway; the CLI then reports the
certificate error, which the test call turns into a plain sentence).
"""
import os

PROXY_VARS = ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy")
CA_ENV = "AIWERKSTATT_EXTRA_CA_FILE"
CA_MAX = 256 * 1024
_PEM = "-----BEGIN CERTIFICATE-----"


def extra_ca(env=None):
    """PEM text of the company root certificate(s), or "" when none is configured or the file is not a PEM bundle."""
    env = os.environ if env is None else env
    path = (env.get(CA_ENV) or "").strip()
    if not path:
        return ""
    try:
        if os.path.getsize(path) > CA_MAX:
            return ""
        with open(path, "r", encoding="ascii", errors="strict") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return ""
    return text if _PEM in text else ""


def env(source=None) -> dict:
    """Environment entries for a runner container: proxy variables and the company certificate (both optional)."""
    source = os.environ if source is None else source
    out = {k: source[k] for k in PROXY_VARS if source.get(k)}
    pem = extra_ca(source)
    if pem:
        out["WK_EXTRA_CA_PEM"] = pem
    return out


def status(source=None) -> dict:
    """What the providers page may show (no addresses, no certificate text): which parts are set."""
    source = os.environ if source is None else source
    return {"proxy": any(source.get(k) for k in PROXY_VARS[:2] + PROXY_VARS[3:5]),
            "ca_file": bool((source.get(CA_ENV) or "").strip()), "ca_ok": bool(extra_ca(source))}
