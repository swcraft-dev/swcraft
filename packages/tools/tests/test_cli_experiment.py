"""The `swcraft experiment` command and its exit contract (`cli/experiment_command.py`)."""

from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest
import yaml
from cli_projects import run_clean_outputs, write_pinned_project
from engine_model import assign_uuids
from swcraft_tools._version import __version__
from swcraft_tools.cli import main, project_args
from swcraft_tools.cli.dispatch import build_parser
from swcraft_tools.guide_reference import cli as guide_reference_cli
from swcraft_tools.validator import check_cross_layer_consistency

# swcraft experiment allocation -- the allocation experiment's command and its exit contract


def _experiment_run(argv: list[str], monkeypatch, capsys) -> tuple[int, str, str]:
    """Run ``swcraft experiment ...`` in process: ``(exit code, stdout, stderr)``, 0 when it returned."""
    monkeypatch.setattr("sys.argv", ["swcraft", "experiment", *argv])
    try:
        main()
        code = 0
    except SystemExit as exc:
        code = int(exc.code or 0)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _experiment_project(tmp_path: Path, model=None, **experiment: Any) -> tuple[Path, Path]:
    from carma_models import three_cores, write_project

    return write_project(three_cores() if model is None else model, tmp_path, **experiment)


def _experiment_argv(manifest: Path, file: Path | None, *extra: str) -> list[str]:
    """``allocation --project MANIFEST [--config FILE]``: *file* ``None`` runs the defaults."""
    config = [] if file is None else ["--config", str(file)]
    return ["allocation", "--project", str(manifest), *config, *extra]


def _experiments_dir(tmp_path: Path) -> Path:
    return tmp_path / "dist" / "experiments"


