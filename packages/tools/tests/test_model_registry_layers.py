"""The kernel model registry's layer facts, construction failures, the merged contract and its relations.

Also path composition and the injection seam. **What the seam has to prove.** That the resolution happens
**at call time**: the same helper, called twice with the context switched in between, must answer about two
different contracts. A default-argument expression would pass the first call and fail the second, so the
two-call form is the assertion.
"""

from __future__ import annotations

import ast
import copy
from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from model_contract_fixtures import ARXML_BOUND_LAYER_NAMES, load_synthetic_layer, merged_contract
from model_registry_support import (
    FIELD_ANNOTATIONS,
    merged,  # noqa: F401 - the fixture, found by name
    opened_registry,
)
from pydantic import TypeAdapter
from repo_paths import REPO_ROOT
from swcraft_tools import model_registry as kernel
from swcraft_tools import relations
from swcraft_tools.contract import load_binding, load_contract
from swcraft_tools.editing import registry as reg
from swcraft_tools.model_registry import (
    ModelRegistry,
    ModelRegistryError,
    StorageRecord,
    build_model_registry,
    compose_storage_path,
    current_registry,
    production_registry,
    use_registry,
)
from swcraft_tools.schema import Memory, Requirement, SWComponent, Task
from synthetic_support import (
    OVERLAPPING_NESTED_LAYERS,
    SIBLING_NESTED_LAYERS,
    SyntheticElement,
    merged_registry,
    nested_registry,
)

# ---------------------------------------------------------------------------
# Layer facts
# ---------------------------------------------------------------------------


def test_the_layer_names_are_the_contracts_own_order() -> None:
    registry = production_registry()
    declared = [layer["name"] for layer in load_contract()["layers"]]
    assert list(registry.layer_names) == declared


def test_the_open_layers_are_the_ten_whose_files_load_an_undeclared_key() -> None:
    assert production_registry().open_layer_names == (
        "swc",
        "interfaces",
        "connectors",
        "application_types",
        "requirements",
        "compositions",
        "tasks",
        "sequences",
        "hardware",
        "mapping_sets",
    )


def test_a_layer_whose_kind_is_opened_in_a_registry_copy_becomes_open() -> None:
    shipped = production_registry()
    copied = opened_registry("base_type")
    assert "base_types" not in shipped.open_layer_names
    assert copied.open_layer_names == tuple(
        name for name in shipped.layer_names if name in {*shipped.open_layer_names, "base_types"}
    )


def test_the_declared_display_order_is_not_the_contracts_own() -> None:
    """The two orders differ, which is why ``displayOrder`` is declared at all.

    Contract order puts components first; presentation order puts requirements
    first, then the structure that realizes them. A kernel that published only one
    would silently reorder the diff renderer's output, which is a byte oracle.
    """
    registry = production_registry()
    assert registry.display_order != registry.layer_names
    assert registry.display_order[:3] == ("requirements", "compositions", "swc")


def test_the_adapter_order_is_the_bindings_own_and_not_the_display_order() -> None:
    """The legacy field order is a separate declared fact, in a separate document.

    ``binding.snapshotAttributes``' key order is the ``ModelSnapshot`` /
    ``ModelDiff`` field order, a backward-compatibility surface pinned positionally
    by ``packages/tools/tests/test_snapshot.py``; the contract's ``displayOrder``
    is presentation, which lists requirements first in ``diff`` and ``impact``.
    """
    registry = production_registry()
    binding_order = [layer_id.removeprefix("layer:") for layer_id in load_binding()["snapshotAttributes"]]

    assert list(registry.adapter_order) == binding_order
    assert registry.adapter_order[:2] == ("compositions", "swc")
    assert registry.adapter_order != registry.display_order
    assert sorted(registry.adapter_order) == sorted(registry.display_order), "the same nine, ordered differently"


def test_a_layer_the_binding_gives_no_snapshot_attribute_is_absent_from_the_adapter_order() -> None:
    """A layer with no adapter field, the synthetic one, has nothing to order.

    ``display_order`` names every declared layer, ``adapter_order`` only the ones
    the deprecated bridge still reaches.
    """
    registry = merged_registry()

    assert "synthetic" in registry.display_order
    assert "synthetic" not in registry.adapter_order
    assert registry.layer("synthetic").snapshot_attribute is None


def test_a_layer_with_no_declared_order_sorts_after_every_layer_that_has_one() -> None:
    """Ties are broken by contract order.

    So a contract declaring none yields contract order unchanged, and a layer added
    without a presentation position does not reshuffle the others.
    """
    stripped = _contract_without_display()
    registry = build_model_registry(contract=stripped, binding=load_binding())
    assert registry.display_order == registry.layer_names

    partial = _contract_without_display()
    for layer in partial["layers"]:
        if layer["name"] in {"tasks", "swc"}:
            layer["displayOrder"] = {"tasks": 1, "swc": 2}[layer["name"]]
    declared = build_model_registry(contract=partial, binding=load_binding())
    assert declared.display_order[:2] == ("tasks", "swc")
    assert declared.display_order[2:] == tuple(n for n in declared.layer_names if n not in {"tasks", "swc"})


def test_two_layers_claiming_one_display_order_are_refused() -> None:
    """A duplicate fails nowhere else: the tie-break would just pick one.

    The registry is the only reader that sees every layer at once, which is also
    why ``contract.schema.json`` cannot express the rule: it constrains one layer
    declaration at a time.
    """
    contract = copy.deepcopy(load_contract())
    tasks = next(layer for layer in contract["layers"] if layer["name"] == "tasks")
    swc = next(layer for layer in contract["layers"] if layer["name"] == "swc")
    tasks["displayOrder"] = swc["displayOrder"]
    with pytest.raises(ModelRegistryError, match="both declare displayOrder"):
        build_model_registry(contract=contract, binding=load_binding())


def _contract_without_display() -> dict[str, Any]:
    contract = copy.deepcopy(load_contract())
    for layer in contract["layers"]:
        layer.pop("label", None)
        layer.pop("displayOrder", None)
    return contract


def test_the_declared_labels_are_the_rendered_headings() -> None:
    """``SWCs`` and ``Implementation Types`` are neither the layer name nor derivable from it."""
    registry = production_registry()
    labels = {layer.name: layer.display_label for layer in registry.layers}
    assert labels["swc"] == "SWCs"
    assert labels["implementation_types"] == "Implementation Types"


def test_the_label_defaults_to_the_layer_name() -> None:
    """A layer declaring none renders under its own name, the synthetic layer's case."""
    registry = build_model_registry(contract=_contract_without_display(), binding=load_binding())
    assert [layer.display_label for layer in registry.layers] == list(registry.layer_names)


def test_the_arxml_bound_layers_are_projected_onto_layer_facts() -> None:
    """``layerDecl.arxmlBound`` reaches :attr:`LayerFacts.arxml_bound`, both ways.

    Set equality rather than a containment: a containment passes when a layer
    silently stops being ARXML-bound, which would switch a whole layer's
    identifier checking off (``validator/identifiers._identifier_layer_tokens``).
    """
    registry = production_registry()
    bound = {layer.name for layer in registry.layers if layer.arxml_bound}
    assert bound == ARXML_BOUND_LAYER_NAMES
    assert {layer.name for layer in registry.layers} - bound == {
        "requirements",
        "tasks",
        "sequences",
        "hardware",
    }


def test_a_layer_declaring_no_arxml_bound_is_not_arxml_bound() -> None:
    """The optional key falls back to ``false``, the safe direction.

    A layer nobody answered for must not acquire an AUTOSAR constraint. The
    synthetic layer answers ``false`` explicitly, so the absence is exercised by
    stripping the key from every shipped layer.
    """
    stripped = copy.deepcopy(load_contract())
    for layer in stripped["layers"]:
        assert layer.pop("arxmlBound") is not None, f"{layer['name']} does not declare arxmlBound"
    registry = build_model_registry(contract=stripped, binding=load_binding())
    assert [layer.arxml_bound for layer in registry.layers] == [False] * len(registry.layers)


