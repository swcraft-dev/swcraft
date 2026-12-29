"""The kernel model registry.

**The oracle is frozen, and it is not this code.**
``packages/tools/tests/fixtures/recorded_oracles/registry_tables.json`` holds the six declared
tables of ``editing/registry.py`` as they stood before the kernel's projection existed.
Every assertion below compares the kernel's projection against that file. A
disagreement is a defect in the projection; the fixture is never re-recorded
from the new code (only a description the contract itself rewords is re-recorded,
which keeps the row graded), and its recorder is not committed.

**Where the projection is read from.** ``editing/registry.py`` publishes no table;
the projection lives in the private ``_PRODUCTION_TABLES`` /
``_PRODUCTION_FIELD_ANNOTATIONS`` that :func:`build_registry` falls back to. This
module reads those two deliberately: the frozen file is an oracle for what the
contract projects, and comparing ``build_registry()``'s finished :class:`Registry`
would compare the descriptors and lose the step the oracle protects.

**What "the same table" means for a mapping.** The fixture serializes each dict as a
list of rows, because JSON has no tuple keys. ``KIND_NAMES``, ``KIND_DESCRIPTIONS``
and ``FIELD_ANNOTATIONS`` are compared as ordered lists. ``COLLECTION_SPECS`` is
compared as a mapping: its frozen rows were grouped by hand while the contract
declares each collection in field order, and every reader indexes it by
``(kind, field)``. The registry's layer facts and its injection seam are
``test_model_registry_layers.py``'s.
"""

from __future__ import annotations

import json
from dataclasses import fields
from typing import Any

from model_registry_support import FIELD_ANNOTATIONS
from pydantic import BaseModel
from repo_paths import REPO_ROOT
from swcraft_tools.editing import registry as reg
from swcraft_tools.model_registry import production_registry

FROZEN_TABLES = json.loads(
    (REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / "recorded_oracles" / "registry_tables.json").read_text(
        encoding="utf-8"
    )
)


# ---------------------------------------------------------------------------
# The synthetic layer, bound to a test-local class
# ---------------------------------------------------------------------------
#
# :class:`SyntheticElement` and :func:`merged_registry` live in
# ``packages/tools/tests/support/synthetic_support.py``, shared with
# ``test_model_state.py`` so there is one answer to "what is a synthetic element".


# ---------------------------------------------------------------------------
# Serializers: the projection in the frozen file's own vocabulary
# ---------------------------------------------------------------------------


def _class_path(model: type[BaseModel]) -> str:
    return f"{model.__module__}.{model.__qualname__}"


def _serialize_annotation(annotation: Any) -> dict[str, Any]:
    """One ``LayerSpec.annotation`` as the frozen file records it."""
    metadata = getattr(annotation, "__metadata__", ())
    if metadata:
        discriminator = next(
            (getattr(meta, "discriminator", None) for meta in metadata if getattr(meta, "discriminator", None)),
            None,
        )
        return {
            "form": "discriminated_union",
            "discriminator": discriminator,
            "members": [_class_path(member) for member in annotation.__origin__.__args__],
        }
    return {"form": "class", "discriminator": None, "members": [_class_path(annotation)]}


def _serialize_layer_specs(specs: tuple[reg.LayerSpec, ...]) -> list[dict[str, Any]]:
    return [
        {
            "name": spec.name,
            "annotation": _serialize_annotation(spec.annotation),
            "identity_field": spec.identity_field,
            "snapshot_attribute": spec.snapshot_attribute,
            "storage": {
                "directory": spec.storage.directory,
                "nesting": spec.storage.nesting,
                "file_suffix": spec.storage.file_suffix,
                "filename_from": spec.storage.filename_from,
            },
            "optional": spec.optional,
            "description": spec.description,
            "absent_description": spec.absent_description,
        }
        for spec in specs
    ]


def _serialize_placement_fields(specs: tuple[reg.PlacementFieldSpec, ...]) -> list[dict[str, Any]]:
    return [
        {
            "layer": spec.layer,
            "kind": spec.kind,
            "name": spec.name,
            "type": spec.type,
            "description": spec.description,
        }
        for spec in specs
    ]


def _serialize_kind_names(names: dict[type[BaseModel], str]) -> list[dict[str, str]]:
    return [{"model": _class_path(model), "kind": kind} for model, kind in names.items()]


def _serialize_field_annotations(annotations: dict[tuple[str, str], reg.FieldAnnotation]) -> list[dict[str, Any]]:
    return [
        {
            "kind": kind,
            "field": name,
            "description": annotation.description,
            "unit": annotation.unit,
            "reference": (
                None
                if annotation.reference is None
                else {"layer": annotation.reference.layer, "identity_field": annotation.reference.identity_field}
            ),
            "immutable": annotation.immutable,
        }
        for (kind, name), annotation in annotations.items()
    ]


def _serialize_collection_specs(specs: dict[tuple[str, str], reg.CollectionSpec]) -> list[dict[str, Any]]:
    return [
        {
            "kind": kind,
            "field": name,
            "member_identity": spec.member_identity,
            "identity_field": spec.identity_field,
            "identity_fields": list(spec.identity_fields),
            "description": spec.description,
        }
        for (kind, name), spec in specs.items()
    ]


def _rows_by_key(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(row["kind"], row["field"]): row for row in rows}


#: The shipped contract's projection, named once so that a restructured
#: projection fails this module in one place.
_TABLES = reg._PRODUCTION_TABLES


#: The layers with no row to compare on one side, excluded from every frozen
#: comparison by name on both sides. A replaced layer has no before-state for
#: its successor (``resources`` -> ``hardware``, ``containers`` ->
#: ``compositions``); a removed one (``systems``) has a frozen row and no
#: projected one; an added one (``mapping_sets``, ``units``, ``compu_methods``,
#: ``data_constraints``, and ``base_types`` and ``application_types``, which took
#: kinds out of ``data_types``) has a projected row and no frozen one. The kinds a
#: split layer took stay graded: each was re-recorded in its new position.
#: Every other row of every table is graded;
#: :func:`test_the_frozen_exclusion_is_exactly_the_replaced_layer` asserts these
#: sets against the two contracts.
UNGRADED_LAYERS = frozenset(
    {
        "resources",
        "hardware",
        "containers",
        "compositions",
        "systems",
        "mapping_sets",
        "base_types",
        "application_types",
        "units",
        "compu_methods",
        "data_constraints",
    }
)

#: The kinds of the replaced layers, on both sides of each replacement.
#: ``memory`` is on both sides and a different kind on each (a flat pool with a
#: ``size`` before, a processor's memory now), so naming it hides both.
UNGRADED_KINDS = frozenset(
    {
        "cpu_core",
        "memory",
        "processor",
        "core",
        "container",
        "composition",
        "composition_port",
        "composition_member",
        "delegation",
        "system",
        # The `hardware` layer's fourth kind, hidden with its layer.
        "partition",
    }
)

#: Contract ``7.0.0``'s application type with its member kinds ``conversion`` and
#: ``range``, and the kinds of its ``mapping_sets`` layer. A part of ``ADDED_KINDS``
#: and excluded by every other contract's addition test; no test grades it on its own.
ADDED_KINDS_7_0 = frozenset({"application_type", "conversion", "range", "mapping_set", "map"})

#: Contract ``7.0.0``'s one field on a graded kind: the component's reference to
#: the mapping sets its behaviour maps with.
ADDED_FIELDS_7_0 = frozenset({("swc", "data_type_mappings")})

#: Contract ``7.6.0``'s port hint ``observed_interface``.
ADDED_FIELDS_7_6 = frozenset({("port", "observed_interface")})

#: Contract ``7.7.0``'s runnable ``concurrent``; its member kind is
#: :data:`ADDED_KINDS_7_7`.
ADDED_FIELDS_7_7 = frozenset({("runnable", "concurrent")})

#: Contract ``7.9.0``'s component field, graded positively by
#: :func:`test_the_7_9_0_addition_is_exactly_the_added_row`.
ADDED_FIELDS_7_9 = frozenset({("swc", "handle_termination_and_restart")})

#: Contract ``7.10.0``'s ``description`` on six member kinds the frozen table
#: carries; the seventh, ``implementation_element``'s, is hidden with its kind
#: (:data:`ADDED_KINDS_7_8`). Graded positively by
#: :func:`test_the_7_10_0_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_7_10 = frozenset(
    {
        ("runnable", "description"),
        ("data_element", "description"),
        ("operation", "description"),
        ("argument", "description"),
        ("enum_literal", "description"),
        ("record_field", "description"),
    }
)

#: The same contract's ``package`` on the eight graded kinds of the fifteen
#: emitted directly into a root package; the other seven are hidden with their
#: kind or layer. Graded positively by
#: :func:`test_the_7_10_0_package_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_7_10_PACKAGE = frozenset(
    {
        ("swc", "package"),
        ("sender_receiver", "package"),
        ("client_server", "package"),
        ("base_type", "package"),
        ("value_type", "package"),
        ("enum", "package"),
        ("record", "package"),
        ("array", "package"),
    }
)

#: Contract ``7.11.0``'s fields on graded kinds, each its kind's last field; the
#: port's own ``init`` sits on ``port_com_spec``, one of :data:`ADDED_KINDS_7_11`.
#: Graded positively by :func:`test_the_7_11_0_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_7_11 = frozenset(
    {
        ("sender_receiver", "is_service"),
        ("client_server", "is_service"),
        ("data_element", "sw_impl_policy"),
        ("data_element", "sw_calibration_access"),
        ("port", "com_specs"),
        ("timing_event", "disabled_modes"),
        ("runnable", "symbol"),
    }
)

#: Contract ``8.0.0``'s ``application_type`` on a data element and an argument:
#: exactly one of it and ``type`` is set, and ``type`` keeps its graded row.
#: Graded positively by :func:`test_the_8_0_0_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_8_0 = frozenset({("data_element", "application_type"), ("argument", "application_type")})

#: Contract ``8.0.0``'s ``compu_method_ref`` on the enumeration and the value
#: type; the application type's and the reference type's sit on added kinds.
#: Graded positively by
#: :func:`test_the_8_0_0_elements_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_8_0_ELEMENTS = frozenset({("enum", "compu_method_ref"), ("value_type", "compu_method_ref")})

