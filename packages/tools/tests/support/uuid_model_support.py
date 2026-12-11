"""A model stating a ``uuid`` on one element or member of each kind the contract declares the field on.

:func:`every_uuid_kind_model` commits it through the editing engine, the product's own write path, and
:data:`EMITTED` names, per kind id, the ARXML element the writer emits for that element or member: its tag and its
``SHORT-NAME``. The table is written out from the standard's element names, never read off the writer, and
:func:`uuid_kind_ids` is the contract's set, so a kind the contract adds fails a test by name. :data:`MODEL_ONLY`
names the carriers of a layer the writer does not write (``arxmlBound: false``), each by the element or member the
model states the value on; their UUIDs are model identities and reach no ARXML.

Each stated value is a different form the standard admits (``AR:STRING--SIMPLE``): a bare UUID, a ``DCE:``-prefixed
one and a string holding a tab, so a written value proves it is copied byte for byte.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from engine_model import (
    application_component,
    commit,
    create,
    layer_of,
    partition_operations,
    project_for,
    scaffold_operations,
)
from model_contract_fixtures import load_contract
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.yaml_load import load_yaml_document

#: ``kind id -> (the ARXML tag, its SHORT-NAME)`` of the one element or member :func:`every_uuid_kind_model`
#: states a UUID on.
EMITTED: Mapping[str, tuple[str, str]] = {
    "kind:swc.swc": ("APPLICATION-SW-COMPONENT-TYPE", "Provider"),
    "kind:swc.port": ("P-PORT-PROTOTYPE", "pData"),
    "kind:swc.runnable": ("RUNNABLE-ENTITY", "RunCyclic"),
    "kind:swc.timing_event": ("TIMING-EVENT", "Tick"),
    "kind:swc.init_event": ("INIT-EVENT", "Start"),
    "kind:swc.operation_event": ("OPERATION-INVOKED-EVENT", "Serve"),
    "kind:swc.data_event": ("DATA-RECEIVED-EVENT", "Received"),
    "kind:swc.call_returned_event": ("ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT", "Returned"),
    "kind:swc.data_read": ("VARIABLE-ACCESS", "ReadValue"),
    "kind:swc.data_write": ("VARIABLE-ACCESS", "WriteValue"),
    "kind:swc.operation_call": ("ASYNCHRONOUS-SERVER-CALL-POINT", "CallGet"),
    "kind:swc.variable": ("VARIABLE-DATA-PROTOTYPE", "Shared"),
    "kind:swc.variable_read": ("VARIABLE-ACCESS", "ReadShared"),
    "kind:swc.variable_write": ("VARIABLE-ACCESS", "WriteShared"),
    "kind:swc.exclusive_area": ("EXCLUSIVE-AREA", "Guard"),
    "kind:interfaces.sender_receiver": ("SENDER-RECEIVER-INTERFACE", "IData"),
    "kind:interfaces.client_server": ("CLIENT-SERVER-INTERFACE", "IServer"),
    "kind:interfaces.data_element": ("VARIABLE-DATA-PROTOTYPE", "value"),
    "kind:interfaces.operation": ("CLIENT-SERVER-OPERATION", "Get"),
    "kind:interfaces.argument": ("ARGUMENT-DATA-PROTOTYPE", "arg"),
    "kind:connectors.connector": ("ASSEMBLY-SW-CONNECTOR", "DataLink"),
    "kind:application_types.enum": ("APPLICATION-PRIMITIVE-DATA-TYPE", "Mode"),
    "kind:application_types.record": ("APPLICATION-RECORD-DATA-TYPE", "Pair"),
    "kind:application_types.array": ("APPLICATION-ARRAY-DATA-TYPE", "Speeds"),
    "kind:application_types.application_type": ("APPLICATION-PRIMITIVE-DATA-TYPE", "Speed"),
    "kind:application_types.record_field": ("APPLICATION-RECORD-ELEMENT", "first"),
    "kind:implementation_types.value_type": ("IMPLEMENTATION-DATA-TYPE", "u8"),
    "kind:implementation_types.reference_type": ("IMPLEMENTATION-DATA-TYPE", "u8_ref"),
    "kind:implementation_types.implementation_record": ("IMPLEMENTATION-DATA-TYPE", "Rec"),
    "kind:implementation_types.implementation_array": ("IMPLEMENTATION-DATA-TYPE", "Arr"),
    "kind:implementation_types.pointer": ("IMPLEMENTATION-DATA-TYPE", "Ptr"),
    "kind:implementation_types.implementation_element": ("IMPLEMENTATION-DATA-TYPE-ELEMENT", "field"),
    "kind:base_types.base_type": ("SW-BASE-TYPE", "uint8_base"),
    "kind:compositions.composition": ("COMPOSITION-SW-COMPONENT-TYPE", "Root"),
    "kind:compositions.composition_port": ("P-PORT-PROTOTYPE", "pOut"),
    "kind:compositions.composition_member": ("SW-COMPONENT-PROTOTYPE", "Provider"),
    "kind:compositions.delegation": ("DELEGATION-SW-CONNECTOR", "Out"),
    "kind:mapping_sets.mapping_set": ("DATA-TYPE-MAPPING-SET", "Maps"),
    "kind:units.unit": ("UNIT", "Kmh"),
    "kind:compu_methods.texttable": ("COMPU-METHOD", "ModeTable"),
    "kind:compu_methods.linear": ("COMPU-METHOD", "Scale"),
    "kind:data_constraints.data_constr": ("DATA-CONSTR", "Range"),
}

#: ``kind id -> the element or member`` :func:`every_uuid_kind_model` states a UUID on, for a kind of a layer that
#: is not written to ARXML.
MODEL_ONLY: Mapping[str, str] = {
    "kind:tasks.task": "Task_10ms",
    "kind:tasks.task_runnable_ref": "Task_10ms runnables[Provider.RunCyclic]",
}

_FORMS = ("00000000-0000-4000-8000-{n:012d}", "DCE:00000000-0000-4000-8000-{n:012d}", "uuid\tnumber {n}")


def uuid_kind_ids() -> set[str]:
    """Return the kind ids whose contract declaration names a ``uuid`` field."""
    return {
        kind["id"]
        for layer in load_contract()["layers"]
        for kind in layer["kinds"]
        if any(field["name"] == UUID_FIELD for field in kind["fields"])
    }


def arxml_uuid_kind_ids() -> set[str]:
    """Return the kind ids of :func:`uuid_kind_ids` whose layer the contract does not declare ``arxmlBound: false``."""
    return {
        kind["id"]
        for layer in load_contract()["layers"]
        if layer.get("arxmlBound", True)
        for kind in layer["kinds"]
        if any(field["name"] == UUID_FIELD for field in kind["fields"])
    }


def stated_uuid(kind_id: str) -> str:
    """Return the value :func:`every_uuid_kind_model` states on *kind_id*'s element or member.

    The :data:`MODEL_ONLY` kinds are numbered after every :data:`EMITTED` one, so adding one moves no ARXML value.
    """
    ordered = [*sorted(EMITTED), *sorted(MODEL_ONLY)]
    number = ordered.index(kind_id) + 1
    return _FORMS[number % len(_FORMS)].format(n=number)


def _u(kind: str, value: Mapping[str, Any]) -> dict[str, Any]:
    """*value* stating the UUID of the kind ``kind:<layer>.<kind>`` names by its last segment."""
    (kind_id,) = (each for each in (*EMITTED, *MODEL_ONLY) if each.rsplit(".", 1)[1] == kind)
    return {**value, UUID_FIELD: stated_uuid(kind_id)}


def _task_operations() -> list[dict[str, Any]]:
    """Return the ``create`` of a partition and of a task stating its UUID and its one entry's."""
    task = _u(
        "task",
        {
            "name": "Task_10ms",
            "period": 0.01,
            "priority": 1,
            "partition": "P0",
            "runnables": [_u("task_runnable_ref", {"swc": "Provider", "runnable": "RunCyclic"})],
        },
    )
    return [*partition_operations("P0"), create(layer_of("task"), "Task_10ms", task)]


