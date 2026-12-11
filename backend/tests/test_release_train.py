"""Release train per repo as a service (R1): docs/release-train.md.

Run: cd backend && python3 -m unittest tests.test_release_train

The git side is real: every test gets a bare "origin" repository and a working clone in a temporary folder, and the
train's mirror fetches from and pushes to that origin. The forge (tags, releases, assets, latest marker) is a stand-in
that refuses a tag on a commit the origin does not know, so "tag exactly the gated commit" is checked against real
hashes. Secret stand-ins are assembled at run time, never written as one literal with a real key prefix.
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import urllib.error
from unittest import mock

from tests.test_firm_core import FreshStore, OFF_ENV  # noqa: E402  (sets up the temporary data dirs)

from firm import audit, events, forge as fforge, mirror, release_train as rt, store  # noqa: E402

LEAK = "".join(["gh", "p_", "A" * 36])          # looks like a forge token to the leak scanner
TOKEN = "forge-token-for-tests-" + "q" * 12     # a stand-in forge token (no real prefix)
ON = {"AIWERKSTATT_FIRM": "on"}
ENV = dict(OFF_ENV, AIWERKSTATT_FIRM_TRAINS="")
IDENT = "Release Bot <release-bot@users.noreply.github.com>"


def git(cwd, *args, inp=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "T",
                "GIT_COMMITTER_EMAIL": "t@example.org", "GIT_CONFIG_NOSYSTEM": "1", "HOME": cwd})
    p = subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "safe.directory=*"] + list(args), cwd=cwd,
                       env=env, capture_output=True, text=True, input=inp)
    if p.returncode != 0:
        raise AssertionError("git %s: %s" % (" ".join(args), p.stderr))
    return p.stdout.strip()


CHANGELOG = """# Changelog

## [Unreleased]

### Added
- A new thing.

## [1.2.0] - 2026-11-01

### Fixed
- Old fix.
"""


class FakeForge(fforge.Forge):
    """In-memory forge on top of the real bare origin. A tag is accepted only for a commit the origin has."""

    def __init__(self, origin):
        self.origin = origin
        self.tags, self.releases, self.latest, self.calls = {}, {}, None, []
        self.assets = {}                 # (tag, name) -> bytes
        self.next_id = 100
        self.ci_latest = False           # simulate a workflow that publishes straight as latest

    def _known(self, sha):
        return subprocess.run(["git", "-C", self.origin, "cat-file", "-e", sha + "^{commit}"],
                              capture_output=True).returncode == 0

    def branch_head(self, remote, branch):
        return git(self.origin, "rev-parse", branch)

    def get_tag(self, remote, tag):
        return self.tags.get(tag)

    def create_tag(self, remote, tag, sha):
        self.calls.append(("create_tag", tag, sha))
        if tag in self.tags:
            raise fforge.ForgeError("Reference already exists", 422)
        if not self._known(sha):
            raise fforge.ForgeError("Object does not exist", 422)
        self.tags[tag] = sha

    def get_release(self, remote, tag):
        r = self.releases.get(tag)
        if not r:
            return None
        r = dict(r)
        r["assets"] = [{"id": i, "name": n, "size": len(b), "state": "uploaded", "url": "asset://%s/%s" % (tag, n)}
                       for i, ((t, n), b) in enumerate(sorted(self.assets.items())) if t == tag]
        return r

    def create_release(self, remote, tag, name, notes):
        self.calls.append(("create_release", tag))
        if tag not in self.tags:
            raise fforge.ForgeError("tag missing", 422)
        self.next_id += 1
        self.releases[tag] = {"id": self.next_id, "tag": tag, "prerelease": not self.ci_latest, "draft": False,
                              "url": "https://forge.example/%s" % tag, "notes": notes}
        if self.ci_latest:
            self.latest = tag
        return self.get_release(remote, tag)

    def promote(self, remote, release_id):
        self.calls.append(("promote", release_id))
        for r in self.releases.values():
            if r["id"] == release_id:
                r["prerelease"] = False
                self.latest = r["tag"]

    def latest_tag(self, remote):
        return self.latest

    def attach(self, tag, name, data):
        self.assets[(tag, name)] = data

    def download_asset(self, remote, asset, dest):
        tag, name = asset["url"][len("asset://"):].split("/", 1)
        with open(dest, "wb") as f:
            f.write(self.assets[(tag, name)])

    def download_source(self, remote, ref, dest):
        sha = self.tags[ref]
        with open(dest, "wb") as f:
            subprocess.run(["git", "-C", self.origin, "archive", "--format=tar.gz", "--prefix=demo-%s/" % ref, sha],
                           stdout=f, check=True)


class Handle:
    def __init__(self, rc, polls=1):
        self.rc, self.polls, self.closed = rc, polls, False

    def poll(self):
        self.polls -= 1
        return self.rc if self.polls <= 0 else None

    def close(self):
        self.closed = True


class FakeExecutor:
    """Stands in for the review runner's containers: ``rc`` maps a command to its exit code."""

    def __init__(self, rc=None):
        self.rc = rc or {}
        self.started, self.prepared, self.cleaned = [], [], []

    def prepare(self, job, log_path):
        self.prepared.append(job)
        return Handle(0)

    def start(self, job, step, target, log_path):
        self.started.append((job["commit"], step["cmd"], target.get("network")))
        with open(log_path, "w") as f:
            f.write("ran %s\n" % step["cmd"])
        return Handle(self.rc.get(step["cmd"], 0), polls=2)

    def cleanup(self, job):
        self.cleaned.append(job["id"])


class Clock:
    def __init__(self, t=1796000000.0):
        self.t = t

    def __call__(self):
        return self.t


