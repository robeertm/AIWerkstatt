"""Encryption at rest for the ``secrets`` table (provider keys, sign-in tokens, forge and registry tokens ...).

Format of a stored value: ``enc:v1:<base64url(nonce || ciphertext || tag)>``

* AES-256-GCM (``cryptography``), a fresh random 96-bit nonce for every write.
* Associated data = the row's key name, so a ciphertext only opens under the row it was written for (copying the
  value of one row into another makes both unreadable instead of handing one secret to another caller).
* The plaintext carries a one-byte type tag: ``s`` = text, ``j`` = JSON (callers that store a dict get a dict back).

The key: 32 random bytes from ``AIWERKSTATT_SECRET_KEY`` (base64 or base64url) if set, otherwise from the key file
``secret.key`` next to the database (``<data>/secret.key``, mode 0600). The file is created on the first write when no
encrypted value exists yet; it is never created over encrypted values and never stored in the database. Only a
fingerprint (HMAC of a fixed label, never the key) is kept in ``meta.secret_key_fp`` so a different key is noticed
before anything is written with it.

Not encrypted (on purpose): rows ``api_token:<name>``. They hold only the SHA-256 digest of a service token plus its
profile, are read by raw SQL on every bearer request, and a digest of a 256-bit random token is not a secret worth a
key (it cannot be turned back into the token). Legacy rows without the prefix are still read as they are (upgrade
window) and encrypted by ``migrate`` at the start of the web process.

A missing or different key never deletes or overwrites anything: reads give the caller's default (the integration
looks "not connected"), writes raise ``SecretKeyError``, and one line on stderr says what to restore.

Command line (never prints a value):  python3 -m secret_box status | rotate | forget-undecryptable --yes
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import threading
import time

PREFIX = "enc:v1:"
ENV = "AIWERKSTATT_SECRET_KEY"
KEY_FILE = "secret.key"
FP_META = "secret_key_fp"
EXEMPT_PREFIXES = ("api_token:",)
_NONCE = 12
_FP_LABEL = b"aiwerkstatt secret key fingerprint v1"

MSG_MISSING = ("Stored secrets cannot be decrypted: the secret key (%s or %s) is missing or different from the one "
               "they were written with. Restore the key file from your backup; nothing was deleted.")
MSG_CRYPTO = ("Stored secrets need the Python package 'cryptography' (see backend/requirements.txt); it is not "
              "installed. Nothing was deleted.")
MSG_ENV = "%s is set but is not a base64 encoded 32-byte key. Nothing was deleted." % ENV


class SecretKeyError(RuntimeError):
    """Secrets cannot be written (or read) with the key at hand. The message is safe to show: it never holds a value
    or key material."""


class CryptoUnavailable(SecretKeyError):
    pass


class Undecryptable(Exception):
    pass


_warned = set()
_warn_lock = threading.Lock()
_cache = {}
_cache_lock = threading.Lock()


def warn_once(msg):
    """One line on stderr per distinct problem and process."""
    with _warn_lock:
        if msg in _warned:
            return
        _warned.add(msg)
    print("[secrets] " + msg, file=sys.stderr, flush=True)


def _aesgcm(key):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:
        raise CryptoUnavailable(MSG_CRYPTO) from e
    return AESGCM(key)


def exempt(name):
    return str(name or "").startswith(EXEMPT_PREFIXES)


def is_sealed(stored):
    return isinstance(stored, str) and stored.startswith(PREFIX)


# ---------------------------------------------------------------- the key

def key_path(data_dir):
    return os.path.join(data_dir, KEY_FILE)


def describe(data_dir):
    return MSG_MISSING % (key_path(data_dir), ENV)


def _decode_key(text):
    t = (text or "").strip()
    pad = "=" * (-len(t) % 4)
    for dec in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            k = dec(t + pad)
        except (ValueError, TypeError):
            continue
        if len(k) == 32:
            return k
    return None


def _encode_key(k):
    return base64.urlsafe_b64encode(k).decode("ascii")


def new_key_text():
    return _encode_key(os.urandom(32))


def _tighten(path):
    try:
        st = os.stat(path)
        if st.st_mode & 0o077:
            os.chmod(path, 0o600)
    except OSError:
        pass


def load_key(data_dir):
    """(key bytes or None, source). Source is "env" or the key file path. Raises SecretKeyError for a malformed env
    value or key file (never silently replaced)."""
    env = os.environ.get(ENV, "").strip()
    if env:
        k = _decode_key(env)
        if k is None:
            raise SecretKeyError(MSG_ENV)
        return k, "env"
    path = key_path(data_dir)
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None, path
    sig = (path, st.st_ino, st.st_mtime_ns, st.st_size)
    with _cache_lock:
        hit = _cache.get(path)
        if hit and hit[0] == sig:
            return hit[1], path
    _tighten(path)
    with open(path, "r", encoding="ascii", errors="replace") as f:
        k = _decode_key(f.read())
    if k is None:
        raise SecretKeyError("The secret key file %s is damaged (not a base64 encoded 32-byte key). Restore it "
                             "from your backup; nothing was deleted." % path)
    with _cache_lock:
        _cache[path] = (sig, k)
    return k, path


def _write_key_file(path, text):
    """Create ``path`` with ``text`` atomically and exclusively (0600). Returns False when it already exists (another
    process won the race; the caller reads that file instead)."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".%s.%d.%s.tmp" % (os.path.basename(path), os.getpid(), os.urandom(4).hex()))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(text + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        try:
            os.link(tmp, path)      # atomic and fails if the name exists: never replaces a key
        except FileExistsError:
            return False
        try:
            dfd = os.open(d, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        return True
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def create_key(data_dir):
    """Create the key file unless it exists; return (key, path)."""
    path = key_path(data_dir)
    _write_key_file(path, new_key_text())
    return load_key(data_dir)


def fingerprint(key):
    return hmac.new(key, _FP_LABEL, hashlib.sha256).hexdigest()[:16]


# ---------------------------------------------------------------- seal / open

def _encode_value(value):
    if isinstance(value, str):
        return b"s" + value.encode("utf-8")
    try:
        return b"j" + json.dumps(value, sort_keys=True).encode("utf-8")
    except (TypeError, ValueError):
        raise TypeError("a secret value must be text or JSON-serialisable") from None


def _decode_value(raw):
    tag, body = raw[:1], raw[1:]
    if tag == b"s":
        return body.decode("utf-8")
    if tag == b"j":
        return json.loads(body.decode("utf-8"))
    raise Undecryptable("unknown value type")


def seal(key, name, value):
    nonce = os.urandom(_NONCE)
    ct = _aesgcm(key).encrypt(nonce, _encode_value(value), str(name).encode("utf-8"))
    return PREFIX + base64.urlsafe_b64encode(nonce + ct).decode("ascii").rstrip("=")


def open_sealed(key, name, stored):
    aes = _aesgcm(key)
    from cryptography.exceptions import InvalidTag   # the package is there: _aesgcm imported it
    body = stored[len(PREFIX):]
    try:
        blob = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except (ValueError, TypeError):
        raise Undecryptable("malformed") from None
    if len(blob) < _NONCE + 16:
        raise Undecryptable("too short")
    try:
        raw = aes.decrypt(blob[:_NONCE], blob[_NONCE:], str(name).encode("utf-8"))
    except InvalidTag:
        raise Undecryptable("tag") from None
    return _decode_value(raw)


def reveal(data_dir, name, stored, default=None):
    """Plain value of one stored row. Legacy plaintext and exempt rows come back as they are; a row that cannot be
    opened (no key, other key, tampered, package missing) gives ``default`` and one line on stderr."""
    if stored is None or exempt(name) or not is_sealed(stored):
        return stored
    try:
        key, _src = load_key(data_dir)
    except SecretKeyError as e:
        warn_once(str(e))
        return default
    if key is None:
        warn_once(describe(data_dir))
        return default
    try:
        return open_sealed(key, name, stored)
    except CryptoUnavailable as e:
        warn_once(str(e))
    except Undecryptable:
        warn_once(describe(data_dir))
    return default


# ---------------------------------------------------------------- database side (any sqlite3 connection)

def _meta_fp(c):
    try:
        r = c.execute("SELECT value FROM meta WHERE key=?", (FP_META,)).fetchone()
    except Exception:   # no meta table (a bare test database)
        return None
    return r[0] if r else None


def _set_meta_fp(c, fp):
    c.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (FP_META, fp))


