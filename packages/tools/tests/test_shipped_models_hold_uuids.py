"""Every model SWCraft ships or scaffolds holds the UUIDs its kinds carry.

The oracle is the warning ``identity.missing-uuid`` itself: it walks the contract's ``uuid`` declarations, not the
``swcraft uuid assign`` walk that wrote the values, so a place one path misses still warns. What this does not
reach: a model no case below names.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from fixed_uuids import UUID_KEY_LINE, without_uuid_lines
from repo_paths import REPO_ROOT
from specimen_cache import copy_specimen, pinned_specimen_names
from swcraft_tools.cli import main
from swcraft_tools.diagnostics import Subject
from swcraft_tools.validator import check_cross_layer_consistency

MISSING = "identity.missing-uuid"

#: The scaffolded root composition, relative to the project directory.
ROOT_COMPOSITION = "model/compositions/Root.yaml"


def _missing_uuid_subjects(model_root: Path) -> list[tuple[Subject, ...]]:
    """Return the subjects of every ``identity.missing-uuid`` finding over *model_root*."""
    result = check_cross_layer_consistency(model_root)
    return [record.subjects for record in (*result.records, *result.warnings) if record.rule == MISSING]


def _scaffold(tmp_path: Path, *argv: str) -> Path:
    """Return the model root of a project ``swcraft init`` scaffolds with *argv* under *tmp_path*."""
    target = tmp_path / "project"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("sys.argv", ["swcraft", "init", str(target), *argv])
        main()
    return target / "model"


#: The committed fixture trees given their UUIDs, by their path below ``packages/tools/tests/fixtures/``: the trees
#: ``swcraft uuid assign`` commits on, the agent bench among them, and the partial layer sets whose values a run on a
#: minimally completed copy minted. The trees left without UUIDs (broken on purpose, or never loaded as one model)
#: are not cases.
FIXTURE_TREES = (
    "access_forms/model",
    "access_points/model",
    "agent-bench/bench/model",
    "compatible_interfaces/model",
    "component_exchange/model",
    "compositions/model",
    "contracts/requirements-interchange/output/model/model",
    "data_description/model",
    "data_events/model",
    "diagram_collisions/model",
    "diagrams/model",
    "exclusive_areas/model",
    "init_values/model",
    "inter_runnable_variables/model",
    "interface_compatibility/model",
    "operation_events/model",
    "showcase/model",
)

#: The committed model trees left without UUIDs, each with its reason: ``swcraft uuid assign`` refuses them, since
#: each is broken on purpose or is no model, and a value typed by hand is not the product's. Their tests see the
#: warning the model really raises.
LEFT_WITHOUT_UUIDS = {
    "packages/tools/tests/fixtures/editor_schema/accepted_but_invalid": "per-file elements the model refuses",
    "packages/tools/tests/fixtures/editor_schema/valid": "per-file schema fixtures, never loaded as one model",
    "packages/tools/tests/fixtures/handle_termination_and_restart/model": "a component without termination handling",
    "packages/tools/tests/fixtures/hardware/model": "resource budgets broken on purpose",
    "packages/tools/tests/fixtures/recorded_oracles/impact_model": "a frozen oracle over a model with errors",
    "packages/tools/tests/fixtures/safety/model": "partitions below their safety level, on purpose",
    "packages/tools/tests/fixtures/unknown_key_oracle/model": "one element per kind, not a model",
    "vscode_extension/src/fixtures/trace/model": "not a buildable model; no command runs on it",
    "vscode_extension/src/test/fixtures/model": "no gate loads it as a model",
}

FIXTURES = REPO_ROOT / "packages" / "tools" / "tests" / "fixtures"

#: An element file of a layer carrying ``uuid``, its model root in the first group.
_ELEMENT_FILE = re.compile(r"(.+)/(?:swc/[^/]+|interfaces|compositions|connectors|data_types/[a-z_]+)/[^/]+\.ya?ml")

#: The specimen whose ``check-model`` is too long for the fast gate; its fill is the same step as every other's, and
#: ``test_agent_task_bench_large.py`` reads it.
LARGE_SPECIMEN = "large-bench"

#: The small specimens, as the cache serves them (their UUIDs written by the generator).
SMALL_SPECIMENS = tuple(name for name in pinned_specimen_names() if name != LARGE_SPECIMEN)

#: Each shipped or scaffolded model, by a name, with the call that returns its model root.
CASES: dict[str, Callable[[Path], Path]] = {
    "examples/basic": lambda tmp_path: REPO_ROOT / "examples" / "basic" / "model",
    **{f"fixtures/{tree}": (lambda tmp_path, tree=tree: FIXTURES / tree) for tree in FIXTURE_TREES},
    **{
        f"specimen {name}": (lambda tmp_path, name=name: copy_specimen(name, tmp_path / name) / "model")
        for name in SMALL_SPECIMENS
    },
    "init": lambda tmp_path: _scaffold(tmp_path),
    "init --integration moon": lambda tmp_path: _scaffold(tmp_path, "--integration", "moon"),
    "init --integration moon --client claude": lambda tmp_path: _scaffold(
        tmp_path, "--integration", "moon", "--client", "claude"
    ),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_model_raises_no_missing_uuid_finding(case: str, tmp_path: Path) -> None:
    assert _missing_uuid_subjects(CASES[case](tmp_path)) == []


def test_the_oracle_sees_a_scaffolded_root_composition_without_its_uuid(tmp_path: Path) -> None:
    """The cases above are not empty answers: the same reading reports the root composition once its line goes."""
    model_root = _scaffold(tmp_path)
    root = model_root.parent / ROOT_COMPOSITION
    root.write_text(without_uuid_lines(root.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")

    assert _missing_uuid_subjects(model_root) == [(Subject(layer="compositions", element="Root", path=()),)]


def _fixture_model_roots() -> set[str]:
    """Return every committed fixture tree holding an element file, repository-relative; the bench overlays aside."""
    roots = set()
    for path in FIXTURES.rglob("*.y*ml"):
        relative = path.relative_to(REPO_ROOT).as_posix()
        matched = _ELEMENT_FILE.fullmatch(relative)
        if matched and "/expected/" not in relative:
            roots.add(matched.group(1))
    return roots


def test_every_fixture_tree_is_a_case_or_left_without_uuids_by_name() -> None:
    """A new fixture tree fails here until it is given its UUIDs and named above, or listed with its reason."""
    cases = {f"packages/tools/tests/fixtures/{tree}" for tree in FIXTURE_TREES}
    left = {tree for tree in LEFT_WITHOUT_UUIDS if tree.startswith("packages/")}
    assert not cases & left
    assert _fixture_model_roots() == cases | left


@pytest.mark.parametrize("tree", sorted(LEFT_WITHOUT_UUIDS))
def test_a_tree_left_without_uuids_holds_none(tree: str) -> None:
    files = sorted((REPO_ROOT / tree).rglob("*.y*ml"), key=lambda path: path.as_posix())
    assert files
    assert [path.name for path in files if UUID_KEY_LINE.search(path.read_text(encoding="utf-8"))] == []
