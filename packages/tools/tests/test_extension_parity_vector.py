"""The parity vector the extension's tests read: each value ``swcraft_tools`` shares with TypeScript.

``vscode_extension/src/fixtures/parity/tools.json`` holds each value as this side computes it, by
import, by a call or by a CLI run in this process, never by reading TypeScript; the extension's
``pythonParity.test.ts`` holds its own constants and parsers to the file by behaviour. The test here
holds the committed file equal to :func:`expected_vector`.

The file is a **change detector, never a correctness proof**: it shows both languages agree on the
values it holds, not that either is right. Regenerate it deliberately, after reading the difference,
with ``.venv/bin/python -m pytest packages/tools/tests/test_extension_parity_vector.py --regenerate-fixtures``
(which then fails by design; on Python 3.11, the project's interpreter: ``pathlib`` splits ``model.``
differently on later minors).

Deterministic by construction: every CLI run takes relative arguments from a temporary project as
its working directory, a path that still reaches a value is spelled ``<tmp>``, an ``OSError``'s
platform text is cut at the line's own parenthesis, and the pin refusal is rendered for release
``9.9.9``.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import sys
import tempfile
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from fixed_uuids import remove_uuid_lines
from model_builders import answer_own_names, need, needs_document
from repo_paths import REPO_ROOT
from swcraft_tools import (
    cli,
    project,
    requirements_answers,
    requirements_import,
    requirements_survey,
    toolchain_pin,
    trace,
)
from swcraft_tools.arxml_import.report import ImportReport
from swcraft_tools.cli import dispatch, import_commands, report_files
from swcraft_tools.cli.project_args import check_toolchain_pin
from swcraft_tools.component_exchange import export_component
from swcraft_tools.component_exchange.report import ComponentImportReport
from swcraft_tools.listing import LISTING_SCHEMA_VERSION, LayerListing, format_listing_json
from swcraft_tools.trace_apply import render_report_markdown
from swcraft_tools.writer.arxml_xml import previous_arxml_path
from swcraft_tools.writer.diagrams import VIEW_ID_RE
from trace_models import OUT, ApplyProject, apply_model
from trace_split_table import SPLIT_TABLE

VECTOR = REPO_ROOT / "vscode_extension" / "src" / "fixtures" / "parity" / "tools.json"

#: The token a temporary directory is spelled as in the vector.
TMP = "<tmp>"

#: The document keys ``parseListJson`` deliberately does not read, with the reason.
UNREAD_BY_THE_EXTENSION = {"identityField": "the QuickPick shows identities, never the field they came from"}

#: File names in ``dist`` whose rule-4 previous file both languages must name alike, by its whole path.
#: ``model.`` is the case the two path libraries could split differently: Python 3.11's pathlib gives it
#: no suffix.
PREVIOUS_ARXML_NAMES = (
    "model.arxml",
    "model.",
    "model..",
    "a..b",
    ".hidden",
    ".hidden.arxml",
    "..x",
    "...",
    "x.tar.gz",
    "model",
)

#: View ids the generator's ``VIEW_ID_RE`` accepts or refuses, for the extension's pattern.
VIEW_IDS = ("Overview", "Overview~2", "Overview~0", "a/b", "", "a b")

#: The release the pin refusal is rendered for, so a version bump does not move the vector.
PINNED_RELEASE = "9.9.9"

#: The fixed clock the links' Apply reports are rendered at.
REPORT_TIME = datetime(2026, 11, 9, 13, 6, 41, tzinfo=timezone(timedelta(hours=1)))

#: The basic example's component the import runs re-create.
COMPONENT = "ExampleSWC"


def _listing() -> dict[str, Any]:
    document = json.loads(
        format_listing_json(
            {
                "swc": LayerListing(identity_field="name", identities=("A", "B")),
                "requirements": LayerListing(identity_field="id", identities=()),
            }
        )
    )
    keys = set(document)
    for entry in document["layers"].values():
        keys.update(entry)
    return {
        "schemaVersion": LISTING_SCHEMA_VERSION,
        "document": document,
        "documentKeys": sorted(keys),
        "unreadByTheExtension": dict(UNREAD_BY_THE_EXTENSION),
    }


def _project() -> dict[str, Any]:
    return {
        "needsDefault": project.OutputPaths().needs,
        "auditLogFile": project.AUDIT_LOG_FILE,
        "buildReportFile": project.BUILD_REPORT_FILE,
        "tracePageFile": project.TRACE_PAGE_FILE,
        "diagramReportFile": project.DIAGRAM_REPORT_FILE,
        "diagramFileSuffixes": list(project.DIAGRAM_FILE_SUFFIXES),
        "reportDirectories": list(project.REPORT_DIRECTORIES),
        "namedOutputDirectories": list(project.NAMED_OUTPUT_DIRECTORIES),
        "previousArxmlNames": [[name, previous_arxml_path(f"dist/{name}").as_posix()] for name in PREVIOUS_ARXML_NAMES],
    }


def _trace() -> dict[str, Any]:
    return {
        "splitTable": [[member, expected_id] for member, expected_id, *_ in SPLIT_TABLE],
        "linkableLayers": sorted(trace.LINKABLE_LAYERS.values()),
    }


def _trace_apply(tmp: Path) -> dict[str, Any]:
    apply = ApplyProject(tmp / "trace", apply_model())
    apply.write(apply.approve({"SR-2": OUT}))
    plan = apply.plan()
    return {"reports": [render_report_markdown(plan, dry_run=dry_run, now=REPORT_TIME) for dry_run in (True, False)]}


def _run_cli(argv: list[str], out: io.StringIO | None = None) -> tuple[int, str]:
    """Run ``swcraft <argv>`` in this process; return its exit status and stderr, its stdout into *out*."""
    err = io.StringIO()
    with (
        mock.patch.object(sys, "argv", ["swcraft", *argv]),
        contextlib.redirect_stdout(io.StringIO() if out is None else out),
        contextlib.redirect_stderr(err),
    ):
        try:
            cli.main()
            code = 0
        except SystemExit as exit_:
            code = exit_.code if isinstance(exit_.code, int) else 1
    return code, err.getvalue()


def _uuid_dry_runs(tmp: Path) -> list[str]:
    """The first stdout line of ``swcraft uuid assign --dry-run`` before and after an assign over ``examples/basic``.

    The copy's ``uuid`` lines are removed first, so the assign has the example's every place to fill.
    """
    root = _basic_copy(tmp / "uuid")
    remove_uuid_lines(root / "model")
    lines = []
    with contextlib.chdir(root):
        for argv in (["--dry-run"], [], ["--dry-run"]):
            out = io.StringIO()
            code, stderr = _run_cli(["uuid", "assign", *argv, "--project", "swcraft.yaml"], out)
            assert code == 0, stderr
            if argv:
                lines.append(out.getvalue().splitlines()[0])
    return lines


@contextlib.contextmanager
def _failure(kind: str, command: str) -> Iterator[mock.Mock]:
    """Patch the report's write or render to fail; yield the mock, so a run that never reached it is caught."""
    if kind == "write":
        write_text = mock.Mock(side_effect=OSError(28, "No space left on device"))
        refusing = type("RefusingPath", (type(Path()),), {"write_text": write_text})
        with mock.patch.object(report_files, "Path", refusing):
            yield write_text
        return
    owner: object = ComponentImportReport if command == "component" else import_commands
    name = "render" if command == "component" else "render_report"
    with mock.patch.object(owner, name, side_effect=ValueError("injected render failure")) as render:
        yield render


