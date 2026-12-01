"""Updater proof: target is the published release tag (never the branch head), git and
archive (release zip) installs, checksum and version checks, backup, rollback, data kept.

Runs scripts/self-update.sh against a throw-away git origin, a local "releases" folder
(release info JSON + archive + .sha256, served via file:// URLs) and a fake `docker`
(no network, no Docker socket).

Run: cd backend && python3 -m unittest tests.test_self_update_script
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

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPT = os.path.join(ROOT, "scripts", "self-update.sh")
GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
               GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")

FAKE_DOCKER = """#!/bin/sh
echo "$@" >> "$FAKE_LOG"
case "$*" in
  *build*) if [ -f "$UPDATE_PROJECT/BROKEN" ]; then echo "build failed" >&2; exit 1; fi ;;
esac
exit 0
"""


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, env=GIT_ENV, check=True,
                          capture_output=True, text=True).stdout.strip()


def pyproject(version):
    return '[project]\nname = "x"\nversion = "%s"\n' % version


def sha256(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def snapshot(root):
    """Every file below root except the updater's own work folder: path -> content hash."""
    out = {}
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if not (d == root and x == ".update")]
        for f in files:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root)] = sha256(p)
    return out


class Harness(unittest.TestCase):
    """A publisher repo with tags, a release folder (what the forge serves) and the API answer."""

    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="aiw-selfupd-")
        self.addCleanup(shutil.rmtree, self.t, True)
        self.origin = os.path.join(self.t, "origin.git")
        self.work = os.path.join(self.t, "work")      # the publisher
        self.releases = os.path.join(self.t, "releases")
        self.latest = os.path.join(self.t, "latest.json")
        os.makedirs(self.releases)
        git(self.t, "init", "-q", "--bare", "-b", "main", self.origin)
        git(self.t, "clone", "-q", self.origin, self.work)
        git(self.work, "checkout", "-q", "-b", "main")
        self.publish("1.0.0")
        self.bin = os.path.join(self.t, "bin")
        os.makedirs(self.bin)
        d = os.path.join(self.bin, "docker")
        open(d, "w").write(FAKE_DOCKER)
        os.chmod(d, 0o755)
        self.log = os.path.join(self.t, "docker.log")
        open(self.log, "w").close()

    # --- publisher side ---
    def publish(self, version, broken=False, tag=True, promote=True, extra=None, drop=()):
        w = self.work
        open(os.path.join(w, "pyproject.toml"), "w").write(pyproject(version))
        open(os.path.join(w, "docker-compose.yml"), "w").write("name: x\n")
        os.makedirs(os.path.join(w, "scripts"), exist_ok=True)
        open(os.path.join(w, "scripts", "self-update.sh"), "w").write("# v%s\n" % version)
        for name, text in (extra or {}).items():
            open(os.path.join(w, name), "w").write(text)
        for name in drop:
            if os.path.exists(os.path.join(w, name)):
                os.remove(os.path.join(w, name))
        bp = os.path.join(w, "BROKEN")
        if broken:
            open(bp, "w").write("x")
        elif os.path.exists(bp):
            os.remove(bp)
        git(w, "add", "-A")
        git(w, "commit", "-q", "-m", "v" + version)
        git(w, "push", "-q", "origin", "main")
        if tag:
            git(w, "tag", "v" + version)
            git(w, "push", "-q", "origin", "v" + version)
            self.release_assets(version)
            if promote:
                self.set_latest("v" + version)

    def release_assets(self, version):
        """What release.yml publishes: aiwerkstatt-<v>.tar.gz and its .sha256 file."""
        d = os.path.join(self.releases, "v" + version)
        os.makedirs(d, exist_ok=True)
        arc = os.path.join(d, "aiwerkstatt-%s.tar.gz" % version)
        git(self.work, "archive", "--format=tar.gz", "--prefix=aiwerkstatt-%s/" % version, "-o", arc, "v" + version)
        self.write_sha(version)

    def write_sha(self, version, digest=None):
        d = os.path.join(self.releases, "v" + version)
        arc = os.path.join(d, "aiwerkstatt-%s.tar.gz" % version)
        open(arc + ".sha256", "w").write("%s  aiwerkstatt-%s.tar.gz\n" % (digest or sha256(arc), version))

    def set_latest(self, tag):
        # pretty-printed like the forge's API answer, with other keys around tag_name
        open(self.latest, "w").write(json.dumps({"url": "x", "tag_name": tag, "name": tag, "body": "notes",
                                                 "prerelease": False}, indent=2))

    # --- running the updater ---
    def run_update(self, proj, health="ok", **extra_env):
        cmd = {"ok": "echo '{\"version\": \"'$(sed -n 's/^version *= *\"\\(.*\\)\"/\\1/p' %s/pyproject.toml)'\"}'" % proj,
               "down": "false"}[health]
        env = dict(os.environ, UPDATE_PROJECT=proj, DOCKER_BIN=os.path.join(self.bin, "docker"),
                   FAKE_LOG=self.log, HEALTH_CMD=cmd, HEALTH_TRIES="2", HEALTH_WAIT="0",
                   UPDATE_API="file://" + self.latest, UPDATE_DOWNLOAD_BASE="file://" + self.releases,
                   GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null",
                   HOME=self.t, PATH=os.environ["PATH"])
        env.update(extra_env)
        return subprocess.run(["sh", SCRIPT], env=env, capture_output=True, text=True, timeout=60)

    def dockerlog(self):
        return open(self.log).read()

    def version(self, proj):
        return open(os.path.join(proj, "pyproject.toml")).read()

    def last_result(self, proj):
        return open(os.path.join(proj, ".update", "last-result")).read()

    def add_user_data(self, proj):
        os.makedirs(os.path.join(proj, "data", "nested"), exist_ok=True)
        open(os.path.join(proj, "data", "aiwerkstatt.db"), "w").write("user data")
        open(os.path.join(proj, "data", "nested", "q.json"), "w").write("{}")
        open(os.path.join(proj, ".env"), "w").write("AIWERKSTATT_PORT=8095\n")

    def assert_data_kept(self, proj):
        self.assertEqual(open(os.path.join(proj, "data", "aiwerkstatt.db")).read(), "user data")
        self.assertEqual(open(os.path.join(proj, "data", "nested", "q.json")).read(), "{}")
        self.assertEqual(open(os.path.join(proj, ".env")).read(), "AIWERKSTATT_PORT=8095\n")