def test_the_synthetic_layer_is_not_arxml_bound() -> None:
    """A layer added to the contract does not become identifier-checked by arriving."""
    registry = merged_registry()
    assert registry.layer("synthetic").arxml_bound is False
    assert {layer.name for layer in registry.layers if layer.arxml_bound} == ARXML_BOUND_LAYER_NAMES


#: The fields the writer leaves OUT of a model file while they hold their
#: declared default, written out by hand: the projection's expected value may
#: not be read from the document it projects. Each is a flag or a list whose key
#: belongs only in the file of an element that sets it.
OMIT_AT_DEFAULT_FIELDS = frozenset(
    {
        "field:swc.runnable.min_start_interval",
        "field:swc.runnable.concurrent",
        "field:swc.swc.data_type_mappings",
        "field:swc.runnable.reads",
        "field:swc.runnable.writes",
        "field:swc.runnable.calls",
        "field:compositions.composition.root",
        "field:swc.swc.external",
        # Contract `7.11.0`: the two `false` flags and the two empty lists the
        # derived rule would write out, left out so every file written before
        # the fields existed round-trips byte-identically.
        "field:interfaces.sender_receiver.is_service",
        "field:interfaces.client_server.is_service",
        "field:swc.port.com_specs",
        "field:swc.timing_event.disabled_modes",
        # Contract `8.0.0`'s stub lists: empty, they are left out, as an empty
        # access list is.
        "field:interfaces.external_interface.operations",
        "field:interfaces.external_interface.data_elements",
        # Contract `9.1.0`: a partition's `trust` at `non_trusted`, which the
        # derived rule would write out.
        "field:hardware.partition.trust",
        # Contract `11.0.0`: the twelve `satisfies` lists and a requirement's
        # `derived_from`, left out while empty.
        "field:swc.swc.satisfies",
        "field:swc.port.satisfies",
        "field:swc.runnable.satisfies",
        "field:interfaces.sender_receiver.satisfies",
        "field:interfaces.client_server.satisfies",
        "field:interfaces.external_interface.satisfies",
        "field:requirements.requirement.derived_from",
        "field:compositions.composition.satisfies",
        "field:tasks.task.satisfies",
        "field:hardware.processor.satisfies",
        "field:hardware.core.satisfies",
        "field:hardware.memory.satisfies",
        "field:hardware.partition.satisfies",
        # Contract `11.1.0`: a requirement's `stub`, left out at `false` -- only a
        # stub carries it.
        "field:requirements.requirement.stub",
        # Contract `12.1.0`: a component's `variables` and a runnable's two
        # variable access lists, left out while empty.
        "field:swc.swc.variables",
        "field:swc.runnable.reads_variables",
        "field:swc.runnable.writes_variables",
        # Contract 12.2.0: a component's `exclusive_areas` and a runnable's two
        # area lists, left out while empty for the same reason.
        "field:swc.swc.exclusive_areas",
        "field:swc.runnable.can_enter",
        "field:swc.runnable.runs_inside",
        # Contract 12.3.0: a data-received event's `disabled_modes`, the timing
        # event's rule, left out while empty.
        "field:swc.data_event.disabled_modes",
        # Contract 12.7.0: a call's `asynchronous` and `poll`, left out at
        # `false` as the runnable's `concurrent` is.
        "field:swc.operation_call.asynchronous",
        "field:swc.operation_call.poll",
    }
)


def test_the_omit_at_default_field_is_projected_onto_field_facts() -> None:
    """``fieldDecl.omitAtDefault`` reaches :attr:`FieldFacts.omit_at_default`, both ways.

    Set equality over every declared field, so a field gaining the exception fails
    as loudly as one losing it, which would break the round trip
    ``writer/elements.py`` keeps for older runnable YAML.
    """
    registry = production_registry()
    declared = {
        facts.id for layer in registry.layers for kind in layer.kinds for facts in kind.fields if facts.omit_at_default
    }
    assert declared == OMIT_AT_DEFAULT_FIELDS


def test_a_field_declaring_no_omit_at_default_is_written_out() -> None:
    """The optional key falls back to ``false``, the safe direction.

    A field nobody answered for is written out at its default. Unlike
    ``arxmlBound`` the shipped contract answers it only on the exceptions: a table
    listing every non-exception would not be an exception table.
    """
    stripped = copy.deepcopy(load_contract())
    popped = [
        field.pop("omitAtDefault")
        for layer in stripped["layers"]
        for kind in layer["kinds"]
        for field in kind["fields"]
        if "omitAtDefault" in field
    ]
    assert popped == [True] * len(OMIT_AT_DEFAULT_FIELDS), popped
    registry = build_model_registry(contract=stripped, binding=load_binding())
    assert not any(facts.omit_at_default for layer in registry.layers for kind in layer.kinds for facts in kind.fields)


@pytest.mark.parametrize(
    ("layer", "kinds"),
    [
        ("interfaces", ("sender_receiver", "client_server", "external_interface")),
        (
            "implementation_types",
            (
                "value_type",
                "reference_type",
                "external_type",
                "implementation_record",
                "implementation_array",
                "pointer",
            ),
        ),
        ("hardware", ("processor", "core", "memory", "partition")),
        # The application kinds' own union.
        ("application_types", ("enum", "record", "array", "application_type")),
    ],
)
def test_a_multi_kind_layer_publishes_its_top_level_kinds(layer: str, kinds: tuple[str, ...]) -> None:
    """The layers whose union lives only in ``schema.py`` and is bound by nothing."""
    facts = production_registry().layer(layer)
    assert tuple(kind.kind for kind in facts.top_level_kinds) == kinds


def test_a_single_kind_layers_annotation_is_its_bound_class() -> None:
    registry = production_registry()
    for name in registry.layer_names:
        facts = registry.layer(name)
        if len(facts.top_level_kinds) == 1:
            assert facts.element_annotation is facts.top_level_kinds[0].model


@pytest.mark.parametrize(
    ("layer", "accepted", "rejected"),
    [
        (
            "interfaces",
            {
                "name": "IFace",
                "kind": "sender_receiver",
                "data_elements": [{"name": "d", "implementation_type": "uint8"}],
            },
            {"name": "IFace", "kind": "no_such_kind"},
        ),
        (
            "hardware",
            {"name": "CORE0", "kind": "core", "threshold": 0.8},
            {"name": "CORE0", "threshold": 0.8},
        ),
    ],
)
def test_the_synthesized_union_discriminates_the_way_schema_py_does(
    layer: str, accepted: dict[str, Any], rejected: dict[str, Any]
) -> None:
    """The layer annotation is synthesized here, not read from ``schema.py``.

    This asserts the pair the synthesis has to get right for the kernel to be
    usable at all: a valid document of one member kind, and a document whose
    discriminator is wrong or missing.
    """
    adapter = TypeAdapter(production_registry().layer(layer).element_annotation)
    assert adapter.validate_python(accepted) is not None
    with pytest.raises(ValueError):
        adapter.validate_python(rejected)


def test_a_multi_kind_layer_whose_kinds_disagree_on_the_discriminator_is_refused() -> None:
    contract = copy.deepcopy(load_contract())
    hardware = next(layer for layer in contract["layers"] if layer["name"] == "hardware")
    hardware["kinds"][1]["discriminatorField"] = "name"
    with pytest.raises(ModelRegistryError, match="discriminated union needs exactly one"):
        build_model_registry(contract=contract, binding=load_binding())


def test_a_collection_whose_member_identity_is_undeclared_is_refused() -> None:
    """``memberIdentity`` is one of three strategies; any other value fails construction, naming it."""
    contract = copy.deepcopy(load_contract())
    compositions = next(layer for layer in contract["layers"] if layer["name"] == "compositions")
    declared = next(field["collection"] for field in compositions["kinds"][0]["fields"] if field["name"] == "members")
    declared["memberIdentity"] = "by_position"
    with pytest.raises(ModelRegistryError, match="by_position"):
        build_model_registry(contract=contract, binding=load_binding())


