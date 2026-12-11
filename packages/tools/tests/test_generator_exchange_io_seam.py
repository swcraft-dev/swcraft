"""The generators, the component exchange, pass D and the import refusal read the model only through the view.

Six modules are scanned whole: the ARXML writer's ``document``, ``model_checks`` and ``compositions``, the
``needs.json`` export, the diagram extractor and the component closure. The other converted functions are
scanned one by one, each as its own source with its module's imports. A call or an import of a layer reader,
of a storage helper, of ``open``, or of a path or ``os`` function that reads, probes or lists the disk fails
the scan. One hit is allowed by name: ``pass_d_findings`` opens a ``single_read`` block, which holds reads
and makes none.

**What it does not reach.** I/O behind a function not on the lists, which by design includes
``export._scan_swc_names``, ``import_._scan_target_files``, ``passes._nearest_names``,
``export._materialize_closure`` and the import's write planning; a name reached by a string; a converted
function called with a path instead of the caller's view, which reads through a new view, still through the
edge but not shared (sharing is proven only for the composers, by their one-view tests); and the laziness,
since the view still reads the disk on first access.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import ModuleType

import pytest
from io_seam import READER_FUNCTIONS, STORAGE_LOADERS, module_functions, storage_reads
from swcraft_tools import tables_for_testing, yaml_load
from swcraft_tools.arxml_import import pipeline
from swcraft_tools.component_exchange import closure, export, import_
from swcraft_tools.editing import passes
from swcraft_tools.writer import needs_export
from swcraft_tools.writer.arxml_generation import compositions, document, model_checks
from swcraft_tools.writer.diagrams import graph

FORBIDDEN: frozenset[str] = READER_FUNCTIONS | STORAGE_LOADERS | module_functions(yaml_load)

WHOLE_MODULES = (document, model_checks, compositions, needs_export, graph, closure)

#: The converted functions of the modules that also hold storage edges of their own, scanned one by one.
BY_FUNCTION: dict[ModuleType, tuple[str, ...]] = {
    tables_for_testing: ("build_test_tables", "_slots", "_source_refs", "generate_test_tables"),
    export: ("validate_component_closure", "export_component", "export_all_components"),
    import_: ("import_component", "plan_component_import", "_read_target"),
    passes: ("pass_d", "pass_d_findings"),
    pipeline: ("_refuse_existing_project",),
}

#: ``(function, hit)`` pairs that are not reads: the block a function opens round its reads.
ALLOWED = frozenset({("pass_d_findings", "calls single_read")})


def _source(module: ModuleType) -> str:
    return Path(module.__file__ or "").read_text(encoding="utf-8")


def _label(module: ModuleType) -> str:
    return module.__name__.removeprefix("swcraft_tools.")


def _function_reads(source: str, function: str, label: str) -> list[str]:
    """Return the forbidden calls of *function* in the module *source*, the allowed ones dropped."""
    found = storage_reads(source, label=f"{label}::{function}", forbidden=FORBIDDEN, function=function)
    return [hit for hit in found if (function, hit.partition(" ")[2]) not in ALLOWED]


def _plant(source: str, function: str, statement: str) -> str:
    """Return *source* with *statement* as the first statement of the top-level *function*, after its docstring."""
    (defined,) = [
        node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == function
    ]
    first = defined.body[1 if ast.get_docstring(defined) is not None else 0]
    lines = source.splitlines(keepends=True)
    lines.insert(first.lineno - 1, " " * first.col_offset + statement + "\n")
    return "".join(lines)


@pytest.mark.parametrize("module", WHOLE_MODULES, ids=_label)
def test_the_module_reads_nothing_outside_the_view(module: ModuleType) -> None:
    found = storage_reads(_source(module), label=_label(module), forbidden=FORBIDDEN)

    assert found == [], "storage read outside the view:\n" + "\n".join(found)


@pytest.mark.parametrize(
    ("module", "function"),
    [(module, function) for module, functions in BY_FUNCTION.items() for function in functions],
    ids=lambda value: value if isinstance(value, str) else _label(value),
)
def test_the_function_reads_nothing_outside_the_view(module: ModuleType, function: str) -> None:
    found = _function_reads(_source(module), function, _label(module))

    assert found == [], "storage read outside the view:\n" + "\n".join(found)


def test_a_read_planted_in_a_whole_module_is_refused() -> None:
    source = _source(graph) + "\n\ndef _planted(root):\n    return read_tasks(root)\n"

    assert [hit.partition(" ")[2] for hit in storage_reads(source, label="graph", forbidden=FORBIDDEN)] == [
        "calls read_tasks"
    ]


@pytest.mark.parametrize(
    "planted",
    [
        "listing = stored_element_files(model_root, 'swc')",
        "present = Path(model_root).exists()",
        "text = load_yaml_document('a: 1')",
    ],
)
def test_a_read_planted_in_a_scanned_function_is_refused(planted: str) -> None:
    planted_source = _plant(_source(pipeline), "_refuse_existing_project", planted)

    assert len(_function_reads(planted_source, "_refuse_existing_project", "pipeline")) == 1


def test_the_allowed_block_is_allowed_in_its_one_function_alone() -> None:
    planted_source = _plant(_source(passes), "pass_d", "with single_read(): pass")

    assert [hit.partition(" ")[2] for hit in _function_reads(planted_source, "pass_d", "passes")] == [
        "calls single_read"
    ]


def test_a_second_read_beside_the_allowed_block_is_refused() -> None:
    planted_source = _plant(_source(passes), "pass_d_findings", "load_layer(model_root, 'swc')")

    assert [hit.partition(" ")[2] for hit in _function_reads(planted_source, "pass_d_findings", "passes")] == [
        "calls load_layer"
    ]
