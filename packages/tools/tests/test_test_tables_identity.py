"""The test tables keep a review across what changes no fact, and drop it on what does; the old files; the refusals.

Each change is a hand edit of the model ``test_tables_support.model`` writes: the dictionary keeps every ``uuid``,
so a rename here is the one a person makes in the files, keeping the ``uuid`` lines. A row is followed across the
change by its ``row_uuid``; :func:`moved` names the rows (by their id after the change) whose facts hash moved.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fixed_uuids import minted
from swcraft_tools.tables_for_testing import (
    COMPONENTS,
    ORPHAN_COLUMNS,
    SCHEDULING,
    AnnotationsError,
    TablesRefusedError,
    TestTables,
    build_test_tables,
    read_annotations,
)
from test_tables_support import build, bytes_of, hand_back, hashes, model, moved, put, review, row, write

LOG = "entry:T10:Logger (not in composition):Log"


def _rename(items: list[dict[str, Any]], old: str, new: str) -> None:
    next(item for item in items if item["name"] == old)["name"] = new


def _entries(held: dict[str, Any], task: str) -> list[dict[str, Any]]:
    return held["tasks"][task]["runnables"]


def _verdict(tmp_path: Path, change: Any, *, same_rows: bool = True) -> dict[str, set[str]]:
    """The rows each table's hash moved on, after *change* is applied to the model by hand.

    With *same_rows* no row is lost or added; without it, a row only one side holds is left out of the verdict.
    """
    held = model()
    before = build(tmp_path / "before", held)
    change(held)
    after = build(tmp_path / "after", held)
    for name in (COMPONENTS, SCHEDULING):
        if same_rows:
            assert set(hashes(after, name)) == set(hashes(before, name)), "every row is kept under its row_uuid"
    return {name: moved(before, after, name) for name in (COMPONENTS, SCHEDULING)}


NOTHING: dict[str, set[str]] = {COMPONENTS: set(), SCHEDULING: set()}


# ---------------------------------------------------------------------------
# The verdict table, as hash checks
# ---------------------------------------------------------------------------


def test_a_runnable_rename_with_a_symbol_moves_no_hash(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        _rename(held["swc"]["Sensor"]["runnables"], "Read", "Sample")
        for task in ("T10", "T20"):
            for entry in _entries(held, task):
                entry["runnable"] = "Sample" if entry["runnable"] == "Read" else entry["runnable"]

    assert _verdict(tmp_path, change) == NOTHING


def test_a_runnable_rename_without_a_symbol_moves_its_runnable_row_alone(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        _rename(held["swc"]["Sensor"]["runnables"], "Init", "Start")
        _entries(held, "T10")[1]["runnable"] = "Start"

    assert _verdict(tmp_path, change) == {
        COMPONENTS: {"runnable:Sensor:Start"},
        # The entry's row_id carries the new name, a label, not a fact: the entry keeps its verdict.
        SCHEDULING: set(),
    }


def test_a_member_rename_at_the_root_and_nested_moves_no_hash(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        _rename(held["compositions"]["Root"]["members"], "s1", "front")
        _rename(held["compositions"]["Sub"]["members"], "act", "actor")
        for entry in _entries(held, "T10")[:2]:
            entry["instance"] = "front"
        _entries(held, "T20")[0]["instance"] = "sub/actor"

    assert _verdict(tmp_path, change) == NOTHING


def test_a_task_rename_moves_no_hash(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        held["tasks"]["Fast"] = {**held["tasks"].pop("T10"), "name": "Fast"}

    assert _verdict(tmp_path, change) == NOTHING


def test_a_type_rename_moves_no_hash(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        held["swc"]["Motor"] = {**held["swc"].pop("Actuator"), "name": "Motor"}
        held["compositions"]["Sub"]["members"][0]["type"] = "Motor"

    assert _verdict(tmp_path, change) == NOTHING


def test_a_move_to_another_task_moves_the_entry_and_the_runnable_and_neither_task(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        _entries(held, "T20").append(_entries(held, "T10").pop())

    assert _verdict(tmp_path, change) == {
        COMPONENTS: {"runnable:Logger:Log"},
        SCHEDULING: {"entry:T20:Logger (not in composition):Log"},
    }


def test_a_move_to_the_head_of_another_task_moves_every_shifted_entry_in_both_tasks(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        _entries(held, "T20").insert(0, _entries(held, "T10").pop(0))

    assert _verdict(tmp_path, change) == {
        COMPONENTS: {"runnable:Sensor:Read"},
        SCHEDULING: {
            "entry:T20:s1:Read",
            "entry:T10:s1:Init",
            LOG,
            "entry:T20:sub/act:Step",
            "entry:T20:s2:Read",
        },
    }


def test_a_member_re_typed_with_its_uuid_kept_moves_its_entries_and_both_types_rows(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        runnables = [minted({"name": "Read"}), minted({"name": "Init"})]
        held["swc"]["Probe"] = minted({"name": "Probe", "type": "application", "runnables": runnables})
        held["compositions"]["Root"]["members"][0]["type"] = "Probe"  # s1, its uuid kept

    assert _verdict(tmp_path, change, same_rows=False) == {
        COMPONENTS: {"component:Sensor", "runnable:Sensor:Read", "runnable:Sensor:Init"},
        SCHEDULING: {"entry:T10:s1:Read", "entry:T10:s1:Init"},
    }


def test_a_runnable_moved_to_another_type_with_its_uuid_kept_moves_its_row_alone(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        held["swc"]["Logger"]["runnables"].append(held["swc"]["Spare"]["runnables"].pop())

    assert _verdict(tmp_path, change) == {COMPONENTS: {"runnable:Logger:Idle"}, SCHEDULING: set()}


def test_a_new_occurrence_moves_the_type_and_its_runnables_and_no_entry(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        held["compositions"]["Root"]["members"].append(minted({"name": "s3", "type": "Sensor"}))

    assert _verdict(tmp_path, change) == {
        COMPONENTS: {"component:Sensor", "runnable:Sensor:Read", "runnable:Sensor:Init"},
        SCHEDULING: set(),
    }


def test_a_target_changed_under_a_kept_entry_uuid_moves_that_entry(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        _entries(held, "T20")[1]["instance"] = "s1"  # s2 -> s1 by hand, the entry's uuid kept

    assert _verdict(tmp_path, change) == {
        # s2's Read is no longer mapped, and s1's Read stays with T10, the first task listed.
        COMPONENTS: {"runnable:Sensor:Read"},
        SCHEDULING: {"entry:T20:s1:Read"},
    }


#: One change per fact column of a component and a runnable row: the column, the change, the one row it moves.
FACT_CHANGES = [
    ("kind", ("swc",), "type", "service", "component:Sensor"),
    ("external", ("swc",), "external", True, "component:Sensor"),
    ("asil", ("swc",), "asil", "A", "component:Sensor"),
    ("memory", ("swc",), "memory", {"RAM0": 256}, "component:Sensor"),
    ("satisfies", ("swc",), "satisfies", [], "component:Sensor"),
    ("symbol", ("runnable",), "symbol", "Sensor_Sample", "runnable:Sensor:Read"),
    ("events", ("runnable",), "events", [{"type": "timing", "period": 0.02}], "runnable:Sensor:Read"),
    ("min_start_interval", ("runnable",), "min_start_interval", 0.006, "runnable:Sensor:Read"),
    ("concurrent", ("runnable",), "concurrent", True, "runnable:Sensor:Read"),
    ("wcet", ("runnable",), "wcet", "500us", "runnable:Sensor:Read"),
    ("wcet_type", ("runnable",), "wcet_type", "net", "runnable:Sensor:Read"),
]


@pytest.mark.parametrize(
    ("where", "field", "value", "moves"), [case[1:] for case in FACT_CHANGES], ids=[case[0] for case in FACT_CHANGES]
)
def test_a_changed_fact_moves_its_row_alone(
    tmp_path: Path, where: tuple[str], field: str, value: object, moves: str
) -> None:
    def change(held: dict[str, Any]) -> None:
        sensor = held["swc"]["Sensor"]
        holder = sensor if where == ("swc",) else next(item for item in sensor["runnables"] if item["name"] == "Read")
        holder[field] = value

    assert _verdict(tmp_path, change) == {COMPONENTS: {moves}, SCHEDULING: set()}


def test_a_reorder_inside_a_task_moves_the_moved_entries_and_not_the_task(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        entries = _entries(held, "T10")
        entries[0], entries[1] = entries[1], entries[0]

    assert _verdict(tmp_path, change) == {
        COMPONENTS: set(),
        SCHEDULING: {"entry:T10:s1:Read", "entry:T10:s1:Init"},
    }


def test_a_period_change_moves_the_task_and_no_entry(tmp_path: Path) -> None:
    def change(held: dict[str, Any]) -> None:
        held["tasks"]["T20"]["period"] = 0.025

    assert _verdict(tmp_path, change) == {COMPONENTS: set(), SCHEDULING: {"task:T20"}}


@pytest.mark.parametrize(
    ("where", "expected"),
    [
        (("swc", "Sensor"), {COMPONENTS: {"component:Sensor"}, SCHEDULING: set()}),
        (("runnable", "Read"), {COMPONENTS: {"runnable:Sensor:Read"}, SCHEDULING: set()}),
        (("tasks", "T10"), {COMPONENTS: set(), SCHEDULING: {"task:T10"}}),
    ],
    ids=["a-type", "a-runnable", "a-task"],
)
def test_a_column_of_one_kind_moves_no_hash_of_the_other(
    tmp_path: Path, where: tuple[str, str], expected: dict[str, set[str]]
) -> None:
    def change(held: dict[str, Any]) -> None:
        layer, name = where
        if layer == "runnable":
            next(item for item in held["swc"]["Sensor"]["runnables"] if item["name"] == name)["description"] = "New."
        else:
            held[layer][name]["description"] = "New."

    assert _verdict(tmp_path, change) == expected


def test_delete_and_re_create_is_a_new_row_and_the_old_annotation_an_orphan(tmp_path: Path) -> None:
    held = model()
    tables = build(tmp_path / "m0", held)
    old = row(tables, COMPONENTS, "runnable:Spare:Idle")
    hand_back(tmp_path / "h0", tables, {(COMPONENTS, "runnable:Spare:Idle"): {"comment": "spare"}})
    held["swc"]["Spare"]["runnables"] = [minted({"name": "Idle"})]
    first = build(tmp_path / "m1", held, annotations=read_annotations(tmp_path / "h0"))
    new = row(first, COMPONENTS, "runnable:Spare:Idle")
    assert new["row_uuid"] != old["row_uuid"]
    assert review(first, COMPONENTS, "runnable:Spare:Idle") == ("", "", "", "", "not-reviewed")
    assert [(orphan["row_uuid"], orphan["comment"]) for orphan in first.orphans] == [(old["row_uuid"], "spare")]

    hand_back(tmp_path / "h1", first, {(COMPONENTS, "runnable:Spare:Idle"): {"comment": "the new spare"}})
    second = build(tmp_path / "m2", held, annotations=read_annotations(tmp_path / "h1"))
    assert review(second, COMPONENTS, "runnable:Spare:Idle")[1] == "the new spare"
    assert [(orphan["row_uuid"], orphan["comment"]) for orphan in second.orphans] == [(old["row_uuid"], "spare")]


def test_an_entry_deleted_and_re_created_is_a_new_row_and_the_old_annotation_an_orphan(tmp_path: Path) -> None:
    held = model()
    tables = build(tmp_path / "m0", held)
    old = row(tables, SCHEDULING, LOG)
    hand_back(tmp_path / "h0", tables, {(SCHEDULING, LOG): {"comment": "logged", "accepted": "yes"}})
    _entries(held, "T10")[2] = minted({"swc": "Logger", "runnable": "Log"})
    first = build(tmp_path / "m1", held, annotations=read_annotations(tmp_path / "h0"))
    assert row(first, SCHEDULING, LOG)["row_uuid"] != old["row_uuid"]
    assert review(first, SCHEDULING, LOG) == ("", "", "", "", "not-reviewed")
    assert [(orphan["table"], orphan["row_uuid"], orphan["comment"]) for orphan in first.orphans] == [
        (SCHEDULING, old["row_uuid"], "logged")
    ]


# ---------------------------------------------------------------------------
# The 2.0.0 files
# ---------------------------------------------------------------------------

#: A 2.0.0 ``components.csv``'s header, as that release wrote it.
COMPONENTS_200 = (
    "row_id,row_uuid,component,kind,external,asil_declared,asil_effective,memory,satisfies,occurrences,runnables,"
    "description,source_ref,facts_hash,verification_method,comment,accepted,accepted_facts_hash,review_state\n"
)
SCHEDULING_200 = "row_id,row_uuid,occurrence,component,runnable,verification_method,comment,accepted\n"


def _old_files(tmp_path: Path) -> tuple[str, TestTables]:
    root = write(tmp_path / "m", model())
    return root, build_test_tables(root, "p")


def test_a_200_components_verdict_joins_its_group_row_and_a_pin_of_other_facts_turns_it_stale(
    tmp_path: Path,
) -> None:
    """A 2.0.0 row joins the group row of its type's UUID; its pin names no 3.0.0 hash, so the verdict is stale.

    The pins here are placeholders, not hashes 2.0.0 computed: what turns the row stale is only that a 3.0.0 hash
    differs from the pin, which every 2.0.0 hash does, since the preimage names the table's new columns. A comment
    alone stays not reviewed.
    """
    root, tables = _old_files(tmp_path)
    sensor = row(tables, COMPONENTS, "component:Sensor")["row_uuid"]
    spare = row(tables, COMPONENTS, "component:Spare")["row_uuid"]
    put(
        tmp_path / "ann",
        "components.csv",
        COMPONENTS_200 + f"component:Sensor,{sensor},Sensor,application,false,,C,{{}},[],2,2,,swc/g/Sensor.yaml,"
        "0123456789abcdef,HIL,ok,yes,0123456789abcdef,accepted\n"
        f"component:Spare,{spare},Spare,application,false,,QM,{{}},[],0,1,,swc/g/Spare.yaml,"
        "fedcba9876543210,,look again,,,not-reviewed\n",
    )
    joined = build_test_tables(root, "p", read_annotations(tmp_path / "ann"))
    assert review(joined, COMPONENTS, "component:Sensor") == ("HIL", "ok", "yes", "0123456789abcdef", "stale")
    assert review(joined, COMPONENTS, "component:Spare") == ("", "look again", "", "", "not-reviewed")
    assert joined.orphans == ()


def test_a_200_components_row_without_a_uuid_but_a_filled_cell_is_refused(tmp_path: Path) -> None:
    put(
        tmp_path,
        "components.csv",
        COMPONENTS_200 + "component:Sensor,,Sensor,application,false,,C,{},[],2,2,,s.yaml,0123456789abcdef,,ok,,,\n",
    )
    with pytest.raises(AnnotationsError) as refused:
        read_annotations(tmp_path)
    assert str(refused.value) == f"{tmp_path / 'components.csv'}: line 2, column 2: the row has no row_uuid"


def test_the_200_scheduling_and_placement_files_annotations_become_orphans(tmp_path: Path) -> None:
    root, _ = _old_files(tmp_path)
    put(
        tmp_path / "ann",
        "runnable-scheduling.csv",
        SCHEDULING_200 + "occurrence:s1:Read,m1/r1,s1,Sensor,Read,HIL,,yes\nunplaced:Spare:Idle,,,Spare,Idle,,idle,\n",
    )
    put(tmp_path / "ann", "component-placement.csv", "row_id,row_uuid,comment\noccurrence:s1,m1,placed\n")
    joined = build_test_tables(root, "p", read_annotations(tmp_path / "ann"))
    assert [(orphan["table"], orphan["row_id"], orphan["row_uuid"]) for orphan in joined.orphans] == [
        ("component-placement", "occurrence:s1", "m1"),
        ("runnable-scheduling", "occurrence:s1:Read", "m1/r1"),
        ("runnable-scheduling", "unplaced:Spare:Idle", ""),
    ]
    assert joined.orphans[1]["accepted_facts_hash"] == "none"
    assert {
        review(joined, name, each["row_id"])[-1]
        for name in (COMPONENTS, SCHEDULING)
        for each in joined.table(name).rows
    } == {"not-reviewed"}


def test_an_old_orphan_file_with_two_uuid_less_rows_of_one_table_survives_two_cycles(tmp_path: Path) -> None:
    root, _ = _old_files(tmp_path)
    put(
        tmp_path / "h0",
        "orphaned-annotations.csv",
        "table,row_id,row_uuid,verification_method,comment,accepted,accepted_facts_hash\n"
        "runnable-scheduling,unplaced:Gone:A,,,first,,\n"
        "runnable-scheduling,unplaced:Gone:B,,,second,yes,0123456789abcdef\n",
    )
    first = build_test_tables(root, "p", read_annotations(tmp_path / "h0"))
    hand_back(tmp_path / "h1", first)
    second = build_test_tables(root, "p", read_annotations(tmp_path / "h1"))
    hand_back(tmp_path / "h2", second)
    expected = (
        {
            "table": "runnable-scheduling",
            "row_id": "unplaced:Gone:A",
            "row_uuid": "",
            "verification_method": "",
            "comment": "first",
            "accepted": "",
            "accepted_facts_hash": "",
        },
        {
            "table": "runnable-scheduling",
            "row_id": "unplaced:Gone:B",
            "row_uuid": "",
            "verification_method": "",
            "comment": "second",
            "accepted": "yes",
            "accepted_facts_hash": "0123456789abcdef",
        },
    )
    assert first.orphans == second.orphans == expected
    assert (
        bytes_of(tmp_path / "h1")["orphaned-annotations.csv"] == bytes_of(tmp_path / "h2")["orphaned-annotations.csv"]
    )
    assert tuple(expected[0]) == ORPHAN_COLUMNS


def test_the_orphans_order_known_tables_first_then_retired_names_alphabetically(tmp_path: Path) -> None:
    root, _ = _old_files(tmp_path)
    put(tmp_path / "ann", "runnable-scheduling.csv", "row_id,comment\nr:Z,a\nr:A,b\n")
    put(tmp_path / "ann", "component-placement.csv", "row_id,comment\np:A,c\n")
    put(tmp_path / "ann", "scheduling.csv", "row_id,row_uuid,comment\ne:A,gone-e,d\n")
    put(tmp_path / "ann", "components.csv", "row_id,row_uuid,comment\nc:Z,gone-z,e\nc:A,gone-a,f\n")
    orphans = build_test_tables(root, "p", read_annotations(tmp_path / "ann")).orphans
    assert [(orphan["table"], orphan["row_id"]) for orphan in orphans] == [
        (COMPONENTS, "c:A"),
        (COMPONENTS, "c:Z"),
        (SCHEDULING, "e:A"),
        ("component-placement", "p:A"),
        ("runnable-scheduling", "r:A"),
        ("runnable-scheduling", "r:Z"),
    ]


# ---------------------------------------------------------------------------
# The reader's refusals for a current table's file
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["components.csv", "scheduling.csv"])
def test_a_current_tables_file_without_a_row_uuid_column_is_refused(tmp_path: Path, name: str) -> None:
    put(tmp_path, name, "row_id,comment\ncomponent:A,x\n")
    with pytest.raises(AnnotationsError) as refused:
        read_annotations(tmp_path)
    assert str(refused.value) == f"{tmp_path / name}: line 1: the header has no 'row_uuid' column"


def test_a_filled_row_without_a_row_uuid_is_refused_at_its_cell(tmp_path: Path) -> None:
    put(tmp_path, "scheduling.csv", "comment,row_id,row_uuid\nx,task:A,u1\nlost,task:B,\n")
    with pytest.raises(AnnotationsError) as refused:
        read_annotations(tmp_path)
    assert str(refused.value) == f"{tmp_path / 'scheduling.csv'}: line 3, column 3: the row has no row_uuid"


def test_a_row_uuid_of_spaces_is_a_uuid_as_the_model_admits_one(tmp_path: Path) -> None:
    put(tmp_path, "scheduling.csv", "comment,row_id,row_uuid\nx,task:A,u1\nkept,task:B, \n")
    assert sorted(read_annotations(tmp_path).by_uuid) == [(SCHEDULING, " "), (SCHEDULING, "u1")]


def test_one_row_uuid_twice_in_a_table_is_refused_at_its_cell(tmp_path: Path) -> None:
    put(tmp_path, "components.csv", 'row_id,row_uuid,comment\na,u1,a\n"b","u2","multi\nline"\nc,u1,c\n')
    with pytest.raises(AnnotationsError) as refused:
        read_annotations(tmp_path)
    # The third record starts on line 5: the second spans two lines.
    assert str(refused.value) == (
        f"{tmp_path / 'components.csv'}: line 5, column 2: the row_uuid 'u1' is repeated (first on line 2)"
    )


def test_a_row_uuid_and_its_padded_form_are_two_uuids_and_no_repetition(tmp_path: Path) -> None:
    put(tmp_path, "components.csv", "row_id,row_uuid,comment\na,x,a\nb, x ,b\n")
    annotations = read_annotations(tmp_path).by_uuid
    assert (annotations[(COMPONENTS, "x")].comment, annotations[(COMPONENTS, " x ")].comment) == ("a", "b")


def test_a_row_id_is_not_required_and_one_row_id_under_two_row_uuids_reads_as_two(tmp_path: Path) -> None:
    put(tmp_path, "components.csv", "row_uuid,row_id,comment\nu1,component:A,a\nu2,component:A,b\nu3,,c\n")
    assert sorted(read_annotations(tmp_path).by_uuid) == [(COMPONENTS, "u1"), (COMPONENTS, "u2"), (COMPONENTS, "u3")]


def test_a_retired_tables_row_without_a_uuid_is_not_refused(tmp_path: Path) -> None:
    put(tmp_path, "component-placement.csv", "row_id,row_uuid,comment\nunplaced:Spare,,kept\n")
    annotations = read_annotations(tmp_path)
    assert (annotations.by_uuid, [each.comment for each in annotations.retained]) == ({}, ["kept"])


# ---------------------------------------------------------------------------
# The missing-UUID refusal
# ---------------------------------------------------------------------------


def test_a_missing_uuid_refuses_naming_the_first_five_holders_a_member_among_them(tmp_path: Path) -> None:
    held = model()
    held["swc"]["Stub"].pop("uuid")
    next(item for item in held["swc"]["Sensor"]["runnables"] if item["name"] == "Init").pop("uuid")
    held["compositions"]["Root"]["members"][1].pop("uuid")  # s2
    held["compositions"]["Sub"]["members"][0].pop("uuid")  # act
    held["tasks"]["T20"].pop("uuid")
    _entries(held, "T10")[2].pop("uuid")
    _entries(held, "T20")[0].pop("uuid")
    with pytest.raises(TablesRefusedError) as refused:
        build(tmp_path, held)
    assert str(refused.value) == (
        "the test tables need a uuid on every component type, runnable, composition member, task and task entry; "
        "7 hold none: swc:Sensor runnable 'Init', swc:Stub, compositions:Root member 's2', "
        "compositions:Sub member 'act', tasks:T10 entry {swc: Logger, runnable: Log} and 2 more. "
        "Run swcraft uuid assign."
    )
    assert str(tmp_path) not in str(refused.value)


def test_one_missing_uuid_is_named_alone(tmp_path: Path) -> None:
    held = model()
    _entries(held, "T20")[1].pop("uuid")
    with pytest.raises(TablesRefusedError) as refused:
        build(tmp_path, held)
    assert str(refused.value).endswith(
        "1 holds none: tasks:T20 entry {instance: s2, runnable: Read}. Run swcraft uuid assign."
    )


def test_a_member_off_every_occurrence_path_needs_no_uuid(tmp_path: Path) -> None:
    held = model()
    held["compositions"]["Spare"] = {"name": "Spare", "title": "Spare", "members": [{"name": "x", "type": "Spare"}]}
    assert build(tmp_path, held).table(COMPONENTS).rows
