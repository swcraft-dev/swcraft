"""The requirements import under stored answers writes what the recorded mapping wrote.

``fixtures/requirements-format-1/`` holds, for every needs file of the interchange fixtures, one
``swcraft import requirements`` recorded under the retired mapping file (its ``README.md`` says what is
an oracle there). Each case is run again here the same way -- into a fresh copy of ``examples/basic``,
in process -- under the stored answers of the same meaning, translated from the recorded mapping
(:func:`answers_of`): the case's own mapping as ``mappings.json`` recorded it, or, for a case recorded
with no mapping, the mapping SWCraft's own names made (``bookkeeping.json``'s ``default_mapping``).

The run must end with the recorded exit code, add, change and remove exactly the recorded requirement
files, and print the recorded refusal. A written file is compared with ``delivered``, ``req_type`` and
``import_source`` left out, the three fields whose writing moved; ``import_source`` is asserted on its
own. The cases whose outcome moved are a closed list, each with its expected outcome written here
(:data:`ACCEPTED_NOW`, :data:`OPEN_QUESTION_NOW`, :data:`REFUSED_NOW`, :data:`REVISION_UNSET_NOW`).

What this does not reach: the printed report's text (only whether a report is printed, and its refusal
line, are compared), a needs file added after the record, and a meaning the retired mapping could not
state, such as two parent fields, which the interchange tests build on synthetic files.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
from model_builders import selected_needs, store_answers
from repo_paths import REPO_ROOT, REQUIREMENTS_INTERCHANGE_FIXTURES
from swcraft_tools import cli
from swcraft_tools.cli import QUESTIONS_OPEN_EXIT
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_answers import KEPT, NOT_IMPORTED, REMOVES, REQUIREMENT
from swcraft_tools.requirements_import import NOT_NAMED_LINE, QUESTIONS_TITLE, REFUSED_TITLE

RECORD = REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / "requirements-format-1"

#: The interchange fixtures the record was taken over.
INTERCHANGE = REQUIREMENTS_INTERCHANGE_FIXTURES

#: The cases recorded: one per needs file, and one ``--baseline RECORDED`` twin.
RECORDED_CASES = 46

#: The fixtures' directories of what the import prints, the survey and the summary, which hold no needs file.
COMMAND_OUTPUTS = ("questions", "summary")

#: A needs file of the fixtures with no case of its own: a byte copy of the one SWCraft's export wrote.
COPIES = {"output/consumer/swcraft/needs.json": "output/needs.json"}

#: The fixtures' directories of needs files written after the record for an oracle of their own, never a recorded
#: case: ``sources/`` is the two deliveries of the import-order oracle in ``test_requirements_import_sources.py``.
OTHER_ORACLES = ("sources",)

#: The needs files moved after the record, because the import accepts them now: the recorded path, and the path now.
MOVED = {
    "negative/need-source.json": "examples/need-source.json",
    "negative/need-version.json": "examples/need-version.json",
    "negative/unknown-need-key.json": "examples/unknown-need-key.json",
    "negative-reader-only/backlink-of-unknown-key.json": "examples/backlink-of-unknown-key.json",
}

_SWR_1 = (
    "id: SWR-1\n"
    "title: Title of SWR-1\n"
    "description: The software shall do what SWR-1 says.\n"
    "req_type: req\n"
    "version: 1\n"
    "source: external\n"
    "baseline: SRS-1\n"
    "delivered:\n"
    "  type: req\n"
    "import_source: {source}\n"
)

#: Refused when recorded, accepted now: the file each writes, by hand from its needs file, with the formerly refused
#: key not kept, as no answer names it.
ACCEPTED_NOW = {
    "negative--need-source": {"SWR-1.yaml": _SWR_1.format(source="need-source")},
    "negative--need-version": {"SWR-1.yaml": _SWR_1.format(source="need-version")},
    "negative--unknown-need-key": {"SWR-1.yaml": _SWR_1.format(source="unknown-need-key")},
    "negative-reader-only--backlink-of-unknown-key": {"SWR-1.yaml": _SWR_1.format(source="backlink-of-unknown-key")},
}

#: Where each of :data:`ACCEPTED_NOW`'s report names the formerly refused key: among the fields not kept, or as a
#: mirror.
NAMED_NOT_KEPT = {
    "negative--need-source": f"{NOT_NAMED_LINE} (1 field): source",
    "negative--need-version": f"{NOT_NAMED_LINE} (1 field): version",
    "negative--unknown-need-key": f"{NOT_NAMED_LINE} (1 field): priority",
    "negative-reader-only--backlink-of-unknown-key": "verifies_back: not kept, the mirror of 'verifies' (1 of 1 need)",
}

#: A refused value that is an open question now: the sentence the run is refused with.
OPEN_QUESTION_NOW = {
    "negative--bad-asil": (
        "questions open, so nothing was imported: the values 'E' (1) of 'asil' have no answer under "
        "requirements_import.sources.bad-asil.asil.asil"
    ),
}

#: Still refused, with the sentence of an answered field whose value is not a string: the pointer and the sentence.
REFUSED_NOW = {
    "negative--status-not-string": (
        "/versions/SRS-1/needs/SWR-1/status: must be a string or null: it is read for status"
    ),
    "negative--revision-not-string": "/versions/SRS-1/needs/SWR-1/revision: must be a string or null",
}

#: The case whose ``revision`` came from the mapped ``rev``: only a key spelled ``revision`` fills it now, and ``rev``,
#: which no translated answer names, is not kept.
REVISION_UNSET_NOW = "sphinx-build"

#: The three fields whose writing moved, left out of the comparison with the record.
_MOVED_FIELDS = ("req_type", "delivered", "import_source")


def _recorded_cases() -> list[dict[str, Any]]:
    paths = sorted((RECORD / "imports").glob("*/result.json"), key=lambda path: path.as_posix())
    return [json.loads(path.read_text(encoding="utf-8")) for path in paths]


CASES = _recorded_cases()


def _needs_now(case: dict[str, Any]) -> Path:
    """The case's needs file where it lies now."""
    name = Path(case["needs"]).relative_to(INTERCHANGE.relative_to(REPO_ROOT)).as_posix()
    return INTERCHANGE / MOVED.get(name, name)


