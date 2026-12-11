"""The witness rows of the data type rules.

The prefixes ``data-type``, ``interface``, ``mapping-set``, ``compu-method``, ``unit`` and ``data-constr``.

Each builder breaks a copy of ``examples/basic/model`` once; a site reporting one layer per run takes one row per
layer, built by one builder that takes the side as an argument.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from model_files import model_element_storage_name, write_model_element
from rule_witnesses import APP, CONSUMER, IMPL, INTERFACES, SWC, Build, Witness, change, one, put

BASE = "base_types"
MAPS = "mapping_sets"
COMPU = "compu_methods"

DATA_TYPES = "swcraft_tools.validator.data_types"
INIT_VALUES = "swcraft_tools.validator.init_values"
DESCRIPTION = "swcraft_tools.validator.description_elements"

#: An integer whose hexadecimal spelling loads and whose decimal spelling exceeds the interpreter's digit limit.
_WIDE = "0x" + "f" * 4000
_WIDE_MARK = "__wide__"


def _again(root: Path, document: dict[str, Any], *, layer: str | None = None) -> None:
    """Write *document* a second time, under another file name of its layer."""
    kind = None if layer else document["kind"]
    relative = model_element_storage_name(document["name"], kind=kind, layer=layer)
    put(root, relative.removesuffix(".yaml") + "_again.yaml", document)


def _write(root: Path, *payloads: dict[str, Any], layer: str | None = None) -> None:
    for payload in payloads:
        write_model_element(root, payload, layer=layer)


def _widen(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if _WIDE_MARK in text:
        path.write_text(text.replace(_WIDE_MARK, _WIDE), encoding="utf-8", newline="\n")


SPEED = {"name": "ProbeSpeed", "kind": "application_type"}
STUB = {
    "name": "ForeignT",
    "kind": "external_type",
    "external_ref": "/Foreign/ImplementationDataTypes/ForeignT",
    "external_dest": "IMPLEMENTATION-DATA-TYPE",
}
TEXTTABLE = {"name": "ProbeGearTable", "kind": "texttable", "entries": [{"name": "PARK", "value": 0}]}


# --- the init rules: one type per rule and side, on three carriers ---

#: ``rule -> {application side: (declarations, the type, the init value)}``.
_INIT_CASES: dict[str, dict[bool, tuple[tuple[dict[str, Any], ...], str, object]]] = {
    "interface.init-shape-mismatch": {True: ((SPEED,), "ProbeSpeed", [1.0, 2.0]), False: ((), "float32", [1.0, 2.0])},
    "interface.init-unknown-enum-literal": {
        True: (({"name": "Gear", "kind": "enum", "literals": [{"name": "P", "value": 0}]},), "Gear", "X"),
        False: (
            (
                TEXTTABLE,
                {"name": "ProbeGear", "kind": "value_type", "base": "uint8_base", "compu_method_ref": "ProbeGearTable"},
            ),
            "ProbeGear",
            "X",
        ),
    },
    "interface.init-record-field-mismatch": {
        True: (
            (SPEED, {"name": "ProbeRec", "kind": "record", "fields": [{"name": "a", "type": "ProbeSpeed"}]}),
            "ProbeRec",
            {"b": 1.0},
        ),
        False: (
            ({"name": "ProbeFrame", "kind": "implementation_record", "elements": [{"name": "a", "type": "uint8"}]},),
            "ProbeFrame",
            {"b": 1},
        ),
    },
    "interface.init-array-length-mismatch": {
        True: (
            (SPEED, {"name": "ProbePair", "kind": "array", "element_type": "ProbeSpeed", "length": 2}),
            "ProbePair",
            [1.0],
        ),
        False: (
            (
                {
                    "name": "ProbeSamples",
                    "kind": "implementation_array",
                    "element_type": "uint8",
                    "length": 2,
                    "element_name": "E",
                },
            ),
            "ProbeSamples",
            [1],
        ),
    },
    "interface.init-out-of-range": {
        True: (
            ({"name": "ProbePercent", "kind": "application_type", "range": {"min": 0, "max": 100}},),
            "ProbePercent",
            200,
        ),
        False: (
            ({"name": "Percent", "kind": "value_type", "base": "float32_base", "value_min": 0, "value_max": 100},),
            "Percent",
            200,
        ),
    },
    "interface.init-string-scalar": {True: ((SPEED,), "ProbeSpeed", "fast"), False: ((), "float32", "fast")},
    "interface.init-unwritable-integer": {True: ((SPEED,), "ProbeSpeed", _WIDE_MARK), False: ((), "uint8", _WIDE_MARK)},
}

#: The two shapes that reach a type stub: the element typed by it, and a composite member typed by it.
_STUB_CASES: tuple[tuple[tuple[dict[str, Any], ...], str, object], ...] = (
    ((STUB,), "ForeignT", 1),
    (
        (
            STUB,
            {"name": "ProbeFrame", "kind": "implementation_record", "elements": [{"name": "a", "type": "ForeignT"}]},
        ),
        "ProbeFrame",
        {"a": 1},
    ),
)


def _typed(application: bool, type_name: str) -> dict[str, str]:
    return {("application_type" if application else "implementation_type"): type_name}


def _on_interface(root: Path, application: bool, type_name: str, value: object) -> None:
    element = {"name": "v", **_typed(application, type_name), "init": value}
    write_model_element(root, {"name": "IProbeInit", "kind": "sender_receiver", "data_elements": [element]})
    _widen(root / "interfaces" / "IProbeInit.yaml")


def _on_port(root: Path, application: bool, type_name: str, value: object) -> None:
    element = {"name": "v", **_typed(application, type_name)}
    write_model_element(root, {"name": "IProbeInit", "kind": "sender_receiver", "data_elements": [element]})
    port = {
        "name": "rProbe",
        "direction": "require",
        "interface": "IProbeInit",
        "com_specs": [{"data_element": "v", "init": value}],
    }
    change(root, CONSUMER, lambda document: document["ports"].append(port))
    _widen(root / CONSUMER)


def _on_variable(root: Path, application: bool, type_name: str, value: object) -> None:
    variable = {"name": "vProbe", "access": "implicit", **_typed(application, type_name), "init": value}
    change(root, CONSUMER, lambda document: document.update(variables=[variable]))
    _widen(root / CONSUMER)


_CARRIERS: dict[str, tuple[Callable[[Path, bool, str, object], None], str]] = {
    INTERFACES: (_on_interface, INTERFACES),
    "ports": (_on_port, SWC),
    "variables": (_on_variable, SWC),
}

#: The one function that mints the init rules, for every carrier.
_INIT_SITE = (INIT_VALUES, "_init_site_records")


def _init_build(
    carrier: str, declarations: tuple[dict[str, Any], ...], application: bool, type_name: str, value: object
) -> Build:
    def build(root: Path) -> None:
        _write(root, *declarations)
        _CARRIERS[carrier][0](root, application, type_name, value)

    return build


def _init_rows(rule: str) -> tuple[Witness, ...]:
    rows: list[Witness] = []
    for carrier, (_, layer) in _CARRIERS.items():
        for application in (True, False):
            declarations, type_name, value = _INIT_CASES[rule][application]
            build = _init_build(carrier, declarations, application, type_name, value)
            rows.append(Witness.of(build, layer, APP if application else IMPL, site=_INIT_SITE))
    return tuple(rows)


def _stub_rows() -> tuple[Witness, ...]:
    return tuple(
        Witness.of(_init_build(carrier, declarations, False, type_name, value), layer, IMPL, site=_INIT_SITE)
        for carrier, (_, layer) in _CARRIERS.items()
        for declarations, type_name, value in _STUB_CASES
    )


# --- duplicates, one per layer ---

_DUPLICATED: dict[str, dict[str, Any]] = {
    APP: SPEED,
    BASE: {"name": "raw_base", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8_t"},
    IMPL: {"name": "ProbeRaw", "kind": "value_type", "base": "uint8_base"},
}


def _duplicate(layer: str) -> Build:
    def build(root: Path) -> None:
        _write(root, _DUPLICATED[layer])
        _again(root, _DUPLICATED[layer])

    return build


def _duplicate_rows() -> tuple[Witness, ...]:
    return tuple(
        Witness.of(_duplicate(layer), layer, site=(DATA_TYPES, "_duplicate_data_type_records"))
        for layer in (APP, BASE, IMPL)
    )


def _range_collision(application: bool) -> Build:
    bounded = (
        {"name": "ProbeSpeed", "kind": "application_type", "range": {"min": 0, "max": 9}}
        if application
        else {"name": "ProbeLevel", "kind": "value_type", "base": "float32_base", "value_min": 0, "value_max": 100}
    )
    occupant = (
        {"name": "ProbeSpeed_Range", "kind": "application_type"}
        if application
        else {"name": "ProbeLevel_Range", "kind": "value_type", "base": "float32_base"}
    )
    return lambda root: _write(root, bounded, occupant)


def _cycle(application: bool) -> Build:
    if application:
        first = {"name": "ProbeA", "kind": "record", "fields": [{"name": "b", "type": "ProbeB"}]}
        second = {"name": "ProbeB", "kind": "record", "fields": [{"name": "a", "type": "ProbeA"}]}
    else:
        first = {
            "name": "ProbeFrame",
            "kind": "implementation_record",
            "elements": [{"name": "next", "type": "ProbePtr"}],
        }
        second = {"name": "ProbePtr", "kind": "pointer", "target": "ProbeFrame"}
    return lambda root: _write(root, first, second)


def _maps(root: Path, name: str, *pairs: tuple[str, str]) -> None:
    maps = [{"application": application, "implementation": implementation} for application, implementation in pairs]
    write_model_element(root, {"name": name, "maps": maps}, layer=MAPS)


def _unmapped(root: Path) -> None:
    _write(root, SPEED)
    variable = {"name": "vProbe", "access": "implicit", "application_type": "ProbeSpeed"}
    change(root, CONSUMER, lambda document: document.update(variables=[variable]))


def _double_mapped(root: Path) -> None:
    _write(root, SPEED)
    _maps(root, "ProbeMapsA", ("ProbeSpeed", "uint8"))
    _maps(root, "ProbeMapsB", ("ProbeSpeed", "uint16"))
    change(root, CONSUMER, lambda document: document.update(data_type_mappings=["ProbeMapsA", "ProbeMapsB"]))


def _maps_duplicate(root: Path) -> None:
    _write(root, SPEED)
    _maps(root, "ProbeMaps", ("ProbeSpeed", "uint8"))
    _again(root, {"name": "ProbeMaps", "maps": [{"application": "ProbeSpeed", "implementation": "uint8"}]}, layer=MAPS)


def _pointer_mapped(root: Path) -> None:
    _write(root, SPEED, {"name": "ProbePtr", "kind": "pointer", "target": "uint8"})
    _maps(root, "ProbeMaps", ("ProbeSpeed", "ProbePtr"))


def _composite_map(root: Path) -> None:
    _write(root, SPEED, {"name": "ProbePose", "kind": "record", "fields": [{"name": "x", "type": "ProbeSpeed"}]})
    _maps(root, "ProbeMaps", ("ProbePose", "uint8"))


def _element_type(document: dict[str, Any]) -> None:
    document["data_elements"][0]["implementation_type"] = "Nope"


def _argument_type(document: dict[str, Any]) -> None:
    document["operations"][0]["arguments"][0]["implementation_type"] = "Nope"


def _form_collision(suffix: str, field: dict[str, Any]) -> Build:
    return lambda root: _write(
        root,
        {"name": "ProbeSpeed", "kind": "application_type", "unit": "km/h", **field},
        {"name": f"ProbeSpeed{suffix}", "kind": "application_type"},
    )


def _linear(root: Path) -> None:
    write_model_element(root, {"name": "Kmh"}, layer="units")
    write_model_element(root, {"name": "ProbeLinearScale", "kind": "linear", "unit": "Kmh"})


def _compu_ref(payload: dict[str, Any], *, texttable: bool = False, linear: bool = False) -> Build:
    def build(root: Path) -> None:
        if texttable:
            _write(root, TEXTTABLE)
        if linear:
            _linear(root)
        _write(root, payload)

    return build


def _rows() -> dict[str, tuple[Witness, ...]]:
    stub = {"name": "ProbeFrame", "kind": "implementation_record", "elements": [{"name": "a", "type": "uint8"}]}
    return {
        "data-type.conversion-without-unit": one(
            lambda root: _write(root, {"name": "ProbeSpeed", "kind": "application_type", "conversion": {"factor": 2}}),
            APP,
        ),
        "interface.external-incomplete-reference": one(
            lambda root: _write(
                root,
                {
                    "name": "IForeign",
                    "kind": "external_interface",
                    "external_ref": "/Foreign/PortInterfaces/IForeign",
                    "external_dest": "NOT-A-PORT-INTERFACE",
                },
            ),
            INTERFACES,
        ),
        "data-type.external-incomplete-reference": one(
            lambda root: _write(root, {**STUB, "external_ref": "not a path", "external_dest": "SW-BASE-TYPE"}), IMPL
        ),
        "data-type.duplicate-name": _duplicate_rows(),
        "data-type.compu-method-name-collision": one(
            lambda root: _write(
                root,
                {"name": "Gear", "kind": "enum", "literals": [{"name": "P", "value": 0}]},
                {"name": "Gear_CompuMethod", "kind": "application_type"},
            ),
            APP,
        ),
        "interface.data-element-undeclared-type": one(
            lambda root: change(root, "interfaces/IExample.yaml", _element_type), INTERFACES
        ),
        "interface.argument-undeclared-type": one(
            lambda root: change(root, "interfaces/IDiagnosticService.yaml", _argument_type), INTERFACES
        ),
        **{rule: _init_rows(rule) for rule in _INIT_CASES},
        "interface.init-on-external-type": _stub_rows(),
        "data-type.value-type-undeclared-base": one(
            lambda root: _write(root, {"name": "ProbeRaw", "kind": "value_type", "base": "nope_base"}), IMPL
        ),
        "data-type.reference-type-undeclared-base": one(
            lambda root: _write(root, {"name": "ProbeRef", "kind": "reference_type", "base": "Nope"}), IMPL
        ),
        "data-type.record-field-undeclared-type": one(
            lambda root: _write(
                root, {"name": "ProbeRec", "kind": "record", "fields": [{"name": "a", "type": "Nope"}]}
            ),
            APP,
        ),
        "data-type.record-duplicate-field-name": one(
            lambda root: _write(
                root,
                SPEED,
                {
                    "name": "ProbeRec",
                    "kind": "record",
                    "fields": [{"name": "a", "type": "ProbeSpeed"}, {"name": "a", "type": "ProbeSpeed"}],
                },
            ),
            APP,
        ),
        "data-type.array-undeclared-element-type": one(
            lambda root: _write(root, {"name": "ProbeArray", "kind": "array", "element_type": "Nope", "length": 2}), APP
        ),
        "data-type.enum-duplicate-literal-name": one(
            lambda root: _write(
                root,
                {"name": "Gear", "kind": "enum", "literals": [{"name": "P", "value": 0}, {"name": "P", "value": 1}]},
            ),
            APP,
        ),
        "data-type.enum-duplicate-literal-value": one(
            lambda root: _write(
                root,
                {"name": "Gear", "kind": "enum", "literals": [{"name": "P", "value": 0}, {"name": "R", "value": 0}]},
            ),
            APP,
        ),
        "data-type.cycle": (Witness.of(_cycle(True), APP), Witness.of(_cycle(False), IMPL)),
        "interface.init-constant-name-collision": one(
            lambda root: _write(
                root,
                {
                    "name": "IExample_value_Init",
                    "kind": "sender_receiver",
                    "data_elements": [{"name": "v", "implementation_type": "float32"}],
                },
            ),
            INTERFACES,
        ),
        "data-type.base-type-native-declaration-missing": one(
            lambda root: _write(root, {"name": "raw_base", "kind": "base_type", "size": 8, "encoding": "NONE"}), BASE
        ),
        "data-type.application-type-unmapped": one(_unmapped, SWC),
        "data-type.application-type-double-mapped": one(_double_mapped, SWC),
        "mapping-set.unknown-application": one(lambda root: _maps(root, "ProbeMaps", ("Nope", "uint8")), MAPS),
        "mapping-set.unknown-implementation": (
            Witness.of(lambda root: (_write(root, SPEED), _maps(root, "ProbeMaps", ("ProbeSpeed", "Nope")))[-1], MAPS),
            Witness.of(
                lambda root: (_write(root, SPEED, STUB), _maps(root, "ProbeMaps", ("ProbeSpeed", "ForeignT")))[-1], MAPS
            ),
        ),
        "mapping-set.incompatible-composite-map": one(_composite_map, MAPS),
        "mapping-set.pointer-mapped": one(_pointer_mapped, MAPS),
        "mapping-set.duplicate-name": one(_maps_duplicate, MAPS),
        "data-type.implementation-element-undeclared-type": one(
            lambda root: _write(root, {**stub, "elements": [{"name": "a", "type": "Nope"}]}), IMPL
        ),
        "data-type.implementation-record-duplicate-element-name": one(
            lambda root: _write(
                root, {**stub, "elements": [{"name": "a", "type": "uint8"}, {"name": "a", "type": "uint8"}]}
            ),
            IMPL,
        ),
        "data-type.implementation-array-undeclared-element-type": one(
            lambda root: _write(
                root,
                {
                    "name": "ProbeSamples",
                    "kind": "implementation_array",
                    "element_type": "Nope",
                    "length": 2,
                    "element_name": "E",
                },
            ),
            IMPL,
        ),
        "data-type.pointer-undeclared-target": one(
            lambda root: _write(root, {"name": "ProbePtr", "kind": "pointer", "target": "Nope"}), IMPL
        ),
        "data-type.unit-name-collision": one(_form_collision("_Unit", {}), APP),
        "data-type.compu-name-collision": one(_form_collision("_Compu", {"conversion": {"factor": 2}}), APP),
        "data-type.range-name-collision": (
            Witness.of(_range_collision(True), APP),
            Witness.of(_range_collision(False), IMPL),
        ),
        "unit.duplicate-name": one(
            lambda root: (
                write_model_element(root, {"name": "Kmh"}, layer="units"),
                _again(root, {"name": "Kmh"}, layer="units"),
            )[-1],
            "units",
        ),
        "compu-method.duplicate-name": one(lambda root: (_write(root, TEXTTABLE), _again(root, TEXTTABLE))[-1], COMPU),
        "data-constr.duplicate-name": one(
            lambda root: (
                write_model_element(root, {"name": "ProbeLimits", "min": 0}, layer="data_constraints"),
                _again(root, {"name": "ProbeLimits", "max": 9}, layer="data_constraints"),
            )[-1],
            "data_constraints",
        ),
        "data-type.unknown-unit": one(
            _compu_ref({"name": "ProbeSpeed", "kind": "application_type", "unit_ref": "Kmh"}), APP
        ),
        "data-type.unknown-data-constr": one(
            _compu_ref({"name": "ProbeSpeed", "kind": "application_type", "data_constr_ref": "ProbeLimits"}), APP
        ),
        "data-type.unknown-compu-method": (
            Witness.of(_compu_ref({"name": "Gear", "kind": "enum", "compu_method_ref": "Nope"}), APP),
            Witness.of(
                _compu_ref(
                    {"name": "ProbeRaw", "kind": "value_type", "base": "uint8_base", "compu_method_ref": "Nope"}
                ),
                IMPL,
            ),
        ),
        "compu-method.unknown-unit": one(
            lambda root: write_model_element(root, {"name": "ProbeLinearScale", "kind": "linear", "unit": "Kmh"}), COMPU
        ),
        "data-type.compu-method-wrong-category": (
            Witness.of(_compu_ref({**SPEED, "compu_method_ref": "ProbeGearTable"}, texttable=True), APP, COMPU),
            Witness.of(
                _compu_ref({"name": "Gear", "kind": "enum", "compu_method_ref": "ProbeLinearScale"}, linear=True),
                APP,
                COMPU,
            ),
            Witness.of(
                _compu_ref(
                    {
                        "name": "ProbeRaw",
                        "kind": "value_type",
                        "base": "uint8_base",
                        "compu_method_ref": "ProbeLinearScale",
                    },
                    linear=True,
                ),
                IMPL,
                COMPU,
            ),
        ),
        "data-type.compu-method-on-unresolved-reference-type": one(
            lambda root: _write(
                root,
                TEXTTABLE,
                stub,
                {
                    "name": "ProbeRef",
                    "kind": "reference_type",
                    "base": "ProbeFrame",
                    "compu_method_ref": "ProbeGearTable",
                },
            ),
            IMPL,
        ),
        "compu-method.table-entry-repeated": (
            Witness.of(
                lambda root: _write(
                    root, {**TEXTTABLE, "entries": [{"name": "PARK", "value": 0}, {"name": "PARK", "value": 1}]}
                ),
                COMPU,
            ),
            Witness.of(
                lambda root: _write(
                    root, {**TEXTTABLE, "entries": [{"name": "PARK", "value": 0}, {"name": "DRIVE", "value": 0}]}
                ),
                COMPU,
            ),
        ),
    }


#: ``rule -> its rows``.
TYPE_WITNESSES: dict[str, tuple[Witness, ...]] = _rows()
