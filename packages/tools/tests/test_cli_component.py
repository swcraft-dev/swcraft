"""The component exchange on the CLI: `generate arxml --component`, `--all-components` and `import component`.

The commands are `cli/build_commands.py`'s and `cli/import_commands.py`'s.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml
from cli_projects import dump_yaml
from fixed_uuids import without_uuids
from model_files import model_element_path, write_model_element, write_project_manifest
from swcraft_tools.cli import main
from swcraft_tools.component_exchange import ComponentExportReport, export_component
from swcraft_tools.writer import generate_arxml

#: The element files ``swcraft init`` writes. "The importer wrote nothing" is stated
#: against this exact scaffold.
_SCAFFOLDED_ELEMENT_FILES = [
    "compositions/Root.yaml",
    "hardware/CORE0.yaml",
    "hardware/CPU.yaml",
    "hardware/PARTITION0.yaml",
]


def _written_element_files(model_root: Path) -> list[str]:
    """Every element file under *model_root*, POSIX-relative to it and sorted."""
    return sorted(path.relative_to(model_root).as_posix() for path in model_root.rglob("*.yaml"))


# Component-scoped ARXML exchange: `generate arxml --component` /
# `--all-components` and `import component`.


def _write_component_project(project_dir: Path) -> Path:
    """swcraft.yaml + a minimal model with one exportable SWC (SpeedSwc providing ISpeed over float32).

    Returns the manifest path."""
    manifest = write_project_manifest(project_dir)
    model_root = project_dir / "model"
    # The element names a value type over a base type.
    write_model_element(
        model_root,
        {
            "name": "float32_base",
            "kind": "base_type",
            "size": 32,
            "encoding": "IEEE754",
            "native_declaration": "float32",
        },
    )
    write_model_element(model_root, {"name": "float32", "kind": "value_type", "base": "float32_base"})
    dump_yaml(
        model_root / "interfaces" / "ISpeed.yaml",
        {
            "name": "ISpeed",
            "kind": "sender_receiver",
            "data_elements": [{"name": "speed", "implementation_type": "float32"}],
        },
    )
    dump_yaml(
        model_root / "swc" / "body" / "SpeedSwc.yaml",
        {
            "name": "SpeedSwc",
            "type": "application",
            "ports": [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}],
            "handle_termination_and_restart": "no_support",
        },
    )
    return manifest


def _export_speed_swc(tmp_path: Path) -> Path:
    """Build a source project and export SpeedSwc's closure; returns the component ARXML path."""
    _write_component_project(tmp_path / "source")
    arxml = tmp_path / "SpeedSwc.arxml"
    export_component(str(tmp_path / "source" / "model"), "SpeedSwc", str(arxml))
    return arxml


def _init_target_project(tmp_path: Path, name: str = "target") -> Path:
    """Scaffold a fresh project through the real ``swcraft init``; returns the manifest path."""
    target = tmp_path / name
    argv = sys.argv
    try:
        sys.argv = ["swcraft", "init", str(target)]
        main()
    finally:
        sys.argv = argv
    return target / "swcraft.yaml"


# A valid SpeedSwc that diverges from the exported one (no ports): the update-eligible collision.
_DIVERGENT_SPEED_SWC = {"name": "SpeedSwc", "type": "application", "description": "diverged"}


