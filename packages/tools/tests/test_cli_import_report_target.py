"""``swcraft import model|component|requirements --report PATH``: where PATH may be, and how it is written.

A PATH that is the manifest, lies in the model root or is a file the run reads (``--source``) is refused,
``Error:`` and exit 1, before anything is written, a dry run too, as is one whose directory does not exist. A hard
link at PATH is replaced by the report, never written through; a symbolic link loop at PATH is replaced too, never a
traceback; an existing report keeps its permission bits. ``links apply``'s side of the shared check is
``test_cli_links.py``'s.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from cli_runner import run_swcraft
from model_builders import answer_own_names, need, needs_document
from model_import_support import COMPOSITION_NESTED, scaffold_import_project
from repo_paths import REPO_ROOT
from swcraft_tools.component_exchange import export_component
from trace_models import tree


@dataclass(frozen=True)
class Scene:
    """One import's project and command line, without ``--report``."""

    manifest: Path
    argv: list[str]
    inputs: dict[str, Path]
    """The files the run reads besides the manifest and the model, by flag."""

    @property
    def model_file(self) -> Path:
        """An element file of the model that exists before the run, POSIX-first by name."""
        return sorted((self.manifest.parent / "model").rglob("*.yaml"), key=lambda path: path.as_posix())[0]

    def files(self) -> dict[str, bytes]:
        """Every file of the scene's directory: what a refusal leaves alone."""
        return tree(self.manifest.parent.parent)


def _basic_copy(tmp_path: Path) -> Path:
    """A copy of ``examples/basic`` without build outputs under *tmp_path*; its manifest path."""
    project = tmp_path / "project"
    shutil.copytree(REPO_ROOT / "examples" / "basic", project, ignore=shutil.ignore_patterns("dist", "views"))
    return project / "swcraft.yaml"


def _requirements_scene(tmp_path: Path) -> Scene:
    manifest = _basic_copy(tmp_path)
    source = tmp_path / "needs.json"
    source.write_text(json.dumps(needs_document(need("SWR-1"))), encoding="utf-8", newline="\n")
    answer_own_names(manifest, source)
    # The source is spelled relative to the working directory, the report absolute: compared resolved.
    argv = ["import", "requirements", "--source", source.name, "--project", str(manifest)]
    return Scene(manifest, argv, {"--source": source})


def _component_scene(tmp_path: Path) -> Scene:
    manifest = _basic_copy(tmp_path)
    source = tmp_path / "ExampleSWC.arxml"
    export_component(str(manifest.parent / "model"), "ExampleSWC", str(source))
    argv = ["import", "component", "--source", source.name, "--project", str(manifest)]
    return Scene(manifest, argv, {"--source": source})


def _model_scene(tmp_path: Path) -> Scene:
    manifest = scaffold_import_project(tmp_path) / "swcraft.yaml"
    source = tmp_path / COMPOSITION_NESTED.name
    shutil.copyfile(COMPOSITION_NESTED, source)
    argv = ["import", "model", "--source", source.name, "--project", str(manifest)]
    return Scene(manifest, argv, {"--source": source})


SCENES: dict[str, Callable[[Path], Scene]] = {
    "import requirements": _requirements_scene,
    "import component": _component_scene,
    "import model": _model_scene,
}


@pytest.fixture(params=list(SCENES))
def scene(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Scene:
    monkeypatch.chdir(tmp_path)
    return SCENES[request.param](tmp_path)


def _command(scene: Scene) -> str:
    return " ".join(scene.argv[:2])


def _refused_targets(scene: Scene) -> list[tuple[Path, str]]:
    """Each PATH the scene's run refuses, with the clause naming why."""
    targets = [
        (scene.manifest, "is the manifest"),
        (scene.model_file, "lies in the model root"),
        (scene.model_file.with_name("report.md"), "lies in the model root"),
    ]
    targets += [(path, f"is the {flag} file") for flag, path in scene.inputs.items()]
    return targets


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry run", "applied run"])
def test_a_report_onto_a_file_the_import_reads_is_refused_before_anything_is_written(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], dry_run: bool
) -> None:
    before = scene.files()
    dry = ["--dry-run"] if dry_run else []
    for report, where in _refused_targets(scene):
        code, out, err = run_swcraft([*scene.argv, *dry, "--report", str(report)], monkeypatch, capsys)
        assert (code, out) == (1, ""), (report, err)
        (line,) = err.splitlines()
        assert line.startswith(f"Error: --report {report} {where}, which '{_command(scene)}' reads: "), line
        assert scene.files() == before