# ---------------------------------------------------------------------------
# Construction failures
# ---------------------------------------------------------------------------


def test_an_unbound_kind_fails_construction_naming_the_kind_id() -> None:
    """The merged contract without the merged binding fails, naming the unbound kind.

    A kernel that quietly skipped the unbound kind would build a layer that can
    parse no element, and every consumer would report an empty layer rather than a
    defect.
    """
    with pytest.raises(ModelRegistryError, match="kind:synthetic.synthetic"):
        build_model_registry(contract=merged_contract(), binding=load_binding())


def test_a_kind_bound_to_something_that_is_not_a_pydantic_model_is_refused() -> None:
    binding = copy.deepcopy(load_binding())
    binding["kinds"]["kind:swc.swc"] = {"module": "swcraft_tools.schema", "class": "ModelElement"}
    build_model_registry(contract=load_contract(), binding=binding)  # a model: accepted

    binding["kinds"]["kind:swc.swc"] = {"module": "swcraft_tools.identifier", "class": "is_valid_identifier"}
    with pytest.raises(ModelRegistryError, match="not a Pydantic model"):
        build_model_registry(contract=load_contract(), binding=binding)


def test_a_layer_with_no_top_level_kind_is_refused() -> None:
    contract = copy.deepcopy(load_contract())
    sequences = next(layer for layer in contract["layers"] if layer["name"] == "sequences")
    for kind in sequences["kinds"]:
        kind["memberOnly"] = True
    with pytest.raises(ModelRegistryError, match="no top-level element kind"):
        build_model_registry(contract=contract, binding=load_binding())


# ---------------------------------------------------------------------------
# The merged contract: a sixteenth layer with no adapter field
# ---------------------------------------------------------------------------


def test_the_merged_contract_yields_one_layer_more_than_the_shipped_one(merged: ModelRegistry) -> None:  # noqa: F811 - the imported fixture
    assert len(merged.layers) == len(production_registry().layers) + 1 == 16
    assert merged.layer_names[-1] == "synthetic"


def test_the_synthetic_layer_has_no_snapshot_attribute(merged: ModelRegistry) -> None:  # noqa: F811 - the imported fixture
    """A layer the binding gives no ``snapshotAttributes`` row is allowed, not refused.

    ``ModelSnapshot`` gets a field per *bound* attribute, and a layer with none
    simply has no field: that is how a layer survives an adapter that predates it.
    """
    assert merged.layer("synthetic").snapshot_attribute is None
    assert [layer.name for layer in merged.layers if layer.snapshot_attribute is None] == ["synthetic"]


def test_the_synthetic_layer_carries_its_bound_class_and_storage(merged: ModelRegistry) -> None:  # noqa: F811 - the imported fixture
    facts = merged.layer("synthetic")
    assert facts.element_annotation is SyntheticElement
    assert facts.storage == StorageRecord("synthetic", "flat", ".yaml", "name")
    assert merged.bound_class("synthetic") is SyntheticElement
    assert merged.kind_of_model(SyntheticElement) is merged.kind("synthetic")


def test_the_synthetic_layers_reference_is_published(merged: ModelRegistry) -> None:  # noqa: F811 - the imported fixture
    """The synthetic layer's one reference field, in the same shape as the thirty-four shipped ones."""
    edges = {edge.field_id: edge for edge in merged.references()}
    assert len(edges) == 35
    synthetic = edges["field:synthetic.synthetic.composition"]
    assert (synthetic.source_layer, synthetic.target_layer, synthetic.target_identity_field) == (
        "synthetic",
        "compositions",
        "name",
    )


def test_the_shipped_references_are_the_seventeen_the_contract_declares() -> None:
    """Every published reference is a field the contract declares one on, in contract order."""
    registry = production_registry()
    declared = [
        field["id"]
        for layer in load_contract()["layers"]
        for kind in layer["kinds"]
        for field in kind["fields"]
        if "reference" in field
    ]
    assert [edge.field_id for edge in registry.references()] == declared
    # The reference fields the shipped contract declares; a contract adding or
    # retiring one moves it.
    assert len(declared) == 34


# ---------------------------------------------------------------------------
# Relations: the edges an identity lookup cannot express
# ---------------------------------------------------------------------------


def _into_requirements(field_id: str, source_layer: str) -> tuple[str, str, str, str, str, str]:
    """One of the thirteen ``versioned-list-values`` relations into the requirements layer."""
    return (field_id, source_layer, "requirements", "requirement", "id", "versioned-list-values")


def test_the_shipped_relations_are_the_sixteen_declared_on_their_fields() -> None:
    """In contract order, and every one of them carrying its declared target."""
    registry = production_registry()
    assert [
        (edge.field_id, edge.source_layer, edge.target_layer, edge.target_kind, edge.target_field, edge.resolution)
        for edge in registry.relations()
    ] == [
        ("field:swc.swc.memory", "swc", "hardware", "memory", "name", "map-keys"),
        (
            "field:swc.swc.data_type_mappings",
            "swc",
            "mapping_sets",
            "mapping_set",
            "name",
            "list-values",
        ),
        _into_requirements("field:swc.swc.satisfies", "swc"),
        _into_requirements("field:swc.port.satisfies", "swc"),
        _into_requirements("field:swc.runnable.satisfies", "swc"),
        _into_requirements("field:interfaces.sender_receiver.satisfies", "interfaces"),
        _into_requirements("field:interfaces.client_server.satisfies", "interfaces"),
        _into_requirements("field:interfaces.external_interface.satisfies", "interfaces"),
        _into_requirements("field:requirements.requirement.derived_from", "requirements"),
        _into_requirements("field:compositions.composition.satisfies", "compositions"),
        _into_requirements("field:tasks.task.satisfies", "tasks"),
        _into_requirements("field:hardware.processor.satisfies", "hardware"),
        _into_requirements("field:hardware.core.satisfies", "hardware"),
        ("field:hardware.memory.accessible", "hardware", "hardware", "core", "name", "list-values"),
        _into_requirements("field:hardware.memory.satisfies", "hardware"),
        _into_requirements("field:hardware.partition.satisfies", "hardware"),
    ]


def test_no_relation_resolves_a_scalar_field_any_more() -> None:
    """``resolve_field_value`` is bound by nothing, and the callable stays.

    ``field-value`` is still one of the shapes the meta-schema's closed
    ``resolution`` enum admits, and ``relations.py`` is a leaf whose vocabulary
    keeps its resolver; what is asserted is that no relation declares the shape
    and the binding names it nowhere.
    """
    assert [edge.resolution for edge in production_registry().relations() if edge.resolution == "field-value"] == []
    assert callable(relations.resolve_field_value)
    assert "resolve_field_value" not in {row["callable"] for row in load_binding()["relations"].values()}


def test_no_relation_reaches_the_published_field_descriptor() -> None:
    """``discover`` output carries no ``relation``, the reason it is not a ``reference``.

    The wire descriptor carries a ``reference`` and nothing beside it; widening it
    would change shipped protocol bytes. The frozen-table comparison already fails
    on such a change; this states the guarantee.
    """
    published = {name for spec in FIELD_ANNOTATIONS.values() for name in vars(spec)}
    assert "relation" not in published
    assert {field.name for field in fields(reg.FieldAnnotation)} == {"description", "unit", "reference", "immutable"}
    accessible = FIELD_ANNOTATIONS[("memory", "accessible")]
    assert accessible.reference is None
    assert production_registry().field_facts("memory", "accessible").relation is not None


def test_a_relation_is_published_on_the_field_that_declares_it() -> None:
    """The published fact rides the field, which is what the coverage gate reaches."""
    registry = production_registry()
    facts = registry.field_facts("memory", "accessible")
    assert facts is not None and facts.relation is not None
    assert facts.relation.field_id == "field:hardware.memory.accessible"
    assert registry.field_facts("memory", "size") is not None
    assert registry.field_facts("memory", "size").relation is None


