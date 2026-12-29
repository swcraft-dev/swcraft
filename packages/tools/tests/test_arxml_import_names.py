"""Reserved and minted names, renames through every layer, the hierarchy order (``reconcile.py``, ``registry.py``)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from element_identity_support import declared_tree
from model_files import model_element_path
from model_import_support import (
    COMPOSITION_NESTED,
    FIXTURES_DIR,
    TWO_GROUPS_ARXML,
    model_root_of,
    scaffold_import_project,
    write_source_file,
    yaml_tree_of,
)
from swcraft_tools.arxml_import import ImportedSwc, PathRegistry, reconcile_reserved_names, run_import
from swcraft_tools.arxml_import.report import (
    file_suffix_heading,
    imported_file_path,
)
from swcraft_tools.identifier import MAX_IDENTIFIER_LENGTH, REASON_LENGTH, check_identifier
from swcraft_tools.model_state import StorageAddress
from swcraft_tools.reader import (
    read_compositions,
    read_data_types,
    read_interfaces,
    read_layer,
    read_requirements,
    read_swc_model,
)
from swcraft_tools.schema import Composition, CompositionMember, Connector, ConnectorEndpoint, SWComponent
from swcraft_tools.validator import check_cross_layer_consistency
from swcraft_tools.writer import generate_arxml
from swcraft_tools.writer.arxml_generation import INTERNAL_BEHAVIOR_SUFFIX

#: A component name ``reserved_swc_names`` refuses on the composition fixture: it
#: collides with the ``SWC-IMPLEMENTATION`` generated for ``SensorSwc``.
_RESERVED_COMPONENT = "SensorSwc_Implementation"

#: The fixture with that collision substituted in; ``ActuatorSwc`` is instantiated
#: once, so the collision is the only thing that moves.
_RESERVED_COMPONENT_EXPORT = COMPOSITION_NESTED.read_text(encoding="utf-8").replace("ActuatorSwc", _RESERVED_COMPONENT)


#: ``GroupB``'s base type, the anchor an insertion goes in front of.
_GROUP_B_BASE_TYPE = "                <SW-BASE-TYPE>\n                  <SHORT-NAME>uint8B</SHORT-NAME>"

#: ``GroupA``'s base type, the anchor an insertion goes in front of.
_GROUP_A_BASE_TYPE = "                <SW-BASE-TYPE>\n                  <SHORT-NAME>uint8A</SHORT-NAME>"

#: An application primitive ``My Type`` in ``GroupA``'s package.
_APP_PRIMITIVE_OF_THE_CONTESTED_NAME = (
    """\
                <APPLICATION-PRIMITIVE-DATA-TYPE>
                  <SHORT-NAME>My Type</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                </APPLICATION-PRIMITIVE-DATA-TYPE>
"""
    + _GROUP_A_BASE_TYPE
)

#: An application record of the same bare name in ``GroupB``'s package, typed by
#: that primitive: the one-layer bare-name collision ``_reserve()`` renames.
_APP_RECORD_OF_THE_CONTESTED_NAME = (
    """\
                <APPLICATION-RECORD-DATA-TYPE>
                  <SHORT-NAME>My Type</SHORT-NAME>
                  <CATEGORY>STRUCTURE</CATEGORY>
                  <ELEMENTS>
                    <APPLICATION-RECORD-ELEMENT>
                      <SHORT-NAME>val</SHORT-NAME>
                      <CATEGORY>VALUE</CATEGORY>
                      <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/GroupA/DataTypes/My Type</TYPE-TREF>
                    </APPLICATION-RECORD-ELEMENT>
                  </ELEMENTS>
                </APPLICATION-RECORD-DATA-TYPE>
"""
    + _GROUP_B_BASE_TYPE
)


#: The element files `swcraft init` writes. "The importer wrote nothing" is stated
#: as this exact scaffold, so a stray write into a seeded layer is still caught.
SCAFFOLDED_ELEMENT_FILES = [
    "compositions/Root.yaml",
    "hardware/CORE0.yaml",
    "hardware/CPU.yaml",
    "hardware/PARTITION0.yaml",
]


def _written_element_files(model_root: Path) -> list[str]:
    """Every element file under *model_root*, POSIX-relative to it and sorted."""
    return sorted(path.relative_to(model_root).as_posix() for path in model_root.rglob("*.yaml"))


# Reserved-name reconciliation, end to end through run_import()
#
# `test_reserved_name_policies.py` owns the rules; here: the pass runs after
# `--packages` selection, a rename reaches every layer written, and the result
# passes `check-model` and `generate arxml`.

RESERVED_SWC_PAIR_ARXML = """\
<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Components</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Brake</SHORT-NAME>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>Brake_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Brake_Implementation</SHORT-NAME>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>Brake_Implementation_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""
"""A schema-valid export naming a component ``{base}_Implementation`` beside
``{base}`` -- the SWC-side collision a data-type-only reconciliation would miss.
It imported cleanly into a project ``generate arxml`` then refused."""


def _substituted_data_types(tmp_path: Path, replacement: str) -> Path:
    """``data_types.arxml`` with ``uint16_impl`` renamed to *replacement* at its declaration and references."""
    return write_source_file(
        tmp_path,
        f"data_types_{replacement}.arxml",
        (FIXTURES_DIR / "data_types.arxml").read_text(encoding="utf-8").replace("uint16_impl", replacement),
    )


def _imported_names(model_root: Path, layer: str) -> set[str]:
    return {path.stem for path in (model_root / layer).glob("*.yaml")}


def _imported_type_names(model_root: Path) -> set[str]:
    """The stems of the files under ``data_types/``'s ``implementation/``, ``base/`` and ``application/``."""
    return (
        _imported_names(model_root, "data_types/implementation")
        | _imported_names(model_root, "data_types/base")
        | _imported_names(model_root, "data_types/application")
    )


class TestAReservedNameNeverReachesTheWrittenProject:
    """Every reserved shape, imported: the written project builds.

    Not guaranteed here: a legal declared name whose generated form overflows
    (`TestEveryNameTheImportMintsConforms`).
    """

    @staticmethod
    def _import(tmp_path: Path, source: Path):
        project = scaffold_import_project(tmp_path)
        report = run_import(str(source), str(project / "swcraft.yaml"))
        return model_root_of(project), report

    def _assert_buildable(self, tmp_path: Path, model_root: Path) -> None:
        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues
        generate_arxml(str(model_root), str(tmp_path / "out.arxml"))

    def test_a_source_declared_impl_named_type_keeps_its_name(self, tmp_path: Path) -> None:
        """``{x}_impl`` is no reserved name: it is written unrenamed, and the project builds."""
        model_root, report = self._import(tmp_path, FIXTURES_DIR / "data_types.arxml")

        assert "uint16_impl" in _imported_names(model_root, "data_types/implementation")
        assert "uint16_impl_app" not in _imported_type_names(model_root)
        assert not any("uint16_impl" in line for line in report.rename_lines)
        self._assert_buildable(tmp_path, model_root)

    @pytest.mark.parametrize(
        "name",
        ["WheelTravelRange_impl_AppView", "uint16_AppView", "DataTypeMappingSet"],
        ids=repr,
    )
    def test_a_name_the_writer_no_longer_generates_is_left_alone(self, tmp_path: Path, name: str) -> None:
        """An application-view name over a value or base type, and ``DataTypeMappingSet``, keep their name.

        The writer generates none of them; renaming would make the guard stricter than the writer.
        """
        source = _substituted_data_types(tmp_path, name)

        model_root, report = self._import(tmp_path, source)

        assert name in _imported_names(model_root, "data_types/implementation")
        assert not any(name in line for line in report.rename_lines)
        self._assert_buildable(tmp_path, model_root)

    def test_a_component_pair_that_collides_with_the_generated_implementation(self, tmp_path: Path) -> None:
        source = write_source_file(tmp_path, "swc_pair.arxml", RESERVED_SWC_PAIR_ARXML)

        model_root, report = self._import(tmp_path, source)

        assert _imported_names(model_root, "swc/Components") == {"Brake", "Brake_Implementation_app"}
        assert any("SWC-IMPLEMENTATION" in line for line in report.rename_lines)
        self._assert_buildable(tmp_path, model_root)

    def test_a_component_collision_on_the_fixture_that_has_connectors(self, tmp_path: Path) -> None:
        """A component collision is followed into the composition members, and the project still builds."""
        source = write_source_file(tmp_path, "composition_reserved.arxml", _RESERVED_COMPONENT_EXPORT)

        model_root, _report = self._import(tmp_path, source)

        assert _RESERVED_COMPONENT not in _imported_names(model_root, "swc/Components")
        assert f"{_RESERVED_COMPONENT}_app" in _imported_names(model_root, "swc/Components")
        members = {
            member["type"]
            for path in (model_root / "compositions").glob("*.yaml")
            for member in yaml.safe_load(path.read_text(encoding="utf-8"))["members"]
            if "type" in member
        }
        assert f"{_RESERVED_COMPONENT}_app" in members
        self._assert_buildable(tmp_path, model_root)

    def test_a_component_named_after_a_compositions_implementation_is_left_alone(self, tmp_path: Path) -> None:
        """A composition emits no ``SWC-IMPLEMENTATION``, so its ``_Implementation`` name is free and kept."""
        legal = "InnerComposition_Implementation"
        source = write_source_file(
            tmp_path,
            "composition_impl_legal.arxml",
            COMPOSITION_NESTED.read_text(encoding="utf-8").replace("ActuatorSwc", legal),
        )

        model_root, report = self._import(tmp_path, source)

        assert legal in _imported_names(model_root, "swc/Components")
        assert f"{legal}_app" not in _imported_names(model_root, "swc/Components")
        assert not [line for line in report.rename_lines if legal in line]
        self._assert_buildable(tmp_path, model_root)

    def test_a_component_named_after_an_external_stubs_implementation_is_left_alone(self, tmp_path: Path) -> None:
        """``emit_swcs`` emits nothing for a stub, so its ``_Implementation`` name is free and kept."""
        source = write_source_file(
            tmp_path,
            "composition_stub_impl.arxml",
            COMPOSITION_NESTED.read_text(encoding="utf-8")
            .replace("ActuatorSwc", "Ghost_Implementation")
            .replace(
                '"APPLICATION-SW-COMPONENT-TYPE">/Acme/Chassis/Components/Ghost_Implementation</TYPE-TREF>',
                '"APPLICATION-SW-COMPONENT-TYPE">/Foreign/Pkg/Ghost</TYPE-TREF>',
            ),
        )

        model_root, report = self._import(tmp_path, source)

        stubs = _imported_names(model_root, "swc/external")
        assert "Ghost_ext0" in stubs, f"the unresolvable type must be imported as a stub; got {stubs}"
        assert "Ghost_Implementation" in _imported_names(model_root, "swc/Components")
        assert "Ghost_Implementation_app" not in _imported_names(model_root, "swc/Components")
        assert not [line for line in report.rename_lines if "SWC-IMPLEMENTATION" in line]
        self._assert_buildable(tmp_path, model_root)

    def test_a_conforming_export_is_imported_unchanged(self, tmp_path: Path, fixed_uuids: list[str]) -> None:
        """The pass is inert on an export that declares no reserved name."""
        before = scaffold_import_project(tmp_path, name="before")
        run_import(str(COMPOSITION_NESTED), str(before / "swcraft.yaml"))

        # Each import mints from one, so the two trees are equal byte for byte, the minted lines included.
        fixed_uuids.clear()
        after = scaffold_import_project(tmp_path, name="after")
        report = run_import(str(COMPOSITION_NESTED), str(after / "swcraft.yaml"))

        assert yaml_tree_of(model_root_of(after)) == yaml_tree_of(model_root_of(before))
        assert not [line for line in report.rename_lines if "collides" in line or "reserved" in line]


