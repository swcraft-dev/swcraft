"""The identity pass: a created element or member gets a UUID, a held one is kept, a shared one is refused.

Every model is committed through the engine under ``fixed_uuids``; a model only a hand edit can make (two holders of
one UUID) is an engine-written model whose stored file is then edited, as a user would.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from engine_model import (
    PARTITION_CORE,
    application_component,
    commit,
    commit_on_scaffold,
    create,
    float32_types,
    read,
    remove,
    sender_receiver,
    stored_path,
    update,
)
from engine_refusal import refused
from fixed_uuids import without_uuids
from swcraft_tools.differ import diff_snapshots, format_diff
from swcraft_tools.editing.authorization import ApprovalDecision
from swcraft_tools.editing.engine import ChangeSetProposal, HostChannel, handle_request
from swcraft_tools.editing.protocol import REST_AS_HELD
from swcraft_tools.editing.review import delta_review
from swcraft_tools.model_state import load_model_state
from swcraft_tools.query import slice_layer
from swcraft_tools.snapshot import load_snapshot
from swcraft_tools.yaml_load import load_yaml_document

GROUP = {"group": "body"}
TIMING = {"type": "timing", "period": 0.01}
PORTS = [{"field": "ports"}]
RUNNABLE = [{"field": "runnables"}, {"member": "Run"}]
EVENTS = [*RUNNABLE, {"field": "events"}]


def _component(name: str = "Ctl", **fields: Any) -> dict[str, Any]:
    value = application_component(
        name,
        ports=[{"name": "pOut", "direction": "provide", "interface": "ISpeed"}],
        runnables=[{"name": "Run", "events": [dict(TIMING)]}],
        **fields,
    )
    return create("swc", name, value)


@pytest.fixture
def project(tmp_path: Path, fixed_uuids: list[str]) -> Path:
    """The scaffold, ``float32``, the interface ``ISpeed`` and the component ``Ctl``, every UUID minted."""
    commit_on_scaffold(
        tmp_path / "model", *float32_types(), sender_receiver("ISpeed", "speed", "float32"), _component()
    )
    return tmp_path


def _uuids(value: Any) -> list[str | None]:
    """Every ``uuid`` *value* states, depth first, in key order."""
    if isinstance(value, dict):
        own = [value["uuid"]] if "uuid" in value else []
        return own + [held for key, item in value.items() if key != "uuid" for held in _uuids(item)]
    if isinstance(value, list):
        return [held for item in value for held in _uuids(item)]
    return []


def _ctl(project: Path) -> dict[str, Any]:
    return read(project, "swc", "Ctl")


def _edit(project: Path, layer: str, name: str, change: Any, **placement: str) -> None:
    """Apply *change* to the stored document of *name* by hand, as a user editing the file would."""
    path = stored_path(project, layer, name, **placement)
    document = load_yaml_document(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def _error(response: dict[str, Any]) -> str:
    return response["error"]


class TestCreates:
    def test_a_whole_element_create_mints_for_the_element_and_each_nested_member(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        ctl = _ctl(project)

        held = [
            ctl["uuid"],
            ctl["ports"][0]["uuid"],
            ctl["runnables"][0]["uuid"],
            ctl["runnables"][0]["events"][0]["uuid"],
        ]
        assert set(held) <= set(fixed_uuids)
        assert len(set(held)) == len(held) == 4

    def test_a_member_create_mints(self, project: Path, fixed_uuids: list[str]) -> None:
        commit(
            project,
            create(
                "swc",
                "Ctl",
                {"name": "pIn", "direction": "require", "interface": "ISpeed"},
                [*PORTS, {"member": "pIn"}],
            ),
        )

        assert _ctl(project)["ports"][1]["uuid"] == fixed_uuids[-1]

    def test_a_stated_uuid_is_kept(self, project: Path, fixed_uuids: list[str]) -> None:
        value = application_component(
            "Other", ports=[{"name": "p", "direction": "provide", "interface": "ISpeed", "uuid": "DCE:p"}]
        )
        minted = len(fixed_uuids)

        commit(project, create("swc", "Other", {**value, "uuid": "DCE:other"}))

        other = read(project, "swc", "Other")
        assert (other["uuid"], other["ports"][0]["uuid"]) == ("DCE:other", "DCE:p")
        assert len(fixed_uuids) == minted


class TestRenamesAndReorders:
    def test_an_element_rename_carries_every_uuid_of_the_element_and_its_members(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        before = _ctl(project)
        renamed = {**without_uuids(before), "name": "Ctl2"}
        minted = len(fixed_uuids)

        commit(project, remove("swc", "Ctl"), create("swc", "Ctl2", renamed))

        assert _uuids(read(project, "swc", "Ctl2")) == _uuids(before)
        assert len(fixed_uuids) == minted

    def test_a_pure_rename_of_an_element_holding_no_uuid_mints_for_it_and_each_member(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        _edit(project, "swc", "Ctl", _strip, **GROUP)
        minted = len(fixed_uuids)

        commit(project, remove("swc", "Ctl"), create("swc", "Ctl2", {**without_uuids(_ctl(project)), "name": "Ctl2"}))

        assert _uuids(read(project, "swc", "Ctl2")) == fixed_uuids[minted:]
        assert len(fixed_uuids) == minted + 4

    def test_a_rename_bundled_with_an_edit_of_an_element_holding_no_uuid_mints_for_it_and_each_member(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        _edit(project, "swc", "Ctl", _strip, **GROUP)
        minted = len(fixed_uuids)
        edited = {**without_uuids(_ctl(project)), "name": "Ctl2", "description": "edited too"}

        commit(project, remove("swc", "Ctl"), create("swc", "Ctl2", edited))

        assert _uuids(read(project, "swc", "Ctl2")) == fixed_uuids[minted:]
        assert len(fixed_uuids) == minted + 4

    def test_a_new_member_inside_a_renamed_element_holding_no_uuid_is_minted_with_the_element(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        _edit(project, "swc", "Ctl", _strip, **GROUP)
        minted = len(fixed_uuids)

        commit(
            project,
            remove("swc", "Ctl"),
            create("swc", "Ctl2", {**without_uuids(_ctl(project)), "name": "Ctl2"}),
            create(
                "swc",
                "Ctl2",
                {"name": "pIn", "direction": "require", "interface": "ISpeed"},
                [*PORTS, {"member": "pIn"}],
            ),
        )

        ctl2 = read(project, "swc", "Ctl2")
        assert sorted(_uuids(ctl2)) == sorted(fixed_uuids[minted:])
        assert len(fixed_uuids) == minted + 5
        assert all(port["uuid"] in fixed_uuids[minted:] for port in ctl2["ports"])

    def test_a_runnable_rename_carries_its_uuid_and_its_events(self, project: Path, fixed_uuids: list[str]) -> None:
        held = _ctl(project)["runnables"][0]
        minted = len(fixed_uuids)

        commit(
            project,
            remove("swc", "Ctl", RUNNABLE),
            create("swc", "Ctl", {**without_uuids(held), "name": "Run2"}, [{"field": "runnables"}, {"member": "Run2"}]),
        )

        assert _uuids(_ctl(project)["runnables"][0]) == _uuids(held)
        assert len(fixed_uuids) == minted

    def test_a_rename_differing_in_a_keyed_map_entry_named_uuid_is_no_rename(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        core = PARTITION_CORE["name"]
        memory = {"name": "uuid", "kind": "memory", "type": "RAM", "size": 1024, "threshold": 0.9, "accessible": [core]}
        commit(
            project,
            create("hardware", core, dict(PARTITION_CORE)),
            create("hardware", "uuid", memory),
            create("swc", "Ctl", 1, [{"field": "memory"}, {"key": "uuid"}]),
        )
        before = _ctl(project)
        minted = len(fixed_uuids)

        commit(
            project,
            remove("swc", "Ctl"),
            create("swc", "Ctl2", {**without_uuids(before), "name": "Ctl2", "memory": {"uuid": 2}}),
        )

        ctl2 = read(project, "swc", "Ctl2")
        assert ctl2.pop("memory") == {"uuid": 2}
        assert _uuids(ctl2) == fixed_uuids[minted:]
        assert ctl2["uuid"] != before["uuid"]

    def test_a_member_rename_carries_the_member_uuid(self, project: Path) -> None:
        held = _ctl(project)["ports"][0]
        renamed = {**without_uuids(held), "name": "pSpeed"}

        commit(
            project,
            remove("swc", "Ctl", [*PORTS, {"member": "pOut"}]),
            create("swc", "Ctl", renamed, [*PORTS, {"member": "pSpeed"}]),
        )

        assert _ctl(project)["ports"][0]["uuid"] == held["uuid"]

    def test_a_rename_bundled_with_an_edit_keeps_the_uuid_it_states(self, project: Path) -> None:
        before = _ctl(project)
        edited = {**before, "name": "Ctl2", "description": "edited too"}

        commit(project, remove("swc", "Ctl"), create("swc", "Ctl2", edited))

        assert read(project, "swc", "Ctl2")["uuid"] == before["uuid"]

    def test_a_reorder_without_the_uuids_keeps_them_and_a_separate_create_mints(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        commit(
            project,
            create(
                "swc",
                "Ctl",
                {"name": "pIn", "direction": "require", "interface": "ISpeed"},
                [*PORTS, {"member": "pIn"}],
            ),
        )
        held = {port["name"]: port["uuid"] for port in _ctl(project)["ports"]}
        reordered = [without_uuids(port) for port in reversed(_ctl(project)["ports"])]

        commit(
            project,
            update("swc", "Ctl", PORTS, reordered),
            create(
                "swc",
                "Ctl",
                {"name": "pThird", "direction": "require", "interface": "ISpeed"},
                [*PORTS, {"member": "pThird"}],
            ),
        )

        ports = _ctl(project)["ports"]
        assert [port["name"] for port in ports] == ["pIn", "pOut", "pThird"]
        assert {port["name"]: port["uuid"] for port in ports[:2]} == held
        assert ports[2]["uuid"] == fixed_uuids[-1]


class TestRefusals:
    def test_an_update_stating_another_uuid_is_immutable_field(self, project: Path) -> None:
        response = refused(project, update("swc", "Ctl", [{"field": "uuid"}], "DCE:new"))

        assert _error(response) == "immutable-field"
        assert response["addresses"] == [{"layer": "swc", "element": "Ctl", "path": [{"field": "uuid"}]}]

    @pytest.mark.parametrize(
        ("path", "stated"),
        [
            pytest.param([*RUNNABLE], "DCE:new", id="a-member-stating-another"),
            pytest.param([*RUNNABLE], None, id="a-member-clearing-it"),
            pytest.param(EVENTS, "DCE:new", id="an-event-stating-another"),
        ],
    )
    def test_the_refusal_opens_with_leaving_the_uuid_out_and_doing_so_keeps_it(
        self, project: Path, path: list[dict[str, Any]], stated: str | None
    ) -> None:
        runnable = _ctl(project)["runnables"][0]
        held = runnable["events"][0]["uuid"] if path == EVENTS else runnable["uuid"]
        with_it: Any = {"name": "Run", "wcet": "5us", "wcet_type": "gross", "events": [dict(TIMING)], "uuid": stated}
        without_it: Any = {key: value for key, value in with_it.items() if key != "uuid"}
        if path == EVENTS:
            with_it, without_it = [{**TIMING, "uuid": stated}], [dict(TIMING)]

        message = refused(project, update("swc", "Ctl", path, with_it))["message"]

        assert message.startswith(f"leave 'uuid' out of the change to keep '{held}'")
        assert message.index("leave") < message.index("immutable")
        commit(project, update("swc", "Ctl", path, without_it), update("swc", "Ctl", [{"field": "description"}], "x"))
        kept = _ctl(project)["runnables"][0]
        assert (kept["events"][0]["uuid"] if path == EVENTS else kept["uuid"]) == held

    def test_a_create_stating_a_surviving_uuid_is_identity_conflict_and_says_to_omit_it(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        held = _ctl(project)["uuid"]

        response = refused(project, create("swc", "Other", {**application_component("Other"), "uuid": held}))

        assert _error(response) == "identity-conflict"
        assert response["message"].startswith(
            "leave 'uuid' out of the change, and this one gets a value nothing else holds; "
        )
        assert "'Ctl'" in response["message"]
        commit(project, create("swc", "Other", application_component("Other")))
        assert read(project, "swc", "Other")["uuid"] in fixed_uuids

    def test_a_create_stating_another_spelling_of_a_surviving_uuid_is_identity_conflict(self, project: Path) -> None:
        held = _ctl(project)["uuid"]

        response = refused(
            project, create("swc", "Other", {**application_component("Other"), "uuid": f"DCE:{held.upper()}"})
        )

        assert _error(response) == "identity-conflict"
        assert "'Ctl'" in response["message"]

    def test_a_value_outside_the_uuid_form_is_compared_exactly(self, project: Path) -> None:
        commit(project, create("swc", "Lower", {**application_component("Lower"), "uuid": "XYZ:abc"}))

        commit(project, create("swc", "Upper", {**application_component("Upper"), "uuid": "XYZ:ABC"}))

        assert read(project, "swc", "Upper")["uuid"] == "XYZ:ABC"

    def test_two_creates_stating_one_uuid_are_identity_conflict(self, project: Path) -> None:
        response = refused(
            project,
            create("swc", "A", {**application_component("A"), "uuid": "DCE:one"}),
            create("swc", "B", {**application_component("B"), "uuid": "DCE:one"}),
        )

        errors = [response, *response.get("additional", [])]
        assert [error["error"] for error in errors] == ["identity-conflict", "identity-conflict"]
        assert "element 'A'" in errors[0]["message"] and "element 'B'" in errors[0]["message"]
        assert errors[1]["addresses"][0]["element"] == "B"

    def test_a_create_stating_the_uuid_a_rename_inherits_is_identity_conflict(self, project: Path) -> None:
        held = _ctl(project)

        response = refused(
            project,
            remove("swc", "Ctl"),
            create("swc", "Ctl2", {**without_uuids(held), "name": "Ctl2"}),
            create("swc", "Other", {**application_component("Other"), "uuid": held["uuid"]}),
        )

        assert _error(response) == "identity-conflict"
        assert response["addresses"][0]["element"] == "Other"
        assert "'Ctl2'" in response["message"]
        assert "this one gets a value nothing else holds" in response["message"]

    def test_a_renamed_element_stating_a_taken_uuid_is_told_what_it_gets_without_one(self, project: Path) -> None:
        held = _ctl(project)
        value = {**without_uuids(held), "name": "Ctl2"}
        taken = read(project, "interfaces", "ISpeed")["uuid"]

        response = refused(project, create("swc", "Ctl2", {**value, "uuid": taken}), remove("swc", "Ctl"))

        assert _error(response) == "identity-conflict"
        assert response["message"].startswith(
            f"leave 'uuid' out of the change, and the renamed one keeps '{held['uuid']}'; "
        )
        commit(project, create("swc", "Ctl2", value), remove("swc", "Ctl"))
        assert read(project, "swc", "Ctl2")["uuid"] == held["uuid"]

    def test_a_renamed_element_that_held_no_uuid_is_told_one_is_minted(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        _edit(project, "swc", "Ctl", _strip, **GROUP)
        value = {**without_uuids(_ctl(project)), "name": "Ctl2"}
        taken = read(project, "interfaces", "ISpeed")["uuid"]

        response = refused(project, create("swc", "Ctl2", {**value, "uuid": taken}), remove("swc", "Ctl"))

        assert _error(response) == "identity-conflict"
        assert response["message"].startswith(
            "leave 'uuid' out of the change, and this one gets a value nothing else holds; "
        )
        commit(project, create("swc", "Ctl2", value), remove("swc", "Ctl"))
        assert read(project, "swc", "Ctl2")["uuid"] in fixed_uuids

    def test_two_members_of_one_element_stating_one_uuid_name_each_other(self, project: Path) -> None:
        _edit(project, "swc", "Ctl", _strip, **GROUP)

        response = refused(
            project,
            update("swc", "Ctl", [*PORTS, {"member": "pOut"}, {"field": "uuid"}], "DCE:one"),
            update("swc", "Ctl", [*RUNNABLE, {"field": "uuid"}], "DCE:one"),
        )

        assert _error(response) == "identity-conflict"
        assert "`ports/pOut`" in response["message"]
        assert "`runnables/Run`" in response["message"]

    def test_a_removed_elements_uuid_is_free(self, project: Path) -> None:
        held = _ctl(project)["uuid"]

        commit(project, remove("swc", "Ctl"), create("swc", "Other", {**application_component("Other"), "uuid": held}))

        assert read(project, "swc", "Other")["uuid"] == held

    def test_an_event_is_removed_by_its_value_without_its_uuid(self, project: Path) -> None:
        commit(project, remove("swc", "Ctl", [*EVENTS, {"member": TIMING}]))

        assert _ctl(project)["runnables"][0]["events"] == []

    def test_an_appended_duplicate_event_gets_a_fresh_uuid_and_the_existing_keeps_its_own(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        held = _ctl(project)["runnables"][0]["events"][0]["uuid"]

        commit(project, create("swc", "Ctl", dict(TIMING), [*EVENTS, {"member": TIMING}]))

        events = _ctl(project)["runnables"][0]["events"]
        assert [event["uuid"] for event in events] == [held, fixed_uuids[-1]]

    def test_pass_b_applies_a_uuid_update_and_still_refuses_another_immutable_field(self, project: Path) -> None:
        response = refused(
            project,
            update("swc", "Ctl", [{"field": "uuid"}], None),
            update("swc", "Ctl", [{"field": "group"}], "chassis"),
        )

        assert _error(response) == "immutable-field"
        assert response["addresses"][0]["path"] == [{"field": "group"}]
        assert "repairs a duplicate only" not in response["message"]

    def test_a_paired_rename_never_inherits_a_uuid_another_surviving_address_holds(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        commit(project, _component("Twin", description="twin"))
        held = _ctl(project)
        _edit(project, "swc", "Twin", lambda document: document.update(uuid=held["uuid"]), **GROUP)
        renamed = {**without_uuids(held), "name": "Ctl2"}

        # The twin still holds the value, so the renamed element is minted for, which repairs the duplicate.
        commit(project, remove("swc", "Ctl"), create("swc", "Ctl2", renamed))

        ctl2 = read(project, "swc", "Ctl2")
        assert ctl2["uuid"] == fixed_uuids[-1]
        assert _uuids(ctl2)[1:] == _uuids(held)[1:]
        assert read(project, "swc", "Twin")["uuid"] == held["uuid"]

    def test_a_paired_rename_inherits_a_uuid_its_only_other_holder_gives_up(self, project: Path) -> None:
        commit(project, _component("Twin", description="twin"))
        held = _ctl(project)["uuid"]
        _edit(project, "swc", "Twin", lambda document: document.update(uuid=held), **GROUP)
        renamed = {**without_uuids(_ctl(project)), "name": "Ctl2"}

        commit(project, remove("swc", "Ctl"), create("swc", "Ctl2", renamed), remove("swc", "Twin"))

        assert read(project, "swc", "Ctl2")["uuid"] == held


class TestTheDuplicateAndItsRepair:
    @pytest.fixture
    def duplicated(self, project: Path) -> tuple[Path, str]:
        """``Twin`` holds ``Ctl``'s UUID, copied by hand."""
        commit(project, _component("Twin", description="twin"))
        held = _ctl(project)["uuid"]
        _edit(project, "swc", "Twin", lambda document: document.update(uuid=held), **GROUP)
        return project, held

    def test_an_unrelated_change_set_is_refused_while_the_duplicate_stands(self, duplicated: tuple[Path, str]) -> None:
        project, _held = duplicated

        response = refused(project, update("swc", "Ctl", [{"field": "description"}], "unrelated"))

        assert _error(response) == "consistency-violation"

    def test_a_clear_on_one_holder_commits_and_mints(
        self, duplicated: tuple[Path, str], fixed_uuids: list[str]
    ) -> None:
        project, held = duplicated

        commit(project, update("swc", "Twin", [{"field": "uuid"}], None))

        assert read(project, "swc", "Twin")["uuid"] == fixed_uuids[-1]
        assert _ctl(project)["uuid"] == held

    def test_a_stated_fresh_value_on_one_holder_commits(self, duplicated: tuple[Path, str]) -> None:
        project, held = duplicated

        commit(project, update("swc", "Twin", [{"field": "uuid"}], "DCE:fresh"))

        assert (read(project, "swc", "Twin")["uuid"], _ctl(project)["uuid"]) == ("DCE:fresh", held)

    def test_a_repair_stating_a_value_another_address_holds_is_identity_conflict(
        self, duplicated: tuple[Path, str]
    ) -> None:
        project, held = duplicated
        port = _ctl(project)["ports"][0]["uuid"]

        response = refused(project, update("swc", "Twin", [{"field": "uuid"}], port))

        assert _error(response) == "identity-conflict"
        # Left out, the duplicate would stand and refuse the change set; a clear is what repairs it.
        assert response["message"].startswith("clear 'uuid' with an update that states it null, and a fresh one ")
        commit(project, update("swc", "Twin", [{"field": "uuid"}], None))
        assert read(project, "swc", "Twin")["uuid"] not in (None, held, port)

    @pytest.mark.parametrize("verb", ["create", "remove"])
    def test_a_verb_at_the_uuid_of_a_holder_names_the_clear_that_repairs_it(
        self, duplicated: tuple[Path, str], verb: str
    ) -> None:
        project, held = duplicated
        at = ("swc", "Twin", [{"field": "uuid"}])

        response = refused(project, remove(*at) if verb == "remove" else create("swc", "Twin", "DCE:x", at[2]))

        assert _error(response) == "schema-violation"
        assert response["message"].startswith(
            f"leave this operation out to keep '{held}', or, where another element or member holds it too, update it "
            "at this address to null"
        )
        commit(project, update(*at, None))
        assert read(project, "swc", "Twin")["uuid"] not in (None, held)

    def test_a_renamed_holder_of_a_duplicate_is_promised_no_value_it_does_not_get(
        self, duplicated: tuple[Path, str]
    ) -> None:
        project, held = duplicated
        value = {**without_uuids(read(project, "swc", "Twin")), "name": "Twin2"}
        port = _ctl(project)["ports"][0]["uuid"]

        response = refused(project, create("swc", "Twin2", {**value, "uuid": port}), remove("swc", "Twin"))

        assert _error(response) == "identity-conflict"
        assert response["message"].startswith(
            "leave 'uuid' out of the change, and this one gets a value nothing else holds; "
        )
        commit(project, create("swc", "Twin2", value), remove("swc", "Twin"))
        assert read(project, "swc", "Twin2")["uuid"] not in (None, held, port)

    @pytest.fixture
    def respelled(self, project: Path) -> tuple[Path, str]:
        """``Twin`` holds ``Ctl``'s UUID in another spelling, uppercase behind ``DCE:``, written by hand."""
        commit(project, _component("Twin", description="twin"))
        held = _ctl(project)["uuid"]
        _edit(project, "swc", "Twin", lambda document: document.update(uuid=f"DCE:{held.upper()}"), **GROUP)
        return project, held

    def test_a_respelled_duplicate_refuses_an_unrelated_change_set(self, respelled: tuple[Path, str]) -> None:
        project, _held = respelled

        response = refused(project, update("swc", "Ctl", [{"field": "description"}], "unrelated"))

        assert _error(response) == "consistency-violation"

    def test_a_stated_fresh_value_repairs_a_respelled_duplicate(self, respelled: tuple[Path, str]) -> None:
        project, held = respelled

        commit(project, update("swc", "Twin", [{"field": "uuid"}], "DCE:fresh"))

        assert (read(project, "swc", "Twin")["uuid"], _ctl(project)["uuid"]) == ("DCE:fresh", held)

    def test_an_events_update_restating_a_fresh_value_repairs_a_shared_event_uuid(self, project: Path) -> None:
        commit(project, _component("Twin", description="twin"))
        held = _ctl(project)["runnables"][0]["events"][0]["uuid"]

        def share(document: dict[str, Any]) -> None:
            document["runnables"][0]["events"][0]["uuid"] = held

        _edit(project, "swc", "Twin", share, **GROUP)

        response = commit(project, update("swc", "Twin", EVENTS, [{**TIMING, "uuid": "DCE:fresh"}]))

        assert read(project, "swc", "Twin")["runnables"][0]["events"][0]["uuid"] == "DCE:fresh"
        (entry,) = response["delta"]
        assert entry["operation"] == "update"
        assert entry["address"]["path"] == [*EVENTS, {"member": TIMING}, {"field": "uuid"}]
        assert (entry["before"], entry["after"]) == (held, "DCE:fresh")

    def test_a_whole_member_update_stating_its_uuid_null_is_a_clear(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        commit(project, _component("Twin", description="twin"))
        held = _ctl(project)["ports"][0]
        _edit(project, "swc", "Twin", lambda document: document["ports"][0].update(uuid=held["uuid"]), **GROUP)
        port = [*PORTS, {"member": "pOut"}]

        commit(project, update("swc", "Twin", port, {**read(project, "swc", "Twin")["ports"][0], "uuid": None}))

        assert read(project, "swc", "Twin")["ports"][0]["uuid"] == fixed_uuids[-1]
        assert _ctl(project)["ports"][0]["uuid"] == held["uuid"]

    def test_a_collection_update_stating_a_members_uuid_null_is_a_clear(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        commit(project, _component("Twin", description="twin"))
        held = _ctl(project)["ports"][0]["uuid"]
        _edit(project, "swc", "Twin", lambda document: document["ports"][0].update(uuid=held), **GROUP)
        ports = [{**port, "uuid": None} for port in read(project, "swc", "Twin")["ports"]]

        commit(project, update("swc", "Twin", PORTS, ports))

        assert read(project, "swc", "Twin")["ports"][0]["uuid"] == fixed_uuids[-1]

    @pytest.mark.parametrize("cleared_first", [False, True])
    def test_of_two_equal_events_only_the_occurrence_stating_null_is_cleared(
        self, project: Path, fixed_uuids: list[str], cleared_first: bool
    ) -> None:
        commit(project, create("swc", "Ctl", dict(TIMING), [*EVENTS, {"member": TIMING}]))
        held = _ctl(project)["runnables"][0]["events"][0]["uuid"]

        def share(document: dict[str, Any]) -> None:
            document["runnables"][0]["events"][1]["uuid"] = held

        _edit(project, "swc", "Ctl", share, **GROUP)
        events = [dict(TIMING), {**TIMING, "uuid": None}]
        if cleared_first:
            events.reverse()

        commit(project, update("swc", "Ctl", EVENTS, events))

        expected = [held, fixed_uuids[-1]]
        if cleared_first:
            expected.reverse()
        assert [event["uuid"] for event in _ctl(project)["runnables"][0]["events"]] == expected

    def test_a_clear_survives_a_later_remove_of_the_equal_occurrence_before_it(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        commit(project, create("swc", "Ctl", dict(TIMING), [*EVENTS, {"member": TIMING}]))
        held = _ctl(project)["runnables"][0]["events"][0]["uuid"]

        def share(document: dict[str, Any]) -> None:
            document["runnables"][0]["events"][1]["uuid"] = held

        _edit(project, "swc", "Ctl", share, **GROUP)

        commit(
            project,
            update("swc", "Ctl", EVENTS, [dict(TIMING), {**TIMING, "uuid": None}]),
            remove("swc", "Ctl", [*EVENTS, {"member": TIMING}]),
        )

        assert [event["uuid"] for event in _ctl(project)["runnables"][0]["events"]] == [fixed_uuids[-1]]

    @pytest.fixture
    def three_equal(self, project: Path) -> tuple[Path, str]:
        """``Ctl``'s runnable holds three equal timing events, the first two sharing one UUID by a hand edit."""
        commit(
            project,
            create("swc", "Ctl", dict(TIMING), [*EVENTS, {"member": TIMING}]),
            create("swc", "Ctl", dict(TIMING), [*EVENTS, {"member": TIMING}]),
        )
        held = _ctl(project)["runnables"][0]["events"][0]["uuid"]

        def share(document: dict[str, Any]) -> None:
            document["runnables"][0]["events"][1]["uuid"] = held

        _edit(project, "swc", "Ctl", share, **GROUP)
        return project, held

    def test_a_clear_and_the_occurrences_after_it_survive_a_later_remove_before_them(
        self, three_equal: tuple[Path, str], fixed_uuids: list[str]
    ) -> None:
        project, held = three_equal
        third = _ctl(project)["runnables"][0]["events"][2]["uuid"]

        commit(
            project,
            update("swc", "Ctl", EVENTS, [dict(TIMING), {**TIMING, "uuid": None}, dict(TIMING)]),
            remove("swc", "Ctl", [*EVENTS, {"member": TIMING}]),
        )

        assert [event["uuid"] for event in _ctl(project)["runnables"][0]["events"]] == [fixed_uuids[-1], third]

    def test_a_remove_of_the_cleared_occurrence_itself_leaves_the_others_their_own(
        self, three_equal: tuple[Path, str], fixed_uuids: list[str]
    ) -> None:
        project, held = three_equal
        third = _ctl(project)["runnables"][0]["events"][2]["uuid"]

        commit(
            project,
            update("swc", "Ctl", EVENTS, [{**TIMING, "uuid": None}, dict(TIMING), dict(TIMING)]),
            remove("swc", "Ctl", [*EVENTS, {"member": TIMING}]),
        )

        assert [event["uuid"] for event in _ctl(project)["runnables"][0]["events"]] == [held, third]

    def test_a_clear_survives_a_later_create_of_an_equal_occurrence(
        self, three_equal: tuple[Path, str], fixed_uuids: list[str]
    ) -> None:
        project, held = three_equal

        commit(
            project,
            update("swc", "Ctl", EVENTS, [dict(TIMING), {**TIMING, "uuid": None}, dict(TIMING)]),
            create("swc", "Ctl", dict(TIMING), [*EVENTS, {"member": TIMING}]),
        )

        uuids = [event["uuid"] for event in _ctl(project)["runnables"][0]["events"]]
        assert uuids.count(held) == 1
        assert len(set(uuids)) == 4

    @pytest.fixture
    def two_equal(self, project: Path) -> tuple[Path, str]:
        """``Ctl``'s runnable holds two equal timing events sharing one UUID by a hand edit."""
        commit(project, create("swc", "Ctl", dict(TIMING), [*EVENTS, {"member": TIMING}]))
        held = _ctl(project)["runnables"][0]["events"][0]["uuid"]

        def share(document: dict[str, Any]) -> None:
            document["runnables"][0]["events"][1]["uuid"] = held

        _edit(project, "swc", "Ctl", share, **GROUP)
        return project, held

    @pytest.mark.parametrize("cleared_first", [False, True])
    @pytest.mark.parametrize("at", ["runnable", "runnables"])
    def test_a_clear_stated_inside_a_replaced_runnable_clears_that_event_alone(
        self, two_equal: tuple[Path, str], fixed_uuids: list[str], cleared_first: bool, at: str
    ) -> None:
        project, held = two_equal
        events = [dict(TIMING), {**TIMING, "uuid": None}]
        if cleared_first:
            events.reverse()
        runnable = {**_ctl(project)["runnables"][0], "events": events}
        operation = (
            update("swc", "Ctl", RUNNABLE, runnable)
            if at == "runnable"
            else update("swc", "Ctl", [{"field": "runnables"}], [runnable])
        )

        commit(project, operation)

        expected = [held, fixed_uuids[-1]]
        if cleared_first:
            expected.reverse()
        assert [event["uuid"] for event in _ctl(project)["runnables"][0]["events"]] == expected

    def test_a_replaced_runnable_omitting_its_events_uuids_restores_them(self, project: Path) -> None:
        slower = {**TIMING, "period": 0.02}
        commit(project, create("swc", "Ctl", slower, [*EVENTS, {"member": slower}]))
        before = _ctl(project)["runnables"][0]
        events = [{key: value for key, value in event.items() if key != "uuid"} for event in reversed(before["events"])]

        commit(project, update("swc", "Ctl", RUNNABLE, {**before, "events": events}))

        after = _ctl(project)["runnables"][0]["events"]
        assert [event["uuid"] for event in after] == [event["uuid"] for event in reversed(before["events"])]

    def test_a_clear_stated_on_an_argument_inside_a_replaced_operation_is_a_clear(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        def server(name: str) -> dict[str, Any]:
            argument = {"name": "arg", "direction": "in", "implementation_type": "float32"}
            value = {"name": name, "kind": "client_server", "operations": [{"name": "Get", "arguments": [argument]}]}
            return create("interfaces", name, value)

        commit(project, server("IServer"), server("ITwin"))
        held = read(project, "interfaces", "IServer")["operations"][0]["arguments"][0]["uuid"]
        _edit(
            project,
            "interfaces",
            "ITwin",
            lambda document: document["operations"][0]["arguments"][0].update(uuid=held),
        )
        operation = read(project, "interfaces", "ITwin")["operations"][0]
        cleared = {**operation, "arguments": [{**operation["arguments"][0], "uuid": None}]}

        commit(project, update("interfaces", "ITwin", [{"field": "operations"}, {"member": "Get"}], cleared))

        assert read(project, "interfaces", "ITwin")["operations"][0]["arguments"][0]["uuid"] == fixed_uuids[-1]
        assert read(project, "interfaces", "IServer")["operations"][0]["arguments"][0]["uuid"] == held

    @pytest.mark.parametrize("value", [None, "DCE:changed"])
    def test_a_clear_or_a_change_where_nobody_else_holds_the_value_is_immutable_field(
        self, duplicated: tuple[Path, str], value: str | None
    ) -> None:
        project, _held = duplicated

        response = refused(project, update("swc", "Ctl", [*PORTS, {"member": "pOut"}, {"field": "uuid"}], value))

        assert _error(response) == "immutable-field"
        assert response["addresses"][0]["path"][-1] == {"field": "uuid"}


class TestSettingWhereNoneIsHeld:
    @pytest.fixture
    def bare(self, project: Path) -> Path:
        """``Ctl``'s file with no ``uuid`` key at any depth, as a model written before the field existed."""
        _edit(project, "swc", "Ctl", _strip, **GROUP)
        return project

    def test_an_update_on_an_element_and_a_member_holding_none_commits(self, bare: Path) -> None:
        commit(
            bare,
            update("swc", "Ctl", [{"field": "uuid"}], "DCE:ctl"),
            update("swc", "Ctl", [*PORTS, {"member": "pOut"}, {"field": "uuid"}], "DCE:port"),
        )

        ctl = _ctl(bare)
        assert (ctl["uuid"], ctl["ports"][0]["uuid"], ctl["runnables"][0]["uuid"]) == ("DCE:ctl", "DCE:port", None)

    def test_setting_a_value_another_address_holds_is_identity_conflict(self, bare: Path) -> None:
        held = read(bare, "interfaces", "ISpeed")["uuid"]

        response = refused(bare, update("swc", "Ctl", [{"field": "uuid"}], held))

        assert _error(response) == "identity-conflict"
        assert response["message"].startswith(
            "leave 'uuid' out of the change, and this one stays without, or state a value nothing else holds; "
        )
        commit(bare, update("swc", "Ctl", [{"field": "description"}], "x"))
        assert _ctl(bare)["uuid"] is None
        commit(bare, update("swc", "Ctl", [{"field": "uuid"}], "DCE:free"))
        assert _ctl(bare)["uuid"] == "DCE:free"

    def test_a_member_sent_again_without_the_taken_value_keeps_its_other_fields(self, bare: Path) -> None:
        """An update replaces the whole port, so the text asks for the rest; a create and an element have none."""
        held = read(bare, "interfaces", "ISpeed")["uuid"]
        commit(bare, update("swc", "Ctl", [*PORTS, {"member": "pOut"}, {"field": "description"}], "Kept."))
        _edit(bare, "swc", "Ctl", _strip, **GROUP)
        port = _ctl(bare)["ports"][0]
        short = {name: port[name] for name in ("name", "direction", "interface")}
        new = {**short, "name": "pNew", "uuid": held}

        message = refused(bare, update("swc", "Ctl", [*PORTS, {"member": "pOut"}], {**short, "uuid": held}))["message"]

        assert message.index("leave 'uuid' out") < message.index(REST_AS_HELD) < message.index("is held by")
        for other in (
            update("swc", "Ctl", [{"field": "uuid"}], held),
            create("swc", "Ctl", new, [*PORTS, {"member": "pNew"}]),
        ):
            assert REST_AS_HELD not in refused(bare, other)["message"]

    def test_an_event_stating_a_taken_value_is_told_the_same(self, bare: Path) -> None:
        held = read(bare, "interfaces", "ISpeed")["uuid"]

        response = refused(bare, update("swc", "Ctl", EVENTS, [{**TIMING, "uuid": held}]))

        assert _error(response) == "identity-conflict"
        assert response["message"].startswith("leave 'uuid' out of the change, and this one stays without, ")
        commit(
            bare, update("swc", "Ctl", EVENTS, [dict(TIMING)]), update("swc", "Ctl", [{"field": "description"}], "x")
        )
        assert _ctl(bare)["runnables"][0]["events"][0]["uuid"] is None

    def test_a_whole_events_update_restating_two_equal_events_gives_each_its_own(self, bare: Path) -> None:
        commit(bare, create("swc", "Ctl", dict(TIMING), [*EVENTS, {"member": TIMING}]))
        _edit(bare, "swc", "Ctl", _strip, **GROUP)

        commit(bare, update("swc", "Ctl", EVENTS, [{**TIMING, "uuid": "DCE:e1"}, {**TIMING, "uuid": "DCE:e2"}]))

        assert [event["uuid"] for event in _ctl(bare)["runnables"][0]["events"]] == ["DCE:e1", "DCE:e2"]

    def test_an_event_replaced_by_one_of_another_value_is_minted_for(
        self, project: Path, fixed_uuids: list[str]
    ) -> None:
        held = _ctl(project)["runnables"][0]["events"][0]["uuid"]
        changed = {"type": "timing", "period": 0.02}

        commit(
            project,
            remove("swc", "Ctl", [*EVENTS, {"member": TIMING}]),
            create("swc", "Ctl", changed, [*EVENTS, {"member": changed}]),
        )

        (event,) = _ctl(project)["runnables"][0]["events"]
        assert event["uuid"] == fixed_uuids[-1] != held

    def test_restating_an_event_with_a_changed_held_value_is_immutable_field(self, project: Path) -> None:
        response = refused(project, update("swc", "Ctl", EVENTS, [{**TIMING, "uuid": "DCE:changed"}]))

        assert _error(response) == "immutable-field"


def _strip(document: dict[str, Any]) -> None:
    """Remove every ``uuid`` key of a stored document, in place."""
    stripped = without_uuids(document)
    document.clear()
    document.update(stripped)


class TestBounds:
    def test_a_change_set_touching_one_element_leaves_every_untouched_element_as_it_was(self, project: Path) -> None:
        _edit(project, "interfaces", "ISpeed", _strip)
        untouched = stored_path(project, "interfaces", "ISpeed").read_bytes()

        commit(project, update("swc", "Ctl", [{"field": "description"}], "touched"))

        assert stored_path(project, "interfaces", "ISpeed").read_bytes() == untouched

    def test_the_review_renders_the_minted_values(self, project: Path, fixed_uuids: list[str]) -> None:
        proposals: list[ChangeSetProposal] = []
        baseline = handle_request({"operation": "discover", "form": "baseline"}, project=project)["baseline"]
        operation = create(
            "swc", "Ctl", {"name": "pIn", "direction": "require", "interface": "ISpeed"}, [*PORTS, {"member": "pIn"}]
        )
        request = {"operation": "change_set", "baseline": baseline, "intent": "add a port", "operations": [operation]}

        def review(proposal: ChangeSetProposal) -> ApprovalDecision:
            proposals.append(proposal)
            return ApprovalDecision(change_set_id=proposal.change_set_id, baseline=proposal.baseline, approved=False)

        assert handle_request(request, project=project, host=HostChannel(review=review))["status"] == "abandoned"
        assert fixed_uuids[-1] in delta_review(proposals[0]).text

    def test_diff_and_query_match_an_event_with_and_without_its_uuid_alike(self, project: Path) -> None:
        model_root = project / "model"
        old = load_snapshot(str(model_root))

        def change(document: dict[str, Any]) -> None:
            document["runnables"][0]["events"][0]["uuid"] = "DCE:edited"

        _edit(project, "swc", "Ctl", change, **GROUP)
        diff = diff_snapshots(old, load_snapshot(str(model_root)))
        rendered = format_diff(diff)
        (row,) = slice_layer(load_model_state(model_root), "swc", members="runnables.events").identities

        assert "uuid" in rendered
        assert "DCE:edited" in rendered
        (changed,) = diff.swcs.changed
        assert _collection_entries(changed) == {"added": 0, "removed": 0}
        assert "uuid" not in str(row)
        assert read(project, "swc", "Ctl")["runnables"][0]["events"][0]["uuid"] == "DCE:edited"
        addressed = {
            "operation": "read",
            "address": {
                "layer": "swc",
                "element": "Ctl",
                "path": [*EVENTS, {"member": {**TIMING, "uuid": "DCE:edited"}}],
            },
        }
        bare = {
            "operation": "read",
            "address": {"layer": "swc", "element": "Ctl", "path": [*EVENTS, {"member": TIMING}]},
        }
        assert handle_request(addressed, project=project)["value"] == handle_request(bare, project=project)["value"]


def _collection_entries(item: Any) -> dict[str, int]:
    """How many items every collection change under *item* adds and removes, at any depth."""
    counts = {"added": 0, "removed": 0}
    for change in item.collection_changes:
        counts["added"] += len(change.added)
        counts["removed"] += len(change.removed)
        for nested in change.changed:
            for side, count in _collection_entries(nested).items():
                counts[side] += count
    return counts
