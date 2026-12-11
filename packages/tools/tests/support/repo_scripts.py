"""Loaders of the repository's scripts, one module object per script, and the agent task bench."""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path
from types import ModuleType

from repo_paths import REPO_ROOT

# ---------------------------------------------------------------------------
# Repo-root script loading. `scripts/` is not an installable package, so its
# modules are imported by path, and two details are easy to get wrong:
#
#  * the module must be registered in ``sys.modules`` **before** ``exec_module``
#    -- ``dev.py``'s dataclasses resolve their annotations through
#    ``sys.modules[cls.__module__]``, which a bare ``exec_module`` leaves unset;
#  * one script must yield **one** module object across the whole suite,
#    otherwise ``isinstance`` checks and ``monkeypatch.setattr(_DEV, ...)``
#    silently stop meaning the same thing in two different test files.
# ---------------------------------------------------------------------------

DEV_SCRIPT_MODULE = "swcraft_dev_script"

BUILD_ARTIFACTS_MODULE = "swcraft_build_artifacts"

#: Unprefixed: the names ``build_artifacts.py`` imports its two siblings by, so the loaded entry finds them.
ARTIFACT_BASE_MODULE = "artifact_base"
RUNTIME_PAYLOADS_MODULE = "runtime_payloads"

DOWNLOAD_SCHEMA_MODULE = "swcraft_download_autosar_schema"

MEASURE_MCP_SCALE_MODULE = "swcraft_measure_mcp_scale"

MEASURE_FORMS_MODULE = "swcraft_measure_forms"

#: The name ``measure_forms.py`` loads ``scripts/agent_recipes.py`` by, so it and the tests share one module object.
AGENT_RECIPES_MODULE = "swcraft_agent_recipes"

AGENT_TASK_CHECK_MODULE = "swcraft_agent_task_check"

DIAGRAM_GOLDENS_MODULE = "swcraft_diagram_goldens"

PANEL_FIXTURES_MODULE = "swcraft_panel_fixtures"

SCRIPTS_PARITY_VECTOR_MODULE = "swcraft_scripts_parity_vector"

AGENT_TASK_BIND_MODULE = "swcraft_agent_task_bind"

WORKSTATION_INSTALL_MODULE = "swcraft_workstation_install"

PUBLIC_SNAPSHOT_MODULE = "swcraft_public_snapshot"

QUALITY_RATCHET_MODULE = "swcraft_quality_ratchet"

HISTORY_MARKERS_MODULE = "swcraft_history_markers"

#: The name ``specimens.py`` and ``agent_task_bench.py`` load ``scripts/specimen_generator.py`` by, so
#: they and the test trees share one module object and one per-process specimen memo.
SPECIMEN_GENERATOR_MODULE = "swcraft_specimen_generator"

#: ``scripts/specimens.py``'s name: never ``swcraft_specimens``, the generator's package in ``.venv``,
#: which this name would shadow.
SPECIMENS_MODULE = "swcraft_specimens_pin_script"

#: Unprefixed, unlike its neighbours: the name every caller already loads the script by.
AGENT_TASK_BENCH_MODULE = "agent_task_bench"


def load_repo_script(name: str, relative: str) -> ModuleType:
    """Import a repo-root script by path, once per interpreter."""
    # The scripts carry copies of this body, which they cannot import; `test_script_loaders.py` holds them to it.
    cached = sys.modules.get(name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)  # a half-built module would answer every later call
        raise
    return module


def dev_module() -> ModuleType:
    """``scripts/dev.py`` -- the native build contour."""
    return load_repo_script(DEV_SCRIPT_MODULE, "scripts/dev.py")


def quality_ratchet_module() -> ModuleType:
    """``scripts/quality_ratchet.py`` -- ``lint``'s quality ratchets."""
    return load_repo_script(QUALITY_RATCHET_MODULE, "scripts/quality_ratchet.py")


def artifact_base_module() -> ModuleType:
    """``scripts/artifact_base.py`` -- the names the artifact builder and the runtime payloads share."""
    return load_repo_script(ARTIFACT_BASE_MODULE, "scripts/artifact_base.py")


def runtime_payloads_module() -> ModuleType:
    """``scripts/runtime_payloads.py`` -- the runtime payloads, the elkjs payload and the pins' update.

    The leaf it imports is registered under its plain name first, so both share one object.
    """
    artifact_base_module()
    return load_repo_script(RUNTIME_PAYLOADS_MODULE, "scripts/runtime_payloads.py")


def build_artifacts_module() -> ModuleType:
    """``scripts/build_artifacts.py`` -- the local artifact builder.

    Its two siblings are registered under the plain names it imports them by first (the runtime payloads load the
    leaf), so the entry and the tests share one object per module.
    """
    runtime_payloads_module()
    return load_repo_script(BUILD_ARTIFACTS_MODULE, "scripts/build_artifacts.py")


def workstation_install_module() -> ModuleType:
    """``scripts/workstation/install.py`` -- the workstation archive's installer.

    The installer is shipped by copying into the archive, never installed, so it has no import path.
    """
    return load_repo_script(WORKSTATION_INSTALL_MODULE, "scripts/workstation/install.py")


def download_autosar_schema_module() -> ModuleType:
    """``scripts/download_autosar_schema.py`` -- the optional licensed-XSD fetch."""
    return load_repo_script(DOWNLOAD_SCHEMA_MODULE, "scripts/download_autosar_schema.py")


def public_snapshot_module() -> ModuleType:
    """``scripts/public_snapshot.py`` -- the open copy's assembler and its check."""
    return load_repo_script(PUBLIC_SNAPSHOT_MODULE, "scripts/public_snapshot.py")


