"""Slim WebAuthn (passkey) verification, standard library only.

Why our own: the only parts a relying party needs are a CBOR subset, COSE keys, two signature checks (ES256 on P-256,
Ed25519) and the WebAuthn rules around them. A full library would pull a native crypto stack into the image for that.
Everything here only VERIFIES public-key signatures; no secret key is ever handled, so timing side channels do not
matter. Attestation statements are not evaluated (we ask for ``attestation: "none"``).

Checked on registration: type ``webauthn.create``, challenge, origin, relying party id hash, user present flag,
attested credential data, algorithm ES256 (-7) or EdDSA (-8) with a valid key on the curve.
Checked on assertion: type ``webauthn.get``, challenge, origin, relying party id hash of the stored credential, user
present flag, the signature over ``authenticatorData || SHA-256(clientDataJSON)`` and the signature counter (a counter
that does not grow while both values are non-zero is refused: cloned authenticator).
"""
import base64
import hashlib
import json
import struct

ALG_ES256 = -7
ALG_EDDSA = -8
ALGS = (ALG_ES256, ALG_EDDSA)

FLAG_UP = 0x01
FLAG_UV = 0x04
FLAG_AT = 0x40
FLAG_ED = 0x80


class WebAuthnError(ValueError):
    """The response is not acceptable; the message is safe to show (no secrets)."""


# ---------------------------------------------------------------- base64url

def b64u(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64u(text):
    if not isinstance(text, str) or len(text) > 65536:
        raise WebAuthnError("bad encoding")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError):
        raise WebAuthnError("bad encoding")


# ---------------------------------------------------------------- CBOR (subset: ints, bytes, text, arrays, maps, simple)

def cbor_decode(data):
    """Decode one CBOR item. Returns (value, rest)."""
    return _cbor_item(memoryview(bytes(data)), 0, 0)


def _cbor_len(buf, pos, info):
    if info < 24:
        return info, pos
    sizes = {24: 1, 25: 2, 26: 4, 27: 8}
    if info not in sizes:
        raise WebAuthnError("unsupported CBOR length")
    n = sizes[info]
    if pos + n > len(buf):
        raise WebAuthnError("truncated CBOR")
    return int.from_bytes(buf[pos:pos + n], "big"), pos + n


def _cbor_item(buf, pos, depth):
    if depth > 16:
        raise WebAuthnError("CBOR nested too deep")
    if pos >= len(buf):
        raise WebAuthnError("truncated CBOR")
    first = buf[pos]
    major, info = first >> 5, first & 0x1F
    pos += 1
    if major == 7:
        simple = {20: False, 21: True, 22: None}
        if info in simple:
            return simple[info], bytes(buf[pos:])
        raise WebAuthnError("unsupported CBOR simple value")
    val, pos = _cbor_len(buf, pos, info)
    if major == 0:
        return val, bytes(buf[pos:])
    if major == 1:
        return -1 - val, bytes(buf[pos:])
    if major in (2, 3):
        if pos + val > len(buf):
            raise WebAuthnError("truncated CBOR")
        raw = bytes(buf[pos:pos + val])
        rest = bytes(buf[pos + val:])
        if major == 3:
            try:
                return raw.decode("utf-8"), rest
            except UnicodeDecodeError:
                raise WebAuthnError("bad CBOR text")
        return raw, rest
    if major == 4:
        if val > 1024:
            raise WebAuthnError("CBOR array too long")
        out, rest = [], bytes(buf[pos:])
        for _ in range(val):
            item, rest = _cbor_item(memoryview(rest), 0, depth + 1)
            out.append(item)
        return out, rest
    if major == 5:
        if val > 1024:
            raise WebAuthnError("CBOR map too long")
        out, rest = {}, bytes(buf[pos:])
        for _ in range(val):
            k, rest = _cbor_item(memoryview(rest), 0, depth + 1)
            v, rest = _cbor_item(memoryview(rest), 0, depth + 1)
            if isinstance(k, (list, dict)):
                raise WebAuthnError("bad CBOR map key")
            out[k] = v
        return out, rest
    raise WebAuthnError("unsupported CBOR type")


