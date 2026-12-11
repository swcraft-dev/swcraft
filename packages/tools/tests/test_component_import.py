"""Tests for ``component_exchange.import_``: importing a component export into a project.

A component-scoped ARXML export goes through the ARXML import pipeline (``read_arxml`` +
``map_data_types`` / ``map_interfaces`` / ``map_swcs``), with:

- input shape validation first (exactly one SWC, no composition/connector content);
- any mapper skip touching the imported component aborting the import, while a skip of
  out-of-scope content (``DEFERRED_ELEMENT_TAGS``) is report-only;
- the target project's own name ambiguity aborting before any create/reuse/conflict decision;
- identical shared interfaces/data types reused silently, and ``dry_run`` writing nothing;
- the round trip Pydantic-equal to the source closure;
- a divergent shared interface/data type rejecting the whole import, ``update=True`` included;
- a divergent existing SWC rejected by default and replaced only with ``update=True``, writing
  only that SWC's own file, with a semantic diff preview in the report;
- the staged-write-then-rename apply rolling back completely on a mid-loop rename failure.

Name policies, init values in the conflict comparison, the target carry, the access regimes and the data
description are tested in ``test_component_import_names.py``, ``test_component_import_divergence.py``,
``test_component_import_carry.py``, ``test_component_import_regimes.py`` and
``test_component_import_data_types.py``.
"""

from __future__ import annotations

import copy
import hashlib
import os
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
import yaml
from component_import_support import (
    CLOSURE_TYPE_NAMES,
    DIVERGENT_TARGET_SWC,
    R4_NAMESPACE,
    SPEED_INIT,
    build_source_model,
    closure_type_layer,
    closure_type_storage_name,
    export_target,
    export_target_with_init,
    report_fields_without_paths,
    seed_identical_shared_definitions,
    type_layer_elements,
    write_source_yaml,
)
from fidelity_strip_support import parse, restore_port_api_options, serialize
from fixed_uuids import unheld_uuid_places, uuid_lines_closing_their_blocks, without_uuid_lines, without_uuids
from golden_models import relabel_arxml_version
from model_files import model_element_path, model_element_storage_name, write_model_element
from project_support import files_of, init_project
from repo_paths import REPO_ROOT
from swcraft_tools.arxml_import import ExportDecisions, map_data_types, map_interfaces
from swcraft_tools.arxml_import.pipeline import run_import
from swcraft_tools.arxml_reader import read_arxml
from swcraft_tools.arxml_version import ArxmlVersion
from swcraft_tools.cli.init_command import _default_file_plan
from swcraft_tools.component_exchange import (
    AmbiguousTargetProjectError,
    ComponentImportConflictError,
    ComponentImportReport,
    InvalidComponentArxmlError,
    LossyComponentImportError,
    ReservedNameError,
    export_all_components,
    export_component,
    import_component,
    plan_component_import,
)
from swcraft_tools.component_exchange.import_ import _planned_create_path, _PlannedWrites
from swcraft_tools.model_state import StorageAddress
from swcraft_tools.model_view import ModelView
from swcraft_tools.reader import read_data_types, read_interfaces, read_swc_model
from swcraft_tools.validator import (
    check_unknown_keys,
)
from swcraft_tools.writer import generate_arxml
from view_reads import count_view_reads_by_root
from windows_newline_support import assert_no_crlf, windows_newline_translation

#: The element two tests place under ANOTHER element's file name, to exercise
#: the storage collision alone. It must be outside the export's closure: an
#: occupant the import also brings is reused or aborts on a divergence, neither
#: of which is the collision; a self-contained base type no closure reaches.
_UNRELATED_OCCUPANT = {
    "name": "Unrelated_T",
    "kind": "base_type",
    "size": 16,
    "encoding": "NONE",
    "native_declaration": "uint16",
}


def _dir_snapshot(root: Path) -> set[str]:
    """Every directory under ``root``, POSIX-spelled: a rolled-back import leaves no new one."""
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_dir()}


#: The same names in the order an import report lists and plans them: the export's
#: source paths compared ordinally, which begin with the layer package
#: (``/DataTypes/Application/``, ``/DataTypes/Base/``, ``/DataTypes/Implementation/``).
_CLOSURE_TYPES_IN_SOURCE_ORDER = [
    "Distance_T",
    "Gear_T",
    "Pose_T",
    "Samples_T",
    "Velocity_T",
    "float32_base",
    "uint8_base",
    "Speed_T",
    "uint8",
]


# Round trip: export -> fresh-project import -> Pydantic-equal model


class TestRoundTrip:
    def test_round_trip_into_fresh_project_is_pydantic_equal(self, tmp_path: Path) -> None:
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        target_root = str(project / "model")
        # the SWC round-trips Pydantic-equal (ports, runnables, events)
        source_swcs = {s.name: s for s in read_swc_model(source_root)}
        target_swcs = read_swc_model(target_root)
        assert [s.name for s in target_swcs] == ["TargetSwc"]
        assert without_uuids(target_swcs[0]) == source_swcs["TargetSwc"]
        # both interfaces round-trip Pydantic-equal — and nothing else came along
        source_ifaces = {i.name: i for i in read_interfaces(source_root)}
        target_ifaces = {i.name: without_uuids(i) for i in read_interfaces(target_root)}
        assert sorted(target_ifaces) == ["ICalib", "ISpeed"]
        assert target_ifaces["ISpeed"] == source_ifaces["ISpeed"]
        assert target_ifaces["ICalib"] == source_ifaces["ICalib"]
        # the six fixture kinds (base type, value type, application type, enum,
        # record, array) round-trip Pydantic-equal; the reference type's kind is
        # TestAnImplementationTypeReadsBackAsTheKindItsCategoryDeclares'
        source_types = {d.name: d for d in type_layer_elements(source_root)}
        target_types = {d.name: without_uuids(d) for d in type_layer_elements(target_root)}
        assert sorted(target_types) == CLOSURE_TYPE_NAMES
        for name in CLOSURE_TYPE_NAMES:
            assert target_types[name] == source_types[name], name

        assert isinstance(report, ComponentImportReport)
        assert report.swc == "TargetSwc"
        assert report.swc_action == "created"
        assert report.created_interfaces == ["ICalib", "ISpeed"]
        assert report.created_data_types == _CLOSURE_TYPES_IN_SOURCE_ORDER
        assert report.reused_interfaces == []
        assert report.reused_data_types == []
        # the closure's types + 2 interfaces + 1 SWC
        assert len(report.written_paths) == len(CLOSURE_TYPE_NAMES) + 3
        for written in report.written_paths:
            assert Path(written).is_file()
        rendered = report.render()
        assert "TargetSwc" in rendered
        # the renderer's conditional WROTE section lists every written path
        assert f"WROTE {len(CLOSURE_TYPE_NAMES) + 3} file(s)" in rendered
        for written in report.written_paths:
            assert f"  - {written}" in rendered

    def test_every_written_element_is_lf_even_where_the_platform_would_translate(self, tmp_path: Path) -> None:
        """The model YAML the import writes is LF everywhere, the staged ``.tmp`` write included.

        On Linux ``newline=None`` writes LF anyway, so :func:`windows_newline_translation`
        supplies a translating platform at the ``io.open`` boundary.
        """
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")

        with windows_newline_translation():
            report = import_component(str(arxml), str(project / "model"))

        assert report.written_paths, "the assertion is vacuous unless the import wrote something"
        for written in report.written_paths:
            path = Path(written)
            payload = assert_no_crlf(path, what=f"the written element {path.name}")
            assert payload.endswith(b"\n"), f"{path.name} does not end in a newline"

    def test_new_swc_file_lands_under_the_components_group(self, tmp_path: Path) -> None:
        """A newly created SWC is written to the fixed group ``swc/components/<name>.yaml``."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")

        import_component(str(arxml), str(project / "model"))

        assert (project / "model" / "swc" / "components" / "TargetSwc.yaml").is_file()


#: The committed models whose every component exports whole: the exchange's own
#: model, the inter-runnable variables, the exclusive areas, the operation
#: events and the access points. ``data_events`` is not one: its component
#: reaches external stubs, which the exporter refuses.
_EXPORTING_MODELS = (
    "component_exchange",
    "inter_runnable_variables",
    "exclusive_areas",
    "operation_events",
    "access_points",
)


class TestTheImportWritesNoUndeclaredKey:
    """`import component` writes no undeclared key for any component of the exporting models.

    Does not reach: a component shape none of these models holds, and real tool exports.
    """

    @pytest.mark.parametrize("model", _EXPORTING_MODELS)
    def test_no_written_file_holds_an_undeclared_key(self, tmp_path: Path, model: str) -> None:
        exported = tmp_path / "exported"
        source = REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / model / "model"
        reports = export_all_components(str(source), str(exported))
        assert reports
        assert [report.error for report in reports if report.status == "failed"] == []
        for arxml in sorted(exported.glob("*.arxml"), key=lambda path: path.as_posix()):
            project = init_project(tmp_path / f"proj_{arxml.stem}")
            report = import_component(str(arxml), str(project / "model"))
            assert report.written_paths, arxml.name
            assert check_unknown_keys(str(project / "model")).issues == [], arxml.name


# Input shape: exactly one SWC, no composition/connector content


class TestInputShape:
    def test_zero_swc_arxml_is_rejected(self, tmp_path: Path) -> None:
        source_root = build_source_model(tmp_path)
        # a model with no SWCs at all still generates valid ARXML
        for swc_file in (Path(source_root) / "swc").rglob("*.yaml"):
            swc_file.unlink()
        arxml = tmp_path / "no_swc.arxml"
        generate_arxml(source_root, str(arxml))
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(InvalidComponentArxmlError, match="exactly one SWC"):
            import_component(str(arxml), str(project / "model"))

        assert files_of(project / "model") == before

    def test_multi_swc_arxml_is_rejected(self, tmp_path: Path) -> None:
        """A whole-model export (two SWCs) is caught by the single-SWC shape check."""
        source_root = build_source_model(tmp_path)
        arxml = tmp_path / "whole_model.arxml"
        generate_arxml(source_root, str(arxml))
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(InvalidComponentArxmlError, match="exactly one SWC"):
            import_component(str(arxml), str(project / "model"))

        assert files_of(project / "model") == before

    def test_composition_connector_content_is_rejected(self, tmp_path: Path) -> None:
        """Composition/connector content is integration-owned and rejected outright."""
        source_root = build_source_model(tmp_path)
        # keep exactly one SWC, self-connected, so ONLY the composition
        # check can be what rejects the file
        (Path(source_root) / "swc" / "body" / "OtherSwc.yaml").unlink()
        write_source_yaml(
            Path(source_root) / "swc" / "body" / "TargetSwc.yaml",
            {
                "name": "TargetSwc",
                "ports": [
                    {"name": "pSpeed", "direction": "provide", "interface": "ISpeed"},
                    {"name": "rSpeed", "direction": "require", "interface": "ISpeed"},
                ],
                "handle_termination_and_restart": "no_support",
            },
        )
        write_source_yaml(
            Path(source_root) / "connectors" / "selfLoop.yaml",
            {
                "name": "selfLoop",
                "from": {"swc": "TargetSwc", "port": "pSpeed"},
                "to": {"swc": "TargetSwc", "port": "rSpeed"},
            },
        )
        # A connector belongs to a composition, and one that names none belongs
        # to the root, so the source needs a root declaring the self-connected
        # component before it can be generated at all.
        write_source_yaml(
            Path(source_root) / "compositions" / "Root.yaml",
            {
                "name": "Root",
                "title": "Root composition",
                "root": True,
                "members": [{"name": "TargetSwc", "type": "TargetSwc"}],
            },
        )
        arxml = tmp_path / "with_composition.arxml"
        generate_arxml(source_root, str(arxml))
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(InvalidComponentArxmlError, match="composition/connector"):
            import_component(str(arxml), str(project / "model"))

        assert files_of(project / "model") == before


class TestNothingBetweenTheMapperAndTheComparisonRebuildsADataElement:
    """No hand-written rebuild stands between ``map_interfaces`` and the conflict comparison.

    A data element's ``init`` therefore arrives in the written model. Does not reach:
    ``asil``, which the writer puts into no ARXML, so no round trip can witness it.
    """

    def test_a_data_elements_init_survives_the_import_of_a_real_export(self, tmp_path: Path) -> None:
        """The writer emits the value; the mapper delivers it unchanged."""
        _source_root, arxml = export_target_with_init(tmp_path)

        model = read_arxml(str(arxml))
        forms: list = []
        data_types, registry, _dt_skips = map_data_types(model, elements=forms)
        interfaces, _iface_skips = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)

        speed = next(iface for iface in interfaces if iface.name == "ISpeed")
        assert [(de.name, de.init) for de in speed.data_elements] == [("speed", SPEED_INIT), ("pose", None)]

    def test_the_value_reaches_the_written_model(self, tmp_path: Path) -> None:
        """End to end, because the mapper's answer is only half of what a user sees."""
        _source_root, arxml = export_target_with_init(tmp_path)
        project = init_project(tmp_path / "proj")

        import_component(str(arxml), str(project / "model"))

        written = yaml.safe_load((project / "model" / "interfaces" / "ISpeed.yaml").read_text(encoding="utf-8"))
        assert without_uuids(written["data_elements"][0]) == {
            "name": "speed",
            "implementation_type": "Speed_T",
            "init": SPEED_INIT,
        }


