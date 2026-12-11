"""The need ids SWCraft generates are built from a usable UUID, and every element need carries the UUID it holds.

The models are committed through the editing engine under ``fixed_uuids``, for every test of the module, so a UUID
the engine mints is known; a UUID an import would carry in another spelling (uppercase, ``DCE:``, free-form) is stated
on the create. An id that comes
from Sphinx-Needs -- a requirement's -- is never replaced, and the two collision refusals stay.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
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
    sender_receiver,
    stored_path,
    timed_runnable,
)
from fixed_uuids import without_uuids
from swcraft_tools.cli import main
from swcraft_tools.writer.needs_export import NeedsExportRefused, build_needs_json, usable_uuid
from swcraft_tools.yaml_load import load_yaml_document

#: Three UUIDs in their canonical form, one per published holder of a component.
SWC_UUID = "0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0"
PORT_UUID = "1a2b3c4d-5e6f-4a0b-9c1d-2e3f4a5b6c7d"
RUN_UUID = "9f8e7d6c-5b4a-4321-8fed-cba987654321"

#: The link every published element of a test carries.
LINKED = ["AR-1@1"]


@pytest.fixture(autouse=True)
def _minted(fixed_uuids: list[str]) -> list[str]:
    """Every test of the module mints through ``fixed_uuids``, so no created element holds a random UUID."""
    return fixed_uuids


def _value(fields: Mapping[str, Any], uuid: str | None) -> dict[str, Any]:
    return {**fields, "uuid": uuid} if uuid is not None else dict(fields)


def _brake(swc: str | None, port: str | None, run: str | None) -> dict[str, Any]:
    """The component ``Brake``, its port ``pReq`` and its runnable ``Run`` each linked, each with the UUID given."""
    port_value = _value({"name": "pReq", "direction": "provide", "interface": "IReq", "satisfies": LINKED}, port)
    run_value = _value({**timed_runnable("Run"), "satisfies": LINKED}, run)
    return application_component(
        "Brake", **_value({"satisfies": LINKED, "ports": [port_value], "runnables": [run_value]}, swc)
    )


def _model(tmp_path: Path, *operations: dict[str, Any]) -> Path:
    """Commit the scaffold, ``AR-1``, the interface ``IReq`` and *operations*; return the project."""
    commit_on_scaffold(
        tmp_path / "model",
        *float32_types(),
        sender_receiver("IReq", "value", "float32"),
        requirement("AR-1", "Brake request", "The brake request is forwarded."),
        *operations,
    )
    return tmp_path


def _linked(layer: str, element: str, field: str, *values: str) -> list[dict[str, Any]]:
    """The ``create`` of each of *values* as a member of the link list *field* of *element*."""
    return [create(layer, element, value, [{"field": field}, {"member": value}]) for value in values]


def _derived(*values: str) -> list[dict[str, Any]]:
    return _linked(layer_of("requirement"), "AR-1", "derived_from", *values)


def _needs(project: Path) -> dict[str, dict[str, Any]]:
    document = json.loads(build_needs_json(str(project / "model"), "Demo"))
    return document["versions"][document["current_version"]]["needs"]


def _refusal(project: Path) -> str:
    with pytest.raises(NeedsExportRefused) as refused:
        build_needs_json(str(project / "model"), "Demo")
    return str(refused.value)


def _incoming(req_id: str) -> dict[str, Any]:
    """The ``create`` of an incoming requirement, as ``swcraft import requirements`` leaves one."""
    value = {
        "id": req_id,
        "title": f"Incoming {req_id}",
        "description": "From the requirements team.",
        "req_type": "req",
        "version": 1,
        "source": "external",
        "baseline": "2.3",
    }
    return create(layer_of("requirement"), req_id, value)


#: The spellings of one UUID that name it, each a value an import may carry as held.
SPELLINGS: dict[str, Callable[[str], str]] = {
    "bare": lambda value: value,
    "uppercase": str.upper,
    "DCE: prefix": lambda value: "DCE:" + value.upper(),
    "dce: prefix": lambda value: "dce:" + value,
}

#: Values that are no RFC 4122 UUID text, so their holder keeps the kind-and-name id.
NOT_USABLE = {
    "free text": "brake-controller [[1]]",
    "a foreign namespace": "XYZ:" + SWC_UUID,
    "no hyphens": SWC_UUID.replace("-", ""),
    "braces": "{" + SWC_UUID + "}",
    "surrounding space": " " + SWC_UUID,
    "one digit short": SWC_UUID[:-1],
}


class TestTheUsableTest:
    @pytest.mark.parametrize("spell", SPELLINGS.values(), ids=list(SPELLINGS))
    def test_a_spelling_of_a_uuid_is_its_lowercase_text(self, spell):
        assert usable_uuid(spell(SWC_UUID)) == SWC_UUID

    @pytest.mark.parametrize("value", [*NOT_USABLE.values(), "", None], ids=[*NOT_USABLE, "empty", "none"])
    def test_anything_else_is_not_usable(self, value):
        assert usable_uuid(value) is None


class TestTheUuidFormId:
    @pytest.mark.parametrize("spell", SPELLINGS.values(), ids=list(SPELLINGS))
    def test_a_component_its_port_and_its_runnable_publish_under_their_uuids(self, tmp_path, spell):
        project = _model(tmp_path, create("swc", "Brake", _brake(spell(SWC_UUID), spell(PORT_UUID), spell(RUN_UUID))))

        needs = _needs(project)

        assert sorted(needs) == sorted(["AR-1", f"SWC-{SWC_UUID}", f"PORT-{PORT_UUID}", f"RUN-{RUN_UUID}"])
        assert [needs[f"{prefix}-{value}"]["title"] for prefix, value in self._holders()] == [
            "Brake",
            "Brake.pReq",
            "Brake.Run",
        ]

    def test_a_minted_uuid_is_published_as_the_engine_wrote_it(self, tmp_path, fixed_uuids):
        project = _model(tmp_path, create("swc", "Brake", _brake(None, None, None)))
        brake = read(project, "swc", "Brake")

        expected = {
            f"SWC-{brake['uuid']}",
            f"PORT-{brake['ports'][0]['uuid']}",
            f"RUN-{brake['runnables'][0]['uuid']}",
        }

        assert expected <= set(_needs(project))
        assert {need_id.split("-", 1)[1] for need_id in expected} <= set(fixed_uuids)

    @pytest.mark.parametrize("value", NOT_USABLE.values(), ids=list(NOT_USABLE))
    def test_a_value_that_is_no_uuid_keeps_the_kind_and_name_id(self, tmp_path, value):
        project = _model(tmp_path, create("swc", "Brake", _brake(value, f"{value} port", f"{value} run")))

        assert sorted(_needs(project)) == ["AR-1", "PORT-Brake-pReq", "RUN-Brake-Run", "SWC-Brake"]

    def test_an_element_holding_no_uuid_keeps_the_kind_and_name_id(self, tmp_path):
        """The element's file stripped of its UUIDs by hand, as a model written before the field existed."""
        project = _model(tmp_path, create("swc", "Brake", _brake(SWC_UUID, PORT_UUID, RUN_UUID)))
        _strip_by_hand(project, "Brake")

        assert sorted(_needs(project)) == ["AR-1", "PORT-Brake-pReq", "RUN-Brake-Run", "SWC-Brake"]

    @pytest.mark.parametrize(
        ("operations", "need_id"),
        [
            ([sender_receiver("IFoo", "value", "float32")], "IF"),
            (
                [
                    create(
                        layer_of("client_server"),
                        "IOp",
                        {"name": "IOp", "kind": "client_server", "operations": [{"name": "Do"}]},
                    )
                ],
                "IF",
            ),
            ([create("compositions", "Sub", {"name": "Sub", "title": "A sub-composition"})], "COMP"),
        ],
        ids=["sender-receiver", "client-server", "composition"],
    )
    def test_an_interface_and_a_composition_publish_under_their_uuids(self, tmp_path, operations, need_id):
        (operation,) = operations
        layer, name = operation["address"]["layer"], operation["address"]["element"]
        stated = {**operation, "value": {**operation["value"], "uuid": SWC_UUID.upper(), "satisfies": LINKED}}
        project = _model(tmp_path, stated)

        need = _needs(project)[f"{need_id}-{SWC_UUID}"]

        assert (need["title"], need["uuid"]) == (name, SWC_UUID.upper()), layer

    @staticmethod
    def _holders() -> list[tuple[str, str]]:
        return [("SWC", SWC_UUID), ("PORT", PORT_UUID), ("RUN", RUN_UUID)]


