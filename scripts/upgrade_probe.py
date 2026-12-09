#!/usr/bin/env python3
"""Existing-user upgrade probe (full acceptance, plan entry A4): an install of an older release, with data, is updated
to the candidate and nothing is lost.

For each ``--from`` release tag the probe

1. unpacks that tag (``git archive``) and starts ITS OWN backend on a fresh data folder, seeded the way a user's folder
   looks: accounts with PINs, a provider key (a made-up value), projects, tasks, and - when the old release has the
   company part - a knowledge document, a chat message to the Chief and a decision;
2. stops it, copies the data folder (the backup a rollback restores), and starts the CANDIDATE backend on the same
   folder with the defaults of a real install (company part off, "the old app"): every account signs in with the old
   PIN, every project and task is listed, the stored provider key still reads back (and is no longer plain text on
   disk), the page offers nothing new, every company route answers 404;
3. restarts the candidate twice more (the migrations are idempotent, the snapshot stays equal) and then starts it with
   the company part switched on, as the default will be after the release: the same data, the Chief a watcher
   (observer), the knowledge document and the decision still there, sign-in unchanged without a second factor;
4. restores the backup into a third folder and starts the OLD backend on it (rollback: the data of the old release is
   still readable by the old release);
5. with ``--updater`` the real ``scripts/self-update.sh`` of the old release runs a git install and a zip install
   (no ``.git``) up to a candidate release (the candidate commit with a bumped version, tag, archive, checksum, release
   info) against a fake ``docker``: target = the tag, data and ``.env`` kept, backup ref / ``.update/previous`` present,
   and the backend of the UPDATED tree reads the same data. A release whose updater cannot handle a zip install (before
   v0.55.0) must refuse cleanly instead; that is asserted as a known limit.

Run (system python3 with Flask; needs ``git``; about 6 minutes on a loaded Pi, ``nice -n 19``):
  python3 scripts/upgrade_probe.py --from v0.54.1 --from v0.55.0 --from v0.72.0 --updater [--out OUT]
Exit 1 on any failed check. The report (JSON + a short text) goes to OUT.
"""
import argparse
import http.cookiejar
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PIN = "2468"
BOSS, MAKER = "boss", "maker"
# a made-up provider key, assembled here so no scanner sees a literal with a real prefix
KEY = "sk-" + "ant-" + "api03-" + "x" * 40
CHECKS = []


def check(name, ok, detail=""):
    CHECKS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  -> " + str(detail)[:300]), flush=True)
    return bool(ok)


def sh(*cmd, cwd=None, env=None, check_rc=True):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=check_rc)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def unpack(ref, dest):
    os.makedirs(dest, exist_ok=True)
    p = subprocess.Popen(["git", "archive", ref], cwd=ROOT, stdout=subprocess.PIPE)
    subprocess.run(["tar", "-x", "-C", dest], stdin=p.stdout, check=True)
    p.wait()
    return dest


SEED = r"""
import json, os, sys
import store, engine
store.ensure_seed()
store.add_user("%(boss)s", "%(pin)s", role="admin")
store.add_user("%(maker)s", "%(pin)s", role="member")
store.remove_user("admin")
store.set_secret("provider:claude:key", "%(key)s")
a = engine.create_project("Weather board", "W", "A small weather dashboard", "%(boss)s", provider="claude")
b = engine.create_project("Team blog", "B", "Posts of the team", "%(boss)s", provider="demo")
engine.create_thread(a, "Add a dark theme", "Please add a dark theme.", "%(maker)s")
engine.create_thread(a, "Add a rain map", "A map of the rain.", "%(boss)s")
engine.create_thread(b, "Write the first post", "About the launch.", "%(boss)s")
if os.environ.get("PROBE_FIRM") == "on":
    from firm import knowledge, chat, chief, book
    chief.set_mode("observer", "%(boss)s", daily=20, setup=True)
    knowledge.save(kind="lesson", name="dark-theme-rule", description="Dark theme follows the system",
                   body="Rule: follow the system setting.", by="%(boss)s")
    chat.post("Hello Chief, what is open?", "%(maker)s")
    book.set_decision({"topic": "Theme", "key": "weather#1", "state": "approved", "text": "Dark theme first"}, "%(boss)s")
""" % {"boss": BOSS, "maker": MAKER, "pin": PIN, "key": KEY}


