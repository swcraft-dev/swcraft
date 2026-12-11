"""The `swcraft validate` and `check-model` gates: exit codes, warnings, the build report, the previous ARXML.

Both commands are `cli/build_commands.py`'s.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any
from unittest.mock import patch

import editing_vector_fixtures
import pytest
import yaml
from build_report_support import PASSED, SCHEMA_PATH, report_section
from cli_projects import (
    GATE_SUCCESS_LINES,
    arxml_file_schema_location,
    assert_the_pin_refusal,
    project_with_outputs,
    run_clean_outputs,
    stub_generated_arxml,
    write_application_swc,
    write_version_project,
)
from model_files import write_project_manifest
from repo_paths import REPO_ROOT
from swcraft_tools import arxml_validation, build_report, cli, markdown_cells
from swcraft_tools._version import __version__
from swcraft_tools.arxml_validation import MODE_XSD, ValidationOutcome
from swcraft_tools.arxml_version import ArxmlVersion
from swcraft_tools.cli import build_commands, main, report_files
from swcraft_tools.cli.dispatch import build_parser
from swcraft_tools.diagnostics import Subject, field_step, member_step
from swcraft_tools.editing.diagnosis import subject_address
from swcraft_tools.guide_reference import cli as guide_reference_cli
from swcraft_tools.validator import (
    CONSISTENCY_RULES,
    ConsistencyIssue,
    ConsistencyResult,
    check_cross_layer_consistency,
)
from swcraft_tools.writer import generate_arxml
from xsd_support import run_without_a_checkout


@pytest.fixture
def _no_local_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin structural mode, so "the note says skipped" is not a statement about the developer's machine.

    On a machine holding the licensed XSDs ``cmd_validate`` would take the XSD branch and never
    print the note, or keep the file, these tests are about.
    """
    import swcraft_tools.arxml_validation as _validation

    monkeypatch.delenv("SWCRAFT_AUTOSAR_XSD_PATH", raising=False)
    monkeypatch.setattr(
        _validation,
        "DEFAULT_SCHEMA_PATHS",
        {version: f"/nonexistent/{version.schema_filename}" for version in ArxmlVersion},
    )


# swcraft validate


class TestCliValidate:
    """The validate gate: its exit codes with ``check_cross_layer_consistency`` patched, and its skip note.

    ``validate`` calls only ``check_cross_layer_consistency``: it already runs the connector,
    data-type reference and data-type cycle checks, so calling all four would duplicate output.
    """

    def test_cli_validate_requires_project(self, monkeypatch) -> None:
        """swcraft validate with no --project → SystemExit(1)."""
        monkeypatch.setattr("sys.argv", ["swcraft", "validate"])

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    def test_cli_validate_all_checks_pass(self, tmp_path: Path, monkeypatch) -> None:
        """Mock cross_layer consistency returning success → exits 0, generate_arxml called."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])

        success = ConsistencyResult(consistent=True, issues=[])

        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success),
            patch(
                "swcraft_tools.cli.build_commands.generate_arxml", return_value=stub_generated_arxml(tmp_path)
            ) as mock_gen,
        ):
            main()  # must not raise SystemExit

        mock_gen.assert_called_once()

    def test_cli_validate_exits_1_on_failure(self, tmp_path: Path, monkeypatch) -> None:
        """Mock validator returning failure → SystemExit(1), error printed."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])

        failure = ConsistencyResult(consistent=False, issues=["Task 'T' references unknown SWC 'Foo'."])

        with patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=failure):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 1

    def test_an_installed_layout_without_a_schema_prints_the_skip_note(self, tmp_path: Path) -> None:
        """An installed package has no default schema: with none configured, ``validate`` says XSD is skipped."""
        project_dir = tmp_path / "project"
        shutil.copytree(REPO_ROOT / "examples" / "basic", project_dir, ignore=shutil.ignore_patterns("dist", "views"))
        manifest = project_dir / "swcraft.yaml"

        result = run_without_a_checkout(
            "import sys\nfrom swcraft_tools.cli import main\n"
            f"sys.argv = ['swcraft', 'validate', '--project', {str(manifest)!r}]\nmain()\n",
            project_dir,
        )

        assert result.returncode == 0, result.stdout + result.stderr
        assert "XSD validation is skipped" in result.stdout
        assert "AUTOSAR_4-2-2.xsd" in result.stdout


@pytest.mark.usefixtures("_no_local_schema")
class TestCliValidateArxmlVersion:
    """``swcraft validate`` generates at the project's declared version.

    Its XSD-skip note names *that* version's schema file.
    """

    def test_validate_generates_at_the_manifest_version(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, "4.3.0")
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])

        with patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success):
            main()

        assert arxml_file_schema_location(tmp_path / "dist" / "model.arxml").endswith("AUTOSAR_4-3-0.xsd")

    def test_the_xsd_skip_note_names_the_project_s_schema_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_version_project(tmp_path, "4.3.0")
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])

        with patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success):
            main()

        out = capsys.readouterr().out
        # Never AUTOSAR_4-2-2.xsd here: naming the wrong schema is worse than naming none,
        # since the reader is told which licensed file to obtain.
        assert "AUTOSAR_4-3-0.xsd" in out
        assert "AUTOSAR_4-2-2.xsd" not in out
        assert "skipped" in out

    def test_the_note_still_names_4_2_2_for_a_default_project(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])

        with patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success):
            main()

        assert "AUTOSAR_4-2-2.xsd" in capsys.readouterr().out

    def test_validate_really_validates_the_arxml_it_generated(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """``validate`` checks the file it generated, rather than only announcing such a check."""
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])

        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success),
            patch("swcraft_tools.cli.build_commands.check_arxml", wraps=arxml_validation.check_arxml) as mock_check,
        ):
            main()

        mock_check.assert_called_once_with(str(tmp_path / "dist" / "model.arxml"))
        assert "Validation passed." in capsys.readouterr().out

    def test_the_note_is_replaced_by_the_schema_name_when_xsd_validation_really_ran(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])
        xsd_outcome = ValidationOutcome(
            valid=True,
            mode=MODE_XSD,
            version=ArxmlVersion.V4_2_2,
            schema_path="/schemas/AUTOSAR_4-2-2.xsd",
        )

        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success),
            patch("swcraft_tools.cli.build_commands.check_arxml", return_value=xsd_outcome),
        ):
            main()

        out = capsys.readouterr().out
        assert "/schemas/AUTOSAR_4-2-2.xsd" in out
        assert "skipped" not in out
        assert "Validation passed." in out

    def test_an_invalid_generated_arxml_fails_the_gate(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])
        failed = ValidationOutcome(valid=False, mode=MODE_XSD, schema_path="/schemas/AUTOSAR_4-2-2.xsd")

        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success),
            patch("swcraft_tools.cli.build_commands.check_arxml", return_value=failed),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "failed XSD validation" in captured.err
        assert "Validation passed." not in captured.out

    def test_a_failed_schema_check_leaves_the_generated_arxml_on_disk(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A failed schema check exits 1 with the refused ARXML still on disk.

        "A failed build leaves no outputs" is a rule about the writer, not a promise that
        ``validate`` cleans up: it generates, announces the file, and only then checks it. The
        guide and the generated checks page describe this; if the command starts removing the
        file, this fails and those sentences are rewritten deliberately.
        """
        manifest = write_version_project(tmp_path, None)
        arxml = tmp_path / "dist" / "model.arxml"
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])
        failed = ValidationOutcome(valid=False, mode=MODE_XSD, schema_path="/schemas/AUTOSAR_4-2-2.xsd")

        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success),
            patch("swcraft_tools.cli.build_commands.check_arxml", return_value=failed),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()

        assert exc_info.value.code == 1
        assert arxml.is_file(), "the refused ARXML is expected to survive the failure, and did not"
        assert str(arxml) in capsys.readouterr().out, "the run must name the file it left behind"

    def test_a_failing_model_check_generates_nothing(self, tmp_path: Path, monkeypatch) -> None:
        """A model finding stops ``validate`` before ``generate_arxml``, so nothing new is on disk."""
        manifest = write_version_project(tmp_path, None)
        arxml = tmp_path / "dist" / "model.arxml"
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        failure = ConsistencyResult(consistent=False, issues=["Task 'T' references unknown SWC 'X'."])

        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=failure),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()

        assert exc_info.value.code == 1
        assert not arxml.exists(), "a model finding must stop the run before anything is generated"

    def test_an_unusable_schema_is_reported_as_a_toolchain_problem(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A schema that will not compile is reported as a toolchain problem, not a broken model.

        The realistic cause is ``schemas/AUTOSAR_4-2-2.xsd`` holding an SSO login page that a
        download saved.
        """
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])
        unusable = ValidationOutcome(
            valid=False,
            mode=MODE_XSD,
            schema_path="/schemas/AUTOSAR_4-2-2.xsd",
            messages=("Error: the XML schema /schemas/AUTOSAR_4-2-2.xsd could not be compiled",),
            schema_error=True,
        )

        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success),
            patch("swcraft_tools.cli.build_commands.check_arxml", return_value=unusable),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "/schemas/AUTOSAR_4-2-2.xsd is unusable" in err
        assert "not a problem with the model" in err
        assert "failed XSD validation" not in err

    def test_validate_names_the_file_and_version_it_produced(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """``validate`` names the file and version it produced.

        It can overwrite an ARXML an earlier ``--arxml-version`` run wrote at another version,
        so a log must say which file at which version.
        """
        manifest = write_version_project(tmp_path, "4.3.0")
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])

        with patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success):
            main()

        out = capsys.readouterr().out
        assert f"ARXML generated: {tmp_path / 'dist' / 'model.arxml'} (AUTOSAR 4.3.0)" in out

    def test_the_generated_line_precedes_the_validation_verdict(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """It is printed before the check, so a failing gate still names the artifact."""
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])
        failed = ValidationOutcome(valid=False, mode=MODE_XSD, schema_path="/schemas/AUTOSAR_4-2-2.xsd")

        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success),
            patch("swcraft_tools.cli.build_commands.check_arxml", return_value=failed),
            pytest.raises(SystemExit),
        ):
            main()

        out = capsys.readouterr().out
        assert "ARXML generated:" in out
        assert out.index("ARXML generated:") < out.index("/schemas/AUTOSAR_4-2-2.xsd")