class GitCase(FreshStore):
    env = ON

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, dict(ENV, **ON))
        p.start()
        self.addCleanup(p.stop)
        self.origin = os.path.join(self.t, "origin.git")
        os.makedirs(self.origin)
        git(self.origin, "init", "-q", "--bare")
        self.work = os.path.join(self.t, "work")
        os.makedirs(self.work)
        git(self.work, "init", "-q")
        self.write({"pyproject.toml": '[project]\nname = "demo"\nversion = "1.2.0"\n',
                    "CHANGELOG.md": CHANGELOG, "app.py": "print('hello')\n"})
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "init")
        git(self.work, "remote", "add", "origin", self.origin)
        git(self.work, "push", "-q", "origin", "HEAD:main")
        git(self.origin, "tag", "v1.2.0", "main")
        self.forge = FakeForge(self.origin)
        self.forge.tags["v1.2.0"] = git(self.origin, "rev-parse", "main")
        self.mirror = mirror.GitMirror(os.path.join(self.t, "mirrors"), lambda repo: self.origin, lambda: TOKEN)
        self.clock = Clock()
        self.ex = FakeExecutor()
        self.svc = rt.Service(self.forge, self.mirror, executor=self.ex, identity=lambda repo: IDENT, clock=self.clock)

    def write(self, files):
        for path, text in files.items():
            full = os.path.join(self.work, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write(text)

    def commit(self, files, msg="change", sync=True, force=False):
        if sync:
            git(self.work, "fetch", "-q", "origin")
            git(self.work, "reset", "-q", "--hard", "origin/main")
        self.write(files)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", msg)
        git(self.work, "push", "-q", "-f" if force else "-q", "origin", "HEAD:main")
        return git(self.work, "rev-parse", "HEAD")

    def repo(self, **kw):
        d = {"id": "demo", "remote": "owner/demo", "release_kind": "release", "version_files": ["pyproject.toml"],
             "gate": [{"kind": "on_branch"}, {"kind": "version"}, {"kind": "leak_scan"},
                      {"kind": "check", "cmd": "make test"}]}
        d.update(kw)
        return rt.save_repo(d, "admin")

    def run_until(self, tid, states, rounds=30):
        for _ in range(rounds):
            tr = self.svc.step(tid)
            if tr["state"] in states:
                return tr
        self.fail("train %s stuck in %s (%s)" % (tid, tr["state"], tr.get("error")))

    def approve(self, tid, user="admin"):
        c = rt.begin_confirm(tid, user)
        return rt.approve(tid, user, c["token"])

    def kinds(self):
        return [e["kind"] for e in events.since(0, 500)]


# ---------------------------------------------------------------- versions and changelog (pure)

class Versions(unittest.TestCase):
    def test_bump_kinds(self):
        self.assertEqual(rt.bump_kind("### Fixed\n- x\n"), "patch")
        self.assertEqual(rt.bump_kind("### Security\n- x\n"), "patch")
        self.assertEqual(rt.bump_kind("### Added\n- x\n### Fixed\n- y\n"), "minor")
        self.assertEqual(rt.bump_kind("### Removed\n- x\n"), "major")
        self.assertEqual(rt.bump((0, 55, 0), "major"), (0, 56, 0))     # below 1.0 a breaking change is a minor step
        self.assertEqual(rt.bump((1, 2, 3), "major"), (2, 0, 0))
        self.assertEqual(rt.bump((1, 2, 3), "patch"), (1, 2, 4))

    def test_unreleased_detection(self):
        body, span = rt.unreleased(CHANGELOG)
        self.assertTrue(rt.has_entries(body))
        self.assertFalse(rt.has_entries("\n### Added\n\n"))
        self.assertEqual(rt.unreleased("# x\n## [1.0.0]\n"), (None, None))

    def test_changelog_release_opens_fresh_unreleased(self):
        out = rt.changelog_release(CHANGELOG, "1.3.0", "2026-12-01")
        self.assertIn("## [Unreleased]\n\n## [1.3.0] - 2026-12-01\n\n### Added\n- A new thing.", out)
        self.assertFalse(rt.has_entries(rt.unreleased(out)[0]))
        self.assertTrue(rt.has_section(out, "1.3.0"))

    def repo(self, **kw):
        d = {"version_files": [{"path": "pyproject.toml"}], "changelog": "CHANGELOG.md", "tag_prefix": "v"}
        d.update(kw)
        return d

    def test_plan_bumps_from_released_version(self):
        files = {"pyproject.toml": 'version = "1.2.0"\n', "CHANGELOG.md": CHANGELOG}
        p = rt.plan_version(self.repo(), files, ["v1.2.0", "v1.1.0", "other"], "2026-12-01")
        self.assertEqual(p["version"], "1.3.0")
        self.assertEqual(p["changes"]["pyproject.toml"], 'version = "1.3.0"\n')
        self.assertIn("## [1.3.0] - 2026-12-01", p["changes"]["CHANGELOG.md"])

    def test_plan_keeps_a_version_set_at_merge(self):
        files = {"pyproject.toml": 'version = "1.4.0"\n', "CHANGELOG.md": CHANGELOG}
        p = rt.plan_version(self.repo(), files, ["v1.2.0"], "2026-12-01")
        self.assertEqual((p["version"], p["bump"]), ("1.4.0", "set at merge"))
        self.assertNotIn("pyproject.toml", p["changes"])
        cl = CHANGELOG.replace("## [Unreleased]\n\n### Added\n- A new thing.\n", "## [Unreleased]\n\n## [1.4.0] - x\n- y\n")
        p = rt.plan_version(self.repo(), {"pyproject.toml": 'version = "1.4.0"\n', "CHANGELOG.md": cl}, ["v1.2.0"], "d")
        self.assertEqual((p["version"], p["changes"]), ("1.4.0", {}))      # nothing to commit, the commit is the tip

    def test_nothing_to_release(self):
        cl = CHANGELOG.replace("### Added\n- A new thing.\n", "")
        with self.assertRaises(rt.TrainError) as e:
            rt.plan_version(self.repo(), {"pyproject.toml": 'version = "1.2.0"\n', "CHANGELOG.md": cl}, ["v1.2.0"], "d")
        self.assertEqual(e.exception.status, 409)

    def test_package_json_and_several_files(self):
        r = self.repo(version_files=[{"path": "pyproject.toml"}, {"path": "web/package.json"}])
        files = {"pyproject.toml": 'version = "1.2.0"\n', "web/package.json": '{\n  "name": "x",\n  "version": "1.2.0"\n}\n',
                 "CHANGELOG.md": CHANGELOG}
        p = rt.plan_version(r, files, ["v1.2.0"], "d")
        self.assertIn('"version": "1.3.0"', p["changes"]["web/package.json"])


# ---------------------------------------------------------------- register

class Register(FreshStore):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, dict(ENV, **ON))
        p.start()
        self.addCleanup(p.stop)

    def base(self, **kw):
        d = {"id": "demo", "remote": "owner/demo", "release_kind": "release", "version_files": ["pyproject.toml"]}
        d.update(kw)
        return d

    def test_defaults_and_gate_normalisation(self):
        r = rt.save_repo(self.base(gate=[{"kind": "preset", "name": "security_gate"}, "make test"]), "admin")
        kinds = [s["kind"] for s in r["gate"]]
        self.assertEqual(kinds, ["check", "check", "release_check"])
        self.assertEqual(r["gate"][0]["target"], "online")
        self.assertEqual([s["nr"] for s in r["gate"]], [1, 2, 3])
        self.assertTrue(r["gate"][-1]["after"])
        self.assertEqual(r["delivery"], [{"kind": "source"}])
        r = rt.save_repo(self.base(gate=None), "admin")
        self.assertEqual([s["kind"] for s in r["gate"]], ["on_branch", "version", "leak_scan", "release_check"])
        r = rt.save_repo(self.base(release_kind="tag"), "admin")
        self.assertNotIn("release_check", [s["kind"] for s in r["gate"]])
        self.assertTrue(audit.verify()["ok"])

    def test_refusals(self):
        bad = [dict(id="Demo"), dict(remote="nope"), dict(release_kind="zip"), dict(version_files=[]),
               dict(version_files=["../x"]), dict(forge_url="http://forge.example"), dict(approval="always"),
               dict(gate=[{"kind": "rm"}]), dict(gate=[{"kind": "check", "cmd": "x", "target": "moon"}]),
               dict(delivery=[{"kind": "asset", "pattern": "../x"}]), dict(delivery=[{"kind": "asset", "pattern": "{home}"}]),
               dict(release_kind="tag", delivery=[{"kind": "source"}]), dict(release_kind="image"),
               dict(identity="no-address"), dict(tag_prefix="release-"),
               dict(version_files=[{"path": "setup.cfg"}])]
        for b in bad:
            with self.assertRaises(rt.TrainError, msg=b):
                rt.save_repo(self.base(**b), "admin")
        self.assertEqual(rt.list_repos(), [])

    def test_none_repo_has_no_train(self):
        rt.save_repo(self.base(release_kind="none", version_files=[]), "admin")
        with self.assertRaises(rt.TrainError) as e:
            rt.start("demo", "admin")
        self.assertEqual(e.exception.status, 409)

    def test_one_train_per_repo(self):
        rt.save_repo(self.base(), "admin")
        t = rt.start("demo", "admin")
        with self.assertRaises(rt.TrainError) as e:
            rt.start("demo", "someone")
        self.assertEqual(e.exception.status, 409)
        self.assertIn("#%d" % t["id"], str(e.exception))
        # the database itself refuses a second open train, also past the function
        with self.assertRaises(Exception):
            with store.tx() as c:
                c.execute("INSERT INTO release_trains (repo_id, state, created_by, created, state_since) "
                          "VALUES ('demo','gating','x','t',0)")
        rt.cancel(t["id"], "admin", "test")
        self.assertEqual(rt.start("demo", "admin")["state"], "frozen")    # after the end a new one may start
        with self.assertRaises(rt.TrainError):
            rt.delete_repo("demo", "admin")                               # not while a train runs


