"""Shared setup of the sign-in security tests (entry S1): data directory, switched-on area, a browser-like client.

The backend modules are imported lazily, so whichever test module loads first decides the shared data directory
(same pattern as the other API tests).
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
from urllib.parse import urlsplit
from unittest import mock

_TMP_DATA = tempfile.mkdtemp(prefix="aiw-sec-data-")
_TMP_WS = tempfile.mkdtemp(prefix="aiw-sec-ws-")
os.environ.setdefault("AIWERKSTATT_DATA", _TMP_DATA)
os.environ.setdefault("AIWERKSTATT_WORKSPACES", _TMP_WS)
atexit.register(shutil.rmtree, _TMP_DATA, True)
atexit.register(shutil.rmtree, _TMP_WS, True)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

ON = {"AIWERKSTATT_FIRM": "on", "AIWERKSTATT_FIRM_SECURITY": "on", "AIWERKSTATT_PUBLIC_ORIGIN": "",
      "AIWERKSTATT_RP_ID": "", "AIWERKSTATT_TRUST_PROXY": ""}
OFF = {"AIWERKSTATT_FIRM": "off"}


def _docker_optional():
    """The app builds its container client on import. A test machine can have the SDK without a daemon (the NAS test
    runner): the walk never starts a container, so a client that cannot reach a daemon is replaced by a stand-in."""
    try:
        import docker
    except ImportError:
        return mock.patch.dict(os.environ, {})
    real = docker.from_env

    def from_env(*a, **kw):
        try:
            return real(*a, **kw)
        except docker.errors.DockerException:
            return mock.MagicMock(name="docker-without-daemon")
    return mock.patch.object(docker, "from_env", from_env)


def load():
    """Import the app without changing the environment of the whole test process: other modules in the same run
    (e.g. the update-check switch test) read their variables at import time. Only while ``app`` is imported here for
    the first time are its background threads kept off; the variable is restored right after."""
    try:
        with mock.patch.dict(os.environ, {"AIWERKSTATT_BACKGROUND": os.environ.get("AIWERKSTATT_BACKGROUND", "off")}), \
                _docker_optional():
            import app as wk
            import store
            from firm import auth
    except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
        raise unittest.SkipTest("web dependencies not installed: %s" % e)
    return wk, store, auth


class Browser:
    """A test client that behaves like the page: reads the CSRF cookie, sends it back, runs confirmations."""

    def __init__(self, wk, origin="http://localhost"):
        self.c = wk.app.test_client()
        self.origin = origin

    def cookie(self, name):
        if hasattr(self.c, "get_cookie"):
            # Werkzeug 3 keeps cookies per domain and looks in "localhost" unless told otherwise: ask for the
            # host the page was loaded from (a LAN origin such as box.lan would never be found)
            x = self.c.get_cookie(name, domain=urlsplit(self.origin).hostname or "localhost")
            return x.value if x else None
        for x in self.c.cookie_jar:
            if x.name == name:
                return x.value
        return None

    def headers(self, extra=None, csrf=True):
        h = {"Origin": self.origin}
        if csrf and self.cookie("aiw_csrf"):
            h["X-CSRF-Token"] = self.cookie("aiw_csrf")
        h.update(extra or {})
        return h

    def get(self, path, **kw):
        # the page talks to the address it was loaded from: Host matches Origin (the cross-site check, A1)
        kw.setdefault("base_url", self.origin)
        return self.c.get(path, headers=self.headers(kw.pop("headers", None)), **kw)

    def send(self, method, path, body=None, headers=None, csrf=True):
        if self.cookie("aiw_csrf") is None:
            self.get("/api/me")
        data = body if isinstance(body, str) else (json.dumps(body) if body is not None else "")
        return self.c.open(path, method=method, data=data, content_type="application/json",
                           headers=self.headers(headers, csrf), base_url=self.origin)

    def post(self, path, body=None, **kw):
        return self.send("POST", path, body, **kw)

    def delete(self, path, body=None, **kw):
        return self.send("DELETE", path, body, **kw)

    def login(self, name, pin=None, password=None):
        self.get("/api/me")
        body = {"name": name}
        if password is not None:
            body["password"] = password
        else:
            body["pin"] = pin
        return self.post("/api/login", body)

    def confirm(self, method, path, body, how=None):
        """Run begin + finish; ``how`` = dict with the factor fields (default: secret 1234)."""
        data = body if isinstance(body, str) else (json.dumps(body) if body is not None else "")
        r = self.post("/api/confirm/begin", {"method": method, "path": path, "body": data})
        assert r.status_code == 200, (r.status_code, r.get_json())
        cid = r.get_json()["id"]
        f = self.post("/api/confirm/finish", dict({"id": cid}, **(how or {"method": "secret", "secret": "1234"})))
        return r.get_json(), f

    def confirmed(self, method, path, body=None, how=None):
        """The request with a fresh confirmation, as the page does it."""
        _, f = self.confirm(method, path, body, how)
        assert f.status_code == 200, (f.status_code, f.get_json())
        return self.send(method, path, body, headers={"X-Confirm": f.get_json()["token"]})


class SecurityCase(unittest.TestCase):
    env = ON

    @classmethod
    def setUpClass(cls):
        cls.wk, cls.store, cls.auth = load()

    def setUp(self):
        p = mock.patch.dict(os.environ, self.env)
        p.start()
        self.addCleanup(p.stop)
        self.auth.reset_brakes()

    def user(self, role="member", pin="1234", prefix="u"):
        """A fresh user with a unique name."""
        name = "%s-%s" % (prefix, self.id().rsplit(".", 1)[-1][-24:].replace("_", "-"))
        n, i = name, 1
        while self.store.get_user(n):
            i += 1
            n = "%s-%d" % (name, i)
        self.store.add_user(n, pin, role=role, allow_guest=True)
        return n

    def browser(self, name=None, pin="1234", origin="http://localhost"):
        b = Browser(self.wk, origin)
        if name:
            r = b.login(name, pin)
            assert r.status_code == 200, (r.status_code, r.get_json())
        return b
