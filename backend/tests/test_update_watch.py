"""Update watch (U1): docs/update-watch.md.

Run: cd backend && python3 -m unittest tests.test_update_watch

* Registry: the real client against a registry stand-in (a local HTTP server with the token flow, tag
  pages, a registry that omits the digest header) and against a recording opener (credentials only
  over HTTPS, never to a plain-HTTP registry, no redirect down to HTTP).
* Watcher: the real ``UpdateWatch`` with an in-memory Docker stand-in, a recording executor and the real
  registry client against the stand-in: maturity, observe never changes anything, unregistered containers
  are never touched, the own stack is only shown, before/after red rolls back, kill switch, windows.
* Executor script: ``scripts/watch-apply.sh`` with a recording ``docker`` stub.
* API: switches, roles, write-only registry credential.
"""
import email.message
import hashlib
import http.server
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from tests.test_firm_core import BACKEND, ROOT, FreshStore, OFF_ENV  # noqa: E402  (temporary data dirs)

from firm import audit, events, register, registry, store, update_watch as uw, worker  # noqa: E402

D_OLD = "sha256:" + "a" * 64
D_NEW = "sha256:" + "b" * 64
D_NEWER = "sha256:" + "c" * 64
IMG_OLD = "sha256:" + "1" * 64
TOKEN_STANDIN = "".join(["tok", "-", "z" * 20])      # assembled at run time, never a real-looking secret
DAY = 86400.0


# ---------------------------------------------------------------- registry stand-in