#: Contract ``8.0.0``'s stated names on graded kinds; the other events' and the
#: access entries' ``name`` sit on :data:`ADDED_KINDS_7_7` and
#: :data:`ADDED_KINDS_3_2`, the stub's two lists on :data:`ADDED_KINDS_7_5`.
#: Graded positively by
#: :func:`test_the_8_0_0_stated_names_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_8_0_NAMES = frozenset({("swc", "behavior_name"), ("timing_event", "name"), ("init_event", "name")})

#: Contract ``9.0.0``'s task ``partition``, in the slot of the retired ``core``
#: (still hidden in :data:`UNGRADED_FIELDS`). Graded positively by
#: :func:`test_the_9_0_0_partition_addition_is_exactly_the_added_row`.
ADDED_FIELDS_9_0 = frozenset({("task", "partition")})

#: Contract ``9.0.0``'s ``instance`` selector beside ``swc`` on a task's runnable
#: entry and a sequence step. Graded positively by
#: :func:`test_the_9_0_0_instance_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_9_0_INSTANCE = frozenset({("task_runnable_ref", "instance"), ("sequence_step", "instance")})

#: A runnable's ``wcet`` and ``wcet_type`` (contract ``10.0.0``).
ADDED_FIELDS_10_0 = frozenset({("runnable", "wcet"), ("runnable", "wcet_type")})

#: Contract ``11.0.0``'s trace links: ``satisfies``, last, on every graded kind
#: that has it, and the requirement's ``version``, ``source`` and
#: ``derived_from``. The other kinds' ``satisfies`` sit on ungraded or added kinds.
#: Graded positively by :func:`test_the_11_0_0_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_11_0 = frozenset(
    {
        ("swc", "satisfies"),
        ("port", "satisfies"),
        ("runnable", "satisfies"),
        ("sender_receiver", "satisfies"),
        ("client_server", "satisfies"),
        ("task", "satisfies"),
        ("requirement", "version"),
        ("requirement", "source"),
        ("requirement", "derived_from"),
    }
)

#: Contract ``11.1.0``'s requirement provenance, ``document``, ``baseline`` and
#: ``revision``, after ``asil``, and ``stub`` after them. Graded positively by
#: :func:`test_the_11_1_0_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_11_1 = frozenset(
    {("requirement", "document"), ("requirement", "baseline"), ("requirement", "revision"), ("requirement", "stub")}
)

#: Contract ``12.1.0``'s component ``variables`` and runnable ``reads_variables``
#: and ``writes_variables``. Graded positively by
#: :func:`test_the_12_1_0_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_12_1 = frozenset({("swc", "variables"), ("runnable", "reads_variables"), ("runnable", "writes_variables")})

#: Contract ``12.2.0``'s component ``exclusive_areas`` and runnable ``can_enter``
#: and ``runs_inside``. Graded positively by
#: :func:`test_the_12_2_0_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_12_2 = frozenset({("swc", "exclusive_areas"), ("runnable", "can_enter"), ("runnable", "runs_inside")})

#: Contract ``12.10.0``'s ``uuid``, the last field of each of the 42 kinds SWCraft writes as an AUTOSAR
#: Identifiable, written out by hand: the projection's expected value may not be read from the document it
#: projects. Graded positively by :func:`test_the_12_10_0_addition_is_exactly_the_added_rows`; every earlier
#: addition's test reads the annotations without these rows (:func:`_annotation_rows_before_12_10`).
UUID_KINDS_12_10 = frozenset(
    {
        "swc",
        "port",
        "runnable",
        "timing_event",
        "init_event",
        "operation_event",
        "data_event",
        "call_returned_event",
        "data_read",
        "data_write",
        "operation_call",
        "variable",
        "variable_read",
        "variable_write",
        "exclusive_area",
        "sender_receiver",
        "client_server",
        "data_element",
        "operation",
        "argument",
        "connector",
        "enum",
        "record",
        "array",
        "application_type",
        "record_field",
        "value_type",
        "reference_type",
        "implementation_record",
        "implementation_array",
        "pointer",
        "implementation_element",
        "base_type",
        "composition",
        "composition_port",
        "composition_member",
        "delegation",
        "mapping_set",
        "unit",
        "texttable",
        "linear",
        "data_constr",
    }
)
ADDED_UUID_PAIRS_12_10 = frozenset((kind, "uuid") for kind in UUID_KINDS_12_10)

#: Contract ``12.11.0``'s ``uuid`` on the task and its entry: model identities with no ARXML implied, each its kind's
#: last field. Graded positively by :func:`test_the_12_11_0_addition_is_exactly_the_added_rows`; the earlier additions'
#: tests read the annotations without these rows too (:func:`_annotation_rows_before_12_10`).
UUID_KINDS_12_11 = frozenset({"task", "task_runnable_ref"})
ADDED_UUID_PAIRS_12_11 = frozenset((kind, "uuid") for kind in UUID_KINDS_12_11)

#: The fields outside the ungraded layers whose declaration changed when
#: ``hardware`` replaced ``resources``: ``task.core`` became a reference to a core
#: by name and a component's memory map keys an identity. Both are
#: ``(kind, field)`` pairs, the key of the frozen field and collection tables.
UNGRADED_FIELDS = frozenset({("task", "core"), ("swc", "memory")})

#: Contract ``3.2.0``'s three access entry kinds. Unlike :data:`UNGRADED_KINDS`, no
#: added set hides a row the frozen table carries;
#: :func:`test_the_frozen_exclusion_is_exactly_the_replaced_layer` asserts that
#: direction, and :func:`test_the_access_additions_are_exactly_the_added_rows`
#: grades what these project.
ADDED_KINDS_3_2 = frozenset({"data_read", "data_write", "operation_call"})

#: Contract ``3.2.0``'s three access lists: pairs on a kind the frozen table carries,
#: so they cannot be hidden one granularity up as the added kinds' own fields are.
ADDED_FIELDS_3_2 = frozenset({("runnable", "reads"), ("runnable", "writes"), ("runnable", "calls")})

#: Contract ``4.0.0``'s fields on graded kinds, with ``compositions``: a connector's
#: and a connector endpoint's ``composition``, and a component's three stub
#: fields. Graded positively by
#: :func:`test_the_compositions_additions_are_exactly_the_added_rows`.
ADDED_FIELDS_4_0 = frozenset(
    {
        ("connector", "composition"),
        ("connector_endpoint", "composition"),
        ("swc", "external"),
        ("swc", "external_ref"),
        ("swc", "external_dest"),
    }
)

#: Contract ``4.4.0``'s safety integrity level on the requirement and on the component.
ADDED_FIELDS_4_4 = frozenset({("swc", "asil"), ("requirement", "asil")})

#: Contract ``4.5.0``'s three more, keyed by a MEMBER kind, as ``FIELD_ANNOTATIONS`` keys every row
#: (``("runnable", "reads")`` above).
ADDED_FIELDS_4_5 = frozenset({("port", "measures"), ("task", "coexistence"), ("data_element", "asil")})

#: Contract ``5.0.0``'s ``reference_type``. Its ``base_type`` and ``value_type``,
#: which replaced ``primitive`` and ``alias`` with the same fields, were
#: re-recorded under the new names and stay graded. Graded positively by
#: :func:`test_the_reference_type_addition_is_exactly_the_added_rows`.
ADDED_KINDS_5_0 = frozenset({"reference_type"})

#: Contract ``7.5.0``'s external stub kinds. Graded positively by
#: :func:`test_the_external_stub_addition_is_exactly_the_added_rows`.
ADDED_KINDS_7_5 = frozenset({"external_interface", "external_type"})

#: Contract ``7.7.0``'s ``operation_event``, the runnable's third event kind.
#: Graded positively by :func:`test_the_operation_event_addition_is_exactly_the_added_rows`.
ADDED_KINDS_7_7 = frozenset({"operation_event"})

#: Contract ``7.8.0``'s three implementation kinds and the member kind
#: ``implementation_element`` of the record's ``elements``. Graded positively by
#: :func:`test_the_implementation_composite_addition_is_exactly_the_added_rows`.
ADDED_KINDS_7_8 = frozenset({"implementation_record", "implementation_array", "pointer", "implementation_element"})

#: Contract ``7.11.0``'s member kinds: ``port_com_spec`` (a port's ``com_specs``)
#: and ``disabled_mode`` (a timing event's ``disabled_modes``). Graded positively
#: by :func:`test_the_7_11_0_addition_is_exactly_the_added_rows`.
ADDED_KINDS_7_11 = frozenset({"port_com_spec", "disabled_mode"})

#: The kinds of contract ``8.0.0``'s three added layers. Graded positively by
#: :func:`test_the_8_0_0_elements_addition_is_exactly_the_added_rows`.
ADDED_KINDS_8_0_ELEMENTS = frozenset({"unit", "texttable", "linear", "table_entry", "data_constr"})

#: Contract ``8.0.0``'s scale limits: the member kinds of a ``linear``'s and a
#: ``conversion``'s ``limits`` and of their bounds. Both ``limits`` fields sit on
#: added kinds, so no field set grows. Graded positively by
#: :func:`test_the_8_0_0_scale_limits_addition_is_exactly_the_added_rows`.
ADDED_KINDS_8_0_LIMITS = frozenset(
    {"linear_limits", "linear_limit_bound", "conversion_limits", "conversion_limit_bound"}
)

#: Contract ``12.1.0``'s inter-runnable ``variable`` and its two access kinds.
#: Graded positively by :func:`test_the_12_1_0_addition_is_exactly_the_added_rows`.
ADDED_KINDS_12_1 = frozenset({"variable", "variable_read", "variable_write"})

#: Contract ``12.2.0``'s ``exclusive_area`` and its two entry kinds. Graded
#: positively by :func:`test_the_12_2_0_addition_is_exactly_the_added_rows`.
ADDED_KINDS_12_2 = frozenset({"exclusive_area", "can_enter_area", "runs_inside_area"})

#: Contract ``12.3.0``'s ``data_event``, the runnable's fourth event kind; it adds
#: no field to a graded kind. Graded positively by
#: :func:`test_the_12_3_0_addition_is_exactly_the_added_rows`.
ADDED_KINDS_12_3 = frozenset({"data_event"})

