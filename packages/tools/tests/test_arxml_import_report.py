"""The narrowed import report, the skipped list and the verdict's categories (``report.py``)."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest
import yaml
from fixed_uuids import without_uuids
from model_files import model_element_path
from model_import_support import (
    COMPOSITION_NESTED,
    UNSUPPORTED_CONTENT,
    model_root_of,
    scaffold_import_project,
    write_source_file,
)
from swcraft_tools.arxml_import import run_import
from swcraft_tools.arxml_import.report import (
    NO_REQUIREMENT_SENTENCE,
    ImportReport,
)
from swcraft_tools.arxml_reader import SkipCategory, SkipEntry, StandardRule, read_arxml
from swcraft_tools.arxml_version import ArxmlVersion
from swcraft_tools.cli import main
from swcraft_tools.reader import read_layer

#: Two composition packages plus a root; one places a prototype of a type this
#: export does not carry and wires a connector onto it, so a ``--packages``
#: selection can drop the stub's composition. The connector is kept (its end names
#: a port under the stub's own ``TYPE-TREF``).
ONTO_STUB_PACKAGES_ARXML = """\
<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Shared</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>uint8</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Sig_impl</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/Shared/uint8</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
            <SENDER-RECEIVER-INTERFACE>
              <SHORT-NAME>ISig</SHORT-NAME>
              <IS-SERVICE>false</IS-SERVICE>
              <DATA-ELEMENTS>
                <VARIABLE-DATA-PROTOTYPE>
                  <SHORT-NAME>val</SHORT-NAME>
                  <TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/Shared/Sig_impl</TYPE-TREF>
                </VARIABLE-DATA-PROTOTYPE>
              </DATA-ELEMENTS>
            </SENDER-RECEIVER-INTERFACE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>ComponentsA</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>SwcA</SHORT-NAME>
              <PORTS>
                <P-PORT-PROTOTYPE>
                  <SHORT-NAME>pOut</SHORT-NAME>
                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/Shared/ISig</PROVIDED-INTERFACE-TREF>
                </P-PORT-PROTOTYPE>
              </PORTS>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>SwcA_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>ComponentsB</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>SwcB</SHORT-NAME>
              <PORTS>
                <P-PORT-PROTOTYPE>
                  <SHORT-NAME>pOut</SHORT-NAME>
                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/Shared/ISig</PROVIDED-INTERFACE-TREF>
                </P-PORT-PROTOTYPE>
              </PORTS>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>SwcB_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>CompositionsA</SHORT-NAME>
          <ELEMENTS>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>CompA</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>SwcA_1</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/ComponentsA/SwcA</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>Ghost_1</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Elsewhere/Ghost</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
              <CONNECTORS>
                <ASSEMBLY-SW-CONNECTOR>
                  <SHORT-NAME>Assembly_A_to_Ghost</SHORT-NAME>
                  <PROVIDER-IREF>
                    <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Acme/CompositionsA/CompA/SwcA_1</CONTEXT-COMPONENT-REF>
                    <TARGET-P-PORT-REF DEST="P-PORT-PROTOTYPE">/Acme/ComponentsA/SwcA/pOut</TARGET-P-PORT-REF>
                  </PROVIDER-IREF>
                  <REQUESTER-IREF>
                    <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Acme/CompositionsA/CompA/Ghost_1</CONTEXT-COMPONENT-REF>
                    <TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">/Elsewhere/Ghost/rIn</TARGET-R-PORT-REF>
                  </REQUESTER-IREF>
                </ASSEMBLY-SW-CONNECTOR>
              </CONNECTORS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>CompositionsB</SHORT-NAME>
          <ELEMENTS>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>CompB</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>SwcB_1</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/ComponentsB/SwcB</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>CompositionsTop</SHORT-NAME>
          <ELEMENTS>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Top</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>CompA_1</SHORT-NAME>
                  <TYPE-TREF DEST="COMPOSITION-SW-COMPONENT-TYPE">/Acme/CompositionsA/CompA</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>CompB_1</SHORT-NAME>
                  <TYPE-TREF DEST="COMPOSITION-SW-COMPONENT-TYPE">/Acme/CompositionsB/CompB</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: The same export with the stub end naming a port under ANOTHER package's
#: ``Ghost``, a path the context component's type does not own ([TPS_GST_00162]),
#: so the end is refused and its connector skipped.
UNOWNED_STUB_PORT_PACKAGES_ARXML = ONTO_STUB_PACKAGES_ARXML.replace(
    "/Elsewhere/Ghost/rIn", "/Elsewhere/Other/Ghost/rIn"
)


