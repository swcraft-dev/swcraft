"""The `swcraft resource-report` command and its report file (`cli/read_commands.py`, `cli/report_files.py`)."""

from __future__ import annotations

import ast
import inspect
import json
import os
import shutil
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import swcraft_tools.resource_report as resource_report_module
import yaml
from cli_projects import dump_yaml, stub_generated_arxml, write_application_swc, write_pinned_project
from model_builders import partition_on, write_root_composition, write_swc
from model_files import write_project_manifest
from repo_paths import REPO_ROOT
from swcraft_tools import cli
from swcraft_tools.cli import main
from swcraft_tools.validator import check_hardware_topology
from symlink_support import symlink_or_skip

# `swcraft resource-report`.
#
# The report is read-only: a successful run **exits 0**, even over a threshold; a missing or
# unresolvable project and an unreadable model file exit non-zero.
# `swcraft validate` is the gate: it runs check_resource_budgets inside
# check_cross_layer_consistency, so gating is tested through that one path.


def _write_hardware(model_root: Path, name: str, data: dict[str, Any]) -> None:
    """Write one hardware element; a core also gets its unrated partition (:func:`model_builders.partition_on`)."""
    dump_yaml(model_root / "hardware" / f"{name}.yaml", {"name": name, **data})
    if data.get("kind") == "core":
        partition = partition_on(name)
        dump_yaml(
            model_root / "hardware" / f"{partition}.yaml",
            {"name": partition, "kind": "partition", "core": name},
        )


def _write_processor(model_root: Path, name: str = "CPU") -> None:
    """The one processor `hardware.no-processor` requires; the report itself never reads it."""
    _write_hardware(model_root, name, {"kind": "processor"})


def _write_task(model_root: Path, name: str, data: dict[str, Any]) -> None:
    dump_yaml(model_root / "tasks" / f"{name}.yaml", {"name": name, **data})


def _breaching_cpu_model(tmp_path: Path) -> Path:
    """A project whose CORE0 utilization (73%) exceeds its 70% threshold.

    No SWCs: the component checks would add unrelated issues to the ``validate`` assertions.
    """
    manifest = write_project_manifest(tmp_path)
    model_root = tmp_path / "model"
    _write_processor(model_root)
    _write_hardware(model_root, "CORE0", {"kind": "core", "threshold": 0.7})
    _write_task(model_root, "Task_1ms", {"period": 0.001, "priority": 30, "partition": "PARTITION0", "wcet": "400us"})
    _write_task(model_root, "Task_5ms", {"period": 0.005, "priority": 20, "partition": "PARTITION0", "wcet": "900us"})
    _write_task(model_root, "Task_10ms", {"period": 0.01, "priority": 10, "partition": "PARTITION0", "wcet": "1500us"})
    return manifest


