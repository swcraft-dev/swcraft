"""Regenerate the extension panels' recorded CLI documents under ``vscode_extension/src/fixtures/``.

One positional argument names the panel:

- ``impact`` writes ``fixtures/impact/``: ``swcraft impact --format json`` on ``examples/basic``, four recorded and
  two shaped from a fresh run;
- ``test-tables`` writes ``fixtures/test-tables/``: one ``swcraft generate test-tables --annotations`` bundle of a
  scratch copy of ``examples/basic`` with awkward and long descriptions, a task of two entries, the UUIDs the
  example carries, and annotations in every review state, one of them joined by ``row_uuid``.

``test_impact_panel_fixtures.py`` and ``test_test_tables_panel_fixtures.py`` load this module by path and compare the
committed files with what its functions produce. The files are change detectors, never correctness proofs.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import csv
import io
import json
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import yaml
from swcraft_tools.cli import main as cli_main
from swcraft_tools.yaml_load import load_yaml_document

REPO_ROOT = Path(__file__).resolve().parents[1]
PANEL_FIXTURES = REPO_ROOT / "vscode_extension" / "src" / "fixtures"
EXAMPLE = REPO_ROOT / "examples" / "basic"
BASIC_MANIFEST = EXAMPLE / "swcraft.yaml"

IMPACT_FIXTURES = PANEL_FIXTURES / "impact"
TEST_TABLES_FIXTURES = PANEL_FIXTURES / "test-tables"

#: The layer token the shaped ``unknown-token.json`` uses: no layer carries it.
UNKNOWN_TOKEN = "future_layer"

#: The test-tables bundle's four files.
BUNDLE = (
    "components.csv",
    "manifest.json",
    "orphaned-annotations.csv",
    "scheduling.csv",
)
#: Every character the CSV quoting must carry inside one field.
AWKWARD = 'Publishes, "quoted" state\rafter a CR\nafter an LF\r\nafter a CRLF'
#: The lines the tab shows of a multi-line cell before it folds the rest.
CELL_LINES_FOLDED_AFTER = 5
#: A description of seven lines: the tab shows five of them and folds the rest.
LONG = "\n".join(f"Consumer note {number}" for number in range(1, 8))
COMMENT = 'Check on target,\r\nwith the bench\'s "long" run'
#: The former ``row_id`` the annotation joined by ``row_uuid`` states: the runnable's name before a rename.
FORMER_ROW_ID = "runnable:ExampleSWC:FormerRun"
#: The UUID of the task entry the fixture adds.
SECOND_ENTRY_UUID = "5d1c7a52-8e0b-4f3a-9c61-2b7e4d90a3f8"
#: The runnable that annotation joins by its ``row_uuid``.
UUID_JOINED_ROW_ID = "runnable:ExampleSWC:ExampleRun"


def _run_cli(*arguments: str) -> tuple[int, str]:
    """Run ``swcraft ARGUMENTS`` in this process; return its exit code and stdout, its stderr discarded."""
    out = io.StringIO()
    saved = sys.argv
    sys.argv = ["swcraft", *arguments]
    code = 0
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            cli_main()
    except SystemExit as exc:
        # `SystemExit("message")` is a refusal too: Python's own exit status for it is 1.
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    finally:
        sys.argv = saved
    return code, out.getvalue()


def impact_json(name: str) -> str:
    """Return ``swcraft impact --format json -- <name>``'s stdout on ``examples/basic``; raise unless it exits 0."""
    code, out = _run_cli("impact", "--project", str(BASIC_MANIFEST), "--format", "json", "--", name)
    if code != 0:
        raise RuntimeError(f"impact refused {name}")
    return out


def _dump(document: dict[str, Any]) -> str:
    """Render a shaped document in the CLI's own layout (two-space indent, one closing newline)."""
    return json.dumps(document, indent=2) + "\n"


def _two_roots() -> str:
    document = json.loads(impact_json("IExample"))
    rows = document["matched"]["interface"]
    composition = next(row for row in rows if row["layer"] == "composition")
    document["matched"]["swc"] = [copy.deepcopy(composition)]
    return _dump(document)


def _unknown_token() -> str:
    document = json.loads(impact_json("IExample"))
    rows = document["matched"]["interface"]
    component = next(row for row in rows if row["layer"] == "swc")
    rows.append(
        {
            "layer": UNKNOWN_TOKEN,
            "name": "FutureElement",
            "detail": "via port pOut",
            "details": [{"kind": "port", "value": "pOut"}],
        }
    )
    document["matched"][UNKNOWN_TOKEN] = [copy.deepcopy(component)]
    return _dump(document)


#: Each impact fixture and the function that writes it today.
IMPACT_CASES: dict[str, Callable[[], str]] = {
    "IExample.json": lambda: impact_json("IExample"),
    "REQ_EXAMPLE_001.json": lambda: impact_json("REQ_EXAMPLE_001"),
    "NoSuchElement.json": lambda: impact_json("NoSuchElement"),
    "Root.json": lambda: impact_json("Root"),
    "two-roots.json": _two_roots,
    "unknown-token.json": _unknown_token,
}


def _generate(manifest: Path, *extra: str) -> None:
    """Run ``swcraft generate test-tables --project MANIFEST [EXTRA]`` in this process; raise unless it exits 0."""
    code, _ = _run_cli("generate", "test-tables", "--project", str(manifest), *extra)
    if code != 0:
        raise RuntimeError("generate test-tables refused the fixture model")


