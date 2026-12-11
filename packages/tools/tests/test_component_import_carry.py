"""Memory, ASIL, runnable cost, coexistence, trace links and the observed interface (``target_carry.py``)."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from component_import_support import (
    DIVERGENT_TARGET_SWC,
    TARGET_SWC_WITH_MEMORY,
    build_source_model,
    export_target,
    seed_identical_shared_definitions,
    write_source_yaml,
)
from project_support import files_of, init_project
from swcraft_tools.component_exchange import (
    ComponentImportConflictError,
    ReservedNameError,
    export_component,
    import_component,
)
from swcraft_tools.reader import read_swc_model


class TestMemoryBudgetExchange:
    def test_memory_budget_alone_is_not_a_divergence(self, tmp_path: Path) -> None:
        """A `memory` budget alone never makes the round trip divergent, which would force `--update`."""
        source_root = build_source_model(tmp_path)
        swc_file = Path(source_root) / "swc" / "body" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["memory"] = {"RAM": 2048, "ROM": 8192}
        write_source_yaml(swc_file, data)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        before = files_of(Path(source_root))

        report = import_component(str(arxml), source_root)

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(Path(source_root)) == before

    def test_update_preserves_the_target_memory_budget(self, tmp_path: Path) -> None:
        """`--update` keeps the target's budget: the imported absence means "unknown", not "zero"."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        # divergent in ports (so --update is genuinely needed) AND carrying a
        # memory budget the source ARXML knows nothing about
        divergent = copy.deepcopy(TARGET_SWC_WITH_MEMORY)
        divergent["ports"] = [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}]
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.swc_action == "updated"
        updated = read_swc_model(str(model_root))[0]
        assert updated.memory == {"RAM": 2048, "ROM": 8192}
        # everything else really was replaced by the imported definition
        assert [p.name for p in updated.ports] == ["pSpeed", "rCalib"]
        # The carry happens before the diff preview is computed, or the preview
        # advertises a destructive `memory: {...} -> {}` change that is not happening.
        assert "memory" not in report.swc_diff_preview, report.swc_diff_preview

    def test_update_report_states_the_budget_was_preserved(self, tmp_path: Path) -> None:
        """The report records the carried budget and says it came from the target project."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = copy.deepcopy(TARGET_SWC_WITH_MEMORY)
        divergent["ports"] = [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}]
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.preserved_memory == {"RAM": 2048, "ROM": 8192}
        rendered = report.render()
        assert "preserved" in rendered
        assert "RAM=2048" in rendered
        assert "ROM=8192" in rendered

    def test_update_without_a_target_budget_reports_nothing_preserved(self, tmp_path: Path) -> None:
        """No budget in the target project: the update reports nothing preserved.

        There is nothing to carry and nothing to say about it."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", DIVERGENT_TARGET_SWC)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.swc_action == "updated"
        assert report.preserved_memory == {}
        assert "preserved" not in report.render()
        assert read_swc_model(str(model_root))[0].memory == {}

    def test_created_swc_has_no_memory_budget(self, tmp_path: Path) -> None:
        """A brand-new SWC in a fresh project has no prior budget to carry.

        The created file must simply omit `memory`, not invent one."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc_action == "created"
        assert report.preserved_memory == {}
        created = project / "model" / "swc" / "components" / "TargetSwc.yaml"
        assert "memory" not in yaml.safe_load(created.read_text(encoding="utf-8"))


# SWComponent.asil across the exchange: like `memory`, the writer keeps the
# level out of ARXML, so a level alone is no divergence and `--update` carries
# the target's declaration.


_TARGET_SWC_WITH_ASIL = {
    "name": "TargetSwc",
    "type": "application",
    "ports": [
        {"name": "pSpeed", "direction": "provide", "interface": "ISpeed"},
        {"name": "rCalib", "direction": "require", "interface": "ICalib"},
    ],
    "runnables": [
        {
            "name": "TargetRunnable",
            "min_start_interval": 0.005,
            "events": [{"type": "timing", "period": 0.01}, {"type": "init"}],
        }
    ],
    "asil": "D",
}


class TestAsilExchange:
    def test_asil_alone_is_not_a_divergence(self, tmp_path: Path) -> None:
        """An `asil` alone never makes the round trip divergent: no level is written into ARXML."""
        source_root = build_source_model(tmp_path)
        swc_file = Path(source_root) / "swc" / "body" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["asil"] = "D"
        write_source_yaml(swc_file, data)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        assert "asil" not in arxml.read_text(encoding="utf-8").lower()
        before = files_of(Path(source_root))

        report = import_component(str(arxml), source_root)

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(Path(source_root)) == before

    def test_update_preserves_the_target_asil(self, tmp_path: Path) -> None:
        """`--update` keeps the target's `asil`: the imported absence means "unknown".

        The loss would be invisible to the gate: a component declaring nothing derives its
        level and `safety.component-below-requirements` stops firing.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        # divergent in ports (so --update is genuinely needed) AND carrying a
        # declared level the source ARXML knows nothing about
        divergent = copy.deepcopy(_TARGET_SWC_WITH_ASIL)
        divergent["ports"] = [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}]
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.swc_action == "updated"
        updated = read_swc_model(str(model_root))[0]
        assert updated.asil == "D"
        # everything else really was replaced by the imported definition
        assert [p.name for p in updated.ports] == ["pSpeed", "rCalib"]
        # The carry happens before the diff preview is computed, or the preview
        # advertises a destructive `asil: 'D' -> None` change (`diff_layer`
        # compares the whole `model_dump`).
        assert "asil" not in report.swc_diff_preview, report.swc_diff_preview

    def test_update_report_states_the_asil_was_preserved(self, tmp_path: Path) -> None:
        """The report records the carried level and says it came from the target project."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = copy.deepcopy(_TARGET_SWC_WITH_ASIL)
        divergent["ports"] = [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}]
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.preserved_asil == "D"
        rendered = report.render()
        assert "ASIL" in rendered
        assert "preserved" in rendered

    def test_update_without_a_target_asil_reports_nothing_preserved(self, tmp_path: Path) -> None:
        """No declaration in the target means nothing to carry and nothing to say."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", DIVERGENT_TARGET_SWC)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.swc_action == "updated"
        assert report.preserved_asil is None
        assert "ASIL" not in report.render()
        updated = read_swc_model(str(model_root))[0]
        assert updated.asil is None
        written = (model_root / "swc" / "body" / "TargetSwc.yaml").read_text(encoding="utf-8")
        assert "asil" not in written

    def test_update_preserves_a_declared_qm(self, tmp_path: Path) -> None:
        """`QM` is a value of the enum and a real declaration, distinguishable from an omission.

        So it is carried, and the file keeps saying it."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = copy.deepcopy(_TARGET_SWC_WITH_ASIL)
        divergent["asil"] = "QM"
        divergent["ports"] = [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}]
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.preserved_asil == "QM"
        assert read_swc_model(str(model_root))[0].asil == "QM"

    def test_created_swc_has_no_asil(self, tmp_path: Path) -> None:
        """A brand-new SWC in a fresh project has no prior declaration to carry.

        The created file must simply omit `asil`, not invent one."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc_action == "created"
        assert report.preserved_asil is None
        created = project / "model" / "swc" / "components" / "TargetSwc.yaml"
        assert "asil" not in yaml.safe_load(created.read_text(encoding="utf-8"))