#: Contract ``12.7.0``'s ``call_returned_event``, the runnable's fifth event kind;
#: the fields it adds sit on added kinds. Graded positively by
#: :func:`test_the_12_7_0_addition_is_exactly_the_added_rows`.
ADDED_KINDS_12_7 = frozenset({"call_returned_event"})

#: Every kind the oracle never carried: no before-state, so excluded by name on
#: the projected side only.
ADDED_KINDS = (
    ADDED_KINDS_3_2
    | ADDED_KINDS_5_0
    | ADDED_KINDS_7_0
    | ADDED_KINDS_7_5
    | ADDED_KINDS_7_7
    | ADDED_KINDS_7_8
    | ADDED_KINDS_7_11
    | ADDED_KINDS_8_0_ELEMENTS
    | ADDED_KINDS_8_0_LIMITS
    | ADDED_KINDS_12_1
    | ADDED_KINDS_12_2
    | ADDED_KINDS_12_3
    | ADDED_KINDS_12_7
)

#: Contract ``12.12.0``'s requirement ``delivered`` and ``import_source``, after ``stub``. Graded positively by
#: :func:`test_the_12_12_0_addition_is_exactly_the_added_rows`.
ADDED_FIELDS_12_12 = frozenset({("requirement", "delivered"), ("requirement", "import_source")})

#: The ``uuid`` pairs on the graded kinds the frozen table carries; elsewhere a kind set hides them already.
ADDED_FIELDS_12_10 = frozenset(pair for pair in ADDED_UUID_PAIRS_12_10 if pair[0] not in ADDED_KINDS | UNGRADED_KINDS)

#: The task's and its entry's ``uuid`` pairs (both kinds are graded).
ADDED_FIELDS_12_11 = frozenset(pair for pair in ADDED_UUID_PAIRS_12_11 if pair[0] not in ADDED_KINDS | UNGRADED_KINDS)

#: Every ``(kind, field)`` pair hidden from the two field-keyed comparisons, in
#: one name: the pairs whose rows really disagree and the pairs the oracle never
#: carried. :func:`test_the_frozen_exclusion_is_exactly_the_replaced_layer`
#: derives this whole union from the two documents.
HIDDEN_FIELDS = (
    UNGRADED_FIELDS
    | ADDED_FIELDS_3_2
    | ADDED_FIELDS_4_0
    | ADDED_FIELDS_4_4
    | ADDED_FIELDS_4_5
    | ADDED_FIELDS_7_0
    | ADDED_FIELDS_7_6
    | ADDED_FIELDS_7_7
    | ADDED_FIELDS_7_9
    | ADDED_FIELDS_7_10
    | ADDED_FIELDS_7_10_PACKAGE
    | ADDED_FIELDS_7_11
    | ADDED_FIELDS_8_0
    | ADDED_FIELDS_8_0_ELEMENTS
    | ADDED_FIELDS_8_0_NAMES
    | ADDED_FIELDS_9_0
    | ADDED_FIELDS_9_0_INSTANCE
    | ADDED_FIELDS_10_0
    | ADDED_FIELDS_11_0
    | ADDED_FIELDS_11_1
    | ADDED_FIELDS_12_1
    | ADDED_FIELDS_12_2
    | ADDED_FIELDS_12_10
    | ADDED_FIELDS_12_11
    | ADDED_FIELDS_12_12
)


def _graded_layer_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row["name"] not in UNGRADED_LAYERS]


def _graded_kind_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row["kind"] not in UNGRADED_KINDS | ADDED_KINDS]


def _graded_field_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if row["kind"] not in UNGRADED_KINDS | ADDED_KINDS and (row["kind"], row["field"]) not in HIDDEN_FIELDS
    ]


def _annotation_rows_before_12_10() -> dict[tuple[str, str], dict[str, Any]]:
    """The projected field annotations by ``(kind, field)``, without the rows 12.10.0 and every later contract add."""
    rows = _rows_by_key(_serialize_field_annotations(FIELD_ANNOTATIONS))
    later = ADDED_UUID_PAIRS_12_10 | ADDED_UUID_PAIRS_12_11 | ADDED_FIELDS_12_12
    return {key: row for key, row in rows.items() if key not in later}


# ---------------------------------------------------------------------------
# The six tables, against the frozen oracle
# ---------------------------------------------------------------------------


def test_the_projected_layer_specs_are_the_frozen_table() -> None:
    """Every layer fact, ``optional`` and ``absent_description`` included, is the frozen table's.

    A projection that dropped either would leave the ``discover`` response's
    absent-layer prose with nothing behind it.
    """
    assert _graded_layer_rows(_serialize_layer_specs(_TABLES.layer_specs)) == _graded_layer_rows(
        FROZEN_TABLES["LAYER_SPECS"]
    )


def test_the_projected_kind_names_are_the_frozen_table_in_order() -> None:
    """Class -> kind name, in the contract's order, which the discovery vectors publish a layer's kinds in."""
    assert _graded_kind_rows(_serialize_kind_names(_TABLES.kind_names)) == _graded_kind_rows(
        FROZEN_TABLES["KIND_NAMES"]
    )


def test_the_projected_placement_fields_are_the_frozen_table() -> None:
    assert _serialize_placement_fields(_TABLES.placement_fields) == FROZEN_TABLES["PLACEMENT_FIELDS"]


def test_the_projected_kind_descriptions_are_the_frozen_table() -> None:
    """Every kind's description, compared as an ordered list of items, which a bare ``dict == dict`` is not.

    A re-recorded row is a compared row; hiding it in :data:`UNGRADED_KINDS` would not be.
    """
    hidden = UNGRADED_KINDS | ADDED_KINDS
    projected = [item for item in _TABLES.kind_descriptions.items() if item[0] not in hidden]
    frozen = [item for item in FROZEN_TABLES["KIND_DESCRIPTIONS"].items() if item[0] not in hidden]
    assert projected == frozen


def test_the_projected_field_annotations_are_the_frozen_table() -> None:
    """Description, unit, reference and immutability override match the frozen table.

    The projection writes an override only where the contract's declared
    ``immutable`` disagrees with what ``_is_immutable`` derives, so an invented
    override shows up as an extra row;
    :func:`test_the_one_immutability_override_is_the_base_types_kind_literal` counts
    them over the whole projection.
    """
    assert _graded_field_rows(_serialize_field_annotations(FIELD_ANNOTATIONS)) == _graded_field_rows(
        FROZEN_TABLES["FIELD_ANNOTATIONS"]
    )


def test_the_one_immutability_override_is_the_base_types_kind_literal() -> None:
    """The one override is ``base_type.kind``.

    Its layer declares no discriminator, so ``_is_immutable`` derives ``kind``
    mutable, while the contract keeps it ``immutable: true``: a one-value literal no
    update can change. Counted over the whole projection, because an override on an
    ungraded (say, hardware) field sits in the rows the scoped comparison skips.
    """
    overriding = [
        (kind, field) for (kind, field), annotation in FIELD_ANNOTATIONS.items() if annotation.immutable is not None
    ]
    assert overriding == [("base_type", "kind")], (
        f"a field's declared immutability disagrees with the derivation: {overriding}"
    )


def test_the_projected_collection_specs_are_the_frozen_rows() -> None:
    """The collections match the frozen rows as a mapping (see the module docstring).

    Both counts are asserted, so a collection cannot arrive unnoticed behind the
    exclusion.
    """
    projected = _rows_by_key(_graded_field_rows(_serialize_collection_specs(_TABLES.collection_specs)))
    frozen = _rows_by_key(_graded_field_rows(FROZEN_TABLES["COLLECTION_SPECS"]))
    assert projected == frozen
    # The graded collections: the frozen rows outside the hidden kinds and fields.
    assert len(projected) == len(frozen) == 10
    # Every collection the contract declares; an added collection moves it.
    assert len(_TABLES.collection_specs) == 48


def _fields_the_frozen_tables_disagree_about() -> frozenset[tuple[str, str]]:
    """Every ``(kind, field)`` whose frozen and projected rows differ, in either field-keyed table.

    This is what :data:`HIDDEN_FIELDS` must equal. It does not reach a pair whose
    kind is in :data:`UNGRADED_KINDS` or :data:`ADDED_KINDS`: those rows are excluded
    by the kind sets, which the caller derives from the two contracts.
    """
    disagreements: set[tuple[str, str]] = set()
    for projected_rows, frozen_rows in (
        (_serialize_field_annotations(FIELD_ANNOTATIONS), FROZEN_TABLES["FIELD_ANNOTATIONS"]),
        (_serialize_collection_specs(_TABLES.collection_specs), FROZEN_TABLES["COLLECTION_SPECS"]),
    ):
        projected = _rows_by_key(projected_rows)
        frozen = _rows_by_key(frozen_rows)
        for key in set(projected) | set(frozen):
            if key[0] in UNGRADED_KINDS | ADDED_KINDS:
                continue
            if projected.get(key) != frozen.get(key):
                disagreements.add(key)
    return frozenset(disagreements)


