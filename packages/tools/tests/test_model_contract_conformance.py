"""The model contract's conformance gate.

Where ``test_model_contract.py`` asks whether the artifacts are *well formed*, this module asks whether the
contract and the Python classes bound to it describe the **same model**, both ways, with perturbations that show
each gate failing. The registry's tables are projections of the contract, held by ``test_model_registry.py``, so
no gate here compares them.

The fixture half runs the gate against a small in-memory contract and fixture classes, which cover every branch of
``registry._type_name`` and every shape ``structural_projection`` reports with no fact of the real model, so a
perturbation may mutate anything. The shipped half runs it against ``model-contract.json`` and the classes
``binding.json`` names, and adds the contract's internal cross-references and the "no Python names in a structural
field" rule. There is no draft mode and no vacuous pass: an empty or partial ``fields`` array for a bound kind
whose class declares fields fails.

**What the perturbations do not reach:** no test counts a gate's failure branches or pins a table's labels, so a
comparison added with no perturbation of its own, or a deleted perturbation row, is caught by nothing here.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from typing import Any, Literal

import pytest
from model_contract_fixtures import (
    bound_classes,
    comparison_fields,
    contract_field_decls,
    contract_kind_names,
    kind_conformance_failures,
    load_binding,
    load_contract,
    member_of_failures,
    meta_schema_validator,
    placement_failures,
    shipped_contract,
    structural_conformance_failures,
    structural_projection,
    validation_messages,
)
from pydantic import BaseModel
from repo_paths import REPO_ROOT
from swcraft_tools import safety, schema
from typing_extensions import TypeAliasType

# ---------------------------------------------------------------------------
# The fixture model: a complete little schema the registry has never seen
# ---------------------------------------------------------------------------


#: The fixture stand-in for `schema.py`'s `InitValue`: a NAMED recursive type
#: alias, which the projection publishes as `value`. The bare recursive union
#: does not build, and the namedness is what the branch matches.
FixtureValue = TypeAliasType("FixtureValue", "bool | int | float | str | list[FixtureValue] | dict[str, FixtureValue]")


class FixtureEndpoint(BaseModel):
    """An object-valued field's target — the fixture stand-in for `ConnectorEndpoint`."""

    swc: str
    port: str


class FixturePart(BaseModel):
    """A list member identified by one of its own fields."""

    name: str
    kind: Literal["primary", "spare"] = "primary"


class FixtureAlpha(BaseModel):
    """One arm of a discriminated union, so `_union_discriminator` has something to find."""

    type: Literal["alpha"]
    value: int


class FixtureBeta(BaseModel):
    """The other arm."""

    type: Literal["beta"]
    value: int


class FixtureWidget(BaseModel):
    """The fixture's one top-level kind; every field exercises a branch of the projection.

    There is deliberately **no** `group` attribute — that is the placement
    field, reproducing `SWComponent`'s shape rather than an easier one.
    """

    name: str
    kind: Literal["widget"] = "widget"
    size: int
    ratio: float | None = None
    tags: dict[str, int] = {}
    parts: list[FixturePart] = []
    events: list[FixtureAlpha | FixtureBeta] = []
    anchor: FixtureEndpoint
    note: FixtureValue | None = None


class _WidgetWithAnExtraField(FixtureWidget):
    """`schema.py` grew a field and the contract did not hear about it."""

    colour: str = ""


class _WidgetWithoutSize(BaseModel):
    """`schema.py` lost a field the contract still declares."""

    name: str
    kind: Literal["widget"] = "widget"
    ratio: float | None = None
    tags: dict[str, int] = {}
    parts: list[FixturePart] = []
    events: list[FixtureAlpha | FixtureBeta] = []
    anchor: FixtureEndpoint
    note: FixtureValue | None = None


class _WidgetWithARetypedField(BaseModel):
    """`size` became a string."""

    name: str
    kind: Literal["widget"] = "widget"
    size: str
    ratio: float | None = None
    tags: dict[str, int] = {}
    parts: list[FixturePart] = []
    events: list[FixtureAlpha | FixtureBeta] = []
    anchor: FixtureEndpoint
    note: FixtureValue | None = None


class _WidgetWithARequiredRatio(BaseModel):
    """An optional field became required and lost its default."""

    name: str
    kind: Literal["widget"] = "widget"
    size: int
    ratio: float
    tags: dict[str, int] = {}
    parts: list[FixturePart] = []
    events: list[FixtureAlpha | FixtureBeta] = []
    anchor: FixtureEndpoint
    note: FixtureValue | None = None


class _WidgetThatMaterializedItsPlacement(FixtureWidget):
    """The failure `reader.read_swc_model_with_placement` exists to prevent: a field beside the directory."""

    group: str = ""


#: The fixture binding: contract kind identifier -> class, shaped like `binding.json`.
FIXTURE_CLASSES: dict[str, type[BaseModel]] = {
    "kind:widgets.widget": FixtureWidget,
    "kind:widgets.part": FixturePart,
    "kind:widgets.endpoint": FixtureEndpoint,
    "kind:widgets.alpha": FixtureAlpha,
    "kind:widgets.beta": FixtureBeta,
}

_PLACEMENT_DESCRIPTION = "Placement metadata: the value is the element's directory rather than a key in its file."