class TestExperimentCommand:
    """The exit contract: 0 on a run, 1 on every refusal or failure, writing nothing then.

    The pin mismatch is ``_WRITING_INVOCATIONS``' ``experiment`` entry.
    """

    def test_a_run_prints_the_summary_and_writes_the_two_files(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from swcraft_tools.allocation import REPORT_SECTIONS, RESULT_SCHEMA_VERSION

        manifest, file = _experiment_project(tmp_path)
        code, out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 0, err
        directory = _experiments_dir(tmp_path) / "relieve"
        report = (directory / "report.md").read_text(encoding="utf-8")
        document = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        summary = out.splitlines()[0]
        assert summary == (
            "Experiment 'relieve': inter-partition volume 1200 bytes x Hz now; N = 1: 800 (optimal); "
            "N = 2: 400 (optimal); N = 3: 0 (optimal); 3 candidates at N = 3."
        )
        assert f"Generated report: {directory / 'report.md'}" in out
        assert f"Generated result: {directory / 'result.json'}" in out
        assert document["schemaVersion"] == RESULT_SCHEMA_VERSION == 1
        assert document["summary"] == summary
        # The report opens with the summary line.
        assert report.splitlines()[2] == summary
        headings = [line[3:] for line in report.splitlines() if line.startswith("## ")]
        assert headings == list(REPORT_SECTIONS)
        assert not (tmp_path / "views").exists()

    def test_the_two_files_are_one_content(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """``report.md`` with its links reduced to names is ``result.json`` rendered; every link target exists."""
        from swcraft_tools.allocation import render_markdown

        manifest, file = _experiment_project(tmp_path)
        assert _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)[0] == 0
        directory = _experiments_dir(tmp_path) / "relieve"
        document = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        report = (directory / "report.md").read_text(encoding="utf-8")
        link = re.compile(r"\[([^\]\[]+)\]\(([^)\s]+)\)")
        assert link.sub(lambda match: match.group(1), report) == render_markdown(document)
        targets = {target for _name, target in link.findall(report)}
        assert targets, "the report links no name, so the second half proves nothing"
        model_root = (tmp_path / "model").resolve()
        for target in targets:
            resolved = (directory / urllib.parse.unquote(target)).resolve()
            assert resolved.is_file() and resolved.is_relative_to(model_root), target

    def test_every_figure_is_an_integer_or_a_rational_never_a_float(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = _experiment_project(tmp_path, tolerance=0.25)
        assert _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)[0] == 0
        document = json.loads((_experiments_dir(tmp_path) / "relieve" / "result.json").read_text(encoding="utf-8"))

        def floats(value: Any) -> list[float]:
            if isinstance(value, float):
                return [value]
            if isinstance(value, dict):
                return [each for item in value.values() for each in floats(item)]
            if isinstance(value, list):
                return [each for item in value for each in floats(item)]
            return []

        assert floats(document) == []
        assert document["fingerprint"]["parameters"]["search"]["tolerance"] == {"n": 1, "d": 4}
        assert document["currentState"]["loads"][0]["load"] == {"n": 3, "d": 20}

    def test_json_prints_the_result_document(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = _experiment_project(tmp_path)
        code, out, _err = _experiment_run(_experiment_argv(manifest, file, "--format", "json"), monkeypatch, capsys)

        assert code == 0
        written = (_experiments_dir(tmp_path) / "relieve" / "result.json").read_text(encoding="utf-8")
        assert out == written
        assert json.loads(out)["schemaVersion"] == 1

    def test_no_improvement_at_any_n_is_a_successful_run(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from carma_models import THREE_CORES_LAYOUT

        every = [name for names in THREE_CORES_LAYOUT.values() for name in names]
        manifest, file = _experiment_project(tmp_path, locked=every)
        code, out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 0, err
        assert "no improvement at any N" in out.splitlines()[0]
        assert (_experiments_dir(tmp_path) / "relieve" / "report.md").is_file()

    def test_no_free_component_is_a_successful_run(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A runnable without a cost makes its component not free: with none declared, nothing can move."""
        from carma_models import three_cores

        model = three_cores()
        for relative, document in model.files.items():
            if relative.startswith("swc/"):
                for each in document.get("runnables", []):
                    each.pop("wcet", None)
                    each.pop("wcet_type", None)
        manifest, file = _experiment_project(tmp_path, model)
        code, out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 0, err
        assert out.splitlines()[0].endswith("no free component, so nothing can move.")

    def test_a_model_check_model_refuses_is_refused_with_the_count(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from carma_models import three_cores

        model = three_cores()
        # Two runnables of 100us each in a task budgeted 150us: rule:task.runnable-cost-exceeds-task.
        next(doc for doc in model.files.values() if doc.get("name") == "T_P1_10ms")["wcet"] = "150us"
        manifest, file = _experiment_project(tmp_path, model)
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert err.startswith("Error: the model is refused: check-model reports 1 error ")
        assert not _experiments_dir(tmp_path).exists()

    def test_a_model_whose_only_finding_is_a_warning_runs_and_lists_nothing(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A warnings-only model runs: exit 0, the two files, no `WARNING:` line.

        `--warnings-as-errors` is argparse's usage error on this command.
        """
        from carma_models import three_cores

        model = three_cores()
        model.unsatisfied_requirement("REQ_CARMA_UNSATISFIED")  # a warning, and no other finding
        manifest, file = _experiment_project(tmp_path, model)
        assign_uuids(tmp_path / "model")
        verdict = check_cross_layer_consistency(str(tmp_path / "model"))
        assert verdict.consistent is True, verdict.issues
        assert [record.rule for record in verdict.warnings] == ["trace.requirement-unallocated"]
        code, out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 0, err
        assert "WARNING:" not in err and "REQ_CARMA_UNSATISFIED" not in err
        assert out.splitlines()[0].startswith("Experiment 'relieve': ")
        assert (_experiments_dir(tmp_path) / "relieve" / "result.json").is_file()

        code, _out, err = _experiment_run(_experiment_argv(manifest, file, "--warnings-as-errors"), monkeypatch, capsys)

        assert code == 2
        assert "unrecognized arguments: --warnings-as-errors" in err

    def test_a_project_it_cannot_read_is_refused(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = _experiment_project(tmp_path)
        (tmp_path / "model" / "interfaces" / "ISig.yaml").write_text("name: [unclosed\n", encoding="utf-8")
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert err.startswith("Error: ") and "ISig.yaml" in err
        assert not _experiments_dir(tmp_path).exists()

    def test_a_refused_file_names_the_key(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = _experiment_project(tmp_path, max_move=2)
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert "'max_move'" in err and str(tmp_path) not in err
        assert not _experiments_dir(tmp_path).exists()

    def test_an_undeclared_name_is_refused_by_name(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = _experiment_project(tmp_path, locked=["NoSuchComponent"])
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert "'NoSuchComponent'" in err
        assert not _experiments_dir(tmp_path).exists()

    def test_an_absent_experiment_file_is_refused(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, _file = _experiment_project(tmp_path)
        code, _out, err = _experiment_run(
            _experiment_argv(manifest, tmp_path / "experiments" / "absent.yaml"), monkeypatch, capsys
        )

        assert code == 1
        assert err.startswith("Error: the configuration file cannot be read: ") and "absent.yaml" in err
        assert not _experiments_dir(tmp_path).exists()

    def test_the_solver_absent_is_refused_by_name(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = _experiment_project(tmp_path)
        monkeypatch.setitem(sys.modules, "scipy", None)
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert "'scipy'" in err and "scipy>=1.17.1" in err
        assert not _experiments_dir(tmp_path).exists()

    def test_a_solver_that_will_not_load_is_refused_in_one_sentence(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from carma_models import unloadable_solver

        manifest, file = _experiment_project(tmp_path)
        unloadable_solver(monkeypatch, OSError("[WinError 126] The specified module could not be found: 'C:/x/y.pyd'"))
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert err.startswith("Error: the allocation search's solver 'scipy' is installed but its native libraries")
        assert err.count("\n") == 1 and "y.pyd" not in err and "C:" not in err
        assert not _experiments_dir(tmp_path).exists()

    def test_an_experiment_the_solvers_integers_cannot_represent_writes_nothing(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        from carma_models import awkward_periods
        from swcraft_tools.allocation import NOT_REPRESENTABLE

        manifest, file = _experiment_project(tmp_path, awkward_periods(), locked=["RA", "RB"])
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert NOT_REPRESENTABLE in err
        assert not _experiments_dir(tmp_path).exists()

    def test_a_solver_error_status_writes_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from types import SimpleNamespace

        from swcraft_tools import allocation

        failed = SimpleNamespace(status=4, message="(HiGHS Status 13: Solve error)", x=None)
        monkeypatch.setattr(allocation.SearchModel, "solve", lambda _search, _limit: failed)
        manifest, file = _experiment_project(tmp_path)
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert "status 4" in err and "execution failure" in err
        assert not _experiments_dir(tmp_path).exists()

    def test_a_missing_project_flag_is_refused(self, monkeypatch, capsys) -> None:
        code, _out, err = _experiment_run(["allocation"], monkeypatch, capsys)
        assert code == 1
        assert "--project is required" in err

    @pytest.mark.parametrize(
        "argv", [[], ["run"], ["walk"]], ids=["missing KIND", "the retired run as KIND", "unknown KIND"]
    )
    def test_a_usage_error_exits_2_before_the_command_runs(self, monkeypatch, capsys, argv: list[str]) -> None:
        code, _out, _err = _experiment_run(argv, monkeypatch, capsys)
        assert code == 2

    def test_clean_outputs_removes_the_reports_and_leaves_the_experiment_files(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest, file = _experiment_project(tmp_path)
        assert _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)[0] == 0
        assert _experiments_dir(tmp_path).is_dir()

        run_clean_outputs(manifest, monkeypatch, capsys)

        assert not _experiments_dir(tmp_path).exists()
        assert file.is_file()

    def test_a_run_changes_no_model_file_and_leaves_no_scratch_copy(self, tmp_path: Path, monkeypatch, capsys) -> None:
        import tempfile as tempfile_module

        from swcraft_tools import allocation

        manifest, file = _experiment_project(tmp_path)
        model = tmp_path / "model"
        before = {path.relative_to(model).as_posix(): path.read_bytes() for path in model.rglob("*") if path.is_file()}
        made: list[Path] = []
        real_mkdtemp = tempfile_module.mkdtemp

        def recording(*args: Any, **kwargs: Any) -> str:
            directory = real_mkdtemp(*args, **kwargs)
            made.append(Path(directory))
            return directory

        monkeypatch.setattr(allocation.search.tempfile, "mkdtemp", recording)
        assert _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)[0] == 0

        after = {path.relative_to(model).as_posix(): path.read_bytes() for path in model.rglob("*") if path.is_file()}
        assert after == before
        assert made, "the run checked no move set on a copy, so this test proves nothing"
        assert [directory for directory in made if directory.exists()] == []

    def test_a_second_run_replaces_both_files(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = _experiment_project(tmp_path)
        assert _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)[0] == 0
        file.write_text("name: relieve\nsearch:\n  max_moves: 1\n", encoding="utf-8", newline="\n")
        code, out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 0, err
        directory = _experiments_dir(tmp_path) / "relieve"
        document = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        assert document["fingerprint"]["parameters"]["search"]["max_moves"] == 1
        assert [point["n"] for point in document["curve"]] == [1]
        assert (directory / "report.md").read_text(encoding="utf-8").splitlines()[2] == out.splitlines()[0]
        assert sorted(path.name for path in directory.iterdir()) == ["report.md", "result.json"]

    def test_a_failed_write_replaces_neither_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A write that fails part-way leaves the previous run's pair as it was, and no temporary file."""
        manifest, file = _experiment_project(tmp_path)
        assert _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)[0] == 0
        directory = _experiments_dir(tmp_path) / "relieve"
        previous = {path.name: path.read_bytes() for path in directory.iterdir()}
        real_write_text = Path.write_text

        def full_disk(self: Path, *args: Any, **kwargs: Any) -> int:
            if self.name.startswith("report.md.") and self.name.endswith(".partial"):
                raise OSError(28, "No space left on device")
            return real_write_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", full_disk)
        file.write_text("name: relieve\nsearch:\n  max_moves: 1\n", encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1 and "No space left on device" in err
        assert {path.name: path.read_bytes() for path in directory.iterdir()} == previous

    def test_a_stale_partial_file_is_neither_used_nor_fatal(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A ``*.partial`` a killed run left behind is not overwritten, not renamed into place and not an error."""
        manifest, file = _experiment_project(tmp_path)
        directory = _experiments_dir(tmp_path) / "relieve"
        directory.mkdir(parents=True)
        stale = {name: f"stale {name}\n" for name in ("result.json.partial", "report.md.partial")}
        for name, text in stale.items():
            (directory / name).write_text(text, encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 0, err
        assert json.loads((directory / "result.json").read_text(encoding="utf-8"))["fingerprint"]
        assert {name: (directory / name).read_text(encoding="utf-8") for name in stale} == stale
        assert sorted(path.name for path in directory.iterdir()) == sorted(["report.md", "result.json", *stale])

    def test_two_runs_write_under_different_temporary_names(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Each run's temporary names are its own, so concurrent runs never write each other's files."""
        manifest, file = _experiment_project(tmp_path)
        written: list[str] = []
        real_write_text = Path.write_text

        def recording(self: Path, *args: Any, **kwargs: Any) -> int:
            if self.name.endswith(".partial"):
                written.append(self.name)
            return real_write_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", recording)
        for _ in range(2):
            assert _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)[0] == 0

        assert len(written) == 4 and len(set(written)) == 4
        assert sorted(name.split(".partial")[0].rsplit(".", 1)[0] for name in written) == [
            "report.md",
            "report.md",
            "result.json",
            "result.json",
        ]
        directory = _experiments_dir(tmp_path) / "relieve"
        assert sorted(path.name for path in directory.iterdir()) == ["report.md", "result.json"]

    def test_the_pair_gets_the_mode_a_plain_write_gets(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The umask governs both files, never ``mkstemp``'s owner-only ``0o600``.

        Compared with a sibling ``write_text``, so it holds under any umask and on Windows.
        """
        import stat

        manifest, file = _experiment_project(tmp_path)
        assert _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)[0] == 0
        directory = _experiments_dir(tmp_path) / "relieve"
        sibling = directory / "sibling.txt"
        sibling.write_text("x\n", encoding="utf-8", newline="\n")

        expected = stat.S_IMODE(sibling.stat().st_mode)
        assert {name: stat.S_IMODE((directory / name).stat().st_mode) for name in ("result.json", "report.md")} == {
            "result.json": expected,
            "report.md": expected,
        }

    def test_a_file_that_is_not_utf8_is_refused_naming_the_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = _experiment_project(tmp_path)
        file.write_bytes(b"name: relieve\nsearch: \xff\xfe\n")
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert err == f"Error: the configuration file cannot be read: it is not UTF-8 text ({file})\n"
        assert not _experiments_dir(tmp_path).exists()

    def test_the_command_is_neither_pin_advisory_nor_in_a_shared_exit_tuple(self) -> None:
        """It writes, so a pin mismatch refuses it, and it is in no shared exit sentence."""
        assert "experiment" not in project_args._PIN_ADVISORY_COMMANDS
        assert "experiment" not in guide_reference_cli.WRITES_NOTHING
        assert "experiment" not in guide_reference_cli.ALWAYS_EXITS_ZERO
        assert "experiment" not in guide_reference_cli.REFUSES_AN_UNANSWERABLE_REQUEST
        assert "experiment" in guide_reference_cli.REFUSES_A_MODEL_CHECK_MODEL_REFUSES

    # -- the command by kind, the configuration file and the record ------------

    def test_without_a_configuration_the_kind_runs_with_its_defaults(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """No ``--config``: the kind's default name and directory, and the record says "defaults"."""
        from swcraft_tools.allocation import AllocationConfig

        manifest, _file = _experiment_project(tmp_path)
        code, out, err = _experiment_run(_experiment_argv(manifest, None), monkeypatch, capsys)

        assert code == 0, err
        directory = _experiments_dir(tmp_path) / "allocation"
        assert f"Generated report: {directory / 'report.md'}" in out
        document = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        defaults = AllocationConfig()
        assert (document["name"], document["kind"]) == ("allocation", "allocation")
        assert document["fingerprint"]["configuration"] is None
        assert document["fingerprint"]["parameters"] == {
            "name": "allocation",
            "output": "dist/experiments/allocation",
            "search": {
                "max_moves": defaults.search.max_moves,
                "candidates": defaults.search.candidates,
                "candidates_at": defaults.search.max_moves,
                "tolerance": 0,
                "time_limit_s": 10,
            },
            "constraints": {"locked": [], "allowed_partitions": {}},
        }
        report = (directory / "report.md").read_text(encoding="utf-8")
        assert "- Kind: allocation\n" in report
        assert "- Configuration: defaults, no configuration file\n" in report
        assert "- Output: `dist/experiments/allocation`\n" in report
        assert "- search.max_moves: 3\n" in report and "- constraints.locked: none\n" in report
        # `name` and `output` are the title's and the `Output:` line's, never parameter lines.
        assert "\n- name:" not in report and "\n- output:" not in report
        assert sorted(path.name for path in _experiments_dir(tmp_path).iterdir()) == ["allocation"]

    def test_a_configuration_is_recorded_by_its_relative_path_and_digest_in_both_files(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        import hashlib

        manifest, file = _experiment_project(tmp_path, max_moves=2, candidates=1, locked=["Q1"])
        code, out, err = _experiment_run(_experiment_argv(manifest, file, "--format", "json"), monkeypatch, capsys)

        assert code == 0, err
        digest = "sha256:" + hashlib.sha256(file.read_bytes()).hexdigest()
        directory = _experiments_dir(tmp_path) / "relieve"
        document = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        assert json.loads(out) == document
        assert document["fingerprint"]["configuration"] == {
            "file": "experiments/relieve.yaml",
            "insideProject": True,
            "sha256": digest,
        }
        parameters = document["fingerprint"]["parameters"]
        assert (parameters["name"], parameters["output"]) == ("relieve", "dist/experiments/relieve")
        assert (parameters["search"]["max_moves"], parameters["search"]["candidates"]) == (2, 1)
        assert parameters["constraints"]["locked"] == ["Q1"]
        report = (directory / "report.md").read_text(encoding="utf-8")
        assert f"- Configuration: `experiments/relieve.yaml`, {digest}\n" in report
        assert "- search.max_moves: 2\n" in report and "- constraints.locked: Q1\n" in report

    def test_a_name_alone_names_the_report_directory(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = _experiment_project(tmp_path)
        file.write_text("name: alone\n", encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 0, err
        assert sorted(path.name for path in _experiments_dir(tmp_path).iterdir()) == ["alone"]
        document = json.loads((_experiments_dir(tmp_path) / "alone" / "result.json").read_text(encoding="utf-8"))
        assert document["fingerprint"]["parameters"]["search"]["max_moves"] == 3

    def test_an_output_alone_is_honoured_inside_the_project(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = _experiment_project(tmp_path)
        file.write_text("output: reports/carma\n", encoding="utf-8", newline="\n")
        code, out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 0, err
        directory = tmp_path / "reports" / "carma"
        assert f"Generated report: {directory.resolve() / 'report.md'}" in out
        document = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        assert document["name"] == "allocation"
        assert document["fingerprint"]["parameters"]["output"] == "reports/carma"
        assert "- Output: `reports/carma`\n" in (directory / "report.md").read_text(encoding="utf-8")
        assert not _experiments_dir(tmp_path).exists()

    def test_the_record_names_the_resolved_output_and_not_its_spelling(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """``parameters.output`` is the resolved directory made project-relative, never the written string."""
        manifest, file = _experiment_project(tmp_path)
        file.write_text("output: ./reports/../reports/carma/\n", encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 0, err
        directory = tmp_path / "reports" / "carma"
        document = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        assert document["fingerprint"]["parameters"]["output"] == "reports/carma"
        assert "- Output: `reports/carma`\n" in (directory / "report.md").read_text(encoding="utf-8")

    def test_a_hand_written_report_in_the_output_is_refused_and_kept(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A ``report.md`` no run wrote is kept: exit 1, bytes unchanged."""
        manifest, file = _experiment_project(tmp_path)
        (tmp_path / "docs").mkdir()
        mine = b"my own notes\r\nkept byte for byte\n"
        (tmp_path / "docs" / "report.md").write_bytes(mine)
        file.write_text("output: docs\n", encoding="utf-8", newline="\n")
        before = sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*"))
        code, out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert out == ""
        assert err == (
            "Error: the configuration's 'output' ('docs') already holds 'report.md', which no experiment run "
            "wrote: the run would replace it. Choose another directory, or move that file away.\n"
        )
        assert (tmp_path / "docs" / "report.md").read_bytes() == mine
        assert sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*")) == before

    def test_an_earlier_runs_report_in_the_output_is_replaced(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A run's own ``result.json`` and ``report.md``, written by a real run, are replaced by the next run."""
        manifest, file = _experiment_project(tmp_path)
        directory = tmp_path / "reports" / "carma"
        file.write_text("output: reports/carma\nsearch:\n  max_moves: 2\n", encoding="utf-8", newline="\n")
        assert _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)[0] == 0
        first = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        assert first["fingerprint"]["parameters"]["search"]["max_moves"] == 2

        file.write_text("output: reports/carma\nsearch:\n  max_moves: 1\n", encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 0, err
        second = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        assert second["fingerprint"]["parameters"]["search"]["max_moves"] == 1
        assert "- search.max_moves: 1\n" in (directory / "report.md").read_text(encoding="utf-8")

    def test_the_default_directory_is_run_into_again(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """No ``output``: the default under ``dist_root`` is not checked for foreign files, and reruns."""
        manifest, _file = _experiment_project(tmp_path)
        assert _experiment_run(_experiment_argv(manifest, None), monkeypatch, capsys)[0] == 0
        report = _experiments_dir(tmp_path) / "allocation" / "report.md"
        report.write_text("edited by hand\n", encoding="utf-8", newline="\n")
        (report.parent / "result.json").write_text("{}\n", encoding="utf-8", newline="\n")

        code, _out, err = _experiment_run(_experiment_argv(manifest, None), monkeypatch, capsys)

        assert code == 0, err
        assert report.read_text(encoding="utf-8").startswith("# Allocation experiment ")
        assert json.loads((report.parent / "result.json").read_text(encoding="utf-8"))["kind"] == "allocation"

    def test_clean_outputs_leaves_a_report_whose_output_lies_outside_the_two_roots(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest, file = _experiment_project(tmp_path)
        file.write_text("output: reports/carma\n", encoding="utf-8", newline="\n")
        assert _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)[0] == 0

        run_clean_outputs(manifest, monkeypatch, capsys)

        assert (tmp_path / "reports" / "carma" / "report.md").is_file()
        assert (tmp_path / "reports" / "carma" / "result.json").is_file()

    def test_a_configuration_outside_the_project_is_recorded_by_its_file_name(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """Accepted, named by its file name alone with ``insideProject: false``, never by a location."""
        import hashlib

        from carma_models import three_cores, write_project

        project_dir = tmp_path / "project"
        manifest, _file = write_project(three_cores(), project_dir)
        outside = tmp_path / "elsewhere" / "outside.yaml"
        outside.parent.mkdir()
        outside.write_text("name: outside\nsearch:\n  max_moves: 1\n", encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(_experiment_argv(manifest, outside), monkeypatch, capsys)

        assert code == 0, err
        directory = project_dir / "dist" / "experiments" / "outside"
        texts = {name: (directory / name).read_text(encoding="utf-8") for name in ("report.md", "result.json")}
        configuration = json.loads(texts["result.json"])["fingerprint"]["configuration"]
        digest = "sha256:" + hashlib.sha256(outside.read_bytes()).hexdigest()
        assert configuration == {"file": "outside.yaml", "insideProject": False, "sha256": digest}
        assert f"- Configuration: `outside.yaml` (outside the project directory), {digest}\n" in texts["report.md"]
        for name, text in texts.items():
            assert str(tmp_path) not in text and tmp_path.as_posix() not in text and "elsewhere" not in text, name

    def test_a_relative_configuration_resolves_against_the_current_directory(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """``--config`` is a path as given, like ``--project``; the record is still project-relative."""
        manifest, file = _experiment_project(tmp_path)
        monkeypatch.chdir(file.parent)
        code, _out, err = _experiment_run(_experiment_argv(manifest, Path(file.name)), monkeypatch, capsys)

        assert code == 0, err
        document = json.loads((_experiments_dir(tmp_path) / "relieve" / "result.json").read_text(encoding="utf-8"))
        assert document["fingerprint"]["configuration"]["file"] == "experiments/relieve.yaml"
        assert document["fingerprint"]["configuration"]["insideProject"] is True

    def test_the_kind_choices_are_the_configuration_class_kinds(self) -> None:
        """The kind choices equal the configuration classes' kinds (the literal stays in its module)."""
        from swcraft_tools.allocation import AllocationConfig
        from swcraft_tools.trace_search import TraceConfig

        subparsers = next(action for action in build_parser()._actions if action.dest == "command")
        experiment = subparsers.choices["experiment"]
        kind = next(action for action in experiment._actions if action.dest == "kind")
        assert kind.choices == [AllocationConfig.kind, TraceConfig.kind]
        assert kind.metavar == "KIND"

    @pytest.mark.parametrize(
        ("written", "refusal"),
        [
            ("/abs/report", "is written as the absolute path '/abs/report'"),
            ("../escaped-experiment-report", "('../escaped-experiment-report') resolves outside the project directory"),
            ("model/reports", "('model/reports') overlaps 'model_root'"),
            ("notes.txt", "('notes.txt') names a file, not a directory"),
            (".git", "('.git') names or lies inside '.git', which belongs to git"),
            (".git/hooks", "('.git/hooks') names or lies inside '.git', which belongs to git"),
        ],
        ids=["absolute", "escaping", "over the model", "a file", "git", "inside git"],
    )
    def test_a_refused_output_writes_nothing(
        self, tmp_path: Path, monkeypatch, capsys, written: str, refusal: str
    ) -> None:
        project_dir = tmp_path / "project"
        manifest, file = _experiment_project(project_dir)
        (project_dir / "notes.txt").write_text("mine\n", encoding="utf-8", newline="\n")
        file.write_text(f"output: '{written}'\n", encoding="utf-8", newline="\n")
        before = sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*"))
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)

        assert code == 1
        assert err.startswith("Error: the configuration's 'output' ") and refusal in err
        assert err.count("\n") == 1
        assert sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*")) == before
        assert (project_dir / "notes.txt").read_text(encoding="utf-8") == "mine\n"
        assert not _experiments_dir(project_dir).exists()

    def test_a_refused_output_costs_no_solve_and_a_refused_name_is_reported_first(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """Names, then the report directory, then the solve: a refusal before it never solves."""
        import package_patch

        def never(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("the solve was reached")

        package_patch.patch_everywhere(monkeypatch, "swcraft_tools.allocation", "solve_curve", never)
        project_dir = tmp_path / "project"
        manifest, file = _experiment_project(project_dir)
        file.write_text("output: ../x\n", encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)
        assert code == 1
        assert err == "Error: the configuration's 'output' ('../x') resolves outside the project directory\n"

        file.write_text("output: ../x\nconstraints:\n  locked: [X9]\n", encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(_experiment_argv(manifest, file), monkeypatch, capsys)
        assert code == 1
        assert err == "Error: 'constraints.locked' names component 'X9', which the model does not declare\n"
        assert not (tmp_path / "x").exists() and not _experiments_dir(project_dir).exists()

    def test_a_default_directory_below_a_file_is_refused_before_the_solve(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        import package_patch

        def never(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("the solve was reached")

        package_patch.patch_everywhere(monkeypatch, "swcraft_tools.allocation", "solve_curve", never)
        manifest, _file = _experiment_project(tmp_path)
        (tmp_path / "dist").mkdir()
        (tmp_path / "dist" / "experiments").write_text("mine\n", encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(_experiment_argv(manifest, None), monkeypatch, capsys)

        assert code == 1
        assert err == (
            "Error: the report directory '<dist_root>/experiments/allocation' lies below 'dist/experiments', "
            "which is a file, not a directory\n"
        )
        assert (tmp_path / "dist" / "experiments").read_text(encoding="utf-8") == "mine\n"

    def test_a_configuration_that_cannot_be_read_is_named_as_given(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A directory given as ``--config``: an ``OSError`` on every platform, named by the value as given."""
        manifest, file = _experiment_project(tmp_path)
        code, _out, err = _experiment_run(_experiment_argv(manifest, file.parent), monkeypatch, capsys)

        assert code == 1
        assert err.startswith("Error: the configuration file cannot be read: ")
        assert err.endswith(f" ({file.parent})\n")
        assert not _experiments_dir(tmp_path).exists()

    # -- the trace kind ----------------------------------------------------------

    @staticmethod
    def _trace_project(tmp_path: Path, **experiment: Any) -> tuple[Path, Path | None]:
        from test_trace_search_run import _model
        from trace_models import write_project

        return write_project(_model(), tmp_path, **experiment)

    @staticmethod
    def _trace_argv(manifest: Path, file: Path | None, *extra: str) -> list[str]:
        config = [] if file is None else ["--config", str(file)]
        return ["trace", "--project", str(manifest), *config, *extra]

    def test_trace_prints_the_summary_and_the_three_files(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, file = self._trace_project(tmp_path, candidates=3)
        code, out, err = _experiment_run(self._trace_argv(manifest, file), monkeypatch, capsys)
        assert code == 0, err
        directory = _experiments_dir(tmp_path) / "trace"
        lines = out.splitlines()
        assert (
            lines[0].startswith("trace: ")
            and lines[0] == json.loads((directory / "result.json").read_text(encoding="utf-8"))["summary"]
        )
        assert lines[1:] == [
            f"Generated report: {directory / 'report.md'}",
            f"Generated result: {directory / 'result.json'}",
            f"Generated proposals: {directory / 'proposals.json'}",
        ]
        assert sorted(path.name for path in directory.iterdir()) == ["proposals.json", "report.md", "result.json"]

    def test_trace_json_is_the_result_document(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, _file = self._trace_project(tmp_path)
        code, out, err = _experiment_run(self._trace_argv(manifest, None, "--format", "json"), monkeypatch, capsys)
        assert code == 0, err
        written = (_experiments_dir(tmp_path) / "trace" / "result.json").read_text(encoding="utf-8")
        assert out == written

    @pytest.mark.parametrize(
        "keys",
        [{"requirements": ["SR-4"], "without_document": False}, {"target_kinds": ["memory"]}],
        ids=["no requirement in scope", "nothing found for all"],
    )
    def test_trace_exits_0_on_an_empty_answer(self, tmp_path: Path, monkeypatch, capsys, keys: dict) -> None:
        manifest, file = self._trace_project(tmp_path, **keys)
        code, _out, err = _experiment_run(self._trace_argv(manifest, file), monkeypatch, capsys)
        assert code == 0, err

    @pytest.mark.parametrize(
        ("keys", "sentence"),
        [
            (
                {"strictness": 1},
                "Error: the configuration file is refused: 'strictness': Extra inputs are not permitted",
            ),
            ({"documents": ["Nope"]}, "Error: 'constraints.documents' names document 'Nope'"),
            ({"output": "/elsewhere"}, "Error: the configuration's 'output'"),
        ],
        ids=["a key", "a name", "an output"],
    )
    def test_trace_refuses_a_configuration_writing_nothing(
        self, tmp_path: Path, monkeypatch, capsys, keys: dict, sentence: str
    ) -> None:
        manifest, file = self._trace_project(tmp_path, **keys)
        code, _out, err = _experiment_run(self._trace_argv(manifest, file), monkeypatch, capsys)
        assert code == 1 and err.startswith(sentence), err
        assert not _experiments_dir(tmp_path).exists()

    def test_trace_refuses_an_ambiguous_identity_writing_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from test_trace_search_run import _model
        from trace_models import write_project

        model = _model()
        model.component("DoorUnit", group="other")
        manifest, _file = write_project(model, tmp_path)
        code, _out, err = _experiment_run(self._trace_argv(manifest, None), monkeypatch, capsys)
        assert code == 1
        assert err.startswith("Error: the search is refused: the model has ") and "name.duplicate-swc" in err
        assert not _experiments_dir(tmp_path).exists()

    def test_trace_names_an_unreadable_configuration_as_given(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, _file = self._trace_project(tmp_path)
        missing = tmp_path / "experiments" / "absent.yaml"
        code, _out, err = _experiment_run(self._trace_argv(manifest, missing), monkeypatch, capsys)
        assert code == 1
        assert err.startswith("Error: the configuration file cannot be read: ") and err.endswith(f" ({missing})\n")
        assert not _experiments_dir(tmp_path).exists()

    def test_trace_names_an_unreadable_project(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, _file = self._trace_project(tmp_path)
        broken = tmp_path / "model" / "swc" / "app" / "Broken.yaml"
        broken.write_text("name: Broken\nports: not a list\n", encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(self._trace_argv(manifest, None), monkeypatch, capsys)
        assert code == 1 and err.startswith("Error: ") and "Broken" in err
        assert not _experiments_dir(tmp_path).exists()

    def test_trace_refuses_on_a_pin_mismatch(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_pinned_project(tmp_path, "9.9.9")
        code, _out, err = _experiment_run(["trace", "--project", str(manifest)], monkeypatch, capsys)
        assert code == 1 and "9.9.9" in err and __version__ in err
        assert not _experiments_dir(tmp_path).exists()

    def test_a_kind_neither_kind_names_is_a_usage_error(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, _file = self._trace_project(tmp_path)
        code, _out, err = _experiment_run(["walk", "--project", str(manifest)], monkeypatch, capsys)
        assert code == 2 and "invalid choice: 'walk'" in err

    # `trace --apply FILE`, its flags, its refusals and `--discard-pending`

    @staticmethod
    def _apply_project(tmp_path: Path) -> Any:
        """A synthetic project whose proposals file accepts one port link, rejects one, and confirms one."""
        from trace_models import OUT, TOP, ApplyProject, apply_model, confirming

        project = ApplyProject(tmp_path, apply_model())
        project.write(confirming(project, {"SR-2": [(OUT, "accept"), (TOP, "reject")]}))
        return project

    @staticmethod
    def _apply_argv(project: Any, *extra: str) -> list[str]:
        return ["trace", "--apply", str(project.proposals), "--project", str(project.manifest), *extra]

    @staticmethod
    def _pin(manifest: Path, version: str = "9.9.9") -> None:
        data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        data["toolchain_version"] = version
        manifest.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")

    @pytest.mark.parametrize(
        ("argv", "sentence"),
        [
            (["allocation", "--apply", "p.json"], "--apply applies only to 'trace'."),
            (
                ["trace", "--apply", "p.json", "--config", "c.yaml"],
                "--config applies only to a search, not to --apply.",
            ),
            (
                ["trace", "--apply", "p.json", "--discard-pending"],
                "--discard-pending applies only to a search, not to --apply.",
            ),
            (["trace", "--dry-run"], "--dry-run applies only to --apply."),
            (["trace", "--expect-plan", "sha256:0"], "--expect-plan applies only to --apply."),
            (["allocation", "--dry-run"], "--dry-run applies only to --apply."),
            (["allocation", "--discard-pending"], "--discard-pending applies only to 'trace'."),
        ],
        ids=[
            "apply-with-allocation",
            "config-with-apply",
            "discard-with-apply",
            "dry-run-without-apply",
            "expect-plan-without-apply",
            "dry-run-with-allocation",
            "discard-with-allocation",
        ],
    )
    def test_every_usage_refusal_by_its_sentence_before_the_pin(
        self, tmp_path: Path, monkeypatch, capsys, argv: list[str], sentence: str
    ) -> None:
        project = self._apply_project(tmp_path)
        self._pin(project.manifest)
        before = tree_of(project.dir)
        code, out, err = _experiment_run([*argv, "--project", str(project.manifest)], monkeypatch, capsys)
        assert (code, out, err) == (1, "", f"Error: {sentence}\n")
        assert tree_of(project.dir) == before

    # `trace --documents`

    @pytest.mark.parametrize(
        ("argv", "sentence"),
        [
            (["allocation", "--documents"], "--documents applies only to 'trace'."),
            (["trace", "--documents", "--apply", "p.json"], "--documents and --apply cannot be combined."),
            (
                ["trace", "--documents", "--discard-pending"],
                "--discard-pending applies only to a search, not to --documents.",
            ),
            # The `--apply` refusals come first: `--apply` with `allocation` before `--documents` with it.
            (["allocation", "--documents", "--apply", "p.json"], "--apply applies only to 'trace'."),
        ],
        ids=["documents-with-allocation", "documents-with-apply", "discard-with-documents", "d34-first"],
    )
    def test_every_documents_refusal_by_its_sentence_before_the_pin(
        self, tmp_path: Path, monkeypatch, capsys, argv: list[str], sentence: str
    ) -> None:
        project = self._apply_project(tmp_path)
        self._pin(project.manifest)
        before = tree_of(project.dir)
        code, out, err = _experiment_run([*argv, "--project", str(project.manifest)], monkeypatch, capsys)
        assert (code, out, err) == (1, "", f"Error: {sentence}\n")
        assert tree_of(project.dir) == before

    # `trace --labelling=<JSON>`

    @pytest.mark.parametrize(
        ("argv", "sentence"),
        [
            (
                ["trace", "--documents", "--labelling", '"all"'],
                "--labelling applies only to a search, not to --documents.",
            ),
            (["allocation", "--labelling", '"all"'], "--labelling applies only to 'trace'."),
            (
                ["trace", "--apply", "p.json", "--labelling", '"all"'],
                "--labelling applies only to a search, not to --apply.",
            ),
            # --labelling beside --documents is refused before --discard-pending beside it.
            (
                ["trace", "--documents", "--discard-pending", "--labelling", "[]"],
                "--labelling applies only to a search, not to --documents.",
            ),
        ],
        ids=["labelling-with-documents", "labelling-with-allocation", "labelling-with-apply", "r5-order"],
    )
    def test_every_labelling_refusal_by_its_sentence_before_the_pin(
        self, tmp_path: Path, monkeypatch, capsys, argv: list[str], sentence: str
    ) -> None:
        project = self._apply_project(tmp_path)
        self._pin(project.manifest)
        before = tree_of(project.dir)
        code, out, err = _experiment_run([*argv, "--project", str(project.manifest)], monkeypatch, capsys)
        assert (code, out, err) == (1, "", f"Error: {sentence}\n")
        assert tree_of(project.dir) == before

    def test_labelling_reaches_the_search(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, _config = self._trace_project(tmp_path)
        argv = ["trace", "--project", str(manifest), "--labelling=[]", "--format", "json"]
        code, out, err = _experiment_run(argv, monkeypatch, capsys)
        assert code == 0, err
        assert json.loads(out)["fingerprint"]["commandLine"] == {"labelling": []}

    def test_a_pin_mismatch_refuses_documents(self, tmp_path: Path, monkeypatch, capsys) -> None:
        project = self._apply_project(tmp_path)
        self._pin(project.manifest)
        before = tree_of(project.dir)
        code, out, err = _experiment_run(
            ["trace", "--documents", "--project", str(project.manifest)], monkeypatch, capsys
        )
        assert code == 1 and out == "" and "9.9.9" in err and __version__ in err
        assert tree_of(project.dir) == before

    def test_documents_given_a_value_is_a_usage_error(self, tmp_path: Path, monkeypatch, capsys) -> None:
        project = self._apply_project(tmp_path)
        code, _out, err = _experiment_run(
            ["trace", "--documents=yes", "--project", str(project.manifest)], monkeypatch, capsys
        )
        assert code == 2 and "--documents" in err

    @pytest.mark.parametrize("form", ["text", "json"])
    def test_documents_prints_the_answer_and_writes_nothing(
        self, tmp_path: Path, monkeypatch, capsys, form: str
    ) -> None:
        from swcraft_tools.trace_search import documents_text, run_trace_documents

        project = self._apply_project(tmp_path)
        before = tree_of(project.dir)
        argv = ["trace", "--documents", "--project", str(project.manifest), "--format", form]
        code, out, err = _experiment_run(argv, monkeypatch, capsys)
        assert code == 0, err
        answer = run_trace_documents(project.project, None)
        if form == "json":
            assert json.loads(out) == answer
        else:
            assert out == documents_text(answer)
        assert answer["proposals"] == "dist/experiments/trace/proposals.json"
        assert tree_of(project.dir) == before

    @pytest.mark.parametrize("extra", [[], ["--dry-run"]], ids=["applied", "dry-run"])
    def test_a_pin_mismatch_refuses_apply(self, tmp_path: Path, monkeypatch, capsys, extra: list[str]) -> None:
        project = self._apply_project(tmp_path)
        self._pin(project.manifest)
        before = tree_of(project.dir)
        code, out, err = _experiment_run(self._apply_argv(project, *extra), monkeypatch, capsys)
        assert code == 1 and out == ""
        assert err.startswith("Error: ") and "9.9.9" in err and __version__ in err
        assert tree_of(project.dir) == before

    def test_a_dry_run_prints_the_report_and_writes_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from swcraft_tools.trace_apply import run_apply

        project = self._apply_project(tmp_path)
        before = tree_of(project.dir)
        code, out, err = _experiment_run(self._apply_argv(project, "--dry-run"), monkeypatch, capsys)
        assert code == 0, err
        assert out == run_apply(project.project, project.proposals, dry_run=True).report
        assert out.splitlines()[1] == "Dry run: nothing was written."
        assert tree_of(project.dir) == before

    def test_an_applied_run_writes_and_prints_the_report_after(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from swcraft_tools.trace_apply import run_apply

        project = self._apply_project(tmp_path)
        expected = run_apply(project.project, project.proposals, dry_run=True)
        code, out, err = _experiment_run(
            self._apply_argv(project, "--expect-plan", expected.plan.digest), monkeypatch, capsys
        )
        assert code == 0, err
        assert out == expected.report.replace("Dry run: nothing was written.\n", "")
        assert (
            "Summary: 1 written, 1 confirmed, 1 rejected, 0 already done, 0 stale, 0 not written, 0 undecided; 1 files"
            in out
        )
        assert (project.dir / "trace-decisions.yaml").is_file()
        assert str(project.dir) not in out

    def test_nothing_to_do_exits_0(self, tmp_path: Path, monkeypatch, capsys) -> None:
        project = self._apply_project(tmp_path)
        assert _experiment_run(self._apply_argv(project), monkeypatch, capsys)[0] == 0
        before = tree_of(project.dir)
        code, out, err = _experiment_run(self._apply_argv(project), monkeypatch, capsys)
        assert code == 0, err
        assert "No change." in out.splitlines()
        assert tree_of(project.dir) == before

    def test_every_decision_stale_exits_0(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from trace_models import TOP

        project = self._apply_project(tmp_path)
        project.write(project.propose({"SR-2": [(TOP, "accept")]}))
        (project.root / "requirements" / "SR-2.yaml").unlink()
        code, out, err = _experiment_run(self._apply_argv(project), monkeypatch, capsys)
        assert code == 0, err
        assert "0 written, 0 confirmed, 0 rejected, 0 already done, 1 stale" in out
        assert "SR-2 is no longer in the model; search again" in out

    def test_format_json_is_the_runs_document(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from swcraft_tools.trace_apply import run_apply

        project = self._apply_project(tmp_path)
        expected = run_apply(project.project, project.proposals, dry_run=True).document
        code, out, err = _experiment_run(
            self._apply_argv(project, "--dry-run", "--format", "json"), monkeypatch, capsys
        )
        assert code == 0, err
        assert json.loads(out) == expected
        assert expected["kind"] == "trace-apply" and expected["dryRun"] is True

    def test_a_malformed_proposals_file_refuses(self, tmp_path: Path, monkeypatch, capsys) -> None:
        project = self._apply_project(tmp_path)
        project.proposals.write_text("{}\n", encoding="utf-8", newline="\n")
        before = tree_of(project.dir)
        code, out, err = _experiment_run(self._apply_argv(project), monkeypatch, capsys)
        assert code == 1 and out == "" and err.startswith(f"Error: {project.proposals}")
        assert tree_of(project.dir) == before

    def test_a_malformed_decisions_file_refuses(self, tmp_path: Path, monkeypatch, capsys) -> None:
        project = self._apply_project(tmp_path)
        (project.dir / "trace-decisions.yaml").write_text("formatVersion: 7\n", encoding="utf-8", newline="\n")
        before = tree_of(project.dir)
        code, out, err = _experiment_run(self._apply_argv(project), monkeypatch, capsys)
        assert code == 1 and out == "" and err.startswith("Error: trace-decisions.yaml")
        assert tree_of(project.dir) == before

    def test_a_non_utf8_decisions_file_refuses(self, tmp_path: Path, monkeypatch, capsys) -> None:
        project = self._apply_project(tmp_path)
        (project.dir / "trace-decisions.yaml").write_bytes(b"\xff")
        before = tree_of(project.dir)
        code, out, err = _experiment_run(self._apply_argv(project), monkeypatch, capsys)
        assert (code, out) == (1, "")
        assert err == "Error: trace-decisions.yaml: (top level): cannot be read (it is not UTF-8 text)\n"
        assert tree_of(project.dir) == before

    def test_an_absent_proposals_file_refuses(self, tmp_path: Path, monkeypatch, capsys) -> None:
        project = self._apply_project(tmp_path)
        project.proposals.unlink()
        before = tree_of(project.dir)
        code, out, err = _experiment_run(self._apply_argv(project), monkeypatch, capsys)
        assert (code, out) == (1, "")
        assert err.startswith(f"Error: {project.proposals}: (top level): cannot be read (") and err.endswith(")\n")
        assert tree_of(project.dir) == before

    def test_a_file_outside_the_project_refuses(self, tmp_path: Path, monkeypatch, capsys) -> None:
        project = self._apply_project(tmp_path)
        outside = tmp_path / "proposals.json"
        outside.write_bytes(project.proposals.read_bytes())
        before = tree_of(project.dir)
        argv = ["trace", "--apply", str(outside), "--project", str(project.manifest)]
        code, out, err = _experiment_run(argv, monkeypatch, capsys)
        assert code == 1 and out == "" and err.startswith(f"Error: {outside} lies outside the project")
        assert tree_of(project.dir) == before

    def test_a_different_expect_plan_refuses(self, tmp_path: Path, monkeypatch, capsys) -> None:
        project = self._apply_project(tmp_path)
        before = tree_of(project.dir)
        code, out, err = _experiment_run(self._apply_argv(project, "--expect-plan", "sha256:0"), monkeypatch, capsys)
        assert (code, out, err) == (1, "", "Error: the plan changed since the dry run; run the dry run again\n")
        assert tree_of(project.dir) == before

    def test_a_file_changed_underneath_refuses(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from swcraft_tools import trace_apply

        project = self._apply_project(tmp_path)
        real_plan_apply = trace_apply.plan_apply
        edited: list[dict[str, bytes]] = []

        def plan_then_edit(*args: Any, **kwargs: Any) -> Any:
            plan = real_plan_apply(*args, **kwargs)
            project.edit("swc/app/Ctl.yaml", lambda d: d.update(description="edited while Apply ran"))
            edited.append(tree_of(project.dir))
            return plan

        monkeypatch.setattr(trace_apply, "plan_apply", plan_then_edit)
        code, out, err = _experiment_run(self._apply_argv(project), monkeypatch, capsys)
        assert (code, out) == (1, "")
        assert err == "Error: the file model/swc/app/Ctl.yaml changed while Apply ran; run it again\n"
        assert tree_of(project.dir) == edited[0]  # nothing written past the edit, no staging file left

    def test_a_failing_rename_and_restore_print_the_unrestored_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from trace_models import failing_replace

        project = self._apply_project(tmp_path)
        failing_replace(monkeypatch, 3)
        real_write_bytes = Path.write_bytes

        def write_bytes(self: Path, data: bytes) -> int:
            if self.name == "Ctl.yaml":
                raise OSError("injected restore failure")
            return real_write_bytes(self, data)

        monkeypatch.setattr(Path, "write_bytes", write_bytes)
        code, out, err = _experiment_run(self._apply_argv(project), monkeypatch, capsys)
        assert (code, out) == (1, "")
        lines = err.splitlines()
        assert lines[0].startswith("Error: ") and "injected rename failure" in lines[0]
        assert lines[1:] == ["the rollback could not restore: model/swc/app/Ctl.yaml"]
        assert str(project.dir) not in lines[1]

    def test_discard_pending_reaches_the_search(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest, _file = self._trace_project(tmp_path)
        proposals = _experiments_dir(tmp_path) / "trace" / "proposals.json"
        proposals.parent.mkdir(parents=True)
        proposals.write_text("not the format\n", encoding="utf-8", newline="\n")
        code, _out, err = _experiment_run(self._trace_argv(manifest, None), monkeypatch, capsys)
        assert code == 1 and err.startswith("Error: ") and "--discard-pending" in err
        assert proposals.read_text(encoding="utf-8") == "not the format\n"
        code, _out, err = _experiment_run(self._trace_argv(manifest, None, "--discard-pending"), monkeypatch, capsys)
        assert code == 0, err
        assert json.loads(proposals.read_text(encoding="utf-8"))["formatVersion"] == 1

    def test_an_unknown_flag_is_a_usage_error(self, tmp_path: Path, monkeypatch, capsys) -> None:
        project = self._apply_project(tmp_path)
        code, _out, err = _experiment_run(self._apply_argv(project, "--apply-all"), monkeypatch, capsys)
        assert code == 2 and "unrecognized arguments: --apply-all" in err


def tree_of(directory: Path) -> dict[str, bytes]:
    """Every file below *directory* by its relative POSIX name: the bytes an Apply refusal must leave alone."""
    from trace_models import tree

    return tree(directory)
