"""Tasks and sequences edited through the editing engine: the selector each entry states, and what pass D refuses.

``Guard`` is placed twice below the root (``left/g`` and ``right/g``, one nested composition each), so a task entry
or a sequence step names its occurrence by ``instance``; ``Other`` is placed once and is named by ``swc``. A refusal
is asserted as the engine answers it (``engine_refusal.refused``).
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
    partition_operations,
    requirement,
    root_member,
    stored_document,
    stored_path,
    timed_runnable,
    update,
)
from engine_refusal import refused

_OTHER = {"swc": "Other", "runnable": "OtherRun"}
_LEFT = {"instance": "left/g", "runnable": "GuardRun"}
_COEXISTENCE = "The two components run in separate partitions with timing protection."
_LINKS = ["REQ_TIMING@1", "REQ_SAFE@1"]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The two components on the root, two partitions, and the task ``T`` mapping :data:`_OTHER` and :data:`_LEFT`."""
    nested = [
        create("compositions", name, {"name": name, "title": name, "members": [{"name": "g", "type": "Guard"}]})
        for name in ("CompA", "CompB")
    ]
    task = {
        "name": "T",
        "period": 0.01,
        "priority": 5,
        "partition": "P0",
        "runnables": [_OTHER, _LEFT],
        "coexistence": _COEXISTENCE,
        "satisfies": _LINKS,
    }
    operations = [
        create("swc", "Guard", application_component("Guard", runnables=[timed_runnable("GuardRun")])),
        create("swc", "Other", application_component("Other", runnables=[timed_runnable("OtherRun")])),
        *nested,
        root_member("left", composition="CompA"),
        root_member("right", composition="CompB"),
        root_member("other", type="Other"),
        *partition_operations("P0"),
        create("hardware", "P1", {"name": "P1", "kind": "partition", "core": PARTITION_CORE["name"]}),
        requirement("REQ_TIMING", "Timing", "The task shall run every 10 ms."),
        requirement("REQ_SAFE", "Safety", "The task shall be protected."),
        create("tasks", "T", task),
    ]
    commit_on_scaffold(tmp_path / "model", *operations)
    return tmp_path


def _task_file(project: Path, name: str = "T") -> Path:
    return stored_path(project, "tasks", name)


def _task(project: Path, name: str = "T") -> Any:
    return stored_document(project, "tasks", name)


def _entry(task: str, mapping: dict[str, str]) -> dict[str, Any]:
    return create("tasks", task, mapping, [{"field": "runnables"}, {"member": mapping}])


def _sequence(name: str, *steps: dict[str, str]) -> dict[str, Any]:
    return create("sequences", name, {"name": name, "task": "T", "steps": list(steps)})


_RIGHT = {"instance": "right/g", "runnable": "GuardRun"}

_TASK_EDITS = {
    "set-partition": update("tasks", "T", [{"field": "partition"}], "P1"),
    "set-wcet": update("tasks", "T", [{"field": "wcet"}], "500us"),
    "set-priority": update("tasks", "T", [{"field": "priority"}], 7),
    "map-runnable": _entry("T", _RIGHT),
}


@pytest.mark.parametrize("edit", sorted(_TASK_EDITS))
def test_a_task_edit_keeps_every_entry_link_and_argument_it_does_not_name(project: Path, edit: str) -> None:
    before = _task(project)["runnables"]
    commit(project, _TASK_EDITS[edit])

    task = _task(project)
    assert task["runnables"][:2] == before, "an entry the edit does not name keeps its selector, runnable and uuid"
    assert [{key: value for key, value in entry.items() if key != "uuid"} for entry in before] == [_OTHER, _LEFT]
    assert task["coexistence"] == _COEXISTENCE
    assert task["satisfies"] == _LINKS


def test_an_unchanged_priority_leaves_the_task_file_byte_identical(project: Path) -> None:
    """An entry is written with the one selector it states, never with the other as ``null``."""
    before = _task_file(project).read_bytes()

    commit(project, update("tasks", "T", [{"field": "priority"}], 5))

    assert _task_file(project).read_bytes() == before
    assert b"null" not in before


def test_a_created_task_declaring_no_coexistence_writes_no_key(project: Path) -> None:
    commit(project, create("tasks", "U", {"name": "U", "period": 0.01, "priority": 5, "partition": "P0"}))

    assert "coexistence" not in _task(project, "U")


def test_a_sequence_writes_each_step_with_the_selector_it_states(project: Path) -> None:
    commit(project, _sequence("S", _OTHER, {**_LEFT, "note": "n"}))

    document = stored_document(project, "sequences", "S")
    assert document["steps"] == [_OTHER, {**_LEFT, "note": "n"}]


def test_a_step_the_task_does_not_map_is_refused(project: Path) -> None:
    """``right/g`` is another occurrence of the same type, and so another entry."""
    response = refused(project, _sequence("S", _RIGHT))

    assert response["error"] == "broken-reference"
    assert response["addresses"] == [
        {"layer": "sequences", "element": "S", "path": [{"field": "steps"}, {"member": {"swc": None, **_RIGHT}}]}
    ]


@pytest.mark.parametrize(
    ("step", "error"),
    [
        pytest.param({"instance": "right/g", "runnable": "Missing"}, "broken-reference", id="unknown-runnable"),
        pytest.param({"instance": "nowhere/g", "runnable": "GuardRun"}, "consistency-violation", id="no-such-instance"),
    ],
)
def test_an_instance_entry_and_its_step_naming_no_runnable_are_refused(
    project: Path, step: dict[str, str], error: str
) -> None:
    """The runnable is looked up on the type the path resolves to; a path resolving to nothing names no runnable."""
    response = refused(project, _entry("T", step), _sequence("S", step))

    assert response["error"] == error
    assert {"layer": "tasks", "element": "T"}.items() <= response["addresses"][0].items()


def test_an_instance_step_without_a_root_composition_is_refused(project: Path) -> None:
    """With no root no path resolves, and the missing root is what the engine reports."""
    response = refused(project, update("compositions", "Root", [{"field": "root"}], False), _sequence("S", _LEFT))

    assert response["error"] == "consistency-violation"
    assert response["addresses"] == [{"layer": "compositions"}]


def test_a_runnable_mapped_to_a_second_task_is_refused(project: Path) -> None:
    second = {"name": "U", "period": 0.01, "priority": 5, "partition": "P0", "runnables": [_OTHER]}

    response = refused(project, create("tasks", "U", second))

    assert response["error"] == "consistency-violation"
    assert [address["element"] for address in response["addresses"]] == ["T", "U"]


def test_a_swc_entry_naming_a_type_placed_twice_is_refused(project: Path) -> None:
    """``(Guard, GuardRun)`` is a triple of its own, and it names no single occurrence of ``Guard``."""
    response = refused(project, _entry("T", {"swc": "Guard", "runnable": "GuardRun"}))

    assert response["error"] == "consistency-violation"
    assert response["addresses"][0]["path"][-1] == {"field": "swc"}
