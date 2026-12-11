"""The fixture regenerators under ``scripts/`` start outside pytest and write nothing when asked for help or refused.

Each entry point is started as a user starts it: a fresh interpreter, a scratch working directory, no
``PYTHONPATH`` and no bytecode written, with ``--help`` or with arguments it refuses. Exit 0 shows its import closure
resolves without any pytest configuration, exit 2 that a usage error starts nothing; the tracked files under the
trees the regenerators write, and under ``scripts/``, keep their size and modification time.

What this does not reach: a regeneration itself, which rewrites fixtures and is held by the byte comparisons of the
tests that load each module; a write outside the watched trees or to an untracked file; and a tracked file another
process changes during the start, which fails the case.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from process_support import run_captured
from repo_paths import REPO_ROOT

#: The regenerators' entry points, by stem under ``scripts/``.
ENTRY_POINTS = ("diagram_goldens", "panel_fixtures", "scripts_parity_vector")

#: Where the regenerators write, and where they live.
WATCHED = (
    REPO_ROOT / "packages" / "tools" / "tests",
    REPO_ROOT / "vscode_extension" / "src" / "fixtures",
    REPO_ROOT / "scripts",
)


def _watched_files() -> dict[str, tuple[int, int] | None]:
    """Return each tracked watched file's size and modification time, ``None`` when absent, by POSIX name."""
    scopes = [root.relative_to(REPO_ROOT).as_posix() for root in WATCHED]
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--", *scopes], cwd=REPO_ROOT, capture_output=True, check=True
    ).stdout.decode("utf-8")
    files: dict[str, tuple[int, int] | None] = {}
    for name in filter(None, listed.split("\0")):
        path = REPO_ROOT / name
        status = path.stat() if path.is_file() else None
        files[name] = None if status is None else (status.st_size, status.st_mtime_ns)
    return files


#: Argument lists each entry point refuses as a usage error: no panel or flag named, or an unknown one.
REFUSED = (
    ("diagram_goldens", ()),
    ("diagram_goldens", ("--bogus",)),
    ("panel_fixtures", ()),
    ("panel_fixtures", ("bogus",)),
    ("scripts_parity_vector", ("bogus",)),
)


def _start(stem: str, arguments: tuple[str, ...], cwd: Path) -> tuple[subprocess.CompletedProcess[str], bool]:
    """Start *stem* with *arguments* outside pytest; return the result and whether the watched files kept still."""
    script = REPO_ROOT / "scripts" / f"{stem}.py"
    environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    assert all(root.is_dir() for root in WATCHED)
    before = _watched_files()
    assert before, "git lists no tracked file under the watched trees"
    result = run_captured([sys.executable, "-B", script, *arguments], cwd, environment, timeout=120)
    return result, _watched_files() == before


@pytest.mark.parametrize("stem", ENTRY_POINTS)
def test_the_entry_point_starts_outside_pytest(stem: str, tmp_path: Path) -> None:
    """``--help`` exits 0 with no pytest path configuration and touches no watched file."""
    result, unchanged = _start(stem, ("--help",), tmp_path)

    assert result.returncode == 0, result.stderr
    assert unchanged


@pytest.mark.parametrize(("stem", "arguments"), REFUSED)
def test_a_usage_error_writes_nothing(stem: str, arguments: tuple[str, ...], tmp_path: Path) -> None:
    """A missing or unknown argument exits 2 before any regeneration starts."""
    result, unchanged = _start(stem, arguments, tmp_path)

    assert result.returncode == 2, result.stderr
    assert "usage:" in result.stderr
    assert unchanged
