"""Export of projects, tasks and settings and the restore into a fresh installation (docs/data-transfer.md).

Run: cd backend && python3 -m unittest tests.test_data_transfer
"""
import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile

for _n in ("AIWERKSTATT_DATA", "AIWERKSTATT_WORKSPACES"):
    os.environ.setdefault(_n, tempfile.mkdtemp(prefix="aiw-transfer-"))

try:
    import app as wk
except ModuleNotFoundError:   # pragma: no cover - CI installs Flask
    wk = None

import config
import db
import engine
import project_import
import review
import store
import update_settings

# built at run time so that no key-shaped literal is in the repository
FAKE_KEY = "sk-" + "ant-" + "api03-" + "x" * 40
PROVIDER_KEY = "sk-" + "ant-" + "api03-" + "p" * 40


def wipe():
    """The state of a fresh installation: no projects, no files, no settings."""
    for table in ("projects", "threads", "tasks", "events", "thread_seen", "pubmeta", "project_imports",
                  "model_usage", "auto_decision"):
        db.execute("DELETE FROM %s" % table)
    for d in (project_import.WORKSPACES, review.SNAPSHOTS):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d, exist_ok=True)
    for f in (update_settings.SETTINGS_FILE,):
        if os.path.exists(f):
            os.remove(f)
    store.delete_secret("provider:claude:key")


