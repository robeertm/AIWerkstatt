"""A software passkey for tests: makes WebAuthn registration and assertion responses like a browser would.

ES256 (P-256) and Ed25519 keys, signed with the curve arithmetic of ``firm.webauthn`` plus the signing halves that
only tests need. Never use this for anything real (random nonces from ``secrets``, no hardening).
"""
import hashlib
import json
import secrets
import struct

from firm import webauthn as wa


# ---------------------------------------------------------------- CBOR encoder (subset)

def cbor(v):
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
        raise ValueError(n)
    if v is True:
        return b"\xf5"
    if v is False:
        return b"\xf4"
    if v is None:
        return b"\xf6"
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes):
        return head(2, len(v)) + v
    if isinstance(v, str):
        b = v.encode("utf-8")
        return head(3, len(b)) + b
    if isinstance(v, list):
        return head(4, len(v)) + b"".join(cbor(x) for x in v)
    if isinstance(v, dict):
        return head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())
    raise TypeError(type(v))


# ---------------------------------------------------------------- signing halves

_N = wa._N


def _der_int(n):
    b = n.to_bytes((n.bit_length() + 7) // 8 or 1, "big")
    if b[0] & 0x80:
        b = b"\x00" + b
    return b"\x02" + bytes([len(b)]) + b


def es256_sign(d, msg):
    z = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    while True:
        k = secrets.randbelow(_N - 1) + 1
        r = wa.ec_mul(k, wa._G)[0] % _N
        s = pow(k, -1, _N) * (z + r * d) % _N
        if r and s:
            body = _der_int(r) + _der_int(s)
            return b"\x30" + bytes([len(body)]) + body


def ed25519_keypair(seed=None):
    seed = seed or secrets.token_bytes(32)
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return seed, a, h[32:], wa.ed_encode(wa.ed_mul(a, wa.ED_BASE))


def ed25519_sign(seed, msg):
    _, a, prefix, pub = ed25519_keypair(seed)
    r = wa.ed_hash(prefix + msg)
    big_r = wa.ed_encode(wa.ed_mul(r, wa.ED_BASE))
    s = (r + wa.ed_hash(big_r + pub + msg) * a) % wa._EL
    return big_r + s.to_bytes(32, "little")


# ---------------------------------------------------------------- the authenticator

class VirtualPasskey:
    def __init__(self, alg=wa.ALG_ES256, origin="http://localhost:8095", rp_id="localhost", counter=True):
        self.alg, self.origin, self.rp_id = alg, origin, rp_id
        self.credential_id = secrets.token_bytes(16)
        self.count = 0
        self.counter = counter
        if alg == wa.ALG_ES256:
            self.d = secrets.randbelow(_N - 1) + 1
            x, y = wa.ec_mul(self.d, wa._G)
            self.cose = {1: 2, 3: -7, -1: 1, -2: x.to_bytes(32, "big"), -3: y.to_bytes(32, "big")}
        else:
            self.seed = secrets.token_bytes(32)
            pub = ed25519_keypair(self.seed)[3]
            self.cose = {1: 1, 3: -8, -1: 6, -2: pub}

    @property
    def id(self):
        return wa.b64u(self.credential_id)

    def _sign(self, msg):
        return es256_sign(self.d, msg) if self.alg == wa.ALG_ES256 else ed25519_sign(self.seed, msg)

    def _client(self, kind, challenge, origin=None):
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin or self.origin,
                           "crossOrigin": False}).encode("utf-8")

    def _auth_data(self, rp_id, flags, attested=False):
        if self.counter:
            self.count += 1
        ad = hashlib.sha256(rp_id.encode("utf-8")).digest() + bytes([flags]) + struct.pack(">I", self.count)
        if attested:
            ad += b"\x00" * 16 + struct.pack(">H", len(self.credential_id)) + self.credential_id + cbor(self.cose)
        return ad

    def create(self, options, origin=None, rp_id=None, flags=0x45):
        pk = options.get("publicKey", options)
        cd = self._client("webauthn.create", pk["challenge"], origin)
        ad = self._auth_data(rp_id or self.rp_id, flags, attested=True)
        att = cbor({"fmt": "none", "attStmt": {}, "authData": ad})
        return {"id": self.id, "rawId": self.id, "type": "public-key",
                "response": {"clientDataJSON": wa.b64u(cd), "attestationObject": wa.b64u(att)}}

    def get(self, options, origin=None, rp_id=None, flags=0x05, tamper=False):
        pk = options.get("publicKey", options)
        cd = self._client("webauthn.get", pk["challenge"], origin)
        ad = self._auth_data(rp_id or self.rp_id, flags)
        sig = self._sign(ad + hashlib.sha256(cd).digest())
        if tamper:
            sig = sig[:-1] + bytes([sig[-1] ^ 1])
        return {"id": self.id, "rawId": self.id, "type": "public-key",
                "response": {"clientDataJSON": wa.b64u(cd), "authenticatorData": wa.b64u(ad),
                             "signature": wa.b64u(sig), "userHandle": None}}
