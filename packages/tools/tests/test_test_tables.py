"""The test tables' rows, cells and hashes, and the test side's annotations read and joined.

Every expected row here is written **by hand** from the model ``test_tables_support.model`` writes — never by
calling the module under test or the resolver it uses — so the rows are checked against an oracle independent of
the projection. The hash literals were computed outside the module, from the preimages spelled out beside them.
The verdict table, the 2.0.0 files and the refusals are ``test_test_tables_identity.py``'s.
"""

from __future__ import annotations

import ast
import copy
import csv
import io
import shutil
from pathlib import Path
from typing import Any

import pytest
from fixed_uuids import minted
from swcraft_tools import tables_for_testing
from swcraft_tools.model_state import ModelRootNotFoundError
from swcraft_tools.model_view import ModelView
from swcraft_tools.project import require_project
from swcraft_tools.tables_for_testing import (
    COMPONENTS,
    NO_PIN,
    SCHEDULING,
    TEST_COLUMNS,
    AnnotationsError,
    Table,
    TestTables,
    annotations_location_refusal,
    build_test_tables,
    facts_digest,
    facts_hash,
    generate_test_tables,
    orphans_csv,
    read_annotations,
    row_kind_of,
)
from symlink_support import symlink_or_skip
from test_tables_support import build, by_id, bytes_of, hand_back, model, put, review, row, write
from view_reads import count_view_reads

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "basic"
SWC = "swc/g/{}.yaml".format

IDLE = "runnable:Spare:Idle"
STEP = "entry:T20:sub/act:Step"


def _facts(table: Table) -> dict[str, dict[str, str]]:
    """Each row by id, its empty cells, the hash, the UUID and the five review columns left out."""
    left_out = {"facts_hash", "row_uuid", *TEST_COLUMNS, "review_state"}
    return {each["row_id"]: {k: v for k, v in each.items() if k not in left_out and v} for each in table.rows}


def _uuid(held: dict[str, Any], *path: str) -> str:
    """The UUID *held* gives the element or member *path* names: a layer, a name, then a list and a name or index."""
    value: Any = held[path[0]][path[1]]
    for collection, member in zip(path[2::2], path[3::2], strict=True):
        items = value[collection]
        value = items[int(member)] if member.isdigit() else next(item for item in items if item["name"] == member)
    return str(value["uuid"])


def _refused(directory: Path) -> str:
    with pytest.raises(AnnotationsError) as caught:
        read_annotations(directory)
    return str(caught.value)


# ---------------------------------------------------------------------------
# The rows, by hand
# ---------------------------------------------------------------------------

READ_EVENTS = (
    '[{"disabled_modes":[{"mode_group_ref":"/Modes/Ecu","mode_ref":"/Modes/Ecu/Off","port":"rMode"}],'
    '"period_s":0.01,"type":"timing"},{"disabled_modes":[],"element":"value","name":"OnValue","port":"rIn","type":"data"}]'
)


def test_the_components_rows(tmp_path: Path) -> None:
    table = build(tmp_path).table(COMPONENTS)
    group = {"external": "false", "memory": "{}", "satisfies": "[]"}
    child = {"min_start_interval_s": "0.0", "concurrent": "false", "events": "[]"}
    assert _facts(table) == {
        "component:Actuator": {
            **group,
            "row_id": "component:Actuator",
            "kind": "ecu_abstraction",
            "asil_declared": "B",
            "asil_effective": "B",
            "occurrences": "sub/act\nsub2/act",
            "source_ref": SWC("Actuator"),
        },
        "runnable:Actuator:Step": {
            **child,
            "row_id": "runnable:Actuator:Step",
            "events": '[{"disabled_modes":[],"period_s":0.02,"type":"timing"}]',
            "concurrent": "true",
            "mapped": "sub/act → T20\nsub2/act → not mapped",
        },
        "component:Logger": {
            **group,
            "row_id": "component:Logger",
            "kind": "service",
            "asil_effective": "QM",
            "source_ref": SWC("Logger"),
        },
        "runnable:Logger:Log": {
            **child,
            "row_id": "runnable:Logger:Log",
            "mapped": "not-in-composition → T10",
        },
        "component:Sensor": {
            **group,
            "row_id": "component:Sensor",
            "kind": "application",
            "asil_effective": "C",
            "memory": '{"RAM0":128}',
            "satisfies": '["REQ_A@1"]',
            "occurrences": "s1\ns2",
            "description": "Reads the wheel.",
            "source_ref": SWC("Sensor"),
        },
        "runnable:Sensor:Init": {
            **child,
            "row_id": "runnable:Sensor:Init",
            "events": '[{"type":"init"}]',
            "mapped": "s1 → T10\ns2 → not mapped",
        },
        "runnable:Sensor:Read": {
            **child,
            "row_id": "runnable:Sensor:Read",
            "symbol": "Sensor_Read",
            "events": READ_EVENTS,
            "min_start_interval_s": "0.005",
            "wcet": "400us",
            "wcet_type": "gross",
            "mapped": "s1 → T10\ns2 → T20",
            "description": "One sample.",
        },
        "component:Spare": {
            **group,
            "row_id": "component:Spare",
            "kind": "application",
            "asil_effective": "QM",
            "source_ref": SWC("Spare"),
        },
        IDLE: {
            **child,
            "row_id": IDLE,
            "mapped": "not-in-composition",
        },
        "component:Stub": {
            **group,
            "row_id": "component:Stub",
            "kind": "application",
            "external": "true",
            "asil_effective": "QM",
            "source_ref": SWC("Stub"),
        },
    }
    assert [each["row_id"] for each in table.rows] == list(_facts(table))


