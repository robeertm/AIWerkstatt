"""Context pack 2.0 from the knowledge store + reading proof as a project setting.

Run: cd backend && python3 -m unittest tests.test_context_pack_store
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="aiw-ctxs-data-")
atexit.register(shutil.rmtree, _TMP, True)
os.environ["AIWERKSTATT_DATA"] = _TMP
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import context_pack  # noqa: E402


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def note(name, desc, body):
    return "---\nname: %s\ndescription: %s\nmetadata:\n  type: memory\n---\n%s\n" % (name, desc, body)


class StorePack(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="aiw-ctxs-")
        self.s = os.path.join(self.t, "knowledge")
        write(os.path.join(self.s, "INDEX.md"), "# Knowledge index\n\n- [Ledger rules](memory/ledger-rules.md) - x (memory, 2026-12-01)\n")
        write(os.path.join(self.s, "projects", "alpha.md"),
              "# Alpha\nalpha-intro\n\n## Change 2026-11-01\nold-change\n\n## Change 2026-12-02\nnew-change\n\n## Pitfalls\nalpha-pit\n")
        write(os.path.join(self.s, "memory", "ledger-rules.md"), note("ledger-rules", "ledger export rules", "ledger-body"))
        write(os.path.join(self.s, "memory", "unrelated-thing.md"), note("unrelated-thing", "gardening", "garden-body"))
        write(os.path.join(self.s, "memory", "INDEX.md"), "# Memory\n- [x](x.md)\n")
        write(os.path.join(self.s, "lessons", "ledger-lesson.md"), note("ledger-lesson", "ledger lesson", "lesson-body"))
        for i in range(6):      # rarity weights need a corpus: unrelated notes make "ledger" a rare word
            write(os.path.join(self.s, "lessons", "other-%d.md" % i), note("o%d" % i, "topic %d" % i, "o"))
            write(os.path.join(self.s, "memory", "misc-%d.md" % i, ), note("m%d" % i, "misc %d" % i, "m"))
        write(os.path.join(self.s, "memory", "ledger-secrets.md"),
              note("leaky", "ledger secrets", "ledger token = " + "A1b2" * 8))

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def test_pack_from_store(self):
        text, meta = context_pack.build("alpha", "Fix the ledger secrets export", store_dir=self.s)
        for want in ("alpha-intro", "new-change", "alpha-pit", "Knowledge index", "ledger-body", "lesson-body"):
            self.assertIn(want, text)
        self.assertNotIn("garden-body", text)
        self.assertNotIn("A1b2" * 8, text)                     # secret-like document left out
        self.assertIn("omitted", text)
        self.assertRegex(text, r"alpha\.md, line \d+")
        self.assertLessEqual(meta["bytes"], context_pack.MAX_BYTES)
        self.assertEqual(len(meta["store"]["project"]), 1)
        self.assertEqual(meta["store"]["index"], os.path.join(self.s, "INDEX.md"))
        self.assertGreaterEqual(meta["omitted"], 1)
        self.assertFalse(meta["no_match"])

    def test_topic_index_is_never_a_memory_hit(self):
        hits = context_pack.store_picks(self.s, "alpha", "memory index ledger")["memory"]
        self.assertTrue(all(not h.endswith("INDEX.md") for h in hits))

    def test_without_store_unchanged(self):
        a = context_pack.build("alpha", "Fix the ledger export")
        b = context_pack.build("alpha", "Fix the ledger export", store_dir=os.path.join(self.t, "missing"))
        self.assertEqual(a[0], b[0])
        self.assertNotIn("store", a[1])

    def test_size_cap_with_many_notes(self):
        for i in range(10):
            write(os.path.join(self.s, "memory", "ledger-%d.md" % i), note("l%d" % i, "ledger", "z" * 4000))
        text, meta = context_pack.build("alpha", "ledger ledger export", store_dir=self.s)
        self.assertLessEqual(len(text.encode("utf-8")), context_pack.MAX_BYTES)

    def test_reading_list_names_store_places(self):
        text, meta = context_pack.reading_list("alpha", "Fix the ledger export", store_dir=self.s)
        names = [os.path.basename(p) for p in meta["paths"]]
        for want in ("alpha.md", "INDEX.md", "ledger-rules.md", "ledger-lesson.md"):
            self.assertIn(want, names)
        self.assertIn("alpha", meta["stems"])
        self.assertIn("alpha.md", text)

    def test_light_order_reads_only_project_document(self):
        _t, meta = context_pack.reading_list("alpha", "Release-train: fix", store_dir=self.s)
        self.assertEqual([os.path.basename(p) for p in meta["paths"]], ["alpha.md"])


class Setting(unittest.TestCase):
    def setUp(self):
        import db
        import engine
        import orchestrator
        from firm import knowledge
        self.db, self.engine, self.orch, self.kn = db, engine, orchestrator, knowledge
        db.migrate(db.conn()) if hasattr(db, "conn") else None
        self._enabled = knowledge.enabled
        self._env = os.environ.get("AIW_READING_PROOF")
        db.execute("INSERT OR REPLACE INTO projects (id, name, provider) VALUES ('rp', 'rp', 'demo')")

    def tearDown(self):
        self.kn.enabled = self._enabled
        if self._env is None:
            os.environ.pop("AIW_READING_PROOF", None)
        else:
            os.environ["AIW_READING_PROOF"] = self._env

    def test_setting_validation_and_effect(self):
        with self.assertRaises(ValueError):
            self.engine.set_reading_proof("rp", "maybe")
        self.engine.set_reading_proof("rp", "on")
        os.environ.pop("AIW_READING_PROOF", None)
        self.kn.enabled = lambda *a, **k: False       # switched off: setting ignored, environment rules
        self.assertEqual(self.orch.reading_setting("rp"), "")
        self.assertEqual(self.orch.Orchestrator._reading_proof("rp", "x y z", 1), ("", {}))
        self.kn.enabled = lambda *a, **k: True
        self.assertEqual(self.orch.reading_setting("rp"), "on")
        text, env = self.orch.Orchestrator._reading_proof("rp", "ledger export", 1)
        self.assertEqual(env.get("AIW_READING_PROOF"), "1")
        self.assertIn("READ:", text)
        os.environ["AIW_READING_PROOF"] = "1"
        self.engine.set_reading_proof("rp", "off")
        self.assertEqual(self.orch.Orchestrator._reading_proof("rp", "ledger export", 1), ("", {}))
        self.engine.set_reading_proof("rp", "default")
        self.assertEqual(self.orch.reading_setting("rp"), "")
        self.assertEqual(self.engine.get_project("rp")["reading_proof"], "")


if __name__ == "__main__":
    unittest.main()
