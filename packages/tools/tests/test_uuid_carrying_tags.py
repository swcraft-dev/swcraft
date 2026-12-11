"""``arxml_reader.UUID_CARRYING_TAGS`` against what the readers carry.

Each document is SWCraft's own ARXML of :func:`uuid_model_support.every_uuid_kind_model`, with a distinct ``UUID``
then set on every element that has a ``SHORT-NAME``: a tag of the set must reach a record of the read model, and
any other tag's must not. What this does not reach: a tag the writer never emits, which the reader may still read.
"""

from __future__ import annotations

import dataclasses
import itertools
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from engine_model import layer_of, stored_path
from swcraft_tools.arxml_reader import UUID_CARRYING_TAGS, read_arxml
from swcraft_tools.writer.arxml_generation.document import generate_arxml
from swcraft_tools.yaml_load import load_yaml_document
from uuid_model_support import every_uuid_kind_model

_AUTOSAR = "{http://autosar.org/schema/r4.0}"


def _synchronous_call(consumer: dict[str, Any]) -> None:
    """Make the consumer's one call synchronous, dropping the returns event only an asynchronous call admits."""
    for runnable in consumer["runnables"]:
        for call in runnable.get("calls", []):
            call["asynchronous"] = False
        runnable["events"] = [event for event in runnable.get("events", []) if event["type"] != "call_returned"]


def _document(root: Path, change: Callable[[dict[str, Any]], None] | None) -> tuple[Path, dict[str, str]]:
    """Generate the model's ARXML with a ``UUID`` on every named element; return it and ``UUID -> tag``."""
    model = every_uuid_kind_model(root / "model")
    if change is not None:
        path = stored_path(model.parent, layer_of("swc"), "Consumer", group="body")
        document = load_yaml_document(path.read_text(encoding="utf-8"))
        change(document)
        path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")
    output = root / "model.arxml"
    generate_arxml(str(model), str(output))
    tree = ET.parse(output)
    numbers = itertools.count(1)
    tags: dict[str, str] = {}
    for element in tree.iter():
        if element.find(f"{_AUTOSAR}SHORT-NAME") is None:
            continue
        tag = element.tag.removeprefix(_AUTOSAR)
        value = f"uuid-{next(numbers)}-{tag}"
        element.set("UUID", value)
        tags[value] = tag
    tree.write(output, encoding="utf-8", xml_declaration=True)
    return output, tags


def _record_uuids(value: object, seen: set[int]) -> Iterator[str]:
    """Yield every ``uuid`` a record of *value*, a read model or a part of it, holds, at any depth."""
    if id(value) in seen or isinstance(value, (str, bytes, int, float, ET.Element)):
        return
    seen.add(id(value))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        for field in dataclasses.fields(value):
            held = getattr(value, field.name)
            if field.name == "uuid" and isinstance(held, str):
                yield held
            else:
                yield from _record_uuids(held, seen)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _record_uuids(item, seen)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _record_uuids(item, seen)


@pytest.fixture(scope="module")
def documents(tmp_path_factory: pytest.TempPathFactory) -> list[tuple[dict[str, str], set[str]]]:
    """Both documents, the asynchronous call's and the synchronous one's, each with the UUIDs its records hold."""
    read = []
    for name, change in (("asynchronous", None), ("synchronous", _synchronous_call)):
        output, tags = _document(tmp_path_factory.mktemp(name), change)
        read.append((tags, set(_record_uuids(read_arxml(str(output)), set()))))
    return read


def test_the_documents_put_a_uuid_on_every_tag_of_the_set(documents: list[tuple[dict[str, str], set[str]]]) -> None:
    written = {tag for tags, _ in documents for tag in tags.values()}
    assert UUID_CARRYING_TAGS <= written, sorted(UUID_CARRYING_TAGS - written)


def test_a_tag_s_uuid_reaches_a_record_exactly_when_the_set_holds_the_tag(
    documents: list[tuple[dict[str, str], set[str]]],
) -> None:
    lost = sorted(
        tag
        for tags, carried in documents
        for value, tag in tags.items()
        if tag in UUID_CARRYING_TAGS and value not in carried
    )
    unlisted = sorted(
        tag
        for tags, carried in documents
        for value, tag in tags.items()
        if tag not in UUID_CARRYING_TAGS and value in carried
    )
    assert (lost, unlisted) == ([], [])


def test_the_documents_hold_tags_outside_the_set(documents: list[tuple[dict[str, str], set[str]]]) -> None:
    """The second test's negative half judges something: at least one written tag is outside the set."""
    assert {tag for tags, _ in documents for tag in tags.values()} - UUID_CARRYING_TAGS
