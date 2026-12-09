"""Updater proof, way back: `self-update.sh --previous` (read only) and `--rollback`.

Same harness as tests.test_self_update_script (throw-away git origin, releases folder, fake docker). For git and
zip installs: after an update the previous version is named and comes back (data, .env, override kept), nothing to
go back to changes nothing, a silent health URL falls back to the version before the attempt, a service the old
version does not know is removed after the green way back, a running update locks it out.

Run: cd backend && python3 -m pytest -q -n 2 tests/test_self_update_script.py tests/test_self_update_rollback.py
"""
import hashlib
import os
import subprocess
import tarfile

from tests.test_self_update_script import BASE_COMPOSE, GIT_ENV, Harness, compose_with_extra, git, snapshot


def tree_hash(root):
    """Every file below root (the .update folder included): path -> content hash."""
    out = {}
    for d, _dirs, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
        if not files and not _dirs:
            out[os.path.relpath(d, root) + "/"] = ""
    return out


def files(root):
    """The working files of an install (no .update, no .git)."""
    return {k: v for k, v in snapshot(root).items() if not k.startswith(".git" + os.sep)}


class WayBack:
    """Mixed into the two install kinds below. Needs self.proj, self.snap() and self.upd(args=...)."""

    def back(self, **k):
        return self.upd(args=("--rollback",), **k)

    def previous(self):
        return self.upd(args=("--previous",))

    def update_to_1_1(self, **kw):
        self.publish("1.1.0", **kw)
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # (a) update, then back
    def test_previous_names_the_old_version_and_rollback_brings_it_back(self):
        override = os.path.join(self.proj, "docker-compose.override.yml")
        open(override, "w").write("services:\n  web:\n    environment:\n      MY_SETTING: \"1\"\n")
        before = self.snap()
        files_before = files(self.proj)
        self.update_to_1_1(extra={"NEW.txt": "new file"})
        self.assertTrue(os.path.exists(os.path.join(self.proj, "NEW.txt")))
        state = tree_hash(self.proj)
        r = self.previous()
        self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, "1.0.0", ""))
        self.assertEqual(tree_hash(self.proj), state)                       # the question writes nothing
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".update", "lock")))
        r = self.back()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.snap(), before)
        self.assertIn('version = "1.0.0"', self.version(self.proj))
        self.assertFalse(os.path.exists(os.path.join(self.proj, "NEW.txt")))
        self.assertEqual(files(self.proj), files_before)
        self.assert_data_kept(self.proj)
        self.assertIn("MY_SETTING", open(override).read())
        res = self.last_result(self.proj)
        self.assertTrue(res.startswith("0 "), res)
        self.assertIn("went back 1.1.0 -> 1.0.0", res)
        self.assertEqual(self.previous().stdout, "")                        # no second step back
        r = self.back()
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertEqual(self.snap(), before)
        self.assertNotIn("dockerproxy", self.up_line(self.dockerlog().split("compose up -d --no-deps firm web")[-1]))

    def test_after_going_back_the_update_works_again(self):
        self.update_to_1_1()
        self.assertEqual(self.back().returncode, 0)
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('version = "1.1.0"', self.version(self.proj))
        self.assertEqual(self.previous().stdout.strip(), "1.0.0")
        self.assert_data_kept(self.proj)

    # (b) nothing to go back to
    def test_without_a_previous_version_the_question_is_empty_and_rollback_changes_nothing(self):
        before = tree_hash(self.proj)
        r = self.previous()
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertEqual(tree_hash(self.proj), before)                      # not even a .update/last-result
        r = self.back()
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertIn("nothing to go back to", r.stderr)
        self.assertEqual(files(self.proj), {k: v for k, v in before.items() if not k.startswith((".update", ".git" + os.sep))})
        self.assertEqual(self.changing_calls(), [])
        self.assertEqual(self.containers(), self.initial)
        self.assertTrue(self.last_result(self.proj).startswith("5 "))

    # (c) the way back fails: the version before the attempt is restored
    def test_silent_health_url_falls_back_to_the_new_version(self):
        self.update_to_1_1(extra={"NEW.txt": "new file"})
        after = files(self.proj)
        prev_files = tree_hash(os.path.join(self.proj, ".update", "previous")) \
            if not os.path.isdir(os.path.join(self.proj, ".git")) else None
        containers = self.containers()
        head = self.snap()
        r = self.back(health="down")
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertIn("did not answer", r.stderr)
        self.assertEqual(files(self.proj), after)                        # byte for byte as before
        self.assertEqual(self.snap(), head)
        self.assertIn('version = "1.1.0"', self.version(self.proj))
        self.assertEqual(self.containers(), containers)
        res = self.last_result(self.proj)
        self.assertTrue(res.startswith("10 "), res)
        self.assertIn("rolled back to 1.1.0", res)
        self.assertEqual(self.previous().stdout.strip(), "1.0.0")           # the way back is still there
        if prev_files is not None:
            self.assertEqual(tree_hash(os.path.join(self.proj, ".update", "previous")), prev_files)
        self.assert_data_kept(self.proj)
        r = self.back()                                                     # and works once the app answers
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('version = "1.0.0"', self.version(self.proj))

    def test_failing_build_falls_back_to_the_new_version(self):
        self.update_to_1_1()
        after = files(self.proj)
        # the old release is broken: its tree carries BROKEN, which the fake docker's build rejects
        self.mark_previous_broken()
        r = self.back()
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertEqual(files(self.proj), after)
        self.assertIn('version = "1.1.0"', self.version(self.proj))

    # (d) a service the old version does not know is removed after the green way back
    def test_service_the_old_version_does_not_know_is_removed(self):
        self.update_to_1_1(compose=compose_with_extra())
        self.assertIn("extra", self.containers())
        r = self.back()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.containers()
        self.assertNotIn("extra", c)
        self.assertEqual(c["web"], self.initial["web"])                     # old web configuration back
        self.assertEqual(c["dockerproxy"], self.initial["dockerproxy"])
        self.assertEqual(open(os.path.join(self.proj, "docker-compose.yml")).read(), BASE_COMPOSE)
        self.assert_data_kept(self.proj)

    def test_failed_way_back_removes_nothing_of_the_running_stack(self):
        self.update_to_1_1(compose=compose_with_extra())
        containers = self.containers()
        r = self.back(health="down")
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertEqual(self.containers(), containers)                     # extra still there, web as it was

    # (e) locked
    def test_running_update_locks_the_way_back_out(self):
        self.update_to_1_1()
        os.makedirs(os.path.join(self.proj, ".update", "lock"))
        after = files(self.proj)
        calls = len(self.dockerlog().splitlines())
        r = self.back()
        self.assertEqual(r.returncode, 7, r.stdout + r.stderr)
        self.assertEqual(files(self.proj), after)
        self.assertEqual(len(self.dockerlog().splitlines()), calls)
        self.assertEqual(self.previous().stdout.strip(), "1.0.0")           # asking needs no lock

    # pre-check: nothing is touched
    def test_old_compose_that_does_not_fit_the_override_changes_nothing(self):
        self.update_to_1_1(compose=compose_with_extra())
        open(os.path.join(self.proj, "docker-compose.override.yml"), "w").write(
            "services:\n  extra:\n    environment:\n      MINE: \"1\"\n")
        after = files(self.proj)
        containers = self.containers()
        calls = self.changing_calls()
        r = self.back()
        self.assertEqual(r.returncode, 8, r.stdout + r.stderr)
        self.assertIn("docker-compose.override.yml", r.stderr)
        self.assertEqual(files(self.proj), after)
        self.assertEqual(self.containers(), containers)
        self.assertEqual(self.changing_calls(), calls)

    def test_compose_edited_in_place_is_refused(self):
        self.update_to_1_1()
        p = os.path.join(self.proj, "docker-compose.yml")
        open(p, "a").write("# my local edit\n")
        after = files(self.proj)
        calls = self.changing_calls()
        r = self.back()
        self.assertIn(r.returncode, (2, 8), r.stdout + r.stderr)
        self.assertEqual(files(self.proj), after)
        self.assertEqual(self.changing_calls(), calls)


