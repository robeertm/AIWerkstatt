"""Add the update sidecar to an install that runs without it (one click, no command).

The ``updater`` service is part of the compose file, but an install that was started some other way (an old compose
file, a stack brought up service by service) can lack it. The web app then offers "Set up the updater": it builds the
sidecar image from the folder shipped in its own image if it is missing and creates the container through the same
hardened Docker proxy it always uses. The container carries the compose labels of the install, so a later
``docker compose up -d`` adopts it instead of making a second one. Nothing else is touched.
"""
import os

WEB_NAME = os.environ.get("AIWERKSTATT_WEB_CONTAINER", "aiwerkstatt-web")
UPDATER_NAME = "aiwerkstatt-updater"
UPDATER_IMAGE = "aiwerkstatt-updater:latest"
_HERE = os.path.dirname(os.path.abspath(__file__))
# in the image the recipe sits next to the app (/app/updater); in a source checkout it is ../updater
CONTEXT = next((p for p in (os.path.join(_HERE, "updater"), os.path.join(_HERE, "..", "updater"))
                if os.path.isfile(os.path.join(p, "Dockerfile"))), os.path.join(_HERE, "updater"))
PROXY_URL = "tcp://dockerproxy:2375"


class SetupError(Exception):
    """Plain-words reason, shown to the admin as is."""


def _network_of(web):
    nets = ((web.attrs or {}).get("NetworkSettings") or {}).get("Networks") or {}
    names = sorted(nets)
    for n in names:
        if n.endswith("_internal") or n == "internal":
            return n
    plain = [n for n in names if not n.endswith("chief")]
    return plain[0] if plain else None


def setup(client):
    """Create (or start) the updater container. Returns ``"created"``, ``"started"`` or ``"present"``."""
    try:
        web = client.containers.get(WEB_NAME)
    except Exception:
        raise SetupError("This install is not running from its compose project, so the updater cannot be added "
                         "from here. Start AIWerkstatt with its launcher in the install folder once.")
    labels = dict(getattr(web, "labels", None) or (web.attrs or {}).get("Config", {}).get("Labels") or {})
    project = labels.get("com.docker.compose.project")
    workdir = labels.get("com.docker.compose.project.working_dir")
    if not project or not workdir:
        raise SetupError("The install folder could not be found from inside the app. "
                         "Start AIWerkstatt with its launcher in the install folder once; it adds the updater.")
    try:
        existing = client.containers.get(UPDATER_NAME)
    except Exception:
        existing = None
    if existing is not None:
        if getattr(existing, "status", "") == "running":
            return "present"
        existing.start()
        return "started"
    try:
        client.images.get(UPDATER_IMAGE)
    except Exception:
        if not os.path.isfile(os.path.join(CONTEXT, "Dockerfile")):
            raise SetupError("The updater image is missing and this version carries no recipe for it.")
        try:
            client.images.build(path=CONTEXT, tag=UPDATER_IMAGE, rm=True, forcerm=True)
        except Exception as e:
            raise SetupError("The updater image could not be built (is the internet reachable?): %s" % str(e)[:200])
    net = _network_of(web)
    try:
        client.containers.run(
            UPDATER_IMAGE, name=UPDATER_NAME, detach=True,
            restart_policy={"Name": "unless-stopped"},
            environment={"DOCKER_HOST": PROXY_URL},
            volumes={workdir: {"bind": "/project", "mode": "rw"}},
            working_dir="/project",
            network=net,
            labels={"com.docker.compose.project": project, "com.docker.compose.service": "updater",
                    "com.docker.compose.project.working_dir": workdir, "com.docker.compose.container-number": "1",
                    "com.docker.compose.oneoff": "False"})
    except Exception as e:
        raise SetupError("The updater could not be started: %s" % str(e)[:200])
    return "created"
