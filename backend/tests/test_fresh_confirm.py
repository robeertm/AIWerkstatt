"""Fresh confirmation for critical writes, CSRF, cookie flags, and the switched-off app (entry S1).

Run: cd backend && python3 -m unittest tests.test_fresh_confirm
"""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from security_base import OFF, SecurityCase   # noqa: E402
from virtual_authenticator import VirtualPasskey   # noqa: E402

SLOTS = "/api/pool/slots"


class FreshConfirm(SecurityCase):
    def setUp(self):
        super().setUp()
        self.admin = self.user("admin", prefix="fc")
        self.b = self.browser(self.admin)
        self.slots = self.b.get(SLOTS).get_json()
        self.body = json.dumps({"active": self.slots.get("active", 1)})

    def test_critical_write_without_confirmation_is_refused(self):
        r = self.b.post(SLOTS, self.body)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["purpose"], "settings")
        self.assertTrue(r.get_json()["confirm_required"])

    def test_confirmed_once(self):
        _, f = self.b.confirm("POST", SLOTS, self.body)
        token = f.get_json()["token"]
        self.assertLessEqual(f.get_json()["expires_in"], 120)
        r = self.b.post(SLOTS, self.body, headers={"X-Confirm": token})
        self.assertEqual(r.status_code, 200, r.get_json())
        r = self.b.post(SLOTS, self.body, headers={"X-Confirm": token})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["reason"], "used")

    def test_expired(self):
        _, f = self.b.confirm("POST", SLOTS, self.body)
        real = time.time
        with mock.patch.object(self.auth, "_now", lambda: real() + 121):
            r = self.b.post(SLOTS, self.body, headers={"X-Confirm": f.get_json()["token"]})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["reason"], "expired")

    def test_finish_after_expiry_is_refused(self):
        begin, _ = self.b.confirm("POST", SLOTS, self.body)
        real = time.time
        with mock.patch.object(self.auth, "_now", lambda: real() + 121):
            r = self.b.post("/api/confirm/begin", {"method": "POST", "path": SLOTS, "body": self.body})
            f = self.b.post("/api/confirm/finish", {"id": r.get_json()["id"], "method": "secret", "secret": "1234"})
            self.assertEqual(f.status_code, 200)
        with mock.patch.object(self.auth, "_now", lambda: real() + 250):
            f = self.b.post("/api/confirm/finish", {"id": begin["id"], "method": "secret", "secret": "1234"})
        self.assertEqual(f.status_code, 403)

    def test_foreign_body(self):
        _, f = self.b.confirm("POST", SLOTS, self.body)
        other = json.dumps({"active": self.slots.get("active", 1), "note": "another body"})
        r = self.b.post(SLOTS, other, headers={"X-Confirm": f.get_json()["token"]})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["reason"], "other body")

    def test_other_route_same_purpose(self):
        _, f = self.b.confirm("POST", SLOTS, self.body)
        r = self.b.post("/api/quota", self.body, headers={"X-Confirm": f.get_json()["token"]})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["reason"], "other request")

    def test_other_user_cannot_use_the_token(self):
        _, f = self.b.confirm("POST", SLOTS, self.body)
        other = self.browser(self.user("admin", prefix="fc-o"))
        r = other.post(SLOTS, self.body, headers={"X-Confirm": f.get_json()["token"]})
        self.assertEqual(r.status_code, 403)

    def test_wrong_secret_and_attempt_limit(self):
        r = self.b.post("/api/confirm/begin", {"method": "POST", "path": SLOTS, "body": self.body})
        cid = r.get_json()["id"]
        for _ in range(5):
            f = self.b.post("/api/confirm/finish", {"id": cid, "method": "secret", "secret": "0000"})
            self.assertIn(f.status_code, (403, 429))
        self.auth.reset_brakes()
        f = self.b.post("/api/confirm/finish", {"id": cid, "method": "secret", "secret": "1234"})
        self.assertEqual(f.status_code, 403, "a confirmation request has five tries")

    def test_begin_only_for_critical_routes(self):
        for method, path in (("POST", "/api/projects"), ("GET", SLOTS), ("POST", "/api/nowhere"),
                             ("POST", "https://elsewhere/api/pool/slots"), ("POST", SLOTS + "?x=1")):
            r = self.b.post("/api/confirm/begin", {"method": method, "path": path, "body": ""})
            self.assertEqual(r.status_code, 400, (method, path))

    def test_begin_refuses_what_the_role_cannot_do(self):
        m = self.browser(self.user("member", prefix="fc-m"))
        r = m.post("/api/confirm/begin", {"method": "POST", "path": SLOTS, "body": self.body})
        self.assertEqual(r.status_code, 403)

    def test_with_a_second_factor_the_pin_is_not_enough(self):
        name = self.user("admin", prefix="fc-2f")
        b = self.browser(name)
        key = VirtualPasskey()
        opts = b.post("/api/me/factors/passkey/begin").get_json()
        self.assertEqual(b.post("/api/me/factors/passkey/finish", {"credential": key.create(opts)}).status_code, 200)
        begin, f = b.confirm("POST", SLOTS, self.body, {"method": "secret", "secret": "1234"})
        self.assertEqual(f.status_code, 400)
        self.assertIn("passkey", begin["methods"])
        r = b.post("/api/confirm/begin", {"method": "POST", "path": SLOTS, "body": self.body}).get_json()
        f = b.post("/api/confirm/finish", {"id": r["id"], "method": "passkey", "credential": key.get(r["passkey"])})
        self.assertEqual(f.status_code, 200, f.get_json())
        self.assertEqual(b.post(SLOTS, self.body, headers={"X-Confirm": f.get_json()["token"]}).status_code, 200)

    def test_guest_cannot_confirm_into_a_write(self):
        g = self.browser(self.user("guest", prefix="fc-g"))
        r = g.post("/api/confirm/begin", {"method": "DELETE", "path": "/api/projects/x", "body": ""})
        self.assertEqual(r.status_code, 403)

    def test_used_confirmations_are_in_the_audit_chain(self):
        from firm import audit
        self.b.confirmed("POST", SLOTS, self.body)
        self.assertIn("confirm.used", [x["action"] for x in audit.recent(10)])


