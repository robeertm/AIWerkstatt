"""A green review is refused while the new commits of the job contain a secret-like value.

Run: cd backend && python3 -m unittest tests.test_review_secret_scan
The canary value is assembled at runtime: no key-like literal in the repository.
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

_DATA = tempfile.mkdtemp(prefix="aiw-rss-data-")
_WS = tempfile.mkdtemp(prefix="aiw-rss-ws-")
atexit.register(shutil.rmtree, _DATA, True)
atexit.register(shutil.rmtree, _WS, True)
os.environ.setdefault("AIWERKSTATT_DATA", _DATA)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import review_jobs as rj  # noqa: E402
import review_secret_scan as rss  # noqa: E402

ENV = dict(os.environ, GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@users.noreply.github.com", GIT_COMMITTER_NAME="T",
           GIT_COMMITTER_EMAIL="t@users.noreply.github.com", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
CANARY = "sk-ant-" + "api03-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"


def git(d, *a):
    return subprocess.run(["git", "-C", d] + list(a), capture_output=True, text=True, env=ENV, check=True).stdout.strip()


class GreenSecretScan(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="aiw-rss-")
        self.addCleanup(shutil.rmtree, self.t, True)
        rss.WORKSPACES = self.t
        self.repo = os.path.join(self.t, "demo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        self.commit("a.txt", "hello\n")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")     # the base the branch started from

    def commit(self, name, text):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "c")
        return git(self.repo, "rev-parse", "HEAD")

    def job(self, commit):
        return {"project": "demo", "commit": commit}

    def test_clean_commit_passes(self):
        self.assertEqual(rss.check_job(self.job(self.commit("b.txt", "fine\n"))), [])

    def test_new_commit_with_a_key_is_found_masked(self):
        sha = self.commit("c.env", "API_KEY=%s\n" % CANARY)
        hits = rss.check_job(self.job(sha))
        self.assertTrue(hits)
        self.assertNotIn(CANARY, repr(hits))
        self.assertEqual(hits[0]["file"], "c.env")

    def test_old_history_before_the_base_is_not_this_jobs_business(self):
        self.commit("old.env", "API_KEY=%s\n" % CANARY)
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertEqual(rss.check_job(self.job(self.commit("b.txt", "fine\n"))), [])

    def test_no_workspace_means_nothing_to_scan(self):
        self.assertEqual(rss.check_job({"project": "nope", "commit": "a" * 40}), [])

    def test_green_finding_is_refused_and_rework_is_not(self):
        sha = self.commit("c.env", "API_KEY=%s\n" % CANARY)
        orig = rj.SECRET_SCAN
        rj.SECRET_SCAN = rss.check_job
        self.addCleanup(setattr, rj, "SECRET_SCAN", orig)
        rj.set_mode("on", "admin", data=_DATA)
        project = {"id": "demo"}
        job, created, err = rj.hand_over({"thread_id": 5, "commit": sha, "checks": ["true"]}, project, "t", data=_DATA)
        self.assertIsNone(err, err)
        rj.write_run(job["id"], {"status": "ran", "green": True, "start": 1, "end": 2, "steps": [
            {"nr": 1, "cmd": "true", "target": "local", "status": "green", "rc": 0, "duration_s": 1, "tail": "ok"}]}, _DATA)
        f, err = rj.record_finding(job["id"], {"decision": "green", "summary": "ok"}, "t", store_dir=_DATA)
        self.assertIsNone(f)
        self.assertIn("green refused", err)
        self.assertNotIn(CANARY, err)
        f, err = rj.record_finding(job["id"], {"decision": "rework", "summary": "remove the key",
                                               "findings": [{"file": "c.env", "expected": "no key", "severity": "high"}]},
                                   "t", store_dir=_DATA)
        self.assertIsNone(err, err)


if __name__ == "__main__":
    unittest.main()