# ---------------------------------------------------------------- the whole train against git + forge stand-in

class Train(GitCase):
    def test_happy_path_version_at_merge_tag_exact_commit_verify_latest(self):
        self.repo()
        base = git(self.origin, "rev-parse", "main")
        tr = rt.start("demo", "admin")
        tr = self.svc.step(tr["id"])                             # frozen -> gating with the version commit
        self.assertEqual(tr["state"], "gating", tr["error"])
        self.assertEqual(tr["version"], "1.3.0")
        self.assertEqual(tr["base_commit"], base)
        self.assertNotEqual(tr["commit"], base)
        self.assertEqual(git(self.origin, "rev-parse", "main"), tr["commit"])           # pushed fast-forward
        self.assertEqual(git(self.origin, "rev-parse", tr["commit"] + "^"), base)
        self.assertIn('version = "1.3.0"', git(self.origin, "show", tr["commit"] + ":pyproject.toml"))
        self.assertIn("## [1.3.0] - ", git(self.origin, "show", tr["commit"] + ":CHANGELOG.md"))
        self.assertEqual(git(self.origin, "log", "-1", "--format=%an <%ae>", tr["commit"]), IDENT)
        tr = self.run_until(tr["id"], ("awaiting_approval",))
        self.assertEqual(self.ex.started, [(tr["commit"], "make test", "none")])     # the check ran on exactly it
        self.assertEqual(self.forge.tags.get("v1.3.0"), None)                       # nothing tagged before approval
        self.assertTrue(rt.gate_result("demo", tr["commit"], tr["gate_hash"])["ok"])
        self.assertEqual(self.svc.step(tr["id"])["state"], "awaiting_approval")     # waits for a human
        tr = self.approve(tr["id"])
        self.assertEqual(tr["state"], "tagging")
        tr = self.run_until(tr["id"], ("published",))
        self.assertEqual(self.forge.tags["v1.3.0"], tr["commit"])
        self.assertEqual(self.forge.latest, "v1.3.0")
        self.assertIn("A new thing.", self.forge.releases["v1.3.0"]["notes"])
        self.assertTrue(tr["verify"]["ok"])
        order = [c[0] for c in self.forge.calls]
        self.assertEqual(order, ["create_tag", "create_release", "promote"])
        self.assertEqual(tr["gate"]["steps"][-1]["status"], "green")               # release_check after publishing
        k = self.kinds()
        for kind in ("release.train.started", "release.train.pinned", "release.train.green", "release.train.approved",
                     "release.train.tagged", "release.train.published"):
            self.assertIn(kind, k)
        self.assertTrue(audit.verify()["ok"])
        actions = [r["action"] for r in store.query_all("SELECT action FROM audit_log ORDER BY id")]
        for a in ("repo.create", "train.start", "train.approve", "train.tag", "train.promote"):
            self.assertIn(a, actions)
        self.assertTrue(self.ex.cleaned)

    def test_red_gate_never_tags_and_proposes_a_fix(self):
        self.ex.rc["make test"] = 1
        self.repo()
        tr = rt.start("demo", "admin")
        tr = self.run_until(tr["id"], ("red",))
        self.assertEqual(self.forge.tags.keys(), {"v1.2.0"})
        self.assertEqual(self.forge.releases, {})
        with self.assertRaises(rt.TrainError):
            rt.begin_confirm(tr["id"], "admin")
        ev = [e for e in events.since(0, 500) if e["kind"] == "release.train.red"][0]["payload"]
        self.assertEqual(ev["proposal"]["action"], "fix_task")
        self.assertIn("make test", ev["proposal"]["text"])
        self.assertEqual(ev["steps"][0]["nr"], 4)
        self.assertFalse(rt.gate_result("demo", tr["commit"], tr["gate_hash"])["ok"])

    def test_leak_in_commit_is_a_red_gate(self):
        self.commit({"conf.txt": "token = %s\n" % LEAK})
        self.repo()
        tr = self.run_until(rt.start("demo", "admin")["id"], ("red",))
        leak = [s for s in tr["gate"]["steps"] if s["kind"] == "leak_scan"][0]
        self.assertEqual(leak["status"], "red")
        self.assertIn("conf.txt", leak["detail"])
        self.assertNotIn(LEAK, json.dumps(tr))                                       # masked, never echoed
        self.assertEqual(self.forge.tags.keys(), {"v1.2.0"})

    def test_archive_with_a_leak_never_becomes_latest(self):
        self.repo(delivery=[{"kind": "asset", "pattern": "{name}-{v}.tar.gz", "archive": True, "checksum": ".sha256"}],
                  release_by="ci", approval="auto")
        tr = self.run_until(rt.start("demo", "admin")["id"], ("waiting_release",))
        self.assertEqual(self.forge.tags["v1.3.0"], tr["commit"])
        tr = self.svc.step(tr["id"])
        self.assertIn("waiting for the release", tr["error"])
        # the repo's CI creates the pre-release and attaches an archive that carries a leaked file
        self.forge.ci_latest = False
        self.forge.releases["v1.3.0"] = {"id": 7, "tag": "v1.3.0", "prerelease": True, "draft": False, "url": "u"}
        tr = self.svc.step(tr["id"])
        self.assertIn("waiting for assets", tr["error"])
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            for name, text in (("demo-1.3.0/pyproject.toml", 'version = "1.3.0"\n'),
                               ("demo-1.3.0/leak.env", "KEY=%s\n" % LEAK)):
                data = text.encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
        blob = buf.getvalue()
        self.forge.attach("v1.3.0", "demo-1.3.0.tar.gz", blob)
        self.forge.attach("v1.3.0", "demo-1.3.0.tar.gz.sha256", ("%s  demo-1.3.0.tar.gz\n" % hashlib.sha256(blob).hexdigest()).encode())
        tr = self.run_until(tr["id"], ("failed",))
        self.assertIsNone(self.forge.latest)
        self.assertTrue(self.forge.releases["v1.3.0"]["prerelease"])
        self.assertNotIn("promote", [c[0] for c in self.forge.calls])
        bad = [c for c in tr["verify"]["checks"] if not c["ok"]]
        self.assertEqual([c["what"] for c in bad], ["leak scan of the unpacked archive"])
        self.assertIn("leak.env", bad[0]["detail"])
        self.assertIn("release.train.blocked", self.kinds())

    def test_wrong_checksum_and_wrong_version_in_archive(self):
        self.repo(delivery=[{"kind": "asset", "pattern": "{name}-{v}.tar.gz", "archive": True, "checksum": ".sha256"}],
                  approval="auto")
        tr = self.run_until(rt.start("demo", "admin")["id"], ("waiting_release",))
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            data = b'version = "1.2.9"\n'
            info = tarfile.TarInfo("demo/pyproject.toml")
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
        self.forge.attach("v1.3.0", "demo-1.3.0.tar.gz", buf.getvalue())
        self.forge.attach("v1.3.0", "demo-1.3.0.tar.gz.sha256", b"0" * 64)
        tr = self.run_until(tr["id"], ("failed",))
        whats = {c["what"]: c["ok"] for c in tr["verify"]["checks"]}
        self.assertFalse(whats["checksum of demo-1.3.0.tar.gz"])
        self.assertFalse(whats["version in pyproject.toml"])
        self.assertIsNone(self.forge.latest)

    def test_tag_only_on_the_gated_commit(self):
        self.repo()
        tr = self.run_until(rt.start("demo", "admin")["id"], ("awaiting_approval",))
        tr = self.approve(tr["id"])
        # someone points the train at another commit after the gate: the guard before the tag refuses
        other = self.commit({"late.txt": "x\n"})
        rt._update(tr["id"], commit=other)
        tr = self.svc.step(tr["id"])
        self.assertEqual(tr["state"], "failed")
        self.assertIn("not green", tr["error"])
        self.assertNotIn("v1.3.0", self.forge.tags)

    def test_existing_tag_on_another_commit_is_never_moved(self):
        self.repo()
        tr = self.run_until(rt.start("demo", "admin")["id"], ("awaiting_approval",))
        self.forge.tags["v1.3.0"] = git(self.origin, "rev-parse", tr["commit"] + "^")
        tr = self.run_until(self.approve(tr["id"])["id"], ("failed",))
        self.assertIn("never moves a tag", tr["error"])
        self.assertEqual(self.forge.tags["v1.3.0"], tr["base_commit"])
        self.assertNotIn("create_tag", [c[0] for c in self.forge.calls])

    def test_commit_that_left_the_branch_is_not_tagged(self):
        self.repo()
        tr = self.run_until(rt.start("demo", "admin")["id"], ("awaiting_approval",))
        git(self.work, "fetch", "-q", "origin")
        git(self.work, "reset", "-q", "--hard", tr["base_commit"])
        self.commit({"rewrite.txt": "x\n"}, sync=False, force=True)                # history rewritten on the forge
        tr = self.run_until(self.approve(tr["id"])["id"], ("failed",))
        self.assertIn("no longer on main", tr["error"])
        self.assertNotIn("v1.3.0", self.forge.tags)

    def test_branch_moved_during_the_version_push_pins_again(self):
        self.repo()
        tid = rt.start("demo", "admin")["id"]
        real_push = self.mirror.push
        calls = {"n": 0}

        def racing_push(repo, sha, branch):
            calls["n"] += 1
            if calls["n"] == 1:
                self.commit({"race.txt": "someone else\n"})                            # main moves first
            return real_push(repo, sha, branch)

        with mock.patch.object(self.mirror, "push", racing_push):
            tr = self.svc.step(tid)
            self.assertEqual(tr["state"], "frozen")
            self.assertEqual(tr["refreezes"], 1)
            self.assertIn("branch moved", tr["error"])
            tr = self.svc.step(tid)
        self.assertEqual(tr["state"], "gating")
        self.assertEqual(git(self.origin, "rev-parse", "main"), tr["commit"])
        self.assertIn("race.txt", git(self.origin, "ls-tree", "--name-only", tr["commit"]))

    def test_nothing_to_release_cancels(self):
        self.commit({"CHANGELOG.md": CHANGELOG.replace("### Added\n- A new thing.\n", "")})
        self.repo()
        tr = self.svc.step(rt.start("demo", "admin")["id"])
        self.assertEqual(tr["state"], "cancelled")
        self.assertIn("nothing to release", tr["error"])

    def test_tag_kind_ends_with_the_tag(self):
        self.repo(release_kind="tag", approval="auto")
        tr = self.run_until(rt.start("demo", "admin")["id"], ("published",))
        self.assertEqual(self.forge.tags["v1.3.0"], tr["commit"])
        self.assertEqual(self.forge.releases, {})

    def test_forge_marking_latest_before_verification_fails(self):
        self.repo(approval="auto")
        self.forge.ci_latest = True
        tr = self.run_until(rt.start("demo", "admin")["id"], ("failed",))
        self.assertIn("before the train verified", tr["error"])

    def test_stall_event_once_per_state(self):
        self.repo()
        tr = self.run_until(rt.start("demo", "admin")["id"], ("awaiting_approval",))
        self.svc.tick()
        self.assertNotIn("release.train.stalled", self.kinds())
        self.clock.t += rt.STALL_S + 60
        self.svc.tick()
        self.svc.tick()
        stalls = [e for e in events.since(0, 500) if e["kind"] == "release.train.stalled"]
        self.assertEqual(len(stalls), 1)
        self.assertEqual(stalls[0]["payload"]["state"], "awaiting_approval")

    def test_restart_runs_a_running_check_again(self):
        self.repo()
        tid = rt.start("demo", "admin")["id"]
        for _ in range(6):
            tr = self.svc.step(tid)
            if any(s["status"] == "running" for s in tr["gate"]["steps"]):
                break
        self.assertTrue(any(s["status"] == "running" for s in tr["gate"]["steps"]))
        fresh = rt.Service(self.forge, self.mirror, executor=self.ex, identity=lambda r: IDENT, clock=self.clock)
        self.svc = fresh
        tr = self.run_until(tid, ("awaiting_approval",))
        self.assertEqual(len(self.ex.started), 2)                                     # ran again, never trusted

    def test_green_gate_is_cached_per_commit(self):
        self.repo()
        tr = self.run_until(rt.start("demo", "admin")["id"], ("awaiting_approval",))
        rt.cancel(tr["id"], "admin")
        # same commit, same gate: a new train reuses the green result
        with store.tx() as c:
            c.execute("UPDATE release_trains SET state='frozen', finished=NULL WHERE id=?", (tr["id"],))
        rt._update(tr["id"], state="gating")
        n = len(self.ex.started)
        self.assertEqual(self.svc.step(tr["id"])["state"], "awaiting_approval")
        self.assertEqual(len(self.ex.started), n)
        self.assertTrue(self.svc.step(tr["id"])["gate"].get("cached"))

    def test_without_container_runtime_checks_wait(self):
        self.svc = rt.Service(self.forge, self.mirror, executor=None, identity=lambda r: IDENT, clock=self.clock)
        self.repo()
        tid = rt.start("demo", "admin")["id"]
        for _ in range(5):
            tr = self.svc.step(tid)
        self.assertEqual(tr["state"], "gating")
        self.assertIn("no container runtime", tr["gate"]["steps"][3]["detail"])

    def test_kill_switch_and_master_switch(self):
        self.repo()
        tid = rt.start("demo", "admin")["id"]
        from firm import register
        register.set_off(rt.SERVICE, True, actor="test")
        self.assertEqual(self.svc.tick(), {})
        self.assertEqual(rt.get_train(tid)["state"], "frozen")
        register.set_off(rt.SERVICE, False, actor="test")
        self.assertIn(tid, self.svc.tick())
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_TRAINS": "off"}):
            self.assertEqual(self.svc.tick(), {})