class Csrf(SecurityCase):
    def test_unsafe_requests_need_the_token(self):
        b = self.browser(self.user("member", prefix="cs"))
        # a self route without a confirmation of its own (the PIN change needs one since the security review A1)
        r = b.post("/api/me/factors/totp/begin", {}, csrf=False)
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.get_json()["csrf"])
        r = b.post("/api/me/factors/totp/begin", {}, headers={"X-CSRF-Token": "forged"}, csrf=False)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(b.post("/api/me/factors/totp/begin", {}).status_code, 200)

    def test_cookie_and_header_must_both_match_the_session(self):
        b = self.browser(self.user("member", prefix="cs2"))
        tok = b.cookie("aiw_csrf")
        if hasattr(b.c, "delete_cookie"):
            try:
                b.c.delete_cookie("aiw_csrf")
            except TypeError:
                b.c.delete_cookie("localhost", "aiw_csrf")
        else:   # pragma: no cover
            self.skipTest("test client cannot delete cookies")
        r = b.c.post("/api/me/pin", json={"pin": "1234"}, headers={"X-CSRF-Token": tok})
        self.assertEqual(r.status_code, 403, "header alone is not enough")

    def test_service_tokens_are_not_affected(self):
        name = "cs-coord-%d" % id(self)
        tok = self.store.api_token_create(name, "coordinator")
        self.addCleanup(self.store.api_token_delete, name)
        r = self.wk.app.test_client().get("/api/projects", headers={"Authorization": "Bearer " + tok})
        self.assertEqual(r.status_code, 200)
        r = self.wk.app.test_client().post("/api/projects/none/threads", json={"title": "t", "request": "r"},
                                          headers={"Authorization": "Bearer " + tok})
        self.assertNotEqual(r.status_code, 403)

    def test_cookie_flags(self):
        b = self.browser()
        r = b.c.get("/api/me", headers={"Origin": "http://localhost"})
        cookies = " ".join(r.headers.getlist("Set-Cookie"))
        self.assertIn("aiw_csrf=", cookies)
        self.assertIn("SameSite=Strict", cookies)
        self.assertNotIn("HttpOnly; Path=/; SameSite=Strict; aiw", cookies)
        s = self.wk.app.test_client()
        r = s.get("/api/me", headers={"Origin": "https://box.lan:8443"})
        sess = [c for c in r.headers.getlist("Set-Cookie") if c.startswith("session=")][0]
        self.assertIn("Secure", sess)
        self.assertIn("SameSite=Strict", sess)

    def test_sign_in_starts_a_new_session(self):
        name = self.user("member", prefix="cs3")
        b = self.browser()
        b.c.get("/api/me")
        before = b.cookie("aiw_csrf")
        self.assertEqual(b.login(name, "1234").status_code, 200)
        self.assertNotEqual(b.cookie("aiw_csrf"), before)