class FakeRegistry:
    """Registry API v2 stand-in: bearer token flow, HEAD/GET manifests, paged tag list."""

    def __init__(self):
        self.manifests = {}            # repo -> {tag: digest}
        self.tags = {}                 # repo -> [tags]
        self.no_digest_header = False
        self.requests = []             # (method, path, has_auth)
        reg = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _auth_ok(self):
                return self.headers.get("Authorization") == "Bearer t-123"

            def _deny(self):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Bearer realm="http://%s/token",service="fake"' % reg.host)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _route(self, method):
                reg.requests.append((method, self.path, bool(self.headers.get("Authorization"))))
                if self.path.startswith("/token"):
                    body = json.dumps({"token": "t-123"}).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if not self._auth_ok():
                    return self._deny()
                parts = self.path.split("?", 1)[0].split("/")
                if "manifests" in parts:
                    i = parts.index("manifests")
                    repo, tag = "/".join(parts[2:i]), parts[i + 1]
                    d = reg.manifests.get(repo, {}).get(tag)
                    if not d:
                        self.send_response(404)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    body = ("manifest-of-" + d).encode()
                    self.send_response(200)
                    if not reg.no_digest_header:
                        self.send_header("Docker-Content-Digest", d)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    if method == "GET":
                        self.wfile.write(body)
                    return
                if "tags" in parts:
                    i = parts.index("tags")
                    repo = "/".join(parts[2:i])
                    all_tags = reg.tags.get(repo, [])
                    q = self.path.split("?", 1)[1] if "?" in self.path else ""
                    last = dict(x.split("=", 1) for x in q.split("&") if "=" in x).get("last")
                    start = all_tags.index(last) + 1 if last in all_tags else 0
                    page = all_tags[start:start + 2]
                    body = json.dumps({"name": repo, "tags": page}).encode()
                    self.send_response(200)
                    if start + 2 < len(all_tags):
                        self.send_header("Link", '</v2/%s/tags/list?n=2&last=%s>; rel="next"' % (repo, page[-1]))
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_HEAD(self):
                self._route("HEAD")

            def do_GET(self):
                self._route("GET")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.host = "127.0.0.1:%d" % self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class RegistryClient(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reg = FakeRegistry()

    @classmethod
    def tearDownClass(cls):
        cls.reg.close()

    def setUp(self):
        self.reg.requests.clear()
        self.reg.no_digest_header = False

    def test_parse_ref(self):
        r = registry.parse_ref("nginx")
        self.assertEqual((r.registry, r.repo, r.tag, r.written), ("registry-1.docker.io", "library/nginx", "latest", "nginx"))
        r = registry.parse_ref("docker.io/grafana/grafana:11.2.0")
        self.assertEqual((r.registry, r.repo, r.tag, r.written),
                         ("registry-1.docker.io", "grafana/grafana", "11.2.0", "docker.io/grafana/grafana"))
        r = registry.parse_ref("ghcr.io/owner/app:v1.2")
        self.assertEqual((r.registry, r.repo, r.tag), ("ghcr.io", "owner/app", "v1.2"))
        r = registry.parse_ref("127.0.0.1:5000/probe/app:1")
        self.assertEqual((r.registry, r.repo, r.tag, r.written), ("127.0.0.1:5000", "probe/app", "1", "127.0.0.1:5000/probe/app"))
        r = registry.parse_ref("localhost/app@" + D_OLD)
        self.assertTrue(r.pinned)
        self.assertIsNone(r.tag)
        for bad in ("", "UPPER/case", "a b", "x:" + "t" * 200, "x@sha256:zz", "-x", "a//b", 5):
            with self.assertRaises(registry.RegistryError, msg=repr(bad)):
                registry.parse_ref(bad)

    def test_version_tags(self):
        self.assertEqual(registry.newer_tag("1.2.3", ["1.2.3", "1.2.4", "1.10.0", "2.0", "1.11.0-rc1", "latest"]), "1.10.0")
        self.assertEqual(registry.newer_tag("v1.2", ["v1.3", "1.4", "v1.2.9"]), "v1.3")
        self.assertEqual(registry.newer_tag("1.25.3-alpine", ["1.25.4", "1.25.4-alpine", "1.26.0-bookworm"]), "1.25.4-alpine")
        self.assertIsNone(registry.newer_tag("latest", ["1.0"]))
        self.assertIsNone(registry.newer_tag("1.2.3", ["1.2.2", "1.2.3"]))

    def client(self, **kw):
        return registry.Client(insecure={self.reg.host}, **kw)

    def test_digest_through_token_flow(self):
        self.reg.manifests["probe/app"] = {"1": D_NEW}
        c = self.client()
        ref = registry.parse_ref("%s/probe/app:1" % self.reg.host)
        self.assertEqual(c.digest(ref), D_NEW)
        methods = [(m, p.split("?")[0]) for m, p, _ in self.reg.requests]
        self.assertEqual(methods, [("HEAD", "/v2/probe/app/manifests/1"), ("GET", "/token"),
                                   ("HEAD", "/v2/probe/app/manifests/1")])
        self.assertIn("scope=repository%3Aprobe%2Fapp%3Apull", self.reg.requests[1][1])
        c.digest(ref)
        self.assertEqual(len(self.reg.requests), 4, "the token is reused within one client")

    def test_digest_without_header_hashes_the_manifest(self):
        self.reg.manifests["probe/app"] = {"1": D_NEW}
        self.reg.no_digest_header = True
        d = self.client().digest(registry.parse_ref("%s/probe/app:1" % self.reg.host))
        self.assertEqual(d, "sha256:" + hashlib.sha256(("manifest-of-" + D_NEW).encode()).hexdigest())

    def test_tags_follow_pages(self):
        self.reg.tags["probe/app"] = ["1.0.0", "1.0.1", "1.1.0", "2.0.0", "latest"]
        self.assertEqual(self.client().tags(registry.parse_ref("%s/probe/app:1.0.0" % self.reg.host)),
                         ["1.0.0", "1.0.1", "1.1.0", "2.0.0", "latest"])

    def test_not_found_and_unreachable(self):
        with self.assertRaisesRegex(registry.RegistryError, "not found"):
            self.client().digest(registry.parse_ref("%s/probe/none:1" % self.reg.host))
        with self.assertRaisesRegex(registry.RegistryError, "not reachable"):
            registry.Client(insecure={"127.0.0.1:1"}, timeout=2).digest(registry.parse_ref("127.0.0.1:1/x/y:1"))

    def test_credential_never_goes_to_a_plain_http_registry(self):
        self.reg.manifests["probe/app"] = {"1": D_NEW}
        c = self.client(credentials={self.reg.host: ("reader", TOKEN_STANDIN)})
        c.digest(registry.parse_ref("%s/probe/app:1" % self.reg.host))
        token_req = [r for r in self.reg.requests if r[1].startswith("/token")]
        self.assertEqual(token_req[0][2], False, "no Authorization header on the token request over HTTP")


class FakeResp:
    def __init__(self, status, headers=None, body=b""):
        self.status = status
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v
        self._body = io.BytesIO(body)

    def read(self, n=-1):
        return self._body.read(n)


class RecordingOpener:
    """Answers like an HTTPS registry with a bearer challenge and records every request."""

    def __init__(self, realm="https://auth.example.test/token", basic=False):
        self.realm, self.basic, self.seen = realm, basic, []

    def __call__(self, req, timeout=None):
        self.seen.append((req.get_method(), req.full_url, req.get_header("Authorization")))
        if req.full_url.startswith(self.realm.split("?")[0]):
            return FakeResp(200, body=json.dumps({"access_token": "t-9"}).encode())
        auth = req.get_header("Authorization")
        if auth in ("Bearer t-9",) or (self.basic and auth and auth.startswith("Basic ")):
            return FakeResp(200, {"Docker-Content-Digest": D_NEW})
        h = email.message.Message()
        h["WWW-Authenticate"] = ('Basic realm="x"' if self.basic else
                                 'Bearer realm="%s",service="reg",scope="repository:o/a:pull"' % self.realm)
        raise urllib.error.HTTPError(req.full_url, 401, "unauthorized", h, None)


class RegistryAuth(unittest.TestCase):
    def test_credential_goes_to_the_https_realm(self):
        op = RecordingOpener()
        c = registry.Client({"reg.example.test": ("reader", TOKEN_STANDIN)}, opener=op)
        self.assertEqual(c.digest(registry.parse_ref("reg.example.test/o/a:1")), D_NEW)
        tok = [s for s in op.seen if s[1].startswith("https://auth.example.test/token")][0]
        self.assertTrue(tok[2].startswith("Basic "))
        self.assertNotIn(TOKEN_STANDIN, json.dumps(op.seen), "the token only appears base64-encoded in the header")

    def test_anonymous_without_credential(self):
        op = RecordingOpener()
        registry.Client(opener=op).digest(registry.parse_ref("reg.example.test/o/a:1"))
        self.assertIsNone([s for s in op.seen if "token" in s[1]][0][2])

    def test_unsafe_realm_refused(self):
        op = RecordingOpener(realm="http://auth.example.test/token")
        with self.assertRaisesRegex(registry.RegistryError, "unsafe"):
            registry.Client({"reg.example.test": ("reader", TOKEN_STANDIN)}, opener=op).digest(
                registry.parse_ref("reg.example.test/o/a:1"))

    def test_basic_challenge_needs_a_credential(self):
        with self.assertRaisesRegex(registry.RegistryError, "sign-in"):
            registry.Client(opener=RecordingOpener(basic=True)).digest(registry.parse_ref("reg.example.test/o/a:1"))
        op = RecordingOpener(basic=True)
        self.assertEqual(registry.Client({"reg.example.test": ("u", TOKEN_STANDIN)}, opener=op).digest(
            registry.parse_ref("reg.example.test/o/a:1")), D_NEW)

    def test_no_redirect_down_to_http(self):
        h = registry._NoRedirectToHttp()
        req = urllib.request.Request("https://reg.example.test/v2/x")
        with self.assertRaises(urllib.error.HTTPError):
            h.redirect_request(req, None, 302, "Found", email.message.Message(), "http://evil.example.test/")
        req.add_header("Authorization", "Bearer t")
        new = h.redirect_request(req, None, 302, "Found", email.message.Message(), "https://blobs.example.test/x")
        self.assertIsNone(new.get_header("Authorization"), "the Authorization header is dropped on a host change")


# ---------------------------------------------------------------- pure helpers

class Helpers(unittest.TestCase):
    def test_window(self):
        self.assertEqual(uw.parse_window("02:00-06:00"), (None, 120, 360))
        days, a, b = uw.parse_window("sat,sun 22:00-02:00")
        self.assertEqual((days, a, b), (frozenset({5, 6}), 1320, 120))
        self.assertEqual(uw.parse_window("mon-fri 01:00-02:00")[0], frozenset({0, 1, 2, 3, 4}))
        self.assertEqual(uw.parse_window("fri-mon 01:00-02:00")[0], frozenset({4, 5, 6, 0}))
        for bad in ("", "2-6", "25:00-26:00", "02:00-02:00", "xyz 02:00-03:00", "02:61-03:00"):
            with self.assertRaises(uw.WatchError, msg=bad):
                uw.parse_window(bad)

    def test_in_window(self):
        sat = time.mktime((2026, 12, 5, 0, 0, 0, 0, 0, -1))            # Saturday 00:00 local
        self.assertTrue(uw.in_window("02:00-06:00", sat + 3 * 3600))
        self.assertFalse(uw.in_window("02:00-06:00", sat + 7 * 3600))
        self.assertTrue(uw.in_window("22:00-02:00", sat + 1 * 3600))
        self.assertTrue(uw.in_window("fri 22:00-02:00", sat + 1 * 3600), "after midnight belongs to the start day")
        self.assertFalse(uw.in_window("sat 22:00-02:00", sat + 1 * 3600))
        self.assertTrue(uw.in_window("always", sat))

    def test_probe_url(self):
        self.assertEqual(uw.check_probe(" http://app:8080/health "), "http://app:8080/health")
        self.assertEqual(uw.check_probe(""), "")
        for bad in ("ftp://x", "http://user:pw@x/", "http://x/a b", "x" * 400, "http:///nohost"):
            with self.assertRaises(uw.WatchError, msg=bad):
                uw.check_probe(bad)

    def test_compare(self):
        ok = {"status": "running", "health": "healthy", "restarts": 0, "errors": 2, "minutes": 10, "probe_ok": True}
        self.assertEqual(uw.compare(ok, dict(ok)), (True, []))
        self.assertFalse(uw.compare(ok, dict(ok, health="unhealthy"))[0])
        self.assertFalse(uw.compare(ok, dict(ok, health="starting"))[0], "still starting at the end is red")
        self.assertFalse(uw.compare(ok, dict(ok, probe_ok=False))[0])
        self.assertFalse(uw.compare(ok, dict(ok, restarts=1))[0])
        self.assertFalse(uw.compare(ok, dict(ok, errors=30))[0])
        self.assertTrue(uw.compare(ok, dict(ok, errors=4))[0], "below the minimum count")
        self.assertFalse(uw.compare(ok, dict(ok, image_ok=False))[0])
        bad = dict(ok, health="unhealthy", probe_ok=False, restarts=2)
        self.assertTrue(uw.compare(bad, dict(bad))[0], "not worse than before")
        plain = {"status": "running", "health": None, "restarts": 0, "errors": 0, "minutes": 10}
        self.assertTrue(uw.compare(plain, dict(plain))[0])
        self.assertFalse(uw.compare(plain, dict(plain, status="exited"))[0])

    def test_parse_result(self):
        self.assertEqual(uw.parse_result("ok 17 done"), {"code": "ok", "at": 17.0, "text": "done"})
        self.assertIsNone(uw.parse_result("garbage"))
        self.assertIsNone(uw.parse_result(None))


# ---------------------------------------------------------------- Docker and executor stand-ins

class FakeDocker:
    """In-memory containers and images. It has no method that changes anything: only the executor does."""

    def __init__(self):
        self.conts, self.images, self.reads = {}, {}, 0
        self._n = 0

    def _id(self):
        self._n += 1
        return "c%060d" % self._n

    def add(self, name, image_ref, image_id, digests, project=None, service=None, labels=None,
            health="healthy", status="running", workdir="/srv/stacks/p", config="/srv/stacks/p/compose.yml"):
        lab = dict(labels or {})
        if project:
            lab.update({"com.docker.compose.project": project, "com.docker.compose.service": service,
                        "com.docker.compose.project.working_dir": workdir,
                        "com.docker.compose.project.config_files": config})
        cid = self._id()
        self.conts[cid] = {"name": name, "labels": lab, "image_ref": image_ref, "image_id": image_id,
                           "status": status, "health": health, "restarts": 0, "logs": []}
        self.images[image_id] = list(digests)
        return cid

    def by_name(self, name):
        return next((cid, c) for cid, c in self.conts.items() if c["name"] == name)

    def containers(self):
        self.reads += 1
        return [{"id": cid, "name": c["name"], "labels": dict(c["labels"]), "image_id": c["image_id"],
                 "state": c["status"]} for cid, c in self.conts.items()]

    def inspect(self, cid):
        c = self.conts.get(cid)
        if not c:
            return None
        return {"id": cid, "name": c["name"], "image_ref": c["image_ref"], "image_id": c["image_id"],
                "status": c["status"], "health": c["health"], "restarts": c["restarts"], "labels": dict(c["labels"])}

    def repo_digests(self, image_id):
        return list(self.images.get(image_id, []))

    def image_exists(self, image_id):
        return image_id in self.images

    def logs_since(self, cid, since):
        c = self.conts.get(cid)
        return None if c is None else [ln for ts, ln in c["logs"] if ts >= since]

    # used by the executor stand-in only
    def recreate(self, name, image_id, health="healthy", status="running", restarts=0):
        cid, c = self.by_name(name)
        del self.conts[cid]
        new = self._id()
        self.conts[new] = dict(c, image_id=image_id, health=health, status=status, restarts=restarts, logs=[])
        return new


class FakeExecutor:
    """Records every start; simulates what watch-apply.sh does to the stand-in Docker."""

    def __init__(self, docker, after_health="healthy", after_status="running", apply_code="ok",
                 rollback_code="ok", report=True):
        self.docker, self.after_health, self.after_status = docker, after_health, after_status
        self.apply_code, self.rollback_code, self.report = apply_code, rollback_code, report
        self.starts, self.results, self.up = [], {}, True

    def available(self):
        return self.up

    def start(self, action, run_id, args):
        self.starts.append((action, run_id, list(args)))
        name = "app-1"
        if action == "apply":
            wd, proj, svc, cfg, repo, tag, digest, old = args
            if self.apply_code == "ok":
                new_img = "sha256:" + hashlib.sha256(digest.encode()).hexdigest()
                self.docker.images[new_img] = [digest]
                self.docker.recreate(name, new_img, self.after_health, self.after_status)
            code = self.apply_code
        else:
            wd, proj, svc, cfg, repo, tag, old = args
            if self.rollback_code == "ok":
                self.docker.recreate(name, old, "healthy", "running")
            code = self.rollback_code
        if self.report:
            self.results[run_id] = "%s %d %s" % (code, int(time.time()), "simulated")
        return None

    def result(self, run_id):
        return self.results.get(run_id)


class WatchBase(FreshStore):
    env = {"AIWERKSTATT_FIRM": "on", "AIWERKSTATT_UPDATE_WATCH_WINDOW": "always",
           "AIWERKSTATT_UPDATE_WATCH_SETTLE_S": "60", "AIWERKSTATT_UPDATE_WATCH_MATURITY_DAYS": "3"}

    @classmethod
    def setUpClass(cls):
        cls.reg = FakeRegistry()

    @classmethod
    def tearDownClass(cls):
        cls.reg.close()

    def setUp(self):
        super().setUp()
        self.reg.requests.clear()
        self.reg.manifests.clear()
        self.reg.tags.clear()
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_UPDATE_WATCH_INSECURE": self.reg.host})
        p.start()
        self.addCleanup(p.stop)
        self.docker = FakeDocker()
        self.ref = "%s/probe/app:1.0" % self.reg.host
        self.probes = {}
        self.executor = FakeExecutor(self.docker)
        self.watch = uw.UpdateWatch(self.docker, self.executor, prober=lambda url: self.probes.get(url, True))
        self.t0 = 1_800_000_000.0

    def add_app(self, labels=None, project="stack", **kw):
        self.reg.manifests.setdefault("probe/app", {"1.0": D_OLD})
        return self.docker.add("app-1", self.ref, IMG_OLD, [D_OLD], project=project, service="app",
                               labels={"aiwerkstatt.watch": "1"} if labels is None else labels, **kw)

    def item(self, key="compose:stack/app"):
        return next(i for i in uw.items() if i["key"] == key)

    def publish(self, digest):
        self.reg.manifests["probe/app"]["1.0"] = digest

    def ready_in_apply_mode(self):
        """An opted-in app with a matured candidate in apply mode; returns the time to run at."""
        self.add_app()
        self.watch.run_once(self.t0)
        uw.set_item(self.item()["id"], {"mode": "apply"}, "admin")
        self.publish(D_NEW)
        uw.request_check(self.item()["id"])
        self.watch.run_once(self.t0 + 60)
        return self.t0 + 60 + 3 * DAY + 1


class Inventory(WatchBase):
    def test_only_opted_in_containers_and_the_own_stack(self):
        self.add_app()
        self.docker.add("stranger", "%s/probe/other:1" % self.reg.host, "sha256:" + "9" * 64, [D_OLD])
        self.docker.add("aiwerkstatt-web", "aiwerkstatt-web:latest", "sha256:" + "8" * 64, [],
                        project="aiwerkstatt", service="web", labels={"aiwerkstatt.watch": "1"})
        self.docker.add("once", self.ref, IMG_OLD, [D_OLD], project="stack", service="job",
                        labels={"aiwerkstatt.watch": "1", "com.docker.compose.oneoff": "True"})
        self.watch.run_once(self.t0)
        keys = {i["key"]: i for i in uw.items()}
        self.assertEqual(set(keys), {"compose:stack/app", "compose:aiwerkstatt/web"})
        self.assertEqual(keys["compose:aiwerkstatt/web"]["kind"], "own", "the own stack wins over its label")
        self.assertFalse([r for r in self.reg.requests if "probe/other" in r[1]], "no registry request for a stranger")
        self.assertFalse([r for r in self.reg.requests if "aiwerkstatt" in r[1]], "the own stack is never checked")
        v = {x["key"]: x for x in uw.view(self.t0)}
        self.assertEqual(v["compose:aiwerkstatt/web"]["state"], "own")
        self.assertIn("own updater", v["compose:aiwerkstatt/web"]["apply_blocker"])
        with self.assertRaisesRegex(uw.WatchError, "own updater"):
            uw.set_item(keys["compose:aiwerkstatt/web"]["id"], {"probe": "http://x/"}, "admin")

    def test_registered_project_and_removal(self):
        self.docker.add("db-1", "%s/probe/db:2" % self.reg.host, "sha256:" + "7" * 64, [D_OLD], project="media",
                        service="db", labels={})
        self.reg.manifests["probe/db"] = {"2": D_OLD}
        self.watch.run_once(self.t0)
        self.assertEqual(uw.items(), [])
        uw.add_project("media", "admin")
        self.watch.run_once(self.t0 + 60)
        it = self.item("compose:media/db")
        self.assertEqual((it["kind"], it["present"], it["check_state"]), ("project", 1, "current"))
        uw.remove_project("media", "admin")
        self.watch.run_once(self.t0 + 120)
        self.assertEqual(self.item("compose:media/db")["present"], 0)
        self.assertEqual(uw.view(self.t0)[0]["state"], "missing")
        with self.assertRaisesRegex(uw.WatchError, "own updater"):
            uw.add_project("aiwerkstatt", "admin")
        with self.assertRaises(uw.WatchError):
            uw.add_project("../etc", "admin")

    def test_label_settings_and_plain_container(self):
        self.docker.add("solo", self.ref, IMG_OLD, [D_OLD],
                        labels={"aiwerkstatt.watch": "true", "aiwerkstatt.watch.probe": "http://solo:80/",
                                "aiwerkstatt.watch.window": "sun 03:00-04:00"})
        self.reg.manifests["probe/app"] = {"1.0": D_OLD}
        self.watch.run_once(self.t0)
        it = self.item("container:solo")
        self.assertEqual(uw.effective(it)["probe"], "http://solo:80/")
        self.assertEqual(uw.effective(it)["window"], "sun 03:00-04:00")
        self.assertIn("docker compose", uw.apply_blocker(it))
        with self.assertRaisesRegex(uw.WatchError, "docker compose"):
            uw.set_item(it["id"], {"mode": "apply"}, "admin")

    def test_scaled_service_is_observe_only(self):
        self.add_app()
        self.docker.add("app-2", self.ref, IMG_OLD, [D_OLD], project="stack", service="app",
                        labels={"aiwerkstatt.watch": "1"})
        self.watch.run_once(self.t0)
        self.assertEqual(self.item()["replicas"], 2)
        self.assertIn("scaled", uw.apply_blocker(self.item()))


class Checks(WatchBase):
    def test_current_then_candidate_then_matured(self):
        self.add_app()
        self.watch.run_once(self.t0)
        self.assertEqual(uw.view(self.t0)[0]["state"], "current")
        self.publish(D_NEW)
        self.watch.run_once(self.t0 + 60)
        self.assertEqual(self.item()["check_state"], "current", "not due yet: the check interval is 6 h")
        self.watch.run_once(self.t0 + 6 * 3600 + 1)
        it = self.item()
        self.assertEqual((it["check_state"], it["candidate_digest"]), ("update", D_NEW))
        t1 = self.t0 + 6 * 3600 + 1
        self.assertEqual(uw.state(it, t1), "maturing")
        self.assertEqual(uw.state(it, t1 + 3 * DAY - 10), "maturing")
        self.assertEqual(uw.state(it, t1 + 3 * DAY + 1), "ready")
        self.assertEqual([e["kind"] for e in events.since(0) if e["kind"].startswith("update_watch")],
                         ["update_watch.candidate"])

    def test_moving_tag_restarts_the_maturity_clock(self):
        self.add_app()
        self.watch.run_once(self.t0)
        self.publish(D_NEW)
        uw.request_check()
        self.watch.run_once(self.t0 + 100)
        self.publish(D_NEWER)
        uw.request_check()
        self.watch.run_once(self.t0 + 2 * DAY)
        it = self.item()
        self.assertEqual((it["candidate_digest"], it["candidate_seen"]), (D_NEWER, self.t0 + 2 * DAY))
        self.assertEqual(uw.state(it, self.t0 + 3 * DAY + 200), "maturing")

    def test_per_item_maturity(self):
        self.add_app()
        self.watch.run_once(self.t0)
        uw.set_item(self.item()["id"], {"maturity_days": 0}, "admin")
        self.publish(D_NEW)
        uw.request_check()
        self.watch.run_once(self.t0 + 60)
        self.assertEqual(uw.state(self.item(), self.t0 + 61), "ready")
        with self.assertRaises(uw.WatchError):
            uw.set_item(self.item()["id"], {"maturity_days": 99}, "admin")

    def test_newer_version_tag_is_reported_never_applied(self):
        self.add_app()
        self.reg.tags["probe/app"] = ["1.0", "1.1", "2.0", "latest"]
        self.watch.run_once(self.t0)
        it = self.item()
        self.assertEqual((it["check_state"], it["newer_tag"]), ("current", "2.0"))
        uw.set_item(it["id"], {"mode": "apply", "maturity_days": 0}, "admin")
        self.watch.run_once(self.t0 + 4 * DAY)
        self.assertEqual(self.executor.starts, [])
        self.assertIn("update_watch.newer_tag", [e["kind"] for e in events.since(0)])

    def test_pinned_local_and_errors(self):
        self.docker.add("pin", "%s/probe/app@%s" % (self.reg.host, D_OLD), IMG_OLD, [D_OLD],
                        labels={"aiwerkstatt.watch": "1"})
        self.docker.add("built", "myapp:dev", "sha256:" + "6" * 64, [], labels={"aiwerkstatt.watch": "1"})
        self.docker.add("gone", "%s/probe/none:1" % self.reg.host, "sha256:" + "5" * 64, [D_OLD],
                        labels={"aiwerkstatt.watch": "1"})
        self.watch.run_once(self.t0)
        st = {i["key"]: (i["check_state"], i["check_error"]) for i in uw.items()}
        self.assertEqual(st["container:pin"][0], "pinned")
        self.assertEqual(st["container:built"][0], "local")
        self.assertEqual(st["container:gone"], ("error", "not found in the registry"))


class Apply(WatchBase):
    def test_observe_never_changes_anything(self):
        self.add_app()
        self.watch.run_once(self.t0)
        uw.set_item(self.item()["id"], {"maturity_days": 0}, "admin")
        self.publish(D_NEW)
        uw.request_check()
        for k in range(5):
            self.watch.run_once(self.t0 + 60 + k * DAY)
        self.assertEqual(uw.state(self.item(), self.t0 + 5 * DAY), "ready")
        self.assertEqual(self.executor.starts, [], "observe never hands anything to the executor")
        self.assertEqual(uw.runs(), [])
        self.assertEqual(self.docker.by_name("app-1")[1]["image_id"], IMG_OLD)

    def test_maturity_holds_back_apply(self):
        t = self.ready_in_apply_mode()
        self.watch.run_once(t - 2 * DAY)
        self.assertEqual(self.executor.starts, [], "not mature yet")
        self.watch.run_once(t)
        self.assertEqual([s[0] for s in self.executor.starts], ["apply"])

    def test_green_apply(self):
        t = self.ready_in_apply_mode()
        self.watch.run_once(t)
        action, rid, args = self.executor.starts[0]
        self.assertEqual(args, ["/srv/stacks/p", "stack", "app", "/srv/stacks/p/compose.yml",
                                "%s/probe/app" % self.reg.host, "1.0", D_NEW, IMG_OLD])
        self.assertEqual(uw.get_run(rid)["phase"], "verifying")
        self.assertEqual(uw.state(self.item(), t), "verifying")
        self.watch.run_once(t + 30)
        self.assertEqual(uw.get_run(rid)["phase"], "verifying", "the settle time is not over")
        self.watch.run_once(t + 61)
        run = uw.get_run(rid)
        self.assertEqual(run["phase"], "done", run)
        self.assertTrue(run["after"]["image_ok"])
        self.assertEqual(run["before"]["health"], "healthy")
        it = self.item()
        self.assertEqual((it["active_run"], it["candidate_digest"], it["force_check"]), (None, None, 1))
        self.watch.run_once(t + 120)
        self.assertEqual(self.item()["check_state"], "current")
        kinds = [e["kind"] for e in events.since(0) if e["kind"].startswith("update_watch")]
        self.assertEqual(kinds, ["update_watch.candidate", "update_watch.applying", "update_watch.applied"])
        acts = [a["action"] for a in audit.recent()]
        self.assertIn("update_watch.apply", acts)
        self.assertIn("update_watch.applied", acts)
        self.assertEqual(len(self.executor.starts), 1)

    def test_red_after_rolls_back_and_blocks_the_digest(self):
        t = self.ready_in_apply_mode()
        self.executor.after_health = "unhealthy"
        self.watch.run_once(t)
        rid = self.executor.starts[0][1]
        self.watch.run_once(t + 61)
        self.assertEqual([s[0] for s in self.executor.starts], ["apply", "rollback"])
        self.assertEqual(self.executor.starts[1][2][-1], IMG_OLD, "rollback to the old image id")
        self.assertEqual(uw.get_run(rid)["phase"], "rolling_back")
        self.watch.run_once(t + 120)
        run = uw.get_run(rid)
        self.assertEqual(run["phase"], "rolled_back")
        self.assertIn("health", run["reasons"][0])
        self.assertEqual(self.docker.by_name("app-1")[1]["image_id"], IMG_OLD)
        it = self.item()
        self.assertEqual(it["blocked_digest"], D_NEW)
        self.assertEqual(uw.state(it, t + 200), "blocked")
        for k in range(3):
            self.watch.run_once(t + 300 + k * DAY)
        self.assertEqual(len(self.executor.starts), 2, "a rolled-back digest is never applied again")
        self.assertIn("update_watch.rolled_back", [e["kind"] for e in events.since(0)])

    def test_error_rate_and_probe_are_red(self):
        t = self.ready_in_apply_mode()
        uw.set_item(self.item()["id"], {"probe": "http://app:80/health"}, "admin")
        self.watch.run_once(t)
        self.probes["http://app:80/health"] = False
        self.watch.run_once(t + 61)
        run = uw.runs(1)[0]
        self.assertIn("HTTP probe fails after the update", run["reasons"])
        # error rate on its own
        self.watch.run_once(t + 120)
        self.publish(D_NEWER)
        uw.request_check()
        self.probes.clear()
        self.watch.run_once(t + 180)
        uw.set_item(self.item()["id"], {"maturity_days": 0, "probe": ""}, "admin")
        orig = self.docker.recreate

        def noisy(name, image_id, health="healthy", status="running", restarts=0):
            new = orig(name, image_id, health, status, restarts)
            if image_id != IMG_OLD:
                self.docker.conts[new]["logs"] = [(t + 200 + i, "ERROR boom %d" % i) for i in range(40)]
            return new

        self.docker.recreate = noisy
        self.watch.run_once(t + 190)
        self.watch.run_once(t + 260)
        self.assertTrue(any("error rate" in r for r in uw.runs(1)[0]["reasons"]), uw.runs(1)[0])

    def test_early_red_when_the_container_stops(self):
        t = self.ready_in_apply_mode()
        self.executor.after_status, self.executor.after_health = "exited", None
        self.watch.run_once(t)
        self.watch.run_once(t + 5)
        self.assertEqual([s[0] for s in self.executor.starts], ["apply", "rollback"], "no wait for the settle time")
        self.assertIn("stopped", uw.runs(1)[0]["reasons"][0])

    def test_failed_apply_changes_nothing_and_waits(self):
        t = self.ready_in_apply_mode()
        self.executor.apply_code = "not_mounted"
        self.watch.run_once(t)
        run = uw.runs(1)[0]
        self.assertEqual(run["phase"], "failed")
        self.assertIn("not_mounted", run["detail"])
        self.assertEqual([s[0] for s in self.executor.starts], ["apply"], "nothing to roll back")
        self.watch.run_once(t + 60)
        self.assertEqual(len(self.executor.starts), 1, "retried only after the retry time")
        self.watch.run_once(t + uw.RETRY_FAILED_S + 61)
        self.assertEqual(len(self.executor.starts), 2)

    def test_restore_failed_is_reported(self):
        t = self.ready_in_apply_mode()
        self.executor.apply_code = "restore_failed"
        self.watch.run_once(t)
        self.assertEqual(uw.runs(1)[0]["phase"], "rollback_failed")
        self.assertEqual(self.item()["blocked_digest"], D_NEW)
        self.assertIn("update_watch.rollback_failed", [e["kind"] for e in events.since(0)])

    def test_lost_executor_rolls_back(self):
        t = self.ready_in_apply_mode()
        self.executor.report = False
        self.watch.run_once(t)
        self.watch.run_once(t + 60)
        self.assertEqual(len(self.executor.starts), 1)
        self.executor.report = True
        self.watch.run_once(t + uw.EXEC_TIMEOUT_S + 61)
        self.assertEqual([s[0] for s in self.executor.starts], ["apply", "rollback"])

    def test_window_updater_busy_and_missing_updater(self):
        t = self.ready_in_apply_mode()
        uw.set_item(self.item()["id"], {"window": "02:00-03:00"}, "admin")
        lt = time.localtime(t)
        noon = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, 12, 0, 0, 0, 0, -1))
        self.watch.run_once(noon)
        self.assertEqual(self.executor.starts, [], "outside the window")
        uw.set_item(self.item()["id"], {"window": ""}, "admin")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_UPDATE_WATCH_WINDOW": "always"}):
            with open(os.path.join(self.t, "update-state.json"), "w") as f:
                json.dump({"phase": "install"}, f)
            self.watch.run_once(noon + 60)
            self.assertEqual(self.executor.starts, [], "the own updater installs")
            os.remove(os.path.join(self.t, "update-state.json"))
            self.executor.up = False
            self.watch.run_once(noon + 120)
            self.assertEqual(self.executor.starts, [])
            self.assertIn("updater container is not running", self.item()["detail"])
            self.executor.up = True
            self.watch.run_once(noon + 180)
            self.assertEqual(len(self.executor.starts), 1)

    def test_container_that_lost_its_label_is_never_touched(self):
        t = self.ready_in_apply_mode()
        cid, c = self.docker.by_name("app-1")
        c["labels"].pop("aiwerkstatt.watch")
        self.watch.run_once(t)
        self.assertEqual(self.item()["present"], 0)
        self.assertEqual(self.executor.starts, [])