class TestANarrowedImportReportsOnlyTheReductionsAndRenamesItCarries:
    """A narrowed import reports only the reductions and renames of what its project carries.

    Both are recorded while the export is mapped, before the closure is known, so they are narrowed afterwards.
    """

    SOURCE = Path(__file__).parent / "fixtures" / "arxml_import_shapes" / "packages_selection_report_lines.arxml"
    KEPT_REDUCTION = "/Acme/Kept/AppTypes/Level + /Acme/Kept/Types/Level -> Level (app/impl twin collapse)"
    #: The kept tree's own rename, so a narrowing that dropped every line would be
    #: seen. An application array against an application primitive, one layer.
    KEPT_RENAME = "/Acme/Kept/Arrays/Pressure -> Pressure_app"

    def test_the_whole_export_reports_every_reduction_and_rename(self, tmp_path: Path) -> None:
        """Non-vacuity: the fixture really produces each line the narrowing removes."""
        report = run_import(str(self.SOURCE), str(scaffold_import_project(tmp_path) / "swcraft.yaml"))

        assert report.reduction_lines == [
            self.KEPT_REDUCTION,
            "/Acme/Other/AppTypes/Gauge + /Acme/Other/Types/Gauge -> Gauge (app/impl twin collapse)",
        ]
        assert report.rename_lines == [
            self.KEPT_RENAME,
            "/Acme/Other/Arrays/Speed -> Speed_app",
            "LevelSwc -> LevelSwc_ext0 (imported stub, namesake 0 of 1 -- the stub of /Remote/Components/LevelSwc)",
        ]

    def test_a_selection_reports_the_reductions_and_renames_of_what_it_writes(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)

        report = run_import(str(self.SOURCE), str(project / "swcraft.yaml"), packages=["Kept"])

        model_root = str(model_root_of(project))
        written = sorted(
            (layer, dt.name)
            for layer in ("base_types", "application_types", "implementation_types")
            for dt in read_layer(model_root, layer)
        )
        # The kept tree's implementation `Pressure` is reached by nothing the
        # selection writes, so `Pressure` is written in the application layer only.
        assert written == [
            ("application_types", "Pressure"),
            ("application_types", "Pressure_app"),
            ("base_types", "Word"),
            ("implementation_types", "Level"),
        ]
        assert report.reduction_lines == [self.KEPT_REDUCTION]
        assert report.rename_lines == [self.KEPT_RENAME]
        rendered = report.render()
        assert f"  - {self.KEPT_RENAME}" in rendered
        # The closure lines name what they excluded, `Speed_app` among them; that is not a rename line.
        for name in ("-> Gauge (app/impl", "-> Speed_app", "LevelSwc_ext"):
            assert name not in rendered


class TestAWholeImportReportsTheRenameOfARenamedInterface:
    """The narrowing's per-layer keys, through ``run_import`` and without a selection.

    A wrong interface-layer key would drop every interface rename from an un-narrowed report.
    """

    def test_an_interface_named_like_a_generated_constant_is_renamed_in_the_report(self, tmp_path: Path) -> None:
        basic = Path(__file__).parent / "fixtures" / "arxml_golden" / "basic-4.2.2.arxml"
        text, count = re.subn(
            r"(?<=[>/])IDiagnosticService(?=[<\"/])", "IExample_value_Init", basic.read_text(encoding="utf-8")
        )
        assert count
        source = write_source_file(tmp_path, "constant_collision.arxml", text)

        report = run_import(str(source), str(scaffold_import_project(tmp_path) / "swcraft.yaml"))

        assert report.rename_lines == [
            "IExample_value_Init -> IExample_value_Init_app (collides with the CONSTANT-SPECIFICATION "
            "auto-generated for interface 'IExample' data element 'value')"
        ]


class TestTheRenameNarrowingFollowsAnElementNotAName:
    """A rename line is kept when the element it is about is written.

    A data type's line asks its ARXML path (``resolve()`` follows later renames), a
    reserved-name rename the name it gave, and an external stub's line the stub's
    name -- its *old* half was never a name the stub carried.
    """

    def test_a_data_type_line_follows_its_path_through_a_later_rename(self) -> None:
        from swcraft_tools.arxml_import.registry import PathRegistry

        registry = PathRegistry()
        registry.register("/A/Speed", "Speed", "application_types")
        registry.register("/B/Speed", "Speed", "application_types")
        registry.rename("Speed_app", "Speed_app_2", "reserved by the writer", layer="application_types")

        assert registry.carried_renames({"application_types": {"Speed", "Speed_app_2"}}) == registry.renames
        assert registry.carried_renames({"application_types": {"Speed"}}) == []

    def test_the_implementation_type_layer_is_the_one_the_orchestrator_names(self) -> None:
        """The registry spells the layer rather than importing it (it is a base of the package's graph)."""
        from swcraft_tools.arxml_import.merge import LAYER_IMPLEMENTATION_TYPES
        from swcraft_tools.arxml_import.registry import _IMPLEMENTATION_TYPES_LAYER

        assert _IMPLEMENTATION_TYPES_LAYER == LAYER_IMPLEMENTATION_TYPES

    def test_a_reserved_name_rename_is_followed_to_the_name_that_was_written(self) -> None:
        from swcraft_tools.arxml_import.registry import PathRegistry

        registry = PathRegistry()
        registry.record_rename("Brake", "Brake_app", "first reason", layer="swc")
        registry.record_rename("Brake_app", "Brake_app_2", "second reason", layer="swc")

        assert registry.carried_renames({"swc": {"Brake_app_2"}}) == registry.renames
        assert registry.carried_renames({"swc": {"Brake"}}) == []

    def test_a_stub_rename_moves_nothing_it_did_not_carry(self) -> None:
        """The stub never carried ``LevelSwc``, so the kept component that did is not read as the stub."""
        from swcraft_tools.arxml_import.registry import PathRegistry

        registry = PathRegistry()
        registry.record_rename("LevelSwc", "LevelSwc_ext", "claimed", layer="swc", moved=False)
        registry.record_rename("Brake", "Brake_app", "reserved", layer="swc")

        assert registry.carried_renames({"swc": {"LevelSwc", "Brake_app"}}) == ["Brake -> Brake_app (reserved)"]

    def test_a_reduction_is_kept_by_its_application_path(self) -> None:
        from swcraft_tools.arxml_import.registry import PathRegistry

        registry = PathRegistry()
        registry.register("/Impl/Level", "Level", "implementation_types")
        registry.register_twin("/App/Level", "/Impl/Level", "Level")

        # The collapsed application path answers the implementation layer it collapsed onto.
        assert registry.carried_reductions({("implementation_types", "Level")}) == registry.reductions
        assert registry.carried_reductions({("application_types", "Level")}) == []
        assert registry.carried_reductions({("implementation_types", "Other")}) == []