def test_the_scheduling_rows(tmp_path: Path) -> None:
    table = build(tmp_path).table(SCHEDULING)
    assert _facts(table) == {
        "task:T10": {
            "row_id": "task:T10",
            "source_ref": "tasks/T10.yaml",
            "period_s": "0.01",
            "priority": "5",
            "partition": "P0",
            "core": "CORE0",
            "wcet": "1200us",
            "description": "The fast task.",
        },
        "entry:T10:s1:Read": {
            "row_id": "entry:T10:s1:Read",
            "position": "1",
            "component": "Sensor",
        },
        "entry:T10:s1:Init": {
            "row_id": "entry:T10:s1:Init",
            "position": "2",
            "component": "Sensor",
        },
        "entry:T10:Logger (not in composition):Log": {
            "row_id": "entry:T10:Logger (not in composition):Log",
            "position": "3",
            "component": "Logger",
        },
        "task:T20": {
            "row_id": "task:T20",
            "source_ref": "tasks/T20.yaml",
            "period_s": "0.02",
            "priority": "3",
            "partition": "P1",
            "core": "CORE1",
        },
        STEP: {
            "row_id": STEP,
            "position": "1",
            "component": "Actuator",
        },
        "entry:T20:s2:Read": {
            "row_id": "entry:T20:s2:Read",
            "position": "2",
            "component": "Sensor",
        },
    }
    assert [each["row_id"] for each in table.rows] == list(_facts(table))


def test_every_row_uuid_is_its_elements_own(tmp_path: Path) -> None:
    held = model()
    tables = build(tmp_path, held)
    components, scheduling = by_id(tables, COMPONENTS), by_id(tables, SCHEDULING)
    assert components["component:Sensor"]["row_uuid"] == _uuid(held, "swc", "Sensor")
    assert components["runnable:Sensor:Init"]["row_uuid"] == _uuid(held, "swc", "Sensor", "runnables", "Init")
    assert scheduling["task:T20"]["row_uuid"] == _uuid(held, "tasks", "T20")
    assert scheduling["entry:T10:Logger (not in composition):Log"]["row_uuid"] == _uuid(
        held, "tasks", "T10", "runnables", "2"
    )
    for table in tables.tables:
        uuids = [each["row_uuid"] for each in table.rows]
        assert all(uuids)
        assert len(set(uuids)) == len(uuids)


def test_every_table_carries_its_columns_in_order_with_the_review_left_open(tmp_path: Path) -> None:
    tables = build(tmp_path)
    assert [table.file for table in tables.tables] == ["components.csv", "scheduling.csv"]
    review_columns = ("verification_method", "comment", "accepted", "accepted_facts_hash", "review_state")
    assert tables.table(SCHEDULING).columns == (
        "row_id",
        "row_uuid",
        "period_s",
        "priority",
        "partition",
        "core",
        "wcet",
        "position",
        "component",
        "description",
        "source_ref",
        "facts_hash",
        *review_columns,
    )
    assert tables.table(SCHEDULING).fact_columns == {
        "task": ("period_s", "priority", "partition", "core", "wcet", "description"),
        "entry": ("position",),
    }
    assert tables.table(COMPONENTS).fact_columns == {
        "component": ("kind", "external", "asil_declared", "asil_effective", "memory", "satisfies", "description"),
        "runnable": (
            "symbol",
            "events",
            "min_start_interval_s",
            "concurrent",
            "wcet",
            "wcet_type",
            "description",
        ),
    }
    for table in tables.tables:
        assert table.revision == 1
        for each in table.rows:
            assert tuple(each) == table.columns
            assert [each[column] for column in TEST_COLUMNS] == ["", "", "", ""]
            assert each["review_state"] == "not-reviewed"


#: Each row kind's identity facts and the columns it fills, written by hand from the manifest's rule.
IDENTITY_FACTS = {
    "component": {"occurrences"},
    "runnable": {"type", "effective_symbol", "mapped"},
    "task": set(),
    "entry": {"task", "target"},
}
BOTH_KINDS = {"row_id", "row_uuid", "facts_hash", *TEST_COLUMNS, "review_state"}
OWN_COLUMNS = {
    "component": {
        "kind",
        "external",
        "asil_declared",
        "asil_effective",
        "memory",
        "satisfies",
        "occurrences",
        "description",
        "source_ref",
    },
    "runnable": {
        "symbol",
        "events",
        "min_start_interval_s",
        "concurrent",
        "wcet",
        "wcet_type",
        "mapped",
        "description",
    },
    "task": {"period_s", "priority", "partition", "core", "wcet", "description", "source_ref"},
    "entry": {"position", "component"},
}


def test_every_row_hashes_its_kinds_identity_facts_and_fills_no_column_of_the_other_kind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hashed: dict[str, set[str]] = {}
    real = tables_for_testing.facts_hash

    def recording(table: str, revision: int, identity: str, facts: Any, identity_facts: Any) -> str:
        hashed[identity] = set(identity_facts)
        return real(table, revision, identity, facts, identity_facts)

    monkeypatch.setattr(tables_for_testing, "facts_hash", recording)
    tables = build(tmp_path)
    for table in tables.tables:
        for each in table.rows:
            kind = row_kind_of(each["row_id"])
            assert hashed[each["row_uuid"]] == IDENTITY_FACTS[kind], each["row_id"]
            filled = {column for column, value in each.items() if value} - BOTH_KINDS
            assert filled <= OWN_COLUMNS[kind], (each["row_id"], filled - OWN_COLUMNS[kind])


def test_the_hash_ignores_the_declaring_file(tmp_path: Path) -> None:
    held = model()
    before = build(tmp_path / "a", held)
    after = build(tmp_path / "b", held, groups={"Sensor": "sensors"})
    assert row(after, COMPONENTS, "component:Sensor")["source_ref"] == "swc/sensors/Sensor.yaml"
    assert row(before, COMPONENTS, "component:Sensor")["source_ref"] != "swc/sensors/Sensor.yaml"
    assert [each["facts_hash"] for each in after.table(COMPONENTS).rows] == [
        each["facts_hash"] for each in before.table(COMPONENTS).rows
    ]


def test_the_order_of_a_yaml_list_moves_no_component_row(tmp_path: Path) -> None:
    held = model()
    base = build(tmp_path / "a", held)
    held["swc"]["Sensor"]["runnables"].reverse()
    held["compositions"]["Root"]["members"].reverse()
    reordered = build(tmp_path / "b", held)
    assert base.table(COMPONENTS).rows == reordered.table(COMPONENTS).rows


