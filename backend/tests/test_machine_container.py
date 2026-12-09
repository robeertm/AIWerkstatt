"""A test machine as a container (docs/remote-machines.md): Alpine with OpenSSH and git, a user without root rights.

Run: cd backend && python3 -m unittest tests.test_machine_container

The real setup file runs inside it (it cannot reach this test, so it prints the reply block, which is the fallback a user
pastes), then the gateway works on it over real SSH with the pinned host key: read, write, git, refusals by the grant
and by the gate, an unreachable machine without a hang, revocation that removes the key line, and the audit log.
Skipped when Docker or an ssh client is not available.
"""
import base64
import os
import shutil
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from tests import security_base as sb  # noqa: E402

IMAGE = "aiw-test-machine:1"
DOCKERFILE = """FROM alpine:3.20
RUN apk add --no-cache openssh-server openssh-keygen git \\
 && ssh-keygen -A \\
 && adduser -D -s /bin/sh alice && sed -i 's/^alice:!/alice:*/' /etc/shadow \\
 && printf '[user]\\n\\tname = Test\\n\\temail = test@example.invalid\\n[init]\\n\\tdefaultBranch = main\\n' > /home/alice/.gitconfig \\
 && chown alice:alice /home/alice/.gitconfig \\
 && printf 'PasswordAuthentication no\\nPermitRootLogin no\\n' >> /etc/ssh/sshd_config
EXPOSE 22
CMD ["/usr/sbin/sshd", "-D", "-e"]
"""


def docker(*args, check=True, timeout=300, input=None):
    return subprocess.run(["docker"] + list(args), capture_output=True, text=True, check=check, timeout=timeout,
                          input=input)


def docker_ok():
    if not shutil.which("docker") or not shutil.which("ssh"):
        return False
    try:
        return docker("info", "--format", "{{.ServerVersion}}", check=False, timeout=30).returncode == 0
    except Exception:   # noqa: BLE001
        return False


