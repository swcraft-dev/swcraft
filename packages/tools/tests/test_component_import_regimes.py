"""Access lists and the marked, replace-flag and carried regimes of an import (``capabilities.py``)."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from component_import_support import (
    TARGET_SWC_WITH_MEMORY,
    build_source_model,
    export_target,
    export_with_foreign_access,
    report_fields_without_paths,
    seed_identical_shared_definitions,
    send_point_xml,
    write_source_yaml,
)
from project_support import files_of, init_project
from swcraft_tools.capability_markers import ACCESS_POINTS, DATA_TYPES
from swcraft_tools.component_exchange import (
    ComponentImportConflictError,
    LossyComponentImportError,
    ReservedNameError,
    export_component,
    import_component,
    plan_component_import,
)
from swcraft_tools.reader import read_swc_model
from swcraft_tools.validator import (
    check_name_uniqueness,
)
from swcraft_tools.writer.arxml_generation import (
    WRITE_ACCESS_PREFIX,
    access_point_name,
)

# The runnable's three access lists across the exchange. The writer emits the
# access points and marks the behaviour it emitted them for, so the comparison
# is regime-dependent: `marked` and `replace-flag` compare the lists (sorted),
# `carried` nulls them on both sides, which is what an unmarked older or
# foreign export gets. An export carrying the containers lands its points on a
# `created` SWC, and a duplicated pair collapses to one entry as a report line
# rather than a blocking skip.

_TARGET_ACCESSES: dict[str, Any] = {
    "reads": [{"port": "rSpeedIn", "element": "speed"}, {"port": "rSpeedIn", "element": "pose", "by": "value"}],
    "writes": [{"port": "pSpeed", "element": "speed"}],
    "calls": [{"port": "rCalib", "operation": "SetOffset"}],
}


#: The other side of the `marked` regime: a set of entries that differs from
#: :data:`_TARGET_ACCESSES` in every list, so a replacement removes named
#: entries rather than shuffling them.
_OTHER_ACCESSES: dict[str, Any] = {
    "reads": [{"port": "rSpeedIn", "element": "pose"}],
    "writes": [{"port": "pSpeed", "element": "pose"}],
    "calls": [],
}


def _declare_accesses_on_target(
    model_root: Path, group: str = "body", *, accesses: dict[str, Any] | None = None
) -> Path:
    """Give `TargetSwc` a require port on `ISpeed` and *accesses* on `TargetRunnable`, in its YAML.

    `group` is `body` in the source fixture and `components` in an imported one. `accesses`
    defaults to :data:`_TARGET_ACCESSES`; `{}` adds the port alone, whose export carries
    no access point and so no marker: the only way to drive the `carried` regime from
    the exchange's own writer.
    """
    swc_file = model_root / "swc" / group / "TargetSwc.yaml"
    data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
    # idempotent in the port: a target seeded from an export that already
    # carries `rSpeedIn` would otherwise declare it twice
    if not any(port["name"] == "rSpeedIn" for port in data["ports"]):
        data["ports"].append({"name": "rSpeedIn", "direction": "require", "interface": "ISpeed"})
    data["runnables"][0].update(copy.deepcopy(_TARGET_ACCESSES if accesses is None else accesses))
    write_source_yaml(swc_file, data)
    return swc_file


def _export_with_send_points(tmp_path: Path, *points: str) -> Path:
    """The TargetSwc export with a DATA-SEND-POINTS container spliced into its runnable, at the writer's paths."""
    _, arxml = export_target(tmp_path)
    anchor = "<SYMBOL>TargetRunnable</SYMBOL>"
    text = arxml.read_text(encoding="utf-8")
    assert text.count(anchor) == 1
    text = text.replace(anchor, anchor + "<DATA-SEND-POINTS>" + "".join(points) + "</DATA-SEND-POINTS>")
    arxml.write_text(text, encoding="utf-8", newline="\n")
    return arxml


def _plain_then_send_points(tmp_path: Path, *points: str) -> tuple[Path, Path]:
    """Return (the plain export copied to `plain.arxml`, the send-point export), built in that order.

    Both helpers write `tmp_path / "TargetSwc.arxml"`; the other order overwrites the
    send-point file with the plain one.
    """
    _source_root, exported = export_target(tmp_path)
    plain = tmp_path / "plain.arxml"
    plain.write_bytes(exported.read_bytes())
    return plain, _export_with_send_points(tmp_path, *points)


