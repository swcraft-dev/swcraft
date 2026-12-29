"""The Import Requirements form's recorded documents: what the CLI prints, the TypeScript side reads.

Each file under ``vscode_extension/src/fixtures/requirements-import/`` is a copy of one committed vector of the
survey (``questions/``) or of the summary (``summary/``) under
``packages/tools/tests/fixtures/contracts/requirements-interchange/``; ``commandCore.imports.test.ts`` parses each.
Two things are held here: each copy is its vector byte for byte, and each is what a fresh ``swcraft import
requirements --questions`` or ``--dry-run --summary`` run prints, the draft on stdin, in a scratch project built to
the vector's case (the stored answers in ``swcraft.yaml``, the requirements each source holds in the model). The
vectors themselves are held to the survey and the summary by ``test_requirements_survey.py`` and
``test_requirements_import_summary.py``; the run here is the one the form makes.

They are **change detectors, never correctness proofs**: after regenerating a vector, copy it here deliberately with
``.venv/bin/python -m pytest packages/tools/tests/test_requirements_import_panel_fixtures.py --regenerate-fixtures``,
never to make a red run green.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from repo_paths import REPO_ROOT, REQUIREMENTS_INTERCHANGE_FIXTURES
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_answers import block_replaced

#: The extension's copies.
PANEL_FIXTURES = REPO_ROOT / "vscode_extension" / "src" / "fixtures" / "requirements-import"

SPHINX_BUILD = REQUIREMENTS_INTERCHANGE_FIXTURES / "sphinx-build" / "needs.json"

#: The build's project, the key of its one source.
BRAKE = "Brake system requirements"

#: The project the build is delivered under once its team renames it (``test_requirements_import_summary.py``'s).
RENAMED = "Brake system requirements 2"

#: Another team's source, which the second-file case's model holds two requirements of.
STEERING = "Steering requirements"

#: The survey vectors' draft (``test_requirements_survey.py``'s ``BUILD_DRAFT``).
SURVEY_DRAFT: dict[str, Any] = {
    "types": {"swreq": "requirement", "sysreq": "requirement", "test": "not imported"},
    "asil": {"safety": {}},
    "parent": ["parent"],
    "document": [],
    "status": {"status": {"approved": "kept", "open": "kept", "obsolete": "removes"}},
    "context": ["rev", "reviewer"],
}

#: The summary vectors' draft (``test_requirements_import_summary.py``'s ``BUILD_ANSWERS`` without project and file).
SUMMARY_DRAFT: dict[str, Any] = {**SURVEY_DRAFT, "document": ["docname"]}


class Scene(NamedTuple):
    """A case's scratch project: the stored answers and the ids each source holds in its model."""

    stored: RequirementsImportAnswers
    held: dict[str, tuple[str, ...]]


def _source(project: str, draft: dict[str, Any], **update: Any) -> SourceAnswers:
    return SourceAnswers(project=project, **{**draft, **update})


EMPTY = Scene(RequirementsImportAnswers(), {})

NEW_VALUE = Scene(
    RequirementsImportAnswers(
        sources={BRAKE: _source(BRAKE, SURVEY_DRAFT, status={"status": {"approved": "kept", "obsolete": "removes"}})}
    ),
    {BRAKE: ("SW_001", "SW_002", "SYS_001")},
)

SECOND_FILE = Scene(
    RequirementsImportAnswers(sources={STEERING: _source(STEERING, SURVEY_DRAFT, file="steering.json")}),
    {STEERING: ("STR-1", "STR-2")},
)


def _manifest_text(stored: RequirementsImportAnswers) -> str:
    text = "name: panel-fixtures\nmodel_root: model\n"
    return text if not stored.sources else block_replaced(text, stored)


def _held_requirement(identity: str, source: str) -> str:
    """One requirement file of *source*, as an earlier import of it left it."""
    return (
        f"id: {identity}\n"
        f"title: Title of {identity}\n"
        f"description: Text of {identity}.\n"
        "req_type: req\n"
        "version: 1\n"
        "source: external\n"
        "baseline: '1'\n"
        f"import_source: {json.dumps(source)}\n"
    )


def _project(base: Path, scene: Scene) -> Path:
    """A scratch project for *scene* with the build as ``needs.json`` beside its manifest; the manifest's path."""
    base.mkdir(parents=True)
    manifest = base / "swcraft.yaml"
    manifest.write_text(_manifest_text(scene.stored), encoding="utf-8", newline="\n")
    requirements = base / "model" / "requirements"
    requirements.mkdir(parents=True)
    for source, ids in scene.held.items():
        for identity in ids:
            (requirements / f"{identity}.yaml").write_text(
                _held_requirement(identity, source), encoding="utf-8", newline="\n"
            )
    shutil.copyfile(SPHINX_BUILD, base / "needs.json")
    return manifest


