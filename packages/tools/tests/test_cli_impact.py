"""The `swcraft impact` command, its depth and its formats (`cli/read_commands.py`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cli_projects import write_application_swc, write_query_project
from model_files import write_project_manifest
from swcraft_tools.cli import main, project_args
from swcraft_tools.guide_reference import cli as guide_reference_cli


class TestCliImpact:
    """swcraft impact — transitive dependents of one named element, always in the working tree."""

    def test_cli_impact_requires_project(self, monkeypatch) -> None:
        """swcraft impact with no --project -> SystemExit(1)."""
        monkeypatch.setattr("sys.argv", ["swcraft", "impact", "SomeName"])

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    def test_cli_impact_known_element_on_example_model(self, monkeypatch, capsys) -> None:
        """swcraft impact --project P float32 reports IExample as a dependent."""
        repo_root = Path(__file__).resolve().parents[3]
        manifest = repo_root / "examples" / "basic" / "swcraft.yaml"
        if not manifest.exists():
            pytest.skip("examples/basic/swcraft.yaml not present")

        monkeypatch.setattr("sys.argv", ["swcraft", "impact", "--project", str(manifest), "float32"])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "IExample" in out

    def test_cli_impact_no_match_prints_not_found_message(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A name matching no layer prints a clear message, not an error, exit 0."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")

        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "impact", "--project", str(manifest), "NoSuchElement"],
        )

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "NoSuchElement" in out
        assert "not found" in out.lower()

    def test_cli_impact_duplicate_identity_key_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A duplicate identity key from impact_of() is caught at the cmd_impact boundary."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        (model_root / "swc" / "SwcOne_dup.yaml").write_text(
            (model_root / "swc" / "SwcOne.yaml").read_text(encoding="utf-8"), encoding="utf-8"
        )

        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "impact", "--project", str(manifest), "SwcOne"],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        err = capsys.readouterr().err
        assert "duplicate key" in err
        assert "SwcOne" in err

    def test_cli_impact_malformed_yaml_exits_nonzero_not_traceback(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Malformed YAML in the working tree is caught at the cmd_impact boundary."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        (model_root / "swc" / "SwcOne.yaml").write_text("name: [unclosed\n", encoding="utf-8")

        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "impact", "--project", str(manifest), "SwcOne"],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        err = capsys.readouterr().err
        assert "Error:" in err


class TestCliImpactDepthAndFormat:
    """``swcraft impact --depth N`` and ``--format text|json``.

    Each claim against an oracle that is not ``cmd_impact``: the default output is
    ``format_impact``'s bytes alone; a bounded text report is the MCP ``impact_of`` tool's
    ``full`` composition (its own byte comparison is in
    ``packages/mcp/mcp_tests/test_diff_impact_tools.py``, since this suite cannot import the
    server); the JSON form is ``swcraft query --dependents``' stdout; a depth below 1 is
    argparse's usage error, exit 2, which is why ``impact`` stays in ``ALWAYS_EXITS_ZERO``.

    Does not reach: the asymmetry ``query --dependents X --depth 0`` exits 1 and
    ``impact X --depth 0`` exits 2 is asserted as two facts, not reconciled.
    """

    def _run(self, argv: list[str], monkeypatch, capsys) -> str:
        monkeypatch.setattr("sys.argv", ["swcraft", *argv])
        main()
        return capsys.readouterr().out

    def test_the_default_output_carries_no_footer_and_is_the_text_format(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The default is ``format_impact``'s bytes alone.

        The byte comparisons with the renderer and with the MCP tool live in ``test_impact.py``
        and ``packages/mcp/mcp_tests/test_diff_impact_tools.py``: this module does not import the
        snapshot adapter.
        """
        manifest = write_query_project(tmp_path)
        default = self._run(["impact", "float32", "--project", str(manifest)], monkeypatch, capsys)
        text = self._run(["impact", "float32", "--project", str(manifest), "--format", "text"], monkeypatch, capsys)
        # The start is a base type.
        assert default.startswith("Impact of 'float32':\n\nbase_type:\n")
        assert default.endswith("\n") and not default.endswith("\n\n")
        lines = default.splitlines()
        assert not any(line.startswith("(") for line in lines), "a scope footer on the default report"
        assert lines[-1].startswith("  "), "the report must end on a row, not on a footer"
        # A depth past the graph saturates. Each walk orders rows and details its own way,
        # so the elements are compared as a set of lines stripped of their parenthesis.
        bounded = self._run(["impact", "float32", "--project", str(manifest), "--depth", "99"], monkeypatch, capsys)
        report, _, footer = bounded.rpartition("\n\n")
        assert footer == "(depth: 99)\n"
        assert sorted(line.split(" (", 1)[0] for line in report.splitlines()) == sorted(
            line.split(" (", 1)[0] for line in lines
        )
        assert text == default

    def test_a_bounded_text_report_is_the_report_a_blank_line_and_the_footer(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The MCP ``full`` composition; the tool's own bytes are compared in ``mcp_server``."""
        manifest = write_query_project(tmp_path)
        bounded = self._run(["impact", "float32", "--project", str(manifest), "--depth", "1"], monkeypatch, capsys)
        transitive = self._run(["impact", "float32", "--project", str(manifest)], monkeypatch, capsys)

        report, _, footer = bounded.rpartition("\n\n")
        assert footer == "(depth: 1)\n"
        assert report.startswith("Impact of 'float32':")
        assert bounded != transitive, "the fixture must reach something at hop two, or depth 1 bounds nothing"
        assert set(report.splitlines()) < set(transitive.splitlines())

    @pytest.mark.parametrize("depth", [None, "1", "2"])
    def test_the_json_form_is_query_dependents_json(
        self, depth: str | None, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_query_project(tmp_path)
        bound = [] if depth is None else ["--depth", depth]
        reported = self._run(
            ["impact", "float32", "--project", str(manifest), "--format", "json", *bound], monkeypatch, capsys
        )
        queried = self._run(
            ["query", "--dependents", "float32", "--project", str(manifest), "--format", "json", *bound],
            monkeypatch,
            capsys,
        )
        assert reported == queried
        document = json.loads(reported)
        assert document["schemaVersion"] == 3  # QUERY_SCHEMA_VERSION
        assert document["direction"] == "dependents"
        assert document["depth"] == (None if depth is None else int(depth))
        assert document["matched"]

    def test_a_name_no_layer_carries_is_the_walk_document_in_json(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_query_project(tmp_path)
        out = self._run(
            ["impact", "NoSuchElement", "--project", str(manifest), "--format", "json"], monkeypatch, capsys
        )
        document = json.loads(out)
        assert document == {
            "schemaVersion": 3,
            "name": "NoSuchElement",
            "direction": "dependents",
            "depth": None,
            "matched": {},
        }

    def test_a_name_no_layer_carries_is_the_unchanged_sentence_in_text(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_query_project(tmp_path)
        out = self._run(["impact", "NoSuchElement", "--project", str(manifest)], monkeypatch, capsys)
        assert out == "Element 'NoSuchElement' not found in any layer.\n"

    def test_a_name_no_layer_carries_keeps_the_depth_footer_in_text(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The MCP tool's composition, not-found included: the sentence, a blank line, the footer."""
        manifest = write_query_project(tmp_path)
        out = self._run(["impact", "NoSuchElement", "--project", str(manifest), "--depth", "1"], monkeypatch, capsys)
        assert out == "Element 'NoSuchElement' not found in any layer.\n\n(depth: 1)\n"

    def test_a_name_no_layer_carries_echoes_the_depth_in_json(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_query_project(tmp_path)
        out = self._run(
            ["impact", "NoSuchElement", "--project", str(manifest), "--format", "json", "--depth", "2"],
            monkeypatch,
            capsys,
        )
        assert json.loads(out) == {
            "schemaVersion": 3,
            "name": "NoSuchElement",
            "direction": "dependents",
            "depth": 2,
            "matched": {},
        }

    def test_the_json_form_on_an_unreadable_project_exits_one_with_nothing_on_stdout(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        (model_root / "swc" / "SwcOne.yaml").write_text("name: [unclosed\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "impact", "SwcOne", "--project", str(manifest), "--format", "json"])
        with pytest.raises(SystemExit) as exc_info:
            main()
        captured = capsys.readouterr()
        assert exc_info.value.code == 1
        assert captured.out == ""
        assert "Error:" in captured.err

    @pytest.mark.parametrize("depth", ["0", "-1", "x", "1.5", "+3", " 3 ", "1_0", "\u0663", ""])
    def test_a_depth_that_is_not_a_positive_whole_number_is_a_usage_error(
        self, depth: str, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_query_project(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "impact", "float32", "--project", str(manifest), "--depth", depth])
        with pytest.raises(SystemExit) as exc_info:
            main()
        captured = capsys.readouterr()
        assert exc_info.value.code == 2
        assert captured.out == ""
        assert "--depth" in captured.err

    def test_the_asymmetry_with_query_depth_zero_is_stated_not_reconciled(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_query_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv", ["swcraft", "query", "--dependents", "float32", "--depth", "0", "--project", str(manifest)]
        )
        with pytest.raises(SystemExit) as exc_info:
            main()
        queried = capsys.readouterr()
        assert exc_info.value.code == 1
        assert queried.out == ""
        assert "depth must be at least 1" in queried.err, "query refuses in its own sentence, not argparse's usage"
        assert "usage:" not in queried.err

        monkeypatch.setattr("sys.argv", ["swcraft", "impact", "float32", "--depth", "0", "--project", str(manifest)])
        with pytest.raises(SystemExit) as exc_info:
            main()
        reported = capsys.readouterr()
        assert exc_info.value.code == 2
        assert reported.out == ""
        assert "usage:" in reported.err and "expected a whole number of at least 1" in reported.err

    def test_an_unknown_format_is_a_usage_error(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_query_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv", ["swcraft", "impact", "float32", "--project", str(manifest), "--format", "yaml"]
        )
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 2
        assert capsys.readouterr().out == ""

    def test_impact_stays_a_read_only_command_that_always_exits_zero(self) -> None:
        assert "impact" in guide_reference_cli.ALWAYS_EXITS_ZERO
        assert "impact" in project_args._PIN_ADVISORY_COMMANDS
        assert "impact" not in guide_reference_cli.REFUSES_AN_UNANSWERABLE_REQUEST