class TestAccessListsAcrossTheExchange:
    def test_declared_accesses_alone_are_not_a_divergence(self, tmp_path: Path) -> None:
        """Declared accesses alone are not a divergence.

        The source declares every list, exports itself and re-imports the
        result: a full no-op, exactly as the `memory` budget's case is."""
        source_root = build_source_model(tmp_path)
        _declare_accesses_on_target(Path(source_root))
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        before = files_of(Path(source_root))

        report = import_component(str(arxml), source_root)

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(Path(source_root)) == before

    def test_a_target_with_declared_accesses_is_unchanged_never_conflict_and_needs_no_update(
        self, tmp_path: Path
    ) -> None:
        """The export carries no lists and the target does: ``unchanged``, no conflict.

        A conflict's only exit, `--update`, would rewrite the runnable without its lists.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        import_component(str(arxml), str(model_root))
        # the target's own ports/interfaces are now the export's; add the
        # require port and the lists the way an architect would
        _declare_accesses_on_target(model_root, group="components")
        # the export must carry the same require port, or the port list is
        # the representable difference
        _declare_accesses_on_target(Path(source_root))
        export_component(source_root, "TargetSwc", str(arxml))
        before = files_of(model_root)

        planned = plan_component_import(str(arxml), str(model_root))
        report = import_component(str(arxml), str(model_root))

        assert planned.report.swc_action == "unchanged"
        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(model_root) == before
        runnable = read_swc_model(str(model_root))[0].runnables[0]
        assert [(r.port, r.element, r.by) for r in runnable.reads] == [
            ("rSpeedIn", "speed", None),
            ("rSpeedIn", "pose", "value"),
        ]
        assert [(w.port, w.element) for w in runnable.writes] == [("pSpeed", "speed")]
        assert [(c.port, c.operation) for c in runnable.calls] == [("rCalib", "SetOffset")]

    def test_a_representable_divergence_names_the_lists_among_what_is_ignored(self, tmp_path: Path) -> None:
        """A genuine divergence still conflicts, and names the lists among what is ignored.

        Its message tells the reader that the access lists were already ignored by the comparison."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        import_component(str(arxml), str(model_root))
        swc_file = model_root / "swc" / "components" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["runnables"][0]["min_start_interval"] = 0.02
        data["runnables"][0]["writes"] = [{"port": "pSpeed", "element": "speed"}]
        write_source_yaml(swc_file, data)

        with pytest.raises(ComponentImportConflictError) as exc:
            import_component(str(arxml), str(model_root))

        assert "SWC 'TargetSwc' already exists in the target project and diverges" in str(exc.value)
        assert "reads/writes/calls" in str(exc.value)

    def test_an_export_carrying_accesses_onto_a_component_the_project_has_is_unchanged_and_lands_none(
        self, tmp_path: Path
    ) -> None:
        """An unmarked export's points onto a component the project has: ``unchanged``, none landed.

        An unmarked export's lists are no part of the comparison, so nothing is reported.
        """
        # The plain export first, copied aside: both helpers write one path, and
        # building the send-point export first leaves `first` without a point.
        plain, first = _plain_then_send_points(tmp_path, send_point_xml("W_pSpeed_speed", "pSpeed", "speed"))
        assert "DATA-SEND-POINTS" in first.read_text(encoding="utf-8")
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        assert import_component(str(plain), str(model_root)).swc_action == "created"
        before = files_of(model_root)

        report = import_component(str(first), str(model_root))

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(model_root) == before
        assert read_swc_model(str(model_root))[0].runnables[0].writes == []
        assert report.access_collapse_lines == []

    def test_update_preserves_the_target_access_lists_when_the_export_is_unmarked(self, tmp_path: Path) -> None:
        """The `carried` regime end to end: `--update` keeps the target runnable's lists.

        With an unmarked export and no `--replace-access-lists`, its silence about the
        lists means "unknown", and the carry happens before the preview is rendered, so
        the preview advertises no removal. The source declares the require port and no
        list, so its export is unmarked.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        import_component(str(arxml), str(model_root))
        _declare_accesses_on_target(model_root, group="components")
        # the export carries the same require port (so the ports are not the
        # divergence) and NO list of its own (so it is unmarked), plus a
        # different interval, which is the representable difference that makes
        # `--update` genuinely needed
        _declare_accesses_on_target(Path(source_root), accesses={})
        export_component(source_root, "TargetSwc", str(arxml))
        swc_file = model_root / "swc" / "components" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["runnables"][0]["min_start_interval"] = 0.02
        write_source_yaml(swc_file, data)
        before = files_of(model_root)

        preview = import_component(str(arxml), str(model_root), update=True, dry_run=True)

        assert preview.swc_action == "updated"
        assert files_of(model_root) == before
        assert "min_start_interval" in preview.swc_diff_preview
        for key in ("reads", "writes", "calls"):
            assert key not in preview.swc_diff_preview, (key, preview.swc_diff_preview)
        assert preview.preserved_access_lists == {"TargetRunnable": {"reads": 2, "writes": 1, "calls": 1}}
        assert preview.access_list_regime == "carried"

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        assert report.access_list_regime == "carried"
        assert report.preserved_access_lists == preview.preserved_access_lists
        rendered = report.render()
        assert "ACCESS LISTS preserved from the target project" in rendered
        assert "TargetRunnable: reads=2, writes=1, calls=1" in rendered
        assert "--replace-access-lists" in rendered
        updated = read_swc_model(str(model_root))[0]
        # the representable difference really was replaced by the export's
        assert updated.runnables[0].min_start_interval == 0.005
        assert [p.name for p in updated.ports] == ["pSpeed", "rCalib", "rSpeedIn"]
        runnable = updated.runnables[0]
        assert [(r.port, r.element, r.by) for r in runnable.reads] == [
            ("rSpeedIn", "speed", None),
            ("rSpeedIn", "pose", "value"),
        ]
        assert [(w.port, w.element) for w in runnable.writes] == [("pSpeed", "speed")]
        assert [(c.port, c.operation) for c in runnable.calls] == [("rCalib", "SetOffset")]

    def test_update_takes_the_export_lists_when_it_carries_any(self, tmp_path: Path) -> None:
        """An export that speaks about a runnable's accesses is the truth: the target's lists are replaced.

        Nothing is preserved and the report says nothing was.
        """
        plain, arxml = _plain_then_send_points(tmp_path, send_point_xml("W_pSpeed_speed", "pSpeed", "speed"))
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        import_component(str(plain), str(model_root))
        # the added require port is the representable divergence; the target's
        # lists ride on it and on the ports the export declares
        _declare_accesses_on_target(model_root, group="components")

        preview = import_component(str(arxml), str(model_root), update=True, dry_run=True)

        assert preview.swc_action == "updated"
        assert preview.preserved_access_lists == {}
        for key in ("reads", "calls"):
            assert key in preview.swc_diff_preview, (key, preview.swc_diff_preview)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.preserved_access_lists == {}
        assert "ACCESS LISTS preserved" not in report.render()
        runnable = read_swc_model(str(model_root))[0].runnables[0]
        assert [(w.port, w.element) for w in runnable.writes] == [("pSpeed", "speed")]
        assert (runnable.reads, runnable.calls) == ([], [])

    def test_update_preserves_per_runnable_and_a_removed_runnable_takes_its_lists_with_it(self, tmp_path: Path) -> None:
        """The unit of the rule is the runnable name: a runnable the export drops goes with its lists.

        Only the runnable that had lists to carry is reported.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        import_component(str(arxml), str(model_root))
        swc_file = _declare_accesses_on_target(model_root, group="components")
        # The source declares the require port and NO list, so its export is
        # unmarked and the regime is `carried`.
        _declare_accesses_on_target(Path(source_root), accesses={})
        export_component(source_root, "TargetSwc", str(arxml))
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["runnables"].append(
            {"name": "ExtraRun", "min_start_interval": 0.01, "writes": [{"port": "pSpeed", "element": "pose"}]}
        )
        write_source_yaml(swc_file, data)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        assert report.access_list_regime == "carried"
        assert report.preserved_access_lists == {"TargetRunnable": {"reads": 2, "writes": 1, "calls": 1}}
        assert "ExtraRun" in report.swc_diff_preview
        updated = read_swc_model(str(model_root))[0]
        assert [r.name for r in updated.runnables] == ["TargetRunnable"]
        assert len(updated.runnables[0].reads) == 2

    def test_update_of_a_target_without_lists_reports_nothing_preserved(self, tmp_path: Path) -> None:
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        divergent = copy.deepcopy(TARGET_SWC_WITH_MEMORY)
        del divergent["memory"]
        divergent["runnables"][0]["min_start_interval"] = 0.02
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", divergent)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        assert report.preserved_access_lists == {}
        assert "preserved" not in report.render()

    def test_an_export_carrying_a_duplicated_access_imports_with_a_report_line(self, tmp_path: Path) -> None:
        """Two send points naming the same (port, element) collapse to one `writes` entry with a report line.

        Never a skip: a non-deferred skip aborts the import, and the collapse loses no
        model content.
        """
        arxml = _export_with_send_points(
            tmp_path,
            send_point_xml("W_pSpeed_speed", "pSpeed", "speed"),
            send_point_xml("W_pSpeed_speed_1", "pSpeed", "speed"),
            send_point_xml("W_pSpeed_pose", "pSpeed", "pose"),
        )
        project = init_project(tmp_path / "proj")
        model_root = project / "model"

        report = import_component(str(arxml), str(model_root))

        assert report.swc_action == "created"
        # an import always carries the deferred-tag lines (the writer's
        # SWC-IMPLEMENTATION); no access point is among them, and none aborted
        assert not [line for line in report.skip_lines if "VARIABLE-ACCESS" in line]
        assert len(report.access_collapse_lines) == 1
        (line,) = report.access_collapse_lines
        assert "W_pSpeed_speed_1" in line and "pSpeed" in line
        assert "Collapsed duplicate access points:" in report.render()
        runnable = read_swc_model(str(model_root))[0].runnables[0]
        assert [(w.port, w.element) for w in runnable.writes] == [("pSpeed", "speed"), ("pSpeed", "pose")]
        assert runnable.reads == [] and runnable.calls == []
        written = (model_root / "swc" / "components" / "TargetSwc.yaml").read_text(encoding="utf-8")
        assert "W_pSpeed" not in written

    def test_an_export_without_duplicates_reports_no_collapse(self, tmp_path: Path) -> None:
        arxml = _export_with_send_points(tmp_path, send_point_xml("W_pSpeed_speed", "pSpeed", "speed"))
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.access_collapse_lines == []
        assert "Collapsed duplicate access points" not in report.render()

    def test_the_dry_run_plans_the_same_collapse(self, tmp_path: Path) -> None:
        arxml = _export_with_send_points(
            tmp_path,
            send_point_xml("W_pSpeed_speed", "pSpeed", "speed"),
            send_point_xml("W_pSpeed_speed_1", "pSpeed", "speed"),
        )
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        before = files_of(model_root)

        report = import_component(str(arxml), str(model_root), dry_run=True)

        assert report.dry_run is True
        assert len(report.access_collapse_lines) == 1
        assert files_of(model_root) == before