def _basic_copy(root: Path) -> Path:
    shutil.copytree(REPO_ROOT / "examples" / "basic", root, ignore=shutil.ignore_patterns("dist", "views"))
    (root / "reports").mkdir()
    return root


def _component_source(tmp: Path) -> Path:
    source = tmp / f"{COMPONENT}.arxml"
    export_component(str(REPO_ROOT / "examples" / "basic" / "model"), COMPONENT, str(source))
    return source


def _import_run(tmp: Path, command: str, failure: str, dry_run: bool, component_arxml: Path) -> dict[str, Any]:
    """One import run that fails at its report; its stderr cut at the line's parenthesis."""
    root = _basic_copy(tmp / f"{command}-{failure}-{'dry' if dry_run else 'applied'}")
    if command == "component":
        (root / "model" / "swc" / "example" / f"{COMPONENT}.yaml").unlink()
        written = root / "model" / "swc" / "components" / f"{COMPONENT}.yaml"
        shutil.copyfile(component_arxml, root / "source.arxml")
        source = "source.arxml"
    else:
        written = root / "model" / "requirements" / "SWR-12.yaml"
        (root / "needs.json").write_text(json.dumps(needs_document(need("SWR-12"))), encoding="utf-8", newline="\n")
        source = "needs.json"
        # A requirements import with its questions open is refused before it reaches its report.
        answer_own_names(root / "swcraft.yaml", root / source)
    argv = ["import", command, "--source", source, "--project", "swcraft.yaml", "--report", "reports/r.md"]
    with contextlib.chdir(root), _failure(failure, command) as reached:
        code, stderr = _run_cli([*argv, *(["--dry-run"] if dry_run else [])])
    assert reached.called, f"{command} {failure}: the injected failure was not reached"
    assert code == 1, (command, failure, dry_run, stderr)
    # Requirements renders its report before the apply, so a render failure writes nothing.
    applies = not dry_run and not (command == "requirements" and failure == "render")
    assert written.is_file() is applies, (command, failure, dry_run, stderr)
    line, newline, rest = stderr.partition("\n")
    assert newline and not rest, f"one stderr line expected: {stderr!r}"
    return {
        "command": command,
        "failure": failure,
        "dryRun": dry_run,
        "applied": written.is_file(),
        "stderr": line.partition(" (")[0],
    }


