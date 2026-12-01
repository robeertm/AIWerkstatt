"""Read-only container registry client for the update watch (docs/update-watch.md).

Talks the registry HTTP API v2 directly over HTTPS, never through the Docker socket proxy (the proxy's
``DISTRIBUTION`` endpoint stays denied). Two questions only:

* ``digest(ref)``  the manifest digest the tag points at right now (``HEAD .../manifests/<tag>``, the
  ``Docker-Content-Digest`` header; a ``GET`` and our own SHA-256 when a registry omits the header);
* ``tags(ref)``    the tag list, to find a newer version tag of the same shape.

Authentication follows the registry token flow: an anonymous request, a ``401`` with a ``Bearer``
challenge, a token from the named realm (anonymous, or with an optional read credential), the request
again. A credential is only ever sent over HTTPS (a registry listed as insecure for a lab or a test
never gets one). Standard library only.
"""
import base64
import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_REGISTRY = "registry-1.docker.io"
_HUB_ALIASES = ("docker.io", "index.docker.io", "registry-1.docker.io")
ACCEPT = ", ".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
))
TIMEOUT_S = 15
MAX_BODY = 4 * 1024 * 1024
MAX_TAG_PAGES = 10

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_REPO_PART = re.compile(r"^[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*$")
_TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
_HOST = re.compile(r"^(?:[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?$")


class RegistryError(RuntimeError):
    """A failed lookup; the message is safe to show (never contains a credential)."""


class Ref:
    """A parsed image reference. ``written`` is the repository exactly as the compose file names it
    (what ``docker tag`` must use so compose finds the image again); ``registry``/``repo`` are the
    normalised API coordinates."""

    __slots__ = ("written", "registry", "repo", "tag", "digest")

    def __init__(self, written, registry, repo, tag, digest):
        self.written, self.registry, self.repo, self.tag, self.digest = written, registry, repo, tag, digest

    def __repr__(self):
        return "Ref(%s/%s:%s@%s)" % (self.registry, self.repo, self.tag, self.digest)

    @property
    def pinned(self):
        return bool(self.digest)


def parse_ref(ref):
    """``[registry/]path[:tag][@sha256:...]`` -> Ref. Raises RegistryError for anything else."""
    if not isinstance(ref, str) or not ref or len(ref) > 512 or any(c.isspace() for c in ref):
        raise RegistryError("invalid image reference")
    rest, digest = ref, None
    if "@" in rest:
        rest, digest = rest.split("@", 1)
        if not _DIGEST.match(digest):
            raise RegistryError("invalid digest in image reference")
    tag = None
    last = rest.rsplit("/", 1)[-1]
    if ":" in last:
        rest, tag = rest.rsplit(":", 1)
        if not _TAG.match(tag):
            raise RegistryError("invalid tag in image reference")
    written = rest
    parts = rest.split("/")
    first = parts[0]
    if len(parts) > 1 and ("." in first or ":" in first or first == "localhost"):
        registry, path = first, parts[1:]
        if not _HOST.match(registry):
            raise RegistryError("invalid registry host")
    else:
        registry, path = DEFAULT_REGISTRY, parts
    if registry in _HUB_ALIASES:
        registry = DEFAULT_REGISTRY
        if len(path) == 1:
            path = ["library"] + path
    if not path or not all(_REPO_PART.match(p) for p in path):
        raise RegistryError("invalid repository name")
    return Ref(written, registry, "/".join(path), tag or ("latest" if not digest else None), digest)


# ---------- version tags ----------

_VERSION = re.compile(r"^(v?)(\d{1,9}(?:\.\d{1,9}){1,2})(-[A-Za-z][A-Za-z0-9._]*)?$")


def version_key(tag):
    """(prefix, number of components, suffix, numbers) for a plain version tag, else None.

    ``1.27``, ``v2.3.4``, ``1.25.3-alpine``; two tags compare only when prefix, component count and
    suffix are equal, so ``1.25-alpine`` is never "updated" to ``1.26`` and ``rc`` tags stay apart."""
    m = _VERSION.match(tag or "")
    if not m:
        return None
    nums = tuple(int(x) for x in m.group(2).split("."))
    return (m.group(1), len(nums), m.group(3) or "", nums)


def newer_tag(current, tags):
    """The highest tag of the same shape that is newer than ``current``, or None."""
    k = version_key(current)
    if not k:
        return None
    best, best_nums = None, k[3]
    for t in tags or ():
        kt = version_key(t)
        if kt and kt[:3] == k[:3] and kt[3] > best_nums:
            best, best_nums = t, kt[3]
    return best


# ---------- HTTP ----------

def _parse_challenge(header):
    """``Bearer realm="...",service="...",scope="..."`` -> ("bearer", {..}); ``Basic ...`` -> ("basic", {})."""
    if not header:
        return None, {}
    scheme, _, params = header.strip().partition(" ")
    out = {}
    for m in re.finditer(r'([A-Za-z]+)="([^"]*)"', params):
        out[m.group(1).lower()] = m.group(2)
    return scheme.lower(), out