class TestARenamedComponentIsFollowedThroughEveryLayer:
    """The references a component rename has to drag along with it."""

    @staticmethod
    def _imported(tmp_path: Path):
        source = tmp_path / "composition_reserved.arxml"
        source.write_text(_RESERVED_COMPONENT_EXPORT, encoding="utf-8")
        project = scaffold_import_project(tmp_path)
        report = run_import(str(source), str(project / "swcraft.yaml"))
        return model_root_of(project), report

    def test_the_connector_endpoints_follow(self, tmp_path: Path) -> None:
        model_root, _report = self._imported(tmp_path)

        # Only the component half of an endpoint can be renamed, so its own field is read.
        endpoints: set[str] = set()
        for path in (model_root / "connectors").glob("*.yaml"):
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
            for side in ("from", "to"):
                endpoints.add(payload[side].get("swc") or payload[side]["composition"])

        assert _RESERVED_COMPONENT not in endpoints
        assert f"{_RESERVED_COMPONENT}_app" in endpoints

    def test_a_re_pointed_connector_keeps_its_source_uuid(self, tmp_path: Path) -> None:
        """Re-pointing the endpoints copies the connector, so the ``UUID`` the export states survives the rename."""
        stated = "8b0e5e9a-0000-4000-8000-00000000c0de"
        source = tmp_path / "composition_reserved.arxml"
        source.write_text(
            _RESERVED_COMPONENT_EXPORT.replace(
                "<ASSEMBLY-SW-CONNECTOR>", f'<ASSEMBLY-SW-CONNECTOR UUID="{stated}">', 1
            ),
            encoding="utf-8",
        )
        project = scaffold_import_project(tmp_path)
        run_import(str(source), str(project / "swcraft.yaml"))

        payload = yaml.safe_load(
            (model_root_of(project) / "connectors" / "Assembly_Inner_to_Actuator.yaml").read_text(encoding="utf-8")
        )
        assert payload["to"]["swc"] == f"{_RESERVED_COMPONENT}_app"
        assert payload["uuid"] == stated

    def test_the_connector_name_does_not_move_with_the_component(self, tmp_path: Path) -> None:
        """The importer keeps the export's own connector ``SHORT-NAME``, which a rename does **not** reach."""
        model_root, _report = self._imported(tmp_path)

        names = _imported_names(model_root, "connectors")

        assert names == {"Assembly_Inner_to_Actuator"}
        payload = yaml.safe_load(
            (model_root / "connectors" / "Assembly_Inner_to_Actuator.yaml").read_text(encoding="utf-8")
        )
        assert payload["name"] == "Assembly_Inner_to_Actuator"
        assert payload["to"]["swc"] == f"{_RESERVED_COMPONENT}_app"

    def test_the_renamed_component_carries_no_link(self, tmp_path: Path) -> None:
        """The renamed component is imported without ``satisfies``, and no requirement file is written."""
        model_root, _report = self._imported(tmp_path)

        assert read_requirements(str(model_root)) == []
        renamed = read_swc_model(str(model_root))
        assert f"{_RESERVED_COMPONENT}_app" in {swc.name for swc in renamed}
        assert all(swc.satisfies == [] for swc in renamed)


