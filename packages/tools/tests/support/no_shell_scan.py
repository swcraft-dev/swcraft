"""The repository scripts' no-shell scans over parsed source, shared by the tests of ``dev.py`` and the builder.

Both scans read the AST, so a module can keep documenting the rule in prose. What they do not reach: a shell
started some way other than a ``shell=`` keyword or an escape hatch called as an attribute (``os.system``), so a
hatch imported by bare name (``from os import system``) is not seen; and any module the caller does not pass.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from pathlib import Path

#: The attribute names of the calls that run a command line through a shell.
SHELL_ESCAPE_HATCHES = frozenset({"system", "popen", "getoutput", "getstatusoutput"})


def parse_modules(paths: Iterable[Path], root: Path) -> list[tuple[str, ast.Module]]:
    """Return each module's *root*-relative POSIX name and its parsed tree."""
    return [
        (path.relative_to(root).as_posix(), ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        for path in paths
    ]


def shell_keyword_offenders(trees: Iterable[tuple[str, ast.Module]], *, strict: bool) -> list[tuple[str, int]]:
    """Return each ``(name, line)`` of a call passing ``shell=``.

    Args:
        trees: The modules' names and parsed trees.
        strict: Refuse every ``shell=`` keyword, ``shell=False`` included; when false, a literal ``shell=False``
            passes.
    """
    return [
        (name, node.lineno)
        for name, tree in trees
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg == "shell"
        and (strict or not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False))
    ]


def shell_escape_hatch_offenders(trees: Iterable[tuple[str, ast.Module]]) -> list[tuple[str, int, str]]:
    """Return each ``(name, line, attribute)`` of a call to one of :data:`SHELL_ESCAPE_HATCHES` as an attribute."""
    return [
        (name, node.lineno, node.func.attr)
        for name, tree in trees
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in SHELL_ESCAPE_HATCHES
    ]
