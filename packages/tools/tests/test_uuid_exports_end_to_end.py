"""The exports for testing keyed by UUID, end to end: the test tables with their annotations, and the Sphinx-Needs ids.

One model is committed through the editing engine, its UUIDs minted under ``fixed_uuids``. Both exports are written
by ``swcraft generate`` in process and UUIDs are given by ``swcraft uuid assign``; a rename is one engine change set
that renames the component, its port, its runnable and its occurrence and updates every site naming them. The
annotation files are written by hand, as a test side writes them, copying each row's ``row_uuid`` and ``facts_hash``
from the generated tables; a UUID stripped or duplicated is a hand edit of the file, as a user would make it.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from engine_model import (
    application_component,
    commit,
    commit_on_scaffold,
    create,
    float32_types,
    layer_of,
    partition_operations,
    read,
    remove,
    requirement,
    root_member,
    sender_receiver,
    stored_path,
    timed_runnable,
)
from fixed_uuids import without_uuids
from swcraft_tools.cli import main
from swcraft_tools.tables_for_testing import ACCEPTED, COMPONENTS, REVIEW_STATE, SCHEDULING
from swcraft_tools.yaml_load import load_yaml_document

LINKED = ["AR-1@1"]
MEMBERS = [{"field": "members"}]
T10_RUNNABLES = [{"field": "runnables"}]
DERIVED = [{"field": "derived_from"}]
HEADER = "row_id,row_uuid,verification_method,comment,accepted,accepted_facts_hash\n"

#: Each annotated row, its table and its id before and after the rename, with the cells the test side writes.
ANNOTATED = {
    "type": (COMPONENTS, "component:Sensor", "component:Probe", "review", "the type"),
    "runnable": (COMPONENTS, "runnable:Sensor:Read", "runnable:Probe:Sample", "inspection", "the runnable"),
    "task": (SCHEDULING, "task:T10", "task:T10", "analysis", "the task"),
    "entry": (SCHEDULING, "entry:T10:s1:Read", "entry:T10:front:Sample", "test", "the entry"),
}


def _entry(instance: str, runnable: str) -> list[dict[str, Any]]:
    return [*T10_RUNNABLES, {"member": {"instance": instance, "runnable": runnable}}]


def _project(tmp_path: Path) -> Path:
    """``Sensor`` (port ``pOut``, runnable ``Read`` with a declared symbol) placed as ``s1`` on ``T10``, linked."""
    sensor = application_component(
        "Sensor",
        satisfies=LINKED,
        ports=[{"name": "pOut", "direction": "provide", "interface": "ISpeed", "satisfies": LINKED}],
        runnables=[{**timed_runnable("Read"), "symbol": "Sensor_Read", "satisfies": LINKED}],
    )
    task = {
        "name": "T10",
        "period": 0.01,
        "priority": 5,
        "partition": "P0",
        "runnables": [{"instance": "s1", "runnable": "Read"}],
    }
    model = commit_on_scaffold(
        tmp_path / "project" / "model",
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        requirement("AR-1", "Speed", "The speed is published."),
        *partition_operations("P0"),
        create("swc", "Sensor", sensor),
        root_member("s1", type="Sensor"),
        create("tasks", "T10", task),
        create(layer_of("requirement"), "AR-1", "swc:Sensor", [*DERIVED, {"member": "swc:Sensor"}]),
    )
    return model.parent


def _rename(project: Path) -> None:
    """Rename the type, its port, its runnable and its occurrence in one change set, with every site naming them.

    The re-created task entry states the UUID the removed one held, so it keeps its identity.
    """
    sensor = read(project, "swc", "Sensor")
    entry = read(project, "tasks", "T10")["runnables"][0]
    probe = {
        **sensor,
        "name": "Probe",
        "ports": [{**sensor["ports"][0], "name": "pSpeed"}],
        "runnables": [{**sensor["runnables"][0], "name": "Sample"}],
    }
    member = next(item for item in read(project, "compositions", "Root")["members"] if item["name"] == "s1")
    commit(
        project,
        remove("swc", "Sensor"),
        create("swc", "Probe", probe),
        remove("compositions", "Root", [*MEMBERS, {"member": "s1"}]),
        create("compositions", "Root", {**member, "name": "front", "type": "Probe"}, [*MEMBERS, {"member": "front"}]),
        remove("tasks", "T10", _entry("s1", "Read")),
        create(
            "tasks",
            "T10",
            {"instance": "front", "runnable": "Sample", "uuid": entry["uuid"]},
            _entry("front", "Sample"),
        ),
        remove(layer_of("requirement"), "AR-1", [*DERIVED, {"member": "swc:Sensor"}]),
        create(layer_of("requirement"), "AR-1", "swc:Probe", [*DERIVED, {"member": "swc:Probe"}]),
    )


def _swcraft(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *argv: str
) -> tuple[int, str, str]:
    """Run ``swcraft ARGV --project …`` in process; return its exit code, its stdout and its stderr."""
    monkeypatch.setattr("sys.argv", ["swcraft", *argv, "--project", str(project / "swcraft.yaml")])
    try:
        main()
        code = 0
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _generate(project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *argv: str) -> None:
    """Run ``swcraft generate ARGV --project …`` in process; it must succeed."""
    code, _, err = _swcraft(project, monkeypatch, capsys, "generate", *argv)
    assert code == 0, err


def _rows(path: Path) -> dict[str, dict[str, str]]:
    return {row["row_id"]: row for row in csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"), newline=""))}


def _exports(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *annotations: str
) -> tuple[dict[str, dict[str, dict[str, str]]], dict[str, Any], dict[str, Any]]:
    """Generate both exports; return the tables' rows by table and row_id, the manifest and the needs by id."""
    _generate(project, monkeypatch, capsys, "test-tables", *annotations)
    _generate(project, monkeypatch, capsys, "needs")
    bundle = project / "dist" / "test-tables"
    tables = {name: _rows(bundle / f"{name}.csv") for name in (COMPONENTS, SCHEDULING)}
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    document = json.loads((project / "dist" / "needs.json").read_text(encoding="utf-8"))
    return tables, manifest, document["versions"][document["current_version"]]["needs"]


