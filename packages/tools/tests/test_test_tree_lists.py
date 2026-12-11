"""The hand-written lists of test trees name the trees ``dev.py`` runs, so a renamed tree fails here.

Each list is read from its module's syntax tree and compared with the trees of the projects it is meant to cover,
derived from ``dev.py``'s ``TEST_DIRECTORIES``, plus the non-test roots it also names; a subset stays a subset.
What it does not reach: a list not named in :data:`SITES` (``test_quality_ratchet.py`` holds the derived ones), and
the closed modules' lists, which this module's closed half compares with the same reading.
"""

from __future__ import annotations

import ast

import pytest
from repo_paths import REPO_ROOT
from repo_scripts import dev_module

#: The three product projects whose test trees most scans read.
PRODUCT = ("tools", "mcp", "agent")

#: ``(module, list, the projects whose test trees it names, the other roots it names)``.
SITES = (
    ("packages/tools/tests/test_package_facades.py", "TEST_TREES", (*PRODUCT, "specimens", "scripts"), ()),
    ("packages/tools/tests/test_layer_vocabulary_gate.py", "TEST_TREES", PRODUCT, ()),
    ("packages/tools/tests/test_specimen_generator_boundary.py", "SWCRAFT_DRIVER_TREES", PRODUCT, ("scripts",)),
    ("packages/tools/tests/test_specimen_generator_boundary.py", "GENERATOR_DRIVER_TREES", ("specimens",), ()),
    ("scripts/tests/test_specimen_generator.py", "SCANNED_TREES", PRODUCT, ("scripts",)),
    (
        "packages/tools/tests/test_model_contract.py",
        "_IMPORT_SCAN_ROOTS",
        PRODUCT,
        ("packages/tools/src", "packages/mcp/src", "packages/agent/src"),
    ),
)


def listed_trees(relative: str, name: str) -> set[str]:
    """Return the module-level tuple *name* of the module *relative*, read from its syntax tree."""
    tree = ast.parse((REPO_ROOT / relative).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return set(ast.literal_eval(node.value))
    raise AssertionError(f"{relative} assigns no {name}")


def project_trees(projects: tuple[str, ...]) -> set[str]:
    """Return the test trees of *projects*, repository-relative, as ``dev.py`` runs them."""
    dev = dev_module()
    return {
        (dev.project_test_dir(REPO_ROOT, project) / dev.TEST_DIRECTORIES[project]).relative_to(REPO_ROOT).as_posix()
        for project in projects
    }


@pytest.mark.parametrize(("relative", "name", "projects", "others"), SITES, ids=[f"{s[0]}::{s[1]}" for s in SITES])
def test_the_list_names_its_projects_test_trees(
    relative: str, name: str, projects: tuple[str, ...], others: tuple[str, ...]
) -> None:
    assert listed_trees(relative, name) == project_trees(projects) | set(others)