def test_the_frozen_exclusion_is_exactly_the_replaced_layer() -> None:
    """The ungraded and added sets are read off the two documents rather than trusted.

    A filter nothing checks grows, and every row it hides stops being graded silently.
    """
    frozen_layers = {row["name"] for row in FROZEN_TABLES["LAYER_SPECS"]}
    shipped_layers = {layer.name for layer in production_registry().layers}
    assert frozen_layers ^ shipped_layers == UNGRADED_LAYERS

    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    shipped_kinds = set(production_registry().kinds)
    # ``memory`` is the one kind name both contracts declare with two meanings, so
    # the symmetric difference cannot find it.
    assert (frozen_kinds ^ shipped_kinds) | {"memory"} == UNGRADED_KINDS | ADDED_KINDS
    # An added kind is on the shipped side only. ``base_type`` and ``value_type``
    # (once ``primitive`` and ``alias``) are on neither side: their rows were
    # re-recorded under the new names and stay graded.
    for added in (
        ADDED_KINDS_3_2,
        ADDED_KINDS_5_0,
        ADDED_KINDS_7_5,
        ADDED_KINDS_7_7,
        ADDED_KINDS_7_11,
        ADDED_KINDS_8_0_ELEMENTS,
        ADDED_KINDS_8_0_LIMITS,
        ADDED_KINDS_12_1,
        ADDED_KINDS_12_2,
        ADDED_KINDS_12_3,
        ADDED_KINDS_12_7,
    ):
        assert added.isdisjoint(frozen_kinds) and added <= shipped_kinds
        assert added.isdisjoint(UNGRADED_KINDS)
    assert ADDED_KINDS_3_2.isdisjoint(ADDED_KINDS_5_0)
    assert ADDED_KINDS_7_5.isdisjoint(ADDED_KINDS_3_2 | ADDED_KINDS_5_0 | ADDED_KINDS_7_0)
    assert ADDED_KINDS_7_7.isdisjoint(ADDED_KINDS_3_2 | ADDED_KINDS_5_0 | ADDED_KINDS_7_0 | ADDED_KINDS_7_5)
    assert {"base_type", "value_type"} <= frozen_kinds & shipped_kinds
    assert not {"primitive", "alias"} & (frozen_kinds | shipped_kinds)

    frozen_fields = {(row["kind"], row["field"]) for row in FROZEN_TABLES["FIELD_ANNOTATIONS"]}
    outside = {pair for pair in UNGRADED_FIELDS if pair[0] not in UNGRADED_KINDS}
    assert outside == UNGRADED_FIELDS, (
        "a pair here is already hidden by UNGRADED_KINDS, so naming it says nothing: "
        f"{sorted(UNGRADED_FIELDS - outside)}"
    )
    assert outside <= frozen_fields
    # The added fields are pairs the frozen table does NOT carry, on a kind it
    # does, so no kind set can hide them.
    for added in (
        ADDED_FIELDS_3_2,
        ADDED_FIELDS_4_0,
        ADDED_FIELDS_4_4,
        ADDED_FIELDS_4_5,
        ADDED_FIELDS_7_6,
        ADDED_FIELDS_7_7,
        ADDED_FIELDS_7_9,
        ADDED_FIELDS_7_10,
        ADDED_FIELDS_7_10_PACKAGE,
        ADDED_FIELDS_7_11,
        ADDED_FIELDS_8_0,
        ADDED_FIELDS_8_0_ELEMENTS,
        ADDED_FIELDS_8_0_NAMES,
        ADDED_FIELDS_9_0,
        ADDED_FIELDS_9_0_INSTANCE,
        ADDED_FIELDS_10_0,
        ADDED_FIELDS_11_0,
        ADDED_FIELDS_11_1,
        ADDED_FIELDS_12_1,
        ADDED_FIELDS_12_2,
        ADDED_FIELDS_12_10,
        ADDED_FIELDS_12_11,
        ADDED_FIELDS_12_12,
    ):
        assert added.isdisjoint(frozen_fields)
        assert {pair[0] for pair in added} <= frozen_kinds - UNGRADED_KINDS
        assert added.isdisjoint(UNGRADED_FIELDS)
    assert ADDED_FIELDS_3_2.isdisjoint(ADDED_FIELDS_4_0)
    assert ADDED_FIELDS_4_4.isdisjoint(ADDED_FIELDS_3_2 | ADDED_FIELDS_4_0)
    assert ADDED_FIELDS_4_5.isdisjoint(ADDED_FIELDS_4_4 | ADDED_FIELDS_3_2 | ADDED_FIELDS_4_0)

    # The assertions above only say each named pair is well-formed; none would
    # notice a hidden pair the two tables agree about, which drops a row out of
    # the oracle with nothing failing. So the set is derived.
    assert _fields_the_frozen_tables_disagree_about() == HIDDEN_FIELDS, (
        "UNGRADED_FIELDS | ADDED_FIELDS_3_2 | ADDED_FIELDS_4_0 | ADDED_FIELDS_4_4 "
        "is not the set of rows that differ: "
        f"unexplained {sorted(_fields_the_frozen_tables_disagree_about() - HIDDEN_FIELDS)}, "
        f"needlessly hidden {sorted(HIDDEN_FIELDS - _fields_the_frozen_tables_disagree_about())}"
    )


#: What each access addition projects, written out by hand: the projection's
#: expected value may not be read from the document it projects.
_ADDED_KIND_CLASSES_3_2 = {
    "data_read": "swcraft_tools.schema.DataReadRef",
    "data_write": "swcraft_tools.schema.DataWriteRef",
    "operation_call": "swcraft_tools.schema.OperationCallRef",
}
_ADDED_COLLECTION_IDENTITIES_3_2 = {
    ("runnable", "reads"): ["port", "element"],
    ("runnable", "writes"): ["port", "element"],
    ("runnable", "calls"): ["port", "operation"],
}
_ADDED_KIND_FIELDS_3_2 = {
    # Each entry's optional stated `name` comes last.
    "data_read": ["port", "element", "by", "name"],
    # A write's form, and a call's synchrony with its three companions.
    "data_write": ["port", "element", "by", "name"],
    "operation_call": ["port", "operation", "asynchronous", "poll", "result", "timeout", "name"],
}


def test_the_access_additions_are_exactly_the_added_rows() -> None:
    """The access additions' rows in the four tables, which the frozen oracle cannot grade.

    An access names a port of its OWN component, not an element of another layer,
    so no field carries a ``reference``; ``by`` is deliberately absent from
    ``reads``' identity. What it does not reach: the descriptions' wording (the
    prose oracle is ``test_model_contract_conformance.py``'s, over the ``full``
    discover vector), and the ``omitAtDefault`` fact, which is not a projected
    table -- ``test_model_registry_layers.py``'s
    :func:`test_the_omit_at_default_field_is_projected_onto_field_facts` holds it.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"]
        not in frozen_kinds
        | UNGRADED_KINDS
        | ADDED_KINDS_5_0
        | ADDED_KINDS_7_0
        | ADDED_KINDS_7_5
        | ADDED_KINDS_7_7
        | ADDED_KINDS_7_8
        | ADDED_KINDS_7_11
        | ADDED_KINDS_8_0_ELEMENTS
        | ADDED_KINDS_8_0_LIMITS
        | ADDED_KINDS_12_1
        | ADDED_KINDS_12_2
        | ADDED_KINDS_12_3
        | ADDED_KINDS_12_7
    }
    assert added == _ADDED_KIND_CLASSES_3_2
    order = [row["kind"] for row in projected_names]
    # The runnable's event kinds come first, `call_returned_event` the last of them.
    first = order.index("call_returned_event") + 1
    assert order[first : first + 3] == ["data_read", "data_write", "operation_call"]

    for kind in ADDED_KINDS_3_2:
        assert _TABLES.kind_descriptions[kind].strip(), kind

    annotations = _annotation_rows_before_12_10()
    added_rows = {key for key in annotations if key[0] in ADDED_KINDS_3_2} | ADDED_FIELDS_3_2
    assert {key for key in annotations if key[0] in ADDED_KINDS_3_2} == {
        (kind, field) for kind, names in _ADDED_KIND_FIELDS_3_2.items() for field in names
    }
    for key in sorted(added_rows):
        row = annotations[key]
        # A call's `timeout` is the one with a unit.
        unit = "seconds" if key == ("operation_call", "timeout") else None
        assert row["description"] and row["unit"] == unit and row["reference"] is None and row["immutable"] is None, row

    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    for key, identity in _ADDED_COLLECTION_IDENTITIES_3_2.items():
        assert collections[key] == {
            "kind": key[0],
            "field": key[1],
            "member_identity": "composite",
            "identity_field": None,
            "identity_fields": identity,
            "description": None,
        }
    assert {key for key in collections if key not in _rows_by_key(FROZEN_TABLES["COLLECTION_SPECS"])} == (
        set(_ADDED_COLLECTION_IDENTITIES_3_2)
        | {("memory", "accessible"), ("port", "measures")}
        | set(_ADDED_COLLECTION_IDENTITIES_4_0)
        # Contract `7.0.0`'s two: a component's list of mapping sets, and a set's
        # pairs, in a layer the oracle predates.
        | {("swc", "data_type_mappings"), ("mapping_set", "maps")}
        # Contract `7.8.0`'s one: an implementation record's elements.
        | {("implementation_record", "elements")}
        # Contract `8.0.0`'s two stub lists: an interface stub's `operations` and
        # `data_elements`.
        | {("external_interface", "operations"), ("external_interface", "data_elements")}
        # Contract `7.11.0`'s two: a port's com-specs and a timing event's
        # disabled modes.
        | {("port", "com_specs"), ("timing_event", "disabled_modes")}
        # Contract `8.0.0`'s elements' one: a texttable's entries.
        | {("texttable", "entries")}
        # Contract `11.0.0`'s thirteen: the twelve `satisfies` lists and a
        # requirement's `derived_from`.
        | {
            (kind, "satisfies")
            for kind in (
                "swc",
                "port",
                "runnable",
                "sender_receiver",
                "client_server",
                "external_interface",
                "composition",
                "task",
                "processor",
                "core",
                "memory",
                "partition",
            )
        }
        | {("requirement", "derived_from")}
        # Contract `12.1.0`'s three: a component's variables and a runnable's two
        # variable access lists.
        | ADDED_FIELDS_12_1
        # Contract `12.2.0`'s three: a component's exclusive areas and a
        # runnable's two area lists.
        | ADDED_FIELDS_12_2
        # Contract `12.3.0`'s one: a data-received event's disabled modes.
        | {("data_event", "disabled_modes")}
        # Contract `12.12.0`'s one: a requirement's delivered fields.
        | {("requirement", "delivered")}
    )


#: What each field the compositions added to a graded kind projects, written out
#: by hand for :data:`_ADDED_KIND_CLASSES_3_2`'s reason. The two ``composition``
#: rows name a composition BY NAME, the identity field every other reference
#: uses; the three ``swc`` stub fields name no other layer.
_ADDED_FIELD_REFERENCES_4_0: dict[tuple[str, str], dict[str, str] | None] = {
    ("connector", "composition"): {"layer": "compositions", "identity_field": "name"},
    ("connector_endpoint", "composition"): {"layer": "compositions", "identity_field": "name"},
    ("swc", "external"): None,
    ("swc", "external_ref"): None,
    ("swc", "external_dest"): None,
}

#: The composition's three collections, keyed the way the contract declares
#: them. All three carry ``member_identity`` ``field`` over a single
#: ``identity_field`` — a member is addressed by its own ``name`` — unlike the
#: runnable's ``composite`` access lists above, which have no single key.
_ADDED_COLLECTION_IDENTITIES_4_0 = {
    ("composition", "ports"): "name",
    ("composition", "members"): "name",
    ("composition", "delegations"): "name",
}


def test_the_compositions_additions_are_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_FIELDS_4_0` and the ``compositions`` kinds project.

    The three ``swc`` stub fields reference nothing: ``external_ref`` and
    ``external_dest`` are raw ARXML paths into a document SWCraft does not own.
    What it does not reach, deliberately: the wording of any description (the
    prose oracle over the ``full`` discover vector), the four kinds' position in
    ``KIND_NAMES`` (the fixture has no position for a kind it never carried), and
    the ``omitAtDefault`` fact on ``composition.root`` and ``swc.external``, which
    ``test_model_registry_layers.py``'s
    :func:`test_the_omit_at_default_field_is_projected_onto_field_facts` holds.
    """
    annotations = _annotation_rows_before_12_10()
    for key, reference in _ADDED_FIELD_REFERENCES_4_0.items():
        row = annotations[key]
        assert row["description"] and row["unit"] is None and row["immutable"] is None, row
        assert row["reference"] == reference, row

    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    # Every shipped kind the fixture lacks, minus the other additions and the
    # hardware kinds, so that a kind arriving on any layer lands here.
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"] not in frozen_kinds | ADDED_KINDS | {"processor", "core", "partition"}
    }
    assert added == {
        "composition": "swcraft_tools.schema.Composition",
        "composition_port": "swcraft_tools.schema.CompositionPort",
        "composition_member": "swcraft_tools.schema.CompositionMember",
        "delegation": "swcraft_tools.schema.Delegation",
    }
    for kind in added:
        assert _TABLES.kind_descriptions[kind].strip(), kind

    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    for key, identity in _ADDED_COLLECTION_IDENTITIES_4_0.items():
        assert collections[key] == {
            "kind": key[0],
            "field": key[1],
            "member_identity": "field",
            "identity_field": identity,
            "identity_fields": [],
            "description": None,
        }