class TestSkipSafety:
    def test_component_touching_skip_aborts_with_skip_surfaced(self, tmp_path: Path) -> None:
        """A mapper skip on the imported SWC's own port (a PR port) aborts the whole import.

        A lossy import of the very thing being imported is unsafe.
        """
        _, arxml = export_target(tmp_path)
        # turn the provide port into a PR port: map_swcs skip+reports it
        arxml.write_text(
            arxml.read_text(encoding="utf-8").replace("P-PORT-PROTOTYPE", "PR-PORT-PROTOTYPE"), encoding="utf-8"
        )
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(LossyComponentImportError) as exc_info:
            import_component(str(arxml), str(project / "model"))

        assert any("PR-PORT-PROTOTYPE" in line for line in exc_info.value.skip_lines)
        assert "PR-PORT-PROTOTYPE" in str(exc_info.value)
        assert files_of(project / "model") == before

    def test_deferred_tag_content_is_report_only(self, tmp_path: Path) -> None:
        """Out-of-scope content matching DEFERRED_ELEMENT_TAGS is report-only.

        Such content (here a SW-ADDR-METHOD) is reported but never aborts the import."""
        _, arxml = export_target(tmp_path)
        arxml.write_text(
            arxml.read_text(encoding="utf-8").replace(
                "<ELEMENTS>",
                "<ELEMENTS><SW-ADDR-METHOD><SHORT-NAME>CODE</SHORT-NAME></SW-ADDR-METHOD>",
                1,
            ),
            encoding="utf-8",
        )
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc == "TargetSwc"
        assert report.swc_action == "created"
        assert any("SW-ADDR-METHOD" in line for line in report.skip_lines)
        assert (project / "model" / "swc" / "components" / "TargetSwc.yaml").is_file()


class TestTheAbortMessageIsGroupedBySection:
    """``LossyComponentImportError``'s message groups its blocking lines by section.

    Each section that holds a line is the ``import model`` report's heading and its
    lines joined by ``"; "``, in the order defects, not supported, outside the file.
    ``skip_lines`` stays flat in log order; only a defect's line gains its citation.
    A category is not a severity: which entries abort does not change.
    """

    PREFIX = (
        "component import aborted: the following content could not be mapped, and a component "
        "export contains nothing but the component's own closure, so importing without it "
        "would be lossy: "
    )
    DUPLICATE_PORT = (
        "R-PORT-PROTOTYPE /ComponentTypes/TargetSwc/pSpeed ({release} [constr_2508]): duplicate full AUTOSAR "
        "path (already indexed as 'P-PORT-PROTOTYPE') -- malformed export, this declaration is dropped"
    )
    DUPLICATE_EVENT = (
        "INIT-EVENT /ComponentTypes/TargetSwc/TargetSwc_InternalBehavior/IT_TargetRunnable ({release} "
        "[constr_2508]): duplicate full AUTOSAR path (already indexed as 'TIMING-EVENT') -- malformed export, "
        "this declaration is dropped"
    )
    # The mapper's line, keyed at the option's PORT-REF; the export carries the options
    # an older writer wrote (``_edited_export``).
    API_OPTION = (
        "PORT-API-OPTION /ComponentTypes/TargetSwc/rCalib: "
        "PORT-API-OPTION's PORT-REF names no port of this component -- SWCraft carries no port API option"
    )
    DUPLICATE_PORT_NAME = (
        "R-PORT-PROTOTYPE /ComponentTypes/TargetSwc/pSpeed ({release} [constr_2508]): duplicate port name "
        "'pSpeed' on SWC 'TargetSwc'"
    )
    PR_PORT = (
        "PR-PORT-PROTOTYPE /ComponentTypes/TargetSwc/pSpeed: PR (combined provide+require) ports have no "
        "SWCraft equivalent (Port.direction is provide|require only)"
    )
    GHOST_INTERFACE = (
        "R-PORT-PROTOTYPE /ComponentTypes/TargetSwc/rCalib: unresolved reference /PortInterfaces/IGhost "
        "(the file declares no interface at that path)"
    )
    GHOST_ACCESS = (
        "VARIABLE-ACCESS /ComponentTypes/TargetSwc/TargetSwc_InternalBehavior/TargetRunnable/W_ghost: "
        "port 'pGhost' is not declared on SWC 'TargetSwc' (reference /ComponentTypes/TargetSwc/pGhost)"
    )

    @staticmethod
    def _edited_export(tmp_path: Path, *replacements: tuple[str, str], old_options: bool = False) -> Path:
        """``TargetSwc``'s export with *replacements* applied to its text.

        *old_options* puts back the port API options an older writer wrote
        (``fidelity_strip_support``), so a renamed port leaves an option whose
        ``PORT-REF`` names no port -- the not-supported line.
        """
        _, arxml = export_target(tmp_path)
        if old_options:
            root = parse(arxml.read_bytes())
            restore_port_api_options(root)
            arxml.write_bytes(serialize(root))
        text = arxml.read_text(encoding="utf-8")
        for old, new in replacements:
            assert old in text, old
            text = text.replace(old, new)
        arxml.write_text(text, encoding="utf-8", newline="\n")
        return arxml

    def _two_sections_export(self, tmp_path: Path, schema: str = "AUTOSAR_4-2-2.xsd") -> Path:
        """Three defects and one unsupported line, met in that order: 1, 1, 1, 2."""
        return self._edited_export(
            tmp_path,
            ("<SHORT-NAME>rCalib</SHORT-NAME>", "<SHORT-NAME>pSpeed</SHORT-NAME>"),
            ("<SHORT-NAME>TMT_TargetRunnable</SHORT-NAME>", "<SHORT-NAME>IT_TargetRunnable</SHORT-NAME>"),
            ("AUTOSAR_4-2-2.xsd", schema),
            old_options=True,
        )

    def _abort(self, tmp_path: Path, arxml: Path) -> LossyComponentImportError:
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")
        with pytest.raises(LossyComponentImportError) as caught:
            import_component(str(arxml), str(project / "model"))
        assert files_of(project / "model") == before
        return caught.value

    def _two_section_lines(self, release: str) -> list[str]:
        return [
            self.DUPLICATE_PORT.format(release=release),
            self.DUPLICATE_EVENT.format(release=release),
            self.DUPLICATE_PORT_NAME.format(release=release),
            self.API_OPTION,
        ]

    def test_skip_lines_stay_flat_in_log_order_and_a_defect_carries_its_citation(self, tmp_path: Path) -> None:
        error = self._abort(tmp_path, self._two_sections_export(tmp_path))

        assert error.skip_lines == self._two_section_lines("R4.2.2")

    def test_the_message_groups_the_lines_by_section(self, tmp_path: Path) -> None:
        error = self._abort(tmp_path, self._two_sections_export(tmp_path))
        port, event, name, option = self._two_section_lines("R4.2.2")

        assert str(error) == (
            self.PREFIX
            + f"Defects of the export (3; the file breaks a rule of the standard, cited): {port}; {event}; {name}; "
            + f"Not supported by SWCraft (1): {option}"
        )

    def test_the_three_sections_print_in_order(self, tmp_path: Path) -> None:
        """The skip log meets the three sections 1, 2, 3; the outside-the-file heading says what it means.

        The outside-the-file line is a read through a port the component does not declare
        (invalid file content, refused at step 2); a port on an undeclared interface is
        answered by the late pass instead.
        """
        arxml = self._edited_export(
            tmp_path,
            ("<SHORT-NAME>TMT_TargetRunnable</SHORT-NAME>", "<SHORT-NAME>IT_TargetRunnable</SHORT-NAME>"),
            ("P-PORT-PROTOTYPE", "PR-PORT-PROTOTYPE"),
            (
                "<CAN-BE-INVOKED-CONCURRENTLY>false</CAN-BE-INVOKED-CONCURRENTLY>",
                "<CAN-BE-INVOKED-CONCURRENTLY>false</CAN-BE-INVOKED-CONCURRENTLY>"
                "<DATA-SEND-POINTS><VARIABLE-ACCESS><SHORT-NAME>W_ghost</SHORT-NAME><ACCESSED-VARIABLE>"
                "<AUTOSAR-VARIABLE-IREF>"
                '<PORT-PROTOTYPE-REF DEST="P-PORT-PROTOTYPE">/ComponentTypes/TargetSwc/pGhost</PORT-PROTOTYPE-REF>'
                '<TARGET-DATA-PROTOTYPE-REF DEST="VARIABLE-DATA-PROTOTYPE">/PortInterfaces/ISpeed/speed'
                "</TARGET-DATA-PROTOTYPE-REF></AUTOSAR-VARIABLE-IREF></ACCESSED-VARIABLE></VARIABLE-ACCESS>"
                "</DATA-SEND-POINTS>",
            ),
        )
        error = self._abort(tmp_path, arxml)
        event = self.DUPLICATE_EVENT.format(release="R4.2.2")

        assert error.skip_lines[:2] == [event, self.PR_PORT]
        assert len(error.skip_lines) == 3
        ghost = error.skip_lines[2]
        assert ghost == self.GHOST_ACCESS
        assert str(error) == (
            self.PREFIX
            + f"Defects of the export (1; the file breaks a rule of the standard, cited): {event}; "
            + f"Not supported by SWCraft (1): {self.PR_PORT}; "
            + "Outside the file (1; the file references content it does not declare): "
            + ghost
        )

    def test_a_port_on_an_interface_the_file_lacks_refuses_after_the_target_read(self, tmp_path: Path) -> None:
        """The ghost port's line is met by the late pass, once no target interface answers it."""
        error = self._abort(
            tmp_path, self._edited_export(tmp_path, (">/PortInterfaces/ICalib<", ">/PortInterfaces/IGhost<"))
        )

        assert self.GHOST_INTERFACE in error.skip_lines

    def test_a_section_with_no_line_is_left_out(self, tmp_path: Path) -> None:
        """A single-line abort: one unsupported port, one section, no defect heading."""
        error = self._abort(tmp_path, self._edited_export(tmp_path, ("P-PORT-PROTOTYPE", "PR-PORT-PROTOTYPE")))

        assert str(error) == self.PREFIX + f"Not supported by SWCraft ({len(error.skip_lines)}): " + "; ".join(
            error.skip_lines
        )
        assert "Defects of the export" not in str(error)
        assert "Outside the file" not in str(error)

    def test_a_4_3_0_file_cites_r4_3_0(self, tmp_path: Path) -> None:
        error = self._abort(tmp_path, self._two_sections_export(tmp_path, schema="AUTOSAR_4-3-0.xsd"))

        assert error.skip_lines == self._two_section_lines("R4.3.0")
        assert "R4.2.2" not in str(error)

    def test_a_file_declaring_another_release_cites_the_fallback_and_says_so(self, tmp_path: Path) -> None:
        error = self._abort(tmp_path, self._two_sections_export(tmp_path, schema="AUTOSAR_00051.xsd"))

        assert error.skip_lines == self._two_section_lines("R4.3.0")
        assert (
            "Defects of the export (3; the file breaks a rule of the standard, cited; cited from R4.3.0 — "
            "the file declares AUTOSAR_00051.xsd): "
        ) in str(error)

    def test_a_file_declaring_no_schema_cites_the_fallback_and_says_so(self, tmp_path: Path) -> None:
        arxml = self._edited_export(
            tmp_path,
            ("<SHORT-NAME>rCalib</SHORT-NAME>", "<SHORT-NAME>pSpeed</SHORT-NAME>"),
            ("<SHORT-NAME>TMT_TargetRunnable</SHORT-NAME>", "<SHORT-NAME>IT_TargetRunnable</SHORT-NAME>"),
            (' xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd"', ""),
            old_options=True,
        )
        error = self._abort(tmp_path, arxml)

        assert error.skip_lines == self._two_section_lines("R4.3.0")
        assert (
            "Defects of the export (3; the file breaks a rule of the standard, cited; cited from R4.3.0 — "
            "the file declares no schema): "
        ) in str(error)

    def test_a_data_elements_type_declared_nowhere_is_outside_the_file(self, tmp_path: Path) -> None:
        """The interface, and the port on it, are outside the file."""
        error = self._abort(
            tmp_path,
            self._edited_export(
                tmp_path,
                (">/DataTypes/Implementation/Speed_T</TYPE-TREF>", ">/DataTypes/Implementation/Ghost_T</TYPE-TREF>"),
            ),
        )

        interface_line = (
            "SENDER-RECEIVER-INTERFACE /PortInterfaces/ISpeed: data element 'speed': unresolved reference "
            "/DataTypes/Implementation/Ghost_T (the file declares no data type at that path)"
        )
        assert interface_line in error.skip_lines
        assert "Outside the file (" in str(error)
        assert "Not supported by SWCraft" not in str(error)
        assert "Defects of the export" not in str(error)

    def test_a_base_type_declared_nowhere_is_outside_the_file(self, tmp_path: Path) -> None:
        """The value type is outside the file; the interface typed by it stays SWCraft's, as map_interfaces decides."""
        error = self._abort(
            tmp_path,
            self._edited_export(
                tmp_path,
                (">/DataTypes/Base/float32_base</BASE-TYPE-REF>", ">/DataTypes/Base/ghost_base</BASE-TYPE-REF>"),
            ),
        )

        assert (
            "IMPLEMENTATION-DATA-TYPE /DataTypes/Implementation/Speed_T: unresolved reference "
            "/DataTypes/Base/ghost_base (the file "
            "declares no base type at that path)"
        ) in error.skip_lines
        outside = str(error).split("Outside the file (", 1)[1]
        assert "IMPLEMENTATION-DATA-TYPE /DataTypes/Implementation/Speed_T:" in outside

    def test_the_report_only_lines_are_unchanged(self, tmp_path: Path) -> None:
        """Deferred-tag lines are all not-supported: flat, uncited, rendered as ``"  - line"``."""
        arxml = self._edited_export(
            tmp_path,
            ("<ELEMENTS>", "<ELEMENTS><SW-ADDR-METHOD><SHORT-NAME>CODE</SHORT-NAME></SW-ADDR-METHOD>"),
        )
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"), dry_run=True)

        # Every ``ELEMENTS`` gains one; the first is the base types' package.
        assert "SW-ADDR-METHOD /DataTypes/Base/CODE: SW-ADDR-METHOD has no SWCraft representation" in report.skip_lines
        assert not any("[constr_" in candidate or "[TPS_" in candidate for candidate in report.skip_lines)
        rendered = report.render().splitlines()
        heading = rendered.index("Skipped out-of-scope elements:")
        assert rendered[heading + 1 : heading + 1 + len(report.skip_lines)] == [
            f"  - {candidate}" for candidate in report.skip_lines
        ]

    def test_every_blocking_entry_still_aborts(self, tmp_path: Path) -> None:
        """One skip line per blocking entry, whatever its section: nothing dropped, nothing added.

        Met here are sections 1 and 2: the reader's two defects and the mapper's
        duplicate port name and unsupported option.
        """
        arxml = self._two_sections_export(tmp_path)
        model = read_arxml(str(arxml))
        error = self._abort(tmp_path, arxml)

        assert [(entry.tag, entry.path) for entry in model.skip_log] == [
            (line.split(" ", 2)[0], line.split(" ", 2)[1].rstrip(":")) for line in error.skip_lines[:2]
        ]
        assert len(error.skip_lines) == 4