def _types() -> list[dict[str, Any]]:
    elements = {
        "base_type": {
            "name": "uint8_base",
            "kind": "base_type",
            "size": 8,
            "encoding": "NONE",
            "native_declaration": "uint8",
        },
        "value_type": {"name": "u8", "kind": "value_type", "base": "uint8_base"},
        "reference_type": {"name": "u8_ref", "kind": "reference_type", "base": "u8"},
        "implementation_record": {
            "name": "Rec",
            "kind": "implementation_record",
            "elements": [_u("implementation_element", {"name": "field", "type": "u8"})],
        },
        "implementation_array": {
            "name": "Arr",
            "kind": "implementation_array",
            "element_type": "u8",
            "length": 2,
            "element_name": "item",
        },
        "pointer": {"name": "Ptr", "kind": "pointer", "target": "u8"},
        "application_type": {"name": "Speed", "kind": "application_type"},
        "enum": {"name": "Mode", "kind": "enum", "literals": [{"name": "OFF", "value": 0}]},
        "record": {
            "name": "Pair",
            "kind": "record",
            "fields": [_u("record_field", {"name": "first", "type": "Speed"})],
        },
        "array": {"name": "Speeds", "kind": "array", "element_type": "Speed", "length": 4},
        "mapping_set": {"name": "Maps"},
        "unit": {"name": "Kmh", "display_name": "km/h"},
        "texttable": {"name": "ModeTable", "kind": "texttable", "entries": [{"name": "OFF", "value": 0}]},
        "linear": {"name": "Scale", "kind": "linear", "unit": "Kmh"},
        "data_constr": {"name": "Range", "min": 0, "max": 10},
    }
    return [create(layer_of(kind), value["name"], _u(kind, value)) for kind, value in elements.items()]