class ReleasesView(GitCase):
    """The releases view (R2): docs/release-view.md. Read-only, washed, one document for the page."""

    def doc(self, user=None, **kw):
        from firm import release_view as rv
        return rv.build(self.svc, user or {"name": "admin", "role": "admin"}, secrets=(TOKEN,), now=self.clock.t, **kw)

    def one(self, **kw):
        d = self.doc(**kw)
        return [r for r in d["repos"] if r["id"] == "demo"][0]

    def look(self):
        from firm import release_view as rv
        return rv.refresh(self.svc, rt.get_repo("demo"), self.clock.t)

    def test_main_against_latest_and_unreleased_entries(self):
        self.repo()
        self.assertIsNone(self.one()["status"])                       # nothing looked at yet: no network in the view
        st = self.look()
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["state"], "unreleased")
        self.assertEqual(st["main"]["version"], "1.2.0")
        self.assertEqual(st["main"]["ahead"], 0)
        self.assertEqual(st["latest"]["version"], "1.2.0")            # the highest tag until the forge names a latest
        self.assertEqual(st["unreleased"]["count"], 1)
        self.assertEqual(st["unreleased"]["shown"], [{"section": "Added", "text": "A new thing."}])
        self.assertEqual((st["unreleased"]["bump"], st["unreleased"]["next_version"]), ("minor", "1.3.0"))
        r = self.one()
        self.assertEqual(r["status"]["state"], "unreleased")
        self.assertNotIn("fetched", r["status"])                      # the raw clock stays inside
        self.assertTrue(r["actions"]["start"])
        self.assertIsNone(r["blocker"])
        self.assertIsNone(r["train"])

    def test_version_set_commits_unlogged_and_current(self):
        self.repo()
        self.commit({"pyproject.toml": '[project]\nname = "demo"\nversion = "1.4.0"\n',
                     "CHANGELOG.md": CHANGELOG.replace("- A new thing.\n", "").replace(
                         "## [1.2.0]", "## [1.4.0] - 2026-11-20\n\n### Added\n- Done.\n\n## [1.2.0]")})
        self.assertEqual(self.look()["state"], "version_set")          # version raised at merge, tag still missing
        self.commit({"CHANGELOG.md": CHANGELOG.replace("- A new thing.\n", "").replace(
                         "## [1.2.0]", "## [1.4.0] - 2026-11-20\n\n### Added\n- Done.\n\n## [1.2.0]"),
                     "app.py": "print('more')\n"})
        self.assertEqual(self.look()["state"], "version_set")
        git(self.origin, "tag", "v1.4.0", "main")
        self.forge.tags["v1.4.0"] = git(self.origin, "rev-parse", "main")
        self.forge.latest = "v1.4.0"
        self.assertEqual(self.look()["state"], "current")
        self.commit({"app.py": "print('later')\n"})
        st = self.look()
        self.assertEqual((st["state"], st["main"]["ahead"]), ("unlogged", 1))   # commits after the release, no entry

    def test_view_of_a_train_waiting_for_approval(self):
        self.repo()
        tr = self.run_until(rt.start("demo", "admin")["id"], ("awaiting_approval",))
        r = self.one()
        t = r["train"]
        self.assertEqual((t["id"], t["state"], t["version"], t["tag"]), (tr["id"], "awaiting_approval", "1.3.0", "v1.3.0"))
        self.assertEqual(t["commit"], tr["commit"][:12])
        self.assertEqual(t["phrase"], "demo@%s v1.3.0" % tr["commit"][:12])
        self.assertEqual([p["status"] for p in t["pipeline"]], ["done", "done", "current", "pending", "pending", "pending", "pending"])
        self.assertEqual([s["status"] for s in t["steps"]], ["green"] * 4 + ["after_publish"])   # + release check later
        self.assertIn("make test", t["steps"][3]["log"])               # the washed excerpt of the step log
        self.assertEqual(r["blocker"]["code"], "approval")
        self.assertEqual(r["blocker"]["on_it"], "admin")
        self.assertEqual(r["actions"], {"start": False, "refresh": True, "cancel": True, "approve": True})
        self.clock.t += 3 * 3600
        self.assertEqual(self.one()["train"]["hours"], 3.0)
        self.svc.tick()                                                 # stall event fires once
        self.assertEqual(self.one()["blocker"]["code"], "stalled")

    def test_running_step_and_red_step_with_reason(self):
        self.ex.rc["make test"] = 1
        self.repo()
        tid = rt.start("demo", "admin")["id"]
        for _ in range(6):
            tr = self.svc.step(tid)
            r = self.one()
            if any(s["status"] == "running" for s in r["train"]["steps"]):
                break
        self.assertIn("running", [s["status"] for s in r["train"]["steps"]])
        self.assertEqual(r["train"]["pipeline"][1]["status"], "current")
        tr = self.run_until(tid, ("red",))
        r = self.one()
        self.assertEqual([s["status"] for s in r["train"]["steps"]][3], "red")
        self.assertEqual(r["train"]["pipeline"][1]["status"], "failed")
        self.assertEqual(r["blocker"]["code"], "red")
        self.assertIn("make test", r["blocker"]["detail"])
        self.assertTrue(r["actions"]["start"])                          # a new train may be started after a red one

    def test_failed_train_names_the_reason_and_current_repo_hides_old_trouble(self):
        self.repo()
        tid = rt.start("demo", "admin")["id"]
        self.run_until(tid, ("awaiting_approval",))
        self.forge.tags["v1.3.0"] = "0" * 40                            # somebody tagged another commit meanwhile
        self.approve(tid)
        tr = self.run_until(tid, ("failed",))
        r = self.one()
        self.assertEqual(r["blocker"]["code"], "failed")
        self.assertIn("never moves a tag", r["blocker"]["detail"])
        self.assertEqual(r["train"]["state"], "failed")

    def test_washing_changelog_logs_errors_and_the_forge_token(self):
        self.repo()
        self.commit({"CHANGELOG.md": CHANGELOG.replace("- A new thing.", "- A new thing, key " + "a1" * 20)})
        st = self.look()
        self.assertIn("[redacted:", st["unreleased"]["shown"][0]["text"])
        self.assertNotIn("a1a1a1a1", json.dumps(st))
        tr = self.run_until(rt.start("demo", "admin")["id"], ("awaiting_approval",))
        with open(os.path.join(rt.train_dir(tr["id"]), "step-4.log"), "a") as f:
            f.write("calling forge with %s now\nAuthorization: Bearer %s\n" % (TOKEN, "z" * 30))
        text = json.dumps(self.doc())
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("z" * 30, text)
        self.svc.secrets = lambda: (TOKEN,)
        with mock.patch.object(self.forge, "latest_tag", side_effect=fforge.ForgeError("boom " + TOKEN + " https://u:pw@h.example/x")):
            st = self.look()
        self.assertFalse(st["ok"])
        self.assertNotIn(TOKEN, json.dumps(st))
        self.assertNotIn("pw@", json.dumps(st))

    def test_unreadable_repo_is_shown_as_such_with_the_last_good_look(self):
        self.repo()
        self.look()
        with mock.patch.object(self.forge, "latest_tag", side_effect=fforge.ForgeError("rate limited", 403)):
            st = self.look()
        self.assertFalse(st["ok"])
        self.assertTrue(st["stale"])
        self.assertEqual(st["main"]["version"], "1.2.0")               # what was known stays visible
        r = self.one()
        self.assertEqual(r["blocker"]["code"], "forge_error")
        self.assertIn("rate limited", r["blocker"]["detail"])

    def test_paused_disabled_and_kind_none(self):
        from firm import register
        self.repo()
        register.set_off(rt.SERVICE, True, actor="test")
        r = self.one()
        self.assertEqual(r["blocker"]["code"], "paused")
        register.set_off(rt.SERVICE, False, actor="test")
        self.repo(enabled=False)
        r = self.one()
        self.assertEqual((r["blocker"]["code"], r["actions"]["start"]), ("disabled", False))
        self.repo(enabled=True, release_kind="none", version_files=[], gate=[])
        r = self.one()
        self.assertEqual((r["blocker"]["code"], r["actions"]["start"]), ("kind_none", False))

    def test_no_container_runtime_is_a_named_block(self):
        self.svc.executor = None
        self.repo()
        tid = rt.start("demo", "admin")["id"]
        for _ in range(6):
            self.svc.step(tid)
        r = self.one()
        self.assertEqual(rt.get_train(tid)["state"], "gating")
        self.assertEqual(r["blocker"]["code"], "no_runtime")

    def test_the_tick_looks_by_itself_and_on_request_only_the_tick_does_the_work(self):
        from firm import release_view as rv
        self.repo()
        self.assertEqual(self.svc.status, {})
        self.svc.tick()
        self.assertEqual(self.svc.status["demo"]["state"], "unreleased")
        calls = len(self.forge.calls)
        before = self.svc.status["demo"]["fetched_at"]
        self.clock.t += 20
        self.svc.tick()
        self.assertEqual(self.svc.status["demo"]["fetched_at"], before)   # not again before the interval
        rv.request_refresh(self.svc, "demo")
        self.assertTrue(self.one()["refreshing"])
        self.svc.tick()
        self.assertNotEqual(self.svc.status["demo"]["fetched_at"], before)
        self.assertFalse(self.one()["refreshing"])
        self.clock.t += rv.STATUS_EVERY_S + 1
        self.svc.tick()
        self.assertEqual(len(self.forge.calls), calls)                    # looking never creates anything

    def test_a_token_or_member_never_gets_buttons(self):
        self.repo()
        for user in ({"name": "m", "role": "member"}, {"name": "c", "api": True, "role": "admin"}):
            d = self.doc(user=user)
            self.assertFalse(d["can_write"])
            self.assertEqual(set(d["repos"][0]["actions"].values()) - {False}, set())


