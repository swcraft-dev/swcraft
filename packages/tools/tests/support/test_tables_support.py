"""The test tables' hand-written model and the helpers the two test-table suites share.

The model is a dictionary a test mutates before writing it: every element and member a row needs holds a ``uuid``
from the product's one mint (``fixed_uuids.minted``), so a copy of the dictionary keeps every value, and a change to
it is the hand edit of a file that keeps its ``uuid`` lines.
"""

from __future__ import annotations

import copy
import csv
import io
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from fixed_uuids import minted
from model_files import element_path, make_empty_model_root, model_element_path
from swcraft_tools.tables_for_testing import (
    ORPHANS,
    TEST_COLUMNS,
    Annotations,
    Table,
    TestTables,
    build_test_tables,
    orphans_csv,
    table_csv,
)

DISABLED = {"port": "rMode", "mode_group_ref": "/Modes/Ecu", "mode_ref": "/Modes/Ecu/Off"}


def _plain_model() -> dict[str, Any]:
    return {
        "swc": {
            "Sensor": {
                "name": "Sensor",
                "type": "application",
                "description": "Reads the wheel.",
                "memory": {"RAM0": 128},
                "satisfies": ["REQ_A@1"],
                "runnables": [
                    {
                        "name": "Read",
                        "symbol": "Sensor_Read",
                        "min_start_interval": 0.005,
                        "wcet": "400us",
                        "wcet_type": "gross",
                        "description": "One sample.",
                        "events": [
                            {"type": "timing", "period": 0.01, "disabled_modes": [DISABLED]},
                            {"type": "data", "port": "rIn", "element": "value", "name": "OnValue"},
                        ],
                    },
                    {"name": "Init", "events": [{"type": "init"}]},
                ],
            },
            "Actuator": {
                "name": "Actuator",
                "type": "ecu_abstraction",
                "asil": "B",
                "runnables": [{"name": "Step", "concurrent": True, "events": [{"type": "timing", "period": 0.02}]}],
            },
            "Logger": {"name": "Logger", "type": "service", "runnables": [{"name": "Log"}]},
            "Spare": {"name": "Spare", "runnables": [{"name": "Idle"}]},
            "Stub": {"name": "Stub", "external": True},
        },
        "compositions": {
            "Root": {
                "name": "Root",
                "title": "Root",
                "root": True,
                "members": [
                    {"name": "s1", "type": "Sensor"},
                    {"name": "s2", "type": "Sensor"},
                    {"name": "sub", "composition": "Sub"},
                    {"name": "sub2", "composition": "Sub"},
                ],
            },
            "Sub": {"name": "Sub", "title": "Sub", "members": [{"name": "act", "type": "Actuator"}]},
        },
        "tasks": {
            "T10": {
                "name": "T10",
                "period": 0.01,
                "priority": 5,
                "partition": "P0",
                "wcet": "1200us",
                "description": "The fast task.",
                "runnables": [
                    {"instance": "s1", "runnable": "Read"},
                    {"instance": "s1", "runnable": "Init"},
                    {"swc": "Logger", "runnable": "Log"},
                ],
            },
            "T20": {
                "name": "T20",
                "period": 0.02,
                "priority": 3,
                "partition": "P1",
                "runnables": [
                    {"instance": "sub/act", "runnable": "Step"},
                    {"instance": "s2", "runnable": "Read"},
                ],
            },
        },
        "hardware": {
            "CORE0": {"name": "CORE0", "kind": "core", "threshold": 0.7},
            "CORE1": {"name": "CORE1", "kind": "core", "threshold": 0.7},
            "P0": {"name": "P0", "kind": "partition", "core": "CORE0"},
            "P1": {"name": "P1", "kind": "partition", "core": "CORE1"},
        },
        "requirements": {
            "REQ_A": {
                "id": "REQ_A",
                "title": "A",
                "description": "A.",
                "version": 1,
                "source": "architecture",
                "asil": "C",
            },
        },
    }


def with_uuids(model: dict[str, Any]) -> dict[str, Any]:
    """Return *model* with a minted ``uuid`` on every type, runnable, composition member, task and task entry."""
    for name, swc in model["swc"].items():
        model["swc"][name] = minted({**swc, "runnables": [minted(item) for item in swc.get("runnables", [])]})
    for composition in model["compositions"].values():
        composition["members"] = [minted(member) for member in composition["members"]]
    for name, task in model["tasks"].items():
        model["tasks"][name] = minted({**task, "runnables": [minted(entry) for entry in task["runnables"]]})
    return model