def _export_with_call_points(tmp_path: Path, *points: str) -> Path:
    """`_export_with_send_points`'s twin for a SERVER-CALL-POINTS container."""
    _, arxml = export_target(tmp_path)
    anchor = "<SYMBOL>TargetRunnable</SYMBOL>"
    text = arxml.read_text(encoding="utf-8")
    assert text.count(anchor) == 1
    text = text.replace(anchor, anchor + "<SERVER-CALL-POINTS>" + "".join(points) + "</SERVER-CALL-POINTS>")
    arxml.write_text(text, encoding="utf-8", newline="\n")
    return arxml


def _call_point(name: str, port: str, operation: str, tag: str = "SYNCHRONOUS-SERVER-CALL-POINT") -> str:
    return (
        f"<{tag}><SHORT-NAME>{name}</SHORT-NAME><OPERATION-IREF>"
        f'<CONTEXT-R-PORT-REF DEST="R-PORT-PROTOTYPE">/ComponentTypes/TargetSwc/{port}</CONTEXT-R-PORT-REF>'
        f'<TARGET-REQUIRED-OPERATION-REF DEST="CLIENT-SERVER-OPERATION">/PortInterfaces/ICalib/{operation}'
        f"</TARGET-REQUIRED-OPERATION-REF></OPERATION-IREF><TIMEOUT>0</TIMEOUT></{tag}>"
    )


class TestAnAccessSkipBlocksTheComponentImport:
    """Every access point the mapper or the reader skips is a lossy import, refused.

    Its tag (`VARIABLE-ACCESS`, `SYNCHRONOUS-SERVER-CALL-POINT`,
    `ASYNCHRONOUS-SERVER-CALL-POINT`) is not deferred, and a component export holds
    nothing but the component's own closure. The collapse, by contrast, is a report
    line (`TestAccessListsAcrossTheExchange`).
    """

    def test_an_access_on_a_port_the_component_does_not_declare_refuses(self, tmp_path: Path) -> None:
        arxml = _export_with_send_points(tmp_path, send_point_xml("W_ghost_speed", "ghost", "speed"))
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        before = files_of(model_root)

        with pytest.raises(LossyComponentImportError) as exc:
            plan_component_import(str(arxml), str(model_root))

        assert "port 'ghost' is not declared on SWC 'TargetSwc'" in str(exc.value)
        assert "VARIABLE-ACCESS" in str(exc.value)
        assert files_of(model_root) == before

    def test_an_asynchronous_call_point_is_read_and_imported_asynchronous(self, tmp_path: Path) -> None:
        # The component import maps through the shared mapper, so the call lands
        # asynchronous; the exchange's regime for the forms is `test_access_forms_exchange.py`'s.
        arxml = _export_with_call_points(
            tmp_path, _call_point("Call_rCalib_SetOffset", "rCalib", "SetOffset", tag="ASYNCHRONOUS-SERVER-CALL-POINT")
        )
        project = init_project(tmp_path / "proj")
        model_root = project / "model"

        report = import_component(str(arxml), str(model_root))

        assert report.swc_action == "created"
        runnable = read_swc_model(str(model_root))[0].runnables[0]
        assert [(c.port, c.operation, c.asynchronous) for c in runnable.calls] == [("rCalib", "SetOffset", True)]

    def test_a_synchronous_call_point_that_resolves_imports(self, tmp_path: Path) -> None:
        # The control: the same shape with the one tag the reader reads lands.
        arxml = _export_with_call_points(tmp_path, _call_point("Call_rCalib_SetOffset", "rCalib", "SetOffset"))
        project = init_project(tmp_path / "proj")
        model_root = project / "model"

        report = import_component(str(arxml), str(model_root))

        assert report.swc_action == "created"
        runnable = read_swc_model(str(model_root))[0].runnables[0]
        assert [(c.port, c.operation) for c in runnable.calls] == [("rCalib", "SetOffset")]