def _relation(field_id: str) -> Any:
    return next(edge for edge in production_registry().relations() if edge.field_id == field_id)


@pytest.mark.parametrize(
    ("field_id", "element", "expected"),
    [
        (
            "field:swc.swc.memory",
            lambda: SWComponent(name="A", memory={"ram": 1024, "rom": 2048}),
            ("ram", "rom"),
        ),
        (
            "field:swc.swc.satisfies",
            lambda: SWComponent(name="A", satisfies=["R-1@2", "R-2", "R-3@x"]),
            ("R-1", "R-2", "R-3"),
        ),
        (
            "field:requirements.requirement.derived_from",
            lambda: Requirement(
                id="R-4",
                title="t",
                description="d",
                version=1,
                source="architecture",
                derived_from=["R-1@1", "hardware:CORE0"],
            ),
            ("R-1",),
        ),
        (
            "field:hardware.memory.accessible",
            lambda: Memory(name="RAM0", kind="memory", type="RAM", size=1024, accessible=["CORE0"], threshold=0.8),
            ("CORE0",),
        ),
    ],
    ids=["swc.memory", "swc.satisfies", "requirement.derived_from", "memory.accessible"],
)
def test_each_bound_resolver_reads_its_own_source_field(field_id: str, element: Any, expected: tuple[Any, ...]) -> None:
    """The resolver arrives bound to its field, so the caller passes the element alone.

    ``versioned-list-values`` yields the text before a member's first ``@`` and
    skips an element reference.
    """
    assert tuple(_relation(field_id).resolver(element())) == expected


def test_a_resolver_reports_a_key_no_element_answers_to() -> None:
    """Unconditional, and that is ``impact.py``'s documented behavior, not a gap.

    The complaint about an undeclared pool belongs to ``check_resource_budgets``. A
    resolver that filtered against the model would move the finding out of the
    check that owns it and would need the whole model to answer about one element.
    """
    swc = SWComponent(name="A", memory={"no_such_pool": 8})
    assert tuple(_relation("field:swc.swc.memory").resolver(swc)) == ("no_such_pool",)


def test_an_empty_source_value_resolves_to_no_key() -> None:
    """Naming nothing and naming something absent are different statements."""
    assert tuple(_relation("field:swc.swc.memory").resolver(SWComponent(name="A"))) == ()
    empty = Requirement(id="R-1", title="t", description="d", version=1, source="architecture")
    assert tuple(_relation("field:requirements.requirement.derived_from").resolver(empty)) == ()
    assert tuple(_relation("field:swc.swc.satisfies").resolver(SWComponent(name="A"))) == ()


def test_an_unbound_relation_fails_construction_naming_the_field() -> None:
    """A declared relation nothing resolves would be a topology nothing walks.

    The edge would never be built and nothing would fail, which is why the binding
    row is required rather than looked up lazily.
    """
    binding = copy.deepcopy(load_binding())
    del binding["relations"]["field:hardware.memory.accessible"]
    with pytest.raises(ModelRegistryError, match="field:hardware.memory.accessible"):
        build_model_registry(contract=load_contract(), binding=binding)


def test_a_resolver_bound_to_a_field_that_declares_no_relation_is_refused() -> None:
    """The mirror direction, which would otherwise rot in silence."""
    binding = copy.deepcopy(load_binding())
    binding["relations"]["field:tasks.task.period"] = {
        "module": "swcraft_tools.relations",
        "callable": "resolve_field_value",
    }
    with pytest.raises(ModelRegistryError, match="declare no relation"):
        build_model_registry(contract=load_contract(), binding=binding)


def _field_decl(contract: dict[str, Any], field_id: str) -> dict[str, Any]:
    for layer in contract["layers"]:
        for kind in layer["kinds"]:
            for field in kind["fields"]:
                if field["id"] == field_id:
                    return field
    raise AssertionError(field_id)


@pytest.mark.parametrize(
    ("field_id", "shape"),
    [("field:swc.swc.memory", "map[string, integer]"), ("field:swc.swc.satisfies", "list[string]")],
    ids=["map", "list"],
)
def test_a_reference_declared_on_a_collection_field_is_refused(field_id: str, shape: str) -> None:
    """The hazard the meta-schema cannot state, closed at the kernel.

    ``fieldDecl`` forbids ``reference`` and ``relation`` *together* and says
    nothing about a field holding many values. ``query/edges._keys`` would read a
    reference's key as the field's OWN value, the whole collection, and the
    traversal would produce no edge, indistinguishable from a model without such an
    element. So it is a construction failure naming the field and its shape. The
    relation is dropped in each case so that the exclusion is not what refuses the
    document.
    """
    contract = copy.deepcopy(load_contract())
    field = _field_decl(contract, field_id)
    field.pop("relation")
    field["reference"] = {"layer": "swc", "identityField": "name"}
    binding = copy.deepcopy(load_binding())
    del binding["relations"][field_id]

    with pytest.raises(ModelRegistryError) as raised:
        build_model_registry(contract=contract, binding=binding)

    message = str(raised.value)
    assert field_id in message
    assert shape in message


def test_a_reference_on_a_scalar_field_is_still_built() -> None:
    """The positive control: the guard reads the shape, not the presence of a reference."""
    registry = build_model_registry(contract=load_contract(), binding=load_binding())
    assert [edge.field_id for edge in registry.references() if edge.field_id == "field:tasks.task.partition"] == [
        "field:tasks.task.partition"
    ]


def test_a_relation_naming_an_undeclared_target_field_is_refused() -> None:
    """It would resolve keys forever and match nothing, which looks like an empty model."""
    contract = copy.deepcopy(load_contract())
    _relation_decl(contract, "field:hardware.memory.accessible")["field"] = "names"
    with pytest.raises(ModelRegistryError, match="declares no such field"):
        build_model_registry(contract=contract, binding=load_binding())


def test_a_relation_naming_an_undeclared_target_kind_is_refused() -> None:
    contract = copy.deepcopy(load_contract())
    _relation_decl(contract, "field:hardware.memory.accessible")["kind"] = "cpu"
    with pytest.raises(ModelRegistryError, match="undeclared"):
        build_model_registry(contract=contract, binding=load_binding())


def test_a_relation_naming_the_wrong_layer_for_its_kind_is_refused() -> None:
    """Both halves of the target are checked, not just the one a lookup would use."""
    contract = copy.deepcopy(load_contract())
    _relation_decl(contract, "field:hardware.memory.accessible")["layer"] = "tasks"
    with pytest.raises(ModelRegistryError, match="belongs to layer"):
        build_model_registry(contract=contract, binding=load_binding())


def test_a_relation_bound_to_something_that_is_not_callable_is_refused() -> None:
    binding = copy.deepcopy(load_binding())
    binding["relations"]["field:hardware.memory.accessible"] = {
        "module": "swcraft_tools.relations",
        "callable": "__doc__",
    }
    with pytest.raises(ModelRegistryError, match="not callable"):
        build_model_registry(contract=load_contract(), binding=binding)


def test_a_resolution_over_the_wrong_shape_is_reported_rather_than_returning_nothing() -> None:
    """The contract and the bound class have disagreed; an empty answer would hide it.

    ``resolve_list_values`` refuses a ``str`` although a string is a sequence:
    iterating one yields characters, and an SWC named ``Speed`` would resolve
    to five targets that read as plausible model names.
    """
    task = Task(name="T", period=0.01, priority=1, partition="PARTITION0")
    with pytest.raises(relations.RelationResolutionError, match="not a mapping"):
        relations.resolve_map_keys(task, "partition")
    with pytest.raises(relations.RelationResolutionError, match="not a list of members"):
        relations.resolve_list_values(task, "name")


