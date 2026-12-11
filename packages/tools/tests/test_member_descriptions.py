"""Seven member kinds carry an optional ``description``.

A runnable, a data element, an operation, an argument, an enum literal, a record field and an
implementation element each have ``description``: a string defaulting to ``""``, declared **last**
among its kind's original fields so existing files' key order and the published read order keep
their place. This module holds:

* **the contract and the schema**: each field is declared with the port's shape and sentence, last in
  its kind, and each class loads it and defaults it to ``""``;
* **the serializer**: ``writer/elements.element_to_dict``, which every write path dumps through, writes a
  described member with the key last, leaves an empty one out, keeps a stated UUID last and reloads equal;
* **the editing engine**: an edit of each shape that rewrites a component (a port, a runnable, an event, a
  memory budget set, changed and removed) keeps a runnable's description and declared cost it does not touch,
  and a create of an interface or an application type writes the descriptions it is given;
* **the component import's projection** of the seven.

What it does **not** reach: the importers' reading of a ``DESC`` into these fields, and the ARXML
writer, which writes each as its element's ``DESC`` (pinned by ``test_description_emission.py`` and
``test_model_contract_coverage_arxml.py``'s
``test_every_declared_description_is_written_and_only_the_stubs_rows_say_otherwise``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from engine_model import (
    commit,
    commit_on_scaffold,
    complete_component,
    create,
    float32_types,
    remove,
    sender_receiver,
    update,
)
from fixed_uuids import fixed_uuid, without_uuids
from model_contract_fixtures import load_contract
from model_files import model_element_path
from pydantic import BaseModel
from swcraft_tools.component_exchange.divergence import (
    projected_data_type,
    projected_interface,
    projected_swc,
)
from swcraft_tools.component_exchange.target_carry import carry_target_descriptions
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.schema import (
    CSArgument,
    CSInterface,
    CSOperation,
    DataElement,
    EnumDataType,
    EnumLiteral,
    ImplementationElement,
    ImplementationRecordDataType,
    RecordDataType,
    RecordField,
    Runnable,
    SRInterface,
    SWComponent,
)
from swcraft_tools.writer import write_element
from swcraft_tools.writer.elements import element_to_dict
from swcraft_tools.yaml_load import load_yaml_document

#: The seven fields, with the class each is bound to and the noun its sentence
#: names -- written out rather than read off the contract, since the contract
#: is what is under test.
FIELDS: dict[str, tuple[str, type, str]] = {
    "field:swc.runnable.description": ("kind:swc.runnable", Runnable, "runnable"),
    "field:interfaces.data_element.description": ("kind:interfaces.data_element", DataElement, "data element"),
    "field:interfaces.operation.description": ("kind:interfaces.operation", CSOperation, "operation"),
    "field:interfaces.argument.description": ("kind:interfaces.argument", CSArgument, "argument"),
    "field:application_types.enum_literal.description": (
        "kind:application_types.enum_literal",
        EnumLiteral,
        "enum literal",
    ),
    "field:application_types.record_field.description": (
        "kind:application_types.record_field",
        RecordField,
        "record field",
    ),
    "field:implementation_types.implementation_element.description": (
        "kind:implementation_types.implementation_element",
        ImplementationElement,
        "implementation element",
    ),
}

#: The smallest valid instance of each member class, before a description.
MINIMAL: dict[type, dict[str, Any]] = {
    Runnable: {"name": "Run"},
    DataElement: {"name": "speed", "implementation_type": "uint8"},
    CSOperation: {"name": "Read"},
    CSArgument: {"name": "value", "direction": "out", "implementation_type": "uint8"},
    EnumLiteral: {"name": "OFF", "value": 0},
    RecordField: {"name": "x", "type": "uint8"},
    ImplementationElement: {"name": "x", "type": "uint8"},
}

TEXT = "Free text, kept."


def _kinds() -> dict[str, dict[str, Any]]:
    return {kind["id"]: kind for layer in load_contract()["layers"] for kind in layer["kinds"]}


def _dump(document: dict[str, Any]) -> str:
    """The dump call every writer in the tree makes."""
    return yaml.safe_dump(document, default_flow_style=False, sort_keys=False)


# ---------------------------------------------------------------------------
# The contract and the schema
# ---------------------------------------------------------------------------


#: The fields appended after a ``description``: a data element's two properties, and a runnable's
#: ``symbol``, budget (``wcet``, ``wcet_type``) and trace link ``satisfies``, and every kind's AUTOSAR
#: ``uuid``. ``description`` stays the last field of the ones declared before them, which is what "last in
#: its kind" asserts below.
_APPENDED_AFTER_DESCRIPTION = frozenset(
    {"sw_impl_policy", "sw_calibration_access", "symbol", "wcet", "wcet_type", "satisfies", "uuid"}
)


#: What the contract says each is written as.
_WRITTEN = dict.fromkeys(
    FIELDS, "Written into the generated ARXML as the element's `DESC`, exactly as held; the empty default writes none."
) | {
    "field:application_types.enum_literal.description": (
        "Written into the generated ARXML as its `COMPU-SCALE`'s `DESC`, exactly as held; the empty default "
        "writes none."
    )
}


class TestTheContractDeclaresTheSevenFields:
    @pytest.mark.parametrize("field_id", sorted(FIELDS))
    def test_each_is_the_ports_shape_and_last_in_its_kind(self, field_id: str) -> None:
        kind_id, _cls, noun = FIELDS[field_id]
        fields = [f for f in _kinds()[kind_id]["fields"] if f["name"] not in _APPENDED_AFTER_DESCRIPTION]
        assert fields[-1] == {
            "id": field_id,
            "name": "description",
            "type": "string",
            "required": False,
            "default": "",
            "immutable": False,
            # The writer writes the text as a DESC.
            "description": f"Free text about the {noun}. {_WRITTEN[field_id]}",
        }

    def test_the_seven_are_every_description_the_minor_adds(self) -> None:
        declared = {
            field["id"]
            for kind in _kinds().values()
            for field in kind["fields"]
            if field["name"] == "description" and kind["id"] in {value[0] for value in FIELDS.values()}
        }
        assert declared == set(FIELDS)


class TestTheSchemaLoadsTheField:
    @pytest.mark.parametrize("field_id", sorted(FIELDS))
    def test_it_defaults_to_empty_and_loads_a_text(self, field_id: str) -> None:
        cls = FIELDS[field_id][1]
        assert cls.model_validate(MINIMAL[cls]).description == ""
        assert cls.model_validate({**MINIMAL[cls], "description": TEXT}).description == TEXT

    @pytest.mark.parametrize("field_id", sorted(FIELDS))
    def test_it_is_the_last_model_field(self, field_id: str) -> None:
        cls = FIELDS[field_id][1]
        assert [name for name in cls.model_fields if name not in _APPENDED_AFTER_DESCRIPTION][-1] == "description"


# ---------------------------------------------------------------------------
# The owners: one described member of each kind, and its undescribed twin
# ---------------------------------------------------------------------------


def _runnable(description: str = "") -> Runnable:
    return Runnable(name="Run", events=[], description=description)


def _sr(description: str = "") -> SRInterface:
    return SRInterface(
        name="ISpeed",
        kind="sender_receiver",
        data_elements=[DataElement(name="speed", implementation_type="uint8", init=0, description=description)],
    )


def _cs(description: str = "") -> CSInterface:
    return CSInterface(
        name="IRead",
        kind="client_server",
        operations=[
            CSOperation(
                name="Read",
                arguments=[
                    CSArgument(name="value", direction="out", implementation_type="uint8", description=description)
                ],
                description=description,
            )
        ],
    )


def _enum(description: str = "") -> EnumDataType:
    return EnumDataType(name="OnOff", kind="enum", literals=[EnumLiteral(name="OFF", value=0, description=description)])


def _record(description: str = "") -> RecordDataType:
    return RecordDataType(
        name="Point", kind="record", fields=[RecordField(name="x", type="uint8", description=description)]
    )


def _implementation_record(description: str = "") -> ImplementationRecordDataType:
    return ImplementationRecordDataType(
        name="Point_impl",
        kind="implementation_record",
        elements=[ImplementationElement(name="x", type="uint8", description=description)],
    )


def _with_uuids(element: Any, counter: list[int] | None = None) -> Any:
    """Return *element* with a :func:`fixed_uuid` stated on it and on every member whose kind declares the field."""
    counter = [0] if counter is None else counter
    update: dict[str, Any] = {}
    for name in type(element).model_fields:
        value = getattr(element, name)
        if isinstance(value, list) and value and isinstance(value[0], BaseModel):
            update[name] = [_with_uuids(member, counter) for member in value]
    if UUID_FIELD in type(element).model_fields:
        counter[0] += 1
        update[UUID_FIELD] = fixed_uuid(counter[0])
    return element.model_copy(update=update)


def _uuid_holders(value: Any) -> Any:
    """Yield every dict of a dumped document that carries a ``uuid`` key."""
    if isinstance(value, dict):
        if UUID_FIELD in value:
            yield value
        for member in value.values():
            yield from _uuid_holders(member)
    elif isinstance(value, list):
        for member in value:
            yield from _uuid_holders(member)


def _described_members(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Every member dict of a dumped owner that carries the member kinds' fields."""
    for key in ("data_elements", "literals", "fields", "elements"):
        if key in document:
            return list(document[key])
    operations = document.get("operations", [document] if "arguments" in document else None)
    if operations is not None:
        members: list[dict[str, Any]] = []
        for operation in operations:
            members.append(operation)
            members.extend(operation["arguments"])
        return members
    return [document]


