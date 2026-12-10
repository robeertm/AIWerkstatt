"""Shorten a task title for display: at a word end, with an ellipsis, never in the middle of a word."""


def short_title(text, n=80):
    """``text`` with white space folded, at most ``n`` characters. A longer text is cut at the last word end that fits
    and ends in "…" (a single long word is cut hard, still with the ellipsis). Empty text gives ``""``."""
    s = " ".join(str(text if text is not None else "").split())
    if len(s) <= n:
        return s
    cut = s[:max(1, n - 1)]
    if s[len(cut)] != " " and " " in cut:        # the cut falls inside a word: back up to the word before
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:.-–—") + "…"