def _rows(path: Path) -> list[dict[str, str]]:
    # Bytes decoded, not a text read, so a CR inside a quoted field reaches the CSV reader untranslated.
    return list(csv.DictReader(io.StringIO(path.read_bytes().decode("utf-8"), newline="")))


def _write_rows(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path.write_bytes(buffer.getvalue().encode("utf-8"))


def _describe(component_file: Path, description: str, runnable_description: str) -> None:
    data: Any = load_yaml_document(component_file.read_text(encoding="utf-8"))
    data["description"] = description
    data["runnables"][0]["description"] = runnable_description
    component_file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")


def _satisfy_nothing(component_file: Path) -> None:
    """Drop the component's ``satisfies``, so its cell is the empty list the tab draws muted."""
    data: Any = load_yaml_document(component_file.read_text(encoding="utf-8"))
    data.pop("satisfies", None)
    component_file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")


def _map_example_run(task_file: Path) -> None:
    """Map ``ExampleSWC``'s runnable into the task too, so the task's group holds two entries."""
    data: Any = load_yaml_document(task_file.read_text(encoding="utf-8"))
    # A stated UUID, not a minted one, so two runs write the same bytes.
    data["runnables"].append({"swc": "ExampleSWC", "runnable": "ExampleRun", "uuid": SECOND_ENTRY_UUID})
    task_file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")


def _annotate(annotations: Path, bundle: Path) -> None:
    """Write the review annotations: each review state, one joined by ``row_uuid``, and one orphan."""
    components = {row["row_id"]: row for row in _rows(bundle / "components.csv")}
    scheduling = {row["row_id"]: row for row in _rows(bundle / "scheduling.csv")}
    joined = components[UUID_JOINED_ROW_ID]
    entry = next(row for row in scheduling.values() if row["row_id"].startswith("entry:"))
    columns = ["row_id", "row_uuid", "verification_method", "accepted", "accepted_facts_hash", "comment"]

    def annotation(row: dict[str, str], **cells: str) -> dict[str, str]:
        return {"row_id": row["row_id"], "row_uuid": row["row_uuid"], "verification_method": "", "accepted": ""} | {
            "accepted_facts_hash": row["facts_hash"],
            "comment": "",
            **cells,
        }

    _write_rows(
        annotations / "components.csv",
        columns,
        [
            annotation(components["component:ExampleSWC"], accepted="yes"),
            annotation(components["component:ExampleConsumerSWC"], accepted="no", comment="Budget too tight"),
            annotation(
                joined,
                row_id=FORMER_ROW_ID,
                verification_method="HIL",
                accepted="yes",
                accepted_facts_hash="0000000000000000",
                comment="Reviewed before the rename",
            ),
        ],
    )
    _write_rows(
        annotations / "scheduling.csv",
        columns,
        [
            annotation(scheduling["task:Task_10ms"], verification_method="review", accepted="yes"),
            annotation(entry, accepted_facts_hash="", comment=COMMENT),
        ],
    )
    _write_rows(
        annotations / "runnable-scheduling.csv",
        ["row_id", "verification_method", "accepted", "accepted_facts_hash", "comment"],
        [
            {
                "row_id": "occurrence:RetiredSWC:RetiredRun",
                "verification_method": "review",
                "accepted": "",
                "accepted_facts_hash": "",
                "comment": "kept, though the table is retired",
            },
        ],
    )


def tables_bundle(root: Path) -> dict[str, bytes]:
    """Return the bundle's four files as the CLI writes them today, by name, built in the empty directory *root*."""
    project = root / "project"
    shutil.copytree(EXAMPLE, project, ignore=shutil.ignore_patterns("dist", "views"))
    manifest = project / "swcraft.yaml"
    swc = project / "model" / "swc" / "example"
    _describe(swc / "ExampleSWC.yaml", AWKWARD, AWKWARD)
    _satisfy_nothing(swc / "ExampleSWC.yaml")
    _describe(swc / "ExampleConsumerSWC.yaml", LONG, 'Consumes, then "stores"')
    _map_example_run(project / "model" / "tasks" / "Task_10ms.yaml")
    _generate(manifest)
    bundle = project / "dist" / "test-tables"

    annotations = root / "review"
    annotations.mkdir()
    _annotate(annotations, bundle)
    _generate(manifest, "--annotations", str(annotations))
    return {name: (bundle / name).read_bytes() for name in BUNDLE}


def write_impact() -> None:
    """Rewrite ``fixtures/impact/`` from a fresh run of every case."""
    IMPACT_FIXTURES.mkdir(parents=True, exist_ok=True)
    for fixture in sorted(IMPACT_CASES):
        (IMPACT_FIXTURES / fixture).write_text(IMPACT_CASES[fixture](), encoding="utf-8", newline="\n")


def write_test_tables() -> None:
    """Rewrite ``fixtures/test-tables/`` from a fresh bundle built in a scratch directory."""
    TEST_TABLES_FIXTURES.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        for fixture_name, data in tables_bundle(Path(scratch)).items():
            (TEST_TABLES_FIXTURES / fixture_name).write_bytes(data)


WRITERS: dict[str, Callable[[], None]] = {"impact": write_impact, "test-tables": write_test_tables}


def main(argv: Sequence[str] | None = None) -> int:
    """Regenerate the named panel's fixtures."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    parser.add_argument("panel", choices=sorted(WRITERS), help="the panel whose fixtures are rewritten")
    arguments = parser.parse_args(argv)
    try:
        WRITERS[arguments.panel]()
    except RuntimeError as refusal:
        parser.exit(1, f"{parser.prog}: {refusal}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
