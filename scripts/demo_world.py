"""One demo world for every README picture and the walk-throughs that feed them.

Every picture shows the same company: the same version, the same slot count, the same running tasks and the same open
questions. Change a number here and all scenes follow; nothing else may hard-code them (a reader compares the pictures).
The version is read from pyproject.toml when the scene is built, never typed in.
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _version():
    with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
        m = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.M)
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