def _sealed_rows(c):
    return [(r[0], r[1]) for r in c.execute("SELECT key, value FROM secrets WHERE value LIKE ?", (PREFIX + "%",))]


def write_key(c, data_dir):
    """The key to write with, checked against what the database already holds. Creates the key file only when no
    encrypted value and no fingerprint exist. Records the fingerprint on first use. Raises SecretKeyError."""
    key, _src = load_key(data_dir)
    stored_fp = _meta_fp(c)
    sealed = None
    if key is None:
        sealed = _sealed_rows(c)
        if stored_fp or sealed:
            warn_once(describe(data_dir))
            raise SecretKeyError(describe(data_dir))
        _aesgcm(b"\0" * 32)     # package present? (before a key file is created for nothing)
        key, _src = create_key(data_dir)
    fp = fingerprint(key)
    if stored_fp and stored_fp != fp:
        warn_once(describe(data_dir))
        raise SecretKeyError(describe(data_dir))
    if not stored_fp:
        sealed = _sealed_rows(c) if sealed is None else sealed
        for name, stored in sealed[:1]:     # values from before the fingerprint existed must open with this key
            try:
                open_sealed(key, name, stored)
            except Undecryptable:
                warn_once(describe(data_dir))
                raise SecretKeyError(describe(data_dir)) from None
        _set_meta_fp(c, fp)
    return key