# A runnable's budget (`wcet`, `wcet_type`) across the exchange: the export
# carries it in the component's `SWC-TIMING`, the comparison takes it as it
# stands and the file's budget wins. A file runnable stating no `wcet` (an
# export from before the writer emitted the budget) keeps the target's pair,
# carried before the comparison, so that silence is no difference; the carry
# is reported only when the file is written.


def _with_cost(document: dict[str, Any], cost: str = "250us", wcet_type: str = "gross") -> dict[str, Any]:
    costed = copy.deepcopy(document)
    costed["runnables"][0]["wcet"] = cost
    costed["runnables"][0]["wcet_type"] = wcet_type
    return costed


def _budgeted_source(tmp_path: Path, cost: str = "250us", wcet_type: str = "gross") -> tuple[str, Path]:
    """The source model with ``TargetRunnable`` budgeted, and the path of its ``TargetSwc.yaml``."""
    source_root = build_source_model(tmp_path)
    swc_file = Path(source_root) / "swc" / "body" / "TargetSwc.yaml"
    write_source_yaml(swc_file, _with_cost(yaml.safe_load(swc_file.read_text(encoding="utf-8")), cost, wcet_type))
    return source_root, swc_file


def _strip_swc_timing(arxml: Path, tmp_path: Path) -> Path:
    """*arxml* with its one ``SWC-TIMING`` removed: an export from before the writer emitted a budget."""
    text = arxml.read_text(encoding="utf-8")
    stripped, count = re.subn(r"\s*<SWC-TIMING>.*?</SWC-TIMING>", "", text, flags=re.DOTALL)
    assert count == 1, count
    assert "TIMING" not in stripped.replace("TIMING-EVENT", "")
    target = tmp_path / "TargetSwc_without_timing.arxml"
    target.write_text(stripped, encoding="utf-8", newline="\n")
    return target