class TestThePassSeesTheFinalElementSet:
    """The pass runs on the element set selection left standing.

    `_cross_group_collision` adds to GroupA a type that collides only with GroupB's.
    """

    @staticmethod
    def _two_groups(tmp_path: Path) -> Path:
        source = tmp_path / "two_groups.arxml"
        source.write_text(TWO_GROUPS_ARXML, encoding="utf-8")
        return source

    def test_a_full_import_keeps_every_groups_impl_named_type(self, tmp_path: Path) -> None:
        """`{x}` beside `{x}_impl` is no collision, so a full import renames neither group's implementation type."""
        project = scaffold_import_project(tmp_path)

        run_import(str(self._two_groups(tmp_path)), str(project / "swcraft.yaml"))

        names = _imported_type_names(model_root_of(project))
        assert {"uint8A_impl", "uint8B_impl"} <= names
        assert not {"uint8A_impl_app", "uint8B_impl_app"} & names

    def test_a_dropped_group_reaches_neither_the_files_nor_the_report(self, tmp_path: Path) -> None:
        """`--packages GroupA` drops GroupB whole: none of its types is written and no report line names one."""
        project = scaffold_import_project(tmp_path)

        report = run_import(str(self._two_groups(tmp_path)), str(project / "swcraft.yaml"), packages=["GroupA"])

        names = _imported_type_names(model_root_of(project))
        assert not {"uint8B", "uint8B_impl", "uint8B_impl_app"} & names
        assert not [line for line in report.rename_lines if "uint8B_impl" in line]
        assert names == {"uint8A", "uint8A_impl"}

    @staticmethod
    def _cross_group_collision(tmp_path: Path) -> Path:
        """`TWO_GROUPS_ARXML` with GroupB declaring an enum and GroupA a type of its generated name.

        GroupB's TEXTTABLE primitive `ModeB` generates `ModeB_CompuMethod`, which GroupA
        declares, so the collision exists only while GroupB is written. An enum because
        `{x}_CompuMethod` is the one data-type name still reserved for a kind; `ModeB`'s
        table states `COMPU-PHYS-TO-INTERNAL`, which no element holds, so it is read
        inline and the form is still generated.
        """
        enum_type = (
            "</IMPLEMENTATION-DATA-TYPE>"
            "<COMPU-METHOD><SHORT-NAME>ModeBScale</SHORT-NAME><CATEGORY>TEXTTABLE</CATEGORY>"
            "<COMPU-INTERNAL-TO-PHYS><COMPU-SCALES><COMPU-SCALE>"
            '<LOWER-LIMIT INTERVAL-TYPE="CLOSED">0</LOWER-LIMIT>'
            '<UPPER-LIMIT INTERVAL-TYPE="CLOSED">0</UPPER-LIMIT>'
            "<COMPU-CONST><VT>OFF</VT></COMPU-CONST></COMPU-SCALE></COMPU-SCALES></COMPU-INTERNAL-TO-PHYS>"
            "<COMPU-PHYS-TO-INTERNAL><COMPU-SCALES><COMPU-SCALE>"
            "<COMPU-CONST><VT>OFF</VT></COMPU-CONST></COMPU-SCALE></COMPU-SCALES></COMPU-PHYS-TO-INTERNAL>"
            "</COMPU-METHOD>"
            "<APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>ModeB</SHORT-NAME><CATEGORY>TEXTTABLE</CATEGORY>"
            "<SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS><SW-DATA-DEF-PROPS-CONDITIONAL>"
            '<COMPU-METHOD-REF DEST="COMPU-METHOD">/Acme/GroupB/DataTypes/ModeBScale</COMPU-METHOD-REF>'
            "</SW-DATA-DEF-PROPS-CONDITIONAL></SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>"
            "</APPLICATION-PRIMITIVE-DATA-TYPE>\n              </ELEMENTS>"
        )
        colliding_type = (
            "</IMPLEMENTATION-DATA-TYPE>"
            "<COMPU-METHOD><SHORT-NAME>ModeAScale</SHORT-NAME><CATEGORY>TEXTTABLE</CATEGORY>"
            "<COMPU-INTERNAL-TO-PHYS><COMPU-SCALES><COMPU-SCALE>"
            '<LOWER-LIMIT INTERVAL-TYPE="CLOSED">0</LOWER-LIMIT>'
            '<UPPER-LIMIT INTERVAL-TYPE="CLOSED">0</UPPER-LIMIT>'
            "<COMPU-CONST><VT>IDLE</VT></COMPU-CONST></COMPU-SCALE></COMPU-SCALES></COMPU-INTERNAL-TO-PHYS>"
            "</COMPU-METHOD>"
            "<APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>ModeB_CompuMethod</SHORT-NAME><CATEGORY>TEXTTABLE</CATEGORY>"
            "<SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS><SW-DATA-DEF-PROPS-CONDITIONAL>"
            '<COMPU-METHOD-REF DEST="COMPU-METHOD">/Acme/GroupA/DataTypes/ModeAScale</COMPU-METHOD-REF>'
            "</SW-DATA-DEF-PROPS-CONDITIONAL></SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>"
            "</APPLICATION-PRIMITIVE-DATA-TYPE>\n              </ELEMENTS>"
        )
        element = '<TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/GroupA/DataTypes/uint8A_impl</TYPE-TREF>\n                    </VARIABLE-DATA-PROTOTYPE>'
        second_element = (
            "<VARIABLE-DATA-PROTOTYPE><SHORT-NAME>mode</SHORT-NAME>"
            '<TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/GroupA/DataTypes/ModeB_CompuMethod</TYPE-TREF>'
            "</VARIABLE-DATA-PROTOTYPE>"
        )
        type_anchor = "</IMPLEMENTATION-DATA-TYPE>\n              </ELEMENTS>"
        # GroupB is edited FIRST, through the last anchor, because GroupA's
        # insertion re-creates the anchor at its own tail.
        assert TWO_GROUPS_ARXML.count(type_anchor) == 2
        assert TWO_GROUPS_ARXML.count(element) == 1
        head, _sep, tail = TWO_GROUPS_ARXML.rpartition(type_anchor)
        text = head + enum_type + tail
        assert text.count(type_anchor) == 1
        text = text.replace(type_anchor, colliding_type, 1).replace(element, element + second_element, 1)
        source = tmp_path / "cross_group_collision.arxml"
        source.write_text(text, encoding="utf-8", newline="\n")
        return source

    def test_a_collision_only_a_dropped_group_completes_is_not_reconciled(self, tmp_path: Path) -> None:
        """A collision only a dropped group completes is not reconciled: the pass runs after selection."""
        project = scaffold_import_project(tmp_path)

        report = run_import(
            str(self._cross_group_collision(tmp_path)), str(project / "swcraft.yaml"), packages=["GroupA"]
        )

        names = _imported_type_names(model_root_of(project))
        assert names == {"uint8A", "uint8A_impl", "ModeB_CompuMethod"}
        assert not [line for line in report.rename_lines if "ModeB_CompuMethod" in line]

    def test_the_same_collision_is_reconciled_when_both_groups_are_written(self, tmp_path: Path) -> None:
        """The control: with GroupB written the collision is real and GroupA's type is renamed."""
        project = scaffold_import_project(tmp_path)

        report = run_import(str(self._cross_group_collision(tmp_path)), str(project / "swcraft.yaml"))

        names = _imported_type_names(model_root_of(project))
        assert "ModeB_CompuMethod_app" in names
        assert "ModeB_CompuMethod" not in names
        assert [line for line in report.rename_lines if "ModeB_CompuMethod" in line]


class TestTheImportReportNamesNoFlattenedTypeChain:
    """A TYPE_REFERENCE type is written as the export declared it, and no report line says a chain was flattened."""

    def test_the_type_reference_is_written_one_step_and_the_report_says_nothing_was_flattened(
        self, tmp_path: Path
    ) -> None:
        project = scaffold_import_project(tmp_path)

        report = run_import(str(FIXTURES_DIR / "data_types.arxml"), str(project / "swcraft.yaml"))

        written = yaml.safe_load(
            (model_element_path(model_root_of(project), "WheelTravelRange_impl", kind="reference_type")).read_text(
                encoding="utf-8"
            )
        )
        assert (written["kind"], written["base"]) == ("reference_type", "uint16_impl")
        assert "flattened" not in report.render().lower()