# The access-list regime: `--update` decides what happens to a target
# runnable's three lists by a distinguishing signal, never by the export's
# silence alone:
#
#   marker present            -> `marked`        the export is the truth
#   no marker, flag given     -> `replace-flag`  the user is the truth
#   no marker, no flag        -> `carried`       the target keeps its lists
#   the SWC was not updated   -> `none`
#
# An update never silently merges or overwrites: an ARXML with no access
# container is written both by an exporter that means *none* and by one that
# cannot say, and on the non-dry-run path the loss would show only in the
# report after the write.


def _marked_export_with(tmp_path: Path, accesses: dict[str, Any]) -> tuple[str, Path]:
    """Return (source root, export) of `TargetSwc` declaring *accesses*: containers and marker included."""
    source_root, arxml = export_target(tmp_path)
    _declare_accesses_on_target(Path(source_root), accesses=accesses)
    export_component(source_root, "TargetSwc", str(arxml))
    assert 'GID="SWCRAFT"' in arxml.read_text(encoding="utf-8")
    return source_root, arxml


def _unmarked_export(tmp_path: Path) -> tuple[str, Path]:
    """The same closure with the require port and no list: no access container, no access-points marker.

    It still carries the data-types marker every component export writes.
    """
    source_root, arxml = export_target(tmp_path)
    _declare_accesses_on_target(Path(source_root), accesses={})
    export_component(source_root, "TargetSwc", str(arxml))
    text = arxml.read_text(encoding="utf-8")
    assert ACCESS_POINTS.sd_gid not in text
    assert f'<SD GID="{DATA_TYPES.sd_gid}">' in text
    return source_root, arxml


def _target_with(tmp_path: Path, arxml: Path, accesses: dict[str, Any]) -> Path:
    """A fresh project holding `TargetSwc` from a plain export of the same closure.

    *accesses* are declared on its runnable afterwards."""
    plain = tmp_path / "plain.arxml"
    plain.write_bytes(arxml.read_bytes())
    project = init_project(tmp_path / "proj")
    model_root = project / "model"
    assert import_component(str(plain), str(model_root)).swc_action == "created"
    _declare_accesses_on_target(model_root, group="components", accesses=accesses)
    return model_root


def _entries_of(model_root: Path) -> dict[str, list[tuple[str, ...]]]:
    runnable = read_swc_model(str(model_root))[0].runnables[0]
    return {
        "reads": [(r.port, r.element, r.by) for r in runnable.reads],
        "writes": [(w.port, w.element) for w in runnable.writes],
        "calls": [(c.port, c.operation) for c in runnable.calls],
    }


class TestTheMarkedRegimeReplacesTheTargetLists:
    """The export carries the marker, so it is the truth.

    `projected_swc` compares the lists under this regime, so differing lists are a
    conflict, and `--update` replaces them through the diff preview.
    """

    def _diverging_pair(self, tmp_path: Path) -> tuple[Path, Path]:
        _source, arxml = _marked_export_with(tmp_path, _TARGET_ACCESSES)
        model_root = _target_with(tmp_path, arxml, _OTHER_ACCESSES)
        return arxml, model_root

    def test_differing_lists_alone_are_a_conflict(self, tmp_path: Path) -> None:
        """Differing access lists alone are a conflict.

        Under `carried` they would be nulled out of the comparison and the
        answer would be `unchanged`; the marker is what makes them visible."""
        arxml, model_root = self._diverging_pair(tmp_path)

        with pytest.raises(ComponentImportConflictError) as exc:
            import_component(str(arxml), str(model_root))

        assert "SWC 'TargetSwc' already exists in the target project and diverges" in str(exc.value)
        assert "reads/writes/calls are compared" in str(exc.value)
        assert "marker" in str(exc.value)

    def test_the_dry_run_names_every_removed_entry_before_any_write(self, tmp_path: Path) -> None:
        """The dry run shows every removed entry before any write: the differ reports member-level changes."""
        arxml, model_root = self._diverging_pair(tmp_path)
        before = files_of(model_root)

        preview = import_component(str(arxml), str(model_root), update=True, dry_run=True)

        assert preview.swc_action == "updated"
        assert preview.access_list_regime == "marked"
        assert preview.preserved_access_lists == {}
        assert files_of(model_root) == before
        # every entry the target declared and the export does not
        for removed in ("pose", "rSpeedIn", "pSpeed"):
            assert removed in preview.swc_diff_preview, preview.swc_diff_preview
        for key in ("reads", "writes", "calls"):
            assert key in preview.swc_diff_preview, (key, preview.swc_diff_preview)
        assert "ACCESS LISTS regime: marked" in preview.render()

    def test_the_update_lands_the_exports_lists(self, tmp_path: Path) -> None:
        arxml, model_root = self._diverging_pair(tmp_path)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        assert report.access_list_regime == "marked"
        assert report.preserved_access_lists == {}
        assert "ACCESS LISTS preserved" not in report.render()
        assert _entries_of(model_root) == {
            "reads": [("rSpeedIn", "speed", None), ("rSpeedIn", "pose", "value")],
            "writes": [("pSpeed", "speed")],
            "calls": [("rCalib", "SetOffset")],
        }

    def test_equal_lists_are_a_no_op_and_the_regime_is_none(self, tmp_path: Path) -> None:
        """Equal lists in another order are ``unchanged``; a non-``updated`` action reports regime ``none``."""
        _source, arxml = _marked_export_with(tmp_path, _TARGET_ACCESSES)
        shuffled = {
            "reads": list(reversed(_TARGET_ACCESSES["reads"])),
            "writes": list(_TARGET_ACCESSES["writes"]),
            "calls": list(_TARGET_ACCESSES["calls"]),
        }
        model_root = _target_with(tmp_path, arxml, shuffled)
        before = files_of(model_root)

        report = import_component(str(arxml), str(model_root))

        assert report.swc_action == "unchanged"
        assert report.access_list_regime == "none"
        assert report.written_paths == []
        assert files_of(model_root) == before
        assert "ACCESS LISTS regime" not in report.render()

    def test_into_an_empty_project_the_lists_land_in_the_written_yaml(self, tmp_path: Path) -> None:
        """The `created` branch, asserted on the bytes.

        Nothing about the regime touches a component the target does not have."""
        _source, arxml = _marked_export_with(tmp_path, _TARGET_ACCESSES)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"

        report = import_component(str(arxml), str(model_root))

        assert report.swc_action == "created"
        assert report.access_list_regime == "none"
        written = (model_root / "swc" / "components" / "TargetSwc.yaml").read_text(encoding="utf-8")
        assert "reads:" in written and "writes:" in written and "calls:" in written
        assert _entries_of(model_root) == {
            "reads": [("rSpeedIn", "speed", None), ("rSpeedIn", "pose", "value")],
            "writes": [("pSpeed", "speed")],
            "calls": [("rCalib", "SetOffset")],
        }


