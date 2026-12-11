"""The writer writes a stated ``uuid`` as the ``UUID`` attribute of exactly the element it is stated on.

The expected element per kind is :data:`uuid_model_support.EMITTED`, written from the standard's element names and
held to the contract's set of kinds declaring the field, never read off the writer.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fixed_uuids import remove_uuid_lines
from lxml import etree
from repo_paths import REPO_ROOT
from swcraft_tools.writer.arxml_generation.document import generate_arxml
from uuid_model_support import (
    EMITTED,
    MODEL_ONLY,
    arxml_uuid_kind_ids,
    every_uuid_kind_model,
    held_uuids,
    stated_uuid,
    uuid_kind_ids,
)

_SHORT_NAME = "{http://autosar.org/schema/r4.0}SHORT-NAME"


def _holders(arxml: Path) -> list[etree._Element]:
    """Every element of *arxml* carrying a ``UUID`` attribute, read with ``lxml`` directly."""
    return [node for node in etree.parse(str(arxml)).iter() if "UUID" in node.attrib]


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The model's ARXML at the default version: the attribute is the same at both (``test-xsd`` reads both)."""
    root = tmp_path_factory.mktemp("uuid") / "model"
    every_uuid_kind_model(root)
    output = root.parent / "model.arxml"
    generate_arxml(str(root), str(output))
    return output


def test_the_table_names_every_kind_the_contract_declares_the_field_on() -> None:
    assert set(EMITTED) == arxml_uuid_kind_ids()
    assert len(EMITTED) == 42
    assert (
        set(MODEL_ONLY)
        == uuid_kind_ids() - arxml_uuid_kind_ids()
        == {
            "kind:tasks.task",
            "kind:tasks.task_runnable_ref",
        }
    )


@pytest.mark.parametrize("kind_id", sorted(EMITTED))
def test_each_kind_s_value_is_written_on_exactly_its_element(written: Path, kind_id: str) -> None:
    value = stated_uuid(kind_id)
    carrying = [node for node in _holders(written) if node.get("UUID") == value]

    assert len(carrying) == 1, kind_id
    (node,) = carrying
    assert (etree.QName(node).localname, node.findtext(_SHORT_NAME)) == EMITTED[kind_id]


def test_no_generated_form_and_no_package_carries_one(written: Path) -> None:
    """Only the values the model holds are written, each once: a generated form or a package carries none.

    The model holds the 42 stated values and the ones the engine minted for every other element and member.
    """
    values = [node.get("UUID") for node in _holders(written)]

    assert sorted(values) == sorted(held_uuids(written.parent / "model", written_to_arxml=True))
    assert {stated_uuid(kind_id) for kind_id in EMITTED} <= set(values)
    assert not {stated_uuid(kind_id) for kind_id in MODEL_ONLY} & set(values), "a task's UUID names no ARXML element"
    assert not [node for node in _holders(written) if etree.QName(node).localname == "AR-PACKAGE"]


def test_the_values_read_back_unchanged(written: Path) -> None:
    """A bare value, a ``DCE:`` one and one holding a tab are each read back byte for byte."""
    values = {node.get("UUID") for node in _holders(written)}

    assert any(value.startswith("DCE:") for value in values)
    assert any("\t" in value for value in values)
    assert values == set(held_uuids(written.parent / "model", written_to_arxml=True))


def test_a_model_without_uuids_writes_no_uuid_attribute(tmp_path: Path) -> None:
    model_root = tmp_path / "model"
    shutil.copytree(REPO_ROOT / "examples" / "basic" / "model", model_root)
    remove_uuid_lines(model_root)
    output = tmp_path / "basic.arxml"
    generate_arxml(str(model_root), str(output))

    assert _holders(output) == []