# ---------------------------------------------------------------- P-256 / ECDSA verification

_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
      0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _on_curve(pt):
    x, y = pt
    return 0 <= x < _P and 0 <= y < _P and (y * y - (x * x * x + _A * x + _B)) % _P == 0


def _ec_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    (x1, y1), (x2, y2) = p1, p2
    if x1 == x2:
        if (y1 + y2) % _P == 0:
            return None
        lam = (3 * x1 * x1 + _A) * pow(2 * y1, -1, _P) % _P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (lam * lam - x1 - x2) % _P
    return x3, (lam * (x1 - x3) - y1) % _P


def ec_mul(k, pt):
    """Scalar multiplication on P-256 (public values only)."""
    out = None
    while k:
        if k & 1:
            out = _ec_add(out, pt)
        pt = _ec_add(pt, pt)
        k >>= 1
    return out


def der_signature(sig):
    """Parse a DER ECDSA signature strictly into (r, s)."""
    def integer(buf, pos):
        if pos + 2 > len(buf) or buf[pos] != 0x02:
            raise WebAuthnError("bad signature encoding")
        n = buf[pos + 1]
        if n == 0 or n > 33 or pos + 2 + n > len(buf):
            raise WebAuthnError("bad signature encoding")
        raw = buf[pos + 2:pos + 2 + n]
        if raw[0] & 0x80 or (n > 1 and raw[0] == 0 and not raw[1] & 0x80):
            raise WebAuthnError("bad signature encoding")
        return int.from_bytes(raw, "big"), pos + 2 + n
    if len(sig) < 8 or sig[0] != 0x30 or sig[1] != len(sig) - 2:
        raise WebAuthnError("bad signature encoding")
    r, pos = integer(sig, 2)
    s, pos = integer(sig, pos)
    if pos != len(sig):
        raise WebAuthnError("bad signature encoding")
    return r, s


def verify_es256(x, y, message, der_sig):
    """ECDSA P-256 with SHA-256. ``x``/``y`` are the public key coordinates (32 bytes each)."""
    q = (int.from_bytes(x, "big"), int.from_bytes(y, "big"))
    if len(x) != 32 or len(y) != 32 or not _on_curve(q):
        return False
    try:
        r, s = der_signature(der_sig)
    except WebAuthnError:
        return False
    if not (1 <= r < _N and 1 <= s < _N):
        return False
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = pow(s, -1, _N)
    pt = _ec_add(ec_mul(z * w % _N, _G), ec_mul(r * w % _N, q))
    return pt is not None and pt[0] % _N == r


# ---------------------------------------------------------------- Ed25519 verification (RFC 8032, section 5.1.7)

_EP = 2 ** 255 - 19
_ED = -121665 * pow(121666, -1, _EP) % _EP
_EL = 2 ** 252 + 27742317777372353535851937790883648493
_SQRT_M1 = pow(2, (_EP - 1) // 4, _EP)


def _ed_add(p1, p2):
    a = (p1[1] - p1[0]) * (p2[1] - p2[0]) % _EP
    b = (p1[1] + p1[0]) * (p2[1] + p2[0]) % _EP
    c = 2 * p1[3] * p2[3] * _ED % _EP
    d = 2 * p1[2] * p2[2] % _EP
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % _EP, g * h % _EP, f * g % _EP, e * h % _EP


def ed_mul(k, pt):
    out = (0, 1, 1, 0)
    while k:
        if k & 1:
            out = _ed_add(out, pt)
        pt = _ed_add(pt, pt)
        k >>= 1
    return out


def _ed_equal(p1, p2):
    return ((p1[0] * p2[2] - p2[0] * p1[2]) % _EP == 0 and
            (p1[1] * p2[2] - p2[1] * p1[2]) % _EP == 0)


def _ed_x(y, sign):
    if y >= _EP:
        return None
    x2 = (y * y - 1) * pow(_ED * y * y + 1, -1, _EP) % _EP
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_EP + 3) // 8, _EP)
    if (x * x - x2) % _EP:
        x = x * _SQRT_M1 % _EP
    if (x * x - x2) % _EP:
        return None
    if (x & 1) != sign:
        x = _EP - x
    return x