# ---------------------------------------------------------------------------
# The derived serializer
# ---------------------------------------------------------------------------


OWNERS = {
    "runnable": _runnable,
    "data element": _sr,
    "operation and argument": _cs,
    "enum literal": _enum,
    "record field": _record,
    "implementation element": _implementation_record,
}


class TestTheDerivedSerializer:
    @pytest.mark.parametrize("owner", sorted(OWNERS))
    def test_a_described_member_writes_the_key_last_and_an_empty_one_none(self, owner: str) -> None:
        described = _described_members(element_to_dict(OWNERS[owner](TEXT)))
        assert described, owner
        for member in described:
            assert list(member)[-1] == "description"
            assert member["description"] == TEXT
        empty = _described_members(element_to_dict(OWNERS[owner]()))
        assert len(empty) == len(described), owner
        for member in empty:
            assert "description" not in member

    def test_write_element_round_trips_a_described_interface(self, tmp_path: Path) -> None:
        write_element(str(tmp_path), "interfaces/IRead.yaml", _cs(TEXT), create=True)
        text = (tmp_path / "interfaces" / "IRead.yaml").read_text(encoding="utf-8")
        assert CSInterface.model_validate(yaml.safe_load(text)) == _cs(TEXT)
        assert text.count("description: Free text, kept.") == 2