def test_an_absent_value_resolves_to_no_key_rather_than_refusing() -> None:
    """``None`` names nothing -- for a map, for a list, and for a scalar alike.

    An optional relation field left unset contributes no edge rather than failing
    a whole traversal.
    """
    absent = SimpleNamespace(core=None, tags=None, name=None)

    assert tuple(relations.resolve_map_keys(absent, "core")) == ()
    assert tuple(relations.resolve_list_values(absent, "tags")) == ()
    assert tuple(relations.resolve_field_value(absent, "name")) == ()


def test_a_duplicate_element_kind_name_is_refused_naming_the_kind() -> None:
    """Two contract kinds sharing a ``kind`` name are refused.

    The second would overwrite the first in ``ModelRegistry._kinds``, so every
    ``kind()``, ``bound_class()`` and ``member_of`` lookup for that name would
    answer about the wrong element.
    """
    contract = copy.deepcopy(load_contract())
    layers = {layer["name"]: layer for layer in contract["layers"]}
    borrowed = copy.deepcopy(layers["requirements"]["kinds"][0])
    borrowed["id"] = "kind:compositions.requirement"
    layers["compositions"]["kinds"].append(borrowed)

    binding = copy.deepcopy(load_binding())
    binding["kinds"]["kind:compositions.requirement"] = binding["kinds"]["kind:requirements.requirement"]

    with pytest.raises(ModelRegistryError, match="duplicate element-kind name 'requirement'"):
        build_model_registry(contract=contract, binding=binding)


def test_two_layers_sharing_a_name_or_a_storage_directory_are_refused() -> None:
    """Neither ``contract.schema.json`` nor the meta-schema can express this.

    Both constrain one layer declaration at a time. A duplicate ``name`` silently
    loses a row from every layer-keyed structure the kernel builds, and a duplicate
    ``storage.directory`` makes ``session._layer_of_directory`` -- the commit gate's
    fail-closed path -- resolve a written file to the first declaring layer.
    """
    contract = copy.deepcopy(load_contract())
    contract["layers"].append(copy.deepcopy(contract["layers"][0]))
    with pytest.raises(ModelRegistryError, match="duplicate layer name"):
        build_model_registry(contract=contract, binding=load_binding())

    contract = copy.deepcopy(load_contract())
    duplicate = copy.deepcopy(contract["layers"][0])
    duplicate["name"] = f"{duplicate['name']}_twin"
    duplicate["id"] = f"{duplicate['id']}_twin"
    contract["layers"].append(duplicate)
    with pytest.raises(ModelRegistryError, match="both store elements in"):
        build_model_registry(contract=contract, binding=load_binding())

    contract = copy.deepcopy(load_contract())
    twin = copy.deepcopy(contract["layers"][0])
    twin["name"] = f"{twin['name']}_twin"
    twin["storage"]["directory"] = f"{twin['storage']['directory']}_twin"
    contract["layers"].append(twin)
    with pytest.raises(ModelRegistryError, match="duplicate layer id"):
        build_model_registry(contract=contract, binding=load_binding())


class TestTheDirectoryPolicy:
    """A directory of one or two segments, and the checks that land with it.

    The registry refuses two layers whose directories are equal, differ only in
    case, or one of which is a prefix of the other, segment by segment. The pairs
    below are built from a dictionary the meta-schema never saw, the case the
    case-only check exists for: ``contract.schema.json``'s lowercase pattern
    already keeps such a pair out of a schema-valid document.
    ``synthetic_support.OVERLAPPING_NESTED_LAYERS`` is the shape the prefix check
    refuses.
    """

    def test_two_sibling_nested_directories_are_accepted(self) -> None:
        registry = nested_registry(*SIBLING_NESTED_LAYERS)
        assert [registry.storage(name).directory for name, _ in SIBLING_NESTED_LAYERS] == ["nest/alpha", "nest/beta"]

    def test_two_equal_nested_directories_are_refused(self) -> None:
        with pytest.raises(ModelRegistryError, match="layers 'nest_alpha' and 'nest_beta' both store elements in"):
            nested_registry(("nest_alpha", "nest/alpha"), ("nest_beta", "nest/alpha"))

    @pytest.mark.parametrize(
        ("first", "second"),
        [("nest/alpha", "nest/Alpha"), ("nest/alpha", "Nest/alpha"), ("synthetic", "Synthetic")],
    )
    def test_two_directories_differing_only_in_case_are_refused(self, first: str, second: str) -> None:
        layers = [("nest_beta", second)] if first == "synthetic" else [("nest_alpha", first), ("nest_beta", second)]
        with pytest.raises(ModelRegistryError, match="differ only in case") as refused:
            nested_registry(*layers)
        assert f"'{second}'" in str(refused.value)

    def test_a_directory_inside_another_layers_directory_is_refused(self) -> None:
        with pytest.raises(ModelRegistryError, match="may not be a prefix of another's") as refused:
            nested_registry(*OVERLAPPING_NESTED_LAYERS)
        assert "'synthetic'" in str(refused.value)
        assert "'synthetic/alpha'" in str(refused.value)

    @pytest.mark.parametrize(
        ("first", "second"),
        [("nest", "nest/alpha"), ("nest/alpha", "nest"), ("nest", "Nest/alpha")],
    )
    def test_a_prefix_is_refused_whichever_layer_is_declared_first_and_in_any_case(
        self, first: str, second: str
    ) -> None:
        with pytest.raises(ModelRegistryError, match="may not be a prefix of another's"):
            nested_registry(("nest_alpha", first), ("nest_beta", second))

    def test_a_shared_leading_text_that_is_no_whole_segment_is_no_prefix(self) -> None:
        registry = nested_registry(("nest_alpha", "nest/alpha"), ("nest_beta", "nest/alphabet"))
        assert registry.storage("nest_beta").directory == "nest/alphabet"

    def test_the_shipped_type_layers_are_siblings_under_a_directory_no_layer_holds(self) -> None:
        registry = production_registry()
        directories = {registry.storage(name).directory for name in registry.layer_names}
        assert "data_types" not in directories
        assert {
            "data_types/application",
            "data_types/implementation",
            "data_types/base",
            "data_types/mapping_sets",
        } <= directories


def test_two_layers_sharing_a_derived_join_token_are_refused() -> None:
    """The key `_check_layer_declarations` does not reach.

    `session._touched_key` is derived -- `snapshotAttributes` falling back to the
    layer name -- so a collision is invisible to the declared-key guards above. It
    is **fail-open in the commit gate**: `_touched_identities` builds its
    dictionary by assignment, so one layer's reviewed identities are dropped and
    `_is_explained` answers that layer's written files out of the other layer's
    set, saying a file is explained by a change that never touched it.

    Exercised here: a layer *name* equal to another layer's bound attribute; a
    duplicated `snapshotAttributes` *value* is the next test's, and a duplicated
    declared token `test_two_layers_declaring_the_same_token_are_refused`'s.
    """
    contract = copy.deepcopy(load_contract())
    twin = copy.deepcopy(contract["layers"][0])
    twin["name"] = "swcs"  # `swc`'s bound snapshot attribute; no attribute of its own
    twin["id"] = "layer:swcs_twin"
    twin["storage"]["directory"] = "swcs_twin"
    twin["token"] = "swcs_twin"  # so that the token guard is not what answers
    contract["layers"].append(twin)
    with pytest.raises(ModelRegistryError, match="share the touched-identity key 'swcs'"):
        build_model_registry(contract=contract, binding=load_binding())


def test_two_layers_bound_to_the_same_snapshot_attribute_are_refused() -> None:
    """A duplicated `snapshotAttributes` value gives two layers the one touched-identity key."""
    binding = copy.deepcopy(load_binding())
    binding["snapshotAttributes"]["layer:interfaces"] = "swcs"  # `swc`'s bound attribute
    with pytest.raises(ModelRegistryError, match="share the touched-identity key 'swcs'"):
        build_model_registry(contract=load_contract(), binding=binding)


