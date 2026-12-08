"""Second factor: TOTP (RFC 6238), passkeys (own WebAuthn check), recovery codes, password, brakes (entry S1).

Run: cd backend && python3 -m unittest tests.test_second_factor
"""
import hashlib
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from security_base import SecurityCase, load   # noqa: E402
from virtual_authenticator import VirtualPasskey, _der_int, cbor, ed25519_keypair, ed25519_sign, es256_sign   # noqa: E402

from firm import webauthn as wa   # noqa: E402

PHRASE = " ".join(("a", "long", "pass" + "phrase"))   # test value, built at runtime (no literal for the leak scan)
BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


# ---------------------------------------------------------------- pure crypto and encodings

class Crypto(unittest.TestCase):
    def test_rfc8032_ed25519_vectors(self):
        vectors = [
            ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
             "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5"
             "f0595bbe24655141438e7a100b"),
            ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
             "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eae"
             "b4302aeeb00d291612bb0c00"),
        ]
        for pub, msg, sig in vectors:
            pub, msg, sig = bytes.fromhex(pub), bytes.fromhex(msg), bytes.fromhex(sig)
            self.assertTrue(wa.verify_ed25519(pub, msg, sig))
            self.assertFalse(wa.verify_ed25519(pub, msg + b"\x00", sig))
            bad = bytearray(sig)
            bad[10] ^= 1
            self.assertFalse(wa.verify_ed25519(pub, msg, bytes(bad)))

    def test_rfc8032_key_derivation_matches(self):
        seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        self.assertEqual(ed25519_keypair(seed)[3].hex(),
                         "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        self.assertEqual(ed25519_sign(seed, b"").hex()[:32], "e5564300c360ac729086e2cc806e828a")

    def test_ed25519_rejects_non_canonical_s(self):
        pub = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        sig = bytearray.fromhex("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc6"
                                "1e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
        s = int.from_bytes(sig[32:], "little") + wa._EL       # same point, s >= L
        self.assertFalse(wa.verify_ed25519(pub, b"", bytes(sig[:32]) + s.to_bytes(32, "little")))

    def test_es256_sign_verify_and_tamper(self):
        d = 0x1234567890ABCDEF1234567890ABCDEF1234567890ABCDEF1234567890ABCDEF
        x, y = wa.ec_mul(d, wa._G)
        xb, yb = x.to_bytes(32, "big"), y.to_bytes(32, "big")
        sig = es256_sign(d, b"hello")
        self.assertTrue(wa.verify_es256(xb, yb, b"hello", sig))
        self.assertFalse(wa.verify_es256(xb, yb, b"hellO", sig))
        r, s = wa.der_signature(sig)
        # the other valid s (n - s) is fine for ECDSA, but r = 0 / s >= n never
        for bad in ((0, s), (r, wa._N), (r, 0)):
            body = _der_int(bad[0]) + _der_int(bad[1])
            self.assertFalse(wa.verify_es256(xb, yb, b"hello", b"\x30" + bytes([len(body)]) + body))

    def test_es256_rejects_point_off_curve(self):
        d = 7
        x, y = wa.ec_mul(d, wa._G)
        sig = es256_sign(d, b"m")
        self.assertFalse(wa.verify_es256(x.to_bytes(32, "big"), (y + 1).to_bytes(32, "big"), b"m", sig))

    def test_der_parser_is_strict(self):
        for bad in (b"", b"\x30\x00", b"\x30\x06\x02\x01\x01\x02\x01\x01\x00",   # trailing byte
                    b"\x30\x07\x02\x02\x00\x01\x02\x01\x01",                       # needless leading zero
                    b"\x30\x06\x02\x01\x81\x02\x01\x01"):                          # negative
            with self.assertRaises(wa.WebAuthnError):
                wa.der_signature(bad)

    def test_cross_check_with_a_reference_library_when_installed(self):
        try:
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.asymmetric import ec
        except ImportError:
            self.skipTest("reference library not installed")
        k = ec.generate_private_key(ec.SECP256R1())
        n = k.public_key().public_numbers()
        sig = k.sign(b"payload", ec.ECDSA(hashes.SHA256()))
        self.assertTrue(wa.verify_es256(n.x.to_bytes(32, "big"), n.y.to_bytes(32, "big"), b"payload", sig))

    def test_cbor_subset(self):
        obj = {"fmt": "none", "attStmt": {}, "authData": b"\x01\x02", 1: -7, -2: [True, False, None, 300, 70000]}
        val, rest = wa.cbor_decode(cbor(obj))
        self.assertEqual(rest, b"")
        self.assertEqual(val, obj)
        with self.assertRaises(wa.WebAuthnError):
            wa.cbor_decode(b"\x5f")          # indefinite length: not accepted
        with self.assertRaises(wa.WebAuthnError):
            wa.cbor_decode(b"\x42\x01")      # truncated

    def test_origin_rules(self):
        self.assertTrue(wa.origin_ok("https://box.lan:8443", "box.lan", ()))
        self.assertTrue(wa.origin_ok("http://localhost:8095", "localhost", ()))
        self.assertFalse(wa.origin_ok("http://box.lan:8095", "box.lan", ()))          # plain http on the LAN
        self.assertFalse(wa.origin_ok("https://evil.example", "box.lan", ()))
        self.assertFalse(wa.origin_ok("https://box.lan.evil.example", "box.lan", ()))
        self.assertTrue(wa.origin_ok("https://a.box.lan", "box.lan", ()))
        self.assertFalse(wa.origin_ok("https://box.lan:8443", "box.lan", ("https://other:1",)))


class Totp(unittest.TestCase):
    def setUp(self):
        _, _, self.auth = load()

    def test_rfc6238_sha1_vectors(self):
        key = b"12345678901234567890"
        for ts, code in ((59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"),
                         (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")):
            self.assertEqual(self.auth.totp_at(key, ts, digits=8), code)

    def test_window_and_replay(self):
        import base64
        secret = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
        key = b"12345678901234567890"
        now = 1_700_000_000
        cur = self.auth.totp_at(key, now)
        prev = self.auth.totp_at(key, now - 30)
        nxt = self.auth.totp_at(key, now + 30)
        old = self.auth.totp_at(key, now - 60)
        step = now // 30
        self.assertEqual(self.auth.totp_match(secret, cur, 0, now), step)
        self.assertEqual(self.auth.totp_match(secret, prev, 0, now), step - 1)
        self.assertEqual(self.auth.totp_match(secret, nxt, 0, now), step + 1)
        self.assertIsNone(self.auth.totp_match(secret, old, 0, now))            # outside the window
        self.assertIsNone(self.auth.totp_match(secret, cur, step, now))         # used already
        self.assertIsNone(self.auth.totp_match(secret, "12345", 0, now))
        self.assertIsNone(self.auth.totp_match(secret, "abcdef", 0, now))


# ---------------------------------------------------------------- through the API

class SecondFactorApi(SecurityCase):
    def clock(self, offset):
        """Move the security clock (TOTP steps, expiries) by ``offset`` seconds."""
        # frozen at the moment of the call: a clock that keeps running can cross a 30 s TOTP step
        # between two lines of a test and turn a "used already" code into a fresh one
        frozen = time.time() + offset
        p = mock.patch.object(self.auth, "_now", lambda: frozen)
        p.start()
        self.addCleanup(p.stop)

    def enrol_totp(self, b, name):
        r = b.post("/api/me/factors/totp/begin")
        self.assertEqual(r.status_code, 200, r.get_json())
        secret = r.get_json()["secret"]
        self.assertTrue(r.get_json()["uri"].startswith("otpauth://totp/"))
        code = self.auth.totp_at(self.auth._b32(secret), self.auth._now())
        f = b.post("/api/me/factors/totp/finish", {"code": code})
        self.assertEqual(f.status_code, 200, f.get_json())
        return secret, f.get_json()["recovery_codes"]

    def code(self, secret, offset=0):
        return self.auth.totp_at(self.auth._b32(secret), self.auth._now() + offset)

    def test_totp_enrolment_and_two_step_sign_in(self):
        name = self.user()
        b = self.browser(name)
        secret, codes = self.enrol_totp(b, name)
        self.assertEqual(len(codes), 10)
        self.assertTrue(b.get("/api/me").get_json()["security"]["factors"]["totp"])
        n = self.browser()
        r = n.login(name, "1234")
        self.assertEqual(r.status_code, 200)
        sf = r.get_json()["second_factor"]
        self.assertIn("totp", sf["methods"])
        self.assertIsNone(sf["passkey"])
        self.assertFalse(n.get("/api/me").get_json()["logged_in"], "not signed in before the second factor")
        self.assertEqual(n.post("/api/login/second", {"method": "totp", "code": "000000"}).status_code, 401)
        self.clock(30)   # the enrolment used the current step
        r = n.post("/api/login/second", {"method": "totp", "code": self.code(secret)})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertTrue(n.get("/api/me").get_json()["logged_in"])
        # the same code a second time: refused (each step once)
        m = self.browser()
        m.login(name, "1234")
        self.assertEqual(m.post("/api/login/second", {"method": "totp", "code": self.code(secret)}).status_code, 401)

    def test_pending_sign_in_expires(self):
        name = self.user()
        secret, _ = self.enrol_totp(self.browser(name), name)
        n = self.browser()
        n.login(name, "1234")
        with n.c.session_transaction() as s:
            s["pending"]["at"] = time.time() - 600
            s.modified = True
        self.clock(30)
        r = n.post("/api/login/second", {"method": "totp", "code": self.code(secret)})
        self.assertEqual(r.status_code, 401)
        self.assertTrue(r.get_json().get("need_login"))

    def test_recovery_code_once(self):
        name = self.user()
        _, codes = self.enrol_totp(self.browser(name), name)
        n = self.browser()
        n.login(name, "1234")
        self.assertEqual(n.post("/api/login/second", {"method": "recovery", "code": codes[0].upper()}).status_code, 200)
        m = self.browser()
        m.login(name, "1234")
        self.assertEqual(m.post("/api/login/second", {"method": "recovery", "code": codes[0]}).status_code, 401)
        self.assertEqual(self.auth.recovery_left(name), 9)

    def test_passkey_es256_and_ed25519(self):
        for alg in (wa.ALG_ES256, wa.ALG_EDDSA):
            with self.subTest(alg=alg):
                name = self.user(prefix="pk%d" % -alg)
                b = self.browser(name)
                key = VirtualPasskey(alg)
                opts = b.post("/api/me/factors/passkey/begin").get_json()
                self.assertEqual(opts["publicKey"]["rp"]["id"], "localhost")
                self.assertEqual([p["alg"] for p in opts["publicKey"]["pubKeyCredParams"]], [-7, -8])
                r = b.post("/api/me/factors/passkey/finish", {"credential": key.create(opts), "label": "Desk key"})
                self.assertEqual(r.status_code, 200, r.get_json())
                self.assertEqual(len(r.get_json()["recovery_codes"]), 10)
                n = self.browser()
                sf = n.login(name, "1234").get_json()["second_factor"]
                self.assertIn("passkey", sf["methods"])
                self.assertEqual(sf["passkey"]["publicKey"]["allowCredentials"][0]["id"], key.id)
                r = n.post("/api/login/second", {"method": "passkey", "credential": key.get(sf["passkey"])})
                self.assertEqual(r.status_code, 200, r.get_json())
                pk = b.get("/api/me/factors").get_json()["passkeys"]
                self.assertEqual(pk[0]["label"], "Desk key")
                self.assertTrue(pk[0]["last_used"])

    def _passkey_user(self, **kw):
        name = self.user(prefix="pkx")
        b = self.browser(name)
        key = VirtualPasskey(**kw)
        opts = b.post("/api/me/factors/passkey/begin").get_json()
        self.assertEqual(b.post("/api/me/factors/passkey/finish", {"credential": key.create(opts)}).status_code, 200)
        return name, key

    def _second(self, name):
        n = self.browser()
        return n, n.login(name, "1234").get_json()["second_factor"]["passkey"]

    def test_passkey_refusals(self):
        name, key = self._passkey_user()
        cases = {
            "wrong origin": dict(origin="https://evil.example"),
            "wrong relying party": dict(rp_id="evil.example"),
            "no user presence": dict(flags=0x00),
            "bad signature": dict(tamper=True),
        }
        for label, kw in cases.items():
            with self.subTest(label):
                n, opts = self._second(name)
                r = n.post("/api/login/second", {"method": "passkey", "credential": key.get(opts, **kw)})
                self.assertEqual(r.status_code, 401, label)
        # a challenge is single use: the same answer twice
        n, opts = self._second(name)
        cred = key.get(opts)
        self.assertEqual(n.post("/api/login/second", {"method": "passkey", "credential": cred}).status_code, 200)
        m, _ = self._second(name)
        self.assertEqual(m.post("/api/login/second", {"method": "passkey", "credential": cred}).status_code, 401)

    def test_passkey_counter_going_backwards_is_refused(self):
        name, key = self._passkey_user()
        n, opts = self._second(name)
        self.assertEqual(n.post("/api/login/second", {"method": "passkey", "credential": key.get(opts)}).status_code,
                         200)
        key.count = 0          # a clone with an old counter
        m, opts = self._second(name)
        self.assertEqual(m.post("/api/login/second", {"method": "passkey", "credential": key.get(opts)}).status_code,
                         401)

    def test_passkeys_without_counter_work(self):
        name, key = self._passkey_user(counter=False)
        for _ in range(2):
            n, opts = self._second(name)
            self.assertEqual(n.post("/api/login/second",
                                    {"method": "passkey", "credential": key.get(opts)}).status_code, 200)

    def test_passkey_needs_a_secure_context(self):
        name = self.user()
        b = self.browser(name, origin="http://box.lan:8095")
        r = b.post("/api/me/factors/passkey/begin")
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.get_json()["insecure_context"])
        self.assertFalse(b.get("/api/me").get_json()["security"]["passkey_possible"])
        self.assertTrue(self.browser(name, origin="https://box.lan:8443").get("/api/me")
                        .get_json()["security"]["passkey_possible"])

    def test_same_passkey_twice_is_refused(self):
        name = self.user()
        b = self.browser(name)
        key = VirtualPasskey()
        opts = b.post("/api/me/factors/passkey/begin").get_json()
        self.assertEqual(b.post("/api/me/factors/passkey/finish", {"credential": key.create(opts)}).status_code, 200)
        opts = b.post("/api/me/factors/passkey/begin").get_json()
        self.assertEqual(opts["publicKey"]["excludeCredentials"][0]["id"], key.id)
        body = json.dumps({"credential": key.create(opts)})
        # a further factor needs a fresh confirmation with the existing one (security review A1)
        self.assertEqual(b.post("/api/me/factors/passkey/finish", body).get_json().get("purpose"), "factors")
        c = b.post("/api/confirm/begin", {"method": "POST", "path": "/api/me/factors/passkey/finish", "body": body})
        self.assertEqual(c.status_code, 200, c.get_json())
        c = c.get_json()
        f = b.post("/api/confirm/finish", {"id": c["id"], "method": "passkey", "credential": key.get(c["passkey"])})
        self.assertEqual(f.status_code, 200, f.get_json())
        r = b.post("/api/me/factors/passkey/finish", body, headers={"X-Confirm": f.get_json()["token"]})
        self.assertEqual(r.status_code, 400, r.get_json())

    def test_removing_factors_needs_confirmation_and_clears_recovery(self):
        name = self.user()
        b = self.browser(name)
        secret, _ = self.enrol_totp(b, name)
        r = b.delete("/api/me/factors/totp")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["purpose"], "factors")
        self.clock(30)
        r = b.confirmed("DELETE", "/api/me/factors/totp", None, {"method": "totp", "code": self.code(secret)})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.auth.recovery_left(name), 0, "no factor, no recovery codes")
        self.assertEqual(self.browser().login(name, "1234").get_json().get("user", {}).get("name"), name)

    def test_password_replaces_the_pin(self):
        name = self.user()
        b = self.browser(name)
        self.assertEqual(b.confirmed("POST", "/api/me/password", {"password": "short"}).status_code, 400)
        self.assertEqual(b.confirmed("POST", "/api/me/password", {"password": PHRASE}).status_code, 200)
        self.assertTrue(b.get("/api/me").get_json()["security"]["password_set"])
        self.assertEqual(self.browser().login(name, "1234").status_code, 401, "PIN no longer signs in")
        self.assertEqual(self.browser().login(name, password=PHRASE).status_code, 200)
        # confirmation now takes the password
        _, f = b.confirm("DELETE", "/api/me/password", None, {"method": "secret", "secret": "1234"})
        self.assertEqual(f.status_code, 403)
        r = b.confirmed("DELETE", "/api/me/password", None, {"method": "secret", "secret": PHRASE})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.browser().login(name, "1234").status_code, 200)

    def test_admin_requirement_grace_then_must_enrol(self):
        admin = self.user("admin", prefix="req")
        b = self.browser(admin)
        r = b.confirmed("POST", "/api/security/settings", {"require_admin_2fa": True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.addCleanup(self.auth.set_require_admin_2fa, False, "test")
        sec = b.get("/api/me").get_json()["security"]
        self.assertFalse(sec["must_enroll"])
        self.assertGreater(sec["enroll_deadline"], time.time() + 47 * 3600)
        self.assertEqual(b.get("/api/users").status_code, 200)          # grace period
        self.clock(49 * 3600)
        r = b.get("/api/users")
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.get_json()["must_enroll"])
        self.assertEqual(b.get("/api/me").status_code, 200)             # own account still works
        secret, _ = self.enrol_totp(b, admin)
        self.assertEqual(b.get("/api/users").status_code, 200)
        # the only factor of an admin cannot be removed while required
        self.clock(49 * 3600 + 30)
        r = b.confirmed("DELETE", "/api/me/factors/totp", None, {"method": "totp", "code": self.code(secret)})
        self.assertEqual(r.status_code, 400)
        # members are not affected
        self.assertEqual(self.browser(self.user("member", prefix="req-m")).get("/api/projects").status_code, 200)

    def test_admin_resets_factors_of_another_user(self):
        admin = self.browser(self.user("admin", prefix="rst-a"))
        name = self.user(prefix="rst-u")
        self.enrol_totp(self.browser(name), name)
        r = admin.confirmed("DELETE", "/api/users/%s/factors" % name)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertFalse(self.auth.has_factor(name))
        self.assertIn("user", self.browser().login(name, "1234").get_json())

    def test_cli_reset_for_the_last_admin(self):
        name = self.user("admin", prefix="cli")
        self.enrol_totp(self.browser(name), name)
        # the CLI must open exactly the database this process uses: other test modules in the same run may point
        # the environment or the company store elsewhere, so hand the data directory over explicitly
        from firm import store as firm_store
        db = os.path.abspath(firm_store.db_path())
        self.assertEqual(os.path.basename(db), "engine.db")
        env = dict(os.environ, PYTHONPATH=BACKEND, AIWERKSTATT_DATA=os.path.dirname(db))
        out = subprocess.run([sys.executable, "-m", "firm.auth", "reset-factors", name], cwd=BACKEND, env=env,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse(self.auth.has_factor(name))

    def test_removed_user_leaves_no_factor_behind(self):
        admin = self.browser(self.user("admin", prefix="del-a"))
        name = self.user(prefix="del-u")
        self.enrol_totp(self.browser(name), name)
        self.assertEqual(admin.confirmed("DELETE", "/api/users/" + name).status_code, 200)
        self.store.add_user(name, "1234")
        self.assertFalse(self.auth.has_factor(name))
        self.assertIn("user", self.browser().login(name, "1234").get_json())

    # ---- brakes

    def test_failed_sign_ins_are_braked_per_name(self):
        name = self.user()
        b = self.browser()
        for _ in range(8):
            self.assertEqual(b.login(name, "9999").status_code, 401)
        r = b.login(name, "1234")
        self.assertEqual(r.status_code, 429)
        self.assertTrue(int(r.headers["Retry-After"]) > 0)
        self.auth.reset_brakes()
        self.assertEqual(b.login(name, "1234").status_code, 200)

    def test_failed_sign_ins_are_braked_per_address(self):
        b = self.browser()
        for i in range(20):
            b.login("nobody-%d" % i, "9999")
        self.assertEqual(b.login(self.user(), "1234").status_code, 429)

    def test_second_factor_codes_are_braked(self):
        name = self.user()
        secret, _ = self.enrol_totp(self.browser(name), name)
        n = self.browser()
        n.login(name, "1234")
        for _ in range(6):
            self.assertEqual(n.post("/api/login/second", {"method": "totp", "code": "000000"}).status_code, 401)
        self.clock(30)
        self.assertEqual(n.post("/api/login/second", {"method": "totp", "code": self.code(secret)}).status_code, 429)

    def test_audit_lines_without_secrets(self):
        from firm import audit
        name = self.user(prefix="aud")
        secret, codes = self.enrol_totp(self.browser(name), name)
        self.browser().login(name, "0000")
        lines = audit.recent(50)
        text = json.dumps(lines)
        self.assertIn("auth.factor_added", text)
        self.assertIn("auth.login_failed", text)
        self.assertNotIn(secret, text)
        self.assertNotIn(codes[0], text)
        self.assertTrue(audit.verify()["ok"])


if __name__ == "__main__":
    unittest.main()