def history_markers_module() -> ModuleType:
    """``scripts/history_markers.py`` -- the gate on development-record markers in the public files.

    The script imports ``public_snapshot`` under that name, as Python resolves it beside a script it
    runs; the loaded snapshot module is registered under the name first, so both share one object.
    """
    sys.modules.setdefault("public_snapshot", public_snapshot_module())
    return load_repo_script(HISTORY_MARKERS_MODULE, "scripts/history_markers.py")


def agent_task_check_module() -> ModuleType:
    """``scripts/agent_task_check.py`` -- the agent task benchmark's run checker."""
    return load_repo_script(AGENT_TASK_CHECK_MODULE, "scripts/agent_task_check.py")


def agent_task_bind_module() -> ModuleType:
    """``scripts/agent_task_bind.py`` -- the agent task benchmark's any-model set, bound to one model."""
    return load_repo_script(AGENT_TASK_BIND_MODULE, "scripts/agent_task_bind.py")


#: The agent task benchmark's sets: the small set's ``tasks/`` and ``bench/``, and the large set's ``large/``.
AGENT_BENCH = REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / "agent-bench"

#: The agent task benchmark's small bench: seven components, six of them run by a partition. Read in
#: place; a test that writes copies it.
AGENT_TASK_BENCH = AGENT_BENCH / "bench"

#: The small bench's manifest, the ``--project`` / ``project=`` argument a test reading it in place passes.
AGENT_TASK_BENCH_MANIFEST = AGENT_TASK_BENCH / "swcraft.yaml"


def copy_agent_task_bench(directory: Path) -> Path:
    """A copy of :data:`AGENT_TASK_BENCH` at ``directory / "bench"``, its project root returned."""
    target = directory / "bench"
    shutil.copytree(AGENT_TASK_BENCH, target)
    return target


def measure_mcp_scale_module() -> ModuleType:
    """``scripts/measure_mcp_scale.py`` -- the kept MCP scale measurement oracle.

    Its callers live in ``packages/mcp/mcp_tests/``; loading it through :func:`load_repo_script` keeps one
    module object per script.
    """
    return load_repo_script(MEASURE_MCP_SCALE_MODULE, "scripts/measure_mcp_scale.py")


def measure_forms_module() -> ModuleType:
    """``scripts/measure_forms.py`` -- the recipe forms and reference calls, figures only.

    Its callers live in ``packages/mcp/mcp_tests/`` (the script drives an MCP client), loaded from here
    for the reason :func:`measure_mcp_scale_module` gives: one module object per script.
    """
    return load_repo_script(MEASURE_FORMS_MODULE, "scripts/measure_forms.py")


def agent_recipes_module() -> ModuleType:
    """``scripts/agent_recipes.py`` -- the recipe parser: the profile's section and the How-to recipe blocks."""
    return load_repo_script(AGENT_RECIPES_MODULE, "scripts/agent_recipes.py")


def diagram_goldens_module() -> ModuleType:
    """``scripts/diagram_goldens.py`` -- the diagram goldens, recorded layouts and SVG goldens, and their writers."""
    return load_repo_script(DIAGRAM_GOLDENS_MODULE, "scripts/diagram_goldens.py")


def panel_fixtures_module() -> ModuleType:
    """``scripts/panel_fixtures.py`` -- the Impact and Test Tables panels' recorded CLI documents and their writers."""
    return load_repo_script(PANEL_FIXTURES_MODULE, "scripts/panel_fixtures.py")


def scripts_parity_vector_module() -> ModuleType:
    """``scripts/scripts_parity_vector.py`` -- the scripts' parity vector and its writer.

    It loads ``artifact_base`` and the workstation installer under this module's names, so all share one object each.
    """
    return load_repo_script(SCRIPTS_PARITY_VECTOR_MODULE, "scripts/scripts_parity_vector.py")


def specimen_generator_module() -> ModuleType:
    """``scripts/specimen_generator.py`` -- the one place a specimen generator is started."""
    return load_repo_script(SPECIMEN_GENERATOR_MODULE, "scripts/specimen_generator.py")


def specimens_module() -> ModuleType:
    """``scripts/specimens.py`` -- ``pin`` and the leaf comparison ``passport_support.py`` names."""
    return load_repo_script(SPECIMENS_MODULE, "scripts/specimens.py")


def agent_task_bench_module() -> ModuleType:
    """``scripts/agent_task_bench.py`` -- the agent task benchmark, its manifest and its large bench.

    Under the name every caller loads it by (``agent_task_bench``), so all share one module object.
    """
    return load_repo_script(AGENT_TASK_BENCH_MODULE, "scripts/agent_task_bench.py")


def dev_context(repo_root: Path, **overrides):
    """A ``dev.py`` ``Context`` with fake interpreter/npm/moon values, built without touching the filesystem."""
    dev = dev_module()
    defaults = {
        "repo_root": repo_root,
        "python": str(dev.venv_python(repo_root, "posix")),
        "bootstrap_python": "/usr/bin/python3",
        "npm": "/usr/local/bin/npm",
        "has_moon": True,
        "skip_node": False,
        "uv": "/usr/local/bin/uv",
        "uv_version": "uv 0.0.0",
    }
    defaults.update(overrides)
    return dev.Context(**defaults)


def make_venv_marker(repo_root: Path) -> Path:
    """Materialize just enough of a ``.venv`` for ``require_venv_python`` to pass."""
    interpreter = dev_module().venv_python(repo_root)
    interpreter.parent.mkdir(parents=True, exist_ok=True)
    interpreter.write_text("", encoding="utf-8", newline="\n")
    return interpreter