class Actions(WatchBase):
    """U3: hold, skip a version, apply now, and the fields the Updates view shows."""

    def candidate(self, mode=None):
        """An opted-in app with a candidate that has not matured yet; returns (item id, time of the check)."""
        self.add_app()
        self.watch.run_once(self.t0)
        iid = self.item()["id"]
        if mode:
            uw.set_item(iid, {"mode": mode}, "admin")
        self.publish(D_NEW)
        uw.request_check(iid)
        self.watch.run_once(self.t0 + 60)
        return iid, self.t0 + 60

    def test_apply_now_skips_maturity_window_and_mode(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_UPDATE_WATCH_WINDOW": "sat 01:00-02:00"}):
            iid, t = self.candidate()                      # observe mode, not mature, outside the window
            self.assertEqual(uw.state(self.item(), t), "maturing")
            uw.request_apply_now(iid, "admin", D_NEW, now=t)
            self.assertTrue(uw.view(t)[0]["apply_now"]["pending"])
            self.watch.run_once(t + 1)
            self.assertEqual([s[0] for s in self.executor.starts], ["apply"])
            it = self.item()
            self.assertIsNone(it["apply_now_digest"], "one request, one run")
            self.assertIn("update_watch.apply_now", [a["action"] for a in audit.recent()])
            self.watch.run_once(t + 100)
            self.assertEqual(uw.runs()[0]["phase"], "done")
            self.assertEqual(self.item()["mode"], "observe", "apply now does not switch the mode")

    def test_apply_now_is_bound_to_the_digest_the_person_saw(self):
        iid, t = self.candidate()
        uw.request_apply_now(iid, "admin", D_NEW, now=t)
        self.publish(D_NEWER)                              # the tag moves before the worker starts
        uw.request_check(iid)
        self.watch.run_once(t + 10)
        self.assertEqual(self.executor.starts, [])
        self.assertIsNone(self.item()["apply_now_digest"], "a stale request is dropped")
        with self.assertRaises(uw.WatchError):
            uw.request_apply_now(iid, "admin", D_NEW, now=t + 11)   # the person looked at the old one

    def test_apply_now_lapses_and_waits_for_a_busy_updater(self):
        iid, t = self.candidate()
        uw.request_apply_now(iid, "admin", None, now=t)
        with mock.patch.object(uw, "own_updater_busy", lambda: True):
            self.watch.run_once(t + 5)
        self.assertEqual(self.executor.starts, [])
        self.assertIsNotNone(self.item()["apply_now_digest"], "kept while the updater is busy")
        self.watch.run_once(t + uw.APPLY_NOW_TTL_S + 10)
        self.assertEqual(self.executor.starts, [], "an old request never starts a surprise update")

    def test_apply_now_refusals(self):
        iid, t = self.candidate()
        uw.hold_item(iid, True, None, "admin")
        with self.assertRaisesRegex(uw.WatchError, "hold"):
            uw.request_apply_now(iid, "admin", None, now=t)
        uw.hold_item(iid, False, None, "admin")
        uw.skip_item(iid, True, "admin")
        with self.assertRaisesRegex(uw.WatchError, "skipped"):
            uw.request_apply_now(iid, "admin", None, now=t)
        uw.skip_item(iid, False, "admin")
        with mock.patch.object(uw.register, "is_off", lambda n: True):
            with self.assertRaisesRegex(uw.WatchError, "kill switch"):
                uw.request_apply_now(iid, "admin", None, now=t)
        uw.request_apply_now(iid, "admin", None, now=t)    # now it works
        with self.assertRaises(uw.WatchError):
            uw.request_apply_now("nope", "admin")

    def test_apply_now_never_for_the_own_stack_or_without_candidate(self):
        self.docker.add("aiwerkstatt-web", "ghcr.io/o/aiwerkstatt:1", IMG_OLD, [D_OLD], project="aiwerkstatt",
                        service="web", labels={})
        self.add_app()
        self.watch.run_once(self.t0)
        own = next(i for i in uw.items() if i["kind"] == "own")
        for fn in (lambda: uw.request_apply_now(own["id"], "admin"), lambda: uw.hold_item(own["id"], True, None, "a"),
                   lambda: uw.skip_item(own["id"], True, "a"), lambda: uw.request_apply_now(self.item()["id"], "a")):
            with self.assertRaises(uw.WatchError):
                fn()

    def test_hold_keeps_automatic_apply_back_until_released_or_over(self):
        t = self.ready_in_apply_mode()
        iid = self.item()["id"]
        uw.hold_item(iid, True, 2, "admin", now=t)
        self.assertEqual(uw.state(self.item(), t), "held")
        v = uw.view(t)[0]
        self.assertTrue(v["hold"]["on"])
        self.assertEqual(v["hold"]["by"], "admin")
        self.watch.run_once(t)
        self.assertEqual(self.executor.starts, [], "held: no automatic apply")
        uw.hold_item(iid, False, None, "admin")
        self.assertEqual(uw.state(self.item(), t), "ready")
        uw.hold_item(iid, True, 1, "admin", now=t)         # one day
        self.watch.run_once(t + 2 * DAY)                   # the hold is over by itself
        self.assertEqual([s[0] for s in self.executor.starts], ["apply"])

    def test_hold_checks_its_input(self):
        iid, t = self.candidate()
        for bad in (0, -1, 1000, "x"):
            with self.assertRaises(uw.WatchError):
                uw.hold_item(iid, True, bad, "admin")
        self.assertEqual(self.item()["held"], 0)

    def test_skip_one_version_and_a_new_digest_ends_the_skip(self):
        t = self.ready_in_apply_mode()
        iid = self.item()["id"]
        uw.skip_item(iid, True, "admin")
        self.assertEqual(uw.state(self.item(), t), "skipped")
        self.assertTrue(uw.view(t)[0]["skipped"])
        self.watch.run_once(t)
        self.assertEqual(self.executor.starts, [])
        self.publish(D_NEWER)                              # the next version is not skipped
        uw.request_check(iid)
        self.watch.run_once(t + 10)
        self.assertEqual(uw.state(self.item(), t + 10), "maturing")
        self.assertFalse(uw.view(t + 10)[0]["skipped"])
        uw.skip_item(iid, True, "admin")
        uw.skip_item(iid, False, "admin")                  # taken back
        self.assertEqual(uw.state(self.item(), t + 10), "maturing")
        with self.assertRaises(uw.WatchError):
            uw.skip_item("nope", True, "admin")

    def test_skip_the_newer_tag_when_there_is_no_candidate(self):
        self.add_app()
        self.reg.tags["probe/app"] = ["1.0", "1.1"]
        self.watch.run_once(self.t0)
        iid = self.item()["id"]
        uw.request_check(iid)
        self.watch.run_once(self.t0 + 60)
        self.assertEqual(self.item()["newer_tag"], "1.1")
        uw.skip_item(iid, True, "admin")
        self.assertTrue(uw.view(self.t0 + 61)[0]["skipped_tag"])
        uw.skip_item(iid, False, "admin")
        self.assertFalse(uw.view(self.t0 + 61)[0]["skipped_tag"])
        with self.assertRaisesRegex(uw.WatchError, "no newer version"):
            self.reg.tags["probe/app"] = ["1.0"]
            uw.request_check(iid)
            self.watch.run_once(self.t0 + 120)
            uw.skip_item(iid, True, "admin")

    def test_view_carries_the_last_run_and_the_washed_protocol(self):
        t = self.ready_in_apply_mode()
        self.watch.run_once(t)
        self.watch.run_once(t + 100)
        v = uw.view(t + 100)[0]
        lr = v["last_run"]
        self.assertEqual((lr["phase"], lr["from_digest"], lr["to_digest"]), ("done", D_OLD, D_NEW))
        self.assertEqual(lr["before"]["health"], "healthy")
        self.assertTrue(lr["after"]["image_ok"])
        p = uw.run_protocol(lr["id"])
        self.assertEqual([x["kind"] for x in p["steps"]], ["applying", "applied"])
        self.assertIsNone(uw.run_protocol("nothex"))
        self.assertIsNone(uw.run_protocol("0" * 16))

    def test_protocol_is_washed(self):
        t = self.ready_in_apply_mode()
        self.executor.apply_code = "pull_failed"
        leak = "ghp_" + "A1b2C3d4" * 5                    # assembled at run time: never a literal credential
        with mock.patch.object(self.executor, "start", lambda a, r, args: (self.executor.results.__setitem__(
                r, "pull_failed %d denied for token %s" % (int(time.time()), leak)) or None)):
            self.watch.run_once(t)
        run = uw.runs()[0]
        p = uw.run_protocol(run["id"])
        text = json.dumps(p) + json.dumps(uw.view(t)[0])
        self.assertNotIn(leak, text)
        self.assertIn("redacted", text)


class KillSwitch(WatchBase):
    def test_kill_switch_stops_everything(self):
        t = self.ready_in_apply_mode()
        register.set_off(uw.NAME, True, actor="test")
        reads = self.docker.reads
        self.assertIn("kill switch", self.watch.run_once(t))
        self.assertEqual(self.docker.reads, reads, "not even the inventory runs")
        self.assertEqual(self.executor.starts, [])
        register.set_off(uw.NAME, False, actor="test")
        self.watch.run_once(t)
        self.assertEqual(len(self.executor.starts), 1)
        self.executor.after_health = "unhealthy"

    def test_kill_switch_during_verification(self):
        t = self.ready_in_apply_mode()
        self.executor.after_health = "unhealthy"
        self.watch.run_once(t)
        register.set_off(uw.NAME, True, actor="test")
        self.watch.run_once(t + 120)
        self.assertEqual([s[0] for s in self.executor.starts], ["apply"], "the kill switch stops the rollback too")
        register.set_off(uw.NAME, False, actor="test")
        self.watch.run_once(t + 180)
        self.assertEqual([s[0] for s in self.executor.starts], ["apply", "rollback"])

    def test_worker_job_reports_off(self):
        register.set_off(uw.NAME, True, actor="test")
        w = worker.Worker(jobs=[j for j in worker.default_jobs() if j.name == uw.NAME])
        self.assertEqual(w.tick(self.t0), {uw.NAME: "off"})


class Switched(FreshStore):
    env = {}

    def test_master_off_does_nothing(self):
        d = FakeDocker()
        w = uw.UpdateWatch(d, FakeExecutor(d))
        self.assertEqual(w.run_once(), "area switch is off")
        self.assertEqual(d.reads, 0)
        self.assertFalse(os.path.exists(self.path), "no database while switched off")

    def test_area_off_does_nothing(self):
        d = FakeDocker()
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "on", "AIWERKSTATT_FIRM_UPDATE_WATCH": "off"}):
            self.assertEqual(uw.UpdateWatch(d, FakeExecutor(d)).run_once(), "area switch is off")
            w = worker.Worker(jobs=[j for j in worker.default_jobs() if j.name == uw.NAME])
            self.assertEqual(w.tick(), {uw.NAME: "off"})
        self.assertEqual(d.reads, 0)


