"""Forge adapter of the release train (docs/release-train.md) and the issue watch (docs/issue-watch.md).

Release train: tags, releases, assets, latest marker. Issue watch: issues, pull requests and comments of
watched repos read by polling with ``If-None-Match`` (a 304 costs nothing against the rate limit), the
rate-limit headers read on every answer, one comment or a close posted only when a human approved it.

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
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "AIWerkstatt-release-train"
TIMEOUT_S = 30
DOWNLOAD_MAX = 512 * 1024 * 1024
REMOTE_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}/[A-Za-z0-9._-]{1,100}$")
TAG_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,99}$")
SHA_RX = re.compile(r"^[0-9a-f]{40}$")
# One retry rule for reads (private: werkstatt 0.392.0): up to 4 attempts, pauses 10/30/90 s, only for a timeout, a
# network error, HTTP 5xx and 429. Never for 401/403/404/422 and never for writes (a repeated write could be doubled).
RETRY_PAUSES = (10, 30, 90)
_sleep = time.sleep


class ForgeError(Exception):
    """A forge call failed. ``status`` is the HTTP status (0 = network)."""

    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class RateLimited(ForgeError):
    """The forge asked us to wait: primary limit used up (remaining 0) or a secondary limit
    (``Retry-After``). ``reset_at`` is the epoch second after which polling may resume."""

    def __init__(self, message, reset_at, status=403):
        super().__init__(message, status)
        self.reset_at = float(reset_at)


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


# ---------------------------------------------------------------- issue watch (docs/issue-watch.md)

PAGE_MAX = 100
COMMENT_MAX = 60000
_LINK_NEXT = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
_BROAD_SCOPES = ("repo", "admin:org", "admin:repo_hook", "delete_repo", "workflow", "write:packages",
                 "admin:public_key", "user")


def rate_info(headers, now=None):
    """The rate-limit part of an answer: remaining, limit, reset (epoch), retry_after (seconds or None),
    the token scopes a classic token announces and which of them are broader than the watch needs."""
    def num(name):
        try:
            return int(str(headers.get(name, "")).strip())
        except (TypeError, ValueError):
            return None
    scopes = [x.strip() for x in str(headers.get("X-OAuth-Scopes", "") or "").split(",") if x.strip()]
    return {"remaining": num("X-RateLimit-Remaining"), "limit": num("X-RateLimit-Limit"),
            "reset": num("X-RateLimit-Reset"), "retry_after": num("Retry-After"),
            "scopes": scopes, "broad_scopes": [x for x in scopes if x in _BROAD_SCOPES]}


def _user(u):
    u = u or {}
    try:
        uid = int(u.get("id"))
    except (TypeError, ValueError):
        uid = None
    return {"id": uid, "login": str(u.get("login") or "")[:100], "type": str(u.get("type") or "")[:20]}


def issue_item(d):
    """The part of a forge issue (or pull request, which the issues list also returns) the watch uses."""
    return {"id": d.get("id"), "number": d.get("number"), "kind": "pr" if d.get("pull_request") else "issue",
            "title": str(d.get("title") or "")[:300], "body": str(d.get("body") or ""),
            "state": "closed" if d.get("state") == "closed" else "open", "user": _user(d.get("user")),
            "author_association": str(d.get("author_association") or "NONE"),
            "created_at": d.get("created_at") or "", "updated_at": d.get("updated_at") or "",
            "closed_at": d.get("closed_at") or "", "comments": int(d.get("comments") or 0),
            "url": d.get("html_url") or ""}


def comment_item(d):
    """The part of a forge issue comment the watch uses. ``issue_number`` comes from the issue address."""
    n = None
    m = re.search(r"/issues/(\d+)$", str(d.get("issue_url") or ""))
    if m:
        n = int(m.group(1))
    return {"id": d.get("id"), "issue_number": n, "body": str(d.get("body") or ""),
            "user": _user(d.get("user")), "author_association": str(d.get("author_association") or "NONE"),
            "created_at": d.get("created_at") or "", "updated_at": d.get("updated_at") or "",
            "url": d.get("html_url") or ""}


class IssueForge:
    """Interface of the issue watch. ``list_*`` return a page dict:
    ``{"status": 200|304, "items": [...], "etag": str, "rate": rate_info, "next": url-or-None}``.
    A 304 has no items and means "nothing changed since the ETag you sent"."""

    def whoami(self):                                         # -> {"id": int, "login": str} of the token
        raise NotImplementedError

    def list_issues(self, remote, since=None, etag=None, url=None):
        raise NotImplementedError

    def list_comments(self, remote, since=None, etag=None, url=None):
        raise NotImplementedError

    def post_comment(self, remote, number, body):             # -> comment item
        raise NotImplementedError

    def close_issue(self, remote, number):
        raise NotImplementedError

    def get_issue(self, remote, number):                      # -> issue item (entry I2: the text for the analysis)
        raise NotImplementedError

    def issue_comments(self, remote, number):                 # -> comment items of one issue (first page)
        raise NotImplementedError




class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Downloads follow a redirect by hand: the storage host behind an asset must never see the token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _TokenSafeRedirect(urllib.request.HTTPRedirectHandler):
    """API calls follow a redirect, but never from https down to plain http, and the token stays behind whenever
    the host changes (security review A1): Python's own handler copies every header, ``Authorization`` included."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.full_url.startswith("https://") and not newurl.startswith("https://"):
            raise urllib.error.HTTPError(newurl, code, "redirect to plain http refused", headers, fp)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc.lower() != \
                urllib.parse.urlsplit(req.full_url).netloc.lower():
            new.remove_header("Authorization")
        return new