#: What ``reference_type``'s fields project, written out by hand for
#: :data:`_ADDED_KIND_CLASSES_3_2`'s reason.
_ADDED_FIELD_REFERENCES_5_0: dict[str, dict[str, str] | None] = {
    "name": None,
    "kind": None,
    "base": {"layer": "implementation_types", "identity_field": "name"},
    # The texttable it names, before the description.
    "compu_method_ref": {"layer": "compu_methods", "identity_field": "name"},
    "description": None,
    "package": None,
}


def test_the_reference_type_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_5_0` projects in the four tables.

    What it does not reach: the descriptions' wording (the prose oracle over the
    ``full`` discover vector), and which kinds ``base`` may name, which is the
    validator's reference-role rule family and not a projected table.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"]
        not in frozen_kinds
        | UNGRADED_KINDS
        | ADDED_KINDS_3_2
        | ADDED_KINDS_7_0
        | ADDED_KINDS_7_5
        | ADDED_KINDS_7_7
        | ADDED_KINDS_7_8
        | ADDED_KINDS_7_11
        | ADDED_KINDS_8_0_ELEMENTS
        | ADDED_KINDS_8_0_LIMITS
        | ADDED_KINDS_12_1
        | ADDED_KINDS_12_2
        | ADDED_KINDS_12_3
        | ADDED_KINDS_12_7
    }
    assert added == {"reference_type": "swcraft_tools.schema.ReferenceDataType"}
    order = [row["kind"] for row in projected_names]
    assert order[order.index("value_type") + 1] == "reference_type"
    assert _TABLES.kind_descriptions["reference_type"].strip()

    annotations = _annotation_rows_before_12_10()
    assert [field for kind, field in annotations if kind == "reference_type"] == list(_ADDED_FIELD_REFERENCES_5_0)
    for field, reference in _ADDED_FIELD_REFERENCES_5_0.items():
        row = annotations[("reference_type", field)]
        assert row["description"] and row["unit"] is None and row["immutable"] is None, row
        assert row["reference"] == reference, row

    assert not [key for key in _TABLES.collection_specs if key[0] == "reference_type"]


def test_the_external_stub_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_7_5` projects in the four tables.

    No field carries a reference: ``external_ref`` is a literal AUTOSAR path, never
    an edge inside the model. What it does not reach: which ``external_dest``
    values each layer admits, which is the validator's
    ``external-incomplete-reference`` pair and not a projected table.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"]
        not in frozen_kinds
        | UNGRADED_KINDS
        | ADDED_KINDS_3_2
        | ADDED_KINDS_5_0
        | ADDED_KINDS_7_0
        | ADDED_KINDS_7_7
        | ADDED_KINDS_7_8
        | ADDED_KINDS_7_11
        | ADDED_KINDS_8_0_ELEMENTS
        | ADDED_KINDS_8_0_LIMITS
        | ADDED_KINDS_12_1
        | ADDED_KINDS_12_2
        | ADDED_KINDS_12_3
        | ADDED_KINDS_12_7
    }
    assert added == {
        "external_interface": "swcraft_tools.schema.ExternalInterface",
        "external_type": "swcraft_tools.schema.ExternalDataType",
    }
    order = [row["kind"] for row in projected_names]
    assert order[order.index("client_server") + 1] == "external_interface"
    assert order[order.index("reference_type") + 1] == "external_type"

    annotations = _annotation_rows_before_12_10()
    # An interface stub names the members its ports use, after the reference pair.
    stub_lists = {"external_interface": ["operations", "data_elements"], "external_type": []}
    # The interface stub's `satisfies` comes last.
    linked = {"external_interface": ["satisfies"], "external_type": []}
    for kind in sorted(ADDED_KINDS_7_5):
        assert _TABLES.kind_descriptions[kind].strip(), kind
        declared = ["name", "kind", "external_ref", "external_dest", *stub_lists[kind], "description", *linked[kind]]
        assert [field for owner, field in annotations if owner == kind] == declared
        for field in declared:
            row = annotations[(kind, field)]
            assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert sorted(key[1] for key in _TABLES.collection_specs if key[0] == kind) == sorted(
            [*stub_lists[kind], *linked[kind]]
        )
        for field in stub_lists[kind]:
            assert _TABLES.collection_specs[(kind, field)].member_identity == "whole_value", field