def _annotate(tables: dict[str, dict[str, dict[str, str]]], side: Path) -> None:
    """Write the test side's annotation of each table's row before the rename, copying its row_uuid and facts_hash."""
    side.mkdir(exist_ok=True)
    lines: dict[str, str] = {COMPONENTS: HEADER, SCHEDULING: HEADER}
    for name, row_id, _, method, comment in ANNOTATED.values():
        row = tables[name][row_id]
        lines[name] += f"{row_id},{row['row_uuid']},{method},{comment},yes,{row['facts_hash']}\n"
    for name, text in lines.items():
        (side / f"{name}.csv").write_bytes(text.encode("utf-8"))


def _by_title(needs: dict[str, Any]) -> dict[str, str]:
    return {need["title"]: need_id for need_id, need in needs.items()}


class TestOneRenameChangeSet:
    def test_keeps_the_annotations_accepted_and_the_need_ids(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch: pytest.MonkeyPatch, capsys
    ) -> None:
        project = _project(tmp_path)
        tables, manifest, needs = _exports(project, monkeypatch, capsys)
        side = tmp_path / "side"
        _annotate(tables, side)

        _rename(project)
        after_tables, after_manifest, after_needs = _exports(project, monkeypatch, capsys, "--annotations", str(side))

        for name, old, new, method, comment in ANNOTATED.values():
            row = after_tables[name][new]
            assert old == new or old not in after_tables[name]
            assert row["row_uuid"] == tables[name][old]["row_uuid"]
            assert (row["verification_method"], row["comment"], row["accepted"], row[REVIEW_STATE]) == (
                method,
                comment,
                "yes",
                ACCEPTED,
            )
        orphans = (project / "dist" / "test-tables" / "orphaned-annotations.csv").read_text(encoding="utf-8")
        assert orphans.count("\n") == 1, "the orphan file holds its header alone"
        assert after_manifest["facts_digest"] == manifest["facts_digest"]

        assert sorted(after_needs) == sorted(needs)
        sensor = read(project, "swc", "Probe")
        assert _by_title(after_needs) == {
            "Speed": "AR-1",
            "Probe": _by_title(needs)["Sensor"],
            "Probe.pSpeed": _by_title(needs)["Sensor.pOut"],
            "Probe.Sample": _by_title(needs)["Sensor.Read"],
        }
        assert _by_title(needs)["Sensor"] == f"SWC-{sensor['uuid']}"
        assert _by_title(needs)["Sensor.pOut"] == f"PORT-{sensor['ports'][0]['uuid']}"
        assert _by_title(needs)["Sensor.Read"] == f"RUN-{sensor['runnables'][0]['uuid']}"
        assert after_needs["AR-1"]["derived_from"] == needs["AR-1"]["derived_from"] == [f"SWC-{sensor['uuid']}"]

    def test_leaves_the_kind_and_name_id_readable_from_each_uuid_form_needs_title_and_tags(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch: pytest.MonkeyPatch, capsys
    ) -> None:
        _, _, needs = _exports(_project(tmp_path), monkeypatch, capsys)
        prefixes = {"swc": "SWC", "port": "PORT", "runnable": "RUN"}

        read_back = {
            f"{prefixes[need['tags'][0]]}-{need['title'].replace('.', '-')}": need_id
            for need_id, need in needs.items()
            if "uuid" in need
        }

        assert sorted(read_back) == ["PORT-Sensor-pOut", "RUN-Sensor-Read", "SWC-Sensor"]
        assert all(need_id.endswith(needs[need_id]["uuid"]) for need_id in read_back.values())


