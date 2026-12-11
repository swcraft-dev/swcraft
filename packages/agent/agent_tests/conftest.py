"""Shared pytest fixtures for swcraft_agent tests."""

import functools
import os
import subprocess
from pathlib import Path

# Registers the tools helper modules for assertion rewriting, so it is imported before the first of them.
import tools_helpers  # noqa: F401

# isort: split
import mcp.client.stdio
import pytest
from fixed_uuids import fixed_uuids  # noqa: F401 - a fixture, found by name
from model_files import layer_directories, write_project_manifest

# The real Node.js, found at import, before any fixture redirects the home; in a module of its own, because this
# conftest is held to running `git` alone and the probe runs `node -e`.
from node_on_path import REAL_NODE_DIRECTORY

# The real home, captured at import: the worktree fixture's git reads its global configuration from it.
from real_home import HOME_VARIABLES, REAL_HOME_ENVIRONMENT, REAL_HOME_UNSET
from repo_paths import REPO_ROOT
from scratch_git import NO_AUTO_MAINTENANCE


@pytest.fixture(autouse=True)
def _a_user_home_of_its_own(tmp_path_factory, monkeypatch):
    """Every test, and every server it spawns, gets a SWCraft home of its own.

    A ``panel`` server writes its pending reviews into the user's SWCraft home, so this keeps tests out of the
    developer's real ``~/.swcraft/reviews`` (where an open VS Code window would show them) and xdist workers out
    of each other's.
    """
    user_home = os.fspath(tmp_path_factory.mktemp("user-home"))
    for variable in HOME_VARIABLES:
        monkeypatch.setenv(variable, user_home)

    # The redirected home hides Node from a version manager's shim, so the real binary goes first on PATH.
    if REAL_NODE_DIRECTORY is not None:
        monkeypatch.setenv("PATH", REAL_NODE_DIRECTORY + os.pathsep + os.environ.get("PATH", ""))


@pytest.fixture(autouse=True)
def _server_stderr_goes_to_a_file(tmp_path: Path, monkeypatch):
    """Every ``stdio_client`` spawn in this suite writes the server's stderr to a file.

    The MCP SDK binds ``stdio_client``'s ``errlog`` default to ``sys.stderr`` at import, and ``Popen`` needs its
    ``fileno()``: if the first import lands under ``capsys`` (an in-memory stream), every later spawn on that
    xdist worker fails with ``io.UnsupportedOperation: fileno``. Patching the module attribute reaches both spawn
    sites, which import ``stdio_client`` at call time.

    Not reached: a caller that bound ``stdio_client`` at import time (none does). Not a product defect: outside
    pytest ``sys.stderr`` is a real stream.
    """
    original = mcp.client.stdio.stdio_client
    log = (tmp_path / "mcp-server-stderr.log").open("w", encoding="utf-8", newline="\n")
    monkeypatch.setattr(mcp.client.stdio, "stdio_client", functools.partial(original, errlog=log))
    try:
        yield
    finally:
        log.close()


@pytest.fixture()
def scaffolded_project(tmp_path: Path) -> Path:
    """Create a minimal SWCraft project in tmp_path and return the manifest path.

    Creates the manifest and one directory per non-optional layer, as ``swcraft init`` does, but not its hardware
    elements: the unscoped MCP client tests assert on an empty project. A suite whose change set must commit
    adds :func:`engine_model.commit_on_scaffold`.
    """
    model_dir = tmp_path / "model"
    for subdir in layer_directories(required_only=True):
        (model_dir / subdir).mkdir(parents=True, exist_ok=True)

    (tmp_path / "dist").mkdir(parents=True, exist_ok=True)

    return write_project_manifest(
        tmp_path,
        {
            "name": "agent-test-project",
            "schema_version": "1.0",
            "model_root": "model",
            "dist_root": "dist",
            "views_root": "views",
        },
    )


@pytest.fixture()
def worktree_project(tmp_path: Path):
    """Create a git worktree at tmp_path and return the swcraft.yaml path.

    Uses ``git worktree add <tmp_path> HEAD``, removed with ``--force`` after the test. The worktree needs no
    environment of its own (the build override names the suite's interpreter by absolute path), so teardown
    repairs nothing.

    Both ``git`` calls run without ``GIT_CONFIG_*``: the scenario blanks the credential helper with
    ``GIT_CONFIG_VALUE_0=""``, and on Windows a variable set to ``""`` is deleted, so git would refuse every
    command if teardown ran while that guard is in place. They also run under the real home
    (``REAL_HOME_ENVIRONMENT``, ``REAL_HOME_UNSET``), so git reads the user's global configuration, which on the
    Windows runner carries the ``core.longpaths true`` the deep temp checkout needs.

    Not reached: a git the scenario itself runs (none does), and a global configuration kept elsewhere through
    ``GIT_CONFIG_GLOBAL``, which the strip removes.
    """
    worktree_path = tmp_path / "wt"
    git_env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_CONFIG_")}
    git_env.update(REAL_HOME_ENVIRONMENT)
    for name in REAL_HOME_UNSET:
        git_env.pop(name, None)
    print(f"\n  [slow-test] Creating git worktree at {worktree_path} ...", flush=True)
    # The checkout is not the test's, so its configuration is not written: both commands carry the keys.
    _r = subprocess.run(
        ["git", *NO_AUTO_MAINTENANCE, "worktree", "add", str(worktree_path), "HEAD"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        env=git_env,
    )
    if _r.returncode != 0:
        raise RuntimeError(
            f"git worktree add failed rc={_r.returncode} cwd={REPO_ROOT}\n"
            f"--- stdout ---\n{_r.stdout.decode('utf-8', 'replace')}\n"
            f"--- stderr ---\n{_r.stderr.decode('utf-8', 'replace')}"
        )
    print("  [slow-test] Worktree ready.", flush=True)
    try:
        yield worktree_path / "examples" / "basic" / "swcraft.yaml"
    finally:
        print("\n  [slow-test] Removing git worktree ...", flush=True)
        _r = subprocess.run(
            ["git", *NO_AUTO_MAINTENANCE, "worktree", "remove", "--force", str(worktree_path)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            env=git_env,
        )
        if _r.returncode != 0:
            raise RuntimeError(
                f"git worktree remove failed rc={_r.returncode}\n--- stderr ---\n{_r.stderr.decode('utf-8', 'replace')}"
            )
        print("  [slow-test] Worktree removed.", flush=True)