def test_an_undefined_walk_places_nothing_and_refuses_every_entry(tmp_path: Path) -> None:
    held = model()
    held["compositions"]["Sub"]["root"] = True
    tables = build(tmp_path, held)
    assert {
        each["occurrences"] for each in tables.table(COMPONENTS).rows if row_kind_of(each["row_id"]) == "component"
    } == {""}
    entries = [each["row_id"] for each in tables.table(SCHEDULING).rows if row_kind_of(each["row_id"]) == "entry"]
    # Every entry is refused, so each row is named by its selector as written, never by a resolved occurrence.
    assert entries == [
        f"entry:{name}:{entry.get('instance') or entry['swc']}:{entry['runnable']}"
        for name, task in sorted(held["tasks"].items())
        for entry in task["runnables"]
    ]


def test_more_occurrences_than_the_walk_keeps_paths_for_are_all_listed(tmp_path: Path) -> None:
    held = model()
    held["compositions"]["Root"]["members"] += [
        minted({"name": f"x{index:02d}", "type": "Stub"}) for index in range(70)
    ]
    stub = row(build(tmp_path, held), COMPONENTS, "component:Stub")
    assert stub["occurrences"] == "\n".join(f"x{index:02d}" for index in range(70))


def test_a_swc_entry_naming_a_type_with_one_occurrence_maps_that_occurrence(tmp_path: Path) -> None:
    held = model()
    held["compositions"]["Root"]["members"].pop()  # sub2: Actuator now has one occurrence
    entry = held["tasks"]["T20"]["runnables"][0]
    held["tasks"]["T20"]["runnables"][0] = {"swc": "Actuator", "runnable": "Step", "uuid": entry["uuid"]}
    tables = build(tmp_path, held)
    assert row(tables, COMPONENTS, "runnable:Actuator:Step")["mapped"] == "sub/act → T20"
    assert row(tables, SCHEDULING, STEP)["component"] == "Actuator"


def test_an_operation_event_and_a_task_on_a_partition_with_no_core(tmp_path: Path) -> None:
    held = model()
    held["swc"]["Spare"]["runnables"][0]["events"] = [{"type": "operation", "port": "pSrv", "operation": "Get"}]
    held["tasks"]["T30"] = {"name": "T30", "period": 0.1, "priority": 1, "partition": "P9", "uuid": "t30"}
    held["tasks"]["T30"]["runnables"] = [{"swc": "Spare", "runnable": "Idle", "uuid": "t30-1"}]
    tables = build(tmp_path, held)
    idle = row(tables, COMPONENTS, IDLE)
    assert (idle["events"], idle["mapped"]) == (
        '[{"operation":"Get","port":"pSrv","type":"operation"}]',
        "not-in-composition → T30",
    )
    t30 = row(tables, SCHEDULING, "task:T30")
    assert (t30["partition"], t30["core"], t30["period_s"], t30["wcet"]) == ("P9", "", "0.1", "")


def test_a_call_returned_event_holds_its_pair_and_a_stated_result(tmp_path: Path) -> None:
    """A `call_returned` event holds its port, operation and result's stated name; an unstated one is left out."""
    held = model()
    held["swc"]["Spare"]["runnables"][0]["events"] = [
        {"type": "call_returned", "port": "rSrv", "operation": "Get"},
        {"type": "call_returned", "port": "rSrv", "operation": "Put", "result": "R_Put", "name": "OnPut"},
    ]
    assert row(build(tmp_path, held), COMPONENTS, IDLE)["events"] == (
        '[{"operation":"Get","port":"rSrv","type":"call_returned"},'
        '{"name":"OnPut","operation":"Put","port":"rSrv","result":"R_Put","type":"call_returned"}]'
    )


def test_a_task_entry_the_resolver_refuses_is_a_row_with_no_occurrence(tmp_path: Path) -> None:
    held = model()
    held["tasks"]["T20"]["runnables"].append({"instance": "nowhere", "runnable": "Init", "uuid": "e-nowhere"})
    held["tasks"]["T20"]["runnables"].append({"swc": "Sensor", "runnable": "Init", "uuid": "e-ambiguous"})
    tables = build(tmp_path, held)
    # Named by the selector as written: no occurrence path stands in either row id.
    assert row(tables, SCHEDULING, "entry:T20:nowhere:Init")["row_uuid"] == "e-nowhere"
    assert row(tables, SCHEDULING, "entry:T20:Sensor:Init")["row_uuid"] == "e-ambiguous"
    assert row(tables, COMPONENTS, "runnable:Sensor:Init")["mapped"] == "s1 → T10\ns2 → not mapped"


def test_a_runnable_named_by_two_tasks_keeps_the_first_in_task_listing_order(tmp_path: Path) -> None:
    held = model()
    held["tasks"]["T05"] = {"name": "T05", "period": 0.005, "priority": 9, "partition": "P1", "uuid": "t05"}
    held["tasks"]["T05"]["runnables"] = [{"instance": "s1", "runnable": "Read", "uuid": "t05-1"}]
    assert row(build(tmp_path, held), COMPONENTS, "runnable:Sensor:Read")["mapped"] == "s1 → T05\ns2 → T20"


# ---------------------------------------------------------------------------
# Multi-line cells, and the bytes
# ---------------------------------------------------------------------------


def test_multi_line_cells_are_quoted_line_breaks_read_back_by_csv_and_the_reader(tmp_path: Path) -> None:
    tables = build(tmp_path / "m")
    sensor = row(tables, COMPONENTS, "component:Sensor")
    hand_back(tmp_path / "ann", tables, {(COMPONENTS, "component:Sensor"): {"comment": "line one\nline two"}})
    text = (tmp_path / "ann" / "components.csv").read_bytes().decode("utf-8")
    assert f'"{sensor["row_uuid"]}","application","false"' in text
    assert '"s1\ns2"' in text
    records = list(csv.DictReader(io.StringIO(text, newline="")))
    assert len(records) == len(tables.table(COMPONENTS).rows)
    read_back = {record["row_id"]: record for record in records}
    assert read_back["component:Sensor"]["occurrences"] == "s1\ns2"
    assert read_back["runnable:Sensor:Read"]["mapped"] == "s1 → T10\ns2 → T20"
    scheduling = (tmp_path / "ann" / "scheduling.csv").read_bytes().decode("utf-8")
    assert "task:T10" in {record["row_id"] for record in csv.DictReader(io.StringIO(scheduling, newline=""))}
    annotations = read_annotations(tmp_path / "ann")
    assert annotations.by_uuid[(COMPONENTS, sensor["row_uuid"])].comment == "line one\nline two"