def test_the_operation_event_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_7_7` and :data:`ADDED_FIELDS_7_7` project in the four tables.

    The port and the operation resolve inside the component and its port's
    interface (``check-model``'s resolution), never by a layer reference. What it
    does not reach: the descriptions' wording (the prose oracle over the ``full``
    discover vector), and the ``omitAtDefault`` fact on ``concurrent``, which
    ``test_model_registry_layers.py``'s
    :func:`test_the_omit_at_default_field_is_projected_onto_field_facts` holds.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"]
        not in frozen_kinds
        | UNGRADED_KINDS
        | ADDED_KINDS_3_2
        | ADDED_KINDS_5_0
        | ADDED_KINDS_7_0
        | ADDED_KINDS_7_5
        | ADDED_KINDS_7_8
        | ADDED_KINDS_7_11
        | ADDED_KINDS_8_0_ELEMENTS
        | ADDED_KINDS_8_0_LIMITS
        | ADDED_KINDS_12_1
        | ADDED_KINDS_12_2
        | ADDED_KINDS_12_3
        | ADDED_KINDS_12_7
    }
    assert added == {"operation_event": "swcraft_tools.schema.OperationEvent"}
    order = [row["kind"] for row in projected_names]
    assert order[order.index("init_event") + 1] == "operation_event"
    assert _TABLES.kind_descriptions["operation_event"].strip()

    annotations = _annotation_rows_before_12_10()
    # The event's optional stated `name` comes last.
    assert [field for owner, field in annotations if owner == "operation_event"] == [
        "type",
        "port",
        "operation",
        "name",
    ]
    keys = [("operation_event", "type"), ("operation_event", "port"), ("operation_event", "operation")]
    for key in keys + sorted(ADDED_FIELDS_7_7):
        row = annotations[key]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
    assert not [key for key in _TABLES.collection_specs if key[0] == "operation_event"]


def test_the_7_9_0_addition_is_exactly_the_added_row() -> None:
    """The component's ``handle_termination_and_restart`` follows ``asil``, described, with no unit and no reference.

    What it does not reach: the description's wording, which the prose oracle over
    the ``full`` discover vector holds.
    """
    annotations = _annotation_rows_before_12_10()
    swc_fields = [field for owner, field in annotations if owner == "swc"]
    assert swc_fields[swc_fields.index("asil") + 1] == "handle_termination_and_restart"
    for key in sorted(ADDED_FIELDS_7_9):
        row = annotations[key]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row


def test_the_9_0_0_partition_addition_is_exactly_the_added_row() -> None:
    """The task's ``partition`` takes the retired ``core``'s slot after ``priority`` and references ``hardware``.

    Described, with no unit and no immutability override; the task's ``core`` is
    gone, and the partition's own ``core`` is a second reference within the layer.
    What it does not reach: the wording, which the prose oracle over the ``full``
    discover vectors holds.
    """
    annotations = _annotation_rows_before_12_10()
    task_fields = [field for owner, field in annotations if owner == "task"]
    assert "core" not in task_fields
    assert task_fields[task_fields.index("priority") + 1] == "partition"
    for key in sorted(ADDED_FIELDS_9_0):
        row = annotations[key]
        assert row["description"] and row["unit"] is None and row["immutable"] is None, row
        assert row["reference"] == {"layer": "hardware", "identity_field": "name"}, row
    partition_core = annotations[("partition", "core")]
    assert partition_core["reference"] == {"layer": "hardware", "identity_field": "name"}, partition_core


def test_the_9_0_0_instance_addition_is_exactly_the_added_rows() -> None:
    """Each kind's ``instance`` follows its ``swc`` with no reference, and both collections key on the triple.

    Described, with no unit and no override: a path of member names is not a
    declared reference, so ``impact`` and ``query --dependents`` do not follow it,
    and the derivation makes it immutable as a member identity field. What it does
    not reach: the wording, which the prose oracle over the ``full`` discover
    vectors holds.
    """
    annotations = _annotation_rows_before_12_10()
    for kind, field in sorted(ADDED_FIELDS_9_0_INSTANCE):
        kind_fields = [name for owner, name in annotations if owner == kind]
        assert kind_fields[kind_fields.index("swc") + 1] == field, kind
        row = annotations[(kind, field)]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert row["immutable"] is None, row
    specs = {(row["kind"], row["field"]): row for row in _serialize_collection_specs(_TABLES.collection_specs)}
    for key in (("task", "runnables"), ("sequence", "steps")):
        assert specs[key]["identity_fields"] == ["swc", "instance", "runnable"], key


def test_the_11_0_0_addition_is_exactly_the_added_rows() -> None:
    """Each graded kind's ``satisfies`` comes last, and the requirement's three follow ``req_type``.

    Each is described, with no unit, no reference (a link is a relation, never a
    ``reference``) and no override; each ``satisfies`` and ``derived_from`` is a
    whole-value collection. What it does not reach: the wording, which the prose
    oracle over the ``full`` discover vectors holds.
    """
    annotations = _annotation_rows_before_12_10()
    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    for kind, field in sorted(ADDED_FIELDS_11_0):
        row = annotations[(kind, field)]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert row["immutable"] is None, row
        if field == "satisfies":
            assert [name for owner, name in annotations if owner == kind][-1] == field, kind
        if field in {"satisfies", "derived_from"}:
            assert collections[(kind, field)]["member_identity"] == "whole_value", (kind, field)
    requirement = [name for owner, name in annotations if owner == "requirement"]
    # Its own prefix only: the fields after `asil` are `ADDED_FIELDS_11_1`.
    assert requirement[:8] == [
        "id",
        "title",
        "description",
        "req_type",
        "version",
        "source",
        "derived_from",
        "asil",
    ]


def test_the_11_1_0_addition_is_exactly_the_added_rows() -> None:
    """The requirement's last four fields are ``document``, ``baseline``, ``revision`` and ``stub``.

    Each is described, with no unit, no reference, no override and no collection:
    plain scalars name nothing in another layer. What it does not reach: the
    wording, which the prose oracle over the ``full`` discover vectors holds.
    """
    annotations = _annotation_rows_before_12_10()
    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    for kind, field in sorted(ADDED_FIELDS_11_1):
        row = annotations[(kind, field)]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert row["immutable"] is None, row
        assert (kind, field) not in collections, (kind, field)
    requirement = [name for owner, name in annotations if owner == "requirement"]
    assert requirement[-4:] == ["document", "baseline", "revision", "stub"]


#: The fields each of :data:`ADDED_KINDS_12_1` declares, in contract order, with
#: the reference each names.
_ADDED_FIELDS_12_1_KINDS: dict[str, dict[str, dict[str, str] | None]] = {
    "variable": {
        "name": None,
        "access": None,
        "application_type": {"layer": "application_types", "identity_field": "name"},
        "implementation_type": {"layer": "implementation_types", "identity_field": "name"},
        "init": None,
        "description": None,
        "sw_calibration_access": None,
    },
    "variable_read": {"variable": None, "name": None},
    "variable_write": {"variable": None, "name": None},
}


def test_the_12_1_0_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_12_1` and :data:`ADDED_FIELDS_12_1` project in the four tables.

    What it does not reach: the descriptions' wording, which the prose oracle over
    the ``full`` discover vector holds, and the member reference from an access to
    a variable, which is no projected table.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"] not in frozen_kinds | UNGRADED_KINDS | (ADDED_KINDS - ADDED_KINDS_12_1)
    }
    assert added == {
        "variable": "swcraft_tools.schema.Variable",
        "variable_read": "swcraft_tools.schema.VariableReadRef",
        "variable_write": "swcraft_tools.schema.VariableWriteRef",
    }
    order = [row["kind"] for row in projected_names]
    start = order.index("operation_call") + 1
    assert order[start : start + 3] == ["variable", "variable_read", "variable_write"]

    annotations = _annotation_rows_before_12_10()
    for kind, declared in _ADDED_FIELDS_12_1_KINDS.items():
        assert _TABLES.kind_descriptions[kind].strip(), kind
        assert [field for owner, field in annotations if owner == kind] == list(declared), kind
        for field, reference in declared.items():
            row = annotations[(kind, field)]
            assert row["description"] and row["unit"] is None, row
            assert row["reference"] == reference, row
    swc = [name for owner, name in annotations if owner == "swc"]
    assert swc[swc.index("runnables") + 1] == "variables"
    runnable = [name for owner, name in annotations if owner == "runnable"]
    assert runnable[runnable.index("calls") + 1 : runnable.index("calls") + 3] == [
        "reads_variables",
        "writes_variables",
    ]

    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    assert not [key for key in collections if key[0] in ADDED_KINDS_12_1]
    for (kind, field), identity in {
        ("swc", "variables"): "name",
        ("runnable", "reads_variables"): "variable",
        ("runnable", "writes_variables"): "variable",
    }.items():
        spec = collections[(kind, field)]
        assert (spec["member_identity"], spec["identity_field"]) == ("field", identity), spec


#: The fields each of :data:`ADDED_KINDS_12_2` declares, in contract order, with
#: the reference each names.
_ADDED_FIELDS_12_2_KINDS: dict[str, dict[str, dict[str, str] | None]] = {
    "exclusive_area": {"name": None, "description": None},
    "can_enter_area": {"area": None},
    "runs_inside_area": {"area": None},
}


def test_the_12_2_0_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_12_2` and :data:`ADDED_FIELDS_12_2` project in the four tables.

    What it does not reach: the descriptions' wording, which the prose oracle over
    the ``full`` discover vector holds, and the member reference from an entry to
    an area, which is no projected table.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"] not in frozen_kinds | UNGRADED_KINDS | (ADDED_KINDS - ADDED_KINDS_12_2)
    }
    assert added == {
        "exclusive_area": "swcraft_tools.schema.ExclusiveArea",
        "can_enter_area": "swcraft_tools.schema.CanEnterArea",
        "runs_inside_area": "swcraft_tools.schema.RunsInsideArea",
    }
    order = [row["kind"] for row in projected_names]
    start = order.index("variable_write") + 1
    assert order[start : start + 3] == ["exclusive_area", "can_enter_area", "runs_inside_area"]

    annotations = _annotation_rows_before_12_10()
    for kind, declared in _ADDED_FIELDS_12_2_KINDS.items():
        assert _TABLES.kind_descriptions[kind].strip(), kind
        assert [field for owner, field in annotations if owner == kind] == list(declared), kind
        for field, reference in declared.items():
            row = annotations[(kind, field)]
            assert row["description"] and row["unit"] is None, row
            assert row["reference"] == reference, row
    swc = [name for owner, name in annotations if owner == "swc"]
    assert swc[swc.index("variables") + 1] == "exclusive_areas"
    runnable = [name for owner, name in annotations if owner == "runnable"]
    at = runnable.index("writes_variables")
    assert runnable[at + 1 : at + 3] == ["can_enter", "runs_inside"]

    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    assert not [key for key in collections if key[0] in ADDED_KINDS_12_2]
    for (kind, field), identity in {
        ("swc", "exclusive_areas"): "name",
        ("runnable", "can_enter"): "area",
        ("runnable", "runs_inside"): "area",
    }.items():
        spec = collections[(kind, field)]
        assert (spec["member_identity"], spec["identity_field"]) == ("field", identity), spec


def test_the_12_3_0_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_12_3` projects in the four tables.

    What it does not reach: the descriptions' wording, which the prose oracle over
    the ``full`` discover vector holds, and the two member references, which are no
    projected table.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"] not in frozen_kinds | UNGRADED_KINDS | (ADDED_KINDS - ADDED_KINDS_12_3)
    }
    assert added == {"data_event": "swcraft_tools.schema.DataEvent"}
    order = [row["kind"] for row in projected_names]
    assert order[order.index("operation_event") + 1] == "data_event"

    annotations = _annotation_rows_before_12_10()
    assert _TABLES.kind_descriptions["data_event"].strip()
    assert [field for owner, field in annotations if owner == "data_event"] == [
        "type",
        "port",
        "element",
        "disabled_modes",
        "name",
    ]
    for field in ("type", "port", "element", "disabled_modes", "name"):
        row = annotations[("data_event", field)]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row

    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    assert [key for key in collections if key[0] in ADDED_KINDS_12_3] == [("data_event", "disabled_modes")]
    assert collections[("data_event", "disabled_modes")]["member_identity"] == "whole_value"


