"""The import boundaries of Apply and of the modules around it.

Each rule is a pure function over a parsed module, checked against the real modules and shown to **fire**
against a synthetic offender -- a guard never seen to fail proves nothing.

**The rules:**

- ``trace_terms.py`` imports nothing from ``swcraft_tools``: the leaf of the import's report;
- ``trace_apply.py`` imports none of ``editing``, ``allocation`` or ``scipy``;
- ``requirements_import.py`` imports ``trace_terms`` and not ``trace_apply``;
- the leaves ``link_identity.py`` and ``strict_json.py``, the store ``requirement_links.py`` and its parts
  ``requirement_link_parts.py`` import none of ``writer``, ``editing``, ``allocation``, ``scipy`` or ``trace_apply``.

**The edges.** ``trace_address`` is a stdlib leaf. ``trace_apply`` imports two private names of
``requirements_import`` (``create_staging``, ``visible``). The last test witnesses that ``generate arxml`` and
``validate`` over ``examples/basic`` load neither Apply, the links store, its parts nor its leaves.

**What these do not reach:** an import spelled through ``importlib`` or ``__import__`` with a computed name
(the raw-text check refuses the two names outright), and a forbidden import in these modules' closure.

**The change report:** ``change_report.py`` reads exactly one private name of another module,
``writer.arxml_generation.document._build_document`` (by a ``from`` import or off an imported module), and imports
``writer.diagrams.change``; ``change_report_render.py`` imports no ``writer`` module. The CLI imports both
inside ``change-report``'s command, which keeps them off the ARXML path. What this does not reach: an import's closure.
"""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from swcraft_tools import (
    change_report,
    change_report_render,
    link_identity,
    requirement_link_parts,
    requirement_links,
    requirements_import,
    strict_json,
    trace_address,
    trace_apply,
    trace_terms,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

#: Apply, the two leaves, the links store and its parts and the terms leaf, by the name the rules use.
TRACE_MODULES = {
    "link_identity": Path(link_identity.__file__),
    "requirement_link_parts": Path(requirement_link_parts.__file__),
    "requirement_links": Path(requirement_links.__file__),
    "strict_json": Path(strict_json.__file__),
    "trace_apply": Path(trace_apply.__file__),
    "trace_terms": Path(trace_terms.__file__),
}
REQUIREMENTS_IMPORT = Path(requirements_import.__file__)

#: The change report's two modules.
CHANGE_REPORT_MODULES = {
    "change_report": Path(change_report.__file__),
    "change_report_render": Path(change_report_render.__file__),
}
ARXML_GENERATION = "swcraft_tools.writer.arxml_generation"
ARXML_GENERATION_DOCUMENT = f"{ARXML_GENERATION}.document"
DIAGRAMS_CHANGE = "swcraft_tools.writer.diagrams.change"
BUILD_REPORT = "swcraft_tools.build_report"

WRITER = "swcraft_tools.writer"
WRITER_ELEMENTS = "swcraft_tools.writer.elements"
EDITING = "swcraft_tools.editing"
ALLOCATION = "swcraft_tools.allocation"
SCIPY = "scipy"
TRACE_ADDRESS = "swcraft_tools.trace_address"
TRACE_APPLY = "swcraft_tools.trace_apply"
TRACE_TERMS = "swcraft_tools.trace_terms"
REQUIREMENTS_IMPORT_MODULE = "swcraft_tools.requirements_import"

#: What a leaf of the links never imports.
KEPT_LEAF_FORBIDDEN = (WRITER, EDITING, ALLOCATION, SCIPY, TRACE_APPLY)

#: Each module's forbidden roots: a name equal to a root or beneath it is refused.
FORBIDDEN: dict[str, tuple[str, ...]] = {
    "link_identity": KEPT_LEAF_FORBIDDEN,
    "requirement_link_parts": KEPT_LEAF_FORBIDDEN,
    "requirement_links": KEPT_LEAF_FORBIDDEN,
    "strict_json": KEPT_LEAF_FORBIDDEN,
    "trace_terms": ("swcraft_tools",),
    "trace_apply": (EDITING, ALLOCATION, SCIPY),
}


def _module_names(node: ast.Import | ast.ImportFrom) -> set[str]:
    """The module names one import statement names, a relative one spelled from the package."""
    if isinstance(node, ast.Import):
        return {alias.name for alias in node.names}
    base = node.module or ""
    if node.level:
        base = f"swcraft_tools.{base}" if base else "swcraft_tools"
    return {base, *(f"{base}.{alias.name}" for alias in node.names)}


def imported_modules(tree: ast.Module) -> set[str]:
    """Every module name *tree* imports, anywhere in it."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            names |= _module_names(node)
    return names


def top_level_imports(tree: ast.Module) -> set[str]:
    """The module names *tree* imports at module level (the imports that run when it is loaded)."""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            names |= _module_names(node)
    return names


def _within(name: str, root: str) -> bool:
    return name == root or name.startswith(f"{root}.")


def forbidden_imports(tree: ast.Module, roots: tuple[str, ...]) -> list[str]:
    """The imported names *roots* forbid, sorted."""
    return sorted(name for name in imported_modules(tree) if any(_within(name, root) for root in roots))


def names_imported_from(tree: ast.Module, module: str) -> set[str]:
    """The names a ``from <module> import ...`` statement of *tree* takes, anywhere in it."""
    return {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == module and not node.level
        for alias in node.names
    }


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


# ---------------------------------------------------------------------------
# The rules on the real modules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("module", sorted(FORBIDDEN))
def test_no_trace_module_imports_a_forbidden_one(module: str) -> None:
    assert forbidden_imports(_tree(TRACE_MODULES[module]), FORBIDDEN[module]) == []


@pytest.mark.parametrize("module", sorted(TRACE_MODULES))
def test_no_dynamic_import_is_spelled(module: str) -> None:
    text = TRACE_MODULES[module].read_text(encoding="utf-8")
    assert "importlib" not in text and "__import__" not in text


def test_apply_edits_the_text_and_imports_no_element_writer() -> None:
    """Apply inserts the satisfies lines into the file's text: no writer serializes a file."""
    imports = top_level_imports(_tree(TRACE_MODULES["trace_apply"]))
    assert WRITER_ELEMENTS not in imports and "swcraft_tools.trace_satisfies_text" in imports


def test_apply_takes_the_staging_directory_from_the_requirements_import() -> None:
    """The one edge from Apply into the import: two private names, the staging directory and its visibility rule."""
    assert names_imported_from(_tree(TRACE_MODULES["trace_apply"]), REQUIREMENTS_IMPORT_MODULE) == {
        "create_staging",
        "visible",
    }


def test_the_requirements_import_reaches_the_terms_and_not_apply() -> None:
    names = imported_modules(_tree(REQUIREMENTS_IMPORT))
    assert TRACE_TERMS in names
    assert [name for name in sorted(names) if _within(name, TRACE_APPLY)] == []


def test_the_address_is_a_stdlib_leaf_apply_and_the_store_take_at_their_top() -> None:
    address = _tree(Path(trace_address.__file__))
    assert forbidden_imports(address, ("swcraft_tools",)) == []
    assert TRACE_ADDRESS in top_level_imports(_tree(TRACE_MODULES["trace_apply"]))
    assert TRACE_ADDRESS in top_level_imports(_tree(TRACE_MODULES["requirement_links"]))


# ---------------------------------------------------------------------------
# Each rule fired on a synthetic offender
# ---------------------------------------------------------------------------

OFFENDER = ast.parse(
    "from swcraft_tools import allocation\n"
    "from .writer.elements import element_to_dict\n"
    "import scipy.optimize\n"
    "from swcraft_tools.editing import engine\n"
    "import os\n"
    "def later():\n"
    "    from swcraft_tools import trace_apply\n"
)


def test_the_leaf_rule_fires_on_any_package_import() -> None:
    offender = ast.parse("import re\nfrom swcraft_tools._version import __version__\n")
    assert forbidden_imports(offender, FORBIDDEN["trace_terms"]) == [
        "swcraft_tools._version",
        "swcraft_tools._version.__version__",
    ]


def test_the_kept_leaf_rule_fires_on_an_offender_even_inside_a_function() -> None:
    assert forbidden_imports(OFFENDER, KEPT_LEAF_FORBIDDEN) == [
        "scipy.optimize",
        "swcraft_tools.allocation",
        "swcraft_tools.editing",
        "swcraft_tools.editing.engine",
        "swcraft_tools.trace_apply",
        "swcraft_tools.writer.elements",
        "swcraft_tools.writer.elements.element_to_dict",
    ]


def test_the_apply_rule_fires_on_an_offender_and_lets_the_writer_through() -> None:
    offender = ast.parse(
        "from swcraft_tools.writer.elements import element_to_dict\n"
        "from swcraft_tools.editing import engine\n"
        "import scipy\n"
        "from swcraft_tools import allocation\n"
    )
    assert forbidden_imports(offender, FORBIDDEN["trace_apply"]) == [
        "scipy",
        "swcraft_tools.allocation",
        "swcraft_tools.editing",
        "swcraft_tools.editing.engine",
    ]
    assert WRITER_ELEMENTS in top_level_imports(offender)
    assert WRITER_ELEMENTS not in top_level_imports(
        ast.parse("def later():\n    from swcraft_tools.writer import elements\n")
    )


def test_the_staging_edge_check_fires_on_a_wider_import() -> None:
    offender = ast.parse(
        "from swcraft_tools.requirements_import import create_staging, visible, plan_requirements_import\n"
    )
    assert names_imported_from(offender, REQUIREMENTS_IMPORT_MODULE) == {
        "create_staging",
        "visible",
        "plan_requirements_import",
    }


def test_the_top_level_check_fires_on_a_top_level_import_and_not_on_a_deferred_one() -> None:
    inverted = ast.parse("def later():\n    from swcraft_tools.trace_apply import ApplyPlan\n")
    assert any(_within(name, TRACE_APPLY) for name in imported_modules(inverted))
    assert not any(_within(name, TRACE_APPLY) for name in top_level_imports(inverted))
    top = ast.parse("from swcraft_tools import trace_address\n")
    assert TRACE_ADDRESS in top_level_imports(top)
    assert forbidden_imports(ast.parse("from swcraft_tools.trace import parse_link\n"), ("swcraft_tools",)) == [
        "swcraft_tools.trace",
        "swcraft_tools.trace.parse_link",
    ]


# ---------------------------------------------------------------------------
# The change report's one private name
# ---------------------------------------------------------------------------


def private_names_taken(tree: ast.Module) -> set[tuple[str, str]]:
    """``(module, name)`` for every private name a ``from swcraft_tools... import _name`` of *tree* takes."""
    return {
        (node.module, alias.name)
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and not node.level
        and node.module is not None
        and _within(node.module, "swcraft_tools")
        for alias in node.names
        if alias.name.startswith("_") and not alias.name.startswith("__")
    }


def _dotted(node: ast.expr) -> str | None:
    """``a.b.c`` for a chain of attribute reads on a name, else ``None``."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base is not None else None
    return None


def private_names_read(tree: ast.Module) -> set[tuple[str, str]]:
    """:func:`private_names_taken`, plus every ``(module, name)`` *tree* reads off a ``swcraft_tools`` module.

    A ``module._name`` read counts through a name an import binds (``from``, or ``import ... as``), or spelled out in
    full (``swcraft_tools.x.y._name`` after a plain ``import swcraft_tools.x.y``)."""
    bound: dict[str, str] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.ImportFrom)
            and not node.level
            and node.module
            and _within(node.module, "swcraft_tools")
        ):
            bound.update({alias.asname or alias.name: f"{node.module}.{alias.name}" for alias in node.names})
        elif isinstance(node, ast.Import):
            bound.update(
                {
                    alias.asname: alias.name
                    for alias in node.names
                    if alias.asname and _within(alias.name, "swcraft_tools")
                }
            )
    read: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Attribute) and node.attr.startswith("_") and not node.attr.startswith("__")):
            continue
        if isinstance(node.value, ast.Name) and node.value.id in bound:
            read.add((bound[node.value.id], node.attr))
        elif (owner := _dotted(node.value)) is not None and _within(owner, "swcraft_tools"):
            read.add((owner, node.attr))
    return private_names_taken(tree) | read


def test_the_change_report_reads_one_private_name_of_another_module() -> None:
    report = _tree(CHANGE_REPORT_MODULES["change_report"])
    assert private_names_read(report) == {(ARXML_GENERATION_DOCUMENT, "_build_document")}
    assert private_names_read(_tree(CHANGE_REPORT_MODULES["change_report_render"])) == set()
    assert {ARXML_GENERATION, DIAGRAMS_CHANGE} <= imported_modules(report)


def test_the_change_report_renderer_imports_no_writer() -> None:
    assert forbidden_imports(_tree(CHANGE_REPORT_MODULES["change_report_render"]), (WRITER,)) == []


@pytest.mark.parametrize("module", sorted(CHANGE_REPORT_MODULES))
def test_no_dynamic_import_is_spelled_in_the_change_report(module: str) -> None:
    text = CHANGE_REPORT_MODULES[module].read_text(encoding="utf-8")
    assert "importlib" not in text and "__import__" not in text


def test_the_private_name_check_fires_on_a_second_name_and_a_top_level_import() -> None:
    offender = ast.parse(
        "from swcraft_tools.writer.arxml_generation.document import _build_document\n"
        "from swcraft_tools.differ import _render_key, __all__\n"
        "from lxml import _private\n"
    )
    assert private_names_taken(offender) == {
        (ARXML_GENERATION_DOCUMENT, "_build_document"),
        ("swcraft_tools.differ", "_render_key"),
    }
    assert ARXML_GENERATION_DOCUMENT in top_level_imports(offender)


def test_the_private_name_check_fires_on_a_read_off_an_imported_module() -> None:
    offender = ast.parse(
        "from swcraft_tools.writer.arxml_generation import document\n"
        "import swcraft_tools.differ as differ\n"
        "import swcraft_tools.impact\n"
        "import numpy as np\n"
        "document._build_document(root)\n"
        "differ._render_key(key)\n"
        "swcraft_tools.impact._walk(model)\n"
        "np._private\n"
        "local._private\n"
    )
    assert private_names_read(offender) == {
        (ARXML_GENERATION_DOCUMENT, "_build_document"),
        ("swcraft_tools.differ", "_render_key"),
        ("swcraft_tools.impact", "_walk"),
    }


# ---------------------------------------------------------------------------
# The consequence on the ARXML path
# ---------------------------------------------------------------------------


def test_the_arxml_path_loads_neither_apply_nor_the_links_modules(tmp_path: Path) -> None:
    """``generate arxml`` and ``validate`` load none of the link modules.

    They load neither Apply, the links store, its parts and its two leaves, the change report's two modules nor the
    diagram module it calls.

    ``trace_terms`` is loaded (``cli/import_commands.py`` imports ``requirements_import`` at module level) and
    brings nothing else along. Only ``validate --report`` loads the build report.
    """
    project = tmp_path / "basic"
    shutil.copytree(REPO_ROOT / "examples" / "basic", project, ignore=shutil.ignore_patterns("dist", "views"))
    manifest = str(project / "swcraft.yaml")
    names = sorted(
        [
            *(f"swcraft_tools.{name}" for name in TRACE_MODULES if name != "trace_terms"),
            *(f"swcraft_tools.{name}" for name in CHANGE_REPORT_MODULES),
            DIAGRAMS_CHANGE,
            BUILD_REPORT,
        ]
    )
    probe = (
        "import json, sys\n"
        "from swcraft_tools.cli import main\n"
        "sys.argv = ['swcraft', *sys.argv[1:]]\n"
        "code = 0\n"
        "try:\n"
        "    main()\n"
        "except SystemExit as exc:\n"
        "    code = exc.code or 0\n"
        f"names = {names!r}\n"
        "print('EXIT-CODE ' + str(code))\n"
        "print('LOADED ' + json.dumps(sorted(name for name in names if name in sys.modules)))\n"
    )
    runs = (
        (["generate", "arxml", "--project", manifest], []),
        (["validate", "--project", manifest], []),
        (["validate", "--project", manifest, "--report"], [BUILD_REPORT]),
    )
    for argv, loaded in runs:
        completed = subprocess.run(
            [sys.executable, "-c", probe, *argv], capture_output=True, text=True, encoding="utf-8", timeout=300
        )
        lines = completed.stdout.splitlines()
        assert "EXIT-CODE 0" in lines, completed.stderr
        assert f"LOADED {json.dumps(loaded)}" in lines, completed.stdout
