"""A task entry keeps its UUID through a rename of what it names, and through a move only when the move states it.

Every model is committed through the editing engine under ``fixed_uuids``. A rename re-creates the entries naming
what it renamed, and the identity pass pairs a gone and an arrived entry of one task when both resolve to one
target, the gone one's names carried through the change set's renames. A move to another task pairs nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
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
    stored_path,
    timed_runnable,
    update,
)
from engine_refusal import refused
from fixed_uuids import minted, without_uuids
from swcraft_tools.project import require_project
from swcraft_tools.tables_for_testing import SCHEDULING, build_test_tables
from swcraft_tools.yaml_load import load_yaml_document

TASKS = layer_of("task")
SWC = layer_of("swc")
COMPOSITIONS = layer_of("composition")
RUNNABLES = [{"field": "runnables"}]
MEMBERS = [{"field": "members"}]

A_RA = {"instance": "a", "runnable": "Ra"}
SUB_RD = {"instance": "sub/act", "runnable": "Rd"}
SUB2_RD = {"instance": "mid/sub/act", "runnable": "Rd"}
B_RC = {"instance": "b", "runnable": "Rc"}
E_RE = {"swc": "E", "runnable": "Re"}
ACT_RD = {"instance": "act", "runnable": "Rd"}

#: The entries of ``T``, in order: ``C``'s ``Rd`` three times, the first two non-final.
T_ENTRIES = (A_RA, SUB_RD, SUB2_RD, B_RC, E_RE, ACT_RD)


def _task(name: str, *entries: Mapping[str, Any]) -> dict[str, Any]:
    return {"name": name, "period": 0.01, "priority": 1, "partition": "P0", "runnables": [dict(e) for e in entries]}


def _component(name: str, *runnables: str) -> dict[str, Any]:
    return create(SWC, name, application_component(name, runnables=[timed_runnable(each) for each in runnables]))


def build(root: Path) -> Path:
    """Commit the model every test starts from under *root*; return the project.

    ``A``, ``B`` and ``E`` placed once at the root (``E`` named by ``swc``); ``C`` at the root as ``act`` and in
    the composition ``Sub`` as ``act`` too, ``Sub`` used at the root and in ``Mid``; ``F`` holds a runnable of
    ``B``'s name and is placed nowhere. ``T`` maps :data:`T_ENTRIES`, ``T2`` ``A``'s ``Rb``.
    """
    commit_on_scaffold(
        root / "model",
        *partition_operations("P0"),
        _component("A", "Ra", "Rb", "Rf"),
        _component("B", "Rc", "Rc2"),
        _component("C", "Rd"),
        _component("E", "Re"),
        _component("F", "Rc"),
        create(COMPOSITIONS, "Sub", {"name": "Sub", "title": "Sub", "members": [{"name": "act", "type": "C"}]}),
        root_member("a", type="A"),
        root_member("b", type="B"),
        root_member("e", type="E"),
        root_member("act", type="C"),
        create(
            COMPOSITIONS, "Mid", {"name": "Mid", "title": "Mid", "members": [{"name": "sub", "composition": "Sub"}]}
        ),
        root_member("sub", composition="Sub"),
        root_member("mid", composition="Mid"),
        create(TASKS, "T", _task("T", *T_ENTRIES)),
        create(TASKS, "T2", _task("T2", {"instance": "a", "runnable": "Rb"})),
    )
    return root


@pytest.fixture
def project(tmp_path: Path, fixed_uuids: list[str]) -> Path:
    return build(tmp_path)


def entries(project: Path, task: str = "T") -> list[dict[str, Any]]:
    return read(project, TASKS, task)["runnables"]


def uuid_of(project: Path, entry: Mapping[str, Any], task: str = "T") -> str:
    """Return the UUID of the entry of *task* naming what *entry* names."""
    return next(
        held["uuid"]
        for held in entries(project, task)
        if all(held.get(key) == value for key, value in entry.items() if key != "uuid")
    )


def member(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the address path of the entry *entry* of a task."""
    return [*RUNNABLES, {"member": dict(entry)}]


