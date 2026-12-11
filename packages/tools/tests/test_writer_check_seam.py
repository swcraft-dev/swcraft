"""The writer's checks read the model only through the view.

A **check** refuses a write by what the model holds and writes nothing. This scan, on the seam helper
``io_seam.storage_reads`` with the validator seam's forbidden set (``yaml_load`` allowed: parsing text taken from
``view.stored_text`` is no storage read), asserts two things:

1. ``writer/write_checks.py`` makes no storage read anywhere;
2. the checks (``write_checks``' three, every name guard of ``elements._NAME_GUARDS`` and its dispatcher) make none
   in their bodies.

**What it does not reach.** What ``storage_reads`` does not reach (its module docstring); a read through a helper
of another module whose name is not forbidden; a call by ``getattr``.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import ModuleType

import pytest
from io_seam import READER_FUNCTIONS, STORAGE_LOADERS, storage_reads
from swcraft_tools.writer import elements, write_checks

#: The validator seam's set: the layer readers, the storage modules' public functions and ``open``, and the three
#: analyses whose pure cores a check calls instead.
FORBIDDEN: frozenset[str] = (
    READER_FUNCTIONS | STORAGE_LOADERS | {"analyze_resource_budgets", "identities_for", "satisfying_elements"}
)

#: The checks, by module; ``elements``' row is every name guard ``_NAME_GUARDS`` dispatches to and the dispatcher.
CHECKS: dict[ModuleType, tuple[str, ...]] = {
    write_checks: ("check_reserved_swc_name", "check_reserved_data_type_name", "check_interface_init_constants"),
    elements: (
        *sorted({guard.__name__ for guard in elements._NAME_GUARDS.values()}),
        "_check_emitted_short_names",
    ),
}


def _source(module: ModuleType) -> str:
    return Path(module.__file__ or "").read_text(encoding="utf-8")


def _reads(source: str, *, function: str | None = None) -> list[str]:
    return storage_reads(source, label="module.py", forbidden=FORBIDDEN, function=function)


def test_write_checks_makes_no_storage_read() -> None:
    found = _reads(_source(write_checks))

    assert found == [], "storage read in write_checks:\n" + "\n".join(found)


@pytest.mark.parametrize(
    ("module", "check"),
    [(module, check) for module, checks in CHECKS.items() for check in checks],
    ids=lambda value: value if isinstance(value, str) else value.__name__.rpartition(".")[2],
)
def test_the_check_reads_only_through_the_view(module: ModuleType, check: str) -> None:
    found = _reads(_source(module), function=check)

    assert found == [], f"storage read in {check}:\n" + "\n".join(found)


def test_a_read_planted_in_write_checks_is_refused() -> None:
    source = _source(write_checks) + "\n\ndef _planted(path):\n    return path.exists()\n"

    assert [entry.partition(" ")[2] for entry in _reads(source)] == ["calls .exists"]


def test_a_read_planted_in_a_name_guard_is_refused_in_function_mode() -> None:
    """Claim 2 bites: a storage read added to one of ``elements``' name guards is reported for that guard alone."""
    guard = CHECKS[elements][0]
    tree = ast.parse(_source(elements))
    (function,) = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == guard]
    function.body.insert(0, ast.parse("model_root.exists()").body[0])
    planted = ast.unparse(tree)

    assert [entry.partition(" ")[2] for entry in _reads(planted, function=guard)] == ["calls .exists"]
    assert _reads(_source(elements), function=guard) == []
