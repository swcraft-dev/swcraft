"""The functional tree's projects copied from the specimens, and the helpers of its gate tests.

The gate tests run a nested pytest (:func:`run_diagnosed`) and read ``scripts/dev.py``'s literals
(:func:`dev_assignment`).

``LARGE_BENCH_SPECIMEN`` is read as this module's attribute by every reader, so a test patches it here.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest
from repo_paths import REPO_ROOT, TEMPLATE_ROOT
from repo_scripts import specimen_generator_module
from specimen_cache import copy_specimen, specimen_passport
from swcraft_tools.copilot_guard import CODEX_HOOK_FILE
from swcraft_tools.passport import compute_passport

from mcp_tests.functional.harness import LARGE_BENCH, FunctionalProject
from mcp_tests.functional.scenario_locator import ScenarioLocator

#: The template's Codex hook file, copied into every project: ``swcraft guard --host codex`` guards
#: only a directory holding both ``swcraft.yaml`` and this file.
TEMPLATE_CODEX_HOOK = TEMPLATE_ROOT / CODEX_HOOK_FILE


def dev_assignment(name: str) -> object:
    """The literal ``scripts/dev.py`` assigns to *name*, read by ``ast`` (the script is not imported)."""
    tree = ast.parse((REPO_ROOT / "scripts" / "dev.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and [getattr(target, "id", None) for target in node.targets] == [name]:
            return ast.literal_eval(node.value)
    raise AssertionError(f"scripts/dev.py assigns no {name}")


#: How a test (never the stage) starts a nested pytest: every 80 s every thread's stack goes to a
#: duplicate of fd 2 taken before ``--capture=fd`` replaces it, also at the session's end, which
#: pytest's ``faulthandler_timeout`` does not cover. A dump could name a real path, so only tests on
#: sentinel data use it.
_HANG_PROBE = (
    "import faulthandler, os, sys\n"
    "faulthandler.dump_traceback_later(80, repeat=True, file=os.fdopen(os.dup(2), 'w'))\n"
    "import pytest\n"
    "sys.exit(pytest.main(sys.argv[1:]))\n"
)


def diagnosed_pytest(pytest_args: list[str], basetemp: Path) -> list[str]:
    """The argv of a nested pytest of *pytest_args*, under the hang probe, in its own *basetemp*.

    ``--basetemp`` keeps the child off the shared ``pytest-of-<user>`` root, where on Windows its
    end-of-session cleanup hung beside the outer run.
    """
    return [sys.executable, "-c", _HANG_PROBE, *pytest_args, f"--basetemp={basetemp}"]


def run_diagnosed(argv: list[str], *, cwd: Path, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess[str]:
    """*argv* run like the stage (stdin closed, output captured as UTF-8), a timeout a named failure.

    A child that outlives *timeout* fails the test with the tail of what it wrote, the hang
    probe's dump among it.
    """
    try:
        return subprocess.run(  # noqa: S603 - this interpreter, a test's argv
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as expired:

        def tail(stream: object) -> str:
            text = stream.decode("utf-8", "replace") if isinstance(stream, bytes) else (stream or "")
            return text[-6000:]

        pytest.fail(
            f"the nested run did not end within {timeout} s\n--- stdout ---\n{tail(expired.stdout)}"
            f"\n--- stderr ---\n{tail(expired.stderr)}",
            pytrace=False,
        )


def specimen_project(root: Path, name: str) -> FunctionalProject:
    """A copy of the specimen *name* at *root* (which must not exist), as a scenario's project.

    The template's Codex hook file is copied outside the model directory, so no passport leaf sees it.
    """
    copy_specimen(name, root)
    hook = root / CODEX_HOOK_FILE
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_bytes(TEMPLATE_CODEX_HOOK.read_bytes())
    result = compute_passport(root / "model")
    return FunctionalProject(
        root=root,
        manifest=root / "swcraft.yaml",
        passport=specimen_passport(name),
        locator=ScenarioLocator(result.locator, root / "model"),
    )


#: A module attribute, so a test can stand a small specimen in for the large bench.
LARGE_BENCH_SPECIMEN = LARGE_BENCH


def large_bench_project_at(target: Path) -> FunctionalProject:
    """The ``large-bench`` specimen copied to *target* (which must not exist), its pin checked before any step."""
    generator = specimen_generator_module()
    project = specimen_project(target, LARGE_BENCH_SPECIMEN)
    pinned = generator.load_pins(REPO_ROOT)["specimens"][LARGE_BENCH_SPECIMEN]["model_sha256"]
    found = generator.digest(target / "model")
    if found != pinned:
        pytest.fail(
            f"the large bench's digest is {found}, not the pin's model_sha256 {pinned}: the copy is not the "
            "pinned specimen, so a large-bench scenario would read another model than the one it was written on",
            pytrace=False,
        )
    return project
