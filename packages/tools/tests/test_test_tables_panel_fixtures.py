"""The *Test Tables* tab's recorded bundle: what the CLI writes, the TypeScript side reads.

The four files under ``vscode_extension/src/fixtures/test-tables/`` are one bundle of ``swcraft generate test-tables
--annotations DIR``, and ``testTablesTab.test.ts`` parses and renders them; every test here generates the bundle
afresh and holds each committed file byte-equal to it, so the bundle's form cannot move under the tab unseen.

The model is ``examples/basic`` with two descriptions holding every character the CSV quoting must survive (``,``,
``"``, ``\\r``, ``\\n``, ``\\r\\n``), one of seven lines (the tab folds a cell past five), its task mapping both
runnables (a group of two entries), and the UUIDs the example carries, so every row has a ``row_uuid``. The
annotations give each review state, one join by ``row_uuid`` and one orphan:

- ``components.csv``: ``ExampleSWC`` accepted (it satisfies nothing: the empty list the tab draws muted),
  ``ExampleConsumerSWC`` rejected (both pinned to their ``facts_hash``),
  and ``ExampleRun`` annotated under a former ``row_id`` (``FORMER_ROW_ID``) with its ``row_uuid`` and a hash no row
  has: joined by UUID, ``stale``;
- ``scheduling.csv``: the task accepted; its first entry commented only, with a ``\\r\\n`` (``not-reviewed``);
- one annotation in a retired table's file (the orphan), stating no ``row_uuid``: the tab's empty cell.

The bundle names no storage path, so the scratch location never reaches a file.

These are **change detectors, never correctness proofs**: regenerate them deliberately, after reading the
difference, with ``.venv/bin/python scripts/panel_fixtures.py test-tables``. The comparison masks only the manifest's
top-level ``swcraft_version`` and ``contract_version`` (``_comparable``), which a bump moves and the tab renders
neither of.
"""

from __future__ import annotations

import csv
import io
import json

import pytest
from repo_scripts import panel_fixtures_module

_PANELS = panel_fixtures_module()

FIXTURES = _PANELS.TEST_TABLES_FIXTURES
BUNDLE = _PANELS.BUNDLE
AWKWARD = _PANELS.AWKWARD
COMMENT = _PANELS.COMMENT
#: The manifest's top-level fields the drift comparison masks: a bump moves them, the tab renders neither.
IGNORED_MANIFEST_FIELDS = ("swcraft_version", "contract_version")
MASK = b'"<ignored by the drift test>"'


def _comparable(name: str, data: bytes) -> bytes:
    """``data`` as the drift check compares it: ``manifest.json`` with the two ignored values masked.

    Each ignored field's one ``"field": "value"`` occurrence becomes ``MASK``; the
    layout and every other byte stay as written. Every other file is unchanged.
    """
    if name != "manifest.json":
        return data
    manifest = json.loads(data.decode("utf-8"))
    for field in IGNORED_MANIFEST_FIELDS:
        value = manifest.get(field) if isinstance(manifest, dict) else None
        if not isinstance(value, str):
            continue
        needle = f'"{field}": {json.dumps(value)}'.encode()
        assert data.count(needle) == 1, f"{field} is not written once as {needle!r}"
        data = data.replace(needle, f'"{field}": '.encode() + MASK)
    return data


def _drifted(committed: dict[str, bytes], fresh: dict[str, bytes]) -> list[str]:
    """The names whose committed bytes differ from the fresh ones, the ignored values aside."""
    return [
        name
        for name in BUNDLE
        if name not in committed
        or name not in fresh
        or _comparable(name, committed[name]) != _comparable(name, fresh[name])
    ]


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> dict[str, bytes]:
    return _PANELS.tables_bundle(tmp_path_factory.mktemp("test-tables-bundle"))


@pytest.mark.parametrize("name", BUNDLE)
def test_the_committed_file_is_the_cli_s(name: str, bundle: dict[str, bytes]) -> None:
    committed = (FIXTURES / name).read_bytes()
    assert _comparable(name, committed) == _comparable(name, bundle[name])


