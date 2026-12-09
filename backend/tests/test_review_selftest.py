"""Hand-off self-test of check commands (all faults in one error) and the merge text for repositories without a
network remote. Pattern of test_review_runner.py."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import review_flow as rf  # noqa: E402
import review_jobs as rj  # noqa: E402

C1 = "a" * 40
PROJECT = {"id": "demo"}


class SelfTest(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp(prefix="aiw-selftest-")
        self.addCleanup(shutil.rmtree, self.data, True)
        env = mock.patch.dict(os.environ, {"AIWERKSTATT_REVIEW_MODE": "on"})
        env.start()
        self.addCleanup(env.stop)

    def hand(self, checks):
        return rj.hand_over({"thread_id": 1, "commit": C1, "checks": checks}, PROJECT, "t", data=self.data)

    def test_valid_commands_pass(self):
        job, created, err = self.hand(["python3 -m unittest -q", "cd frontend && npm run build"])
        self.assertIsNone(err)
        self.assertTrue(created)

    def test_prose_in_brackets_is_rejected_at_hand_over(self):
        job, created, err = self.hand(["python3 -m unittest -q (all tests of the module)"])
        self.assertIsNone(job)
        self.assertIn("not a valid shell command", err)
        self.assertIn("hint", err)

    def test_all_faults_are_one_error(self):
        job, created, err = self.hand(["echo ok", "echo 'open", "ls )", {"cmd": "true", "target": "nowhere"}])
        self.assertIsNone(job)
        self.assertIn("checks[1]", err)
        self.assertIn("checks[2]", err)
        self.assertIn("checks[3]", err)
        self.assertNotIn("checks[0]", err)
        self.assertEqual(err.count("; checks["), 2)

    def test_no_shell_means_cannot_tell(self):
        with mock.patch.object(rj.shutil, "which", return_value=None):
            self.assertIsNone(rj.syntax_error("echo 'open"))


class MergeText(unittest.TestCase):
    def test_without_remote_no_push_and_local_proof(self):
        t = rf.merge_text(C1, "auftrag/x", False)
        self.assertIn("git fetch . " + C1, t)
        self.assertIn("no network remote", t)
        self.assertIn("merge-base --is-ancestor", t)
        self.assertNotIn("push the main", t)

    def test_with_remote_pushes(self):
        self.assertIn("push the main branch", rf.merge_text(C1, "auftrag/x", True))

    def test_on_main_nothing_to_merge(self):
        self.assertIn("nothing to merge", rf.merge_text(C1, "main", None))

    def test_workspace_has_remote_detection(self):
        root = tempfile.mkdtemp(prefix="aiw-ws-")
        self.addCleanup(shutil.rmtree, root, True)
        self.assertIsNone(rf.workspace_has_remote(root, "demo"))
        repo = os.path.join(root, "demo")
        os.makedirs(repo)
        subprocess.run(["git", "init", "-q", repo], check=True)
        self.assertFalse(rf.workspace_has_remote(root, "demo"))
        subprocess.run(["git", "-C", repo, "remote", "add", "origin", "https://example.invalid/x/y.git"], check=True)
        self.assertTrue(rf.workspace_has_remote(root, "demo"))


if __name__ == "__main__":
    unittest.main()
