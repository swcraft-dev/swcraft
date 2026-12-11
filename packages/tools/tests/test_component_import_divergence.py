"""Init values in the component import's conflict comparison (``divergence.py``)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from component_import_support import (
    R4_NAMESPACE,
    SPEED_INIT,
    export_target,
    export_target_with_init,
    seed_identical_shared_definitions,
    write_source_yaml,
)
from fixed_uuids import without_uuids
from project_support import files_of, init_project
from swcraft_tools.arxml_import import ExportDecisions, map_data_types, map_interfaces
from swcraft_tools.arxml_reader import read_arxml
from swcraft_tools.component_exchange import (
    ComponentImportConflictError,
    import_component,
)
from swcraft_tools.writer.arxml_generation import (
    init_constant_name,
)


class TestATargetInitValueIsProjectedOutOfTheComparison:
    """An init the target declares is projected out when the incoming side declares none.

    An absent incoming value is no evidence (a third-party export need not carry
    values), and the shared-definition conflict admits no override, so comparing it
    would fail the import on a value nobody contradicted. The incoming side declaring
    a value is ``TestAnIncomingInitValueIsEvidenceAndNotProjectedAway``'s.
    """

    def _target_with_an_init(self, tmp_path: Path) -> tuple[Path, Path]:
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        authored = yaml.safe_load((model_root / "interfaces" / "ISpeed.yaml").read_text(encoding="utf-8"))
        authored["data_elements"][0]["init"] = 42
        write_source_yaml(model_root / "interfaces" / "ISpeed.yaml", authored)
        return project, arxml

    def test_the_interface_is_reused_and_not_reported_as_a_conflict(self, tmp_path: Path) -> None:
        project, arxml = self._target_with_an_init(tmp_path)

        report = import_component(str(arxml), str(project / "model"))

        assert report.reused_interfaces == ["ICalib", "ISpeed"]
        assert report.created_interfaces == []

    def test_the_targets_init_value_survives_the_import_untouched(self, tmp_path: Path) -> None:
        """Reuse means no write: the authored value is still there."""
        project, arxml = self._target_with_an_init(tmp_path)
        interface_file = project / "model" / "interfaces" / "ISpeed.yaml"
        before = interface_file.read_bytes()

        import_component(str(arxml), str(project / "model"))

        assert interface_file.read_bytes() == before
        assert yaml.safe_load(interface_file.read_text(encoding="utf-8"))["data_elements"][0]["init"] == 42

    def test_a_real_difference_beside_an_init_is_still_a_conflict(self, tmp_path: Path) -> None:
        """The projection blanks the init and nothing else: a real divergence still rejects."""
        project, arxml = self._target_with_an_init(tmp_path)
        model_root = project / "model"
        authored = yaml.safe_load((model_root / "interfaces" / "ISpeed.yaml").read_text(encoding="utf-8"))
        authored["data_elements"][0]["implementation_type"] = "float32"
        write_source_yaml(model_root / "interfaces" / "ISpeed.yaml", authored)
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match="ISpeed") as exc_info:
            import_component(str(arxml), str(project / "model"))

        assert any("ISpeed" in entry for entry in exc_info.value.conflicts)
        assert any("data element init values" in entry for entry in exc_info.value.conflicts)
        assert files_of(model_root) == before


# An init the INCOMING side declares: a third-party component ARXML arrives
# with a real value, and a symmetric projection would erase that evidence
# before the comparison saw it.


def _inject_element_init_value(arxml_path: Path, element_name: str, value: str) -> None:
    """Give one VARIABLE-DATA-PROTOTYPE an ``INIT-VALUE`` referring to a new ``CONSTANT-SPECIFICATION``.

    The constant lives in a package of its own under a name no SWCraft writer derives,
    which makes the file foreign. The shape is the standard's reference form
    (``INIT-VALUE/CONSTANT-REFERENCE/CONSTANT-REF`` to a ``CONSTANT-SPECIFICATION``
    holding one ``NUMERICAL-VALUE-SPECIFICATION``).
    """
    ET.register_namespace("", R4_NAMESPACE)
    tree = ET.parse(arxml_path)
    root = tree.getroot()

    def tag(name: str) -> str:
        return f"{{{R4_NAMESPACE}}}{name}"

    prototype = next(
        (
            candidate
            for candidate in root.iter(tag("VARIABLE-DATA-PROTOTYPE"))
            if (short_name := candidate.find(tag("SHORT-NAME"))) is not None and short_name.text == element_name
        ),
        None,
    )
    if prototype is None:
        raise AssertionError(f"no VARIABLE-DATA-PROTOTYPE named {element_name!r} in {arxml_path}")

    constant_path = f"/Constants/C_{element_name}_Init"
    init_value = ET.SubElement(prototype, tag("INIT-VALUE"))
    reference = ET.SubElement(ET.SubElement(init_value, tag("CONSTANT-REFERENCE")), tag("CONSTANT-REF"))
    reference.set("DEST", "CONSTANT-SPECIFICATION")
    reference.text = constant_path

    package = ET.SubElement(root.find(tag("AR-PACKAGES")), tag("AR-PACKAGE"))
    ET.SubElement(package, tag("SHORT-NAME")).text = "Constants"
    specification = ET.SubElement(ET.SubElement(package, tag("ELEMENTS")), tag("CONSTANT-SPECIFICATION"))
    ET.SubElement(specification, tag("SHORT-NAME")).text = f"C_{element_name}_Init"
    numerical = ET.SubElement(ET.SubElement(specification, tag("VALUE-SPEC")), tag("NUMERICAL-VALUE-SPECIFICATION"))
    ET.SubElement(numerical, tag("VALUE")).text = value

    tree.write(arxml_path, xml_declaration=True, encoding="UTF-8")


class TestAnIncomingInitValueIsEvidenceAndNotProjectedAway:
    """An incoming init value is evidence: the projection is asymmetric.

    An incoming ``init=None`` is the absence of evidence; an incoming value was read
    from a real ``INIT-VALUE``, and blanking it would lose it silently on the reuse
    branch, so a value the target does not match is a conflict like any other
    divergent shared definition.

    Does not reach: the port-level COM-SPEC init, the port's own value, compared on its
    ``com_specs`` entry (``test_port_init_import.py``).
    """

    def _target_and_third_party_export(
        self, tmp_path: Path, *, incoming: str, target_init: object | None
    ) -> tuple[Path, Path]:
        source_root, arxml = export_target(tmp_path)
        _inject_element_init_value(arxml, "speed", incoming)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        if target_init is not None:
            authored = yaml.safe_load((model_root / "interfaces" / "ISpeed.yaml").read_text(encoding="utf-8"))
            authored["data_elements"][0]["init"] = target_init
            write_source_yaml(model_root / "interfaces" / "ISpeed.yaml", authored)
        return project, arxml

    def test_the_reader_really_delivers_the_incoming_value(self, tmp_path: Path) -> None:
        """Premise: the injected INIT-VALUE reaches the comparison as 255, or the class passes vacuously."""
        _source_root, arxml = export_target(tmp_path)
        _inject_element_init_value(arxml, "speed", "255")

        model = read_arxml(str(arxml))
        forms: list = []
        data_types, registry, _dt_skips = map_data_types(model, elements=forms)
        interfaces, _iface_skips = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)

        speed = next(iface for iface in interfaces if iface.name == "ISpeed")
        assert [(de.name, de.init) for de in speed.data_elements] == [("speed", 255), ("pose", None)]

    def test_an_incoming_value_the_target_contradicts_is_a_conflict(self, tmp_path: Path) -> None:
        project, arxml = self._target_and_third_party_export(tmp_path, incoming="255", target_init=42)
        model_root = project / "model"
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match="ISpeed") as exc_info:
            import_component(str(arxml), str(model_root))

        assert any("'speed'" in entry and "255" in entry and "42" in entry for entry in exc_info.value.conflicts)
        assert files_of(model_root) == before

    def test_an_incoming_value_the_target_declares_nothing_for_is_a_conflict(self, tmp_path: Path) -> None:
        """The reuse branch writes nothing, so without the conflict the declared value would vanish unreported."""
        project, arxml = self._target_and_third_party_export(tmp_path, incoming="255", target_init=None)
        model_root = project / "model"
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match="ISpeed") as exc_info:
            import_component(str(arxml), str(model_root))

        assert any("'speed'" in entry and "255" in entry for entry in exc_info.value.conflicts)
        assert files_of(model_root) == before

    def test_an_incoming_value_the_target_agrees_with_is_reused(self, tmp_path: Path) -> None:
        """Agreement is not divergence: an agreeing incoming value is reused.

        The asymmetric rule must not turn every third-party init into a conflict either."""
        project, arxml = self._target_and_third_party_export(tmp_path, incoming="255", target_init=255)
        interface_file = project / "model" / "interfaces" / "ISpeed.yaml"
        before = interface_file.read_bytes()

        report = import_component(str(arxml), str(project / "model"))

        assert report.reused_interfaces == ["ICalib", "ISpeed"]
        assert report.created_interfaces == []
        assert interface_file.read_bytes() == before

    def test_an_incoming_value_lands_in_a_created_interface(self, tmp_path: Path) -> None:
        """Where the target declares no such interface the value is written rather than refused."""
        _source_root, arxml = export_target(tmp_path)
        _inject_element_init_value(arxml, "speed", "255")
        project = init_project(tmp_path / "proj")
        model_root = project / "model"

        report = import_component(str(arxml), str(model_root))

        assert "ISpeed" in report.created_interfaces
        written = without_uuids(yaml.safe_load((model_root / "interfaces" / "ISpeed.yaml").read_text(encoding="utf-8")))
        assert written["data_elements"][0] == {"name": "speed", "implementation_type": "Speed_T", "init": 255}


# SWCraft's own export declares init values: the same decisions measured end
# to end, with no hand-built XML.


class TestASwcraftExportCarriesItsInitValuesThroughTheImport:
    """What `swcraft import component` does with a value SWCraft's own export declares.

    Created writes it, an equal target reuses, a contradicting one conflicts; an
    incoming absence beside a target value is
    ``TestATargetInitValueIsProjectedOutOfTheComparison``'s.

    Does not reach: the value grammar (``test_arxml_init_writer.py``'s and
    ``test_component_export.py``'s) and any value shape but a scalar.
    """

    def test_the_export_really_declares_the_value(self, tmp_path: Path) -> None:
        """Premise: this export carries an ``INIT-VALUE`` and the plain one does not.

        A regression that stopped emitting it fails here rather than turning the class green vacuously.
        """
        _source_root, with_init = export_target_with_init(tmp_path)
        _plain_root, plain = export_target(tmp_path)

        assert init_constant_name("ISpeed", "speed") in with_init.read_text(encoding="utf-8")
        assert "INIT-VALUE" in with_init.read_text(encoding="utf-8")
        assert "INIT-VALUE" not in plain.read_text(encoding="utf-8")

    def test_an_empty_target_is_created_with_the_value_in_its_yaml(self, tmp_path: Path) -> None:
        """The created branch: with no target definition to disagree with, the declared value is written."""
        _source_root, arxml = export_target_with_init(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"

        report = import_component(str(arxml), str(model_root))

        assert "ISpeed" in report.created_interfaces
        written = without_uuids(yaml.safe_load((model_root / "interfaces" / "ISpeed.yaml").read_text(encoding="utf-8")))
        assert written["data_elements"] == [
            {"name": "speed", "implementation_type": "Speed_T", "init": SPEED_INIT},
            {"name": "pose", "application_type": "Pose_T"},
        ]

    def test_an_equal_target_value_is_reused_and_nothing_is_written(self, tmp_path: Path) -> None:
        """An equal target value is reused silently and the target file's bytes are untouched."""
        source_root, arxml = export_target_with_init(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        interface_file = model_root / "interfaces" / "ISpeed.yaml"
        before = interface_file.read_bytes()

        report = import_component(str(arxml), str(model_root))

        assert report.reused_interfaces == ["ICalib", "ISpeed"]
        assert report.created_interfaces == []
        assert interface_file.read_bytes() == before
        # the only init line anywhere is the constant's report-only skip: no
        # `incoming_init_disagreements` line was minted for an agreeing value
        assert not any("arrives with init" in line for line in report.skip_lines)

    def test_a_contradicting_target_value_is_a_conflict_naming_both(self, tmp_path: Path) -> None:
        """A contradicting target value is a conflict naming the element and both values; nothing is written."""
        source_root, arxml = export_target_with_init(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        authored = yaml.safe_load((model_root / "interfaces" / "ISpeed.yaml").read_text(encoding="utf-8"))
        authored["data_elements"][0]["init"] = 2.5
        write_source_yaml(model_root / "interfaces" / "ISpeed.yaml", authored)
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match="ISpeed") as exc_info:
            import_component(str(arxml), str(model_root))

        assert any("'speed'" in entry and "1.5" in entry and "2.5" in entry for entry in exc_info.value.conflicts), (
            exc_info.value.conflicts
        )
        assert files_of(model_root) == before

    def test_the_constants_are_report_only_skips_with_the_import_reason(self, tmp_path: Path) -> None:
        """The exported constants are report-only skips, not a lossy import, and say where the value went.

        ``CONSTANT-SPECIFICATION`` is a ``DEFERRED_ELEMENT_TAGS`` member.
        """
        _source_root, arxml = export_target_with_init(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        constant_lines = [line for line in report.skip_lines if init_constant_name("ISpeed", "speed") in line]
        assert len(constant_lines) == 1, report.skip_lines
        assert "CONSTANT-SPECIFICATION is not an SWCraft element" in constant_lines[0]
        assert "imported onto that element's `init`" in constant_lines[0]


class TestAWideTargetInitIsDescribedRatherThanCrashingTheConflict:
    """The conflict line renders the target's authored value through ``rendering.render_model_scalar``.

    A hand-authored ``init: 0x<4000 f>`` loads (``int(v, 16)`` is exempt from
    ``sys.get_int_max_str_digits()``), and a bare ``repr`` raises ``ValueError`` while formatting the refusal, reaching
    the CLI as a traceback.

    Does not reach: the substitution itself (`test_rendering.py`'s), and that such a
    model still cannot be written (`test_validator_init.py`'s): the import refuses
    before any write here.
    """

    #: The 4 000 hexadecimal digits `test_validator_init.py` uses, as TEXT:
    #: ``yaml.safe_dump`` would raise on the integer, and the file stands for a hand-authored one.
    WIDE = "0x" + "f" * 4000
    WIDE_BITS = 16000

    #: A value ``yaml.safe_dump`` is forced to quote (``@`` is a reserved
    #: indicator), so the substitution below cannot collide with anything the
    #: seeded document already contains.
    _PLACEHOLDER = "@WIDE@"

    def _target_with_a_wide_init(self, tmp_path: Path, incoming: str) -> tuple[Path, Path]:
        source_root, arxml = export_target(tmp_path)
        _inject_element_init_value(arxml, "speed", incoming)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)

        interface_file = model_root / "interfaces" / "ISpeed.yaml"
        authored = yaml.safe_load(interface_file.read_text(encoding="utf-8"))
        authored["data_elements"][0]["init"] = self._PLACEHOLDER
        write_source_yaml(interface_file, authored)
        text = interface_file.read_text(encoding="utf-8")
        assert self._PLACEHOLDER in text
        for spelling in (f"'{self._PLACEHOLDER}'", f'"{self._PLACEHOLDER}"', self._PLACEHOLDER):
            text = text.replace(spelling, self.WIDE)
        interface_file.write_text(text, encoding="utf-8", newline="\n")
        return project, arxml

    def test_the_target_really_carries_the_unprintable_value(self, tmp_path: Path) -> None:
        """Premise: the authored file loads as an integer whose own ``repr`` raises."""
        project, _arxml = self._target_with_a_wide_init(tmp_path, incoming="255")

        interface_file = project / "model" / "interfaces" / "ISpeed.yaml"
        loaded = yaml.safe_load(interface_file.read_text(encoding="utf-8"))["data_elements"][0]["init"]

        assert isinstance(loaded, int)
        assert loaded.bit_length() == self.WIDE_BITS
        with pytest.raises(ValueError, match="Exceeds the limit"):
            repr(loaded)

    def test_the_conflict_is_reported_with_the_value_described(self, tmp_path: Path) -> None:
        project, arxml = self._target_with_a_wide_init(tmp_path, incoming="255")
        model_root = project / "model"
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match="ISpeed") as exc_info:
            import_component(str(arxml), str(model_root))

        assert any(
            "'speed'" in entry
            and "255" in entry
            and f"{self.WIDE_BITS} bits" in entry
            and "too wide to render" in entry
            for entry in exc_info.value.conflicts
        )
        assert files_of(model_root) == before

    def test_an_ordinary_target_value_is_still_printed_as_the_number(self, tmp_path: Path) -> None:
        """The control: an ordinary target init is still printed as its digits."""
        source_root, arxml = export_target(tmp_path)
        _inject_element_init_value(arxml, "speed", "255")
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        seed_identical_shared_definitions(source_root, model_root)
        interface_file = model_root / "interfaces" / "ISpeed.yaml"
        authored = yaml.safe_load(interface_file.read_text(encoding="utf-8"))
        authored["data_elements"][0]["init"] = 42
        write_source_yaml(interface_file, authored)

        with pytest.raises(ComponentImportConflictError) as exc_info:
            import_component(str(arxml), str(model_root))

        assert any("42" in entry and "too wide to render" not in entry for entry in exc_info.value.conflicts)
