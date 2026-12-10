"""The git checks of the Windows gate (backend/machines/gate.ps1) run for real in a throwaway PowerShell container.

Run: cd backend && python3 -m unittest tests.test_machines_gate_ps1

PowerShell is never installed on the host. The tests start the official image in a container without network
(``--label wk.wegwerf=1``, limited CPU) and feed it the git-checking part of gate.ps1 text for text, with the
refusal helpers replaced by markers. Set AIW_PWSH=/path/to/pwsh to use a local PowerShell instead. Without either
the tests are skipped with the reason (never silently green).
"""
import json
import os
import shutil
import subprocess
import unittest

GATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "machines", "gate.ps1")
IMAGE = os.environ.get("AIW_PWSH_IMAGE", "mcr.microsoft.com/powershell:lts-alpine-3.20")

# Same walk as gate.sh. Each case: (level, git words) -> must be refused / must pass.
REFUSED = [
    ("folders", ["fetch", "--upl=touch x; git-upload-pack", "r"]), ("folders", ["fetch", "--upload=x", "r"]),
    ("folders", ["fetch", "--upload-pack=x", "r"]), ("folders", ["fetch", "--upl", "x", "r"]),
    ("folders", ["pull", "--upl=x", "r"]), ("folders", ["clone", "--upl=x", "r", "copy"]),
    ("folders", ["clone", "-u", "x", "r", "copy"]), ("folders", ["clone", "-ux", "r", "copy"]),
    ("folders", ["push", "--recv-pack=x", "r"]), ("folders", ["push", "--rec=x", "r"]),
    ("folders", ["push", "--receive=x", "r"]), ("folders", ["push", "--exe=x", "r"]),
    ("folders", ["push", "--exec=x", "r"]), ("folders", ["fetch", "--conf=x=y", "r"]),
    ("folders", ["clone", "--temp=C:\\other", "r", "copy"]), ("folders", ["log", "--out=x"]),
    ("folders", ["log", "--output=x"]), ("folders", ["merge", "-s", "x"]), ("folders", ["merge", "--strat=x"]),
    ("folders", ["commit", "-am", "x"]), ("folders", ["commit", "--mess=x"]),
    ("folders", ["blame", "--contents", "C:\\other\\secret.txt", "a.txt"]), ("folders", ["diff", "--no-i", "a", "b"]),
    ("folders", ["diff", "--no-index", "a", "b"]),
    # hidden aliases and unknown subcommands need 'full'; so does everything with a name git resolves itself
    ("folders", ["config", "core.hooksPath", "x"]), ("folders", ["config", "alias.x", "!id"]),
    ("folders", ["worktree", "add", "x"]), ("folders", ["st"]), ("folders", ["submodule", "update"]),
    ("folders", ["-c", "core.pager=sh", "log"]), ("folders", []), ("folders", ["--exec-path=x", "log"]),
    # level 'folders' without commands: the level names no command rights, 'full' ones stay refused
    ("read", ["commit", "-m", "x"]), ("read", ["push", "r"]), ("read", ["config", "x"]), ("read", ["st"]),
    ("read", ["branch", "-D", "x"]), ("read", ["tag", "x"]),
    # words
    ("folders", ["fetch", "ext::sh -c id"]), ("read", ["show", "~/x"]), ("read", ["log", "--", "../x"]),
    ("read", ["diff", "C:\\other\\secret.txt", "a.txt"]), ("read", ["diff", "/etc/passwd", "a.txt"]),
    ("folders", ["clone", "https://example.invalid/r.git", "/tmp/out"]),
    ("folders", ["clone", "https://example.invalid/r.git", "..\\out"]),
    ("folders", ["clone", "https://example.invalid/r.git", ".git"]), ("folders", ["clone", "r"]),
    ("folders", ["commit", "-m", 'a"b']), ("folders", ["commit", "-m", ""]), ("folders", ["commit", "-m", "a\\"]),
]
ALLOWED = [
    ("read", ["log", "--oneline"]), ("read", ["status", "--short"]), ("read", ["log", "HEAD~0..HEAD", "--oneline"]),
    ("read", ["branch", "-a"]), ("read", ["diff", "--stat", "--", "a.txt"]),
    ("folders", ["add", "m.txt"]), ("folders", ["commit", "-q", "-m", "--upload-pack=x", "--author", "t <a@b>"]),
    ("folders", ["checkout", "-b", "feature"]), ("folders", ["clone", "https://example.invalid/r.git", "copy"]),
    ("folders", ["push", "-u", "origin", "main"]), ("folders", ["tag", "-a", "v1", "-m", "x"]),
    ("full", ["config", "x", "y"]), ("full", ["worktree", "add", "x"]),
]

HARNESS = r'''
$ErrorActionPreference = 'Stop'
$text = Get-Content -Raw -LiteralPath '/gate.ps1'
$from = $text.IndexOf('$GitRead =')
$to = $text.IndexOf("Write-GateLog 'req'")
if ($from -lt 0 -or $to -lt $from) { 'HARNESS-BROKEN'; exit 3 }
$NoHooks = '/nohooks'
function Rank($l) { switch ($l) { 'read' { 1 } 'folders' { 2 } 'full' { 3 } default { 0 } } }
function Refuse($msg) { throw "REFUSED: $msg" }
function Need($l) { if ((Rank $Level) -lt (Rank $l)) { Refuse "needs $l" } }
$m = [regex]::Match($text, 'function Test-NoGit[^\r\n]*')
if (-not $m.Success) { 'HARNESS-BROKEN'; exit 3 }
Invoke-Expression $m.Value
Invoke-Expression $text.Substring($from, $to - $from)
$cases = Get-Content -Raw -LiteralPath '/cases.json' | ConvertFrom-Json
$i = 0
foreach ($c in $cases) {
    $Level = [string]$c.level
    $ga = @($c.args | ForEach-Object { [string]$_ })
    try { Test-GitArgs $ga; "$i OK" } catch { if ("$_" -like 'REFUSED:*') { "$i REFUSED" } else { "$i ERROR $_" } }
    $i++
}
'''