def test_line_ends_inside_a_description_and_a_comment_round_trip(tmp_path: Path) -> None:
    endings = {"Init": "a\rb", "Read": "a\nb", "Step": "a\r\nb"}
    held = model()
    for runnable in held["swc"]["Sensor"]["runnables"]:
        runnable["description"] = endings[runnable["name"]]
    held["swc"]["Actuator"]["runnables"][0]["description"] = endings["Step"]
    tables = build(tmp_path / "m", held)
    ids = {"Init": "runnable:Sensor:Init", "Read": "runnable:Sensor:Read", "Step": "runnable:Actuator:Step"}
    comments = {ids["Init"]: "c\rd", ids["Read"]: "c\nd", ids["Step"]: "c\r\nd"}
    hand_back(tmp_path / "ann", tables, {(COMPONENTS, row_id): {"comment": text} for row_id, text in comments.items()})
    data = (tmp_path / "ann" / "components.csv").read_bytes()
    records = list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))
    assert len(records) == 1 + len(tables.table(COMPONENTS).rows)
    read_back = {record[0]: dict(zip(records[0], record, strict=True)) for record in records[1:]}
    for runnable, row_id in ids.items():
        assert read_back[row_id]["description"] == endings[runnable]
    annotations = read_annotations(tmp_path / "ann")
    for row_id, text in comments.items():
        assert annotations.by_uuid[(COMPONENTS, row(tables, COMPONENTS, row_id)["row_uuid"])].comment == text


def test_the_same_model_and_annotations_give_the_same_bytes(tmp_path: Path) -> None:
    held = model()
    root = write(tmp_path / "m", copy.deepcopy(held))
    tables = build_test_tables(root, "p")
    hand_back(tmp_path / "ann", tables, {(COMPONENTS, IDLE): {"comment": "c", "accepted": "yes"}})
    first = tables_for_testing.bundle_files(build_test_tables(root, "p", read_annotations(tmp_path / "ann")))
    again = build_test_tables(write(tmp_path / "m2", held), "p", read_annotations(tmp_path / "ann"))
    assert tables_for_testing.bundle_files(again)[1:] == first[1:]
    assert first == tables_for_testing.bundle_files(build_test_tables(root, "p", read_annotations(tmp_path / "ann")))


# ---------------------------------------------------------------------------
# The hash and the digest against hand-computed literals
# ---------------------------------------------------------------------------

#: sha256 of '{"facts":{"kind":"application","runnables":"0"},"identity":"u-1",
#: "identity_facts":{"occurrences":[]},"revision":1,"table":"components"}', first 16 digits
LITERAL_FACTS = {"kind": "application", "runnables": "0"}
LITERAL_HASH = "cc60c9b1d3ec0f73"


def test_the_facts_hash_against_a_literal() -> None:
    assert facts_hash(COMPONENTS, 1, "u-1", LITERAL_FACTS, {"occurrences": []}) == LITERAL_HASH


def test_a_renamed_column_a_raised_revision_or_an_identity_fact_moves_the_hash() -> None:
    renamed = {"kind": "application", "runnable_count": "0"}
    assert facts_hash(COMPONENTS, 1, "u-1", renamed, {"occurrences": []}) != LITERAL_HASH
    assert facts_hash(COMPONENTS, 2, "u-1", LITERAL_FACTS, {"occurrences": []}) != LITERAL_HASH
    assert facts_hash(COMPONENTS, 1, "u-1", LITERAL_FACTS, {"occurrences": [["m"]]}) != LITERAL_HASH
    assert facts_hash(COMPONENTS, 1, "u-2", LITERAL_FACTS, {"occurrences": []}) != LITERAL_HASH


def test_a_real_rows_hash_against_a_literal(tmp_path: Path, fixed_uuids: list[str]) -> None:
    # sha256 of '{"facts":{"asil_declared":"","asil_effective":"QM","description":"","external":"true",
    # "kind":"application","memory":"{}","satisfies":"[]"},
    # "identity":"00000000-0000-4000-8000-000000000010","identity_facts":{"occurrences":[]},
    # "revision":1,
    # "table":"components"}', first 16 digits; Stub's is the tenth UUID the model mints
    stub = row(build(tmp_path), COMPONENTS, "component:Stub")
    assert stub["row_uuid"] == "00000000-0000-4000-8000-000000000010"
    assert stub["facts_hash"] == "88567e9aa87d8bbe"


def test_the_facts_digest_against_a_literal() -> None:
    def digest_row(row_uuid: str, digest: str) -> dict[str, str]:
        return {"row_id": "ignored", "row_uuid": row_uuid, "facts_hash": digest}

    tables = [
        Table(name=COMPONENTS, revision=1, rows=(digest_row("u-a", "0123456789abcdef"),)),
        Table(
            name=SCHEDULING,
            revision=2,
            rows=(digest_row("u-t", "fedcba9876543210"), digest_row("u-e", "00000000ffffffff")),
        ),
    ]
    # sha256 of '[["components",1,[["u-a","0123456789abcdef"]]],
    # ["scheduling",2,[["u-t","fedcba9876543210"],["u-e","00000000ffffffff"]]]]'
    assert facts_digest(tables) == "4176f84bb7f9ec3cb4d34b67e3d8dbf2ba6b671e51b433b57acc0efcbdf6b513"


def test_two_builds_of_one_model_agree(tmp_path: Path) -> None:
    held = model()
    first = build(tmp_path / "a", held)
    second = build(tmp_path / "b", held)
    assert first == second
    assert facts_digest(first.tables) == facts_digest(second.tables)


def test_on_a_view_the_tables_are_the_roots_and_a_second_build_reads_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write(tmp_path, model())
    expected = build_test_tables(root, "p")
    view = ModelView(root)
    calls = count_view_reads(monkeypatch)
    assert build_test_tables(view, "p") == expected
    assert calls["read_swc_model"] == 1, "the patch is the one the view reaches"
    calls.clear()
    assert build_test_tables(view, "p") == expected
    assert calls == {}