class HttpForge(Forge, IssueForge):
    """GitHub-compatible REST API (release train and issue watch). ``api`` is the API base (``https://api.github.com`` or a self-hosted base)."""

    def __init__(self, api, token_fn, opener=None):
        api = str(api or "").rstrip("/")
        if not api.startswith("https://") and not api.startswith("http://127.0.0.1") \
                and not api.startswith("http://localhost"):
            raise ForgeError("the forge API must be served over https")
        self.api = api
        self._token_fn = token_fn
        self._open = opener or urllib.request.build_opener(_TokenSafeRedirect).open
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

    @staticmethod
    def _transient(method, code, attempt):
        """True when a read may be repeated: transient failure (network = 0, 5xx, 429) and attempts left."""
        return method == "GET" and attempt < len(RETRY_PAUSES) and (code == 0 or code == 429 or 500 <= code < 600)

    def _call(self, method, path, body=None, ok=(200, 201), allow_404=False):
        url = self.api + path
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method, headers=self._headers())
        if data is not None:
            req.add_header("Content-Type", "application/json")
        attempt = 0
        while True:
            try:
                with self._open(req, timeout=TIMEOUT_S) as r:
                    raw = r.read()
                    status = getattr(r, "status", 200)
                break
            except urllib.error.HTTPError as e:
                if allow_404 and e.code == 404:
                    return None
                if self._transient(method, e.code, attempt):
                    _sleep(RETRY_PAUSES[attempt])
                    attempt += 1
                    continue
                msg = ""
                try:
                    msg = json.loads(e.read().decode("utf-8", "replace")).get("message", "")
                except (ValueError, AttributeError, OSError):
                    pass
                raise ForgeError(self._scrub("%s %s: HTTP %s %s" % (method, path, e.code, msg)).strip(), e.code)
            except (urllib.error.URLError, OSError) as e:
                if self._transient(method, 0, attempt):
                    _sleep(RETRY_PAUSES[attempt])
                    attempt += 1
                    continue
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

    # ---- issue watch
    def _get_page(self, url, etag=None):
        if not url.startswith(self.api + "/"):
            raise ForgeError("page address outside the forge API refused")
        h = self._headers()
        if etag:
            h["If-None-Match"] = etag
        req = urllib.request.Request(url, headers=h)
        try:
            with self._open(req, timeout=TIMEOUT_S) as r:
                raw = r.read()
                status = getattr(r, "status", 200)
                headers = r.headers
        except urllib.error.HTTPError as e:
            headers = e.headers or {}
            rate = rate_info(headers)
            if e.code == 304:
                return {"status": 304, "items": [], "etag": etag or "", "rate": rate, "next": None}
            if e.code in (403, 429) and (rate["retry_after"] is not None or rate["remaining"] == 0):
                wait_until = (time.time() + rate["retry_after"]) if rate["retry_after"] is not None \
                    else float(rate["reset"] or time.time() + 60)
                raise RateLimited("rate limit reached (HTTP %s)" % e.code, wait_until, e.code)
            raise ForgeError(self._scrub("GET %s: HTTP %s" % (url[len(self.api):], e.code)), e.code)
        except (urllib.error.URLError, OSError) as e:
            raise ForgeError(self._scrub("GET %s: %s" % (url[len(self.api):], e)), 0)
        if status == 304:
            return {"status": 304, "items": [], "etag": etag or "", "rate": rate_info(headers), "next": None}
        try:
            data = json.loads(raw.decode("utf-8")) if raw else []
        except ValueError:
            raise ForgeError("GET %s: answer is not JSON" % url[len(self.api):], status)
        if not isinstance(data, list):
            raise ForgeError("GET %s: expected a list" % url[len(self.api):], status)
        m = _LINK_NEXT.search(str(headers.get("Link", "") or ""))
        nxt = m.group(1) if m and m.group(1).startswith(self.api + "/") else None
        return {"status": status, "items": data, "etag": str(headers.get("ETag", "") or ""),
                "rate": rate_info(headers), "next": nxt}

    def _list_url(self, remote, what, since):
        q = {"sort": "updated", "direction": "asc", "per_page": str(PAGE_MAX)}
        if what == "issues":
            q["state"] = "all"
        if since:
            q["since"] = since
        return "%s/repos/%s/%s?%s" % (self.api, self._r(remote),
                                      "issues" if what == "issues" else "issues/comments",
                                      urllib.parse.urlencode(sorted(q.items())))

    def whoami(self):
        d = self._call("GET", "/user")
        return {"id": int(d.get("id") or 0), "login": str(d.get("login") or "")}

    def list_issues(self, remote, since=None, etag=None, url=None):
        page = self._get_page(url or self._list_url(remote, "issues", since), etag)
        page["items"] = [issue_item(x) for x in page["items"] if isinstance(x, dict)]
        return page

    def list_comments(self, remote, since=None, etag=None, url=None):
        page = self._get_page(url or self._list_url(remote, "comments", since), etag)
        page["items"] = [comment_item(x) for x in page["items"] if isinstance(x, dict)]
        return page

    def post_comment(self, remote, number, body):
        body = str(body or "")
        if not body.strip() or len(body) > COMMENT_MAX:
            raise ForgeError("comment is empty or too long")
        d = self._call("POST", "/repos/%s/issues/%d/comments" % (self._r(remote), int(number)), {"body": body})
        return comment_item(d)

    def close_issue(self, remote, number):
        self._call("PATCH", "/repos/%s/issues/%d" % (self._r(remote), int(number)), {"state": "closed"})

    def get_issue(self, remote, number):
        return issue_item(self._call("GET", "/repos/%s/issues/%d" % (self._r(remote), int(number))))

    def issue_comments(self, remote, number):
        url = "%s/repos/%s/issues/%d/comments?per_page=%d" % (self.api, self._r(remote), int(number), PAGE_MAX)
        page = self._get_page(url)
        return [comment_item(x) for x in page["items"] if isinstance(x, dict)]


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
