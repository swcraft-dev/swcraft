"""The fixtures and hooks of the packages/tools/ test suite, loaded by name in every root that shares them.

``packages/tools/tests``, ``scripts/tests`` and every other root that shares them declare
``pytest_plugins = ["tools_plugin"]`` in their initial conftest, so this module's options, hooks and fixtures exist
in each.
"""

from __future__ import annotations

import functools
import subprocess
import sys
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

# Registers the helper modules for assertion rewriting, so it is imported before the first of them.
import tools_helpers  # noqa: F401

# isort: split
import node_support
import package_patch
import pytest
import scale_model
import xsd_support
import yaml
from copilot_guard_support import (
    UNREACHABLE_JUDGE_SECONDS,
    write_claude_settings,
    write_codex_hook,
    write_kiro_hooks,
)
from fixed_uuids import fixed_uuids  # noqa: F401 - a fixture, found by name
from model_files import write_project_manifest
from process_support import output_text
from repo_paths import REPO_ROOT
from repo_scripts import agent_task_bench_module, workstation_install_module
from scratch_git import git
from single_read_support import reads, single_read_tripwire  # noqa: F401 - fixtures, found by name
from specimen_cache import pinned_specimen_names, warm_specimens
from standalone_project import make_git_repository, scaffold
from swcraft_tools import copilot_guard, guard_model_paths
from toolchain_install import (
    PROJECT_NAME,
    TOOLCHAIN_HOME_DIRNAME,
    install_workstation_archive,
    installed_executable,
    pin_build_platform,
    require_moon,
    require_workstation_archive,
    toolchain_home,
)

#: ``--regenerate-fixtures`` and its hooks, registered wherever this plugin is.
pytest_plugins = ["fixture_regeneration"]


