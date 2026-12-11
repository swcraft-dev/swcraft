"""No module of a test tree imports a ``conftest.py``: a conftest holds fixtures, hooks and their imports only.

The scan reads every ``.py`` file of the open test trees and refuses an import, at any depth of the syntax tree,
that names a module ``conftest`` or ``<package>.conftest`` (``from conftest import``, ``import tests.conftest``,
``from tests import conftest``, ``from .conftest import``). The closed tests are held by the closed half.

What this does not reach: a conftest loaded by path or through ``importlib``, and an import inside a string
that a test writes or runs.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

from repo_paths import REPO_ROOT

#: The open test trees.
TEST_TREES = tuple(
    REPO_ROOT / tree
    for tree in (
        "packages/tools/tests",
        "packages/mcp/mcp_tests",
        "packages/agent/agent_tests",
        "packages/specimens/tests",
        "scripts/tests",
    )
)


def _imported(node: ast.AST) -> Iterator[str]:
    if isinstance(node, ast.Import):
        yield from (alias.name for alias in node.names)
    elif isinstance(node, ast.ImportFrom):
        module = node.module or ""
        yield module
        yield from (f"{module}.{alias.name}".lstrip(".") for alias in node.names)


def conftest_imports(trees: tuple[Path, ...]) -> list[tuple[Path, int, str]]:
    """Return ``(path, line, module)`` for every import of a conftest in the ``.py`` files under *trees*."""
    found = []
    for tree in trees:
        for path in sorted(tree.rglob("*.py"), key=lambda path: path.as_posix()):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=path.as_posix())):
                found.extend(
                    (path, node.lineno, module)
                    for module in _imported(node)
                    if module == "conftest" or module.endswith(".conftest")
                )
    return found


def test_no_test_module_imports_a_conftest() -> None:
    assert all(tree.is_dir() for tree in TEST_TREES)
    offenders = [
        f"{path.relative_to(REPO_ROOT).as_posix()}:{line} {module}"
        for path, line, module in conftest_imports(TEST_TREES)
    ]
    assert offenders == []


def test_the_scan_finds_each_spelling_of_a_conftest_import(tmp_path: Path) -> None:
    (tmp_path / "test_planted.py").write_text(
        "from conftest import a\n"
        "import tests.conftest\n"
        "from tests import conftest\n"
        "from .conftest import b\n"
        "import conftest_helpers\n"
        "\n"
        "def f():\n"
        "    from tests.functional.conftest import c\n",
        encoding="utf-8",
        newline="\n",
    )
    found = [(line, module) for _, line, module in conftest_imports((tmp_path,))]
    assert found == [
        (1, "conftest"),
        (2, "tests.conftest"),
        (3, "tests.conftest"),
        (4, "conftest"),
        (8, "tests.functional.conftest"),
    ]