class TestRunnableCostExchange:
    def test_a_cost_alone_is_not_a_divergence(self, tmp_path: Path) -> None:
        """The export carries the budget, and reading it back diverges nothing.

        The component's ``SWC-TIMING`` carries it (``CSE-CODE`` 0 is 1 us, TPS GST R4.3.0
        Table 4.92) and the importer reads it back to the same text.
        """
        source_root = build_source_model(tmp_path)
        swc_file = Path(source_root) / "swc" / "body" / "TargetSwc.yaml"
        write_source_yaml(swc_file, _with_cost(yaml.safe_load(swc_file.read_text(encoding="utf-8"))))
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        exported = arxml.read_text(encoding="utf-8")
        assert "<SHORT-NAME>TargetSwc_Timing</SHORT-NAME>" in exported
        assert "<CSE-CODE>0</CSE-CODE>" in exported and "<CSE-CODE-FACTOR>250</CSE-CODE-FACTOR>" in exported
        before = files_of(Path(source_root))

        report = import_component(str(arxml), source_root)

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(Path(source_root)) == before

    @pytest.mark.parametrize("update", [False, True], ids=["default", "update=True"])
    def test_an_export_without_budgets_is_no_difference_and_writes_nothing(self, tmp_path: Path, update: bool) -> None:
        """A file runnable stating no ``wcet`` keeps the target's pair, carried before the comparison.

        The stripped export compares ``unchanged`` with and without ``--update``: no file
        rewritten and no ``WCET preserved`` line, which names a carry only where a file is written.
        """
        source_root, _ = _budgeted_source(tmp_path)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        stripped = _strip_swc_timing(arxml, tmp_path)
        before = files_of(Path(source_root))

        report = import_component(str(stripped), source_root, update=update)

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert report.preserved_costs == {}
        assert "WCET" not in report.render()
        assert files_of(Path(source_root)) == before

    def test_the_files_budget_differing_from_the_targets_is_a_difference(self, tmp_path: Path) -> None:
        """The file's budget wins: a different one is a conflict, and under ``--update`` it is written."""
        source_root, swc_file = _budgeted_source(tmp_path, "850ns", "net")
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        write_source_yaml(swc_file, _with_cost(yaml.safe_load(swc_file.read_text(encoding="utf-8")), "1200us", "gross"))
        before = files_of(Path(source_root))

        with pytest.raises(ComponentImportConflictError, match="SWC 'TargetSwc' already exists"):
            import_component(str(arxml), source_root)
        assert files_of(Path(source_root)) == before

        report = import_component(str(arxml), source_root, update=True)

        assert report.swc_action == "updated"
        assert "wcet" in report.swc_diff_preview, report.swc_diff_preview
        assert report.preserved_costs == {}
        assert "WCET" not in report.render()
        updated = next(s for s in read_swc_model(source_root) if s.name == "TargetSwc")
        assert (updated.runnables[0].wcet, updated.runnables[0].wcet_type) == ("850ns", "net")

    def test_a_runnable_only_the_file_has_takes_the_files_budget(self, tmp_path: Path) -> None:
        """A runnable the target does not declare has no budget to keep: the file's is written."""
        source_root, _ = _budgeted_source(tmp_path, "3ms", "gross")
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", DIVERGENT_TARGET_SWC)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        assert report.preserved_costs == {}
        assert "WCET" not in report.render()
        updated = read_swc_model(str(model_root))[0]
        assert (updated.runnables[0].wcet, updated.runnables[0].wcet_type) == ("3ms", "gross")

    def test_update_preserves_and_reports_the_target_runnables_cost(self, tmp_path: Path) -> None:
        """An export with no budget and another change: ``--update`` writes the target's pair and names it.

        The port difference makes the action ``updated``, the one case the ``WCET preserved``
        line reports.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = _with_cost(_TARGET_SWC_WITH_ASIL)
        divergent["ports"] = [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}]
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.swc_action == "updated"
        updated = read_swc_model(str(model_root))[0]
        assert (updated.runnables[0].wcet, updated.runnables[0].wcet_type) == ("250us", "gross")
        assert [p.name for p in updated.ports] == ["pSpeed", "rCalib"]
        assert "wcet" not in report.swc_diff_preview, report.swc_diff_preview
        assert report.preserved_costs == {"TargetRunnable": "250us"}
        assert "WCET preserved from the target project (not carried by the source ARXML): TargetRunnable=250us" in (
            report.render()
        )

    def test_a_composition_claiming_the_timing_name_refuses_the_import_with_nothing_written(
        self, tmp_path: Path
    ) -> None:
        """The budgeted component emits ``TargetSwc_Timing``; a composition claiming it is refused first."""
        source_root, _ = _budgeted_source(tmp_path)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        project = init_project(tmp_path / "proj")
        write_source_yaml(
            project / "model" / "compositions" / "TargetSwc_Timing.yaml",
            {"name": "TargetSwc_Timing", "title": "A composition claiming the generated timing name"},
        )
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="SWC-TIMING name auto-generated for 'TargetSwc'"):
            import_component(str(arxml), str(project / "model"))

        assert files_of(project / "model") == before

    def test_a_budget_carried_from_the_target_claims_the_timing_name_too(self, tmp_path: Path) -> None:
        """A budget carried from the target emits ``TargetSwc_Timing`` too; the guard judges it after the carry."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", _with_cost(_TARGET_SWC_WITH_ASIL))
        write_source_yaml(
            model_root / "compositions" / "TargetSwc_Timing.yaml",
            {"name": "TargetSwc_Timing", "title": "A composition claiming the generated timing name"},
        )
        before = files_of(model_root)

        with pytest.raises(ReservedNameError, match="SWC-TIMING name auto-generated for 'TargetSwc'"):
            import_component(str(arxml), str(model_root), update=True)

        assert files_of(model_root) == before

    def test_the_same_runnables_budget_type_alone_differing_is_a_difference(self, tmp_path: Path) -> None:
        """``wcet_type`` is compared on its own: the same ``wcet`` with another type is a difference."""
        source_root, swc_file = _budgeted_source(tmp_path, "850ns", "net")
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        write_source_yaml(swc_file, _with_cost(yaml.safe_load(swc_file.read_text(encoding="utf-8")), "850ns", "gross"))
        before = files_of(Path(source_root))

        with pytest.raises(ComponentImportConflictError, match="SWC 'TargetSwc' already exists"):
            import_component(str(arxml), source_root)
        assert files_of(Path(source_root)) == before

        report = import_component(str(arxml), source_root, update=True)

        assert report.swc_action == "updated"
        assert "wcet_type" in report.swc_diff_preview, report.swc_diff_preview
        assert report.preserved_costs == {}
        updated = next(s for s in read_swc_model(source_root) if s.name == "TargetSwc")
        assert (updated.runnables[0].wcet, updated.runnables[0].wcet_type) == ("850ns", "net")

    def test_a_budgeted_runnable_the_file_removes_is_removed_with_its_budget(self, tmp_path: Path) -> None:
        """A target budget is carried by runnable name, so a runnable the file drops goes with its budget."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = _with_cost(_TARGET_SWC_WITH_ASIL)
        divergent["runnables"].append({**divergent["runnables"][0], "name": "GoneRunnable"})
        divergent["runnables"][0].pop("wcet")
        divergent["runnables"][0].pop("wcet_type")
        divergent["runnables"][1]["events"] = [{"type": "init"}]
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        assert report.preserved_costs == {}
        assert "WCET" not in report.render()
        updated = read_swc_model(str(model_root))[0]
        assert [(r.name, r.wcet, r.wcet_type) for r in updated.runnables] == [("TargetRunnable", None, None)]

    def test_update_without_a_target_cost_reports_nothing(self, tmp_path: Path) -> None:
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", DIVERGENT_TARGET_SWC)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.swc_action == "updated"
        assert report.preserved_costs == {}
        assert "WCET" not in report.render()
        written = (model_root / "swc" / "body" / "TargetSwc.yaml").read_text(encoding="utf-8")
        assert "wcet" not in written


# The port's `measures` and the data element's `asil`, on the terms of `asil`
# and `memory`. A shared interface has no `--update` exit, so a rated element
# that made it diverge would block `swcraft import component` for every
# component sharing that interface.


_TARGET_SWC_WITH_MEASURES = {
    "name": "TargetSwc",
    "type": "application",
    "ports": [
        {"name": "pSpeed", "direction": "provide", "interface": "ISpeed"},
        {
            "name": "rCalib",
            "direction": "require",
            "interface": "ICalib",
            "measures": {"Calib": "End-to-end protection profile 4."},
        },
    ],
    "runnables": [
        {
            "name": "TargetRunnable",
            "min_start_interval": 0.005,
            "events": [{"type": "timing", "period": 0.01}, {"type": "init"}],
        }
    ],
}


def _measures_of_port(model_root: Path, port_name: str) -> object:
    swc = read_swc_model(str(model_root))[0]
    for port in swc.ports:
        if port.name == port_name:
            return port.measures
    raise AssertionError(f"no port {port_name!r}")


class TestTheCoexistenceDeclarationsExchange:
    def test_measures_alone_are_not_a_divergence(self, tmp_path: Path) -> None:
        """A declared measure alone never makes the round trip divergent: no ARXML byte carries one."""
        source_root = build_source_model(tmp_path)
        swc_file = Path(source_root) / "swc" / "body" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        for port in data["ports"]:
            if port["name"] == "rCalib":
                port["measures"] = {"Calib": "End-to-end protection profile 4."}
        write_source_yaml(swc_file, data)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        assert "measures" not in arxml.read_text(encoding="utf-8").lower()
        before = files_of(Path(source_root))

        report = import_component(str(arxml), source_root)

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(Path(source_root)) == before

    def test_a_rated_shared_interface_is_not_a_divergence_and_does_not_abort(self, tmp_path: Path) -> None:
        """A rated data element on a shared interface is reused, not a conflict.

        A shared interface has no `--update` exit: without the projection blanking `asil`
        the import would abort for every component sharing the interface.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        iface_file = model_root / "interfaces" / "ISpeed.yaml"
        iface = yaml.safe_load(iface_file.read_text(encoding="utf-8"))
        iface["data_elements"][0]["asil"] = "D"
        write_source_yaml(iface_file, iface)

        report = import_component(str(arxml), str(model_root))

        assert "ISpeed" in report.reused_interfaces
        assert yaml.safe_load(iface_file.read_text(encoding="utf-8"))["data_elements"][0]["asil"] == "D"

    def test_update_preserves_the_target_measures_and_reports_them(self, tmp_path: Path) -> None:
        """`memory`'s rule one level down, and never silent."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = copy.deepcopy(_TARGET_SWC_WITH_MEASURES)
        divergent["ports"][0] = {"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}
        divergent["runnables"] = []
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        assert _measures_of_port(model_root, "rCalib") == {"Calib": "End-to-end protection profile 4."}
        assert report.preserved_measures == {"rCalib": {"Calib": "End-to-end protection profile 4."}}
        rendered = report.render()
        assert "MEASURES preserved" in rendered
        # Carried BEFORE the mandatory diff preview, or the preview advertises a
        # destructive change that is not happening.
        assert "measures" not in report.swc_diff_preview, report.swc_diff_preview

    def test_update_without_target_measures_reports_nothing(self, tmp_path: Path) -> None:
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", DIVERGENT_TARGET_SWC)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.preserved_measures == {}
        assert report.dropped_measures == []
        assert "MEASURES" not in report.render()

    def test_a_port_the_export_no_longer_declares_carries_nothing_and_the_preview_says_so(self, tmp_path: Path) -> None:
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = copy.deepcopy(_TARGET_SWC_WITH_MEASURES)
        divergent["ports"].append(
            {
                "name": "rGone",
                "direction": "require",
                "interface": "ICalib",
                "measures": {"Calib": "Plausibility check."},
            }
        )
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(model_root), update=True)

        assert "rGone" not in [port.name for port in read_swc_model(str(model_root))[0].ports]
        assert report.preserved_measures == {"rCalib": {"Calib": "End-to-end protection profile 4."}}
        assert any("rGone" in line and "no longer declares it" in line for line in report.dropped_measures)
        assert "MEASURES NOT carried" in report.render()

    def test_a_port_the_export_flips_to_provide_carries_nothing_and_the_preview_says_so(self, tmp_path: Path) -> None:
        """The map is dropped and the drop is named.

        Carrying it there would mint `safety.measure-on-provide-port` in a
        file the user never wrote, so the map is dropped and the drop is named."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = copy.deepcopy(_TARGET_SWC_WITH_MEASURES)
        # The export declares `pSpeed` as a PROVIDE port; the target has it as a
        # require port carrying a measure, so the update flips it.
        divergent["ports"][0] = {
            "name": "pSpeed",
            "direction": "require",
            "interface": "ISpeed",
            "measures": {"Speed": "Range check."},
        }
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(model_root), update=True)

        assert _measures_of_port(model_root, "pSpeed") == {}
        assert "pSpeed" not in report.preserved_measures
        assert any(
            "pSpeed" in line and "flips it from 'require' to 'provide'" in line for line in report.dropped_measures
        )