class Confirmation(GitCase):
    def test_confirmation_rules(self):
        self.repo()
        tr = self.run_until(rt.start("demo", "admin")["id"], ("awaiting_approval",))
        for bad in (None, "", "made-up"):
            with self.assertRaises(rt.TrainError) as e:
                rt.approve(tr["id"], "admin", bad)
            self.assertEqual(e.exception.status, 403)
        c = rt.begin_confirm(tr["id"], "admin")
        self.assertIn(tr["commit"][:12], c["phrase"])
        with self.assertRaises(rt.TrainError):
            rt.approve(tr["id"], "other-admin", c["token"])                 # bound to the user ...
        with self.assertRaises(rt.TrainError):
            rt.approve(tr["id"], "admin", c["token"])                       # ... and single use (the try above used it)
        c = rt.begin_confirm(tr["id"], "admin")
        with mock.patch("firm.release_train.time.time", return_value=__import__("time").time() + rt.CONFIRM_S + 5):
            with self.assertRaises(rt.TrainError):
                rt.approve(tr["id"], "admin", c["token"])                   # expired
        c = rt.begin_confirm(tr["id"], "admin")
        self.assertEqual(rt.approve(tr["id"], "admin", c["token"])["state"], "tagging")


# ---------------------------------------------------------------- adapters: no token in argv, URLs or logs