def ed_decode(raw):
    if len(raw) != 32:
        return None
    y = int.from_bytes(raw, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _ed_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _EP)


def ed_encode(pt):
    zi = pow(pt[2], -1, _EP)
    x, y = pt[0] * zi % _EP, pt[1] * zi % _EP
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


_GY = 4 * pow(5, -1, _EP) % _EP
_GX = _ed_x(_GY, 0)
ED_BASE = (_GX, _GY, 1, _GX * _GY % _EP)


def ed_hash(data):
    return int.from_bytes(hashlib.sha512(data).digest(), "little") % _EL


def verify_ed25519(public, message, sig):
    if len(public) != 32 or len(sig) != 64:
        return False
    a = ed_decode(public)
    r = ed_decode(sig[:32])
    if a is None or r is None:
        return False
    s = int.from_bytes(sig[32:], "little")
    if s >= _EL:
        return False
    h = ed_hash(sig[:32] + public + message)
    return _ed_equal(ed_mul(s, ED_BASE), _ed_add(r, ed_mul(h, a)))


# ---------------------------------------------------------------- COSE keys

def cose_key(raw_or_map):
    """Validate a COSE public key and return a JSON-safe dict {alg, x, y?} (base64url)."""
    key = raw_or_map
    if isinstance(key, (bytes, bytearray)):
        key, _ = cbor_decode(key)
    if not isinstance(key, dict):
        raise WebAuthnError("bad public key")
    kty, alg = key.get(1), key.get(3)
    if alg == ALG_ES256 and kty == 2 and key.get(-1) == 1:
        x, y = key.get(-2), key.get(-3)
        if not (isinstance(x, bytes) and isinstance(y, bytes) and len(x) == 32 and len(y) == 32):
            raise WebAuthnError("bad public key")
        if not _on_curve((int.from_bytes(x, "big"), int.from_bytes(y, "big"))):
            raise WebAuthnError("public key not on the curve")
        return {"alg": ALG_ES256, "x": b64u(x), "y": b64u(y)}
    if alg == ALG_EDDSA and kty == 1 and key.get(-1) == 6:
        x = key.get(-2)
        if not (isinstance(x, bytes) and len(x) == 32) or ed_decode(x) is None:
            raise WebAuthnError("bad public key")
        return {"alg": ALG_EDDSA, "x": b64u(x)}
    raise WebAuthnError("unsupported key type (use ES256 or Ed25519)")


def verify_signature(key, message, sig):
    if key.get("alg") == ALG_ES256:
        return verify_es256(unb64u(key["x"]), unb64u(key["y"]), message, sig)
    if key.get("alg") == ALG_EDDSA:
        return verify_ed25519(unb64u(key["x"]), message, sig)
    return False


# ---------------------------------------------------------------- authenticator data, client data

def parse_auth_data(data):
    if len(data) < 37:
        raise WebAuthnError("authenticator data too short")
    out = {"rp_id_hash": data[:32], "flags": data[32], "sign_count": struct.unpack(">I", data[33:37])[0]}
    rest = data[37:]
    if out["flags"] & FLAG_AT:
        if len(rest) < 18:
            raise WebAuthnError("authenticator data too short")
        n = struct.unpack(">H", rest[16:18])[0]
        if n == 0 or n > 1023 or len(rest) < 18 + n:
            raise WebAuthnError("bad credential id")
        out["aaguid"] = rest[:16]
        out["credential_id"] = rest[18:18 + n]
        key, rest = cbor_decode(rest[18 + n:])
        out["public_key"] = key
    if out["flags"] & FLAG_ED:
        _, rest = cbor_decode(rest)
    if rest:
        raise WebAuthnError("trailing bytes in authenticator data")
    return out