def _hand_edit(path: Path, change: Any) -> None:
    """Rewrite the model file *path* with *change* applied to its document, as a person editing it would."""
    document = change(load_yaml_document(path.read_text(encoding="utf-8")))
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


class TestAModelWithoutUuids:
    def test_refuses_the_tables_until_uuid_assign_and_then_keeps_the_review_through_a_rename(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch: pytest.MonkeyPatch, capsys
    ) -> None:
        project = _project(tmp_path)
        for path in sorted((project / "model").rglob("*.yaml"), key=lambda path: path.as_posix()):
            _hand_edit(path, without_uuids)

        code, _, err = _swcraft(project, monkeypatch, capsys, "generate", "test-tables")
        assert code == 1
        assert err == (
            "Error: the test tables need a uuid on every component type, runnable, composition member, task and "
            "task entry; 5 hold none: swc:Sensor, swc:Sensor runnable 'Read', compositions:Root member 's1', "
            "tasks:T10, tasks:T10 entry {instance: s1, runnable: Read}. Run swcraft uuid assign.\n"
        )
        assert not (project / "dist" / "test-tables").exists()

        assert _swcraft(project, monkeypatch, capsys, "uuid", "assign")[0] == 0
        tables, _, _ = _exports(project, monkeypatch, capsys)
        side = tmp_path / "side"
        _annotate(tables, side)
        _rename(project)
        renamed, _, _ = _exports(project, monkeypatch, capsys, "--annotations", str(side))
        assert {
            key: renamed[name][new][REVIEW_STATE] for key, (name, _, new, _, _) in ANNOTATED.items()
        } == dict.fromkeys(ANNOTATED, ACCEPTED)


class TestADuplicatedUuid:
    def test_refuses_the_test_tables_and_writes_no_bundle(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch: pytest.MonkeyPatch, capsys
    ) -> None:
        project = _project(tmp_path)

        def shared(document: dict[str, Any]) -> dict[str, Any]:
            document["runnables"][0]["uuid"] = document["ports"][0]["uuid"]
            return document

        _hand_edit(stored_path(project, "swc", "Sensor", group="body"), shared)

        code, _, err = _swcraft(project, monkeypatch, capsys, "generate", "test-tables")
        found = json.loads(_swcraft(project, monkeypatch, capsys, "check-model", "--format", "json")[1])

        assert code == 1
        assert err.startswith("Error: the model is refused: check-model reports 2 errors")
        assert not (project / "dist" / "test-tables").exists()
        assert [(issue["rule"], issue["severity"]) for issue in found["findings"]] == [
            ("identity.duplicate-uuid", "error")
        ] * 2
