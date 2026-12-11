"""The source model, its exports, the closure's type names and the target seeds under ``import_component``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from model_files import model_element_path, model_element_storage_name, write_model_element
from swcraft_tools.component_exchange import (
    ComponentImportReport,
    export_component,
)
from swcraft_tools.reader import read_data_types, read_layer

# Fixture model: TargetSwc exercises both interface kinds and six data type kinds: base type, value type,
# application type, enum (via a record field; a direct enum-typed element is
# ``test_component_import.py``'s TestDirectEnumInterface), record and array. OtherSwc/IOther/Other_T prove
# unrelated content never leaks into the exchange.


def write_source_yaml(path: Path, data: dict[str, Any]) -> None:
    """Write *data* as the source model's own authored YAML, LF on every host.

    ``newline="\\n"`` matters: with CRLF on Windows the digest test that hashes these
    files disagreed with the LF the importer writes. A ``data_types/<stem>.yaml`` path for
    a typed payload is routed to its kind's layer, keeping the stem.
    """
    if path.parent.name == "data_types" and data.get("kind") is not None:
        path = model_element_path(path.parent.parent, path.stem, kind=data["kind"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(yaml.safe_dump(data, default_flow_style=False, sort_keys=False))


def type_layer_elements(model_root: str) -> list[Any]:
    """Return every element of the base, application and implementation type layers."""
    return [
        *read_layer(model_root, "base_types"),
        *read_layer(model_root, "application_types"),
        *read_data_types(model_root),
    ]


def build_source_model(tmp_path: Path, *, speed_init: object | None = None) -> str:
    """Build the source closure; ``speed_init``, when given, goes on ``ISpeed``'s first data element."""
    model_root = tmp_path / "source_model"
    dt = model_root / "data_types"
    # Each value type rests on a `{name}_base` base type, which declares its C
    # type name: the writer never derives one.
    write_source_yaml(
        model_element_path(model_root, "uint8_base", kind="base_type"),
        {"name": "uint8_base", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8"},
    )
    write_source_yaml(dt / "uint8.yaml", {"name": "uint8", "kind": "value_type", "base": "uint8_base"})
    write_source_yaml(
        model_element_path(model_root, "float32_base", kind="base_type"),
        {
            "name": "float32_base",
            "kind": "base_type",
            "size": 32,
            "encoding": "IEEE754",
            "native_declaration": "float32",
        },
    )
    write_source_yaml(dt / "float32.yaml", {"name": "float32", "kind": "value_type", "base": "float32_base"})
    write_source_yaml(dt / "Speed_T.yaml", {"name": "Speed_T", "kind": "value_type", "base": "float32_base"})
    write_source_yaml(
        dt / "Gear_T.yaml",
        {
            "name": "Gear_T",
            "kind": "enum",
            "literals": [{"name": "PARK", "value": 0}, {"name": "DRIVE", "value": 1}],
        },
    )
    write_source_yaml(
        dt / "Pose_T.yaml",
        {
            "name": "Pose_T",
            "kind": "record",
            "fields": [{"name": "x", "type": "Distance_T"}, {"name": "gear", "type": "Gear_T"}],
        },
    )
    # A composite member names the application (physical) type; the mapping set
    # carries the implementation type each stores as. `Distance_T` declares no
    # physics, `Velocity_T` all three optional fields, so both shapes are in the closure.
    write_source_yaml(
        dt / "Samples_T.yaml", {"name": "Samples_T", "kind": "array", "element_type": "Velocity_T", "length": 4}
    )
    write_source_yaml(dt / "Distance_T.yaml", {"name": "Distance_T", "kind": "application_type"})
    write_source_yaml(
        dt / "Velocity_T.yaml",
        {
            "name": "Velocity_T",
            "kind": "application_type",
            "unit": "km/h",
            "conversion": {"factor": 0.1, "offset": 0.0},
            "range": {"min": 0.0, "max": 400.0},
        },
    )
    write_model_element(
        model_root,
        {
            "name": "PhysicalTypes",
            "maps": [
                {"application": "Distance_T", "implementation": "float32"},
                {"application": "Velocity_T", "implementation": "Speed_T"},
            ],
        },
        layer="mapping_sets",
    )
    write_source_yaml(
        model_element_path(model_root, "Other_T_base", kind="base_type"),
        {"name": "Other_T_base", "kind": "base_type", "size": 16, "encoding": "NONE", "native_declaration": "Other_T"},
    )
    write_source_yaml(dt / "Other_T.yaml", {"name": "Other_T", "kind": "value_type", "base": "Other_T_base"})

    ifaces = model_root / "interfaces"
    write_source_yaml(
        ifaces / "ISpeed.yaml",
        {
            "name": "ISpeed",
            "kind": "sender_receiver",
            "data_elements": [
                {"name": "speed", "implementation_type": "Speed_T"}
                if speed_init is None
                else {"name": "speed", "implementation_type": "Speed_T", "init": speed_init},
                {"name": "pose", "application_type": "Pose_T"},
            ],
        },
    )
    write_source_yaml(
        ifaces / "ICalib.yaml",
        {
            "name": "ICalib",
            "kind": "client_server",
            "operations": [
                {
                    "name": "SetOffset",
                    "arguments": [
                        {"name": "samples", "direction": "in", "application_type": "Samples_T"},
                        {"name": "raw", "direction": "out", "implementation_type": "uint8"},
                    ],
                }
            ],
        },
    )
    write_source_yaml(
        ifaces / "IOther.yaml",
        {
            "name": "IOther",
            "kind": "sender_receiver",
            "data_elements": [{"name": "v", "implementation_type": "Other_T"}],
        },
    )

    swc = model_root / "swc"
    write_source_yaml(
        swc / "body" / "TargetSwc.yaml",
        {
            "name": "TargetSwc",
            "type": "application",
            "ports": [
                {"name": "pSpeed", "direction": "provide", "interface": "ISpeed"},
                {"name": "rCalib", "direction": "require", "interface": "ICalib"},
            ],
            "runnables": [
                {
                    "name": "TargetRunnable",
                    "min_start_interval": 0.005,
                    "events": [{"type": "timing", "period": 0.01}, {"type": "init"}],
                }
            ],
            "handle_termination_and_restart": "no_support",
        },
    )
    write_source_yaml(
        swc / "body" / "OtherSwc.yaml",
        {
            "name": "OtherSwc",
            "ports": [{"name": "pOther", "direction": "provide", "interface": "IOther"}],
            "handle_termination_and_restart": "no_support",
        },
    )
    return str(model_root)


def export_target(tmp_path: Path) -> tuple[str, Path]:
    """Build the source model and export TargetSwc; return (source_model_root, arxml_path)."""
    source_root = build_source_model(tmp_path)
    arxml = tmp_path / "TargetSwc.arxml"
    export_component(source_root, "TargetSwc", str(arxml))
    return source_root, arxml


#: The value :func:`export_target_with_init` puts on ``ISpeed.speed``: exactly
#: representable in binary, so the ARXML text, the read value and the written
#: YAML are all ``1.5`` and the assertions are about the exchange, not float formatting.
SPEED_INIT = 1.5


def export_target_with_init(tmp_path: Path, value: object = SPEED_INIT) -> tuple[str, Path]:
    """Run :func:`export_target` over a source whose ``ISpeed.speed`` declares *value* as its init."""
    source_root = build_source_model(tmp_path, speed_init=value)
    arxml = tmp_path / "TargetSwcWithInit.arxml"
    export_component(source_root, "TargetSwc", str(arxml))
    return source_root, arxml


#: Every type name of ``TargetSwc``'s closure, sorted, across the base, application and implementation layers.
CLOSURE_TYPE_NAMES = [
    "Distance_T",
    "Gear_T",
    "Pose_T",
    "Samples_T",
    "Speed_T",
    "Velocity_T",
    "float32_base",
    "uint8",
    "uint8_base",
]

#: The closure's base types -- the two ``{name}_base`` files ``build_source_model`` writes.
CLOSURE_BASE_TYPE_NAMES = frozenset({"float32_base", "uint8_base"})

#: The closure's application types (layer ``application_types``).
CLOSURE_APPLICATION_TYPE_NAMES = frozenset({"Distance_T", "Gear_T", "Pose_T", "Samples_T", "Velocity_T"})


def closure_type_layer(name: str) -> str:
    """Return the layer closure type *name* is stored in: base, application or implementation types."""
    if name in CLOSURE_BASE_TYPE_NAMES:
        return "base_types"
    if name in CLOSURE_APPLICATION_TYPE_NAMES:
        return "application_types"
    return "implementation_types"


def closure_type_storage_name(name: str) -> str:
    """Return the model-root-relative file of closure type *name*, in the layer :func:`closure_type_layer` names."""
    return model_element_storage_name(name, layer=closure_type_layer(name))


def export_with_foreign_access(tmp_path: Path, ports: list[str], elements: list[str], *points: str) -> Path:
    """Build a ``TargetSwc`` export carrying send points no SWCraft writer would emit.

    The source gains the ports and ``ISpeed`` elements the points name, so every
    reference resolves, but no access list; the points are spliced in as text, the
    only way to build shapes the writer refuses to generate.
    """
    root = Path(build_source_model(tmp_path))
    interface_file = root / "interfaces" / "ISpeed.yaml"
    interface = yaml.safe_load(interface_file.read_text(encoding="utf-8"))
    interface["data_elements"] += [{"name": name, "implementation_type": "uint8"} for name in elements]
    write_source_yaml(interface_file, interface)
    swc_file = root / "swc" / "body" / "TargetSwc.yaml"
    swc = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
    swc["ports"] += [{"name": name, "direction": "provide", "interface": "ISpeed"} for name in ports]
    write_source_yaml(swc_file, swc)

    arxml = tmp_path / "TargetSwc.arxml"
    export_component(str(root), "TargetSwc", str(arxml))
    anchor = "<SYMBOL>TargetRunnable</SYMBOL>"
    text = arxml.read_text(encoding="utf-8")
    assert text.count(anchor) == 1
    text = text.replace(anchor, anchor + "<DATA-SEND-POINTS>" + "".join(points) + "</DATA-SEND-POINTS>")
    arxml.write_text(text, encoding="utf-8", newline="\n")
    return arxml


R4_NAMESPACE = "http://autosar.org/schema/r4.0"


# A TargetSwc that is valid SWCraft YAML but diverges from the exported one
# (fewer ports, no runnables) — the update-eligible collision fixture.
DIVERGENT_TARGET_SWC = {
    "name": "TargetSwc",
    "type": "application",
    "ports": [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}],
}


