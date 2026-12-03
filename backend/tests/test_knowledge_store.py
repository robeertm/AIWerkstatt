"""Knowledge store (M1): files as the source, kinds, automatic index, FTS5, revisions, links, washing on save,
adoption of the old places, zip import/export, routes with roles, switch off.

Run: cd backend && python3 -m unittest tests.test_knowledge_store

Every test points the company core at its own throw-away database and knowledge folder.
"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AIWERKSTATT_DATA", tempfile.mkdtemp(prefix="aiw-kn-data-"))
os.environ.setdefault("AIWERKSTATT_WORKSPACES", tempfile.mkdtemp(prefix="aiw-kn-ws-"))
sys.path.insert(0, BACKEND)

from firm import audit, knowledge as kn, store, switches, worker  # noqa: E402

# credential look-alikes, put together at run time (never one literal with a real prefix)
GH = "".join(["gh", "p_", "Ab1" * 8])
SK = "".join(["sk-", "ant-", "q" * 30])

CLEAR = {k: "" for k in ("AIWERKSTATT_FIRM", "AIWERKSTATT_FIRM_KNOWLEDGE", "AIWERKSTATT_FIRM_AUDIT",
                         "AIWERKSTATT_KNOWLEDGE_DIR", "AIWERKSTATT_MEMORY_DIR")}

MEMORY = ("---\nname: dark-mode\ndescription: \"Users want dark mode: both themes\"\nmetadata:\n  type: feedback\n---\n\n"
          "Always ship **both** themes. See [[release-rules]] and [the handover](../handover/2026-12-01.md).\r\n"
          "```\n[[not-a-link]]\n```\n")


class Fresh(unittest.TestCase):
    env = {"AIWERKSTATT_FIRM": "on"}

    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="aiw-kn-")
        self.addCleanup(shutil.rmtree, self.t, True)
        store.set_path(os.path.join(self.t, "engine.db"))
        self.addCleanup(store.set_path, None)
        self.root = os.path.join(self.t, "knowledge")
        self.vault = os.path.join(self.t, "vault")
        os.makedirs(self.vault)
        env = dict(CLEAR, AIWERKSTATT_KNOWLEDGE_ROOT=self.root, AIWERKSTATT_VAULT_DIR=self.vault, **self.env)
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        kn._last_sync.clear()
        kn._adopt_tried.clear()

    def put(self, rel, data):
        p = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        return p

    def raw(self, rel):
        with open(os.path.join(self.root, *rel.split("/")), "rb") as f:
            return f.read()

    def tree(self):
        out = {}
        for dirpath, _, files in os.walk(self.root):
            for f in files:
                if f == ".lock":
                    continue
                p = os.path.join(dirpath, f)
                with open(p, "rb") as fh:
                    out[os.path.relpath(p, self.root)] = fh.read()
        return out


# ---------------------------------------------------------------- files, index, round trip

class FilesAndIndex(Fresh):
    def test_round_trip_file_index_file_is_byte_equal(self):
        data = MEMORY.encode("utf-8")
        self.put("memory/dark-mode.md", data)
        s = kn.sync()
        self.assertEqual((s["changed"], s["total"]), (1, 1))
        doc = kn.get("memory/dark-mode.md")
        self.assertEqual(doc["content"].encode("utf-8"), data, "the API hands out the file exactly")
        self.assertEqual((doc["name"], doc["type"], doc["kind"]), ("dark-mode", "feedback", "memory"))
        self.assertEqual(doc["description"], "Users want dark mode: both themes")
        out = kn.save("memory/dark-mode.md", doc["content"], by="admin", base_rev=doc["rev"])
        self.assertFalse(out["changed"], "saving the same text is no change")
        self.assertEqual(self.raw("memory/dark-mode.md"), data, "file -> index -> file is byte-equal (CRLF kept)")
        self.assertEqual(kn.current_rev("memory/dark-mode.md"), 1)
        z = zipfile.ZipFile(io.BytesIO(kn.export_zip()))
        self.assertEqual(z.read("memory/dark-mode.md"), data, "the export carries the same bytes")

    def test_kinds_by_folder_and_generated_files_are_not_documents(self):
        for rel in ("memory/a.md", "lessons/b.md", "handover/2026-12-01.md", "projects/demo.md", "notes/reports/x.md"):
            self.put(rel, "# %s\n\ntext\n" % rel)
        self.put("other/ignored.md", "not in a kind folder")
        self.put("memory/.hidden.md", "hidden")
        self.put("memory/picture.png", "binary")
        kn.sync()
        docs = kn.list_docs()
        self.assertEqual(docs["total"], 5)
        self.assertEqual(docs["counts"], {"memory": 1, "lesson": 1, "handover": 1, "project": 1, "note": 1})
        self.assertTrue(os.path.isfile(os.path.join(self.root, "INDEX.md")))
        self.assertTrue(os.path.isfile(os.path.join(self.root, "lessons", "INDEX.md")))
        kn.sync(force=True)
        self.assertEqual(kn.list_docs()["total"], 5, "INDEX.md files never index themselves")

    def test_index_md_newest_first_at_most_150_lines_and_stable(self):
        for i in range(200):
            p = self.put("memory/m%03d.md" % i, "---\nname: m%03d\ndescription: entry %d\n---\nbody\n" % (i, i))
            os.utime(p, (1700000000 + i * 60, 1700000000 + i * 60))
        kn.sync()
        with open(os.path.join(self.root, "INDEX.md"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertLessEqual(len(lines), kn.INDEX_MAX_LINES)
        entries = [ln for ln in lines if ln.startswith("- [")]
        self.assertIn("m199.md", entries[0], "newest first")
        self.assertTrue(lines[-1].startswith("- … "), "the rest is pointed to, not cut silently")
        with open(os.path.join(self.root, "memory", "INDEX.md"), encoding="utf-8") as f:
            topic = f.read()
        self.assertIn("(m000.md)", topic, "the topic index lists every document of its kind")
        before = self.tree()
        kn.sync(force=True)
        self.assertEqual(self.tree(), before, "a second build writes nothing new")

    def test_external_change_is_picked_up_with_a_revision(self):
        self.put("notes/a.md", "one\n")
        kn.sync()
        p = self.put("notes/a.md", "two\n")
        os.utime(p, (1800000000, 1800000000))
        s = kn.sync()
        self.assertEqual(s["changed"], 1)
        revs = kn.revisions("notes/a.md")
        self.assertEqual([r["rev"] for r in revs], [1, 2])
        self.assertEqual(kn.revision_bytes("notes/a.md", 1), b"one\n")
        os.remove(p)
        self.assertEqual(kn.sync()["removed"], 1)
        self.assertEqual(kn.list_docs()["total"], 0)

    def test_rebuild_from_files(self):
        self.put("memory/a.md", "---\nname: a\n---\nSee [[b]].\n")
        self.put("memory/b.md", "---\nname: b\n---\nplain\n")
        kn.sync()
        store.conn().execute("DELETE FROM knowledge_index")
        kn.rebuild()
        self.assertEqual(kn.list_docs()["total"], 2)
        self.assertEqual([b["path"] for b in kn.get("memory/b.md")["backlinks"]], ["memory/a.md"])


# ---------------------------------------------------------------- search, links, umlauts

class SearchAndLinks(Fresh):
    def test_links_and_backlinks(self):
        self.put("memory/dark-mode.md", MEMORY)
        self.put("lessons/release-rules.md", "---\nname: release-rules\n---\n# Release rules\n\nNever on Friday.\n")
        self.put("handover/2026-12-01.md", "# Handover\n\nDone.\n")
        kn.sync()
        doc = kn.get("memory/dark-mode.md")
        found = {(ln["style"], ln["target"]): ln["path"] for ln in doc["links"]}
        self.assertEqual(found, {("wiki", "release-rules"): "lessons/release-rules.md",
                                 ("md", "handover/2026-12-01.md"): "handover/2026-12-01.md"},
                         "links in code blocks are no links")
        self.assertEqual([b["path"] for b in kn.get("lessons/release-rules.md")["backlinks"]], ["memory/dark-mode.md"])
        # a link to a document that appears later resolves on its own
        self.put("notes/n.md", "See [[future-note]].\n")
        kn.sync()
        self.assertFalse(kn.get("notes/n.md")["links"][0]["found"])
        self.put("notes/future-note.md", "here\n")
        kn.sync()
        self.assertEqual(kn.get("notes/n.md")["links"][0]["path"], "notes/future-note.md")

    def test_umlauts_in_names_paths_and_search(self):
        doc = kn.save(kind="memory", name="Übergabe Größe", description="Tägliche Übergabe", body="Straße und Öfen\n",
                      by="admin", base_rev=0)
        self.assertEqual(doc["path"], "memory/Übergabe-Größe.md")
        self.assertTrue(os.path.isfile(os.path.join(self.root, "memory", "Übergabe-Größe.md")))
        self.put("notes/x.md", "Link: [[Übergabe Größe]] und [direkt](<../memory/Übergabe-Größe.md>)\n")
        kn.sync()
        self.assertTrue(all(ln["found"] for ln in kn.get("notes/x.md")["links"]))
        hits = [r["path"] for r in kn.search("ubergabe")]
        self.assertEqual(hits[0], "memory/Übergabe-Größe.md", "accents do not matter (remove_diacritics 2); the name weighs most")
        self.assertEqual(sorted(hits), ["memory/Übergabe-Größe.md", "notes/x.md"], "the linking note mentions it too")
        self.assertEqual([r["path"] for r in kn.search("Öfen")], ["memory/Übergabe-Größe.md"])
        self.assertEqual([r["path"] for r in kn.search("ofen")], ["memory/Übergabe-Größe.md"])

    def test_search_prefix_all_words_kind_filter_and_snippet(self):
        self.put("memory/a.md", "---\nname: alpha\ndescription: release train notes\n---\nThe gate runs nightly.\n")
        self.put("notes/b.md", "# Beta\n\nThe release gate is green.\n")
        kn.sync()
        self.assertEqual({r["path"] for r in kn.search("rel gat")}, {"memory/a.md", "notes/b.md"})
        self.assertEqual([r["path"] for r in kn.search("release", kind="note")], ["notes/b.md"])
        self.assertEqual([r["path"] for r in kn.search("alpha")], ["memory/a.md"])
        self.assertIn("**", kn.search("green")[0]["snippet"])
        self.assertEqual(kn.search('"); DROP TABLE x; --'), [], "search text is never SQL or FTS syntax")
        with self.assertRaises(kn.Invalid):
            kn.search("x", kind="secret")


# ---------------------------------------------------------------- washing, paths, revisions

class Guards(Fresh):
    def test_canary_secret_refused_with_rule_never_value(self):
        for text in ("token " + GH, "key=" + SK):
            with self.assertRaises(kn.Refused) as cm:
                kn.save("notes/leak.md", text + "\n", by="admin", base_rev=0)
            self.assertNotIn(GH, str(cm.exception))
            self.assertNotIn(SK, str(cm.exception))
            self.assertTrue(cm.exception.rules)
        self.assertFalse(os.path.exists(os.path.join(self.root, "notes", "leak.md")), "nothing is written")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".history", "notes", "leak.md")))

    def test_secret_written_outside_is_washed_in_index_and_reads(self):
        self.put("notes/outside.md", "# Outside\n\ntoken %s here\n" % GH)
        kn.sync()
        doc = kn.get("notes/outside.md")
        self.assertNotIn(GH, doc["content"])
        self.assertIn("[redacted:", doc["content"])
        self.assertFalse(doc["editable"])
        self.assertEqual(kn.search(GH[:12]), [])
        rows = store.query_all("SELECT body FROM knowledge_fts")
        self.assertFalse(any(GH in r["body"] for r in rows), "the index never holds the value")
        rev = kn.revisions("notes/outside.md")[-1]
        self.assertFalse(rev["kept"], "no copy of a text with a credential in .history")
        for dirpath, _, files in os.walk(os.path.join(self.root, ".history")):
            for f in files:
                with open(os.path.join(dirpath, f), "rb") as fh:
                    self.assertNotIn(GH.encode(), fh.read())
        with open(os.path.join(self.root, "INDEX.md"), encoding="utf-8") as f:
            self.assertNotIn(GH, f.read())

    def test_path_escape_refused(self):
        os.makedirs(self.root, exist_ok=True)
        outside = os.path.join(self.t, "outside.md")
        for bad in ("../outside.md", "memory/../../outside.md", "/etc/passwd", "memory/..\\x.md", "C:/x.md",
                    ".history/memory/x.md/000001.md", "memory/.x.md", "INDEX.md", "memory/INDEX.md", "memory/x.txt",
                    "unknown/x.md", "memory", "", "memory/a\x00.md"):
            with self.assertRaises(kn.Invalid, msg=bad):
                kn.save(bad, "x\n", by="admin", base_rev=0)
            with self.assertRaises((kn.Invalid, kn.NotFound), msg=bad):
                kn.get(bad)
        self.assertFalse(os.path.exists(outside))

    def test_symlink_out_of_the_folder_refused(self):
        secret_dir = os.path.join(self.t, "elsewhere")
        os.makedirs(secret_dir)
        with open(os.path.join(secret_dir, "x.md"), "w") as f:
            f.write("outside\n")
        os.makedirs(self.root)
        os.symlink(secret_dir, os.path.join(self.root, "notes"))
        with self.assertRaises(kn.Invalid):
            kn.get("notes/x.md")
        with self.assertRaises(kn.Invalid):
            kn.save("notes/y.md", "x\n", by="admin", base_rev=0)
        self.assertEqual(kn.sync()["total"], 0, "a linked folder is never scanned")
        self.assertFalse(os.path.exists(os.path.join(secret_dir, "y.md")))

    def test_revisions_append_only_and_restore(self):
        a = kn.save("lessons/l.md", "first\n", by="admin", base_rev=0)
        b = kn.save("lessons/l.md", "second\n", by="admin", base_rev=a["rev"])
        self.assertEqual((a["rev"], b["rev"]), (1, 2))
        with self.assertRaises(kn.Conflict):
            kn.save("lessons/l.md", "stale\n", by="admin", base_rev=1)
        with self.assertRaises(kn.Conflict):
            kn.save("lessons/l.md", "new?\n", by="admin", base_rev=0)
        c = kn.restore("lessons/l.md", 1, by="admin", base_rev=2)
        self.assertEqual((c["rev"], self.raw("lessons/l.md")), (3, b"first\n"))
        self.assertEqual([kn.revision_bytes("lessons/l.md", r) for r in (1, 2, 3)], [b"first\n", b"second\n", b"first\n"])
        d = kn.delete("lessons/l.md", by="admin")
        self.assertEqual(d["rev"], 4)
        self.assertFalse(os.path.exists(os.path.join(self.root, "lessons", "l.md")))
        self.assertEqual(kn.list_docs()["total"], 0)
        kn.restore("lessons/l.md", 2, by="admin")
        self.assertEqual(self.raw("lessons/l.md"), b"second\n", "a deleted document comes back from its history")
        copy = os.path.join(self.root, ".history", "lessons", "l.md", "000001.md")
        with self.assertRaises(FileExistsError):
            open(copy, "xb")
        self.assertEqual([r["by"] for r in kn.revisions("lessons/l.md")], ["admin"] * 5)

    def test_unsaved_outside_edit_is_kept_before_a_save(self):
        a = kn.save("notes/n.md", "app\n", by="admin", base_rev=0)
        self.put("notes/n.md", "outside edit\n")
        with self.assertRaises(kn.Conflict):     # the outside edit became revision 2; the caller edited 1
            kn.save("notes/n.md", "app 2\n", by="admin", base_rev=a["rev"])
        self.assertEqual(kn.revision_bytes("notes/n.md", 2), b"outside edit\n")
        self.assertEqual(self.raw("notes/n.md"), b"outside edit\n")

    def test_compose_memory_format(self):
        doc = kn.save(kind="lesson", name="Ship small", description="Small: steps", body="Rule.\n", mtype="feedback",
                      by="admin", base_rev=0)
        meta, body = kn.parse(doc["content"])
        self.assertEqual((meta["name"], meta["description"], meta["metadata"]["type"], body),
                         ("Ship small", "Small: steps", "feedback", "Rule.\n"))


# ---------------------------------------------------------------- adoption, zip

class Adoption(Fresh):
    def setUp(self):
        super().setUp()
        self.kdir = os.path.join(self.t, "kdir")
        self.mdir = os.path.join(self.t, "mdir")
        os.makedirs(os.path.join(self.vault, "demo"))
        os.makedirs(os.path.join(self.kdir, "sub"))
        os.makedirs(self.mdir)
        self.files = {
            os.path.join(self.vault, "demo", "knowledge.md"): b"# Project knowledge - demo\r\n\r\nNotes\n",
            os.path.join(self.kdir, "Werk — Plan.md"): "# Plan\n\nÖffentlich\n".encode("utf-8"),
            os.path.join(self.kdir, "sub", "deep.md"): b"deep\n",
            os.path.join(self.mdir, "feedback_x.md"): b"---\nname: x\ndescription: d\nmetadata:\n  type: feedback\n---\nx\n",
            os.path.join(self.mdir, "leak.md"): ("key " + GH + "\n").encode(),
        }
        for p, data in self.files.items():
            with open(p, "wb") as f:
                f.write(data)
        os.environ["AIWERKSTATT_KNOWLEDGE_DIR"] = self.kdir
        os.environ["AIWERKSTATT_MEMORY_DIR"] = self.mdir

    def test_adopt_byte_exact_and_twice_is_no_change(self):
        rep = kn.adopt()
        self.assertEqual(sorted(rep["added"]), ["memory/feedback_x.md", "projects/Werk — Plan.md", "projects/demo.md",
                                                "projects/sub/deep.md"])
        self.assertEqual(len(rep["skipped"]), 1)
        self.assertNotIn(GH, json.dumps(rep), "the report names the rule, never the value")
        self.assertEqual(self.raw("projects/demo.md"), self.files[os.path.join(self.vault, "demo", "knowledge.md")])
        self.assertEqual(self.raw("projects/Werk — Plan.md"), self.files[os.path.join(self.kdir, "Werk — Plan.md")])
        self.assertEqual(os.stat(os.path.join(self.root, "projects", "demo.md")).st_mtime_ns,
                         os.stat(os.path.join(self.vault, "demo", "knowledge.md")).st_mtime_ns, "the date is kept")
        self.assertEqual(kn.list_docs()["total"], 4)
        before = self.tree()
        again = kn.adopt()
        self.assertEqual(again["added"], [], "once per source")
        forced = kn.adopt(force=True)
        self.assertEqual((forced["added"], len(forced["same"])), ([], 4))
        self.assertEqual(self.tree(), before, "importing twice changes nothing")

    def test_adopt_never_overwrites(self):
        self.put("projects/demo.md", "mine\n")
        rep = kn.adopt()
        self.assertEqual(rep["conflict"], ["projects/demo.md"])
        self.assertEqual(self.raw("projects/demo.md"), b"mine\n")

    def test_worker_job_adopts_and_watches(self):
        w = worker.Worker(jobs=[j for j in worker.default_jobs() if j.name == "firm-knowledge"])
        states = w.tick(now=1000.0)
        self.assertEqual(states.get("firm-knowledge"), "ok")
        self.assertEqual(kn.list_docs()["total"], 4)


class Zip(Fresh):
    def make(self, entries, link=None):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, data in entries.items():
                z.writestr(name, data)
            if link:
                zi = zipfile.ZipInfo(link)
                zi.external_attr = 0o120777 << 16
                z.writestr(zi, "../../etc/passwd")
        return buf.getvalue()

    def test_export_import_round_trip_and_twice(self):
        kn.save("memory/a.md", "alpha\n", by="admin", base_rev=0)
        kn.save("notes/Ä b.md", "beta\n", by="admin", base_rev=0)
        blob = kn.export_zip()
        names = zipfile.ZipFile(io.BytesIO(blob)).namelist()
        self.assertIn("INDEX.md", names)
        self.assertNotIn(".history/memory/a.md/000001.md", names)
        self.assertIn(".history/memory/a.md/000001.md", zipfile.ZipFile(io.BytesIO(kn.export_zip(True))).namelist())
        # into an empty store
        other = os.path.join(self.t, "other")
        with mock.patch.dict(os.environ, {"AIWERKSTATT_KNOWLEDGE_ROOT": other}):
            store.set_path(os.path.join(self.t, "other.db"))
            rep = kn.import_zip(blob, by="admin")
            self.assertEqual(sorted(rep["added"]), ["memory/a.md", "notes/Ä b.md"])
            with open(os.path.join(other, "notes", "Ä b.md"), "rb") as f:
                self.assertEqual(f.read(), b"beta\n")
            again = kn.import_zip(blob, by="admin")
            self.assertEqual((again["added"], len(again["same"])), ([], 2))

    def test_import_rejects_escape_links_secrets_and_conflicts(self):
        kn.save("notes/keep.md", "mine\n", by="admin", base_rev=0)
        blob = self.make({"../evil.md": "x", "/abs.md": "x", "memory/../../evil2.md": "x", "notes/keep.md": "theirs\n",
                          "notes/leak.md": "t " + GH, "notes/ok.md": "fine\n", "notes/bin.md": b"\xff\xfe",
                          "INDEX.md": "ignored", ".history/notes/ok.md/000001.md": "ignored"},
                         link="notes/link.md")
        rep = kn.import_zip(blob, by="admin")
        self.assertEqual(rep["added"], ["notes/ok.md"])
        self.assertEqual(rep["conflict"], ["notes/keep.md"])
        self.assertEqual(rep["ignored"], 2)
        reasons = {s["path"] for s in rep["skipped"]}
        self.assertEqual(reasons, {"../evil.md", "/abs.md", "memory/../../evil2.md", "notes/leak.md", "notes/bin.md",
                                   "notes/link.md"})
        self.assertFalse(os.path.exists(os.path.join(self.t, "evil.md")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "notes", "link.md")))
        self.assertEqual(self.raw("notes/keep.md"), b"mine\n")
        rep2 = kn.import_zip(self.make({"notes/keep.md": "theirs\n"}), by="admin", overwrite=True)
        self.assertEqual(rep2["overwritten"], ["notes/keep.md"])
        self.assertEqual(kn.revision_bytes("notes/keep.md", 1), b"mine\n", "overwriting keeps the history")
        with self.assertRaises(kn.Invalid):
            kn.import_zip(b"not a zip", by="admin")


# ---------------------------------------------------------------- switch off

class SwitchOff(Fresh):
    env = {"AIWERKSTATT_FIRM": "off"}

    def test_nothing_runs_while_off(self):
        self.put("memory/a.md", "x\n")
        self.assertIsNone(kn.sync())
        with self.assertRaises(kn.NotFound):
            kn.list_docs()
        with self.assertRaises(kn.NotFound):
            kn.save("memory/b.md", "y\n", by="admin", base_rev=0)
        self.assertFalse(os.path.exists(os.path.join(self.root, "INDEX.md")))
        self.assertEqual(switches.state()["features"], [])
        self.assertFalse([f for f in switches.features() if f["key"] == "knowledge"][0]["enabled"])

    def test_area_switch(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "on", "AIWERKSTATT_FIRM_KNOWLEDGE": "off"}):
            self.assertFalse(kn.enabled())
            self.assertIsNone(kn.sync())
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "on"}):
            self.assertTrue(kn.enabled())
            self.assertTrue([f for f in switches.features() if f["key"] == "knowledge"][0]["enabled"])


# ---------------------------------------------------------------- routes and roles

class Api(Fresh):
    @classmethod
    def setUpClass(cls):
        global wk, appstore
        try:
            import app as wk
            import store as appstore
        except ModuleNotFoundError as e:   # pragma: no cover - CI installs Flask
            raise unittest.SkipTest("web dependencies not installed: %s" % e)
        cls.admin = wk.app.test_client()
        with cls.admin.session_transaction() as s:
            s["user"] = [u for u in appstore.list_users() if u["role"] == "admin"][0]["name"]
        for name, role in (("kn-member", "member"), ("kn-guest", "guest")):
            if not appstore.get_user(name):
                appstore.add_user(name, "482916", role=role, allow_guest=True)
        cls.member = wk.app.test_client()
        with cls.member.session_transaction() as s:
            s["user"] = "kn-member"
        cls.guest = wk.app.test_client()
        with cls.guest.session_transaction() as s:
            s["user"] = "kn-guest"
        cls.anon = wk.app.test_client()
        names = {t["name"] for t in appstore.api_token_list()}
        if "kn-coord" in names:
            appstore.api_token_delete("kn-coord")
        cls.coord = appstore.api_token_create("kn-coord", "coordinator")

    READ = ("/api/firm/knowledge", "/api/firm/knowledge/search?q=alpha", "/api/firm/knowledge/doc?path=memory/a.md",
            "/api/firm/knowledge/revisions?path=memory/a.md", "/api/firm/knowledge/export")

    def save(self, client, **body):
        return client.put("/api/firm/knowledge/doc", json=body)

    def test_roles(self):
        r = self.save(self.admin, path="memory/a.md", content="---\nname: alpha\n---\nalpha text\n")
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["rev"], 1)
        for url in self.READ:
            self.assertEqual(self.admin.get(url).status_code, 200, url)
            self.assertEqual(self.member.get(url).status_code, 200, url)
            self.assertEqual(self.guest.get(url).status_code, 403, url)
            self.assertEqual(self.anon.get(url).status_code, 401, url)
            self.assertIn(self.anon.get(url, headers={"Authorization": "Bearer " + self.coord}).status_code, (401, 403),
                          url)
        self.assertEqual(self.save(self.member, path="memory/b.md", content="x\n").status_code, 403)
        self.assertEqual(self.save(self.guest, path="memory/b.md", content="x\n").status_code, 403)
        for url, body in (("/api/firm/knowledge/restore", {"path": "memory/a.md", "rev": 1}),
                          ("/api/firm/knowledge/adopt", {}), ("/api/firm/knowledge/rebuild", {})):
            self.assertEqual(self.member.post(url, json=body).status_code, 403, url)
            self.assertEqual(self.admin.post(url, json=body).status_code, 200, url)
        self.assertEqual(self.member.delete("/api/firm/knowledge/doc", json={"path": "memory/a.md"}).status_code, 403)
        doc = self.member.get("/api/firm/knowledge/doc?path=memory/a.md").get_json()
        self.assertEqual(doc["content"], "---\nname: alpha\n---\nalpha text\n")
        self.assertEqual([x["path"] for x in self.member.get("/api/firm/knowledge/search?q=alph").get_json()["results"]],
                         ["memory/a.md"])

    def test_write_answers(self):
        self.assertEqual(self.save(self.admin, path="notes/x.md", content="one\n").status_code, 200)
        r = self.save(self.admin, path="notes/x.md", content="two\n")
        self.assertEqual(r.status_code, 409, "no silent overwrite without base_rev")
        self.assertEqual(self.save(self.admin, path="notes/x.md", content="two\n", base_rev=1).status_code, 200)
        r = self.save(self.admin, path="notes/leak.md", content="token " + GH)
        self.assertEqual(r.status_code, 422)
        self.assertNotIn(GH, r.get_data(as_text=True))
        self.assertTrue(r.get_json()["rules"])
        self.assertEqual(self.save(self.admin, path="../x.md", content="x").status_code, 400)
        self.assertEqual(self.admin.get("/api/firm/knowledge/doc?path=notes/none.md").status_code, 404)
        r = self.save(self.admin, kind="memory", name="Größe", description="d", body="b\n")
        self.assertEqual(r.get_json()["path"], "memory/Größe.md")
        blob = self.admin.get("/api/firm/knowledge/export").data
        r = self.admin.post("/api/firm/knowledge/import", data=blob, content_type="application/zip")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["added"], [])
        r = self.admin.post("/api/firm/knowledge/import",
                            data={"file": (io.BytesIO(blob), "knowledge.zip")}, content_type="multipart/form-data")
        self.assertEqual((r.status_code, r.get_json()["added"]), (200, []))
        revs = self.member.get("/api/firm/knowledge/revisions?path=notes/x.md").get_json()["revisions"]
        self.assertEqual([x["rev"] for x in revs], [1, 2])
        one = self.member.get("/api/firm/knowledge/revisions?path=notes/x.md&rev=1").get_json()
        self.assertEqual(one["content"], "one\n")

    def test_audit_lines(self):
        self.save(self.admin, path="notes/a.md", content="a\n")
        self.admin.delete("/api/firm/knowledge/doc", json={"path": "notes/a.md"})
        actions = [r["action"] for r in audit.recent(10)]
        self.assertIn("knowledge.save", actions)
        self.assertIn("knowledge.delete", actions)

    def test_switch_off_is_404(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            for url in self.READ:
                for c in (self.admin, self.member, self.guest):
                    self.assertEqual(c.get(url).status_code, 404, url)
            self.assertEqual(self.save(self.admin, path="notes/a.md", content="a\n").status_code, 404)
        self.assertFalse(os.path.exists(os.path.join(self.root, "notes", "a.md")))


if __name__ == "__main__":
    unittest.main()
