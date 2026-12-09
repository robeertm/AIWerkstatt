"""Runs machine operations over SSH, after the rights check, with an audit line for every call (docs/remote-machines.md).

The private key never touches a disk or a command line: it is decrypted from the secrets table and written for the length
of ONE call into a private file in memory (``/dev/shm``, folder 0700, file 0600, removed right after the call; ``ssh``
closes inherited descriptors, so an anonymous memory file cannot be handed over). The pinned host keys travel the same
way. Every call has hard limits (connect 8 s, keep-alive 2 x 5 s, a wall-clock limit per operation), so a machine that
is off or gone makes a call fail fast with a plain sentence instead of hanging a run.

The gate on the machine checks every request again (``gate.sh``); the checks here are the first wall (grant of the
project, folders of the grant) and give the agent a clear answer without a round trip.
"""
import base64
import contextlib
import os
import shlex
import shutil
import subprocess
import tempfile
import threading
import time

import machines as M

SSH = os.environ.get("AIWERKSTATT_SSH", "ssh")
CONNECT_TIMEOUT = int(os.environ.get("AIWERKSTATT_MACHINE_CONNECT_TIMEOUT", "8") or 8)
FILE_TIMEOUT = 60
EXEC_TIMEOUT_MAX = 600
EXEC_TIMEOUT_DEFAULT = 120
READ_MAX = 10 * 1024 * 1024
WRITE_MAX = 10 * 1024 * 1024
OUT_MAX = 1024 * 1024
COMMAND_MAX = 16 * 1024
_SLOTS = threading.BoundedSemaphore(int(os.environ.get("AIWERKSTATT_MACHINE_PARALLEL", "4") or 4))

# Same lists as the gate (tests/test_machines.py compares them with gate.sh)
GIT_READ = ("status", "log", "diff", "show", "blame", "ls-files", "rev-parse", "describe", "shortlog")
GIT_LIST = ("branch", "tag", "remote")
GIT_LIST_OPTIONS = ("-a", "-r", "-v", "-vv", "-l", "--list", "--all", "--remotes", "--verbose")
GIT_FOLDERS = ("add", "commit", "checkout", "switch", "restore", "reset", "stash", "merge", "cherry-pick", "revert",
               "fetch", "pull", "push", "clone", "init", "mv", "rm")
# On 'read' and 'folders' every git option must be on the list of its subcommand, spelled out in full (git accepts
# unique abbreviations of long options, so a deny list can be walked around: --upl= is --upload-pack=). Token forms:
#   --x   exactly this word        --x=  also --x=<value> (short -x=: the value glued on, -x<value>)
#   --x+  takes the next word as its value (only where git requires a value), or --x=<value> / -x<value>
# Nothing on the list takes a file name, starts a program or names another repository or config.
LOGLIKE = ("--stat --stat= --shortstat --numstat --name-only --name-status --summary -p --patch -u -s --no-patch "
           "--format= --pretty= --pretty --oneline --abbrev-commit --no-abbrev-commit --decorate --decorate= "
           "--no-decorate --date= --relative-date -w --ignore-all-space --color --color= --no-color --no-ext-diff "
           "--no-textconv --diff-filter= -M --find-renames --find-renames= -U= --unified= --word-diff --word-diff= "
           "--raw --first-parent")