class TestTheReplaceFlagRegimeReplacesAnUnmarkedExportsLists:
    """No marker, but the user passed `--replace-access-lists`: the same replacement as `marked`.

    The report says which of the two decided, because "the export told us" and "you
    told us" are different claims about the same bytes.
    """

    def _pair(self, tmp_path: Path) -> tuple[Path, Path]:
        _source, arxml = _unmarked_export(tmp_path)
        model_root = _target_with(tmp_path, arxml, _TARGET_ACCESSES)
        # a representable divergence that is not the lists, so the update is
        # genuinely needed under both regimes
        swc_file = model_root / "swc" / "components" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["runnables"][0]["min_start_interval"] = 0.02
        write_source_yaml(swc_file, data)
        return arxml, model_root

    def test_the_dry_run_lists_the_removed_entries_before_any_write(self, tmp_path: Path) -> None:
        arxml, model_root = self._pair(tmp_path)
        before = files_of(model_root)

        preview = import_component(str(arxml), str(model_root), update=True, dry_run=True, replace_access_lists=True)

        assert preview.access_list_regime == "replace-flag"
        assert preview.preserved_access_lists == {}
        assert files_of(model_root) == before
        for key in ("reads", "writes", "calls"):
            assert key in preview.swc_diff_preview, (key, preview.swc_diff_preview)
        rendered = preview.render()
        assert "ACCESS LISTS regime: replace-flag" in rendered
        assert "--replace-access-lists" in rendered

    def test_the_update_removes_them(self, tmp_path: Path) -> None:
        arxml, model_root = self._pair(tmp_path)

        report = import_component(str(arxml), str(model_root), update=True, replace_access_lists=True)

        assert report.swc_action == "updated"
        assert report.access_list_regime == "replace-flag"
        assert report.preserved_access_lists == {}
        assert _entries_of(model_root) == {"reads": [], "writes": [], "calls": []}

    def test_without_the_flag_the_same_export_carries_them(self, tmp_path: Path) -> None:
        """The control that makes the two assertions above about the flag and not the fixture."""
        arxml, model_root = self._pair(tmp_path)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.access_list_regime == "carried"
        assert report.preserved_access_lists == {"TargetRunnable": {"reads": 2, "writes": 1, "calls": 1}}
        assert _entries_of(model_root)["writes"] == [("pSpeed", "speed")]

    def test_the_flag_alone_is_not_an_update(self, tmp_path: Path) -> None:
        """The flag never makes a conflict updatable: without `update=True` the divergence is a conflict.

        The CLI refuses the combination outright; this is the library's own behaviour.
        """
        arxml, model_root = self._pair(tmp_path)

        with pytest.raises(ComponentImportConflictError):
            import_component(str(arxml), str(model_root), replace_access_lists=True)


