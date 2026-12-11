"""Data types created through the editing engine: the file each kind writes, and the names and values it refuses.

A refusal is asserted as the engine answers it (``engine_refusal.refused``). A name a generated form claims is
judged over the whole staged model by pass D, so both orders of a collision are refused, by whichever change
set brings the second name.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from engine_model import FLOAT32_BASE, commit, commit_on_scaffold, create, float32_types, layer_of, stored_document
from engine_refusal import fields_named, refused
from fixed_uuids import without_uuids
from model_files import model_element_path, write_model_element
from swcraft_tools.identifier import MAX_IDENTIFIER_LENGTH
from swcraft_tools.reader import find_element_file, read_layer
from swcraft_tools.validator import check_cross_layer_consistency
from swcraft_tools.writer import generate_arxml
from swcraft_tools.writer.arxml_generation import COMPU_METHOD_SUFFIX, UNIT_SUFFIX
from swcraft_tools.writer.elements import element_to_dict

#: The layer each data-type kind is stored in.
LAYER = {
    "base_type": "base_types",
    "value_type": "implementation_types",
    "reference_type": "implementation_types",
    "enum": "application_types",
    "record": "application_types",
    "array": "application_types",
    "application_type": "application_types",
}


def _type(name: str, kind: str, **fields: Any) -> dict[str, Any]:
    return create(LAYER[kind], name, {"name": name, "kind": kind, **fields})


def _base(name: str) -> dict[str, Any]:
    """Return a base type the exporter can emit: it declares its ``native_declaration``."""
    return _type(name, "base_type", size=8, encoding="NONE", native_declaration="uint8_t")


def _enum(name: str) -> dict[str, Any]:
    return _type(name, "enum", literals=[{"name": "PARK", "value": 0}])


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project declaring ``float32_base``, the value type ``float32`` over it and the application type ``Phys``."""
    commit_on_scaffold(tmp_path / "model", *float32_types(), _type("Phys", "application_type"))
    return tmp_path


def _file(project: Path, name: str, kind: str) -> Path:
    return model_element_path(project / "model", name, kind=kind)


def _names(project: Path, layer: str) -> set[str]:
    return {element.name for element in read_layer(str(project / "model"), layer)}


# ---------------------------------------------------------------------------
# What a create writes
# ---------------------------------------------------------------------------

_CREATED = {
    "base_type": {"size": 32, "encoding": "NONE", "native_declaration": "uint32_t", "description": "Unsigned 32-bit"},
    "value_type": {
        "base": "float32_base",
        "unit": "km_h",
        "value_min": 0.0,
        "value_max": 300.0,
        "description": "Vehicle longitudinal speed",
    },
    "reference_type": {"base": "float32", "description": "a speed"},
    "enum": {"literals": [{"name": "PARK", "value": 0}, {"name": "DRIVE", "value": 1}]},
    "record": {"fields": [{"name": "speed", "type": "Phys"}, {"name": "torque", "type": "Phys"}]},
    "array": {"element_type": "Phys", "length": 4},
}


@pytest.mark.parametrize("kind", sorted(_CREATED))
def test_each_kind_is_stored_in_its_layer_as_given_and_reads_back(project: Path, kind: str) -> None:
    payload = {"name": "Probe", "kind": kind, **_CREATED[kind]}

    commit(project, create(LAYER[kind], "Probe", payload))

    assert without_uuids(stored_document(project, layer_of(kind), "Probe")) == payload
    (element,) = (element for element in read_layer(str(project / "model"), LAYER[kind]) if element.name == "Probe")
    assert without_uuids(element_to_dict(element)) == payload
    assert find_element_file(str(project / "model"), LAYER[kind], "Probe") == str(_file(project, "Probe", kind))


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"name": "RawSpeed", "kind": "value_type", "base": "float32_base"}, id="value_type"),
        pytest.param({"name": "Bare", "kind": "application_type"}, id="application_type"),
    ],
)
def test_an_optional_field_left_at_its_default_is_not_written(project: Path, payload: dict[str, Any]) -> None:
    commit(project, create(LAYER[payload["kind"]], payload["name"], payload))

    assert without_uuids(stored_document(project, layer_of(payload["kind"]), payload["name"])) == payload


def test_types_of_two_layers_coexist(project: Path) -> None:
    commit(project, _base("uint8_base"), _type("Speed", "value_type", base="uint8_base"))

    assert _names(project, "base_types") == {FLOAT32_BASE["name"], "uint8_base"}
    assert _names(project, "implementation_types") == {"float32", "Speed"}


def test_a_value_type_may_share_its_base_types_name(project: Path) -> None:
    """``base`` names an element of the ``base_types`` layer, so the shared name is no self-reference."""
    commit(project, _base("Speed"), _type("Speed", "value_type", base="Speed"))

    assert _file(project, "Speed", "value_type").is_file()
    assert "Speed" in _names(project, "base_types") & _names(project, "implementation_types")