GIT_ALLOW = {
    "status": "-s --short -b --branch --porcelain --porcelain= --long -u -u= --untracked-files --untracked-files= "
              "--ignored --ignored= -z --show-stash -v --verbose --ahead-behind --no-ahead-behind --renames --no-renames",
    "log": LOGLIKE + " --graph --all --branches --tags --remotes -n+ --max-count= --skip= --since= --until= --after= "
           "--before= --author= --committer= --grep= -i --regexp-ignore-case --reverse --merges --no-merges --follow "
           "-S+ -G+ --pickaxe-all --left-right --cherry-pick --boundary --topo-order --date-order --full-history "
           "--simplify-by-decoration --source",
    "show": LOGLIKE,
    "diff": "--stat --stat= --shortstat --numstat --name-only --name-status --summary --cached --staged -w "
            "--ignore-all-space -b --ignore-space-change --ignore-blank-lines --color --color= --no-color -U= --unified= "
            "--word-diff --word-diff= -p --patch -u -R --check --no-ext-diff --no-textconv --minimal --patience "
            "--histogram --diff-filter= -M --find-renames --find-renames= -z --raw --exit-code --quiet --merge-base "
            "--ignore-submodules --ignore-submodules= --relative --relative= --dirstat --dirstat=",
    "blame": "-L+ -w -e --show-email -s -l -t --porcelain --line-porcelain -M -M= -p --date= --root --show-name -n "
             "--show-number -f --show-stats --incremental",
    "ls-files": "-c --cached -d --deleted -m --modified -o --others -i --ignored --exclude-standard -s --stage -u "
                "--unmerged -k --killed -z -t -v --full-name --directory --no-empty-directory --error-unmatch --eol "
                "--deduplicate --format=",
    "rev-parse": "--show-toplevel --show-prefix --show-cdup --absolute-git-dir --git-common-dir "
                 "--is-inside-work-tree --is-inside-git-dir --is-bare-repository --is-shallow-repository --abbrev-ref "
                 "--abbrev-ref= --short --short= --verify -q --quiet --symbolic --symbolic-full-name --all --branches "
                 "--tags --remotes --show-object-format --sq --not",
    "describe": "--tags --all --always --dirty --dirty= --broken --long --abbrev= --exact-match --contains "
                "--first-parent --match= --exclude= --candidates=",
    "shortlog": "-s --summary -n --numbered -e --email -c --committer --all --since= --until= --after= --before= "
                "--author= --no-merges --merges --format= -w= --group=",
    "branch": "-a -r -v -vv -l --list --all --remotes --verbose --show-current -d -D --delete -m -M --move -f --force "
              "--merged --no-merged --contains --no-contains --set-upstream-to= -u+ --unset-upstream --track --no-track "
              "--format= --sort= -q --quiet --color --color= --no-color --column --no-column",
    "tag": "-l --list -n -n= --sort= --contains --no-contains --merged --no-merged --points-at --format= -a --annotate "
           "-m+ --message+ -d --delete -f --force --column --no-column -i --ignore-case --color --color=",
    "remote": "-v --verbose -f --tags --no-tags -t+ -m+ --push --add --delete",
    "add": "-A --all -u --update -f --force -N --intent-to-add -n --dry-run -v --verbose --ignore-errors --no-all "
           "--ignore-removal",
    "commit": "-m+ --message+ -a --all --amend --no-edit --allow-empty --allow-empty-message -q --quiet -v --verbose "
              "-s --signoff --no-signoff --no-verify -n --author+ --date+ --fixup= --squash= --only -o --include -i "
              "--cleanup= --no-gpg-sign --dry-run --short --porcelain --reset-author --no-status --status",
    "checkout": "-b+ -B+ --orphan+ -f --force --detach -q --quiet --track --no-track -t --ours --theirs -m --merge "
                "--no-overlay --progress --no-progress",
    "switch": "-c+ -C+ --create+ --force-create+ --orphan+ --detach -d -f --force --discard-changes -q --quiet --track "
              "-t --no-track -m --merge --guess --no-guess --progress --no-progress",
    "restore": "-s+ --source+ -S --staged -W --worktree --ours --theirs -m --merge -q --quiet --no-overlay --overlay "
               "--progress --no-progress",
    "reset": "--hard --soft --mixed --keep --merge -q --quiet --no-refresh",
    "stash": "-m+ --message+ -u --include-untracked -a --all -k --keep-index --no-keep-index -q --quiet --index "
             "--staged -S",
    "merge": "--no-ff --ff --ff-only --squash --no-squash --abort --continue --quit -m+ --no-edit --no-commit --commit "
             "-q --quiet -v --stat --no-stat --allow-unrelated-histories --autostash --no-verify",
    "cherry-pick": "--continue --abort --skip --quit -n --no-commit --no-edit -m+ --mainline+ --ff --allow-empty "
                   "--keep-redundant-commits -x",
    "revert": "--continue --abort --skip --quit -n --no-commit --no-edit -m+ --mainline+",
    "fetch": "--all --prune -p --prune-tags --tags -t --no-tags -q --quiet -v --verbose --depth+ --deepen= --unshallow "
             "--dry-run -f --force --multiple --progress --no-progress --shallow-since=",
    "pull": "--rebase --no-rebase --ff --ff-only --no-ff --no-edit --autostash --no-autostash --prune --tags --no-tags "
            "-q --quiet -v --verbose --depth+ --unshallow --squash --no-commit --commit --progress --no-progress "
            "--allow-unrelated-histories",
    "push": "-u --set-upstream --tags --follow-tags --force-with-lease --force-with-lease= --delete -d --dry-run -n -q "
            "--quiet -v --verbose --no-verify --atomic --porcelain --all --prune",
    "clone": "--depth+ -b+ --branch+ --single-branch --no-single-branch --no-tags -q --quiet -v --verbose --no-checkout "
             "-n --filter= --progress --no-progress --shallow-since= --sparse",
    "init": "-q --quiet -b+ --initial-branch+ --object-format=",
    "mv": "-f --force -k -n --dry-run -v --verbose",
    "rm": "-r -f --force --cached -n --dry-run -q --quiet --ignore-unmatch",
}
GIT_TRANSPORTS = "https http ssh git"
OPS = ("info", "ls", "read", "write", "mkdir", "rm", "mv", "git", "exec")
OP_LEVEL = {"info": "read", "ls": "read", "read": "read", "write": "folders", "mkdir": "folders", "rm": "folders",
            "mv": "folders", "exec": "full"}