# ---------------------------------------------------------------- executor script

SCRIPT = os.path.join(ROOT, "scripts", "watch-apply.sh")


class Script(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="aiw-watch-sh-")
        self.addCleanup(shutil.rmtree, self.t, True)
        self.work = os.path.join(self.t, "update", "watch")
        self.proj = os.path.join(self.t, "stacks", "p")
        os.makedirs(self.proj)
        self.cfg = os.path.join(self.proj, "compose.yml")
        with open(self.cfg, "w") as f:
            f.write("services: {}\n")
        self.log = os.path.join(self.t, "docker.log")
        self.stub = os.path.join(self.t, "docker")
        with open(self.stub, "w") as f:
            f.write('#!/bin/sh\necho "$*" >> "%s"\n'
                    'case "$*" in *"$FAIL_ON"*) [ -n "$FAIL_ON" ] && exit 1 ;; esac\n'
                    'case "$*" in *"$FAIL_ONCE"*) if [ -n "$FAIL_ONCE" ] && [ ! -e "%s.once" ]; then : > "%s.once"; exit 1; fi ;; esac\n'
                    'exit 0\n' % (self.log, self.log, self.log))
        os.chmod(self.stub, stat.S_IRWXU)

    def run_sh(self, *args, **env):
        e = dict(os.environ, WATCH_WORK=self.work, DOCKER_BIN=self.stub, FAIL_ON="", FAIL_ONCE="")
        e.update(env)
        return subprocess.run(["sh", SCRIPT] + list(args), env=e, capture_output=True, text=True, timeout=60)

    def calls(self):
        try:
            with open(self.log) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def result(self, rid):
        with open(os.path.join(self.work, rid + ".result")) as f:
            return f.read().split(" ", 2)

    def apply_args(self, rid="abcdef12", cfg=None):
        return ["apply", rid, self.proj, "stack", "app", cfg or self.cfg, "127.0.0.1:5000/probe/app", "1.0", D_NEW, IMG_OLD]

    def test_apply(self):
        r = self.run_sh(*self.apply_args())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.result("abcdef12")[0], "ok")
        c = self.calls()
        self.assertEqual(c[0], "pull 127.0.0.1:5000/probe/app@" + D_NEW)
        self.assertEqual(c[1], "tag 127.0.0.1:5000/probe/app@%s 127.0.0.1:5000/probe/app:1.0" % D_NEW)
        self.assertEqual(c[2], "compose -p stack --project-directory %s -f %s up -d --no-deps --force-recreate "
                               "--pull never app" % (self.proj, self.cfg))
        self.assertEqual(len(c), 3)
        self.assertFalse(os.path.exists(os.path.join(self.work, "lock")), "the lock is released")

    def test_invalid_arguments_run_nothing(self):
        bad = [
            self.apply_args(rid="UPPER"),
            ["apply", "abcdef12", "relative/dir", "stack", "app", self.cfg, "r/a", "1", D_NEW, IMG_OLD],
            ["apply", "abcdef12", self.proj + "/../x", "stack", "app", self.cfg, "r/a", "1", D_NEW, IMG_OLD],
            ["apply", "abcdef12", self.proj, "Stack;rm", "app", self.cfg, "r/a", "1", D_NEW, IMG_OLD],
            ["apply", "abcdef12", self.proj, "stack", "app", self.cfg + " -f /etc/x", "r/a", "1", D_NEW, IMG_OLD],
            ["apply", "abcdef12", self.proj, "stack", "app", self.cfg, "-r/a", "1", D_NEW, IMG_OLD],
            ["apply", "abcdef12", self.proj, "stack", "app", self.cfg, "r/a", "1", "sha256:xyz", IMG_OLD],
            ["apply", "abcdef12", self.proj, "stack", "app", self.cfg, "r/a", "1", D_NEW],
            ["delete", "abcdef12", self.proj],
        ]
        for args in bad:
            r = self.run_sh(*args)
            self.assertNotEqual(r.returncode, 0, args)
        self.assertEqual(self.calls(), [], "no docker call for any invalid argument")

    def test_not_mounted(self):
        r = self.run_sh(*self.apply_args(cfg=self.cfg + ",/nowhere/compose.override.yml"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.result("abcdef12")[0], "not_mounted")
        self.assertEqual(self.calls(), [])

    def test_busy_while_the_own_updater_runs(self):
        os.makedirs(os.path.join(self.t, "update", "lock"))
        self.run_sh(*self.apply_args())
        self.assertEqual(self.result("abcdef12")[0], "busy")
        self.assertEqual(self.calls(), [])

    def test_pull_failure_changes_nothing(self):
        self.run_sh(*self.apply_args(), FAIL_ON="pull")
        self.assertEqual(self.result("abcdef12")[0], "pull_failed")
        self.assertEqual(len(self.calls()), 1)

    def test_recreate_failure_restores_the_old_image(self):
        self.run_sh(*self.apply_args(), FAIL_ONCE="compose")
        self.assertEqual(self.result("abcdef12")[0], "recreate_failed")
        c = self.calls()
        self.assertEqual(c[3], "tag %s 127.0.0.1:5000/probe/app:1.0" % IMG_OLD)
        self.assertTrue(c[4].startswith("compose -p stack"))

    def test_restore_failed(self):
        self.run_sh(*self.apply_args(), FAIL_ON="compose")
        self.assertEqual(self.result("abcdef12")[0], "restore_failed")

    def test_rollback(self):
        r = self.run_sh("rollback", "fedcba98", self.proj, "stack", "app", self.cfg, "127.0.0.1:5000/probe/app", "1.0",
                        IMG_OLD)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.result("fedcba98")[0], "ok")
        c = self.calls()
        self.assertEqual(c[0], "image inspect " + IMG_OLD)
        self.assertEqual(c[1], "tag %s 127.0.0.1:5000/probe/app:1.0" % IMG_OLD)
        self.assertIn("--pull never app", c[2])

    def test_rollback_without_old_image(self):
        self.run_sh("rollback", "fedcba98", self.proj, "stack", "app", self.cfg, "r/a", "1", IMG_OLD,
                    FAIL_ON="image inspect")
        self.assertEqual(self.result("fedcba98")[0], "rollback_impossible")
        self.assertEqual(len(self.calls()), 1)