# Target-project ambiguity: duplicate names abort before any decision


class TestTargetAmbiguity:
    @pytest.mark.parametrize(
        ("layer_files", "dup_name"),
        [
            pytest.param(
                [
                    ("swc/body/DupA.yaml", {"name": "DupSwc"}),
                    ("swc/powertrain/DupB.yaml", {"name": "DupSwc"}),
                ],
                "DupSwc",
                id="swc",
            ),
            pytest.param(
                [
                    (
                        "interfaces/DupA.yaml",
                        {
                            "name": "IDup",
                            "kind": "sender_receiver",
                            "data_elements": [{"name": "v", "implementation_type": "uint8"}],
                        },
                    ),
                    (
                        "interfaces/DupB.yaml",
                        {
                            "name": "IDup",
                            "kind": "sender_receiver",
                            "data_elements": [{"name": "w", "implementation_type": "uint8"}],
                        },
                    ),
                ],
                "IDup",
                id="interface",
            ),
            pytest.param(
                [
                    # Two base types, so both files are in the base types' directory.
                    (
                        "data_types/base/DupA.yaml",
                        {"name": "Dup_T", "kind": "base_type", "size": 8, "encoding": "NONE"},
                    ),
                    (
                        "data_types/base/DupB.yaml",
                        {"name": "Dup_T", "kind": "base_type", "size": 16, "encoding": "NONE"},
                    ),
                ],
                "Dup_T",
                id="data_type",
            ),
            # The application types are a layer of their own, scanned in their own
            # directory (`import_.py`'s `application_type_files`).
            pytest.param(
                [
                    ("data_types/application/DupA.yaml", {"name": "DupApp_T", "kind": "application_type"}),
                    (
                        "data_types/application/DupB.yaml",
                        {"name": "DupApp_T", "kind": "enum", "literals": [{"name": "OFF", "value": 0}]},
                    ),
                ],
                "DupApp_T",
                id="application_type",
            ),
            # The scan reads this layer too, so the reserved-name check sees it.
            pytest.param(
                [
                    ("compositions/DupA.yaml", {"name": "DupComp", "title": "A"}),
                    ("compositions/DupB.yaml", {"name": "DupComp", "title": "B"}),
                ],
                "DupComp",
                id="composition",
            ),
        ],
    )
    def test_duplicate_names_in_target_abort_with_no_write(
        self, tmp_path: Path, layer_files: list[tuple[str, dict[str, Any]]], dup_name: str
    ) -> None:
        """Two target files sharing one `name` abort the import before any create/reuse/conflict decision."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        for rel_path, data in layer_files:
            write_source_yaml(model_root / rel_path, data)
        before = files_of(model_root)

        with pytest.raises(AmbiguousTargetProjectError, match=dup_name) as refused:
            import_component(str(arxml), str(project / "model"))

        assert files_of(model_root) == before
        # Each file by its storage name in the shared form, and in full only for a local terminal.
        shared, full = str(refused.value), refused.value.render(full_path=True)
        for rel_path, _data in layer_files:
            assert rel_path in shared and str(model_root / rel_path) not in shared, shared
            assert str(model_root / rel_path) in full, full
        assert str(tmp_path) not in shared and "\n".join(refused.value.duplicate_lines).count(str(tmp_path)) == 0

    def test_a_name_repeated_in_the_implementation_types_is_named_by_its_layer(self, tmp_path: Path) -> None:
        """The line names the group by its layer, ``implementation type``, never ``data type``."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        write_source_yaml(
            model_root / "data_types/base/ProbeDup_base.yaml",
            {"name": "ProbeDup_base", "kind": "base_type", "size": 8, "encoding": "NONE"},
        )
        for stem in ("DupA", "DupB"):
            write_source_yaml(
                model_root / f"data_types/implementation/{stem}.yaml",
                {"name": "ProbeDup", "kind": "value_type", "base": "ProbeDup_base"},
            )

        with pytest.raises(AmbiguousTargetProjectError) as refused:
            import_component(str(arxml), str(model_root))

        assert refused.value.duplicate_lines == [
            "implementation type name 'ProbeDup' is declared by 2 files: "
            "data_types/implementation/DupA.yaml, data_types/implementation/DupB.yaml"
        ]

    def test_an_application_type_and_an_implementation_type_of_one_name_are_not_ambiguous(self, tmp_path: Path) -> None:
        """One name declared once in each of the application and implementation layers is a pair, not a repeat."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        write_model_element(
            model_root,
            {"name": "ProbeShared_base", "kind": "base_type", "size": 8, "encoding": "NONE"},
        )
        write_model_element(model_root, {"name": "ProbeShared", "kind": "value_type", "base": "ProbeShared_base"})
        write_model_element(model_root, {"name": "ProbeShared", "kind": "application_type"})

        report = import_component(str(arxml), str(model_root))

        assert report.swc_action == "created"
        assert (model_root / "data_types" / "application" / "ProbeShared.yaml").is_file()
        assert (model_root / "data_types" / "implementation" / "ProbeShared.yaml").is_file()


class TestThePlannedCreatesFailClosedTwin:
    """``_planned_create_path``'s refusal, called directly.

    ``plan_component_import`` plans a create only for a name no file declares, so it
    cannot reach this branch; the refusal is the fail-closed twin a wrongly planning
    caller must meet rather than a file written over an element.
    """

    def test_a_plain_file_that_already_declares_the_name_is_refused_and_nothing_is_planned(
        self, tmp_path: Path
    ) -> None:
        model_root = tmp_path / "model"
        write_model_element(model_root, {"name": "Speed_T", "kind": "value_type", "base": "float32"})
        before = files_of(model_root)
        writes = _PlannedWrites()

        with pytest.raises(
            AmbiguousTargetProjectError, match="data_types/implementation/Speed_T.yaml already declares it"
        ):
            _planned_create_path(StorageAddress(model_root, "implementation_types", "Speed_T"), "data type", writes)

        assert (writes.planned_paths, writes.suffix_lines) == ([], [])
        assert files_of(model_root) == before


class TestAPathAnotherElementHoldsTakesASuffix:
    """A planned create whose plain file name another element's file holds takes the nearest free ``~N``.

    The file name is decided by the kernel's rule over the directory listing compared
    case-insensitively, so the occupant keeps its file and the answer is the same on
    every filesystem.
    """

    @pytest.mark.parametrize(
        ("rel_path", "data", "incoming_name", "suffixed", "label"),
        [
            pytest.param(
                "interfaces/ISpeed.yaml",
                {
                    "name": "IUnrelated",
                    "kind": "sender_receiver",
                    "data_elements": [{"name": "v", "implementation_type": "uint8"}],
                },
                "ISpeed",
                "interfaces/ISpeed~1.yaml",
                "interface",
                id="interface",
            ),
            # The occupant holds a base type's file; the incoming base type `float32_base` is the create it blocks.
            pytest.param(
                model_element_storage_name("float32_base", kind="base_type"),
                _UNRELATED_OCCUPANT,
                "float32_base",
                "data_types/base/float32_base~1.yaml",
                "data type",
                id="data_type",
            ),
            pytest.param(
                "swc/components/TargetSwc.yaml",
                {"name": "SomeOtherSwc"},
                "TargetSwc",
                "swc/components/TargetSwc~1.yaml",
                "SWC",
                id="swc",
            ),
        ],
    )
    def test_a_create_onto_a_held_path_keeps_the_occupant_and_takes_the_first_suffix(
        self,
        tmp_path: Path,
        rel_path: str,
        data: dict[str, Any],
        incoming_name: str,
        suffixed: str,
        label: str,
    ) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        write_source_yaml(model_root / rel_path, data)
        occupant = (model_root / rel_path).read_bytes()

        report = import_component(str(arxml), str(model_root))

        assert (model_root / rel_path).read_bytes() == occupant, "the element already stored keeps its file"
        written = yaml.safe_load((model_root / suffixed).read_text(encoding="utf-8"))
        assert written["name"] == incoming_name
        assert suffixed in {Path(path).relative_to(model_root).as_posix() for path in report.written_paths}
        assert report.file_suffix_lines == [
            f"{label} '{incoming_name}' written as {suffixed} -- its plain file name {rel_path} is already "
            "taken, compared case-insensitively; the name and its references are unchanged"
        ]
        assert report.render().count("Files suffixed for a case-insensitive collision (1;") == 1

    def test_a_file_differing_only_in_case_takes_the_same_suffix_on_every_filesystem(self, tmp_path: Path) -> None:
        """``ispeed.yaml`` holds ``ISpeed.yaml``'s name whatever the filesystem says: SWCraft's rule decides."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        # The target's `ispeed` is placed in a sub-package so it shares no package
        # with the incoming `ISpeed`; unplaced, the two are one name ignoring case
        # in one package and the import is refused. This case is about the file.
        write_source_yaml(
            model_root / "interfaces" / "ispeed.yaml",
            {
                "name": "ispeed",
                "kind": "sender_receiver",
                "data_elements": [{"name": "v", "implementation_type": "uint8"}],
                "package": "Legacy",
            },
        )

        import_component(str(arxml), str(model_root))

        assert {interface.name for interface in read_interfaces(str(model_root))} == {"ispeed", "ISpeed", "ICalib"}
        assert yaml.safe_load((model_root / "interfaces" / "ISpeed~1.yaml").read_text(encoding="utf-8"))["name"] == (
            "ISpeed"
        )

    def test_the_plan_the_protocol_derives_from_carries_no_file_name(self, tmp_path: Path) -> None:
        """The report the MCP tool renders names no file; the CLI's does.

        The protocol decides the file at its commit, so the plan keeps its suffix lines
        beside the report; ``import_component``'s report carries them, on a dry run too.
        """
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        write_source_yaml(model_element_path(model_root, "float32_base", kind="base_type"), _UNRELATED_OCCUPANT)

        plan = plan_component_import(str(arxml), str(model_root), dry_run=True)
        dry_run = import_component(str(arxml), str(model_root), dry_run=True)

        assert len(plan.file_suffix_lines) == 1
        assert plan.report.file_suffix_lines == []
        assert "~1" not in plan.report.render()
        assert dry_run.file_suffix_lines == list(plan.file_suffix_lines)
        assert [
            target.path.relative_to(model_root).as_posix()
            for target in plan.targets
            if target.layer in ("implementation_types", "base_types", "application_types")
        ] == [
            "data_types/base/float32_base~1.yaml" if name == "float32_base" else closure_type_storage_name(name)
            for name in _CLOSURE_TYPES_IN_SOURCE_ORDER
        ]


