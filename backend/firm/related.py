"""Related apps (entry E2): sister applications shown as a tile on the company page.

A related app is only a name, a link and an optional health address. There is no shared sign-in, no shared code
and no dependency: the other application stays an independent installation. The list lives in the ``meta`` table
(key ``related_apps``). The health address is probed by the server with a short timeout, never followed through
redirects, and the answer is kept for a short time so a page that polls does not turn into traffic.
"""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import requests

import db

KEY = "related_apps"
MAX_APPS = 8
NAME_MAX = 40
URL_MAX = 300
HEALTH_TTL = 30.0
HEALTH_TIMEOUT = 2.0

_cache = {}
_lock = threading.Lock()


class RelatedError(ValueError):
    pass


def clean_url(value, field):
    v = str(value or "").strip()
    if not v:
        return ""
    p = urlsplit(v)
    if len(v) > URL_MAX or p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        raise RelatedError("%s must be a http or https address without credentials." % field)
    return v


def _clean(items):
    if not isinstance(items, list):
        raise RelatedError("A list of apps is required.")
    if len(items) > MAX_APPS:
        raise RelatedError("At most %d related apps." % MAX_APPS)
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            raise RelatedError("Each app needs a name and an address.")
        name = " ".join(str(it.get("name") or "").split())[:NAME_MAX]
        url = clean_url(it.get("url"), "The address")
        if not name or not url:
            raise RelatedError("Each app needs a name and an address.")
        if name.lower() in seen:
            raise RelatedError("Each name may appear only once.")
        seen.add(name.lower())
        out.append({"name": name, "url": url, "health_url": clean_url(it.get("health_url"), "The health address")})
    return out


def get():
    row = db.query_one("SELECT value FROM meta WHERE key=?", (KEY,))
    try:
        items = json.loads(row["value"]) if row else []
    except (ValueError, TypeError, KeyError):
        items = []
    return items if isinstance(items, list) else []


def put(items):
    items = _clean(items)
    db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (KEY, json.dumps(items)))
    with _lock:
        _cache.clear()
    return items


def _probe(url):
    try:
        r = requests.get(url, timeout=HEALTH_TIMEOUT, allow_redirects=False, stream=True)
        r.close()
        return "up" if 200 <= r.status_code < 400 else "down"
    except requests.RequestException:
        return "down"


def health(url, now=None, probe=None):
    """``unknown`` without a health address, else ``up`` / ``down`` (cached for HEALTH_TTL seconds)."""
    if not url:
        return "unknown"
    now = time.time() if now is None else now
    with _lock:
        hit = _cache.get(url)
        if hit and now - hit[0] < HEALTH_TTL:
            return hit[1]
    state = (probe or _probe)(url)
    with _lock:
        _cache[url] = (now, state)
    return state


def view(probe=None):
    """The apps for the page: name, link, health state. The health address itself is not shown."""
    items = get()
    with ThreadPoolExecutor(max_workers=max(1, min(4, len(items)))) as ex:
        states = list(ex.map(lambda i: health(i.get("health_url"), probe=probe), items))
    return [{"name": i["name"], "url": i["url"], "health": s, "has_health": bool(i.get("health_url"))}
            for i, s in zip(items, states)]
