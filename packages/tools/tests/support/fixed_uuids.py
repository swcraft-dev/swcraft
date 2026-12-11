"""The ``fixed_uuids`` fixture: the product's one mint replaced by a counter, so a minted value is known in advance.

The product's write paths reach the mint as ``element_identity.mint_uuid()``, through the module, so one patch of
the module's attribute reaches every caller. What it does not reach: a caller that bound the function by its own
``from`` import, which the product's callers do not do.

A test that asserts on randomness (two mints differ, the version and variant bits) does not use the fixture.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel
from swcraft_tools import element_identity
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.model_registry import current_registry, kind_of_loaded
from swcraft_tools.model_view import as_view
from swcraft_tools.validator import element_uuid_nodes, uuid_nodes
from swcraft_tools.yaml_load import load_yaml_document

#: The form of :func:`fixed_uuid`, a ``str.format`` template over the number.
_FIXED_UUID_FORMAT = "00000000-0000-4000-8000-{:012d}"


def fixed_uuid(number: int) -> str:
    """Return the *number*-th value the fixture mints, counted from 1: ``00000000-0000-4000-8000-000000000001``."""
    return _FIXED_UUID_FORMAT.format(number)


def minted(value: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy of *value*, a member a test writes by hand, holding a ``uuid`` from the product's one mint.

    For a member added to a model broken on purpose, which ``swcraft uuid assign`` refuses: the value is the one
    ``element_identity.mint_uuid`` gives the product's write paths, so :func:`fixed_uuids` pins it. Only *value*
    itself gains one; a nested member is passed through :func:`minted` by its writer.
    """
    return {**value, UUID_FIELD: element_identity.mint_uuid()}


#: Python source that makes the importing process's mint count :func:`fixed_uuid` from 1, for a process a test starts
#: without this module on its path: the fixture's patch reaches only the test's own process.
MINT_FIXED_UUIDS_SOURCE = (
    "import itertools\n"
    "from swcraft_tools import element_identity\n"
    "_fixed_uuid_numbers = itertools.count(1)\n"
    f"element_identity.mint_uuid = lambda: {_FIXED_UUID_FORMAT!r}.format(next(_fixed_uuid_numbers))\n"
)


def module_minting_fixed_uuids(module: str) -> list[str]:
    """Return the interpreter arguments that run *module* as ``-m`` does, its mint counting :func:`fixed_uuid` from 1.

    For a product process a test spawns, such as the MCP server, which the fixture's patch does not reach. The
    counter is the spawned process's own: two processes of one run mint the same values.
    """
    code = (
        MINT_FIXED_UUIDS_SOURCE + f"import runpy\nrunpy.run_module({module!r}, run_name='__main__', alter_sys=True)\n"
    )
    return ["-c", code]


@contextmanager
def minting_fixed_uuids() -> Iterator[list[str]]:
    """Mint :func:`fixed_uuid` (1), (2), … in call order inside the block; yield the list of the values minted so far.

    For a scope the function-scoped :func:`fixed_uuids` cannot cover, such as a module-scoped fixture. The product's
    mint is restored on leaving the block.
    """
    minted: list[str] = []

    def counter() -> str:
        minted.append(fixed_uuid(len(minted) + 1))
        return minted[-1]

    held = element_identity.mint_uuid
    element_identity.mint_uuid = counter
    try:
        yield minted
    finally:
        element_identity.mint_uuid = held