def test_a_missing_model_root_is_refused_by_the_build_and_by_the_command(tmp_path: Path) -> None:
    """``build_test_tables`` refuses a missing root as every reader does; the command's gate refused it already."""
    with pytest.raises(ModelRootNotFoundError) as built:
        build_test_tables(str(tmp_path / "absent"), "p")
    assert str(tmp_path) not in str(built.value), "the refusal names where the project is stored"

    project = tmp_path / "project"
    shutil.copytree(EXAMPLE, project, ignore=shutil.ignore_patterns("dist", "views"))
    shutil.rmtree(project / "model")
    with pytest.raises(ModelRootNotFoundError) as generated:
        generate_test_tables(require_project(str(project / "swcraft.yaml")))
    assert str(generated.value) == str(built.value)
    assert not (project / "dist" / "test-tables").exists()


@pytest.mark.parametrize("name", [COMPONENTS, SCHEDULING])
def test_every_row_id_is_unique(tmp_path: Path, name: str) -> None:
    ids = [each["row_id"] for each in build(tmp_path).table(name).rows]
    assert len(ids) == len(set(ids))


#: The calls that read a file, by the name or attribute called: the builtin, ``io``'s and ``os``'s
#: openers, ``Path``'s readers and a file object's ``read``.
_FILE_READS = frozenset({"open", "fdopen", "read", "readlines", "read_text", "read_bytes"})


def test_the_module_reads_no_file_by_itself() -> None:
    """The model is read through the model view only; the one file read is the annotations reader's.

    An AST scan of the module: every call whose callee's name or attribute is a
    file read (:data:`_FILE_READS`), and every import of ``io``, ``os`` or
    ``builtins`` that names one of them under any alias. What it does not reach:
    a read through ``getattr``, a name bound by assignment, or a helper of
    another module that reads on the module's behalf (the model view and
    ``write_report_files`` are such helpers, by design).
    """
    tree = ast.parse(Path(tables_for_testing.__file__).read_text(encoding="utf-8"))
    called = [
        node.func.id if isinstance(node.func, ast.Name) else node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name | ast.Attribute)
    ]
    assert [name for name in called if name in _FILE_READS] == ["read_bytes"]
    imported = [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module in ("io", "os", "builtins")
        for alias in node.names
    ]
    assert imported == []


# ---------------------------------------------------------------------------
# The reader: refusals and leniencies
# ---------------------------------------------------------------------------


def test_a_missing_directory_is_refused(tmp_path: Path) -> None:
    assert "does not exist" in _refused(tmp_path / "absent")


def test_the_orphan_file_needs_a_table_column(tmp_path: Path) -> None:
    put(tmp_path, "orphaned-annotations.csv", "row_id,comment\nx,y\n")
    assert "the header has no 'table' column" in _refused(tmp_path)


def test_a_header_naming_a_column_twice_is_refused(tmp_path: Path) -> None:
    put(tmp_path, "components.csv", "row_uuid,comment,comment\nu1,x,y\n")
    assert _refused(tmp_path) == (
        f"{tmp_path / 'components.csv'}: line 1, column 3: the header names the column 'comment' twice"
        " (first in column 2)"
    )


@pytest.mark.parametrize("value", ["TRUE", "x", "accepted", "y"])
def test_an_accepted_value_outside_yes_no_empty_is_refused(tmp_path: Path, value: str) -> None:
    put(tmp_path, "components.csv", f"row_uuid,accepted\nu1,{value}\n")
    assert _refused(tmp_path) == (
        f"{tmp_path / 'components.csv'}: line 2, column 2: accepted is '{value}'; write yes, no or leave it empty"
    )


def test_a_file_that_is_not_utf8_is_refused_at_its_line_and_column(tmp_path: Path) -> None:
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "scheduling.csv").write_bytes(b"row_uuid,comment\nu-123456789,caf\xe9\n")
    assert _refused(tmp_path) == f"{tmp_path / 'scheduling.csv'}: line 2, column 16: the file is not UTF-8 text"


def test_a_byte_order_mark_does_not_shift_the_line_and_column_of_a_non_utf8_byte(tmp_path: Path) -> None:
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "scheduling.csv").write_bytes(b"\xef\xbb\xbfrow_uuid,comment\nu-123456789,caf\xe9\n")
    assert _refused(tmp_path) == f"{tmp_path / 'scheduling.csv'}: line 2, column 16: the file is not UTF-8 text"


def test_an_orphan_naming_no_table_is_refused(tmp_path: Path) -> None:
    put(tmp_path, "orphaned-annotations.csv", "table,row_id,comment\nsr-elements,x,y\n")
    assert _refused(tmp_path) == (
        f"{tmp_path / 'orphaned-annotations.csv'}: line 2, column 1: 'sr-elements' names no table (one of "
        "components, scheduling, component-placement, runnable-scheduling)"
    )


def test_one_row_uuid_in_a_table_file_and_in_the_orphan_file_is_refused_naming_both(tmp_path: Path) -> None:
    put(tmp_path, "components.csv", "row_uuid,comment\nu1,x\n")
    put(tmp_path, "orphaned-annotations.csv", "table,row_id,row_uuid,comment\ncomponents,component:B,u1,y\n")
    message = _refused(tmp_path)
    assert "the row_uuid 'u1' of components is annotated twice" in message
    assert str(tmp_path / "components.csv") in message
    assert str(tmp_path / "orphaned-annotations.csv") in message


def test_a_bom_crlf_records_spaces_and_trailing_empty_rows_are_read(tmp_path: Path) -> None:
    text = "﻿row_uuid , accepted,comment\r\nu1,  Yes ,ok\r\nu2,NO,\r\n,,\r\n , ,\r\n"
    put(tmp_path, "components.csv", text)
    annotations = read_annotations(tmp_path)
    assert sorted(annotations.by_uuid) == [(COMPONENTS, "u1"), (COMPONENTS, "u2")]
    first = annotations.by_uuid[(COMPONENTS, "u1")]
    assert (first.accepted, first.comment, first.pin, first.line, first.row_id) == ("yes", "ok", None, 2, "")
    assert annotations.by_uuid[(COMPONENTS, "u2")].accepted == "no"


