"""The real gate (backend/machines/gate.sh) against a temporary home folder, without SSH (docs/remote-machines.md).

Run: cd backend && python3 -m unittest tests.test_machines_gate

The gate is what the machine itself enforces, whatever AIWerkstatt asks for: these tests call it the way sshd does
(``SSH_ORIGINAL_COMMAND``) under every level and check the refusals that keep an agent inside its folders.
"""
import base64
import os
import shutil
import subprocess
import tempfile
import unittest

GATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "machines", "gate.sh")
SHELLS = [s for s in ("/bin/sh", "/usr/bin/dash", "/bin/busybox") if os.path.exists(s)]


def b64(s):
    if isinstance(s, str):
        s = s.encode()
    return base64.b64encode(s).decode() if s else "="


class Gate(unittest.TestCase):
    shell = "/bin/sh"

    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="aiw-gate-home-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.work = os.path.join(self.home, "projects", "app")
        os.makedirs(self.work)
        self.other = os.path.join(self.home, "private")
        os.makedirs(self.other)
        with open(os.path.join(self.other, "secret.txt"), "w") as f:
            f.write("not for agents")
        with open(os.path.join(self.work, "hello.txt"), "w") as f:
            f.write("hello\n")
        self.gdir = os.path.join(self.home, ".aiwerkstatt", "mtest000001")
        os.makedirs(self.gdir)
        shutil.copy(GATE, os.path.join(self.gdir, "gate.sh"))
        self.level("folders")

    def level(self, lv, roots=None):
        roots = [self.work] if roots is None else roots
        with open(os.path.join(self.gdir, "gate.conf"), "w") as f:
            f.write("id=mtest000001\nlevel=%s\n" % lv + "".join("root=%s\n" % r for r in roots))

    def gate(self, op, *args, stdin=b""):
        env = {"HOME": self.home, "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "SSH_ORIGINAL_COMMAND": " ".join(["aiw1", op] + [b64(a) for a in args])}
        argv = [self.shell, os.path.join(self.gdir, "gate.sh")]
        if self.shell.endswith("busybox"):
            argv = [self.shell, "sh", os.path.join(self.gdir, "gate.sh")]
        p = subprocess.run(argv, input=stdin, capture_output=True, env=env, timeout=60)
        return p.returncode, p.stdout.decode(errors="replace"), p.stderr.decode(errors="replace")

    def refused(self, *a, **kw):
        code, out, err = self.gate(*a, **kw)
        self.assertEqual(code, 77, (a, code, out, err))
        self.assertIn("aiw-gate: refused:", err)
        return err

    def ok(self, *a, **kw):
        code, out, err = self.gate(*a, **kw)
        self.assertEqual(code, 0, (a, code, out, err))
        return out

    # ---- protocol
    def test_hello_names_level_and_folders(self):
        out = self.ok("hello")
        self.assertIn("gate=1", out)
        self.assertIn("level=folders", out)
        self.assertIn("root=%s" % self.work, out)

    def raw(self, line):
        env = {"HOME": self.home, "PATH": "/usr/bin:/bin", "SSH_ORIGINAL_COMMAND": line}
        argv = [self.shell] + (["sh"] if self.shell.endswith("busybox") else []) + [os.path.join(self.gdir, "gate.sh")]
        return subprocess.run(argv, capture_output=True, env=env, timeout=30)

    def test_only_its_own_protocol(self):
        p = self.raw("cat /etc/passwd")
        self.assertEqual(p.returncode, 64)
        self.assertNotIn(b"root:", p.stdout)
        self.assertEqual(self.raw("aiw1 read $(id)").returncode, 64)
        self.assertEqual(self.raw("aiw1 read a;id").returncode, 64)

    # ---- reading
    def test_read_and_list_inside(self):
        self.assertEqual(self.ok("read", self.work + "/hello.txt"), "hello\n")
        self.assertIn("hello.txt", self.ok("ls", self.work))

    def test_nothing_outside_the_folders(self):
        self.refused("read", self.other + "/secret.txt")
        self.refused("ls", self.home)
        self.refused("read", self.work + "/../private/secret.txt")

    def test_symbolic_links_do_not_lead_out(self):
        os.symlink(self.other, os.path.join(self.work, "door"))
        os.symlink(os.path.join(self.other, "secret.txt"), os.path.join(self.work, "s.txt"))
        self.refused("read", self.work + "/door/secret.txt")
        self.refused("read", self.work + "/s.txt")
        self.refused("write", self.work + "/door/x.txt", stdin=b"x")

    # ---- writing
    def test_write_mkdir_mv_rm_inside(self):
        self.ok("mkdir", self.work + "/src/deep")
        self.ok("write", self.work + "/src/deep/a.txt", stdin=b"data")
        with open(self.work + "/src/deep/a.txt", "rb") as f:
            self.assertEqual(f.read(), b"data")
        self.ok("mv", self.work + "/src/deep/a.txt", self.work + "/b.txt")
        self.ok("rm", self.work + "/src")
        self.assertFalse(os.path.exists(self.work + "/src"))

    def test_write_refusals(self):
        self.refused("write", self.other + "/x.txt", stdin=b"x")
        self.refused("write", self.work + "/.git/config", stdin=b"x")
        self.refused("write", self.work + "/sub/.GIT", stdin=b"x")
        self.refused("mkdir", self.work + "/.git/hooks")
        self.refused("rm", self.work)
        self.refused("mv", self.work, self.work + "-moved")
        self.refused("mkdir", self.home + "/.config/autostart")
        self.refused("write", self.home + "/.bashrc", stdin=b"x")

    def test_read_level_cannot_write(self):
        self.level("read")
        self.assertEqual(self.ok("read", self.work + "/hello.txt"), "hello\n")
        err = self.refused("write", self.work + "/x.txt", stdin=b"x")
        self.assertIn("folders", err)
        self.refused("rm", self.work + "/hello.txt")
        self.assertTrue(os.path.exists(self.work + "/hello.txt"))

    def test_commands_need_full(self):
        self.refused("exec", self.work, "id")
        self.level("full")
        out = self.ok("exec", self.work, "pwd")
        self.assertEqual(out.strip(), self.work)

    def test_folders_that_are_never_allowed(self):
        for bad in (self.home, os.path.dirname(self.home), "/", os.path.join(self.home, ".ssh")):
            os.makedirs(bad, exist_ok=True)
            self.level("folders", [bad])
            self.refused("ls", self.work)

    # ---- git
    def _repo(self):
        if not shutil.which("git"):
            self.skipTest("git not installed")
        subprocess.run(["git", "init", "-q", self.work], check=True)
        for k, v in (("user.email", "a@b"), ("user.name", "t")):
            subprocess.run(["git", "-C", self.work, "config", k, v], check=True)
        subprocess.run(["git", "-C", self.work, "-c", "user.email=a@b", "-c", "user.name=t", "add", "."], check=True)
        subprocess.run(["git", "-C", self.work, "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-qm", "one"],
                       check=True)

    def test_git_levels_and_options(self):
        self._repo()
        self.level("read")
        self.assertIn("one", self.ok("git", self.work, "", "log", "--oneline"))
        self.refused("git", self.work, "", "commit", "-m", "x")
        self.refused("git", self.work, "", "config", "core.hooksPath", "/tmp")
        self.level("folders")
        self.refused("git", self.work, "", "-c", "core.pager=sh")
        self.refused("git", self.work, "", "log", "-c", "x=y")
        self.refused("git", self.work, "", "diff", "--no-index", self.other + "/secret.txt", "/dev/null")
        self.refused("git", self.work, "", "log", "--output=/tmp/x")
        self.refused("git", self.work, "", "fetch", "ext::sh -c id")
        self.refused("git", self.work, "", "fetch", "--upload-pack=touch /tmp/pwned")
        self.refused("git", self.work, "", "clone", "https://example.invalid/r.git", "/tmp/out")
        self.refused("git", self.work, "", "clone", "https://example.invalid/r.git", "../out")
        self.refused("git", self.work, "", "worktree", "add", "/tmp/w")

    def test_git_abbreviated_and_hidden_options_never_start_programs(self):
        self._repo()
        other = os.path.join(self.work, "r")
        subprocess.run(["git", "init", "-q", other], check=True)
        marker = os.path.join(self.home, "ran")
        cmd = "touch %s; git-upload-pack" % marker
        self.level("folders")
        for args in (["fetch", "--upl=" + cmd, "r"], ["fetch", "--upload=" + cmd, "r"], ["fetch", "--upl", cmd, "r"],
                     ["pull", "--upl=" + cmd, "r"], ["clone", "--upl=" + cmd, "r", "copy"],
                     ["clone", "-u", cmd, "r", "copy"], ["clone", "-u" + cmd, "r", "copy"],
                     ["push", "--recv-pack=" + cmd, "r"], ["push", "--rec=" + cmd, "r"], ["push", "--receive=" + cmd, "r"],
                     ["push", "--exe=" + cmd, "r"], ["push", "--exec=" + cmd, "r"], ["fetch", "--conf=x=y", "r"],
                     ["clone", "--temp=" + self.other, "r", "copy"], ["log", "--out=" + marker],
                     ["merge", "-s", "x"], ["merge", "--strat=x"], ["commit", "-am", "x"], ["commit", "--mess=x"],
                     ["blame", "--contents", self.other + "/secret.txt", "hello.txt"], ["diff", "--no-i", "a", "b"]):
            self.refused("git", self.work, "", *args)
        self.assertFalse(os.path.exists(marker), "a git option started a program")
        self.assertFalse(os.path.exists(os.path.join(self.work, "copy")))
        # values are words for git, read literally: a message that looks like an option stays a message
        with open(self.work + "/m.txt", "w") as f:
            f.write("m")
        self.ok("git", self.work, "", "add", "m.txt")
        self.ok("git", self.work, "", "commit", "-q", "-m", "--upload-pack=" + cmd, "--author", "t <a@b>")
        self.assertIn("--upload-pack=", self.ok("git", self.work, "", "log", "-n", "1", "--format=%s"))
        self.assertFalse(os.path.exists(marker))

    def test_git_words_stay_inside(self):
        self._repo()
        self.level("read")
        for args in (["diff", self.other + "/secret.txt", "hello.txt"], ["log", "--", "../x"], ["show", "~/x"],
                     ["fetch", "ext::sh -c id"]):
            self.refused("git", self.work, "", *args)
        self.ok("git", self.work, "", "log", "HEAD~0..HEAD", "--oneline")

    def test_git_repository_must_lie_inside_the_folder(self):
        self._repo()
        sub = os.path.join(self.work, "docs")
        os.makedirs(sub)
        self.level("folders", [sub])
        self.assertIn("outside", self.refused("git", sub, "", "status"))
        self.level("folders")
        self.assertIn("outside", self.refused("git", self.work, sub, "status"))
        self.assertIn("outside", self.refused("git", sub, sub, "status"))
        self.ok("git", sub, self.work, "status", "--short")

    def test_git_never_opens_a_prepared_bare_repository_or_local_paths(self):
        if not shutil.which("git"):
            self.skipTest("git not installed")
        fake = os.path.join(self.work, "fake")
        subprocess.run(["git", "init", "-q", "--bare", fake], check=True)
        code, out, err = self.gate("git", fake, "", "status")
        self.assertNotEqual(code, 0)
        self.assertIn("bare", err)
        subprocess.run(["git", "init", "-q", os.path.join(self.work, "src")], check=True)
        code, out, err = self.gate("git", self.work, "", "clone", "src", "copy")
        self.assertNotEqual(code, 0)
        self.assertIn("not allowed", err)

    def test_git_hooks_never_run(self):
        self._repo()
        hook = os.path.join(self.work, ".git", "hooks", "pre-commit")
        marker = os.path.join(self.home, "hook-ran")
        with open(hook, "w") as f:
            f.write("#!/bin/sh\ntouch %s\n" % marker)
        os.chmod(hook, 0o755)
        with open(self.work + "/n.txt", "w") as f:
            f.write("n")
        self.ok("git", self.work, "", "add", "n.txt")
        self.gate("git", self.work, "", "commit", "-m", "two", "--author", "t <a@b>")
        self.assertFalse(os.path.exists(marker), "a hook ran through the gate")

    def test_unpair_removes_its_line_only(self):
        ssh = os.path.join(self.home, ".ssh")
        os.makedirs(ssh, exist_ok=True)
        ak = os.path.join(ssh, "authorized_keys")
        with open(ak, "w") as f:
            f.write("ssh-ed25519 AAAAother user@laptop\ncommand=\"x\" ssh-ed25519 AAAAkey aiwerkstatt-mtest000001\n")
        self.assertIn("unpaired", self.ok("unpair"))
        with open(ak) as f:
            self.assertEqual(f.read(), "ssh-ed25519 AAAAother user@laptop\n")
        self.assertFalse(os.path.exists(self.gdir))


@unittest.skipUnless(os.path.exists("/usr/bin/dash"), "dash not installed")
class GateDash(Gate):
    shell = "/usr/bin/dash"


@unittest.skipUnless(os.path.exists("/bin/busybox"), "busybox not installed")
class GateBusybox(Gate):
    """The shell of most NAS systems."""
    shell = "/bin/busybox"


if __name__ == "__main__":
    unittest.main()