def _added_layer(contract: dict, *, source: str, name: str, **overrides: object) -> dict:
    """A deep copy of *source* re-keyed as a brand-new layer named *name*.

    Every identifier the registry indexes by is rewritten, so that the only
    collision a test creates is the one it is about; otherwise the twin trips
    `duplicate element-kind name` first and the assertion passes on the wrong
    refusal.

    *source* must be a layer with one top-level kind, no member kinds, no
    collection and no placement field: re-keying those would mean rewriting every
    cross-reference between them. The shape is asserted, so a caller reaching for a
    richer layer is told to widen this deliberately.

    An override whose value is `None` REMOVES the key, which is how a caller asks
    for a layer that declares no token at all.
    """
    # No shipped layer has that plain shape, so `source="synthetic"` borrows the
    # fixture layer.
    candidates = [*contract["layers"], *load_synthetic_layer()["layers"]]
    layer = copy.deepcopy(next(entry for entry in candidates if entry["name"] == source))
    assert "placement" not in layer, f"{source}: _added_layer cannot re-key a placement field"
    assert len(layer["kinds"]) == 1, f"{source}: _added_layer cannot re-key a multi-kind layer"
    kind = layer["kinds"][0]
    assert "memberOf" not in kind and not any("collection" in field for field in kind["fields"]), (
        f"{source}: _added_layer cannot re-key membership or a collection"
    )

    layer["name"] = name
    layer["id"] = f"layer:{name}"
    layer["storage"]["directory"] = name
    kind["kind"] = f"{name}_{kind['kind']}"
    kind["id"] = f"kind:{name}.{kind['kind']}"
    for field in kind["fields"]:
        field["id"] = f"field:{name}.{kind['kind']}.{field['name']}"
    for key, value in overrides.items():
        if value is None:
            layer.pop(key, None)
        else:
            layer[key] = value
    return layer


def test_two_layers_declaring_the_same_token_are_refused() -> None:
    """The declared token is unique across the contract, and the refusal names both layers.

    `contract.schema.json` constrains one layer declaration at a time. A collision
    merges two layers into one section of `swcraft impact`'s report, which fails
    nothing and is invisible in the output. Both layers are named because the
    contract does not say which one is the newcomer.
    """
    contract = copy.deepcopy(load_contract())
    contract["layers"].append(
        # `swc`'s own declared token, on a layer that is otherwise entirely its own.
        _added_layer(contract, source="synthetic", name="widgets", displayOrder=99, token="swc")
    )

    with pytest.raises(ModelRegistryError) as raised:
        build_model_registry(contract=contract, binding=load_binding())
    message = str(raised.value)
    assert "swc" in message and "widgets" in message, message
    assert "both declare the token 'swc'" in message, message


def test_a_declared_token_collides_with_an_undeclared_layers_fallback() -> None:
    """The mixed case only the effective-token check reaches.

    Two declaring layers are caught above, two falling back by
    `_check_layer_declarations`' name uniqueness, since the fallback IS the name.
    One layer declaring the token another is simply named by is the shape a
    contract acquires while the key is optional.
    """
    contract = copy.deepcopy(load_contract())
    contract["layers"] += [
        # `gadget` declares nothing and falls back to its own name; `gadgets` declares it.
        _added_layer(contract, source="synthetic", name="gadget", displayOrder=98, token=None),
        _added_layer(contract, source="synthetic", name="gadgets", displayOrder=99, token="gadget"),
    ]

    with pytest.raises(ModelRegistryError, match="'gadget' and 'gadgets' both declare the token 'gadget'"):
        build_model_registry(contract=contract, binding=load_binding())


def test_a_layer_declaring_no_token_falls_back_to_its_own_name() -> None:
    """The optional key falls back to the layer's NAME.

    Deliberately not `snapshot_attribute`, the `deprecations`-owned adapter bridge
    this declaration exists to stop depending on: falling back to it would derive a
    live public output from a legacy binding section, and would answer `swcs` for
    `swc`.
    """
    stripped = copy.deepcopy(load_contract())
    for layer in stripped["layers"]:
        assert layer.pop("token") is not None, f"{layer['name']} declares no token"
    registry = build_model_registry(contract=stripped, binding=load_binding())

    assert [layer.token for layer in registry.layers] == list(registry.layer_names)
    assert registry.layer("swc").snapshot_attribute == "swcs"
    assert registry.layer("swc").token == "swc"


def test_the_declared_token_is_projected_onto_layer_facts() -> None:
    """``layerDecl.token`` reaches :attr:`LayerFacts.token`, for every layer.

    Written out rather than read from the contract, since the projection's expected
    value may not be the document it projects: these are the values
    ``swcraft impact`` publishes as ``ElementRef.layer``.
    """
    registry = production_registry()
    assert {layer.name: layer.token for layer in registry.layers} == {
        "swc": "swc",
        "interfaces": "interface",
        "connectors": "connector",
        "implementation_types": "implementation_type",
        "requirements": "requirement",
        "compositions": "composition",
        "tasks": "task",
        "sequences": "sequence",
        "hardware": "hardware",
        "mapping_sets": "mapping_set",
        "base_types": "base_type",
        "application_types": "application_type",
        "units": "unit",
        "compu_methods": "compu_method",
        "data_constraints": "data_constraint",
    }


def test_an_aliased_identity_field_is_refused_at_construction() -> None:
    """The assumption three readers make, turned into a refusal.

    `model_state._read_state`, `differ.diff_layer`'s `attrgetter` and
    `session`'s identity index all read the identity field off an element as a
    plain Python attribute, so all three assume the contract's field *name* is
    the attribute. `binding.fieldNames` exists because the two can differ
    (`connector.from` -> `from_`); an aliased identity would surface as an
    `AttributeError` while loading a model, far from the declaration that caused
    it.
    """
    binding = copy.deepcopy(load_binding())
    binding["fieldNames"]["field:tasks.task.name"] = "name_"

    with pytest.raises(ModelRegistryError, match="an identity field may not be aliased"):
        build_model_registry(contract=load_contract(), binding=binding)


def test_kind_of_model_answers_none_for_a_class_no_layer_declares() -> None:
    """The `None` return for a class no layer declares.

    `impact` and `differ` both branch on it, so a rewrite that raised instead would
    turn a foreign element into a crash rather than into "not a declared kind".
    """
    registry = production_registry()

    assert registry.kind_of_model(Task) is not None
    assert registry.kind_of_model(SyntheticElement) is None


def test_a_binding_naming_a_module_that_does_not_import_is_refused() -> None:
    """Both import-resolving sites refuse a module that does not import.

    The message they raise is the only thing that tells an author which binding
    row is wrong.
    """
    binding = copy.deepcopy(load_binding())
    binding["kinds"]["kind:tasks.task"] = {"module": "swcraft_tools.no_such_module", "class": "Task"}
    with pytest.raises(ModelRegistryError, match="which does not import"):
        build_model_registry(contract=load_contract(), binding=binding)

    binding = copy.deepcopy(load_binding())
    binding["relations"]["field:hardware.memory.accessible"] = {
        "module": "swcraft_tools.no_such_module",
        "callable": "resolve_list_values",
    }
    with pytest.raises(ModelRegistryError, match="which does not import"):
        build_model_registry(contract=load_contract(), binding=binding)


def test_the_resolvers_read_an_attribute_off_whatever_they_are_handed() -> None:
    """No import from ``swcraft_tools`` at all -- the generic core's deepest leaf.

    A layer whose class is bound from outside the package must resolve exactly as
    the shipped ones do, so the resolvers may not know ``schema.py`` exists.
    """
    source = (REPO_ROOT / "packages" / "tools" / "src" / "swcraft_tools" / "relations.py").read_text(encoding="utf-8")
    imported = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("swcraft_tools")
    ]
    assert imported == []