def test_unknown_files_are_listed_and_not_read(tmp_path: Path) -> None:
    put(tmp_path, "notes.txt", "\xff not even csv")
    put(tmp_path, "readme.json", "{}")
    put(tmp_path, "components.csv", "row_uuid\n")
    annotations = read_annotations(tmp_path)
    assert annotations.unknown_files == ("notes.txt", "readme.json")
    assert (annotations.by_uuid, annotations.retained) == ({}, ())


def test_a_handed_back_manifest_is_expected_and_not_read(tmp_path: Path) -> None:
    put(tmp_path, "manifest.json", "\xff not even json")
    put(tmp_path, "components.csv", "row_uuid\n")
    annotations = read_annotations(tmp_path)
    assert annotations.unknown_files == ()
    assert annotations.by_uuid == {}


def test_a_row_whose_four_test_cells_are_empty_is_no_annotation(tmp_path: Path) -> None:
    put(
        tmp_path,
        "components.csv",
        "row_uuid,component,verification_method,comment,accepted,accepted_facts_hash,facts_hash\n"
        "u1,A,, , ,,0123456789abcdef\n"
        ",B,,,,,0123456789abcdef\n"
        "u3,C,,seen,,,0123456789abcdef\n",
    )
    put(tmp_path, "orphaned-annotations.csv", "table,row_id,comment\ncomponents,component:C,\n")
    annotations = read_annotations(tmp_path)
    assert (sorted(annotations.by_uuid), annotations.retained) == ([(COMPONENTS, "u3")], ())


def test_a_field_past_the_default_csv_limit_reads(tmp_path: Path) -> None:
    long = "w" * 200_000
    held = model()
    held["swc"]["Spare"]["runnables"][0]["description"] = long
    tables = build(tmp_path / "m", held)
    hand_back(tmp_path / "ann", tables, {(COMPONENTS, IDLE): {"comment": long}})
    before = csv.field_size_limit()
    annotations = read_annotations(tmp_path / "ann")
    assert annotations.by_uuid[(COMPONENTS, row(tables, COMPONENTS, IDLE)["row_uuid"])].comment == long
    assert csv.field_size_limit() == before, "the process-wide limit is put back"


def test_the_csv_limit_is_put_back_after_a_refused_file(tmp_path: Path) -> None:
    put(tmp_path, "components.csv", 'row_uuid,comment\nu1,"open\n')
    before = csv.field_size_limit()
    assert "not a readable CSV record" in _refused(tmp_path)
    assert csv.field_size_limit() == before


# ---------------------------------------------------------------------------
# The join, the pin and the review state: one model root, built again with the annotations
# ---------------------------------------------------------------------------


def _round(tmp_path: Path, edits: dict[tuple[str, str], dict[str, str]]) -> tuple[TestTables, TestTables]:
    """The tables, and the tables rebuilt over the same root with *edits* handed back on them."""
    root = write(tmp_path / "m", model())
    tables = build_test_tables(root, "p")
    hand_back(tmp_path / "ann", tables, edits)
    return tables, build_test_tables(root, "p", read_annotations(tmp_path / "ann"))


def test_a_comment_alone_stays_not_reviewed(tmp_path: Path) -> None:
    _, joined = _round(tmp_path, {(COMPONENTS, IDLE): {"comment": "looked at it"}})
    assert review(joined, COMPONENTS, IDLE) == ("", "looked at it", "", "", "not-reviewed")


def test_an_acceptance_of_the_facts_in_view_is_accepted_and_pinned(tmp_path: Path) -> None:
    tables, joined = _round(tmp_path, {(COMPONENTS, IDLE): {"accepted": "Yes"}, (SCHEDULING, STEP): {"accepted": "no"}})
    assert review(joined, COMPONENTS, IDLE) == ("", "", "yes", row(tables, COMPONENTS, IDLE)["facts_hash"], "accepted")
    assert review(joined, SCHEDULING, STEP) == ("", "", "no", row(tables, SCHEDULING, STEP)["facts_hash"], "rejected")


def _slim(tmp_path: Path, text: str) -> tuple[str, TestTables]:
    """The root of the model, and its tables joined to a slim ``components.csv`` of *text* (``{idle}``: its UUID)."""
    root = write(tmp_path / "m", model())
    idle = row(build_test_tables(root, "p"), COMPONENTS, IDLE)["row_uuid"]
    put(tmp_path / "ann", "components.csv", text.format(idle=idle))
    return root, build_test_tables(root, "p", read_annotations(tmp_path / "ann"))


def test_a_slim_file_of_the_test_sides_own_columns_reads(tmp_path: Path) -> None:
    _, joined = _slim(tmp_path, "row_uuid,verification_method,their_own\n{idle},HIL,kept out\n")
    assert review(joined, COMPONENTS, IDLE) == ("HIL", "", "", "", "not-reviewed")


def test_an_acceptance_with_no_pin_is_stale_and_written_none(tmp_path: Path) -> None:
    _, joined = _slim(tmp_path, "row_uuid,accepted\n{idle},yes\n")
    assert review(joined, COMPONENTS, IDLE) == ("", "", "yes", NO_PIN, "stale")


def test_that_stale_file_handed_back_unedited_stays_stale_and_clearing_the_pin_re_accepts(tmp_path: Path) -> None:
    """A stale row's own current facts_hash never becomes its pin when the file is handed back."""
    root, first = _slim(tmp_path, "row_uuid,accepted\n{idle},yes\n")
    hand_back(tmp_path / "back", first)
    second = build_test_tables(root, "p", read_annotations(tmp_path / "back"))
    assert review(second, COMPONENTS, IDLE) == ("", "", "yes", NO_PIN, "stale")
    hand_back(tmp_path / "cleared", second, {(COMPONENTS, IDLE): {"accepted_facts_hash": ""}})
    third = build_test_tables(root, "p", read_annotations(tmp_path / "cleared"))
    assert review(third, COMPONENTS, IDLE) == ("", "", "yes", row(third, COMPONENTS, IDLE)["facts_hash"], "accepted")