class Adapters(unittest.TestCase):
    def test_git_gets_the_token_only_through_its_environment(self):
        seen = []

        def fake_run(argv, **kw):
            seen.append((argv, kw.get("env") or {}))
            return subprocess.CompletedProcess(argv, 0, "", "")

        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        m = mirror.GitMirror(t, lambda r: "https://forge.example/owner/demo.git", lambda: TOKEN)
        repo = {"id": "demo", "default_branch": "main"}
        with mock.patch("firm.mirror.subprocess.run", fake_run):
            m._git(repo, ["fetch", "https://forge.example/owner/demo.git"], auth=True)
            m.push(repo, "a" * 40, "main")
        self.assertTrue(seen)
        for argv, env in seen:
            self.assertFalse(any(TOKEN in a for a in argv), argv)
        auth = [env for argv, env in seen if "GIT_CONFIG_VALUE_0" in env]
        self.assertTrue(auth)
        self.assertEqual(auth[0]["GIT_CONFIG_KEY_0"], "http.https://forge.example/.extraheader")
        self.assertNotIn(TOKEN, auth[0]["GIT_CONFIG_VALUE_0"])                      # base64, header only
        self.assertEqual(mirror.auth_env("http://forge.example/x.git", TOKEN), {})   # never over plain http
        self.assertEqual(mirror.auth_env("/local/path", TOKEN), {})

    def test_git_errors_are_washed(self):
        m = mirror.GitMirror("/tmp", lambda r: "x", lambda: TOKEN)
        self.assertEqual(m._wash("fatal: %s denied" % TOKEN, TOKEN, {}), "fatal: *** denied")

    def test_http_forge_header_body_and_redirect(self):
        reqs = []

        class Resp(io.BytesIO):
            status = 201

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            reqs.append(req)
            if req.full_url.endswith("/assets/9"):
                hdrs = {"Location": "https://storage.example/signed?x=1"}
                raise urllib.error.HTTPError(req.full_url, 302, "Found", hdrs, None)
            if req.full_url.startswith("https://storage.example/"):
                return Resp(b"blob")
            if req.full_url.endswith("/git/ref/tags/v9.9.9"):
                raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(b"{}"))
            return Resp(json.dumps({"object": {"type": "commit", "sha": "b" * 40}}).encode())

        f = fforge.HttpForge("https://api.forge.example", lambda: TOKEN, opener=opener)
        self.assertIsNone(f.get_tag("owner/demo", "v9.9.9"))
        f.create_tag("owner/demo", "v1.0.0", "a" * 40)
        tag_req = reqs[-1]
        self.assertEqual(json.loads(tag_req.data), {"ref": "refs/tags/v1.0.0", "sha": "a" * 40})
        self.assertEqual(tag_req.get_header("Authorization"), "Bearer " + TOKEN)
        for r in reqs:
            self.assertNotIn(TOKEN, r.full_url)
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        f.download_asset("owner/demo", {"url": "https://api.forge.example/repos/owner/demo/releases/assets/9"},
                         os.path.join(t, "a"))
        self.assertIsNone(reqs[-1].get_header("Authorization"))                     # storage host gets no token
        with open(os.path.join(t, "a"), "rb") as fh:
            self.assertEqual(fh.read(), b"blob")
        with self.assertRaises(fforge.ForgeError):
            f.download_asset("owner/demo", {"url": "https://elsewhere.example/x"}, os.path.join(t, "b"))
        with self.assertRaises(fforge.ForgeError):
            f.create_tag("owner/demo", "v1", "not-a-sha")
        with self.assertRaises(fforge.ForgeError):
            fforge.HttpForge("http://api.forge.example", lambda: TOKEN)

    def test_forge_reads_retry_transient_failures_only(self):
        pauses = []
        orig = fforge._sleep
        fforge._sleep = pauses.append
        self.addCleanup(setattr, fforge, "_sleep", orig)
        calls = []

        class Resp:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b"{}"

        def flaky(req, timeout=None):
            calls.append(req.get_method())
            if len(calls) < 3:
                raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, io.BytesIO(b"{}"))
            return Resp()

        f = fforge.HttpForge("https://api.forge.example", lambda: TOKEN, opener=flaky)
        self.assertEqual(f._call("GET", "/x"), {})
        self.assertEqual((len(calls), pauses), (3, [10, 30]))
        for code in (401, 403, 404, 422):              # never a retry
            del calls[:]
            del pauses[:]

            def nope(req, timeout=None, code=code):
                calls.append(1)
                raise urllib.error.HTTPError(req.full_url, code, "no", {}, io.BytesIO(b"{}"))
            g = fforge.HttpForge("https://api.forge.example", lambda: TOKEN, opener=nope)
            with self.assertRaises(fforge.ForgeError):
                g._call("GET", "/x")
            self.assertEqual((len(calls), pauses), (1, []))
        del calls[:]
        del pauses[:]

        def down(req, timeout=None):
            calls.append(1)
            raise urllib.error.URLError("down")
        h = fforge.HttpForge("https://api.forge.example", lambda: TOKEN, opener=down)
        with self.assertRaises(fforge.ForgeError):
            h._call("POST", "/x", body={})                 # writes are never repeated
        self.assertEqual(len(calls), 1)
        with self.assertRaises(fforge.ForgeError):
            h._call("GET", "/x")
        self.assertEqual(pauses, [10, 30, 90])

    def test_forge_error_text_never_carries_the_token(self):
        fforge._sleep, orig = (lambda s: None), fforge._sleep
        self.addCleanup(setattr, fforge, "_sleep", orig)

        def opener(req, timeout=None):
            raise urllib.error.URLError("bad %s" % TOKEN)

        f = fforge.HttpForge("https://api.forge.example", lambda: TOKEN, opener=opener)
        with self.assertRaises(fforge.ForgeError) as e:
            f.latest_tag("owner/demo")
        self.assertNotIn(TOKEN, str(e.exception))

    def test_api_for(self):
        self.assertEqual(fforge.api_for("https://github.com"), "https://api.github.com")
        self.assertEqual(fforge.api_for("https://forge.example"), "https://forge.example/api/v3")


