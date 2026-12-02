"""Washing of outgoing text (notifications and reports).

Everything the company core sends out or writes into a report passes ``clean`` first: control characters
go, the length is capped, and anything that looks like a credential is replaced by ``[removed]``. The
patterns are deliberately broad: a false positive costs one word in a message, a miss costs a secret in
somebody's inbox. The list mirrors the leak scanner rules of ``backend/scrub`` (generic patterns only) and
adds what shows up in messages: bearer headers, credentials inside a URL, long random-looking tokens.
"""
import re

REMOVED = "[removed]"

_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)\bbasic\s+[A-Za-z0-9+/=]{16,}"),
    re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|token|authorization)\b\s*[:=]\s*\S{4,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}"),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),   # JSON web token
    re.compile(r"\b[0-9a-fA-F]{32,}\b"),                                              # long hex (keys, hashes of secrets)
    re.compile(r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{40,}\b"),   # long mixed token
)
_URL_CRED = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@")
_URL_QUERY = re.compile(r"(?i)([?&](?:token|key|secret|password|sig|signature|auth)=)[^&\s]+")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean(text, limit=4000, multiline=True):
    """Washed copy of ``text``: control characters removed, credentials replaced, at most ``limit`` characters.
    ``multiline=False`` folds line breaks into spaces (titles, mail subjects, header values)."""
    s = "" if text is None else str(text)
    s = _CTRL.sub("", s.replace("\r\n", "\n").replace("\r", "\n"))
    if not multiline:
        s = " ".join(s.split())
    s = _URL_CRED.sub(lambda m: m.group(1) + REMOVED + "@", s)
    s = _URL_QUERY.sub(lambda m: m.group(1) + REMOVED, s)
    for p in _PATTERNS:
        s = p.sub(REMOVED, s)
    s = s.strip()
    if len(s) > limit:
        s = s[:max(0, limit - 1)].rstrip() + "…"
    return s


def dirty(text):
    """True when washing would change the text (used by tests and by the report check)."""
    s = "" if text is None else str(text)
    return clean(s, limit=max(len(s), 1) + 8) != s.strip()
