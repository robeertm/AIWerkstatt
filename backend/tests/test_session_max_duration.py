"""A session that runs into the maximum duration never ends silently: one heads-up, then a distinct result field.

Reuses the fake `claude` of test_session_background. Run: cd backend && python3 -m unittest tests.test_session_max_duration
"""
import unittest

from tests import test_session_background as base


class MaxDuration(unittest.TestCase):
    run_session = base.SessionBackground.run_session

    def test_unanswered_task_gets_warning_and_no_answer_result(self):
        # "bg_open" keeps a task open, the heads-up is fed, there is still no reply
        res, pairs, seen, sent = self.run_session(
            ["bg_open", "bg_open"], {"WK_MAX_SESSION": "6", "WK_MAX_SESSION_WARN": "3", "WK_STALL_TIMEOUT": "600",
                                     "AIW_BG_NUDGE_S": "900", "AIW_BG_EMPTY_S": "600"})
        self.assertTrue(any("maximum duration in about" in str(m) for m in sent), sent)
        self.assertEqual(res["no_answer"]["reason"], "max_session")
        self.assertTrue(res["no_answer"]["warned"])
        self.assertEqual(res["requeue"], [100])
        self.assertTrue(any(ty == "failed" and "maximum duration" in tx for ty, tx in pairs), pairs)

    def test_normal_session_has_no_no_answer_and_no_heads_up(self):
        res, pairs, seen, sent = self.run_session(["ok"], {"WK_MAX_SESSION": "600"})
        self.assertNotIn("no_answer", res)
        self.assertEqual(len(sent), 1)


if __name__ == "__main__":
    unittest.main()