def test_an_application_type_writes_every_declared_field_in_order(project: Path) -> None:
    fields = {
        "unit": "kph",
        "conversion": {"factor": 0.1, "offset": -40.0},
        "range": {"min": 0.0, "max": 300.0},
        "description": "Vehicle speed, physical view",
    }

    commit(project, _type("VehicleSpeed_Kph", "application_type", **fields))

    document = stored_document(project, layer_of("application_type"), "VehicleSpeed_Kph")
    assert list(document) == ["name", "kind", "unit", "conversion", "range", "description", "uuid"]
    assert without_uuids(document) == {"name": "VehicleSpeed_Kph", "kind": "application_type", **fields}


def test_an_identity_conversion_is_a_declaration_written_with_both_defaults(project: Path) -> None:
    """``conversion: {}`` is not an absent conversion; the unit is there because a conversion needs one."""
    commit(project, _type("Counts", "application_type", unit="one", conversion={}))

    document = stored_document(project, layer_of("application_type"), "Counts")
    assert document["conversion"] == {"factor": 1.0, "offset": 0.0}


def test_one_bound_of_a_range_is_written_alone(project: Path) -> None:
    commit(project, _type("NonNegative", "application_type", range={"min": 0.0}))

    assert stored_document(project, layer_of("application_type"), "NonNegative")["range"] == {"min": 0.0}


@pytest.mark.parametrize(
    ("kind", "occupied"),
    [("base_type", "float32_32.yaml"), ("application_type", "vehiclespeed_kph.yaml")],
    ids=["same-case", "case-only"],
)
def test_a_file_name_another_type_holds_takes_a_collision_suffix(project: Path, kind: str, occupied: str) -> None:
    """The identity is what refuses; the file name takes the nearest free ``~N`` and the occupant is untouched."""
    name = Path(occupied).stem if kind == "base_type" else "VehicleSpeed_Kph"
    directory = _file(project, name, kind).parent
    directory.mkdir(parents=True, exist_ok=True)
    occupant = f"name: Occupant\nkind: {kind}\n" + (
        "size: 8\nencoding: NONE\nnative_declaration: uint8_t\n" if kind == "base_type" else ""
    )
    (directory / occupied).write_text(occupant, encoding="utf-8", newline="\n")

    commit(project, _base(name) if kind == "base_type" else _type(name, kind))

    assert stored_document(project, layer_of(kind), f"{name}~1")["name"] == name
    assert (directory / occupied).read_text(encoding="utf-8") == occupant


# ---------------------------------------------------------------------------
# What a create refuses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["", "   ", "../../../etc/evil", "..\\evil", ".."])
def test_a_name_that_is_no_single_path_segment_is_refused(project: Path, name: str) -> None:
    assert refused(project, _type(name, "base_type", size=32, encoding="NONE"))["error"] == "schema-violation"


def test_a_name_the_layer_holds_is_refused(project: Path) -> None:
    assert refused(project, _type("float32_base", "base_type", size=32, encoding="IEEE754"))["error"] == (
        "identity-conflict"
    )


@pytest.mark.parametrize(
    ("kind", "fields", "named"),
    [
        pytest.param("base_type", {"encoding": "NONE"}, "size", id="base-without-size"),
        pytest.param("base_type", {"size": 32}, "encoding", id="base-without-encoding"),
        pytest.param("value_type", {}, "base", id="value-without-base"),
        pytest.param("reference_type", {}, "base", id="reference-without-base"),
        pytest.param("enum", {}, "literals", id="enum-without-literals"),
        pytest.param("enum", {"literals": []}, "literals", id="enum-empty-literals"),
        pytest.param("record", {}, "fields", id="record-without-fields"),
        pytest.param("record", {"fields": []}, "fields", id="record-empty-fields"),
        pytest.param("array", {"length": 4}, "element_type", id="array-without-element-type"),
        pytest.param("array", {"element_type": "float32"}, "length", id="array-without-length"),
        pytest.param("array", {"element_type": "float32", "length": 0}, "length", id="array-zero-length"),
        pytest.param("application_type", {"range": {"min": 10.0, "max": 1.0}}, "range", id="incoherent-range"),
    ],
)
def test_an_inadmissible_value_is_a_schema_violation_naming_its_field(
    project: Path, kind: str, fields: dict[str, Any], named: str
) -> None:
    response = refused(project, _type("Probe", kind, **fields))

    assert response["error"] == "schema-violation"
    assert named in response["message"]


def test_an_undeclared_kind_is_a_schema_violation(project: Path) -> None:
    response = refused(project, create("application_types", "Probe", {"name": "Probe", "kind": "bogus"}))

    assert response["error"] == "schema-violation"
    assert "kind" in response["message"]


@pytest.mark.parametrize(
    ("fields", "named"),
    [
        pytest.param({"conversion": {"scale": 2.0}}, ["conversion", "scale"], id="foreign-key-inside-conversion"),
        pytest.param({"base": "float32"}, ["base"], id="base-on-an-application-type"),
    ],
)
def test_a_field_the_kind_does_not_declare_is_refused_by_name(
    project: Path, fields: dict[str, Any], named: list[str]
) -> None:
    """An application type references no data type, so it carries no ``base``; a mistyped key is no value either."""
    response = refused(project, _type("Probe", "application_type", **fields))

    assert response["error"] == "unknown-field"
    assert fields_named(response) == named


