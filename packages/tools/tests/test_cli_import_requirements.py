"""``swcraft import requirements`` through a subprocess: the report, the files, the refusals, the exit codes.

The planner's and the apply's rules are ``test_requirements_import.py``'s; this
module holds the command around them -- what it prints on which stream, what it
leaves on disk and with which exit code (0 on an applied, a dry or a survey run, 3 on
an open question or a clash, 1 on any other refusal), the usage refusals decided above
the pin, the pin itself, the survey (``--questions``) and the draft on stdin. Each case
runs a real ``python -m swcraft_tools.cli`` on a copy of ``examples/basic``, whose
one requirement is the architecture ``REQ_EXAMPLE_001``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from model_builders import answer_own_names, need, needs_document, store_answers
from process_support import run_captured
from repo_paths import REPO_ROOT, REQUIREMENTS_INTERCHANGE_FIXTURES
from swcraft_tools import cli
from swcraft_tools._version import __version__
from swcraft_tools.cli import import_commands
from swcraft_tools.cli.import_commands import MAPPING_GONE, PLAN_MOVED, PLAN_MOVED_EXIT, QUESTIONS_OPEN_EXIT
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_import import (
    EMPTY_LINE,
    KEYS_SECTION,
    NO_DELIVERY_VERSION,
    NO_REMOVAL_LINE,
    NONE_SECTION,
    NOT_KEPT_LINE,
    NOT_NAMED_LINE,
    PLAN_LINE,
    QUESTIONS_GUIDE,
    QUESTIONS_TITLE,
    REFUSED_TITLE,
)
from swcraft_tools.requirements_survey import CONSEQUENCES
from swcraft_tools.yaml_load import load_yaml_document

#: The command an in-process run puts in ``sys.argv`` ahead of its options.
_IN_PROCESS = ("swcraft", "import", "requirements")

SIBLINGS_SOURCE_SENTENCE = "Error: --source is required.  Run: swcraft import requirements --source FILE --project PATH"


# Helpers


@pytest.fixture
def manifest(tmp_path: Path) -> Path:
    """A copy of ``examples/basic`` without its build outputs; its manifest path."""
    project = tmp_path / "project"
    shutil.copytree(REPO_ROOT / "examples" / "basic", project, ignore=shutil.ignore_patterns("dist", "views"))
    return project / "swcraft.yaml"


def requirement_files(manifest: Path) -> dict[str, str]:
    directory = manifest.parent / "model" / "requirements"
    return {
        path.name: path.read_text(encoding="utf-8") for path in sorted(directory.glob("*.yaml"), key=lambda p: p.name)
    }


def project_files(manifest: Path) -> dict[str, bytes]:
    root = manifest.parent
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


#: The Sphinx-Needs ``project`` of every needs file :func:`write_needs` writes: the source's key, whatever the file's
#: name.
PROJECT = "brake"


def write_needs(directory: Path, *needs: dict[str, Any], baseline: str = "SRS-1", name: str = "needs.json") -> Path:
    path = directory / name
    document = {"project": PROJECT, **needs_document(*needs, baseline=baseline)}
    path.write_text(json.dumps(document, indent=2), encoding="utf-8", newline="\n")
    return path


def answer(manifest: Path, source: Path | str, *, context: tuple[str, ...] = ()) -> None:
    """Store the answers in SWCraft's own names for *source* (spelled as the command takes it) in the manifest.

    *context* is the ``context`` answer: the fields kept beside the type and the status.
    """
    path = Path(source) if Path(source).is_absolute() else manifest.parent / source
    if path.is_file():
        answer_own_names(manifest, path, context=context)


def run(*argv: str, cwd: Path, console: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run the CLI in UTF-8 mode, or with *console* as the inherited stream encoding and no UTF-8 mode.

    Either way the output is decoded as UTF-8: ``main`` re-encodes both streams first
    (``env.force_utf8_streams``), which is what the *console* cases hold.
    """
    if console is None:
        env = {**os.environ, "PYTHONUTF8": "1"}
    else:
        env = {key: value for key, value in os.environ.items() if key != "PYTHONUTF8"}
        env.update(PYTHONUTF8="0", PYTHONIOENCODING=console)
    return run_captured([sys.executable, "-m", "swcraft_tools.cli", *argv], cwd, env=env)


def import_requirements(
    manifest: Path, source: Path | str, *extra: str, console: str | None = None, own_names: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run ``import requirements``, the answers in SWCraft's own names for *source* stored first (:func:`answer`).

    *own_names* false runs it with the manifest's answers as they stand.
    """
    if own_names:
        answer(manifest, source)
    return run(
        "import",
        "requirements",
        "--source",
        str(source),
        "--project",
        str(manifest),
        *extra,
        cwd=manifest.parent,
        console=console,
    )


SWR_12 = (
    "id: SWR-12\n"
    "title: Title of SWR-12\n"
    "description: Text of SWR-12.\n"
    "req_type: req\n"
    "version: 1\n"
    "source: external\n"
    "derived_from:\n"
    "- SG-1@1\n"
    "baseline: SRS-1\n"
    "delivered:\n"
    "  type: req\n"
    f"import_source: {PROJECT}\n"
)

SG_1_STUB = (
    "id: SG-1\n"
    "title: SG-1\n"
    "description: Placeholder - named as a parent by SWR-12, not in the import.\n"
    "req_type: req\n"
    "version: 1\n"
    "source: external\n"
    "stub: true\n"
)


def keys_section(*rows: str) -> str:
    """The report's closing key table of *rows*."""
    return f"\n{KEYS_SECTION}:\n" + "".join(f"  {row}\n" for row in rows)


def none_section(*questions: str) -> str:
    """The report's section of the field *questions* answered none, each with its consequence."""
    return f"\n{NONE_SECTION}:\n" + "".join(f"  {CONSEQUENCES[question].sentence}.\n" for question in questions)


def before_the_keys(report: str) -> str:
    """*report* up to its last two sections, the answers none and the key table."""
    for title in (NONE_SECTION, KEYS_SECTION):
        report = report.partition(f"\n{title}:\n")[0]
    return report


def without_the_plan(report: str) -> str:
    """*report* without its one ``Plan:`` line, which a dry run prints."""
    lines = report.splitlines(keepends=True)
    plans = [line for line in lines if line.startswith(PLAN_LINE)]
    assert len(plans) == 1 and re.fullmatch(r"Plan: sha256:[0-9a-f]{64}\n", plans[0]), plans
    return "".join(line for line in lines if not line.startswith(PLAN_LINE))


#: The answers none and the key table of ``need("SWR-12", derived_from=[...])`` read in SWCraft's own names.
SWR_12_KEYS = none_section("asil", "document", "status") + keys_section(
    "id: identity (1 of 1 need)",
    "type: identity (1 of 1 need)",
    "title: title (1 of 1 need)",
    "content: description (1 of 1 need)",
    "derived_from: read into parent (1 of 1 need)",
)

APPLIED_REPORT = (
    "Requirements import: baseline SRS-1 (from the file)\n"
    f"{NO_REMOVAL_LINE}\n"
    "Summary: 1 added, 0 changed, 0 removed, 1 stubs created, 0 source updates\n"
    "\n"
    "Added:\n"
    "  SWR-12 (v1)\n"
    "\n"
    "Stubs created:\n"
    "  SG-1 (v1), named by SWR-12\n" + SWR_12_KEYS
)


# The runs that succeed


class TestARunThatIsNotRefused:
    def test_a_dry_run_prints_the_report_writes_nothing_and_exits_0(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]))
        answer(manifest, source)
        before = project_files(manifest)

        completed = import_requirements(manifest, source, "--dry-run")

        assert completed.returncode == 0, completed.stderr
        assert without_the_plan(completed.stdout) == APPLIED_REPORT.replace(
            "Summary:", "Dry run: nothing was written.\nSummary:", 1
        )
        assert completed.stderr == ""
        assert project_files(manifest) == before

    def test_an_applied_run_writes_the_files_and_no_audit_record_and_exits_0(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]))
        before = project_files(manifest)

        completed = import_requirements(manifest, source)

        assert completed.returncode == 0, completed.stderr
        assert completed.stdout == APPLIED_REPORT
        assert completed.stderr == ""
        assert requirement_files(manifest) == {
            "REQ_EXAMPLE_001.yaml": before["model/requirements/REQ_EXAMPLE_001.yaml"].decode("utf-8"),
            "SG-1.yaml": SG_1_STUB,
            "SWR-12.yaml": SWR_12,
        }
        after = project_files(manifest)
        assert set(after) - set(before) == {"model/requirements/SG-1.yaml", "model/requirements/SWR-12.yaml"}
        assert not any(path.endswith("audit.jsonl") for path in after)
        assert not any(path.endswith(".tmp") for path in after)

    def test_a_second_identical_run_changes_nothing(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]))
        assert import_requirements(manifest, source).returncode == 0
        before = project_files(manifest)

        completed = import_requirements(manifest, source)

        assert completed.returncode == 0, completed.stderr
        assert (
            completed.stdout
            == (
                "Requirements import: baseline SRS-1 (from the file)\n"
                f"{NO_REMOVAL_LINE}\n"
                "Summary: 0 added, 0 changed, 0 removed, 0 stubs created, 0 source updates\n"
                "No change.\n"
            )
            + SWR_12_KEYS
        )
        assert project_files(manifest) == before

    @pytest.mark.parametrize("dry_run", [False, True], ids=["applied", "dry"])
    def test_report_writes_the_printed_report(self, manifest: Path, tmp_path: Path, dry_run: bool) -> None:
        source = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]))
        report = tmp_path / "report.txt"

        completed = import_requirements(manifest, source, "--report", str(report), *(["--dry-run"] if dry_run else []))

        assert completed.returncode == 0, completed.stderr
        assert report.read_text(encoding="utf-8") == completed.stdout

    @pytest.mark.parametrize("dry_run", [True, False])
    @pytest.mark.parametrize("name", ["report.md", "Report.Md"])
    def test_a_markdown_report_path_gets_the_markdown_form(
        self, manifest: Path, tmp_path: Path, dry_run: bool, name: str
    ) -> None:
        source = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]))
        report = tmp_path / name

        completed = import_requirements(manifest, source, "--report", str(report), *(["--dry-run"] if dry_run else []))

        assert completed.returncode == 0, completed.stderr
        markdown = report.read_bytes().decode("utf-8")
        assert markdown.startswith(
            "# Requirements import\\: baseline SRS-1 (from the file)\n\nRemoved by status\\: none"
        )
        assert "\n**Summary\\: 1 added, 0 changed, 0 removed, 1 stubs created, 0 source updates**\n" in markdown
        assert "\n## Added\n\n- SWR-12 (v1)\n" in markdown
        assert ("Dry run\\: nothing was written\\." in markdown) is dry_run
        assert "\r" not in markdown
        assert completed.stdout.startswith("Requirements import: baseline SRS-1 (from the file)\n"), (
            "stdout keeps the text"
        )

    def test_a_second_run_changes_one_requirement_and_removes_another(self, manifest: Path, tmp_path: Path) -> None:
        # SG-1 is delivered, not a stub: a status removes a requirement of the file's source, never a held stub.
        first = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]), need("SG-1"), name="first.json")
        assert import_requirements(manifest, first).returncode == 0
        second = write_needs(
            tmp_path,
            need("SWR-12", content="The new text.", derived_from=["SG-1"]),
            need("SG-1", status="rejected"),
            name="second.json",
        )

        completed = import_requirements(manifest, second)

        assert completed.returncode == 0, completed.stderr
        assert completed.stdout == (
            "Requirements import: baseline SRS-1 (from the file)\n"
            "Summary: 0 added, 1 changed, 1 removed, 0 stubs created, 0 source updates\n"
            "\n"
            "Changed:\n"
            "  SWR-12 v1 → v2 (description)\n"
            "    text: numbers removed 12; terms added: new; terms removed: swr\n"
            "\n"
            "Removed:\n"
            "  SG-1 (was v1; status 'rejected')\n"
            "\n"
            "Links now naming no requirement:\n"
            "  Requirement 'SWR-12' derives from 'SG-1@1'\n"
        ) + none_section("asil", "document") + keys_section(
            "id: identity (2 of 2 needs)",
            "type: identity (2 of 2 needs)",
            "title: title (2 of 2 needs)",
            "content: description (2 of 2 needs)",
            "derived_from: read into parent (1 of 2 needs)",
            "status: read into status (1 of 2 needs)",
        )
        files = requirement_files(manifest)
        assert "SG-1.yaml" not in files
        assert files["SWR-12.yaml"] == SWR_12.replace("Text of SWR-12.", "The new text.").replace(
            "version: 1", "version: 2"
        )

    def test_a_later_delivery_is_a_complete_set(self, manifest: Path, tmp_path: Path) -> None:
        first = write_needs(
            tmp_path, need("SWR-12", derived_from=["SG-1"]), need("SWR-13"), need("SG-1"), name="first.json"
        )
        assert import_requirements(manifest, first).returncode == 0
        second = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]), name="second.json")

        completed = import_requirements(manifest, second)

        assert completed.returncode == 0, completed.stderr
        assert (
            completed.stdout
            == (
                "Requirements import: baseline SRS-1 (from the file)\n"
                f"{NO_REMOVAL_LINE}\n"
                "Summary: 0 added, 1 changed, 1 removed, 0 stubs created, 0 source updates\n"
                "\n"
                "Changed:\n"
                "  SG-1 v1 → v2 (replaced by a stub: absent from this delivery)\n"
                "\n"
                "Removed:\n"
                "  SWR-13 (was v1; absent from this delivery)\n"
                "\n"
                "Parent versions updated:\n"
                "  SWR-12 (SG-1@2)\n"
            )
            + SWR_12_KEYS
        )
        files = requirement_files(manifest)
        assert set(files) == {"REQ_EXAMPLE_001.yaml", "SG-1.yaml", "SWR-12.yaml"}
        assert files["SG-1.yaml"] == SG_1_STUB.replace("version: 1", "version: 2")
        assert files["SWR-12.yaml"] == SWR_12.replace("SG-1@1", "SG-1@2")