def seed_identical_shared_definitions(source_root: str, model_root: Path) -> None:
    """Copy the component's shared interfaces/data types into the target, leaving the SWC the only decision."""
    for name in ("ISpeed", "ICalib"):
        target = model_root / "interfaces" / f"{name}.yaml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((Path(source_root) / "interfaces" / f"{name}.yaml").read_bytes())
    for name in CLOSURE_TYPE_NAMES:
        target = model_root / closure_type_storage_name(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((Path(source_root) / closure_type_storage_name(name)).read_bytes())


# SWComponent.memory across the exchange: a budget the ARXML cannot carry,
# excluded from the divergence comparison like `description` and never taken
# from the source on `--update` (the imported absence means "unknown", not "zero").
TARGET_SWC_WITH_MEMORY = {
    "name": "TargetSwc",
    "type": "application",
    "ports": [
        {"name": "pSpeed", "direction": "provide", "interface": "ISpeed"},
        {"name": "rCalib", "direction": "require", "interface": "ICalib"},
    ],
    "runnables": [
        {
            "name": "TargetRunnable",
            "min_start_interval": 0.005,
            "events": [{"type": "timing", "period": 0.01}, {"type": "init"}],
        }
    ],
    "memory": {"RAM": 2048, "ROM": 8192},
}


def report_fields_without_paths(report: ComponentImportReport) -> dict[str, Any]:
    """Return every report field except the two that carry absolute temp paths."""
    return {
        "swc": report.swc,
        "swc_action": report.swc_action,
        "dry_run": report.dry_run,
        "swc_diff_preview": report.swc_diff_preview,
        "preserved_memory": report.preserved_memory,
        "preserved_access_lists": report.preserved_access_lists,
        "created_interfaces": report.created_interfaces,
        "reused_interfaces": report.reused_interfaces,
        "created_data_types": report.created_data_types,
        "reused_data_types": report.reused_data_types,
        "skip_lines": report.skip_lines,
        "access_collapse_lines": report.access_collapse_lines,
    }


def send_point_xml(name: str, port: str, element: str) -> str:
    """Build a ``VARIABLE-ACCESS`` send point *name* of *port*'s data element *element*, as ARXML text."""
    return (
        f"<VARIABLE-ACCESS><SHORT-NAME>{name}</SHORT-NAME><ACCESSED-VARIABLE><AUTOSAR-VARIABLE-IREF>"
        f'<PORT-PROTOTYPE-REF DEST="P-PORT-PROTOTYPE">/ComponentTypes/TargetSwc/{port}</PORT-PROTOTYPE-REF>'
        f'<TARGET-DATA-PROTOTYPE-REF DEST="VARIABLE-DATA-PROTOTYPE">/PortInterfaces/ISpeed/{element}'
        "</TARGET-DATA-PROTOTYPE-REF></AUTOSAR-VARIABLE-IREF></ACCESSED-VARIABLE></VARIABLE-ACCESS>"
    )


def physical_source_model(tmp_path: Path, *, named_sets: list[str] | None = None) -> str:
    """Build a one-component source model whose port speaks the application type ``Spd_T``.

    ``PhysMaps`` also maps ``Other_T``, which nothing in the closure reaches, so the
    exported set is wider than the closure. ``named_sets`` is the component's
    ``data_type_mappings``.
    """
    root = tmp_path / "physical_source"
    types: list[dict[str, Any]] = [
        {"name": "u8b", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8"},
        {"name": "u8", "kind": "value_type", "base": "u8b"},
        {"name": "u16b", "kind": "base_type", "size": 16, "encoding": "NONE", "native_declaration": "uint16"},
        {"name": "u16", "kind": "value_type", "base": "u16b"},
        {
            "name": "Spd_T",
            "kind": "application_type",
            "unit": "km/h",
            "conversion": {"factor": 0.1, "offset": 2.0},
            "range": {"min": 0.0, "max": 400.0},
        },
        {"name": "Other_T", "kind": "application_type", "unit": "deg"},
    ]
    for data_type in types:
        write_source_yaml(model_element_path(root, data_type["name"], kind=data_type["kind"]), data_type)
    write_model_element(
        root,
        {
            "name": "PhysMaps",
            "maps": [
                {"application": "Spd_T", "implementation": "u8"},
                {"application": "Other_T", "implementation": "u16"},
            ],
        },
        layer="mapping_sets",
    )
    write_source_yaml(
        root / "interfaces" / "ISpeed.yaml",
        {
            "name": "ISpeed",
            "kind": "sender_receiver",
            "data_elements": [{"name": "speed", "application_type": "Spd_T"}],
        },
    )
    write_source_yaml(
        root / "swc" / "body" / "TargetSwc.yaml",
        {
            "name": "TargetSwc",
            "type": "application",
            "ports": [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}],
            "data_type_mappings": list(named_sets if named_sets is not None else ["PhysMaps"]),
            "handle_termination_and_restart": "no_support",
        },
    )
    return str(root)