def _recorded_mapping(case: dict[str, Any]) -> dict[str, Any]:
    """The mapping the case was recorded under, as the retired reader read it."""
    if case["mapping"] is None:
        return json.loads((RECORD / "bookkeeping.json").read_text(encoding="utf-8"))["default_mapping"]
    recorded = json.loads((RECORD / "mappings.json").read_text(encoding="utf-8"))
    return next(entry["mapping"] for entry in recorded if entry["file"] == case["mapping"])


def answers_of(mapping: dict[str, Any], needs: Path) -> RequirementsImportAnswers:
    """Translate a recorded *mapping* into the stored answers of the source *needs* is.

    ``req`` and ``spec`` answer *requirement*, a skipped type *not imported*; the ``asil``, ``derived_from``,
    ``document`` and ``status`` lines answer their questions with the key they name when a need holds it, and with
    none when no need does; each status of
    ``removed_status`` removes and every other status the file holds is kept. ``title`` and ``description`` are
    read from ``title`` and ``content`` whatever the mapping said, and no answer fills ``revision``.
    """
    try:
        document = json.loads(needs.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        document = None
    fields = mapping["fields"]
    needs_held = selected_needs(document)
    held = {key for raw in needs_held for key in raw}
    statuses = {
        raw[fields["status"]]
        for raw in needs_held
        if isinstance(raw.get(fields["status"]), str) and raw[fields["status"]]
    }
    project = document.get("project") if isinstance(document, dict) else None
    source = SourceAnswers(
        project=project if isinstance(project, str) else None,
        types={name: NOT_IMPORTED if kind == "ignore" else REQUIREMENT for name, kind in mapping["types"].items()},
        asil={fields["asil"]: {}} if fields["asil"] in held else {},
        parent=[fields["derived_from"]] if fields["derived_from"] in held else [],
        document=[fields["document"]] if fields["document"] in held else [],
        status={
            fields["status"]: {value: REMOVES if value in mapping["removed_status"] else KEPT for value in statuses}
        }
        if fields["status"] in held
        else {},
    )
    key = source.project if source.project is not None else PurePosixPath(needs.name).stem
    return RequirementsImportAnswers(sources={key: source})


def _requirement_files(project: Path) -> dict[str, str]:
    directory = project / "model" / "requirements"
    return {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted(directory.glob("*.yaml"), key=lambda path: path.as_posix())
    }


def _without_the_moved_fields(text: str) -> str:
    """A requirement file's text without the top-level lines of :data:`_MOVED_FIELDS`, a block's lines included."""
    kept: list[str] = []
    dropping = False
    for line in text.splitlines(keepends=True):
        if not line.startswith((" ", "-")):
            dropping = line.split(":", 1)[0] in _MOVED_FIELDS
        if not dropping:
            kept.append(line)
    return "".join(kept)


def _top_level(text: str, field: str) -> str | None:
    """The one-line value of the top-level *field* in a requirement file's text, if it holds one."""
    prefix = f"{field}: "
    return next((line.removeprefix(prefix) for line in text.splitlines() if line.startswith(prefix)), None)


def _run_in_process(project: Path, argv: list[str], monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.chdir(project)
    monkeypatch.setattr("sys.argv", ["swcraft", *argv])
    try:
        cli.main()
    except SystemExit as exit_:
        return 0 if exit_.code is None else int(exit_.code)
    return 0


def _argv_now(case: dict[str, Any], needs: Path) -> list[str]:
    """The recorded argv, its mapping pair gone and its source the file's name now."""
    argv = list(case["argv"])
    if "--mapping" in argv:
        del argv[argv.index("--mapping") : argv.index("--mapping") + 2]
    argv[argv.index("--source") + 1] = f"../source/{needs.name}"
    return argv


def _refusal_now(case: dict[str, Any], needs: Path) -> str:
    """The stderr the case is refused with now: the recorded one but where the closed list names another."""
    if case["case"] in OPEN_QUESTION_NOW:
        return f"Error: ../source/{needs.name}: {OPEN_QUESTION_NOW[case['case']]}\n"
    if case["case"] in REFUSED_NOW:
        return f"Error: ../source/{needs.name}: {REFUSED_NOW[case['case']]}\n"
    if case["case"] in ACCEPTED_NOW:
        return ""
    return case["stderr"]


def _hold_the_printed_report(stdout: str, stderr: str, argv: list[str]) -> None:
    """A refusal prints a report only when it came while the needs were read, its refusal line ending as stderr's.

    The needs are read once the file parsed (a key written twice is refused before) and its envelope was
    accepted: a refusal placed in a need, the count of needs disagreeing with the needs held, or an open question.
    """
    if not stderr:
        assert stdout.startswith("Requirements import: baseline ")
        return
    source = argv[argv.index("--source") + 1]
    refusal = stderr.removeprefix(f"Error: {source}: ").rstrip("\n")
    pointer, _, sentence = refusal.partition(": ")
    in_a_need = "/needs/" in pointer and not sentence.startswith("the key appears twice")
    question = refusal.startswith("questions open")
    if not (in_a_need or question or sentence.startswith("states ")):
        assert stdout == ""
        return
    lines = stdout.splitlines()
    assert lines[0] == (QUESTIONS_TITLE if question else REFUSED_TITLE)
    # The report escapes a lone surrogate that stderr replaces, so the pointer is not compared.
    assert lines[1].startswith("Refused: ") and lines[1].endswith(refusal if question else sentence)


def test_every_needs_file_of_the_fixtures_is_a_recorded_case():
    """Each needs file of the fixtures is a case (but a copy and another oracle's); each case's mapping is recorded."""
    held = {
        path.relative_to(INTERCHANGE).as_posix()
        for path in INTERCHANGE.rglob("*.json")
        if path.relative_to(INTERCHANGE).parts[0] not in (*COMMAND_OUTPUTS, *OTHER_ORACLES)
    }
    recorded = [_needs_now(case).relative_to(INTERCHANGE).as_posix() for case in CASES]
    assert len(CASES) == RECORDED_CASES
    assert set(recorded) == held - set(COPIES)
    assert len(recorded) - len(set(recorded)) == 1, "one file is recorded twice: once more with --baseline"
    for copy, original in COPIES.items():
        assert (INTERCHANGE / copy).read_bytes() == (INTERCHANGE / original).read_bytes()
    for case in CASES:
        assert _recorded_mapping(case)["types"], case["case"]


def test_the_closed_list_names_recorded_cases_only():
    names = {case["case"] for case in CASES}
    closed = {*ACCEPTED_NOW, *OPEN_QUESTION_NOW, *REFUSED_NOW, REVISION_UNSET_NOW}
    assert set(NAMED_NOT_KEPT) == set(ACCEPTED_NOW)
    assert closed <= names
    refused = {case["case"] for case in CASES if case["stderr"]}
    assert {*ACCEPTED_NOW, *OPEN_QUESTION_NOW, *REFUSED_NOW} <= refused


@pytest.mark.parametrize("case", CASES, ids=[case["case"] for case in CASES])
def test_the_import_under_the_translated_answers_writes_the_recorded_requirement_files(
    case: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    project = tmp_path / "project"
    shutil.copytree(REPO_ROOT / "examples" / "basic", project, ignore=shutil.ignore_patterns("dist", "views"))
    source = tmp_path / "source"
    source.mkdir()
    needs = _needs_now(case)
    shutil.copyfile(needs, source / needs.name)
    answers = answers_of(_recorded_mapping(case), needs)
    store_answers(project / "swcraft.yaml", answers)
    argv = _argv_now(case, needs)
    before = _requirement_files(project)

    code = _run_in_process(project, argv, monkeypatch)
    after = _requirement_files(project)
    captured = capsys.readouterr()

    expected_files = ACCEPTED_NOW.get(case["case"])
    refused = QUESTIONS_OPEN_EXIT if case["case"] in OPEN_QUESTION_NOW else case["exit"]
    assert code == (0 if expected_files is not None else refused)
    assert captured.err == _refusal_now(case, needs)
    _hold_the_printed_report(captured.out, captured.err, argv)
    written = {name: text for name, text in after.items() if before.get(name) != text}
    assert sorted(set(before) - set(after)) == case["removed"]
    if expected_files is not None:
        assert written == expected_files
        assert f"  {NAMED_NOT_KEPT[case['case']]}" in captured.out.splitlines()
        return
    assert sorted(written) == case["written"]
    (key,) = answers.sources
    for name, text in written.items():
        recorded = (RECORD / "imports" / case["case"] / "requirements" / name).read_text(encoding="utf-8")
        if case["case"] == REVISION_UNSET_NOW and _top_level(recorded, "revision") is not None:
            assert "revision: " not in text and "  rev: " not in text, name
            recorded = "".join(line for line in recorded.splitlines(keepends=True) if not line.startswith("revision: "))
        assert _without_the_moved_fields(text) == _without_the_moved_fields(recorded), name
        assert _top_level(text, "req_type") in (None, "req"), name
        assert _top_level(text, "import_source") == (None if "stub: true\n" in text else key), name