def _runner():
    """(reason to skip, how): a local PowerShell, the official image (same CPU type as the host), or an unpacked
    PowerShell release (AIW_PWSH_DIR) mounted into a throwaway container of a glibc image (AIW_PWSH_BASE)."""
    local = os.environ.get("AIW_PWSH") or shutil.which("pwsh")
    if local:
        return None, local
    if not shutil.which("docker"):
        return "neither pwsh nor docker is installed (set AIW_PWSH, or AIW_PWSH_DIR with docker)", None
    pdir = os.environ.get("AIW_PWSH_DIR")
    if pdir:
        base = os.environ.get("AIW_PWSH_BASE", "python:3.12-slim")
        if not os.path.exists(os.path.join(pdir, "pwsh")):
            return "AIW_PWSH_DIR has no pwsh", None
        return None, ("dir", pdir, base)
    try:
        r = subprocess.run(["docker", "image", "inspect", "-f", "{{.Architecture}}", IMAGE], capture_output=True,
                           timeout=30)
        arch = r.stdout.decode().strip()
    except Exception as e:  # pragma: no cover
        return "docker is not usable: %s" % e, None
    if r.returncode != 0:
        return "the image %s is not present (docker pull it once)" % IMAGE, None
    host = {"x86_64": "amd64", "aarch64": "arm64"}.get(os.uname().machine, os.uname().machine)
    if arch != host:
        return "the image %s is %s but this host is %s (use AIW_PWSH_DIR)" % (IMAGE, arch, host), None
    return None, ("image", IMAGE)


class GatePowerShell(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        cls.tmp = tempfile.mkdtemp(prefix="aiw-ps1-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        why, how = _runner()
        if why:
            raise unittest.SkipTest("gate.ps1 not run: " + why)
        cases = [{"level": lv, "args": a} for lv, a in REFUSED + ALLOWED]
        with open(os.path.join(cls.tmp, "cases.json"), "w") as f:
            json.dump(cases, f)
        shutil.copy(GATE, os.path.join(cls.tmp, "gate.ps1"))
        if isinstance(how, str):
            h = os.path.join(cls.tmp, "run.ps1")
            with open(h, "w") as f:
                f.write(HARNESS.replace("'/gate.ps1'", "'%s/gate.ps1'" % cls.tmp)
                        .replace("'/cases.json'", "'%s/cases.json'" % cls.tmp))
            argv = [how, "-NoProfile", "-NonInteractive", "-File", h]
        else:
            h = os.path.join(cls.tmp, "run.ps1")
            with open(h, "w") as f:
                f.write(HARNESS.replace("'/gate.ps1'", "'/mnt/gate.ps1'").replace("'/cases.json'", "'/mnt/cases.json'"))
            os.chmod(cls.tmp, 0o755)
            for n in os.listdir(cls.tmp):
                os.chmod(os.path.join(cls.tmp, n), 0o644)
            argv = ["docker", "run", "--rm", "--network", "none", "--cpus", "2", "--label", "wk.wegwerf=1",
                    "--name", "probe-gate-ps1-%d" % os.getpid(), "--read-only", "--tmpfs", "/tmp",
                    "-e", "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1", "-e", "DOTNET_CLI_TELEMETRY_OPTOUT=1",
                    "-e", "POWERSHELL_TELEMETRY_OPTOUT=1", "-e", "HOME=/tmp", "-v", cls.tmp + ":/mnt:ro"]
            if how[0] == "dir":
                argv += ["-v", how[1] + ":/pwsh:ro", "--entrypoint", "/pwsh/pwsh", how[2]]
            else:
                argv += ["--entrypoint", "pwsh", how[1]]
            argv += ["-NoProfile", "-NonInteractive", "-File", "/mnt/run.ps1"]
        p = subprocess.run(argv, capture_output=True, timeout=300)
        cls.out = p.stdout.decode(errors="replace")
        cls.err = p.stderr.decode(errors="replace")
        cls.code = p.returncode
        cls.res = {}
        for line in cls.out.splitlines():
            parts = line.split(" ", 2)
            if len(parts) >= 2 and parts[0].isdigit():
                cls.res[int(parts[0])] = (parts[1], parts[2] if len(parts) > 2 else "")

    def test_harness_ran(self):
        self.assertEqual(len(self.res), len(REFUSED) + len(ALLOWED), (self.code, self.out[-800:], self.err[-800:]))
        self.assertFalse([r for r in self.res.values() if r[0] == "ERROR"], self.out[-800:])

    def test_attacks_are_refused(self):
        bad = [REFUSED[i] for i in range(len(REFUSED)) if self.res.get(i, ("?",))[0] != "REFUSED"]
        self.assertEqual(bad, [], "gate.ps1 lets these through")

    def test_plain_work_passes(self):
        n = len(REFUSED)
        bad = [(ALLOWED[i], self.res.get(n + i)) for i in range(len(ALLOWED)) if self.res.get(n + i, ("?",))[0] != "OK"]
        self.assertEqual(bad, [], "gate.ps1 refuses plain work")


if __name__ == "__main__":
    unittest.main()
