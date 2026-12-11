"""Sender-receiver and client-server interfaces created through the editing engine.

What the file holds after a create, what reads back, and what a create refuses, as the engine answers it
(``engine_refusal.refused``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from engine_model import (
    commit,
    commit_on_scaffold,
    create,
    float32_types,
    sender_receiver,
    stored_document,
    stored_path,
)
from engine_refusal import refused
from swcraft_tools.reader import read_interfaces
from swcraft_tools.schema import CSInterface

SPEED = {"name": "speed", "implementation_type": "float32"}

OPERATIONS = [
    {
        "name": "ReadDtc",
        "arguments": [
            {"name": "request", "direction": "in", "implementation_type": "float32"},
            {"name": "response", "direction": "out", "implementation_type": "float32"},
        ],
    }
]


def _sr(name: str, *elements: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return create(
        "interfaces", name, {"name": name, "kind": "sender_receiver", "data_elements": list(elements), **fields}
    )


def _cs(name: str, operations: Any = None, **fields: Any) -> dict[str, Any]:
    value = {"name": name, "kind": "client_server", "operations": OPERATIONS if operations is None else operations}
    return create("interfaces", name, {**value, **fields})


@pytest.fixture
def project(tmp_path: Path) -> Path:
    commit_on_scaffold(tmp_path / "model", *float32_types())
    return tmp_path


def _interface(project: Path, name: str) -> Any:
    return next(interface for interface in read_interfaces(str(project / "model")) if interface.name == name)


# ---------------------------------------------------------------------------
# Sender-receiver
# ---------------------------------------------------------------------------


def test_a_sender_receiver_interface_is_stored_and_reads_back(project: Path) -> None:
    commit(project, _sr("IMulti", SPEED, {"name": "torque", "implementation_type": "float32"}))

    document = stored_document(project, "interfaces", "IMulti")
    assert (document["name"], document["kind"]) == ("IMulti", "sender_receiver")
    assert [element.name for element in _interface(project, "IMulti").data_elements] == ["speed", "torque"]


def test_without_init_or_description_the_file_holds_neither_key(project: Path, fixed_uuids: list[str]) -> None:
    commit(project, _sr("ISpeed", SPEED))

    interface, element = fixed_uuids[-2:]
    assert stored_path(project, "interfaces", "ISpeed").read_text(encoding="utf-8") == (
        "name: ISpeed\nkind: sender_receiver\ndata_elements:\n- name: speed\n  implementation_type: float32\n"
        f"  uuid: {element}\nuuid: {interface}\n"
    )
    assert _interface(project, "ISpeed").description == ""


def test_a_description_is_written_and_reads_back(project: Path) -> None:
    commit(project, _sr("ISpeed", SPEED, description="Wheel speed sender/receiver interface."))

    assert stored_document(project, "interfaces", "ISpeed")["description"] == "Wheel speed sender/receiver interface."
    assert _interface(project, "ISpeed").description == "Wheel speed sender/receiver interface."


def test_an_init_value_of_every_shape_lands_in_the_file_and_reads_back(project: Path) -> None:
    """A scalar, a record's mapping, an array's list and an enumeration's literal, each typed by a declared type."""
    coord = {"name": "Coord_T", "kind": "enum", "literals": [{"name": "LOW", "value": 0}, {"name": "HIGH", "value": 1}]}
    point = {
        "name": "Point_T",
        "kind": "record",
        "fields": [{"name": "x", "type": "Coord_T"}, {"name": "y", "type": "Coord_T"}],
    }
    triple = {"name": "Triple_T", "kind": "array", "element_type": "Coord_T", "length": 3}
    inits = [255, {"x": "LOW", "y": "HIGH"}, ["LOW", "HIGH", "LOW"], "HIGH"]
    elements = [
        {"name": "counter", "implementation_type": "float32", "init": inits[0]},
        {"name": "point", "application_type": "Point_T", "init": inits[1]},
        {"name": "triple", "application_type": "Triple_T", "init": inits[2]},
        {"name": "mode", "application_type": "Coord_T", "init": inits[3]},
    ]

    commit(
        project,
        *(create("application_types", value["name"], value) for value in (coord, point, triple)),
        _sr("IInits", *elements),
    )

    assert [element["init"] for element in stored_document(project, "interfaces", "IInits")["data_elements"]] == inits
    assert [element.init for element in _interface(project, "IInits").data_elements] == inits