class SwitchedOff(SecurityCase):
    env = OFF

    def test_new_routes_answer_404(self):
        b = self.browser(self.user("admin", prefix="off"))
        for method, path in (("POST", "/api/confirm/begin"), ("POST", "/api/confirm/finish"),
                             ("POST", "/api/login/second"), ("GET", "/api/me/factors"),
                             ("POST", "/api/me/factors/totp/begin"), ("POST", "/api/me/password"),
                             ("GET", "/api/security/settings"), ("POST", "/api/users/x/role")):
            r = b.c.open(path, method=method, json={})
            self.assertEqual(r.status_code, 404, path)

    def test_old_sign_in_and_writes(self):
        name = self.user("admin", prefix="off2")
        c = self.wk.app.test_client()
        r = c.post("/api/login", json={"name": name, "pin": "1234"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("security", c.get("/api/me").get_json())
        cookies = " ".join(r.headers.getlist("Set-Cookie"))
        self.assertNotIn("aiw_csrf", cookies)
        self.assertIn("SameSite=Lax", cookies)
        body = c.get(SLOTS).get_json()
        self.assertEqual(c.post(SLOTS, json={"active": body.get("active", 1)}).status_code, 200)

    def test_no_factor_is_asked_while_off(self):
        """Factors enrolled while on are not asked while the area is off (switch off = feature off, documented)."""
        name = self.user("member", prefix="off3")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "on", "AIWERKSTATT_FIRM_SECURITY": "on"}):
            b = self.browser(name)
            r = b.post("/api/me/factors/totp/begin")
            code = self.auth.totp_at(self.auth._b32(r.get_json()["secret"]), time.time())
            self.assertEqual(b.post("/api/me/factors/totp/finish", {"code": code}).status_code, 200)
        r = self.wk.app.test_client().post("/api/login", json={"name": name, "pin": "1234"})
        self.assertIn("user", r.get_json())


class TlsProfile(unittest.TestCase):
    ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

    def test_sidecar_is_opt_in_and_has_no_docker_access(self):
        text = open(os.path.join(self.ROOT, "docker-compose.yml"), encoding="utf-8").read()
        block = text.split("\n  tls:\n", 1)[1].split("\nnetworks:", 1)[0]
        self.assertIn('profiles: ["tls"]', block)
        self.assertNotIn("docker.sock", block)
        self.assertNotIn("- data:/data", block)   # never the app data volume (its own tls-data only)
        self.assertIn("./tls/Caddyfile:/etc/caddy/Caddyfile:ro", block)
        caddy = open(os.path.join(self.ROOT, "tls", "Caddyfile"), encoding="utf-8").read()
        self.assertIn("reverse_proxy web:8095", caddy)
        self.assertIn("tls {$AIWERKSTATT_TLS:internal}", caddy)
        self.assertIn("admin off", caddy)
        ignore = open(os.path.join(self.ROOT, "tls", "certs", ".gitignore"), encoding="utf-8").read().split()
        self.assertEqual(ignore[0], "*", "own keys in tls/certs are never committed")


if __name__ == "__main__":
    unittest.main()