class GitInstall(Harness):
    def setUp(self):
        super().setUp()
        self.proj = os.path.join(self.t, "project")   # the running install (git clone)
        git(self.t, "clone", "-q", self.origin, self.proj)
        with open(os.path.join(self.proj, ".git", "info", "exclude"), "a") as f:
            f.write(".env\ndata/\n")
        self.add_user_data(self.proj)

    def head(self):
        return git(self.proj, "rev-parse", "HEAD")

    def upd(self, **k):
        return self.run_update(self.proj, **k)

    # --- pre-check: nothing is touched ---
    def test_up_to_date_changes_nothing(self):
        before = self.head()
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.head(), before)
        self.assertEqual(self.dockerlog(), "")
        self.assertTrue(self.last_result(self.proj).startswith("0 "))

    def test_branch_head_without_release_is_not_taken(self):
        # main moves on, but nothing new is released: the install must stay where it is
        before = self.head()
        self.publish("1.1.0", tag=False)
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.head(), before)
        self.assertEqual(self.dockerlog(), "")

    def test_tagged_but_not_promoted_is_not_taken(self):
        before = self.head()
        self.publish("1.1.0", promote=False)    # pre-release: releases/latest still names 1.0.0
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.head(), before)

    def test_older_release_is_refused(self):
        self.publish("0.9.0")  # fast-forward, but the version goes backwards
        before = self.head()
        r = self.upd()
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertEqual(self.head(), before)
        self.assertEqual(self.dockerlog(), "")

    def test_dirty_checkout_is_refused(self):
        self.publish("1.1.0")
        open(os.path.join(self.proj, "pyproject.toml"), "a").write("# local edit\n")
        r = self.upd()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(self.dockerlog(), "")

    def test_diverged_checkout_is_refused(self):
        open(os.path.join(self.proj, "local.txt"), "w").write("x")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "local")
        self.publish("1.1.0")
        before = self.head()
        r = self.upd()
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.head(), before)

    def test_unreachable_remote_changes_nothing(self):
        self.publish("1.1.0")
        git(self.proj, "remote", "set-url", "origin", os.path.join(self.t, "missing.git"))
        before = self.head()
        r = self.upd()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(self.head(), before)

    def test_unreachable_release_info_changes_nothing(self):
        self.publish("1.1.0")
        os.remove(self.latest)
        before = self.head()
        r = self.upd()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(self.head(), before)

    def test_tag_with_other_version_inside_is_refused(self):
        self.publish("1.0.5", tag=False)
        git(self.work, "tag", "v1.1.0")             # label 1.1.0, inside 1.0.5
        git(self.work, "push", "-q", "origin", "v1.1.0")
        self.set_latest("v1.1.0")
        before = self.head()
        r = self.upd()
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertIn("version inside", r.stderr)
        self.assertEqual(self.head(), before)

    # --- the happy path: exactly the tag commit, backup, data kept ---
    def test_good_update_goes_to_the_tag_not_the_branch_head(self):
        old = self.head()
        self.publish("1.1.0")
        tag_commit = git(self.work, "rev-parse", "v1.1.0^{commit}")
        self.publish("1.2.0", tag=False)            # main is ahead of the release
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.head(), tag_commit)
        self.assertIn('version = "1.1.0"', self.version(self.proj))
        self.assertEqual(git(self.proj, "rev-parse", "--abbrev-ref", "HEAD"), "main")   # still on the branch
        self.assertEqual(git(self.proj, "rev-parse", "refs/aiwerkstatt/pre-update"), old)
        self.assertEqual(open(os.path.join(self.proj, ".git", "aiwerkstatt-update-previous")).read().strip(), old)
        log = self.dockerlog()
        self.assertIn("build web agent-runner", log)
        self.assertIn("up -d --no-deps web", log)   # only web is recreated
        self.assert_data_kept(self.proj)
        self.assertIn("updated 1.0.0 -> 1.1.0", self.last_result(self.proj))

    def test_detached_checkout_follows_the_tag(self):
        git(self.proj, "checkout", "-q", "--detach", "v1.0.0")
        self.publish("1.1.0")
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.head(), git(self.work, "rev-parse", "v1.1.0^{commit}"))

    # --- broken package: old version stays ---
    def test_broken_build_rolls_back(self):
        old = self.head()
        self.publish("1.1.0", broken=True)
        r = self.upd()
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertEqual(self.head(), old)
        self.assertIn('version = "1.0.0"', self.version(self.proj))
        self.assertIn("ROLLBACK", r.stderr)
        self.assertIn("rolled back", r.stderr)
        self.assert_data_kept(self.proj)
        self.assertTrue(self.last_result(self.proj).startswith("10 "))

    def test_new_version_not_answering_rolls_back(self):
        old = self.head()
        self.publish("1.1.0")
        r = self.upd(health="down")
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertEqual(self.head(), old)
        self.assertIn("did not answer", r.stderr)
        self.assert_data_kept(self.proj)

    def test_second_run_while_one_runs_is_refused(self):
        self.publish("1.1.0")
        os.makedirs(os.path.join(self.proj, ".update", "lock"))
        before = self.head()
        r = self.upd()
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertEqual(self.head(), before)


