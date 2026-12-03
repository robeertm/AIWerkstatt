"""Git source of the release train (docs/release-train.md): one bare mirror per registered repo.

The forge holds the truth (the commits a tag must point to live there), so the train keeps a bare
mirror per repo below ``<workspaces>/.release-mirrors/<repo id>`` and works only with exact commit
hashes:

* ``fetch``      fetches the default branch and the tags; returns the branch tip;
* ``on_branch``  is a commit reachable from the fetched branch tip (the branch check of the gate);
* ``read_file``  a file at a commit (version file, changelog);
* ``commit_files`` the version commit: a new commit on top of a pinned base with changed files, built
  with git plumbing on a private index, so no working tree and no checked-out branch is touched;
* ``push``       pushes that commit to the default branch, fast-forward only (never forced): when the
  branch moved meanwhile the push is refused and the train pins the new tip instead;
* ``snapshot``   extracts the tree of a commit into a folder (leak scan, version check).

The forge token reaches git only through the environment of the one child process that needs it
(``GIT_CONFIG_COUNT`` / ``GIT_CONFIG_KEY_0`` / ``GIT_CONFIG_VALUE_0`` = an ``extraheader`` for the
forge host). It is never part of a command line, a remote address or ``.git/config``; error text is
washed before it is shown. Standard library only.
"""
import base64
import os
import re
import subprocess
import tarfile
import tempfile

SHA_RX = re.compile(r"^[0-9a-f]{40}$")
REPO_ID_RX = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
PATH_RX = re.compile(r"^(?!/)(?!.*(^|/)\.\.(/|$))[A-Za-z0-9._/+-]{1,200}$")
BRANCH_RX = re.compile(r"^(?!-)[A-Za-z0-9._/-]{1,100}$")
IDENT_RX = re.compile(r"^([^<>\n]{1,80}) <([^<>\s@]{1,80}@[^<>\s]{1,120})>$")
TIMEOUT_S = 300


class MirrorError(Exception):
    pass


def extract_tar(t, dest):
    """Extract an open tarfile safely: no absolute paths, no ``..``, no links leaving ``dest``, no devices.
    Uses the ``data`` filter where the interpreter has it, else the same rules by hand."""
    if hasattr(tarfile, "data_filter"):
        t.extractall(dest, filter="data")
        return
    root = os.path.realpath(dest)

    def inside(path):
        p = os.path.realpath(path)
        return p == root or p.startswith(root + os.sep)

    for m in t.getmembers():
        name = m.name
        if name.startswith("/") or ".." in name.replace("\\", "/").split("/") or not inside(os.path.join(dest, name)):
            raise MirrorError("unsafe path in archive: %s" % name[:120])
        if m.isdev() or m.isfifo():
            raise MirrorError("device or pipe in archive: %s" % name[:120])
        if m.issym() and not inside(os.path.join(dest, os.path.dirname(name), m.linkname)):
            raise MirrorError("link leaves the folder: %s" % name[:120])
        if m.islnk() and not inside(os.path.join(dest, m.linkname)):
            raise MirrorError("link leaves the folder: %s" % name[:120])
        m.mode = (m.mode or 0o644) & 0o755
        t.extract(m, dest, set_attrs=False)


def auth_env(url, token):
    """Credentials for ONE git child process, through its environment (never argv)."""
    if not token or not url.startswith("https://"):
        return {}
    host = "/".join(url.split("/", 3)[:3]) + "/"
    b64 = base64.b64encode(("x-access-token:" + token).encode()).decode()
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.%s.extraheader" % host,
            "GIT_CONFIG_VALUE_0": "AUTHORIZATION: basic " + b64}


