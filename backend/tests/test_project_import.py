"""Import of existing projects (project_import.py, docs/project-import.md): repository by URL, folder, editor workspaces.

Run: cd backend && python3 -m unittest tests.test_project_import
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))   # `tests` is importable under pytest too
from tests import security_base as sb  # noqa: E402

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main"]
TOKEN = "TEST-VALUE-" + "7f3a"          # neutral placeholder, never looks like a real key


def put(path, text="x", mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    if mode:
        os.chmod(path, mode)


def tree_hash(root):
    h = hashlib.sha256()
    for dp, dn, fn in sorted(os.walk(root)):
        dn.sort()
        for n in sorted(fn):
            p = os.path.join(dp, n)
            h.update(os.path.relpath(p, root).encode())
            if not os.path.islink(p):
                h.update(open(p, "rb").read())
    return h.hexdigest()


def git_repo(path, remote=None):
    os.makedirs(path, exist_ok=True)
    subprocess.run(GIT + ["init", "-q"], cwd=path, check=True)
    put(os.path.join(path, "README.md"), "# Demo\n\nA small tool that counts words.\n")
    subprocess.run(GIT + ["add", "-A"], cwd=path, check=True)
    subprocess.run(GIT + ["commit", "-qm", "first"], cwd=path, check=True)
    if remote:
        subprocess.run(GIT + ["remote", "add", "origin", remote], cwd=path, check=True)


class Base(sb.SecurityCase):
    env = sb.OFF

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import engine
        import project_import
        cls.pi, cls.engine = project_import, engine

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="aiw-imp-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.imp = os.path.join(self.tmp, "import")
        self.ws = os.path.join(self.tmp, "ws")
        self.ed = os.path.join(self.tmp, "editor")
        for d in (self.imp, self.ws, self.ed):
            os.makedirs(d)
        for patch in (mock.patch.dict(os.environ, {"AIWERKSTATT_IMPORT_DIR": self.imp, "AIWERKSTATT_EDITOR_DIR": self.ed}),
                      mock.patch.object(self.pi, "WORKSPACES", self.ws)):
            patch.start()
            self.addCleanup(patch.stop)
        self.created = []
        self.addCleanup(self.cleanup_projects)

    def cleanup_projects(self):
        for pid in self.created:
            self.engine.delete_project(pid)

    def do_import(self, rel, **kw):
        res = self.pi.import_folder("mounted", rel, "robert", "demo", None, **kw)
        self.created.append(res["project"]["id"])
        return res


class Recognise(Base):
    def test_describe_stack_readme_tests_and_remote_without_credentials(self):
        p = os.path.join(self.imp, "shop")
        put(os.path.join(p, "package.json"), json.dumps({"name": "shop", "scripts": {"test": "node --test"}}))
        put(os.path.join(p, "README.md"), "# Shop\n\n![badge](x.svg)\n\nA tiny **web shop** with a [cart](cart.md).\n\nMore.\n")
        put(os.path.join(p, "tests", "cart.test.js"), "//")
        put(os.path.join(p, ".git", "config"),
            '[core]\n\tbare = false\n[remote "origin"]\n\turl = https://user:' + TOKEN + '@example.test/o/shop.git\n')
        d = self.pi.describe(p)
        self.assertEqual(d["stack"], ["Node.js"])
        self.assertTrue(d["readme"] and d["tests"] and d["git"])
        self.assertEqual(d["test_hint"], "npm test")
        self.assertEqual(d["descr"], "A tiny web shop with a cart.")
        self.assertNotIn(TOKEN, d["remote"])
        self.assertEqual(self.pi.normalize_remote(d["remote"]), "example.test/o/shop")

    def test_remote_spellings_compare_equal(self):
        n = self.pi.normalize_remote
        self.assertEqual(n("git@Example.test:o/r.git"), n("https://example.test/o/r/"))
        self.assertEqual(n("https://tok@example.test/o/r.git"), "example.test/o/r")
        self.assertEqual(n(""), "")

    def test_python_and_static_and_unknown(self):
        put(os.path.join(self.imp, "a", "pyproject.toml"), '[project]\nname="a"\ndescription="Does a thing"\n')
        put(os.path.join(self.imp, "a", "tests", "test_a.py"), "")
        put(os.path.join(self.imp, "b", "index.html"), "<p>hi</p>")
        os.makedirs(os.path.join(self.imp, "c"))
        a, b, c = (self.pi.describe(os.path.join(self.imp, n)) for n in "abc")
        self.assertEqual((a["stack"], a["descr"], a["test_hint"]), (["Python"], "Does a thing", "pytest"))
        self.assertEqual(b["stack"], ["Static web"])
        self.assertEqual(c["stack"], [])


class Scan(Base):
    def test_finds_projects_and_skips_dependencies(self):
        put(os.path.join(self.imp, "one", "package.json"), "{}")
        put(os.path.join(self.imp, "one", "node_modules", "dep", "package.json"), "{}")
        put(os.path.join(self.imp, "group", "two", "pyproject.toml"), "")
        put(os.path.join(self.imp, "group", "two", "sub", "package.json"), "{}")     # inside a project: not listed
        git_repo(os.path.join(self.imp, "group", "three"))
        put(os.path.join(self.imp, "notes", "todo.txt"), "")
        put(os.path.join(self.imp, "deep", "a", "b", "c", "d", "package.json"), "{}")  # deeper than the search
        found = {e["path"] for e in self.pi.scan()}
        self.assertEqual(found, {"one", "group/two", "group/three"})

    def test_no_mounted_folder_is_a_sentence(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_IMPORT_DIR": os.path.join(self.tmp, "nope")}):
            with self.assertRaises(self.pi.ImportRefused) as cm:
                self.pi.scan()
        self.assertIn("Mount one", str(cm.exception))

    def test_paths_cannot_leave_the_import_folder(self):
        outside = os.path.join(self.tmp, "outside")
        put(os.path.join(outside, "package.json"), "{}")
        os.symlink(outside, os.path.join(self.imp, "link"))
        for rel in ("..", "../outside", "a/../../outside", "link"):
            with self.assertRaises(self.pi.ImportRefused, msg=rel):
                self.pi.resolve("mounted", rel)


class FolderImport(Base):
    def test_copy_leaves_original_alone_skips_secrets_and_dependencies(self):
        p = os.path.join(self.imp, "tool")
        git_repo(p, remote="https://example.test/o/tool.git")
        put(os.path.join(p, "package.json"), "{}")
        put(os.path.join(p, ".env"), "KEY=1")
        put(os.path.join(p, ".env.example"), "KEY=")
        put(os.path.join(p, "deploy.pem"), "x")
        put(os.path.join(p, "node_modules", "x", "i.js"), "x")
        os.symlink("/etc/hostname", os.path.join(p, "evil-link"))
        subprocess.run(GIT + ["add", "-A"], cwd=p, check=True)
        subprocess.run(GIT + ["commit", "-qm", "more"], cwd=p, check=True)
        put(os.path.join(p, ".git", "hooks", "post-checkout"), "#!/bin/sh\ntouch HOOK-RAN\n", 0o755)
        before = tree_hash(p)
        res = self.do_import("tool")
        pid = res["project"]["id"]
        dst = os.path.join(self.ws, pid)
        self.assertEqual(tree_hash(p), before, "the original must stay untouched")
        names = {os.path.relpath(os.path.join(dp, n), dst) for dp, _d, fn in os.walk(dst) for n in fn
                 if not dp.startswith(os.path.join(dst, ".git"))}
        self.assertIn("package.json", names)
        self.assertIn(".env.example", names)
        self.assertNotIn(".env", names)
        self.assertNotIn("deploy.pem", names)
        self.assertFalse(os.path.exists(os.path.join(dst, "node_modules")))
        self.assertFalse(os.path.lexists(os.path.join(dst, "evil-link")))
        self.assertFalse(os.path.exists(os.path.join(dst, ".git", "hooks", "post-checkout")))
        self.assertFalse(os.path.exists(os.path.join(dst, "HOOK-RAN")))
        self.assertEqual(res["skipped_secrets"], 2)
        self.assertEqual(res["branch"], "aiwerkstatt")
        head = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=dst, capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, "aiwerkstatt")
        # the card
        proj = self.engine.get_project(pid)
        self.assertEqual(proj["name"], "tool")
        self.assertEqual(proj["descr"], "A small tool that counts words.")
        self.assertEqual(proj["emoji"], "🟩")
        self.assertEqual(self.pi.import_of(pid)["kind"], "folder")

    def test_duplicates_are_recognised_and_blocked(self):
        git_repo(os.path.join(self.imp, "a"), remote="https://example.test/o/same.git")
        git_repo(os.path.join(self.imp, "b"), remote="git@example.test:o/same.git")
        first = self.do_import("a")
        with self.assertRaises(self.pi.ImportRefused) as cm:
            self.do_import("a")
        self.assertEqual(cm.exception.status, 409)
        with self.assertRaises(self.pi.ImportRefused) as cm:       # same repository from another folder
            self.do_import("b")
        self.assertIn("already imported", str(cm.exception))
        listed = {e["path"]: e["duplicate"] for e in self.pi.scan()}
        self.assertEqual(listed["a"]["reason"], "folder")
        self.assertEqual(listed["b"]["reason"], "repository")
        self.assertEqual(listed["b"]["project_id"], first["project"]["id"])
        again = self.do_import("b", force=True)
        self.assertNotEqual(again["project"]["id"], first["project"]["id"])

    def test_too_big_is_refused_and_leaves_nothing(self):
        put(os.path.join(self.imp, "big", "package.json"), "{}")
        put(os.path.join(self.imp, "big", "data.bin"), "x" * 5000)
        before = set(os.listdir(self.ws))
        with mock.patch.object(self.pi, "max_bytes", lambda: 1000):
            with self.assertRaises(self.pi.ImportRefused) as cm:
                self.do_import("big")
        self.assertIn("too big", str(cm.exception))
        self.assertEqual(set(os.listdir(self.ws)), before)

    def test_imported_project_gets_the_existing_project_preamble(self):
        put(os.path.join(self.imp, "p", "package.json"), "{}")
        pid = self.do_import("p")["project"]["id"]
        self.assertIs(self.engine.preamble_for(pid), self.engine.IMPORT_PREAMBLE)
        fresh = self.engine.create_project("plain " + pid, "✨", "", "robert")
        self.created.append(fresh["id"])
        self.assertIs(self.engine.preamble_for(fresh["id"]), self.engine.PREAMBLE)

    def test_delete_forgets_the_import_and_its_token(self):
        put(os.path.join(self.imp, "p", "package.json"), "{}")
        pid = self.do_import("p")["project"]["id"]
        self.engine.store.set_secret(self.pi.SECRET_PREFIX + pid, TOKEN)
        self.engine.delete_project(pid)
        self.assertIsNone(self.pi.import_of(pid))
        self.assertIsNone(self.engine.store.get_secret(self.pi.SECRET_PREFIX + pid))


class RepoImport(Base):
    def test_url_rules(self):
        public = [(0, 0, 0, 0, ("93.184.216.34", 0))]
        with mock.patch.object(self.pi.socket, "getaddrinfo", return_value=public):
            ok, host, path = self.pi.validate_url("github.com/owner/name")
            self.assertEqual((ok, host, path), ("https://github.com/owner/name", "github.com", "owner/name"))
            for bad in ("http://github.com/o/r", "https://user:pw@github.com/o/r", "https://github.com/",
                        "ssh://git@github.com/o/r", "file:///etc", "ext::sh -c id", "-oProxyCommand=x", "", "o/r",
                        "https://github.com/../etc"):
                with self.assertRaises(self.pi.ImportRefused, msg=bad):
                    self.pi.validate_url(bad)
        for ip in ("127.0.0.1", "169.254.169.254", "::1", "0.0.0.0"):
            with mock.patch.object(self.pi.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, (ip, 0))]):
                with self.assertRaises(self.pi.ImportRefused, msg=ip):
                    self.pi.validate_url("https://x.example/o/r")
        with mock.patch.object(self.pi.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("10.0.0.5", 0))]):
            with self.assertRaises(self.pi.ImportRefused):
                self.pi.validate_url("https://git.lan/o/r")
            with mock.patch.dict(os.environ, {"AIWERKSTATT_IMPORT_ALLOW_PRIVATE": "on"}):
                self.assertEqual(self.pi.validate_url("https://git.lan/o/r")[1], "git.lan")

    def test_token_goes_to_git_through_the_environment_only(self):
        env = self.pi._git_env(TOKEN, "git.example.test")
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "http.https://git.example.test/.extraheader")
        self.assertIn("AUTHORIZATION: basic", env["GIT_CONFIG_VALUE_0"])
        self.assertNotIn("GIT_CONFIG_COUNT", self.pi._git_env())
        done = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(self.pi.subprocess, "run", return_value=done) as run:
            self.pi._run_git(["clone", "--", "https://git.example.test/o/r", "/tmp/x"], "/tmp", TOKEN, "git.example.test")
        self.assertNotIn(TOKEN, " ".join(run.call_args.args[0]))
        self.assertNotIn("basic", " ".join(run.call_args.args[0]))
        failed = mock.Mock(returncode=128, stdout="", stderr="fatal: bad " + TOKEN + " " + env["GIT_CONFIG_VALUE_0"])
        with mock.patch.object(self.pi.subprocess, "run", return_value=failed):
            with self.assertRaises(self.pi.ImportRefused) as cm:
                self.pi._run_git(["clone"], "/tmp", TOKEN, "git.example.test")
        self.assertNotIn(TOKEN, str(cm.exception))

    def test_clone_creates_project_stores_token_encrypted_and_blocks_duplicate(self):
        bare = os.path.join(self.tmp, "remote.git")
        src = os.path.join(self.tmp, "src")
        git_repo(src)
        put(os.path.join(src, "go.mod"), "module x\n")
        subprocess.run(GIT + ["add", "-A"], cwd=src, check=True)
        subprocess.run(GIT + ["commit", "-qm", "mod"], cwd=src, check=True)
        subprocess.run(["git", "clone", "-q", "--bare", src, bare], check=True)
        res = self.pi.import_repo(bare, "robert", "demo", None, token=TOKEN, protocols="file")
        pid = res["project"]["id"]
        self.created.append(pid)
        self.assertEqual(res["stack"], ["Go"])
        self.assertEqual(res["branch"], "aiwerkstatt")
        self.assertTrue(os.path.isfile(os.path.join(self.ws, pid, "go.mod")))
        self.assertFalse([n for n in os.listdir(self.ws) if n.startswith(".import-")])
        self.assertEqual(self.engine.store.get_secret(self.pi.SECRET_PREFIX + pid), TOKEN)
        raw = self.engine.db.query_one("SELECT value FROM secrets WHERE key=?", (self.pi.SECRET_PREFIX + pid,))["value"]
        self.assertNotIn(TOKEN, raw or "")
        cfg = open(os.path.join(self.ws, pid, ".git", "config")).read()
        self.assertNotIn(TOKEN, cfg)
        with self.assertRaises(self.pi.ImportRefused) as cm:
            self.pi.import_repo(bare, "robert", "demo", None, protocols="file")
        self.assertEqual(cm.exception.status, 409)

    def test_failed_clone_leaves_nothing(self):
        before = set(os.listdir(self.ws))
        with self.assertRaises(self.pi.ImportRefused):
            self.pi.import_repo(os.path.join(self.tmp, "missing.git"), "robert", "demo", None, protocols="file")
        self.assertEqual(set(os.listdir(self.ws)), before)


class EditorWorkspaces(Base):
    def test_workspace_file_with_comments_and_recent_folders(self):
        put(os.path.join(self.imp, "code", "api", "pyproject.toml"), "")
        put(os.path.join(self.imp, "code", "web", "package.json"), "{}")
        put(os.path.join(self.imp, "code", "solo", "package.json"), "{}")
        put(os.path.join(self.imp, "code", "suite.code-workspace"),
            '{\n  // two folders\n  "folders": [ {"path": "api"}, {"path": "web"}, {"path": "../../elsewhere"}, ],\n'
            '  "settings": {"a": "x // not a comment"}\n}\n')
        storage = {"backupWorkspaces": {"folders": [{"folderUri": "file:///home/me/projects/code/solo"},
                                                    {"folderUri": "file:///home/me/projects/gone"}]},
                   "profileAssociations": {"workspaces": {"file:///C:/Users/me/code/api": "default"}}}
        put(os.path.join(self.ed, "User", "globalStorage", "storage.json"), json.dumps(storage))
        groups = self.pi.editor_workspaces()
        by = {g["label"] or g["via"]: g for g in groups}
        self.assertEqual({e["path"] for e in by["suite"]["projects"]}, {"code/api", "code/web"})
        self.assertEqual([e["path"] for e in by["recent"]["projects"]], ["code/solo"])   # api was already in a workspace
        self.assertEqual(by["suite"]["projects"][0]["stack"], ["Python"])

    def test_workspace_folders_cannot_point_outside(self):
        outside = os.path.join(self.tmp, "outside")
        put(os.path.join(outside, "package.json"), "{}")
        put(os.path.join(self.imp, "w.code-workspace"), json.dumps({"folders": [{"path": outside}, {"path": "../outside"}]}))
        self.assertEqual(self.pi.editor_workspaces(), [])

    def test_workspace_listed_in_the_editor_storage_only(self):
        put(os.path.join(self.imp, "p", "package.json"), "{}")
        put(os.path.join(self.imp, "p", "p.code-workspace"), '{"folders": [{"path": "."}]}')
        groups = self.pi.editor_workspaces()
        self.assertEqual([[e["path"] for e in g["projects"]] for g in groups], [["p"]])


class Api(sb.SecurityCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import project_import
        import engine
        cls.pi, cls.engine = project_import, engine

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="aiw-imp-api-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.imp, self.ws = os.path.join(self.tmp, "import"), os.path.join(self.tmp, "ws")
        os.makedirs(self.imp)
        os.makedirs(self.ws)
        for patch in (mock.patch.dict(os.environ, {"AIWERKSTATT_IMPORT_DIR": self.imp}),
                      mock.patch.object(self.pi, "WORKSPACES", self.ws)):
            patch.start()
            self.addCleanup(patch.stop)
        put(os.path.join(self.imp, "one", "package.json"), "{}")
        self.admin = self.browser(self.user("admin", "4821"), "4821")
        self.member = self.browser(self.user("member", "4821"), "4821")
        self.guest = self.browser(self.user("guest", "4821"), "4821")
        self.ids = []
        self.addCleanup(lambda: [self.engine.delete_project(i) for i in self.ids])

    def test_roles(self):
        for b, code in ((self.admin, 200), (self.member, 403), (self.guest, 403)):
            self.assertEqual(b.get("/api/import/scan").status_code, code)
            self.assertEqual(b.get("/api/import/workspaces").status_code, code)
        self.assertEqual(self.member.get("/api/import/sources").status_code, 200)
        self.assertEqual(self.guest.get("/api/import/sources").status_code, 403)
        body = {"items": [{"root": "mounted", "path": "one"}], "provider": "demo"}
        self.assertEqual(self.member.post("/api/import/folders", body).status_code, 403)
        self.assertEqual(self.guest.post("/api/import/repo", {"url": "https://github.com/o/r", "provider": "demo"}).status_code, 403)

    def test_scan_then_import_through_the_api(self):
        r = self.admin.get("/api/import/scan")
        self.assertEqual([e["path"] for e in r.get_json()["projects"]], ["one"])
        r = self.admin.post("/api/import/folders", {"items": [{"root": "mounted", "path": "one"}], "provider": "demo"})
        self.assertEqual(r.status_code, 201, r.get_json())
        row = r.get_json()["results"][0]
        self.ids.append(row["project"]["id"])
        self.assertTrue(row["ok"])
        self.assertTrue(os.path.isdir(os.path.join(self.ws, row["project"]["id"])))
        again = self.admin.post("/api/import/folders", {"items": [{"root": "mounted", "path": "one"}], "provider": "demo"})
        self.assertEqual(again.status_code, 400)
        self.assertFalse(again.get_json()["results"][0]["ok"])
        self.assertEqual(again.get_json()["results"][0]["status"], 409)
        listed = self.admin.get("/api/import/scan").get_json()["projects"][0]
        self.assertEqual(listed["duplicate"]["reason"], "folder")

    def test_bad_requests(self):
        self.assertEqual(self.admin.post("/api/import/folders", {"items": []}).status_code, 400)
        r = self.admin.post("/api/import/folders", {"items": [{"path": "../x"}], "provider": "demo"})
        self.assertFalse(r.get_json()["results"][0]["ok"])
        r = self.member.post("/api/import/repo", {"url": "http://example.test/o/r", "provider": "demo"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("https", r.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
