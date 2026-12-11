"""Hardware elements, and the task and component fields that name them, edited through the editing engine.

A refusal is asserted as the engine answers it: the protocol code, the model left byte-identical and one rejection
record appended to the audit log. The model-wide rules (a name another element must declare, the kind it must have)
are the engine's pass D, so a single change set is judged against the whole model it lands in.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from engine_model import (
    PARTITION_CORE,
    application_component,
    commit,
    commit_on_scaffold,
    create,
    float32_types,
    partition_operations,
    remove,
    requirement,
    root_member,
    sender_receiver,
    stored_document,
    stored_path,
    timed_runnable,
    update,
)
from engine_refusal import fields_named, refused
from model_files import write_yaml_file
from swcraft_tools.reader import read_hardware
from swcraft_tools.resource_analysis import analyze_resource_budgets
from swcraft_tools.validator import check_hardware_topology

#: A strict core no partition sits on, for the tests that place nothing on it.
CORE0: dict[str, Any] = {"name": PARTITION_CORE["name"], "kind": "core", "threshold": 0.7}

#: The smallest valid element of each hardware kind, named by the test.
_MINIMAL: dict[str, dict[str, Any]] = {
    "processor": {"kind": "processor"},
    "core": {"kind": "core", "threshold": 0.7},
    "memory": {"kind": "memory", "type": "RAM", "size": 1024, "accessible": [PARTITION_CORE["name"]], "threshold": 0.8},
    "partition": {"kind": "partition", "core": PARTITION_CORE["name"]},
}


def _minimal(kind: str, name: str, **fields: Any) -> dict[str, Any]:
    return {"name": name, **_MINIMAL[kind], **fields}


def _memory(name: str, **fields: Any) -> dict[str, Any]:
    """Return an advisory memory on ``CORE0``: an SWC may leave it unbudgeted."""
    return _minimal("memory", name, **{"size": 262144, "enforcement": "advisory", **fields})


def _project(tmp_path: Path, *operations: dict[str, Any]) -> Path:
    """Commit the scaffold and *operations* into ``tmp_path/model``; return the project root."""
    commit_on_scaffold(tmp_path / "model", *operations)
    return tmp_path


def _hardware(project: Path) -> dict[str, Any]:
    return {element.name: element for element in read_hardware(str(project / "model"))}


# ---------------------------------------------------------------------------
# Creating a hardware element
# ---------------------------------------------------------------------------


def _foreign(kind: str, field: str, value: Any, suffix: str = "") -> Any:
    return pytest.param(kind, field, value, id=f"{kind}-{field}{suffix}")


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        *[
            _foreign("processor", field, value)
            for field, value in [
                ("threshold", 0.7),
                ("hw_id", 0),
                ("type", "RAM"),
                ("size", 1024),
                ("accessible", ["CORE0"]),
                ("enforcement", "advisory"),
            ]
        ],
        *[
            _foreign("partition", field, value)
            for field, value in [
                ("threshold", 0.7),
                ("enforcement", "strict"),
                ("hw_id", 0),
                ("size", 1024),
                ("accessible", ["CORE0"]),
            ]
        ],
        *[
            _foreign(kind, field, value)
            for kind in ("processor", "core", "memory")
            for field, value in [("core", "CORE0"), ("asil", "B"), ("trust", "trusted"), ("coexistence", "text")]
        ],
        _foreign("core", "type", "RAM"),
        _foreign("core", "size", 1024),
        _foreign("core", "size", 1024.0, "-integral-float"),
        _foreign("core", "accessible", ["CORE0"]),
        _foreign("memory", "hw_id", 1),
    ],
)
def test_a_field_its_kind_does_not_declare_is_refused_by_name(
    tmp_path: Path, kind: str, field: str, value: Any
) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", CORE0))

    response = refused(project, create("hardware", "X", _minimal(kind, "X", **{field: value})))

    assert response["error"] == "unknown-field"
    assert fields_named(response) == [field]


@pytest.mark.parametrize(
    ("kind", "change", "named"),
    [
        pytest.param("partition", {"core": None}, "core", id="partition-without-core"),
        pytest.param("partition", {"asil": "E"}, "asil", id="partition-illegal-level"),
        pytest.param("partition", {"trust": "untrusted"}, "trust", id="partition-illegal-trust"),
        pytest.param("core", {"threshold": None}, "threshold", id="core-without-threshold"),
        pytest.param("core", {"threshold": 1.5}, "threshold", id="core-threshold-out-of-range"),
        pytest.param("memory", {"type": "MRAM"}, "type", id="memory-undeclared-type"),
        pytest.param("memory", {"type": None}, "type", id="memory-without-type"),
        pytest.param("memory", {"size": None}, "size", id="memory-without-size"),
        pytest.param("memory", {"accessible": None}, "accessible", id="memory-without-accessible"),
        pytest.param("memory", {"threshold": None}, "threshold", id="memory-without-threshold"),
        pytest.param("memory", {"size": 0}, "size", id="memory-zero-size"),
        pytest.param("memory", {"accessible": []}, "accessible", id="memory-no-accessible-core"),
        pytest.param("memory", {"accessible": ["CORE0", "CORE0"]}, "accessible", id="memory-repeated-core"),
        pytest.param("memory", {"enforcement": "mandatory"}, "enforcement", id="memory-illegal-enforcement"),
        pytest.param("memory", {"kind": "storage"}, "kind", id="undeclared-kind"),
    ],
)
def test_an_inadmissible_value_is_a_schema_violation_naming_its_field(
    tmp_path: Path, kind: str, change: dict[str, Any], named: str
) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", CORE0))
    value = {key: item for key, item in {**_minimal(kind, "X"), **change}.items() if item is not None}

    response = refused(project, create("hardware", "X", value))

    assert response["error"] == "schema-violation"
    assert named in response["message"]


@pytest.mark.parametrize("name", ["", "   ", "../escape", "sub/Core", "sub\\Core", ".."])
def test_a_name_that_is_no_file_name_is_refused(tmp_path: Path, name: str) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", CORE0))

    assert refused(project, create("hardware", name, _minimal("memory", name)))["error"] == "schema-violation"


def test_a_duplicate_name_is_refused_and_the_held_element_kept(tmp_path: Path) -> None:
    project = _project(
        tmp_path, create("hardware", "CORE0", CORE0), create("hardware", "RAM0", _minimal("memory", "RAM0"))
    )

    response = refused(project, create("hardware", "RAM0", _minimal("memory", "RAM0", size=2048)))

    assert response["error"] == "identity-conflict"
    assert _hardware(project)["RAM0"].size == 1024


@pytest.mark.parametrize(("held", "second"), [("CPU", "core"), ("CORE0", "memory"), ("RAM0", "processor")])
def test_one_namespace_spans_the_kinds(tmp_path: Path, held: str, second: str) -> None:
    """A name is refused whichever kind holds it: placement references and memory budgets resolve by name alone."""
    project = _project(
        tmp_path, create("hardware", "CORE0", CORE0), create("hardware", "RAM0", _minimal("memory", "RAM0"))
    )

    assert refused(project, create("hardware", held, _minimal(second, held)))["error"] == "identity-conflict"


def test_a_file_whose_name_holds_another_element_is_kept_and_the_new_one_takes_a_suffix(tmp_path: Path) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", CORE0))
    occupant = stored_path(project, "hardware", "RAM0")
    write_yaml_file(occupant, _minimal("core", "Other"))
    held = occupant.read_bytes()

    commit(project, create("hardware", "RAM0", _minimal("memory", "RAM0")))

    assert occupant.read_bytes() == held
    assert stored_document(project, "hardware", "RAM0~1")["name"] == "RAM0"


def test_a_partition_is_written_with_its_fields_in_declaration_order(tmp_path: Path) -> None:
    value = {
        "name": "P_Brake",
        "kind": "partition",
        "description": "The brake functions.",
        "coexistence": "Separate memory regions.",
        "trust": "trusted",
        "asil": "B",
        "core": "CORE0",
    }
    project = _project(tmp_path, create("hardware", "CORE0", {**CORE0, "asil_capability": "D"}))

    commit(project, create("hardware", "P_Brake", value))

    assert stored_path(project, "hardware", "P_Brake").read_text(encoding="utf-8") == (
        "name: P_Brake\nkind: partition\ncore: CORE0\nasil: B\ntrust: trusted\ncoexistence: Separate memory regions.\n"
        "description: The brake functions.\n"
    )


@pytest.mark.parametrize(
    ("value", "written"),
    [
        pytest.param({}, {"name": "P0", "kind": "partition", "core": "CORE0"}, id="unrated-unargued"),
        pytest.param(
            {"trust": "non_trusted"}, {"name": "P0", "kind": "partition", "core": "CORE0"}, id="default-trust"
        ),
        pytest.param(
            {"trust": "trusted"}, {"name": "P0", "kind": "partition", "core": "CORE0", "trust": "trusted"}, id="trust"
        ),
    ],
)
def test_a_partition_omits_what_it_does_not_declare(tmp_path: Path, value: dict[str, Any], written: dict) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", CORE0))

    commit(project, create("hardware", "P0", _minimal("partition", "P0", **value)))

    assert stored_document(project, "hardware", "P0") == written


def test_a_processor_carries_no_budget_field(tmp_path: Path) -> None:
    project = _project(tmp_path)

    assert stored_document(project, "hardware", "CPU") == {"name": "CPU", "kind": "processor"}


def test_a_core_reads_back_with_its_defaults_and_hw_id_only_when_given(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        create("hardware", "CORE0", {**CORE0, "hw_id": 4, "enforcement": "advisory"}),
        create("hardware", "CORE1", _minimal("core", "CORE1")),
    )

    cores = _hardware(project)
    assert (cores["CORE0"].hw_id, cores["CORE0"].enforcement) == (4, "advisory")
    assert (cores["CORE1"].hw_id, cores["CORE1"].enforcement, cores["CORE1"].threshold) == (None, "strict", 0.7)
    assert stored_document(project, "hardware", "CORE0")["hw_id"] == 4
    assert "hw_id" not in stored_document(project, "hardware", "CORE1")


@pytest.mark.parametrize("memory_type", ["RAM", "ROM", "EEPROM", "Flash"])
def test_every_declared_memory_type_is_accepted_and_read_back(tmp_path: Path, memory_type: str) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", CORE0))

    commit(project, create("hardware", "M", _minimal("memory", "M", type=memory_type, size=262144)))

    memory = _hardware(project)["M"]
    assert (memory.type, memory.size, memory.accessible, memory.threshold, memory.enforcement) == (
        memory_type,
        262144,
        ["CORE0"],
        0.8,
        "strict",
    )


def test_a_memory_accessible_from_an_undeclared_core_is_refused_by_the_model_wide_check(tmp_path: Path) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", CORE0))

    response = refused(project, create("hardware", "M", _minimal("memory", "M", accessible=["CORE_NOT_DECLARED"])))

    assert response["error"] == "broken-reference"
    assert fields_named(response) == ["accessible"]


# ---------------------------------------------------------------------------
# Correcting a hardware element
# ---------------------------------------------------------------------------


def _populated() -> list[dict[str, Any]]:
    """Return one element of each hardware kind with no field left at an omittable default, ``CORE0`` first."""
    return [
        {
            "name": "CORE0",
            "kind": "core",
            "threshold": 0.7,
            "enforcement": "advisory",
            "asil_capability": "D",
            "hw_id": 0,
            "description": "Table 4.2",
            "satisfies": ["REQ_HW@1"],
        },
        {
            "name": "RAM0",
            "kind": "memory",
            "type": "Flash",
            "size": 4096,
            "accessible": ["CORE0"],
            "threshold": 0.8,
            "enforcement": "advisory",
            "asil_capability": "QM",
            "description": "Table 4.2",
            "satisfies": ["REQ_HW@1", "REQ_MEM@1"],
        },
        {
            "name": "P_Brake",
            "kind": "partition",
            "core": "CORE0",
            "asil": "B",
            "trust": "trusted_with_protection",
            "coexistence": "Separate memory regions under memory protection.",
            "description": "The brake functions' OS-Application.",
            "satisfies": ["REQ_PART@1"],
        },
    ]


def _populated_project(tmp_path: Path) -> Path:
    elements = [create("hardware", element["name"], element) for element in _populated()]
    requirements = [
        requirement(req_id, req_id, "A hardware requirement.") for req_id in ("REQ_HW", "REQ_MEM", "REQ_PART")
    ]
    project = _project(tmp_path, *requirements, *elements)
    commit(project, update("hardware", "CPU", [{"field": "description"}], "TC397"))
    commit(project, create("hardware", "CPU", "REQ_HW@1", [{"field": "satisfies"}, {"member": "REQ_HW@1"}]))
    return project


@pytest.mark.parametrize(
    ("name", "field", "value"),
    [
        ("CPU", "description", "TC399"),
        ("CORE0", "threshold", 0.6),
        ("CORE0", "enforcement", "strict"),
        ("CORE0", "description", "Table 4.3"),
        ("RAM0", "size", 8192),
        ("RAM0", "threshold", 0.5),
        ("RAM0", "enforcement", "strict"),
        ("RAM0", "description", "Table 4.3"),
        ("P_Brake", "description", "Now described."),
    ],
)
def test_a_correction_changes_its_field_and_keeps_every_other(
    tmp_path: Path, name: str, field: str, value: Any
) -> None:
    project = _populated_project(tmp_path)
    before = stored_document(project, "hardware", name)

    commit(project, update("hardware", name, [{"field": field}], value))

    assert stored_document(project, "hardware", name) == {**before, field: value}


@pytest.mark.parametrize(
    ("kind", "correction"),
    [
        ("core", {"threshold": 0.9}),
        ("core", {"enforcement": "advisory"}),
        ("core", {"description": "Table 4.3"}),
        ("memory", {"size": 8192}),
        ("memory", {"threshold": 0.5}),
        ("memory", {"enforcement": "advisory"}),
        ("memory", {"description": "Table 4.3"}),
    ],
)
@pytest.mark.parametrize("capability", ["QM", "B", "D"])
def test_a_declared_asil_capability_survives_every_correction(
    tmp_path: Path, kind: str, correction: dict[str, Any], capability: str
) -> None:
    """A budget correction never makes a rated element unrated: an unrated element is compared against nothing."""
    project = _project(tmp_path, create("hardware", "CORE0", CORE0))
    commit(project, create("hardware", "ELEM", _minimal(kind, "ELEM", asil_capability=capability)))

    commit(project, *[update("hardware", "ELEM", [{"field": field}], value) for field, value in correction.items()])

    element = _hardware(project)["ELEM"]
    assert element.asil_capability == capability
    for field, value in correction.items():
        assert getattr(element, field) == value


@pytest.mark.parametrize("kind", ["core", "memory"])
def test_an_unrated_element_gains_no_capability_on_a_correction(tmp_path: Path, kind: str) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", CORE0), create("hardware", "ELEM", _minimal(kind, "ELEM")))
    before = stored_document(project, "hardware", "ELEM")

    commit(project, update("hardware", "ELEM", [{"field": "description"}], "Table 4.3"))

    assert stored_document(project, "hardware", "ELEM") == {**before, "description": "Table 4.3"}


def test_an_empty_description_clears_it(tmp_path: Path) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", {**CORE0, "description": "Table 4.2"}))

    commit(project, update("hardware", "CORE0", [{"field": "description"}], ""))

    assert "description" not in stored_document(project, "hardware", "CORE0")


def test_a_partition_file_declaring_no_trust_keeps_its_bytes_through_a_correction(tmp_path: Path) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", {**CORE0, "asil_capability": "D"}))
    path = stored_path(project, "hardware", "P_Body")
    text = "name: P_Body\nkind: partition\ncore: CORE0\nasil: B\ncoexistence: MPU regions.\n"
    path.write_text(text, encoding="utf-8", newline="\n")

    commit(project, update("hardware", "P_Body", [{"field": "description"}], "Body."))

    assert path.read_text(encoding="utf-8") == f"{text}description: Body.\n"


@pytest.mark.parametrize(
    ("name", "field", "value"),
    [
        ("P0", "threshold", 0.5),
        ("CPU", "threshold", 0.7),
        ("CPU", "enforcement", "advisory"),
        ("CORE0", "size", 1024),
        ("CORE0", "size", 1024.0),
    ],
)
def test_a_correction_of_a_field_the_kind_does_not_declare_is_refused(
    tmp_path: Path, name: str, field: str, value: Any
) -> None:
    project = _project(
        tmp_path, create("hardware", "CORE0", CORE0), create("hardware", "P0", _minimal("partition", "P0"))
    )

    response = refused(project, update("hardware", name, [{"field": field}], value))

    assert response["error"] == "unknown-field"
    assert fields_named(response) == [field]


@pytest.mark.parametrize(
    ("field", "value"), [("threshold", 0.0), ("threshold", 1.5), ("threshold", -0.1), ("enforcement", "lenient")]
)
def test_an_inadmissible_correction_is_a_schema_violation(tmp_path: Path, field: str, value: Any) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", CORE0))

    assert refused(project, update("hardware", "CORE0", [{"field": field}], value))["error"] == "schema-violation"


@pytest.mark.parametrize("operation", ["create", "update"])
def test_a_memory_size_that_is_a_bool_is_refused(tmp_path: Path, operation: str) -> None:
    project = _project(
        tmp_path, create("hardware", "CORE0", CORE0), create("hardware", "RAM", _minimal("memory", "RAM"))
    )
    if operation == "update":
        request = update("hardware", "RAM", [{"field": "size"}], True)
    else:
        request = create("hardware", "ROM", _minimal("memory", "ROM", type="ROM", size=True))

    response = refused(project, request)

    assert response["error"] == "schema-violation"
    assert "size" in response["message"]


def test_a_correction_of_an_absent_element_is_a_broken_reference(tmp_path: Path) -> None:
    project = _project(tmp_path)

    assert refused(project, update("hardware", "Nope", [{"field": "threshold"}], 0.7))["error"] == "broken-reference"


# ---------------------------------------------------------------------------
# A task's budget, priority and partition
# ---------------------------------------------------------------------------

_TASK: dict[str, Any] = {
    "name": "Task_10ms",
    "period": 0.01,
    "priority": 5,
    "partition": "PARTITION0",
    "description": "Engine loop",
    "runnables": [{"swc": "MySwc", "runnable": "Run"}],
}


def _component(**fields: Any) -> dict[str, Any]:
    return application_component("MySwc", runnables=[timed_runnable("Run")], **fields)


def _task_project(tmp_path: Path, **task: Any) -> Path:
    """Two partitions on the advisory core, one SWC with a runnable, and ``Task_10ms`` running it in ``PARTITION0``."""
    return _project(
        tmp_path,
        *partition_operations("PARTITION0"),
        create("hardware", "PARTITION1", _minimal("partition", "PARTITION1")),
        create("swc", "MySwc", _component()),
        root_member("MySwc"),
        create("tasks", "Task_10ms", {**_TASK, **task}),
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [("wcet", "1500us"), ("priority", 30), ("priority", 0), ("partition", "PARTITION1"), ("partition", "PARTITION0")],
)
def test_a_task_field_is_set_and_every_other_kept(tmp_path: Path, field: str, value: Any) -> None:
    project = _task_project(tmp_path, wcet="900us")
    before = stored_document(project, "tasks", "Task_10ms")
    assert before["wcet"] == "900us"

    commit(project, update("tasks", "Task_10ms", [{"field": field}], value))

    assert stored_document(project, "tasks", "Task_10ms") == {**before, field: value}


def test_a_task_budget_is_overwritten(tmp_path: Path) -> None:
    project = _task_project(tmp_path, wcet="400us")

    commit(project, update("tasks", "Task_10ms", [{"field": "wcet"}], "900us"))

    assert stored_document(project, "tasks", "Task_10ms")["wcet"] == "900us"


def test_a_created_task_carries_its_budget_only_when_given(tmp_path: Path) -> None:
    project = _task_project(tmp_path)
    task = {"period": 0.001, "priority": 30, "partition": "PARTITION0"}

    commit(project, create("tasks", "Task_1ms", {"name": "Task_1ms", "wcet": "400us", **task}))
    commit(project, create("tasks", "Task_2ms", {"name": "Task_2ms", **task}))

    assert stored_document(project, "tasks", "Task_1ms")["wcet"] == "400us"
    assert "wcet" not in stored_document(project, "tasks", "Task_2ms")


@pytest.mark.parametrize(
    "bad",
    ["0us", "0ns", 400.5, 400, "-1us", 400.0, "400", True],
    ids=["zero-us", "zero-ns", "fraction", "number", "negative", "integral-float", "unitless-text", "bool"],
)
@pytest.mark.parametrize("operation", ["create", "update"])
def test_a_value_that_is_no_budget_is_refused_alike_on_create_and_update(
    tmp_path: Path, operation: str, bad: Any
) -> None:
    project = _task_project(tmp_path)
    if operation == "update":
        request = update("tasks", "Task_10ms", [{"field": "wcet"}], bad)
    else:
        request = create(
            "tasks",
            "Task_5ms",
            {"name": "Task_5ms", "period": 0.005, "priority": 5, "partition": "PARTITION0", "wcet": bad},
        )

    response = refused(project, request)

    assert response["error"] == "schema-violation"
    assert "wcet" in response["message"]


@pytest.mark.parametrize("bad", [-1, True])
@pytest.mark.parametrize("operation", ["create", "update"])
def test_a_priority_that_is_no_whole_number_of_at_least_zero_is_refused(
    tmp_path: Path, operation: str, bad: Any
) -> None:
    project = _task_project(tmp_path)
    if operation == "update":
        request = update("tasks", "Task_10ms", [{"field": "priority"}], bad)
    else:
        request = create(
            "tasks", "Task_5ms", {"name": "Task_5ms", "period": 0.005, "priority": bad, "partition": "PARTITION0"}
        )

    response = refused(project, request)

    assert response["error"] == "schema-violation"
    assert "priority" in response["message"]


@pytest.mark.parametrize(("field", "value"), [("wcet", "400us"), ("priority", 1), ("partition", "PARTITION0")])
def test_a_field_of_an_absent_task_is_a_broken_reference(tmp_path: Path, field: str, value: Any) -> None:
    project = _task_project(tmp_path)

    response = refused(project, update("tasks", "Nope", [{"field": field}], value))

    assert response["error"] == "broken-reference"
    assert response["addresses"][0]["element"] == "Nope"


def test_an_undeclared_partition_is_refused_naming_the_declared_ones(tmp_path: Path) -> None:
    """``PARTITION0`` sits on an advisory core: enforcement is no declaration level."""
    project = _task_project(tmp_path)

    response = refused(project, update("tasks", "Task_10ms", [{"field": "partition"}], "PARTITION7"))

    assert response["error"] == "broken-reference"
    assert "PARTITION0, PARTITION1" in response["message"]


def test_a_partition_declared_by_an_earlier_change_set_is_seen_by_the_next(tmp_path: Path) -> None:
    project = _task_project(tmp_path)
    refused(project, update("tasks", "Task_10ms", [{"field": "partition"}], "PARTITION7"))

    commit(project, create("hardware", "PARTITION7", _minimal("partition", "PARTITION7")))
    commit(project, update("tasks", "Task_10ms", [{"field": "partition"}], "PARTITION7"))

    assert stored_document(project, "tasks", "Task_10ms")["partition"] == "PARTITION7"


def test_a_model_declaring_no_partition_refuses_every_task(tmp_path: Path) -> None:
    project = _project(tmp_path, create("hardware", "CORE0", CORE0))
    task = {"name": "Task_10ms", "period": 0.01, "priority": 5, "partition": "PARTITION3"}

    response = refused(project, create("tasks", "Task_10ms", task))

    assert response["error"] == "broken-reference"
    assert "(declared partitions: none)" in response["message"]


@pytest.mark.parametrize("other", ["CPU", "CORE0", "RAM0"])
def test_an_element_of_another_kind_is_not_a_partition(tmp_path: Path, other: str) -> None:
    project = _task_project(tmp_path)
    commit(project, create("hardware", "RAM0", _memory("RAM0")))

    response = refused(project, update("tasks", "Task_10ms", [{"field": "partition"}], other))

    assert response["error"] == "consistency-violation"
    assert fields_named(response) == ["partition"]


def test_a_partition_that_is_no_name_is_a_schema_violation(tmp_path: Path) -> None:
    project = _task_project(tmp_path)

    assert refused(project, update("tasks", "Task_10ms", [{"field": "partition"}], 0))["error"] == "schema-violation"


# ---------------------------------------------------------------------------
# An SWC's memory budgets
# ---------------------------------------------------------------------------


def _pool_operations(*, enforcement: str = "advisory") -> list[dict[str, Any]]:
    return [
        *partition_operations("PARTITION0"),
        create("hardware", "RAM", _memory("RAM", enforcement=enforcement)),
        create("hardware", "ROM", _memory("ROM", type="ROM", size=1048576, threshold=0.9, enforcement=enforcement)),
    ]


def _pool_project(tmp_path: Path, **component: Any) -> Path:
    """Two advisory memories, ``RAM`` and ``ROM``, the interface ``ISpeed`` and ``MySwc`` built from *component*."""
    return _project(
        tmp_path,
        *_pool_operations(),
        *_interface(),
        create("swc", "MySwc", _component(**component)),
        root_member("MySwc"),
    )


def _interface() -> list[dict[str, Any]]:
    return [*float32_types(), sender_receiver("ISpeed", "speed", "float32")]


def _budgets(project: Path, name: str = "MySwc") -> Any:
    return stored_document(project, "swc", name, group="body").get("memory")


def _new_component(name: str, memory: dict[str, Any]) -> list[dict[str, Any]]:
    return [create("swc", name, application_component(name, memory=memory)), root_member(name)]


def _budget(pool: str, operation: str = "create", value: Any = 2048, swc: str = "MySwc") -> dict[str, Any]:
    path = [{"field": "memory"}, {"key": pool}]
    if operation == "remove":
        return remove("swc", swc, path)
    return create("swc", swc, value, path) if operation == "create" else update("swc", swc, path, value)


@pytest.mark.parametrize(
    ("memory", "written"),
    [({"RAM": 2048, "ROM": 8192}, {"RAM": 2048, "ROM": 8192}), ({}, None)],
    ids=["given", "empty"],
)
def test_a_created_component_carries_its_budgets_only_when_it_has_some(
    tmp_path: Path, memory: dict[str, int], written: Any
) -> None:
    project = _pool_project(tmp_path)

    commit(project, *_new_component("Other", memory))

    assert _budgets(project, "Other") == written
    assert _budgets(project) is None


def test_a_budget_is_set_per_pool_and_the_others_kept(tmp_path: Path) -> None:
    project = _pool_project(tmp_path)

    commit(project, _budget("RAM"))
    commit(project, _budget("ROM", value=8192))
    commit(project, _budget("RAM", "update", 4096))

    assert _budgets(project) == {"RAM": 4096, "ROM": 8192}


def test_zero_bytes_is_a_budget(tmp_path: Path) -> None:
    project = _pool_project(tmp_path)

    commit(project, _budget("RAM", value=0))

    assert _budgets(project) == {"RAM": 0}


@pytest.mark.parametrize(("pool", "code"), [("FLASH", "broken-reference"), ("CORE0", "consistency-violation")])
@pytest.mark.parametrize("operation", ["create-component", "set-budget"])
def test_a_budget_names_a_declared_memory(tmp_path: Path, operation: str, pool: str, code: str) -> None:
    project = _pool_project(tmp_path)
    request = _new_component("Other", {pool: 1024}) if operation == "create-component" else [_budget(pool)]

    assert refused(project, *request)["error"] == code


def test_a_budget_is_refused_in_a_model_declaring_no_memory(tmp_path: Path) -> None:
    project = _project(tmp_path, create("swc", "MySwc", _component()), root_member("MySwc"))

    assert refused(project, _budget("RAM"))["error"] == "broken-reference"


def test_a_pool_declared_by_an_earlier_change_set_is_seen_by_the_next(tmp_path: Path) -> None:
    project = _pool_project(tmp_path)
    refused(project, *_new_component("Other", {"FLASH": 1024}))

    commit(project, create("hardware", "FLASH", _memory("FLASH", type="Flash", size=1048576)))
    commit(project, *_new_component("Other", {"FLASH": 1024}))

    assert _budgets(project, "Other") == {"FLASH": 1024}


@pytest.mark.parametrize("bad", [-1, 1024.5, True])
@pytest.mark.parametrize("operation", ["create-component", "set-budget", "update-budget"])
def test_a_budget_that_is_no_whole_number_of_at_least_zero_is_refused(tmp_path: Path, operation: str, bad: Any) -> None:
    project = _pool_project(tmp_path, memory={"RAM": 2048})
    request = {
        "create-component": _new_component("Other", {"RAM": bad}),
        "set-budget": [_budget("ROM", value=bad)],
        "update-budget": [_budget("RAM", "update", bad)],
    }[operation]

    response = refused(project, *request)

    assert response["error"] == "schema-violation"
    assert "memory" in response["message"]


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_pool_name_is_refused_as_blank(tmp_path: Path, blank: str) -> None:
    project = _pool_project(tmp_path)

    response = refused(project, *_new_component("Other", {blank: 1024}))

    assert response["error"] == "schema-violation"
    assert "must not be empty" in response["message"]


def test_a_blank_pool_key_is_refused(tmp_path: Path) -> None:
    project = _pool_project(tmp_path)

    assert refused(project, _budget("   "))["error"] == "schema-violation"


@pytest.mark.parametrize("operation", ["create", "update", "remove"])
def test_a_budget_of_an_absent_component_is_a_broken_reference(tmp_path: Path, operation: str) -> None:
    project = _pool_project(tmp_path)

    assert refused(project, _budget("RAM", operation, swc="Nope"))["error"] == "broken-reference"


def test_removing_a_budget_keeps_the_others_and_the_last_removal_drops_the_map(tmp_path: Path) -> None:
    project = _pool_project(tmp_path, memory={"RAM": 2048, "ROM": 8192})

    commit(project, _budget("RAM", "remove"))
    assert _budgets(project) == {"ROM": 8192}

    commit(project, _budget("ROM", "remove"))
    assert _budgets(project) is None


@pytest.mark.parametrize("pool", ["Flash", "   "])
def test_removing_a_budget_the_component_does_not_hold_is_refused(tmp_path: Path, pool: str) -> None:
    """Not a silent no-op: a mistyped pool never reads as a success."""
    project = _pool_project(tmp_path, memory={"RAM": 2048, "ROM": 8192})

    assert refused(project, _budget(pool, "remove"))["error"] == "broken-reference"


def test_a_budget_of_a_since_deleted_memory_can_still_be_removed(tmp_path: Path) -> None:
    project = _pool_project(tmp_path, memory={"RAM": 2048, "ROM": 8192})
    stored_path(project, "hardware", "RAM").unlink()

    commit(project, _budget("RAM", "remove"))

    assert _budgets(project) == {"ROM": 8192}


@pytest.mark.parametrize("operation", ["set", "remove"])
def test_a_budget_change_keeps_the_ports_and_runnables(tmp_path: Path, operation: str) -> None:
    project = _pool_project(tmp_path, memory={"RAM": 2048}, ports=[_port()])
    before = stored_document(project, "swc", "MySwc", group="body")

    commit(project, _budget("ROM", value=8192) if operation == "set" else _budget("RAM", "remove"))

    after = stored_document(project, "swc", "MySwc", group="body")
    assert (after["ports"], after["runnables"]) == (before["ports"], before["runnables"])


def _port() -> dict[str, Any]:
    return {"name": "pOut", "direction": "provide", "interface": "ISpeed"}


def test_budgets_within_a_strict_memory_read_back_conformant(tmp_path: Path) -> None:
    project = _project(
        tmp_path, *_pool_operations(enforcement="strict"), *_new_component("MySwc", {"RAM": 2048, "ROM": 8192})
    )

    usages = {usage.name: usage for usage in analyze_resource_budgets(str(project / "model")).resources}

    assert (usages["RAM"].findings, usages["ROM"].findings) == ([], [])
    assert (usages["RAM"].consumption, usages["ROM"].consumption) == (2048, 8192)


# ---------------------------------------------------------------------------
# A budget survives the edits that rewrite its element
# ---------------------------------------------------------------------------

_RUN_PATH: list[dict[str, Any]] = [{"field": "runnables"}, {"member": "Run"}]


def _survival_project(tmp_path: Path, memory: dict[str, int], wcet: str | None) -> Path:
    task = {} if wcet is None else {"wcet": wcet}
    return _project(
        tmp_path,
        *_pool_operations(),
        *_interface(),
        create("swc", "MySwc", _component(memory=memory)),
        root_member("MySwc"),
        create("tasks", "Task_10ms", {**_TASK, "runnables": [], **task}),
    )


_SWC_EDITS = {
    "add-port": create("swc", "MySwc", _port(), [{"field": "ports"}, {"member": "pOut"}]),
    "add-runnable": create("swc", "MySwc", {"name": "Run2"}, [{"field": "runnables"}, {"member": "Run2"}]),
    "add-timing-event": create(
        "swc",
        "MySwc",
        {"type": "timing", "period": 0.02},
        [*_RUN_PATH, {"field": "events"}, {"member": {"type": "timing", "period": 0.02}}],
    ),
    "add-init-event": create(
        "swc", "MySwc", {"type": "init"}, [*_RUN_PATH, {"field": "events"}, {"member": {"type": "init"}}]
    ),
}


@pytest.mark.parametrize("edit", sorted(_SWC_EDITS))
@pytest.mark.parametrize("memory", [{"RAM": 2048, "ROM": 8192}, {}], ids=["budgeted", "unbudgeted"])
def test_a_component_edit_keeps_its_budgets_as_they_were(tmp_path: Path, edit: str, memory: dict[str, int]) -> None:
    project = _survival_project(tmp_path, memory, None)

    commit(project, _SWC_EDITS[edit])

    assert _budgets(project) == (memory or None)


@pytest.mark.parametrize("wcet", ["1500us", None])
def test_mapping_a_runnable_keeps_the_task_budget_as_it_was(tmp_path: Path, wcet: str | None) -> None:
    project = _survival_project(tmp_path, {}, wcet)
    mapping = {"swc": "MySwc", "runnable": "Run"}

    commit(project, create("tasks", "Task_10ms", mapping, [{"field": "runnables"}, {"member": mapping}]))

    assert stored_document(project, "tasks", "Task_10ms").get("wcet") == wcet


# ---------------------------------------------------------------------------
# check-model on a hardware layer broken on purpose
# ---------------------------------------------------------------------------


def _write(model: Path, directory: str, file_name: str, document: dict[str, Any]) -> None:
    write_yaml_file(model.joinpath(*directory.split("/"), file_name), document)


def test_check_model_names_each_declared_name_once_and_reports_the_duplicate(tmp_path: Path) -> None:
    """Two files claim each of ``CORE0``, ``PARTITION0`` and ``RAM0``; no processor is declared."""
    model = tmp_path / "model"
    for file_name in ("CORE0.yaml", "Duplicate.yaml"):
        _write(model, "hardware", file_name, {"name": "CORE0", "kind": "core", "threshold": 0.7})
    _write(model, "hardware", "CORE1.yaml", {"name": "CORE1", "kind": "core", "threshold": 0.7})
    _write(model, "hardware", "PARTITION0.yaml", {"name": "PARTITION0", "kind": "partition", "core": "CORE0"})
    _write(model, "hardware", "DuplicatePartition.yaml", {"name": "PARTITION0", "kind": "partition", "core": "CORE1"})
    _write(model, "hardware", "PARTITION1.yaml", {"name": "PARTITION1", "kind": "partition", "core": "CORE1"})
    memory = {"kind": "memory", "type": "RAM", "size": 1024, "accessible": ["CORE0"], "threshold": 0.8}
    for file_name in ("RAM0.yaml", "DuplicateMemory.yaml"):
        _write(model, "hardware", file_name, {"name": "RAM0", **memory})
    _write(
        model,
        "tasks",
        "Task_10ms.yaml",
        {"name": "Task_10ms", "period": 0.01, "priority": 5, "partition": "PARTITION7"},
    )
    _write(model, "swc/body", "MySwc.yaml", {"name": "MySwc", "type": "application", "memory": {"FLASH0": 512}})

    issues = check_hardware_topology(str(model)).issues

    assert any("(declared partitions: PARTITION0, PARTITION1)" in issue for issue in issues)
    assert any("(declared memories: RAM0)" in issue for issue in issues)
    for name in ("CORE0", "PARTITION0", "RAM0"):
        assert any(f"Duplicate hardware element name '{name}'" in issue for issue in issues)
    assert any("declares no 'kind: processor' element" in issue for issue in issues)