class TestTheSerializerKeepsStatedUuidsAndReloads:
    @pytest.mark.parametrize("owner", sorted(OWNERS))
    def test_a_stated_uuid_is_kept_last_on_the_owner_and_every_member(self, owner: str) -> None:
        written = element_to_dict(_with_uuids(OWNERS[owner](TEXT)))
        stated = list(_uuid_holders(written))
        assert stated, owner
        for member in stated:
            assert list(member)[-1] == UUID_FIELD, (owner, member)

    @pytest.mark.parametrize("owner", sorted(OWNERS))
    def test_the_owner_reloads_equal(self, owner: str) -> None:
        element = OWNERS[owner](TEXT)
        assert type(element).model_validate(yaml.safe_load(_dump(element_to_dict(element)))) == element


# ---------------------------------------------------------------------------
# An engine edit of a component, and the engine's creates
# ---------------------------------------------------------------------------


#: The component the edits rewrite: ``Described`` carries a description, ``Costed`` a declared cost.
_CARRIER: dict[str, Any] = {
    "name": "Carrier",
    "type": "application",
    "group": "body",
    "ports": [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}],
    "runnables": [
        {"name": "Described", "events": [{"type": "timing", "period": 0.01}], "description": TEXT},
        {"name": "Costed", "events": [{"type": "timing", "period": 0.01}], "wcet": "250us", "wcet_type": "gross"},
    ],
}