class ArchiveInstall(Harness):
    """The README's main path: the release unpacked into a folder, no .git."""

    def setUp(self):
        super().setUp()
        self.proj = os.path.join(self.t, "install")
        os.makedirs(self.proj)
        arc = os.path.join(self.releases, "v1.0.0", "aiwerkstatt-1.0.0.tar.gz")
        with tarfile.open(arc) as tf:
            tf.extractall(self.t)
        os.rmdir(self.proj)
        os.rename(os.path.join(self.t, "aiwerkstatt-1.0.0"), self.proj)
        self.add_user_data(self.proj)
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".git")))

    def upd(self, **k):
        return self.run_update(self.proj, **k)

    def assert_unchanged(self, before, r):
        self.assertEqual(snapshot(self.proj), before, r.stdout + r.stderr)
        self.assertEqual(self.dockerlog(), "")

    def test_good_archive_update_swaps_and_keeps_data(self):
        self.publish("1.1.0", extra={"NEW.txt": "new file"})
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('version = "1.1.0"', self.version(self.proj))
        self.assertEqual(open(os.path.join(self.proj, "NEW.txt")).read(), "new file")
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".git")))
        self.assert_data_kept(self.proj)
        prev = os.path.join(self.proj, ".update", "previous")
        self.assertIn('version = "1.0.0"', open(os.path.join(prev, "pyproject.toml")).read())
        self.assertEqual(open(os.path.join(prev, ".aiwerkstatt-version")).read().strip(), "1.0.0")
        self.assertNotIn(".env", os.listdir(prev))
        self.assertNotIn("data", os.listdir(prev))
        manifest = open(os.path.join(self.proj, ".update", "manifest")).read().split()
        self.assertIn("NEW.txt", manifest)
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".update", "stage")))
        self.assertIn("up -d --no-deps web", self.dockerlog())
        self.assertIn("updated 1.0.0 -> 1.1.0", self.last_result(self.proj))

    def test_branch_head_is_not_taken(self):
        before = snapshot(self.proj)
        self.publish("1.1.0", tag=False)
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_unchanged(before, r)

    def test_wrong_checksum_changes_nothing(self):
        self.publish("1.1.0")
        self.write_sha("1.1.0", digest="0" * 64)
        before = snapshot(self.proj)
        r = self.upd()
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        self.assertIn("checksum mismatch", r.stderr)
        self.assert_unchanged(before, r)
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".update", "stage")))

    def test_missing_checksum_file_changes_nothing(self):
        self.publish("1.1.0")
        os.remove(os.path.join(self.releases, "v1.1.0", "aiwerkstatt-1.1.0.tar.gz.sha256"))
        before = snapshot(self.proj)
        r = self.upd()
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        self.assertIn("no checksum file", r.stderr)
        self.assert_unchanged(before, r)

    def _forge_archive(self, version, members):
        """An archive labelled <version> with hand-made members (name -> text)."""
        d = os.path.join(self.releases, "v" + version)
        os.makedirs(d, exist_ok=True)
        arc = os.path.join(d, "aiwerkstatt-%s.tar.gz" % version)
        with tarfile.open(arc, "w:gz") as tf:
            for name, text in members.items():
                data = text.encode()
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
        self.write_sha(version)
        self.set_latest("v" + version)

    def test_other_version_inside_the_archive_changes_nothing(self):
        p = "aiwerkstatt-1.1.0/"
        self._forge_archive("1.1.0", {p + "pyproject.toml": pyproject("1.0.9"), p + "docker-compose.yml": "x",
                                      p + "scripts/self-update.sh": "x"})
        before = snapshot(self.proj)
        r = self.upd()
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assert_unchanged(before, r)

    def test_path_outside_the_release_folder_changes_nothing(self):
        p = "aiwerkstatt-1.1.0/"
        self._forge_archive("1.1.0", {p + "pyproject.toml": pyproject("1.1.0"), p + "docker-compose.yml": "x",
                                      p + "scripts/self-update.sh": "x", p + "../escape.txt": "x"})
        before = snapshot(self.proj)
        r = self.upd()
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        self.assert_unchanged(before, r)
        self.assertFalse(os.path.exists(os.path.join(self.t, "escape.txt")))

    def test_broken_build_restores_the_old_files(self):
        before = snapshot(self.proj)
        self.publish("1.1.0", broken=True, extra={"NEW.txt": "new"})
        r = self.upd()
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertEqual(snapshot(self.proj), before)      # exactly the old tree, new-only files gone
        self.assertIn("rolled back", r.stderr)
        self.assertTrue(self.last_result(self.proj).startswith("10 "))

    def test_new_version_not_answering_restores_the_old_files(self):
        before = snapshot(self.proj)
        self.publish("1.1.0")
        r = self.upd(health="down")
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertEqual(snapshot(self.proj), before)
        self.assertIn("did not answer", r.stderr)

    def test_files_dropped_by_a_release_disappear_on_the_next_update(self):
        self.publish("1.1.0", extra={"OLD.txt": "old"})
        self.assertEqual(self.upd().returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.proj, "OLD.txt")))
        self.publish("1.2.0", drop=("OLD.txt",))
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.proj, "OLD.txt")))
        self.assertTrue(os.path.exists(os.path.join(self.proj, ".update", "previous", "OLD.txt")))
        self.assert_data_kept(self.proj)