class GitWayBack(WayBack, Harness):
    def setUp(self):
        super().setUp()
        self.proj = os.path.join(self.t, "project")
        git(self.t, "clone", "-q", self.origin, self.proj)
        with open(os.path.join(self.proj, ".git", "info", "exclude"), "a") as f:
            f.write(".env\ndata/\n.update/\ndocker-compose.override.yml\n")
        self.add_user_data(self.proj)
        self.start_stack(self.proj)

    def upd(self, **k):
        return self.run_update(self.proj, **k)

    def snap(self):
        return git(self.proj, "rev-parse", "HEAD")

    def mark_previous_broken(self):
        # a commit between: the recorded previous state is replaced by one whose tree carries BROKEN
        w = self.work
        git(w, "checkout", "-q", "-b", "broken", "v1.0.0")
        open(os.path.join(w, "BROKEN"), "w").write("x")
        git(w, "add", "-A")
        git(w, "commit", "-q", "-m", "broken old")
        git(w, "push", "-q", "origin", "broken")
        git(self.proj, "fetch", "-q", "origin", "broken")
        # keep it an ancestor of HEAD: rebuild main on top of it
        git(self.proj, "update-ref", "refs/aiwerkstatt/pre-update", "FETCH_HEAD")
        git(self.proj, "merge", "-q", "--no-edit", "-s", "ours", "FETCH_HEAD")
        git(w, "checkout", "-q", "main")

    def test_ref_that_is_not_an_ancestor_is_not_offered(self):
        self.update_to_1_1()
        side = git(self.proj, "commit-tree", "HEAD^{tree}", "-p", "HEAD~1", "-m", "side")   # a sibling of HEAD
        git(self.proj, "update-ref", "refs/aiwerkstatt/pre-update", side)
        self.assertEqual(self.previous().stdout, "")
        r = self.back()
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)

    def test_dirty_checkout_is_refused(self):
        self.update_to_1_1()
        open(os.path.join(self.proj, "pyproject.toml"), "a").write("# local edit\n")
        calls = self.changing_calls()
        r = self.back()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(self.changing_calls(), calls)

    def test_detached_checkout_goes_back_detached(self):
        git(self.proj, "checkout", "-q", "--detach", "v1.0.0")
        old = self.snap()
        self.update_to_1_1()
        r = self.back()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.snap(), old)
        self.assertEqual(git(self.proj, "rev-parse", "--abbrev-ref", "HEAD"), "HEAD")

    def test_the_record_of_the_previous_state_is_gone_afterwards(self):
        self.update_to_1_1()
        self.assertEqual(self.back().returncode, 0)
        ref = subprocess.run(["git", "rev-parse", "-q", "--verify", "refs/aiwerkstatt/pre-update"], cwd=self.proj,
                             env=GIT_ENV, capture_output=True, text=True)
        self.assertEqual(ref.stdout.strip(), "")
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".git", "aiwerkstatt-update-previous")))
        self.assertEqual(git(self.proj, "rev-parse", "--abbrev-ref", "HEAD"), "main")


