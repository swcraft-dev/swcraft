"""The scan that keeps a mandatory acceptance free of skips."""

from __future__ import annotations

import ast
from pathlib import Path

import tools_helpers

#: ``pytest.<attr>`` calls that would turn a mandatory acceptance into an optional one.
SKIP_ATTRIBUTES = frozenset({"skip", "skipif", "importorskip"})

#: ``packages/tools/tests/support``, where the plugin and the helper modules live.
SUPPORT_DIR = Path(__file__).resolve().parent


def no_skip_offenders(path: Path) -> list[str]:
    """Every ``pytest.skip``/``skipif``/``importorskip`` in the module at *path*.

    A mandatory acceptance may not contain one: on a machine lacking a prerequisite the proof would
    silently become optional.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        f"{node.attr} (line {node.lineno})"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and node.attr in SKIP_ATTRIBUTES
        and isinstance(node.value, ast.Name)
        and node.value.id == "pytest"
    ]


def acceptance_scan_modules(module_path: Path) -> tuple[Path, ...]:
    """Return the files a mandatory acceptance at *module_path* scans with :func:`no_skip_offenders`.

    They are the acceptance module, the conftest of its own directory, ``tools_plugin.py``, ``tools_helpers.py``,
    the files of :data:`tools_helpers.HELPER_MODULES` and ``fixture_regeneration.py``: every file that holds an
    acceptance's fixtures, hooks and helpers. What it does not reach: the modules those files import
    (``xsd_support`` and ``node_support`` skip on purpose) and scripts loaded by path.
    """
    module_path = module_path.resolve()
    return (
        module_path,
        module_path.parent / "conftest.py",
        SUPPORT_DIR / "tools_plugin.py",
        SUPPORT_DIR / "tools_helpers.py",
        *(SUPPORT_DIR / f"{name}.py" for name in tools_helpers.HELPER_MODULES),
        SUPPORT_DIR / "fixture_regeneration.py",
    )
