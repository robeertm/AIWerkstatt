"""One demo world for every README picture and the walk-throughs that feed them.

Every picture shows the same company: the same version, the same slot count, the same running tasks and the same open
questions. Change a number here and all scenes follow; nothing else may hard-code them (a reader compares the pictures).
The version is read from pyproject.toml when the scene is built, never typed in.

The repository root is found, not assumed: a walk-through that runs from a flat supplement (a review runner copies the
script and its helpers next to each other, with ``pyproject.toml`` as one more file) has no parent folder to look in.
"""
import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))


def find_root(start=None, environ=None):
    """Folder holding pyproject.toml: AIW_REPO_ROOT, else the script folder (flat supplement), its parents, the working
    folder and its parents. Falls back to the folder above the script when nothing is found (version then 0.0.0)."""
    env = os.environ if environ is None else environ
    given = env.get("AIW_REPO_ROOT")
    if given and os.path.isfile(os.path.join(given, "pyproject.toml")):
        return os.path.abspath(given)
    for base in (start or _HERE, os.getcwd()):
        cur = os.path.abspath(base)
        while True:
            if os.path.isfile(os.path.join(cur, "pyproject.toml")):
                return cur
            up = os.path.dirname(cur)
            if up == cur:
                break
            cur = up
    return os.path.dirname(_HERE)


ROOT = find_root()


def _version():
    try:
        with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
            m = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.M)
    except OSError:
        return "0.0.0"
    return m.group(1) if m else "0.0.0"


VERSION = _version()

# slots: 5 in total = 4 builders + 1 reviewer; three of them are busy, nothing waits for a slot
BUILD_SLOTS, REVIEW_SLOTS = 4, 1
SLOTS_MAX = BUILD_SLOTS + REVIEW_SLOTS
# (thread, title, project, model id, model label, role, minutes since start)
RUNS = [
    (11, "Add a shopping cart", "Demo shop", "claude-sonnet-5-5", "Sonnet 5.5", "build", 14),
    (12, "Translate the checkout into German", "Demo shop", "claude-haiku-5-5", "Haiku 5.5", "build", 9),
    (13, "Check the cart", "Demo shop", "claude-opus-5-5", "Opus 5.5", "review", 4),
]
BUSY = len(RUNS)
WAITING_FOR_SLOT = 0
# what waits for the person: two open questions of the Chief (one question card, one task proposal)
OPEN_QUESTIONS, OPEN_PROPOSALS, OPEN_MESSAGES = 1, 1, 2
OPEN_FOR_YOU = OPEN_QUESTIONS + OPEN_PROPOSALS