class Wiring(unittest.TestCase):
    """The search can be switched off: covered by tests.test_update_check_switch; this pins the wiring."""

    def test_switch_is_wired_through_compose_and_config(self):
        compose = open(os.path.join(ROOT, "docker-compose.yml")).read()
        cfg = open(os.path.join(ROOT, "backend", "config.py")).read()
        self.assertIn("AIWERKSTATT_UPDATE_CHECK", compose)
        self.assertIn("UPDATE_CHECK", cfg)

    def test_script_is_not_started_by_the_check(self):
        app = open(os.path.join(ROOT, "backend", "app.py")).read()
        start = app.index("def update_check")
        end = app.index("\ndef ", start + 1)        # the body of the check only
        body = app[start:end]
        self.assertNotIn("self-update.sh", body)
        self.assertNotIn("_start_updater", body)

    def test_target_is_the_released_tag(self):
        s = open(SCRIPT).read()
        self.assertIn("releases/latest", s)
        self.assertNotIn('git fetch "$REMOTE" "$BRANCH"', s)

    def test_release_publishes_a_checksum_file(self):
        wf = open(os.path.join(ROOT, ".github", "workflows", "release.yml")).read()
        self.assertIn("sha256sum", wf)
        self.assertIn(".tar.gz.sha256", wf)

    def test_work_folder_is_ignored(self):
        for f in (".gitignore", ".dockerignore"):
            lines = [x.strip().rstrip("/") for x in open(os.path.join(ROOT, f)).read().splitlines()]
            self.assertIn(".update", lines, f)


if __name__ == "__main__":
    unittest.main()
