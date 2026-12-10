"""Findings B1-B6 and the run token of the 0.77.0 acceptance walk.

Run: cd backend && python3 -m unittest tests.test_abnahme_befunde
"""
import os
import sys
import threading
import time
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore  # noqa: E402  (temporary data dirs, master switch on)

from firm import chief  # noqa: E402
from firm.titles import short_title  # noqa: E402


class ShortTitle(unittest.TestCase):
    def test_short_text_is_untouched(self):
        self.assertEqual(short_title("Build a contact form", 80), "Build a contact form")
        self.assertEqual(short_title("  two   spaces ", 80), "two spaces")
        self.assertEqual(short_title(None, 80), "")

    def test_cut_at_a_word_end_with_an_ellipsis(self):
        text = "Also build a contact page with a map and the opening hours of the shop for every weekday"
        out = short_title(text, 40)
        self.assertTrue(out.endswith("…"))
        self.assertLessEqual(len(out), 40)
        self.assertIn(out[:-1], text)
        self.assertEqual(text[len(out) - 1], " ", "the cut falls on a word end, never inside a word")

    def test_one_long_word_is_cut_hard_but_still_marked(self):
        out = short_title("x" * 200, 20)
        self.assertEqual(len(out), 20)
        self.assertTrue(out.endswith("…"))

    def test_exactly_the_limit_is_kept(self):
        self.assertEqual(short_title("a" * 80, 80), "a" * 80)


class ChiefProvider(FreshStore):
    """B1: the Chief never starts on a provider nobody connected."""

    def test_a_connected_preferred_provider_is_kept(self):
        with mock.patch.object(chief, "provider_connected", side_effect=lambda p: p == "openai"):
            self.assertEqual(chief.usable_provider("openai"), "openai")

    def test_only_the_demo_connected_moves_the_chief_to_the_demo(self):
        import providers
        demo = next(s.id for s in providers.all_specs() if not s.auth_modes)
        self.assertEqual(chief.usable_provider("claude"), demo)

    def test_a_real_connected_provider_comes_before_the_demo(self):
        import providers
        real = [s.id for s in providers.all_specs() if s.auth_modes]
        pick = real[-1]
        with mock.patch.object(chief, "provider_connected",
                               side_effect=lambda p: p == pick or not providers.get_spec(p).auth_modes):
            self.assertEqual(chief.usable_provider(real[0]), pick if pick != real[0] else real[0])

    def test_nothing_connected_keeps_the_preferred_one(self):
        with mock.patch.object(chief, "provider_connected", return_value=False):
            self.assertEqual(chief.usable_provider("claude"), "claude")

    def test_unknown_provider_is_not_connected(self):
        self.assertFalse(chief.provider_connected("no-such-provider"))

    def test_the_demo_needs_no_credentials(self):
        import providers
        demo = next(s.id for s in providers.all_specs() if not s.auth_modes)
        self.assertTrue(chief.provider_connected(demo))


class RunTokenEnds(unittest.TestCase):
    """The run token of a task dies on the server with the run."""

    def make(self):
        import orchestrator
        o = orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
        o._running = {}
        o._lock = threading.Lock()
        o._requeue_unread_followups = lambda tid: None
        return orchestrator, o

    class Box:
        id = "c1"

        def wait(self):
            return {"StatusCode": 0}

        def remove(self, force=False):
            pass

    def test_dropped_when_the_run_ends(self):
        orchestrator, o = self.make()
        box = self.Box()
        o._running["app"] = {"container": box, "thread_id": 7}
        with mock.patch.object(orchestrator.machines, "run_tokens_drop") as drop:
            o._monitor("app", box, 7)
        self.assertEqual(drop.call_args[0][0], 7)

    def test_dropped_also_when_the_pool_already_forgot_the_run(self):
        orchestrator, o = self.make()
        with mock.patch.object(orchestrator.machines, "run_tokens_drop") as drop:
            o._monitor("app", self.Box(), 7)         # `_alive` popped the entry before the monitor woke up
        self.assertEqual(drop.call_args[0][0], 7)

    def test_a_newer_run_of_the_slug_keeps_its_token(self):
        orchestrator, o = self.make()
        newer = self.Box()
        newer.id = "c2"
        o._running["app"] = {"container": newer, "thread_id": 7}
        with mock.patch.object(orchestrator.machines, "run_tokens_drop") as drop:
            o._monitor("app", self.Box(), 7)
        drop.assert_not_called()
        self.assertIn("app", o._running)


class RunTokenServer(unittest.TestCase):

    def test_drop_keeps_a_token_made_after_the_run_started(self):
        import machines as M
        import db
        tid = 987001
        M.ensure_schema()
        tok = M.run_token_create(tid, "m-x", "web")
        self.addCleanup(M.run_tokens_drop, tid)
        M.run_tokens_drop(tid, started_by=time.time() - 100)       # a run that started long before: not ours
        self.assertIsNotNone(M.run_token_lookup(tok))
        M.run_tokens_drop(tid, started_by=time.time() + 1)         # the run that just ended
        self.assertIsNone(M.run_token_lookup(tok))
        self.assertIsNone(db.query_one("SELECT 1 FROM machine_run_tokens WHERE thread_id=?", (tid,)))


if __name__ == "__main__":
    unittest.main()