def mini_contract() -> dict[str, Any]:
    """A complete, meta-schema-valid contract for the fixture model.

    Every call builds fresh dicts and lists, so a perturbation cannot leak into
    the next test. It is a *whole* contract rather than a fragment, because a
    gate exercised against a shape the real contract does not have would prove
    nothing about the real contract.
    """
    return {
        "contractVersion": "1.0.0",
        "swcraftVersion": "0.2.0",
        "layers": [
            {
                "id": "layer:widgets",
                "name": "widgets",
                "optional": False,
                "identityField": "name",
                "storage": {
                    "directory": "widgets",
                    "nesting": "group",
                    "fileSuffix": ".yaml",
                    "filenameFrom": "name",
                },
                "placement": {
                    "kind": "widget",
                    "field": "group",
                    "type": "string",
                    "description": _PLACEMENT_DESCRIPTION,
                },
                "description": "The fixture layer.",
                "kinds": [
                    {
                        "id": "kind:widgets.widget",
                        "kind": "widget",
                        "memberOnly": False,
                        "fields": [
                            {
                                "id": "field:widgets.widget.name",
                                "name": "name",
                                "type": "string",
                                "required": True,
                                "immutable": True,
                            },
                            {
                                "id": "field:widgets.widget.group",
                                "name": "group",
                                "type": "string",
                                "required": True,
                                "immutable": True,
                                "placement": True,
                                "description": _PLACEMENT_DESCRIPTION,
                            },
                            {
                                "id": "field:widgets.widget.kind",
                                "name": "kind",
                                "type": "string",
                                "required": False,
                                "default": "widget",
                                "immutable": True,
                                "enum": ["widget"],
                            },
                            {
                                "id": "field:widgets.widget.size",
                                "name": "size",
                                "type": "integer",
                                "required": True,
                                "immutable": False,
                            },
                            {
                                "id": "field:widgets.widget.ratio",
                                "name": "ratio",
                                "type": "number",
                                "required": False,
                                "default": None,
                                "immutable": False,
                            },
                            {
                                "id": "field:widgets.widget.tags",
                                "name": "tags",
                                "type": "map[string, integer]",
                                "required": False,
                                "default": {},
                                "immutable": False,
                                "collection": {
                                    "kind": "map",
                                    "memberIdentity": "whole_value",
                                },
                            },
                            {
                                "id": "field:widgets.widget.parts",
                                "name": "parts",
                                "type": "list[part]",
                                "required": False,
                                "default": [],
                                "immutable": False,
                                "collection": {
                                    "kind": "list",
                                    "memberIdentity": "field",
                                    "identityField": "name",
                                    "memberKinds": ["part"],
                                },
                            },
                            {
                                "id": "field:widgets.widget.events",
                                "name": "events",
                                "type": "list[alpha | beta]",
                                "required": False,
                                "default": [],
                                "immutable": False,
                                "collection": {
                                    "kind": "list",
                                    "memberIdentity": "whole_value",
                                    "memberKinds": ["alpha", "beta"],
                                    "discriminatorField": "type",
                                },
                            },
                            {
                                "id": "field:widgets.widget.anchor",
                                "name": "anchor",
                                "type": "endpoint",
                                "required": True,
                                "immutable": False,
                                "elementKind": "endpoint",
                            },
                            {
                                "id": "field:widgets.widget.note",
                                "name": "note",
                                "type": "value",
                                "required": False,
                                "default": None,
                                "immutable": False,
                            },
                        ],
                    },
                    {
                        "id": "kind:widgets.part",
                        "kind": "part",
                        "memberOnly": True,
                        "memberOf": [{"kind": "widget", "field": "parts"}],
                        "fields": [
                            {
                                "id": "field:widgets.part.name",
                                "name": "name",
                                "type": "string",
                                "required": True,
                                "immutable": True,
                            },
                            {
                                "id": "field:widgets.part.kind",
                                "name": "kind",
                                "type": "string",
                                "required": False,
                                "default": "primary",
                                "immutable": False,
                                "enum": ["primary", "spare"],
                            },
                        ],
                    },
                    {
                        "id": "kind:widgets.endpoint",
                        "kind": "endpoint",
                        "memberOnly": True,
                        "memberOf": [{"kind": "widget", "field": "anchor"}],
                        "fields": [
                            {
                                "id": "field:widgets.endpoint.swc",
                                "name": "swc",
                                "type": "string",
                                "required": True,
                                "immutable": True,
                            },
                            {
                                "id": "field:widgets.endpoint.port",
                                "name": "port",
                                "type": "string",
                                "required": True,
                                "immutable": True,
                            },
                        ],
                    },
                    {
                        "id": "kind:widgets.alpha",
                        "kind": "alpha",
                        "discriminatorField": "type",
                        "memberOnly": True,
                        "memberOf": [{"kind": "widget", "field": "events"}],
                        "fields": [
                            {
                                "id": "field:widgets.alpha.type",
                                "name": "type",
                                "type": "string",
                                "required": True,
                                "immutable": True,
                                "enum": ["alpha"],
                            },
                            {
                                "id": "field:widgets.alpha.value",
                                "name": "value",
                                "type": "integer",
                                "required": True,
                                "immutable": True,
                            },
                        ],
                    },
                    {
                        "id": "kind:widgets.beta",
                        "kind": "beta",
                        "discriminatorField": "type",
                        "memberOnly": True,
                        "memberOf": [{"kind": "widget", "field": "events"}],
                        "fields": [
                            {
                                "id": "field:widgets.beta.type",
                                "name": "type",
                                "type": "string",
                                "required": True,
                                "immutable": True,
                                "enum": ["beta"],
                            },
                            {
                                "id": "field:widgets.beta.value",
                                "name": "value",
                                "type": "integer",
                                "required": True,
                                "immutable": True,
                            },
                        ],
                    },
                ],
            }
        ],
        "rules": [],
    }


def _widget(contract: dict[str, Any]) -> dict[str, Any]:
    """The fixture's one top-level kind declaration, for a perturbation to reach into."""
    return contract["layers"][0]["kinds"][0]


def _widget_layer_kind(contract: dict[str, Any], kind: str) -> dict[str, Any]:
    """One kind declaration of the fixture layer, by its bare name."""
    for declaration in contract["layers"][0]["kinds"]:
        if declaration["kind"] == kind:
            return declaration
    raise KeyError(kind)


def _widget_field(contract: dict[str, Any], name: str) -> dict[str, Any]:
    for field in _widget(contract)["fields"]:
        if field["name"] == name:
            return field
    raise KeyError(name)


# ---------------------------------------------------------------------------
# The harness against itself: the fixture contract conforms
# ---------------------------------------------------------------------------


def test_the_fixture_contract_is_a_valid_contract_document() -> None:
    """The mini contract is held to the same meta-schema as the shipped one."""
    assert validation_messages(meta_schema_validator(), mini_contract()) == []


def test_the_fixture_contract_conforms_to_the_fixture_classes() -> None:
    """The baseline every perturbation below is measured against."""
    assert structural_conformance_failures(mini_contract(), FIXTURE_CLASSES) == []


def test_the_fixture_covers_every_shape_the_projection_reports() -> None:
    """The fixture exercises each branch of the projection, so no comparison goes untested."""
    projection = structural_projection(FixtureWidget, contract_kind_names(mini_contract(), FIXTURE_CLASSES))
    assert projection["name"].type == "string"
    assert projection["size"].type == "integer"
    assert projection["ratio"].type == "number"
    assert projection["tags"].type == "map[string, integer]"
    assert projection["parts"].type == "list[part]"
    assert projection["events"].type == "list[alpha | beta]"
    assert projection["anchor"].type == "endpoint"
    assert projection["anchor"].element_kind == "endpoint"
    assert projection["note"].type == "value"
    assert projection["note"].element_kind is None
    assert projection["kind"].enum == ("widget",)
    assert projection["events"].discriminator_field == "type"
    assert projection["ratio"].has_default is True
    assert projection["ratio"].default is None
    assert projection["name"].has_default is False
    assert "group" not in projection


# ---------------------------------------------------------------------------
# The projection reproduces the registry's derivation, byte for byte
# ---------------------------------------------------------------------------


def _shipped_kind_names() -> dict[type[BaseModel], str]:
    return contract_kind_names(load_contract(), bound_classes())


def test_the_projection_keys_on_the_serialization_alias() -> None:
    """`Connector.from_`, the schema's one aliased field, projects as `from`."""
    connector = bound_classes()["kind:connectors.connector"]
    projection = structural_projection(connector, _shipped_kind_names())
    assert "from" in projection
    assert "from_" not in projection
    assert projection["from"].element_kind == "connector_endpoint"


def test_every_bound_kind_projects_at_least_one_field() -> None:
    """No bound class is empty, so no kind's comparison can be vacuous by accident."""
    kind_names = _shipped_kind_names()
    for kind_id, model_class in bound_classes().items():
        assert structural_projection(model_class, kind_names), kind_id


# ---------------------------------------------------------------------------
# The placement exclusion, and its exact width
# ---------------------------------------------------------------------------


def test_the_comparison_set_is_contract_fields_minus_placement() -> None:
    """The comparison set is stated once, and it excludes exactly the flagged field."""
    widget = _widget(mini_contract())
    declared = {field["name"] for field in widget["fields"]}
    compared = set(comparison_fields(widget))
    assert declared - compared == {"group"}
    assert "group" not in FixtureWidget.model_fields


