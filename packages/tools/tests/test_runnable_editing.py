"""Runnables, their events and access lists, and a component's untouched fields, edited through the editing engine.

A refusal is asserted as the engine answers it (``engine_refusal.refused``). An edit rewrites the whole component
file through the contract-derived serializer, so the survival tests below hold every field an edit does not name
to its value before the edit: the declared level, a port's measures, the three trace links and the access lists.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from engine_model import (
    PARTITION_CORE,
    application_component,
    commit,
    commit_on_scaffold,
    complete_component,
    create,
    float32_types,
    remove,
    requirement,
    root_member,
    sender_receiver,
    stored_document,
    stored_path,
)
from engine_refusal import refused
from fixed_uuids import without_uuids
from swcraft_tools.reader import read_swc_model
from swcraft_tools.yaml_load import load_yaml_document


def _requirement(req_id: str, version: int = 1) -> dict[str, Any]:
    operation = requirement(req_id, "T", "The system shall limit torque.")
    operation["value"].update(version=version, asil="D")
    return operation


_PORTS = [
    {"name": "rSpeed", "direction": "require", "interface": "ISpeed"},
    {"name": "pTorque", "direction": "provide", "interface": "ITorque"},
    {"name": "rDiag", "direction": "require", "interface": "IDiag"},
]

#: The runnable the access lists live on, as the fixture writes it.
CONTROL_RUN = {
    "name": "ControlRun",
    "events": [{"type": "timing", "period": 0.01}],
    "reads": [{"port": "rSpeed", "element": "value"}, {"port": "rSpeed", "element": "valid", "by": "value"}],
    "writes": [{"port": "pTorque", "element": "valid"}, {"port": "pTorque", "element": "value"}],
    "calls": [{"port": "rDiag", "operation": "ReadDtc"}],
}

#: A component holding every field an edit must leave alone: a level, a port's measures, three links, the lists.
GUARD = {
    "name": "Guard",
    "type": "application",
    "group": "body",
    "ports": [
        {**_PORTS[0], "measures": {"value": "End-to-end protection profile 4."}, "satisfies": ["REQ_PORT@1"]},
        *_PORTS[1:],
    ],
    "runnables": [CONTROL_RUN, {"name": "Idle", "events": [], "satisfies": ["REQ_RUN@2"]}],
    "asil": "D",
    "satisfies": ["REQ_001@1"],
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """``Guard`` as :data:`GUARD`, ``Foo`` with :data:`_PORTS` and no runnable, both placed, and an advisory ``RAM``."""
    operations = [
        *float32_types(),
        sender_receiver("ISpeed", "value", "float32", "valid"),
        sender_receiver("ITorque", "value", "float32", "valid"),
        sender_receiver("IStatus", "value", "float32"),
        create("interfaces", "IDiag", {"name": "IDiag", "kind": "client_server", "operations": [{"name": "ReadDtc"}]}),
        _requirement("REQ_001"),
        _requirement("REQ_PORT"),
        _requirement("REQ_RUN", 2),
        _requirement("REQ_NEW"),
        create("hardware", PARTITION_CORE["name"], dict(PARTITION_CORE)),
        create(
            "hardware",
            "RAM",
            {
                "name": "RAM",
                "kind": "memory",
                "type": "RAM",
                "size": 4096,
                "accessible": [PARTITION_CORE["name"]],
                "threshold": 0.8,
                "enforcement": "advisory",
            },
        ),
        create("swc", "Guard", complete_component(GUARD)),
        create("swc", "Foo", application_component("Foo", ports=_PORTS)),
        root_member("Guard"),
        root_member("Foo"),
    ]
    commit_on_scaffold(tmp_path / "model", *operations)
    return tmp_path


def _file(project: Path, name: str) -> Path:
    return stored_path(project, "swc", name, group="body")


def _document(project: Path, name: str) -> Any:
    return stored_document(project, "swc", name, group="body")


def _runnable(project: Path, component: str, name: str) -> dict[str, Any]:
    return without_uuids(next(entry for entry in _document(project, component)["runnables"] if entry["name"] == name))


def _runnables(name: str) -> list[dict[str, Any]]:
    return [{"field": "runnables"}, {"member": name}]


def _new_runnable(component: str, value: dict[str, Any]) -> dict[str, Any]:
    return create("swc", component, value, _runnables(value["name"]))


def _event(component: str, runnable: str, event: dict[str, Any]) -> dict[str, Any]:
    return create("swc", component, event, [*_runnables(runnable), {"field": "events"}, {"member": event}])


_TIMING = {"type": "timing", "period": 0.01}
_INIT = {"type": "init"}


# ---------------------------------------------------------------------------
# Runnables and their events
# ---------------------------------------------------------------------------


def test_a_runnable_is_created_with_no_event_and_the_default_interval(project: Path) -> None:
    commit(project, _new_runnable("Foo", {"name": "Run1"}))

    (component,) = (swc for swc in read_swc_model(str(project / "model")) if swc.name == "Foo")
    assert [(runnable.name, runnable.min_start_interval, runnable.events) for runnable in component.runnables] == [
        ("Run1", 0.0, [])
    ]


def test_a_stated_min_start_interval_is_kept(project: Path) -> None:
    commit(project, _new_runnable("Foo", {"name": "Run1", "min_start_interval": 0.005}))

    assert _runnable(project, "Foo", "Run1")["min_start_interval"] == 0.005


def test_runnables_are_kept_in_creation_order(project: Path) -> None:
    commit(project, _new_runnable("Foo", {"name": "Run1"}), _new_runnable("Foo", {"name": "Run2"}))

    assert [entry["name"] for entry in _document(project, "Foo")["runnables"]] == ["Run1", "Run2"]


def test_a_runnable_name_the_component_holds_is_refused(project: Path) -> None:
    commit(project, _new_runnable("Foo", {"name": "Run1"}))

    assert refused(project, _new_runnable("Foo", {"name": "Run1"}))["error"] == "identity-conflict"


@pytest.mark.parametrize(
    "operation",
    [
        pytest.param(_new_runnable("NonExistent", {"name": "Run1"}), id="runnable-of-an-absent-component"),
        pytest.param(_event("Guard", "NonExistentRunnable", _TIMING), id="timing-event-of-an-absent-runnable"),
        pytest.param(_event("NonExistent", "Run1", _TIMING), id="timing-event-of-an-absent-component"),
        pytest.param(_event("Guard", "NonExistentRunnable", _INIT), id="init-event-of-an-absent-runnable"),
        pytest.param(_event("NonExistent", "Run1", _INIT), id="init-event-of-an-absent-component"),
    ],
)
def test_an_edit_inside_an_absent_component_or_runnable_is_a_broken_reference(
    project: Path, operation: dict[str, Any]
) -> None:
    response = refused(project, operation)

    assert response["error"] == "broken-reference"
    assert response["addresses"] == [operation["address"]]


@pytest.mark.parametrize(
    "events",
    [pytest.param([_TIMING], id="timing"), pytest.param([_INIT], id="init"), pytest.param([_TIMING, _INIT], id="both")],
)
def test_an_event_is_added_to_its_runnable(project: Path, events: list[dict[str, Any]]) -> None:
    commit(project, _new_runnable("Foo", {"name": "Run1"}))

    commit(project, *(_event("Foo", "Run1", event) for event in events))

    assert _runnable(project, "Foo", "Run1")["events"] == events


@pytest.mark.parametrize("period", [0.0, -0.01], ids=["zero", "negative"])
def test_a_period_that_is_not_positive_is_refused(project: Path, period: float) -> None:
    assert refused(project, _event("Guard", "Idle", {"type": "timing", "period": period}))["error"] == (
        "schema-violation"
    )


# ---------------------------------------------------------------------------
# The access lists of a new runnable
# ---------------------------------------------------------------------------

_LISTS = {key: CONTROL_RUN[key] for key in ("reads", "writes", "calls")}


class TestARunnableCarriesItsAccessLists:
    def test_the_lists_are_written_in_declaration_order_after_the_events(self, project: Path) -> None:
        commit(project, _new_runnable("Foo", {"name": "ControlRun", **_LISTS}), _event("Foo", "ControlRun", _TIMING))

        written = _runnable(project, "Foo", "ControlRun")
        assert list(written) == ["name", "events", "reads", "writes", "calls"]
        assert written == CONTROL_RUN

    def test_a_runnable_without_lists_writes_no_list_key(self, project: Path) -> None:
        commit(project, _new_runnable("Foo", {"name": "ControlRun"}))

        assert _runnable(project, "Foo", "ControlRun") == {"name": "ControlRun", "events": []}

    def test_one_list_alone_is_written_alone(self, project: Path) -> None:
        writes = [{"port": "pTorque", "element": "value"}]

        commit(project, _new_runnable("Foo", {"name": "Writer", "writes": writes}))

        assert _runnable(project, "Foo", "Writer") == {"name": "Writer", "events": [], "writes": writes}

    def test_the_reader_reads_back_what_was_written(self, project: Path) -> None:
        reads = [{"port": "rSpeed", "element": "valid", "by": "value"}]
        commit(project, _new_runnable("Foo", {"name": "ControlRun", "reads": reads, "calls": _LISTS["calls"]}))

        (component,) = (swc for swc in read_swc_model(str(project / "model")) if swc.name == "Foo")
        (runnable,) = component.runnables
        assert [(read.port, read.element, read.by) for read in runnable.reads] == [("rSpeed", "valid", "value")]
        assert runnable.writes == []
        assert [(call.port, call.operation) for call in runnable.calls] == [("rDiag", "ReadDtc")]

    def test_a_duplicate_entry_is_refused(self, project: Path) -> None:
        reads = [{"port": "rSpeed", "element": "value"}, {"port": "rSpeed", "element": "value", "by": "value"}]

        response = refused(project, _new_runnable("Foo", {"name": "ControlRun", "reads": reads}))

        assert response["error"] == "schema-violation"
        assert "rSpeed.value" in response["message"]

    def test_a_write_states_its_form_only_when_implicit(self, project: Path) -> None:
        plain = [{"port": "pTorque", "element": "value"}]
        implicit = [{"port": "pTorque", "element": "valid", "by": "implicit"}]

        commit(
            project,
            _new_runnable("Foo", {"name": "PlainRun", "writes": plain}),
            _new_runnable("Foo", {"name": "ImplicitRun", "writes": implicit}),
        )

        assert _runnable(project, "Foo", "PlainRun")["writes"] == plain
        assert _runnable(project, "Foo", "ImplicitRun")["writes"] == implicit
        by_value = [{"port": "pTorque", "element": "value", "by": "value"}]
        assert refused(project, _new_runnable("Foo", {"name": "ValueRun", "writes": by_value}))["error"] == (
            "schema-violation"
        )


# ---------------------------------------------------------------------------
# An edit of a component keeps every field it does not name
# ---------------------------------------------------------------------------

_COMPONENT_EDITS = {
    "add-port": create(
        "swc",
        "Guard",
        {"name": "pStatus", "direction": "provide", "interface": "IStatus"},
        [{"field": "ports"}, {"member": "pStatus"}],
    ),
    "add-runnable": _new_runnable("Guard", {"name": "Later"}),
    "add-timing-event-on-another-runnable": _event("Guard", "Idle", {"type": "timing", "period": 0.1}),
    "add-init-event-on-another-runnable": _event("Guard", "Idle", _INIT),
    "add-init-event-on-the-accessing-runnable": _event("Guard", "ControlRun", _INIT),
    "set-memory-budget": create("swc", "Guard", 2048, [{"field": "memory"}, {"key": "RAM"}]),
    "add-trace-link": create("swc", "Guard", "REQ_NEW@1", [{"field": "satisfies"}, {"member": "REQ_NEW@1"}]),
}


def _untouched(document: dict[str, Any]) -> dict[str, Any]:
    """Return what no edit of :data:`_COMPONENT_EDITS` names: the level, the measured port, the lists, the links."""
    ports = {port["name"]: port for port in document["ports"]}
    runnables = {runnable["name"]: runnable for runnable in document["runnables"]}
    return {
        "asil": document.get("asil"),
        "rSpeed": ports["rSpeed"],
        "lists": {key: runnables["ControlRun"].get(key) for key in ("reads", "writes", "calls")},
        "runnable-link": runnables["Idle"].get("satisfies"),
        "component-links": [link for link in document.get("satisfies", []) if link != "REQ_NEW@1"],
    }


@pytest.mark.parametrize("edit", sorted(_COMPONENT_EDITS))
def test_a_component_edit_keeps_every_field_it_does_not_name(project: Path, edit: str) -> None:
    before = _untouched(_document(project, "Guard"))

    commit(project, _COMPONENT_EDITS[edit])

    after = _document(project, "Guard")
    assert _untouched(after) == before
    assert after["asil"] == "D"
    assert after["ports"][0]["measures"] == {"value": "End-to-end protection profile 4."}


def test_a_trace_link_is_added_beside_the_links_the_component_holds(project: Path) -> None:
    commit(project, _COMPONENT_EDITS["add-trace-link"])

    assert _document(project, "Guard")["satisfies"] == ["REQ_001@1", "REQ_NEW@1"]


def test_a_trace_link_leaves_the_requirement_byte_identical(project: Path) -> None:
    requirement_file = stored_path(project, "requirements", "REQ_NEW")
    before = requirement_file.read_bytes()

    commit(project, _COMPONENT_EDITS["add-trace-link"])

    assert requirement_file.read_bytes() == before
    assert load_yaml_document(before.decode("utf-8"))["asil"] == "D"


def test_an_init_event_on_the_accessing_runnable_lands_before_its_lists(project: Path) -> None:
    commit(project, _COMPONENT_EDITS["add-init-event-on-the-accessing-runnable"])

    written = _runnable(project, "Guard", "ControlRun")
    assert list(written) == ["name", "events", "reads", "writes", "calls"]
    assert written["events"] == [*CONTROL_RUN["events"], _INIT]


def test_setting_then_removing_a_budget_gives_back_the_component_file_byte_for_byte(project: Path) -> None:
    before = _file(project, "Guard").read_bytes()

    commit(project, _COMPONENT_EDITS["set-memory-budget"])
    commit(project, remove("swc", "Guard", [{"field": "memory"}, {"key": "RAM"}]))

    assert _file(project, "Guard").read_bytes() == before


def test_a_new_port_carries_no_measures_key(project: Path) -> None:
    commit(project, _COMPONENT_EDITS["add-port"])

    assert "measures" not in _document(project, "Guard")["ports"][-1]


def test_mapping_a_runnable_to_a_task_leaves_the_component_file_untouched(project: Path) -> None:
    before = _file(project, "Guard").read_bytes()
    task = {"name": "Task_10ms", "period": 0.01, "priority": 5, "partition": "PARTITION0", "runnables": []}
    commit(project, create("hardware", "PARTITION0", {"name": "PARTITION0", "kind": "partition", "core": "CORE0"}))
    commit(project, create("tasks", "Task_10ms", task))
    mapping = {"swc": "Guard", "runnable": "ControlRun"}

    commit(project, create("tasks", "Task_10ms", mapping, [{"field": "runnables"}, {"member": mapping}]))

    assert _file(project, "Guard").read_bytes() == before
    tasks = stored_document(project, "tasks", "Task_10ms")
    assert without_uuids(tasks["runnables"]) == [mapping]
    assert tasks["runnables"][0]["uuid"]


@pytest.mark.parametrize("layer", ["swc", "requirements"])
def test_a_created_element_declaring_no_level_writes_no_safety_key(project: Path, layer: str) -> None:
    if layer == "swc":
        commit(
            project,
            create("swc", "Plain", complete_component({"name": "Plain", "group": "body"})),
            root_member("Plain"),
        )
        document = _document(project, "Plain")
        assert document["ports"] == []
    else:
        operation = copy.deepcopy(_requirement("REQ_002"))
        del operation["value"]["asil"]
        commit(project, operation)
        document = stored_document(project, "requirements", "REQ_002")

    assert "asil" not in document


# ---------------------------------------------------------------------------
# An interface's data element
# ---------------------------------------------------------------------------


def test_a_data_element_keeps_its_declared_level_and_one_declaring_none_writes_none(project: Path) -> None:
    value = {
        "name": "ISig",
        "kind": "sender_receiver",
        "data_elements": [
            {"name": "rated", "implementation_type": "float32", "asil": "D"},
            {"name": "bare", "implementation_type": "float32"},
        ],
    }

    commit(project, create("interfaces", "ISig", value))

    elements = stored_document(project, "interfaces", "ISig")
    assert elements["data_elements"][0]["asil"] == "D"
    assert "asil" not in elements["data_elements"][1]