def _duplicate_element_with_new_name(arxml_path: Path, old_name: str, new_name: str) -> None:
    """Insert a deep copy of the element whose ``SHORT-NAME`` is *old_name*, renamed *new_name*, after it.

    Builds an export holding two names that collide only by case, which
    case-sensitive source tooling can produce.
    """
    ET.register_namespace("", R4_NAMESPACE)
    tree = ET.parse(arxml_path)
    root = tree.getroot()
    short_name_tag = f"{{{R4_NAMESPACE}}}SHORT-NAME"
    for parent in root.iter():
        for idx, child in enumerate(list(parent)):
            short_name = child.find(short_name_tag)
            if short_name is not None and short_name.text == old_name:
                clone = copy.deepcopy(child)
                clone.find(short_name_tag).text = new_name
                parent.insert(idx + 1, clone)
                tree.write(arxml_path, xml_declaration=True, encoding="UTF-8")
                return
    raise AssertionError(f"no element with SHORT-NAME {old_name!r} found in {arxml_path}")


def _export_collide_component(tmp_path: Path, tag: str) -> Path:
    """Export the smallest closure where a data type and an interface are both new creates.

    One value type over one base type, one sender-receiver interface typed by it and one
    SWC providing it; the clone that makes the collision is each caller's own.
    """
    model_root = tmp_path / f"source_model_{tag}"
    dt = model_root / "data_types"
    write_source_yaml(
        model_element_path(model_root, "float32", kind="base_type"),
        {"name": "float32", "kind": "base_type", "size": 32, "encoding": "IEEE754", "native_declaration": "float"},
    )
    write_source_yaml(dt / "Speed_T.yaml", {"name": "Speed_T", "kind": "value_type", "base": "float32"})
    ifaces = model_root / "interfaces"
    write_source_yaml(
        ifaces / "ICollide.yaml",
        {
            "name": "ICollide",
            "kind": "sender_receiver",
            "data_elements": [{"name": "v", "implementation_type": "Speed_T"}],
        },
    )
    swc = model_root / "swc"
    write_source_yaml(
        swc / "body" / "CollideSwc.yaml",
        {
            "name": "CollideSwc",
            "ports": [{"name": "pOut", "direction": "provide", "interface": "ICollide"}],
            "handle_termination_and_restart": "no_support",
        },
    )
    arxml = tmp_path / f"CollideSwc_{tag}.arxml"
    export_component(str(model_root), "CollideSwc", str(arxml))
    return arxml


#: The colliding pair each layer contributes: the exported name and the clone's.
_COLLIDING_PAIR = {"data_type": ("Speed_T", "speed_t"), "interface": ("ICollide", "icollide")}


def _export_self_colliding_component(tmp_path: Path, layer: str) -> Path:
    """A component export introducing two new same-layer elements whose names differ only in case.

    The clone is declared in a second package, ``Zeta``, which sorts after the
    original's, so source-path order and name order agree here; the import places
    the clone in ``Zeta``. In one package the pair is the source's own
    ``[constr_2508]`` defect (:func:`_export_same_package_colliding_component`).
    """
    arxml = _export_collide_component(tmp_path, layer)
    declared, clone = _COLLIDING_PAIR[layer]
    _duplicate_element_into_an_earlier_package(arxml, declared, clone, "Zeta")
    return arxml


def _export_same_package_colliding_component(tmp_path: Path, layer: str) -> Path:
    """The self-colliding export with the clone the original's sibling in ONE package."""
    arxml = _export_collide_component(tmp_path, f"{layer}_same_package")
    declared, clone = _COLLIDING_PAIR[layer]
    _duplicate_element_with_new_name(arxml, declared, clone)
    return arxml


#: What each self-colliding export writes: the two creates, in planning order
#: (name order, ``'S' < 's'`` and ``'I' < 'i'``), under the plain name and ``~1``.
_SELF_COLLIDING_FILES = {
    "data_type": (
        "data type",
        {"data_types/implementation/Speed_T.yaml": "Speed_T", "data_types/implementation/speed_t~1.yaml": "speed_t"},
    ),
    "interface": ("interface", {"interfaces/ICollide.yaml": "ICollide", "interfaces/icollide~1.yaml": "icollide"}),
}


class TestSelfCollidingCreatesTakeTheirOwnFiles:
    """Two brand-new names of one import differing only in case are two files.

    Each create asks the kernel for its file with the paths already planned as
    *reserved*, so the second sees the first's planned name before anything is written.
    """

    @pytest.mark.parametrize("layer", ["data_type", "interface"])
    def test_two_new_creates_differing_only_in_case_are_written_to_the_plain_name_and_the_first_suffix(
        self, tmp_path: Path, layer: str
    ) -> None:
        arxml = _export_self_colliding_component(tmp_path, layer)
        project = init_project(tmp_path / f"proj_{layer}")
        model_root = project / "model"
        label, files = _SELF_COLLIDING_FILES[layer]

        report = import_component(str(arxml), str(model_root))

        for relative, identity in files.items():
            assert yaml.safe_load((model_root / relative).read_text(encoding="utf-8"))["name"] == identity
        (_plain, first), (suffixed, second) = files.items()
        assert report.file_suffix_lines == [
            f"{label} '{second}' written as {suffixed} -- its plain file name "
            f"{suffixed.replace('~1', '')} is already taken, compared case-insensitively; the name and its "
            "references are unchanged"
        ]
        names = read_data_types(str(model_root)) if layer == "data_type" else read_interfaces(str(model_root))
        assert {first, second} <= {element.name for element in names}
        # The clone's own package names it, the original stays in the root.
        assert {element.name: element.package for element in names if element.name in (first, second)} == {
            first: None,
            second: "Zeta",
        }

    @pytest.mark.parametrize("layer", ["data_type", "interface"])
    def test_the_same_pair_in_one_package_is_refused_with_nothing_written(self, tmp_path: Path, layer: str) -> None:
        """Two case-only spellings of ONE source package break the source's own ``[constr_2508]``."""
        arxml = _export_same_package_colliding_component(tmp_path, layer)
        project = init_project(tmp_path / f"proj_{layer}_same")
        model_root = project / "model"
        before = files_of(model_root)

        with pytest.raises(ReservedNameError, match=r"\[constr_2508\]"):
            import_component(str(arxml), str(model_root))

        assert files_of(model_root) == before

    @pytest.mark.parametrize("layer", ["data_type", "interface"])
    def test_a_dry_run_reports_the_suffix_and_writes_nothing(self, tmp_path: Path, layer: str) -> None:
        """The planner decides the file names, so a dry run reports what the apply would write."""
        arxml = _export_self_colliding_component(tmp_path, layer)
        project = init_project(tmp_path / f"proj_{layer}_dry")
        model_root = project / "model"
        before = files_of(model_root)

        report = import_component(str(arxml), str(model_root), dry_run=True)

        assert len(report.file_suffix_lines) == 1
        assert "~1.yaml" in report.file_suffix_lines[0]
        assert files_of(model_root) == before


# The two importers plan their creates in one order, the export's own
# source-path order. The pair below is declared in a package that sorts BEFORE
# the original's, so path order is the reverse of name order -- the one shape
# in which the two orders give different answers.


def _duplicate_element_into_an_earlier_package(arxml_path: Path, old_name: str, new_name: str, package: str) -> None:
    """Deep-copy the element named *old_name* into a new ``AR-PACKAGE`` *package*, renamed *new_name*.

    The package is appended last in document order while its name sorts first, so the
    source-path order is neither the document order nor the name order.
    """
    ET.register_namespace("", R4_NAMESPACE)
    tree = ET.parse(arxml_path)
    root = tree.getroot()
    short_name_tag = f"{{{R4_NAMESPACE}}}SHORT-NAME"
    packages = root.find(f"{{{R4_NAMESPACE}}}AR-PACKAGES")
    for parent in root.iter():
        for child in list(parent):
            short_name = child.find(short_name_tag)
            if short_name is not None and short_name.text == old_name:
                clone = copy.deepcopy(child)
                clone.find(short_name_tag).text = new_name
                new_package = ET.SubElement(packages, f"{{{R4_NAMESPACE}}}AR-PACKAGE")
                ET.SubElement(new_package, short_name_tag).text = package
                ET.SubElement(new_package, f"{{{R4_NAMESPACE}}}ELEMENTS").append(clone)
                tree.write(arxml_path, xml_declaration=True, encoding="UTF-8")
                return
    raise AssertionError(f"no element with SHORT-NAME {old_name!r} found in {arxml_path}")


#: ``AppIfaces`` and ``AppTypes`` both sort before ``DataTypes`` and
#: ``PortInterfaces``, the packages a component export declares its closure in.
_EARLIER_PACKAGE = {"data_type": "AppTypes", "interface": "AppIfaces"}

#: What the export's path order gives each pair: the CLONE holds the plain file
#: name and the exported element takes ``~1`` — the opposite of what the name
#: order (``'S' < 's'``, ``'I' < 'i'``) gives, which is what makes the case red.
_PATH_ORDER_FILES = {
    "data_type": (
        "data type",
        {"data_types/implementation/speed_t.yaml": "speed_t", "data_types/implementation/Speed_T~1.yaml": "Speed_T"},
    ),
    "interface": ("interface", {"interfaces/icollide.yaml": "icollide", "interfaces/ICollide~1.yaml": "ICollide"}),
}