class Result:
    def __init__(self, code, out=b"", err=""):
        self.code, self.out, self.err = code, out, err

    @property
    def refused(self):
        return self.code == 77 or "aiw-gate: refused:" in self.err

    def message(self):
        lines = [x for x in self.err.splitlines() if x.strip()]
        return (lines[-1] if lines else "exit code %d" % self.code)[:500]


def b64(s):
    if isinstance(s, str):
        s = s.encode("utf-8")
    return base64.b64encode(s).decode("ascii") if s else "="


def request_line(op, *args):
    return " ".join(["aiw1", op] + [b64(a) for a in args])


@contextlib.contextmanager
def _call_files(pem, hosts):
    """(key path, known_hosts path) in a private folder in memory, removed when the call ends."""
    base = "/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
    d = tempfile.mkdtemp(prefix="aiw-ssh-", dir=base)
    try:
        os.chmod(d, 0o700)
        paths = []
        for name, data in (("key", pem if pem.endswith("\n") else pem + "\n"), ("hosts", hosts)):
            p = os.path.join(d, name)
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as f:
                f.write(data)
            paths.append(p)
        yield paths[0], paths[1]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def ssh_argv(m, key_path, hosts_path, line):
    return [SSH, "-F", "/dev/null", "-T",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
            "-o", "PasswordAuthentication=no", "-o", "KbdInteractiveAuthentication=no",
            "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=%s" % hosts_path,
            "-o", "GlobalKnownHostsFile=/dev/null", "-o", "HostKeyAlias=aiw-%s" % m["id"],
            "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=%d" % CONNECT_TIMEOUT,
            "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2", "-o", "LogLevel=ERROR",
            "-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "ForwardAgent=no", "-o", "ForwardX11=no",
            "-o", "ClearAllForwardings=yes", "-o", "RequestTTY=no",
            "-i", key_path, "-p", str(int(m.get("port") or 22)), "-l", m["user"],
            "--", m["address"], line]


