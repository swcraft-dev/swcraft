"""A task and a task entry carry a ``uuid``: minted, kept, assigned, judged like every other carrier.

Every model is committed through the editing engine under ``fixed_uuids``; a file without UUIDs is made by hand, as
one written before the field existed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from engine_model import (
    application_component,
    assign_uuids,
    commit,
    commit_on_scaffold,
    create,
    layer_of,
    partition_operations,
    read,
    remove,
    root_member,
    stored_path,
    timed_runnable,
    update,
)
from fixed_uuids import without_uuid_lines, without_uuids
from swcraft_tools.cli import main
from swcraft_tools.schema import Task
from swcraft_tools.validator import check_cross_layer_consistency
from swcraft_tools.yaml_load import load_yaml_document
from test_tables_support import task_document

TASKS = layer_of("task")
RUNNABLES = [{"field": "runnables"}]


@pytest.fixture
def project(tmp_path: Path, fixed_uuids: list[str]) -> Path:
    """Commit two placed components with two runnables each and the task ``T`` mapping three; return the project."""
    commit_on_scaffold(
        tmp_path / "model",
        *partition_operations("P0"),
        create("swc", "A", application_component("A", runnables=[timed_runnable("Ra"), timed_runnable("Rb")])),
        create("swc", "B", application_component("B", runnables=[timed_runnable("Rc"), timed_runnable("Rd")])),
        root_member("a", type="A"),
        root_member("b", type="B"),
        create(
            TASKS,
            "T",
            task_document(
                "T", {"swc": "A", "runnable": "Ra"}, {"instance": "b", "runnable": "Rc"}, {"swc": "A", "runnable": "Rb"}
            ),
        ),
    )
    return tmp_path


def _uuids(task: dict[str, Any]) -> list[str]:
    return [task["uuid"], *(entry["uuid"] for entry in task["runnables"])]


def _held(project: Path) -> dict[str, Any]:
    return read(project, TASKS, "T")


def _strip(project: Path) -> str:
    """Remove every ``uuid:`` line of ``T``'s stored file by hand; return the text left."""
    path = stored_path(project, TASKS, "T")
    text = without_uuid_lines(path.read_text(encoding="utf-8"))
    path.write_text(text, encoding="utf-8", newline="\n")
    return text