def _export_cross_package_colliding_component(tmp_path: Path, layer: str) -> Path:
    """The self-colliding export again, with the clone declared in an earlier package."""
    arxml = _export_collide_component(tmp_path, f"{layer}_cross_package")
    declared, clone = _COLLIDING_PAIR[layer]
    _duplicate_element_into_an_earlier_package(arxml, declared, clone, _EARLIER_PACKAGE[layer])
    return arxml


def _layer_files(model_root: Path, layer_directory: str) -> dict[str, str]:
    """Every file of one layer directory, by storage name, to the identity it declares."""
    return {
        path.relative_to(model_root).as_posix(): yaml.safe_load(path.read_text(encoding="utf-8"))["name"]
        for path in model_root.glob(f"{layer_directory}/*.yaml")
    }


class TestBothImportersPlanTheirCreatesInTheExportsOwnOrder:
    """``import component`` takes the export's source-path order, as ``import model`` does.

    The first of a case-insensitively matching pair gets the plain file and the next
    ``~1``, decided by the export's source-path order; a plan in name order would hand the plain file to the other
    element.

    Does not reach: an element an earlier import stored (found by its declared
    identity, not re-ordered); the file-name rule itself
    (``arxml_import.report.allocated_file``); any case-sensitive filesystem (the
    suffix is decided with ``str.casefold()``); a tree already holding two files
    differing only in case (``rule:storage.filename-case-collision``).
    """

    @pytest.mark.parametrize("layer", ["data_type", "interface"])
    def test_the_clone_declared_in_an_earlier_package_takes_the_plain_file(self, tmp_path: Path, layer: str) -> None:
        arxml = _export_cross_package_colliding_component(tmp_path, layer)
        project = init_project(tmp_path / f"proj_{layer}_paths")
        model_root = project / "model"
        label, files = _PATH_ORDER_FILES[layer]

        report = import_component(str(arxml), str(model_root))

        for relative, identity in files.items():
            assert yaml.safe_load((model_root / relative).read_text(encoding="utf-8"))["name"] == identity
        # The pair shares one root package ignoring case, so the clone -- the
        # member not at `/{Root}/{name}` -- is placed in its source package's last
        # segment, and the exported element stays in the root.
        (plain, _first), (suffixed, second) = files.items()
        assert yaml.safe_load((model_root / plain).read_text(encoding="utf-8"))["package"] == _EARLIER_PACKAGE[layer]
        assert "package" not in yaml.safe_load((model_root / suffixed).read_text(encoding="utf-8"))
        assert report.file_suffix_lines == [
            f"{label} '{second}' written as {suffixed} -- its plain file name "
            f"{suffixed.replace('~1', '')} is already taken, compared case-insensitively; the name and its "
            "references are unchanged"
        ]

    @pytest.mark.parametrize(
        "layer,directory", [("data_type", "data_types/implementation"), ("interface", "interfaces")]
    )
    def test_import_model_over_the_same_export_writes_the_same_files(
        self, tmp_path: Path, layer: str, directory: str
    ) -> None:
        """The oracle: ``run_import`` over the same bytes writes the same files.

        A component closure is a model with one SWC and no composition content, so
        ``run_import`` accepts the file.
        """
        arxml = _export_cross_package_colliding_component(tmp_path, layer)
        component_project = init_project(tmp_path / f"proj_{layer}_component")
        model_project = init_project(tmp_path / f"proj_{layer}_model")

        import_component(str(arxml), str(component_project / "model"))
        # `force`: the scaffolded project is not empty (Root.yaml and the two
        # hardware elements), and the import is not what is under test here.
        run_import(str(arxml), str(model_project / "swcraft.yaml"), force=True)

        expected = dict(_PATH_ORDER_FILES[layer][1])
        component_files = _layer_files(component_project / "model", directory)
        assert component_files == _layer_files(model_project / "model", directory)
        assert component_files == expected
        if layer == "data_type":
            # The base type, no collision of its own, in its own layer's directory.
            base_directory = model_element_storage_name("float32", kind="base_type").rsplit("/", 1)[0]
            base_files = _layer_files(component_project / "model", base_directory)
            assert base_files == _layer_files(model_project / "model", base_directory)
            assert base_files == {"data_types/base/float32.yaml": "float32"}

    def test_the_report_lists_the_creates_in_that_order_with_no_collision_anywhere(self, tmp_path: Path) -> None:
        """The planning order is the report's listing order too, visible without a collision.

        Three data types whose path order and name order disagree and none collides, so
        the listing alone tells the orders apart.
        """
        arxml = _export_collide_component(tmp_path, "listing_order")
        _duplicate_element_into_an_earlier_package(arxml, "Speed_T", "Zulu_T", "AppTypes")
        project = init_project(tmp_path / "proj_listing_order")

        report = import_component(str(arxml), str(project / "model"))

        # /AppTypes/Zulu_T < /DataTypes/Base/float32 < /DataTypes/Implementation/Speed_T (the layer packages).
        assert report.created_data_types == ["Zulu_T", "float32", "Speed_T"]
        assert sorted(report.created_data_types) != report.created_data_types
        # No name in it collides with another case-insensitively, so nothing
        # here is the suffix rule's business.
        assert report.file_suffix_lines == []
        assert len({name.casefold() for name in report.created_data_types}) == 3
        rendered = report.render().split("\n")
        listed = rendered[rendered.index("CREATED 3 data type(s)") + 1 :][:3]
        assert listed == ["  - Zulu_T", "  - float32", "  - Speed_T"]


# Identical shared definitions: silent reuse, no duplicate files


class TestSharedReuse:
    def test_identical_shared_defs_are_reused_silently(self, tmp_path: Path) -> None:
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        # the target project already declares the exact shared interfaces
        # and data types the component references (authored form)
        for name in ("ISpeed", "ICalib"):
            (model_root / "interfaces" / f"{name}.yaml").write_bytes(
                (Path(source_root) / "interfaces" / f"{name}.yaml").read_bytes()
            )
        for name in CLOSURE_TYPE_NAMES:
            target = model_root / closure_type_storage_name(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((Path(source_root) / closure_type_storage_name(name)).read_bytes())
        shared_before = {
            p.relative_to(model_root).as_posix(): p.read_bytes()
            for p in [
                *model_root.glob("interfaces/*.yaml"),
                *model_root.glob("data_types/implementation/*.yaml"),
                *model_root.glob("data_types/base/*.yaml"),
                *model_root.glob("data_types/application/*.yaml"),
            ]
        }

        report = import_component(str(arxml), str(project / "model"))

        # everything shared was reused — nothing created, nothing rewritten
        assert report.reused_interfaces == ["ICalib", "ISpeed"]
        assert report.reused_data_types == _CLOSURE_TYPES_IN_SOURCE_ORDER
        assert report.created_interfaces == []
        assert report.created_data_types == []
        assert report.swc_action == "created"
        assert len(report.written_paths) == 1
        assert report.written_paths[0].endswith("TargetSwc.yaml")
        shared_after = {
            p.relative_to(model_root).as_posix(): p.read_bytes()
            for p in [
                *model_root.glob("interfaces/*.yaml"),
                *model_root.glob("data_types/implementation/*.yaml"),
                *model_root.glob("data_types/base/*.yaml"),
                *model_root.glob("data_types/application/*.yaml"),
            ]
        }
        assert shared_after == shared_before  # no duplicate/rewritten files

    def test_reimporting_the_same_export_is_a_full_noop(self, tmp_path: Path) -> None:
        """A second import of the same export is a full no-op: SWC unchanged, every shared definition reused."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        import_component(str(arxml), str(project / "model"))
        before = files_of(project / "model")

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc_action == "unchanged"
        assert report.reused_interfaces == ["ICalib", "ISpeed"]
        assert report.reused_data_types == _CLOSURE_TYPES_IN_SOURCE_ORDER
        assert report.written_paths == []
        assert files_of(project / "model") == before


# dry_run: accurate report, zero writes


class TestDryRun:
    def test_dry_run_writes_nothing_and_reports_accurately(self, tmp_path: Path) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        dry_report = import_component(str(arxml), str(project / "model"), dry_run=True)

        assert dry_report.dry_run is True
        assert dry_report.swc == "TargetSwc"
        assert dry_report.swc_action == "created"
        assert dry_report.created_interfaces == ["ICalib", "ISpeed"]
        assert dry_report.created_data_types == _CLOSURE_TYPES_IN_SOURCE_ORDER
        assert dry_report.written_paths == []
        assert files_of(project / "model") == before
        assert "DRY RUN" in dry_report.render()

        # the real run then performs exactly what the dry run reported
        real_report = import_component(str(arxml), str(project / "model"))
        assert real_report.created_interfaces == dry_report.created_interfaces
        assert real_report.created_data_types == dry_report.created_data_types
        assert real_report.swc_action == dry_report.swc_action
        # the closure's types + 2 interfaces + 1 SWC
        assert len(real_report.written_paths) == len(CLOSURE_TYPE_NAMES) + 3


class TestAViewIn:
    """The import takes a view of the target and answers as it does for the root."""

    def test_on_a_view_the_plan_is_the_roots_and_a_second_plan_reads_nothing(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        _, arxml = export_target(tmp_path)
        model_root = str(init_project(tmp_path / "proj") / "model")
        view = ModelView(model_root)

        # Each plan mints the same values, so the plans compare whole.
        first = plan_component_import(str(arxml), view)
        fixed_uuids.clear()
        reads = count_view_reads_by_root(monkeypatch)
        second = plan_component_import(str(arxml), view)
        fixed_uuids.clear()

        assert reads == {}
        assert first == second == plan_component_import(str(arxml), model_root)
        assert first.targets

    def test_on_a_view_the_import_writes_the_roots_files_and_report(
        self, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        _, arxml = export_target(tmp_path)
        by_root = init_project(tmp_path / "by_root") / "model"
        fixed_uuids.clear()  # each scaffold mints its root composition's one value: both get fixed_uuid(1)
        by_view = init_project(tmp_path / "by_view") / "model"

        from_root = import_component(str(arxml), str(by_root))
        del fixed_uuids[1:]  # both imports mint from fixed_uuid(2) on
        from_view = import_component(str(arxml), ModelView(str(by_view)))

        assert files_of(by_view) == files_of(by_root)
        assert report_fields_without_paths(from_view) == report_fields_without_paths(from_root)
        assert [Path(path).relative_to(by_view).as_posix() for path in from_view.written_paths] == [
            Path(path).relative_to(by_root).as_posix() for path in from_root.written_paths
        ]
        assert from_root.written_paths


class TestSharedDefinitionConflicts:
    @pytest.mark.parametrize("update", [False, True], ids=["default", "update=True"])
    @pytest.mark.parametrize(
        ("rel_path", "divergent", "conflict_name"),
        [
            # A base type and a value type may share a name, so the divergent target
            # base type is the closure's own `float32_base`.
            pytest.param(
                model_element_storage_name("float32_base", kind="base_type"),
                {"name": "float32_base", "kind": "base_type", "size": 16, "encoding": "NONE"},
                "float32_base",
                id="data_type",
            ),
            pytest.param(
                "interfaces/ISpeed.yaml",
                {
                    "name": "ISpeed",
                    "kind": "sender_receiver",
                    "data_elements": [{"name": "speed", "implementation_type": "float32"}],
                },
                "ISpeed",
                id="interface",
            ),
        ],
    )
    def test_divergent_shared_definition_always_rejects(
        self,
        tmp_path: Path,
        rel_path: str,
        divergent: dict[str, Any],
        conflict_name: str,
        update: bool,
    ) -> None:
        """A divergent shared interface/data type rejects the whole import, ``update=True`` included.

        Updating a shared definition needs impact analysis over every consumer, so there
        is no per-import override.
        """
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        write_source_yaml(model_root / rel_path, divergent)
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match=conflict_name) as exc_info:
            import_component(str(arxml), str(project / "model"), update=update)

        assert any(conflict_name in entry for entry in exc_info.value.conflicts)
        assert files_of(model_root) == before


class TestSwcUpdate:
    def test_divergent_swc_rejected_by_default(self, tmp_path: Path) -> None:
        """The imported SWC's own file already exists and diverges: rejected by default.

        It is rejected unless the caller explicitly opts into ``update=True``."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", DIVERGENT_TARGET_SWC)
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match="TargetSwc") as exc_info:
            import_component(str(arxml), str(project / "model"))

        assert any("TargetSwc" in entry for entry in exc_info.value.conflicts)
        assert files_of(model_root) == before

    def test_update_replaces_only_the_swc_own_file(self, tmp_path: Path) -> None:
        """``update=True`` writes only the SWC's own file, leaving every other file byte-identical.

        The path is the one the target scan recorded, never a re-derived ``swc/components/`` one.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        existing_swc_file = model_root / "swc" / "body" / "TargetSwc.yaml"
        write_source_yaml(existing_swc_file, DIVERGENT_TARGET_SWC)
        before = files_of(model_root)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.swc_action == "updated"
        assert report.written_paths == [str(existing_swc_file)]
        assert not (model_root / "swc" / "components" / "TargetSwc.yaml").exists()
        # the replaced file now round-trips Pydantic-equal to the source SWC
        source_swcs = {s.name: s for s in read_swc_model(source_root)}
        target_swcs = read_swc_model(str(model_root))
        assert [s.name for s in target_swcs] == ["TargetSwc"]
        assert without_uuids(target_swcs[0]) == source_swcs["TargetSwc"]
        # only that one file changed; nothing appeared or disappeared
        after = files_of(model_root)
        assert set(after) == set(before)
        changed = {rel for rel in before if before[rel] != after[rel]}
        assert changed == {existing_swc_file.relative_to(model_root).as_posix()}

    def test_update_report_includes_semantic_diff_preview(self, tmp_path: Path) -> None:
        """An ``update=True`` replacement carries a semantic diff preview of what changed on that SWC."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", DIVERGENT_TARGET_SWC)

        report = import_component(str(arxml), str(project / "model"), update=True)

        preview = report.swc_diff_preview
        assert "~ TargetSwc" in preview
        # The preview renders the item that appeared, not both whole lists; asserting
        # on the field names alone would stay green if the detail were lost.
        assert "ports:\n        + rCalib (added)" in preview
        assert "runnables:\n        + TargetRunnable (added)" in preview
        assert "pSpeed" not in preview, "the port both sides share is restated"
        rendered = report.render()
        assert "diff preview" in rendered
        assert "~ TargetSwc" in rendered

    def test_no_diff_preview_without_an_update(self, tmp_path: Path) -> None:
        """A plain create carries no diff preview.

        The preview exists only for the explicit replacement path."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc_action == "created"
        assert report.swc_diff_preview == ""
        assert "diff preview" not in report.render()

    def test_shared_conflict_aborts_even_with_update_eligible_swc(self, tmp_path: Path) -> None:
        """A shared conflict aborts the import even beside an update-eligible SWC, ``update=True`` included."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        # A base type named like a value type is no conflict, so the divergent shared
        # definition is a base type of the closure's own name.
        write_model_element(model_root, {"name": "float32_base", "kind": "base_type", "size": 16, "encoding": "NONE"})
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", DIVERGENT_TARGET_SWC)
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match="float32_base") as exc_info:
            import_component(str(arxml), str(project / "model"), update=True)

        assert any("float32_base" in entry for entry in exc_info.value.conflicts)
        assert files_of(model_root) == before


