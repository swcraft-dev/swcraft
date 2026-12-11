"""The serializer keeps the ``uuid`` stated on each element and member of the layers an import writes.

The model is :func:`uuid_model_support.every_uuid_kind_model`, committed through the editing engine, which writes
each file through ``writer/elements.py::write_element``. Each element of the component, interface, connector and
data type layers, the ones ``import model``, ``import component`` and the component export write, is read back
and dumped again through ``writer/elements.py::element_to_dict``, the serializer those paths call. The dump must
give back the stored file byte for byte, so a stated value is kept and written last.

**Not reached:** the callers (the importers and the component exchange), which must carry or mint a value before
they dump it; the other layers, whose files the same serializer writes.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from engine_model import layer_of, stored_path
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.reader import read_layer
from swcraft_tools.writer.elements import element_to_dict
from swcraft_tools.yaml_load import load_yaml_document
from uuid_model_support import every_uuid_kind_model, stated_uuid, uuid_kind_ids

#: The layers an import writes.
LAYERS: tuple[str, ...] = tuple(
    layer_of(kind) for kind in ("swc", "connector", "sender_receiver", "application_type", "value_type", "base_type")
)

#: The swc layer's placement: the group directory :func:`engine_model.application_component` files a component in.
_GROUP = {"group": "body"}


@pytest.fixture(scope="module")
def model(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return every_uuid_kind_model(tmp_path_factory.mktemp("dumps") / "model")


def _dumped(model: Path) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """``(layer, element name, its dump)`` for every element of :data:`LAYERS`."""
    for layer in LAYERS:
        for element in read_layer(str(model), layer):
            yield layer, element.name, element_to_dict(element)


def _uuids(value: Any) -> Iterator[str]:
    """Every ``uuid`` value held anywhere in a dumped document."""
    if isinstance(value, dict):
        if UUID_FIELD in value:
            yield value[UUID_FIELD]
        for member in value.values():
            yield from _uuids(member)
    elif isinstance(value, list):
        for member in value:
            yield from _uuids(member)


def test_each_dump_gives_back_the_stored_file_byte_for_byte(model: Path) -> None:
    dumped = list(_dumped(model))
    assert {layer for layer, _name, _document in dumped} == set(LAYERS)
    for layer, name, document in dumped:
        path = stored_path(model.parent, layer, name, **(_GROUP if layer == layer_of("swc") else {}))
        written = yaml.safe_dump(document, default_flow_style=False, sort_keys=False)
        assert written == path.read_text(encoding="utf-8"), (layer, name)


def test_every_stated_value_of_the_layers_is_kept(model: Path) -> None:
    """Each kind of the layers keeps its stated value, and no value the stored files do not hold appears.

    The stored files hold the stated values and the ones the engine minted for every other element and member.
    """
    kinds = {kind_id for kind_id in uuid_kind_ids() if layer_of(kind_id.rsplit(".", 1)[1]) in LAYERS}
    # The swc layer's fifteen kinds, the five of the interfaces, the connector, and the twelve data types and
    # members of the application, implementation and base layers.
    assert len(kinds) == 33
    kept = [value for _layer, _name, document in _dumped(model) for value in _uuids(document)]

    stored = [
        value
        for layer, name, _document in _dumped(model)
        for value in _uuids(
            load_yaml_document(
                stored_path(model.parent, layer, name, **(_GROUP if layer == layer_of("swc") else {})).read_text(
                    encoding="utf-8"
                )
            )
        )
    ]

    assert sorted(kept) == sorted(stored)
    assert {stated_uuid(kind_id) for kind_id in kinds} <= set(kept)


def test_the_value_is_the_last_key_wherever_it_is_written(model: Path) -> None:
    def holders(value: Any) -> Iterator[dict[str, Any]]:
        if isinstance(value, dict):
            if UUID_FIELD in value:
                yield value
            for member in value.values():
                yield from holders(member)
        elif isinstance(value, list):
            for member in value:
                yield from holders(member)

    for layer, name, document in _dumped(model):
        for holder in holders(document):
            assert list(holder)[-1] == UUID_FIELD, (layer, name, holder)