class TestCliResourceReport:
    def test_cli_resource_report_requires_project(self, monkeypatch) -> None:
        """swcraft resource-report with no --project -> SystemExit(1)."""
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report"])

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    def test_cli_resource_report_unresolvable_project_exits_nonzero(self, tmp_path: Path, monkeypatch) -> None:
        """A --project path with no swcraft.yaml behind it exits non-zero."""
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "resource-report", "--project", str(tmp_path / "nope" / "swcraft.yaml")],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code != 0

    def test_cli_resource_report_prints_report_and_exits_0_over_threshold(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A resource over its threshold is *reported*, not gated: exit 0."""
        manifest = _breaching_cpu_model(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "Resource utilization report" in out
        assert "CORE0" in out
        assert "over budget" in out
        # The per-consumer breakdown is the point of the report.
        assert "Task_1ms" in out
        assert "Task_10ms" in out

    def test_cli_resource_report_no_budget_declared_exits_0(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A processor and nothing else: nothing to budget, a zero count, exit 0."""
        manifest = write_project_manifest(tmp_path)
        _write_processor(tmp_path / "model")
        write_application_swc(tmp_path / "model", "SwcOne")
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "DECLARED 0 resource(s)" in out
        assert "No resources declared" not in out

    def test_cli_resource_report_malformed_yaml_exits_nonzero_not_traceback(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """Malformed hardware YAML is reported at the CLI boundary, like impact."""
        manifest = write_project_manifest(tmp_path)
        hardware = tmp_path / "model" / "hardware"
        hardware.mkdir(parents=True, exist_ok=True)
        (hardware / "CORE0.yaml").write_text("name: [unclosed\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        assert "Error:" in capsys.readouterr().err

    def test_cli_resource_report_layer_absent_does_not_read_tasks_without_a_data_event(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """No ``hardware/`` and no data-received event: ``tasks/`` is never opened, exit 0.

        ``check_hardware_topology`` and ``analyze_resource_budgets`` both return before their
        reads, so an unparseable ``tasks/`` file is opened by neither; the arrivals read ``swc/``
        alone (the next test's subject).

        Does not reach ``check-model`` or ``validate``, which refuse this model on
        ``hardware.layer-absent``.
        """
        manifest = write_project_manifest(tmp_path)
        write_application_swc(tmp_path / "model", "SwcOne")
        tasks = tmp_path / "model" / "tasks"
        tasks.mkdir(parents=True, exist_ok=True)
        (tasks / "Broken.yaml").write_text("name: [unclosed\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        main()  # must not raise SystemExit: the unparseable file is never opened

        captured = capsys.readouterr()
        assert captured.err == ""
        assert "TOPOLOGY 1 finding(s)" in captured.out
        assert "hardware.layer-absent" in captured.out

    def test_cli_resource_report_layer_absent_reads_swc_for_the_arrivals(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """No ``hardware/``: an unparseable ``swc/`` file exits 1, named by its storage name.

        ``data_arrival.arrivals`` parses ``swc/`` on every run, and whether the file holds a
        data-received event cannot be known without reading it.
        """
        manifest = write_project_manifest(tmp_path)
        swc = tmp_path / "model" / "swc" / "group"
        swc.mkdir(parents=True, exist_ok=True)
        (swc / "Broken.yaml").write_text("name: [unclosed\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "Error:" in captured.err
        assert "Broken.yaml" in captured.err

    def test_cli_resource_report_absurd_pool_size_renders_exactly(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A `size` past ~1e308 renders exactly: the figures are `Fraction`s, never a float."""
        manifest = write_project_manifest(tmp_path)
        _write_hardware(
            tmp_path / "model",
            "Huge",
            {"kind": "memory", "type": "RAM", "size": 10**400, "accessible": ["CORE0"], "threshold": 0.8},
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert f"{8 * 10**399} byte budget" in out

    def test_cli_validate_exits_nonzero_on_budget_breach(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """`validate` is the gate: an unmocked budget breach fails it through check_cross_layer_consistency."""
        manifest = _breaching_cpu_model(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])

        with patch("swcraft_tools.cli.build_commands.generate_arxml") as mock_gen:
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        mock_gen.assert_not_called()
        err = capsys.readouterr().err
        assert "ERROR:" in err
        assert "CORE0" in err
        assert "threshold" in err

    def test_cli_validate_passes_when_budget_within_threshold(self, tmp_path: Path, monkeypatch) -> None:
        """The same model under its threshold passes validate: the breach fails it, not the budget."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        _write_processor(model_root)
        write_root_composition(model_root)
        _write_hardware(model_root, "CORE0", {"kind": "core", "threshold": 0.7})
        _write_task(
            model_root, "Task_1ms", {"period": 0.001, "priority": 30, "partition": "PARTITION0", "wcet": "250us"}
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])

        with patch(
            "swcraft_tools.cli.build_commands.generate_arxml", return_value=stub_generated_arxml(tmp_path)
        ) as mock_gen:
            main()  # must not raise SystemExit

        mock_gen.assert_called_once()

    # The command composes `check_hardware_topology` into the report. The
    # renderer's own half (it renders no topology when handed none) is in
    # `test_resource_report.py`.

    def test_cli_resource_report_reports_a_task_in_an_undeclared_partition(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A task whose `partition` names no declared element is reported by rule id and wording.

        It is in no block and no budget finding, so the budget section beside it is unchanged.
        """
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        _write_processor(model_root)
        _write_hardware(model_root, "CORE0", {"kind": "core", "threshold": 0.7})
        _write_task(
            model_root, "Task_orphan", {"period": 0.01, "priority": 10, "partition": "PARTITION9", "wcet": "9000us"}
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "TOPOLOGY 1 finding(s)" in out
        assert "  - hardware.undeclared-partition: " in out
        assert "Task_orphan" in out
        assert "PARTITION9" in out
        # The budget half is untouched: the orphan is still no core's consumer.
        assert "FINDINGS 0 error(s), 0 informational" in out
        assert "  CONSUMERS 0 task(s), 0 without a declared budget" in out

    def test_cli_resource_report_reports_an_unreachable_memory(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """`hardware.unreachable-memory` is reported here.

        The budget arithmetic charges the memory whatever `accessible` says, so without the
        section the report would show a sound block for a design-rule violation.
        """
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        _write_processor(model_root)
        _write_hardware(model_root, "CORE0", {"kind": "core", "threshold": 0.7})
        _write_hardware(model_root, "CORE1", {"kind": "core", "threshold": 0.7})
        _write_hardware(
            model_root,
            "RAM0",
            {"kind": "memory", "type": "RAM", "size": 65536, "accessible": ["CORE0"], "threshold": 0.8},
        )
        dump_yaml(
            model_root / "swc" / "SwcOne.yaml",
            {
                "name": "SwcOne",
                "type": "application",
                "runnables": [{"name": "Run_one"}],
                "memory": {"RAM0": 128},
            },
        )
        _write_task(
            model_root,
            "Task_10ms",
            {
                "period": 0.01,
                "priority": 10,
                "partition": "PARTITION1",
                "wcet": "100us",
                "runnables": [{"swc": "SwcOne", "runnable": "Run_one"}],
            },
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "TOPOLOGY 1 finding(s)" in out
        assert (
            "  - hardware.unreachable-memory: Task 'Task_10ms' runs in partition 'PARTITION1' on core 'CORE1', "
            "but SWC 'SwcOne' budgets memory 'RAM0', which is not accessible from 'CORE1'." in out
        )
        # It reports; it does not gate. The memory is charged as it always was.
        assert "RESOURCE RAM0 (memory, size 65536 bytes, strict)" in out
        assert "    - SwcOne: 128 bytes" in out

    def test_cli_resource_report_exits_0_with_topology_findings(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """`resource-report` exits 0 over topology findings that `check-model` refuses (asserted beside it)."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        _write_processor(model_root)
        _write_hardware(model_root, "CORE0", {"kind": "core", "threshold": 0.7})
        _write_task(
            model_root, "Task_orphan", {"period": 0.01, "priority": 10, "partition": "PARTITION9", "wcet": "9000us"}
        )

        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])
        main()  # must not raise SystemExit
        assert "TOPOLOGY" in capsys.readouterr().out

        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest)])
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code != 0

    def test_cli_resource_report_reports_the_topology_of_a_model_with_no_budget(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A model with no core or memory still gets its topology.

        `analyze_resource_budgets` returns before reading tasks or SWCs, but
        `check_hardware_topology` is called by `cmd_resource_report` independently.
        """
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        (model_root / "hardware").mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "DECLARED 0 resource(s)" in out
        assert "TOPOLOGY 1 finding(s)" in out
        assert "  - hardware.no-processor: " in out

    def test_cli_resource_report_reports_an_absent_hardware_layer(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """No `hardware/` directory at all: `hardware.layer-absent` is reported."""
        manifest = write_project_manifest(tmp_path)
        write_application_swc(tmp_path / "model", "SwcOne")
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "DECLARED 0 resource(s)" in out
        assert "TOPOLOGY 1 finding(s)" in out
        assert "  - hardware.layer-absent: " in out

    def test_cli_resource_report_prints_no_topology_section_for_a_clean_model(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A clean model's report has no topology section.

        `_breaching_cpu_model` is over its threshold yet topologically sound: a budget breach
        is not a topology finding.
        """
        manifest = _breaching_cpu_model(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "TOPOLOGY" not in out
        assert "over budget" in out

    def test_cli_resource_report_does_not_import_the_renderer_into_the_gate(self) -> None:
        """`cmd_resource_report` makes the topology call itself; the renderer does not.

        The renderer's half is read off its **AST**: a text search cannot tell prose naming
        `check_hardware_topology` from a call.

        Does **not** reach whether the records reach the output (the rendering tests above).
        """
        assert "check_hardware_topology(model_root)" in inspect.getsource(cli.cmd_resource_report)

        renderer = ast.parse(Path(inspect.getsourcefile(resource_report_module)).read_text(encoding="utf-8"))
        named = {
            node.id if isinstance(node, ast.Name) else node.attr
            for node in ast.walk(renderer)
            if isinstance(node, ast.Name | ast.Attribute)
        }

        assert "check_hardware_topology" not in named

    def test_cli_resource_report_advisory_findings_are_visible_here_only(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """An advisory breach's `info` findings are invisible to validate and visible in this report."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        _write_processor(model_root)
        write_root_composition(model_root)
        _write_hardware(model_root, "CORE0", {"kind": "core", "threshold": 0.1, "enforcement": "advisory"})
        _write_task(
            model_root, "Task_1ms", {"period": 0.001, "priority": 30, "partition": "PARTITION0", "wcet": "400us"}
        )

        monkeypatch.setattr("sys.argv", ["swcraft", "validate", "--project", str(manifest)])
        with patch("swcraft_tools.cli.build_commands.generate_arxml", return_value=stub_generated_arxml(tmp_path)):
            main()  # advisory breach must not fail the gate

        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest)])
        main()

        out = capsys.readouterr().out
        assert "[info]" in out
        assert "over budget" in out


def _task_09_project(tmp_path: Path) -> Path:
    """`_breaching_cpu_model` (CORE0 over its 70%) plus task 09's memory: 14336 of a strict 32768-byte RAM at 0.75."""
    manifest = _breaching_cpu_model(tmp_path)
    model_root = tmp_path / "model"
    _write_hardware(
        model_root,
        "RAM",
        {"kind": "memory", "type": "RAM", "size": 32768, "accessible": ["CORE0"], "threshold": 0.75},
    )
    write_swc(model_root, "Alpha", memory={"RAM": 8192})
    write_swc(model_root, "Beta", memory={"RAM": 6144})
    return manifest


class TestCliResourceReportFormsAndFit:
    """`--format json` and the fit question: two forms of one report, and the exit contract unchanged."""

    def _run(self, monkeypatch, capsys, manifest: Path, *flags: str) -> tuple[str, str]:
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest), *flags])
        main()  # always exits 0 on a successful run: it must not raise
        captured = capsys.readouterr()
        return captured.out, captured.err

    def _refused(self, monkeypatch, capsys, manifest: Path, *flags: str) -> tuple[int, str, str]:
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest), *flags])
        with pytest.raises(SystemExit) as exc_info:
            main()
        captured = capsys.readouterr()
        return exc_info.value.code, captured.out, captured.err

    def test_the_json_document_is_the_renderers_and_exits_0_over_budget(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _task_09_project(tmp_path)

        out, _ = self._run(monkeypatch, capsys, manifest, "--format", "json")

        document = json.loads(out)
        assert list(document) == ["schemaVersion", "findings", "topology", "fit", "cores", "memories"]
        assert document["schemaVersion"] == 1
        assert [core["status"] for core in document["cores"]] == ["over budget"]
        assert out == resource_report_module.format_report_json(
            resource_report_module.resource_report(
                str(tmp_path / "model"), check_hardware_topology(str(tmp_path / "model")).records
            )
        )

    def test_an_unknown_status_exits_0(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _task_09_project(tmp_path)
        write_swc(tmp_path / "model", "Gamma")

        out, _ = self._run(monkeypatch, capsys, manifest, "--format", "json", "--fit-bytes", "1")

        (memory,) = json.loads(out)["memories"]
        assert memory["status"].startswith("unknown")
        assert (memory["fit"]["fits"], memory["fit"]["within_size"]["fits"]) == (None, None)

    def test_the_document_names_no_storage_path(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _task_09_project(tmp_path)

        out, _ = self._run(monkeypatch, capsys, manifest, "--format", "json", "--fit-bytes", "12288")

        model_root = tmp_path / "model"
        assert str(tmp_path) not in out and model_root.as_posix() not in out
        # Every directory the model's files sit in, read off the tree rather than listed here.
        for directory in {path.parent.relative_to(model_root) for path in model_root.rglob("*.yaml")}:
            assert f"{directory.as_posix()}/" not in out and f"{directory}{os.sep}" not in out
        assert ".yaml" not in out

    def test_the_fit_bytes_question_answers_every_memory_and_no_core(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _task_09_project(tmp_path)

        out, _ = self._run(monkeypatch, capsys, manifest, "--format", "json", "--fit-bytes", "12288")

        document = json.loads(out)
        assert document["fit"] == {"kind": "memory", "asked": "12288"}
        assert document["memories"][0]["fit"]["answer"] == "fits physically, breaks the threshold by 2048 bytes"
        assert all("fit" not in core for core in document["cores"])

    def test_the_text_form_carries_the_fit_line(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _task_09_project(tmp_path)

        out, _ = self._run(monkeypatch, capsys, manifest, "--fit-bytes", "12288")

        assert "  PHYSICAL HEADROOM 18432 bytes of a 32768 byte size\n" in out
        assert "  FIT 12288 bytes: fits physically, breaks the threshold by 2048 bytes\n" in out
        assert out.count("  FIT ") == 1
        assert out.endswith("\n") and not out.endswith("\n\n")

    def test_a_fit_utilization_fraction_is_read_exactly(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _task_09_project(tmp_path)

        out, _ = self._run(monkeypatch, capsys, manifest, "--format", "json", "--fit-utilization", "125/1000")

        document = json.loads(out)
        assert document["fit"] == {"kind": "core", "asked": "12.50%"}
        assert document["cores"][0]["fit"]["answer"] == "fits physically, breaks the threshold by 15.50%"
        assert all("fit" not in memory for memory in document["memories"])

    @pytest.mark.parametrize(
        "flags",
        [
            ["--fit-bytes", "-1"],
            ["--fit-bytes", "12 KB"],
            ["--fit-bytes", "1.5"],
            ["--fit-utilization", "1e999"],
            ["--fit-utilization", "-0.1"],
            ["--fit-utilization", "5%"],
            ["--fit-bytes", "1", "--fit-utilization", "0.05"],
            ["--format", "yaml"],
        ],
        ids=["negative", "units", "fraction", "unbounded", "negative-share", "percent-sign", "both", "format"],
    )
    def test_an_amount_argparse_cannot_read_is_a_usage_error(
        self, tmp_path: Path, monkeypatch, capsys, flags: list[str]
    ) -> None:
        manifest = _task_09_project(tmp_path)

        code, out, err = self._refused(monkeypatch, capsys, manifest, "--format", "json", *flags)

        assert code == 2
        assert out == ""
        assert "usage:" in err

    @pytest.mark.parametrize("digits", [65, 5000], ids=["past-the-bound", "past-int-digit-limit"])
    def test_too_many_byte_digits_is_a_worded_usage_error(
        self, tmp_path: Path, monkeypatch, capsys, digits: int
    ) -> None:
        """Bounded as ``--fit-utilization`` is, so 5000 digits never reach ``int()``'s own limit unworded."""
        manifest = _task_09_project(tmp_path)

        code, out, err = self._refused(monkeypatch, capsys, manifest, "--format", "json", "--fit-bytes", "9" * digits)

        assert code == 2
        assert out == ""
        assert f"expected a whole number of bytes of at most 64 digits, got {digits} digits" in err

    def test_sixty_four_byte_digits_are_read(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _task_09_project(tmp_path)

        out, _ = self._run(monkeypatch, capsys, manifest, "--format", "json", "--fit-bytes", "9" * 64)

        assert json.loads(out)["fit"]["kind"] == "memory"

    def test_an_unreadable_model_exits_1_with_stdout_empty(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_project_manifest(tmp_path)
        hardware = tmp_path / "model" / "hardware"
        hardware.mkdir(parents=True, exist_ok=True)
        (hardware / "CORE0.yaml").write_text("name: [unclosed\n", encoding="utf-8")

        code, out, err = self._refused(monkeypatch, capsys, manifest, "--format", "json", "--fit-bytes", "1")

        assert code == 1
        assert out == ""
        assert err.startswith("Error: ")

    def test_a_pin_mismatch_warns_on_stderr_and_stdout_stays_one_document(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = write_pinned_project(tmp_path, "9.9.9")

        out, err = self._run(monkeypatch, capsys, manifest, "--format", "json")

        assert err.startswith("Warning: ") and "9.9.9" in err
        assert json.loads(out)["schemaVersion"] == 1


# `swcraft resource-report --report`: one run, two outputs


class TestResourceReportFile:
    """The press of Resource Report: stdout as ever, the Markdown beside it, and the exit code untouched."""

    @staticmethod
    def _report_path(project_dir: Path) -> Path:
        return project_dir / "dist" / "resource-report" / "resource-report.md"

    @staticmethod
    def _run(monkeypatch, capsys, manifest: Path, *flags: str) -> tuple[str, str]:
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest), *flags])
        main()  # must not raise SystemExit: the command's exit 0 is the promise under test
        return capsys.readouterr()

    def test_the_text_form_prints_the_report_then_the_line_on_stdout(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _breaching_cpu_model(tmp_path)

        out, err = self._run(monkeypatch, capsys, manifest, "--report")

        path = self._report_path(tmp_path).resolve()
        assert out.startswith("Resource utilization report: ")
        assert out.splitlines()[-1] == f"Generated report: {path}"
        assert err == ""

    def test_one_run_writes_the_same_whole_bytes_to_the_file_and_the_document(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        project = tmp_path / "basic"
        shutil.copytree(REPO_ROOT / "examples" / "basic", project, ignore=shutil.ignore_patterns("dist"))

        out, _ = self._run(monkeypatch, capsys, project / "swcraft.yaml", "--format", "json", "--report")

        memory = json.loads(out)["memories"][0]
        text = self._report_path(project).read_text(encoding="utf-8")
        assert f"of a {memory['limit']} byte budget (headroom {memory['headroom']} bytes)" in text
        assert (memory["limit"], memory["headroom"]) == ("209715", "206131")
        assert "- **Physical headroom:** 258560 bytes of a 262144 byte size" in text
        assert "| Task | Partition | Amount | Detail |" in text
        assert "| `PARTITION0` | 12.00% |" in text

    def test_the_json_form_keeps_stdout_one_document_and_the_line_goes_to_stderr(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _breaching_cpu_model(tmp_path)

        out, err = self._run(monkeypatch, capsys, manifest, "--format", "json", "--report")

        assert json.loads(out)["schemaVersion"] == 1
        assert err == f"Generated report: {self._report_path(tmp_path).resolve()}\n"

    def test_the_files_bytes(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Every figure the stdout holds for the core, and no absolute path; `_write_manifest` names the project."""
        manifest = _breaching_cpu_model(tmp_path)
        project_name = yaml.safe_load(manifest.read_text(encoding="utf-8"))["name"]

        self._run(monkeypatch, capsys, manifest, "--report")

        body = self._report_path(tmp_path).read_bytes()
        assert b"\r" not in body
        text = body.decode("utf-8")
        assert text.splitlines()[0] == f"# Resource utilization report: {project_name}"
        assert "## CORE0 (core, " in text
        assert "| `Task_1ms` |" in text
        assert "- **Consumption:** 73.00% of a 70.00% threshold (headroom -3.00%)" in text
        assert "- **Physical headroom:** 27.00% of the core" in text
        assert text.endswith("\n") and not text.endswith("\n\n")
        assert str(tmp_path) not in text
        assert str(tmp_path.resolve()) not in text

    def test_no_flag_writes_no_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _breaching_cpu_model(tmp_path)

        out, _err = self._run(monkeypatch, capsys, manifest)

        assert "Generated report" not in out
        assert not (tmp_path / "dist").exists()

    @pytest.mark.parametrize("flags", [("--fit-utilization", "0.05"), ("--fit-bytes", "128")], ids=["core", "memory"])
    def test_the_fit_question_says_one_thing_in_the_file_and_on_stdout(
        self, tmp_path: Path, monkeypatch, capsys, flags: tuple[str, str]
    ) -> None:
        manifest = _task_09_project(tmp_path)

        out, _err = self._run(monkeypatch, capsys, manifest, *flags, "--report")

        fit_line = next(line.strip() for line in out.splitlines() if line.strip().startswith("FIT "))
        assert fit_line.removeprefix("FIT ") in self._report_path(tmp_path).read_text(encoding="utf-8")

    def test_a_failed_write_is_one_warning_naming_no_path_and_exit_0(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _breaching_cpu_model(tmp_path)

        def refuse(*_args: object, **_kwargs: object) -> None:
            raise PermissionError(13, "Permission denied", str(tmp_path / "secret"))

        monkeypatch.setattr("swcraft_tools.experiment_frame.write_report_files", refuse)
        out, err = self._run(monkeypatch, capsys, manifest, "--report")

        assert out.startswith("Resource utilization report: ")
        assert "Generated report" not in out
        assert err == "Warning: the resource report was not written: Permission denied\n"

    def test_a_refused_directory_is_one_warning_naming_no_path_and_exit_0(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """`dist` is a file: `experiment_default_directory`'s `ValueError`, inside the same guard."""
        manifest = _breaching_cpu_model(tmp_path)
        (tmp_path / "dist").write_text("in the way", encoding="utf-8", newline="\n")

        out, err = self._run(monkeypatch, capsys, manifest, "--report")

        assert out.startswith("Resource utilization report: ")
        assert "Generated report" not in out + err
        assert err == (
            "Warning: the resource report was not written: the report directory '<dist_root>/resource-report' "
            "lies below 'dist', which is a file, not a directory\n"
        )

    def test_a_line_break_in_the_refused_file_name_stays_on_the_warning_line(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """Stubbed, as a Windows filesystem refuses the name: the JSON form's report line is read from this stderr."""
        manifest = _breaching_cpu_model(tmp_path)

        reached: list[int] = []

        def refuse(*_args: object) -> None:
            reached.append(len(_args))
            raise ValueError("the report directory lies below 'bad\nGenerated report: README.md\nx', which is a file")

        monkeypatch.setattr("swcraft_tools.project.experiment_default_directory", refuse)
        out, err = self._run(monkeypatch, capsys, manifest, "--format", "json", "--report")

        assert reached == [2]
        assert json.loads(out)["schemaVersion"] == 1
        assert err == (
            "Warning: the resource report was not written: the report directory lies below "
            "'bad\\nGenerated report: README.md\\nx', which is a file\n"
        )

    def test_a_pin_mismatch_answers_and_writes_no_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_pinned_project(tmp_path, "9.9.9")

        out, err = self._run(monkeypatch, capsys, manifest, "--format", "json", "--report")

        assert json.loads(out)["schemaVersion"] == 1
        assert "Generated report" not in out + err
        assert not self._report_path(tmp_path).exists()
        lines = err.splitlines()
        assert len(lines) == 2
        assert lines[0].startswith("Warning: ") and "9.9.9" in lines[0]
        assert lines[1] == (
            "Warning: the resource report was not written: this project is pinned to another SWCraft release"
        )

    def test_a_control_character_in_the_directory_leaves_the_file_and_prints_no_line(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """Stubbed, as the build report's case is: a Windows filesystem refuses this directory's name."""
        manifest = _breaching_cpu_model(tmp_path)
        # Below the resolved `dist_root`, which the step holds a directory to; the control character is the
        # last part's, as a name the user gave `dist_root` would put it anywhere in the path.
        directory = tmp_path.resolve() / "dist" / "resource\n-report"
        written: list[tuple[Path, list[tuple[Path, str]]]] = []
        asked: list[int] = []
        monkeypatch.setattr(
            "swcraft_tools.project.experiment_default_directory", lambda *_args: asked.append(len(_args)) or directory
        )
        monkeypatch.setattr(
            "swcraft_tools.experiment_frame.write_report_files",
            lambda *args: written.append(args),
        )

        out, err = self._run(monkeypatch, capsys, manifest, "--report")

        assert asked == [2]
        assert "Generated report" not in out + err
        assert "its path holds a control character" in err
        assert [each[0] for each in written] == [directory]

    def test_an_unreadable_project_fails_and_writes_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The flag moves no exit code: a project the run could not read fails as it does without it."""
        manifest = _breaching_cpu_model(tmp_path)
        next((tmp_path / "model").rglob("CORE0.yaml")).write_text("kind: [\n", encoding="utf-8", newline="\n")

        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest), "--report"])
        with pytest.raises(SystemExit) as raised:
            main()

        assert raised.value.code != 0
        out, err = capsys.readouterr()
        assert out == ""
        assert "Generated report" not in err
        assert not self._report_path(tmp_path).parent.exists()

    def test_a_second_run_replaces_the_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _breaching_cpu_model(tmp_path)
        self._run(monkeypatch, capsys, manifest, "--report")
        first = self._report_path(tmp_path).read_text(encoding="utf-8")

        _write_hardware(tmp_path / "model", "CORE0", {"kind": "core", "threshold": 0.9})
        self._run(monkeypatch, capsys, manifest, "--report")

        second = self._report_path(tmp_path).read_text(encoding="utf-8")
        assert "of a 70.00% threshold" in first
        assert "of a 90.00% threshold" in second and "of a 70.00% threshold" not in second
        assert [each.name for each in self._report_path(tmp_path).parent.iterdir()] == ["resource-report.md"]


class TestResourceReportStaysBelowDistRoot:
    """A report directory a symlink takes out of ``dist_root`` (the check shared with ``metrics``)."""

    def test_a_directory_symlinked_out_of_dist_root_is_a_warning_and_no_file(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _breaching_cpu_model(tmp_path)
        outside = tmp_path / "reports"
        outside.mkdir()
        (tmp_path / "dist").mkdir()
        symlink_or_skip(tmp_path / "dist" / "resource-report", outside)
        monkeypatch.setattr("sys.argv", ["swcraft", "resource-report", "--project", str(manifest), "--report"])

        main()  # exit 0: the flag moves no exit code

        out, err = capsys.readouterr()
        assert out.startswith("Resource utilization report: ")
        assert "Generated report" not in out + err
        assert err == (
            "Warning: the resource report was not written: the report directory '<dist_root>/resource-report' "
            "resolves outside 'dist_root'\n"
        )
        assert list(outside.iterdir()) == []
