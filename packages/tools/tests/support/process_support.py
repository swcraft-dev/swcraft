"""Subprocess runs with captured output."""

from __future__ import annotations

import subprocess
from collections.abc import Iterable
from pathlib import Path


def run_captured(
    argv: Iterable[object],
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    """Run *argv* with output captured, never raising on a non-zero exit.

    *timeout* is opt-in: callers run real builds, and a default ceiling would turn a slow host red. A
    caller running something that could fail to return passes one; ``subprocess.TimeoutExpired`` is
    then the failure.
    """
    return subprocess.run(
        [str(part) for part in argv],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        encoding="utf-8",
    )


def output_text(completed: subprocess.CompletedProcess) -> str:
    """Both streams, for a message assertion that does not care which one carried it."""
    return f"{completed.stdout}\n{completed.stderr}"