def _interfaces() -> list[dict[str, Any]]:
    data = {
        "name": "IData",
        "kind": "sender_receiver",
        "data_elements": [_u("data_element", {"name": "value", "implementation_type": "u8"})],
    }
    operation = {
        "name": "Get",
        "arguments": [_u("argument", {"name": "arg", "direction": "in", "implementation_type": "u8"})],
    }
    server = {"name": "IServer", "kind": "client_server", "operations": [_u("operation", operation)]}
    return [
        create(layer_of("sender_receiver"), "IData", _u("sender_receiver", data)),
        create(layer_of("client_server"), "IServer", _u("client_server", server)),
    ]


def _provider() -> dict[str, Any]:
    return _u(
        "swc",
        application_component(
            "Provider",
            ports=[
                _u("port", {"name": "pData", "direction": "provide", "interface": "IData"}),
                {"name": "pServer", "direction": "provide", "interface": "IServer"},
            ],
            variables=[_u("variable", {"name": "Shared", "access": "explicit", "implementation_type": "u8"})],
            exclusive_areas=[_u("exclusive_area", {"name": "Guard"})],
            runnables=[
                _u(
                    "runnable",
                    {
                        "name": "RunCyclic",
                        "events": [_u("timing_event", {"type": "timing", "period": 0.01, "name": "Tick"})],
                        "writes": [_u("data_write", {"port": "pData", "element": "value", "name": "WriteValue"})],
                        "writes_variables": [_u("variable_write", {"variable": "Shared", "name": "WriteShared"})],
                    },
                ),
                {"name": "RunInit", "events": [_u("init_event", {"type": "init", "name": "Start"})]},
                {
                    "name": "RunServe",
                    "events": [
                        _u(
                            "operation_event",
                            {"type": "operation", "port": "pServer", "operation": "Get", "name": "Serve"},
                        )
                    ],
                    "reads_variables": [_u("variable_read", {"variable": "Shared", "name": "ReadShared"})],
                },
            ],
        ),
    )


