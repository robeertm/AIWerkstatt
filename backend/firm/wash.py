"""Washing of outgoing text: one function for everything the company part shows or sends (docs/secret-mask.md).

Chat, live feed, knowledge notes, notifications, the night report and event payloads all pass this module. A
credential is replaced by ``[redacted:<rule>]`` where ``<rule>`` is the name of the rule that found it; the found
value itself is never logged, never returned and never stored (not even masked).

There is ONE net of patterns: ``backend/scrub/rules.default.toml``, the file the leak scanner uses before a push.
``scrub.scan.wash_rules()`` turns it into a net for text. A rule can be marked ``strict``: such rules (long hex and
long mixed tokens) are applied to notifications and reports, where a false positive costs one word, but not to text
people write to each other, where commit hashes belong. ``clean(..., strict=False)`` is that second profile.

Standard library only; nothing here touches the database or the network.
"""
import logging
import re

from scrub import scan

log = logging.getLogger("aiwerkstatt.wash")

REMOVED = "[redacted:secret]"      # for a value the caller knows (a stored credential), not found by a rule
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MAX_DEPTH = 8
_RULES = None


def _rules():
    global _RULES
    if _RULES is None:
        _RULES = scan.wash_rules()
    return _RULES


def marker(rule):
    return "[redacted:%s]" % rule


def redact(text, strict=True):
    """``(washed text, [rule names found])``: only the replacement, no control-character or length handling."""
    s = "" if text is None else str(text)
    found = []
    for r in _rules():
        if r["strict"] and not strict:
            continue
        if r["keep"]:
            def sub(m, r=r):
                found.append(r["name"])
                return m.group(r["keep"]) + marker(r["name"])
        else:
            def sub(m, r=r):
                found.append(r["name"])
                return marker(r["name"])
        s = r["rx"].sub(sub, s)
    return s, found


def findings(text, strict=False):
    """Names of the rules that match ``text`` (each once, in rule order). Never the matched value."""
    return list(dict.fromkeys(redact(text, strict)[1]))


def looks_secret(text, strict=False):
    """True when ``text`` contains something that looks like a credential. For the chat protection: the chat asks
    before it sends a message (the answer carries the rule names, never the match), and the washing replaces what
    was sent anyway."""
    return bool(findings(text, strict))


def note(where, rules):
    """One log line per washed text: where, how many, which rules. The values are not known here and never logged."""
    if rules:
        log.info("washed %d finding(s) in %s (%s)", len(rules), where, ",".join(sorted(set(rules))))


def clean(text, limit=4000, multiline=True, strict=True, where=None):
    """Washed copy of ``text``: control characters removed, credentials replaced, at most ``limit`` characters.
    ``multiline=False`` folds line breaks into spaces (titles, mail subjects, header values). ``strict=False`` is the
    profile for text between people (see the module text). ``where`` names the place for the log line."""
    s = "" if text is None else str(text)
    s = _CTRL.sub("", s.replace("\r\n", "\n").replace("\r", "\n"))
    if not multiline:
        s = " ".join(s.split())
    s, found = redact(s, strict)
    if where:
        note(where, found)
    s = s.strip()
    if limit and len(s) > limit:
        s = s[:max(0, limit - 1)].rstrip() + "…"
    return s


def dirty(text, strict=True):
    """True when washing would change the text (used by tests and by the report check)."""
    s = "" if text is None else str(text)
    return clean(s, limit=max(len(s), 1) + 8, strict=strict) != s.strip()


def clean_data(obj, strict=False, where=None, _depth=0):
    """Washed copy of a JSON-like value (dict, list, str): every string is washed with ``redact`` (no length cut, no
    folding: structure and layout stay), keys stay as they are, other types pass unchanged. Used for event payloads,
    live feed entries and other structured output."""
    if isinstance(obj, str):
        out, found = redact(obj, strict)
        if where:
            note(where, found)
        return out
    if _depth >= _MAX_DEPTH:
        return obj
    if isinstance(obj, dict):
        return {k: clean_data(v, strict, where, _depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean_data(v, strict, where, _depth + 1) for v in obj]
    return obj