def _relation_decl(contract: dict[str, Any], field_id: str) -> dict[str, Any]:
    for layer in contract["layers"]:
        for kind in layer["kinds"]:
            for field in kind["fields"]:
                if field["id"] == field_id:
                    return field["relation"]
    raise AssertionError(field_id)


# ---------------------------------------------------------------------------
# Pure path composition
# ---------------------------------------------------------------------------


def test_pure_composition_reproduces_every_layers_composed_path() -> None:
    """Layer by layer, the kernel and the guarded composer agree on a legal input.

    ``swc`` is included with its group, because it is the one layer whose path
    has a directory between the layer and the file and therefore the one the
    two composers could disagree about.
    """
    registry = production_registry()
    for name in registry.layer_names:
        placement = {"group": "sensors"} if registry.storage(name).is_recursive else None
        identity = "REQ-1" if name == "requirements" else "Element"
        assert registry.compose_path(name, identity, placement) == reg.REGISTRY.compose_path(name, identity, placement)

    assert registry.compose_path("swc", "SpeedSensor", {"group": "sensors"}) == "swc/sensors/SpeedSensor.yaml"
    assert registry.compose_path("requirements", "REQ-1") == "requirements/REQ-1.yaml"


@pytest.mark.parametrize("group", [".", "a\nb", "R" * 300])
def test_pure_composition_accepts_a_placement_the_guarded_composer_refuses(group: str) -> None:
    """The asymmetry the kernel exists to preserve, asserted from both sides.

    The pure composer accepts a bare ``.``, a control-character and an over-long
    ``group``, while ``editing/registry.Registry.compose_path`` refuses all three: the
    policy is a separate question (``path_refusal``), not part of composing. This test
    fails if a guard is ever added to the pure composer.

    Accepting is not keeping the value as a segment: the composer builds its answer
    as one ``Path``, so the bare ``.`` contributes no segment and composes
    ``swc/X.yaml``.
    """
    expected = "swc/X.yaml" if group == "." else f"swc/{group}/X.yaml"
    assert production_registry().compose_path("swc", "X", {"group": group}) == expected
    with pytest.raises(reg.PathSegmentError):
        reg.REGISTRY.compose_path("swc", "X", {"group": group})


def test_pure_composition_refuses_a_nesting_layer_with_no_placement_value() -> None:
    with pytest.raises(ModelRegistryError, match="needs a 'group' placement value"):
        production_registry().compose_path("swc", "X")


def test_the_free_composer_is_the_one_the_registry_delegates_to() -> None:
    """``compose_storage_path`` over a record no registry holds — the perturbation seam.

    ``editing/registry.py``'s guarded composer runs against registries built
    from *mutated* storage records that belong to no :class:`ModelRegistry` at
    all, so the composition rule has to be reachable as a free function over a
    record.
    """
    record = StorageRecord("elsewhere", "folder", ".json", "name")
    assert compose_storage_path(record, "X", {"folder": "f"}) == "elsewhere/f/X.json"
    assert compose_storage_path(StorageRecord("flat", "flat", ".yaml", "name"), "X") == "flat/X.yaml"


def test_the_composed_path_does_not_depend_on_the_hosts_path_flavour(monkeypatch: pytest.MonkeyPatch) -> None:
    """A backslash inside a placement value stays inside that segment, on every host.

    The composed path is a file name and the element order key, so it must not
    depend on which concrete ``Path`` the host has: on Windows a backslash parses
    as a separator, and ``swc/a\\b/Foo.yaml`` would compose ``swc/a/b/Foo.yaml``
    there and ``swc/a\\b/Foo.yaml`` everywhere else. Measured by handing the module
    the Windows flavour: the composer parses a ``PurePosixPath`` and never the name
    ``Path``, so the answer is unchanged. Only a composer caller that asks no
    policy reaches such a value — the editing protocol refuses a separator.
    """
    from pathlib import PureWindowsPath

    import swcraft_tools.model_registry as model_registry_module

    swc = production_registry().storage("swc")
    # `raising=False`: the module needs no concrete `Path` at all once it parses a `PurePosixPath`.
    monkeypatch.setattr(model_registry_module, "Path", PureWindowsPath, raising=False)

    assert compose_storage_path(swc, "Foo", {"group": "a\\b"}) == "swc/a\\b/Foo.yaml"


def test_a_placement_value_that_is_no_segment_composes_no_segment() -> None:
    """An empty or bare-``.`` placement value composes the file, ``swc/{name}.yaml``, by construction.

    Joining the parts with ``"/"`` would compose ``swc//Foo.yaml`` for an empty
    value, a spelling no file has that sorts in front of every group directory
    (``/`` is 0x2F); the answer is one ``Path`` over the joined parts, spelled
    ``as_posix()``.

    One ``Path`` over the joined string, and **not** a ``Path`` join per part --
    the ``/abs`` row is why. A per-part join re-roots on a value that parses as
    absolute (``Path("swc") / "/abs"`` is ``/abs``, and on Windows a ``C:`` part is
    a drive). The composer still validates nothing -- ``/abs`` is refused by the
    guard in front of it and by the writers' own segment check, never here -- and
    it keeps its one refusal, a nesting record with no placement value at all.
    """
    swc = production_registry().storage("swc")
    assert compose_storage_path(swc, "Foo", {"group": "sensors"}) == "swc/sensors/Foo.yaml"
    assert compose_storage_path(swc, "Foo", {"group": ""}) == "swc/Foo.yaml"
    assert compose_storage_path(swc, "Foo", {"group": "."}) == "swc/Foo.yaml"
    assert compose_storage_path(swc, "Foo", {"group": "/abs"}) == "swc/abs/Foo.yaml"
    assert production_registry().compose_path("swc", "Foo", {"group": ""}) == "swc/Foo.yaml"
    for placement in (None, {}):
        with pytest.raises(ModelRegistryError, match="needs a 'group' placement value"):
            compose_storage_path(swc, "Foo", placement)


def test_the_synthetic_layers_path_composes_with_no_production_edit(merged: ModelRegistry) -> None:  # noqa: F811 - the imported fixture
    assert merged.compose_path("synthetic", "S1") == "synthetic/S1.yaml"


# ---------------------------------------------------------------------------
# The injection seam
# ---------------------------------------------------------------------------


def test_current_registry_is_the_production_one_outside_a_block() -> None:
    assert current_registry() is production_registry()


def test_use_registry_sets_and_restores(merged: ModelRegistry) -> None:  # noqa: F811 - the imported fixture
    before = current_registry()
    with use_registry(merged) as active:
        assert active is merged
        assert current_registry() is merged
    assert current_registry() is before


def test_use_registry_restores_when_the_block_raises(merged: ModelRegistry) -> None:  # noqa: F811 - the imported fixture
    before = current_registry()
    with pytest.raises(RuntimeError, match="deliberate"), use_registry(merged):
        raise RuntimeError("deliberate")
    assert current_registry() is before


def _layer_count(registry: ModelRegistry | None = None) -> int:
    """A helper written the way every migrated one is: resolved in the body."""
    registry = registry or current_registry()
    return len(registry.layers)


def test_a_registry_none_parameter_resolves_at_call_time_and_not_at_definition_time(
    merged: ModelRegistry,  # noqa: F811 - the imported fixture
) -> None:
    """The assertion is the *pair* of calls, and a single call would not make it.

    A default-argument expression (``registry: ModelRegistry = current_registry()``)
    is evaluated once, when the module is imported, and would answer ``15`` in
    both calls below. Switching the context between two calls of the same helper
    is what tells the two spellings apart.
    """
    assert _layer_count() == 15
    with use_registry(merged):
        assert _layer_count() == 16
    assert _layer_count() == 15

    # And an explicitly passed registry still wins over the active context.
    with use_registry(merged):
        assert _layer_count(production_registry()) == 15


