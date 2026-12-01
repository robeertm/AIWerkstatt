#!/usr/bin/env python3
"""Real probe run of the update watch with throw-away containers (docs/update-watch.md, "Probe run").

Starts a local registry, publishes an image, runs it as an opted-in compose service plus an unregistered
bystander, then lets the real UpdateWatch (real registry client, real executor script, Docker through the
local ``docker`` command) do three things:

  1. observe: a new digest is found, nothing is changed;
  2. apply:   the new digest is pulled and the service recreated, the before/after check is green;
  3. red:     a broken image (the process exits at once) is applied, the after check is red and the
              service goes back to the previous image; the digest is blocked.

The bystander must keep its image the whole time. Every container carries ``wk.wegwerf=1`` and a CPU cap,
everything is removed at the end (also on failure). Needs docker with compose and the images
``registry:3`` (or ``registry:2``) and ``alpine`` (pulled when missing).

    python3 scripts/update_watch_probe.py [--keep] [--settle 15]

Exit 0 when every step passed; the last line is a JSON summary.
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))
LABELS = ["--label", "wk.wegwerf=1"]


def sh(*args, check=True, inp=None, timeout=300):
    r = subprocess.run(list(args), capture_output=True, text=True, input=inp, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError("%s failed: %s" % (" ".join(args[:3]), (r.stderr or r.stdout).strip()[-400:]))
    return r


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def have_image(name):
    return sh("docker", "image", "inspect", name, check=False).returncode == 0


def build_push(tag, body, workdir):
    d = tempfile.mkdtemp(dir=workdir)
    with open(os.path.join(d, "Dockerfile"), "w") as f:
        f.write(body)
    sh("docker", "build", "--label", "wk.wegwerf=1", "-t", tag, d, timeout=600)
    sh("docker", "push", tag, timeout=600)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="leave containers and files for inspection")
    ap.add_argument("--settle", type=int, default=15, help="settle time of the after check in seconds")
    a = ap.parse_args(argv)

    stamp = time.strftime("%Y%m%d%H%M%S")
    work = tempfile.mkdtemp(prefix="aiw-watch-probe-")
    reg_name = "probe-aiw-watch-reg-%s" % stamp
    project = "probe-aiw-watch-%s" % stamp
    port = free_port()
    host = "127.0.0.1:%d" % port
    image = "%s/probe/app" % host
    summary = {"ok": False, "steps": {}}
    compose_file = os.path.join(work, "compose.yml")

    os.environ.update({"AIWERKSTATT_FIRM": "on", "AIWERKSTATT_UPDATE_WATCH_WINDOW": "always",
                       "AIWERKSTATT_UPDATE_WATCH_SETTLE_S": str(max(10, a.settle)),
                       "AIWERKSTATT_UPDATE_WATCH_INSECURE": host, "AIWERKSTATT_DATA": work})
    from firm import docker_source, register, store, update_watch as uw   # noqa: E402
    store.set_path(os.path.join(work, "engine.db"))

    try:
        reg_img = "registry:3" if have_image("registry:3") else "registry:2"
        base = "alpine:latest"
        for img in (reg_img, base):
            if not have_image(img):
                sh("docker", "pull", img, timeout=600)
        sh("docker", "run", "-d", "--rm", "--name", reg_name, *LABELS, "--cpus", "2",
           "-p", "%s:5000" % host, reg_img)
        for _ in range(30):
            if sh("sh", "-c", "wget -q -O - http://%s/v2/ >/dev/null 2>&1 || curl -fs http://%s/v2/ >/dev/null"
                  % (host, host), check=False).returncode == 0:
                break
            time.sleep(1)

        healthy = 'HEALTHCHECK --interval=2s --timeout=2s --retries=1 CMD ["true"]\n'
        build_push(image + ":1.0", "FROM %s\n%sCMD [\"sh\", \"-c\", \"echo v1; while true; do sleep 2; done\"]\n"
                   % (base, healthy), work)
        with open(compose_file, "w") as f:
            f.write("services:\n  app:\n    image: %s:1.0\n    cpus: 2\n    labels:\n"
                    "      aiwerkstatt.watch: \"1\"\n      wk.wegwerf: \"1\"\n" % image)
        sh("docker", "compose", "-p", project, "-f", compose_file, "up", "-d", timeout=600)
        sh("docker", "run", "-d", "--name", project + "-bystander", *LABELS, "--cpus", "2", image + ":1.0")
        bystander_img = sh("docker", "inspect", "-f", "{{.Image}}", project + "-bystander").stdout.strip()

        src = docker_source.CliSource()
        ex = docker_source.LocalExecutor(os.path.join(ROOT, "scripts", "watch-apply.sh"), os.path.join(work, "watch"),
                                         env={"WATCH_SELF_UPDATE_LOCK": os.path.join(work, "no-lock")})
        watch = uw.UpdateWatch(src, ex)
        key = "compose:%s/app" % project

        def item():
            return next(i for i in uw.items() if i["key"] == key)

        def wait_healthy(timeout=60):
            for _ in range(timeout):
                watch.run_once()
                if item().get("health") == "healthy":
                    return True
                time.sleep(1)
            return False

        assert wait_healthy(), "the probe service never became healthy"
        old_img = item()["image_id"]

        # 1. observe
        build_push(image + ":1.0", "FROM %s\n%sCMD [\"sh\", \"-c\", \"echo v2; while true; do sleep 2; done\"]\n"
                   % (base, healthy), work)
        uw.set_item(item()["id"], {"maturity_days": 0}, "probe")
        uw.request_check()
        for _ in range(3):
            watch.run_once()
        it = item()
        assert uw.state(it) == "ready", "expected a ready candidate, got %s" % uw.state(it)
        assert it["image_id"] == old_img and not uw.runs(), "observe changed something"
        summary["steps"]["observe"] = {"state": "ready", "candidate": it["candidate_digest"], "changed": False}
        new_digest = it["candidate_digest"]

        # 2. apply, green
        uw.set_item(it["id"], {"mode": "apply"}, "probe")
        deadline = time.time() + 300
        run = None
        while time.time() < deadline:
            watch.run_once()
            runs = uw.runs(1)
            run = runs[0] if runs else None
            if run and run["phase"] not in uw.ACTIVE_PHASES:
                break
            time.sleep(2)
        assert run and run["phase"] == "done", "apply did not finish green: %s" % (run,)
        it = item()
        assert new_digest in it["local_digests"], "the service does not run the new digest"
        summary["steps"]["apply"] = {"phase": "done", "digest": new_digest, "reasons": run["reasons"]}
        good_img = it["image_id"]

        # 3. broken image: red, rollback
        build_push(image + ":1.0", "FROM %s\nCMD [\"sh\", \"-c\", \"echo broken; exit 1\"]\n" % base, work)
        uw.request_check()
        watch.run_once()
        bad_digest = item()["candidate_digest"]
        assert bad_digest and bad_digest != new_digest, "the broken image was not found"
        deadline = time.time() + 300
        while time.time() < deadline:
            watch.run_once()
            run = uw.runs(1)[0]
            if run["to_digest"] == bad_digest and run["phase"] not in uw.ACTIVE_PHASES:
                break
            time.sleep(2)
        assert run["to_digest"] == bad_digest and run["phase"] == "rolled_back", "no rollback: %s" % (run,)
        assert wait_healthy(), "the service did not come back healthy after the rollback"
        it = item()
        assert it["image_id"] == good_img, "the rollback did not restore the previous image"
        assert it["blocked_digest"] == bad_digest
        summary["steps"]["red"] = {"phase": "rolled_back", "reasons": run["reasons"], "blocked": bad_digest}

        # bystander and kill switch
        now_img = sh("docker", "inspect", "-f", "{{.Image}}", project + "-bystander").stdout.strip()
        assert now_img == bystander_img, "the unregistered container was touched"
        assert not [i for i in uw.items() if i["name"] == project + "-bystander"], "the bystander was inventoried"
        summary["steps"]["bystander"] = {"untouched": True}
        register.set_off(uw.NAME, True, actor="probe")
        assert "kill switch" in watch.run_once()
        register.set_off(uw.NAME, False, actor="probe")
        summary["steps"]["kill_switch"] = {"ok": True}
        summary["ok"] = True
    except Exception as e:   # report, then clean up
        summary["error"] = "%s: %s" % (type(e).__name__, e)
    finally:
        store.close()
        if not a.keep:
            sh("docker", "compose", "-p", project, "-f", compose_file, "down", "--remove-orphans", check=False)
            sh("docker", "rm", "-f", project + "-bystander", reg_name, check=False)
            ids = sh("docker", "images", "-q", "--filter", "reference=%s" % image, check=False).stdout.split()
            if ids:
                sh("docker", "rmi", "-f", *sorted(set(ids)), check=False)
            sh("docker", "image", "prune", "-f", "--filter", "label=wk.wegwerf=1", check=False)
            shutil.rmtree(work, ignore_errors=True)
        else:
            summary["kept"] = {"work": work, "project": project, "registry": reg_name}
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