class TestTheCarriedRegimeKeepsTheTargetLists:
    """No marker, no flag: the target keeps its lists.

    Without it an `--update` from an older or third-party export would delete
    declarations the source cannot express, with `check-model` still green and the
    report after the write the only witness.
    """

    def test_the_report_names_the_regime_and_the_flag(self, tmp_path: Path) -> None:
        _source, arxml = _unmarked_export(tmp_path)
        model_root = _target_with(tmp_path, arxml, _TARGET_ACCESSES)
        swc_file = model_root / "swc" / "components" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["runnables"][0]["min_start_interval"] = 0.02
        write_source_yaml(swc_file, data)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.access_list_regime == "carried"
        rendered = report.render()
        assert "ACCESS LISTS regime: carried" in rendered
        assert "pass --replace-access-lists to replace them" in rendered
        assert "TargetRunnable: reads=2, writes=1, calls=1" in rendered

    def test_an_unmarked_export_that_is_otherwise_identical_is_still_a_no_op(self, tmp_path: Path) -> None:
        """An otherwise identical unmarked export is a no-op: the lists are nulled out of the comparison."""
        _source, arxml = _unmarked_export(tmp_path)
        model_root = _target_with(tmp_path, arxml, _TARGET_ACCESSES)
        before = files_of(model_root)

        report = import_component(str(arxml), str(model_root))

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(model_root) == before

    def test_a_foreign_admin_data_still_aborts_the_import(self, tmp_path: Path) -> None:
        """A foreign `ADMIN-DATA` (a `ResourceBudget` SDG) still aborts the import as vendor metadata.

        Its tag is not deferred, which is why the `carried` fixtures run without it; the
        group sits beside the data-types marker in the behaviour's one `ADMIN-DATA`.
        """
        _source, arxml = _unmarked_export(tmp_path)
        anchor = '<SDG GID="SWCRAFT">'
        text = arxml.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        arxml.write_text(
            text.replace(
                anchor,
                '<SDG GID="ResourceBudget"><SD GID="RAMBudget">512</SD></SDG>' + anchor,
            ),
            encoding="utf-8",
            newline="\n",
        )
        project = init_project(tmp_path / "proj")

        with pytest.raises(LossyComponentImportError) as exc:
            plan_component_import(str(arxml), str(project / "model"))

        assert "ADMIN-DATA" in str(exc.value)
        assert "vendor metadata" in str(exc.value)

    def test_the_marker_block_on_the_COMPONENT_aborts_the_import_as_vendor_metadata(self, tmp_path: Path) -> None:
        """The marker block on the component, not the behaviour, aborts the import as vendor metadata.

        Only the marker on the behaviour is exempt; one on the component is reported, so its payload never vanishes
        silently.
        """
        _source, arxml = _unmarked_export(tmp_path)
        anchor = "<SHORT-NAME>TargetSwc</SHORT-NAME>"
        text = arxml.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        arxml.write_text(
            text.replace(
                anchor,
                anchor + '<ADMIN-DATA><SDGS><SDG GID="SWCRAFT">'
                '<SD GID="ACCESS-POINTS">explicit</SD></SDG></SDGS></ADMIN-DATA>',
            ),
            encoding="utf-8",
            newline="\n",
        )
        project = init_project(tmp_path / "proj")

        with pytest.raises(LossyComponentImportError) as exc:
            plan_component_import(str(arxml), str(project / "model"))

        assert "ADMIN-DATA" in str(exc.value)
        assert "vendor metadata" in str(exc.value)
        assert "APPLICATION-SW-COMPONENT-TYPE 'TargetSwc'" in str(exc.value)

    @pytest.mark.parametrize(
        "with_access_points", [False, True], ids=["data-types-alone", "access-points-and-data-types"]
    )
    def test_an_unknown_sd_inside_the_exports_own_swcraft_group_aborts_the_import(
        self, tmp_path: Path, with_access_points: bool
    ) -> None:
        """An unknown `SD` in the export's own marker group aborts: the group is the writer's only as a whole.

        It never lands in `swcraft_markers`, read by nothing, where the payload would vanish.
        """
        if with_access_points:
            _source, arxml = _marked_export_with(tmp_path, _TARGET_ACCESSES)
        else:
            _source, arxml = _unmarked_export(tmp_path)
        anchor = f'<SD GID="{DATA_TYPES.sd_gid}">'
        text = arxml.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        assert (f'<SD GID="{ACCESS_POINTS.sd_gid}">' in text) is with_access_points
        arxml.write_text(text.replace(anchor, '<SD GID="VENDOR-FLAG">1</SD>' + anchor), encoding="utf-8", newline="\n")
        project = init_project(tmp_path / "proj")

        with pytest.raises(LossyComponentImportError) as exc:
            plan_component_import(str(arxml), str(project / "model"))

        assert "vendor metadata" in str(exc.value)
        assert "SWC-INTERNAL-BEHAVIOR 'TargetSwc_InternalBehavior'" in str(exc.value)

    @pytest.mark.parametrize(
        ("anchor", "spliced"),
        [
            pytest.param('<SDG GID="SWCRAFT">', '<SDG GID="SWCRAFT">payload', id="text-inside-the-group"),
            pytest.param("no invented twin</SD>", "no invented twin</SD>tailpayload", id="a-tail-after-an-sd"),
            pytest.param("<SDGS>", "<SDGS>payload", id="text-inside-sdgs"),
        ],
    )
    @pytest.mark.parametrize(
        "with_access_points", [False, True], ids=["data-types-alone", "access-points-and-data-types"]
    )
    def test_character_data_in_the_exports_own_marker_block_aborts_the_import(
        self, tmp_path: Path, with_access_points: bool, anchor: str, spliced: str
    ) -> None:
        """Character data in the export's own marker block aborts: the verdict judges the text too.

        Such text reaches neither the model nor the report, so it is never accepted.
        """
        if with_access_points:
            _source, arxml = _marked_export_with(tmp_path, _TARGET_ACCESSES)
        else:
            _source, arxml = _unmarked_export(tmp_path)
        text = arxml.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        arxml.write_text(text.replace(anchor, spliced), encoding="utf-8", newline="\n")
        project = init_project(tmp_path / "proj")

        with pytest.raises(LossyComponentImportError) as exc:
            plan_component_import(str(arxml), str(project / "model"))

        assert "vendor metadata" in str(exc.value)
        assert "SWC-INTERNAL-BEHAVIOR 'TargetSwc_InternalBehavior'" in str(exc.value)

    @pytest.mark.parametrize(
        ("anchor", "spliced"),
        [
            pytest.param(
                "</ADMIN-DATA>",
                '</ADMIN-DATA><ADMIN-DATA><SDGS><SDG GID="VENDOR"><SD GID="X">payload</SD></SDG></SDGS></ADMIN-DATA>',
                id="a-second-admin-data-holding-a-foreign-sdg",
            ),
            pytest.param("</ADMIN-DATA>", "</ADMIN-DATA><ADMIN-DATA/>", id="a-second-admin-data-that-is-empty"),
            pytest.param("<ADMIN-DATA>", '<ADMIN-DATA T="2026-01-01">', id="an-attribute-on-admin-data"),
            pytest.param("<SDGS>", '<SDGS T="2026-01-01">', id="an-attribute-on-sdgs"),
            pytest.param("</SDGS>", "</SDGS><SDGS/>", id="an-extra-empty-sdgs"),
        ],
    )
    @pytest.mark.parametrize(
        "with_access_points", [False, True], ids=["data-types-alone", "access-points-and-data-types"]
    )
    def test_a_wrapper_around_the_exports_own_marker_aborts_the_import(
        self, tmp_path: Path, with_access_points: bool, anchor: str, spliced: str
    ) -> None:
        """A wrapper around the export's own marker aborts: the verdict judges every wrapper.

        Judging the first `ADMIN-DATA` alone would let each splice vanish silently.
        """
        if with_access_points:
            _source, arxml = _marked_export_with(tmp_path, _TARGET_ACCESSES)
        else:
            _source, arxml = _unmarked_export(tmp_path)
        text = arxml.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        arxml.write_text(text.replace(anchor, spliced), encoding="utf-8", newline="\n")
        project = init_project(tmp_path / "proj")

        with pytest.raises(LossyComponentImportError) as exc:
            plan_component_import(str(arxml), str(project / "model"))

        assert "vendor metadata" in str(exc.value)
        assert "SWC-INTERNAL-BEHAVIOR 'TargetSwc_InternalBehavior'" in str(exc.value)
        assert "the SWCRAFT group beside it is read" in str(exc.value)

    def test_whitespace_in_the_exports_own_marker_block_still_imports(self, tmp_path: Path) -> None:
        """The control for the test above: tab and carriage return are XML white space too.

        A file carrying them where the pretty-printer puts newlines still imports."""
        _source, arxml = _marked_export_with(tmp_path, _TARGET_ACCESSES)
        text = arxml.read_text(encoding="utf-8")
        for anchor in ('<SDG GID="SWCRAFT">', "no invented twin</SD>"):
            assert text.count(anchor) == 1
            text = text.replace(anchor, anchor + "\t&#13; ")
        arxml.write_text(text, encoding="utf-8", newline="\n")
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc_action == "created"

    @pytest.mark.parametrize(
        ("anchor", "spliced", "line"),
        [
            pytest.param(
                "</ADMIN-DATA>",
                '</ADMIN-DATA><ADMIN-DATA xmlns=""><SDGS><SDG GID="VENDOR"><SD GID="X">payload</SD></SDG></SDGS>'
                "</ADMIN-DATA>",
                "element ADMIN-DATA outside the AUTOSAR namespace (no namespace)",
                id="a-no-namespace-admin-data-beside-the-marker",
            ),
            pytest.param(
                "</ADMIN-DATA>",
                '</ADMIN-DATA><ADMIN-DATA xmlns="urn:vendor"><SDGS><SDG GID="VENDOR"><SD GID="X">payload</SD>'
                "</SDG></SDGS></ADMIN-DATA>",
                "element ADMIN-DATA outside the AUTOSAR namespace (urn:vendor)",
                id="a-foreign-namespace-admin-data-beside-the-marker",
            ),
            pytest.param(
                "<RUNNABLES>",
                '<RUNNABLES><x:EXTRA xmlns:x="urn:vendor">payload</x:EXTRA>',
                "element EXTRA outside the AUTOSAR namespace (urn:vendor)",
                id="a-foreign-element-inside-runnables",
            ),
            pytest.param(
                "<DATA-ELEMENTS>",
                '<DATA-ELEMENTS><x:EXTRA xmlns:x="urn:vendor">payload</x:EXTRA>',
                "element EXTRA outside the AUTOSAR namespace (urn:vendor)",
                id="a-foreign-element-inside-data-elements",
            ),
        ],
    )
    def test_content_outside_the_autosar_namespace_aborts_the_import(
        self, tmp_path: Path, anchor: str, spliced: str, line: str
    ) -> None:
        """Content outside the AUTOSAR namespace, or in none, aborts with a line; the walk never passes it silently."""
        _source, arxml = _unmarked_export(tmp_path)
        text = arxml.read_text(encoding="utf-8")
        assert anchor in text
        arxml.write_text(text.replace(anchor, spliced, 1), encoding="utf-8", newline="\n")
        project = init_project(tmp_path / "proj")

        with pytest.raises(LossyComponentImportError) as exc:
            plan_component_import(str(arxml), str(project / "model"))

        assert line in str(exc.value)
        assert "has no SWCraft representation -- not imported or preserved" in str(exc.value)