class ZipWayBack(WayBack, Harness):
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
        self.start_stack(self.proj)

    def upd(self, **k):
        return self.run_update(self.proj, **k)

    def snap(self):
        return snapshot(self.proj)

    def mark_previous_broken(self):
        open(os.path.join(self.proj, ".update", "previous", "BROKEN"), "w").write("x")

    def test_manifest_and_compose_sum_describe_the_old_tree(self):
        self.update_to_1_1(extra={"NEW.txt": "new file"})
        self.assertEqual(self.back().returncode, 0)
        upd = os.path.join(self.proj, ".update")
        manifest = open(os.path.join(upd, "manifest")).read().split()
        self.assertNotIn("NEW.txt", manifest)
        self.assertIn("pyproject.toml", manifest)
        self.assertEqual(open(os.path.join(upd, "compose.sha256")).read().strip(),
                         hashlib.sha256(open(os.path.join(self.proj, "docker-compose.yml"), "rb").read()).hexdigest())
        self.assertFalse(os.path.exists(os.path.join(upd, "previous")))
        # the files of the version left are kept for diagnosis until the next update
        self.assertIn('version = "1.1.0"', open(os.path.join(upd, "backup", "pyproject.toml")).read())
        self.assertNotIn(".env", os.listdir(os.path.join(upd, "backup")))
        self.assertNotIn("data", os.listdir(os.path.join(upd, "backup")))

    def test_previous_without_its_version_file_is_not_offered(self):
        self.update_to_1_1()
        os.remove(os.path.join(self.proj, ".update", "previous", ".aiwerkstatt-version"))
        self.assertEqual(self.previous().stdout, "")
        self.assertEqual(self.back().returncode, 5)