@pytest.fixture
def fixed_uuids(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Mint :func:`fixed_uuid` (1), (2), … in call order; yield the list of the values minted so far.

    The next value is numbered by the list's length, so clearing the list is the reset: the sequence starts again
    at (1), as for a second run that must mint what the first did.
    """
    minted: list[str] = []

    def counter() -> str:
        minted.append(fixed_uuid(len(minted) + 1))
        return minted[-1]

    monkeypatch.setattr(element_identity, "mint_uuid", counter)
    yield minted


def without_uuids(value: Any) -> Any:
    """Return *value*, a loaded YAML document or model element, without any ``uuid``, at any depth.

    For a test whose subject is another field of what ``import model`` wrote: the import gives every element and
    member a UUID, minted where the source states none, which ``test_import_uuid.py`` holds. It strips a stated
    value as well as a minted one, so it serves a fixture stating none; a ``uuid`` key of a keyed map goes too.
    """
    if isinstance(value, BaseModel):
        fields = type(value).model_fields
        update = {name: without_uuids(getattr(value, name)) for name in fields}
        if UUID_FIELD in fields:
            update[UUID_FIELD] = None
        return value.model_copy(update=update)
    if isinstance(value, dict):
        return {key: without_uuids(item) for key, item in value.items() if key != UUID_FIELD}
    if isinstance(value, list):
        return [without_uuids(item) for item in value]
    return value


#: A ``UUID`` attribute of an ARXML element, with the space before it.
_UUID_ATTRIBUTE = re.compile(rb' UUID="[^"]*"')


def without_uuid_attributes(document: bytes) -> bytes:
    """Return the ARXML *document* with every ``UUID`` attribute left out.

    For comparing SWCraft's build of an import with a source that states none: every other byte must be equal.
    """
    return _UUID_ATTRIBUTE.sub(b"", document)


#: A ``uuid`` key's line of a YAML text, at any depth, a list item's first key (``- uuid:``) included; group 1 is
#: the value as written, empty for a key stating none.
UUID_KEY_LINE = re.compile(r"^[ \t]*(?:-[ \t]+)?uuid:[ \t]*(\S*)[ \t]*$", re.MULTILINE)


def stated_uuids(text: str) -> list[str]:
    """Return the value of every ``uuid`` key line of the YAML *text* (:data:`UUID_KEY_LINE`), in order."""
    return UUID_KEY_LINE.findall(text)


#: A ``uuid:`` line of a written YAML file that is not a list item's first key, at any indentation.
_UUID_LINE = re.compile(r"^ *uuid: .*\n", re.MULTILINE)

#: A list item's first key ``uuid`` followed by a further key of the item: the item's marker moves to that key.
_FIRST_KEY_UUID = re.compile(r"^( *)- uuid: .*\n\1  (?=\S)", re.MULTILINE)


def without_uuid_lines(text: str) -> str:
    """Return the YAML *text* of a written element with every ``uuid:`` line left out, for a test of its other lines.

    A ``- uuid:`` line, a list item's first key, gives the item's marker to the item's next key; an item holding
    ``uuid`` alone is left as it is. Beside it, :func:`uuid_lines_closing_their_blocks` holds where the left-out
    lines stood.
    """
    return _UUID_LINE.sub("", _FIRST_KEY_UUID.sub(r"\1- ", text))


def remove_uuid_lines(model_root: Path) -> None:
    """Rewrite every element file under *model_root* without its ``uuid:`` lines, as before the field existed."""
    for path in sorted(model_root.rglob("*.yaml"), key=lambda path: path.as_posix()):
        path.write_text(without_uuid_lines(path.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")


def uuid_lines_closing_their_blocks(text: str) -> int:
    """Return how many ``uuid`` keys the YAML *text* holds, each asserted to be the last key of its mapping.

    The dumps write the field last; a block whose ``uuid`` is not its last key fails the assertion, naming it.
    """
    count = 0
    pending = [load_yaml_document(text)]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if UUID_FIELD in value:
                assert list(value)[-1] == UUID_FIELD, f"`uuid` is not the last key of {value!r}"
                count += 1
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return count


def uuid_kinds_held(component: BaseModel) -> int:
    """Return how many parts of the ``swc`` element *component*, itself included, are of a kind declaring ``uuid``.

    Counted by the validator's own walk (``validator.uuid_nodes``): the number of ``uuid`` keys an import writes for
    the component, every part given one.
    """
    registry = current_registry()
    kind = kind_of_loaded(component, registry.layer("swc").top_level_kinds)
    assert kind is not None
    return sum(1 for _node in uuid_nodes(component, kind, registry))


def unheld_uuid_places(model_root: Path) -> list[str]:
    """Return the words naming every element or member of a kind declaring ``uuid`` that states none."""
    registry = current_registry()
    view = as_view(model_root)
    missing = []
    for layer in registry.layers_declaring(UUID_FIELD):
        for element in view.elements(layer):
            walked = element_uuid_nodes(layer, element, registry)
            if walked is not None:
                missing.extend(place for _steps, place, node in walked[1] if not node.uuid)
    return missing