class TestTheUnownedStubPortCountIsNarrowedAndReportedOnItsOwn:
    """Connectors skipped because a stub end names a port its type does not own: counted, narrowed, reported alone.

    A connector naming a stub's own port is kept.
    """

    def _source(self, tmp_path: Path) -> Path:
        return write_source_file(tmp_path, "unowned_stub_port_packages.arxml", UNOWNED_STUB_PORT_PACKAGES_ARXML)

    def test_the_consistent_connector_is_kept_and_counted_nowhere(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        source = write_source_file(tmp_path, "onto_stub_packages.arxml", ONTO_STUB_PACKAGES_ARXML)

        report = run_import(str(source), str(project / "swcraft.yaml"))

        assert report.unowned_stub_port_paths == []
        assert not [line for line in report.skip_lines if "Assembly_A_to_Ghost" in line]
        assert report.imported_connectors == 1

    def test_a_full_import_reports_the_skip_and_the_stub(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)

        report = run_import(str(self._source(tmp_path)), str(project / "swcraft.yaml"))

        assert report.unowned_stub_port_paths == ["/Acme/CompositionsA/CompA/Assembly_A_to_Ghost"]
        assert len(report.external_stub_lines) == 1

    def test_a_selection_that_drops_the_composition_drops_its_skips_too(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)

        report = run_import(str(self._source(tmp_path)), str(project / "swcraft.yaml"), packages=["CompositionsB"])

        assert [c for c in report.skip_lines if "Assembly_A_to_Ghost" in c] != [], "the skip line still stands"
        assert report.external_stub_lines == []
        assert report.unowned_stub_port_paths == [], (
            "a count of connectors skipped inside a composition the project never receives is a "
            "claim with nothing behind it"
        )

    def test_the_count_is_rendered_without_a_surviving_stub_line(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        report = run_import(str(self._source(tmp_path)), str(project / "swcraft.yaml"))

        rendered = dataclasses.replace(report, external_stub_lines=[]).render()

        assert "1 connector(s)/delegation(s)" in rendered, rendered


class TestTheImportReportNamesNoProductAndGroupsItsSkips:
    """The whole-export import report reads as a generic AUTOSAR import's.

    No line names a modelling tool; the skipped list is one line per distinct reason
    with its count, elements only under ``--verbose``. Does not reach: a reason that
    embeds the element's own name stays one line each (grouping is by the sentence).
    """

    PRODUCT = "rhapsody"

    HEADING = "Skipped elements, one line per reason (--verbose lists each element):"
    VERBOSE_HEADING = "Skipped elements, one line per reason:"

    @staticmethod
    def _skip(tag: str, path: str, reason: str) -> SkipEntry:
        return SkipEntry(path=path, tag=tag, reason=reason, category=SkipCategory.NOT_SUPPORTED, effect="abort")

    def test_the_no_requirement_sentence_carries_no_product_name(self, tmp_path: Path) -> None:
        """The sentence saying no requirement was written is held to the same rule."""
        assert self.PRODUCT not in NO_REQUIREMENT_SENTENCE.casefold()

        project = scaffold_import_project(tmp_path)
        run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))
        assert list((model_root_of(project) / "requirements").glob("*.yaml")) == []

    def test_the_header_names_the_source_and_no_product(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        report = run_import(str(UNSUPPORTED_CONTENT), str(project / "swcraft.yaml"))

        rendered = report.render()
        assert rendered.split("\n", 1)[0] == f"Import report: {UNSUPPORTED_CONTENT}"
        assert self.PRODUCT not in rendered.casefold()
        # The verbose listing adds element paths, the export's own names, not the report's words.
        verbose = [line for line in report.render(verbose=True).split("\n") if not line.startswith("      ")]
        assert self.PRODUCT not in "\n".join(verbose).casefold()

    def test_the_skipped_list_is_one_line_per_reason_with_its_count(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), dry_run=True)
        entries = [
            self._skip("OPERATION-INVOKED-EVENT", "/P/A/Beh/E1", "no equivalent"),
            self._skip("SW-ADDR-METHOD", "/P/Addr/M1", "no representation"),
            self._skip("OPERATION-INVOKED-EVENT", "/P/B/Beh/E2", "no equivalent"),
            self._skip("OPERATION-INVOKED-EVENT", "/P/C/Beh/E3", "no equivalent"),
            self._skip("SW-ADDR-METHOD", "/P/Addr/M2", "no representation"),
            self._skip("COMPU-METHOD", "/P/Compu/C1", "no equivalent"),
        ]
        grouped = dataclasses.replace(report, skip_entries=entries)

        lines = grouped.render().split("\n")
        start = lines.index(self.HEADING)
        # Most frequent first; a tie keeps the order the reasons were first met in.
        assert lines[start + 1 : start + 5] == [
            "Not supported by SWCraft (6):",
            "  - 3 × OPERATION-INVOKED-EVENT: no equivalent",
            "  - 2 × SW-ADDR-METHOD: no representation",
            "  - 1 × COMPU-METHOD: no equivalent",
        ]
        assert lines[start + 5] == ""
        assert not any("/P/" in line for line in lines)
        # The per-element lines stay available to every caller that reads them.
        assert grouped.skip_lines[0] == "OPERATION-INVOKED-EVENT /P/A/Beh/E1: no equivalent"
        assert len(grouped.skip_lines) == len(entries)

    def test_a_tie_keeps_the_order_the_reasons_were_first_met_in(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), dry_run=True)
        entries = [
            self._skip("SW-ADDR-METHOD", "/P/Addr/M1", "no representation"),
            self._skip("COMPU-METHOD", "/P/Compu/C1", "no equivalent"),
        ]
        lines = dataclasses.replace(report, skip_entries=entries).render().split("\n")
        start = lines.index(self.HEADING)
        assert lines[start + 2 : start + 4] == [
            "  - 1 × SW-ADDR-METHOD: no representation",
            "  - 1 × COMPU-METHOD: no equivalent",
        ]

    def test_a_tie_met_in_sorted_order_keeps_that_order_too(self, tmp_path: Path) -> None:
        """A tie met in ascending order keeps it, so no sort of tag or reason reproduces both tie tests."""
        project = scaffold_import_project(tmp_path)
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), dry_run=True)
        entries = [
            self._skip("COMPU-METHOD", "/P/Compu/C1", "aa no equivalent"),
            self._skip("SW-ADDR-METHOD", "/P/Addr/M1", "zz no representation"),
            self._skip("COMPU-METHOD", "/P/Compu/C2", "aa no equivalent"),
            self._skip("SW-ADDR-METHOD", "/P/Addr/M2", "zz no representation"),
        ]
        lines = dataclasses.replace(report, skip_entries=entries).render().split("\n")
        start = lines.index(self.HEADING)
        assert lines[start + 2 : start + 4] == [
            "  - 2 × COMPU-METHOD: aa no equivalent",
            "  - 2 × SW-ADDR-METHOD: zz no representation",
        ]

    def test_verbose_lists_every_element_under_its_reason(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), dry_run=True)
        entries = [
            self._skip("OPERATION-INVOKED-EVENT", "/P/B/Beh/E2", "no equivalent"),
            self._skip("SW-ADDR-METHOD", "/P/Addr/M1", "no representation"),
            self._skip("OPERATION-INVOKED-EVENT", "/P/A/Beh/E1", "no equivalent"),
        ]
        lines = dataclasses.replace(report, skip_entries=entries).render(verbose=True).split("\n")
        start = lines.index(self.VERBOSE_HEADING)
        assert lines[start + 1 : start + 7] == [
            "Not supported by SWCraft (3):",
            "  - 2 × OPERATION-INVOKED-EVENT: no equivalent",
            "      /P/B/Beh/E2",
            "      /P/A/Beh/E1",
            "  - 1 × SW-ADDR-METHOD: no representation",
            "      /P/Addr/M1",
        ]
        assert self.HEADING not in lines

    def test_a_report_with_no_skips_renders_no_skipped_list(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), dry_run=True)
        empty = dataclasses.replace(report, skip_entries=[], skipped_by_tag={})
        assert "Skipped elements" not in empty.render()
        assert "Skipped elements" not in empty.render(verbose=True)

    @staticmethod
    def _argv(project: Path, *extra: str) -> list[str]:
        return [
            "swcraft",
            "import",
            "model",
            "--source",
            str(UNSUPPORTED_CONTENT),
            "--project",
            str(project / "swcraft.yaml"),
            "--dry-run",
            *extra,
        ]

    def test_import_model_verbose_prints_the_elements_and_the_default_does_not(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = scaffold_import_project(tmp_path)
        report = run_import(str(UNSUPPORTED_CONTENT), str(project / "swcraft.yaml"), dry_run=True)
        paths = [entry.path for entry in report.skip_entries]
        assert paths
        capsys.readouterr()

        monkeypatch.setattr("sys.argv", self._argv(project))
        main()
        plain = capsys.readouterr().out
        assert plain.rstrip("\n") == report.render()
        assert not any(f"      {path}" in plain for path in paths)

        report_file = tmp_path / "verbose.txt"
        monkeypatch.setattr("sys.argv", self._argv(project, "--verbose", "--report", str(report_file)))
        main()
        verbose = capsys.readouterr().out
        assert verbose.rstrip("\n") == report.render(verbose=True)
        for path in paths:
            assert f"      {path}" in verbose
        assert report_file.read_text(encoding="utf-8").rstrip("\n") == report.render(verbose=True)

    def test_verbose_is_refused_for_import_component(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = scaffold_import_project(tmp_path)
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "component",
                "--source",
                str(UNSUPPORTED_CONTENT),
                "--project",
                str(project / "swcraft.yaml"),
                "--verbose",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1
        assert "--verbose applies only to 'import model'." in capsys.readouterr().err


class TestTheSkippedListIsThreeSections:
    """The skipped list's three sections: export defects, not supported by SWCraft, outside the file.

    Each is printed only when it counts something, decided by ``category``, never by
    text. A defect cites its rule in the release the file declares, or from R4.3.0
    when that release is none SWCraft writes. Does not reach: whether a site chose the
    right category (the entries are hand-built; ``test_skip_categories_connectors.py`` holds that).
    """

    HEADING = TestTheImportReportNamesNoProductAndGroupsItsSkips.HEADING
    VERBOSE_HEADING = TestTheImportReportNamesNoProductAndGroupsItsSkips.VERBOSE_HEADING
    DEFECTS_HEADING = "Defects of the export ({count}; the file breaks a rule of the standard, cited{tail}):"
    NOT_SUPPORTED_HEADING = "Not supported by SWCraft ({count}):"
    OUTSIDE_HEADING = "Outside the file ({count}; the file references content it does not declare):"

    @staticmethod
    def _defect(tag: str, path: str, reason: str, rule: StandardRule) -> SkipEntry:
        return SkipEntry(
            path=path, tag=tag, reason=reason, category=SkipCategory.EXPORT_DEFECT, rule=rule, effect="abort"
        )

    @staticmethod
    def _unsupported(tag: str, path: str, reason: str) -> SkipEntry:
        return SkipEntry(path=path, tag=tag, reason=reason, category=SkipCategory.NOT_SUPPORTED, effect="abort")

    @staticmethod
    def _outside(tag: str, path: str, reason: str) -> SkipEntry:
        return SkipEntry(path=path, tag=tag, reason=reason, category=SkipCategory.OUTSIDE_FILE, effect="abort")

    def _entries(self) -> list[SkipEntry]:
        """Interleaved on purpose: the sections do not follow the log's order, the lines within one do."""
        return [
            self._outside("SYNCHRONOUS-SERVER-CALL-POINT", "/P/A/Beh/R/C1", "through a stub"),
            self._unsupported("SYMBOL", "/P/A/Beh/R", "symbol differs"),
            self._defect("ASSEMBLY-SW-CONNECTOR", "/P/Top/C1", "end not owned", StandardRule.INSTANCE_REF_PATH),
            self._defect("DELEGATION-SW-CONNECTOR", "/P/Top/D1", "duplicate link", StandardRule.ONE_CONNECTOR_PER_PAIR),
            self._unsupported("DISPLAY-FORMAT", "/P/T/F", "not read"),
            self._defect("ASSEMBLY-SW-CONNECTOR", "/P/Top/C2", "end not owned", StandardRule.INSTANCE_REF_PATH),
            self._outside("VARIABLE-ACCESS", "/P/A/Beh/R/A1", "port declared nowhere"),
            self._unsupported("DISPLAY-FORMAT", "/P/T/G", "not read"),
        ]

    @staticmethod
    def _report(tmp_path: Path, entries: list[SkipEntry], **changes: object) -> ImportReport:
        """A real report with *entries* as its skipped list, declaring R4.2.2 unless *changes* says otherwise.

        Set here, not inherited from the fixture file, so its ``xsi:schemaLocation`` cannot move the citations.
        """
        project = scaffold_import_project(tmp_path)
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), dry_run=True)
        skipped_by_tag: dict[str, int] = {}
        for entry in entries:
            skipped_by_tag[entry.tag] = skipped_by_tag.get(entry.tag, 0) + 1
        changes.setdefault("declared_schema", "AUTOSAR_4-2-2.xsd")
        return dataclasses.replace(report, skip_entries=entries, skipped_by_tag=skipped_by_tag, **changes)

    def _section(self, lines: list[str], heading: str) -> list[str]:
        start = lines.index(heading)
        return lines[start : lines.index("", start)]

    def test_the_report_carries_the_release_the_source_declares(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), dry_run=True)
        assert report.declared_schema == "AUTOSAR_4-2-2.xsd"
        assert report.declared_release is ArxmlVersion.V4_2_2

    def test_the_summary_line_splits_its_total_three_ways(self, tmp_path: Path) -> None:
        lines = self._report(tmp_path, self._entries()).render().split("\n")
        assert "SKIPPED 8 elements (export defects 3, not supported by SWCraft 3, outside the file 2)" in lines
        # The per-tag counts stay under it.
        summary = lines.index("SKIPPED 8 elements (export defects 3, not supported by SWCraft 3, outside the file 2)")
        assert lines[summary + 1] == "  ASSEMBLY-SW-CONNECTOR: 2"

    def test_a_zero_count_is_printed_in_the_summary(self, tmp_path: Path) -> None:
        entries = [self._unsupported("SYMBOL", "/P/A/Beh/R", "symbol differs")]
        rendered = self._report(tmp_path, entries).render()
        assert "SKIPPED 1 elements (export defects 0, not supported by SWCraft 1, outside the file 0)" in rendered

    def test_nothing_skipped_is_still_skipped_0_elements_exactly(self, tmp_path: Path) -> None:
        lines = self._report(tmp_path, []).render().split("\n")
        assert "SKIPPED 0 elements" in lines
        assert not any(line.startswith("SKIPPED 0 elements (") for line in lines)
        assert "Skipped elements" not in "\n".join(lines)

    def test_the_three_sections_print_in_order_with_their_lines(self, tmp_path: Path) -> None:
        lines = self._report(tmp_path, self._entries()).render().split("\n")
        start = lines.index(self.HEADING)
        assert lines[start + 1 : lines.index("", start)] == [
            self.DEFECTS_HEADING.format(count=3, tail=""),
            "  - 2 × ASSEMBLY-SW-CONNECTOR (R4.2.2 [TPS_GST_00162]): end not owned",
            "  - 1 × DELEGATION-SW-CONNECTOR (R4.2.2 [constr_1086]): duplicate link",
            self.NOT_SUPPORTED_HEADING.format(count=3),
            "  - 2 × DISPLAY-FORMAT: not read",
            "  - 1 × SYMBOL: symbol differs",
            self.OUTSIDE_HEADING.format(count=2),
            "  - 1 × SYNCHRONOUS-SERVER-CALL-POINT: through a stub",
            "  - 1 × VARIABLE-ACCESS: port declared nowhere",
        ]

    @pytest.mark.parametrize(
        "kept",
        [SkipCategory.EXPORT_DEFECT, SkipCategory.NOT_SUPPORTED, SkipCategory.OUTSIDE_FILE],
    )
    def test_a_section_that_counts_nothing_is_left_out(self, tmp_path: Path, kept: SkipCategory) -> None:
        entries = [entry for entry in self._entries() if entry.category is kept]
        rendered = self._report(tmp_path, entries).render()
        printed = {
            SkipCategory.EXPORT_DEFECT: "Defects of the export (" in rendered,
            SkipCategory.NOT_SUPPORTED: "Not supported by SWCraft (" in rendered,
            SkipCategory.OUTSIDE_FILE: "Outside the file (" in rendered,
        }
        assert printed == {category: category is kept for category in printed}

    def test_the_order_within_a_section_is_most_frequent_first_and_ties_as_met(self, tmp_path: Path) -> None:
        entries = [
            self._defect("DELEGATION-SW-CONNECTOR", "/P/Top/D1", "zz second", StandardRule.DELEGATION_SAME_KIND),
            self._defect("ASSEMBLY-SW-CONNECTOR", "/P/Top/C1", "aa first", StandardRule.CONNECT_PROVIDE_TO_REQUIRE),
            self._defect("VARIABLE-ACCESS", "/P/A/Beh/R/A1", "mm most", StandardRule.SHORT_NAME_UNIQUE),
            self._defect("VARIABLE-ACCESS", "/P/A/Beh/R/A2", "mm most", StandardRule.SHORT_NAME_UNIQUE),
        ]
        lines = self._report(tmp_path, entries).render().split("\n")
        start = lines.index(self.DEFECTS_HEADING.format(count=4, tail=""))
        assert lines[start + 1 : start + 4] == [
            "  - 2 × VARIABLE-ACCESS (R4.2.2 [constr_2508]): mm most",
            "  - 1 × DELEGATION-SW-CONNECTOR (R4.2.2 [constr_1032]): zz second",
            "  - 1 × ASSEMBLY-SW-CONNECTOR (R4.2.2 [TPS_SWCT_01113]): aa first",
        ]

    def test_one_sentence_with_two_rules_is_two_lines(self, tmp_path: Path) -> None:
        """The grouping key is ``(category, rule, tag, reason)``: a line never mixes two rules."""
        entries = [
            self._defect("ASSEMBLY-SW-CONNECTOR", "/P/Top/C1", "same words", StandardRule.CONNECT_PROVIDE_TO_REQUIRE),
            self._defect("ASSEMBLY-SW-CONNECTOR", "/P/Top/C2", "same words", StandardRule.CONNECT_SAME_INTERFACE_KIND),
        ]
        section = self._section(
            self._report(tmp_path, entries).render().split("\n"), self.DEFECTS_HEADING.format(count=2, tail="")
        )
        assert section[1:] == [
            "  - 1 × ASSEMBLY-SW-CONNECTOR (R4.2.2 [TPS_SWCT_01113]): same words",
            "  - 1 × ASSEMBLY-SW-CONNECTOR (R4.2.2 [constr_1036]): same words",
        ]

    @pytest.mark.parametrize(
        ("declared_schema", "release"),
        [("AUTOSAR_4-2-2.xsd", "4.2.2"), ("AUTOSAR_4-3-0.xsd", "4.3.0"), ("autosar_4-3-0.XSD", "4.3.0")],
    )
    def test_a_citation_names_the_release_the_file_declares(
        self, tmp_path: Path, declared_schema: str, release: str
    ) -> None:
        rendered = self._report(tmp_path, self._entries(), declared_schema=declared_schema).render()
        assert f"  - 2 × ASSEMBLY-SW-CONNECTOR (R{release} [TPS_GST_00162]): end not owned" in rendered
        assert self.DEFECTS_HEADING.format(count=3, tail="") in rendered, "no fallback clause for a known release"

    @pytest.mark.parametrize(
        ("declared_schema", "tail"),
        [
            ("AUTOSAR_00051.xsd", "; cited from R4.3.0 — the file declares AUTOSAR_00051.xsd"),
            (None, "; cited from R4.3.0 — the file declares no schema"),
        ],
    )
    def test_a_file_declaring_no_release_swcraft_writes_is_cited_from_the_fallback(
        self, tmp_path: Path, declared_schema: str | None, tail: str
    ) -> None:
        lines = self._report(tmp_path, self._entries(), declared_schema=declared_schema).render().split("\n")
        start = lines.index(self.DEFECTS_HEADING.format(count=3, tail=tail))
        assert lines[start + 1] == "  - 2 × ASSEMBLY-SW-CONNECTOR (R4.3.0 [TPS_GST_00162]): end not owned"

    def test_verbose_lists_the_elements_under_each_sections_lines(self, tmp_path: Path) -> None:
        report = self._report(tmp_path, self._entries())
        lines = report.render(verbose=True).split("\n")
        start = lines.index(self.VERBOSE_HEADING)
        assert lines[start + 1 : lines.index("", start)] == [
            self.DEFECTS_HEADING.format(count=3, tail=""),
            "  - 2 × ASSEMBLY-SW-CONNECTOR (R4.2.2 [TPS_GST_00162]): end not owned",
            "      /P/Top/C1",
            "      /P/Top/C2",
            "  - 1 × DELEGATION-SW-CONNECTOR (R4.2.2 [constr_1086]): duplicate link",
            "      /P/Top/D1",
            self.NOT_SUPPORTED_HEADING.format(count=3),
            "  - 2 × DISPLAY-FORMAT: not read",
            "      /P/T/F",
            "      /P/T/G",
            "  - 1 × SYMBOL: symbol differs",
            "      /P/A/Beh/R",
            self.OUTSIDE_HEADING.format(count=2),
            "  - 1 × SYNCHRONOUS-SERVER-CALL-POINT: through a stub",
            "      /P/A/Beh/R/C1",
            "  - 1 × VARIABLE-ACCESS: port declared nowhere",
            "      /P/A/Beh/R/A1",
        ]
        assert not any(line.startswith("      /") for line in report.render().split("\n"))

    @pytest.mark.parametrize(
        ("declared_schema", "citation"),
        [
            ("AUTOSAR_4-3-0.xsd", "R4.3.0 [TPS_GST_00162]"),
            (None, "R4.3.0 [TPS_GST_00162]"),
            ("AUTOSAR_4-2-2.xsd", "R4.2.2 [TPS_GST_00162]"),
        ],
    )
    def test_the_stub_blocks_count_line_cites_the_files_release(
        self, tmp_path: Path, declared_schema: str | None, citation: str
    ) -> None:
        report = self._report(
            tmp_path,
            self._entries(),
            declared_schema=declared_schema,
            unowned_stub_port_paths=["/P/Top/C1", "/P/Top/C2"],
        )
        rendered = report.render()
        assert (
            "2 connector(s)/delegation(s) reaching an external stub were skipped because the target port path "
            f"is not owned by the context component's type ({citation}) -- a defect of the export; "
            'see "Defects of the export" below.'
        ) in rendered
        assert "constr_2626" not in rendered
        assert "R22-11" not in rendered