def test_a_report_onto_a_second_name_of_the_source_is_refused(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = scene.manifest.parent.parent / "source-link"
    try:
        os.link(scene.inputs["--source"], report)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - filesystem dependent
        pytest.skip(f"hard links are not available here: {exc}")
    before = scene.files()
    code, _, err = run_swcraft([*scene.argv, "--report", str(report)], monkeypatch, capsys)
    assert code == 1
    assert err.startswith(f"Error: --report {report} is the --source file, ")
    assert scene.files() == before


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry run", "applied run"])
def test_a_report_hard_linked_to_a_model_file_replaces_the_link_and_leaves_the_file(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], dry_run: bool
) -> None:
    linked = scene.model_file
    report = scene.manifest.parent.parent / "report.txt"
    try:
        os.link(linked, report)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - filesystem dependent
        pytest.skip(f"hard links are not available here: {exc}")
    before = linked.read_bytes()
    linked_inode = os.stat(linked).st_ino
    dry = ["--dry-run"] if dry_run else []
    code, out, err = run_swcraft([*scene.argv, *dry, "--report", str(report)], monkeypatch, capsys)
    assert (code, err) == (0, "")
    assert os.stat(report).st_ino != linked_inode
    assert report.read_text(encoding="utf-8").rstrip("\n") == out.rstrip("\n")
    # An applied `import model` may rewrite or remove the scaffold's files; never with the report.
    if dry_run or _command(scene) != "import model":
        assert linked.read_bytes() == before
    elif linked.exists():
        assert linked.read_bytes() != report.read_bytes()
    assert [path.name for path in report.parent.iterdir() if path.name.endswith(".partial")] == []


def test_a_report_beside_the_project_is_written(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = scene.manifest.parent / "import-report.txt"
    code, out, err = run_swcraft([*scene.argv, "--dry-run", "--report", str(report)], monkeypatch, capsys)
    assert (code, err) == (0, "")
    assert report.read_text(encoding="utf-8").rstrip("\n") == out.rstrip("\n")


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry run", "applied run"])
def test_a_report_directory_that_does_not_exist_is_refused_before_anything_is_written(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], dry_run: bool
) -> None:
    before = scene.files()
    report = scene.manifest.parent / "missing" / "report.txt"
    dry = ["--dry-run"] if dry_run else []
    code, out, err = run_swcraft([*scene.argv, *dry, "--report", str(report)], monkeypatch, capsys)
    assert (code, out) == (1, "")
    assert err == f"Error: --report {report}: the directory {report.parent} does not exist.\n"
    assert scene.files() == before


def test_a_report_at_a_symlink_loop_is_written_over_the_loop_without_a_traceback(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = scene.manifest.parent / "loop.txt"
    try:
        os.symlink(report.name, report)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - platform dependent
        pytest.skip(f"symbolic links are not available here: {exc}")
    code, out, err = run_swcraft([*scene.argv, "--dry-run", "--report", str(report)], monkeypatch, capsys)
    assert (code, err) == (0, "")
    assert not report.is_symlink()
    assert report.read_text(encoding="utf-8").rstrip("\n") == out.rstrip("\n")


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no POSIX permission bits")
def test_a_report_written_again_keeps_its_permission_bits(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = scene.manifest.parent / "import-report.txt"
    report.write_text("an earlier report\n", encoding="utf-8", newline="\n")
    report.chmod(0o600)
    code, out, err = run_swcraft([*scene.argv, "--dry-run", "--report", str(report)], monkeypatch, capsys)
    assert (code, err) == (0, "")
    assert stat.S_IMODE(report.stat().st_mode) == 0o600
    assert report.read_text(encoding="utf-8").rstrip("\n") == out.rstrip("\n")