def unreachable_reason(err, code):
    e = (err or "").lower()
    if "host key verification failed" in e or "remote host identification has changed" in e:
        return "hostkey", "its SSH host key changed (refused for safety; pair the machine again if it was reinstalled)"
    if "permission denied" in e:
        return "auth", "it refused the key (access was removed on the machine, or the setup file did not finish)"
    for word, why in (("timed out", "connection timed out after %d s" % CONNECT_TIMEOUT),
                      ("no route", "no route to the machine"), ("connection refused", "the SSH port is closed"),
                      ("could not resolve", "the name could not be resolved"),
                      ("network is unreachable", "the network is unreachable"),
                      ("connection reset", "the connection was reset"), ("closed by remote", "the connection was closed")):
        if word in e:
            return "unreachable", why
    return "unreachable", (err.strip().splitlines() or ["ssh failed (exit %d)" % code])[-1][:200]


def ssh_call(m, line, stdin=b"", timeout=FILE_TIMEOUT, key=None, out_max=OUT_MAX):
    """Run one gate request. Returns Result, raises machines.Unreachable when SSH itself fails or the limit hits."""
    if not m.get("address") or not m.get("user") or not m.get("host_keys"):
        raise M.Unreachable("Machine '%s' is not paired yet." % m.get("name"))
    pem = key if key is not None else M.private_key(m["id"])
    if not pem:
        raise M.Unreachable("Machine '%s' has no key any more (access was removed)." % m.get("name"))
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tempfile.gettempdir(), "LC_ALL": "C"}
    if not _SLOTS.acquire(timeout=30):
        raise M.Unreachable("Too many machine operations at the same time; try again in a moment.")
    try:
        with _call_files(pem, M.known_hosts(m)) as (key_path, hosts_path):
            pem = None
            p = subprocess.Popen(ssh_argv(m, key_path, hosts_path, line), stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, start_new_session=True)
            try:
                out, err = p.communicate(stdin or b"", timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate()
                raise M.Unreachable("Machine '%s' did not finish within %d s (stopped). Nothing more was done."
                                    % (m.get("name"), timeout))
    finally:
        _SLOTS.release()
    err_s = err.decode("utf-8", "replace")
    if p.returncode == 255 and "aiw-gate:" not in err_s:
        kind, why = unreachable_reason(err_s, p.returncode)
        e = M.Unreachable("Machine '%s' is not reachable: %s. Nothing was changed." % (m.get("name"), why))
        e.kind = kind
        raise e
    return Result(p.returncode, out[:out_max + 1], err_s[-4000:])


def hello(m, key=None):
    r = ssh_call(m, request_line("hello"), timeout=CONNECT_TIMEOUT + 12, key=key)
    if r.code != 0:
        raise M.Unreachable("Machine '%s' answered, but its gate refused: %s" % (m.get("name"), r.message()))
    info = {"roots": []}
    for ln in r.out.decode("utf-8", "replace").splitlines():
        k, _, v = ln.partition("=")
        if k == "root":
            info["roots"].append(v)
        elif k:
            info[k] = v
    return info


def probe(m):
    """True when the gate of this machine answers (used to pick an address after pairing)."""
    try:
        info = hello(m)
        return info.get("gate") == "1"
    except M.Error:
        return False


def unpair(m):
    r = ssh_call(m, request_line("unpair"), timeout=CONNECT_TIMEOUT + 12, key=m.get("private_key"))
    return r.code == 0 and b"unpaired" in r.out


def check(mid, by):
    """Reachability check from the page; updates the state and writes an audit line."""
    m = M.must(mid)
    if m["state"] == "revoked":
        raise M.Conflict("Access to this machine was removed.")
    t = time.time()
    try:
        info = hello(m)
        M.mark(mid, True)
        M.audit(mid, "user:%s" % by, "check", m["name"], "ok", {"level": info.get("level")}, ms=_ms(t))
        return {"ok": True, "info": info}
    except M.Unreachable as e:
        if m.get("info", {}).get("addresses"):
            a = M.find_address(mid, probe)
            if a:
                M.audit(mid, "user:%s" % by, "check", m["name"], "ok", {"address": a}, ms=_ms(t))
                return {"ok": True, "address": a}
        M.mark(mid, False, str(e))
        M.audit(mid, "user:%s" % by, "check", m["name"], "unreachable", str(e), ms=_ms(t))
        return {"ok": False, "error": str(e)}


def _ms(t):
    return int((time.time() - t) * 1000)


# ---------------------------------------------------------------- the agent's operations

def resolve(grant, path):
    """Absolute, normalised path of a request: relative paths start at the task's folder (or the first folder)."""
    m = grant["machine"]
    p = str(path or "").strip()
    base = grant.get("base") or (grant["folders"][0] if grant["folders"] else "~")
    if not p or p == ".":
        p = base
    elif not (p.startswith("/") or p.startswith("~") or (m["system"] == "windows" and len(p) > 1 and p[1] == ":")):
        p = base.rstrip("/") + "/" + p
    return M.norm_path(p, m["system"])


def git_level(args):
    if not args or not isinstance(args[0], str) or args[0].startswith("-"):
        raise M.Invalid("git needs a subcommand first (for example: status).")
    sub = args[0]
    if sub in GIT_READ:
        return "read"
    if sub in GIT_LIST:
        return "read" if all(a in GIT_LIST_OPTIONS for a in args[1:]) else "folders"
    if sub in GIT_FOLDERS:
        return "folders"
    return "full"


def git_option(sub, a):
    """'ok', 'next' (the following word is the option's value) or '' (not allowed) for one option word."""
    for t in GIT_ALLOW.get(sub, "").split():
        kind = t[-1] if t[-1] in "+=" else ""
        b = t[:-1] if kind else t
        if not kind:
            if a == t:
                return "ok"
            continue
        if kind == "+" and a == b:
            return "next"
        if b.startswith("--"):
            if a.startswith(b + "="):
                return "ok"
        elif a.startswith(b) and len(a) > len(b):
            return "ok"
    return ""


def git_word_problem(a, system="linux"):
    """Why a plain (non-option) git word is refused on 'read'/'folders', or ''."""
    if "::" in a:
        return "git remote helpers are not allowed on this level"
    parts = a.replace("\\", "/").split("/") if system == "windows" else a.split("/")
    if a.startswith("/") or a.startswith("~") or ".." in parts or (
            system == "windows" and (a.startswith("\\") or (len(a) > 1 and a[1] == ":" and a[0].isalpha()))):
        return "git paths must be relative and stay inside the folder (%s)" % a
    return ""


def git_quote_problem(a, system):
    """Windows PowerShell 5.1 joins native arguments without escaping quotes (same rule as Test-GitQuote in gate.ps1)."""
    if system == "windows" and (a == "" or '"' in a or a.endswith("\\")):
        return "git words must not be empty, contain a double quote or end with a backslash on this level"
    return ""


def git_refusal(args, system="linux"):
    """Why the gate would refuse these git arguments on 'read'/'folders', or ''. Same walk as git_safe in gate.sh."""
    sub = args[0]
    skip = ends = False
    words = []
    for a in args[1:]:
        why = git_quote_problem(a, system)
        if why:
            return why
        if skip:
            skip = False
            continue
        if ends or a == "-" or not a.startswith("-"):
            why = git_word_problem(a, system)
            if why:
                return why
            words.append(a)
            continue
        if a == "--":
            ends = True
            continue
        how = git_option(sub, a)
        if not how:
            names = []
            for t in GIT_ALLOW.get(sub, "").split():
                if t.rstrip("+=") not in names:
                    names.append(t.rstrip("+="))
            return "git option %s is not allowed on this level (spell options out in full, one per word; git %s " \
                   "allows: %s)" % (a, sub, " ".join(names) or "none")
        skip = how == "next"
    if sub in ("clone", "init"):
        if len(words) < (2 if sub == "clone" else 0):
            return "git %s needs a folder name (relative, inside the task's folder)" % sub
        if words and ".git" in [x.lower() for x in words[-1].replace("\\", "/").split("/")]:
            return "nothing named .git may be written"
    return ""


def _inside(grant, path):
    m = grant["machine"]
    if grant["level"] == "full":
        return True
    return any(M.under(path, f, m["system"]) for f in grant["folders"])


def _folder_of(grant, path):
    """The shared folder that holds this path (the longest); the gate refuses a repository that reaches beyond it."""
    m = grant["machine"]
    hits = [f for f in grant["folders"] if M.under(path, f, m["system"])]
    return max(hits, key=len) if hits else ""


def authorize(grant, op, req):
    """The first wall. Returns (gate op, gate args, needed level, target text for the audit). Raises Refused/Invalid."""
    if op not in OPS:
        raise M.Invalid("Unknown operation %r. Use one of: %s." % (op, ", ".join(OPS)))
    level = grant["level"]
    if op == "git":
        args = req.get("args")
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args) or len(args) > 200:
            raise M.Invalid("git arguments must be a list of words.")
        need = git_level(args)
        if M.rank(level) < M.rank(need):
            raise M.Refused("git %s needs access level '%s'; this task has '%s' on %s."
                            % (args[0], need, level, grant["machine"]["name"]))
        if level != "full":
            why = git_refusal(args, grant["machine"].get("system") or "linux")
            if why:
                raise M.Refused(why + ".")
        cwd = resolve(grant, req.get("cwd") or "")
        if not _inside(grant, cwd):
            raise M.Refused("Folder %s is outside what this task may use." % cwd)
        limit = "" if level == "full" else _folder_of(grant, cwd)
        return "git", [cwd, limit] + args, need, "%s: git %s" % (cwd, " ".join(args))[:300]
    need = OP_LEVEL[op]
    if M.rank(level) < M.rank(need):
        what = {"folders": "write", "full": "run commands"}.get(need, need)
        raise M.Refused("This task may not %s on %s: it has access level '%s'%s." % (
            what, grant["machine"]["name"], level,
            " (commands need full access)" if need == "full" else ""))
    if op == "info":
        return "hello", [], need, ""
    if op == "exec":
        cmd = req.get("command")
        if not isinstance(cmd, str) or not cmd.strip():
            raise M.Invalid("No command given.")
        if len(cmd) > COMMAND_MAX:
            raise M.Invalid("The command is longer than %d characters." % COMMAND_MAX)
        cwd = resolve(grant, req.get("cwd") or "")
        t = _exec_timeout(req.get("timeout"))
        return "exec", [cwd, cmd, str(t)], need, "%s: %s" % (cwd, cmd)[:300]
    if op == "mv":
        a, b = resolve(grant, req.get("path")), resolve(grant, req.get("to"))
        for x in (a, b):
            if not _inside(grant, x):
                raise M.Refused("Path %s is outside what this task may use." % x)
        return "mv", [a, b], need, "%s -> %s" % (a, b)
    p = resolve(grant, req.get("path"))
    if not _inside(grant, p):
        raise M.Refused("Path %s is outside what this task may use." % p)
    if op in ("write", "mkdir", "rm", "mv") and ".git" in [x.lower() for x in p.split("/")] and level != "full":
        raise M.Refused("Nothing named .git may be written.")
    if op == "read":
        return "read", [p, str(READ_MAX + 1)], need, p
    return op, [p], need, p