class SafeExtract(unittest.TestCase):
    def tar(self, members):
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        path = os.path.join(t, "a.tar")
        with tarfile.open(path, "w") as tf:
            for name, kind, extra in members:
                info = tarfile.TarInfo(name)
                if kind == "sym":
                    info.type, info.linkname = tarfile.SYMTYPE, extra
                    tf.addfile(info)
                else:
                    info.size = len(extra)
                    tf.addfile(info, io.BytesIO(extra))
        return path, os.path.join(t, "out")

    def test_unsafe_entries_are_refused(self):
        for members in ([("../evil", "file", b"x")], [("/abs", "file", b"x")],
                        [("ok/link", "sym", "../../outside")]):
            arc, out = self.tar(members)
            with self.assertRaises(rt.TrainError, msg=members):
                rt.safe_extract(arc, out)

    def test_single_top_folder_is_entered(self):
        arc, out = self.tar([("demo-1/pyproject.toml", "file", b'version = "1"\n')])
        self.assertTrue(rt.safe_extract(arc, out).endswith("demo-1"))


# ---------------------------------------------------------------- API (switch, roles, approval flow)

class Api(GitCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("AIWERKSTATT_BACKGROUND", "off")     # no live loops next to the tests
        try:
            import app as wk                         # noqa: F401
            import store as appstore
        except Exception as e:   # noqa: BLE001
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.wk = wk
        cls.admin = wk.app.test_client()
        with cls.admin.session_transaction() as s:
            s["user"] = [u for u in appstore.list_users() if u["role"] == "admin"][0]["name"]
        if not appstore.get_user("train-member"):
            appstore.add_user("train-member", "482917", role="member")
        cls.member = wk.app.test_client()
        with cls.member.session_transaction() as s:
            s["user"] = "train-member"
        cls.anon = wk.app.test_client()
        names = {t["name"] for t in appstore.api_token_list()}
        for name in ("train-coord", "train-chain"):
            if name in names:
                appstore.api_token_delete(name)
        cls.coord = appstore.api_token_create("train-coord", "coordinator")
        cls.chain = appstore.api_token_create("train-chain", "chain")

    def setUp(self):
        super().setUp()
        p = mock.patch.object(self.wk, "TRAINS", self.svc)
        p.start()
        self.addCleanup(p.stop)

    def b(self, tok):
        return {"Authorization": "Bearer " + tok}

    BODY = {"remote": "owner/demo", "release_kind": "release", "version_files": ["pyproject.toml"],
            "gate": [{"kind": "on_branch"}, {"kind": "version"}, {"kind": "leak_scan"}]}

    def test_switch_off_everything_is_404(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            for method, url in (("get", "/api/firm/repos"), ("put", "/api/firm/repos/demo"),
                                ("get", "/api/firm/trains"), ("post", "/api/firm/repos/demo/train"),
                                ("post", "/api/firm/trains/1/approve")):
                self.assertEqual(getattr(self.admin, method)(url, json={}).status_code, 404, url)
            self.assertEqual(self.svc.tick(), {})
        self.assertFalse(os.path.exists(self.path), "switched off, nothing created the tables")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_TRAINS": "off"}):
            self.assertEqual(self.admin.get("/api/firm/repos").status_code, 404)

    def test_roles(self):
        self.assertEqual(self.admin.put("/api/firm/repos/demo", json=self.BODY).status_code, 200)
        for url in ("/api/firm/repos", "/api/firm/trains"):
            self.assertEqual(self.anon.get(url).status_code, 401)
            self.assertEqual(self.member.get(url).status_code, 403)
            self.assertEqual(self.anon.get(url, headers=self.b(self.coord)).status_code, 200)
            self.assertEqual(self.anon.get(url, headers=self.b(self.chain)).status_code, 401)
        for method, url in (("put", "/api/firm/repos/demo"), ("delete", "/api/firm/repos/demo"),
                            ("post", "/api/firm/repos/demo/train"), ("post", "/api/firm/trains/1/cancel"),
                            ("post", "/api/firm/trains/1/confirm"), ("post", "/api/firm/trains/1/approve"),
                            ("get", "/api/firm/trains/1/log/1")):
            self.assertIn(getattr(self.anon, method)(url, json=self.BODY, headers=self.b(self.coord)).status_code,
                          (401, 403), url)
            self.assertEqual(getattr(self.member, method)(url, json=self.BODY).status_code, 403, url)

    def test_admin_flow_through_the_api(self):
        r = self.admin.put("/api/firm/repos/demo", json=self.BODY)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.admin.put("/api/firm/repos/demo", json=dict(self.BODY, remote="x")).status_code, 400)
        r = self.admin.post("/api/firm/repos/demo/train")
        self.assertEqual(r.status_code, 201, r.get_json())
        tid = r.get_json()["id"]
        self.assertEqual(self.admin.post("/api/firm/repos/demo/train").status_code, 409)    # one train per repo
        tr = self.run_until(tid, ("awaiting_approval",))
        r = self.admin.post("/api/firm/trains/%d/approve" % tid, json={})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["confirm_required"], True)
        self.assertEqual(self.admin.post("/api/firm/trains/%d/approve" % tid, json={"confirm": "x"}).status_code, 403)
        c = self.admin.post("/api/firm/trains/%d/confirm" % tid).get_json()
        r = self.admin.post("/api/firm/trains/%d/approve" % tid, json={"confirm": c["token"]})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["state"], "tagging")
        self.run_until(tid, ("published",))
        d = self.anon.get("/api/firm/trains/%d" % tid, headers=self.b(self.coord)).get_json()
        self.assertEqual((d["state"], d["tag"]), ("published", "v1.3.0"))
        log = self.admin.get("/api/firm/trains/%d/log/1" % tid).get_json()
        self.assertIn("default branch", log["tail"])
        repos = self.admin.get("/api/firm/repos").get_json()
        self.assertEqual([x["id"] for x in repos["repos"]], ["demo"])
        self.assertEqual(repos["open"], {})

    def test_releases_document_roles_and_refresh(self):
        self.assertEqual(self.admin.put("/api/firm/repos/demo", json=self.BODY).status_code, 200)
        self.assertEqual(self.anon.get("/api/firm/releases").status_code, 401)
        self.assertEqual(self.member.get("/api/firm/releases").status_code, 403)
        self.assertEqual(self.anon.get("/api/firm/releases", headers=self.b(self.chain)).status_code, 401)
        d = self.anon.get("/api/firm/releases", headers=self.b(self.coord)).get_json()
        self.assertEqual((d["format"], d["can_write"]), ("releases/1", False))
        self.assertFalse(any(d["repos"][0]["actions"].values()))
        d = self.admin.get("/api/firm/releases").get_json()
        self.assertTrue(d["can_write"])
        self.assertIsNone(d["repos"][0]["status"])
        self.assertEqual(self.admin.post("/api/firm/repos/nope/refresh").status_code, 404)
        for who in (self.member, self.anon):
            self.assertIn(who.post("/api/firm/repos/demo/refresh").status_code, (401, 403))
        self.assertIn(self.anon.post("/api/firm/repos/demo/refresh", headers=self.b(self.coord)).status_code, (401, 403))
        r = self.admin.post("/api/firm/repos/demo/refresh")
        self.assertEqual(r.status_code, 202)
        self.assertTrue(self.admin.get("/api/firm/releases").get_json()["repos"][0]["refreshing"])
        self.svc.tick()
        d = self.admin.get("/api/firm/releases").get_json()["repos"][0]
        self.assertEqual((d["status"]["state"], d["refreshing"]), ("unreleased", False))
        self.assertTrue(d["actions"]["start"])

    def test_releases_switch_off_is_404(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_TRAINS": "off"}):
            self.assertEqual(self.admin.get("/api/firm/releases").status_code, 404)
            self.assertEqual(self.admin.post("/api/firm/repos/demo/refresh").status_code, 404)


if __name__ == "__main__":
    unittest.main()