def recreated(task: str, old: Mapping[str, Any], new: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the ``remove`` of *old* and the ``create`` of *new* in *task*, stating no UUID."""
    return [remove(TASKS, task, member(old)), create(TASKS, task, dict(new), member(new))]


def runnable_renamed(project: Path, component: str, old: str, new: str) -> list[dict[str, Any]]:
    """Return the ``remove`` and ``create`` that rename the runnable *old* of *component* to *new*."""
    held = next(each for each in read(project, SWC, component)["runnables"] if each["name"] == old)
    value = {**without_uuids(held), "name": new}
    return [
        remove(SWC, component, [*RUNNABLES, {"member": old}]),
        create(SWC, component, value, [*RUNNABLES, {"member": new}]),
    ]


def member_renamed(composition: str, old: str, new: str, **fields: str) -> list[dict[str, Any]]:
    """Return the ``remove`` of the member *old* of *composition* and the ``create`` of *new* with *fields*."""
    return [
        remove(COMPOSITIONS, composition, [*MEMBERS, {"member": old}]),
        create(COMPOSITIONS, composition, {"name": new, **fields}, [*MEMBERS, {"member": new}]),
    ]


def renamed(entry: Mapping[str, Any], **names: str) -> dict[str, Any]:
    return {**entry, **names}


def rd_renamed_by_recreation(project: Path) -> list[dict[str, Any]]:
    """Return the change set renaming ``C.Rd`` to ``Rx``, its three entries removed and created again."""
    return [
        *runnable_renamed(project, "C", "Rd", "Rx"),
        *(op for entry in (SUB_RD, SUB2_RD, ACT_RD) for op in recreated("T", entry, renamed(entry, runnable="Rx"))),
    ]


class TestARenameKeepsTheEntryUuid:
    def test_a_runnable_rename_re_creating_three_entries_of_one_task_keeps_each_entry_s(self, project: Path) -> None:
        held = [uuid_of(project, entry) for entry in (SUB_RD, SUB2_RD, ACT_RD)]

        commit(project, *rd_renamed_by_recreation(project))

        assert [uuid_of(project, renamed(entry, runnable="Rx")) for entry in (SUB_RD, SUB2_RD, ACT_RD)] == held

    def test_a_member_rename_re_creating_its_instance_entry_keeps_its_uuid(self, project: Path) -> None:
        held = uuid_of(project, B_RC)

        commit(
            project, *member_renamed("Root", "b", "b3", type="B"), *recreated("T", B_RC, renamed(B_RC, instance="b3"))
        )

        assert uuid_of(project, renamed(B_RC, instance="b3")) == held

    def test_a_type_rename_re_creating_its_swc_entry_keeps_its_uuid(self, project: Path) -> None:
        held = uuid_of(project, E_RE)
        component = {**without_uuids(read(project, SWC, "E")), "name": "E2"}

        commit(
            project,
            remove(SWC, "E"),
            create(SWC, "E2", component),
            update(COMPOSITIONS, "Root", [*MEMBERS, {"member": "e"}, {"field": "type"}], "E2"),
            *recreated("T", E_RE, renamed(E_RE, swc="E2")),
        )

        assert uuid_of(project, renamed(E_RE, swc="E2")) == held

    def test_a_nested_member_of_a_composition_used_twice_pairs_both_entries(self, project: Path) -> None:
        held = [uuid_of(project, SUB_RD), uuid_of(project, SUB2_RD)]
        moved = [renamed(SUB_RD, instance="sub/inner"), renamed(SUB2_RD, instance="mid/sub/inner")]

        commit(
            project,
            *member_renamed("Sub", "act", "inner", type="C"),
            *recreated("T", SUB_RD, moved[0]),
            *recreated("T", SUB2_RD, moved[1]),
        )

        assert [uuid_of(project, entry) for entry in moved] == held

    def test_one_occurrence_named_in_the_other_selector_form_keeps_the_uuid(self, project: Path) -> None:
        held = uuid_of(project, B_RC)

        commit(project, *recreated("T", B_RC, {"swc": "B", "runnable": "Rc"}))

        assert uuid_of(project, {"swc": "B", "runnable": "Rc"}) == held

    def test_a_member_in_the_middle_of_a_path_renamed_keeps_the_entry_below_it(self, project: Path) -> None:
        held = uuid_of(project, SUB2_RD)
        moved = renamed(SUB2_RD, instance="middle/sub/act")

        commit(
            project,
            remove(COMPOSITIONS, "Root", [*MEMBERS, {"member": "mid"}]),
            create(COMPOSITIONS, "Root", {"name": "middle", "composition": "Mid"}, [*MEMBERS, {"member": "middle"}]),
            *recreated("T", SUB2_RD, moved),
        )

        assert uuid_of(project, moved) == held

    def test_a_composition_renamed_with_the_runnable_its_entries_name_keeps_them(self, project: Path) -> None:
        # The entries are re-created for the runnable's rename; the chain they resolve through names `Sub2` now.
        held = [uuid_of(project, entry) for entry in (SUB_RD, SUB2_RD, ACT_RD)]
        sub = without_uuids(read(project, COMPOSITIONS, "Sub"))

        commit(
            project,
            remove(COMPOSITIONS, "Sub"),
            create(COMPOSITIONS, "Sub2", {**sub, "name": "Sub2"}),
            update(COMPOSITIONS, "Root", [*MEMBERS, {"member": "sub"}, {"field": "composition"}], "Sub2"),
            update(COMPOSITIONS, "Mid", [*MEMBERS, {"member": "sub"}, {"field": "composition"}], "Sub2"),
            *rd_renamed_by_recreation(project),
        )

        assert [uuid_of(project, renamed(entry, runnable="Rx")) for entry in (SUB_RD, SUB2_RD, ACT_RD)] == held

    @pytest.mark.parametrize("rename", ["runnable", "type"])
    def test_an_swc_entry_of_a_type_with_no_occurrence_keeps_its_uuid_through_a_rename(
        self, project: Path, rename: str
    ) -> None:
        f_rc = {"swc": "F", "runnable": "Rc"}
        commit(project, create(TASKS, "T3", _task("T3", f_rc)))
        held = uuid_of(project, f_rc, "T3")
        if rename == "runnable":
            arrived = renamed(f_rc, runnable="Rz")
            operations = runnable_renamed(project, "F", "Rc", "Rz")
        else:
            arrived = renamed(f_rc, swc="F2")
            operations = [remove(SWC, "F"), create(SWC, "F2", {**without_uuids(read(project, SWC, "F")), "name": "F2"})]

        commit(project, *operations, *recreated("T3", f_rc, arrived))

        assert uuid_of(project, arrived, "T3") == held

    def test_the_operations_in_another_order_give_the_same_result(self, tmp_path: Path, fixed_uuids: list[str]) -> None:
        renames = (SUB_RD, SUB2_RD, ACT_RD)
        for project, order in ((build(tmp_path / "forward"), 1), (build(tmp_path / "backward"), -1)):
            held = [uuid_of(project, entry) for entry in renames]

            commit(project, *rd_renamed_by_recreation(project)[::order])

            assert [uuid_of(project, renamed(entry, runnable="Rx")) for entry in renames] == held


class TestWhatPairsNothing:
    def test_an_arrival_matching_no_target_is_minted(self, project: Path, fixed_uuids: list[str]) -> None:
        held = uuid_of(project, B_RC)

        commit(project, *recreated("T", B_RC, renamed(B_RC, runnable="Rc2")))

        assert uuid_of(project, renamed(B_RC, runnable="Rc2")) == fixed_uuids[-1] != held

    def test_two_gone_entries_carried_to_one_arrival_pair_neither(self, project: Path, fixed_uuids: list[str]) -> None:
        # Two spellings of one occurrence in one task is a model check-model refuses, so it is written by hand.
        both = [E_RE, minted({"instance": "e", "runnable": "Re"})]
        commit(project, remove(TASKS, "T", member(E_RE)), create(TASKS, "T2", E_RE, member(E_RE)))
        stored = stored_path(project, TASKS, "T2")
        document = load_yaml_document(stored.read_text(encoding="utf-8"))
        document["runnables"].append(both[1])
        stored.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")
        held = {uuid_of(project, entry, "T2") for entry in both}
        arrived = {"instance": "e3", "runnable": "Re"}

        commit(
            project,
            *member_renamed("Root", "e", "e3", type="E"),
            *(remove(TASKS, "T2", member(without_uuids(entry))) for entry in both),
            create(TASKS, "T2", arrived, member(arrived)),
        )

        assert uuid_of(project, arrived, "T2") == fixed_uuids[-1]
        assert fixed_uuids[-1] not in held

    def test_a_member_of_the_same_name_in_another_composition_is_not_renamed(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        # Sub's `act` is renamed to `actor`; the root's `act` becomes `actor` too, but bundled with an edit, which is
        # no rename: only a name map shared across compositions would pair the root's entry.
        held = {entry["instance"]: uuid_of(project, entry) for entry in (SUB_RD, SUB2_RD, ACT_RD)}

        commit(
            project,
            *member_renamed("Sub", "act", "actor", type="C"),
            *member_renamed("Root", "act", "actor", type="C", description="Edited."),
            *recreated("T", SUB_RD, renamed(SUB_RD, instance="sub/actor")),
            *recreated("T", SUB2_RD, renamed(SUB2_RD, instance="mid/sub/actor")),
            *recreated("T", ACT_RD, renamed(ACT_RD, instance="actor")),
        )

        assert uuid_of(project, renamed(SUB_RD, instance="sub/actor")) == held["sub/act"]
        assert uuid_of(project, renamed(SUB2_RD, instance="mid/sub/actor")) == held["mid/sub/act"]
        assert uuid_of(project, renamed(ACT_RD, instance="actor")) not in (*held.values(), None)
        assert uuid_of(project, renamed(ACT_RD, instance="actor")) in fixed_uuids

    def test_a_path_rebound_to_another_type_in_the_same_change_set_does_not_pair(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        held = uuid_of(project, B_RC)

        commit(
            project,
            update(COMPOSITIONS, "Root", [*MEMBERS, {"member": "b"}, {"field": "type"}], "F"),
            *recreated("T", B_RC, {"swc": "F", "runnable": "Rc"}),
        )

        assert uuid_of(project, {"swc": "F", "runnable": "Rc"}) == fixed_uuids[-1] != held


def _position_and_hash(project: Path, uuid: str) -> tuple[str, str]:
    """Return the scheduling table's ``position`` and ``facts_hash`` of the entry row *uuid*."""
    model_root = require_project(str(project / "swcraft.yaml")).resolved_model_root
    rows = build_test_tables(model_root, "p").table(SCHEDULING).rows
    found = next(row for row in rows if row["row_uuid"] == uuid)
    return found["position"], found["facts_hash"]


class TestTheRenameForms:
    """A rename that restates the list's order keeps a renamed entry where it stood; a remove and a create append it.

    An ``update`` of the list alone cannot rename an entry (a member's identity is immutable), so the in-place form is
    the remove and the create followed by an ``update`` that restates the order with the renamed entry in place.
    """

    @pytest.mark.parametrize("in_place", [True, False], ids=["update-in-place", "remove-and-create"])
    def test_a_non_final_entry_keeps_its_position_only_when_the_list_is_restated(
        self, tmp_path: Path, fixed_uuids: list[str], in_place: bool
    ) -> None:
        project = build(tmp_path)
        held = uuid_of(project, SUB_RD)
        before = _position_and_hash(project, held)
        restated = [
            renamed(without_uuids(entry), runnable="Rx") if entry["runnable"] == "Rd" else without_uuids(entry)
            for entry in entries(project)
        ]
        tasks = rd_renamed_by_recreation(project)[2:] + ([update(TASKS, "T", RUNNABLES, restated)] if in_place else [])

        commit(project, *runnable_renamed(project, "C", "Rd", "Rx"), *tasks)

        assert uuid_of(project, renamed(SUB_RD, runnable="Rx")) == held
        after = _position_and_hash(project, held)
        if in_place:
            assert after == before
            assert before[0] == "2"
        else:
            assert after[0] == str(len(T_ENTRIES) - 2)
            assert after[1] != before[1]


class TestTheMove:
    """An entry moved to another task keeps its UUID when, and only when, the create states it."""

    def test_a_move_in_one_change_set_stating_the_uuid_keeps_it(self, project: Path) -> None:
        held = uuid_of(project, B_RC)

        commit(project, remove(TASKS, "T", member(B_RC)), _moved(held))

        assert uuid_of(project, B_RC, "T2") == held
        assert B_RC not in [without_uuids(entry) for entry in entries(project)]

    def test_a_move_stating_no_uuid_is_minted_for(self, project: Path, fixed_uuids: list[str]) -> None:
        held = uuid_of(project, B_RC)

        commit(project, remove(TASKS, "T", member(B_RC)), _moved(None))

        assert uuid_of(project, B_RC, "T2") == fixed_uuids[-1] != held

    def test_a_move_split_in_two_change_sets_keeps_the_uuid_the_second_states(self, project: Path) -> None:
        held = uuid_of(project, B_RC)

        commit(project, remove(TASKS, "T", member(B_RC)))
        commit(project, _moved(held))

        assert uuid_of(project, B_RC, "T2") == held

    def test_stating_the_uuid_while_the_first_task_s_entry_survives_is_identity_conflict(self, project: Path) -> None:
        response = refused(project, _moved(uuid_of(project, B_RC)))

        assert response["error"] == "identity-conflict"


def _moved(uuid: str | None) -> dict[str, Any]:
    """Return the ``create`` of ``b``'s ``Rc`` entry in ``T2``, stating *uuid* when one is given."""
    value: dict[str, Any] = dict(B_RC) | ({"uuid": uuid} if uuid else {})
    return create(TASKS, "T2", value, member(B_RC))


class TestDeleteAndRecreate:
    """A delete and a re-create is a new entry: in two change sets, or in one with the content changed."""

    def test_an_entry_removed_and_created_again_in_two_change_sets_is_minted_for(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        held = uuid_of(project, B_RC)

        commit(project, remove(TASKS, "T", member(B_RC)))
        commit(project, create(TASKS, "T", dict(B_RC), member(B_RC)))

        assert uuid_of(project, B_RC) == fixed_uuids[-1] != held

    def test_a_re_created_entry_with_changed_content_is_minted_for(self, project: Path, fixed_uuids: list[str]) -> None:
        held = uuid_of(project, A_RA)

        commit(project, *recreated("T", A_RA, renamed(A_RA, runnable="Rf")))

        assert uuid_of(project, renamed(A_RA, runnable="Rf")) == fixed_uuids[-1] != held

    def test_one_change_set_re_creating_the_same_entry_is_identity_conflict(self, project: Path) -> None:
        response = refused(project, *recreated("T", B_RC, B_RC))

        assert response["error"] == "identity-conflict"
