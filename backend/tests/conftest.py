"""pytest only (``unittest discover``, as CI runs it, ignores this file).

pytest is started from the repository root, so ``backend/`` is not on the import path and ``tests.test_x`` imports fail for
whichever module is collected first. A module that imports ``config`` before setting AIWERKSTATT_DATA would also leave every
``-n`` worker on the same ``<repo>/data`` database ("database is locked").
"""
import atexit
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# xdist workers inherit the controller's environment: replace folders this file made itself, keep ones set from outside
_OURS = "AIWERKSTATT_PYTEST_DIRS"
for _name in ("AIWERKSTATT_DATA", "AIWERKSTATT_WORKSPACES"):
    if _name not in os.environ or os.environ.get(_OURS):
        os.environ[_name] = tempfile.mkdtemp(prefix="aiw-pytest-")
        atexit.register(shutil.rmtree, os.environ[_name], True)
os.environ[_OURS] = "1"