class TestAtomicApply:
    def test_rename_failure_rolls_back_every_touched_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A rename failure mid-``os.replace`` loop leaves the model root exactly as it was.

        The plan holds new files and one ``--update``-replaced file: its bytes are
        restored, every new file is absent, no ``.tmp`` is left, over the full listing.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        # one existing file the update will replace (the SWC, divergent) --
        # shared defs stay absent so the plan also creates brand-new files
        existing_swc_file = model_root / "swc" / "body" / "TargetSwc.yaml"
        write_source_yaml(existing_swc_file, DIVERGENT_TARGET_SWC)
        before = files_of(model_root)

        dirs_before = _dir_snapshot(model_root)
        real_replace = os.replace
        calls = {"count": 0}
        replaced_dsts: list[str] = []

        def flaky_replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
            calls["count"] += 1
            if calls["count"] == 3:
                raise PermissionError("injected rename failure")
            real_replace(src, dst, *args, **kwargs)
            replaced_dsts.append(str(dst))

        monkeypatch.setattr("os.replace", flaky_replace)
        with pytest.raises(PermissionError, match="injected rename failure"):
            import_component(str(arxml), str(project / "model"), update=True)
        monkeypatch.undo()

        # some replaces really happened before the injected failure, so the
        # rollback (not a never-started apply) is what's being asserted
        assert calls["count"] == 3
        # The update-replaced SWC was replaced before the failure, so the restore-prior-bytes
        # branch ran; a write-plan order that leaves it unreplaced fails here.
        assert str(existing_swc_file) in replaced_dsts
        after = files_of(model_root)
        assert after == before  # full listing + bytes, nothing else
        assert existing_swc_file.read_bytes() == before[existing_swc_file.relative_to(model_root).as_posix()]
        assert list(model_root.rglob("*.tmp")) == []
        # no brand-new (now empty) directories left behind either
        assert _dir_snapshot(model_root) == dirs_before

    def test_staged_write_failure_cleans_tmp_files_and_created_dirs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failure while staging the ``.tmp`` writes removes every staged sibling and every new directory."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        before = files_of(model_root)
        dirs_before = _dir_snapshot(model_root)

        real_write_text = Path.write_text
        calls = {"count": 0}

        def flaky_write_text(self: Path, *args: Any, **kwargs: Any) -> int:
            if self.name.endswith(".tmp"):
                calls["count"] += 1
                if calls["count"] == 3:
                    raise OSError("injected staged-write failure")
            return real_write_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", flaky_write_text)
        with pytest.raises(OSError, match="injected staged-write failure"):
            import_component(str(arxml), str(project / "model"))
        monkeypatch.undo()

        assert calls["count"] == 3  # two staged writes really happened first
        assert list(model_root.rglob("*.tmp")) == []
        assert files_of(model_root) == before
        assert _dir_snapshot(model_root) == dirs_before
        assert not (model_root / "swc" / "components").exists()


# Direct enum-typed interface references: SWCraft's own writer emits them, so
# the paired importer accepts them too.