# ---------------------------------------------------------------------------
# The names a generated form claims
# ---------------------------------------------------------------------------

_SPEED_WITH_UNIT = _type("Speed", "application_type", unit="kph")

_COLLISIONS = {
    "compu-method-after-its-enum": ([_enum("Gear_T")], _type(f"Gear_T{COMPU_METHOD_SUFFIX}", "application_type")),
    "compu-method-before-its-enum": ([_type(f"Gear_T{COMPU_METHOD_SUFFIX}", "application_type")], _enum("Gear_T")),
    "unit-after-its-type": ([_SPEED_WITH_UNIT], _type(f"Speed{UNIT_SUFFIX}", "application_type")),
    "unit-before-its-type": ([_type(f"Speed{UNIT_SUFFIX}", "application_type")], _SPEED_WITH_UNIT),
}


@pytest.mark.parametrize("case", sorted(_COLLISIONS))
def test_a_name_a_generated_form_claims_is_refused_in_either_order(project: Path, case: str) -> None:
    first, second = _COLLISIONS[case]
    commit(project, *first)

    response = refused(project, second)

    assert response["error"] == "consistency-violation"
    assert response["addresses"] == [{"layer": "application_types", "element": second["address"]["element"]}]
    assert ("COMPU-METHOD" if "compu" in case else "UNIT") in response["message"]


_UNCLAIMED = {
    "a-base-type-under-the-compu-method-name": [_enum("Gear_T"), _base(f"Gear_T{COMPU_METHOD_SUFFIX}")],
    "a-suffixed-name-with-no-owner": [_base(f"other{COMPU_METHOD_SUFFIX}")],
    "a-record-mints-no-compu-method": [
        _type("Pose_T", "record", fields=[{"name": "x", "type": "Phys"}]),
        _type(f"Pose_T{COMPU_METHOD_SUFFIX}", "application_type"),
    ],
    "a-type-declaring-no-unit-mints-no-unit": [
        _type("Speed", "application_type"),
        _type(f"Speed{UNIT_SUFFIX}", "application_type"),
    ],
    "a-base-type-under-the-unit-name": [_SPEED_WITH_UNIT, _base(f"Speed{UNIT_SUFFIX}")],
    "an-impl-suffixed-name-beside-its-base": [_base("u8"), _type("u8_impl", "value_type", base="u8")],
    "a-base-type-beside-an-impl-suffixed-name": [
        _type("float32_impl", "value_type", base="float32_base"),
        _base("float32"),
    ],
    "an-app-view-name-beside-a-value-type": [_type("float32_AppView", "value_type", base="float32_base")],
    "an-app-view-name-before-its-reference-type": [
        _type("Count_T_AppView", "value_type", base="float32_base"),
        _type("Count_T", "reference_type", base="float32"),
    ],
    "the-former-mapping-set-name": [_base("DataTypeMappingSet")],
}


@pytest.mark.parametrize("case", sorted(_UNCLAIMED))
def test_a_name_no_generated_form_claims_is_committed(project: Path, case: str) -> None:
    """A guard stricter than the exporter would refuse a name generation accepts; each change set commits."""
    for operation in _UNCLAIMED[case]:
        commit(project, operation)

    for operation in _UNCLAIMED[case]:
        assert operation["address"]["element"] in _names(project, operation["address"]["layer"])


def test_an_over_long_generated_unit_name_is_refused(project: Path) -> None:
    name = "U" * (MAX_IDENTIFIER_LENGTH - len(UNIT_SUFFIX) + 1)

    response = refused(project, _type(name, "application_type", unit="kph"))

    assert response["error"] == "invalid-identifier"
    assert f"{name}{UNIT_SUFFIX}" in response["message"]


def test_a_type_declaring_no_unit_is_held_to_its_declared_length_alone(project: Path) -> None:
    name = "U" * (MAX_IDENTIFIER_LENGTH - len(UNIT_SUFFIX) + 1)

    commit(project, _type(name, "application_type"))

    assert name in _names(project, "application_types")


def test_a_hand_written_collision_is_refused_by_check_model_and_by_the_exporter(project: Path, tmp_path: Path) -> None:
    """What the refusal prevents: the model the write would have produced cannot be generated."""
    commit(project, _enum("Gear_T"))
    colliding = f"Gear_T{COMPU_METHOD_SUFFIX}"
    write_model_element(project / "model", {"name": colliding, "kind": "application_type"})

    rules = {record.rule for record in check_cross_layer_consistency(str(project / "model")).records}
    assert "data-type.compu-method-name-collision" in rules
    with pytest.raises(ValueError, match=colliding):
        generate_arxml(str(project / "model"), str(tmp_path / "never-written.arxml"))