class Client:
    """One client per check round. ``credentials``: {registry host: (username, token)} (optional).
    ``insecure``: hosts reached over plain HTTP (local labs, tests); they never receive a credential."""

    def __init__(self, credentials=None, insecure=(), timeout=TIMEOUT_S, opener=None):
        self.credentials = dict(credentials or {})
        self.insecure = set(insecure or ())
        self.timeout = timeout
        self._open = opener or urllib.request.build_opener(_NoRedirectToHttp()).open
        self._tokens = {}

    def _base(self, registry):
        return ("http://" if registry in self.insecure else "https://") + registry

    def _cred(self, registry, url):
        c = self.credentials.get(registry)
        if not c or not url.startswith("https://"):
            return None
        return c

    def _request(self, method, url, headers):
        req = urllib.request.Request(url, method=method, headers=headers)
        try:
            resp = self._open(req, timeout=self.timeout)
            body = resp.read(MAX_BODY + 1) if method == "GET" else b""
            if len(body) > MAX_BODY:
                raise RegistryError("registry answer too large")
            return resp.status, resp.headers, body
        except urllib.error.HTTPError as e:
            return e.code, e.headers, b""
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise RegistryError("registry not reachable: %s" % (getattr(e, "reason", None) or type(e).__name__))

    def _token(self, registry, challenge, scope):
        key = (registry, scope)
        if key in self._tokens:
            return self._tokens[key]
        realm = challenge.get("realm") or ""
        if not (realm.startswith("https://") or (registry in self.insecure and realm.startswith("http://"))):
            raise RegistryError("registry asked for a token from an unsafe address")
        q = {"scope": challenge.get("scope") or scope}
        if challenge.get("service"):
            q["service"] = challenge["service"]
        url = realm + ("&" if "?" in realm else "?") + urllib.parse.urlencode(q)
        headers = {}
        cred = self._cred(registry, url)
        if cred:
            headers["Authorization"] = "Basic " + base64.b64encode(("%s:%s" % cred).encode()).decode()
        status, _, body = self._request("GET", url, headers)
        if status != 200:
            raise RegistryError("registry refused a read token (HTTP %d)" % status)
        try:
            d = json.loads(body.decode("utf-8"))
        except ValueError:
            raise RegistryError("registry sent an unreadable token answer")
        tok = d.get("token") or d.get("access_token")
        if not isinstance(tok, str) or not tok:
            raise RegistryError("registry sent no token")
        self._tokens[key] = tok
        return tok

    def _call(self, method, ref, path, accept=None):
        url = "%s/v2/%s/%s" % (self._base(ref.registry), ref.repo, path)
        scope = "repository:%s:pull" % ref.repo
        headers = {"Accept": accept} if accept else {}
        tok = self._tokens.get((ref.registry, scope))
        if tok:
            headers["Authorization"] = "Bearer " + tok
        status, h, body = self._request(method, url, headers)
        if status == 401:
            scheme, ch = _parse_challenge(h.get("WWW-Authenticate") if h else None)
            if scheme == "bearer":
                headers["Authorization"] = "Bearer " + self._token(ref.registry, ch, scope)
            elif scheme == "basic" and self._cred(ref.registry, url):
                headers["Authorization"] = "Basic " + base64.b64encode(
                    ("%s:%s" % self._cred(ref.registry, url)).encode()).decode()
            else:
                raise RegistryError("registry needs a sign-in (add a read token for %s)" % ref.registry)
            status, h, body = self._request(method, url, headers)
        if status == 401 or status == 403:
            raise RegistryError("registry refused access (HTTP %d)" % status)
        if status == 404:
            raise RegistryError("not found in the registry")
        if status == 429:
            raise RegistryError("registry rate limit reached, next try later")
        if status >= 400:
            raise RegistryError("registry error (HTTP %d)" % status)
        return status, h, body, url

    def digest(self, ref):
        """The manifest digest the tag points at. Raises RegistryError."""
        if ref.pinned:
            return ref.digest
        _, h, _, _ = self._call("HEAD", ref, "manifests/%s" % ref.tag, ACCEPT)
        d = (h.get("Docker-Content-Digest") or "").strip() if h else ""
        if _DIGEST.match(d):
            return d
        _, h, body, _ = self._call("GET", ref, "manifests/%s" % ref.tag, ACCEPT)
        d = (h.get("Docker-Content-Digest") or "").strip() if h else ""
        return d if _DIGEST.match(d) else "sha256:" + hashlib.sha256(body).hexdigest()

    def tags(self, ref):
        """All tags (at most MAX_TAG_PAGES pages of 1000). Raises RegistryError."""
        out, path = [], "tags/list?n=1000"
        for _ in range(MAX_TAG_PAGES):
            _, h, body, url = self._call("GET", ref, path)
            try:
                d = json.loads(body.decode("utf-8") or "{}")
            except ValueError:
                raise RegistryError("registry sent an unreadable tag list")
            out.extend(t for t in (d.get("tags") or []) if isinstance(t, str))
            nxt = _next_link(h.get("Link") if h else None, ref)
            if not nxt:
                break
            path = nxt
        return out


def _next_link(link, ref):
    """``</v2/<repo>/tags/list?n=..&last=..>; rel="next"`` -> ``tags/list?...`` (same repository only)."""
    m = re.match(r'\s*<([^>]+)>\s*;\s*rel="?next"?', link or "")
    if not m:
        return None
    u = urllib.parse.urlsplit(m.group(1))
    prefix = "/v2/%s/" % ref.repo
    if u.netloc or not u.path.startswith(prefix):
        return None
    return u.path[len(prefix):] + ("?" + u.query if u.query else "")


class _NoRedirectToHttp(urllib.request.HTTPRedirectHandler):
    """Follow redirects (blob storage, mirrors) but never from HTTPS down to plain HTTP, and drop the
    Authorization header whenever the host changes."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.full_url.startswith("https://") and not newurl.startswith("https://"):
            raise urllib.error.HTTPError(newurl, code, "redirect to plain HTTP refused", headers, fp)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            new.remove_header("Authorization")
        return new