def _experiment_kinds() -> list[str]:
    parser = dispatch.build_parser()
    subparsers = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))
    experiment = subparsers.choices["experiment"]
    kind = next(action for action in experiment._actions if action.dest == "kind")
    return sorted(kind.choices or ())


def _pin_refusal(tmp: Path) -> str:
    root = tmp / "pinned"
    root.mkdir()
    manifest = root / "swcraft.yaml"
    manifest.write_text(
        (REPO_ROOT / "examples" / "basic" / "swcraft.yaml").read_text(encoding="utf-8")
        + 'toolchain_version: "0.0.0"\n',
        encoding="utf-8",
        newline="\n",
    )
    err = io.StringIO()
    with mock.patch.object(toolchain_pin, "__version__", PINNED_RELEASE), contextlib.redirect_stderr(err):
        try:
            check_toolchain_pin(project.require_project(str(manifest)), "validate")
        except SystemExit:
            pass
        else:
            raise AssertionError("a pin of 0.0.0 was not refused")
    return err.getvalue().rstrip("\n")


def _cli(tmp: Path) -> dict[str, Any]:
    component_arxml = _component_source(tmp)
    return {
        "updateResolvesExit": import_commands.UPDATE_RESOLVES_EXIT,
        "questionsOpenExit": import_commands.QUESTIONS_OPEN_EXIT,
        "planMovedExit": import_commands.PLAN_MOVED_EXIT,
        "requirementsForm": {
            "surveySchemaVersion": requirements_survey.SURVEY_SCHEMA_VERSION,
            "summarySchemaVersion": requirements_import.SUMMARY_SCHEMA_VERSION,
            "typeAnswers": list(requirements_answers.TYPE_ANSWERS),
            "statusAnswers": list(requirements_answers.STATUS_ANSWERS),
            "notSet": requirements_answers.NOT_SET,
        },
        "importReportFailures": [
            _import_run(tmp, command, failure, dry_run, component_arxml)
            for command in ("component", "requirements")
            for failure in ("render", "write")
            for dry_run in (False, True)
        ],
        "experimentKinds": _experiment_kinds(),
        "pinRefusal": _pin_refusal(tmp),
        "uuidAssignDryRuns": _uuid_dry_runs(tmp),
    }