class TestEveryNameTheImportMintsConforms:
    """The names the importer *invents*: an external stub's name, routed through the shared length cap.

    Scope: concatenation by this package never produces an out-of-range name. Not
    claimed: every written name is buildable; a declared name whose *generated* form
    overflows is a source-side problem `check_identifier_conformance()` reports and
    the writer refuses.
    """

    #: The longest name an export may legally declare, so anything minted from it
    #: is a *concatenation* overflow.
    _LONG_LEGAL = "S" * MAX_IDENTIFIER_LENGTH

    @classmethod
    def _rewritten_composition(cls, **substitutions: str) -> str:
        """`composition_nested.arxml` with whole tokens substituted, so every reference follows.

        `SensorSwc_Front` and `SensorSwc_Rear` are rewritten before the `SensorSwc` they start with.
        """
        text = COMPOSITION_NESTED.read_text(encoding="utf-8")
        for token in ("SensorSwc_Front", "SensorSwc_Rear", "SensorSwc"):
            if token in substitutions:
                text = text.replace(token, substitutions[token])
        return text

    @classmethod
    def _long_stub_import(cls, tmp_path: Path):
        """An export whose *minted* external-stub name (`<128-character leaf>_ext0`) overflows.

        Every *declared* name is a legal `Identifier`.
        """
        text = COMPOSITION_NESTED.read_text(encoding="utf-8")
        # The prototype first: `{128 characters}_1` would itself be an
        # over-length declared member name, a different case.
        text = text.replace("ActuatorSwc_1", "ActuatorInstance").replace("ActuatorSwc", cls._LONG_LEGAL)
        text = text.replace(
            """<SHORT-NAME>SensorSwc_Rear</SHORT-NAME>
                      <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/Chassis/Components/SensorSwc</TYPE-TREF>""",
            f"""<SHORT-NAME>SensorSwc_Rear</SHORT-NAME>
                      <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Elsewhere/Absent/{cls._LONG_LEGAL}</TYPE-TREF>""",
        )
        source = tmp_path / "long_stub.arxml"
        source.write_text(text, encoding="utf-8")
        project = scaffold_import_project(tmp_path)
        report = run_import(str(source), str(project / "swcraft.yaml"))
        return model_root_of(project), report

    def test_a_minted_external_stub_name_is_capped(self, tmp_path: Path) -> None:
        model_root, report = self._long_stub_import(tmp_path)

        names = _imported_names(model_root, "swc/external")

        assert len(report.external_stub_lines) == 1
        assert len(names) == 1
        minted = next(iter(names))
        assert minted.startswith("S" * 10)
        assert len(minted) == MAX_IDENTIFIER_LENGTH
        assert check_identifier(minted) is None
        assert minted.endswith("_ext0"), (
            "the disambiguating token is what may not be truncated -- the stem loses characters"
        )

    def test_an_over_length_declared_prototype_name_is_refused_not_truncated(self, tmp_path: Path) -> None:
        """An over-length prototype `SHORT-NAME` is refused with nothing written, never capped.

        Capping would import an element under a string the export never contained.
        """
        declared = "P" + "a" * 140
        source = tmp_path / "over_length_prototype.arxml"
        source.write_text(self._rewritten_composition(SensorSwc_Front=declared), encoding="utf-8")
        project = scaffold_import_project(tmp_path)

        with pytest.raises(ValueError, match="not a legal AUTOSAR Identifier") as exc_info:
            run_import(str(source), str(project / "swcraft.yaml"))

        message = str(exc_info.value)
        assert f"composition 'InnerComposition' member '{declared}': {REASON_LENGTH}" in message, message
        assert _written_element_files(model_root_of(project)) == SCAFFOLDED_ELEMENT_FILES, (
            "a refusal must leave no partial project"
        )

    def test_a_prototype_refusal_names_the_string_the_export_declared(self, tmp_path: Path) -> None:
        """The message quotes the declared name, which the reader can search the export for."""
        source = tmp_path / "illegal_prototype.arxml"
        source.write_text(
            self._rewritten_composition(
                SensorSwc_Front="Wheel Speed", SensorSwc_Rear="SensorRear", SensorSwc="Wheel Speed"
            ),
            encoding="utf-8",
        )
        project = scaffold_import_project(tmp_path)

        with pytest.raises(ValueError, match="not a legal AUTOSAR Identifier") as exc_info:
            run_import(str(source), str(project / "swcraft.yaml"))

        message = str(exc_info.value)
        assert "SWC 'Wheel Speed':" in message, message
        assert "composition 'InnerComposition' member 'Wheel Speed':" in message, message
        assert "_inner_composition" not in message, message

    def test_the_connector_keeps_the_exports_own_name_however_long_the_types_are(self, tmp_path: Path) -> None:
        """A connector name embeds no component name, so a 128-character type cannot push it out of range."""
        model_root, _report = self._long_stub_import(tmp_path)

        names = _imported_names(model_root, "connectors")

        assert names == {"Assembly_Inner_to_Actuator"}
        for name in names:
            assert check_identifier(name) is None, name

    def test_a_source_short_name_that_is_no_identifier_is_refused_with_nothing_written(self, tmp_path: Path) -> None:
        """A ``SHORT-NAME`` that is no ``IDENTIFIER--SIMPLE`` is refused, as ``import component`` refuses it.

        ``arxml_reader`` does not enforce that facet, and renaming is no repair.
        """
        source = tmp_path / "bad_name.arxml"
        source.write_text(
            (FIXTURES_DIR / "minimal_swc.arxml")
            .read_text(encoding="utf-8")
            .replace("WheelSpeedSensorSwc", "Wheel Speed Swc"),
            encoding="utf-8",
        )
        project = scaffold_import_project(tmp_path)

        with pytest.raises(ValueError, match="not a legal AUTOSAR Identifier") as exc_info:
            run_import(str(source), str(project / "swcraft.yaml"))

        assert "Wheel Speed Swc" in str(exc_info.value)
        assert _written_element_files(model_root_of(project)) == SCAFFOLDED_ELEMENT_FILES, (
            "a refusal must leave no partial project"
        )

    def test_a_nested_source_name_is_refused_too(self, tmp_path: Path) -> None:
        """A port, a data element or a data type name is refused as the SWC name is."""
        source = tmp_path / "bad_port.arxml"
        source.write_text(
            (FIXTURES_DIR / "minimal_swc.arxml").read_text(encoding="utf-8").replace("pWheelSpeed", "p Wheel Speed"),
            encoding="utf-8",
        )
        project = scaffold_import_project(tmp_path)

        with pytest.raises(ValueError, match="not a legal AUTOSAR Identifier"):
            run_import(str(source), str(project / "swcraft.yaml"))

    def test_an_over_length_declared_name_is_refused_not_only_a_pattern_illegal_one(self, tmp_path: Path) -> None:
        """Both halves of the facet are refused: an over-length declared name as well as a pattern-illegal one.

        `fit_identifier` shortens only *minted* names; narrowing this check to
        `REASON_PATTERN` would let a successful import yield an ungeneratable project.
        """
        long_port = "p" + "W" * 200
        source = tmp_path / "long_port.arxml"
        source.write_text(
            (FIXTURES_DIR / "minimal_swc.arxml").read_text(encoding="utf-8").replace("pWheelSpeed", long_port),
            encoding="utf-8",
        )
        project = scaffold_import_project(tmp_path)

        with pytest.raises(ValueError, match="not a legal AUTOSAR Identifier") as exc_info:
            run_import(str(source), str(project / "swcraft.yaml"))

        assert REASON_LENGTH in str(exc_info.value)
        assert long_port in str(exc_info.value)
        assert _written_element_files(model_root_of(project)) == SCAFFOLDED_ELEMENT_FILES, (
            "a refusal must leave no partial project"
        )

    def test_the_refusal_names_the_string_the_export_declared(self, tmp_path: Path) -> None:
        """An illegal name is quoted as the export declared it, with no rename context."""
        source = tmp_path / "reserved_and_illegal.arxml"
        source.write_text(TWO_GROUPS_ARXML.replace("uint8A", "My Type"), encoding="utf-8")
        project = scaffold_import_project(tmp_path)

        with pytest.raises(ValueError, match="not a legal AUTOSAR Identifier") as exc_info:
            run_import(str(source), str(project / "swcraft.yaml"))

        message = str(exc_info.value)
        # `My Type_impl` is reserved by nothing, so it is not renamed.
        assert "data type 'My Type_impl'" in message, message
        assert "renamed to" not in message, message
        assert "My Type_impl_app" not in message, message

    def test_an_over_length_declared_data_type_is_refused_not_truncated(self, tmp_path: Path) -> None:
        """An over-length declared data type is refused, not imported under a capped name."""
        long_type = "A" + "b" * 140
        source = tmp_path / "long_type.arxml"
        source.write_text(TWO_GROUPS_ARXML.replace("uint8A", long_type), encoding="utf-8")
        project = scaffold_import_project(tmp_path)

        with pytest.raises(ValueError, match="not a legal AUTOSAR Identifier") as exc_info:
            run_import(str(source), str(project / "swcraft.yaml"))

        assert f"data type '{long_type}': {REASON_LENGTH}" in str(exc_info.value), str(exc_info.value)
        assert _written_element_files(model_root_of(project)) == SCAFFOLDED_ELEMENT_FILES, (
            "a refusal must leave no partial project"
        )

    def test_a_bare_name_collision_is_also_reported_under_the_declared_name(self, tmp_path: Path) -> None:
        """A bare-name collision renamed by `_reserve()` is reported under the declared name too.

        Cross-kind and in one layer: two declarations of one name in one kind are one
        element or none, and an implementation and an application type of one name keep it both.
        """
        source = tmp_path / "collision_and_illegal.arxml"
        source.write_text(
            TWO_GROUPS_ARXML.replace(_GROUP_A_BASE_TYPE, _APP_PRIMITIVE_OF_THE_CONTESTED_NAME, 1)
            .replace("uint8B_impl", "My Type_impl")
            .replace(_GROUP_B_BASE_TYPE, _APP_RECORD_OF_THE_CONTESTED_NAME, 1),
            encoding="utf-8",
        )
        project = scaffold_import_project(tmp_path)

        with pytest.raises(ValueError, match="not a legal AUTOSAR Identifier") as exc_info:
            run_import(str(source), str(project / "swcraft.yaml"))

        message = str(exc_info.value)
        declared = source.read_text(encoding="utf-8")
        quoted = set(re.findall(r"data type '([^']+)'", message))
        assert quoted == {"My Type", "My Type_impl"}, message
        assert all(f"<SHORT-NAME>{name}</SHORT-NAME>" in declared for name in quoted), message
        assert "renamed to 'My Type_app'" in message, message

    def test_a_conforming_export_is_unaffected(self, tmp_path: Path) -> None:
        """The control: the committed fixtures all conform, so the refusal fires only on malformed input."""
        project = scaffold_import_project(tmp_path)

        report = run_import(str(FIXTURES_DIR / "minimal_swc.arxml"), str(project / "swcraft.yaml"))

        assert report.written_paths

    def test_a_name_only_a_generated_form_overflows_is_reported_not_silently_shipped(self, tmp_path: Path) -> None:
        """A legal name whose generated form overflows is imported and reported by `check-model`.

        Shortening would rename a declared element; the constraint is SWCraft's, not the standard's.
        """
        model_root, _report = self._long_stub_import(tmp_path)

        issues = check_cross_layer_consistency(model_root=str(model_root)).issues

        assert [issue for issue in issues if INTERNAL_BEHAVIOR_SUFFIX in issue], issues

    def test_the_residual_never_reaches_arxml(self, tmp_path: Path) -> None:
        """The writer refuses the same name before any output file exists, so nothing invalid is written as ARXML."""
        model_root, _report = self._long_stub_import(tmp_path)
        output = tmp_path / "residual.arxml"

        with pytest.raises(ValueError, match="Non-conforming SHORT-NAME"):
            generate_arxml(str(model_root), str(output))

        assert not output.exists(), "a refused generation must leave no partial output"