def test_a_placement_flag_cannot_hide_a_field_the_class_declares() -> None:
    """Flagging a second field `placement` fails, so the flag cannot remove a field from the comparison."""
    contract = mini_contract()
    _widget_field(contract, "size")["placement"] = True
    failures = structural_conformance_failures(contract, FIXTURE_CLASSES)
    assert any("'size' is flagged placement" in failure for failure in failures), failures
    assert any("a placement field exists precisely because the schema has none" in f for f in failures), failures


def test_the_fixture_placement_triple_agrees() -> None:
    """The baseline for the three pairings below."""
    assert placement_failures(mini_contract()) == []


def _rename_placement_field(contract: dict[str, Any]) -> None:
    contract["layers"][0]["placement"]["field"] = "cluster"


def _move_placement_to_another_kind(contract: dict[str, Any]) -> None:
    contract["layers"][0]["placement"]["kind"] = "part"


def _diverge_placement_type(contract: dict[str, Any]) -> None:
    contract["layers"][0]["placement"]["type"] = "integer"


def _diverge_placement_description(contract: dict[str, Any]) -> None:
    contract["layers"][0]["placement"]["description"] = "Some other wording of the same fact."


def _unflag_the_placement_field(contract: dict[str, Any]) -> None:
    del _widget_field(contract, "group")["placement"]


def _flatten_the_nesting(contract: dict[str, Any]) -> None:
    contract["layers"][0]["storage"]["nesting"] = "flat"


def _drop_the_placement_declaration(contract: dict[str, Any]) -> None:
    del contract["layers"][0]["placement"]


#: One perturbation per pairing the placement check makes, each breaking a
#: different one so that no two are proven by the same failure.
PLACEMENT_PERTURBATIONS: tuple[tuple[str, Callable[[dict[str, Any]], None], str], ...] = (
    (
        "placement names another field",
        _rename_placement_field,
        "declares its placement field as 'cluster'",
    ),
    (
        "placement names another kind",
        _move_placement_to_another_kind,
        "declares its placement field on 'part'",
    ),
    (
        "placement type diverges",
        _diverge_placement_type,
        "the layer declares placement type 'integer'",
    ),
    (
        "placement description diverges",
        _diverge_placement_description,
        "differs from the field's own",
    ),
    (
        "the field loses its flag",
        _unflag_the_placement_field,
        "0 of its fields are flagged placement",
    ),
    (
        "nesting stops naming the field",
        _flatten_the_nesting,
        "storage.nesting is 'flat'",
    ),
    # Two rows, one perturbation: dropping the placement declaration yields two
    # independent failures, and each row pins one so neither is deletable.
    (
        "the layer loses its placement while still nesting",
        _drop_the_placement_declaration,
        "storage.nesting is 'group', but the layer declares no placement field",
    ),
    (
        "a flagged field survives its layer's placement",
        _drop_the_placement_declaration,
        "flagged placement, but layer 'widgets' declares no placement field",
    ),
)


@pytest.mark.parametrize(
    ("case", "perturb", "expected"),
    PLACEMENT_PERTURBATIONS,
    ids=[case for case, _, _ in PLACEMENT_PERTURBATIONS],
)
def test_each_placement_pairing_breaks_independently(
    case: str, perturb: Callable[[dict[str, Any]], None], expected: str
) -> None:
    """Breaking any one pairing of nesting, layer placement and the flagged field fails for its own reason."""
    contract = mini_contract()
    perturb(contract)
    failures = placement_failures(contract)
    assert failures, f"{case}: the placement check did not bite"
    assert any(expected in failure for failure in failures), failures


# ---------------------------------------------------------------------------
# The gate bites: the contract mutated away from the classes
# ---------------------------------------------------------------------------


def _add_an_undeclared_contract_field(contract: dict[str, Any]) -> None:
    _widget(contract)["fields"].append(
        {
            "id": "field:widgets.widget.colour",
            "name": "colour",
            "type": "string",
            "required": True,
            "immutable": False,
        }
    )


def _remove_a_declared_field(contract: dict[str, Any]) -> None:
    _widget(contract)["fields"] = [f for f in _widget(contract)["fields"] if f["name"] != "size"]


def _retype_a_field(contract: dict[str, Any]) -> None:
    _widget_field(contract, "size")["type"] = "string"


def _flip_requiredness(contract: dict[str, Any]) -> None:
    _widget_field(contract, "size")["required"] = False


def _change_a_default(contract: dict[str, Any]) -> None:
    _widget_field(contract, "kind")["default"] = "gadget"


def _drop_a_default(contract: dict[str, Any]) -> None:
    del _widget_field(contract, "ratio")["default"]


def _invent_a_default(contract: dict[str, Any]) -> None:
    _widget_field(contract, "size")["default"] = 0


def _change_enum_members(contract: dict[str, Any]) -> None:
    _widget_field(contract, "kind")["enum"] = ["gadget"]


def _reorder_enum_members(contract: dict[str, Any]) -> None:
    for field in contract["layers"][0]["kinds"][1]["fields"]:
        if field["name"] == "kind":
            field["enum"] = ["spare", "primary"]


def _drop_an_enum(contract: dict[str, Any]) -> None:
    del _widget_field(contract, "kind")["enum"]


def _change_a_collection_kind(contract: dict[str, Any]) -> None:
    _widget_field(contract, "tags")["collection"]["kind"] = "list"


def _change_member_kinds(contract: dict[str, Any]) -> None:
    _widget_field(contract, "parts")["collection"]["memberKinds"] = ["endpoint"]


def _reorder_member_kinds(contract: dict[str, Any]) -> None:
    _widget_field(contract, "events")["collection"]["memberKinds"] = ["beta", "alpha"]


def _change_the_collection_discriminator(contract: dict[str, Any]) -> None:
    _widget_field(contract, "events")["collection"]["discriminatorField"] = "kind"


def _drop_a_collection(contract: dict[str, Any]) -> None:
    del _widget_field(contract, "parts")["collection"]


def _change_an_element_kind(contract: dict[str, Any]) -> None:
    _widget_field(contract, "anchor")["elementKind"] = "part"


def _drop_an_element_kind(contract: dict[str, Any]) -> None:
    del _widget_field(contract, "anchor")["elementKind"]


def _empty_a_field_inventory(contract: dict[str, Any]) -> None:
    _widget(contract)["fields"] = []


def _retarget_a_fixture_member_of(contract: dict[str, Any]) -> None:
    _widget_layer_kind(contract, "part")["memberOf"] = [{"kind": "widget", "field": "anchor"}]


def _drop_a_fixture_member_of(contract: dict[str, Any]) -> None:
    del _widget_layer_kind(contract, "part")["memberOf"]


def _declare_an_unbound_kind(contract: dict[str, Any]) -> None:
    contract["layers"][0]["kinds"].append(
        {
            "id": "kind:widgets.gadget",
            "kind": "gadget",
            "memberOnly": False,
            "fields": [],
        }
    )