class TestDirectEnumInterface:
    """An enumeration a port speaks is paired by a mapping set the component names.

    Without the set the component is ``rule:data-type.application-type-unmapped``'s and
    its export is refused, so the round trip is claimed on a model the gate accepts.
    """

    def _build_enum_model(self, tmp_path: Path) -> str:
        model_root = tmp_path / "enum_model"
        write_model_element(
            model_root,
            {
                "name": "Gear_T",
                "kind": "enum",
                "literals": [{"name": "PARK", "value": 0}, {"name": "DRIVE", "value": 1}],
            },
        )
        write_model_element(
            model_root,
            {"name": "GearByte", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8"},
        )
        write_model_element(model_root, {"name": "GearRaw", "kind": "value_type", "base": "GearByte"})
        write_model_element(
            model_root,
            {"name": "GearMaps", "maps": [{"application": "Gear_T", "implementation": "GearRaw"}]},
            layer="mapping_sets",
        )
        write_source_yaml(
            model_root / "interfaces" / "IGear.yaml",
            {
                "name": "IGear",
                "kind": "sender_receiver",
                "data_elements": [{"name": "gear", "application_type": "Gear_T"}],
            },
        )
        write_source_yaml(
            model_root / "interfaces" / "IGearCmd.yaml",
            {
                "name": "IGearCmd",
                "kind": "client_server",
                "operations": [
                    {
                        "name": "RequestGear",
                        "arguments": [{"name": "target", "direction": "in", "application_type": "Gear_T"}],
                    }
                ],
            },
        )
        write_source_yaml(
            model_root / "swc" / "body" / "GearSwc.yaml",
            {
                "name": "GearSwc",
                "type": "application",
                "ports": [
                    {"name": "pGear", "direction": "provide", "interface": "IGear"},
                    {"name": "rGearCmd", "direction": "require", "interface": "IGearCmd"},
                ],
                "data_type_mappings": ["GearMaps"],
                "handle_termination_and_restart": "no_support",
            },
        )
        return str(model_root)

    def test_direct_enum_data_element_and_argument_round_trip(self, tmp_path: Path) -> None:
        """An SWC with directly enum-typed SR data element and CS argument round-trips.

        An SWC whose SR data element AND CS argument are enum-typed
        directly (no record wrapper) exports AND imports — Pydantic-equal
        round trip, the enum arrives as an enum."""
        source_root = self._build_enum_model(tmp_path)
        arxml = tmp_path / "GearSwc.arxml"
        export_component(source_root, "GearSwc", str(arxml))
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc_action == "created"
        assert report.created_interfaces == ["IGear", "IGearCmd"]
        assert sorted(report.created_data_types) == ["GearByte", "GearRaw", "Gear_T"]
        assert report.created_mapping_sets == ["GearMaps"]
        target_root = str(project / "model")
        source_ifaces = {i.name: i for i in read_interfaces(source_root)}
        target_ifaces = {i.name: without_uuids(i) for i in read_interfaces(target_root)}
        assert target_ifaces["IGear"] == source_ifaces["IGear"]
        assert target_ifaces["IGearCmd"] == source_ifaces["IGearCmd"]
        source_types = {d.name: d for d in type_layer_elements(source_root)}
        target_types = {d.name: without_uuids(d) for d in type_layer_elements(target_root)}
        assert target_types["Gear_T"] == source_types["Gear_T"]
        source_swcs = {s.name: s for s in read_swc_model(source_root)}
        assert without_uuids(read_swc_model(target_root)[0]) == source_swcs["GearSwc"]


# ARXML-representable projection: fields the generated ARXML cannot carry
# (description, a value type's unit, authored port order) never turn an
# identical target definition into a conflict.


class TestRepresentableProjection:
    def test_target_descriptions_units_and_limits_do_not_conflict(self, tmp_path: Path) -> None:
        """Identical shared defs carrying metadata ARXML cannot represent are a silent, byte-identical reuse.

        The metadata: an interface description, a value type's unit, data type descriptions.
        A value type's ``value_min``/``value_max`` are written, so compared
        (``test_value_type_range.py``). A ``native_declaration`` equal to the type's name
        is ``test_component_import_data_types.py::TestANativeDeclarationEqualToTheTypeNameSurvivesTheExchange``'s.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        # layer authored, ARXML-unrepresentable metadata on top
        write_source_yaml(
            model_root / "interfaces" / "ISpeed.yaml",
            {
                "name": "ISpeed",
                "kind": "sender_receiver",
                "description": "Vehicle speed (authored by the integrator)",
                "data_elements": [
                    {"name": "speed", "implementation_type": "Speed_T"},
                    {"name": "pose", "application_type": "Pose_T"},
                ],
            },
        )
        write_model_element(
            model_root,
            {
                "name": "Speed_T",
                "kind": "value_type",
                "base": "float32_base",
                "unit": "km/h",
                "description": "Speed in km/h",
            },
        )
        # The target holds the source's split -- a value type `float32` over the
        # base type `float32_base` -- with its own prose.
        write_model_element(
            model_root,
            {"name": "float32", "kind": "value_type", "base": "float32_base", "description": "IEEE754 single"},
        )
        write_model_element(
            model_root,
            {
                "name": "float32_base",
                "kind": "base_type",
                "size": 32,
                "encoding": "IEEE754",
                # The writer emits the declared value and derives none, so the
                # authored value that is no divergence is the source's own.
                "native_declaration": "float32",
                "description": "IEEE754 single",
            },
        )
        before = files_of(model_root)

        report = import_component(str(arxml), str(project / "model"))

        assert report.reused_interfaces == ["ICalib", "ISpeed"]
        assert report.reused_data_types == _CLOSURE_TYPES_IN_SOURCE_ORDER
        assert report.created_interfaces == []
        assert report.created_data_types == []
        after = files_of(model_root)
        # the authored files (metadata included) were never rewritten
        for rel in (
            "interfaces/ISpeed.yaml",
            "data_types/implementation/Speed_T.yaml",
            "data_types/implementation/float32.yaml",
        ):
            assert after[rel] == before[rel]

    def test_swc_with_metadata_and_require_first_port_order_is_unchanged(self, tmp_path: Path) -> None:
        """A target SWC differing only in descriptions and require-first port order compares ``unchanged``.

        No forced ``--update`` strips the authored metadata.
        """
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        write_source_yaml(
            model_root / "swc" / "body" / "TargetSwc.yaml",
            {
                "name": "TargetSwc",
                "type": "application",
                "description": "authored description",
                "ports": [
                    # require port FIRST -- the writer always emits P-ports
                    # before R-ports (`_ordered_ports()`)
                    {
                        "name": "rCalib",
                        "direction": "require",
                        "interface": "ICalib",
                        "description": "calibration input",
                    },
                    {"name": "pSpeed", "direction": "provide", "interface": "ISpeed"},
                ],
                "runnables": [
                    {
                        "name": "TargetRunnable",
                        "min_start_interval": 0.005,
                        "events": [{"type": "timing", "period": 0.01}, {"type": "init"}],
                    }
                ],
                "handle_termination_and_restart": "no_support",
            },
        )
        before = files_of(model_root)

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(model_root) == before

    def test_sub_millisecond_timing_round_trips_exactly(self, tmp_path: Path) -> None:
        """Sub-millisecond timing is written as itself, so re-importing the unchanged export is a no-op."""
        source_root = build_source_model(tmp_path)
        swc_file = Path(source_root) / "swc" / "body" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["runnables"][0]["events"][0]["period"] = 0.0125
        data["runnables"][0]["min_start_interval"] = 0.0004
        write_source_yaml(swc_file, data)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        text = arxml.read_text(encoding="utf-8")
        assert "<PERIOD>0.0125</PERIOD>" in text
        assert "<MINIMUM-START-INTERVAL>0.0004</MINIMUM-START-INTERVAL>" in text
        before = files_of(Path(source_root))

        report = import_component(str(arxml), source_root)

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(Path(source_root)) == before

    @pytest.mark.parametrize(
        ("field", "exported", "target"),
        [("period", 0.0125, 0.012), ("min_start_interval", 0.0125, 0.012), ("period", 0.0004, 0.001)],
    )
    def test_a_sub_millisecond_timing_difference_is_a_divergence(
        self, tmp_path: Path, field: str, exported: float, target: float
    ) -> None:
        """A sub-millisecond timing difference is a divergence: the comparison does not quantize timing.

        A millisecond projection would read 0.0125 s and 0.012 s as equal and call the import a no-op.
        """
        source_root = build_source_model(tmp_path)
        swc_file = Path(source_root) / "swc" / "body" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))

        def set_timing(value: float) -> None:
            runnable = data["runnables"][0]
            if field == "period":
                runnable["events"][0]["period"] = value
            else:
                runnable["min_start_interval"] = value
            write_source_yaml(swc_file, data)

        set_timing(exported)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        set_timing(target)
        before = files_of(Path(source_root))

        with pytest.raises(ComponentImportConflictError, match="TargetSwc") as exc_info:
            import_component(str(arxml), source_root)

        assert any("TargetSwc" in entry for entry in exc_info.value.conflicts)
        assert files_of(Path(source_root)) == before


# dry_run x update / conflicts


class TestDryRunWithUpdate:
    def test_dry_run_with_update_reports_replacement_without_writing(self, tmp_path: Path) -> None:
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", DIVERGENT_TARGET_SWC)
        before = files_of(model_root)

        report = import_component(str(arxml), str(project / "model"), update=True, dry_run=True)

        assert report.dry_run is True
        assert report.swc_action == "updated"
        assert "~ TargetSwc" in report.swc_diff_preview
        assert report.written_paths == []
        assert files_of(model_root) == before

    def test_dry_run_with_divergent_shared_def_still_raises(self, tmp_path: Path) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        write_model_element(model_root, {"name": "float32_base", "kind": "base_type", "size": 16, "encoding": "NONE"})
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match="float32_base"):
            import_component(str(arxml), str(project / "model"), dry_run=True)

        assert files_of(model_root) == before


# Malformed target-project YAML


class TestMalformedTargetYaml:
    def test_malformed_target_yaml_aborts_with_typed_error(self, tmp_path: Path) -> None:
        """An unparseable target YAML aborts with the reader's typed refusal naming its storage name."""
        from swcraft_tools.model_state import ElementParseError

        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        broken = model_root / "data_types" / "implementation" / "broken.yaml"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_text("name: [unclosed\n  ] : nope\n", encoding="utf-8")
        before = files_of(model_root)

        with pytest.raises(
            ElementParseError, match=r"^Invalid implementation type YAML in data_types/implementation/broken\.yaml: "
        ) as exc_info:
            import_component(str(arxml), str(project / "model"))

        assert str(broken) not in str(exc_info.value)
        assert exc_info.value.render(full_path=True).startswith(f"Invalid implementation type YAML in {broken}: ")
        assert files_of(model_root) == before


# AUTOSAR 4.3.0 input


def _export_target_at_4_3_0(tmp_path: Path) -> tuple[str, Path]:
    """``export_target``'s twin, relabelled AUTOSAR 4.3.0.

    A relabel of a real export keeps both inputs byte-for-byte the same but for the
    schema token, which is what "the declared version is no input to the conflict
    policy" is tested against. ``relabel_arxml_version`` refuses a no-op substitution,
    so this cannot hand back a 4.2.2 document.
    """
    source_root, arxml_4_2_2 = export_target(tmp_path)
    arxml = tmp_path / "TargetSwc-4-3-0.arxml"
    arxml.write_text(
        relabel_arxml_version(
            arxml_4_2_2.read_text(encoding="utf-8"),
            source=ArxmlVersion.V4_2_2.schema_filename,
            target=ArxmlVersion.V4_3_0.schema_filename,
        ),
        encoding="utf-8",
    )
    return source_root, arxml


class TestImportComponentAt4_3_0:
    """``import component`` accepts a 4.3.0-labelled component export, with the same policy.

    The round trip reaches Pydantic equality, and the conflict policy is unchanged: the
    declared version is no input to any of its decisions. The input is SWCraft's own
    output relabelled, so this says nothing about a real 4.3.0 export's dialect.
    """

    def test_the_input_really_declares_4_3_0(self, tmp_path: Path) -> None:
        """Guards the guard: an unrelabelled input would make every test below vacuous."""
        _, arxml = _export_target_at_4_3_0(tmp_path)
        root = ET.parse(arxml).getroot()
        schema_location = root.attrib["{http://www.w3.org/2001/XMLSchema-instance}schemaLocation"]
        assert ArxmlVersion.V4_3_0.schema_filename in schema_location
        assert ArxmlVersion.V4_2_2.schema_filename not in schema_location

    def test_round_trip_into_fresh_project_is_pydantic_equal(self, tmp_path: Path) -> None:
        source_root, arxml = _export_target_at_4_3_0(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        target_root = str(project / "model")
        source_swcs = {s.name: s for s in read_swc_model(source_root)}
        target_swcs = read_swc_model(target_root)
        assert [s.name for s in target_swcs] == ["TargetSwc"]
        assert without_uuids(target_swcs[0]) == source_swcs["TargetSwc"]
        source_ifaces = {i.name: i for i in read_interfaces(source_root)}
        target_ifaces = {i.name: without_uuids(i) for i in read_interfaces(target_root)}
        assert sorted(target_ifaces) == ["ICalib", "ISpeed"]
        assert target_ifaces["ISpeed"] == source_ifaces["ISpeed"]
        assert target_ifaces["ICalib"] == source_ifaces["ICalib"]
        source_types = {d.name: d for d in type_layer_elements(source_root)}
        target_types = {d.name: without_uuids(d) for d in type_layer_elements(target_root)}
        assert sorted(target_types) == CLOSURE_TYPE_NAMES
        for name in CLOSURE_TYPE_NAMES:
            assert target_types[name] == source_types[name], name
        assert report.swc_action == "created"
        assert report.created_interfaces == ["ICalib", "ISpeed"]
        assert report.created_data_types == _CLOSURE_TYPES_IN_SOURCE_ORDER

    def test_identical_shared_defs_are_still_reused_silently(self, tmp_path: Path) -> None:
        source_root, arxml = _export_target_at_4_3_0(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        shared_before = files_of(model_root)

        report = import_component(str(arxml), str(project / "model"))

        assert report.reused_interfaces == ["ICalib", "ISpeed"]
        assert report.reused_data_types == _CLOSURE_TYPES_IN_SOURCE_ORDER
        assert report.created_interfaces == []
        assert report.created_data_types == []
        assert len(report.written_paths) == 1
        assert report.written_paths[0].endswith("TargetSwc.yaml")
        # the seeded shared files are untouched — reuse never rewrites
        after = files_of(model_root)
        for rel, content in shared_before.items():
            assert after[rel] == content, rel

    @pytest.mark.parametrize("update", [False, True], ids=["default", "update=True"])
    @pytest.mark.parametrize(
        ("rel_path", "divergent", "conflict_name"),
        [
            # A base type and a value type may share a name, so the divergent target
            # base type is the closure's own `float32_base`.
            pytest.param(
                model_element_storage_name("float32_base", kind="base_type"),
                {"name": "float32_base", "kind": "base_type", "size": 16, "encoding": "NONE"},
                "float32_base",
                id="data_type",
            ),
            pytest.param(
                "interfaces/ISpeed.yaml",
                {
                    "name": "ISpeed",
                    "kind": "sender_receiver",
                    "data_elements": [{"name": "speed", "implementation_type": "float32"}],
                },
                "ISpeed",
                id="interface",
            ),
        ],
    )
    def test_divergent_shared_definition_still_always_rejects(
        self,
        tmp_path: Path,
        rel_path: str,
        divergent: dict[str, Any],
        conflict_name: str,
        update: bool,
    ) -> None:
        """A divergent shared definition rejects regardless of the declared version, ``update=True`` included."""
        _, arxml = _export_target_at_4_3_0(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        write_source_yaml(model_root / rel_path, divergent)
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match=conflict_name) as exc_info:
            import_component(str(arxml), str(project / "model"), update=update)

        assert any(conflict_name in entry for entry in exc_info.value.conflicts)
        assert files_of(model_root) == before

    def test_divergent_swc_rejected_by_default_and_replaced_with_update(self, tmp_path: Path) -> None:
        """A divergent SWC is rejected by default and replaced, with the diff preview, only under ``update=True``."""
        source_root, arxml = _export_target_at_4_3_0(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        existing_swc_file = model_root / "swc" / "body" / "TargetSwc.yaml"
        write_source_yaml(existing_swc_file, DIVERGENT_TARGET_SWC)
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match="TargetSwc"):
            import_component(str(arxml), str(project / "model"))
        assert files_of(model_root) == before

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.swc_action == "updated"
        assert report.written_paths == [str(existing_swc_file)]
        assert "~ TargetSwc" in report.swc_diff_preview
        source_swcs = {s.name: s for s in read_swc_model(source_root)}
        assert without_uuids(read_swc_model(str(model_root))[0]) == source_swcs["TargetSwc"]

    def test_reimporting_a_4_2_2_export_over_a_4_3_0_one_is_a_full_noop(self, tmp_path: Path) -> None:
        """The same component under both labels is the same definition: re-importing it is a no-op.

        Were the version to leak into the comparison, this would report a divergence.
        """
        _, arxml_4_3_0 = _export_target_at_4_3_0(tmp_path)
        arxml_4_2_2 = tmp_path / "TargetSwc.arxml"  # written by _export_target_at_4_3_0's setup
        project = init_project(tmp_path / "proj")
        import_component(str(arxml_4_3_0), str(project / "model"))
        before = files_of(project / "model")

        report = import_component(str(arxml_4_2_2), str(project / "model"))

        assert report.swc_action == "unchanged"
        assert report.written_paths == []
        assert files_of(project / "model") == before


# The planner extraction: `import_component()` applies the plan
# `plan_component_import()` computes, through `_atomic_apply`, and the MCP tool
# turns the same plan into a draft change-set request, so the two callers never
# disagree about what an import of one file does.
#
# The values below pin the CLI's report, conflict behaviour, planned order,
# written paths and resulting model bytes. `_PARITY_MODEL_DIGEST` is taken over
# every file under the model root (its POSIX-relative path plus its exact
# bytes); `test_the_recorded_digest_is_the_source_models_own_authored_bytes`
# recomputes it from the source's own authored files, without the importer.


#: The layers the digest below skips: the ones ``swcraft init`` scaffolds, which
#: the component importer never reads or writes.
#:
#: Derived from the scaffold's own file plan, never listed: a new scaffolded layer
#: joins with no edit here, and a hand-written layer tuple is what
#: ``test_layer_vocabulary_gate.py`` refuses in a fixture module. The exclusion
#: stays safe only because :func:`_excluded_layer_digest` pins those layers separately.
_DIGEST_EXCLUDED_LAYERS: frozenset[str] = frozenset(
    relative.split("/")[1] for relative in _default_file_plan("proj") if relative.count("/") >= 2
)


def _digest_of(paths: list[Path], root: Path, *, uuid_lines: bool = True) -> str:
    """A digest over *paths* — each one's POSIX-relative path plus its exact bytes.

    Without its ``uuid:`` lines when *uuid_lines* is false. The import gives every element and member it creates a
    UUID, minted where the source states none (``test_component_exchange_uuid.py``); every other byte is the
    source's, and :func:`_assert_model_bytes` holds where the left-out lines stand.
    """
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda path: path.as_posix()):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        text = path.read_bytes()
        digest.update(text if uuid_lines else without_uuid_lines(text.decode("utf-8")).encode("utf-8"))
    return digest.hexdigest()


def _model_inventory(root: Path) -> str:
    """The per-file breakdown a bare digest mismatch cannot give.

    Every file under *root* (the excluded layers included), its size, its own digest and
    a newline census, so a CRLF and an extra file look different on a failure.
    """
    lines = [f"model inventory under {root.as_posix()}:"]
    for path in sorted(root.rglob("*"), key=lambda path: path.as_posix()):
        if not path.is_file():
            continue
        raw = path.read_bytes()
        crlf = raw.count(b"\r\n")
        bare_lf = raw.count(b"\n") - crlf
        lines.append(
            f"  {path.relative_to(root).as_posix()}  {len(raw)}B  "
            f"sha256={hashlib.sha256(raw).hexdigest()[:16]}  crlf={crlf} lf={bare_lf}"
        )
    return "\n".join(lines)


def _imported_files(root: Path) -> list[Path]:
    """Every file under *root* but the scaffolded layers' (:data:`_DIGEST_EXCLUDED_LAYERS`)."""
    return [
        path
        for path in root.rglob("*")
        if path.is_file() and not (_DIGEST_EXCLUDED_LAYERS & set(path.relative_to(root).parts))
    ]


def _model_digest(root: Path) -> str:
    """A digest over :func:`_imported_files`, their minted ``uuid:`` lines left out."""
    return _digest_of(_imported_files(root), root, uuid_lines=False)


def _excluded_layer_digest(root: Path) -> str:
    """A digest over exactly the files :func:`_model_digest` leaves out, so a stray write there moves it.

    The ``uuid:`` lines are kept: ``swcraft init`` writes one, its root composition's, which the pristine scaffold
    of :func:`_assert_model_bytes` mints equal, so any other is the importer's.
    """
    return _digest_of(
        [
            path
            for path in root.rglob("*")
            if path.is_file() and (_DIGEST_EXCLUDED_LAYERS & set(path.relative_to(root).parts))
        ],
        root,
    )


def _assert_model_bytes(model_root: Path, tmp_path: Path, fixed_uuids: list[str]) -> None:
    """Assert every byte under *model_root*, in the two halves the parity digest is split into.

    The importer's half is the recorded digest; the excluded layers' half is compared
    with a freshly scaffolded project, so it states that the importer leaves them as
    ``swcraft init`` wrote them. Both report through :func:`_model_inventory`. The test's project was the first
    thing minted under *fixed_uuids*, so the pristine scaffold, minting first too, holds its root's value.
    """
    assert _model_digest(model_root) == _PARITY_MODEL_DIGEST, _model_inventory(model_root)
    fixed_uuids.clear()
    pristine = init_project(tmp_path / f"pristine-{uuid.uuid4().hex[:8]}")
    # The left-out lines: every part of every imported element holds one, each its block's last key; only the
    # scaffold's own parts, which `swcraft init` writes without, hold none.
    for path in _imported_files(model_root):
        uuid_lines_closing_their_blocks(path.read_text(encoding="utf-8"))
    assert unheld_uuid_places(model_root) == unheld_uuid_places(pristine / "model")
    assert _excluded_layer_digest(model_root) == _excluded_layer_digest(pristine / "model"), (
        f"the importer wrote into one of {sorted(_DIGEST_EXCLUDED_LAYERS)}, the layers `_model_digest` excludes\n"
        f"{_model_inventory(model_root)}"
    )


#: The closure's data types in the export's source-path order (layer package first),
#: and its two interfaces, name-sorted.
_PARITY_TYPES = _CLOSURE_TYPES_IN_SOURCE_ORDER
_PARITY_INTERFACES = ["ICalib", "ISpeed"]
#: The writer mints no mapping set of its own, so the only skip is the implementation.
_PARITY_SKIPS = [
    "SWC-IMPLEMENTATION /ComponentTypes/TargetSwc_Implementation: SWC-IMPLEMENTATION has no SWCraft representation",
]

#: The model tree an import of `TargetSwc` into a freshly scaffolded project leaves
#: behind; the no-op re-import and the `update=True` repair of an emptied
#: `runnables` list end at the same bytes. It moves with the source model's
#: authored files and their paths, and the test below recomputes it from them.
_PARITY_MODEL_DIGEST = "2cbe04cf01edc8c643203802962f2d73bcb9a713915dae8ea330c9d8a664b02f"

#: The planned write order: the SWC's own file first (so the atomic apply's
#: rename loop touches the one possibly-pre-existing file first), then the
#: data types in the export's source-path order, then the name-sorted interfaces.
_PARITY_WRITE_ORDER = [
    "TargetSwc.yaml",
    *[f"{name}.yaml" for name in _PARITY_TYPES],
    *[f"{name}.yaml" for name in _PARITY_INTERFACES],
]


class TestThePlanExtractionLeavesTheCliPathIdentical:
    def test_a_create_reports_and_writes_exactly_what_it_did_before(
        self, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report_fields_without_paths(report) == {
            "swc": "TargetSwc",
            "swc_action": "created",
            "dry_run": False,
            "swc_diff_preview": "",
            "preserved_memory": {},
            "preserved_access_lists": {},
            "created_interfaces": _PARITY_INTERFACES,
            "reused_interfaces": [],
            "created_data_types": _PARITY_TYPES,
            "reused_data_types": [],
            "skip_lines": _PARITY_SKIPS,
            "access_collapse_lines": [],
        }
        assert [Path(p).name for p in report.written_paths] == _PARITY_WRITE_ORDER
        _assert_model_bytes(project / "model", tmp_path, fixed_uuids)

    def test_a_reimport_is_still_the_same_no_op(self, tmp_path: Path, fixed_uuids: list[str]) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        import_component(str(arxml), str(project / "model"))

        report = import_component(str(arxml), str(project / "model"))

        assert report_fields_without_paths(report) == {
            "swc": "TargetSwc",
            "swc_action": "unchanged",
            "dry_run": False,
            "swc_diff_preview": "",
            "preserved_memory": {},
            "preserved_access_lists": {},
            "created_interfaces": [],
            "reused_interfaces": _PARITY_INTERFACES,
            "created_data_types": [],
            "reused_data_types": _PARITY_TYPES,
            "skip_lines": _PARITY_SKIPS,
            "access_collapse_lines": [],
        }
        assert report.written_paths == []
        _assert_model_bytes(project / "model", tmp_path, fixed_uuids)

    def test_an_update_reports_and_writes_exactly_what_it_did_before(
        self, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        import_component(str(arxml), str(project / "model"))
        swc_file = project / "model" / "swc" / "components" / "TargetSwc.yaml"
        data = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        data["runnables"] = []
        write_source_yaml(swc_file, data)

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report_fields_without_paths(report) == {
            "swc": "TargetSwc",
            "swc_action": "updated",
            "dry_run": False,
            "swc_diff_preview": "SWCs:\n  ~ TargetSwc\n      runnables:\n        + TargetRunnable (added)",
            "preserved_memory": {},
            "preserved_access_lists": {},
            "created_interfaces": [],
            "reused_interfaces": _PARITY_INTERFACES,
            "created_data_types": [],
            "reused_data_types": _PARITY_TYPES,
            "skip_lines": _PARITY_SKIPS,
            "access_collapse_lines": [],
        }
        assert report.written_paths == [str(swc_file)]
        _assert_model_bytes(project / "model", tmp_path, fixed_uuids)

    def test_the_planner_reports_what_the_dry_run_reports_and_writes_nothing(self, tmp_path: Path) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = str(project / "model")
        before = files_of(project / "model")

        plan = plan_component_import(str(arxml), model_root)
        dry = import_component(str(arxml), model_root, dry_run=True)

        assert report_fields_without_paths(plan.report) == report_fields_without_paths(dry) | {"dry_run": False}
        assert plan.report.written_paths == []
        assert files_of(project / "model") == before

    def test_the_planned_writes_are_the_paths_the_apply_step_writes(self, tmp_path: Path) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = str(project / "model")

        plan = plan_component_import(str(arxml), model_root)
        report = import_component(str(arxml), model_root)

        assert [str(path) for path, _ in plan.writes] == report.written_paths
        assert [path.name for path, _ in plan.writes] == _PARITY_WRITE_ORDER
        assert [target.element.name for target in plan.targets] == [
            "TargetSwc",
            *_PARITY_TYPES,
            *_PARITY_INTERFACES,
        ]
        assert [target.layer for target in plan.targets] == [
            "swc",
            *[closure_type_layer(name) for name in _PARITY_TYPES],
            *["interfaces"] * len(_PARITY_INTERFACES),
        ]

    def test_a_planned_payload_is_the_yaml_the_apply_step_writes(self, tmp_path: Path, fixed_uuids: list[str]) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = str(project / "model")

        plan = plan_component_import(str(arxml), model_root)
        fixed_uuids.clear()
        import_component(str(arxml), model_root)

        for path, payload in plan.writes:
            assert yaml.safe_load(path.read_text(encoding="utf-8")) == payload

    def test_the_recorded_digest_is_the_source_models_own_authored_bytes(self, tmp_path: Path) -> None:
        """The oracle for ``_PARITY_MODEL_DIGEST``, recomputed without the importer.

        Every file the import writes equals the source's authored file for that element, so
        the source files placed at the written paths reproduce the digest; a constant copied
        from the importer's output instead would fail here.
        """
        source_root, _arxml = export_target(tmp_path)
        source = Path(source_root)
        placed = tmp_path / "placed"
        written = [
            f"swc/components/{_PARITY_WRITE_ORDER[0]}",
            *[closure_type_storage_name(name) for name in _PARITY_TYPES],
            *[f"interfaces/{name}.yaml" for name in _PARITY_INTERFACES],
        ]
        for relative in written:
            layer, file_name = relative.split("/", 1)[0], relative.rsplit("/", 1)[1]
            (authored,) = sorted(source.glob(f"{layer}/**/{file_name}"), key=lambda path: path.as_posix())
            target = placed / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(authored.read_bytes())

        assert _model_digest(placed) == _PARITY_MODEL_DIGEST, _model_inventory(placed)

    def test_a_conflict_aborts_the_planner_exactly_as_it_aborts_the_import(self, tmp_path: Path) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        import_component(str(arxml), str(model_root))
        write_source_yaml(
            model_root / "interfaces" / "ISpeed.yaml",
            {
                "name": "ISpeed",
                "kind": "sender_receiver",
                "data_elements": [{"name": "other", "implementation_type": "float32"}],
            },
        )
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError) as planned:
            plan_component_import(str(arxml), str(model_root), update=True)
        with pytest.raises(ComponentImportConflictError) as applied:
            import_component(str(arxml), str(model_root), update=True)

        assert str(planned.value) == str(applied.value)
        assert planned.value.conflicts == applied.value.conflicts
        assert "shared interface 'ISpeed' diverges" in str(planned.value)
        assert files_of(model_root) == before