def test_an_init_the_schema_refuses_is_a_schema_violation(project: Path) -> None:
    response = refused(project, _sr("INaN", {**SPEED, "init": float("nan")}))

    assert response["error"] == "schema-violation"
    assert response["addresses"] == [{"layer": "interfaces", "element": "INaN"}]


def test_a_sender_receiver_name_the_layer_holds_is_refused(project: Path) -> None:
    commit(project, _sr("ISpeed", SPEED))

    assert refused(project, _sr("ISpeed", SPEED))["error"] == "identity-conflict"


# ---------------------------------------------------------------------------
# Client-server
# ---------------------------------------------------------------------------


def test_a_client_server_interface_is_stored_in_block_style_and_reads_back(project: Path) -> None:
    commit(project, _cs("IDiagnostic"))

    interface = _interface(project, "IDiagnostic")
    assert isinstance(interface, CSInterface)
    (operation,) = interface.operations
    assert operation.name == "ReadDtc"
    assert [(a.name, a.direction, a.implementation_type) for a in operation.arguments] == [
        ("request", "in", "float32"),
        ("response", "out", "float32"),
    ]
    assert "{" not in stored_path(project, "interfaces", "IDiagnostic").read_text(encoding="utf-8")


def test_an_operation_with_no_arguments_is_committed(project: Path) -> None:
    commit(project, _cs("IControl", [{"name": "Reset", "arguments": []}]))

    assert _interface(project, "IControl").operations[0].arguments == []


def test_a_client_server_description_is_written_only_when_given(project: Path) -> None:
    commit(project, _cs("IDiagnostic", description="Diagnostic service interface."), _cs("IPlain"))

    assert stored_document(project, "interfaces", "IDiagnostic")["description"] == "Diagnostic service interface."
    assert _interface(project, "IDiagnostic").description == "Diagnostic service interface."
    assert "description" not in stored_document(project, "interfaces", "IPlain")
    assert _interface(project, "IPlain").description == ""


@pytest.mark.parametrize("held", ["client_server", "sender_receiver"])
def test_a_client_server_name_any_interface_holds_is_refused(project: Path, held: str) -> None:
    commit(project, _cs("IFoo") if held == "client_server" else sender_receiver("IFoo", "speed", "float32"))

    response = refused(project, _cs("IFoo"))

    assert response["error"] == "identity-conflict"
    assert response["addresses"] == [{"layer": "interfaces", "element": "IFoo"}]


@pytest.mark.parametrize("name", ["a/b", "a\\b", "a..b", ""])
def test_a_name_that_is_no_single_path_segment_is_refused(project: Path, name: str) -> None:
    assert refused(project, _cs(name))["error"] == "schema-violation"


@pytest.mark.parametrize(
    "operations",
    [
        pytest.param([], id="empty"),
        pytest.param(None, id="none"),
        pytest.param(
            [{"name": "R", "arguments": [{"name": "req", "direction": "bad_dir", "implementation_type": "float32"}]}],
            id="argument-direction",
        ),
    ],
)
def test_operations_the_schema_refuses_are_a_schema_violation(project: Path, operations: Any) -> None:
    value = {"name": "IBad", "kind": "client_server", "operations": operations}

    response = refused(project, create("interfaces", "IBad", value))

    assert response["error"] == "schema-violation"
    assert response["addresses"] == [{"layer": "interfaces", "element": "IBad"}]