def _exec_timeout(v):
    try:
        t = int(v) if v not in (None, "") else EXEC_TIMEOUT_DEFAULT
    except (TypeError, ValueError):
        raise M.Invalid("The time limit must be a number of seconds.")
    return max(1, min(t, EXEC_TIMEOUT_MAX))


def perform(grant, actor, req):
    """Check, run and log one operation of an agent. Returns a dict for the agent's command:
    {ok, code, out (base64), err, truncated}. Raises Refused/Invalid/Unreachable (all logged)."""
    m = grant["machine"]
    op = str((req or {}).get("op") or "")
    t = time.time()
    try:
        gop, args, need, target = authorize(grant, op, req or {})
    except M.Error as e:
        M.audit(m["id"], actor, op or "-", str((req or {}).get("path") or "")[:200], "refused", str(e), ms=_ms(t))
        raise
    data = b""
    if op == "write":
        raw = req.get("data") or ""
        try:
            data = base64.b64decode(raw, validate=True) if raw else b""
        except Exception:   # noqa: BLE001
            M.audit(m["id"], actor, op, target, "refused", "data is not base64", ms=_ms(t))
            raise M.Invalid("The file content must be base64.")
        if len(data) > WRITE_MAX:
            M.audit(m["id"], actor, op, target, "refused", "too large", ms=_ms(t))
            raise M.Invalid("Files up to %d MB." % (WRITE_MAX // (1024 * 1024)))
    timeout = FILE_TIMEOUT
    if gop == "exec":
        timeout = int(args[2]) + 15
    elif gop == "git":
        timeout = 300
    out_max = READ_MAX if gop == "read" else OUT_MAX
    try:
        r = ssh_call(m, request_line(gop, *args), stdin=data, timeout=timeout, out_max=out_max)
    except M.Unreachable as e:
        M.mark(m["id"], False, str(e))
        M.audit(m["id"], actor, op, target, "unreachable", str(e), ms=_ms(t))
        raise
    M.mark(m["id"], True)
    truncated = len(r.out) > out_max
    out = r.out[:out_max]
    if r.refused:
        M.audit(m["id"], actor, op, target, "refused", r.message(), ms=_ms(t))
        raise M.Refused("The machine refused: %s" % r.message().replace("aiw-gate: refused: ", ""))
    result = "ok" if r.code == 0 else "error"
    M.audit(m["id"], actor, op, target, result, "" if r.code == 0 else "exit %d: %s" % (r.code, r.message()),
            ms=_ms(t))
    resp = {"ok": r.code == 0, "code": r.code, "out": base64.b64encode(out).decode("ascii"), "err": r.err[-4000:],
            "truncated": truncated}
    if gop == "hello":
        resp["machine"] = {"name": m["name"], "level": grant["level"], "folders": grant["folders"],
                           "folder": grant.get("base") or "", "system": m["system"]}
    return resp


def describe(grant, folder=""):
    """The block an agent reads in its first message when its task names a machine."""
    m = grant["machine"]
    lv = {"read": "read only (list and read files, read git)",
          "folders": "work in folders (read, write, delete and move files, git) - no commands",
          "full": "full access (files, git and any command, as user %s)" % m.get("user")}[grant["level"]]
    folders = ", ".join(grant["folders"]) or "(any)"
    base = folder or (grant["folders"][0] if grant["folders"] else "~")
    return ("## Target machine\n\n"
            "This task works on the machine **%s** (%s, %s). Access: %s. Folders: %s. Your folder there: `%s`.\n"
            "Use the command `aiw-machine` for everything on that machine (it is not this container):\n\n"
            "    aiw-machine info | ls [path] | cat <path> | get <path> <local> | put <local> <path>\n"
            "    aiw-machine mkdir <path> | rm <path> | mv <from> <to> | git [--dir <path>] <args...>\n"
            "    aiw-machine run [--dir <path>] [--timeout S] -- <command>     (full access only)\n\n"
            "Relative paths start at your folder. Exit code 3 = refused (outside your rights: do not try to get "
            "around it, report it), 4 = the machine is not reachable (report it, do not retry in a loop).\n%s\n"
            % (m["name"], m["kind"], m["system"], lv, folders, base,
               "" if grant["level"] == "full" else
               "git takes common options only, spelled out in full and one per word (`-a -m msg`, not `-am msg`); "
               "a refusal names the allowed ones.\n"))


def shell_quote(s):
    return shlex.quote(s)