@pytest.fixture(autouse=True)
def _a_fresh_guard_run(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make each guard decision a hook run of its own, as in use.

    The run's bound and model entry index are reset before every :func:`swcraft_tools.copilot_guard.decide` and around
    the test, so many decisions on a slow host never share one run's bound and no patched index or bound outlives the
    test."""
    decide = copilot_guard.decide

    @functools.wraps(decide)
    def a_run_each(*args: Any, **kwargs: Any) -> copilot_guard.Decision:
        guard_model_paths.new_run()
        return decide(*args, **kwargs)

    package_patch.patch_everywhere(monkeypatch, copilot_guard, "decide", a_run_each)
    guard_model_paths.new_run()
    yield
    guard_model_paths.new_run()


def pytest_addoption(parser) -> None:
    """Register ``--require-autosar-xsd`` and ``--skip-node``.

    pytest reads ``pytest_addoption`` only from an initial conftest and the plugins it declares. The skip/fail
    decision lives in ``xsd_support.py`` and ``node_support.py``, because :func:`no_skip_offenders` scans this
    file. The export flags are registered by the conftest of the suites on the machine-local exports.
    """
    parser.addoption(
        "--require-autosar-xsd",
        action="store_true",
        default=False,
        help=(
            "Fail, rather than skip, when a licensed AUTOSAR XSD is missing. "
            "Used by `python scripts/dev.py test-xsd`, the release gate for XSD conformance."
        ),
    )
    parser.addoption(
        "--skip-node",
        action="store_true",
        default=False,
        help=(
            "Skip, rather than fail, the diagram layout tests when no Node.js resolves. "
            "Passed by `python scripts/dev.py --skip-node test`; see node_support.py."
        ),
    )


def pytest_configure(config) -> None:
    xsd_support.set_require_licensed_xsd(bool(config.getoption("--require-autosar-xsd")))
    node_support.set_skip_node(bool(config.getoption("--skip-node")))


def pytest_sessionstart(session) -> None:
    """Warm the specimen cache once per pytest run: every pinned specimen (:func:`warm_specimens`)."""
    warm_specimens(session, pinned_specimen_names())


@pytest.fixture
def mapped_build_host(monkeypatch: pytest.MonkeyPatch) -> str:
    """:func:`pin_build_platform` as a fixture; the token the pinned tag maps to."""
    return pin_build_platform(monkeypatch)


@pytest.fixture(scope="session")
def large_bench(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The agent task benchmark's large bench, with task 10's export, built once per session.

    The ``large-bench`` specimen (held to its pin) plus task 10's export, a writer run over the whole
    bench. Building is the larger half of a reading module's time, so it is built once per pytest
    process. Read-only: a test that changes a file works on its own copy.

    What it does not reach: a module run alone still builds it (the session is the module's), and
    under ``xdist`` each worker that collects a module requesting it builds its own copy.
    """
    bench_module = agent_task_bench_module()
    return bench_module.build_large(tmp_path_factory.mktemp("large") / "bench", with_import=True)


@pytest.fixture(scope="session")
def workstation_archive_unpacked(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The real archive of this version and platform, unpacked once for the session.

    An unpacked root with no ``wheels/PLATFORM.json`` is not a SWCraft archive, so it is refused here
    rather than further on.

    What it does **not** reach: it extracts, it does not verify. The archive's own
    ``SHA256SUMS`` is checked by the ``install.py`` inside it, and
    :func:`require_workstation_archive` stats a filename and never opens the zip.
    """
    root = tmp_path_factory.mktemp("workstation-archive")
    with zipfile.ZipFile(require_workstation_archive()) as archive:
        archive.extractall(root)
    install = workstation_install_module()
    platform_stamp = root / install.WHEELS_DIRNAME / install.PLATFORM_FILENAME
    assert platform_stamp.is_file(), f"the unpacked archive holds no {platform_stamp}"
    return root


@pytest.fixture(scope="session")
def archive_install(tmp_path_factory: pytest.TempPathFactory, workstation_archive_unpacked: Path) -> Path:
    """The real workstation archive, unpacked and installed **once per session** into a temporary home.

    Returns the installed home; the argv is :func:`install_workstation_archive`'s. Shared because
    installing is ~84 wheels of work: every consumer reads it or repairs it (reinstalling the same
    archive leaves the same installation), and a case that destroys an installation builds its own.
    It is **not** evidence about Windows.
    """
    home = tmp_path_factory.getbasetemp() / TOOLCHAIN_HOME_DIRNAME
    completed = install_workstation_archive(workstation_archive_unpacked, home)
    executable = installed_executable(home, "swcraft")
    assert executable.is_file(), f"the installer wrote no {executable}\n{output_text(completed)}"
    return home


@pytest.fixture(scope="session")
def workstation_installation(archive_install: Path) -> Path:
    """The home of :func:`archive_install` -- the installation the ``moon`` builds run against."""
    return archive_install


@pytest.fixture(scope="session")
def swcraft_tools_wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One freshly built ``swcraft-tools`` wheel, shared by every guard that needs one.

    Built rather than read from ``dist/python/``, where a wheel may predate the sources. Building may use
    the network; every assertion reads local files only. Shared so the guards that compare package
    data against it read the same artifact. Only ``artifact``-marked tests request it.
    """
    outdir = tmp_path_factory.mktemp("swcraft-tools-wheel")
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(outdir), str(REPO_ROOT / "packages" / "tools")],
        cwd=str(REPO_ROOT),
        check=True,
    )
    wheels = sorted(outdir.glob("swcraft_tools-*.whl"), key=lambda path: path.as_posix())
    assert len(wheels) == 1, f"expected exactly one swcraft-tools wheel, found: {[wheel.name for wheel in wheels]}"
    return wheels[0]


@pytest.fixture(scope="module")
def architecture_project(tmp_path_factory, workstation_installation: Path) -> Path:
    """A scaffolded, git-backed standalone project -- built once, reused.

    Every case reseeds the model itself, so cases stay independent; the scaffold and the installation
    are shared. The assertion keeps the two derivations of the toolchain home in agreement.
    """
    require_moon()
    project = tmp_path_factory.mktemp(PROJECT_NAME).resolve()
    assert REPO_ROOT not in project.parents, f"{project} is inside the SWCraft checkout"
    assert toolchain_home(project).resolve() == workstation_installation.resolve(), (
        f"{toolchain_home(project)} is not the installed home {workstation_installation}"
    )
    scaffold(project)
    make_git_repository(project)
    return project


@pytest.fixture
def editing_vector_project(tmp_path):
    """Build a seeded editing-protocol baseline project, by vector name.

    Returns:
        A callable taking a vector's stable ``name`` and returning the project
        root (the directory holding ``swcraft.yaml``).
    """
    # Imported on use: it loads a test module and jsonschema, which no other root that loads this plugin needs.
    import editing_vector_fixtures

    def build(vector_name: str) -> Path:
        return editing_vector_fixtures.build_fixture(tmp_path / "project", vector_name)

    return build