class TestIdsFromSphinxNeeds:
    def test_requirement_ids_and_requirement_form_links_are_never_replaced(self, tmp_path):
        brake = _brake(SWC_UUID, PORT_UUID, RUN_UUID)
        brake["ports"][0]["satisfies"] = ["SYS-1@1", "AR-1@1"]
        project = _model(
            tmp_path,
            _incoming("SYS-1"),
            create("swc", "Brake", brake),
            *_derived("SYS-1@1"),
        )

        needs = _needs(project)

        assert "SYS-1" not in needs
        assert (needs["AR-1"]["id"], needs["AR-1"]["derived_from"]) == ("AR-1", ["SYS-1"])
        assert needs[f"PORT-{PORT_UUID}"]["satisfies"] == ["SYS-1", "AR-1"]
        assert "uuid" not in needs["AR-1"]


class TestTheUuidField:
    @pytest.mark.parametrize("value", [SWC_UUID, "DCE:" + SWC_UUID.upper(), "brake [[1]]"], ids=["bare", "dce", "free"])
    def test_every_element_need_carries_its_uuid_as_held(self, tmp_path, value):
        port, run = value.replace(SWC_UUID, PORT_UUID) + " p", value.replace(SWC_UUID, RUN_UUID) + " r"
        project = _model(tmp_path, create("swc", "Brake", _brake(value, port, run)))

        held = {need["title"]: need.get("uuid") for need in _needs(project).values()}

        assert held == {"Brake request": None, "Brake": value, "Brake.pReq": port, "Brake.Run": run}

    def test_a_task_a_hardware_element_an_external_stub_and_a_requirement_carry_none(self, tmp_path, fixed_uuids):
        task = {"name": "T10", "period": 0.01, "priority": 5, "partition": "P0", "satisfies": LINKED}
        stub = {
            "name": "IExt",
            "kind": "external_interface",
            "external_ref": "/Ext/IExt",
            "external_dest": "SENDER-RECEIVER-INTERFACE",
            "satisfies": LINKED,
        }
        project = _model(
            tmp_path,
            *partition_operations("P0"),
            create("tasks", "T10", task),
            create(layer_of("external_interface"), "IExt", stub),
            *_linked(layer_of("processor"), "CPU", "satisfies", *LINKED),
        )

        needs = _needs(project)

        assert sorted(needs) == ["AR-1", "HW-CPU", "IF-IExt", "TASK-T10"]
        assert [need_id for need_id, need in needs.items() if "uuid" in need] == []


