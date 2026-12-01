"""Docker side of the update watch: read containers, read logs, hand apply/rollback to the executor.

Everything goes through the Docker API the socket proxy already allows (``CONTAINERS``, ``IMAGES``,
``EXEC``, ``POST``); the proxy surface is not widened. Reading uses list, inspect, image inspect and
logs; writing happens only in the fixed executor script ``scripts/watch-apply.sh`` inside the
``updater`` sidecar (``UpdaterExecutor``), which is started with ``exec`` exactly like the one-click
updater. ``LocalExecutor`` runs the same script on the machine itself (real probe run, tools).

The Docker SDK is imported lazily: nothing here opens a connection unless the update watch runs.
"""
import os
import re
import subprocess

UPDATER = "aiwerkstatt-updater"
SCRIPT_IN_UPDATER = "/project/scripts/watch-apply.sh"
WORK_IN_UPDATER = "/project/.update/watch"
_RUN_ID = re.compile(r"^[a-z0-9]{8,32}$")


class DockerSource:
    """Read-only view of the containers, for ``update_watch.UpdateWatch``."""

    def __init__(self, client=None):
        self._client = client

    @property
    def client(self):
        if self._client is False:
            raise RuntimeError("this source reads through the docker command")
        if self._client is None:
            import docker   # the web image ships the SDK; imported only when the watch runs
            self._client = docker.from_env(timeout=30)
        return self._client

    def containers(self):
        """Every container (also stopped ones), as the small dicts update_watch expects. The list API is
        enough to select; only containers that are selected later are inspected."""
        out = []
        for c in self.client.containers.list(all=True, sparse=True):
            a = c.attrs or {}
            names = a.get("Names") or []
            out.append({"id": a.get("Id") or c.id, "name": (names[0] if names else "").lstrip("/"),
                        "labels": a.get("Labels") or {}, "image_id": a.get("ImageID") or "",
                        "state": a.get("State") or ""})
        return out

    def inspect(self, cid):
        """{id, name, image_ref, image_id, status, health, restarts, labels, started_at} or None."""
        try:
            c = self.client.containers.get(cid)
        except Exception:
            return None
        a = c.attrs or {}
        st = a.get("State") or {}
        cfg = a.get("Config") or {}
        health = (st.get("Health") or {}).get("Status")
        return {"id": a.get("Id") or cid, "name": (a.get("Name") or "").lstrip("/"),
                "image_ref": cfg.get("Image") or "", "image_id": a.get("Image") or "",
                "status": st.get("Status") or "", "health": health or None,
                "restarts": int(a.get("RestartCount") or 0), "labels": cfg.get("Labels") or {},
                "started_at": st.get("StartedAt") or ""}

    def repo_digests(self, image_id):
        """The ``sha256:...`` digests the local image was pulled by (empty for a locally built image)."""
        try:
            img = self.client.images.get(image_id)
        except Exception:
            return []
        return [d.split("@", 1)[1] for d in (img.attrs.get("RepoDigests") or []) if "@" in d]

    def image_exists(self, image_id):
        try:
            self.client.images.get(image_id)
            return True
        except Exception:
            return False

    def logs_since(self, cid, since, limit=5000):
        """Log lines (stdout + stderr) since the unix time ``since``, at most ``limit`` lines."""
        try:
            raw = self.client.containers.get(cid).logs(stdout=True, stderr=True, since=int(since), tail=limit)
        except Exception:
            return None
        return raw.decode("utf-8", "replace").splitlines()


