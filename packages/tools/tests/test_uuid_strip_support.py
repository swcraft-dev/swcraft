"""The UUIDs given to a committed tree are reversed exactly: each stated value, at its holder, and nothing else.

``termination_strip_support.strip_added_uuids`` reads the expected ``UUID`` attributes off the tree's committed
model, each at the ``SHORT-NAME`` path the writer places its holder at, and removes exactly those. The regenerated
golden of a tree given UUIDs maps back to the golden it replaced byte for byte, and every way a value can be
missing, wrong, swapped, misplaced or left over fails the reversal instead of vanishing.

What this does not reach: it says which bytes moved and that each value sits where the model states it; that the
``UUID`` attribute is the standard's place for the value is the XSD's and ``test_writer_uuid.py``'s.
"""

from __future__ import annotations

import hashlib

import pytest
from fixed_uuids import stated_uuids
from repo_paths import REPO_ROOT, is_data_fixture_tree
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.model_registry import current_registry
from termination_strip_support import (
    UUIDS_ADDED,
    UuidStripError,
    expected_uuids,
    strip_added_uuids,
    strip_uuids_where_added,
)

GOLDEN_DIR = REPO_ROOT / "packages/tools/tests/fixtures/arxml_golden"

BASIC = "examples/basic/model"

#: The SHA-256 of ``basic-4.2.2.arxml`` before ``examples/basic`` held its UUIDs; fixed, nothing later moves it.
BASIC_BEFORE_UUIDS = "427c24e1077ac5302daa9328712f08a67677af63aa0cb6be0d982cf213937293"

COMPOSITE = "packages/tools/tests/fixtures/component_exchange/model"

#: The SHA-256 of ``composite-4.2.2.arxml`` before ``component_exchange`` held its UUIDs; fixed, nothing later moves it.
COMPOSITE_BEFORE_UUIDS = "94d6bc9d357ecd2cbe160c9d72b06e34c1ee5f5f9a81d833a1b89a939b66673a"


def _golden() -> bytes:
    return (GOLDEN_DIR / "basic-4.2.2.arxml").read_bytes()


def _stated_uuid_lines(tree: str) -> int:
    """Count the ``uuid`` lines of *tree*'s files in the layers the writer emits; a task's UUID has no ARXML place."""
    registry = current_registry()
    unwritten = [
        REPO_ROOT / tree / registry.layer(layer).storage.directory
        for layer in registry.layers_declaring(UUID_FIELD)
        if not registry.layer(layer).arxml_bound
    ]
    assert unwritten, "every layer declaring uuid is written; this exclusion reads nothing"
    return sum(
        len(stated_uuids(path.read_text(encoding="utf-8")))
        for path in (REPO_ROOT / tree).rglob("*.yaml")
        if not any(path.is_relative_to(directory) for directory in unwritten)
    )


def _attribute(value: str) -> bytes:
    return f' UUID="{value}"'.encode()


def _two_values() -> tuple[str, str]:
    """Two values the model states on two different holders."""
    values = sorted(expected_uuids(BASIC).values())
    return values[0], values[1]


class TestTheRegeneratedGolden:
    def test_it_strips_to_the_golden_before_the_uuids(self) -> None:
        assert hashlib.sha256(strip_added_uuids(_golden(), BASIC)).hexdigest() == BASIC_BEFORE_UUIDS

    def test_it_removes_one_attribute_per_stated_uuid_and_nothing_else(self) -> None:
        golden = _golden()
        stripped = strip_added_uuids(golden, BASIC)

        assert len(expected_uuids(BASIC)) == _stated_uuid_lines(BASIC) == golden.count(b' UUID="') == 45
        assert len(golden.splitlines()) == len(stripped.splitlines())
        assert len(golden) - len(stripped) == sum(len(_attribute(value)) for value in expected_uuids(BASIC).values())

    def test_the_composite_golden_strips_to_its_golden_before_the_uuids(self) -> None:
        golden = (GOLDEN_DIR / "composite-4.2.2.arxml").read_bytes()

        assert len(expected_uuids(COMPOSITE)) == _stated_uuid_lines(COMPOSITE) == golden.count(b' UUID="') == 42
        assert hashlib.sha256(strip_added_uuids(golden, COMPOSITE)).hexdigest() == COMPOSITE_BEFORE_UUIDS


class TestTheReversalRefuses:
    def test_a_stated_uuid_missing_from_its_holder(self) -> None:
        value, _ = _two_values()
        with pytest.raises(UuidStripError, match="no UUID at"):
            strip_added_uuids(_golden().replace(_attribute(value), b""), BASIC)

    def test_a_holder_with_another_value(self) -> None:
        value, _ = _two_values()
        changed = _golden().replace(_attribute(value), _attribute("00000000-0000-4000-8000-000000000001"))
        with pytest.raises(UuidStripError, match="the model states"):
            strip_added_uuids(changed, BASIC)

    def test_two_values_swapped_between_holders(self) -> None:
        first, second = _two_values()
        swapped = (
            _golden()
            .replace(_attribute(first), b' UUID="swap"')
            .replace(_attribute(second), _attribute(first))
            .replace(b' UUID="swap"', _attribute(second))
        )
        with pytest.raises(UuidStripError, match="the model states"):
            strip_added_uuids(swapped, BASIC)

    def test_an_attribute_at_another_path(self) -> None:
        value, _ = _two_values()
        misplaced = _golden().replace(b"<AR-PACKAGE>", b"<AR-PACKAGE" + _attribute(value) + b">", 1)
        with pytest.raises(UuidStripError, match="at no such path"):
            strip_added_uuids(misplaced, BASIC)

    def test_an_attribute_left_after_the_stated_ones(self) -> None:
        left = _golden().replace(b"<AR-PACKAGES>", b'<!-- UUID="left" --><AR-PACKAGES>', 1)
        with pytest.raises(UuidStripError, match="left after"):
            strip_added_uuids(left, BASIC)

    def test_a_tree_outside_the_table_carrying_a_uuid(self) -> None:
        with pytest.raises(UuidStripError, match="not in UUIDS_ADDED"):
            strip_uuids_where_added("packages/tools/tests/fixtures/hardware/model", _golden())

    def test_a_tree_outside_the_table_without_one_is_unchanged(self) -> None:
        before = strip_added_uuids(_golden(), BASIC)
        assert strip_uuids_where_added("packages/tools/tests/fixtures/hardware/model", before) == before


def test_every_committed_tree_stating_a_uuid_is_in_the_table() -> None:
    """A tree is recognised by its ``swc/`` layer directory; other tests' data trees are left out, as elsewhere."""
    bases = (REPO_ROOT / "examples", REPO_ROOT / "packages" / "tools" / "tests" / "fixtures")
    trees = {
        path.parent.relative_to(REPO_ROOT).as_posix()
        for base in bases
        for path in base.rglob("swc")
        if path.is_dir() and any(path.rglob("*.yaml"))
    }
    stating = {tree for tree in trees if not is_data_fixture_tree(tree) and _stated_uuid_lines(tree)}
    assert stating == set(UUIDS_ADDED)