# The base type's three comparison-only properties stop at the reader


class TestTheComparisonOnlyBaseTypePropertiesReachNoModelElement:
    """``BYTE-ORDER``, ``MEM-ALIGNMENT`` and ``CATEGORY`` stop at the reader: an import is unchanged by them.

    The merge verdict needs them; SWCraft's ``base_type`` has no field for any.
    Does not reach: a second declaration of the name, the component importer, the written ARXML.
    """

    _SOURCE = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0">\n'
        "  <AR-PACKAGES>\n"
        "    <AR-PACKAGE>\n"
        "      <SHORT-NAME>Pkg</SHORT-NAME>\n"
        "      <ELEMENTS>\n"
        "        <SW-BASE-TYPE>\n"
        "          <SHORT-NAME>Declared</SHORT-NAME>\n"
        "          <CATEGORY>FIXED_LENGTH</CATEGORY>\n"
        "          <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>\n"
        "          <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>\n"
        "          <MEM-ALIGNMENT>8</MEM-ALIGNMENT>\n"
        "          <BYTE-ORDER>MOST-SIGNIFICANT-BYTE-FIRST</BYTE-ORDER>\n"
        "          <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>\n"
        "        </SW-BASE-TYPE>\n"
        "        <SW-BASE-TYPE>\n"
        "          <SHORT-NAME>Silent</SHORT-NAME>\n"
        "          <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>\n"
        "          <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>\n"
        "          <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>\n"
        "        </SW-BASE-TYPE>\n"
        "      </ELEMENTS>\n"
        "    </AR-PACKAGE>\n"
        "  </AR-PACKAGES>\n"
        "</AUTOSAR>\n"
    )

    @pytest.fixture
    def imported(self, tmp_path: Path) -> Path:
        source = tmp_path / "comparison_only.arxml"
        source.write_text(self._SOURCE, encoding="utf-8", newline="\n")
        project = scaffold_import_project(tmp_path)
        report = run_import(str(source), str(project / "swcraft.yaml"))
        assert report.imported_data_types == 2
        return project

    def test_the_reader_did_carry_all_three_off_this_very_export(self, tmp_path: Path) -> None:
        """The reader carries all three off this export, so the absences asserted below are not vacuous."""
        source = tmp_path / "carried.arxml"
        source.write_text(self._SOURCE, encoding="utf-8", newline="\n")
        declared = {info.name: info for info in read_arxml(str(source)).sw_base_types}["Declared"]
        assert (declared.byte_order, declared.mem_alignment, declared.category) == (
            "MOST-SIGNIFICANT-BYTE-FIRST",
            "8",
            "FIXED_LENGTH",
        )

    def test_neither_yaml_file_carries_any_of_the_three(self, imported: Path) -> None:
        for name in ("Declared", "Silent"):
            document = model_element_path(model_root_of(imported), name, kind="base_type")
            parsed = without_uuids(yaml.safe_load(document.read_text(encoding="utf-8")))
            assert set(parsed) == {"name", "kind", "size", "encoding", "native_declaration"}

    def test_the_declaring_base_type_is_written_exactly_as_the_silent_one(self, imported: Path) -> None:
        """The three properties change nothing: the two files differ in their ``name`` alone, and the UUID each is given."""
        written = {
            name: re.sub(
                r"^uuid: .*\n",
                "",
                model_element_path(model_root_of(imported), name, kind="base_type").read_text(encoding="utf-8"),
                flags=re.MULTILINE,
            )
            for name in ("Declared", "Silent")
        }
        assert written["Declared"].replace("Declared", "Silent") == written["Silent"]

    def test_the_loaded_elements_carry_no_such_field(self, imported: Path) -> None:
        """Read back through the model's own reader, not off the file, so a field held only in memory is seen."""
        loaded = {dt.name: without_uuids(dt) for dt in read_layer(str(model_root_of(imported)), "base_types")}
        assert set(loaded) == {"Declared", "Silent"}
        for element in loaded.values():
            assert not {"byte_order", "mem_alignment", "category"} & set(type(element).model_fields)
            assert element.model_dump(exclude_defaults=True) == {
                "name": element.name,
                "kind": "base_type",
                "size": 8,
                "encoding": "NONE",
                "native_declaration": "uint8",
            }