class TestTheLinks:
    def test_an_element_form_derived_from_links_to_the_uuid_form_id(self, tmp_path):
        task = {"name": "T10", "period": 0.01, "priority": 5, "partition": "P0"}
        project = _model(
            tmp_path,
            *partition_operations("P0"),
            create("tasks", "T10", task),
            create("swc", "Brake", _brake(SWC_UUID, PORT_UUID, RUN_UUID)),
            *_derived("swc:Brake", "task:T10"),
        )

        requirement_need = _needs(project)["AR-1"]

        assert requirement_need["derived_from"] == [f"SWC-{SWC_UUID}", "TASK-T10"]

    def test_the_published_ids_survive_a_rename(self, tmp_path, fixed_uuids):
        """The component, its port and its runnable renamed in one change set, every site naming them updated."""
        project = _model(tmp_path, create("swc", "Brake", _brake(None, None, None)))
        commit(project, *_derived("swc:Brake"))
        before = _needs(project)
        brake = read(project, "swc", "Brake")
        renamed = {
            **brake,
            "name": "Stop",
            "ports": [{**brake["ports"][0], "name": "pStop"}],
            "runnables": [{**brake["runnables"][0], "name": "Act"}],
        }

        commit(
            project,
            remove("swc", "Brake"),
            create("swc", "Stop", renamed),
            remove(layer_of("requirement"), "AR-1", [{"field": "derived_from"}, {"member": "swc:Brake"}]),
            *_derived("swc:Stop"),
        )
        after = _needs(project)

        assert before["AR-1"]["derived_from"] == after["AR-1"]["derived_from"] == [f"SWC-{brake['uuid']}"]
        assert _by_title(after) == {
            "Brake request": "AR-1",
            "Stop": _by_title(before)["Brake"],
            "Stop.pStop": _by_title(before)["Brake.pReq"],
            "Stop.Act": _by_title(before)["Brake.Run"],
        }