def _export_marked_with_value(tmp_path: Path, value: str) -> Path:
    """An export carrying no access point and an access-points marker of *value*, where the writer puts one.

    A trusted marker plus three empty lists says *this runnable accesses nothing*, so
    trusting a value this release does not recognize deletes the target's declarations.
    """
    _source, arxml = _unmarked_export(tmp_path)
    anchor = '<SDG GID="SWCRAFT">'
    text = arxml.read_text(encoding="utf-8")
    assert text.count(anchor) == 1
    arxml.write_text(
        text.replace(
            anchor,
            anchor + f'<SD GID="{ACCESS_POINTS.sd_gid}">{value}</SD>',
        ),
        encoding="utf-8",
        newline="\n",
    )
    return arxml


class TestTheReplaceFlagDecidesNothingWithoutUpdate:
    """`replace_access_lists` is ignored without `update`.

    The flag does not feed the `unchanged`/`conflict` verdict: on an unmarked export whose lists are the only
    divergence the call says `unchanged` with or without it. Does not change: the marker at `update=False`, under
    which differing lists are still a conflict `--update` resolves.
    """

    def _pair(self, tmp_path: Path) -> tuple[Path, Path]:
        """An unmarked export against a target whose lists are the ONLY difference.

        No second divergence, so the verdict is about the lists."""
        _source, arxml = _unmarked_export(tmp_path)
        return arxml, _target_with(tmp_path, arxml, _TARGET_ACCESSES)

    def test_the_flag_without_update_is_a_no_op_on_the_planner(self, tmp_path: Path) -> None:
        arxml, model_root = self._pair(tmp_path)
        before = files_of(model_root)

        report = import_component(str(arxml), str(model_root), replace_access_lists=True)

        assert report.swc_action == "unchanged"
        assert report.access_list_regime == "none"
        assert report.written_paths == []
        assert files_of(model_root) == before
        assert _entries_of(model_root)["writes"] == [("pSpeed", "speed")]

    def test_the_same_call_without_the_flag_answers_identically(self, tmp_path: Path) -> None:
        """The control: the flag changes nothing at all here, which is what "ignored" means."""
        arxml, model_root = self._pair(tmp_path)

        with_flag = import_component(str(arxml), str(model_root), replace_access_lists=True)
        without = import_component(str(arxml), str(model_root))

        assert report_fields_without_paths(with_flag) == report_fields_without_paths(without)

    def test_the_flag_still_decides_an_update(self, tmp_path: Path) -> None:
        """Non-vacuity: gating it on `update` did not disable it."""
        arxml, model_root = self._pair(tmp_path)

        report = import_component(str(arxml), str(model_root), update=True, replace_access_lists=True)

        assert report.swc_action == "updated"
        assert report.access_list_regime == "replace-flag"
        assert _entries_of(model_root) == {"reads": [], "writes": [], "calls": []}


