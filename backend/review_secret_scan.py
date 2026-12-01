"""Secret scan of the NEW commits of a review job, run before the reviewer's "green" is accepted.

The release gate scans the whole history, but only at release time. A hand-off may carry a key long before that, and a
green review would wave it through. So ``review_jobs.record_finding`` asks this module for a green finding: the lines
ADDED between the project's base and the job's commit are checked against the BLOCK rules of ``scrub/scan.py`` (the one
and only pattern set, no second list here). Findings are reported masked, never with the matched text.

No workspace repository, an unreadable commit or a missing git binary means "nothing to scan here" (the runner may have
fetched the source from elsewhere): never a block, never a crash.
"""
import hashlib
import os
import re
import subprocess

from scrub import scan as scrub

WORKSPACES = os.environ.get("AIWERKSTATT_WORKSPACES", "/workspaces")
_PRE = re.compile(r"ghp_|github_pat_|sk-|xox[baprs]-|AKIA|-----BEGIN|eyJ|OAUTH_TOKEN|(?i:password|secret|api[_-]?key|token)")
BASE_REFS = ("origin/HEAD", "origin/main", "origin/master")
MAX_FINDINGS = 20


def _git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "core.quotepath=off"] + list(args), capture_output=True, text=True,
                          timeout=120)


def base_of(repo, commit):
    """Merge base with the remote default branch, else None (then every commit up to ``commit`` that no remote knows)."""
    for ref in BASE_REFS:
        r = _git(repo, "merge-base", commit, ref)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return None


def scan_new_commits(repo, commit, base=None):
    """-> list of {rule, file, line, masked, fingerprint}; empty = clean or nothing to scan."""
    rules = scrub.load_rules()
    text_rules = [(n, rx) for n, sev, rx in rules["rules"] if sev == "block"]
    file_rules = [rx for sev, rx in rules["risky"] if sev == "block"]
    base = base or base_of(repo, commit)
    rng = ["%s..%s" % (base, commit)] if base else [commit, "--not", "--remotes"]
    try:
        p = _git(repo, "log", "-p", "--no-color", "--no-ext-diff", "--no-textconv", "--unified=0", "--format=@@C@@%H", *rng)
    except (OSError, subprocess.SubprocessError):
        return []
    if p.returncode != 0:
        return []
    out, seen, path, new, line = [], set(), "", False, 0
    for z in p.stdout.splitlines():
        if z.startswith("@@C@@"):
            path, new = "", False
        elif z.startswith("--- "):
            new = z == "--- /dev/null"
        elif z.startswith("+++ "):
            path = z[6:] if z.startswith("+++ b/") else ""
            if new and path and any(rx.search(path) for rx in file_rules):
                _add(out, seen, "risky-file", "file:" + path, path, 0, "file created: " + path)
        elif z.startswith("@@ "):
            m = re.match(r"@@ -\S+ \+(\d+)", z)
            line = int(m.group(1)) if m else 0
        elif z.startswith("+") and path:
            body = z[1:4001]
            if _PRE.search(body):
                for name, rx in text_rules:
                    m = rx.search(body)
                    if m:
                        _add(out, seen, name, m.group(0), path, line, scrub._mask(m.group(0)))
            line += 1
        if len(out) >= MAX_FINDINGS:
            break
    return out


def _add(out, seen, rule, match, path, line, masked):
    fp = hashlib.sha256((rule + "\0" + match).encode("utf-8", "replace")).hexdigest()[:16]
    if fp not in seen:
        seen.add(fp)
        out.append({"rule": rule, "file": path[:200], "line": line, "masked": masked, "fingerprint": fp})


def check_job(job):
    """Findings for a job's new commits in its project workspace (see module doc)."""
    pid = str(job.get("project") or "")
    commit = str(job.get("commit") or "")
    repo = os.path.join(WORKSPACES, pid)
    if not re.match(r"^[a-z0-9][a-z0-9-]*$", pid) or not os.path.isdir(os.path.join(repo, ".git")) or os.path.islink(repo):
        return []
    return scan_new_commits(repo, commit)