# The target's trace links, carried across a replacement. An export has no
# place for a link (requirements are integrator-owned and never exported), so
# an imported component, port or runnable always says `satisfies: []`, meaning
# "unknown". The projections blank `satisfies` so a link never makes a round
# trip diverge; the replacement path carries the target's links by site.


def _linked_target() -> dict[str, object]:
    """``_TARGET_SWC_WITH_MEASURES`` with a link on the component, a port and the runnable."""
    linked = copy.deepcopy(_TARGET_SWC_WITH_MEASURES)
    linked["satisfies"] = ["REQ_SWC@1"]
    linked["ports"][1]["satisfies"] = ["REQ_PORT@2"]
    linked["runnables"][0]["satisfies"] = ["REQ_RUN@1"]
    return linked


class TestTheTraceLinksExchange:
    def test_a_linked_component_reimported_from_its_own_export_is_unchanged(self, tmp_path: Path) -> None:
        source_root = build_source_model(tmp_path)
        swc_file = Path(source_root) / "swc" / "body" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["satisfies"] = ["REQ_SWC@1"]
        data["ports"][0]["satisfies"] = ["REQ_PORT@2"]
        data["runnables"][0]["satisfies"] = ["REQ_RUN@1"]
        write_source_yaml(swc_file, data)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        assert "REQ_" not in arxml.read_text(encoding="utf-8")
        before = files_of(Path(source_root))

        report = import_component(str(arxml), source_root)

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(Path(source_root)) == before

    def test_an_interface_carrying_links_is_reused_not_diverged(self, tmp_path: Path) -> None:
        """A shared interface has no ``--update`` exit: a link on it must never abort the import."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        iface_file = model_root / "interfaces" / "ISpeed.yaml"
        iface = yaml.safe_load(iface_file.read_text(encoding="utf-8"))
        iface["satisfies"] = ["REQ_SIGNAL@1"]
        write_source_yaml(iface_file, iface)

        report = import_component(str(arxml), str(model_root))

        assert "ISpeed" in report.reused_interfaces
        assert yaml.safe_load(iface_file.read_text(encoding="utf-8"))["satisfies"] == ["REQ_SIGNAL@1"]

    def test_update_keeps_the_components_a_ports_and_a_runnables_links(self, tmp_path: Path) -> None:
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = _linked_target()
        divergent["ports"][0] = {"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        (swc,) = read_swc_model(str(model_root))
        assert swc.satisfies == ["REQ_SWC@1"]
        assert {port.name: port.satisfies for port in swc.ports}["rCalib"] == ["REQ_PORT@2"]
        assert {runnable.name: runnable.satisfies for runnable in swc.runnables}["TargetRunnable"] == ["REQ_RUN@1"]
        assert report.preserved_links == {
            "component": ["REQ_SWC@1"],
            "port 'rCalib'": ["REQ_PORT@2"],
            "runnable 'TargetRunnable'": ["REQ_RUN@1"],
        }
        assert report.dropped_links == []
        assert "LINKS preserved from the target project" in report.render()
        # Carried before the mandatory diff preview, so the preview advertises no lost link.
        assert "satisfies" not in report.swc_diff_preview, report.swc_diff_preview

    def test_a_link_on_a_port_the_export_removed_is_dropped_with_its_reason(self, tmp_path: Path) -> None:
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = _linked_target()
        divergent["ports"].append(
            {"name": "rGone", "direction": "require", "interface": "ICalib", "satisfies": ["REQ_GONE@1"]}
        )
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(model_root), update=True)

        assert "rGone" not in [port.name for port in read_swc_model(str(model_root))[0].ports]
        assert any("rGone" in line and "REQ_GONE@1" in line for line in report.dropped_links), report.dropped_links
        assert "LINKS NOT carried from the target project" in report.render()

    def test_a_fresh_import_writes_no_link(self, tmp_path: Path) -> None:
        _source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"

        report = import_component(str(arxml), str(model_root))

        assert report.swc_action == "created"
        (swc,) = read_swc_model(str(model_root))
        assert swc.satisfies == []
        assert all(port.satisfies == [] for port in swc.ports)
        assert all(runnable.satisfies == [] for runnable in swc.runnables)
        assert report.preserved_links == {}
        assert "LINKS" not in report.render()


class TestTheCarryComparesThePortAndNotOnlyItsName:
    """`carry_target_measures` at the unit level.

    Called directly: two cases need an incoming component the exporter cannot produce,
    the third a target port shape no round trip reaches. An imported port's `measures`
    is always empty, so there is no rule for an incoming port that declares one.
    """

    @staticmethod
    def _pair(target_port: dict[str, object], incoming_port: dict[str, object]):
        from swcraft_tools.component_exchange.target_carry import carry_target_measures
        from swcraft_tools.schema import Port, SWComponent

        target = SWComponent(name="Swc", type="application", ports=[Port(**target_port)])
        incoming = SWComponent(name="Swc", type="application", ports=[Port(**incoming_port)])
        return carry_target_measures(target, incoming)

    def test_a_port_re_pointed_to_another_interface_carries_nothing(self) -> None:
        """A measure names a data element of the port's own interface, so a re-pointed port carries nothing.

        Matching on name and direction alone would carry the old keys and write a file `check-model` refuses with
        `safety.measure-unknown-element`.
        """
        carried, preserved, dropped = self._pair(
            {"name": "rSig", "direction": "require", "interface": "ISpeed", "measures": {"speed": "E2E"}},
            {"name": "rSig", "direction": "require", "interface": "IOther"},
        )

        assert carried.ports[0].measures == {}
        assert preserved == {}
        assert any("rSig" in line and "IOther" in line and "ISpeed" in line for line in dropped)

    def test_a_provide_port_that_ALREADY_carried_a_map_keeps_it(self) -> None:
        """A provide port that already carried a map keeps it: nothing flipped, so nothing is dropped.

        The map is the integrator's own `safety.measure-on-provide-port` finding.
        """
        carried, preserved, dropped = self._pair(
            {"name": "pSpeed", "direction": "provide", "interface": "ISpeed", "measures": {"speed": "E2E"}},
            {"name": "pSpeed", "direction": "provide", "interface": "ISpeed"},
        )

        assert carried.ports[0].measures == {"speed": "E2E"}
        assert preserved == {"pSpeed": {"speed": "E2E"}}
        assert dropped == []

    def test_a_flip_towards_require_carries_nothing_either(self) -> None:
        """A flip towards require drops the map too.

        Carried onto the `require` port the map would close `safety.consumer-above-element`
        for every key in a file the integrator never wrote; an import may not answer a
        safety finding on the user's behalf, so any direction flip drops, and says so.
        """
        carried, preserved, dropped = self._pair(
            {"name": "pSpeed", "direction": "provide", "interface": "ISpeed", "measures": {"speed": "E2E"}},
            {"name": "pSpeed", "direction": "require", "interface": "ISpeed"},
        )

        assert carried.ports[0].measures == {}
        assert preserved == {}
        assert any("pSpeed" in line and "'provide' to 'require'" in line for line in dropped)


# A port's `observed_interface`, on `measures`' terms. The model importer
# writes it on an external stub's ports only, and a stub is never exported; a
# declared component may still carry one (a hand edit), where it is inert. No
# ARXML carries it, so without the projection blanking it such a component
# would diverge against its own unchanged export.


def _hint_target_port(source_root: str, port_name: str, hint: str) -> None:
    swc_file = Path(source_root) / "swc" / "body" / "TargetSwc.yaml"
    data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
    for port in data["ports"]:
        if port["name"] == port_name:
            port["observed_interface"] = hint
    write_source_yaml(swc_file, data)


class TestAnObservedInterfaceIsNotExchanged:
    def test_a_hint_alone_is_not_a_divergence(self, tmp_path: Path) -> None:
        source_root = build_source_model(tmp_path)
        _hint_target_port(source_root, "pSpeed", "ISpeed")
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        assert "observed" not in arxml.read_text(encoding="utf-8").lower()
        before = files_of(Path(source_root))

        report = import_component(str(arxml), source_root)

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(Path(source_root)) == before

    def test_an_update_does_not_carry_the_hint_and_the_preview_names_its_loss(self, tmp_path: Path) -> None:
        """Unlike `measures`, an update does not carry the hint, and the mandatory preview names its loss.

        The hint is inert on a declared owner, so a carried copy would protect nothing.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = copy.deepcopy(_TARGET_SWC_WITH_MEASURES)
        divergent["ports"] = [
            {"name": "pSpeed", "direction": "provide", "interface": "ISpeed", "observed_interface": "ISpeed"},
            {"name": "rCalib", "direction": "require", "interface": "ICalib"},
        ]
        divergent["runnables"] = []
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        written = yaml.safe_load((model_root / "swc" / "body" / "TargetSwc.yaml").read_text(encoding="utf-8"))
        assert all("observed_interface" not in port for port in written["ports"]), written["ports"]
        assert "observed_interface" in report.swc_diff_preview, report.swc_diff_preview

    def test_the_projection_blanks_the_hint_and_keeps_every_other_port_field(self) -> None:
        from swcraft_tools.component_exchange.divergence import projected_swc
        from swcraft_tools.schema import Port, SWComponent

        hinted = SWComponent(
            name="Swc",
            type="application",
            ports=[Port(name="pSig", direction="provide", interface="ISig", observed_interface="IOther")],
        )

        (port,) = projected_swc(hinted).ports
        assert port.observed_interface is None
        assert (port.name, port.direction, port.interface) == ("pSig", "provide", "ISig")