def _consumer() -> dict[str, Any]:
    return application_component(
        "Consumer",
        ports=[
            {"name": "rData", "direction": "require", "interface": "IData"},
            {"name": "rClient", "direction": "require", "interface": "IServer"},
        ],
        runnables=[
            {
                "name": "RunReceive",
                "events": [_u("data_event", {"type": "data", "port": "rData", "element": "value", "name": "Received"})],
                "reads": [_u("data_read", {"port": "rData", "element": "value", "name": "ReadValue"})],
                "calls": [
                    _u(
                        "operation_call",
                        {"port": "rClient", "operation": "Get", "asynchronous": True, "name": "CallGet"},
                    )
                ],
            },
            {
                "name": "RunReturned",
                "events": [
                    _u(
                        "call_returned_event",
                        {"type": "call_returned", "port": "rClient", "operation": "Get", "name": "Returned"},
                    )
                ],
            },
        ],
    )


def _root(value: Mapping[str, Any]) -> dict[str, Any]:
    return _u(
        "composition",
        {
            **value,
            "ports": [_u("composition_port", {"name": "pOut", "direction": "provide", "interface": "IData"})],
            "members": [
                _u("composition_member", {"name": "Provider", "type": "Provider"}),
                {"name": "Consumer", "type": "Consumer"},
            ],
            "delegations": [
                _u("delegation", {"name": "Out", "port": "pOut", "member": "Provider", "member_port": "pData"})
            ],
        },
    )


def every_uuid_kind_operations() -> list[dict[str, Any]]:
    """Return the ``create`` of every element of the model, the scaffold's ``Root`` among them."""
    operations = []
    for operation in scaffold_operations():
        if operation["address"]["element"] == "Root":
            operation["value"] = _root(operation["value"])
        operations.append(operation)
    connectors = [
        _u(
            "connector",
            {
                "name": "DataLink",
                "from": {"swc": "Provider", "port": "pData"},
                "to": {"swc": "Consumer", "port": "rData"},
            },
        ),
        {
            "name": "ServerLink",
            "from": {"swc": "Provider", "port": "pServer"},
            "to": {"swc": "Consumer", "port": "rClient"},
        },
    ]
    return [
        *operations,
        *_types(),
        *_interfaces(),
        create(layer_of("swc"), "Provider", _provider()),
        create(layer_of("swc"), "Consumer", _consumer()),
        *(create(layer_of("connector"), each["name"], each) for each in connectors),
        *_task_operations(),
    ]


def every_uuid_kind_model(model_root: Path) -> Path:
    """Commit the model stating a UUID on each kind of :data:`EMITTED` into *model_root*; return *model_root*.

    The engine mints a UUID for every other element and member, which :func:`held_uuids` lists with the stated ones.
    """
    commit(project_for(model_root), *every_uuid_kind_operations())
    return model_root


def held_uuids(model_root: Path, *, written_to_arxml: bool = False) -> list[str]:
    """Return every ``uuid`` the element files under *model_root* hold, at any depth, stated or minted.

    With *written_to_arxml*, the files of a layer the contract declares ``arxmlBound: false`` are left out: the
    values the writer can write.
    """
    held: list[str] = []
    unwritten = {
        layer["storage"]["directory"] for layer in load_contract()["layers"] if layer.get("arxmlBound", True) is False
    }

    def collect(node: Any) -> None:
        if isinstance(node, dict):
            if isinstance(node.get(UUID_FIELD), str):
                held.append(node[UUID_FIELD])
            for value in node.values():
                collect(value)
        elif isinstance(node, list):
            for value in node:
                collect(value)

    for path in sorted(model_root.rglob("*.yaml"), key=lambda each: each.as_posix()):
        if written_to_arxml and path.relative_to(model_root).parts[0] in unwritten:
            continue
        collect(load_yaml_document(path.read_text(encoding="utf-8")))
    return held
