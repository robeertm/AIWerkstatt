"""Related apps (E2): firm/related.py and GET/PUT /api/firm/related.

Run: cd backend && python3 -m unittest tests.test_related_apps
"""
import unittest
from unittest import mock

from tests.test_firm_core import FreshStore  # noqa: E402  (sets up the temporary data dirs)

from firm import related  # noqa: E402


class Pure(unittest.TestCase):
    def test_clean_accepts_and_trims(self):
        out = related._clean([{"name": "  Net  map ", "url": "https://a.example/x", "health_url": ""}])
        self.assertEqual(out, [{"name": "Net map", "url": "https://a.example/x", "health_url": ""}])

    def test_rejects_bad_input(self):
        bad = [[{"name": "x", "url": "ftp://a.example"}], [{"name": "x", "url": "javascript:alert(1)"}],
               [{"name": "x", "url": "https://u:p@a.example"}], [{"name": "", "url": "https://a.example"}],
               [{"name": "x", "url": "https://a.example", "health_url": "file:///etc"}],
               [{"name": "x", "url": "https://a.example"}, {"name": "X", "url": "https://b.example"}],
               [{"name": str(i), "url": "https://a.example"} for i in range(9)], "nope"]
        for items in bad:
            with self.assertRaises(related.RelatedError, msg=items):
                related._clean(items)

    def test_health_cache_and_unknown(self):
        related._cache.clear()
        probe = mock.Mock(return_value="up")
        self.assertEqual(related.health("", probe=probe), "unknown")
        self.assertEqual(related.health("https://h.example/ok", now=100, probe=probe), "up")
        related.health("https://h.example/ok", now=110, probe=probe)
        self.assertEqual(probe.call_count, 1)
        related.health("https://h.example/ok", now=200, probe=probe)
        self.assertEqual(probe.call_count, 2)


class Api(FreshStore):
    def setUp(self):
        super().setUp()
        import app as appmod
        related._cache.clear()
        self.client = appmod.app.test_client()

    def test_anonymous_gets_401(self):
        self.assertEqual(self.client.get("/api/firm/related").status_code, 401)
        self.assertEqual(self.client.put("/api/firm/related", json={"apps": []}).status_code, 401)

    def test_off_switch_is_404(self):
        with mock.patch.dict("os.environ", {"AIWERKSTATT_FIRM": ""}):
            self.assertEqual(self.client.get("/api/firm/related").status_code, 404)
            self.assertEqual(self.client.put("/api/firm/related", json={"apps": []}).status_code, 404)

    def test_store_roundtrip(self):
        related.put([{"name": "Net map", "url": "https://a.example", "health_url": "https://a.example/h"}])
        with mock.patch.object(related, "_probe", return_value="down"):
            v = related.view()
        self.assertEqual(v, [{"name": "Net map", "url": "https://a.example", "health": "down", "has_health": True}])
        self.assertNotIn("health_url", v[0])


if __name__ == "__main__":
    unittest.main()