class TestCliGenerateComponent:
    def test_component_without_output_uses_dist_default(self, tmp_path: Path, monkeypatch) -> None:
        """`--component NAME` with no --output targets <dist_root>/components/<NAME>.arxml.

        The default lives in the CLI layer, not in export_component()."""
        manifest = _write_component_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--component", "SpeedSwc"],
        )

        with patch("swcraft_tools.cli.build_commands.export_component") as mock_export:
            mock_export.return_value = ComponentExportReport(swc="SpeedSwc", output_path="unused", status="ok")
            main()  # must not raise SystemExit

        mock_export.assert_called_once()
        call_args = mock_export.call_args[0]
        assert call_args == (
            str(tmp_path / "model"),
            "SpeedSwc",
            str(tmp_path / "dist" / "components" / "SpeedSwc.arxml"),
        )

    def test_component_with_output_overrides_default(self, tmp_path: Path, monkeypatch) -> None:
        manifest = _write_component_project(tmp_path)
        override = tmp_path / "elsewhere" / "custom.arxml"
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "generate",
                "arxml",
                "--project",
                str(manifest),
                "--component",
                "SpeedSwc",
                "--output",
                str(override),
            ],
        )

        with patch("swcraft_tools.cli.build_commands.export_component") as mock_export:
            mock_export.return_value = ComponentExportReport(swc="SpeedSwc", output_path=str(override), status="ok")
            main()  # must not raise SystemExit

        mock_export.assert_called_once()
        assert mock_export.call_args[0] == (str(tmp_path / "model"), "SpeedSwc", str(override))

    def test_component_real_export_writes_default_path(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Unmocked end-to-end: the ARXML lands at the dist default and the report is printed."""
        manifest = _write_component_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--component", "SpeedSwc"],
        )

        main()  # must not raise SystemExit

        out_file = tmp_path / "dist" / "components" / "SpeedSwc.arxml"
        assert out_file.is_file()
        captured = capsys.readouterr().out
        assert "SpeedSwc" in captured
        assert "ok" in captured

    def test_component_unknown_swc_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _write_component_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--component", "NoSuchSwc"],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "Error:" in err
        assert "NoSuchSwc" in err

    def test_component_ambiguous_swc_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Two SWC files sharing one `name` exit non-zero cleanly, not with a traceback."""
        manifest = _write_component_project(tmp_path)
        dump_yaml(tmp_path / "model" / "swc" / "chassis" / "SpeedSwcCopy.yaml", {"name": "SpeedSwc"})
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--component", "SpeedSwc"],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "Error:" in err
        assert "SpeedSwc" in err

    def test_component_and_all_components_mutually_exclusive(self, tmp_path: Path, monkeypatch) -> None:
        """argparse rejects the combination itself (usage error, exit 2)."""
        manifest = _write_component_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "generate",
                "arxml",
                "--project",
                str(manifest),
                "--component",
                "SpeedSwc",
                "--all-components",
            ],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 2

    def test_component_with_non_arxml_format_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _write_component_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "diagrams", "--project", str(manifest), "--component", "SpeedSwc"],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "arxml" in capsys.readouterr().err


class TestCliGenerateAllComponents:
    def test_all_components_calls_batch_export(self, tmp_path: Path, monkeypatch) -> None:
        manifest = _write_component_project(tmp_path)
        out_dir = tmp_path / "components_out"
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

        with patch("swcraft_tools.cli.build_commands.export_all_components", return_value=[]) as mock_batch:
            main()  # must not raise SystemExit

        mock_batch.assert_called_once()
        assert mock_batch.call_args[0] == (str(tmp_path / "model"), str(out_dir))

    def test_all_components_requires_output_dir(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _write_component_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--all-components"],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "--output-dir" in capsys.readouterr().err

    def test_output_without_component_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """``--output`` only makes sense for a single-component export."""
        manifest = _write_component_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "generate", "arxml", "--project", str(manifest), "--output", str(tmp_path / "x.arxml")],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "--output requires --component" in capsys.readouterr().err

    def test_output_dir_without_all_components_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """``--output-dir`` only makes sense for the batch export."""
        manifest = _write_component_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "generate",
                "arxml",
                "--project",
                str(manifest),
                "--component",
                "SpeedSwc",
                "--output-dir",
                str(tmp_path / "out"),
            ],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "--output-dir requires --all-components" in capsys.readouterr().err

    def test_all_components_real_batch_writes_files_and_summary(self, tmp_path: Path, monkeypatch) -> None:
        manifest = _write_component_project(tmp_path)
        out_dir = tmp_path / "components_out"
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

        main()  # must not raise SystemExit

        assert (out_dir / "SpeedSwc.arxml").is_file()
        assert (out_dir / "export-summary.json").is_file()

    def test_all_components_exits_nonzero_when_any_swc_fails(self, tmp_path: Path, monkeypatch) -> None:
        """A per-SWC failure never aborts the batch, but the exit code signals it for CI."""
        manifest = _write_component_project(tmp_path)
        dump_yaml(
            tmp_path / "model" / "swc" / "body" / "BrokenSwc.yaml",
            {
                "name": "BrokenSwc",
                "ports": [{"name": "pGone", "direction": "provide", "interface": "IUndeclared"}],
            },
        )
        out_dir = tmp_path / "components_out"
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

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert (out_dir / "SpeedSwc.arxml").is_file()
        assert not (out_dir / "BrokenSwc.arxml").exists()
        summary = json.loads((out_dir / "export-summary.json").read_text(encoding="utf-8"))
        assert {e["swc"]: e["status"] for e in summary} == {"BrokenSwc": "failed", "SpeedSwc": "ok"}


