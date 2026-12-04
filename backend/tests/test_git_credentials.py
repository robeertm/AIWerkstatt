"""GitHub credentials never appear on a command line.

`/proc/<pid>/cmdline` is readable by every local user, and container processes show up in the
host's process list. Publishing must therefore hand the token to git through the environment of
that one git process (http.extraheader via GIT_CONFIG_*), never in argv or in a remote URL.

Run: cd backend && python3 -m unittest discover -s tests"""
import ast
import base64
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="aiw-test-")
os.environ.setdefault("AIWERKSTATT_DATA", _TMP)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import publish  # noqa: E402

VALUE = "TEST-VALUE-" + "4d2c9e"          # neutral placeholder, does not look like a real key
B64 = base64.b64encode(("x-access-token:" + VALUE).encode()).decode()
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


class _Done:
    returncode = 0
    stdout = ""
    stderr = ""


class GitHelper(unittest.TestCase):
    def test_token_only_in_environment(self):
        with mock.patch.object(publish.subprocess, "run", return_value=_Done()) as run:
            publish._git(["push", "-f", "origin", "main"], "/tmp", VALUE)
        argv = run.call_args.args[0]
        env = run.call_args.kwargs["env"]
        self.assertEqual(argv, ["git", "push", "-f", "origin", "main"])
        self.assertNotIn(VALUE, " ".join(argv))
        self.assertNotIn(B64, " ".join(argv))
        self.assertEqual(env["GIT_CONFIG_COUNT"], "1")
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "http.https://github.com/.extraheader")
        self.assertEqual(env["GIT_CONFIG_VALUE_0"], "AUTHORIZATION: basic " + B64)

    def test_no_credentials_without_token(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GIT_CONFIG_COUNT", None)
            with mock.patch.object(publish.subprocess, "run", return_value=_Done()) as run:
                publish._git(["init", "-q"], "/tmp")
        self.assertNotIn("GIT_CONFIG_COUNT", run.call_args.kwargs["env"])

    def test_error_output_is_redacted(self):
        bad = _Done()
        bad.returncode = 1
        bad.stderr = "fatal: %s rejected (%s)" % (VALUE, "AUTHORIZATION: basic " + B64)
        with mock.patch.object(publish.subprocess, "run", return_value=bad):
            with self.assertRaises(ValueError) as cm:
                publish._git(["push"], "/tmp", VALUE)
        self.assertNotIn(VALUE, str(cm.exception))
        self.assertNotIn(B64, str(cm.exception))


class PublishFlow(unittest.TestCase):
    def setUp(self):
        self.ws = tempfile.mkdtemp(prefix="aiw-ws-")
        with open(os.path.join(self.ws, "index.html"), "w") as f:
            f.write("<h1>hi</h1>\n")

    def tearDown(self):
        shutil.rmtree(self.ws, ignore_errors=True)

    def test_publish_never_puts_the_token_in_argv_or_url(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append((list(argv), kw.get("env") or {}))
            return _Done()

        secrets = {"github:token": VALUE, "github:login": "someone"}
        with mock.patch.object(publish, "has_files", return_value=True), \
             mock.patch.object(publish, "scan_project", return_value={"blocking": 0}), \
             mock.patch.object(publish.store, "get_secret", side_effect=secrets.get), \
             mock.patch.object(publish, "_ensure_repo", return_value={"default_branch": "main"}), \
             mock.patch.object(publish, "workspace", return_value=self.ws), \
             mock.patch.object(publish, "db_upsert_pub"), \
             mock.patch.object(publish.subprocess, "run", side_effect=fake_run):
            publish.publish_project("demo", "Demo", "demo", private=True)

        self.assertTrue(calls)
        for argv, _env in calls:
            joined = " ".join(argv)
            self.assertNotIn(VALUE, joined)
            self.assertNotIn(B64, joined)
            self.assertNotRegex(joined, r"https?://[^/\s]+@")
        remote = [a for a, _ in calls if a[1:3] == ["remote", "add"]][0]
        self.assertEqual(remote[-1], "https://github.com/someone/demo.git")
        push = [(a, e) for a, e in calls if "push" in a][0]
        self.assertEqual(push[1].get("GIT_CONFIG_VALUE_0"), "AUTHORIZATION: basic " + B64)


class NoCredentialsOnCommandLines(unittest.TestCase):
    """Static guard over the shipped code: no credential URLs, no Authorization header in argv."""
    RULES = [
        ("credentials in URL", re.compile(r"https?://[^\s/\"'@]*:(?:%s|\$\{?\w+|\{\w)[^\s@]*@")),
        ("credentials in URL", re.compile(r"https?://x-access-token:")),
        ("Authorization header in argv", re.compile(r"Authorization:\s*(?:Bearer|token|Basic|basic)\s+\$")),
        ("Authorization header in argv", re.compile(r"[\"'](?:-H|--header)[\"']\s*,\s*f?[\"']Authorization")),
        ("extraheader in argv", re.compile(r"[\"']-c[\"']\s*,\s*f?[\"'][^\"']*extraheader=|-c\s+http\.\S*extraheader=")),
    ]
    SKIP = {".git", "node_modules", "__pycache__", "dist", ".venv", "venv", "tests"}

    def test_shipped_code_is_clean(self):
        hits = []
        for d, sub, files in os.walk(REPO_ROOT):
            sub[:] = [s for s in sub if s not in self.SKIP]
            for fn in files:
                if not fn.endswith((".py", ".sh", ".yml", ".yaml")):
                    continue
                p = os.path.join(d, fn)
                with open(p, encoding="utf-8", errors="replace") as f:
                    for n, line in enumerate(f, 1):
                        if line.lstrip().startswith("#"):
                            continue
                        for name, rx in self.RULES:
                            if rx.search(line):
                                hits.append("%s:%d %s" % (os.path.relpath(p, REPO_ROOT), n, name))
        self.assertEqual(hits, [])

    def test_guard_catches_a_bait(self):
        bait = 'remote = "https://' + 'x-access-token:%s@github.com/%s.git" % (t, r)'
        self.assertTrue(any(rx.search(bait) for _, rx in self.RULES))
        bait2 = 'curl -H "' + 'Authorization: Bearer $TOKEN" https://api.github.com'
        self.assertTrue(any(rx.search(bait2) for _, rx in self.RULES))


class NoCredentialsInArgv(unittest.TestCase):
    """Static guard on the syntax tree (entry S2): what is handed to a program as its argument list never carries a
    credential. Looks at every call that starts a program (subprocess, os.system and friends) in ``backend/firm``,
    the rest of ``backend`` and ``agent-runner``, and at what ``build_argv`` returns. An argument list that is a
    variable is followed through the assignments and ``append``/``extend`` calls of its function. A name that says
    token, secret, password, credential, api key, bearer, authorization or oauth, or a text with an Authorization
    header, a ``--token``-style option or credentials in front of a host, is a finding. Secrets go in through the
    environment of the one process or through a file, never through argv (``/proc/<pid>/cmdline`` is world readable)."""
    DIRS = ("backend/firm", "backend", "agent-runner")
    SPAWN = {"subprocess": {"run", "Popen", "call", "check_call", "check_output"},
             "os": {"system", "popen", "execv", "execve", "execvp", "execvpe", "execl", "execle", "execlp",
                    "execlpe", "spawnv", "spawnve", "spawnvp", "spawnl", "spawnle", "spawnlp"}}
    BAD_NAME = re.compile(r"(?i)token|secret|passw|credential|api_?key|bearer|authorization|oauth")
    BAD_TEXT = re.compile(r"(?i)authorization\s*:|\bbearer\s|extraheader|--?(?:password|passwd|token|api-?key|secret)\b"
                          r"|://[^/\s]*:[^/\s]*@")

    @staticmethod
    def _files():
        seen = set()
        for rel in NoCredentialsInArgv.DIRS:
            base = os.path.join(REPO_ROOT, rel)
            for d, sub, files in os.walk(base):
                sub[:] = [x for x in sub if x not in ("tests", "__pycache__", "node_modules", "fixtures")]
                if rel == "backend" and d != base and not d.startswith(os.path.join(base, "firm")) \
                        and not d.startswith(os.path.join(base, "providers")):
                    continue
                for fn in files:
                    p = os.path.join(d, fn)
                    if fn.endswith(".py") and p not in seen:
                        seen.add(p)
                        yield p

    @classmethod
    def _is_spawn(cls, call):
        f = call.func
        return isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) \
            and f.attr in cls.SPAWN.get(f.value.id, ())

    @staticmethod
    def _assigned(fn_node, name):
        """Expressions put into the variable ``name`` inside one function (assignments, +=, append/extend/insert)."""
        out = []
        for n in ast.walk(fn_node):
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in n.targets):
                out.append(n.value)
            elif isinstance(n, (ast.AugAssign, ast.AnnAssign)) and isinstance(n.target, ast.Name) \
                    and n.target.id == name and n.value is not None:
                out.append(n.value)
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("append", "extend", "insert") \
                    and isinstance(n.func.value, ast.Name) and n.func.value.id == name:
                out.extend(n.args)
        return out

    # ``--secret-env-vars=A,B`` (Copilot CLI) lists the NAMES of environment variables the CLI must hide from its own
    # tool output - the values never travel in argv. Only that exact shape of option is exempt: upper-case variable
    # names, nothing else after the equals sign (``--secret=abc`` or ``--secret-env-vars=abc123`` stay findings).
    NAMES_ONLY = re.compile(r"--secret-env-vars=[A-Z][A-Z0-9_]*(?:,[A-Z][A-Z0-9_]*)*\Z")

    @classmethod
    def _bad(cls, expr):
        for n in ast.walk(expr):
            ident = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else None
            if ident and cls.BAD_NAME.search(ident):
                return "name %r" % ident
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and cls.BAD_TEXT.search(n.value) \
                    and not cls.NAMES_ONLY.match(n.value):
                return "text %r" % n.value[:40]
            if isinstance(n, ast.JoinedStr):       # an f-string is checked with its holes marked, so a split URL shows
                text = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in n.values)
                if cls.BAD_TEXT.search(text):
                    return "text %r" % text[:40]
        return None

    @classmethod
    def findings(cls, source, label="<src>"):
        tree = ast.parse(source)
        out = []
        funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]

        def owner(node):
            best = tree
            for f in funcs:
                if f.lineno <= node.lineno <= getattr(f, "end_lineno", f.lineno) and \
                        (best is tree or f.lineno >= best.lineno):
                    best = f
            return best

        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and cls._is_spawn(n):
                args = [n.args[0]] if n.args else [k.value for k in n.keywords if k.arg == "args"]
                exprs = []
                for a in args:
                    exprs.append(a)
                    for sub in ast.walk(a):
                        if isinstance(sub, ast.Name):
                            exprs.extend(cls._assigned(owner(n), sub.id))
                for e in exprs:
                    why = cls._bad(e)
                    if why:
                        out.append("%s:%d %s in an argument list" % (label, n.lineno, why))
                        break
        for f in funcs:
            if f.name == "build_argv":
                for r in ast.walk(f):
                    if isinstance(r, ast.Return) and r.value is not None:
                        exprs = [r.value] + [e for sub in ast.walk(r.value) if isinstance(sub, ast.Name)
                                             for e in cls._assigned(f, sub.id)]
                        for e in exprs:
                            why = cls._bad(e)
                            if why:
                                out.append("%s:%d %s in build_argv" % (label, r.lineno, why))
                                break
        return out

    def test_shipped_code_never_puts_a_credential_in_argv(self):
        files = list(self._files())
        self.assertTrue(any(p.endswith(os.path.join("firm", "mirror.py")) for p in files))
        self.assertTrue(any(p.endswith("session.py") for p in files))
        hits = []
        for p in files:
            with open(p, encoding="utf-8") as f:
                hits += self.findings(f.read(), os.path.relpath(p, REPO_ROOT))
        self.assertEqual(hits, [])

    def test_guard_catches_baits(self):
        baits = [
            'import subprocess\nsubprocess.run(["curl", "-H", "Authorization: Bearer " + tok])',
            'import subprocess\nsubprocess.run(["git", "clone", f"https://u:{pw}@h.example/r.git"])',
            'import subprocess\ndef f(t):\n    argv = ["tool"]\n    argv += ["--run", t]\n    argv.append(api_key)\n'
            '    subprocess.Popen(argv)',
            'import os\nos.system("curl --token abc https://h.example")',
            'import subprocess\nsubprocess.check_output(["x", self.secret_value])',
            'class A:\n    def build_argv(self, ctx):\n        argv = ["x"]\n        argv += ["--api-key", ctx.key]\n'
            '        return argv',
            # only the exact "names of variables" shape of the hide-from-output option is exempt
            'import subprocess\nsubprocess.run(["cli", "--secret=abc123"])',
            'import subprocess\nsubprocess.run(["cli", "--secret-env-vars=abc123"])',
            'import subprocess\nsubprocess.run(["cli", "--secret-env-vars=A_B --token=zzz"])',
        ]
        for b in baits:
            self.assertTrue(self.findings(b), b)

    def test_guard_lets_clean_calls_pass(self):
        clean = [
            'import subprocess\nsubprocess.run(["git", "-C", path, "status"], env=env)',
            'import subprocess\ndef f(a):\n    argv = ["git"]\n    argv += list(a)\n    subprocess.run(argv, env=e)',
            'class A:\n    def build_argv(self, ctx):\n        return ["claude", "--model", ctx.model]',
            'import subprocess\nsubprocess.run(["cli", "--secret-env-vars=COPILOT_GITHUB_TOKEN,GH_TOKEN"], env=e)',
        ]
        for c in clean:
            self.assertEqual(self.findings(c), [], c)


if __name__ == "__main__":
    unittest.main()