def test_the_12_7_0_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_12_7` projects in the four tables.

    What it does not reach: the descriptions' wording, which the prose oracle over
    the ``full`` discover vector holds, and the two member references, which are no
    projected table.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"] not in frozen_kinds | UNGRADED_KINDS | (ADDED_KINDS - ADDED_KINDS_12_7)
    }
    assert added == {"call_returned_event": "swcraft_tools.schema.CallReturnedEvent"}
    order = [row["kind"] for row in projected_names]
    assert order[order.index("data_event") + 1] == "call_returned_event"

    annotations = _annotation_rows_before_12_10()
    assert _TABLES.kind_descriptions["call_returned_event"].strip()
    fields = ["type", "port", "operation", "result", "name"]
    assert [field for owner, field in annotations if owner == "call_returned_event"] == fields
    for field in fields:
        row = annotations[("call_returned_event", field)]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row

    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    assert [key for key in collections if key[0] in ADDED_KINDS_12_7] == []


def test_the_7_10_0_addition_is_exactly_the_added_rows() -> None:
    """Each of the six kinds' ``description`` is its last own field, with no unit, reference or override.

    What it does not reach: the wording, which the prose oracle over the ``full``
    discover vectors holds.
    """
    annotations = _annotation_rows_before_12_10()
    for kind, field in sorted(ADDED_FIELDS_7_10):
        # The fields later contracts appended come after it.
        before_7_11 = [
            name
            for owner, name in annotations
            if owner == kind and (owner, name) not in ADDED_FIELDS_7_11 | ADDED_FIELDS_10_0 | ADDED_FIELDS_11_0
        ]
        assert before_7_11[-1] == field, kind
        row = annotations[(kind, field)]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert row["immutable"] is None, row


def test_the_7_10_0_package_addition_is_exactly_the_added_rows() -> None:
    """Each of the eight kinds' ``package`` is its last own field, with no unit, reference or override.

    The value names a sub-package, not an element of another layer, and an author
    may set it.
    """
    annotations = _annotation_rows_before_12_10()
    for kind, field in sorted(ADDED_FIELDS_7_10_PACKAGE):
        # The fields later contracts appended come after it.
        before_7_11 = [
            name
            for owner, name in annotations
            if owner == kind and (owner, name) not in ADDED_FIELDS_7_11 | ADDED_FIELDS_10_0 | ADDED_FIELDS_11_0
        ]
        assert before_7_11[-1] == field, kind
        row = annotations[(kind, field)]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert row["immutable"] is None, row


#: What contract ``7.11.0`` adds, written out by hand for
#: :data:`_ADDED_KIND_CLASSES_3_2`'s reason: the two member kinds with their
#: classes and fields in contract order, and each new list's collection identity.
_ADDED_KIND_CLASSES_7_11 = {
    "port_com_spec": "swcraft_tools.schema.PortComSpec",
    "disabled_mode": "swcraft_tools.schema.DisabledMode",
}
_ADDED_KIND_FIELDS_7_11 = {
    "port_com_spec": [
        "data_element",
        "enable_update",
        "alive_timeout",
        "handle_never_received",
        "handle_timeout_type",
        "handle_out_of_range",
        "uses_end_to_end_protection",
        "queue_length",
        # The port's own init value.
        "init",
    ],
    "disabled_mode": ["port", "mode_group_ref", "mode_ref"],
}
_ADDED_COLLECTION_IDENTITIES_7_11 = {
    ("port", "com_specs"): ("field", "data_element"),
    ("timing_event", "disabled_modes"): ("whole_value", None),
}


def test_the_7_11_0_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_7_11` and :data:`ADDED_FIELDS_7_11` project in the four tables.

    What it does not reach: the descriptions' wording (the prose oracle over the
    ``full`` discover vectors), and the ``omitAtDefault`` facts, which
    ``test_model_registry_layers.py``'s
    :func:`test_the_omit_at_default_field_is_projected_onto_field_facts` holds.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"]
        not in frozen_kinds
        | UNGRADED_KINDS
        | ADDED_KINDS_3_2
        | ADDED_KINDS_5_0
        | ADDED_KINDS_7_0
        | ADDED_KINDS_7_5
        | ADDED_KINDS_7_7
        | ADDED_KINDS_7_8
        | ADDED_KINDS_8_0_ELEMENTS
        | ADDED_KINDS_8_0_LIMITS
        | ADDED_KINDS_12_1
        | ADDED_KINDS_12_2
        | ADDED_KINDS_12_3
        | ADDED_KINDS_12_7
    }
    assert added == _ADDED_KIND_CLASSES_7_11
    order = [row["kind"] for row in projected_names]
    assert order[order.index("port") + 1] == "port_com_spec"
    assert order[order.index("timing_event") + 1] == "disabled_mode"

    annotations = _annotation_rows_before_12_10()
    for kind, declared in _ADDED_KIND_FIELDS_7_11.items():
        assert _TABLES.kind_descriptions[kind].strip(), kind
        assert [field for owner, field in annotations if owner == kind] == declared, kind
        for field in declared:
            row = annotations[(kind, field)]
            assert row["description"] and row["reference"] is None and row["immutable"] is None, row
            assert row["unit"] == ("seconds" if (kind, field) == ("port_com_spec", "alive_timeout") else None), row
    for kind, field in sorted(ADDED_FIELDS_7_11):
        # The last field the kind declared at 7.11.0: the fields later contracts
        # appended come after it.
        later = ADDED_FIELDS_8_0_NAMES | ADDED_FIELDS_10_0 | ADDED_FIELDS_11_0
        assert [name for owner, name in annotations if owner == kind and (kind, name) not in later][-1] in {
            name for owner, name in ADDED_FIELDS_7_11 if owner == kind
        }, kind
        row = annotations[(kind, field)]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert row["immutable"] is None, row

    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    for key, (identity, identity_field) in _ADDED_COLLECTION_IDENTITIES_7_11.items():
        spec = collections[key]
        assert (spec["member_identity"], spec["identity_field"]) == (identity, identity_field), key


def test_the_8_0_0_addition_is_exactly_the_added_rows() -> None:
    """Each prototype's ``application_type`` directly precedes its ``implementation_type``.

    That is the position the single ``type`` held, which the serializer writes the
    set field in. It is described, with no unit and no override, and
    references ``application_types`` where ``implementation_type`` references
    ``implementation_types``.
    What it does not reach: the description's wording, which the prose oracle over
    the ``full`` discover vectors holds, and "exactly one of the two", which is the
    element-local ``type-form`` rule's and not a projected table.
    """
    annotations = _annotation_rows_before_12_10()
    for kind, field in sorted(ADDED_FIELDS_8_0):
        fields = [name for owner, name in annotations if owner == kind]
        assert fields[fields.index(field) + 1] == "implementation_type", kind
        row = annotations[(kind, field)]
        assert row["description"] and row["unit"] is None and row["immutable"] is None, row
        assert row["reference"] == {"layer": "application_types", "identity_field": "name"}, row
        assert annotations[(kind, "implementation_type")]["reference"] == {
            "layer": "implementation_types",
            "identity_field": "name",
        }


#: What contract ``8.0.0``'s elements project, written out by hand for
#: :data:`_ADDED_KIND_CLASSES_3_2`'s reason: each kind's class, and each kind's
#: fields in contract order with the reference each carries (``None`` for a
#: scalar or a collection).
_ADDED_KIND_CLASSES_8_0_ELEMENTS = {
    "unit": "swcraft_tools.schema.Unit",
    "texttable": "swcraft_tools.schema.TextTable",
    "linear": "swcraft_tools.schema.Linear",
    "table_entry": "swcraft_tools.schema.TableEntry",
    "data_constr": "swcraft_tools.schema.DataConstr",
}
_ADDED_KIND_FIELDS_8_0_ELEMENTS: dict[str, dict[str, dict[str, str] | None]] = {
    "unit": {"name": None, "display_name": None, "description": None, "package": None},
    "texttable": {"name": None, "kind": None, "entries": None, "description": None, "package": None},
    "linear": {
        "name": None,
        "kind": None,
        "unit": {"layer": "units", "identity_field": "name"},
        "factor": None,
        "offset": None,
        # The scale limits.
        "limits": None,
        "description": None,
        "package": None,
    },
    "table_entry": {"name": None, "value": None, "description": None},
    "data_constr": {"name": None, "min": None, "max": None, "level": None, "description": None, "package": None},
}
#: The reference fields the same contract adds to the four type kinds, each the
#: field directly before ``description`` on its kind and in this order, with the
#: layer each names an element of.
_ADDED_REFERENCE_FIELDS_8_0_ELEMENTS: dict[str, dict[str, str]] = {
    "application_type": {
        "unit_ref": "units",
        "compu_method_ref": "compu_methods",
        "data_constr_ref": "data_constraints",
    },
    "enum": {"compu_method_ref": "compu_methods"},
    "value_type": {"compu_method_ref": "compu_methods"},
    "reference_type": {"compu_method_ref": "compu_methods"},
}


def test_the_8_0_0_elements_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_8_0_ELEMENTS` and :data:`ADDED_FIELDS_8_0_ELEMENTS` project.

    What it does not reach: the descriptions' wording, and the form rules (at most
    one of each pair, exactly one of an enumeration's two), which are element-local
    rules and not a projected table.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"] not in frozen_kinds | UNGRADED_KINDS | (ADDED_KINDS - ADDED_KINDS_8_0_ELEMENTS)
    }
    assert added == _ADDED_KIND_CLASSES_8_0_ELEMENTS

    annotations = _annotation_rows_before_12_10()
    for kind, declared in _ADDED_KIND_FIELDS_8_0_ELEMENTS.items():
        assert _TABLES.kind_descriptions[kind].strip(), kind
        assert [field for owner, field in annotations if owner == kind] == list(declared), kind
        for field, reference in declared.items():
            row = annotations[(kind, field)]
            assert row["description"] and row["unit"] is None and row["reference"] == reference, row
    for kind, references in _ADDED_REFERENCE_FIELDS_8_0_ELEMENTS.items():
        fields = [name for owner, name in annotations if owner == kind]
        at = fields.index("description")
        assert fields[at - len(references) : at] == list(references), kind
        for field, layer in references.items():
            row = annotations[(kind, field)]
            assert row["description"] and row["unit"] is None and row["immutable"] is None, row
            assert row["reference"] == {"layer": layer, "identity_field": "name"}, row

    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    added_collections = {key for key in collections if key not in _rows_by_key(FROZEN_TABLES["COLLECTION_SPECS"])}
    assert ("texttable", "entries") in added_collections
    entries = collections[("texttable", "entries")]
    assert (entries["member_identity"], entries["identity_field"]) == ("field", "name")


#: What the scale limits project, written out by hand for
#: :data:`_ADDED_KIND_CLASSES_3_2`'s reason: each kind's class and its fields in
#: contract order (none carries a reference).
_ADDED_KIND_CLASSES_8_0_LIMITS = {
    "linear_limits": "swcraft_tools.schema.LinearLimits",
    "linear_limit_bound": "swcraft_tools.schema.LinearLimitBound",
    "conversion_limits": "swcraft_tools.schema.ConversionLimits",
    "conversion_limit_bound": "swcraft_tools.schema.ConversionLimitBound",
}
_ADDED_KIND_FIELDS_8_0_LIMITS = {
    "linear_limits": ("lower", "upper"),
    "linear_limit_bound": ("value", "interval"),
    "conversion_limits": ("lower", "upper"),
    "conversion_limit_bound": ("value", "interval"),
}


def test_the_8_0_0_scale_limits_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_8_0_LIMITS` projects in the four tables.

    What it does not reach: the coherence rules (element-local, no projected
    table) and the descriptions' wording.
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"] not in frozen_kinds | UNGRADED_KINDS | (ADDED_KINDS - ADDED_KINDS_8_0_LIMITS)
    }
    assert added == _ADDED_KIND_CLASSES_8_0_LIMITS
    order = [row["kind"] for row in projected_names]
    for owner, prefix in (("linear", "linear"), ("conversion", "conversion")):
        at = order.index(owner)
        assert order[at + 1 : at + 3] == [f"{prefix}_limits", f"{prefix}_limit_bound"], owner

    annotations = _annotation_rows_before_12_10()
    for kind, declared in _ADDED_KIND_FIELDS_8_0_LIMITS.items():
        assert _TABLES.kind_descriptions[kind].strip(), kind
        assert tuple(field for owner, field in annotations if owner == kind) == declared, kind
        for field in declared:
            row = annotations[(kind, field)]
            assert row["description"] and row["unit"] is None and row["reference"] is None, row
            assert row["immutable"] is None, row
    for owner in ("linear", "conversion"):
        fields = [field for kind, field in annotations if kind == owner]
        assert fields[fields.index("offset") + 1] == "limits", owner
    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    assert not [key for key in collections if key[0] in ADDED_KINDS_8_0_LIMITS]