class TestCliImportComponent:
    def test_import_component_success(self, tmp_path: Path, monkeypatch, capsys) -> None:
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()  # drop init output
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--source", str(arxml), "--project", str(target_manifest)],
        )

        main()  # must not raise SystemExit

        target_model = tmp_path / "target" / "model"
        assert (target_model / "swc" / "components" / "SpeedSwc.yaml").is_file()
        assert (target_model / "interfaces" / "ISpeed.yaml").is_file()
        assert (model_element_path(target_model, "float32", kind="value_type")).is_file()
        out = capsys.readouterr().out
        assert "SpeedSwc" in out
        assert "created" in out

    def test_import_component_dry_run_writes_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--dry-run",
            ],
        )

        main()  # must not raise SystemExit

        # Stated against the exact scaffold rather than by skipping `hardware/`:
        # a stray write there is a write too.
        assert _written_element_files(tmp_path / "target" / "model") == _SCAFFOLDED_ELEMENT_FILES
        assert "DRY RUN" in capsys.readouterr().out

    def _report_run(self, tmp_path: Path, monkeypatch, capsys, report: Path, *extra: str) -> str:
        """``import component --dry-run --report <report>`` over the SpeedSwc export; its stdout."""
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--report",
                str(report),
                *extra,
            ],
        )
        main()  # must not raise SystemExit
        return capsys.readouterr().out

    @pytest.mark.parametrize("name", ["report.md", "REPORT.MD"])
    def test_a_markdown_report_path_gets_the_markdown_form(
        self, tmp_path: Path, monkeypatch, capsys, name: str
    ) -> None:
        report = tmp_path / name
        out = self._report_run(tmp_path, monkeypatch, capsys, report, "--dry-run")
        markdown = report.read_bytes().decode("utf-8")
        assert markdown.startswith("# Component import report\\: ")
        assert "\n\n(DRY RUN -- no files were written)\n\n**SWC SpeedSwc\\: created**\n" in markdown
        assert "\n## CREATED 1 interface(s)\n\n- ISpeed\n" in markdown
        assert "\r" not in markdown and markdown.endswith("\n")
        assert out.startswith("Component import report: ")
        assert "SWC SpeedSwc: created\n" in out
        assert "#" not in out and "**" not in out

    def test_any_other_report_path_gets_the_printed_text_as_before(self, tmp_path: Path, monkeypatch, capsys) -> None:
        report = tmp_path / "report.txt"
        out = self._report_run(tmp_path, monkeypatch, capsys, report, "--dry-run")
        assert report.read_text(encoding="utf-8") == out.removesuffix("\n")

    def test_an_applied_run_writes_the_markdown_of_what_it_wrote(self, tmp_path: Path, monkeypatch, capsys) -> None:
        report = tmp_path / "report.md"
        self._report_run(tmp_path, monkeypatch, capsys, report)
        markdown = report.read_text(encoding="utf-8")
        assert "DRY RUN" not in markdown
        assert "\n## WROTE " in markdown

    def test_a_refused_run_writes_no_report_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        dump_yaml(tmp_path / "target" / "model" / "swc" / "body" / "SpeedSwc.yaml", _DIVERGENT_SPEED_SWC)
        report = tmp_path / "report.md"
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--dry-run",
                "--report",
                str(report),
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 3
        assert not report.exists()

    def test_an_applied_update_writes_the_markdown_of_the_update(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """``--update --report r.md`` over a divergent target: the CLI's own file carries the update."""
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        divergent_file = tmp_path / "target" / "model" / "swc" / "body" / "SpeedSwc.yaml"
        dump_yaml(divergent_file, _DIVERGENT_SPEED_SWC)
        divergent_bytes = divergent_file.read_bytes()
        report = tmp_path / "r.md"
        capsys.readouterr()
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--update",
                "--report",
                str(report),
            ],
        )

        main()  # must not raise SystemExit

        markdown = report.read_bytes().decode("utf-8")
        assert markdown.startswith("# Component import report\\: ")
        assert "\n**SWC SpeedSwc\\: updated**\n" in markdown
        assert "DRY RUN" not in markdown
        # The diff preview is a fenced block, verbatim, not Markdown.
        assert "\n```" in markdown
        assert "\r" not in markdown and markdown.endswith("\n")
        assert divergent_file.read_bytes() != divergent_bytes

    def _component_argv(self, arxml: Path, manifest: Path, report: Path, *extra: str) -> list[str]:
        return [
            "swcraft",
            "import",
            "component",
            "--source",
            str(arxml),
            "--project",
            str(manifest),
            "--report",
            str(report),
            *extra,
        ]

    @pytest.mark.parametrize(("name", "renderer"), [("report.txt", "render"), ("report.md", "render_markdown")])
    def test_a_report_that_cannot_be_rendered_after_the_apply_says_the_import_was_applied(
        self, tmp_path: Path, monkeypatch, capsys, name: str, renderer: str
    ) -> None:
        from swcraft_tools.component_exchange.report import ComponentImportReport

        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()
        report = tmp_path / name

        def render(self: Any) -> str:
            raise ValueError("injected render failure")

        monkeypatch.setattr(ComponentImportReport, renderer, render)
        monkeypatch.setattr("sys.argv", self._component_argv(arxml, target_manifest, report))
        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        out, err = capsys.readouterr()
        assert out == ""
        assert err == "Error: the import was applied, but its report could not be rendered (injected render failure).\n"
        assert "Traceback" not in err
        assert (tmp_path / "target" / "model" / "swc" / "components" / "SpeedSwc.yaml").is_file()
        assert not report.exists()

    @pytest.mark.parametrize("dry_run", [False, True], ids=["applied", "dry"])
    @pytest.mark.parametrize("name", ["report.txt", "report.md"])
    def test_a_report_that_cannot_be_written_after_the_run_says_the_run_completed(
        self, tmp_path: Path, monkeypatch, capsys, name: str, dry_run: bool
    ) -> None:
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()
        report = tmp_path / name
        real_write_text = Path.write_text

        def write_text(self: Path, *args: Any, **kwargs: Any) -> int:
            # The report is written to a new sibling of PATH, then renamed onto it.
            if self.parent == report.parent and self.name.startswith(f"{report.name}."):
                raise OSError(28, "No space left on device")
            return real_write_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", write_text)
        argv = self._component_argv(arxml, target_manifest, report, *(["--dry-run"] if dry_run else []))
        monkeypatch.setattr("sys.argv", argv)
        with pytest.raises(SystemExit) as exc_info:
            main()
        monkeypatch.undo()

        assert exc_info.value.code == 1
        out, err = capsys.readouterr()
        assert out.startswith("Component import report: ")
        done = "the dry run completed" if dry_run else "the import was applied"
        assert err == (
            f"Error: {done} and its report printed, but --report {report} could not be written "
            "(No space left on device).\n"
        )
        written = (tmp_path / "target" / "model" / "swc" / "components" / "SpeedSwc.yaml").is_file()
        assert written is not dry_run
        assert not report.exists()

    def test_a_report_directory_that_does_not_exist_is_refused_before_anything_is_written(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()
        report = tmp_path / "absent" / "report.md"
        monkeypatch.setattr("sys.argv", self._component_argv(arxml, target_manifest, report))
        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert capsys.readouterr().err == f"Error: --report {report}: the directory {report.parent} does not exist.\n"
        assert _written_element_files(tmp_path / "target" / "model") == _SCAFFOLDED_ELEMENT_FILES

    def test_import_component_divergent_swc_without_update_exits_nonzero(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """An unresolved SWC-name conflict without --update exits non-zero, nothing written (all-or-nothing)."""
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        target_model = tmp_path / "target" / "model"
        divergent_file = target_model / "swc" / "body" / "SpeedSwc.yaml"
        dump_yaml(divergent_file, _DIVERGENT_SPEED_SWC)
        divergent_bytes = divergent_file.read_bytes()
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--source", str(arxml), "--project", str(target_manifest)],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        # The one refusal `--update` resolves exits 3 (`cli.UPDATE_RESOLVES_EXIT`).
        assert exc_info.value.code == 3
        err = capsys.readouterr().err
        assert "Error:" in err
        assert "SpeedSwc" in err
        assert divergent_file.read_bytes() == divergent_bytes
        assert list((target_model / "data_types").rglob("*.yaml")) == []
        assert list((target_model / "interfaces").glob("*.yaml")) == []

    def test_import_component_update_replaces_divergent_swc(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """--update exits 0, replacing the exact existing file (not a re-derived path); the report carries the diff."""
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()
        target_model = tmp_path / "target" / "model"
        divergent_file = target_model / "swc" / "body" / "SpeedSwc.yaml"
        dump_yaml(divergent_file, _DIVERGENT_SPEED_SWC)
        divergent_bytes = divergent_file.read_bytes()
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--update",
            ],
        )

        main()  # must not raise SystemExit

        assert divergent_file.read_bytes() != divergent_bytes
        assert not (target_model / "swc" / "components" / "SpeedSwc.yaml").exists()
        out = capsys.readouterr().out
        assert "updated" in out
        assert "diff preview" in out

    def test_import_component_shared_conflict_exits_nonzero_even_with_update(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A divergent shared data type always rejects: --update never touches shared definitions.

        The divergent definition is the base type `float32_base`: a base type named `float32`
        would be another layer's element, a legal pair and no conflict.
        """
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        write_model_element(
            tmp_path / "target" / "model",
            {"name": "float32_base", "kind": "base_type", "size": 16, "encoding": "NONE"},
        )
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--update",
            ],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "Error:" in err
        assert "float32_base" in err

    def test_import_component_malformed_shape_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A whole-model export (2 SWCs) supplied as a component export is rejected before any write."""
        _write_component_project(tmp_path / "source")
        dump_yaml(
            tmp_path / "source" / "model" / "swc" / "body" / "OtherSwc.yaml",
            {
                "name": "OtherSwc",
                "type": "application",
                "ports": [{"name": "rSpeed", "direction": "require", "interface": "ISpeed"}],
                "handle_termination_and_restart": "no_support",
            },
        )
        whole_model = tmp_path / "whole_model.arxml"
        generate_arxml(str(tmp_path / "source" / "model"), str(whole_model))
        target_manifest = _init_target_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--source", str(whole_model), "--project", str(target_manifest)],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "Error:" in err
        assert "exactly one SWC" in err
        # Stated against the exact scaffold rather than by skipping `hardware/`:
        # a stray write there is a write too.
        assert _written_element_files(tmp_path / "target" / "model") == _SCAFFOLDED_ELEMENT_FILES

    def test_import_component_ambiguous_target_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Two target-project files sharing one name abort the import, even a name unrelated to it."""
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        dt_dir = tmp_path / "target" / "model" / "data_types" / "base"
        dump_yaml(dt_dir / "DupA.yaml", {"name": "Dup_T", "kind": "base_type", "size": 8, "encoding": "NONE"})
        dump_yaml(dt_dir / "DupB.yaml", {"name": "Dup_T", "kind": "base_type", "size": 16, "encoding": "NONE"})
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--source", str(arxml), "--project", str(target_manifest)],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "Error:" in err
        assert "Dup_T" in err
        # The CLI prints the exception on its own stderr, so it keeps each file's full path.
        assert str(dt_dir / "DupA.yaml") in err and str(dt_dir / "DupB.yaml") in err, err
        assert not (tmp_path / "target" / "model" / "swc" / "components" / "SpeedSwc.yaml").exists()

    def test_import_component_missing_source_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        target_manifest = _init_target_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--project", str(target_manifest)],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "--source" in capsys.readouterr().err

    def test_import_component_with_an_unknown_sd_in_the_swcraft_group_exits_nonzero(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The marker group is the writer's own only as a whole: an unknown SD in it aborts the import."""
        arxml = _export_speed_swc(tmp_path)
        anchor = '<SD GID="DATA-TYPES">'
        text = arxml.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        arxml.write_text(text.replace(anchor, '<SD GID="VENDOR-FLAG">1</SD>' + anchor), encoding="utf-8", newline="\n")
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()  # drop init output
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--source", str(arxml), "--project", str(target_manifest)],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "vendor metadata" in captured.out + captured.err
        assert not (tmp_path / "target" / "model" / "swc" / "components" / "SpeedSwc.yaml").exists()

    def test_import_component_reads_an_export_carrying_both_marker_sds(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """Control: the group written for a component with an access point (`ACCESS-POINTS`, `DATA-TYPES`) imports."""
        _write_component_project(tmp_path / "source")
        source_swc = tmp_path / "source" / "model" / "swc" / "body" / "SpeedSwc.yaml"
        declared = yaml.safe_load(source_swc.read_text(encoding="utf-8"))
        declared["runnables"] = [
            {"name": "SpeedRun", "min_start_interval": 0.01, "writes": [{"port": "pSpeed", "element": "speed"}]}
        ]
        dump_yaml(source_swc, declared)
        arxml = tmp_path / "SpeedSwc.arxml"
        export_component(str(tmp_path / "source" / "model"), "SpeedSwc", str(arxml))
        text = arxml.read_text(encoding="utf-8")
        assert '<SD GID="ACCESS-POINTS">' in text
        assert '<SD GID="DATA-TYPES">' in text
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()  # drop init output
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--source", str(arxml), "--project", str(target_manifest)],
        )

        main()  # must not raise SystemExit

        target_swc = tmp_path / "target" / "model" / "swc" / "components" / "SpeedSwc.yaml"
        assert without_uuids(yaml.safe_load(target_swc.read_text(encoding="utf-8"))["runnables"][0]["writes"]) == [
            {"port": "pSpeed", "element": "speed"}
        ]
        assert "created" in capsys.readouterr().out

    def test_import_component_with_text_inside_the_swcraft_group_exits_nonzero(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """Character data beside the marker is content the exporter did not write: the import aborts."""
        arxml = _export_speed_swc(tmp_path)
        anchor = '<SDG GID="SWCRAFT">'
        text = arxml.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        arxml.write_text(text.replace(anchor, anchor + "payload"), encoding="utf-8", newline="\n")
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()  # drop init output
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--source", str(arxml), "--project", str(target_manifest)],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "vendor metadata" in captured.out + captured.err
        assert not (tmp_path / "target" / "model" / "swc" / "components" / "SpeedSwc.yaml").exists()

    def test_import_component_with_a_second_admin_data_beside_the_marker_exits_nonzero(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A second `ADMIN-DATA` beside the marker's is reported, so the import aborts."""
        arxml = _export_speed_swc(tmp_path)
        anchor = "</ADMIN-DATA>"
        text = arxml.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        arxml.write_text(
            text.replace(
                anchor, anchor + '<ADMIN-DATA><SDGS><SDG GID="VENDOR"><SD GID="X">1</SD></SDG></SDGS></ADMIN-DATA>'
            ),
            encoding="utf-8",
            newline="\n",
        )
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()  # drop init output
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--source", str(arxml), "--project", str(target_manifest)],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "<second ADMIN-DATA>, VENDOR" in captured.out + captured.err
        assert not (tmp_path / "target" / "model" / "swc" / "components" / "SpeedSwc.yaml").exists()

    def test_import_component_with_an_admin_data_outside_the_autosar_namespace_exits_nonzero(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """An `ADMIN-DATA` outside the AUTOSAR namespace beside the marker is reported, not walked: abort."""
        arxml = _export_speed_swc(tmp_path)
        anchor = "</ADMIN-DATA>"
        text = arxml.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        arxml.write_text(
            text.replace(
                anchor,
                anchor + '<ADMIN-DATA xmlns=""><SDGS><SDG GID="VENDOR"><SD GID="X">1</SD></SDG></SDGS></ADMIN-DATA>',
            ),
            encoding="utf-8",
            newline="\n",
        )
        target_manifest = _init_target_project(tmp_path)
        capsys.readouterr()  # drop init output
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--source", str(arxml), "--project", str(target_manifest)],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "element ADMIN-DATA outside the AUTOSAR namespace (no namespace)" in captured.out + captured.err
        assert not (tmp_path / "target" / "model" / "swc" / "components" / "SpeedSwc.yaml").exists()

    def test_import_component_report_flag_writes_rendered_text(self, tmp_path: Path, monkeypatch) -> None:
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        report_path = tmp_path / "import-report.txt"
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--report",
                str(report_path),
            ],
        )

        main()  # must not raise SystemExit

        assert report_path.is_file()
        text = report_path.read_text(encoding="utf-8")
        assert "SpeedSwc" in text
        assert "created" in text

    def test_import_component_report_not_written_on_failure(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A failed import writes no ``--report`` file: the report is a success artifact."""
        target_manifest = _init_target_project(tmp_path)
        garbage = tmp_path / "garbage.arxml"
        garbage.write_text("not arxml at all", encoding="utf-8")
        report_path = tmp_path / "import-report.txt"
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(garbage),
                "--project",
                str(target_manifest),
                "--report",
                str(report_path),
            ],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert not report_path.exists()
        assert "Error" in capsys.readouterr().err

    def test_import_component_rejects_rhapsody_only_flags(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """--packages/--force belong to `import model`; on `import component` they are refused, not ignored."""
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--packages",
                "P1",
            ],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "import model" in capsys.readouterr().err

    def test_import_component_rejects_the_replace_flag_without_update(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """`--replace-access-lists` without `--update` decides nothing, so it is refused, not ignored."""
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--replace-access-lists",
            ],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "--replace-access-lists applies only with --update" in capsys.readouterr().err

    def test_import_rhapsody_rejects_the_replace_flag(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A component-only flag on `import model` is refused, never ignored."""
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "model",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--replace-access-lists",
            ],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "--replace-access-lists applies only to 'import component'" in capsys.readouterr().err

    def test_the_replace_flag_reaches_the_import_and_the_regime_is_reported(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """`--update --replace-access-lists` end to end: the list is replaced and stdout names the deciding signal."""
        source_manifest = _write_component_project(tmp_path / "source")
        source_swc = tmp_path / "source" / "model" / "swc" / "body" / "SpeedSwc.yaml"
        declared = yaml.safe_load(source_swc.read_text(encoding="utf-8"))
        declared["runnables"] = [{"name": "SpeedRun", "min_start_interval": 0.01}]
        dump_yaml(source_swc, declared)
        arxml = tmp_path / "SpeedSwc.arxml"
        export_component(str(tmp_path / "source" / "model"), "SpeedSwc", str(arxml))
        assert "ACCESS-POINTS" not in arxml.read_text(encoding="utf-8"), "the export must carry no access marker"
        assert source_manifest.is_file()

        target_manifest = _init_target_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "component", "--source", str(arxml), "--project", str(target_manifest)],
        )
        main()
        target_swc = tmp_path / "target" / "model" / "swc" / "components" / "SpeedSwc.yaml"
        diverged = yaml.safe_load(target_swc.read_text(encoding="utf-8"))
        diverged["runnables"][0]["min_start_interval"] = 0.02
        diverged["runnables"][0]["writes"] = [{"port": "pSpeed", "element": "speed"}]
        dump_yaml(target_swc, diverged)
        capsys.readouterr()

        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--update",
                "--replace-access-lists",
            ],
        )
        main()

        out = capsys.readouterr().out
        assert "ACCESS LISTS regime: replace-flag" in out
        assert yaml.safe_load(target_swc.read_text(encoding="utf-8"))["runnables"][0].get("writes") is None

    def test_import_rhapsody_rejects_update_flag(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """--update belongs to `import component` only."""
        arxml = _export_speed_swc(tmp_path)
        target_manifest = _init_target_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "model",
                "--source",
                str(arxml),
                "--project",
                str(target_manifest),
                "--update",
            ],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "import component" in capsys.readouterr().err