class TestAConsoleThatIsNotUtf8:
    """A Windows console or a redirected stream in cp1252, without Python's UTF-8 mode."""

    def test_a_changed_requirement_is_reported_and_the_run_exits_0(self, manifest: Path, tmp_path: Path) -> None:
        first = write_needs(tmp_path, need("SWR-12"), name="first.json")
        assert import_requirements(manifest, first, console="cp1252").returncode == 0
        second = write_needs(tmp_path, need("SWR-12", content="The new text."), name="second.json")

        completed = import_requirements(manifest, second, console="cp1252")

        assert completed.returncode == 0, completed.stderr
        assert "  SWR-12 v1 → v2 (description)\n" in completed.stdout
        assert "version: 2\n" in requirement_files(manifest)["SWR-12.yaml"]

    def test_an_id_the_console_cannot_encode_is_printed_and_written_as_utf8(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = write_needs(tmp_path, need("SWR-\u03a9"))
        report = tmp_path / "report.txt"

        completed = import_requirements(manifest, source, "--report", str(report), console="cp1252")

        assert completed.returncode == 0, completed.stderr
        assert "Added:\n  SWR-\u03a9 (v1)\n" in completed.stdout
        assert "SWR-\u03a9.yaml" in requirement_files(manifest)
        assert "  SWR-\u03a9 (v1)\n" in report.read_text(encoding="utf-8")


# Refusals: every one exits 1 and writes nothing


class TestARefusedRun:
    def _refused(self, manifest: Path, source: Path | str, *extra: str) -> str:
        answer(manifest, source)
        before = project_files(manifest)
        completed = import_requirements(manifest, source, *extra)
        assert completed.returncode == 1, completed.stdout
        assert completed.stdout == ""
        assert project_files(manifest) == before
        return completed.stderr

    def test_a_source_that_does_not_exist_is_named_as_given(self, manifest: Path) -> None:
        error = self._refused(manifest, "no-such-needs.json")
        assert error.startswith("Error: no-such-needs.json: cannot read the file"), error

    def test_a_file_that_is_not_json_is_refused(self, manifest: Path, tmp_path: Path) -> None:
        source = tmp_path / "broken.json"
        source.write_text("{not json", encoding="utf-8", newline="\n")
        error = self._refused(manifest, source)
        assert error.startswith(f"Error: {source}: "), error

    def test_a_profile_violation_names_its_json_key_path(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1", title=7))
        answer(manifest, source)
        before = project_files(manifest)
        completed = import_requirements(manifest, source)
        assert completed.returncode == 1, completed.stdout
        assert completed.stderr.startswith(f"Error: {source}: /versions/SRS-1/needs/SWR-1/title: "), completed.stderr
        assert completed.stdout.startswith(f"{REFUSED_TITLE}\n")
        assert project_files(manifest) == before

    def test_an_id_an_architecture_requirement_holds_is_refused_and_named(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("REQ_EXAMPLE_001"), need("SWR-1"))
        error = self._refused(manifest, source)
        assert error == (
            "Error: the requirements import is refused and nothing was written:\n"
            "  'REQ_EXAMPLE_001' is the id of an architecture requirement: the import changes only external "
            "requirements, and that requirement is left untouched\n"
        )

    def test_a_dry_run_is_refused_the_same_way(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("REQ_EXAMPLE_001"))
        error = self._refused(manifest, source, "--dry-run")
        assert "'REQ_EXAMPLE_001' is the id of an architecture requirement" in error

    def test_no_refusal_names_the_project_s_absolute_path(self, manifest: Path, tmp_path: Path) -> None:
        # The two-files refusal is the one that names model files: by their model-root-relative names.
        requirements = manifest.parent / "model" / "requirements"
        (requirements / "SWR-1-copy.yaml").write_text(
            "id: SWR-1\ntitle: T\ndescription: D.\nreq_type: req\nversion: 1\nsource: external\n",
            encoding="utf-8",
            newline="\n",
        )
        (requirements / "SWR-1.yaml").write_text(
            "id: SWR-1\ntitle: T\ndescription: D.\nreq_type: req\nversion: 1\nsource: external\n",
            encoding="utf-8",
            newline="\n",
        )
        source = write_needs(tmp_path, need("SWR-1"))
        error = self._refused(manifest, source)
        assert "(requirements/SWR-1-copy.yaml, requirements/SWR-1.yaml)" in error
        assert str(manifest.parent) not in error
        assert manifest.parent.as_posix() not in error

    def test_a_baseline_no_report_file_could_hold_is_refused_before_a_removal_commits(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        # A rejection-only import writes nothing the read-back would see, so the reader is what
        # keeps a lone surrogate out of the report: refused, the removal never made, the old
        # --report file left as it was.
        assert import_requirements(manifest, write_needs(tmp_path, need("SWR-1"))).returncode == 0
        report = tmp_path / "report.txt"
        report.write_text("the previous report\n", encoding="utf-8", newline="\n")
        source = write_needs(tmp_path, need("SWR-1", status="rejected"), baseline="SRS-\ud800", name="reject.json")
        error = self._refused(manifest, source, "--report", str(report))
        assert error.startswith(f"Error: {source}: /current_version: holds a lone surrogate (U+D800)"), error
        assert report.read_text(encoding="utf-8") == "the previous report\n"

    def test_a_removal_whose_report_cannot_be_rendered_is_refused_before_it_commits(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        # A hexadecimal `version` of 4,000 digits is an integer YAML and the model accept and no
        # decimal string can hold (CPython's 4,300-digit limit): the report is rendered before the
        # apply, so the removal is never made. The requirement is the file's source's, which alone a status removes.
        stored = manifest.parent / "model" / "requirements" / "SWR-1.yaml"
        stored.write_text(
            "id: SWR-1\ntitle: T\ndescription: D.\nreq_type: req\nversion: 0x"
            + "f" * 4000
            + f"\nsource: external\nimport_source: {PROJECT}\n",
            encoding="utf-8",
            newline="\n",
        )
        report = tmp_path / "report.txt"
        source = write_needs(tmp_path, need("SWR-1", status="rejected"))
        error = self._refused(manifest, source, "--report", str(report))
        assert error.startswith("Error: the import's report cannot be rendered, so nothing was written ("), error
        assert "Traceback" not in error
        assert stored.exists()
        assert not report.exists()

    @pytest.mark.parametrize("name", ["report.txt", "report.md"])
    def test_a_refused_run_writes_no_report(self, manifest: Path, tmp_path: Path, name: str) -> None:
        source = write_needs(tmp_path, need("REQ_EXAMPLE_001"))
        report = tmp_path / name
        self._refused(manifest, source, "--report", str(report))
        assert not report.exists()

    def test_a_report_directory_that_does_not_exist_is_refused_before_anything_is_written(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        report = tmp_path / "absent" / "report.txt"
        error = self._refused(manifest, source, "--report", str(report))
        assert error == f"Error: --report {report}: the directory {report.parent} does not exist.\n"


class TestARefusalWhileTheNeedsAreRead:
    """A refusal while the needs are read prints the whole key table, writes it to ``--report``, then exits 1."""

    def _two_unknown_keys(self, manifest: Path, tmp_path: Path, report: Path) -> subprocess.CompletedProcess[str]:
        source = write_needs(tmp_path, need("SWR-1", owner={"name": "me"}), need("SWR-2", reviewer="you"))
        answer(manifest, source, context=("owner", "reviewer"))
        before = project_files(manifest)
        completed = import_requirements(manifest, source, "--dry-run", "--report", str(report), own_names=False)
        assert completed.returncode == 1, completed.stdout
        assert project_files(manifest) == before
        assert completed.stderr.startswith(
            f"Error: {source}: /versions/SRS-1/needs/SWR-1/owner: must be a string, a number"
        )
        assert len(completed.stderr.splitlines()) == 1
        return completed

    def test_two_unknown_keys_on_two_needs_are_both_listed_in_one_run(self, manifest: Path, tmp_path: Path) -> None:
        completed = self._two_unknown_keys(manifest, tmp_path, tmp_path / "report.txt")
        lines = completed.stdout.splitlines()
        assert lines[0] == REFUSED_TITLE
        assert lines[1].startswith("Refused: /versions/SRS-1/needs/SWR-1/owner: must be a string, a number")
        assert lines[-2:] == ["  owner: kept (1 of 2 needs)", "  reviewer: kept (1 of 2 needs)"]
        assert (tmp_path / "report.txt").read_text(encoding="utf-8") == completed.stdout

    def test_a_markdown_report_gets_the_refusal_and_the_table(self, manifest: Path, tmp_path: Path) -> None:
        self._two_unknown_keys(manifest, tmp_path, tmp_path / "report.md")
        markdown = (tmp_path / "report.md").read_bytes().decode("utf-8")
        assert markdown.startswith("# Requirements import\\: refused\n")
        assert f"\n## {KEYS_SECTION}\n" in markdown
        assert "- reviewer\\: kept (1 of 2 needs)\n" in markdown
        assert "\r" not in markdown

    def test_an_open_question_names_where_its_answer_goes_on_the_error_line_and_in_the_report(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1", asil="high"))
        completed = import_requirements(manifest, source, "--dry-run")
        sentence = (
            "questions open, so nothing was imported: the values 'high' (1) of 'asil' have no answer under "
            f"requirements_import.sources.{PROJECT}.asil.asil"
        )
        assert completed.returncode == QUESTIONS_OPEN_EXIT
        assert completed.stderr == f"Error: {source}: {sentence}\n"
        assert completed.stdout.splitlines()[:2] == [QUESTIONS_TITLE, f"Refused: {sentence}"]

    def test_on_one_console_the_report_comes_before_the_error_line(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1", owner={"name": "me"}))
        answer(manifest, source, context=("owner",))
        completed = subprocess.run(
            [sys.executable, "-m", "swcraft_tools.cli", *_IN_PROCESS[1:], "--source", str(source)]
            + ["--project", str(manifest), "--dry-run"],
            cwd=str(manifest.parent),
            env={**os.environ, "PYTHONUTF8": "1"},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert completed.returncode == 1
        lines = completed.stdout.splitlines()
        assert lines[0] == REFUSED_TITLE
        assert lines[-2] == "  owner: kept (1 of 1 need)"
        assert lines[-1].startswith(f"Error: {source}: /versions/SRS-1/needs/SWR-1/owner: must be a string, a number")

    def test_a_report_file_that_cannot_be_written_keeps_the_refusal_on_stderr(
        self, manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1", owner={"name": "me"}))
        answer(manifest, source, context=("owner",))
        # A directory where the report file should be: the write fails after the run has refused.
        report = tmp_path / "report.md"
        report.mkdir()
        monkeypatch.chdir(manifest.parent)
        argv = [*_IN_PROCESS, "--source", str(source), "--project", str(manifest)]
        monkeypatch.setattr("sys.argv", [*argv, "--dry-run", "--report", str(report)])
        with pytest.raises(SystemExit) as caught:
            cli.main()
        assert caught.value.code == 1
        captured = capsys.readouterr()
        assert captured.out.splitlines()[0] == REFUSED_TITLE
        errors = captured.err.splitlines()
        assert len(errors) == 2
        assert errors[0].startswith(f"Error: {source}: /versions/SRS-1/needs/SWR-1/owner: must be a string, a number")
        assert errors[1].startswith(f"Error: the import was refused and its report printed, but --report {report} ")

    @pytest.mark.parametrize("renderer", ["render_refusal", "render_refusal_markdown"])
    def test_a_refusal_whose_report_cannot_be_rendered_still_prints_its_error_line(
        self,
        manifest: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        renderer: str,
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1", owner={"name": "me"}))
        answer(manifest, source, context=("owner",))
        report = tmp_path / "report.md"

        def render(error: Any) -> str:
            raise ValueError("injected render failure")

        monkeypatch.setattr(import_commands, renderer, render)
        monkeypatch.chdir(manifest.parent)
        argv = [*_IN_PROCESS, "--source", str(source), "--project", str(manifest)]
        monkeypatch.setattr("sys.argv", [*argv, "--dry-run", "--report", str(report)])
        with pytest.raises(SystemExit) as caught:
            cli.main()
        assert caught.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        errors = captured.err.splitlines()
        assert len(errors) == 2
        assert errors[0].startswith(f"Error: {source}: /versions/SRS-1/needs/SWR-1/owner: must be a string, a number")
        assert errors[1] == (
            "Warning: the refusal's report cannot be rendered, so none was printed or written "
            "(injected render failure)."
        )
        assert not report.exists()


class TestAFailedApply:
    """The report is rendered before the apply and printed after it: a failure of either prints none (in process)."""

    def test_a_failed_apply_exits_1_prints_no_report_and_writes_nothing(
        self, manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        source = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]))
        answer(manifest, source)
        report = tmp_path / "report.txt"
        before = project_files(manifest)

        def replace(src: Any, dst: Any) -> None:
            raise OSError("injected rename failure")

        monkeypatch.setattr(os, "replace", replace)
        argv = [
            *_IN_PROCESS,
            "--source",
            str(source),
            "--project",
            str(manifest),
        ]
        monkeypatch.setattr("sys.argv", [*argv, "--report", str(report)])
        with pytest.raises(SystemExit) as caught:
            cli.main()
        monkeypatch.undo()

        assert caught.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.startswith("Error: ") and "injected rename failure" in captured.err
        assert project_files(manifest) == before
        assert not report.exists()

    @pytest.mark.parametrize(
        ("name", "renderer"), [("report.txt", "render_report"), ("report.md", "render_report_markdown")]
    )
    def test_a_report_that_cannot_be_rendered_refuses_before_the_apply(
        self,
        manifest: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        name: str,
        renderer: str,
    ) -> None:
        source = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]))
        answer(manifest, source)
        report = tmp_path / name
        before = project_files(manifest)

        def render(plan: Any, *, dry_run: bool) -> str:
            raise ValueError("injected render failure")

        monkeypatch.setattr(import_commands, renderer, render)
        argv = [
            *_IN_PROCESS,
            "--source",
            str(source),
            "--project",
            str(manifest),
        ]
        monkeypatch.setattr("sys.argv", [*argv, "--report", str(report)])
        with pytest.raises(SystemExit) as caught:
            cli.main()
        monkeypatch.undo()

        assert caught.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == (
            "Error: the import's report cannot be rendered, so nothing was written (injected render failure).\n"
        )
        assert project_files(manifest) == before
        assert not report.exists()

    @pytest.mark.parametrize("dry_run", [False, True], ids=["applied", "dry"])
    @pytest.mark.parametrize("name", ["report.txt", "report.md"])
    def test_a_report_that_cannot_be_written_after_the_run_says_the_run_completed(
        self,
        manifest: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        name: str,
        dry_run: bool,
    ) -> None:
        source = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]))
        answer(manifest, source)
        report = tmp_path / name
        real_write_text = Path.write_text

        def write_text(self: Path, *args: Any, **kwargs: Any) -> int:
            # The report is written to a new sibling of PATH, then renamed onto it.
            if self.parent == report.parent and self.name.startswith(f"{report.name}."):
                raise OSError(28, "No space left on device")
            return real_write_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", write_text)
        argv = [
            *_IN_PROCESS,
            "--source",
            str(source),
            "--project",
            str(manifest),
        ]
        monkeypatch.setattr("sys.argv", [*argv, "--report", str(report), *(["--dry-run"] if dry_run else [])])
        with pytest.raises(SystemExit) as caught:
            cli.main()
        monkeypatch.undo()

        assert caught.value.code == 1
        captured = capsys.readouterr()
        assert captured.out.startswith("Requirements import: baseline SRS-1 (from the file)\n")
        done = "the dry run completed" if dry_run else "the import was applied"
        assert captured.err == (
            f"Error: {done} and its report printed, but --report {report} could not be written "
            "(No space left on device).\n"
        )
        assert ("SWR-12.yaml" in requirement_files(manifest)) is not dry_run
        assert not report.exists()

    def test_a_restore_that_fails_is_named_on_stderr_by_its_storage_name(
        self, manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        source = write_needs(tmp_path, need("SWR-12"), need("SWR-13"))
        answer(manifest, source)
        real_replace, real_unlink = os.replace, Path.unlink
        replaced: list[Path] = []

        def replace(src: Any, dst: Any) -> None:
            if replaced:  # the first rename lands, the second fails: the rollback has one to undo
                raise OSError("injected rename failure")
            real_replace(src, dst)
            replaced.append(Path(dst))

        def unlink(self: Path, missing_ok: bool = False) -> None:
            if self in replaced:
                raise PermissionError("injected restore failure")
            real_unlink(self, missing_ok=missing_ok)

        monkeypatch.setattr(os, "replace", replace)
        monkeypatch.setattr(Path, "unlink", unlink)
        argv = [
            *_IN_PROCESS,
            "--source",
            str(source),
            "--project",
            str(manifest),
        ]
        monkeypatch.setattr("sys.argv", argv)
        with pytest.raises(SystemExit) as caught:
            cli.main()
        monkeypatch.undo()

        assert caught.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        unrestored = replaced[0].relative_to(manifest.parent / "model").as_posix()
        assert captured.err.splitlines() == [
            "Error: injected rename failure",
            f"the rollback could not restore: {unrestored}",
        ]
        assert str(manifest.parent) not in captured.err


# Usage refusals, decided above the pin


def _pin(manifest: Path, version: str) -> None:
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(text + f'toolchain_version: "{version}"\n', encoding="utf-8", newline="\n")


class TestTheUsageRefusals:
    @pytest.mark.parametrize(
        ("flags", "sentence"),
        [
            (["--packages", "P"], "Error: --packages applies only to 'import model'.\n"),
            (["--force"], "Error: --force applies only to 'import model'.\n"),
            (["--verbose"], "Error: --verbose applies only to 'import model'.\n"),
            (["--update"], "Error: --update applies only to 'import component'.\n"),
            (["--replace-access-lists"], "Error: --replace-access-lists applies only to 'import component'.\n"),
        ],
        ids=["packages", "force", "verbose", "update", "replace-access-lists"],
    )
    def test_each_foreign_flag_is_refused_by_name_above_the_pin(
        self, manifest: Path, tmp_path: Path, flags: list[str], sentence: str
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        answer(manifest, source)
        _pin(manifest, "9.9.9")
        before = project_files(manifest)

        completed = import_requirements(manifest, source, *flags)

        assert completed.returncode == 1
        assert completed.stderr == sentence
        assert project_files(manifest) == before

    def test_a_missing_source_is_refused_with_the_siblings_sentence_above_the_pin(self, manifest: Path) -> None:
        _pin(manifest, "9.9.9")
        completed = run("import", "requirements", "--project", str(manifest), cwd=manifest.parent)
        assert completed.returncode == 1
        assert completed.stderr == SIBLINGS_SOURCE_SENTENCE + "\n"

    def test_a_missing_project_is_refused(self, tmp_path: Path) -> None:
        completed = run("import", "requirements", "--source", "needs.json", cwd=tmp_path)
        assert completed.returncode == 1
        assert completed.stderr == "Error: --project is required.  Run: swcraft import requirements --project PATH\n"


class TestThePin:
    @pytest.mark.parametrize("dry_run", [False, True], ids=["applied", "dry"])
    def test_a_mismatched_pin_refuses_dry_run_included(self, manifest: Path, tmp_path: Path, dry_run: bool) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        answer(manifest, source)
        _pin(manifest, "9.9.9")
        before = project_files(manifest)

        completed = import_requirements(manifest, source, *(["--dry-run"] if dry_run else []))

        assert completed.returncode == 1
        assert completed.stdout == ""
        assert completed.stderr.startswith("Error: this project's swcraft.yaml pins toolchain_version 9.9.9")
        assert __version__ in completed.stderr
        assert project_files(manifest) == before

    def test_a_matching_pin_imports(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        _pin(manifest, __version__)

        completed = import_requirements(manifest, source)

        assert completed.returncode == 0, completed.stderr
        assert "SWR-1.yaml" in requirement_files(manifest)


# The committed build through stored answers, and --baseline

#: The committed Sphinx-Needs 9.2.0 build.
SPHINX_BUILD = REQUIREMENTS_INTERCHANGE_FIXTURES / "sphinx-build"

#: The build's project, which names its source.
BRAKE = "Brake system requirements"

#: The answers the build's ``conf.py`` implies, as the team would store them, its parent link kept raw.
TEAM_ANSWERS = RequirementsImportAnswers(
    sources={
        BRAKE: SourceAnswers(
            project=BRAKE,
            file="needs.json",
            types={"sysreq": "requirement", "swreq": "requirement", "test": "not imported"},
            asil={"safety": {}},
            parent=["parent"],
            document=["docname"],
            status={"status": {"approved": "kept", "open": "kept", "obsolete": "removes"}},
            context=["parent"],
        )
    }
)

SPHINX_REPORT = (
    "Requirements import: baseline SYS-2.1 (from the file)\n"
    "Not imported: 1 need of a type answered not imported (test)\n"
    "Summary: 4 added, 0 changed, 0 removed, 0 stubs created, 0 source updates\n"
    "\n"
    "Added:\n"
    "  SW_001 (v1)\n"
    "  SW_002 (v1)\n"
    "  SW_003 (v1)\n"
    "  SYS_001 (v1)\n"
    "\n"
    "Removed by status, not in the model:\n"
    "  SYS_002 (status 'obsolete')\n"
)

SW_002 = (
    "id: SW_002\n"
    "title: Brake request plausibility\n"
    "description: The software shall reject a brake request outside 0 to 100 %.\n"
    "req_type: req\n"
    "version: 1\n"
    "source: external\n"
    "derived_from:\n"
    "- SW_001@1\n"
    "- SYS_001@1\n"
    "document: index\n"
    "baseline: SYS-2.1\n"
    "delivered:\n"
    "  parent:\n"
    "  - SW_001\n"
    '  - SYS_001[status=="approved"]\n'
    "  status: open\n"
    "  type: swreq\n"
    f"import_source: {BRAKE}\n"
)


def _with_team_answers(manifest: Path) -> None:
    """Store :data:`TEAM_ANSWERS` in the manifest, as the team's first import would."""
    store_answers(manifest, TEAM_ANSWERS)


class TestTheSphinxBuildAndTheBaseline:
    def test_the_sphinx_build_through_its_answers_as_a_dry_run(self, manifest: Path) -> None:
        _with_team_answers(manifest)
        before = project_files(manifest)

        completed = import_requirements(manifest, SPHINX_BUILD / "needs.json", "--dry-run", own_names=False)

        assert completed.returncode == 0, completed.stderr
        assert before_the_keys(without_the_plan(completed.stdout)) == SPHINX_REPORT.replace(
            "Summary:", "Dry run: nothing was written.\nSummary:", 1
        )
        assert completed.stderr == ""
        assert project_files(manifest) == before

    def test_the_sphinx_build_s_every_key_is_listed_once(self, manifest: Path) -> None:
        _with_team_answers(manifest)
        completed = import_requirements(manifest, SPHINX_BUILD / "needs.json", "--dry-run", own_names=False)
        document = json.loads((SPHINX_BUILD / "needs.json").read_text(encoding="utf-8"))
        version = document["versions"][document["current_version"]]
        read = [raw for raw in version["needs"].values() if raw["type"] != "test"]
        lines = [line.strip() for line in completed.stdout.partition(f"{KEYS_SECTION}:\n")[2].splitlines()]
        grouped = [line for line in lines if line.startswith((NOT_KEPT_LINE, NOT_NAMED_LINE, EMPTY_LINE))]
        assert len(grouped) == 3
        per_key = [line for line in lines if line not in grouped]
        assert all(line.endswith(f" of {len(read)} needs)") for line in per_key), per_key
        listed = [line.split(": ", 1)[0] for line in per_key]
        listed += [key for line in grouped for key in line.split("): ", 1)[1].split(", ")]
        assert sorted(listed) == sorted({key for raw in read for key in raw})

    def test_the_sphinx_build_through_its_answers_applied(self, manifest: Path) -> None:
        _with_team_answers(manifest)

        completed = import_requirements(manifest, SPHINX_BUILD / "needs.json", own_names=False)

        assert completed.returncode == 0, completed.stderr
        assert before_the_keys(completed.stdout) == SPHINX_REPORT
        files = requirement_files(manifest)
        assert set(files) == {"REQ_EXAMPLE_001.yaml", "SW_001.yaml", "SW_002.yaml", "SW_003.yaml", "SYS_001.yaml"}
        assert files["SW_002.yaml"] == SW_002
        assert all("baseline: SYS-2.1\n" in files[name] for name in set(files) - {"REQ_EXAMPLE_001.yaml"})

    def test_with_no_stored_answers_the_first_question_refuses_the_run(self, manifest: Path) -> None:
        before = project_files(manifest)

        completed = import_requirements(manifest, SPHINX_BUILD / "needs.json", "--dry-run", own_names=False)

        assert completed.returncode == QUESTIONS_OPEN_EXIT
        assert completed.stderr == (
            f"Error: {SPHINX_BUILD / 'needs.json'}: questions open, so nothing was imported: the types 'swreq' (3), "
            f"'sysreq' (2), 'test' (1) have no answer: answer each 'requirement' or 'not imported' under "
            f"requirements_import.sources.{BRAKE}.types\n"
        )
        assert project_files(manifest) == before

    def test_stored_answers_the_meaning_checks_refuse_are_named(self, manifest: Path) -> None:
        text = manifest.read_text(encoding="utf-8")
        manifest.write_text(
            text + "requirements_import:\n  sources:\n    brake:\n      types:\n        req: maybe\n",
            encoding="utf-8",
            newline="\n",
        )
        source = write_needs(manifest.parent.parent, need("SWR-1"))

        completed = import_requirements(manifest, source, "--dry-run", own_names=False)

        assert completed.returncode == 1
        assert completed.stderr.startswith("Error: swcraft.yaml: the stored answers cannot be used: "), completed.stderr
        assert "requirements_import.sources.brake.types.req" in completed.stderr

    def test_baseline_overrides_a_non_empty_current_version(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]))

        completed = import_requirements(manifest, source, "--baseline", "abc123")

        assert completed.returncode == 0, completed.stderr
        assert completed.stdout.splitlines()[0] == "Requirements import: baseline abc123"
        files = requirement_files(manifest)
        assert files["SWR-12.yaml"] == SWR_12.replace("baseline: SRS-1", "baseline: abc123")
        assert files["SG-1.yaml"] == SG_1_STUB

    def test_the_file_s_version_is_used_without_the_flag(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-12"), baseline="SRS-7")

        completed = import_requirements(manifest, source)

        assert completed.returncode == 0, completed.stderr
        assert completed.stdout.splitlines()[0] == "Requirements import: baseline SRS-7 (from the file)"
        assert "baseline: SRS-7\n" in requirement_files(manifest)["SWR-12.yaml"]

    def test_a_baseline_only_move_is_a_source_update_with_no_bump(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-12", derived_from=["SG-1"]))
        assert import_requirements(manifest, source).returncode == 0

        completed = import_requirements(manifest, source, "--baseline", "abc123")

        assert completed.returncode == 0, completed.stderr
        assert (
            completed.stdout
            == (
                "Requirements import: baseline abc123\n"
                f"{NO_REMOVAL_LINE}\n"
                "Summary: 0 added, 0 changed, 0 removed, 0 stubs created, 1 source updates\n"
                "\n"
                "Source information updated:\n"
                "  SWR-12 (baseline)\n"
            )
            + SWR_12_KEYS
        )
        assert requirement_files(manifest)["SWR-12.yaml"] == SWR_12.replace("baseline: SRS-1", "baseline: abc123")

    def test_an_empty_current_version_with_the_flag_imports(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-12"), baseline="")

        completed = import_requirements(manifest, source, "--baseline", "abc123")

        assert completed.returncode == 0, completed.stderr
        assert "baseline: abc123\n" in requirement_files(manifest)["SWR-12.yaml"]


class TestTheBaselineRefused:
    def _refused(self, manifest: Path, source: Path | str, *extra: str) -> str:
        answer(manifest, source)
        before = project_files(manifest)
        completed = import_requirements(manifest, source, *extra)
        assert completed.returncode == 1, completed.stdout
        assert completed.stdout == ""
        assert project_files(manifest) == before
        return completed.stderr

    def test_a_blank_baseline(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        assert self._refused(manifest, source, "--baseline", " ") == "Error: --baseline must not be blank.\n"

    def test_a_baseline_holding_a_lone_surrogate(
        self, manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # In process: the value POSIX argv decodes from an undecodable byte, on every platform.
        source = write_needs(tmp_path, need("SWR-1"))
        answer(manifest, source)
        before = project_files(manifest)
        argv = [
            *_IN_PROCESS,
            "--source",
            str(source),
            "--project",
            str(manifest),
        ]
        monkeypatch.setattr("sys.argv", [*argv, "--baseline", "abc\udcff"])
        with pytest.raises(SystemExit) as caught:
            cli.main()
        monkeypatch.undo()

        assert caught.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == ("Error: --baseline holds a lone surrogate (U+DCFF), which no UTF-8 text can carry.\n")
        assert project_files(manifest) == before

    @pytest.mark.parametrize("name", ["", "  "], ids=["empty", "blank"])
    def test_an_empty_current_version_without_the_flag(self, manifest: Path, tmp_path: Path, name: str) -> None:
        # A blank name records nothing, as a blank --baseline and the panel's box: the same refusal.
        source = write_needs(tmp_path, need("SWR-1"), baseline=name)
        assert self._refused(manifest, source) == (
            f"Error: {source}: the delivery records its version: pass --baseline (the requirements team's "
            "commit or baseline); the file's current_version is empty.\n"
        )

    @pytest.mark.parametrize("value", ["m.needs-mapping.yaml", ""])
    def test_the_retired_mapping_flag_is_refused_by_name(self, manifest: Path, tmp_path: Path, value: str) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        assert self._refused(manifest, source, "--mapping", value) == f"Error: {MAPPING_GONE}\n"

    def test_the_retired_mapping_flag_is_not_in_the_help(self, manifest: Path) -> None:
        completed = run("import", "requirements", "--help", cwd=manifest.parent)
        assert completed.returncode == 0
        assert "--mapping" not in completed.stdout


class TestTheRequirementsFlagsOnTheSiblings:
    @pytest.mark.parametrize("form", ["model", "component"])
    @pytest.mark.parametrize(
        ("flag", "value"),
        [("--mapping", "m.needs-mapping.yaml"), ("--baseline", "abc"), ("--mapping", ""), ("--baseline", "")],
    )
    def test_each_is_refused_by_name_above_the_pin(self, manifest: Path, form: str, flag: str, value: str) -> None:
        _pin(manifest, "9.9.9")
        before = project_files(manifest)

        completed = run(
            "import", form, "--source", "x.arxml", "--project", str(manifest), flag, value, cwd=manifest.parent
        )

        assert completed.returncode == 1
        expected = f"{MAPPING_GONE}" if flag == "--mapping" else f"{flag} applies only to 'import requirements'."
        assert completed.stderr == f"Error: {expected}\n"
        assert project_files(manifest) == before


class TestTheOrder:
    def test_a_blank_baseline_is_refused_before_the_pin(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        _pin(manifest, "9.9.9")
        completed = import_requirements(manifest, source, "--baseline", "")
        assert completed.returncode == 1
        assert completed.stderr == "Error: --baseline must not be blank.\n"

    def test_the_retired_mapping_flag_is_refused_before_the_pin_and_the_source(self, manifest: Path) -> None:
        _pin(manifest, "9.9.9")
        completed = import_requirements(manifest, "no-such-needs.json", "--mapping", "m.needs-mapping.yaml")
        assert completed.returncode == 1
        assert completed.stderr == f"Error: {MAPPING_GONE}\n"

    def test_the_pin_is_decided_before_the_stored_answers(self, manifest: Path, tmp_path: Path) -> None:
        text = manifest.read_text(encoding="utf-8")
        manifest.write_text(
            text + "requirements_import:\n  sources:\n    x:\n      types: {a: b}\n", encoding="utf-8", newline="\n"
        )
        _pin(manifest, "9.9.9")
        completed = import_requirements(manifest, write_needs(tmp_path, need("SWR-1")), own_names=False)
        assert completed.returncode == 1
        assert completed.stderr.startswith("Error: this project's swcraft.yaml pins toolchain_version 9.9.9")

    def test_the_source_is_read_before_the_baseline_is_decided(self, manifest: Path, tmp_path: Path) -> None:
        source = tmp_path / "broken.json"
        source.write_text('{"current_version": ""', encoding="utf-8", newline="\n")
        completed = import_requirements(manifest, source)
        assert completed.returncode == 1
        assert "not a JSON document" in completed.stderr


# The survey, the draft on stdin and the questions report


def run_with_stdin(
    manifest: Path, source: Path, *extra: str, stdin: bytes, console: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run ``import requirements`` with *stdin* as its standard input, as :func:`run` does otherwise."""
    if console is None:
        env = {**os.environ, "PYTHONUTF8": "1"}
    else:
        env = {key: value for key, value in os.environ.items() if key != "PYTHONUTF8"}
        env.update(PYTHONUTF8="0", PYTHONIOENCODING=console)
    argv = [sys.executable, "-m", "swcraft_tools.cli", *_IN_PROCESS[1:], "--source", str(source)]
    completed = subprocess.run(
        [*argv, "--project", str(manifest), *extra],
        cwd=str(manifest.parent),
        env=env,
        input=stdin,
        capture_output=True,
        check=False,
    )
    # What run's text mode does: UTF-8, and the CRLF a Windows child writes read as "\n".
    stdout, stderr = (stream.decode("utf-8").replace("\r\n", "\n") for stream in (completed.stdout, completed.stderr))
    return subprocess.CompletedProcess(completed.args, completed.returncode, stdout, stderr)


def _store(manifest: Path, **answers: Any) -> None:
    answered = RequirementsImportAnswers(sources={PROJECT: SourceAnswers(project=PROJECT, **answers)})
    store_answers(manifest, answered)


#: Every question of a one-type file answered, none of them with a field.
_NONE_ANSWERED: dict[str, Any] = {
    "types": {"req": "requirement"},
    "asil": {},
    "parent": [],
    "document": [],
    "status": {},
}


class TestTheQuestions:
    """``--questions`` prints the survey and writes nothing; an open question or a clash refuses with exit 3."""

    def test_the_survey_is_one_json_object_on_stdout_and_nothing_is_written(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1", state="approved"))
        before = project_files(manifest)
        completed = import_requirements(manifest, source, "--questions", own_names=False)
        assert completed.returncode == 0, completed.stderr
        assert completed.stderr == ""
        document = json.loads(completed.stdout)
        assert (document["kind"], document["source"]["key"], document["needCount"]) == (
            "requirements-questions",
            PROJECT,
            1,
        )
        assert [question["topic"] for question in document["openQuestions"]][0] == "types"
        assert project_files(manifest) == before

    def test_the_survey_counts_what_each_source_holds_in_the_model_and_places_the_file_by_it(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        first = write_needs(tmp_path, need("SWR-1"), need("SWR-2"))
        assert import_requirements(manifest, first).returncode == 0
        again = write_needs(tmp_path, need("SWR-2"), need("SWR-3"), name="again.json")
        recognised = json.loads(import_requirements(manifest, again, "--questions", own_names=False).stdout)["source"]
        assert (recognised["key"], recognised["recognisedBy"]) == (PROJECT, "shared ids")
        assert [(known["key"], known["heldRequirements"], known["sharedIds"]) for known in recognised["known"]] == [
            (PROJECT, 2, 1)
        ]
        other = write_needs(tmp_path, need("OTHER-1"), name="other.json")
        completed = import_requirements(manifest, other, "--questions", own_names=False)
        document = json.loads(completed.stdout)
        assert (document["source"]["key"], document["source"]["proposedName"]) == (None, "other")
        assert document["openQuestions"][0]["reason"] == "no shared id"

    @pytest.mark.parametrize(("flag", "value"), [("--dry-run", None), ("--report", "r.txt"), ("--baseline", "B-1")])
    def test_a_flag_the_survey_has_no_use_for_is_refused_by_name(
        self, manifest: Path, tmp_path: Path, flag: str, value: str | None
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        extra = (flag,) if value is None else (flag, value)
        completed = import_requirements(manifest, source, "--questions", *extra, own_names=False)
        assert completed.returncode == 1
        assert completed.stdout == ""
        assert completed.stderr == f"Error: {flag} cannot be combined with --questions, which writes nothing.\n"

    @pytest.mark.parametrize("form", ["model", "component"])
    @pytest.mark.parametrize("flag", ["--questions", "--answers-on-stdin"])
    def test_its_flags_are_refused_by_name_on_the_siblings(self, manifest: Path, form: str, flag: str) -> None:
        completed = run("import", form, "--source", "x.arxml", "--project", str(manifest), flag, cwd=manifest.parent)
        assert completed.returncode == 1
        assert completed.stderr == f"Error: {flag} applies only to 'import requirements'.\n"

    def test_an_unreadable_file_leaves_stdout_empty_and_exits_1(self, manifest: Path, tmp_path: Path) -> None:
        source = tmp_path / "broken.json"
        source.write_text('{"current_version": ""', encoding="utf-8", newline="\n")
        completed = import_requirements(manifest, source, "--questions", own_names=False)
        assert completed.returncode == 1
        assert completed.stdout == ""
        assert completed.stderr.startswith(f"Error: {source}: not a JSON document")

    def test_the_survey_answers_under_a_draft_and_exits_0(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        stdin = json.dumps(_NONE_ANSWERED).encode()
        completed = run_with_stdin(manifest, source, "--questions", "--answers-on-stdin", stdin=stdin)
        assert completed.returncode == 0, completed.stderr
        document = json.loads(completed.stdout)
        assert document["openQuestions"] == []
        assert {entry["origin"] for name, entry in document["answers"].items() if name != "context"} == {"draft"}

    @pytest.mark.parametrize(
        ("draft", "error"),
        [
            (b'{"types": {"req": 1}}', "types.req: Input should be a valid string"),
            (b'{"asil": {}, "asil": {}}', "not a JSON document (the key 'asil' appears twice in one object)"),
            (b'{"mapping": {}}', "mapping: is no answer; a draft holds only types, asil, parent, document, status"),
            (b'{"file": "x.json"}', "file: is written by the import alone; a draft holds only answers"),
            (b"[]", "must be a JSON object of one source's answers"),
        ],
    )
    def test_a_malformed_draft_is_refused_naming_its_key_path(
        self, manifest: Path, tmp_path: Path, draft: bytes, error: str
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        for extra in (("--questions",), ("--dry-run",)):
            completed = run_with_stdin(manifest, source, *extra, "--answers-on-stdin", stdin=draft)
            assert completed.returncode == 1
            assert completed.stdout == ""
            assert completed.stderr.startswith(f"Error: {import_commands.DRAFT_REFUSED}: {error}")

    def test_a_draft_word_the_answers_refuse_is_refused_alike_by_the_survey_and_the_dry_run(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        draft = json.dumps({**_NONE_ANSWERED, "types": {"req": "maybe"}}).encode()
        stderr: set[str] = set()
        for extra in (("--questions",), ("--dry-run",)):
            completed = run_with_stdin(manifest, source, *extra, "--answers-on-stdin", stdin=draft)
            assert completed.returncode == 1
            assert completed.stdout == ""
            stderr.add(completed.stderr)
        assert len(stderr) == 1
        line = stderr.pop()
        assert line.startswith(f"Error: {import_commands.DRAFT_REFUSED}: ")
        assert "maybe" in line

    def test_a_draft_in_utf8_is_read_as_utf8_on_a_console_that_is_not(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1", state="gepr\u00fcft"))
        draft = {**_NONE_ANSWERED, "status": {"state": {"gepr\u00fcft": "kept"}}}
        stdin = json.dumps(draft, ensure_ascii=False).encode("utf-8")
        completed = run_with_stdin(manifest, source, "--questions", "--answers-on-stdin", stdin=stdin, console="cp1252")
        assert completed.returncode == 0, completed.stderr
        document = json.loads(completed.stdout)
        assert document["answers"]["status"]["answer"] == {"state": {"gepr\u00fcft": "kept"}}
        assert document["openQuestions"] == []

    def test_a_dry_run_under_a_draft_reads_through_it_and_writes_nothing(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        before = project_files(manifest)
        stdin = json.dumps(_NONE_ANSWERED).encode()
        completed = run_with_stdin(manifest, source, "--dry-run", "--answers-on-stdin", stdin=stdin)
        assert completed.returncode == 0, completed.stderr
        assert "  SWR-1 (v1)\n" in completed.stdout
        assert project_files(manifest) == before

    def test_open_questions_exit_3_with_the_block_s_lines_as_comments(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1", type="sysreq", title="Brake on request", derived_from=["S-1"]))
        before = project_files(manifest)
        completed = import_requirements(manifest, source, "--dry-run", own_names=False)
        assert completed.returncode == QUESTIONS_OPEN_EXIT == cli.QUESTIONS_OPEN_EXIT
        assert project_files(manifest) == before
        lines = completed.stdout.splitlines()
        assert lines[0] == QUESTIONS_TITLE
        block = lines[lines.index("requirements_import:") :]
        assert block[:5] == [
            "requirements_import:",
            "  sources:",
            f"    {PROJECT}:",
            f"      project: {PROJECT}",
            "      # types:",
        ]
        assert '      #   sysreq: requirement | not imported   (1 need, for example "Brake on request")' in block
        assert "      parent: [derived_from]" in block
        asks = "the fields that hold the ASIL, each with what each of its values means; {} for none"
        assert f"      # asil: {asks}" in block
        assert block[-2:] == [
            "# The fields of the file (1), each with the needs that fill it and an example:",
            '#   derived_from: 1 need, for example ["S-1"]',
        ]

    def test_a_copied_refusal_block_decides_nothing(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1", type="sysreq", state="approved"), need("SWR-2", type="test"))
        _store(manifest, types={"sysreq": "requirement"}, asil={"level": {}}, status={"state": {}})
        asked = import_requirements(manifest, source, "--questions", own_names=False)
        refused = import_requirements(manifest, source, "--dry-run", own_names=False)
        assert refused.returncode == QUESTIONS_OPEN_EXIT
        lines = refused.stdout.splitlines()
        block = "".join(f"{line}\n" for line in lines[lines.index("requirements_import:") :])
        text = manifest.read_text(encoding="utf-8")
        start = text.index("requirements_import:")
        manifest.write_text(text[:start] + block, encoding="utf-8", newline="\n")

        again = import_requirements(manifest, source, "--questions", own_names=False)

        assert run("check-model", "--project", str(manifest), cwd=manifest.parent).returncode == 0
        assert json.loads(again.stdout)["answers"] == json.loads(asked.stdout)["answers"]
        assert json.loads(again.stdout)["openQuestions"] == json.loads(asked.stdout)["openQuestions"]

    def test_a_clash_exits_3_naming_the_requirement_both_fields_and_both_values(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1", docname="index", team_doc="Brake System"))
        _store(manifest, **{**_NONE_ANSWERED, "document": ["docname", "team_doc"]})
        completed = import_requirements(manifest, source, "--dry-run", own_names=False)
        assert completed.returncode == QUESTIONS_OPEN_EXIT
        assert completed.stderr.startswith(f"Error: {source}: /versions/SRS-1/needs/SWR-1/team_doc: 'docname' and")
        assert (
            "      # document: 'docname' and 'team_doc' disagree on 1 need, for example SWR-1: \"index\" and "
            '"Brake System"; keep one of the fields'
        ) in completed.stdout.splitlines()

    def test_the_markdown_report_fences_the_block(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        report = tmp_path / "report.md"
        completed = import_requirements(manifest, source, "--dry-run", "--report", str(report), own_names=False)
        assert completed.returncode == QUESTIONS_OPEN_EXIT
        markdown = report.read_text(encoding="utf-8")
        assert markdown.startswith("# Requirements import\\: questions open\n")
        assert "\n```yaml\nrequirements_import:\n" in markdown
        assert markdown.endswith("```\n")

    def test_a_file_of_another_project_prints_no_block(self, manifest: Path, tmp_path: Path) -> None:
        store_answers(manifest, RequirementsImportAnswers(sources={"other": SourceAnswers(project="Other")}))
        completed = import_requirements(manifest, write_needs(tmp_path, need("SWR-1")), "--dry-run", own_names=False)
        assert completed.returncode == QUESTIONS_OPEN_EXIT
        assert "requirements_import:" not in completed.stdout
        assert f"the file names the project '{PROJECT}', which no source under" in completed.stderr

    def test_the_two_exit_statuses_are_the_cli_s_constants(self) -> None:
        assert (cli.QUESTIONS_OPEN_EXIT, cli.PLAN_MOVED_EXIT) == (3, 4)


# The answers an applied run stores, the summary and --expect-plan


#: The manifest of ``examples/basic`` with the block a first import of :func:`write_needs`' ``SWR-1`` stores under
#: :data:`_NONE_ANSWERED` and *context*.
def _stored_manifest(original: str, context: str = "[]") -> str:
    return original + (
        "requirements_import:\n"
        "  # Written by `swcraft import requirements`. Edit it by hand if you like; a comment inside it is not kept.\n"
        "  sources:\n"
        "    brake:\n"
        "      project: brake\n"
        "      file: needs.json\n"
        "      types:\n"
        "        req: requirement\n"
        "      asil: {}\n"
        "      parent: []\n"
        "      document: []\n"
        "      status: {}\n"
        f"      context: {context}\n"
    )


def _drafted(manifest: Path, source: Path, draft: dict[str, Any], *extra: str) -> subprocess.CompletedProcess[str]:
    return run_with_stdin(manifest, source, *extra, "--answers-on-stdin", stdin=json.dumps(draft).encode())


def _plan_of(stdout: str) -> str:
    (line,) = [line for line in stdout.splitlines() if line.startswith(PLAN_LINE)]
    return line.removeprefix(PLAN_LINE)


class TestTheStoredAnswers:
    def test_an_applied_run_stores_its_answers_in_the_manifest(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        original = manifest.read_text(encoding="utf-8")

        completed = _drafted(manifest, source, _NONE_ANSWERED)

        assert completed.returncode == 0, completed.stderr
        assert manifest.read_bytes() == _stored_manifest(original).encode("utf-8")
        assert "Answers: stored in swcraft.yaml under requirements_import.\n" in completed.stdout
        assert str(manifest.parent) not in completed.stdout

    def test_a_dry_run_says_so_and_writes_nothing(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        before = project_files(manifest)
        completed = _drafted(manifest, source, _NONE_ANSWERED, "--dry-run")
        assert completed.returncode == 0, completed.stderr
        assert "Answers: the import, applied, stores them in swcraft.yaml under requirements_import.\n" in (
            completed.stdout
        )
        assert project_files(manifest) == before

    def test_answers_already_stored_leave_the_manifest_alone(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        assert _drafted(manifest, source, _NONE_ANSWERED).returncode == 0
        stored = manifest.read_bytes()
        completed = import_requirements(manifest, source, own_names=False)
        assert completed.returncode == 0, completed.stderr
        assert "Answers:" not in completed.stdout
        assert "No change.\n" in completed.stdout
        assert manifest.read_bytes() == stored

    def test_a_changed_context_alone_rewrites_the_manifest_and_the_requirements_without_a_bump(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1", priority="high"))
        original = manifest.read_text(encoding="utf-8")
        assert _drafted(manifest, source, _NONE_ANSWERED).returncode == 0
        requirement = manifest.parent / "model" / "requirements" / "SWR-1.yaml"

        added = _drafted(manifest, source, {"context": ["priority"]})

        assert added.returncode == 0, added.stderr
        assert "Source information updated:\n  SWR-1 (delivered.priority)\n" in added.stdout
        assert "Summary: 0 added, 0 changed, 0 removed, 0 stubs created, 1 source updates\n" in added.stdout
        assert manifest.read_text(encoding="utf-8") == _stored_manifest(original, "[priority]")
        assert "  priority: high\n" in requirement.read_text(encoding="utf-8")
        assert "version: 1\n" in requirement.read_text(encoding="utf-8")

        removed = _drafted(manifest, source, {"context": []})

        assert removed.returncode == 0, removed.stderr
        assert "Source information updated:\n  SWR-1 (delivered.priority)\n" in removed.stdout
        assert manifest.read_text(encoding="utf-8") == _stored_manifest(original)
        assert "priority" not in requirement.read_text(encoding="utf-8")

    def test_a_manifest_the_block_cannot_be_written_into_refuses_and_writes_nothing(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        manifest.write_text(manifest.read_text(encoding="utf-8") + "? odd\n: key\n", encoding="utf-8", newline="\n")
        before = project_files(manifest)
        completed = _drafted(manifest, source, _NONE_ANSWERED)
        assert completed.returncode == 1
        assert completed.stderr.startswith("Error: swcraft.yaml cannot take the answers, so nothing was written (")
        assert str(manifest.parent) not in completed.stderr
        assert project_files(manifest) == before


class TestTheSummaryAndThePlan:
    def test_the_summary_is_one_json_object_and_nothing_is_written(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        before = project_files(manifest)
        completed = _drafted(manifest, source, _NONE_ANSWERED, "--dry-run", "--summary")
        assert completed.returncode == 0, completed.stderr
        document = json.loads(completed.stdout)
        assert (document["kind"], document["answersChange"], document["plan"]["counts"]["added"]) == (
            "requirements-summary",
            True,
            1,
        )
        assert project_files(manifest) == before

    def test_the_summary_s_digest_is_the_dry_run_s_plan(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        summary = json.loads(_drafted(manifest, source, _NONE_ANSWERED, "--dry-run", "--summary").stdout)
        dry = _drafted(manifest, source, _NONE_ANSWERED, "--dry-run")
        assert summary["plan"]["digest"] == _plan_of(dry.stdout)

    @pytest.mark.parametrize(
        ("extra", "error"),
        [
            (("--summary",), "Error: --summary applies only with --dry-run.\n"),
            (("--dry-run", "--expect-plan", "sha256:0"), "Error: --expect-plan cannot be combined with --dry-run"),
            (("--dry-run", "--summary", "--report", "r.txt"), "Error: --report cannot be combined with --summary"),
            (("--questions", "--summary"), "Error: --summary cannot be combined with --questions"),
            (("--questions", "--expect-plan", "x"), "Error: --expect-plan cannot be combined with --questions"),
        ],
    )
    def test_the_usage_refusals_come_above_the_pin(
        self, manifest: Path, tmp_path: Path, extra: tuple[str, ...], error: str
    ) -> None:
        _pin(manifest, "9.9.9")
        completed = import_requirements(manifest, write_needs(tmp_path, need("SWR-1")), *extra, own_names=False)
        assert completed.returncode == 1
        assert completed.stderr.startswith(error)

    @pytest.mark.parametrize("flag", ["--summary", "--expect-plan"])
    @pytest.mark.parametrize("form", ["model", "component"])
    def test_its_flags_are_refused_by_name_on_the_siblings(self, manifest: Path, form: str, flag: str) -> None:
        argv = (flag,) if flag == "--summary" else (flag, "sha256:0")
        completed = run("import", form, "--source", "x.arxml", "--project", str(manifest), *argv, cwd=manifest.parent)
        assert completed.returncode == 1
        assert completed.stderr == f"Error: {flag} applies only to 'import requirements'.\n"

    def test_an_unchanged_plan_is_applied(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        digest = _plan_of(_drafted(manifest, source, _NONE_ANSWERED, "--dry-run").stdout)
        completed = _drafted(manifest, source, _NONE_ANSWERED, "--expect-plan", digest)
        assert completed.returncode == 0, completed.stderr
        assert "SWR-1.yaml" in requirement_files(manifest)

    @pytest.mark.parametrize("moved", ["file", "answers", "model"])
    def test_a_moved_plan_exits_4_and_writes_nothing(self, manifest: Path, tmp_path: Path, moved: str) -> None:
        source = write_needs(tmp_path, need("SWR-1"), need("SWR-2"))
        assert _drafted(manifest, source, _NONE_ANSWERED).returncode == 0
        digest = _plan_of(import_requirements(manifest, source, "--dry-run", own_names=False).stdout)
        draft: dict[str, Any] = {}
        if moved == "file":
            write_needs(tmp_path, need("SWR-1", title="Moved"), need("SWR-2"))
        elif moved == "answers":
            draft = {"types": {"req": "not imported"}}
        else:
            held = manifest.parent / "model" / "requirements" / "SWR-2.yaml"
            held.write_text(held.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8", newline="\n")
        before = project_files(manifest)

        completed = _drafted(manifest, source, draft, "--expect-plan", digest)

        assert completed.returncode == PLAN_MOVED_EXIT
        assert completed.stdout == ""
        assert completed.stderr == f"Error: {PLAN_MOVED}.\n"
        assert project_files(manifest) == before

    def test_a_file_with_no_version_has_a_summary_without_a_digest(self, manifest: Path, tmp_path: Path) -> None:
        source = write_needs(tmp_path, need("SWR-1"), baseline="")
        summary = json.loads(_drafted(manifest, source, _NONE_ANSWERED, "--dry-run", "--summary").stdout)
        assert summary["delivery"] == {"version": None, "origin": None}
        assert summary["plan"]["digest"] is None
        given = json.loads(
            _drafted(manifest, source, _NONE_ANSWERED, "--dry-run", "--summary", "--baseline", "B1").stdout
        )
        assert given["delivery"] == {"version": "B1", "origin": "baseline"}
        other = json.loads(
            _drafted(manifest, source, _NONE_ANSWERED, "--dry-run", "--summary", "--baseline", "B2").stdout
        )
        assert None is not given["plan"]["digest"] != other["plan"]["digest"]
        applied = _drafted(manifest, source, _NONE_ANSWERED)
        assert applied.returncode == 1
        assert NO_DELIVERY_VERSION in applied.stderr


# The source question and its two answers, --as-source and --new-source


def _file_of(directory: Path, project: str | None, *ids: str, name: str) -> Path:
    """A needs file of *project* (none when ``None``) holding a ``req`` need per id, written as *name*."""
    path = write_needs(directory, *(need(requirement_id) for requirement_id in ids), name=name)
    document = json.loads(path.read_text(encoding="utf-8"))
    if project is None:
        del document["project"]
    else:
        document["project"] = project
    path.write_text(json.dumps(document, indent=2), encoding="utf-8", newline="\n")
    return path


def _block_of(manifest: Path) -> RequirementsImportAnswers:
    loaded = load_yaml_document(manifest.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return RequirementsImportAnswers.model_validate(loaded["requirements_import"])


def _block_text(manifest: Path) -> str:
    text = manifest.read_text(encoding="utf-8")
    return text[text.index("requirements_import:") :]


def _first_import(manifest: Path, tmp_path: Path, *ids: str) -> Path:
    """Import a file of ``brake`` holding *ids* (the stored answers in SWCraft's own names); its path."""
    source = _file_of(tmp_path, PROJECT, *ids, name="brake.json")
    assert import_requirements(manifest, source).returncode == 0
    return source


def _with_an_empty_source(manifest: Path, key: str, project: str) -> None:
    """Add the source *key*, recording *project* and every question of a one-type file answered, to the block."""
    block = _block_of(manifest)
    block.sources[key] = SourceAnswers(project=project, **_NONE_ANSWERED)
    store_answers(manifest, block)


class TestTheSourceQuestion:
    """A file SWCraft cannot place in a known source is asked about once: a new version, or another source."""

    def test_its_refusal_prints_the_known_sources_and_both_answers_as_lines_to_copy_and_exits_3(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        _first_import(manifest, tmp_path, "SWR-1", "SWR-2")
        other = _file_of(tmp_path, "Steering requirements", "STR-1", name="steering.json")
        before = project_files(manifest)

        completed = import_requirements(manifest, other, "--dry-run", own_names=False)

        assert completed.returncode == QUESTIONS_OPEN_EXIT
        assert project_files(manifest) == before
        lines = completed.stdout.splitlines()
        assert lines[:3] == [QUESTIONS_TITLE, lines[1], "Nothing was written."]
        assert lines[1].startswith("Refused: questions open, so nothing was imported: the file names the project")
        assert lines[3].startswith("Answer on the command line: run the import again with one of the lines below.")
        assert lines[5:] == [
            "The known sources (1), each with its project, its last file and the requirements it holds:",
            f"  {PROJECT}: project '{PROJECT}', file brake.json, 2 requirements, 0 of them with an id of this file",
            "",
            f"--as-source {PROJECT}",
            "--new-source 'Steering requirements'",
        ]
        assert "requirements_import:" not in completed.stdout

    def test_its_markdown_report_lists_the_sources_and_fences_the_answers(self, manifest: Path, tmp_path: Path) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        report = tmp_path / "report.md"
        other = _file_of(tmp_path, "steering", "STR-1", name="steering.json")
        completed = import_requirements(manifest, other, "--dry-run", "--report", str(report), own_names=False)
        assert completed.returncode == QUESTIONS_OPEN_EXIT
        markdown = report.read_text(encoding="utf-8")
        assert f"\n- {PROJECT}\\: project '{PROJECT}', file brake\\.json, 1 requirement, 0 of them" in markdown
        assert markdown.endswith(f"\n```text\n--as-source {PROJECT}\n--new-source steering\n```\n")

    def test_a_copied_line_answers_it(self, manifest: Path, tmp_path: Path) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        other = _file_of(tmp_path, "steering", "STR-1", name="steering.json")
        refused = import_requirements(manifest, other, "--dry-run", own_names=False)
        flag, name = refused.stdout.splitlines()[-1].split(" ")

        completed = _drafted(manifest, other, _NONE_ANSWERED, "--dry-run", flag, name)

        assert completed.returncode == 0, completed.stderr
        assert "  STR-1 (v1)\n" in completed.stdout

    def test_a_new_source_is_asked_its_questions_as_for_a_first_import_and_stored_beside_the_other(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        other = _file_of(tmp_path, "steering", "STR-1", name="steering.json")

        asked = import_requirements(manifest, other, "--dry-run", "--new-source", "steering-sw", own_names=False)
        survey_document = json.loads(
            import_requirements(manifest, other, "--questions", "--new-source", "steering-sw", own_names=False).stdout
        )
        applied = _drafted(manifest, other, _NONE_ANSWERED, "--new-source", "steering-sw")

        assert asked.returncode == QUESTIONS_OPEN_EXIT
        assert "    steering-sw:\n      project: steering\n      # types:\n" in asked.stdout
        assert (survey_document["source"]["key"], survey_document["source"]["recognisedBy"]) == (
            "steering-sw",
            "new source",
        )
        assert survey_document["openQuestions"][0]["reason"] == "first import"
        assert applied.returncode == 0, applied.stderr
        block = _block_of(manifest)
        assert sorted(block.sources) == [PROJECT, "steering-sw"]
        added = block.sources["steering-sw"]
        assert (added.project, added.file) == ("steering", "steering.json")
        assert "import_source: steering-sw\n" in requirement_files(manifest)["STR-1.yaml"]

    def test_the_printed_source_added_beside_the_others_as_its_guide_says_keeps_every_other_source(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        _with_an_empty_source(manifest, "chassis", "chassis")
        before = _block_of(manifest)
        other = _file_of(tmp_path, "steering", "STR-1", name="steering.json")

        asked = import_requirements(manifest, other, "--dry-run", "--new-source", "steering-sw", own_names=False)

        assert asked.returncode == QUESTIONS_OPEN_EXIT
        assert QUESTIONS_GUIDE in asked.stdout.splitlines()
        printed = load_yaml_document(asked.stdout[asked.stdout.index("requirements_import:") :])
        assert isinstance(printed, dict)
        # The lines hold the new source alone: a block replaced by them would lose the two others.
        assert list(printed["requirements_import"]["sources"]) == ["steering-sw"]
        # As the guide says: the source they hold, answered, under the block's sources beside those already there.
        block = _block_of(manifest)
        printed_source = printed["requirements_import"]["sources"]["steering-sw"]
        block.sources["steering-sw"] = SourceAnswers.model_validate({**printed_source, **_NONE_ANSWERED})
        store_answers(manifest, block)

        completed = import_requirements(manifest, other, own_names=False)

        assert completed.returncode == 0, completed.stderr
        after = _block_of(manifest)
        assert sorted(after.sources) == sorted([*before.sources, "steering-sw"])
        assert {key: after.sources[key] for key in before.sources} == before.sources
        assert after.sources["steering-sw"].project == "steering"

    def test_a_second_source_s_applied_import_removes_nothing_of_the_first(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        _first_import(manifest, tmp_path, "SWR-1", "SWR-2")
        before = requirement_files(manifest)
        other = _file_of(tmp_path, "steering", "STR-1", name="steering.json")

        completed = _drafted(manifest, other, _NONE_ANSWERED, "--new-source", "steering")

        assert completed.returncode == 0, completed.stderr
        assert "Summary: 1 added, 0 changed, 0 removed, 0 stubs created, 0 source updates\n" in completed.stdout
        after = requirement_files(manifest)
        assert {name: after[name] for name in before} == before
        assert sorted(after) == sorted([*before, "STR-1.yaml"])

    def test_a_new_version_answer_takes_the_file_as_the_source_s_next_delivery(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        later = _file_of(tmp_path, PROJECT, "SWR-9", name="brake-2.json")
        assert import_requirements(manifest, later, "--dry-run", own_names=False).returncode == QUESTIONS_OPEN_EXIT

        completed = import_requirements(manifest, later, "--as-source", PROJECT, own_names=False)

        assert completed.returncode == 0, completed.stderr
        assert "  SWR-9 (v1)\n" in completed.stdout
        assert "  SWR-1 (was v1; absent from this delivery)\n" in completed.stdout
        assert _block_of(manifest).sources[PROJECT].file == "brake-2.json"

    def test_a_new_version_of_a_file_of_another_project_renames_what_the_source_is_recognised_by(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        before = requirement_files(manifest)
        renamed = _file_of(tmp_path, "Brake SW", "SWR-1", name="brake.json")

        dry = import_requirements(manifest, renamed, "--dry-run", "--as-source", PROJECT, own_names=False)
        applied = import_requirements(manifest, renamed, "--as-source", PROJECT, own_names=False)
        again = import_requirements(manifest, renamed, "--dry-run", own_names=False)

        assert f"Source: the import, applied, recognises {PROJECT} by project 'Brake SW'.\n" in dry.stdout
        assert applied.returncode == 0, applied.stderr
        assert f"Source: {PROJECT} is now recognised by project 'Brake SW'.\n" in applied.stdout
        assert "Summary: 0 added, 0 changed, 0 removed, 0 stubs created, 0 source updates\n" in applied.stdout
        assert requirement_files(manifest) == before
        assert list(_block_of(manifest).sources) == [PROJECT]
        assert _block_of(manifest).sources[PROJECT].project == "Brake SW"
        assert again.returncode == 0, again.stderr

    def test_a_file_without_a_project_leaves_the_project_the_source_records(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        bare = _file_of(tmp_path, None, "SWR-1", "SWR-2", name="brake.json")
        assert import_requirements(manifest, bare, "--dry-run", own_names=False).returncode == QUESTIONS_OPEN_EXIT

        completed = import_requirements(manifest, bare, "--as-source", PROJECT, own_names=False)

        assert completed.returncode == 0, completed.stderr
        assert "Source:" not in completed.stdout
        assert _block_of(manifest).sources[PROJECT].project == PROJECT

    def test_the_block_s_sources_are_in_key_order_whatever_the_order_of_the_imports(self, tmp_path: Path) -> None:
        texts = []
        for order in (("zeta", "alpha"), ("alpha", "zeta")):
            project = tmp_path / "-".join(order)
            shutil.copytree(REPO_ROOT / "examples" / "basic", project, ignore=shutil.ignore_patterns("dist", "views"))
            target = project / "swcraft.yaml"
            for index, key in enumerate(order):
                source = _file_of(tmp_path, key, f"{key.upper()}-1", name=f"{key}.json")
                extra = ("--new-source", key) if index else ()
                assert _drafted(target, source, _NONE_ANSWERED, *extra).returncode == 0
            texts.append(_block_text(target))
        assert texts[0] == texts[1]
        assert texts[0].index("    alpha:") < texts[0].index("    zeta:")


class TestTheSourceAnswerRefused:
    """An answer on the wrong side is refused naming why, exit 1, and nothing is written."""

    def _refused(self, manifest: Path, source: Path, *extra: str) -> str:
        before = project_files(manifest)
        completed = import_requirements(manifest, source, "--dry-run", *extra, own_names=False)
        assert completed.returncode == 1, completed.stdout
        assert completed.stdout == ""
        assert project_files(manifest) == before
        return completed.stderr

    def test_a_new_version_of_no_known_source_lists_the_known_ones(self, manifest: Path, tmp_path: Path) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        _with_an_empty_source(manifest, "steering", "steering")
        other = _file_of(tmp_path, "other", "X-1", name="other.json")
        assert self._refused(manifest, other, "--as-source", "brakes") == (
            "Error: --as-source 'brakes': no source of swcraft.yaml has that name; the known sources are "
            f"'{PROJECT}', 'steering'.\n"
        )

    def test_a_new_version_of_another_source_than_the_recognised_one_names_both(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = _first_import(manifest, tmp_path, "SWR-1")
        _with_an_empty_source(manifest, "steering", "steering")
        assert self._refused(manifest, source, "--as-source", "steering") == (
            f"Error: --as-source 'steering': the file shares 1 id with the source '{PROJECT}', so it is a new version "
            f"of '{PROJECT}', not of 'steering'.\n"
        )

    def test_a_new_source_under_a_taken_name(self, manifest: Path, tmp_path: Path) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        other = _file_of(tmp_path, "other", "X-1", name="other.json")
        assert self._refused(manifest, other, "--new-source", PROJECT).startswith(
            f"Error: --new-source '{PROJECT}': a source of that name is known already"
        )

    def test_a_new_source_beside_a_recognised_file(self, manifest: Path, tmp_path: Path) -> None:
        source = _first_import(manifest, tmp_path, "SWR-1")
        assert self._refused(manifest, source, "--new-source", "brake-2").startswith(
            f"Error: --new-source 'brake-2': the file shares 1 id with the source '{PROJECT}'"
        )

    def test_the_survey_is_refused_the_same_way(self, manifest: Path, tmp_path: Path) -> None:
        source = _first_import(manifest, tmp_path, "SWR-1")
        completed = import_requirements(manifest, source, "--questions", "--new-source", "brake-2", own_names=False)
        assert completed.returncode == 1
        assert completed.stdout == ""
        assert completed.stderr.startswith("Error: --new-source 'brake-2': the file shares 1 id")

    @pytest.mark.parametrize(
        ("extra", "error"),
        [
            (("--as-source", "a", "--new-source", "b"), "--as-source cannot be combined with --new-source"),
            (("--as-source", ""), "--as-source: the source key is empty."),
            (("--new-source", " b"), "--new-source: the source key starts or ends with white space."),
            (("--new-source", "b\x07"), "--new-source: the source key holds a control character or a lone surrogate."),
        ],
    )
    def test_the_usage_refusals_come_above_the_pin(
        self, manifest: Path, tmp_path: Path, extra: tuple[str, ...], error: str
    ) -> None:
        _pin(manifest, "9.9.9")
        completed = import_requirements(manifest, write_needs(tmp_path, need("SWR-1")), *extra, own_names=False)
        assert completed.returncode == 1
        assert completed.stderr.startswith(f"Error: {error}")

    @pytest.mark.parametrize("form", ["model", "component"])
    @pytest.mark.parametrize("flag", ["--as-source", "--new-source"])
    def test_its_flags_are_refused_by_name_on_the_siblings(self, manifest: Path, form: str, flag: str) -> None:
        argv = ("import", form, "--source", "x.arxml", "--project", str(manifest), flag, "brake")
        completed = run(*argv, cwd=manifest.parent)
        assert completed.returncode == 1
        assert completed.stderr == f"Error: {flag} applies only to 'import requirements'.\n"


class TestTheSourceAnswerAndTheDraft:
    """The draft on stdin goes to the source the run resolves to; the plan's digest covers the source answer."""

    def test_a_draft_beside_a_new_version_merges_over_that_source_s_stored_answers(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        later = _file_of(tmp_path, PROJECT, "SWR-9", name="brake-2.json")
        stored = json.loads(import_requirements(manifest, later, "--questions", own_names=False).stdout)

        completed = _drafted(manifest, later, {"context": []}, "--questions", "--as-source", PROJECT)

        document = json.loads(completed.stdout)
        assert document["source"]["key"] == PROJECT
        assert document["answers"]["types"] == {"answer": {"req": "requirement"}, "origin": "stored"}
        assert document["answers"]["context"]["origin"] == "draft"
        assert stored["source"]["key"] is None

    def test_a_draft_beside_a_new_source_is_that_source_s_first_answers(self, manifest: Path, tmp_path: Path) -> None:
        _first_import(manifest, tmp_path, "SWR-1")
        other = _file_of(tmp_path, "steering", "STR-1", name="steering.json")
        completed = _drafted(manifest, other, _NONE_ANSWERED, "--questions", "--new-source", "steering")
        document = json.loads(completed.stdout)
        assert (document["source"]["key"], document["openQuestions"]) == ("steering", [])
        assert {entry["origin"] for name, entry in document["answers"].items() if name != "context"} == {"draft"}

    def test_the_digest_moves_with_the_source_answer(self, manifest: Path, tmp_path: Path) -> None:
        _store(manifest, **_NONE_ANSWERED)
        source = write_needs(tmp_path, need("SWR-1"))
        digests = {
            answer: _plan_of(_drafted(manifest, source, _NONE_ANSWERED, "--dry-run", *answer).stdout)
            for answer in ((), ("--as-source", PROJECT), ("--new-source", "brake-2"))
        }
        assert len(set(digests.values())) == 3
        before = project_files(manifest)

        answered = ("--as-source", PROJECT)
        moved = import_requirements(manifest, source, *answered, "--expect-plan", digests[()], own_names=False)
        assert (moved.returncode, moved.stderr) == (PLAN_MOVED_EXIT, f"Error: {PLAN_MOVED}.\n")
        assert project_files(manifest) == before

        kept = import_requirements(manifest, source, *answered, "--expect-plan", digests[answered], own_names=False)
        assert kept.returncode == 0, kept.stderr


class TestOneReadOfTheRequirementsLayer:
    """One run reads each requirement file of the model once: the source's placing and the plan share one read.

    The block holds a source, so the run places the file by the ids each source holds
    (``requirements_sources.py::RequirementsLayer.by_source``) and plans from the same read. Counted at
    ``Path.read_text``, the read each element parse makes (``model_state.py::parse_element``); a count, never a time.
    **What this does not reach:** the plan digest's hash of every file's bytes (``requirements_import.py::_read_files``
    reads them with ``Path.read_bytes``), a read through any other construct, and a block with no source, whose run
    reads the requirements in the planner alone.
    """

    @pytest.mark.parametrize(
        "extra",
        [("--dry-run",), (), ("--questions",), ("--dry-run", "--summary")],
        ids=["dry", "applied", "survey", "summary"],
    )
    def test_each_requirement_file_is_read_once(
        self, manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: tuple[str, ...]
    ) -> None:
        source = _first_import(manifest, tmp_path, "SWR-1", "SWR-2")
        directory = (manifest.parent / "model" / "requirements").resolve()
        held = sorted(path.name for path in directory.glob("*.yaml"))
        reads: Counter[str] = Counter()
        read_text = Path.read_text

        def counted(path: Path, *args: Any, **kwargs: Any) -> str:
            if path.resolve().parent == directory:
                reads[path.name] += 1
            return read_text(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", counted)
        monkeypatch.chdir(manifest.parent)
        monkeypatch.setattr("sys.argv", [*_IN_PROCESS, "--source", str(source), "--project", str(manifest), *extra])
        try:
            cli.main()
        except SystemExit as exited:
            assert exited.code in (0, None)

        assert len(held) == 3
        assert reads == dict.fromkeys(held, 1)


class TestWhatTheFormsRunsRefuseOrCarry:
    """The refusals and the escapes the form's two quiet runs (``--questions``, ``--dry-run --summary``) meet."""

    def test_stored_answers_refused_name_the_manifest_by_its_own_file_name(self, manifest: Path) -> None:
        renamed = manifest.with_name("arch.yaml")
        manifest.rename(renamed)
        text = renamed.read_text(encoding="utf-8")
        renamed.write_text(
            text + "requirements_import:\n  sources:\n    brake:\n      types:\n        req: maybe\n",
            encoding="utf-8",
            newline="\n",
        )
        source = write_needs(renamed.parent.parent, need("SWR-1"))

        completed = import_requirements(renamed, source, "--dry-run", own_names=False)

        assert completed.returncode == 1
        assert completed.stderr.startswith("Error: arch.yaml: the stored answers cannot be used: "), completed.stderr

    @pytest.mark.parametrize("extra", [("--questions",), ("--dry-run",)], ids=["survey", "dry"])
    def test_a_requirement_file_that_does_not_parse_refuses_a_run_of_a_stored_source(
        self, manifest: Path, tmp_path: Path, extra: tuple[str, ...]
    ) -> None:
        source = _first_import(manifest, tmp_path, "SWR-1")
        (manifest.parent / "model" / "requirements" / "SWR-1.yaml").write_text(
            "id: [unclosed\n", encoding="utf-8", newline="\n"
        )

        completed = import_requirements(manifest, source, *extra, own_names=False)

        assert completed.returncode == 1
        assert completed.stdout == ""
        assert completed.stderr.startswith("Error: "), completed.stderr
        assert "SWR-1.yaml" in completed.stderr
        assert "Traceback" not in completed.stderr

    @pytest.mark.parametrize(
        "extra", [("--questions",), ("--dry-run", "--summary"), ()], ids=["survey", "summary", "applied"]
    )
    def test_a_number_no_float_holds_refuses_the_file(
        self, manifest: Path, tmp_path: Path, extra: tuple[str, ...]
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1"))
        source.write_text(
            source.read_text(encoding="utf-8").replace('"id": "SWR-1"', '"weight": 1e400, "id": "SWR-1"'),
            encoding="utf-8",
            newline="\n",
        )
        answer(manifest, source)
        before = project_files(manifest)

        completed = import_requirements(manifest, source, *extra, own_names=False)

        assert completed.returncode == 1
        assert completed.stdout == ""
        assert "not a JSON document (the number 1e400 is too large for a float)" in completed.stderr
        assert project_files(manifest) == before

    @pytest.mark.parametrize(
        ("extra", "names"),
        [
            (("--questions",), lambda document: [key["key"] for key in document["keys"]]),
            (("--dry-run", "--summary"), lambda document: document["notKept"]["names"]),
        ],
        ids=["survey", "summary"],
    )
    def test_a_key_with_a_lone_surrogate_comes_back_as_its_json_escape(
        self, manifest: Path, tmp_path: Path, extra: tuple[str, ...], names: Any
    ) -> None:
        source = write_needs(tmp_path, need("SWR-1", **{"\udcff": "team note"}))
        answer(manifest, source)

        completed = import_requirements(manifest, source, *extra, own_names=False)

        assert completed.returncode == 0, completed.stderr
        assert "\\udcff" in completed.stdout
        assert "\udcff" in names(json.loads(completed.stdout))

    def test_a_key_in_the_block_no_answer_declares_refuses_a_run_that_rewrites_it(
        self, manifest: Path, tmp_path: Path
    ) -> None:
        source = _first_import(manifest, tmp_path, "SWR-1")
        text = manifest.read_text(encoding="utf-8")
        manifest.write_text(
            text.replace("      context: []\n", "      context: []\n      contxt: [rationale]\n"),
            encoding="utf-8",
            newline="\n",
        )
        assert "contxt" in manifest.read_text(encoding="utf-8")
        before = project_files(manifest)

        renamed = source.with_name("brake-2.json")
        source.rename(renamed)

        completed = import_requirements(manifest, renamed, "--dry-run", "--summary", own_names=False)

        assert completed.returncode == 1
        assert completed.stdout == ""
        assert "holds the key 'contxt', which no answer declares" in completed.stderr
        assert project_files(manifest) == before
