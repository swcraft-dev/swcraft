"""``_project_env``, the MCP tests' autouse isolation: a project, a home and fresh server state per test.

The ``mcp`` conftest and the closed half of the decision-table module import the fixture by name. It is
function-scoped: ``monkeypatch`` is, so a session-scoped fixture using it raises ``ScopeMismatch``.
"""

from __future__ import annotations

import os

import pytest
import swcraft_mcp.server as _server
from guide_support import install_no_site
from model_files import layer_directories, write_project_manifest
from node_on_path import REAL_NODE_DIRECTORY
from swcraft_tools.editing.change_plans import PlanBook
from swcraft_tools.editing.plan_review import ReviewLimit


@pytest.fixture(autouse=True)
def _project_env(tmp_path, tmp_path_factory, monkeypatch):
    """Give every test its own project, home and fresh server state.

    Writes a minimal ``swcraft.yaml`` and one directory per required layer, sets
    ``SWCRAFT_MANIFEST``, points ``HOME``/``LOCALAPPDATA``/``USERPROFILE`` at a per-test
    directory, puts the real Node.js first on ``PATH``, resets the server's module state: the review mode, the
    scope pair, the cached ``_PROJECT`` and the change plans ``_PLANS`` (re-assigning a removed name
    would put it back on the module). It installs no user guide.
    """
    model_dir = tmp_path / "model"
    for subdir in layer_directories(required_only=True):
        (model_dir / subdir).mkdir(parents=True, exist_ok=True)

    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = write_project_manifest(
        tmp_path,
        {
            "name": "test-project",
            "schema_version": "1.0",
            "model_root": "model",
            "dist_root": "dist",
            "views_root": "views",
        },
    )

    monkeypatch.setenv("SWCRAFT_MANIFEST", str(manifest_path))

    # The review mode and the scope channel are read at server start into module globals, which
    # `monkeypatch` does not revert: re-read them, or one `elicit` or scoped test would leak
    # into every following one.
    monkeypatch.delenv("SWCRAFT_REVIEW", raising=False)
    _server._configure_review_mode()

    monkeypatch.delenv("SWCRAFT_APPROVED_SCOPE", raising=False)
    monkeypatch.delenv("SWCRAFT_SCOPE_ID", raising=False)
    _server._configure_scope_channel()

    # A home per test: nothing reaches the real `~/.swcraft/reviews`, and under xdist one
    # test's sweep cannot delete another's pending records.
    user_home = os.fspath(tmp_path_factory.mktemp("user-home"))
    for variable in ("HOME", "LOCALAPPDATA", "USERPROFILE"):
        monkeypatch.setenv(variable, user_home)

    # The redirected home hides Node from a version manager's shim.
    if REAL_NODE_DIRECTORY is not None:
        monkeypatch.setenv("PATH", REAL_NODE_DIRECTORY + os.pathsep + os.environ.get("PATH", ""))

    _server._PROJECT = None
    _server._PLANS = PlanBook(ReviewLimit())

    # A test that installs no site gets `guide-missing`, never the checkout's last built payload.
    install_no_site(monkeypatch, tmp_path)
