"""The entry mask for credentials: write only, one answer, no way back (docs/secret-mask.md).

Provider keys, forge tokens, notifier credentials and registry read tokens are typed into a mask and sent with PUT.
The route stores the value and answers exactly ``{"ok": true, "fingerprint": "ab12…ef56"}``. No route returns a
stored credential, the request body never reaches a log (the app does not log bodies; error texts are washed here),
and the audit chain gets the action and the name, never the value.

The fingerprint lets a person tell two credentials apart ("is this the key I pasted?") without making the value
guessable: it is an HMAC-SHA-256 of the value under an instance secret (the *pepper*, created once, kept in the
company key/value table), four hex characters, an ellipsis, four more. Two instances show different fingerprints for
the same key; a leaked fingerprint is no use for guessing a short or reused token offline.

``put`` is the one call a route makes. ``refuse`` is for routes that must answer an error without echoing anything.
"""
import hashlib
import hmac
import secrets as pysecrets
import threading

from . import store, wash

PEPPER_KEY = "secret-mask:pepper"
VALUE_MAX = 8192
_lock = threading.Lock()
_pepper = None


class Refused(ValueError):
    """The value is not acceptable. The message never contains the value."""


def pepper():
    """The instance pepper (64 hex characters). Created on first use; two processes racing agree on one value."""
    global _pepper
    with _lock:
        if _pepper:
            return _pepper
        row = store.query_one("SELECT v FROM firm_kv WHERE k=?", (PEPPER_KEY,))
        if not row:
            with store.tx() as c:
                c.execute("INSERT OR IGNORE INTO firm_kv (k, v) VALUES (?,?)", (PEPPER_KEY, pysecrets.token_hex(32)))
            row = store.query_one("SELECT v FROM firm_kv WHERE k=?", (PEPPER_KEY,))
        _pepper = row["v"]
        return _pepper


def reset_cache():
    """For tests that switch the database: forget the cached pepper."""
    global _pepper
    with _lock:
        _pepper = None


def fingerprint(value):
    """``"ab12…ef56"``: first and last four hex characters of HMAC-SHA-256(pepper, value)."""
    digest = hmac.new(pepper().encode("ascii"), str(value).encode("utf-8"), hashlib.sha256).hexdigest()
    return digest[:4] + "…" + digest[-4:]


def check(value, minimum=8):
    """The value stripped, or ``Refused``. No control characters, a sane length; the text never names the value."""
    if not isinstance(value, str):
        raise Refused("that does not look like a valid credential")
    v = value.strip()
    if not minimum <= len(v) <= VALUE_MAX or any(ord(ch) < 32 or ord(ch) == 127 for ch in v):
        raise Refused("that does not look like a valid credential")
    return v


def answer(value):
    """The one answer of a write route."""
    return {"ok": True, "fingerprint": fingerprint(value)}


def scrub_error(text, *values):
    """An error text without any of the given credential values and without anything that looks like one."""
    s = "" if text is None else str(text)
    for v in values:
        if v and len(str(v)) >= 4:
            s = s.replace(str(v), wash.REMOVED)
    return wash.clean(s, limit=300, multiline=False)
