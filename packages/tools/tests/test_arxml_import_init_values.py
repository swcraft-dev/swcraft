"""Init values reach the written YAML (``type_mapping.py``)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from engine_model import commit_on_scaffold, create, engine_twin
from fixed_uuids import uuid_lines_closing_their_blocks, without_uuid_lines, without_uuids
from model_import_support import (
    COMPOSITION_NESTED,
    FIXTURES_DIR,
    model_root_of,
    scaffold_import_project,
)
from swcraft_tools.arxml_import import run_import
from swcraft_tools.schema import CSInterface, SRInterface
from swcraft_tools.validator import check_cross_layer_consistency
from swcraft_tools.writer.elements import element_to_dict
from swcraft_tools.yaml_load import load_yaml_document

INIT_VALUES = FIXTURES_DIR / "init_values.arxml"


def _committed_interfaces(tmp_path: Path, *interfaces: SRInterface | CSInterface) -> Path:
    """Commit *interfaces* through the editing engine over ``Counter_impl`` and ``uint8``; return the model root."""
    base = {"name": "uint8_base", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8"}
    types = [
        create("implementation_types", name, {"name": name, "kind": "value_type", "base": "uint8_base"})
        for name in ("Counter_impl", "uint8")
    ]
    documents = [create("interfaces", interface.name, element_to_dict(interface)) for interface in interfaces]
    return commit_on_scaffold(tmp_path / "model", create("base_types", "uint8_base", base), *types, *documents)


def _imported_dump_of_the_stored(model_root: Path, interface: SRInterface | CSInterface) -> tuple[str, str]:
    """The import dump of *interface* as the engine stored it, minted UUIDs included, and the stored text."""
    written = (model_root / "interfaces" / f"{interface.name}.yaml").read_text(encoding="utf-8")
    stored = type(interface).model_validate(load_yaml_document(written))
    assert without_uuids(stored) == interface, interface.name
    return yaml.safe_dump(element_to_dict(stored), default_flow_style=False, sort_keys=False), written


# The init value in the WRITTEN YAML
#
# Asserted on the file's bytes: a value that maps and never reaches a key of the written
# file is lost with a valid model object left.


class TestInitValuesReachTheWrittenYaml:
    def _imported(self, tmp_path: Path) -> Path:
        project = scaffold_import_project(tmp_path, name="imported")
        run_import(str(INIT_VALUES), str(project / "swcraft.yaml"))
        return model_root_of(project) / "interfaces"

    def test_the_scalar_shapes_land_in_the_file_with_hex_normalized(self, tmp_path: Path) -> None:
        """Every scalar init shape lands in the written file, with hexadecimal made decimal.

        NUMERICAL-VALUE-SPECIFICATION is the form `[constr_1385]` asks of an
        implementation-typed prototype's own value, APPLICATION-VALUE-SPECIFICATION the
        form `[constr_1221]` asks of an application-typed one. `Counter` is the
        implementation member of a kept same-name pair, so no `Counter_impl` is minted.
        """
        text = (self._imported(tmp_path) / "IScalars.yaml").read_text(encoding="utf-8")
        # The interface and its six data elements, each with its `uuid` last.
        assert uuid_lines_closing_their_blocks(text) == 7
        written = without_uuid_lines(text)
        assert written == (
            "name: IScalars\n"
            "kind: sender_receiver\n"
            "data_elements:\n"
            "- name: counter\n"
            "  implementation_type: Counter\n"
            "  init: 255\n"
            "- name: level\n"
            "  implementation_type: Level\n"
            "  init: 7\n"
            "- name: gear\n"
            "  application_type: Gear\n"
            "  init: DRIVE\n"
            "- name: speed\n"
            "  application_type: Speed\n"
            "  init: 30\n"
            "- name: mode\n"
            "  implementation_type: Mode\n"
            "  init: 'ON'\n"
            "- name: uninitialized\n"
            "  implementation_type: Counter\n"
        )

    def test_the_composite_shapes_land_in_the_file(self, tmp_path: Path) -> None:
        """Array, record and array-of-record init values land in the file, positional throughout."""
        text = (self._imported(tmp_path) / "IComposites.yaml").read_text(encoding="utf-8")
        # The interface and each of its data elements, each with its `uuid` last.
        assert uuid_lines_closing_their_blocks(text) == 1 + len(load_yaml_document(text)["data_elements"])
        written = without_uuid_lines(text)
        assert written == (
            "name: IComposites\n"
            "kind: sender_receiver\n"
            "data_elements:\n"
            "- name: triple\n"
            "  application_type: Triple\n"
            "  init:\n"
            "  - 0\n"
            "  - 1\n"
            "  - 16\n"
            "- name: point\n"
            "  application_type: Point\n"
            "  init:\n"
            "    x: 5\n"
            "    y: 10\n"
            "- name: pairs\n"
            "  application_type: PointPair\n"
            "  init:\n"
            "  - x: 1\n"
            "    y: 2\n"
            "  - x: 3\n"
            "    y: 4\n"
        )

    @pytest.mark.parametrize("interface", ["IScalars", "IComposites"])
    def test_the_written_interface_is_the_engine_s_file(self, tmp_path: Path, interface: str) -> None:
        """The import and the editing engine write the same bytes for one interface; each builds its own dict."""
        imported_root = self._imported(tmp_path).parent
        storage_name = f"interfaces/{interface}.yaml"

        engine_root = engine_twin(imported_root, tmp_path / "engine" / "model")

        assert (imported_root / storage_name).read_bytes() == (engine_root / storage_name).read_bytes()

    def test_a_described_member_is_byte_identical_through_the_import_dump_and_the_engine(self, tmp_path: Path) -> None:
        """The same pair, over a described data element, operation and argument."""
        elements = [
            {"name": "counter", "implementation_type": "Counter_impl", "init": 255, "description": "Counts the ticks."},
            {"name": "uninitialized", "implementation_type": "Counter_impl"},
        ]
        operations = [
            {
                "name": "Read",
                "arguments": [
                    {
                        "name": "value",
                        "direction": "out",
                        "implementation_type": "uint8",
                        "description": "The value read.",
                    },
                    {"name": "raw", "direction": "out", "implementation_type": "uint8"},
                ],
                "description": "Reads the value.",
            },
            {"name": "Reset", "arguments": []},
        ]
        pairs = (
            (SRInterface(name="IDescribed", kind="sender_receiver", data_elements=elements), 1),
            (CSInterface(name="IDescribedCs", kind="client_server", operations=operations), 2),
        )
        model_root = _committed_interfaces(tmp_path, *(interface for interface, _ in pairs))

        for interface, described in pairs:
            imported, written = _imported_dump_of_the_stored(model_root, interface)
            assert imported == written, interface.name
            assert written.count("description:") == described, written

    def test_the_behavioural_values_are_byte_identical_through_the_import_dump_and_the_engine(
        self, tmp_path: Path
    ) -> None:
        """The same pair, over `sw_impl_policy`, `sw_calibration_access` and a service interface of either kind.

        Each is written last and only when set.
        """
        elements = [
            {
                "name": "queued",
                "implementation_type": "Counter_impl",
                "description": "Queued at the receiver.",
                "sw_impl_policy": "queued",
                "sw_calibration_access": "not_accessible",
            },
            {"name": "measured", "implementation_type": "Counter_impl", "sw_calibration_access": "read_only"},
            {"name": "plain", "implementation_type": "Counter_impl"},
        ]
        pairs = (
            SRInterface(name="IBehaviour", kind="sender_receiver", data_elements=elements, is_service=True),
            CSInterface(
                name="IBehaviourCs",
                kind="client_server",
                operations=[{"name": "Reset", "arguments": []}],
                is_service=True,
            ),
            SRInterface(
                name="IPlain",
                kind="sender_receiver",
                data_elements=[{"name": "plain", "implementation_type": "Counter_impl"}],
            ),
        )
        model_root = _committed_interfaces(tmp_path, *pairs)

        for interface in pairs:
            imported, written = _imported_dump_of_the_stored(model_root, interface)
            assert imported == written, interface.name
        behaviour = load_yaml_document((model_root / "interfaces" / "IBehaviour.yaml").read_text(encoding="utf-8"))
        assert list(behaviour) == ["name", "kind", "data_elements", "is_service", "uuid"]
        behaviour = without_uuids(behaviour)
        assert list(behaviour["data_elements"][0]) == [
            "name",
            "implementation_type",
            "description",
            "sw_impl_policy",
            "sw_calibration_access",
        ]
        assert behaviour["data_elements"][1] == {
            "name": "measured",
            "implementation_type": "Counter_impl",
            "sw_calibration_access": "read_only",
        }
        assert behaviour["data_elements"][2] == {"name": "plain", "implementation_type": "Counter_impl"}
        plain = (model_root / "interfaces" / "IPlain.yaml").read_text(encoding="utf-8")
        assert "is_service" not in plain and "sw_" not in plain

    def test_a_data_elements_asil_reaches_the_written_yaml(self) -> None:
        """A data element's ASIL reaches the serializer's document.

        Unit path only: the writer puts no safety level into ARXML, so no import carries one.
        """
        from swcraft_tools.schema import DataElement

        rated = element_to_dict(DataElement(name="rated", implementation_type="uint8", asil="D", init=7))
        unrated = element_to_dict(DataElement(name="unrated", implementation_type="uint8"))

        assert rated == {"name": "rated", "implementation_type": "uint8", "init": 7, "asil": "D"}
        assert "asil" not in unrated

    def test_the_imported_project_passes_check_model(self, tmp_path: Path) -> None:
        """The values conform to their declared types, so no `rule:interface.init-*` rule reports."""
        project = scaffold_import_project(tmp_path, name="imported")
        run_import(str(INIT_VALUES), str(project / "swcraft.yaml"))
        result = check_cross_layer_consistency(str(model_root_of(project)))
        assert [record.message for record in result.records if record.rule.startswith("interface.init-")] == []
        assert result.consistent, result.issues

    def test_the_hexadecimal_rewrite_is_a_report_line_and_not_a_silence(self, tmp_path: Path) -> None:
        """Each hexadecimal spelling made decimal in the YAML gets one report line per element."""
        project = scaffold_import_project(tmp_path, name="imported")
        report = run_import(str(INIT_VALUES), str(project / "swcraft.yaml"))

        assert sorted(report.init_radix_lines) == [
            "/Acme/Chassis/Interfaces/IComposites/point: init read from 0x0a, written decimal",
            "/Acme/Chassis/Interfaces/IComposites/triple: init read from 0x10, written decimal",
            "/Acme/Chassis/Interfaces/IScalars/counter: init read from 0xff, written decimal",
        ]

    def test_the_rendered_report_carries_the_radix_section(self, tmp_path: Path) -> None:
        """The line reaches `render()`, the renderer the CLI prints, not only the dataclass."""
        project = scaffold_import_project(tmp_path, name="imported")
        rendered = run_import(str(INIT_VALUES), str(project / "swcraft.yaml")).render()

        assert "Init values re-spelled from hexadecimal, octal or binary to decimal (3;" in rendered
        assert "  - /Acme/Chassis/Interfaces/IScalars/counter: init read from 0xff, written decimal" in rendered

    def test_an_import_with_no_hexadecimal_value_renders_no_such_section(self, tmp_path: Path) -> None:
        """No hexadecimal value, no section: an empty heading would claim a loss that did not happen."""
        project = scaffold_import_project(tmp_path, name="plain")
        rendered = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml")).render()

        assert "Init values re-spelled" not in rendered

    def _one_port_source(self, tmp_path: Path) -> Path:
        """`init_values.arxml` with the `rComposites` R-PORT removed, so a selection can drop an init interface."""
        source_text = INIT_VALUES.read_text(encoding="utf-8")
        start = source_text.index("                    <R-PORT-PROTOTYPE>")
        end = source_text.index("</R-PORT-PROTOTYPE>\n", start) + len("</R-PORT-PROTOTYPE>\n")
        trimmed = source_text[:start] + source_text[end:]
        assert "rComposites" not in trimmed
        assert "pScalars" in trimmed

        target = tmp_path / "init_values_one_port.arxml"
        target.write_text(trimmed, encoding="utf-8", newline="\n")
        return target

    def test_a_packages_selection_reports_a_radix_line_only_for_what_it_wrote(self, tmp_path: Path) -> None:
        """Every radix line names an element in a written interface file, never one the selection dropped.

        A line is committed against the MAPPED model and the closure runs afterwards,
        so a dropped interface's line would be printed and counted.
        """
        source = self._one_port_source(tmp_path)
        project = scaffold_import_project(tmp_path, name="selected")
        model_root = model_root_of(project)

        report = run_import(str(source), str(project / "swcraft.yaml"), packages=["Components"])

        assert report.imported_interfaces == 1
        assert any("excluded: IComposites" in line for line in report.closure_lines), report.closure_lines

        written = {
            document["name"]: document
            for document in (
                yaml.safe_load(path.read_text(encoding="utf-8"))
                for path in sorted((model_root / "interfaces").glob("*.yaml"), key=lambda path: path.as_posix())
            )
        }
        assert set(written) == {"IScalars"}

        assert report.init_radix_lines, "the control: the kept interface really does carry a rewrite"
        for line in report.init_radix_lines:
            path = line.split(": init read from", 1)[0]
            interface_name, element_name = path.rsplit("/", 2)[-2:]
            assert interface_name in written, f"{line!r} names an interface in no written file"
            element = next(
                candidate for candidate in written[interface_name]["data_elements"] if candidate["name"] == element_name
            )
            value = element.get("init")
            assert isinstance(value, (int, float)) and not isinstance(value, bool), line

        assert f"({len(report.init_radix_lines)};" in report.render()

    def _calibration_port_source(self, tmp_path: Path) -> Path:
        """`init_values.arxml` with one calibration-parameter port spliced into a copy.

        A `PARAMETER-PROVIDE-COM-SPEC` carries an `INIT-VALUE` plus a `PARAMETER-REF`
        and no `DATA-ELEMENT-REF`. Nothing in the suite XSD-validates this file.
        """
        source_text = INIT_VALUES.read_text(encoding="utf-8")
        anchor = "                  </PORTS>\n"
        assert source_text.count(anchor) == 1, "the fixture's one SWC PORTS block is the splice point"
        port = (
            "                    <P-PORT-PROTOTYPE>\n"
            "                      <SHORT-NAME>pCalibration</SHORT-NAME>\n"
            "                      <PROVIDED-COM-SPECS>\n"
            "                        <PARAMETER-PROVIDE-COM-SPEC>\n"
            "                          <INIT-VALUE>\n"
            "                            <CONSTANT-REFERENCE>\n"
            '                              <CONSTANT-REF DEST="CONSTANT-SPECIFICATION">'
            "/Acme/Chassis/Constants/SR_IScalars_counter_Init</CONSTANT-REF>\n"
            "                            </CONSTANT-REFERENCE>\n"
            "                          </INIT-VALUE>\n"
            '                          <PARAMETER-REF DEST="PARAMETER-DATA-PROTOTYPE">'
            "/Acme/Chassis/Interfaces/ICalibration/gain</PARAMETER-REF>\n"
            "                        </PARAMETER-PROVIDE-COM-SPEC>\n"
            "                      </PROVIDED-COM-SPECS>\n"
            '                      <PROVIDED-INTERFACE-TREF DEST="PARAMETER-INTERFACE">'
            "/Acme/Chassis/Interfaces/ICalibration</PROVIDED-INTERFACE-TREF>\n"
            "                    </P-PORT-PROTOTYPE>\n"
        )
        target = tmp_path / "init_values_calibration.arxml"
        target.write_text(source_text.replace(anchor, port + anchor, 1), encoding="utf-8", newline="\n")
        return target

    def test_a_calibration_parameter_port_is_reported_once_as_its_port(self, tmp_path: Path) -> None:
        """A `PARAMETER-PROVIDE-COM-SPEC` is not read as a malformed sender-receiver one.

        Its port's interface is an external interface stub, so its com-spec is the
        one ``NOT_SUPPORTED`` line a stub port gets, never a "missing DATA-ELEMENT-REF".
        """
        project = scaffold_import_project(tmp_path, name="calibrated")
        report = run_import(str(self._calibration_port_source(tmp_path)), str(project / "swcraft.yaml"))

        (line,) = [line for line in report.skip_lines if "pCalibration" in line]
        assert line.startswith("PARAMETER-PROVIDE-COM-SPEC ")
        assert "port on an external interface stub not carried" in line
        assert "/Acme/Chassis/Interfaces/ICalibration" not in {record.target for record in report.unresolved_references}
        (stub,) = [
            stub for stub in report.external_interface_stubs if stub.target == "/Acme/Chassis/Interfaces/ICalibration"
        ]
        assert (stub.name, stub.dest) == ("ICalibration_ext0", "PARAMETER-INTERFACE")
        assert [referrer.path for referrer in stub.referrers] == ["/Acme/Chassis/Components/InitValueSwc/pCalibration"]
        assert [line for line in report.skip_lines if "COM-SPEC" in line] == [line]
        assert [line for line in report.skip_lines if "DATA-ELEMENT-REF" in line] == []

        # The control: the sender-receiver ports beside it are untouched, so the
        # filter drops the parameter kind and not the block.
        written = (model_root_of(project) / "interfaces" / "IScalars.yaml").read_text(encoding="utf-8")
        assert "init: 255" in written

    def test_the_import_reports_no_init_skip_for_this_fixture(self, tmp_path: Path) -> None:
        """No init skip: every element that declares an init got one, so no shape is silently refused."""
        project = scaffold_import_project(tmp_path, name="imported")
        report = run_import(str(INIT_VALUES), str(project / "swcraft.yaml"))
        assert [line for line in report.skip_lines if "VARIABLE-DATA-PROTOTYPE" in line] == []