class TestTheThreeCategoriesOfTheVerdictAndTheReferences:
    """The report's merge verdict and reference categories, at the CLI.

    Merged, conflicting and unresolved each have a count in the summary block,
    printed only when it counts something; ``--dry-run`` prints all three alike. No
    line of the three carries a filesystem path (the header names the export passed;
    an ARXML path is the export's own text). Does not reach: the ``outside the
    selected packages`` sentence (``test_arxml_import_unresolved.py`` renders it).
    """

    SHAPES_DIR = Path(__file__).parent / "fixtures" / "arxml_import_shapes"
    MERGES = SHAPES_DIR / "identical_duplicates.arxml"
    #: A conflicting pair, plus the one reference into it -- two categories in one file.
    CONFLICT = SHAPES_DIR / "packages_selection_conflict.arxml"
    ROLES = SHAPES_DIR / "unresolved_reference_roles.arxml"

    HEADINGS = ("Merged declarations", "Conflicting declarations", "Unresolved references")

    @classmethod
    def _sections(cls, rendered: str) -> dict[str, list[str]]:
        """Every one of the three categories present, heading line included."""
        lines = rendered.split("\n")
        sections: dict[str, list[str]] = {}
        for index, line in enumerate(lines):
            for heading in cls.HEADINGS:
                if line.startswith(heading):
                    end = lines.index("", index) if "" in lines[index:] else len(lines)
                    sections[heading] = lines[index:end]
        return sections

    def test_the_three_counts_join_the_summary(self, tmp_path: Path) -> None:
        merged = run_import(
            str(self.MERGES), str(scaffold_import_project(tmp_path, "a") / "swcraft.yaml"), dry_run=True
        )
        conflicting = run_import(
            str(self.CONFLICT), str(scaffold_import_project(tmp_path, "b") / "swcraft.yaml"), dry_run=True
        )
        roles = run_import(str(self.ROLES), str(scaffold_import_project(tmp_path, "c") / "swcraft.yaml"), dry_run=True)

        assert "MERGED 2 duplicate name group(s)" in merged.render().split("\n")
        assert "CONFLICTING 2 duplicate name group(s)" in conflicting.render().split("\n")
        # Three of the six absent targets are external stubs; the other three are in
        # roles no stub may take (a value type's base, a record field's and an array element's type).
        assert "UNRESOLVED 3 reference(s) to 3 target(s)" in roles.render().split("\n")
        # Each count is above every category it counts, in the summary block.
        summary = conflicting.render().split("\n")
        assert summary.index("CONFLICTING 2 duplicate name group(s)") < summary.index(
            self._sections(conflicting.render())["Conflicting declarations"][0]
        )

    def test_a_count_is_printed_only_when_it_counts_something(self, tmp_path: Path) -> None:
        """An export that declares every name once and dangles no reference prints none of the three."""
        report = run_import(
            str(COMPOSITION_NESTED), str(scaffold_import_project(tmp_path) / "swcraft.yaml"), dry_run=True
        )

        rendered = report.render()

        assert (report.merged_groups, report.conflicting_groups, report.unresolved_references) == ([], [], [])
        for word in ("MERGED ", "CONFLICTING ", "UNRESOLVED ", *self.HEADINGS):
            assert word not in rendered

    @pytest.mark.parametrize("source", ["MERGES", "CONFLICT", "ROLES"])
    def test_the_dry_run_prints_the_three_categories_identically(self, tmp_path: Path, source: str) -> None:
        """The three categories are decided before a file name is allocated, so a preview prints them alike."""
        export = str(getattr(self, source))
        preview = run_import(export, str(scaffold_import_project(tmp_path, "preview") / "swcraft.yaml"), dry_run=True)
        real = run_import(export, str(scaffold_import_project(tmp_path, "real") / "swcraft.yaml"))

        assert self._sections(preview.render()) == self._sections(real.render())
        assert self._sections(preview.render(verbose=True)) == self._sections(real.render(verbose=True))
        # Non-vacuous: the fixture really does render at least one of the three.
        assert self._sections(preview.render())
        # A preview removes nothing, so the removal category is empty on it.
        assert preview.replaced_scaffold_lines == []

    @pytest.mark.parametrize("source", ["MERGES", "CONFLICT", "ROLES"])
    def test_no_line_of_the_three_categories_names_a_place_on_this_machine(self, tmp_path: Path, source: str) -> None:
        export = Path(getattr(self, source))
        project = scaffold_import_project(tmp_path)
        report = run_import(str(export), str(project / "swcraft.yaml"))

        rendered = report.render(verbose=True)
        assert rendered.split("\n")[0] == f"Import report: {export}"  # the stated exception
        for heading, section in self._sections(rendered).items():
            body = "\n".join(section)
            for place in (str(tmp_path), str(export), export.name, str(project), str(model_root_of(project))):
                assert place not in body, f"{heading} names {place}"
            for line in section:
                assert "\\" not in line, line
