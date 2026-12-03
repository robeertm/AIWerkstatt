"""Knowledge view (M2, docs/knowledge-view.md): what the backend adds for the page.

The page itself is pinned by ``frontend/tests/knowledge.test.mjs``; here: the generated index can be read (and only that),
restoring an earlier revision needs a fresh confirmation while sign-in security is on, guests read nothing.

Run: cd backend && python3 -m unittest tests.test_knowledge_view
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from tests import test_knowledge_store as base  # noqa: E402  (module import: its tests are not collected twice)
from firm import access, knowledge as kn  # noqa: E402

GH = base.GH


class IndexView(base.Fresh):
    def test_index_is_the_generated_file_and_follows_changes(self):
        self.assertIn("0 documents", kn.index_view()["content"])
        kn.save("memory/a.md", "---\nname: alpha\ndescription: first\n---\nalpha\n", by="t", base_rev=0)
        kn.save("lessons/b.md", "# Beta\n\nbeta text\n", by="t", base_rev=0)
        top = kn.index_view()
        self.assertEqual(top["path"], "INDEX.md")
        self.assertIn("(memory/a.md)", top["content"])
        self.assertIn("(lessons/b.md)", top["content"])
        topic = kn.index_view("memory")
        self.assertEqual((topic["path"], topic["kind"]), ("memory/INDEX.md", "memory"))
        self.assertIn("(a.md)", topic["content"])
        self.assertNotIn("b.md", topic["content"])
        with open(os.path.join(self.root, "INDEX.md"), encoding="utf-8") as f:
            self.assertEqual(top["content"], f.read())

    def test_unknown_kind_is_refused_and_nothing_else_can_be_named(self):
        with self.assertRaises(kn.Invalid):
            kn.index_view("../etc")
        with self.assertRaises(kn.Invalid):
            kn.index_view("INDEX")

    def test_credentials_in_an_index_are_washed(self):
        self.put("INDEX.md", "# Index\n\ntoken %s\n" % GH)
        out = kn.index_view()
        self.assertNotIn(GH, out["content"])


class Roles(unittest.TestCase):
    ADMIN = {"name": "a", "role": "admin"}

    def setUp(self):
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "on", "AIWERKSTATT_FIRM_KNOWLEDGE": "", "AIWERKSTATT_FIRM_SECURITY": ""})
        p.start()
        self.addCleanup(p.stop)

    def test_restore_asks_for_a_fresh_confirmation_only_while_security_is_on(self):
        d = access.decide("firm_knowledge_restore", "POST", self.ADMIN, security_on=True)
        self.assertEqual(d.confirm, "knowledge.restore")
        self.assertIsNone(d.status)
        self.assertIn("knowledge.restore", access.PURPOSES)
        for ep in ("firm_knowledge_save", "firm_knowledge_index", "firm_knowledge_get"):
            d = access.decide(ep, "PUT" if ep.endswith("save") else "GET", self.ADMIN, security_on=True)
            self.assertIsNone(d and d.confirm, ep)

    def test_members_read_the_index_guests_do_not_and_nobody_but_admins_restore(self):
        member, guest = {"name": "m", "role": "member"}, {"name": "g", "role": "guest"}
        self.assertIsNone(access.decide("firm_knowledge_index", "GET", member, security_on=False))
        self.assertEqual(access.decide("firm_knowledge_index", "GET", guest, security_on=False).status, 403)
        self.assertEqual(access.decide("firm_knowledge_restore", "POST", member, security_on=False).status, 403)


class Api(base.Api):
    def test_index_route_roles_and_switch(self):
        self.save(self.admin, path="memory/a.md", content="---\nname: alpha\n---\nalpha text\n")
        url = "/api/firm/knowledge/index"
        r = self.member.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertIn("memory/a.md", r.get_json()["content"])
        self.assertEqual(self.member.get(url + "?kind=memory").get_json()["path"], "memory/INDEX.md")
        self.assertEqual(self.member.get(url + "?kind=nope").status_code, 400)
        self.assertEqual(self.guest.get(url).status_code, 403)
        self.assertEqual(self.anon.get(url).status_code, 401)
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            self.assertEqual(self.admin.get(url).status_code, 404)


# the inherited tests of the store run in test_knowledge_store; here only the new ones
for _n in [n for n in dir(Api) if n.startswith("test_") and n != "test_index_route_roles_and_switch"]:
    setattr(Api, _n, None)

if __name__ == "__main__":
    unittest.main()