class TestAMarkerValueThisReleaseDoesNotRecognizeIsUnmarked:
    """The marker is a value, not a key: only the writer's own ``ACCESS_POINTS.text`` is trusted.

    Any other value (a typo, a later release's, a third-party tool's) is unmarked: the
    conservative `carried` regime, never a refusal, and the report names the value.
    """

    def _pair(self, tmp_path: Path, value: str) -> Path:
        """A target declaring every list, diverging from *value*'s export by one non-list field."""
        arxml = _export_marked_with_value(tmp_path, value)
        model_root = _target_with(tmp_path, arxml, _TARGET_ACCESSES)
        swc_file = model_root / "swc" / "components" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["runnables"][0]["min_start_interval"] = 0.02
        write_source_yaml(swc_file, data)
        return model_root

    def test_the_target_lists_survive_an_update_and_the_report_names_the_value(self, tmp_path: Path) -> None:
        """An unrecognized value does not select `marked`: every entry survives and the report names the value."""
        model_root = self._pair(tmp_path, "wrong")
        arxml = tmp_path / "TargetSwc.arxml"

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        assert report.access_list_regime == "carried"
        assert report.preserved_access_lists == {"TargetRunnable": {"reads": 2, "writes": 1, "calls": 1}}
        assert _entries_of(model_root) == {
            "reads": [("rSpeedIn", "speed", None), ("rSpeedIn", "pose", "value")],
            "writes": [("pSpeed", "speed")],
            "calls": [("rCalib", "SetOffset")],
        }
        rendered = report.render()
        assert (
            "ACCESS-POINTS marker present with value 'wrong' -- not 'explicit'; "
            "the export is treated as unmarked" in rendered
        ), rendered

    def test_the_writers_own_value_is_the_one_that_is_trusted(self, tmp_path: Path) -> None:
        """The control: the writer's own value is the marked regime, with no unrecognized-value line."""
        model_root = self._pair(tmp_path, ACCESS_POINTS.text)
        arxml = tmp_path / "TargetSwc.arxml"

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.access_list_regime == "marked"
        assert report.access_marker_value is None
        assert _entries_of(model_root) == {"reads": [], "writes": [], "calls": []}
        assert "ACCESS-POINTS marker present with value" not in report.render()

    def test_an_empty_marker_value_is_unmarked_too(self, tmp_path: Path) -> None:
        """An empty marker value is unmarked too, and reported as ``''`` (``None`` means absent)."""
        model_root = self._pair(tmp_path, "")
        arxml = tmp_path / "TargetSwc.arxml"

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.access_list_regime == "carried"
        assert report.access_marker_value == ""
        assert "ACCESS-POINTS marker present with value ''" in report.render()


class TestTheImportRefusalAndTheModelRuleNameTheSameEntries:
    """`import component`'s refusal and `rule:swc.access.name-collision` name the same entries.

    Both judge one closure: the export is built from a source declaring the ports and
    members but no list (the writer refuses the collision), and the same source then
    declares the two entries. Does not reach: the wording, which each surface keeps.
    """

    PORTS = ["pA_B", "pA"]
    MEMBERS = ["C", "B_C"]

    #: `(list, port, member field, member)` as both surfaces spell a claimant.
    _CLAIMANT = re.compile(r"(reads|writes|calls) port '([^']+)' (element|operation) '([^']+)'")

    def _fixture(self, tmp_path: Path) -> tuple[Path, str]:
        """(the foreign export, the source root that declares the same pairs)."""
        source = export_with_foreign_access(
            tmp_path,
            self.PORTS,
            self.MEMBERS,
            # Named as the writer derives them, the second alike ignoring case: the
            # settling pass states neither, so the derived form collides.
            send_point_xml("W_pA_B_C", self.PORTS[0], self.MEMBERS[0]),
            send_point_xml("w_pa_b_c", self.PORTS[1], self.MEMBERS[1]),
        )
        source_root = tmp_path / "source_model"
        swc_file = source_root / "swc" / "body" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["runnables"][0]["writes"] = [
            {"port": port, "element": member} for port, member in zip(self.PORTS, self.MEMBERS, strict=True)
        ]
        write_source_yaml(swc_file, data)
        return source, str(source_root)

    def test_both_surfaces_name_the_same_derived_name_and_the_same_entries(self, tmp_path: Path) -> None:
        export, source_root = self._fixture(tmp_path)
        project = init_project(tmp_path / "proj")
        emitted = access_point_name(WRITE_ACCESS_PREFIX, self.PORTS[0], self.MEMBERS[0])

        with pytest.raises(ReservedNameError) as raised:
            import_component(str(export), str(project / "model"))
        findings = [
            record
            for record in check_name_uniqueness(source_root).records
            if record.rule == "swc.access.name-collision"
        ]

        assert len(findings) == 1, [record.message for record in findings]
        refusal, finding = str(raised.value), findings[0].message
        assert emitted in refusal and emitted in finding
        assert set(self._CLAIMANT.findall(refusal)) == set(self._CLAIMANT.findall(finding))
        assert set(self._CLAIMANT.findall(finding)) == {
            ("writes", self.PORTS[0], "element", self.MEMBERS[0]),
            ("writes", self.PORTS[1], "element", self.MEMBERS[1]),
        }

    def test_the_conforming_fixture_is_clean_on_both_surfaces(self, tmp_path: Path) -> None:
        """Non-vacuity: with one entry gone, neither surface says anything."""
        export = export_with_foreign_access(
            tmp_path, self.PORTS, self.MEMBERS, send_point_xml("Foreign_1", self.PORTS[0], self.MEMBERS[0])
        )
        source_root = tmp_path / "source_model"
        swc_file = source_root / "swc" / "body" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["runnables"][0]["writes"] = [{"port": self.PORTS[0], "element": self.MEMBERS[0]}]
        write_source_yaml(swc_file, data)
        project = init_project(tmp_path / "proj")

        assert import_component(str(export), str(project / "model")).swc_action == "created"
        assert [
            record
            for record in check_name_uniqueness(str(source_root)).records
            if record.rule == "swc.access.name-collision"
        ] == []