class TestTheFixturesSameNamePairIsNotRenamed:
    def test_the_report_has_no_rename_section(self, tmp_path: Path) -> None:
        """An application and an implementation type of one name are two name spaces, so neither is renamed."""
        project = scaffold_import_project(tmp_path)

        report = run_import(str(FIXTURES_DIR / "data_types.arxml"), str(project / "swcraft.yaml"))

        rendered = report.render()
        assert "Type/prototype/reserved-name renames:" not in rendered
        assert "uint16_impl -> uint16_impl_app" not in rendered
        assert "DoorStateEnum_app" not in rendered
        data_types_dir = model_root_of(project) / "data_types"
        assert (data_types_dir / "application" / "DoorStateEnum.yaml").is_file()
        assert (data_types_dir / "implementation" / "DoorStateEnum.yaml").is_file()

    def test_a_dry_run_reports_no_rename_and_writes_nothing(self, tmp_path: Path) -> None:
        """The pass precedes the write, so its decision -- no rename -- is the one a dry run shows."""
        project = scaffold_import_project(tmp_path)

        report = run_import(str(FIXTURES_DIR / "data_types.arxml"), str(project / "swcraft.yaml"), dry_run=True)

        assert report.rename_lines == []
        assert report.written_paths == []
        assert _written_element_files(model_root_of(project)) == SCAFFOLDED_ELEMENT_FILES


# A case-only pair of names: two elements, two files, the plain name to the
# element whose source path sorts first


def _case_pair_package(package: str, type_name: str, interface: str, component: str) -> str:
    """One package of :data:`CASE_PAIR_ARXML`: a base type, an implementation type, an interface and a component.

    The data element is typed by the implementation type: no AUTOSAR release admits
    a ``SW-BASE-TYPE`` for a data prototype.
    """
    return f"""\
        <AR-PACKAGE>
          <SHORT-NAME>{package}</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Types</SHORT-NAME>
              <ELEMENTS>
                <SW-BASE-TYPE>
                  <SHORT-NAME>{type_name}_Base</SHORT-NAME>
                  <CATEGORY>FIXED_LENGTH</CATEGORY>
                  <BASE-TYPE-SIZE>32</BASE-TYPE-SIZE>
                  <BASE-TYPE-ENCODING>IEEE754</BASE-TYPE-ENCODING>
                  <NATIVE-DECLARATION>float</NATIVE-DECLARATION>
                </SW-BASE-TYPE>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>{type_name}</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/{package}/Types/{type_name}_Base</BASE-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Interfaces</SHORT-NAME>
              <ELEMENTS>
                <SENDER-RECEIVER-INTERFACE>
                  <SHORT-NAME>{interface}</SHORT-NAME>
                  <IS-SERVICE>false</IS-SERVICE>
                  <DATA-ELEMENTS>
                    <VARIABLE-DATA-PROTOTYPE>
                      <SHORT-NAME>value</SHORT-NAME>
                      <TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/{package}/Types/{type_name}</TYPE-TREF>
                    </VARIABLE-DATA-PROTOTYPE>
                  </DATA-ELEMENTS>
                </SENDER-RECEIVER-INTERFACE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Components</SHORT-NAME>
              <ELEMENTS>
                <APPLICATION-SW-COMPONENT-TYPE>
                  <SHORT-NAME>{component}</SHORT-NAME>
                  <PORTS>
                    <P-PORT-PROTOTYPE>
                      <SHORT-NAME>pOut</SHORT-NAME>
                      <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/{package}/Interfaces/{interface}</PROVIDED-INTERFACE-TREF>
                    </P-PORT-PROTOTYPE>
                  </PORTS>
                  <INTERNAL-BEHAVIORS>
                    <SWC-INTERNAL-BEHAVIOR>
                      <SHORT-NAME>{component}_InternalBehavior</SHORT-NAME>
                      <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                      <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                    </SWC-INTERNAL-BEHAVIOR>
                  </INTERNAL-BEHAVIORS>
                </APPLICATION-SW-COMPONENT-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
"""


#: Three case-only pairs (a data type, an interface, a component) laid out so that
#: **only** an order by full source path gives ``float32`` the plain file name:
#: document order and name order would both pick ``Float32``. Both components sit in
#: a package named ``Components``, so they share one group directory and collide.
CASE_PAIR_ARXML = f"""\
<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
{_case_pair_package("Zeta", "Float32", "ISpeed", "Sensor")}{_case_pair_package("Alpha", "float32", "ispeed", "sensor")}      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: What the pair is written as: model-root-relative file -> the identity it declares.
CASE_PAIR_TREE = {
    "data_types/implementation/float32.yaml": "float32",
    "data_types/implementation/Float32~1.yaml": "Float32",
    "data_types/base/float32_Base.yaml": "float32_Base",
    "data_types/base/Float32_Base~1.yaml": "Float32_Base",
    "interfaces/ispeed.yaml": "ispeed",
    "interfaces/ISpeed~1.yaml": "ISpeed",
    "swc/Components/sensor.yaml": "sensor",
    "swc/Components/Sensor~1.yaml": "Sensor",
}


class TestACaseOnlyPairIsWrittenToTwoFiles:
    """``float32`` beside ``Float32`` is two legal AUTOSAR elements; the import writes both.

    The second gets the nearest free ``~1`` file; the ``name:`` inside, every reference
    and the counts are untouched. Asserted on every host: occupancy is SWCraft's own
    case-insensitive comparison, never the filesystem's answer.
    """

    def _import(self, tmp_path: Path, **kwargs) -> tuple[Path, object]:
        project = scaffold_import_project(tmp_path, name=kwargs.pop("name", "proj"))
        source = write_source_file(tmp_path, "case_pair.arxml", CASE_PAIR_ARXML)
        return project, run_import(str(source), str(project / "swcraft.yaml"), **kwargs)

    def test_each_pair_is_two_files_and_the_first_source_path_takes_the_plain_name(self, tmp_path: Path) -> None:
        project, report = self._import(tmp_path)

        # Four data types: each package's implementation type and its base type.
        assert (report.imported_data_types, report.imported_interfaces, report.imported_swcs) == (4, 2, 2)
        assert declared_tree(model_root_of(project), CASE_PAIR_TREE) == CASE_PAIR_TREE

    def test_the_written_model_reads_back_both_elements_and_check_model_is_clean(self, tmp_path: Path) -> None:
        project, _report = self._import(tmp_path)
        model_root = model_root_of(project)

        assert _imported_types(model_root) == {"float32", "Float32", "float32_Base", "Float32_Base"}
        assert {interface.name for interface in read_interfaces(str(model_root))} == {"ispeed", "ISpeed"}
        assert {swc.name for swc in read_swc_model(str(model_root))} == {"sensor", "Sensor"}
        # Each port still names its own interface -- the reference follows the name, never the file.
        assert {(swc.name, swc.ports[0].interface) for swc in read_swc_model(str(model_root))} == {
            ("sensor", "ispeed"),
            ("Sensor", "ISpeed"),
        }
        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues

    def test_the_report_carries_one_line_per_suffix_naming_both_files(self, tmp_path: Path) -> None:
        _project, report = self._import(tmp_path)

        assert report.file_suffix_lines == [
            "Float32 (/Acme/Zeta/Types/Float32) written as data_types/implementation/Float32~1.yaml -- its plain "
            "file name data_types/implementation/Float32.yaml is already taken, compared case-insensitively; the name and its "
            "references are unchanged",
            "Float32_Base (/Acme/Zeta/Types/Float32_Base) written as data_types/base/Float32_Base~1.yaml -- its "
            "plain file name data_types/base/Float32_Base.yaml is already taken, compared case-insensitively; the "
            "name and its references are unchanged",
            "ISpeed (/Acme/Zeta/Interfaces/ISpeed) written as interfaces/ISpeed~1.yaml -- its plain file name "
            "interfaces/ISpeed.yaml is already taken, compared case-insensitively; the name and its "
            "references are unchanged",
            "Sensor (/Acme/Zeta/Components/Sensor) written as swc/Components/Sensor~1.yaml -- its plain file "
            "name swc/Components/Sensor.yaml is already taken, compared case-insensitively; the name and its "
            "references are unchanged",
        ]
        rendered = report.render()
        header = (
            "Files suffixed for a case-insensitive collision (4; the element names and every reference are unchanged):"
        )
        assert rendered.count(header) == 1, rendered
        for line in report.file_suffix_lines:
            assert f"  - {line}" in rendered

    def test_an_import_that_takes_no_suffix_renders_no_such_section(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)

        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert report.file_suffix_lines == []
        assert "Files suffixed" not in report.render()
        # The base type declares a NATIVE-DECLARATION, so that section stays empty too.
        assert report.native_declaration_missing_lines == []
        assert "Base types written without a native declaration" not in report.render()

    def test_a_dry_run_lists_the_suffixes_the_import_takes_and_writes_nothing(self, tmp_path: Path) -> None:
        """A dry run lists exactly the suffix lines the real import reports, and writes nothing."""
        dry_project = scaffold_import_project(tmp_path, name="dry")
        before = _written_element_files(model_root_of(dry_project))
        source = write_source_file(tmp_path, "case_pair.arxml", CASE_PAIR_ARXML)

        dry = run_import(str(source), str(dry_project / "swcraft.yaml"), dry_run=True)

        assert _written_element_files(model_root_of(dry_project)) == before
        _project, real = self._import(tmp_path)
        assert len(real.file_suffix_lines) == 4
        assert dry.file_suffix_lines == real.file_suffix_lines
        assert file_suffix_heading(4) in dry.render()

    def test_a_dry_run_over_the_stored_pair_lists_no_suffix(self, tmp_path: Path) -> None:
        """An element the layer already stores is rewritten where it is, in the preview as in the write."""
        project, _first = self._import(tmp_path)

        dry = run_import(str(tmp_path / "case_pair.arxml"), str(project / "swcraft.yaml"), dry_run=True, force=True)

        assert dry.file_suffix_lines == []

    def test_a_file_no_reader_lists_that_already_declares_the_element_is_refused_not_written_into(
        self, tmp_path: Path
    ) -> None:
        """``Float32.YAML`` declares ``Float32`` and matches no ``*.yaml`` glob: the import refuses it.

        Writing there would lose the element from the model while the report listed it written.
        """
        model_root = tmp_path / "model"
        stray = model_root / "data_types" / "implementation" / "Float32.YAML"
        stray.parent.mkdir(parents=True)
        original = "name: Float32\nkind: base_type\nsize: 32\nencoding: IEEE754\n"
        stray.write_text(original, encoding="utf-8", newline="\n")
        suffix_lines: list[str] = []

        with pytest.raises(ValueError, match="'Float32'.*'implementation_types'"):
            imported_file_path(
                StorageAddress(model_root, "implementation_types", "Float32"),
                suffix_lines,
                source="/Acme/Types/Float32",
                stored={},
            )

        assert suffix_lines == []
        assert stray.read_text(encoding="utf-8") == original
        assert sorted(path.name for path in stray.parent.iterdir()) == ["Float32.YAML"]

    def test_an_element_already_declared_is_rewritten_in_place_and_only_a_new_one_asks_for_a_free_name(
        self, tmp_path: Path
    ) -> None:
        """``--force`` overwrites the element, found by what it declares -- never a ``~2`` beside its ``~1``.

        A second import of the pair is byte-identical and decides no file name.
        """
        project, _first = self._import(tmp_path)
        model_root = model_root_of(project)
        before = {
            path.relative_to(model_root).as_posix(): path.read_bytes()
            for path in sorted(model_root.rglob("*.yaml"), key=lambda p: p.as_posix())
        }

        second = run_import(str(tmp_path / "case_pair.arxml"), str(project / "swcraft.yaml"), force=True)

        after = {
            path.relative_to(model_root).as_posix(): path.read_bytes()
            for path in sorted(model_root.rglob("*.yaml"), key=lambda p: p.as_posix())
        }
        assert after == before
        assert second.file_suffix_lines == [], "no file name was decided: every element was already stored"

    def test_a_forced_import_keeps_the_file_another_element_holds(self, tmp_path: Path) -> None:
        """A hand-authored file under the plain name is another element's, and it survives."""
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        # The held plain name is the incoming base type `float32_Base`'s.
        held = model_element_path(model_root, "float32_Base", kind="base_type")
        held.parent.mkdir(parents=True, exist_ok=True)
        held.write_text(
            yaml.safe_dump({"name": "Other", "kind": "base_type", "size": 8, "encoding": "NONE"}, sort_keys=False),
            encoding="utf-8",
            newline="\n",
        )
        source = write_source_file(tmp_path, "case_pair.arxml", CASE_PAIR_ARXML)

        report = run_import(str(source), str(project / "swcraft.yaml"), force=True)

        assert declared_tree(model_root, ("data_types",)) == {
            "data_types/base/float32_Base.yaml": "Other",
            "data_types/base/float32_Base~1.yaml": "float32_Base",
            "data_types/base/Float32_Base~2.yaml": "Float32_Base",
            "data_types/implementation/float32.yaml": "float32",
            "data_types/implementation/Float32~1.yaml": "Float32",
        }
        # The export's source-path order, across both data description layers.
        assert [line.split(" (", 1)[0] for line in report.file_suffix_lines] == [
            "float32_Base",
            "Float32",
            "Float32_Base",
            "ISpeed",
            "Sensor",
        ]