def put(pid, rel, text):
    path = os.path.join(project_import.WORKSPACES, pid, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def counts():
    return {t: db.query_one("SELECT COUNT(*) c FROM %s" % t)["c"]
            for t in ("projects", "threads", "tasks", "events", "thread_seen", "pubmeta")}


def seed():
    wipe()
    for name in ("Alpha shop", "Beta"):
        p = engine.create_project(name, "🛒", "demo", "admin", provider="demo")
        pid = p["id"]
        put(pid, "index.html", "<h1>%s</h1>" % name)
        put(pid, "src/app.py", "print(1)\n")
        put(pid, ".env", "TOKEN=1\n")
        put(pid, "config.py", "KEY = '%s'\n" % FAKE_KEY)
        put(pid, "node_modules/x/y.js", "x")
        put(pid, ".git/HEAD", "ref: refs/heads/aiwerkstatt\n")
        put(pid, ".git/hooks/post-checkout", "#!/bin/sh\necho no\n")
        put(pid, ".git/config", "[core]\n\tfsmonitor = /bin/evil\n[remote \"origin\"]\n\turl = https://u:pw@example.com/r.git\n")
        for status in ("done", "queued"):
            tid = db.execute("INSERT INTO threads(project_id,title,state,session_id,created_at) VALUES(?,?,?,?,?)",
                             (pid, "Task " + status, "open", "abc", store.now())).lastrowid
            task = db.execute("INSERT INTO tasks(thread_id,kind,status,created_at) VALUES(?,?,?,?)",
                              (tid, "new", status, store.now())).lastrowid
            ev = db.execute("INSERT INTO events(thread_id,task_id,type,text,author,created_at) VALUES(?,?,?,?,?,?)",
                            (tid, task, "user", "use %s please" % FAKE_KEY, "admin", store.now())).lastrowid
            db.execute("INSERT INTO thread_seen(user,thread_id,seen_id) VALUES(?,?,?)", ("admin", tid, ev))
    db.execute("INSERT INTO pubmeta(project_id,repo) VALUES(?,?)", (pid, "o/r"))
    store.set_secret("provider:claude:key", PROVIDER_KEY)
    update_settings.set_auto(True)


@unittest.skipIf(wk is None, "web dependencies not installed")
class TransferTest(unittest.TestCase):
    def setUp(self):
        import data_transfer
        self.dt = data_transfer
        seed()
        if not store.get_user("admin"):
            store.add_user("admin", "482916", role="admin")
        self.client = wk.app.test_client()
        with self.client.session_transaction() as s:
            s["user"] = "admin"
        os.environ["AIWERKSTATT_FIRM_SECURITY"] = "off"

    def export(self):
        r = self.client.post("/api/data/export", json={})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        meta = r.get_json()
        d = self.client.get("/api/data/export/" + meta["id"])
        self.assertEqual(d.status_code, 200)
        blob = d.get_data()
        d.close()
        self.assertEqual(hashlib.sha256(blob).hexdigest(), meta["sha256"])
        return meta, blob

    def upload(self, blob):
        return self.client.post("/api/data/import", data=blob, content_type="application/zip")

    def test_round_trip_into_a_fresh_installation(self):
        before = counts()
        meta, blob = self.export()
        self.assertEqual(meta["counts"], {"projects": 2, "tasks": 4, "messages": 4, "files": 8})
        wipe()
        r = self.upload(blob)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        pre = r.get_json()
        self.assertEqual([p["skip"] for p in pre["projects"]], [None, None])
        self.assertEqual(counts()["projects"], 0, "a preview changes nothing")
        self.assertIn("claude", pre["reenter"]["providers"])
        out = self.client.post("/api/data/import/" + pre["id"], json={"settings": True}).get_json()
        self.assertEqual(out["restored"], {"projects": 2, "tasks": 4, "messages": 4, "files": 8})
        self.assertEqual(out["skipped"], [])
        self.assertEqual(out["settings_failed"], [])
        self.assertEqual(counts(), before)
        self.assertTrue(update_settings.auto_enabled())
        statuses = sorted(r["status"] for r in db.query_all("SELECT status FROM tasks"))
        self.assertEqual(statuses, ["done", "done", "failed", "failed"])
        self.assertTrue(all(r["error"] for r in db.query_all("SELECT error FROM tasks WHERE status='failed'")))
        self.assertEqual(db.query_one("SELECT COUNT(*) c FROM threads WHERE session_id<>''")["c"], 0)
        # the read markers point at the restored messages
        self.assertEqual(db.query_one("SELECT COUNT(*) c FROM thread_seen s JOIN events e ON e.id=s.seen_id "
                                      "AND e.thread_id=s.thread_id")["c"], 4)
        root = os.path.join(project_import.WORKSPACES, "alpha-shop")
        self.assertTrue(os.path.isfile(os.path.join(root, "src", "app.py")))

    def test_no_keys_in_the_file(self):
        _meta, blob = self.export()
        z = zipfile.ZipFile(io.BytesIO(blob))
        names = z.namelist()
        self.assertFalse([n for n in names if n.endswith((".env", "config.py")) and "/.git/" not in n])
        self.assertFalse([n for n in names if "node_modules" in n or "/.git/hooks/" in n])
        for n in names:
            body = z.read(n)
            for secret in (FAKE_KEY, PROVIDER_KEY, "u:pw@", "fsmonitor", "pin_hash"):
                self.assertNotIn(secret.encode(), body, n)
        manifest = json.loads(z.read("manifest.json"))
        self.assertIn("workspaces/beta/config.py", manifest["left_out"])

    def test_existing_projects_are_never_overwritten(self):
        _meta, blob = self.export()
        put("beta", "index.html", "newer")
        pre = self.upload(blob).get_json()
        self.assertEqual({p["skip"] for p in pre["projects"]}, {"exists"})
        out = self.client.post("/api/data/import/" + pre["id"], json={"settings": False}).get_json()
        self.assertEqual(out["restored"]["projects"], 0)
        self.assertEqual(len(out["skipped"]), 2)
        with open(os.path.join(project_import.WORKSPACES, "beta", "index.html"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "newer")

    def _rewrite(self, blob, change, reseal=False):
        src = zipfile.ZipFile(io.BytesIO(blob))
        data = {n: src.read(n) for n in src.namelist()}
        change(data)
        if reseal:
            m = json.loads(data["manifest.json"])
            m["files"] = {n: hashlib.sha256(b).hexdigest() for n, b in data.items() if not n.startswith("manifest")}
            data["manifest.json"] = json.dumps(m).encode()
            data["manifest.sha256"] = hashlib.sha256(data["manifest.json"]).hexdigest().encode()
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for n, b in data.items():
                z.writestr(n, b)
        return out.getvalue()

    def test_damaged_unsafe_and_newer_files_are_refused(self):
        _meta, blob = self.export()
        wipe()

        def damage(d):
            d["workspaces/beta/index.html"] = b"changed"

        def escape(d):
            d["workspaces/beta/../../escape.txt"] = b"x"

        def hook(d):
            d["workspaces/beta/.git/hooks/post-checkout"] = b"x"

        def newer(d):
            m = json.loads(d["manifest.json"])
            m["version"] = "99.0.0"
            d["manifest.json"] = json.dumps(m).encode()
            d["manifest.sha256"] = hashlib.sha256(d["manifest.json"]).hexdigest().encode()

        for body, code in ((self._rewrite(blob, damage), "checksum"), (self._rewrite(blob, escape, True), "unsafe"),
                           (self._rewrite(blob, hook, True), "unsafe"), (self._rewrite(blob, newer), "newer"),
                           (b"not a zip", "bad_file")):
            r = self.upload(body)
            self.assertEqual(r.status_code, 400)
            self.assertEqual(r.get_json()["code"], code)
        self.assertEqual(counts()["projects"], 0)
        self.assertEqual(os.listdir(os.path.join(config.DATA, "transfer")) and
                         [n for n in os.listdir(os.path.join(config.DATA, "transfer")) if n.startswith("import-")], [])

    def test_admins_only(self):
        if not store.get_user("mona"):
            store.add_user("mona", "482916", role="member")
        c = wk.app.test_client()
        with c.session_transaction() as s:
            s["user"] = "mona"
        self.assertEqual(c.post("/api/data/export", json={}).status_code, 403)
        self.assertEqual(c.post("/api/data/import", data=b"x").status_code, 403)
        self.assertEqual(wk.app.test_client().post("/api/data/export", json={}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
