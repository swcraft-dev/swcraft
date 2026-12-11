"""The verdict table end to end: generate, accept every row, change the model through the engine, generate again.

Each case runs ``swcraft generate test-tables`` on the command line over a project the editing engine commits, hands
the first bundle back with every row accepted, makes one change of the verdict table through the engine, and reads
which rows the second run no longer reports ``accepted``, and what went to the orphans.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from engine_model import (
    application_component,
    commit,
    commit_on_scaffold,
    create,
    layer_of,
    partition_operations,
    read,
    remove,
    root_member,
    timed_runnable,
    update,
)
from fixed_uuids import without_uuids
from swcraft_tools.cli import main
from test_tables_support import csv_rows, task_document, write_rows

TASKS = layer_of("task")
SWC = layer_of("swc")
COMPOSITIONS = layer_of("composition")
RUNNABLES = [{"field": "runnables"}]
MEMBERS = [{"field": "members"}]
TABLES = ("components.csv", "scheduling.csv")

A_RA = {"instance": "a", "runnable": "Ra"}
A_RS = {"instance": "a", "runnable": "Rs"}
B_RB = {"instance": "b", "runnable": "Rb"}
B_RB2 = {"instance": "b", "runnable": "Rb2"}

#: A change set, as the operations of one commit.
ChangeSet = Sequence[Mapping[str, Any]]


@pytest.fixture
def project(tmp_path: Path, fixed_uuids: list[str]) -> Path:
    """Return a project the engine commits: ``A`` and ``B`` at the root, ``T1`` and ``T2`` mapping their runnables.

    ``A`` holds ``Ra`` with no symbol and ``Rs`` declaring one, ``B`` holds ``Rb`` and ``Rb2``; ``T1`` maps ``A``'s
    two runnables and ``Rb``, ``T2`` maps ``Rb2``.
    """
    runnables = [timed_runnable("Ra"), {**timed_runnable("Rs"), "symbol": "A_Rs"}]
    commit_on_scaffold(
        tmp_path / "project" / "model",
        *partition_operations("P0"),
        create(SWC, "A", application_component("A", runnables=runnables)),
        create(SWC, "B", application_component("B", runnables=[timed_runnable("Rb"), timed_runnable("Rb2")])),
        root_member("a", type="A"),
        root_member("b", type="B"),
        create(TASKS, "T1", task_document("T1", A_RA, A_RS, B_RB)),
        create(TASKS, "T2", task_document("T2", B_RB2)),
    )
    return tmp_path / "project"


def _rows(path: Path) -> list[dict[str, str]]:
    return csv_rows(path.read_text(encoding="utf-8"))


def _generate(project: Path, *extra: str) -> Path:
    """Run ``swcraft generate test-tables`` in process; return the bundle directory."""
    argv = ["swcraft", "generate", "test-tables", "--project", str(project / "swcraft.yaml"), *extra]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("sys.argv", argv)
        main()
    return project / "dist" / "test-tables"


def verdict(project: Path, *change_sets: ChangeSet) -> tuple[dict[str, str], list[dict[str, str]]]:
    """Accept every row, commit *change_sets* through the engine, regenerate; return what is no longer accepted.

    Returns:
        ``(states, orphans)``: the review state of every row of the second run that is not ``accepted``, by its
        ``row_id``, and the orphan file's rows.
    """
    bundle = _generate(project)
    review = project / "review"
    review.mkdir()
    for name in TABLES:
        rows = [{**row, "accepted": "yes"} for row in _rows(bundle / name)]
        write_rows(review / name, rows)
    for operations in change_sets:
        commit(project, *operations)

    bundle = _generate(project, "--annotations", str(review))

    states = {
        row["row_id"]: row["review_state"]
        for name in TABLES
        for row in _rows(bundle / name)
        if row["review_state"] != "accepted"
    }
    return states, _rows(bundle / "orphaned-annotations.csv")


def _member(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [*RUNNABLES, {"member": dict(entry)}]


def _entries_renamed(project: Path, task: str, renames: Mapping[str, Mapping[str, str]]) -> list[dict[str, Any]]:
    """Return the operations re-creating each entry of *task* that *renames* names, each kept in its place.

    *renames* maps a runnable or an instance name to the entry fields it changes: each such entry is removed and
    created again, and an ``update`` restates the list's order with the created entry where the removed one stood.
    """
    operations: list[dict[str, Any]] = []
    order: list[dict[str, Any]] = []
    for held in read(project, TASKS, task)["runnables"]:
        entry = {key: value for key, value in without_uuids(held).items() if value is not None}
        new = {**entry, **renames.get(entry["runnable"], {}), **renames.get(entry.get("instance", ""), {})}
        if new != entry:
            operations += [remove(TASKS, task, _member(entry)), create(TASKS, task, new, _member(new))]
        order.append(new)
    return [*operations, update(TASKS, task, RUNNABLES, order)]


def _runnable_renamed(project: Path, component: str, old: str, new: str) -> list[dict[str, Any]]:
    held = next(each for each in read(project, SWC, component)["runnables"] if each["name"] == old)
    return [
        remove(SWC, component, [*RUNNABLES, {"member": old}]),
        create(SWC, component, {**without_uuids(held), "name": new}, [*RUNNABLES, {"member": new}]),
    ]


def test_a_runnable_rename_without_a_symbol_turns_its_runnable_row_alone_stale(project: Path) -> None:
    change = [
        *_runnable_renamed(project, "A", "Ra", "Rx"),
        *_entries_renamed(project, "T1", {"Ra": {"runnable": "Rx"}}),
    ]

    assert verdict(project, change) == ({"runnable:A:Rx": "stale"}, [])


def test_a_runnable_rename_declaring_a_symbol_keeps_every_verdict(project: Path) -> None:
    change = [
        *_runnable_renamed(project, "A", "Rs", "Rt"),
        *_entries_renamed(project, "T1", {"Rs": {"runnable": "Rt"}}),
    ]

    assert verdict(project, change) == ({}, [])


def test_a_member_rename_keeps_every_verdict(project: Path) -> None:
    change = [
        remove(COMPOSITIONS, "Root", [*MEMBERS, {"member": "a"}]),
        create(COMPOSITIONS, "Root", {"name": "front", "type": "A"}, [*MEMBERS, {"member": "front"}]),
        *_entries_renamed(project, "T1", {"a": {"instance": "front"}}),
    ]

    assert verdict(project, change) == ({}, [])


def test_a_task_rename_keeps_every_verdict(project: Path) -> None:
    change = [remove(TASKS, "T2"), create(TASKS, "T3", {**without_uuids(read(project, TASKS, "T2")), "name": "T3"})]

    assert verdict(project, change) == ({}, [])


def test_a_move_turns_the_moved_entry_the_shifted_entry_and_the_runnable_stale_and_neither_task(
    project: Path,
) -> None:
    held = next(entry["uuid"] for entry in read(project, TASKS, "T1")["runnables"] if entry["runnable"] == "Rs")
    change = [remove(TASKS, "T1", _member(A_RS)), create(TASKS, "T2", {**A_RS, "uuid": held}, _member(A_RS))]

    assert verdict(project, change) == (
        {"entry:T2:a:Rs": "stale", "entry:T1:b:Rb": "stale", "runnable:A:Rs": "stale"},
        [],
    )


def test_a_reorder_inside_a_task_turns_the_entries_that_changed_place_stale_and_not_the_task(project: Path) -> None:
    change = [update(TASKS, "T1", RUNNABLES, [A_RS, A_RA, B_RB])]

    assert verdict(project, change) == ({"entry:T1:a:Rs": "stale", "entry:T1:a:Ra": "stale"}, [])


def test_a_delete_and_re_create_is_a_new_unreviewed_row_and_the_old_annotation_an_orphan(project: Path) -> None:
    held = next(entry["uuid"] for entry in read(project, TASKS, "T1")["runnables"] if entry["runnable"] == "Rb")

    states, orphans = verdict(
        project, [remove(TASKS, "T1", _member(B_RB))], [create(TASKS, "T1", dict(B_RB), _member(B_RB))]
    )

    assert states == {"entry:T1:b:Rb": "not-reviewed"}
    assert [(row["table"], row["row_id"], row["row_uuid"], row["accepted"]) for row in orphans] == [
        ("scheduling", "entry:T1:b:Rb", held, "yes")
    ]


def test_a_rename_of_the_runnable_an_swc_entry_of_a_type_with_no_occurrence_names_keeps_every_verdict(
    project: Path,
) -> None:
    runnable = {**timed_runnable("Ru"), "symbol": "U_Ru"}
    commit(
        project,
        create(SWC, "U", application_component("U", runnables=[runnable])),
        create(TASKS, "T3", task_document("T3", {"swc": "U", "runnable": "Ru"})),
    )
    change = [
        *_runnable_renamed(project, "U", "Ru", "Rv"),
        *_entries_renamed(project, "T3", {"Ru": {"runnable": "Rv"}}),
    ]

    assert verdict(project, change) == ({}, [])