def _strip_by_hand(project: Path, component: str) -> None:
    """Remove every ``uuid`` of *component*'s file by hand, as a model written before the field existed."""
    path = stored_path(project, "swc", component, group="body")
    document = without_uuids(load_yaml_document(path.read_text(encoding="utf-8")))
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def _derive_by_hand(project: Path, *values: str) -> None:
    """Give ``AR-1`` the ``derived_from`` *values* by hand: a link to no element is one the engine refuses."""
    path = stored_path(project, layer_of("requirement"), "AR-1")
    document = load_yaml_document(path.read_text(encoding="utf-8"))
    document["derived_from"] = list(values)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def _by_title(needs: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    return {need["title"]: need_id for need_id, need in needs.items()}


def _respelled(tmp_path: Path) -> Path:
    """``Brake`` holds :data:`SWC_UUID` uppercase, ``Clutch`` behind ``DCE:``, by hand: the engine refuses it."""
    first = application_component("Brake", uuid=SWC_UUID.upper(), satisfies=LINKED)
    project = _model(
        tmp_path,
        create("swc", "Brake", first),
        create("swc", "Clutch", application_component("Clutch", satisfies=LINKED)),
    )
    path = stored_path(project, "swc", "Clutch", group="body")
    document = load_yaml_document(path.read_text(encoding="utf-8"))
    document["uuid"] = "DCE:" + SWC_UUID
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")
    return project


class TestTheCollisions:
    def test_two_spellings_of_one_uuid_are_two_needs_under_one_id_naming_both(self, tmp_path):
        project = _respelled(tmp_path)

        assert _refusal(project) == (
            f"the id SWC-{SWC_UUID} would be taken by more than one need: element SWC-{SWC_UUID} (Brake), "
            f"element SWC-{SWC_UUID} (Clutch), which hold different spellings of one UUID: give one of them a new "
            "value with `swcraft uuid renew --element swc:Clutch`"
        )

    def test_the_named_repair_clears_the_refusal(self, tmp_path, fixed_uuids, monkeypatch, capsys):
        project = _respelled(tmp_path)
        repair = _refusal(project).rsplit("`", 2)[1].split()
        monkeypatch.setattr("sys.argv", [*repair, "--project", str(project / "swcraft.yaml")])

        main()

        assert capsys.readouterr().out.startswith("Renewed 1 UUID(s) in 1 element(s):")
        assert (read(project, "swc", "Brake")["uuid"], read(project, "swc", "Clutch")["uuid"]) == (
            SWC_UUID.upper(),
            fixed_uuids[-1],
        )
        assert sorted(_by_title(_needs(project))) == ["Brake", "Brake request", "Clutch"]

    def test_a_generated_id_equal_to_an_incoming_requirements_id_is_refused(self, tmp_path):
        incoming = f"SWC-{SWC_UUID}"
        project = _model(
            tmp_path,
            _incoming(incoming),
            create("swc", "Brake", application_component("Brake", uuid=SWC_UUID, satisfies=[f"{incoming}@1"])),
        )

        assert _refusal(project) == (
            f"element {incoming} (Brake) cannot be published: its id {incoming} is an incoming requirement's id, "
            "and the requirements team's own need would replace it in their build"
        )

    def test_a_dangling_element_link_whose_id_is_another_components_is_refused_naming_both(self, tmp_path):
        """``swc:<U>`` names no component, and ``SWC-<U>`` is the id of the component holding the UUID ``U``."""
        project = _model(
            tmp_path,
            create("swc", "Brake", application_component("Brake", uuid=SWC_UUID, satisfies=LINKED)),
        )
        _derive_by_hand(project, f"swc:{SWC_UUID}")

        assert _refusal(project) == (
            f"requirement AR-1 cannot be published: its derived_from names swc:{SWC_UUID}, which the model does "
            f"not hold, and the id it would link to, SWC-{SWC_UUID}, is element SWC-{SWC_UUID} (Brake)'s, so the "
            "unconfirmed link would resolve to that need"
        )

    def test_a_dangling_element_link_aliasing_no_need_stays_unconfirmed(self, tmp_path):
        project = _model(
            tmp_path,
            create("swc", "Brake", application_component("Brake", uuid=SWC_UUID, satisfies=LINKED)),
        )
        _derive_by_hand(project, f"swc:{PORT_UUID}", "swc:Ghost")

        assert _needs(project)["AR-1"]["derived_from_unconfirmed"] == [f"SWC-{PORT_UUID}", "SWC-Ghost"]

    def test_a_dangling_element_link_whose_id_is_an_incoming_requirements_is_refused(self, tmp_path):
        incoming = f"SWC-{SWC_UUID}"
        project = _model(tmp_path, _incoming(incoming))
        _derive_by_hand(project, f"swc:{SWC_UUID}")

        assert _refusal(project) == (
            f"requirement AR-1 cannot be published: its derived_from names swc:{SWC_UUID}, which the model does "
            f"not hold, and the id it would link to, {incoming}, is an incoming requirement's, so the unconfirmed "
            "link would resolve to the team's own need"
        )