def model() -> dict[str, Any]:
    """Return every element of the model, by a key the tests mutate before writing, each holding its UUIDs.

    Two occurrences of Sensor (``s1``, ``s2``), the composition ``Sub`` used twice (``sub/act``, ``sub2/act``),
    a type with no occurrence an ``swc`` entry maps (Logger), one no entry maps (Spare), an external stub with no
    runnables (Stub), and T10 with three entries.
    """
    return with_uuids(_plain_model())


def dump(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8", newline="\n")


def write(base: Path, held: dict[str, Any], *, groups: dict[str, str] | None = None) -> str:
    """Write *held* under ``base/model`` and return the model root."""
    root = make_empty_model_root(base)
    for name, payload in held["swc"].items():
        dump(element_path(root, "swc", name, group=(groups or {}).get(name, "g")), payload)
    for layer in ("compositions", "tasks", "hardware", "requirements"):
        for name, payload in held[layer].items():
            dump(model_element_path(root, name, layer=layer), payload)
    return str(root)


def build(
    base: Path, held: dict[str, Any] | None = None, *, annotations: Annotations | None = None, **kwargs: Any
) -> TestTables:
    return build_test_tables(write(base, copy.deepcopy(held) if held else model(), **kwargs), "p", annotations)


def by_id(tables: TestTables, name: str) -> dict[str, Mapping[str, str]]:
    return {row["row_id"]: row for row in tables.table(name).rows}


def row(tables: TestTables, name: str, row_id: str) -> Mapping[str, str]:
    return by_id(tables, name)[row_id]


def hashes(tables: TestTables, name: str) -> dict[str, str]:
    """Return each row's facts hash by its ``row_uuid``."""
    return {each["row_uuid"]: each["facts_hash"] for each in tables.table(name).rows}


def moved(before: TestTables, after: TestTables, name: str) -> set[str]:
    """Return the row ids (after) of the rows whose ``row_uuid`` both builds hold and whose facts hash moved."""
    old = hashes(before, name)
    return {
        each["row_id"]
        for each in after.table(name).rows
        if each["row_uuid"] in old and old[each["row_uuid"]] != each["facts_hash"]
    }


def review(tables: TestTables, name: str, row_id: str) -> tuple[str, ...]:
    """Return a row's four test-owned cells and its review state."""
    found = row(tables, name, row_id)
    return (*(found[column] for column in TEST_COLUMNS), found["review_state"])


Edits = dict[tuple[str, str], dict[str, str]]


def put(directory: Path, name: str, text: str) -> None:
    """Write *text* as UTF-8 bytes, no newline translation — the bytes a test means."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(text.encode("utf-8"))


def hand_back(directory: Path, tables: TestTables, edits: Edits | None = None) -> None:
    """Write the generated tables and orphan file as the test side hands them back, with *edits* applied."""
    edits = edits or {}
    for table in tables.tables:
        rows = [{**each, **edits.get((table.name, each["row_id"]), {})} for each in table.rows]
        put(directory, table.file, table_csv(Table(name=table.name, revision=table.revision, rows=tuple(rows))))
    put(directory, f"{ORPHANS}.csv", orphans_csv(tables.orphans))


def bytes_of(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(directory.iterdir(), key=lambda path: path.as_posix())}


def csv_rows(text: str) -> list[dict[str, str]]:
    """Return the records of the CSV *text* by its header's column names."""
    return list(csv.DictReader(io.StringIO(text, newline="")))


def write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    """Write *rows* to *path* as a table's CSV: the first row's columns, ``QUOTE_ALL``, ``\\n`` records, UTF-8."""
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path.write_bytes(buffer.getvalue().encode("utf-8"))


def task_document(name: str, *entries: Mapping[str, Any]) -> dict[str, Any]:
    """Return a task ``name`` on partition ``P0`` holding a copy of each of *entries*, in order."""
    return {"name": name, "period": 0.01, "priority": 1, "partition": "P0", "runnables": [dict(e) for e in entries]}