def _begin(c):
    if c.in_transaction:
        c.commit()
    c.execute("BEGIN IMMEDIATE")


def migrate(c, data_dir, vacuum=True):
    """Encrypt every plaintext row in one transaction. Each new value is opened again and compared before it replaces
    the old one; any mismatch or error rolls everything back. Idempotent: returns the number of rows encrypted (0 on
    a second run). After a change the database is vacuumed and the WAL truncated so the old plaintext does not linger
    in free pages (the connection should also run with ``PRAGMA secure_delete=ON``)."""
    _begin(c)
    try:
        plain = [(r[0], r[1]) for r in c.execute("SELECT key, value FROM secrets WHERE value IS NOT NULL")
                 if not is_sealed(r[1]) and not exempt(r[0])]
        if not plain:
            c.execute("COMMIT")
            return 0
        key = write_key(c, data_dir)
        for name, orig in plain:
            value = orig if isinstance(orig, str) else str(orig)
            sealed = seal(key, name, value)
            if open_sealed(key, name, sealed) != value:
                raise SecretKeyError("Encrypting the stored secrets failed a self-check; nothing was changed.")
            cur = c.execute("UPDATE secrets SET value=? WHERE key=? AND value=?", (sealed, name, orig))
            if cur.rowcount != 1:
                raise SecretKeyError("A stored secret changed during encryption; nothing was changed.")
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise
    if vacuum:
        scrub(c)
    return len(plain)


def scrub(c):
    """Rebuild the file (VACUUM drops free pages that may still hold old plaintext) and truncate the WAL. Best
    effort: another process holding a read keeps the WAL; the next checkpoint clears it."""
    for stmt in ("VACUUM", "PRAGMA wal_checkpoint(TRUNCATE)"):
        try:
            if c.in_transaction:
                c.commit()
            c.execute(stmt)
        except Exception as e:  # noqa: BLE001 - never stops the start
            warn_once("Could not %s after encrypting the stored secrets (%s); it is retried at the next start."
                      % (stmt.split()[0].lower(), type(e).__name__))


def status(c, data_dir):
    """Counts and state, never a value or key material."""
    out = {"ok": True, "reason": "", "key_source": None, "key_present": False, "fingerprint": None,
           "stored_fingerprint": _meta_fp(c), "encrypted": 0, "plain": 0, "undecryptable": 0, "exempt": 0}
    try:
        rows = [(r[0], r[1]) for r in c.execute("SELECT key, value FROM secrets")]
    except Exception:
        rows = []
    key = None
    try:
        key, src = load_key(data_dir)
        out["key_source"] = "env" if src == "env" else "file"
        out["key_present"] = key is not None
        out["fingerprint"] = fingerprint(key) if key else None
    except SecretKeyError as e:
        out.update(ok=False, reason=str(e))
    crypto_ok = True
    for name, stored in rows:
        if exempt(name):
            out["exempt"] += 1
        elif not is_sealed(stored):
            out["plain"] += 1 if stored is not None else 0
        else:
            out["encrypted"] += 1
            if key is None or not crypto_ok:
                out["undecryptable"] += 1
                continue
            try:
                open_sealed(key, name, stored)
            except CryptoUnavailable:
                crypto_ok = False
                out["undecryptable"] += 1
            except Undecryptable:
                out["undecryptable"] += 1
    if not out["ok"]:
        return out
    if not crypto_ok:
        out.update(ok=False, reason=MSG_CRYPTO)
    elif out["undecryptable"] or (key and out["stored_fingerprint"] and out["stored_fingerprint"] != out["fingerprint"]) \
            or (key is None and out["stored_fingerprint"]):
        out.update(ok=False, reason=describe(data_dir))
    else:
        try:
            _aesgcm(b"\0" * 32)
        except CryptoUnavailable:
            out.update(ok=False, reason=MSG_CRYPTO)
    return out