class TestTheEngine:
    def test_a_created_task_and_each_entry_get_a_minted_uuid(self, project: Path) -> None:
        held = _uuids(_held(project))
        assert len(held) == 4 and len(set(held)) == 4 and all(held)

    def test_an_appended_entry_is_minted_for_and_the_others_keep_theirs(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        before = _uuids(_held(project))
        entry = {"instance": "b", "runnable": "Rd"}
        commit(project, create(TASKS, "T", entry, [*RUNNABLES, {"member": entry}]))

        after = _uuids(_held(project))
        assert after[:4] == before
        assert after[4] == fixed_uuids[-1]

    def test_a_task_rename_keeps_the_task_s_and_every_entry_s_uuid(self, project: Path) -> None:
        held = _held(project)
        commit(project, remove(TASKS, "T"), create(TASKS, "T2", {**without_uuids(held), "name": "T2"}))

        assert _uuids(read(project, TASKS, "T2")) == _uuids(held)

    def test_a_reorder_of_the_entries_restated_without_uuids_keeps_each_entry_s(self, project: Path) -> None:
        held = _held(project)
        reordered = [without_uuids(entry) for entry in reversed(held["runnables"])]
        commit(project, update(TASKS, "T", RUNNABLES, reordered))

        assert [entry["uuid"] for entry in _held(project)["runnables"]] == [
            entry["uuid"] for entry in reversed(held["runnables"])
        ]


class TestUuidAssign:
    def test_assign_writes_only_uuid_lines_into_a_task_file_of_both_selector_forms(self, project: Path) -> None:
        stripped = _strip(project)
        assert "- swc: A" in stripped and "- instance: b" in stripped

        assign_uuids(project / "model")

        text = stored_path(project, TASKS, "T").read_text(encoding="utf-8")
        assert without_uuid_lines(text) == stripped
        held = _uuids(load_yaml_document(text))
        assert len(set(held)) == 4 and all(held)

    def test_dry_run_counts_the_task_and_its_entries_and_writes_nothing(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        stripped = _strip(project)
        monkeypatch.setattr(
            "sys.argv", ["swcraft", "uuid", "assign", "--dry-run", "--project", str(project / "swcraft.yaml")]
        )
        main()

        assert capsys.readouterr().out.splitlines()[0] == (
            "Would assign 4 UUID(s) in 1 element(s); nothing was written:"
        )
        assert stored_path(project, TASKS, "T").read_text(encoding="utf-8") == stripped

    def test_a_task_without_uuids_loads_and_differs_from_its_full_form_by_the_uuids_alone(self, project: Path) -> None:
        full = Task.model_validate(_held(project)).model_dump()
        bare = Task.model_validate(load_yaml_document(_strip(project))).model_dump()

        assert bare["uuid"] is None and all(entry["uuid"] is None for entry in bare["runnables"])
        full["uuid"] = None
        for entry in full["runnables"]:
            entry["uuid"] = None
        assert bare == full

    def test_renew_repairs_a_task_uuid_copied_onto_an_entry(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = stored_path(project, TASKS, "T")
        document = load_yaml_document(path.read_text(encoding="utf-8"))
        task_uuid = document["uuid"]
        entry_uuid = document["runnables"][1]["uuid"]
        path.write_text(path.read_text(encoding="utf-8").replace(entry_uuid, task_uuid), encoding="utf-8", newline="\n")
        assert {record.rule for record in check_cross_layer_consistency(project / "model").records} == {
            "identity.duplicate-uuid"
        }

        monkeypatch.setattr("sys.argv", ["swcraft", "uuid", "renew", "--project", str(project / "swcraft.yaml")])
        main()
        capsys.readouterr()

        held = _uuids(_held(project))
        assert held[0] == task_uuid
        assert len(set(held)) == 4
        assert check_cross_layer_consistency(project / "model").records == ()


class TestTheRules:
    def test_a_task_and_its_entries_without_uuids_give_one_missing_uuid_warning(self, project: Path) -> None:
        _strip(project)
        warnings = [
            record
            for record in check_cross_layer_consistency(project / "model").warnings
            if record.rule == "identity.missing-uuid"
        ]

        assert [(subject.layer, subject.element) for record in warnings for subject in record.subjects] == [
            (TASKS, "T")
        ]

    def test_one_entry_without_a_uuid_gives_one_missing_uuid_warning_naming_its_task(self, project: Path) -> None:
        path = stored_path(project, TASKS, "T")
        entry = _held(project)["runnables"][1]["uuid"]
        text = path.read_text(encoding="utf-8")
        kept = [line for line in text.splitlines(keepends=True) if entry not in line]
        assert len(kept) == len(text.splitlines()) - 1
        path.write_text("".join(kept), encoding="utf-8", newline="\n")

        warnings = [
            record
            for record in check_cross_layer_consistency(project / "model").warnings
            if record.rule == "identity.missing-uuid"
        ]

        assert [(subject.layer, subject.element) for record in warnings for subject in record.subjects] == [
            (TASKS, "T")
        ]

    def test_a_uuid_shared_by_two_tasks_is_a_duplicate(self, project: Path) -> None:
        path = stored_path(project, TASKS, "T")
        path.with_name("T2.yaml").write_text(
            path.read_text(encoding="utf-8").replace("name: T\n", "name: T2\n", 1), encoding="utf-8", newline="\n"
        )

        rules = [record.rule for record in check_cross_layer_consistency(project / "model").records]
        assert "identity.duplicate-uuid" in rules

    def test_an_unrepresentable_character_in_a_task_s_uuid_is_judged(self, project: Path) -> None:
        path = stored_path(project, TASKS, "T")
        held = _held(project)["uuid"]
        path.write_text(
            path.read_text(encoding="utf-8").replace(held, '"bad\\x01uuid"'), encoding="utf-8", newline="\n"
        )

        rules = {record.rule for record in check_cross_layer_consistency(project / "model").records}
        assert "text.xml-unrepresentable-character" in rules