@pytest.fixture
def git_repo(tmp_path):
    """A scratch git repo at tmp_path, model root model/, holding one committed SWC SwcOne."""
    git("init", cwd=tmp_path)
    model_root = tmp_path / "model"
    swc_dir = model_root / "swc"
    swc_dir.mkdir(parents=True, exist_ok=True)
    (swc_dir / "SwcOne.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "SwcOne",
                "type": "application",
                "description": "test swc",
                "handle_termination_and_restart": "no_support",
            },
            default_flow_style=False,
            sort_keys=False,
        ),
        encoding="utf-8",
        newline="\n",
    )
    git("add", "-A", cwd=tmp_path)
    git("commit", "-m", "initial commit", cwd=tmp_path)
    return tmp_path, model_root


# ---------------------------------------------------------------------------
# The wide model — one model big enough that a per-element cost is visible
# ---------------------------------------------------------------------------
#
# The builder is `scale_model.py`, a plain module, because the mcp suite needs the
# SAME model and a fixture cannot cross a project boundary.


@pytest.fixture
def wide_model(tmp_path: Path) -> Path:
    """A model root holding ``WIDE_SWCS`` wide components and ``WIDE_CONNECTORS`` connectors."""
    return scale_model.build_wide_model(tmp_path)


@pytest.fixture(autouse=True)
def _copilot_guard_isolation(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate every ``test_copilot_guard_*`` test: no inherited ``CLAUDE_PROJECT_DIR``, no reachable judge deadline.

    A Claude Code session sets ``CLAUDE_PROJECT_DIR``; a test that needs one sets it itself. An over-deadline
    judgement denies, so a loaded host would turn an allow into a deny, and would stop a growth test's larger run
    early and flatter its ratio; a deadline test names its own. Keyed on the module's name, so a new guard module
    is isolated without an import. What this does not reach: a child process
    keeps the shipped deadline (``packages/mcp/mcp_tests/functional``'s ``guard --host codex`` runs assert an allow and
    can flip; ``test_the_console_script_answers_without_importing_cli`` asserts a deny, so it cannot).
    """
    if not request.module.__name__.startswith("test_copilot_guard_"):
        return
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    package_patch.patch_everywhere(monkeypatch, copilot_guard, "_JUDGE_SECONDS", UNREACHABLE_JUDGE_SECONDS)


@pytest.fixture
def project_dir(tmp_path: Path) -> Path:
    """A project directory with a manifest, a model file and a file outside the model."""
    root = tmp_path / "proj"
    write_project_manifest(root)
    (root / "model" / "swc").mkdir(parents=True)
    (root / "model" / "swc" / "Engine.yaml").write_text("name: Engine\n", encoding="utf-8", newline="\n")
    (root / "notes.md").write_text("notes\n", encoding="utf-8", newline="\n")
    return root


@pytest.fixture
def codex_dir(project_dir: Path) -> Path:
    """:func:`project_dir` with the Codex hook file, so the Codex dialect guards it."""
    write_codex_hook(project_dir)
    (project_dir / "notes").mkdir()
    return project_dir


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch) -> Path:
    """A SWCraft home of the test's own, outside the project, never the developer's.

    The hand-off directory is ``<it>/.swcraft/reviews`` (``<it>/SWCraft/reviews`` on Windows)."""
    home = tmp_path / "user-home"
    home.mkdir()
    for variable in ("HOME", "LOCALAPPDATA", "USERPROFILE"):
        monkeypatch.setenv(variable, str(home))
    return home


@pytest.fixture
def claude_dir(project_dir: Path, user_home: Path) -> Path:
    """:func:`project_dir` with Claude Code's project settings file, so the Claude dialect guards it."""
    write_claude_settings(project_dir)
    (project_dir / "notes").mkdir()
    (project_dir / "sub").mkdir()
    return project_dir


@pytest.fixture
def elsewhere(tmp_path: Path) -> Path:
    """A folder in no project."""
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    return folder


@pytest.fixture
def kiro_dir(project_dir: Path, user_home: Path, elsewhere: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """:func:`project_dir` with a Kiro hook folder, so the Kiro dialect guards it.

    The process's working directory is in no project (a test that needs the hook's own anchor in the project moves it
    there)."""
    write_kiro_hooks(project_dir)
    (project_dir / "notes").mkdir()
    monkeypatch.chdir(elsewhere)
    return project_dir