def test_a_stale_row_keeps_accepted_as_written(tmp_path: Path) -> None:
    _, joined = _round(tmp_path, {(SCHEDULING, STEP): {"accepted": "no", "accepted_facts_hash": "0" * 16}})
    assert review(joined, SCHEDULING, STEP) == ("", "", "no", "0" * 16, "stale")


def test_spaces_around_a_pin_are_stripped_and_a_cell_of_spaces_is_empty(tmp_path: Path) -> None:
    root = write(tmp_path / "m", model())
    tables = build_test_tables(root, "p")
    current, step = row(tables, COMPONENTS, IDLE)["facts_hash"], row(tables, SCHEDULING, STEP)["facts_hash"]
    hand_back(
        tmp_path / "ann",
        tables,
        {
            (COMPONENTS, IDLE): {"accepted": "yes", "accepted_facts_hash": f"  {current} "},
            (SCHEDULING, STEP): {"accepted": "yes", "accepted_facts_hash": " ", "facts_hash": f" {step}"},
        },
    )
    joined = build_test_tables(root, "p", read_annotations(tmp_path / "ann"))
    assert review(joined, COMPONENTS, IDLE) == ("", "", "yes", current, "accepted")
    assert review(joined, SCHEDULING, STEP) == ("", "", "yes", step, "accepted")


def test_a_pin_without_an_acceptance_is_ignored_and_written_empty(tmp_path: Path) -> None:
    _, joined = _round(tmp_path, {(SCHEDULING, STEP): {"accepted_facts_hash": "0" * 16, "comment": "c"}})
    assert review(joined, SCHEDULING, STEP) == ("", "c", "", "", "not-reviewed")


def test_an_annotation_changes_no_fact_and_no_hash(tmp_path: Path) -> None:
    tables, joined = _round(tmp_path, {(COMPONENTS, "component:Spare"): {"accepted": "yes", "comment": "c"}})
    assert facts_digest(joined.tables) == facts_digest(tables.tables)
    assert review(joined, COMPONENTS, "component:Spare")[-1] == "accepted"


def test_a_row_uuid_is_read_verbatim_so_a_padded_one_and_one_of_another_element_are_orphans(tmp_path: Path) -> None:
    _, joined = _slim(tmp_path, "row_id,row_uuid,comment\nrunnable:Spare:Idle,  {idle}\t,spaced\nx,elsewhere,o\n")
    idle = row(joined, COMPONENTS, IDLE)
    assert idle["comment"] == ""
    assert [(orphan["row_id"], orphan["row_uuid"], orphan["comment"]) for orphan in joined.orphans] == [
        (IDLE, f"  {idle['row_uuid']}\t", "spaced"),
        ("x", "elsewhere", "o"),
    ]


def test_a_model_uuid_holding_spaces_round_trips_and_differs_from_its_trimmed_form(tmp_path: Path) -> None:
    """The model admits a UUID with spaces: its annotation rejoins its row, and the trimmed UUID is another row's."""
    held = model()
    held["swc"]["Spare"]["runnables"][0]["uuid"] = " x "
    held["swc"]["Logger"]["runnables"][0]["uuid"] = "x"
    tables = build(tmp_path / "m", held)
    padded = next(each for each in tables.table(COMPONENTS).rows if each["row_uuid"] == " x ")
    trimmed = next(each for each in tables.table(COMPONENTS).rows if each["row_uuid"] == "x")
    hand_back(
        tmp_path / "ann",
        tables,
        {(COMPONENTS, padded["row_id"]): {"accepted": "yes"}, (COMPONENTS, trimmed["row_id"]): {"comment": "t"}},
    )
    joined = build(tmp_path / "m2", held, annotations=read_annotations(tmp_path / "ann"))
    assert review(joined, COMPONENTS, padded["row_id"]) == ("", "", "yes", padded["facts_hash"], "accepted")
    assert review(joined, COMPONENTS, trimmed["row_id"]) == ("", "t", "", "", "not-reviewed")
    assert joined.orphans == ()


def test_the_row_id_a_team_file_states_joins_nothing(tmp_path: Path) -> None:
    """A row_id naming a row whose UUID the file does not state joins nothing: the join is by row_uuid alone."""
    _, joined = _slim(tmp_path, "row_id,row_uuid,comment\nrunnable:Spare:Idle,other,by name\n")
    assert row(joined, COMPONENTS, IDLE)["comment"] == ""
    assert [orphan["comment"] for orphan in joined.orphans] == ["by name"]


# ---------------------------------------------------------------------------
# The orphans, and the regeneration story
# ---------------------------------------------------------------------------


def test_an_orphan_survives_every_hand_back_and_rejoins_its_restored_row(tmp_path: Path) -> None:
    held = model()
    tables = build(tmp_path / "m0", held)
    idle = row(tables, COMPONENTS, IDLE)
    hand_back(tmp_path / "h0", tables, {(COMPONENTS, IDLE): {"accepted": "yes", "comment": "seen"}})

    removed = copy.deepcopy(held)
    removed["swc"]["Spare"]["runnables"] = []
    first = build(tmp_path / "m1", removed, annotations=read_annotations(tmp_path / "h0"))
    assert IDLE not in by_id(first, COMPONENTS)
    assert first.orphans == (
        {
            "table": COMPONENTS,
            "row_id": IDLE,
            "row_uuid": idle["row_uuid"],
            "verification_method": "",
            "comment": "seen",
            "accepted": "yes",
            "accepted_facts_hash": idle["facts_hash"],
        },
    )

    hand_back(tmp_path / "h1", first)
    second = build(tmp_path / "m2", removed, annotations=read_annotations(tmp_path / "h1"))
    assert second.orphans == first.orphans

    hand_back(tmp_path / "h2", second)
    restored = build(tmp_path / "m3", held, annotations=read_annotations(tmp_path / "h2"))
    assert restored.orphans == ()
    assert review(restored, COMPONENTS, IDLE) == ("", "seen", "yes", idle["facts_hash"], "accepted")


