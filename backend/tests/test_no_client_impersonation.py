"""Guard: the app never poses as the provider's CLI and never offers its own sign-in to the provider's consumer service.

The provider's terms allow third-party apps to drive the unmodified CLI; they do not allow an app to build its own
sign-in with the CLI's client id, to send the CLI's User-Agent, or to collect sign-in credentials itself. An earlier
plan-usage feature did all three (removed; see backend/planlimit.py and docs/security.md, "Provider sign-in").
This test keeps it from coming back, anywhere in the repository:

1. no CLI client id - every UUID in every text file is compared against the SHA-256 of the CLI's public OAuth client id
   (the id itself is deliberately not written here), and shipped code contains no ``client_id`` at all;
2. no CLI User-Agent - no ``<cli>/<version>`` agent string, and no User-Agent value in shipped code that names the
   provider or its CLI;
3. no own OAuth flow in shipped code - no authorize/token/usage endpoints, no PKCE challenge, no profile scope.

Links the CLI itself prints during the guided sign-in may appear in tests (stand-in CLI output), never built by code.

Run: cd backend && python3 -m unittest tests.test_no_client_impersonation"""
import hashlib
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SKIP_DIRS = {".git", "node_modules", "dist", "build", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
TEXT_EXT = {".py", ".ts", ".tsx", ".js", ".mjs", ".json", ".md", ".sh", ".yml", ".yaml", ".toml", ".txt", ".html",
            ".css", ".cfg", ".ini", ".example", ".bat", ".command", ""}
# SHA-256 of the CLI's public OAuth client id (lower-case UUID text). Comparing hashes keeps the id out of the repo.
CLI_CLIENT_ID_SHA256 = "473668f2b13c71009d028ff0ef74c2cf76e71cbdd33b76e69fcc42d7e59aca4b"
UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
# "<cli>/<digit>" agent strings, assembled so this file does not match itself
CLI_AGENT = re.compile("claude" + r"[-_ ]?(?:cli|code)/\s*[\d{$]", re.I)
UA_NAMES_PROVIDER = re.compile(r"user[-_]?agent[\"']?\s*[:=,]\s*f?[\"'][^\"'\n]*(?:claude|anthropic)", re.I)
UA_CONST_NAMES_PROVIDER = re.compile(r"\b_?UA\s*=\s*f?[\"'][^\"'\n]*(?:claude|anthropic)", re.I)
OWN_OAUTH = [re.compile(p, re.I) for p in (
    r"oauth/authorize", r"/oauth/token", r"oauth/usage", r"oauth/profile", r"code_challenge", r"code_verifier",
    r"user:profile", r"grant_type", r"\bclient_id\b", r"/cai/oauth")]
SHIPPED = ("backend", "agent-runner", os.path.join("frontend", "src"), "updater")


def _files():
    for base, dirs, names in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".wt")]
        for n in names:
            ext = os.path.splitext(n)[1].lower()
            if ext not in TEXT_EXT and n not in ("Dockerfile",):
                continue
            p = os.path.join(base, n)
            try:
                if os.path.getsize(p) > 3_000_000:
                    continue
                with open(p, "rb") as f:
                    raw = f.read()
            except OSError:
                continue
            if b"\x00" in raw:
                continue
            yield os.path.relpath(p, ROOT), raw.decode("utf-8", "replace")


def _shipped(rel):
    parts = rel.replace("\\", "/").split("/")
    if not any(rel.startswith(s + os.sep) for s in SHIPPED) and rel not in ("Dockerfile", "docker-entrypoint.sh"):
        return False
    name = parts[-1]
    return not ("tests" in parts or "fixtures" in parts or name.startswith("test_") or ".test." in name)


class NoClientImpersonation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = list(_files())

    def test_scan_sees_the_repository(self):
        rels = {r for r, _ in self.files}
        for must in (os.path.join("backend", "app.py"), os.path.join("agent-runner", "session.py"),
                     os.path.join("backend", "planlimit.py")):
            self.assertIn(must, rels)               # a scan that sees nothing would pass for the wrong reason

    def test_no_cli_client_id_anywhere(self):
        hits = [(rel, u) for rel, text in self.files for u in set(UUID.findall(text))
                if hashlib.sha256(u.lower().encode()).hexdigest() == CLI_CLIENT_ID_SHA256]
        self.assertEqual(hits, [], "the CLI's OAuth client id must not appear in the repository")

    def test_no_cli_user_agent_anywhere(self):
        me = os.path.relpath(os.path.abspath(__file__), ROOT)
        hits = []
        for rel, text in self.files:
            if rel == me:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if CLI_AGENT.search(line):
                    hits.append("%s:%d" % (rel, i))
                elif _shipped(rel) and (UA_NAMES_PROVIDER.search(line) or UA_CONST_NAMES_PROVIDER.search(line)):
                    hits.append("%s:%d" % (rel, i))
        self.assertEqual(hits, [], "no request may pose as the provider's CLI")

    def test_no_own_sign_in_flow_in_shipped_code(self):
        hits = []
        for rel, text in self.files:
            if not _shipped(rel):
                continue
            for i, line in enumerate(text.splitlines(), 1):
                for rx in OWN_OAUTH:
                    if rx.search(line):
                        hits.append("%s:%d %s" % (rel, i, rx.pattern))
        self.assertEqual(hits, [], "sign-in to the provider happens only inside the unmodified CLI")

    def test_the_guard_catches_what_it_should(self):
        fake_id = "%08x-%04x-%04x-%04x-%012x" % (1, 2, 0x4003, 0x8004, 5)
        self.assertNotEqual(hashlib.sha256(fake_id.encode()).hexdigest(), CLI_CLIENT_ID_SHA256)
        self.assertTrue(UUID.search("x = '%s'" % fake_id))
        self.assertTrue(CLI_AGENT.search('_UA = "' + "claude" + '-cli/2.1.0 (external, cli)"'))
        self.assertTrue(CLI_AGENT.search('ua = f"' + "claude" + '-cli/{VERSION}"'))
        self.assertTrue(UA_NAMES_PROVIDER.search('headers={"User-Agent": "' + "Claude" + 'Code"}'))
        self.assertTrue(UA_CONST_NAMES_PROVIDER.search('UA = "my-' + "anthropic" + '-client"'))
        self.assertFalse(UA_NAMES_PROVIDER.search('headers={"User-Agent": "AIWerkstatt"}'))
        for s in ("https://example.invalid/" + "oauth/authorize?x", '{"grant' + '_type": "refresh"}',
                  "code" + "_challenge=abc", "scope user" + ":profile", "client" + "_id=abc"):
            self.assertTrue(any(rx.search(s) for rx in OWN_OAUTH), s)
        self.assertTrue(_shipped(os.path.join("backend", "x.py")))
        self.assertFalse(_shipped(os.path.join("backend", "tests", "test_x.py")))
        self.assertFalse(_shipped(os.path.join("docs", "x.md")))


if __name__ == "__main__":
    unittest.main()