_ADVISORY_RAM: dict[str, Any] = {
    "name": "RAM0",
    "kind": "memory",
    "type": "RAM",
    "size": 4096,
    "accessible": ["CORE0"],
    "threshold": 0.8,
    "enforcement": "advisory",
}


def _other(*steps: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"field": "runnables"}, {"member": "Other"}, *steps]


def _other_event(event: dict[str, Any]) -> dict[str, Any]:
    return create("swc", "Carrier", event, _other({"field": "events"}, {"member": event}))


_OTHER = create("swc", "Carrier", {"name": "Other"}, _other())
_BUDGET = create("swc", "Carrier", 64, [{"field": "memory"}, {"key": "RAM0"}])

#: An engine edit of each shape a narrow writer rewrote an existing component in: ``(setup, edit)``, committed
#: in turn.
COMPONENT_EDITS: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {
    "add-port": (
        [],
        create(
            "swc",
            "Carrier",
            {"name": "pSecond", "direction": "provide", "interface": "ISpeed"},
            [{"field": "ports"}, {"member": "pSecond"}],
        ),
    ),
    "add-runnable": ([], _OTHER),
    "add-timing-event": ([_OTHER], _other_event({"type": "timing", "period": 0.02})),
    "add-init-event": ([_OTHER], _other_event({"type": "init"})),
    "set-memory-budget": ([_BUDGET], update("swc", "Carrier", [{"field": "memory"}, {"key": "RAM0"}], 128)),
    "remove-memory-budget": ([_BUDGET], remove("swc", "Carrier", [{"field": "memory"}, {"key": "RAM0"}])),
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """``Carrier`` as :data:`_CARRIER` over ``float32`` and ``ISpeed``, an advisory ``RAM0`` on ``CORE0``."""
    commit_on_scaffold(
        tmp_path / "model",
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        create("application_types", "Phys", {"name": "Phys", "kind": "application_type"}),
        create("hardware", "CORE0", {"name": "CORE0", "kind": "core", "threshold": 1.0, "enforcement": "advisory"}),
        create("hardware", "RAM0", _ADVISORY_RAM),
        create("swc", "Carrier", complete_component(_CARRIER)),
    )
    return tmp_path


def _carrier_runnables(project: Path) -> dict[str, dict[str, Any]]:
    path = project / "model" / "swc" / "body" / "Carrier.yaml"
    return {
        runnable["name"]: runnable for runnable in load_yaml_document(path.read_text(encoding="utf-8"))["runnables"]
    }


def _edited(project: Path, edit: str) -> dict[str, dict[str, Any]]:
    setup, operation = COMPONENT_EDITS[edit]
    if setup:
        commit(project, *setup)
    commit(project, operation)
    return _carrier_runnables(project)


class TestAnEngineEditKeepsTheRunnablesDescription:
    @pytest.mark.parametrize("edit", sorted(COMPONENT_EDITS))
    def test_it_keeps_the_text_last(self, project: Path, edit: str) -> None:
        runnable = _edited(project, edit)["Described"]

        assert runnable["description"] == TEXT
        assert list(runnable)[-2:] == ["description", "uuid"]


# ---------------------------------------------------------------------------
# A runnable's declared cost
# ---------------------------------------------------------------------------
#
# Not a description, but a field every write path carries the same way.


def _costed_runnable(wcet: str | None = "250us", wcet_type: str | None = "net") -> Runnable:
    return Runnable(name="Run", events=[], description=TEXT, symbol="Run_Entry", wcet=wcet, wcet_type=wcet_type)


class TestTheRunnablesCostThroughTheSerializer:
    def test_it_is_written_last(self) -> None:
        written = element_to_dict(_costed_runnable())
        assert list(written)[-3:] == ["symbol", "wcet", "wcet_type"]
        assert (written["wcet"], written["wcet_type"]) == ("250us", "net")

    def test_a_runnable_without_one_writes_no_key(self) -> None:
        written = element_to_dict(_costed_runnable(None, None))
        assert "wcet" not in written and "wcet_type" not in written

    def test_the_runnable_reloads_equal(self) -> None:
        runnable = _costed_runnable()
        assert Runnable.model_validate(yaml.safe_load(_dump(element_to_dict(runnable)))) == runnable


class TestAnEngineEditKeepsTheRunnablesCost:
    @pytest.mark.parametrize("edit", sorted(COMPONENT_EDITS))
    def test_it_keeps_the_cost_last(self, project: Path, edit: str) -> None:
        runnable = _edited(project, edit)["Costed"]

        assert (runnable["wcet"], runnable["wcet_type"]) == ("250us", "gross")
        assert list(runnable)[-3:] == ["wcet", "wcet_type", "uuid"]


def _written(project: Path, layer: str, name: str) -> Any:
    """The stored document without the UUIDs the engine minted."""
    path = model_element_path(project / "model", name, layer=layer)
    return without_uuids(load_yaml_document(path.read_text(encoding="utf-8")))


class TestTheEnginesCreatesWriteTheTexts:
    def test_a_sender_receiver_interface(self, project: Path) -> None:
        elements = [
            {"name": "speed", "implementation_type": "float32", "description": TEXT},
            {"name": "raw", "implementation_type": "float32"},
        ]
        value = {"name": "IRaw", "kind": "sender_receiver", "data_elements": elements}

        commit(project, create("interfaces", "IRaw", value))

        assert _written(project, "interfaces", "IRaw")["data_elements"] == elements

    def test_a_client_server_interface(self, project: Path) -> None:
        argument = {"name": "value", "direction": "out", "implementation_type": "float32", "description": TEXT}
        operations = [{"name": "Read", "arguments": [argument], "description": TEXT}, {"name": "Reset"}]
        value = {"name": "IRead", "kind": "client_server", "operations": operations}

        commit(project, create("interfaces", "IRead", value))

        assert _written(project, "interfaces", "IRead")["operations"] == [
            operations[0],
            {"name": "Reset", "arguments": []},
        ]

    @pytest.mark.parametrize(
        ("kind", "keyword", "members"),
        [
            ("enum", "literals", [{"name": "OFF", "value": 0, "description": TEXT}, {"name": "ON", "value": 1}]),
            ("record", "fields", [{"name": "x", "type": "Phys", "description": TEXT}, {"name": "y", "type": "Phys"}]),
        ],
    )
    def test_an_application_type(self, project: Path, kind: str, keyword: str, members: list[dict[str, Any]]) -> None:
        commit(project, create("application_types", "Thing", {"name": "Thing", "kind": kind, keyword: members}))

        assert _written(project, "application_types", "Thing")[keyword] == members


# ---------------------------------------------------------------------------
# The component import's projection
# ---------------------------------------------------------------------------


class TestTheComponentImportProjectsTheSevenOut:
    """A target that describes a shared definition's member compares equal to a file stating another text or none.

    A runnable's text is **compared** (the writer writes it as a ``DESC``), an empty incoming one keeping the target's.
    """

    def test_the_runnables(self) -> None:
        described = SWComponent(name="C", type="application", runnables=[_runnable(TEXT)])
        plain = SWComponent(name="C", type="application", runnables=[_runnable()])
        assert projected_swc(described) != projected_swc(plain)
        carried, labels = carry_target_descriptions(described, plain)
        assert labels == ["runnable 'Run'"]
        assert projected_swc(described) == projected_swc(carried)

    @pytest.mark.parametrize("build", [_sr, _cs], ids=["data_element", "operation_and_argument"])
    def test_the_interface_members(self, build: Any) -> None:
        assert projected_interface(build(TEXT)) == projected_interface(build())

    @pytest.mark.parametrize(
        "build",
        [_enum, _record, _implementation_record],
        ids=["enum_literal", "record_field", "implementation_element"],
    )
    def test_the_data_type_members(self, build: Any) -> None:
        assert projected_data_type(build(TEXT)) == projected_data_type(build())

    def test_the_projection_leaves_every_other_member_field_compared(self) -> None:
        renamed = EnumDataType(name="OnOff", kind="enum", literals=[EnumLiteral(name="OFF", value=1)])
        assert projected_data_type(_enum(TEXT)) != projected_data_type(renamed)
