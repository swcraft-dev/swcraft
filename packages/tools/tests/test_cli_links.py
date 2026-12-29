"""``swcraft links``: the view through the command line, its two forms, its refusals and their order."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml
from cli_projects import assert_the_pin_refusal
from cli_runner import run_swcraft
from link_store_support import (
    COLLIDING_DOCUMENTS,
    PLANT,
    PLATFORM,
    PUMP,
    approval,
    imported_project,
    store_model,
    write_store,
)
from swcraft_tools import requirement_links
from swcraft_tools.cli import links_command
from swcraft_tools.project import require_project
from swcraft_tools.requirement_links import StemCollisionError, document_stem, link_view, store_directory
from trace_models import cycle_need, port, tree


@pytest.fixture
def manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Path:
    project = imported_project(tmp_path / "project", monkeypatch, capsys)
    write_store(project, PLANT, [approval(project, "PL-1", PUMP)], [])
    return Path(project.resolved_project_root) / "swcraft.yaml"


def _pinned(manifest: Path, version: str) -> None:
    document = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    document["toolchain_version"] = version
    manifest.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def test_the_json_form_is_the_link_view(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = run_swcraft(["links", "view", "--format", "json", "--project", str(manifest)], monkeypatch, capsys)
    assert (code, err) == (0, "")
    assert json.loads(out) == link_view(require_project(str(manifest)))


def test_the_text_form_is_one_line_per_document_then_the_problems(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = run_swcraft(["links", "view", "--project", str(manifest)], monkeypatch, capsys)
    assert (code, err) == (0, "")
    assert out.splitlines() == [
        f"{PLANT} ({document_stem(PLANT)}): 5 requirements, 1 linked in the model; 1 approved, 0 proposed, 0 unclear",
        f"{PLATFORM} ({document_stem(PLATFORM)}): 5 requirements, 2 linked in the model; 0 approved, 0 proposed, "
        "0 unclear",
        "Problems: none",
    ]


def test_the_text_form_of_one_requirement_of_no_document_and_of_an_empty_model() -> None:
    counts = {"requirements": 1, "linked": 0, "approved": 0, "proposed": 1, "unclear": 0}
    view = {"documents": [{"stem": "no-document", "document": None, "counts": counts}], "problems": ["x: y"]}
    assert links_command.view_text(view).splitlines() == [
        "(no document) (no-document): 1 requirement, 0 linked in the model; 0 approved, 1 proposed, 0 unclear",
        "Problems: 1",
        "- x: y",
    ]
    assert links_command.view_text({"documents": [], "problems": []}).splitlines() == [
        "No requirements in the model.",
        "Problems: none",
    ]


def test_a_problem_is_a_line_of_the_text_form_and_exits_0(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (store_directory(require_project(str(manifest))) / f"{document_stem(PLANT)}.proposals.json").write_bytes(b"[]")
    code, out, _ = run_swcraft(["links", "view", "--project", str(manifest)], monkeypatch, capsys)
    assert code == 0
    assert out.splitlines()[-1].startswith(f"- requirement-links/{document_stem(PLANT)}.proposals.json: ")


@pytest.mark.parametrize(
    ("flag", "value"), [("--dry-run", None), ("--expect-plan", "sha256:" + "0" * 64), ("--report", "r.md")]
)
def test_an_apply_flag_is_refused_with_view_before_the_pin(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], flag: str, value: str | None
) -> None:
    _pinned(manifest, "9.9.9")
    argv = ["links", "view", flag, *([] if value is None else [value]), "--project", str(manifest)]
    code, out, err = run_swcraft(argv, monkeypatch, capsys)
    assert (code, out) == (1, "")
    assert err.startswith(f"Error: {flag} ") and "'links apply'" in err and "9.9.9" not in err


@pytest.mark.parametrize(
    "flags", [["--report", "r.md", "--dry-run"], ["--dry-run", "--report", "r.md"]], ids=["report first", "dry first"]
)
def test_two_apply_flags_are_refused_for_the_first_of_the_flag_order(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], flags: list[str]
) -> None:
    argv = ["links", "view", *flags, "--project", str(manifest)]
    assert run_swcraft(argv, monkeypatch, capsys)[2].startswith("Error: --dry-run ")


def test_an_apply_report_in_a_missing_directory_is_refused_before_anything_is_written(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before = tree(manifest.parent)
    report = manifest.parent / "missing" / "r.md"
    code, out, err = run_swcraft(
        ["links", "apply", "--report", str(report), "--project", str(manifest)], monkeypatch, capsys
    )
    assert (code, out) == (1, "")
    assert err.startswith("Error: ") and len(err.splitlines()) == 1
    assert tree(manifest.parent) == before


def _read_by_apply(manifest: Path, which: str) -> Path:
    """A path the run of ``links apply`` reads: the manifest, a model file, a new model file, an approvals file."""
    project = require_project(str(manifest))
    model_file = sorted(Path(project.resolved_model_root).rglob("*.yaml"), key=lambda path: path.as_posix())[0]
    return {
        "manifest": manifest,
        "model file": model_file,
        "new model file": model_file.with_name("report.md"),
        "approvals file": store_directory(project) / f"{document_stem(PLANT)}.approvals.json",
    }[which]


@pytest.mark.parametrize(
    ("which", "where"),
    [
        ("manifest", "is the manifest"),
        ("model file", "lies in the model root"),
        ("new model file", "lies in the model root"),
        ("approvals file", "lies in the links store (requirement-links/)"),
    ],
)
@pytest.mark.parametrize("dry_run", [True, False], ids=["dry run", "applied run"])
def test_an_apply_report_onto_a_file_the_run_reads_is_refused_before_anything_is_written(
    manifest: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    which: str,
    where: str,
    dry_run: bool,
) -> None:
    report = _read_by_apply(manifest, which)
    before = tree(manifest.parent)
    argv = ["links", "apply", *(["--dry-run"] if dry_run else []), "--report", str(report), "--project", str(manifest)]
    code, out, err = run_swcraft(argv, monkeypatch, capsys)
    assert (code, out) == (1, "")
    (line,) = err.splitlines()
    assert line.startswith(f"Error: --report {report} {where}, ")
    assert tree(manifest.parent) == before


def test_an_apply_report_beside_the_manifest_is_written(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = manifest.parent / "requirement-links-report.md"
    argv = ["links", "apply", "--dry-run", "--report", str(report), "--project", str(manifest)]
    code, _, err = run_swcraft(argv, monkeypatch, capsys)
    assert (code, err) == (0, "")
    assert report.is_file()


@pytest.mark.parametrize("which", ["manifest", "model file", "written model file", "approvals file"])
@pytest.mark.parametrize("dry_run", [True, False], ids=["dry run", "applied run"])
def test_an_apply_report_hard_linked_to_a_file_the_run_reads_replaces_the_link_and_leaves_the_file(
    manifest: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    which: str,
    dry_run: bool,
) -> None:
    """A second name of an input passes the path check; the report replaces the name, never writes through it.

    The linked file ends as it ends in the same run with the report elsewhere: unchanged on a dry run, and on an
    applied run what Apply itself wrote (it rewrites the approved component's file and the approvals file).
    """
    control = imported_project(tmp_path / "control", monkeypatch, capsys)
    write_store(control, PLANT, [approval(control, "PL-1", PUMP)], [])
    control_manifest = Path(control.resolved_project_root) / "swcraft.yaml"
    linked = _input_of_apply(manifest, which)
    report = manifest.parent / "report.md"
    try:
        os.link(linked, report)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - filesystem dependent
        pytest.skip(f"hard links are not available here: {exc}")
    before = linked.read_bytes()
    dry = ["--dry-run"] if dry_run else []
    control_report = tmp_path / "control-report.md"
    control_argv = ["links", "apply", *dry, "--report", str(control_report), "--project", str(control_manifest)]
    assert run_swcraft(control_argv, monkeypatch, capsys)[0] == 0

    argv = ["links", "apply", *dry, "--report", str(report), "--project", str(manifest)]
    code, _, err = run_swcraft(argv, monkeypatch, capsys)

    assert (code, err) == (0, "")
    assert not os.path.samefile(report, linked)
    assert report.read_bytes() == control_report.read_bytes()
    expected = _input_of_apply(control_manifest, which).read_bytes()
    assert linked.read_bytes() == expected
    assert (expected == before) is (dry_run or which in ("manifest", "model file"))
    assert [path.name for path in manifest.parent.iterdir() if path.name.endswith(".partial")] == []


def test_an_apply_report_that_cannot_replace_its_path_is_an_error_and_leaves_no_temporary_file(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = manifest.parent / "report.md"
    report.mkdir()
    argv = ["links", "apply", "--dry-run", "--report", str(report), "--project", str(manifest)]
    code, _, err = run_swcraft(argv, monkeypatch, capsys)
    assert code == 1
    assert err.startswith(f"Error: the dry run completed and its report printed, but --report {report} could not ")
    assert report.is_dir() and list(report.iterdir()) == []
    assert [path.name for path in manifest.parent.iterdir() if path.name.endswith(".partial")] == []


def test_an_apply_report_at_a_symlink_loop_is_written_over_the_loop_without_a_traceback(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = manifest.parent / "loop.md"
    try:
        os.symlink(report.name, report)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - platform dependent
        pytest.skip(f"symbolic links are not available here: {exc}")
    argv = ["links", "apply", "--dry-run", "--report", str(report), "--project", str(manifest)]
    code, _, err = run_swcraft(argv, monkeypatch, capsys)
    assert (code, err) == (0, "")
    assert report.is_file() and not report.is_symlink()


def _input_of_apply(manifest: Path, which: str) -> Path:
    """:func:`_read_by_apply`'s files, and the component file an applied run of the store's approval rewrites."""
    if which != "written model file":
        return _read_by_apply(manifest, which)
    project = require_project(str(manifest))
    (path,) = Path(project.resolved_model_root).rglob(f"{PUMP['name']}.yaml")
    return path


def test_the_text_form_escapes_a_control_character_of_a_document_and_a_problem() -> None:
    counts = {"requirements": 1, "linked": 0, "approved": 0, "proposed": 0, "unclear": 0}
    view = {
        "documents": [{"stem": "plant", "document": "Plant\nProblems: none\x1b[2J", "counts": counts}],
        "problems": ["requirement-links/plant.approvals.json: PL-1\r\nNo requirements in the model."],
    }
    assert links_command.view_text(view).splitlines() == [
        "Plant\\nProblems: none\\x1b[2J (plant): 1 requirement, 0 linked in the model; 0 approved, 0 proposed, "
        "0 unclear",
        "Problems: 1",
        "- requirement-links/plant.approvals.json: PL-1\\r\\nNo requirements in the model.",
    ]


def test_a_refusal_naming_a_document_is_one_escaped_error_line(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def colliding(_project: object) -> None:
        raise StemCollisionError("plant", "Plant\nError: forged", None)

    monkeypatch.setattr(requirement_links, "link_view", colliding)
    code, out, err = run_swcraft(["links", "view", "--project", str(manifest)], monkeypatch, capsys)
    assert (code, out) == (1, "")
    (line,) = err.splitlines()
    assert "'Plant\\nError: forged'" in line


def test_a_pin_mismatch_refuses_the_view(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _pinned(manifest, "9.9.9")
    code, out, err = run_swcraft(["links", "view", "--format", "json", "--project", str(manifest)], monkeypatch, capsys)
    assert (code, out) == (1, "")
    assert_the_pin_refusal(err, "links")


def test_no_project_is_refused(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run_swcraft(["links", "view"], monkeypatch, capsys)
    assert code == 1 and err.startswith("Error: --project is required.")


@pytest.mark.parametrize("argv", [["links"], ["links", "show"]])
def test_a_missing_or_unknown_action_is_a_usage_error(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = run_swcraft(argv, monkeypatch, capsys)
    assert (code, out) == (2, "")
    assert "usage:" in err


def test_an_unreadable_model_is_an_error_line(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = manifest.parent / "model" / "swc" / "app" / "Pump.yaml"
    broken.write_text("name: [unclosed\n", encoding="utf-8", newline="\n")
    code, out, err = run_swcraft(["links", "view", "--format", "json", "--project", str(manifest)], monkeypatch, capsys)
    assert (code, out) == (1, "")
    (line,) = err.splitlines()
    assert line.startswith("Error: ") and "Pump.yaml" in line


def test_an_ambiguous_identity_is_an_error_line_naming_the_link_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    model = store_model()
    model.component("Pump", group="other")
    project = imported_project(tmp_path / "project", monkeypatch, capsys, model=model)
    manifest = str(Path(project.resolved_project_root) / "swcraft.yaml")
    code, out, err = run_swcraft(["links", "view", "--project", manifest], monkeypatch, capsys)
    assert (code, out) == (1, "")
    assert err.startswith("Error: the link view is refused: ") and "name.duplicate-swc" in err


def test_two_documents_of_one_stem_are_an_error_line_naming_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = COLLIDING_DOCUMENTS
    needs = [cycle_need("PL-1", document=first), cycle_need("PL-2", document=second)]
    project = imported_project(tmp_path / "project", monkeypatch, capsys, needs)
    manifest = str(Path(project.resolved_project_root) / "swcraft.yaml")
    code, out, err = run_swcraft(["links", "view", "--project", manifest], monkeypatch, capsys)
    assert (code, out) == (1, "")
    assert err.startswith("Error: ") and first in err and second in err


def test_two_elements_of_one_label_are_an_error_line_naming_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    model = store_model()
    model.component("A.B", ports=[port("C", interface="IFlow")])
    model.component("A", ports=[port("B.C", interface="IFlow")])
    project = imported_project(tmp_path / "project", monkeypatch, capsys, model=model)
    manifest = str(Path(project.resolved_project_root) / "swcraft.yaml")
    code, out, err = run_swcraft(["links", "view", "--format", "json", "--project", manifest], monkeypatch, capsys)
    assert (code, out) == (1, "")
    (line,) = err.splitlines()
    assert line.startswith("Error: the link view is refused: ") and "'port:A.B.C'" in line
    assert "port 'C' of component 'A.B'" in line and "port 'B.C' of component 'A'" in line