#: One package, two base types: ``Declared8`` carries a ``NATIVE-DECLARATION``;
#: ``Raw8`` carries none, which every AUTOSAR release permits (``minOccurs="0"``).
NATIVE_DECLARATION_ARXML = """\
<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Types</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Declared8</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <SW-BASE-TYPE>
              <SHORT-NAME>Raw8</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
            </SW-BASE-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""


class TestABaseTypeWithoutANativeDeclarationIsListedWrittenReportedAndRefused:
    """A ``SW-BASE-TYPE`` with no ``NATIVE-DECLARATION`` is listed, written, reported and refused.

    It is listed in the report, written without the key, reported by ``check-model`` and refused by generation;
    ``Declared8`` appears in none of these.
    """

    HEADING = "Base types written without a native declaration (check-model reports each)"

    def _import(self, tmp_path: Path) -> tuple[Path, object]:
        project = scaffold_import_project(tmp_path)
        source = write_source_file(tmp_path, "native_declaration.arxml", NATIVE_DECLARATION_ARXML)
        return project, run_import(str(source), str(project / "swcraft.yaml"))

    def test_the_report_lists_it_with_its_source_path_and_skips_nothing(self, tmp_path: Path) -> None:
        from swcraft_tools.arxml_import.report import NATIVE_DECLARATION_MISSING_HEADING

        _project, report = self._import(tmp_path)

        assert NATIVE_DECLARATION_MISSING_HEADING == self.HEADING
        assert report.native_declaration_missing_lines == ["Raw8 (/Acme/Types/Raw8)"]
        rendered = report.render()
        assert rendered.count(f"{self.HEADING}:") == 1, rendered
        section = rendered.split(f"{self.HEADING}:", 1)[1].split("\n\n", 1)[0]
        assert section.strip().splitlines() == ["- Raw8 (/Acme/Types/Raw8)"], section
        assert (report.imported_data_types, report.total_skipped) == (2, 0)
        assert "SKIPPED 0 elements" in rendered

    def test_a_dry_run_lists_it_the_same_way_and_writes_nothing(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        source = write_source_file(tmp_path, "native_declaration.arxml", NATIVE_DECLARATION_ARXML)

        report = run_import(str(source), str(project / "swcraft.yaml"), dry_run=True)

        assert report.native_declaration_missing_lines == ["Raw8 (/Acme/Types/Raw8)"]
        assert f"{self.HEADING}:\n  - Raw8 (/Acme/Types/Raw8)" in report.render()
        assert not model_element_path(model_root_of(project), "Raw8", kind="base_type").exists()

    def test_the_written_file_carries_no_native_declaration_key(self, tmp_path: Path) -> None:
        project, _report = self._import(tmp_path)
        model_root = model_root_of(project)

        raw = yaml.safe_load(model_element_path(model_root, "Raw8", kind="base_type").read_text(encoding="utf-8"))
        declared = yaml.safe_load(
            model_element_path(model_root, "Declared8", kind="base_type").read_text(encoding="utf-8")
        )

        assert "native_declaration" not in raw, raw
        assert declared["native_declaration"] == "uint8"

    def test_check_model_reports_the_rule_and_generation_refuses(self, tmp_path: Path) -> None:
        project, _report = self._import(tmp_path)
        model_root = model_root_of(project)

        records = check_cross_layer_consistency(model_root=str(model_root)).records
        assert [(record.rule, record.subjects[0].element) for record in records] == [
            ("data-type.base-type-native-declaration-missing", "Raw8")
        ], records
        output = tmp_path / "out.arxml"
        with pytest.raises(ValueError, match=r"Base type\(s\) \['Raw8'\]"):
            generate_arxml(str(model_root), str(output))
        assert not output.exists()

    def test_a_blank_native_declaration_is_carried_as_written_and_listed(self, tmp_path: Path) -> None:
        """A present but blank ``NATIVE-DECLARATION`` is written as spelled, listed, and reported (the rule reads ``.strip()``)."""
        project = scaffold_import_project(tmp_path)
        blank = NATIVE_DECLARATION_ARXML.replace(
            "<BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>\n            </SW-BASE-TYPE>",
            "<BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>\n              <NATIVE-DECLARATION>   </NATIVE-DECLARATION>\n"
            "            </SW-BASE-TYPE>",
        )
        assert blank.count("<NATIVE-DECLARATION>") == 2, "precondition: Raw8 now carries a blank element"
        source = write_source_file(tmp_path, "blank_native_declaration.arxml", blank)

        report = run_import(str(source), str(project / "swcraft.yaml"))

        assert report.native_declaration_missing_lines == ["Raw8 (/Acme/Types/Raw8)"]
        written = yaml.safe_load(
            (model_element_path(model_root_of(project), "Raw8", kind="base_type")).read_text(encoding="utf-8")
        )
        assert written["native_declaration"] == "   ", written
        records = check_cross_layer_consistency(model_root=str(model_root_of(project))).records
        assert [(record.rule, record.subjects[0].element) for record in records] == [
            ("data-type.base-type-native-declaration-missing", "Raw8")
        ], records


def _hierarchy_package(
    package: str, type_name: str, interface: str, sensor: str, gauge: str, body: str, link: str
) -> str:
    """One package of :data:`CASE_PAIR_HIERARCHY_ARXML`: a provider and a consumer wired by one connector in one composition.

    The data element is typed by an implementation type: one typed by the ``SW-BASE-TYPE``
    is skipped with its interface, leaving the connector nothing to wire.
    """
    base = f"/Acme/{package}"
    return f"""\
        <AR-PACKAGE>
          <SHORT-NAME>{package}</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Types</SHORT-NAME>
              <ELEMENTS>
                <SW-BASE-TYPE>
                  <SHORT-NAME>{type_name}_Base</SHORT-NAME>
                  <CATEGORY>FIXED_LENGTH</CATEGORY>
                  <BASE-TYPE-SIZE>32</BASE-TYPE-SIZE>
                  <BASE-TYPE-ENCODING>IEEE754</BASE-TYPE-ENCODING>
                  <NATIVE-DECLARATION>float</NATIVE-DECLARATION>
                </SW-BASE-TYPE>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>{type_name}</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <BASE-TYPE-REF DEST="SW-BASE-TYPE">{base}/Types/{type_name}_Base</BASE-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Interfaces</SHORT-NAME>
              <ELEMENTS>
                <SENDER-RECEIVER-INTERFACE>
                  <SHORT-NAME>{interface}</SHORT-NAME>
                  <IS-SERVICE>false</IS-SERVICE>
                  <DATA-ELEMENTS>
                    <VARIABLE-DATA-PROTOTYPE>
                      <SHORT-NAME>value</SHORT-NAME>
                      <TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">{base}/Types/{type_name}</TYPE-TREF>
                    </VARIABLE-DATA-PROTOTYPE>
                  </DATA-ELEMENTS>
                </SENDER-RECEIVER-INTERFACE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Components</SHORT-NAME>
              <ELEMENTS>
                <APPLICATION-SW-COMPONENT-TYPE>
                  <SHORT-NAME>{sensor}</SHORT-NAME>
                  <PORTS>
                    <P-PORT-PROTOTYPE>
                      <SHORT-NAME>pOut</SHORT-NAME>
                      <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">{base}/Interfaces/{interface}</PROVIDED-INTERFACE-TREF>
                    </P-PORT-PROTOTYPE>
                  </PORTS>
                  <INTERNAL-BEHAVIORS>
                    <SWC-INTERNAL-BEHAVIOR>
                      <SHORT-NAME>{sensor}_InternalBehavior</SHORT-NAME>
                      <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                      <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                    </SWC-INTERNAL-BEHAVIOR>
                  </INTERNAL-BEHAVIORS>
                </APPLICATION-SW-COMPONENT-TYPE>
                <APPLICATION-SW-COMPONENT-TYPE>
                  <SHORT-NAME>{gauge}</SHORT-NAME>
                  <PORTS>
                    <R-PORT-PROTOTYPE>
                      <SHORT-NAME>rIn</SHORT-NAME>
                      <REQUIRED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">{base}/Interfaces/{interface}</REQUIRED-INTERFACE-TREF>
                    </R-PORT-PROTOTYPE>
                  </PORTS>
                  <INTERNAL-BEHAVIORS>
                    <SWC-INTERNAL-BEHAVIOR>
                      <SHORT-NAME>{gauge}_InternalBehavior</SHORT-NAME>
                      <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                      <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                    </SWC-INTERNAL-BEHAVIOR>
                  </INTERNAL-BEHAVIORS>
                </APPLICATION-SW-COMPONENT-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Compositions</SHORT-NAME>
              <ELEMENTS>
                <COMPOSITION-SW-COMPONENT-TYPE>
                  <SHORT-NAME>{body}</SHORT-NAME>
                  <COMPONENTS>
                    <SW-COMPONENT-PROTOTYPE>
                      <SHORT-NAME>provider</SHORT-NAME>
                      <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">{base}/Components/{sensor}</TYPE-TREF>
                    </SW-COMPONENT-PROTOTYPE>
                    <SW-COMPONENT-PROTOTYPE>
                      <SHORT-NAME>consumer</SHORT-NAME>
                      <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">{base}/Components/{gauge}</TYPE-TREF>
                    </SW-COMPONENT-PROTOTYPE>
                  </COMPONENTS>
                  <CONNECTORS>
                    <ASSEMBLY-SW-CONNECTOR>
                      <SHORT-NAME>{link}</SHORT-NAME>
                      <PROVIDER-IREF>
                        <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">{base}/Compositions/{body}/provider</CONTEXT-COMPONENT-REF>
                        <TARGET-P-PORT-REF DEST="P-PORT-PROTOTYPE">{base}/Components/{sensor}/pOut</TARGET-P-PORT-REF>
                      </PROVIDER-IREF>
                      <REQUESTER-IREF>
                        <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">{base}/Compositions/{body}/consumer</CONTEXT-COMPONENT-REF>
                        <TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">{base}/Components/{gauge}/rIn</TARGET-R-PORT-REF>
                      </REQUESTER-IREF>
                    </ASSEMBLY-SW-CONNECTOR>
                  </CONNECTORS>
                </COMPOSITION-SW-COMPONENT-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