@unittest.skipUnless(docker_ok(), "needs Docker and an ssh client")
class TestMachine(sb.SecurityCase):
    env = sb.OFF

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import machines as M
        from machines import gateway, pairing
        cls.M, cls.gw, cls.pairing = M, gateway, pairing
        if docker("image", "inspect", IMAGE, check=False).returncode != 0:
            docker("build", "--label", "wk.wegwerf=1", "-t", IMAGE, "-", input=DOCKERFILE, timeout=900)
        cls.name = "probe-aiw-machine-%d" % int(time.time())
        docker("run", "-d", "--rm", "--label", "wk.wegwerf=1", "--cpus", "1", "--name", cls.name,
               "-p", "127.0.0.1::22", IMAGE)
        cls.port = int(docker("port", cls.name, "22/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1])
        for _ in range(60):
            if "Server listening" in docker("logs", cls.name, check=False).stderr:
                break
            time.sleep(0.5)

    @classmethod
    def tearDownClass(cls):
        docker("rm", "-f", cls.name, check=False)
        super().tearDownClass()

    def sh(self, cmd, user="alice"):
        return docker("exec", "-u", user, self.name, "sh", "-c", cmd, check=False)

    def pair(self, level, folders):
        m, code = self.M.create("test machine %s %d" % (level, time.time() * 1000 % 100000), "server", "linux", level,
                                folders, "tester", "http://127.0.0.1:9")
        _, _, data = self.pairing.render(self.M.get(m["id"]), code, "linux")
        docker("exec", "-i", "-u", "alice", self.name, "sh", "-c", "cat > /tmp/setup.sh", input=data.decode())
        r = docker("exec", "-u", "alice", "-e", "AIW_NO_PAUSE=1", self.name, "sh", "/tmp/setup.sh", check=False,
                   timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        line = [x for x in r.stdout.splitlines() if x.startswith("AIW-PAIR-REPLY:")]
        self.assertTrue(line, r.stdout + r.stderr)
        m = self.M.complete_from_reply(m["id"], line[0])
        self.M.update(m["id"], "tester", address="127.0.0.1", port=self.port)
        self.assertEqual(self.M.find_address(m["id"], self.gw.probe), "127.0.0.1")
        return self.M.get(m["id"]), r.stdout

    def run_op(self, grant, **req):
        return self.gw.perform(grant, "task:1/test", req)

    def test_pair_work_refuse_revoke(self):
        m, out = self.pair("folders", ["~/projects/app"])
        self.assertEqual(m["state"], "ready")
        self.assertEqual(m["user"], "alice")
        self.assertEqual(m["roots"], ["/home/alice/projects/app"])
        self.assertIn(m["fingerprints"][0], out, "the setup file shows the same fingerprint as the page")
        ak = self.sh("cat ~/.ssh/authorized_keys").stdout
        self.assertIn('command="/bin/sh \'/home/alice/.aiwerkstatt/%s/gate.sh\'"' % m["id"], ak)
        self.assertIn("no-pty", ak)
        g = self.M.grant_for(m["id"], "test")
        self.assertEqual(g["level"], "folders")
        # files
        self.run_op(g, op="mkdir", path="src")
        self.run_op(g, op="write", path="src/main.txt", data=base64.b64encode(b"hello machine\n").decode())
        r = self.run_op(g, op="read", path="src/main.txt")
        self.assertEqual(base64.b64decode(r["out"]), b"hello machine\n")
        self.assertIn("main.txt", base64.b64decode(self.run_op(g, op="ls", path="src")["out"]).decode())
        # git through the gate
        self.assertTrue(self.run_op(g, op="git", args=["init"])["ok"])
        self.run_op(g, op="git", args=["add", "."])
        r = self.run_op(g, op="git", args=["commit", "-m", "first"])
        self.assertTrue(r["ok"], r)
        log = base64.b64decode(self.run_op(g, op="git", args=["log", "--oneline"])["out"]).decode()
        self.assertIn("first", log)
        # refusals: the grant (first wall) and the gate (second wall, asked directly over SSH)
        with self.assertRaises(self.M.Refused):
            self.run_op(g, op="exec", command="id")
        with self.assertRaises(self.M.Refused):
            self.run_op(g, op="read", path="/etc/passwd")
        r = self.gw.ssh_call(m, self.gw.request_line("read", "/etc/passwd", "100"))
        self.assertEqual(r.code, 77)
        self.assertIn("outside the allowed folders", r.err)
        r = self.gw.ssh_call(m, self.gw.request_line("exec", "/home/alice/projects/app", "id", "10"))
        self.assertTrue(r.refused)
        r = self.gw.ssh_call(m, "id")
        self.assertEqual(r.code, 64, "a plain command must never run through the key")
        # abbreviated or hidden git options never start a program, not even when asked past the app
        app = "/home/alice/projects/app"
        for args in (["fetch", "--upl=touch /tmp/ran; git-upload-pack", "ssh://localhost/x"],
                     ["push", "--recv-pack=touch /tmp/ran", "ssh://localhost/x"], ["clone", "-utouch /tmp/ran", "x", "y"]):
            with self.assertRaises(self.M.Refused, msg=args):
                self.run_op(g, op="git", args=args)
            r = self.gw.ssh_call(m, self.gw.request_line("git", app, app, *args))
            self.assertEqual(r.code, 77, (args, r.err))
        self.assertEqual(self.sh("test -e /tmp/ran && echo yes || echo no").stdout.strip(), "no")
        # a lower grant is enforced without touching the machine
        self.M.set_grants(m["id"], [{"project": "*", "level": "read", "folders": ["/home/alice/projects/app"]}], "t")
        g = self.M.grant_for(m["id"], "test")
        with self.assertRaises(self.M.Refused):
            self.run_op(g, op="write", path="x.txt", data="")
        self.assertEqual(self.sh("ls /home/alice/projects/app/x.txt").returncode, 1)
        # audit
        ops = [(x["op"], x["result"]) for x in self.M.audit_lines(m["id"], 200)]
        for want in (("write", "ok"), ("git", "ok"), ("exec", "refused"), ("read", "refused"), ("paired", "ok")):
            self.assertIn(want, ops)
        self.assertTrue(self.M.audit_verify()["ok"])
        # revoke: the gate removes its own line, nothing connects afterwards
        r = self.M.revoke(m["id"], "tester", unpair=self.gw.unpair)
        self.assertTrue(r["remote_removed"], r)
        self.assertNotIn("aiwerkstatt-%s" % m["id"], self.sh("cat ~/.ssh/authorized_keys").stdout)
        self.assertNotEqual(self.sh("ls ~/.aiwerkstatt/%s" % m["id"]).returncode, 0)
        with self.assertRaises(self.M.Unreachable):
            self.gw.ssh_call(self.M.get(m["id"]), self.gw.request_line("hello"))

    def test_full_access_runs_commands_and_offline_fails_fast(self):
        m, _ = self.pair("full", [])
        g = self.M.grant_for(m["id"], "test")
        r = self.run_op(g, op="exec", command="id -un", timeout=20)
        self.assertEqual(base64.b64decode(r["out"]).decode().strip(), "alice")
        r = self.run_op(g, op="exec", command="sleep 30", timeout=2)
        self.assertFalse(r["ok"])           # the gate's `timeout` stopped it
        docker("pause", self.name)
        try:
            t = time.time()
            with self.assertRaises(self.M.Unreachable):
                self.run_op(g, op="exec", command="true", timeout=5)
            self.assertLess(time.time() - t, 60)
            self.assertEqual(self.M.get(m["id"])["state"], "unreachable")
        finally:
            docker("unpause", self.name)
        self.M.revoke(m["id"], "tester", unpair=self.gw.unpair)

    def test_setup_refuses_the_home_folder_on_folders_level(self):
        m, code = self.M.create("bad folder %d" % (time.time() * 1000 % 100000), "server", "linux", "full", ["~"],
                                "tester", "http://127.0.0.1:9")
        self.addCleanup(self.M.revoke, m["id"], "tester")
        # an edited setup file (level lowered by hand) must still refuse the home folder on the machine
        _, _, data = self.pairing.render(self.M.get(m["id"]), code, "linux")
        text = data.decode().replace("AIW_LEVEL='full'", "AIW_LEVEL='folders'", 1)
        docker("exec", "-i", "-u", "alice", self.name, "sh", "-c", "cat > /tmp/bad.sh", input=text)
        r = docker("exec", "-u", "alice", "-e", "AIW_NO_PAUSE=1", self.name, "sh", "/tmp/bad.sh", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot be shared", r.stderr)
        self.assertNotIn("aiwerkstatt-%s" % m["id"], self.sh("cat ~/.ssh/authorized_keys 2>/dev/null").stdout)


if __name__ == "__main__":
    unittest.main()