# ---------------------------------------------------------------- API

class Api(FreshStore):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.admin = wk.app.test_client()
        cls.admin_name = [u for u in appstore.list_users() if u["role"] == "admin"][0]["name"]
        with cls.admin.session_transaction() as s:
            s["user"] = cls.admin_name
        if not appstore.get_user("watch-member"):
            appstore.add_user("watch-member", "482917", role="member")
        cls.member = wk.app.test_client()
        with cls.member.session_transaction() as s:
            s["user"] = "watch-member"
        cls.anon = wk.app.test_client()
        names = {t["name"] for t in appstore.api_token_list()}
        for name in ("watch-coord", "watch-restricted"):
            if name in names:
                appstore.api_token_delete(name)
        cls.coord = appstore.api_token_create("watch-coord", "coordinator")
        cls.restricted = appstore.api_token_create("watch-restricted")

    def setUp(self):
        super().setUp()
        self.secrets = {}
        for name, fn in (("get_secret", lambda k, default=None: self.secrets.get(k, default)),
                         ("set_secret", lambda k, v: self.secrets.__setitem__(k, v)),
                         ("delete_secret", lambda k: self.secrets.pop(k, None))):
            q = mock.patch.object(wk.store, name, fn)
            q.start()
            self.addCleanup(q.stop)
        q = mock.patch.object(uw, "credentials", lambda: {
            k[len(uw.SECRET_PREFIX):]: (json.loads(v)["username"], json.loads(v)["token"])
            for k, v in self.secrets.items() if k.startswith(uw.SECRET_PREFIX)})
        q.start()
        self.addCleanup(q.stop)

    def bearer(self, tok):
        return {"Authorization": "Bearer " + tok}

    def seed(self):
        now = time.time()
        with store.tx() as c:
            c.execute("INSERT INTO watch_items (id, key, kind, name, project, service, working_dir, config_files, "
                      "image_ref, image_id, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      ("i1", "compose:stack/app", "project", "app-1", "stack", "app", "/srv/p", "/srv/p/c.yml",
                       "ghcr.io/o/app:1", IMG_OLD, now, now))
            c.execute("INSERT INTO watch_items (id, key, kind, name, image_ref, created, updated) VALUES "
                      "(?,?,?,?,?,?,?)", ("i2", "container:solo", "label", "solo", "nginx:1", now, now))

    def test_switch_off_is_404_and_creates_nothing(self):
        urls = (("get", "/api/firm/update-watch"), ("patch", "/api/firm/update-watch/items/i1"),
                ("post", "/api/firm/update-watch/check"), ("post", "/api/firm/update-watch/projects"),
                ("delete", "/api/firm/update-watch/projects/x"),
                ("put", "/api/firm/update-watch/registries/ghcr.io/secret"),
                ("post", "/api/firm/update-watch/items/i1/apply-now"), ("post", "/api/firm/update-watch/items/i1/hold"),
                ("post", "/api/firm/update-watch/items/i1/skip"), ("get", "/api/firm/update-watch/runs/" + "0" * 16))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            for c, h in ((self.admin, {}), (self.member, {}), (self.anon, {}), (self.anon, self.bearer(self.coord))):
                for m, u in urls:
                    self.assertEqual(getattr(c, m)(u, json={}, headers=h).status_code, 404, u)
        self.assertFalse(os.path.exists(self.path))
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_UPDATE_WATCH": "off"}):
            self.assertEqual(self.admin.get("/api/firm/update-watch").status_code, 404)
            me = self.admin.get("/api/me").get_json()
            f = {x["key"]: x["enabled"] for x in me["firm"]["features"]}
            self.assertFalse(f["update_watch"])

    def test_roles(self):
        self.seed()
        self.assertEqual(self.anon.get("/api/firm/update-watch").status_code, 401)
        self.assertEqual(self.member.get("/api/firm/update-watch").status_code, 403)
        self.assertEqual(self.anon.get("/api/firm/update-watch", headers=self.bearer(self.coord)).status_code, 200,
                         "a coordinator may read")
        self.assertEqual(self.anon.get("/api/firm/update-watch", headers=self.bearer(self.restricted)).status_code, 401)
        for m, u in (("patch", "/api/firm/update-watch/items/i1"), ("post", "/api/firm/update-watch/check"),
                     ("post", "/api/firm/update-watch/projects"), ("delete", "/api/firm/update-watch/projects/x"),
                     ("put", "/api/firm/update-watch/registries/ghcr.io/secret"),
                     ("delete", "/api/firm/update-watch/registries/ghcr.io/secret"),
                     ("post", "/api/firm/update-watch/items/i1/apply-now"), ("post", "/api/firm/update-watch/items/i1/hold"),
                     ("post", "/api/firm/update-watch/items/i1/skip")):
            self.assertEqual(getattr(self.member, m)(u, json={}).status_code, 403, u)
            self.assertEqual(getattr(self.anon, m)(u, json={}).status_code, 401, u)
            self.assertIn(getattr(self.anon, m)(u, json={"mode": "apply"}, headers=self.bearer(self.coord)).status_code,
                          (401, 403), "a coordinator never changes the watch: " + u)
        self.assertEqual(uw.get_item("i1")["mode"], "observe")

    def test_admin_settings(self):
        self.seed()
        d = self.admin.get("/api/firm/update-watch").get_json()
        self.assertEqual({i["id"] for i in d["items"]}, {"i1", "i2"})
        self.assertEqual(d["own"]["managed_by"], "updater")
        self.assertEqual(d["defaults"]["maturity_days"], 3)
        self.assertFalse(d["kill_switch"])
        r = self.admin.patch("/api/firm/update-watch/items/i1", json={"mode": "apply", "window": "sat 01:00-03:00",
                                                                      "probe": "http://app:80/"})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["item"]["settings"]["mode"], "apply")
        r = self.admin.patch("/api/firm/update-watch/items/i2", json={"mode": "apply"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("docker compose", r.get_json()["error"])
        self.assertEqual(self.admin.patch("/api/firm/update-watch/items/i1", json={"window": "lunch"}).status_code, 400)
        self.assertEqual(self.admin.patch("/api/firm/update-watch/items/nope", json={"mode": "apply"}).status_code, 404)
        self.assertEqual(self.admin.post("/api/firm/update-watch/check", json={"item": "i1"}).get_json()["requested"], 1)
        self.assertEqual(self.admin.post("/api/firm/update-watch/check", json={"item": "nope"}).status_code, 404)
        r = self.admin.post("/api/firm/update-watch/projects", json={"project": "media"})
        self.assertEqual(r.get_json()["projects"][0]["project"], "media")
        self.assertEqual(self.admin.post("/api/firm/update-watch/projects", json={"project": "aiwerkstatt"}).status_code, 400)
        self.assertEqual(self.admin.delete("/api/firm/update-watch/projects/media").status_code, 200)
        self.assertEqual(self.admin.delete("/api/firm/update-watch/projects/media").status_code, 404)
        self.assertIn("update_watch.settings", [a["action"] for a in audit.recent()])

    def test_item_actions(self):
        self.seed()
        now = time.time()
        with store.tx() as c:
            c.execute("UPDATE watch_items SET present=1, check_state='update', candidate_digest=?, candidate_seen=? "
                      "WHERE id='i1'", (D_NEW, now))
        base = "/api/firm/update-watch/items/%s/"
        r = self.admin.post(base % "i1" + "hold", json={"days": 3})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["item"]["state"], "held")
        self.assertEqual(self.admin.post(base % "i1" + "apply-now", json={}).status_code, 400)
        self.assertEqual(self.admin.post(base % "i1" + "hold", json={"hold": False}).get_json()["item"]["state"],
                         "maturing")
        r = self.admin.post(base % "i1" + "apply-now", json={"digest": D_NEWER})
        self.assertEqual(r.status_code, 400)
        self.assertIn("changed", r.get_json()["error"])
        r = self.admin.post(base % "i1" + "apply-now", json={"digest": D_NEW})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertTrue(r.get_json()["item"]["apply_now"]["pending"])
        self.assertEqual(self.admin.post(base % "i1" + "skip", json={}).status_code, 200)
        self.assertEqual(self.admin.get("/api/firm/update-watch").get_json()["items"][0]["state"], "skipped")
        self.assertEqual(self.admin.post(base % "nope" + "skip", json={}).status_code, 404)
        self.assertEqual(self.admin.post(base % "i2" + "hold", json={"days": 0}).status_code, 400)
        acts = [a["action"] for a in audit.recent()]
        for a in ("update_watch.apply_now", "update_watch.hold", "update_watch.skip"):
            self.assertIn(a, acts)

    def test_run_protocol_route(self):
        self.seed()
        rid = "ab" * 8
        with store.tx() as c:
            c.execute("INSERT INTO watch_runs (id, item_id, key, phase, started, phase_at, image_ref, detail) VALUES "
                      "(?,?,?,?,?,?,?,?)", (rid, "i1", "compose:stack/app", "done", 1.0, 2.0, "ghcr.io/o/app:1", "ok"))
        r = self.admin.get("/api/firm/update-watch/runs/" + rid)
        self.assertEqual((r.status_code, r.get_json()["phase"]), (200, "done"))
        self.assertEqual(self.anon.get("/api/firm/update-watch/runs/" + rid, headers=self.bearer(self.coord)).status_code, 200)
        self.assertEqual(self.member.get("/api/firm/update-watch/runs/" + rid).status_code, 403)
        self.assertEqual(self.admin.get("/api/firm/update-watch/runs/nothex").status_code, 404)

    def test_registry_credential_is_write_only(self):
        r = self.admin.put("/api/firm/update-watch/registries/ghcr.io/secret",
                           json={"username": "reader", "token": TOKEN_STANDIN})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(TOKEN_STANDIN, r.get_data(as_text=True))
        self.assertEqual(set(r.get_json()), {"ok", "fingerprint"})
        got = self.admin.get("/api/firm/update-watch")
        reg = got.get_json()["registries"][0]
        self.assertEqual((reg["host"], reg["username"], reg["fingerprint"]), ("ghcr.io", "reader", r.get_json()["fingerprint"]))
        body = got.get_data(as_text=True)
        self.assertNotIn(TOKEN_STANDIN, body)
        self.assertNotIn(TOKEN_STANDIN, json.dumps([dict(a) for a in audit.recent()]))
        self.assertEqual(self.admin.put("/api/firm/update-watch/registries/bad host/secret",
                                        json={"username": "u", "token": TOKEN_STANDIN}).status_code, 400)
        self.assertEqual(self.admin.put("/api/firm/update-watch/registries/ghcr.io/secret",
                                        json={"username": "u", "token": "short"}).status_code, 400)
        r = self.admin.delete("/api/firm/update-watch/registries/ghcr.io/secret")
        self.assertEqual(r.get_json()["registries"], [])

    def test_docker_hub_alias(self):
        self.admin.put("/api/firm/update-watch/registries/docker.io/secret",
                       json={"username": "reader", "token": TOKEN_STANDIN})
        self.assertIn(uw.SECRET_PREFIX + registry.DEFAULT_REGISTRY, self.secrets)


class Compose(unittest.TestCase):
    def test_compose_wiring(self):
        with open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8") as f:
            text = f.read()
        firm = text.split("\n  firm:\n", 1)[1].split("\n  dockerproxy:\n", 1)[0]
        self.assertIn("DOCKER_HOST: tcp://dockerproxy:2375", firm)
        self.assertIn("AIWERKSTATT_FIRM_UPDATE_WATCH: ${AIWERKSTATT_FIRM_UPDATE_WATCH:-on}", firm)
        self.assertIn("- dockerproxy", firm)
        proxy = text.split("\n  dockerproxy:\n", 1)[1].split("\n  agent-runner:\n", 1)[0]
        for var in ("DISTRIBUTION", "INFO", "SYSTEM", "SERVICES", "SWARM", "SECRETS", "PLUGINS"):
            self.assertNotIn(var + ":", proxy, "the proxy surface is not widened: " + var)
        web = text.split("\n  web:\n", 1)[1].split("\n  firm:\n", 1)[0]
        self.assertIn("AIWERKSTATT_FIRM_UPDATE_WATCH", web)
        self.assertTrue(os.access(SCRIPT, os.R_OK))


if __name__ == "__main__":
    unittest.main()
