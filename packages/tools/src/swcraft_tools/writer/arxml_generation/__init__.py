"""ARXML generation: builds an :class:`~swcraft_tools.writer.arxml_xml.ArxmlDocument` from model_root and saves it.

Re-exports ``build_workspace()`` (the single-argument seam ``writer/__init__.py`` exports), ``generate_arxml()``
and its CLI shim (``swcraft-generate-arxml``), all defined in ``document``, and the names modules outside the
package import. The AUTOSAR version enters at ``generate_arxml()``.

**No emitter branches on the version, and none should without a schema reason.** For the element subset SWCraft
emits, 4.3.0 output differs from 4.2.2 output only in the ``xsi:schemaLocation`` filename token, so the version is
consumed by ``ArxmlDocument``'s root attributes alone.

The package's modules, in layer order (a module imports only those listed before it):

- ``naming``: the generated name forms, the package placement and the name checks;
- ``data_types``: the data-type order, checks and emitters;
- ``init_values``: the init-value refusals, value specifications and init constants;
- ``interfaces``: the interface emitters;
- ``components``: the component and everything it holds;
- ``model_checks``: the model-wide refusals before emission;
- ``compositions``: the composition emitters;
- ``document``: the document's assembly and the entry points.

This facade only re-exports, so a name is patched on the module that looks it up, never here.
"""

from __future__ import annotations

from swcraft_tools.writer.arxml_generation.components import com_spec_value
from swcraft_tools.writer.arxml_generation.data_types import composite_dependencies, topological_sort_data_types
from swcraft_tools.writer.arxml_generation.document import (
    build_workspace,
    generate_arxml,
    generate_arxml_cli,
    generate_component_arxml,
)
from swcraft_tools.writer.arxml_generation.interfaces import argument_array_typed
from swcraft_tools.writer.arxml_generation.naming import (
    ACCESS_LIST_PREFIXES,
    BUDGET_SUFFIX,
    CALL_POINT_PREFIX,
    COM_SPEC_SILENT_VALUES,
    COMPOSITION_SWC_TAG,
    COMPU_METHOD_SUFFIX,
    COMPU_SUFFIX,
    DATA_EVENT_PREFIX,
    IMPLEMENTATION_SUFFIX,
    INIT_CONSTANT_ADDED_LENGTH,
    INIT_CONSTANT_SUFFIX,
    INIT_EVENT_PREFIX,
    INTERNAL_BEHAVIOR_SUFFIX,
    OPERATION_EVENT_PREFIX,
    RANGE_SUFFIX,
    READ_ACCESS_PREFIX,
    READ_VARIABLE_PREFIX,
    RESERVED_DATA_TYPE_FORM_RULES,
    RESERVED_DATA_TYPE_RULES,
    RESULT_POINT_PREFIX,
    RETURNS_EVENT_PREFIX,
    SERVER_QUEUE_LENGTH,
    SW_CALIBRATION_ACCESS_LITERALS,
    SW_IMPL_POLICY_LITERALS,
    TIMING_EVENT_PREFIX,
    TIMING_SUFFIX,
    UNIT_SUFFIX,
    VARIABLE_ACCESS_LIST_PREFIXES,
    WRITE_ACCESS_PREFIX,
    WRITE_VARIABLE_PREFIX,
    access_point_added_length,
    access_point_name,
    emits_swc_timing,
    event_element,
    generated_data_type_forms,
    generates_kind_form,
    init_constant_name,
    resolve_type_ref,
    runnable_access_entries,
)

__all__ = [
    "ACCESS_LIST_PREFIXES",
    "BUDGET_SUFFIX",
    "CALL_POINT_PREFIX",
    "COMPOSITION_SWC_TAG",
    "COMPU_METHOD_SUFFIX",
    "COMPU_SUFFIX",
    "COM_SPEC_SILENT_VALUES",
    "DATA_EVENT_PREFIX",
    "IMPLEMENTATION_SUFFIX",
    "INIT_CONSTANT_ADDED_LENGTH",
    "INIT_CONSTANT_SUFFIX",
    "INIT_EVENT_PREFIX",
    "INTERNAL_BEHAVIOR_SUFFIX",
    "OPERATION_EVENT_PREFIX",
    "RANGE_SUFFIX",
    "READ_ACCESS_PREFIX",
    "READ_VARIABLE_PREFIX",
    "RESERVED_DATA_TYPE_FORM_RULES",
    "RESERVED_DATA_TYPE_RULES",
    "RESULT_POINT_PREFIX",
    "RETURNS_EVENT_PREFIX",
    "SERVER_QUEUE_LENGTH",
    "SW_CALIBRATION_ACCESS_LITERALS",
    "SW_IMPL_POLICY_LITERALS",
    "TIMING_EVENT_PREFIX",
    "TIMING_SUFFIX",
    "UNIT_SUFFIX",
    "VARIABLE_ACCESS_LIST_PREFIXES",
    "WRITE_ACCESS_PREFIX",
    "WRITE_VARIABLE_PREFIX",
    "access_point_added_length",
    "access_point_name",
    "argument_array_typed",
    "build_workspace",
    "com_spec_value",
    "composite_dependencies",
    "emits_swc_timing",
    "event_element",
    "generate_arxml",
    "generate_arxml_cli",
    "generate_component_arxml",
    "generated_data_type_forms",
    "generates_kind_form",
    "init_constant_name",
    "resolve_type_ref",
    "runnable_access_entries",
    "topological_sort_data_types",
]