@pytest.mark.usefixtures("_no_local_schema")
class TestCliKeepsOnePreviousArxml:
    """``generate arxml`` and ``validate`` keep **one** previous ARXML.

    A refused model touches nothing, a successful run over a *different* file leaves it as
    ``model_old.arxml``, and a run that would write the same bytes moves nothing -- which keeps
    the ``_old`` file the previous **build's** when ``validate`` regenerates what ``generate
    arxml`` just wrote, the last step of both build graphs.
    """

    @staticmethod
    def _run(monkeypatch, manifest: Path, *command: str) -> None:
        monkeypatch.setattr("sys.argv", ["swcraft", *command, "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])
        with patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success):
            main()

    @staticmethod
    def _fresh_build(tmp_path: Path) -> bytes:
        """The bytes a build of the model as it stands writes, made outside ``dist/``."""
        from swcraft_tools.writer import generate_arxml

        expected = tmp_path / "expected" / "model.arxml"
        generate_arxml(str(tmp_path / "model"), str(expected))
        return expected.read_bytes()

    def test_a_successful_generate_over_a_different_arxml_keeps_it_as_old(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        arxml = tmp_path / "dist" / "model.arxml"
        arxml.parent.mkdir(parents=True)
        arxml.write_bytes(b"<previous build/>\n")

        self._run(monkeypatch, manifest, "generate", "arxml")

        old = tmp_path / "dist" / "model_old.arxml"
        assert old.read_bytes() == b"<previous build/>\n"
        assert arxml.read_bytes() == self._fresh_build(tmp_path)
        out = capsys.readouterr().out
        assert out.count("Previous ARXML kept:") == 1
        assert f"Previous ARXML kept: {old}" in out

    def test_a_second_run_with_the_same_model_moves_nothing_and_says_nothing(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        self._run(monkeypatch, manifest, "generate", "arxml")
        first = (tmp_path / "dist" / "model.arxml").read_bytes()
        capsys.readouterr()

        self._run(monkeypatch, manifest, "generate", "arxml")

        assert (tmp_path / "dist" / "model.arxml").read_bytes() == first
        assert not (tmp_path / "dist" / "model_old.arxml").exists()
        assert "Previous ARXML kept" not in capsys.readouterr().out

    def test_validate_after_generate_leaves_the_old_file_the_previous_build(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """``generate arxml`` then ``validate``: byte-identical output moves nothing aside."""
        manifest = write_version_project(tmp_path, None)
        self._run(monkeypatch, manifest, "generate", "arxml")
        first_build = (tmp_path / "dist" / "model.arxml").read_bytes()
        write_application_swc(tmp_path / "model", "BrakeSWC")
        self._run(monkeypatch, manifest, "generate", "arxml")
        old = tmp_path / "dist" / "model_old.arxml"
        assert old.read_bytes() == first_build
        capsys.readouterr()

        self._run(monkeypatch, manifest, "validate")

        assert old.read_bytes() == first_build
        assert (tmp_path / "dist" / "model.arxml").read_bytes() == self._fresh_build(tmp_path)
        assert "Previous ARXML kept" not in capsys.readouterr().out

    def test_validate_over_a_different_arxml_announces_the_move_once(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_version_project(tmp_path, None)
        arxml = tmp_path / "dist" / "model.arxml"
        arxml.parent.mkdir(parents=True)
        arxml.write_bytes(b"<previous build/>\n")

        self._run(monkeypatch, manifest, "validate")

        assert (tmp_path / "dist" / "model_old.arxml").read_bytes() == b"<previous build/>\n"
        assert capsys.readouterr().out.count("Previous ARXML kept:") == 1

    def test_a_third_run_after_a_model_change_replaces_the_old_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """An existing ``_old`` file is replaced and announced once.

        The state compared carries the inode, so a replaced file is a changed one whatever its mtime.
        """
        manifest = write_version_project(tmp_path, None)
        self._run(monkeypatch, manifest, "generate", "arxml")
        write_application_swc(tmp_path / "model", "BrakeSWC")
        self._run(monkeypatch, manifest, "generate", "arxml")
        second_build = (tmp_path / "dist" / "model.arxml").read_bytes()
        write_application_swc(tmp_path / "model", "SteeringSWC")
        capsys.readouterr()

        self._run(monkeypatch, manifest, "generate", "arxml")

        assert (tmp_path / "dist" / "model_old.arxml").read_bytes() == second_build
        assert sorted(entry.name for entry in (tmp_path / "dist").iterdir()) == ["model.arxml", "model_old.arxml"]
        assert capsys.readouterr().out.count("Previous ARXML kept:") == 1

    def test_a_refused_model_touches_nothing_in_dist(self, tmp_path: Path, monkeypatch) -> None:
        """A refused model with an earlier ARXML: the refusal comes before the move, nothing changes."""
        manifest = write_version_project(tmp_path, None)
        write_application_swc(tmp_path / "model", "SilentSWC", handle_termination_and_restart=None)
        arxml = tmp_path / "dist" / "model.arxml"
        arxml.parent.mkdir(parents=True)
        arxml.write_bytes(b"<previous build/>\n")

        for command in (("generate", "arxml"), ("validate",)):
            monkeypatch.setattr("sys.argv", ["swcraft", *command, "--project", str(manifest)])
            with pytest.raises(SystemExit) as exc_info:
                main()
            assert exc_info.value.code == 1

        assert arxml.read_bytes() == b"<previous build/>\n"
        assert sorted(entry.name for entry in (tmp_path / "dist").iterdir()) == ["model.arxml"]

    def test_an_unusual_arxml_name_derives_its_old_name(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_project_manifest(
            tmp_path,
            {
                "name": "unusual",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": "dist",
                "views_root": "views",
                "outputs": {"arxml": "dist/Vehicle.System.arxml", "needs": "dist/needs.json"},
            },
        )
        write_application_swc(tmp_path / "model", "SpeedSensorSWC")
        arxml = tmp_path / "dist" / "Vehicle.System.arxml"
        arxml.parent.mkdir(parents=True)
        arxml.write_bytes(b"<previous build/>\n")

        self._run(monkeypatch, manifest, "generate", "arxml")

        old = tmp_path / "dist" / "Vehicle.System_old.arxml"
        assert old.read_bytes() == b"<previous build/>\n"
        assert f"Previous ARXML kept: {old}" in capsys.readouterr().out

    def test_a_component_export_written_twice_keeps_no_old_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Only the whole-model ARXML is moved aside; a per-component export never is."""
        manifest = write_version_project(tmp_path, None)
        exported = tmp_path / "dist" / "components" / "SpeedSensorSWC.arxml"
        exported.parent.mkdir(parents=True)
        exported.write_bytes(b"<previous export/>\n")

        for _ in range(2):
            self._run(monkeypatch, manifest, "generate", "arxml", "--component", "SpeedSensorSWC")

        assert sorted(entry.name for entry in exported.parent.iterdir()) == ["SpeedSensorSWC.arxml"]
        assert "Previous ARXML kept" not in capsys.readouterr().out

    def test_a_failing_move_leaves_the_old_file_and_writes_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A move the filesystem refuses raises before the write: the old file keeps its name and bytes."""
        manifest = write_version_project(tmp_path, None)
        arxml = tmp_path / "dist" / "model.arxml"
        arxml.parent.mkdir(parents=True)
        arxml.write_bytes(b"<previous build/>\n")

        def refuse(self: Path, target: Any) -> Path:
            raise PermissionError(13, "Permission denied", str(self))

        monkeypatch.setattr(Path, "replace", refuse)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "arxml", "--project", str(manifest)])
        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert arxml.read_bytes() == b"<previous build/>\n"
        assert sorted(entry.name for entry in (tmp_path / "dist").iterdir()) == ["model.arxml"]
        captured = capsys.readouterr()
        assert "Permission denied" in captured.err
        assert "Previous ARXML kept" not in captured.out


# swcraft check-model


class TestCliCheckModel:
    """swcraft check-model — Python-level checks only, no artifact generation.

    ``validate`` cannot serve the moon build graph: it generates ``dist/model.arxml``, which
    would race with ``tools:generate-arxml`` writing it in parallel.
    """

    def test_cli_check_model_requires_project(self, monkeypatch) -> None:
        """swcraft check-model with no --project → SystemExit(1)."""
        monkeypatch.setattr("sys.argv", ["swcraft", "check-model"])

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    def test_cli_check_model_exits_0_on_success_and_writes_nothing(self, tmp_path: Path, monkeypatch) -> None:
        """Consistent model → exit 0; no dist/ or views/ artifacts are created."""
        manifest = write_project_manifest(tmp_path)
        (tmp_path / "model").mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest)])

        success = ConsistencyResult(consistent=True, issues=[])
        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success) as mock_check,
            patch("swcraft_tools.cli.build_commands.generate_arxml") as mock_gen,
        ):
            main()  # must not raise SystemExit

        mock_check.assert_called_once()
        mock_gen.assert_not_called()
        assert not (tmp_path / "dist").exists()
        assert not (tmp_path / "views").exists()

    def test_cli_check_model_exits_1_on_failure(self, tmp_path: Path, monkeypatch) -> None:
        """Inconsistent model → SystemExit(1), issues printed, nothing written."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest)])

        failure = ConsistencyResult(
            consistent=False,
            issues=["Task 'Task_10ms' references unknown SWC 'Missing'."],
        )
        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=failure),
            patch("swcraft_tools.cli.build_commands.generate_arxml") as mock_gen,
        ):
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        mock_gen.assert_not_called()
        assert not (tmp_path / "dist").exists()

    def test_cli_check_model_real_broken_task_exits_1_end_to_end(self, tmp_path: Path, monkeypatch) -> None:
        """Unmocked: a real project with a task naming an unknown SWC fails the real check."""
        manifest = write_project_manifest(tmp_path)
        tasks_dir = tmp_path / "model" / "tasks"
        tasks_dir.mkdir(parents=True, exist_ok=True)
        (tasks_dir / "Broken_Task.yaml").write_text(
            yaml.safe_dump(
                {
                    "name": "Broken_Task",
                    "period": 0.01,
                    "priority": 5,
                    "runnables": [{"swc": "MissingSWC", "runnable": "SomeRun"}],
                },
                default_flow_style=False,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert not (tmp_path / "dist").exists()

    def test_cli_check_model_healthy_example_model_exits_0(self, monkeypatch) -> None:
        """The real examples/basic model passes check-model with no artifact writes."""
        repo_root = Path(__file__).resolve().parents[3]
        manifest = repo_root / "examples" / "basic" / "swcraft.yaml"
        if not manifest.exists():
            pytest.skip("examples/basic/swcraft.yaml not present")
        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest)])

        try:
            main()  # must not raise SystemExit
        except SystemExit as exc:
            pytest.fail(f"check-model exited with code {exc.code} on healthy example model")


# The warning class on the two gates


#: The two messages a warnings-only result carries below. The result is built by hand and the composer
#: patched to return it, so these cases hold whatever the shipped `WARNING_RULES` names (gated by
#: `test_contract_rule_conformance.py`); the CLI reads `issues` and `warnings`, never `severity`.
_WARNING_RULE = "trace.requirement-unallocated"


_WARNING_MESSAGES = (
    "Requirement 'REQ_FIRST' is satisfied by no element: add `satisfies: [REQ_FIRST@1]` on the component, "
    "port, runnable, composition, interface, task or hardware element that realizes it.",
    "Requirement 'REQ_SECOND' is satisfied by no element: add `satisfies: [REQ_SECOND@1]` on the component, "
    "port, runnable, composition, interface, task or hardware element that realizes it.",
)


_ERROR_MESSAGE = "Task 'Task_10ms' references unknown SWC 'Missing'."


def _warning_findings() -> tuple[ConsistencyIssue, ...]:
    return tuple(ConsistencyIssue(rule=_WARNING_RULE, message=message) for message in _WARNING_MESSAGES)


def _warnings_only_result() -> ConsistencyResult:
    """A consistent result (no error finding) that carries two warnings."""
    return ConsistencyResult(consistent=True, issues=[], records=(), warnings=_warning_findings())


def _errors_and_warnings_result() -> ConsistencyResult:
    """One error beside the two warnings: `consistent`/`issues`/`records` are the error half."""
    error = ConsistencyIssue(rule="task.unknown-swc", message=_ERROR_MESSAGE)
    return ConsistencyResult(consistent=False, issues=[error.message], records=(error,), warnings=_warning_findings())


_WARNING_LINES = "".join(f"  WARNING: {message}\n" for message in _WARNING_MESSAGES)


#: The total line after the findings: both classes counted, for the two-warning result
#: and for the one-error-two-warning result.
_WARNINGS_TOTAL = "0 error(s), 2 warning(s).\n"


_ERRORS_AND_WARNINGS_TOTAL = "1 error(s), 2 warning(s).\n"


class TestTheWarningClassOnTheTwoGates:
    """`check-model` and `validate` list warnings and refuse on errors alone.

    Both classes go to stderr, every `ERROR:` line before every `WARNING:` line; a
    warnings-only run prints the command's success line and exits 0, and `validate` then
    generates; one total line counts both classes after the findings, only when there is
    one; `--warnings-as-errors` keeps the `WARNING:` prefix, adds one `Error:` summary line
    and exits 1 before `validate` generates anything, and is declared on these two commands
    only. Every result comes from a patched composer.
    """

    def test_check_model_lists_warnings_on_stderr_and_exits_0_with_the_success_line(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest)])

        with patch(
            "swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=_warnings_only_result()
        ):
            main()  # must not raise SystemExit

        captured = capsys.readouterr()
        assert captured.err == _WARNING_LINES + _WARNINGS_TOTAL
        assert captured.out == GATE_SUCCESS_LINES["check-model"] + "\n"
        assert not (tmp_path / "dist").exists()

    def test_validate_generates_and_checks_the_arxml_on_a_warnings_only_result(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        arxml = tmp_path / "dist" / "model.arxml"

        with (
            patch(
                "swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=_warnings_only_result()
            ),
            patch("swcraft_tools.cli.build_commands.check_arxml", wraps=arxml_validation.check_arxml) as mock_check,
        ):
            main()  # must not raise SystemExit

        mock_check.assert_called_once_with(str(arxml))
        assert arxml.exists()
        captured = capsys.readouterr()
        assert captured.err == _WARNING_LINES + _WARNINGS_TOTAL
        lines = captured.out.splitlines()
        assert lines[0].startswith(f"ARXML generated: {arxml} ")
        assert lines[-1] == GATE_SUCCESS_LINES["validate"]
        assert "Error" not in captured.out

    @pytest.mark.parametrize("command", ["check-model", "validate"])
    def test_errors_and_warnings_are_refused_for_the_errors_with_both_lists_errors_first(
        self, command: str, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", command, "--project", str(manifest)])

        with patch(
            "swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=_errors_and_warnings_result()
        ):
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert captured.err == f"  ERROR: {_ERROR_MESSAGE}\n" + _WARNING_LINES + _ERRORS_AND_WARNINGS_TOTAL
        assert captured.out == ""
        assert not (tmp_path / "dist").exists()

    def test_check_model_with_the_flag_refuses_a_warnings_only_result_with_the_summary_line(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest), "--warnings-as-errors"])

        with patch(
            "swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=_warnings_only_result()
        ):
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        # The prefix states the rule's class, the summary line the verdict.
        assert captured.err == (
            _WARNING_LINES + _WARNINGS_TOTAL + "Error: 2 warning(s) treated as errors (--warnings-as-errors).\n"
        )
        assert captured.out == ""
        assert not (tmp_path / "dist").exists()

    def test_validate_with_the_flag_generates_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest), "--warnings-as-errors"])

        with (
            patch(
                "swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=_warnings_only_result()
            ),
            patch("swcraft_tools.cli.build_commands.generate_arxml", wraps=generate_arxml) as mock_gen,
        ):
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        mock_gen.assert_not_called()
        assert not (tmp_path / "dist").exists()
        captured = capsys.readouterr()
        assert captured.err == (
            _WARNING_LINES + _WARNINGS_TOTAL + "Error: 2 warning(s) treated as errors (--warnings-as-errors).\n"
        )
        assert captured.out == ""

    def test_validate_with_the_flag_moves_no_previous_arxml_aside(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The refusal is before generation, so the move aside never starts."""
        manifest = write_version_project(tmp_path, None)
        arxml = tmp_path / "dist" / "model.arxml"
        arxml.parent.mkdir(parents=True)
        arxml.write_bytes(b"<previous build/>\n")
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest), "--warnings-as-errors"])

        with patch(
            "swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=_warnings_only_result()
        ):
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        assert sorted(path.name for path in (tmp_path / "dist").iterdir()) == ["model.arxml"]
        assert arxml.read_bytes() == b"<previous build/>\n"
        assert "Previous ARXML kept" not in capsys.readouterr().out

    @pytest.mark.parametrize("command", ["check-model", "validate"])
    def test_the_flag_changes_nothing_without_a_warning(
        self, command: str, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """No finding, no total line and no summary line: the flag is inert on a clean result."""
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", command, "--project", str(manifest), "--warnings-as-errors"])

        with patch(
            "swcraft_tools.cli.build_commands.check_cross_layer_consistency",
            return_value=ConsistencyResult(consistent=True, issues=[]),
        ):
            main()  # must not raise SystemExit

        captured = capsys.readouterr()
        assert captured.err == ""
        assert captured.out.splitlines()[-1] == GATE_SUCCESS_LINES[command]

    @pytest.mark.parametrize("command", ["check-model", "validate"])
    def test_errors_beside_warnings_under_the_flag_carry_no_summary_line(
        self, command: str, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The errors already refuse; the summary line names a verdict the flag made, and here it made none."""
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", command, "--project", str(manifest), "--warnings-as-errors"])

        with (
            patch(
                "swcraft_tools.cli.build_commands.check_cross_layer_consistency",
                return_value=_errors_and_warnings_result(),
            ),
            patch("swcraft_tools.cli.build_commands.generate_arxml", wraps=generate_arxml) as mock_gen,
        ):
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        mock_gen.assert_not_called()
        assert not (tmp_path / "dist").exists()
        captured = capsys.readouterr()
        assert captured.err == f"  ERROR: {_ERROR_MESSAGE}\n" + _WARNING_LINES + _ERRORS_AND_WARNINGS_TOTAL
        assert captured.out == ""

    def test_the_flag_on_generate_is_argparse_s_usage_error(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr(
            "sys.argv", ["swcraft", "generate", "arxml", "--project", str(manifest), "--warnings-as-errors"]
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 2
        assert "unrecognized arguments: --warnings-as-errors" in capsys.readouterr().err
        assert not (tmp_path / "dist").exists()

    def test_the_flag_is_declared_on_the_two_gates_and_no_other_command(self) -> None:
        """The flag is declared on `validate` and `check-model` only, with one help sentence.

        Read off each subcommand's rendered help (whitespace-normalised) through the same
        `commands()` the reference page is built from, so no argparse private decides the list.
        """
        parser = build_parser()
        sentence = " ".join(build_commands._WARNINGS_AS_ERRORS_HELP.split())
        declaring: list[str] = []
        for name, subparser, _summary in guide_reference_cli.commands(parser):
            rendered = " ".join(subparser.format_help().split())
            if "--warnings-as-errors" in rendered:
                declaring.append(name)
                assert sentence in rendered, f"{name} renders another sentence for the flag"
        assert declaring == ["validate", "check-model"]
        for name in declaring:
            assert parser.parse_args([name, "--project", "x", "--warnings-as-errors"]).warnings_as_errors is True
            assert parser.parse_args([name, "--project", "x"]).warnings_as_errors is False
        # One sentence, true read from either command's help: the run that refuses
        # generates nothing whichever gate it is (`check-model` never generates).
        assert build_commands._WARNINGS_AS_ERRORS_HELP == (
            "treat every warning as an error: the warnings are still listed as warnings, the run then exits 1 "
            "and generates nothing — for a release gate"
        )


# swcraft validate --report -- the build report beside the ARXML


_GENERATED_REPORT = "Generated report: "


_CONTROL_CHARACTER_WARNING = (
    "Warning: the report was written, but its path holds a control character, so it is not printed"
)


def _run_validate(
    manifest: Path,
    monkeypatch,
    capsys,
    *extra: str,
    findings: ConsistencyResult | None = None,
    outcome: ValidationOutcome | None = None,
) -> tuple[int, str, str]:
    """``swcraft validate`` over *manifest* with *extra*; the exit code, stdout and stderr.

    The model check is patched to *findings* (no finding by default), as the other ``validate``
    classes patch it; the ARXML check is the real one unless *outcome* stands in for it.
    """
    monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest), *extra])
    result = findings if findings is not None else ConsistencyResult(consistent=True, issues=[])
    check = {"return_value": outcome} if outcome is not None else {"wraps": arxml_validation.check_arxml}
    code = 0
    with (
        patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=result),
        patch("swcraft_tools.cli.build_commands.check_arxml", **check),
    ):
        try:
            main()
        except SystemExit as exc:
            code = exc.code or 0
    captured = capsys.readouterr()
    return code, captured.out, captured.err


#: The failing outcomes a run can be given (the passing one is ``build_report_support.PASSED``).
_INVALID = ValidationOutcome(valid=False, mode=MODE_XSD, schema_path=SCHEMA_PATH)


_UNUSABLE = ValidationOutcome(
    valid=False, mode=MODE_XSD, schema_path=SCHEMA_PATH, messages=("broken",), schema_error=True
)


@pytest.mark.usefixtures("_no_local_schema")
class TestValidateWritesTheBuildReport:
    """``validate --report`` writes ``<dist_root>/build-report.md`` exactly when the run generated the ARXML.

    The report is written after the ARXML check returns, in every outcome, and named by one
    ``Generated report:`` line before the run's final line; a run refused before generation
    writes none and leaves an earlier report as it is; the report never moves the exit code --
    a report that cannot be computed or written is one ``Warning:`` line naming no path.
    Without the flag the run is unchanged.
    """

    def test_a_passing_run_writes_the_report_and_still_ends_in_the_success_line(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)

        code, out, _ = _run_validate(manifest, monkeypatch, capsys, "--report")

        report = tmp_path / "dist" / build_report.BUILD_REPORT_FILE
        assert code == 0
        assert report.is_file()
        lines = out.splitlines()
        assert lines[-1] == GATE_SUCCESS_LINES["validate"]
        assert [line for line in lines if line.startswith(_GENERATED_REPORT)] == [f"{_GENERATED_REPORT}{report}"]
        # Written once the check has returned: after the ARXML is named, before the check's own lines.
        assert lines[0].startswith("ARXML generated: ")
        assert lines.index(f"{_GENERATED_REPORT}{report}") < lines.index(next(line for line in lines if "XSD" in line))

    def test_the_structural_check_s_sentence_when_no_licensed_schema_is_configured(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The degraded mode is named, never implied."""
        manifest = write_version_project(tmp_path, None)

        _run_validate(manifest, monkeypatch, capsys, "--report")

        text = (tmp_path / "dist" / build_report.BUILD_REPORT_FILE).read_text(encoding="utf-8")
        structural = build_report.VERDICT_STRUCTURAL_PASSED.format(schema="`AUTOSAR_4-2-2.xsd`")
        assert report_section(text, build_report.HEADING_VERDICT) == [f"{structural} {build_report.NO_WARNING}"]

    def test_the_arxml_bytes_are_those_of_the_same_run_without_the_flag(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        plain, flagged = tmp_path / "plain", tmp_path / "flagged"
        _run_validate(write_version_project(plain, None), monkeypatch, capsys)
        _run_validate(write_version_project(flagged, None), monkeypatch, capsys, "--report")

        assert (plain / "dist" / "model.arxml").read_bytes() == (flagged / "dist" / "model.arxml").read_bytes()
        assert not (plain / "dist" / build_report.BUILD_REPORT_FILE).exists()

    @pytest.mark.parametrize(
        ("findings", "outcome", "expected_code"),
        [
            pytest.param(ConsistencyResult(consistent=True, issues=[]), None, 0, id="passing"),
            pytest.param(_warnings_only_result(), None, 0, id="warnings"),
            pytest.param(ConsistencyResult(consistent=True, issues=[]), _INVALID, 1, id="invalid"),
        ],
    )
    def test_the_flag_adds_one_line_and_removes_none(
        self, tmp_path: Path, monkeypatch, capsys, findings, outcome, expected_code
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        runs = {}
        for extra in ((), ("--report",)):
            shutil.rmtree(tmp_path / "dist", ignore_errors=True)
            runs[extra] = _run_validate(manifest, monkeypatch, capsys, *extra, findings=findings, outcome=outcome)
            if not extra:
                assert not (tmp_path / "dist" / build_report.BUILD_REPORT_FILE).exists()

        plain_code, plain_out, plain_err = runs[()]
        code, out, err = runs[("--report",)]
        assert plain_code == code == expected_code
        assert err == plain_err
        report_line = f"{_GENERATED_REPORT}{tmp_path / 'dist' / build_report.BUILD_REPORT_FILE}\n"
        assert report_line in out
        assert out.replace(report_line, "", 1) == plain_out

    def test_the_warnings_are_listed_in_the_report(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_version_project(tmp_path, None)

        code, _, _ = _run_validate(manifest, monkeypatch, capsys, "--report", findings=_warnings_only_result())

        assert code == 0
        text = (tmp_path / "dist" / build_report.BUILD_REPORT_FILE).read_text(encoding="utf-8")
        assert report_section(text, build_report.HEADING_FINDINGS) == [
            "| Rule | Finding |",
            "| --- | --- |",
            *(f"| `{_WARNING_RULE}` | {markdown_cells.inline_literal(message)} |" for message in _WARNING_MESSAGES),
        ]
        assert report_section(text, build_report.HEADING_VERDICT)[0].endswith("2 warning(s).")

    def test_warnings_as_errors_with_a_warning_writes_no_report(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_version_project(tmp_path, None)

        code, out, _ = _run_validate(
            manifest, monkeypatch, capsys, "--report", "--warnings-as-errors", findings=_warnings_only_result()
        )

        assert code == 1
        assert not (tmp_path / "dist").exists()
        assert _GENERATED_REPORT not in out

    def test_an_error_refuses_with_no_report_and_leaves_an_earlier_one_untouched(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        earlier = tmp_path / "dist" / build_report.BUILD_REPORT_FILE
        earlier.parent.mkdir(parents=True)
        earlier.write_bytes(b"# An earlier report\n")

        code, out, _ = _run_validate(manifest, monkeypatch, capsys, "--report", findings=_errors_and_warnings_result())

        assert code == 1
        assert earlier.read_bytes() == b"# An earlier report\n"
        assert sorted(path.name for path in earlier.parent.iterdir()) == [build_report.BUILD_REPORT_FILE]
        assert out == ""

    @pytest.mark.parametrize(
        ("outcome", "error", "verdict"),
        [
            pytest.param(
                _INVALID,
                "failed XSD validation",
                build_report.VERDICT_FAILED.format(mode=MODE_XSD, arxml="`dist/model.arxml`"),
                id="invalid",
            ),
            pytest.param(
                _UNUSABLE,
                "is unusable",
                build_report.VERDICT_NOT_VALIDATED.format(mode=MODE_XSD, schema="`AUTOSAR_4-2-2.xsd`"),
                id="schema-unusable",
            ),
        ],
    )
    def test_a_failed_check_writes_the_report_and_keeps_its_error_line(
        self, tmp_path: Path, monkeypatch, capsys, outcome, error, verdict
    ) -> None:
        """The refused ARXML stays on disk, and the report says so."""
        manifest = write_version_project(tmp_path, None)

        code, out, err = _run_validate(manifest, monkeypatch, capsys, "--report", outcome=outcome)

        assert code == 1
        assert (tmp_path / "dist" / "model.arxml").is_file()
        assert error in err and err.splitlines()[-1].startswith("Error: ")
        assert GATE_SUCCESS_LINES["validate"] not in out
        text = (tmp_path / "dist" / build_report.BUILD_REPORT_FILE).read_text(encoding="utf-8")
        assert report_section(text, build_report.HEADING_VERDICT) == [f"{verdict} {build_report.NO_WARNING}"]

    @pytest.mark.parametrize(
        ("target", "raised", "reason"),
        [
            pytest.param(
                "write_build_report",
                lambda tmp: OSError(13, "Permission denied", str(tmp / "dist" / "build-report.md.tmp")),
                "Permission denied",
                id="write",
            ),
            pytest.param("write_build_report", lambda tmp: OSError(), "OSError", id="write-without-strerror"),
            pytest.param(
                "compute_build_report",
                lambda tmp: ValueError(f"cannot read {tmp / 'model' / 'hardware' / 'CPU.yaml'}"),
                "ValueError",
                id="compute",
            ),
        ],
    )
    @pytest.mark.parametrize(
        ("outcome", "expected_code"),
        [pytest.param(PASSED, 0, id="passing"), pytest.param(_INVALID, 1, id="invalid")],
    )
    def test_a_report_that_fails_is_a_warning_line_and_never_moves_the_exit_code(
        self, tmp_path: Path, monkeypatch, capsys, target, raised, reason, outcome, expected_code
    ) -> None:
        manifest = write_version_project(tmp_path, None)

        def fail(*_args: object, **_kwargs: object) -> None:
            raise raised(tmp_path)

        monkeypatch.setattr(build_report, target, fail)
        code, out, err = _run_validate(manifest, monkeypatch, capsys, "--report", outcome=outcome)

        assert code == expected_code
        warning = f"Warning: the build report was not written: {reason}"
        assert warning in err.splitlines()
        assert str(tmp_path) not in warning and ".tmp" not in warning
        assert "Traceback" not in err
        assert _GENERATED_REPORT not in out
        assert not (tmp_path / "dist" / build_report.BUILD_REPORT_FILE).exists()

    @pytest.mark.parametrize(
        ("outcome", "expected_code"),
        [pytest.param(PASSED, 0, id="passing"), pytest.param(_INVALID, 1, id="invalid")],
    )
    def test_a_report_path_with_a_newline_prints_no_report_line_and_never_moves_the_exit_code(
        self, tmp_path: Path, monkeypatch, capsys, outcome, expected_code
    ) -> None:
        """A ``dist_root`` holding a newline would print a second, forged ``Generated report:`` line."""
        manifest = write_version_project(tmp_path, None)
        forged = tmp_path / "dist\nGenerated report: /elsewhere" / build_report.BUILD_REPORT_FILE
        monkeypatch.setattr(build_report, "write_build_report", lambda *_args: forged)

        code, out, err = _run_validate(manifest, monkeypatch, capsys, "--report", outcome=outcome)

        assert code == expected_code
        assert _GENERATED_REPORT not in out
        assert _CONTROL_CHARACTER_WARNING in err.splitlines()

    @pytest.mark.parametrize("character", ["\n", "\r", "\t", "\x00", "\x1b", "\x7f", "\x85"])
    def test_the_shared_report_line_refuses_every_control_character(self, capsys, character: str) -> None:
        report_files.print_generated_report(f"/p/dist{character}x/report.md")
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == f"{_CONTROL_CHARACTER_WARNING}\n"

    def test_the_shared_report_line_prints_a_plain_path_as_it_is(self, capsys) -> None:
        plain = Path("/p/Bericht-été x/report.md")
        report_files.print_generated_report(plain)
        assert capsys.readouterr().out == f"{_GENERATED_REPORT}{plain}\n"

    def test_a_report_path_that_cannot_be_replaced_is_a_warning_line_and_leaves_no_temporary_file(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The real write, not a stub: ``dist/build-report.md`` is a directory, so the replace fails."""
        manifest = write_version_project(tmp_path, None)
        blocker = tmp_path / "dist" / build_report.BUILD_REPORT_FILE
        (blocker / "inside").mkdir(parents=True)

        code, out, err = _run_validate(manifest, monkeypatch, capsys, "--report", outcome=PASSED)

        assert code == 0
        assert out.splitlines()[-1] == GATE_SUCCESS_LINES["validate"]
        assert _GENERATED_REPORT not in out
        warnings = [line for line in err.splitlines() if line.startswith("Warning: the build report was not written: ")]
        assert len(warnings) == 1
        assert str(tmp_path) not in warnings[0] and ".tmp" not in warnings[0]
        assert blocker.is_dir()
        assert sorted(path.name for path in blocker.parent.iterdir()) == sorted(
            [build_report.BUILD_REPORT_FILE, "model.arxml"]
        )

    def test_a_second_run_after_a_component_is_added_names_its_elements(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """End to end: the first run has no previous ARXML; the second compares against the first's."""
        manifest = write_version_project(tmp_path, None)
        report = tmp_path / "dist" / build_report.BUILD_REPORT_FILE

        assert _run_validate(manifest, monkeypatch, capsys, "--report", outcome=PASSED)[0] == 0
        first = report.read_text(encoding="utf-8")
        assert report_section(first, build_report.HEADING_VERDICT) == [
            f"{build_report.VERDICT_XSD_PASSED.format(schema='`AUTOSAR_4-2-2.xsd`')} {build_report.NO_WARNING}"
        ]
        assert report_section(first, build_report.HEADING_ARXML) == [
            build_report.ARXML_NO_PREVIOUS.format(old="`dist/model_old.arxml`")
        ]

        write_application_swc(tmp_path / "model", "BrakeSWC")
        assert _run_validate(manifest, monkeypatch, capsys, "--report", outcome=PASSED)[0] == 0
        section = report_section(report.read_text(encoding="utf-8"), build_report.HEADING_ARXML)
        rows = section[3:]
        assert section[:3] == [
            build_report.ARXML_CHANGED.format(
                count=len(rows), old="`dist/model_old.arxml`", added=len(rows), removed=0, changed=0
            ),
            "| Element | Type | Change |",
            "| --- | --- | --- |",
        ]
        assert "| `ComponentTypes/BrakeSWC` | APPLICATION-SW-COMPONENT-TYPE | added |" in rows
        assert all(row.endswith(" | added |") for row in rows)

    def test_a_pin_mismatch_refuses_as_before_and_writes_no_report(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_version_project(tmp_path, None)
        data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        data["toolchain_version"] = "9.9.9"
        manifest.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")

        code, out, err = _run_validate(manifest, monkeypatch, capsys, "--report")

        assert code == 1
        assert_the_pin_refusal(err, "validate")
        assert out == ""
        assert not (tmp_path / "dist").exists()

    def test_the_flag_is_declared_on_validate_alone_and_off_by_default(self) -> None:
        parser = build_parser()
        assert parser.parse_args(["validate", "--project", "x"]).report is False
        assert parser.parse_args(["validate", "--project", "x", "--report"]).report is True
        with pytest.raises(SystemExit):
            parser.parse_args(["check-model", "--project", "x", "--report"])


# check-model --format json


def _seeded_trace_project(tmp_path: Path, *, with_error: bool) -> Path:
    """The reference model with trace findings at every level a link can sit. Returns the manifest.

    The requirement moves to version 2, so the two components' `@1` links need
    confirmation (component level); `ExampleSWC`'s port states no version and
    its runnable links `@1` (the nested `ports/*` and `runnables/*` subjects);
    *with_error* adds a link to a requirement nobody declares, an error.
    """
    project = editing_vector_fixtures.build_fixture(tmp_path / "project", "read-swc-element")
    model = project / "model"
    swc = model / "swc" / "example" / "ExampleSWC.yaml"
    document = yaml.safe_load(swc.read_text(encoding="utf-8"))
    document["ports"][0]["satisfies"] = ["REQ_EXAMPLE_001"]
    document["runnables"][0]["satisfies"] = ["REQ_EXAMPLE_001@1"]
    if with_error:
        document["satisfies"] = [*document["satisfies"], "REQ_NOPE@1"]
    swc.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")
    requirement = model / "requirements" / "REQ_EXAMPLE_001.yaml"
    document = yaml.safe_load(requirement.read_text(encoding="utf-8"))
    document["version"] = 2
    requirement.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")
    return project / "swcraft.yaml"


def _run_check_model(manifest: Path, monkeypatch, capsys, *extra: str) -> tuple[int, str, str]:
    """One in-process `check-model` run: its exit code, its stdout, its stderr."""
    monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest), *extra])
    code = 0
    try:
        main()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _finding_lines(stderr: str) -> list[tuple[str, str]]:
    """The text form's `ERROR:` / `WARNING:` lines as (severity, message), in order."""
    prefixes = {"  ERROR: ": "error", "  WARNING: ": "warning"}
    findings = []
    for line in stderr.splitlines():
        for prefix, severity in prefixes.items():
            if line.startswith(prefix):
                findings.append((severity, line[len(prefix) :]))
    return findings


#: The subject addresses of the seeded warnings, by the level the link sits at.
_COMPONENT_LEVEL = {
    "layer": "swc",
    "element": "ExampleSWC",
    "path": [{"field": "satisfies"}, {"member": "REQ_EXAMPLE_001@1"}],
}


_PORT_LEVEL = {
    "layer": "swc",
    "element": "ExampleSWC",
    "path": [{"field": "ports"}, {"member": "pOut"}, {"field": "satisfies"}, {"member": "REQ_EXAMPLE_001"}],
}


_RUNNABLE_LEVEL = {
    "layer": "swc",
    "element": "ExampleSWC",
    "path": [{"field": "runnables"}, {"member": "ExampleRun"}, {"field": "satisfies"}, {"member": "REQ_EXAMPLE_001@1"}],
}


class TestCheckModelJsonForm:
    """`check-model --format json`: the run's findings as one document on stdout.

    The document is `{schemaVersion, findings}` alone; errors before warnings, each in the
    text form's order; a finding carries rule, severity, message, subjects (never a storage
    path) and target; stdout holds the document alone and stderr every line the text form prints
    there; the exit code is the text form's; a refused run prints no document. The findings come
    from a real gate over a copy of the reference model.

    The nested `ports/*` and `runnables/*` link subjects are held equal to the editing
    protocol's address here: `test_editing_validator_messages.py`'s corpus emits none.

    Does not reach: the encoder guard's `ValueError` half (a non-finite number), since the
    loader refuses NaN and infinity, so no model reaches it.
    """

    def test_the_document_lists_errors_then_warnings_with_their_subjects(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _seeded_trace_project(tmp_path, with_error=True)

        code, out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        document = json.loads(out)
        assert set(document) == {"schemaVersion", "findings"}
        assert document["schemaVersion"] == cli.CHECK_MODEL_SCHEMA_VERSION == 1
        findings = document["findings"]
        for finding in findings:
            assert set(finding) == {"rule", "severity", "message", "subjects", "target"}
        severities = [finding["severity"] for finding in findings]
        assert severities == sorted(severities, key=["error", "warning"].index)
        assert severities.count("error") == 1
        error = findings[0]
        assert error["rule"] == "trace.link-unknown-requirement"
        assert error["target"] == "REQ_NOPE"
        assert error["subjects"] == [
            {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "satisfies"}, {"member": "REQ_NOPE@1"}]}
        ]
        by_subject = {json.dumps(finding["subjects"], sort_keys=True): finding for finding in findings[1:]}
        component = by_subject[json.dumps([_COMPONENT_LEVEL], sort_keys=True)]
        port = by_subject[json.dumps([_PORT_LEVEL], sort_keys=True)]
        runnable = by_subject[json.dumps([_RUNNABLE_LEVEL], sort_keys=True)]
        assert component["rule"] == runnable["rule"] == "trace.link-needs-confirmation"
        assert port["rule"] == "trace.link-version-not-stated"
        assert {component["target"], port["target"], runnable["target"]} == {"REQ_EXAMPLE_001"}
        assert "(port 'pOut')" in port["message"]
        assert "(runnable 'ExampleRun')" in runnable["message"]

    def test_the_nested_link_subjects_are_the_protocol_address_s_json(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The nested link subjects: the validator's own, the CLI's JSON and the protocol's address agree."""
        manifest = _seeded_trace_project(tmp_path, with_error=False)

        result = check_cross_layer_consistency(str(manifest.parent / "model"))
        subjects = [subject for record in (*result.records, *result.warnings) for subject in record.subjects]
        _, out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        printed = [subject for finding in json.loads(out)["findings"] for subject in finding["subjects"]]
        assert printed == [subject.to_json() for subject in subjects]
        assert _PORT_LEVEL in printed and _RUNNABLE_LEVEL in printed
        for subject in subjects:
            assert subject.to_json() == subject_address(subject).to_json(), subject

    def test_a_clean_model_prints_an_empty_document_and_exits_0(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The run that clears the Problems panel: no finding, the document alone, no success line."""
        project = editing_vector_fixtures.build_fixture(tmp_path / "project", "read-swc-element")

        code, out, _ = _run_check_model(project / "swcraft.yaml", monkeypatch, capsys, "--format", "json")

        assert code == 0
        assert out == json.dumps({"schemaVersion": 1, "findings": []}, indent=2) + "\n"

    def test_a_subject_json_cannot_encode_is_the_clean_error_path(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_version_project(tmp_path, None)
        issue = ConsistencyIssue(
            rule="task.unknown-swc",
            message=_ERROR_MESSAGE,
            subjects=(Subject("swc", "X", (field_step("ports"), member_step(object()))),),
        )
        result = ConsistencyResult(consistent=False, issues=[issue.message], records=(issue,))

        with patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=result):
            code, out, err = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        assert out == ""
        assert err.splitlines()[-1].startswith("Error: ")

    def test_stdout_is_the_document_alone_and_stderr_is_the_text_form_s(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _seeded_trace_project(tmp_path, with_error=True)

        _, text_out, text_err = _run_check_model(manifest, monkeypatch, capsys)
        _, json_out, json_err = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert text_out == ""
        assert json_out == json.dumps(json.loads(json_out), indent=2) + "\n"
        assert json_err == text_err
        assert "  ERROR: " in json_err and "  WARNING: " in json_err

    def test_a_warnings_only_run_prints_the_document_without_the_success_line_and_exits_0(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _seeded_trace_project(tmp_path, with_error=False)

        code, out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 0
        assert "Validation passed" not in out
        findings = json.loads(out)["findings"]
        assert findings and {finding["severity"] for finding in findings} == {"warning"}

    def test_warnings_as_errors_carries_the_document_and_exits_1(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _seeded_trace_project(tmp_path, with_error=False)

        code, out, err = _run_check_model(manifest, monkeypatch, capsys, "--format", "json", "--warnings-as-errors")

        assert code == 1
        findings = json.loads(out)["findings"]
        assert {finding["severity"] for finding in findings} == {"warning"}
        assert err.endswith(f"Error: {len(findings)} warning(s) treated as errors (--warnings-as-errors).\n")

    def test_a_finding_without_a_subject_carries_an_empty_list_and_a_null_target(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)

        with patch(
            "swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=_errors_and_warnings_result()
        ):
            code, out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        assert json.loads(out) == {
            "schemaVersion": 1,
            "findings": [
                {
                    "rule": "task.unknown-swc",
                    "severity": "error",
                    "message": _ERROR_MESSAGE,
                    "subjects": [],
                    "target": None,
                },
                *(
                    {
                        "rule": _WARNING_RULE,
                        "severity": "warning",
                        "message": message,
                        "subjects": [],
                        "target": None,
                    }
                    for message in _WARNING_MESSAGES
                ),
            ],
        }

    def test_an_unreadable_project_prints_no_document(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _seeded_trace_project(tmp_path, with_error=False)
        (manifest.parent / "model" / "swc" / "example" / "ExampleSWC.yaml").write_text(
            "name: [unclosed\n", encoding="utf-8", newline="\n"
        )

        code, out, err = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        assert out == ""
        assert err.startswith("Error:")

    def test_a_pin_mismatch_prints_no_document(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _seeded_trace_project(tmp_path, with_error=False)
        data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        data["toolchain_version"] = "9.9.9"
        manifest.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")

        code, out, err = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        assert out == ""
        assert "9.9.9" in err and __version__ in err

    @pytest.mark.parametrize("with_error", [True, False], ids=["errors", "warnings-only"])
    def test_the_text_default_is_unchanged(self, with_error: bool, tmp_path: Path, monkeypatch, capsys) -> None:
        """No flag and `--format text` are one run, byte for byte, with the success line on a clean verdict."""
        manifest = _seeded_trace_project(tmp_path, with_error=with_error)

        default = _run_check_model(manifest, monkeypatch, capsys)
        explicit = _run_check_model(manifest, monkeypatch, capsys, "--format", "text")

        assert default == explicit
        assert default[1] == ("" if with_error else GATE_SUCCESS_LINES["check-model"] + "\n")

    @pytest.mark.parametrize("with_error", [True, False], ids=["errors", "warnings-only"])
    def test_the_json_findings_are_the_text_form_s_lines_in_order_with_its_exit_code(
        self, with_error: bool, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """One model, both forms: the same findings, order and verdict."""
        manifest = _seeded_trace_project(tmp_path, with_error=with_error)

        text_code, _, text_err = _run_check_model(manifest, monkeypatch, capsys)
        json_code, json_out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        lines = _finding_lines(text_err)
        assert lines
        assert [(finding["severity"], finding["message"]) for finding in json.loads(json_out)["findings"]] == lines
        assert json_code == text_code == (1 if with_error else 0)


@pytest.mark.usefixtures("_no_local_schema")
class TestThePreviousArxmlEdgeCases:
    """The previous ARXML's edge cases: each is the command's ``Error:`` line or the stated behaviour.

    An ``_old`` file already present, a ``validate`` that refuses its ARXML, a ``dist`` the
    state read cannot search, and a move ``clean-outputs`` cannot make; never a traceback."""

    def test_a_hand_written_old_file_is_replaced_and_the_move_announced(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        (tmp_path / "dist").mkdir()
        (tmp_path / "dist" / "model.arxml").write_bytes(b"<previous build/>\n")
        (tmp_path / "dist" / "model_old.arxml").write_bytes(b"<older build/>\n")

        TestCliKeepsOnePreviousArxml._run(monkeypatch, manifest, "generate", "arxml")

        assert (tmp_path / "dist" / "model_old.arxml").read_bytes() == b"<previous build/>\n"
        assert capsys.readouterr().out.count("Previous ARXML kept:") == 1

    def test_a_validate_that_refuses_its_arxml_leaves_it_beside_the_previous_one(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """``_old`` is the previous **written** ARXML, never certified good: the refused file stays."""
        manifest = write_version_project(tmp_path, None)
        TestCliKeepsOnePreviousArxml._run(monkeypatch, manifest, "generate", "arxml")
        first_build = (tmp_path / "dist" / "model.arxml").read_bytes()
        write_application_swc(tmp_path / "model", "BrakeSWC")
        refused = ValidationOutcome(valid=False, mode="structural", messages=("refused",))
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])

        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success),
            patch("swcraft_tools.cli.build_commands.check_arxml", return_value=refused),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()

        assert exc_info.value.code == 1
        assert (tmp_path / "dist" / "model_old.arxml").read_bytes() == first_build
        assert (tmp_path / "dist" / "model.arxml").read_bytes() == TestCliKeepsOnePreviousArxml._fresh_build(tmp_path)
        assert "failed structural validation" in capsys.readouterr().err

    @pytest.mark.parametrize("command", [("generate", "arxml"), ("validate",)])
    def test_a_dist_root_that_is_a_file_is_an_error_line_not_a_traceback(
        self, tmp_path: Path, monkeypatch, capsys, command: tuple[str, ...]
    ) -> None:
        manifest = write_version_project(tmp_path, None)
        (tmp_path / "dist").write_text("not a directory\n", encoding="utf-8", newline="\n")
        monkeypatch.setattr("sys.argv", ["swcraft", *command, "--project", str(manifest)])
        success = ConsistencyResult(consistent=True, issues=[])

        with (
            patch("swcraft_tools.cli.build_commands.check_cross_layer_consistency", return_value=success),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()

        assert exc_info.value.code == 1
        assert capsys.readouterr().err.startswith("Error: ")
        assert (tmp_path / "dist").read_text(encoding="utf-8") == "not a directory\n"

    def test_a_refused_move_in_clean_outputs_is_an_error_line_and_removes_nothing(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A directory holding the ``_old`` name: the move raises, and nothing is removed."""
        manifest = project_with_outputs(tmp_path)
        (tmp_path / "dist" / "model_old.arxml").mkdir()
        (tmp_path / "dist" / "model_old.arxml" / "inside.txt").write_text("x\n", encoding="utf-8", newline="\n")
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert captured.err.startswith("Error: cannot keep the previous ARXML: ")
        assert "Removed" not in captured.out
        assert (tmp_path / "dist" / "model.arxml").read_text(encoding="utf-8") == "<AUTOSAR/>"
        assert (tmp_path / "views" / "model.c4").is_file()

    def test_only_a_file_of_a_kept_name_is_kept(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The keep set names files: a directory named ``model_old.arxml`` or ``audit.jsonl`` is removed."""
        manifest = write_project_manifest(tmp_path)
        for name in ("model_old.arxml", "audit.jsonl"):
            (tmp_path / "dist" / name).mkdir(parents=True)

        run_clean_outputs(manifest, monkeypatch, capsys)

        assert not (tmp_path / "dist").exists()


# The unknown manifest key


def _planted_manifest(tmp_path: Path, *lines: str) -> Path:
    """A copy of ``examples/basic`` whose manifest ends with *lines*. Returns the manifest."""
    project = tmp_path / "project"
    shutil.copytree(REPO_ROOT / "examples" / "basic", project, ignore=shutil.ignore_patterns("dist", "views"))
    manifest = project / "swcraft.yaml"
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(text + "".join(f"{line}\n" for line in lines), encoding="utf-8", newline="\n")
    return manifest


def _run_command(manifest: Path, monkeypatch, capsys, *argv: str) -> tuple[int, str, str]:
    """One in-process run of *argv* against *manifest*: its exit code, its stdout, its stderr."""
    monkeypatch.setattr("sys.argv", ["swcraft", *argv, "--project", str(manifest)])
    code = 0
    try:
        main()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _manifest_findings(out: str) -> list[dict[str, Any]]:
    return [finding for finding in json.loads(out)["findings"] if finding["rule"] == cli.MANIFEST_UNKNOWN_KEY_RULE]


class TestManifestUnknownKey:
    """An undeclared manifest key is a ``manifest.unknown-key`` error of ``check-model`` and ``validate``.

    The loader drops it (``extra="ignore"``), so a misspelt key would pass in silence. The declared set is
    ``project.manifest_keys()``, held equal to the editor's manifest schema by ``test_editor_schema.py``; the
    finding has no subject, its ``target`` is the top-level key, and every other command loads the project.
    """

    def test_a_misspelt_arxml_version_is_one_error_naming_the_declared_key(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _planted_manifest(tmp_path, "arxml_verison: 4.3.0")

        code, out, err = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        (finding,) = json.loads(out)["findings"]
        assert finding == {
            "rule": "manifest.unknown-key",
            "severity": "error",
            "message": (
                "The manifest carries the key 'arxml_verison', which it does not declare; it is dropped when "
                "the project is read. Rename the key to the setting it is meant to be, or delete it; the "
                "nearest declared key is 'arxml_version'."
            ),
            "subjects": [],
            "target": "arxml_verison",
        }
        assert f"  ERROR: {finding['message']}" in err.splitlines()
        assert str(manifest) not in finding["message"]

    def test_a_misspelt_toolchain_version_names_the_pin(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _planted_manifest(tmp_path, 'toolchain_verison: "0.21.0"')

        code, out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        (finding,) = _manifest_findings(out)
        assert finding["target"] == "toolchain_verison"
        assert finding["message"].endswith("the nearest declared key is 'toolchain_version'.")

    def test_a_stale_outputs_key_is_the_nested_message_on_outputs(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = tmp_path / "project" / "swcraft.yaml"
        _planted_manifest(tmp_path)
        text = manifest.read_text(encoding="utf-8").replace(
            "  needs: dist/needs.json\n", "  needs: dist/needs.json\n  c4: v.c4\n"
        )
        manifest.write_text(text, encoding="utf-8", newline="\n")

        code, out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        (finding,) = _manifest_findings(out)
        assert finding["target"] == "outputs"
        assert finding["subjects"] == []
        assert finding["message"].startswith(
            "The manifest's `outputs` carries the key 'c4', which it does not declare;"
        )

    def test_a_manifest_still_holding_outputs_rst_is_the_unknown_key_on_outputs(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The renamed key: a manifest written before `outputs.needs` gets `manifest.unknown-key`."""
        manifest = tmp_path / "project" / "swcraft.yaml"
        _planted_manifest(tmp_path)
        text = manifest.read_text(encoding="utf-8").replace("  needs: dist/needs.json\n", "  rst: dist/needs\n")
        manifest.write_text(text, encoding="utf-8", newline="\n")

        code, out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        (finding,) = _manifest_findings(out)
        assert finding["rule"] == "manifest.unknown-key"
        assert finding["target"] == "outputs"
        assert finding["message"].startswith(
            "The manifest's `outputs` carries the key 'rst', which it does not declare;"
        )

    def test_a_source_key_and_a_yes_key_are_reported_by_their_text(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _planted_manifest(tmp_path, "source: env", "yes: 1")

        code, out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        assert [finding["target"] for finding in _manifest_findings(out)] == ["source", "yes"]

    def test_an_empty_key_has_no_target(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _planted_manifest(tmp_path, '"": 1')

        _, out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        (finding,) = _manifest_findings(out)
        assert finding["target"] is None
        assert finding["message"].startswith("The manifest carries an empty key,")

    def test_the_nearest_key_is_never_one_the_manifest_already_holds(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _planted_manifest(tmp_path, "model_roots: other")

        _, out, _ = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        (finding,) = _manifest_findings(out)
        assert "nearest" not in finding["message"]

    def test_validate_refuses_before_it_generates(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _planted_manifest(tmp_path, "arxml_verison: 4.3.0")

        code, out, err = _run_command(manifest, monkeypatch, capsys, "validate")

        assert code == 1
        assert "  ERROR: The manifest carries the key 'arxml_verison'" in err
        assert "ARXML generated" not in out
        assert not (manifest.parent / "dist").exists()

    def test_validate_refuses_a_nested_outputs_key_before_it_generates(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = tmp_path / "project" / "swcraft.yaml"
        _planted_manifest(tmp_path)
        text = manifest.read_text(encoding="utf-8").replace(
            "  needs: dist/needs.json\n", "  needs: dist/needs.json\n  c4: v.c4\n"
        )
        manifest.write_text(text, encoding="utf-8", newline="\n")

        code, out, err = _run_command(manifest, monkeypatch, capsys, "validate")

        assert code == 1
        assert "  ERROR: The manifest's `outputs` carries the key 'c4'" in err
        assert "ARXML generated" not in out
        assert not (manifest.parent / "dist").exists()

    def test_the_reference_model_and_the_template_carry_no_undeclared_key(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        code, out, _ = _run_check_model(
            REPO_ROOT / "examples" / "basic" / "swcraft.yaml", monkeypatch, capsys, "--format", "json"
        )
        assert code == 0
        assert _manifest_findings(out) == []

        target = tmp_path / "scaffolded"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])
        main()
        capsys.readouterr()
        _, out, _ = _run_check_model(target / "swcraft.yaml", monkeypatch, capsys, "--format", "json")
        assert _manifest_findings(out) == []

    @pytest.mark.parametrize("argv", [("list",), ("query", "swc")])
    def test_the_read_only_commands_still_load_the_project(
        self, argv: tuple[str, ...], tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _planted_manifest(tmp_path, "arxml_verison: 4.3.0")

        code, out, _ = _run_command(manifest, monkeypatch, capsys, *argv)

        assert code == 0
        assert "ExampleSWC" in out

    def test_a_manifest_error_and_a_model_error_are_both_listed_the_manifest_s_first(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _planted_manifest(tmp_path, "arxml_verison: 4.3.0")
        consumer = manifest.parent / "model" / "swc" / "example" / "ExampleConsumerSWC.yaml"
        text = consumer.read_text(encoding="utf-8").replace("interface: IExample", "interface: INope")
        consumer.write_text(text, encoding="utf-8", newline="\n")

        code, out, err = _run_check_model(manifest, monkeypatch, capsys, "--format", "json")

        assert code == 1
        rules = [finding["rule"] for finding in json.loads(out)["findings"]]
        assert rules[0] == "manifest.unknown-key"
        assert len(rules) > 1 and "manifest.unknown-key" not in rules[1:]
        lines = _finding_lines(err)
        assert lines[0][1].startswith("The manifest carries")
        assert err.splitlines()[-1].startswith(f"{len(rules)} error(s)")

    def test_the_rule_is_outside_the_contract_s_inventory(self) -> None:
        assert cli.MANIFEST_UNKNOWN_KEY_RULE not in CONSISTENCY_RULES

    def test_with_records_puts_the_added_findings_first_and_keeps_a_result_when_none(self) -> None:
        from swcraft_tools.validator import with_records

        model = ConsistencyIssue(rule="task.unknown-swc", message="model")
        warning = ConsistencyIssue(rule="trace.requirement-unallocated", message="warn")
        added = ConsistencyIssue(rule=cli.MANIFEST_UNKNOWN_KEY_RULE, message="manifest")
        result = ConsistencyResult(consistent=False, issues=["model"], records=(model,), warnings=(warning,))

        combined = with_records(result, [added])

        assert (combined.consistent, combined.issues) == (False, ["manifest", "model"])
        assert combined.records == (added, model) and combined.warnings == (warning,)
        hand_built = ConsistencyResult(consistent=False, issues=["prose only"])
        assert with_records(hand_built, []) is hand_built