def origin_host(origin):
    """Host name of an origin like ``https://host:8443``; None when malformed."""
    if not isinstance(origin, str) or "://" not in origin:
        return None
    scheme, rest = origin.split("://", 1)
    if scheme not in ("http", "https") or not rest or "/" in rest or "@" in rest:
        return None
    if rest.startswith("["):
        return rest.split("]", 1)[0] + "]"
    return rest.split(":", 1)[0].lower()


def is_local(host):
    return host in ("localhost", "127.0.0.1", "[::1]") or (host or "").endswith(".localhost")


def origin_ok(origin, rp_id, allowed):
    """Allowed list wins when set; otherwise https on the relying party host (or a subdomain), or any localhost."""
    if allowed:
        return origin in allowed
    host = origin_host(origin)
    if host is None:
        return False
    if is_local(host):
        return host == rp_id or is_local(rp_id)
    return origin.startswith("https://") and (host == rp_id or host.endswith("." + rp_id))


def _client_data(raw_b64, kind, challenge, rp_id, allowed):
    raw = unb64u(raw_b64)
    try:
        cd = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise WebAuthnError("bad client data")
    if not isinstance(cd, dict) or cd.get("type") != kind:
        raise WebAuthnError("wrong ceremony type")
    if not isinstance(cd.get("challenge"), str) or cd["challenge"] != challenge:
        raise WebAuthnError("challenge does not match")
    if not origin_ok(cd.get("origin"), rp_id, allowed):
        raise WebAuthnError("origin not allowed")
    if cd.get("crossOrigin") is True:
        raise WebAuthnError("cross-origin use not allowed")
    return raw


def _response(cred):
    if not isinstance(cred, dict) or cred.get("type") != "public-key" or not isinstance(cred.get("response"), dict):
        raise WebAuthnError("not a passkey response")
    return cred["response"]


def verify_registration(cred, challenge, rp_id, allowed=()):
    """Check a ``navigator.credentials.create`` result. Returns the credential record to store."""
    resp = _response(cred)
    _client_data(resp.get("clientDataJSON"), "webauthn.create", challenge, rp_id, allowed)
    att, rest = cbor_decode(unb64u(resp.get("attestationObject")))
    if rest or not isinstance(att, dict) or not isinstance(att.get("authData"), bytes):
        raise WebAuthnError("bad attestation object")
    ad = parse_auth_data(att["authData"])
    if ad["rp_id_hash"] != hashlib.sha256(rp_id.encode("utf-8")).digest():
        raise WebAuthnError("relying party does not match")
    if not ad["flags"] & FLAG_UP:
        raise WebAuthnError("user presence missing")
    if "credential_id" not in ad:
        raise WebAuthnError("no credential in the response")
    key = cose_key(ad["public_key"])
    cid = b64u(ad["credential_id"])
    if cred.get("id") not in (None, cid):
        raise WebAuthnError("credential id does not match")
    return {"credential_id": cid, "public_key": key, "sign_count": ad["sign_count"], "rp_id": rp_id,
            "user_verified": bool(ad["flags"] & FLAG_UV)}


def verify_assertion(cred, challenge, stored, allowed=()):
    """Check a ``navigator.credentials.get`` result against a stored credential. Returns the new sign count."""
    resp = _response(cred)
    rp_id = stored["rp_id"]
    cd_raw = _client_data(resp.get("clientDataJSON"), "webauthn.get", challenge, rp_id, allowed)
    ad_raw = unb64u(resp.get("authenticatorData"))
    ad = parse_auth_data(ad_raw)
    if ad["rp_id_hash"] != hashlib.sha256(rp_id.encode("utf-8")).digest():
        raise WebAuthnError("relying party does not match")
    if not ad["flags"] & FLAG_UP:
        raise WebAuthnError("user presence missing")
    sig = unb64u(resp.get("signature"))
    if not verify_signature(stored["public_key"], ad_raw + hashlib.sha256(cd_raw).digest(), sig):
        raise WebAuthnError("signature does not match")
    old, new = int(stored.get("sign_count") or 0), ad["sign_count"]
    if (old or new) and new <= old:
        raise WebAuthnError("signature counter went backwards (cloned key?)")
    return new