#: Every comparison the gate makes, with a contract-side perturbation proving it is live.
CONTRACT_PERTURBATIONS: tuple[tuple[str, str, Callable[[dict[str, Any]], None], str], ...] = (
    (
        "field set",
        "a contract field the class does not declare",
        _add_an_undeclared_contract_field,
        "the contract declares field 'colour', which FixtureWidget.model_fields does not",
    ),
    (
        "field set",
        "a class field the contract does not declare",
        _remove_a_declared_field,
        "FixtureWidget.model_fields declares 'size', which the contract does not",
    ),
    ("type", "a retyped field", _retype_a_field, "the contract declares type 'string'"),
    (
        "required",
        "requiredness flipped",
        _flip_requiredness,
        "the contract declares required=False",
    ),
    (
        "default",
        "a changed default",
        _change_a_default,
        "the contract declares default 'gadget'",
    ),
    (
        "default",
        "a dropped default",
        _drop_a_default,
        "the contract declares no default",
    ),
    (
        "default",
        "an invented default",
        _invent_a_default,
        "the contract declares a default",
    ),
    (
        "enum",
        "changed members",
        _change_enum_members,
        "the contract declares enum ['gadget']",
    ),
    (
        "enum",
        "reordered members",
        _reorder_enum_members,
        "order is part of the contract",
    ),
    ("enum", "a dropped enum", _drop_an_enum, "the contract declares enum []"),
    (
        "collection",
        "a changed collection kind",
        _change_a_collection_kind,
        "the contract declares a 'list' collection",
    ),
    (
        "collection",
        "changed member kinds",
        _change_member_kinds,
        "the contract declares member kinds ['endpoint']",
    ),
    (
        "collection",
        "reordered member kinds",
        _reorder_member_kinds,
        "the contract declares member kinds ['beta', 'alpha']",
    ),
    (
        "collection",
        "a changed collection discriminator",
        _change_the_collection_discriminator,
        "the contract declares collection discriminator 'kind'",
    ),
    (
        "collection",
        "a dropped collection",
        _drop_a_collection,
        "the contract declares no collection",
    ),
    (
        "elementKind",
        "a changed element kind",
        _change_an_element_kind,
        "the contract declares elementKind 'part'",
    ),
    (
        "elementKind",
        "a dropped element kind",
        _drop_an_element_kind,
        "the contract declares elementKind None",
    ),
    (
        "field set",
        "an emptied field inventory",
        _empty_a_field_inventory,
        "FixtureWidget.model_fields declares 'anchor', which the contract does not",
    ),
    (
        "binding",
        "a kind with no bound class",
        _declare_an_unbound_kind,
        "no class is bound to it",
    ),
    (
        "memberOf",
        "a member kind owned by the wrong field",
        _retarget_a_fixture_member_of,
        "the contract's own collections and element kinds put it in",
    ),
    (
        "memberOf",
        "a member kind that says it is owned by nothing",
        _drop_a_fixture_member_of,
        "declares memberOf=None",
    ),
)


@pytest.mark.parametrize(
    ("comparison", "case", "perturb", "expected"),
    CONTRACT_PERTURBATIONS,
    ids=[f"{comparison}: {case}" for comparison, case, _, _ in CONTRACT_PERTURBATIONS],
)
def test_a_perturbed_contract_fails_the_gate(
    comparison: str, case: str, perturb: Callable[[dict[str, Any]], None], expected: str
) -> None:
    """Contract to schema: a mutated declaration must be reported, for its own reason."""
    contract = mini_contract()
    perturb(contract)
    failures = structural_conformance_failures(contract, FIXTURE_CLASSES)
    assert failures, f"{comparison}/{case}: the gate did not bite"
    assert any(expected in failure for failure in failures), failures


def test_a_class_bound_to_a_kind_the_contract_does_not_declare_is_caught() -> None:
    """A class bound to a kind the contract does not declare fails the gate.

    Not expressible as a contract-side perturbation: removing a kind declaration
    removes the name every other declaration cross-references.
    """
    classes = dict(FIXTURE_CLASSES, **{"kind:widgets.gadget": FixtureEndpoint})
    failures = structural_conformance_failures(mini_contract(), classes)
    assert any("but the contract declares no such kind" in failure for failure in failures), failures


# ---------------------------------------------------------------------------
# The gate bites: the classes mutated away from the contract
# ---------------------------------------------------------------------------

#: The other direction: a perturbed contract cannot prove the schema-to-contract
#: comparison is live, so these fixture classes stand in for a mutated `schema.py`.
SCHEMA_PERTURBATIONS: tuple[tuple[str, type[BaseModel], str], ...] = (
    (
        "the class grew a field",
        _WidgetWithAnExtraField,
        "model_fields declares 'colour', which the contract does not",
    ),
    (
        "the class lost a field",
        _WidgetWithoutSize,
        "the contract declares field 'size', which _WidgetWithoutSize.model_fields does not",
    ),
    (
        "the class retyped a field",
        _WidgetWithARetypedField,
        "the class projects 'string'",
    ),
    (
        "the class made a field required",
        _WidgetWithARequiredRatio,
        "the class projects required=True",
    ),
    (
        "the class materialized the placement field",
        _WidgetThatMaterializedItsPlacement,
        "'group' is flagged placement",
    ),
)


@pytest.mark.parametrize(
    ("case", "model_class", "expected"),
    SCHEMA_PERTURBATIONS,
    ids=[case for case, _, _ in SCHEMA_PERTURBATIONS],
)
def test_a_perturbed_schema_fails_the_gate(case: str, model_class: type[BaseModel], expected: str) -> None:
    """Schema to contract: a class that drifted from its declaration must be reported."""
    classes = dict(FIXTURE_CLASSES, **{"kind:widgets.widget": model_class})
    failures = structural_conformance_failures(mini_contract(), classes)
    assert failures, f"{case}: the gate did not bite"
    assert any(expected in failure for failure in failures), failures


def test_an_empty_contract_field_set_fails_for_a_bound_non_empty_model() -> None:
    """An empty `fields` array for a bound class that declares fields fails, naming every one."""
    contract = mini_contract()
    _empty_a_field_inventory(contract)
    failures = kind_conformance_failures(
        "kind:widgets.widget",
        _widget(contract),
        FixtureWidget,
        contract_kind_names(contract, FIXTURE_CLASSES),
    )
    reported = {failure.split("declares '")[1].split("'")[0] for failure in failures if "declares '" in failure}
    assert reported == set(FixtureWidget.model_fields), reported


# ---------------------------------------------------------------------------
# The shipped contract, held to the whole gate
# ---------------------------------------------------------------------------


def test_the_shipped_contract_and_schema_py_describe_the_same_model() -> None:
    """Every bound kind and field agrees with `schema.py` in both directions, placement triple included."""
    assert structural_conformance_failures(load_contract(), bound_classes()) == []


def test_no_bound_kind_has_an_empty_field_inventory() -> None:
    """No shipped kind declares an empty field inventory."""
    contract = load_contract()
    empty = [kind["id"] for layer in contract["layers"] for kind in layer["kinds"] if not kind["fields"]]
    assert empty == [], empty


def test_the_shipped_placement_triple_is_tied() -> None:
    """`storage.nesting`, `layerDecl.placement` and the flagged `fieldDecl` agree in the shipped contract."""
    assert placement_failures(load_contract()) == []


def test_exactly_one_shipped_field_is_flagged_placement() -> None:
    """`field:swc.swc.group`, and nothing else (`read_swc_model_with_placement`)."""
    contract = load_contract()
    flagged = [
        field["id"]
        for layer in contract["layers"]
        for kind in layer["kinds"]
        for field in kind["fields"]
        if field.get("placement", False)
    ]
    assert flagged == ["field:swc.swc.group"]