def _diagrams() -> dict[str, Any]:
    return {
        "viewIdPattern": VIEW_ID_RE.pattern,
        "viewIds": [[view_id, VIEW_ID_RE.fullmatch(view_id) is not None] for view_id in VIEW_IDS],
    }


def _reports() -> dict[str, Any]:
    source = f"{TMP}/model.arxml"
    model = ImportReport(
        source=source,
        packages=None,
        dry_run=False,
        imported_data_types=0,
        imported_interfaces=0,
        imported_swcs=0,
        imported_connectors=0,
        imported_compositions=0,
        skipped_by_tag={},
        skip_entries=[],
        reduction_lines=[],
        rename_lines=[],
        init_radix_lines=[],
        closure_lines=[],
    )
    component = ComponentImportReport(source=source, dry_run=False, swc="Speed", swc_action="created")
    return {
        "modelImportFirstLine": model.render().splitlines()[0],
        "componentImportFirstLine": component.render().splitlines()[0],
        "componentImportMarkdownFirstLine": component.render_markdown().splitlines()[0],
    }


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def expected_vector() -> dict[str, object]:
    """Return the vector as ``swcraft_tools`` computes it today."""
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        vector: dict[str, object] = {
            "listing": _listing(),
            "project": _project(),
            "trace": _trace(),
            "traceApply": _trace_apply(tmp),
            "cli": _cli(tmp),
            "diagrams": _diagrams(),
            "reports": _reports(),
        }
        roots = {str(tmp), tmp.as_posix(), str(tmp.resolve()), tmp.resolve().as_posix()}
        leaked = sorted(text for text in _strings(vector) if any(root in text for root in roots))
        assert leaked == [], f"the vector holds a temporary path: {leaked}"
        # The CLI's lines name the paths it was given; a Markdown escape elsewhere is a real backslash.
        separators = sorted(text for text in _strings(vector["cli"]) if "\\" in text)
        assert separators == [], f"a CLI line holds a backslash: {separators}"
    return vector


def _rendered(vector: dict[str, object]) -> str:
    return json.dumps(vector, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def test_the_committed_vector_is_what_swcraft_tools_computes() -> None:
    assert VECTOR.read_text(encoding="utf-8") == _rendered(expected_vector()), (
        f"{VECTOR.name} differs from what swcraft_tools computes: read the difference, then regenerate it "
        "deliberately with this module's pytest run and --regenerate-fixtures"
    )


def test_the_previous_file_of_a_name_ending_in_a_dot_is_held_by_the_vector() -> None:
    """``model.`` stays a case: Python 3.11's pathlib gives it no suffix; its previous file is ``dist/model._old``."""
    assert ["model.", "dist/model._old"] in _project()["previousArxmlNames"]


#: The minor the vector is regenerated on: ``pathlib`` splits ``model.`` differently on later ones.
REGENERATION_PYTHON = (3, 11)


def on_the_regeneration_python() -> bool:
    """Return whether this interpreter is :data:`REGENERATION_PYTHON`."""
    return sys.version_info[:2] == REGENERATION_PYTHON


def regenerate() -> None:
    """Rewrite :data:`VECTOR`, on Python 3.11 only; ``--regenerate-fixtures`` calls it."""
    if not on_the_regeneration_python():
        raise pytest.UsageError("regenerate on the project's Python 3.11 (.venv)")
    VECTOR.parent.mkdir(parents=True, exist_ok=True)
    VECTOR.write_text(_rendered(expected_vector()), encoding="utf-8", newline="\n")
