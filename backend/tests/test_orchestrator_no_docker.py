"""The orchestrator must start without a Docker socket and report Docker as unavailable."""
import unittest
from unittest import mock

import orchestrator as orch


class NoDockerTests(unittest.TestCase):
    def test_construct_does_not_touch_docker(self):
        fake = mock.Mock()
        fake.from_env.side_effect = RuntimeError("no socket")
        with mock.patch.object(orch, "docker", fake):
            o = orch.Orchestrator(lambda p: {})
            fake.from_env.assert_not_called()
            self.assertIsNone(o._client)
            st = o.docker_status()
        self.assertFalse(st["available"])
        self.assertIn("not available", st["reason"])

    def test_retry_is_throttled_then_recovers(self):
        fake = mock.Mock()
        fake.from_env.side_effect = [RuntimeError("x"), "CLIENT"]
        with mock.patch.object(orch, "docker", fake):
            o = orch.Orchestrator(lambda p: {})
            self.assertIsNone(o._client)
            self.assertIsNone(o._client)          # throttled: no second attempt
            self.assertEqual(fake.from_env.call_count, 1)
            o._docker_tried -= 60
            self.assertEqual(o._client, "CLIENT")
            self.assertTrue(o.docker_status()["available"])

    def test_missing_sdk(self):
        with mock.patch.object(orch, "docker", None):
            o = orch.Orchestrator(lambda p: {})
            self.assertFalse(o.docker_status()["available"])

    def test_injected_client_still_works(self):
        o = orch.Orchestrator(lambda p: {})
        o._client = object()
        self.assertTrue(o.docker_status()["available"])


if __name__ == "__main__":
    unittest.main()