"""


#: :data:`CASE_PAIR_ARXML`'s layout for **connectors** (``Link`` / ``link``) and
#: **compositions** (``Body`` / ``body``): each pair in a ``Zeta`` package listed
#: first and an ``Alpha`` one second, under one root ``Vehicle``. Only the full
#: source path hands the lower-case element the plain file name.
CASE_PAIR_HIERARCHY_ARXML = f"""\
<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
{_hierarchy_package("Zeta", "Float32", "ISpeed", "Sensor", "Gauge", "Body", "Link")}\
{_hierarchy_package("Alpha", "float32", "ispeed", "sensor", "gauge", "body", "link")}\
        <AR-PACKAGE>
          <SHORT-NAME>Top</SHORT-NAME>
          <ELEMENTS>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Vehicle</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>front</SHORT-NAME>
                  <TYPE-TREF DEST="COMPOSITION-SW-COMPONENT-TYPE">/Acme/Zeta/Compositions/Body</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>rear</SHORT-NAME>
                  <TYPE-TREF DEST="COMPOSITION-SW-COMPONENT-TYPE">/Acme/Alpha/Compositions/body</TYPE-TREF>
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

#: The two hierarchy layers as the pair is written: model-root-relative file -> declared identity.
CASE_PAIR_HIERARCHY_TREE = {
    "compositions/Body~1.yaml": "Body",
    "compositions/Vehicle.yaml": "Vehicle",
    "compositions/body.yaml": "body",
    "connectors/Link~1.yaml": "Link",
    "connectors/link.yaml": "link",
}

