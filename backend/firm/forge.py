"""Forge adapter of the release train (docs/release-train.md): tags, releases, assets, latest marker.

The train only talks to a forge through the small interface below, so a test can hand in a stand-in
and another forge can get its own adapter later. ``HttpForge`` speaks the GitHub-compatible REST API
(also served by self-hosted forges with the same paths under their own API base).

Security rules (also checked by the tests):

* the token comes from a callable (the forge connection of the app, a write-only secret) and is only
  ever sent as the ``Authorization`` header of an HTTPS request: never in a URL, a command line or a log;
* a tag is created on an exact commit (``refs/tags/<tag>`` -> sha) and never moved: an existing tag on
  another commit is an error, not an update;
* a release is created as a pre-release without the latest marker; ``promote`` is a separate call.

Standard library only (``urllib``), so the module imports without the web dependencies.
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

UA = "AIWerkstatt-release-train"
TIMEOUT_S = 30
DOWNLOAD_MAX = 512 * 1024 * 1024
REMOTE_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}/[A-Za-z0-9._-]{1,100}$")
TAG_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,99}$")
SHA_RX = re.compile(r"^[0-9a-f]{40}$")


class ForgeError(Exception):
    """A forge call failed. ``status`` is the HTTP status (0 = network)."""

    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class Forge:
    """Interface. Every method takes the remote as ``owner/name``."""

    def branch_head(self, remote, branch):          # -> sha of the branch tip
        raise NotImplementedError

    def get_tag(self, remote, tag):                 # -> commit sha the tag points to, or None
        raise NotImplementedError

    def create_tag(self, remote, tag, sha):         # lightweight tag on exactly ``sha``
        raise NotImplementedError

    def get_release(self, remote, tag):             # -> release dict or None
        raise NotImplementedError

    def create_release(self, remote, tag, name, notes):   # pre-release, not latest -> release dict
        raise NotImplementedError

    def promote(self, remote, release_id):          # prerelease off, latest marker on
        raise NotImplementedError

    def latest_tag(self, remote):                   # -> tag name of the "latest release", or None
        raise NotImplementedError

    def download_asset(self, remote, asset, dest):  # asset dict from a release -> file at ``dest``
        raise NotImplementedError

    def download_source(self, remote, ref, dest):   # source tarball of ``ref`` -> file at ``dest``
        raise NotImplementedError


def _release(d):
    """The part of a forge release the train uses."""
    return {"id": d.get("id"), "tag": d.get("tag_name"), "prerelease": bool(d.get("prerelease")),
            "draft": bool(d.get("draft")), "url": d.get("html_url") or "",
            "assets": [{"id": a.get("id"), "name": a.get("name") or "", "size": int(a.get("size") or 0),
                        "state": a.get("state") or "uploaded", "url": a.get("url") or ""}
                       for a in (d.get("assets") or [])]}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Downloads follow a redirect by hand: the storage host behind an asset must never see the token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpForge(Forge):
    """GitHub-compatible REST API. ``api`` is the API base (``https://api.github.com`` or a self-hosted base)."""

    def __init__(self, api, token_fn, opener=None):
        api = str(api or "").rstrip("/")
        if not api.startswith("https://") and not api.startswith("http://127.0.0.1") \
                and not api.startswith("http://localhost"):
            raise ForgeError("the forge API must be served over https")
        self.api = api
        self._token_fn = token_fn
        self._open = opener or urllib.request.urlopen
        self._open_noredirect = opener or urllib.request.build_opener(_NoRedirect).open

    # ---- plumbing
    def _headers(self, accept="application/vnd.github+json"):
        h = {"Accept": accept, "User-Agent": UA, "X-GitHub-Api-Version": "2022-11-28"}
        tok = self._token_fn() if self._token_fn else None
        if tok:
            h["Authorization"] = "Bearer %s" % tok
        return h

    def _scrub(self, text):
        tok = self._token_fn() if self._token_fn else None
        text = str(text)
        return text.replace(tok, "***") if tok else text

    def _call(self, method, path, body=None, ok=(200, 201), allow_404=False):
        url = self.api + path
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method, headers=self._headers())
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with self._open(req, timeout=TIMEOUT_S) as r:
                raw = r.read()
                status = getattr(r, "status", 200)
        except urllib.error.HTTPError as e:
            if allow_404 and e.code == 404:
                return None
            msg = ""
            try:
                msg = json.loads(e.read().decode("utf-8", "replace")).get("message", "")
            except (ValueError, AttributeError, OSError):
                pass
            raise ForgeError(self._scrub("%s %s: HTTP %s %s" % (method, path, e.code, msg)).strip(), e.code)
        except (urllib.error.URLError, OSError) as e:
            raise ForgeError(self._scrub("%s %s: %s" % (method, path, e)), 0)
        if status not in ok:
            raise ForgeError("%s %s: HTTP %s" % (method, path, status), status)
        return json.loads(raw.decode("utf-8")) if raw else {}

    @staticmethod
    def _r(remote):
        if not REMOTE_RX.match(str(remote or "")):
            raise ForgeError("remote must look like owner/name")
        return remote

    @staticmethod
    def _q(part):
        return urllib.parse.quote(part, safe="")

    # ---- interface
    def branch_head(self, remote, branch):
        d = self._call("GET", "/repos/%s/commits/%s" % (self._r(remote), self._q(branch)))
        return d.get("sha")

    def get_tag(self, remote, tag):
        d = self._call("GET", "/repos/%s/git/ref/tags/%s" % (self._r(remote), self._q(tag)), allow_404=True)
        if not d:
            return None
        obj = d.get("object") or {}
        if obj.get("type") == "tag":                  # annotated tag: follow it to the commit
            t = self._call("GET", "/repos/%s/git/tags/%s" % (remote, obj.get("sha")))
            obj = t.get("object") or {}
        return obj.get("sha")

    def create_tag(self, remote, tag, sha):
        if not TAG_RX.match(str(tag)) or not SHA_RX.match(str(sha)):
            raise ForgeError("bad tag or commit")
        self._call("POST", "/repos/%s/git/refs" % self._r(remote), {"ref": "refs/tags/%s" % tag, "sha": sha})

    def get_release(self, remote, tag):
        d = self._call("GET", "/repos/%s/releases/tags/%s" % (self._r(remote), self._q(tag)), allow_404=True)
        return _release(d) if d else None

    def create_release(self, remote, tag, name, notes):
        d = self._call("POST", "/repos/%s/releases" % self._r(remote),
                       {"tag_name": tag, "name": name, "body": notes or "", "draft": False, "prerelease": True,
                        "make_latest": "false"})
        return _release(d)

    def promote(self, remote, release_id):
        self._call("PATCH", "/repos/%s/releases/%d" % (self._r(remote), int(release_id)),
                   {"prerelease": False, "draft": False, "make_latest": "true"})

    def latest_tag(self, remote):
        d = self._call("GET", "/repos/%s/releases/latest" % self._r(remote), allow_404=True)
        return (d or {}).get("tag_name")

    def _download(self, url, dest, accept):
        if not url.startswith(self.api + "/"):
            raise ForgeError("download address outside the forge API refused")
        req = urllib.request.Request(url, headers=self._headers(accept))
        try:
            try:
                r = self._open_noredirect(req, timeout=120)
            except urllib.error.HTTPError as e:
                if e.code not in (301, 302, 303, 307, 308):
                    raise
                where = e.headers.get("Location", "") if e.headers else ""
                if not where.startswith("https://"):
                    raise ForgeError("download redirect must stay on https")
                # the storage host gets a signed address, no token
                r = self._open(urllib.request.Request(where, headers={"User-Agent": UA}), timeout=120)
            return self._save(r, dest)
        except urllib.error.HTTPError as e:
            raise ForgeError(self._scrub("download: HTTP %s" % e.code), e.code)
        except (urllib.error.URLError, OSError) as e:
            raise ForgeError(self._scrub("download: %s" % e), 0)

    @staticmethod
    def _save(r, dest):
        n = 0
        with r, open(dest, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                n += len(chunk)
                if n > DOWNLOAD_MAX:
                    raise ForgeError("download larger than %d MB" % (DOWNLOAD_MAX >> 20))
                f.write(chunk)
        return n

    def download_asset(self, remote, asset, dest):
        return self._download(asset["url"], dest, "application/octet-stream")

    def download_source(self, remote, ref, dest):
        return self._download("%s/repos/%s/tarball/%s" % (self.api, self._r(remote), self._q(ref)), dest,
                              "application/vnd.github+json")


def api_for(forge_url):
    """API base for a forge web address: the public forge has its own API host, a self-hosted one serves
    the same API below ``/api/v3``."""
    u = str(forge_url or "https://github.com").rstrip("/")
    if u in ("https://github.com", "https://www.github.com"):
        return "https://api.github.com"
    return u + "/api/v3"


class Registry:
    """Interface for image delivery forms: does ``ref:tag`` exist?"""

    def has_tag(self, ref, tag):
        raise NotImplementedError


class OciRegistry(Registry):
    """Anonymous OCI distribution check (public images only): HEAD the manifest, fetch a bearer token from
    the ``WWW-Authenticate`` challenge when asked to."""

    ACCEPT = ", ".join(("application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
                        "application/vnd.docker.distribution.manifest.list.v2+json",
                        "application/vnd.docker.distribution.manifest.v2+json"))

    def __init__(self, opener=None):
        self._open = opener or urllib.request.urlopen

    def has_tag(self, ref, tag):
        host, _, name = str(ref).partition("/")
        if not host or not name or "." not in host:
            raise ForgeError("image reference must be registry.host/owner/name")
        url = "https://%s/v2/%s/manifests/%s" % (host, name, urllib.parse.quote(tag, safe=""))
        headers = {"Accept": self.ACCEPT, "User-Agent": UA}
        for _ in range(2):
            req = urllib.request.Request(url, method="HEAD", headers=headers)
            try:
                with self._open(req, timeout=TIMEOUT_S):
                    return True
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return False
                challenge = e.headers.get("WWW-Authenticate", "") if e.headers else ""
                if e.code != 401 or not challenge.lower().startswith("bearer ") or "Authorization" in headers:
                    raise ForgeError("registry: HTTP %s" % e.code, e.code)
                params = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
                if not params.get("realm", "").startswith("https://"):
                    raise ForgeError("registry: token realm must be https")
                q = urllib.parse.urlencode({k: v for k, v in params.items() if k in ("service", "scope")})
                with self._open(urllib.request.Request(params["realm"] + "?" + q, headers={"User-Agent": UA}),
                                timeout=TIMEOUT_S) as r:
                    tok = json.loads(r.read().decode("utf-8")).get("token") or ""
                headers["Authorization"] = "Bearer %s" % tok
            except (urllib.error.URLError, OSError) as e:
                raise ForgeError("registry: %s" % e, 0)
        return False
