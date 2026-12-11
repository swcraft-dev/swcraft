"""The copies of the load-by-path body stay one body.

A script cannot import the tests' ``repo_scripts``, nor an open script a closed one, so the body is copied; this test
compares the copies' syntax trees with the parameter names and the directory each resolves against made uniform.
What it does not reach: which directory a copy resolves against, and the closed copy, which this module's closed
half compares with the same reading.
"""

from __future__ import annotations

import ast
from pathlib import Path

from repo_paths import REPO_ROOT

#: ``(file, function, the name of the directory it resolves against)``: the open copies, the tests' first.
OPEN_COPIES = (
    ("packages/tools/tests/support/repo_scripts.py", "load_repo_script", "REPO_ROOT"),
    ("scripts/measure_forms.py", "_script", "SCRIPTS"),
    ("scripts/scripts_parity_vector.py", "_script", "REPO_ROOT"),
)


class _Uniform(ast.NodeTransformer):
    """Rename the parameters to their position and the base directory to ``BASE``."""

    def __init__(self, names: dict[str, str]) -> None:
        self.names = names

    def visit_Name(self, node: ast.Name) -> ast.Name:
        return ast.Name(id=self.names.get(node.id, node.id), ctx=node.ctx)


def loader_body(relative: str, function: str, base: str) -> str:
    """Return *function*'s body in *relative*, docstring dropped, parameters and *base* made uniform, as AST text."""
    tree = ast.parse((REPO_ROOT / relative).read_text(encoding="utf-8"))
    found = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == function)
    names = {argument.arg: f"_argument{index}" for index, argument in enumerate(found.args.args)}
    names[base] = "BASE"
    body = found.body[1:] if ast.get_docstring(found) is not None else found.body
    return "\n".join(ast.dump(_Uniform(names).visit(statement)) for statement in body)


def test_the_open_copies_are_one_body() -> None:
    bodies = {relative: loader_body(relative, function, base) for relative, function, base in OPEN_COPIES}
    first = bodies[OPEN_COPIES[0][0]]
    assert first.count("spec_from_file_location") == 1, "the reading found no loader body"
    assert [relative for relative, body in bodies.items() if body != first] == []


def test_a_changed_copy_is_seen(tmp_path: Path) -> None:
    relative, function, base = OPEN_COPIES[0]
    source = (REPO_ROOT / relative).read_text(encoding="utf-8")
    changed = source.replace("sys.modules.pop(name, None)", "sys.modules.pop(name)", 1)
    assert changed != source
    copy = tmp_path / "changed.py"
    copy.write_text(changed, encoding="utf-8", newline="\n")
    assert loader_body(copy.as_posix(), function, base) != loader_body(relative, function, base)