def _import(manifest: Path, *flags: str, draft: dict[str, Any] | None = None) -> subprocess.CompletedProcess[bytes]:
    """``swcraft import requirements`` over the project's ``needs.json``, *draft* on stdin when given."""
    argv = [sys.executable, "-m", "swcraft_tools.cli", "import", "requirements", "--source=needs.json"]
    argv += ["--project", manifest.name, *flags]
    if draft is not None:
        argv.append("--answers-on-stdin")
    return subprocess.run(
        argv,
        cwd=manifest.parent,
        env={**os.environ, "PYTHONUTF8": "1"},
        input=b"" if draft is None else json.dumps(draft).encode("utf-8"),
        capture_output=True,
        check=False,
    )


def _printed(run: subprocess.CompletedProcess[bytes]) -> str:
    """The run's stdout as :func:`_copy` reads a copy: UTF-8, the CRLF a Windows child writes as LF."""
    assert run.returncode == 0, run.stderr.decode("utf-8")
    return run.stdout.decode("utf-8").replace("\r\n", "\n")


def _questions(scene: Scene, draft: dict[str, Any] | None = None) -> Callable[[Path], str]:
    return lambda base: _printed(_import(_project(base, scene), "--questions", draft=draft))


def _first_summary(base: Path) -> str:
    return _printed(_import(_project(base, EMPTY), "--dry-run", "--summary", draft=SUMMARY_DRAFT))


def _re_import_summary(base: Path) -> str:
    """The summary after the form's first import was applied: the answers stored, the requirements held."""
    manifest = _project(base, EMPTY)
    _printed(_import(manifest, draft=SUMMARY_DRAFT))
    return _printed(_import(manifest, "--dry-run", "--summary"))


def _rename_summary(base: Path) -> str:
    """The summary of the build delivered under another project, answered a new version of the source it was."""
    manifest = _project(base, EMPTY)
    _printed(_import(manifest, draft=SUMMARY_DRAFT))
    needs = base / "needs.json"
    text = needs.read_text(encoding="utf-8")
    renamed = text.replace(json.dumps({"project": BRAKE})[1:-1], json.dumps({"project": RENAMED})[1:-1], 1)
    needs.write_text(renamed, encoding="utf-8", newline="\n")
    return _printed(_import(manifest, "--dry-run", "--summary", f"--as-source={BRAKE}"))


#: Each copy's path under :data:`PANEL_FIXTURES` (that of its vector too), and the CLI run that prints it.
CASES: dict[str, Callable[[Path], str]] = {
    "questions/first-import.json": _questions(EMPTY),
    "questions/drafted.json": _questions(EMPTY, SURVEY_DRAFT),
    "questions/new-value.json": _questions(NEW_VALUE),
    "questions/second-file.json": _questions(SECOND_FILE),
    "summary/first-import.json": _first_summary,
    "summary/re-import.json": _re_import_summary,
    "summary/rename.json": _rename_summary,
}


def _copy(name: str) -> str:
    return (PANEL_FIXTURES / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", sorted(CASES))
def test_each_copy_is_its_committed_vector(name: str) -> None:
    assert _copy(name) == (REQUIREMENTS_INTERCHANGE_FIXTURES / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", sorted(CASES))
def test_each_copy_is_what_a_fresh_cli_run_prints(name: str, tmp_path: Path) -> None:
    assert CASES[name](tmp_path / "project") == _copy(name)


def test_no_copy_is_left_over() -> None:
    copies = sorted(path.relative_to(PANEL_FIXTURES).as_posix() for path in PANEL_FIXTURES.rglob("*.json"))
    assert copies == sorted(CASES)


def test_the_copies_hold_what_the_form_s_tests_need() -> None:
    """Each case shows what its name says, so a regenerated vector cannot hollow one out."""
    read = {name: json.loads(_copy(name)) for name in CASES}
    assert [entry["topic"] for entry in read["questions/first-import.json"]["openQuestions"]][0] == "types"
    assert read["questions/drafted.json"]["openQuestions"] == []
    assert [entry["topic"] for entry in read["questions/new-value.json"]["openQuestions"]] == ["status"]
    assert read["questions/second-file.json"]["openQuestions"][0]["topic"] == "source"
    assert read["questions/first-import.json"]["clashes"] or read["questions/drafted.json"]["clashes"] == []
    first, again = read["summary/first-import.json"], read["summary/re-import.json"]
    assert (first["source"]["heldRequirements"], again["source"]["heldRequirements"]) == (0, 4)
    assert set(again["plan"]["counts"].values()) == {0}
    assert first["plan"]["digest"] != again["plan"]["digest"]
    rename = read["summary/rename.json"]
    assert (again["plan"]["changesNothing"], rename["plan"]["changesNothing"]) == (True, False)
    assert set(rename["plan"]["counts"].values()) == {0}
    assert rename["source"]["rename"] is not None


def regenerate() -> None:
    """Copy the vectors to :data:`PANEL_FIXTURES`; ``--regenerate-fixtures`` calls it."""
    for path in PANEL_FIXTURES.rglob("*.json"):
        path.unlink()
    for name in CASES:
        target = PANEL_FIXTURES / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REQUIREMENTS_INTERCHANGE_FIXTURES / name, target)
        print(f"wrote {target}")