def _set_manifest_field(data: bytes, field: str, value: str) -> bytes:
    old = json.loads(data.decode("utf-8"))[field]
    needle = f'"{field}": {json.dumps(old)}'.encode()
    assert data.count(needle) == 1, field
    return data.replace(needle, f'"{field}": {json.dumps(value)}'.encode())


def test_only_the_two_version_fields_are_ignored(bundle: dict[str, bytes]) -> None:
    """A bump of both fields passes; a changed other manifest field or one CSV byte still fails."""
    assert _drifted(bundle, dict(bundle)) == []

    bumped = dict(bundle)
    bumped["manifest.json"] = _set_manifest_field(
        _set_manifest_field(bundle["manifest.json"], "swcraft_version", "99.0.0"),
        "contract_version",
        "99.0.0",
    )
    assert bumped["manifest.json"] != bundle["manifest.json"]
    assert _drifted(bundle, bumped) == []

    other_field = dict(bundle)
    other_field["manifest.json"] = _set_manifest_field(bundle["manifest.json"], "schema_version", "9.9.9")
    assert _drifted(bundle, other_field) == ["manifest.json"]

    project = dict(bumped)
    project["manifest.json"] = _set_manifest_field(bumped["manifest.json"], "project", "another-project")
    assert _drifted(bundle, project) == ["manifest.json"]

    csv_byte = dict(bundle)
    original = bundle["components.csv"]
    csv_byte["components.csv"] = original[:-2] + bytes([original[-2] ^ 0x01]) + original[-1:]
    assert _drifted(bundle, csv_byte) == ["components.csv"]


def test_the_fixture_directory_holds_the_bundle_and_nothing_else() -> None:
    assert sorted(path.name for path in FIXTURES.iterdir()) == list(BUNDLE)


def test_the_bundle_holds_what_the_tab_tests_need(bundle: dict[str, bytes]) -> None:
    """Each case shows what the module docstring says, so a model edit cannot hollow one out."""

    def rows(name: str) -> list[dict[str, str]]:
        return list(csv.DictReader(io.StringIO(bundle[name].decode("utf-8"), newline="")))

    tables = ("components.csv", "scheduling.csv")
    states = {row["row_id"]: row["review_state"] for name in tables for row in rows(name)}
    assert states["component:ExampleSWC"] == "accepted"
    assert states["component:ExampleConsumerSWC"] == "rejected"
    assert states[_PANELS.UUID_JOINED_ROW_ID] == "stale"
    assert _PANELS.FORMER_ROW_ID not in states
    assert states["runnable:ExampleConsumerSWC:ExampleConsumerRun"] == "not-reviewed"
    assert states["task:Task_10ms"] == "accepted"
    entries = [row for row in rows("scheduling.csv") if row["row_id"].startswith("entry:")]
    assert [row["position"] for row in entries] == ["1", "2"]
    assert [row["review_state"] for row in entries] == ["not-reviewed", "not-reviewed"]
    assert [row["row_id"] for row in rows("orphaned-annotations.csv")] == ["occurrence:RetiredSWC:RetiredRun"]
    assert [row["row_uuid"] for row in rows("orphaned-annotations.csv")] == [""]
    for name in tables:
        assert all(row["row_uuid"] for row in rows(name)), name
        assert "row_kind" not in rows(name)[0], name
    descriptions = [row["description"] for row in rows("components.csv")]
    assert AWKWARD in descriptions
    assert any(len(text.split("\n")) > _PANELS.CELL_LINES_FOLDED_AFTER for text in descriptions)
    comments = [row["comment"] for row in rows("scheduling.csv")]
    assert COMMENT in comments
    for character in (b",", b'""', b"\r", b"\n", b"\r\n"):
        assert character in bundle["components.csv"] + bundle["scheduling.csv"], character
