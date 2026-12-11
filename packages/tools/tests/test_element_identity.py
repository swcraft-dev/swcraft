"""The ``uuid`` field's form, the one mint, and the tests' ``fixed_uuids`` seam."""

from __future__ import annotations

import ast
import shutil
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fixed_uuids import fixed_uuid, remove_uuid_lines
from model_contract_fixtures import bound_classes, load_contract
from pydantic import BaseModel, TypeAdapter, ValidationError
from repo_paths import REPO_ROOT
from swcraft_tools import element_identity
from swcraft_tools.model_registry import production_registry
from swcraft_tools.model_state import stored_element_files
from swcraft_tools.reader import read_layer
from swcraft_tools.validator.composer import check_cross_layer_consistency
from swcraft_tools.writer.elements import element_to_dict, stands_in_writer_form
from swcraft_tools.yaml_load import load_yaml_document

_UUID = TypeAdapter(element_identity.Uuid)


class TestMintUuid:
    def test_a_minted_value_is_a_canonical_lowercase_version_4_uuid(self) -> None:
        minted = element_identity.mint_uuid()
        parsed = uuid.UUID(minted)
        assert minted == str(parsed)
        assert minted == minted.lower()
        assert len(minted) == 36
        assert parsed.version == 4
        assert parsed.variant == uuid.RFC_4122

    def test_two_mints_differ(self) -> None:
        assert element_identity.mint_uuid() != element_identity.mint_uuid()


class TestTheUuidForm:
    @pytest.mark.parametrize(
        "value",
        [
            "2fac1234-31f8-11b4-a222-08002b34c003",
            "DCE:2fac1234-31f8-11b4-a222-08002b34c003",
            "a uuid with inner whitespace",
            "  surrounded\t",
            "\n",
        ],
    )
    def test_any_non_empty_string_is_kept_byte_for_byte(self, value: str) -> None:
        assert _UUID.validate_python(value) == value

    def test_the_empty_string_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            _UUID.validate_python("")


class TestFixedUuids:
    def test_the_fixture_mints_its_counter_sequence_in_call_order(self, fixed_uuids: list[str]) -> None:
        values = [element_identity.mint_uuid() for _ in range(3)]
        assert values == [fixed_uuid(1), fixed_uuid(2), fixed_uuid(3)]
        assert fixed_uuids == values
        assert values[0] == "00000000-0000-4000-8000-000000000001"

    def test_a_counter_value_is_a_version_4_uuid(self) -> None:
        assert uuid.UUID(fixed_uuid(12)).version == 4


def test_the_leaf_imports_nothing_from_swcraft_tools() -> None:
    tree = ast.parse(Path(element_identity.__file__).read_text(encoding="utf-8"))
    imported = [
        node.module if isinstance(node, ast.ImportFrom) else alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    ]
    assert [name for name in imported if name and name.startswith("swcraft_tools")] == []
    assert [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.level > 0] == []


#: A minimal value of each kind that declares ``uuid``, keyed by the contract's kind id. Written out rather than
#: derived: a kind the contract adds to the set fails :func:`test_the_table_is_the_contract_s_set` by name.
_MINIMAL: dict[str, dict[str, Any]] = {
    "kind:swc.swc": {"name": "Swc"},
    "kind:swc.port": {"name": "pPort", "direction": "provide", "interface": "IPort"},
    "kind:swc.runnable": {"name": "Run"},
    "kind:swc.timing_event": {"type": "timing", "period": 0.01},
    "kind:swc.init_event": {"type": "init"},
    "kind:swc.operation_event": {"type": "operation", "port": "pServer", "operation": "Get"},
    "kind:swc.data_event": {"type": "data", "port": "rData", "element": "value"},
    "kind:swc.call_returned_event": {"type": "call_returned", "port": "rClient", "operation": "Get"},
    "kind:swc.data_read": {"port": "rData", "element": "value"},
    "kind:swc.data_write": {"port": "pData", "element": "value"},
    "kind:swc.operation_call": {"port": "rClient", "operation": "Get"},
    "kind:swc.variable": {"name": "Shared", "access": "explicit", "implementation_type": "uint8"},
    "kind:swc.variable_read": {"variable": "Shared"},
    "kind:swc.variable_write": {"variable": "Shared"},
    "kind:swc.exclusive_area": {"name": "Guard"},
    "kind:interfaces.sender_receiver": {
        "name": "IData",
        "kind": "sender_receiver",
        "data_elements": [{"name": "value", "implementation_type": "uint8"}],
    },
    "kind:interfaces.client_server": {"name": "IServer", "kind": "client_server", "operations": [{"name": "Get"}]},
    "kind:interfaces.data_element": {"name": "value", "implementation_type": "uint8"},
    "kind:interfaces.operation": {"name": "Get"},
    "kind:interfaces.argument": {"name": "arg", "direction": "in", "implementation_type": "uint8"},
    "kind:connectors.connector": {
        "name": "A_to_B",
        "from": {"swc": "A", "port": "pData"},
        "to": {"swc": "B", "port": "rData"},
    },
    "kind:application_types.enum": {"name": "Mode", "kind": "enum", "literals": [{"name": "OFF", "value": 0}]},
    "kind:application_types.record": {"name": "Pair", "kind": "record", "fields": [{"name": "a", "type": "Speed"}]},
    "kind:application_types.array": {"name": "Speeds", "kind": "array", "element_type": "Speed", "length": 4},
    "kind:application_types.application_type": {"name": "Speed", "kind": "application_type"},
    "kind:application_types.record_field": {"name": "a", "type": "Speed"},
    "kind:implementation_types.value_type": {"name": "u8", "kind": "value_type", "base": "uint8_base"},
    "kind:implementation_types.reference_type": {"name": "u8_ref", "kind": "reference_type", "base": "u8"},
    "kind:implementation_types.implementation_record": {
        "name": "Rec",
        "kind": "implementation_record",
        "elements": [{"name": "a", "type": "u8"}],
    },
    "kind:implementation_types.implementation_array": {
        "name": "Arr",
        "kind": "implementation_array",
        "element_type": "u8",
        "length": 2,
        "element_name": "item",
    },
    "kind:implementation_types.pointer": {"name": "Ptr", "kind": "pointer", "target": "u8"},
    "kind:implementation_types.implementation_element": {"name": "a", "type": "u8"},
    "kind:base_types.base_type": {"name": "uint8_base", "kind": "base_type", "size": 8, "encoding": "NONE"},
    "kind:compositions.composition": {"name": "Root", "title": "Root"},
    "kind:compositions.composition_port": {"name": "pOut", "direction": "provide", "interface": "IData"},
    "kind:compositions.composition_member": {"name": "a", "type": "A"},
    "kind:compositions.delegation": {"name": "d", "port": "pOut", "member": "a", "member_port": "pData"},
    "kind:tasks.task": {"name": "T", "period": 0.01, "priority": 1, "partition": "P0"},
    "kind:tasks.task_runnable_ref": {"swc": "A", "runnable": "Run"},
    "kind:mapping_sets.mapping_set": {"name": "Maps"},
    "kind:units.unit": {"name": "Kmh"},
    "kind:compu_methods.texttable": {
        "name": "ModeTable",
        "kind": "texttable",
        "entries": [{"name": "OFF", "value": 0}],
    },
    "kind:compu_methods.linear": {"name": "Scale", "kind": "linear", "unit": "Kmh"},
    "kind:data_constraints.data_constr": {"name": "Range"},
}