#: A composition the reserved-name pass renames to ``B_Implementation_app`` (the
#: writer generates ``B_Implementation`` for component ``B``, declared in the same
#: package) after the mapper recorded its source path under the old name.
RENAMED_COMPOSITION_ARXML = """\
<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Components</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>B</SHORT-NAME>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>B_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>B_Implementation</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>b</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/Components/B</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>Compositions</SHORT-NAME>
          <ELEMENTS>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Top</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>inner</SHORT-NAME>
                  <TYPE-TREF DEST="COMPOSITION-SW-COMPONENT-TYPE">/Acme/Components/B_Implementation</TYPE-TREF>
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


class TestTheHierarchyLayersAreWrittenInSourcePathOrder:
    """Connectors and compositions take the plain file name by full source path, like the other layers.

    A composition is looked up through the reserved-name rename map, which renames after the paths were recorded.
    """

    def test_a_case_only_connector_pair_and_composition_pair_give_the_lower_source_path_the_plain_name(
        self, tmp_path: Path
    ) -> None:
        project = scaffold_import_project(tmp_path)
        source = write_source_file(tmp_path, "case_pair_hierarchy.arxml", CASE_PAIR_HIERARCHY_ARXML)

        dry = run_import(str(source), str(project / "swcraft.yaml"), dry_run=True)
        report = run_import(str(source), str(project / "swcraft.yaml"))

        assert (report.imported_connectors, report.imported_compositions) == (2, 3)
        assert declared_tree(model_root_of(project), CASE_PAIR_HIERARCHY_TREE) == CASE_PAIR_HIERARCHY_TREE
        suffixed = [line.split(" written as ", 1)[1].split(" -- ", 1)[0] for line in report.file_suffix_lines]
        assert {"connectors/Link~1.yaml", "compositions/Body~1.yaml"} <= set(suffixed)
        assert dry.file_suffix_lines == report.file_suffix_lines

    def test_a_composition_the_reserved_name_pass_renames_is_found_by_its_source_name_and_written(
        self, tmp_path: Path
    ) -> None:
        project = scaffold_import_project(tmp_path)
        source = write_source_file(tmp_path, "renamed_composition.arxml", RENAMED_COMPOSITION_ARXML)

        dry = run_import(str(source), str(project / "swcraft.yaml"), dry_run=True)
        report = run_import(str(source), str(project / "swcraft.yaml"))

        assert declared_tree(model_root_of(project), ("compositions",)) == {
            "compositions/B_Implementation_app.yaml": "B_Implementation_app",
            "compositions/Top.yaml": "Top",
        }
        assert any("B_Implementation_app" in line for line in report.rename_lines), report.rename_lines
        assert dry.file_suffix_lines == report.file_suffix_lines == []


def _imported_types(model_root: Path) -> set[str]:
    """The names in the three data description layers."""
    return {
        data_type.name
        for data_type in [
            *read_layer(str(model_root), "base_types"),
            *read_layer(str(model_root), "application_types"),
            *read_data_types(str(model_root)),
        ]
    }


# ---------------------------------------------------------------------------
# A component and a composition of one name: the reserved-name pass keeps the layers apart
# ---------------------------------------------------------------------------


def _component(name: str, path: str) -> ImportedSwc:
    return ImportedSwc(swc=SWComponent(name=name, type="application"), group="Components", path=path)


def _root_over(members: list[CompositionMember]) -> Composition:
    return Composition(name="Root", title="Root", root=True, members=members)


def _reconciled(swcs: list[ImportedSwc], compositions: list[Composition], paths: dict[str, str]):
    """``reconcile_reserved_names`` over *swcs* and *compositions*, each composition declared at ``paths[name]``."""
    registry = PathRegistry()
    registry.composition_source_paths.update(paths)
    connectors = [
        Connector(
            name="Wire",
            **{"from": ConnectorEndpoint(swc="B_Implementation", port="pOut")},
            to=ConnectorEndpoint(composition="B_Implementation", port="rIn"),
            composition="B_Implementation",
        )
    ]
    return registry, reconcile_reserved_names([], [], swcs, connectors, compositions, registry, [])


class TestTheReservedNamePassKeepsAComponentAndACompositionApart:
    """A rename of one of a component and a composition of one name never moves the other or its references."""

    _MEMBERS = [
        CompositionMember(name="c", type="B_Implementation"),
        CompositionMember(name="k", composition="B_Implementation"),
    ]

    def test_a_component_rename_leaves_the_composition_of_another_package(self) -> None:
        registry, reconciled = _reconciled(
            [_component("B", "/Acme/Swcs/B"), _component("B_Implementation", "/Acme/Other/B_Implementation")],
            [_root_over(self._MEMBERS), Composition(name="B_Implementation", title="k")],
            {"Root": "/Acme/Top/Root", "B_Implementation": "/Acme/Comps/B_Implementation"},
        )

        assert sorted(imported.swc.name for imported in reconciled.swcs) == ["B", "B_Implementation_app"]
        assert sorted(c.name for c in reconciled.compositions) == ["B_Implementation", "Root"]
        root = next(c for c in reconciled.compositions if c.root)
        assert [(m.type, m.composition) for m in root.members] == [
            ("B_Implementation_app", None),
            (None, "B_Implementation"),
        ]
        (wire,) = reconciled.connectors
        assert (wire.from_.swc, wire.to.composition, wire.composition) == (
            "B_Implementation_app",
            "B_Implementation",
            "B_Implementation",
        )
        assert reconciled.swc_source_names == {"B_Implementation_app": "B_Implementation"}
        assert reconciled.composition_source_names == {}
        assert [(record.layer, record.name) for record in registry.rename_records] == [("swc", "B_Implementation_app")]

    def test_a_composition_of_the_components_package_is_renamed_on_its_own_layer(self) -> None:
        """Both of the pair are reserved: each takes its own replacement, and each reference follows its layer."""
        registry, reconciled = _reconciled(
            [_component("B", "/Acme/Swcs/B"), _component("B_Implementation", "/Acme/Other/B_Implementation")],
            [_root_over(self._MEMBERS), Composition(name="B_Implementation", title="k")],
            {"Root": "/Acme/Top/Root", "B_Implementation": "/Acme/Swcs/B_Implementation"},
        )

        assert sorted(c.name for c in reconciled.compositions) == ["B_Implementation_2_app", "Root"]
        root = next(c for c in reconciled.compositions if c.root)
        assert [(m.type, m.composition) for m in root.members] == [
            ("B_Implementation_app", None),
            (None, "B_Implementation_2_app"),
        ]
        (wire,) = reconciled.connectors
        assert (wire.from_.swc, wire.to.composition, wire.composition) == (
            "B_Implementation_app",
            "B_Implementation_2_app",
            "B_Implementation_2_app",
        )
        assert reconciled.composition_source_names == {"B_Implementation_2_app": "B_Implementation"}
        assert [(record.layer, record.name) for record in registry.rename_records] == [
            ("swc", "B_Implementation_app"),
            ("compositions", "B_Implementation_2_app"),
        ]


def _behaving_component_xml(name: str) -> str:
    return (
        f"<APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>{name}</SHORT-NAME><INTERNAL-BEHAVIORS><SWC-INTERNAL-BEHAVIOR>"
        f"<SHORT-NAME>{name}_InternalBehavior</SHORT-NAME>"
        "<HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>"
        "<SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>"
        "</SWC-INTERNAL-BEHAVIOR></INTERNAL-BEHAVIORS></APPLICATION-SW-COMPONENT-TYPE>"
    )


def _one_name_export(packages: dict[str, list[str]]) -> str:
    body = "".join(
        f"<AR-PACKAGE><SHORT-NAME>{name}</SHORT-NAME><ELEMENTS>{''.join(elements)}</ELEMENTS></AR-PACKAGE>"
        for name, elements in packages.items()
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<AUTOSAR xmlns="http://autosar.org/schema/r4.0" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-3-0.xsd">'
        f"<AR-PACKAGES>{body}</AR-PACKAGES></AUTOSAR>"
    )


_ROOT_COMPOSITION = (
    "<COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>Top</SHORT-NAME><COMPONENTS><SW-COMPONENT-PROTOTYPE>"
    '<SHORT-NAME>inner</SHORT-NAME><TYPE-TREF DEST="COMPOSITION-SW-COMPONENT-TYPE">/Swcs/A_Implementation</TYPE-TREF>'
    "</SW-COMPONENT-PROTOTYPE></COMPONENTS></COMPOSITION-SW-COMPONENT-TYPE>"
)
_DERIVED_COMPOSITION = (
    "<COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>A_Implementation</SHORT-NAME></COMPOSITION-SW-COMPONENT-TYPE>"
)


class TestACompositionNamedLikeAGeneratedFormOfItsOwnPackageIsRenamed:
    """In one source package nothing can be placed, so the composition is renamed, its line in the written report."""

    @pytest.mark.parametrize(
        ("other", "replacement"),
        [
            ([], "A_Implementation_app"),
            ([_behaving_component_xml("A_Implementation")], "A_Implementation_2_app"),
            ([_behaving_component_xml("A_Implementation_app")], "A_Implementation_2_app"),
        ],
        ids=["alone", "a-component-of-the-old-spelling", "a-component-of-the-new-spelling"],
    )
    def test_the_rename_line_is_in_the_written_report(self, tmp_path: Path, other: list[str], replacement: str) -> None:
        project = scaffold_import_project(tmp_path)
        source = write_source_file(
            tmp_path,
            "one_package.arxml",
            _one_name_export(
                {
                    "Swcs": [_behaving_component_xml("A"), _DERIVED_COMPOSITION],
                    "Others": other,
                    "Top": [_ROOT_COMPOSITION],
                }
            ),
        )

        report = run_import(str(source), str(project / "swcraft.yaml"))

        compositions = {c.name: c for c in read_compositions(str(model_root_of(project)))}
        assert sorted(compositions) == sorted([replacement, "Top"])
        assert [m.composition for m in compositions["Top"].members] == [replacement]
        assert (
            f"A_Implementation -> {replacement} (collides with the SWC-IMPLEMENTATION auto-generated for 'A')"
            in report.rename_lines
        )
        assert report.package_placement_lines == []