class GitMirror:
    """``root``: folder of the mirrors. ``url_fn(repo)``: the clone address of a repo (no credentials in it).
    ``token_fn()``: the forge token or None."""

    def __init__(self, root, url_fn, token_fn=None, git="git"):
        self.root = root
        self.url_fn = url_fn
        self.token_fn = token_fn
        self.git_bin = git

    # ---- plumbing
    def path(self, repo):
        rid = repo["id"] if isinstance(repo, dict) else repo
        if not REPO_ID_RX.match(str(rid)):
            raise MirrorError("bad repo id")
        return os.path.join(self.root, str(rid))

    def _git(self, repo, args, input_text=None, env_extra=None, auth=False, check=True):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "HOME": env.get("HOME", "/tmp"),
                    "GIT_CONFIG_NOSYSTEM": "1"})
        tok = None
        if auth:
            tok = self.token_fn() if self.token_fn else None
            env.update(auth_env(self.url_fn(repo), tok))
        if env_extra:
            env.update(env_extra)
        p = subprocess.run([self.git_bin, "-c", "safe.directory=*", "-C", self.path(repo)] + list(args),
                           input=input_text, env=env, capture_output=True, text=True, timeout=TIMEOUT_S)
        if check and p.returncode != 0:
            raise MirrorError(self._wash((p.stderr or p.stdout or "git failed").strip(), tok, env)[:400])
        return p

    @staticmethod
    def _wash(text, tok, env):
        if tok:
            text = text.replace(tok, "***")
        v = env.get("GIT_CONFIG_VALUE_0")
        if v:
            text = text.replace(v, "***")
        return text

    def ensure(self, repo):
        p = self.path(repo)
        if not os.path.isdir(os.path.join(p, "objects")):
            os.makedirs(p, exist_ok=True)
            subprocess.run([self.git_bin, "init", "-q", "--bare", p], capture_output=True, text=True, check=True,
                           timeout=60)
        return p

    # ---- interface
    def fetch(self, repo):
        """Fetch the default branch and every tag. Returns the branch tip."""
        branch = repo["default_branch"]
        if not BRANCH_RX.match(branch):
            raise MirrorError("bad branch name")
        self.ensure(repo)
        self._git(repo, ["fetch", "-q", "--prune", "--force", "--tags", self.url_fn(repo),
                         "+refs/heads/%s:refs/remotes/origin/%s" % (branch, branch)], auth=True)
        return self.tip(repo)

    def tip(self, repo):
        out = self._git(repo, ["rev-parse", "--verify", "-q", "refs/remotes/origin/%s^{commit}"
                               % repo["default_branch"]], check=False)
        sha = out.stdout.strip()
        if not SHA_RX.match(sha):
            raise MirrorError("branch %s not found on the remote" % repo["default_branch"])
        return sha

    def has_commit(self, repo, sha):
        return bool(SHA_RX.match(str(sha))) and \
            self._git(repo, ["cat-file", "-e", "%s^{commit}" % sha], check=False).returncode == 0

    def on_branch(self, repo, sha):
        """True when ``sha`` is the fetched branch tip or one of its ancestors."""
        if not self.has_commit(repo, sha):
            return False
        return self._git(repo, ["merge-base", "--is-ancestor", sha, self.tip(repo)], check=False).returncode == 0

    def ahead_of(self, repo, ref):
        """Commits on the fetched branch that ``ref`` (a tag name) does not contain; None when unknown."""
        if not re.match(r"^(?!-)[A-Za-z0-9._/+-]{1,100}$", str(ref)):
            return None
        p = self._git(repo, ["rev-list", "--count", "refs/tags/%s..refs/remotes/origin/%s"
                             % (ref, repo["default_branch"])], check=False)
        out = p.stdout.strip()
        return int(out) if p.returncode == 0 and out.isdigit() else None

    def read_file(self, repo, sha, path):
        if not SHA_RX.match(str(sha)) or not PATH_RX.match(str(path)):
            raise MirrorError("bad commit or path")
        p = self._git(repo, ["show", "%s:%s" % (sha, path)], check=False)
        return p.stdout if p.returncode == 0 else None

    def tags(self, repo):
        return [t for t in self._git(repo, ["tag", "-l"]).stdout.split() if t]

    def commit_files(self, repo, base, files, message, identity):
        """A new commit on top of ``base`` that changes ``files`` ({path: text}). Returns its hash."""
        if not SHA_RX.match(str(base)):
            raise MirrorError("bad base commit")
        m = IDENT_RX.match(str(identity or ""))
        if not m:
            raise MirrorError("commit identity must look like 'Name <address>'")
        fd, index = tempfile.mkstemp(prefix="train-index-")
        os.close(fd)
        os.remove(index)                                   # git creates it
        env = {"GIT_INDEX_FILE": index, "GIT_AUTHOR_NAME": m.group(1), "GIT_AUTHOR_EMAIL": m.group(2),
               "GIT_COMMITTER_NAME": m.group(1), "GIT_COMMITTER_EMAIL": m.group(2)}
        try:
            self._git(repo, ["read-tree", base], env_extra=env)
            for path, text in sorted(files.items()):
                if not PATH_RX.match(path):
                    raise MirrorError("bad path %r" % path[:80])
                mode = "100644"
                ls = self._git(repo, ["ls-tree", base, "--", path], env_extra=env).stdout.split()
                if ls and ls[0] in ("100644", "100755"):
                    mode = ls[0]
                blob = self._git(repo, ["hash-object", "-w", "--stdin"], input_text=text, env_extra=env).stdout.strip()
                self._git(repo, ["update-index", "--add", "--cacheinfo", "%s,%s,%s" % (mode, blob, path)],
                          env_extra=env)
            tree = self._git(repo, ["write-tree"], env_extra=env).stdout.strip()
            sha = self._git(repo, ["commit-tree", tree, "-p", base, "-F", "-"], input_text=message,
                            env_extra=env).stdout.strip()
        finally:
            try:
                os.remove(index)
            except OSError:
                pass
        if not SHA_RX.match(sha):
            raise MirrorError("commit-tree returned no hash")
        return sha

    def push(self, repo, sha, branch):
        """Fast-forward ``branch`` on the remote to ``sha``. -> (True, '') or (False, reason). Never forced."""
        if not SHA_RX.match(str(sha)) or not BRANCH_RX.match(str(branch)):
            raise MirrorError("bad commit or branch")
        p = self._git(repo, ["push", "-q", "--porcelain", self.url_fn(repo), "%s:refs/heads/%s" % (sha, branch)],
                      auth=True, check=False)
        if p.returncode != 0:
            text = (p.stderr or p.stdout or "").strip()
            tok = self.token_fn() if self.token_fn else None
            return False, self._wash(text, tok, {})[:400] or "push refused"
        self._git(repo, ["update-ref", "refs/remotes/origin/%s" % branch, sha])
        return True, ""

    def snapshot(self, repo, sha, dest):
        """Extract the tree of ``sha`` into ``dest`` (created)."""
        if not SHA_RX.match(str(sha)):
            raise MirrorError("bad commit")
        os.makedirs(dest, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="train-archive-", suffix=".tar")
        os.close(fd)
        try:
            with open(tmp, "wb") as f:
                p = subprocess.run([self.git_bin, "-c", "safe.directory=*", "-C", self.path(repo), "archive",
                                    "--format=tar", sha], stdout=f, stderr=subprocess.PIPE, timeout=TIMEOUT_S)
            if p.returncode != 0:
                raise MirrorError((p.stderr or b"git archive failed").decode("utf-8", "replace")[:300])
            with tarfile.open(tmp) as t:
                extract_tar(t, dest)
        finally:
            os.remove(tmp)
        return dest