# ---------------------------------------------------------------------------
# Reading the contract's own declarations
# ---------------------------------------------------------------------------
#
# These helpers read the contract's declarations into the shapes the
# cross-reference gate and the Python-name scan index by.


def _contract_kind_decls(contract: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Every kind declaration by its bare kind name — the registry's own key."""
    return {kind["kind"]: kind for layer in contract["layers"] for kind in layer["kinds"]}


def _contract_layer_decls(contract: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {layer["name"]: layer for layer in contract["layers"]}


# ---------------------------------------------------------------------------
# The contract's internal cross-references
# ---------------------------------------------------------------------------


def cross_reference_failures(contract: dict[str, Any]) -> list[str]:
    """Every dangling or mis-targeted cross-reference inside the contract itself.

    None of these rules is checkable by the meta-schema, which can say what a
    name looks like but not that something answers to it:

    * a `reference` names a declared layer AND that layer's own identity field —
      checked rather than assumed to be `name`, because `requirements` is `id`;
    * every `collection.memberKinds` entry and every `elementKind` is a declared
      kind;
    * a `discriminatorField` names a field the kinds it discriminates declare;
    * the `requirements` -> `id` identity special case appears exactly once, and
      every layer composes its file name from its own identity field;
    * a bare kind name is declared once across the whole contract. The
      meta-schema constrains only the prefixed `id`, unique *per layer*; every
      cross-reference is written in bare names, so a collision silently drops a
      kind from `_contract_kind_decls` and truncates this whole check. Nothing
      else makes this check.
    """
    layers = _contract_layer_decls(contract)
    kinds = _contract_kind_decls(contract)
    bare_names = [kind["kind"] for layer in contract["layers"] for kind in layer["kinds"]]
    field_names = {kind: {field["name"] for field in decl["fields"]} for kind, decl in kinds.items()}
    failures: list[str] = []

    for field in contract_field_decls(contract).values():
        reference = field.get("reference")
        if reference is not None:
            target = layers.get(reference["layer"])
            if target is None:
                failures.append(f"{field['id']}: references layer '{reference['layer']}', which is not declared")
            elif reference["identityField"] != target["identityField"]:
                failures.append(
                    f"{field['id']}: references '{reference['layer']}' by '{reference['identityField']}', "
                    f"but that layer's identity field is '{target['identityField']}'"
                )
        element_kind = field.get("elementKind")
        if element_kind is not None and element_kind not in kinds:
            failures.append(f"{field['id']}: declares elementKind '{element_kind}', which is not a declared kind")
        collection = field.get("collection")
        if collection is None:
            continue
        members = collection.get("memberKinds", [])
        for member in members:
            if member not in kinds:
                failures.append(f"{field['id']}: declares member kind '{member}', which is not a declared kind")
        discriminator = collection.get("discriminatorField")
        if discriminator is None:
            continue
        if len(members) < 2:
            failures.append(
                f"{field['id']}: declares a collection discriminator over {len(members)} member kind(s); "
                "there is nothing to tell apart"
            )
        for member in members:
            if member in field_names and discriminator not in field_names[member]:
                failures.append(
                    f"{field['id']}: declares collection discriminator '{discriminator}', "
                    f"which member kind '{member}' does not declare"
                )

    for kind, decl in kinds.items():
        discriminator = decl.get("discriminatorField")
        if discriminator is not None and discriminator not in field_names[kind]:
            failures.append(f"{decl['id']}: declares discriminator '{discriminator}', which the kind does not declare")

    duplicated = sorted({name for name in bare_names if bare_names.count(name) > 1})
    if duplicated:
        failures.append(
            f"the bare kind name(s) {duplicated} are declared more than once; every cross-reference in the "
            "contract is written in bare names, so a collision silently truncates the comparison"
        )

    non_name = sorted(name for name, layer in layers.items() if layer["identityField"] != "name")
    if non_name != ["requirements"] or layers["requirements"]["identityField"] != "id":
        failures.append(
            f"the `requirements` -> `id` identity special case must appear exactly once; layers identified by "
            f"something other than `name` are {non_name}"
        )
    for layer in contract["layers"]:
        if layer["storage"]["filenameFrom"] != layer["identityField"]:
            failures.append(
                f"{layer['id']}: composes its file name from '{layer['storage']['filenameFrom']}' but is "
                f"identified by '{layer['identityField']}'"
            )
    return failures


def test_the_shipped_contract_has_no_dangling_cross_reference() -> None:
    assert cross_reference_failures(load_contract()) == []


def test_the_shipped_member_of_is_derivable_from_the_contracts_own_collections() -> None:
    """Every member kind's `memberOf` is derivable from the contract's own collections and element kinds.

    Guards a `memberOf` naming the wrong owning field, which no other gate caught.
    """
    assert member_of_failures(load_contract()) == []


def _reference_an_undeclared_layer(contract: dict[str, Any]) -> None:
    """Point a declared reference at a layer name nothing declares.

    Any `reference` would do; `field:swc.port.interface` is chosen for stability.
    """
    contract_field_decls(contract)[("port", "interface")]["reference"]["layer"] = "subsystems"


def _reference_a_layer_by_the_wrong_field(contract: dict[str, Any]) -> None:
    contract_field_decls(contract)[("value_type", "base")]["reference"]["identityField"] = "id"


def _declare_an_undeclared_member_kind(contract: dict[str, Any]) -> None:
    contract_field_decls(contract)[("swc", "ports")]["collection"]["memberKinds"] = ["portal"]


def _declare_an_undeclared_element_kind(contract: dict[str, Any]) -> None:
    contract_field_decls(contract)[("connector", "to")]["elementKind"] = "endpoint"


def _discriminate_a_kind_by_a_missing_field(contract: dict[str, Any]) -> None:
    _contract_kind_decls(contract)["value_type"]["discriminatorField"] = "flavour"


def _discriminate_members_by_a_missing_field(contract: dict[str, Any]) -> None:
    contract_field_decls(contract)[("runnable", "events")]["collection"]["discriminatorField"] = "flavour"


def _discriminate_a_single_member_collection(contract: dict[str, Any]) -> None:
    contract_field_decls(contract)[("runnable", "events")]["collection"]["memberKinds"] = ["timing_event"]


def _declare_a_bare_kind_name_twice(contract: dict[str, Any]) -> None:
    _contract_kind_decls(contract)["sequence"]["kind"] = "port"


def _identify_a_second_layer_by_id(contract: dict[str, Any]) -> None:
    _contract_layer_decls(contract)["sequences"]["identityField"] = "id"


def _compose_a_file_name_from_another_field(contract: dict[str, Any]) -> None:
    _contract_layer_decls(contract)["requirements"]["storage"]["filenameFrom"] = "name"


CROSS_REFERENCE_PERTURBATIONS: tuple[tuple[str, str, Callable[[dict[str, Any]], None], str], ...] = (
    (
        "reference",
        "an undeclared target layer",
        _reference_an_undeclared_layer,
        "which is not declared",
    ),
    (
        "reference",
        "the wrong identity field",
        _reference_a_layer_by_the_wrong_field,
        "identity field is 'name'",
    ),
    (
        "memberKinds",
        "an undeclared member kind",
        _declare_an_undeclared_member_kind,
        "is not a declared kind",
    ),
    (
        "elementKind",
        "an undeclared element kind",
        _declare_an_undeclared_element_kind,
        "declares elementKind",
    ),
    (
        "discriminatorField",
        "a kind discriminator naming no field",
        _discriminate_a_kind_by_a_missing_field,
        "which the kind does not declare",
    ),
    (
        "discriminatorField",
        "a collection discriminator naming no field",
        _discriminate_members_by_a_missing_field,
        "does not declare",
    ),
    (
        "discriminatorArity",
        "a discriminator over a single member kind",
        _discriminate_a_single_member_collection,
        "there is nothing to tell apart",
    ),
    (
        "kindNames",
        "a bare kind name declared twice",
        _declare_a_bare_kind_name_twice,
        "are declared more than once",
    ),
    (
        "identity",
        "a second layer identified by id",
        _identify_a_second_layer_by_id,
        "exactly once",
    ),
    (
        "identity",
        "a file name composed from another field",
        _compose_a_file_name_from_another_field,
        "composes its file name from",
    ),
)


@pytest.mark.parametrize(
    ("rule", "case", "perturb", "expected"),
    CROSS_REFERENCE_PERTURBATIONS,
    ids=[f"{rule}: {case}" for rule, case, _, _ in CROSS_REFERENCE_PERTURBATIONS],
)
def test_a_perturbed_cross_reference_is_caught(
    rule: str,
    case: str,
    perturb: Callable[[dict[str, Any]], None],
    expected: str,
) -> None:
    contract = shipped_contract()
    perturb(contract)
    failures = cross_reference_failures(contract)
    assert any(expected in failure for failure in failures), (rule, case, failures)


# ---------------------------------------------------------------------------
# No Python names in the contract's structural fields
# ---------------------------------------------------------------------------
#
# The rule covers the STRUCTURAL positions only: `id`, `name`, `type`,
# `elementKind`, `enum` members, `reference.layer`, `storage.directory` and a
# rule's `id` and `appliesTo`.
#
# `description`, `absentDescription`, `unit` and a rule's `summary` are
# deliberately EXEMPT: those strings are **shipped text** — carried verbatim in
# the `discover` vectors and shown as the editor's hover — and a blanket scan
# would make a quotation a structural defect. The control below is a
# perturbation: a sentence naming Python put into a description, where the scan
# must stay green, and into a structural value, where it must not.

#: The keys whose values the scan below never reads, stated as data.
STRUCTURAL_EXEMPT_KEYS = ("description", "absentDescription", "unit", "summary")


#: Every position `structural_values` reads, in the order it reads them; the
#: self-test compares positions, not values, because several positions carry a
#: value another also produces (`"swc"` is a layer name and a storage directory).
STRUCTURAL_POSITIONS = (
    "layer.id",
    "layer.name",
    "layer.storage.directory",
    "kind.id",
    "kind.kind",
    "field.id",
    "field.name",
    "field.type",
    "field.elementKind",
    "field.reference.layer",
    "field.enum",
    "rule.id",
    "rule.appliesTo",
)


def structural_values(contract: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Every structural string of the contract, as `(where, position, value)` triples."""
    values: list[tuple[str, str, str]] = []
    for layer in contract["layers"]:
        values.append((layer["id"], "layer.id", layer["id"]))
        values.append((layer["id"], "layer.name", layer["name"]))
        values.append((layer["id"], "layer.storage.directory", layer["storage"]["directory"]))
        for kind in layer["kinds"]:
            values.append((kind["id"], "kind.id", kind["id"]))
            values.append((kind["id"], "kind.kind", kind["kind"]))
            for field in kind["fields"]:
                values.append((field["id"], "field.id", field["id"]))
                values.append((field["id"], "field.name", field["name"]))
                values.append((field["id"], "field.type", field["type"]))
                if "elementKind" in field:
                    values.append((field["id"], "field.elementKind", field["elementKind"]))
                if "reference" in field:
                    values.append(
                        (
                            field["id"],
                            "field.reference.layer",
                            field["reference"]["layer"],
                        )
                    )
                values.extend(
                    (field["id"], "field.enum", member) for member in field.get("enum", []) if isinstance(member, str)
                )
    for rule in contract["rules"]:
        # A rule identifier and its `appliesTo` are where a Python name would most
        # plausibly leak: an identifier minted from a validator's method name.
        values.append((rule["id"], "rule.id", rule["id"]))
        values.extend((rule["id"], "rule.appliesTo", entry) for entry in rule["appliesTo"])
    return values


#: The `(where, position)` pairs whose values quote an external standard instead
#: of the model's own vocabulary, and are therefore exempt from the lower-snake
#: branch alone. There are **two quoted vocabularies**:
#:
#: * `field:hardware.memory.type`'s enum members are the AUTOSAR ECU Resource
#:   Template's `memoryType` literals in the standard's own spelling (the vendor
#:   survey § 4.4 chose them), so a future export of the layer is lossless.
#: * the safety fields' enum members are ISO 26262-1:2018's own spelling of
#:   the safety integrity levels — `QM` and `A`…`D` in capitals, with no
#:   lower-case form anywhere. The rated `asil` fields carry **the rated set** —
#:   those five and the thirteen decomposed spellings `QM(A)` … `D(D)` of
#:   `[TPS_SAFEX_00201]` (AUTOSAR Safety Extensions R21-11, p. 18) — and the
#:   `asil_capability` fields **the capability set**, the five.
#:
#: The exemption is keyed on the pair, not on the value, so it reaches the enum
#: members of those fields and nothing else: a capitalized layer, kind or field
#: *name* is still refused, a capitalized enum member of any other field is still
#: refused, and the exempted values are still read by the class-name, module-name
#: and attribute-spelling branches. A later ASIL field adds its own entry rather
#: than inheriting a widened rule; another entry here is a decision, not a fix.
QUOTED_VOCABULARY_POSITIONS: frozenset[tuple[str, str]] = frozenset(
    {
        ("field:hardware.memory.type", "field.enum"),
        ("field:requirements.requirement.asil", "field.enum"),
        ("field:swc.swc.asil", "field.enum"),
        # Quoted from ISO 26262 for the level of the information a data element carries.
        ("field:interfaces.data_element.asil", "field.enum"),
        # Quoted from ISO 26262 for the level a core or a memory may host.
        ("field:hardware.core.asil_capability", "field.enum"),
        ("field:hardware.memory.asil_capability", "field.enum"),
        # A partition is rated like a component, not a capability: the rated set
        # of `[TPS_SAFEX_00201]`.
        ("field:hardware.partition.asil", "field.enum"),
    }
)


def python_name_failures(contract: dict[str, Any]) -> list[str]:
    """Every structural value that names a Python symbol.

    Three signatures, because the three ways a Python name leaks in look
    different: a `BaseModel` class name from `schema.py`, a module file name,
    and the one attribute spelling that differs from its serialization alias.
    An uppercase letter anywhere is refused on top of those, since every name
    in the model's own vocabulary is lower snake case — except at the positions
    `QUOTED_VOCABULARY_POSITIONS` names, where the value is a quotation from a
    standard rather than a word this model coined.
    """
    class_names = {name for name, obj in vars(schema).items() if isinstance(obj, type) and issubclass(obj, BaseModel)}
    attribute_names = set(load_binding()["fieldNames"].values())
    failures: list[str] = []
    for where, position, value in structural_values(contract):
        named = sorted(name for name in class_names if name in value)
        if named:
            failures.append(f"{where}: the structural value {value!r} names the Python class(es) {named}")
        if ".py" in value:
            failures.append(f"{where}: the structural value {value!r} names a Python module")
        if any(value.endswith(attribute) for attribute in attribute_names):
            failures.append(f"{where}: the structural value {value!r} uses a Python attribute spelling")
        if value != value.lower() and (where, position) not in QUOTED_VOCABULARY_POSITIONS:
            failures.append(f"{where}: the structural value {value!r} is not in the model's lower-snake vocabulary")
    return failures


def test_no_structural_contract_value_names_a_python_symbol() -> None:
    """The contract's structural surface is the model's vocabulary; only `binding.json` names Python."""
    assert python_name_failures(load_contract()) == []


#: The field names whose declared `enum` is the ASIL vocabulary: `asil` (a rated
#: level) and `asil_capability` (the level hardware may carry). Keyed on names so
#: a later field of either name inherits the gate below with no edit.
ASIL_FIELD_NAMES: frozenset[str] = frozenset({"asil", "asil_capability"})


def _asil_field_enums(contract: dict[str, Any]) -> dict[str, list[str]]:
    """`field id -> its declared enum`, for every field named in :data:`ASIL_FIELD_NAMES`."""
    return {
        field["id"]: field.get("enum", [])
        for layer in contract["layers"]
        for kind in layer["kinds"]
        for field in kind["fields"]
        if field["id"].rsplit(".", 1)[-1] in ASIL_FIELD_NAMES
    }


#: Which of :data:`ASIL_FIELD_NAMES` carries which value set: a rated level
#: (`asil`) is one of :data:`safety.ASIL_VALUES`, the
#: eighteen of `[TPS_SAFEX_00201]`; a capability (`asil_capability`) is one of
#: :data:`safety.ASIL_LEVELS`, the five plain levels, because a capability is
#: not decomposed.
ASIL_VALUE_SET_BY_NAME: dict[str, tuple[str, ...]] = {
    "asil": safety.ASIL_VALUES,
    "asil_capability": safety.ASIL_LEVELS,
}


def _asil_vocabulary_failures(contract: dict[str, Any]) -> list[str]:
    """Every ASIL-named field whose `enum` is not its name's leaf tuple, order included."""
    failures: list[str] = []
    for field_id, enum in sorted(_asil_field_enums(contract).items()):
        expected = ASIL_VALUE_SET_BY_NAME[field_id.rsplit(".", 1)[-1]]
        if tuple(enum) != expected:
            failures.append(f"{field_id} declares {enum!r}, not {list(expected)!r}")
    return failures


def test_every_asil_field_declares_exactly_the_leaf_modules_vocabulary() -> None:
    """Every `.asil` field's enum is `safety.ASIL_VALUES` and every `.asil_capability`'s `safety.ASIL_LEVELS`.

    The leaf repeats the membership the contract holds, so this keeps the two
    spellings from drifting. Order is included: the rated set's is the
    **standard's listing order** (`[TPS_SAFEX_00201]`, R21-11 p. 18), not the
    rank (`B(D)` ranks with `B` and is listed after `QM(A)`); the capability
    set's is the rank, increasing. It fails rather than passes vacuously when
    no field of either name is declared.
    """
    declared = _asil_field_enums(load_contract())

    assert declared, f"the contract declares no field named any of {sorted(ASIL_FIELD_NAMES)}"
    assert {field_id.rsplit(".", 1)[-1] for field_id in declared} == set(ASIL_VALUE_SET_BY_NAME), (
        "a value set has no field to gate"
    )
    assert _asil_vocabulary_failures(load_contract()) == []


def test_the_asil_vocabulary_gate_is_not_inert() -> None:
    """A contract whose enum disagrees with the leaf is reported, for each set, reversed or swapped."""
    contract = load_contract()
    assert set(_asil_field_enums(contract)) == {
        field["id"]
        for layer in contract["layers"]
        for kind in layer["kinds"]
        for field in kind["fields"]
        if field["name"] in ASIL_FIELD_NAMES
    }

    for name, other in (("asil", "asil_capability"), ("asil_capability", "asil")):
        for perturb in (
            lambda enum: list(reversed(enum)),
            lambda enum, other=other: list(ASIL_VALUE_SET_BY_NAME[other]),
        ):
            perturbed = copy.deepcopy(contract)
            for layer in perturbed["layers"]:
                for kind in layer["kinds"]:
                    for field in kind["fields"]:
                        if field["name"] == name:
                            field["enum"] = perturb(field["enum"])
            failures = _asil_vocabulary_failures(perturbed)
            assert failures, f"a perturbed {name} enum went unreported"
            assert all(failure.split(" ", 1)[0].endswith(f".{name}") for failure in failures), failures


def _name_a_python_class(contract: dict[str, Any]) -> None:
    _contract_kind_decls(contract)["connector_endpoint"]["kind"] = "ConnectorEndpoint"


def _name_a_python_module(contract: dict[str, Any]) -> None:
    _contract_layer_decls(contract)["swc"]["storage"]["directory"] = "schema.py"


def _use_the_python_attribute_spelling(contract: dict[str, Any]) -> None:
    contract_field_decls(contract)[("connector", "from")]["name"] = "from_"


def _leave_a_structural_value_capitalized(contract: dict[str, Any]) -> None:
    contract_field_decls(contract)[("task", "priority")]["name"] = "Priority"


PYTHON_NAME_PERTURBATIONS: tuple[tuple[str, Callable[[dict[str, Any]], None], str], ...] = (
    ("a Python class name", _name_a_python_class, "names the Python class"),
    ("a Python module name", _name_a_python_module, "names a Python module"),
    (
        "the Python attribute spelling",
        _use_the_python_attribute_spelling,
        "uses a Python attribute spelling",
    ),
    (
        "a value outside the lower-snake vocabulary",
        _leave_a_structural_value_capitalized,
        "lower-snake vocabulary",
    ),
)


@pytest.mark.parametrize(
    ("case", "perturb", "expected"),
    PYTHON_NAME_PERTURBATIONS,
    ids=[case for case, _, _ in PYTHON_NAME_PERTURBATIONS],
)
def test_a_python_name_in_a_structural_field_is_caught(
    case: str,
    perturb: Callable[[dict[str, Any]], None],
    expected: str,
) -> None:
    contract = shipped_contract()
    perturb(contract)
    assert any(expected in failure for failure in python_name_failures(contract)), case


#: The rated set as `[TPS_SAFEX_00201]` spells it (AUTOSAR Safety Extensions
#: R21-11, p. 18), transcribed here rather than read from `safety.ASIL_VALUES`
#: so that this exemption test does not agree with the leaf by construction.
RATED_SET: frozenset[str] = frozenset(
    {
        "QM", "A", "B", "C", "D",
        "QM(A)", "QM(B)", "QM(C)", "QM(D)",
        "A(B)", "A(C)", "A(D)",
        "B(B)", "B(C)", "B(D)",
        "C(C)", "C(D)",
        "D(D)",
    }
)  # fmt: skip

#: The capability set — the five plain levels a core's and a memory's
#: ``asil_capability`` may hold, which are not decomposed — transcribed here for
#: the same reason as :data:`RATED_SET` rather than read from
#: `safety.ASIL_LEVELS`.
CAPABILITY_SET: frozenset[str] = frozenset({"QM", "A", "B", "C", "D"})


def test_the_quoted_vocabulary_exemption_is_exactly_the_two_quoted_vocabularies() -> None:
    """Each exempted position carries exactly its standard's values, and nothing else is capitalized.

    The positions: the four `memoryType` literals, the eighteen levels of
    `[TPS_SAFEX_00201]` on the rated `asil` positions, the five plain levels on
    the `asil_capability` positions. Asserted **per position**, because a union
    would stay green with the vocabularies swapped between their fields.
    """
    contract = load_contract()
    exempted: dict[tuple[str, str], set[str]] = {}
    for where, position, value in structural_values(contract):
        if (where, position) in QUOTED_VOCABULARY_POSITIONS:
            exempted.setdefault((where, position), set()).add(value)
    assert exempted == {
        ("field:hardware.memory.type", "field.enum"): {"RAM", "ROM", "EEPROM", "Flash"},
        ("field:requirements.requirement.asil", "field.enum"): RATED_SET,
        ("field:swc.swc.asil", "field.enum"): RATED_SET,
        ("field:interfaces.data_element.asil", "field.enum"): RATED_SET,
        ("field:hardware.core.asil_capability", "field.enum"): CAPABILITY_SET,
        ("field:hardware.memory.asil_capability", "field.enum"): CAPABILITY_SET,
        ("field:hardware.partition.asil", "field.enum"): RATED_SET,
    }

    remaining = {
        (where, position, value)
        for where, position, value in structural_values(contract)
        if value != value.lower() and (where, position) not in QUOTED_VOCABULARY_POSITIONS
    }
    assert remaining == set()


def test_a_capitalized_enum_member_of_another_field_is_still_refused() -> None:
    """The exemption is keyed on the position: a capitalized `enforcement` member beside `type` is refused."""
    contract = shipped_contract()
    field = contract_field_decls(contract)[("memory", "enforcement")]
    field["enum"] = ["Strict", "advisory"]
    assert any(
        "field:hardware.memory.enforcement" in failure and "lower-snake vocabulary" in failure
        for failure in python_name_failures(contract)
    )


def test_the_exempted_field_is_still_scanned_at_its_other_positions() -> None:
    """Exempting `field.enum` does not exempt the field's `name` or its `id`."""
    contract = shipped_contract()
    contract_field_decls(contract)[("memory", "type")]["name"] = "Type"
    assert any("lower-snake vocabulary" in failure for failure in python_name_failures(contract))


#: A description naming Python: the sentence the prose exemption is written for.
_PYTHON_NAMING_PROSE = "Serialized under the alias `from`; `schema.py` spells the attribute `from_`."


def test_the_prose_exemption_is_load_bearing_and_the_shipped_prose_is_carried_verbatim() -> None:
    """Prose naming Python passes the scan, the same text in a structural position does not, and prose ships verbatim.

    The carrying half: every kind and field description appears verbatim in its
    own layer's `discover-layer-<layer>-full.json` vector (in exactly that one
    where the text is unique) and in no default `summary` vector, so a reworded
    description fails until its vector is re-recorded, and a summary that
    shipped descriptions again would fail too.
    """
    contract = shipped_contract()
    field = contract_field_decls(contract)[("connector", "from")]
    field["description"] = _PYTHON_NAMING_PROSE
    assert python_name_failures(contract) == [], "prose is exempt: the scan never reads a description"
    assert _PYTHON_NAMING_PROSE not in {value for _, _, value in structural_values(contract)}
    contract_field_decls(contract)[("connector", "from")]["name"] = _PYTHON_NAMING_PROSE
    assert any("names a Python module" in failure for failure in python_name_failures(contract))

    shipped = contract_field_decls(load_contract())[("connector", "from")]["description"]
    assert "schema.py" not in shipped and "from_" not in shipped, "worded for the hover reader"
    examples = REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / "contracts" / "editing-protocol" / "examples"
    assert not (examples / "discover-project-full.json").exists(), "the project-wide `full` is a negative since 28.1"
    contract_document = load_contract()
    full_vectors = {
        layer["name"]: json.dumps(
            json.loads(
                (examples / f"discover-layer-{layer['name'].replace('_', '-')}-full.json").read_text(encoding="utf-8")
            ),
            ensure_ascii=False,
        )
        for layer in contract_document["layers"]
    }
    # One `full` vector per declared layer; moves with the contract's layer count.
    assert len(full_vectors) == 15
    assert not (examples / "discover-layer-systems-full.json").exists(), "the layer left with contract `6.0.0`"
    summary = json.loads((examples / "discover-project-all-layers-present.json").read_text(encoding="utf-8"))
    summary_text = json.dumps(summary, ensure_ascii=False)
    assert shipped in full_vectors["connectors"], '`form: "full"` replays the shipped prose verbatim'
    assert shipped not in summary_text, "the default form strips it"

    # A description two layers share word for word is legitimately replayed by
    # both, so "exactly one" is asserted only where the text is unique.
    declared_texts = [
        description
        for layer in contract_document["layers"]
        for kind in layer["kinds"]
        for description in [kind.get("description"), *(field.get("description") for field in kind["fields"])]
        if description
    ]
    for layer in contract_document["layers"]:
        for kind in layer["kinds"]:
            described = [(kind["id"], kind.get("description"))] + [
                (field["id"], field.get("description")) for field in kind["fields"]
            ]
            for identifier, description in described:
                if not description:
                    continue
                quoted = json.dumps(description, ensure_ascii=False)
                carriers = [name for name, text in full_vectors.items() if quoted in text]
                if declared_texts.count(description) == 1:
                    assert carriers == [layer["name"]], (
                        f"{identifier}: replayed by {carriers}, expected {[layer['name']]}"
                    )
                else:
                    assert layer["name"] in carriers, f"{identifier}: not replayed by its own layer's `full` vector"
                assert quoted not in summary_text, f"{identifier}: the default form ships its prose"


def test_the_structural_scan_reaches_every_position_the_rule_names() -> None:
    """Every branch of `structural_values` is reached, compared by position.

    Guards a deleted branch hidden by a value another branch also produces.
    """
    scanned = {(position, value) for _, position, value in structural_values(load_contract())}
    reached = {position for position, _ in scanned}
    assert reached == set(STRUCTURAL_POSITIONS), sorted(reached ^ set(STRUCTURAL_POSITIONS))
    for position, value in (
        ("layer.id", "layer:requirements"),
        ("layer.name", "swc"),
        ("layer.storage.directory", "swc"),
        ("kind.id", "kind:implementation_types.value_type"),
        ("kind.kind", "connector_endpoint"),
        ("field.id", "field:connectors.connector.from"),
        ("field.name", "from"),
        ("field.type", "list[timing_event | init_event | operation_event | data_event | call_returned_event]"),
        ("field.elementKind", "connector_endpoint"),
        ("field.reference.layer", "implementation_types"),
        ("field.enum", "ecu_abstraction"),
        ("rule.id", "rule:connector.from-not-provide"),
        ("rule.appliesTo", "field:swc.port.direction"),
    ):
        assert (position, value) in scanned, position
    assert STRUCTURAL_EXEMPT_KEYS == (
        "description",
        "absentDescription",
        "unit",
        "summary",
    )