class CliSource(DockerSource):
    """The same read-only view through the local ``docker`` command (probe run and tools on a machine
    without the Python SDK). Never used inside the stack."""

    def __init__(self, docker="docker"):
        super().__init__(client=False)
        self.docker = docker

    def _run(self, *args, timeout=60):
        try:
            r = subprocess.run([self.docker] + list(args), capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return r

    def _inspect_all(self, ids):
        import json
        if not ids:
            return []
        r = self._run("inspect", *ids)
        if r is None or r.returncode != 0:
            return []
        try:
            return json.loads(r.stdout or "[]")
        except ValueError:
            return []

    def containers(self):
        r = self._run("ps", "-aq", "--no-trunc")
        ids = (r.stdout.split() if r is not None and r.returncode == 0 else [])
        out = []
        for a in self._inspect_all(ids):
            out.append({"id": a.get("Id"), "name": (a.get("Name") or "").lstrip("/"),
                        "labels": (a.get("Config") or {}).get("Labels") or {}, "image_id": a.get("Image") or "",
                        "state": (a.get("State") or {}).get("Status") or ""})
        return out

    def inspect(self, cid):
        got = self._inspect_all([cid])
        if not got:
            return None
        a = got[0]
        st, cfg = a.get("State") or {}, a.get("Config") or {}
        return {"id": a.get("Id") or cid, "name": (a.get("Name") or "").lstrip("/"),
                "image_ref": cfg.get("Image") or "", "image_id": a.get("Image") or "",
                "status": st.get("Status") or "", "health": (st.get("Health") or {}).get("Status") or None,
                "restarts": int(a.get("RestartCount") or 0), "labels": cfg.get("Labels") or {},
                "started_at": st.get("StartedAt") or ""}

    def repo_digests(self, image_id):
        import json
        r = self._run("image", "inspect", "--format", "{{json .RepoDigests}}", image_id)
        if r is None or r.returncode != 0:
            return []
        try:
            return [d.split("@", 1)[1] for d in (json.loads(r.stdout or "[]") or []) if "@" in d]
        except ValueError:
            return []

    def image_exists(self, image_id):
        r = self._run("image", "inspect", image_id)
        return bool(r is not None and r.returncode == 0)

    def logs_since(self, cid, since, limit=5000):
        r = self._run("logs", "--since", str(int(since)), "--tail", str(limit), cid)
        if r is None or r.returncode != 0:
            return None
        return (r.stdout + r.stderr).splitlines()


def _check_run_id(run_id):
    if not _RUN_ID.match(run_id or ""):
        raise ValueError("invalid run id")
    return run_id


class UpdaterExecutor:
    """Starts ``watch-apply.sh`` in the updater sidecar (detached ``exec``) and reads its result file."""

    def __init__(self, source):
        self.source = source

    def _updater(self):
        try:
            return self.source.client.containers.get(UPDATER)
        except Exception:
            return None

    def available(self):
        c = self._updater()
        return bool(c and c.status == "running")

    def start(self, action, run_id, args):
        """Returns None when started, else an error text (nothing changed then)."""
        _check_run_id(run_id)
        c = self._updater()
        if c is None or c.status != "running":
            return "the updater container is not running"
        try:
            c.exec_run(["sh", SCRIPT_IN_UPDATER, action, run_id] + [str(a) for a in args], detach=True,
                       environment={"WATCH_WORK": WORK_IN_UPDATER})
        except Exception as e:
            return "could not start the executor: %s" % type(e).__name__
        return None

    def result(self, run_id):
        """``"<code> <epoch> <message>"`` once the script finished, else None."""
        _check_run_id(run_id)
        c = self._updater()
        if c is None:
            return None
        try:
            r = c.exec_run(["cat", "%s/%s.result" % (WORK_IN_UPDATER, run_id)])
        except Exception:
            return None
        if getattr(r, "exit_code", 1) != 0:
            return None
        return (r.output or b"").decode("utf-8", "replace").strip() or None


class LocalExecutor:
    """Runs ``watch-apply.sh`` on this machine with the local docker CLI (real probe run, tools).
    Waits for the script; ``result`` reads the file it wrote."""

    def __init__(self, script, work, env=None, timeout=900):
        self.script, self.work, self.env, self.timeout = script, work, env or {}, timeout

    def available(self):
        return os.path.isfile(self.script)

    def start(self, action, run_id, args):
        _check_run_id(run_id)
        env = dict(os.environ, WATCH_WORK=self.work, **self.env)
        try:
            subprocess.run(["sh", self.script, action, run_id] + [str(a) for a in args], env=env,
                           timeout=self.timeout, capture_output=True, text=True)
        except (OSError, subprocess.TimeoutExpired) as e:
            return "executor failed: %s" % type(e).__name__
        return None

    def result(self, run_id):
        _check_run_id(run_id)
        try:
            with open(os.path.join(self.work, "%s.result" % run_id), encoding="utf-8") as f:
                return f.read().strip() or None
        except OSError:
            return None