#: The fields each kind contract ``7.8.0`` adds declares, in contract order,
#: with the reference each carries (``None`` for a scalar or a collection).
_ADDED_FIELDS_7_8: dict[str, dict[str, dict[str, str] | None]] = {
    "implementation_record": {"name": None, "kind": None, "elements": None, "description": None, "package": None},
    "implementation_array": {
        "name": None,
        "kind": None,
        "element_type": {"layer": "implementation_types", "identity_field": "name"},
        "length": None,
        "element_name": None,
        "description": None,
        "package": None,
    },
    "pointer": {
        "name": None,
        "kind": None,
        "target": {"layer": "implementation_types", "identity_field": "name"},
        "description": None,
        "package": None,
    },
    "implementation_element": {
        "name": None,
        "type": {"layer": "implementation_types", "identity_field": "name"},
        "description": None,
    },
}


def test_the_8_0_0_stated_names_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_FIELDS_8_0_NAMES` and the four names on added kinds project.

    What it does not reach: the descriptions' wording, and what reads the fields
    (the writer, the rules, the importers), which no projected table carries.
    """
    annotations = _annotation_rows_before_12_10()
    swc_fields = [field for owner, field in annotations if owner == "swc"]
    assert swc_fields[swc_fields.index("behavior_name") + 1] == "package"
    events = ("timing_event", "init_event", "operation_event")
    for kind in (*events, "data_read", "data_write", "operation_call"):
        assert [field for owner, field in annotations if owner == kind][-1] == "name", kind
    for kind, field in sorted(
        ADDED_FIELDS_8_0_NAMES
        | {("operation_event", "name"), ("data_read", "name"), ("data_write", "name"), ("operation_call", "name")}
    ):
        row = annotations[(kind, field)]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert (kind, field) not in _TABLES.collection_specs


def test_the_implementation_composite_addition_is_exactly_the_added_rows() -> None:
    """The rows :data:`ADDED_KINDS_7_8` projects in the four tables.

    What it does not reach: which kinds each reference may name, which is the
    validator's reference-role rule family and not a projected table, and the
    descriptions' wording (the prose oracle over the ``full`` discover vector).
    """
    frozen_kinds = {row["kind"] for row in FROZEN_TABLES["KIND_NAMES"]}
    projected_names = _serialize_kind_names(_TABLES.kind_names)
    added = {
        row["kind"]: row["model"]
        for row in projected_names
        if row["kind"]
        not in frozen_kinds
        | UNGRADED_KINDS
        | ADDED_KINDS_3_2
        | ADDED_KINDS_5_0
        | ADDED_KINDS_7_0
        | ADDED_KINDS_7_5
        | ADDED_KINDS_7_7
        | ADDED_KINDS_7_11
        | ADDED_KINDS_8_0_ELEMENTS
        | ADDED_KINDS_8_0_LIMITS
        | ADDED_KINDS_12_1
        | ADDED_KINDS_12_2
        | ADDED_KINDS_12_3
        | ADDED_KINDS_12_7
    }
    assert added == {
        "implementation_record": "swcraft_tools.schema.ImplementationRecordDataType",
        "implementation_array": "swcraft_tools.schema.ImplementationArrayDataType",
        "pointer": "swcraft_tools.schema.PointerDataType",
        "implementation_element": "swcraft_tools.schema.ImplementationElement",
    }
    order = [row["kind"] for row in projected_names]
    start = order.index("external_type") + 1
    assert order[start : start + 3] == ["implementation_record", "implementation_array", "pointer"]
    # The record field is `application_types`' member kind, so the implementation
    # element follows the pointer, the last top-level kind of `data_types`.
    assert order[order.index("pointer") + 1] == "implementation_element"

    annotations = _annotation_rows_before_12_10()
    for kind, declared in _ADDED_FIELDS_7_8.items():
        assert _TABLES.kind_descriptions[kind].strip(), kind
        assert [field for owner, field in annotations if owner == kind] == list(declared), kind
        for field, reference in declared.items():
            row = annotations[(kind, field)]
            assert row["description"] and row["unit"] is None and row["immutable"] is None, row
            assert row["reference"] == reference, row

    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    assert [key for key in collections if key[0] in ADDED_KINDS_7_8] == [("implementation_record", "elements")]
    spec = collections[("implementation_record", "elements")]
    assert (spec["member_identity"], spec["identity_field"]) == ("field", "name")


def test_the_12_10_0_addition_is_exactly_the_added_rows() -> None:
    """Each kind of :data:`UUID_KINDS_12_10`, and no other, declares ``uuid`` last: a plain string, no collection.

    What it does not reach: the description's wording, which the prose oracle over the ``full`` discover
    vectors holds, and the field's immutability, which ``test_editing_registry.py`` pins with the rest.
    """
    rows = _rows_by_key(_serialize_field_annotations(FIELD_ANNOTATIONS))
    assert {key for key in rows if key[1] == "uuid"} == ADDED_UUID_PAIRS_12_10 | ADDED_UUID_PAIRS_12_11
    for kind in UUID_KINDS_12_10:
        assert [field for owner, field in rows if owner == kind][-1] == "uuid", kind
        row = rows[(kind, "uuid")]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert row["immutable"] is None, row
    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    assert not [key for key in collections if key[1] == "uuid"]


def test_the_12_11_0_addition_is_exactly_the_added_rows() -> None:
    """The task and its entry, and no kind of :data:`UUID_KINDS_12_10`, gain ``uuid`` last: a plain string.

    What it does not reach: the description's wording, which the prose oracle over the ``full`` discover vectors holds,
    and the field's immutability, which ``test_editing_registry.py`` pins with the rest.
    """
    rows = _rows_by_key(_serialize_field_annotations(FIELD_ANNOTATIONS))
    assert UUID_KINDS_12_11.isdisjoint(UUID_KINDS_12_10)
    for kind in UUID_KINDS_12_11:
        assert [field for owner, field in rows if owner == kind][-1] == "uuid", kind
        row = rows[(kind, "uuid")]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert row["immutable"] is None, row
    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    assert not [key for key in collections if key[1] == "uuid"]


def test_the_12_12_0_addition_is_exactly_the_added_rows() -> None:
    """The requirement gains ``delivered``, a ``whole_value`` map, and ``import_source``, a string, after ``stub``.

    What it does not reach: the descriptions' wording, which the prose oracle over the ``full`` discover vectors holds.
    """
    rows = _rows_by_key(_serialize_field_annotations(FIELD_ANNOTATIONS))
    for kind, field in sorted(ADDED_FIELDS_12_12):
        row = rows[(kind, field)]
        assert row["description"] and row["unit"] is None and row["reference"] is None, row
        assert row["immutable"] is None, row
    requirement = [field for owner, field in rows if owner == "requirement"]
    assert requirement[-3:] == ["stub", "delivered", "import_source"]
    collections = _rows_by_key(_serialize_collection_specs(_TABLES.collection_specs))
    assert collections[("requirement", "delivered")] == {
        "kind": "requirement",
        "field": "delivered",
        "member_identity": "whole_value",
        "identity_field": None,
        "identity_fields": [],
        "description": None,
    }
    assert ("requirement", "import_source") not in collections


def test_every_projected_attribute_is_compared_against_the_frozen_table() -> None:
    """Every attribute of the four spec classes is serialized into the comparison.

    The serializers hand-list the attributes they compare and the frozen files
    cannot grow, so a new attribute would otherwise go uncompared with every test
    above green. Adding one means serializing it here or recording it below as
    deliberately uncompared; ``FieldAnnotation`` is pinned the same way beside its
    own test.
    """
    assert {field.name for field in fields(reg.LayerSpec)} == {
        "name",
        "annotation",
        "identity_field",
        "snapshot_attribute",
        "storage",
        "optional",
        "description",
        "absent_description",
    }
    assert {field.name for field in fields(reg.StorageRecord)} == {
        "directory",
        "nesting",
        "file_suffix",
        "filename_from",
    }
    assert {field.name for field in fields(reg.PlacementFieldSpec)} == {
        "layer",
        "kind",
        "name",
        "type",
        "description",
    }
    assert {field.name for field in fields(reg.CollectionSpec)} == {
        "member_identity",
        "identity_field",
        "identity_fields",
        "description",
    }

    # And each serializer really carries every one of them into the comparison.
    layer_row = _serialize_layer_specs(_TABLES.layer_specs)[0]
    assert set(layer_row) == {field.name for field in fields(reg.LayerSpec)}
    assert set(layer_row["storage"]) == {field.name for field in fields(reg.StorageRecord)}
    assert set(_serialize_placement_fields(_TABLES.placement_fields)[0]) == {
        field.name for field in fields(reg.PlacementFieldSpec)
    }
    collection_row = _serialize_collection_specs(_TABLES.collection_specs)[0]
    assert set(collection_row) - {"kind", "field"} == {field.name for field in fields(reg.CollectionSpec)}


def test_the_frozen_tables_are_all_six_and_none_is_empty() -> None:
    """The guard that keeps the five comparisons above from passing vacuously."""
    assert set(FROZEN_TABLES) == {
        "KIND_NAMES",
        "LAYER_SPECS",
        "PLACEMENT_FIELDS",
        "KIND_DESCRIPTIONS",
        "FIELD_ANNOTATIONS",
        "COLLECTION_SPECS",
    }
    assert all(FROZEN_TABLES[name] for name in FROZEN_TABLES)