def rotate(c, data_dir):
    """New key file, every encrypted row re-encrypted in one transaction; the old file stays as
    ``secret.key.old-<timestamp>`` (0600). Refuses with the key in ``AIWERKSTATT_SECRET_KEY`` (change the variable
    yourself) and when any row cannot be opened with the current key."""
    if os.environ.get(ENV, "").strip():
        raise SecretKeyError("The key comes from %s; rotation works with the key file only." % ENV)
    path = key_path(data_dir)
    _begin(c)
    try:
        old = write_key(c, data_dir)
        new = os.urandom(32)
        rows = _sealed_rows(c)
        for name, stored in rows:
            try:
                value = open_sealed(old, name, stored)
            except Undecryptable:
                raise SecretKeyError("A stored secret cannot be decrypted with the current key; nothing was "
                                     "rotated.") from None
            fresh = seal(new, name, value)
            if open_sealed(new, name, fresh) != value:
                raise SecretKeyError("Re-encrypting failed a self-check; nothing was rotated.")
            c.execute("UPDATE secrets SET value=? WHERE key=?", (fresh, name))
        _set_meta_fp(c, fingerprint(new))
        backup = "%s.old-%s" % (path, time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
        # the new key goes to disk before the commit: a crash between the two leaves the old file under the backup
        # name and the new one in place, while the database still holds the old values (restore the backup then)
        os.link(path, backup)
        os.chmod(backup, 0o600)
        d = os.path.dirname(path)
        fd, tmp = tempfile.mkstemp(prefix=".secret.key.", dir=d)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as f:
                f.write(_encode_key(new) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise
    with _cache_lock:
        _cache.pop(path, None)
    scrub(c)
    return {"rotated": len(rows), "old_key_file": backup}


def forget_undecryptable(c, data_dir):
    """Delete only the rows that cannot be opened with the key at hand (the key is lost for good) and forget the old
    fingerprint, so a new key can be used. Never touches a readable row."""
    try:
        key, _src = load_key(data_dir)
    except SecretKeyError:
        key = None
    _begin(c)
    try:
        gone = []
        for name, stored in _sealed_rows(c):
            try:
                if key is not None:
                    open_sealed(key, name, stored)
                    continue
            except Undecryptable:
                pass
            gone.append(name)
        for name in gone:
            c.execute("DELETE FROM secrets WHERE key=?", (name,))
        if key is None or not _sealed_rows(c):
            c.execute("DELETE FROM meta WHERE key=?", (FP_META,))
        elif _meta_fp(c) != fingerprint(key):
            _set_meta_fp(c, fingerprint(key))
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise
    scrub(c)
    return gone


# ---------------------------------------------------------------- command line

def _main(argv):
    import argparse
    import sqlite3
    p = argparse.ArgumentParser(prog="python3 -m secret_box", description="Encrypted secrets of the data volume "
                                "(never prints a value).")
    p.add_argument("--db", help="database file (default: <data>/engine.db)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="key source, fingerprint, counts")
    sub.add_parser("rotate", help="new key file, re-encrypt every row, keep the old file as secret.key.old-<time>")
    f = sub.add_parser("forget-undecryptable", help="delete rows no key at hand can open (lost key)")
    f.add_argument("--yes", action="store_true", help="really delete them")
    a = p.parse_args(argv)
    if a.db:
        path = a.db
    else:
        import config
        path = os.path.join(config.DATA, "engine.db")
    if not os.path.exists(path):
        print("no database at %s" % path, file=sys.stderr)
        return 2
    data_dir = os.path.dirname(os.path.abspath(path))
    st = os.stat(path)
    if hasattr(os, "geteuid") and os.geteuid() == 0 and st.st_uid != 0:
        # run as the owner of the database (e.g. ``docker exec`` as root): a key file or WAL created by root would
        # be unreadable for the app afterwards
        os.setgid(st.st_gid)
        os.setuid(st.st_uid)
    c = sqlite3.connect(path, timeout=15)
    c.execute("PRAGMA secure_delete=ON")
    try:
        if a.cmd == "status":
            print(json.dumps(status(c, data_dir), indent=2, sort_keys=True))
            return 0
        if a.cmd == "rotate":
            print(json.dumps(rotate(c, data_dir), indent=2, sort_keys=True))
            return 0
        if not a.yes:
            s = status(c, data_dir)
            print("%d row(s) cannot be decrypted; run again with --yes to delete them." % s["undecryptable"])
            return 1
        gone = forget_undecryptable(c, data_dir)
        print(json.dumps({"deleted": gone}, indent=2))
        return 0
    except SecretKeyError as e:
        print(str(e), file=sys.stderr)
        return 1
    finally:
        c.close()


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(_main(sys.argv[1:]))