def test_a_whole_bundle_handed_back_orphans_only_the_annotated_rows(tmp_path: Path) -> None:
    held = model()
    tables = build(tmp_path / "m0", held)
    hand_back(tmp_path / "h0", tables)
    removed = copy.deepcopy(held)
    removed["swc"]["Spare"]["runnables"] = []
    assert build(tmp_path / "m1", removed, annotations=read_annotations(tmp_path / "h0")).orphans == ()

    hand_back(tmp_path / "h1", tables, {(COMPONENTS, "runnable:Logger:Log"): {"comment": "check"}})
    removed["swc"]["Logger"]["runnables"] = []
    removed["tasks"]["T10"]["runnables"].pop()
    orphans = build(tmp_path / "m2", removed, annotations=read_annotations(tmp_path / "h1")).orphans
    assert [(orphan["row_id"], orphan["comment"]) for orphan in orphans] == [("runnable:Logger:Log", "check")]


def test_an_orphan_with_no_pin_is_carried_with_the_sentinel(tmp_path: Path) -> None:
    put(tmp_path / "ann", "components.csv", "row_id,row_uuid,accepted\ncomponent:Gone,u-gone,yes\n")
    tables = build(tmp_path / "m", annotations=read_annotations(tmp_path / "ann"))
    assert orphans_csv(tables.orphans) == (
        '"table","row_id","row_uuid","verification_method","comment","accepted","accepted_facts_hash"\n'
        '"components","component:Gone","u-gone","","","yes","none"\n'
    )


def test_the_regeneration_story(tmp_path: Path) -> None:
    """The test side's review survives a regeneration, and a stale row is flagged."""
    held = model()
    tables = build(tmp_path / "m0", held)
    annotations_dir = tmp_path / "test-side"
    log = "entry:T10:Logger (not in composition):Log"
    hand_back(
        annotations_dir,
        tables,
        {
            (SCHEDULING, log): {"accepted": "yes", "verification_method": "HIL"},  # will move task
            (SCHEDULING, "entry:T10:s1:Read"): {"accepted": "yes"},  # untouched
            (SCHEDULING, "task:T20"): {"accepted": "no", "comment": "budget too tight"},  # period changes
            (COMPONENTS, "component:Sensor"): {"comment": "check on target"},  # commented only
            (COMPONENTS, IDLE): {"accepted": "yes", "comment": "idle loop"},  # will be removed
        },
    )
    before = bytes_of(annotations_dir)

    changed = copy.deepcopy(held)
    changed["tasks"]["T20"]["runnables"].append(changed["tasks"]["T10"]["runnables"].pop())
    changed["tasks"]["T20"]["period"] = 0.025
    changed["swc"]["Spare"]["runnables"] = []
    regenerated = build(tmp_path / "m1", changed, annotations=read_annotations(annotations_dir))

    moved_log = "entry:T20:Logger (not in composition):Log"
    assert review(regenerated, SCHEDULING, moved_log) == (
        "HIL",
        "",
        "yes",
        row(tables, SCHEDULING, log)["facts_hash"],
        "stale",
    )
    t20_pin = row(tables, SCHEDULING, "task:T20")["facts_hash"]
    assert review(regenerated, SCHEDULING, "task:T20") == ("", "budget too tight", "no", t20_pin, "stale")
    read_pin = row(tables, SCHEDULING, "entry:T10:s1:Read")["facts_hash"]
    assert review(regenerated, SCHEDULING, "entry:T10:s1:Read") == ("", "", "yes", read_pin, "accepted")
    assert review(regenerated, COMPONENTS, "component:Sensor") == ("", "check on target", "", "", "not-reviewed")
    assert [(orphan["row_id"], orphan["comment"]) for orphan in regenerated.orphans] == [(IDLE, "idle loop")]
    assert bytes_of(annotations_dir) == before


# ---------------------------------------------------------------------------
# Where the annotations directory may lie
# ---------------------------------------------------------------------------


def _layout(tmp_path: Path) -> tuple[Path, dict[str, Path]]:
    project = tmp_path / "project"
    roots = {"model_root": project / "model", "dist_root": project / "dist", "views_root": project / "views"}
    for root in roots.values():
        root.mkdir(parents=True)
    return roots["dist_root"] / "test-tables", roots


@pytest.mark.parametrize(
    ("relative", "reason"),
    [
        ("project/dist/test-tables", "overlaps the test tables' output directory"),
        ("project/dist/test-tables/ann", "overlaps the test tables' output directory"),
        ("project/dist", "overlaps the test tables' output directory"),
        ("project", "overlaps the test tables' output directory"),
        ("project/dist/other", "lies inside dist_root"),
        ("project/model", "lies inside model_root"),
        ("project/model/notes", "lies inside model_root"),
        ("project/views/ann", "lies inside views_root"),
    ],
)
def test_an_annotations_directory_in_a_refused_place_is_refused(tmp_path: Path, relative: str, reason: str) -> None:
    output, roots = _layout(tmp_path)
    refusal = annotations_location_refusal(tmp_path / relative, output_directory=output, roots=roots)
    assert refusal == f"the annotations directory {reason}"


def test_an_annotations_directory_beside_the_project_is_accepted(tmp_path: Path) -> None:
    output, roots = _layout(tmp_path)
    for relative in ("project/test-side", "elsewhere", "project/dist-test"):
        assert annotations_location_refusal(tmp_path / relative, output_directory=output, roots=roots) is None


@pytest.mark.parametrize(
    ("relative", "reason"),
    [
        ("project/DIST/Test-Tables", "overlaps the test tables' output directory"),
        ("project/Dist/review", "lies inside dist_root"),
        ("project/MODEL/notes", "lies inside model_root"),
        ("project/Views", "lies inside views_root"),
    ],
)
def test_another_case_of_a_refused_place_is_refused(tmp_path: Path, relative: str, reason: str) -> None:
    """Compared case-insensitively on every platform: on APFS and NTFS ``Dist`` is ``dist``."""
    output, roots = _layout(tmp_path)
    refusal = annotations_location_refusal(tmp_path / relative, output_directory=output, roots=roots)
    assert refusal == f"the annotations directory {reason}"


def test_a_link_is_judged_by_where_it_points(tmp_path: Path) -> None:
    output, roots = _layout(tmp_path)
    link = tmp_path / "test-side"
    symlink_or_skip(link, roots["model_root"])
    assert annotations_location_refusal(link, output_directory=output, roots=roots) == (
        "the annotations directory lies inside model_root"
    )