#: One stated value per form the standard admits: bare, ``DCE:``-prefixed, and text holding whitespace.
_STATED = ("2fac1234-31f8-11b4-a222-08002b34c003", "DCE:2fac1234-31f8-11b4-a222-08002b34c003", " not\ta uuid ")


def _uuid_kinds() -> dict[str, type[BaseModel]]:
    """The kinds whose contract declaration names a ``uuid`` field, with the class each is bound to."""
    classes = bound_classes()
    return {
        kind["id"]: classes[kind["id"]]
        for layer in load_contract()["layers"]
        for kind in layer["kinds"]
        if any(field["name"] == element_identity.UUID_FIELD for field in kind["fields"])
    }


def _no_uuid_key(value: Any) -> bool:
    if isinstance(value, dict):
        return element_identity.UUID_FIELD not in value and all(_no_uuid_key(item) for item in value.values())
    if isinstance(value, list):
        return all(_no_uuid_key(item) for item in value)
    return True


class TestTheField:
    def test_the_table_is_the_contract_s_set(self) -> None:
        assert set(_MINIMAL) == set(_uuid_kinds())
        assert len(_MINIMAL) == 44

    def test_each_class_declares_it_last_optional_and_none_by_default(self) -> None:
        for kind_id, model in _uuid_kinds().items():
            assert list(model.model_fields)[-1] == element_identity.UUID_FIELD, kind_id
            assert model.model_fields[element_identity.UUID_FIELD].default is None, kind_id

    @pytest.mark.parametrize("kind_id", sorted(_MINIMAL))
    def test_a_stated_uuid_round_trips_through_the_derived_serializer(self, kind_id: str) -> None:
        model = _uuid_kinds()[kind_id]
        stated = _STATED[sorted(_MINIMAL).index(kind_id) % len(_STATED)]
        element = model.model_validate({**_MINIMAL[kind_id], "uuid": stated})
        written = element_to_dict(element)

        assert list(written)[-1] == "uuid"
        assert written["uuid"] == stated
        text = yaml.safe_dump(written, default_flow_style=False, sort_keys=False)
        assert model.model_validate(load_yaml_document(text)) == element

    @pytest.mark.parametrize("kind_id", sorted(_MINIMAL))
    def test_an_empty_uuid_is_refused_at_load(self, kind_id: str) -> None:
        with pytest.raises(ValidationError):
            _uuid_kinds()[kind_id].model_validate({**_MINIMAL[kind_id], "uuid": ""})

    @pytest.mark.parametrize("kind_id", sorted(_MINIMAL))
    def test_an_absent_uuid_is_none_and_left_out_of_the_dump(self, kind_id: str) -> None:
        element = _uuid_kinds()[kind_id].model_validate(_MINIMAL[kind_id])

        assert element.uuid is None
        assert _no_uuid_key(element_to_dict(element))


def test_a_model_without_any_uuid_loads_validates_and_dumps_none(tmp_path: Path) -> None:
    """``examples/basic`` without its UUIDs loads and validates, and no derived dump of it states one."""
    model_root = tmp_path / "model"
    shutil.copytree(REPO_ROOT / "examples" / "basic" / "model", model_root)
    remove_uuid_lines(model_root)
    registry = production_registry()
    elements = [element for layer in registry.layer_names for element in read_layer(str(model_root), layer)]

    assert elements
    assert check_cross_layer_consistency(model_root).consistent
    assert all(_no_uuid_key(element_to_dict(element)) for element in elements)


def test_a_committed_writer_written_file_dumps_byte_identically() -> None:
    """The example's type files, written by the writer before the field existed, are still its exact output."""
    model_root = REPO_ROOT / "examples" / "basic" / "model"
    registry = production_registry()
    compared = 0
    for layer in ("implementation_types", "base_types"):
        files = stored_element_files(model_root, layer, registry=registry)
        for element in read_layer(str(model_root), layer):
            for stored in files[element.name]:
                assert stands_in_writer_form(stored.path.read_text(encoding="utf-8"), element), stored.path.name
                compared += 1
    assert compared
