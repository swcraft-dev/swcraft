"""The `swcraft metrics` command (`cli/read_commands.py`)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest
from cli_projects import write_application_swc, write_pinned_project
from repo_paths import REPO_ROOT
from scratch_git import git as _git
from swcraft_tools._version import __version__
from swcraft_tools.cli import main, project_args
from swcraft_tools.guide_reference import cli as guide_reference_cli
from symlink_support import symlink_or_skip


def _metrics_project(directory: Path) -> Path:
    """A copy of ``examples/basic`` (its ``dist`` and ``views`` left out), not a git repository; its manifest."""
    project = directory / "project"
    shutil.copytree(REPO_ROOT / "examples" / "basic", project, ignore=shutil.ignore_patterns("dist", "views"))
    return project / "swcraft.yaml"


def _tree_digest(root: Path) -> dict[str, str]:
    """Every file below *root* by its POSIX relative name, with its SHA-256: what a run must leave alone."""
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"), key=Path.as_posix)
        if path.is_file()
    }


class TestMetricsCommand:
    """``swcraft metrics``: an answer that always exits 0 on a project it could read, and a file on request."""

    @staticmethod
    def _report_path(project_dir: Path) -> Path:
        return project_dir / "dist" / "metrics" / "metrics.md"

    @staticmethod
    def _run(monkeypatch, capsys, manifest: Path, *flags: str) -> tuple[str, str]:
        monkeypatch.setattr("sys.argv", ["swcraft", "metrics", "--project", str(manifest), *flags])
        main()  # must not raise SystemExit: the command's exit 0 is the promise under test
        return capsys.readouterr()

    @staticmethod
    def _refused(monkeypatch, capsys, argv: list[str]) -> tuple[int | str | None, str, str]:
        monkeypatch.setattr("sys.argv", ["swcraft", *argv])
        with pytest.raises(SystemExit) as raised:
            main()
        out, err = capsys.readouterr()
        return raised.value.code, out, err

    def test_a_model_with_errors_is_answered_and_exits_0(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _metrics_project(tmp_path)
        write_application_swc(
            manifest.parent / "model",
            "BrokenSWC",
            ports=[{"name": "pIn", "direction": "require", "interface": "INoSuchInterface"}],
        )

        out, err = self._run(monkeypatch, capsys, manifest)

        assert out.startswith("Architecture metrics — swcraft-basic-example\n")
        assert "check-model reports no error" not in out
        assert re.search(r"check-model reports \d+ errors?", out), out
        assert err == ""

    def test_the_text_form_names_the_gate_and_no_location(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _metrics_project(tmp_path)

        out, _err = self._run(monkeypatch, capsys, manifest)

        assert "swcraft validate is the gate" in out
        assert str(tmp_path) not in out and str(tmp_path.resolve()) not in out

    def test_an_unreadable_project_exits_1_with_nothing_on_stdout(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _metrics_project(tmp_path)
        broken = manifest.parent / "model" / "swc" / "ExampleSWC.yaml"
        broken.write_text("name: [unclosed\n", encoding="utf-8", newline="\n")

        code, out, err = self._refused(monkeypatch, capsys, ["metrics", "--project", str(manifest), "--report"])

        assert code == 1
        assert out == ""
        assert err.startswith("Error: ") and "ExampleSWC.yaml" in err
        assert not (manifest.parent / "dist").exists()

    def test_a_missing_project_flag_exits_1(self, monkeypatch, capsys) -> None:
        code, out, err = self._refused(monkeypatch, capsys, ["metrics"])

        assert code == 1
        assert out == ""
        assert err == "Error: --project is required.  Run: swcraft metrics --project PATH\n"

    def test_a_since_revision_it_cannot_read_exits_1(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _metrics_project(tmp_path)
        _git("init", cwd=manifest.parent)
        _git("add", "-A", cwd=manifest.parent)
        _git("commit", "-m", "initial commit", cwd=manifest.parent)

        code, out, err = self._refused(
            monkeypatch, capsys, ["metrics", "--project", str(manifest), "--since", "no-such-revision", "--report"]
        )

        assert code == 1
        assert out == ""
        assert err.startswith("Error: ") and "no-such-revision" in err
        assert not (manifest.parent / "dist").exists()

    def test_since_head_outside_git_exits_0_and_says_why_in_stdout_and_the_file(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _metrics_project(tmp_path)

        out, err = self._run(monkeypatch, capsys, manifest, "--since-head", "--report")

        path = self._report_path(manifest.parent).resolve()
        assert out.splitlines()[-1] == f"Generated report: {path}"
        assert err == ""
        assert "Nothing to compare: the project is not in a git repository.\n" in out
        text = path.read_text(encoding="utf-8")
        assert "Nothing to compare: the project is not in a git repository.\n" in text
        answer = out.removesuffix(f"Generated report: {path}\n")
        for document in (answer, text):
            assert str(tmp_path) not in document and str(tmp_path.resolve()) not in document

    def test_since_head_with_a_head_that_does_not_parse_names_no_location_in_the_file(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        # HEAD's copy of a task does not parse: the cause is read from a temporary extraction, and the
        # report names the file by its storage name, never that directory or the project's.
        manifest = _metrics_project(tmp_path)
        task = manifest.parent / "model" / "tasks" / "Task_10ms.yaml"
        good = task.read_text(encoding="utf-8")
        task.write_text("name: [unclosed\n", encoding="utf-8", newline="\n")
        _git("init", cwd=manifest.parent)
        _git("add", "-A", cwd=manifest.parent)
        _git("commit", "-m", "initial commit", cwd=manifest.parent)
        task.write_text(good, encoding="utf-8", newline="\n")

        out, err = self._run(monkeypatch, capsys, manifest, "--since-head", "--report")

        path = self._report_path(manifest.parent).resolve()
        assert out.splitlines()[-1] == f"Generated report: {path}"
        assert err == ""
        opening = "Nothing to compare: a model file at HEAD does not parse: Invalid task YAML in tasks/Task_10ms.yaml: "
        text = path.read_text(encoding="utf-8")
        assert opening in out and opening in text
        places = {
            tempfile.gettempdir(),
            os.path.realpath(tempfile.gettempdir()),
            str(tmp_path),
            str(tmp_path.resolve()),
        }
        for document in (out.removesuffix(f"Generated report: {path}\n"), text):
            assert not any(place in document for place in places)

    def test_since_head_against_a_readable_head_compares(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _metrics_project(tmp_path)
        _git("init", cwd=manifest.parent)
        _git("add", "-A", cwd=manifest.parent)
        _git("commit", "-m", "initial commit", cwd=manifest.parent)

        out, _err = self._run(monkeypatch, capsys, manifest, "--since-head")

        assert "Working tree, compared with HEAD (" in out
        assert "No figure this report follows changed since HEAD (" in out

    @pytest.mark.parametrize(
        "flags",
        [["--since", "HEAD", "--since-head"], ["--since-head", "--since", "HEAD"], ["--sin", "HEAD"]],
        ids=["since-then-head", "head-then-since", "ambiguous-abbreviation"],
    )
    def test_since_head_with_since_and_an_ambiguous_abbreviation_are_usage_errors(
        self, tmp_path: Path, monkeypatch, capsys, flags: list[str]
    ) -> None:
        manifest = _metrics_project(tmp_path)

        code, out, err = self._refused(monkeypatch, capsys, ["metrics", "--project", str(manifest), *flags])

        assert code == 2
        assert out == ""
        assert "--since-head" in err and "--since" in err

    def test_without_report_the_project_is_unchanged(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _metrics_project(tmp_path)
        before = _tree_digest(manifest.parent)

        for flags in ((), ("--format", "json"), ("--since-head",)):
            self._run(monkeypatch, capsys, manifest, *flags)

        assert _tree_digest(manifest.parent) == before

    def test_report_writes_the_file_under_dist_root_and_nothing_into_the_model(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _metrics_project(tmp_path)
        model = manifest.parent / "model"
        before = _tree_digest(model)

        out, err = self._run(monkeypatch, capsys, manifest, "--report")

        path = self._report_path(manifest.parent).resolve()
        assert out.splitlines()[-1] == f"Generated report: {path}"
        assert err == ""
        assert _tree_digest(model) == before
        written = (manifest.parent / "dist").rglob("*")
        assert sorted(each.relative_to(manifest.parent).as_posix() for each in written) == [
            "dist/metrics",
            "dist/metrics/metrics.md",
        ]
        text = path.read_bytes().decode("utf-8")
        assert text.startswith("# Architecture metrics — swcraft-basic-example\n")
        assert "\r" not in text

    def test_the_json_form_keeps_stdout_one_document_and_the_line_goes_to_stderr(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _metrics_project(tmp_path)

        out, err = self._run(monkeypatch, capsys, manifest, "--format", "json", "--report")

        document = json.loads(out)
        assert document["document_version"] == 1
        assert err == f"Generated report: {self._report_path(manifest.parent).resolve()}\n"

    def test_a_metrics_directory_symlinked_out_of_dist_root_is_a_warning_and_no_file(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _metrics_project(tmp_path)
        outside = manifest.parent / "reports"
        outside.mkdir()
        (manifest.parent / "dist").mkdir()
        symlink_or_skip(manifest.parent / "dist" / "metrics", outside)

        out, err = self._run(monkeypatch, capsys, manifest, "--report")

        assert out.startswith("Architecture metrics — ")
        assert "Generated report" not in out + err
        assert err == (
            "Warning: the metrics report was not written: the report directory '<dist_root>/metrics' "
            "resolves outside 'dist_root'\n"
        )
        assert list(outside.iterdir()) == []

    def test_a_failed_write_is_one_warning_naming_no_path_and_exit_0(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _metrics_project(tmp_path)

        def refuse(*_args: object, **_kwargs: object) -> None:
            raise PermissionError(13, "Permission denied", str(tmp_path / "secret"))

        monkeypatch.setattr("swcraft_tools.experiment_frame.write_report_files", refuse)
        out, err = self._run(monkeypatch, capsys, manifest, "--report")

        assert out.startswith("Architecture metrics — ")
        assert "Generated report" not in out
        assert err == "Warning: the metrics report was not written: Permission denied\n"

    def test_a_pin_mismatch_answers_and_withholds_the_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_pinned_project(tmp_path, "9.9.9")

        out, err = self._run(monkeypatch, capsys, manifest, "--format", "json", "--report")

        assert json.loads(out)["document_version"] == 1
        assert "Generated report" not in out + err
        assert not self._report_path(tmp_path).exists()
        lines = err.splitlines()
        assert len(lines) == 2
        assert lines[0].startswith("Warning: ") and "9.9.9" in lines[0]
        assert lines[1] == (
            "Warning: the metrics report was not written: this project is pinned to another SWCraft release"
        )

    def test_a_matching_pin_writes_the_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_pinned_project(tmp_path, __version__)

        out, err = self._run(monkeypatch, capsys, manifest, "--report")

        assert "toolchain_version" not in err
        assert out.splitlines()[-1] == f"Generated report: {self._report_path(tmp_path).resolve()}"
        assert self._report_path(tmp_path).is_file()

    def test_the_command_is_read_only_in_every_list_that_enumerates_them(self) -> None:
        assert "metrics" in project_args._PIN_ADVISORY_COMMANDS
        assert "metrics" in guide_reference_cli.ALWAYS_EXITS_ZERO
        assert "metrics" in guide_reference_cli.WRITES_ONLY_WITH_REPORT
        assert "metrics" not in guide_reference_cli.WRITES_NOTHING