class TestTheExportRouteNamesNoTemporaryTreeOnTheTerminal:
    """A writer refusal through a component export names the layer directory, on the terminal too.

    The export's temporary directory is deleted before the refusal is printed, so a full path
    would name nothing the user can open.
    """

    _REFUSAL = "Base type(s) ['float32_base'] in data_types/base/ declare no native_declaration"

    def _without_native_declaration(self, tmp_path: Path) -> Path:
        manifest = _write_component_project(tmp_path)
        base_type = {"name": "float32_base", "kind": "base_type", "size": 32, "encoding": "IEEE754"}
        dump_yaml(model_element_path(tmp_path / "model", "float32_base", kind="base_type"), base_type)
        return manifest

    def test_the_single_export_prints_the_layer_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = self._without_native_declaration(tmp_path)
        monkeypatch.setattr(
            "sys.argv", ["swcraft", "generate", "arxml", "--project", str(manifest), "--component", "SpeedSwc"]
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        terminal = captured.out + captured.err
        assert "swcraft-component-export" not in terminal, terminal
        assert f"Error: {self._REFUSAL}" in captured.err, terminal
        assert not (tmp_path / "dist" / "components" / "SpeedSwc.arxml").exists()

    def test_the_batch_export_prints_the_layer_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = self._without_native_declaration(tmp_path)
        out_dir = tmp_path / "components_out"
        argv = ["swcraft", "generate", "arxml", "--project", str(manifest), "--all-components"]
        monkeypatch.setattr("sys.argv", [*argv, "--output-dir", str(out_dir)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        terminal = captured.out + captured.err
        assert "swcraft-component-export" not in terminal, terminal
        assert f"ERROR {self._REFUSAL}" in captured.out, terminal