def test_no_default_argument_expression_captures_a_registry() -> None:
    """The rule stated over the source, so a future helper cannot reintroduce the bug.

    ``registry: ModelRegistry | None = None`` is the only admissible spelling of
    the seam. A call in a default position — ``= current_registry()`` — binds
    the production contract at import and no context switch can reach it.
    """
    import ast

    for relative in ("model_registry.py", "editing/registry.py"):
        source = (REPO_ROOT / "packages" / "tools" / "src" / "swcraft_tools" / relative).read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            defaults = [*node.args.defaults, *[d for d in node.args.kw_defaults if d is not None]]
            offenders = [
                ast.unparse(default)
                for default in defaults
                if isinstance(default, ast.Call) and "registry" in ast.unparse(default.func)
            ]
            assert offenders == [], f"{relative}:{node.name} resolves a registry in a default argument: {offenders}"


# ---------------------------------------------------------------------------
# `editing/registry.py` as a projection
# ---------------------------------------------------------------------------


def test_the_production_projection_is_the_public_registry() -> None:
    """``REGISTRY`` keeps its identity: the concrete projection of the shipped contract."""
    assert reg.current() is reg.REGISTRY
    assert reg.current(production_registry()) is reg.REGISTRY


def test_the_projection_is_cached_per_model_registry(merged: ModelRegistry) -> None:  # noqa: F811 - the imported fixture
    first = reg.current(merged)
    assert reg.current(merged) is first
    assert first is not reg.REGISTRY
    assert merged_registry() is not merged  # a fresh kernel registry is a fresh projection
    assert reg.current(merged_registry()) is not first


def test_the_projection_resolves_the_context_when_no_registry_is_passed(merged: ModelRegistry) -> None:  # noqa: F811 - the imported fixture
    with use_registry(merged):
        assert reg.current() is reg.current(merged)
    assert reg.current() is reg.REGISTRY


def test_the_synthetic_layer_reaches_the_editing_registry(merged: ModelRegistry) -> None:  # noqa: F811 - the imported fixture
    """The projection is generic: the synthetic layer gets a descriptor with no source edit."""
    projection = reg.current(merged)
    assert projection.layer_names[-1] == "synthetic"
    descriptor = projection.layer("synthetic")
    assert [kind.kind for kind in descriptor.element_kinds] == ["synthetic"]
    assert descriptor.identity_field == "name"
    assert descriptor.snapshot_attribute == "synthetic"
    assert projection.compose_path("synthetic", "S1") == "synthetic/S1.yaml"


def test_a_one_description_perturbation_changes_exactly_that_descriptor() -> None:
    """A contract edit reaches the published descriptor, and reaches nothing else.

    The projection is only load-bearing if a change to the contract is *visible*
    in what ``discover`` publishes — and only safe if it is visible in nothing
    else. Both halves are asserted here over a temp contract that differs from
    the shipped one by one string.
    """
    contract = copy.deepcopy(load_contract())
    field = next(
        f
        for layer in contract["layers"]
        for kind in layer["kinds"]
        for f in kind["fields"]
        if f["id"] == "field:tasks.task.priority"
    )
    field["description"] = "A perturbed description."

    perturbed = reg.current(build_model_registry(contract=contract, binding=load_binding()))
    changed = perturbed.element_kind("task").get_field("priority")
    assert changed is not None and changed.description == "A perturbed description."

    def _rows(registry: reg.Registry) -> list[tuple[str, str, str | None]]:
        return [
            (kind.kind, descriptor.name, descriptor.description)
            for kind in registry.kinds.values()
            for descriptor in kind.fields
        ]

    differences = [
        (before, after) for before, after in zip(_rows(reg.REGISTRY), _rows(perturbed), strict=True) if before != after
    ]
    assert differences == [
        (("task", "priority", "Must be >= 0; higher is more urgent."), ("task", "priority", "A perturbed description."))
    ]


def test_the_storage_record_is_the_kernels_own_class() -> None:
    """``editing/registry.py`` re-exports the kernel's class: one class, not two."""
    assert reg.StorageRecord is StorageRecord
    assert reg.REGISTRY.storage("swc") == StorageRecord("swc", "group", ".yaml", "name")


def test_the_kernel_imports_nothing_from_the_editing_package() -> None:
    """The kernel imports nothing from the ``editing`` package.

    ``test_editing_package_boundaries.py`` sweeps every module outside
    ``editing/``; this states the same about the kernel, so that a reader of this
    file learns why the kernel is a leaf rather than a member of the package that
    consumes it.
    """
    import ast

    tree = ast.parse(Path(kernel.__file__).read_text(encoding="utf-8"))
    imported = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)} | {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    }
    assert [name for name in imported if name.startswith("swcraft_tools.editing")] == []
    assert "swcraft_tools.contract" in imported


def _member_kinds_declaring(*declared: dict[str, Any]) -> SimpleNamespace:
    """A stand-in registry whose member kinds ``k0``, ``k1``, … declare the optional fields of *declared*.

    Each dict maps a field name to its declared default; a name a dict leaves out
    is a field that kind does not declare optional with a default.
    """

    def kind(defaults: dict[str, Any]) -> SimpleNamespace:
        return SimpleNamespace(
            get_field=lambda name: (
                SimpleNamespace(required=False, has_default=True, default=defaults[name]) if name in defaults else None
            )
        )

    return SimpleNamespace(_kinds={f"k{index}": kind(defaults) for index, defaults in enumerate(declared)})


@pytest.mark.parametrize(
    ("member_defaults", "expected"),
    [
        pytest.param(({"swc": None, "instance": None},), ("swc", "instance"), id="null-default-in-the-one-kind"),
        pytest.param(({"swc": "A", "instance": None},), ("instance",), id="a-non-null-default-is-not-optional"),
        pytest.param(({"swc": None, "instance": None}, {"instance": None}), ("instance",), id="mixed-member-kinds"),
        pytest.param(({"instance": None}, {"swc": None, "instance": ""}), (), id="a-default-other-than-null"),
        pytest.param((), (), id="no-member-kind"),
    ],
)
def test_an_identity_field_is_optional_only_with_a_null_default_in_every_member_kind(
    member_defaults: tuple[dict[str, Any], ...], expected: tuple[str, ...]
) -> None:
    stand_in = _member_kinds_declaring(*member_defaults)
    answer = ModelRegistry.optional_identity_fields(
        stand_in,  # type: ignore[arg-type]
        ("swc", "instance", "runnable"),
        tuple(stand_in._kinds),
    )
    assert answer == expected


def test_the_projection_carries_the_kernels_optional_identity_fields() -> None:
    """The kernel decides the fact and ``editing/registry.py`` projects it: one answer on both sides."""
    registry = kernel.production_registry()
    composite = [c for c in registry.collections() if c.member_identity == "composite"]
    assert composite
    for collection in composite:
        projected = reg.REGISTRY.element_kind(collection.kind).get_field(collection.field).collection
        assert projected is not None
        assert projected.optional_identity_fields == registry.optional_identity_fields(
            collection.identity_fields, collection.member_kinds
        )


@pytest.mark.parametrize(
    ("identity", "expected"),
    [
        pytest.param({"swc": "A", "runnable": "Run"}, {"swc": "A", "instance": None, "runnable": "Run"}, id="two-keys"),
        pytest.param({"runnable": "Run"}, {"swc": None, "instance": None, "runnable": "Run"}, id="no-selector"),
        pytest.param({"swc": "A", "instance": None, "runnable": "Run"}, None, id="already-complete"),
        pytest.param({"swc": "A"}, None, id="a-required-field-missing"),
        pytest.param({"swc": "A", "runnable": "Run", "extra": 1}, None, id="a-key-outside-the-tuple"),
        pytest.param(["A", "Run"], None, id="not-an-object"),
    ],
)
def test_a_composite_identity_is_completed_only_by_its_optional_fields(identity: Any, expected: Any) -> None:
    answer = kernel.complete_composite_identity(identity, ("swc", "instance", "runnable"), ("swc", "instance"))
    if expected is None:
        assert answer is identity
    else:
        assert answer == expected
