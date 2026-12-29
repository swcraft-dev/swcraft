"""The `swcraft generate` command and its `--arxml-version` override (`cli/build_commands.py`)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from cli_projects import arxml_file_schema_location, write_application_swc, write_version_project
from model_files import write_project_manifest
from node_support import requires_node
from repo_paths import REPO_ROOT
from swcraft_tools.cli import main
from swcraft_tools.project import require_project
from swcraft_tools.writer import DiagramGenerationError, DiagramLayoutError, DiagramsResult

# swcraft generate


class TestCliGenerate:
    def test_cli_generate_arxml_requires_project(self, monkeypatch) -> None:
        """No --project → SystemExit(1) with a descriptive message."""
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "arxml"])

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    def test_cli_generate_arxml_calls_writer(self, tmp_path: Path, monkeypatch) -> None:
        """swcraft generate arxml --project <yaml> → generate_arxml called with resolved paths."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "arxml", "--project", str(manifest)])

        with patch("swcraft_tools.cli.build_commands.generate_arxml") as mock_generate:
            main()

        mock_generate.assert_called_once()
        call_args = mock_generate.call_args[0]
        assert call_args[0] == str(tmp_path / "model")  # resolved model_root
        assert call_args[1] == str(tmp_path / "dist" / "model.arxml")  # resolved arxml path

    def test_cli_generate_diagrams_calls_the_generator(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """swcraft generate diagrams --project <yaml> → generate_diagrams(model_root, views_root, name)."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "diagrams", "--project", str(manifest)])
        result = DiagramsResult(
            views=("ibd-Root", "overview-Root", "nesting"),
            written=("ibd-Root.svg", "ibd-Root.html", "report.txt", "index.html"),
            kept=("overview-Root.svg", "overview-Root.html", "nesting.svg", "nesting.html"),
            removed=("sequence-gone.svg", "sequence-gone.html"),
            not_drawn=(),
            layout_seconds=0.25,
        )

        with patch("swcraft_tools.cli.build_commands.generate_diagrams", return_value=result) as mock_generate:
            main()

        mock_generate.assert_called_once_with(str(tmp_path / "model"), str(tmp_path / "views"), "test-project")
        out = capsys.readouterr().out
        views = tmp_path / "views"
        assert out.splitlines() == [
            "Diagram ibd-Root: written",
            "Diagram overview-Root: kept",
            "Diagram nesting: kept",
            "Removed: sequence-gone.svg",
            "Removed: sequence-gone.html",
            "Layout: 0.25 s",
            f"Report: {views / 'report.txt'}",
            f"Generated diagrams: {views} (3 views)",
        ]

    @pytest.mark.parametrize(
        "refusal",
        [
            DiagramLayoutError("Node.js was not found: no node on PATH."),
            DiagramGenerationError("no diagram was written: the view 'a b' cannot be a file name."),
        ],
        ids=["layout", "file-name"],
    )
    def test_cli_generate_diagrams_names_a_refusal_and_exits_non_zero(
        self, tmp_path: Path, monkeypatch, capsys, refusal: Exception
    ) -> None:
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "diagrams", "--project", str(manifest)])

        with (
            patch("swcraft_tools.cli.build_commands.generate_diagrams", side_effect=refusal),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert captured.err == f"Error: {refusal}\n"
        assert "Generated diagrams" not in captured.out

    def test_cli_generate_diagrams_draws_a_real_model(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The real generator, a real Node: every view's two files, the report and the index."""
        requires_node()
        project = tmp_path / "basic"
        shutil.copytree(REPO_ROOT / "examples" / "basic" / "model", project / "model")
        manifest = write_project_manifest(project)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "diagrams", "--project", str(manifest)])

        main()

        views = project / "views"
        golden = REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / "diagrams_golden" / "basic"
        assert sorted(entry.name for entry in views.iterdir()) == sorted(entry.name for entry in golden.iterdir())
        out = capsys.readouterr().out
        assert "Diagram ibd-Root: written" in out
        assert f"Generated diagrams: {views} (5 views)" in out

    def test_cli_generate_c4_is_refused_naming_the_formats(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """`generate c4` is refused by argparse with the accepted list."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "c4", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 2
        expected = "invalid choice: 'c4' (choose from 'arxml', 'diagrams', 'needs', 'trace', 'test-tables')"
        assert expected in capsys.readouterr().err
        assert not (tmp_path / "views").exists()

    def test_cli_generate_rst_is_a_usage_error_naming_the_formats(self, tmp_path: Path) -> None:
        """`generate rst` is argparse's usage error, exit 2, nothing written; through a subprocess."""
        manifest = write_project_manifest(tmp_path)

        result = subprocess.run(
            [sys.executable, "-m", "swcraft_tools.cli", "generate", "rst", "--project", str(manifest)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

        assert result.returncode == 2
        assert result.stdout == ""
        assert (
            "invalid choice: 'rst' (choose from 'arxml', 'diagrams', 'needs', 'trace', 'test-tables')" in result.stderr
        )
        assert not (tmp_path / "dist").exists()

    def test_cli_generate_trace_calls_the_writer(self, tmp_path: Path, monkeypatch) -> None:
        """swcraft generate trace --project <yaml> -> generate_trace_page(model_root, <dist_root>/trace.html, name)."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "trace", "--project", str(manifest)])

        with patch("swcraft_tools.writer.trace_page.generate_trace_page") as mock_generate:
            main()

        mock_generate.assert_called_once_with(
            str(tmp_path / "model"), str(tmp_path / "dist" / "trace.html"), "test-project"
        )

    def test_cli_generate_needs_calls_writer(self, tmp_path: Path, monkeypatch) -> None:
        """swcraft generate needs --project <yaml> -> generate_needs with the resolved paths and the manifest's name."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "needs", "--project", str(manifest)])

        with patch("swcraft_tools.cli.build_commands.generate_needs") as mock_generate:
            main()

        mock_generate.assert_called_once_with(
            str(tmp_path / "model"), str(tmp_path / "dist" / "needs.json"), "test-project"
        )

    def test_cli_generate_needs_writes_the_file_and_exits_0(self, tmp_path: Path) -> None:
        """Through a subprocess: exit 0, the one line on stdout, the file the reference build captured.

        A change detector, not a correctness proof: ``test_needs_export_consumer.py`` is the
        independent evidence.
        """
        shutil.copytree(REPO_ROOT / "examples" / "basic" / "model", tmp_path / "model")
        shutil.copy(REPO_ROOT / "examples" / "basic" / "swcraft.yaml", tmp_path / "swcraft.yaml")

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "swcraft_tools.cli",
                "generate",
                "needs",
                "--project",
                str(tmp_path / "swcraft.yaml"),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

        output = tmp_path / "dist" / "needs.json"
        assert result.returncode == 0, result.stderr
        assert result.stdout == f"Generated needs.json: {output}\n"
        assert result.stderr == ""
        captured = REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / "reference_build" / "needs.json"
        assert output.read_bytes() == captured.read_bytes()

    def test_cli_generate_needs_refuses_a_collision_with_one_error_line_and_writes_nothing(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A name collision: exit 1, one `Error:` line naming both sides, nothing written."""
        requirements = tmp_path / "model" / "requirements"
        requirements.mkdir(parents=True)
        for stem in ("A", "B"):
            document = {
                "id": "AR-1",
                "title": "AR-1",
                "description": "",
                "req_type": "req",
                "version": 1,
                "source": "architecture",
            }
            (requirements / f"{stem}.yaml").write_text(yaml.safe_dump(document), encoding="utf-8", newline="\n")
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "needs", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert err == "Error: the id AR-1 would be taken by more than one need: requirement AR-1, requirement AR-1\n"
        assert str(tmp_path) not in err
        assert not (tmp_path / "dist").exists()

    def test_a_refused_generate_needs_removes_a_previous_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A refusal writes no new file and removes the previous one; stderr is one line."""
        requirements = tmp_path / "model" / "requirements"
        requirements.mkdir(parents=True)
        document = {
            "id": "AR-1",
            "title": "[[copy('id')]]",
            "description": "",
            "req_type": "req",
            "version": 1,
            "source": "architecture",
        }
        (requirements / "AR-1.yaml").write_text(yaml.safe_dump(document), encoding="utf-8", newline="\n")
        previous = tmp_path / "dist" / "needs.json"
        previous.parent.mkdir()
        previous.write_bytes(b"{}\n")
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "needs", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert not previous.exists()
        assert capsys.readouterr().err == (
            "Error: requirement AR-1 cannot be published: its title holds [[ once its backslashes, whitespace and "
            "non-printing characters are removed, which Sphinx-Needs reads as a dynamic function in a need's title "
            "or content\n"
        )

    def test_a_needs_output_naming_an_existing_directory_exits_1_and_leaves_it(self, tmp_path: Path) -> None:
        """``outputs.needs`` naming an existing directory: exit 1, one ``Error:`` line, the folder untouched."""
        requirements = tmp_path / "model" / "requirements"
        requirements.mkdir(parents=True)
        document = {
            "id": "AR-1",
            "title": "AR-1",
            "description": "",
            "req_type": "req",
            "version": 1,
            "source": "architecture",
        }
        (requirements / "AR-1.yaml").write_text(yaml.safe_dump(document), encoding="utf-8", newline="\n")
        folder = tmp_path / "dist" / "needs"
        folder.mkdir(parents=True)
        (folder / "index.rst").write_text("kept\n", encoding="utf-8", newline="\n")
        manifest = write_project_manifest(
            tmp_path,
            {
                "name": "p",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": "dist",
                "views_root": "views",
                "outputs": {"needs": "dist/needs"},
            },
        )

        result = subprocess.run(
            [sys.executable, "-m", "swcraft_tools.cli", "generate", "needs", "--project", str(manifest)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

        assert result.returncode == 1, result.stdout
        assert result.stdout == ""
        # The OS's own error: ``[Errno 21]`` (EISDIR) on POSIX, ``[WinError 5]`` (access denied) on
        # Windows, where ``os.replace`` onto a directory is refused that way.
        assert result.stderr.startswith(("Error: [Errno ", "Error: [WinError ")), result.stderr
        assert result.stderr.count("\n") == 1, result.stderr
        assert sorted(path.name for path in folder.iterdir()) == ["index.rst"]
        assert sorted(path.name for path in folder.parent.iterdir()) == ["needs"]
        assert (folder / "index.rst").read_text(encoding="utf-8") == "kept\n"

    def test_a_needs_output_naming_the_arxml_is_refused_at_load_and_writes_nothing(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """Rule 4 of the loader: ``generate needs`` never reaches the ARXML it would overwrite."""
        (tmp_path / "model").mkdir()
        arxml = tmp_path / "dist" / "model.arxml"
        arxml.parent.mkdir()
        arxml.write_bytes(b"<AUTOSAR/>\n")
        manifest = write_project_manifest(
            tmp_path,
            {
                "name": "p",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": "dist",
                "views_root": "views",
                "outputs": {"needs": "dist/model.arxml"},
            },
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "needs", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert err.startswith("Error: Manifest field 'outputs.needs' resolves to ") and err.count("\n") == 1, err
        assert "which is the file 'outputs.arxml' names" in err
        assert arxml.read_bytes() == b"<AUTOSAR/>\n"

    @pytest.mark.parametrize(
        ("needs", "command", "what"),
        [
            pytest.param(
                "dist/build-report.md",
                ["validate", "--report"],
                "the build report in 'dist_root'",
                id="the-build-report",
            ),
            pytest.param(
                "views/index.html",
                ["generate", "diagrams"],
                "a file `swcraft generate diagrams` writes in 'views_root'",
                id="the-diagram-index",
            ),
            pytest.param(
                "dist/metrics/metrics.md",
                ["metrics", "--report"],
                "a file in the report directory of `swcraft metrics --report` in 'dist_root'",
                id="the-metrics-report",
            ),
        ],
    )
    def test_a_needs_output_naming_another_generators_file_is_refused_by_that_generator_too(
        self, tmp_path: Path, monkeypatch, capsys, needs: str, command: list[str], what: str
    ) -> None:
        """Rule 4 reaches the build report and the diagrams: the generator that owns the file refuses at load."""
        (tmp_path / "model").mkdir()
        kept = tmp_path / needs
        kept.parent.mkdir(parents=True)
        kept.write_text("kept\n", encoding="utf-8", newline="\n")
        manifest = write_project_manifest(
            tmp_path,
            {
                "name": "p",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": "dist",
                "views_root": "views",
                "outputs": {"needs": needs},
            },
        )
        monkeypatch.setattr("sys.argv", ["swcraft", *command, "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert err.startswith("Error: Manifest field 'outputs.needs' resolves to ") and err.count("\n") == 1, err
        assert f"which is {what}" in err
        assert kept.read_text(encoding="utf-8") == "kept\n"

    def test_the_default_needs_output_resolves_to_dist_needs_json(self, tmp_path: Path) -> None:
        manifest = write_project_manifest(
            tmp_path,
            {"name": "p", "schema_version": "1.0", "model_root": "model", "dist_root": "dist", "views_root": "views"},
        )

        assert require_project(str(manifest)).resolved_needs_path == str(tmp_path / "dist" / "needs.json")


# The target AUTOSAR version on the CLI


class TestCliArxmlVersion:
    """``swcraft generate arxml`` emits the project's declared version; ``--arxml-version`` overrides it for one run.

    Asserted on the produced file's ``xsi:schemaLocation``, which is what a downstream
    toolchain reads.
    """

    def test_manifest_version_is_used_when_the_flag_is_absent(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, "4.3.0")
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "arxml", "--project", str(manifest)])

        main()

        assert arxml_file_schema_location(tmp_path / "dist" / "model.arxml").endswith("AUTOSAR_4-3-0.xsd")

    def test_a_manifest_without_the_field_still_generates_4_2_2(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "arxml", "--project", str(manifest)])

        main()

        assert arxml_file_schema_location(tmp_path / "dist" / "model.arxml").endswith("AUTOSAR_4-2-2.xsd")

    def test_flag_overrides_the_manifest_for_one_run(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, "4.2.2")
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--arxml-version", "4.3.0"],
        )

        main()

        assert arxml_file_schema_location(tmp_path / "dist" / "model.arxml").endswith("AUTOSAR_4-3-0.xsd")
        # "for one run": the manifest is never rewritten by a generate.
        assert yaml.safe_load(manifest.read_text(encoding="utf-8"))["arxml_version"] == "4.2.2"

    def test_overriding_the_manifest_version_warns_that_the_artifact_now_disagrees(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A whole-model ``--arxml-version`` run warns that ``dist/model.arxml`` now disagrees with the manifest."""
        manifest = write_version_project(tmp_path, "4.2.2")
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--arxml-version", "4.3.0"],
        )

        main()

        err = capsys.readouterr().err
        assert "4.3.0" in err
        assert "4.2.2" in err
        assert "dist/model.arxml" in err
        assert str(tmp_path) not in err
        assert "arxml_version" in err

    def test_no_warning_when_the_flag_agrees_with_the_manifest(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_version_project(tmp_path, "4.3.0")
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--arxml-version", "4.3.0"],
        )

        main()

        assert capsys.readouterr().err == ""

    def test_no_warning_for_a_component_export_at_another_version(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A component export writes its own file, never the manifest's: no warning."""
        manifest = write_version_project(tmp_path, "4.2.2")
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "generate",
                "arxml",
                "--project",
                str(manifest),
                "--component",
                "SpeedSensorSWC",
                "--arxml-version",
                "4.3.0",
            ],
        )

        main()

        assert capsys.readouterr().err == ""

    def test_flag_overrides_downwards_too(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, "4.3.0")
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--arxml-version", "4.2.2"],
        )

        main()

        assert arxml_file_schema_location(tmp_path / "dist" / "model.arxml").endswith("AUTOSAR_4-2-2.xsd")

    def test_an_unsupported_flag_value_is_rejected(self, tmp_path: Path, monkeypatch) -> None:
        # argparse `choices`, so the rejection costs no generation attempt and
        # the usage line names every supported version.
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--arxml-version", "4.5.0"],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 2
        assert not (tmp_path / "dist" / "model.arxml").exists()

    def test_an_unsupported_manifest_version_fails_before_generating(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, "4.5.0")
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "arxml", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert not (tmp_path / "dist" / "model.arxml").exists()

    @pytest.mark.parametrize("fmt", ["diagrams", "needs", "trace"])
    def test_the_flag_applies_to_arxml_only(self, tmp_path: Path, monkeypatch, fmt: str) -> None:
        # The diagrams, the needs.json and the trace page have no AUTOSAR version; accepting the flag there
        # would claim an effect the run cannot have.
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", fmt, "--project", str(manifest), "--arxml-version", "4.3.0"],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert not (tmp_path / "dist").exists()


class TestCliComponentExportArxmlVersion:
    """Component-scoped export targets the same version the whole-model build does.

    Asserted on the exported file's ``xsi:schemaLocation``.
    """

    def test_component_export_uses_the_manifest_version(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, "4.3.0")
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--component", "SpeedSensorSWC"],
        )

        main()

        exported = tmp_path / "dist" / "components" / "SpeedSensorSWC.arxml"
        assert arxml_file_schema_location(exported).endswith("AUTOSAR_4-3-0.xsd")

    def test_component_export_without_the_field_still_emits_4_2_2(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, None)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--component", "SpeedSensorSWC"],
        )

        main()

        exported = tmp_path / "dist" / "components" / "SpeedSensorSWC.arxml"
        assert arxml_file_schema_location(exported).endswith("AUTOSAR_4-2-2.xsd")

    def test_the_flag_overrides_the_manifest_for_a_component_export(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, "4.2.2")
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "generate",
                "arxml",
                "--project",
                str(manifest),
                "--component",
                "SpeedSensorSWC",
                "--arxml-version",
                "4.3.0",
            ],
        )

        main()  # must not raise SystemExit

        exported = tmp_path / "dist" / "components" / "SpeedSensorSWC.arxml"
        assert arxml_file_schema_location(exported).endswith("AUTOSAR_4-3-0.xsd")
        assert yaml.safe_load(manifest.read_text(encoding="utf-8"))["arxml_version"] == "4.2.2"
        assert '<SD GID="DATA-TYPES">' in exported.read_text(encoding="utf-8")

    def test_batch_export_uses_the_manifest_version_for_every_file(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, "4.3.0")
        write_application_swc(tmp_path / "model", "SecondSWC")
        out_dir = tmp_path / "batch"
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "generate",
                "arxml",
                "--project",
                str(manifest),
                "--all-components",
                "--output-dir",
                str(out_dir),
            ],
        )

        main()

        exported = sorted(out_dir.glob("*.arxml"), key=lambda path: path.as_posix())
        assert [p.name for p in exported] == ["SecondSWC.arxml", "SpeedSensorSWC.arxml"]
        assert all(arxml_file_schema_location(p).endswith("AUTOSAR_4-3-0.xsd") for p in exported)
        assert all('<SD GID="DATA-TYPES">' in p.read_text(encoding="utf-8") for p in exported)

    def test_the_flag_overrides_the_manifest_for_a_batch_export(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, "4.2.2")
        out_dir = tmp_path / "batch"
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "generate",
                "arxml",
                "--project",
                str(manifest),
                "--all-components",
                "--output-dir",
                str(out_dir),
                "--arxml-version",
                "4.3.0",
            ],
        )

        main()  # must not raise SystemExit

        assert arxml_file_schema_location(out_dir / "SpeedSensorSWC.arxml").endswith("AUTOSAR_4-3-0.xsd")

    def test_the_version_is_named_in_the_output(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The exported version is named in the output: with two targets a log must say which one."""
        manifest = write_version_project(tmp_path, "4.3.0")
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--component", "SpeedSensorSWC"],
        )

        main()

        assert "AUTOSAR 4.3.0" in capsys.readouterr().out

    def test_an_unsupported_manifest_version_fails_before_exporting(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_version_project(tmp_path, "4.5.0")
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--component", "SpeedSensorSWC"],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert not (tmp_path / "dist" / "components").exists()