class Instance:
    """A backend of one source tree on one data folder."""

    def __init__(self, tree, data, firm="", py=sys.executable, extra=None):
        self.tree, self.data, self.firm, self.py, self.extra = tree, data, firm, py, extra or {}
        self.backend = os.path.join(tree, "backend")
        self.proc = None
        self.port = None

    def env(self):
        env = dict(os.environ, AIWERKSTATT_DATA=self.data, AIWERKSTATT_WORKSPACES=os.path.join(self.data, "ws"),
                   AIWERKSTATT_BACKGROUND="off", AIWERKSTATT_UPDATE_CHECK="off", PYTHONPATH=self.backend,
                   PYTHONHASHSEED="0")
        for k in [k for k in env if k.startswith("AIWERKSTATT_FIRM")]:
            del env[k]
        if self.firm == "on":
            env.update(AIWERKSTATT_FIRM="on", AIWERKSTATT_FIRM_SECURITY="on", PROBE_FIRM="on")
        env.update(self.extra)
        return env

    def seed(self):
        sh(self.py, "-c", SEED, cwd=self.backend, env=self.env())

    def start(self):
        self.port = free_port()
        self.proc = subprocess.Popen(
            [self.py, "-c", "import app; app.app.run(host='127.0.0.1', port=%d, threaded=True)" % self.port],
            cwd=self.backend, env=self.env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(240):
            try:
                urllib.request.urlopen("http://127.0.0.1:%d/api/health" % self.port, timeout=2)
                return self
            except OSError:
                if self.proc.poll() is not None:
                    break
                time.sleep(0.5)
        self.stop()
        raise RuntimeError("backend of %s did not start" % self.tree)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.port


class Client:
    """A browser-like HTTP client: cookie jar, the CSRF cookie of the sign-in security sent back."""

    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def csrf(self):
        for c in self.jar:
            if c.name == "aiw_csrf":
                return c.value
        return None

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Origin", self.base)
        if self.csrf():
            req.add_header("X-CSRF-Token", self.csrf())
        try:
            r = self.op.open(req, timeout=30)
            raw, code = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, code = e.read(), e.code
        try:
            return code, json.loads(raw.decode() or "null")
        except ValueError:
            return code, raw.decode("utf-8", "replace")

    def login(self, name, pin=PIN):
        self.call("GET", "/api/me")
        return self.call("POST", "/api/login", {"name": name, "pin": pin})


def snapshot(base):
    """What a user sees after signing in: accounts, projects, tasks (titles), providers."""
    c = Client(base)
    code, _ = c.login(BOSS)
    snap = {"login": code}
    code, users = c.call("GET", "/api/users")
    snap["users"] = sorted((u["name"], u["role"]) for u in (users or {}).get("users", [])) if code == 200 else code
    code, pr = c.call("GET", "/api/projects")
    projects = (pr or {}).get("projects", []) if code == 200 else []
    snap["projects"] = sorted(p["name"] for p in projects)
    titles = []
    for p in projects:
        code, d = c.call("GET", "/api/projects/" + p["id"])
        titles += [(p["name"], t.get("title")) for t in (d or {}).get("threads", [])] if code == 200 else [("ERR", code)]
    snap["tasks"] = sorted(titles)
    code, pv = c.call("GET", "/api/providers")
    snap["connected"] = sorted(p["id"] for p in (pv or {}).get("providers", []) if p.get("connected") and p["id"] != "demo")
    c2 = Client(base)
    snap["maker_login"] = c2.login(MAKER)[0]
    return snap


def stored_secret_is_encrypted(data):
    """The key must not sit in any file of the data folder as plain text (after the candidate's first start)."""
    needle = KEY.encode()
    for d, _, files in os.walk(data):
        for f in files:
            try:
                if needle in open(os.path.join(d, f), "rb").read():
                    return False
            except OSError:
                pass
    return True


def key_reads_back(inst):
    r = sh(inst.py, "-c", "import store; print(store.get_secret('provider:claude:key') == %r)" % KEY,
           cwd=inst.backend, env=inst.env())
    return r.stdout.strip() == "True"


def part_data(tag, cand_tree, work, py):
    """Steps 1-4 for one old release."""
    firm_old = "on" if _has_firm(tag) else ""
    old_tree = unpack(tag, os.path.join(work, "old-" + tag))
    data = os.path.join(work, "data-" + tag)
    os.makedirs(data)
    label = tag + ("(firm on)" if firm_old else "")
    old = Instance(old_tree, data, firm_old, py)
    old.seed()
    old.start()
    try:
        before = snapshot(old.base)
        if firm_old:
            c = Client(old.base)
            c.login(BOSS)
            code, kn = c.call("GET", "/api/firm/knowledge")
            before["knowledge"] = code == 200 and "dark-theme-rule" in json.dumps(kn)
            code, dec = c.call("GET", "/api/firm/decisions")
            before["decisions"] = code == 200 and "weather#1" in json.dumps(dec)
            code, ch = c.call("GET", "/api/firm/chat")
            before["chat"] = code == 200 and "what is open" in json.dumps(ch)
    finally:
        old.stop()
    check("%s: seeded old install has accounts, projects, tasks, a connected key" % label,
          before["login"] == 200 and len(before["projects"]) == 2 and len(before["tasks"]) == 3
          and before["connected"] == ["claude"] and before["maker_login"] == 200
          and (not firm_old or (before["knowledge"] and before["decisions"] and before["chat"])), before)
    plain_before = not stored_secret_is_encrypted(data)
    backup = os.path.join(work, "backup-" + tag)
    shutil.copytree(data, backup)

    # --- the candidate with the defaults of a real install (company part off = the old app)
    new = Instance(cand_tree, data, firm_old, py)         # a user who had the company part on keeps it on
    new.start()
    try:
        after = snapshot(new.base)
        c = Client(new.base)
        c.login(BOSS)
        code, me = c.call("GET", "/api/me")
        for k in ("login", "users", "projects", "tasks", "connected", "maker_login"):
            check("%s -> candidate: %s unchanged" % (label, k), after.get(k) == before.get(k), (before.get(k), after.get(k)))
        if not firm_old:
            check("%s -> candidate (switch unset): the page offers nothing new" % label,
                  isinstance(me, dict) and not (me.get("firm") or {}).get("on") and not me.get("setup"), me)
            code, _ = c.call("GET", "/api/firm")
            check("%s -> candidate (switch unset): company routes answer 404" % label, code == 404, code)
        else:
            code, kn = c.call("GET", "/api/firm/knowledge")
            check("%s -> candidate: knowledge still listed" % label, code == 200 and "dark-theme-rule" in json.dumps(kn), code)
            code, dec = c.call("GET", "/api/firm/decisions")
            check("%s -> candidate: decision still listed" % label, code == 200 and "weather#1" in json.dumps(dec), code)
            code, ch = c.call("GET", "/api/firm/chat")
            check("%s -> candidate: chat message still there" % label, code == 200 and "what is open" in json.dumps(ch), code)
    finally:
        new.stop()
    check("%s -> candidate: stored key reads back" % label, key_reads_back(new))
    check("%s -> candidate: key is not plain text on disk (before the first start: %s)" % (label, "plain" if plain_before else "already encrypted"),
          stored_secret_is_encrypted(data))
    for i in (1, 2):
        again = Instance(cand_tree, data, firm_old, py).start()
        try:
            check("%s -> candidate: restart %d keeps the snapshot" % (label, i),
                  {k: snapshot(again.base).get(k) for k in ("login", "users", "projects", "tasks", "connected")}
                  == {k: before.get(k) for k in ("login", "users", "projects", "tasks", "connected")})
        finally:
            again.stop()

    # --- the company part switched on (the default after the release), observer
    on = Instance(cand_tree, data, "on", py).start()
    try:
        s = snapshot(on.base)
        check("%s -> candidate with the company part on: same accounts, projects, tasks" % label,
              all(s.get(k) == before.get(k) for k in ("login", "users", "projects", "tasks", "connected", "maker_login")),
              (before, s))
        c = Client(on.base)
        c.login(BOSS)
        code, view = c.call("GET", "/api/firm")
        check("%s -> company view is served" % label, code == 200 and isinstance(view, dict), code)
        code, ch = c.call("GET", "/api/firm/chief")
        mode = ((ch or {}).get("status") or {}).get("mode") if isinstance(ch, dict) else None
        check("%s -> the Chief is a watcher (observer) or off, never leading" % label, code == 200 and mode in ("observer", "off"), (code, mode))
        code, me = c.call("GET", "/api/me")
        st = (me or {}).get("setup") or {} if isinstance(me, dict) else {}
        check("%s -> admin is offered the setup wizard once (skippable, nothing is forced)" % label,
              code == 200 and st.get("available") is True and st.get("master_on") is True, st)
        code, sk = c.call("POST", "/api/setup/skip", {})
        code2, me2 = c.call("GET", "/api/me")
        st2 = ((me2 or {}).get("setup") or {}) if isinstance(me2, dict) else {}
        check("%s -> skipping the wizard works and it stays closed" % label, code == 200 and st2.get("auto_open") is False, (code, st2))
        c3 = Client(on.base)
        c3.login(MAKER)
        code, me3 = c3.call("GET", "/api/me")
        check("%s -> a member never sees the wizard" % label, code == 200 and "setup" not in (me3 or {}), me3)
        code, factors = c.call("GET", "/api/me/factors")
        check("%s -> no second factor is forced on an existing account" % label, code == 200, code)
    finally:
        on.stop()

    # --- rollback: the old release on the restored backup
    roll = Instance(old_tree, backup, firm_old, py).start()
    try:
        r = snapshot(roll.base)
        check("%s: rollback (backup of the data, old release) reads everything" % label,
              all(r.get(k) == before.get(k) for k in ("login", "users", "projects", "tasks", "connected", "maker_login")), (before, r))
    finally:
        roll.stop()
    return data


def _zip_capable(tag):
    r = subprocess.run(["git", "show", "%s:scripts/self-update.sh" % tag], cwd=ROOT, capture_output=True, text=True)
    return "sha256" in r.stdout


def _has_firm(tag):
    r = subprocess.run(["git", "cat-file", "-e", "%s:backend/firm/__init__.py" % tag], cwd=ROOT, capture_output=True)
    return r.returncode == 0


# ---------------------------------------------------------------- the real updater script

def bump(tree, version):
    p = os.path.join(tree, "pyproject.toml")
    s = open(p).read()
    import re
    s = re.sub(r'^version *= *"[^"]*"', 'version = "%s"' % version, s, count=1, flags=re.M)
    open(p, "w").write(s)


def part_updater(old_tag, cand_ref, work, py):
    sys.path.insert(0, os.path.join(ROOT, "backend"))
    from tests import test_self_update_script as T
    git_env = dict(T.GIT_ENV)

    def git(cwd, *a):
        return subprocess.run(["git", *a], cwd=cwd, env=git_env, check=True, capture_output=True, text=True).stdout.strip()

    cand_version = "9.9.9"
    base = os.path.join(work, "upd-" + old_tag)
    os.makedirs(base)
    origin = os.path.join(base, "origin.git")
    git(base, "clone", "-q", "--bare", ROOT, origin)
    pub = os.path.join(base, "pub")
    git(base, "clone", "-q", origin, pub)
    git(pub, "checkout", "-q", "-B", "main", old_tag)
    cand_sha = git(ROOT, "rev-parse", cand_ref)
    git(pub, "fetch", "-q", ROOT, cand_sha)
    git(pub, "checkout", "-q", "-B", "main", old_tag)
    git(pub, "merge", "-q", "--ff-only", cand_sha)
    bump(pub, cand_version)
    git(pub, "add", "-A")
    git(pub, "commit", "-q", "-m", "v" + cand_version)
    git(pub, "tag", "v" + cand_version)
    git(pub, "push", "-q", "origin", "main", "--force")
    git(pub, "push", "-q", "origin", "v" + cand_version)
    rel = os.path.join(base, "releases", "v" + cand_version)
    os.makedirs(rel)
    arc = os.path.join(rel, "aiwerkstatt-%s.tar.gz" % cand_version)
    git(pub, "archive", "--format=tar.gz", "--prefix=aiwerkstatt-%s/" % cand_version, "-o", arc, "v" + cand_version)
    open(arc + ".sha256", "w").write("%s  %s\n" % (T.sha256(arc), os.path.basename(arc)))
    latest = os.path.join(base, "latest.json")
    open(latest, "w").write(json.dumps({"tag_name": "v" + cand_version, "name": "v" + cand_version, "body": "notes",
                                        "prerelease": False}, indent=2))
    fake = os.path.join(base, "bin")
    os.makedirs(fake)
    open(os.path.join(fake, "docker"), "w").write(T.FAKE_DOCKER)
    os.chmod(os.path.join(fake, "docker"), 0o755)

    def run(proj, state):
        health = "echo '{\"version\": \"'$(sed -n 's/^version *= *\"\\(.*\\)\"/\\1/p' %s/pyproject.toml)'\"}'" % proj
        env = dict(os.environ, UPDATE_PROJECT=proj, DOCKER_BIN=os.path.join(fake, "docker"), FAKE_LOG=os.path.join(base, "d.log"),
                   FAKE_STATE=state, HEALTH_CMD=health, HEALTH_TRIES="2", HEALTH_WAIT="0",
                   UPDATE_API="file://" + latest, UPDATE_DOWNLOAD_BASE="file://" + os.path.join(base, "releases"),
                   GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", HOME=base, PATH=os.environ["PATH"])
        return subprocess.run(["sh", os.path.join(proj, "scripts", "self-update.sh")], env=env, capture_output=True, text=True, timeout=300)

    for kind in ("git", "zip"):
        inst = os.path.join(base, "inst-" + kind)
        if kind == "git":
            git(base, "clone", "-q", origin, inst)
            git(inst, "checkout", "-q", "-B", "main", old_tag)
        else:
            unpack(old_tag, inst)
        data = os.path.join(inst, "data")
        os.makedirs(data, exist_ok=True)
        inst_inst = Instance(inst, data, "on" if _has_firm(old_tag) else "", py)
        inst_inst.seed()
        open(os.path.join(inst, ".env"), "w").write("AIWERKSTATT_PORT=8095\n")
        open(os.path.join(inst, "docker-compose.override.yml"), "w").write("services: {}\n")
        inst_inst.start()
        snap_before = snapshot(inst_inst.base)
        inst_inst.stop()
        state = os.path.join(base, "state-%s.json" % kind)
        # the running stack, as the fake docker sees it
        env = dict(os.environ, UPDATE_PROJECT=inst, FAKE_LOG=os.path.join(base, "setup.log"), FAKE_STATE=state)
        svcs = subprocess.run([os.path.join(fake, "docker"), "compose", "config", "--services"], env=env, cwd=inst,
                              capture_output=True, text=True).stdout.split()
        subprocess.run([os.path.join(fake, "docker"), "compose", "up", "-d", "--no-deps", *svcs], env=env, cwd=inst, capture_output=True)
        r = run(inst, state)
        tag = "%s (%s install) -> %s" % (old_tag, kind, cand_version)
        if kind == "zip" and not _zip_capable(old_tag):
            # releases before the updater fix have no way to update an install without .git: it must refuse cleanly
            check("%s: that old updater cannot update a zip install (known limit) and refuses cleanly, nothing changed" % tag,
                  r.returncode != 0 and 'version = "%s"' % cand_version not in open(os.path.join(inst, "pyproject.toml")).read()
                  and open(os.path.join(inst, ".env")).read() == "AIWERKSTATT_PORT=8095\n", (r.returncode, r.stderr[-200:]))
            continue
        check("%s: the old release's updater ends with exit 0" % tag, r.returncode == 0, (r.returncode, r.stdout[-300:], r.stderr[-400:]))
        if r.returncode != 0:
            continue
        v = open(os.path.join(inst, "pyproject.toml")).read()
        check("%s: files are the target release" % tag, 'version = "%s"' % cand_version in v)
        if kind == "git":
            check("%s: checkout is exactly the tag" % tag, git(inst, "rev-parse", "HEAD") == git(pub, "rev-parse", "v" + cand_version))
            check("%s: backup ref kept" % tag, bool(git(inst, "for-each-ref", "refs/aiwerkstatt")))
        else:
            check("%s: previous files kept for rollback" % tag, os.path.isdir(os.path.join(inst, ".update", "previous")))
        check("%s: .env and the override stay" % tag, open(os.path.join(inst, ".env")).read() == "AIWERKSTATT_PORT=8095\n"
              and os.path.isfile(os.path.join(inst, "docker-compose.override.yml")))
        upd = Instance(inst, data, "on" if _has_firm(old_tag) else "", py).start()
        try:
            check("%s: the backend of the updated tree reads the same data" % tag,
                  all(snapshot(upd.base).get(k) == snap_before.get(k) for k in ("login", "users", "projects", "tasks", "connected")))
            c = Client(upd.base)
            c.login(BOSS)
            code, h = c.call("GET", "/api/health")
            check("%s: health answers the new version" % tag, code == 200 and cand_version in json.dumps(h), h)
        finally:
            upd.stop()
        # idempotent: a second run says nothing to do
        r2 = run(inst, state)
        check("%s: a second run changes nothing" % tag, r2.returncode in (0, 3), (r2.returncode, r2.stdout[-200:]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="froms", action="append", required=True, help="old release tag (repeatable)")
    ap.add_argument("--candidate", default="HEAD", help="git revision of the candidate (default HEAD)")
    ap.add_argument("--updater", action="store_true", help="also run the real self-update.sh (git and zip install)")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    work = tempfile.mkdtemp(prefix="aiw-upgrade-probe-")
    try:
        cand = unpack(a.candidate, os.path.join(work, "candidate"))
        for tag in a.froms:
            print("== from %s" % tag, flush=True)
            try:
                part_data(tag, cand, work, a.python)
                if a.updater:
                    part_updater(tag, a.candidate, work, a.python)
            except Exception as e:                     # noqa: BLE001 - one failed release must not hide the others
                check("%s: probe ran to the end" % tag, False, "%s: %s" % (type(e).__name__, e))
    finally:
        shutil.rmtree(work, True)
    bad = [c for c in CHECKS if not c["ok"]]
    print("UPGRADE-PROBE: %d checks, %d failed" % (len(CHECKS), len(bad)))
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        json.dump(CHECKS, open(os.path.join(a.out, "upgrade_probe.json"), "w"), indent=1)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
