"""The model writers and generators: element files, ARXML, ``needs.json``, diagrams and the trace page.

This package re-exports the public writer and generator API, so callers resolve names through
``swcraft_tools.writer``. It re-exports no underscore-prefixed name.

Internal dependency graph (each module depends only on the ones to its left; no cycles)::

    composition_structure -> arxml_generation -> write_checks -> elements
    needs_export (no internal deps)
    diagrams (no internal deps)
    trace_page (no internal deps)

- ``write_checks`` -- the checks a write runs before it touches a file, with ``ReservedNameError``.
- ``composition_structure`` -- the member-graph cycle and external-stub refusals.
- ``arxml_generation`` -- ``build_workspace()`` and ``generate_arxml()``, emitting into ``arxml_xml``.
- ``elements`` -- ``write_element()``/``remove_element()``; it depends on nothing in ``swcraft_tools.editing``.
- ``needs_export`` -- ``generate_needs()``, split into ``build_needs_json()`` and ``write_needs_json()``.
- ``diagrams`` -- ``generate_diagrams()``, the UML/SysML views laid out by ELK.
- ``trace_page`` -- ``generate_trace_page()``, the traceability page. Not re-exported: its callers import the
  submodule, the CLI only on its ``generate trace`` branch, so the CLI's other commands do not load it.
"""

from .arxml_generation import (
    build_workspace,
    generate_arxml,
    generate_arxml_cli,
)
from .diagrams import DiagramGenerationError, DiagramLayoutError, DiagramsResult, generate_diagrams
from .elements import remove_element, write_element
from .needs_export import (
    NeedsExportRefused,
    build_needs_json,
    generate_needs,
    remove_previous_needs_json,
    write_needs_json,
)

__all__ = [
    "DiagramGenerationError",
    "DiagramLayoutError",
    "DiagramsResult",
    "NeedsExportRefused",
    "build_needs_json",
    "build_workspace",
    "generate_arxml",
    "generate_arxml_cli",
    "generate_diagrams",
    "generate_needs",
    "remove_element",
    "remove_previous_needs_json",
    "write_element",
    "write_needs_json",
]
